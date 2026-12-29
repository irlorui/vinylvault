"""Tests for analytics/queries.py using an in-memory DuckDB instance.

Every test gets a fresh :memory: database seeded with the same schema and a
small, deterministic dataset so assertions are exact.
"""

import pytest

from src.analytics.queries import (
    _build_query_parts,
    delete_playlist,
    delete_track,
    get_db_playlists,
    get_filtered_track_uris,
    get_playlist_tracks_for_game,
    get_stats,
    get_tracks,
)
from src.etl.db import DuckDBClient

# ─── Fixture: in-memory DB with schema + seed data ───────────────────────────


def _create_schema(db: DuckDBClient) -> None:
    """Create the raw schema tables used by analytics queries."""
    conn = db.connection
    conn.execute("CREATE SCHEMA IF NOT EXISTS raw")
    conn.execute("""
        CREATE TABLE raw.tracks (
            id           INTEGER PRIMARY KEY,
            track_uri    VARCHAR NOT NULL UNIQUE,
            name         VARCHAR,
            release_year INTEGER,
            album_name   VARCHAR,
            album_id     VARCHAR,
            inserted_at  TIMESTAMP,
            updated_at   TIMESTAMP,
            status       VARCHAR,
            album_image_url VARCHAR,
            media_title  VARCHAR
        )
    """)
    conn.execute("""
        CREATE TABLE raw.artists (
            id         INTEGER PRIMARY KEY,
            artist_uri VARCHAR NOT NULL UNIQUE,
            name       VARCHAR,
            fetched_at TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE raw.playlists (
            id           INTEGER PRIMARY KEY,
            playlist_uri VARCHAR NOT NULL UNIQUE,
            name         VARCHAR,
            etl_run_at   TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE raw.playlist_tracks (
            playlist_id INTEGER NOT NULL,
            track_id    INTEGER NOT NULL,
            position    INTEGER,
            PRIMARY KEY (playlist_id, track_id)
        )
    """)
    conn.execute("""
        CREATE TABLE raw.tracks_artists (
            track_id  INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            PRIMARY KEY (track_id, artist_id)
        )
    """)
    conn.execute("""
        CREATE TABLE raw.genres (
            id   INTEGER PRIMARY KEY,
            name VARCHAR NOT NULL UNIQUE
        )
    """)
    conn.execute("""
        CREATE TABLE raw.artists_genres (
            artist_id INTEGER NOT NULL,
            genre_id  INTEGER NOT NULL,
            PRIMARY KEY (artist_id, genre_id)
        )
    """)


def _seed_data(db: DuckDBClient) -> None:
    """Insert a minimal dataset that covers all query paths.

    Schema (IDs are stable integers for predictable JOINs):
      playlists: p1=1, p2=2
      tracks:    t1=1 (1975), t2=2 (1991), t3=3 (2001)
      artists:   a1=1 (Queen), a2=2 (Nirvana), a3=3 (Radiohead)
      genres:    g1=1 (rock), g2=2 (grunge), g3=3 (alternative)
      links:
        t1 → p1 @ pos 0;  t2 → p1 @ pos 1;  t3 → p2 @ pos 0
        t1 → a1;          t2 → a2;           t3 → a3
        a1 → g1;          a2 → g2;           a3 → g3
    """
    conn = db.connection

    conn.execute(
        "INSERT INTO raw.playlists VALUES (1,'p1','Classic Rock','2024-01-01'),"
        "                                (2,'p2','Indie Hits','2024-02-01')"
    )
    conn.execute(
        "INSERT INTO raw.tracks"
        "(id,track_uri,name,release_year,album_name,album_id) VALUES"
        " (1,'t1','Bohemian Rhapsody',1975,'A Night at the Opera','a1'),"
        " (2,'t2','Smells Like Teen Spirit',1991,'Nevermind','a2'),"
        " (3,'t3','Karma Police',2001,'OK Computer','a3')"
    )
    conn.execute(
        "INSERT INTO raw.artists(id,artist_uri,name) VALUES"
        " (1,'ar:queen','Queen'),"
        " (2,'ar:nirvana','Nirvana'),"
        " (3,'ar:radiohead','Radiohead')"
    )
    conn.execute("INSERT INTO raw.playlist_tracks VALUES (1,1,0),(1,2,1),(2,3,0)")
    conn.execute("INSERT INTO raw.tracks_artists VALUES (1,1),(2,2),(3,3)")
    conn.execute(
        "INSERT INTO raw.genres VALUES (1,'rock'),(2,'grunge'),(3,'alternative')"
    )
    conn.execute("INSERT INTO raw.artists_genres VALUES (1,1),(2,2),(3,3)")


