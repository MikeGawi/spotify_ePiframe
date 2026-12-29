"""The pictures of the plugin.

- :func:`screen_picture` (mode ``screen``): the cover in the middle of the whole
  display on its blurred, darker copy, the title and the artist below it, inside
  the safe margins (also readable on black and white e-Paper: white text with a
  black outline);
- :func:`draw_tile` (mode ``tile``): the cover and the texts in the tile, with
  ePiframe's drawing kit (the theme of the tile, readable sizes).
"""

from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from epiframe import fonts
from epiframe.processing.orientation import SafeMargins
from epiframe.tiles.model import Tile
from epiframe.tiles.paint import MIN_TEXT, Box, Painter, shorten
from epiframe.tiles.theme import Ink

Size = tuple[int, int]

PADDING = 0.05  # of the shorter side of the display
TITLE = 0.1  # the size of the title, of the shorter side of the safe area
ARTIST = 0.7  # the size of the artist, of the title
LINE = 1.3  # the height of a line, of its size
BLUR = 40  # the blur of the background: a part of the longer side
DARKER = 0.55  # the brightness of the background
EMPTY = (32, 32, 32)  # the background without a cover
WHITE, BLACK = (255, 255, 255), (0, 0, 0)
OUTLINE = 12  # 1 px of the outline per 12 px of the text
SHRINK = 0.5  # a long text gets so much smaller before it is shortened
WIDE = 1.6  # a tile this much wider than high: the cover at the left
COVER_PART = 0.68  # of the height of a tall tile: the cover
TEXTS_PART = 0.5  # the most height of the texts under the cover, of its width
SMALLEST_COVER = 24  # px: a smaller one isn't drawn
NOTHING = {
    "en": "Nothing playing",
    "pl": "Nic nie gra",
    "de": "Keine Wiedergabe",
    "fr": "Aucune lecture",
    "es": "Nada en reproducción",
    "it": "Nessuna riproduzione",
    "nl": "Er speelt niets",
    "pt": "Nada a tocar",
    "cs": "Nic nehraje",
}


def open_cover(path: Path | None) -> Image.Image | None:
    """The cover image (``None``: none, or a damaged file)."""
    if path is None:
        return None
    try:
        with Image.open(path) as image:
            return image.convert("RGB")
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ screen


def background(cover: Image.Image | None, size: Size) -> Image.Image:
    """The cover filling ``size``, blurred and darker (plain without it)."""
    if cover is None:
        return Image.new("RGB", size, EMPTY)
    filled = ImageOps.fit(cover, size).filter(
        ImageFilter.GaussianBlur(max(size) / BLUR)
    )
    return ImageEnhance.Brightness(filled).enhance(DARKER)


@dataclass(frozen=True)
class Line:
    text: str
    size: int
    bold: bool = False


def _font(line: Line, width: int) -> ImageFont.FreeTypeFont:
    """The font of ``line``: smaller (down to :data:`SHRINK` of its size) when
    the text is too long for ``width``."""
    smallest = max(MIN_TEXT, round(line.size * SHRINK))
    for size in range(max(smallest, line.size), smallest, -1):
        font = fonts.text_font(size, line.bold)
        if font.getlength(line.text) + 2 * _stroke(font) <= width:
            return font
    return fonts.text_font(smallest, line.bold)


def _stroke(font: ImageFont.FreeTypeFont) -> int:
    return max(1, round(font.size / OUTLINE))


def _text(
    draw: ImageDraw.ImageDraw, place: tuple[float, float], line: Line, width: int
) -> int:
    """``line`` with its middle top at ``place``: smaller, then shortened to fit
    ``width``; return the size of its font."""
    font = _font(line, width)
    stroke = _stroke(font)
    text = shorten(line.text, font, width - 2 * stroke)
    draw.text(place, text, WHITE, font, "ma", stroke_width=stroke, stroke_fill=BLACK)
    return int(font.size)


def screen_picture(
    cover: Image.Image | None,
    title: str,
    artist: str,
    size: Size,
    margins: SafeMargins,
) -> Image.Image:
    """The picture of the whole display (``size`` as the viewer sees it)."""
    image = background(cover, size)
    padding = round(min(size) * PADDING)
    left, top, right, bottom = margins.bounds(size, padding)
    width, height = right - left, bottom - top
    title_size = round(min(width, height) * TITLE)
    artist_size = round(title_size * ARTIST)
    texts = round(title_size * LINE + artist_size * LINE)
    gap = round(title_size * LINE / 2)
    side = max(0, min(width, height - texts - gap))
    first = top + (height - side - gap - texts) // 2
    middle = (left + right) / 2
    if cover is not None and side:
        place = (round(middle - side / 2), first)
        image.paste(ImageOps.fit(cover, (side, side)), place)
    draw = ImageDraw.Draw(image)
    below = first + side + gap
    used = _text(draw, (middle, below), Line(title, title_size, bold=True), width)
    artist_place = (middle, below + round(title_size * LINE))
    smaller = min(artist_size, round(used * ARTIST))  # never bigger than the title
    _text(draw, artist_place, Line(artist, max(MIN_TEXT, smaller)), width)
    return image


# -------------------------------------------------------------------- tile


def nothing_text(language: str) -> str:
    return NOTHING.get(language, NOTHING["en"])


def _paste(
    paint: Painter, cover: Image.Image | None, place: tuple[int, int], side: int
) -> int:
    """The cover at ``place`` (dithered like the photo); return its side (0: not
    drawn)."""
    if cover is None or side < SMALLEST_COVER:
        return 0
    left, top = place
    paint.picture(cover, (left, top, left + side, top + side))
    return side


def _texts(paint: Painter, box: Box, title: str, artist: str) -> None:
    """The title (bold) over the artist (smaller) in ``box``."""
    left, top, right, bottom = box
    middle = (top + bottom) // 2
    size = paint.fit(
        (left, top, right, middle),
        title,
        bold=True,
        largest=paint.scaled(0.2),
        center=False,
    )
    paint.fit(
        (left, middle, right, bottom),
        artist,
        ink=Ink.MUTED,
        largest=max(MIN_TEXT, round(size * ARTIST)),
        center=False,
    )


def draw_tile(
    tile: Tile,
    track: tuple[str, str] | None,
    cover: Image.Image | None,
) -> None:
    """``track`` (the title and the artist; ``None``: nothing plays) in ``tile``."""
    paint = Painter(tile)
    paint.card()
    left, top, right, bottom = paint.inner
    if track is None:
        paint.fit(
            paint.inner,
            nothing_text(tile.language),
            ink=Ink.MUTED,
            largest=paint.scaled(0.2),
        )
        return
    title, artist = track
    width, height = right - left, bottom - top
    gap = paint.padding
    if width >= WIDE * height:
        side = _paste(paint, cover, (left, top), height)
        _texts(paint, (left + (side and side + gap), top, right, bottom), title, artist)
        return
    side = min(width, round(height * COVER_PART))
    texts = min(height - side - gap, round(width * TEXTS_PART))
    # a tall tile (cells, ePiframe 2.6): the cover and the texts in the middle
    start = top + max(0, (height - side - gap - texts) // 2)
    side = _paste(paint, cover, (left + (width - side) // 2, start), side)
    if not side:
        start, texts = top, height
    texts_top = start + (side and side + gap)
    _texts(paint, (left, texts_top, right, texts_top + texts), title, artist)
