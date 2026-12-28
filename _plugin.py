"""Spotify_ePiframe: the cover of the song playing on Spotify (ePiframe 2.6+).

A thread of the service asks Spotify every ``poll_seconds`` what plays (the
login of the user with their own Spotify app: the *Login* tab of the plugin).
Within the working hours of the frame, while it plays on one of ``devices``:

- ``mode=screen``: the cover fills the display (temporary content of ePiframe:
  the photos wait) and stays ``pause_minutes`` after the music stops; on
  e-Paper a track is shown after ``play_seconds`` and not sooner than
  ``cover_interval`` seconds after the last cover (skipping doesn't flash the
  panel). A message of a user isn't covered; after *Resume* the cover comes
  back with the next track.
- ``mode=tile``: the cover and the title in the tile placed on the *Tiles*
  page (checked every minute, put on the photo as the other tiles); when
  nothing plays it says so, or with ``show_nothing=0`` leaves the photo clean.
"""

import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from epiframe.config.property import ConfigProperty, PropertyType
from epiframe.plugins.base import Plugin as PluginBase
from epiframe.plugins.network import new_session
from epiframe.plugins.oauth import OAuthLogin, Provider
from epiframe.plugins.schedule import Schedule
from epiframe.processing.orientation import SafeMargins
from epiframe.tiles.model import Tile, TileSize

from .picture import draw_tile, open_cover, screen_picture
from .player import SCREEN_FILE, Listener, NowPlaying, Screen, Timing, audible
from .spotify import AUTHORIZE_URL, LOGIN_DAYS, SCOPES, TOKEN_URL, Playing

if TYPE_CHECKING:
    import threading

    from epiframe.service.frame import Frame

SCREEN, TILE = "screen", "tile"
# Spotify (2025): https, or http on a loopback address with a port (not localhost)
REDIRECT = re.compile(r"^(https://\S+|http://(127\.0\.0\.1|\[::1\]):\d+(/\S*)?)$")
TILE_CHECK = timedelta(minutes=1)  # the shortest schedule of ePiframe


def _now() -> datetime:
    return datetime.now().astimezone()


def check_redirect(value: str) -> None:
    if not REDIRECT.match(value):
        raise ValueError(
            "use https://... or http://127.0.0.1:<port>/... (Spotify refuses"
            " localhost and other http addresses)"
        )


class Plugin(PluginBase):
    name = "Spotify"
    author = "MikeGawi"
    description = (
        "The cover of the song playing on Spotify, on the whole display or in a tile"
    )
    site = "https://github.com/MikeGawi/spotify_ePiframe"
    info = (
        "Spotify Web API with your own Spotify app (its owner needs Premium), LGPL-2.1"
    )
    requires = "2.6"  # the tile of any cells
    _tile_shown: str | None = None  # the id the tile showed at the last check

    def settings(self) -> list[ConfigProperty]:
        return [
            *super().settings(),  # is_enabled
            ConfigProperty("client_id", dependency="is_enabled"),
            ConfigProperty("redirect_uri", check=check_redirect),
            ConfigProperty("mode", possible=[SCREEN, TILE], reset_needed=True),
            ConfigProperty(
                "devices", PropertyType.STRING_LIST, not_empty=False, delimiter=","
            ),
            ConfigProperty(
                "poll_seconds", PropertyType.INTEGER, min_value=5, max_value=60
            ),
            ConfigProperty("play_seconds", PropertyType.INTEGER, min_value=0),
            ConfigProperty("cover_interval", PropertyType.INTEGER, min_value=0),
            ConfigProperty(
                "pause_minutes", PropertyType.INTEGER, min_value=1, max_value=120
            ),
            ConfigProperty("show_nothing", PropertyType.BOOLEAN),
        ]

    # ----------------------------------------------------------------- login

    def login(self) -> OAuthLogin | None:
        client_id = self.config.get("client_id").strip()
        if not client_id:
            return None
        provider = Provider(
            "Spotify",
            AUTHORIZE_URL,
            TOKEN_URL,
            client_id,
            self.config.get("redirect_uri").strip(),
            scopes=SCOPES,
            login_days=LOGIN_DAYS,
        )
        return OAuthLogin(provider, self.path)

    def oauth_login(self) -> OAuthLogin | None:
        return self.login()

    # -------------------------------------------------------------- settings

    @property
    def mode(self) -> str:
        return self.config.get("mode")

    @property
    def devices(self) -> list[str]:
        names = self.config.get("devices").split(",")
        return [name.strip().casefold() for name in names if name.strip()]

    @property
    def pause(self) -> timedelta:
        return timedelta(minutes=self.config.getint("pause_minutes"))

    def timing(self, epaper: bool) -> Timing:
        """The waits of the cover (on HDMI: none)."""
        if not epaper:
            return Timing(self.pause)
        return Timing(
            self.pause,
            self.config.getint("play_seconds"),
            self.config.getint("cover_interval"),
        )

    @property
    def now_playing(self) -> NowPlaying:
        return NowPlaying(self.path)

    # --------------------------------------------------------------- service

    def service_thread(self, frame: "Frame", stop: "threading.Event") -> None:
        session = new_session()
        listener = Listener(self, session)
        screen = Screen(self, session, self.picture)
        wait = 0.0
        while not stop.wait(wait):
            wait = self.step(frame, listener, screen, _now())

    def step(
        self, frame: "Frame", listener: Listener, screen: Screen, now: datetime
    ) -> float:
        """Ask Spotify and show what plays; return the seconds to the next time."""
        poll = float(self.config.getint("poll_seconds"))
        if not frame.working(now):
            return poll  # nothing outside the working hours
        playing, wait = listener.ask(now)
        heard = audible(playing, self.devices)
        if self.mode == TILE:
            self.now_playing.update(screen.session, heard, now, self.pause)
        else:
            screen.step(frame, heard, now, self.timing(frame.epaper))
        return poll if wait is None else wait

    def picture(self, playing: Playing, cover: Path | None) -> Path:
        """The picture of the whole display, in the plugin folder."""
        config = self.global_config
        width, height = config.getint("image_width"), config.getint("image_height")
        size = (width, height) if config.getint("horizontal") else (height, width)
        image = screen_picture(
            open_cover(cover),
            playing.title,
            playing.artist,
            size,
            SafeMargins.from_config(config),
        )
        path = self.path / SCREEN_FILE
        new = path.with_name(f".{path.name}")
        image.save(new, "PNG")
        new.replace(path)
        self.logger.info(f"Showing {playing.title} by {playing.artist}")
        return path

    # ------------------------------------------------------------------ tile

    def schedule(self) -> Schedule | None:
        return Schedule(every=TILE_CHECK) if self.mode == TILE else None

    def refresh(self, frame: "Frame") -> bool:
        """Whether the tile shows another track (or nothing) than at the last
        check (the service thread keeps the track)."""
        track = self.now_playing.current(_now())
        shown = track.id if track else ""
        before, self._tile_shown = self._tile_shown, shown
        return before is not None and before != shown

    def tile_sizes(self) -> list[TileSize]:
        return [
            TileSize.SMALL,
            TileSize.WIDE,
            TileSize.LARGE,
            TileSize.STRIP,
            TileSize.CELLS,
        ]

    def draw_tile(self, tile: Tile) -> None:
        store = self.now_playing
        track = store.current(_now())
        if track is None:
            if self.config.getint("show_nothing"):
                draw_tile(tile, None, None)
            return
        cover = open_cover(store.cover if track.cover else None)
        draw_tile(tile, (track.title, track.artist), cover)
