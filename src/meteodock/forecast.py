"""Collect and publish complete, single-run ICON-D2 precipitation forecasts."""
from __future__ import annotations

import hashlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from shutil import copyfile, rmtree
from tempfile import NamedTemporaryFile, TemporaryDirectory
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

import numpy as np
from netCDF4 import Dataset

from . import feed, grid, schema
from .catalog import Catalog, _file
from .config import Config
from .grib import PROVENANCE_KEYS, DecodeError, FieldMismatch, decode, validate_field
from .icon_product import _write_fields
from .locking import lock_archive
from .observations import atomic_bytes
from .schedule import runs_in_window

log = logging.getLogger(__name__)
PRODUCT = "dwd.icon-d2-forecast"
FIELD = "TOT_PREC"
LEADS = tuple(range(0, 48 * 60 + 1, 15))
RAIN_UNITS = {"kg m**-2", "kg m-2", "mm"}
ATTRIBUTION = "Datenbasis: Deutscher Wetterdienst, ICON-D2 Open Data"
TERMS = "https://www.dwd.de/copyright"
PAYLOADS = {"data": "data.nc", "grid": "grid.nc"}


def _token(run: datetime) -> str:
    return run.strftime("%Y%m%dT%H%MZ")


def _run(value: str) -> datetime:
    run = datetime.fromisoformat(value.removesuffix("Z") + "+00:00" if value.endswith("Z") else value)
    if run.tzinfo is None:
        raise ValueError("forecast run must include a time zone")
    run = run.astimezone(timezone.utc)
    if run.hour % 3 or run.minute or run.second or run.microsecond:
        raise ValueError("forecast run must be an ICON-D2 initialization at 00, 03, ..., 21 UTC")
    return run


