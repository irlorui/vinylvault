"""Pydantic response models for the VinylVault API."""

from datetime import datetime, timezone

from pydantic import BaseModel, Field, StrictInt, field_validator, model_validator
from pydantic_core import PydanticCustomError

from src.etl.reported_songs import ReportAction

_EARLIEST_REPORT_YEAR = 1600  # classical works


class EnvironmentResponse(BaseModel):
    """Which environment the server is running in."""

    is_dev: bool


class TrackResponse(BaseModel):
    """API response model for a Spotify track."""

    track_id: str
    name: str
    artist: str
    album: str
    year: str  # Spotify returns "YYYY-MM-DD"; we slice to 4 chars in get_random_track


class EventSongResponse(TrackResponse):
    """An event round song, with what is shown at the reveal."""

    image_url: str | None  # album cover
    # Answer at the reveal: film/series/game or composer. A soundtrack song has
    # it only when the album name is not enough.
    media_title: str | None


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


class ReportSongRequest(BaseModel):
    """Request body for POST /api/songs/{track_uri}/report."""

    action: ReportAction
    year: StrictInt | None = None

    @field_validator("year", mode="before")
    @classmethod
    def validate_year_type(cls, v: object) -> object:
        """Reject strings, decimals and booleans with a readable message."""
        if v is not None and type(v) is not int:
            raise PydanticCustomError("year_type", "Year must be a whole number.")
        return v

    @model_validator(mode="after")
    def validate_year_for_action(self) -> "ReportSongRequest":
        """Require a year from 1600 to now for ``correct``, and none otherwise."""
        if self.action != "correct":
            if self.year is not None:
                raise PydanticCustomError(
                    "year_not_allowed",
                    "A year can only be sent when correcting a song.",
                )
            return self
        if self.year is None:
            raise PydanticCustomError("year_missing", "Enter the correct year.")
        current_year = datetime.now(timezone.utc).year
        if not _EARLIEST_REPORT_YEAR <= self.year <= current_year:
            raise PydanticCustomError(
                "year_range",
                "Year must be between {earliest} and {latest}.",
                {"earliest": _EARLIEST_REPORT_YEAR, "latest": current_year},
            )
        return self
