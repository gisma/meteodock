"""Daily NetCDF files (run x step x cell) and provenance verification."""
from __future__ import annotations

import hashlib
import json
import logging
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from netCDF4 import Dataset

from .schema import FIELD_DIMENSIONS, SchemaMismatch, check_cells, coordinate, field_variable, step_coordinate

if TYPE_CHECKING:
    from .grid import Grid

log = logging.getLogger(__name__)
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
RUNS_PER_DAY = 8  # ICON-D2: 00, 03, ..., 21 UTC
RUN_TIME_UNITS = "hours since 1970-01-01 00:00:00 UTC"
FIELD_WRITTEN = "field_written"


def day_file(root: Path, label: str, run: datetime) -> Path:
    return root / "data" / f"{run:%Y}" / f"{run:%m}" / f"{run:%Y-%m-%d}" / f"{label}.nc"


def _hours(t: datetime) -> float:
    return (t - EPOCH).total_seconds() / 3600.0


def _run_times(run: datetime, daily_run_hour: int | None) -> list[float]:
    day0 = run.replace(hour=0, minute=0, second=0, microsecond=0)
    if daily_run_hour is not None:
        return [_hours(day0 + timedelta(hours=int(daily_run_hour)))]
    return [_hours(day0 + timedelta(hours=3 * i)) for i in range(RUNS_PER_DAY)]


def validity(run: datetime, daily_run_hour: int | None) -> tuple[datetime, datetime]:
    if daily_run_hour is not None:
        start = run.replace(hour=0, minute=0, second=0, microsecond=0)
        return start, start + timedelta(days=1)
    return run, run + timedelta(hours=3)


def _values_hash(values: np.ndarray) -> str:
    normalized = np.array(np.ma.filled(values, np.nan), dtype="<f4", copy=True)
    normalized[np.isnan(normalized)] = np.nan
    return hashlib.sha256(normalized.tobytes()).hexdigest()


def _write_slot(ds: Dataset, var, slot: tuple[int, int], values: np.ndarray) -> None:
    marker = ds.variables.get(FIELD_WRITTEN)
    if marker is None:
        marker = ds.createVariable(FIELD_WRITTEN, "u1", ("run", "step"), fill_value=np.uint8(0))
        marker.long_name = "archive field written"
    marker[slot] = 0
    var[slot + (slice(None),)] = values
    marker[slot] = 1


def _create(path: Path, label: str, kind: str, steps: list[int], run: datetime,
            slot: tuple[int, int], values: np.ndarray, cell_index: np.ndarray, units: str,
            attrs: dict, daily_run_hour: int | None) -> None:
    tmp = path.with_suffix(".nc.tmp")
    times = _run_times(run, daily_run_hour)
    with Dataset(tmp, "w") as ds:
        ds.createDimension("run", len(times))
        ds.createDimension("step", len(steps))
        ds.createDimension("cell", cell_index.size)
        t = ds.createVariable("run_time", "f8", ("run",))
        t.units = RUN_TIME_UNITS
        t.long_name = "model initialisation time"
        t[:] = times
        if daily_run_hour is not None:
            ds.daily_run_hour = daily_run_hour
        if steps == [0]:
            ds.createDimension("bounds", 2)
            b = ds.createVariable("valid_time_bounds", "f8", ("run", "bounds"))
            b.units = RUN_TIME_UNITS
            b.long_name = "archive validity interval in UTC, inclusive start and exclusive end"
            t.bounds = b.name
            b[:] = [[_hours(start), _hours(end)] for start, end in
                    (validity(EPOCH + timedelta(hours=hour), daily_run_hour) for hour in times)]
        s = ds.createVariable("step", "i4", ("step",))
        s.units = "minutes"
        s.long_name = "lead time after initialisation"
        s[:] = steps
        c = ds.createVariable("cell_index", "i4", ("cell",))
        c.long_name = "index in the full native ICON-D2 grid; coordinates in grid.nc"
        c[:] = cell_index
        v = ds.createVariable(label, "f4", FIELD_DIMENSIONS, zlib=True, complevel=4,
                              fill_value=np.float32(np.nan), chunksizes=(1, 1, cell_index.size))
        v.kind = kind
        if units:
            v.units = units
        for k, val in attrs.items():
            ds.setncattr(k, val)
        _write_slot(ds, v, slot, values)
    os.replace(tmp, path)


