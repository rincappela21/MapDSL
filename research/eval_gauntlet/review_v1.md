# Review of Evaluation Gauntlet Design — `eval_gauntlet_design.md`

**Task ID**: REVIEW-EVAL-GAUNTLET
**Reviewer**: general-purpose sub-agent
**Documents reviewed**:
- `eval_gauntlet_design.md` (984 lines, synced to bridge)
- `run_eval_gauntlet.py` (653 lines, synced to bridge)
- `comprehensive_review.md` (1,333 lines, the gauntlet's source of truth)
- Actual codebase: `vmf_to_mapdsl.py` (4,988 lines), `brush_helpers.py` (2,137 lines),
  `emitter.py` (1,505 lines), `parser.py` (2,843 lines)

**Method**: every threshold, filter, and "current behavior" claim in the design
doc was cross-checked against the actual source code. Line numbers below refer to
the design doc (`DG` prefix), the runner (`RUN` prefix), the comprehensive review
(`CR` prefix), or the codebase (`vmf_to_mapdsl.py:L###`, etc.).

---

## 1. Summary

**Overall assessment: the design is well-structured and thorough in taxonomy and
metadata format, but its single biggest flaw is that it trusts `comprehensive_review.md`
as a description of *current* converter behavior — and that document is stale.**
At least 5 of the CR's "proposed but not implemented" fixes are in fact already
implemented in the code, which means several gauntlet tests have wrong `expected`
statuses. If run as-is, the gauntlet will produce spurious `XPASS` results (false
"fix landed!" signals) for tests whose failure mode has already been addressed.

The test taxonomy (3 flavors × 4 parts), the metadata header format, and the
runner pipeline are sound. The runner has a few bugs (TP-RECOGNIZE doesn't reject
unexpected helpers; no way to express "expect zero helpers"; roundtrip check less
strict than the existing `run_tests.py`). These are fixable.

**Estimated impact of the stale-CR problem**: of the 17 `XFAIL` tests, at least
3 (D5, A1, A9) will produce `XPASS` because the FP-rejection heuristics they
assume are "missing" are already in the code. This will flood the implementer
with false "fix-verified" signals and undermine trust in the gauntlet.

---

## 2. Critical Issues (Must-Fix Before Implementation)

### C1. `comprehensive_review.md` is stale — "missing" FP filters are actually implemented

**This is the root cause of multiple wrong expected statuses.**

CR Finding #1 (line 21) states: *"The three proposed filters — `NON_CSG_MATERIALS`
(playerclip/skip/trigger/invisible), `frag_count > 30`, `parent_min < 8 HU` — were
**never added**."* CR §6.1 (line 706) and §6.3 (line 763) frame the prism aspect-ratio
check, prism material check, and subtract material check as **proposed fixes**.

**All five are already in the code:**

| CR claim | Actual code location | Status |
|---|---|---|
| "NON_CSG_MATERIALS never added" | `vmf_to_mapdsl.py:282` (set defined), `:3352` (`if material in _NON_CSG_MATERIALS: continue`) | ✅ Implemented |
| "frag_count > 30 never added" | `vmf_to_mapdsl.py:3359` (`if len(component) > 30: continue`) | ✅ Implemented |
| "parent_min < 8 HU never added" | `vmf_to_mapdsl.py:3375` (`if min(parent_dims) < 8.0: continue`) | ✅ Implemented |
| "prism material filter (proposed)" | `vmf_to_mapdsl.py:1356` (`if mat in _NON_HELPER_MATERIALS: return None`) | ✅ Implemented |
| "prism aspect ratio check (proposed)" | `vmf_to_mapdsl.py:1348` (`if min_side > 0 and max_side / min_side > 8: return None`) | ✅ Implemented |

**Consequence — wrong expected statuses:**

| Test | Design doc expected | Actual likely outcome | Why |
|---|---|---|---|
| **D5** (50 face-touching boxes) | `XFAIL` | **PASS** → spurious `XPASS` | The `len(component) > 30` check at `:3359` rejects the 50-box group → no subtract emitted → `box=50`, `subtract=0` → test passes. Design doc DG line 556 says "current converter emits a spurious subtract" — this is no longer true. |
| **A1** (3 clean axis-aligned boxes, no gap) | `XFAIL` | **PASS** → spurious `XPASS` | 3 boxes fill a 192×64×64 AABB with no gap. `_decompose_gaps` returns `[]`. The face-based fallback at `:3396-3399` only fires if `_collect_non_axis_faces()` returns non-empty — and 3 clean `box()` brushes produce 6 axis-aligned sides each, zero non-axis faces. So `valid_gaps` stays empty, the group is NOT emitted as subtract, and 3 individual `box(...)` calls are produced. Design doc DG line 124 reasoning ("the cutter-AABB fallback fires when gap decomposition returns []") is wrong — the fallback is gated on `if non_axis:` at `:3399`. |
| **A9** (3 clean boxes, custom material, no gap) | `XFAIL` | **PASS** → spurious `XPASS` | Identical to A1 (custom material `mymap/wall_custom_42` is not in `_NON_CSG_MATERIALS`, which only contains `tools/*`). Same code path → no spurious subtract. |
| **A2** (3 boxes with a 64×64×64 rectangular gap) | `XFAIL` | `XFAIL` (correct) | The gap IS found by `_decompose_gaps` → `valid_gaps` non-empty → box cutter classified → spurious `subtract` emitted. This test is still valid. |
| **A3** (2 angled_walls at ±30°, corner) | `XFAIL` | `XFAIL` (likely correct) | Angled walls produce non-axis faces → fallback fires → may emit spurious subtract. Still valid, but should be empirically verified. |
| **A5** (4 HU thin parent subtract) | `XFAIL` | `XFAIL` (correct, but reasoning is stale) | The `min(parent_dims) < 8.0` check at `:3375` rejects this legitimate subtract (parent is 4 HU thick). Design doc DG line 185 says "if the heuristic is added, this fails; if not added, the round-trip passes" — the heuristic IS added, so this is a guaranteed XFAIL, not a conditional one. |

**Fix**: re-run the gauntlet (or at minimum tests A1, A9, D5) against the current
codebase to determine empirical statuses. Update the `expected` field to match
reality. Update the CR to reflect the implemented state, or add a prominent
disclaimer to the design doc that CR findings may be stale.

### C2. Runner TP-RECOGNIZE does not check for unexpected/spurious helpers

The runner docstring (`RUN` lines 12-14) promises:
> *"count must be >= expected for each helper, AND exactly 0 for any helper not
> listed in `expect_helpers` UNLESS the helper is listed in `expect_reject_helpers`"*

But the implementation (`RUN` lines 295-307) only checks:
1. No `expect_reject_helpers` violations.
2. Each expected helper present at `>=` expected count.

It **never checks that non-expected, non-rejected helpers are absent**. So if a
TP-RECOGNIZE test expects `box=1` and the converter emits `box=1` + a spurious
`prism=1`, the test **PASSES**. This defeats the purpose of several Part B tests
that are meant to catch false positives at minimal parameters.

**Fix**: add a check after the expected-helper loop:
```python
for h, n in res.observed_helpers.items():
    if h in meta.expect_helpers or h in meta.expect_reject_helpers:
        continue
    # Unexpected helper appeared — this is a false positive.
    passed = False
    break
```

### C3. No mechanism to express "expect zero helpers" (B9, B10)

B10 (`tp_subtract_cutter_equals_parent`) expects the converter to emit **nothing**
(0 fragments, 0 helpers). B9 (`tp_subtract_cutter_extends_all_sides`) similarly
expects 0 or near-0 output. But the metadata format has no `expect_total_helpers: 0`
field, and the TP-RECOGNIZE logic with empty `expect_helpers` and empty
`expect_reject_helpers` trivially passes regardless of what the converter emits
(any output → `passed = True` because no reject-violations and no expected-helper
shortfall).

**Fix**: add a `expect_total_helpers` field (or a `allow_extra: false` flag) that
asserts the total helper-call count equals a specific value. For B9/B10 this
would be `expect_total_helpers: 0`.

---

## 3. Major Issues (Should-Fix)

### M1. Runner roundtrip check is less strict than existing `run_tests.py`

The gauntlet runner (`RUN` line 324) checks only:
```python
res.roundtrip_ok = "[PASS] Solid AABBs match" in (out + err)
```

The existing `run_tests.py` (lines 73-75) checks **both**:
```python
aabb_pass = "[PASS] Solid AABBs match" in output
ent_pass = "[PASS] Entity count" in output
overall_pass = aabb_pass and ent_pass
```

A roundtrip where AABBs match but entity counts differ (e.g., an entity lost or
gained during reverse conversion) would be reported as `PASS` by the gauntlet but
`FAIL` by the existing runner. This inconsistency could mask regressions.

**Fix**: mirror the existing runner's dual check, or document that the gauntlet
intentionally only checks geometry (not entities).

### M2. A12 is TP-RECOGNIZE but its stated purpose is round-trip fidelity

Design doc DG lines 258-267 say A12 (`fp_near_degenerate_box_sub_hu`) *"exists to
document the round-trip"* of 0.5 HU and that *"the source compiler may snap to
grid."* But A12 is declared as `TP-RECOGNIZE` flavor, which only checks that the
box is **recognized** — it does **not** run the forward→reverse→forward AABB
comparison. So the test cannot actually answer the question the design doc poses.

Additionally, the expected `UNKNOWN` is overly pessimistic. With `grid = "1"` (as
shown in DG §7.1 header), the emitter's `snap_value` (`emitter.py:61-94`) computes:
`n = floor(0.5/1 + 0.5) = 1`, `nearest = 1.0`, `diff = 0.5`, threshold = `0.25`.
Since `0.5 > 0.25`, the value is **NOT snapped** → 0.5 HU is preserved. So the
round-trip should succeed, and A12 should be `PASS` — but only if the test file
declares `grid = "1"`. If the test file omits the grid header, the default grid
of 16.0 (`emitter.py:34`) would snap 0.5 to 0 (0.5 is within 25% of grid multiple 0).

**Fix**: (a) change A12 to `ROUNDTRIP` flavor; (b) ensure the test file declares
`grid = "1"`; (c) change expected to `PASS`.

### M3. C7 (bevel cutter) XFAIL may be stale — `_try_bevel_cutter` has been reworked

CR Finding #2 (line 23) describes the bug as: *"`_try_bevel_cutter` picks the
chamfer-face vertex **farthest from the cutter's boundary**."* But the actual code
at `vmf_to_mapdsl.py:2588-2662` has been substantially rewritten — it now uses
`face.points` to compute the chamfer face's AABB directly (`:2632-2637`) and
extends the cutter to the chamfer face's bounds (`:2646-2652`). This does not
match the CR's description of the bug.

The design doc C7 (DG line 479) inherits the CR's stale description: *"`_try_bevel_cutter`
picks the wrong vertex (fragment's diagonal face, not the chamfer face)."* This
may no longer be true.

**Fix**: empirically verify whether C7 now round-trips. If it does, change
expected to `PASS` (or at minimum `UNKNOWN`). The existing `subtract_bevel.vmdsl`
test in `mapdsl_tests/rev/` can be checked directly.

### M4. Dead code in the `raw` helper pattern

`RUN` line 87:
```python
"raw": re.compile(r"(?m)^\s*//\s*raw fallback|^\s*side\s*\{"),
```

But `strip_comments` (`RUN` lines 171-173) removes **all** lines matching
`^\s*//` before pattern matching. So the `^\s*//\s*raw fallback` alternative can
**never match** — it's stripped before the regex runs. Only `^\s*side\s*\{` is
effective.

This means the `raw` count only tallies `side {` blocks. If the reverse converter
ever changes how it emits raw brushes (e.g., using a different keyword), the count
would silently break with no error.

**Fix**: remove the dead `// raw fallback` alternative, or restructure so raw-
fallback comments are counted from the un-stripped text.

### M5. Coverage matrix (DG §6) is inaccurate due to stale CR

DG line 760 claims: *"CR #1 (subtract FP-rejection missing) | A1, A2, A9, D2, D5"*

But per finding C1, the FP-rejection heuristics are implemented. Re-evaluating:
- **A1**: now PASSES (no spurious subtract) → does NOT exercise CR #1's failure mode.
- **A9**: now PASSES → does NOT exercise CR #1's failure mode.
- **D5**: now PASSES (frag>30 rejects) → does NOT exercise CR #1's failure mode.
- **A2**: still XFAIL (gap found → spurious subtract) → DOES exercise CR #1.
- **D2**: still XFAIL (3 adjacent boxes → spurious subtract) → DOES exercise CR #1.

So CR #1 is covered by only **A2 and D2**, not 5 tests. The coverage matrix
should be updated, and A1/A9/D5 should either be reclassified as PASS (regression
baselines) or replaced with tests that actually exercise the remaining FP gap
(the "adjacent nodraw-wall group" pattern that survives all current checks).

---

## 4. Minor Issues (Nice-to-Fix)

### m1. Codebase path `/home/z/scatter_impl` doesn't exist in the sandbox

`RUN` line 65: `DEFAULT_CODEBASE_ROOT = Path("/home/z/scatter_impl")`. On the
user's bridge machine this presumably exists, but the design doc should document
the `--codebase-root` flag prominently in the README, since the path is
hardcoded. The existing `run_tests.py` has the same issue (`SCATTER_IMPL = Path("/home/z/scatter_impl")`).

### m2. B5 "8192 is the engine max" is imprecise

DG line 311: *"box at Source engine's coordinate limit (8192 HU on each axis)."*
Source engine maps typically span −16384 to +16384 HU; 8192 is the default
compile grid size, not the absolute coordinate limit. The test is still valid
(testing large coordinates), but the justification is slightly wrong.

### m3. B6 reasoning conflates recognition and round-trip

DG line 322: *"If the forward emitter caps at 16, the round-trip will fail."* B6
is `TP-RECOGNIZE` flavor — it checks **recognition** only, not round-trip. The
cylinder helper (`brush_helpers.py:256`) accepts arbitrary `n = int(segments)`
with no cap, so the forward emitter produces 34 sides for `n=32`. The recognizer
rejects at `vmf_to_mapdsl.py:545` (`n_sides > 18`). The "round-trip will fail"
note is irrelevant to this test's evaluation. The XFAIL is correct (recognition
fails), but the reasoning should be cleaned up.

### m4. B8 doesn't actually catch the proposed `[5, 16]` tightening

DG line 338: B8 is a 12-sided prism (12 walls + 2 caps = 14 faces). The current
range is `[5, 32]` (`vmf_to_mapdsl.py:1230`). The CR-proposed tightening is
`[5, 16]` (CR line 322). 14 faces is within `[5, 16]`, so B8 would **still pass**
even if the tightening is applied. To actually catch the tightening, B8 needs a
profile with > 14 walls (e.g., a 16-sided prism = 18 faces, which is within
`[5, 32]` but outside `[5, 16]`).

### m5. `_order_polygon_ccw` docstring is misleading (confirms C6 is still broken)

`vmf_to_mapdsl.py:1394` docstring says: *"Order 2D polygon points CCW starting
from the lowest-x point."* But the implementation (`:1398`) sorts by
`math.atan2(p[1] - cy, p[0] - cx)` — this produces CCW order but does **NOT**
start from the lowest-x point. This is exactly the bug CR §4.5 identifies, and
it's still present. The misleading docstring suggests someone intended to fix it
but only updated the docstring, not the code. C6's XFAIL is correct.

### m6. Exit code priority can mask new FNs

`RUN` lines 635-648: the exit-code priority is `FAIL(regression) > XPASS(fix) >
FAIL-BUT-DOCUMENTED(new FN)`. If a fix lands (XPASS) simultaneously with a new
FN discovery (FAIL-BUT-DOCUMENTED), exit code is 2 (fix landed), and the new FN
is only visible in the report text, not the exit code. This is probably
intentional (fixes are higher priority) but should be documented.

### m7. MIXED flavor's subtract-exact-count check is hardcoded to `subtract` only

`RUN` lines 338-343: the exact-count check only applies when `"subtract"` is in
`expect_helpers`. If a MIXED test expects `box=4` exactly (no extras), there's
no way to enforce it — the `>=` check allows spurious extra boxes. D1 says
"box=4, cylinder=1, angled_wall=1, raw=2" but the runner would accept `box=5`
(a spurious extra box) as PASS.

**Fix**: generalize the exact-count check to all helpers in `expect_helpers`, or
add a `exact_counts: true` metadata flag.

---

## 5. Missing Tests

### Missing-1. No test isolates the prism material blacklist

A4 (`fp_tiny_triangular_prism`) uses `tools/toolsplayerclip` **and** has
`area < 256` — both filters fire, so you can't tell which one rejected it. A
dedicated test with a **large** prism (`area > 256`, `min_side > 16`) on
`tools/toolsplayerclip` would isolate the material filter and catch a regression
where `_NON_HELPER_MATERIALS` is accidentally emptied.

### Missing-2. No test for angled_wall blocky 45° + tools/* material (CR §6.2 gap)

CR Finding #5 documents 14 surviving blocky 45° angled_wall FPs on koth_king.
The current code (`vmf_to_mapdsl.py:1142-1144`) only rejects 45° + `aspect > 2`
+ non-helper material. A blocky 45° angled_wall (`aspect ≤ 2`) on `tools/*`
material is **not filtered**. No gauntlet test covers this documented gap.
Add a test: `angled_wall(center, (64 64 64), 45, "z")` with material
`tools/toolsplayerclip` — expected `XFAIL` (current code accepts it as a
legitimate angled_wall, which is a false positive on decompiled maps).

### Missing-3. No wedge tests at all

The gauntlet has zero wedge tests. CR §4.3 documents a **bug**: triangulated
wedges (> 6 sides) are rejected because `recognize_wedge` requires exactly 6
sides (`vmf_to_mapdsl.py:709`). CR §8.1.2 lists `wedge_shallow_slope` and
`wedge_triangulated` as needed. At minimum, add:
- `tp_wedge_basic` — a standard 6-side wedge (should PASS).
- `tp_wedge_triangulated` — a wedge whose faces got triangulated by the forward
  emitter (> 6 sides) — should be XFAIL (current bug).

### Missing-4. No hollow tests

CR §4.9 is "deferred" in the coverage matrix (DG line 778), but hollow is a
common helper and the recognizer has nontrivial logic (5–6 box detection,
thickness consistency). A basic `hollow((0 0 0) (512 512 256), 16)` round-trip
test would be cheap to add and would catch regressions in the multi-brush
recognizer dispatch.

### Missing-5. No interaction test (bevel next to subtract, clip next to bevel)

The review criteria (task spec §E) explicitly ask about interaction effects.
The gauntlet has D3 (multiple subtract types in one map) but no test for
**adjacent** helpers of different types — e.g., a bevel brush sharing a face
with a subtract parent, or a clip brush adjacent to an angled_wall. These
interactions could confuse the BFS material-grouping or the face-merge step.

### Missing-6. No test for the 10k-cell grid early-exit FN (CR Finding #6)

CR Finding #6 documents that `_decompose_gaps` silently drops subtract
recognition when the grid exceeds 10k cells. The design doc defers this (DG
line 765: "requires a 1000+ fragment group, out of scope"). But a synthetic
test with ~100 fragments in a tight grid (e.g., 10×10×1 = 100 small boxes
filling a parent AABB, with one box-cutter gap) would stay under the 10k cell
cap while exercising the grid sweep at scale. This is feasible within the
gauntlet's scope.

### Missing-7. No test for cylinder with non-z axis

All cylinder tests (B2, B6) use `axis="z"`. The recognizer has separate code
paths for `axis="x"` and `axis="y"` (`vmf_to_mapdsl.py:581` — `axis_name =
"xyz"[axis_idx]`). A basic `cylinder((0 64 64), 32, 128, 8, "x")` round-trip
test would cover the horizontal-axis path.

---

## 6. Technical Corrections (Factual Errors in the Design Document)

### T1. DG line 9-11: codebase paths don't match actual locations

The design doc header says the codebase is at `/home/z/scatter_impl/`. The
actual codebase in the sandbox is at `/tmp/scatter_impl_src/` (containing
`vmf_to_mapdsl.py`, `brush_helpers.py`, `emitter.py`, `parser.py`,
`ast_nodes.py`). Note: `mapdsl.py` and `vmf_roundtrip_check.py` (which the
runner depends on) are **not** in this directory — they're at
`/tmp/my-project/scripts/mapdsl/mapdsl.py`. The runner assumes all three are
co-located in `--codebase-root`. Verify this is true on the bridge machine.

### T2. DG line 124: "the cutter-AABB fallback fires when gap decomposition returns []"

Incorrect. The fallback at `vmf_to_mapdsl.py:3396-3399` is gated on
`if non_axis:` — it only fires if `_collect_non_axis_faces()` returns non-empty.
For clean axis-aligned box fragments (the A1/A9 scenario), `non_axis` is empty,
so no fallback fires and no spurious subtract is emitted. See finding C1.

### T3. DG line 165: "the proposed-but-not-implemented NON_HELPER_MATERIALS blacklist"

Wrong — the blacklist IS implemented at `vmf_to_mapdsl.py:1356`. A4's reasoning
should be updated.

### T4. DG line 185: "if the heuristic is added, this fails; if not added, the round-trip passes"

The heuristic (`min(parent_dims) < 8.0`) IS added (`vmf_to_mapdsl.py:3375`).
A5 is a guaranteed XFAIL, not a conditional one.

### T5. DG line 287: "3 segs produces 3 curved + 2 caps = 5 sides total"

Correct arithmetic, but note the recognizer checks `n_sides < 10` at
`vmf_to_mapdsl.py:545` (total side count), not the segment count. 5 < 10 →
rejected. The XFAIL is correct.

### T6. DG line 298: "the current COMBO_loose check (CR §6.1) applies to ALL prisms"

Correct — the check at `vmf_to_mapdsl.py:1345` (`if area < 256 or min_side < 16
or height < 16: return None`) applies unconditionally to all prisms. B3 (1×1×1
prism) is rejected. XFAIL is correct.

### T7. DG line 322: "If the forward emitter caps at 16"

The cylinder helper (`brush_helpers.py:256`) does **not** cap segments — it
accepts arbitrary `int(segments)`. The recognizer caps at 18 total sides
(`vmf_to_mapdsl.py:545`). The note about the forward emitter capping is
misleading.

### T8. DG line 346: "current logical-face range [5, 32] accepts 12 walls + 2 caps = 14 faces"

Correct (`vmf_to_mapdsl.py:1230`). But B8 (14 faces) would also pass the
CR-proposed `[5, 16]` tightening, so it doesn't catch that regression. See m4.

### T9. DG line 556 (D5): "current converter emits a spurious subtract"

No longer true. The `len(component) > 30` check (`vmf_to_mapdsl.py:3359`)
rejects the 50-box group. D5 now PASSES. See finding C1.

### T10. DG line 595 (D6): "angled_wall recognition at scale is well-tested by existing TF2 maps"

D6 uses random angles in `(-60, 60)`. Note that the angled_wall FP fix rejects
`|angle| ≈ 45°` with `aspect > 2` (`vmf_to_mapdsl.py:1142`). Some of the 100
random angled_walls near ±45° with high aspect may be **rejected as FPs**,
producing `angled_wall < 100`. The `expect_helpers` says `angled_wall=~100`
(with a `~`), but the runner's `>=` check (`RUN` line 304) requires an exact
integer — there's no `~` semantics in the metadata parser (`RUN` line 143:
`int(v.strip())`). If the test file declares `angled_wall=100` but only 95 are
recognized (5 rejected near 45°), the test FAILS. If it declares `angled_wall=95`,
the `>=` check passes even if 100 are recognized. The design doc should specify
the exact count or use a tolerance mechanism.

