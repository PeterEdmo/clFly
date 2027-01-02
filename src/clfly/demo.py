"""Offline demo flight fixtures covering live track, estimated, antimeridian, and adsb.lol fallback."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

from clfly.aircraft import lookup_aircraft_name
from clfly.airports import AirportDirectory
from clfly.geo import (
    dest_point,
    estimate_position,
    haversine_km,
    initial_bearing_deg,
    slerp_coord,
)
from clfly.models import (
    AircraftInfo,
    AirportInfo,
    AirspaceSnapshot,
    Coord,
    FlightPlanInfo,
    LiveTelemetry,
    NearbyAircraft,
    TrackedFlight,
    TrackPoint,
)
from clfly.providers.base import NM_TO_KM

DEMO_CODES: tuple[str, ...] = ("BA177", "JL43", "QF11", "DAL1")


def _airport(
    airports: AirportDirectory,
    iata: str,
    *,
    terminal: str | None = None,
    gate: str | None = None,
    baggage: str | None = None,
    delay_minutes: int | None = None,
    scheduled: datetime | None = None,
    estimated: datetime | None = None,
    actual: datetime | None = None,
) -> AirportInfo:
    entry = airports.lookup(iata=iata) or {}
    coord = (
        Coord(lat=float(entry["lat"]), lon=float(entry["lon"]))
        if "lat" in entry and "lon" in entry
        else None
    )
    return AirportInfo(
        iata=iata,
        icao=entry.get("icao"),
        name=entry.get("name"),
        city=entry.get("city"),
        terminal=terminal,
        gate=gate,
        baggage=baggage,
        delay_minutes=delay_minutes,
        scheduled=scheduled,
        estimated=estimated,
        actual=actual,
        coord=coord,
    )


def build_demo_flight(code: str = "BA177") -> TrackedFlight:
    """Return a realistic offline TrackedFlight fixture."""
    key = code.strip().upper()
    airports = AirportDirectory()
    now = datetime.now(UTC)

    if key == "JL43":
        dep = _airport(
            airports,
            "HND",
            terminal="3",
            gate="112",
            delay_minutes=10,
            scheduled=now - timedelta(hours=6, minutes=20),
            actual=now - timedelta(hours=6, minutes=10),
        )
        arr = _airport(
            airports,
            "LHR",
            terminal="3",
            gate="24",
            scheduled=now + timedelta(hours=7, minutes=20),
            estimated=now + timedelta(hours=7, minutes=25),
        )
        pos = estimate_position(dep, arr, None, "Active", now=now)
        return TrackedFlight(
            flight_iata="JL43",
            flight_icao="JAL43",
            flight_number="43",
            airline_name="Japan Airlines",
            status="Active",
            flight_date=now.date().isoformat(),
            departure=dep,
            arrival=arr,
            aircraft=AircraftInfo(
                registration="JA737J",
                iata="77W",
                icao="B77W",
                icao24="86D6C8",
                model_name=lookup_aircraft_name(icao="B77W"),
            ),
            live=None,
            position=pos,
            provider="aviationstack",
            fallback_notes=["demo fixture: live ADS-B unavailable, estimated from schedule"],
        )

    if key == "QF11":
        dep = _airport(
            airports,
            "SYD",
            terminal="1",
            gate="25",
            delay_minutes=0,
            scheduled=now - timedelta(hours=7, minutes=45),
            actual=now - timedelta(hours=7, minutes=45),
        )
        arr = _airport(
            airports,
            "LAX",
            terminal="B",
            gate="154",
            scheduled=now + timedelta(hours=5, minutes=45),
            estimated=now + timedelta(hours=5, minutes=40),
        )
        assert dep.coord and arr.coord
        cur = slerp_coord(dep.coord, arr.coord, 0.56)
        nxt = slerp_coord(dep.coord, arr.coord, 0.57)
        live = LiveTelemetry(
            updated=now - timedelta(seconds=42),
            lat=cur.lat,
            lon=cur.lon,
            altitude_m=11582.4,  # FL380
            direction_deg=initial_bearing_deg(cur, nxt),
            speed_horizontal_kmh=944.5,  # ~510 kt
            speed_vertical_mps=0.0,
            is_ground=False,
            altitude_trend="level",
            update_source="Oceanic",
        )
        pos = estimate_position(dep, arr, live, "En Route", now=now)
        return TrackedFlight(
            flight_iata="QF11",
            flight_icao="QFA11",
            flight_number="11",
            airline_name="Qantas",
            status="En Route",
            flight_date=now.date().isoformat(),
            departure=dep,
            arrival=arr,
            aircraft=AircraftInfo(
                registration="VH-OQA",
                iata="388",
                icao="A388",
                icao24="7C4920",
                model_name=lookup_aircraft_name(icao="A388"),
            ),
            live=live,
            position=pos,
            provider="aeroapi",
            fallback_notes=["demo fixture: transpacific antimeridian crossing"],
        )

    if key in {"DAL1", "DL1"}:
        dep = _airport(airports, "JFK")
        arr = _airport(airports, "LHR")
        assert dep.coord and arr.coord
        cur = slerp_coord(dep.coord, arr.coord, 0.42)
        nxt = slerp_coord(dep.coord, arr.coord, 0.43)
        live = LiveTelemetry(
            updated=now - timedelta(seconds=14),
            lat=cur.lat,
            lon=cur.lon,
            altitude_m=11277.6,  # FL370
            direction_deg=initial_bearing_deg(cur, nxt),
            speed_horizontal_kmh=981.6,  # 530 kt GS (tailwind)
            tas_kmh=903.8,  # 488 kt TAS
            speed_vertical_mps=0.0,
            is_ground=False,
            update_source="ADS-B (adsb.lol)",
            ias_kmh=518.6,  # ~280 kt
            mach=0.85,
            altitude_geom_m=11415.0,
            wind_dir_deg=(initial_bearing_deg(cur, nxt) + 170.0) % 360.0,
            wind_speed_kmh=83.3,  # 45 kt near-tailwind
            oat_c=-54.0,
            tat_c=-26.0,
            nav_altitude_mcp_m=11277.6,
            nav_heading_deg=round(initial_bearing_deg(cur, nxt)),
            nav_qnh_hpa=1013.2,
            nav_modes=("autopilot", "vnav", "lnav"),
            squawk="2143",
            category="A5",
            db_flags=0,
            rssi=-16.4,
        )
        pos = estimate_position(dep, arr, live, "Active", now=now)
        return TrackedFlight(
            flight_iata="DL1",
            flight_icao="DAL1",
            flight_number=None,
            airline_name="Delta Air Lines",
            airline_country="United States",
            airline_callsign="DELTA",
            status="Active",
            flight_date=now.date().isoformat(),
            departure=dep,
            arrival=arr,
            aircraft=AircraftInfo(
                registration="N502DN",
                iata=None,
                icao="A359",
                icao24="A641B3",
                model_name=lookup_aircraft_name(icao="A359"),
            ),
            live=live,
            position=pos,
            provider="adsblol",
            fallback_notes=[
                "aeroapi: local cap reached (500/500)",
                "aviationstack: usage limit reached",
            ],
            extra={"squawk": "2143", "mach": 0.85},
        )

    # Default: BA177 (JFK -> LHR) with curved North Atlantic Track points
    dep = _airport(
        airports,
        "JFK",
        terminal="8",
        gate="B32",
        delay_minutes=15,
        scheduled=now - timedelta(hours=3, minutes=20),
        actual=now - timedelta(hours=3, minutes=5),
    )
    dep.runway_actual = now - timedelta(hours=2, minutes=51)
    arr = _airport(
        airports,
        "LHR",
        terminal="5",
        gate="A12",
        baggage="5",
        scheduled=now + timedelta(hours=3, minutes=30),
        estimated=now + timedelta(hours=3, minutes=35),
    )
    arr.runway_estimated = now + timedelta(hours=3, minutes=26)
    assert dep.coord and arr.coord
    track: list[TrackPoint] = []
    steps = 28
    frac_end = 0.58
    for i in range(steps):
        frac = frac_end * (i / (steps - 1))
        pt = slerp_coord(dep.coord, arr.coord, frac)
        # Subtle southward offset mimicking a North Atlantic Track curve
        nat_offset = -2.8 * math.sin(math.pi * (frac / frac_end))
        curved = Coord(lat=pt.lat + nat_offset, lon=pt.lon)
        if i < 4:
            alt_m = 2200.0 + i * 2400.0
            spd_kmh = 560.0 + i * 95.0
        elif i < 16:
            alt_m = 10972.8  # FL360
            spd_kmh = 918.0
        else:
            alt_m = 11582.4  # Step climb to FL380
            spd_kmh = 935.0
        track.append(
            TrackPoint(
                coord=curved,
                timestamp=now - timedelta(minutes=int((steps - 1 - i) * 6.5)),
                altitude_m=alt_m,
                speed_horizontal_kmh=spd_kmh,
                update_type="A",
            )
        )
    cur = track[-1].coord
    nxt = slerp_coord(cur, arr.coord, 0.04)
    live = LiveTelemetry(
        updated=now - timedelta(seconds=28),
        lat=cur.lat,
        lon=cur.lon,
        altitude_m=11582.4,  # FL380
        direction_deg=initial_bearing_deg(cur, nxt),
        speed_horizontal_kmh=935.0,  # ~505 kt
        speed_vertical_mps=0.0,
        is_ground=False,
        altitude_trend="level",
        update_source="ADS-B",
    )
    pos = estimate_position(dep, arr, live, "En Route", now=now, provider_progress=frac_end)
    return TrackedFlight(
        flight_iata="BA177",
        flight_icao="BAW177",
        flight_number="177",
        airline_name="British Airways",
        status="En Route",
        flight_date=now.date().isoformat(),
        departure=dep,
        arrival=arr,
        aircraft=AircraftInfo(
            registration="G-XLEA",
            iata="388",
            icao="A388",
            icao24="4006B1",
            model_name=lookup_aircraft_name(icao="A388"),
        ),
        live=live,
        position=pos,
        provider="aeroapi",
        track=track,
        codeshares=["AA6999", "IB4611", "AY5412"],
        flight_plan=FlightPlanInfo(
            route="HAPIE3 YAHOO DOTTY NATA MALOT GISTI",
            distance_km=5590.0,
            ete_seconds=24300,
            altitude_m=10972.8,
            airspeed_kmh=905.6,
            airspeed_mach=0.84,
        ),
        inbound_flight_id="BAW178-demo-prev",
        fallback_notes=["demo fixture — run without --demo for live tracking"],
        extra={"filed_route": "HAPIE3 YAHOO DOTTY NATA MALOT GISTI"},
    )


def build_demo_airspace(
    center_label: str = "JFK",
    radius_nm: float = 50.0,
    *,
    center: Coord | None = None,
) -> AirspaceSnapshot:
    """Return an offline nearby airspace fixture for radar preview and testing."""
    airports = AirportDirectory()
    if center is None:
        entry = airports.lookup(iata=center_label) or airports.lookup(icao=center_label)
        if entry and "lat" in entry and "lon" in entry:
            center = Coord(lat=float(entry["lat"]), lon=float(entry["lon"]))
        else:
            center = Coord(lat=40.6394, lon=-73.7793)

    radius_km = radius_nm * NM_TO_KM
    specs = [
        ("A12345", "DAL402", "N812DN", "A321", 0.10, 45.0, 0.0, True, 28.0, 0.0, 220.0, "1200", 0),
        ("A23456", "JBU162", "N967JT", "A21N", 0.22, 130.0, 1250.0, False, 390.0, 9.5, 135.0, "3412", 0),
        ("4006B1", "BAW177", "G-XLEA", "A388", 0.36, 62.0, 4800.0, False, 630.0, 8.2, 65.0, "2143", 0),
        ("A34567", "UAL901", "N27901", "B77W", 0.48, 250.0, 7200.0, False, 760.0, -5.0, 80.0, "4511", 0),
        ("AE11AB", "RCH418", "08-8192", "C17", 0.54, 195.0, 9450.0, False, 815.0, 0.0, 190.0, "5102", 1),
        ("A45678", "AAL100", "N724AN", "B77W", 0.62, 315.0, 10970.0, False, 910.0, 0.0, 58.0, "2310", 0),
        ("C04123", "ACA711", "C-GKUR", "A20N", 0.70, 355.0, 10360.0, False, 830.0, 0.0, 185.0, "6201", 0),
        ("A56789", "SWA882", "N8681M", "B738", 0.78, 215.0, 2900.0, False, 480.0, -6.5, 35.0, "1422", 0),
        ("A67890", "N412FX", "N412FX", "C56X", 0.86, 98.0, 11887.0, False, 795.0, 0.0, 260.0, "3014", 0),
        ("A78901", "FDX91", "N889FD", "B77L", 0.92, 285.0, 5400.0, False, 650.0, 6.0, 295.0, "2718", 0),
    ]
    aircraft: list[NearbyAircraft] = []
    for hex_c, callsign, reg, ac_type, frac, brg, alt_m, is_gnd, spd, vs, hdg, sqk, flags in specs:
        pos = dest_point(center, brg, radius_km * frac)
        aircraft.append(
            NearbyAircraft(
                hex=hex_c,
                callsign=callsign,
                registration=reg,
                aircraft_type=ac_type,
                lat=pos.lat,
                lon=pos.lon,
                distance_km=haversine_km(center, pos),
                bearing_deg=initial_bearing_deg(center, pos),
                altitude_m=alt_m,
                is_ground=is_gnd,
                speed_kmh=spd,
                vertical_mps=vs,
                heading_deg=hdg,
                squawk=sqk,
                db_flags=flags,
                seen_pos_s=2.0,
            )
        )
    aircraft.sort(key=lambda a: (0 if a.is_emergency else 1, a.distance_km))
    return AirspaceSnapshot(
        center=center,
        center_label=center_label.upper(),
        radius_nm=float(radius_nm),
        captured_at=datetime.now(UTC),
        aircraft=aircraft,
        provider="adsblol",
        total_seen=len(aircraft),
        fallback_notes=["demo fixture — run without --demo for live radar"],
    )
