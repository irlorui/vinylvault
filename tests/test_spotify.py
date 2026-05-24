"""Unit tests for spotify.py helper functions."""

from unittest.mock import MagicMock, patch

import pytest
import spotipy
from fastapi import HTTPException
from spotipy.exceptions import SpotifyException

from src.backend.models import DeviceResponse, TrackResponse
from src.backend.spotify import (
    _spotify_op,
    fetch_all_tracks_enriched,
    get_devices,
    get_playlist_name,
    get_random_track,
    get_spotify_client,
    pause_track,
    play_track,
    resume_track,
)

# ─── _spotify_op ────────────────────────────────────────────────────────────


def test_spotify_op_passes_through():
    with _spotify_op():
        pass  # no exception — should be silent


def test_spotify_op_converts_403():
    exc = SpotifyException(http_status=403, code=-1, msg="Premium required")
    with pytest.raises(HTTPException) as exc_info:
        with _spotify_op():
            raise exc
    assert exc_info.value.status_code == 403
    assert "Premium" in exc_info.value.detail


def test_spotify_op_reraises_other_spotify_exceptions():
    exc = SpotifyException(http_status=500, code=-1, msg="Server error")
    with pytest.raises(HTTPException) as exc_info:
        with _spotify_op():
            raise exc
    assert exc_info.value.status_code == 502


def test_spotify_op_converts_non_403_detail_message():
    exc = SpotifyException(http_status=429, code=-1, msg="Rate limit exceeded")
    with pytest.raises(HTTPException) as exc_info:
        with _spotify_op():
            raise exc
    assert exc_info.value.status_code == 502
    assert exc_info.value.detail == "Spotify error."


def test_spotify_op_handles_exception_subclass_without_http_status():
    """getattr guard must not raise AttributeError on SpotifyException subclasses
    that omit http_status — they should fall through to the 502 branch."""

    class BareSpotifyException(SpotifyException):
        """Subclass that never sets http_status."""

        def __init__(self):
            # Deliberately skip SpotifyException.__init__ so http_status is absent.
            Exception.__init__(self, "bare error")

    exc = BareSpotifyException()
    assert not hasattr(exc, "http_status"), "precondition: http_status must be absent"

    with pytest.raises(HTTPException) as exc_info:
        with _spotify_op():
            raise exc
    assert exc_info.value.status_code == 502
    assert exc_info.value.detail == "Spotify error."


# ─── fetch_all_tracks_enriched ───────────────────────────────────────────────


def _make_enriched_item(track_id: str, name: str, year: str, added_at: str) -> dict:
    """Build a playlist_tracks item as returned by the Spotify API."""
    return {
        "added_at": added_at,
        "track": {
            "id": track_id,
            "name": name,
            "uri": f"spotify:track:{track_id}",
            "artists": [{"id": "artist1", "name": "Artist"}],
            "album": {
                "id": "album1",
                "name": "Album",
                "release_date": f"{year}-01-01",
            },
        },
    }


def test_fetch_all_tracks_enriched_single_page():
    sp = MagicMock(spec=spotipy.Spotify)
    sp.playlist_tracks.return_value = {
        "items": [_make_enriched_item("t1", "Song A", "1980", "2024-01-01T00:00:00Z")],
        "next": None,
    }
    tracks = fetch_all_tracks_enriched(sp, "playlist123")
    assert len(tracks) == 1
    assert tracks[0]["id"] == "t1"
    assert tracks[0]["added_at"] == "2024-01-01T00:00:00Z"


def test_fetch_all_tracks_enriched_pagination():
    sp = MagicMock(spec=spotipy.Spotify)
    page1 = {
        "items": [_make_enriched_item("t1", "Song A", "1980", "2024-01-01T00:00:00Z")],
        "next": "page2_url",
    }
    page2 = {
        "items": [_make_enriched_item("t2", "Song B", "1990", "2024-02-01T00:00:00Z")],
        "next": None,
    }
    sp.playlist_tracks.return_value = page1
    sp.next.return_value = page2

    tracks = fetch_all_tracks_enriched(sp, "playlist123")
    assert len(tracks) == 2
    assert tracks[0]["id"] == "t1"
    assert tracks[1]["id"] == "t2"
    sp.next.assert_called_once_with(page1)


