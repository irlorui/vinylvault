# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
make setup        # create venv and install all dependencies (uv venv && uv sync)
make run          # start the FastAPI dev server with hot-reload
make pre-commit   # run pre-commit hooks + ruff lint + ruff format check
make ruff-format  # auto-format code with ruff
make test         # run full test suite (pytest -v)
make test-cov     # run tests with coverage report (--cov=src/backend)
make etl          # run ETL pipeline (reads data/playlists.csv by default)
make migrate      # apply DB migrations + reported_songs.sql, without fetching any playlist data
```

Run a single test:
```bash
uv run pytest tests/test_routes.py::test_get_song_returns_track -v
```

Run lint and format individually:
```bash
uv run ruff check .       # lint
uv run ruff format .      # format
uv run ruff format --check .  # check formatting without writing
```

## Architecture

VinylVault is a music timeline game: players listen to random tracks from a Spotify playlist and drag cards onto a chronological timeline. A FastAPI backend handles Spotify playback and game state; a plain HTML/CSS/JS frontend is served as static files by the same app.

```
src/
  backend/
    config.py     # loads .config/.env via pydantic-settings; Settings class + @lru_cache get_settings()
    models.py     # Pydantic response models: TrackResponse, ReferenceYearResponse, DeviceResponse,
                  # PlayerState, PlayersResponse, InitPlayersRequest, PlaylistInfo, GameFilterRequest,
                  # ReportSongRequest (action + validated year), EnvironmentResponse
    score.py      # GameScore (reset/add/remove), GameWildcard (add/use/reset), Player, and GamePlayers classes
    spotify.py    # get_spotify_client() factory, fetch_all_tracks_enriched, get_playlist_name,
                  # get_random_track(tracks), get_devices, play_track, pause_track, resume_track;
                  # _spotify_op context manager wraps playback calls (converts 403 → HTTPException)
    main.py       # FastAPI app: lifespan loads DuckDB first, then hydrates tracks from DB into
                  # app.state; Depends() injection functions; all API routes + static mount;
                  # _EARLIEST_YEAR constant; lifespan runs DB migrations before loading tracks
  etl/
    db.py         # DuckDBClient (thin connection wrapper), get_db_client()/close_db_client() singleton,
                  # _SCHEMA_DDL for raw.playlists / raw.artists / raw.tracks / raw.playlist_tracks
    transformer.py # transform_tracks (Spotify dicts → DB rows, filters compilations via _is_compilation_album),
                  # db_row_to_game_track (DB row → game dict)
    enricher.py   # enrich_genres: batch sp.artists() calls (50/batch) with DuckDB cache + 429 backoff
    pipeline.py   # run_etl orchestrator: fetch → enrich → transform → upsert → delete → replay
                  # reported songs → remove duplicates; mutates status dict;
                  # _fetch_max_added_at and _populate_tracks_artists handle Spotify fetching inline;
                  # _delete_songs_from_csv hard-deletes tracks in data/songs_to_delete.csv after every run
    reported_songs.py # record_report (DB change + script entry, all or nothing),
                  # apply_reported_songs (replays the script in one transaction)
    duplicates.py # remove_duplicate_tracks: same title + same artists → keep the earliest year,
                  # move playlist links to the kept track
    models.py     # ETLRunRequest (normalizes Spotify URIs/URLs), ETLStatusResponse,
                  # ActivatePlaylistRequest, ActivatePlaylistResponse
  analytics/
    queries.py    # get_tracks (paginated/filtered), get_stats (year+genre distributions),
                  # get_db_playlists, get_playlist_tracks_for_game, get_filtered_track_uris
    routes.py     # APIRouter prefix=/api/analytics: GET /songs, GET /stats, GET /playlists
    models.py     # TrackItem, StatsResponse, YearBucket, GenreBucket, DBPlaylistInfo
  cli/
    update_playlist.py # check / apply / measure: compare one playlist with MusicBrainz, then write the
                  # approved corrections to reported_songs.sql and sync; used by /update-playlist
    run_etl.py    # CLI entry point (uv run python -m src.cli.run_etl); reads data/playlists.csv
                  # by default; --migrate flag runs DB migrations only; used by make etl / make migrate
  utils/
    csv_reader.py # read_column / read_playlist_ids: read deduplicated values from CSV files;
                  # append_playlist_id: append a new ID (no-op if already present)
  frontend/
    index.html / script.js / styles.css   # main game UI, served at "/" by StaticFiles
    catalog.html                           # Song Catalog page with charts and multi-filter support
    env-badge.js                           # shows the DEV badge in both headers when is_dev
    assets/vinyl-mark.svg                  # shared SVG asset
