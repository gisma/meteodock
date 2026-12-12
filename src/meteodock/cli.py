"""Collect, verify and publish archived weather fields."""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import subprocess
from collections import Counter, defaultdict
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from . import __version__
from .config import Config, load_profiles
from .feed import DownloadError, NotAvailable, fetch, field_url, list_dir, parse_run
from .grib import PROVENANCE_KEYS, DecodeError, FieldMismatch, decode, validate_field
from .locking import lock_archive
from .schedule import missing_status, model_runs, runs_in_window, scheduled_fields

if TYPE_CHECKING:
    from .grid import Grid
    from .schema import ArchiveSchema
    from .store import FieldKey

log = logging.getLogger("meteodock")


def _latest_run(cfg: Config, param: str) -> datetime:
    runs = [r for r in (parse_run(n) for n in
                        list_dir(f"{cfg.base_url}/p/{param}/r", cfg.user_agent, cfg.timeout_s)) if r]
    if not runs:
        raise RuntimeError(f"no run directories found for {param}")
    return max(runs)


def cmd_check(cfg: Config, args) -> int:
    on_server = set(list_dir(f"{cfg.base_url}/p", cfg.user_agent, cfg.timeout_s))
    print(f"{len(on_server)} parameter directories at {cfg.base_url}/p/")
    ok = True
    for p in cfg.params:
        present = p.name in on_server
        ok &= present
        steps = ", ".join(str(step) for step in cfg.steps_for(p))
        daily = f", once daily at {p.daily_run_hour:02d} UTC" if p.daily_run_hour is not None else ""
        print(f"  {'ok     ' if present else 'MISSING'} {p.name} ({p.kind}, leads {steps} min{daily})")
        if present and p.levels:
            for lvt in list_dir(f"{cfg.base_url}/p/{p.name}/lvt1", cfg.user_agent):
                lvs = list_dir(f"{cfg.base_url}/p/{p.name}/lvt1/{lvt}/lv1", cfg.user_agent)
                print(f"           lvt1={lvt}: lv1={', '.join(lvs)}")
    for name in ("CLAT", "CLON", "HSURF", "FR_LAND"):
        print(f"  {'ok     ' if name in on_server else 'MISSING'} {name} (grid/invariant)")
    extra = sorted(on_server - {p.name for p in cfg.params} - {"CLAT", "CLON", "HSURF", "FR_LAND"})
    print(f"not configured ({len(extra)}): {', '.join(extra)}")
    run = _latest_run(cfg, "T_2M")
    url = field_url(cfg.base_url, "T_2M", run, 60)
    vals, meta = decode(fetch(url, cfg.user_agent, cfg.timeout_s).content)
    print(f"latest T_2M run {run:%Y-%m-%d %H} UTC; test decode of {url}:")
    import numpy as np
    n_nan = int(np.isnan(vals).sum())
    print(f"  {meta}\n  {vals.size} values, {n_nan} missing (bitmap), "
          f"min {float(np.nanmin(vals)):.2f}, max {float(np.nanmax(vals)):.2f}")
    return 0 if ok else 1


def cmd_levels(cfg: Config, args) -> int:
    for name in args.params:
        lvts = list_dir(f"{cfg.base_url}/p/{name}/lvt1", cfg.user_agent, cfg.timeout_s)
        if not lvts:
            print(f"{name}: single level")
        for lvt in lvts:
            lvs = list_dir(f"{cfg.base_url}/p/{name}/lvt1/{lvt}/lv1", cfg.user_agent, cfg.timeout_s)
            pairs = ", ".join(f'["{lvt}", "{lv}"]' for lv in lvs)
            print(f"{name}: levels = [{pairs}]")
    return 0


def cmd_init_grid(cfg: Config, args) -> int:
    from . import grid as gridmod
    g = gridmod.existing(cfg)
    if g is None:
        g = gridmod.build(cfg, _latest_run(cfg, "CLAT"))
    print(f"{g.cell_index.size} cells of {g.n_total} selected, grid {g.uuid}")
    return 0


def cmd_grid_vertices(cfg: Config, args) -> int:
    from . import grid as gridmod
    from .vertices import add_vertices
    gridmod.load(cfg.root, cfg.area)
    add_vertices(cfg, url=args.url, path=args.file)
    return 0


@dataclass
class _AreaRun:
    name: str
    cfg: Config
    grid: Grid
    schema: ArchiveSchema
    runs: list[datetime]
    verified_days: set[datetime]
    verified: set[FieldKey]
    new: int = 0
    pending: int = 0
    errors: int = 0
    blocked: bool = False


