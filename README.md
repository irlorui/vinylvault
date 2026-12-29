# 🎼🎸 VinylVault

A party game for music nerds!

Listen to a random track from your Spotify playlist and place it in the right spot on a growing timeline — no peeking at the year!

Built with **FastAPI** + **spotipy** on the backend and plain HTML/CSS/JS on the frontend.

![VinylVault Placing a card](docs/images/place_card.png)

---

## 🛠️ Setup

### 1. Configurate your Spotify app

To run Vinyl Vault you need to set up an app in [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard). This is completely free but requires a Spotify Premium account.

Full How-to guide is available at [How to Setup a Spotify App](docs/how_to_setup_spotify_app.md).

> **Note:** playback requires Spotify Premium and an active device (desktop app, phone, etc.).

> ⚠️ VinylVault uses each track's album release year, not the song's original release year.  **Avoid playlists that include compilation albums.** For further details on this regard, see [How to Play](docs/how_to_play_vinylvault.md).

### 2. Install dependencies

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) installed.

```bash
make setup
```

### 3. Run the app

```bash
make run
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in your browser. On first run, Spotify will open a browser tab asking you to authorise the app — follow the prompt and you're good to go.

> **Note:** Remember to be logged-in either in Web browser or Spotify Desktop in at least one of your devices.

---

## 🎮 How to play

1. Click **CONFIG** - customise the game with the device to use, the target points to win and the player names.
2. Click **CATALOG** - customise the song catalog to use filtering by genres, years and playlists.
3. Click **START** — a random reference year is placed on your timeline as the anchor card.
4. Click **NEW SONG** — a face-down card appears. Listen to the track and drag the card to where you think it belongs in the timeline.
5. Click **REVEAL** — if your placement is chronologically correct the card stays; if not, it disappears.
6. Reach the **Points to win** target (default: 10) (including the reference) and you win! 🏆

Full rules and a game-flow diagram are in [How to Play](docs/how_to_play_vinylvault.md).

---

## 🏗️ Architecture

```
src/
  backend/
    config.py      # loads .config/.env credentials
    models.py      # Pydantic response models (TrackResponse, PlayerState, PlayersResponse, …)
    score.py       # GameScore, GameWildcard, Player, and GamePlayers classes
    spotify.py     # spotipy client, get_random_track, play/pause/resume
    main.py        # FastAPI app + static file serving; loads tracks from DuckDB at startup
  etl/
    pipeline.py    # ETL orchestrator: fetch → enrich → transform → upsert → delete → replay reports → remove duplicates
    reported_songs.py # records player reports in reported_songs.sql and replays them
    duplicates.py  # removes songs with the same title and artists, keeping the earliest year
    musicbrainz.py # MusicBrainz client, used to check release years
    playlist_update.py # compares a playlist with MusicBrainz and writes the approved corrections
    db.py          # DuckDBClient wrapper + migrations runner
    enricher.py    # genre enrichment via batched sp.artists() calls
    transformer.py # Spotify dicts → DB rows and DB rows → game format
    models.py      # ETLRunRequest, ETLStatusResponse
    migrations/    # SQL scripts for raw.* and metadata.* schemas
  analytics/
    queries.py     # DuckDB query functions (tracks, stats, playlists)
    routes.py      # GET /api/analytics/* endpoints
  cli/
    run_etl.py     # CLI runner: python -m src.cli.run_etl
    update_playlist.py # check and correct one playlist: python -m src.cli.update_playlist
  frontend/
    index.html / script.js / styles.css    # main game UI, served at "/" by StaticFiles
    catalog.html                           # Song Catalog page with charts and multi-filter support
    env-badge.js                           # DEV badge in the header, for both pages
    assets/vinyl-mark.svg                  # shared SVG asset
data/
  exe/
    vinylvault.duckdb  # production DuckDB database (gitignored)
    playlists.csv      # playlist IDs used by make etl / make migrate
    reported_songs.sql # songs reported by players, replayed by the ETL (gitignored)
  dev/
    vinylvault.duckdb  # dev DuckDB database (gitignored)
    playlists.csv      # playlist IDs used by make dev-etl / make dev-migrate
    reported_songs.sql # same, for the dev database (gitignored)
