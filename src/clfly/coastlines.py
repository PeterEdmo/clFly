"""Loader for bundled Natural Earth 110m simplified coastlines."""

from __future__ import annotations

import json
from importlib import resources

from clfly.models import Coord

_CACHED_LINES: list[list[Coord]] | None = None


def split_antimeridian(line: list[Coord]) -> list[list[Coord]]:
    """Split a polyline wherever consecutive points jump across the antimeridian."""
    if len(line) < 2:
        return []
    segments: list[list[Coord]] = []
    current: list[Coord] = [line[0]]
    for pt in line[1:]:
        if abs(pt.lon - current[-1].lon) > 180.0:
            if len(current) >= 2:
                segments.append(current)
            current = [pt]
        else:
            current.append(pt)
    if len(current) >= 2:
        segments.append(current)
    return segments


def load_coastlines() -> list[list[Coord]]:
    """Return antimeridian-split Natural Earth 110m coastline polylines."""
    global _CACHED_LINES
    if _CACHED_LINES is not None:
        return _CACHED_LINES

    try:
        raw = (
            resources.files("clfly.data")
            .joinpath("coastlines_110m.json")
            .read_text(encoding="utf-8")
        )
        data = json.loads(raw)
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        _CACHED_LINES = []
        return _CACHED_LINES

    lines: list[list[Coord]] = []
    if isinstance(data, list):
        for poly in data:
            if not isinstance(poly, list):
                continue
            pts = [
                Coord(lat=float(pair[1]), lon=float(pair[0]))
                for pair in poly
                if isinstance(pair, (list, tuple)) and len(pair) == 2
            ]
            lines.extend(split_antimeridian(pts))
    _CACHED_LINES = lines
    return _CACHED_LINES
