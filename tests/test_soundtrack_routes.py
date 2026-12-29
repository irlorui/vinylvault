"""Tests for the soundtrack round routes and the soundtrack song pool."""

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from src.backend.config import get_settings
from src.backend.main import app
from src.etl.db import DuckDBClient


def _track(track_id, image_url=None, media_title=None):
    """Return a game-format track."""
    return {
        "id": track_id,
        "name": f"Song {track_id}",
        "artists": [{"name": "Composer"}],
        "album": {
            "release_date": "1994-01-01",
            "name": "Score",
            "image_url": image_url,
        },
        "media_title": media_title,
    }


def _load(normal, soundtrack):
    """Replace the cached playlists; a `soundtrack` of None leaves it unloaded."""
    by_playlist = {"normal": normal}
    if soundtrack is not None:
        by_playlist[get_settings().soundtrack_playlist_id] = soundtrack
    app.state.tracks_by_playlist = by_playlist
    app.state.tracks = list(
        {t["id"]: t for tracks in by_playlist.values() for t in tracks}.values()
    )


def _drain(client, url="/api/song"):
    """Request songs until the route gives 404; return the served IDs."""
    served = []
    for _ in range(20):
        response = client.get(url)
        if response.status_code == 404:
            return set(served)
        served.append(response.json()["track_id"])
    pytest.fail("The pool never ran out")


def test_soundtrack_song_fields(client):
    """The response adds the cover and media title to the track fields."""
    _load([], [_track("s1", "https://img/s1", "The Film")])

    assert client.get("/api/soundtrack/song").json() == {
        "track_id": "s1",
        "name": "Song s1",
        "artist": "Composer",
        "album": "Score",
        "year": "1994",
        "image_url": "https://img/s1",
        "media_title": "The Film",
    }


def test_soundtrack_song_null_fields(client):
    """A song without cover or media title returns nulls."""
    _load([], [_track("s1")])

    data = client.get("/api/soundtrack/song").json()

    assert data["image_url"] is None
    assert data["media_title"] is None


def test_soundtrack_songs_are_not_repeated(client):
    """Each soundtrack song is served once, then 404."""
    _load([_track("n1")], [_track("s1"), _track("s2")])

    assert _drain(client, "/api/soundtrack/song") == {"s1", "s2"}
    response = client.get("/api/soundtrack/song")
    assert response.json()["detail"] == "No soundtrack songs left."


def test_soundtrack_song_playlist_not_loaded(client):
    """Without the soundtrack playlist the route gives a clear 404."""
    _load([_track("n1")], None)

    response = client.get("/api/soundtrack/song")

    assert response.status_code == 404
    assert "not loaded" in response.json()["detail"]


def test_soundtrack_song_ignores_catalog_filter(client):
    """The catalog filter does not restrict soundtrack rounds."""
    _load([_track("n1")], [_track("s1")])
    app.state.filtered_track_ids = {"n1"}

    assert client.get("/api/soundtrack/song").json()["track_id"] == "s1"


def test_played_ids_shared_with_normal_songs(client):
    """A song served by one route is not served again by the other."""
    both = _track("b1")
    _load([], [both])
    assert client.get("/api/soundtrack/song").json()["track_id"] == "b1"
    assert client.get("/api/song").status_code == 404

    app.state.played_ids = set()
    assert client.get("/api/song").json()["track_id"] == "b1"
    assert client.get("/api/soundtrack/song").status_code == 404


@pytest.mark.parametrize(
    "url",
    [
        "/api/song",
        f"/api/song?playlists=normal,{get_settings().soundtrack_playlist_id}",
    ],
)
def test_normal_songs_leave_out_soundtrack(client, url):
    """Soundtrack songs are excluded, including one also in a normal playlist."""
    _load([_track("n1"), _track("both")], [_track("both"), _track("s1")])

    assert _drain(client, url) == {"n1"}


@pytest.mark.parametrize("selection", ["playlists", "filter"])
def test_soundtrack_only_selection_is_played(client, selection):
    """A selection with nothing but soundtrack songs is served normally."""
    _load([_track("n1")], [_track("s1"), _track("s2")])
    url = "/api/song"
    if selection == "playlists":
        url += f"?playlists={get_settings().soundtrack_playlist_id}"
    else:
        app.state.filtered_track_ids = {"s1", "s2"}

    assert _drain(client, url) == {"s1", "s2"}


def test_exhausted_normal_pool_does_not_serve_soundtrack(client):
    """Running out of normal songs gives 404, not soundtrack songs."""
    _load([_track("n1")], [_track("s1")])
    assert client.get("/api/song").json()["track_id"] == "n1"

    assert client.get("/api/song").status_code == 404
    assert app.state.played_ids == {"n1"}


def test_startup_migrates_an_old_database(mock_sp):
    """A database without the new columns is migrated before tracks are loaded."""
    db = DuckDBClient(database_path=":memory:")
    db.run_migrations()
    con = db.connection
    con.execute("ALTER TABLE raw.tracks DROP COLUMN album_image_url")
    con.execute("ALTER TABLE raw.tracks DROP COLUMN media_title")
    con.execute(
        "INSERT INTO raw.playlists (id, playlist_uri, name) VALUES (1, 'pl', 'P')"
    )
    con.execute(
        "INSERT INTO raw.tracks (id, track_uri, name, release_year)"
        " VALUES (1, 't1', 'Old', 1990)"
    )
    con.execute("INSERT INTO raw.playlist_tracks VALUES (1, 1, 0)")

    with (
        patch("src.backend.main.get_spotify_client", return_value=mock_sp),
        patch("src.backend.main.get_db_client", return_value=db),
        patch("src.backend.main.close_db_client", MagicMock()),
        TestClient(app),
    ):
        assert [t["id"] for t in app.state.tracks] == ["t1"]
    db.close()
