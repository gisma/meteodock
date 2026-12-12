# MeteoDock

## Version 0.1.0: direct access, archives and a local GUI

MeteoDock provides direct individual/bulk DWD station access and optional
project snapshots alongside its ICON-D2, forecast, radar and collected-station
readers. Interpolation and hydrological calculations belong to consumers.

```sh
bash scripts/install.sh --venv /path/to/meteodock-env
/path/to/meteodock-env/bin/meteodock gui
# Open http://127.0.0.1:8768
```

Direct station access needs no permanent DWD archive. For existing ICON/radar
inputs, launch `meteodock gui --archive /path/to/meteodock-data`. Under **Data
source**, choose an implemented reader. Other sources show their actual status.
**Copy this selection as a command** generates the equivalent CLI operation;
**Copy command** copies it without executing it.

See [source selection and CLI copying](GUI_SOURCES.md),
[direct station access and native semantics](DWD_ACCESS.md),
[installation](INSTALL.md), [release notes](RELEASE_NOTES.md) and
[software citation](CITATION.cff). The package is independently installable.

**Meteorological data acquisition, validation and delivery.**

An independent meteorological upstream for models, analyses and applications.
BurgwaldHydro is one consumer through the HyMoSim framework.
It collects and checks source data, retains provenance and publishes a catalog
and portable bundles. Implemented products include direct native-resolution DWD observations,
ICON-D2 fields/48 h forecasts, RADOLAN YW/RW radar and collected station precipitation. HyMoSim performs
model-grid interpolation, hydrological forcing and Itzi calculations downstream.

The Python distribution, import package and primary CLI are `meteodock`.
The legacy `icond2arch` command remains a
compatibility entry point. Source product IDs and archive formats are unchanged;
see [the naming transition](MIGRATION.md) for existing installations.

Install independently with `bash scripts/install.sh --venv /path/to/environment`.
Use `meteodock doctor` for offline checks and `meteodock init-config /path/to/new.toml`
for an explicit configuration template. Setup does not require HyMoSim or a
regional application. See [installation](INSTALL.md).

Start with [architecture and independence](ARCHITECTURE.md),
[source status and expansion plan](SOURCE_ROADMAP.md),
[scientific semantics](SCIENCE.md), and
[HyMoSim/BurgwaldHydro integration](integrations/burgwaldhydro/README.md).
PAMORE, Rebase, Open-Meteo bulk, ICON-DREAM-EU, ensembles and Radar RV remain
planned or investigated sources, not implemented catalog connectors. Stored
Open-Meteo monthly inputs are currently a separate consumer-side reader.

The short-lead collector archives selected fields (+1, +2, +3 h) from three-hourly
ICON-D2 runs on their native triangular grid. Chaining successfully acquired
leads provides an hourly sequence; gaps remain explicit. Accumulated fields need
their declared interval interpretation, not blind concatenation. The optional
full-forecast profile currently covers Rotes Wasser and Bentreff; the regional
application chooses catchment geometries and displays weather charts.

## Consumer interface

Use the JSON catalogue to discover products and exported NetCDF/CSV bundles to
consume data from R, Python or any NetCDF reader. The commands take the path
of an existing archive and work independently of the collector's TOML file.

```sh
meteodock catalog --archive ~/meteodock-data
meteodock export dwd.icon-d2 --archive ~/meteodock-data \
  --select field=TOT_PREC --select run=2026-12-01T21:00Z \
  --select lead_minutes=15,30,45,60 --output ./rain-example
```

Choose a run and leads held by the archive. The output directory must be new
and its parent must exist. `manifest.json` identifies the requested product,
times, provenance, source verification and SHA-256 of each exported payload.
`data.nc` stores the selected field as `step × cell` with UTC valid times.
`grid.nc` carries the native coordinates and cell indices. Accept a bundle
when its manifest has `schema_version = 1`, then resolve `files` relative to
the bundle. A versioned bundle can be copied to another machine and read
without the collector installed.

The export preserves the original units and time semantics indicated by
`field_kind`. For `accum_since_start`, the lead means accumulation since
initialization. Subtract two cumulative values from the same run to obtain
an interval depth. Missing cells retain the NetCDF missing value. A lead
without a verified source field prevents publication of the whole request.
Older source fields have a weaker verification mode recorded as
`legacy_finite_values`. Exit code `75` means a collector is holding the archive
lock and the caller can retry. Published bundles remain readable during writes.

