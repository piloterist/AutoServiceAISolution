"""Видеоархив: запросы к узлу камер, права, клипы (archive_relay, endpoints/archive)."""

import threading
import time
import uuid
from datetime import UTC, datetime
from datetime import time as dtime

import pytest

from app.models.bay import Bay
from app.models.department import Department
from app.models.user import ROLE_ADMIN, User
from app.models.video_clip import VideoClip
from app.models.workshop import Workshop
from app.services.archive_relay import ArchiveRelay
from app.services.archive_relay import relay as global_relay


@pytest.fixture(autouse=True)
def _fresh_relay():
    global_relay.__init__()  # чистое состояние на каждый тест
    yield


def test_the_node_answers_a_request_and_the_browser_gets_it():
    relay = ArchiveRelay()
    result = {}

    def browser():
        result["reply"] = relay.ask("cam1", "days", {}, timeout=5)

    thread = threading.Thread(target=browser)
    thread.start()
    time.sleep(0.2)
    pending = relay.pending()
    assert [(r.camera_code, r.kind) for r in pending] == [("cam1", "days")]
    assert relay.pending() == []  # забранный запрос второй раз не выдаётся
    relay.complete(pending[0].id, ok=True, result={"days": ["2026-12-27"]})
    thread.join(5)
    assert result["reply"].ok and result["reply"].result == {"days": ["2026-12-27"]}


def test_without_the_node_the_request_times_out_with_an_error():
    relay = ArchiveRelay()
    reply = relay.ask("cam1", "days", {}, timeout=0.2)
    assert not reply.ok and "узел" in reply.error


def test_segments_are_cached_and_the_next_ones_are_prefetched():
    relay = ArchiveRelay()
    playlist = "#EXTM3U\n" + "".join(f"#EXTINF:10,\nseg/{n}.ts\n" for n in range(100, 110))
    answered = {}

    def node():  # узел: отвечает на всё, что спросят
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            for request in relay.pending():
                if request.kind == "playlist":
                    relay.complete(request.id, ok=True, result={"text": playlist})
                else:
                    answered[request.params["name"]] = True
                    relay.complete(
                        request.id, ok=True, data=b"ts-" + request.params["name"].encode()
                    )
            time.sleep(0.05)

    threading.Thread(target=node, daemon=True).start()
    assert relay.playlist("cam1", {"from_ts": 1, "to_ts": 2}) == playlist
    assert relay.segment("cam1", "100", timeout=5) == b"ts-100"
    time.sleep(0.5)
    assert {"101", "102", "103", "104", "105", "106"} <= set(answered)  # подкачка вперёд
    assert relay.segment("cam1", "101", timeout=1) == b"ts-101"  # уже в кэше
    assert "110" not in answered


def test_requests_nobody_takes_expire():
    relay = ArchiveRelay()
    request = relay.submit("cam1", "days")
    relay.pending(now=time.monotonic() + 200)
    assert request.done.is_set() and request.error


# ---- API -----------------------------------------------------------------------------------


@pytest.fixture()
def bay(db_session):
    dept = Department(name="Каховка")
    db_session.add(dept)
    db_session.flush()
    workshop = Workshop(
        department_id=dept.id,
        workshop_type="Слесарный",
        posts_count=1,
        start_time=dtime(8),
        end_time=dtime(22),
        working_days=[0, 1, 2, 3, 4, 5, 6],
    )
    db_session.add(workshop)
    db_session.flush()
    bay = Bay(workshop_id=workshop.id, name="Бокс 2", camera_code="cam2")
    db_session.add(bay)
    db_session.commit()
    return bay


def _user(db_session, role=ROLE_ADMIN) -> User:
    user = User(login=f"u{uuid.uuid4().hex[:6]}", full_name="Пан", role=role, password_hash="x")
    db_session.add(user)
    db_session.commit()
    return user


def _actor(user):
    return {"X-Actor-User-Id": str(user.id), "X-Actor-Name": "%D0%9F%D0%B0%D0%BD"}


def _node_loop(answers, stop):
    def run():
        while not stop.is_set():
            for request in global_relay.pending():
                handler = answers.get(request.kind)
                if handler is None:
                    global_relay.complete(request.id, ok=False, error="нет")
                else:
                    out = handler(request)
                    if isinstance(out, bytes):
                        global_relay.complete(request.id, ok=True, data=out)
                    else:
                        global_relay.complete(request.id, ok=True, result=out)
            time.sleep(0.05)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def test_archive_requires_the_video_archive_right(client, db_session, auth_headers, bay):
    from app.models.user import ROLE_MANAGER

    manager = _user(db_session, ROLE_MANAGER)
    response = client.get(
        f"/api/v1/bays/{bay.id}/archive/overview", headers={**auth_headers, **_actor(manager)}
    )
    assert response.status_code == 403
    no_user = client.get(f"/api/v1/bays/{bay.id}/archive/overview", headers=auth_headers)
    assert no_user.status_code == 403


