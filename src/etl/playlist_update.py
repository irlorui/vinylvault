"""Check a playlist's songs against MusicBrainz and apply approved corrections.

Everything works on one data folder holding ``vinylvault.duckdb``,
``reported_songs.sql`` and ``playlists.csv``. ``track_uri`` is the bare Spotify
track ID, as in the database.
"""

import hashlib
import json
import logging
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import spotipy

from src.analytics.queries import delete_track
from src.backend.config import Settings
from src.backend.spotify import fetch_all_tracks_enriched, get_playlist_name
from src.etl.db import DuckDBClient
from src.etl.musicbrainz import MusicBrainz, NotChecked, TimeUp
from src.etl.pipeline import run_etl
from src.etl.reported_songs import (
    Correction,
    ScriptSong,
    _write_atomically,
    apply_reported_songs,
    one_line,
    read_script,
    record_corrections,
)
from src.etl.transformer import _is_compilation_album, _parse_year, clean_title
from src.utils.csv_reader import append_playlist_id, read_column

logger = logging.getLogger(__name__)

DB_FILE = "vinylvault.duckdb"
SCRIPT_FILE = "reported_songs.sql"
CSV_FILE = "playlists.csv"
# After this many songs in a row without an answer, stop asking MusicBrainz.
MAX_UNCHECKED_IN_A_ROW = 5


class UpdateError(Exception):
    """A problem to show to the user as it is."""


@dataclass
class Track:
    """A song as stored in the database."""

    id: int
    name: str
    year: int | None
    media_title: str | None
    status: str | None
    artists: list[str] = field(default_factory=list)
    artist_uris: set[str] = field(default_factory=set)

    @property
    def values(self) -> tuple:
        """Fields compared to tell whether a song changed."""
        return self.name, self.year, self.media_title, self.status


@dataclass
class Library:
    """Songs and playlist membership of a database."""

    tracks: dict[str, Track] = field(default_factory=dict)
    playlists: dict[str, set[str]] = field(default_factory=dict)


# ─── Reading ────────────────────────────────────────────────────────────────


def _connect(path: Path, **kwargs) -> duckdb.DuckDBPyConnection:
    """Open a database, turning a lock held elsewhere into a clear message."""
    try:
        return duckdb.connect(str(path), **kwargs)
    except (duckdb.IOException, duckdb.ConnectionException) as error:
        if "lock" in str(error).lower() or "different config" in str(error):
            raise UpdateError(f"{path} is in use: stop the server first.") from error
        raise


def _load_library(con: duckdb.DuckDBPyConnection) -> Library:
    """Read songs and playlists, also from a database not yet migrated."""
    columns = {
        row[0]
        for row in con.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = 'raw' AND table_name = 'tracks'"
        ).fetchall()
    }
    library = Library()
    if not columns:
        return library
    media = "media_title" if "media_title" in columns else "NULL"
    status = "status" if "status" in columns else "NULL"
    for uri, track_id, name, year, media_title, state in con.execute(
        f"SELECT track_uri, id, name, release_year, {media}, {status}"
        " FROM raw.tracks ORDER BY id"
    ).fetchall():
        library.tracks[uri] = Track(track_id, name or "", year, media_title, state)
    for uri, artist_uri, name in con.execute(
        "SELECT t.track_uri, a.artist_uri, a.name FROM raw.tracks t"
        " JOIN raw.tracks_artists ta ON ta.track_id = t.id"
        " JOIN raw.artists a ON a.id = ta.artist_id ORDER BY a.id"
    ).fetchall():
        library.tracks[uri].artists.append(name or "")
        library.tracks[uri].artist_uris.add(artist_uri)
    for playlist, uri in con.execute(
        "SELECT p.playlist_uri, t.track_uri FROM raw.playlists p"
        " LEFT JOIN raw.playlist_tracks pt ON pt.playlist_id = p.id"
        " LEFT JOIN raw.tracks t ON t.id = pt.track_id"
    ).fetchall():
        members = library.playlists.setdefault(playlist, set())
        if uri:
            members.add(uri)
    return library


def _require_folder(data_dir: Path) -> None:
    """Stop on a mistyped folder instead of treating every song as new."""
    if not data_dir.is_dir():
        raise UpdateError(f"Data folder not found: {data_dir}")


def _read_library(data_dir: Path) -> Library:
    """Read the folder's database without being able to change it."""
    path = data_dir / DB_FILE
    if not path.exists():
        return Library()
    con = _connect(path, read_only=True)
    try:
        return _load_library(con)
    finally:
        con.close()


def _live_tracks(sp: spotipy.Spotify, playlist_id: str) -> dict[str, dict]:
    """Return the playlist's current Spotify tracks by ID, in playlist order."""
    live: dict[str, dict] = {}
    for track in fetch_all_tracks_enriched(sp, playlist_id):
        live.setdefault(track["id"], track)
    if not live:
        # Going on would list every stored song as removed.
        raise UpdateError(f"Spotify returned no tracks for playlist {playlist_id}.")
    return live


