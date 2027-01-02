"""Altitude and groundspeed profile sparkline renderer using Braille/ASCII canvas."""

from __future__ import annotations

from rich.console import Group
from rich.panel import Panel
from rich.text import Text

from clfly.models import TrackPoint
from clfly.render.canvas import AsciiCanvas, BrailleCanvas

_M_TO_FT = 3.28084
_KMH_TO_KT = 0.539957


def _format_peak_alt(meters: float, units: str) -> str:
    if units == "metric":
        return f"{meters:,.0f} m"
    feet = meters * _M_TO_FT
    if feet >= 18000:
        return f"FL{round(feet / 100.0):03d}"
    return f"{feet:,.0f} ft"


def _format_peak_spd(kmh: float, units: str) -> str:
    if units == "metric":
        return f"{kmh:,.0f} km/h"
    return f"{kmh * _KMH_TO_KT:,.0f} kt"


def _format_elapsed(points: list[TrackPoint]) -> str | None:
    times = [tp.timestamp for tp in points if tp.timestamp is not None]
    if len(times) < 2:
        return None
    seconds = int((max(times) - min(times)).total_seconds())
    if seconds < 60:
        return f"{max(0, seconds)}s"
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    if hours > 0:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"


def _infer_phases(alts: list[float]) -> str | None:
    if len(alts) < 3:
        return None
    max_alt = max(alts)
    min_alt = min(alts)
    span = max_alt - min_alt
    if span < 300.0:
        return "Cruise"
    threshold = max(250.0, span * 0.08)
    segments: list[str] = []
    window = max(1, len(alts) // 6)
    for start in range(0, len(alts) - 1, window):
        end = min(len(alts) - 1, start + window)
        delta = alts[end] - alts[start]
        if delta > threshold:
            phase = "Climb"
        elif delta < -threshold:
            phase = "Descent"
        else:
            phase = "Cruise"
        if not segments or segments[-1] != phase:
            segments.append(phase)
    return " → ".join(segments[:4]) if segments else None


def _draw_series(
    canvas: BrailleCanvas | AsciiCanvas,
    series: list[tuple[int, float]],
    total_samples: int,
    y_min: float,
    y_max: float,
    style: str,
    priority: int,
    *,
    dashed: bool = False,
    char: str = "=",
) -> None:
    if len(series) < 2:
        return
    x_span = max(1, total_samples - 1)
    y_span = max(1e-6, y_max - y_min)
    px_w = max(1, canvas.pixel_w - 1)
    px_h = max(1, canvas.pixel_h - 1)

    prev_x = (series[0][0] / x_span) * px_w
    prev_y = (1.0 - (series[0][1] - y_min) / y_span) * px_h
    for idx, val in series[1:]:
        cur_x = (idx / x_span) * px_w
        cur_y = (1.0 - (val - y_min) / y_span) * px_h
        canvas.draw_line(
            prev_x,
            prev_y,
            cur_x,
            cur_y,
            style,
            priority=priority,
            dashed=dashed,
            dash_period=6 if isinstance(canvas, BrailleCanvas) else 4,
            dash_on=3 if isinstance(canvas, BrailleCanvas) else 2,
            char=char,
        )
        prev_x, prev_y = cur_x, cur_y


def render_track_profile(
    track: list[TrackPoint],
    width: int,
    height: int = 5,
    *,
    ascii_mode: bool = False,
    units: str = "aviation",
) -> Panel | None:
    """Render an altitude and groundspeed sparkline panel for a flown track."""
    alt_series = [
        (idx, float(tp.altitude_m))
        for idx, tp in enumerate(track)
        if tp.altitude_m is not None
    ]
    if len(alt_series) < 2:
        return None

    spd_series = [
        (idx, float(tp.speed_horizontal_kmh))
        for idx, tp in enumerate(track)
        if tp.speed_horizontal_kmh is not None
    ]

    canvas_w = max(20, width)
    canvas_h = max(4, height)
    canvas: BrailleCanvas | AsciiCanvas = (
        AsciiCanvas(canvas_w, canvas_h) if ascii_mode else BrailleCanvas(canvas_w, canvas_h)
    )

    alts = [val for _, val in alt_series]
    alt_max = max(max(alts) * 1.05, 1000.0)
    alt_min = 0.0
    total_samples = len(track)

    if len(spd_series) >= 2:
        spds = [val for _, val in spd_series]
        spd_max = max(max(spds) * 1.08, 100.0)
        spd_min = max(0.0, min(spds) * 0.6)
        _draw_series(
            canvas,
            spd_series,
            total_samples,
            spd_min,
            spd_max,
            "bright_yellow",
            priority=1,
            dashed=True,
            char="-",
        )

    _draw_series(
        canvas,
        alt_series,
        total_samples,
        alt_min,
        alt_max,
        "bright_cyan",
        priority=2,
        dashed=False,
        char="=",
    )

    stats = Text()
    stats.append("━━" if not ascii_mode else "==", style="bright_cyan")
    stats.append(f" Alt peak {_format_peak_alt(max(alts), units)}", style="dim")
    if len(spd_series) >= 2:
        stats.append("  ", style="dim")
        stats.append("┄┄" if not ascii_mode else "--", style="bright_yellow")
        stats.append(
            f" Spd peak {_format_peak_spd(max(v for _, v in spd_series), units)}",
            style="dim",
        )
    elapsed = _format_elapsed(track)
    if elapsed:
        stats.append(f"  ·  {elapsed}", style="dim")
    phases = _infer_phases(alts)
    if phases:
        stats.append(f"  ·  {phases}", style="cyan")

    title = "Track Profile (ASCII)" if ascii_mode else "Track Profile"
    return Panel(
        Group(canvas.to_rich_text(), stats),
        title=title,
        border_style="cyan",
        padding=(0, 1),
    )