@pytest.fixture()
def db() -> DuckDBClient:
    """Fresh in-memory DuckDB seeded for each test."""
    client = DuckDBClient(":memory:")
    _create_schema(client)
    _seed_data(client)
    return client


# ─── _build_query_parts ──────────────────────────────────────────────────────


def test_build_query_parts_no_filters():
    joins, where, params = _build_query_parts(None, None, None, None)
    assert joins == ""
    assert where == ""
    assert params == []


def test_build_query_parts_playlist_only():
    joins, where, params = _build_query_parts("p1", None, None, None)
    assert "playlist_tracks" in joins
    assert "p.playlist_uri = ?" in where
    assert params == ["p1"]


def test_build_query_parts_year_range():
    joins, where, params = _build_query_parts(None, None, 1980, 2000)
    assert "release_year >= ?" in where
    assert "release_year <= ?" in where
    assert params == [1980, 2000]


def test_build_query_parts_genre_adds_joins():
    joins, where, params = _build_query_parts(None, "rock", None, None)
    assert "tracks_artists" in joins
    assert "artists_genres" in joins
    assert "genres" in joins
    assert "g_f.name = ?" in where
    assert params == ["rock"]


def test_build_query_parts_all_filters():
    joins, where, params = _build_query_parts("p1", "rock", 1970, 1980)
    assert "p.playlist_uri = ?" in where
    assert "release_year >= ?" in where
    assert "release_year <= ?" in where
    assert "g_f.name = ?" in where
    assert params == ["p1", 1970, 1980, "rock"]


# ─── get_tracks ──────────────────────────────────────────────────────────────


def test_get_tracks_no_filter_returns_all(db):
    total, items = get_tracks(db, active_ids=set())
    assert total == 3
    assert len(items) == 3


def test_get_tracks_active_ids_flag(db):
    total, items = get_tracks(db, active_ids={"t1", "t2"})
    active = {i["track_id"]: i["is_active"] for i in items}
    assert active["t1"] is True
    assert active["t2"] is True
    assert active["t3"] is False


def test_get_tracks_filter_by_playlist(db):
    total, items = get_tracks(db, active_ids=set(), playlist_id="p1")
    assert total == 2
    uris = {i["track_id"] for i in items}
    assert uris == {"t1", "t2"}


def test_get_tracks_filter_by_year_range(db):
    total, items = get_tracks(db, active_ids=set(), year_from=1990, year_to=1995)
    assert total == 1
    assert items[0]["track_id"] == "t2"


def test_get_tracks_filter_by_genre(db):
    total, items = get_tracks(db, active_ids=set(), genre="rock")
    assert total == 1
    assert items[0]["track_id"] == "t1"


def test_get_tracks_pagination_offset(db):
    # All 3 tracks ordered by release_year, offset by 1 should skip t1 (1975).
    total, items = get_tracks(db, active_ids=set(), limit=10, offset=1)
    assert total == 3  # total is the unsliced count
    assert len(items) == 2
    assert items[0]["track_id"] == "t2"


def test_get_tracks_pagination_limit(db):
    total, items = get_tracks(db, active_ids=set(), limit=1, offset=0)
    assert total == 3
    assert len(items) == 1


def test_get_tracks_empty_result(db):
    total, items = get_tracks(db, active_ids=set(), year_from=2100)
    assert total == 0
    assert items == []


def test_get_tracks_includes_artists(db):
    _total, items = get_tracks(db, active_ids=set(), playlist_id="p1")
    track_artists = {i["track_id"]: i["artists"] for i in items}
    assert {"name": "Queen"} in track_artists["t1"]
    assert {"name": "Nirvana"} in track_artists["t2"]


def test_get_tracks_returns_empty_on_db_error():
    """Query function must return (0, []) gracefully on connection error."""
    broken = DuckDBClient(":memory:")  # no schema — queries will fail
    total, items = get_tracks(broken, active_ids=set())
    assert total == 0
    assert items == []


# ─── get_stats ───────────────────────────────────────────────────────────────


def test_get_stats_total_tracks(db):
    result = get_stats(db)
    assert result["total_tracks"] == 3


def test_get_stats_total_artists(db):
    result = get_stats(db)
    assert result["total_artists"] == 3