def _songs_to_delete(settings: Settings) -> set[str]:
    """Return the track IDs the ETL always deletes."""
    path = Path(settings.songs_to_delete_csv_filepath)
    if not path.exists():
        return set()
    try:
        return set(read_column(path, "track_uri"))
    except KeyError:
        return set()


def _kind(playlist_id: str, settings: Settings) -> str:
    """Return which value rules a playlist follows."""
    if playlist_id == settings.soundtrack_playlist_id:
        return "soundtrack"
    if playlist_id == settings.classical_playlist_id:
        return "classical"
    return "normal"


def _spotify_year(track: dict) -> int | None:
    return _parse_year((track.get("album") or {}).get("release_date", ""))


def _artist_names(track: dict) -> list[str]:
    return [a.get("name", "") for a in track.get("artists") or []]


def _artist_uris(track: dict) -> set[str]:
    return {a["id"] for a in track.get("artists") or [] if a.get("id")}


def _album(track: dict) -> str:
    return (track.get("album") or {}).get("name", "")


def _scope(uri: str, members: dict[str, set[str]], settings: Settings) -> str | None:
    """Return the event playlist a song is deduplicated in, or None."""
    return next(
        (p for p in settings.event_playlist_ids if uri in members.get(p, set())),
        None,
    )


def _find_copy(
    library: Library,
    track: dict,
    titles: list[str | None],
    scope: str | None,
    never: set[str],
    settings: Settings,
) -> str | None:
    """Return the stored copy a song that is not in the database merges into.

    Follows ``remove_duplicate_tracks``; the title is also compared without
    release labels. A reviewed copy is preferred, then the earliest year.
    """
    wanted = {
        value.strip().lower()
        for title in titles
        if title
        for value in (title, clean_title(title))
    }
    artists = _artist_uris(track)
    copies = [
        (stored.status != "reviewed", stored.year or 9999, stored.id, uri)
        for uri, stored in library.tracks.items()
        if stored.name.strip().lower() in wanted
        and stored.artist_uris == artists
        and stored.status != "in_review"
        and uri not in never
        and _scope(uri, library.playlists, settings) == scope
    ]
    return min(copies)[3] if artists and copies else None


def _lookup(mb: MusicBrainz, track: dict, title: str) -> tuple[dict, list[str]]:
    """Run both MusicBrainz lookups for a Spotify track.

    Returns:
        The ``lookup`` block of a song and the pages the years came from.
    """
    isrc = (track.get("external_ids") or {}).get("isrc")
    result = {"status": "ok", "isrc": isrc, "isrc_year": None, "search_year": None}
    sources: list[str] = []
    artists = _artist_names(track)
    lookups = []
    if isrc:
        lookups.append(("isrc_year", lambda: mb.isrc_year(isrc)))
    if artists:
        lookups.append(("search_year", lambda: mb.search_year(title, artists[0])))
    for key, ask in lookups:
        try:
            result[key], url = ask()
        except TimeUp:
            raise
        except NotChecked as error:
            logger.warning("Not checked: %s (%s)", title, error)
            result["status"] = "not_checked"
        else:
            if url:
                sources.append(url)
    return result, sources


def _sure_year(lookup: dict, spotify_year: int | None) -> int | None:
    """Return the year both lookups agree on, unless Spotify has an earlier one."""
    year = lookup["isrc_year"]
    if not year or year != lookup["search_year"]:
        return None
    if spotify_year and year > spotify_year:
        return None
    return year


def _sure_year_of(lookup: dict, song: dict) -> int | None:
    """Return the sure year of a song, or None if its lookup did not finish."""
    if lookup["status"] != "ok":
        return None
    return _sure_year(lookup, song["spotify_year"])


# ─── check ──────────────────────────────────────────────────────────────────


