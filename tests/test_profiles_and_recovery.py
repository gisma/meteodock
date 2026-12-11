import json
import unittest
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from netCDF4 import Dataset

from meteodock import cli, grid, schema, store
from meteodock.config import load_profiles
from meteodock.feed import Download, DownloadError, field_url


DAY = datetime(2026, 12, 1, tzinfo=timezone.utc)
UUID = "test-grid"
DOWNLOAD = Download("https://example.test/field", b"test", "hash", None, DAY.isoformat())
LON = np.array([6.0, 6.5, 7.0])
LAT = np.array([50.0, 50.0, 50.0])
VALUES = np.array([270.0, 271.0, 272.0], dtype=np.float32)


class ArchiveProfilesTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "config.toml"
        self.path.write_text(f"""
[source]
base_url = "https://example.test/icon-d2"
[archive]
lead_hours = [1, 2]
[[param]]
name = "T_2M"
kind = "instant"
[[param]]
name = "LAI"
kind = "instant"
[[param]]
name = "T_SO"
kind = "instant"
levels = [["106", "0.02"]]
[areas.west]
root = "{tmp.name}/west"
west = 5.8
east = 6.8
south = 49.5
north = 50.5
parameters = ["T_2M", "LAI"]
[[areas.west.param]]
name = "LAI"
daily_run_hour = 0
[areas.east]
root = "{tmp.name}/east"
polygon = [[6.3, 49.5], [7.2, 49.5], [7.2, 50.5], [6.3, 50.5]]
lead_hours = [1]
parameters = ["T_2M", "LAI", "T_SO"]
[[areas.east.param]]
name = "T_SO"
levels = [["106", "0.005"]]
""")
        self.profiles = load_profiles(self.path)
        with patch.object(cli, "_latest_run", return_value=DAY), \
                patch.object(grid, "OPTIONAL_INVARIANTS", ()), \
                patch.object(grid, "fetch", return_value=DOWNLOAD), \
                patch.object(grid, "decode", side_effect=[(v, {"units": "degrees", "uuidOfHGrid": UUID})
                                                         for v in (LAT, LON, LAT, LON)]), \
                self.assertLogs("meteodock.grid", level="WARNING"), patch("builtins.print"):
            self.assertEqual(self.command("init-grid"), 0)

    def command(self, *args):
        return cli.main(["-c", str(self.path), *args])

    def expected_url(self, name, run, step, level=None):
        return field_url(self.profiles["west"].base_url, name, run, step, level)

    def result(self, name, run, step, units, surface, values=VALUES):
        return values, {"dwdShortName": name, "dataDate": run.strftime("%Y%m%d"),
                        "dataTime": run.strftime("%H%M"), "endStepSeconds": step * 60,
                        "firstFixedSurface": surface, "units": units, "uuidOfHGrid": UUID}

    def mock_downloads(self, stack, runs, messages):
        stack.enter_context(patch.object(cli, "runs_in_window", return_value=runs))
        stack.enter_context(patch.object(cli, "list_dir", return_value=["T_2M", "LAI", "T_SO"]))
        fetch = stack.enter_context(patch.object(
            cli, "fetch", side_effect=lambda url, *_: replace(DOWNLOAD, content=url.encode())))
        stack.enter_context(patch.object(cli, "decode", side_effect=lambda buf: messages[buf.decode()]))
        return fetch

    def messages_for(self, *runs):
        messages = {}
        level = ("106", "0.005")
        for run in runs:
            for step in (60, 120):
                messages[self.expected_url("T_2M", run, step)] = self.result("T_2M", run, step, "K", (103, "2"))
            messages[self.expected_url("LAI", run, 0)] = self.result("LAI", run, 0, "Numeric", (1, "0"))
            messages[self.expected_url("T_SO", run, 60, level)] = self.result("T_SO", run, 60, "K", (106, level[1]))
        return messages

    def test_profiles_share_downloads_and_preserve_distinct_values_and_validity(self):
        later = DAY + timedelta(hours=3)
        messages = self.messages_for(DAY, later)
        with ExitStack() as stack:
            fetch = self.mock_downloads(stack, [DAY, later], messages)
            self.assertEqual(self.command("run"), 0)
            self.assertEqual([call.args[0] for call in fetch.call_args_list], list(messages))
            fetch.reset_mock()
            self.assertEqual(self.command("run"), 0)
            fetch.assert_not_called()

        west, east = (self.profiles[name].root for name in ("west", "east"))
        with Dataset(store.day_file(west, "T_2M", DAY)) as ds:
            np.testing.assert_array_equal(ds["T_2M"][0, 0], VALUES[:2])
            self.assertEqual(ds["step"][:].tolist(), [60, 120])
        with Dataset(store.day_file(east, "T_2M", DAY)) as ds:
            np.testing.assert_array_equal(ds["T_2M"][0, 0], VALUES[1:])
            self.assertEqual(ds["step"][:].tolist(), [60])
        with Dataset(store.day_file(west, "LAI", DAY)) as ds:
            self.assertEqual(ds["LAI"].shape, (1, 1, 2))
            start, end = ds["valid_time_bounds"][0]
            self.assertEqual(store.EPOCH + timedelta(hours=float(start)), DAY)
            self.assertEqual(float(end - start), 24)
        with Dataset(store.day_file(east, "LAI", DAY)) as ds:
            self.assertEqual(ds["LAI"].shape, (8, 1, 2))
            self.assertEqual(float(np.diff(ds["valid_time_bounds"][1]).item()), 3)
        self.assertIn(("T_SO_lvt106_lv0.005", DAY.isoformat(), 60), store.done_keys(east, [DAY]))
        west_records = [json.loads(line) for line in store.prov_file(west, DAY).read_text().splitlines()]
        daily = next(r for r in west_records if r["label"] == "LAI")
        self.assertEqual(daily["valid_to_utc"], (DAY + timedelta(days=1)).isoformat())

    def test_run_repairs_missing_and_changed_payloads_after_a_torn_log_write(self):
        cfg = self.profiles["west"]
        keys = [("T_2M", 60, "K", (103, "2"), VALUES),
                ("T_2M", 120, "K", (103, "2"), np.full(3, np.nan)),
                ("LAI", 0, "Numeric", (1, "0"), VALUES)]
        messages = {self.expected_url(name, DAY, step): self.result(name, DAY, step, units, surface, values)
                    for name, step, units, surface, values in keys}
        with ExitStack() as stack:
            fetch = self.mock_downloads(stack, [DAY], messages)
            self.assertEqual(self.command("--area", "west", "run"), 0)
            self.assertEqual(len(store.done_keys(cfg.root, [DAY])), 3)

            log_path = store.prov_file(cfg.root, DAY)
            records = [line for line in log_path.read_bytes().splitlines(keepends=True)
                       if json.loads(line)["step_minutes"] != 120]
            log_path.write_bytes(b"".join(records) + b'{"label":')
            fetch.reset_mock()
            with self.assertLogs("meteodock.store", level="WARNING"):
                self.assertEqual(self.command("--area", "west", "run"), 0)
            self.assertEqual([call.args[0] for call in fetch.call_args_list],
                             [self.expected_url("T_2M", DAY, 120)])

            path = store.day_file(cfg.root, "T_2M", DAY)
            path.unlink()
            fetch.reset_mock()
            with self.assertLogs("meteodock.store", level="WARNING"):
                self.assertEqual(self.command("--area", "west", "run"), 0)
            self.assertEqual(fetch.call_count, 2)

            with Dataset(path, "a") as ds:
                ds["T_2M"][0, 0] = 123
            fetch.reset_mock()
            with self.assertLogs("meteodock.store", level="WARNING"):
                self.assertEqual(self.command("--area", "west", "run"), 0)
            self.assertEqual([call.args[0] for call in fetch.call_args_list],
                             [self.expected_url("T_2M", DAY, 60)])
        with self.assertLogs("meteodock.store", level="WARNING"):
            self.assertEqual(len(store.done_keys(cfg.root, [DAY])), 3)

    def test_report_uses_profile_schedule_and_retry_deadlines(self):
        class FixedDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return DAY + timedelta(hours=10)

        with patch.object(cli, "datetime", FixedDatetime), patch("builtins.print") as output:
            self.assertEqual(self.command("--area", "west", "report", "--days", "1"), 0)
        lines = [call.args[0] for call in output.call_args_list]
        self.assertIn("0 complete, 0 expected, 10 overdue, 7 expired", lines[1])
        self.assertIn("0 complete, 10 expected, 7 overdue, 0 expired", lines[2])

    def test_unused_forecast_declaration_is_migrated_to_analysis_lead(self):
        cfg = self.profiles["east"]
        g = grid.load(cfg.root, cfg.area)
        lai = next(p for p in cfg.params if p.name == "LAI")
        legacy = replace(cfg, params=(replace(lai, lead_hours=(1,)),))
        self.assertEqual(schema.prepare(legacy, g).document["fields"]["LAI"]["steps"], [60])
        self.assertEqual(schema.prepare(cfg, g).document["fields"]["LAI"]["steps"], [0])

    def test_interruption_resumes_both_areas_and_boundary_changes_leave_files_intact(self):
        west, east = (self.profiles[name].root for name in ("west", "east"))
        with ExitStack() as stack:
            fetch = self.mock_downloads(stack, [DAY], self.messages_for(DAY))
            log_field = store.append_provenance

            def interrupt_east(root, run, record):
                if root == east:
                    raise KeyboardInterrupt
                log_field(root, run, record)

            with patch.object(store, "append_provenance", side_effect=interrupt_east), \
                    self.assertRaises(KeyboardInterrupt):
                self.command("run")
            fetch.assert_called_once()
            self.assertTrue(store.day_file(east, "T_2M", DAY).is_file())
            self.assertEqual(store.done_keys(east, [DAY]), set())
            self.assertEqual(store.done_keys(west, [DAY]), {("T_2M", DAY.isoformat(), 60)})

            fetch.reset_mock()
            with patch.object(store, "write", wraps=store.write) as write:
                self.assertEqual(self.command("run"), 0)
            self.assertEqual(fetch.call_count, 4)
            self.assertEqual(len(store.done_keys(west, [DAY])), 3)
            self.assertEqual(len(store.done_keys(east, [DAY])), 3)
            self.assertFalse(any(c.args[0] == store.day_file(west, "T_2M", DAY) and c.args[5] == 60
                                 for c in write.call_args_list))

            original = {p: p.read_bytes() for p in west.rglob("*") if p.is_file()}
            changed = self.path.read_text().replace("west = 5.8\neast = 6.8", "west = 6.4\neast = 7.1")
            self.path.write_text(changed)
            fetch.reset_mock()
            with self.assertLogs("meteodock", level="ERROR"):
                self.assertEqual(self.command("--area", "west", "init-grid"), 1)
                self.assertEqual(self.command("--area", "west", "run"), 1)
            fetch.assert_not_called()
            self.assertEqual({p: p.read_bytes() for p in west.rglob("*") if p.is_file()}, original)

    def test_run_logs_verified_last_complete_and_overdue_per_area_during_feed_outage(self):
        with ExitStack() as stack:
            self.mock_downloads(stack, [DAY], self.messages_for(DAY))
            self.assertEqual(self.command("--area", "west", "run"), 0)

        self.path.write_text(self.path.read_text().replace("[archive]", "[archive]\nwindow_hours = 7"))

        class FixedDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return DAY + timedelta(days=1, hours=8)

        with patch.object(cli, "datetime", FixedDatetime), \
                patch.object(cli, "list_dir", side_effect=DownloadError("offline")), \
                self.assertLogs("meteodock", level="INFO") as log:
            self.assertEqual(self.command("run"), 1)
        self.assertTrue(any("[west] last complete model run 2026-12-01 00:00 UTC, overdue fields 2" in line
                            for line in log.output))
        self.assertTrue(any("[east] last complete model run none, overdue fields 4" in line
                            for line in log.output))
