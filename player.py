"""What the plugin does with the player state, in the thread of the service.

- :class:`Listener` asks Spotify (with the login of the plugin) and reports the
  problems to ePiframe only when they change (no writing every few seconds);
- :class:`Screen` (mode ``screen``) shows the cover of a new track on the whole
  display as temporary content of ePiframe and extends it while the music plays;
  after ``pause_minutes`` without it the photos come back;
- :class:`NowPlaying` (mode ``tile``) keeps the track for the tile in
  ``now_playing.json`` (written when the track changes, and at most every half
  of ``pause_minutes`` while it plays).
"""

import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import requests

from epiframe.core.files import write_text_atomic
from epiframe.plugins.oauth import LoginError, LoginNeeded, OAuthLogin
from epiframe.temporary.model import Content, Kind

from .spotify import Playing, RateLimited, SpotifyError, download_cover, playing_now

if TYPE_CHECKING:
    from epiframe.service.frame import Frame

STATE_FILE = "now_playing.json"
COVER_FILE = "cover.jpg"
SCREEN_FILE = "screen.png"
LOGIN_WARNING = timedelta(days=14)  # before the end of the login
LOGIN_WAIT = 60.0  # seconds between the tries without a login
NO_CLIENT = "Set the Client ID of your Spotify app in the settings of the plugin"


class Source(Protocol):
    """The plugin, as the player needs it."""

    @property
    def folder(self) -> str: ...

    @property
    def path(self) -> Path: ...

    def login(self) -> OAuthLogin | None: ...

    def report_problem(
        self, problem: str, *, notify_after: timedelta = ...
    ) -> None: ...

    def report_success(self) -> None: ...


def login_warning(login: OAuthLogin, now: datetime) -> str:
    """A problem when the login ends within :data:`LOGIN_WARNING`."""
    ends = login.login_ends()
    if ends is None or ends - now > LOGIN_WARNING:
        return ""
    return (
        f"The Spotify login ends on {ends:%d.%m.%Y}: log in again on the plugin"
        " page (Spotify asks for a new login every 180 days)"
    )


class Listener:
    """Asks Spotify what plays, for ``plugin``."""

    def __init__(self, plugin: Source, session: requests.Session) -> None:
        self.plugin = plugin
        self.session = session
        self._problem: str | None = None  # None: not known yet (at the start)

    def ask(self, now: datetime) -> tuple[Playing | None, float | None]:
        """What plays (``None``: nothing, or Spotify can't be asked) and how long
        to wait before the next question (``None``: as usual)."""
        login = self.plugin.login()
        if login is None:
            self._failed(NO_CLIENT, timedelta())
            return None, LOGIN_WAIT
        try:
            playing = playing_now(self.session, login.access_token())
        except LoginNeeded as error:
            self._failed(str(error), timedelta())
            return None, LOGIN_WAIT
        except RateLimited as error:
            return None, error.wait
        except (LoginError, SpotifyError) as error:
            self._failed(str(error))
            return None, None
        self._worked(login_warning(login, now))
        return playing, None

    def _failed(self, problem: str, notify_after: timedelta | None = None) -> None:
        if problem == self._problem:
            return
        self._problem = problem
        if notify_after is None:
            self.plugin.report_problem(problem)
        else:
            self.plugin.report_problem(problem, notify_after=notify_after)

    def _worked(self, warning: str) -> None:
        if warning:
            self._failed(warning, timedelta())
        elif self._problem != "":
            self._problem = ""
            self.plugin.report_success()


def audible(playing: Playing | None, devices: list[str]) -> Playing | None:
    """``playing`` when it plays on one of ``devices`` (names, any case; empty:
    every device), else ``None``."""
    if playing is None or not playing.playing:
        return None
    if devices and playing.device.casefold() not in devices:
        return None
    return playing


# ------------------------------------------------------------------ screen


@dataclass(frozen=True)
class Timing:
    """``pause``: the cover stays so long after the music; on e-Paper a track is
    shown after ``play`` seconds of it and ``interval`` seconds after the last
    cover (0: at once)."""

    pause: timedelta
    play: float = 0.0
    interval: float = 0.0