def _snapshot(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _crop(cfg: Config, root: Path) -> grid.Grid:
    area = cfg.forecast.area
    path = root / grid.GRID_FILE
    with Dataset(cfg.root / grid.GRID_FILE) as source:
        x = schema.coordinate(source, "clon", "cell")
        y = schema.coordinate(source, "clat", "cell")
        original = schema.coordinate(source, "cell_index", "cell")
        rows = grid._selection(x, y, area)
        if not rows.size:
            raise ValueError("forecast area has no cells in the short-lead grid")
        if not all(name in source.variables and source[name].dimensions == ("cell", "nv")
                   and source[name].shape[1] == 3 and np.isfinite(source[name][rows]).all()
                   and not np.ma.is_masked(source[name][rows]) for name in ("vlon", "vlat")):
            raise ValueError("forecast requires native triangle vertices in the short-lead grid")
        if path.exists():
            selected = grid.load(root, area)
            if (selected.uuid != source.uuidOfHGrid or selected.n_total != source.n_cells_full_grid
                    or not np.array_equal(selected.cell_index, original[rows])):
                raise schema.SchemaMismatch(path, "forecast grid differs from the configured parent grid")
            return selected
        root.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with Dataset(tmp, "w") as target:
            for name, dimension in source.dimensions.items():
                target.createDimension(name, rows.size if name == "cell" else len(dimension))
            target.setncatts({name: source.getncattr(name) for name in source.ncattrs()})
            target.area = json.dumps(asdict(area))
            for name, var in source.variables.items():
                attrs = {key: var.getncattr(key) for key in var.ncattrs() if key != "_FillValue"}
                out = target.createVariable(name, var.datatype, var.dimensions,
                                            fill_value=getattr(var, "_FillValue", None))
                out.setncatts(attrs)
                out[:] = var[rows] if var.dimensions and var.dimensions[0] == "cell" else var[:]
        tmp.replace(path)
    return grid.load(root, area)


def _retrieve(cfg: Config, selected: grid.Grid, run: datetime, lead: int):
    url = feed.field_url(cfg.base_url, FIELD, run, lead)
    dl = feed.fetch(url, cfg.user_agent, cfg.timeout_s)
    values, meta = decode(dl.content)
    validate_field(meta, values.size, FIELD, run, lead, grid_uuid=selected.uuid, grid_size=selected.n_total)
    values = values[selected.cell_index]
    error = meta.get("packingError")
    if (meta["units"] not in RAIN_UNITS or meta["stepType"] != "accum"
            or meta.get("startStepSeconds") != 0 or error is None or not np.isfinite(error) or error < 0
            or not np.isfinite(values).all() or (values < 0).any()):
        raise FieldMismatch("TOT_PREC must be finite, non-negative and accumulated since model start")
    record = {"run": run.isoformat(), "step_minutes": lead, "url": dl.url, "sha256": dl.sha256,
              "bytes": len(dl.content), "last_modified": dl.last_modified, "retrieved_utc": dl.retrieved_utc,
              "grib": {k: meta.get(k) for k in PROVENANCE_KEYS}}
    return values, record


def _read_slot(path: Path, size: int, run: datetime, lead: int):
    try:
        with np.load(path, allow_pickle=False) as slot:
            values = slot["values"]
            record = json.loads(slot["record"].item())
        if (values.shape == (size,) and values.dtype == np.dtype("float32")
                and np.isfinite(values).all() and (values >= 0).all()
                and record["run"] == run.isoformat() and record["step_minutes"] == lead):
            return values, record
    except (OSError, EOFError, ValueError, KeyError, BadZipFile) as exc:
        if path.exists():
            log.warning("cannot reuse %s: %s", path, exc)
    return None


def _write_slot(path: Path, slot) -> None:
    with BytesIO() as data:
        np.savez(data, values=slot[0], record=json.dumps(slot[1]))
        atomic_bytes(path, data.getvalue())


class _CompleteRun:
    def __init__(self, selected, root, run, slots):
        self.selected, self.root, self.run, self.slots = selected, root, run, slots

    def write(self, selection, staging):
        records = [self.slots[lead][1] for lead in LEADS]
        units = records[0]["grib"]["units"]
        if any(record["grib"]["units"] != units for record in records):
            raise ValueError("TOT_PREC units differ within the run")
        values = np.stack([self.slots[lead][0] for lead in LEADS])
        errors = np.asarray([record["grib"]["packingError"] for record in records])[:, None]
        if np.any(values[0] > errors[0]):
            raise ValueError("TOT_PREC at model initialization is not zero")
        diff = np.diff(values, axis=0)
        tolerance = errors[1:] + errors[:-1] + np.finfo(values.dtype).eps * np.maximum(values[1:], values[:-1])
        if np.any(diff < -tolerance):
            raise ValueError(f"TOT_PREC decreases beyond GRIB packing tolerance ({float(diff.min()):.6g} mm)")
        clipped = int(np.count_nonzero(diff < 0))
        data = staging / "data.nc"
        _write_fields(data, FIELD, self.run, list(LEADS), self.selected, values, units, "accum_since_start")
        samples = []
        with Dataset(data, "a") as ds:
            ds.createDimension("interval", len(diff))
            ds.createDimension("bounds", 2)
            bounds = ds.createVariable("interval_time_bounds", "f8", ("interval", "bounds"))
            bounds.units = ds["valid_time"].units
            times = ds["valid_time"][:]
            bounds[:] = np.column_stack((times[:-1], times[1:]))
            interval = ds.createVariable("interval_time", "f8", ("interval",))
            interval.standard_name, interval.units, interval.bounds = "time", bounds.units, bounds.name
            interval[:] = times[1:]
            depth = ds.createVariable("precipitation_depth", "f4", ("interval", "cell"), zlib=True)
            depth.units = "mm"
            depth.cell_methods = "interval_time: sum"
            depth[:] = np.maximum(diff, 0)
        copyfile(self.root / grid.GRID_FILE, staging / "grid.nc")
        for lead, record in zip(LEADS, records):
            samples.append({"lead_minutes": lead,
                            "valid_time_utc": (self.run + timedelta(minutes=lead)).isoformat(),
                            "provenance": record})
        return {"kind": "gridded_forecast", "format": "netcdf", "field": FIELD, "units": units,
                "field_kind": "accum_since_start", "forecast_reference_time_utc": self.run.isoformat(),
                "valid_until_utc": (self.run + timedelta(hours=48)).isoformat(),
                "provider": "DWD", "model": "ICON-D2", "attribution": ATTRIBUTION,
                "licence": "GeoNutzV", "licence_url": TERMS,
                "processing": "Spatial subset of the native grid; precipitation depth derived from TOT_PREC.",
                "grid": schema.grid_identity(self.selected),
                "completeness": {"state": "complete", "required_leads": len(LEADS), "verified_leads": len(LEADS),
                                 "step_minutes": 15, "horizon_hours": 48},
                "precipitation_depth": {"units": "mm", "method": "same_run_adjacent_leads",
                                        "negative_values_clipped_within_packing_error": clipped},
                "samples": samples, "files": {"data": "data.nc", "grid": "grid.nc"}}


def _zip_path(root: Path, run: datetime) -> Path:
    return root / "runs" / f"{_token(run)}.zip"


def _complete_entry() -> dict:
    return {"state": "complete", "verified_leads": len(LEADS), "missing_lead_minutes": []}


def _collect_run(cfg, root, selected, run, available=None):
    target = _zip_path(root, run)
    if target.is_file():
        try:
            _read_zip(target, run)
        except (OSError, ValueError, KeyError) as exc:
            log.warning("rechecking forecast %s after ZIP verification failed: %s", run.isoformat(), exc)
        else:
            return _complete_entry()
    legacy = root / "runs" / _token(run)
    if legacy.is_dir():
        _pack_zip(legacy, target, run)
        rmtree(legacy)
        return _complete_entry()
    partial = root / "partial" / _token(run)
    partial.mkdir(parents=True, exist_ok=True)
    slots = {}
    for lead in LEADS:
        slot = _read_slot(partial / f"{lead}.npz", selected.cell_index.size, run, lead)
        if slot is not None:
            slots[lead] = slot
    if available is None:
        available = feed.published_leads(cfg.base_url, FIELD, run, cfg.user_agent, cfg.timeout_s)
    pending = sorted(set(LEADS).intersection(available).difference(slots))
    errors = 0

    def receive(lead):
        try:
            return _retrieve(cfg, selected, run, lead)
        except feed.NotAvailable:
            return None
        except (feed.DownloadError, DecodeError, FieldMismatch) as exc:
            return exc

    workers = cfg.forecast.workers
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for index in range(0, len(pending), 2 * workers):
            batch = pending[index:index + 2 * workers]
            for lead, slot in zip(batch, pool.map(receive, batch)):
                if isinstance(slot, Exception):
                    errors += 1
                    log.warning("ICON-D2 forecast %s +%d min: %s", run.isoformat(), lead, slot)
                elif slot is not None:
                    _write_slot(partial / f"{lead}.npz", slot)
                    slots[lead] = slot
    missing = sorted(set(LEADS).difference(slots))
    if missing:
        return {"state": "incomplete" if slots or available else "missing", "verified_leads": len(slots),
                "missing_lead_minutes": missing, "errors": errors}

    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".forecast-", dir=target.parent) as temp:
        bundle = Path(temp) / "bundle"
        writer = _CompleteRun(selected, root, run, slots)
        Catalog({PRODUCT: writer}).export(PRODUCT, {}, bundle)
        _pack_zip(bundle, target, run)
    log.info("complete ICON-D2 forecast %s published (%d leads): %s", run.isoformat(), len(LEADS), target)
    return _complete_entry()


