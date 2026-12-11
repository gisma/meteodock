"""Cell selection on the native ICON-D2 grid from the CLAT/CLON fields."""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
from netCDF4 import Dataset

from .config import Area, Config
from .feed import NotAvailable, fetch, field_url
from .grib import decode
from .schema import SCHEMA_FILE, SchemaMismatch, coordinate

log = logging.getLogger(__name__)
GRID_FILE = "grid.nc"
OPTIONAL_INVARIANTS = ("HSURF", "FR_LAND")


@dataclass
class Grid:
    cell_index: np.ndarray  # indices into the full native grid
    uuid: str
    n_total: int


def _to_degrees(a: np.ndarray, units: str | None) -> np.ndarray:
    if (units and "rad" in units.lower()) or np.nanmax(np.abs(a)) <= np.pi + 1e-6:
        return np.degrees(a)
    return a


def _polygon_mask(x: np.ndarray, y: np.ndarray, area: Area) -> np.ndarray:
    inside = np.zeros(x.size, dtype=bool)
    near = np.zeros(x.size, dtype=bool)
    for (x1, y1), (x2, y2) in zip(area.polygon, area.polygon[1:] + area.polygon[:1]):
        dx, dy = x2 - x1, y2 - y1
        length_squared = dx * dx + dy * dy
        if not length_squared:
            continue
        if dy:
            inside ^= ((y1 > y) != (y2 > y)) & (x < x1 + (y - y1) * dx / dy)
        fraction = np.clip(((x - x1) * dx + (y - y1) * dy) / length_squared, 0, 1)
        distance_squared = (x - (x1 + fraction * dx)) ** 2 + (y - (y1 + fraction * dy)) ** 2
        near |= distance_squared <= max(area.buffer_deg, 1e-10) ** 2
    return inside | near


def _selection(clon: np.ndarray, clat: np.ndarray, area: Area) -> np.ndarray:
    b = area.buffer_deg
    mask = ((clon >= area.west - b) & (clon <= area.east + b)
            & (clat >= area.south - b) & (clat <= area.north + b))
    idx = np.flatnonzero(mask)
    if area.polygon:
        idx = idx[_polygon_mask(clon[idx], clat[idx], area)]
    return idx.astype(np.int32)


def _outside_model(clon: np.ndarray, clat: np.ndarray, area: Area) -> bool:
    # Compare bounds with the approximate convex footprint of the native grid.
    finite = np.isfinite(clon) & np.isfinite(clat)
    x, y = clon[finite], clat[finite]
    points = np.asarray(area.polygon or ((area.west, area.south), (area.east, area.south),
                                        (area.west, area.north), (area.east, area.north)))
    for angle in np.linspace(0, 2 * np.pi, 36, endpoint=False):
        dx, dy = np.cos(angle), np.sin(angle)
        padding = area.buffer_deg if area.polygon else area.buffer_deg * (abs(dx) + abs(dy))
        if (points[:, 0] * dx + points[:, 1] * dy).max() + padding > (x * dx + y * dy).max() + 0.02:
            return True
    return False


def existing(cfg: Config) -> Grid | None:
    if (cfg.root / GRID_FILE).exists():
        return load(cfg.root, cfg.area)
    if ((cfg.root / SCHEMA_FILE).exists()
            or any((cfg.root / "data").glob("*/*/*/*.nc"))
            or any((cfg.root / "provenance").glob("*.jsonl"))):
        raise SchemaMismatch(cfg.root, "grid.nc is missing from an existing archive")
    return None


