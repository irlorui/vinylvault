"""Persist player song reports as a SQL script that the ETL replays.

The script keeps one entry per song: a ``-- song:`` comment line followed by the
statements for the latest action taken on that song.
"""

import logging
import os
import re
import tempfile
import threading
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import duckdb

from src.etl.db import DuckDBClient

logger = logging.getLogger(__name__)

ReportAction = Literal["correct", "delete", "review"]

_TRACK_ID_RE = re.compile(r"[A-Za-z0-9:]+")
_ENTRY_PREFIX = "-- song: "
_HEADER = (
    "-- VinylVault reported songs. Replayed by the ETL in a single transaction.\n"
    "-- One entry per song; reporting a song again replaces its entry.\n"
)

_ENTRY_RE = re.compile(r"-- song: (?P<uri>[A-Za-z0-9:]+) \| (?P<action>\w+) \|")
_YEAR_RE = re.compile(r"SET release_year = (\d+)")
# A one-line title or event answer correction, kept above the song entries.
_FIELD_RE = re.compile(
    r"(?i)^\s*UPDATE\s+raw\.tracks\s+SET\s+(?P<column>name|media_title)\s*=\s*"
    r"'(?P<value>(?:[^']|'')*)'\s+WHERE\s+track_uri\s*=\s*"
    r"'(?P<uri>[A-Za-z0-9:]+)'\s*;\s*$"
)
_DELETE_TRACKS_RE = re.compile(r"(?i)\s*DELETE\s+FROM\s+raw\.tracks\b")
_QUOTED_ID_RE = re.compile(r"'([A-Za-z0-9:]+)'")
_BLOCK_RE = re.compile(r"-- (names|titles|composers):")
_BLOCKS = {
    "names": "song titles",
    "titles": "film, series or game of soundtrack songs",
    "composers": "composers of classical pieces",
}

# Serialises script rewrites and replays across request and ETL threads.
_LOCK = threading.Lock()


def record_report(
    db: DuckDBClient,
    sql_path: Path,
    track_uri: str,
    action: ReportAction,
    year: int | None = None,
) -> bool:
    """Apply a player's report to the DB and record it in the SQL script.

    The DB change and the script rewrite succeed or fail together.

    Args:
        db: Active DuckDB client.
        sql_path: Script holding one entry per reported song.
        track_uri: Value of ``raw.tracks.track_uri``.
        action: What the player chose to do with the song.
        year: Corrected release year, required when ``action`` is ``correct``.

    Returns:
        True if the report was applied; False if the track does not exist.

    Raises:
        ValueError: If the action is unknown, ``correct`` has no integer year,
            or the stored track ID is not safe to write into SQL.
    """
    if action not in ("correct", "delete", "review"):
        raise ValueError(f"Unknown report action: {action!r}")
    if action == "correct" and type(year) is not int:
        raise ValueError("An integer year is required to correct a song")

    with _LOCK:
        cursor = db.connection.cursor()
        try:
            cursor.execute("BEGIN TRANSACTION")
            try:
                entry = _build_entry(cursor, track_uri, action, year)
                if entry is None:
                    cursor.execute("ROLLBACK")
                    return False
                header_line, statements = entry
                for statement in statements:
                    cursor.execute(statement)

                previous = sql_path.read_bytes() if sql_path.exists() else None
                script = _HEADER if previous is None else previous.decode("utf-8")
                new_entry = "\n".join([header_line, *statements]) + "\n"
                _write_atomically(
                    sql_path,
                    _upsert_entry(script, track_uri, new_entry).encode("utf-8"),
                )
                try:
                    cursor.execute("COMMIT")
                except Exception:
                    _restore(sql_path, previous)
                    raise
            except Exception:
                # A failed COMMIT may already have closed the transaction.
                with suppress(duckdb.Error):
                    cursor.execute("ROLLBACK")
                raise
        finally:
            cursor.close()

    logger.info("Recorded '%s' report for track %s", action, track_uri)
    return True


