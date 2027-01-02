"""Unit tests for Braille/ASCII canvas, map renderer, dashboard, and CLI."""

from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from io import StringIO
from pathlib import Path

from click.testing import CliRunner
from rich.console import Console

from unittest.mock import patch

from clfly.cli import main
from clfly.config import read_dotenv
from clfly.demo import build_demo_airspace, build_demo_flight
from clfly.models import AirspaceSnapshot, TrackedFlight, TrackPoint, Coord
from clfly.render.canvas import AsciiCanvas, BrailleCanvas
from clfly.render.dashboard import build_dashboard
from clfly.render.map_view import heading_glyph, render_flight_map
from clfly.render.profile import render_track_profile
from clfly.render.radar_view import build_radar_dashboard, render_radar_map


class TestRenderingAndCLI(unittest.TestCase):
    def test_braille_canvas_bitmask_and_label(self) -> None:
        canvas = BrailleCanvas(20, 6)
        # Turn on top-left (0x01) and bottom-right (0x80) inside cell (0, 0)
        canvas.set_pixel(0, 0, "cyan", priority=1)
        canvas.set_pixel(1, 3, "yellow", priority=2)
        canvas.place_glyph(5, 2, "◉", "green")
        self.assertTrue(canvas.place_label(5, 2, "JFK", "green"))
        plain = canvas.to_rich_text().plain
        self.assertEqual(plain[0], chr(0x2800 | 0x01 | 0x80))
        self.assertIn("◉ JFK", plain)

    def test_ascii_canvas_line(self) -> None:
        canvas = AsciiCanvas(20, 6)
        canvas.draw_line(0, 0, 10, 0, "cyan", priority=2, char="=")
        plain = canvas.to_rich_text().plain
        self.assertIn("===========", plain)

    def test_heading_glyphs(self) -> None:
        self.assertEqual(heading_glyph(0.0), "▲")
        self.assertEqual(heading_glyph(90.0), "▶")
        self.assertEqual(heading_glyph(180.0), "▼")
        self.assertEqual(heading_glyph(270.0), "◀")
        self.assertEqual(heading_glyph(90.0, ascii_mode=True), ">")

    def test_map_view_all_demos_braille_and_ascii(self) -> None:
        for code in ("BA177", "JL43", "QF11", "DAL1"):
            flight = build_demo_flight(code)
            braille = render_flight_map(flight, 60, 14, ascii_mode=False).plain
            ascii_map = render_flight_map(flight, 60, 14, ascii_mode=True).plain
            self.assertEqual(len(braille.splitlines()), 14)
            self.assertEqual(len(ascii_map.splitlines()), 14)
            self.assertIn(flight.departure.display_code, braille)
            self.assertIn(flight.arrival.display_code, braille)

    def test_dashboard_wide_and_narrow_modes(self) -> None:
        flight = build_demo_flight("DAL1")
        for width in (120, 72):
            buf = StringIO()
            console = Console(file=buf, width=width, height=34, force_terminal=False)
            console.print(build_dashboard(flight, console, units="aviation"))
            out = buf.getvalue()
            self.assertIn("ADSB.LOL", out)
            self.assertIn("True Airspd", out)
            self.assertIn("Fallback:", out)
            self.assertIn("Squawk", out)

    def test_cli_demo_json_usage_and_version(self) -> None:
        runner = CliRunner()
        res_demo = runner.invoke(main, ["--demo", "BA177"])
        self.assertEqual(res_demo.exit_code, 0)
        self.assertIn("BA177", res_demo.output)

        res_json = runner.invoke(main, ["--demo", "QF11", "--json"])
        self.assertEqual(res_json.exit_code, 0)
        payload = json.loads(res_json.output)
        self.assertEqual(payload["flight_iata"], "QF11")
        self.assertEqual(payload["provider"], "aeroapi")

        res_usage = runner.invoke(main, ["--usage"])
        self.assertEqual(res_usage.exit_code, 0)
        self.assertIn("aeroapi", res_usage.output)
        self.assertIn("aviationstack", res_usage.output)
        self.assertIn("adsblol", res_usage.output)

        res_ver = runner.invoke(main, ["--version"])
        self.assertEqual(res_ver.exit_code, 0)
        self.assertIn("0.1.0", res_ver.output)

        res_missing = runner.invoke(main, [])
        self.assertNotEqual(res_missing.exit_code, 0)

    def test_tracked_flight_round_trip_and_validation(self) -> None:
        for code in ("BA177", "JL43", "QF11", "DAL1"):
            flight = build_demo_flight(code)
            raw = json.loads(json.dumps(flight.to_dict()))
            restored = TrackedFlight.from_dict(raw)
            self.assertEqual(restored.to_dict(), flight.to_dict())
            self.assertEqual(len(restored.track), len(flight.track))
            self.assertEqual(restored.fallback_notes, flight.fallback_notes)
            self.assertEqual(restored.extra, flight.extra)

        with self.assertRaises(ValueError):
            TrackedFlight.from_dict([])
        with self.assertRaises(ValueError):
            TrackedFlight.from_dict({"departure": {}, "arrival": {}})
        with self.assertRaises(ValueError):
            TrackedFlight.from_dict(
                {"departure": {}, "arrival": {}, "position": {"source": "bogus"}}
            )

    def test_cli_from_json_file_stdin_and_conflicts(self) -> None:
        runner = CliRunner()
        flight = build_demo_flight("BA177")
        payload = json.dumps(flight.to_dict())
        with tempfile.TemporaryDirectory() as tmp:
            snap = Path(tmp) / "snapshot.json"
            snap.write_text(payload, encoding="utf-8")

            res_braille = runner.invoke(main, ["--from-json", str(snap)])
            self.assertEqual(res_braille.exit_code, 0)
            self.assertIn("BA177", res_braille.output)

            res_ascii = runner.invoke(main, ["--from-json", str(snap), "--ascii"])
            self.assertEqual(res_ascii.exit_code, 0)
            self.assertIn("BA177", res_ascii.output)

            res_json = runner.invoke(main, ["--from-json", str(snap), "--json"])
            self.assertEqual(res_json.exit_code, 0)
            self.assertEqual(json.loads(res_json.output)["flight_iata"], "BA177")

            res_stdin = runner.invoke(main, ["--from-json", "-"], input=payload)
            self.assertEqual(res_stdin.exit_code, 0)
            self.assertIn("BA177", res_stdin.output)

            bad = Path(tmp) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            res_bad = runner.invoke(main, ["--from-json", str(bad)])
            self.assertNotEqual(res_bad.exit_code, 0)

            res_conflict_demo = runner.invoke(main, ["--from-json", str(snap), "--demo"])
            self.assertNotEqual(res_conflict_demo.exit_code, 0)
            res_conflict_watch = runner.invoke(main, ["--from-json", str(snap), "--watch"])
            self.assertNotEqual(res_conflict_watch.exit_code, 0)

    def test_cli_add_key_flows(self) -> None:
        runner = CliRunner()
        with tempfile.TemporaryDirectory() as tmp:
            xdg = Path(tmp) / "xdg"
            env = {
                "XDG_CONFIG_HOME": str(xdg),
                "AEROAPI_API_KEY": "",
                "AVIATIONSTACK_API_KEY": "",
            }
            target = xdg / "clfly" / ".env"

            # Interactive numbered choice; secret must not be echoed
            res_save = runner.invoke(main, ["--add-key"], input="1\nsuper-secret-aero-key\n", env=env)
            self.assertEqual(res_save.exit_code, 0, msg=res_save.output)
            self.assertNotIn("super-secret-aero-key", res_save.output)
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertEqual(read_dotenv(target)["AEROAPI_API_KEY"], "super-secret-aero-key")

            # Decline overwrite keeps old key intact
            res_decline = runner.invoke(
                main,
                ["--add-key", "--provider", "aeroapi"],
                input="n\n",
                env=env,
            )
            self.assertEqual(res_decline.exit_code, 0, msg=res_decline.output)
            self.assertEqual(read_dotenv(target)["AEROAPI_API_KEY"], "super-secret-aero-key")

            # Confirm overwrite updates key and skips provider prompt
            res_replace = runner.invoke(
                main,
                ["--add-key", "--provider", "aeroapi"],
                input="y\nupdated-secret-key\n",
                env=env,
            )
            self.assertEqual(res_replace.exit_code, 0, msg=res_replace.output)
            self.assertNotIn("updated-secret-key", res_replace.output)
            self.assertEqual(read_dotenv(target)["AEROAPI_API_KEY"], "updated-secret-key")

            # --provider aviationstack with exported env override emits warning
            env_shadow = {**env, "AVIATIONSTACK_API_KEY": "env-shadow-val"}
            res_av = runner.invoke(
                main,
                ["--add-key", "--provider", "aviationstack"],
                input="av-secret-key\n",
                env=env_shadow,
            )
            self.assertEqual(res_av.exit_code, 0, msg=res_av.output)
            self.assertNotIn("av-secret-key", res_av.output)
            self.assertIn("precedence", res_av.output)
            self.assertEqual(read_dotenv(target)["AVIATIONSTACK_API_KEY"], "av-secret-key")

            # adsblol exits cleanly without touching file
            before = target.read_text(encoding="utf-8")
            res_adsb = runner.invoke(main, ["--add-key", "--provider", "adsblol"], env=env)
            self.assertEqual(res_adsb.exit_code, 0, msg=res_adsb.output)
            self.assertIn("no API key", res_adsb.output)
            self.assertEqual(target.read_text(encoding="utf-8"), before)

            # Usage detects saved keys from XDG config path outside the repo
            with runner.isolated_filesystem():
                res_usage = runner.invoke(main, ["--usage"], env=env)
                self.assertEqual(res_usage.exit_code, 0)
                self.assertIn("Config files:", res_usage.output)
                self.assertIn(str(target), res_usage.output)
                self.assertNotIn("updated-secret-key", res_usage.output)
                self.assertNotIn("av-secret-key", res_usage.output)

            # Invalid combination rejected
            res_conflict = runner.invoke(main, ["--add-key", "--demo"], env=env)
            self.assertNotEqual(res_conflict.exit_code, 0)

    def test_tracked_flight_legacy_snapshot_backwards_compat(self) -> None:
        legacy = {
            "flight_iata": "BA177",
            "flight_icao": "BAW177",
            "flight_number": "177",
            "airline_name": "British Airways",
            "status": "Active",
            "flight_date": "2026-12-30",
            "departure": {"iata": "JFK", "coord": {"lat": 40.64, "lon": -73.78}},
            "arrival": {"iata": "LHR", "coord": {"lat": 51.47, "lon": -0.46}},
            "aircraft": None,
            "live": {
                "updated": "2026-12-30T12:00:00+00:00",
                "lat": 48.0,
                "lon": -30.0,
                "is_ground": False,
            },
            "position": {"coord": {"lat": 48.0, "lon": -30.0}, "source": "live", "progress": 0.5},
            "provider": "adsblol",
        }
        restored = TrackedFlight.from_dict(legacy)
        self.assertEqual(restored.codeshares, [])
        self.assertIsNone(restored.flight_plan)
        self.assertFalse(restored.diverted)
        assert restored.live is not None
        self.assertEqual(restored.live.nav_modes, ())

    def test_track_profile_and_enriched_dashboard(self) -> None:
        self.assertIsNone(render_track_profile([], 40, 5))
        self.assertIsNone(
            render_track_profile([TrackPoint(coord=Coord(0.0, 0.0), altitude_m=1000.0)], 40, 5)
        )

        ba = build_demo_flight("BA177")
        buf = StringIO()
        console = Console(file=buf, width=120, height=40, force_terminal=False)
        console.print(build_dashboard(ba, console, show_profile=True))
        out = buf.getvalue()
        self.assertIn("Track Profile", out)
        self.assertIn("Codeshare", out)
        self.assertIn("AA6999", out)
        self.assertIn("Filed Rte", out)
        self.assertIn("HAPIE3", out)
        self.assertIn("Inbound", out)
        self.assertIn("--follow-inbound", out)
        self.assertIn("OFF", out)

        buf_no_prof = StringIO()
        console_no_prof = Console(file=buf_no_prof, width=120, height=40, force_terminal=False)
        console_no_prof.print(build_dashboard(ba, console_no_prof, show_profile=False))
        self.assertNotIn("Track Profile", buf_no_prof.getvalue())

        dal = build_demo_flight("DAL1")
        buf_dal = StringIO()
        console_dal = Console(file=buf_dal, width=120, height=40, force_terminal=False)
        console_dal.print(build_dashboard(dal, console_dal))
        out_dal = buf_dal.getvalue()
        self.assertIn("Ind Airspd", out_dal)
        self.assertIn("Wind", out_dal)
        self.assertIn("tailwind", out_dal)
        self.assertIn("OAT", out_dal)
        self.assertIn("Autopilot", out_dal)
        self.assertIn("QNH", out_dal)
        self.assertIn("Signal", out_dal)
        self.assertIn("RSSI" if "RSSI" in out_dal else "dBFS", out_dal)

    def test_radar_view_and_snapshot_round_trip(self) -> None:
        snap = build_demo_airspace("JFK", 50.0)
        raw = json.loads(json.dumps(snap.to_dict()))
        restored = AirspaceSnapshot.from_dict(raw)
        self.assertEqual(restored.to_dict(), snap.to_dict())

        braille = render_radar_map(snap, 56, 16, ascii_mode=False).plain
        ascii_map = render_radar_map(snap, 56, 16, ascii_mode=True).plain
        self.assertIn("JFK", braille)
        self.assertIn("JFK", ascii_map)

        for width in (130, 80):
            buf = StringIO()
            console = Console(file=buf, width=width, height=34, force_terminal=False)
            console.print(build_radar_dashboard(snap, console, max_rows=5))
            out = buf.getvalue()
            self.assertIn("RADAR JFK", out)
            self.assertIn("Showing 5 of 10", out)
            self.assertIn("MIL", out)

    def test_cli_near_reg_no_profile_and_follow_inbound(self) -> None:
        runner = CliRunner()

        res_near = runner.invoke(main, ["--demo", "--near", "JFK"])
        self.assertEqual(res_near.exit_code, 0, msg=res_near.output)
        self.assertIn("RADAR JFK", res_near.output)

        res_near_coord = runner.invoke(main, ["--demo", "--near", "40.64,-73.78", "--ascii", "--json"])
        self.assertEqual(res_near_coord.exit_code, 0, msg=res_near_coord.output)
        snap_data = json.loads(res_near_coord.output)
        self.assertEqual(snap_data["provider"], "adsblol")
        self.assertGreater(len(snap_data["aircraft"]), 0)

        with tempfile.TemporaryDirectory() as tmp:
            radar_json = Path(tmp) / "radar.json"
            radar_json.write_text(res_near_coord.output, encoding="utf-8")
            res_from = runner.invoke(main, ["--from-json", str(radar_json)])
            self.assertEqual(res_from.exit_code, 0, msg=res_from.output)
            self.assertIn("RADAR", res_from.output)

        res_no_prof = runner.invoke(main, ["--demo", "BA177", "--no-profile"])
        self.assertEqual(res_no_prof.exit_code, 0)
        self.assertNotIn("Track Profile", res_no_prof.output)

        # Invalid combinations and bounds
        self.assertNotEqual(runner.invoke(main, ["BA177", "--near", "JFK"]).exit_code, 0)
        self.assertNotEqual(runner.invoke(main, ["BA177", "--reg", "N502DN"]).exit_code, 0)
        self.assertNotEqual(runner.invoke(main, ["--demo", "--near", "JFK", "--radius", "300"]).exit_code, 0)
        self.assertNotEqual(runner.invoke(main, ["--demo", "--near", "999,0"]).exit_code, 0)
        self.assertNotEqual(runner.invoke(main, ["--demo", "--follow-inbound"]).exit_code, 0)
        self.assertNotEqual(runner.invoke(main, ["--demo", "--reg", "N502DN"]).exit_code, 0)

        # --reg calls ProviderChain.fetch_by_registration
        fake_flight = build_demo_flight("DAL1")
        with patch("clfly.cli.ProviderChain.fetch_by_registration", return_value=fake_flight) as mock_reg:
            res_reg = runner.invoke(main, ["--reg", "n502dn", "--provider", "adsblol", "--json"])
            self.assertEqual(res_reg.exit_code, 0, msg=res_reg.output)
            mock_reg.assert_called_once()
            self.assertEqual(mock_reg.call_args.args[0], "N502DN")

        # --follow-inbound defaults to skipping /track to save credits
        outbound = build_demo_flight("BA177")
        inbound = build_demo_flight("QF11")
        with (
            patch("clfly.cli.ProviderChain.fetch_flight", return_value=outbound),
            patch("clfly.cli.AeroAPIProvider.fetch_flight", return_value=inbound) as mock_in,
        ):
            res_in = runner.invoke(main, ["BA177", "--follow-inbound"])
            self.assertEqual(res_in.exit_code, 0, msg=res_in.output)
            mock_in.assert_called_once()
            self.assertEqual(mock_in.call_args.args[0], "BAW178-demo-prev")
            self.assertFalse(mock_in.call_args.kwargs["include_track"])
            self.assertIn("skipped /track", res_in.output)


if __name__ == "__main__":
    unittest.main()
