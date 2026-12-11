# Third-party notices and dependency boundary

Original project software is AGPL-3.0-or-later. Third-party authors retain their
copyright and original terms. No solver, package environment, provider data, tiles
or historical third-party report is relicensed by the project grant.

- The course project LV-19-d19-006-25-R has a CC0-1.0 code licence (local licence
  inspected 11 December 2026). Preserve its provenance; CC0 code does not license
  course datasets, observations, raster images or all linked material.
- KlimaCheck 1.1 is a workflow/organizational reference. The station guide records
  its MIT notice and Chris Reudenbach attribution. This does not claim that all
  station records or external KlimaCheck material were relicensed.
- Itzï is an external solver under its upstream GPL-2.0-family terms. The upstream
  LICENSE contains GPL version 2; only/or-later status must follow the actual
  version's notices. It is invoked through the existing GRASS/CLI adapter, not
  vendored or relicensed as AGPL. https://github.com/ItziModel/itzi/blob/main/LICENSE
- GRASS GIS, R and their libraries retain their own licences. They are separately
  installed; the public source package is not a redistribution of those binaries.
- NumPy/SciPy distributions have BSD and bundled-component notices; GDAL, pyproj
  and netCDF4-Python carry their own MIT-family/third-party notices. Preserve the
  complete installed distribution's licence files if bundling a runtime.
- The ICON adapter declares ecCodes, NumPy, netCDF4 and conditional tomli. Inspected
  metadata identifies ecCodes/findlibs Apache-2.0, netCDF4 MIT and cffi MIT-0; current
  NumPy metadata includes BSD-3-Clause, 0BSD, MIT, Zlib and CC0-1.0. Bundled native
  ecCodes/netCDF/HDF libraries retain their separate notices. Do not flatten these
  to one project licence or distribute .venv as part of the clean code release.
- AM2/segmentation and other repositories mentioned in design documents are not
  automatically licensed or vendored here. Preserve their own notices if integrated.
- Third-party proposals, attachments, historical session records and ambiguous
  mixed material are excluded from the new open grant and from public packaging.

Standard texts in LICENSES are included for reference and do not assert that every
listed component is bundled. `LICENSES/manifest.json` identifies the downloaded
SPDX texts. Dataset terms and attribution are in DATA_LICENSES.md and its register.
