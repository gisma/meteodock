import fcntl
import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from netCDF4 import Dataset

from meteodock import cli, grid, schema, store
from meteodock.config import Area, Param, load
from meteodock.feed import Download, DownloadError, NotAvailable, field_url
from meteodock.grib import DecodeError


DAY = datetime(2026, 12, 1, tzinfo=timezone.utc)
PARAM = Param("T_2M", "instant")
ATTRS = {"uuidOfHGrid": "test-grid"}
VALUES = np.array([270.0, 271.0], dtype=np.float32)
DOWNLOAD = Download("https://example.test/field", b"test", "hash", None, DAY.isoformat())


class ArchiveSchemaTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        config = load(Path(__file__).resolve().parents[1] / "config.example.toml")
        self.cfg = replace(config, root=Path(tmp.name) / "archive", params=(PARAM,),
                           area=Area(5.8, 6.8, 49.0, 51.0, 0.0, "test"))
        self.selected = self.build_grid(self.cfg)

    def build_grid(self, cfg):
        meta = {**ATTRS, "units": "degrees"}
        with patch.object(grid, "OPTIONAL_INVARIANTS", ()), \
                patch.object(grid, "fetch", return_value=DOWNLOAD), \
                patch.object(grid, "decode", side_effect=[
                    (np.array([50.0, 50.0, 50.0]), meta), (np.array([6.0, 6.5, 7.0]), meta),
                ]):
            return grid.build(cfg, DAY)

    def command(self, name, cfg=None):
        with patch.object(cli, "load_profiles", return_value={"default": cfg or self.cfg}):
            return cli.main([name])

    def write_day(self, path, **changes):
        opts = dict(path=path, label=PARAM.name, kind=PARAM.kind, steps=[60, 120, 180],
                    run=DAY, step_min=60, values=VALUES, cell_index=self.selected.cell_index,
                    units="K", attrs=ATTRS)
        store.write(**(opts | changes))

    def test_existing_grid_and_vertices_survive_init_and_area_changes(self):
        path = self.cfg.root / grid.GRID_FILE
        with Dataset(path, "a") as ds:
            ds.vertices_provenance = "test"
        original = path.read_bytes()
        changed = replace(self.cfg, area=replace(self.cfg.area, west=6.4, east=7.1))
        with patch.object(cli, "_latest_run") as latest, patch.object(cli, "list_dir") as listing, \
                patch("builtins.print"):
            self.assertEqual(self.command("init-grid"), 0)
            for name in ("init-grid", "grid-vertices", "run"):
                with self.assertLogs("meteodock", level="ERROR") as log:
                    self.assertEqual(self.command(name, changed), 1)
                self.assertIn("[area].west differs", log.output[0])
            latest.assert_not_called()
            listing.assert_not_called()
        self.assertEqual(path.read_bytes(), original)
        new = self.build_grid(replace(changed, root=self.cfg.root.with_name("new-area")))
        np.testing.assert_array_equal(new.cell_index, [1, 2])

    def test_missing_grid_does_not_reinitialize_an_existing_archive(self):
        path = store.day_file(self.cfg.root, PARAM.name, DAY)
        self.write_day(path)
        grid_path = self.cfg.root / grid.GRID_FILE
        grid_path.unlink()
        with patch.object(cli, "_latest_run") as latest, self.assertLogs("meteodock", level="ERROR"):
            self.assertEqual(self.command("init-grid"), 1)
        latest.assert_not_called()
        self.assertFalse(grid_path.exists())

    def test_daily_file_checks_coordinates_kind_and_units(self):
        path = store.day_file(self.cfg.root, PARAM.name, DAY)
        self.write_day(path)
        cases = [
            ("cell_index", {"cell_index": np.array([1, 2])}),
            ("step coordinate", {"steps": [120, 180]}),
            ("grid UUID", {"attrs": {"uuidOfHGrid": "other-grid"}}),
            ("kind", {"kind": "max_since_last_output"}),
            ("units", {"units": "C"}),
            ("units", {"units": ""}),
            ("run_time", {"run": DAY + timedelta(days=1)}),
        ]
        for error, overrides in cases:
            with self.subTest(error=error, overrides=overrides):
                with self.assertRaisesRegex(schema.SchemaMismatch, error):
                    self.write_day(path, step_min=120, values=VALUES + 2, **overrides)
        with Dataset(path) as ds:
            np.testing.assert_array_equal(ds[PARAM.name][0, 0, :], VALUES)
            self.assertTrue(ds[PARAM.name][0, 1, :].mask.all())
            self.assertEqual(ds[PARAM.name].units, "K")
        self.write_day(path, step_min=120, values=VALUES + 2)
        with Dataset(path) as ds:
            np.testing.assert_array_equal(ds[PARAM.name][0, 1, :], VALUES + 2)

    def test_first_run_adopts_legacy_file_and_guards_units_on_new_days(self):
        path = store.day_file(self.cfg.root, PARAM.name, DAY)
        self.write_day(path)
        tomorrow = DAY + timedelta(days=1)
        new = store.day_file(self.cfg.root, PARAM.name, tomorrow)
        meta = {**ATTRS, "units": "C", "dwdShortName": PARAM.name, "dataDate": "20261202",
                "dataTime": "0", "firstFixedSurface": (103, "2")}

        def fetch(url, *_):
            hours = int(url.rsplit("/PT", 1)[1][:3])
            return replace(DOWNLOAD, content=str(hours * 3600).encode())

        def decode(content):
            return np.array([270, 271, 272]), meta | {"endStepSeconds": int(content)}

        with patch.object(cli, "runs_in_window", return_value=[tomorrow]), \
                patch.object(cli, "list_dir", return_value=[PARAM.name]), \
                patch.object(cli, "fetch", side_effect=fetch), patch.object(cli, "decode", side_effect=decode):
            with self.assertLogs("meteodock", level="ERROR") as log:
                self.assertEqual(self.command("run"), 1)
            self.assertIn("units differ (stored 'K', received 'C')", log.output[0])
            self.assertFalse(new.exists())
            self.assertFalse(store.prov_file(self.cfg.root, tomorrow).exists())
            meta["units"] = "K"
            self.assertEqual(self.command("run"), 0)
        with Dataset(new) as ds:
            np.testing.assert_array_equal(ds[PARAM.name][0, 0, :], VALUES)
        manifest = json.loads((self.cfg.root / schema.SCHEMA_FILE).read_text())
        self.assertEqual(manifest["fields"][PARAM.name]["units"], "K")

    def test_schema_pins_config_across_runs_and_accepts_new_labels(self):
        schema.prepare(self.cfg, self.selected)
        for changed in (
            replace(self.cfg, lead_hours=(2, 3)),
            replace(self.cfg, params=(replace(PARAM, step_minutes=30),)),
            replace(self.cfg, params=(replace(PARAM, kind="accum_since_start"),)),
        ):
            with patch.object(cli, "list_dir") as listing, self.assertLogs("meteodock", level="ERROR"):
                self.assertEqual(self.command("run", changed), 1)
            listing.assert_not_called()
        other = Param("PS", "instant")
        manifest = schema.prepare(replace(self.cfg, params=(other,)), self.selected)
        self.assertEqual(set(manifest.document["fields"]), {other.name, PARAM.name})

    def test_first_run_rejects_changed_legacy_steps(self):
        self.write_day(store.day_file(self.cfg.root, PARAM.name, DAY))
        changed = replace(self.cfg, lead_hours=(2, 3))
        with patch.object(cli, "list_dir") as listing, self.assertLogs("meteodock", level="ERROR"):
            self.assertEqual(self.command("run", changed), 1)
        listing.assert_not_called()
        self.assertFalse((self.cfg.root / schema.SCHEMA_FILE).exists())

    def test_schema_rejects_a_replaced_selection_of_the_same_size(self):
        schema.prepare(self.cfg, self.selected)
        with Dataset(self.cfg.root / grid.GRID_FILE, "a") as ds:
            ds["cell_index"][:] = [1, 2]
        with patch.object(cli, "list_dir") as listing, self.assertLogs("meteodock", level="ERROR") as log:
            self.assertEqual(self.command("run"), 1)
        self.assertIn("selected cells differ", log.output[0])
        listing.assert_not_called()

    def test_archive_writers_share_a_lock(self):
        with (self.cfg.root / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertLogs("meteodock", level="INFO"):
                self.assertEqual(self.command("run"), 0)
                self.assertEqual(self.command("init-grid"), 1)
                self.assertEqual(self.command("grid-vertices"), 1)
                self.assertEqual(self.command("report"), 1)

    def test_run_rejects_an_empty_parameter_directory(self):
        with patch.object(cli, "list_dir", return_value=[]), patch.object(cli, "fetch") as fetch, \
                self.assertLogs("meteodock", level="ERROR") as log:
            self.assertEqual(self.command("run"), 1)
        self.assertIn("no parameters found", log.output[0])
        fetch.assert_not_called()

    def test_run_recovers_fields_in_order_despite_individual_failures(self):
        ground = Param("T_G", "instant")
        cfg = replace(self.cfg, params=(PARAM, ground))
        runs = [DAY, DAY + timedelta(hours=3)]
        requests = [(run, p, step) for run in runs for p in cfg.params for step in (60, 120, 180)]
        urls = [field_url(cfg.base_url, p.name, run, step) for run, p, step in requests]
        fetched = []

        def fetch(url, *_):
            fetched.append(url)
            index = urls.index(url)
            if index == 0:
                raise DownloadError("timeout")
            if index == 3:
                raise NotAvailable(url)
            return replace(DOWNLOAD, content=str(index).encode())

        def decode(content):
            index = int(content)
            if index == 1:
                raise DecodeError("truncated GRIB")
            run, param, step = requests[index]
            meta = {**ATTRS, "units": "K", "dwdShortName": param.name, "dataDate": "20261201",
                    "dataTime": run.strftime("%H%M"), "endStepSeconds": step * 60,
                    "firstFixedSurface": (103, "2") if param == PARAM else (1, "0")}
            if index == 2:
                meta["endStepSeconds"] = 3600
            return np.array([270, 271, 272]), meta

        with patch.object(cli, "runs_in_window", return_value=runs), \
                patch.object(cli, "list_dir", return_value=[PARAM.name, ground.name]), \
                patch.object(cli, "fetch", side_effect=fetch), patch.object(cli, "decode", side_effect=decode), \
                self.assertLogs("meteodock", level="INFO") as log:
            self.assertEqual(self.command("run", cfg), 1)
        self.assertEqual(fetched, urls)
        self.assertTrue(any("8 new, 1 not (yet) available, 3 errors" in line for line in log.output))
        records = store.done_keys(cfg.root, [DAY])
        self.assertEqual(records, {(p.name, run.isoformat(), step) for run, p, step in requests[4:]})
