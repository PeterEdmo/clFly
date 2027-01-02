"""Core domain models for clfly."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, cast

PositionSource = Literal["live", "ground", "estimated", "scheduled", "landed"]
_VALID_POSITION_SOURCES: frozenset[str] = frozenset(
    {"live", "ground", "estimated", "scheduled", "landed"}
)


def _parse_datetime(value: Any, field_name: str) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be an ISO-8601 string or null")
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{field_name} is not a valid ISO-8601 timestamp: {value!r}") from exc
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def _as_opt_str(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string or null")
    return value


def _as_float(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a number")
    return float(value)


def _as_opt_float(value: Any, field_name: str) -> float | None:
    if value is None:
        return None
    return _as_float(value, field_name)


def _as_opt_int(value: Any, field_name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer or null")
    return value


def _parse_coord(value: Any, field_name: str) -> Coord | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"{field_name} must be an object with lat/lon or null")
    return Coord(
        lat=_as_float(value.get("lat"), f"{field_name}.lat"),
        lon=_as_float(value.get("lon"), f"{field_name}.lon"),
    )


def _as_opt_bool(value: Any, field_name: str, *, default: bool = False) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ValueError(f"{field_name} must be a boolean")
    return value


def _as_str_list(value: Any, field_name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{field_name} must be a list of strings")
    return list(value)


def decode_db_flags(flags: int | None) -> list[str]:
    """Decode readsb/adsb.lol dbFlags bitfield into short labels."""
    if not flags:
        return []
    labels: list[str] = []
    if flags & 1:
        labels.append("MIL")
    if flags & 2:
        labels.append("INT")
    if flags & 4:
        labels.append("PIA")
    if flags & 8:
        labels.append("LADD")
    return labels


def _parse_airport(value: Any, field_name: str) -> AirportInfo:
    if not isinstance(value, dict):
        raise ValueError(f"{field_name} must be an object")
    return AirportInfo(
        iata=_as_opt_str(value.get("iata"), f"{field_name}.iata"),
        icao=_as_opt_str(value.get("icao"), f"{field_name}.icao"),
        name=_as_opt_str(value.get("name"), f"{field_name}.name"),
        city=_as_opt_str(value.get("city"), f"{field_name}.city"),
        country=_as_opt_str(value.get("country"), f"{field_name}.country"),
        elevation_ft=_as_opt_int(value.get("elevation_ft"), f"{field_name}.elevation_ft"),
        timezone=_as_opt_str(value.get("timezone"), f"{field_name}.timezone"),
        terminal=_as_opt_str(value.get("terminal"), f"{field_name}.terminal"),
        gate=_as_opt_str(value.get("gate"), f"{field_name}.gate"),
        baggage=_as_opt_str(value.get("baggage"), f"{field_name}.baggage"),
        delay_minutes=_as_opt_int(value.get("delay_minutes"), f"{field_name}.delay_minutes"),
        scheduled=_parse_datetime(value.get("scheduled"), f"{field_name}.scheduled"),
        estimated=_parse_datetime(value.get("estimated"), f"{field_name}.estimated"),
        actual=_parse_datetime(value.get("actual"), f"{field_name}.actual"),
        runway_estimated=_parse_datetime(
            value.get("runway_estimated"), f"{field_name}.runway_estimated"
        ),
        runway_actual=_parse_datetime(value.get("runway_actual"), f"{field_name}.runway_actual"),
        coord=_parse_coord(value.get("coord"), f"{field_name}.coord"),
    )


def _parse_flight_plan(value: Any) -> FlightPlanInfo | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("flight_plan must be an object or null")
    return FlightPlanInfo(
        route=_as_opt_str(value.get("route"), "flight_plan.route"),
        distance_km=_as_opt_float(value.get("distance_km"), "flight_plan.distance_km"),
        ete_seconds=_as_opt_int(value.get("ete_seconds"), "flight_plan.ete_seconds"),
        altitude_m=_as_opt_float(value.get("altitude_m"), "flight_plan.altitude_m"),
        airspeed_kmh=_as_opt_float(value.get("airspeed_kmh"), "flight_plan.airspeed_kmh"),
        airspeed_mach=_as_opt_float(value.get("airspeed_mach"), "flight_plan.airspeed_mach"),
    )


def _parse_aircraft(value: Any) -> AircraftInfo | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("aircraft must be an object or null")
    return AircraftInfo(
        registration=_as_opt_str(value.get("registration"), "aircraft.registration"),
        iata=_as_opt_str(value.get("iata"), "aircraft.iata"),
        icao=_as_opt_str(value.get("icao"), "aircraft.icao"),
        icao24=_as_opt_str(value.get("icao24"), "aircraft.icao24"),
        model_name=_as_opt_str(value.get("model_name"), "aircraft.model_name"),
    )


def _parse_live(value: Any) -> LiveTelemetry | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("live must be an object or null")
    is_ground = _as_opt_bool(value.get("is_ground"), "live.is_ground", default=False)
    return LiveTelemetry(
        updated=_parse_datetime(value.get("updated"), "live.updated"),
        lat=_as_float(value.get("lat"), "live.lat"),
        lon=_as_float(value.get("lon"), "live.lon"),
        altitude_m=_as_opt_float(value.get("altitude_m"), "live.altitude_m"),
        direction_deg=_as_opt_float(value.get("direction_deg"), "live.direction_deg"),
        speed_horizontal_kmh=_as_opt_float(
            value.get("speed_horizontal_kmh"), "live.speed_horizontal_kmh"
        ),
        speed_vertical_mps=_as_opt_float(
            value.get("speed_vertical_mps"), "live.speed_vertical_mps"
        ),
        is_ground=is_ground,
        tas_kmh=_as_opt_float(value.get("tas_kmh"), "live.tas_kmh"),
        altitude_trend=_as_opt_str(value.get("altitude_trend"), "live.altitude_trend"),
        update_source=_as_opt_str(value.get("update_source"), "live.update_source"),
        ias_kmh=_as_opt_float(value.get("ias_kmh"), "live.ias_kmh"),
        mach=_as_opt_float(value.get("mach"), "live.mach"),
        altitude_geom_m=_as_opt_float(value.get("altitude_geom_m"), "live.altitude_geom_m"),
        geom_vertical_mps=_as_opt_float(value.get("geom_vertical_mps"), "live.geom_vertical_mps"),
        wind_dir_deg=_as_opt_float(value.get("wind_dir_deg"), "live.wind_dir_deg"),
        wind_speed_kmh=_as_opt_float(value.get("wind_speed_kmh"), "live.wind_speed_kmh"),
        oat_c=_as_opt_float(value.get("oat_c"), "live.oat_c"),
        tat_c=_as_opt_float(value.get("tat_c"), "live.tat_c"),
        nav_altitude_mcp_m=_as_opt_float(
            value.get("nav_altitude_mcp_m"), "live.nav_altitude_mcp_m"
        ),
        nav_heading_deg=_as_opt_float(value.get("nav_heading_deg"), "live.nav_heading_deg"),
        nav_qnh_hpa=_as_opt_float(value.get("nav_qnh_hpa"), "live.nav_qnh_hpa"),
        nav_modes=tuple(_as_str_list(value.get("nav_modes"), "live.nav_modes")),
        emergency=_as_opt_str(value.get("emergency"), "live.emergency"),
        squawk=_as_opt_str(value.get("squawk"), "live.squawk"),
        category=_as_opt_str(value.get("category"), "live.category"),
        db_flags=_as_opt_int(value.get("db_flags"), "live.db_flags"),
        rssi=_as_opt_float(value.get("rssi"), "live.rssi"),
    )


def _parse_position(value: Any) -> PositionEstimate:
    if not isinstance(value, dict):
        raise ValueError("position must be an object")
    source = value.get("source")
    if not isinstance(source, str) or source not in _VALID_POSITION_SOURCES:
        raise ValueError(f"position.source must be one of {sorted(_VALID_POSITION_SOURCES)}")
    return PositionEstimate(
        coord=_parse_coord(value.get("coord"), "position.coord"),
        source=cast(PositionSource, source),
        progress=_as_opt_float(value.get("progress"), "position.progress"),
        heading_deg=_as_opt_float(value.get("heading_deg"), "position.heading_deg"),
        total_distance_km=_as_opt_float(
            value.get("total_distance_km"), "position.total_distance_km"
        ),
        remaining_distance_km=_as_opt_float(
            value.get("remaining_distance_km"), "position.remaining_distance_km"
        ),
    )


def _parse_track(value: Any) -> list[TrackPoint]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("track must be a list")
    points: list[TrackPoint] = []
    for idx, item in enumerate(value):
        if not isinstance(item, dict):
            raise ValueError(f"track[{idx}] must be an object")
        coord = _parse_coord(item.get("coord"), f"track[{idx}].coord")
        if coord is None:
            raise ValueError(f"track[{idx}].coord must not be null")
        points.append(
            TrackPoint(
                coord=coord,
                timestamp=_parse_datetime(item.get("timestamp"), f"track[{idx}].timestamp"),
                altitude_m=_as_opt_float(item.get("altitude_m"), f"track[{idx}].altitude_m"),
                speed_horizontal_kmh=_as_opt_float(
                    item.get("speed_horizontal_kmh"), f"track[{idx}].speed_horizontal_kmh"
                ),
                heading_deg=_as_opt_float(item.get("heading_deg"), f"track[{idx}].heading_deg"),
                update_type=_as_opt_str(item.get("update_type"), f"track[{idx}].update_type"),
            )
        )
    return points


@dataclass(frozen=True, slots=True)
class Coord:
    lat: float
    lon: float


@dataclass(frozen=True, slots=True)
class TrackPoint:
    coord: Coord
    timestamp: datetime | None = None
    altitude_m: float | None = None
    speed_horizontal_kmh: float | None = None
    heading_deg: float | None = None
    update_type: str | None = None


def _json_convert(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: _json_convert(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_convert(v) for v in obj]
    return obj


@dataclass(frozen=True, slots=True)
class FlightPlanInfo:
    route: str | None = None
    distance_km: float | None = None
    ete_seconds: int | None = None
    altitude_m: float | None = None
    airspeed_kmh: float | None = None
    airspeed_mach: float | None = None


@dataclass(slots=True)
class AirportInfo:
    iata: str | None = None
    icao: str | None = None
    name: str | None = None
    city: str | None = None
    country: str | None = None
    elevation_ft: int | None = None
    timezone: str | None = None
    terminal: str | None = None
    gate: str | None = None
    baggage: str | None = None
    delay_minutes: int | None = None
    scheduled: datetime | None = None
    estimated: datetime | None = None
    actual: datetime | None = None
    runway_estimated: datetime | None = None
    runway_actual: datetime | None = None
    coord: Coord | None = None

    @property
    def display_code(self) -> str:
        return self.iata or self.icao or "???"

    @property
    def best_time(self) -> datetime | None:
        return self.actual or self.estimated or self.scheduled


@dataclass(frozen=True, slots=True)
class AircraftInfo:
    registration: str | None = None
    iata: str | None = None
    icao: str | None = None
    icao24: str | None = None
    model_name: str | None = None


@dataclass(frozen=True, slots=True)
class LiveTelemetry:
    updated: datetime | None
    lat: float
    lon: float
    altitude_m: float | None = None
    direction_deg: float | None = None
    speed_horizontal_kmh: float | None = None
    speed_vertical_mps: float | None = None
    is_ground: bool = False
    tas_kmh: float | None = None
    altitude_trend: str | None = None
    update_source: str | None = None
    ias_kmh: float | None = None
    mach: float | None = None
    altitude_geom_m: float | None = None
    geom_vertical_mps: float | None = None
    wind_dir_deg: float | None = None
    wind_speed_kmh: float | None = None
    oat_c: float | None = None
    tat_c: float | None = None
    nav_altitude_mcp_m: float | None = None
    nav_heading_deg: float | None = None
    nav_qnh_hpa: float | None = None
    nav_modes: tuple[str, ...] = ()
    emergency: str | None = None
    squawk: str | None = None
    category: str | None = None
    db_flags: int | None = None
    rssi: float | None = None


@dataclass(frozen=True, slots=True)
class PositionEstimate:
    coord: Coord | None
    source: PositionSource
    progress: float | None = None
    heading_deg: float | None = None
    total_distance_km: float | None = None
    remaining_distance_km: float | None = None


@dataclass(slots=True)
class TrackedFlight:
    flight_iata: str | None
    flight_icao: str | None
    flight_number: str | None
    airline_name: str | None
    status: str
    flight_date: str | None
    departure: AirportInfo
    arrival: AirportInfo
    aircraft: AircraftInfo | None
    live: LiveTelemetry | None
    position: PositionEstimate
    provider: str
    track: list[TrackPoint] = field(default_factory=list)
    fallback_notes: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)
    airline_country: str | None = None
    airline_callsign: str | None = None
    midpoint: AirportInfo | None = None
    codeshares: list[str] = field(default_factory=list)
    flight_plan: FlightPlanInfo | None = None
    inbound_flight_id: str | None = None
    diverted: bool = False
    cancelled: bool = False
    blocked: bool = False

    @property
    def display_ident(self) -> str:
        if self.flight_iata and self.flight_icao and self.flight_iata != self.flight_icao:
            return f"{self.flight_iata} ({self.flight_icao})"
        return self.flight_iata or self.flight_icao or self.flight_number or "UNKNOWN"

    def to_dict(self) -> dict[str, Any]:
        return _json_convert(asdict(self))

    @classmethod
    def from_dict(cls, data: Any) -> TrackedFlight:
        """Deserialize a TrackedFlight snapshot emitted by to_dict()."""
        if not isinstance(data, dict):
            raise ValueError("Snapshot root must be a JSON object")
        for required in ("departure", "arrival", "position"):
            if required not in data:
                raise ValueError(f"Missing required field: {required}")

        status = data.get("status", "Unknown")
        if not isinstance(status, str):
            raise ValueError("status must be a string")
        provider = data.get("provider", "unknown")
        if not isinstance(provider, str):
            raise ValueError("provider must be a string")

        fallback_notes = _as_str_list(data.get("fallback_notes"), "fallback_notes")
        codeshares = _as_str_list(data.get("codeshares"), "codeshares")

        raw_extra = data.get("extra", {})
        if raw_extra is None:
            extra: dict[str, Any] = {}
        elif isinstance(raw_extra, dict):
            extra = dict(raw_extra)
        else:
            raise ValueError("extra must be an object")

        raw_midpoint = data.get("midpoint")
        midpoint = _parse_airport(raw_midpoint, "midpoint") if raw_midpoint is not None else None

        return cls(
            flight_iata=_as_opt_str(data.get("flight_iata"), "flight_iata"),
            flight_icao=_as_opt_str(data.get("flight_icao"), "flight_icao"),
            flight_number=_as_opt_str(data.get("flight_number"), "flight_number"),
            airline_name=_as_opt_str(data.get("airline_name"), "airline_name"),
            status=status,
            flight_date=_as_opt_str(data.get("flight_date"), "flight_date"),
            departure=_parse_airport(data["departure"], "departure"),
            arrival=_parse_airport(data["arrival"], "arrival"),
            aircraft=_parse_aircraft(data.get("aircraft")),
            live=_parse_live(data.get("live")),
            position=_parse_position(data["position"]),
            provider=provider,
            track=_parse_track(data.get("track")),
            fallback_notes=fallback_notes,
            extra=extra,
            airline_country=_as_opt_str(data.get("airline_country"), "airline_country"),
            airline_callsign=_as_opt_str(data.get("airline_callsign"), "airline_callsign"),
            midpoint=midpoint,
            codeshares=codeshares,
            flight_plan=_parse_flight_plan(data.get("flight_plan")),
            inbound_flight_id=_as_opt_str(data.get("inbound_flight_id"), "inbound_flight_id"),
            diverted=_as_opt_bool(data.get("diverted"), "diverted", default=False),
            cancelled=_as_opt_bool(data.get("cancelled"), "cancelled", default=False),
            blocked=_as_opt_bool(data.get("blocked"), "blocked", default=False),
        )


@dataclass(frozen=True, slots=True)
class NearbyAircraft:
    hex: str
    lat: float
    lon: float
    distance_km: float
    bearing_deg: float
    callsign: str | None = None
    registration: str | None = None
    aircraft_type: str | None = None
    description: str | None = None
    altitude_m: float | None = None
    is_ground: bool = False
    speed_kmh: float | None = None
    vertical_mps: float | None = None
    heading_deg: float | None = None
    squawk: str | None = None
    emergency: str | None = None
    db_flags: int | None = None
    seen_pos_s: float | None = None

    @property
    def is_emergency(self) -> bool:
        return bool(self.emergency) or self.squawk in {"7500", "7600", "7700"}

    @property
    def display_ident(self) -> str:
        return self.callsign or self.registration or self.hex


@dataclass(slots=True)
class AirspaceSnapshot:
    center: Coord
    center_label: str
    radius_nm: float
    captured_at: datetime
    aircraft: list[NearbyAircraft]
    provider: str = "adsblol"
    total_seen: int = 0
    fallback_notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return _json_convert(asdict(self))

    @classmethod
    def from_dict(cls, data: Any) -> AirspaceSnapshot:
        """Deserialize an AirspaceSnapshot emitted by to_dict()."""
        if not isinstance(data, dict):
            raise ValueError("Airspace snapshot root must be a JSON object")
        center = _parse_coord(data.get("center"), "center")
        if center is None:
            raise ValueError("Missing required field: center")
        captured_at = _parse_datetime(data.get("captured_at"), "captured_at")
        if captured_at is None:
            raise ValueError("Missing required field: captured_at")
        raw_ac = data.get("aircraft", [])
        if not isinstance(raw_ac, list):
            raise ValueError("aircraft must be a list")
        aircraft: list[NearbyAircraft] = []
        for idx, item in enumerate(raw_ac):
            if not isinstance(item, dict):
                raise ValueError(f"aircraft[{idx}] must be an object")
            hex_code = item.get("hex")
            if not isinstance(hex_code, str) or not hex_code:
                raise ValueError(f"aircraft[{idx}].hex must be a non-empty string")
            aircraft.append(
                NearbyAircraft(
                    hex=hex_code,
                    lat=_as_float(item.get("lat"), f"aircraft[{idx}].lat"),
                    lon=_as_float(item.get("lon"), f"aircraft[{idx}].lon"),
                    distance_km=_as_float(item.get("distance_km"), f"aircraft[{idx}].distance_km"),
                    bearing_deg=_as_float(item.get("bearing_deg"), f"aircraft[{idx}].bearing_deg"),
                    callsign=_as_opt_str(item.get("callsign"), f"aircraft[{idx}].callsign"),
                    registration=_as_opt_str(
                        item.get("registration"), f"aircraft[{idx}].registration"
                    ),
                    aircraft_type=_as_opt_str(
                        item.get("aircraft_type"), f"aircraft[{idx}].aircraft_type"
                    ),
                    description=_as_opt_str(
                        item.get("description"), f"aircraft[{idx}].description"
                    ),
                    altitude_m=_as_opt_float(item.get("altitude_m"), f"aircraft[{idx}].altitude_m"),
                    is_ground=_as_opt_bool(
                        item.get("is_ground"), f"aircraft[{idx}].is_ground", default=False
                    ),
                    speed_kmh=_as_opt_float(item.get("speed_kmh"), f"aircraft[{idx}].speed_kmh"),
                    vertical_mps=_as_opt_float(
                        item.get("vertical_mps"), f"aircraft[{idx}].vertical_mps"
                    ),
                    heading_deg=_as_opt_float(
                        item.get("heading_deg"), f"aircraft[{idx}].heading_deg"
                    ),
                    squawk=_as_opt_str(item.get("squawk"), f"aircraft[{idx}].squawk"),
                    emergency=_as_opt_str(item.get("emergency"), f"aircraft[{idx}].emergency"),
                    db_flags=_as_opt_int(item.get("db_flags"), f"aircraft[{idx}].db_flags"),
                    seen_pos_s=_as_opt_float(item.get("seen_pos_s"), f"aircraft[{idx}].seen_pos_s"),
                )
            )
        center_label = data.get("center_label", "")
        if not isinstance(center_label, str):
            raise ValueError("center_label must be a string")
        provider = data.get("provider", "adsblol")
        if not isinstance(provider, str):
            raise ValueError("provider must be a string")
        total_seen = _as_opt_int(data.get("total_seen"), "total_seen")
        return cls(
            center=center,
            center_label=center_label,
            radius_nm=_as_float(data.get("radius_nm"), "radius_nm"),
            captured_at=captured_at,
            aircraft=aircraft,
            provider=provider,
            total_seen=total_seen if total_seen is not None else len(aircraft),
            fallback_notes=_as_str_list(data.get("fallback_notes"), "fallback_notes"),
        )