docs/              # documentation
```

### ETL pipeline

Full reference in [ETL documentation](docs/etl.md):

Tracks are loaded from Spotify into DuckDB via the ETL pipeline. Run `make etl` (or `POST /api/etl/run`) to add songs to the catalog before starting the game. Subsequent runs skip playlists with no new tracks.

VinylVault also accepts the full URL or the Spotify URI (`spotify:playlist:AAAABBBCCC12345`) as ETL input when adding new playlist to the song catalog via the app.

> **Avoid compilation albums.** Compilations use the compilation's release year rather than each song's original release year, which makes the game unfair.


### API endpoints

Full reference in [API documentation](docs/api.md):

---

## 🧑‍💻 Development environment

VinylVault keeps two separate DuckDB databases so you can experiment without touching the production catalog:

| Environment | DB path | Commands |
|-------------|---------|---------|
| **exe** (production) | `data/exe/vinylvault.duckdb` | `make run` · `make etl` · `make migrate` |
| **dev** | `data/dev/vinylvault.duckdb` | `make dev-run` · `make dev-etl` · `make dev-migrate` |

The `dev-*` targets set `DUCKDB_FILEPATH` and `PLAYLIST_CSV_FILEPATH` inline, which pydantic-settings picks up with higher priority than the `.env` file — no code changes or env file swapping needed.

**Typical dev workflow:**

```bash
# 1. Populate the dev DB from data/dev/playlists.csv (a smaller/test playlist set)
make dev-migrate   # create schema in dev DB
make dev-etl       # fetch and enrich tracks into dev DB

# 2. Run the app against the dev DB
make dev-run
```

The page header shows a **DEV** badge whenever the database in use is in `data/dev/`, including when `.config/.env` points there and you use `make run`.

The exe and dev databases are independent — ETL runs on one never affect the other.

---

## 🤖 AI Disclosure

This project was built with the assistance of AI tools, including [Claude Code](https://claude.ai/code) (Anthropic). AI was used to help write, review, and refactor code throughout development.

---

## 🧑‍💻 Contributing

### Before you push

Run the full pre-commit suite and make sure everything passes:

```bash
make pre-commit   # pre-commit hooks + ruff lint + ruff format check
make ruff-format  # auto-format code (run this if format check fails)
```

### Commit messages

This project uses [Conventional Commits](https://www.conventionalcommits.org/) and [Semantic Release](https://semantic-release.gitbook.io/) to automate versioning and changelogs. Your commit message type determines the next version number — use the right type:

| Type | When to use | Version bump |
|------|-------------|--------------|
| `feat` | New feature visible to users | minor (`1.1.0`) |
| `fix` | Bug fix | patch (`1.0.1`) |
| `feat!` / `fix!` | Breaking change (add `!` or `BREAKING CHANGE:` footer) | major (`2.0.0`) |
| `docs` | Documentation only | none |
| `refactor` | Code change with no behaviour change | none |
| `chore` | Tooling, deps, config | none |

**Format:**
```
<type>(<optional scope>): <short description>

[optional body]

[optional footer]
```

**Examples:**
```
feat(api): add /api/devices endpoint for Spotify device selection

fix(frontend): prevent score pips from showing in idle phase

docs: add Spotify app setup guide to docs/

feat!: require device selection before starting game

BREAKING CHANGE: /api/play now returns 503 if no device is pinned
```

### Opening a pull request

1. Create a branch from `main` with a descriptive release name `release/v{semantic_release_version}`:
   ```bash
   git checkout -b feat/my-release-branch
   ```
2. Make your changes, run `make pre-commit`, and commit using the format above.
3. Push your branch and open a PR against `main`.
4. Wait for a review before merging. At least one approval is required. Address any comments and push additional commits to the same branch (do not force-push after review starts).
5. Merge via **Squash and merge** to keep the history clean.
