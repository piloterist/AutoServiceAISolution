"""Local file storage next to Yandex.Disk: dual write and local-first reads."""

import pytest

from app.core.config import get_settings
from app.services import file_store


@pytest.fixture()
def store(tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_local_dir", str(tmp_path))

    def set_mode(mode: str) -> None:
        monkeypatch.setattr(settings, "storage_mode", mode)

    return set_mode, tmp_path


def test_mode_yandex_is_the_default_and_does_nothing(store) -> None:
    set_mode, root = store
    assert get_settings().storage_mode == "yandex"
    assert file_store.mirror_write("disk:/Bays/b/e.jpg", b"x") is False
    assert not any(root.iterdir())
    assert file_store.read_preferred("disk:/Bays/b/e.jpg") is None
    assert file_store.read_fallback("disk:/Bays/b/e.jpg") is None


def test_dual_writes_locally_and_keeps_reading_yandex_first(store) -> None:
    set_mode, root = store
    set_mode("dual")
    assert file_store.mirror_write("disk:/Bays/b/e.jpg", b"frame") is True
    assert (root / "Bays" / "b" / "e.jpg").read_bytes() == b"frame"
    assert file_store.read_preferred("disk:/Bays/b/e.jpg") is None  # Yandex first
    assert file_store.read_fallback("disk:/Bays/b/e.jpg") == b"frame"  # Yandex failed: local


def test_local_mode_reads_the_local_copy_first(store) -> None:
    set_mode, root = store
    set_mode("local")
    file_store.mirror_write("/Calls/19.12.2026/audio/a.mp3", b"audio")  # a path without "disk:"
    assert (root / "Calls" / "19.12.2026" / "audio" / "a.mp3").is_file()
    assert file_store.read_preferred("disk:/Calls/19.12.2026/audio/a.mp3") == b"audio"
    assert file_store.read_preferred("disk:/Calls/19.12.2026/audio/missing.mp3") is None


def test_unsafe_paths_and_a_missing_folder_are_ignored(store, monkeypatch) -> None:
    set_mode, root = store
    set_mode("dual")
    assert file_store.mirror_write("disk:/Bays/../../evil.jpg", b"x") is False
    assert file_store.local_path("disk:/") is None
    monkeypatch.setattr(get_settings(), "storage_local_dir", None)
    assert file_store.mirror_write("disk:/Bays/b/e.jpg", b"x") is False
    assert file_store.read_fallback("disk:/Bays/b/e.jpg") is None


def test_an_unknown_mode_behaves_like_yandex(store) -> None:
    set_mode, root = store
    set_mode("something-else")
    assert file_store.mirror_write("disk:/Bays/b/e.jpg", b"x") is False
