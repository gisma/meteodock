# Command and data-format compatibility

The software name is **MeteoDock**; distribution, import package and primary
command are `meteodock`. The legacy `icond2arch` command forwards to the same CLI.
Python consumers use `meteodock.*`.

`METEODOCK_ARCHIVE` and `METEODOCK_CLI` are the canonical consumer connection
settings. The former `BURGWALDHYDRO_METEO_*` names remain supported fallbacks in
HyMoSim. Explicit canonical settings take precedence.

Data product IDs, catalog/bundle schema, coordinates, units and provider flags
retain their meaning. Existing source-product and legacy cache directory names
are not software repository names. A software upgrade must preserve existing
archive/input provenance and must not relabel an older model execution.

Use the [portable installation guide](INSTALL.md). Collector unit preparation
uses explicit installed paths and refuses existing files; collection and model
schedules remain independent. Existing operators review their own instance paths
and finish active work before updating an executing environment.
