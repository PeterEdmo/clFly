"""FlightAware AeroAPI v4 provider."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import requests

from clfly.aircraft import lookup_aircraft_name
from clfly.airlines import AirlineDirectory
from clfly.airports import AirportDirectory
from clfly.geo import estimate_position
from clfly.models import (
    AircraftInfo,
    AirportInfo,
    Coord,
    LiveTelemetry,
    TrackedFlight,
    TrackPoint,
)
from clfly.providers.base import (
    FEET_TO_METERS,
    KNOTS_TO_KMH,
    AuthError,
    FlightNotFoundError,
    MissingApiKeyError,
    ProviderError,
    QuotaExceededError,
    parse_flight_ident,
    parse_iso_datetime,
    redact_secret,
)
from clfly.usage import UsageTracker

BASE_URL = "https://aeroapi.flightaware.com/aeroapi"

_UPDATE_TYPE_LABELS: dict[str, str] = {
    "A": "ADS-B",
    "M": "Multilateration",
    "O": "Oceanic",
    "P": "Estimated",
    "S": "Surface",
    "X": "Transoceanic",
    "Z": "Radar",
}


def _delay_minutes(scheduled: datetime | None, actual_or_est: datetime | None) -> int | None:
    if not scheduled or not actual_or_est:
        return None
    return round((actual_or_est - scheduled).total_seconds() / 60.0)


def _select_best_flight(flights: list[dict[str, Any]]) -> dict[str, Any]:
    def _rank(item: dict[str, Any]) -> tuple[int, int, str]:
        status = str(item.get("status") or "").lower()
        has_pos = 1 if isinstance(item.get("last_position"), dict) else 0
        is_enroute = "en route" in status or "active" in status or "taxi" in status
        if is_enroute and has_pos:
            tier = 4
        elif is_enroute:
            tier = 3
        elif has_pos and "arrived" not in status:
            tier = 2
        elif "scheduled" in status:
            tier = 1
        else:
            tier = 0
        ts = str(
            item.get("actual_out")
            or item.get("estimated_out")
            or item.get("scheduled_out")
            or ""
        )
        return (tier, has_pos, ts)

    return max(flights, key=_rank)


class AeroAPIProvider:
    name = "aeroapi"

    def __init__(
        self,
        api_key: str | None,
        *,
        airports: AirportDirectory | None = None,
        airlines: AirlineDirectory | None = None,
        usage: UsageTracker | None = None,
        monthly_cap: int | None = None,
        ignore_local_quota: bool = False,
        timeout_s: float = 10.0,
        session: requests.Session | None = None,
        base_url: str = BASE_URL,
    ) -> None:
        self.api_key = api_key
        self.airports = airports or AirportDirectory()
        self.airlines = airlines or AirlineDirectory()
        self.usage = usage
        self.monthly_cap = monthly_cap
        self.ignore_local_quota = ignore_local_quota
        self.timeout_s = timeout_s
        self.session = session or requests.Session()
        self.base_url = base_url.rstrip("/")

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _check_budget(self, cost: int = 1) -> None:
        if self.usage and not self.ignore_local_quota and not self.usage.can_call(
            self.name, self.monthly_cap, cost=cost
        ):
            used = self.usage.provider_total(self.name)
            raise QuotaExceededError(
                f"local AeroAPI monthly cap reached ({used}/{self.monthly_cap})"
            )

    def _get(self, path: str, *, endpoint_label: str) -> dict[str, Any]:
        if not self.api_key:
            raise MissingApiKeyError("AEROAPI_API_KEY not set")
        self._check_budget(cost=1)
        url = f"{self.base_url}{path}"
        try:
            resp = self.session.get(
                url,
                headers={"x-apikey": self.api_key, "Accept": "application/json"},
                timeout=self.timeout_s,
            )
        except requests.RequestException as exc:
            raise ProviderError(
                f"AeroAPI request failed: {redact_secret(str(exc), self.api_key)}"
            ) from exc

        if self.usage:
            self.usage.record(self.name, endpoint_label, count=1)

        if resp.status_code in {401, 403}:
            raise AuthError(f"AeroAPI auth failed (HTTP {resp.status_code})")
        if resp.status_code == 429:
            raise QuotaExceededError("AeroAPI rate/quota limit reached (HTTP 429)")
        if resp.status_code == 404:
            raise FlightNotFoundError("Flight not found in AeroAPI")
        if resp.status_code >= 400:
            detail = ""
            try:
                body = resp.json()
                detail = str(body.get("detail") or body.get("title") or "")
            except ValueError:
                detail = resp.text[:160]
            detail = redact_secret(detail, self.api_key)
            raise ProviderError(f"AeroAPI HTTP {resp.status_code}: {detail}".strip())

        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError("AeroAPI returned invalid JSON") from exc
        if not isinstance(data, dict):
            raise ProviderError("AeroAPI returned unexpected payload shape")
        return data

    def _build_airport(
        self,
        raw_airport: dict[str, Any] | None,
        *,
        scheduled: datetime | None,
        estimated: datetime | None,
        actual: datetime | None,
        terminal: str | None,
        gate: str | None,
        baggage: str | None = None,
    ) -> AirportInfo:
        info = raw_airport if isinstance(raw_airport, dict) else {}
        iata = info.get("code_iata")
        icao = info.get("code_icao") or info.get("code")
        name = info.get("name")
        city = info.get("city")
        tz = info.get("timezone")
        lookup = self.airports.lookup(iata=iata, icao=icao)
        coord: Coord | None = None
        if lookup:
            coord = Coord(lat=float(lookup["lat"]), lon=float(lookup["lon"]))
            name = name or lookup.get("name")
            city = city or lookup.get("city")
            iata = iata or lookup.get("iata")
            icao = icao or lookup.get("icao")
        delay = _delay_minutes(scheduled, actual or estimated)
        if delay is not None and abs(delay) < 1:
            delay = 0
        return AirportInfo(
            iata=iata.upper() if isinstance(iata, str) and iata else None,
            icao=icao.upper() if isinstance(icao, str) and icao else None,
            name=name,
            city=city,
            timezone=tz,
            terminal=str(terminal) if terminal else None,
            gate=str(gate) if gate else None,
            baggage=str(baggage) if baggage else None,
            delay_minutes=delay,
            scheduled=scheduled,
            estimated=estimated,
            actual=actual,
            coord=coord,
        )

    def _fetch_track(self, fa_flight_id: str) -> list[TrackPoint]:
        try:
            self._check_budget(cost=1)
        except QuotaExceededError:
            return []
        try:
            payload = self._get(
                f"/flights/{fa_flight_id}/track",
                endpoint_label="track",
            )
        except ProviderError:
            return []

        raw_positions = payload.get("positions")
        if not isinstance(raw_positions, list):
            return []
        points: list[TrackPoint] = []
        for pos in raw_positions:
            if not isinstance(pos, dict):
                continue
            lat = pos.get("latitude")
            lon = pos.get("longitude")
            if lat is None or lon is None:
                continue
            alt_hundreds = pos.get("altitude")
            alt_m = float(alt_hundreds) * 100.0 * FEET_TO_METERS if alt_hundreds is not None else None
            gs = pos.get("groundspeed")
            spd_kmh = float(gs) * KNOTS_TO_KMH if gs is not None else None
            hdg = pos.get("heading")
            points.append(
                TrackPoint(
                    coord=Coord(lat=float(lat), lon=float(lon)),
                    timestamp=parse_iso_datetime(pos.get("timestamp")),
                    altitude_m=alt_m,
                    speed_horizontal_kmh=spd_kmh,
                    heading_deg=float(hdg) if hdg is not None else None,
                    update_type=pos.get("update_type"),
                )
            )
        return points

    def fetch_flight(
        self,
        ident: str,
        *,
        force_icao: bool = False,
        include_track: bool = True,
    ) -> TrackedFlight:
        code, _ = parse_flight_ident(ident, force_icao=force_icao)
        payload = self._get(f"/flights/{code}", endpoint_label="flights")
        flights = payload.get("flights")
        if not isinstance(flights, list) or not flights:
            raise FlightNotFoundError(f"No AeroAPI flights found for {code}")

        item = _select_best_flight([f for f in flights if isinstance(f, dict)])

        dep = self._build_airport(
            item.get("origin"),
            scheduled=parse_iso_datetime(item.get("scheduled_out") or item.get("scheduled_off")),
            estimated=parse_iso_datetime(item.get("estimated_out") or item.get("estimated_off")),
            actual=parse_iso_datetime(item.get("actual_out") or item.get("actual_off")),
            terminal=item.get("terminal_origin"),
            gate=item.get("gate_origin"),
        )
        arr = self._build_airport(
            item.get("destination"),
            scheduled=parse_iso_datetime(item.get("scheduled_in") or item.get("scheduled_on")),
            estimated=parse_iso_datetime(item.get("estimated_in") or item.get("estimated_on")),
            actual=parse_iso_datetime(item.get("actual_in") or item.get("actual_on")),
            terminal=item.get("terminal_destination"),
            gate=item.get("gate_destination"),
            baggage=item.get("baggage_claim"),
        )

        raw_pos = item.get("last_position")
        live: LiveTelemetry | None = None
        if isinstance(raw_pos, dict) and raw_pos.get("latitude") is not None and raw_pos.get("longitude") is not None:
            alt_h = raw_pos.get("altitude")
            alt_m = float(alt_h) * 100.0 * FEET_TO_METERS if alt_h is not None else None
            gs = raw_pos.get("groundspeed")
            spd_kmh = float(gs) * KNOTS_TO_KMH if gs is not None else None
            hdg = raw_pos.get("heading")
            update_code = str(raw_pos.get("update_type") or "")
            trend_code = str(raw_pos.get("altitude_change") or "").upper()
            trend = {"C": "climbing", "D": "descending", "-": "level"}.get(trend_code)
            is_ground = (alt_h is not None and float(alt_h) <= 0) or update_code == "S"
            live = LiveTelemetry(
                updated=parse_iso_datetime(raw_pos.get("timestamp")),
                lat=float(raw_pos["latitude"]),
                lon=float(raw_pos["longitude"]),
                altitude_m=alt_m,
                direction_deg=float(hdg) if hdg is not None else None,
                speed_horizontal_kmh=spd_kmh,
                speed_vertical_mps=None,
                is_ground=is_ground,
                altitude_trend=trend,
                update_source=_UPDATE_TYPE_LABELS.get(update_code, update_code or None),
            )

        ac_type = item.get("aircraft_type")
        aircraft = AircraftInfo(
            registration=item.get("registration"),
            iata=None,
            icao=ac_type.upper() if isinstance(ac_type, str) and ac_type else None,
            icao24=None,
            model_name=lookup_aircraft_name(icao=ac_type),
        )

        raw_progress = item.get("progress_percent")
        provider_progress: float | None = None
        if isinstance(raw_progress, (int, float)):
            provider_progress = min(1.0, max(0.0, float(raw_progress) / 100.0))

        status = str(item.get("status") or ("Cancelled" if item.get("cancelled") else "Unknown"))
        if item.get("diverted"):
            status = f"{status} (Diverted)"

        position = estimate_position(
            dep, arr, live, status, provider_progress=provider_progress
        )

        track: list[TrackPoint] = []
        fa_flight_id = item.get("fa_flight_id")
        if include_track and isinstance(fa_flight_id, str) and fa_flight_id:
            track = self._fetch_track(fa_flight_id)

        op_iata = item.get("operator_iata")
        op_icao = item.get("operator_icao") or item.get("operator")
        airline_name = self.airlines.name_for(iata=op_iata, icao=op_icao) or op_icao or op_iata
        flight_iata = item.get("ident_iata")
        flight_icao = item.get("ident_icao") or item.get("ident")
        flight_number = str(item.get("flight_number")) if item.get("flight_number") is not None else None
        flight_date = dep.scheduled.date().isoformat() if dep.scheduled else None

        extra: dict[str, Any] = {}
        if fa_flight_id:
            extra["fa_flight_id"] = fa_flight_id
        if item.get("route"):
            extra["filed_route"] = item["route"]

        return TrackedFlight(
            flight_iata=flight_iata,
            flight_icao=flight_icao,
            flight_number=flight_number,
            airline_name=airline_name,
            status=status,
            flight_date=flight_date,
            departure=dep,
            arrival=arr,
            aircraft=aircraft,
            live=live,
            position=position,
            provider=self.name,
            track=track,
            extra=extra,
        )