def check(
    data_dir: Path,
    playlist_id: str,
    sp: spotipy.Spotify,
    mb: MusicBrainz,
    settings: Settings,
    out: Path,
    limit: int | None = None,
) -> dict:
    """Write the JSON of songs to review, resuming an earlier one.

    Changes nothing but ``out``, which is saved after every song.

    Args:
        data_dir: Folder with the database and script.
        playlist_id: Bare Spotify playlist ID.
        sp: Spotify client.
        mb: MusicBrainz client.
        settings: Event playlist IDs and songs-to-delete CSV.
        out: JSON file to write.
        limit: Maximum number of songs to look up in this run.

    Returns:
        The written document, plus ``stopped_early``.
    """
    _require_folder(data_dir)
    library = _read_library(data_dir)
    script = read_script(data_dir / SCRIPT_FILE)
    kind = _kind(playlist_id, settings)
    name = get_playlist_name(sp, playlist_id)
    live = _live_tracks(sp, playlist_id)

    previous = {}
    if out.exists():
        previous = json.loads(out.read_text("utf-8"))
        if previous.get("playlist_id") != playlist_id:
            raise UpdateError(f"{out} belongs to another playlist.")
    old_songs = {s["track_uri"]: s for s in previous.get("songs", [])}
    old_removed = {s["track_uri"]: s for s in previous.get("removed", [])}

    never = _songs_to_delete(settings) | {
        uri for uri, song in script.items() if song.action == "delete"
    }
    deleted = never & set(live)
    skipped = [
        uri
        for uri, track in live.items()
        if kind == "normal"
        and uri not in deleted
        and uri not in library.tracks
        and _is_compilation_album(_album(track))
    ]
    reviewed = {
        uri
        for uri in live
        if uri not in deleted
        and uri in library.tracks
        and library.tracks[uri].status == "reviewed"
    }
    # Songs the ETL merged into another copy are reviewed as that copy.
    scope = playlist_id if playlist_id in settings.event_playlist_ids else None
    copy_of: dict[str, str] = {}
    copies: set[str] = set()
    merged_into: dict[str, str] = {}  # reviewed through a stored copy
    for uri, track in live.items():
        if uri in library.tracks or uri in deleted or uri in skipped:
            continue
        entry = script.get(uri, ScriptSong())
        titles = [track.get("name"), entry.name]
        found = _find_copy(library, track, titles, scope, never, settings)
        if found is None:
            continue
        stored = library.tracks[found]
        if stored.status == "reviewed" or (
            entry.action == "correct" and entry.year == stored.year
        ):
            reviewed.add(uri)
            merged_into[uri] = found
        elif found in copy_of.values():
            copies.add(uri)  # listed once, through the first of them
        else:
            copy_of[uri] = found
        copies.add(found)
    linked = library.playlists.get(playlist_id, set())
    to_link = len(set(merged_into.values()) - linked)
    listed_elsewhere = copies - set(copy_of)
    candidates = [
        uri
        for uri in live
        if uri not in deleted | reviewed | set(skipped) | listed_elsewhere
    ]
    event_songs = set().union(
        *(library.playlists.get(p, set()) for p in settings.event_playlist_ids)
    )
    removed = [
        {
            "track_uri": uri,
            "title": library.tracks[uri].name,
            "artists": library.tracks[uri].artists,
            "year": library.tracks[uri].year,
            "other_playlists": sum(
                uri in members
                for playlist, members in library.playlists.items()
                if playlist != playlist_id
            ),
            "decision": old_removed.get(uri, {}).get("decision"),
        }
        for uri in sorted(linked - set(live) - copies)
    ]

    songs = {uri: old_songs[uri] for uri in candidates if uri in old_songs}
    document = {
        "playlist_id": playlist_id,
        "playlist_name": name,
        "kind": kind,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "live_track_ids": list(live),
    }

    def save() -> None:
        listed = [songs[uri] for uri in candidates if uri in songs]
        document.update(
            songs=listed,
            removed=removed,
            compilation_skipped=[
                {
                    "track_uri": uri,
                    "title": live[uri].get("name", ""),
                    "artists": _artist_names(live[uri]),
                    "album": _album(live[uri]),
                }
                for uri in skipped
            ],
            merges=_predict_merges(
                library, playlist_id, live, songs, deleted, skipped, settings
            ),
            summary={
                "live": len(live),
                "already_reviewed": len(reviewed),
                "already_deleted": len(deleted),
                "to_review": len(candidates),
                "sure": sum(s["confidence"] == "sure" for s in listed),
                "doubtful": sum(s["confidence"] == "doubtful" for s in listed),
                "not_checked": sum(
                    s["lookup"]["status"] == "not_checked" for s in listed
                ),
                "remaining": len(candidates) - len(listed),
                "to_link": to_link,
                "removed": len(removed),
                "compilation_skipped": len(skipped),
            },
        )
        content = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
        _write_atomically(out, content.encode("utf-8"))

    def entry(uri: str, ask: bool) -> dict:
        """Build a song, keeping finished lookups and hand edits."""
        track, old = live[uri], old_songs.get(uri)
        stored = library.tracks.get(copy_of.get(uri, uri))
        current = {
            "year": stored.year if stored else _spotify_year(track),
            "title": stored.name if stored else track.get("name", ""),
            "media_title": stored.media_title if stored else None,
        }
        song = {
            "track_uri": uri,
            "artists": _artist_names(track),
            "album": _album(track),
            "in_db": uri in library.tracks,
            "current": current,
            "spotify_year": _spotify_year(track),
        }
        if uri in copy_of:
            song["copy_of"] = {"track_uri": copy_of[uri], "year": stored.year}
        if not ask:
            return {**{k: v for k, v in old.items() if k != "copy_of"}, **song}

        proposed = {"year": None, "title": current["title"], "media_title": None}
        confidence, note, sources = "doubtful", "", []
        lookup = {
            "status": "skipped",
            "isrc": (track.get("external_ids") or {}).get("isrc"),
            "isrc_year": None,
            "search_year": None,
        }
        if kind == "normal" and uri in event_songs:
            note = "Also in a soundtrack or classical playlist: follow its year rule."
        elif kind == "normal":
            proposed["title"] = clean_title(current["title"])
            proposed["media_title"] = current["media_title"]
            lookup, sources = _lookup(mb, track, proposed["title"])
            if lookup["status"] == "ok":
                proposed["year"] = _sure_year(lookup, song["spotify_year"])
                if proposed["year"]:
                    confidence = "sure"
        decision = None
        if old:  # retried: whatever was filled in by hand wins
            proposed = {
                key: value if old["proposed"].get(key) is None else old["proposed"][key]
                for key, value in proposed.items()
            }
            sources = list(dict.fromkeys(old.get("sources", []) + sources))
            note = old.get("note") or note
            decision = old.get("decision")
            if old["proposed"].get("year") not in (None, _sure_year_of(lookup, song)):
                confidence = "doubtful"
        return {
            **song,
            "lookup": lookup,
            "confidence": confidence,
            "proposed": proposed,
            "sources": sources,
            "note": note,
            "decision": decision,
        }

    for uri in list(songs):
        songs[uri] = entry(uri, ask=False)
    save()
    looked_up = unchecked = 0
    stopped_early = False
    for uri in candidates:
        if uri in songs and songs[uri]["lookup"]["status"] != "not_checked":
            continue
        if limit is not None and looked_up >= limit:
            break
        songs[uri] = entry(uri, ask=True)
        looked_up += 1
        save()
        status = songs[uri]["lookup"]["status"]
        unchecked = unchecked + 1 if status == "not_checked" else 0
        if unchecked >= MAX_UNCHECKED_IN_A_ROW:
            stopped_early = True
            break
    return {**document, "stopped_early": stopped_early}


