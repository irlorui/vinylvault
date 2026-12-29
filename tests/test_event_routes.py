"""Tests for the event round routes and the event playlists' song pools."""

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from src.backend.config import get_settings
from src.backend.main import app
from src.etl.db import DuckDBClient

SOUNDTRACK = get_settings().soundtrack_playlist_id
CLASSICAL = get_settings().classical_playlist_id

# (URL, playlist ID, name used in error messages)
EVENTS = [
    pytest.param("/api/soundtrack/song", SOUNDTRACK, "soundtrack", id="soundtrack"),
    pytest.param("/api/classical/song", CLASSICAL, "classical", id="classical"),
]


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


def _load(normal, events=None):
    """Replace the cached playlists with `normal` and `{playlist ID: tracks}`."""
    by_playlist = {"normal": normal, **(events or {})}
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


@pytest.mark.parametrize("url, playlist_id, label", EVENTS)
def test_event_song_fields(client, url, playlist_id, label):
    """The response adds the cover and media title to the track fields."""
    _load([], {playlist_id: [_track("e1", "https://img/e1", "The Answer")]})

    assert client.get(url).json() == {
        "track_id": "e1",
        "name": "Song e1",
        "artist": "Composer",
        "album": "Score",
        "year": "1994",
        "image_url": "https://img/e1",
        "media_title": "The Answer",
    }


@pytest.mark.parametrize("url, playlist_id, label", EVENTS)
def test_event_song_null_fields(client, url, playlist_id, label):
    """A song without cover or media title returns nulls."""
    _load([], {playlist_id: [_track("e1")]})

    data = client.get(url).json()

    assert data["image_url"] is None
    assert data["media_title"] is None


@pytest.mark.parametrize("url, playlist_id, label", EVENTS)
def test_event_songs_are_not_repeated(client, url, playlist_id, label):
    """Each event song is served once, then 404."""
    _load([_track("n1")], {playlist_id: [_track("e1"), _track("e2")]})

    assert _drain(client, url) == {"e1", "e2"}
    assert client.get(url).json()["detail"] == f"No {label} songs left."


@pytest.mark.parametrize("url, playlist_id, label", EVENTS)
def test_event_playlist_not_loaded(client, url, playlist_id, label):
    """Without its playlist the route gives a clear 404."""
    _load([_track("n1")])

    response = client.get(url)

    assert response.status_code == 404
    assert response.json()["detail"] == (
        f"{label.capitalize()} playlist not loaded. Sync it with the ETL first."
    )


@pytest.mark.parametrize("url, playlist_id, label", EVENTS)
def test_blank_event_playlist_is_not_loaded(
    client, monkeypatch, url, playlist_id, label
):
    """A blank setting counts as not loaded, even with a blank key cached."""
    monkeypatch.setattr(get_settings(), f"{label}_playlist_id", "")
    _load([_track("n1")], {"": [_track("e1")]})

    response = client.get(url)

    assert response.status_code == 404
    assert "not loaded" in response.json()["detail"]


@pytest.mark.parametrize("url, playlist_id, label", EVENTS)
def test_event_song_ignores_catalog_filter(client, url, playlist_id, label):
    """The catalog filter does not restrict event rounds."""
    _load([_track("n1")], {playlist_id: [_track("e1")]})
    app.state.filtered_track_ids = {"n1"}

    assert client.get(url).json()["track_id"] == "e1"


@pytest.mark.parametrize("url, playlist_id, label", EVENTS)
def test_played_ids_shared_with_normal_songs(client, url, playlist_id, label):
    """A song served by one route is not served again by the other."""
    _load([], {playlist_id: [_track("b1")]})
    assert client.get(url).json()["track_id"] == "b1"
    assert client.get("/api/song").status_code == 404

    app.state.played_ids = set()
    assert client.get("/api/song").json()["track_id"] == "b1"
    assert client.get(url).status_code == 404


def test_played_ids_shared_between_events(client):
    """A song in both event playlists is served by only one event."""
    _load([], {SOUNDTRACK: [_track("b1")], CLASSICAL: [_track("b1")]})

    assert client.get("/api/classical/song").json()["track_id"] == "b1"
    assert client.get("/api/soundtrack/song").status_code == 404


@pytest.mark.parametrize(
    "url", ["/api/song", f"/api/song?playlists=normal,{SOUNDTRACK},{CLASSICAL}"]
)
def test_normal_songs_leave_out_event_playlists(client, url):
    """Event songs are excluded, including ones also in a normal playlist."""
    _load(
        [_track("n1"), _track("s_both"), _track("c_both")],
        {
            SOUNDTRACK: [_track("s_both"), _track("s1")],
            CLASSICAL: [_track("c_both"), _track("c1")],
        },
    )

    assert _drain(client, url) == {"n1"}


@pytest.mark.parametrize("selection", ["playlists", "filter"])
def test_event_only_selection_is_played(client, selection):
    """A selection with nothing but event songs is served normally."""
    _load([_track("n1")], {SOUNDTRACK: [_track("s1")], CLASSICAL: [_track("c1")]})
    url = "/api/song"
    if selection == "playlists":
        url += f"?playlists={SOUNDTRACK},{CLASSICAL}"
    else:
        app.state.filtered_track_ids = {"s1", "c1"}

    assert _drain(client, url) == {"s1", "c1"}


def test_exhausted_normal_pool_does_not_serve_event_songs(client):
    """Running out of normal songs gives 404, not event songs."""
    _load([_track("n1")], {SOUNDTRACK: [_track("s1")], CLASSICAL: [_track("c1")]})
    assert client.get("/api/song").json()["track_id"] == "n1"

    assert client.get("/api/song").status_code == 404
    assert app.state.played_ids == {"n1"}


@pytest.mark.parametrize("year, status", [(1599, 422), (1600, 204)])
def test_report_earliest_year(client, year, status):
    """Classical works can be corrected back to 1600."""
    _load([], {CLASSICAL: [_track("c1")]})

    with patch("src.backend.main.record_report", return_value=True) as record:
        response = client.post(
            "/api/songs/c1/report", json={"action": "correct", "year": year}
        )

    assert response.status_code == status
    assert record.called == (status == 204)
    if status == 204:
        assert client.get("/api/classical/song").json()["year"] == "1600"


@pytest.mark.parametrize(
    "url, body",
    [
        ("/api/etl/run", {"playlist_uris": ["0TkwxFt53lL4SqyNEjnslX"]}),
        ("/api/playlists/import", {"playlist_uri": "0TkwxFt53lL4SqyNEjnslX"}),
    ],
)
def test_etl_routes_pass_event_playlists(client, url, body):
    """Both ETL routes tell the pipeline which playlists are for events."""
    with (
        patch("src.backend.main.run_etl") as run,
        patch("src.backend.main.append_playlist_id"),
    ):
        assert client.post(url, json=body).status_code == 202

    assert run.call_args.args[6] == [SOUNDTRACK, CLASSICAL]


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