def _save_report(root: Path, report: dict) -> None:
    atomic_bytes(root / "status.json", (json.dumps(report, indent=2) + "\n").encode())


def _retain(root: Path, report: dict, now: datetime) -> None:
    runs = report["runs"]
    retained = []
    retired = []
    staging = []
    for stamp, entry in sorted(runs.items(), reverse=True):
        run = _run(stamp)
        target = _zip_path(root, run)
        if entry["state"] == "complete":
            legacy = root / "runs" / _token(run)
            try:
                try:
                    _read_zip(target, run)
                except (OSError, ValueError, KeyError):
                    if not legacy.is_dir():
                        raise
                    _pack_zip(legacy, target, run)
            except (OSError, ValueError, KeyError) as exc:
                entry.update(state="error", error=str(exc))
                continue
            if legacy.is_dir():
                rmtree(legacy)
            if len(retained) < report["keep_complete_runs"]:
                retained.append(stamp)
            else:
                entry.update(state="retired")
        if entry["state"] == "retired":
            retired.append(target)
        if entry["state"] in {"complete", "retired"} or now - run > timedelta(hours=report["retry_hours"]):
            partial = root / "partial" / _token(run)
            if partial.is_dir():
                staging.append(partial)
    _save_report(root, report)
    for path in retired:
        path.unlink(missing_ok=True)
    for path in staging:
        rmtree(path)


