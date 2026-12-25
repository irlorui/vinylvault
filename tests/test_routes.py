"""API endpoint tests for all VinylVault routes."""

from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import duckdb
import pytest
from fastapi.testclient import TestClient
from spotipy.exceptions import SpotifyException

from src.backend.main import app
from src.etl.db import DuckDBClient
from tests.conftest import (
    _SAMPLE_DB_PLAYLISTS,
    _SAMPLE_DB_ROWS,
    SAMPLE_PLAYLIST_ID,
    SAMPLE_PLAYLIST_NAME,
    SAMPLE_TRACKS,
)

# ─── Shared valid playlist URI for ETL tests ─────────────────────────────────
# Must be a valid Spotify playlist ID (10-30 alphanumeric chars).
_VALID_PLAYLIST_URI = "spotify:playlist:37i9QTkLs1a2bcd3ef4g"

# ─── GET /api/reference-year ─────────────────────────────────────────────────


def test_reference_year_status(client):
    res = client.get("/api/reference-year")
    assert res.status_code == 200


def test_reference_year_in_range(client):
    year = client.get("/api/reference-year").json()["year"]
    assert 1960 <= year <= datetime.now().year


# ─── POST /api/players/init ──────────────────────────────────────────────────


def test_players_init_single(client):
    res = client.post("/api/players/init", json={"names": ["Alice"]})
    assert res.status_code == 200
    data = res.json()
    assert len(data["players"]) == 1
    assert data["players"][0]["name"] == "Alice"
    assert data["players"][0]["score"] == 1
    assert data["players"][0]["wildcards"] == 0
    assert data["current_player_index"] == 0


def test_players_init_multi(client):
    res = client.post("/api/players/init", json={"names": ["Alice", "Bob", "Carol"]})
    assert res.status_code == 200
    data = res.json()
    assert len(data["players"]) == 3
    assert [p["name"] for p in data["players"]] == ["Alice", "Bob", "Carol"]


def test_players_init_resets_index(client):
    client.post("/api/players/init", json={"names": ["Alice", "Bob"]})
    client.post("/api/turn/next")
    res = client.post("/api/players/init", json={"names": ["Alice", "Bob"]})
    assert res.json()["current_player_index"] == 0


# ─── POST /api/turn/next ─────────────────────────────────────────────────────


def test_turn_next_advances(client):
    client.post("/api/players/init", json={"names": ["Alice", "Bob"]})
    res = client.post("/api/turn/next")
    assert res.status_code == 200
    assert res.json()["current_player_index"] == 1


def test_turn_next_wraps(client):
    client.post("/api/players/init", json={"names": ["Alice", "Bob"]})
    client.post("/api/turn/next")
    res = client.post("/api/turn/next")
    assert res.json()["current_player_index"] == 0


# ─── POST /api/score/add ─────────────────────────────────────────────────────


def test_score_add_increments(client):
    client.post("/api/players/init", json={"names": ["Alice"]})
    res = client.post("/api/score/add")
    assert res.status_code == 200
    assert res.json()["players"][0]["score"] == 2


def test_score_add_targets_current_player(client):
    client.post("/api/players/init", json={"names": ["Alice", "Bob"]})
    client.post("/api/turn/next")  # now Bob's turn
    client.post("/api/score/add")
    res = client.post("/api/score/add")
    data = res.json()
    assert data["players"][0]["score"] == 1  # Alice unchanged
    assert data["players"][1]["score"] == 3  # Bob: reset(1) + add + add


def test_score_add_given_player_keeps_turn(client):
    client.post("/api/players/init", json={"names": ["Alice", "Bob"]})
    res = client.post("/api/score/add?player_index=1")
    assert res.status_code == 200
    data = res.json()
    assert [p["score"] for p in data["players"]] == [1, 2]
    assert data["current_player_index"] == 0


def test_score_add_player_index_zero_when_other_is_current(client):
    client.post("/api/players/init", json={"names": ["Alice", "Bob"]})
    client.post("/api/turn/next")  # now Bob's turn
    res = client.post("/api/score/add?player_index=0")
    data = res.json()
    assert [p["score"] for p in data["players"]] == [2, 1]
    assert data["current_player_index"] == 1


