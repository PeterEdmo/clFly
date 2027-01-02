"""Great-circle geodesy, position estimation, and map viewport projection."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from clfly.models import AirportInfo, Coord, LiveTelemetry, PositionEstimate, PositionSource

EARTH_RADIUS_KM = 6371.0088


def _to_vec(coord: Coord) -> tuple[float, float, float]:
    lat = math.radians(coord.lat)
    lon = math.radians(coord.lon)
    cos_lat = math.cos(lat)
    return (cos_lat * math.cos(lon), cos_lat * math.sin(lon), math.sin(lat))


def _from_vec(x: float, y: float, z: float) -> Coord:
    lat = math.degrees(math.atan2(z, math.hypot(x, y)))
    lon = math.degrees(math.atan2(y, x))
    return Coord(lat=lat, lon=lon)


def haversine_km(a: Coord, b: Coord) -> float:
    lat1 = math.radians(a.lat)
    lat2 = math.radians(b.lat)
    dlat = lat2 - lat1
    dlon = math.radians(b.lon - a.lon)
    sin_dlat = math.sin(dlat / 2.0)
    sin_dlon = math.sin(dlon / 2.0)
    h = sin_dlat * sin_dlat + math.cos(lat1) * math.cos(lat2) * sin_dlon * sin_dlon
    h = min(1.0, max(0.0, h))
    return 2.0 * EARTH_RADIUS_KM * math.asin(math.sqrt(h))


def initial_bearing_deg(a: Coord, b: Coord) -> float:
    lat1 = math.radians(a.lat)
    lat2 = math.radians(b.lat)
    dlon = math.radians(b.lon - a.lon)
    x = math.sin(dlon) * math.cos(lat2)
    y = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dlon)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def dest_point(origin: Coord, bearing_deg: float, distance_km: float) -> Coord:
    """Compute destination coordinate given origin, initial bearing (deg), and distance (km)."""
    if distance_km <= 0.0:
        return origin
    lat1 = math.radians(origin.lat)
    lon1 = math.radians(origin.lon)
    brng = math.radians(bearing_deg)
    ang = distance_km / EARTH_RADIUS_KM
    sin_lat1 = math.sin(lat1)
    cos_lat1 = math.cos(lat1)
    sin_ang = math.sin(ang)
    cos_ang = math.cos(ang)

    sin_lat2 = max(-1.0, min(1.0, sin_lat1 * cos_ang + cos_lat1 * sin_ang * math.cos(brng)))
    lat2 = math.asin(sin_lat2)
    y = math.sin(brng) * sin_ang * cos_lat1
    x = cos_ang - sin_lat1 * sin_lat2
    lon2 = lon1 + math.atan2(y, x)
    lon_deg = ((math.degrees(lon2) + 180.0) % 360.0) - 180.0
    return Coord(lat=math.degrees(lat2), lon=lon_deg)


def headwind_component_kmh(
    track_deg: float,
    wind_dir_deg: float,
    wind_speed_kmh: float,
) -> float:
    """Return headwind (>0) or tailwind (<0) component along track_deg."""
    diff_rad = math.radians(wind_dir_deg - track_deg)
    return wind_speed_kmh * math.cos(diff_rad)


def slerp_coord(a: Coord, b: Coord, fraction: float) -> Coord:
    t = min(1.0, max(0.0, fraction))
    if t == 0.0:
        return a
    if t == 1.0:
        return b

    v0 = _to_vec(a)
    v1 = _to_vec(b)
    dot = max(-1.0, min(1.0, v0[0] * v1[0] + v0[1] * v1[1] + v0[2] * v1[2]))
    omega = math.acos(dot)
    if omega < 1e-9:
        return Coord(
            lat=a.lat + (b.lat - a.lat) * t,
            lon=a.lon + (b.lon - a.lon) * t,
        )
    sin_omega = math.sin(omega)
    w0 = math.sin((1.0 - t) * omega) / sin_omega
    w1 = math.sin(t * omega) / sin_omega
    return _from_vec(
        w0 * v0[0] + w1 * v1[0],
        w0 * v0[1] + w1 * v1[1],
        w0 * v0[2] + w1 * v1[2],
    )


def great_circle_points(a: Coord, b: Coord, n: int = 96) -> list[Coord]:
    if n < 2:
        return [a, b]
    return [slerp_coord(a, b, i / (n - 1)) for i in range(n)]


def unwrap_lon(lon: float, ref_lon: float) -> float:
    delta = (lon - ref_lon + 180.0) % 360.0 - 180.0
    return ref_lon + delta


def unwrap_longitudes(lons: Sequence[float], ref_lon: float | None = None) -> list[float]:
    if not lons:
        return []
    anchor = lons[0] if ref_lon is None else ref_lon
    out: list[float] = []
    prev = anchor
    for lon in lons:
        unwrapped = unwrap_lon(lon, prev)
        out.append(unwrapped)
        prev = unwrapped
    return out


def project_progress(dep: Coord, arr: Coord, current: Coord) -> float:
    """Estimate fraction [0, 1] along the dep->arr great-circle arc."""
    total = haversine_km(dep, arr)
    if total < 1e-3:
        return 0.0
    d_dep = haversine_km(dep, current)
    d_arr = haversine_km(current, arr)
    denom = d_dep + d_arr
    if denom < 1e-3:
        return 0.0
    return min(1.0, max(0.0, d_dep / denom))


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def estimate_position(
    dep: AirportInfo,
    arr: AirportInfo,
    live: LiveTelemetry | None,
    status: str,
    *,
    now: datetime | None = None,
    provider_progress: float | None = None,
) -> PositionEstimate:
    """Resolve best available aircraft position and route progress."""
    status_lower = status.strip().lower()
    total_km: float | None = None
    if dep.coord and arr.coord:
        total_km = haversine_km(dep.coord, arr.coord)

    # 1. Live transponder / radar fix
    if live is not None:
        cur = Coord(live.lat, live.lon)
        source: PositionSource = "ground" if live.is_ground else "live"
        progress = provider_progress
        if progress is None and dep.coord and arr.coord:
            progress = project_progress(dep.coord, arr.coord, cur)
        remaining = haversine_km(cur, arr.coord) if arr.coord else None
        heading = live.direction_deg
        if heading is None and arr.coord:
            heading = initial_bearing_deg(cur, arr.coord)
        return PositionEstimate(
            coord=cur,
            source=source,
            progress=progress,
            heading_deg=heading,
            total_distance_km=total_km,
            remaining_distance_km=remaining,
        )

    # 2. Landed / arrived
    if any(tok in status_lower for tok in ("landed", "arrived")):
        coord = arr.coord
        heading = initial_bearing_deg(dep.coord, arr.coord) if (dep.coord and arr.coord) else None
        return PositionEstimate(
            coord=coord,
            source="landed",
            progress=1.0,
            heading_deg=heading,
            total_distance_km=total_km,
            remaining_distance_km=0.0 if coord else None,
        )

    # 3. Estimate along great circle from timestamps or provider progress
    if dep.coord and arr.coord:
        current_time = _ensure_utc(now) or datetime.now(UTC)
        dep_time = _ensure_utc(dep.actual or dep.estimated or dep.scheduled)
        arr_time = _ensure_utc(arr.actual or arr.estimated or arr.scheduled)

        frac: float | None = provider_progress
        if frac is None and dep_time and arr_time and arr_time > dep_time:
            if current_time <= dep_time and "active" not in status_lower and "en route" not in status_lower:
                frac = 0.0
            else:
                frac = (current_time - dep_time).total_seconds() / (
                    arr_time - dep_time
                ).total_seconds()
                frac = min(1.0, max(0.0, frac))

        if frac is not None and (frac > 0.0 or "active" in status_lower or "en route" in status_lower):
            est_coord = slerp_coord(dep.coord, arr.coord, frac)
            next_coord = slerp_coord(dep.coord, arr.coord, min(1.0, frac + 0.01))
            heading = (
                initial_bearing_deg(est_coord, next_coord)
                if frac < 0.999
                else initial_bearing_deg(dep.coord, arr.coord)
            )
            remaining = haversine_km(est_coord, arr.coord)
            src: PositionSource = "estimated" if frac < 1.0 else "landed"
            return PositionEstimate(
                coord=est_coord,
                source=src,
                progress=frac,
                heading_deg=heading,
                total_distance_km=total_km,
                remaining_distance_km=remaining,
            )

        # Scheduled / not departed yet
        heading = initial_bearing_deg(dep.coord, arr.coord)
        return PositionEstimate(
            coord=dep.coord,
            source="scheduled",
            progress=0.0,
            heading_deg=heading,
            total_distance_km=total_km,
            remaining_distance_km=total_km,
        )

    # 4. Neither live nor complete airport coordinates
    fallback_coord = dep.coord or arr.coord
    fallback_src: PositionSource = "landed" if (arr.coord and not dep.coord) else "scheduled"
    return PositionEstimate(
        coord=fallback_coord,
        source=fallback_src,
        progress=provider_progress,
        heading_deg=None,
        total_distance_km=total_km,
        remaining_distance_km=None,
    )


@dataclass(frozen=True, slots=True)
class Viewport:
    """Equirectangular viewport with local cosine latitude correction."""

    center_lat: float
    center_lon: float
    span_lat: float
    span_lon: float
    pixel_w: int
    pixel_h: int
    cos_lat: float
    y_aspect: float = 1.0  # 1.0 for Braille (2x4 cells ~ square pixels), 0.5 for ASCII

    @property
    def min_lat(self) -> float:
        return self.center_lat - self.span_lat / 2.0

    @property
    def max_lat(self) -> float:
        return self.center_lat + self.span_lat / 2.0

    @property
    def min_lon(self) -> float:
        return self.center_lon - self.span_lon / 2.0

    @property
    def max_lon(self) -> float:
        return self.center_lon + self.span_lon / 2.0

    def project(self, coord: Coord) -> tuple[float, float]:
        lon = unwrap_lon(coord.lon, self.center_lon)
        x = (lon - self.min_lon) / self.span_lon * (self.pixel_w - 1)
        y = (self.max_lat - coord.lat) / self.span_lat * (self.pixel_h - 1)
        return (x, y)

    def in_bounds(self, coord: Coord, margin_deg: float = 0.0) -> bool:
        if coord.lat < self.min_lat - margin_deg or coord.lat > self.max_lat + margin_deg:
            return False
        lon = unwrap_lon(coord.lon, self.center_lon)
        return (self.min_lon - margin_deg) <= lon <= (self.max_lon + margin_deg)


def fit_viewport(
    coords: Sequence[Coord],
    pixel_w: int,
    pixel_h: int,
    *,
    padding: float = 0.20,
    min_span_deg: float = 6.0,
    y_aspect: float = 1.0,
) -> Viewport:
    """Compute an aspect-ratio-preserving Viewport enclosing all given coords."""
    if not coords:
        return Viewport(
            center_lat=20.0,
            center_lon=0.0,
            span_lat=140.0,
            span_lon=360.0,
            pixel_w=pixel_w,
            pixel_h=pixel_h,
            cos_lat=1.0,
            y_aspect=y_aspect,
        )

    lats = [c.lat for c in coords]
    min_lat, max_lat = min(lats), max(lats)
    center_lat = (min_lat + max_lat) / 2.0
    cos_lat = max(0.35, math.cos(math.radians(center_lat)))

    # Unwrap longitudes around circular mean to handle antimeridian cleanly
    sin_sum = sum(math.sin(math.radians(c.lon)) for c in coords)
    cos_sum = sum(math.cos(math.radians(c.lon)) for c in coords)
    mean_lon = math.degrees(math.atan2(sin_sum, cos_sum))
    unwrapped = [unwrap_lon(c.lon, mean_lon) for c in coords]
    min_lon, max_lon = min(unwrapped), max(unwrapped)
    center_lon = (min_lon + max_lon) / 2.0

    raw_lat = max(max_lat - min_lat, min_span_deg)
    raw_lon = max(max_lon - min_lon, min_span_deg / cos_lat)

    span_lat = raw_lat * (1.0 + padding * 2.0)
    span_lon = raw_lon * (1.0 + padding * 2.0)

    # Projected width/height ratio in consistent units
    proj_w = span_lon * cos_lat
    proj_h = span_lat / max(0.1, y_aspect)
    target_ratio = max(1, pixel_w - 1) / max(1, pixel_h - 1)
    current_ratio = proj_w / max(1e-6, proj_h)

    if current_ratio < target_ratio:
        span_lon = (proj_h * target_ratio) / cos_lat
    else:
        span_lat = (proj_w / target_ratio) * y_aspect

    # Clamp latitude bounds sensibly so map doesn't waste space beyond poles
    if span_lat > 170.0:
        span_lat = 170.0
    if center_lat + span_lat / 2.0 > 85.0:
        center_lat = 85.0 - span_lat / 2.0
    if center_lat - span_lat / 2.0 < -85.0:
        center_lat = -85.0 + span_lat / 2.0

    span_lon = min(360.0, span_lon)
    # Normalize center_lon into [-180, 180)
    center_lon = ((center_lon + 180.0) % 360.0) - 180.0

    return Viewport(
        center_lat=center_lat,
        center_lon=center_lon,
        span_lat=span_lat,
        span_lon=span_lon,
        pixel_w=pixel_w,
        pixel_h=pixel_h,
        cos_lat=cos_lat,
        y_aspect=y_aspect,
    )
