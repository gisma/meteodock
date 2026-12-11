"""Collect and publish native-grid RADOLAN rainfall observations."""

import io
import hashlib
import json
import logging
import re
import tarfile
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from netCDF4 import Dataset

from .locking import lock_archive
from .observations import DWD, MissingCoverage, atomic_bytes, cache_file, directory_files, stamps, window

log = logging.getLogger(__name__)
DAILY = {"rw": "/climate_environment/CDC/grids_germany/hourly/radolan/recent/asc/",
         "yw": "/climate_environment/CDC/grids_germany/5_minutes/radolan/recent/"}
RW_HDF = "/climate_environment/CDC/grids_germany/hourly/radolan/recent/hdf5/"
LEGACY_CRS = "+proj=stere +lat_0=90 +lat_ts=60 +lon_0=10 +R=6370040 +units=m +no_defs"
ODIM_CRS = ("+proj=stere +lat_0=90 +lat_ts=60 +lon_0=10 +a=6378137 +b=6356752.3142451802 "
            "+no_defs +x_0=543196.83521776402 +y_0=3622588.8619310018 +units=m")
GRIDS = {"radolan-900": (900, 900, -522962.2, -3759145.0, LEGACY_CRS),
         "radolan-odim-1100x1200": (1200, 1100, 0.0, 0.0, ODIM_CRS)}


def _stamp(value, pattern):
    return datetime.strptime(value, pattern).replace(tzinfo=timezone.utc)


def _name_end(name, product):
    odim = re.fullmatch(rf"raa01-{product}_10000-(\d{{10}})-dwd---bin(\.hdf5)?", name)
    ascii_rw = re.fullmatch(r"RW_(\d{8}-\d{4})\.asc", name) if product == "rw" else None
    if odim:
        value = _stamp(odim[1], "%y%m%d%H%M")
        return value + timedelta(minutes=5) if product == "yw" and not odim[2] else value
    if ascii_rw:
        return _stamp(ascii_rw[1], "%Y%m%d-%H%M")
    return None


def _binary_yw(data, end):
    # Native YW decoding follows the Burgwaldhydro radolan_yw reader.
    raw_header, marker, payload = data.partition(b"\x03")
    header = raw_header.decode("ascii")
    shape = re.search(r"GP\s*(\d+)x\s*(\d+)", header)
    precision = re.search(r"PR\s*E([+-]\d+)", header)
    interval = re.search(r"INT\s*(\d+)", header)
    if (not marker or not header.startswith("YW") or header[8:13] != "10000"
            or not shape or shape.groups() != ("900", "900") or not precision
            or not interval or interval[1] != "5" or len(payload) != 900 * 900 * 2):
        raise ValueError("unexpected binary YW format")
    start = _stamp(header[13:17] + header[2:8], "%m%y%d%H%M")
    if start + timedelta(minutes=5) != end:
        raise ValueError("YW header and filename timestamps disagree")
    words = np.frombuffer(payload, dtype="<u2").reshape(900, 900)[::-1]
    flags = (words >> 12).astype("u1")
    values = (words & 0x0FFF).astype("f4") * 10.0 ** int(precision[1])
    values[(words & 0xE000) != 0] = np.nan
    return "radolan-900", values, flags


def _ascii_rw(data):
    stream = io.BytesIO(data)
    header = dict(line.decode("ascii").lower().split() for line in (stream.readline() for _ in range(6)))
    if (int(header["ncols"]) != 900 or int(header["nrows"]) != 900 or float(header["cellsize"]) != 1000
            or abs(float(header["xllcorner"]) - (-523462.2)) > 1
            or abs(float(header["yllcorner"]) - (-4658645.0)) > 1):
        raise ValueError("unexpected RW ASCII grid")
    values = np.loadtxt(stream, dtype="f4")
    if values.shape != (900, 900):
        raise ValueError("unexpected RW ASCII dimensions")
    missing = (values == float(header["nodata_value"])) | ~np.isfinite(values)
    if np.any(values[~missing] < 0):
        raise ValueError("negative RW precipitation")
    values[missing] = np.nan
    return "radolan-900", values / 10, np.where(missing, 2, 0).astype("u1")


