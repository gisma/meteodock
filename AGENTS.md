# Working rules for MeteoDock

- Use English for source, identifiers, documentation and interface text.
- MeteoDock owns meteorological acquisition, validation and source delivery;
  interpolation and hydrological calculations belong to consumers.
- DWD station observations must support on-demand single/bulk access with native
  resolutions. Permanent provider archival is optional, not a prerequisite.
- Project snapshots are explicit, preserve provenance and remain outside source.
- Keep CLI and local GUI on the same data API and preserve provider metadata,
  quality flags, native time/value semantics and product-specific rights.
- Do not alter live collection services or model jobs for source/release work.
- Before every upload, Git push, release, publication or deposit, ask the operator
  explicitly about the concrete content, destination and visibility. Earlier
  permissions do not authorize a later transfer.
- Do not connect GitHub to Zenodo. Do not send email or contributor messages.
- Maintain ARCHITECTURE.md, SCIENCE.md, STATE.md and DECISIONS.md.

These are maintainer workflow instructions, not restrictions on licensed use or redistribution.
