from pathlib import Path
from typing import Any

import pytest
import requests
import requests_mock as requests_mock_module

from spotify_ePiframe.spotify import (
    LARGEST_COVER,
    PLAYER_URL,
    Playing,
    RateLimited,
    SpotifyError,
    download_cover,
    parse_player,
    playing_now,
)

COVER = "https://i.scdn.co/image/big"


def track(**changes: Any) -> dict[str, Any]:
    return {
        "is_playing": True,
        "progress_ms": 42500,
        "device": {"name": "Living Room"},
        "item": {
            "type": "track",
            "id": "t1",
            "name": "Song",
            "artists": [{"name": "Ann"}, {"name": "Bob"}],
            "album": {
                "images": [
                    {"url": "https://i.scdn.co/image/small", "width": 64},
                    {"url": COVER, "width": 640},
                ]
            },
        },
        **changes,
    }


PLAYING = Playing("t1", "Song", "Ann, Bob", COVER, True, 42.5, "Living Room")


def test_track() -> None:
    assert parse_player(track()) == PLAYING


def test_episode() -> None:
    episode: dict[str, Any] = {
        "type": "episode",
        "id": "e1",
        "name": "Episode",
        "show": {"name": "Podcast", "images": [{"url": "https://show", "width": 300}]},
        "images": [],
    }
    data = {"is_playing": False, "item": episode}

    assert parse_player(data) == Playing(
        "e1", "Episode", "Podcast", "https://show", False, 0.0, ""
    )
    episode["images"] = [{"url": "https://own"}]
    assert parse_player(data) == Playing(
        "e1", "Episode", "Podcast", "https://own", False, 0.0, ""
    )


def test_without_images_and_names() -> None:
    data = {"item": {"id": "x", "type": "track"}}

    assert parse_player(data) == Playing("x", "", "", "", False, 0.0, "")
    data["item"]["type"] = "episode"
    assert parse_player(data) == Playing("x", "", "", "", False, 0.0, "")


@pytest.mark.parametrize(
    "data", [None, [], {}, {"item": None}, {"item": {"name": "an ad"}}]
)
def test_no_item(data: object) -> None:
    assert parse_player(data) is None


def test_playing_now(requests_mock: requests_mock_module.Mocker) -> None:
    requests_mock.get(PLAYER_URL, json=track())

    assert playing_now(requests.Session(), "tok") == PLAYING
    sent = requests_mock.request_history[-1]
    assert sent.headers["Authorization"] == "Bearer tok"
    assert sent.qs == {"additional_types": ["track,episode"]}


def test_nothing_plays(requests_mock: requests_mock_module.Mocker) -> None:
    requests_mock.get(PLAYER_URL, status_code=204)

    assert playing_now(requests.Session(), "tok") is None


@pytest.mark.parametrize(
    ("headers", "wait"),
    [({"Retry-After": "7"}, 7.0), ({}, 60.0), ({"Retry-After": "x"}, 60.0)],
)
def test_rate_limited(
    requests_mock: requests_mock_module.Mocker, headers: dict[str, str], wait: float
) -> None:
    requests_mock.get(PLAYER_URL, status_code=429, headers=headers)

    with pytest.raises(RateLimited) as raised:
        playing_now(requests.Session(), "tok")
    assert raised.value.wait == wait


def test_errors(requests_mock: requests_mock_module.Mocker) -> None:
    requests_mock.get(PLAYER_URL, status_code=503)
    with pytest.raises(SpotifyError, match="Spotify answered 503"):
        playing_now(requests.Session(), "tok")

    requests_mock.get(PLAYER_URL, text="<html>")
    with pytest.raises(SpotifyError, match="no player state"):
        playing_now(requests.Session(), "tok")


def test_no_connection(requests_mock: requests_mock_module.Mocker) -> None:
    requests_mock.get(
        PLAYER_URL, exc=requests.ConnectionError("down, token secret-token")
    )

    with pytest.raises(SpotifyError) as raised:
        playing_now(requests.Session(), "secret-token")
    assert "No connection to Spotify" in str(raised.value)
    assert "secret-token" not in str(raised.value)


def test_download_cover(
    tmp_path: Path, requests_mock: requests_mock_module.Mocker
) -> None:
    path = tmp_path / "cover.jpg"
    path.write_bytes(b"old")
    requests_mock.get(COVER, content=b"jpeg")

    download_cover(requests.Session(), COVER, path)

    assert path.read_bytes() == b"jpeg"
    assert sorted(item.name for item in tmp_path.iterdir()) == ["cover.jpg"]


@pytest.mark.parametrize(
    "answer",
    [
        {"status_code": 404},
        {"content": b"x" * (LARGEST_COVER + 1)},
        {"exc": requests.ConnectionError("down")},
    ],
)
def test_no_cover(
    tmp_path: Path, requests_mock: requests_mock_module.Mocker, answer: dict[str, Any]
) -> None:
    requests_mock.get(COVER, **answer)

    with pytest.raises(SpotifyError, match="No cover"):
        download_cover(requests.Session(), COVER, tmp_path / "cover.jpg")
    assert not (tmp_path / "cover.jpg").exists()
