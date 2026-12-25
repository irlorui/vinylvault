"""Bulk-delete tracks directly from DuckDB (no server required).

Usage:
    uv run python scripts/delete_songs.py data/songs_to_delete.csv
    uv run python scripts/delete_songs.py data/songs_to_delete.csv \
        --db data/exe/vinylvault.duckdb

The CSV must have a `track_uri` column (e.g. spotify:track:4iV5W9uYEdYUVa79Axb7Rh).
The server must NOT be running — DuckDB allows only one writer at a time.
"""

import argparse
import csv
from pathlib import Path

import duckdb


def delete_track(con: duckdb.DuckDBPyConnection, track_uri: str) -> bool:
    """Delete a track and its junction rows from DuckDB. Returns True if found."""
    row = con.execute(
        "SELECT id FROM raw.tracks WHERE track_uri = ?", [track_uri]
    ).fetchone()
    if row is None:
        return False
    track_id = row[0]
    con.execute("DELETE FROM raw.tracks_artists WHERE track_id = ?", [track_id])
    con.execute("DELETE FROM raw.playlist_tracks WHERE track_id = ?", [track_id])
    con.execute("DELETE FROM raw.tracks WHERE id = ?", [track_id])
    return True


def delete_songs(csv_path: Path, db_path: Path) -> None:
    """Read track URIs from csv_path and delete each directly from DuckDB."""
    if not csv_path.exists():
        raise FileNotFoundError(f"CSV not found: {csv_path}")
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path}")

    with csv_path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if "track_uri" not in (reader.fieldnames or []):
            raise KeyError("CSV must have a 'track_uri' column")
        uris = [row["track_uri"].strip() for row in reader if row["track_uri"].strip()]

    print(f"Processing {len(uris)} URIs from {csv_path}...\n")

    deleted = 0
    not_found = 0

    con = duckdb.connect(str(db_path))
    try:
        for uri in uris:
            found = delete_track(con, uri)
            if found:
                deleted += 1
                print(f"  DELETED   {uri}")
            else:
                not_found += 1
                print(f"  NOT FOUND {uri}")
    finally:
        con.close()

    print(f"\n{'─' * 50}")
    print(f"Total processed : {len(uris)}")
    print(f"Deleted         : {deleted}")
    print(f"Not found       : {not_found}")


def main() -> None:
    """Entry point."""
    parser = argparse.ArgumentParser(
        description="Bulk-delete songs directly from VinylVault DuckDB."
    )
    parser.add_argument("csv", type=Path, help="CSV file with a track_uri column")
    parser.add_argument(
        "--db",
        type=Path,
        default=Path("data/exe/vinylvault.duckdb"),
        help="Path to vinylvault.duckdb (default: data/exe/vinylvault.duckdb)",
    )
    args = parser.parse_args()
    delete_songs(args.csv, args.db)


if __name__ == "__main__":
    main()
