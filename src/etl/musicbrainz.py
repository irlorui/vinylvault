"""First-release years from MusicBrainz, looked up by ISRC and by title."""

import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from http.client import HTTPException

from src.etl.transformer import clean_title

_BASE_URL = "https://musicbrainz.org/ws/2/"
_SITE_URL = "https://musicbrainz.org/"
_USER_AGENT = "playlist-year-check/1.0"
_MIN_INTERVAL = 1.0
_TIMEOUT = 15
_ATTEMPTS = 6
_MAX_WAIT = 60.0
_RETRIED_STATUSES = (429, 500, 502, 503, 504)
_UNOFFICIAL = ("Bootleg", "Pseudo-Release")
_LIVE_RE = re.compile(r"(?i)\b(live|en directo|en vivo)\b")


class NotChecked(Exception):
    """MusicBrainz gave no answer, which is different from finding nothing."""


class TimeUp(NotChecked):
    """The caller's deadline passed before an answer arrived."""


def normalize(text: str) -> str:
    """Casefold and keep only unaccented letters and digits, for comparisons."""
    folded = unicodedata.normalize("NFKD", text.casefold())
    kept = "".join(c for c in folded if c.isalnum())
    return kept or text.casefold().strip()


def _date_year(date: str | None) -> int | None:
    """Return the year of a MusicBrainz date, if it has one."""
    year = (date or "")[:4]
    return int(year) if len(year) == 4 and year.isdigit() else None


def _year(recording: dict) -> int | None:
    """Return the first year a recording was released other than as a bootleg.

    ``first-release-date`` also counts bootlegs. If every listed release of
    that year is one, the earliest other release decides; without any, the
    recording is ignored. The list is capped, so a year none of its releases
    have is trusted.
    """
    year = _date_year(recording.get("first-release-date"))
    releases = [r for r in recording.get("releases") or [] if isinstance(r, dict)]
    same = [r for r in releases if _date_year(r.get("date")) == year]
    if not year or not same or any(r.get("status") not in _UNOFFICIAL for r in same):
        return year
    official = [
        other
        for r in releases
        if r.get("status") not in _UNOFFICIAL and (other := _date_year(r.get("date")))
    ]
    return min(official, default=None)


def _earliest(recordings: list[dict]) -> tuple[int | None, dict | None]:
    """Return the earliest year among recordings and the recording having it."""
    dated = [(year, r) for r in recordings if (year := _year(r))]
    return min(dated, key=lambda pair: pair[0]) if dated else (None, None)


class MusicBrainz:
    """Rate-limited MusicBrainz client (at most one request per second)."""

    def __init__(
        self,
        contact: str = "",
        opener: Callable = urllib.request.urlopen,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Set up the client; opener, sleep and clock are replaced in tests."""
        contact = contact.strip()
        self.user_agent = f"{_USER_AGENT} ( {contact} )" if contact else _USER_AGENT
        self.deadline: float | None = None
        self._opener = opener
        self._sleep = sleep
        self._clock = clock
        self._last: float | None = None

    def isrc_year(self, isrc: str) -> tuple[int | None, str | None]:
        """Return the earliest year of the recordings with an ISRC, and its page.

        Raises:
            NotChecked: If MusicBrainz could not be asked.
        """
        code = urllib.parse.quote(isrc, safe="")
        data = self._get(f"isrc/{code}?fmt=json&inc=releases")
        year, _ = _earliest((data or {}).get("recordings") or [])
        return year, f"{_SITE_URL}isrc/{code}" if year else None

    def search_year(self, title: str, artist: str) -> tuple[int | None, str | None]:
        """Return the earliest year of this artist's song, and its recording page.

        Raises:
            NotChecked: If MusicBrainz could not be asked.
        """
        title = clean_title(title)
        query = f'recording:"{_escape(title)}" AND artist:"{_escape(artist)}"'
        data = self._get(
            "recording?fmt=json&limit=100&query=" + urllib.parse.quote(query)
        )
        wanted_title, wanted_artist = normalize(title), normalize(artist)
        is_live = bool(_LIVE_RE.search(title))
        matches = [
            r
            for r in (data or {}).get("recordings") or []
            if normalize(clean_title(r.get("title") or "")) == wanted_title
            and any(
                normalize(name) == wanted_artist
                for credit in r.get("artist-credit") or []
                if isinstance(credit, dict)
                for name in (
                    credit.get("name"),
                    (credit.get("artist") or {}).get("name"),
                )
                if name
            )
            and (is_live or not _LIVE_RE.search(r.get("disambiguation") or ""))
        ]
        year, recording = _earliest(matches)
        url = f"{_SITE_URL}recording/{recording['id']}" if recording else None
        return year, url

    def _get(self, path: str) -> dict | None:
        """Return the JSON answer, or None for 404, retrying when refused."""
        request = urllib.request.Request(
            _BASE_URL + path, headers={"User-Agent": self.user_agent}
        )
        wait = 0.0
        for attempt in range(1, _ATTEMPTS + 1):
            self._pause(wait)
            try:
                with self._opener(request, timeout=_TIMEOUT) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    return None
                if error.code not in _RETRIED_STATUSES:
                    raise NotChecked(f"HTTP {error.code}") from error
                wait = max(_retry_after(error), float(attempt))
                reason = f"HTTP {error.code}"
            except (OSError, HTTPException, ValueError) as error:
                wait = float(attempt)
                reason = str(error)
        raise NotChecked(reason)

    def _pause(self, wait: float) -> None:
        """Wait for a retry and for the rate limit, within the deadline."""
        now = self._clock()
        if self._last is not None:
            wait = max(wait, self._last + _MIN_INTERVAL - now)
        if self.deadline is not None and now + max(wait, 0) >= self.deadline:
            raise TimeUp("time limit reached")
        if wait > 0:
            self._sleep(wait)
        self._last = self._clock()


def _retry_after(error: urllib.error.HTTPError) -> float:
    """Return the Retry-After header in seconds, or 0 if absent or unreadable."""
    try:
        return min(float(error.headers.get("Retry-After", 0)), _MAX_WAIT)
    except (AttributeError, TypeError, ValueError):
        return 0.0


def _escape(value: str) -> str:
    """Escape a value placed inside a quoted search term."""
    return value.replace("\\", "\\\\").replace('"', '\\"')
