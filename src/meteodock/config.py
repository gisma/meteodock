"""Configuration: read and validate the TOML file."""
from __future__ import annotations

import sys
from dataclasses import dataclass
from math import isfinite
from pathlib import Path

KINDS = {"instant", "accum_since_start", "mean_since_start", "max_since_last_output",
         "min_since_last_output"}
ANALYSIS_PARAMS = {"LAI", "PLCOV", "ROOTDP"}


@dataclass(frozen=True)
class Param:
    name: str
    kind: str
    step_minutes: int = 60
    levels: tuple[tuple[str, str], ...] = ()  # (lvt1, lv1) pairs; empty = single level
    lead_hours: tuple[int, ...] | None = None
    daily_run_hour: int | None = None

    def level_keys(self):
        return [None] if not self.levels else list(self.levels)

    def label(self, level) -> str:
        return self.name if level is None else f"{self.name}_lvt{level[0]}_lv{level[1]}"


@dataclass(frozen=True)
class Area:
    west: float
    east: float
    south: float
    north: float
    buffer_deg: float
    provenance: str
    polygon: tuple[tuple[float, float], ...] = ()


@dataclass(frozen=True)
class Forecast:
    area: Area
    retry_hours: int = 24
    stale_hours: int = 7
    workers: int = 8
    public: bool = False
    keep_complete_runs: int = 2


@dataclass(frozen=True)
class Config:
    base_url: str
    attribution: str
    licence: str
    user_agent: str
    timeout_s: int
    root: Path
    window_hours: int
    lead_hours: tuple[int, ...]
    area: Area
    params: tuple[Param, ...]
    publication_grace_hours: float = 2
    forecast: Forecast | None = None

    def steps_for(self, p: Param) -> list[int]:
        """Lead times in minutes that are archived for one parameter."""
        if p.daily_run_hour is not None:
            return [0]
        hours = p.lead_hours or ((0,) if p.name in ANALYSIS_PARAMS else self.lead_hours)
        if p.step_minutes == 60:
            return [h * 60 for h in hours]
        steps = []
        for hour in hours:
            if hour == 0:
                steps.append(0)
            else:
                steps.extend(range((hour - 1) * 60 + p.step_minutes, hour * 60 + 1, p.step_minutes))
        return steps


def _read(path: str | Path) -> dict:
    if sys.version_info >= (3, 11):
        import tomllib
    else:  # pragma: no cover
        import tomli as tomllib
    with open(path, "rb") as f:
        return tomllib.load(f)


def _lead_hours(values) -> tuple[int, ...]:
    hours = tuple(values)
    if not hours or any(type(h) is not int or h < 0 for h in hours) or len(set(hours)) != len(hours):
        raise ValueError("lead_hours must contain distinct non-negative integers")
    return hours


def _param(p: dict) -> Param:
    name, kind = p["name"], p["kind"]
    if kind not in KINDS:
        raise ValueError(f"{name}: unknown kind {kind!r}, allowed {sorted(KINDS)}")
    step = int(p.get("step_minutes", 60))
    if step <= 0 or 60 % step:
        raise ValueError(f"{name}: step_minutes must divide 60")
    daily_hour = p.get("daily_run_hour")
    hours = p.get("lead_hours")
    if daily_hour is not None:
        if type(daily_hour) is not int or daily_hour not in range(0, 24, 3):
            raise ValueError(f"{name}: daily_run_hour must be 00, 03, ..., 21 UTC")
        if hours is not None and hours != [0]:
            raise ValueError(f"{name}: a daily field must use lead_hours = [0]")
        hours = [0]
    levels = tuple((str(a), str(b)) for a, b in p.get("levels", []))
    return Param(name, kind, step, levels, _lead_hours(hours) if hours is not None else None, daily_hour)