def test_score_add_unknown_player_returns_422(client):
    client.post("/api/players/init", json={"names": ["Alice", "Bob"]})
    res = client.post("/api/score/add?player_index=2")
    assert res.status_code == 422
    assert res.json()["detail"] == "Player not found."
    players = client.post("/api/turn/next").json()["players"]
    assert [p["score"] for p in players] == [1, 1]


def test_score_add_negative_player_index_returns_422(client):
    client.post("/api/players/init", json={"names": ["Alice", "Bob"]})
    res = client.post("/api/score/add?player_index=-1")
    assert res.status_code == 422
    players = client.post("/api/turn/next").json()["players"]
    assert [p["score"] for p in players] == [1, 1]


# ─── GET /api/song ───────────────────────────────────────────────────────────


def test_get_song_returns_track(client):
    res = client.get("/api/song")
    assert res.status_code == 200
    data = res.json()
    assert "track_id" in data
    assert "name" in data
    assert "artist" in data
    assert "year" in data


def test_get_song_track_in_sample_list(client):
    res = client.get("/api/song")
    track_ids = {t["id"] for t in SAMPLE_TRACKS}
    assert res.json()["track_id"] in track_ids


def test_get_song_404_when_no_tracks(mock_sp):
    mock_db = MagicMock()
    with (
        patch("src.backend.main.get_spotify_client", return_value=mock_sp),
        patch("src.backend.main.get_db_client", return_value=mock_db),
        patch("src.backend.main.close_db_client"),
        patch("src.backend.main.get_db_playlists", return_value=[]),
        patch("src.backend.main.get_playlist_tracks_for_game", return_value=[]),
        patch("src.backend.main.db_row_to_game_track", return_value={}),
    ):
        with TestClient(app) as c:
            res = c.get("/api/song")
    assert res.status_code == 404


# ─── GET /api/devices ────────────────────────────────────────────────────────


def test_get_devices_returns_list(client):
    res = client.get("/api/devices")
    assert res.status_code == 200
    assert isinstance(res.json(), list)


def test_get_devices_fields(client):
    device = client.get("/api/devices").json()[0]
    assert "device_id" in device
    assert "name" in device
    assert "is_active" in device


