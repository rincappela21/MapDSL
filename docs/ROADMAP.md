# MapDSL — Roadmap & Remediation Plan

> **Status: historical working log.** This file records the plan and the
> measurements as each phase landed, including the old `src/` paths. It is kept
> for the reasoning and the before/after numbers. For the current state see
> [PLAN.md](PLAN.md), [CHANGELOG.md](../CHANGELOG.md) and
> [KNOWN_ISSUES.md](KNOWN_ISSUES.md).

Concrete, ordered plan for (a) fixing round-trip fidelity and (b) closing the
capability gaps that keep this from being a fully-fledged map-authoring tool.

Ordering principle: **protect the baseline → build the measuring stick → apply
the keystone fix → fix what the measurement still shows broken → close spec
gaps → make it a tool → go beyond VMF.** Each phase has a runnable exit
criterion so "done" is never a judgement call.

---

## Baseline (measured, not estimated)

| Check | Result | Command |
|---|---|---|
| Regression harness | **124 passed, 0 failed** (47 baseline, +6 Phase 1, +5 union, +13 FGD, +12 texture, +18 displacement, +11 prefab/include, +5 real-world quirks, +7 Phase 5) | `python src/verify_fixes.py` |
| Round-trip matrix | **91 / 91 (100%)** — was 38/88 (43%) before Phase 1, 88/88 after Phase 4 | `python tests/run_tests.py` |
| Helper coverage on `tests/out/vmf` | **75.0%** with the guard, 95.8% without (was 71.1% after Phase 4) | `python tests/measure_recognition_fidelity.py tests/out/vmf` |
| Fuzz round-trip | **1000 / 1000**, 70 s, 84.1% avg helper coverage | `python tests/fuzz_roundtrip.py --iters 1000` |
| All fixtures compile → reverse → recompile | 91/91 | (stage columns in the report) |
| Example compiles | **17 / 18** (1 intentional failure: `broken_test.vmdsl`) | `for f in examples/*.vmdsl; do python src/mapdsl.py compile "$f" -o /tmp/x.vmf; done` |
| Preview render | OK (PNG emitted) | `python src/mapdsl.py preview …` |

Round-trip breakdown by directory:

| Directory | Pass | Why it fails |
|---|---|---|
| `chamfer_angle` | 5/5 | — |
| `cylinder_ellipse` | 11/12 | `cyl_ellip_rot30_x2_x` |
| `cylinder_extra` | 2/2 | — |
| `wedge_extra` | 1/1 | — |
| `shear` | 7/9 | `shear_full`, `shear_wedge` |
| `interaction` | 1/3 | `interact_bevel_near_subtract`, `interact_rotbox_subtract` |
| `rotated_box` | 4/14 | 10 fixtures, all non-45° or multi-axis angles |
| `shear_stress` | **7/42** | 35 fixtures — sheared box/cyl/prism/wedge + transform variants |

**Excluding `shear_stress` + `rotated_box`: 27/32 (84%).** 45 of the 50 failures
live in those two directories.

**Important:** every failure is *geometric*, not a crash. `compile`, `reverse`
and `recompile` succeed for all 88; only the geometry comparison fails. The
oracle (`src/vmf_roundtrip_check.py`) checks solid AABBs, entity count, AND a
decomposition-insensitive volume — so a FAIL means the rebuilt solid really is a
different shape.

**Root cause (confirmed on one case):** recognizers return a *confident wrong*
answer instead of falling back to `raw`. Example — `shear_stress/box_shear3_1`
is a sheared box; the converter emits `wedge(…) shear=…`, and the rebuilt solid
has **20% less volume** (9,793,314 → 8,158,893 HU³) while the AABB is off by
only ~1 HU. A laxer oracle would have passed it. The fix for this class is
already written up in [research/comprehensive_review.md](../research/comprehensive_review.md)
§5.4 ("Round-Trip Validation") — it was proposed but never implemented.

---

## Phase 0 — Protect the baseline (0.5 day)

**Why first:** every later phase is measured as a delta from here, and right now
there are **26 modified, 1 deleted and 8 untracked files** and **nothing
committed** — the entire history of the portability + audit work exists only in
the working tree.

