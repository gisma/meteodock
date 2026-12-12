# Installation and operation

## Local selection interface and direct observations

After independent installation, run `meteodock gui` for on-demand station access
without an archive. Add `--archive /path/to/meteodock-data` to connect existing
ICON, radar and collected-station products. Optional `--project-root` enables
explicit retained project snapshots outside the source tree. No setup command
starts the GUI, a collection timer or model jobs. See [GUI_SOURCES.md](GUI_SOURCES.md)
and [DWD_ACCESS.md](DWD_ACCESS.md) for selections and generated CLI commands.

The software is **MeteoDock**. Existing installations should follow the
[naming transition](MIGRATION.md); the commands below use the canonical names.


Any Linux machine with Python 3.10 or newer and internet access to
opendata.dwd.de.

## Installed-package service setup

A collector installed from a wheel needs no source checkout for its timer:

```sh
/path/to/weather-env/bin/meteodock -c /path/to/reviewed.toml prepare-service \
  --directory "$HOME/.config/systemd/user"
```

This writes units using the installed Python and an explicit configuration path.
It refuses existing unit files, never enables a timer and starts no collection.
Review them, then use `systemctl --user daemon-reload` and
`systemctl --user enable --now meteodock.timer` when collection is intended.
The deployment templates later in this guide are for the existing source-instance
layout; generated units support arbitrary installed paths. Do not overwrite or
restart the running instance for an installation test.

## 1. Get the code

    git clone <path-or-remote> ~/dev/meteodock
    cd ~/dev/meteodock

## 2. Environment and configuration

    scripts/install.sh

This creates `.venv`, installs the package and runs the offline `meteodock doctor`.
An explicit `--venv /path/to/environment` selects another environment; `--plan`
is read-only. Source development uses `--editable`; local wheelhouses use
`--offline --wheelhouse /path/to/wheels`. No archive, timer or collection is
started by package setup. Native ecCodes with CCSDS/AEC support is required.
For station collection also run `.venv/bin/meteodock doctor --stations`, requiring
Rscript with sf, data.table and curl. Initialize configuration explicitly:

    .venv/bin/meteodock init-config /path/to/config.toml

This refuses to overwrite an existing file. Pass `-c /path/to/config.toml` when
using a non-default configuration; collection commands below assume the selected
configuration. An independent HyMoSim/Burgwald installation is not required.

Edit `config.toml`:

- `[archive] root`: where the archive is written.
- `[source] user_agent`: a contact address for DWD.
- `[area]`: replace the provisional rectangle. With R and terra:

      Rscript scripts/box_from_gadm.R /path/to/gadm41_DEU_1_pk.rds

  and paste the printed lines into `[area]`.

## 3. Check against the server

    .venv/bin/meteodock check

Lists the parameter directories on the server, marks configured parameters
that are missing, prints the level codes of multi-level parameters (W_SO,
T_SO) and decodes one T_2M file. Fix `config.toml` until nothing is missing.

Checks on 1 December 2026 found LAI, PLCOV and ROOTDP at +0 h for multiple
model runs. The archiver uses +0 h by default for these parameters.
To archive a field published once daily, set `daily_run_hour` on its
`[[param]]` table to the source hour in UTC. Each file then contains one
snapshot valid for the whole UTC calendar day, with the original model-run
time and explicit `valid_time_bounds`.

## 4. Grid and first pass

    .venv/bin/meteodock init-grid
    .venv/bin/meteodock grid-vertices
    .venv/bin/meteodock run
    .venv/bin/meteodock report --days 2