data/
  vinylvault.duckdb      # DuckDB database (created on first run, gitignored)
  playlists.csv          # optional CSV with playlist_id column used by make etl
  songs_to_delete.csv    # track_uri column; hard-deleted from DB at end of every ETL run
  {exe,dev}/reported_songs.sql  # generated, gitignored; one entry per reported song; sits next to
                         # the DB in use (Settings.reported_songs_sql_path)
docs/
  how_to_play_vinylvault.md            # full game rules and flow diagrams
  api.md                   # full API reference (auto-generated by /document-api skill)
  how_to_setup_spotify_app.md  # step-by-step Spotify Developer app setup
  images/game_mechanism.png
```

**Key architectural detail:** the `spotipy.Spotify` client is blocking, so all calls go through `run_in_threadpool`. The lifespan initializes on `app.state`: `sp` (Spotify client), `tracks` (all tracks loaded from DuckDB at startup), `tracks_by_playlist` (per-playlist mapping from DuckDB), `playlists` (list of PlaylistInfo from DuckDB), `players` (GamePlayers — multi-player state), `device_id` (pinned playback device, starts as `None`), `etl_status` (dict polled by frontend), `played_ids` (set of track IDs already served in the current game — resets on `POST /api/players/init`), and `filtered_track_ids` (optional `set[str]` set via `POST /api/game/filter` to restrict the song pool to an analytics-derived subset; `None` means no filter). Spotipy is used only for playback, not track loading. `GET /api/song` makes no Spotify API call per request.

**ETL pipeline:** `POST /api/etl/run` accepts a list of Spotify playlist URIs, starts the pipeline as a `BackgroundTask` (returns 202), and stores progress in `app.state.etl_status`. Frontend polls `GET /api/etl/status` every 2 s. The pipeline stores data in DuckDB (`data/vinylvault.duckdb`). Genres come from `sp.artists()` (not track objects) — fetched in batches of 50 and cached in `raw.artists`. After every ETL run, any tracks listed in `data/songs_to_delete.csv` (track_uri column) are hard-deleted from the DB; missing file is silently skipped. Then `reported_songs.sql` is replayed in one transaction, because the upsert would otherwise undo year corrections and deletions; a failure sets the ETL status to `error`. Last, `remove_duplicate_tracks` deletes songs with the same title (lowercase, trimmed) and artists, keeping the earliest year; `in_review` songs are ignored. `POST /api/playlists/activate` loads a DB playlist into `app.state.tracks` and `app.state.tracks_by_playlist` so it appears in the game CONFIG checkboxes without restarting. DuckDB must be populated via ETL before the server can serve songs.

**DuckDB quirks:** `DuckDBClient` uses `SELECT * FROM df` where `df` is a Python variable referenced by name — this is valid DuckDB Python API behavior (not a SQL injection risk, `df` is a local pandas DataFrame). The `# noqa: F841` suppresses the false-positive "unused variable" lint warning on those assignments. Schema is created via individual `execute()` calls (not `executescript()`, which is SQLite-only).

**Spotify OAuth:** uses `SpotifyOAuth` with `scope = "user-read-playback-state user-modify-playback-state"`. The token cache lives at `.config/.cache`. Playback requires Spotify Premium and a pinned device (set via `PUT /api/device/{device_id}`).

## API routes

