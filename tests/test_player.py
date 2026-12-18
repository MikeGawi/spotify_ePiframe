import json
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import requests
import requests_mock as requests_mock_module

from epiframe.plugins.oauth import LoginError, LoginNeeded, OAuthLogin, Provider, Token
from epiframe.temporary.model import Content, Kind
from spotify_ePiframe.player import (
    COVER_FILE,
    LOGIN_WAIT,
    NO_CLIENT,
    STATE_FILE,
    Listener,
    NowPlaying,
    Screen,
    Timing,
    Track,
    audible,
    login_warning,
)
from spotify_ePiframe.spotify import PLAYER_URL, Playing, RateLimited, SpotifyError

NOW = datetime(2026, 12, 15, 18, 0).astimezone()
COVER = "https://i.scdn.co/image/c1"
SONG = Playing("t1", "Song", "Ann", COVER, True, 42.0, "Living Room")
PAUSE = timedelta(minutes=5)


@dataclass
class FakePlugin:
    path: Path
    login_of: OAuthLogin | None = None
    folder: str = "spotify_ePiframe"
    reports: list[tuple[str, timedelta | None]] = field(default_factory=list)

    def login(self) -> OAuthLogin | None:
        return self.login_of

    def report_problem(
        self, problem: str, *, notify_after: timedelta = timedelta(hours=1)
    ) -> None:
        self.reports.append((problem, notify_after))

    def report_success(self) -> None:
        self.reports.append(("ok", None))


def logged_in(path: Path, logged_in_at: float = 0.0) -> OAuthLogin:
    provider = Provider(
        "Spotify",
        "https://a",
        "https://t",
        "id",
        "http://127.0.0.1:8888/c",
        login_days=180,
    )
    login = OAuthLogin(provider, path)
    token = Token("tok", time.time() + 3600, "ref", logged_in_at=logged_in_at)
    login.token_file.write_text(json.dumps(token.__dict__))
    return login


# ------------------------------------------------------------------ listener


def test_login_warning(tmp_path: Path) -> None:
    assert login_warning(logged_in(tmp_path), NOW) == ""  # the end unknown
    far = logged_in(tmp_path, NOW.timestamp())
    assert login_warning(far, NOW) == ""
    soon = logged_in(tmp_path, (NOW - timedelta(days=170)).timestamp())
    ends = NOW + timedelta(days=10)
    assert login_warning(soon, NOW) == (
        f"The Spotify login ends on {ends:%d.%m.%Y}: log in again on the plugin page"
        " (Spotify asks for a new login every 180 days)"
    )


def test_no_client(tmp_path: Path) -> None:
    plugin = FakePlugin(tmp_path)
    listener = Listener(plugin, requests.Session())

    assert listener.ask(NOW) == (None, LOGIN_WAIT)
    assert listener.ask(NOW) == (None, LOGIN_WAIT)
    assert plugin.reports == [(NO_CLIENT, timedelta())]  # once


def test_asked(tmp_path: Path, requests_mock: requests_mock_module.Mocker) -> None:
    plugin = FakePlugin(tmp_path, logged_in(tmp_path))
    listener = Listener(plugin, requests.Session())
    requests_mock.get(PLAYER_URL, status_code=204)

    assert listener.ask(NOW) == (None, None)
    assert listener.ask(NOW) == (None, None)
    assert plugin.reports == [("ok", None)]  # once: the problems before the start end


@pytest.mark.parametrize(
    ("error", "report", "wait"),
    [
        (LoginNeeded("Log in"), ("Log in", timedelta()), LOGIN_WAIT),
        (LoginError("No answer"), ("No answer", timedelta(hours=1)), None),
        (
            SpotifyError("Spotify answered 503"),
            ("Spotify answered 503", timedelta(hours=1)),
            None,
        ),
    ],
)
def test_problems(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    report: tuple[str, timedelta],
    wait: float | None,
) -> None:
    login = logged_in(tmp_path)
    plugin = FakePlugin(tmp_path, login)
    listener = Listener(plugin, requests.Session())

    def failing(*_: object) -> None:
        raise error

    monkeypatch.setattr("spotify_ePiframe.player.playing_now", failing)

    assert listener.ask(NOW) == (None, wait)
    assert listener.ask(NOW) == (None, wait)
    assert plugin.reports == [report]