def test_get_devices_empty(mock_sp):
    mock_sp.devices.return_value = {"devices": []}
    mock_db = MagicMock()
    with (
        patch("src.backend.main.get_spotify_client", return_value=mock_sp),
        patch("src.backend.main.get_db_client", return_value=mock_db),
        patch("src.backend.main.close_db_client"),
        patch("src.backend.main.get_db_playlists", return_value=_SAMPLE_DB_PLAYLISTS),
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
            res = c.get("/api/devices")
    assert res.json() == []


# ─── PUT /api/device/{device_id} ─────────────────────────────────────────────


def test_set_device_returns_204(client):
    res = client.put("/api/device/dev1")
    assert res.status_code == 204


def test_set_device_updates_state(client):
    client.put("/api/device/dev42")
    assert client.app.state.device_id == "dev42"


# ─── POST /api/play/{track_id} ───────────────────────────────────────────────


def test_play_returns_503_without_device(client):
    res = client.post("/api/play/track1")
    assert res.status_code == 503


def test_play_returns_404_for_unknown_track(client):
    client.put("/api/device/dev1")
    res = client.post("/api/play/not_a_real_track")
    assert res.status_code == 404


def test_play_returns_204_with_device(client, mock_sp):
    client.put("/api/device/dev1")
    res = client.post("/api/play/track1")
    assert res.status_code == 204
    mock_sp.start_playback.assert_called_once_with(
        device_id="dev1", uris=["spotify:track:track1"]
    )


# ─── POST /api/pause ─────────────────────────────────────────────────────────


def test_pause_returns_204(client):
    res = client.post("/api/pause")
    assert res.status_code == 204


def test_pause_returns_403_on_premium_error(client, mock_sp):
    mock_sp.pause_playback.side_effect = SpotifyException(
        http_status=403, code=-1, msg="Premium required"
    )
    res = client.post("/api/pause")
    assert res.status_code == 403


# ─── POST /api/resume ────────────────────────────────────────────────────────


def test_resume_returns_204(client):
    res = client.post("/api/resume")
    assert res.status_code == 204


def test_resume_returns_403_on_premium_error(client, mock_sp):
    mock_sp.start_playback.side_effect = SpotifyException(
        http_status=403, code=-1, msg="Premium required"
    )
    res = client.post("/api/resume")
    assert res.status_code == 403


# ─── POST /api/wildcard/add ──────────────────────────────────────────────────


def test_wildcard_add_returns_one(client):
    client.post("/api/players/init", json={"names": ["Alice"]})
    res = client.post("/api/wildcard/add")
    assert res.status_code == 200
    assert res.json()["players"][0]["wildcards"] == 1


def test_wildcard_add_increments(client):
    client.post("/api/players/init", json={"names": ["Alice"]})
    client.post("/api/wildcard/add")
    res = client.post("/api/wildcard/add")
    assert res.json()["players"][0]["wildcards"] == 2


# ─── POST /api/wildcard/use ──────────────────────────────────────────────────


def test_wildcard_use_decrements(client):
    client.post("/api/players/init", json={"names": ["Alice"]})
    client.post("/api/wildcard/add")
    res = client.post("/api/wildcard/use")
    assert res.status_code == 200
    assert res.json()["players"][0]["wildcards"] == 0


def test_wildcard_use_returns_409_when_empty(client):
    client.post("/api/players/init", json={"names": ["Alice"]})
    res = client.post("/api/wildcard/use")
    assert res.status_code == 409


def test_wildcard_use_409_detail_message(client):
    client.post("/api/players/init", json={"names": ["Alice"]})
    res = client.post("/api/wildcard/use")
    assert res.status_code == 409
    assert res.json()["detail"] == "No wildcards available."


# ─── GET /api/song (played_ids exclusion) ────────────────────────────────────


def test_get_song_played_ids_excludes_already_served_tracks(client):
    # First call returns a track and records it in played_ids.
    first = client.get("/api/song").json()["track_id"]
    # Second call must return the other track (only 2 in SAMPLE_TRACKS).
    second = client.get("/api/song").json()["track_id"]
    assert first != second
    track_ids = {t["id"] for t in SAMPLE_TRACKS}
    assert first in track_ids
    assert second in track_ids


def test_get_song_returns_404_when_all_tracks_played(client):
    # Drain both tracks by fetching until the pool is exhausted.
    client.get("/api/song")
    client.get("/api/song")
    res = client.get("/api/song")
    assert res.status_code == 404


# ─── POST /api/players/init (additional) ────────────────────────────────────


def test_players_init_four_players(client):
    res = client.post("/api/players/init", json={"names": ["A", "B", "C", "D"]})
    assert res.status_code == 200
    assert len(res.json()["players"]) == 4


def test_players_init_rejects_empty_name(client):
    res = client.post("/api/players/init", json={"names": ["", "Alice"]})
    assert res.status_code == 422


def test_players_init_rejects_whitespace_name(client):
    res = client.post("/api/players/init", json={"names": ["   ", "Alice"]})
    assert res.status_code == 422


def test_players_init_reinit_with_fewer_players(client):
    client.post("/api/players/init", json={"names": ["Alice", "Bob", "Carol"]})
    res = client.post("/api/players/init", json={"names": ["Dave"]})
    data = res.json()
    assert len(data["players"]) == 1
    assert data["players"][0]["name"] == "Dave"
    assert data["current_player_index"] == 0


# ─── GET /api/playlists ──────────────────────────────────────────────────────


def test_get_playlists_returns_list(client):
    res = client.get("/api/playlists")
    assert res.status_code == 200
    assert isinstance(res.json(), list)


def test_get_playlists_fields(client):
    playlist = client.get("/api/playlists").json()[0]
    assert "playlist_id" in playlist
    assert "name" in playlist


def test_get_playlists_name_matches_mock(client):
    playlist = client.get("/api/playlists").json()[0]
    assert playlist["name"] == SAMPLE_PLAYLIST_NAME


# ─── GET /api/song (playlists filter) ────────────────────────────────────────


def test_get_song_empty_playlists_param_falls_back_to_all_tracks(client):
    res = client.get("/api/song?playlists=")
    assert res.status_code == 200
    assert res.json()["track_id"] in {t["id"] for t in SAMPLE_TRACKS}


def test_get_song_comma_only_playlists_param_returns_404(client):
    res = client.get("/api/song?playlists=,")
    assert res.status_code == 404


def test_get_song_with_valid_playlist_filter(client):
    playlist_id = client.get("/api/playlists").json()[0]["playlist_id"]
    res = client.get(f"/api/song?playlists={playlist_id}")
    assert res.status_code == 200
    assert res.json()["track_id"] in {t["id"] for t in SAMPLE_TRACKS}


def test_get_song_with_unknown_playlist_returns_404(client):
    res = client.get("/api/song?playlists=nonexistent_playlist")
    assert res.status_code == 404


# ─── GET /api/reference-year (per-request year computation) ─────────────────


def test_reference_year_is_computed_per_request(client):
    """Year must be between 1960 and now — not a frozen module-load value."""
    current_year = datetime.now().year
    years = {client.get("/api/reference-year").json()["year"] for _ in range(10)}
    assert all(1960 <= y <= current_year for y in years)


# ─── GET /api/song (playlist filter detail) ──────────────────────────────────


def test_get_song_playlist_filter_returns_track_from_that_playlist(client):
    """Tracks returned when filtering by the sample playlist ID must come
    from SAMPLE_TRACKS, not from an empty set."""
    res = client.get(f"/api/song?playlists={SAMPLE_PLAYLIST_ID}")
    assert res.status_code == 200
    assert res.json()["track_id"] in {t["id"] for t in SAMPLE_TRACKS}


# ─── POST /api/play/{track_id} (unknown track) ───────────────────────────────


def test_play_unknown_track_returns_404(client):
    """Requesting playback for a track ID not in the active pool must 404."""
    client.put("/api/device/dev1")
    res = client.post("/api/play/not_in_any_playlist")
    assert res.status_code == 404
    assert "Track" in res.json()["detail"]


# ─── _players_response helper ────────────────────────────────────────────────


def test_players_response_helper_shape():
    from src.backend.main import _players_response
    from src.backend.score import GamePlayers

    gp = GamePlayers()
    gp.init(["Alice", "Bob"])
    gp.next_turn()
    result = _players_response(gp)
    assert result.current_player_index == 1
    assert result.players[0].name == "Alice"
    assert result.players[0].score == 1
    assert result.players[0].wildcards == 0
    assert result.players[1].name == "Bob"


# ─── POST /api/game/filter ───────────────────────────────────────────────────


def test_game_filter_empty_body_clears_filter(client):
    """Empty filter body sets filtered_track_ids to None (no filter)."""
    res = client.post("/api/game/filter", json={})
    assert res.status_code == 204
    assert client.app.state.filtered_track_ids is None


def test_game_filter_with_genres_sets_filtered_ids(client):
    """Non-empty filter body calls get_filtered_track_uris and stores the result."""
    track_ids = ["track1", "track2"]
    with patch(
        "src.backend.main.get_filtered_track_uris", return_value=track_ids
    ) as mock_filter:
        res = client.post(
            "/api/game/filter",
            json={
                "genres": ["rock"],
                "year_from": None,
                "year_to": None,
                "playlist_ids": [],
            },
        )
    assert res.status_code == 204
    mock_filter.assert_called_once()
    assert client.app.state.filtered_track_ids == {"track1", "track2"}


def test_game_filter_with_year_range_sets_filtered_ids(client):
    """Year-range filter stores the result set from get_filtered_track_uris."""
    with patch("src.backend.main.get_filtered_track_uris", return_value=["track1"]):
        res = client.post(
            "/api/game/filter",
            json={"genres": [], "year_from": 1970, "year_to": 1980, "playlist_ids": []},
        )
    assert res.status_code == 204
    assert client.app.state.filtered_track_ids == {"track1"}


# ─── GET /api/song (filtered_track_ids active) ───────────────────────────────


def test_get_song_respects_filtered_track_ids(client):
    """When filtered_track_ids is set, only those tracks are returned."""
    # Allow only track1
    client.app.state.filtered_track_ids = {"track1"}
    res = client.get("/api/song")
    assert res.status_code == 200
    assert res.json()["track_id"] == "track1"


def test_get_song_filtered_track_ids_empty_set_returns_404(client):
    """An active filter that matches zero tracks returns 404."""
    client.app.state.filtered_track_ids = set()
    res = client.get("/api/song")
    assert res.status_code == 404


# ─── POST /api/etl/run ───────────────────────────────────────────────────────


def test_etl_run_returns_202(client):
    """POST /api/etl/run with a valid playlist URI returns 202 Accepted."""
    with patch("src.backend.main.run_etl"):
        res = client.post(
            "/api/etl/run",
            json={"playlist_uris": [_VALID_PLAYLIST_URI]},
        )
    assert res.status_code == 202
    data = res.json()
    assert data["status"] == "running"
    assert data["tracks_upserted"] == 0


def test_etl_run_returns_409_when_already_running(client):
    """POST /api/etl/run while status is 'running' returns 409."""
    client.app.state.etl_status["status"] = "running"
    res = client.post(
        "/api/etl/run",
        json={"playlist_uris": [_VALID_PLAYLIST_URI]},
    )
    assert res.status_code == 409
    assert "already in progress" in res.json()["detail"]
    # Restore for other tests
    client.app.state.etl_status["status"] = "idle"


# ─── GET /api/etl/status ─────────────────────────────────────────────────────


def test_etl_status_returns_current_state(client):
    """GET /api/etl/status reflects the current etl_status dict."""
    client.app.state.etl_status = {
        "status": "done",
        "playlists_processed": 3,
        "tracks_upserted": 120,
        "error": None,
        "started_at": None,
        "finished_at": None,
    }
    res = client.get("/api/etl/status")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "done"
    assert data["playlists_processed"] == 3
    assert data["tracks_upserted"] == 120


def test_etl_status_idle_on_startup(client):
    """Fresh client has etl_status set to 'idle'."""
    # Re-set to known state before checking
    client.app.state.etl_status = {
        "status": "idle",
        "playlists_processed": 0,
        "tracks_upserted": 0,
        "error": None,
        "started_at": None,
        "finished_at": None,
    }
    res = client.get("/api/etl/status")
    assert res.status_code == 200
    assert res.json()["status"] == "idle"


# ─── POST /api/playlists/import ──────────────────────────────────────────────


def test_import_playlist_returns_202(client):
    """POST /api/playlists/import with a valid URI returns 202."""
    with (
        patch("src.backend.main.append_playlist_id"),
        patch("src.backend.main.run_etl"),
    ):
        res = client.post(
            "/api/playlists/import",
            json={"playlist_uri": _VALID_PLAYLIST_URI},
        )
    assert res.status_code == 202
    assert res.json()["status"] == "running"


def test_import_playlist_returns_409_when_already_running(client):
    """POST /api/playlists/import while ETL is running returns 409."""
    client.app.state.etl_status["status"] = "running"
    res = client.post(
        "/api/playlists/import",
        json={"playlist_uri": _VALID_PLAYLIST_URI},
    )
    assert res.status_code == 409
    # Restore
    client.app.state.etl_status["status"] = "idle"


def test_import_playlist_returns_422_for_invalid_uri(client):
    """POST /api/playlists/import with a bad URI returns 422."""
    res = client.post(
        "/api/playlists/import",
        json={"playlist_uri": "not-a-valid-uri"},
    )
    assert res.status_code == 422


def test_import_playlist_appends_to_csv(client):
    """POST /api/playlists/import calls append_playlist_id with the extracted ID."""
    with (
        patch("src.backend.main.append_playlist_id") as mock_append,
        patch("src.backend.main.run_etl"),
    ):
        client.post(
            "/api/playlists/import",
            json={"playlist_uri": _VALID_PLAYLIST_URI},
        )
    mock_append.assert_called_once()


# ─── POST /api/playlists/activate ────────────────────────────────────────────


def test_activate_playlist_returns_404_when_not_in_db(client):
    """Activating a playlist ID not in DuckDB returns 404."""
    with patch(
        "src.backend.main.get_db_playlists",
        return_value=[],
    ):
        res = client.post(
            "/api/playlists/activate",
            json={"playlist_id": "nonexistent_playlist"},
        )
    assert res.status_code == 404
    assert "not found" in res.json()["detail"].lower()


def test_activate_playlist_adds_new_tracks(client):
    """Activating a playlist merges new tracks into app.state.tracks."""
    new_playlist_id = "new_playlist_xyz"
    new_db_playlists = [
        {
            "playlist_id": new_playlist_id,
            "name": "New Playlist",
            "etl_run_at": "2024-01-01",
        },
    ]
    new_db_rows = [
        {
            "track_id": "track99",
            "name": "New Song",
            "artists": ["New Artist"],
            "release_year": 2000,
        },
    ]

    def db_row_to_track(row):
        return {
            "id": row["track_id"],
            "name": row["name"],
            "artists": [{"name": a} for a in (row.get("artists") or [])],
            "album": {"release_date": f"{row['release_year']}-01-01"},
        }

    initial_track_count = len(client.app.state.tracks)

    with (
        patch("src.backend.main.get_db_playlists", return_value=new_db_playlists),
        patch(
            "src.backend.main.get_playlist_tracks_for_game", return_value=new_db_rows
        ),
        patch("src.backend.main.db_row_to_game_track", side_effect=db_row_to_track),
    ):
        res = client.post(
            "/api/playlists/activate",
            json={"playlist_id": new_playlist_id},
        )

    assert res.status_code == 200
    data = res.json()
    assert data["tracks_added"] == 1
    assert data["total_active_tracks"] == initial_track_count + 1


def test_activate_playlist_deduplicates_existing_tracks(client):
    """Re-activating the sample playlist adds zero new tracks (all already present)."""
    with (
        patch("src.backend.main.get_db_playlists", return_value=_SAMPLE_DB_PLAYLISTS),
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
                "album": {"release_date": f"{row['release_year']}-01-01"},
            },
        ),
    ):
        res = client.post(
            "/api/playlists/activate",
            json={"playlist_id": SAMPLE_PLAYLIST_ID},
        )

    assert res.status_code == 200
    assert res.json()["tracks_added"] == 0