@dataclass
class Correction:
    """Values to keep for one song; a None field is left as it is."""

    track_uri: str
    label: str
    year: int | None = None
    name: str | None = None
    media_title: str | None = None
    media_block: Literal["titles", "composers"] = "titles"


@dataclass
class ScriptSong:
    """What the script says about one song."""

    action: str | None = None
    year: int | None = None
    name: str | None = None
    media_title: str | None = None


def read_script(sql_path: Path) -> dict[str, ScriptSong]:
    """Return the script's action, year, title and answer for each song in it.

    A song named in any ``DELETE FROM raw.tracks`` statement, also a
    hand-written one without an entry, has the action ``delete``.

    Raises:
        duckdb.Error: If the script cannot be parsed.
    """
    songs: dict[str, ScriptSong] = {}
    if not sql_path.exists():
        return songs
    current: ScriptSong | None = None
    text = sql_path.read_text("utf-8")
    for line in text.splitlines():
        if header := _ENTRY_RE.match(line):
            current = songs.setdefault(header["uri"], ScriptSong())
            current.action = header["action"]
        elif field := _FIELD_RE.match(line):
            song = songs.setdefault(field["uri"], ScriptSong())
            setattr(song, field["column"].lower(), field["value"].replace("''", "'"))
        elif current and current.action == "correct":
            if year := _YEAR_RE.search(line):
                current.year = int(year[1])
    for uri in _deleted_ids(text):
        song = songs.setdefault(uri, ScriptSong())
        song.action, song.year = "delete", None
    return songs


def _deleted_ids(script: str) -> set[str]:
    """Return the track IDs named by statements that delete from raw.tracks."""
    deleted: set[str] = set()
    for statement in duckdb.extract_statements(script):
        query = re.sub(r"--[^\n]*", "", statement.query)
        if _DELETE_TRACKS_RE.match(query):
            deleted.update(_QUOTED_ID_RE.findall(query))
    return deleted


def one_line(value: str) -> str:
    """Return a value as it is stored by the script: without line breaks."""
    return " ".join(value.splitlines()).strip()


def record_corrections(sql_path: Path, corrections: list[Correction]) -> bool:
    """Write many corrections into the script in one atomic rewrite.

    Only the script is edited; the ETL replay applies it to the database.
    Years become song entries. Titles and event answers become one-line
    statements above the first entry, where later game reports leave them.

    Args:
        sql_path: Script holding one entry per reported song.
        corrections: Values to record.

    Returns:
        True if the script changed; unchanged values leave it byte for byte.

    Raises:
        ValueError: If a track ID is unsafe, a year is not an integer, or a
            song has a ``delete`` entry. Nothing is written in that case.
    """
    for item in corrections:
        if not _TRACK_ID_RE.fullmatch(item.track_uri):
            raise ValueError(f"Unsafe track ID: {item.track_uri!r}")
        if item.year is not None and type(item.year) is not int:
            raise ValueError(f"The year of {item.track_uri} is not an integer")

    with _LOCK:
        previous = sql_path.read_bytes() if sql_path.exists() else None
        script = _HEADER if previous is None else previous.decode("utf-8")
        known = read_script(sql_path)
        deleted = [
            item.track_uri
            for item in corrections
            if known.get(item.track_uri, ScriptSong()).action == "delete"
        ]
        if deleted:
            raise ValueError(f"Songs with a delete entry: {', '.join(deleted)}")

        updated = script
        date = datetime.now(timezone.utc).date().isoformat()
        for item in corrections:
            uri = item.track_uri
            if item.name is not None:
                updated = _upsert_field(updated, uri, "name", item.name, "names")
            if item.media_title is not None:
                updated = _upsert_field(
                    updated, uri, "media_title", item.media_title, item.media_block
                )
            if item.year is None:
                continue
            entry = known.get(uri, ScriptSong())
            if entry.action == "correct" and entry.year == item.year:
                continue
            header = (
                f"{_ENTRY_PREFIX}{uri} | correct | {date} | "
                f"{' '.join(item.label.split())}"
            )
            statement = (
                f"UPDATE raw.tracks SET release_year = {item.year:d}, "
                f"status = 'reviewed' WHERE track_uri = '{uri}';"
            )
            updated = _upsert_entry(updated, uri, f"{header}\n{statement}\n")

        if updated == script:
            return False
        _write_atomically(sql_path, updated.encode("utf-8"))
    logger.info("Recorded %d correction(s) in %s", len(corrections), sql_path)
    return True


