"""CSV reader utilities for VinylVault."""

import csv
from pathlib import Path


def read_column(csv_path: Path, column: str) -> list[str]:
    """Read a single column from a CSV file, deduplicated and stripped.

    Args:
        csv_path: Path to the CSV file.
        column: Header name of the column to extract.

    Returns:
        Deduplicated list of non-empty values, preserving order.

    Raises:
        FileNotFoundError: If the CSV file does not exist.
        KeyError: If the CSV has no column with the given name.
    """
    if not csv_path.exists():
        raise FileNotFoundError(f"CSV not found: {csv_path}")
    seen: set[str] = set()
    values: list[str] = []
    with csv_path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            val = row[column].strip()
            if val and val not in seen:
                seen.add(val)
                values.append(val)
    return values


def read_playlist_ids(csv_path: Path) -> list[str]:
    """Read playlist IDs from the playlist_id column of a CSV file.

    Args:
        csv_path: Path to a CSV file with a `playlist_id` column.

    Returns:
        Deduplicated list of playlist IDs, preserving order.

    Raises:
        FileNotFoundError: If the CSV file does not exist.
        KeyError: If the CSV has no `playlist_id` column.
    """
    return read_column(csv_path, "playlist_id")


def append_playlist_id(csv_path: Path, playlist_id: str) -> bool:
    """Append a playlist ID to the CSV, creating the file and header if absent.

    Args:
        csv_path: Path to the CSV file (created if it does not exist).
        playlist_id: Bare Spotify playlist ID to append.

    Returns:
        True if the ID was appended, False if it was already present.
    """
    if csv_path.exists():
        if playlist_id in read_playlist_ids(csv_path):
            return False
    else:
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with csv_path.open("w", newline="", encoding="utf-8") as fh:
            csv.DictWriter(fh, fieldnames=["playlist_id"]).writeheader()
    # Ensure the file ends with a newline before appending so the new row
    # is not concatenated to the last existing row (hand-edited files often
    # lack a trailing newline).
    with csv_path.open("rb+") as fh:
        fh.seek(0, 2)
        if fh.tell() > 0:
            fh.seek(-1, 2)
            if fh.read(1) not in (b"\n", b"\r"):
                fh.write(b"\n")
    with csv_path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["playlist_id"])
        writer.writerow({"playlist_id": playlist_id})
    return True