def _predict_merges(
    library: Library,
    playlist_id: str,
    live: dict[str, dict],
    songs: dict[str, dict],
    deleted: set[str],
    skipped: list[str],
    settings: Settings,
) -> list[dict]:
    """Return songs that proposed titles would turn into duplicates.

    Follows ``remove_duplicate_tracks``: same title, artists and event playlist;
    the earliest year is kept.
    """
    members = dict(library.playlists)
    members[playlist_id] = set(live)
    groups: dict[tuple, list[tuple]] = {}
    new = [u for u in live if u not in library.tracks and u not in {*deleted, *skipped}]
    for order, uri in enumerate([*library.tracks, *new]):
        stored, song = library.tracks.get(uri), songs.get(uri)
        if stored:
            if stored.status == "in_review" and not song:
                continue
            title, year, artists = stored.name, stored.year, stored.artist_uris
        else:
            title = live[uri].get("name", "")
            year, artists = _spotify_year(live[uri]), _artist_uris(live[uri])
        proposed = (song or {}).get("proposed", {})
        new_title = proposed.get("title") or title
        year = proposed.get("year") or year
        if not artists or not new_title.strip():
            continue
        event = _scope(uri, members, settings)
        key = (new_title.strip().lower(), frozenset(artists), event)
        groups.setdefault(key, []).append((year is None, year or 0, order, uri, title))
    return [
        {
            "titles": [copy[4] for copy in copies],
            "track_uris": [copy[3] for copy in copies],
            "kept": min(copies)[3],
        }
        for copies in groups.values()
        if len(copies) > 1
        and len({copy[4].strip().lower() for copy in copies}) > 1
        and any(copy[3] in live for copy in copies)
    ]


# ─── apply ──────────────────────────────────────────────────────────────────


def _validate(document: dict) -> None:
    """Reject an edited JSON before anything is touched."""
    problems: list[str] = []
    live = set(document["live_track_ids"])
    this_year = datetime.now(timezone.utc).year
    for song in document["songs"]:
        uri, decision = song["track_uri"], song.get("decision")
        if decision not in (None, "accept", "skip"):
            problems.append(f"{uri}: unknown decision {decision!r}")
        if decision != "accept":
            continue
        proposed = song["proposed"]
        label = f"{uri} ({song['current']['title']})"
        year = proposed.get("year")
        if type(year) is not int or not 1000 <= year <= this_year:
            problems.append(f"{label}: accepted without a valid year ({year!r})")
        for key in ("title", "media_title"):
            value = proposed.get(key)
            if value is not None and not (isinstance(value, str) and value.strip()):
                problems.append(f"{label}: {key} must be text or null")
        if document["kind"] == "classical" and not proposed.get("media_title"):
            problems.append(f"{label}: classical songs need media_title (composer)")
        if uri not in live:
            problems.append(f"{label}: not in live_track_ids")
    for song in document["removed"]:
        if song.get("decision") not in (None, "delete", "keep"):
            problems.append(
                f"{song['track_uri']}: unknown decision {song['decision']!r}"
            )
        if song["track_uri"] in live:
            problems.append(f"{song['track_uri']}: still in the playlist")
    if problems:
        raise UpdateError("The file is not valid:\n  " + "\n  ".join(problems))


