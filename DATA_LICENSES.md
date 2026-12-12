# Data licences and attribution

Software AGPL and documentation CC BY-SA grants cover original authored works, not
input datasets. `licensing/data-sources.json` is the maintained rights/source register.
All real input and output datasets are excluded from the source-only software release.

| Material | Treatment |
|---|---|
| Project station metadata, coordinates, devices, deployments and observations | No open grant. Decision remains with the hydrological project lead and rights holders. |
| DWD ICON-D2 forecasts | Existing manifests record GeoNutzV and the DWD terms URL. Retain attribution and processing notices. |
| DWD observations/radar | Preserve the exact product/export terms; do not apply the code licence. |
| HVBG geodata | HVBG product/service terms apply; preserve provenance and transformation notes. Personal cadastral data are not included. |
| HLNUG soils | Copyright is established; a verified dataset-specific open grant is not established by the inspected service metadata. Do not bundle these data as openly licensed. |
| CORINE/Copernicus | Product/version-specific Copernicus/EEA policy and attribution. |
| OpenStreetMap | ODbL 1.0 and contributor attribution; database obligations are separate from software licensing. |
| Map backgrounds | Selected tile provider's licence, attribution and usage policy. |
| Open-Meteo | Data attribution/CC BY 4.0 as supplied; API-access terms remain separate. |
| Course, vegetation, imagery and other inputs | Original dataset terms must be established separately from any course-code licence. |

Do not treat public downloadability, an HTTP 200 response or a source label as an
open licence. Retain original rights notices in bundles and mark derivations. New
source-code licensing does not rewrite historical input metadata or change releases.
For mixed outputs, establish the applicable input/data rights before redistribution.

Direct DWD station snapshots retain provider descriptions and source provenance.
The reviewed daily-KL v24.3 description states CC BY 4.0. Other families retain
their own accompanying product terms; the software licence does not replace them.
See [DWD_ACCESS.md](DWD_ACCESS.md).
