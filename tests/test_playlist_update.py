"""Tests for checking and applying playlist corrections, with fake services."""

import copy
import json
import subprocess
import sys
from unittest.mock import patch

import duckdb
import pytest

from src.backend.config import Settings
from src.cli.update_playlist import main
from src.etl import playlist_update as pu
from src.etl.db import DuckDBClient
from src.etl.musicbrainz import NotChecked
from src.etl.pipeline import run_etl
from src.etl.reported_songs import (
    Correction,
    read_script,
    record_corrections,
    record_report,
)

PL = "normalplaylist"
OTHER_PL = "otherplaylist"
SOUNDTRACK = "soundtrackplaylist"
CLASSICAL = "classicalplaylist"


def _track(track_id, name=None, year=2000, album="Album", artist="ar1"):
    return {
        "id": track_id,
        "name": name or f"Song {track_id}",
        "external_ids": {"isrc": f"ISRC{track_id}"},
        "artists": [{"id": artist, "name": artist.upper()}],
        "album": {"id": "al", "name": album, "release_date": f"{year}-01-01"},
    }


class FakeSpotify:
    """The few Spotify calls used, over {playlist_id: tracks}."""

    def __init__(self, playlists):
        self.playlists = playlists

    def playlist(self, playlist_id, fields=None):
        return {"name": f"Name of {playlist_id}"}

    def playlist_tracks(self, playlist_id, fields=None, limit=100):
        items = [
            {"added_at": "2020-01-01T00:00:00Z", "track": copy.deepcopy(t)}
            for t in self.playlists[playlist_id]
        ]
        return {"items": items, "next": None}

    def artists(self, ids):
        return {"artists": [{"id": i, "name": i.upper()} for i in ids]}

    def track(self, track_id):
        return next(
            t for ts in self.playlists.values() for t in ts if t["id"] == track_id
        )


class FakeMusicBrainz:
    """Years by ISRC and title; "busy" titles are refused."""

    deadline = None

    def __init__(self, isrc=None, search=None, busy=()):
        self.isrc, self.search, self.busy = isrc or {}, search or {}, set(busy)
        self.asked: list[str] = []

    def isrc_year(self, isrc):
        year = self.isrc.get(isrc[4:])
        return year, f"https://mb/isrc/{isrc}" if year else None

    def search_year(self, title, artist):
        self.asked.append(title)
        if title in self.busy:
            raise NotChecked("503")
        year = self.search.get(title)
        return year, f"https://mb/{title}" if year else None


@pytest.fixture
def settings(tmp_path):
    return Settings(
        soundtrack_playlist_id=SOUNDTRACK,
        classical_playlist_id=CLASSICAL,
        songs_to_delete_csv_filepath=str(tmp_path / "songs_to_delete.csv"),
    )


def _sync(folder, sp, playlists, settings):
    """Create or update a data folder the way ``make etl`` would."""
    folder.mkdir(exist_ok=True)
    db = DuckDBClient(database_path=str(folder / pu.DB_FILE))
    status: dict = {}
    run_etl(
        playlists,
        sp,
        db,
        status,
        reported_songs_sql=folder / pu.SCRIPT_FILE,
        event_playlist_uris=settings.event_playlist_ids,
        force=True,
    )
    db.close()
    assert status["status"] == "done", status["error"]


def _sql(folder, query, *params):
    con = duckdb.connect(str(folder / pu.DB_FILE))
    try:
        return con.execute(query, list(params)).fetchall()
    finally:
        con.close()


def _songs(folder):
    rows = _sql(
        folder,
        "SELECT track_uri, name, release_year, media_title, status FROM raw.tracks",
    )
    return {row[0]: row[1:] for row in rows}


def _members(folder, playlist):
    rows = _sql(
        folder,
        "SELECT t.track_uri FROM raw.playlists p"
        " JOIN raw.playlist_tracks pt ON pt.playlist_id = p.id"
        " JOIN raw.tracks t ON t.id = pt.track_id WHERE p.playlist_uri = ?",
        playlist,
    )
    return {row[0] for row in rows}