| Method | Path | Description |
|--------|------|-------------|
| `GET`  | `/api/environment` | `is_dev`: whether the database in use is in a `dev` folder (`EnvironmentResponse`) |
| `GET`  | `/api/reference-year` | Random anchor year 1960–now (`ReferenceYearResponse`) |
| `GET`  | `/api/song` | Random track, optional `?playlists=id1,id2&exclude=id1,id2` (`TrackResponse`) |
| `GET`  | `/api/soundtrack/song` | Random unplayed soundtrack-playlist song with `image_url` and `media_title` (`EventSongResponse`; 404 if none left) |
| `GET`  | `/api/classical/song` | Same, from the classical playlist; `media_title` is the composer |
| `GET`  | `/api/playlists` | All active playlists (`list[PlaylistInfo]`) |
| `GET`  | `/api/devices` | List available Spotify devices (`list[DeviceResponse]`) |
| `PUT`  | `/api/device/{device_id}` | Pin a device for playback (204) |
| `POST` | `/api/play/{track_id}` | Start playback on the pinned device (503 if none pinned) |
| `POST` | `/api/pause` | Pause playback |
| `POST` | `/api/resume` | Resume playback |
| `POST` | `/api/players/init` | Initialise 1–4 named players, reset all state → `PlayersResponse` |
| `POST` | `/api/game/filter` | Store analytics-derived track filter for `GET /api/song` (204; body: `GameFilterRequest`) |
| `POST` | `/api/turn/next` | Advance to next player → `PlayersResponse` |
| `POST` | `/api/score/add` | Add 1 point for current player, or for `?player_index=` (422 if unknown) → `PlayersResponse` |
| `POST` | `/api/score/remove` | Subtract 1 point from current player (floored at 1) → `PlayersResponse` |
| `POST` | `/api/songs/{track_uri:path}/report` | Correct year, delete or flag a song (204; body: `ReportSongRequest`; 409 while ETL runs) |
| `POST` | `/api/wildcard/add` | Award 1 wildcard to current player → `PlayersResponse` |
| `POST` | `/api/wildcard/use` | Spend 1 wildcard for current player → `PlayersResponse` (409 if none) |
| `POST` | `/api/etl/run` | Trigger ETL for playlist URIs; 202 Accepted, 409 if already running |
| `GET`  | `/api/etl/status` | Poll ETL pipeline status (`ETLStatusResponse`) |
| `POST` | `/api/playlists/activate` | Load a DB playlist into the active game pool |
| `POST` | `/api/playlists/import` | Validate URI, append to `data/playlists.csv`, trigger ETL; 202 Accepted (`ETLStatusResponse`), 409 if already running |
| `DELETE` | `/api/songs/{track_uri:path}` | Remove a track from DuckDB and all in-memory caches (204, 404 if not found) |
| `DELETE` | `/api/playlists/{playlist_uri:path}` | Remove a playlist from DuckDB and all in-memory caches; shared tracks preserved (204, 404 if not found) |
| `GET`  | `/api/analytics/songs` | Paginated/filtered track list from DuckDB |
| `GET`  | `/api/analytics/stats` | Year + genre distributions, total count |
| `GET`  | `/api/analytics/playlists` | All playlists stored in DuckDB |

## Game state machine (frontend)

`game.phase` drives all UI visibility in `script.js`:

```
idle → started → placing → placed → started  (correct reveal → NEXT TURN or NEW SONG)
                                  → wrong → started  (wrong reveal: popup with NEXT TURN / REPORT SONG)
                          → won  (score reaches game.winScore)
end of a full round → lightning, soundtrack or classical → placing  (or → won)
```

- **`idle`**: only START button shown
- **`started`**: timeline visible; NEW SONG shown normally, NEXT TURN shown when `awaitingNextTurn` is set
- **`placing`**: staging card (face-down, draggable) + drop zones in timeline
- **`placed`**: card moved into timeline (still draggable to change position), REVEAL enabled
- **`wrong`**: pending card animates red then disappears; wrong popup shown with the song's details
- **`lightning`**: popup where all players guess the year of one song; normal controls hidden
- **`soundtrack`**: popup where players name the film, series or game of one song; normal controls hidden
- **`classical`**: popup where one picked player names the composer of a piece; normal controls hidden
- **`won`**: full-screen congratulations overlay; PLAY AGAIN resets to `idle`

`render()` calls `renderTimeline()` + `renderPlayers()` + `updateUI()` on every state change.

## Score and multi-player state

`GamePlayers` (in `score.py`) lives on `app.state.players`. Each `Player` has a `GameScore` and a `GameWildcard`. The win threshold is `game.winScore` in the frontend, initialised from the `#win-score-select` DOM value (default 10, configurable via the CONFIG panel before the game starts). The backend has no win threshold — it only tracks per-player scores. Reference card counts as 1 point on START; each correct REVEAL adds 1. Wrong placements do not score.

After a correct reveal the current player's turn doesn't end immediately — `game.awaitingNextTurn` blocks NEW SONG and shows NEXT TURN instead, giving the player time to claim +1 WILDCARD first. Wrong reveals show a popup; its NEXT TURN button advances the turn.

Reporting (REPORT SONG, after a right or wrong card) opens a three-step dialog (`REPORT_STEP`: choose → confirm → done) driven by `game.report` and `renderReport()`. A successful report discards the card, takes back its point if it had scored, and lets the same player draw again.

**Events** (2+ players): exactly one after every full round, when the turn returns to the first player. `advanceTurn()` tries the types enabled in CONFIG in random order until one has a song, otherwise plays a normal turn; `game.eventDue` keeps the event for the next NEW SONG if drawing fails.

