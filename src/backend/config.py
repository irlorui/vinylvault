"""Load environment configuration for Spotify credentials."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Spotify and app configuration loaded from .config/.env."""

    model_config = SettingsConfigDict(
        env_file=".config/.env", env_file_encoding="utf-8", extra="ignore"
    )

    spotipy_client_id: str = Field(default="client")
    spotipy_client_secret: str = Field(default="secret")
    spotipy_redirect_uri: str = Field(default="http://127.0.0.1:8888/callback")
    playlist_ids: str = Field(default="playlist_id")
    soundtrack_playlist_id: str = Field(default="3rD5wcBP4rge7A7jw8wi7f")
    classical_playlist_id: str = Field(default="0TkwxFt53lL4SqyNEjnslX")
    cache_path: str = ".config/.cache"
    # Optional address sent to MusicBrainz in the User-Agent
    musicbrainz_contact: str = ""
    duckdb_filepath: str = Field(default="data/exe/vinylvault.duckdb")
    playlist_csv_filepath: str = Field(default="data/exe/playlists.csv")
    songs_to_delete_csv_filepath: str = Field(default="data/songs_to_delete.csv")

    @property
    def reported_songs_sql_path(self) -> Path:
        """Path of the reported-songs script, kept next to the database in use."""
        return Path(self.duckdb_filepath).with_name("reported_songs.sql")

    @property
    def is_dev(self) -> bool:
        """True when the database in use is in a folder named ``dev``."""
        return Path(self.duckdb_filepath).parent.name == "dev"

    @property
    def event_playlist_ids(self) -> list[str]:
        """Playlists whose songs are kept for events, without blank settings."""
        ids = (self.soundtrack_playlist_id, self.classical_playlist_id)
        return [playlist_id for playlist_id in ids if playlist_id]

    def playlist_id_list(self) -> list[str]:
        """Return playlist IDs as a list, split from the comma-separated string."""
        return [p.strip() for p in self.playlist_ids.split(",") if p.strip()]


@lru_cache
def get_settings() -> Settings:
    """Get application settings."""
    return Settings()
