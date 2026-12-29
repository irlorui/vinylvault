"""Spotify client factory and playback helpers."""

import random
from contextlib import contextmanager

import spotipy
from fastapi import HTTPException
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyOAuth

from src.backend.config import get_settings
from src.backend.models import DeviceResponse, TrackResponse

SCOPE = "user-read-playback-state user-modify-playback-state"


@contextmanager
def _spotify_op():
    """Wrap a Spotify call, converting Spotify errors to HTTPException."""
    try:
        yield
    except SpotifyException as e:
        if getattr(e, "http_status", None) == 403:
            raise HTTPException(status_code=403, detail="Spotify Premium required.")
        raise HTTPException(status_code=502, detail="Spotify error.") from e


def get_spotify_client() -> spotipy.Spotify:
    """Create and return an authenticated Spotify client."""
    settings = get_settings()
    auth_manager = SpotifyOAuth(
        client_id=settings.spotipy_client_id,
        client_secret=settings.spotipy_client_secret,
        redirect_uri=settings.spotipy_redirect_uri,
        scope=SCOPE,
        cache_path=settings.cache_path,
    )
    return spotipy.Spotify(auth_manager=auth_manager)


def fetch_all_tracks_enriched(sp: spotipy.Spotify, playlist_id: str) -> list[dict]:
    """Fetch every track from a playlist with extended metadata for ETL.

    Retrieves album.id, album.name, artists[].id, and added_at for genre
    enrichment and ETL watermarking.
    """
    tracks = []
    result = sp.playlist_tracks(
        playlist_id,
        fields="items(added_at,track(id,name,uri,external_ids(isrc),artists(id,name),album(id,name,release_date,images))),next",
        limit=100,
    )
    while result:
        for item in result.get("items", []):
            track = item.get("track")
            if track and track.get("id"):
                track["added_at"] = item.get("added_at")
                tracks.append(track)
        result = sp.next(result) if result.get("next") else None
    return tracks


def get_playlist_name(sp: spotipy.Spotify, playlist_id: str) -> str:
    """Fetch the display name of a Spotify playlist."""
    result = sp.playlist(playlist_id, fields="name")
    if not result:
        raise HTTPException(
            status_code=404, detail=f"Playlist not found: {playlist_id}"
        )
    return result["name"]


def pick_random_track(
    tracks: list[dict], exclude: set[str] | None = None
) -> dict | None:
    """Pick a random playable track dict, skipping any excluded IDs.

    Args:
        tracks: Pre-fetched tracks in game format.
        exclude: IDs that must not be picked.

    Returns:
        The chosen track, or None if no playable track is left.
    """
    available = [
        t
        for t in tracks
        if t.get("artists")
        and (t.get("album") or {}).get("release_date", "")[:4].isdigit()
    ]
    if exclude is not None:
        available = [t for t in available if t["id"] not in exclude]
    return random.choice(available) if available else None


def to_track_response(track: dict) -> TrackResponse:
    """Build the API response for a game-format track dict."""
    return TrackResponse(
        track_id=track["id"],
        name=track["name"],
        artist=", ".join(a["name"] for a in track["artists"]),
        album=track["album"].get("name", ""),
        year=track["album"]["release_date"][:4],
    )


def get_random_track(
    tracks: list[dict], exclude: set[str] | None = None
) -> TrackResponse:
    """Return a random track from a pre-fetched list, skipping any excluded IDs."""
    track = pick_random_track(tracks, exclude)
    if track is None:
        raise HTTPException(status_code=404, detail="No playable tracks in playlist.")
    return to_track_response(track)


def get_devices(sp: spotipy.Spotify) -> list[DeviceResponse]:
    """Return all available Spotify playback devices."""
    result = sp.devices()
    return [
        DeviceResponse(
            device_id=d["id"],
            name=d["name"],
            is_active=d["is_active"],
        )
        for d in (result or {}).get("devices", [])
    ]


def play_track(
    sp: spotipy.Spotify, track_id: str, device_id: str | None = None
) -> None:
    """Start playback of a track on the pinned Spotify device."""
    if device_id is None:
        raise HTTPException(
            status_code=503,
            detail="No device selected. Choose a device first.",
        )
    with _spotify_op():
        sp.start_playback(device_id=device_id, uris=[f"spotify:track:{track_id}"])


def pause_track(sp: spotipy.Spotify) -> None:
    """Pause playback on the active Spotify device."""
    with _spotify_op():
        sp.pause_playback()


def resume_track(sp: spotipy.Spotify) -> None:
    """Resume playback on the active Spotify device."""
    with _spotify_op():
        sp.start_playback()
