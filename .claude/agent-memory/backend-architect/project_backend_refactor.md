---
name: project-backend-refactor
description: Key architectural findings and decisions from the backend code review of src/backend/
metadata:
  type: project
---

Completed a backend code review and refactor of `src/backend/` (config.py, models.py, score.py, spotify.py, main.py).

**Why:** Ongoing code quality pass; no behavior changes, backward-compatible API surface.

**Decisions and findings:**

- `fetch_all_tracks` and (later confirmed) `get_playlist_name` in spotify.py were dead code — removed. Game loads tracks from DuckDB at startup, not Spotify directly. Only `fetch_all_tracks_enriched` is live (used by ETL).
- `fetch_all_tracks_enriched` and `get_playlist_name` live in `src/backend/spotify.py` but are ETL-domain functions imported by `src/etl/pipeline.py`. This is an inverted dependency (ETL imports from backend). The clean fix would be to move them to `src/etl/fetcher.py`, but was deferred because the constraint was to not touch ETL.
- `_CURRENT_YEAR` was a module-level constant frozen at process start — replaced with `datetime.now(timezone.utc).year` computed per-request in `get_reference_year`.
- `play_song` was building a `set` from all tracks on every playback call (O(n)); replaced with `any()` for early-exit membership test.
- `GameFilterRequest` used bare `[]` as default for list fields; changed to `Field(default_factory=list)` for clarity (Pydantic v2 copies on instantiation either way, but this is idiomatic).
- `_spotify_op` guarded `e.http_status` with `getattr(..., None)` to avoid AttributeError on edge-case SpotifyException variants.
- `batch` variable in `fetch_all_tracks_enriched` was assigned but never used — removed (F841).

**How to apply:** When reviewing future backend changes, flag the ETL-imports-backend coupling as a known tech debt. Don't add new module-level constants for time-varying values.
