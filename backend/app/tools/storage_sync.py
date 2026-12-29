"""Copies files from Yandex.Disk to the local storage folder (reading Yandex.Disk only).

    python -m app.tools.storage_sync --loop --interval 300   # the mirror: forever, every 5 minutes
    python -m app.tools.storage_sync --once --full           # one complete pass (the first run)

What is copied: bay snapshots, lead photos and mechanic videos (the paths come from the database,
no folder walking) and the call archive (day folders under the Yandex.Disk base path: audio and
transcripts). A file that is already stored with the same size is skipped, so a pass only
downloads what is new. Nothing on Yandex.Disk is ever changed or deleted. The 1C exchange folder
is not touched.

Every pass is safe to interrupt and to run again. Settings: STORAGE_LOCAL_DIR (where to copy) and
the Yandex.Disk token / base path from the database (Settings -> telephony), like the backend.
"""

import argparse
import re
import time
from datetime import datetime

import httpx
import structlog
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.bay import BayEvent
from app.models.mechanic_video import MechanicVideo
from app.models.website_lead import WebsiteLead
from app.services import file_store, telephony_settings_service, yandex_disk_client
from app.services.yandex_disk_client import YaDiskError

logger = structlog.get_logger(__name__)

DAY_FOLDER = re.compile(r"^\d{2}\.\d{2}\.\d{4}$")
LEAD_PHOTO = re.compile(r"^/api/leads/([0-9a-fA-F-]{36})/photos/(.+)$")
PAUSE_SECONDS = 0.05  # be gentle with the Yandex.Disk API
RECENT_DAYS = 3  # an ordinary pass looks at the call folders of the last days only


class Stats:
    def __init__(self) -> None:
        self.copied = 0
        self.skipped = 0
        self.failed = 0
        self.bytes = 0

    def __str__(self) -> str:
        return (
            f"copied={self.copied} skipped={self.skipped} failed={self.failed} "
            f"megabytes={self.bytes / 1_000_000:.1f}"
        )


def _copy(client: httpx.Client, token: str, ref: str, size: int | None, stats: Stats) -> None:
    if file_store.has_local(ref, size):
        stats.skipped += 1
        return
    try:
        data = yandex_disk_client.download(client, token, ref)
    except (YaDiskError, httpx.HTTPError) as exc:
        stats.failed += 1
        logger.warning("storage_sync_download_failed", path=ref, error=str(exc))
        return
    if file_store.write_local(ref, data):
        stats.copied += 1
        stats.bytes += len(data)
    else:
        stats.failed += 1
    time.sleep(PAUSE_SECONDS)


def sync_bays(client: httpx.Client, token: str, stats: Stats) -> None:
    with SessionLocal() as db:
        paths = list(
            db.scalars(select(BayEvent.snapshot_path).where(BayEvent.snapshot_path.is_not(None)))
        )
    for ref in paths:
        _copy(client, token, ref, None, stats)


def sync_mechanic_videos(client: httpx.Client, token: str, stats: Stats) -> None:
    """Видео механика (ESP Mobile) и их миниатюры: пути и размеры - из базы."""
    with SessionLocal() as db:
        rows = list(
            db.execute(
                select(MechanicVideo.disk_path, MechanicVideo.size_bytes, MechanicVideo.thumb_path)
            )
        )
    for path, size, thumb in rows:
        _copy(client, token, path, size, stats)
        if thumb:
            _copy(client, token, thumb, None, stats)


def sync_leads(client: httpx.Client, token: str, stats: Stats) -> None:
    with SessionLocal() as db:
        rows = list(
            db.execute(
                select(WebsiteLead.id, WebsiteLead.photos).where(WebsiteLead.photos.is_not(None))
            )
        )
    for _lead_id, photos in rows:
        for item in photos or []:
            match = LEAD_PHOTO.match(item)
            if match:
                _copy(client, token, f"disk:/Leads/{match.group(1)}/{match.group(2)}", None, stats)


def _day_key(name: str) -> datetime:
    return datetime.strptime(name, "%d.%m.%Y")


def sync_calls(client: httpx.Client, token: str, base: str, full: bool, stats: Stats) -> None:
    base = base.rstrip("/")
    days = sorted(
        (
            name
            for name in yandex_disk_client.list_files(client, token, base)
            if DAY_FOLDER.match(name)
        ),
        key=_day_key,
        reverse=True,
    )
    for day in days if full else days[:RECENT_DAYS]:
        for sub in ("audio", "text"):
            folder = f"{base}/{day}/{sub}"
            for name, size in yandex_disk_client.list_files(client, token, folder).items():
                if size:  # sub-folders have no size
                    _copy(client, token, f"{folder}/{name}", size, stats)


def run_pass(full: bool) -> Stats:
    stats = Stats()
    with SessionLocal() as db:
        settings = telephony_settings_service.get_telephony_settings(db)
        token, base = settings.yandex_disk_token, settings.yandex_disk_base_path
    if not token:
        logger.warning("storage_sync_no_token")
        return stats
    with yandex_disk_client.new_client() as client:
        for name, action in (
            ("bays", lambda: sync_bays(client, token, stats)),
            ("leads", lambda: sync_leads(client, token, stats)),
            ("mechanic_videos", lambda: sync_mechanic_videos(client, token, stats)),
            ("calls", lambda: sync_calls(client, token, base, full, stats) if base else None),
        ):
            try:
                action()
            except Exception as exc:  # noqa: BLE001 - one kind failing must not stop the others
                stats.failed += 1
                logger.error("storage_sync_part_failed", part=name, error=str(exc))
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--loop", action="store_true", help="run forever")
    parser.add_argument("--once", action="store_true", help="one pass and exit")
    parser.add_argument(
        "--full", action="store_true", help="walk ALL call folders, not only the recent ones"
    )
    parser.add_argument(
        "--interval", type=int, default=300, help="seconds between passes with --loop"
    )
    args = parser.parse_args()

    first = True  # the first successful pass is a complete one
    while True:
        started = time.monotonic()
        ok = False
        try:
            stats = run_pass(full=args.full or first)
            ok = True
            first = False
            logger.info(
                "storage_sync_pass_done",
                stats=str(stats),
                seconds=round(time.monotonic() - started),
            )
        except Exception as exc:  # noqa: BLE001 - the database is swapped every 10 minutes on the mirror
            logger.error("storage_sync_pass_failed", error=str(exc))
        if not args.loop:
            return
        # a failed pass (the database is not there yet / is being swapped) is retried soon
        time.sleep(60 if not ok else max(30, args.interval - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
