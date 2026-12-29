"""Pure transformation functions: Spotify dicts → DB row dicts and back."""

import re
from datetime import datetime, timezone

import pandas as pd

# Matches album names that are clearly compilations or recopilatory releases.
# Intentionally conservative: excludes "edition", "remaster", "deluxe", etc.
# which can be primary releases.
_COMPILATION_PATTERN = re.compile(
    r"(?i)\b(great(est)?|hits|best[\s\-]of|lo mejor|[éèe]xitos|"
    r"collection|essential)\b"
    r"|\d{4}\s*[-–—]\s*\d{4}",  # year-range spans like "1982–1994"
)


def _is_compilation_album(album_name: str) -> bool:
    """Return True if album_name looks like a compilation or recopilatory."""
    return bool(_COMPILATION_PATTERN.search(album_name))


_YEAR = r"(?:19|20)\d\d"
# One release label: it says which pressing or edit this is, not which song.
_LABEL = (
    r"(?:(?:digital(?:ly)?\s+)?(?:versi[oó]n\s+)?"
    r"(?:re-?master(?:ed|izad[oa]|izaci[oó]n)?)(?:\s+(?:version|versi[oó]n))?"
    r"|radio\s+(?:edit|version|mix)|single\s+version|album\s+version"
    r"|(?:mono|stereo)(?:\s*/\s*(?:mono|stereo))?(?:\s+version)?)"
)
_DATED_LABEL = rf"(?:{_YEAR}\s+)?{_LABEL}(?:\s+{_YEAR})?"
_RELEASE_LABELS_RE = re.compile(
    rf"(?i){_DATED_LABEL}(?:(?:\s*[/,;+&|–—-]\s*|\s+){_DATED_LABEL})*"
)
_SUFFIX_RES = (
    re.compile(r"^(?P<title>.*\S)\s*[\(\[](?P<label>[^()\[\]]*)[\)\]]\s*$"),
    re.compile(r"^(?P<title>.*\S)\s+[-–—]\s+(?P<label>.+)$"),
)


def clean_title(name: str) -> str:
    """Remove trailing release labels such as "- 2011 Remaster" or "(Mono)".

    Anything that names a different recording (live, remix, featured artists,
    subtitles) is kept, and the result is never empty.
    """
    title = name.strip()
    while True:
        for pattern in _SUFFIX_RES:
            match = pattern.match(title)
            if match and _RELEASE_LABELS_RE.fullmatch(match["label"].strip()):
                title = match["title"]
                break
        else:
            return title or name


def _largest_image_url(images: list[dict] | None) -> str | None:
    """Return the URL of the widest album image, or None if there is none."""
    if not images:
        return None
    return max(images, key=lambda image: image.get("width") or 0).get("url")


def transform_tracks(
    raw_tracks: list[dict], event_playlist_by_track: dict[str, str] | None = None
) -> list[dict]:
    """Convert raw Spotify track dicts to DB row dicts for raw.tracks.

    Skips tracks from compilation/recopilatory albums to avoid incorrect year
    assignments (compilations report the compilation's year, not the original).
    Deduplicates by track_id and by (name, artist_ids), keeping the earliest
    release year when the same song appears under multiple track IDs.

    Tracks in ``event_playlist_by_track`` (track id to event playlist URI) skip
    the compilation filter (their years are corrected by hand) and are only
    merged with tracks of the same event playlist.
    """
    event_playlists = event_playlist_by_track or {}
    seen_uri: set[str] = set()
    seen_song: dict[tuple, int] = {}  # (name_lower, frozenset_artist_ids) → rows index
    rows: list[dict] = []
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    for track in raw_tracks:
        track_id = track.get("id")
        if not track_id or track_id in seen_uri:
            continue
        seen_uri.add(track_id)

        album = track.get("album") or {}
        album_name = album.get("name", "")
        event_playlist = event_playlists.get(track_id)  # None for normal tracks
        if event_playlist is None and _is_compilation_album(album_name):
            continue

        release_year = _parse_year(album.get("release_date", ""))
        artist_ids = frozenset(a.get("id", "") for a in (track.get("artists") or []))
        song_key = (track.get("name", "").lower(), artist_ids, event_playlist)

        row = {
            "track_uri": track_id,
            "name": track.get("name", ""),
            "release_year": release_year,
            "album_name": album_name,
            "album_id": album.get("id", ""),
            "album_image_url": _largest_image_url(album.get("images")),
            "inserted_at": now,
            "updated_at": now,
        }

        if song_key in seen_song:
            existing_idx = seen_song[song_key]
            existing_year = rows[existing_idx]["release_year"]
            if release_year and (not existing_year or release_year < existing_year):
                rows[existing_idx] = row
        else:
            seen_song[song_key] = len(rows)
            rows.append(row)

    return rows


def db_row_to_game_track(row: dict) -> dict:
    """Convert a raw.tracks row (with joined artists list) to game track format.

    The game expects: {id, name, artists: [{name}],
    album: {release_date, name, image_url}, media_title}.
    The `artists` field may be a Python list (from DuckDB list() aggregate)
    or a JSON string from older callers.
    """
    import json

    artists_raw = row.get("artists")
    if artists_raw is None:
        artists_data = []
    elif isinstance(artists_raw, str):
        try:
            artists_data = json.loads(artists_raw)
        except (json.JSONDecodeError, TypeError):
            artists_data = []
    else:
        artists_data = list(artists_raw)

    release_year = row.get("release_year")
    return {
        "id": row.get("track_id") or row.get("track_uri", ""),
        "name": row["name"],
        "artists": [
            {"name": a if isinstance(a, str) else a.get("name", "")}
            for a in artists_data
        ],
        "album": {
            "release_date": f"{release_year}-01-01" if release_year else "",
            "name": row.get("album_name", ""),
            "image_url": _none_if_missing(row.get("album_image_url")),
        },
        "media_title": _none_if_missing(row.get("media_title")),
    }


def _none_if_missing(value: str | None) -> str | None:
    """Turn the NaN that pandas uses for SQL NULL into None."""
    return None if pd.isna(value) else value


def _parse_year(release_date: str) -> int | None:
    """Extract the 4-digit year from a Spotify release_date string."""
    try:
        return int(str(release_date)[:4])
    except (ValueError, TypeError):
        return None
