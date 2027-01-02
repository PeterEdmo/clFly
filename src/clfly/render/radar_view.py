"""Nearby airspace radar visualization using Braille/ASCII canvases."""

from __future__ import annotations

from rich.console import Console, Group, RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from clfly.coastlines import load_coastlines
from clfly.geo import dest_point, fit_viewport
from clfly.models import AirspaceSnapshot, Coord, NearbyAircraft, decode_db_flags
from clfly.providers.base import NM_TO_KM
from clfly.render.canvas import AsciiCanvas, BrailleCanvas
from clfly.render.dashboard import (
    KM_TO_NM,
    KMH_TO_KT,
    M_TO_FT,
    compass_cardinal,
    format_coord,
    format_distance,
)
from clfly.render.map_view import _draw_graticule, _draw_polyline, heading_glyph


def _aircraft_style(ac: NearbyAircraft) -> str:
    if ac.is_emergency:
        return "bold bright_red"
    if ac.db_flags and (ac.db_flags & 1):
        return "bold bright_white"
    if ac.is_ground:
        return "bright_cyan"
    if ac.altitude_m is None:
        return "bright_yellow"
    if ac.altitude_m < 3048.0:  # < 10,000 ft
        return "green"
    if ac.altitude_m < 8534.4:  # < 28,000 ft
        return "yellow"
    return "bright_magenta"


def _format_alt_compact(ac: NearbyAircraft, units: str) -> str:
    if ac.is_ground:
        return "GND"
    if ac.altitude_m is None:
        return "—"
    if units == "metric":
        if ac.altitude_m >= 1000.0:
            return f"{ac.altitude_m / 1000.0:.1f}km"
        return f"{ac.altitude_m:,.0f}m"
    feet = ac.altitude_m * M_TO_FT
    if feet >= 18000.0:
        return f"FL{round(feet / 100.0):03d}"
    return f"{feet:,.0f}"


def _format_spd_compact(speed_kmh: float | None, units: str) -> str:
    if speed_kmh is None:
        return "—"
    if units == "metric":
        return f"{speed_kmh:,.0f}"
    return f"{speed_kmh * KMH_TO_KT:,.0f}"


def _ring_coords(center: Coord, radius_km: float, steps: int = 72) -> list[Coord]:
    return [dest_point(center, (360.0 * i) / steps, radius_km) for i in range(steps + 1)]