def test_activate_playlist_registers_new_playlist_in_state(client):
    """Activating a new playlist adds it to app.state.playlists."""
    new_playlist_id = "brand_new_playlist"
    new_db_playlists = [
        {
            "playlist_id": new_playlist_id,
            "name": "Brand New",
            "etl_run_at": "2024-01-01",
        },
    ]

    initial_count = len(client.app.state.playlists)

    with (
        patch("src.backend.main.get_db_playlists", return_value=new_db_playlists),
        patch("src.backend.main.get_playlist_tracks_for_game", return_value=[]),
        patch("src.backend.main.db_row_to_game_track", side_effect=lambda row: row),
    ):
        res = client.post(
            "/api/playlists/activate",
            json={"playlist_id": new_playlist_id},
        )

    assert res.status_code == 200
    assert len(client.app.state.playlists) == initial_count + 1
    pl_ids = [p.playlist_id for p in client.app.state.playlists]
    assert new_playlist_id in pl_ids


# ─── DELETE /api/songs/{track_uri} ───────────────────────────────────────────


def test_delete_song_returns_204(client):
    with patch("src.backend.main.delete_track", return_value=True):
        res = client.delete("/api/songs/track1")
    assert res.status_code == 204


def test_delete_song_returns_404_when_not_found(client):
    with patch("src.backend.main.delete_track", return_value=False):
        res = client.delete("/api/songs/no_such_track")
    assert res.status_code == 404


