"""Unit tests for AeroAPI, Aviationstack, adsb.lol providers and ProviderChain."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from clfly.airlines import AirlineDirectory
from clfly.airports import AirportDirectory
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


if __name__ == "__main__":
    unittest.main()
