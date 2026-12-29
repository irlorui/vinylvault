"""Tests for the ETL and database side of soundtrack rounds."""

from unittest.mock import MagicMock, patch

import pytest

from src.analytics.queries import get_playlist_tracks_for_game
from src.etl.db import DuckDBClient
from src.etl.duplicates import remove_duplicate_tracks
from src.etl.pipeline import run_etl
from src.etl.transformer import db_row_to_game_track, transform_tracks

SOUNDTRACK = "soundtrackpl"


def _track(track_id, album="Album", year="2000", images=None):
    """Return a minimal Spotify track dict."""
    return {
        "id": track_id,
        "name": "Song",
        "artists": [{"id": "artist1", "name": "A"}],
        "album": {
            "id": "al",
            "name": album,
            "release_date": year,
            "images": images or [],
        },
    }


@pytest.fixture
def db():
    """Migrated in-memory database."""
    client = DuckDBClient(database_path=":memory:")
    client.run_migrations()
    client.connection.execute(
        "INSERT INTO raw.artists (id, artist_uri, name) VALUES (1000, 'artist1', 'A')"
    )
    yield client
    client.close()


def _run(db, playlists):
    """Run the ETL over {playlist_uri: tracks} without touching Spotify."""
    sp = MagicMock()
    sp.playlist.return_value = {"name": "Playlist"}
    status: dict = {}
    with (
        patch("src.etl.pipeline.get_playlist_name", return_value="Playlist"),
        patch(
            "src.etl.pipeline.fetch_all_tracks_enriched",
            side_effect=lambda _sp, uri: playlists[uri],
        ),
        patch("src.etl.pipeline._fetch_max_added_at", return_value=None),
        patch("src.etl.pipeline.enrich_genres"),
    ):
        run_etl(list(playlists), sp, db, status, soundtrack_playlist_uri=SOUNDTRACK)
    assert status["status"] == "done", status["error"]


def test_migration_adds_columns_to_old_table():
    """An existing table keeps its rows and gains both nullable columns."""
    db = DuckDBClient(database_path=":memory:")
    con = db.connection
    con.execute("CREATE SCHEMA raw")
    con.execute("CREATE SEQUENCE tracks_id_seq")
    con.execute(
        "CREATE TABLE raw.tracks (id INTEGER DEFAULT nextval('tracks_id_seq')"
        " PRIMARY KEY, track_uri VARCHAR NOT NULL UNIQUE, name VARCHAR,"
        " release_year INTEGER, album_name VARCHAR, album_id VARCHAR,"
        " inserted_at TIMESTAMP, updated_at TIMESTAMP)"
    )
    con.execute("INSERT INTO raw.tracks (track_uri, name) VALUES ('t1', 'Old')")

    db.run_migrations()
    db.run_migrations()

    assert con.execute(
        "SELECT name, album_image_url, media_title FROM raw.tracks"
    ).fetchall() == [("Old", None, None)]
    db.close()


def test_largest_image_is_stored():
    """The widest image wins whatever the order; no images means None."""
    images = [{"url": "mid", "width": 300}, {"url": "big", "width": 640}]
    rows = transform_tracks([_track("t1", images=images)])
    assert rows[0]["album_image_url"] == "big"
    assert transform_tracks([_track("t2")])[0]["album_image_url"] is None


@pytest.mark.parametrize("missing", [None, float("nan")])
def test_missing_values_become_none(missing):
    """NULL columns, as None or pandas NaN, are normalised to None."""
    row = {
        "track_id": "t1",
        "name": "Song",
        "album_image_url": missing,
        "media_title": missing,
    }
    track = db_row_to_game_track(row)
    assert track["album"]["image_url"] is None
    assert track["media_title"] is None


def test_soundtrack_tracks_skip_compilation_filter():
    """Only the listed tracks are exempt from the filter."""
    tracks = [_track("t1", "Greatest Hits"), _track("t2", "Best Of")]
    assert [r["track_uri"] for r in transform_tracks(tracks, {"t1"})] == ["t1"]


def test_transform_keeps_soundtrack_and_normal_copies():
    """The same song is merged only within its own group."""
    tracks = [_track("s1"), _track("s2"), _track("n1"), _track("n2")]
    rows = transform_tracks(tracks, {"s1", "s2"})
    assert [r["track_uri"] for r in rows] == ["s1", "n1"]


def test_duplicates_respect_soundtrack_playlist(db):
    """Soundtrack copies merge together, never with other copies."""
    con = db.connection
    con.execute(
        "INSERT INTO raw.playlists (id, playlist_uri) VALUES (1, ?), (2, 'other')",
        [SOUNDTRACK],
    )
    for track_id, playlist_id in ((1, 1), (2, 1), (3, 2), (4, 2)):
        con.execute(
            "INSERT INTO raw.tracks (id, track_uri, name, release_year)"
            " VALUES (?, ?, 'Song', ?)",
            [track_id, f"t{track_id}", 1970 + track_id],
        )
        con.execute("INSERT INTO raw.tracks_artists VALUES (?, 1000)", [track_id])
        con.execute(
            "INSERT INTO raw.playlist_tracks VALUES (?, ?, 0)",
            [playlist_id, track_id],
        )

    assert remove_duplicate_tracks(db, SOUNDTRACK) == 2
    ids = con.execute("SELECT id FROM raw.tracks ORDER BY id").fetchall()
    assert ids == [(1,), (3,)]
    assert remove_duplicate_tracks(db) == 1


def test_etl_sync_keeps_both_copies_and_media_title(db):
    """A re-run keeps media_title, stores covers and writes NULL, not 'nan'."""
    images = [{"url": "cover", "width": 640}]
    playlists = {
        SOUNDTRACK: [_track("s1", "Greatest Hits", images=images), _track("s2")],
        "normalpl123": [_track("n1", year="1990")],
    }
    _run(db, playlists)
    db.connection.execute(
        "UPDATE raw.tracks SET media_title = 'Film' WHERE track_uri = 's1'"
    )
    _run(db, playlists)

    assert db.connection.execute(
        "SELECT track_uri, album_image_url, media_title FROM raw.tracks"
        " ORDER BY track_uri"
    ).fetchall() == [("n1", None, None), ("s1", "cover", "Film")]
    game = [
        db_row_to_game_track(row)
        for row in get_playlist_tracks_for_game(db, SOUNDTRACK)
    ]
    assert [(t["album"]["image_url"], t["media_title"]) for t in game] == [
        ("cover", "Film")
    ]
