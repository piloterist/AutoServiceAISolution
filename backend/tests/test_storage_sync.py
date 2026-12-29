"""app/tools/storage_sync.py: copies new files from Yandex.Disk to the local folder."""

from datetime import UTC, datetime

import pytest

from app.core.config import get_settings
from app.models.bay import Bay, BayEvent
from app.models.department import Department
from app.models.mechanic_video import MechanicVideo
from app.models.website_lead import WebsiteLead
from app.models.workshop import Workshop
from app.services import yandex_disk_client
from app.tools import storage_sync


class _Session:
    """The tool opens its own sessions; hand it the test session."""

    def __init__(self, db) -> None:
        self.db = db

    def __call__(self):
        return self

    def __enter__(self):
        return self.db

    def __exit__(self, *args) -> None:
        return None


@pytest.fixture()
def disk(tmp_path, monkeypatch, db_session):
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_mode", "local")
    monkeypatch.setattr(settings, "storage_local_dir", str(tmp_path))
    monkeypatch.setattr(storage_sync, "SessionLocal", _Session(db_session))
    monkeypatch.setattr(storage_sync, "PAUSE_SECONDS", 0)
    remote = {
        "disk:/Bays/b1/e1.jpg": b"frame-1",
        "disk:/MechanicVideos/2026-12/v1.mp4": b"video-bytes",
        "disk:/MechanicVideos/2026-12/v1.jpg": b"thumb",
        "disk:/Leads/11111111-1111-1111-1111-111111111111/photo.jpg": b"photo",
        "/Calls/18.12.2026/audio/a.mp3": b"audio",
        "/Calls/18.12.2026/text/a.json": b"{}",
        "/Calls/01.11.2026/audio/old.mp3": b"old",
    }
    downloads: list[str] = []

    def fake_download(client, token, path):
        downloads.append(path)
        return remote[path]

    def fake_list(client, token, folder):
        if folder == "/Calls":
            return {"18.12.2026": 0, "01.11.2026": 0, "notes.txt": 5}
        return {
            path.rsplit("/", 1)[1]: len(data)
            for path, data in remote.items()
            if path.rsplit("/", 1)[0] == folder
        }

    monkeypatch.setattr(yandex_disk_client, "download", fake_download)
    monkeypatch.setattr(yandex_disk_client, "list_files", fake_list)
    return tmp_path, downloads


def _bay_and_lead(db) -> None:
    department = Department(name="Каховка")
    db.add(department)
    db.flush()
    workshop = Workshop(
        department_id=department.id,
        workshop_type="Слесарный",
        posts_count=2,
        start_time="08:00:00",
        end_time="20:00:00",
        working_days=[0],
    )
    db.add(workshop)
    db.flush()
    bay = Bay(workshop_id=workshop.id, name="Бокс 1", sort_order=1)
    db.add(bay)
    db.flush()
    db.add(
        BayEvent(
            bay_id=bay.id,
            event_type="entry_confirmed",
            occurred_at=datetime.now(UTC),
            snapshot_path="disk:/Bays/b1/e1.jpg",
        )
    )
    db.add(
        WebsiteLead(
            source="site",
            phone="9990001122",
            raw_payload={},
            photos=["/api/leads/11111111-1111-1111-1111-111111111111/photos/photo.jpg"],
        )
    )
    db.commit()


def test_copy_skips_what_is_already_stored_with_the_same_size(disk) -> None:
    root, downloads = disk
    stats = storage_sync.Stats()
    storage_sync._copy(None, "t", "disk:/Bays/b1/e1.jpg", None, stats)
    storage_sync._copy(None, "t", "disk:/Bays/b1/e1.jpg", None, stats)
    assert (stats.copied, stats.skipped, stats.failed) == (1, 1, 0)
    assert downloads == ["disk:/Bays/b1/e1.jpg"]
    assert (root / "Bays" / "b1" / "e1.jpg").read_bytes() == b"frame-1"


def test_calls_pass_takes_recent_days_unless_full(disk) -> None:
    root, downloads = disk
    stats = storage_sync.Stats()
    storage_sync.sync_calls(None, "t", "/Calls", False, stats)
    assert (root / "Calls" / "18.12.2026" / "audio" / "a.mp3").is_file()
    assert (
        root / "Calls" / "01.11.2026" / "audio" / "old.mp3"
    ).is_file()  # within the last 3 days list
    assert not (root / "notes.txt").exists()

    stats = storage_sync.Stats()
    storage_sync.sync_calls(None, "t", "/Calls", True, stats)
    assert stats.failed == 0 and stats.copied == 0  # all of it is already there


def test_bays_and_lead_photos_come_from_the_database_paths(disk, db_session) -> None:
    root, downloads = disk
    _bay_and_lead(db_session)
    stats = storage_sync.Stats()
    storage_sync.sync_bays(None, "t", stats)
    storage_sync.sync_leads(None, "t", stats)
    assert (root / "Bays" / "b1" / "e1.jpg").read_bytes() == b"frame-1"
    lead_dir = root / "Leads" / "11111111-1111-1111-1111-111111111111"
    assert (lead_dir / "photo.jpg").read_bytes() == b"photo"
    assert (stats.copied, stats.failed) == (2, 0)


def test_a_failed_download_is_counted_and_never_raised(disk, monkeypatch) -> None:
    def broken(client, token, path):
        raise yandex_disk_client.YaDiskError("boom")

    monkeypatch.setattr(yandex_disk_client, "download", broken)
    stats = storage_sync.Stats()
    storage_sync._copy(None, "t", "disk:/Bays/b1/e1.jpg", None, stats)
    assert (stats.copied, stats.failed) == (0, 1)


def test_mechanic_videos_and_thumbnails_come_from_the_database_paths(disk, db_session) -> None:
    root, downloads = disk
    db_session.add(
        MechanicVideo(
            plate="А787РА199",
            author_name="Иван",
            seconds=5,
            size_bytes=len(b"video-bytes"),
            mime_type="video/mp4",
            disk_path="disk:/MechanicVideos/2026-12/v1.mp4",
            thumb_path="disk:/MechanicVideos/2026-12/v1.jpg",
        )
    )
    db_session.commit()
    stats = storage_sync.Stats()
    storage_sync.sync_mechanic_videos(None, "t", stats)
    assert (root / "MechanicVideos" / "2026-12" / "v1.mp4").read_bytes() == b"video-bytes"
    assert (root / "MechanicVideos" / "2026-12" / "v1.jpg").read_bytes() == b"thumb"
    assert (stats.copied, stats.failed) == (2, 0)
