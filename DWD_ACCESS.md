# On-demand DWD station observations

## Purpose and responsibility

The operator requested direct access to DWD observations for individual stations
and bulk selections, including finer native time resolutions. DWD remains the
upstream archive. MeteoDock does not need to replicate it. A selected project,
phase or scientific question can explicitly retain a reproducible snapshot.
This supplements the existing ICON, RADOLAN and archived RS_05 paths; their
collection configuration and running services are unchanged.

The reference consumer is [meteoGermany](https://github.com/gisma/meteoGermany/tree/031efc323b8f8626db656d8acf5f758737083e0b),
whose latest main/data-reader change was 28 January 2026, 12:33:25 UTC, commit
`031efc3` ("harden v3"). Its implemented daily climate workflow uses RSK, SDK,
NM, UPM, TXK, TNK, TMK, TGK, VPM and PM. Its 2003–2024 processing window and
500 m EPSG:3035 interpolation are consumer choices, not adapter restrictions.
Kriging, terrain covariates, municipal aggregation and quality-policy choices
remain with that consumer. No interpolation code was copied into MeteoDock.

## Local browser interface

The full source chooser and copyable-command controls are described in
[GUI_SOURCES.md](GUI_SOURCES.md); the instructions below describe direct stations.

```sh
meteodock gui
# Open http://127.0.0.1:8768
```

Choose a native resolution, product family, source periods and optional variables.
Load the provider's station list, search names/IDs and select one or several
stations. All-station retrieval requires an explicit bulk selection; optional
geographic bounds apply without a regional buffer. Choose a start and exclusive
end, inspect up to 100 rows, download CSV or download a complete project bundle.
The preview displays only 100 rows, but must retrieve and prepare the requested
selection; it is not a cheap coverage-only query. Broad selections can take time.

The server binds to loopback only. No account, external web framework or scheduled
collection is required. An optional external project directory enables an explicit
"also retain" choice on bundle export:

```sh
meteodock gui --port 8768 --project-root /path/to/project-inputs
```

Project names are simple labels within that configured directory. Ordinary previews
and downloads do not create persistent server-side project snapshots. Nothing
starts automatically during installation; the GUI must be launched explicitly.

## CLI and Python interfaces

```sh
meteodock dwd products
meteodock dwd stations dwd.cdc.daily.kl --search Marburg
meteodock dwd read dwd.cdc.daily.kl --stations 44 \
  --start 2003-01-01 --end 2025-01-01 --variables RSK,TMK
meteodock dwd read dwd.cdc.10_minutes.air_temperature --stations 44 \
  --start 2026-12-01T12:00Z --end 2026-12-01T14:00Z --variables TT_10,RF_10
meteodock dwd export dwd.cdc.daily.kl --all-stations \
  --bbox 8,50,10,52 --start 2020-01-01 --end 2021-01-01 \
  --output /path/to/project-inputs/phase-1/dwd-kl
```

`products` is offline. `stations` downloads catalogues/metadata only. `read` writes
CSV to stdout and the structured selection/coverage/provenance record to stderr;
its working files are temporary. `export` creates a new, non-overwriting bundle
through the existing version-1 Catalog staging/manifest contract. It requires no
configured ICON archive, neighbouring consumer checkout or permanent DWD cache.
`--include-source-zips` additionally preserves downloaded full-station ZIPs. These
can include dates/variables outside the selected output window and are not enabled
by default. A provider may require downloading a whole ZIP even for a short query.

```python
from meteodock.dwd import Observations
query = {"stations": "44", "start": "2026-12-01", "end": "2026-12-02",
         "periods": "recent", "variables": "TMK,RSK"}
with Observations("dwd.cdc.daily.kl").query(query) as selected:
    for row in selected.rows():
        print(row)
    coverage = selected.metadata
```

## Implemented product families and limits

The explicit registry contains 19 CDC station product families: daily KL;
hourly air temperature, precipitation, pressure, moisture, dew point, cloudiness,
sunshine, solar radiation, soil temperature, wind and extreme wind;
10-minute air temperature, precipitation, solar radiation, wind, extreme
temperature and extreme wind; and 5-minute precipitation. The registry is not a
claim of acquired coverage or live acceptance for every family. The shared reader
requires native semicolon observation files with STATIONS_ID and MESS_DATUM.
Other CDC formats, monthly/annual tables and arbitrary new provider families have
not been made implicitly compatible. Variable hints are not a completeness claim;
the default reads all returned native columns.

Live acceptance on 12 December 2026 retrieved one day for DWD station 00044:
daily KL returned 1 row, hourly air temperature 24 rows and 10-minute air temperature
144 rows. Station IDs, raw headers, quality fields and source documents were
checked. This limited probe does not establish nationwide or historical coverage
for all registered products. Automated tests use synthetic responses for conflict,
identity, missing-coverage, bulk, temporary-cleanup, snapshot and GUI cases.

## Scientific semantics and provenance

- Start is inclusive and end exclusive, applied to native reference labels.
  Daily selectors are provider dates, not fabricated UTC-day accumulation bounds.
  Subdaily timestamps require an explicit time zone and are normalized for selection.
  Historical observation-period changes remain documented by the provider.
- Values and missing-value codes such as -999 are preserved. Missing rows are
  reported; there is no gap filling, resampling, unit conversion or interpolation.
  Consumers must explicitly interpret missing values and coverage.
- QN/QB fields, including bare QN in 10-minute products, survive variable selection.
  No generic numeric quality ranking is applied.
- Overlap uses historical > recent > now. Unequal cross-period duplicates are
  counted. Contradictory rows within the same source period fail the query.
- Each row has a compact source_id and source_period. The source table maps IDs
  to provider URLs, content hashes, retrieval times and file sizes. Query metadata
  exposes that table; a project bundle carries sources.csv and hashed payloads.
- Stations with no selected rows are reported. Row presence/counts do not establish
  uninterrupted coverage. The station catalogue is not a full location history.
- Bundles retain station descriptions and available English dataset-description PDFs.
  Provider metadata describe units, observation intervals and use conditions.

For daily KL specifically, UPM is relative humidity, PM is station-level pressure,
and TGK is minimum air temperature at 5 cm, not mean soil temperature. Do not copy
contradictory variable labels or sea-level-pressure screening from consumer helpers.
The provider's daily-KL description states CC BY 4.0; other products retain their
own accompanying terms. Software AGPL does not relicense observations.

## Authoritative sources

- [DWD CDC station climate data](https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/)
- [Daily KL dataset description](https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/daily/kl/DESCRIPTION_obsgermany-climate-daily-kl_en.pdf)
- [Hourly station families](https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/)
- [10-minute station families](https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/10_minutes/)
- [5-minute precipitation](https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/5_minutes/precipitation/)
- [Data rights register](licensing/data-sources.json)

## Version 0.1.0 scope

The direct observation reader and local source-selection GUI are part of the
reviewed 0.1.0 scope. No real DWD data belong in the source-code release. Source
and dataset citation/rights remain separate. See [RELEASE_NOTES.md](RELEASE_NOTES.md)
for implemented features, bounded validation and remaining connector work.
