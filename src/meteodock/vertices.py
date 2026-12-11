"""Add triangle vertices of the selected cells to grid.nc from the ICON grid file.

The grid file is located through the MPI-M grid catalogue (or given explicitly),
checked against the archive grid (cell count, UUID if present, cell centres) and
read once; it is not kept in the archive.
"""
from __future__ import annotations

import bz2
import json
import logging
import re
import tempfile
from urllib.parse import urljoin
from pathlib import Path

import numpy as np
from netCDF4 import Dataset

from .config import Config
from .feed import fetch
from .grid import GRID_FILE

log = logging.getLogger(__name__)
CATALOGUE = "http://icon-downloads.mpimet.mpg.de/dwd_grids.xml"
# CLAT/CLON from the DWD feed are GRIB-packed (about 16 bits over the domain,
# i.e. a few 1e-4 deg); a wrong cell order would show differences of the order
# of the cell spacing (about 0.02 deg). 2e-3 deg (about 200 m) separates both.
MAX_CENTRE_DIFF_DEG = 2e-3


def find_in_catalogue(xml: str, number: int) -> list[str]:
    """URLs of grid files for a grid number (excluding boundary-frame grids)."""
    pattern = rf'[^\s"<>]*icon_grid_{number:04d}_R\d+B\d+_[A-Z]+\.nc(?:\.bz2)?'
    urls = sorted(set(re.findall(pattern, xml)))
    return [u for u in urls if "_lbc" not in u]


def _norm_uuid(u) -> str:
    return re.sub(r"[^0-9a-f]", "", str(u).lower())


def add_vertices(cfg: Config, url: str | None = None, path: str | None = None,
                 catalogue: str = CATALOGUE) -> None:
    grid_path = cfg.root / GRID_FILE
    with Dataset(grid_path) as g:
        idx = np.asarray(g["cell_index"][:], dtype=np.int64)
        clat_a = np.asarray(g["clat"][:], dtype=np.float64)
        clon_a = np.asarray(g["clon"][:], dtype=np.float64)
        uuid_a = str(g.uuidOfHGrid)
        n_total = int(g.n_cells_full_grid)
    prov = {"catalogue": None, "url": url, "path": path}
    with tempfile.TemporaryDirectory() as tmp:
        if path is None:
            if url is None:
                xml = fetch(catalogue, cfg.user_agent, cfg.timeout_s).content.decode("utf-8", "replace")
                cands = find_in_catalogue(xml, 47)
                if len(cands) != 1:
                    raise RuntimeError(f"grid 47 in {catalogue}: {cands or 'not found'}; "
                                       "pass --url explicitly")
                url = cands[0]
                prov["catalogue"] = catalogue
            url = urljoin(catalogue, url)  # catalogue entries can be relative paths
            dl = fetch(url, cfg.user_agent, max(cfg.timeout_s, 600))
            data = bz2.decompress(dl.content) if url.endswith(".bz2") else dl.content
            local = Path(tmp) / "grid.nc"
            local.write_bytes(data)
            prov.update(url=url, sha256=dl.sha256, bytes=len(dl.content),
                        last_modified=dl.last_modified, retrieved_utc=dl.retrieved_utc)
        else:
            # local copy, e.g. fetched with 'wget -c' on a slow line; --url records its source
            import hashlib
            import os
            from datetime import datetime, timezone
            raw = Path(path).read_bytes()
            prov.update(sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw),
                        file_mtime_utc=datetime.fromtimestamp(os.path.getmtime(path), timezone.utc)
                        .isoformat(timespec="seconds"))
            if path.endswith(".bz2"):
                local = Path(tmp) / "grid.nc"
                local.write_bytes(bz2.decompress(raw))
            else:
                local = Path(path)
        with Dataset(local) as f:
            uuid_f = getattr(f, "uuidOfHGrid", None)
            prov["uuidOfHGrid_file"] = uuid_f
            prov["number_of_grid_used"] = getattr(f, "number_of_grid_used", None)
            if uuid_f is not None and _norm_uuid(uuid_f) != _norm_uuid(uuid_a):
                raise RuntimeError(f"grid UUID {uuid_f} differs from archive {uuid_a}")
            if uuid_f is None:
                log.warning("grid file has no uuidOfHGrid; relying on the cell-centre check")
            # the cell grid is identified by its variables, not by its position in the file
            clat = np.degrees(np.asarray(f["clat"][:], dtype=np.float64))
            clon = np.degrees(np.asarray(f["clon"][:], dtype=np.float64))
            if clat.size != n_total:
                raise RuntimeError(f"grid file has {clat.size} cells, archive {n_total}")
            diff = max(np.abs(clat[idx] - clat_a).max(),
                       np.abs(((clon[idx] - clon_a + 180) % 360) - 180).max())
            if diff > MAX_CENTRE_DIFF_DEG:
                raise RuntimeError(f"cell centres differ by up to {diff:.2e} deg")
            voc = np.asarray(f["vertex_of_cell"][:], dtype=np.int64)
            if voc.shape[0] != 3:
                voc = voc.T
            voc = voc[:, idx] - 1  # Fortran 1-based -> 0-based
            vlat = np.degrees(np.asarray(f["vlat"][:], dtype=np.float64))[voc].T
            vlon = np.degrees(np.asarray(f["vlon"][:], dtype=np.float64))[voc].T
            area = (np.asarray(f["cell_area"][:], dtype=np.float64)[idx]
                    if "cell_area" in f.variables else None)
            area_units = f["cell_area"].units if area is not None and "units" in f["cell_area"].ncattrs() else ""
    prov["max_centre_diff_deg"] = float(diff)
    with Dataset(grid_path, "a") as g:
        if "nv" not in g.dimensions:
            g.createDimension("nv", 3)
        for name, arr in (("vlat", vlat), ("vlon", vlon)):
            v = g[name] if name in g.variables else g.createVariable(name, "f8", ("cell", "nv"), zlib=True)
            v.units = "degrees"
            v.long_name = "triangle vertex " + ("latitude" if name == "vlat" else "longitude")
            v[:] = arr
        if area is not None:
            v = g["cell_area"] if "cell_area" in g.variables else g.createVariable("cell_area", "f8", ("cell",), zlib=True)
            v.units = area_units
            v[:] = area
        # netCDF attributes come back as numpy scalars
        g.vertices_provenance = json.dumps(prov, default=lambda o: o.item() if hasattr(o, "item") else str(o))
    log.info("vertices added to %s (max centre difference %.2e deg)", grid_path, diff)