def render_radar_map(
    snapshot: AirspaceSnapshot,
    width: int,
    height: int,
    *,
    ascii_mode: bool = False,
    show_grid: bool = True,
    max_labels: int = 10,
) -> Text:
    """Render coastline backdrop, geodesic range rings, center pin, and nearby aircraft."""
    canvas: BrailleCanvas | AsciiCanvas = (
        AsciiCanvas(width, height) if ascii_mode else BrailleCanvas(width, height)
    )
    radius_km = snapshot.radius_nm * NM_TO_KM
    frame_pts = [
        snapshot.center,
        dest_point(snapshot.center, 0.0, radius_km),
        dest_point(snapshot.center, 90.0, radius_km),
        dest_point(snapshot.center, 180.0, radius_km),
        dest_point(snapshot.center, 270.0, radius_km),
    ]
    vp = fit_viewport(
        frame_pts,
        canvas.pixel_w,
        canvas.pixel_h,
        padding=0.10,
        min_span_deg=0.4,
        y_aspect=canvas.y_aspect,
    )

    if show_grid:
        _draw_graticule(canvas, vp)

    coast_style = "dim green" if ascii_mode else "green"
    for line in load_coastlines():
        _draw_polyline(canvas, vp, line, coast_style, priority=1, char=".")

    # Geodesic 50% and 100% range rings
    _draw_polyline(
        canvas,
        vp,
        _ring_coords(snapshot.center, radius_km * 0.5),
        "grey37",
        priority=1,
        dashed=True,
        char=".",
    )
    _draw_polyline(
        canvas,
        vp,
        _ring_coords(snapshot.center, radius_km),
        "bright_black",
        priority=2,
        dashed=True,
        char="-",
    )

    # Center marker (label placed after aircraft glyphs so markers never overwrite it)
    cx, cy = vp.project(snapshot.center)
    ccol, crow = canvas.pixel_to_cell(cx, cy)
    center_glyph = "+" if ascii_mode else "◉"
    canvas.place_glyph(ccol, crow, center_glyph, "bold bright_green", protect=True)

    # Aircraft markers (draw furthest first so priority/closest win cell collisions)
    placed_labels: list[tuple[int, int, NearbyAircraft]] = []
    for ac in reversed(snapshot.aircraft):
        coord = Coord(lat=ac.lat, lon=ac.lon)
        if not vp.in_bounds(coord):
            continue
        ax, ay = vp.project(coord)
        acol, arow = canvas.pixel_to_cell(ax, ay)
        if (acol, arow) == (ccol, crow):
            continue
        glyph = heading_glyph(ac.heading_deg, ascii_mode=ascii_mode)
        style = _aircraft_style(ac)
        canvas.place_glyph(acol, arow, glyph, style, protect=True)
        placed_labels.append((acol, arow, ac))

    # Place center label first among labels so it yields to aircraft glyphs but beats callsign labels
    canvas.place_label(ccol, crow, snapshot.center_label, "bold bright_green")

    # Label emergencies and closest aircraft first without clobbering markers or center label
    placed_labels.sort(key=lambda item: (0 if item[2].is_emergency else 1, item[2].distance_km))
    labeled = 0
    for acol, arow, ac in placed_labels:
        if labeled >= max_labels:
            break
        short_label = ac.display_ident[:8]
        if canvas.place_label(acol, arow, short_label, _aircraft_style(ac)):
            labeled += 1

    return canvas.to_rich_text()


def _build_radar_header(snapshot: AirspaceSnapshot) -> Text:
    header = Text()
    header.append(f" RADAR {snapshot.center_label}", style="bold white")
    header.append(f"  ·  {snapshot.radius_nm:.0f} nm radius", style="cyan")
    header.append(f"  ·  {format_coord(snapshot.center.lat, snapshot.center.lon)}", style="dim")
    header.append("  ")
    header.append(f" {len(snapshot.aircraft)} AIRCRAFT ", style="bold black on bright_white")
    emerg_count = sum(1 for ac in snapshot.aircraft if ac.is_emergency)
    if emerg_count:
        header.append(" ")
        header.append(f" {emerg_count} EMERG ", style="bold white on red")
    header.append(" ")
    header.append(f" {snapshot.provider.upper()} ", style="bold black on bright_green")
    return header


def _build_radar_table(
    snapshot: AirspaceSnapshot,
    *,
    units: str,
    max_rows: int,
) -> Panel:
    spd_unit = "km/h" if units == "metric" else "kt"
    dist_unit = "km" if units == "metric" else "nm"
    table = Table(expand=True, box=None, pad_edge=False, padding=(0, 1))
    table.add_column("Ident", style="bold", no_wrap=True)
    table.add_column("Type", style="dim", no_wrap=True)
    table.add_column("Alt", justify="right", no_wrap=True)
    table.add_column("Spd", justify="right", no_wrap=True)
    table.add_column("Hdg", justify="right", no_wrap=True)
    table.add_column("Dist", justify="right", no_wrap=True)
    table.add_column("Brg", style="dim", no_wrap=True)
    table.add_column("Sqk", style="dim", no_wrap=True)
    table.add_column("Flg", no_wrap=True)

    shown = snapshot.aircraft[:max_rows]
    for ac in shown:
        dist_val = ac.distance_km if units == "metric" else ac.distance_km * KM_TO_NM
        hdg_str = f"{ac.heading_deg:.0f}°" if ac.heading_deg is not None else "—"
        flags = decode_db_flags(ac.db_flags)
        if ac.is_emergency and "EMERG" not in flags:
            flags.insert(0, "EMERG")
        flag_str = ",".join(flags) if flags else ""
        row_style = "bold red" if ac.is_emergency else ""
        table.add_row(
            ac.display_ident,
            ac.aircraft_type or "—",
            _format_alt_compact(ac, units),
            _format_spd_compact(ac.speed_kmh, units),
            hdg_str,
            f"{dist_val:.1f}",
            compass_cardinal(ac.bearing_deg),
            ac.squawk or "—",
            flag_str,
            style=row_style,
        )

    if not shown:
        table.add_row("[dim]No aircraft reporting coordinates[/dim]", "", "", "", "", "", "", "", "")

    total = max(snapshot.total_seen, len(snapshot.aircraft))
    footer = Text(
        f"Showing {len(shown)} of {len(snapshot.aircraft)} ({total} seen) · "
        f"{format_distance(snapshot.radius_nm * NM_TO_KM, units)} · {spd_unit}/{dist_unit} · "
        f"{snapshot.captured_at.strftime('%H:%M:%S UTC')}",
        style="dim",
    )
    return Panel(Group(table, footer), title="Nearby Traffic", border_style="cyan")