def test_rate_limited(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = FakePlugin(tmp_path, logged_in(tmp_path))

    def limited(*_: object) -> None:
        raise RateLimited(30)

    monkeypatch.setattr("spotify_ePiframe.player.playing_now", limited)

    assert Listener(plugin, requests.Session()).ask(NOW) == (None, 30)
    assert plugin.reports == []


def test_success_after_a_problem_and_the_warning(
    tmp_path: Path, requests_mock: requests_mock_module.Mocker
) -> None:
    plugin = FakePlugin(
        tmp_path, logged_in(tmp_path, (NOW - timedelta(days=170)).timestamp())
    )
    listener = Listener(plugin, requests.Session())
    requests_mock.get(PLAYER_URL, status_code=503)
    listener.ask(NOW)
    requests_mock.get(PLAYER_URL, status_code=204)

    listener.ask(NOW)
    plugin.login_of = logged_in(tmp_path, NOW.timestamp())  # logged in again
    listener.ask(NOW)

    problems = [report[0] for report in plugin.reports]
    assert problems[0] == "Spotify answered 503"
    assert problems[1].startswith("The Spotify login ends on")
    assert problems[2] == "ok"


def test_audible() -> None:
    assert audible(None, []) is None
    assert audible(replace(SONG, playing=False), []) is None
    assert audible(SONG, []) == SONG
    assert audible(SONG, ["living room"]) == SONG
    assert audible(SONG, ["kitchen"]) is None


# -------------------------------------------------------------------- screen


class FakeFrame:
    def __init__(self) -> None:
        self.temporary: Content | None = None
        self.shown: list[Content] = []
        self.extended: list[datetime] = []

    def show_temporary(self, content: Content) -> None:
        self.temporary = content
        self.shown.append(content)

    def extend_temporary(self, owner: str, until: datetime) -> bool:
        content = self.temporary
        if content is None or content.owner != owner or not content.active(NOW):
            return False
        self.extended.append(until)
        self.temporary = replace(content, until=until)
        return True


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def pictures() -> list[tuple[str, Path | None]]:
    return []


@pytest.fixture
def screen(tmp_path: Path, pictures: list[tuple[str, Path | None]]) -> Screen:
    def picture(playing: Playing, cover: Path | None) -> Path:
        pictures.append((playing.id, cover))
        return tmp_path / "screen.png"

    return Screen(FakePlugin(tmp_path), requests.Session(), picture, Clock())


@pytest.fixture
def cover(requests_mock: requests_mock_module.Mocker) -> None:
    requests_mock.get(COVER, content=b"jpeg")


@pytest.mark.usefixtures("cover")
def test_screen_shows_a_new_track(
    screen: Screen, tmp_path: Path, pictures: list[tuple[str, Path | None]]
) -> None:
    frame = FakeFrame()

    screen.step(frame, SONG, NOW, Timing(PAUSE))  # type: ignore[arg-type]
    screen.step(frame, SONG, NOW, Timing(PAUSE))  # type: ignore[arg-type]

    assert frame.shown == [
        Content(
            Kind.IMAGE,
            NOW + PAUSE,
            image=str(tmp_path / "screen.png"),
            owner="spotify_ePiframe",
        )
    ]
    assert pictures == [("t1", tmp_path / COVER_FILE)]
    assert (tmp_path / COVER_FILE).read_bytes() == b"jpeg"


@pytest.mark.usefixtures("cover")
def test_screen_extends_at_half_the_pause(screen: Screen) -> None:
    frame = FakeFrame()
    screen.step(frame, SONG, NOW, Timing(PAUSE))  # type: ignore[arg-type]

    screen.step(frame, SONG, NOW + timedelta(minutes=2), Timing(PAUSE))  # type: ignore[arg-type]
    assert frame.extended == []
    later = NOW + timedelta(minutes=3)
    screen.step(frame, SONG, later, Timing(PAUSE))  # type: ignore[arg-type]
    assert frame.extended == [later + PAUSE]


@pytest.mark.usefixtures("cover")
def test_screen_waits_on_epaper(screen: Screen) -> None:
    frame = FakeFrame()
    timing = Timing(PAUSE, play=60, interval=180)
    clock = screen.clock
    assert isinstance(clock, Clock)

    screen.step(frame, SONG, NOW, timing)  # type: ignore[arg-type]
    assert frame.shown == []  # played 42 s only
    screen.step(frame, replace(SONG, progress=61), NOW, timing)  # type: ignore[arg-type]
    assert len(frame.shown) == 1
    second = replace(SONG, id="t2", progress=61)
    clock.now += 100
    screen.step(frame, second, NOW, timing)  # type: ignore[arg-type]
    assert len(frame.shown) == 1  # too soon after the last cover
    clock.now += 80
    screen.step(frame, second, NOW, timing)  # type: ignore[arg-type]
    assert [content.until for content in frame.shown] == [NOW + PAUSE] * 2


@pytest.mark.usefixtures("cover")
def test_message_of_a_user_stays(screen: Screen) -> None:
    frame = FakeFrame()
    message = Content(Kind.MESSAGE, NOW + timedelta(minutes=10), "Dinner")
    frame.temporary = message

    screen.step(frame, SONG, NOW, Timing(PAUSE))  # type: ignore[arg-type]
    assert frame.shown == []

    frame.temporary = message.ended(NOW - timedelta(seconds=1))
    screen.step(frame, SONG, NOW, Timing(PAUSE))  # type: ignore[arg-type]
    assert len(frame.shown) == 1


@pytest.mark.usefixtures("cover")
def test_resumed_cover_comes_with_the_next_track(screen: Screen) -> None:
    frame = FakeFrame()
    screen.step(frame, SONG, NOW, Timing(PAUSE))  # type: ignore[arg-type]
    assert frame.temporary is not None
    frame.temporary = frame.temporary.ended(NOW - timedelta(seconds=1))  # resumed

    later = NOW + timedelta(minutes=3)
    screen.step(frame, SONG, later, Timing(PAUSE))  # type: ignore[arg-type]
    assert len(frame.shown) == 1
    screen.step(frame, replace(SONG, id="t2"), later, Timing(PAUSE))  # type: ignore[arg-type]
    assert len(frame.shown) == 2


@pytest.mark.usefixtures("cover")
def test_same_track_again_after_a_long_pause(screen: Screen) -> None:
    frame = FakeFrame()
    screen.step(frame, SONG, NOW, Timing(PAUSE))  # type: ignore[arg-type]

    screen.step(frame, None, NOW + timedelta(minutes=1), Timing(PAUSE))  # type: ignore[arg-type]
    assert screen.shown == "t1"  # the cover is still there
    screen.step(frame, None, NOW + timedelta(minutes=6), Timing(PAUSE))  # type: ignore[arg-type]
    assert screen.shown == ""
    frame.temporary = None
    screen.step(frame, SONG, NOW + timedelta(minutes=7), Timing(PAUSE))  # type: ignore[arg-type]
    assert len(frame.shown) == 2


def test_screen_without_a_cover(
    screen: Screen,
    requests_mock: requests_mock_module.Mocker,
    pictures: list[tuple[str, Path | None]],
) -> None:
    requests_mock.get(COVER, status_code=404)
    frame = FakeFrame()

    screen.step(frame, SONG, NOW, Timing(PAUSE))  # type: ignore[arg-type]
    screen.step(frame, replace(SONG, id="t2", cover_url=""), NOW, Timing(PAUSE))  # type: ignore[arg-type]

    assert pictures == [("t1", None), ("t2", None)]


# ---------------------------------------------------------------------- tile


@pytest.mark.usefixtures("cover")
def test_now_playing(tmp_path: Path) -> None:
    store = NowPlaying(tmp_path)
    session = requests.Session()
    assert store.read() is None

    store.update(session, SONG, NOW, PAUSE)

    until = (NOW + PAUSE).timestamp()
    assert store.read() == Track("t1", "Song", "Ann", until, True)
    assert store.current(NOW) == store.read()
    assert store.current(NOW + PAUSE) is None
    assert (tmp_path / COVER_FILE).read_bytes() == b"jpeg"


def test_now_playing_writes_seldom(tmp_path: Path) -> None:
    store = NowPlaying(tmp_path)
    session = requests.Session()
    song = replace(SONG, cover_url="")
    store.update(session, song, NOW, PAUSE)
    first = store.read()

    store.update(session, None, NOW + timedelta(minutes=1), PAUSE)
    store.update(session, song, NOW + timedelta(minutes=2), PAUSE)
    assert store.read() == first
    later = NOW + timedelta(minutes=3)
    store.update(session, song, later, PAUSE)
    assert store.read() == Track(
        "t1", "Song", "Ann", (later + PAUSE).timestamp(), False
    )


def test_damaged_state(tmp_path: Path) -> None:
    (tmp_path / STATE_FILE).write_text('{"id": 1}')

    assert NowPlaying(tmp_path).read() is None
