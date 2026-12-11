"""Compute operational status from the scheduled fields and the verified archive."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import TYPE_CHECKING

from . import store
from .config import Config
from .schedule import missing_status, model_runs, runs_in_window, scheduled_fields

if TYPE_CHECKING:
    from .grid import Grid


def _last_complete(cfg: Config, grid: Grid | None, now: datetime,
                   verified: set[store.FieldKey], verified_days: set[datetime]) -> datetime | None:
    for day in store.provenance_days(cfg.root):
        if day > now:
            continue
        by_run = defaultdict(set)
        runs = [run for run in model_runs(day) if run <= now]
        for request, _, _ in scheduled_fields(cfg, runs):
            by_run[request.run].add(request.key())
        if day in verified_days:
            candidates = [(run, keys) for run, keys in by_run.items() if keys <= verified]
        else:
            # Only open NetCDF files for runs whose provenance lists every scheduled field.
            records = store.provenance_records(cfg.root, day)
            candidates = [(run, keys) for run, keys in by_run.items() if keys <= records.keys()]
            if candidates:
                claimed = {key: records[key] for _, keys in candidates for key in keys}
                confirmed = store.verified_keys(cfg.root, claimed, grid)
                candidates = [(run, keys) for run, keys in candidates if keys <= confirmed]
        if candidates:
            return max(run for run, _ in candidates)
    return None


def summary(cfg: Config, grid: Grid | None, now: datetime,
            verified: set[store.FieldKey], verified_days: set[datetime]) -> str:
    runs = runs_in_window(cfg.window_hours, now)
    window_days = {run.replace(hour=0) for run in runs}
    extra_days = window_days - verified_days
    if extra_days:
        verified = verified | store.done_keys(cfg.root, sorted(extra_days), grid)
        verified_days = verified_days | extra_days
    latest = _last_complete(cfg, grid, now, verified, verified_days)
    overdue = sum(request.key() not in verified and missing_status(cfg, request, now) == "overdue"
                  for request, _, _ in scheduled_fields(cfg, runs))
    last = latest.strftime("%Y-%m-%d %H:%M UTC") if latest is not None else "none"
    return f"last complete model run {last}, overdue fields {overdue}"