def test_fetch_all_tracks_enriched_skips_tracks_without_id():
    sp = MagicMock(spec=spotipy.Spotify)
    sp.playlist_tracks.return_value = {
        "items": [
            {"added_at": "2024-01-01T00:00:00Z", "track": None},
            {"added_at": "2024-01-01T00:00:00Z", "track": {"id": None, "name": "Bad"}},
            _make_enriched_item("t1", "Good Song", "2000", "2024-01-01T00:00:00Z"),
        ],
        "next": None,
    }
    tracks = fetch_all_tracks_enriched(sp, "playlist123")
    assert len(tracks) == 1
    assert tracks[0]["id"] == "t1"


def test_fetch_all_tracks_enriched_injects_added_at():
    sp = MagicMock(spec=spotipy.Spotify)
    added_at = "2023-06-15T12:00:00Z"
    sp.playlist_tracks.return_value = {
        "items": [_make_enriched_item("t1", "Song", "1999", added_at)],
        "next": None,
    }
    tracks = fetch_all_tracks_enriched(sp, "playlist123")
    assert tracks[0]["added_at"] == added_at


# ─── get_random_track ────────────────────────────────────────────────────────


def _make_track(track_id: str, name: str, year: str) -> dict:
    return {
        "id": track_id,
        "name": name,
        "artists": [{"name": "Artist"}],
        "album": {"release_date": f"{year}-01-01"},
    }


def test_get_random_track_empty_list():
    with pytest.raises(HTTPException) as exc_info:
        get_random_track([])
    assert exc_info.value.status_code == 404


def test_get_random_track_returns_track_response():
    track = _make_track("t1", "Bohemian Rhapsody", "1975")
    result = get_random_track([track])
    assert isinstance(result, TrackResponse)
    assert result.track_id == "t1"
    assert result.name == "Bohemian Rhapsody"
    assert result.year == "1975"


def test_get_random_track_extracts_year_from_release_date():
    track = _make_track("t1", "Song", "1991")
    track["album"]["release_date"] = "1991-09-10"
    result = get_random_track([track])
    assert result.year == "1991"


def test_get_random_track_all_excluded_raises_404():
    track = _make_track("t1", "Song", "1985")
    with pytest.raises(HTTPException) as exc_info:
        get_random_track([track], exclude={"t1"})
    assert exc_info.value.status_code == 404


def test_get_random_track_empty_exclude_set_excludes_nothing():
    track = _make_track("t1", "Song", "1985")
    result = get_random_track([track], exclude=set())
    assert result.track_id == "t1"


def test_get_random_track_exclude_returns_only_non_excluded():
    t1 = _make_track("t1", "Song A", "1980")
    t2 = _make_track("t2", "Song B", "1991")
    result = get_random_track([t1, t2], exclude={"t1"})
    assert result.track_id == "t2"


def test_get_random_track_joins_multiple_artists():
    track = _make_track("t1", "Song", "2001")
    track["artists"] = [{"name": "Artist A"}, {"name": "Artist B"}]
    result = get_random_track([track])
    assert result.artist == "Artist A, Artist B"


def test_get_random_track_skips_malformed_tracks():
    malformed = [
        {"id": "bad1", "artists": [], "album": {"release_date": "unknown"}},
        {
            "id": "good",
            "name": "Song",
            "artists": [{"name": "A"}],
            "album": {"release_date": "2000-01-01"},
        },
    ]
    result = get_random_track(malformed)
    assert result.track_id == "good"


def test_get_random_track_skips_none_album():
    none_album = {
        "id": "bad",
        "name": "Bad Track",
        "artists": [{"name": "Artist"}],
        "album": None,
    }
    good = _make_track("good", "Good Song", "1990")
    result = get_random_track([none_album, good])
    assert result.track_id == "good"


# ─── get_devices ─────────────────────────────────────────────────────────────


def test_get_devices_maps_to_response():
    sp = MagicMock(spec=spotipy.Spotify)
    sp.devices.return_value = {
        "devices": [{"id": "dev1", "name": "Speaker", "is_active": True}]
    }
    devices = get_devices(sp)
    assert len(devices) == 1
    assert isinstance(devices[0], DeviceResponse)
    assert devices[0].device_id == "dev1"
    assert devices[0].is_active is True


def test_get_devices_empty():
    sp = MagicMock(spec=spotipy.Spotify)
    sp.devices.return_value = {"devices": []}
    assert get_devices(sp) == []