**Lightning rounds** (2+ players, `game.lightningEnabled`, set in CONFIG): see **Events** for when they start. State lives in `game.lightning` (`null` when closed; `LIGHTNING_STEP`: intro → guess → result) and its track is kept out of `game.currentTrack`. The highest guess that is not after the real year wins (`lightningWinnerPosition()`); if every guess is later, nobody scores. The point and card are given on CONTINUE, not at reveal, so reporting the song never takes a point back; a report starts a new round without a roll. The winner may not be the current player, hence `player_index` on `/api/score/add`.

**Soundtrack rounds** (`game.soundtrackEnabled`): state in `game.soundtrack` (`LISTEN_STEP`: intro → listen → result). Players answer out loud; the winner or Nobody is picked with radio pills after the cover is revealed. `closeRound()` is shared with lightning (score, card by year, win check, next song). If no soundtrack song can be fetched, a normal turn is played.

**Classical music rounds** (`game.classicalEnabled`): state in `game.classical`, same steps as soundtrack rounds. One player, drawn from a shuffled bag so nobody repeats until all have been picked, names the composer; GOT IT / MISSED closes the round.

**Event playlists** (`Settings.soundtrack_playlist_id` / `classical_playlist_id`, env `SOUNDTRACK_PLAYLIST_ID` / `CLASSICAL_PLAYLIST_ID`; both in `Settings.event_playlist_ids`): event songs are identified by their playlist, not by genre. `GET /api/song` leaves them out unless that empties the pool. `release_year` is the launch year of the original film/series/game, or the year a piece was composed or premiered, set in `reported_songs.sql`; `media_title` (same script, blocks above the first `-- song:` entry) is the answer shown at the reveal: film/series/game if the album name isn't clear, or the composer. The ETL exempts these songs from the compilation filter and only merges them with copies from the same playlist.

## Frontend structure (script.js)

- `PHASE` and `PLAY` are frozen constant objects at the top; use `PHASE.PLACING` etc., never string literals.
- `api` object consolidates all `fetch` calls via `_get`/`_post` helpers that parse errors and throw.
- `game` object holds all mutable state: `players[]`, `currentPlayerIndex`, `phase`, `winScore`, `awaitingNextTurn`; `render()` is the single re-render entry point.
- `currentPlayer()` returns `game.players[game.currentPlayerIndex]`.
- `syncPlayersFromResponse(data)` syncs backend `PlayersResponse` (scores, wildcards, current index) into `game.players[]` without touching frontend-only fields (timeline, colorPool).
- `attachDragHandlers(el)` is a shared helper — call it for any draggable card element.
- `game.winScore` is read from `#win-score-select` on page load and updated by its `change` listener.
- Each player has their own `timeline` array and `colorPool` (assigned colors for placed cards).

## Frontend drag-and-drop

- Staging card is draggable only in `placing` phase.
- In `placed` phase the pending card inside the timeline is also draggable (re-placement before REVEAL).
- Drop zones appear between all timeline cards in `placing` phase, and at all positions *except* the pending card's current slot in `placed` phase.

## Environment

Copy `.config/.env.example` to `.config/.env`:
```
SPOTIPY_CLIENT_ID=
SPOTIPY_CLIENT_SECRET=
SPOTIPY_REDIRECT_URI=http://127.0.0.1:8888/callback
PLAYLIST_ID=
DUCKDB_FILEPATH=data/vinylvault.duckdb   # optional, overrides default path
PLAYLIST_CSV_FILEPATH=data/playlists.csv  # optional, overrides default path
SOUNDTRACK_PLAYLIST_ID=                   # optional, playlist used for soundtrack rounds
CLASSICAL_PLAYLIST_ID=                    # optional, playlist used for classical music rounds
```

## Agent routing

Route all changes and actions to the appropriate specialized agent based on the area of the codebase:

| Area | Agent |
|------|-------|
| `src/backend/` or any backend/API/game-state change | `backend-architect` |
| `src/frontend/` or any HTML/CSS/JS/UI change | `frontend-developer` |
| `src/etl/`, `src/analytics/`, DuckDB schema, or any ETL/database change | `data-pipeline-engineer` |

Always delegate to the relevant agent rather than implementing these changes inline.

## Code standards

- **Dependencies:** always `uv add <package>`, never `pip install`.
- **Docstrings:** Google style; one-liners are fine for simple functions.
- **Ruff lint rules:** E, F, I, D (pydocstyle with Google convention).

## Commits

Use the `/commit` skill to automate this: it runs `make pre-commit`, analyzes staged changes, and creates a properly formatted conventional commit.

Use the `/update-playlist <playlist>` skill to sync a playlist and correct its years, titles and event answers. Never edit `reported_songs.sql` by hand.

Use the `/document-api` skill to regenerate `docs/api.md` and sync the README API table whenever routes or models change.
