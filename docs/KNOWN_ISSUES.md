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
- 4 solids on the 91-fixture corpus still fall back to `raw` (**85.4%** helper
  coverage with the guard on, measured after the sheared-prism fix): two
  `wedge_shear` solids that no recognizer reproduces, one chamfer near a
  subtract cutter, and one rotated+sheared cylinder. The wedge fix needs a
  general 3D shear fit (see `PLAN.md`); cap-selection heuristics alone
  regressed and were reverted. Only the chamfer and cylinder now reach the
  validation guard as rejected candidates.
- Per-face `uaxis`/`vaxis` are not carried through recognized helper forms, so
  they are re-derived on emission.
- Large real-map fixtures live in the ignored `tests/out/`; a clean clone cannot
  reproduce those runs. Small committed fixtures are needed.

## Language gaps

See [LIMITATIONS.md](LIMITATIONS.md): texture justify/rotate, `group`/`hidden`
blocks, multi-face displacements, prefab outputs, full asset validation,
preview features, and the remaining error-recovery classes.

## Tooling and tests

- The pytest layer covers ~10% of `mapdsl/`; the round-trip and fuzz suites run in
  subprocesses and are not counted. The 160+ legacy checks are wrapped, not yet
  ported to individual pytest tests.
- `ruff` runs correctness rules only; the default rule set still reports
  hundreds of issues in the legacy code.
- The 3 OS x 4 Python CI matrix has not been verified against a remote yet.

## Docs

- The material/model tables in the guide are curated by hand, not generated
  from `asset_db.json`. Only the helper/CLI references have a drift test.
- The design specification is long and partly historical; the guide is the
  practical reference.
