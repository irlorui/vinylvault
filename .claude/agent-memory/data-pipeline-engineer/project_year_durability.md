---
name: project-year-durability
description: ETL upsert overwrites reviewed years unless reported_songs.sql has the entry; MusicBrainz often refuses requests
metadata:
  type: project
---

A year survives a sync only if `reported_songs.sql` holds it: the upsert rewrites `name` and `release_year` from Spotify, even for `status='reviewed'` rows. `update_playlist apply` (src/etl/playlist_update.py) adds missing entries for reviewed songs of the synced playlist; plain `make etl` does not.

**Why:** hand-reviewed years can silently revert.

**How to apply:** treat the script, not the DB, as the durable record of corrections.

MusicBrainz observed 2026-12-29: global 503 with `retry-after: 1`, about 80% of requests refused at times. Retrying and resuming are required; "not checked" must never be read as "no result".
