"""Aviationstack REST API provider."""

from __future__ import annotations

from typing import Any

import requests

from clfly.aircraft import lookup_aircraft_name
from clfly.airports import AirportDirectory
from clfly.geo import estimate_position
from clfly.models import AircraftInfo, AirportInfo, Coord, LiveTelemetry, TrackedFlight
from clfly.providers.base import (
    AuthError,
    FlightNotFoundError,
    HttpsRestrictedError,
    MissingApiKeyError,
    ProviderError,
    QuotaExceededError,
    parse_flight_ident,
    parse_iso_datetime,
    parse_unix_datetime,
    redact_secret,
)
from clfly.usage import UsageTracker


def _select_best_row(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def _rank(row: dict[str, Any]) -> tuple[int, int, str]:
        status = str(row.get("flight_status") or "").lower()
        has_live = 1 if isinstance(row.get("live"), dict) else 0
        if status == "active" and has_live:
            tier = 4
        elif status == "active":
            tier = 3
        elif status in {"scheduled", "en-route"}:
            tier = 2
        elif status == "landed":
            tier = 1
        else:
            tier = 0
        date = str(row.get("flight_date") or "")
        return (tier, has_live, date)

    return max(rows, key=_rank)


class AviationstackProvider:
    name = "aviationstack"

    def __init__(
        self,
        api_key: str | None,
        *,
        use_https: bool = False,
        airports: AirportDirectory | None = None,
        usage: UsageTracker | None = None,
        monthly_cap: int | None = None,
        ignore_local_quota: bool = False,
        allow_airport_fallback: bool = True,
        timeout_s: float = 10.0,
        session: requests.Session | None = None,
    ) -> None:
        self.api_key = api_key
        self.use_https = use_https
        self.airports = airports or AirportDirectory()
        self.usage = usage
        self.monthly_cap = monthly_cap
        self.ignore_local_quota = ignore_local_quota
        self.allow_airport_fallback = allow_airport_fallback
        self.timeout_s = timeout_s
        self.session = session or requests.Session()

    @property
    def base_url(self) -> str:
        scheme = "https" if self.use_https else "http"
        return f"{scheme}://api.aviationstack.com/v1"

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _check_budget(self) -> None:
        if self.usage and not self.ignore_local_quota and not self.usage.can_call(
            self.name, self.monthly_cap, cost=1
        ):
            used = self.usage.provider_total(self.name)
            raise QuotaExceededError(
                f"local Aviationstack monthly cap reached ({used}/{self.monthly_cap})"
            )

    def _get(self, endpoint: str, params: dict[str, str], *, endpoint_label: str) -> dict[str, Any]:
        if not self.api_key:
            raise MissingApiKeyError("AVIATIONSTACK_API_KEY not set")
        self._check_budget()
        query = {"access_key": self.api_key, **params}
        url = f"{self.base_url}/{endpoint.lstrip('/')}"
        try:
            resp = self.session.get(url, params=query, timeout=self.timeout_s)
        except requests.RequestException as exc:
            raise ProviderError(
                f"Aviationstack request failed: {redact_secret(str(exc), self.api_key)}"
            ) from exc

        if self.usage:
            self.usage.record(self.name, endpoint_label, count=1)

        if resp.status_code == 429:
            raise QuotaExceededError("Aviationstack rate/usage limit reached (HTTP 429)")

        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError(f"Aviationstack HTTP {resp.status_code} invalid JSON") from exc

        if not isinstance(data, dict):
            raise ProviderError("Aviationstack returned unexpected payload shape")

        err = data.get("error")
        if isinstance(err, dict):
            code = str(err.get("code") or "")
            msg = redact_secret(str(err.get("message") or code), self.api_key)
            if code in {"invalid_access_key", "inactive_user"}:
                raise AuthError(f"Aviationstack auth error: {msg}")
            if code == "https_access_restricted":
                raise HttpsRestrictedError(
                    "Aviationstack free tier does not support HTTPS; omit --aviationstack-https"
                )
            if code in {"usage_limit_reached", "rate_limit_reached"}:
                raise QuotaExceededError(f"Aviationstack quota hit: {msg}")
            raise ProviderError(f"Aviationstack error ({code}): {msg}")

        if resp.status_code >= 400:
            raise ProviderError(f"Aviationstack HTTP {resp.status_code}")

        return data

    def _resolve_airport_coord(self, iata: str | None, icao: str | None) -> tuple[Coord | None, str | None, str | None]:
        entry = self.airports.lookup(iata=iata, icao=icao)
        if entry:
            return (
                Coord(lat=float(entry["lat"]), lon=float(entry["lon"])),
                entry.get("name"),
                entry.get("city"),
            )
        if not self.allow_airport_fallback or not (iata or icao):
            return (None, None, None)
        params = {"iata_code": iata} if iata else {"icao_code": str(icao)}
        try:
            data = self._get("airports", params, endpoint_label="airports")
        except ProviderError:
            return (None, None, None)
        rows = data.get("data")
        if not isinstance(rows, list) or not rows:
            return (None, None, None)
        row = rows[0]
        try:
            lat = float(row["latitude"])
            lon = float(row["longitude"])
        except (KeyError, TypeError, ValueError):
            return (None, None, None)
        name = row.get("airport_name")
        self.airports.store(
            iata=row.get("iata_code") or iata,
            icao=row.get("icao_code") or icao,
            lat=lat,
            lon=lon,
            name=name,
        )
        return (Coord(lat=lat, lon=lon), name, None)

    def _build_airport(self, raw: dict[str, Any] | None) -> AirportInfo:
        info = raw if isinstance(raw, dict) else {}
        iata = info.get("iata")
        icao = info.get("icao")
        coord, cached_name, city = self._resolve_airport_coord(iata, icao)
        delay_raw = info.get("delay")
        delay = int(delay_raw) if isinstance(delay_raw, (int, float)) else None
        return AirportInfo(
            iata=iata.upper() if isinstance(iata, str) and iata else None,
            icao=icao.upper() if isinstance(icao, str) and icao else None,
            name=info.get("airport") or cached_name,
            city=city,
            timezone=info.get("timezone"),
            terminal=str(info["terminal"]) if info.get("terminal") else None,
            gate=str(info["gate"]) if info.get("gate") else None,
            baggage=str(info["baggage"]) if info.get("baggage") else None,
            delay_minutes=delay,
            scheduled=parse_iso_datetime(info.get("scheduled")),
            estimated=parse_iso_datetime(info.get("estimated")),
            actual=parse_iso_datetime(info.get("actual")),
            runway_estimated=parse_iso_datetime(info.get("estimated_runway")),
            runway_actual=parse_iso_datetime(info.get("actual_runway")),
            coord=coord,
        )

    def fetch_flight(
        self,
        ident: str,
        *,
        force_icao: bool = False,
        include_track: bool = True,
    ) -> TrackedFlight:
        del include_track  # Aviationstack does not expose historical track polylines
        code, kind = parse_flight_ident(ident, force_icao=force_icao)
        param_key = "flight_icao" if kind == "icao" else "flight_iata"
        payload = self._get("flights", {param_key: code}, endpoint_label="flights")
        rows = payload.get("data")
        if not isinstance(rows, list) or not rows:
            raise FlightNotFoundError(f"No Aviationstack flights found for {code}")

        row = _select_best_row([r for r in rows if isinstance(r, dict)])
        dep = self._build_airport(row.get("departure"))
        arr = self._build_airport(row.get("arrival"))

        raw_live = row.get("live")
        live: LiveTelemetry | None = None
        if (
            isinstance(raw_live, dict)
            and raw_live.get("latitude") is not None
            and raw_live.get("longitude") is not None
        ):
            alt = raw_live.get("altitude")
            hdg = raw_live.get("direction")
            spd_h = raw_live.get("speed_horizontal")
            spd_v = raw_live.get("speed_vertical")
            live = LiveTelemetry(
                updated=parse_unix_datetime(raw_live.get("updated")),
                lat=float(raw_live["latitude"]),
                lon=float(raw_live["longitude"]),
                altitude_m=float(alt) if alt is not None else None,
                direction_deg=float(hdg) if hdg is not None else None,
                speed_horizontal_kmh=float(spd_h) if spd_h is not None else None,
                speed_vertical_mps=float(spd_v) if spd_v is not None else None,
                is_ground=bool(raw_live.get("is_ground")),
                update_source="ADS-B",
            )

        raw_ac = row.get("aircraft") if isinstance(row.get("aircraft"), dict) else {}
        ac_iata = raw_ac.get("iata") if raw_ac else None
        ac_icao = raw_ac.get("icao") if raw_ac else None
        aircraft = (
            AircraftInfo(
                registration=raw_ac.get("registration"),
                iata=ac_iata.upper() if isinstance(ac_iata, str) and ac_iata else None,
                icao=ac_icao.upper() if isinstance(ac_icao, str) and ac_icao else None,
                icao24=raw_ac.get("icao24"),
                model_name=lookup_aircraft_name(icao=ac_icao, iata=ac_iata),
            )
            if raw_ac
            else None
        )

        raw_flight = row.get("flight") if isinstance(row.get("flight"), dict) else {}
        raw_airline = row.get("airline") if isinstance(row.get("airline"), dict) else {}
        status_raw = str(row.get("flight_status") or "unknown").strip().lower()
        status = status_raw.capitalize()
        position = estimate_position(dep, arr, live, status)

        codeshares: list[str] = []
        raw_cs = raw_flight.get("codeshared")
        if isinstance(raw_cs, dict):
            cs_code = raw_cs.get("flight_iata") or raw_cs.get("flight_icao")
            if isinstance(cs_code, str) and cs_code.strip():
                codeshares.append(cs_code.strip().upper())

        return TrackedFlight(
            flight_iata=raw_flight.get("iata"),
            flight_icao=raw_flight.get("icao"),
            flight_number=raw_flight.get("number"),
            airline_name=raw_airline.get("name"),
            status=status,
            flight_date=row.get("flight_date"),
            departure=dep,
            arrival=arr,
            aircraft=aircraft,
            live=live,
            position=position,
            provider=self.name,
            codeshares=codeshares,
            diverted=(status_raw == "diverted"),
            cancelled=(status_raw == "cancelled"),
        )
