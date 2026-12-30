"""Offline demo flight fixtures covering live track, estimated, antimeridian, and adsb.lol fallback."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

from clfly.aircraft import lookup_aircraft_name
from clfly.airports import AirportDirectory
from clfly.geo import estimate_position, initial_bearing_deg, slerp_coord
from clfly.models import (
    AircraftInfo,
    AirportInfo,
    Coord,
    LiveTelemetry,
    TrackedFlight,
    TrackPoint,
)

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
        )
        pos = estimate_position(dep, arr, live, "Active", now=now)
        return TrackedFlight(
            flight_iata="DL1",
            flight_icao="DAL1",
            flight_number=None,
            airline_name="Delta Air Lines",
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
    arr = _airport(
        airports,
        "LHR",
        terminal="5",
        gate="A12",
        baggage="5",
        scheduled=now + timedelta(hours=3, minutes=30),
        estimated=now + timedelta(hours=3, minutes=35),
    )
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
        track.append(
            TrackPoint(
                coord=curved,
                timestamp=now - timedelta(minutes=int((steps - 1 - i) * 6.5)),
                altitude_m=10972.8 if i > 2 else 3500.0 + i * 2500.0,
                speed_horizontal_kmh=918.0,
                update_type="A",
            )
        )
    cur = track[-1].coord
    nxt = slerp_coord(cur, arr.coord, 0.04)
    live = LiveTelemetry(
        updated=now - timedelta(seconds=28),
        lat=cur.lat,
        lon=cur.lon,
        altitude_m=10972.8,  # FL360
        direction_deg=initial_bearing_deg(cur, nxt),
        speed_horizontal_kmh=922.3,  # ~498 kt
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
        fallback_notes=["demo fixture — run without --demo for live tracking"],
    )
