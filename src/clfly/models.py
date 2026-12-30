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


def _parse_airport(value: Any, field_name: str) -> AirportInfo:
    if not isinstance(value, dict):
        raise ValueError(f"{field_name} must be an object")
    return AirportInfo(
        iata=_as_opt_str(value.get("iata"), f"{field_name}.iata"),
        icao=_as_opt_str(value.get("icao"), f"{field_name}.icao"),
        name=_as_opt_str(value.get("name"), f"{field_name}.name"),
        city=_as_opt_str(value.get("city"), f"{field_name}.city"),
        timezone=_as_opt_str(value.get("timezone"), f"{field_name}.timezone"),
        terminal=_as_opt_str(value.get("terminal"), f"{field_name}.terminal"),
        gate=_as_opt_str(value.get("gate"), f"{field_name}.gate"),
        baggage=_as_opt_str(value.get("baggage"), f"{field_name}.baggage"),
        delay_minutes=_as_opt_int(value.get("delay_minutes"), f"{field_name}.delay_minutes"),
        scheduled=_parse_datetime(value.get("scheduled"), f"{field_name}.scheduled"),
        estimated=_parse_datetime(value.get("estimated"), f"{field_name}.estimated"),
        actual=_parse_datetime(value.get("actual"), f"{field_name}.actual"),
        coord=_parse_coord(value.get("coord"), f"{field_name}.coord"),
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
    is_ground = value.get("is_ground", False)
    if not isinstance(is_ground, bool):
        raise ValueError("live.is_ground must be a boolean")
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


@dataclass(slots=True)
class AirportInfo:
    iata: str | None = None
    icao: str | None = None
    name: str | None = None
    city: str | None = None
    timezone: str | None = None
    terminal: str | None = None
    gate: str | None = None
    baggage: str | None = None
    delay_minutes: int | None = None
    scheduled: datetime | None = None
    estimated: datetime | None = None
    actual: datetime | None = None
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

    @property
    def display_ident(self) -> str:
        if self.flight_iata and self.flight_icao and self.flight_iata != self.flight_icao:
            return f"{self.flight_iata} ({self.flight_icao})"
        return self.flight_iata or self.flight_icao or self.flight_number or "UNKNOWN"

    def to_dict(self) -> dict[str, Any]:
        def _convert(obj: Any) -> Any:
            if isinstance(obj, datetime):
                return obj.isoformat()
            if isinstance(obj, dict):
                return {k: _convert(v) for k, v in obj.items()}
            if isinstance(obj, list):
                return [_convert(v) for v in obj]
            return obj

        return _convert(asdict(self))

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

        raw_notes = data.get("fallback_notes", [])
        if raw_notes is None:
            fallback_notes: list[str] = []
        elif isinstance(raw_notes, list) and all(isinstance(n, str) for n in raw_notes):
            fallback_notes = list(raw_notes)
        else:
            raise ValueError("fallback_notes must be a list of strings")

        raw_extra = data.get("extra", {})
        if raw_extra is None:
            extra: dict[str, Any] = {}
        elif isinstance(raw_extra, dict):
            extra = dict(raw_extra)
        else:
            raise ValueError("extra must be an object")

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
        )