def test_delete_song_removes_from_state(client):
    with patch("src.backend.main.delete_track", return_value=True):
        client.delete("/api/songs/track1")
    assert not any(t["id"] == "track1" for t in client.app.state.tracks)


def test_delete_song_removes_from_tracks_by_playlist(client):
    with patch("src.backend.main.delete_track", return_value=True):
        client.delete("/api/songs/track1")
    for tracks in client.app.state.tracks_by_playlist.values():
        assert not any(t["id"] == "track1" for t in tracks)


def test_delete_song_discards_from_played_ids(client):
    client.app.state.played_ids = {"track1", "track2"}
    with patch("src.backend.main.delete_track", return_value=True):
        client.delete("/api/songs/track1")
    assert "track1" not in client.app.state.played_ids
    assert "track2" in client.app.state.played_ids


# ─── DELETE /api/playlists/{playlist_uri} ────────────────────────────────────


def test_delete_playlist_returns_204(client):
    with patch("src.backend.main.delete_playlist", return_value=True):
        res = client.delete(f"/api/playlists/{SAMPLE_PLAYLIST_ID}")
    assert res.status_code == 204


def test_delete_playlist_returns_404_when_not_found(client):
    with patch("src.backend.main.delete_playlist", return_value=False):
        res = client.delete("/api/playlists/no_such_playlist")
    assert res.status_code == 404


