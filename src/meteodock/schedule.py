"""Which ICON-D2 runs fall into the retry window."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .config import Config


@dataclass(frozen=True)
class Request:
    run: datetime
    param: str
    level: tuple[str, str] | None
    label: str
    step: int

    def key(self) -> tuple[str, str, int]:
        return self.label, self.run.isoformat(), self.step


def scheduled_fields(cfg: Config, runs):
    fields = [(param, level, param.label(level), cfg.steps_for(param))
              for param in cfg.params for level in param.level_keys()]
    for run in runs:
        for param, level, label, steps in fields:
            if param.daily_run_hour is not None and run.hour != param.daily_run_hour:
                continue
            for step in steps:
                yield Request(run, param.name, level, label, step), param, steps


def missing_status(cfg: Config, request: Request, now: datetime) -> str:
    age = now - request.run
    if age > timedelta(hours=cfg.window_hours):
        return "expired"
    if age >= timedelta(minutes=request.step, hours=cfg.publication_grace_hours):
        return "overdue"
    return "expected"


def model_runs(day: datetime):
    return (day + timedelta(hours=hour) for hour in range(0, 24, 3))


def runs_in_window(window_hours: int, now: datetime) -> list[datetime]:
    """3-hourly initialisation times from now - window_hours up to the latest started run."""
    last = now.replace(minute=0, second=0, microsecond=0)
    last -= timedelta(hours=last.hour % 3)
    first = now - timedelta(hours=window_hours)
    runs, r = [], last
    while r >= first:
        runs.append(r)
        r -= timedelta(hours=3)
    return sorted(runs)
