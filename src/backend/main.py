"""FastAPI application entry point for VinylVault."""

import logging
import random
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import spotipy
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import State

from src.analytics.queries import (
    delete_playlist,
    delete_track,
    get_db_playlists,
    get_filtered_track_uris,
    get_playlist_tracks_for_game,
)
from src.analytics.routes import router as analytics_router
from src.backend.config import get_settings
from src.backend.models import (
    DeviceResponse,
    EnvironmentResponse,
    EventSongResponse,
    GameFilterRequest,
    InitPlayersRequest,
    PlayersResponse,
    PlayerState,
    PlaylistInfo,
    ReferenceYearResponse,
    ReportSongRequest,
    TrackResponse,
)
from src.backend.score import GamePlayers
from src.backend.spotify import (
    get_devices,
    get_random_track,
    get_spotify_client,
    pause_track,
    pick_random_track,
    play_track,
    resume_track,
    to_track_response,
)
from src.etl.db import close_db_client, get_db_client
from src.etl.models import (
    ActivatePlaylistRequest,
    ActivatePlaylistResponse,
    ETLRunRequest,
    ETLStatusResponse,
    ImportPlaylistRequest,
)
from src.etl.pipeline import run_etl
from src.etl.reported_songs import record_report
from src.etl.transformer import db_row_to_game_track
from src.utils.csv_reader import append_playlist_id

logger = logging.getLogger(__name__)