def test_delete_playlist_removes_from_state_playlists(client):
    with patch("src.backend.main.delete_playlist", return_value=True):
        client.delete(f"/api/playlists/{SAMPLE_PLAYLIST_ID}")
    pl_ids = [p.playlist_id for p in client.app.state.playlists]
    assert SAMPLE_PLAYLIST_ID not in pl_ids


def test_delete_playlist_removes_key_from_tracks_by_playlist(client):
    with patch("src.backend.main.delete_playlist", return_value=True):
        client.delete(f"/api/playlists/{SAMPLE_PLAYLIST_ID}")
    assert SAMPLE_PLAYLIST_ID not in client.app.state.tracks_by_playlist


def test_delete_playlist_orphaned_tracks_removed_from_state(client):
    """Tracks that belonged only to the deleted playlist are removed from app.state.tracks."""  # noqa: E501
    with patch("src.backend.main.delete_playlist", return_value=True):
        client.delete(f"/api/playlists/{SAMPLE_PLAYLIST_ID}")
    assert client.app.state.tracks == []


def test_delete_playlist_orphaned_played_ids_discarded(client):
    client.app.state.played_ids = {"track1", "track2"}
    with patch("src.backend.main.delete_playlist", return_value=True):
        client.delete(f"/api/playlists/{SAMPLE_PLAYLIST_ID}")
    assert client.app.state.played_ids == set()


