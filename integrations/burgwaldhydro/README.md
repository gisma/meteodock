# HyMoSim and BurgwaldHydro consumer integration

The adapter remains independently implemented and versioned. **HyMoSim** owns
reusable hydrological preparation, monitoring and model orchestration.
**BurgwaldHydro** is its regional reference application, owning the regional
source/geometry choices, scientific interpretation and project manual.
The dependency does not move collection/archive logic into the core or application.

| Responsibility | Owner |
|---|---|
| Provider retrieval, native grids, archive locks/retries/retention | Existing weather adapter |
| Catalog, forecast status and validated version-1 bundle export | Existing weather adapter |
| Input checks, remapping, forcing/infiltration, Itzi jobs and prepared outputs | HyMoSim core |
| Region, sources/geometries, reference recipe, selected cases and regional interpretation | BurgwaldHydro application |

The adapter's [source roadmap](../../SOURCE_ROADMAP.md) separates implemented
products from the consumer's stored Open-Meteo monthly inputs and unimplemented
historical/ensemble connectors. [Architecture](../../ARCHITECTURE.md) records
current independence and remaining provider/cache/search constraints.

## Existing consumer contract

The consumer uses `meteodock catalog`, export/status operations and verified
bundles through its configured CLI/archive connection. It does not configure a
collector, create provider profiles, repair grids or read archive-internal files.

The implemented source families include `dwd.stations-rs05`, `dwd.radolan-yw`,
`dwd.radolan-rw`, `dwd.icon-d2` and `dwd.icon-d2-forecast`. Registration is not proof
of collected coverage. RW remains an adapter capability rather than a regular
Burgwald hydraulic event source. Preserve actual product IDs, manifest schema,
units, UTC bounds, spatial support and provenance for each exported input.

Consumers select an explicit CLI and external archive root. The adapter does not
require a consumer checkout, and the consumer does not own provider collection.

## 48-hour ICON-D2 forecast

HyMoSim consumes the existing adapter forecast status and validated bundle.
The deterministic contract requires 193 cumulative values at 15-minute leads from
0 to 48 h, giving 192 interval depths. The consumer verifies identity, payload,
time, units and grid order and retains the validated model input separately from
the adapter's rolling archive. Its scheduler queues hydrological work and does
not replace the collector's schedule.

The public `/weather` charts show gross precipitation; experimental `/models`
results are separate eligible hydraulic outputs. Regional geometry references
come from the application definition. A complete weather run does not mean model
execution or field validation is complete. Public data/release controls and
product attribution remain in force.

For current commands and operating policy, use the
[HyMoSim guide](https://github.com/gisma/hymosim/blob/main/README.md) and
BurgwaldHydro operations (private regional application).
The existing catalog/status/bundle contract is the integration boundary.
Provider collection remains a single adapter responsibility.

## Licence and citation

Original adapter code is AGPL-3.0-or-later; original standalone documentation is
CC-BY-SA-4.0. Provider datasets retain their own terms and source notices; project
station records receive no open grant. See [licence scope](../../LICENSING.md),
[data rights](../../DATA_LICENSES.md) and [adapter citation](../../CITATION.cff).
Cite the actual adapter version separately from HyMoSim, BurgwaldHydro, Itzi and
the datasets used. No public DOI or deposit is invented by these local notices.
