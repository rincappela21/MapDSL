# MapDSL cleanup plan

Living plan for turning the project into a presentable, maintainable repo.
Ordered by leverage: stabilize, then make it usable, then make it clean.

Status: **Phases 0-6 done** (Phase 6 closed with explicit deferrals for
game-install tooling and preview polish). Phase 7 (release) is next.

---

## Phase 0 — Stabilize  ✅

- [x] Fix destructive emit-time grid snapping (8-HU floor on grid 64 collapsed to 0)
- [x] Regression check for the snapping bug (`verify_fixes`: 162 passed)
- [x] Unname static lights in examples (a name costs a VRAD lightmap style)
- [x] Delete dead backups, old matplotlib preview backend, generated fixtures in `src/`
- [x] Move local map builds to ignored `maps/`; ignore `*.bsp`, `*.prt`, `*.vmx`
- [x] Full gate green: round-trip 91/91, fuzz 200/200, examples 18/18

**Exit:** clean `git status`, `python run.py test` green. Reached.

---

## Phase 1 — Make it look like a project

- [x] `README.md`: what/why, hero screenshot, install, quickstart, feature
      table, status + limitations link, architecture sketch
- [x] `LICENSE` (MPL-2.0), `CONTRIBUTING.md`, `CHANGELOG.md`
- [x] `pyproject.toml` with metadata and a `mapdsl` console script
      (keep `run.py` as the no-install path)
- [x] Consolidate docs under `docs/` with an index; audits to `docs/history/`
- [x] Curate a few screenshots into `docs/images/`; untrack `previews/`
- [x] Untrack `wheels/` and root-level generated map artifacts (keep `.vmdsl`
      sources; move outputs to the ignored archive)

**Exit:** a stranger can clone, install, run one example, and understand the
project from the README alone.

---

## Phase 2 — Testing & CI backbone

- [x] Adopt pytest; wrap the `verify_fixes` checks for now (porting them to
      individual tests is incremental work), mark the wrapper `slow`
- [x] Unit tests for lexer/parser/brush helpers/emitter; round-trip stays integration
- [x] `ruff` configured with correctness rules only; coverage measured
      (baseline 10% on the pytest layer - the round-trip suite runs in
      subprocesses and is not counted)
- [ ] Make the 3 OS x 4 Python CI matrix actually green (needs a remote run)

**Exit:** fast suite < 60 s, CI green everywhere, no silent baseline drift.
The pytest layer runs in ~15 s including the regression wrapper; expanding
`ruff` rules and porting `verify_fixes` into real pytest tests continues as
files are touched.

---

## Phase 3 — Documentation truth pass

- [x] Review `LIMITATIONS.md` against the code (fixed the stale "N/A (no CSG)"
      claim; added a last-reviewed date)
- [x] One canonical spec, one user guide, one limitations page
- [x] Fold the audits into `docs/history/` (with an index) + one `docs/KNOWN_ISSUES.md`
- [x] Doc-drift test for the helper/CLI reference tables
- [x] Generate the material/model tables from `asset_db.json`

**Exit:** no doc claim contradicts code or another doc. Mostly reached; the
asset tables remain hand-maintained and are tracked in `KNOWN_ISSUES.md`.

---

## Phase 4 — Code consolidation

- [x] Package layout: `mapdsl/` with `frontend/`, `midend/`, `backend/`,
      `reverse/`, `preview/`, and `cli.py`
- [x] Delete duplicate wrappers and dead code (root converter shim,
      `src/run_tests.py`, old preview backend)
