"""Tests for the MusicBrainz lookups and title cleaning; no network."""

import io
import json
import urllib.error
import urllib.parse
from email.message import Message

import pytest

from src.etl.musicbrainz import MusicBrainz, NotChecked, TimeUp, normalize
from src.etl.transformer import clean_title


class _Clock:
    """Fake time: sleeping only advances the clock."""

    def __init__(self):
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class _Opener:
    """Replays answers: a dict is a JSON body, an int an HTTP error."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, int):
            headers = Message()
            headers["Retry-After"] = "7"
            raise urllib.error.HTTPError(request.full_url, answer, "x", headers, None)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode())


def _client(*answers, contact=""):
    clock, opener = _Clock(), _Opener(*answers)
    return MusicBrainz(contact, opener, clock.sleep, clock), opener, clock


def _recording(title, artist, date, rid="r", comment=""):
    return {
        "id": rid,
        "title": title,
        "first-release-date": date,
        "disambiguation": comment,
        "artist-credit": [{"name": artist, "artist": {"name": artist}}],
    }


def test_isrc_returns_the_earliest_year():
    """Undated recordings are ignored; a 404 means no result."""
    client, opener, _ = _client(
        {"recordings": [{"first-release-date": "1990-01-01"}, {}, _r("1982")]}, 404
    )
    assert client.isrc_year("ES1") == (1982, "https://musicbrainz.org/isrc/ES1")
    assert client.isrc_year("ES2") == (None, None)
    assert opener.requests[0].full_url.endswith("/ws/2/isrc/ES1?fmt=json&inc=releases")


def _r(date):
    return {"first-release-date": date}


def test_search_counts_only_this_artists_non_live_song():
    """Other titles, artists and live takes are left out."""
    client, opener, _ = _client(
        {
            "recordings": [
                _recording("Cancion (Remastered)", "Los Ñus", "1985-02", "good"),
                _recording("Canción", "Los Ñus", "1970", "live", "live, 1970"),
                _recording("Canción", "Otro", "1960", "cover"),
                _recording("Canción dos", "Los Ñus", "1961", "other"),
                _recording("canción", "Los Nus", "1999", "later"),
            ]
        }
    )
    assert client.search_year("Canción - Mono", "los nus") == (
        1985,
        "https://musicbrainz.org/recording/good",
    )


def test_search_keeps_live_recordings_for_a_live_title():
    """A live title is allowed to match a live take."""
    client, _, _ = _client(
        {"recordings": [_recording("Song (Live)", "A", "1977", comment="live")]}
    )
    assert client.search_year("Song (Live)", "A")[0] == 1977


def test_search_query_escapes_quotes():
    """Quotes and backslashes cannot break out of the quoted terms."""
    client, opener, _ = _client({"recordings": []})
    assert client.search_year('The "Best" \\ one', "A") == (None, None)
    query = urllib.parse.parse_qs(
        urllib.parse.urlparse(opener.requests[0].full_url).query
    )["query"][0]
    assert query == 'recording:"The \\"Best\\" \\\\ one" AND artist:"A"'


def test_normalize_keeps_non_latin_and_symbol_titles():
    """Titles never normalise to nothing."""
    assert normalize("¡Canción, 2!") == "cancion2"
    assert normalize("Кино") == "кино"
    assert normalize("???") == "???"


def test_busy_server_is_retried_as_asked():
    """Retry-After is honoured, then the answer is used."""
    client, _, clock = _client(503, {"recordings": [_r("1980")]})
    assert client.isrc_year("X")[0] == 1980
    assert clock.sleeps == [7.0]


@pytest.mark.parametrize("answer", [503, 429, TimeoutError(), 400])
def test_refused_lookup_is_not_checked(answer):
    """Giving up is never reported as "no result"."""
    client, opener, clock = _client(answer)
    with pytest.raises(NotChecked):
        client.isrc_year("X")
    assert len(opener.requests) == (1 if answer == 400 else 6)
    if isinstance(answer, TimeoutError):
        assert clock.sleeps == [1, 2, 3, 4, 5]


def test_one_request_per_second_and_deadline():
    """Requests are spaced, and none starts after the deadline."""
    client, _, clock = _client({"recordings": []})
    client.isrc_year("A")
    client.isrc_year("B")
    assert clock.sleeps == [1.0]
    client.deadline = clock.now + 0.5
    with pytest.raises(TimeUp):
        client.isrc_year("C")


def test_user_agent_has_contact_only_when_set():
    """No personal data unless the setting is filled in."""
    for contact, expected in (
        ("  ", "playlist-year-check/1.0"),
        ("a@b.c", "playlist-year-check/1.0 ( a@b.c )"),
    ):
        client, opener, _ = _client(404, contact=contact)
        client.isrc_year("X")
        assert opener.requests[0].get_header("User-agent") == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Song - 2011 Remaster", "Song"),
        ("Song - Remastered 2009", "Song"),
        ("Song - 2011 Remastered Version", "Song"),
        ("Song (Remasterizado)", "Song"),
        ("Song (Remasterizada 2015)", "Song"),
        ("Song - Remasterización", "Song"),
        ("Song - Radio Edit", "Song"),
        ("Song [Radio Version]", "Song"),
        ("Song - Radio Mix", "Song"),
        ("Song - Single Version", "Song"),
        ("Song (Album Version)", "Song"),
        ("Song - Mono", "Song"),
        ("Song - Stereo Version", "Song"),
        ("Song - Mono/Stereo Version", "Song"),
        ("Song - Remastered 2015 / Mono", "Song"),
        ("Song - Mono - 2007 Remaster", "Song"),
        ("Song (I Like It) - Remastered", "Song (I Like It)"),
        ("Song - Live - Remastered", "Song - Live"),
        ("Song - En Directo", "Song - En Directo"),
        ("Song - Remix", "Song - Remix"),
        ("Song (feat. B)", "Song (feat. B)"),
        ("Song - Acoustic", "Song - Acoustic"),
        ("Song - Spanish Version", "Song - Spanish Version"),
        ('Song - From "Film"', 'Song - From "Film"'),
        ("Mono", "Mono"),
        ("(Remastered)", "(Remastered)"),
    ],
)
def test_clean_title(name, expected):
    """Only trailing release labels are removed."""
    assert clean_title(name) == expected


def _release(date, status="Official"):
    return {"date": date, "status": status} if status else {"date": date}


@pytest.mark.parametrize(
    ("releases", "expected"),
    [
        ([_release("1990", "Bootleg"), _release("1991-08")], 1991),
        ([_release("1990", "Pseudo-Release"), _release("1992", None)], 1992),
        ([_release("1990", "Bootleg"), _release("1990", "Official")], 1990),
        ([_release("1990", None)], 1990),
        ([_release("1990", "Bootleg"), _release("1993", "Promotion")], 1993),
        ([_release("1990", "Bootleg"), _release("", "Official")], None),
        ([_release("1995", "Bootleg")], 1990),  # capped list: trust the date
        ([], 1990),
        ([None, {}], 1990),
    ],
)
def test_bootleg_dates_do_not_count(releases, expected):
    """Both lookups skip a year only bootlegs have."""
    recording = _recording("Song", "A", "1990-05-01") | {"releases": releases}
    for ask in (
        lambda c: c.isrc_year("X"),
        lambda c: c.search_year("Song", "A"),
    ):
        client, _, _ = _client({"recordings": [recording]})
        assert ask(client)[0] == expected


def test_bootleg_only_recording_is_ignored():
    """Another recording decides instead."""
    bootleg = _recording("Song", "A", "1980", "bad") | {
        "releases": [_release("1980", "Bootleg")]
    }
    client, _, _ = _client(
        {"recordings": [bootleg, _recording("Song", "A", "1985", "good")]}
    )
    assert client.search_year("Song", "A") == (
        1985,
        "https://musicbrainz.org/recording/good",
    )
