"""Unit tests for config.py Settings and get_settings."""

import pytest

from src.backend.config import Settings, get_settings


def test_playlist_id_list_single():
    """Single ID string returns a one-element list."""
    s = Settings(playlist_ids="abc123")
    assert s.playlist_id_list() == ["abc123"]


def test_playlist_id_list_multiple():
    """Comma-separated IDs are split and stripped."""
    s = Settings(playlist_ids="abc,def, ghi ")
    assert s.playlist_id_list() == ["abc", "def", "ghi"]


def test_playlist_id_list_skips_empty_segments():
    """Empty segments (double commas, leading/trailing) are dropped."""
    s = Settings(playlist_ids=",abc,,def,")
    assert s.playlist_id_list() == ["abc", "def"]


def test_get_settings_returns_settings_instance():
    """get_settings() returns a Settings object (cached singleton)."""
    result = get_settings()
    assert isinstance(result, Settings)


def test_get_settings_is_cached():
    """Repeated calls return the same cached object."""
    assert get_settings() is get_settings()


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("data/dev/vinylvault.duckdb", True),
        ("data/exe/vinylvault.duckdb", False),
        ("/srv/vinylvault/data/dev/vinylvault.duckdb", True),
        ("data/vinylvault.duckdb", False),
    ],
)
def test_is_dev_follows_database_folder(path, expected):
    """is_dev is true only when the database's folder is named dev."""
    assert Settings(duckdb_filepath=path).is_dev is expected