# ─── POST /api/songs/{track_uri}/report ──────────────────────────────────────

_REPORT_URL = "/api/songs/track1/report"


@pytest.fixture
def mock_record():
    """Replace record_report so no database or script is touched."""
    with patch("src.backend.main.record_report", return_value=True) as mock:
        yield mock


@pytest.fixture
def cached_client(client):
    """Client whose two caches hold separate dicts for every track."""
    state = client.app.state
    state.tracks = deepcopy(state.tracks)
    state.tracks_by_playlist = {
        SAMPLE_PLAYLIST_ID: deepcopy(state.tracks),
        "other": deepcopy(state.tracks),
    }
    state.played_ids = {"track1"}
    state.filtered_track_ids = {"track1", "track2"}
    return client


def _cached_lists(client):
    state = client.app.state
    return [state.tracks, *state.tracks_by_playlist.values()]


def _current_year():
    return datetime.now(timezone.utc).year


@pytest.mark.parametrize(
    "year", [1899, _current_year() + 1, 1975.5, 1975.0, "1975", "abc", True, None]
)
def test_report_correct_rejects_invalid_year(client, mock_record, year):
    res = client.post(_REPORT_URL, json={"action": "correct", "year": year})
    assert res.status_code == 422
    assert "ear" in res.json()["detail"][0]["msg"]
    mock_record.assert_not_called()


@pytest.mark.parametrize(
    "body",
    [
        {"action": "correct"},
        {"action": "delete", "year": 1975},
        {"action": "review", "year": 1975},
        {"action": "archive"},
        {},
    ],
)
def test_report_rejects_invalid_body(client, mock_record, body):
    res = client.post(_REPORT_URL, json=body)
    assert res.status_code == 422
    mock_record.assert_not_called()