def _upsert_field(script: str, uri: str, column: str, value: str, block: str) -> str:
    """Return the script with the one-line statement for a column set to value."""
    value = one_line(value)
    quoted = value.replace("'", "''")
    statement = (
        f"UPDATE raw.tracks SET {column} = '{quoted}' WHERE track_uri = '{uri}';"
    )

    lines = script.splitlines(keepends=True)
    entries = [i for i, line in enumerate(lines) if line.startswith(_ENTRY_PREFIX)]
    first_entry = entries[0] if entries else len(lines)
    matches = [
        i
        for i, line in enumerate(lines)
        if (m := _FIELD_RE.match(line.rstrip("\r\n")))
        and m["uri"] == uri
        and m["column"].lower() == column
    ]
    above = [i for i in matches if i < first_entry]
    for i in above:
        if _FIELD_RE.match(lines[i].rstrip("\r\n"))["value"] != quoted:
            lines[i] = statement + "\n"
    # A statement among the song entries could be lost to a later report.
    for i in reversed(matches):
        if i >= first_entry:
            del lines[i]
    if above:
        return "".join(lines)

    start = next(
        (
            i
            for i in range(first_entry)
            if (m := _BLOCK_RE.match(lines[i])) and m[1] == block
        ),
        None,
    )
    if start is None:
        head = "".join(lines[:first_entry]).rstrip("\r\n")
        head = f"{head}\n\n" if head else ""
        new_block = (
            f"-- {block}: {_BLOCKS[block]}. "
            f"Keep this block above the song entries.\n{statement}\n"
        )
        tail = "".join(lines[first_entry:])
        return head + new_block + (f"\n{tail}" if tail else "")

    end = start + 1
    while end < first_entry and not _BLOCK_RE.match(lines[end]):
        end += 1
    statements = [
        i
        for i in range(start + 1, end)
        if not lines[i].startswith("--") and lines[i].rstrip().endswith(";")
    ]
    if statements:
        position = statements[-1] + 1
    else:
        position = start + 1
        while position < end and lines[position].startswith("--"):
            position += 1
    if not lines[position - 1].endswith("\n"):
        lines[position - 1] += "\n"
    lines.insert(position, statement + "\n")
    return "".join(lines)


def apply_reported_songs(db: DuckDBClient, sql_path: Path) -> None:
    """Run every statement of the reported-songs script in one transaction.

    A missing script, or one without statements, is skipped.

    Args:
        db: Active DuckDB client.
        sql_path: Script written by ``record_report``.

    Raises:
        ValueError: If the script contains its own transaction statements.
        duckdb.Error: If any statement fails; nothing is applied in that case.
    """
    with _LOCK:
        if not sql_path.exists():
            logger.debug("No reported songs script at %s, skipping", sql_path)
            return

        cursor = db.connection.cursor()
        try:
            statements = cursor.extract_statements(sql_path.read_text("utf-8"))
            if not statements:
                return
            # A COMMIT inside the script would break the all-or-nothing guarantee.
            if any(s.type == duckdb.StatementType.TRANSACTION for s in statements):
                raise ValueError(
                    f"{sql_path} must not contain BEGIN, COMMIT or ROLLBACK"
                )

            cursor.execute("BEGIN TRANSACTION")
            try:
                for statement in statements:
                    cursor.execute(statement)
                cursor.execute("COMMIT")
            except Exception:
                with suppress(duckdb.Error):
                    cursor.execute("ROLLBACK")
                raise
        finally:
            cursor.close()

    logger.info("Applied %d statement(s) from %s", len(statements), sql_path)


