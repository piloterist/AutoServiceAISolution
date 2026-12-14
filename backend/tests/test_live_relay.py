import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.department import Department
from app.models.workshop import Workshop
from app.services import live_relay
from app.services.live_relay import LiveRelay, relay


@pytest.fixture(autouse=True)
def clean_relay() -> None:
    relay.reset()
    yield
    relay.reset()


def test_segments_are_kept_only_while_somebody_watches() -> None:
    r = LiveRelay()
    assert r.add_segment("cam1", b"x", 1.0, now=0) is None  # никто не смотрит
    r.watch("cam1", now=0)
    assert r.add_segment("cam1", b"x", 1.0, now=1) == 0
    assert r.wanted(now=5) == ["cam1"]
    assert r.wanted(now=100) == []  # зритель пропал: камеру и сегменты забыли
    assert r.playlist("cam1", now=100) is None


def test_playlist_is_a_live_window_with_discontinuity() -> None:
    r = LiveRelay()
    r.watch("cam1", now=0)
    for i in range(8):
        r.add_segment("cam1", f"s{i}".encode(), 2.0, discontinuity=(i == 7), now=i)
    text = r.playlist("cam1", now=8)
    assert text is not None
    lines = text.splitlines()
    assert lines[:2] == ["#EXTM3U", "#EXT-X-VERSION:3"]
    assert "#EXT-X-MEDIA-SEQUENCE:2" in lines  # последние 6 из 8
    assert lines.count("seg/7.ts") == 1 and "#EXT-X-DISCONTINUITY" in lines
    assert lines.index("#EXT-X-DISCONTINUITY") == lines.index("seg/7.ts") - 2
    assert "#EXT-X-TARGETDURATION:2" in lines
    assert r.segment("cam1", 7) == b"s7" and r.segment("cam1", 99) is None


def test_stale_stream_is_not_ready() -> None:
    r = LiveRelay()
    r.watch("cam1", now=0)
    r.add_segment("cam1", b"x", 1.0, now=0)
    assert r.ready("cam1", now=5)
    assert not r.ready("cam1", now=live_relay.STALE_SEGMENT_SEC + 1)


def test_old_segments_are_dropped() -> None:
    r = LiveRelay()
    r.watch("cam1", now=0)
    for i in range(live_relay.KEEP_SEGMENTS + 5):
        r.add_segment("cam1", b"x", 1.0, now=i * 0.1)
    assert r.segment("cam1", 0) is None
    assert r.segment("cam1", live_relay.KEEP_SEGMENTS + 4) == b"x"


def test_live_api_flow(client: TestClient, auth_headers: dict, db_session: Session) -> None:
    department = Department(name="Каховка")
    db_session.add(department)
    db_session.flush()
    workshop = Workshop(
        department_id=department.id, workshop_type="Слесарный", posts_count=1,
        start_time="08:00:00", end_time="20:00:00", working_days=[0, 1, 2, 3, 4],
    )  # fmt: skip
    db_session.add(workshop)
    db_session.commit()
    client.post(f"/api/v1/bays/defaults?workshop_id={workshop.id}", headers=auth_headers)
    bay = client.get(f"/api/v1/bays?workshop_id={workshop.id}", headers=auth_headers).json()[
        "bays"
    ][0]
    client.patch(f"/api/v1/bays/{bay['id']}", json={"camera_code": "cam1"}, headers=auth_headers)

    assert client.get("/api/v1/bays/live/wanted", headers=auth_headers).json() == {
        "camera_codes": []
    }
    assert client.get(
        f"/api/v1/bays/{bay['id']}/live/index.m3u8", headers=auth_headers
    ).status_code in (404,)
    # плейлист уже отметил «смотрят»: узел увидит камеру
    wanted = client.get("/api/v1/bays/live/wanted", headers=auth_headers).json()
    assert wanted == {"camera_codes": ["cam1"]}

    watch = client.post(f"/api/v1/bays/{bay['id']}/live/watch", headers=auth_headers)
    assert watch.json() == {"ready": False, "audio": None}

    up = client.post(
        "/api/v1/bays/live/segments/cam1?duration=1.5&audio=false",
        content=b"TSDATA",
        headers=auth_headers,
    )
    assert up.status_code == 204
    assert client.post(f"/api/v1/bays/{bay['id']}/live/watch", headers=auth_headers).json() == {
        "ready": True,
        "audio": False,
    }
    playlist = client.get(f"/api/v1/bays/{bay['id']}/live/index.m3u8", headers=auth_headers)
    assert playlist.status_code == 200 and "seg/0.ts" in playlist.text
    seg = client.get(f"/api/v1/bays/{bay['id']}/live/seg/0.ts", headers=auth_headers)
    assert seg.content == b"TSDATA" and seg.headers["content-type"] == "video/mp2t"
    bad = client.post(
        "/api/v1/bays/live/segments/cam1?duration=1", content=b"", headers=auth_headers
    )
    assert bad.status_code == 422


def test_live_requires_token(client: TestClient) -> None:
    assert client.get("/api/v1/bays/live/wanted").status_code in (401, 403)