Picture = Callable[[Playing, Path | None], Path]  # the track, its cover: the picture


class Screen:
    """The cover on the whole display (temporary content of ``frame``)."""

    def __init__(
        self,
        plugin: Source,
        session: requests.Session,
        picture: Picture,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.plugin = plugin
        self.session = session
        self.picture = picture
        self.clock = clock
        self.shown = ""  # the id of the track shown last
        self._last = -float("inf")  # when it was shown (clock)
        self._until: datetime | None = None  # the end of the cover, as last set

    def step(
        self, frame: "Frame", playing: Playing | None, now: datetime, timing: Timing
    ) -> None:
        """Show a new track, keep the cover while the music plays."""
        if playing is None:  # the cover ends after the pause
            if self._until is None or self._until <= now:
                self.shown = ""  # the same track again later: its cover again
            return
        until = now + timing.pause
        self._extend(frame, now, until, timing.pause)
        if playing.id == self.shown or not self._may_show(frame, playing, now, timing):
            return  # the same track (also after "resume": not again)
        self._show(frame, playing, until)

    def _extend(
        self, frame: "Frame", now: datetime, until: datetime, pause: timedelta
    ) -> None:
        """A later end of the cover, at most every half of the pause (it is a file
        on the SD card)."""
        if self._until is not None and self._until - now > pause / 2:
            return
        self._until = (
            until if frame.extend_temporary(self.plugin.folder, until) else None
        )

    def _may_show(
        self, frame: "Frame", playing: Playing, now: datetime, timing: Timing
    ) -> bool:
        if playing.progress < timing.play:
            return False
        if self.clock() - self._last < timing.interval:
            return False
        content = frame.temporary  # a message of a user isn't covered
        if content is None or content.owner == self.plugin.folder:
            return True
        return not content.active(now)

    def _show(self, frame: "Frame", playing: Playing, until: datetime) -> None:
        cover = cover_of(self.session, playing, self.plugin.path / COVER_FILE)
        image = self.picture(playing, cover)
        frame.show_temporary(
            Content(Kind.IMAGE, until, image=str(image), owner=self.plugin.folder)
        )
        self.shown, self._last, self._until = playing.id, self.clock(), until


def cover_of(session: requests.Session, playing: Playing, path: Path) -> Path | None:
    """The cover of ``playing`` in ``path`` (``None``: it has none, or it can't
    be downloaded: the picture is made without it)."""
    if not playing.cover_url:
        return None
    try:
        download_cover(session, playing.cover_url, path)
    except SpotifyError:
        return None
    return path


# -------------------------------------------------------------------- tile


@dataclass(frozen=True)
class Track:
    """The track of the tile, shown until ``until`` (epoch)."""

    id: str
    title: str
    artist: str
    until: float
    cover: bool  # COVER_FILE is its cover


class NowPlaying:
    """The track of the tile in ``STATE_FILE`` of the plugin ``folder``."""

    def __init__(self, folder: Path) -> None:
        self.file = folder / STATE_FILE
        self.cover = folder / COVER_FILE

    def read(self) -> Track | None:
        try:
            data: Any = json.loads(self.file.read_text(encoding="utf-8"))
            return Track(**data)
        except (OSError, ValueError, TypeError):
            return None

    def current(self, now: datetime) -> Track | None:
        """The track the tile shows ``now`` (``None``: nothing plays)."""
        track = self.read()
        return track if track is not None and now.timestamp() < track.until else None

    def update(
        self,
        session: requests.Session,
        playing: Playing | None,
        now: datetime,
        pause: timedelta,
    ) -> None:
        """Keep ``playing`` (``None``: nothing new: the track ends by itself)."""
        if playing is None:
            return
        kept = self.read()
        until = (now + pause).timestamp()
        if kept is not None and kept.id == playing.id:
            if kept.until - now.timestamp() < pause.total_seconds() / 2:
                self._save(Track(**{**asdict(kept), "until": until}))
            return
        cover = cover_of(session, playing, self.cover) is not None
        self._save(Track(playing.id, playing.title, playing.artist, until, cover))

    def _save(self, track: Track) -> None:
        write_text_atomic(self.file, json.dumps(asdict(track)))