_EARLIEST_YEAR = 1960


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize Spotify client, track cache, player state, and DuckDB on startup."""
    app.state.sp = await run_in_threadpool(get_spotify_client)

    db = await run_in_threadpool(get_db_client)
    # The track query needs every column, even on a DB that was never migrated.
    await run_in_threadpool(db.run_migrations)
    app.state.etl_status = {
        "status": "idle",
        "playlists_processed": 0,
        "tracks_upserted": 0,
        "error": None,
        "started_at": None,
        "finished_at": None,
    }

    tracks_by_playlist: dict[str, list] = {}
    playlists: list[PlaylistInfo] = []

    db_playlists = await run_in_threadpool(get_db_playlists, db)
    if not db_playlists:
        logger.warning("No playlists found in DB. Run ETL first.")
    for pl in db_playlists:
        pid = pl["playlist_id"]
        raw_rows = await run_in_threadpool(get_playlist_tracks_for_game, db, pid)
        tracks = [db_row_to_game_track(row) for row in raw_rows]
        tracks_by_playlist[pid] = tracks
        playlists.append(PlaylistInfo(playlist_id=pid, name=pl["name"]))

    seen: set[str] = set()
    all_tracks: list[dict] = []
    for t_list in tracks_by_playlist.values():
        for t in t_list:
            if t["id"] not in seen:
                seen.add(t["id"])
                all_tracks.append(t)

    app.state.tracks = all_tracks
    app.state.tracks_by_playlist = tracks_by_playlist
    app.state.playlists = playlists
    app.state.players = GamePlayers()
    app.state.device_id = None
    app.state.played_ids = set()
    app.state.filtered_track_ids = None  # set[str] | None

    yield

    await run_in_threadpool(close_db_client)


app = FastAPI(title="VinylVault", lifespan=lifespan)
app.include_router(analytics_router)


# ─── Response helpers ──────────────────────────────────────────────────────


def _players_response(gp: GamePlayers) -> PlayersResponse:
    """Build a PlayersResponse from the current GamePlayers state."""
    return PlayersResponse(
        players=[
            PlayerState(name=p.name, score=p.score.value, wildcards=p.wildcards.value)
            for p in gp.players
        ],
        current_player_index=gp.current_index,
    )


# ─── Track cache helpers ───────────────────────────────────────────────────


def _remove_from_caches(state: State, track_uri: str) -> None:
    """Remove a track from every in-memory cache."""
    state.tracks = [t for t in state.tracks if t["id"] != track_uri]
    for pid, tracks in state.tracks_by_playlist.items():
        state.tracks_by_playlist[pid] = [t for t in tracks if t["id"] != track_uri]
    state.played_ids.discard(track_uri)
    if state.filtered_track_ids is not None:
        state.filtered_track_ids.discard(track_uri)


def _set_cached_year(state: State, track_uri: str, year: int) -> None:
    """Change a track's release year in every in-memory cache.

    The per-playlist lists hold their own dicts for a track, so all are updated.
    """
    for tracks in (state.tracks, *state.tracks_by_playlist.values()):
        for track in tracks:
            if track["id"] == track_uri:
                track["album"]["release_date"] = f"{year}-01-01"


def _draw_event_song(
    state: State,
    tracks_by_playlist: dict[str, list[dict]],
    playlist_id: str,
    label: str,
) -> EventSongResponse:
    """Draw a random unplayed song of an event playlist and mark it as played.

    The catalog filter does not apply to event rounds.

    Args:
        state: App state, used to read and update the played songs.
        tracks_by_playlist: Cached tracks of every loaded playlist.
        playlist_id: Playlist of the event; blank counts as not loaded.
        label: Name of the event playlist, used in error messages.

    Returns:
        The song, with its album cover and media title.

    Raises:
        HTTPException: 404 if the playlist is not loaded or has no unplayed
            songs.
    """
    tracks = tracks_by_playlist.get(playlist_id) if playlist_id else None
    if tracks is None:
        raise HTTPException(
            status_code=404,
            detail=f"{label.capitalize()} playlist not loaded. "
            "Sync it with the ETL first.",
        )
    track = pick_random_track(tracks, state.played_ids)
    if track is None:
        raise HTTPException(status_code=404, detail=f"No {label} songs left.")
    state.played_ids.add(track["id"])
    return EventSongResponse(
        **to_track_response(track).model_dump(),
        image_url=track["album"].get("image_url"),
        media_title=track.get("media_title"),
    )


# ─── Dependency functions ──────────────────────────────────────────────────


def get_players(request: Request) -> GamePlayers:
    """Inject the shared GamePlayers from app state."""
    return request.app.state.players


def get_sp(request: Request) -> spotipy.Spotify:
    """Inject the Spotify client from app state."""
    return request.app.state.sp


def get_tracks(request: Request) -> list[dict]:
    """Inject the cached track list from app state."""
    return request.app.state.tracks


def get_tracks_by_playlist(request: Request) -> dict[str, list[dict]]:
    """Inject the per-playlist track mapping from app state."""
    return request.app.state.tracks_by_playlist


def get_device_id(request: Request) -> str | None:
    """Inject the pinned device ID from app state."""
    return request.app.state.device_id


# ─── Game routes ───────────────────────────────────────────────────────────


@app.get("/api/environment", response_model=EnvironmentResponse)
async def get_environment() -> EnvironmentResponse:
    """Tell the frontend whether the dev database is in use."""
    return EnvironmentResponse(is_dev=get_settings().is_dev)


@app.get("/api/reference-year", response_model=ReferenceYearResponse)
async def get_reference_year() -> ReferenceYearResponse:
    """Return a random year between 1960 and the current year as the timeline anchor."""
    return ReferenceYearResponse(
        year=random.randint(_EARLIEST_YEAR, datetime.now(timezone.utc).year)
    )


@app.post("/api/players/init", response_model=PlayersResponse)
async def init_players(
    body: InitPlayersRequest,
    request: Request,
    gp: GamePlayers = Depends(get_players),
) -> PlayersResponse:
    """Initialise all players and reset scores and wildcards for a new game."""
    gp.init(body.names)
    request.app.state.played_ids = set()
    return _players_response(gp)


@app.post("/api/game/filter", status_code=204)
async def set_game_filter(body: GameFilterRequest, request: Request) -> None:
    """Store an analytics-derived track filter for GET /api/song."""
    no_filter = (
        not body.genres
        and body.year_from is None
        and body.year_to is None
        and not body.playlist_ids
    )
    if no_filter:
        request.app.state.filtered_track_ids = None
        return
    db = get_db_client()
    uris = await run_in_threadpool(
        get_filtered_track_uris,
        db,
        body.playlist_ids or None,
        body.genres or None,
        body.year_from,
        body.year_to,
    )
    request.app.state.filtered_track_ids = set(uris)


@app.post("/api/turn/next", response_model=PlayersResponse)
async def next_turn(gp: GamePlayers = Depends(get_players)) -> PlayersResponse:
    """Advance to the next player's turn."""
    gp.next_turn()
    return _players_response(gp)


@app.post("/api/score/add", response_model=PlayersResponse)
async def add_score(
    player_index: int | None = Query(
        default=None,
        ge=0,
        description="Zero-based index of the player to score. Default: current.",
    ),
    gp: GamePlayers = Depends(get_players),
) -> PlayersResponse:
    """Add one point to a player's score without changing the turn.

    Args:
        player_index: Zero-based index of the player to score, or None for the
            current player.
        gp: Multi-player game state.

    Returns:
        The updated state of all players.

    Raises:
        HTTPException: 422 if there is no player at ``player_index``.
    """
    try:
        player = gp.current if player_index is None else gp.get(player_index)
    except IndexError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    player.score.add()
    return _players_response(gp)


