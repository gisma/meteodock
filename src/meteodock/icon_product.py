"""Publish verified ICON-D2 fields through the weather catalog."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from shutil import copyfile

import numpy as np
from netCDF4 import Dataset

from . import grid, schema, store
from .locking import lock_archive

PRODUCT = "dwd.icon-d2"
SELECTORS = ("field", "run", "lead_minutes")


def _selection(selection: Mapping[str, str]) -> tuple[str, datetime, list[int]]:
    if set(selection) != set(SELECTORS):
        raise ValueError(f"{PRODUCT} requires {', '.join(SELECTORS)} selectors")
    label = selection["field"]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", label):
        raise ValueError(f"invalid field label {label!r}")
    stamp = selection["run"]
    run = datetime.fromisoformat(stamp[:-1] + "+00:00" if stamp.endswith("Z") else stamp)
    if run.tzinfo is None:
        raise ValueError("run must include a time zone")
    run = run.astimezone(timezone.utc)
    if run.hour % 3 or run.minute or run.second or run.microsecond:
        raise ValueError("run must be an ICON-D2 initialization at 00, 03, ..., 21 UTC")
    leads = [int(value) for value in selection["lead_minutes"].split(",")]
    if min(leads) < 0 or len(leads) != len(set(leads)):
        raise ValueError("lead_minutes must contain distinct non-negative integers")
    return label, run, sorted(leads)


class IconD2:
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()

    def _lock(self, stack: ExitStack) -> None:
        if not lock_archive(self.root, stack, shared=True):
            raise BlockingIOError(f"archive is busy, retry the request: {self.root}")

    def describe(self) -> dict:
        with ExitStack() as stack:
            self._lock(stack)
            selected = grid.load(self.root)
            identity = schema.grid_identity(selected)
            path = self.root / schema.SCHEMA_FILE
            if path.exists():
                document = json.loads(path.read_text(encoding="utf-8"))
                if (not isinstance(document, dict) or document.get("version") != schema.SCHEMA_VERSION
                        or document.get("grid") != identity
                        or not isinstance(document.get("fields"), dict)):
                    raise schema.SchemaMismatch(path, "invalid schema or grid selection")
                fields = document["fields"]
            else:
                fields = schema.legacy_fields(self.root, selected)
        return {"kind": "gridded_forecast", "provider": "DWD", "model": "ICON-D2",
                "selectors": list(SELECTORS), "grid": identity, "fields": fields}

    def write(self, selection: Mapping[str, str], staging: Path) -> dict:
        if staging.resolve().is_relative_to(self.root):
            raise ValueError("export destination must be outside the source archive")
        label, run, leads = _selection(selection)
        keys = [(label, run.isoformat(), lead) for lead in leads]
        with ExitStack() as stack:
            self._lock(stack)
            selected = grid.load(self.root)
            entries = store.provenance_entries(self.root, run)
            claims = {key: entries[key].get("values_sha256") for key in keys if key in entries}
            verified = store.verified_keys(self.root, claims, selected)
            missing = [lead for key, lead in zip(keys, leads) if key not in verified]
            if missing:
                raise ValueError(f"missing or unverified {label} leads for {run.isoformat()}: {missing}")
            path = store.day_file(self.root, label, run)
            with Dataset(path) as source:
                variable = schema.field_variable(source, label)
                run_times = np.asarray(source["run_time"][:])
                row = int(np.flatnonzero(run_times == (run - store.EPOCH).total_seconds() / 3600)[0])
                stored_steps = schema.step_coordinate(source).tolist()
                columns = [stored_steps.index(lead) for lead in leads]
                kind, units = variable.kind, getattr(variable, "units", "")
                daily_hour = getattr(source, "daily_run_hour", None)
                attribution = getattr(source, "attribution", "")
                licence = getattr(source, "licence", "")
                _write_fields(staging / "data.nc", label, run, leads, selected, variable[row, columns, :],
                              units, kind)
                grid_file = self.root / grid.GRID_FILE
                copyfile(grid_file, staging / "grid.nc")
        samples = []
        for key in keys:
            record = entries[key]
            lead = key[2]
            item = {"lead_minutes": lead, "valid_time_utc": (run + timedelta(minutes=lead)).isoformat(),
                    "verification": "payload_sha256" if claims[key] else "legacy_finite_values",
                    "provenance": record}
            if stored_steps == [0]:
                # The collector stores archive applicability separately from the model timestamp.
                start, end = store.validity(run, daily_hour)
                item["valid_time_bounds_utc"] = [start.isoformat(), end.isoformat()]
            elif lead and kind in ("accum_since_start", "mean_since_start"):
                item["valid_time_bounds_utc"] = [run.isoformat(), item["valid_time_utc"]]
            samples.append(item)
        return {"kind": "gridded_forecast", "format": "netcdf", "field": label, "units": units,
                "field_kind": kind, "forecast_reference_time_utc": run.isoformat(),
                "attribution": attribution, "licence": licence,
                "grid": schema.grid_identity(selected), "samples": samples,
                "files": {"data": "data.nc", "grid": "grid.nc"}}


def _write_fields(path: Path, label: str, run: datetime, leads: list[int], selected: grid.Grid,
                  values: np.ndarray, units: str, kind: str) -> None:
    with Dataset(path, "w") as target:
        target.forecast_reference_time_utc = run.isoformat()
        target.uuidOfHGrid = selected.uuid
        target.createDimension("step", len(leads))
        target.createDimension("cell", selected.cell_index.size)
        step = target.createVariable("step", "i4", ("step",))
        step.standard_name = "forecast_period"
        step.units = "minutes"
        step[:] = leads
        valid = target.createVariable("valid_time", "f8", ("step",))
        valid.standard_name = "time"
        valid.units = "seconds since 1970-01-01 00:00:00 UTC"
        valid[:] = [(run - store.EPOCH).total_seconds() + 60 * lead for lead in leads]
        target.createVariable("cell_index", "i4", ("cell",))[:] = selected.cell_index
        field = target.createVariable(label, "f4", ("step", "cell"), zlib=True,
                                      fill_value=np.float32(np.nan))
        field.units = units
        field.kind = kind
        field[:] = values