def test_get_stats_year_distribution(db):
    result = get_stats(db)
    years = {entry["year"]: entry["count"] for entry in result["year_distribution"]}
    assert years[1975] == 1
    assert years[1991] == 1
    assert years[2001] == 1


def test_get_stats_genre_distribution(db):
    result = get_stats(db)
    genres = {entry["genre"]: entry["count"] for entry in result["genre_distribution"]}
    assert "rock" in genres
    assert "grunge" in genres
    assert "alternative" in genres


def test_get_stats_filter_by_playlist(db):
    result = get_stats(db, playlist_uris=["p1"])
    assert result["total_tracks"] == 2


def test_get_stats_filter_by_year(db):
    result = get_stats(db, year_from=1990, year_to=2000)
    assert result["total_tracks"] == 1
    assert result["year_distribution"][0]["year"] == 1991


def test_get_stats_filter_by_genre(db):
    result = get_stats(db, genres=["rock"])
    assert result["total_tracks"] == 1


def test_get_stats_playlists_always_unfiltered(db):
    """Playlist list in stats is never filtered even when other filters apply."""
    result = get_stats(db, genres=["rock"])
    playlist_ids = {p["playlist_id"] for p in result["playlists"]}
    assert "p1" in playlist_ids
    assert "p2" in playlist_ids


def test_get_stats_no_results_year_range(db):
    result = get_stats(db, year_from=2100)
    assert result["total_tracks"] == 0
    assert result["year_distribution"] == []


def test_get_stats_returns_defaults_on_error():
    broken = DuckDBClient(":memory:")
    result = get_stats(broken)
    assert result["total_tracks"] == 0
    assert result["year_distribution"] == []
    assert result["genre_distribution"] == []


# ─── get_filtered_track_uris ─────────────────────────────────────────────────


def test_get_filtered_track_uris_no_filter(db):
    uris = get_filtered_track_uris(db)
    assert set(uris) == {"t1", "t2", "t3"}


def test_get_filtered_track_uris_by_playlist(db):
    uris = get_filtered_track_uris(db, playlist_uris=["p1"])
    assert set(uris) == {"t1", "t2"}


def test_get_filtered_track_uris_by_genre(db):
    uris = get_filtered_track_uris(db, genres=["grunge"])
    assert uris == ["t2"]


def test_get_filtered_track_uris_by_year(db):
    uris = get_filtered_track_uris(db, year_from=2000)
    assert uris == ["t3"]


def test_get_filtered_track_uris_year_range(db):
    uris = get_filtered_track_uris(db, year_from=1975, year_to=1991)
    assert set(uris) == {"t1", "t2"}


def test_get_filtered_track_uris_no_match(db):
    uris = get_filtered_track_uris(db, year_from=2100)
    assert uris == []


def test_get_filtered_track_uris_returns_empty_on_error():
    broken = DuckDBClient(":memory:")
    uris = get_filtered_track_uris(broken)
    assert uris == []


def test_get_filtered_track_uris_playlist_and_genre_combined(db):
    """Combining playlist + genre filters must intersect, not union."""
    uris = get_filtered_track_uris(db, playlist_uris=["p1"], genres=["rock"])
    # p1 has t1+t2; rock matches only t1
    assert uris == ["t1"]


# ─── get_playlist_tracks_for_game ────────────────────────────────────────────


def test_get_playlist_tracks_for_game_returns_rows(db):
    rows = get_playlist_tracks_for_game(db, "p1")
    assert len(rows) == 2


def test_get_playlist_tracks_for_game_ordered_by_position(db):
    rows = get_playlist_tracks_for_game(db, "p1")
    assert rows[0]["track_id"] == "t1"
    assert rows[1]["track_id"] == "t2"


def test_get_playlist_tracks_for_game_includes_artist(db):
    rows = get_playlist_tracks_for_game(db, "p1")
    # artists column is a DuckDB list; convert to a Python list for assertion
    row_t1 = next(r for r in rows if r["track_id"] == "t1")
    assert "Queen" in list(row_t1["artists"])


def test_get_playlist_tracks_for_game_unknown_playlist(db):
    rows = get_playlist_tracks_for_game(db, "does_not_exist")
    assert rows == []


# ─── get_db_playlists ────────────────────────────────────────────────────────


def test_get_db_playlists_returns_all(db):
    rows = get_db_playlists(db)
    assert len(rows) == 2
    ids = {r["playlist_id"] for r in rows}
    assert ids == {"p1", "p2"}


