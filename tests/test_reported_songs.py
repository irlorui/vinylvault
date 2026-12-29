"""Tests for the reported-songs SQL script and its replay by the ETL."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import duckdb
import pytest

from src.backend.config import Settings
from src.etl import reported_songs
from src.etl.db import DuckDBClient
from src.etl.pipeline import run_etl
from src.etl.reported_songs import (
    Correction,
    apply_reported_songs,
    read_script,
    record_corrections,
    record_report,
)

TRACK = "7CHi4DtfK4heMlQaudCuHK"
OTHER = "4uLU6hMCjMI75M1A2tKUQC"


@pytest.fixture
def db():
    """In-memory database with two linked tracks."""
    client = DuckDBClient(database_path=":memory:")
    client.run_migrations()
    con = client.connection
    con.execute("INSERT INTO raw.playlists (id, playlist_uri) VALUES (1, 'pl1')")
    con.execute(
        "INSERT INTO raw.artists (id, artist_uri, name) VALUES (1, 'a', 'Elvis')"
    )
    for track_id, uri in ((1, TRACK), (2, OTHER)):
        con.execute(
            "INSERT INTO raw.tracks (id, track_uri, name, release_year)"
            " VALUES (?, ?, 'Suspicious Minds', 1994)",
            [track_id, uri],
        )
        con.execute("INSERT INTO raw.tracks_artists VALUES (?, 1)", [track_id])
        con.execute("INSERT INTO raw.playlist_tracks VALUES (1, ?, 0)", [track_id])
    yield client
    client.close()


@pytest.fixture
def script(tmp_path):
    """Path of a not yet existing reported-songs script."""
    return tmp_path / "reported_songs.sql"


def _row(db, uri=TRACK):
    return db.connection.execute(
        "SELECT release_year, status FROM raw.tracks WHERE track_uri = ?", [uri]
    ).fetchone()


def _link_counts(db):
    return [
        db.connection.execute(f"SELECT count(*) FROM raw.{table}").fetchone()[0]
        for table in ("tracks", "tracks_artists", "playlist_tracks")
    ]


class _FailingCommit:
    """Client whose cursors raise on COMMIT."""

    def __init__(self, db):
        self.connection = MagicMock()
        cursor = db.connection.cursor()
        proxy = MagicMock()

        def execute(sql, *args):
            if sql == "COMMIT":
                raise duckdb.TransactionException("commit failed")
            return cursor.execute(sql, *args)

        proxy.execute.side_effect = execute
        proxy.close.side_effect = cursor.close
        self.connection.cursor.return_value = proxy


def test_correct_updates_db_and_script(db, script):
    """A correction sets the year, marks the song reviewed and records it."""
    assert record_report(db, script, TRACK, "correct", 1969) is True
    assert _row(db) == (1969, "reviewed")
    assert _row(db, OTHER) == (1994, None)
    text = script.read_text("utf-8")
    assert text.startswith("-- VinylVault reported songs")
    assert f"-- song: {TRACK} | correct | " in text
    assert "Suspicious Minds — Elvis\n" in text
    assert list(script.parent.iterdir()) == [script]


def test_review_marks_in_review(db, script):
    """A review report only changes the status."""
    assert record_report(db, script, TRACK, "review") is True
    assert _row(db) == (1994, "in_review")


def test_delete_removes_track_and_links(db, script):
    """Deleting removes the track and junction rows and keeps the label."""
    assert record_report(db, script, TRACK, "delete") is True
    assert _row(db) is None
    assert _link_counts(db) == [1, 1, 1]
    assert "Suspicious Minds — Elvis" in script.read_text("utf-8")
    assert script.read_text("utf-8").count("DELETE FROM") == 3


def test_unknown_track_returns_false(db, script):
    """An unknown track writes nothing."""
    assert record_report(db, script, "nope", "delete") is False
    assert not script.exists()


@pytest.mark.parametrize(
    ("action", "year"), [("correct", None), ("correct", "1969"), ("bogus", None)]
)
def test_invalid_input_raises(db, script, action, year):
    """A missing or non-integer year, or an unknown action, is rejected."""
    with pytest.raises(ValueError):
        record_report(db, script, TRACK, action, year)
    assert not script.exists()


@pytest.mark.parametrize("uri", ["x'; DROP TABLE raw.tracks; --", "abc\n"])
def test_unsafe_stored_id_raises(db, script, uri):
    """A stored ID that fails validation never reaches the script."""
    db.connection.execute(
        "INSERT INTO raw.tracks (id, track_uri) VALUES (50, ?)", [uri]
    )
    with pytest.raises(ValueError):
        record_report(db, script, uri, "review")
    assert not script.exists()


def test_new_report_replaces_entry_and_keeps_the_rest(db, script):
    """Only the song's own entry changes; hand edits survive byte for byte."""
    record_report(db, script, TRACK, "delete")
    record_report(db, script, OTHER, "review")
    before = script.read_bytes()
    hand_edit = b"\r\n-- my note\r\nUPDATE raw.tracks SET name = name;\r\n"
    script.write_bytes(before + hand_edit)
    other_entry = before[before.index(f"-- song: {OTHER}".encode()) :] + hand_edit

    db.connection.execute(
        "INSERT INTO raw.tracks (id, track_uri, release_year) VALUES (9, ?, 1994)",
        [TRACK],
    )
    record_report(db, script, TRACK, "correct", 1969)

    after = script.read_bytes()
    assert after.startswith(before[: before.index(b"-- song:")])
    assert after.endswith(b"\n" + other_entry)
    assert after.count(f"-- song: {TRACK} |".encode()) == 1
    assert b"DELETE" not in after