# ─── play_track ──────────────────────────────────────────────────────────────


def test_play_track_raises_503_without_device():
    sp = MagicMock(spec=spotipy.Spotify)
    with pytest.raises(HTTPException) as exc_info:
        play_track(sp, "track1", device_id=None)
    assert exc_info.value.status_code == 503


def test_play_track_calls_start_playback():
    sp = MagicMock(spec=spotipy.Spotify)
    play_track(sp, "track1", device_id="dev1")
    sp.start_playback.assert_called_once_with(
        device_id="dev1", uris=["spotify:track:track1"]
    )


# ─── pause_track ─────────────────────────────────────────────────────────────


def test_pause_track_calls_pause_playback():
    sp = MagicMock(spec=spotipy.Spotify)
    pause_track(sp)
    sp.pause_playback.assert_called_once()


def test_pause_track_converts_403():
    sp = MagicMock(spec=spotipy.Spotify)
    sp.pause_playback.side_effect = SpotifyException(
        http_status=403, code=-1, msg="Premium required"
    )
    with pytest.raises(HTTPException) as exc_info:
        pause_track(sp)
    assert exc_info.value.status_code == 403


# ─── resume_track ────────────────────────────────────────────────────────────


def test_resume_track_calls_start_playback():
    sp = MagicMock(spec=spotipy.Spotify)
    resume_track(sp)
    sp.start_playback.assert_called_once_with()


def test_resume_track_converts_403():
    sp = MagicMock(spec=spotipy.Spotify)
    sp.start_playback.side_effect = SpotifyException(
        http_status=403, code=-1, msg="Premium required"
    )
    with pytest.raises(HTTPException) as exc_info:
        resume_track(sp)
    assert exc_info.value.status_code == 403


# ─── get_spotify_client ──────────────────────────────────────────────────────


def test_get_spotify_client_returns_spotify_instance():
    """get_spotify_client() returns a spotipy.Spotify configured via SpotifyOAuth."""
    mock_auth = MagicMock()
    with (
        patch("src.backend.spotify.SpotifyOAuth", return_value=mock_auth) as mock_oauth,
        patch(
            "src.backend.spotify.spotipy.Spotify", return_value=MagicMock()
        ) as mock_sp_cls,
    ):
        result = get_spotify_client()
        mock_oauth.assert_called_once()
        mock_sp_cls.assert_called_once_with(auth_manager=mock_auth)
        assert result is mock_sp_cls.return_value


def test_get_spotify_client_passes_settings_to_oauth():
    """SpotifyOAuth receives credentials from Settings."""
    mock_auth = MagicMock()
    with (
        patch("src.backend.spotify.SpotifyOAuth", return_value=mock_auth) as mock_oauth,
        patch("src.backend.spotify.spotipy.Spotify"),
        patch(
            "src.backend.spotify.get_settings",
            return_value=MagicMock(
                spotipy_client_id="test_id",
                spotipy_client_secret="test_secret",
                spotipy_redirect_uri="http://localhost/callback",
                cache_path=".config/.cache",
            ),
        ),
    ):
        get_spotify_client()
        call_kwargs = mock_oauth.call_args.kwargs
        assert call_kwargs["client_id"] == "test_id"
        assert call_kwargs["client_secret"] == "test_secret"
        assert call_kwargs["redirect_uri"] == "http://localhost/callback"
        assert call_kwargs["cache_path"] == ".config/.cache"


# ─── get_playlist_name ───────────────────────────────────────────────────────


def test_get_playlist_name_returns_name():
    """Returns the playlist name from a successful Spotify response."""
    sp = MagicMock(spec=spotipy.Spotify)
    sp.playlist.return_value = {"name": "Vinyl Classics"}
    result = get_playlist_name(sp, "playlist123")
    assert result == "Vinyl Classics"
    sp.playlist.assert_called_once_with("playlist123", fields="name")


def test_get_playlist_name_raises_404_when_result_is_none():
    """Raises HTTPException 404 when the Spotify API returns None."""
    sp = MagicMock(spec=spotipy.Spotify)
    sp.playlist.return_value = None
    with pytest.raises(HTTPException) as exc_info:
        get_playlist_name(sp, "missing_playlist")
    assert exc_info.value.status_code == 404
    assert "missing_playlist" in exc_info.value.detail