---

## 7. Recommended Action Items (Priority Order)

1. **🔴 Re-run the gauntlet** (or at minimum A1, A9, D5, C7) against the current
   codebase to determine empirical statuses. Update `expected` fields to match
   reality. This is the single highest-impact action.

2. **🔴 Fix the runner's TP-RECOGNIZE logic** (finding C2) to reject unexpected
   helpers, or update the docstring to match the actual (lenient) behavior.

3. **🔴 Add `expect_total_helpers` support** (finding C3) so B9/B10 can express
   "expect zero output."

4. **🟠 Update `comprehensive_review.md`** to reflect the implemented state of
   the FP-rejection heuristics, or add a stale-data disclaimer to the gauntlet
   design doc.

5. **🟠 Verify C7 (bevel cutter)** — the `_try_bevel_cutter` code has been
   reworked and may now round-trip. If so, change C7 to PASS.

6. **🟠 Change A12 to ROUNDTRIP flavor** with `grid = "1"` declared, and update
   expected to PASS (finding M2).

7. **🟠 Align the roundtrip check** with `run_tests.py` (entity count check) or
   document the intentional difference (finding M1).

8. **🟡 Add the missing tests** (Section 5): prism material isolation, blocky
   45° angled_wall, wedge basic + triangulated, hollow basic, horizontal-axis
   cylinder.

9. **🟡 Fix the D6 `angled_wall=~100` metadata** — specify an exact count or add
   tolerance (finding T10).

10. **🟡 Remove dead code** in the `raw` pattern (finding M4).

---

## 8. Verdict

The gauntlet design is **architecturally sound** — the taxonomy, metadata format,
and runner pipeline are well-conceived and would work well IF the expected
statuses were accurate. The critical problem is that the design doc treats
`comprehensive_review.md` as ground truth for current converter behavior, but
that document is stale: at least 5 "proposed" fixes are already implemented.
This causes 3+ tests (D5, A1, A9) to have wrong `expected` values and will
produce spurious `XPASS` results that falsely signal "a fix landed."

**Recommendation**: before implementing any converter fixes, (1) re-run the
gauntlet to establish empirical baselines, (2) fix the runner bugs (C2, C3), and
(3) update the expected statuses. Then use the corrected gauntlet as the
regression baseline for future work.
