import fcntl
import hashlib
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from netCDF4 import Dataset

from meteodock import grid, schema, store
from meteodock.catalog import Catalog
from meteodock.icon_product import PRODUCT, IconD2

RUN = datetime(2026, 12, 1, 21, tzinfo=timezone.utc)
SELECTION = {"field": "TOT_PREC", "run": "2026-12-01T22:00:00+01:00", "lead_minutes": "180,15"}


class CatalogTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "archive"
        self.root.mkdir()
        self.destination = self.root.with_name("bundle")
        self.cells = np.array([0, 4], dtype=np.int64)
        self.path = store.day_file(self.root, "TOT_PREC", RUN)
        with Dataset(self.root / "grid.nc", "w") as ds:
            ds.uuidOfHGrid = "test-grid"
            ds.n_cells_full_grid = 8
            ds.createDimension("cell", 2)
            ds.createVariable("cell_index", "i4", ("cell",))[:] = self.cells
        self.catalog = Catalog({PRODUCT: IconD2(self.root)})
        for lead in (15, 180):
            values = np.array([lead / 60.0, np.nan], dtype="float32")
            digest = store.write(self.path, "TOT_PREC", "accum_since_start", [15, 30, 180], RUN, lead,
                                 values, self.cells, "kg m**-2", {"uuidOfHGrid": "test-grid"})
            record = {"label": "TOT_PREC", "run": RUN.isoformat(), "step_minutes": lead,
                      "url": "https://example.test/precip", "sha256": "upstream"}
            if lead == 180:
                record["values_sha256"] = digest
            store.append_provenance(self.root, RUN, record)

    def test_describe_legacy_and_export_run(self):
        products = self.catalog.describe()["products"]
        self.assertEqual(products[PRODUCT]["fields"]["TOT_PREC"]["steps"], [15, 30, 180])
        self.assertFalse((self.root / "schema.json").exists())
        manifest_path = self.catalog.export(PRODUCT, SELECTION, self.destination)
        manifest = json.loads(manifest_path.read_text())
        self.assertEqual(manifest["schema_version"], 1)
        self.assertEqual(manifest["product"], PRODUCT)
        self.assertEqual(manifest["forecast_reference_time_utc"], RUN.isoformat())
        self.assertEqual(manifest["field_kind"], "accum_since_start")
        self.assertEqual(manifest["samples"][0]["verification"], "legacy_finite_values")
        self.assertEqual(manifest["samples"][1]["verification"], "payload_sha256")
        self.assertEqual(manifest["samples"][1]["valid_time_utc"], "2026-12-02T00:00:00+00:00")
        for item in manifest["files"].values():
            payload = (self.destination / item["path"]).read_bytes()
            self.assertEqual(item["sha256"], hashlib.sha256(payload).hexdigest())
            self.assertEqual(item["bytes"], len(payload))
        with Dataset(self.destination / "data.nc") as ds:
            np.testing.assert_array_equal(ds["step"][:], [15, 180])
            np.testing.assert_array_equal(ds["cell_index"][:], self.cells)
            np.testing.assert_array_equal(ds["TOT_PREC"][:, 0], [0.25, 3.0])
            self.assertTrue(ds["TOT_PREC"][:, 1].mask.all())
        with self.assertRaises(FileExistsError):
            self.catalog.export(PRODUCT, SELECTION, self.destination)

    def test_invalid_archive_or_selection_cannot_publish(self):
        with self.assertRaisesRegex(ValueError, "missing or unverified.*30"):
            self.catalog.export(PRODUCT, SELECTION | {"lead_minutes": "30"}, self.destination)
        with Dataset(self.path, "a") as ds:
            ds["TOT_PREC"][7, 2, 0] = 999
        with self.assertRaisesRegex(ValueError, "missing or unverified.*180"):
            self.catalog.export(PRODUCT, SELECTION, self.destination)
        with self.assertRaisesRegex(ValueError, "invalid field label"):
            self.catalog.export(PRODUCT, SELECTION | {"field": "../grid"}, self.destination)
        with (self.root / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                self.catalog.export(PRODUCT, SELECTION, self.destination)
        self.assertFalse(self.destination.exists())
        self.assertFalse(list(self.destination.parent.glob(".meteo-export-*")))

    def test_daily_snapshot_and_grid_identity(self):
        run = RUN.replace(hour=6)
        values = np.array([0.3, 0.4], dtype="float32")
        digest = store.write(store.day_file(self.root, "LAI", run), "LAI", "instant", [0], run, 0,
                             values, self.cells, "1", {"uuidOfHGrid": "test-grid"}, daily_run_hour=6)
        store.append_provenance(self.root, run, {"label": "LAI", "run": run.isoformat(), "step_minutes": 0,
                                               "url": "https://example.test/lai", "sha256": "upstream",
                                               "values_sha256": digest})
        identity = schema.grid_identity(grid.load(self.root))
        manifest_path = self.catalog.export(PRODUCT, {"field": "LAI", "run": run.isoformat(), "lead_minutes": "0"},
                                            self.destination)
        manifest = json.loads(manifest_path.read_text())
        self.assertEqual(manifest["grid"], identity)
        self.assertEqual(manifest["samples"][0]["valid_time_bounds_utc"],
                         ["2026-12-01T00:00:00+00:00", "2026-12-02T00:00:00+00:00"])

    def test_point_provider_uses_same_publication_contract(self):
        class PointReader:
            def describe(self):
                return {"kind": "point_observations", "selectors": ["station"]}

            def write(self, selection, staging):
                (staging / "points.csv").write_text(f"station,mm\n{selection['station']},0.0\n")
                return {"kind": "point_observations", "format": "csv", "files": {"data": "points.csv"}}

        catalog = Catalog({PRODUCT: IconD2(self.root), "example.stations": PointReader()})
        self.assertEqual(set(catalog.describe()["products"]), {PRODUCT, "example.stations"})
        path = catalog.export("example.stations", {"station": "101"}, self.destination)
        manifest = json.loads(path.read_text())
        self.assertEqual(manifest["files"]["data"]["path"], "points.csv")
