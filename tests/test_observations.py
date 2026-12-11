import gzip
import io
import json
import tarfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from netCDF4 import Dataset

from meteodock.catalog import Catalog
from meteodock.cli import main
from meteodock.observations import MissingCoverage
from meteodock.radar import ODIM_CRS, Radar
from meteodock.stations import Stations


class ObservationExportTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.archive = self.root / "archive"

    def _odim(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with Dataset(path, "w") as ds:
            where = ds.createGroup("where")
            where.setncatts({"projdef": ODIM_CRS, "xsize": 1100, "ysize": 1200, "xscale": 1000, "yscale": 1000,
                            "UL_lon": 1.46330151, "UL_lat": 55.86208711, "LR_lon": 16.58086935,
                            "LR_lat": 45.68460578})
            dataset = ds.createGroup("dataset1")
            dataset.createGroup("what").setncatts({"prodname": "YW", "startdate": "20261127",
                                                 "starttime": "000000", "enddate": "20261127", "endtime": "000500"})
            field = dataset.createGroup("data1")
            field.createGroup("what").setncatts({"quantity": "RATE", "gain": .01, "offset": 0,
                                                "nodata": 65535, "undetect": 0})
            field.createDimension("y", 1200)
            field.createDimension("x", 1100)
            var = field.createVariable("data", "u2", ("y", "x"), zlib=True)
            var[:] = np.zeros((1200, 1100), dtype="u2")
            var[0, :3] = [1200, 65535, 0]

    def test_yw_archive_and_live_use_their_own_grids_across_midnight(self):
        reader = Radar(self.archive, "yw")
        self._odim(reader.root / "live" / "raa01-yw_10000-2611270005-dwd---bin.hdf5")
        values = np.zeros((900, 900), dtype="<u2")
        values[-1, :2] = [10, 0x2000]
        raw = b"YW262355100001126PR E-02INT 5GP 900x 900\x03" + values.tobytes()
        with tarfile.open(reader.root / "YW-261126.tar.gz", "w:gz") as archive:
            member = tarfile.TarInfo("raa01-yw_10000-2611262355-dwd---bin")
            member.size = len(raw)
            archive.addfile(member, io.BytesIO(raw))
        catalog = Catalog({"dwd.radolan-yw": reader})
        selection = {"start": "2026-11-26T23:55Z", "end": "2026-11-27T00:05Z"}
        path = catalog.export("dwd.radolan-yw", selection, self.root / "bundle")
        manifest = json.loads(path.read_text())
        self.assertEqual(len(manifest["files"]), 2)
        for sample, expected in zip(manifest["samples"], (.1, 1.0)):
            with Dataset(path.parent / manifest["files"][sample["file_role"]]["path"]) as data:
                row = data["precipitation_depth"][sample["time_index"], 0, :2]
                self.assertAlmostEqual(float(row[0]), expected)
                self.assertTrue(row.mask[1])
        self.assertEqual([x["provenance"]["provisional"] for x in manifest["samples"]], [False, True])
        with self.assertRaisesRegex(ValueError, "missing 1 RADOLAN"):
            catalog.export("dwd.radolan-yw", selection | {"end": "2026-11-27T00:10Z"}, self.root / "partial")
        self.assertFalse((self.root / "partial").exists())
        on_demand = self.root / "on-demand"
        on_demand.mkdir()
        command = ["ensure-observations", "dwd.radolan-yw", "--archive", str(on_demand),
                   "--start", selection["start"], "--end", selection["end"]]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(command + ["--cached-from", str(self.archive),
                                             "--output", str(self.root / "import")]), 0)
            self.assertEqual(main(command + ["--output", str(self.root / "warm")]), 0)
        for name in ("import", "warm"):
            result = json.loads((self.root / name / "manifest.json").read_text())
            self.assertEqual(len(result["samples"]), 2)

    def test_station_export_preserves_qc_and_distinguishes_zero_from_missing(self):
        reader = Stations(self.archive)
        window = reader.root / "2026-11-26_2026-11-27"
        window.mkdir(parents=True)
        (window / "stations.csv").write_text("station_id,longitude,latitude\n00101,8.85,50.94\n")
        (window / "sources.csv").write_text("file,path\nsource.zip,/archive/source.zip\n")
        (window / "coverage.csv").write_text("station_id,records\n00101,2\n")
        with gzip.open(window / "precipitation.csv.gz", "wt") as output:
            output.write("station_id,interval_start,interval_end,precipitation_mm,quality_flag\n"
                         "00101,2026-11-26T00:00:00Z,2026-11-26T00:05:00Z,0,3\n"
                         "00101,2026-11-26T00:05:00Z,2026-11-26T00:10:00Z,NA,1\n")
        catalog = Catalog({"dwd.stations-rs05": reader})
        selection = {"start": "2026-11-26T00:00Z", "end": "2026-11-26T00:10Z"}
        path = catalog.export("dwd.stations-rs05", selection, self.root / "bundle")
        manifest = json.loads(path.read_text())
        repeat = catalog.export("dwd.stations-rs05", selection, self.root / "repeat")
        self.assertEqual(json.loads(repeat.read_text())["files"], manifest["files"])
        self.assertEqual(manifest["expected_intervals_per_station"], 2)
        self.assertEqual(manifest["valid_values_by_station"], {"00101": 1})
        strict = Catalog({"dwd.stations-rs05": Stations(self.archive, min_stations=1, min_quality=2)})
        with self.assertRaisesRegex(MissingCoverage, "0 of 1 required station observations"):
            strict.export("dwd.stations-rs05", selection, self.root / "strict")
        self.assertFalse((self.root / "strict").exists())
        self.assertNotIn("/archive/", (path.parent / "sources.csv").read_text())
        with gzip.open(path.parent / "precipitation.csv.gz", "rt") as bundle:
            self.assertIn("2026-11-26T00:05:00Z,0,3", bundle.read())

        following = reader.root / "2026-11-27_2026-11-28"
        following.mkdir()
        for name in ("stations.csv", "sources.csv", "coverage.csv"):
            (following / name).write_bytes((window / name).read_bytes())
        header = "station_id,interval_start,interval_end,precipitation_mm,quality_flag\n"
        with gzip.open(window / "precipitation.csv.gz", "wt") as output:
            output.write(header + "00101,2026-11-26T23:55:00Z,2026-11-27T00:00:00Z,1,3\n")
        with gzip.open(following / "precipitation.csv.gz", "wt") as output:
            output.write(header + "00101,2026-11-27T00:00:00Z,2026-11-27T00:05:00Z,2,3\n")
        mixed = Catalog({"dwd.stations-rs05": reader}).export(
            "dwd.stations-rs05", {"start": "2026-11-26T23:55Z", "end": "2026-11-27T00:05Z"},
            self.root / "midnight")
        self.assertEqual(json.loads(mixed.read_text())["valid_values_by_station"], {"00101": 2})