`grid-vertices` adds the triangle vertices of the selected cells to
`grid.nc` (needed for area weighting downstream). It looks up grid 47 in the
MPI-M grid catalogue (http://icon-downloads.mpimet.mpg.de/dwd_grids.xml),
downloads the grid file once, checks cell count, UUID (if the file carries
one) and the cell centres against the archive, and records URL and checksum.
If the catalogue lookup is ambiguous, pass `--url` or `--file`. On a slow or
unstable line, download the file resumably and pass both:

    wget -c -P ~/Downloads http://icon-downloads.mpimet.mpg.de/grids/public/edzw/icon_grid_0047_R19B07_L.nc
    .venv/bin/meteodock grid-vertices --file ~/Downloads/icon_grid_0047_R19B07_L.nc \
        --url http://icon-downloads.mpimet.mpg.de/grids/public/edzw/icon_grid_0047_R19B07_L.nc

`init-grid` creates the grid once per archive root. Repeating it with the
same area reuses the existing `grid.nc`, including any triangle vertices.
Use a new `[archive] root` and run `init-grid` there when the area, the DWD
model grid or the schema of an existing field changes. For example, copy
`config.toml` to `~/icon-d2-final.toml`, set the final area and a new root, and run
`.venv/bin/meteodock -c ~/icon-d2-final.toml init-grid`.

The first `run` records the archive schema in `schema.json`. For an existing
archive, it checks the headers of the existing NetCDF files first. The schema
pins the cell selection, lead times and the layout and units of each field.
Additional parameters and levels can be added under new labels. Keep
`schema.json` with `grid.nc`, `data/` and `provenance/` when moving an archive.

### Named areas

The existing `[area]` and `[archive] root` remain valid for one archive.
For multiple areas, define a table for each profile instead of `[area]`.
Each profile needs its own root. Shared `[[param]]` entries and
`[archive] lead_hours` provide defaults. A profile can select parameters
and override defaults and field settings.

```toml
[areas.hessen]
root = "~/icon-d2-hessen"
west = 7.7
east = 10.3
south = 49.3
north = 51.7
buffer_deg = 0.1
provenance = "Example rectangle"

[areas.catchment]
root = "~/icon-d2-catchment"
polygon = [[8.0, 50.0], [8.6, 50.0], [8.3, 50.5]]
buffer_deg = 0.05
provenance = "Example catchment"
parameters = ["T_2M", "TOT_PREC", "T_SO"]
lead_hours = [1, 2]

[[areas.catchment.param]]
name = "T_SO"
levels = [["106", "0.02"]]
```

Give polygon points as one ring of longitude and latitude pairs in degrees.
The optional buffer is measured in those same degrees. `init-grid` reports
the selected cell count and warns when the area reaches beyond the estimated
model footprint. `run` processes all areas together. To select one area, use
for example `meteodock --area catchment init-grid` or
`meteodock --area catchment report --days 2`.

### Reading the report

`report` checks NetCDF payloads and provenance before counting them as complete.
`expected` includes future fields and fields still within the publication grace
period, which defaults to two hours after the model run time plus the lead.
`overdue` means the grace period passed and the field is still in the retry
window. `expired` means automatic catch-up ended at `window_hours`.
Legacy records have no payload checksum. They count as complete when their
recorded NetCDF slot contains finite values.

`run` and `report` also show each area's last complete model run in UTC and
its current number of overdue fields. A complete run has every field scheduled
for it by the current area configuration. An earlier complete run remains
visible when the newer runs are incomplete. `run` reports local archive status
even when the feed's parameter listing is unavailable.

## 5. Hourly operation

One systemd user timer starts the retrieval for every configured area at
minute 20 of each hour. The unit uses `config.toml` in the checkout.

    mkdir -p ~/.config/systemd/user
    cp deploy/meteodock.service deploy/meteodock.timer ~/.config/systemd/user/
    systemctl --user daemon-reload
    systemctl --user enable --now meteodock.timer
    loginctl enable-linger "$USER"
    systemctl --user list-timers meteodock.timer
    journalctl --user -u meteodock.service

The service assumes the checkout is at `~/dev/meteodock`. Adjust
`WorkingDirectory` and `ExecStart` for another checkout path. To read the
latest per-area status lines in the journal, run

    journalctl --user -u meteodock.service --grep='last complete model run'

When `[forecast]` is enabled, this same timer also collects complete 48-hour
ICON-D2 precipitation forecasts. The forecast subset needs the triangle
vertices in the parent `grid.nc`. Enable the profile by setting
`[forecast].enabled = true` and check `[forecast.area]` against the
required domains. For a named area use `[areas.<name>.forecast]` and
`[areas.<name>.forecast.area]`. Leave `public = false` until public
distribution of the selected product is wanted.

The operating settings specify the retry window (`retry_hours`), freshness
limit (`stale_hours`), concurrent downloads (`workers`) and number of
complete ZIPs (`keep_complete_runs`, at least two).

    .venv/bin/meteodock forecast-status --archive ~/meteodock-data

Use `forecast-run` for an immediate pass with the same settings. The status
should identify the latest complete UTC start and the previous one after
the second full run. If a newer run is incomplete, check its missing leads
and retry state before taking manual action. Burgwald's separate optional
Cron job checks for model inputs. The archive's normal systemd timer owns
the downloads. See the
[forecast bundle contract](README.md#operational-icon-d2-precipitation-forecasts).

For cron installations use this hourly entry.

    20 * * * * cd ~/dev/meteodock && .venv/bin/meteodock run >> run.log 2>&1

### Move the DWD archive to another host

The commands below assume the archive root is `~/meteodock-data` on
both hosts. For named areas, copy each configured root. Keep the saved cell
selection and field layouts by transferring `grid.nc`, `schema.json`, the
daily NetCDF files and their provenance together. Include the forecast
subtree under `forecast/`, with its status, grid, retained ZIPs and verified
partial leads. Retain any observation archives under the same root.

1. Prepare the checkout and stage the archive while the source timer is
   active. Run these commands from the source checkout. The file list copies
   the working tree and its local configuration, including code changes that
   have yet to be committed. The target builds its own Python environment.

       archive_target='user@working-server'
       ssh "$archive_target" 'mkdir -p ~/dev/meteodock ~/meteodock-data'
       rsync -aR --exclude='__pycache__/' ./pyproject.toml ./src/ ./deploy/ ./integrations/ \
         ./scripts/install.sh ./README.md ./INSTALL.md ./STATE.md ./DECISIONS.md \
         ./config.example.toml ./config.toml \
         "$archive_target:dev/meteodock/"
       rsync -a --exclude='/.lock' --exclude='*.tmp' \
         ~/meteodock-data/ "$archive_target:meteodock-data/"
       ssh "$archive_target" 'cd ~/dev/meteodock && scripts/install.sh && .venv/bin/meteodock check'

2. Stop the timer on the source machine and let any active
   `meteodock.service` finish. When the service is inactive, perform a final
   checksum sync and confirm the trees agree. The staging copy may contain
   files that were being written during the first transfer.

       systemctl --user stop meteodock.timer
       systemctl --user show meteodock.service -p ActiveState -p Result
       rsync -a --checksum --exclude='/.lock' --exclude='*.tmp' \
         ~/meteodock-data/ "$archive_target:meteodock-data/"
       rsync -rcni --exclude='/.lock' --exclude='*.tmp' \
         ~/meteodock-data/ "$archive_target:meteodock-data/"

   The last command should list zero differences. Run
   `.venv/bin/meteodock report --days 2` inside the target checkout to check
   that it can read the transferred archive. If forecast collection is enabled,
   compare `forecast-status` on both hosts for the latest and previous complete
   model starts and test an export of a retained run.

3. Install and start the target's timer as described above. Run
   `systemctl --user start --no-block meteodock.service` on the target to catch
   up immediately. Confirm its service log and archive status. Disable the
   source timer after that confirmation. If the switch fails, stop the target
   timer, allow any target run to finish, and restart the source timer.

   For Burgwaldhydro, use the
   [shared archive cutover](integrations/burgwaldhydro/README.md) once the
   archive root and the required observation coverage are ready.

## 6. Tests

    PYTHONPATH=src .venv/bin/python -m unittest discover -s tests
