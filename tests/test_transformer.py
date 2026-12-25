"""Unit tests for etl/transformer.py pure transformation functions."""

from src.etl.transformer import (
    _is_compilation_album,
    _parse_year,
    db_row_to_game_track,
    transform_tracks,
)

# ─── _parse_year ─────────────────────────────────────────────────────────────


def test_parse_year_full_date():
    assert _parse_year("1975-10-31") == 1975


def test_parse_year_year_only():
    assert _parse_year("1990") == 1990


def test_parse_year_year_month():
    assert _parse_year("2001-06") == 2001


def test_parse_year_empty_string():
    assert _parse_year("") is None


def test_parse_year_none():
    assert _parse_year(None) is None  # type: ignore[arg-type]


def test_parse_year_non_numeric():
    assert _parse_year("unknown") is None


def test_parse_year_partial_numeric():
    assert _parse_year("19xx") is None


def test_parse_year_integer_input():
    # Spotify sometimes returns integers; _parse_year must tolerate them.
    assert _parse_year(1984) == 1984  # type: ignore[arg-type]


# ─── transform_tracks ────────────────────────────────────────────────────────


def _make_spotify_track(
    track_id: str = "t1",
    name: str = "Bohemian Rhapsody",
    release_date: str = "1975-10-31",
    album_name: str = "A Night at the Opera",
    album_id: str = "album1",
) -> dict:
    """Return a minimal Spotify track dict matching the raw API shape."""
    return {
        "id": track_id,
        "name": name,
        "album": {
            "release_date": release_date,
            "name": album_name,
            "id": album_id,
        },
    }


def test_transform_tracks_basic_fields():
    rows = transform_tracks([_make_spotify_track()])
    assert len(rows) == 1
    row = rows[0]
    assert row["track_uri"] == "t1"
    assert row["name"] == "Bohemian Rhapsody"
    assert row["release_year"] == 1975
    assert row["album_name"] == "A Night at the Opera"
    assert row["album_id"] == "album1"


def test_transform_tracks_timestamps_present():
    rows = transform_tracks([_make_spotify_track()])
    row = rows[0]
    assert "inserted_at" in row
    assert "updated_at" in row
    assert row["inserted_at"] == row["updated_at"]


def test_transform_tracks_deduplicates_by_id():
    track = _make_spotify_track("dup1")
    rows = transform_tracks([track, track])
    assert len(rows) == 1


def test_transform_tracks_deduplicates_different_objects_same_id():
    t1 = _make_spotify_track("same_id", name="Original")
    t2 = _make_spotify_track("same_id", name="Duplicate")
    rows = transform_tracks([t1, t2])
    assert len(rows) == 1
    assert rows[0]["name"] == "Original"


def test_transform_tracks_skips_missing_id():
    no_id = {
        "id": None,
        "name": "No ID",
        "album": {"release_date": "2000", "name": "X", "id": "aid"},
    }
    rows = transform_tracks([no_id])
    assert rows == []


def test_transform_tracks_skips_track_without_id_key():
    rows = transform_tracks([{"name": "No ID key", "album": {}}])
    assert rows == []


def test_transform_tracks_empty_input():
    assert transform_tracks([]) == []


def test_transform_tracks_multiple_tracks():
    tracks = [
        _make_spotify_track("t1", "Song A", "1975"),
        _make_spotify_track("t2", "Song B", "1991"),
    ]
    rows = transform_tracks(tracks)
    assert len(rows) == 2
    uris = {r["track_uri"] for r in rows}
    assert uris == {"t1", "t2"}


def test_transform_tracks_missing_album_fields_default_empty():
    track = {"id": "t1", "name": "Sparse", "album": {}}
    rows = transform_tracks([track])
    assert len(rows) == 1
    assert rows[0]["album_name"] == ""
    assert rows[0]["album_id"] == ""
    assert rows[0]["release_year"] is None


