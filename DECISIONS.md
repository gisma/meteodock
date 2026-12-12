# MeteoDock decisions and source evidence

MeteoDock is an independent meteorological upstream for multiple consumers.
The adapter owns collection, source-native checks, provenance and portable
catalog/bundle publication. Model-grid interpolation and hydrology belong to
consumers. Stable product IDs are independent of the software name.

The dated provider reviews below distinguish investigated/planned sources from
implemented products. Their observations are historical evidence, not current
availability guarantees. [SOURCE_ROADMAP.md](SOURCE_ROADMAP.md) is the maintained
implementation-status register.

## 2 Dec 2026 — Historical bulk sources

The backfill target is the configured rectangle with its 0.1° buffer
(5.7–11.8° E, 49.2–54.1° N), starting in May 2023. The current native grid
selection contains 51,741 cells. Prefer bulk transfers where coverage,
variables, time intervals and grid are verified.

### Open-Meteo

- The existing `burgwaldhydro-rebuild/analysis/data_acquisition/meteorology/open_meteo.R`
  and `open_meteo_daily.sh` were used for 137 points and 22 variables. The
  run logs show HTTP 429 at the free quota. The full rectangle would take
  roughly 3–6 years of 10,000 weighted calls per day for May 2023 through
  November 2026. The estimate uses the provider's 14-day weighting at one end
  and the script's 7-day pacing formula at the other. It assumes every day's
  quota is used. [Pricing and call accounting](https://open-meteo.com/en/pricing)
- The previous whole-prefix S3 inventory in the Burgwald handover listed
  regular-grid `dwd_icon_d2` chunks 3868–3993, nominally 24 May 2023 through
  17 February 2025. The project lead also reported holes. Targeted S3
  `ListObjectsV2` queries on 2 Dec 2026 found all 256 chunk keys 3868–4123
  for each of the 18 underlying variables. These are temperature, humidity,
  total precipitation, rain, showers, snowfall water equivalent, direct and
  diffuse radiation, mean sea-level pressure, U and V wind at 10 m, gusts,
  cloud cover and all five requested soil moisture layers. The objects total
  about 114 GB for the entire model domain. Their nominal range starts at
  04 UTC on 24 May 2023 and ends just before 20 UTC on 4 Dec 2026. A key
  listing and `static/meta.json` establish nominal time bounds. Completeness
  requires decoding the requested cells and counting valid hours per
  variable. [S3 layout](https://github.com/open-meteo/open-data#data-organization)
- On 2 Dec 2026, the official `omfiles` reader decoded regular-grid S3
  precipitation chunks `3993`, `4050` and `4100`. These start at 09 UTC on
  12 Feb 2025, 18 UTC on 26 Nov 2025 and 20 UTC on 5 Aug 2026. All 121 hourly
  values in each chunk were finite at each of the 75,276 regular-grid points
  in the buffered rectangle. Native chunk `4110` also contained precipitation
  after 25 Sep 2026 in a sample. Its point ordering against the local archive
  remains unverified. These checks cover one variable in selected intervals.
  [August 2026 sample object](https://openmeteo.s3.us-west-2.amazonaws.com/data/dwd_icon_d2/precipitation/chunk_4100.om)
  · [OM reader](https://open-meteo.github.io/python-omfiles/)
- Open-Meteo provides `openmeteo-api sync` for the time-series bulk source.
  Some API variables are computed from bulk fields, such as wind speed and
  direction from U and V. Confirm the inputs for the 22 requested variables
  and compare overlap with the historical API before combining data. The
  public `data_spatial` and `data_run` layouts have rolling retention of
  seven days and three months, respectively. Open-Meteo mentions extended
  run archives by request. Availability of a custom export of the stitched
  historical series remains to be confirmed.
  [Sync documentation](https://github.com/open-meteo/open-meteo/blob/main/docs/downloading-datasets.md)
  · [Derived variables](https://open-meteo.com/en/docs/dwd-api)
  · [Archive layouts](https://github.com/open-meteo/open-data#data-organization)

### Other providers and products

| Source | Product and bulk access | Evidence for this backfill |
|---|---|---|
| [DWD SKY / PAMORE](https://webservice.dwd.de/description.html) | Registered access to original operational ICON-D2 model fields. PAMORE extracts data and makes files available for download. | The DWD database reference gives 15 months for native operational forecasts, reaching roughly September 2025 as of this check. Analyses and first guesses have separate retention. [DWD database reference §14.2](https://www.dwd.de/SharedDocs/downloads/DE/modelldokumentationen/nwv/icon_d2/icon_d2_dbbeschr_aktuell.pdf?nn=344870&view=nasPublication#page=177) · [Registration](https://www.dwd.de/DE/leistungen/pamore/pamore_registrierung.pdf?__blob=publicationFile&v=11) |
| [Rebase ICON-D2](https://api.rebase.energy/weather/docs/v2/guides/models/dwd-icon-d2/) | Historical ICON-D2 forecasts with a gridded NetCDF export from an authenticated endpoint. | The provider lists availability from January 2022 and also describes a rolling archive of about three years. May 2023 coverage, output grid, variables and volume limits need provider confirmation. [Area export](https://api.rebase.energy/weather/docs/v2/reference/forecasts/area-historical-get/) · [Archive availability endpoint](https://api.rebase.energy/weather/docs/v2/reference/metadata/meta/) |
| [Oikolab](https://docs.oikolab.com/datasets/#icon-d2-icon-d2-eps) | Lists operational ICON-D2 and offers regional NetCDF exports. | Its documented archived-forecast endpoint lists GFS. Historical ICON-D2 area coverage was not confirmed. [API reference](https://docs.oikolab.com/references/) |
| [Source Cooperative](https://source.coop/bkr/icon) | Lists several ICON-D2-RUC Icechunk datasets. Its [separate DWD archive](https://source.coop/dynamical/dwd-icon-grib) provides ICON-EU GRIB files. | RUC runs hourly and became operational in July 2024. The two datasets represent distinct forecast products with their own run and grid metadata. [DWD model reference](https://www.dwd.de/SharedDocs/downloads/DE/modelldokumentationen/nwv/icon_d2/icon_d2_dbbeschr_aktuell.pdf?nn=344870&view=nasPublication#page=11) |
| [Cloudnet](https://docs.cloudnet.fmi.fi/api/data-portal.html) | Downloadable ICON-D2 model data at measurement sites. | Coverage is site-based. [Cloudnet NetCDF convention](https://docs.cloudnet.fmi.fi/netcdf.html) |
| [DWD ICON-DREAM-EU](https://opendata.dwd.de/climate_environment/CDC/help/landing_pages/doi_landingpage_ICON-DREAM_v1-en.html) | Public hourly ICON reanalysis at 6.5 km, released as monthly GRIB files. | The temperature and total-precipitation directories each listed all months from January 2010 through October 2026 on 2 Dec 2026. This is a separate forcing dataset. [Temperature files](https://opendata.dwd.de/climate_environment/REA/ICON-DREAM-EU/hourly/T_2M/) · [Precipitation files](https://opendata.dwd.de/climate_environment/REA/ICON-DREAM-EU/hourly/TOT_PREC/) |
| [DWD ICON-FORCE](https://opendata.dwd.de/climate_environment/REA/ICON-FORCE/) | A newer 2 km ICON reanalysis with compressed NetCDF planned on the DWD ESGF node. | On 2 Dec 2026 the public directories for ICON-FORCE and ICON-FORCE-c contained documentation. Their README files say the ESGF links will be added when available. [ICON-FORCE README](https://opendata.dwd.de/climate_environment/REA/ICON-FORCE/Readme_ICON_FORCE_cdc.pdf) · [ICON-FORCE-c README](https://opendata.dwd.de/climate_environment/REA/ICON-FORCE-c/Readme_ICON_FORCE-c_cdc.pdf) |

End-to-end coverage of the original ICON-D2 forecast series for all requested
variables and dates remains unverified. Known usable S3 intervals can be
transferred in bulk. Their overlap with data from other products needs field,
time and grid checks before integration.

## 2 Dec 2026 — Proposed shared hourly archive for Germany

Extend the existing sampler and storage into one local ICON-D2 service. Keep
the current NetCDF model-run files, `grid.nc`, `schema.json` and JSONL
provenance. Add source connectors ahead of ingestion and a common hourly
dataset indexed by UTC valid time. A small coverage catalogue can track
availability, source and payload references by area, grid version, hour,
variable and level. The NetCDF files hold the arrays.

| Connector | Role in the shared archive |
|---|---|
| Current DWD Open Data sampler | Ingest recent runs as published and cover the delay until PAMORE delivery. Keep its hourly schedule. |
| DWD SKY / PAMORE | Primary historical source for the previous year and the latest verified runs it can supply. Submit batches and import the delivered GRIB with the existing decoder and validation. Discover its actual oldest and newest complete runs for the requested fields. |
| Rebase | Backfill from the earliest verified date in 2022 up to the first complete PAMORE run. Request the original three-hourly reference times and +1, +2 and +3 h leads, with +0 where the interval conversion requires it. Confirm the date range, run metadata, variables and grid on a NetCDF sample before placing a large order. |
| Open-Meteo bulk | Fill documented residual gaps where the variable, time semantics and grid mapping have been checked. Record the product origin for its published hourly series. |
| ICON-DREAM-EU | Parallel on-demand access by month, variable and area. Serve it as its own reanalysis product. Download only files needed for a request and use a temporary cache. |

PAMORE describes a rolling archive, with 15 months of native operational
ICON forecasts in the SKY reference. The web service accepts routine runs
once they are at least 48 hours old and delivers them after processing.
Advance the PAMORE cutoff only when a delivery is verified. For the unified
series, prefer verified PAMORE fields over overlapping sampler records and
use the sampler for the current tail. Retain the original provenance of
overlaps. [SKY database reference](https://dwd.de/DWD/forschung/nwv/fepub/icon_database_main.pdf#page=177)
· [PAMORE delivery rules](https://webservice.dwd.de/description.html)
· [Rebase forecast lead selection](https://api.rebase.energy/weather/docs/v2/guides/querying/#forecast-horizon)
· [ICON-DREAM access and update cycle](https://opendata.dwd.de/climate_environment/REA/ICON-DREAM-EU/Readme_intro_ICON.pdf)

Use the established +1, +2 and +3 h logic to form a non-overlapping hourly
series. For example, 00 UTC valid time comes from the previous day's 21 UTC
run at +3 h. Store the source run, lead, interval bounds and grid with the
selected value. Convert accumulated quantities such as `TOT_PREC` into
hourly increments within one source and run. Use the existing validity
bounds for snapshots. Keep missing intervals visible in the coverage
report.

Define Germany as a new area profile with a new archive root. The current
rectangle can supply its already archived area. Reuse cell indices only
when the source and archive have compatible grid identities and cell
ordering. For exports on other grids, record the source coordinates and
use an explicit spatial mapping before publishing the German hourly
dataset.

First test one day from PAMORE and one from Rebase on the existing
rectangle. Use an overlap to compare with the sampler and test UTC
midnight, interval totals, grid selection and a missing field. Confirm
the actual oldest Rebase and PAMORE runs before starting the Germany-wide
backfill.

## 2 Dec 2026 — Ensemble and radar source review

The Burgwald pilot prioritises DWD ICON-D2-RUC-EPS, GeoSphere C-LAEF
AlpeAdria and DWD radar. Forecast archives must preserve initialization,
lead time and member identity for replay. The existing deterministic ICON-D2
backfill covers a separate requirement for continuous hourly forcing.

| Product | Live access and historical evidence |
|---|---|
| DWD ICON-D2-RUC-EPS | The open `TOT_PREC` feed returned 20 members at five-minute steps through +27 h in the checked run. DWD SKY documents the RUC ensemble categories `ruc[oe]lae_main_fc_rout`. The oldest RUC-EPS interval with the required member fields and five-minute steps deliverable via PAMORE needs a registered test order. The retention documented for native ICON routine forecasts is 15 months. [Open feed](https://opendata.dwd.de/weather/nwp/v1/m/icon-d2-ruc-eps/p/TOT_PREC/r/) · [SKY database reference](https://dwd.de/DWD/forschung/nwv/fepub/icon_database_main.pdf#page=177) · [PAMORE access](https://webservice.dwd.de/description.html) |
| Source Cooperative RUC-EPS | For **2025-11-03 12 UTC** the object listing contained all 20 members and 169 `TOT_PREC` GRIB objects per member, at five-minute steps from +0 to +14 h. A range request confirmed GRIB bytes for a sample object. Other tested starts returned 404 or only HTML indexes. Use verified runs for replay and record missing payloads separately from index presence. [Verified sample object](https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/bkr/icon/icon-d2-ruc-eps/p/TOT_PREC/r/2025-11-03T12%3A00/e/01/s/PT000H05M.grib2) |
| GeoSphere C-LAEF AlpeAdria | Hourly 1 km forecasts. At 8.85° E, 50.94° N the API returned finite hourly precipitation for the control run and P10/P50/P90. The advertised northern boundary is 51.5° N. The public file list had 17 NetCDF member files for the 2026-12-02 00 UTC run, totalling 158.9 GB. A test returned HTTP 206 and the HDF5 signature. Reading a cropped precipitation field within a practical transfer budget remains to be verified. The listing exposed recent runs only. The separate ARA reanalysis offers 11 members and hourly 2.5 km precipitation for 2012–2021 according to the catalogue. [Control run](https://data.hub.geosphere.at/de/dataset/nwp-v2-1h-1km) · [Ensemble](https://data.hub.geosphere.at/de/dataset/ensemble-v2-1h-1km) · [Bulk file list](https://public.hub.geosphere.at/public/datahub.html?id=ensemble-v2-1h-1km/filelisting) · [ARA catalogue](https://data.hub.geosphere.at/en/dataset/ara_full-v1-1h-2500m) |
| DWD radar | RADOLAN RW is archived from 2005. Use RW and YW or their documented reprocessed counterparts as observation products. The public RV nowcast feed showed about two days of starts and provides five-minute forecasts through two hours. Keep its forecast origin and leads. [RADOLAN archive](https://opendata.dwd.de/climate_environment/CDC/grids_germany/hourly/radolan/) · [RADKLIM](https://opendatat.dwd.de/climate_environment/CDC/help/landing_pages/doi_landingpage_RADKLIM_RW_V2017.002-en.html) · [RV feed](https://opendata.dwd.de/weather/radar/composite/rv/) · [RV forecast intervals](https://opendata.dwd.de/climate_environment/CDC/help/RADOLAN/idlrabid/IDLRaBiD.pdf#page=8) |

Other checked options include DWD ICON-D2-EPS (20 members, 15-minute
precipitation through +48 h in the checked feed), KNMI HARMONIE-EPS (72 h
retention, with a separate deterministic P1 archive since January 2026),
DMI HARMONIE (24 h retention in the direct API), Météo-France PEAROME
(five days of per-member API access), ČHMÚ ALADIN (three daily starts visible
in the checked 00 UTC download directory), and MeteoSwiss ICON-CH (24 h and
a grid that ends south of Burgwald). The public ECMWF IFS ENS archive
offers 51 members on 0.25° from October 2020 and on 0.1° from October 2026.
[DWD](https://opendata.dwd.de/weather/nwp/v1/m/icon-d2-eps/) · [KNMI](https://english.knmidata.nl/open-data/harmonie) · [DMI](https://www.dmi.dk/friedata/dokumentation/forecast-data-edr-api) · [PEAROME](https://confluence-meteofrance.atlassian.net/wiki/spaces/OpenDataMeteoFrance/pages/853606545/API%2BCibl%2Be%2BPE%2BMod%2Bles%2BEN) · [ČHMÚ](https://opendata.chmi.cz/meteorology/weather/nwp_aladin/Lambert_2.3km/00/) · [MeteoSwiss](https://opendatadocs.meteoswiss.ch/e-forecast-data/e2-e3-numerical-weather-forecasting-model) · [ECMWF 0.25° archive](https://dynamical.org/catalog/ecmwf-ifs-ens-forecast-15-day-0-25-degree/) · [ECMWF 0.1° archive](https://dynamical.org/catalog/ecmwf-ifs-ens-forecast-15-day-0-1-degree-virtual/)


### Consumer interface implementation plan

| Step | Implementation and acceptance check |
|---|---|
| **1. Consumer contract** | Implement a JSON catalogue and version 1 bundles with file sizes and hashes. Read the current archive on a shared lock. Export exactly the selected leads, grid and provenance. Verify equality against an archived ICON-D2 field, verify that a missing or altered slot yields no bundle, and read the output with Python and R. A synthetic point reader tests the same publication contract with CSV. |
| **2. Shared observation ingestion** | Bring RADOLAN RW/YW and DWD station precipitation under the archive owner. Reuse radar decoding and station quality rules from Burgwald. Publish validated raster slices as NetCDF and point observations as tables with UTC interval bounds. Test the live-only YW gap, UTC midnight and the existing station event before changing the Burgwald adapter. |
| **3. First consumer cutover** | Give Burgwald and other users the same archive contract. Burgwald retains event preparation and interpolation. Keep output data portable for external consumers. For remote automation, add read-only delivery of the same versioned bundles when the hosting path is agreed. Verify old and new event outputs and switch off the superseded source tasks when coverage matches. |
| **4. Forecast providers** | Add RUC-EPS first and validate `TOT_PREC` against the known 20-member run. Add RV with its radar forecast initialization, then benchmark and add GeoSphere, starting with the control run and a sampled ensemble member. Verify that members, leads and availability timestamps remain distinct. Add future providers through the same product registration and publication contract. |

The first interface reads explicitly selected fields without starting provider
downloads. Discovery describes the registered field layouts. An export checks
the requested coverage against the archived payloads. A request that overlaps
the current collector's exclusive lock can return a retry status. For scheduled
consumers, publish the most recent validated bundles after collection so
their normal reads can use those artifacts during the next collection.

## 12 December 2026 — on-demand station access and optional project snapshots

DWD remains the observation archive. Support individual and bulk native-resolution
queries without compulsory local archival; explicitly save selected project
inputs with provenance when requested. A small local GUI shares the CLI reader.
This expansion is a prerequisite for the first MeteoDock release. Every upload
or push needs explicit operator approval. GitHub–Zenodo OAuth integration is
rejected; deposits are manual. No email may be sent.

## 12 December 2026 — complete source visibility and copyable commands

Expose all implemented adapter readers in the local GUI, with explicit archive
selection where required. Display planned/investigated and consumer-only sources
with their actual status. Every complete GUI selection has a shell-safe native CLI
command for copying, without automatic command execution. Reuse existing science
readers and retrieval workflows; source selection does not authorize publishing.
