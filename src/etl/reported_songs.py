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

    An existing entry runs from its comment line to the last statement naming the
    track, so other entries and unrelated hand-written lines are left untouched.
    """
    lines = script.splitlines(keepends=True)
    marker = f"{_ENTRY_PREFIX}{track_uri} |"
    quoted = f"'{track_uri}'"

    kept: list[str] = []
    replaced = False
    i = 0
    while i < len(lines):
        if not lines[i].startswith(marker):
            kept.append(lines[i])
            i += 1
            continue

        end = i + 1
        j = i + 1
        while j < len(lines) and not lines[j].startswith(_ENTRY_PREFIX):
            if quoted in lines[j]:
                # Include the rest of a statement that was split over lines.
                while ";" not in lines[j] and j + 1 < len(lines):
                    if lines[j + 1].startswith(_ENTRY_PREFIX):
                        break
                    j += 1
                end = j + 1
            j += 1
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