def test_overview_playlist_and_segment_go_through_the_node(client, db_session, auth_headers, bay):
    admin = _user(db_session)
    stop = threading.Event()
    playlist = "#EXTM3U\n#EXTINF:10,\nseg/1798362000.ts\n"
    _node_loop(
        {
            "days": lambda r: {"days": ["2026-12-27", "2026-12-26"]},
            "overview": lambda r: {"ranges": [[1798362000, 1798362600]]},
            "playlist": lambda r: {"text": playlist},
            "segment": lambda r: b"TSDATA",
        },
        stop,
    )
    headers = {**auth_headers, **_actor(admin)}
    try:
        overview = client.get(
            f"/api/v1/bays/{bay.id}/archive/overview",
            headers=headers,
            params={"date": "2026-12-27"},
        )
        assert overview.status_code == 200, overview.text
        body = overview.json()
        assert body["online"] and body["days"] == ["2026-12-27", "2026-12-26"]
        assert body["ranges"] == [[1798362000, 1798362600]]

        pl = client.get(
            f"/api/v1/bays/{bay.id}/archive/playlist.m3u8",
            headers=headers,
            params={"from_ts": 1798362000, "to_ts": 1798362600},
        )
        assert pl.status_code == 200 and "seg/1798362000.ts" in pl.text
        seg = client.get(f"/api/v1/bays/{bay.id}/archive/seg/1798362000.ts", headers=headers)
        assert seg.status_code == 200 and seg.content == b"TSDATA"
        assert (
            client.get(f"/api/v1/bays/{bay.id}/archive/seg/..%2Fx.ts", headers=headers).status_code
            == 404
        )
    finally:
        stop.set()


def test_overview_without_the_node_reports_offline(
    client, db_session, auth_headers, bay, monkeypatch
):
    admin = _user(db_session)
    monkeypatch.setattr(
        "app.api.v1.endpoints.archive.relay.ask",
        lambda *a, **k: type(
            "R", (), {"ok": False, "error": "узел камер не ответил", "result": None}
        )(),
    )
    response = client.get(
        f"/api/v1/bays/{bay.id}/archive/overview", headers={**auth_headers, **_actor(admin)}
    )
    assert response.status_code == 200
    assert response.json()["online"] is False and "узел" in response.json()["error"]


def test_a_clip_is_saved_by_the_node_and_listed(client, db_session, auth_headers, bay):
    admin = _user(db_session)
    headers = {**auth_headers, **_actor(admin)}
    created = client.post(
        f"/api/v1/bays/{bay.id}/archive/clips",
        headers=headers,
        json={
            "title": "Спор по ЗН",
            "started_at": datetime(2026, 12, 27, 7, 0, tzinfo=UTC).isoformat(),
            "ended_at": datetime(2026, 12, 27, 7, 5, tzinfo=UTC).isoformat(),
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "pending"
    pending = client.get("/api/v1/bays/archive/pending", headers=auth_headers).json()["requests"]
    assert [r["kind"] for r in pending] == ["clip_save"]
    assert pending[0]["params"]["to_ts"] - pending[0]["params"]["from_ts"] == 300
    done = client.post(
        f"/api/v1/bays/archive/requests/{pending[0]['id']}/result",
        headers=auth_headers,
        json={"ok": True, "result": {"size_bytes": 4096}},
    )
    assert done.status_code == 204
    items = client.get(f"/api/v1/bays/{bay.id}/archive/clips", headers=headers).json()["items"]
    assert [(i["title"], i["status"], i["size_bytes"]) for i in items] == [
        ("Спор по ЗН", "done", 4096)
    ]


def test_clip_limits_and_stale_pending(client, db_session, auth_headers, bay):
    admin = _user(db_session)
    headers = {**auth_headers, **_actor(admin)}
    start = datetime(2026, 12, 27, 7, 0, tzinfo=UTC)
    bad = client.post(
        f"/api/v1/bays/{bay.id}/archive/clips",
        headers=headers,
        json={"title": "", "started_at": start.isoformat(), "ended_at": start.isoformat()},
    )
    assert bad.status_code == 422
    long = client.post(
        f"/api/v1/bays/{bay.id}/archive/clips",
        headers=headers,
        json={
            "title": "",
            "started_at": start.isoformat(),
            "ended_at": datetime(2026, 12, 27, 10, 0, tzinfo=UTC).isoformat(),
        },
    )
    assert long.status_code == 422
    old = VideoClip(
        bay_id=bay.id,
        camera_code="cam2",
        title="зависший",
        started_at=start,
        ended_at=start,
        created_by_name="x",
    )
    db_session.add(old)
    db_session.commit()
    db_session.execute(
        VideoClip.__table__.update().values(created_at=datetime(2026, 1, 1, tzinfo=UTC))
    )
    db_session.commit()
    items = client.get(f"/api/v1/bays/{bay.id}/archive/clips", headers=headers).json()["items"]
    assert items[0]["status"] == "failed" and "узел" in items[0]["error"]


def test_only_admin_deletes_clips(client, db_session, auth_headers, bay):
    from app.models.user import ROLE_DIRECTOR

    director = _user(db_session, ROLE_DIRECTOR)
    admin = _user(db_session)
    start = datetime(2026, 12, 27, 7, 0, tzinfo=UTC)
    clip = VideoClip(
        bay_id=bay.id,
        camera_code="cam2",
        title="к",
        started_at=start,
        ended_at=start,
        status="done",
    )
    db_session.add(clip)
    db_session.commit()
    url = f"/api/v1/bays/{bay.id}/archive/clips/{clip.id}"
    assert client.delete(url, headers={**auth_headers, **_actor(director)}).status_code == 403
    assert client.delete(url, headers={**auth_headers, **_actor(admin)}).status_code == 204
    kinds = [
        r["kind"]
        for r in client.get("/api/v1/bays/archive/pending", headers=auth_headers).json()["requests"]
    ]
    assert kinds == ["clip_delete"]


def test_default_right_is_for_admin_and_director_only(db_session):
    from app.models.user import ROLE_DIRECTOR, ROLE_MANAGER
    from app.services.role_permissions import FLAG_VIDEO_ARCHIVE, role_has_flag

    assert role_has_flag(db_session, ROLE_ADMIN, FLAG_VIDEO_ARCHIVE)
    assert role_has_flag(db_session, ROLE_DIRECTOR, FLAG_VIDEO_ARCHIVE)
    assert not role_has_flag(db_session, ROLE_MANAGER, FLAG_VIDEO_ARCHIVE)
