CREATE SEQUENCE IF NOT EXISTS tracks_id_seq;

CREATE TABLE IF NOT EXISTS raw.tracks (
    id           INTEGER DEFAULT nextval('tracks_id_seq') PRIMARY KEY,
    track_uri    VARCHAR NOT NULL UNIQUE,
    name         VARCHAR,
    release_year INTEGER,
    album_name   VARCHAR,
    album_id     VARCHAR,
    inserted_at  TIMESTAMP,
    updated_at   TIMESTAMP
);

-- NULL = active (default), 'in_review' = reported by player, 'reviewed' = cleared and active again
ALTER TABLE raw.tracks ADD COLUMN IF NOT EXISTS status VARCHAR;

-- Largest album cover, shown at an event's reveal
ALTER TABLE raw.tracks ADD COLUMN IF NOT EXISTS album_image_url VARCHAR;

-- The answer shown at an event's reveal: film/series/game for soundtracks (when
-- the album name does not identify it), composer for classical.
-- Set only by reported_songs.sql: the ETL upsert must never write this column.
ALTER TABLE raw.tracks ADD COLUMN IF NOT EXISTS media_title VARCHAR;
