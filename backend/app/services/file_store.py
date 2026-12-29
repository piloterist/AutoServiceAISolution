"""Local file storage next to Yandex.Disk (see Settings.storage_mode).

Every file is addressed by its Yandex.Disk path ("disk:/Bays/<bay>/<event>.jpg" or "/Calls/..."),
the same string the database already stores; the local copy sits at
<STORAGE_LOCAL_DIR>/<the same path without "disk:">. Nothing in the database changes when the mode
changes, and switching back is just a setting.

All functions are safe by construction: in mode "yandex" (the default) or without a folder they do
nothing; a local-disk problem is logged and never breaks the request that stored/read the file.
"""

import os
import tempfile
from pathlib import Path

import structlog

from app.core.config import get_settings

logger = structlog.get_logger(__name__)

MODES = ("yandex", "dual", "local")


def _mode() -> str:
    mode = get_settings().storage_mode
    return mode if mode in MODES else "yandex"


def mode() -> str:
    """Режим хранилища: "yandex", "dual" (Диск + локально) или "local" (только локально)."""
    return _mode()


def local_path(ref: str) -> Path | None:
    """Where the file lives locally; None when no local folder is set or the path is unsafe."""
    root = get_settings().storage_local_dir
    if not root:
        return None
    relative = ref.removeprefix("disk:").strip().lstrip("/")
    parts = [part for part in relative.split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        return None
    return Path(root).joinpath(*parts)


def write_local(ref: str, data: bytes) -> bool:
    """Writes the file into the local folder (atomically) regardless of the mode. False when it
    cannot be stored (no folder, unsafe path, disk problem - logged, never raised)."""
    target = local_path(ref)
    if target is None:
        return False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".part-")
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp_name, target)
    except OSError as exc:
        logger.error("file_store_local_write_failed", path=ref, error=str(exc))
        return False
    return True


def mirror_write(ref: str, data: bytes) -> bool:
    """Dual write: also keep this file locally (called right after a successful Yandex.Disk upload).
    False when not stored (mode "yandex", no folder, or a disk problem)."""
    if _mode() == "yandex":
        return False
    return write_local(ref, data)


def has_local(ref: str, size: int | None = None) -> bool:
    """The file is already stored locally (and has the given size, when it is known)."""
    target = local_path(ref)
    try:
        return (
            target is not None
            and target.is_file()
            and (size is None or target.stat().st_size == size)
        )
    except OSError:
        return False


def _read(ref: str) -> bytes | None:
    target = local_path(ref)
    if target is None:
        return None
    try:
        return target.read_bytes() if target.is_file() else None
    except OSError as exc:
        logger.error("file_store_local_read_failed", path=ref, error=str(exc))
        return None


def read_preferred(ref: str) -> bytes | None:
    """Mode "local": the local file is tried first; otherwise None (go to Yandex.Disk)."""
    return _read(ref) if _mode() == "local" else None


def read_fallback(ref: str) -> bytes | None:
    """Yandex.Disk failed: a local copy (modes "dual" and "local") saves the request."""
    return _read(ref) if _mode() in ("dual", "local") else None