def build_radar_dashboard(
    snapshot: AirspaceSnapshot,
    console: Console,
    *,
    ascii_mode: bool = False,
    units: str = "aviation",
    show_grid: bool = True,
    map_width: int | None = None,
    map_height: int | None = None,
    max_rows: int = 18,
) -> RenderableType:
    """Compose the nearby airspace radar map and traffic table."""
    term_w = max(60, console.width)
    wide = term_w >= 120

    if wide:
        auto_map_w = max(36, int(term_w * 0.46) - 4)
        auto_map_h = max(16, min(26, console.height - 8))
    else:
        auto_map_w = max(36, term_w - 4)
        auto_map_h = max(14, min(20, console.height // 2))

    mw = max(20, map_width) if map_width else auto_map_w
    mh = max(8, map_height) if map_height else auto_map_h

    radar_text = render_radar_map(
        snapshot,
        mw,
        mh,
        ascii_mode=ascii_mode,
        show_grid=show_grid,
    )
    legend = Text()
    legend.append("◉ " if not ascii_mode else "+ ", style="bold bright_green")
    legend.append("Center  ", style="dim")
    legend.append("▲ " if not ascii_mode else "^ ", style="bright_cyan")
    legend.append("GND  ", style="dim")
    legend.append("▲ " if not ascii_mode else "^ ", style="green")
    legend.append("<10k  ", style="dim")
    legend.append("▲ " if not ascii_mode else "^ ", style="yellow")
    legend.append("10–28k  ", style="dim")
    legend.append("▲ " if not ascii_mode else "^ ", style="bright_magenta")
    legend.append("≥28k  ", style="dim")
    legend.append("▲ " if not ascii_mode else "^ ", style="bold bright_white")
    legend.append("MIL  ", style="dim")
    legend.append("▲ " if not ascii_mode else "^ ", style="bold bright_red")
    legend.append("EMERG  ", style="dim")
    legend.append("┄ ", style="bright_black")
    legend.append(f"{snapshot.radius_nm * 0.5:.0f}/{snapshot.radius_nm:.0f} nm rings", style="dim")

    map_title = "Airspace Radar (ASCII)" if ascii_mode else "Airspace Radar"
    map_panel = Panel(
        Group(radar_text, legend),
        title=map_title,
        border_style="blue",
        padding=(0, 1),
    )
    table_panel = _build_radar_table(snapshot, units=units, max_rows=max_rows)

    items: list[RenderableType] = [_build_radar_header(snapshot)]
    if snapshot.fallback_notes:
        note = Text("Note: ", style="bold yellow")
        note.append(" · ".join(snapshot.fallback_notes), style="dim yellow")
        items.append(note)

    if wide:
        layout = Table.grid(expand=True)
        layout.add_column(ratio=46)
        layout.add_column(ratio=54)
        layout.add_row(map_panel, table_panel)
        items.append(layout)
    else:
        items.append(map_panel)
        items.append(table_panel)

    return Group(*items)
