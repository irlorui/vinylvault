"""Shared fixtures for VinylVault tests."""

from unittest.mock import MagicMock, patch

import pytest
import spotipy
from fastapi.testclient import TestClient

from src.backend.main import app

SAMPLE_PLAYLIST_ID = "playlist_abc"
SAMPLE_PLAYLIST_NAME = "Test Playlist"

# Game-track format expected by the route layer:
# {id, name, artists: [{name}], album: {release_date}}
SAMPLE_TRACKS = [
    {
        "id": "track1",
        "name": "Bohemian Rhapsody",
        "artists": [{"name": "Queen"}],
        "album": {"release_date": "1975-10-31"},
    },
    {
        "id": "track2",
        "name": "Smells Like Teen Spirit",
        "artists": [{"name": "Nirvana"}],
        "album": {"release_date": "1991-09-10"},
    },
]

# DB-row format returned by get_playlist_tracks_for_game before transformation.
# db_row_to_game_track maps: track_id → id, release_year → album.release_date prefix.
_SAMPLE_DB_ROWS = [
    {
        "track_id": "track1",
        "name": "Bohemian Rhapsody",
        "artists": ["Queen"],
        "release_year": 1975,
    },
    {
        "track_id": "track2",
        "name": "Smells Like Teen Spirit",
        "artists": ["Nirvana"],
        "release_year": 1991,
    },
]

_SAMPLE_DB_PLAYLISTS = [
    {
        "playlist_id": SAMPLE_PLAYLIST_ID,
        "name": SAMPLE_PLAYLIST_NAME,
        "etl_run_at": "2024-01-01",
    }
]


@pytest.fixture
def mock_sp():
    """Mock spotipy.Spotify with a single active device."""
    sp = MagicMock(spec=spotipy.Spotify)
    sp.devices.return_value = {
        "devices": [{"id": "dev1", "name": "My Speaker", "is_active": True}]
    }
    return sp


@pytest.fixture
def client(mock_sp):
    """TestClient with lifespan mocked — no real Spotify or DuckDB calls.

    Patches all lifespan dependencies so TestClient can start without a real
    DuckDB database or Spotify credentials. app.state is populated with
    SAMPLE_TRACKS under SAMPLE_PLAYLIST_ID.
    """
    mock_db = MagicMock()

    with (
        patch("src.backend.main.get_spotify_client", return_value=mock_sp),
        patch("src.backend.main.get_db_client", return_value=mock_db),
        patch("src.backend.main.close_db_client"),
        patch(
            "src.backend.main.get_db_playlists",
            return_value=_SAMPLE_DB_PLAYLISTS,
        ),
        patch(
            "src.backend.main.get_playlist_tracks_for_game",
            return_value=_SAMPLE_DB_ROWS,
        ),
        patch(
            "src.backend.main.db_row_to_game_track",
            side_effect=lambda row: {
                "id": row["track_id"],
                "name": row["name"],
                "artists": [{"name": a} for a in (row.get("artists") or [])],
                "album": {
                    "release_date": f"{row['release_year']}-01-01"
                    if row.get("release_year")
                    else ""
                },
            },
        ),
    ):
        with TestClient(app) as c:
            yield c
