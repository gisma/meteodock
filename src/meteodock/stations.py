"""DWD RS_05 point observations and the existing station selection rules."""

import csv
import gzip
import io
import json
import math
import os
import subprocess
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from heapq import merge
from importlib.resources import as_file, files
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .locking import lock_archive
from .observations import MissingCoverage, atomic_bytes, stamps, utc, window

STATION_FILES = ("precipitation.csv.gz", "stations.csv", "sources.csv", "coverage.csv")


class Stations:
    def __init__(self, root, *, min_stations=0, min_quality=0):
        self.archive = Path(root)
        self.root = self.archive / "observations" / "dwd_stations_5min"
        self.min_stations = min_stations
        self.min_quality = min_quality

    def describe(self):
        return {"kind": "point_observations", "provider": "DWD", "variable": "RS_05",
                "interval_minutes": 5, "selectors": ["start", "end"]}

    def _windows(self):
        for path in self.root.glob("????-??-??_????-??-??"):
            if not path.is_dir():
                continue
            start, end = [datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
                          for value in path.name.split("_")]
            head = path / "current"
            if head.is_file():
                version = head.read_text().strip()
                if not version or Path(version).name != version or version in (".", ".."):
                    raise ValueError(f"invalid station archive pointer {head}")
                path = path / version
            if all((path / name).is_file() for name in STATION_FILES):
                yield start, end, path

    def refresh(self, selection, bbox, cached_from=None, user_agent="meteodock/0.1", *, required=None):
        start, end = window(selection, 5)
        if any(stamp.hour or stamp.minute for stamp in (start, end)):
            raise ValueError("station collection requires UTC day bounds")
        if (len(bbox) != 4 or not all(math.isfinite(value) for value in bbox)
                or not (-180 <= bbox[0] < bbox[2] <= 180 and -90 <= bbox[1] < bbox[3] <= 90)):
            raise ValueError("provide bbox as west,south,east,north in degrees")
        source = self.archive if cached_from is None else cached_from
        name = f"{start:%Y-%m-%d}_{end:%Y-%m-%d}"
        with ExitStack() as stack:
            if not lock_archive(self.root, stack):
                raise BlockingIOError("station archive is busy")
            area = self.root / "area.json"
            if area.is_file() and json.loads(area.read_text(encoding="utf-8"))["bbox"] != list(bbox):
                raise ValueError("station bbox differs from the archived area, use a separate archive root")
            temp = stack.enter_context(TemporaryDirectory(prefix=".stations-", dir=self.root))
            staging = Path(temp) / "window"
            script = stack.enter_context(as_file(files("meteodock").joinpath("dwd_stations.R")))
            command = ["Rscript", "--vanilla", str(script), str(source), str(start.date()), str(end.date()),
                       str(staging), ",".join(map(str, bbox)), "download" if cached_from is None else "cached"]
            result = subprocess.run(command, capture_output=True, text=True, check=False,
                                    env=os.environ | {"METEODOCK_USER_AGENT": user_agent})
            if result.returncode:
                raise RuntimeError(f"station collection failed: {result.stderr.strip()}")
            if not all((staging / name).is_file() for name in STATION_FILES):
                raise ValueError("station collection did not publish all required files")
            _validate_station_files(staging)
            if required is not None:
                lower, upper = window(required, 5)
                verification = Path(temp) / "verification"
                verification.mkdir()
                _export([(staging, lower, upper)], verification, lower, upper,
                        self.min_stations, self.min_quality)
            if not area.exists():
                atomic_bytes(area, json.dumps({"bbox": bbox, "station_buffer_km": 50}).encode("utf-8"))
            target = self.root / name
            target.mkdir(exist_ok=True)
            version = uuid4().hex
            staging.rename(target / version)
            atomic_bytes(target / "current", (version + "\n").encode("utf-8"))
        return {"window": name, "version": version, "detail": (result.stdout + result.stderr).strip()}

    def write(self, selection, staging):
        start, end = window(selection, 5)
        with ExitStack() as stack:
            if not lock_archive(self.root, stack, shared=True):
                raise BlockingIOError("station archive is busy")
            parts = _parts(list(self._windows()), start, end)
            return _export(parts, staging, start, end, self.min_stations, self.min_quality)


