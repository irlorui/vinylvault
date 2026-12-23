"""DuckDB query functions for the analytics layer."""

import logging

from src.etl.db import DuckDBClient

logger = logging.getLogger(__name__)


def get_tracks(
    db: DuckDBClient,
    active_ids: set[str],
    playlist_id: str | None = None,
    genre: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[int, list[dict]]:
    """Return (total, items) for a filtered, paginated track listing."""
    try:
        joins, where, params = _build_query_parts(
            playlist_id, genre, year_from, year_to
        )

        count_sql = (
            f"SELECT COUNT(DISTINCT t.track_uri) FROM raw.tracks t{joins}{where}"
        )
        count_result = db.connection.execute(
            count_sql, params if params else None
        ).fetchone()
        total = int(count_result[0]) if count_result else 0

        sql = (
            f"SELECT t.track_uri AS track_id, t.name, t.release_year, t.album_name, "
            f"list(ar.name) FILTER (WHERE ar.name IS NOT NULL) AS artists "
            f"FROM raw.tracks t{joins} "
            f"LEFT JOIN raw.tracks_artists ta ON t.id = ta.track_id "
            f"LEFT JOIN raw.artists ar ON ta.artist_id = ar.id "
            f"{where} "
            f"GROUP BY t.track_uri, t.name, t.release_year, t.album_name "
            f"ORDER BY t.release_year NULLS LAST, t.name "
            f"LIMIT {int(limit)} OFFSET {int(offset)}"
        )
        rows = (
            db.connection.execute(sql, params if params else None)
            .fetchdf()
            .to_dict("records")
        )

        items = []
        for row in rows:
            artists_raw = row.get("artists")
            artists = list(artists_raw) if artists_raw is not None else []
            items.append(
                {
                    "track_id": row["track_id"],
                    "name": row["name"],
                    "artists": [{"name": n} for n in artists],
                    "album_name": row.get("album_name"),
                    "release_year": row.get("release_year"),
                    "is_active": row["track_id"] in active_ids,
                }
            )
        return total, items
    except Exception as e:
        logger.warning("get_tracks query failed: %s", e)
        return 0, []


def get_stats(
    db: DuckDBClient,
    playlist_uris: list[str] | None = None,
    genres: list[str] | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
) -> dict:
    """Return year distribution, genre distribution, totals, and playlist list."""
    try:
        # ── Build a shared CTE for filtered tracks ────────────────────────────
        cte_joins = ""
        cte_conds: list[str] = []
        cte_params: list = []

        if playlist_uris:
            ph = ", ".join("?" * len(playlist_uris))
            cte_joins += (
                " JOIN raw.playlist_tracks pt ON t.id = pt.track_id"
                " JOIN raw.playlists p ON pt.playlist_id = p.id"
            )
            cte_conds.append(f"p.playlist_uri IN ({ph})")
            cte_params.extend(playlist_uris)

        if genres:
            ph = ", ".join("?" * len(genres))
            cte_conds.append(
                f"(NOT EXISTS ("
                f"SELECT 1 FROM raw.tracks_artists ta0"
                f" JOIN raw.artists_genres ag0 ON ta0.artist_id = ag0.artist_id"
                f" WHERE ta0.track_id = t.id"
                f") OR EXISTS ("
                f"SELECT 1 FROM raw.tracks_artists ta_gf"
                f" JOIN raw.artists_genres ag_gf ON ta_gf.artist_id = ag_gf.artist_id"
                f" JOIN raw.genres g_gf ON ag_gf.genre_id = g_gf.id"
                f" WHERE ta_gf.track_id = t.id AND g_gf.name IN ({ph})"
                f"))"
            )
            cte_params.extend(genres)

        if year_from is not None:
            cte_conds.append("t.release_year >= ?")
            cte_params.append(year_from)

        if year_to is not None:
            cte_conds.append("t.release_year <= ?")
            cte_params.append(year_to)

        cte_where = f" WHERE {' AND '.join(cte_conds)}" if cte_conds else ""
        cte = (
            f"SELECT DISTINCT t.id, t.track_uri, t.release_year"
            f" FROM raw.tracks t{cte_joins}{cte_where}"
        )
        p = cte_params if cte_params else None

        # ── Year distribution ─────────────────────────────────────────────────
        year_rows = (
            db.connection.execute(
                f"WITH ft AS ({cte})"
                " SELECT release_year, COUNT(DISTINCT id) AS count"
                " FROM ft WHERE release_year IS NOT NULL"
                " GROUP BY release_year ORDER BY release_year",
                p,
            )
            .fetchdf()
            .to_dict("records")
        )

        # ── Genre distribution ────────────────────────────────────────────────
        genre_rows = (
            db.connection.execute(
                f"WITH ft AS ({cte})"
                " SELECT g.name, COUNT(DISTINCT ta.track_id) AS count"
                " FROM raw.genres g"
                " JOIN raw.artists_genres ag ON g.id = ag.genre_id"
                " JOIN raw.tracks_artists ta ON ag.artist_id = ta.artist_id"
                " JOIN ft ON ta.track_id = ft.id"
                " GROUP BY g.name ORDER BY count DESC LIMIT 50",
                p,
            )
            .fetchdf()
            .to_dict("records")
        )

        # ── Total tracks ──────────────────────────────────────────────────────
        total_result = db.connection.execute(
            f"WITH ft AS ({cte}) SELECT COUNT(DISTINCT track_uri) FROM ft", p
        ).fetchone()
        total = int(total_result[0]) if total_result else 0

        # ── Total artists for filtered tracks ─────────────────────────────────
        artists_result = db.connection.execute(
            f"WITH ft AS ({cte})"
            " SELECT COUNT(DISTINCT ta.artist_id)"
            " FROM raw.tracks_artists ta JOIN ft ON ta.track_id = ft.id",
            p,
        ).fetchone()
        total_artists = int(artists_result[0]) if artists_result else 0

        # ── Playlists (always unfiltered — catalogue count) ───────────────────
        try:
            playlist_rows = (
                db.connection.execute(
                    "SELECT playlist_uri AS playlist_id, name, etl_run_at"
                    " FROM raw.playlists ORDER BY etl_run_at DESC"
                )
                .fetchdf()
                .to_dict("records")
            )
        except Exception:
            playlist_rows = []

        return {
            "total_tracks": total,
            "total_artists": total_artists,
            "year_distribution": [
                {"year": int(r["release_year"]), "count": int(r["count"])}
                for r in year_rows
            ],
            "genre_distribution": [
                {"genre": r["name"], "count": int(r["count"])} for r in genre_rows
            ],
            "playlists": playlist_rows,
        }
    except Exception as e:
        logger.warning("get_stats query failed: %s", e)
        return {
            "total_tracks": 0,
            "total_artists": 0,
            "year_distribution": [],
            "genre_distribution": [],
            "playlists": [],
        }


def get_filtered_track_uris(
    db: DuckDBClient,
    playlist_uris: list[str] | None = None,
    genres: list[str] | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
) -> list[str]:
    """Return track_uris matching the given playlist/genre/year filter criteria."""
    try:
        cte_joins = ""
        cte_conds: list[str] = []
        cte_params: list = []

        if playlist_uris:
            ph = ", ".join("?" * len(playlist_uris))
            cte_joins += (
                " JOIN raw.playlist_tracks pt ON t.id = pt.track_id"
                " JOIN raw.playlists p ON pt.playlist_id = p.id"
            )
            cte_conds.append(f"p.playlist_uri IN ({ph})")
            cte_params.extend(playlist_uris)

        if genres:
            ph = ", ".join("?" * len(genres))
            cte_joins += (
                " JOIN raw.tracks_artists ta_gf ON t.id = ta_gf.track_id"
                " JOIN raw.artists_genres ag_gf ON ta_gf.artist_id = ag_gf.artist_id"
                " JOIN raw.genres g_gf ON ag_gf.genre_id = g_gf.id"
            )
            cte_conds.append(f"g_gf.name IN ({ph})")
            cte_params.extend(genres)

        if year_from is not None:
            cte_conds.append("t.release_year >= ?")
            cte_params.append(year_from)

        if year_to is not None:
            cte_conds.append("t.release_year <= ?")
            cte_params.append(year_to)

        cte_where = f" WHERE {' AND '.join(cte_conds)}" if cte_conds else ""
        sql = f"SELECT DISTINCT t.track_uri FROM raw.tracks t{cte_joins}{cte_where}"
        rows = db.connection.execute(sql, cte_params if cte_params else None).fetchdf()
        return rows["track_uri"].tolist() if not rows.empty else []
    except Exception as e:
        logger.warning("get_filtered_track_uris failed: %s", e)
        return []


def get_playlist_tracks_for_game(db: DuckDBClient, playlist_uri: str) -> list[dict]:
    """Fetch tracks for a playlist from DuckDB in the game's track dict format."""
    return (
        db.connection.execute(
            "SELECT t.track_uri AS track_id, t.name, t.release_year, t.album_name, "
            "list(a.name) FILTER (WHERE a.name IS NOT NULL) AS artists "
            "FROM raw.tracks t "
            "JOIN raw.playlist_tracks pt ON t.id = pt.track_id "
            "JOIN raw.playlists p ON pt.playlist_id = p.id "
            "LEFT JOIN raw.tracks_artists ta ON t.id = ta.track_id "
            "LEFT JOIN raw.artists a ON ta.artist_id = a.id "
            "WHERE p.playlist_uri = ? AND (t.status IS NULL OR t.status = 'reviewed') "
            "GROUP BY t.track_uri, t.name, t.release_year, t.album_name, pt.position "
            "ORDER BY pt.position",
            [playlist_uri],
        )
        .fetchdf()
        .to_dict("records")
    )


def get_db_playlists(db: DuckDBClient) -> list[dict]:
    """Return all playlists stored in DuckDB."""
    try:
        return (
            db.connection.execute(
                "SELECT playlist_uri AS playlist_id, name, etl_run_at"
                " FROM raw.playlists ORDER BY etl_run_at DESC"
            )
            .fetchdf()
            .to_dict("records")
        )
    except Exception as e:
        logger.warning("get_db_playlists failed: %s", e)
        return []


def delete_track(db: DuckDBClient, track_uri: str) -> bool:
    """Delete a track and its junction-table rows from DuckDB.

    Performs child-before-parent deletes: ``raw.tracks_artists`` →
    ``raw.playlist_tracks`` → ``raw.tracks``. DuckDB does not support
    ON DELETE CASCADE, so the cascade is handled manually here.

    Args:
        db: Active DuckDB client.
        track_uri: Spotify URI of the track (``track_uri`` in ``raw.tracks``).

    Returns:
        True if the track existed and was deleted; False if not found.
    """
    row = db.connection.execute(
        "SELECT id FROM raw.tracks WHERE track_uri = ?", [track_uri]
    ).fetchone()
    if row is None:
        return False
    track_id = row[0]
    db.connection.execute(
        "DELETE FROM raw.tracks_artists WHERE track_id = ?", [track_id]
    )
    db.connection.execute(
        "DELETE FROM raw.playlist_tracks WHERE track_id = ?", [track_id]
    )
    db.connection.execute("DELETE FROM raw.tracks WHERE id = ?", [track_id])
    return True


def delete_playlist(db: DuckDBClient, playlist_uri: str) -> bool:
    """Delete a playlist and its junction-table rows from DuckDB.

    Performs child-before-parent deletes: ``raw.playlist_tracks`` →
    ``raw.playlists``. Tracks and artists are intentionally preserved
    because they may belong to other playlists.

    Args:
        db: Active DuckDB client.
        playlist_uri: Spotify URI of the playlist (``playlist_uri`` in
            ``raw.playlists``).

    Returns:
        True if the playlist existed and was deleted; False if not found.
    """
    row = db.connection.execute(
        "SELECT id FROM raw.playlists WHERE playlist_uri = ?", [playlist_uri]
    ).fetchone()
    if row is None:
        return False
    playlist_id = row[0]
    db.connection.execute(
        "DELETE FROM raw.playlist_tracks WHERE playlist_id = ?", [playlist_id]
    )
    db.connection.execute("DELETE FROM raw.playlists WHERE id = ?", [playlist_id])
    return True


def mark_track_in_review(db: DuckDBClient, track_uri: str) -> bool:
    """Set status = 'in_review' on a track so it is excluded from future games.

    Args:
        db: Active DuckDB client.
        track_uri: Spotify URI of the track (``track_uri`` in ``raw.tracks``).

    Returns:
        True if the track existed and was updated; False if not found.
    """
    row = db.connection.execute(
        "SELECT id FROM raw.tracks WHERE track_uri = ?", [track_uri]
    ).fetchone()
    if row is None:
        return False
    db.connection.execute(
        "UPDATE raw.tracks SET status = 'in_review' WHERE track_uri = ?", [track_uri]
    )
    return True


# ─── Helpers ───────────────────────────────────────────────────────────────


def _playlist_joins(playlist_uri: str | None) -> str:
    """Return JOIN clauses to filter by playlist URI via integer PKs."""
    if playlist_uri:
        return (
            " JOIN raw.playlist_tracks pt ON t.id = pt.track_id"
            " JOIN raw.playlists p ON pt.playlist_id = p.id"
        )
    return ""


def _build_query_parts(
    playlist_uri: str | None,
    genre: str | None,
    year_from: int | None,
    year_to: int | None,
) -> tuple[str, str, list]:
    """Return (joins, where_clause, params_list) for a track query."""
    joins = _playlist_joins(playlist_uri)
    conditions = []
    params: list = []

    if playlist_uri:
        conditions.append("p.playlist_uri = ?")
        params.append(playlist_uri)
    if year_from is not None:
        conditions.append("t.release_year >= ?")
        params.append(year_from)
    if year_to is not None:
        conditions.append("t.release_year <= ?")
        params.append(year_to)
    if genre:
        joins += (
            " JOIN raw.tracks_artists ta_g ON t.id = ta_g.track_id"
            " JOIN raw.artists_genres ag_g ON ta_g.artist_id = ag_g.artist_id"
            " JOIN raw.genres g_f ON ag_g.genre_id = g_f.id"
        )
        conditions.append("g_f.name = ?")
        params.append(genre)

    where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
    return joins, where, params
