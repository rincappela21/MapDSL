# Evaluation Gauntlet Design — VMF→MapDSL Reverse Converter

**Task ID**: EVAL-GAUNTLET-DESIGN
**Status**: DESIGN + IMPLEMENTATION (test .vmdsl files + runner produced)
**Agent**: general-purpose sub-agent
**Scope**: Design a comprehensive evaluation gauntlet for the reverse converter; produce the design document, the actual `.vmdsl` test files, and a runner script.

**Codebase under test** (per `comprehensive_review.md`):
- `/home/z/scatter_impl/vmf_to_mapdsl.py` — reverse converter (4,877 lines)
- `/home/z/scatter_impl/brush_helpers.py` — forward helpers (2,137 lines)
- `/home/z/scatter_impl/emitter.py` — VMF emitter (1,505 lines)

**Companion documents (already on bridge)**:
- `comprehensive_review.md` — 1,333-line top-10 findings + per-recognizer deep dive
- `falsepos_findings.md` — false-positive patterns and recommended fixes
- `fragmenter_precision_research.md` — quantified precision drift on angled_wall/prism cutters
- `perf_findings.md` — performance bottlenecks (mostly already applied)

> This gauntlet is the executable companion to those research documents: every
> finding that has an observable failure mode is mapped to one or more test
> cases below, and every test case records which finding(s) it covers.

---

## 1. Goals & Non-Goals

### 1.1 Goals

1. **Catch false positives** that survive the current FP-rejection heuristics
   (adjacent brushes that look like CSG, tiny geometry that matches helper
   patterns, custom-material groups that bypass material filters, degenerate
   brushes that should be rejected rather than mis-emitted).
2. **Catch false negatives** where legitimate helpers fall through to `raw`
   due to tight thresholds (minimal/extreme parameters, unusual-but-valid
   subtract patterns).
3. **Quantify round-trip fidelity** by running the forward emitter on the
   recognized helper call and comparing the resulting VMF geometry to the
   original VMF (AABB + face-normal equivalence).
4. **Provide a stable regression baseline** so future fixes can be verified
   to actually move the needle (and so fixes don't silently regress
   previously-passing cases).
5. **Document known failure modes** as `xfail` tests so CI doesn't break but
   the gap is visible.

### 1.2 Non-Goals

- We do **not** test the forward emitter in isolation (those tests already
  exist in `mapdsl_tests/vmdsl/helper_matrix/`). The gauntlet only tests
  the *reverse* converter by way of round-trip.
- We do **not** test the decompilation pipeline (VMF←BSP). All gauntlet
  inputs are clean `.vmdsl` source compiled forward to `.vmf`, then reverse
  converted. This isolates reverse-converter bugs from decompiler bugs.
- We do **not** test full-map performance (that's `perf_findings.md`'s job).
  However, the stress tests in Part D do measure per-test wall time and
  flag regressions > 5×.
- We do **not** modify the converter source. This is design + tests only.

---

## 2. Test Taxonomy

### 2.1 Three Flavors of Test

Every gauntlet test is exactly one of three flavors. The flavor dictates
how the runner evaluates pass/fail:

| Flavor | What the .vmdsl contains | What "pass" means |
|---|---|---|
| **FP-REJECT** | Forward source using only raw `box`/`side` brushes arranged to mimic a helper | The reverse-converted `.vmdsl` does NOT emit the mimic'd helper (it emits `box`/`raw`/`stairs`/etc., or nothing). |
| **TP-RECOGNIZE** | Forward source using the helper | The reverse-converted `.vmdsl` DOES emit the helper (with any parameters — recognition alone, not parameter accuracy). |
| **ROUNDTRIP** | Forward source using the helper | After `forward → reverse → forward`, the two VMFs have matching AABBs (using the existing `vmf_roundtrip_check.py`). |

A single test file can declare multiple expected recognitions (e.g., a
mixed map with 5 helpers should produce 5 helper calls).

### 2.2 Four Parts

| Part | Flavor(s) | What it tests | # tests |
|---|---|---|---|
| **A** | FP-REJECT | False positives that should be REJECTED | 12 |
| **B** | TP-RECOGNIZE | True positives at minimal / extreme parameters | 12 |
| **C** | ROUNDTRIP | Round-trip fidelity for known-fragile cases | 7 |
| **D** | Mixed TP+ROUNDTRIP | Realistic mixed maps + stress | 6 |
| | | **Total** | **37** |

### 2.3 Expected Status Codes

Each test carries an `expected` field in its metadata header:

| Code | Meaning |
|---|---|
| `PASS` | Currently expected to pass (reviewer confidence ≥ 80%) |
| `XFAIL` | Known failure — document the failure mode; runner reports as `XFAIL` not `FAIL` |
| `UNKNOWN` | Insufficient information to predict; runner reports as `UNKNOWN` if the test passes (it's a discovered-pass) or `FAIL` if it fails |

`XFAIL` tests are expected to **start failing** and are the primary signal
that a future fix actually improved the converter. Once a fix lands, the
test's `expected` field should be flipped to `PASS` (and the runner will
flag a "fix-verified" milestone).

---

## 3. Per-Test Specification

Each test below lists: **ID**, **flavor**, **what the source .vmdsl
contains**, **what the reverse converter should do**, **why it's included**
(what failure mode it catches), **expected status**, and **linked finding**
in `comprehensive_review.md` (CR), `falsepos_findings.md` (FP), or
`fragmenter_precision_research.md` (FPR).

### Part A — False Positive Tests (should NOT be recognized as helpers)

#### A1. `fp_adjacent_boxes_clean_aabb` — 3 boxes face-touching, fill a clean AABB
- **Source**: Three `box` brushes of the same material, face-touching,
  exactly filling a 192×64×64 parent AABB.
- **Expected reverse output**: 3 individual `box(...)` calls (or `raw`).
  Must NOT emit `subtract(...)` — there is no cutter and no gap.
- **Why**: Directly tests CR Finding #1 (missing FP-rejection heuristics
  in `recognize_subtract_groups`) and FP §4.1 (adjacent-brush pattern).
  The current BFS would group these 3 fragments because they share
  material and AABB-touch, and `_decompose_gaps` would find no AABB gap,
  fall back to face-based cutter AABB, and possibly emit a degenerate
  `subtract(parent, [zero-volume-cutter])`.
- **Expected**: `XFAIL` (current converter likely emits a spurious
  `subtract` here — the cutter-AABB fallback fires when gap
  decomposition returns `[]`).

#### A2. `fp_adjacent_boxes_aabb_with_gap` — 3 boxes AABB-touching with a clean rectangular gap
- **Source**: 3 boxes of same material arranged in an L-shape with a
  64×64×64 rectangular gap in the middle of their combined AABB. No
  actual CSG was performed — the gap is "natural" (the fourth quadrant
  is just empty space).
- **Expected reverse output**: 3 individual `box(...)` calls. Must NOT
  emit `subtract(parent, [box_cutter])`.