def _backup(data_dir: Path) -> dict[Path, Path | None]:
    """Copy the three data files; a file that does not exist maps to None."""
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    names = (DB_FILE, SCRIPT_FILE, CSV_FILE)
    suffix, number = stamp, 1
    while any((data_dir / f"backup_{suffix}_{n}").exists() for n in names):
        number += 1
        suffix = f"{stamp}-{number}"
    backups: dict[Path, Path | None] = {}
    for name in names:
        path = data_dir / name
        if not path.exists():
            backups[path] = None
            continue
        copy = data_dir / f"backup_{suffix}_{name}"
        shutil.copy2(path, copy)
        if copy.read_bytes() != path.read_bytes():
            raise UpdateError(f"Backup of {path} does not match the original.")
        backups[path] = copy
    return backups


def _restore(backups: dict[Path, Path | None]) -> None:
    """Put the data files back byte for byte."""
    for path, copy in backups.items():
        if path.name == DB_FILE:
            path.with_name(f"{path.name}.wal").unlink(missing_ok=True)
        if copy is None:
            path.unlink(missing_ok=True)
        else:
            shutil.copy2(copy, path)


def _copied_corrections(
    source: Path, live: dict[str, dict], block: str, report: dict
) -> dict[str, Correction]:
    """Return what another folder knows about the playlist's live songs."""
    library = _read_library(source)
    script = read_script(source / SCRIPT_FILE)
    corrections = {}
    for uri, track in live.items():
        entry, stored = script.get(uri, ScriptSong()), library.tracks.get(uri)
        if entry.action == "delete":
            report["deleted_in_source"].append(uri)
            continue
        reviewed = stored is not None and stored.status == "reviewed"
        year = entry.year
        if year is None and reviewed:
            year = stored.year
        name = entry.name
        if name is None and reviewed and stored.name != track.get("name", ""):
            name = stored.name
        media_title = entry.media_title or (stored.media_title if stored else None)
        if year is None and name is None and media_title is None:
            continue
        corrections[uri] = Correction(
            uri, _label(track), year, name, media_title, block
        )
    return corrections


def _label(track: dict) -> str:
    return f"{track.get('name', '')} — {', '.join(_artist_names(track))}"


def apply(
    data_dir: Path,
    json_path: Path,
    sp: spotipy.Spotify,
    settings: Settings,
    copy_from: Path | None = None,
) -> dict:
    """Write the accepted corrections, sync the playlist and verify the result.

    The database, script and CSV are backed up first and restored if anything
    fails.

    Args:
        data_dir: Folder with the database, script and playlists CSV.
        json_path: File written by ``check``, with decisions filled in.
        sp: Spotify client.
        settings: Event playlist IDs and songs-to-delete CSV.
        copy_from: Folder whose corrections for this playlist are also copied.

    Returns:
        A report of what was done.

    Raises:
        UpdateError: If the file or folder is not usable, or applying failed.
    """
    _require_folder(data_dir)
    document = json.loads(json_path.read_text("utf-8"))
    _validate(document)
    playlist_id = document["playlist_id"]
    live = _live_tracks(sp, playlist_id)
    if set(live) != set(document["live_track_ids"]):
        raise UpdateError("The playlist changed since the check: run check again.")
    db_path = data_dir / DB_FILE
    if db_path.exists():
        con = _connect(db_path)
        con.execute("CHECKPOINT")
        con.close()

    report: dict = {
        key: []
        for key in (
            "accepted",
            "deleted_entry",
            "deleted_in_source",
            "copies_updated",
            "kept_reviewed",
            "reverted_titles",
            "merged",
            "compilation_skipped",
            "removed_deleted",
            "removed_kept",
            "changed_by_script",
        )
    }
    copied: dict[str, Correction] = {}
    block = "composers" if document["kind"] == "classical" else "titles"
    if copy_from is not None:
        if not (copy_from / DB_FILE).exists():
            raise UpdateError(f"No database to copy from in {copy_from}")
        if copy_from.resolve() == data_dir.resolve():
            raise UpdateError("--copy-from must be a different folder.")
        copied = _copied_corrections(copy_from, live, block, report)

    backups = _backup(data_dir)
    report["backups"] = [str(copy) for copy in backups.values() if copy]
    try:
        _apply(data_dir, document, live, copied, sp, settings, report)
    except BaseException as error:
        _restore(backups)
        if not isinstance(error, Exception):
            raise
        raise UpdateError(
            f"{error}\nNothing changed: the files were restored from the backup."
        ) from error
    return report