def test_transform_tracks_no_album_key():
    """A track with no 'album' key at all must not crash."""
    track = {"id": "t1", "name": "No Album"}
    rows = transform_tracks([track])
    assert len(rows) == 1
    assert rows[0]["release_year"] is None


def test_transform_tracks_preserves_name_default_empty():
    track = {"id": "t1", "album": {"release_date": "2000", "name": "A", "id": "aid"}}
    rows = transform_tracks([track])
    assert rows[0]["name"] == ""


# ─── _is_compilation_album ───────────────────────────────────────────────────


def test_is_compilation_album_greatest_hits():
    assert _is_compilation_album("Greatest Hits")


def test_is_compilation_album_hits():
    assert _is_compilation_album("Hits Collection")


def test_is_compilation_album_best_of():
    assert _is_compilation_album("Best of The Beatles")


def test_is_compilation_album_lo_mejor():
    assert _is_compilation_album("Lo Mejor de Shakira")


def test_is_compilation_album_exitos():
    assert _is_compilation_album("Éxitos")
    assert _is_compilation_album("Exitos")


def test_is_compilation_album_collection():
    assert _is_compilation_album("The Singles Collection")


def test_is_compilation_album_essential():
    assert _is_compilation_album("The Essential Michael Jackson")


def test_is_compilation_album_year_range():
    assert _is_compilation_album("Ballads & Blues 1982-1994")
    assert _is_compilation_album("Golden Years 1960–1975")


def test_is_compilation_album_original_not_matched():
    assert not _is_compilation_album("A Night at the Opera")
    assert not _is_compilation_album("Abbey Road")
    assert not _is_compilation_album("Thriller")
    assert not _is_compilation_album(
        "Fearless (Platinum Edition)"
    )  # excluded by design  # noqa: E501
    assert not _is_compilation_album("Deluxe Edition")  # excluded by design


# ─── transform_tracks – compilation filtering ─────────────────────────────────


def _make_spotify_track_with_artists(
    track_id: str,
    name: str,
    release_date: str,
    album_name: str,
    artist_ids: list[str] | None = None,
) -> dict:
    """Return a Spotify track dict including the artists field."""
    return {
        "id": track_id,
        "name": name,
        "artists": [{"id": aid, "name": f"Artist-{aid}"} for aid in (artist_ids or [])],
        "album": {"release_date": release_date, "name": album_name, "id": "album1"},
    }


def test_transform_tracks_skips_compilation_album():
    track = _make_spotify_track("c1", album_name="Greatest Hits")
    assert transform_tracks([track]) == []


def test_transform_tracks_skips_exitos_album():
    track = _make_spotify_track("c2", album_name="Éxitos")
    assert transform_tracks([track]) == []


def test_transform_tracks_keeps_non_compilation():
    track = _make_spotify_track("t1", album_name="A Night at the Opera")
    rows = transform_tracks([track])
    assert len(rows) == 1


def test_transform_tracks_mixed_keeps_only_original():
    """Original + compilation version of same track — only original kept."""
    original = _make_spotify_track("t1", album_name="A Night at the Opera")
    comp = _make_spotify_track("t2", album_name="Greatest Hits")
    rows = transform_tracks([original, comp])
    assert len(rows) == 1
    assert rows[0]["track_uri"] == "t1"


def test_transform_tracks_cross_dedup_keeps_earliest_year():
    """Same song + artist on two non-compilation albums → keep earlier year."""
    t_early = _make_spotify_track_with_artists(
        "t_early", "My Song", "1975-01-01", "Original Album", ["a1"]
    )
    t_late = _make_spotify_track_with_artists(
        "t_late", "My Song", "2005-01-01", "Reissue Album", ["a1"]
    )
    rows = transform_tracks([t_late, t_early])  # late first to test ordering
    assert len(rows) == 1
    assert rows[0]["release_year"] == 1975
    assert rows[0]["track_uri"] == "t_early"