def _parts(windows, start, end):
    def pick(lower, upper):
        candidates = [(hi - lo, -path.stat().st_mtime, path)
                      for lo, hi, path in windows if lo <= lower and upper <= hi]
        return min(candidates)[2] if candidates else None

    single = pick(start, end)
    if single is not None:
        return [(single, start, end)]
    parts = []
    lower = start
    while lower < end:
        upper = min(end, lower.replace(hour=0, minute=0) + timedelta(days=1))
        path = pick(lower, upper)
        if path is None:
            raise MissingCoverage(f"no collected station window covers {lower.isoformat()} to {upper.isoformat()}")
        if parts and parts[-1][0] == path:
            parts[-1] = (path, parts[-1][1], upper)
        else:
            parts.append((path, lower, upper))
        lower = upper
    return parts


def _validate_station_files(path):
    with (path / "stations.csv").open(newline="", encoding="utf-8") as source:
        stations = list(csv.DictReader(source))
    if not stations or len({row["station_id"] for row in stations}) != len(stations):
        raise ValueError("empty or duplicate station metadata")
    with gzip.open(path / "precipitation.csv.gz", "rt", newline="", encoding="utf-8") as source:
        rows = csv.DictReader(source)
        if not next(rows, None):
            raise ValueError("empty station observations")


def _records(reader, start, end):
    previous = None
    for row in reader:
        stop = utc(row["interval_end"])
        if not start < stop <= end:
            continue
        begin = utc(row["interval_start"])
        key = row["station_id"], stop
        if (stop - begin).total_seconds() != 300 or stop.minute % 5 or (previous and key <= previous):
            raise ValueError(f"invalid or duplicated station interval {key}")
        value = row["precipitation_mm"]
        present = value not in ("", "NA")
        if present and (not math.isfinite(float(value)) or float(value) < 0):
            raise ValueError(f"invalid precipitation at {key}")
        yield key, row, present
        previous = key


def _export(parts, staging, start, end, min_stations, min_quality):
    counts = {}
    qualified = {}
    with ExitStack() as stack:
        raw = stack.enter_context((staging / "precipitation.csv.gz").open("wb"))
        compressed = stack.enter_context(gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0))
        target = stack.enter_context(io.TextIOWrapper(compressed, encoding="utf-8", newline=""))
        readers = []
        for path, lower, upper in parts:
            stream = stack.enter_context(gzip.open(path / "precipitation.csv.gz", "rt", newline="", encoding="utf-8"))
            reader = csv.DictReader(stream)
            readers.append((reader, lower, upper))
        writer = csv.DictWriter(target, fieldnames=readers[0][0].fieldnames)
        writer.writeheader()
        streams = [_records(reader, lower, upper) for reader, lower, upper in readers]
        for key, row, present in merge(*streams, key=lambda item: item[0]):
            counts[key[0]] = counts.get(key[0], 0) + present
            if min_stations and present:
                quality = row.get("quality_flag") or ""
                if quality.isdigit() and int(quality) >= min_quality:
                    qualified[key[1]] = qualified.get(key[1], 0) + 1
            writer.writerow(row)
    if not sum(counts.values()):
        raise MissingCoverage("no valid station observations in the requested interval")
    if min_stations:
        for end_time in stamps(start, end, timedelta(minutes=5)):
            count = qualified.get(end_time, 0)
            if count < min_stations:
                raise MissingCoverage(f"only {count} of {min_stations} required station observations "
                                      f"at {end_time.isoformat()} with QN >= {min_quality}")
    _metadata(parts, staging, "stations.csv")
    _metadata(parts, staging, "sources.csv")
    return {"kind": "point_observations", "format": "csv", "variable": "RS_05", "units": "mm",
            "interval_start_utc": start.isoformat(), "interval_end_utc": end.isoformat(),
            "expected_intervals_per_station": int((end - start).total_seconds() // 300),
            "valid_values_by_station": counts,
            "files": {"data": "precipitation.csv.gz", "stations": "stations.csv", "sources": "sources.csv"}}


def _metadata(parts, staging, name):
    rows = {}
    for path in dict.fromkeys(part[0] for part in parts):
        with (path / name).open(newline="", encoding="utf-8") as stream:
            reader = csv.DictReader(stream)
            fields = [field for field in reader.fieldnames if field != "path"]
            for row in reader:
                row.pop("path", None)
                if name == "stations.csv":
                    key = row["station_id"]
                    if key in rows and any(rows[key].get(field) != row.get(field)
                                           for field in ("longitude", "latitude", "elevation_m")):
                        raise ValueError(f"station {key} has different coordinates within the requested period")
                else:
                    key = tuple(row.values())
                rows[key] = row
    with (staging / name).open("w", newline="", encoding="utf-8") as target:
        writer = csv.DictWriter(target, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows.values())
