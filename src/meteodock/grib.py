"""Decode one GRIB2 message (native ICON grid) with ecCodes."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import numpy as np

try:
    import eccodes
except ImportError:  # pragma: no cover
    eccodes = None

META_KEYS = ("shortName", "name", "units", "uuidOfHGrid", "numberOfGridUsed",
             "numberOfGridInReference", "numberOfDataPoints", "dataDate", "dataTime",
             "stepRange", "stepType", "typeOfLevel", "level", "packingType")
PROVENANCE_KEYS = ("shortName", "dwdShortName", "units", "dataDate", "dataTime",
                   "stepRange", "stepType", "startStepSeconds", "endStepSeconds", "packingError", "typeOfLevel", "level",
                   "firstFixedSurface", "secondFixedSurface", "packingType", "uuidOfHGrid")

# These ecCodes names remain abbreviated even with the DWD concepts preferred.
ALIASES = {"GRAU_GSP": "tgrp", "SNOW_CON": "csfwe", "SNOW_GSP": "lsfwe",
           "TOT_PREC": "tp", "Z0": "fsr"}

SURFACE_FIELDS = frozenset("""
    ALB_RAD ALHFL_S APAB_S ASHFL_S ASOB_S ASWDIFD_S ASWDIFU_S ASWDIR_S ATHB_S CLCT
    FRESHSNW GRAU_GSP H_SNOW LAI PLCOV PS RAIN_CON RAIN_GSP RHO_SNOW ROOTDP SNOWC
    SNOW_CON SNOW_GSP TOT_PREC TQV T_G T_SNOW W_SNOW Z0
""".split())
FIXED_LEVELS = {
    **dict.fromkeys(("T_2M", "TD_2M", "RELHUM_2M", "TMAX_2M", "TMIN_2M"), ((103, "2"),)),
    **dict.fromkeys(("U_10M", "V_10M", "VMAX_10M"), ((103, "10"),)),
    "PMSL": ((101, None),),
    "CAPE_ML": ((192, None),),
    "CLCH": ((100, "0"), (100, "40000")),
    "CLCL": ((100, "80000"), (1, None)),
    "CLCM": ((100, "40000"), (100, "80000")),
    "RUNOFF_G": ((106, "0.1"), (106, "1")),
    "RUNOFF_S": ((106, "0"), (106, "0.1")),
}


class DecodeError(RuntimeError):
    """The response could not be decoded as one GRIB2 field."""


class FieldMismatch(ValueError):
    """The decoded GRIB2 field is different from the one requested."""


def _key(handle, name, key_type=str):
    try:
        if not eccodes.codes_is_missing(handle, name):
            return eccodes.codes_get(handle, name, ktype=key_type)
    except eccodes.GribInternalError:
        return None


def _surface(handle, position):
    type_code = _key(handle, f"typeOf{position}FixedSurface", int)
    scale = _key(handle, f"scaleFactorOf{position}FixedSurface", int)
    value = _key(handle, f"scaledValueOf{position}FixedSurface", int)
    level = str(Decimal(value).scaleb(-scale)) if scale is not None and value is not None else None
    return type_code, level


def decode(buf: bytes):
    """Return (values float32 with NaN for missing, metadata dict) of one message."""
    if eccodes is None:
        raise RuntimeError("python package 'eccodes' is not installed")
    if (len(buf) < 20 or not buf.startswith(b"GRIB") or buf[7] != 2 or not buf.endswith(b"7777")
            or int.from_bytes(buf[8:16], "big") != len(buf)):
        raise DecodeError("expected exactly one complete GRIB2 message")
    handle = None
    try:
        handle = eccodes.codes_new_from_message(buf)
        meta = {k: _key(handle, k) for k in META_KEYS}
        meta["firstFixedSurface"] = _surface(handle, "First")
        meta["secondFixedSurface"] = _surface(handle, "Second")
        # Capture the default units and range first. The DWD names identify feed products.
        eccodes.codes_set(handle, "preferLocalConcepts", 1)
        meta["dwdShortName"] = _key(handle, "shortName")
        meta["packingError"] = _key(handle, "packingError", float)
        eccodes.codes_set(handle, "stepUnits", "s")
        meta["startStepSeconds"] = _key(handle, "startStep", int)
        meta["endStepSeconds"] = _key(handle, "endStep", int)
        vals = np.asarray(eccodes.codes_get_values(handle), dtype=np.float32)
        if eccodes.codes_get(handle, "bitmapPresent"):
            bitmap = eccodes.codes_get_array(handle, "bitmap", int)
            if bitmap.shape != vals.shape:
                raise DecodeError("bitmap and values have different lengths")
            vals[bitmap == 0] = np.nan
    except eccodes.GribInternalError as exc:
        raise DecodeError(str(exc)) from exc
    finally:
        if handle is not None:
            eccodes.codes_release(handle)
    return vals, meta


def validate_field(meta: dict, size: int, param: str, run: datetime, step_min: int,
                   level: tuple[str, str] | None = None, *,
                   grid_uuid: str | None = None, grid_size: int | None = None) -> None:
    short_name = meta.get("dwdShortName") or meta.get("shortName")
    if not short_name or short_name.casefold() not in {param.casefold(), ALIASES.get(param)}:
        raise FieldMismatch(f"expected parameter {param}, received GRIB short name {short_name!r}")
    date, time = meta.get("dataDate"), meta.get("dataTime")
    if str(date) != run.strftime("%Y%m%d") or str(time).zfill(4) != run.strftime("%H%M"):
        raise FieldMismatch(f"expected run {run.isoformat()}, received {date} {time} UTC")
    seconds = meta.get("endStepSeconds")
    if seconds != step_min * 60:
        raise FieldMismatch(f"expected lead {step_min} min, received {seconds} s")
    if grid_uuid is not None and (meta.get("uuidOfHGrid") != grid_uuid or size != grid_size):
        raise FieldMismatch(f"grid mismatch: expected {grid_uuid} with {grid_size} cells, "
                            f"received {meta.get('uuidOfHGrid')} with {size}. "
                            "Initialize a new [archive] root if the model grid changed.")

    actual = (meta.get("firstFixedSurface"), meta.get("secondFixedSurface"))
    if level is not None:
        expected = ((int(level[0]), level[1]),)
    elif param in SURFACE_FIELDS:
        expected = ((1, None),)
    else:
        expected = FIXED_LEVELS.get(param, ())
    for surface, (code, value) in zip(actual, expected):
        if surface is None or surface[0] != code:
            raise FieldMismatch(f"expected fixed surface type {code}, received {surface}")
        if value is not None and (surface[1] is None or Decimal(surface[1]) != Decimal(value)):
            raise FieldMismatch(f"expected fixed surface type {code} at {value}, received {surface}")
    if level is None and len(expected) == 1 and actual[1] is not None and actual[1][0] not in (None, 255):
        raise FieldMismatch(f"expected a single fixed surface, received {actual}")
