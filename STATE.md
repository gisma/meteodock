# MeteoDock source status

This source repository is publicly available. Current development package version:
**0.1.0**. Release metadata/version finalization remains a separate step.
This repository has a publication history starting from a curated source export and contains no imported
private development history, datasets, accounts, credentials or operating logs.

Implemented: independent package/CLI/bootstrap; catalog and version-1 bundles;
DWD ICON-D2 short-lead fields and deterministic 48 h precipitation; RADOLAN YW/RW;
RS_05 meteorological stations; offline dependency checks, configuration template
and installed-path collector-unit preparation. The legacy command remains an alias.

New provider connectors, uniform coverage/status and generic provider registration
remain planned. The fixed station search buffer and persisted bbox are documented
constraints. See [architecture](ARCHITECTURE.md), [semantics](SCIENCE.md),
[source roadmap](SOURCE_ROADMAP.md) and [installation](INSTALL.md).
