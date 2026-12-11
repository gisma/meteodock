"""DWD open-data v1 feed: URL construction, directory listings, downloads."""
from __future__ import annotations

import hashlib
import http.client
import logging
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone

log = logging.getLogger(__name__)


class NotAvailable(Exception):
    """The file does not exist (yet or any more) on the server (HTTP 404)."""


class DownloadError(RuntimeError):
    """The request failed permanently or exhausted its retries."""


def run_token(run: datetime) -> str:
    # Run directories carry an encoded colon, e.g. 2026-10-18T18%3A00
    return run.strftime("%Y-%m-%dT%H") + "%3A00"


def step_token(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    return f"PT{h:03d}H{m:02d}M"


def field_url(base: str, param: str, run: datetime, step_min: int, level=None) -> str:
    path = f"{base}/p/{param}"
    if level is not None:
        path += f"/lvt1/{level[0]}/lv1/{level[1]}"
    return f"{path}/r/{run_token(run)}/s/{step_token(step_min)}.grib2"


@dataclass
class Download:
    url: str
    content: bytes
    sha256: str
    last_modified: str | None
    retrieved_utc: str


def fetch(url: str, user_agent: str, timeout: int = 60, retries: int = 3) -> Download:
    req = urllib.request.Request(url, headers={"User-Agent": user_agent})
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                lm = r.headers.get("Last-Modified")
            return Download(url, data, hashlib.sha256(data).hexdigest(), lm,
                            datetime.now(timezone.utc).isoformat(timespec="seconds"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise NotAvailable(url) from None
            if e.code not in (408, 429) and not 500 <= e.code < 600:
                raise DownloadError(f"{url}: HTTP {e.code}") from e
            problem = f"HTTP {e.code}"
        except (OSError, http.client.HTTPException) as e:
            problem = str(e)
        if attempt == retries:
            raise DownloadError(f"{url}: download failed after {attempt} attempts ({problem})")
        delay = min(5 * 2 ** (attempt - 1), 30)
        wait = delay + random.uniform(0, delay / 5)
        log.warning("%s: %s (attempt %d/%d, retry in %.1f s)", url, problem, attempt, retries, wait)
        time.sleep(wait)
    raise ValueError("retries must be at least one")


def list_dir(url: str, user_agent: str, timeout: int = 60) -> list[str]:
    """Names of the subdirectories in an HTML directory listing ([] if the directory is absent)."""
    try:
        dl = fetch(url.rstrip("/") + "/", user_agent, timeout)
    except NotAvailable:
        return []
    html = dl.content.decode("utf-8", "replace")
    names = set()
    for href in re.findall(r'href="([^"]+)/"', html):
        name = urllib.parse.unquote(href.rstrip("/").split("/")[-1])
        if name and name not in (".", ".."):
            names.add(name)
    return sorted(names)


def parse_run(name: str) -> datetime | None:
    """Parse a run directory name like 2026-10-18T18:00."""
    try:
        return datetime.strptime(name[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def published_leads(base: str, param: str, run: datetime, user_agent: str,
                    timeout: int) -> set[int]:
    url = f"{base}/p/{param}/r/{run_token(run)}/s/"
    try:
        listing = fetch(url, user_agent, timeout).content
    except NotAvailable:
        return set()
    return {60 * int(hours) + int(minutes) for hours, minutes in
            re.findall(rb'href="PT(\d{3})H([0-5]\d)M\.grib2"', listing)}