def test_rereport_keeps_unrelated_lines_after_last_entry(db, script):
    """Hand-written statements following the last entry are preserved."""
    record_report(db, script, TRACK, "review")
    tail = "\n-- keep me\nUPDATE raw.tracks SET name = name;\n"
    script.write_text(script.read_text("utf-8") + tail, "utf-8")
    record_report(db, script, TRACK, "correct", 1969)
    text = script.read_text("utf-8")
    assert text.endswith(tail)
    assert "in_review" not in text


def test_replay_restores_changes_and_is_idempotent(db, script):
    """Replaying after an ETL-style upsert restores the recorded actions."""
    record_report(db, script, TRACK, "correct", 1969)
    record_report(db, script, OTHER, "delete")
    db.upsert_records(
        "tracks",
        [{"track_uri": uri, "release_year": 1994} for uri in (TRACK, OTHER)],
        primary_key="track_uri",
    )

    for _ in range(2):
        apply_reported_songs(db, script)
        assert _row(db) == (1969, "reviewed")
        assert _row(db, OTHER) is None


def test_bad_statement_rolls_back_everything(db, script):
    """One failing statement leaves the database untouched."""
    script.write_text(
        "UPDATE raw.tracks SET release_year = 1900;\n"
        "DELETE FROM raw.tracks_artists;\n"
        "UPDATE raw.missing SET x = 1;\n"
    )
    with pytest.raises(duckdb.Error):
        apply_reported_songs(db, script)
    assert _row(db) == (1994, None)
    assert _link_counts(db) == [2, 2, 2]


def test_transaction_statements_are_rejected(db, script):
    """A hand-added COMMIT cannot split the replay."""
    script.write_text("UPDATE raw.tracks SET release_year = 1900;\nCOMMIT;\n")
    with pytest.raises(ValueError):
        apply_reported_songs(db, script)
    assert _row(db) == (1994, None)


@pytest.mark.parametrize("content", [None, "", "-- only a comment\n\n"])
def test_apply_skips_missing_or_empty_script(db, script, content):
    """Nothing happens without statements."""
    if content is not None:
        script.write_text(content)
    apply_reported_songs(db, script)
    assert _row(db) == (1994, None)