def _retrieve(areas: list[_AreaRun]) -> int:
    from . import store
    from .schema import SchemaMismatch

    source = areas[0].cfg
    directory = f"{source.base_url}/p"
    try:
        on_server = set(list_dir(directory, source.user_agent, source.timeout_s))
    except DownloadError as exc:
        log.error("cannot read the parameter directory: %s", exc)
        return 1
    if not on_server:
        log.error("no parameters found in %s/", directory)
        return 1
    requests = defaultdict(list)
    for area in areas:
        missing_params = {p.name for p in area.cfg.params} - on_server
        for param in sorted(missing_params):
            log.error("[%s] parameter %s not found in %s/", area.name, param, directory)
        area.errors += len(missing_params)
        for request, param, steps in scheduled_fields(area.cfg, area.runs):
            if request.param in on_server and request.key() not in area.verified:
                requests[request].append((area, param, steps))

    for request in sorted(requests, key=lambda item: item.run):
        targets = [(area, param, steps) for area, param, steps in requests[request] if not area.blocked]
        if not targets:
            continue
        run, step, label = request.run, request.step, request.label
        url = field_url(source.base_url, request.param, run, step, request.level)
        try:
            dl = fetch(url, source.user_agent, source.timeout_s)
            vals, meta = decode(dl.content)
        except NotAvailable:
            for area, _, _ in targets:
                area.pending += 1
            continue
        except (DownloadError, DecodeError) as exc:
            log.error("failed to retrieve %s for %s +%d min: %s", label, run.isoformat(), step, exc)
            for area, _, _ in targets:
                area.errors += 1
            continue

        for area, param, steps in targets:
            g = area.grid
            try:
                validate_field(meta, vals.size, request.param, run, step, request.level,
                               grid_uuid=g.uuid, grid_size=g.n_total)
                units = meta["units"] or ""
                area.schema.establish_units(label, units)
            except (FieldMismatch, SchemaMismatch) as exc:
                log.error("[%s] failed to archive %s for %s +%d min: %s",
                          area.name, label, run.isoformat(), step, exc)
                area.errors += 1
                continue
            attrs = {"source": source.base_url, "attribution": source.attribution, "licence": source.licence,
                     "uuidOfHGrid": g.uuid, "tool": f"meteodock {__version__}"}
            try:
                digest = store.write(store.day_file(area.cfg.root, label, run), label, param.kind, steps, run,
                                     step, vals[g.cell_index], g.cell_index, units, attrs,
                                     daily_run_hour=param.daily_run_hour)
                record = {
                    "label": label, "param": request.param, "level": request.level, "kind": param.kind,
                    "run": run.isoformat(), "step_minutes": step, "url": url,
                    "sha256": dl.sha256, "values_sha256": digest, "bytes": len(dl.content),
                    "last_modified": dl.last_modified, "retrieved_utc": dl.retrieved_utc,
                    "grib": {k: meta.get(k) for k in PROVENANCE_KEYS}, "tool": __version__}
                if steps == [0]:
                    start, end = store.validity(run, param.daily_run_hour)
                    record.update(valid_from_utc=start.isoformat(), valid_to_utc=end.isoformat())
                store.append_provenance(area.cfg.root, run, record)
            except SchemaMismatch as exc:
                log.error("[%s] %s", area.name, exc)
                area.errors += 1
                area.blocked = True
                continue
            except OSError as exc:
                log.error("[%s] could not save %s for %s +%d min: %s",
                          area.name, label, run.isoformat(), step, exc)
                area.errors += 1
                continue
            area.new += 1
            area.verified.add(request.key())
    for area in areas:
        log.info("[%s] runs %s .. %s: %d new, %d not (yet) available, %d errors", area.name,
                 area.runs[0].isoformat(), area.runs[-1].isoformat(), area.new, area.pending, area.errors)
    return int(any(area.errors for area in areas))