- **Why**: This is the canonical "decompiled-map adjacent-brush group"
  pattern from FP §4.2. The 10k-cell grid sweep WILL find the gap (the
  fragment AABBs are simple), and the cutter classifier WILL emit a
  `box` cutter. Without the missing fragment-face-on-cutter-wall check
  (CR §2.2, §5.1), this FP is unavoidable.
- **Expected**: `XFAIL`.

#### A3. `fp_adjacent_angled_walls_corner` — 2 angled_walls forming an L-corner
- **Source**: Two `angled_wall` brushes at +30° and -30° around the Z
  axis, AABB-touching at a corner. Material: same wall material
  (`dev/dev_measurewall01a`).
- **Expected reverse output**: 2 individual `angled_wall(...)` calls.
  Must NOT collapse to a single `subtract(...)` with an angled-wall
  cutter.
- **Why**: The BFS groups same-material AABB-touching solids. Two
  angled_walls rotated in opposite directions will, after triangulation,
  produce fragments that share a coincident face at the corner. The
  subtract recognizer might classify this as an angled-wall-cutter
  subtract. CR Finding #5 (angled_wall 45° blocky FPs) and FP §4.3.
- **Expected**: `XFAIL` (likely false-subtract, because no
  cutter-wall-plane check exists).

#### A4. `fp_tiny_triangular_prism` — 8×24×200 HU triangular prism sliver
- **Source**: A single `prism([(0 0)(8 0)(0 24)], 200, "z")` with material
  `tools/toolsplayerclip`. Total profile area = 96 HU² (< 256), min_side
  = 8 (< 16).
- **Expected reverse output**: `raw` brush (the sliver is below the
  COMBO_loose thresholds).
- **Why**: Tests CR §4.5 prism FP-fix #1 (COMBO_loose). Should be
  rejected by area < 256. **However** the test also uses
  `tools/toolsplayerclip`, which is on the proposed-but-not-implemented
  `NON_HELPER_MATERIALS` blacklist (CR §5.2). If only the material
  filter is added (without the area filter), this should still be
  rejected. Catches a regression where the area filter is accidentally
  removed.
- **Expected**: `PASS` (current converter's COMBO_loose area check
  already rejects this).

#### A5. `fp_thin_box_carved_by_box` — 4 HU thick wall with a box cutter
- **Source**: A `subtract(parent, [box_cutter])` where the parent wall
  is only 4 HU thick on Y. The cutter is a box that punches through.
- **Expected reverse output**: Should be emitted as `subtract(...)` —
  this is a legitimate CSG. The test name is misleading: it's actually
  testing that the FP-rejection heuristic (parent_min_dim ≥ 8) does NOT
  reject a legitimate thin-parent subtract. If the converter applies the
  heuristic too aggressively, this becomes a false NEGATIVE.