- [x] Extract shared geometry primitives into `midend/map_utils.py`:
      axis aliases, plane normal, unsigned plane key, 2D projection/AABB
      (now used by scatter, face_ref, displacement, brush_helpers and the
      emitter's duplicate-plane validator)
- [x] Declarative reverse-recognizer registry (`reverse/registry.py`): one
      ordered table replaces the dispatch if-chain while keeping each
      variant's suppression key (order pinned by tests)
- [x] Shared reverse cross-section module (`reverse/extrusion.py`): the 2D
      half-plane clipper and cap-plane profile recovery used by the prism/
      cylinder/wedge fits, plus cheap candidate self-checks (emitted volume,
      cap congruence)
- [x] Extract the remaining shared modules: error helpers
      (`frontend/diagnostics.py`), and the VMF key-value writer
      (`backend/vmf_writer.py`)
- [x] Unify overlapping helper implementations (cylinder -> prism, wedge,
      frustum, chamfer/clip) behind the intent-named wrappers
- [x] Refactor the functions >= 120 lines into smaller helpers (all 60
      production functions split; unit and regression suites stay green)

**Exit:** no file over ~1.5k lines, one copy of each shared routine, real
package imports (no `sys.path` bootstraps).

The package move is done: every module now imports through `mapdsl.*`, there
are no `sys.path` bootstraps, and the suite stays green. The remaining items
are internal consolidation, not layout.

---

## Phase 5 — Reverse-conversion fidelity

- [x] Canonical R·S factorization for sheared boxes (was already implemented
      as a no-rotation split + QR fallback)
- [x] Recover sheared cylinders/tilted-cap prisms from wall planes on the
      actual (tilted) cap plane instead of a cap triangle; fix the height,
      origin (shear pivot compensation) and share the 2D half-plane clipper.
      Measured helper coverage on the fixture corpus: **77.1% -> 85.4%**
      (rejections 12 -> 4)
- [x] Replace the discontinuous AABB bucketing in the oracle and guard with a
      real 1 HU tolerance
- [x] General sheared-prism fit (`reverse/sheared_fit.py`) as a fallback: solve
      the six shear components from `S e = V/H` and `S^T N = (N . V/H) e`,
      pre-compensate the profile for the forward helper's shear pivot, measure
      `origin` by simulating the helper, and gate candidates on cap congruence,
      emitted volume and AABB. Sheared wedges and the rotated+sheared cylinder
      are recovered. Helper coverage with the guard on: **75% -> 94.8%**,
      now equal to coverage with the guard off (validation costs no fidelity).
- [x] Chamfer edge form is verified by construction (build the edge form and
      compare half-spaces) instead of demoting large amounts to a clip.
- [x] 5 solids still fall back to `raw`, but none because the guard rejected a
      good fit: they have no recognizer candidate at all (complex CSG groups
      and shapes outside the current families). The one remaining rejected
      candidate (`cylinder_rot` on a rotated+sheared cylinder) is recovered by
      the prism fallback, so it costs no fidelity. Documented in
      `KNOWN_ISSUES.md`.
- [x] Per-shape characterization tests (`tests/unit/test_recognizer_characterization.py`):
      compile a small shape, reverse it, assert the surviving helper family;
      known gaps are non-strict xfails
- [ ] Small committed real-world fixtures; large-map runs stay opt-in
- [ ] Expand the fuzzer; track volume-delta severity, not just pass/fail

---

## Phase 6 - Feature gaps: closed

Closed with explicit deferrals; nothing here blocks a release.

1. BSP-aware leak/vis validation
   - [x] Leak check on the AST (`check --leak`, `midend/leak_check.py`): grid
         flood fill from outside, exact convex-brush tests, coarse leak path,
         func_detail does not seal, auto-skybox is noted. Unit-tested.
   - [x] Vis/detail analysis (`check --vis`, `midend/vis_estimate.py`):
         exact ray enclosure test lists world brushes that are safe to mark
         `func = detail`. Unit-tested.
   - [x] BSP leaf estimate: recursively split space by structural brush
         planes, prune empty regions, count empty leaves (solid cells and
         func_detail excluded). Capped, so it is a lower bound on huge maps.
   - [ ] Optional `--bsp` shell-out to vbsp/vvis/vrad: deferred. It needs a
         Source SDK install to verify, and running the real tools belongs in
         the user's build pipeline rather than the compiler.
2. Editor organization
   - [x] `group { }` and `hidden { }` blocks, plus `hidden = true` attributes,
         emitted as group metadata/`groupid` and the editor hidden flag
3. Texture controls
   - [x] `align = L|R|T|B|C|center` (Hammer justify) and `rotate_texture = theta`
         at brush and per-face level
   - [x] Reverse path: explicit `uaxis`/`vaxis`/rotation are written back as
         `face <sel> { ... }` overrides on recognized solids (axis-aligned
         faces; non-axis faces keep derived axes)
   - [ ] Justification against real VMT pixel dimensions: deferred until the
         asset pipeline can read VMTs (currently 512x512 is assumed).
4. Displacements
   - [x] Multi-face displacements: the reverse converter returns every
         displaced side and emits the base once with one block per face
5. Asset validation / preview / CLI
   - [ ] VPK parsing, `--game`, sound/particle validation, `rebuild-asset-db`
         and `fetch-fgd`: deferred. These need a game install (and VPK
         parsing) to be meaningful; the flat `asset_db.json` works today.
   - [ ] Preview extras (smooth shading, shadows, contact sheet, transparent
         background, displacement tessellation, MDL props): deferred polish;
         the flat-shaded preview already renders the map.
   - `list-assets` remains a small future CLI convenience.

---

## Phase 7 — Release

- [ ] Tag `v0.1.0`, release notes, demo map + preview, clear
      "what works / what doesn't" section

---

## Backlog (deferred Phase 4 cleanup)

Return to these after the high-value work; none block other phases.

- [x] Extract the shared VMF key-value writer (`backend/vmf_writer.py`):
      escaping and `"key" "value"` lines, used by the emitter and the
      displacement writer
- [x] Extract shared error helpers (`frontend/diagnostics.py`): the parser,
      emitter, displacement and reachability code build diagnostics through
      `diagnostic()`/`error()`/`warning()`/`info()`
- [x] Unify the remaining overlapping helper implementations behind the
      intent-named wrappers: `prism()` and `cylinder()` share
      `_extrude_convex_sides` (same coordinate mapping and wall builder, with
      the two face structures kept because face refs resolve before plane
      collapsing); the chamfer family shares `_chamfer_edge_brush`,
      `_parse_edge_selector` and `_brush_aabb`; `wedge()` uses one face table
      for all four directions; `frustum()` shares `_BOX_FACE_KEYS` with the
      box construction
- [x] Refactor the 59 functions that are still >= 120 lines (worst:
      `_try_cylinder_rotated`, `_try_elliptical_cylinder_cutter`,
      `recognize_rotated_box`); remaining production functions are < 120 lines
- [x] Remove dead imports and unused variables flagged by `F401`/`F841`
      (converter, emitter, parser, brush helpers, recognizers, tests)
- [x] Expand the `ruff` rule set one rule family at a time: `F401`, `F402`,
      `F541`, `F811`, `F841`, `E401`, `E711`-`E714`, `E731`, `E741` are on
- [x] Generate the guide's material/model tables from `asset_db.json`
      (`mapdsl/backend/asset_tables.py`, `tools/generate_asset_tables.py`,
      drift test in `test_doc_drift.py`)
- [ ] Parser: unknown `key = value` in side blocks is read and discarded
      without a diagnostic (noted in `KNOWN_ISSUES.md`; needs storing or an
      `unknown_side_key` warning)
- [ ] Placement snapping: snap the object position/transform to the declared
      grid instead of quantizing geometry (author's intended semantics)
- [ ] Face-local grids: position things on a box face using a grid in the
      face's own frame (builds on the face-ref / place-on system)

---

## Post-1.0

Everything deferred from Phase 6 and Phase 4, in one place.  On GitHub these
should become Issues under a `post-1.0` milestone (see ROADMAP.md); this file
is the maintainer's summary.

- `--bsp` shell-out to vbsp/vvis/vrad when a Source SDK install is available
- VMT parsing: real texture dimensions for `align = fit` / justify
- VPK parsing, `--game`, sound/particle validation, `rebuild-asset-db`,
  `fetch-fgd`, `list-assets`
- Preview extras: smooth shading, shadows, contact sheet, transparent
  background, displacement tessellation, MDL props
- Placement snapping (grid applies to object position/transform, not geometry)
- Face-local grids for `place on`
- General 3D shear fit for the remaining sheared-wedge residue
- CSG group re-merging (recover `subtract(parent, cutter)` from decompiled
  fragments instead of emitting each fragment raw)
- Parser: unknown `key = value` in side blocks should warn instead of being
  silently discarded

---

## Open design questions

- Grid semantics (clarified by the author): the grid is meant to snap an
  object's *placement / transform* (where a brush, prop or entity sits), not
  the vertices of finished geometry. Current behaviour: helpers use the grid
  while constructing, and emit-time snapping is noise-only (so it cannot move
  or collapse a plane). Placement snapping is NOT implemented yet. A related
  idea: a face-local grid for `place on`/`at` so things can be positioned
  exactly on a face. The face-ref/place-on infrastructure already exists, so
  that is still open, not sailed.
