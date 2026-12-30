"""Pure-Python Braille (2x4 subpixels/cell) and ASCII terminal canvases."""

from __future__ import annotations

from rich.text import Text

# Unicode Braille dot bit layout (row 0..3, col 0..1)
_BRAILLE_BITS: tuple[tuple[int, int], ...] = (
    (0x01, 0x08),
    (0x02, 0x10),
    (0x04, 0x20),
    (0x40, 0x80),
)
_BRAILLE_BASE = 0x2800


def _bresenham(x0: int, y0: int, x1: int, y1: int):
    dx = abs(x1 - x0)
    dy = -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    x, y = x0, y0
    while True:
        yield x, y
        if x == x1 and y == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x += sx
        if e2 <= dx:
            err += dx
            y += sy


class _BaseCanvas:
    def __init__(self, width_chars: int, height_chars: int, pixel_w: int, pixel_h: int) -> None:
        self.width_chars = max(10, int(width_chars))
        self.height_chars = max(4, int(height_chars))
        self.pixel_w = pixel_w
        self.pixel_h = pixel_h
        self._overlay_chars: dict[tuple[int, int], tuple[str, str]] = {}
        self._protected: set[tuple[int, int]] = set()

    def set_pixel(self, x: int, y: int, style: str, priority: int = 1, char: str = ".") -> None:
        raise NotImplementedError

    def draw_line(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        style: str,
        priority: int = 1,
        *,
        dashed: bool = False,
        dash_period: int = 6,
        dash_on: int = 3,
        char: str = "*",
    ) -> None:
        ix0, iy0 = round(x0), round(y0)
        ix1, iy1 = round(x1), round(y1)
        # Skip segments completely outside the canvas
        if (ix0 < 0 and ix1 < 0) or (ix0 >= self.pixel_w and ix1 >= self.pixel_w):
            return
        if (iy0 < 0 and iy1 < 0) or (iy0 >= self.pixel_h and iy1 >= self.pixel_h):
            return
        for idx, (x, y) in enumerate(_bresenham(ix0, iy0, ix1, iy1)):
            if dashed and (idx % dash_period) >= dash_on:
                continue
            if 0 <= x < self.pixel_w and 0 <= y < self.pixel_h:
                self.set_pixel(x, y, style, priority=priority, char=char)

    def place_glyph(
        self,
        col: int,
        row: int,
        glyph: str,
        style: str,
        *,
        protect: bool = True,
    ) -> bool:
        if not (0 <= col < self.width_chars and 0 <= row < self.height_chars):
            return False
        self._overlay_chars[(col, row)] = (glyph, style)
        if protect:
            self._protected.add((col, row))
        return True

    def place_label(
        self,
        anchor_col: int,
        anchor_row: int,
        label: str,
        style: str,
    ) -> bool:
        """Place a short label near (anchor_col, anchor_row) without clobbering markers."""
        if not label:
            return False
        length = len(label)
        candidates = (
            (anchor_col + 1, anchor_row, f" {label}"),
            (anchor_col - length - 1, anchor_row, f"{label} "),
            (anchor_col - length // 2, anchor_row - 1, label),
            (anchor_col - length // 2, anchor_row + 1, label),
            (anchor_col + 1, anchor_row - 1, label),
            (anchor_col + 1, anchor_row + 1, label),
            (anchor_col - length, anchor_row - 1, label),
            (anchor_col - length, anchor_row + 1, label),
        )
        for start_col, row, text in candidates:
            tlen = len(text)
            if row < 0 or row >= self.height_chars:
                continue
            if start_col < 0 or start_col + tlen > self.width_chars:
                continue
            if any((start_col + i, row) in self._protected for i in range(tlen)):
                continue
            for i, ch in enumerate(text):
                self._overlay_chars[(start_col + i, row)] = (ch, style)
                self._protected.add((start_col + i, row))
            return True
        return False

    def to_rich_text(self) -> Text:
        raise NotImplementedError


class BrailleCanvas(_BaseCanvas):
    """High-resolution Unicode Braille canvas (2x4 subpixels per terminal cell)."""

    y_aspect = 1.0

    def __init__(self, width_chars: int, height_chars: int) -> None:
        w = max(10, int(width_chars))
        h = max(4, int(height_chars))
        super().__init__(w, h, w * 2, h * 4)
        self._bits = [[0] * w for _ in range(h)]
        self._priorities = [[-1] * w for _ in range(h)]
        self._styles: list[list[str | None]] = [[None] * w for _ in range(h)]

    def set_pixel(self, x: int, y: int, style: str, priority: int = 1, char: str = ".") -> None:
        del char
        if not (0 <= x < self.pixel_w and 0 <= y < self.pixel_h):
            return
        col = x >> 1
        row = y >> 2
        self._bits[row][col] |= _BRAILLE_BITS[y & 3][x & 1]
        if priority >= self._priorities[row][col]:
            self._priorities[row][col] = priority
            self._styles[row][col] = style

    def pixel_to_cell(self, x: float, y: float) -> tuple[int, int]:
        col = min(self.width_chars - 1, max(0, round(x) >> 1))
        row = min(self.height_chars - 1, max(0, round(y) >> 2))
        return (col, row)

    def to_rich_text(self) -> Text:
        text = Text(no_wrap=True)
        for row in range(self.height_chars):
            if row > 0:
                text.append("\n")
            run_chars: list[str] = []
            run_style: str | None = None

            def _flush() -> None:
                if run_chars:
                    text.append("".join(run_chars), style=run_style or "")
                    run_chars.clear()

            for col in range(self.width_chars):
                overlay = self._overlay_chars.get((col, row))
                if overlay is not None:
                    ch, style = overlay
                else:
                    bits = self._bits[row][col]
                    ch = chr(_BRAILLE_BASE | bits) if bits else " "
                    style = self._styles[row][col] if bits else None
                if style != run_style:
                    _flush()
                    run_style = style
                run_chars.append(ch)
            _flush()
        return text


class AsciiCanvas(_BaseCanvas):
    """Fallback 1x1 character canvas for terminals without Braille glyph support."""

    y_aspect = 0.5

    def __init__(self, width_chars: int, height_chars: int) -> None:
        w = max(10, int(width_chars))
        h = max(4, int(height_chars))
        super().__init__(w, h, w, h)
        self._chars = [[" "] * w for _ in range(h)]
        self._priorities = [[-1] * w for _ in range(h)]
        self._styles: list[list[str | None]] = [[None] * w for _ in range(h)]

    def set_pixel(self, x: int, y: int, style: str, priority: int = 1, char: str = ".") -> None:
        if not (0 <= x < self.pixel_w and 0 <= y < self.pixel_h):
            return
        if priority >= self._priorities[y][x]:
            self._priorities[y][x] = priority
            self._chars[y][x] = char
            self._styles[y][x] = style

    def pixel_to_cell(self, x: float, y: float) -> tuple[int, int]:
        col = min(self.width_chars - 1, max(0, round(x)))
        row = min(self.height_chars - 1, max(0, round(y)))
        return (col, row)

    def to_rich_text(self) -> Text:
        text = Text(no_wrap=True)
        for row in range(self.height_chars):
            if row > 0:
                text.append("\n")
            run_chars: list[str] = []
            run_style: str | None = None

            def _flush() -> None:
                if run_chars:
                    text.append("".join(run_chars), style=run_style or "")
                    run_chars.clear()

            for col in range(self.width_chars):
                overlay = self._overlay_chars.get((col, row))
                if overlay is not None:
                    ch, style = overlay
                else:
                    ch = self._chars[row][col]
                    style = self._styles[row][col] if ch != " " else None
                if style != run_style:
                    _flush()
                    run_style = style
                run_chars.append(ch)
            _flush()
        return text