def _files(folder):
    return {
        p.name: p.read_bytes()
        for p in folder.iterdir()
        if not p.name.startswith("backup_")
    }


@pytest.fixture
def world(tmp_path, settings):
    """A synced folder, then a playlist that gained and lost songs.

    t1 reviewed by a report, t2 "Remastered", t3 removed and unused, t4 removed
    but also in another playlist. New: t5, and a compilation t6.
    """
    sp = FakeSpotify(
        {
            PL: [
                _track("t1", year=1999),
                _track("t2", "Two - 2011 Remaster", 2011),
                _track("t3"),
                _track("t4"),
            ],
            OTHER_PL: [_track("t4"), _track("o1", year=1970)],
        }
    )
    data = tmp_path / "exe"
    _sync(data, sp, [PL, OTHER_PL], settings)
    (data / pu.CSV_FILE).write_text(f"playlist_id\n{OTHER_PL}\n")
    db = DuckDBClient(database_path=str(data / pu.DB_FILE))
    record_report(db, data / pu.SCRIPT_FILE, "t1", "correct", 1969)
    db.close()
    sp.playlists[PL] = [
        sp.playlists[PL][0],
        sp.playlists[PL][1],
        _track("t5", 'O\'Five "x"', 2005),
        _track("t6", album="Greatest Hits"),
    ]
    mb = FakeMusicBrainz(
        isrc={"t2": 1975, "t5": 2001}, search={"Two": 1975, 'O\'Five "x"': 2002}
    )
    return data, sp, mb, tmp_path / "updates" / f"{PL}.json"


def _check(world, settings, **kwargs):
    data, sp, mb, out = world
    return pu.check(data, PL, sp, mb, settings, out, **kwargs)


def _decide(out, decisions=None, removed=None, **proposed):
    """Fill in the JSON the way the reviewer would."""
    document = json.loads(out.read_text())
    for song in document["songs"]:
        uri = song["track_uri"]
        song["decision"] = (decisions or {}).get(uri, "accept")
        song["proposed"].update(proposed.get(uri, {}))
    for song in document["removed"]:
        song["decision"] = (removed or {}).get(song["track_uri"], "delete")
    out.write_text(json.dumps(document))


def test_check_lists_songs_without_changing_the_data(world, settings):
    """Agreeing years are sure; reviewed, removed and compilation are apart."""
    data, _, _, out = world
    before = _files(data)
    result = _check(world, settings)

    assert _files(data) == before
    songs = {s["track_uri"]: s for s in json.loads(out.read_text())["songs"]}
    assert set(songs) == {"t2", "t5"}
    assert songs["t2"]["confidence"] == "sure"
    assert songs["t2"]["proposed"] == {
        "year": 1975,
        "title": "Two",
        "media_title": None,
    }
    assert songs["t2"]["current"]["year"] == 2011 and songs["t2"]["in_db"]
    assert len(songs["t2"]["sources"]) == 2
    assert songs["t5"]["confidence"] == "doubtful"
    assert songs["t5"]["proposed"]["year"] is None and not songs["t5"]["in_db"]
    assert [(s["track_uri"], s["other_playlists"]) for s in result["removed"]] == [
        ("t3", 0),
        ("t4", 1),
    ]
    assert [s["track_uri"] for s in result["compilation_skipped"]] == ["t6"]
    assert result["summary"] == {
        "live": 4,
        "already_reviewed": 1,
        "already_deleted": 0,
        "to_review": 2,
        "sure": 1,
        "doubtful": 1,
        "not_checked": 0,
        "remaining": 0,
        "to_link": 0,
        "removed": 2,
        "compilation_skipped": 1,
    }


def test_year_later_than_spotify_is_doubtful(world, settings):
    """Two agreeing lookups cannot postdate Spotify's release."""
    world[2].isrc["t2"] = world[2].search["Two"] = 2015
    songs = _check(world, settings)["songs"]
    assert (songs[0]["confidence"], songs[0]["proposed"]["year"]) == ("doubtful", None)


