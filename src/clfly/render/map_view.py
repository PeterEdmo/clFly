"""Flight path and coastline map rendering onto Braille/ASCII canvases."""

from __future__ import annotations

import math

from rich.text import Text

from clfly.coastlines import load_coastlines
from clfly.geo import Viewport, fit_viewport, great_circle_points, slerp_coord, unwrap_lon
from clfly.models import Coord, TrackedFlight
from clfly.render.canvas import AsciiCanvas, BrailleCanvas

# Single-cell directional triangles binned clockwise from North (0 deg)
_UNICODE_HEADINGS: tuple[str, ...] = ("▲", "◥", "▶", "◢", "▼", "◣", "◀", "◤")
_ASCII_HEADINGS: tuple[str, ...] = ("^", "^", ">", "v", "v", "v", "<", "^")

_SOURCE_STYLES: dict[str, str] = {
    "live": "bold bright_yellow",
    "ground": "bold bright_cyan",
    "estimated": "bold magenta",
    "scheduled": "bold green",
    "landed": "bold bright_red",
}


def heading_glyph(heading_deg: float | None, *, ascii_mode: bool = False) -> str:
    if heading_deg is None:
        return "*" if ascii_mode else "◆"
    idx = int(((heading_deg % 360.0) + 22.5) // 45.0) % 8
    return _ASCII_HEADINGS[idx] if ascii_mode else _UNICODE_HEADINGS[idx]


def _nice_grid_step(span_deg: float) -> float:
    target = span_deg / 5.0
    for step in (1.0, 2.0, 5.0, 10.0, 15.0, 20.0, 30.0, 45.0):
        if step >= target:
            return step
    return 60.0


def _draw_graticule(canvas: BrailleCanvas | AsciiCanvas, vp: Viewport) -> None:
    lat_step = _nice_grid_step(vp.span_lat)
    lon_step = _nice_grid_step(vp.span_lon)

    first_lat = math.ceil(vp.min_lat / lat_step) * lat_step
    lat = first_lat
    while lat <= vp.max_lat:
        if -85.0 <= lat <= 85.0:
            _, y = vp.project(Coord(lat=lat, lon=vp.center_lon))
            iy = round(y)
            if 0 <= iy < canvas.pixel_h:
                for x in range(0, canvas.pixel_w, 12 if isinstance(canvas, BrailleCanvas) else 4):
                    canvas.set_pixel(x, iy, "grey23", priority=0, char=".")
        lat += lat_step

    first_lon = math.ceil(vp.min_lon / lon_step) * lon_step
    lon = first_lon
    while lon <= vp.max_lon:
        norm_lon = ((lon + 180.0) % 360.0) - 180.0
        x, _ = vp.project(Coord(lat=vp.center_lat, lon=norm_lon))
        ix = round(x)
        if 0 <= ix < canvas.pixel_w:
            for y in range(0, canvas.pixel_h, 12 if isinstance(canvas, BrailleCanvas) else 3):
                canvas.set_pixel(ix, y, "grey23", priority=0, char=".")
        lon += lon_step


def _draw_polyline(
    canvas: BrailleCanvas | AsciiCanvas,
    vp: Viewport,
    points: list[Coord],
    style: str,
    priority: int,
    *,
    dashed: bool = False,
    char: str = ".",
) -> None:
    if len(points) < 2:
        return
    prev = points[0]
    for cur in points[1:]:
        # Avoid horizontal wraparound jumps across the opposite side of the viewport
        if abs(unwrap_lon(cur.lon, vp.center_lon) - unwrap_lon(prev.lon, vp.center_lon)) > 170.0:
            prev = cur
            continue
        if not (vp.in_bounds(prev, margin_deg=5.0) or vp.in_bounds(cur, margin_deg=5.0)):
            prev = cur
            continue
        x0, y0 = vp.project(prev)
        x1, y1 = vp.project(cur)
        canvas.draw_line(
            x0,
            y0,
            x1,
            y1,
            style,
            priority=priority,
            dashed=dashed,
            dash_period=6 if isinstance(canvas, BrailleCanvas) else 4,
            dash_on=3 if isinstance(canvas, BrailleCanvas) else 2,
            char=char,
        )
        prev = cur


def _frame_coords(flight: TrackedFlight) -> tuple[list[Coord], float]:
    coords: list[Coord] = []
    if flight.departure.coord:
        coords.append(flight.departure.coord)
    if flight.arrival.coord:
        coords.append(flight.arrival.coord)
    if flight.position.coord:
        coords.append(flight.position.coord)
    if flight.track:
        # Sample track points so long tracks still frame cleanly
        step = max(1, len(flight.track) // 40)
        coords.extend(tp.coord for tp in flight.track[::step])
    # Also include mid-route great-circle points so polar arcs aren't clipped
    if flight.departure.coord and flight.arrival.coord:
        for frac in (0.25, 0.5, 0.75):
            coords.append(slerp_coord(flight.departure.coord, flight.arrival.coord, frac))

    min_span = 12.0 if (flight.position.coord and not (flight.departure.coord and flight.arrival.coord)) else 6.0
    return coords, min_span


def render_flight_map(
    flight: TrackedFlight,
    width: int,
    height: int,
    *,
    ascii_mode: bool = False,
    show_grid: bool = True,
) -> Text:
    """Render coastlines, flight route/track, airports, and aircraft marker."""
    canvas: BrailleCanvas | AsciiCanvas = (
        AsciiCanvas(width, height) if ascii_mode else BrailleCanvas(width, height)
    )
    coords, min_span = _frame_coords(flight)
    vp = fit_viewport(
        coords,
        canvas.pixel_w,
        canvas.pixel_h,
        padding=0.18,
        min_span_deg=min_span,
        y_aspect=canvas.y_aspect,
    )

    # Layer 0: subtle graticule
    if show_grid:
        _draw_graticule(canvas, vp)

    # Layer 1: coastlines
    coast_style = "green" if not ascii_mode else "dim green"
    for line in load_coastlines():
        _draw_polyline(canvas, vp, line, coast_style, priority=1, char=".")

    dep_coord = flight.departure.coord
    arr_coord = flight.arrival.coord
    pos_coord = flight.position.coord

    # Layer 2 & 3: flight path (actual flown track when available + great-circle arcs)
    if flight.track and len(flight.track) >= 2:
        track_coords = [tp.coord for tp in flight.track]
        if dep_coord:
            track_coords = [dep_coord, *track_coords]
        _draw_polyline(canvas, vp, track_coords, "bright_cyan", priority=3, char="=")
        if pos_coord and arr_coord and flight.position.source != "landed":
            remaining_arc = great_circle_points(pos_coord, arr_coord, n=64)
            _draw_polyline(
                canvas, vp, remaining_arc, "bright_black", priority=2, dashed=True, char="-"
            )
    elif dep_coord and arr_coord:
        progress = flight.position.progress
        if progress is None:
            arc = great_circle_points(dep_coord, arr_coord, n=96)
            _draw_polyline(canvas, vp, arc, "bright_black", priority=2, dashed=True, char="-")
        else:
            split_idx = max(0, min(95, round(progress * 95)))
            arc = great_circle_points(dep_coord, arr_coord, n=96)
            if split_idx > 0:
                _draw_polyline(
                    canvas, vp, arc[: split_idx + 1], "bright_cyan", priority=3, char="="
                )
            if split_idx < 95:
                _draw_polyline(
                    canvas,
                    vp,
                    arc[split_idx:],
                    "bright_black",
                    priority=2,
                    dashed=True,
                    char="-",
                )

    # Layer 4: airport & aircraft markers (protect aircraft marker first so labels yield to it)
    if pos_coord:
        px, py = vp.project(pos_coord)
        pcol, prow = canvas.pixel_to_cell(px, py)
        glyph = heading_glyph(flight.position.heading_deg, ascii_mode=ascii_mode)
        style = _SOURCE_STYLES.get(flight.position.source, "bold yellow")
        canvas.place_glyph(pcol, prow, glyph, style, protect=True)

    dep_marker = "O" if ascii_mode else "◉"
    arr_marker = "X" if ascii_mode else "◉"

    if dep_coord:
        dx, dy = vp.project(dep_coord)
        dcol, drow = canvas.pixel_to_cell(dx, dy)
        if not (pos_coord and (dcol, drow) == canvas.pixel_to_cell(*vp.project(pos_coord))):
            canvas.place_glyph(dcol, drow, dep_marker, "bold bright_green", protect=True)
        canvas.place_label(dcol, drow, flight.departure.display_code, "bold bright_green")

    if arr_coord:
        ax, ay = vp.project(arr_coord)
        acol, arow = canvas.pixel_to_cell(ax, ay)
        if not (pos_coord and (acol, arow) == canvas.pixel_to_cell(*vp.project(pos_coord))):
            canvas.place_glyph(acol, arow, arr_marker, "bold bright_red", protect=True)
        canvas.place_label(acol, arow, flight.arrival.display_code, "bold bright_red")

    return canvas.to_rich_text()
