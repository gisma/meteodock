# MeteoDock 0.1.0 source snapshot

This snapshot contains the reviewed 0.1.0 implementation. Actual software-release
publication is recorded on the [versioned release page](https://github.com/gisma/meteodock/releases/tag/v0.1.0);
the snapshot itself does not assert a Zenodo DOI or a provider-data release.

Implemented: independent installation; direct individual/bulk DWD station queries
through 19 daily/hourly/10-minute/5-minute families; optional project snapshots;
ICON-D2 fields and complete 48-hour precipitation forecasts; RADOLAN YW/RW and
collected RS_05 windows; native catalog/bundles; local source-selection GUI with
copyable commands. Planned/consumer-only sources retain their explicit status.

Validation: 54 Python tests, desktop/mobile browser and clipboard checks, and
fresh regular-package installation with source unavailable. Dated live probes
checked one station at daily/hourly/10-minute resolutions and a retained complete
forecast export. These are bounded software checks, not nationwide historical
coverage, field calibration or hydrological validation.

Native values, missing codes and quality fields are retained. The direct station
path applies no generic quality ranking, gap filling or interpolation. Daily
reference dates and product-specific subdaily intervals remain distinct.
The legacy collected-RS_05 path retains its documented buffer/area constraints.
Provider data and third-party software keep their own terms.

The original development history, datasets, private configuration, credentials,
session records and operating logs are excluded. Software author: Chris Reudenbach.
See [release notes](RELEASE_NOTES.md), [source selection](GUI_SOURCES.md),
[station access](DWD_ACCESS.md), [science](SCIENCE.md) and [licensing](LICENSING.md).
