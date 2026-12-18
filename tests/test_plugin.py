import json
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import requests
import requests_mock as requests_mock_module
from PIL import Image

from epiframe.plugins.oauth import Token
from epiframe.plugins.testing import MakePlugin, MakeTile, check_plugin
from epiframe.tiles.model import TileSize
from spotify_ePiframe import _plugin
from spotify_ePiframe._plugin import Plugin, check_redirect
from spotify_ePiframe.player import (
    COVER_FILE,
    SCREEN_FILE,
    Listener,
    Screen,
    Timing,
    Track,
)
from spotify_ePiframe.spotify import PLAYER_URL, Playing
from spotify_ePiframe.tests.test_player import COVER, NOW, SONG, FakeFrame

PLAYER = {
    "is_playing": True,
    "progress_ms": 1000,
    "device": {"name": "Kitchen"},
    "item": {
        "type": "track",
        "id": "t1",
        "name": "Song",
        "artists": [{"name": "Ann"}],
        "album": {"images": [{"url": COVER, "width": 640}]},
    },
}


class Frame(FakeFrame):
    def __init__(self, *, working: bool = True, epaper: bool = False) -> None:
        super().__init__()
        self.at_work = working
        self.epaper = epaper

    def working(self, now: datetime | None = None) -> bool:
        return self.at_work


def spotify(make_plugin: MakePlugin, **entries: str) -> Plugin:
    plugin = make_plugin(**{"client_id": "id", **entries})
    assert isinstance(plugin, Plugin)
    return plugin


def log_in(plugin: Plugin) -> None:
    login = plugin.login()
    assert login is not None
    token = Token("tok", NOW.timestamp() + 10**9, "ref", logged_in_at=NOW.timestamp())
    login.token_file.write_text(json.dumps(token.__dict__))


@pytest.fixture
def spotify_api(
    requests_mock: requests_mock_module.Mocker,
) -> requests_mock_module.Mocker:
    requests_mock.get(PLAYER_URL, json=PLAYER)
    image = Path(__file__).parent / "cover.jpg"
    Image.new("RGB", (64, 64), (200, 0, 0)).save(image)
    requests_mock.get(COVER, content=image.read_bytes())
    image.unlink()
    return requests_mock


def test_plugin(make_plugin: MakePlugin, make_tile: MakeTile) -> None:
    check_plugin(spotify(make_plugin), make_tile)
    check_plugin(spotify(make_plugin, mode="tile"), make_tile)


def test_login(make_plugin: MakePlugin) -> None:
    assert make_plugin().oauth_login() is None  # no client ID yet
    login = spotify(make_plugin, client_id=" abc ").oauth_login()

    assert login is not None
    provider = login.provider
    assert (provider.client_id, provider.redirect_uri) == (
        "abc",
        "http://127.0.0.1:8888/callback",
    )
    assert provider.scopes == ("user-read-playback-state",)
    assert provider.login_days == 180


@pytest.mark.parametrize(
    "value",
    [
        "https://example.com/callback",
        "http://127.0.0.1:8888/callback",
        "http://[::1]:9000",
    ],
)
def test_good_redirects(value: str) -> None:
    check_redirect(value)


@pytest.mark.parametrize(
    "value",
    [
        "http://localhost:8888/callback",
        "http://frame.local:8888/",
        "http://127.0.0.1/x",
        "",
    ],
)
def test_wrong_redirects(value: str) -> None:
    with pytest.raises(ValueError, match=r"http://127\.0\.0\.1"):
        check_redirect(value)


def test_settings(make_plugin: MakePlugin) -> None:
    plugin = spotify(make_plugin, devices=" Living Room ,kitchen,, ")

    assert plugin.devices == ["living room", "kitchen"]
    assert plugin.timing(epaper=False) == Timing(timedelta(minutes=5))
    assert plugin.timing(epaper=True) == Timing(timedelta(minutes=5), 20, 180)
    assert plugin.schedule() is None
    assert spotify(make_plugin, mode="tile").schedule() is not None


def parts(plugin: Plugin) -> tuple[Listener, Screen]:
    session = requests.Session()
    return Listener(plugin, session), Screen(plugin, session, plugin.picture)


