from pathlib import Path

import pytest
from PIL import Image, ImageChops

from epiframe.plugins.testing import MakeTile
from epiframe.processing.orientation import SafeMargins
from epiframe.tiles.model import Edge, TileSize
from spotify_ePiframe.picture import (
    EMPTY,
    NOTHING,
    background,
    draw_tile,
    nothing_text,
    open_cover,
    screen_picture,
)

RED = (220, 30, 30)


@pytest.fixture
def cover() -> Image.Image:
    return Image.new("RGB", (640, 640), RED)


def test_open_cover(tmp_path: Path, cover: Image.Image) -> None:
    cover.save(tmp_path / "c.jpg")
    (tmp_path / "bad.jpg").write_bytes(b"x")

    opened = open_cover(tmp_path / "c.jpg")
    assert opened is not None
    assert (opened.size, opened.mode) == ((640, 640), "RGB")
    assert open_cover(tmp_path / "bad.jpg") is None
    assert open_cover(None) is None


def test_background(cover: Image.Image) -> None:
    assert background(None, (80, 40)).getpixel((0, 0)) == EMPTY
    darker = background(cover, (80, 40))
    assert darker.size == (80, 40)
    red = darker.getpixel((40, 20))
    assert isinstance(red, tuple)
    assert red[0] < RED[0]


@pytest.mark.parametrize("size", [(800, 480), (480, 800), (1024, 600)])
def test_screen_picture(cover: Image.Image, size: tuple[int, int]) -> None:
    image = screen_picture(cover, "Song", "Artist", size, SafeMargins())

    assert image.size == size
    middle = image.getpixel((size[0] // 2, size[1] // 3))
    assert middle == RED  # the cover in the middle, sharp


def test_cover_inside_the_safe_margins(cover: Image.Image) -> None:
    plain = screen_picture(None, "Song", "Artist", (800, 480), SafeMargins(left=300))
    image = screen_picture(cover, "Song", "Artist", (800, 480), SafeMargins(left=300))

    box = ImageChops.difference(image, background(cover, (800, 480))).getbbox()
    assert box is not None
    assert box[0] >= 300
    assert plain.getpixel((5, 5)) == EMPTY


def test_long_texts_fit(cover: Image.Image) -> None:
    image = screen_picture(
        cover, "Very long title " * 20, "Artist " * 20, (400, 300), SafeMargins()
    )

    assert image.size == (400, 300)


@pytest.mark.parametrize(
    ("size", "edge"),
    [
        (TileSize.SMALL, Edge.RIGHT),
        (TileSize.WIDE, Edge.RIGHT),
        (TileSize.LARGE, Edge.RIGHT),
        (TileSize.STRIP, Edge.BOTTOM),
        (TileSize.STRIP, Edge.RIGHT),
    ],
)
def test_tile(
    make_tile: MakeTile, cover: Image.Image, size: TileSize, edge: Edge
) -> None:
    tile = make_tile(size, edge=edge)
    empty = tile.image.copy()

    draw_tile(tile, ("Song", "Artist"), cover)

    assert tile.image.size == empty.size
    colors = tile.image.getcolors(maxcolors=1 << 16) or []
    assert any(color == RED for _, color in colors)
    [(left, top, right, bottom)] = tile.pictures  # dithered by ePiframe
    assert right - left == bottom - top > 0


@pytest.mark.parametrize("cells", [(3, 2), (1, 3), (4, 1)])
def test_tile_of_any_cells(
    make_tile: MakeTile, cover: Image.Image, cells: tuple[int, int]
) -> None:
    tile = make_tile(TileSize.CELLS, cells=cells)

    draw_tile(tile, ("Song", "Artist"), cover)

    [(left, top, right, bottom)] = tile.pictures
    assert right - left == bottom - top > 0
    assert right <= tile.width
    assert bottom <= tile.height


def test_tall_tile_keeps_the_texts_under_the_cover(
    make_tile: MakeTile, cover: Image.Image
) -> None:
    tile, untitled = (make_tile(TileSize.CELLS, cells=(1, 3)) for _ in range(2))

    draw_tile(tile, ("Song", "Artist"), cover)
    draw_tile(untitled, ("", ""), cover)

    [(_, top, _, bottom)] = tile.pictures
    assert top > 0  # the cover and the texts in the middle
    texts = ImageChops.difference(tile.image, untitled.image).getbbox()
    assert texts is not None
    assert bottom < texts[1] < texts[3] <= bottom + tile.width * 0.6


def test_tile_without_a_cover(make_tile: MakeTile) -> None:
    wide, small = make_tile(TileSize.WIDE), make_tile(TileSize.SMALL)

    draw_tile(wide, ("Song", "Artist"), None)
    draw_tile(small, ("Song", "Artist"), None)

    assert ImageChops.difference(wide.image, make_tile(TileSize.WIDE).image).getbbox()


def test_tiny_cover_not_drawn(
    make_tile: MakeTile, cover: Image.Image, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("spotify_ePiframe.picture.SMALLEST_COVER", 10_000)
    tile = make_tile(TileSize.SMALL)

    draw_tile(tile, ("Song", "Artist"), cover)

    colors = tile.image.getcolors(maxcolors=1 << 16) or []
    assert all(color != RED for _, color in colors)


def test_nothing_playing(make_tile: MakeTile) -> None:
    tile = make_tile(TileSize.SMALL, language="pl")
    before = tile.image.copy()

    draw_tile(tile, None, None)

    assert ImageChops.difference(tile.image, before).getbbox()
    assert nothing_text("pl") == "Nic nie gra"
    assert nothing_text("xx") == NOTHING["en"]