def _apply(
    data_dir: Path,
    document: dict,
    live: dict[str, dict],
    copied: dict[str, Correction],
    sp: spotipy.Spotify,
    settings: Settings,
    report: dict,
) -> None:
    """Do the changes of ``apply``; the caller restores the files on failure."""
    playlist_id, kind = document["playlist_id"], document["kind"]
    script_path = data_dir / SCRIPT_FILE
    script = read_script(script_path)
    block = "composers" if kind == "classical" else "titles"
    never = _songs_to_delete(settings) | {
        uri for uri, song in script.items() if song.action == "delete"
    }
    db = DuckDBClient(database_path=str(data_dir / DB_FILE))
    try:
        db.run_migrations()
        before = _load_library(db.connection)

        corrections = dict(copied)
        expected = {
            uri: {"year": c.year, "title": c.name, "media_title": c.media_title}
            for uri, c in copied.items()
        }
        for song in document["songs"]:
            if song.get("decision") != "accept":
                continue
            uri, proposed = song["track_uri"], song["proposed"]
            track = live[uri]
            title, media = proposed.get("title"), proposed.get("media_title")
            item = corrections.get(uri) or Correction(
                uri, _label(track), media_block=block
            )
            item.year = proposed["year"]
            known = script.get(uri, ScriptSong())
            if title is not None:
                title = one_line(title)
                # An older statement for this title must be replaced as well.
                differs = title != track.get("name", "")
                item.name = title if differs or known.name or item.name else None
            if media is not None:
                item.media_title = media = one_line(media)
            corrections[uri] = item
            expected[uri] = {
                "year": item.year,
                "title": title or item.name,
                "media_title": media or item.media_title,
            }
            report["accepted"].append(uri)

        _extend_to_copies(
            document, live, before, script, corrections, never, settings, report
        )

        for uri in sorted(never & set(corrections)):
            del corrections[uri]
            expected.pop(uri, None)
            report["deleted_entry"].append(uri)
        report["accepted"] = [u for u in report["accepted"] if u in corrections]

        # The sync overwrites years with Spotify's: keep the reviewed ones that
        # are not in the script yet.
        scope = playlist_id if playlist_id in settings.event_playlist_ids else None
        for uri, track in live.items():
            stored, known = before.tracks.get(uri), script.get(uri, ScriptSong())
            merged = stored is None
            if merged:  # a copy of a stored song must not undo its reviewed year
                titles = [track.get("name"), known.name]
                found = _find_copy(before, track, titles, scope, never, settings)
                stored = before.tracks.get(found)
            if not stored or stored.status != "reviewed" or uri in never:
                continue
            planned = corrections.get(uri)
            if known.action is None and stored.year and not (planned and planned.year):
                item = planned or Correction(uri, _label(track))
                item.year = stored.year
                if merged and stored.name != track.get("name", ""):
                    item.name = stored.name
                    expected.setdefault(uri, {})["title"] = stored.name
                corrections[uri] = item
                expected.setdefault(uri, {})["year"] = stored.year
                report["kept_reviewed"].append(uri)
            planned = corrections.get(uri)
            if (
                not merged
                and stored.name != track.get("name", "")
                and not known.name
                and not (planned and planned.name)
                and not (expected.get(uri) or {}).get("title")
            ):
                report["reverted_titles"].append(
                    f"{uri}: {stored.name!r} -> {track.get('name', '')!r}"
                )

        append_playlist_id(data_dir / CSV_FILE, playlist_id)
        record_corrections(script_path, list(corrections.values()))

        status: dict = {}
        run_etl(
            [playlist_id],
            sp,
            db,
            status,
            songs_to_delete_csv=Path(settings.songs_to_delete_csv_filepath),
            reported_songs_sql=script_path,
            event_playlist_uris=settings.event_playlist_ids,
            force=True,
        )
        if status["status"] != "done":
            raise UpdateError(f"The sync failed: {status['error']}")
        if status["playlists_processed"] != 1:
            row = db.connection.execute(
                "SELECT error FROM metadata.etl_log WHERE playlist_id = ?"
                " AND status = 'error' ORDER BY id DESC LIMIT 1",
                [playlist_id],
            ).fetchone()
            raise UpdateError(f"The sync failed: {row[0] if row else 'unknown'}")

        for song in document["removed"]:
            uri = song["track_uri"]
            if song.get("decision") != "delete":
                continue
            members = _load_library(db.connection).playlists
            if any(uri in songs for songs in members.values()):
                report["removed_kept"].append(uri)
            elif delete_track(db, uri):
                report["removed_deleted"].append(uri)

        _verify(db, document, before, live, expected, never, script_path, report)
    finally:
        db.close()


