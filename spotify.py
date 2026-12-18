"""What Spotify plays now: ``GET /v1/me/player`` (the track or episode, whether it
plays, how far, on which device) and its cover.

Spotify has no push: the plugin asks every few seconds. The answer 204 means
nothing plays (or nothing for a while); 429 asks to wait (``Retry-After``).
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from epiframe.plugins.network import redact

AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"  # noqa: S105 (an address)
PLAYER_URL = "https://api.spotify.com/v1/me/player"
SCOPES = ("user-read-playback-state",)  # the item, the progress and the device
LOGIN_DAYS = 180  # a login lasts so long, refreshing the token doesn't extend it
TIMEOUT = 15  # seconds
RATE_LIMIT_WAIT = 60  # seconds, when the answer 429 doesn't say
LARGEST_COVER = 5 * 1024 * 1024  # bytes


class SpotifyError(Exception):
    """Spotify can't be asked now (the message says why)."""


class RateLimited(SpotifyError):
    """Too many questions: ask again after ``wait`` seconds."""

    def __init__(self, wait: float) -> None:
        super().__init__(f"Spotify asks to wait {wait:.0f} s")
        self.wait = wait


@dataclass(frozen=True)
class Playing:
    """The track (or podcast episode) of the player: ``progress`` in seconds,
    ``device`` its name (e.g. "Living Room")."""

    id: str
    title: str
    artist: str
    cover_url: str
    playing: bool
    progress: float
    device: str


def _artist(item: dict[str, Any]) -> str:
    """The artists of a track, the show of an episode."""
    if item.get("type") == "episode":
        return str((item.get("show") or {}).get("name", ""))
    return ", ".join(str(artist["name"]) for artist in item.get("artists") or [])


def _images(item: dict[str, Any]) -> list[dict[str, Any]]:
    if item.get("type") == "episode":
        return list(item.get("images") or (item.get("show") or {}).get("images") or [])
    return list((item.get("album") or {}).get("images") or [])


def _cover(images: list[dict[str, Any]]) -> str:
    """The address of the biggest image (empty: none)."""
    sized = sorted(images, key=lambda image: image.get("width") or 0, reverse=True)
    return str(sized[0]["url"]) if sized else ""


def parse_player(data: Any) -> Playing | None:
    """The item of an answer of ``/v1/me/player``; ``None``: none (e.g. an ad)."""
    item = data.get("item") if isinstance(data, dict) else None
    if not isinstance(item, dict) or not item.get("id"):
        return None
    return Playing(
        id=str(item["id"]),
        title=str(item.get("name", "")),
        artist=_artist(item),
        cover_url=_cover(_images(item)),
        playing=bool(data.get("is_playing")),
        progress=float(data.get("progress_ms") or 0) / 1000,
        device=str((data.get("device") or {}).get("name", "")),
    )


def _get(
    session: requests.Session, url: str, token: str, **options: Any
) -> requests.Response:
    try:
        return session.get(
            url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=TIMEOUT,
            **options,
        )
    except requests.RequestException as error:
        message = redact(f"No connection to Spotify: {error}", [token])
        raise SpotifyError(message) from error


def _wait(response: requests.Response) -> float:
    try:
        return float(response.headers.get("Retry-After", RATE_LIMIT_WAIT))
    except ValueError:
        return RATE_LIMIT_WAIT


def playing_now(session: requests.Session, token: str) -> Playing | None:
    """What plays now; raises :class:`SpotifyError` (:class:`RateLimited`)."""
    response = _get(
        session, PLAYER_URL, token, params={"additional_types": "track,episode"}
    )
    if response.status_code == requests.codes.no_content:
        return None
    if response.status_code == requests.codes.too_many_requests:
        raise RateLimited(_wait(response))
    if not response.ok:
        raise SpotifyError(f"Spotify answered {response.status_code}")
    try:
        return parse_player(response.json())
    except (ValueError, KeyError, TypeError) as error:
        raise SpotifyError("Spotify gave no player state") from error


def download_cover(session: requests.Session, url: str, path: Path) -> None:
    """The cover image of ``url`` into ``path`` (replaced at once)."""
    try:
        response = session.get(url, timeout=TIMEOUT)
    except requests.RequestException as error:
        raise SpotifyError(f"No cover: {error}") from error
    if not response.ok or len(response.content) > LARGEST_COVER:
        raise SpotifyError(f"No cover: {url} answered {response.status_code}")
    new = path.with_name(f".{path.name}")
    new.write_bytes(response.content)
    new.replace(path)
