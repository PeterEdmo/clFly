"""Zero-key adsb.lol live ADS-B provider with adsbdb route enrichment."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import requests

from clfly.aircraft import lookup_aircraft_name
from clfly.airlines import AirlineDirectory
from clfly.airports import AirportDirectory
from clfly.geo import estimate_position, haversine_km, initial_bearing_deg
from clfly.models import (
    AircraftInfo,
    AirportInfo,
    AirspaceSnapshot,
    Coord,
    LiveTelemetry,
    NearbyAircraft,
    TrackedFlight,
)
from clfly.providers.base import (
    FEET_TO_METERS,
    FPM_TO_MPS,
    KNOTS_TO_KMH,
    FlightNotFoundError,
    ProviderError,
    QuotaExceededError,
    normalize_registration,
    parse_flight_ident,
)

ADSBLOL_BASE_URL = "https://api.adsb.lol/v2"
ADSBDB_BASE_URL = "https://api.adsbdb.com/v0"


def _opt_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _opt_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return round(value)
    return None


def _parse_emergency(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if not text or text == "none":
        return None
    return text


def _detect_update_source(ac: dict[str, Any]) -> str:
    src_type = str(ac.get("type") or "").strip().lower()
    if src_type == "mlat":
        return "MLAT (adsb.lol)"
    if src_type.startswith("tisb"):
        return "TIS-B (adsb.lol)"
    if src_type.startswith("adsr"):
        return "ADS-R (adsb.lol)"
    if src_type.startswith("mode_s"):
        return "Mode-S (adsb.lol)"
    mlat_list = ac.get("mlat")
    if isinstance(mlat_list, list) and any(k in mlat_list for k in ("lat", "lon")):
        return "MLAT (adsb.lol)"
    tisb_list = ac.get("tisb")
    if isinstance(tisb_list, list) and any(k in tisb_list for k in ("lat", "lon")):
        return "TIS-B (adsb.lol)"
    return "ADS-B (adsb.lol)"


def _parse_alt_meters(value: Any) -> tuple[float | None, bool]:
    if value == "ground":
        return (0.0, True)
    num = _opt_float(value)
    if num is None:
        return (None, False)
    return (num * FEET_TO_METERS, False)


def _parse_live_aircraft(ac: dict[str, Any], now_ts: datetime) -> LiveTelemetry:
    alt_m, is_ground = _parse_alt_meters(ac.get("alt_baro"))
    alt_geom_m, _ = _parse_alt_meters(ac.get("alt_geom"))

    gs = _opt_float(ac.get("gs"))
    tas = _opt_float(ac.get("tas"))
    ias = _opt_float(ac.get("ias"))
    mach = _opt_float(ac.get("mach"))
    track_deg = _opt_float(ac.get("track"))
    baro_rate = _opt_float(ac.get("baro_rate"))
    geom_rate = _opt_float(ac.get("geom_rate"))
    wind_dir = _opt_float(ac.get("wd"))
    wind_spd = _opt_float(ac.get("ws"))
    oat = _opt_float(ac.get("oat"))
    tat = _opt_float(ac.get("tat"))
    nav_alt = _opt_float(ac.get("nav_altitude_mcp"))
    nav_hdg = _opt_float(ac.get("nav_heading"))
    nav_qnh = _opt_float(ac.get("nav_qnh"))
    rssi = _opt_float(ac.get("rssi"))

    raw_modes = ac.get("nav_modes")
    nav_modes = (
        tuple(m.strip() for m in raw_modes if isinstance(m, str) and m.strip())
        if isinstance(raw_modes, list)
        else ()
    )

    seen_pos = _opt_float(ac.get("seen_pos"))
    updated = now_ts - timedelta(seconds=seen_pos) if seen_pos is not None and seen_pos >= 0 else now_ts

    squawk_raw = ac.get("squawk")
    squawk = str(squawk_raw).strip() if squawk_raw is not None and str(squawk_raw).strip() else None
    cat_raw = ac.get("category")
    category = cat_raw.strip() if isinstance(cat_raw, str) and cat_raw.strip() else None

    return LiveTelemetry(
        updated=updated,
        lat=float(ac["lat"]),
        lon=float(ac["lon"]),
        altitude_m=alt_m,
        direction_deg=track_deg,
        speed_horizontal_kmh=gs * KNOTS_TO_KMH if gs is not None else None,
        speed_vertical_mps=baro_rate * FPM_TO_MPS if baro_rate is not None else None,
        is_ground=is_ground,
        tas_kmh=tas * KNOTS_TO_KMH if tas is not None else None,
        update_source=_detect_update_source(ac),
        ias_kmh=ias * KNOTS_TO_KMH if ias is not None else None,
        mach=mach,
        altitude_geom_m=alt_geom_m,
        geom_vertical_mps=geom_rate * FPM_TO_MPS if geom_rate is not None else None,
        wind_dir_deg=wind_dir,
        wind_speed_kmh=wind_spd * KNOTS_TO_KMH if wind_spd is not None else None,
        oat_c=oat,
        tat_c=tat,
        nav_altitude_mcp_m=nav_alt * FEET_TO_METERS if nav_alt is not None else None,
        nav_heading_deg=nav_hdg,
        nav_qnh_hpa=nav_qnh,
        nav_modes=nav_modes,
        emergency=_parse_emergency(ac.get("emergency")),
        squawk=squawk,
        category=category,
        db_flags=_opt_int(ac.get("dbFlags")),
        rssi=rssi,
    )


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

    def _get_adsblol(self, path: str) -> dict[str, Any]:
        url = f"{self.adsblol_base_url}{path}"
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

        if not isinstance(payload, dict):
            raise ProviderError("adsb.lol returned unexpected payload shape")
        return payload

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
        country = raw.get("country_name") or raw.get("country_iso_name")
        return AirportInfo(
            iata=iata.upper() if isinstance(iata, str) and iata else None,
            icao=icao.upper() if isinstance(icao, str) and icao else None,
            name=raw.get("name"),
            city=raw.get("municipality"),
            country=country if isinstance(country, str) and country else None,
            elevation_ft=_opt_int(raw.get("elevation")),
            coord=coord,
        )

    def _build_tracked_flight(
        self,
        ac: dict[str, Any],
        *,
        callsign: str | None,
        code_iata: str | None = None,
        now_ts: datetime,
    ) -> TrackedFlight:
        live = _parse_live_aircraft(ac, now_ts)

        ac_type = ac.get("t")
        desc = ac.get("desc")
        model_name = lookup_aircraft_name(icao=ac_type) or (
            desc.strip() if isinstance(desc, str) and desc.strip() else None
        )
        aircraft = AircraftInfo(
            registration=ac.get("r"),
            iata=None,
            icao=ac_type.upper() if isinstance(ac_type, str) and ac_type else None,
            icao24=str(ac.get("hex")).upper() if ac.get("hex") else None,
            model_name=model_name,
        )

        route = self._fetch_route(callsign) if callsign else None
        dep = self._airport_from_adsbdb(route.get("origin") if route else None)
        arr = self._airport_from_adsbdb(route.get("destination") if route else None)
        midpoint_raw = route.get("midpoint") if route else None
        midpoint = self._airport_from_adsbdb(midpoint_raw) if isinstance(midpoint_raw, dict) else None

        airline_raw = route.get("airline") if route and isinstance(route.get("airline"), dict) else {}
        airline_name = airline_raw.get("name") or (
            self.airlines.name_for(
                icao=callsign[:3] if callsign and len(callsign) >= 4 and callsign[:3].isalpha() else None
            )
            if callsign
            else None
        )
        airline_country = airline_raw.get("country") if isinstance(airline_raw.get("country"), str) else None
        airline_callsign = airline_raw.get("callsign") if isinstance(airline_raw.get("callsign"), str) else None

        flight_iata = (route.get("callsign_iata") if route else None) or code_iata
        raw_ac_flight = str(ac.get("flight") or "").strip()
        flight_icao = (route.get("callsign_icao") if route else None) or raw_ac_flight or callsign
        status = "On Ground" if live.is_ground else "Active"
        position = estimate_position(dep, arr, live, status, now=now_ts)

        extra: dict[str, Any] = {}
        if live.squawk:
            extra["squawk"] = live.squawk
        if live.mach is not None:
            extra["mach"] = live.mach
        own_op = ac.get("ownOp")
        if isinstance(own_op, str) and own_op.strip():
            extra["owner"] = own_op.strip()
        year_raw = ac.get("year")
        if year_raw is not None and str(year_raw).strip():
            extra["year"] = str(year_raw).strip()

        return TrackedFlight(
            flight_iata=flight_iata,
            flight_icao=flight_icao,
            flight_number=None,
            airline_name=airline_name,
            airline_country=airline_country,
            airline_callsign=airline_callsign,
            status=status,
            flight_date=now_ts.date().isoformat(),
            departure=dep,
            arrival=arr,
            midpoint=midpoint,
            aircraft=aircraft,
            live=live,
            position=position,
            provider=self.name,
            extra=extra,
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

        payload = self._get_adsblol(f"/callsign/{callsign}")
        ac_list = payload.get("ac")
        if not isinstance(ac_list, list) or not ac_list:
            raise FlightNotFoundError(f"No live ADS-B aircraft found for callsign {callsign}")

        ac = _pick_aircraft([a for a in ac_list if isinstance(a, dict)])
        if ac.get("lat") is None or ac.get("lon") is None:
            raise FlightNotFoundError(f"Aircraft {callsign} is not currently reporting coordinates")

        return self._build_tracked_flight(
            ac,
            callsign=callsign,
            code_iata=code if kind == "iata" else None,
            now_ts=datetime.now(UTC),
        )

    def fetch_by_registration(
        self,
        reg: str,
        *,
        include_track: bool = True,
    ) -> TrackedFlight:
        del include_track
        clean_reg = normalize_registration(reg)
        payload = self._get_adsblol(f"/reg/{clean_reg}")
        ac_list = payload.get("ac")
        if not isinstance(ac_list, list) or not ac_list:
            raise FlightNotFoundError(f"No live ADS-B aircraft found for registration {clean_reg}")

        ac = _pick_aircraft([a for a in ac_list if isinstance(a, dict)])
        if ac.get("lat") is None or ac.get("lon") is None:
            raise FlightNotFoundError(
                f"Aircraft {clean_reg} is not currently reporting coordinates"
            )

        raw_callsign = str(ac.get("flight") or "").strip().upper()
        callsign = raw_callsign if raw_callsign else None
        return self._build_tracked_flight(
            ac,
            callsign=callsign,
            code_iata=None,
            now_ts=datetime.now(UTC),
        )

    def fetch_nearby(
        self,
        center: Coord,
        radius_nm: float,
        *,
        center_label: str = "",
    ) -> AirspaceSnapshot:
        if radius_nm <= 0:
            raise ValueError("Radar radius must be positive.")
        radius_int = max(1, min(250, round(radius_nm)))
        payload = self._get_adsblol(f"/point/{center.lat:.4f}/{center.lon:.4f}/{radius_int}")
        raw_ac = payload.get("ac")
        items = [a for a in raw_ac if isinstance(a, dict)] if isinstance(raw_ac, list) else []

        now_ts = datetime.now(UTC)
        aircraft: list[NearbyAircraft] = []
        for ac in items:
            lat = _opt_float(ac.get("lat"))
            lon = _opt_float(ac.get("lon"))
            hex_code = str(ac.get("hex") or "").strip().upper()
            if lat is None or lon is None or not hex_code:
                continue
            pos = Coord(lat=lat, lon=lon)
            alt_m, is_ground = _parse_alt_meters(ac.get("alt_baro"))
            gs = _opt_float(ac.get("gs"))
            rate = _opt_float(ac.get("baro_rate"))
            if rate is None:
                rate = _opt_float(ac.get("geom_rate"))
            raw_flight = str(ac.get("flight") or "").strip().upper()
            reg_raw = ac.get("r")
            type_raw = ac.get("t")
            desc_raw = ac.get("desc")
            sqk_raw = ac.get("squawk")
            aircraft.append(
                NearbyAircraft(
                    hex=hex_code,
                    lat=lat,
                    lon=lon,
                    distance_km=haversine_km(center, pos),
                    bearing_deg=initial_bearing_deg(center, pos),
                    callsign=raw_flight or None,
                    registration=reg_raw.strip().upper() if isinstance(reg_raw, str) and reg_raw.strip() else None,
                    aircraft_type=type_raw.strip().upper() if isinstance(type_raw, str) and type_raw.strip() else None,
                    description=desc_raw.strip() if isinstance(desc_raw, str) and desc_raw.strip() else None,
                    altitude_m=alt_m,
                    is_ground=is_ground,
                    speed_kmh=gs * KNOTS_TO_KMH if gs is not None else None,
                    vertical_mps=rate * FPM_TO_MPS if rate is not None else None,
                    heading_deg=_opt_float(ac.get("track")),
                    squawk=str(sqk_raw).strip() if sqk_raw is not None and str(sqk_raw).strip() else None,
                    emergency=_parse_emergency(ac.get("emergency")),
                    db_flags=_opt_int(ac.get("dbFlags")),
                    seen_pos_s=_opt_float(ac.get("seen_pos")),
                )
            )

        aircraft.sort(key=lambda a: (0 if a.is_emergency else 1, a.distance_km))
        return AirspaceSnapshot(
            center=center,
            center_label=center_label or f"{center.lat:.2f},{center.lon:.2f}",
            radius_nm=float(radius_int),
            captured_at=now_ts,
            aircraft=aircraft,
            provider=self.name,
            total_seen=len(items),
        )
