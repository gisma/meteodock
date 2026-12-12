# Source selection and reusable commands

Start the local GUI with `meteodock gui`. Direct DWD station access needs no
provider archive. To use the existing ICON, radar and collected-station readers,
connect an archive explicitly:

```sh
meteodock gui --archive /path/to/meteodock-data
```

Open http://127.0.0.1:8768. Under **Data source**, choose an implemented source:

| Source | GUI selection and output |
|---|---|
| Direct DWD CDC stations | Native daily/hourly/10-minute/5-minute families, station IDs or bulk selection, variables and reference-label window; CSV or bundle |
| DWD ICON-D2 fields | Existing archive, field, UTC model start and lead minutes; native-grid NetCDF bundle |
| Complete ICON-D2 precipitation forecast | Existing archive and latest or retained UTC model start; complete 48-hour, 15-minute-lead bundle |
| RADOLAN YW | Five-minute UTC interval boundaries; native radar grids, values and flags |
| RADOLAN RW | Hourly UTC boundaries at HH:50; native radar grids, values and flags |
| Collected RS_05 windows | Existing station-window/area contract and five-minute UTC interval boundaries; use direct CDC access for individual native stations |

**Inspect available products** reads the selected archive's metadata and forecast
status. Reader registration does not establish coverage. Export checks the exact
selection. Default archive operations only read collected inputs. For radar and
collected station observations, **Retrieve missing observations** explicitly uses
the existing ensure-observations path and writes retrieved inputs into that archive.
This does not start a recurring job. ICON acquisition stays with the configured
collector; the GUI does not invent a separate provider fallback.

The first connected-archive probe on 12 December 2026 found 77 configured ICON-D2
fields and exported the retained 06:00 UTC complete precipitation forecast through
the GUI route. This is dated acceptance evidence, not a claim that every field or
radar interval is present. Radar defaults to a short period because native rasters
can be large. Bundle downloads stream from temporary files; only an explicit
project-retention choice creates a lasting server-side export snapshot.

## Copy the command

The **Copy this selection as a command** section updates after selection changes.
Choose **Read CSV to standard output** for direct station observations, or
**Export a self-contained bundle**. Set the CLI output directory for bundle export,
then click **Copy command**. If clipboard access is unavailable, the text is selected
for ordinary Ctrl+C / Cmd+C. Editing the CLI output directory does not change the
browser's download directory or the GUI's separately configured project root.

The server constructs an argument vector for the same native CLI and shell-quotes
each argument with shlex.join. Generating/copying a command does not execute it,
query a provider, read an archive or create output files. Archive commands use
`meteodock export`; explicitly enabled observation retrieval uses
`meteodock ensure-observations`. Direct station commands use `meteodock dwd read`
or `meteodock dwd export`. No arbitrary shell command is executed by the GUI.

## Additional sources

The source menu and **Other sources and their implementation status** expose
consumer-only, planned and investigated sources as unavailable choices. Open-Meteo
monthly history currently has a consumer reader, not a MeteoDock connector. SKY /
PAMORE, Rebase, ICON-DREAM-EU, RUC-EPS, C-LAEF, Radar RV, RADKLIM and further
ensemble comparisons retain the status recorded in [SOURCE_ROADMAP.md](SOURCE_ROADMAP.md).
They are not represented as working readers by this interface change. Update that
roadmap and the GUI source register together when an actual connector is accepted.

The original product-native units, grid identities, forecast/observation distinctions,
quality flags and time-selection conventions remain unchanged. See
[DWD_ACCESS.md](DWD_ACCESS.md), [SCIENCE.md](SCIENCE.md) and
[ARCHITECTURE.md](ARCHITECTURE.md). Software-source publication and provider-data access are separate decisions.
A project snapshot is created only when explicitly requested.