def _build_entry(
    cursor: duckdb.DuckDBPyConnection,
    track_uri: str,
    action: ReportAction,
    year: int | None,
) -> tuple[str, list[str]] | None:
    """Return the comment line and statements for a report, or None if unknown.

    Only the validated track ID and the integer year are interpolated into SQL.
    """
    row = cursor.execute(
        "SELECT id, name FROM raw.tracks WHERE track_uri = ?", [track_uri]
    ).fetchone()
    if row is None:
        return None
    if not _TRACK_ID_RE.fullmatch(track_uri):
        raise ValueError(f"Unsafe track ID: {track_uri!r}")
    track_id, title = row

    artists = cursor.execute(
        "SELECT a.name FROM raw.tracks_artists ta"
        " JOIN raw.artists a ON a.id = ta.artist_id"
        " WHERE ta.track_id = ? ORDER BY a.id",
        [track_id],
    ).fetchall()
    label = f"{title or ''} — {', '.join(name for (name,) in artists if name)}"
    # A line break here would turn the rest of the comment into executable SQL.
    label = " ".join(label.split())
    date = datetime.now(timezone.utc).date().isoformat()
    header_line = f"{_ENTRY_PREFIX}{track_uri} | {action} | {date} | {label}"

    where = f"WHERE track_uri = '{track_uri}'"
    if action == "correct":
        statements = [
            f"UPDATE raw.tracks SET release_year = {year:d}, status = 'reviewed' "
            f"{where};"
        ]
    elif action == "review":
        statements = [f"UPDATE raw.tracks SET status = 'in_review' {where};"]
    else:
        # Children first: DuckDB has no ON DELETE CASCADE.
        child_where = f"WHERE track_id IN (SELECT id FROM raw.tracks {where})"
        statements = [
            f"DELETE FROM raw.tracks_artists {child_where};",
            f"DELETE FROM raw.playlist_tracks {child_where};",
            f"DELETE FROM raw.tracks {where};",
        ]
    return header_line, statements


def _upsert_entry(script: str, track_uri: str, entry: str) -> str:
    """Return the script with the song's entry replaced, or appended if new.

    An entry is its comment line and the statements right after it that select
    this track by ``track_uri = '...'``, so other entries and hand-written
    statements, also bulk ones listing the track, are left untouched.
    """
    lines = script.splitlines(keepends=True)
    marker = f"{_ENTRY_PREFIX}{track_uri} |"
    own = re.compile(rf"track_uri\s*=\s*'{re.escape(track_uri)}'")

    kept: list[str] = []
    replaced = False
    i = 0
    while i < len(lines):
        if not lines[i].startswith(marker):
            kept.append(lines[i])
            i += 1
            continue

        end = i + 1
        while end < len(lines) and lines[end].strip():
            stop = end
            while ";" not in lines[stop] and stop + 1 < len(lines):
                if lines[stop + 1].startswith(_ENTRY_PREFIX):
                    break
                stop += 1
            statement = "".join(lines[end : stop + 1])
            if lines[end].startswith("--") or not own.search(statement):
                break
            end = stop + 1
        if not replaced:
            kept.append(entry)
            replaced = True
        i = end

    if replaced:
        return "".join(kept)
    if script and not script.endswith("\n"):
        script += "\n"
    return f"{script}\n{entry}"


def _write_atomically(path: Path, content: bytes) -> None:
    """Write content to a temporary file and move it over ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as tmp:
            tmp.write(content)
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def _restore(path: Path, previous: bytes | None) -> None:
    """Put the script back as it was before a failed commit."""
    if previous is None:
        path.unlink(missing_ok=True)
    else:
        _write_atomically(path, previous)
