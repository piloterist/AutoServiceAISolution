import base64
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.work_order import WorkOrder
from app.services import bay_service

ACTOR = {"X-Actor-User-Id": str(uuid.uuid4()), "X-Actor-Name": "%D0%98%D0%B2%D0%B0%D0%BD"}
PAYLOAD = bytes(range(256)) * 40  # 10 240 байт: два куска
THUMB = base64.b64encode(b"\xff\xd8\xff\xe0fakejpeg").decode()


@pytest.fixture(autouse=True)
def _local_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bay_service._known_cache = None
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_local_dir", str(tmp_path / "store"))
    monkeypatch.setattr(settings, "storage_mode", "local")


def _upload(client: TestClient, headers: dict, upload_id: str, parts: list[bytes]) -> None:
    for index, part in enumerate(parts):
        response = client.post(
            f"/api/v1/mobile/video/chunk?upload_id={upload_id}&index={index}",
            content=part,
            headers={**headers, "Content-Type": "application/octet-stream"},
        )
        assert response.status_code == 204


def test_video_is_uploaded_in_chunks_listed_and_streamed_with_range(
    client: TestClient, auth_headers: dict, db_session: Session
) -> None:
    order = WorkOrder(
        external_number="ПС00077777",
        document_date=datetime.now(UTC),
        amount=0,
        vehicle_description="LEXUS № А787РА199 VIN X",
        status="В работе",
    )
    db_session.add(order)
    db_session.commit()

    upload_id = uuid.uuid4().hex
    _upload(client, auth_headers, upload_id, [PAYLOAD[:6000], PAYLOAD[6000:]])
    done = client.post(
        "/api/v1/mobile/video",
        json={
            "upload_id": upload_id,
            "chunks": 2,
            "plate": "а787ра199",
            "seconds": 12,
            "mime_type": "video/mp4;codecs=avc1.42E01E",
            "thumbnail_base64": THUMB,
        },
        headers={**auth_headers, **ACTOR},
    )
    assert done.status_code == 201, done.text
    saved = done.json()
    assert saved["linked_work_order"] and saved["work_order_number"] == "ПС00077777"
    assert (
        saved["size_bytes"] == len(PAYLOAD)
        and saved["has_thumbnail"]
        and saved["author_name"] == "Иван"
    )

    listed = client.get(
        "/api/v1/mechanic-videos", params={"work_order_id": str(order.id)}, headers=auth_headers
    ).json()
    assert [item["id"] for item in listed] == [saved["id"]]

    full = client.get(f"/api/v1/mechanic-videos/{saved['id']}/stream", headers=auth_headers)
    assert full.status_code == 200 and full.content == PAYLOAD
    assert full.headers["accept-ranges"] == "bytes" and full.headers["content-type"] == "video/mp4"

    part = client.get(
        f"/api/v1/mechanic-videos/{saved['id']}/stream",
        headers={**auth_headers, "Range": "bytes=100-199"},
    )
    assert part.status_code == 206 and part.content == PAYLOAD[100:200]
    assert part.headers["content-range"] == f"bytes 100-199/{len(PAYLOAD)}"

    tail = client.get(
        f"/api/v1/mechanic-videos/{saved['id']}/stream",
        headers={**auth_headers, "Range": "bytes=-50"},
    )
    assert tail.status_code == 206 and tail.content == PAYLOAD[-50:]

    download = client.get(
        f"/api/v1/mechanic-videos/{saved['id']}/stream?download=true", headers=auth_headers
    )
    assert download.status_code == 200
    assert download.headers["content-disposition"].startswith('attachment; filename="video.mp4"')
    assert "%D0%90787%D0%A0%D0%90199_" in download.headers["content-disposition"]

    thumb = client.get(f"/api/v1/mechanic-videos/{saved['id']}/thumbnail", headers=auth_headers)
    assert thumb.status_code == 200 and thumb.content.startswith(b"\xff\xd8")


def test_video_with_missing_chunk_is_rejected(client: TestClient, auth_headers: dict) -> None:
    upload_id = uuid.uuid4().hex
    _upload(client, auth_headers, upload_id, [PAYLOAD[:6000]])
    response = client.post(
        "/api/v1/mobile/video",
        json={"upload_id": upload_id, "chunks": 2, "plate": "А787РА199", "seconds": 3},
        headers=auth_headers,
    )
    assert response.status_code == 400
    bad_id = client.post(
        "/api/v1/mobile/video",
        json={"upload_id": "../evil", "chunks": 1, "plate": "А787РА199"},
        headers=auth_headers,
    )
    assert bad_id.status_code == 422


def test_shared_links_for_the_desktop_helper(client: TestClient, auth_headers: dict) -> None:
    upload_id = uuid.uuid4().hex
    _upload(client, auth_headers, upload_id, [PAYLOAD[:6000], PAYLOAD[6000:]])
    saved = client.post(
        "/api/v1/mobile/video",
        json={"upload_id": upload_id, "chunks": 2, "plate": "А787РА199", "seconds": 4},
        headers=auth_headers,
    ).json()

    share = client.post(
        "/api/v1/mechanic-videos/share", json={"ids": [saved["id"]]}, headers=auth_headers
    )
    assert share.status_code == 200 and share.json()["files"] == 1
    manifest_path = share.json()["manifest_path"]

    # Список и файл открываются БЕЗ токена API: подписанная ссылка и есть пропуск.
    manifest = client.get(manifest_path)
    assert manifest.status_code == 200
    item = manifest.json()["files"][0]
    assert item["name"].endswith(".mp4") and "%D0%90787%D0%A0%D0%90199_" in item["name"]
    got = client.get(item["path"])
    assert got.status_code == 200 and got.content == PAYLOAD
    assert got.headers["content-disposition"].startswith("attachment")

    # Подделка и неверный тип ссылки не проходят.
    assert client.get(manifest_path[:-3] + "000").status_code == 403
    assert client.get(item["path"].replace("/file/", "/bundle/")).status_code == 403
    assert client.get(manifest_path.replace("/bundle/", "/file/")).status_code == 403
    assert (
        client.post(
            "/api/v1/mechanic-videos/share", json={"ids": [str(uuid.uuid4())]}, headers=auth_headers
        ).status_code
        == 404
    )
