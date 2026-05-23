"""Pydantic response models for the VinylVault API."""

from pydantic import BaseModel, Field, field_validator


class TrackResponse(BaseModel):
    """API response model for a Spotify track."""

    track_id: str
    name: str
    artist: str
    album: str
    year: str  # Spotify returns "YYYY-MM-DD"; we slice to 4 chars in get_random_track


class ReferenceYearResponse(BaseModel):
    """A randomly selected anchor year for the game timeline."""

    year: int


class DeviceResponse(BaseModel):
    """A Spotify playback device."""

    device_id: str
    name: str
    is_active: bool


class PlayerState(BaseModel):
    """Score and wildcard state for one player."""

    name: str
    score: int
    wildcards: int


class PlayersResponse(BaseModel):
    """Full multi-player state returned by all player-mutating routes."""

    players: list[PlayerState]
    current_player_index: int


class PlaylistInfo(BaseModel):
    """A configured Spotify playlist available for the game."""

    playlist_id: str
    name: str


class GameFilterRequest(BaseModel):
    """Request body for POST /api/game/filter."""

    genres: list[str] = Field(default_factory=list)
    year_from: int | None = None
    year_to: int | None = None
    playlist_ids: list[str] = Field(default_factory=list)


class InitPlayersRequest(BaseModel):
    """Request body for POST /api/players/init."""

    names: list[str]

    @field_validator("names")
    @classmethod
    def validate_player_count(cls, v: list[str]) -> list[str]:
        """Enforce 1–4 non-empty players."""
        if not 1 <= len(v) <= 4:
            raise ValueError("Player count must be between 1 and 4.")
        v = [name.strip() for name in v]
        if any(not name for name in v):
            raise ValueError("Player names must not be empty.")
        return v