@app.post("/api/score/remove", response_model=PlayersResponse)
async def remove_score(gp: GamePlayers = Depends(get_players)) -> PlayersResponse:
    """Subtract one point from the current player's score (floored at 1)."""
    gp.current.score.remove()
    return _players_response(gp)


@app.post("/api/songs/{track_uri:path}/report", status_code=204)
async def report_song(
    track_uri: str, body: ReportSongRequest, request: Request
) -> None:
    """Correct, delete or flag a reported song.

    The change is saved to DuckDB and to the reported-songs script, which the
    ETL replays. A corrected song stays in the game with its new year; a deleted
    or flagged song is removed from all in-memory caches.

    Returns 204 on success, 404 if the track does not exist, 409 while an ETL
    run is in progress, 422 for invalid input and 500 if saving fails.
    """
    if request.app.state.etl_status["status"] == "running":
        raise HTTPException(
            status_code=409,
            detail="An ETL run is in progress. Try again when it has finished.",
        )
    db = get_db_client()
    try:
        found = await run_in_threadpool(
            record_report,
            db,
            get_settings().reported_songs_sql_path,
            track_uri,
            body.action,
            body.year,
        )
    # UnicodeError (unreadable script) is a ValueError but not the caller's fault.
    except (OSError, duckdb.Error, UnicodeError) as e:
        logger.exception("Could not record report for track %s", track_uri)
        raise HTTPException(
            status_code=500,
            detail="Could not save the report. Nothing was changed.",
        ) from e
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    if not found:
        raise HTTPException(status_code=404, detail="Track not found.")

    if body.action == "correct":
        _set_cached_year(request.app.state, track_uri, body.year)
    else:
        _remove_from_caches(request.app.state, track_uri)


@app.get("/api/playlists", response_model=list[PlaylistInfo])
async def get_playlists(request: Request) -> list[PlaylistInfo]:
    """Return all configured playlists available for the game."""
    return request.app.state.playlists


@app.delete("/api/songs/{track_uri:path}", status_code=204)
async def delete_song(track_uri: str, request: Request) -> None:
    """Delete a track from DuckDB and remove it from all in-memory caches.

    The track is identified by its Spotify URI (e.g. ``spotify:track:xxx``),
    which is stored as ``track_uri`` in ``raw.tracks`` and used as ``id``
    in the game track dicts on ``app.state``.

    Returns 204 on success, 404 if the track does not exist.
    """
    db = get_db_client()
    found = await run_in_threadpool(delete_track, db, track_uri)
    if not found:
        raise HTTPException(status_code=404, detail="Track not found.")
    _remove_from_caches(request.app.state, track_uri)


@app.delete("/api/playlists/{playlist_uri:path}", status_code=204)
async def delete_playlist_route(playlist_uri: str, request: Request) -> None:
    """Delete a playlist from DuckDB and remove it from all in-memory caches.

    The playlist is identified by its Spotify URI (e.g.
    ``spotify:playlist:xxx``), stored as ``playlist_uri`` in
    ``raw.playlists``. Tracks shared with other playlists are preserved.
    ``app.state.tracks`` is rebuilt from the remaining playlists.

    Returns 204 on success, 404 if the playlist does not exist.
    """
    db = get_db_client()
    found = await run_in_threadpool(delete_playlist, db, playlist_uri)
    if not found:
        raise HTTPException(status_code=404, detail="Playlist not found.")
    request.app.state.playlists = [
        p for p in request.app.state.playlists if p.playlist_id != playlist_uri
    ]
    request.app.state.tracks_by_playlist.pop(playlist_uri, None)
    seen: set[str] = set()
    all_tracks: list[dict] = []
    for t_list in request.app.state.tracks_by_playlist.values():
        for t in t_list:
            if t["id"] not in seen:
                seen.add(t["id"])
                all_tracks.append(t)
    request.app.state.tracks = all_tracks
    request.app.state.played_ids &= seen


