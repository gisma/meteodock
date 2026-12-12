# MeteoDock 0.1.0

MeteoDock is an independent meteorological-data adapter designed and developed
by Chris Reudenbach. This first version combines direct station access with
existing native-grid archives and portable, provenance-preserving data bundles.

## Included

- On-demand DWD station observations: individual IDs, multiple stations or an
  explicit bulk selection; native daily, hourly, 10-minute and 5-minute families.
  DWD remains the upstream archive. Permanent local replication is not required.
- Explicit project snapshots with native values, station metadata, source URLs,
  retrieval times, checksums and available provider documentation. Original
  provider ZIP retention is optional and separate from selected-value export.
- Existing ICON-D2 fields, complete deterministic 48-hour precipitation forecasts,
  RADOLAN YW/RW and collected RS_05 windows through the catalogue/bundle contract.
- A local browser GUI for source/product/time/station/variable selection, preview,
  downloads and optional project retention. Existing archive-backed products are
  connected explicitly. Missing observation retrieval requires an explicit choice.
- A live CLI-command preview and copy button. Generated arguments match the native
  CLI and are shell-quoted; generating or copying a command does not execute it.
- Independent setup and wheel/source packages. No HyMoSim or regional application
  checkout is required. The legacy icond2arch entry point remains available.

## Scientific scope and limits

Station values, native missing codes and quality fields are preserved. No generic
quality ranking, gap filling, interpolation or temporal aggregation is applied.
Daily reference dates and subdaily interval conventions stay distinct; RADOLAN
RW uses UTC hourly boundaries at HH:50. Native model fields retain run, lead,
grid, units and provenance. Interpolation and hydrological calculations remain
consumer responsibilities.

The direct CDC registry contains 19 station product families; registration does
not establish acquired coverage. The legacy collected-RS_05 path retains its
persisted area and 50 km search-buffer constraint; direct CDC selection has no
automatic regional buffer. Uniform provider registration and comprehensive
historical coverage remain open. Open-Meteo's existing monthly-history reader is
consumer-side; PAMORE, Rebase, ICON-DREAM-EU, ensembles, Radar RV and RADKLIM retain
their documented planned/investigated status. The GUI makes these distinctions visible.

## Validation

The reviewed implementation passes 54 Python tests. Desktop/mobile browser checks
cover source switching, station selection, previews/downloads, command generation,
clipboard copying, native time controls and explicit observation retrieval choices.
Fresh wheel installation works with source unavailable and includes the GUI assets
and guides. Dated live probes retrieved daily/hourly/10-minute data for one DWD
station and checked a retained complete ICON-D2 forecast. These checks do not prove
uninterrupted nationwide/historical coverage for every registered family.

## Rights and citation

Chris Reudenbach is the sole software author. Original software is AGPL-3.0-or-later,
original standalone documentation is CC-BY-SA-4.0, and citation metadata is CC0-1.0.
Provider datasets and third-party software retain their own terms. Source packages
include no real observation datasets, credentials, operational configuration,
private records, transcripts or imported private development history.

Use CITATION.cff for the software citation. No Zenodo DOI is asserted in this
snapshot. Any subsequent deposit is separate from the software release.