def cmd_run(profiles: dict[str, Config], args) -> int:
    from . import grid as gridmod, schema, status, store

    areas = []
    failed = False
    now = datetime.now(timezone.utc)
    with ExitStack() as stack:
        for name, cfg in profiles.items():
            try:
                if not lock_archive(cfg.root, stack):
                    log.info("[%s] another archive command is active, skipping", name)
                    continue
                g = gridmod.load(cfg.root, cfg.area)
                manifest = schema.prepare(cfg, g)
                runs = runs_in_window(cfg.window_hours, now)
                days = {run.replace(hour=0) for run in runs}
                verified = store.done_keys(cfg.root, sorted(days), g)
            except (OSError, schema.SchemaMismatch) as exc:
                log.error("[%s] %s", name, exc)
                failed = True
                continue
            areas.append(_AreaRun(name, cfg, g, manifest, runs, days, verified))
            if not runs:
                log.info("[%s] no model runs in the %d h window", name, cfg.window_hours)
        active = [area for area in areas if area.runs]
        result = _retrieve(active) if active else 0
        reported_at = datetime.now(timezone.utc)
        for area in areas:
            try:
                message = status.summary(area.cfg, area.grid, reported_at, area.verified, area.verified_days)
            except OSError as exc:
                log.error("[%s] cannot compute archive status (%s)", area.name, exc)
                failed = True
            else:
                log.info("[%s] %s", area.name, message)
    forecast_result = _run_forecasts(profiles, required=False)
    return int(failed or result or forecast_result)


def _run_forecasts(profiles: dict[str, Config], *, required: bool) -> int:
    from .forecast import collect

    enabled = {name: cfg for name, cfg in profiles.items() if cfg.forecast is not None}
    if not enabled and required:
        log.error("no area has [forecast] configured")
        return 1
    result = 0
    for name, cfg in enabled.items():
        try:
            result |= collect(cfg)
        except (OSError, ValueError, RuntimeError) as exc:
            log.error("[%s] forecast: %s", name, exc)
            result = 1
    return result


def cmd_report(cfg: Config, args) -> int:
    from . import grid, status, store
    now = datetime.now(timezone.utc)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    days = [today - timedelta(days=i) for i in range(args.days, -1, -1)]
    g = grid.existing(cfg)
    done = store.done_keys(cfg.root, days, g)
    for d in days:
        counts = Counter()
        missing = []
        for request, _, _ in scheduled_fields(cfg, model_runs(d)):
            if request.key() in done:
                counts["complete"] += 1
                continue
            state = missing_status(cfg, request, now)
            counts[state] += 1
            if state != "expected" and len(missing) < 5:
                missing.append(f"{request.label}@{request.run:%H}+{request.step}")
        summary = ", ".join(f"{counts[state]} {state}"
                            for state in ("complete", "expected", "overdue", "expired"))
        print(f"{d:%Y-%m-%d}: {summary}" + (f" (e.g. {', '.join(missing)})" if missing else ""))
    print(status.summary(cfg, g, now, done, set(days)))
    return 0


def _ensure_observations(args, catalog, reader, selection):
    from .observations import MissingCoverage, window
    from .stations import Stations

    try:
        return catalog.export(args.product, selection, args.output)
    except MissingCoverage as exc:
        log.info("%s: %s. Collecting requested observations.", args.product, exc)

    cached = args.cached_from.expanduser() if args.cached_from is not None else None
    if isinstance(reader, Stations):
        bounds = args.bbox
        if bounds is None:
            area = reader.root / "area.json"
            if not area.is_file():
                raise ValueError("first station collection requires --bbox as west,south,east,north")
            bbox = tuple(json.loads(area.read_text(encoding="utf-8"))["bbox"])
        else:
            bbox = tuple(map(float, bounds.split(",")))
        start, end = window(selection, 5)
        lower = start.replace(hour=0, minute=0)
        upper = (end - timedelta(minutes=5)).replace(hour=0, minute=0) + timedelta(days=1)
        whole_days = {"start": lower.isoformat(), "end": upper.isoformat()}
        caches = dict.fromkeys(path for path in (args.archive, cached) if path is not None)
        for path in caches:
            if not (path / "raw/dwd/stations_5min/5min_rr_Beschreibung_Stationen.txt").is_file():
                continue
            log.info("Checking cached DWD station files in %s", path)
            try:
                reader.refresh(whole_days, bbox, path, args.user_agent, required=selection)
            except (MissingCoverage, RuntimeError) as exc:
                log.info("Cached station data could not supply the request: %s", exc)
            else:
                break
        else:
            log.info("Collecting DWD station observations from the provider")
            reader.refresh(whole_days, bbox, user_agent=args.user_agent, required=selection)
    else:
        if cached is not None:
            result = reader.refresh(selection, args.user_agent, cached)
        else:
            result = {"missing_intervals_utc": True}
        if result.get("missing_intervals_utc"):
            log.info("Collecting missing RADOLAN intervals from DWD")
            reader.refresh(selection, args.user_agent)

    return catalog.export(args.product, selection, args.output)


