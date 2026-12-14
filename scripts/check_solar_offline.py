"""Regress expired IERS predictions without network access or user data."""
from __future__ import annotations

import asyncio
from contextlib import ExitStack
from datetime import timezone
import math
import os
import sys
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import httpx
from astropy.time import Time
from astropy.utils import iers
from app import main, solarsystem


class SolarOfflineChecks(unittest.TestCase):
    def setUp(self):
        self.scope = ExitStack()
        self.addCleanup(self.scope.close)
        self.scope.enter_context(iers.conf.set_temp("auto_download", False))
        self.scope.enter_context(iers.conf.set_temp("auto_max_age", 30))
        # Exercise real prediction rows, with the table deterministically stale.
        table = iers.IERS_Auto.read()
        first = float(table.meta["predictive_mjd"])
        self.when = Time(first + 45, format="mjd")
        self.scope.enter_context(iers.earth_orientation_table.set(table))
        self.scope.enter_context(patch.object(Time, "now", return_value=Time(first + 90, format="mjd")))
        self.scope.enter_context(patch.object(solarsystem, "_EPHEM_READY", False))
        self.download = self.scope.enter_context(patch("astropy.utils.iers.iers.download_file",
                                                      side_effect=AssertionError("must remain offline")))

    def test_expired_predictions_still_return_all_nine_bodies(self):
        result = solarsystem.body_positions(self.when, 39.9, 116.4)
        self.assertEqual(len(result["bodies"]), 9)
        for body in result["bodies"]:
            self.assertTrue(all(math.isfinite(body[key]) for key in ("ra", "dec", "alt", "az")))
            self.assertTrue(-90 <= body["alt"] <= 90)
            self.assertTrue(0 <= body["az"] <= 360)
        self.download.assert_not_called()

    def test_first_call_prevents_downloads_and_rise_set_calculation_works(self):
        iers.conf.auto_download = True
        start = self.when.to_datetime(timezone=timezone.utc)
        result = solarsystem.body_events(83.82, -5.39, 39.9, 116.4, start)
        self.assertEqual(len(result["curve"]), 289)
        self.assertIsNotNone(result["rise"])
        self.assertIsNotNone(result["set"])
        self.assertIsNotNone(result["transit"])
        self.download.assert_not_called()

    def test_solar_endpoint_returns_positions_and_events_instead_of_http_500(self):
        async def request():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                         base_url="http://test") as client:
                return await client.get("/api/sky/solar", params={"t":float(self.when.unix), "hours":1})
        response = asyncio.run(request())
        self.assertEqual(response.status_code, 200, response.text)
        bodies = response.json()["bodies"]
        self.assertEqual(len(bodies), 9)
        self.assertTrue(all(len(body["events"]["curve"]) == 7 for body in bodies))
        self.download.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