def test_transform_tracks_cross_dedup_different_artists_not_deduped():
    """Same song title but different artists → both kept."""
    t1 = _make_spotify_track_with_artists("t1", "My Song", "1975", "Album A", ["a1"])
    t2 = _make_spotify_track_with_artists("t2", "My Song", "1990", "Album B", ["a2"])
    rows = transform_tracks([t1, t2])
    assert len(rows) == 2


# ─── db_row_to_game_track ─────────────────────────────────────────────────────


_MISSING = object()  # sentinel — distinguishes "not passed" from explicit None


def _make_db_row(
    track_id: str = "t1",
    name: str = "Bohemian Rhapsody",
    release_year: int | None = 1975,
    album_name: str = "A Night at the Opera",
    artists: object = _MISSING,
) -> dict:
    """Return a minimal DB row as produced by get_playlist_tracks_for_game."""
    return {
        "track_id": track_id,
        "name": name,
        "release_year": release_year,
        "album_name": album_name,
        "artists": ["Queen"] if artists is _MISSING else artists,
    }


def test_db_row_to_game_track_basic():
    result = db_row_to_game_track(_make_db_row())
    assert result["id"] == "t1"
    assert result["name"] == "Bohemian Rhapsody"
    assert result["artists"] == [{"name": "Queen"}]
    assert result["album"]["release_date"] == "1975-01-01"
    assert result["album"]["name"] == "A Night at the Opera"


def test_db_row_to_game_track_uses_track_uri_when_no_track_id():
    row = {
        "track_uri": "uri1",
        "name": "Song",
        "release_year": 1990,
        "album_name": "Album",
        "artists": [],
    }
    result = db_row_to_game_track(row)
    assert result["id"] == "uri1"


def test_db_row_to_game_track_prefers_track_id_over_track_uri():
    row = {
        "track_id": "preferred",
        "track_uri": "fallback",
        "name": "Song",
        "release_year": 2000,
        "album_name": "Album",
        "artists": [],
    }
    result = db_row_to_game_track(row)
    assert result["id"] == "preferred"


def test_db_row_to_game_track_none_release_year():
    result = db_row_to_game_track(_make_db_row(release_year=None))
    assert result["album"]["release_date"] == ""


def test_db_row_to_game_track_none_artists():
    result = db_row_to_game_track(_make_db_row(artists=None))
    assert result["artists"] == []


def test_db_row_to_game_track_json_string_artists():
    """artists may arrive as a JSON string from older callers."""
    import json

    artists_json = json.dumps([{"name": "Artist A"}, {"name": "Artist B"}])
    result = db_row_to_game_track(_make_db_row(artists=artists_json))
    assert result["artists"] == [{"name": "Artist A"}, {"name": "Artist B"}]


def test_db_row_to_game_track_invalid_json_string_artists():
    result = db_row_to_game_track(_make_db_row(artists="not-valid-json"))
    assert result["artists"] == []


def test_db_row_to_game_track_list_of_strings():
    """DuckDB list() aggregate returns plain strings inside the list."""
    result = db_row_to_game_track(_make_db_row(artists=["Queen", "David Bowie"]))
    assert result["artists"] == [{"name": "Queen"}, {"name": "David Bowie"}]


def test_db_row_to_game_track_list_of_dicts():
    """Older callers may pass [{"name": ...}] dicts inside the list."""
    result = db_row_to_game_track(_make_db_row(artists=[{"name": "Queen"}]))
    assert result["artists"] == [{"name": "Queen"}]


def test_db_row_to_game_track_multiple_artists():
    result = db_row_to_game_track(
        _make_db_row(artists=["Artist A", "Artist B", "Artist C"])
    )
    assert len(result["artists"]) == 3
    assert result["artists"][2] == {"name": "Artist C"}


def test_db_row_to_game_track_empty_artist_list():
    result = db_row_to_game_track(_make_db_row(artists=[]))
    assert result["artists"] == []