def cmd_catalog(args) -> int:
    from .catalog import Catalog
    from .forecast import PRODUCT as FORECAST_PRODUCT, IconForecast
    from .icon_product import PRODUCT, IconD2
    from .radar import Radar
    from .stations import Stations

    args.archive = args.archive.expanduser()
    stations = Stations(args.archive, min_stations=getattr(args, "min_stations", 0),
                        min_quality=getattr(args, "min_quality", 0))
    readers = {"dwd.radolan-rw": Radar(args.archive, "rw"), "dwd.radolan-yw": Radar(args.archive, "yw"),
               "dwd.stations-rs05": stations}
    if (args.archive / "grid.nc").is_file():
        readers[PRODUCT] = IconD2(args.archive)
    forecast = IconForecast(args.archive)
    if forecast.root.is_dir():
        readers[FORECAST_PRODUCT] = forecast
    catalog = Catalog(readers)
    try:
        if args.cmd != "refresh-observations" and not args.archive.is_dir():
            raise FileNotFoundError(f"weather archive directory does not exist: {args.archive}")
        if args.cmd == "forecast-status":
            print(json.dumps(forecast.status(), indent=2))
        elif args.cmd == "catalog":
            print(json.dumps(catalog.describe(), indent=2))
        elif args.cmd == "ensure-observations":
            selection = {"start": args.start, "end": args.end}
            manifest = _ensure_observations(args, catalog, readers[args.product], selection)
            print(json.dumps({"manifest": str(manifest)}))
        elif args.cmd == "refresh-observations":
            selection = {"start": args.start, "end": args.end}
            reader = readers[args.product]
            cached = args.cached_from.expanduser() if args.cached_from is not None else None
            if args.product == "dwd.stations-rs05":
                if args.bbox is None:
                    raise ValueError("station collection requires --bbox as west,south,east,north")
                result = reader.refresh(selection, tuple(map(float, args.bbox.split(","))), cached, args.user_agent)
            else:
                result = reader.refresh(selection, args.user_agent, cached)
            print(json.dumps(result))
            return int(bool(result.get("missing_intervals_utc")))
        else:
            selection = {}
            for item in args.select:
                key, sep, value = item.partition("=")
                if not sep or not key or not value or key in selection:
                    raise ValueError(f"expected distinct --select KEY=VALUE entries, got {item!r}")
                selection[key] = value
            manifest = catalog.export(args.product, selection, args.output)
            print(json.dumps({"manifest": str(manifest)}))
    except BlockingIOError as exc:
        log.error("%s", exc)
        return os.EX_TEMPFAIL
    except (OSError, ValueError, RuntimeError, DownloadError, NotAvailable) as exc:
        log.error("%s", exc)
        return 1
    return 0