@pytest.mark.usefixtures("spotify_api")
def test_screen_mode(make_plugin: MakePlugin) -> None:
    plugin = spotify(make_plugin)
    log_in(plugin)
    frame = Frame()

    wait = plugin.step(frame, *parts(plugin), NOW)  # type: ignore[arg-type]

    assert wait == 10
    assert len(frame.shown) == 1
    with Image.open(plugin.path / SCREEN_FILE) as image:
        assert image.size == (800, 480)


@pytest.mark.usefixtures("spotify_api")
def test_other_device(make_plugin: MakePlugin) -> None:
    plugin = spotify(make_plugin, devices="Living Room")
    log_in(plugin)
    frame = Frame()

    plugin.step(frame, *parts(plugin), NOW)  # type: ignore[arg-type]

    assert frame.shown == []


@pytest.mark.usefixtures("spotify_api")
def test_tile_mode(make_plugin: MakePlugin, make_tile: MakeTile) -> None:
    plugin = spotify(make_plugin, mode="tile")
    log_in(plugin)
    frame = Frame()
    assert not plugin.refresh(frame)  # type: ignore[arg-type]  # the start

    plugin.step(frame, *parts(plugin), datetime.now().astimezone())  # type: ignore[arg-type]

    assert frame.shown == []
    assert plugin.now_playing.read() is not None
    assert (plugin.path / COVER_FILE).is_file()
    assert plugin.refresh(frame)  # type: ignore[arg-type]
    assert not plugin.refresh(frame)  # type: ignore[arg-type]
    plugin.draw_tile(make_tile(TileSize.SMALL))


def test_rate_limited_wait(
    make_plugin: MakePlugin, requests_mock: requests_mock_module.Mocker
) -> None:
    plugin = spotify(make_plugin)
    log_in(plugin)
    requests_mock.get(PLAYER_URL, status_code=429, headers={"Retry-After": "33"})

    assert plugin.step(Frame(), *parts(plugin), NOW) == 33  # type: ignore[arg-type]


def test_off_hours(
    make_plugin: MakePlugin, requests_mock: requests_mock_module.Mocker
) -> None:
    plugin = spotify(make_plugin, poll_seconds="20")

    assert plugin.step(Frame(working=False), *parts(plugin), NOW) == 20  # type: ignore[arg-type]
    assert not requests_mock.called


def test_vertical_picture(make_plugin: MakePlugin) -> None:
    plugin = spotify(make_plugin)
    plugin.global_config.set("horizontal", "0")  # type: ignore[attr-defined]

    path = plugin.picture(SONG, None)

    with Image.open(path) as image:
        assert image.size == (480, 800)


def test_service_thread(
    make_plugin: MakePlugin, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = spotify(make_plugin)
    stop = threading.Event()
    steps: list[datetime] = []

    def step(*arguments: object) -> float:
        steps.append(arguments[-1])  # type: ignore[arg-type]
        stop.set()
        return 1.0

    monkeypatch.setattr(Plugin, "step", lambda self, *a: step(*a))

    plugin.service_thread(Frame(), stop)  # type: ignore[arg-type]

    assert len(steps) == 1


def test_tile_of_a_track(
    make_plugin: MakePlugin, make_tile: MakeTile, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = spotify(make_plugin, mode="tile")
    monkeypatch.setattr(_plugin, "_now", lambda: NOW)
    Image.new("RGB", (64, 64), (200, 0, 0)).save(plugin.path / COVER_FILE, "JPEG")
    for cover in (True, False):
        track = Track(
            "t1", "Song", "Ann", (NOW + timedelta(minutes=1)).timestamp(), cover
        )
        plugin.now_playing._save(track)
        plugin.draw_tile(make_tile(TileSize.WIDE))


@pytest.mark.parametrize("shown", ["1", "0"])
def test_tile_of_nothing(
    make_plugin: MakePlugin, make_tile: MakeTile, shown: str
) -> None:
    plugin = spotify(make_plugin, mode="tile", show_nothing=shown)
    tile = make_tile(TileSize.WIDE)
    before = tile.image.copy()

    plugin.draw_tile(tile)

    assert (tile.image.tobytes() != before.tobytes()) is (shown == "1")


def test_now() -> None:
    assert _plugin._now().tzinfo is not None
    assert isinstance(SONG, Playing)
