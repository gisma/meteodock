import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from netCDF4 import Dataset

from meteodock import forecast
from meteodock.catalog import Catalog
from meteodock.config import Area, Config, Forecast

RUN = datetime(2026, 12, 11, 9, tzinfo=timezone.utc)
NEXT = RUN + timedelta(hours=3)
THIRD = NEXT + timedelta(hours=3)


class ForecastTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        parent = self.root / "archive"
        parent.mkdir()
        area = Area(8, 9, 50, 51, 0, "test")
        self.cfg = Config("https://example.test", "", "", "test", 10, parent, 27, (1, 2, 3), area, (),
                          forecast=Forecast(area, retry_hours=9, stale_hours=7, workers=2))
        with Dataset(parent / "grid.nc", "w") as grid:
            grid.createDimension("cell", 1)
            grid.createDimension("nv", 3)
            grid.uuidOfHGrid = "test-grid"
            grid.n_cells_full_grid = 2
            grid.createVariable("cell_index", "i4", ("cell",))[:] = [1]
            grid.createVariable("clon", "f8", ("cell",))[:] = [8.5]
            grid.createVariable("clat", "f8", ("cell",))[:] = [50.5]
            grid.createVariable("vlon", "f8", ("cell", "nv"))[:] = [[8.4, 8.6, 8.5]]
            grid.createVariable("vlat", "f8", ("cell", "nv"))[:] = [[50.4, 50.4, 50.6]]
        self.reader = forecast.IconForecast(parent)

    def test_partial_run_retries_without_downloading_complete_slots_again(self):
        availability = {RUN: set(forecast.LEADS), NEXT: {0, 15}}
        now = NEXT + timedelta(hours=1)
        with patch.object(forecast.feed, "list_dir", return_value=["2026-12-11T09:00", "2026-12-11T12:00"]), \
                patch.object(forecast.feed, "published_leads", side_effect=lambda *a: availability.get(a[2], set())), \
                patch.object(forecast, "_retrieve", side_effect=self.rain) as fetched:
            self.assertEqual(forecast.collect(self.cfg, now), 0)
            report = self.reader.status(now)
            self.assertEqual(report["latest_complete_run_utc"], RUN.isoformat())
            self.assertEqual(report["runs"][NEXT.isoformat()]["verified_leads"], 2)
            self.assertEqual(report["runs"][NEXT.isoformat()]["state"], "incomplete")
            catalog = Catalog({forecast.PRODUCT: self.reader})
            with self.assertRaisesRegex(ValueError, "missing or invalid complete forecast"):
                catalog.export(forecast.PRODUCT, {"run": NEXT.isoformat()}, self.root / "partial-export")

            availability[NEXT] = set(forecast.LEADS)
            fetched.reset_mock()
            self.assertEqual(forecast.collect(self.cfg, now), 0)
            self.assertEqual({(call.args[2], call.args[3]) for call in fetched.call_args_list},
                             {(NEXT, lead) for lead in forecast.LEADS[2:]})
            fetched.reset_mock()
            self.assertEqual(forecast.collect(self.cfg, now), 0)
            fetched.assert_not_called()

        report = self.reader.status(now)
        self.assertEqual(report["latest_complete_run_utc"], NEXT.isoformat())
        self.assertEqual(self.reader.status(NEXT + timedelta(hours=7))["state"], "stale")
        with patch.object(self.reader, "status", return_value=report):
            manifest_path = catalog.export(forecast.PRODUCT, {"run": "latest"}, self.root / "export")
        result = json.loads(manifest_path.read_bytes())
        self.assertEqual(result["valid_until_utc"], (NEXT + timedelta(hours=48)).isoformat())
        self.assertEqual(result["completeness"]["verified_leads"], 193)
        self.assertEqual({s["provenance"]["run"] for s in result["samples"]}, {NEXT.isoformat()})
        with Dataset(manifest_path.parent / "data.nc") as data:
            self.assertEqual(data["precipitation_depth"].shape, (192, 1))
            self.assertTrue(np.all(data["precipitation_depth"][:] == 2))
            self.assertEqual(data["interval_time_bounds"][0, 0], NEXT.timestamp())
            self.assertEqual(data["interval_time_bounds"][-1, -1], (NEXT + timedelta(hours=48)).timestamp())

    def test_rolls_verified_zip_pair_and_migrates_existing_bundle(self):
        complete = set(forecast.LEADS)
        availability = {RUN: complete, NEXT: complete, THIRD: {0, 15}}
        with patch.object(forecast.feed, "list_dir", return_value=[
                    "2026-12-11T09:00", "2026-12-11T12:00", "2026-12-11T15:00"]), \
                patch.object(forecast.feed, "published_leads", side_effect=lambda *a: availability.get(a[2], set())), \
                patch.object(forecast, "_retrieve", side_effect=self.rain) as fetched:
            self.assertEqual(forecast.collect(self.cfg, RUN + timedelta(hours=1)), 0)
            self.assertEqual(forecast.collect(self.cfg, NEXT + timedelta(hours=1)), 0)
            old_zip = forecast._zip_path(self.reader.root, RUN)
            second_zip = forecast._zip_path(self.reader.root, NEXT)
            legacy = old_zip.with_suffix("")
            with ZipFile(old_zip) as bundle:
                self.assertTrue(all(info.compress_type == ZIP_DEFLATED for info in bundle.infolist()))
                bundle.extractall(legacy)
            old_zip.unlink()
            fetched.reset_mock()
            self.assertEqual(forecast.collect(self.cfg, NEXT + timedelta(hours=1)), 0)
            fetched.assert_not_called()
            self.assertFalse(legacy.exists())
            self.assertTrue(old_zip.is_file())

            now = THIRD + timedelta(hours=1)
            self.assertEqual(forecast.collect(self.cfg, now), 0)
            self.assertEqual(self.reader.status(now)["latest_complete_run_utc"], NEXT.isoformat())
            self.assertTrue(old_zip.is_file())
            self.assertTrue(second_zip.is_file())

            availability[THIRD] = complete
            self.assertEqual(forecast.collect(self.cfg, now), 0)
            report = self.reader.status(now)
            self.assertEqual(report["latest_complete_run_utc"], THIRD.isoformat())
            self.assertEqual(report["previous_complete_run_utc"], NEXT.isoformat())
            self.assertEqual(report["runs"][RUN.isoformat()]["state"], "retired")
            self.assertFalse(old_zip.exists())
            self.assertTrue(second_zip.is_file())
            self.assertEqual(len(list((self.reader.root / "runs").glob("*.zip"))), 2)
            self.assertEqual(list((self.reader.root / "partial").iterdir()), [])
            fetched.reset_mock()
            self.assertEqual(forecast.collect(self.cfg, now), 0)
            fetched.assert_not_called()

    def test_large_accumulation_drop_blocks_bundle(self):
        def bad_rain(cfg, selected, run, lead):
            values, record = self.rain(cfg, selected, run, lead)
            return (np.zeros_like(values) if lead == 2880 else values), record

        with patch.object(forecast.feed, "list_dir", return_value=["2026-12-11T09:00"]), \
                patch.object(forecast.feed, "published_leads", return_value=set(forecast.LEADS)), \
                patch.object(forecast, "_retrieve", side_effect=bad_rain):
            self.assertEqual(forecast.collect(self.cfg, RUN + timedelta(hours=1)), 1)
        report = self.reader.status(RUN + timedelta(hours=1))
        self.assertIsNone(report["latest_complete_run_utc"])
        self.assertIn("packing tolerance", report["runs"][RUN.isoformat()]["error"])

    @staticmethod
    def rain(cfg, selected, run, lead):
        factor = 1 if run == RUN else 2
        return np.array([lead // 15 * factor], dtype=np.float32), {
            "run": run.isoformat(), "step_minutes": lead,
            "grib": {"units": "kg m**-2", "packingError": 0.0005}}