def test_failed_write_rolls_back_db(db, script):
    """If the script cannot be replaced, neither side changes."""
    record_report(db, script, OTHER, "review")
    before = script.read_bytes()
    with patch.object(reported_songs.os, "replace", side_effect=OSError("disk")):
        with pytest.raises(OSError):
            record_report(db, script, TRACK, "delete")
    assert _row(db) == (1994, None)
    assert _link_counts(db) == [2, 2, 2]
    assert script.read_bytes() == before
    assert list(script.parent.iterdir()) == [script]


@pytest.mark.parametrize("existing", [True, False])
def test_failed_commit_restores_script(db, script, existing):
    """A COMMIT failure puts the previous script back, or removes a new one."""
    if existing:
        record_report(db, script, OTHER, "review")
    before = script.read_bytes() if existing else None
    with pytest.raises(duckdb.TransactionException):
        record_report(_FailingCommit(db), script, TRACK, "correct", 1969)
    assert _row(db) == (1994, None)
    assert (script.read_bytes() if script.exists() else None) == before


def test_quotes_and_line_breaks_in_names_are_safe(db, script):
    """Titles and artists stay inside the comment line."""
    nasty = 'O\'Hara\r\nDELETE FROM raw.tracks;\u2028"x"; /*'
    db.connection.execute("UPDATE raw.tracks SET name = ?", [nasty])
    db.connection.execute("UPDATE raw.artists SET name = ?", [nasty])
    record_report(db, script, TRACK, "review")
    apply_reported_songs(db, script)
    assert _link_counts(db) == [2, 2, 2]
    text = script.read_text("utf-8")
    assert len([ln for ln in text.splitlines() if not ln.startswith("--") and ln]) == 1


def test_script_path_follows_database(tmp_path):
    """The script lives in the folder of the database in use."""
    settings = Settings(duckdb_filepath=str(tmp_path / "v.duckdb"))
    assert settings.reported_songs_sql_path == tmp_path / "reported_songs.sql"


def _run(db, script: Path, playlists: list[str]) -> dict:
    status: dict = {}
    run_etl(playlists, MagicMock(), db, status, reported_songs_sql=script)
    return status


def test_run_etl_applies_script_after_upsert(db, script):
    """The script is replayed last, overriding freshly fetched values."""
    record_report(db, script, TRACK, "correct", 1969)
    rows = [{"track_uri": TRACK, "release_year": 1994}]
    with (
        patch("src.etl.pipeline.get_playlist_name", return_value="P"),
        patch("src.etl.pipeline.fetch_all_tracks_enriched", return_value=[]),
        patch("src.etl.pipeline.transform_tracks", return_value=rows),
        patch("src.etl.pipeline.enrich_genres"),
    ):
        sp = MagicMock()
        sp.playlist.return_value = {"name": "P"}
        status: dict = {}
        run_etl(["pl1"], sp, db, status, reported_songs_sql=script)
    assert status["status"] == "done"
    assert status["tracks_upserted"] == 1
    assert _row(db) == (1969, "reviewed")


def test_run_etl_applies_script_when_all_playlists_skipped(db, script):
    """Skipped playlists do not prevent the replay."""
    record_report(db, script, TRACK, "correct", 1969)
    db.connection.execute("UPDATE raw.tracks SET release_year = 1994")
    db.connection.execute(
        "INSERT INTO metadata.etl_log (playlist_id, status, started_at, finished_at,"
        " last_track_added_at) VALUES ('pl1', 'done', now(), now(), '2030-01-01')"
    )
    with (
        patch("src.etl.pipeline._fetch_max_added_at") as max_added,
        patch("src.etl.pipeline.fetch_all_tracks_enriched") as fetch,
        patch("src.etl.pipeline.enrich_genres"),
    ):
        max_added.return_value = reported_songs.datetime(
            2020, 1, 1, tzinfo=reported_songs.timezone.utc
        )
        status = _run(db, script, ["pl1"])
    fetch.assert_not_called()
    assert status["status"] == "done"
    assert _row(db) == (1969, "reviewed")


