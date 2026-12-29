# Changelog

All notable changes to VinylVault are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

---

## [1.5.0] — 2026-12-30

### Added
- With 2 or more players, one event takes place after every full round, picked at random from lightning rounds, soundtrack rounds and classical music rounds. Each can be turned off in CONFIG
- Soundtrack rounds — players name the film, series or game a song is from. One try each; the first correct answer wins the point and the card, and the album cover reveals the answer
- Classical music rounds — one randomly picked player names the composer of a classical piece to win the point and the card
- `GET /api/soundtrack/song` and `GET /api/classical/song` — random song from the playlists set with `SOUNDTRACK_PLAYLIST_ID` and `CLASSICAL_PLAYLIST_ID`
- The ETL stores the URL of each song's album cover
- `/update-playlist` skill for Claude Code and `src.cli.update_playlist` command — sync one playlist, compare its years with MusicBrainz and web sources, and save the approved corrections in `reported_songs.sql`
- `--force` option in the ETL command, to sync a playlist even if no songs were added since the last run

### Changed
- Lightning, soundtrack and classical music rounds each have their own colour, artwork, title style and entrance animation
- Songs from the soundtrack and classical playlists no longer appear in normal turns or lightning rounds, unless the catalog filter leaves only event songs
- Songs from those playlists are kept by the ETL even if their album looks like a compilation, and are not merged with copies from other playlists
- Songs can be reported with a year from 1600 (was 1900) through the API, and in the game for classical pieces
- Database migrations also run when the server starts
- Lightning rounds are won by the closest guess that is not after the real year, instead of only by an exact guess; nobody scores if every guess is later
- Lightning rounds no longer start by chance after a turn (was 15%) and are no longer limited to the points to win
- Timelines with more than 5 cards line up the second row under the first one, starting from the left, instead of centering it
- The top bar with the logo and the Spotify logo is smaller and sits at the top of the page, leaving more room for the cards
- The START button is the same size as the other buttons on the start screen
- The "Create your timeline" headline on the start screen is smaller

### Fixed
- All cards are now the same size; long titles, artists and albums are cut with "…"

## [1.4.0] — 2026-12-25

### Added
- Lightning rounds for 2 or more players — each turn has a 15% chance of ending in a round where everyone guesses the exact year of one song; an exact guess wins the point and the card. On by default, can be turned off in CONFIG
- REPORT SONG after a right or wrong card — correct the year, delete the song, or flag it for later via `POST /api/songs/{track_uri}/report`; the player gets a new card, and any point scored with the reported one is taken back
- Reports are recorded in `reported_songs.sql` and replayed at the end of every ETL run and on `make migrate`, so corrections and deletions are not undone
- ETL removes duplicate songs (same title and artists) at the end of every run, keeping the earliest year and all playlist links
- ETL deletes the tracks listed in `data/songs_to_delete.csv` after every run
- `POST /api/score/remove` — subtract 1 point from the current player (floored at 1); `POST /api/score/add` accepts an optional `player_index`
- DEV badge on the main and catalog pages when the dev database is in use (`GET /api/environment`)
- HOW TO PLAY button on the start screen, and tooltips on the game buttons
- `scripts/delete_songs.py` — bulk-delete tracks from DuckDB using a CSV

### Changed
- Wrong-card popup is shown for any number of players, with the song's name, artist and year, plus NEXT TURN and REPORT SONG buttons
- Larger logos, text and timeline cards for TV and cast displays; the timeline wraps to two rows after 5 cards
- Up to 100 playlists can be loaded per ETL run

### Fixed
- `make dev-run` now saves imported playlists to `data/dev/playlists.csv` instead of the main CSV
- Retrying after a song fails to load no longer skips a player

---

## [1.3.0] — 2026-05-25