@pytest.mark.parametrize("year", [1900, _current_year()])
def test_report_correct_accepts_boundary_years(client, mock_record, year):
    res = client.post(_REPORT_URL, json={"action": "correct", "year": year})
    assert res.status_code == 204
    assert mock_record.call_args.args[2:] == ("track1", "correct", year)


def test_report_correct_updates_every_cache(cached_client, mock_record):
    res = cached_client.post(_REPORT_URL, json={"action": "correct", "year": 1969})
    assert res.status_code == 204
    for tracks in _cached_lists(cached_client):
        dates = {t["id"]: t["album"]["release_date"] for t in tracks}
        assert dates == {"track1": "1969-01-01", "track2": "1991-01-01"}
    assert cached_client.app.state.played_ids == {"track1"}
    assert cached_client.app.state.filtered_track_ids == {"track1", "track2"}

    cached_client.app.state.played_ids = {"track2"}
    assert cached_client.get("/api/song").json()["year"] == "1969"


@pytest.mark.parametrize("action", ["delete", "review"])
def test_report_removes_track_from_every_cache(cached_client, mock_record, action):
    res = cached_client.post(_REPORT_URL, json={"action": action})
    assert res.status_code == 204
    for tracks in _cached_lists(cached_client):
        assert [t["id"] for t in tracks] == ["track2"]
    assert cached_client.app.state.played_ids == set()
    assert cached_client.app.state.filtered_track_ids == {"track2"}


def test_report_returns_404_for_unknown_track(cached_client, mock_record):
    mock_record.return_value = False
    res = cached_client.post(_REPORT_URL, json={"action": "delete"})
    assert res.status_code == 404
    assert all(len(tracks) == 2 for tracks in _cached_lists(cached_client))


def test_report_returns_409_while_etl_runs(client, mock_record):
    client.app.state.etl_status["status"] = "running"
    res = client.post(_REPORT_URL, json={"action": "delete"})
    assert res.status_code == 409
    assert isinstance(res.json()["detail"], str)
    mock_record.assert_not_called()


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (OSError("disk full"), 500),
        (duckdb.Error("conflict"), 500),
        (UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad byte"), 500),
        (ValueError("Unsafe track ID"), 422),
    ],
)
def test_report_failure_keeps_caches(cached_client, mock_record, error, status):
    mock_record.side_effect = error
    res = cached_client.post(_REPORT_URL, json={"action": "delete"})
    assert res.status_code == status
    assert isinstance(res.json()["detail"], str)
    assert all(len(tracks) == 2 for tracks in _cached_lists(cached_client))


def test_report_writes_database_and_script(cached_client, tmp_path):
    """The route, record_report, DuckDB and the script work together."""
    db = DuckDBClient(database_path=":memory:")
    db.run_migrations()
    db.connection.execute(
        "INSERT INTO raw.tracks (id, track_uri, name, release_year)"
        " VALUES (1, 'track1', 'Bohemian Rhapsody', 1994)"
    )
    script = tmp_path / "reported_songs.sql"
    with (
        patch("src.backend.main.get_db_client", return_value=db),
        patch("src.backend.main.get_settings") as settings,
    ):
        settings.return_value.reported_songs_sql_path = script
        res = cached_client.post(_REPORT_URL, json={"action": "correct", "year": 1975})

    assert res.status_code == 204
    row = db.connection.execute(
        "SELECT release_year, status FROM raw.tracks WHERE track_uri = 'track1'"
    ).fetchone()
    db.close()
    assert row == (1975, "reviewed")
    assert "release_year = 1975" in script.read_text("utf-8")


# ─── GET /api/environment ────────────────────────────────────────────────────


@pytest.mark.parametrize("is_dev", [True, False])
def test_environment_reports_dev_flag(client, is_dev):
    with patch("src.backend.main.get_settings") as settings:
        settings.return_value.is_dev = is_dev
        res = client.get("/api/environment")
    assert res.status_code == 200
    assert res.json() == {"is_dev": is_dev}
