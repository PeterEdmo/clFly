"""Zero-key adsb.lol live ADS-B provider with adsbdb route enrichment."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import requests

from clfly.aircraft import lookup_aircraft_name
from clfly.airlines import AirlineDirectory
from clfly.airports import AirportDirectory
from clfly.geo import estimate_position
from clfly.models import AircraftInfo, AirportInfo, Coord, LiveTelemetry, TrackedFlight
from clfly.providers.base import (
    FEET_TO_METERS,
    FPM_TO_MPS,
    KNOTS_TO_KMH,
    FlightNotFoundError,
    ProviderError,
    QuotaExceededError,
    parse_flight_ident,
)

ADSBLOL_BASE_URL = "https://api.adsb.lol/v2"
ADSBDB_BASE_URL = "https://api.adsbdb.com/v0"


def _pick_aircraft(ac_list: list[dict[str, Any]]) -> dict[str, Any]:
    def _rank(item: dict[str, Any]) -> tuple[int, int]:
        has_pos = 1 if item.get("lat") is not None and item.get("lon") is not None else 0
        airborne = 1 if item.get("alt_baro") not in (None, "ground") else 0
        return (has_pos, airborne)

    return max(ac_list, key=_rank)


class AdsbLolProvider:
    name = "adsblol"

    def __init__(
        self,
        *,
        airports: AirportDirectory | None = None,
        airlines: AirlineDirectory | None = None,
        timeout_s: float = 10.0,
        session: requests.Session | None = None,
        adsblol_base_url: str = ADSBLOL_BASE_URL,
        adsbdb_base_url: str = ADSBDB_BASE_URL,
    ) -> None:
        self.airports = airports or AirportDirectory()
        self.airlines = airlines or AirlineDirectory()
        self.timeout_s = timeout_s
        self.session = session or requests.Session()
        self.adsblol_base_url = adsblol_base_url.rstrip("/")
        self.adsbdb_base_url = adsbdb_base_url.rstrip("/")
        self._route_cache: dict[str, dict[str, Any] | None] = {}

    def is_configured(self) -> bool:
        return True

    def _fetch_route(self, callsign: str) -> dict[str, Any] | None:
        if callsign in self._route_cache:
            return self._route_cache[callsign]
        try:
            resp = self.session.get(
                f"{self.adsbdb_base_url}/callsign/{callsign}",
                timeout=min(self.timeout_s, 5.0),
            )
            if resp.status_code != 200:
                self._route_cache[callsign] = None
                return None
            data = resp.json()
        except (requests.RequestException, ValueError):
            return None
        route = data.get("response", {}).get("flightroute") if isinstance(data, dict) else None
        result = route if isinstance(route, dict) else None
        self._route_cache[callsign] = result
        return result

    def _airport_from_adsbdb(self, raw: dict[str, Any] | None) -> AirportInfo:
        if not isinstance(raw, dict):
            return AirportInfo()
        iata = raw.get("iata_code")
        icao = raw.get("icao_code")
        coord: Coord | None = None
        if raw.get("latitude") is not None and raw.get("longitude") is not None:
            coord = Coord(lat=float(raw["latitude"]), lon=float(raw["longitude"]))
        else:
            coord = self.airports.lookup_coord(iata=iata, icao=icao)
        return AirportInfo(
            iata=iata.upper() if isinstance(iata, str) and iata else None,
            icao=icao.upper() if isinstance(icao, str) and icao else None,
            name=raw.get("name"),
            city=raw.get("municipality"),
            coord=coord,
        )

    def fetch_flight(
        self,
        ident: str,
        *,
        force_icao: bool = False,
        include_track: bool = True,
    ) -> TrackedFlight:
        del include_track
        code, kind = parse_flight_ident(ident, force_icao=force_icao)
        callsign = self.airlines.to_icao_callsign(code, force_icao=force_icao)

        url = f"{self.adsblol_base_url}/callsign/{callsign}"
        try:
            resp = self.session.get(url, timeout=self.timeout_s)
        except requests.RequestException as exc:
            raise ProviderError(f"adsb.lol request failed: {exc}") from exc

        if resp.status_code == 429:
            raise QuotaExceededError("adsb.lol rate limit reached (HTTP 429)")
        if resp.status_code >= 400:
            raise ProviderError(f"adsb.lol HTTP {resp.status_code}")

        try:
            payload = resp.json()
        except ValueError as exc:
            raise ProviderError("adsb.lol returned invalid JSON") from exc

        ac_list = payload.get("ac") if isinstance(payload, dict) else None
        if not isinstance(ac_list, list) or not ac_list:
            raise FlightNotFoundError(f"No live ADS-B aircraft found for callsign {callsign}")

        ac = _pick_aircraft([a for a in ac_list if isinstance(a, dict)])
        if ac.get("lat") is None or ac.get("lon") is None:
            raise FlightNotFoundError(f"Aircraft {callsign} is not currently reporting coordinates")

        alt_baro = ac.get("alt_baro")
        is_ground = alt_baro == "ground"
        alt_m: float | None = None
        if isinstance(alt_baro, (int, float)):
            alt_m = float(alt_baro) * FEET_TO_METERS
        elif is_ground:
            alt_m = 0.0

        gs = ac.get("gs")
        tas = ac.get("tas")
        track_deg = ac.get("track")
        baro_rate = ac.get("baro_rate")
        now_ts = datetime.now(UTC)
        seen_pos = ac.get("seen_pos")
        updated = now_ts
        if isinstance(seen_pos, (int, float)) and seen_pos >= 0:
            from datetime import timedelta

            updated = now_ts - timedelta(seconds=float(seen_pos))

        live = LiveTelemetry(
            updated=updated,
            lat=float(ac["lat"]),
            lon=float(ac["lon"]),
            altitude_m=alt_m,
            direction_deg=float(track_deg) if isinstance(track_deg, (int, float)) else None,
            speed_horizontal_kmh=float(gs) * KNOTS_TO_KMH if isinstance(gs, (int, float)) else None,
            speed_vertical_mps=(
                float(baro_rate) * FPM_TO_MPS if isinstance(baro_rate, (int, float)) else None
            ),
            is_ground=is_ground,
            tas_kmh=float(tas) * KNOTS_TO_KMH if isinstance(tas, (int, float)) else None,
            update_source="ADS-B (adsb.lol)",
        )

        ac_type = ac.get("t")
        aircraft = AircraftInfo(
            registration=ac.get("r"),
            iata=None,
            icao=ac_type.upper() if isinstance(ac_type, str) and ac_type else None,
            icao24=str(ac.get("hex")).upper() if ac.get("hex") else None,
            model_name=lookup_aircraft_name(icao=ac_type),
        )

        route = self._fetch_route(callsign)
        dep = self._airport_from_adsbdb(route.get("origin") if route else None)
        arr = self._airport_from_adsbdb(route.get("destination") if route else None)
        airline_raw = route.get("airline") if route and isinstance(route.get("airline"), dict) else {}
        airline_name = airline_raw.get("name") or self.airlines.name_for(
            icao=callsign[:3] if len(callsign) >= 4 and callsign[:3].isalpha() else None
        )

        flight_iata = (route.get("callsign_iata") if route else None) or (code if kind == "iata" else None)
        flight_icao = (route.get("callsign_icao") if route else None) or str(ac.get("flight") or callsign).strip()
        status = "On Ground" if is_ground else "Active"
        position = estimate_position(dep, arr, live, status, now=now_ts)

        extra: dict[str, Any] = {}
        if ac.get("squawk"):
            extra["squawk"] = str(ac["squawk"])
        if ac.get("mach") is not None:
            extra["mach"] = float(ac["mach"])

        return TrackedFlight(
            flight_iata=flight_iata,
            flight_icao=flight_icao,
            flight_number=None,
            airline_name=airline_name,
            status=status,
            flight_date=now_ts.date().isoformat(),
            departure=dep,
            arrival=arr,
            aircraft=aircraft,
            live=live,
            position=position,
            provider=self.name,
            extra=extra,
        )