def test_resume_retries_and_keeps_hand_edits(world, settings):
    """Finished lookups and edits survive; refused ones are asked again."""
    _, _, mb, out = world
    result = _check(world, settings, limit=1)
    assert result["summary"]["remaining"] == 1

    mb.busy = {'O\'Five "x"'}
    result = _check(world, settings)
    assert result["summary"]["not_checked"] == 1
    _decide(out, t2={"year": 1974}, t5={"year": 1998})

    mb.busy, mb.asked = set(), []
    result = _check(world, settings)
    assert mb.asked == ['O\'Five "x"']
    songs = {s["track_uri"]: s for s in result["songs"]}
    assert songs["t2"]["proposed"]["year"] == 1974
    assert songs["t5"]["proposed"]["year"] == 1998
    assert songs["t5"]["decision"] == "accept"
    assert songs["t5"]["lookup"]["status"] == "ok"
    assert result["removed"][0]["decision"] == "delete"


def test_check_stops_after_several_refusals(tmp_path, settings):
    """An unreachable server leaves the rest for the next run."""
    sp = FakeSpotify({PL: [_track(f"n{i}") for i in range(8)]})
    mb = FakeMusicBrainz(busy={f"Song n{i}" for i in range(8)})
    result = pu.check(tmp_path, PL, sp, mb, settings, tmp_path / "out.json")
    assert result["stopped_early"]
    assert result["summary"]["not_checked"] == 5
    assert result["summary"]["remaining"] == 3
    assert not (tmp_path / pu.DB_FILE).exists()


def test_apply_writes_syncs_and_verifies(world, settings):
    """Corrections are applied, only unused removals deleted, backups kept."""
    data, sp, _, out = world
    _check(world, settings)
    _decide(out, t5={"year": 2001})
    before = _files(data)

    report = pu.apply(data, out, sp, settings)

    songs = _songs(data)
    assert songs["t1"][1:] == (1969, None, "reviewed")
    assert songs["t2"] == ("Two", 1975, None, "reviewed")
    assert songs["t5"] == ('O\'Five "x"', 2001, None, "reviewed")
    assert set(songs) == {"t1", "t2", "t4", "t5", "o1"}
    assert _members(data, PL) == {"t1", "t2", "t5"}
    assert _members(data, OTHER_PL) == {"t4", "o1"}
    assert report["removed_deleted"] == ["t3"] and report["removed_kept"] == ["t4"]
    assert report["compilation_skipped"] == ["t6"]
    assert PL in (data / pu.CSV_FILE).read_text()
    assert len(report["backups"]) == 3
    for name, content in before.items():
        assert next(data.glob(f"backup_*_{name}")).read_bytes() == content

    applied, files = _songs(data), _files(data)
    pu.apply(data, out, sp, settings)
    assert _songs(data) == applied
    assert _files(data)[pu.SCRIPT_FILE] == files[pu.SCRIPT_FILE]
    assert _files(data)[pu.CSV_FILE] == files[pu.CSV_FILE]
    assert len(list(data.glob("backup_*"))) == 6


def test_apply_keeps_reviewed_years_missing_from_the_script(world, settings):
    """A year reviewed only in the database is not reverted by the sync."""
    data, sp, _, out = world
    (data / pu.SCRIPT_FILE).unlink()
    _check(world, settings)
    _decide(out, t5={"year": 2001})

    report = pu.apply(data, out, sp, settings)

    assert report["kept_reviewed"] == ["t1"]
    assert _songs(data)["t1"][1:] == (1969, None, "reviewed")
    assert read_script(data / pu.SCRIPT_FILE)["t1"].year == 1969


def test_apply_reports_merged_duplicates(world, settings):
    """A cleaned title that matches another song keeps the earliest year."""
    data, sp, _, out = world
    sp.playlists[OTHER_PL].append(_track("o2", "Two", 1975))
    _sync(data, sp, [OTHER_PL], settings)
    # Sync before t2 is corrected, so both copies are in the database.
    result = _check(world, settings)
    assert result["merges"] == [
        {
            "titles": ["Two - 2011 Remaster", "Two"],
            "track_uris": ["t2", "o2"],
            "kept": "t2",
        }
    ]
    _decide(out, t5={"year": 2001})

    report = pu.apply(data, out, sp, settings)

    assert report["merged"] == ["o2 into t2 (1975)"]
    assert _members(data, OTHER_PL) == {"t4", "o1", "t2"}
    pu.apply(data, out, sp, settings)
    assert "o2" not in _songs(data)