@app.get("/api/song", response_model=TrackResponse)
async def get_song(
    request: Request,
    tracks: list[dict] = Depends(get_tracks),
    tracks_by_playlist: dict[str, list[dict]] = Depends(get_tracks_by_playlist),
    playlists: str = Query(
        default="", description="Comma-separated playlist IDs to draw from"
    ),  # noqa: E501
) -> TrackResponse:
    """Return a random track, optionally filtered to a subset of playlists.

    Songs of the event playlists are kept for event rounds, unless the
    selection has no other songs.
    """
    if playlists:
        selected = {p for p in playlists.split(",") if p}
        seen: set[str] = set()
        pool: list[dict] = []
        for pid in selected:
            for t in tracks_by_playlist.get(pid, []):
                if t["id"] not in seen:
                    seen.add(t["id"])
                    pool.append(t)
    else:
        pool = tracks
    filtered_ids = request.app.state.filtered_track_ids
    if filtered_ids is not None:
        pool = [t for t in pool if t["id"] in filtered_ids]
    event_ids = {
        t["id"]
        for pid in get_settings().event_playlist_ids
        for t in tracks_by_playlist.get(pid, [])
    }
    # Judged on the pool, not on played songs: a used-up pool must still give 404.
    pool = [t for t in pool if t["id"] not in event_ids] or pool

    track = get_random_track(pool, request.app.state.played_ids)
    request.app.state.played_ids.add(track.track_id)
    return track


@app.get("/api/soundtrack/song", response_model=EventSongResponse)
async def get_soundtrack_song(
    request: Request,
    tracks_by_playlist: dict[str, list[dict]] = Depends(get_tracks_by_playlist),
) -> EventSongResponse:
    """Return a random unplayed song from the soundtrack playlist.

    See ``_draw_event_song``.
    """
    return _draw_event_song(
        request.app.state,
        tracks_by_playlist,
        get_settings().soundtrack_playlist_id,
        "soundtrack",
    )


@app.get("/api/classical/song", response_model=EventSongResponse)
async def get_classical_song(
    request: Request,
    tracks_by_playlist: dict[str, list[dict]] = Depends(get_tracks_by_playlist),
) -> EventSongResponse:
    """Return a random unplayed piece from the classical playlist.

    See ``_draw_event_song``.
    """
    return _draw_event_song(
        request.app.state,
        tracks_by_playlist,
        get_settings().classical_playlist_id,
        "classical",
    )


@app.get("/api/devices", response_model=list[DeviceResponse])
async def get_devices_endpoint(
    sp: spotipy.Spotify = Depends(get_sp),
) -> list[DeviceResponse]:
    """Return all available Spotify playback devices."""
    return await run_in_threadpool(get_devices, sp)


@app.put("/api/device/{device_id}", status_code=204)
async def set_device(device_id: str, request: Request) -> None:
    """Pin a Spotify device to use for playback."""
    request.app.state.device_id = device_id


@app.post("/api/play/{track_id}", status_code=204)
async def play_song(
    track_id: str,
    tracks: list[dict] = Depends(get_tracks),
    sp: spotipy.Spotify = Depends(get_sp),
    device_id: str | None = Depends(get_device_id),
) -> None:
    """Trigger playback of the given track on the pinned Spotify device."""
    if not any(t["id"] == track_id for t in tracks):
        raise HTTPException(status_code=404, detail="Track not in playlist.")
    await run_in_threadpool(play_track, sp, track_id, device_id)


@app.post("/api/pause", status_code=204)
async def pause_song(sp: spotipy.Spotify = Depends(get_sp)) -> None:
    """Pause playback on the active Spotify device."""
    await run_in_threadpool(pause_track, sp)


@app.post("/api/resume", status_code=204)
async def resume_song(sp: spotipy.Spotify = Depends(get_sp)) -> None:
    """Resume playback on the active Spotify device."""
    await run_in_threadpool(resume_track, sp)


@app.post("/api/wildcard/add", response_model=PlayersResponse)
async def add_wildcard(gp: GamePlayers = Depends(get_players)) -> PlayersResponse:
    """Award one wildcard to the current player after a correct song name guess."""
    gp.current.wildcards.add()
    return _players_response(gp)


@app.post("/api/wildcard/use", response_model=PlayersResponse)
async def use_wildcard(gp: GamePlayers = Depends(get_players)) -> PlayersResponse:
    """Spend one of the current player's wildcards to skip the current song."""
    try:
        gp.current.wildcards.use()
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return _players_response(gp)


# ─── ETL routes ────────────────────────────────────────────────────────────


