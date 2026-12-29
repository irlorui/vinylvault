# ETL Pipeline

VinylVault's ETL pipeline fetches track and artist metadata from the Spotify API and stores it in a local DuckDB database (`data/vinylvault.duckdb`). The backend loads all game data from DuckDB at startup — Spotipy is used only for playback, not track retrieval.

---

## Running the pipeline

### Via make

```bash
make etl              # run ETL using data/playlists.csv
make migrate          # apply DB migrations and reported songs only (no playlist fetch)
```

### Via CLI

```bash
uv run python -m src.cli.run_etl [playlist_uri ...]
```

Playlist identifiers are accepted in any Spotify format:

```bash
# Bare ID
uv run python -m src.cli.run_etl 37i9dQZF1DXcBWIGoYBM5M

# URI
uv run python -m src.cli.run_etl spotify:playlist:37i9dQZF1DXcBWIGoYBM5M

# Share URL
uv run python -m src.cli.run_etl https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M
```

When no arguments are given, the CLI reads from `data/playlists.csv` (see [CSV format](#csv-format)).

**Flags**

| Flag | Description |
|------|-------------|
| `--migrate` | Apply DB migrations and `reported_songs.sql` only; skip all playlist processing |
| `--force` | Sync even if no songs were added since the last run, for example after removing songs from a playlist |
| `--csv PATH` | Use a different CSV file (default: `data/playlists.csv`) |

### Via HTTP API

`POST /api/etl/run` triggers the pipeline as a background task and returns `202 Accepted` immediately. Poll `GET /api/etl/status` to track progress. See [API Reference](api.md#post-apietlrun) for the full contract.

### Updating and correcting one playlist

In Claude Code, `/update-playlist <playlist>` syncs a playlist and corrects its years, song titles and event answers. You approve all changes in one table before anything is written. It uses these commands, which also work on their own. Stop the server first, because it locks the database:

```bash
uv run python -m src.cli.update_playlist check <playlist> --limit 50
uv run python -m src.cli.update_playlist apply data/updates/<playlist_id>.json
```

- **`check`** compares the live playlist with the database and looks up every song that isn't `reviewed` on MusicBrainz, by ISRC and by title and artist. A year is *sure* only if both agree. The result goes to a JSON file; the database isn't changed. Run it again to resume.
- **`apply`** makes a backup, writes the entries marked `"decision": "accept"` to `reported_songs.sql`, syncs the playlist and verifies the result. If anything fails, it restores the backup.
- **`measure`** compares the lookups with years you've already corrected, to see how reliable they are.
- Use `--db dev` for the dev database. `--copy-from data/exe` also copies the playlist's earlier corrections.
- `MUSICBRAINZ_CONTACT` in `.config/.env` is optional: MusicBrainz asks apps for a contact address. Nothing is sent if it's blank.

---

## CSV format

`data/playlists.csv` must have a `playlist_id` column. Additional columns are ignored.

```csv
playlist_id,label
37i9dQZF1DXcBWIGoYBM5M,Today's Top Hits
spotify:playlist:3cEYpjA9oz9GiPac4AsH4n,Rock Classics
```

---

## Pipeline phases

For each playlist the pipeline runs the following phases in order:

```
1. Skip check   →   2. Fetch   →   3. Upsert playlists
                                          ↓
                              4. Enrich genres (all playlists batched)
                                          ↓
                              5. Transform + upsert tracks
                                          ↓
                              6. Populate tracks_artists
                                          ↓
                              7. Replace playlist_tracks
                                          ↓
                              8. Delete songs_to_delete.csv entries
                                          ↓
                              9. Apply reported_songs.sql
                                          ↓
                             10. Remove duplicate songs
```

### 1. Skip check

Before fetching a playlist, the pipeline queries `metadata.etl_log` for the most recent successful run (`status = 'done'`). If the watermark (`last_track_added_at`) is ≥ the current playlist's most recent `added_at` timestamp, the playlist is skipped — no API calls are made for track metadata.

### 2. Fetch (`src/etl/pipeline.py` → `fetch_all_tracks_enriched`)

Paginates through the Spotify playlist API (100 tracks/page) collecting:
- Track ID, name, URI
- Album ID, name, release date and cover images
- Artist IDs and names
- `added_at` timestamp (used for watermarking)

### 3. Upsert playlists

Upserts one row into `raw.playlists` (keyed on `playlist_uri`) and logs a row to `metadata.etl_log` with the run outcome.

### 4. Enrich genres (`src/etl/enricher.py`)

After all playlists are fetched, unique artist IDs are batched into groups of 50 and sent to `sp.artists()`. Artists already cached in `raw.artists` (with their genres) are skipped. Results are written to `raw.artists`, `raw.genres`, and `raw.artists_genres`. Exponential backoff handles Spotify 429 rate-limit responses (up to 3 retries).

### 5. Transform + upsert tracks (`src/etl/transformer.py`)

`transform_tracks` converts raw Spotify dicts to `raw.tracks` rows with two cleaning passes before upserting:

- **Compilation filter** — `_is_compilation_album` checks the album name against a list of patterns (Greatest Hits, Best Of, Éxitos, year ranges like 1982–1994, etc.). Matching tracks are dropped entirely so their incorrect release year (the compilation's year, not the original) never enters the DB.
- **Cross-ID deduplication** — tracks with the same lowercase title and artist set that appear under multiple Spotify IDs (e.g. a reissue) are merged, keeping the earliest release year.

**Event playlists:** songs in the playlists set by `SOUNDTRACK_PLAYLIST_ID` (soundtrack rounds) and `CLASSICAL_PLAYLIST_ID` (Distinguished gentlemen) are treated differently. They skip the compilation filter, and are only merged with copies from the same event playlist (here and in step 10), because their year is that of the film, series, game or composition and their cover is part of the answer. Their years are corrected in `reported_songs.sql`.

The URL of the largest album cover is stored in `album_image_url`.

Artists and genres are stored in separate linking tables, not in the tracks table.

### 6. Populate tracks_artists

Resolves integer PKs for all tracks and artists, then bulk-inserts into `raw.tracks_artists` using `ON CONFLICT DO NOTHING`.

### 7. Replace playlist_tracks

For each playlist, deletes existing `raw.playlist_tracks` rows and re-inserts them with the current track order (position index). Deduplicates tracks that appear multiple times in the same playlist (first occurrence wins).

### 8. Delete `songs_to_delete.csv` entries (`src/etl/pipeline.py`)

After all tracks are upserted, `_delete_songs_from_csv` reads `data/songs_to_delete.csv` (or the path configured via `SONGS_TO_DELETE_CSV_FILEPATH`). For each track URI listed in the `track_uri` column, it calls `delete_track()` from `src/analytics/queries.py` to hard-delete the row from DuckDB. This step runs unconditionally on every ETL run and silently skips if the file is missing or the column is absent.

This provides a lightweight curation workflow: add unwanted track URIs to `data/songs_to_delete.csv` and they'll be permanently removed from the DB on the next ETL run.

### 9. Apply reported songs (`src/etl/reported_songs.py`)

When a player reports a song, the change is applied to DuckDB immediately and recorded in `reported_songs.sql`. The ETL replays that script after the upsert and deletion steps, because the upsert in step 5 would otherwise restore Spotify's year or re-insert a deleted song.

- **Location:** the same folder as the database in use (`data/exe/` or `data/dev/`). It is created on the first report and gitignored, so every developer has their own.
- **One entry per song:** reporting a song again replaces its entry.
- **One transaction:** if any statement fails, none are applied and the ETL run ends with status `error`. Don't add `BEGIN`, `COMMIT` or `ROLLBACK` to the script; it is rejected if you do.
- **Always runs:** also when every playlist was skipped, and on `make migrate`. A missing file is ignored.

```sql
-- song: 7CHi4DtfK4heMlQaudCuHK | correct | 2026-12-25 | Suspicious Minds — Elvis Presley
UPDATE raw.tracks SET release_year = 1969, status = 'reviewed' WHERE track_uri = '7CHi4DtfK4heMlQaudCuHK';
```

| Action | Statements |
|--------|------------|
| `correct` | `UPDATE` of `release_year`, with `status = 'reviewed'` |
| `review` | `UPDATE` with `status = 'in_review'` |
| `delete` | `DELETE` from `raw.tracks_artists`, `raw.playlist_tracks` and `raw.tracks` |

**Event answers:** the script can also set `media_title`, the answer shown at an event's reveal: the film, series or game when the album name doesn't say it, or the composer of a classical piece. Keep these statements above the first `-- song:` entry, so that reporting a song doesn't overwrite them.

**Reviewing a song that was reported for later:** stop the server, then edit the song's entry in the script. Set `status = 'reviewed'`, and add `release_year = <year>` if the year was wrong. Run `make migrate` (or `make dev-migrate`) and start the server again. Changing the status only in the database doesn't last, because the next ETL run applies the script again.

**Undoing a deletion:** removing the entry only stops the song from being deleted again. It returns the next time the ETL fetches a playlist that contains it.

### 10. Remove duplicate songs (`src/etl/duplicates.py`)

The deduplication in step 5 only sees the tracks of one run. `remove_duplicate_tracks` removes copies that are already in the database or arrived in different runs. It is the last step, so years corrected by players are the ones compared.

- **Duplicates:** same title (lowercased and trimmed) and exactly the same set of artists, in any order. Songs that share only some artists are kept, as are tracks without artists or with a blank title.
- **Which copy stays:** the earliest `release_year` (an unknown year counts as latest). On a tie, the lowest `raw.tracks.id`.
- **In review:** tracks with `status = 'in_review'` are ignored: never removed and never used as the copy to keep.
- **Playlists:** links to a removed copy are moved to the kept one, keeping the position. If the playlist already has the kept copy, the extra link is dropped.
- **One transaction:** if anything fails, nothing is removed and the ETL run ends with status `error`.
- **Always runs:** also when every playlist was skipped. `make migrate` does not run it.

Each removal is logged at `INFO` level. A removed copy can be inserted again when a playlist containing it is fetched; the same run removes it again.

---

## Database schema

The database lives at `data/vinylvault.duckdb`. Migrations are in `src/etl/migrations/` and run automatically when the server starts and at the start of each ETL run (or on `make migrate`).

### `raw` schema

#### `raw.playlists`

| Column | Type | Notes |
|--------|------|-------|
| `id` | `INTEGER` | Auto-increment PK |
| `playlist_uri` | `VARCHAR` | Spotify playlist ID — UNIQUE |
| `name` | `VARCHAR` | Display name |
| `etl_run_at` | `TIMESTAMP` | When the last ETL run started |

#### `raw.tracks`

| Column | Type | Notes |
|--------|------|-------|
| `id` | `INTEGER` | Auto-increment PK |
| `track_uri` | `VARCHAR` | Spotify track ID — UNIQUE |
| `name` | `VARCHAR` | Track title |
| `release_year` | `INTEGER` | Extracted from album release date |
| `album_name` | `VARCHAR` | Album title |
| `album_id` | `VARCHAR` | Spotify album ID |
| `inserted_at` | `TIMESTAMP` | First inserted |
| `updated_at` | `TIMESTAMP` | Last upserted |
| `status` | `VARCHAR` | NULL = active; `'in_review'` = reported by player (excluded from games); `'reviewed'` = year corrected or cleared (eligible for games) |
| `album_image_url` | `VARCHAR` | Largest album cover on Spotify; NULL until the song's playlist is fetched again |
| `media_title` | `VARCHAR` | Answer shown at an event's reveal: film, series or game (only when the album name doesn't say it), or composer. Set by `reported_songs.sql`, never by the upsert |

#### `raw.artists`

| Column | Type | Notes |
|--------|------|-------|
| `id` | `INTEGER` | Auto-increment PK |
| `artist_uri` | `VARCHAR` | Spotify artist ID — UNIQUE |
| `name` | `VARCHAR` | Artist display name |
| `fetched_at` | `TIMESTAMP` | When genres were last fetched |

#### `raw.genres`

| Column | Type | Notes |
|--------|------|-------|
| `id` | `INTEGER` | Auto-increment PK |
| `name` | `VARCHAR` | Genre name — UNIQUE |

#### `raw.playlist_tracks` (linking)

| Column | Type | Notes |
|--------|------|-------|
| `playlist_id` | `INTEGER` | FK → `raw.playlists.id` |
| `track_id` | `INTEGER` | FK → `raw.tracks.id` |
| `position` | `INTEGER` | 0-based order within the playlist |

PK: `(playlist_id, track_id)`

#### `raw.tracks_artists` (linking)

| Column | Type | Notes |
|--------|------|-------|
| `track_id` | `INTEGER` | FK → `raw.tracks.id` |
| `artist_id` | `INTEGER` | FK → `raw.artists.id` |

PK: `(track_id, artist_id)`

#### `raw.artists_genres` (linking)

| Column | Type | Notes |
|--------|------|-------|
| `artist_id` | `INTEGER` | FK → `raw.artists.id` |
| `genre_id` | `INTEGER` | FK → `raw.genres.id` |

PK: `(artist_id, genre_id)`

---

### `metadata` schema

#### `metadata.etl_log`

One row per playlist per ETL run.

| Column | Type | Notes |
|--------|------|-------|
| `id` | `INTEGER` | Auto-increment PK |
| `playlist_id` | `VARCHAR` | Spotify playlist ID |
| `status` | `VARCHAR` | `'done'` or `'error'` |
| `tracks_processed` | `INTEGER` | Tracks fetched for this playlist |
| `error` | `VARCHAR` | Error message if status is `'error'` |
| `started_at` | `TIMESTAMPTZ` | Run start time (UTC) |
| `finished_at` | `TIMESTAMPTZ` | Run end time (UTC) |
| `last_track_added_at` | `TIMESTAMP` | Max `added_at` across all tracks (watermark) |

---

## Source files

| File | Responsibility |
|------|---------------|
| `src/cli/run_etl.py` | CLI entry point (`python -m src.cli.run_etl`) |
| `src/etl/pipeline.py` | Orchestrator: coordinates all phases, mutates status dict |
| `src/etl/db.py` | `DuckDBClient` wrapper + `get_db_client()` singleton |
| `src/etl/enricher.py` | Genre enrichment: batched `sp.artists()` with DB cache |
| `src/etl/transformer.py` | `transform_tracks` (Spotify dicts → DB rows; filters compilations via `_is_compilation_album`, deduplicates cross-ID), `db_row_to_game_track` (DB row → game format) |
| `src/etl/reported_songs.py` | `record_report` (apply a report and write it to the script), `apply_reported_songs` (replay the script in one transaction) |
| `src/etl/duplicates.py` | `remove_duplicate_tracks` (delete songs stored under several track IDs, moving playlist links) |
| `src/etl/models.py` | `ETLRunRequest` (validates/normalises URIs), `ETLStatusResponse` |
| `src/utils/csv_reader.py` | `read_playlist_ids(path)` — reads `playlist_id` column from CSV |
| `src/etl/migrations/` | SQL scripts applied by `DuckDBClient.run_migrations()` |