@pytest.mark.parametrize(
    ("target", "message"),
    [
        ("src.etl.pipeline.enrich_genres", "The sync failed"),
        ("src.etl.pipeline.fetch_all_tracks_enriched", "The sync failed"),
        ("src.etl.pipeline.apply_reported_songs", "Verification failed"),
    ],
)
def test_failure_restores_the_files(world, settings, target, message):
    """Any failure after the backup puts every file back byte for byte."""
    data, sp, _, out = world
    _check(world, settings)
    _decide(out, t5={"year": 2001})
    (data / pu.CSV_FILE).unlink()
    before = _files(data)
    # The last case does nothing instead of replaying the script.
    effect = None if "reported" in target else RuntimeError("boom")

    with patch(target, side_effect=effect), pytest.raises(pu.UpdateError) as error:
        pu.apply(data, out, sp, settings)

    assert message in str(error.value)
    assert _files(data) == before


@pytest.mark.parametrize(
    ("proposed", "message"),
    [({}, "t5"), ({"year": 3000}, "valid year"), ({"year": "2001"}, "valid year")],
)
def test_invalid_file_touches_nothing(world, settings, proposed, message):
    """Validation happens before any backup."""
    data, sp, _, out = world
    _check(world, settings)
    _decide(out, t5=proposed)
    before = _files(data)
    with pytest.raises(pu.UpdateError, match=message):
        pu.apply(data, out, sp, settings)
    assert _files(data) == before and not list(data.glob("backup_*"))


def test_changed_playlist_needs_a_new_check(world, settings):
    """The approval only covers the songs that were checked."""
    data, sp, _, out = world
    _check(world, settings)
    _decide(out, {"t5": "skip"})
    sp.playlists[PL].append(_track("t9"))
    with pytest.raises(pu.UpdateError, match="run check again"):
        pu.apply(data, out, sp, settings)
    assert not list(data.glob("backup_*"))


def test_locked_database(world, settings):
    """A running server gives a clear message."""
    data, sp, _, out = world
    _check(world, settings)
    _decide(out, {"t5": "skip"})
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import duckdb,sys; c=duckdb.connect(sys.argv[1]); print(1, flush=True);"
            " sys.stdin.read()",
            str(data / pu.DB_FILE),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    try:
        assert holder.stdout.readline().strip() == b"1"
        with pytest.raises(pu.UpdateError, match="stop the server"):
            pu.apply(data, out, sp, settings)
        with pytest.raises(pu.UpdateError, match="stop the server"):
            _check(world, settings)
    finally:
        holder.communicate()


def test_copy_from_brings_the_corrections_to_dev(world, settings, tmp_path):
    """Dev gets accepted and earlier corrections, except where it deleted."""
    data, sp, _, out = world
    _check(world, settings)
    _decide(out, t5={"year": 2001})
    pu.apply(data, out, sp, settings)
    dev = tmp_path / "dev"
    _sync(dev, sp, [OTHER_PL], settings)

    report = pu.apply(dev, out, sp, settings, copy_from=data)

    assert _songs(dev)["t1"][1:] == (1969, None, "reviewed")
    assert _songs(dev)["t2"] == ("Two", 1975, None, "reviewed")
    assert _members(dev, PL) == {"t1", "t2", "t5"}
    files = _files(dev)
    pu.apply(dev, out, sp, settings, copy_from=data)
    assert _files(dev)[pu.SCRIPT_FILE] == files[pu.SCRIPT_FILE]

    db = DuckDBClient(database_path=str(dev / pu.DB_FILE))
    record_report(db, dev / pu.SCRIPT_FILE, "t1", "delete")
    db.close()
    report = pu.apply(dev, out, sp, settings, copy_from=data)
    assert report["deleted_entry"] == ["t1"]
    assert "t1" not in _songs(dev)


