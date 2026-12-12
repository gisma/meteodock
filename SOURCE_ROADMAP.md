# Weather products: implemented paths and expansion plan

## Version 0.1.0 station access and source visibility

Direct DWD observations are now implemented through 19 native-resolution station
families. Individual/bulk retrieval uses temporary storage; a lasting project
snapshot is an explicit choice. The local GUI shares these readers, connects the
five existing archive-backed products and generates copyable native CLI commands.
It shows other sources as consumer-only, planned or investigated rather than
claiming a working connector. See [GUI_SOURCES.md](GUI_SOURCES.md) and
[DWD_ACCESS.md](DWD_ACCESS.md) for the exact accepted scope and limits.

Scope reaffirmed by the project lead on 11 December 2026. This is the roadmap
for one shared weather adapter serving BurgwaldHydro and other consumers.
Implementation status below is based on the current source; external access
results are the **dated 2 December 2026 review**, not new availability tests.
Keep detailed provider links, sample evidence and limitations in the linked
original decisions. A listing or point probe does not establish a working
field connector, continuous history, usage rights or operational availability.

## Implemented adapter products

| Source / stable product ID | Implemented role | Coverage boundary |
|---|---|---|
| DWD ICON-D2 Open Data / `dwd.icon-d2` | Own short-lead collector, native-grid selected fields, catalog and bundles | Requested fields/runs must actually exist and pass checks; no complete hourly historical service yet |
| DWD ICON-D2 / `dwd.icon-d2-forecast` | Complete deterministic 48 h `TOT_PREC` runs, 15 min leads, status and bundles | Current forecast area covers Rotes Wasser and Bentreff; those regional areas are configuration, not the software's purpose |
| DWD RADOLAN YW / `dwd.radolan-yw` | Five-minute radar collection/export, used for Burgwald events | Export checks the requested window and native grid |
| DWD RADOLAN RW / `dwd.radolan-rw` | Hourly radar collection/export | Available in the adapter; not a regular Burgwald event recipe |
| DWD station precipitation RS_05 / `dwd.stations-rs05` | Five-minute meteorological observations and provider flags/metadata | One persisted search bbox per archive; fixed 50 km search buffer; consumer performs station interpolation |

See [consumer contract](README.md#consumer-interface), [architecture](ARCHITECTURE.md)
and [scientific semantics](SCIENCE.md). Registration is not acquired coverage.

## Existing consumer path, not an implemented adapter connector

Stored **Open-Meteo Historical Forecast** ICON-D2 monthly files remain readable
in the HyMoSim consumer inherited from Burgwald. They are not a registered
`meteodock` product and do not demonstrate an implemented Open-Meteo bundle
connector. Open-Meteo bulk was investigated as a gap-fill candidate; verified
sample chunks do not establish end-to-end availability. The retained legacy
consumer acquisition scripts are migration evidence, not the desired location
of new collection code. New weather acquisition belongs here after its interface
and source semantics are agreed.

Evidence: [historical bulk review](DECISIONS.md#2-dec-2026--historical-bulk-sources)
and [earlier consumer audit](DECISIONS.md#2-dec-2026--proposed-burgwaldhydro-weather-integration).

## Planned historical expansion

| Source | Intended role | Acceptance still required |
|---|---|---|
| DWD SKY / PAMORE | Primary historical ICON-D2 deliveries for the preceding year and recurring backfill; current sampler bridges delivery delay | Access and sample order, actual oldest/newest complete runs, variable/grid/time validation and overlap with sampler |
| Rebase ICON-D2 | Earlier historical segment from the earliest **confirmed** date from 2022 up to the first complete PAMORE run | Confirm real coverage, requested leads/fields, grid and delivery constraints; 2022 is not a verified start date |
| Open-Meteo bulk | Fill documented residual gaps where field/time/grid semantics match | Decode requested cells and intervals, verify coverage and origin, compare overlap and preserve provenance |
| ICON-DREAM-EU | Separate hourly reanalysis on demand, with temporary cache | Implement connector and selection/cache behavior; retain a separate product identity |

The proposed common hourly view retains source, run, lead, interval bounds and
grid identity. It must not silently replace a forecast by reanalysis or assume
gap-free coverage. See [the hourly archive plan](DECISIONS.md#2-dec-2026--proposed-shared-hourly-archive-for-germany).

## Forecast candidates and probes

| Candidate | Dated evidence | Next unresolved step |
|---|---|---|
| DWD ICON-D2-RUC-EPS | Live review found 20 members, five-minute precipitation through +27 h; Source Cooperative exposed a historical sample | Implement member/run/lead contract and connector; establish actual continuous archive coverage. The historical sample covered +14 h, not the full checked live horizon |
| GeoSphere C-LAEF AlpeAdria | Hourly 1 km ensemble; a Burgwald point request returned precipitation | Verify efficient cropped member-field retrieval and historical coverage before implementation |
| DWD Radar RV | Five-minute nowcast through +2 h in the reviewed feed | Implement a forecast product preserving origin/lead; keep it distinct from RADOLAN observations |
| RADKLIM | Candidate for reprocessed radar history | Confirm appropriate version, interval and coverage; add a separate documented product |

Other **reviewed comparison candidates**, not implemented connectors: ICON-D2-EPS,
KNMI and DMI HARMONIE, Météo-France PEAROME, ČHMÚ ALADIN, MeteoSwiss ICON-CH and
ECMWF IFS ENS. The previous integration notes also mention CMORPH as a later
candidate. Priorities and evidence are retained in
[the ensemble/radar review](DECISIONS.md#2-dec-2026--ensemble-and-radar-source-review).

## Order of the next decisions

1. Keep the agreed boundary: independent meteorological upstream; consumer-side
   model-grid interpolation and hydrological calculations.
2. **Naming decided: MeteoDock.** Repository, package and CLI use `meteodock`;
   the previous CLI remains a compatibility alias. See [migration](MIGRATION.md).
   Provider/product IDs and archive formats retain their source identity.
3. Specify extension registration, product-specific coverage/status and region
   selection using the existing catalog/bundle shell. Do not claim a plugin
   architecture or ensemble implementation before it exists.
4. Implement one agreed connector against sample/overlap tests before widening
   the historical or forecast offering.
5. Prepare versioned releases from the accepted scope and curated source. Each
   actual upload, push or deposit requires explicit approval; source data and
   private development history remain outside the software release.