### Added
- Song Catalog page (`catalog.html`) — multi-filter support by genre, year, and playlist with distribution charts; integrates with the game via `POST /api/game/filter` to restrict the song pool to any analytics-derived subset
- ETL pipeline: `POST /api/etl/run` (background task, 202 Accepted), `GET /api/etl/status` polling endpoint, `POST /api/playlists/activate` (load a DB playlist into the game pool without restart), `POST /api/playlists/import` (validate URI, append to CSV, trigger ETL)
- Analytics API router (`/api/analytics/*`): `GET /api/analytics/songs` (paginated and filtered track list), `GET /api/analytics/stats` (year + genre distributions and total count), `GET /api/analytics/playlists`
- `DELETE /api/songs/{track_uri}` and `DELETE /api/playlists/{playlist_uri}` — remove tracks and playlists from DuckDB and all in-memory caches
- Game tracks now loaded from DuckDB at startup using a normalized schema — Spotipy is only used for playback; ETL runs populate the catalog once, subsequent game starts read from disk
- ETL pipeline reads playlist IDs from `data/playlists.csv` by default; skips playlists with no new tracks; adds tqdm progress reporting and ETL log metadata
- Album name exposed in `TrackResponse`
- `DUCKDB_FILEPATH` and `PLAYLIST_CSV_FILEPATH` env vars to override default database and CSV paths
- Separate dev/exe DB environments: `make dev-run`, `make dev-etl`, `make dev-migrate` operate on `data/dev/vinylvault.duckdb` independently of the production database in `data/exe/`
- CATALOG and START buttons disabled until a Spotify device is selected
- Auto-advance after wrong reveal for ≤2 players; genre text search in catalog; vinyl logo doubles as a home link across all pages
- Spotify logo in page header on all pages

### Changed
- `analytics.html` renamed to `catalog.html`
- Spotify logo moved to the page header alongside the vinyl logo/home link

### Fixed
- Genre-less tracks now included in `GET /api/analytics/stats` genre distribution
- Multi-artist tracks display all contributing artists instead of only the first
- Stale-page cache issue resolved; home button removed from game UI

---

## [1.2.1] — 2026-05-11

### Fixed
- Enforce loopback binding (`--host 127.0.0.1`) in `make run` to prevent accidental network exposure of unauthenticated Spotify endpoints
- Validate `track_id` in `POST /api/play/{track_id}` against cached playlist tracks — returns 404 for IDs not in the configured playlists
- Suppress Spotify API error messages from 502 responses to avoid leaking internal API details to clients
- Add `@lru_cache` to `get_settings` to avoid re-reading `.env` on every call
- Reject empty and whitespace-only player names in `POST /api/players/init` (422)
- Guard `get_playlist_name` against `None` result from `sp.playlist()`
- Apply track-validity filter before exclude filter in `get_random_track`; `exclude=set()` now correctly excludes nothing
- Filter empty segments from `?playlists=` query parameter
- Fix skip-duplicate bug: current track ID is excluded when fetching the replacement song so the same track cannot be re-drawn

---

## [1.2.0] — 2026-05-11

### Added
- Multi-player support (1–4 players): each player has an independent timeline, score, and wildcard pool; players take turns in CONFIG order with score chips in the topbar showing `current/target`; NEXT TURN button appears after a correct reveal; wrong-reveal popup for 3+ players announces the next player by name; new routes `POST /api/players/init` and `POST /api/turn/next` manage turn state
- Multi-playlist support: define multiple Spotify playlists via `PLAYLIST_IDS` (comma-separated) in `.config/.env`; tracks are merged into a deduped pool at startup; new `GET /api/playlists` endpoint returns playlist IDs and names; `GET /api/song` accepts an optional `?playlists=` filter; CONFIG panel shows a checkbox per playlist so players can include/exclude playlists before a game
- Playlist warning in docs (README and game_rules.md) about compilation albums and classical music producing incorrect release years, with fix guidance
- GitHub issue templates (bug report and feature request) with Impact & Priority checkboxes and acceptance criteria section