def test_get_db_playlists_ordered_desc_by_etl_run_at(db):
    rows = get_db_playlists(db)
    # p2 has etl_run_at 2024-02-01, p1 has 2024-01-01 → p2 first
    assert rows[0]["playlist_id"] == "p2"
    assert rows[1]["playlist_id"] == "p1"


def test_get_db_playlists_includes_name(db):
    rows = get_db_playlists(db)
    names = {r["playlist_id"]: r["name"] for r in rows}
    assert names["p1"] == "Classic Rock"
    assert names["p2"] == "Indie Hits"


def test_get_db_playlists_returns_empty_on_error():
    broken = DuckDBClient(":memory:")
    rows = get_db_playlists(broken)
    assert rows == []


# ─── delete_track ────────────────────────────────────────────────────────────


def test_delete_track_returns_true_when_found(db):
    assert delete_track(db, "t1") is True


def test_delete_track_returns_false_when_not_found(db):
    assert delete_track(db, "no_such_track") is False


def test_delete_track_removes_row_from_tracks(db):
    delete_track(db, "t1")
    row = db.connection.execute(
        "SELECT id FROM raw.tracks WHERE track_uri = 't1'"
    ).fetchone()
    assert row is None


def test_delete_track_removes_tracks_artists_rows(db):
    delete_track(db, "t1")
    count = db.connection.execute(
        "SELECT COUNT(*) FROM raw.tracks_artists WHERE track_id = 1"
    ).fetchone()[0]
    assert count == 0


def test_delete_track_removes_playlist_tracks_rows(db):
    delete_track(db, "t1")
    count = db.connection.execute(
        "SELECT COUNT(*) FROM raw.playlist_tracks WHERE track_id = 1"
    ).fetchone()[0]
    assert count == 0


def test_delete_track_leaves_other_tracks_intact(db):
    delete_track(db, "t1")
    remaining = (
        db.connection.execute("SELECT track_uri FROM raw.tracks ORDER BY id")
        .fetchdf()["track_uri"]
        .tolist()
    )
    assert remaining == ["t2", "t3"]


def test_delete_track_leaves_artists_intact(db):
    delete_track(db, "t1")
    count = db.connection.execute("SELECT COUNT(*) FROM raw.artists").fetchone()[0]
    assert count == 3


def test_delete_track_leaves_other_junction_rows_intact(db):
    """Deleting t1 must not touch tracks_artists rows for t2 or t3."""
    delete_track(db, "t1")
    count = db.connection.execute(
        "SELECT COUNT(*) FROM raw.tracks_artists WHERE track_id != 1"
    ).fetchone()[0]
    assert count == 2


# ─── delete_playlist ─────────────────────────────────────────────────────────


def test_delete_playlist_returns_true_when_found(db):
    assert delete_playlist(db, "p1") is True


def test_delete_playlist_returns_false_when_not_found(db):
    assert delete_playlist(db, "no_such_playlist") is False


def test_delete_playlist_removes_row_from_playlists(db):
    delete_playlist(db, "p1")
    row = db.connection.execute(
        "SELECT id FROM raw.playlists WHERE playlist_uri = 'p1'"
    ).fetchone()
    assert row is None


def test_delete_playlist_removes_playlist_tracks_rows(db):
    delete_playlist(db, "p1")
    count = db.connection.execute(
        "SELECT COUNT(*) FROM raw.playlist_tracks WHERE playlist_id = 1"
    ).fetchone()[0]
    assert count == 0


def test_delete_playlist_leaves_other_playlist_intact(db):
    delete_playlist(db, "p1")
    row = db.connection.execute(
        "SELECT playlist_uri FROM raw.playlists WHERE playlist_uri = 'p2'"
    ).fetchone()
    assert row is not None


def test_delete_playlist_leaves_tracks_intact(db):
    """Tracks must not be deleted when their playlist is removed."""
    delete_playlist(db, "p1")
    count = db.connection.execute("SELECT COUNT(*) FROM raw.tracks").fetchone()[0]
    assert count == 3


def test_delete_playlist_leaves_other_playlist_tracks_rows_intact(db):
    """Deleting p1 must not touch playlist_tracks rows that belong to p2."""
    delete_playlist(db, "p1")
    count = db.connection.execute(
        "SELECT COUNT(*) FROM raw.playlist_tracks WHERE playlist_id = 2"
    ).fetchone()[0]
    assert count == 1