def _area(raw: dict) -> Area:
    buffer_deg = float(raw.get("buffer_deg", 0))
    if not isfinite(buffer_deg) or buffer_deg < 0:
        raise ValueError("area: buffer_deg must be finite and non-negative")
    polygon = tuple((float(x), float(y)) for x, y in raw.get("polygon", []))
    if polygon:
        if any(key in raw for key in ("west", "east", "south", "north")):
            raise ValueError("area: use a polygon or a rectangle")
        if polygon[0] == polygon[-1]:
            polygon = polygon[:-1]
        if len(set(polygon)) < 3 or any(not (-180 <= x <= 180 and -90 <= y <= 90) for x, y in polygon):
            raise ValueError("area: polygon needs at least three distinct longitude/latitude pairs")
        x, y = zip(*polygon)
        west, east, south, north = min(x), max(x), min(y), max(y)
    else:
        west, east, south, north = (float(raw[key]) for key in ("west", "east", "south", "north"))
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError("area: invalid longitude or latitude bounds")
    return Area(west, east, south, north, buffer_deg, raw.get("provenance", ""), polygon)


def _config(src: dict, arc: dict, area: dict, params: list[dict]) -> Config:
    grace = float(arc.get("publication_grace_hours", 2))
    if not isfinite(grace) or grace < 0:
        raise ValueError("archive: publication_grace_hours must be finite and non-negative")
    parsed = tuple(_param(p) for p in params)
    labels = [p.label(level) for p in parsed for level in p.level_keys()]
    if len(set(labels)) != len(labels):
        raise ValueError("archive: duplicate field labels")
    forecast = arc.get("forecast")
    if forecast is not None:
        enabled = forecast.get("enabled", True)
        if type(enabled) is not bool:
            raise ValueError("forecast: enabled must be true or false")
        if not enabled:
            forecast = None
    if forecast is not None:
        retry = forecast.get("retry_hours", 24)
        stale = forecast.get("stale_hours", 7)
        workers = forecast.get("workers", 8)
        public = forecast.get("public", False)
        keep = forecast.get("keep_complete_runs", 2)
        if (type(retry) is not int or retry < 3 or type(stale) is not int or not 3 <= stale < 48
                or type(workers) is not int or not 1 <= workers <= 16):
            raise ValueError("forecast: require retry_hours >= 3, 3 <= stale_hours < 48 and 1 <= workers <= 16")
        if type(public) is not bool:
            raise ValueError("forecast: public must be true or false")
        if type(keep) is not int or keep < 2:
            raise ValueError("forecast: keep_complete_runs must be at least 2")
        forecast = Forecast(_area(forecast["area"]), retry, stale, workers, public, keep)
    return Config(
        base_url=src["base_url"].rstrip("/"),
        attribution=src.get("attribution", ""),
        licence=src.get("licence", ""),
        user_agent=src.get("user_agent", "meteodock/0.1"),
        timeout_s=int(src.get("timeout_s", 60)),
        root=Path(arc["root"]).expanduser(),
        window_hours=int(arc.get("window_hours", 27)),
        lead_hours=_lead_hours(arc.get("lead_hours", [1, 2, 3])),
        area=_area(area),
        params=parsed,
        publication_grace_hours=grace,
        forecast=forecast,
    )


def load_profiles(path: str | Path) -> dict[str, Config]:
    raw = _read(path)
    src, arc = raw["source"], raw["archive"]
    params = raw.get("param", [])
    if "areas" not in raw:
        return {"default": _config(src, arc | {"forecast": raw.get("forecast")}, raw["area"], params)}
    if "forecast" in raw and raw["forecast"].get("enabled", True):
        raise ValueError("forecast: configure the section on the named area that supplies grid.nc")

    shared = {p["name"]: p for p in params}
    if len(shared) != len(params):
        raise ValueError("duplicate shared parameter names")
    profiles = {}
    roots = set()
    for name, profile in raw["areas"].items():
        if "root" not in profile:
            raise ValueError(f"areas.{name}: root is required")
        available = shared.copy()
        for override in profile.get("param", []):
            key = override["name"]
            available[key] = available.get(key, {}) | override
        names = profile.get("parameters", list(available))
        for key in names:
            if key not in available:
                raise ValueError(f"areas.{name}: unknown parameter {key!r}")
        cfg = _config(src, arc | profile, profile, [available[key] for key in names])
        root = cfg.root.resolve()
        if root in roots:
            raise ValueError(f"areas.{name}: archive root must be unique ({root})")
        roots.add(root)
        profiles[name] = cfg
    if not profiles:
        raise ValueError("at least one area profile is required")
    return profiles


def load(path: str | Path) -> Config:
    profiles = load_profiles(path)
    if len(profiles) != 1:
        raise ValueError("configuration contains multiple area profiles")
    return next(iter(profiles.values()))