def _extend_to_copies(
    document: dict,
    live: dict[str, dict],
    before: Library,
    script: dict[str, ScriptSong],
    corrections: dict[str, Correction],
    never: set[str],
    settings: Settings,
    report: dict,
) -> None:
    """Give the duplicates of each corrected song the same values.

    Duplicate removal keeps the earliest year, so an old wrong year on any copy
    would win over the correction. Reviewed copies are not overwritten, unless
    the check showed the song as a copy of them.

    Raises:
        UpdateError: If accepted duplicates have different years.
    """
    playlist_id = document["playlist_id"]
    listed = {song["track_uri"]: song for song in document["songs"]}
    accepted = [u for u, s in listed.items() if s.get("decision") == "accept"]
    members = {**before.playlists, playlist_id: set(live)}

    def title_of(uri: str) -> str:
        """Return the title a song will have after the sync."""
        planned, known = corrections.get(uri), script.get(uri, ScriptSong())
        if planned and planned.name:
            return planned.name
        if known.name:
            return known.name
        return live[uri].get("name", "") if uri in live else before.tracks[uri].name

    def group_of(uri: str) -> tuple:
        stored = before.tracks.get(uri)
        artists = stored.artist_uris if stored else _artist_uris(live[uri])
        return frozenset(artists), _scope(uri, members, settings)

    years: dict[tuple, tuple[int, str]] = {}
    for uri in accepted:
        if uri in never:
            continue
        key = (title_of(uri).strip().lower(), *group_of(uri))
        year, other = years.setdefault(key, (corrections[uri].year, uri))
        if year != corrections[uri].year:
            raise UpdateError(
                f"{other} and {uri} are the same song but were accepted with"
                " different years."
            )

    others = [u for u in corrections if u not in accepted]
    done = set(accepted)
    for source in [*accepted, *others]:  # accepted values take precedence
        item = corrections[source]
        if source in never or item.year is None:
            continue
        title, group = title_of(source).strip(), group_of(source)
        copy_of = (listed.get(source, {}).get("copy_of") or {}).get("track_uri")
        for uri in [*before.tracks, *(u for u in live if u not in before.tracks)]:
            if uri in done or uri in never:
                continue
            stored, known = before.tracks.get(uri), script.get(uri, ScriptSong())
            if uri != copy_of:
                if group_of(uri) != group:
                    continue
                name = title_of(uri).strip()
                if stored is None and uri not in listed and name != title:
                    name = clean_title(name)
                if name.lower() != title.lower():
                    continue
                reviewed = stored is not None and stored.status == "reviewed"
                taken = source in others and uri in corrections
                if reviewed or known.action == "correct" or taken:
                    continue
            if stored and stored.status == "in_review":
                continue
            spotify = live[uri].get("name", "") if uri in live else stored.name
            corrections[uri] = Correction(
                uri,
                _label(live[uri])
                if uri in live
                else f"{stored.name} — {', '.join(stored.artists)}",
                item.year,
                title if title != spotify or known.name else None,
                item.media_title,
                item.media_block,
            )
            done.add(uri)
            if uri not in others:
                report["copies_updated"].append(uri)


def _verify(
    db: DuckDBClient,
    document: dict,
    before: Library,
    live: dict[str, dict],
    expected: dict[str, dict],
    never: set[str],
    script_path: Path,
    report: dict,
) -> None:
    """Raise if the database is not what the approved changes lead to."""
    playlist_id = document["playlist_id"]
    after = _load_library(db.connection)
    removed = set(report["removed_deleted"])
    merged: dict[str, str] = {}
    problems: list[str] = []

    def kept(uri: str) -> str | None:
        """Return the song, or the copy it was merged into."""
        if uri in after.tracks:
            return uri
        stored, track = before.tracks.get(uri), live.get(uri, {})
        titles = [
            (expected.get(uri) or {}).get("title"),
            track.get("name"),
            stored.name if stored else None,
        ]
        artists = stored.artist_uris if stored else _artist_uris(track)
        for title in filter(None, titles):
            copies = [
                (other.year or 9999, other.id, other_uri)
                for other_uri, other in after.tracks.items()
                if other.name.strip().lower() == title.strip().lower()
                and other.artist_uris == artists
            ]
            if copies:
                merged[uri] = min(copies)[2]
                return merged[uri]
        return None

    skipped = {
        uri
        for uri, track in live.items()
        if document["kind"] == "normal"
        and uri not in before.tracks
        and uri not in after.tracks
        and _is_compilation_album(_album(track))
    }
    report["compilation_skipped"] = sorted(skipped)

    accepted = set(report["accepted"])
    for uri, values in expected.items():
        if uri in skipped:
            continue
        target = kept(uri)
        if target is None:
            problems.append(f"{uri} is missing")
        elif target == uri:
            song = after.tracks[uri]
            actual = {
                "year": song.year,
                "title": song.name,
                "media_title": song.media_title,
            }
            for key, value in values.items():
                if value is not None and actual[key] != value:
                    problems.append(f"{uri}: {key} is {actual[key]!r}, not {value!r}")
            if values.get("year") and song.status != "reviewed":
                problems.append(f"{uri}: status is {song.status!r}")
        elif uri in accepted:
            song = after.tracks[target]
            label = f"{uri} was merged into {target}, which has"
            if song.year != values["year"]:
                problems.append(f"{label} year {song.year}, not {values['year']}")
            title = values["title"]
            if title and song.name.strip().lower() != title.strip().lower():
                problems.append(f"{label} title {song.name!r}, not {title!r}")
            if song.status != "reviewed":
                problems.append(f"{label} status {song.status!r}")

    members = set()
    for uri in live:
        if uri in never or uri in skipped:
            continue
        target = kept(uri)
        if target is None:
            problems.append(f"{uri} is missing from the database")
        members.add(target)
    if after.playlists.get(playlist_id, set()) != members - {None}:
        difference = after.playlists.get(playlist_id, set()) ^ (members - {None})
        problems.append(f"playlist membership differs: {sorted(difference)}")

    scripted = set(read_script(script_path))
    for uri, song in before.tracks.items():
        if uri in live or uri in removed or uri in never:
            continue
        if kept(uri) is None:
            problems.append(f"{uri} ({song.name}) disappeared")
        elif uri in after.tracks and after.tracks[uri].values != song.values:
            if uri in scripted:
                report["changed_by_script"].append(uri)
            else:
                problems.append(f"{uri} ({song.name}) changed outside the playlist")
    for playlist, songs in before.playlists.items():
        if playlist == playlist_id:
            continue
        wanted = {kept(u) for u in songs if u not in removed | never} - {None}
        if after.playlists.get(playlist, set()) - never != wanted:
            problems.append(f"playlist {playlist} changed")

    apply_reported_songs(db, script_path)
    replayed = _load_library(db.connection)
    if replayed.playlists != after.playlists or {
        u: t.values for u, t in replayed.tracks.items()
    } != {u: t.values for u, t in after.tracks.items()}:
        problems.append("replaying the script again changes the database")

    report["merged"] = [
        f"{uri} into {target} ({after.tracks[target].year})"
        for uri, target in merged.items()
    ]
    if problems:
        raise UpdateError("Verification failed:\n  " + "\n  ".join(problems))


