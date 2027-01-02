"""Unit tests for geodesy, position estimation, and viewport projection."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta

from clfly.geo import (
    dest_point,
    estimate_position,
    fit_viewport,
    great_circle_points,
    haversine_km,
    headwind_component_kmh,
    initial_bearing_deg,
    project_progress,
    slerp_coord,
    unwrap_longitudes,
)
from clfly.models import AirportInfo, Coord, LiveTelemetry

JFK = Coord(lat=40.6394, lon=-73.7793)
LHR = Coord(lat=51.4707, lon=-0.4599)
SYD = Coord(lat=-33.9461, lon=151.1770)
LAX = Coord(lat=33.9425, lon=-118.4080)


class TestGeo(unittest.TestCase):
    def test_haversine_jfk_lhr(self) -> None:
        dist = haversine_km(JFK, LHR)
        self.assertGreater(dist, 5500.0)
        self.assertLess(dist, 5600.0)

    def test_haversine_zero(self) -> None:
        self.assertAlmostEqual(haversine_km(JFK, JFK), 0.0, places=5)

    def test_initial_bearing_eastbound(self) -> None:
        brg = initial_bearing_deg(JFK, LHR)
        self.assertGreater(brg, 45.0)
        self.assertLess(brg, 60.0)

    def test_slerp_endpoints_and_midpoint(self) -> None:
        self.assertEqual(slerp_coord(JFK, LHR, 0.0), JFK)
        self.assertEqual(slerp_coord(JFK, LHR, 1.0), LHR)
        mid = slerp_coord(JFK, LHR, 0.5)
        self.assertAlmostEqual(haversine_km(JFK, mid), haversine_km(mid, LHR), delta=1.0)
        # Great circle bows north of simple linear average latitude
        self.assertGreater(mid.lat, (JFK.lat + LHR.lat) / 2.0)

    def test_great_circle_count(self) -> None:
        pts = great_circle_points(JFK, LHR, n=25)
        self.assertEqual(len(pts), 25)
        self.assertEqual(pts[0], JFK)
        self.assertEqual(pts[-1], LHR)

    def test_unwrap_longitudes_antimeridian(self) -> None:
        unwrapped = unwrap_longitudes([170.0, 178.0, -175.0, -160.0])
        for a, b in zip(unwrapped, unwrapped[1:], strict=False):
            self.assertLess(abs(b - a), 180.0)
        self.assertAlmostEqual(unwrapped[2], 185.0)

    def test_project_progress_clamps(self) -> None:
        mid = slerp_coord(JFK, LHR, 0.5)
        self.assertAlmostEqual(project_progress(JFK, LHR, mid), 0.5, delta=0.01)
        self.assertAlmostEqual(project_progress(JFK, LHR, JFK), 0.0, delta=0.01)
        self.assertAlmostEqual(project_progress(JFK, LHR, LHR), 1.0, delta=0.01)

    def test_estimate_position_live(self) -> None:
        mid = slerp_coord(JFK, LHR, 0.4)
        dep = AirportInfo(iata="JFK", coord=JFK)
        arr = AirportInfo(iata="LHR", coord=LHR)
        live = LiveTelemetry(
            updated=datetime.now(UTC),
            lat=mid.lat,
            lon=mid.lon,
            direction_deg=65.0,
            is_ground=False,
        )
        pos = estimate_position(dep, arr, live, "Active")
        self.assertEqual(pos.source, "live")
        self.assertAlmostEqual(pos.progress or 0.0, 0.4, delta=0.02)
        self.assertEqual(pos.heading_deg, 65.0)

    def test_estimate_position_interpolated_when_no_live(self) -> None:
        now = datetime.now(UTC)
        dep = AirportInfo(iata="JFK", coord=JFK, actual=now - timedelta(hours=3))
        arr = AirportInfo(iata="LHR", coord=LHR, estimated=now + timedelta(hours=3))
        pos = estimate_position(dep, arr, None, "Active", now=now)
        self.assertEqual(pos.source, "estimated")
        self.assertAlmostEqual(pos.progress or 0.0, 0.5, delta=0.02)
        self.assertIsNotNone(pos.coord)

    def test_estimate_position_landed(self) -> None:
        dep = AirportInfo(iata="JFK", coord=JFK)
        arr = AirportInfo(iata="LHR", coord=LHR)
        pos = estimate_position(dep, arr, None, "Landed")
        self.assertEqual(pos.source, "landed")
        self.assertEqual(pos.progress, 1.0)
        self.assertEqual(pos.coord, LHR)

    def test_fit_viewport_transpacific(self) -> None:
        arc = great_circle_points(SYD, LAX, n=40)
        vp = fit_viewport(arc, 120, 48)
        # Viewport must be centered over the Pacific/antimeridian, not Europe/Africa
        self.assertGreater(abs(vp.center_lon), 150.0)
        sx, sy = vp.project(SYD)
        lx, ly = vp.project(LAX)
        self.assertTrue(0 <= sx < 120 and 0 <= sy < 48)
        self.assertTrue(0 <= lx < 120 and 0 <= ly < 48)
        self.assertLess(sx, lx)

    def test_dest_point_round_trip_and_antimeridian(self) -> None:
        self.assertEqual(dest_point(JFK, 90.0, 0.0), JFK)
        pt = dest_point(JFK, 90.0, 92.6)  # ~50 nm east
        self.assertAlmostEqual(haversine_km(JFK, pt), 92.6, delta=0.5)
        self.assertAlmostEqual(initial_bearing_deg(JFK, pt), 90.0, delta=0.5)
        # Crossing the antimeridian wraps cleanly into [-180, 180)
        pacific = Coord(lat=0.0, lon=179.0)
        crossed = dest_point(pacific, 90.0, 250.0)
        self.assertGreaterEqual(crossed.lon, -180.0)
        self.assertLess(crossed.lon, 0.0)

    def test_headwind_component_signs(self) -> None:
        # Flying east (90 deg): wind from east (90) = headwind (+), west (270) = tailwind (-)
        self.assertAlmostEqual(headwind_component_kmh(90.0, 90.0, 100.0), 100.0, places=3)
        self.assertAlmostEqual(headwind_component_kmh(90.0, 270.0, 100.0), -100.0, places=3)
        self.assertAlmostEqual(headwind_component_kmh(90.0, 0.0, 100.0), 0.0, places=3)


if __name__ == "__main__":
    unittest.main()