def write(path: Path, label: str, kind: str, steps: list[int], run: datetime, step_min: int,
          values: np.ndarray, cell_index: np.ndarray, units: str, attrs: dict,
          *, daily_run_hour: int | None = None) -> str:
    if daily_run_hour is not None and (run.hour != daily_run_hour or steps != [0]):
        raise ValueError(f"{label}: a daily field requires the configured UTC run and lead 0")
    slot = (0 if daily_run_hour is not None else run.hour // 3, steps.index(step_min))
    if values.shape != cell_index.shape:
        raise ValueError(f"{label}: one value is required per selected cell")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        _create(path, label, kind, steps, run, slot, values, cell_index, units, attrs, daily_run_hour)
    else:
        with Dataset(path, "a") as ds:
            check_cells(ds, attrs.get("uuidOfHGrid"), cell_index)
            if not np.array_equal(step_coordinate(ds), steps):
                raise SchemaMismatch(path, "step coordinate differs")
            if (getattr(ds, "daily_run_hour", None) != daily_run_hour
                    or not np.array_equal(_time_coordinate(ds), _run_times(run, daily_run_hour))):
                raise SchemaMismatch(path, "run_time coordinate differs")
            v = field_variable(ds, label)
            if getattr(v, "kind", None) != kind:
                raise SchemaMismatch(path, f"{label} kind differs")
            stored_units = getattr(v, "units", "")
            if stored_units and stored_units != units:
                raise SchemaMismatch(path, f"{label} units differ (stored {stored_units!r}, received {units!r})")
            if units and not stored_units:
                v.units = units
            _write_slot(ds, v, slot, values)
    return _values_hash(values)


def prov_file(root: Path, run: datetime) -> Path:
    return root / "provenance" / f"{run:%Y-%m-%d}.jsonl"


def append_provenance(root: Path, run: datetime, record: dict) -> None:
    p = prov_file(root, run)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("ab+") as f:
        prefix = b""
        if f.tell():
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                prefix = b"\n"
        f.write(prefix + (json.dumps(record, sort_keys=True) + "\n").encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())


def _time_coordinate(ds: Dataset) -> np.ndarray:
    values = coordinate(ds, "run_time", "run")
    if getattr(ds["run_time"], "units", None) != RUN_TIME_UNITS:
        raise SchemaMismatch(ds.filepath(), "unexpected run_time units")
    return values


FieldKey = tuple[str, str, int]


def provenance_days(root: Path) -> list[datetime]:
    days = []
    for path in (root / "provenance").glob("*.jsonl"):
        try:
            day = datetime.strptime(path.stem, "%Y-%m-%d")
        except ValueError:
            continue
        days.append(day.replace(tzinfo=timezone.utc))
    return sorted(days, reverse=True)


def provenance_entries(root: Path, day: datetime) -> dict[FieldKey, dict]:
    records = {}
    p = prov_file(root, day)
    if not p.exists():
        return records
    with p.open("rb") as f:
        for number, line in enumerate(f, 1):
            try:
                record = json.loads(line)
                label, run, step = record["label"], datetime.fromisoformat(record["run"]), record["step_minutes"]
                digest = record.get("values_sha256")
                if (not label or Path(label).name != label or run.utcoffset() != timedelta(0)
                        or run.date() != day.date() or type(step) is not int or step < 0
                        or not record["url"] or not record["sha256"]):
                    raise ValueError("invalid field provenance")
                if "values_sha256" in record and (not isinstance(digest, str) or len(digest) != 64):
                    raise ValueError("invalid payload checksum")
            except (ValueError, KeyError, TypeError) as exc:
                log.warning("%s, line %d: unreadable provenance (%s)", p, number, exc)
                continue
            records[(label, run.isoformat(), step)] = record
    return records


def provenance_records(root: Path, day: datetime) -> dict[FieldKey, str | None]:
    return {key: record.get("values_sha256") for key, record in provenance_entries(root, day).items()}


def verified_keys(root: Path, records: dict[FieldKey, str | None], grid: Grid | None) -> set[FieldKey]:
    by_file = defaultdict(dict)
    for (label, run_id, step), digest in records.items():
        run = datetime.fromisoformat(run_id)
        by_file[day_file(root, label, run)][(run, step)] = digest
    keys = set()
    for path, records in by_file.items():
        if not path.is_file():
            log.warning("%s: provenance exists but the NetCDF file is missing", path)
            continue
        try:
            with Dataset(path) as ds:
                if grid is not None:
                    check_cells(ds, grid.uuid, grid.cell_index)
                var = field_variable(ds, path.stem)
                run_times = _time_coordinate(ds)
                sample_run = next(iter(records))[0]
                daily_hour = getattr(ds, "daily_run_hour", None)
                if daily_hour is not None and daily_hour not in range(0, 24, 3):
                    raise SchemaMismatch(path, "invalid daily_run_hour")
                if not np.array_equal(run_times, _run_times(sample_run, daily_hour)):
                    raise SchemaMismatch(path, "run_time coordinate differs")
                times = {value: i for i, value in enumerate(run_times)}
                step_values = step_coordinate(ds)
                steps = {value: i for i, value in enumerate(step_values)}
                if len(steps) != len(step_values):
                    raise SchemaMismatch(path, "duplicate step coordinates")
                marker = ds.variables.get(FIELD_WRITTEN)
                if marker is not None and marker.dimensions != ("run", "step"):
                    raise SchemaMismatch(path, "invalid field_written marker")
                for (run, step), digest in records.items():
                    if _hours(run) not in times or step not in steps:
                        continue
                    slot = (times[_hours(run)], steps[step])
                    try:
                        values = var[slot + (slice(None),)]
                        if digest is None:
                            # Older archives did not record a marker or a payload hash.
                            present = bool(np.isfinite(np.ma.filled(values, np.nan)).any())
                        else:
                            present = (marker is not None and np.ma.filled(marker[slot], 0) == 1
                                       and digest == _values_hash(values))
                    except (OSError, RuntimeError) as exc:
                        log.warning("%s: unreadable field %s +%d min (%s)", path, run.isoformat(), step, exc)
                        continue
                    if present:
                        keys.add((path.stem, run.isoformat(), step))
        except (OSError, RuntimeError) as exc:
            log.warning("%s: cannot verify archived fields (%s)", path, exc)
    return keys


def done_keys(root: Path, days: list[datetime], grid: Grid | None = None) -> set[FieldKey]:
    """Compare provenance with NetCDF coordinates and the persisted field payloads."""
    keys = set()
    for day in days:
        keys.update(verified_keys(root, provenance_records(root, day), grid))
    return keys
