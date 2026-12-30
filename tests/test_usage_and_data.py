"""Unit tests for local UsageTracker, config loading, and static reference directories."""

from __future__ import annotations

import stat
import tempfile
import unittest
from pathlib import Path

from clfly.airlines import AirlineDirectory
from clfly.airports import AirportDirectory
from clfly.config import (
    detect_key_override,
    format_dotenv_value,
    load_settings,
    read_dotenv,
    upsert_dotenv_key,
)
from clfly.usage import UsageTracker


class TestUsageAndConfig(unittest.TestCase):
    def test_usage_tracker_records_and_enforces_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tracker = UsageTracker(Path(tmp) / "usage.json")
            self.assertTrue(tracker.can_call("aeroapi", 2, month="2026-12"))
            tracker.record("aeroapi", "flights", month="2026-12")
            tracker.record("aeroapi", "track", month="2026-12")
            self.assertEqual(tracker.provider_total("aeroapi", month="2026-12"), 2)
            self.assertFalse(tracker.can_call("aeroapi", 2, month="2026-12"))
            # Different month starts fresh
            self.assertTrue(tracker.can_call("aeroapi", 2, month="2027-01"))
            self.assertEqual(
                tracker.summary("2026-12")["aeroapi"],
                {"flights": 1, "track": 1},
            )

    def test_config_reads_dotenv_and_env_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dotenv = Path(tmp) / ".env"
            dotenv.write_text(
                "AEROAPI_API_KEY='from-dotenv'\n"
                "AVIATIONSTACK_API_KEY=av-dotenv\n"
                "CLFLY_AEROAPI_MAX_CALLS_PER_MONTH=250\n"
                "CLFLY_PROVIDER_ORDER=aviationstack,aeroapi,adsblol\n",
                encoding="utf-8",
            )
            settings = load_settings(
                dotenv_path=dotenv,
                env={"AEROAPI_API_KEY": "from-env"},
            )
            self.assertEqual(settings.aeroapi_key, "from-env")
            self.assertEqual(settings.aviationstack_key, "av-dotenv")
            self.assertEqual(settings.aeroapi_monthly_cap, 250)
            self.assertEqual(settings.provider_order, ("aviationstack", "aeroapi", "adsblol"))
            self.assertFalse(settings.aviationstack_https)
            self.assertEqual(settings.config_sources, (dotenv,))

    def test_config_user_dotenv_fallback_and_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "project" / ".env"
            user = Path(tmp) / "xdg" / "clfly" / ".env"
            local.parent.mkdir(parents=True)
            user.parent.mkdir(parents=True)
            user.write_text(
                "AEROAPI_API_KEY=from-user\n"
                "AVIATIONSTACK_API_KEY=av-user\n",
                encoding="utf-8",
            )
            local.write_text("AEROAPI_API_KEY=from-local\n", encoding="utf-8")

            settings = load_settings(
                dotenv_path=local,
                user_dotenv_path=user,
                env={},
            )
            self.assertEqual(settings.aeroapi_key, "from-local")
            self.assertEqual(settings.aviationstack_key, "av-user")
            self.assertEqual(settings.config_sources, (local, user))

            settings_env = load_settings(
                dotenv_path=local,
                user_dotenv_path=user,
                env={"AEROAPI_API_KEY": "from-env"},
            )
            self.assertEqual(settings_env.aeroapi_key, "from-env")

    def test_upsert_dotenv_key_perms_update_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "clfly" / ".env"
            upsert_dotenv_key(target, "AEROAPI_API_KEY", "secret-123")
            self.assertTrue(target.is_file())
            self.assertEqual(stat.S_IMODE(target.parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertEqual(read_dotenv(target)["AEROAPI_API_KEY"], "secret-123")

            # Preserve comments & unrelated keys; replace export KEY=... and drop duplicates
            target.write_text(
                "# User config\n"
                "export AEROAPI_API_KEY=old-key\n"
                "AVIATIONSTACK_API_KEY=keep-me\n"
                "AEROAPI_API_KEY=dup-key\n",
                encoding="utf-8",
            )
            upsert_dotenv_key(target, "AEROAPI_API_KEY", "new key #1")
            parsed = read_dotenv(target)
            self.assertEqual(parsed["AEROAPI_API_KEY"], "new key #1")
            self.assertEqual(parsed["AVIATIONSTACK_API_KEY"], "keep-me")
            text = target.read_text(encoding="utf-8")
            self.assertIn("# User config", text)
            self.assertEqual(text.count("AEROAPI_API_KEY="), 1)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)

            self.assertEqual(format_dotenv_value("abc_123-XYZ.9"), "abc_123-XYZ.9")
            self.assertEqual(format_dotenv_value("has space"), "'has space'")
            self.assertEqual(format_dotenv_value("has'quote"), '"has\'quote"')
            with self.assertRaises(ValueError):
                format_dotenv_value("bad\nvalue")
            with self.assertRaises(ValueError):
                format_dotenv_value("")
            with self.assertRaises(ValueError):
                upsert_dotenv_key(target, "BAD-KEY", "value")

    def test_detect_key_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp) / "repo"
            cwd.mkdir()
            user = Path(tmp) / "xdg" / ".env"
            self.assertIsNone(
                detect_key_override("AEROAPI_API_KEY", user, cwd=cwd, env={})
            )
            self.assertEqual(
                detect_key_override(
                    "AEROAPI_API_KEY", user, cwd=cwd, env={"AEROAPI_API_KEY": "x"}
                ),
                "environment variable",
            )
            local = cwd / ".env"
            local.write_text("AEROAPI_API_KEY=local-key\n", encoding="utf-8")
            self.assertEqual(
                detect_key_override("AEROAPI_API_KEY", user, cwd=cwd, env={}),
                str(local),
            )
            self.assertIsNone(
                detect_key_override("AEROAPI_API_KEY", local, cwd=cwd, env={})
            )

    def test_airport_directory_bundled_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "airports_cache.json"
            directory = AirportDirectory(cache_path=cache)
            jfk = directory.lookup(iata="jfk")
            self.assertIsNotNone(jfk)
            assert jfk is not None
            self.assertEqual(jfk["icao"], "KJFK")
            self.assertIsNotNone(directory.lookup(icao="EGLL"))
            directory.store(iata="ZZZ", icao="KZZZ", lat=12.34, lon=56.78, name="Test Field")
            # Reload in fresh instance
            reloaded = AirportDirectory(cache_path=cache)
            coord = reloaded.lookup_coord(iata="ZZZ")
            self.assertIsNotNone(coord)
            assert coord is not None
            self.assertAlmostEqual(coord.lat, 12.34)

    def test_airline_directory_conversion(self) -> None:
        directory = AirlineDirectory()
        self.assertEqual(directory.to_icao_callsign("BA177"), "BAW177")
        self.assertEqual(directory.to_icao_callsign("DL1"), "DAL1")
        self.assertEqual(directory.to_icao_callsign("BAW177"), "BAW177")
        self.assertEqual(directory.to_icao_callsign("QF11", force_icao=True), "QF11")
        self.assertEqual(directory.name_for(iata="BA"), "British Airways")


if __name__ == "__main__":
    unittest.main()
