# Changelog

All notable changes to MapDSL. The format follows [Keep a Changelog](https://keepachangelog.com/).

## [Unreleased]

### Fixed
- Preview: `solid_to_mesh` referenced `hs`/`hull` before they existed (both
  were unused parameters of the extracted helper).
- Preview: the extracted render helper returns the font directly, so the
  caller no longer indexes it.
- `networkx` is declared as a preview dependency (`trimesh.repair` needs it).

## [0.1.1] - 2026-12-16

### Fixed
- An include path expanded from an environment variable to an absolute POSIX
  path (`/tmp/...`) is no longer joined to the project root, which doubled the
  path on Linux and macOS. Windows was unaffected because drive paths are
  already absolute.

## [0.1.0] - 2026-12-16

First public snapshot of the compiler, reverse converter and preview renderer.

### Added
- `pyproject.toml` with `mapdsl` and `vmf-to-mapdsl` console scripts.
- Restructured `src/` into the `mapdsl` package: `frontend/` (lexer, parser,
  AST), `midend/` (geometry, CSG, displacements, scatter, face refs),
  `backend/` (emitter, FGD, assets), `reverse/` (VMF -> MapDSL converter and
  recognizers) and `preview/`. Imports are real package imports; the
  `sys.path` bootstraps are gone.
- pytest scaffolding (`tests/unit/`, `tests/conftest.py`) with unit tests for the
  lexer, parser, brush helpers and emitter, plus a wrapper around the legacy
  regression script; coverage configuration.
- `ruff` configuration (correctness rules first) and a CI lint job.
- Declarative reverse-recognizer registry (`reverse/registry.py`): the
  dispatch order is one pinned table instead of an if-chain, with per-variant
  suppression keys preserved.
- Shared reverse cross-section module (`reverse/extrusion.py`) with the 2D
  half-plane clipper, cap-plane profile recovery and cheap candidate
  self-checks (emitted volume, cap congruence).
- Per-shape characterization tests for the reverse recognizers, with known
  gaps marked as non-strict xfails.
- `requirements-dev.txt`.
- VBSP-style leak check: `mapdsl check map.vmdsl --leak` floods the void around
  the world brushes and reports a coarse path when it reaches an entity (or the
  interior). `func_detail` does not seal, and `skybox = auto` is reported as
  sealing at compile time.
- Texture justify modes (`align = L/R/T/B/C/center`) and `rotate_texture = θ`,
  at brush and per-face level. `rotate_texture` rotates the projection basis
  and records the VMF `rotation` key; a raw side's existing rotation is not
  double-applied.
- Reverse path for texture data: recognized helper solids now write explicit
  `uaxis`/`vaxis`/`rotate_texture` back as `face <selector> { ... }` overrides
  (axis-aligned faces), so UVs survive VMF -> MapDSL -> VMF.
- Editor organization blocks: `group "name" { ... }` and `hidden { ... }`
  (nestable) plus `hidden = true` attributes. Groups are emitted as VMF group
  metadata with `groupid` on members; hidden items set `visgroupshown` to 0.
- Vis/detail analysis: `mapdsl check map.vmdsl --vis` uses exact ray enclosure
  to list fully enclosed world brushes that are safe to mark `func = detail`
  (they cannot be sealing the map and do split visleaves).
- BSP leaf estimate: the same `--vis` report recursively splits space by
  structural brush planes and counts empty leaves (solid cells and
  `func_detail` excluded), giving a real visleaf estimate with a safety cap.
- README, LICENSE (MPL-2.0), CONTRIBUTING, a consolidated `docs/` tree and a cleanup plan.
- Regression check for destructive grid snapping.
- `arch(..., origin=...)`; `func`/`grid` attributes on multi-brush helpers.
- Shared VMF KeyValues writer (`backend/vmf_writer.py`): value escaping and
  `"key" "value"` line formatting, used by the VMF emitter and the
  displacement (`dispinfo`) writer.
- `ruff` rule set expanded one family at a time: unused imports and
  variables (`F401`, `F841`), redefinitions (`F811`), shadowed imports
  (`F402`), f-strings without placeholders (`F541`), plus `E401`, `E711`,
  `E712`, `E713`, `E714`, `E731` and `E741`.
- Shared diagnostic helpers (`frontend/diagnostics.py`) used by the parser,
  emitter, displacement and reachability code.
- Generated material/model tables in the guide
  (`mapdsl/backend/asset_tables.py`, `tools/generate_asset_tables.py`) with a
  drift test against `asset_db.json`.

### Changed
- Split every production function >= 120 lines into smaller private helpers
  (parser, emitter, brush helpers, preview, displacement/reachability and the
  reverse converter/recognizers). All production functions are now < 120 lines.
- Shared helper implementations: `prism()`/`cylinder()` use one convex
  extrusion core (`_extrude_convex_sides`), the chamfer/bevel/clip family
  uses one edge-plane cutter (`_chamfer_edge_brush`) plus shared edge-selector
  and AABB helpers, and `wedge()` builds all four directions from one face
  table. Geometry output is unchanged (verified against a before/after plane
  snapshot).
- Plane-key canonicalisation and 2D face projection now live once in
  `midend/map_utils.py` and are shared by scatter, face refs, displacements,
  brush dedupe and the duplicate-plane validator.
- The VMF parser keeps `groupid` and `visgroupid` on `RichSolid` instead of
  reading and dropping them.
- Emit-time grid snapping no longer quantizes finished geometry: it only removes
  sub-thousandth float noise, so thin brushes can no longer collapse.
- Static lights in the examples are unnamed (a `targetname` costs a VRAD lightmap style).
- Coplanar sides are merged before a solid is emitted; surviving duplicate planes are an error.

### Fixed
- Duplicate planes and degenerate faces caused by grid snapping.
- Named static lights that nothing targets are reported.
- Displacement `lightmapscale` survives the VMF round-trip.
- `union()` no longer consumes its own result.
- Displacements survive winding correction.
- Multi-face displacements round-trip: a brush with dispinfo on several sides is
  emitted as one base brush plus one `displacement` block per face.
- Malformed brush-helper arguments (wrong arity, impossible shape) are compile
  errors instead of Python tracebacks.
- Sheared prisms/cylinders are recovered from the wall planes on the tilted cap
  plane (correct height and shear-pivot-compensated origin) instead of a single
  cap triangle. Helper coverage on the fixture corpus rose from 77.1% to 85.4%
  and rejections fell from 12 to 4.
- General sheared-prism fallback (`reverse/sheared_fit.py`): solves all six
  shear components, pre-compensates the profile for the forward helper's shear
  pivot and measures the origin by simulation, gated on cap congruence, emitted
  volume and AABB. Helper coverage with the guard on is now **94.8%**, equal to
  the no-guard number.
- Chamfer recognition verifies the edge form by construction instead of
  demoting large chamfers to clips, so a 32-HU chamfer on a 24-HU slab is
  emitted as the edge form that reproduces it.
- Sheared-prism cap detection now requires the cap planes to be parallel
  within one degree, so a wedge's bottom/slope pair is no longer falsely
  claimed (two fewer wasted recompiles per corpus run).
- The recognition guard no longer treats parser *warnings* as a failed
  candidate -- only errors. A no-op face override (a warning) was rejecting
  hundreds of otherwise-exact recognitions on decompiled maps; real-map helper
  coverage rose from 63.2% to 94.8% (cs_office 96.5%, de_dust2 96.2%,
  de_inferno 93.3%).
- The round-trip oracle and the recognition guard compare AABBs with a real
  1 HU tolerance instead of discontinuous bucketing, which used to reject
  geometrically identical solids straddling a .5 boundary.

### Removed
- Dead `mapdsl.py.bak.*`, the old matplotlib preview backend and generated fixtures in `src/`.
- The root `vmf_to_mapdsl.py` shim and the stale `src/run_tests.py` smoke runner;
  `python -m mapdsl` / `python -m mapdsl.reverse.converter` replace them.