def build(cfg: Config, run: datetime) -> Grid:
    previous = existing(cfg)
    if previous is not None:
        return previous
    fields, prov = {}, []
    for name in ("CLAT", "CLON") + OPTIONAL_INVARIANTS:
        url = field_url(cfg.base_url, name, run, 0)
        try:
            dl = fetch(url, cfg.user_agent, cfg.timeout_s)
        except NotAvailable:
            if name in OPTIONAL_INVARIANTS:
                log.warning("%s not available, skipped", name)
                continue
            raise
        vals, meta = decode(dl.content)
        fields[name] = (vals, meta)
        prov.append({"param": name, "url": url, "sha256": dl.sha256,
                     "last_modified": dl.last_modified, "retrieved_utc": dl.retrieved_utc,
                     "uuidOfHGrid": meta["uuidOfHGrid"], "units": meta["units"]})
    uuids = {m["uuidOfHGrid"] for _, m in fields.values()}
    if len(uuids) != 1 or not all(uuids):
        raise RuntimeError(f"invariant fields have missing or different grid UUIDs: {uuids}")
    if len({vals.size for vals, _ in fields.values()}) != 1:
        raise RuntimeError("invariant fields have different grid sizes")
    clat = _to_degrees(fields["CLAT"][0].astype(np.float64), fields["CLAT"][1]["units"])
    clon = _to_degrees(fields["CLON"][0].astype(np.float64), fields["CLON"][1]["units"])
    a = cfg.area
    idx = _selection(clon, clat, a)
    if idx.size == 0:
        raise RuntimeError("no grid cell inside the configured area")
    if _outside_model(clon, clat, a):
        log.warning("part of the configured area lies outside the estimated ICON-D2 grid footprint")
    cfg.root.mkdir(parents=True, exist_ok=True)
    path = cfg.root / GRID_FILE
    tmp = path.with_suffix(".nc.tmp")
    with Dataset(tmp, "w") as ds:
        ds.createDimension("cell", idx.size)
        v = ds.createVariable("cell_index", "i4", ("cell",))
        v.long_name = "index of the cell in the full native ICON-D2 grid (0-based)"
        v[:] = idx
        for name, (vals, meta) in fields.items():
            out = {"CLAT": clat, "CLON": clon}.get(name, vals)
            v = ds.createVariable(name.lower(), "f8" if name in ("CLAT", "CLON") else "f4",
                                  ("cell",), zlib=True)
            v.units = "degrees" if name in ("CLAT", "CLON") else (meta["units"] or "")
            v[:] = out[idx]
        ds.uuidOfHGrid = uuids.pop()
        ds.n_cells_full_grid = int(clat.size)
        ds.area = json.dumps(asdict(a))
        ds.source_run = run.isoformat()
        ds.provenance = json.dumps(prov)
        ds.attribution = cfg.attribution
        ds.licence = cfg.licence
    tmp.replace(path)
    log.info("grid written: %s (%d of %d cells)", path, idx.size, clat.size)
    return load(cfg.root)


def load(root: Path, area: Area | None = None) -> Grid:
    path = Path(root) / GRID_FILE
    if not path.exists():
        raise FileNotFoundError(f"{path} missing - run 'meteodock init-grid' first")
    with Dataset(path) as ds:
        if area is not None:
            try:
                stored = json.loads(ds.area)
            except (AttributeError, json.JSONDecodeError) as exc:
                raise SchemaMismatch(path, "missing or invalid stored area") from exc
            if not isinstance(stored, dict):
                raise SchemaMismatch(path, "invalid stored area")
            configured = json.loads(json.dumps(asdict(area)))
            for key, value in configured.items():
                previous = stored.get(key, []) if key == "polygon" else stored.get(key)
                if key != "provenance" and previous != value:
                    raise SchemaMismatch(path, f"configured [area].{key} differs from the stored area")
        cells = coordinate(ds, "cell_index", "cell")
        n_total = int(ds.n_cells_full_grid)
        if (cells.size == 0 or cells.dtype.kind not in "iu" or cells[0] < 0
                or cells[-1] >= n_total or np.any(cells[1:] <= cells[:-1])):
            raise SchemaMismatch(path, "invalid cell_index selection")
        return Grid(cells.astype(np.int64), str(ds.uuidOfHGrid), n_total)