def test_event_playlist_is_researched_by_hand(tmp_path, settings):
    """No lookups; composers go in their own block; copies of rows stay."""
    sp = FakeSpotify({CLASSICAL: [_track("c1", "Aria - Remastered", 1999)]})
    mb = FakeMusicBrainz()
    data, out = tmp_path / "exe", tmp_path / "out.json"
    data.mkdir()
    result = pu.check(data, CLASSICAL, sp, mb, settings, out)
    song = result["songs"][0]
    assert result["kind"] == "classical" and not mb.asked
    assert song["lookup"]["status"] == "skipped" and song["confidence"] == "doubtful"
    assert song["proposed"] == {
        "year": None,
        "title": "Aria - Remastered",
        "media_title": None,
    }

    _decide(out, c1={"year": 1786})
    with pytest.raises(pu.UpdateError, match="composer"):
        pu.apply(data, out, sp, settings)
    _decide(out, c1={"year": 1786, "media_title": "Mozart"})
    pu.apply(data, out, sp, settings)

    assert _songs(data)["c1"] == ("Aria - Remastered", 1786, "Mozart", "reviewed")
    assert "-- composers:" in (data / pu.SCRIPT_FILE).read_text()


def test_measure_reports_against_hand_corrected_years(world, settings):
    """Only songs with a correct entry are measured, without any change."""
    data, sp, mb, _ = world
    mb.isrc["t1"] = mb.search["Song t1"] = 1969
    before, lines = _files(data), []
    totals = pu.measure(data, sp, mb, settings, out=lines.append)
    assert (totals["measured"], totals["sure_right"], totals["spotify_right"]) == (
        1,
        1,
        0,
    )
    assert _files(data) == before
    partial = pu.measure(data, sp, mb, settings, max_seconds=0, out=lines.append)
    assert partial["stopped"] and partial["next_offset"] == 0


def test_cli_checks_and_reports_errors(world, settings, capsys):
    """The CLI normalises the playlist and exits 1 on problems."""
    data, sp, mb, out = world
    with (
        patch("src.cli.update_playlist.get_settings", return_value=settings),
        patch("src.cli.update_playlist.get_spotify_client", return_value=sp),
        patch("src.cli.update_playlist.MusicBrainz", return_value=mb),
    ):
        main(
            [
                "check",
                f"spotify:playlist:{PL}",
                "--data-dir",
                str(data),
                "--out",
                str(out),
            ]
        )
        assert "sure: 1" in capsys.readouterr().out
        with pytest.raises(SystemExit) as stop:
            main(["apply", str(out), "--data-dir", str(data / "missing")])
    assert stop.value.code == 1
    assert "not found" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["check", PL, "--db", "dev", "--data-dir", str(data)])


def test_empty_spotify_answer_is_an_error(world, settings):
    """An empty answer must not read as "every song was removed"."""
    world[1].playlists[PL] = []
    with pytest.raises(pu.UpdateError, match="no tracks"):
        _check(world, settings)
    assert not world[3].exists()


BULK = """
-- hand-written cleanup
DELETE FROM raw.tracks_artists
WHERE track_id IN (SELECT id FROM raw.tracks WHERE track_uri IN (
    't2', -- Rock 'n' roll
    't5'
));
DELETE FROM raw.playlist_tracks
WHERE track_id IN (SELECT id FROM raw.tracks WHERE track_uri IN (
    't2',
    't5'
));
DELETE FROM raw.tracks WHERE track_uri IN (
    't2',
    't5'
);
"""


