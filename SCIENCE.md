# Weather source semantics and validation

This adapter delivers meteorological inputs, not a hydrological response.
Validation means the implemented product checks passed; it is not calibration,
proof of complete historical coverage or validation of a subsequent flood model.

| Product | Preserved or derived semantics | Consumer responsibility |
|---|---|---|
| `dwd.icon-d2` | Selected native cells, source run/lead, original field kind/units and provenance; short-lead collection is not a generic deaccumulated hourly product | Check needed leads and derive intervals appropriate to the selected run/field |
| `dwd.icon-d2-forecast` | One deterministic run; 193 cumulative `TOT_PREC` leads at 15 min from +0 to +48 h and 192 interval depths in mm, with interval bounds and grid identity | Verify the declared handoff; map native triangles and prepare hydrological forcing |
| `dwd.stations-rs05` | Public DWD meteorological points, five-minute precipitation and provider quality flags; requested minimum station/quality conditions can reject incomplete exports | Select scientifically justified quality policy, interpolate and evaluate the resulting field |
| `dwd.radolan-yw` / `dwd.radolan-rw` | Native radar grid/projection, interval depths, bounds, missing-data and product flags; RW hourly intervals end at :50 UTC | Select/remap a suitable observation product and retain its uncertainty |

The full deterministic forecast derives interval depths from adjacent
accumulations **within the same run**. Small decreases within the GRIB packing
error tolerance are handled by the implemented check; larger decreases prevent
publication. This rule must not silently be applied across forecast starts,
providers, ensemble members or unrelated reanalysis products.

Provider flags are retained. The consumer currently requests DWD `QN >= 2` and
at least three stations per interval for Burgwald events. These are current
consumer policy, not universal weather-adapter quality definitions or a generic
ordering valid for another provider. The legacy collected-RS_05 reader's fixed 50 km station-selection buffer is
an implementation constraint. It does not apply to direct CDC queries.

Source-native geographic subsetting and documented decoding/normalization belong
here. Interpolation onto a 10 m hydraulic case grid, spatial averaging over a
catchment, splitting an hourly total into five-minute forcing, Green-Ampt losses
and Itzi outputs belong to the consumer. Those steps create derived products
whose method and assumptions must be recorded there.

Future connectors must preserve product origin, observation/forecast/reanalysis
kind, UTC interval bounds, units, spatial support/grid identity, missing values,
provider flags, run/lead/member where relevant, and actual verified coverage.
The planned stitched hourly archive must retain source/run/lead for each selected
interval and test overlaps and UTC midnight. It is not currently a promise of
gap-free observations or interchangeable model/reanalysis values.

Source evidence and unanswered access questions are in
[SOURCE_ROADMAP.md](SOURCE_ROADMAP.md) and the dated [DECISIONS.md](DECISIONS.md).
Dataset rights remain separate: [DATA_LICENSES.md](DATA_LICENSES.md).

## Native on-demand DWD observations

The direct CDC path preserves provider columns, values, missing-value codes,
reference labels and QN/QB fields, with no interpolation or generic quality
ranking. Daily reference dates do not imply uniform UTC accumulation intervals.
PM in daily KL is station-level pressure; TGK is minimum air temperature at 5 cm.
Consumers choose filtering, aggregation and interpolation explicitly. See
[DWD_ACCESS.md](DWD_ACCESS.md) for overlap, coverage and source-document semantics.