The same interface can be called in Python with `meteodock.catalog.Catalog`
and `meteodock.icon_product.IconD2`. Product readers register an ID and
implement `describe()` and `write(selection, staging)`. The catalogue handles
publication, file checksums and manifest versioning. The CLI registers ICON-D2
when its grid is present, plus RADOLAN RW/YW and DWD station precipitation.
The
[implementation plan](DECISIONS.md#consumer-interface-implementation-plan)
defines the next products and their acceptance checks.

### Operational ICON-D2 precipitation forecasts

Set `enabled = true` in the optional `[forecast]` section to add complete
deterministic ICON-D2 `TOT_PREC` runs to the hourly collection. On the
first pass it starts with the latest run already offered in full and
tracks subsequent three-hourly model starts. It keeps verified partial
fields and retries missing leads inside `retry_hours`.
The forecast uses a separate storage layout under `forecast/`, with its
own native triangle subset from the parent `grid.nc`. The sample bounds
cover Rotes Wasser 101 and Bentreff `t108`.

The collector stores the newest two complete runs as verified, compressed
ZIP files in `forecast/runs/`. It retires the older run once its replacement
is complete and verified. `keep_complete_runs` sets the number of complete
runs retained. The status includes the latest and previous complete model
starts. Partial files are discarded after a successful ZIP publication or
when the retry window expires.

```sh
meteodock forecast-status --archive ~/meteodock-data
meteodock export dwd.icon-d2-forecast --archive ~/meteodock-data \
  --select run=latest --output ./icon-d2-precipitation
```

`run=latest` requires a fresh, complete run. With a newer run still
incomplete, the previous complete run stays available while it is fresh.
`forecast-status` reports both retained model starts, the overall
`ready`, `missing` or `stale` state and the missing leads or errors for
individual runs. An explicit UTC start allows replay of a retained run
after the freshness limit.

A bundle contains 193 cumulative values at 15-minute steps from +0 to +48 h
per cell. Its 192 interval depths in mm use adjacent accumulations from that
same run. The collector accepts small negative differences within the GRIB
packing error and fails publication for larger decreases. The bundle records
interval bounds, the native triangle grid, DWD field provenance and payload
hashes. The [Burgwald forecast input](integrations/burgwaldhydro/README.md#48-hour-icon-d2-forecast)
describes the public quarter-hour charts and the separate model workflow.

### DWD observations

`refresh-observations` accepts `dwd.radolan-yw`, `dwd.radolan-rw` and
`dwd.stations-rs05`. Use the same `--archive` root for collection and export.
`--cached-from` reads existing raw data from a Burgwald-compatible data root.
With no cache path, the collector visits DWD. Each product has its own lock.

```sh
meteodock refresh-observations dwd.radolan-yw --archive ./archive \
  --start 2026-11-26T23:55Z --end 2026-11-27T00:10Z --cached-from /path/to/burgwaldhydro-data
meteodock export dwd.radolan-yw --archive ./archive \
  --select start=2026-11-26T23:55Z --select end=2026-11-27T00:10Z --output ./yw-window

meteodock refresh-observations dwd.stations-rs05 --archive ./archive \
  --start 2026-12-01T00:00Z --end 2026-12-02T00:00Z --bbox 8.7,50.85,9,51.05
meteodock export dwd.stations-rs05 --archive ./archive \
  --select start=2026-12-01T12:00Z --select end=2026-12-01T13:00Z --output ./stations-window
```

For an event request, `ensure-observations` exports the requested window.
When observations are missing, it imports available local DWD files and
retrieves remaining data from DWD before publishing the bundle. This command
requires write access. Station collection uses the existing search box for the
archive, or `--bbox` for the first collection. Station checks can require a
minimum number of observations and quality level per interval.

```sh
meteodock ensure-observations dwd.stations-rs05 --archive ./archive \
  --start 2026-11-01T06:00Z --end 2026-11-02T01:00Z --output ./event-stations \
  --cached-from /path/to/burgwaldhydro-data --min-stations 3 --min-quality 2
```

- YW uses five-minute boundaries. RW uses hourly boundaries at `:50` UTC.
  The radar collector prefers a validated daily archive interval and fills
  remaining intervals from live HDF5. The RADOLAN archive reader also accepts
  existing daily files on disk. Each export sample identifies its interval,
  native grid, NetCDF time index, source file and provisional status.
  A bundle spanning both grids has one NetCDF file per grid. `file_role`
  selects the file for each sample. Precipitation is interval depth in mm.
  The NetCDF retains missing values and radar flags. An incomplete radar
  window fails export and the collection command lists missing intervals.
- Station collection calls `Rscript` with `sf`, `data.table` and `curl`.
  It accepts whole UTC days and one station search box per archive root.
  The Burgwald station selection uses a 50 km buffer. Exports accept
  five-minute boundaries and contain `precipitation.csv.gz`, `stations.csv`
  and `sources.csv`. They preserve DWD quality flags and report non-missing
  values per station. The interpolation consumer applies its quality and
  station-count requirements. Adjacent collected windows can cover the same
  export request.

See [DWD RADOLAN documentation](https://opendata.dwd.de/climate_environment/CDC/help/RADOLAN/)
and the [ODIM quantity table](https://www.eumetnet.eu/wp-content/uploads/2019/05/OPERA-ODIM_H5-v2.3.pdf#page=32)
for the radar encodings used here.

## DWD source

The collector uses the DWD Open Data v1 feed on the native grid. The
workstation has collected from this feed since December 2026. A field URL
contains the parameter, UTC model start and forecast lead.

    https://opendata.dwd.de/weather/nwp/v1/m/icon-d2/p/{PARAM}/r/{YYYY-MM-DD}T{HH}%3A00/s/PT{hhh}H{mm}M.grib2

Use `meteodock check` to verify access and decoding on a new host.

## Installation and operation

See [INSTALL.md](INSTALL.md): setup with `scripts/install.sh`, server check,
grid selection, first pass and hourly operation (systemd timer or cron).
Each call tries every missing field of the runs in the last `window_hours`
(default 27 h), so a missed hour is caught up as long as DWD still has the
file. The oldest runs are processed first. Temporary download failures are
retried, and fields that fail decoding or validation are logged while the
other fields are archived. An empty parameter listing fails the command.
All configured areas share the download and decoding of a requested field.
Each area has its own grid, schema, output files and lock.

`run` and `report` compare the provenance with the stored field. A missing
or altered payload can be retrieved again within the retry window. `report`
counts complete, expected, overdue and expired fields. Expired fields are
past the configured retry window. The hourly service logs each area's latest
complete run and current overdue count.

## Archive layout

The short-lead archive uses these files.

    <root>/grid.nc                                   selected cells: index in the full grid, clat, clon, hsurf, fr_land, triangle vertices vlat/vlon (after grid-vertices); grid UUID; provenance
    <root>/schema.json                               grid identity, lead times, and encoding of fields across days
    <root>/data/YYYY/MM/YYYY-MM-DD/<PARAM>.nc         dims run x step x cell, float32, zlib
    <root>/provenance/YYYY-MM-DD.jsonl                URL, run, step, GRIB and NetCDF payload checksums, retrieval time and GRIB keys

Fields are stored as published (no regridding, no de-accumulation). The
attribute `kind` says how to derive interval values later
(`accum_since_start`, `mean_since_start`, `max_since_last_output`, `instant`).
Before saving a message, the archiver checks the parameter, model run, lead
time, requested level and the grid UUID and size against `grid.nc`.

LAI, PLCOV and ROOTDP use lead +0 h of each run. Each snapshot covers the
three hours up to the next scheduled run in the archive. For a parameter
published once a day, `daily_run_hour` selects its source run and stores
one snapshot for the full UTC day. The NetCDF field has one run slot, keeps
the true model run time and records the validity in `valid_time_bounds`.

The long-horizon forecast uses `forecast/grid.nc`, `forecast/status.json`,
transient `forecast/partial/` files and complete `forecast/runs/<UTC-run>.zip`
bundles. Use the catalogue to consume either product.

## Size (estimate, to be replaced by measured values)

51,741 native cells in the rectangle. The example requests 234 fields per
run, including three +0 h snapshots, and 1,872 fields per day. That is
about 390 MB per day uncompressed. Measured after the first run
(768 fields, 54 MB including grid and provenance): about 70 kB per field
after zlib, i.e. about 130 MB per day, about 48 GB per year. At about 4 s per file
(measured on the first workstation run) one run takes about 16 minutes.

The two retained 48-hour precipitation runs for the 109-cell Burgwald
subset used about 114 KiB combined as compressed ZIPs on 11 December 2026.

## Licence and attribution

Original adapter code, CLI interfaces, tests and scripts are licensed under
**AGPL-3.0-or-later**, copyright (C) 2026 Chris Reudenbach. Original standalone
documentation is **CC-BY-SA-4.0**. See [LICENSE](LICENSE),
[LICENSING.md](LICENSING.md) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

DWD and other provider products keep their own terms, source notices and rights.
No code licence grants rights in datasets. Check the actual product metadata and
provider terms, including GeoNutzV and DWD attribution instructions, before
redistributing data or derived products. See [DATA_LICENSES.md](DATA_LICENSES.md).
Project station records are not granted an open licence by this repository.

The adapter is a separate software work from the HyMoSim framework and the
BurgwaldHydro application. Cite its actual version and author, Chris Reudenbach,
using [CITATION.cff](CITATION.cff), alongside the actual products used. No public DOI
or repository publication is asserted by adding these notices.