def test_songs_deleted_by_hand_written_sql(world, settings):
    """Bulk deletes count, whatever entries the songs also have."""
    data, sp, mb, out = world
    path = data / pu.SCRIPT_FILE
    old = (
        "\n-- song: t2 | correct | 2020-01-01 | x\n"
        "UPDATE raw.tracks SET release_year = 1980, status = 'reviewed' "
        "WHERE track_uri = 't2';\n"
    )
    later = (
        "\n-- song: o1 | review | 2020-01-01 | y\n"
        "UPDATE raw.tracks SET status = 'in_review' WHERE track_uri = 'o1';\n"
    )
    path.write_text(path.read_text() + old + BULK + later)

    script = read_script(path)
    assert [u for u, s in script.items() if s.action == "delete"] == ["t2", "t5"]
    assert script["t2"].year is None and script["o1"].action == "review"
    with pytest.raises(ValueError, match="delete"):
        record_corrections(path, [Correction("t2", "x", 1975)])
    # Rewriting the neighbouring entry leaves the bulk statements alone.
    before = path.read_text()
    record_corrections(path, [Correction("o1", "y", 1970)])
    assert BULK in path.read_text() and before.split("-- song: o1")[0] in (
        path.read_text()
    )

    result = _check(world, settings)
    assert result["summary"]["already_deleted"] == 2
    assert result["songs"] == []
    report = pu.apply(data, out, sp, settings, copy_from=None)
    assert {"t2", "t5"}.isdisjoint(_songs(data))
    assert _members(data, PL) == {"t1"}
    assert report["accepted"] == []
    assert pu.measure(data, sp, mb, settings, out=lambda _: None)["measured"] == 2

    dev = data.parent / "dev"
    _sync(dev, sp, [OTHER_PL], settings)
    report = pu.apply(dev, out, sp, settings, copy_from=data)
    assert report["deleted_in_source"] == ["t2", "t5"]


def test_report_leaves_bulk_statements_listing_the_song(tmp_path):
    """A hand statement after an entry is not swallowed by its rewrite."""
    path = tmp_path / pu.SCRIPT_FILE
    bulk = (
        "UPDATE raw.tracks SET status = 'reviewed' WHERE track_uri IN (\n    't1'\n);\n"
    )
    path.write_text(
        "-- song: t1 | review | 2020-01-01 | x\n"
        "UPDATE raw.tracks SET status = 'in_review' WHERE track_uri = 't1';\n" + bulk
    )
    record_corrections(path, [Correction("t1", "x", 1969)])
    assert path.read_text().endswith(bulk)
    assert "in_review" not in path.read_text()


def _merged_world(tmp_path, settings, raw="Two - Remastered", stored_year=1990):
    """A live song already merged into a stored copy from another playlist."""
    sp = FakeSpotify(
        {
            PL: [_track("new", raw, 2011)],
            OTHER_PL: [_track("old", "Two", stored_year)],
        }
    )
    data = tmp_path / "exe"
    _sync(data, sp, [OTHER_PL], settings)
    mb = FakeMusicBrainz(isrc={"new": 1975}, search={"Two": 1975})
    return data, sp, mb, tmp_path / "out.json"


@pytest.mark.parametrize("raw", ["Two", "Two - Remastered"])
def test_merged_song_is_reviewed_through_its_copy(tmp_path, settings, raw):
    """The year goes to the song and its copy, and the next check is empty."""
    world = data, sp, _, out = _merged_world(tmp_path, settings, raw)
    result = _check(world, settings)
    (song,) = result["songs"]
    assert song["copy_of"] == {"track_uri": "old", "year": 1990}
    assert song["current"] == {"year": 1990, "title": "Two", "media_title": None}
    assert not song["in_db"] and song["proposed"]["year"] == 1975
    _decide(out)

    pu.apply(data, out, sp, settings)

    assert _songs(data) == {"old": ("Two", 1975, None, "reviewed")}
    assert _members(data, PL) == _members(data, OTHER_PL) == {"old"}
    script = read_script(data / pu.SCRIPT_FILE)
    assert script["new"].year == script["old"].year == 1975
    files = _files(data)
    pu.apply(data, out, sp, settings)
    assert _files(data)[pu.SCRIPT_FILE] == files[pu.SCRIPT_FILE]
    again = _check(world, settings)
    assert again["songs"] == [] and again["removed"] == []
    assert again["summary"]["already_reviewed"] == 1
    assert again["summary"]["to_link"] == 0


