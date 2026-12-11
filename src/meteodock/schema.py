"""The grid and field layouts shared by all days of an archive."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from netCDF4 import Dataset

from .config import ANALYSIS_PARAMS

if TYPE_CHECKING:
    from .config import Config
    from .grid import Grid

SCHEMA_FILE = "schema.json"
SCHEMA_VERSION = 1
FIELD_DIMENSIONS = ("run", "step", "cell")


class SchemaMismatch(RuntimeError):
    def __init__(self, path: Path | str, detail: str):
        super().__init__(f"{path}: {detail}. Restore the matching configuration and files "
                         "or use a new [archive] root for a different area or schema.")


def check_cells(ds: Dataset, uuid: str | None, cell_index: np.ndarray) -> None:
    if getattr(ds, "uuidOfHGrid", None) != uuid:
        raise SchemaMismatch(ds.filepath(), "grid UUID differs")
    if not np.array_equal(coordinate(ds, "cell_index", "cell"), cell_index):
        raise SchemaMismatch(ds.filepath(), "cell_index differs")


def coordinate(ds: Dataset, name: str, dimension: str) -> np.ndarray:
    var = ds.variables.get(name)
    if var is None or var.dimensions != (dimension,):
        raise SchemaMismatch(ds.filepath(), f"missing or invalid {name} coordinate")
    values = var[:]
    if np.ma.is_masked(values):
        raise SchemaMismatch(ds.filepath(), f"missing values in {name} coordinate")
    return np.asarray(values)


def field_variable(ds: Dataset, label: str):
    var = ds.variables.get(label)
    if var is None or var.dimensions != FIELD_DIMENSIONS or var.dtype != np.dtype("float32"):
        raise SchemaMismatch(ds.filepath(), f"missing or invalid {label} variable")
    return var


def step_coordinate(ds: Dataset) -> np.ndarray:
    values = coordinate(ds, "step", "step")
    if getattr(ds["step"], "units", None) != "minutes":
        raise SchemaMismatch(ds.filepath(), "step coordinate must be in minutes")
    return values


@dataclass
class ArchiveSchema:
    path: Path
    document: dict

    def _save(self) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(self.path)

    def establish_units(self, label: str, units: str) -> None:
        field = self.document["fields"][label]
        previous = field["units"]
        if previous and units != previous:
            raise SchemaMismatch(self.path, f"{label} units differ (stored {previous!r}, received {units!r})")
        if units and not previous:
            field["units"] = units
            self._save()


def legacy_fields(root: Path, grid: Grid) -> dict:
    fields = {}
    for path in sorted((root / "data").glob("*/*/*/*.nc")):
        label = path.stem
        with Dataset(path) as ds:
            check_cells(ds, grid.uuid, grid.cell_index)
            var = field_variable(ds, label)
            steps = step_coordinate(ds).tolist()
            kind = getattr(var, "kind", None)
            units = getattr(var, "units", "")
            daily_hour = getattr(ds, "daily_run_hour", None)
            if daily_hour is not None:
                daily_hour = int(daily_hour)
        field = fields.setdefault(label, {"steps": steps, "kind": kind, "units": units,
                                          "daily_run_hour": daily_hour})
        if (field["steps"] != steps or field["kind"] != kind
                or field["daily_run_hour"] != daily_hour):
            raise SchemaMismatch(path, f"{label} layout differs across existing days")
        if units and field["units"] and units != field["units"]:
            raise SchemaMismatch(path, f"{label} units differ across existing days")
        if units:
            field["units"] = units
    return fields


def _unused_label(root: Path, label: str) -> bool:
    if any((root / "data").glob(f"*/*/*/{label}.nc")):
        return False
    quoted = json.dumps(label).encode("utf-8")
    for path in (root / "provenance").glob("*.jsonl"):
        with path.open("rb") as f:
            if any(quoted in line for line in f):
                return False
    return True


def grid_identity(grid: Grid) -> dict:
    return {
        "uuid": grid.uuid,
        "n_cells_full_grid": grid.n_total,
        "cell_index_sha256": hashlib.sha256(grid.cell_index.astype("<i8").tobytes()).hexdigest(),
    }


def prepare(cfg: Config, grid: Grid) -> ArchiveSchema:
    path = cfg.root / SCHEMA_FILE
    selection = grid_identity(grid)
    lead_hours = list(cfg.lead_hours)
    exists = path.exists()
    if exists:
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise SchemaMismatch(path, "invalid archive schema JSON") from exc
        if not isinstance(document, dict) or document.get("version") != SCHEMA_VERSION:
            raise SchemaMismatch(path, "unsupported archive schema version")
        if document.get("grid") != selection:
            raise SchemaMismatch(path, "grid or selected cells differ from grid.nc")
        if document.get("lead_hours") != lead_hours:
            raise SchemaMismatch(path, "configured lead_hours differ")
    else:
        document = {
            "version": SCHEMA_VERSION,
            "grid": selection,
            "lead_hours": lead_hours,
            "fields": legacy_fields(cfg.root, grid),
        }
    fields = document["fields"]
    previous_count = len(fields)
    migrated = False
    for param in cfg.params:
        steps = cfg.steps_for(param)
        for level in param.level_keys():
            label = param.label(level)
            field = fields.setdefault(label, {"steps": steps, "kind": param.kind, "units": "",
                                              "daily_run_hour": param.daily_run_hour})
            # Earlier versions registered forecast leads for these analysis-only fields.
            if (param.name in ANALYSIS_PARAMS and steps == [0] and 0 not in field["steps"]
                    and field["kind"] == param.kind and not field["units"]
                    and _unused_label(cfg.root, label)):
                field.update(steps=steps, daily_run_hour=param.daily_run_hour)
                migrated = True
            if (field["steps"] != steps or field["kind"] != param.kind
                    or field.get("daily_run_hour") != param.daily_run_hour):
                raise SchemaMismatch(path, f"{label} configured steps, kind or daily run differ")
    schema = ArchiveSchema(path, document)
    if not exists or migrated or len(fields) != previous_count:
        schema._save()
    return schema
