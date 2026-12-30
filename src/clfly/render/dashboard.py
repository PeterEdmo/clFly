"""Rich terminal dashboard composing the flight map and telemetry panels."""

from __future__ import annotations

from datetime import UTC, datetime

from rich.console import Console, Group, RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from clfly.models import AirportInfo, TrackedFlight
from clfly.render.map_view import render_flight_map

KM_TO_NM = 0.539957
KMH_TO_KT = 0.539957
M_TO_FT = 3.28084
MPS_TO_FPM = 196.8504

_PROVIDER_STYLES: dict[str, tuple[str, str]] = {
    "aeroapi": ("AEROAPI", "bold black on bright_cyan"),
    "aviationstack": ("AVIATIONSTACK", "bold black on bright_blue"),
    "adsblol": ("ADSB.LOL", "bold black on bright_green"),
    "demo": ("DEMO", "bold black on bright_yellow"),
}

_SOURCE_BADGES: dict[str, tuple[str, str]] = {
    "live": ("LIVE", "bold bright_yellow"),
    "ground": ("GROUND", "bold bright_cyan"),
    "estimated": ("ESTIMATED", "bold magenta"),
    "scheduled": ("SCHEDULED", "bold green"),
    "landed": ("LANDED", "bold bright_red"),
}

_COMPASS: tuple[str, ...] = (
    "N",
    "NNE",
    "NE",
    "ENE",
    "E",
    "ESE",
    "SE",
    "SSE",
    "S",
    "SSW",
    "SW",
    "WSW",
    "W",
    "WNW",
    "NW",
    "NNW",
)