### Changed
- Score and wildcard routes (`/api/score/add`, `/api/wildcard/add`, `/api/wildcard/use`) now return `PlayersResponse` (all players' state + current player index) instead of single-player `ScoreResponse`/`WildcardResponse`
- `PLAYLIST_ID` env var renamed to `PLAYLIST_IDS` (comma-separated list)

### Removed
- `POST /api/score/reset` and `POST /api/wildcard/reset` — superseded by `POST /api/players/init`

### Fixed
- Accessibility improvements: focus rings, `aria-label` and `aria-live` attributes, `role="alert"` on error messages
- Replaced biased `sort(() => Math.random() - 0.5)` card colour shuffle with Fisher-Yates algorithm

## [1.1.0] — 2026-05-11

### Added
- CONFIG panel — win score selector (configurable 4–20) and Spotify device selector, accessible before starting a game
- Player name input — displayed in the topbar throughout the game

### Changed
- Full Vinyl Vault design system: new typography, card colours, topbar redesign, and layout polish
- REVEAL button colour changed to green-lime for clearer visual affordance
- Improved placed-card colours and win screen layout

### Fixed
- Duplicate songs: `GET /api/song` now accepts an `?exclude=` query param; the frontend passes already-placed track IDs so the same song can never repeat in one game
- Removed `won` field from `POST /api/score/add` response (win logic moved entirely to frontend)
- Win score initialisation now reads the CONFIG panel value correctly on game start

---

## [1.0.0] — 2026-05-08

### Added
- **Wildcard / joker mechanic** — players earn wildcards by correctly naming a song's title and artist before REVEAL; wildcards can be spent to skip an unwanted song and draw a fresh one
- `GameWildcard` class (`score.py`) with `add()`, `use()`, and `reset()` methods
- Three new API routes: `POST /api/wildcard/reset`, `/add`, `/use` (returns `WildcardResponse`; `/use` responds 409 when empty)
- Wildcard counter display, SKIP button, and ADD WILDCARD button in the game UI
- Hover tooltips on SKIP, REVEAL, and ADD WILDCARD buttons
- Device selection UI — lists available Spotify devices via `GET /api/devices` and pins one with `PUT /api/device/{device_id}`; START is disabled until a device is chosen
- Full backend test suite with 98% coverage across `test_routes.py`, `test_score.py`, `test_spotify.py`, and `test_models.py`
- `docs/api.md` — full API reference
- `docs/how_to_setup_spotify_app.md` — step-by-step Spotify Developer app setup guide
- `CONTRIBUTING.md` — contributing guide
- Pull request template with test coverage checklist

### Changed
- App configuration now loaded at startup via `pydantic-settings` (`Settings` class + `@lru_cache get_settings()`); settings no longer read per-request

### Fixed
- XSS vulnerability in timeline card rendering — song names and artist values are now set via `textContent` instead of `innerHTML`
- API error responses now consistently propagate Spotify error details to the client

---

## [0.1.0] — 2026-05-07

### Added
- FastAPI backend with Spotify OAuth (`SpotifyOAuth`) and full playlist caching at startup via paginated `fetch_all_tracks`
- `GET /api/reference-year` — random anchor year 1960–present
- `GET /api/song` — random track from cached playlist (`TrackResponse`)
- `POST /api/play/{track_id}`, `POST /api/pause`, `POST /api/resume` — Spotify playback control (Premium required)
- `POST /api/score/reset` and `POST /api/score/add` — score tracking; `GameScore` with `WIN_SCORE = 4`
- Plain HTML/CSS/JS frontend served as static files by the same FastAPI app
- Timeline drag-and-drop — staging card draggable to any gap; re-draggable before REVEAL
- REVEAL — validates placement against neighbours, animates correct (green) and wrong (red shake + fade) outcomes
- Score pip display, full-screen win overlay, and PLAY AGAIN flow
- `_spotify_op` context manager — converts Spotify 403s to `HTTPException(403)`
- Pre-commit hooks with ruff lint/format and conventional commits enforcement
- `Makefile` with `setup`, `run`, `test`, `test-cov`, `pre-commit`, `ruff-format` targets
- `CLAUDE.md` with architecture, API reference, and project skills
