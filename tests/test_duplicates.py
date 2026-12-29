"""Tests for the removal of duplicate songs by the ETL."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import duckdb
import pytest

from src.etl.db import DuckDBClient
from src.etl.duplicates import remove_duplicate_tracks
from src.etl.pipeline import run_etl
from src.etl.reported_songs import record_report


@pytest.fixture
def db():
    """Empty in-memory database with two playlists and three artists."""
    client = DuckDBClient(database_path=":memory:")
    client.run_migrations()
    con = client.connection
    con.execute(
        "INSERT INTO raw.playlists (id, playlist_uri) VALUES (1, 'pl1'), (2, 'pl2')"
    )
    con.execute(
        "INSERT INTO raw.artists (id, artist_uri, name)"
        " VALUES (1, 'a', 'A'), (2, 'b', 'B'), (3, 'c', 'C')"
    )
    yield client
    client.close()


def _add(db, track_id, year, name="Song", artists=(1,), status=None, playlists=()):
    """Insert a track with URI ``t<id>``; playlists are (id, position) pairs."""
    con = db.connection
    con.execute(
        "INSERT INTO raw.tracks (id, track_uri, name, release_year, status)"
        " VALUES (?, ?, ?, ?, ?)",
        [track_id, f"t{track_id}", name, year, status],
    )
    for artist_id in artists:
        con.execute(
            "INSERT INTO raw.tracks_artists VALUES (?, ?)", [track_id, artist_id]
        )
    for playlist_id, position in playlists:
        con.execute(
            "INSERT INTO raw.playlist_tracks VALUES (?, ?, ?)",
            [playlist_id, track_id, position],
        )


def _ids(db):
    rows = db.connection.execute("SELECT id FROM raw.tracks ORDER BY id").fetchall()
    return [row[0] for row in rows]


def _rows(db, table):
    return db.connection.execute(f"SELECT * FROM raw.{table} ORDER BY ALL").fetchall()


def test_title_case_and_whitespace_are_ignored(db):
    """Titles are compared lowercased and trimmed."""
    _add(db, 1, 1970, name="  Hey Jude ")
    _add(db, 2, 1980, name="HEY JUDE")
    assert remove_duplicate_tracks(db) == 1
    assert _ids(db) == [1]


@pytest.mark.parametrize(
    ("years", "kept"),
    [
        ((1970, 1980), 1),
        ((1980, 1970), 2),
        ((1970, 1970), 1),
        ((None, 1980), 2),
        ((1980, None), 1),
        ((None, None), 1),
        ((1990, 1970, 1980), 2),
    ],
)
def test_earliest_year_is_kept(db, years, kept):
    """The earliest year wins; NULL counts as latest and ties go to the lowest id."""
    for track_id, year in enumerate(years, start=1):
        _add(db, track_id, year)
    assert remove_duplicate_tracks(db) == len(years) - 1
    assert _ids(db) == [kept]


@pytest.mark.parametrize("other", [(3,), (1,), (1, 3), (1, 2, 3)])
def test_different_artist_sets_are_kept(db, other):
    """Sharing only some artists does not make a duplicate."""
    _add(db, 1, 1970, artists=(1, 2))
    _add(db, 2, 1980, artists=other)
    assert remove_duplicate_tracks(db) == 0
    assert _ids(db) == [1, 2]


def test_artist_order_is_irrelevant(db):
    """The same artists linked in another order are the same set."""
    _add(db, 1, 1970, artists=(1, 2))
    _add(db, 2, 1980, artists=(2, 1))
    assert remove_duplicate_tracks(db) == 1


@pytest.mark.parametrize("review_year", [1960, 1990])
def test_in_review_is_ignored(db, review_year):
    """A song in review is neither removed nor used as the copy to keep."""
    _add(db, 1, review_year, status="in_review")
    _add(db, 2, 1980)
    assert remove_duplicate_tracks(db) == 0
    assert _ids(db) == [1, 2]


@pytest.mark.parametrize(
    ("name", "artists"), [("Song", ()), (None, (1,)), ("", (1,)), ("   ", (1,))]
)
def test_tracks_without_artists_or_title_are_kept(db, name, artists):
    """Missing artists or title never make a duplicate."""
    _add(db, 1, 1970, name=name, artists=artists)
    _add(db, 2, 1980, name=name, artists=artists)
    assert remove_duplicate_tracks(db) == 0


def test_playlist_links_move_to_kept_track(db):
    """Links move with their position, without duplicates or orphan rows."""
    _add(db, 1, 1970, playlists=[(1, 0)])
    _add(db, 2, 1980, playlists=[(1, 5), (2, 7)])
    _add(db, 3, 1990, playlists=[(2, 9)])
    assert remove_duplicate_tracks(db) == 2
    assert _rows(db, "playlist_tracks") == [(1, 1, 0), (2, 1, 7)]
    assert _rows(db, "tracks_artists") == [(1, 1)]


def test_second_run_removes_nothing(db):
    """Running again is a no-op."""
    _add(db, 1, 1970)
    _add(db, 2, 1980)
    assert remove_duplicate_tracks(db) == 1
    assert remove_duplicate_tracks(db) == 0


def test_failure_rolls_back_everything(db):
    """A failing statement leaves every table untouched."""
    _add(db, 1, 1970)
    _add(db, 2, 1980, playlists=[(1, 0)])
    _add(db, 3, 1990, playlists=[(2, 0)])
    tables = ("tracks", "tracks_artists", "playlist_tracks")
    before = [_rows(db, table) for table in tables]

    cursor = db.connection.cursor()
    proxy = MagicMock()

    def execute(sql, *args):
        if sql.startswith("DELETE FROM raw.tracks WHERE") and args[0] == [3]:
            raise duckdb.Error("boom")
        return cursor.execute(sql, *args)

    proxy.execute.side_effect = execute
    proxy.close.side_effect = cursor.close
    client = MagicMock()
    client.connection.cursor.return_value = proxy

    with pytest.raises(duckdb.Error, match="boom"):
        remove_duplicate_tracks(client)
    assert [_rows(db, table) for table in tables] == before


def test_run_etl_removes_duplicates_when_all_playlists_skipped(db):
    """The step runs even without fetched tracks or a reported-songs script."""
    _add(db, 1, 1970)
    _add(db, 2, 1980)
    db.connection.execute(
        "INSERT INTO metadata.etl_log (playlist_id, status, started_at, finished_at,"
        " last_track_added_at) VALUES ('pl1', 'done', now(), now(), '2030-01-01')"
    )
    status: dict = {}
    with (
        patch("src.etl.pipeline._fetch_max_added_at") as max_added,
        patch("src.etl.pipeline.fetch_all_tracks_enriched") as fetch,
        patch("src.etl.pipeline.enrich_genres"),
    ):
        max_added.return_value = datetime(2020, 1, 1, tzinfo=timezone.utc)
        run_etl(["pl1"], MagicMock(), db, status)
    fetch.assert_not_called()
    assert status["status"] == "done"
    assert _ids(db) == [1]


def test_run_etl_compares_corrected_years(db, tmp_path):
    """A year corrected by a player decides which copy stays."""
    script = tmp_path / "reported_songs.sql"
    _add(db, 1, 1980)
    _add(db, 2, 1990)
    record_report(db, script, "t2", "correct", 1970)
    # Simulate the upsert restoring Spotify's year.
    db.connection.execute("UPDATE raw.tracks SET release_year = 1990 WHERE id = 2")
    status: dict = {}
    with patch("src.etl.pipeline.enrich_genres"):
        run_etl([], MagicMock(), db, status, reported_songs_sql=script)
    assert status["status"] == "done"
    assert _ids(db) == [2]


def test_run_etl_force_ignores_the_no_new_tracks_check(db):
    """A forced run fetches even an unchanged playlist."""
    db.connection.execute(
        "INSERT INTO metadata.etl_log (playlist_id, status, started_at, finished_at,"
        " last_track_added_at) VALUES ('pl1', 'done', now(), now(), '2030-01-01')"
    )
    status: dict = {}
    with (
        patch("src.etl.pipeline._fetch_max_added_at") as max_added,
        patch("src.etl.pipeline.get_playlist_name", return_value="P"),
        patch("src.etl.pipeline.fetch_all_tracks_enriched", return_value=[]) as fetch,
        patch("src.etl.pipeline.enrich_genres"),
    ):
        sp = MagicMock()
        sp.playlist.return_value = {"name": "P"}
        run_etl(["pl1"], sp, db, status, force=True)
    max_added.assert_not_called()
    fetch.assert_called_once()
    assert status["status"] == "done", status["error"]
