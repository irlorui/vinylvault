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
# (title, artist set, soundtrack or not) group is kept: earliest year, unknown
# years last, then lowest id. The parameter is the soundtrack playlist URI; with
# NULL no track counts as soundtrack.
_DUPLICATES_SQL = """
WITH songs AS (
    SELECT t.id, t.track_uri, t.name, t.release_year,
           lower(trim(t.name)) AS title,
           list(ta.artist_id ORDER BY ta.artist_id) AS artist_ids,
           EXISTS (
               SELECT 1 FROM raw.playlist_tracks pt
               JOIN raw.playlists p ON p.id = pt.playlist_id
               WHERE pt.track_id = t.id AND p.playlist_uri = ?
           ) AS is_soundtrack
    FROM raw.tracks t
    JOIN raw.tracks_artists ta ON ta.track_id = t.id
    WHERE t.status IS DISTINCT FROM 'in_review' AND trim(t.name) <> ''
    GROUP BY t.id, t.track_uri, t.name, t.release_year
),
ranked AS (
    SELECT id, track_uri, name, release_year,
           row_number() OVER song AS copy_number,
           first_value(id) OVER song AS kept_id,
           first_value(track_uri) OVER song AS kept_uri,
           first_value(release_year) OVER song AS kept_year
    FROM songs
    WINDOW song AS (
        PARTITION BY title, artist_ids, is_soundtrack
        ORDER BY release_year ASC NULLS LAST, id
    )
)
SELECT id, track_uri, name, release_year, kept_id, kept_uri, kept_year
FROM ranked
WHERE copy_number > 1
ORDER BY kept_id, copy_number
"""


def remove_duplicate_tracks(
    db: DuckDBClient, soundtrack_playlist_uri: str | None = None
) -> int:
    """Delete duplicate songs, keeping the copy with the earliest release year.

    Songs are duplicates when their trimmed, lowercased titles match and they
    have exactly the same artists. Tracks in review are ignored. Playlist links
    of a removed copy are moved to the kept one. Everything happens in one
    transaction. A track in the soundtrack playlist is never grouped with one
    that is not, because their years mean different things.

    Args:
        db: Active DuckDB client.
        soundtrack_playlist_uri: ``raw.playlists.playlist_uri`` of the
            soundtrack playlist, if any.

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
                _DUPLICATES_SQL, [soundtrack_playlist_uri]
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