def test_song_and_its_copy_in_one_playlist(tmp_path, settings):
    """The pair is listed once; skipped, it is all that stays to review."""
    sp = FakeSpotify({PL: [_track("a", "Two"), _track("t1")]})
    data, out = tmp_path / "exe", tmp_path / "out.json"
    _sync(data, sp, [PL], settings)
    sp.playlists[PL].append(_track("b", "Two", 2011))
    world = data, sp, FakeMusicBrainz(), out

    result = _check(world, settings)
    assert [s["track_uri"] for s in result["songs"]] == ["t1", "b"]
    assert result["songs"][1]["copy_of"]["track_uri"] == "a"
    _decide(out, {"b": "skip"}, t1={"year": 1990})
    pu.apply(data, out, sp, settings)

    again = _check(world, settings)
    assert [s["track_uri"] for s in again["songs"]] == ["b"]


def test_reviewed_copy_is_not_overwritten_by_its_twin(tmp_path, settings):
    """A new twin of a reviewed song takes its year and title."""
    world = data, sp, _, out = _merged_world(tmp_path, settings)
    db = DuckDBClient(database_path=str(data / pu.DB_FILE))
    record_report(db, data / pu.SCRIPT_FILE, "old", "correct", 2015)
    db.close()

    result = _check(world, settings)
    assert result["songs"] == []
    assert result["summary"]["already_reviewed"] == 1
    assert result["summary"]["to_link"] == 1
    report = pu.apply(data, out, sp, settings)

    # Without its entry, Spotify's earlier 2011 would have won.
    assert report["kept_reviewed"] == ["new"]
    assert _songs(data) == {"old": ("Two", 2015, None, "reviewed")}
    assert _members(data, PL) == {"old"}
    assert _check(world, settings)["summary"]["to_link"] == 0


def test_title_cleaning_merge_keeps_the_accepted_year(tmp_path, settings):
    """A stale earlier year on the other copy does not win."""
    sp = FakeSpotify(
        {
            PL: [_track("new", "Two - Remastered", 2011)],
            OTHER_PL: [_track("old", "Two", 1970)],
        }
    )
    data, out = tmp_path / "exe", tmp_path / "out.json"
    _sync(data, sp, [PL, OTHER_PL], settings)
    _check((data, sp, FakeMusicBrainz(), out), settings)
    _decide(out, new={"year": 1975})

    report = pu.apply(data, out, sp, settings)

    assert report["copies_updated"] == ["old"]
    assert _songs(data) == {"new": ("Two", 1975, None, "reviewed")}


def test_duplicates_accepted_with_different_years(tmp_path, settings):
    """One song cannot have two years."""
    sp = FakeSpotify({PL: [_track("a", "Two"), _track("b", "Two")]})
    data, out = tmp_path / "exe", tmp_path / "out.json"
    data.mkdir()
    pu.check(data, PL, sp, FakeMusicBrainz(), settings, out)
    _decide(out, a={"year": 1970}, b={"year": 1971})
    with pytest.raises(pu.UpdateError, match="different years"):
        pu.apply(data, out, sp, settings)
    assert not (data / pu.DB_FILE).exists()


def test_wrong_year_on_merged_copy_fails_verification(tmp_path, settings):
    """The kept copy of an accepted song is checked too."""
    data, sp, mb, out = _merged_world(tmp_path, settings, stored_year=1970)
    _check((data, sp, mb, out), settings)
    _decide(out)
    before = _files(data)
    with patch.object(pu, "_extend_to_copies"):
        with pytest.raises(pu.UpdateError, match="year 1970, not 1975"):
            pu.apply(data, out, sp, settings)
    assert _files(data) == before


def test_finished_lookups_are_never_remaining(world, settings):
    """``--limit 0`` keeps what was looked up and counts only the rest."""
    _check(world, settings, limit=1)
    summary = _check(world, settings, limit=0)["summary"]
    assert (summary["remaining"], summary["to_review"]) == (1, 2)
    _check(world, settings)
    assert _check(world, settings, limit=0)["summary"]["remaining"] == 0
