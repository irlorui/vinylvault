---
name: etl-deletion-pattern
description: songs_to_delete.csv is hard-deleted from DB at the end of every ETL run via _delete_songs_from_csv
metadata:
  type: project
---

After every ETL run, `_delete_songs_from_csv(db, csv_path)` is called unconditionally (even when no new tracks were upserted). It reads the `track_uri` column from `data/songs_to_delete.csv` and calls `delete_track()` for each entry.

**Why:** Provides a simple, operator-managed denylist: drop track URIs into the CSV and they will be purged on the next ETL run without touching the codebase. The file not existing is silently skipped.

**How to apply:** When adding new ETL callers, always pass `songs_to_delete_csv=Path(get_settings().songs_to_delete_csv_filepath)` to `run_etl`. The path comes from `Settings.songs_to_delete_csv_filepath` (default `data/songs_to_delete.csv`).

See: `src/etl/pipeline.py` (`_delete_songs_from_csv`), `src/analytics/queries.py` (`delete_track`), `src/backend/config.py` (`songs_to_delete_csv_filepath` field).