def collect(cfg: Config, now: datetime | None = None) -> int:
    if cfg.forecast is None:
        raise ValueError("configure [forecast] first")
    root = cfg.root / "forecast"
    with ExitStack() as stack:
        if not lock_archive(root, stack):
            log.info("another forecast collection is active: %s", root)
            return 0
        selected = _crop(cfg, root)
        latest = now or datetime.now(timezone.utc)
        policy = cfg.forecast
        runs = runs_in_window(policy.retry_hours, latest)
        path = root / "status.json"
        previous = _snapshot(path)
        tracked = previous.get("tracking_since_utc")
        availability = {}
        if not any(entry["state"] == "complete" for entry in previous.get("runs", {}).values()):
            names = feed.list_dir(f"{cfg.base_url}/p/{FIELD}/r", cfg.user_agent, cfg.timeout_s)
            advertised = sorted({feed.parse_run(name) for name in names}.intersection(runs), reverse=True)
            bootstrap = advertised[0] if advertised else runs[-1]
            for candidate in advertised:
                available = feed.published_leads(cfg.base_url, FIELD, candidate, cfg.user_agent, cfg.timeout_s)
                availability[candidate] = available
                if set(LEADS) <= available:
                    bootstrap = candidate
                    break
            tracked = min(_run(tracked), bootstrap).isoformat() if tracked else bootstrap.isoformat()
        report = {"product": PRODUCT, "checked_at_utc": latest.isoformat(), "tracking_since_utc": tracked,
                  "stale_hours": policy.stale_hours, "retry_hours": policy.retry_hours, "public": policy.public,
                  "keep_complete_runs": policy.keep_complete_runs,
                  "publication_grace_hours": cfg.publication_grace_hours,
                  "runs": previous.get("runs", {})}
        _save_report(root, report)
        failed = 0
        for run in reversed(runs):
            if run < _run(tracked):
                continue
            if report["runs"].get(run.isoformat(), {}).get("state") == "retired":
                continue
            try:
                entry = _collect_run(cfg, root, selected, run, availability.get(run))
            except (OSError, ValueError, RuntimeError) as exc:
                log.error("ICON-D2 forecast %s: %s", run.isoformat(), exc)
                entry = {"state": "error", "error": str(exc)}
            report["runs"][run.isoformat()] = entry
            failed += bool(entry["state"] == "error" or entry.get("errors"))
            _save_report(root, report)
        _retain(root, report, latest)
        return int(bool(failed))


def _validate_manifest(document: dict, run: datetime) -> None:
    if (document.get("product") != PRODUCT or document.get("schema_version") != 1
            or document.get("forecast_reference_time_utc") != run.isoformat()
            or document.get("completeness", {}).get("state") != "complete"
            or [sample["lead_minutes"] for sample in document.get("samples", [])] != list(LEADS)):
        raise ValueError(f"missing or invalid complete forecast bundle for {run.isoformat()}")


def _manifest(path: Path, run: datetime) -> dict:
    document = _snapshot(path / "manifest.json")
    _validate_manifest(document, run)
    for role, name in PAYLOADS.items():
        if _file(path, name) != document["files"].get(role):
            raise ValueError(f"forecast bundle payload failed verification for {run.isoformat()}: {name}")
    return document