def compass_cardinal(deg: float) -> str:
    idx = int(((deg % 360.0) + 11.25) // 22.5) % 16
    return _COMPASS[idx]


def format_distance(km: float | None, units: str) -> str:
    if km is None:
        return "—"
    if units == "metric":
        return f"{km:,.0f} km"
    return f"{km * KM_TO_NM:,.0f} nm"


def format_speed(kmh: float | None, units: str) -> str:
    if kmh is None:
        return "—"
    if units == "metric":
        return f"{kmh:,.0f} km/h"
    return f"{kmh * KMH_TO_KT:,.0f} kt"


def format_altitude(meters: float | None, units: str) -> str:
    if meters is None:
        return "—"
    if units == "metric":
        return f"{meters:,.0f} m"
    feet = meters * M_TO_FT
    if feet >= 18000:
        fl = round(feet / 100.0)
        return f"{feet:,.0f} ft (FL{fl:03d})"
    return f"{feet:,.0f} ft"


def format_vertical_speed(mps: float | None, units: str, trend: str | None = None) -> str:
    if mps is None:
        if trend == "climbing":
            return "↑ Climbing"
        if trend == "descending":
            return "↓ Descending"
        if trend == "level":
            return "→ Level"
        return "—"
    arrow = "↑" if mps > 0.25 else ("↓" if mps < -0.25 else "→")
    if units == "metric":
        return f"{arrow} {mps:+.1f} m/s"
    return f"{arrow} {mps * MPS_TO_FPM:+,.0f} fpm"


def format_coord(lat: float, lon: float) -> str:
    ns = "N" if lat >= 0 else "S"
    ew = "E" if lon >= 0 else "W"
    return f"{abs(lat):.2f}°{ns}, {abs(lon):.2f}°{ew}"


def format_age(dt: datetime | None, *, now: datetime | None = None) -> str:
    if dt is None:
        return "—"
    ref = now or datetime.now(UTC)
    ts = dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    delta = int((ref - ts).total_seconds())
    if delta < 0:
        return "just now"
    if delta < 60:
        return f"{delta}s ago"
    if delta < 3600:
        return f"{delta // 60}m ago"
    return f"{delta // 3600}h {(delta % 3600) // 60}m ago"


def _format_time(ap: AirportInfo) -> str:
    dt = ap.actual or ap.estimated or ap.scheduled
    if dt is None:
        return "—"
    label = "ACT" if ap.actual else ("EST" if ap.estimated else "SCH")
    ts = dt.astimezone(UTC).strftime("%H:%M UTC")
    delay = ""
    if ap.delay_minutes is not None and ap.delay_minutes >= 1:
        delay = f" [red]+{ap.delay_minutes}m[/red]"
    elif ap.delay_minutes is not None and ap.delay_minutes <= -1:
        delay = f" [green]{ap.delay_minutes}m[/green]"
    return f"{ts} [dim]{label}[/dim]{delay}"


def _progress_bar(flight: TrackedFlight, width: int = 24, *, units: str, ascii_mode: bool) -> Text:
    pos = flight.position
    pct = 0.0 if pos.progress is None else min(1.0, max(0.0, pos.progress))
    done_ch = "=" if ascii_mode else "━"
    todo_ch = "-" if ascii_mode else "─"
    plane_ch = ">" if ascii_mode else "▲"
    idx = min(width - 1, max(0, round(pct * (width - 1))))

    bar = Text()
    bar.append(f"{flight.departure.display_code} ", style="bold bright_green")
    if pos.progress is None:
        bar.append(todo_ch * width, style="dim")
    else:
        bar.append(done_ch * idx, style="bright_cyan")
        bar.append(plane_ch, style="bold bright_yellow")
        bar.append(todo_ch * max(0, width - idx - 1), style="dim")
    bar.append(f" {flight.arrival.display_code}", style="bold bright_red")
    if pos.progress is not None:
        bar.append(f"  {pct * 100:.0f}%", style="bold")
    if pos.remaining_distance_km is not None and pos.total_distance_km is not None:
        flown = max(0.0, pos.total_distance_km - pos.remaining_distance_km)
        bar.append(
            f"  ({format_distance(flown, units)} / {format_distance(pos.total_distance_km, units)})",
            style="dim",
        )
    elif pos.total_distance_km is not None:
        bar.append(f"  ({format_distance(pos.total_distance_km, units)})", style="dim")
    return bar


def _build_header(flight: TrackedFlight) -> Text:
    prov_label, prov_style = _PROVIDER_STYLES.get(
        flight.provider, (flight.provider.upper(), "bold black on white")
    )
    src_label, src_style = _SOURCE_BADGES.get(
        flight.position.source, (flight.position.source.upper(), "bold")
    )
    header = Text()
    header.append(f" {flight.display_ident}", style="bold white")
    if flight.airline_name:
        header.append(f"  ·  {flight.airline_name}", style="cyan")
    header.append("  ")
    header.append(f" {flight.status.upper()} ", style="bold black on bright_white")
    header.append(" ")
    header.append(f"[{src_label}]", style=src_style)
    header.append(" ")
    header.append(f" {prov_label} ", style=prov_style)
    return header


def _build_info_panel(flight: TrackedFlight, *, units: str) -> Panel:
    table = Table.grid(padding=(0, 2), expand=True)
    table.add_column("Key", style="dim", no_wrap=True)
    table.add_column("Val")

    def _section(title: str) -> None:
        table.add_row(Text(title, style="bold cyan"), Text(""))

    # Route & Schedule
    _section("ROUTE")
    dep_desc = flight.departure.city or flight.departure.name or flight.departure.display_code
    arr_desc = flight.arrival.city or flight.arrival.name or flight.arrival.display_code
    table.add_row("From", f"[bold green]{flight.departure.display_code}[/bold green] {dep_desc}")
    if flight.departure.scheduled or flight.departure.estimated or flight.departure.actual:
        dep_gate = " · ".join(
            p
            for p in (
                f"T{flight.departure.terminal}" if flight.departure.terminal else "",
                f"Gate {flight.departure.gate}" if flight.departure.gate else "",
            )
            if p
        )
        gate_suffix = f" [dim]({dep_gate})[/dim]" if dep_gate else ""
        table.add_row("Depart", f"{_format_time(flight.departure)}{gate_suffix}")

    table.add_row("To", f"[bold red]{flight.arrival.display_code}[/bold red] {arr_desc}")
    if flight.arrival.scheduled or flight.arrival.estimated or flight.arrival.actual:
        arr_gate = " · ".join(
            p
            for p in (
                f"T{flight.arrival.terminal}" if flight.arrival.terminal else "",
                f"Gate {flight.arrival.gate}" if flight.arrival.gate else "",
                f"Bag {flight.arrival.baggage}" if flight.arrival.baggage else "",
            )
            if p
        )
        gate_suffix = f" [dim]({arr_gate})[/dim]" if arr_gate else ""
        table.add_row("Arrive", f"{_format_time(flight.arrival)}{gate_suffix}")

    table.add_row("Distance", format_distance(flight.position.total_distance_km, units))
    if flight.position.remaining_distance_km is not None:
        table.add_row("Remaining", format_distance(flight.position.remaining_distance_km, units))

    # Aircraft
    table.add_row("", "")
    _section("AIRCRAFT")
    ac = flight.aircraft
    if ac:
        codes = "/".join(c for c in (ac.icao, ac.iata) if c)
        if ac.model_name and codes:
            model_text = f"{ac.model_name} [dim]({codes})[/dim]"
        else:
            model_text = ac.model_name or codes or "—"
        table.add_row("Type", model_text)
        if ac.registration:
            table.add_row("Reg", ac.registration)
        if ac.icao24:
            table.add_row("ICAO24", ac.icao24)
    else:
        table.add_row("Type", "—")

    # Telemetry
    table.add_row("", "")
    _section("TELEMETRY")
    live = flight.live
    if live:
        table.add_row("Altitude", format_altitude(live.altitude_m, units))
        table.add_row("Ground Spd", format_speed(live.speed_horizontal_kmh, units))
        if live.tas_kmh is not None:
            table.add_row("True Airspd", format_speed(live.tas_kmh, units))
        vspd = format_vertical_speed(live.speed_vertical_mps, units, live.altitude_trend)
        if vspd != "—":
            table.add_row("Vert Rate", vspd)
        hdg = flight.position.heading_deg
        table.add_row(
            "Heading",
            f"{hdg:.0f}° {compass_cardinal(hdg)}" if hdg is not None else "—",
        )
        table.add_row("Position", format_coord(live.lat, live.lon))
        src_note = f" [dim]({live.update_source})[/dim]" if live.update_source else ""
        table.add_row("Updated", f"{format_age(live.updated)}{src_note}")
    else:
        pos = flight.position
        table.add_row(
            "Position",
            format_coord(pos.coord.lat, pos.coord.lon) if pos.coord else "—",
        )
        if pos.heading_deg is not None:
            table.add_row("Heading", f"{pos.heading_deg:.0f}° {compass_cardinal(pos.heading_deg)}")
        if pos.source == "estimated":
            table.add_row("Source", "[magenta]Great-circle estimate (no live ADS-B)[/magenta]")
        elif pos.source == "scheduled":
            table.add_row("Source", "[green]Scheduled — not yet departed[/green]")
        elif pos.source == "landed":
            table.add_row("Source", "[red]Flight arrived[/red]")

    if flight.extra.get("squawk"):
        table.add_row("Squawk", str(flight.extra["squawk"]))
    if flight.extra.get("mach") is not None:
        table.add_row("Mach", f"{float(flight.extra['mach']):.2f}")

    return Panel(table, title="Flight Data", border_style="cyan")


def build_dashboard(
    flight: TrackedFlight,
    console: Console,
    *,
    ascii_mode: bool = False,
    units: str = "aviation",
    show_grid: bool = True,
    map_width: int | None = None,
    map_height: int | None = None,
) -> RenderableType:
    """Compose the full terminal dashboard for a TrackedFlight."""
    term_w = max(60, console.width)
    wide = term_w >= 100

    if wide:
        auto_map_w = max(36, int(term_w * 0.62) - 4)
        auto_map_h = max(16, min(26, console.height - 10))
    else:
        auto_map_w = max(36, term_w - 4)
        auto_map_h = max(12, min(18, console.height // 2))

    mw = max(20, map_width) if map_width else auto_map_w
    mh = max(8, map_height) if map_height else auto_map_h

    map_text = render_flight_map(flight, mw, mh, ascii_mode=ascii_mode, show_grid=show_grid)
    legend = Text()
    if flight.track and len(flight.track) >= 2:
        legend.append("━━" if not ascii_mode else "==", style="bright_cyan")
        legend.append(" Flown track  ", style="dim")
    else:
        legend.append("━━" if not ascii_mode else "==", style="bright_cyan")
        legend.append(" Flown arc  ", style="dim")
    legend.append("┄┄" if not ascii_mode else "--", style="bright_black")
    legend.append(" Remaining  ", style="dim")
    legend.append("▲" if not ascii_mode else "^", style="bold bright_yellow")
    legend.append(" Live  ", style="dim")
    legend.append("▲" if not ascii_mode else "^", style="bold magenta")
    legend.append(" Est  ", style="dim")
    legend.append("◉" if not ascii_mode else "O", style="bold bright_green")
    legend.append(" Dep  ", style="dim")
    legend.append("◉" if not ascii_mode else "X", style="bold bright_red")
    legend.append(" Arr", style="dim")

    map_title = "Flight Map (ASCII)" if ascii_mode else "Flight Map"
    map_panel = Panel(
        Group(map_text, legend),
        title=map_title,
        border_style="blue",
        padding=(0, 1),
    )
    info_panel = _build_info_panel(flight, units=units)

    items: list[RenderableType] = [
        _build_header(flight),
        _progress_bar(flight, width=min(32, max(16, term_w // 4)), units=units, ascii_mode=ascii_mode),
    ]

    if flight.fallback_notes:
        note = Text("Fallback: ", style="bold yellow")
        note.append(" · ".join(flight.fallback_notes), style="dim yellow")
        items.append(note)

    if wide:
        layout = Table.grid(expand=True)
        layout.add_column(ratio=62)
        layout.add_column(ratio=38)
        layout.add_row(map_panel, info_panel)
        items.append(layout)
    else:
        items.append(map_panel)
        items.append(info_panel)

    return Group(*items)
