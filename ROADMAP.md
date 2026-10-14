# MapDSL — Roadmap & Remediation Plan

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
| Regression harness | **53 passed, 0 failed** (47 at baseline + 6 added by Phase 1) | `python src/verify_fixes.py` |
| Round-trip matrix | **87 / 88 (99%)** — was 38/88 (43%) before Phase 1 | `python tests/run_tests.py` |
| Helper coverage on `tests/out/vmf` | **29.5%** with the guard, 95.8% without (see Phase 1) | `python tests/measure_recognition_fidelity.py tests/out/vmf` |
| All fixtures compile → reverse → recompile | 88/88 | (stage columns in the report) |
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
already written up in [research/comprehensive_review.md](research/comprehensive_review.md)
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
   and reject displacement-on-brush-entity (spec requires an error).
5. **Prefab/include** — namespaced `include … as ns`, `${VAR}` expansion,
   `$param` arithmetic inside helper arguments.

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

## Suggested first week

| Day | Work |
|---|---|
| 1 | Phase 0 (clean, commit, docs) |
| 2 | Phase 1 (self-validation guard) + verify matrix delta |
| 3–4 | Phase 2 (`tests/fuzz_roundtrip.py`) |
| 5 | Phase 3.1 start (shear/rotated box) |