1. Commit the outstanding work (needs your go-ahead — I won't commit unasked).
2. Remove stray artifacts from the tree:
   - `examples/spawnflag_test.vmf` (generated)
   - root-level generated `*.vmf` / `*.png` scratch output
   - `src/*.before_debug_visgroups`, `src/mapdsl.py.bak.*`
   - `src/preview.old_matplotlib_backend/` (dead backend)
3. Consolidate the duplicate converter copies: `src/vmf_to_mapdsl.py`, root
   `vmf_to_mapdsl.py`, `vmf_to_mapdsl_local.py` → one module + thin wrappers.
4. Resolve the `worklog.md` contamination: it currently holds ~2,200 lines of
   unrelated AI-lawsuit research; `WORKLOG.md` shows deleted and `WORKLOG-old.md`
   untracked (case-insensitive filesystem collision on Windows). Restore the
   real MapDSL worklog or split it out.
5. Fix doc drift so the docs match reality:
   - [LIMITATIONS.md](LIMITATIONS.md) claims `subtract` is an "MVP stub" and
     `intersect` "returns A unchanged" — both are false now (see
     [MAPDSL_GUIDE.md](MAPDSL_GUIDE.md) §5).
   - [MAPDSL_GUIDE.md](MAPDSL_GUIDE.md) has two `## 17` sections (Preview
     Rendering, Reachability Validation).
6. Add `run.py test` that runs: `compileall`, `verify_fixes`, example compiles,
   and the non-stress round-trip dirs — plus a CI workflow calling it (needs a
   remote; the script is the durable part).

**Exit:** clean `git status`, `run.py test` green, no doc claim contradicts code.

---

## Phase 1 — Self-validating recognition (1–2 days) — **keystone**

**Why second:** it is small, self-verifying by construction, and it converts an
entire class of *silent geometry corruption* into a safe, faithful `raw`
fallback. It also cleans the signal for the Phase 2 fuzzer.

**What:** before accepting a recognizer's output, re-run the forward path on the
candidate and compare against the original solid. Accept only if it reproduces
the geometry within tolerance; otherwise fall back to `raw`.

1. In `src/vmf_to_mapdsl.py`, wrap the per-solid dispatch. For a candidate
   recognition, reconstruct the sides it would emit (reuse `brush_helpers` +
   `emitter` — do **not** write a second geometry path) and compare to the
   original solid on: solid volume, per-face plane, AABB, within a tolerance
   (grid-aware, since fixtures run at `grid = 1`).
2. Skip validation where it is provably redundant (`box`, `raw`) to keep the
   common case cheap; validate the shape-impostor recognizers first
   (`wedge`, `cylinder`, `prism`, `angled_wall`, `bevel`, `clip`, sheared box).
3. Add `--no-validate` as an escape hatch, and report
   `validated=N rejected=M` in the existing `Helper stats:` line so the effect
   is visible on every run.
4. Reuse the existing per-map call caps (`_shear_rot_call_count` in
   `src/box_recognition.py`) to bound cost — validation must not destabilise the
   BFS/`O(n²)` pass on large maps.

**Exit criteria (all measurable):**
- `verify_fixes` still **47/47**.
- Round-trip PASS count **strictly increases** (wrong recognitions become
  faithful `raw`).
- **No fixture regresses** PASS → FAIL.
- `Helper stats:` reports a non-zero `validated` count (proving it ran).

---

## Phase 2 — Round-trip fuzzer + fidelity metrics (2 days)

**Why third:** you cannot fix what you cannot measure, and a hand-written matrix
only covers cases you already thought of. This is the measurement
infrastructure for Phases 3+.

1. New `tests/fuzz_roundtrip.py`, seeded and deterministic:
   - Generate random brush soups: random helper + random parameters, including
     `shear`, `rotate`, `scale`, `array`, `mirror`; random materials; snapping
     to a random grid power-of-two.
   - Pipeline: compile → reverse → recompile → compare using
     `src/vmf_roundtrip_check.py` as the oracle.
   - Add a **per-solid volume delta metric** so we measure degrees of badness,
     not just pass/fail.
   - On violation, write a minimized repro to `tests/fuzz_failures/` and print
     the seed. `--seed N`, `--iters N`, non-zero exit on any violation.
2. Wire into `run.py test` as a bounded run (e.g. 200 iterations in CI, 2000+ locally).

**Exit:** 1,000 iterations complete in < 5 min; failures are reproducible from
seed; the currently-known shear class is reproduced by the fuzzer (sanity check
that the generator reaches that region of the space).

---

## Phase 3 — Fix the recognition classes (3–5 days, driven by Phase 2)

**Reframed after Phase 1 ran.** The guard rejects any recognition that does not
reproduce the solid. That fixed the geometry (round-trip 38 → 87) but dropped
helper coverage on the transform fixtures from 95.8% to 29.5% — 63 candidates
are now thrown away as wrong. So Phase 3 is no longer "make the round-trip
pass" (it does); it is **make those recognitions correct so they pass
validation again** — recovering helper fidelity *without* losing geometry.

The success metric is therefore **helper coverage at a fixed round-trip
baseline**: raise coverage while `python tests/run_tests.py` stays ≥ 87/88.
Measure with `python tests/measure_recognition_fidelity.py tests/out/vmf`
(reports on vs off).

1. **Shear + rotated box** — `src/box_recognition.py`
   (`_try_sheared_box`, `_try_sheared_rotated_box`). Accounts for most of the
   63 rejections.
2. **Sheared cylinder / prism / wedge** — the `*_shear_*` fixtures.
3. **Recognizer preemption in interaction cases** — `interact_rotbox_subtract`
   is the one remaining round-trip failure.
4. **Rotated elliptical cylinder** — `cyl_ellip_rot30_x2_x`.

**Exit:** helper coverage back above ~90% while round-trip stays ≥ 87/88 and
**no fixture regresses**; every remaining rejection documented with its reason.
Report before/after for *both* numbers.

---

## Phase 4 — Close the documented spec gaps (5–8 days)

Each item ships with a fixture in `tests/` and an entry deleted from
`LIMITATIONS.md`. Ordered by user-visible value:

1. **FGD parsing** — highest value. Replaces the hardcoded spawnflag table in
   `src/parser.py`, and unlocks classname / keyvalue / I/O-signature validation
   (the guide already warns about outputs to nonexistent entities; FGD makes it
   exact). Also fixes spawnflag *names* in reverse conversion.
2. **Real CSG** — `intersect` / `hull` / `union`. `subtract`, `intersect` and
   `hull` are **verified working**; only `union` is broken (see below). Either
   fix it or remove it from both docs — do not leave the guide and LIMITATIONS
   contradicting each other.
   - **`union(A, B)` is a confirmed silent-failure bug** (`src/parser.py`, CSG
     consume list): the parser marks union's `ref()` arguments `_csg_consumed`,
     but `union_brushes` (`src/brush_helpers.py`) returns *those same brush
     objects* as its result — so consuming the inputs consumes the result and
     both brushes vanish with no error. Either drop `union` from the consume
     list, or have `union_brushes` return copies. Only exercised by a generated
     fixture outside the round-trip harness, so the fix is low-risk.
3. **Texture system** — `align = world|face`, `scale = N`, `lock = true`.
4. **Displacement** — `subdiv`, real `offsets`/`offset_normals`/`allowed_verts`,
   and reject displacement-on-brush-entity (spec requires an error). **Landed**,
   see §4.4 below.
5. **Prefab/include** — namespaced `include … as ns`, `${VAR}` expansion,
   `$param` arithmetic inside helper arguments. **Landed**, see §4.5 below.

---

## Phase 5 — Tool-ification (3–4 days)

1. Unified **`vmfdsl`** CLI: `compile`, `check`, `preview`, `convert`, `diff`,
   `rebuild-asset-db`, `list-assets`, `fetch-fgd`. Three of these are already
   named in [LIMITATIONS.md](LIMITATIONS.md) and do not exist.
2. `pyproject.toml` + `console_scripts` entry point so it is `pipx install`-able;
   keep `run.py` as the no-install path.
3. `README.md` — what it is, why, install, 5-minute quickstart.
4. **Kill doc drift permanently:** generate the guide's material/model/spawnflag
   reference tables from code, or add a test that fails when they diverge.

**Exit:** on a clean machine, `pipx install .` then `vmfdsl compile x.vmdsl`
works; guide tables provably match code.

---

## Phase 6 — Beyond VMF: BSP-aware validation (1–2 weeks, expansive)

VMF is not the finish line. Leaks, visleaf explosion, areaportal/hint behaviour
and `func_detail` optimisation only appear *after* VBSP — and those are what
actually determine whether a generated map is good.

1. **Leak check** mirroring VBSP logic: trace from outside the world hull; on
   leak, report the first leak path. This is the single most common fatal map bug.
2. **Visleaf estimate** + warnings for `func_detail` candidates.
3. Optional **`--bsp`**: detect and shell out to `vbsp`/`vvis`/`vrad` when a
   game dir is available.

**Exit:** a known-leaky example is reported leaky *with a path*; a sealed example
is reported sealed; zero false leak reports across all 20 examples.

---

## Explicitly out of scope

- **Physics simulation / baking (§16)** — stays deferred, as documented.
- **ML classifier for recognition** — `research/comprehensive_review.md` §2.5
  correctly concludes it is overkill at 9 helper types; revisit only if the
  hand-tuned approach provably plateaus after Phase 3.

---

## Cross-cutting rule

Every phase reports **before/after numbers** from `src/verify_fixes.py` and
`tests/run_tests.py`. No phase is "done" on prose alone, and no check is
weakened to make a number look better — a FAIL that is understood and documented
is worth more than a threshold quietly relaxed.

---

## Landed — Phase 0 + Phase 1

### Phase 0 (commit `dbe0c52`)
- Replaced the root `vmf_to_mapdsl.py` (a byte-identical copy of the `src/` file)
  with a thin delegating launcher; deleted the dead `vmf_to_mapdsl_local.py`
  fork and the `*.before_debug_visgroups` backups.
- Corrected the docs against measured behaviour: `subtract`/`intersect`/`hull`
  work; **`union` silently emits nothing** (root cause found in the parser's
  CSG consume list). Guide's duplicate `## 17` renumbered to 21.
- Added `run.py test` + `.github/workflows/ci.yml`; set `core.filemode=false`
  (Windows cannot store the exec bit, which kept the tree permanently dirty).

### Phase 1 (self-validating recognition)
Added a guard in `src/vmf_to_mapdsl.py`: a candidate recognition is re-compiled
and its half-space set compared to the original solid; on mismatch the solid
falls back to `raw`. `--no-validate` bypasses it.

| Metric | Before | After |
|---|---|---|
| Round-trip PASS | 38/88 (43%) | **87/88 (99%)** |
| Regressions | — | **0** (49 fixed, 1 still failing) |
| `verify_fixes` | 47/47 | **53/53** (+6 guard tests) |
| Suite runtime | 493 s | 486 s (no measurable cost) |
| Helper coverage (`tests/out/vmf`) | 95.8% | 29.5% (**the cost**) |

**Interpretation:** the 49 fixtures that flipped to PASS prove the rejected
recognitions were emitting *wrong geometry* — had they been faithful, keeping
them would also have passed. So the guard is not over-rejecting; it is
exposing that the shear/rotated-box recognizers were confidently wrong. The
coverage drop is real and is exactly what Phase 2/3 exist to recover.

**Caveat on the coverage number:** the 88-fixture corpus is 56 shear/rotbox
stress cases, so 29.5% is *not* representative of normal maps — on the real map
`multi_subtract_test.vmf` validation changed nothing (100% helper coverage both
ways, ~1% runtime cost), because those solids take the multi-brush subtract
path rather than the single-solid recognizers.

---

## Landed — Phase 2 + Phase 3

### Phase 2 (`tests/fuzz_roundtrip.py`)
Seeded, deterministic, in-process fuzzer: `compile → reverse → recompile`, compared
with the Phase 0 oracle (`src/vmf_roundtrip_check.py`) plus a per-solid relative
**volume delta** (severity, not just pass/fail), minimization, and repro dumps to
`tests/fuzz_failures/`. Wired into `run.py test` as a bounded 200-iteration stage
(`--fuzz-iters N`, `0` to skip; skipped by `--quick`).

| Exit criterion | Result |
|---|---|
| 1,000 iterations in < 5 min | **58 s** (58 ms/iteration) |
| Failures reproducible from seed | Yes — `--seed/--iters` fully determine the run; `--replay <file>` re-runs a saved repro |
| Generator reaches the known shear class | **Yes** — 300-map selftest: `shear=145, shear_rot=70, transform=33, box=138, cylinder=75, wedge=72, angled_wall=64, prism=42, bevel=23, cube=67` |
| Violations at seed 0 / seed 7 | **0 / 0** |

`--selftest` prints the shape-family histogram, because a clean run only means
something if the generator actually emits the shapes that were broken.

### Phase 3 (recognition fidelity, 29.5% → 71.1%)

| Metric | Phase 1 (guard on) | Now |
|---|---|---|
| Round-trip PASS | 87/88 | **88/88 (100%)** |
| Helper coverage | 29.5% (25/… solids) | **71.1% (64/90)** |
| Validated / rejected candidates | — | 62 validated, 27 solids rejected |
| `verify_fixes` | 53/53 | **53/53** |
| Fuzz (1,000 iters) | n/a | **0 violations** |

What was actually wrong, in the order it was found:

1. **The emitter rotated `box(..., angle=…)` about the wrong point.** With no
   shear, `box()` passed no centre to `_apply_rotation_to_sides`, which defaults
   to the *mean of the side-plane points*. Triangulation puts different numbers
   of points on different faces, so that mean is biased: for
   `box((-8 -64 0) (8 64 128), angle=(30 0 0))` it was **(0, −0.95, +3.55) HU** off.
   The forward compiler therefore emitted a brush 3.5 HU away from what the
   MapDSL asked for — a geometry bug first, and the reason the reverse
   converter could never re-derive a `box()` that reproduced its own output.
   Fixed by always passing the min/max centre (`brush_helpers.box`). This is
   also what fixed the last round-trip failure (`interact_rotbox_subtract`).
2. **Rotated-box extents were taken from the rotated AABB.** `angled_wall`
   reports the bounding box of the *rotated* solid; `box(min, max, angle)`
   wants the box *before* rotation. Feeding rotated extents in double-rotated
   the result (10 of 14 `rotated_box` fixtures fell back to `raw`). Extents are
   now recovered by inverse-rotating the vertices, and the box centre comes
   from the **mid-planes of the three slabs** (`_pair_plane_center`) rather
   than from point statistics, which are biased by grid snapping.
3. **The guard's comparison was made to judge the written VMF, not the AST**
   (6-significant-digit rounding + grid snap + the harness's own 1 HU AABB
   rule), and to compare oriented half-spaces rather than supporting planes.
   Without this the guard accepted fits that the harness then failed.
4. **Recognizer variants now have their own suppression keys**
   (`prism_shear`, `wedge_shear`, `wedge_rot`, `cylinder_shear`,
   `cylinder_rot`, `aw_simple`), so a wrong plain claim no longer prevents the
   sheared/rotated attempt on the retry pass. They share their family's counter;
   `_STAT_KEY` keeps the rejection path reversing the counter it incremented
   (without that, rejected candidates inflated the counts — caught by solids
   jumping 90 → 114 in the fidelity report).

### Remaining rejections (27 solids, documented rather than hidden)

> **Update:** the sheared-prism recovery in Phase 5 cut this to **4 rejections**
> (85.4% helper coverage with the guard on). The current list is in
> [KNOWN_ISSUES.md](KNOWN_ISSUES.md); the table below is the original snapshot.

| Claim that was rejected | Count | Fixtures | Measured cause |
|---|---|---|---|
| `prism_shear` | 18 | `cyl_shear3_*`, `cyl_shear6_*`, `cyl_shear_scale_*`, `transform_shear_cyl_1`, `prism_shear_1/3/5`, `wedge_shear_0/1/3`, `cyl_ellip_rot30_x2_x` | The sheared-prism fit reaches these first and models them as an extruded polygon with tilted caps; re-compiled, the cap normals/offsets differ from the original. Sheared **cylinders** would need the cylinder recognizer's own `shear=` path to win here — it currently returns `None` for these, so a prism guess is tried instead and rejected. |
| `wedge_shear` | 5 | `box_shear3_1`, `box_shear6_4`, `box_shear6_7`, `box_shear_scale_2`, `shear_wedge` | Sheared **boxes** are claimed by the sheared-wedge fit before the box path. The exact parallelepiped factorisation does run for them, but returns a decomposition with a large spurious rotation (e.g. `box_shear3_1` → `angle=(-179.8, -10.2, 22.3)`, shear ≈ 0.001–0.18) instead of the intended `angle=(0,0,0)` + pure shear. It is a valid factorisation of the linear map but not the canonical R·S one, so re-emitting it does not reproduce the solid. |
| `angled_wall` | 2 | `shear_xy`, `shear_transform` | Same as above via the rotated-box path (`−180°, 0°, −14°` + shear instead of pure shear). |
| `prism` | 1 | `cyl_ellip_rot30_x2_x` | Rotated elliptical cylinder: the ellipse's axis is neither a principal axis nor a pure rotation of one. |
| `cylinder_rot` | 1 | `transform_shear_cyl_1` | Rotated **and** sheared cylinder — the recognizer covers each separately. |
| `chamfer` | 1 | `interact_bevel_near_subtract` | A bevel adjacent to a subtract cutter; the single-brush chamfer fit cannot express the cutter interaction. |

The single highest-value next step is the canonical R·S factorisation for
sheared boxes (`_try_parallelepiped`): it would recover 7 of the 27 alone, and
the sheared cylinder path another 11.

---

## Landed — Phase 4

| Item | Status | Evidence |
|---|---|---|
| **4.1 FGD parsing** | **Done** | `src/fgd.py`, `--fgd` on compile/check/reverse |
| **4.2 `union`** | **Done** | `union_brushes` returns detached copies; 5 new checks |
| 4.3 Textures (`align`, `scale`, `lock`) | **Done** | `align = world/face/fit`, `scale = N`, texture-locked transforms |
| **4.4 Displacement** | **Done** | real `offsets`/`offset_normals`/`allowed_verts` grids, `flags`, §11.6 validation |
| **4.5 Prefab/include** | **Done** | `as ns`, `${VAR}`/`/` paths, `$param` arithmetic, per-instance re-parse |

### 4.1 FGD parsing
`src/fgd.py` parses the metadata-carrying subset of the FGD grammar: class
declarations (`@PointClass`, `@SolidClass`, `@BaseClass`, ...), `base(A, B)`
inheritance (multi-level, order-independent), keyvalue declarations with types,
`spawnflags(flags) = [...]` lists, and `input`/`output` signatures. Rendering
helpers (`iconsprite`, `studio`, `choices`, `tag`) are skipped rather than
rejected — a partial FGD is still more use than the hardcoded table.

Wiring:

* `parse(source, fgd=...)` — spawnflag names resolve against the **entity's own
  class** first, then the built-in table. Classnames and keyvalues the FGD does
  not declare produce `unknown_entity` / `unknown_keyvalue` **warnings**.
* `compile` / `check --fgd <file>`; a missing or unreadable FGD exits 2.
* `vmf_to_mapdsl --fgd <file>` writes spawnflags back as **names**
  (`StartsOpen | Toggle`), keeping undescribable bits numeric.
* `tests/fixtures/sample.fgd` is the fixture; 13 checks in `verify_fixes`
  cover bit values with gaps, inheritance, validation, and the named round-trip.

**Why bit values are trusted, not renumbered:** stock Source FGDs declare
`1 : "Starts Open"`, `4 : "Non-solid to Player"`, `8 : "Passes BlockBullets"`,
`32 : "Toggle"` — gaps included. Assigning `1 << index` would make `Toggle`=16
and silently change every door in the map. The first implementation did exactly
that; the test suite pins the explicit values.

### 4.3 Texture system

* `align = world | face | fit` at brush level and per-face. `face` lays `u`/`v`
  inside the face plane (`u = n × up`, `v = n × u`, origin at the face's
  lower-left corner); `world` keeps the historic nearest-world-axes projection;
  `fit` scales the texture to the face (assuming 512×512).
* `scale = N` sets the `uaxis`/`vaxis` scale field (default 0.25), at brush and
  face level. It is the texture scale — not the `scale(ref("b"), 2)` geometry
  helper — and the parser only treats it as an attribute when followed by `=`.
* `lock = true | false` (default true) carries explicit UV axes through
  `translate` / `rotate` / `mirror` / `scale` / `shear`. Instead of duplicating
  the maths per transform, `_apply_texture_lock` recovers the affine map
  `p' = A p + t` by least squares from the paired plane points and pushes the
  axes through it (`u' = A⁻ᵀu`, `offset' = offset − t·u'`). That makes it correct
  for non-uniform scale and shear too, not just rotation.
* Unknown `align` values warn (`invalid_align_mode`) and fall back to `world`.
* A face override previously accepted `uaxis`/`vaxis` syntactically but never
  applied them; they are now parsed as Valve-220 axes and honoured.

**Known scope limit:** only faces that *have* explicit axes are moved; faces
using the default projection have no stored tuple to carry. Documented in
LIMITATIONS rather than silently half-implemented.

### 4.5 Prefab / include

* `include`, and its `as <ns>` form, were placeholders: `as` was parsed and
  thrown away, paths resolved only against the *current working directory*, and
  no two prefab libraries could coexist. The include path is now resolved
  against the including file, a leading `/` resolves against the project root,
  and `${VAR}` expands from the environment (`include_env_missing` when unset),
  with nested includes resolving against their own file. `as ns` prefixes
  brushes, brush-entity targetnames, prefabs and same-file `instance`
  references with `ns.`; un-namespaced duplicate prefab names now report
  `name_collision` instead of silently shadowing.
* `$param` arithmetic is what made parameters useless in practice: `-$width / 2`
  and `$height / $steps` failed to parse, so prefab bodies could only use bare
  `$param` where a plain number was expected. `_try_arith` now folds a whole
  operator chain (not one op), `_parse_scalar_with_arith` handles the unary
  form, and bare `$param` works as a positional or `kwarg =` argument.
* Params no longer leak: `params { height = 128 }` used to write `height` into
  the file-wide variable table, so it silently retargeted every later `$height`
  in the map. The prefab body now parses against a saved/restored scope
  (§9.4.4).
* Instance expansion was the last MVP stub: it cloned the default-param brushes
  and scaled Z by `height / default_height`. Each instance now keeps the
  prefab's *tokens* and re-parses the body with the merged params bound, so
  overrides shape the geometry where the body uses them — and one instance's
  override cannot affect another's.

### 4.4 Displacement

* `offsets`, `offset_normals` and `allowed_verts` were the three dispinfo
  sub-blocks the parser could not read: `offsets { ... }` fell through to the
  "unknown attribute" recovery path, and `allowed_verts` (which is a count plus
  flag strings, not `rowN = ...`) had no grammar at all. All three are now
  parsed into the AST and emitted verbatim, alongside the existing
  `normals`/`distances`/`alphas`/`triangle_tags` grids.
* `subdiv` and `flags` are no longer dropped: `subdiv` was already emitted,
  `flags` (2 = no physics, 4 = no hull, 8 = no ray) is emitted when non-zero —
  matching Hammer, which omits the key at 0.
* Oversized/undersized grids now warn (`displacement_grid_size`) instead of
  emitting a malformed `dispinfo`. Vertex grids are `n × n`; `triangle_tags`
  is `(n−1)` rows of `2(n−1)` tags, because each quad cell holds two triangles.
* `src/displacement.py` gained a `validate(map)` pass, run at the end of
  parsing so it shares the syntax-error list (and therefore the exit code).
  It covers §11.6: missing base (`displacement_base_missing`), base on a brush
  entity (`displacement_on_brush_entity`), zero-volume base
  (`displacement_base_degenerate`), ambiguous default `+Z`
  (`displacement_face_ambiguous`), unresolvable selector
  (`displacement_face_not_found`), non-quad face
  (`displacement_face_not_quad`), `power ∉ {2,3,4}`
  (`displacement_power_invalid`) and `power = 4`
  (`displacement_power4_physics`, a warning — 17×17 grids are a known physics
  crasher).
* Face classification needed a real geometry helper: `face_vertex_count`
  enumerates plane triples through the face and keeps points inside the solid.
  Helper brushes (prism/wedge) list each quad face twice, once per triangle and
  not always with consistent winding, so containment is decided against the
  brush centroid and coplanar planes are de-duplicated first.

**Deliberate deviation from §11.6 step 10:** the spec says to synthesise
`offsets` from `normals × distances` when omitted. Hammer-authored VMFs (e.g.
`project_frostpoint/project_frostpoint.vmf`) keep `offsets` at zero while
`distances` is non-zero, because the engine *adds* the two grids. Deriving them
would displace every surface twice, so omissions stay at zero; `offset_normals`
still defaults from the face normal (§11.6 step 11).

### 4.2 `union`
`union_brushes` returned its own inputs as its result. The parser marks a CSG
helper's `ref()` arguments `_csg_consumed` *after* the helper returns, so
consuming the inputs consumed the result: `union(ref("a"), ref("b"))` emitted
zero solids, silently. It now returns detached copies (own `helper_params`
dict), so the flag lands only on the originals. `verify_fixes` asserts the
emitted VMF contains both boxes, that their AABBs are correct, and that
`subtract`/`intersect` still consume their inputs.

---

## Real-world validation (Phase 4 checks against reference VMFs)

The decompiled maps in `reference vmfs/` are the acceptance test that the
fixtures cannot be: junk bytes, VMEX-era encodings and terrain that no test
map models. Two maps were run end-to-end
(`vmf_to_mapdsl` → `compile`) with the Phase 4 build:

| Map | Input | Converted | Re-compile |
|---|---|---|---|
| `arena_byre_d.vmf` | 4.6 MB, 277 displacements | 2.8 MB `.vmdsl`, 116 `displacement` blocks | **EXIT 0**, no diagnostics |
| `koth_winter_ridge_d.vmf` | 3.9 MB, 180 displacements | 2.4 MB `.vmdsl` | **EXIT 0**, 2 × `displacement_power4_physics` |

`arena_byre_d` round-trip counts: solids 2313 → 2314, sides 14005 → 14213,
entities 2753 → 1266 (the entity gap is the pre-existing recognition coverage,
not a Phase 4 regression).

Three defects that only a real map could expose — all found, fixed and pinned
by `verify_fixes`:

1. **`0x1B` output separators.** VMEX-era decompilers write
   `"OnCase03" "storm_relay\x1bTrigger\x1b\x1b0\x1b-1"`. The reverse converter
   copied the byte through, so the `.vmdsl` it produced could not be re-lexed
   (`unexpected character: '\x1b'`). `_fmt_output` now accepts either separator,
   and the lexer skips stray control bytes instead of rejecting the file.
2. **`!activator` was unlexable.** Spec §4.13 says special targets pass through
   verbatim, but `!` had no lexer rule, so any map using `!activator` produced an
   unreadable `.vmdsl`. Identifiers may now start with `!`.
3. **Special targets were "dangling".** `validate_outputs` warned about
   `!activator` / `!self`, which are runtime targets, not entities. They are now
   recognised; anything else starting with `!` gets
   `unknown_special_target`.

The new §11.6 errors were checked against real content before shipping: on five
TF2 maps (`arena_byre`, `koth_winter_ridge`, `arena_nucleus`, `mvm_coaltown`,
`zi_blazehattan`, 1410 displacements total) **every** displacement sits on a
world brush and none has a degenerate base, so `displacement_on_brush_entity`
and `displacement_base_degenerate` do not reject real maps.

**Open finding at the time (fixed in Phase 5): displacements on unrecognised
solids were dropped.** All 277 `dispinfo` blocks in `arena_byre_d` sit on
6-sided solids with no degenerate base, yet only 116 reached the `.vmdsl`. See
Phase 5 below for the fix (277 of 277 now survive, `sum|dist|` identical).

---

## Phase 5 — Terrain fidelity (displacements that survive the round-trip)

**Why:** the Phase 4 result above was the measurement that named the problem.
161 of 277 byre displacements were being dropped, and the ones that were kept
lost their per-vertex data (the reverse converter wrote the grids as comments).
A terrain map converted with MapDSL was a flat copy of itself.

| Work | Result |
|---|---|
| Grids written back verbatim | `normals`, `distances`, `alphas`, `triangle_tags`, `offsets`, `offset_normals`, `allowed_verts`, plus `startposition` and `normal`, are emitted as real blocks. Nothing is re-rounded: the strings come straight from the source |
| Non-box bases | `recognize_displacement` no longer requires `recognize_box`. A terrain brush on an extruded prism is emitted as a named base brush and referenced with `base = ref(...)`, keeping its own sides |
| Displaced brushes kept out of groups | `stairs`/`hollow`/`subtract` clusters are dropped when any member carries `dispinfo`; the helpers cannot express one, so clustering silently flattened the terrain (36 of the missing 161) |
| Slanted faces | New `src/face_frame.py` derives the face's real corners and in-plane basis from the brush's half-spaces. `face = normal(nx ny nz)` selects a face no alias can name, and the emitted `startposition`/`normals` follow the face instead of an axis projection |
| Explicit frame overrides | `startposition = (x y z)` and `normal = (x y z)` let the reverse converter put row0/col0 and the flat normal back exactly where they came from |
| Sheared boxes | The parallelepiped factorisation now reads a pure shear off the matrix's diagonal (no rotation at all) and only falls back to QR/polar when the diagonal is degenerate. A shear no longer comes back as a -180 degree rotation; coverage on the stress corpus went 71.1% → 75.0% |

End-to-end result with the Phase 5 build:

| Map | Displacements kept | Vertex data | Re-compile |
|---|---|---|---|
| `arena_byre_d.vmf` | **277 / 277** | 7877 verts, `sum|dist|` 23949.3 (identical) | EXIT 0 |
| `koth_winter_ridge_d.vmf` | **180 / 180** | 15412 verts, `sum|dist|` 706221.3 (identical) | EXIT 0, 4 power-4 advisories |

Geometry on both maps still passes the decomposition-insensitive check
(volume within 2%, identical union AABB), and a new fixture
(`tests/vmdsl/displacement/disp_slant_normal.vmdsl`) pins the slanted case:
compile → reverse → recompile matches on AABBs, volume, side attributes and
displacement totals. Seven `verify_fixes` assertions cover the syntax, the
face frame, the verbatim grids and the shear factorisation.

**Remaining:** per-face `uaxis`/`vaxis` are still re-derived when a brush is
recognised (reported by `vmf_roundtrip_check` as a side-attribute difference on
real maps), and a brush with displacements on more than one face is not
expressible yet.

---

## Landed — Phase 5.1: hollow must be a closed shell

**Why:** the Phase 5 map runs left exactly one *wrong* result in the corpus.
`recognize_hollow` accepted a 5-box "shell with one face open" (an old
"no floor" allowance) and `hollow()` always emits six boxes, so the missing
face was invented. On `de_inferno_d` that was five rooms: a 5632 × 6272 × 16 HU
skybox floor under each, **+577,036,269 HU³ (+9.9% world volume)** and five
phantom solids. The same allowance also added a floor to `arena_byre_d`'s
overview room (one extra brush).

**Fix:** only a closed 6-box shell is recognised — six distinct faces, one
full-span slab each, equal thickness. That is provably the exact geometry
`hollow(min, max, t)` emits, so a match can no longer fabricate, and a 5-box
room loses the helper call (coverage) instead of gaining a brush (geometry).
`recognize_multi_brush_groups` no longer tries 5-element subsets.

| Map | Before | After |
|---|---|---|
| `de_inferno_d` | 5168 vs **5173** solids, volume off by 577.0 M HU³ (FAIL) | **5168 vs 5168**, volume identical to 0.1 HU³ (PASS) |
| `de_inferno_d` AABB multiset | 51 source-only / 56 recompiled-only | **47 / 47**, all ±0.1 HU rounding |
| `arena_byre_d` | 2313 vs **2314** solids, AABBs FAIL | **2313 vs 2313, AABBs match** (eps 1 HU) |
| `arena_byre_d` side attrs | 8209 only in A / 8423 only in B | 8209 / **8417** |
| `hollow` calls | byre 1, inferno 5 (all 5-box) | 0 (both emit exact boxes/subtract) |
| Genuine 6-box shells | `de_dust2_d`, `de_dust_d` | **unchanged** (still `hollow(...)`) |

`verify_fixes` 127 → **130** checks (open shell not collapsed, no brush invented
in the empty floor footprint, closed shell still recognised). Round-trip and
fuzz suites unchanged.

---

## Diagnosis — Phase 5.2 candidate: the chamfered-box dead zone

Visual review of the `--debug-visgroups` round-trips (Hammer + PNG isolations
rendered with `run.py preview`, artifacts in `tests/out/`, Oct 2026) shows the
~4,800 not-recovered world brushes across the four traced maps are **not** a
miscellany — they are almost all boxes with 1–6 extra 45° corner cuts:

| Map | not recovered | box+1cut | box+2cut | 3–6+ cuts | proper boxes | skew |
|---|---|---|---|---|---|---|
| `arena_byre_d` | 1015 | 181 | 354 | 456 | 9 | ~15 |
| `de_dust2_d` | 795 | 338 | 207 | 212 | 37 | 1 |
| `arena_nucleus_d` | 1059 | 235 | 198 | 587 | 0 | ~39 |
| `de_inferno_d` | 1992 | 350 | 764 | 861 | 7 | ~10 |

PNG isolations of representatives (`tests/out/single_*.png`) show: a 1776-long
trapezoid playerclip beam (profile = hexagon extruded along X), a 988-tall
pentagon-profile clip prism, a chicken-wire beam whose profile is a 6-gon with
two parallel 26.57° walls — i.e. **polygon-profile prisms** — plus a
parallelogram slab (z-sheared box) and one compound (45° chamfer + 26.57°
slope in the same solid).

**Mechanism (per-solid dispatch replay, `tests/out/nr_probe_orig.py`):** on the
original planes, 100% of the not-recovered are *no-claim*. Two adjacent gates
create a dead zone in `recognize_prism` / `recognize_chamfer`:

1. `prism` requires **≥3 non-axis walls** (a Phase C false-positive guard) while
   `chamfer` accepts **exactly 1** — so a box with 2+ chamfered corners is
   claimed by neither. Measured unlock if the gate relaxes to ≥2 walls (keeping
   every other FP gate: area/min-side/aspect/height, plus the validation guard):
   byre **244**, dust2 **366**, nucleus **84**, inferno **1357** — **2051 solids**
   that are clean of tool-texture policy and provably convex-polygon extrusions.
2. `_NON_HELPER_MATERIALS` policy blocks helpers on playerclip / nodraw / skip /
   trigger volumes: byre **465** + nucleus **666** 2+-cut shapes are shape-eligible
   but policy-blocked (dust2/inferno: 0). Decision needed on whether invisible
   volumes deserve helper form — semantically safe because validation re-compiles
   every candidate anyway.
3. The box+1cut family (~700 across maps) stays raw when the sloped face is
   *not* 45° with horizontal-overhang rejected as "wedge-like" — those are
   `clip()` shapes the clip branch refuses (e.g. 26.57° roof slopes).
4. Small tails: 37 proper boxes (dust2, incl. ten 5×13×32 slats and two
   224×256×257 walls) and ~150/map parallelogram slabs (z-shear the shear
   solvers don't attempt). *Both are gone as of the 5.3/5.4 work: the
   census re-run under 5.3 found 8 proper boxes left on dust2, and the
   parallelogram slabs are the rhombic beams 5.3 learned to recognise.*

**Note:** `trigger` never appears — the "trigger boxes" seen in Hammer are
playerclip/nodraw *tool-textured* world brushes (303–916 per map touch nodraw).

---

## Landed — Phase 5.2 (first slice): prism gate + profile noise

**Changes:**

1. **Wall gate ≥3 → ≥2 non-axis walls.** A box with 2+ chamfered corners is
   a convex-polygon-profile prism, so `recognize_prism` now accepts it; the
   1-cut bevel still belongs to `recognize_chamfer` and is guarded by a new
   check ("single 45° chamfer is not stolen by the relaxed prism gate").
2. **Profile point snapping.** Decompiled VMFs carry ~1e-2 HU float noise in
   wall plane points (e.g. z=-319.996 next to z=-320). The old round-to-0.001
   dedupe kept the noise as a spare profile vertex, so the convex hull had 5
   corners while the unique-point check demanded 6 — every textbook 2-cut
   prism was rejected at the convexity stage. Points now snap to a 1/16 HU
   grid (well inside the validation guard's 0.25 HU plane quantum).

`verify_fixes` 130 → **133** checks. Fuzz (200 iters) and run_tests (91/91)
unchanged, all green.

**Measured map unlock (per-solid visgroup diff, same tool, old vs new):
small — because the census overestimated, not because the fix is wrong:**

| Map | before | after | flips |
|---|---:|---:|---|
| `arena_byre_d` | 1015 | 1015 | 0 |
| `arena_nucleus_d` | 1059 | 1059 | 0 |
| `de_dust2_d` | 794 | 792 | 2 recovered (5-side mixed-material walls claimed) |
| `de_inferno_d` | 1993 | 1993 | 0 |

The census's "2-cut" tag was a coarse 45°-face heuristic on raw sides; the
real `recognize_prism` path is stricter. Stage-trace replay on the full dust2
corpus (`tests/out/probe_dust2_stages.py`, methods in `tests/out/`): of 1990
solids, 1527 have <2 non-axis walls (plain boxes and single chamfers — not
prisms at all), 244 are 4-wall rectangular profiles (box territory), 106 fail
min-size, 61 have no cap pair, 13 fail face-count, 4 fail aspect, 3 are
non-convex, and **32 pass the full recognizer** (several were already claimed
as recovered shapes, which is why the net visgroup delta is only 2).

**Remaining Phase 5.2 levers (decision taken, see 5.2b):**
`_NON_HELPER_MATERIALS` blocked ~1131 shape-eligible 2-cut solids on byre (465)
and nucleus (666) — the big clip/nodraw volumes Hammer shows in these runs; the
box+1cut clip branch (non-45° slopes, ~700); the two listed tails.

## Landed — Phase 5.2b: tool materials through, and the prism text path

Approved as "if the helper-material solids can be reliably converted and
re-converted, why not include them": the recognition guard already
proves every claim by re-compiling it, so material alone is no longer a
reason to stay raw. But re-running the maps exposed two deeper gaps in the
**text** path — a prism could be *claimed* on a real map and still fail its
own validation, but on a real map the emitted `prism(...)` could never
recompile:

1. **Profile pairs landed in the wrong Coord slots.** `parse`
   turned every `(a b)` profile pair into `Coord(x=a, y=b, z=0)`
   regardless of axis, while `prism()` reads the cross-section from
   `axis z → (x, y)`, `x → (y, z)`, `y → (x, z)`. Every text-authored
   prism on axis 'x'/'y' kept only the second component and
   degenerated to a razor-thin solid. (The fuzz suite passed anyway:
   both directions degenerated the same way.) The parser now routes
   the pairs per axis.
2. **No way to say where the caps actually are.** `prism()` anchored
   the profile at coordinate zero and extruded 0..height — a
   recognised prism whose caps live at x=-1440 could not state that.
   `prism()` gained `origin=(dx dy dz)`, and the reverse emitter
   emits `origin=` with the cap-plane anchor (captured in
   `PrismRec.origin`).
3. **`_NON_HELPER_MATERIALS` no longer blocks prisms**
   (playerclip, skip, trigger, blocklosƒ, invisible, areaportal...).
   The re-compile guard remains the safety net.

`verify_fixes` 133 → **135** checks (playerclip pentagon-profile beam
round-trips as `prism()`, tool material survives; axis-x beam recompile
parity holds). Fuzz 200/200 with helper coverage 83.4% → **83.9%**
(in the fuzzer x/y-axis prisms now genuinely compile for the first time);
`run_tests` unchanged, all 91 sources exit 0.

**Measured on the four traced maps** (id-matched visgroup diff):

| Map | before | after | flips back to red |
|---|---:|---:|---:|
| `arena_byre_d` | 1015 | **1009** | 0 |
| `arena_nucleus_d` | 1059 | **1013** | 0 |
| `de_dust2_d` | 792 | **764** | 0 |
| `de_inferno_d` | 1843 | **1843** | 0 |

+230 solids recovered net on the four maps — including byre's two
1776-long trapezoid playerclip beams (ids 209/210, the exact "doesn't
make sense to not be recovered" solids) and the nodraw-capped wood
bridges.

**Geometry parity held the bar** (byre full VMF→DSL→VMF): AABB
multiset 2283 vs 2284 with a single 0.36-HU placement inside the
conversion quantum, total volume −0.0007% — well within the 2%
decomposition-insensitive gate Phase 5.1 set.

**Still red (next candidate):** the box+1cut clip branch unwritten for
non-45° slopes (~700/map), the parallelogram slabs, and the 37
proper-box dust2 tail.

---

## Landed — Phase 5.2c: the box+1-cut clip branch writes for real

The next red item above is done. Six fixes, each of which only a real
map exposed:

1. **Clip-form emission is direct.** The historical ref-form emitted a
   `box(...)` source brush plus a `chamfer(ref("..."), ...)` transform —
   two solids for detail brushes, which the recognition guard can never
   accept (`len(brushes) == 1`) and which left a stray placeholder brush
   in every real conversion. The emitter now writes the single-brush
   form directly: `chamfer((min) (max), (point), (normal), keep=... )`.
2. **`keep=` semantics pinned at emission.** The recognizer's `keep`
   records which side of the *pre-clip box centre* was kept
   (recognizer chirality), while the helper's `keep=` describes the kept
   side relative to the outward normal — which `ChamferRec.normal`
   points at the discarded side. So the kept side is *always* the
   negative one, whatever the centre was doing. Cuts that pass exactly
   through the box centre (where that test flips at numerical zero)
   were the specific mis-adjudication. The emitter writes
   `keep="negative"` for the computed clip geometry on both text paths.
3. **Wedge `z1` sign fix.** `recognize_wedge`'s tail read
   `z1 = axis_faces_d[2][0][1]` but a coord equals −plane_d; the
   missing minus made top-capped wedges emit wrong heights. (Comment
   already said it; code disagreed.)
4. **Shapewise guard rebuilt.** `_halfspace_keys_shapewise` had three
   bugs: `zip(seen, rows)` paired keys with rows in set-iteration order
   (now an ordered list), the post-interior-flip row convention was
   `(-n, -d)` instead of `(n, -d)` (empty polytope → the function
   always returned None → prune never ran), and its `<3`-hull-vertices
   fallback clipped the face's own trio against the other rows via
   `_hs2_clip_poly` (Sutherland–Hodgman) instead of keeping slivers.
5. **Guard accepts reconstruction quantum-wobble.** The forward compiler
   regenerates every plane from regenerated trio points and grid
   snapping can nudge a non-axis plane across one normal-quantum
   boundary (0.005 per component) with the offset drifting a bucket or two
   (d = n·p far from origin). `_halfspace_sets_match_within` allows a
   one-to-one ±1-normal-quantum / ±2-offset-bucket pairing with equal
   row counts (AABB + volume gates still decide), and the recompile
   slicer picks its plane trios greedy-max-area so a cut grazing a box
   corner cannot drop a live face via a ~1e-4 doublet pair.
6. **Cut planes anchor on one real side plane.** The recognizer used to
   emit the cut plane through the *mean* of the clip face's merged
   (6-significant-digit rounded) side points — a plane up to ~1 HU off
   the actual cut, which scraped real sliver strips off tangent faces
   the original solid never had. `recognize_chamfer`/`recognize_clip`
   now anchor `point` on the clip face's first side plane point and
   keep `normal` as that side's own trio cross, so the recompile
   rebuilds the exact written plane.

`verify_fixes` **135/135**; fuzz 200/200, 0 violations, helper coverage
**89.3%** (was 85.9% at the Phase 5.2b baseline, dipped to 82.7% mid-
investigation — the anchor fix recovered the lost clip claims *and*
more). Byre class-B probe: chamfer-claimed-then-rejected solids 0
(was 5). Recompile slicer doublet: solid 1198's west face no longer
dropped (unbounded 5-plane recomp); solid 963/1131/939/1137/1178 offset
buckets pass within the ±quantum wobble.

**Measured on the six-map TF2 decompiled set**
(`tests/run_map_coverage.py`, vs `tf2_phase5.csv`):

| Map | before | after | raw before → after |
|---|---:|---:|---:|
| `arena_byre_d` | 54.7% | **65.1%** | 1015 → 783 |
| `arena_nucleus_d` | 45.1% | **61.1%** | 1059 → 751 |
| `arena_ravine_d` | 58.4% | **75.1%** | 1086 → 650 |
| `arena_watchtower_d` | 73.1% | **75.5%** | 214 → 195 |
| `arena_well_d` | 67.8% | **83.0%** | 643 → 339 |
| `koth_winter_ridge_d` | 62.8% | **81.7%** | 551 → 271 |

Six-map total **58.7% → 73.0%**, raw 4,568 → 2,989 (−1,579 solids now
recovered into helper forms). Displacements preserved on every map;
CSVs at `tests/out/coverage/tf2_5_2c_a.csv` / `tf2_5_2c_b.csv`.

**Still red at the time:** the parallelogram slabs and the dust2
proper-box tail — both landed in Phase 5.3 below — plus ref-form removal
debt (the emitter's ref-form branch is now dead code kept for bisection)
and the residual fuzz churn on tangential procedural cuts
(82.7% ↔ 85.7% across estimator variants — worth a revisit, needs a
linprog max-slack re-orientation of ambiguous half-space rows).

---

## Landed — Phase 5.3: parallelogram slabs, shallow shear, near-90 boxes

The two tails Phase 5.2c left red, plus the cracks a real-map census found
under them. `tests/out/probe_5_3_census.py` replays the dispatch on the
original planes and dissects every `raw` solid; it is the tool to re-run.

1. **4-wall prisms are only "boxes" when the profile is a rectangle.**
   `recognize_prism` returned None for every 4-wall prism, on the
   assumption that 4 walls means an axis box. Real maps carry rhombic
   beams — a box sheared along the extrusion axis has four walls, two at
   45°, and no box or parallelepiped form reproduces it (a shear keeps
   face pairs parallel; the rhombus's opposite walls are not). Those are
   the "parallelogram slabs" of the 5.2 diagnosis. The rectangle test now
   runs after the profile is built.
2. **The prism height floor was 16 HU.** The slabs are 8 HU thick, so even
   a recognised rhombus was discarded. The floor is the same 1 HU the gate
   above already used; profile area (>=256), min side (>=16), aspect (<=8)
   and the re-compile guard remain the false-positive set.
3. **The parallelepiped solver could not run on decompiled brushes.**
   `_try_parallelepiped` read its 8 corners off the faces' own plane
   points, which only works for the forward emitter's triangulated hull
   output: a decompiled 6-face brush stores three arbitrary points per
   face (18 points), so `len(uniq) != 8` rejected every real sheared box.
   `_solid_corners` intersects the six planes instead (HalfspaceIntersection
   after a linprog interior point), so the vertex set is the true one.
4. **Near-axis shapes fell in a crack.** `recognize_rotated_box` tests
   "axis aligned" with a 0.02 tolerance and then delegates to the exact
   `recognize_box`, which rejects anything off-axis — a box rotated by
   1 degree or sheared by 0.01 died there, and the exact fit was never
   tried. It now falls through to `_try_parallelepiped` when the strict
   recognizer misses.
5. **Boxes near a multiple of 90 degrees could only be a rotation.** The
   canonical no-rotation split needs a non-zero diagonal, which a
   ~90-degree box does not have; it came out as angle=(180, -89, -180),
   which the guard rejected. The split now tries the five column
   permutations as well (a permutation only relabels which edge is which
   box axis; the vertex set is unchanged and the guard re-verifies).
6. **The emitter dropped real shears.** `box(...)` omitted `shear=` when
   every component was <= 0.01. The dust2 shallow-shear walls carry
   ~0.009 (2.2 HU of tilt across a 240-HU face), so the emitted box was
   plain and the guard rightly rejected an otherwise exact fit. The
   cut-off now matches the recognizer's 1e-4 zero floor.

`verify_fixes` **135/135**; fuzz 200/200, 0 violations, helper coverage
89.2% (89.3% before — one fixture changed form, not a loss).

**Measured (same CSVs the 5.2c section cites):**

| Map | 5.2c | now | raw 5.2c → now |
|---|---:|---:|---:|
| `arena_byre_d` | 65.1% | **76.7%** | 783 → 524 |
| `arena_nucleus_d` | 61.1% | **76.7%** | 751 → 449 |
| `arena_ravine_d` | 75.1% | **83.8%** | 650 → 423 |
| `arena_watchtower_d` | 75.5% | **83.1%** | 195 → 135 |
| `arena_well_d` | 83.0% | **86.1%** | 339 → 278 |
| `koth_winter_ridge_d` | 81.7% | **86.6%** | 271 → 199 |
| `de_dust2_d` | 61.1% | **81.9%** | 764 → 355 |

Six-map TF2 total **73.0% → 81.9%** (raw 2,989 → 2,008); displacements
preserved on every map. CSVs: `tf2_5_3_a.csv`, `tf2_5_3_b.csv`,
`css_5_3.csv`.

**Still red:** tapered frustums (a 24x24 bottom with a 16x16 top is not a
parallelepiped and has no helper — byre 222), the ~0.0005 imprecision of
the vertex-derived shear on noisy decompiled corners (byre 780 misses the
offset tolerance by ~10 buckets; a plane-based exact fit would close it),
and the 3–6-cut convex shapes that are neither prisms nor chamfers.
(Phase 5.4 below fixes the first two; the census in
`tests/out/census_*_3.log` is the "before" for it.)

---

## Landed — Phase 5.4: exact shear fit, centroid-relative offsets, frustum()

The three items Phase 5.3 left red, in the order they were diagnosed.

1. **The shear fit is now solved from the planes, not from the corners.**
   `_try_parallelepiped` took its centre from the mean of the eight corners
   of a `HalfspaceIntersection` and brute-forced the edge vectors from them.
   The corners of a decompiled brush are only as exact as the six planes are
   consistent, and they are not: byre 780's recovered shear was off by
   ~0.0005, which moves a 200-HU face by 0.1 HU. The planes themselves are
   exact, so `_plane_parallelepiped` solves the shape in closed form — N is
   the matrix of one unit normal per antiparallel pair, t_i the pair's plane
   separation, and then

       centre = N^-1 @ mid,   E = N^-1 @ diag(t)

   because `E^-1 = diag(1/t) N` has row i = n_i/t_i, whose face plane is
   `n_i . x = n_i . centre + t_i/2 = d_hi`. No search, no averaging. A
   residual check (the implied eight corners must lie on all six planes)
   rejects anything that is not a parallelepiped, and the corner route stays
   as the fallback for what it rejects.
2. **The recognition guard measured plane offsets from the world origin.**
   `_halfspace_key` used `d = n.p`, so the *normal's* own error times the
   distance from the origin lands in the offset bucket: a plane 2,000 HU out
   with a 0.005 normal error (one normal quantum) reads 10 HU — forty offset
   buckets — away. That is why the dust2 slope walls (1139/1140/1164) were
   rejected even though the emitted geometry reproduced them to ~0.1 HU: the
   difference was entirely `|p| * dn`. The near comparison now measures every
   offset from the source solid's centroid (`_halfspaces_match_about`), which
   removes that term and leaves the positional error the 1-HU grid write
   actually introduces. The exact-key comparison, and the AABB + volume gates
   that still run behind it, are untouched.
3. **`frustum()` — a tapered box** (byre 222: a 24x24 -> 16x16 playerclip
   volume). A frustum is not a box (four sloped walls, not two), not a prism
   (its caps are not congruent) and not a wedge (six faces, four slopes).
   `brush_helpers.frustum()` reuses the box's side winding verbatim and only
   moves the four corners of the max-end cap, so every face keeps the
   orientation the box convention gives it; `recognize_frustum` identifies
   the shape by its cap pair — exactly two flat faces, opposite each other —
   and takes the eight corners from the plane intersection. Note that the
   antiparallel-pair pairing a sheared box uses cannot identify a frustum: a
   frustum's opposite walls slope the SAME way, so their normals are mirror
   images, not opposites (0.998, 0, 0.062) vs (-0.998, 0, 0.062).
4. **Dispatch order: the unified box recognizer runs before the sheared
   wedge/prism attempts.** A sheared box has six antiparallel faces, which is
   also what `recognize_wedge_sheared`/`recognize_prism_sheared` accept, and
   their fits lose ~20% of the volume. The guard rejected them and the retry
   loop recovered the box anyway, so this is a per-solid saving of two
   recompiles plus honest claim counts, not new coverage.
5. **Fixtures.** `verify_fixes` gains five: an 8-HU rhombic beam (`prism()`),
   a rectangular 8-HU slab that must re-emit as `box()` rather than `prism()`,
   a 0.009 shallow shear that must survive the round-trip, and the frustum
   (syntax, bounds, and a volume check that fails if the taper is dropped).

`verify_fixes` **142/142**; fuzz 200/200, 0 violations, helper coverage
**89.9%** (89.2% after 5.3).

| Map | 5.3 | now | raw 5.3 → now |
|---|---:|---:|---:|
| `arena_byre_d` | 76.7% | **80.7%** | 524 → 433 |
| `de_dust2_d` | 81.9% | **84.3%** | 355 → 309 |

CSVs: `tf2_5_4_b.csv`, `css_5_4b.csv`. The byre gain is the frustum plus the
centroid-relative guard; the dust2 gain (46 solids) is entirely the guard.

**Still red — sub-HU tilt is not representable on a 1-HU grid.** byre 780
(a 2-HU-thick wood beam sheared 1.15 degrees) and 793 are *correctly*
refused now: the tilt gains only 0.14 HU across the beam's 8-HU face, so
the emitted VMF's plane points snap flat in that axis and the guard sees a
box whose faces are genuinely not the source's (normal bucket 0 vs 4, not
an offset drift). Closing it needs either a finer write grid for sheared
boxes or a guard that compares the *achievable* geometry — both are a
different trade-off than the one this phase made, so they are left alone.
The other remaining tails: 3–6-cut convex shapes that are neither prisms
nor chamfers, and the blunt-wedge edge-spec mis-recovery noted under 5.2.

## Landed — Phase 5.5: refusal reasons, profile floors, the sheared-cap leak

### 1. Recognizers now say why they refused (`src/recog_reasons.py`)

Every recognizer was a chain of 8–12 bare `return None`s, so triage could only
count shape classes ("6 faces, 3 sloped") and never the gate that fired.  Each
recognizer now calls `miss = enter('<name>')` and returns `miss("reason")`;
the reason is a string with the deciding value in it ("profile too small
(area=763, min_side=8.0)"), so a census reads like a diagnosis.

`tests/out/probe_why.py <map>` replays the dispatch, keeps the solids that end
`raw`, then runs every recognizer over just those and histograms why each one
refused (numbers normalised, up to three example solid ids per reason).
Instrumented: `prism`, `prism_sheared`, `wedge`, `wedge_rot`, `wedge_sheared`,
`chamfer` — 56 gates.

What it showed on the 5.4 residue (byre 433 raw, dust2 311):

| | byre | dust2 |
|---|---:|---:|
| `prism_sheared` claimed it and the guard rejected the claim | **201** | **78** |
| `prism`: profile too small | 219 | 211 |
| `prism`: no axis-aligned cap pair | 189 | 58 |
| `chamfer`: fewer than 4 axis faces | 232 | 232 |

The first row was the real leak: 279 of 744 raw solids were not unrefused,
they were **misclaimed**.  Counting refusals alone would never have found
that — the same instrument did, because it could finally say *which* gate.

### 2. A cap pair has to be a cap pair (`prism_sheared`)

`recognize_prism_sheared` picks the two non-axis faces whose normals are
closest to antiparallel and calls them the tilted caps.  Near-antiparallel
faces are common in ordinary solids — dust2 589 is a *y-extruded trapezoid
prism* (no shear at all) whose two sloped walls sit at dot −0.985 — so it
invented tilted caps out of walls, recovered a 3-point profile in the wrong
frame (height 29 on a 64-HU solid) and the guard threw the claim away.  Each
such claim costs a full recompile before the dispatch moves on.

The recognizer now checks that every other face is parallel to the claimed
extrusion axis (|n·axis| ≤ 0.05), which is what "wall" means: a z-shear tilts
the caps and leaves the walls vertical, so a genuine sheared prism passes and
a wall pair cannot be mistaken for caps.

### 3. Profile floors were rejecting real geometry (`prism`)

The profile gates (area ≥ 256 HU², shortest edge ≥ 16 HU) predate the
re-compile guard and were the only thing rejecting dust2's site-wall ramps and
byre's clip slivers, which are 4–8 HU on their shortest edge.  The floors are
now named constants (`MIN_PROFILE_AREA`, `MIN_PROFILE_SIDE`,
`MAX_PROFILE_ASPECT`) and were chosen by measurement, not taste:
`tests/out/probe_prism_gate.py` sweeps the grid over the raw set and reports
how many claims the *guard* accepts:

| floors (area / side) | byre guard-ok | dust2 guard-ok |
|---|---:|---:|
| 256 / 16 (5.4) | 0 | 0 |
| 256 / 8 | 13 | 15 |
| 128 / 8 | 25 | 21 |
| **64 / 4 (chosen)** | **27** | **69** |
| 64 / 2 | 27 | 75 |

64/4 is where the curve flattens on a ~98% guard-accept rate, and both numbers
name real geometry (an 8×8 profile, and half an 8-HU beam on a side).  Every
new claim is a shape the guard proved round-trips exactly, so this is not a
weakened check — the gate was never the safety property.

### Result

| Map | 5.4 | now | raw 5.4 → now |
|---|---:|---:|---:|
| `arena_byre_d` | 80.7% | **81.9%** | 433 → 406 |
| `de_dust2_d` | 84.3% | **87.8%** | 309 → 240 |

CSVs: `tf2_5_5.csv`, `css_5_5.csv`.  The gains match the probe predictions
exactly (+27 byre, +69 dust2), which is also the evidence that the sheared-cap
test lost no legitimate claim — a lost claim would have shown up as a smaller
gain.  byre's coverage run also drops from 34.6 s to 29.8 s (fewer wasted
recompiles).

`verify_fixes` **144/144** (two new fixtures: an 80 HU² tent-profile ramp, and
the y-extruded trapezoid that must not come back as a sheared prism); fuzz
200/200, 0 violations, helper coverage 92.5%.

### Still red / backlog (as of 5.5; items 1 and 3 are addressed in 5.6)

- **Rotated-profile prisms along an axis** — the guess was that byre's ~70
  solids in the 6-face, 4-sloped class were rotated profiles whose projected
  points go loose.  Measurement (5.6) says otherwise: only 2 of byre's 406 raw
  solids refused on loose points (`1093`, `1695`, and correctly so — their wall
  planes are tilted 0.87° off the extrusion axis, so they are not prisms at
  all).  The ~70 were **gate-bound**: real prisms refused by the profile floors.
  byre 909 is not a rhombus beam either — its profile is 1.3 HU thick.
- **byre 780/793** — correct but unrepresentable at 1 HU (see 5.4).
- **232 dust2 `chamfer` refusals with 3 axis faces** — solids where two
  adjacent box faces are gone, so the "box + 1 cut" form cannot describe them.
  They are axis prisms (three walls + two sloped caps) and are now claimed by
  `prism` before chamfer is reached; the remaining chamfer refusals are the
  "2 non-axis faces" class of 5.6 below.

## Landed — Phase 5.6: exact profiles, the profile floors that outlived their reason

The 5.5 residue was 406 byre / 240 dust2 raw solids. Two measurements split it
into what was actually wrong:

1. **The profile was recovered from points, not planes.** `recognize_prism`
   projected the wall faces' stored points onto the cross-section plane and
   took their convex hull, then demanded that *every* projected point be a hull
   corner.  That is only true when the stored points happen to be the corners,
   which is the common case on a decompiled brush but not a guarantee: a point
   rounded onto the far side of the 1/16 HU dedupe grid shows up as a spare
   vertex and the solid is refused (`8 projected points vs 6 hull corners`).
   The profile is now the **intersection of the wall half-spaces** — every wall
   is one edge, adjacent walls meet at the vertices — with the point-hull route
   kept as the fallback (and the vertex order still starting at the
   lexicographically smallest corner, so an axis-aligned profile emits exactly
   what it did before).  Worth 10 dust2 solids on its own; the two remaining
   byre loose-point solids are genuinely tilted and stay refused.
2. **The profile floors were rejecting prisms, not slivers.** The aspect cap
   (8) outlived the size floors it was tuned with and refused every long thin
   prism — a 600×24 wall profile is aspect 21, a textbook `prism()`.  Measured
   with `tests/out/probe_prism_gate2.py`, which disables the gates, takes the
   guard's verdict once per solid and then reports which thresholds let
   guard-accepted claims through:

   | floors (area / side / aspect) | byre guard-ok | dust2 guard-ok |
   |---|---:|---:|
   | 64 / 4 / 8 (5.5) | 0 | 0 |
   | 64 / 4 / 16 | 49 | 85 |
   | 64 / 2 / 128 | 155 | 95 |
   | **32 / 2 / 128 (chosen)** | **155** | **129** |
   | 32 / 2 / unlimited | 155 | 129 |

   32/2/128 is where both maps plateau.  155 of byre's 406 raw solids and 129
   of dust2's 232 were prisms the guard re-compiles to the same half-spaces —
   the gate was never the safety property.  A 2-HU edge is 32× the 1/16 HU
   write grid, so an accepted profile is not a quantisation artefact.

### Result

| Map | 5.5 | now | raw 5.5 → now |
|---|---:|---:|---:|
| `arena_byre_d` | 81.9% | **88.8%** | 406 → 251 |
| `de_dust2_d` | 87.8% | **94.9%** | 240 → 101 |

The other five TF2 maps had not been re-measured since 5.3; with 5.6 they are:

| Map | 5.3 | now | raw now |
|---|---:|---:|---:|
| `arena_nucleus_d` | 76.7% | **84.9%** | 292 |
| `arena_ravine_d` | 83.8% | **98.2%** | 47 |
| `arena_watchtower_d` | 83.1% | **91.3%** | 69 |
| `arena_well_d` | 86.1% | **96.4%** | 72 |
| `koth_winter_ridge_d` | 86.6% | **93.5%** | 96 |

Seven-map total **81.9% → 92.9%** (raw 2,363 → 928 of 13,025 solids),
displacements preserved on all seven.  CSV: `tf2_5_6_rest.csv`.

CSVs: `tests/out/coverage/tf2_5_6.csv`, `css_5_6.csv`.  Displacements preserved
(277/277, 67/67).  Geometry parity on byre's full VMF→DSL→VMF round-trip held:
solids 2313 vs 2313, total volume −663,570 HU³ on 93.9 G HU³ (**−0.0007%**, the
same as 5.2b), every AABB equal at the harness's 1-HU rounding.

`verify_fixes` **148/148** (three new fixtures: a rotated pentagon profile whose
plane points are nudged 0.08 HU along the faces, a 600×24 aspect-21 wall, and a
3-HU profile edge); fuzz 200/200, 0 violations, helper coverage 92.7%.

### Still red

- **Six faces, four axis walls, two caps tilted differently** — byre 189, dust2
  58.  These are *hexahedra*, not prisms: the top and bottom caps are not
  parallel, so no shear reproduces them (`prism_sheared` claims dust2 24/451 and
  the guard rejects the claim, correctly).  This is **backlog**, not a gate fix:
  it needs a general 8-corner convex primitive (`hexahedron(...)`) —
  brush_helpers building the six quads from the corners, recognition taking the
  corner set from the existing `_solid_corners` and pairing opposite faces by
  vertex incidence.  Deliberately not started; 92.9% is a good place to pause.
- **byre 47** profile too small with `min_side=1.3` — genuinely 1-HU-thick
  slivers, below any defensible floor.
- **dust2 13 four-face solids** (tetrahedra — not prisms) and **2 solids whose
  exact profile is a rectangle** that `recognize_box` still refuses (box noise,
  not the prism path).
- **byre 780/793** — correct but unrepresentable at 1 HU (see 5.4).
- Relaxing the floors means the residue now spends 13 (byre) / 26 (dust2) extra
  recompiles on claims the guard then rejects.  That is the price of the 155/129
  recovered solids, and byre's coverage run still got faster (29.8 s → 25.9 s).

### Deferred: splitting `vmf_to_mapdsl.py`

At 5,340 lines it is the largest file in the project, and the recognizers
have already been extracted (`box_`, `prism_`, `wedge_`, `cylinder_`,
`chamfer_`, `angled_wall_recognition`, `displacement`), so the remaining bulk
is in three parts that could be separated without touching the recognizers:

| Part | Lines (approx.) | Pulls in |
|---|---:|---|
| `MapDSLEmitter` (dispatch + `_emit_*`) | 2,350 | recognizers, brush_helpers |
| half-space guard (`_halfspace_*`, `_plane_*`, `_aabb_*`, `_volumes_*`) | 500 | numpy only |
| entity/light shortcuts + `emit_document` | 800 | the emitter |

The obstacle is import direction: recognizers reach back into this module
through `_get_deps()` for `_group_sides_into_faces`, `_dominant_material`
etc., so moving the emitter out first would make the cycle
`emitter -> recognizer -> vmf_to_mapdsl -> emitter`. The guard helpers are
the clean cut (pure geometry, numpy only, no recognizer deps) and should go
first, as `geometry_guard.py`, with `vmf_to_mapdsl` importing them and
`_get_deps` re-exporting the same names so the recognizers keep working
unchanged.

Not done as part of the 5.4 cleanup: a 2,000-line move wants its own commit
and a full coverage re-measure (byre + dust2) to prove the guard modules were
not disturbed, which is a poor trade for a change that buys no recognition.
Do it the next time a *third* of a change lands in the emitter body.

---

## Suggested first week

| Day | Work |
|---|---|
| 1 | Phase 0 (clean, commit, docs) |
| 2 | Phase 1 (self-validation guard) + verify matrix delta |
| 3–4 | Phase 2 (`tests/fuzz_roundtrip.py`) |
| 5 | Phase 3.1 start (shear/rotated box) |
