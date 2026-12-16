# Known issues

A living index of what is still open. The full feature-gap list is in
[LIMITATIONS.md](LIMITATIONS.md); the remediation order is in
[ROADMAP.md](ROADMAP.md) and [PLAN.md](PLAN.md). Historical audits in
[history/](history/) describe bugs that may already be fixed.

## Correctness

- **Sliver geometry from CSG and curved cutters.** `subtract()` and cylinder
  cutters can produce zero-area faces and repeated planes; the compiler now
  reports these (`degenerate_face` warning, `duplicate_plane` error) instead of
  writing them silently. Fix at the source in `brush_helpers`/`emitter`, not by
  weakening the checks.
- **Grid semantics vs the spec.** The design spec says coordinates are rounded
  to the declared grid, but that collapsed thin brushes. Emit-time snapping is
  currently noise-only; if quantization is wanted it belongs in helper
  construction. Open design decision (see `PLAN.md`).

## Reverse converter (VMF -> MapDSL)

- Recognizer dispatch is first-match, not fidelity-ranked: when two fits both
  look valid, the earlier one in `reverse/registry.py` wins. The registry is
  the place to add a cheap candidate score later.
- 5 solids on the 91-fixture corpus still fall back to `raw` for lack of a
  recognizer candidate (not because the guard rejected one). Helper coverage is
  **94.8% with the guard on, the same as with it off**, so self-validation no
  longer costs any fidelity. The remaining solids are complex CSG groups and
  shapes outside the current families; new recognizers (not tuning) would be
  needed.
- Per-face `uaxis`/`vaxis`/rotation are written back as face overrides for
  axis-aligned faces of recognized helper solids; non-axis faces keep
  re-derived axes (no face selector exists for them yet).
- Large real-map fixtures live in the ignored `tests/out/`; a clean clone cannot
  reproduce those runs. Small committed fixtures are needed. Measured helper
  coverage: 94.8% on the stress fixtures, 99.7% on MapDSL-authored maps, and
  94.8% on decompiled Counter-Strike Source maps (cs_office 96.5%, de_dust2
  96.2%, de_inferno 93.3%).
- Raw residue census (`tests/analyze_raw_residue.py cs_office_d.vmf`): 102 raw
  world solids, 99 never claimed and 3 guard-rejected. The dominant group is
  5-face solids with only 2 axis-aligned faces -- general convex fragments
  (often exactly half a box) that are not extrusions, so no prism/wedge/box
  can model them. `raw` is the faithful representation (per-face material and
  UVs survive); a `polyhedron()` fallback would lose textures. Reducing this
  needs CSG-group re-merging or general face selectors, not recognizer tuning.

## Parser

- **Unknown `key = value` in side blocks is read and discarded.** The parser
  accepts any identifier key in a `side { ... }` block and drops it without a
  diagnostic, so a typo or a key the AST does not model (for example a
  misnamed `lightmapscale`, or a key copied from a raw VMF side) disappears
  silently. Parsing still succeeds, which makes the loss easy to miss. Follow-up:
  either store unknown keys or emit an `unknown_side_key` warning.

## Language gaps

See [LIMITATIONS.md](LIMITATIONS.md): prefab output connections, full asset
validation, preview features, and the remaining error-recovery classes.
Texture justify/rotate, `group`/`hidden` blocks and multi-face displacements
are implemented.

## Tooling and tests

- The pytest layer covers ~38% of `mapdsl/`; the round-trip and fuzz suites run
  in subprocesses and are not counted. The 162 legacy checks are wrapped, not
  yet ported to individual pytest tests.
- `ruff` runs correctness rules only; the default rule set still reports
  hundreds of issues in the legacy code.
- The 3 OS x 4 Python CI matrix has not been verified against a remote yet.

## Docs

- The material/model tables in the guide are generated from `asset_db.json`
  by `tools/generate_asset_tables.py`, and a drift test checks them plus the
  literal asset paths the guide names. The prop_static compatibility notes
  stay curated (the database has no physics flag).
- The design specification is long and partly historical; the guide is the
  practical reference.

## Misc

- Currently, VMF visualization also include the skybox, which covers the entire map unless it is removed before compilation. Which might cause some friction when visually verifying maps! The whole feature in general is a little messy.