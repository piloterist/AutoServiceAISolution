"""Local mirror mode: read-only site, no background jobs (see app/core/mirror.py)."""

import json

from fastapi.testclient import TestClient

from app.core import mirror
from app.core.config import get_settings
from app.main import app


def test_production_is_not_a_mirror(client: TestClient, auth_headers: dict) -> None:
    response = client.get("/api/v1/mirror/status", headers=auth_headers)
    assert response.status_code == 200
    assert response.json() == {"mirror": False}


def test_mirror_status_reads_the_refresher_file(
    client: TestClient, auth_headers: dict, tmp_path, monkeypatch
) -> None:
    status_file = tmp_path / "status.json"
    status_file.write_text(json.dumps({"refreshed_at": "2026-12-19T10:00:00+00:00", "seconds": 42}))
    settings = get_settings()
    monkeypatch.setattr(settings, "mirror_mode", True)
    monkeypatch.setattr(settings, "mirror_status_file", str(status_file))

    body = client.get("/api/v1/mirror/status", headers=auth_headers).json()

    assert body == {"mirror": True, "refreshed_at": "2026-12-19T10:00:00+00:00", "seconds": 42}
    assert mirror.read_status(str(tmp_path / "missing.json")) == {}


def test_the_middleware_refuses_writes_but_keeps_reads_and_login() -> None:
    from fastapi import FastAPI

    probe = FastAPI()
    probe.add_middleware(mirror.MirrorReadOnlyMiddleware)

    @probe.get("/api/v1/x")
    def read() -> dict:
        return {"ok": True}

    @probe.post("/api/v1/x")
    def write() -> dict:
        return {"ok": True}

    @probe.post("/api/v1/auth/login")
    def login() -> dict:
        return {"ok": True}

    @probe.post("/api/v1/bays/live/segments/{code}")
    def segment(code: str) -> dict:
        return {"ok": True}

    @probe.post("/api/v1/bays/heartbeat")
    def heartbeat() -> dict:
        return {"ok": True}

    @probe.post("/api/v1/bays/{bay_id}/latest-frame")
    def frame(bay_id: str) -> dict:
        return {"ok": True}

    http = TestClient(probe)
    assert http.get("/api/v1/x").status_code == 200
    assert http.post("/api/v1/auth/login").status_code == 200
    # the camera node feeds live video and the fresh frame into the mirror directly
    assert http.post("/api/v1/bays/live/segments/cam1").status_code == 200
    bay = "11111111-1111-1111-1111-111111111111"
    assert http.post(f"/api/v1/bays/{bay}/latest-frame").status_code == 200
    assert http.post("/api/v1/bays/heartbeat").status_code == 200
    for method in ("post", "put", "patch", "delete"):
        refused = getattr(http, method)("/api/v1/x")
        assert refused.status_code == 423, method
        assert "только на просмотр" in refused.json()["detail"]
    assert app is not None
