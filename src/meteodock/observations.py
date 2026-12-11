"""Shared helpers for archived DWD observations."""

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import unquote

from . import feed

DWD = "https://opendata.dwd.de"


class MissingCoverage(ValueError):
    """The archive has insufficient observations for the request."""


def utc(stamp):
    value = datetime.fromisoformat(stamp[:-1] + "+00:00" if stamp.endswith("Z") else stamp)
    if value.tzinfo is None:
        raise ValueError("specify an explicit time zone")
    value = value.astimezone(timezone.utc)
    if value.second or value.microsecond:
        raise ValueError("times must align to a whole minute")
    return value


def window(select, minutes, offset=0):
    if set(select) != {"start", "end"}:
        raise ValueError("specify start and end selectors")
    start, end = utc(select["start"]), utc(select["end"])
    if start >= end or any((stamp.minute - offset) % minutes for stamp in (start, end)):
        raise ValueError(f"specify an increasing window aligned to {minutes} minutes with offset {offset}")
    return start, end


def stamps(start, end, interval):
    return [start + interval * index for index in range(1, (end - start) // interval + 1)]


def atomic_bytes(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        pending = Path(handle.name)
        try:
            handle.write(content)
            handle.close()
            pending.chmod(0o644)
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


def directory_files(url, user_agent):
    listing = feed.fetch(url, user_agent).content.decode("utf-8", "replace")
    names = (unquote(name) for name in re.findall(r'href="([^"/?]+)"', listing))
    return sorted({name for name in names if Path(name).name == name and name not in (".", "..")})


def cache_file(url, target, user_agent, *, replace=False):
    if not replace and target.is_file() and target.stat().st_size:
        return False
    result = feed.fetch(url, user_agent)
    if not result.content:
        raise ValueError(f"empty DWD response for {url}")
    metadata = {"url": result.url, "sha256": result.sha256, "retrieved_utc": result.retrieved_utc}
    atomic_bytes(target.with_name(target.name + ".json"), json.dumps(metadata).encode("utf-8"))
    atomic_bytes(target, result.content)
    return True