def _odim(data, product, end):
    with Dataset("radolan.h5", memory=data) as ds:
        where = ds.groups["where"]
        dataset = ds.groups["dataset1"]
        what = dataset.groups["what"]
        field = dataset.groups["data1"]
        encoding = field.groups["what"]
        start = _stamp(what.startdate + what.starttime, "%Y%m%d%H%M%S")
        stop = _stamp(what.enddate + what.endtime, "%Y%m%d%H%M%S")
        if (what.prodname != product.upper() or stop != end
                or stop - start != timedelta(minutes=60 if product == "rw" else 5)):
            raise ValueError("ODIM product or interval disagrees with filename")
        if (set(where.projdef.split()) != set(ODIM_CRS.split())
                or (where.ysize, where.xsize, where.xscale, where.yscale) != (1200, 1100, 1000, 1000)
                or not np.allclose([where.UL_lon, where.UL_lat, where.LR_lon, where.LR_lat],
                                   [1.46330151, 55.86208711, 16.58086935, 45.68460578], rtol=0, atol=1e-5)):
            raise ValueError("unsupported RADOLAN ODIM grid")
        var = field.variables["data"]
        var.set_auto_maskandscale(False)
        raw = var[:]
        quantity = "ACRR" if product == "rw" else "RATE"
        if raw.shape != (1200, 1100) or encoding.quantity != quantity:
            raise ValueError(f"expected ODIM {quantity} on the declared RADOLAN grid")
        missing = raw == encoding.nodata
        values = raw.astype("f4") * encoding.gain + encoding.offset
        values[raw == encoding.undetect] = 0
        values[missing] = np.nan
        if not np.all(np.isfinite(values[~missing]) & (values[~missing] >= 0)):
            raise ValueError("invalid ODIM precipitation encoding")
        if quantity == "RATE":
            values *= (stop - start).total_seconds() / 3600
        return "radolan-odim-1100x1200", values, np.where(missing, 2, 0).astype("u1")


def _decode(name, data, product, end):
    if name.endswith(".hdf5"):
        return _odim(data, product, end)
    return _ascii_rw(data) if product == "rw" else _binary_yw(data, end)


def _daily_date(name, product):
    match = re.fullmatch(rf"{product.upper()}-(?:hdf5-)?(\d{{6}}|\d{{8}})\.tar\.gz", name)
    return _stamp(match[1], "%y%m%d" if len(match[1]) == 6 else "%Y%m%d").date() if match else None


