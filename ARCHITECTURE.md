# MeteoDock architecture

Scope confirmed with the project lead on 11 December 2026. The current technical
repository, distribution, import package and primary executable are now
`meteodock`; the software name **MeteoDock** was agreed with the project lead.
The legacy `icond2arch` command remains an alias. Product identifiers, archive
formats and scientific methods are preserved. See [migration](MIGRATION.md).

## Independent upstream component

The adapter provides meteorological source data to BurgwaldHydro **and other
consumers**. Its scope includes model fields, meteorological station observations,
radar observations and planned forecast/reanalysis interfaces. Terrain, soils,
land cover, hydrological station hardware and hydraulic modelling are outside
this weather-adapter responsibility.

It owns provider access, collection schedules, credentials, decoding, native-grid
selection, archive locks/retries/retention, product-specific validation, provenance
and published catalog/bundles. It does not import HyMoSim or BurgwaldHydro.
A consumer may request supported coverage through `ensure-observations`; retrieval
and recovery still happen inside the adapter. That command requires write access
and can collect data. `catalog`, existing-data `export` and `forecast-status`
serve different, read-oriented purposes.

HyMoSim consumes exports, validates the handoff and prepares hydrological forcing:
station interpolation, mapping native weather fields onto the model grid,
catchment means, temporal redistribution, infiltration and external Itzi execution.
BurgwaldHydro selects regional geometries, sources, case recipes and scientific
interpretation through HyMoSim. Its hydrological forecast schedule is distinct
from the adapter's weather collection schedule.

## Current export contract

`src/meteodock/catalog.py` defines `ProductReader.describe()` and
`ProductReader.write(selection, staging)` behind a version-1 catalog/export shell.
Each successful export publishes a self-contained bundle by staging and atomic
rename. `manifest.json` identifies the product, selection semantics and payload
roles/basenames, byte sizes and SHA-256. Product readers supply time references,
units, coordinates/grid identity, flags and provenance appropriate to that
product. Payloads are ordinary NetCDF/CSV and metadata, not consumer-specific
Python objects. A published bundle can be read without running the collector.

Catalog registration describes supported products; it does not prove a requested
window has been acquired. Export checks coverage. `forecast-status` additionally
reports deterministic forecast freshness/completeness. A uniform availability API
for every product is not yet implemented. Observations, deterministic forecasts,
future ensemble members and reanalyses must retain distinct identities.

## Implemented versus intended independence

| Concern | Current implementation | Remaining work |
|---|---|---|
| Runtime dependency | Own package, CLI, dependencies and tests; no HyMoSim/Burgwald imports | Preserve this direction for new connectors |
| Provider integration | Concrete DWD readers registered in `cli.py`; ICON-oriented configuration | Define provider/product registration before claiming a general plugin system |
| Multi-consumer use | Catalog and portable bundles are consumer-neutral; configured source-grid areas are supported | Document per-product area and concurrent consumer operation before claiming unrestricted multi-tenant service |
| Legacy cache | Optional `--cached-from` imports a `raw/dwd/...` layout also used by the earlier Burgwald data tree | Name/document it as an explicit import format; do not make a consumer repository a prerequisite |
| Station search | Legacy collected RS_05 uses a persisted bbox and 50 km R-reader buffer; direct CDC uses explicit IDs/bounds without that buffer | Make search policy explicit and review geographic applicability before extending the area/provider scope |
| New sources | Historical/ensemble source reviews and probes are recorded | Implement and test each connector; a probe is not a catalog product |

Keep the packaged station script's Burgwald provenance attribution. A historical
origin does not create a runtime dependency. No second weather collector should
be introduced in HyMoSim or its regional applications.

See [source status and expansion](SOURCE_ROADMAP.md), [scientific semantics](SCIENCE.md)
and [the existing consumer integration](integrations/burgwaldhydro/README.md).

## On-demand station access

The shared DWD reader owns provider listings, ZIP decoding, native reference-label
selection, station identity, overlap handling and provenance. CLI and local GUI
call this same API; the generic Catalog publishes explicitly requested project
snapshots. Temporary query storage is not a permanent upstream archive. Consumer
interpolation and scientific quality policies remain outside this reader. See
[DWD_ACCESS.md](DWD_ACCESS.md).

## GUI source routing and command preview

The GUI source register marks actual readers separately from consumer-only,
planned and investigated sources. Archive-backed requests reuse IconD2,
IconForecast, Radar, Stations, Catalog and the existing observation ensure path.
A per-GUI lock serializes its native NetCDF/HDF5 calls. Retrieval into a selected
archive is explicit; command preview constructs shell-quoted native CLI arguments
without executing them. Data export/download and command generation are separate
operations. See [GUI_SOURCES.md](GUI_SOURCES.md).