@app.post("/api/etl/run", status_code=202, response_model=ETLStatusResponse)
async def run_etl_route(
    body: ETLRunRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    sp: spotipy.Spotify = Depends(get_sp),
) -> ETLStatusResponse:
    """Trigger an ETL run for a list of playlist URIs (202 Accepted).

    The pipeline runs in the background; poll GET /api/etl/status for progress.
    """
    status = request.app.state.etl_status
    if status["status"] == "running":
        raise HTTPException(
            status_code=409, detail="An ETL run is already in progress."
        )
    db = get_db_client()
    background_tasks.add_task(
        run_etl,
        body.playlist_uris,
        sp,
        db,
        status,
        Path(get_settings().songs_to_delete_csv_filepath),
        get_settings().reported_songs_sql_path,
        get_settings().event_playlist_ids,
    )
    return ETLStatusResponse(
        status="running",
        playlists_processed=0,
        tracks_upserted=0,
        error=None,
        started_at=datetime.now(timezone.utc),
        finished_at=None,
    )


@app.post("/api/playlists/import", status_code=202, response_model=ETLStatusResponse)
async def import_playlist(
    body: ImportPlaylistRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    sp: spotipy.Spotify = Depends(get_sp),
) -> ETLStatusResponse:
    """Normalize URI, append to data/playlists.csv, and trigger ETL (202 Accepted).

    The pipeline runs in the background; poll GET /api/etl/status for progress.
    """
    status = request.app.state.etl_status
    if status["status"] == "running":
        raise HTTPException(
            status_code=409, detail="An ETL run is already in progress."
        )
    try:
        req = ETLRunRequest(playlist_uris=[body.playlist_uri])
    except Exception as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    playlist_id = req.playlist_uris[0]
    await run_in_threadpool(
        append_playlist_id, Path(get_settings().playlist_csv_filepath), playlist_id
    )
    db = get_db_client()
    background_tasks.add_task(
        run_etl,
        req.playlist_uris,
        sp,
        db,
        status,
        Path(get_settings().songs_to_delete_csv_filepath),
        get_settings().reported_songs_sql_path,
        get_settings().event_playlist_ids,
    )
    return ETLStatusResponse(
        status="running",
        playlists_processed=0,
        tracks_upserted=0,
        error=None,
        started_at=datetime.now(timezone.utc),
        finished_at=None,
    )


@app.get("/api/etl/status", response_model=ETLStatusResponse)
async def etl_status(request: Request) -> ETLStatusResponse:
    """Return the current ETL pipeline status."""
    s = request.app.state.etl_status
    return ETLStatusResponse(
        status=s["status"],
        playlists_processed=s["playlists_processed"],
        tracks_upserted=s["tracks_upserted"],
        error=s["error"],
        started_at=s["started_at"],
        finished_at=s["finished_at"],
    )


@app.post("/api/playlists/activate", response_model=ActivatePlaylistResponse)
async def activate_playlist(
    body: ActivatePlaylistRequest,
    request: Request,
) -> ActivatePlaylistResponse:
    """Load a DB-stored playlist into the active game track pool.

    Merges tracks from DuckDB into app.state.tracks and adds the playlist
    to app.state.playlists so the frontend CONFIG checkboxes pick it up.
    """
    db = get_db_client()

    playlists_in_db = await run_in_threadpool(get_db_playlists, db)
    if not any(p["playlist_id"] == body.playlist_id for p in playlists_in_db):
        raise HTTPException(status_code=404, detail="Playlist not found in database.")

    track_rows = await run_in_threadpool(
        get_playlist_tracks_for_game, db, body.playlist_id
    )
    game_tracks = [db_row_to_game_track(row) for row in track_rows]

    request.app.state.tracks_by_playlist[body.playlist_id] = game_tracks
    existing_ids = {t["id"] for t in request.app.state.tracks}
    new_tracks = [t for t in game_tracks if t["id"] not in existing_ids]
    request.app.state.tracks.extend(new_tracks)

    # Also register the playlist in app.state.playlists for game CONFIG panel
    existing_pl_ids = {p.playlist_id for p in request.app.state.playlists}
    if body.playlist_id not in existing_pl_ids:
        pl_name = next(
            (
                p["name"]
                for p in playlists_in_db
                if p["playlist_id"] == body.playlist_id
            ),
            body.playlist_id,
        )
        request.app.state.playlists.append(
            PlaylistInfo(playlist_id=body.playlist_id, name=pl_name)
        )

    return ActivatePlaylistResponse(
        tracks_added=len(new_tracks),
        total_active_tracks=len(request.app.state.tracks),
    )


class NoCacheStaticFiles(StaticFiles):
    """Custom StaticFiles subclass that adds no-cache headers to all responses."""

    async def get_response(self, path: str, scope):
        """Override to add Cache-Control: no-cache to all static file responses."""
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
        return response


app.mount("/", NoCacheStaticFiles(directory="src/frontend", html=True), name="frontend")