class Radar:
    def __init__(self, root, product):
        self.product = product
        self.root = Path(root) / "raw" / "dwd" / "radolan" / product
        self.interval = timedelta(minutes=60 if product == "rw" else 5)

    def describe(self):
        return {"kind": "gridded_observations", "provider": "DWD", "variable": "precipitation_depth",
                "selectors": ["start", "end"], "interval_minutes": int(self.interval.total_seconds() // 60),
                "interval_end_offset_minutes": 50 if self.product == "rw" else 0}

    def _time_window(self, selection):
        info = self.describe()
        return window(selection, info["interval_minutes"], info["interval_end_offset_minutes"])

    def _records(self, wanted):
        dates = {day.date() for end in wanted for day in (end, end - self.interval)}
        paths = sorted(self.root.glob("*.tar.gz"), key=lambda path: ("-hdf5-" in path.name, path.name))
        for path in paths:
            if not wanted or _daily_date(path.name, self.product) not in dates:
                continue
            try:
                with tarfile.open(path, "r|gz") as archive:
                    for member in archive:
                        name = Path(member.name).name
                        end = _name_end(name, self.product)
                        if end in wanted and member.isfile():
                            payload = archive.extractfile(member).read()
                            try:
                                decoded = _decode(name, payload, self.product, end)
                            except (OSError, RuntimeError, ValueError, AttributeError, KeyError) as exc:
                                log.warning("%s in %s: %s", name, path, exc)
                                continue
                            wanted.remove(end)
                            yield end, decoded, self._source(path, name, False)
                            if not wanted:
                                break
            except (OSError, tarfile.TarError, EOFError) as exc:
                log.warning("%s: %s", path, exc)
        for end in sorted(wanted):
            name = f"raa01-{self.product}_10000-{end:%y%m%d%H%M}-dwd---bin.hdf5"
            path = self.root / "live" / name
            if path.is_file():
                try:
                    decoded = _odim(path.read_bytes(), self.product, end)
                except (OSError, RuntimeError, ValueError, AttributeError, KeyError) as exc:
                    log.warning("%s: %s", path, exc)
                    continue
                wanted.remove(end)
                yield end, decoded, self._source(path, name, True)

    def _source(self, path, member, provisional):
        info = {"file": path.name, "member": member, "provisional": provisional}
        metadata = path.with_name(path.name + ".json")
        if metadata.is_file():
            info.update(json.loads(metadata.read_text(encoding="utf-8")))
        return info

    def refresh(self, selection, user_agent, cached_from=None):
        start, end = self._time_window(selection)
        wanted = set(stamps(start, end, self.interval))
        days = {day.date() for stamp in wanted for day in (stamp, stamp - self.interval)}
        with ExitStack() as stack:
            if not lock_archive(self.root, stack):
                raise BlockingIOError(f"RADOLAN {self.product} archive is busy")
            if cached_from is not None:
                count = self._import(Radar(cached_from, self.product).root, days, wanted)
                for _record in self._records(wanted):
                    pass
                return {"imported": count, "missing_intervals_utc": [t.isoformat() for t in sorted(wanted)]}
            downloads = 0
            directories = [DAILY[self.product]] + ([RW_HDF] if self.product == "rw" else [])
            for directory in directories:
                for name in directory_files(DWD + directory, user_agent):
                    if _daily_date(name, self.product) in days:
                        downloads += cache_file(DWD + directory + name, self.root / name, user_agent)
            # Validate coverage before fetching live gaps, including partial daily packages.
            for _record in self._records(wanted):
                pass
            if wanted:
                directory = f"/weather/radar/radolan/{self.product}/"
                for name in directory_files(DWD + directory, user_agent):
                    if name.endswith(".hdf5") and _name_end(name, self.product) in wanted:
                        downloads += cache_file(DWD + directory + name, self.root / "live" / name, user_agent,
                                                replace=True)
                for _record in self._records(wanted):
                    pass
        return {"downloaded": downloads, "missing_intervals_utc": [t.isoformat() for t in sorted(wanted)]}

    def _import(self, source, days, wanted):
        selected = [(path, self.root / path.name) for path in source.glob("*.tar.gz")
                    if _daily_date(path.name, self.product) in days]
        selected.extend((path, self.root / "live" / path.name) for path in (source / "live").glob("*.hdf5")
                        if _name_end(path.name, self.product) in wanted)
        count = 0
        for path, target in selected:
            if not target.is_file() or not target.stat().st_size:
                payload = path.read_bytes()
                provenance = {"origin": "imported_archive", "sha256": hashlib.sha256(payload).hexdigest()}
                metadata = path.with_name(path.name + ".json")
                if metadata.is_file():
                    record = json.loads(metadata.read_text(encoding="utf-8"))
                    if record.get("sha256") == provenance["sha256"]:
                        provenance.update({key: record[key] for key in ("url", "retrieved_utc") if key in record})
                atomic_bytes(target.with_name(target.name + ".json"), json.dumps(provenance).encode("utf-8"))
                atomic_bytes(target, payload)
                count += 1
        return count

    def write(self, selection, staging):
        start, end = self._time_window(selection)
        dates = stamps(start, end, self.interval)
        positions = dict(zip(dates, range(len(dates))))
        wanted, files, outputs, samples = set(dates), {}, {}, []
        with ExitStack() as stack:
            if not lock_archive(self.root, stack, shared=True):
                raise BlockingIOError(f"RADOLAN {self.product} archive is busy")
            for stamp, (grid, data, flags), provenance in self._records(wanted):
                if grid not in outputs:
                    files[grid] = grid + ".nc"
                    ds = stack.enter_context(Dataset(staging / files[grid], "w"))
                    _init_output(ds, grid, dates, self.interval)
                    outputs[grid] = ds
                position = positions[stamp]
                ds = outputs[grid]
                ds["precipitation_depth"][position] = data
                ds["radar_flags"][position] = flags
                samples.append({"interval_start_utc": (stamp - self.interval).isoformat(),
                                "interval_end_utc": stamp.isoformat(), "file_role": grid,
                                "time_index": position, "provenance": provenance})
        if wanted:
            raise MissingCoverage(
                f"missing {len(wanted)} RADOLAN {self.product} intervals, first ending {min(wanted).isoformat()}")
        return {"kind": "gridded_observations", "format": "netcdf", "units": "mm", "files": files,
                "samples": sorted(samples, key=lambda row: row["time_index"])}


def _init_output(ds, grid, dates, interval):
    height, width, left, top, proj = GRIDS[grid]
    ds.projection = proj
    for name, size in (("time", len(dates)), ("y", height), ("x", width), ("bounds", 2)):
        ds.createDimension(name, size)
    x = ds.createVariable("x", "f8", ("x",))
    y = ds.createVariable("y", "f8", ("y",))
    x.units = y.units = "m"
    x[:], y[:] = left + 1000 * np.arange(width), top - 1000 * np.arange(height)
    time = ds.createVariable("time", "f8", ("time",))
    time.units = "seconds since 1970-01-01 00:00:00 UTC"
    time.bounds = "time_bounds"
    time[:] = [stamp.timestamp() for stamp in dates]
    ds.createVariable("time_bounds", "f8", ("time", "bounds"))[:] = [
        [(stamp - interval).timestamp(), stamp.timestamp()] for stamp in dates]
    shape = ("time", "y", "x")
    depth = ds.createVariable("precipitation_depth", "f4", shape, zlib=True,
                              chunksizes=(1, 200, 200), fill_value=np.float32(np.nan))
    depth.units = "mm"
    ds.createVariable("radar_flags", "u1", shape, zlib=True, chunksizes=(1, 200, 200))
