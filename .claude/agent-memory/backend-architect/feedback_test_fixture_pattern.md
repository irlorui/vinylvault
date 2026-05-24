---
name: feedback-test-fixture-pattern
description: How the client fixture in conftest.py must be structured after the DuckDB lifespan refactor
metadata:
  type: feedback
---

The `client` fixture in `tests/conftest.py` must patch the full DuckDB lifespan, not just Spotify. Since `main.py` lifespan calls `get_db_client`, `get_db_playlists`, `get_playlist_tracks_for_game`, `db_row_to_game_track`, and `close_db_client`, all six must be patched for `TestClient(app)` to start without a real database.

The `db_row_to_game_track` mock uses `side_effect=lambda row: {...}` (not `return_value`) because it is called once per track row during lifespan.

`_SAMPLE_DB_ROWS` in conftest uses the DB-row format (`track_id`, `release_year`, `artists: list[str]`), not the game-track format (`id`, `album.release_date`, `artists: [{name}]`). The lambda in the fixture does the conversion that `db_row_to_game_track` would normally do in production.

**Why:** The lifespan was refactored to load tracks from DuckDB (not Spotify) at startup. Any fixture that does not patch the DuckDB layer will raise `AttributeError` on the old `fetch_all_tracks` / `get_playlist_name` patches, and any inline `TestClient(app)` test must replicate the same six patches.

**How to apply:** When writing inline `TestClient(app)` tests (outside the `client` fixture), replicate all six patches. When adding new lifespan state, update the `client` fixture accordingly. See `tests/conftest.py` for the canonical patch list.