def test_run_etl_reports_script_failure(db, script):
    """A broken script ends the run with an error status."""
    script.write_text("UPDATE raw.missing SET x = 1;\n")
    with patch("src.etl.pipeline.enrich_genres"):
        status = _run(db, script, [])
    assert status["status"] == "error"
    assert "missing" in status["error"]


def test_record_corrections_writes_blocks_and_is_idempotent(db, script):
    """Years become entries, texts escaped statements above them."""
    corrections = [
        Correction(TRACK, "a — b", 1969, "O'Hara\n-- song: x", "Film's"),
        Correction(OTHER, "c — d", media_title="Bach", media_block="composers"),
    ]
    assert record_corrections(script, corrections) is True
    before = script.read_bytes()
    assert _row(db) == (1994, None)  # only the script is edited
    assert record_corrections(script, corrections) is False
    assert script.read_bytes() == before

    apply_reported_songs(db, script)
    assert db.connection.execute(
        "SELECT name, media_title, release_year FROM raw.tracks ORDER BY id"
    ).fetchall() == [
        ("O'Hara -- song: x", "Film's", 1969),
        ("Suspicious Minds", "Bach", 1994),
    ]
    text = script.read_text("utf-8")
    assert text.index("-- composers:") < text.index(f"-- song: {TRACK} |")
    assert read_script(script)[TRACK].name == "O'Hara -- song: x"


def test_record_corrections_replaces_in_place_and_keeps_old_date(db, script):
    """Hand-written blocks are extended; only the changed line changes."""
    hand = (
        "-- titles: films\n"
        f"UPDATE raw.tracks SET media_title = 'Old' WHERE track_uri = '{TRACK}';\n\n"
        f"-- song: {TRACK} | correct | 2020-01-01 | x\n"
        "UPDATE raw.tracks SET release_year = 1969, status = 'reviewed' "
        f"WHERE track_uri = '{TRACK}';\n"
    )
    script.write_text(hand, "utf-8")
    record_corrections(
        script,
        [
            Correction(TRACK, "new label", 1969, media_title="New"),
            Correction(OTHER, "y", media_title="Other film"),
        ],
    )
    text = script.read_text("utf-8")
    assert text == hand.replace("'Old'", "'New'").replace(
        f"'{TRACK}';\n\n",
        f"'{TRACK}';\nUPDATE raw.tracks SET media_title = 'Other film' "
        f"WHERE track_uri = '{OTHER}';\n\n",
        1,
    )


def test_record_corrections_refuses_deleted_songs(db, script):
    """A delete entry is never silently replaced."""
    record_report(db, script, TRACK, "delete")
    before = script.read_bytes()
    with pytest.raises(ValueError, match="delete"):
        record_corrections(
            script, [Correction(OTHER, "a", 1990), Correction(TRACK, "b", 1969)]
        )
    assert script.read_bytes() == before


@pytest.mark.parametrize("action", ["correct", "review", "delete"])
def test_game_report_keeps_title_statements(db, script, action):
    """A later report from the game leaves names and event answers alone."""
    record_corrections(
        script, [Correction(TRACK, "a", 1969, "Clean", media_title="Film")]
    )
    record_report(db, script, TRACK, action, 1970 if action == "correct" else None)
    text = script.read_text("utf-8")
    assert f"SET name = 'Clean' WHERE track_uri = '{TRACK}';" in text
    assert f"SET media_title = 'Film' WHERE track_uri = '{TRACK}';" in text
    assert text.count(f"-- song: {TRACK} |") == 1
    apply_reported_songs(db, script)