def main(argv=None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] == "dwd":
        from .dwd_cli import main as dwd_main
        return dwd_main(arguments[1:])
    if arguments and arguments[0] == "gui":
        from .dwd_web import main as gui_main
        return gui_main(arguments[1:])
    ap = argparse.ArgumentParser(prog="meteodock", description=__doc__)
    ap.add_argument("-c", "--config", default="config.toml")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--area", help="select one named area (default: all configured areas)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("dwd", help="on-demand DWD station catalog, CSV queries and project bundles; use dwd --help")
    sub.add_parser("gui", help="local weather-source selection interface; use gui --help")
    doctor = sub.add_parser("doctor", help="offline installed-dependency checks")
    doctor.add_argument("--stations", action="store_true", help="also require the optional R station runtime")
    init_config = sub.add_parser("init-config", help="write a new configuration template without collecting data")
    init_config.add_argument("path", type=Path)
    units = sub.add_parser("prepare-service", help="prepare source-independent user units without starting collection")
    units.add_argument("--directory", required=True, type=Path)
    sub.add_parser("check", help="compare configured parameters with the server, test decoding")
    lp = sub.add_parser("levels", help="print the level codes of multi-level parameters")
    lp.add_argument("params", nargs="+")
    sub.add_parser("init-grid", help="select the grid cells of the area (once)")
    gv = sub.add_parser("grid-vertices", help="add triangle vertices to grid.nc from the ICON grid file")
    gv.add_argument("--url", help="grid file URL (default: look up grid 47 in the MPI-M catalogue)")
    gv.add_argument("--file", help="local copy of the grid file (with --url to record its source)")
    sub.add_parser("run", help="archive all available fields in the time window (cron)")
    sub.add_parser("forecast-run", help="collect configured complete ICON-D2 precipitation forecasts immediately")
    rp = sub.add_parser("report", help="list gaps")
    rp.add_argument("--days", type=int, default=7)
    catalog = sub.add_parser("catalog", help="describe readable products as JSON")
    catalog.add_argument("--archive", required=True, type=Path, help="shared archive root")
    forecast = sub.add_parser("forecast-status", help="show complete and missing ICON-D2 forecasts as JSON")
    forecast.add_argument("--archive", required=True, type=Path, help="shared archive root")
    export = sub.add_parser("export", help="publish verified data with a JSON manifest")
    export.add_argument("product")
    export.add_argument("--archive", required=True, type=Path, help="shared archive root")
    export.add_argument("--select", action="append", required=True, metavar="KEY=VALUE")
    export.add_argument("--output", required=True, type=Path, help="new bundle directory")
    refresh = sub.add_parser("refresh-observations", help="collect a UTC window of DWD observations")
    ensure = sub.add_parser("ensure-observations", help="export observations and collect missing inputs on demand")
    for parser in (refresh, ensure):
        parser.add_argument("product", choices=("dwd.radolan-rw", "dwd.radolan-yw", "dwd.stations-rs05"))
        parser.add_argument("--archive", required=True, type=Path, help="shared archive root")
        parser.add_argument("--start", required=True, help="UTC lower window boundary")
        parser.add_argument("--end", required=True, help="UTC upper window boundary")
        parser.add_argument("--bbox", help="station search bounds: west,south,east,north")
        parser.add_argument("--cached-from", type=Path, help="collect from local raw DWD files")
        parser.add_argument("--user-agent", default="meteodock/0.1", help="DWD HTTP User-Agent")
    ensure.add_argument("--output", required=True, type=Path, help="new bundle directory")
    ensure.add_argument("--min-stations", type=int, default=0, help="required usable stations per interval")
    ensure.add_argument("--min-quality", type=int, default=0, help="minimum DWD station quality flag")
    args = ap.parse_args(argv)
    if args.cmd == "prepare-service":
        from .services import prepare
        try:
            result = prepare(args.config, args.directory)
        except (OSError, ValueError) as exc:
            ap.error(str(exc))
        print(json.dumps(result, indent=2))
        return 0
    if args.cmd in {"doctor", "init-config"}:
        from .doctor import check, init_config
        try:
            result = check(args.stations) if args.cmd == "doctor" else init_config(args.path)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            ap.error(str(exc))
        print(json.dumps(result, indent=2))
        return 0
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    if args.cmd in ("catalog", "export", "forecast-status", "refresh-observations", "ensure-observations"):
        if args.area is not None:
            ap.error("choose the area through its --archive path for the consumer and observation commands")
        if args.cmd == "ensure-observations" and (args.min_stations < 0 or args.min_quality < 0
                or ((args.min_stations or args.min_quality) and args.product != "dwd.stations-rs05")
                or (args.min_quality and not args.min_stations)):
            ap.error("station quality thresholds require dwd.stations-rs05 and a positive --min-stations")
        return cmd_catalog(args)
    if args.cmd == "report" and args.days < 0:
        ap.error("--days must be non-negative")
    try:
        profiles = load_profiles(args.config)
    except (OSError, KeyError, ValueError, TypeError) as exc:
        ap.error(str(exc))
    if args.area is not None:
        if args.area not in profiles:
            ap.error(f"unknown area {args.area!r}; configured areas: {', '.join(profiles)}")
        profiles = {args.area: profiles[args.area]}
    if args.cmd == "run":
        return cmd_run(profiles, args)
    if args.cmd == "forecast-run":
        return _run_forecasts(profiles, required=True)
    command = {"check": cmd_check, "levels": cmd_levels, "init-grid": cmd_init_grid,
               "grid-vertices": cmd_grid_vertices, "report": cmd_report}[args.cmd]

    from .schema import SchemaMismatch
    result = 0
    for name, cfg in profiles.items():
        if name != "default":
            print(f"[{name}]")
        with ExitStack() as stack:
            try:
                if (args.cmd in ("init-grid", "grid-vertices", "report")
                        and not lock_archive(cfg.root, stack, shared=args.cmd == "report")):
                    log.error("[%s] another archive command is active", name)
                    result = 1
                    continue
                result |= command(cfg, args)
            except (OSError, SchemaMismatch, DownloadError, NotAvailable, DecodeError) as exc:
                log.error("[%s] %s", name, exc)
                result = 1
    return result


if __name__ == "__main__":
    sys.exit(main())
