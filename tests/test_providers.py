"""Unit tests for AeroAPI, Aviationstack, adsb.lol providers and ProviderChain."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from clfly.airlines import AirlineDirectory
from clfly.airports import AirportDirectory
from clfly.models import Coord
from clfly.providers import (
    AdsbLolProvider,
    AeroAPIProvider,
    AuthError,
    AviationstackProvider,
    FlightNotFoundError,
    HttpsRestrictedError,
    ProviderChain,
    ProviderError,
    QuotaExceededError,
    normalize_registration,
    parse_flight_ident,
)
from clfly.usage import UsageTracker


class FakeResponse:
    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload) if not isinstance(payload, str) else payload

    def json(self) -> Any:
        if isinstance(self._payload, str):
            raise ValueError("not json")
        return self._payload


class FakeSession:
    def __init__(self, handler) -> None:
        self.handler = handler
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append((url, kwargs))
        return self.handler(url, kwargs)


class TestProviders(unittest.TestCase):
    def test_parse_flight_ident(self) -> None:
        self.assertEqual(parse_flight_ident(" ba 177 "), ("BA177", "iata"))
        self.assertEqual(parse_flight_ident("baw177"), ("BAW177", "icao"))
        self.assertEqual(parse_flight_ident("BA177", force_icao=True), ("BA177", "icao"))

    def test_aeroapi_parses_flight_and_track(self) -> None:
        def handler(url: str, kwargs: dict[str, Any]) -> FakeResponse:
            self.assertEqual(kwargs["headers"]["x-apikey"], "secret-aero")
            if url.endswith("/flights/BA177"):
                return FakeResponse(
                    200,
                    {
                        "flights": [
                            {
                                "ident": "BAW177",
                                "ident_iata": "BA177",
                                "ident_icao": "BAW177",
                                "operator_icao": "BAW",
                                "flight_number": "177",
                                "fa_flight_id": "BAW177-123",
                                "registration": "G-XLEA",
                                "aircraft_type": "A388",
                                "status": "En Route",
                                "progress_percent": 50,
                                "scheduled_out": "2026-12-30T10:00:00Z",
                                "actual_out": "2026-12-30T10:15:00Z",
                                "scheduled_in": "2026-12-30T17:00:00Z",
                                "origin": {"code_icao": "KJFK", "code_iata": "JFK"},
                                "destination": {"code_icao": "EGLL", "code_iata": "LHR"},
                                "last_position": {
                                    "latitude": 52.0,
                                    "longitude": -35.0,
                                    "altitude": 360,
                                    "altitude_change": "C",
                                    "groundspeed": 490,
                                    "heading": 75,
                                    "timestamp": "2026-12-30T13:30:00Z",
                                    "update_type": "A",
                                },
                            }
                        ]
                    },
                )
            if url.endswith("/flights/BAW177-123/track"):
                return FakeResponse(
                    200,
                    {
                        "positions": [
                            {"latitude": 41.0, "longitude": -72.0, "altitude": 100},
                            {"latitude": 48.0, "longitude": -50.0, "altitude": 350},
                            {"latitude": 52.0, "longitude": -35.0, "altitude": 360},
                        ]
                    },
                )
            return FakeResponse(404, {})

        with tempfile.TemporaryDirectory() as tmp:
            usage = UsageTracker(Path(tmp) / "usage.json")
            prov = AeroAPIProvider(
                "secret-aero",
                usage=usage,
                monthly_cap=10,
                session=FakeSession(handler),  # type: ignore[arg-type]
            )
            flight = prov.fetch_flight("BA177", include_track=True)
            self.assertEqual(flight.provider, "aeroapi")
            self.assertEqual(len(flight.track), 3)
            self.assertIsNotNone(flight.live)
            assert flight.live is not None
            self.assertAlmostEqual(flight.live.altitude_m or 0.0, 36000 * 0.3048, delta=1.0)
            self.assertEqual(flight.live.altitude_trend, "climbing")
            self.assertEqual(flight.departure.delay_minutes, 15)
            self.assertEqual(usage.provider_total("aeroapi"), 2)

    def test_aeroapi_respects_local_cap_and_429(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            usage = UsageTracker(Path(tmp) / "usage.json")
            usage.record("aeroapi", "flights", count=5)
            prov = AeroAPIProvider(
                "secret-aero",
                usage=usage,
                monthly_cap=5,
                session=FakeSession(lambda u, k: FakeResponse(200, {})),  # type: ignore[arg-type]
            )
            with self.assertRaises(QuotaExceededError):
                prov.fetch_flight("BA177")

        prov_429 = AeroAPIProvider(
            "secret-aero",
            session=FakeSession(lambda u, k: FakeResponse(429, {})),  # type: ignore[arg-type]
        )
        with self.assertRaises(QuotaExceededError):
            prov_429.fetch_flight("BA177")

    def test_aviationstack_errors_and_redaction(self) -> None:
        prov_https = AviationstackProvider(
            "super-secret-key",
            use_https=True,
            session=FakeSession(
                lambda u, k: FakeResponse(
                    403, {"error": {"code": "https_access_restricted", "message": "No HTTPS"}}
                )
            ),  # type: ignore[arg-type]
        )
        with self.assertRaises(HttpsRestrictedError):
            prov_https.fetch_flight("BA177")

        prov_auth = AviationstackProvider(
            "super-secret-key",
            session=FakeSession(
                lambda u, k: FakeResponse(
                    401,
                    {"error": {"code": "invalid_access_key", "message": "bad super-secret-key"}},
                )
            ),  # type: ignore[arg-type]
        )
        with self.assertRaises(AuthError) as ctx:
            prov_auth.fetch_flight("BA177")
        self.assertNotIn("super-secret-key", str(ctx.exception))

        prov_quota = AviationstackProvider(
            "super-secret-key",
            session=FakeSession(
                lambda u, k: FakeResponse(
                    429, {"error": {"code": "usage_limit_reached", "message": "limit"}}
                )
            ),  # type: ignore[arg-type]
        )
        with self.assertRaises(QuotaExceededError):
            prov_quota.fetch_flight("BA177")

    def test_aviationstack_selects_active_live_and_caches_airport_fallback(self) -> None:
        def handler(url: str, kwargs: dict[str, Any]) -> FakeResponse:
            if url.endswith("/flights"):
                return FakeResponse(
                    200,
                    {
                        "data": [
                            {"flight_status": "scheduled", "flight_date": "2026-12-30"},
                            {
                                "flight_status": "active",
                                "flight_date": "2026-12-30",
                                "departure": {"iata": "JFK", "airport": "JFK"},
                                "arrival": {"iata": "ZZQ", "airport": "Mystery Intl"},
                                "airline": {"name": "Test Air"},
                                "flight": {"iata": "BA177", "icao": "BAW177", "number": "177"},
                                "aircraft": {"registration": "G-TEST", "iata": "A388", "icao": "A388"},
                                "live": {
                                    "updated": 1700000000,
                                    "latitude": 49.5,
                                    "longitude": -20.0,
                                    "altitude": 11000.0,
                                    "direction": 80.0,
                                    "speed_horizontal": 900.0,
                                    "speed_vertical": 0.0,
                                    "is_ground": False,
                                },
                            },
                        ]
                    },
                )
            if url.endswith("/airports"):
                return FakeResponse(
                    200,
                    {
                        "data": [
                            {
                                "iata_code": "ZZQ",
                                "icao_code": "EZZQ",
                                "airport_name": "Mystery Intl",
                                "latitude": "51.5",
                                "longitude": "-0.5",
                            }
                        ]
                    },
                )
            return FakeResponse(404, {})

        with tempfile.TemporaryDirectory() as tmp:
            airports = AirportDirectory(cache_path=Path(tmp) / "cache.json")
            session = FakeSession(handler)
            prov = AviationstackProvider(
                "av-key",
                airports=airports,
                session=session,  # type: ignore[arg-type]
            )
            flight = prov.fetch_flight("BA177")
            self.assertEqual(flight.status, "Active")
            self.assertIsNotNone(flight.arrival.coord)
            self.assertEqual(len(session.calls), 2)
            # Second call hits airport cache
            prov.fetch_flight("BA177")
            self.assertEqual(len(session.calls), 3)

    def test_adsblol_converts_iata_and_enriches_route(self) -> None:
        def handler(url: str, kwargs: dict[str, Any]) -> FakeResponse:
            if "api.adsb.lol/v2/callsign/BAW177" in url:
                return FakeResponse(
                    200,
                    {
                        "ac": [
                            {
                                "hex": "4006b1",
                                "flight": "BAW177  ",
                                "r": "G-XLEA",
                                "t": "A388",
                                "lat": 52.1,
                                "lon": -30.2,
                                "alt_baro": 36000,
                                "gs": 510.0,
                                "tas": 485.0,
                                "track": 74.0,
                                "baro_rate": 0,
                                "seen_pos": 5.0,
                                "squawk": "2143",
                                "mach": 0.85,
                            }
                        ]
                    },
                )
            if "api.adsbdb.com/v0/callsign/BAW177" in url:
                return FakeResponse(
                    200,
                    {
                        "response": {
                            "flightroute": {
                                "callsign_iata": "BA177",
                                "callsign_icao": "BAW177",
                                "airline": {"name": "British Airways"},
                                "origin": {
                                    "iata_code": "JFK",
                                    "icao_code": "KJFK",
                                    "name": "John F Kennedy",
                                    "municipality": "New York",
                                    "latitude": 40.6394,
                                    "longitude": -73.7793,
                                },
                                "destination": {
                                    "iata_code": "LHR",
                                    "icao_code": "EGLL",
                                    "name": "Heathrow",
                                    "municipality": "London",
                                    "latitude": 51.4707,
                                    "longitude": -0.4599,
                                },
                            }
                        }
                    },
                )
            return FakeResponse(404, {})

        prov = AdsbLolProvider(
            airlines=AirlineDirectory(),
            session=FakeSession(handler),  # type: ignore[arg-type]
        )
        flight = prov.fetch_flight("BA177")
        self.assertEqual(flight.provider, "adsblol")
        self.assertEqual(flight.departure.iata, "JFK")
        self.assertEqual(flight.arrival.iata, "LHR")
        assert flight.live is not None
        self.assertIsNotNone(flight.live.tas_kmh)
        self.assertEqual(flight.extra["squawk"], "2143")

    def test_provider_chain_falls_back_cleanly(self) -> None:
        aero = AeroAPIProvider(None)  # unconfigured
        avst = AviationstackProvider(
            "av-key",
            session=FakeSession(
                lambda u, k: FakeResponse(
                    429, {"error": {"code": "usage_limit_reached", "message": "quota hit"}}
                )
            ),  # type: ignore[arg-type]
        )
        adsb = AdsbLolProvider(
            session=FakeSession(
                lambda u, k: FakeResponse(
                    200,
                    {
                        "ac": [
                            {
                                "hex": "a641b3",
                                "flight": "DAL1",
                                "lat": 50.0,
                                "lon": -40.0,
                                "alt_baro": "ground",
                                "gs": 15.0,
                            }
                        ]
                    },
                )
                if "adsb.lol" in u
                else FakeResponse(404, {})
            )  # type: ignore[arg-type]
        )
        chain = ProviderChain([aero, avst, adsb])
        flight = chain.fetch_flight("DL1")
        self.assertEqual(flight.provider, "adsblol")
        self.assertEqual(flight.position.source, "ground")
        self.assertEqual(len(flight.fallback_notes), 2)
        self.assertIn("no API key", flight.fallback_notes[0])
        self.assertIn("rate/usage limit", flight.fallback_notes[1])

    def test_provider_chain_all_fail_raises_summary(self) -> None:
        aero = AeroAPIProvider(
            "key",
            session=FakeSession(lambda u, k: FakeResponse(404, {})),  # type: ignore[arg-type]
        )
        with self.assertRaises(FlightNotFoundError):
            aero.fetch_flight("NOPE1")

        chain = ProviderChain([aero])
        with self.assertRaises(ProviderError) as ctx:
            chain.fetch_flight("NOPE1")
        self.assertIn("aeroapi", str(ctx.exception))

    def test_normalize_registration(self) -> None:
        self.assertEqual(normalize_registration(" n502dn "), "N502DN")
        self.assertEqual(normalize_registration("g-xlea"), "G-XLEA")
        with self.assertRaises(ValueError):
            normalize_registration("   ")
        with self.assertRaises(ValueError):
            normalize_registration("BAD/REG")

    def test_aeroapi_tier1_fields_and_registration(self) -> None:
        def handler(url: str, kwargs: dict[str, Any]) -> FakeResponse:
            if url.endswith("/flights/BA177") or url.endswith("/flights/G-XLEA"):
                return FakeResponse(
                    200,
                    {
                        "flights": [
                            {
                                "ident": "BAW177",
                                "ident_iata": "BA177",
                                "ident_icao": "BAW177",
                                "operator_icao": "BAW",
                                "fa_flight_id": "BAW177-999",
                                "registration": "G-XLEA",
                                "aircraft_type": "A388",
                                "status": "En Route",
                                "diverted": True,
                                "cancelled": False,
                                "blocked": True,
                                "departure_delay": 1200,
                                "arrival_delay": -300,
                                "scheduled_out": "2026-12-30T10:00:00Z",
                                "actual_out": "2026-12-30T10:20:00Z",
                                "actual_off": "2026-12-30T10:36:00Z",
                                "scheduled_in": "2026-12-30T17:00:00Z",
                                "estimated_in": "2026-12-30T16:55:00Z",
                                "estimated_on": "2026-12-30T16:48:00Z",
                                "codeshares_iata": ["AA6999", "IB4611", "AA6999"],
                                "route": "HAPIE3 YAHOO DOTTY",
                                "route_distance": 3500,
                                "filed_ete": 24300,
                                "filed_altitude": 360,
                                "filed_airspeed": 490,
                                "filed_airspeed_mach": ".84",
                                "inbound_fa_flight_id": "BAW178-888",
                                "origin": {"code_icao": "KJFK", "code_iata": "JFK"},
                                "destination": {"code_icao": "EGLL", "code_iata": "LHR"},
                            }
                        ]
                    },
                )
            return FakeResponse(404, {})

        prov = AeroAPIProvider(
            "secret-aero",
            session=FakeSession(handler),  # type: ignore[arg-type]
        )
        flight = prov.fetch_flight("BA177", include_track=False)
        self.assertTrue(flight.diverted)
        self.assertFalse(flight.cancelled)
        self.assertTrue(flight.blocked)
        self.assertEqual(flight.departure.delay_minutes, 20)
        self.assertEqual(flight.arrival.delay_minutes, -5)
        self.assertIsNotNone(flight.departure.runway_actual)
        self.assertIsNotNone(flight.arrival.runway_estimated)
        self.assertEqual(flight.codeshares, ["AA6999", "IB4611"])
        self.assertEqual(flight.inbound_flight_id, "BAW178-888")
        self.assertIsNotNone(flight.flight_plan)
        assert flight.flight_plan is not None
        self.assertEqual(flight.flight_plan.route, "HAPIE3 YAHOO DOTTY")
        self.assertAlmostEqual(flight.flight_plan.distance_km or 0.0, 3500 * 1.609344, delta=0.5)
        self.assertEqual(flight.flight_plan.ete_seconds, 24300)
        self.assertAlmostEqual(flight.flight_plan.airspeed_mach or 0.0, 0.84, places=2)
        self.assertEqual(flight.extra["filed_route"], "HAPIE3 YAHOO DOTTY")

        reg_flight = prov.fetch_by_registration("g-xlea", include_track=False)
        self.assertEqual(reg_flight.aircraft.registration, "G-XLEA")  # type: ignore[union-attr]

    def test_aviationstack_codeshare_runway_and_chain_skips_reg(self) -> None:
        def handler(url: str, kwargs: dict[str, Any]) -> FakeResponse:
            return FakeResponse(
                200,
                {
                    "data": [
                        {
                            "flight_status": "diverted",
                            "flight_date": "2026-12-30",
                            "departure": {
                                "iata": "JFK",
                                "scheduled": "2026-12-30T10:00:00+00:00",
                                "actual_runway": "2026-12-30T10:18:00+00:00",
                            },
                            "arrival": {
                                "iata": "LHR",
                                "scheduled": "2026-12-30T17:00:00+00:00",
                                "estimated_runway": "2026-12-30T17:20:00+00:00",
                            },
                            "airline": {"name": "British Airways"},
                            "flight": {
                                "iata": "BA177",
                                "icao": "BAW177",
                                "number": "177",
                                "codeshared": {"flight_iata": "aa6999", "flight_icao": "aal6999"},
                            },
                        }
                    ]
                },
            )

        avst = AviationstackProvider(
            "av-key",
            session=FakeSession(handler),  # type: ignore[arg-type]
        )
        flight = avst.fetch_flight("BA177")
        self.assertTrue(flight.diverted)
        self.assertEqual(flight.codeshares, ["AA6999"])
        self.assertIsNotNone(flight.departure.runway_actual)
        self.assertIsNotNone(flight.arrival.runway_estimated)

        adsb = AdsbLolProvider(
            session=FakeSession(
                lambda u, k: FakeResponse(
                    200,
                    {"ac": [{"hex": "a641b3", "r": "N502DN", "lat": 40.7, "lon": -73.8, "alt_baro": 15000}]},
                )
                if "/reg/N502DN" in u
                else FakeResponse(404, {})
            )  # type: ignore[arg-type]
        )
        chain = ProviderChain([avst, adsb])
        reg_flight = chain.fetch_by_registration("N502DN")
        self.assertEqual(reg_flight.provider, "adsblol")
        self.assertTrue(any("unsupported" in n for n in reg_flight.fallback_notes))

    def test_adsblol_readsb_fields_adsbdb_midpoint_reg_and_nearby(self) -> None:
        def handler(url: str, kwargs: dict[str, Any]) -> FakeResponse:
            if "/reg/N502DN" in url:
                return FakeResponse(
                    200,
                    {
                        "ac": [
                            {
                                "hex": "a641b3",
                                "type": "mlat",
                                "flight": "DAL1  ",
                                "r": "N502DN",
                                "t": "ZZZZ",
                                "desc": "AIRBUS A350-941",
                                "ownOp": "Delta Air Lines",
                                "year": 2018,
                                "lat": 51.0,
                                "lon": -25.0,
                                "alt_baro": 37000,
                                "alt_geom": 37450,
                                "gs": 530.0,
                                "ias": 278,
                                "tas": 488.0,
                                "mach": 0.85,
                                "track": 75.0,
                                "geom_rate": 500,
                                "wd": 255,
                                "ws": 45,
                                "oat": -54,
                                "tat": -26,
                                "nav_altitude_mcp": 39000,
                                "nav_heading": 74.0,
                                "nav_qnh": 1013.2,
                                "nav_modes": ["autopilot", "vnav"],
                                "emergency": "lifeguard",
                                "squawk": "7700",
                                "category": "A5",
                                "dbFlags": 1 | 4,
                                "rssi": -14.2,
                                "seen_pos": 3.0,
                            }
                        ]
                    },
                )
            if "api.adsbdb.com/v0/callsign/DAL1" in url:
                return FakeResponse(
                    200,
                    {
                        "response": {
                            "flightroute": {
                                "callsign_iata": "DL1",
                                "callsign_icao": "DAL1",
                                "airline": {
                                    "name": "Delta Air Lines",
                                    "country": "United States",
                                    "callsign": "DELTA",
                                },
                                "origin": {
                                    "iata_code": "JFK",
                                    "icao_code": "KJFK",
                                    "municipality": "New York",
                                    "country_name": "United States",
                                    "elevation": 13,
                                    "latitude": 40.6394,
                                    "longitude": -73.7793,
                                },
                                "midpoint": {
                                    "iata_code": "DUB",
                                    "icao_code": "EIDW",
                                    "municipality": "Dublin",
                                    "country_name": "Ireland",
                                    "elevation": 242,
                                    "latitude": 53.4213,
                                    "longitude": -6.2701,
                                },
                                "destination": {
                                    "iata_code": "LHR",
                                    "icao_code": "EGLL",
                                    "municipality": "London",
                                    "country_name": "United Kingdom",
                                    "elevation": 83,
                                    "latitude": 51.4707,
                                    "longitude": -0.4599,
                                },
                            }
                        }
                    },
                )
            if "/point/40.6394/-73.7793/50" in url:
                return FakeResponse(
                    200,
                    {
                        "ac": [
                            {
                                "hex": "111111",
                                "flight": "NEAR1",
                                "lat": 40.68,
                                "lon": -73.70,
                                "alt_baro": 3000,
                                "gs": 210,
                                "track": 90,
                                "squawk": "1200",
                            },
                            {
                                "hex": "222222",
                                "flight": "EMRG1",
                                "lat": 40.95,
                                "lon": -73.20,
                                "alt_baro": 15000,
                                "gs": 300,
                                "track": 270,
                                "squawk": "7700",
                                "emergency": "general",
                                "dbFlags": 1,
                            },
                            {"hex": "333333", "flight": "NOPOS"},
                        ]
                    },
                )
            return FakeResponse(404, {})

        prov = AdsbLolProvider(
            airlines=AirlineDirectory(),
            session=FakeSession(handler),  # type: ignore[arg-type]
        )
        flight = prov.fetch_by_registration("N502DN")
        assert flight.live is not None
        self.assertEqual(flight.live.update_source, "MLAT (adsb.lol)")
        self.assertEqual(flight.live.emergency, "lifeguard")
        self.assertEqual(flight.live.squawk, "7700")
        self.assertEqual(flight.live.category, "A5")
        self.assertEqual(flight.live.db_flags, 5)
        self.assertEqual(flight.live.nav_modes, ("autopilot", "vnav"))
        self.assertAlmostEqual(flight.live.oat_c or 0.0, -54.0)
        self.assertAlmostEqual(flight.live.rssi or 0.0, -14.2)
        self.assertIsNotNone(flight.live.ias_kmh)
        self.assertIsNotNone(flight.live.altitude_geom_m)
        self.assertIsNotNone(flight.live.geom_vertical_mps)
        self.assertEqual(flight.extra["owner"], "Delta Air Lines")
        self.assertEqual(flight.extra["year"], "2018")
        self.assertEqual(flight.extra["squawk"], "7700")
        assert flight.aircraft is not None
        self.assertEqual(flight.aircraft.model_name, "AIRBUS A350-941")
        assert flight.midpoint is not None
        self.assertEqual(flight.midpoint.iata, "DUB")
        self.assertEqual(flight.departure.elevation_ft, 13)
        self.assertEqual(flight.airline_country, "United States")
        self.assertEqual(flight.airline_callsign, "DELTA")

        snap = prov.fetch_nearby(Coord(lat=40.6394, lon=-73.7793), 50.0, center_label="JFK")
        self.assertEqual(snap.total_seen, 3)
        self.assertEqual(len(snap.aircraft), 2)
        # Emergency aircraft sorts ahead of closer normal traffic
        self.assertEqual(snap.aircraft[0].callsign, "EMRG1")
        self.assertTrue(snap.aircraft[0].is_emergency)
        self.assertEqual(snap.aircraft[1].callsign, "NEAR1")


if __name__ == "__main__":
    unittest.main()
