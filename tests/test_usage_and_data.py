"""Unit tests for local UsageTracker, config loading, and static reference directories."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from importlib import resources
from pathlib import Path
from unittest.mock import patch

from clfly.airlines import AirlineDirectory
from clfly.airports import AirportDirectory
from clfly.config import (
    default_cache_dir,
    default_config_dir,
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
            if os.name == "posix":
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
            if os.name == "posix":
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

    def test_default_dirs_windows_and_xdg_override(self) -> None:
        with patch("clfly.config.sys.platform", "win32"):
            win_env = {
                "APPDATA": "/win/roaming",
                "LOCALAPPDATA": "/win/local",
            }
            self.assertEqual(default_config_dir(win_env), Path("/win/roaming") / "clfly")
            self.assertEqual(default_cache_dir(win_env), Path("/win/local") / "clfly")
            # Explicit XDG_* still takes precedence if set
            override_env = {
                **win_env,
                "XDG_CONFIG_HOME": "/custom/config",
                "XDG_CACHE_HOME": "/custom/cache",
            }
            self.assertEqual(default_config_dir(override_env), Path("/custom/config") / "clfly")
            self.assertEqual(default_cache_dir(override_env), Path("/custom/cache") / "clfly")
            # Fallback to ~/.config and ~/.cache if APPDATA/LOCALAPPDATA are absent
            self.assertEqual(default_config_dir({}), Path.home() / ".config" / "clfly")
            self.assertEqual(default_cache_dir({}), Path.home() / ".cache" / "clfly")

    def test_bundled_data_resources_readable(self) -> None:
        data_pkg = resources.files("clfly.data")
        for filename in ("airlines.json", "airports.json", "coastlines_110m.json"):
            raw = data_pkg.joinpath(filename).read_text(encoding="utf-8")
            self.assertGreater(len(json.loads(raw)), 0)

    @unittest.skipIf(os.name == "nt", "install.sh targets POSIX shells (Linux/macOS/WSL)")
    def test_install_script_wheel_editable_and_uninstall(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        script = repo_root / "scripts" / "install.sh"
        self.assertTrue(script.is_file())

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            config_env = home / ".config" / "clfly" / ".env"
            config_env.parent.mkdir(parents=True)
            config_env.write_text("AEROAPI_API_KEY=keep-me\n", encoding="utf-8")
            cache_usage = home / ".cache" / "clfly" / "usage.json"
            cache_usage.parent.mkdir(parents=True)
            cache_usage.write_text("{}", encoding="utf-8")

            bin_dir = home / ".local" / "bin"
            data_dir = home / ".local" / "share" / "clfly"
            env = {
                "HOME": str(home),
                "PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin",
                "TMPDIR": tmp,
            }

            # Wheel install runs from unrelated cwd and works without PYTHONPATH
            res = subprocess.run(
                [str(script), "--python", sys.executable],
                env=env,
                cwd=tmp,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("wheel mode", res.stdout)
            binary = bin_dir / "clfly"
            self.assertTrue(binary.is_file())
            self.assertTrue(os.access(binary, os.X_OK))
            self.assertTrue((data_dir / "site-packages" / "clfly" / "data" / "airports.json").is_file())

            run_ver = subprocess.run(
                [str(binary), "--version"],
                env=env,
                cwd=tmp,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("clfly, version", run_ver.stdout)

            run_demo = subprocess.run(
                [str(binary), "--demo", "BA177", "--json"],
                env=env,
                cwd=tmp,
                capture_output=True,
                text=True,
                check=True,
            )
            demo_data = json.loads(run_demo.stdout)
            self.assertEqual(demo_data["flight_iata"], "BA177")
            self.assertEqual(demo_data["provider"], "aeroapi")

            # Click tab completion works with the installed binary name
            comp_env = dict(env, _CLFLY_COMPLETE="bash_source")
            comp = subprocess.run(
                [str(binary)],
                env=comp_env,
                cwd=tmp,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("_clfly_completion", comp.stdout)

            # Uninstall removes binary and unpacked wheel while preserving user config/cache
            subprocess.run(
                [str(script), "--uninstall"],
                env=env,
                cwd=tmp,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertFalse(binary.exists())
            self.assertFalse((data_dir / "site-packages").exists())
            self.assertTrue(config_env.is_file())
            self.assertTrue(cache_usage.is_file())

            # Editable install points directly at repo src/
            res_ed = subprocess.run(
                [str(script), "--editable", "--python", sys.executable],
                env=env,
                cwd=tmp,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("editable mode", res_ed.stdout)
            self.assertIn(str(repo_root / "src"), binary.read_text(encoding="utf-8"))
            subprocess.run(
                [str(script), "--uninstall"],
                env=env,
                cwd=tmp,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertFalse(binary.exists())


if __name__ == "__main__":
    unittest.main()