def _read_zip(path: Path, run: datetime, staging: Path | None = None) -> dict:
    try:
        with ZipFile(path) as archive:
            names = archive.namelist()
            if sorted(names) != sorted(("manifest.json", *PAYLOADS.values())):
                raise ValueError(f"unexpected contents in forecast ZIP: {path.name}")
            manifest = json.loads(archive.read("manifest.json"))
            _validate_manifest(manifest, run)
            for role, name in PAYLOADS.items():
                payload = archive.read(name)
                check = {"path": name, "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
                if check != manifest["files"].get(role):
                    raise ValueError(f"forecast ZIP payload failed verification for {run.isoformat()}: {name}")
                if staging is not None:
                    (staging / name).write_bytes(payload)
    except BadZipFile as exc:
        raise ValueError(f"invalid forecast ZIP: {path.name}") from exc
    return manifest


def _pack_zip(bundle: Path, path: Path, run: datetime) -> None:
    _manifest(bundle, run)
    with NamedTemporaryFile(dir=path.parent, delete=False) as staged:
        pending = Path(staged.name)
    try:
        with ZipFile(pending, "w", compression=ZIP_DEFLATED) as archive:
            for name in ("manifest.json", *PAYLOADS.values()):
                archive.write(bundle / name, name)
        _read_zip(pending, run)
        pending.chmod(0o644)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


class IconForecast:
    def __init__(self, archive):
        self.root = Path(archive) / "forecast"

    def _read_run(self, run: datetime, staging: Path | None = None) -> dict:
        path = _zip_path(self.root, run)
        try:
            return _read_zip(path, run, staging)
        except FileNotFoundError:
            legacy = self.root / "runs" / _token(run)
            manifest = _manifest(legacy, run)
            if staging is not None:
                for name in PAYLOADS.values():
                    copyfile(legacy / name, staging / name)
            return manifest

    def status(self, now=None):
        now = now or datetime.now(timezone.utc)
        report = _snapshot(self.root / "status.json")
        runs = report.setdefault("runs", {})
        if report.get("tracking_since_utc"):
            tracking = _run(report["tracking_since_utc"])
            for run in runs_in_window(report["retry_hours"], now):
                if run >= tracking:
                    runs.setdefault(run.isoformat(), {"state": "missing", "verified_leads": 0,
                                                    "missing_lead_minutes": list(LEADS)})
        complete = []
        for stamp in sorted(runs, reverse=True):
            entry = runs[stamp]
            if entry["state"] == "complete" and _run(stamp) <= now:
                try:
                    self._read_run(_run(stamp))
                except (OSError, ValueError, KeyError) as exc:
                    entry.update(state="error", error=str(exc))
                else:
                    complete.append(stamp)
                    if len(complete) == 2:
                        break
        for stamp, entry in runs.items():
            age = now - _run(stamp)
            if entry["state"] not in {"complete", "retired"}:
                entry["overdue"] = age >= timedelta(hours=report["publication_grace_hours"])
                entry["retry_expired"] = age > timedelta(hours=report["retry_hours"])
        latest = complete[0] if complete else None
        report["latest_complete_run_utc"] = latest
        report["previous_complete_run_utc"] = complete[1] if len(complete) > 1 else None
        report["state"] = ("missing" if latest is None else
                           "stale" if now - _run(latest) >= timedelta(hours=report["stale_hours"]) else "ready")
        return report

    def describe(self):
        return {"kind": "gridded_forecast", "provider": "DWD", "model": "ICON-D2", "field": FIELD,
                "selectors": ["run"], "step_minutes": 15, "horizon_hours": 48, "status": self.status()}

    def write(self, selection, staging):
        if set(selection) != {"run"}:
            raise ValueError(f"{PRODUCT} requires run=latest or an explicit UTC model start")
        if selection["run"] == "latest":
            report = self.status()
            if report["state"] != "ready":
                raise ValueError(f"latest complete ICON-D2 forecast is {report['state']}")
            run = _run(report["latest_complete_run_utc"])
        else:
            run = _run(selection["run"])
        manifest = self._read_run(run, staging)
        manifest.pop("schema_version")
        manifest.pop("product")
        return {**manifest, "files": PAYLOADS}