# ─── measure ────────────────────────────────────────────────────────────────


def measure(
    data_dir: Path,
    sp: spotipy.Spotify,
    mb: MusicBrainz,
    settings: Settings,
    count: int = 40,
    offset: int = 0,
    max_seconds: float = 60,
    out: Callable[[str], None] = print,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Compare the lookups with years corrected by hand; changes nothing.

    Args:
        data_dir: Folder with the database and script.
        sp: Spotify client.
        mb: MusicBrainz client.
        settings: Event playlist IDs.
        count: Number of songs to measure.
        offset: Songs to skip, to continue an earlier run.
        max_seconds: Time limit; partial results are reported.
        out: Where the lines go.
        clock: Replaced in tests.

    Returns:
        Totals, and ``next_offset`` to continue from.
    """
    _require_folder(data_dir)
    library = _read_library(data_dir)
    events = set().union(
        *(library.playlists.get(p, set()) for p in settings.event_playlist_ids)
    )
    corrected = {
        uri: song.year
        for uri, song in read_script(data_dir / SCRIPT_FILE).items()
        if song.action == "correct" and song.year and uri not in events
    }
    ordered = sorted(corrected, key=lambda u: hashlib.sha1(u.encode()).hexdigest())
    chosen = ordered[offset : offset + count]

    totals = dict.fromkeys(
        (
            "measured",
            "sure_right",
            "sure_wrong",
            "doubtful",
            "not_checked",
            "spotify_right",
        ),
        0,
    )
    wrong: list[str] = []
    mb.deadline = clock() + max_seconds
    unchecked = 0
    stop = ""
    for uri in chosen:
        if clock() >= mb.deadline:
            stop = "time limit reached"
            break
        track = sp.track(uri)
        title = clean_title(track.get("name", ""))
        try:
            lookup, _ = _lookup(mb, track, title)
        except TimeUp:
            stop = "time limit reached"
            break
        truth, spotify_year = corrected[uri], _spotify_year(track)
        if lookup["status"] == "not_checked":
            verdict = "not_checked"
        elif (year := _sure_year(lookup, spotify_year)) is None:
            verdict = "doubtful"
        else:
            verdict = "sure_right" if year == truth else "sure_wrong"
        line = (
            f"{title} — {', '.join(_artist_names(track))} ({uri}): yours {truth},"
            f" spotify {spotify_year}, isrc {lookup['isrc_year']},"
            f" search {lookup['search_year']} -> {verdict}"
        )
        out(line)
        totals["measured"] += 1
        totals[verdict] += 1
        totals["spotify_right"] += spotify_year == truth
        if verdict == "sure_wrong":
            wrong.append(line)
        unchecked = unchecked + 1 if verdict == "not_checked" else 0
        if unchecked >= MAX_UNCHECKED_IN_A_ROW:
            stop = "MusicBrainz is not answering"
            break

    next_offset = offset + totals["measured"]
    out(
        f"\nMeasured {totals['measured']} of {len(chosen)}"
        f" ({len(corrected)} corrected songs): sure & right {totals['sure_right']},"
        f" sure & wrong {totals['sure_wrong']}, doubtful {totals['doubtful']},"
        f" not checked {totals['not_checked']};"
        f" Spotify's year was right for {totals['spotify_right']}."
    )
    for line in wrong:
        out(f"Sure & wrong: {line}")
    if stop:
        out(f"PARTIAL ({stop}): continue with --offset {next_offset}")
    return {**totals, "next_offset": next_offset, "stopped": stop}
