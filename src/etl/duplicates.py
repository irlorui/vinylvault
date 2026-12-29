"""Remove songs stored more than once under different Spotify track IDs.

``transform_tracks`` only merges duplicates fetched in the same run; this step
covers the ones already in the database or arriving in different runs.
"""

import logging
from contextlib import suppress

import duckdb

from src.etl.db import DuckDBClient

logger = logging.getLogger(__name__)

# Tracks without artists drop out through the inner join. The first row of each
# (title, artist set, event playlist) group is kept: earliest year, unknown
# years last, then lowest id. The parameter is the ordered list of event
# playlist URIs. event_tracks has one row per track, the position of the first
# listed playlist that contains it, so a track in two of them is not repeated.
# Normal tracks have a NULL position and form their own group.
_DUPLICATES_SQL = """
WITH event_playlists AS (
    SELECT unnest(uris) AS playlist_uri, generate_subscripts(uris, 1) AS position
    FROM (SELECT CAST(? AS VARCHAR[]) AS uris)
),
event_tracks AS (
    SELECT pt.track_id, min(e.position) AS event_position
    FROM event_playlists e
    JOIN raw.playlists p ON p.playlist_uri = e.playlist_uri
    JOIN raw.playlist_tracks pt ON pt.playlist_id = p.id
    GROUP BY pt.track_id
),
songs AS (
    SELECT t.id, t.track_uri, t.name, t.release_year,
           lower(trim(t.name)) AS title,
           list(ta.artist_id ORDER BY ta.artist_id) AS artist_ids,
           e.event_position
    FROM raw.tracks t
    JOIN raw.tracks_artists ta ON ta.track_id = t.id
    LEFT JOIN event_tracks e ON e.track_id = t.id
    WHERE t.status IS DISTINCT FROM 'in_review' AND trim(t.name) <> ''
    GROUP BY t.id, t.track_uri, t.name, t.release_year, e.event_position
),
ranked AS (
    SELECT id, track_uri, name, release_year,
           row_number() OVER song AS copy_number,
           first_value(id) OVER song AS kept_id,
           first_value(track_uri) OVER song AS kept_uri,
           first_value(release_year) OVER song AS kept_year
    FROM songs
    WINDOW song AS (
        PARTITION BY title, artist_ids, event_position
        ORDER BY release_year ASC NULLS LAST, id
    )
)
SELECT id, track_uri, name, release_year, kept_id, kept_uri, kept_year
FROM ranked
WHERE copy_number > 1
ORDER BY kept_id, copy_number
"""


def remove_duplicate_tracks(
    db: DuckDBClient, event_playlist_uris: list[str] | None = None
) -> int:
    """Delete duplicate songs, keeping the copy with the earliest release year.

    Songs are duplicates when their trimmed, lowercased titles match and they
    have exactly the same artists. Tracks in review are ignored. Playlist links
    of a removed copy are moved to the kept one. Everything happens in one
    transaction. Tracks of an event playlist are only grouped with tracks of
    the same one, because their years and reveal answers mean different things.
    A track in two event playlists belongs to the first one listed.

    Args:
        db: Active DuckDB client.
        event_playlist_uris: ``raw.playlists.playlist_uri`` of the event
            playlists, in order of precedence.

    Returns:
        Number of tracks removed.

    Raises:
        duckdb.Error: If any statement fails; nothing is removed in that case.
    """
    cursor = db.connection.cursor()
    try:
        cursor.execute("BEGIN TRANSACTION")
        try:
            duplicates = cursor.execute(
                _DUPLICATES_SQL, [event_playlist_uris or []]
            ).fetchall()
            for track_id, _, _, _, kept_id, _, _ in duplicates:
                _remove_track(cursor, track_id, kept_id)
            cursor.execute("COMMIT")
        except Exception:
            with suppress(duckdb.Error):
                cursor.execute("ROLLBACK")
            raise
    finally:
        cursor.close()

    for _, uri, name, year, _, kept_uri, kept_year in duplicates:
        logger.info(
            "Removed duplicate '%s': %s (%s), kept %s (%s)",
            name,
            uri,
            year,
            kept_uri,
            kept_year,
        )
    logger.info("Duplicate removal: removed %d track(s)", len(duplicates))
    return len(duplicates)


def _remove_track(
    cursor: duckdb.DuckDBPyConnection, track_id: int, kept_id: int
) -> None:
    """Move a track's playlist links to the kept track and delete it.

    ``delete_track`` from the analytics queries is not used because it runs on
    the shared connection, outside this cursor's transaction.
    """
    cursor.execute(
        "INSERT INTO raw.playlist_tracks (playlist_id, track_id, position)"
        " SELECT playlist_id, ?, position FROM raw.playlist_tracks"
        " WHERE track_id = ? AND playlist_id NOT IN"
        " (SELECT playlist_id FROM raw.playlist_tracks WHERE track_id = ?)",
        [kept_id, track_id, kept_id],
    )
    # Children first: DuckDB has no ON DELETE CASCADE.
    cursor.execute("DELETE FROM raw.tracks_artists WHERE track_id = ?", [track_id])
    cursor.execute("DELETE FROM raw.playlist_tracks WHERE track_id = ?", [track_id])
    cursor.execute("DELETE FROM raw.tracks WHERE id = ?", [track_id])