- **Why**: Tests the boundary of CR Finding #1's proposed `parent_min_dim
  ≥ 8 HU` check. A 4 HU parent is below the proposed threshold but is a
  legitimate (if unusual) subtract. **The proposed heuristic would
  introduce a false negative here.** The test documents this trade-off.
- **Expected**: `XFAIL` (if the heuristic is added, this fails; if not
  added, the round-trip passes).

#### A6. `fp_very_thin_angled_wall` — 2 HU wide rotated wall
- **Source**: An `angled_wall((256 256 128), (192 2 192), 30, "z")`
  with `dev/dev_measurewall01a` — width 2 HU on the rotated short axis.
- **Expected reverse output**: `angled_wall(...)` call with the same
  parameters (recognition succeeds, dimensions preserved).
- **Why**: Tests the boundary of the angled_wall min-dimension check
  (CR §4.4, currently `min_dim ≥ 1 HU`). A 2 HU wall is sub-grid-
  adjacent but valid. Catches a regression where the min-dim threshold
  is tightened past 2.
- **Expected**: `PASS`.

#### A7. `fp_custom_material_box` — box with material `custom/mymaterial001`
- **Source**: A single `box` with material `custom/mymaterial001`.
- **Expected reverse output**: `box((min) (max))` with the custom
  material preserved.
- **Why**: Tests CR §5.2 — the proposed material blacklist must NOT
  reject arbitrary `custom/*` materials, only known `tools/*` ones.
  A regression that blanket-rejects `custom/*` would break legitimate
  maps.
- **Expected**: `PASS`.

#### A8. `fp_custom_material_prism` — prism with material `mymap/special_wall`
- **Source**: A `prism([(256 128)(384 384)(128 384)], 192, "z")` with
  material `mymap/special_wall`.
- **Expected reverse output**: `prism(...)` with `mymap/special_wall`.
- **Why**: Tests that the proposed material blacklist
  (`tools/toolsplayerclip` only) does not over-fire on `mymap/*`. Also
  tests that the prism recognizer doesn't have a hidden "must start with
  `dev/` or `concrete/`" check.
- **Expected**: `PASS` (this material is not in any blacklist; the
  profile is a clean triangle).

#### A9. `fp_custom_material_adjacent_boxes` — adjacent boxes with custom material
- **Source**: 3 face-touching boxes of `mymap/wall_custom_42`, filling a
  clean 192×64×64 AABB (mirrors A1 but with a non-standard material).
- **Expected reverse output**: 3 individual `box(...)` calls. Must NOT
  emit `subtract`.
- **Why**: A custom material should not be on the cutter blacklist (so
  the existing cutter-material check would not save us here either).
  Tests whether the proposed "fragment-face-on-cutter-wall" check (CR
  §5.1) catches this without relying on material heuristics.
- **Expected**: `XFAIL` (current converter likely emits a spurious
  subtract because the cutter-AABB fallback fires).

#### A10. `fp_degenerate_collinear_face` — brush with a zero-area triangle face
- **Source**: A 6-side brush where one face's three plane points are
  collinear (deliberately malformed via raw `side` blocks). The brush
  is otherwise a valid box.
- **Expected reverse output**: Either `box(...)` (if the degenerate
  face is ignored) or `raw` (if the recognizer rejects). Must NOT
  crash the converter.
- **Why**: Tests robustness — `_outward_normal_wrt_centroid` returns
  `None` when the cross product is zero (CR §4.4 line 876). If the
  recognizer doesn't handle `None` cleanly, this crashes. Documents
  CR §8.2 "Degenerate brushes".
- **Expected**: `UNKNOWN` (current behavior undocumented; test exists
  to surface it).

#### A11. `fp_coincident_faces` — two faces on the same plane within one brush
- **Source**: A 7-side brush where two adjacent sides share the same
  plane (a triangulated box face with the diagonal retained as a
  separate side). Otherwise a valid box.
- **Expected reverse output**: `box(...)` (the merge step in
  `_group_sides_into_faces` should coalesce the two coincident sides).
- **Why**: Tests `_group_sides_into_faces` face-merge tolerance (CR
  §4.4 `FACE_NORMAL_TOL=1e-3`, `FACE_PLANE_TOL=0.5 HU`). A regression
  that fails to merge would produce a 7-face solid → falls to `clip`
  recognizer → wrong output. Also tests CR §8.2 "Coincident faces".
- **Expected**: `PASS` (the merge tolerance is generous).

#### A12. `fp_near_degenerate_box_sub_hu` — box with one dimension 0.5 HU
- **Source**: A `box((0 0 0)(256 256 0.5))` — sub-1-HU on Z.
- **Expected reverse output**: `box(...)` (recognition succeeds; the
  0.5 HU dimension is preserved as a float).
- **Why**: Tests the sub-grid coordinate tolerance (CR §8.2). Catches a
  regression where a `< 1 HU → reject` rule is added that's too broad.
  Note: the source compiler may snap to grid; the test will surface
  whether the round-trip preserves the half-HU or snaps it.
- **Expected**: `UNKNOWN` (forward emitter grid-snapping behavior is
  unclear; this test exists to document the round-trip).

### Part B — True Positive Edge Cases (SHOULD be recognized)

#### B1. `tp_box_1_hu_cube` — `box((0 0 0) (1 1 1))`
- **Source**: A 1×1×1 HU cube.
- **Expected**: Recognized as `box(...)`, round-trips.
- **Why**: Tests the absolute minimum-dimension case for the fast-path
  `recognize_box` (CR §4.1). Catches a regression where a `min_dim ≥ 8`
  rule is added at the recognizer level (it should only be a FP-rejection
  heuristic in `recognize_subtract_groups`, not in `recognize_box`).
- **Expected**: `PASS`.

#### B2. `tp_cylinder_3_seg` — `cylinder((64 64 0), 1, 1, 3, "z")`
- **Source**: A 3-segment cylinder, radius 1, height 1.
- **Expected**: Recognized as `cylinder(...)` with parameters preserved.
- **Why**: Tests the cylinder recognizer at the absolute minimum
  segment count (3 — below the `[10, 18]` side range, since 3 segs
  produces 3 curved + 2 caps = 5 sides total, below the recognizer's
  `[10, 18]` side range). **The current recognizer REJECTS this** —
  documents a false negative. CR §4.2 side-count range.
- **Expected**: `XFAIL` (current `[10, 18]` range excludes 3+2=5 sides).

#### B3. `tp_prism_tiny_triangle` — `prism([(0 0)(1 0)(0 1)], 1, "z")`
- **Source**: A 1×1 HU triangular prism, height 1.
- **Expected**: Recognized as `prism(...)`.
- **Why**: Tests the prism recognizer at minimum dimensions. Catches
  regressions where the COMBO_loose FP-fix (area ≥ 256, min_side ≥ 16,
  height ≥ 16) is applied to ALL prisms, not just FP-suspicious ones.
  The synthetic-test exemption must allow tiny prisms through.
  **However**, the current COMBO_loose check (CR §6.1) applies to ALL
  prisms, so this WILL be rejected as a false negative.
- **Expected**: `XFAIL` (current FP-fix rejects this legitimate prism).

#### B4. `tp_bevel_sub_hu_chamfer` — `bevel((0 0 0)(64 64 64), "top+north", 0.5)`
- **Source**: A bevel with `amount = 0.5 HU` (sub-grid chamfer).
- **Expected**: Recognized as `bevel(...)`, amount preserved.
- **Why**: Tests the bevel recognizer's min-amount threshold
  (CR §4.6 `min_amount = 0.5 HU`). 0.5 HU is exactly at the boundary.
  Catches a regression where the threshold is raised.
- **Expected**: `PASS` (boundary of the current threshold).

#### B5. `tp_box_8192_max` — `box((0 0 0)(8192 8192 8192))`
- **Source**: A box at Source engine's coordinate limit (8192 HU on
  each axis).
- **Expected**: Recognized as `box(...)`, round-trips.
- **Why**: Tests the box recognizer at extreme coordinates (CR §8.2
  "Very large coordinates > 100,000 HU" — well, 8192 is the engine max
  but tests the same code path). Catches a regression where a `> 4096`
  rejection is added.
- **Expected**: `PASS`.

#### B6. `tp_cylinder_32_seg` — `cylinder((256 256 128), 96, 192, 32, "z")`
- **Source**: A 32-segment cylinder (helper caps at 16, but the
  source syntax may allow arbitrary N).
- **Expected**: Recognized as `cylinder(...)` with `n=32`. **If the
  forward emitter caps at 16**, the round-trip will fail.
- **Why**: Tests the cylinder side-count upper bound (CR §4.2 side
  range `[10, 18]`). 32 segs → 34 sides → OUTSIDE the current range
  → REJECTED. Documents a false negative.
- **Expected**: `XFAIL` (current `[10, 18]` range rejects this).

#### B7. `tp_stairs_64_steps` — `stairs(256, 192, 64, "n")`
- **Source**: A staircase with 64 steps (the helper's documented max).
- **Expected**: Recognized as `stairs(...)`, count=64.
- **Why**: Tests the stairs recognizer's max count (CR §4.8 box-count
  range `[3, 64]`). 64 is the boundary; the test exists to catch a
  regression where the range is narrowed.
- **Expected**: `PASS`.

#### B8. `tp_prism_dodecagon` — 12-sided prism profile
- **Source**: `prism([...12 points...], 192, "z")`.
- **Expected**: Recognized as `prism(...)`. Round-trip fidelity is
  fragile (CR §4.5 — current logical-face range `[5, 32]` accepts 12
  walls + 2 caps = 14 faces).
- **Why**: Tests prism recognition at the upper-end profile vertex
  count. Catches a regression where the proposed `[5, 16]` tightening
  (CR §4.5 tunable threshold) is over-tight.
- **Expected**: `PASS` for recognition, but **round-trip fidelity
  UNKNOWN** (depends on vertex ordering — FPR documents this).

#### B9. `tp_subtract_cutter_extends_all_sides` — cutter extends ±X, ±Y, ±Z beyond parent
- **Source**: `subtract(parent, [box_cutter])` where the cutter AABB
  fully encloses the parent AABB on all 6 sides (cutter is larger than
  parent).
- **Expected**: Recognized as `subtract(parent, [box_cutter])` and
  produces 0 fragments — the cutter eats the entire parent. **OR**
  the converter should recognize this and emit `raw` (since 0 fragments
  means there's nothing to emit as subtract).
- **Why**: Tests the "cutter == parent" degenerate-rejection (CR §4.11
  line 3336) but where cutter STRICTLY CONTAINS parent (not equal).
  Current behavior: unclear; the gap decomposition would find that
  the entire parent volume is a gap, and the cutter AABB == parent
  AABB → degenerate reject → 0 emitted helpers.
- **Expected**: `UNKNOWN` (current behavior undocumented).

#### B10. `tp_subtract_cutter_equals_parent` — cutter == parent (0 fragments)
- **Source**: `subtract(parent, [box_cutter])` where `box_cutter` has
  the exact same AABB as `parent`.
- **Expected**: 0 fragments produced → reverse converter should emit
  nothing for this brush (no `subtract(...)`, no `box(...)`, because
  the parent is fully consumed).
- **Why**: Tests the explicit degenerate-reject check (CR §4.11 step
  g). Current code should already handle this. Catches a regression.
- **Expected**: `PASS`.

#### B11. `tp_subtract_multi_overlapping_cutters` — 3 box cutters that overlap each other
- **Source**: `subtract(parent, [c1, c2, c3])` where c1 and c2 overlap
  by 50%, and c3 is inside the overlap region.
- **Expected**: Recognized as `subtract(...)` with 3 cutters (or 2 if
  the converter deduplicates overlap).
- **Why**: Tests multi-cutter handling (CR §4.11). The forward
  fragmenter must produce non-overlapping fragments; the reverse
  converter must re-derive the original (possibly overlapping) cutter
  set. **Currently undocumented behavior.** Most likely outcome: the
  reverse converter derives 2 cutters (the union of c1+c2, plus c3) or
  1 cutter (the union).
- **Expected**: `UNKNOWN`.

#### B12. `tp_subtract_cylinder_cutter` — cylinder cutter (if supported)
- **Source**: `subtract(parent, [cylinder_cutter])` where the cutter is
  a `cylinder(...)`.
- **Expected**: Recognized as `subtract(parent, [cylinder(...)])` —
  **OR** if cylinder cutters are unsupported, recognized as
  `subtract(parent, [raw_cylinder_sides])` or falls back to per-fragment
  `box(...)` calls.
- **Why**: Tests whether the cutter classifier (CR §4.11 step f)
  handles curved (non-polyhedral) cutter shapes. The cutter classifier
  only knows bevel/clip/angled_wall/prism/box. A cylinder cutter would
  produce non-axis, non-45°, non-prism faces → falls to `box` cutter
  (the AABB) → wrong shape → round-trip fails.
- **Expected**: `XFAIL` (current cutter classifier has no cylinder
  branch; round-trip will diverge).

### Part C — Round-Trip Fidelity Tests (known-fragile cases)

Each Part C test is a `ROUNDTRIP` flavor test — the source uses a
helper, and we expect the forward→reverse→forward VMFs to match by
AABB. Most of these are documented as failing in the comprehensive
review; they are included here as `XFAIL` to track the fix.

#### C1. `rt_angled_wall_1deg` — angled_wall at 1° (near-axis-aligned)
- **Source**: `angled_wall((256 256 128), (192 32 192), 1, "z")`.
- **Expected round-trip**: PASS.
- **Why**: Tests the angled_wall recognizer's near-0° rejection
  (CR §4.4 line 1013, `angle < 0.5°`). 1° is above 0.5° → should be
  recognized as angled_wall, not collapsed to box. **However** the
  existing `angled_wall_n1.vmdsl` round-trip in `mapdsl_tests/rev/`
  shows it collapses to box — suggesting the threshold is actually
  > 1° in practice (likely due to float drift on the rotated wall
  normals).
- **Expected**: `XFAIL` (the existing angled_wall_n1 test confirms
  this fails — the reverse converter emits a `box` instead of an
  `angled_wall`).

#### C2. `rt_angled_wall_89deg` — angled_wall at 89° (near-perpendicular)
- **Source**: `angled_wall((256 256 128), (192 32 192), 89, "z")`.
- **Expected round-trip**: PASS.
- **Why**: Tests the angled_wall recognizer at the upper edge of
  the angle range. The angle is canonicalized to (-90, 90], so 89° is
  valid but very close to 90°. Catches a regression where the angle
  is snapped to 90° (becomes a box).
- **Expected**: `PASS` (89° is well away from the 0° and ±45°
  rejection bands).

#### C3. `rt_bevel_amount_half_min_dim` — bevel where chamfer cuts through to opposite face
- **Source**: `bevel((128 128 0)(384 384 256), "top+north", 128)` —
  amount = 128 = min_dim/2 (256/2). This is the maximum amount before
  the chamfer cuts through the opposite face.
- **Expected round-trip**: PASS.
- **Why**: Tests the bevel max-amount threshold (CR §4.6
  `max_amount = min_dim/2 + 1.0`). 128 is exactly at `min_dim/2`. The
  existing `bevel_top_north_amt128.vmdsl` (from the helper_matrix)
  likely already tests this. Catches a regression where the threshold
  is tightened.
- **Expected**: `PASS`.

#### C4. `rt_clip_1deg_from_axis` — clip with normal 1° off-axis
- **Source**: `clip(ref("src"), (256 256 128), (0.9998 0.0175 0),
  "negative")` — normal at 1° from +X axis.
- **Expected round-trip**: PASS (or XFAIL — see below).
- **Why**: Tests the clip recognizer's wedge-rejection band (CR §4.7
  line 1574, `nz ∈ [0.1, 0.95]` rejects wedge-likes). A 1°-from-axis
  clip has nz=0 (not in the wedge band) → should be recognized as
  clip. **However**, the box-AABB reconstruction (CR Finding #7)
  may flip the `keep` side when the clip removed an axis face.
- **Expected**: `XFAIL` (CR Finding #7 keep-side recovery is fragile).

#### C5. `rt_subtract_angled_wall_30deg` — subtract with 30° angled_wall cutter
- **Source**: `subtract(parent, [angled_wall_cutter at 30°])`.
- **Expected round-trip**: PASS — but documented as failing.
- **Why**: Directly tests CR Finding #3 / FPR's main result.
  Fragmenter-precision drift on the cutter AABB causes the forward
  re-split to produce different fragments → AABB mismatch. The
  existing `subtract_angled_wall_n30.vmdsl` and `subtract_angled_wall_p15.vmdsl`
  tests already document this as failing.
- **Expected**: `XFAIL`.

#### C6. `rt_subtract_prism_pentagon` — subtract with pentagon prism cutter
- **Source**: `subtract(parent, [prism_cutter with 5-sided profile])`.
- **Expected round-trip**: PASS — but documented as failing.
- **Why**: Tests CR §4.5 (prism pentagon vertex ordering). The
  `_order_polygon_ccw` (sort by atan2 from centroid) doesn't match
  the forward helper's vertex order → forward re-split produces
  different fragments → AABB mismatch. The existing
  `subtract_prism_pentagon.vmdsl` already documents this as failing.
- **Expected**: `XFAIL`.

#### C7. `rt_subtract_bevel_cutter` — subtract with bevel cutter
- **Source**: `subtract(parent, [bevel_cutter, "top+north", 32])`.
- **Expected round-trip**: PASS — but documented as failing.
- **Why**: Directly tests CR Finding #2 (bevel-cutter amount recovery).
  `_try_bevel_cutter` picks the wrong vertex (fragment's diagonal face,
  not the chamfer face) → recovered `amount` is the cutter's full
  width, not the chamfer inset → forward re-split produces a bevel of
  the wrong size → AABB mismatch. The existing `subtract_bevel.vmdsl`,
  `subtract_bevel_brush.vmdsl`, and `subtract_mixed_box_bevel.vmdsl`
  already document this as failing.
- **Expected**: `XFAIL`.

### Part D — Mixed / Realistic Scenarios

These combine multiple helper types in one map. Each test's metadata
declares a list of expected helper calls (with helper-type only, not
exact parameters) and a list of `expected_REJECT` helper types (types
that MUST NOT appear).

#### D1. `mixed_room_basic` — box walls + cylinder pillar + angled_wall ramp + raw detail
- **Source**: A 4-wall room (4 boxes), a cylinder pillar in the center,
  an angled_wall ramp in one corner, and 2 raw detail brushes
  (non-helper 7-side brushes) for decoration.
- **Expected**: Reverse output contains `box=4`, `cylinder=1`,
  `angled_wall=1`, and 2 `raw` brushes. Must NOT emit any `subtract`.
- **Why**: Realistic mixed map. Tests that recognizers don't interfere
  with each other and that raw fallback works alongside helpers.
- **Expected**: `PASS` (this is what the converter is designed for).

#### D2. `mixed_room_with_subtract_doorway` — box walls + box-cutter subtract doorway + adjacent box walls (FP risk)
- **Source**: A 3-wall room (3 boxes, same material, AABB-touching —
  FP risk), with a `subtract(parent_wall, [box_cutter])` carving a
  doorway in one wall.
- **Expected**: Reverse output contains `box=2` (the 2 non-carved
  walls) + `subtract=1` (the doorway). The 2 non-carved walls must
  NOT be merged into a spurious subtract.
- **Why**: Directly tests CR Finding #1 in a realistic setting. The
  3 adjacent boxes fill a clean AABB and share material — without
  the cutter-wall-plane check, the converter will emit a spurious
  subtract for them, polluting the output. Also tests that the real
  subtract (the doorway) is still recognized.
- **Expected**: `XFAIL` (the 2 adjacent boxes likely get
  mis-classified as a subtract; the doorway subtract is correctly
  recognized).

#### D3. `mixed_multi_subtract_types` — 3 subtracts of different cutter types in one map
- **Source**: A floor (`box`), with 3 separate subtract groups: one
  box-cutter, one angled_wall-cutter at 30°, one prism-cutter (triangle
  profile).
- **Expected**: Reverse output contains `subtract=3` (one per cutter
  type). The box-cutter subtract should round-trip; the other two are
  XFAIL.
- **Why**: Tests that multiple subtract groups in one map don't
  interfere via the BFS material-grouping. Each cutter type exercises
  a different cutter classifier branch.
- **Expected**: `XFAIL` (the angled_wall and prism cutters fail
  round-trip per C5 and C6; the box cutter passes).

#### D4. `stress_50_box_grid` — 50 boxes in a 5×10 grid
- **Source**: 50 boxes, same material, arranged in a grid with 1 HU
  gaps between them (so they DON'T AABB-touch — they're separated by
  a 1 HU gap on each axis).
- **Expected**: Reverse output contains `box=50`. Must NOT emit any
  `subtract` (the boxes don't touch → BFS shouldn't group them).
- **Why**: Tests the BFS AABB-touch criterion. With 1 HU gaps, the
  boxes shouldn't be grouped. **Also tests performance**: this test
  must complete in < 10 s.
- **Expected**: `PASS` (the boxes don't touch). **Performance
  budget**: 10 s.

#### D5. `stress_50_box_grid_touching` — 50 boxes in a 5×10 grid, FACE-TOUCHING
- **Source**: 50 boxes, same material, face-touching in a 5×10 grid
  (no gaps — they share faces).
- **Expected**: Reverse output contains `box=50`. Must NOT emit any
  `subtract` (the boxes are intentionally adjacent, not CSG).
- **Why**: The BFS will group all 50 boxes into ONE giant component.
  The converter MUST NOT emit a spurious `subtract` (the
  fragment-count check, if added, would reject 50 > 30; without it,
  the gap decomposition would find no gaps → fall to cutter-AABB
  fallback → spurious subtract). Tests CR Finding #1's `frag_count > 30`
  proposal AND the cutter-wall-plane check.
- **Expected**: `XFAIL` (current converter emits a spurious
  subtract). **Performance budget**: 30 s.

#### D6. `stress_100_angled_walls_random_angles` — 100 angled_walls at random angles
- **Source**: 100 `angled_wall` brushes at random angles in (-60, 60),
  random positions, no two AABB-touching. Material: same wall material.
- **Expected**: Reverse output contains `angled_wall=~100` (some at
  ±1° may collapse to box per C1; some at ±45°+aspect may be
  rejected). Must NOT emit any `subtract` (no AABB-touching).
- **Why**: Stress test for the angled_wall recognizer. Catches
  performance regressions and FP floods. Tests CR §4.4 (angled_wall
  thresholds) at scale.
- **Expected**: `PASS` (no touching → no subtract; angled_wall
  recognition at scale is well-tested by existing TF2 maps).
  **Performance budget**: 60 s.

---

## 4. Expected Status Summary Matrix

| ID | Test | Flavor | Expected | Linked Finding |
|---|---|---|---|---|
| A1 | fp_adjacent_boxes_clean_aabb | FP-REJECT | XFAIL | CR #1, FP §4.1 |
| A2 | fp_adjacent_boxes_aabb_with_gap | FP-REJECT | XFAIL | CR #1, FP §4.2 |
| A3 | fp_adjacent_angled_walls_corner | FP-REJECT | XFAIL | CR #5, FP §4.3 |
| A4 | fp_tiny_triangular_prism | FP-REJECT | PASS | CR §4.5, §5.2 |
| A5 | fp_thin_box_carved_by_box | FP-REJECT/RT | XFAIL | CR #1 trade-off |
| A6 | fp_very_thin_angled_wall | TP-RECOGNIZE | PASS | CR §4.4 |
| A7 | fp_custom_material_box | TP-RECOGNIZE | PASS | CR §5.2 |
| A8 | fp_custom_material_prism | TP-RECOGNIZE | PASS | CR §5.2 |
| A9 | fp_custom_material_adjacent_boxes | FP-REJECT | XFAIL | CR #1, §5.1 |
| A10 | fp_degenerate_collinear_face | TP-RECOGNIZE | UNKNOWN | CR §8.2 |
| A11 | fp_coincident_faces | TP-RECOGNIZE | PASS | CR §4.4, §8.2 |
| A12 | fp_near_degenerate_box_sub_hu | TP-RECOGNIZE | UNKNOWN | CR §8.2 |
| B1 | tp_box_1_hu_cube | TP-RECOGNIZE | PASS | CR §4.1 |
| B2 | tp_cylinder_3_seg | TP-RECOGNIZE | XFAIL | CR §4.2 |
| B3 | tp_prism_tiny_triangle | TP-RECOGNIZE | XFAIL | CR §6.1 |
| B4 | tp_bevel_sub_hu_chamfer | TP-RECOGNIZE | PASS | CR §4.6 |
| B5 | tp_box_8192_max | TP-RECOGNIZE | PASS | CR §8.2 |
| B6 | tp_cylinder_32_seg | TP-RECOGNIZE | XFAIL | CR §4.2 |
| B7 | tp_stairs_64_steps | TP-RECOGNIZE | PASS | CR §4.8 |
| B8 | tp_prism_dodecagon | TP-RECOGNIZE | PASS | CR §4.5 |
| B9 | tp_subtract_cutter_extends_all_sides | TP-RECOGNIZE | UNKNOWN | CR §4.11 |
| B10 | tp_subtract_cutter_equals_parent | TP-RECOGNIZE | PASS | CR §4.11 step g |
| B11 | tp_subtract_multi_overlapping_cutters | TP-RECOGNIZE | UNKNOWN | CR §4.11 |
| B12 | tp_subtract_cylinder_cutter | TP-RECOGNIZE | XFAIL | CR §4.11 step f |
| C1 | rt_angled_wall_1deg | ROUNDTRIP | XFAIL | CR §4.4 (line 1013) |
| C2 | rt_angled_wall_89deg | ROUNDTRIP | PASS | CR §4.4 |
| C3 | rt_bevel_amount_half_min_dim | ROUNDTRIP | PASS | CR §4.6 |
| C4 | rt_clip_1deg_from_axis | ROUNDTRIP | XFAIL | CR Finding #7 |
| C5 | rt_subtract_angled_wall_30deg | ROUNDTRIP | XFAIL | CR #3, FPR |
| C6 | rt_subtract_prism_pentagon | ROUNDTRIP | XFAIL | CR §4.5 |
| C7 | rt_subtract_bevel_cutter | ROUNDTRIP | XFAIL | CR #2 |
| D1 | mixed_room_basic | MIXED | PASS | (smoke test) |
| D2 | mixed_room_with_subtract_doorway | MIXED | XFAIL | CR #1 realistic |
| D3 | mixed_multi_subtract_types | MIXED | XFAIL | C5+C6+C7 |
| D4 | stress_50_box_grid (1 HU gaps) | STRESS | PASS | BFS criterion |
| D5 | stress_50_box_grid_touching | STRESS | XFAIL | CR #1 frag>30 |
| D6 | stress_100_angled_walls | STRESS | PASS | CR §4.4 at scale |

**Aggregate expected counts**:
- `PASS`: 16 tests
- `XFAIL`: 17 tests (known-failing, document the failure mode)
- `UNKNOWN`: 4 tests (surface undocumented behavior)
- **Total**: 37 tests

After the Phase 1–2 fixes from `comprehensive_review.md` §9 are
applied, the `XFAIL` count should drop to ~5 (the XFAILs that depend
on the radical global-face-database refactor: A1, A2, A3, A9, D2, D5
all need the cutter-wall-plane check from §5.1).

---

## 5. Runner Design

### 5.1 File Layout

```
eval_gauntlet_tests/
├── README.md                          # How to run + interpret results
├── manifest.toml                      # (optional) machine-readable test list
├── part_a_fp_reject/
│   ├── A1_fp_adjacent_boxes_clean_aabb.vmdsl
│   ├── A2_fp_adjacent_boxes_aabb_with_gap.vmdsl
│   ├── A3_fp_adjacent_angled_walls_corner.vmdsl
│   ├── A4_fp_tiny_triangular_prism.vmdsl
│   ├── A5_fp_thin_box_carved_by_box.vmdsl
│   ├── A6_fp_very_thin_angled_wall.vmdsl
│   ├── A7_fp_custom_material_box.vmdsl
│   ├── A8_fp_custom_material_prism.vmdsl
│   ├── A9_fp_custom_material_adjacent_boxes.vmdsl
│   ├── A10_fp_degenerate_collinear_face.vmdsl
│   ├── A11_fp_coincident_faces.vmdsl
│   └── A12_fp_near_degenerate_box_sub_hu.vmdsl
├── part_b_tp_recognize/
│   ├── B1_tp_box_1_hu_cube.vmdsl
│   ├── B2_tp_cylinder_3_seg.vmdsl
│   ├── B3_tp_prism_tiny_triangle.vmdsl
│   ├── B4_tp_bevel_sub_hu_chamfer.vmdsl
│   ├── B5_tp_box_8192_max.vmdsl
│   ├── B6_tp_cylinder_32_seg.vmdsl
│   ├── B7_tp_stairs_64_steps.vmdsl
│   ├── B8_tp_prism_dodecagon.vmdsl
│   ├── B9_tp_subtract_cutter_extends_all_sides.vmdsl
│   ├── B10_tp_subtract_cutter_equals_parent.vmdsl
│   ├── B11_tp_subtract_multi_overlapping_cutters.vmdsl
│   └── B12_tp_subtract_cylinder_cutter.vmdsl
├── part_c_roundtrip/
│   ├── C1_rt_angled_wall_1deg.vmdsl
│   ├── C2_rt_angled_wall_89deg.vmdsl
│   ├── C3_rt_bevel_amount_half_min_dim.vmdsl
│   ├── C4_rt_clip_1deg_from_axis.vmdsl
│   ├── C5_rt_subtract_angled_wall_30deg.vmdsl
│   ├── C6_rt_subtract_prism_pentagon.vmdsl
│   └── C7_rt_subtract_bevel_cutter.vmdsl
├── part_d_mixed_stress/
│   ├── D1_mixed_room_basic.vmdsl
│   ├── D2_mixed_room_with_subtract_doorway.vmdsl
│   ├── D3_mixed_multi_subtract_types.vmdsl
│   ├── D4_stress_50_box_grid.vmdsl
│   ├── D5_stress_50_box_grid_touching.vmdsl
│   └── D6_stress_100_angled_walls.vmdsl
└── run_eval_gauntlet.py              # the runner (sibling to tests)
```

### 5.2 Metadata Header

Every `.vmdsl` test file begins with a structured comment block that
the runner parses:

```vmdsl
// GAUNTLET: <id>
// name: <human-readable name>
// flavor: FP-REJECT | TP-RECOGNIZE | ROUNDTRIP | MIXED | STRESS
// expected: PASS | XFAIL | UNKNOWN
// expect_helpers: box=3, prism=0, subtract=0   # for TP/FP/MIXED
// expect_reject_helpers: subtract              # MUST NOT appear
// roundtrip_aabb: true                          # for ROUNDTRIP/MIXED
// perf_budget_sec: 10                           # for STRESS
// linked_finding: CR #1, FP §4.1
// notes: <free-form>
```

The runner reads these via simple line-prefix matching — no TOML
parser dependency.

### 5.3 Runner Pipeline

For each test file, the runner:

1. **Parse metadata** from the header comment block.
2. **Forward-compile**: `python3 mapdsl.py compile <src.vmdsl> -o
   <src.vmf>` — abort test as `COMPILE-FAIL` if exit ≠ 0.
3. **Reverse-convert**: `python3 vmf_to_mapdsl.py <src.vmf> --phase 6
   -o <rev.vmdsl>` — abort as `REVERSE-FAIL` if exit ≠ 0.
4. **Evaluate** (depends on flavor):
   - **FP-REJECT**: parse `<rev.vmdsl>`; if any line matches an
     `expect_reject_helpers` pattern (e.g., `subtract(`), the test
     FAILS. Otherwise PASSES.
   - **TP-RECOGNIZE**: parse `<rev.vmdsl>`; count helper calls; if
     counts match `expect_helpers`, PASSES; otherwise FAILS.
   - **ROUNDTRIP**: recompile `<rev.vmdsl>` → `<rev.vmf>`; run
     `vmf_roundtrip_check.py <src.vmf> <rev.vmf>`; PASS if AABBs match.
   - **MIXED**: combine FP-REJECT (no `expect_reject_helpers` appear)
     + TP-RECOGNIZE (counts match) + (optional) round-trip.
   - **STRESS**: same as MIXED + assert wall time ≤ `perf_budget_sec`.
5. **Apply `expected` overlay**: if `expected=XFAIL` and observed=FAIL,
     report `XFAIL` (not `FAIL`). If `expected=XFAIL` and observed=PASS,
     report `XPASS` (a "fix-verified" signal — flip the expected).
6. **Write report** to `reports/gauntlet_report_<timestamp>.json` and
   `.txt`.

### 5.4 Exit Codes

- `0`: all `PASS` tests passed AND all `XFAIL` tests failed (expected)
- `1`: one or more `PASS` tests failed (regression)
- `2`: one or more `XFAIL` tests passed (a fix landed — flip the
  expected status!)
- `3`: runner infrastructure error (compile/reverse crashed)
- `4`: one or more `UNKNOWN` tests failed (now they're documented FNs)

### 5.5 Performance Budgets

For STRESS tests, the runner asserts wall time per test:

| Test | Budget |
|---|---|
| D4 (50 boxes, 1 HU gaps) | 10 s |
| D5 (50 boxes, face-touching) | 30 s |
| D6 (100 angled_walls) | 60 s |

Budgets are conservative (5× the current expected time). If a budget
is exceeded, the runner reports `PERF-FAIL` but does NOT fail the test
itself (the test still passes/fails on correctness).

---

## 6. Why Each Test Is Included — Failure-Mode Coverage

This section is the "justification matrix" — for each `comprehensive_review.md`
finding, which gauntlet test exercises it.

| Finding | Tests that cover it | Notes |
|---|---|---|
| CR #1 (subtract FP-rejection missing) | A1, A2, A9, D2, D5 | A1/A2 are the simplest repros; D2/D5 are realistic. |
| CR #2 (bevel cutter amount wrong) | C7 | Already documented as failing in `subtract_bevel.vmdsl`. |
| CR #3 (angled_wall cutter precision) | C5 | Already documented as failing in `subtract_angled_wall_n30.vmdsl`. |
| CR #4 (prism FP fix insufficient) | A4 | Tiny prism — verifies COMBO_loose catches it. |
| CR #5 (angled_wall 45° blocky FPs) | A3 (indirectly — corner of two angled_walls) | Material-based filter would need a separate test (deferred). |
| CR #6 (10k-cell early-exit FN) | (deferred — requires a 1000+ fragment group, out of scope for this gauntlet) | Future work: a "stress_5000_fragments" test. |
| CR #7 (clip keep-side recovery) | C4 | 1°-from-axis clip — the canonical keep-flip repro. |
| CR #8 (box slow-path side range) | A11 | Coincident faces — exercises the merge step. |
| CR #9 (cached_faces not threaded) | (performance, not correctness — covered by D6 perf budget) | |
| CR #10 (numpy overhead) | (performance — covered by D6 perf budget) | |
| CR §4.1 (box recognizer) | B1, B5 | Min/max dimensions. |
| CR §4.2 (cylinder recognizer) | B2, B6 | Min/max segment counts. |
| CR §4.3 (wedge recognizer) | (deferred — wedge is rare and well-tested) | |
| CR §4.4 (angled_wall recognizer) | A6, C1, C2, D6 | Thin, near-0, near-90, at scale. |
| CR §4.5 (prism recognizer) | A4, A8, B3, B8, C6 | Tiny, custom material, pentagon, dodecagon. |
| CR §4.6 (bevel recognizer) | B4, C3 | Min/max amount. |
| CR §4.7 (clip recognizer) | C4 | Near-axis clip + keep-side. |
| CR §4.8 (stairs recognizer) | B7 | Max step count. |
| CR §4.9 (hollow recognizer) | (deferred — hollow is rare and well-tested) | |
| CR §4.11 (subtract recognizer) | A1, A2, A9, B9, B10, B11, B12, C5, C6, C7, D2, D3, D5 | Full coverage. |
| CR §5.2 (material blacklist) | A4, A7, A8 | tiny prism w/ playerclip, custom materials. |
| CR §8.2 (degenerate brushes) | A10, A11, A12 | Collinear, coincident, sub-HU. |
| FPR (fragmenter precision) | C5, C6 | Quantified precision drift. |

**Coverage gaps (deferred to future gauntlet versions)**:
- Displacement row-data round-trip (CR §4.10) — requires a displacement-
  rich test map; deferred.
- 10k-cell grid early-exit (CR #6) — requires a 1000+ fragment group;
  deferred.
- Material-based angled_wall FP filter (CR §6.2) — requires a real
  koth_king subset; deferred to "TF2 subset" gauntlet.

---

## 7. Implementation Notes (for the test .vmdsl files)

### 7.1 Source Syntax Conventions

The forward `.vmdsl` source syntax (verified against
`/tmp/my-project/scripts/mapdsl_tests/gen_helper_matrix.py` and
`gen_csg_matrix.py`):

```vmdsl
// Header
mapversion = "1"
grid = "1"

// Single-brush helpers — inside a brush block, with mat = on next line
brush "wall" {
    box((0 0 0) (256 256 256))
    mat = "dev/dev_measurewall01a"
}

brush "wall" {
    cylinder((256 256 128), 96, 192, 8, "z")
    mat = "dev/dev_measurewall01a"
}

brush "wall" {
    angled_wall((256 256 128), (192 32 192), 30, "z")
    mat = "dev/dev_measurewall01a"
}

brush "wall" {
    prism([(256 128) (384 384) (128 384)], 192, "z")
    mat = "dev/dev_measurewall01a"
}

brush "wall" {
    bevel((128 128 0) (384 384 256), "top+north", 32)
    mat = "dev/dev_measurewall01a"
}

// Multi-brush helpers — top-level, with `as <name>`
hollow((0 0 0) (512 512 256), 16) as wall
stairs(256, 192, 16, "n") as wall

// CSG — top-level, brush refs
brush "parent" { box((0 0 0) (512 512 256)); mat = "dev/dev_measurewall01a" }
brush "cut1"   { box((128 128 32) (384 384 224)); mat = "tools/toolsnodraw" }
subtract(ref("parent"), ref("cut1")) as out1

// Clip cutter — clip is a transform
brush "src" { box((64 64 0) (448 448 256)); mat = "dev/dev_measurewall01a" }
clip(ref("src"), (256 256 128), (0.866 0.5 0), "negative") as wall
```

Notes:
- The `box((min) (max))` form (without material arg) followed by
  `mat = "..."` is the canonical reverse-converter output form; both
  this and the inline `box((min) (max) "mat")` form are accepted by
  the forward parser.
- Coordinates are space-separated inside parens: `(x y z)`, not
  comma-separated.
- `mat = "..."` uses an `=` sign; helper calls with material arg use
  comma-separated positional args.
- Comments (`//`) are allowed anywhere.

### 7.2 Brush naming

For multi-brush subtracts and clips, brush names matter because
`ref("name")` must resolve. We use names like `parent`, `cut1`,
`cut2`, `src`, etc. The forward emitter creates world brushes in
file order, so naming is purely for the source-level reference.

### 7.3 What the runner can verify without running

The runner does NOT need to run the converter to validate a test
file's metadata header — it parses the header at startup and reports
any test whose `expect_helpers` counts can't be satisfied (e.g., a
TP-RECOGNIZE test that doesn't actually use the helper in its
source).

---

## 8. Sync Plan

1. **Design doc** (this file): written to
   `/home/z/my-project/scripts/eval_gauntlet_design.md` and synced to
   bridge at
   `/home/clare/aistuff/projects/MapDSL/research/eval_gauntlet/eval_gauntlet_design.md`.
2. **Test files**: written under
   `/home/z/my-project/scripts/eval_gauntlet_tests/`, each synced to
   bridge at `/home/clare/aistuff/projects/MapDSL/research/eval_gauntlet/tests/<part>/<name>.vmdsl`.
3. **Runner**: `run_eval_gauntlet.py` written alongside the tests,
   synced to bridge at `/home/clare/aistuff/projects/MapDSL/research/eval_gauntlet/run_eval_gauntlet.py`.
4. **README**: short README in the tests directory explaining how to
   run the gauntlet.

The bridge_client.py upload commands (run from the sandbox):

```bash
python3 /tmp/my-project/scripts/bridge_client.py upload \
  /home/z/my-project/scripts/eval_gauntlet_design.md \
  /home/clare/aistuff/projects/MapDSL/research/eval_gauntlet/eval_gauntlet_design.md

# Per-test sync (one per file):
python3 /tmp/my-project/scripts/bridge_client.py upload \
  /home/z/my-project/scripts/eval_gauntlet_tests/part_a_fp_reject/A1_fp_adjacent_boxes_clean_aabb.vmdsl \
  /home/clare/aistuff/projects/MapDSL/research/eval_gauntlet/tests/part_a_fp_reject/A1_fp_adjacent_boxes_clean_aabb.vmdsl
```

---

## 9. Open Questions (to resolve when running the gauntlet)

These are flagged `UNKNOWN` in the expected-status matrix. Running
the gauntlet will resolve them:

1. **A10 (collinear face)**: Does `_outward_normal_wrt_centroid` return
   `None` cleanly, or does the recognizer crash? If crash → `FAIL`
   with stack trace; document the fix path.
2. **A12 (sub-HU box)**: Does the forward emitter snap 0.5 HU to 0 or
   1? If snap → round-trip produces 0 or 1 HU → AABB mismatch → FAIL.
3. **B9 (cutter strictly contains parent)**: Does the converter emit
   nothing, emit `subtract` with a single fragment, or crash?
4. **B11 (overlapping cutters)**: Does the converter dedupe overlap,
   emit overlapping cutters, or fall back to raw?

These are intentionally NOT predicted — the gauntlet exists to surface
them.

---

## 10. Sync Log

- 2025-09-17: Initial design draft. Sections 1-7 written, synced to bridge.
- 2025-09-17: Section 8 (Sync Plan) and Section 9 (Open Questions) added.
- 2025-09-17: Test file generation begins after design doc synced.
- 2025-09-17: All 37 `.vmdsl` test files written under
  `/home/z/my-project/scripts/eval_gauntlet_tests/`, plus
  `run_eval_gauntlet.py` runner and `README.md`. Dry-run validation
  confirms all 37 metadata headers parse correctly. Aggregate counts
  verified: PASS=16, XFAIL=17, UNKNOWN=4, total=37.
- 2025-09-17: All deliverables synced to bridge at
  `/home/clare/aistuff/projects/MapDSL/research/eval_gauntlet/`:
  - `eval_gauntlet_design.md` (48,261 bytes)
  - `run_eval_gauntlet.py` (26,933 bytes)
  - `README.md` (4,053 bytes)
  - `tests/part_a_fp_reject/` (12 .vmdsl files)
  - `tests/part_b_tp_recognize/` (12 .vmdsl files)
  - `tests/part_c_roundtrip/` (7 .vmdsl files)
  - `tests/part_d_mixed_stress/` (6 .vmdsl files)

---

## 11. Files Produced

- `/home/z/my-project/scripts/eval_gauntlet_design.md` — this file.
- `/home/z/my-project/scripts/eval_gauntlet_tests/` — 37 `.vmdsl` test
  files + `run_eval_gauntlet.py` + `README.md`.
- All synced to bridge at
  `/home/clare/aistuff/projects/MapDSL/research/eval_gauntlet/`.

## 12. Summary for Implementation Agent

**What this gauntlet gives you**:
- 37 tests covering all 10 of the comprehensive-review findings that
  have an observable failure mode.
- 17 `XFAIL` tests that document current known failures — these are
  the acceptance criteria for the Phase 1–2 fixes (CR §9). When a fix
  lands, flip the test's `expected` to `PASS` and the runner will
  report `XPASS`.
- 4 `UNKNOWN` tests that surface undocumented behavior.
- 16 `PASS` tests that act as a regression baseline — if any of these
  break, a fix has over-reached.

**How to use it**:
1. Run `python3 /home/z/my-project/scripts/eval_gauntlet_tests/run_eval_gauntlet.py`
   from the scatter_impl codebase root.
2. Look at `reports/gauntlet_report_<timestamp>.txt` for the summary.
3. Triage: any `FAIL` (not `XFAIL`) is a regression. Any `XPASS` is a
   fix that needs its `expected` flipped.
4. After implementing a fix from `comprehensive_review.md` §9, re-run
   the gauntlet. The corresponding `XFAIL` should become `XPASS` →
   flip to `PASS`.

**Limitations**:
- The gauntlet tests the reverse converter in isolation (clean
  forward-compiled VMFs only). It does NOT test decompiled-map
  robustness — that requires the TF2-subset gauntlet (future work).
- The 10k-cell grid early-exit FN (CR #6) is not covered — would
  require a 1000+ fragment group, out of scope.
- Displacement row-data round-trip (CR §4.10) is not covered.
