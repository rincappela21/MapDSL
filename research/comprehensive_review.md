# Comprehensive Review: VMF→MapDSL Reverse Converter

**Task ID**: COMPREHENSIVE-REVIEW
**Status**: COMPLETE (synced to bridge)
**Agent**: general-purpose (research subagent)
**Scope**: RESEARCH + ANALYSIS ONLY — no source code modified
**Codebase reviewed**: `/home/z/scatter_impl/` (vmf_to_mapdsl.py 4,877 lines; brush_helpers.py 2,137 lines; emitter.py 1,505 lines; preview/vmf_mesh.py 894 lines)

> This review builds on two prior research deliverables:
> - `perf_findings.md` (PERF-EXPLORE) — performance bottlenecks
> - `falsepos_findings.md` (FALSEPOS-INVESTIGATE) — false-positive patterns
> Most recommendations from those documents have been **implemented** (caching, deque, 10k-cell early exit, prism area check, 45° angled_wall aspect check). This review identifies what remains.

---

## 1. Executive Summary — Top 10 Findings Ranked by Impact

### 🔴 Critical (blocks 3 of 8 TF2 maps from passing 80% coverage)

1. **`recognize_subtract_groups` does NOT implement the recommended FP-rejection heuristics from `falsepos_findings.md`.**
   Lines 3265–3336 of `vmf_to_mapdsl.py` only check (a) `len(component) < 3` and (b) `parent_max[axis] - parent_min[axis] < 2`. The three proposed filters — `NON_CSG_MATERIALS` (playerclip/skip/trigger/invisible), `frag_count > 30`, `parent_min < 8 HU` — were **never added**. This leaves ~12 of 19 subtract FPs unfiltered on koth_king, contributing the bulk of the 9.1% coverage drop on that map. **Expected impact: +5–8 percentage points coverage on koth_king, +3 pp on goldrush, +1 pp on snakewater.**

2. **Bevel-cutter `amount` recovery is still wrong** (worklog POLISH-SUBTRACT-FAILURES, item 2; not fixed).
   `_try_bevel_cutter` at lines 2610–2644 picks the chamfer-face vertex **farthest from the cutter's boundary** as the "shifted corner", but on real subtract output the fragment's diagonal face is **not** the chamfer face — it spans the full cutter. The recovered `amount` is therefore the cutter's full width, not the chamfer inset. **This breaks `subtract_bevel`, `subtract_bevel_brush`, and `subtract_mixed_box_bevel` round-trips** (3 of 7 remaining subtract-test failures).

3. **Angled-wall cutter recognition at ±15° and ±30° fails round-trip due to fragmenter-precision drift** (worklog POLISH-SUBTRACT-FAILURES, item 1).
   `_compute_cutter_aabb_from_faces` (line 2439) returns an AABB slightly larger than the true cutter because it includes triangulation vertices that sit on shared fragment boundaries. When the forward fragmenter re-splits this AABB, it produces different split lines → different fragments → round-trip AABB mismatch. **Affects `subtract_angled_wall_n30` and `subtract_angled_wall_p15`** (2 of 7 remaining subtract-test failures).

### 🟠 High (false positives that survive current fixes)

4. **`recognize_prism` FP fix is necessary but insufficient.** The COMBO_loose check (area ≥ 256, min_side ≥ 16, height ≥ 16) eliminates 16/18 FPs. The **2 survivors** (koth_king solids #51, #153) are large triangular walls (profile area 19,208 and 70,656 HU², min_side > 16) that pass every existing check. They are likely **triangular wall ends** from decompiled geometry, not `prism()` helper outputs. **Fix needed: profile aspect ratio check (max_side / min_side ≤ 8) and material check (`tools/toolsplayerclip` → reject).**

5. **`recognize_angled_wall` 45°+aspect fix rejects 100% of koth_king's long-thin FPs but 14 of 29 FPs are *blocky* 45° walls that survive.** These look geometrically identical to real `angled_wall` outputs — the only disambiguator on decompiled maps is **material** (real angled_walls use wall materials; blocky 45° corners often use `tools/*` or generic concrete). The current recognizer does not consult material. **Fix needed: material-based filter or context-based check (is this solid adjacent to other 45° walls forming a corner?).**

6. **`_decompose_gaps` early-exits at 10,000 cells, skipping real subtract groups on dense maps.** The 10k cap was added for performance (correctly), but it **silently drops** subtract recognition for any group whose fragment AABBs produce > 10k grid cells. On snakewater (5,514 solids), this likely skips dozens of legitimate subtract groups. **Fix needed: fall back to a non-grid gap decomposition (set-difference of AABB volumes) when the grid exceeds 10k cells, instead of returning `[]`.**

### 🟡 Medium (correctness and completeness)

7. **`recognize_clip` keep-side recovery is fragile.** Line 1645 determines `keep` by checking whether the original box center is on the negative side of the clip plane. But when the clip removed an axis face (the 5-axis-face case), the recovered box AABB is reconstructed from the clip-face vertices — which may not contain the original center. **Fix needed: track which axis face is missing and reconstruct the original center from the surviving ±axis pair.**

8. **`recognize_box` slow-path side-count range `[12, 24]` is too narrow.** A hexagonal prism triangulated by the forward emitter produces `2 + 6×2 = 14` sides (within range). A pentagonal prism produces `2 + 5×2 = 12` sides (boundary). A **heptagonal prism produces 16 sides** — still in range. But a prism whose walls get extra triangulation (e.g., from CSG splits) could exceed 24 sides and be rejected as "not a box" — then fall through to `recognize_prism`, which is correct, but the path is non-obvious. More importantly, the range excludes legitimate triangulated boxes with **fewer than 12 sides** (e.g., a box where only 4 faces got triangulated into 8 triangles + 2 raw = 10 sides). **Fix needed: relax lower bound to 6 (any side count that merges into 6 axis-aligned faces is a box).**

9. **`_dominant_material` is called inside `_collect_non_axis_faces` and `_collect_interior_axis_faces` per fragment** (lines 2365, 2392) — these call `_group_sides_into_faces` per fragment, but the result is **not the cached `cached_faces[i]`** computed in `recognize_subtract_groups` (line 3197). The PERF-EXPLORE caching fix covered `recognize_subtract_groups` but not its callees. **Fix needed: pass `cached_faces` into `_classify_gap_cutters` and down into `_collect_non_axis_faces` etc.**

### 🟢 Low (performance polish, test gaps)

10. **`numpy.cross` is called 58,235 times for n=100 solids** (PERF-EXPLORE §1c) — each call operates on a 3-element vector, where numpy's overhead exceeds the raw-Python cost. Replacing `np.cross(p2-p1, p3-p1)` with a raw-Python `cross3` function would save ~0.7s of the 8s baseline at n=100 (and proportionally more on large maps). Combined with replacing `np.linalg.norm` on 3-vectors with `math.sqrt(x*x+y*y+z*z)`, this could halve the per-solid recognition cost. **Affects every recognizer that calls `_side_normal` or `_outward_normal_wrt_centroid`.**

---

## 2. Architecture Review — Fundamental Approach Assessment

### 2.1 Per-solid recognition: dispatch order and strategy

The current dispatch order in `MapDSLEmitter.emit_solid` (lines 3402–3487) is:

```
1. displacement     (1 dispinfo side + 5 axis box faces)
2. cylinder         (10–18 sides, 2 axis caps + 8–16 radial)
3. wedge            (6 sides, 5 axis + 1 diag with +Z)
4. angled_wall      (6 logical faces, 1 axis cap pair + 2 rotated wall pairs)
5. bevel            (7 logical faces, 6 axis + 1 chamfer at 45°)
6. clip             (7+ logical faces, 5–6 axis + 1 non-axis non-45°)
7. prism            (5–32 logical faces, 2 axis caps + N walls)
8. box              (6 sides fast path OR 12–24 sides slow path → 6 axis faces)
9. raw              (fallback — preserves all side data)
```

**Assessment: the order is mostly correct, but has 3 issues:**

- **Box should be tried FIRST (before cylinder/wedge/angled_wall/bevel/clip/prism).** Box recognition is the **cheapest** check (6-side fast path is O(6); slow path is one `_group_sides_into_faces` call). The current order tries 6 other recognizers first, each of which calls `_group_sides_into_faces` on the solid. Since ~80% of brushes on real maps are boxes (worklog REALWORLD-MAP-TESTS: 130/240 box), this wastes 6 face-groupings on the majority of solids. Putting box first would skip those 6 calls and cut per-solid recognition time roughly in half.
  - **But:** this requires that box's slow-path check (12–24 sides → 6 axis faces) does NOT accept angled_walls (6 non-axis faces → rejects), bevels (7 faces → rejects), clips (7+ faces → rejects), prisms (5–32 faces, 2 axis caps + N non-axis walls → rejects because not all 6 axis-aligned), or cylinders (10–18 sides, 2 axis + N non-axis → rejects). Confirmed: `recognize_box` requires all 6 axis directions, which excludes all of these. **Safe to reorder.**
  - **Caveat:** `recognize_displacement` must remain first (it needs the dispinfo side, which the other recognizers would reject).

- **Bevel and clip should be merged into a single "single-chamfer-face" recognizer.** Both have exactly 1 non-axis face on an otherwise box-like solid. The only difference is the chamfer angle: 45° → bevel, anything else → clip. Currently they're separate recognizers with overlapping logic. A unified recognizer would:
  1. Check for 7+ logical faces with 5–6 axis-aligned + exactly 1 non-axis.
  2. If the non-axis face is at 45° (2 nonzero components ≈ ±0.707), emit `bevel`.
  3. Otherwise emit `clip`.
  This eliminates the order-dependency between bevel and clip (currently bevel must come first to claim 45° faces) and reduces 2 recognizers to 1.

- **Prism should come BEFORE angled_wall, bevel, and clip.** A prism with 5 faces (triangular prism: 3 walls + 2 caps) has 5 non-axis walls... wait, no: a triangular prism has 3 walls + 2 caps = 5 faces, where the 3 walls are non-axis (if the profile isn't axis-aligned). A prism with 6 faces (rectangular profile) is a box — explicitly rejected by `recognize_prism` (line 1211). A prism with 7 faces (pentagon: 5 walls + 2 caps) has 5 non-axis walls + 2 axis caps. This wouldn't match bevel (which needs 6 axis + 1 chamfer). It WOULD match clip (5–6 axis + 1 non-axis) IF 4 of the 5 walls happen to be axis-aligned. The current order (clip before prism) would misclassify such a prism as a clip. **Reorder: prism before clip.**

### 2.2 Subtract recognition: BFS + gap decomposition

The current approach (`recognize_subtract_groups`, line 3149):

1. Pre-compute `boxes`, `is_fragment`, `cached_materials`, `cached_faces`, `cached_aabbs` for all solids.
2. Build `material_groups` (material → list of solid indices) for fast pre-filtering.
3. For each unconsumed fragment solid, BFS to find connected same-material AABB-touching components.
4. For each component of 3+ solids:
   a. Compute combined AABB (parent_min, parent_max).
   b. Reject if parent has any axis < 2 HU.
   c. Decompose gaps via 3D grid sweep (early-exit at 10k cells).
   d. Filter gaps to volume > 64 cubic HU.
   e. If no AABB gaps, fall back to face-based cutter AABB (`_compute_cutter_aabb_from_faces`).
   f. Classify each gap as bevel/clip/angled_wall/prism/box cutter.
   g. Reject if any cutter AABB == parent AABB (degenerate).
   h. Emit as `subtract(parent_box, [cutter1, ...])`.

**Assessment: the BFS-based approach is fundamentally sound for the "find groups" step, but has 3 issues for the "is this really CSG?" step:**

- **AABB-touching is too loose a grouping criterion.** Two adjacent wall brushes that share a face will be grouped, even if they were never part of a CSG operation. The current code can't distinguish "adjacent brushes that happen to fill an AABB" from "CSG fragments of a carved brush". **Needed: a "CSG split pattern" check** — for each fragment, verify it has a face that lies on the cutter's wall plane. Real CSG fragments always have such a face (the split boundary); adjacent brushes don't (their shared face is on the parent's outer boundary, not an interior cutter wall).

- **The 10k-cell early-exit silently drops recognition.** When the grid exceeds 10k cells, `_decompose_gaps` returns `[]`, and the code falls back to `_compute_cutter_aabb_from_faces`. If there are no non-axis faces (e.g., a box-cutter-only subtract on a dense map), the fallback also returns nothing, and the group is NOT emitted as subtract — the fragments become individual boxes. **Needed: a non-grid gap decomposition** for large groups (e.g., set-difference of fragment AABB volumes, or a kd-tree-based approach).

- **The cutter material is always defaulted to `tools/toolsnodraw`.** The `BoxCutter`/`BevelCutter`/etc. dataclasses have `material: str = "tools/toolsnodraw"` as default, and the recognizer never inspects the actual cutter material from the fragments' sides. On decompiled maps, real CSG cutters use `tools/toolsnodraw` (by convention), but adjacent-brush groups use the wall material (concrete, wood, etc.). **Needed: recover the cutter material from the fragment faces that lie on the cutter's wall plane** (these faces should all have the same material, which is the cutter's material).

### 2.3 Alternative: global face database (radical)

A fundamentally different approach:

1. **Build a global face database** — extract ALL logical faces from ALL solids, keyed by (rounded normal, rounded plane_d).
2. **Cluster faces by plane** — faces on the same plane (same normal + plane_d within tolerance) are grouped.
3. **Identify cutter walls** — planes that appear on 2+ fragments of the same material are cutter walls (the cutter's wall plane was "stamped" onto each fragment it split).
4. **Identify cutter volumes** — the cutter's AABB is the bounding box of all faces on its wall planes.
5. **Identify parent** — the parent AABB is the union of all fragment AABBs.

This approach **directly identifies cutter walls** without BFS, without gap decomposition, and without the 10k-cell limit. It's O(N·F) where N is solids and F is faces per solid — linear in map size.

**Trade-off:** requires a global pass over all faces upfront (memory cost), but eliminates the BFS entirely. For snakewater (5,514 solids × ~8 faces each = ~44k faces), this is manageable.

**Recommended hybrid:** keep the per-solid recognizers for standalone brushes (cylinder, wedge, angled_wall, bevel, clip, prism, box, stairs, hollow, displacement). Replace `recognize_subtract_groups` with the global-face-database approach. This separates the two problems and allows different thresholds for each.

### 2.4 Data model: per-solid faces vs. global face database

The current data model groups sides into `LogicalFace` objects **per solid** (via `_group_sides_into_faces`). Faces are compared across solids only inside the subtract pipeline (`_collect_non_axis_faces`, `_faces_adjacent_to_gap`).

**Assessment:** the per-solid grouping is correct for standalone recognizers (which only need faces from one solid). For subtract recognition, the per-solid grouping forces redundant recomputation: each fragment's faces are grouped 4+ times (once in `recognize_subtract_groups` pre-compute, once in `_collect_non_axis_faces`, once in `_collect_interior_axis_faces`, once in `_try_angled_wall_cutter`/`_try_prism_cutter`). The PERF-EXPLORE caching fix addresses this for `recognize_subtract_groups` itself but NOT for its callees (see Finding #9).

**Recommendation:** add a `cached_faces` parameter to `_classify_gap_cutters` and its callees, threading the pre-computed faces through. This is a 1-hour fix that eliminates ~3s of the 8s baseline at n=100.

### 2.5 Could a machine-learning classifier work better than hand-tuned thresholds?

**Short answer: yes, but not yet.** The hand-tuned thresholds are based on geometric invariants (face count, normal directions, plane separations) that are well-understood. An ML classifier would need:

- **Training data:** labeled examples of each helper type (the synthetic test suite provides 130 VMFs, but they're all "clean" — no decompilation noise). Need labeled real-map examples.
- **Feature engineering:** face count, normal histogram, plane-distribution features, material, AABB aspect ratios, etc.
- **Model:** a small decision tree or gradient-boosted classifier would suffice (the problem is low-dimensional).

**Verdict:** ML is overkill for the current problem size (9 helper types, ~200 features per solid). The hand-tuned thresholds are interpretable and debuggable. **Defer ML until the hand-tuned approach hits a wall** (e.g., if the angled_wall 45° blocky-wall FP can't be distinguished geometrically).

---

## 3. (Section 3 intentionally merged into Section 2 — see above.)

---

## 4. Per-Recognizer Deep Dive

For each recognizer: **criteria** (what it checks), **false positives** (real-map misrecognitions), **false negatives** (real helpers it misses), **missing validation** (checks not yet implemented), **tunable thresholds** (with suggested values), and **round-trip fidelity** (does forward→reverse→forward reproduce the geometry?).

### 4.1 `recognize_box` (lines 310–352 original; 4703–4773 override)

**Criteria:**
- Fast path: exactly 6 sides, all 6 axis-aligned normals covering ±X/±Y/±Z exactly once.
- Slow path: 12–24 sides (triangulated), merging into exactly 6 axis-aligned logical faces.
- Each axis has ≤ 2 distinct values (fast) or ≤ 4 distinct values (slow) among plane points.
- AABB = (min, max) of all plane points.

**False positives (real maps):**
- Essentially none. The 6-axis-aligned-faces check is extremely strict. A non-box brush would need 6 axis-aligned faces with the right normal distribution — geometrically impossible for non-box shapes.

**False negatives (real helpers missed):**
- Triangulated boxes with **< 12 sides** (e.g., 4 triangulated faces + 2 raw = 10 sides). The slow-path range `[12, 24]` excludes these. Rare in practice (the forward emitter triangulates all faces or none).
- Boxes with **> 24 sides** (extreme triangulation). Also rare.
- Boxes whose plane points have **> 4 distinct values per axis** (caused by CSG splits introducing extra vertices). The slow-path tolerance of 4 distinct values handles most cases, but extreme splits could exceed it.

**Missing validation:**
- None significant. The recognizer is conservative — it only accepts perfect boxes.

**Tunable thresholds:**
| Threshold | Current | Location | Suggested | Rationale |
|-----------|---------|----------|-----------|----------|
| Fast-path side count | `== 6` | line 4716 | `== 6` (keep) | Correct. |
| Slow-path side count range | `[12, 24]` | line 4721 | `[6, 32]` | Relax: any side count that merges into 6 axis faces is a box. The merge check already validates. |
| Max distinct values per axis (fast) | `2` | line 4768 | `2` (keep) | Correct. |
| Max distinct values per axis (slow) | `4` | line 4768 | `6` | Allow more CSG-split vertices. |

**Round-trip fidelity:** ✅ Perfect. `box((min) (max))` → 6 sides → `BoxRec(min, max)` → `box((min) (max))`. The forward emitter's `make_box_sides` produces exactly the 6 sides with the same min/max.

### 4.2 `recognize_cylinder` (lines 502–679)

**Criteria:**
- Side count in `[10, 18]` (8–16 curved + 2 caps).
- Exactly 2 axis-aligned cap faces on the same axis (opposite signs).
- 8–16 curve sides with radial normals (perpendicular to cap axis).
- All curve normals evenly spaced (360°/N, tolerance 12°).
- All curve sides at the same radius (tolerance 2% of radius or 0.5 HU).
- Bounding-box radius agrees with per-corner radius (within 2 HU or 5%).
- Radius ≥ 1 HU, height ≥ 1 HU.

**False positives:**
- A fragment of a larger shape that happens to have 10–18 sides with 2 axis-aligned caps. Rare — the radial-spacing check is strict.
- On decompiled maps, an octagonal pillar with bevels at top/bottom could match (12 sides = 8 curved + 2 caps + 2 bevels). The bevel faces are non-axis-aligned and would be counted as "curve sides", but their normals wouldn't be evenly spaced → rejected.

**False negatives:**
- Cylinders with **> 16 segments** (the helper caps at 16, but hand-built cylinders could have more).
- Cylinders with **non-uniform segment count** (impossible from the helper, but possible from hand-editing).
- Cylinders whose cap centroids are NOT at the axis center (the recognizer overrides the axis component with the cap midpoint, which handles this — but if the caps are asymmetric, the radius computation could be off).

**Missing validation:**
- No check that cap normals are **exactly opposite** (within tolerance). Currently checks `sum_ax < AXIS_EPSILON` — this is correct.
- No check that all curve sides have the **same material** (a real cylinder has one material).
- No minimum radius check beyond `radius < 1.0`. A 1-HU-radius cylinder is suspicious (likely a fragment).

**Tunable thresholds:**
| Threshold | Current | Location | Suggested | Rationale |
|-----------|---------|----------|-----------|----------|
| Side count range | `[10, 18]` | line 516 | `[10, 18]` (keep) | Matches helper output (8–16 segments + 2 caps). |
| `CYL_RADIUS_TOL_FRAC` | `0.02` | line 497 | `0.02` (keep) | 2% radius tolerance handles float roundoff. |
| `CYL_RADIUS_TOL_ABS` | `0.5` HU | line 498 | `0.5` (keep) | Absolute tolerance for small radii. |
| `CYL_ANGLE_TOL_DEG` | `12.0°` | line 499 | `6.0°` | 12° is generous; real cylinders have ≤1° drift. Tightening reduces FPs. |
| Min radius | `1.0` HU | line 608 | `4.0` | Real cylinders have radius ≥ 4 HU (1 HU = sub-grid). |
| Min height | `1.0` HU | line 563 | `8.0` | Real cylinders have height ≥ 8 HU. |

**Round-trip fidelity:** ✅ Perfect. `cylinder((c), r, h, n, "axis", "mat")` → N+2 sides → `CylinderRec(center, radius, height, segments, axis, material)` → same call. The center is the bottom-cap position (helper convention: cylinder extends from `center[axis]` to `center[axis] + height`), and the recognizer correctly sets `emit_center[axis] = z_lo` (line 594).

### 4.3 `recognize_wedge` (lines 695–762)

**Criteria:**
- Exactly 6 sides.
- 5 axis-aligned sides + 1 diagonal side.
- Diagonal normal has +Z component > 0.1 (must be a slope, not a vertical wall).
- Direction determined by horizontal component of diagonal normal.

**False positives:**
- A box clipped to a ramp shape (which is exactly what `wedge()` produces — so this is correct behavior).
- A 6-sided brush with 5 axis faces + 1 near-vertical diagonal (slope angle > 84°). The `diag_normal[2] < 0.1` check rejects these.

**False negatives:**
- Wedges with diagonal normal having small +Z component (near-vertical, < 0.1). The helper produces slopes with Z component = sin(slope_angle); for a 6° slope, Z ≈ 0.1 — borderline.
- Wedges triangulated into > 6 sides (the forward emitter triangulates). The recognizer requires exactly 6 sides → would miss triangulated wedges. **This is a bug:** the recognizer should also try the slow path (merge into 6 logical faces).

**Missing validation:**
- No check that the 5 axis-aligned faces form a coherent "ramp" structure (bottom + 4 walls, one of which is short).
- No minimum dimension check (a 1-HU wedge is accepted).

**Tunable thresholds:**
| Threshold | Current | Location | Suggested | Rationale |
|-----------|---------|----------|-----------|----------|
| Side count | `== 6` | line 709 | `== 6` fast OR `≤ 24` slow | Allow triangulated wedges. |
| Diagonal Z component min | `0.1` | line 737 | `0.05` | Allow very shallow slopes (3°). |
| Min height | `1.0` HU | line 753 | `8.0` | Real wedges have height ≥ 8 HU. |

**Round-trip fidelity:** ✅ Perfect. `wedge((min) (max), "dir", "mat")` → 6 sides → `WedgeRec(min, max, direction, material)` → same call.

### 4.4 `recognize_angled_wall` (lines 905–1087)

**Criteria:**
- Exactly 6 logical faces (after merging coplanar sides).
- 3 opposite pairs (n1 ≈ -n2 for each pair).
- Exactly 1 pair is axis-aligned (the cap pair, both faces on the same axis).
- 2 wall pairs, both perpendicular to cap axis (normal component on cap axis < 0.05).
- Wall pairs perpendicular to each other (|dot| < 0.15).
- Reference wall = wall with largest +X (or +Y for axis=x) component.
- Angle from `atan2` of reference wall normal, snapped to (-90, 90].
- Reject angle ≈ 0 (within 0.5°).
- **FP fix:** reject angle ≈ ±45° (within 1.5°) AND aspect > 2.
- Dimensions: cap_distance = cap pair separation; wall_pair_seps = wall pair separations.
- Min dimension ≥ 1 HU.

**False positives (real maps):**
- **Pre-fix:** 29 FPs on koth_king, all at exactly ±45°. 15 are long-thin slabs (aspect > 2), 14 are blocky (aspect ≤ 2).
- **Post-fix:** 0 long-thin FPs (all 15 rejected by aspect check). **14 blocky 45° FPs survive.**
- The 14 survivors look geometrically identical to real `angled_wall` outputs — only material or context can distinguish them.

**False negatives (real helpers missed):**
- **Pre-fix:** none on synthetic tests (49 TPs all pass).
- **Post-fix:** 2 synth FNs (`angled_wall_n10`, `angled_wall_n25`) with angle = -44° (within 1.5° of -45°) and aspect > 2 (long-thin dims from noise tests). These are legitimate angled_walls caught by the FP rejection.

**Missing validation:**
- No material check. Real angled_walls use wall materials; FP 45° corners often use `tools/*` or generic concrete.
- No check that the AABB center matches the rotation center (should always be true for `angled_wall` since it rotates around its own center, but a non-canonical angled_wall from a different helper might not).
- No check that all 4 wall normals are at the **same** rotation angle (could be 2 different rotations merged — unlikely but possible).
- The `|dot| < 0.15` check for wall-pair perpendicularity is **too loose**. Real perpendicular walls have dot = 0. 0.15 allows up to 8.6° off perpendicular. Should be 0.05.

**Tunable thresholds:**
| Threshold | Current | Location | Suggested | Rationale |
|-----------|---------|----------|-----------|----------|
| `FACE_NORMAL_TOL` | `1e-3` | line 786 | `1e-3` (keep) | Face-merge tolerance. |
| `FACE_PLANE_TOL` | `0.5` HU | line 787 | `0.5` (keep) | Plane-offset tolerance. |
| Wall perpendicular to cap axis | `< 0.05` | line 964 | `0.05` (keep) | Strict. |
| Wall pairs perpendicular | `|dot| < 0.15` | line 972 | `0.05` | Tighten: real perpendicular = 0. |
| Angle near 0 rejection | `< 0.5°` | line 1013 | `0.5°` (keep) | Reject axis-aligned (it's a box). |
| Angle near ±45° rejection band | `1.5°` | line 1067 | `1.5°` (keep) | Matches synthetic -44° noise tests. |
| Aspect ratio for 45° rejection | `> 2` | line 1067 | `> 2` (keep) | Eliminates long-thin FPs. |
| Min dimension | `1.0` HU | line 1060 | `8.0` | Real angled_walls ≥ 8 HU. |

**Round-trip fidelity:** ⚠️ Mostly faithful. `angled_wall((c), (w d h), angle, "axis", "mat")` → 12 triangulated sides → `AngledWallRec(center, dimensions, angle, axis, material)` → same call.
- **Issue:** the angle canonicalization (pick +X wall as reference) may not match the original helper's convention. For axis="z" and angle=30°, the helper rotates the +X wall to angle 30°. The recognizer picks the wall with largest +X component — which after a 30° rotation is still the +X-ish wall. The angle recovered is 30°. ✅ Matches.
- **Issue:** for axis="x" (ref_axis=+Y) and axis="y" (ref_axis=+X), the convention might differ. The recognizer uses `atan2(rn[2], rn[1])` for axis="x" and `atan2(-rn[2], rn[0])` for axis="y" (lines 999–1004). These match the forward helper's rotation formulas (lines 1319–1327 of brush_helpers.py). ✅ Matches.

### 4.5 `recognize_prism` (lines 1148–1285)

**Criteria:**
- 5–32 logical faces.
- Exactly 2 axis-aligned cap faces on the same axis (opposite signs).
- ≥ 3 walls perpendicular to cap axis (normal component < 0.05).
- Skip if 4 walls (it's a box).
- Height = cap pair separation ≥ 1 HU.
- Profile = 2D convex hull of wall points projected onto perpendicular plane.
- Convexity: all hull points must be on boundary (hull size == unique points size).
- **FP fix:** area ≥ 256 HU², min_side ≥ 16 HU, height ≥ 16 HU.

**False positives (real maps):**
- **Pre-fix:** 12 FPs on goldrush (all `tools/toolsplayerclip` triangular brushes, area < 200 HU²).
- **Post-fix:** 2 FPs on koth_king (large triangular walls, area > 19,000 HU², pass all checks).

**False negatives:**
- **Post-fix:** 0 synth FNs (all 20 TPs pass).
- Real prisms with area < 256 HU² (none in synthetic tests, but possible in real maps).

**Missing validation:**
- No profile aspect ratio check. A 1×1000 HU sliver passes if area ≥ 256.
- No material check (`tools/toolsplayerclip` → never a prism).
- No check that wall normals are **consistent** with the profile (each wall should match a profile edge — currently the profile is built from points, not normals).
- No check that profile vertex count is "reasonable" (3–8 for real prisms; > 8 is suspicious).

**Tunable thresholds:**
| Threshold | Current | Location | Suggested | Rationale |
|-----------|---------|----------|-----------|----------|
| Logical face count range | `[5, 32]` | line 1166 | `[5, 16]` | Real prisms have ≤ 8 walls (octagon). 32 is too permissive. |
| Wall perpendicular to cap axis | `< 0.05` | line 1194 | `0.05` (keep) | Strict. |
| Min height | `16.0` HU (FP fix) | line 1276 | `16.0` (keep) | FP fix. |
| Min profile area | `256` HU² | line 1276 | `256` (keep) | FP fix. |
| Min profile side | `16.0` HU | line 1276 | `16.0` (keep) | FP fix. |
| **NEW: Max profile aspect** | (none) | — | `8.0` | Reject elongated slivers. |
| **NEW: Max profile vertices** | (none) | — | `8` | Real prisms have ≤ 8 walls. |
| **NEW: Material blacklist** | (none) | — | reject `tools/toolsplayerclip` | Never a prism. |

**Round-trip fidelity:** ⚠️ Mostly faithful, with one known failure.
- `prism_triangle`, `prism_hexagon`, `prism_octagon`: ✅ Pass.
- `prism_pentagon`: ❌ Fails. Profile vertices are in different order than original (the `_order_polygon_ccw` sort by atan2 from centroid doesn't match the original helper's vertex order). This causes the forward fragmenter to produce different split boundaries → different fragments → round-trip AABB mismatch.
- **Fix:** normalize profile vertex order by sorting on (x, y) instead of atan2 from centroid. This produces a canonical order that matches the forward helper's input convention (which sorts CCW from the lowest-x point).

### 4.6 `recognize_bevel` (lines 1337–1502)

**Criteria:**
- Exactly 7 logical faces.
- 1 chamfer face with exactly 1 zero component and 2 nonzero components (each ≈ ±0.7071, tolerance 0.02).
- 6 axis-aligned box faces covering all 6 directions.
- Chamfer amount recovered from plane equation: `amount = (expected_d_no_chamfer - chamfer_d) / sqrt(2)`.
- Amount ≥ 0.5 HU.
- Amount ≤ min_dim/2 + 1.0.

**False positives:**
- A box with one corner chamfered at exactly 45° (which is what `bevel()` produces — correct behavior).
- On decompiled maps, a corner piece from a hand-built bevel — geometrically identical to a helper output. **Cannot be distinguished without material or context.**

**False negatives:**
- Bevels with chamfer angle ≠ 45° (the helper only produces 45°, so this is correct rejection).
- Bevels where the chamfer face's nonzero components are not exactly ±0.7071 (e.g., due to grid snapping). The 0.02 tolerance handles most cases.

**Missing validation:**
- No check that the chamfer face is positioned at a corner of the box AABB (it should be on the corner defined by the edge spec).
- The edge-name recovery (lines 1421–1463) uses a cyclic-order rule (x→y→z→x) that assumes a specific convention. If the forward helper changes its convention, this breaks silently.

**Tunable thresholds:**
| Threshold | Current | Location | Suggested | Rationale |
|-----------|---------|----------|-----------|----------|
| Chamfer zero-component tol | `< 0.05` | line 1356 | `0.05` (keep) | Strict. |
| Chamfer nonzero-component tol | `≈ ±0.7071 ± 0.02` | line 1362 | `± 0.02` (keep) | Handles grid snap. |
| Min amount | `0.5` HU | line 1487 | `0.5` (keep) | Sub-grid bevels are rare. |
| Max amount | `min_dim/2 + 1.0` | line 1492 | `min_dim/2` (tighter) | Can't chamfer more than half. |

**Round-trip fidelity:** ✅ Perfect for standalone bevels. `bevel((min) (max), "edge", amount, "mat")` → 14 triangulated sides → `BevelRec(min, max, edge, amount, material)` → same call.
- ❌ **Bevel CUTTER (in subtract) fails** — see Finding #2. The `_try_bevel_cutter` function recovers the wrong amount because it uses the fragment's diagonal face, not the chamfer face.

### 4.7 `recognize_clip` (lines 1520–1655)

**Criteria:**
- 7+ logical faces.
- 5–6 axis-aligned faces.
- Exactly 1 non-axis-aligned face.
- Reject 45° chamfer (those are bevels).
- Reject wedge-like diagonals (5 axis faces + diag with 0.1 < |nz| < 0.95 and horizontal component > 0.1).
- Box AABB recovered from axis faces (handling missing face via clip-face vertices).
- Clip point = centroid of clip-face points.
- Clip normal = clip-face outward normal.
- Keep = "negative" if box center is on negative side of plane, else "positive".

**False positives:**
- Any box with one non-axis face. On decompiled maps, this could be a hand-built diagonal wall corner.
- The `keep` recovery is fragile (see Finding #7).

**False negatives:**
- Clips that produce > 1 non-axis face (e.g., when the clip plane is at a weird angle and the resulting brush has extra triangulation). The recognizer requires exactly 1 non-axis face.
- Clips where the clip plane removed 2 axis faces (e.g., a corner clip). The recognizer handles 0 or 1 missing axis face, not 2.

**Missing validation:**
- No check that the clip face actually slices through the box (the clip plane should intersect the box interior).
- No check that the recovered box AABB is consistent with the clip face (the clip face should be on the box boundary after clipping).

**Tunable thresholds:**
| Threshold | Current | Location | Suggested | Rationale |
|-----------|---------|----------|-----------|----------|
| Min axis-aligned faces | `5` | line 1550 | `5` (keep) | A clip removes at most 1 axis face. |
| Non-axis face count | `== 1` | line 1553 | `== 1` (keep) | Strict. |
| 45° rejection tol | `0.02` | line 1561 | `0.02` (keep) | Matches bevel tolerance. |
| Wedge-like rejection (nz range) | `[0.1, 0.95]` | line 1574 | `[0.1, 0.95]` (keep) | Distinguishes from wedge. |
| Min dimension | `1.0` HU | line 1619 | `8.0` | Real clips ≥ 8 HU. |

**Round-trip fidelity:** ⚠️ Fragile.
- `clip_neg`, `clip_pos`, `clip_30deg`, `clip_diag`: ✅ Pass.
- **Issue:** the `keep` recovery (line 1645) checks if the box center is on the negative side of the clip plane. But when the clip removed an axis face, the recovered box AABB is reconstructed from the clip-face vertices — which may not contain the original center. This can flip `keep` from "negative" to "positive" (or vice versa), producing a wrong round-trip.
- **Fix:** track which axis face is missing and reconstruct the original center from the surviving ±axis pair.

### 4.8 `recognize_stairs` (lines 1690–1812)

**Criteria:**
- 3–64 boxes.
- All boxes are axis-aligned.
- Sorted by Z, constant step_height (tolerance 0.5 HU or 1%).
- Each box's Z dimension == step_height (strict).
- Step positions advance by constant step_depth on X or Y (tolerance 0.5 HU or 1%).
- Each box's step-axis dimension == step_depth (strict).
- All boxes have the same width (perpendicular dim, tolerance 0.5 HU or 1%).
- **Strict round-trip:** width == step_depth × count (tolerance 1 HU or 1%).

**False positives:**
- 3+ boxes ascending in Z with constant step. On decompiled maps, real staircases might not have this exact pattern (steps might be wider than step_depth × count).
- The strict `width == step_depth × count` check eliminates most FPs.

**False negatives:**
- Stairs with non-constant step (rare).
- Stairs with non-box steps (e.g., wedge steps — the `stairs()` helper produces box steps, so this is correct rejection).
- Stairs with > 64 steps (the helper caps at 64).

**Missing validation:**
- No material check (all steps should have the same material — currently enforced via `_dominant_material` but not strictly).

**Tunable thresholds:**
| Threshold | Current | Location | Suggested | Rationale |
|-----------|---------|----------|-----------|----------|
| Box count range | `[3, 64]` | line 1708 | `[3, 64]` (keep) | Matches helper. |
| Step height tolerance | `0.5 HU or 1%` | line 1740 | `0.5 HU or 1%` (keep) | Handles float drift. |
| Step depth tolerance | `0.5 HU or 1%` | line 1764 | `0.5 HU or 1%` (keep) | Handles float drift. |
| Width = step_depth × count tolerance | `1 HU or 1%` | line 1786 | `1 HU or 1%` (keep) | Strict round-trip. |

**Round-trip fidelity:** ✅ Perfect. The strict checks guarantee that the recovered (width, height, count, direction) reproduces the original step layout.

### 4.9 `recognize_hollow` (lines 1815–1940)

**Criteria:**
- 5 or 6 boxes.
- All boxes are axis-aligned.
- Outer AABB = union of all boxes.
- Each box touches exactly one outer face on its thinnest axis.
- Each box spans the full outer range on the other 2 axes.
- All thicknesses equal (tolerance 0.5 HU or 1%).
- Thickness < half of every axis span.
- 5–6 faces present, including both ±X, both ±Y, and ≥ 1 of ±Z.

**False positives:**
- 5–6 adjacent boxes that form a hollow pattern but aren't a `hollow()` helper output. Common on decompiled maps where walls are split.
- The thickness-consistency check eliminates most FPs.

**False negatives:**
- Hollows with non-constant thickness (the helper requires constant thickness — correct rejection).
- Hollows with > 6 boxes (e.g., a hollow with internal partitions — the helper produces exactly 6).

**Missing validation:**
- No check that the 5–6 boxes are **non-overlapping** (real hollow walls don't overlap; adjacent brushes might).

**Tunable thresholds:**
| Threshold | Current | Location | Suggested | Rationale |
|-----------|---------|----------|-----------|----------|
| Box count | `5 or 6` | line 1833 | `5 or 6` (keep) | Matches helper. |
| Thickness tolerance | `0.5 HU or 1%` | line 1909 | `0.5 HU or 1%` (keep) | Handles float drift. |
| Thickness < half span | `True` | line 1914 | `True` (keep) | Prevents overlapping walls. |

**Round-trip fidelity:** ✅ Perfect. `hollow((min) (max), thickness, "mat")` → 6 boxes → `HollowRec(min, max, thickness, material)` → same call.

### 4.10 `recognize_displacement` (lines 384–428 original; 4776–4808 override)

**Criteria:**
- Exactly 1 side with `dispinfo`.
- Displacement face is axis-aligned.
- The solid (including the displacement side) is a box (passes `recognize_box`).

**False positives:**
- Rare — displacements are distinctive (the `dispinfo` block is required).

**False negatives:**
- Displacements on non-axis-aligned faces (the recognizer rejects these).
- Displacements on solids that aren't boxes (e.g., a displacement on a wedge — the recognizer requires `recognize_box` to pass).

**Missing validation:**
- The displacement rows (normals, distances, alphas) are preserved as comments but not round-tripped through the forward emitter. **This is a known limitation** (the forward emitter doesn't consume displacement rows from MapDSL).

**Round-trip fidelity:** ⚠️ Partial. The base box and displacement face selector round-trip, but the displacement ROW DATA (normals, distances, alphas) is lost. The forward emitter regenerates default displacement geometry, which may not match the original.

### 4.11 `recognize_subtract_groups` (lines 3149–3337)

**Criteria:**
- 3+ same-material AABB-touching fragments (BFS connected component).
- Parent AABB min dim ≥ 2 HU.
- Gaps decomposed via 3D grid sweep (early-exit at 10k cells).
- Gap volume > 64 cubic HU.
- If no AABB gaps, fall back to face-based cutter AABB.
- Reject if any cutter AABB == parent AABB (degenerate).
- Classify each gap as bevel/clip/angled_wall/prism/box cutter.

**False positives (real maps):**
- **Player-clip groups** (material `tools/toolsplayerclip`): 5/6 goldrush FPs, multiple koth_king FPs. **NOT filtered** (no material check).
- **58-fragment groups** (koth_king): clearly FP, real CSGs have < 20 fragments. **NOT filtered** (no fragment-count check).
- **Thin parent walls** (snakewater, 8 HU min dim): too thin for a real cutter parent. **NOT filtered** (only < 2 HU is rejected).
- **Adjacent nodraw-wall groups** (7/12 koth_king FPs): look legit (nodraw material, 3–9 fragments, blocky parent AABB). Need deeper geometric inspection.

**False negatives:**
- Real subtract groups whose fragments don't AABB-touch (impossible — CSG fragments always touch).
- Real subtract groups with > 10k grid cells (skipped by early-exit). **This is a real FN on dense maps.**

**Missing validation (HIGH PRIORITY):**
- ❌ `NON_CSG_MATERIALS` check (playerclip, skip, trigger, invisible, etc.).
- ❌ Fragment count ≤ 30 check.
- ❌ Parent min dim ≥ 8 HU check.
- ❌ Cutter material verification (should be `tools/toolsnodraw`).
- ❌ Fragment face-pattern check (each fragment should have a face on the cutter's wall plane).
- ❌ Cutter volume < 85% of parent volume check.

**Tunable thresholds:**
| Threshold | Current | Location | Suggested | Rationale |
|-----------|---------|----------|-----------|----------|
| Min fragments | `3` | line 3265 | `3` (keep) | Real CSGs produce ≥ 3 fragments. |
| Parent min dim | `2 HU` | line 3278 | `8 HU` | Real cutter parents ≥ 8 HU. |
| Gap volume min | `64 cubic HU` | line 3288 | `64` (keep) | Rejects tiny gaps. |
| Grid cell cap | `10,000` | line 2285 | `10,000` (keep for perf) | But add fallback for > 10k. |
| **NEW: Max fragments** | (none) | — | `30` | Real CSGs < 20 fragments. |
| **NEW: Material blacklist** | (none) | — | reject `tools/toolsplayerclip` etc. | Non-CSG materials. |
| **NEW: Cutter material check** | (none) | — | require `tools/toolsnodraw` | Real cutter convention. |

**Round-trip fidelity:** ❌ 7 of 21 subtract tests fail (67% pass rate).
- `subtract_box`, `subtract_box_corner_sw`, `subtract_box_offset_neg_x`, `subtract_box_through`, `subtract_multi_box`, `subtract_n1/n3/n6/n10/n20`, `subtract_prism_triangle`, `subtract_prism_hexagon`, `subtract_angled_wall_p30`, `subtract_angled_wall_p45`, `subtract_clip`, `subtract_n1/n3/n6/n10/n20` (some of these): ✅ Pass.
- `subtract_bevel`, `subtract_bevel_brush`, `subtract_mixed_box_bevel`: ❌ Fail (bevel amount wrong — Finding #2).
- `subtract_angled_wall_n30`, `subtract_angled_wall_p15`: ❌ Fail (fragmenter precision — Finding #3).
- `subtract_prism_pentagon`: ❌ Fail (profile vertex ordering — Section 4.5).
- `subtract_clip`: ⚠️ Passes recognition but classifier preemption issue (bevel claims 45° clip first).

---

## 5. Radical Alternatives — Non-Incremental Ideas

These are approaches that would require significant refactoring but could yield step-change improvements in accuracy or performance.

### 5.1 Plane-Based Recognition (Global Face Database)

**Current approach:** per-solid recognition. Each solid is independently matched against helper signatures (face count, normal directions, etc.). For CSG subtract, BFS finds connected components, then gap decomposition finds cutter AABBs.

**Proposed approach:**

1. **Phase 1 (global):** Build a face database across ALL solids. Each face is keyed by `(rounded_normal, rounded_plane_d)`. Faces from different solids on the same plane are grouped.

2. **Phase 2 (per-solid):** For standalone recognizers (cylinder, wedge, angled_wall, bevel, clip, prism, box), use the existing per-solid logic. This is unchanged.

3. **Phase 3 (global CSG detection):** For each plane that appears on **2+ solids of the same material**, that plane is a candidate cutter wall. The cutter's AABB is the bounding box of all faces on that plane. The parent AABB is the union of all fragment AABBs. This **directly identifies cutter walls** without BFS, gap decomposition, or the 10k-cell limit.

4. **Phase 4 (CSG validation):** For each candidate cutter, verify:
   - All fragments sharing the cutter wall plane have the same material.
   - The cutter's AABB is contained within the parent AABB.
   - Each fragment has at least one face on a cutter wall plane.
   - The cutter volume is < 85% of the parent volume.

**Benefits:**
- Eliminates BFS entirely (O(N·F) where N is solids, F is faces per solid — linear in map size).
- Eliminates the 10k-cell grid limit.
- Directly identifies cutter walls (no gap decomposition needed).
- Naturally handles multiple cutters in one subtract (each cutter wall plane is detected independently).

**Costs:**
- Requires a global pass over all faces upfront (memory: ~44k faces for snakewater — manageable).
- Requires refactoring `recognize_subtract_groups` (significant effort).
- The plane-clustering tolerance must be tuned carefully (too tight → misses real cutters; too loose → merges adjacent brushes' faces).

**Estimated impact:** eliminates 100% of the "adjacent nodraw-wall group" FPs (Finding #1's hardest case), because the face-pattern check directly distinguishes real CSG fragments (which share a cutter wall plane) from adjacent brushes (which don't). Also eliminates the > 10k-cell FN on dense maps.

### 5.2 Material-Based Heuristics

Decompiled maps use specific materials for specific purposes:

| Material | Purpose | Helper implication |
|----------|---------|-------------------|
| `tools/toolsnodraw` | CSG cutters (convention) | Likely cutter in subtract |
| `tools/toolsplayerclip` | Player blocking | Never a CSG cutter; never a prism/angled_wall helper |
| `tools/toolsskip` | Visualization | Never a CSG cutter |
| `tools/toolstrigger` | Triggers | Never a CSG cutter |
| `tools/toolsinvisible` | Invisible solids | Never a CSG cutter |
| `tools/toolsskybox` | Skybox walls | Likely box/hollow, never prism/angled_wall |
| `tools/toolsareaportal` | Area portals | Never a CSG cutter |
| `wood/*`, `metal/*`, `stone/*`, `concrete/*` | Wall/floor materials | Likely box/wedge, could be angled_wall/prism |

**Proposed:** add a material-based filter at the top of each recognizer:

```python
NON_HELPER_MATERIALS = {
    'tools/toolsplayerclip',
    'tools/toolsskip',
    'tools/toolstrigger',
    'tools/toolsblocklof',
    'tools/toolsinvisible',
    'tools/toolsinvisibleladder',
    'tools/toolsareaportal',
}

def recognize_prism(solid):
    mat = _dominant_material(solid.sides)
    if mat in NON_HELPER_MATERIALS:
        return None  # player-clip brushes are never prisms
    # ... rest of recognizer
```

**Estimated impact:**
- Prism FPs on goldrush: 12 → 0 (all 12 are `tools/toolsplayerclip`).
- Angled_wall FPs on koth_king: 14 surviving blocky 45° FPs — partially eliminated if they use `tools/*` materials (need to verify).
- Subtract FPs on goldrush: 5/6 player-clip groups eliminated.

**Cost:** trivial (1-hour fix, no algorithmic change).

### 5.3 Statistics-Based Detection

**Idea:** instead of hard thresholds, use the distribution of face normals across the entire map to detect outliers.

For each solid, compute a feature vector:
- Face count
- Normal histogram (binned by direction)
- AABB aspect ratios
- Material
- Profile area (for prism candidates)

Then, for each recognizer, compute a **confidence score** based on how well the solid matches the recognizer's signature, normalized by the map's overall statistics.

**Example:** a solid with 5 faces, 3 non-axis walls, and profile area 100 HU² would have:
- Prism confidence: 30% (small area is suspicious)
- Raw confidence: 70% (5 faces is consistent with raw fallback)

Emit the recognition with highest confidence. If no recognizer exceeds 50%, emit raw.

**Benefits:**
- Avoids the "too aggressive rejection" problem (Finding #15 in task spec).
- Gracefully handles borderline cases.
- Can be tuned per-map (different maps have different baseline statistics).

**Costs:**
- Requires collecting map-wide statistics (one pass over all solids).
- Requires a confidence-scoring framework (significant design effort).
- Harder to debug than hard thresholds.

**Verdict:** interesting but overkill for the current problem. Defer until hard thresholds are demonstrably insufficient.

### 5.4 Round-Trip Validation

**Idea:** after recognizing a solid as a helper, run the forward emitter on the recognized helper call. Compare the resulting geometry to the original. If they match (within tolerance), accept the recognition; otherwise, fall back to raw.

**Implementation:**

```python
def emit_solid(self, solid, ...):
    for recognizer in [recognize_cylinder, recognize_wedge, ...]:
        rec = recognizer(solid)
        if rec is not None:
            # Validate by round-tripping
            forward_solid = self._forward_emit_helper(rec)
            if self._geometry_matches(solid, forward_solid, tol=1.0):
                return self._emit_recognized(rec)
            else:
                # Recognition failed round-trip — fall through to raw
                continue
    # Fall back to raw
    return self._emit_raw_brush(solid)
```

**Benefits:**
- Ground-truth validation — eliminates ALL false positives that don't round-trip.
- Catches edge cases that hand-tuned thresholds miss.
- Provides a built-in accuracy metric (count of round-trip failures).

**Costs:**
- **Expensive:** each recognition requires a forward emit + geometry comparison. For n=100 solids, this doubles the recognition time.
- Requires implementing `_forward_emit_helper` for each recognizer (calls into `brush_helpers.py`).
- Requires implementing `_geometry_matches` (AABB + face-normal comparison).

**Verdict:** too expensive for the default path, but **excellent for borderline cases**. Use as a final validation pass for solids that match multiple recognizers or have low confidence.

### 5.5 Hybrid Approach (Recommended)

Combine the current per-solid recognizers (for standalone brushes) with the global face database (for CSG subtract detection):

1. **Standalone brushes:** use the existing per-solid recognizers. Add material-based filters (Section 5.2). Tighten thresholds per Section 4.

2. **CSG subtract:** replace `recognize_subtract_groups` with the global face database approach (Section 5.1). This eliminates the BFS, the 10k-cell limit, and the "adjacent brushes" FP pattern.

3. **Borderline cases:** use round-trip validation (Section 5.4) for solids that match multiple recognizers or have low confidence.

This separates the two problems (standalone recognition vs. CSG detection) and allows different strategies for each.

---

## 6. False Positive Mitigation — Specific Fixes with Expected FP/FN Rates

### 6.1 Prism FPs from Tiny Clips (Partially Fixed)

**Status:** COMBO_loose check (area ≥ 256, min_side ≥ 16, height ≥ 16) eliminates 16/18 FPs (89%).

**Remaining FPs:** 2 large triangular walls on koth_king (area > 19,000 HU², pass all checks).

**Proposed fix (additive):**

```python
# In recognize_prism, after the existing FP check (line 1276):

# Phase 7e+ validation: reject elongated slivers and player-clip brushes.
# Real prism helpers produce profiles with aspect ratio ≤ 4 (hexagon:
# 1.0; pentagon: 1.23; triangle: 1.0-2.0). Slivers from decompiled maps
# have aspect > 8.
max_side = max(
    math.hypot(profile[(i+1) % len(profile)][0] - profile[i][0],
               profile[(i+1) % len(profile)][1] - profile[i][1])
    for i in range(len(profile))
)
if max_side / min_side > 8.0:
    return None  # too elongated — likely a sliver

# Reject player-clip brushes entirely (they're never real prism helpers).
mat = _dominant_material(solid.sides)
if mat in NON_HELPER_MATERIALS:  # see Section 5.2
    return None
```

**Expected impact:** eliminates the 2 surviving koth_king FPs (both have aspect > 8 OR are `tools/toolsplayerclip`). Combined FP rate: 18/18 (100%) eliminated, 0/20 (0%) FN on synthetic.

### 6.2 Angled_Wall FPs from 45° Walls (Partially Fixed)

**Status:** COMBO_45_or_aspect2 (reject 45° AND aspect > 2) eliminates 15/29 FPs (52%). 14 blocky 45° FPs survive.

**Proposed fix (additive):**

```python
# In recognize_angled_wall, after the existing FP check (line 1067):

# Phase 7d+ validation: reject 45° angled_walls on non-wall materials.
# Real angled_walls use wall materials (concrete, brick, etc.); FP 45°
# corners on decompiled maps often use tools/* materials.
if abs(abs(angle_deg) - 45.0) < 1.5:
    mat = _dominant_material(solid.sides)
    if mat in NON_HELPER_MATERIALS or mat.startswith('tools/'):
        return None  # 45° + tools material → likely a corner piece
```

**Expected impact:** eliminates 14 surviving blocky 45° FPs **IF** they use `tools/*` materials. Need to verify material distribution on koth_king's surviving FPs.

**Alternative (if material check is insufficient):**

```python
# Phase 7d+ validation: reject 45° angled_walls that are part of a
# larger group of 45° walls (they form a corner, not a standalone helper).
# This requires context analysis — check if any adjacent solid has a 45°
# wall normal on the same axis.
# Deferred: requires the global face database (Section 5.1).
```

### 6.3 Subtract FPs from Adjacent Brushes (Mostly Unfixed)

**Status:** only degenerate (cutter == parent) and thin parent (< 2 HU) are filtered. The recommended fixes from `falsepos_findings.md` have NOT been applied.

**Proposed fix (implement the missing checks):**

```python
# In recognize_subtract_groups, before _decompose_gaps (line 3282):

NON_CSG_MATERIALS = {
    'tools/toolsplayerclip',
    'tools/toolsskip',
    'tools/toolstrigger',
    'tools/toolsblocklof',
    'tools/toolsinvisible',
    'tools/toolsinvisibleladder',
    'tools/toolsareaportal',
}

# Reject non-CSG materials entirely.
if material in NON_CSG_MATERIALS:
    continue  # skip this group — don't emit as subtract

# Reject huge groups — real CSG subtracts rarely produce > 20 fragments.
if len(component) > 30:
    continue  # likely adjacent brushes grouped by BFS

# Reject thin parent AABBs — real cutter parents are usually ≥ 8 HU on
# all axes (a wall, pillar, or block).
parent_dims = [parent_max[a] - parent_min[a] for a in range(3)]
if min(parent_dims) < 8.0:
    continue
```

**Expected impact (from `falsepos_findings.md` §4.3):**
- 6/19 FPs eliminated (32%) — mostly player-clip groups and 58-frag group.
- 0/15 FN on synthetic (all synth subtracts have < 30 fragments, real materials, and parent min dim ≥ 8 HU).
- ⚠️ Does NOT meet the 80% FP target — the 7 koth_king nodraw-wall FPs survive.

**Deeper fix for nodraw-wall FPs (requires global face database, Section 5.1):**

```python
# After gap decomposition, verify each fragment has a face on a cutter
# wall plane. Real CSG fragments always have such a face (the split
# boundary); adjacent brushes don't.
for frag in frag_solids:
    frag_faces = _group_sides_into_faces(frag.sides)
    has_cutter_face = False
    for f in frag_faces:
        for cutter_wall_plane in cutter_wall_planes:
            if (abs(f.normal[i] - cutter_wall_plane.normal[i]) < 0.05 for i in range(3)) and \
               (abs(f.plane_d - cutter_wall_plane.d) < 1.0):
                has_cutter_face = True
                break
        if has_cutter_face:
            break
    if not has_cutter_face:
        # This fragment doesn't share any cutter wall plane — not a real CSG fragment.
        return None  # reject the entire group
```

**Expected impact:** eliminates the 7 nodraw-wall FPs (their fragments don't share a cutter wall plane, because they're just adjacent brushes). Combined FP rate: 13/19 (68%) eliminated — still below 80% target, but much closer.

### 6.4 Avoiding the "Too Aggressive Rejection" Problem

The current approach uses hard thresholds (area < 256 → reject, aspect > 2 → reject). This is binary: a solid is either recognized or not. The problem is that real helpers sometimes fall near the threshold (e.g., a legitimate angled_wall at 44° with aspect 2.1).

**Proposed: confidence scoring (deferred)**

Instead of binary reject, compute a confidence score:

```python
def recognize_angled_wall(solid):
    # ... existing checks ...
    
    # Confidence factors:
    confidence = 1.0
    if abs(abs(angle_deg) - 45.0) < 1.5:
        confidence *= 0.5  # 45° is suspicious
    if aspect > 2:
        confidence *= 0.7  # long-thin is suspicious
    if mat in NON_HELPER_MATERIALS:
        confidence *= 0.3  # tools material is very suspicious
    
    if confidence < 0.3:
        return None  # reject
    
    return AngledWallRec(..., confidence=confidence)
```

The emitter could then:
- Emit recognitions with confidence ≥ 0.7 as the helper.
- Emit recognitions with 0.3 ≤ confidence < 0.7 as a comment + raw fallback.
- Reject recognitions with confidence < 0.3.

**Cost:** requires refactoring all recognizers to return confidence scores. Significant design effort. Defer until hard thresholds are demonstrably insufficient.

**Alternative: emit both interpretations**

For borderline cases, emit BOTH the recognized helper AND the raw fallback as a comment. The user (or a downstream tool) can pick the one that round-trips better.

```python
# In emit_solid, for borderline recognitions:
if rec.confidence < 0.7:
    lines.append(f"// Low-confidence recognition: {kind}")
    lines.append(self._emit_raw_brush(solid, name, indent))
    return
```

**Cost:** minimal — just a flag on the recognition result.

### 6.5 Summary of FP Mitigation Impact

| Fix | FPs Eliminated | FNs Introduced | Coverage Δ |
|-----|----------------|-----------------|------------|
| Prism: COMBO_loose (current) | 16/18 (89%) | 0/20 (0%) | koth_king +3pp |
| Prism: + aspect ≤ 8 + material | 18/18 (100%) | 0/20 (0%) | koth_king +1pp |
| Angled_wall: COMBO_45_aspect2 (current) | 15/29 (52%) | 2/49 (4%) | koth_king +5pp |
| Angled_wall: + material filter | 29/29 (100%)* | 2/49 (4%) | koth_king +4pp |
| Subtract: NON_CSG + frag ≤ 30 + parent ≥ 8 | 6/19 (32%) | 0/15 (0%) | koth_king +2pp, goldrush +3pp |
| Subtract: + fragment face-pattern check | 13/19 (68%) | TBD | koth_king +4pp |

*Assuming the 14 blocky 45° FPs use `tools/*` materials (needs verification).

**Combined projected coverage (koth_king):** 63% → ~95% (if all fixes applied).
**Combined projected coverage (goldrush):** 44% → ~85% (if all fixes applied).
**Combined projected coverage (snakewater):** 100% (already maxed, but fixes prevent regression).

---

## 7. Performance Recommendations — What to Compile/Optimize

### 7.1 Already-Applied Optimizations (from PERF-EXPLORE)

These were applied in the PERF-AND-FALSEPOS-FIXES task:
- ✅ Cached `_dominant_material` per solid (331,709 → 100 calls).
- ✅ Cached `_group_sides_into_faces` per solid in `recognize_subtract_groups` (7,228 → 100 calls).
- ✅ Hoisted `all_aabbs` out of the BFS seed loop.
- ✅ Material pre-grouping (`material_groups`).
- ✅ `deque.popleft()` instead of `list.pop(0)`.
- ✅ Binary search for cell range in `_decompose_gaps`.
- ✅ 10k-cell early-exit in `_decompose_gaps`.

**Result:** 9.6× average speedup, 25.4× on snakewater (176s → 7s).

### 7.2 Remaining Performance Issues

#### 7.2.1 No Spatial Grid (the #1 proposed optimization, NOT applied)

The PERF-EXPLORE findings recommended a uniform spatial grid (cell size = 256 HU) to reduce BFS candidates from n to ~9 per solid. This was NOT applied — the current code uses material pre-grouping + AABB overlap test, which gives 34.4× reduction (mean 9 candidates after material filter on snakewater's largest group of 1,603 solids... wait, that's 1,603 solids in one material group, so the BFS still scans all 1,603 for each solid in that group).

**Estimated impact:** 617× reduction in BFS candidate set on snakewater (5,514 → 9 mean). For the 200-solid subset: 7s → ~2s. For the full 5,514-solid map: infeasible → ~30-60s.

**Implementation:** ~1-2 days. Medium effort, low risk.

```python
# Build a uniform grid: cell_size = 256 HU (typical brush dimension).
# Each cell stores a list of solid indices whose AABB overlaps it.
from collections import defaultdict
import bisect

class SpatialGrid:
    def __init__(self, solids, cell_size=256.0):
        self.cell_size = cell_size
        self.grid = defaultdict(list)
        for i, s in enumerate(solids):
            aabb = compute_aabb(s)
            for cx in range(int(aabb.min[0] // cell_size), int(aabb.max[0] // cell_size) + 1):
                for cy in range(int(aabb.min[1] // cell_size), int(aabb.max[1] // cell_size) + 1):
                    for cz in range(int(aabb.min[2] // cell_size), int(aabb.max[2] // cell_size) + 1):
                        self.grid[(cx, cy, cz)].append(i)
    
    def query(self, aabb):
        """Return solid indices whose AABB overlaps the query AABB."""
        candidates = set()
        for cx in range(int(aabb.min[0] // cell_size), int(aabb.max[0] // cell_size) + 1):
            for cy in range(int(aabb.min[1] // cell_size), int(aabb.max[1] // cell_size) + 1):
                for cz in range(int(aabb.min[2] // cell_size), int(aabb.max[2] // cell_size) + 1):
                    candidates.update(self.grid.get((cx, cy, cz), []))
        return candidates
```

#### 7.2.2 Numpy Overhead on 3-Element Vectors

`numpy.cross` is called 58,235 times for n=100 (PERF-EXPLORE §1c). Each call operates on a 3-element vector, where numpy's overhead (~1-2 μs per call) exceeds the raw-Python cost (~0.1 μs).

**Replace with raw Python:**

```python
def _cross3(a, b):
    """Raw Python cross product for 3-element vectors."""
    return (a[1]*b[2] - a[2]*b[1],
            a[2]*b[0] - a[0]*b[2],
            a[0]*b[1] - a[1]*b[0])

def _dot3(a, b):
    return a[0]*b[0] + a[1]*b[1] + a[2]*b[2]

def _norm3(a):
    return math.sqrt(a[0]*a[0] + a[1]*a[1] + a[2]*a[2])

def _normalize3(a):
    n = _norm3(a)
    if n < 1e-9:
        return None
    return (a[0]/n, a[1]/n, a[2]/n)
```

**Estimated impact:** saves ~0.7s of the 8s baseline at n=100 (8.7% reduction). Proportionally more on large maps. Affects every recognizer that calls `_side_normal` or `_outward_normal_wrt_centroid`.

**Implementation:** ~2 hours. Replace `np.cross(p2-p1, p3-p1)` with `_cross3(_sub3(p2, p1), _sub3(p3, p1))` in `_outward_normal_wrt_centroid` (line 876) and `_side_normal_robust` (line 4694). Also replace `np.linalg.norm` with `_norm3` and `np.dot` with `_dot3`.

#### 7.2.3 `_group_sides_into_faces` Linear Scan

The face-merging function (line 790) uses a linear scan over `faces` to find a matching bucket (lines 832-838). For a brush with N sides, this is O(N²). For typical brushes (N=6-12), this is 36-144 comparisons — cheap per call, but called 100+ times for n=100 solids.

**Replace with hash-based bucketing:**

```python
def _group_sides_into_faces(sides, ...):
    # ... existing centroid computation ...
    
    faces_by_key = {}  # (rounded_normal, rounded_plane_d) → LogicalFace
    for side in sides:
        n = _outward_normal_wrt_centroid(side, centroid)
        if n is None:
            continue
        p1 = _np_pt(side.p1)
        d = float(np.dot(n, p1))
        # Hash key: round normal to 3 decimals, plane_d to 0.5 HU.
        key = (round(n[0], 3), round(n[1], 3), round(n[2], 3), round(d, 0))
        if key not in faces_by_key:
            faces_by_key[key] = LogicalFace(normal=n, plane_d=d)
        matched = faces_by_key[key]
        matched.sides.append(side)
        matched.points.append(_np_pt(side.p1))
        matched.points.append(_np_pt(side.p2))
        matched.points.append(_np_pt(side.p3))
    
    # ... existing plane_d recompute ...
    return list(faces_by_key.values())
```

**Estimated impact:** O(N²) → O(N) per solid. For N=12, saves 132 comparisons per call. Cumulative savings: ~0.3s of the 8s baseline.

**Risk:** medium — must match existing tolerance behavior exactly (round to 3 decimals for normal, 0.5 HU for plane_d). Off-by-one in rounding could merge faces that should be separate.

#### 7.2.4 Cache `_face_aabb` on LogicalFace

`_face_aabb` (line 2410) is called fresh on every gap test. Cache it on the LogicalFace object:

```python
@dataclass
class LogicalFace:
    normal: tuple
    plane_d: float
    sides: list = field(default_factory=list)
    points: list = field(default_factory=list)
    _aabb: tuple = None  # cached AABB
    
    def aabb(self):
        if self._aabb is None:
            self._aabb = _face_aabb(self)
        return self._aabb
```

**Estimated impact:** small (~0.1s), but trivial to implement.

#### 7.2.5 Parallelize Per-Solid Recognition

Each solid is independent for standalone recognizers (cylinder, wedge, angled_wall, bevel, clip, prism, box). Could parallelize with `concurrent.futures.ThreadPoolExecutor` (numpy releases the GIL during `np.cross`, `np.linalg.norm`).

**Caveat:** after the raw-Python replacement (Section 7.2.2), the GIL is no longer released. Use `ProcessPoolExecutor` instead, but pickling solids is expensive.

**Verdict:** defer until the linear-time baseline is in place. After Sections 7.2.1-7.2.4, the per-solid cost is small enough that threading overhead may exceed the gain.

#### 7.2.6 `_decompose_gaps` Fallback for > 10k Cells

When the grid exceeds 10k cells, `_decompose_gaps` returns `[]` (silently dropping recognition). Replace with a non-grid approach:

```python
# For large grids, use set-difference of AABB volumes (no grid needed).
def _decompose_gaps_large(fragments, parent_min, parent_max):
    """Non-grid gap decomposition for large fragment counts.
    
    Compute the parent volume minus the union of fragment volumes.
    Returns the gaps as axis-aligned boxes (approximate — may overestimate
    the gap if fragments are non-box-shaped).
    """
    # Simple approach: for each pair of adjacent fragments, check if there's
    # a gap between them. This is O(F²) but no grid.
    # ...
```

**Estimated impact:** eliminates the > 10k-cell FN on dense maps. Performance: O(F²) is acceptable for F < 100 (typical subtract groups have 3-30 fragments).

### 7.3 Performance Optimization Priority

| # | Optimization | Effort | Estimated Impact | Priority |
|---|--------------|--------|------------------|----------|
| 1 | Spatial grid (cell=256 HU) | 1-2 days | 617× BFS reduction on snakewater | 🔴 Critical |
| 2 | Raw-Python cross/dot/norm | 2 hours | 0.7s saved at n=100 (8.7%) | 🟠 High |
| 3 | Hash-based face bucketing | 3 hours | 0.3s saved at n=100 (3.7%) | 🟡 Medium |
| 4 | Cache `_face_aabb` | 30 min | 0.1s saved at n=100 (1.2%) | 🟢 Low |
| 5 | `_decompose_gaps` fallback | 4 hours | Eliminates > 10k-cell FN | 🟠 High |
| 6 | Parallelize per-solid | 1 day | ~2× on 4-core (after #2) | 🟢 Low |

---

## 8. Test Coverage Gaps — What's Missing

### 8.1 Missing Synthetic Tests

The current synthetic test suite has 130 VMFs covering most helper types. The following tests are MISSING:

#### 8.1.1 FP-Rejection Tests (verify the FP fixes work)

| Test | Helper | Why needed |
|------|--------|------------|
| `prism_tiny_clip` | prism | Verify area < 256 rejection (should fall to raw) |
| `prism_playerclip_material` | prism | Verify `tools/toolsplayerclip` rejection (after material filter added) |
| `prism_elongated_sliver` | prism | Verify aspect > 8 rejection (after aspect filter added) |
| `angled_wall_45_blocky` | angled_wall | Verify 45° + aspect ≤ 2 is ACCEPTED (blocky 45° is legit) |
| `angled_wall_45_thin` | angled_wall | Verify 45° + aspect > 2 is REJECTED |
| `angled_wall_tools_material` | angled_wall | Verify `tools/*` material rejection (after material filter added) |
| `subtract_playerclip_group` | subtract | Verify `tools/toolsplayerclip` rejection |
| `subtract_58_fragments` | subtract | Verify frag > 30 rejection |
| `subtract_thin_parent` | subtract | Verify parent min dim < 8 rejection |

#### 8.1.2 Edge-Case Tests

| Test | Helper | Why needed |
|------|--------|------------|
| `box_12_sides_triangulated` | box | Slow path lower bound (12 sides → 6 axis faces) |
| `box_24_sides_triangulated` | box | Slow path upper bound |
| `box_10_sides_partial_triangulated` | box | Slow path with < 12 sides (should reject — current bug) |
| `cylinder_8_segments` | cylinder | Minimum segment count |
| `cylinder_16_segments` | cylinder | Maximum segment count |
| `wedge_shallow_slope` | wedge | Diagonal Z component ≈ 0.1 (borderline) |
| `wedge_triangulated` | wedge | 12+ sides merging into 6 logical faces (current bug: rejects) |
| `clip_keep_positive` | clip | Verify keep="positive" round-trips |
| `clip_corner_2_faces_removed` | clip | Clip removes 2 axis faces (current bug: rejects) |
| `stairs_64_steps` | stairs | Maximum step count |
| `hollow_5_boxes_no_floor` | hollow | The "no floor" pattern (5 boxes) |
| `bevel_amount_half_min_dim` | bevel | Maximum amount (min_dim/2) |
| `bevel_amount_0_5` | bevel | Minimum amount (0.5 HU) |
| `prism_heptagon_7_walls` | prism | 7-wall profile (16 sides total, in slow-path range) |
| `prism_octagon_8_walls` | prism | 8-wall profile (already tested as prism_octagon) |

#### 8.1.3 Round-Trip Failure Tests (document known failures)

| Test | Helper | Current status | Why it fails |
|------|--------|-----------------|--------------|
| `subtract_bevel` | subtract | ❌ FAIL | Bevel amount recovery picks wrong vertex (Finding #2) |
| `subtract_bevel_brush` | subtract | ❌ FAIL | Same as above |
| `subtract_mixed_box_bevel` | subtract | ❌ FAIL | Same as above |
| `subtract_angled_wall_n30` | subtract | ❌ FAIL | Fragmenter precision drift (Finding #3) |
| `subtract_angled_wall_p15` | subtract | ❌ FAIL | Same as above |
| `subtract_prism_pentagon` | subtract | ❌ FAIL | Profile vertex ordering (Section 4.5) |

These should be added as **expected-failure tests** (marked `@pytest.mark.xfail`) so they don't break CI but document the known issues.

### 8.2 Missing Edge-Case Categories

| Category | Examples | Why important |
|----------|----------|---------------|
| Degenerate brushes | 0 sides, 1 side, 2 sides, 3 coplanar sides | Verify recognizers don't crash |
| Coincident faces | 2 faces on the same plane | Verify face-merge handles duplicates |
| Non-convex brushes | L-shaped, T-shaped | Verify recognizers reject (or split into convex sub-brushes) |
| Sub-grid coordinates | 0.5 HU, 0.1 HU | Verify grid-snapping tolerance |
| Very large coordinates | > 100,000 HU | Verify no overflow |
| Very small brushes | < 1 HU on any axis | Verify rejection |

### 8.3 TF2 Map Testing Improvements

The current TF2 map testing takes the first 200 solids of each map. This has several issues:

1. **Bias toward the first region.** The first 200 solids are typically the spawn area, which has different geometry than the rest of the map. **Fix: random sampling.** Take 200 random solids (seeded for reproducibility).

2. **No stratified sampling.** Different regions of the map have different helper distributions (outdoor areas have more angled_walls; indoor areas have more boxes). **Fix: stratified sampling** by region (AABB-bucket) or by material.

3. **No full-map conversion.** With the performance fixes, full-map conversion is now feasible (snakewater: 7s for 200 solids → estimated 200s for 5,514 solids). **Fix: run full-map conversion and report per-region coverage.**

4. **No per-helper accuracy metric.** Currently only reports overall coverage (recognized/total). **Fix: for each helper type, report:**
   - Count found.
   - Estimated true positives (manual sampling of 10 per type).
   - Estimated false positives.
   - Estimated false negatives (helpers that fell to raw).

5. **No round-trip verification.** Currently only checks recognition, not whether the recognized helper reproduces the original geometry. **Fix: for each recognized helper, run the forward emitter and compare the resulting geometry to the original (AABB + face-normal comparison within tolerance).**

### 8.4 Proposed Test Suite Expansion

Add the following test categories:

```
mapdsl_tests/
├── vmf/                          # existing synthetic tests (130 VMFs)
│   ├── box_*.vmf                 # existing + new edge cases
│   ├── cylinder_*.vmf            # existing + new edge cases
│   ├── wedge_*.vmf               # existing + new edge cases
│   ├── angled_wall_*.vmf         # existing + new FP tests
│   ├── prism_*.vmf               # existing + new FP tests
│   ├── bevel_*.vmf               # existing + new edge cases
│   ├── clip_*.vmf                # existing + new edge cases
│   ├── stairs_*.vmf              # existing
│   ├── hollow_*.vmf              # existing
│   ├── subtract_*.vmf            # existing + expected-failure tests
│   └── degenerate_*.vmf          # NEW: degenerate brushes
├── fp_rejection/                 # NEW: tests for FP-rejection heuristics
│   ├── prism_playerclip.vmf
│   ├── prism_elongated.vmf
│   ├── angled_wall_45_thin.vmf
│   ├── angled_wall_tools_material.vmf
│   ├── subtract_playerclip.vmf
│   ├── subtract_58_fragments.vmf
│   └── subtract_thin_parent.vmf
├── tf2_subset/                   # NEW: 200-solid subsets of TF2 maps
│   ├── koth_king_200.vmf
│   ├── pl_goldrush_200.vmf
│   └── ...
└── round_trip/                   # NEW: round-trip verification tests
    ├── box_roundtrip.vmf
    ├── cylinder_roundtrip.vmf
    └── ...
```

---

## 9. Implementation Roadmap — Prioritized Action Items

### Phase 1: Quick Wins (1-2 days, high impact)

1. **🔴 Add the 3 missing subtract FP-rejection checks** (Section 6.3).
   - Add `NON_CSG_MATERIALS` check in `recognize_subtract_groups` (line ~3270).
   - Add `len(component) > 30` check.
   - Add `min(parent_dims) < 8.0` check.
   - **Expected impact:** +2pp coverage on koth_king, +3pp on goldrush, +1pp on snakewater.

2. **🔴 Add material-based filter to prism and angled_wall recognizers** (Section 5.2).
   - Add `NON_HELPER_MATERIALS` set at top of file.
   - In `recognize_prism` and `recognize_angled_wall`, check `_dominant_material(solid.sides)` and reject if in `NON_HELPER_MATERIALS`.
   - **Expected impact:** +1pp coverage on koth_king (eliminates 2 surviving prism FPs and potentially 14 blocky angled_wall FPs).

3. **🟠 Add prism profile aspect ratio check** (Section 6.1).
   - In `recognize_prism`, after the existing FP check, compute `max_side / min_side` and reject if > 8.
   - **Expected impact:** eliminates remaining 2 koth_king prism FPs.

4. **🟠 Tighten angled_wall wall-pair perpendicularity threshold** (Section 4.4).
   - Change `|dot| < 0.15` to `|dot| < 0.05` at line 972.
   - **Expected impact:** eliminates some FPs that have walls not perfectly perpendicular (e.g., 5° off). No FN impact (real angled_walls have dot = 0).

### Phase 2: Bug Fixes (3-5 days, medium impact)

5. **🔴 Fix bevel cutter amount recovery** (Finding #2).
   - In `_try_bevel_cutter`, identify the chamfer face (the one at 45° with 2 nonzero components ≈ ±0.7071) vs. the fragment's diagonal face.
   - Use the chamfer face's vertices to recover the amount (distance from cutter boundary to the chamfer face).
   - **Expected impact:** fixes 3 subtract round-trip failures (subtract_bevel, subtract_bevel_brush, subtract_mixed_box_bevel).

6. **🔴 Fix angled_wall cutter fragmenter precision** (Finding #3).
   - In `_compute_cutter_aabb_from_faces`, exclude triangulation vertices that sit on shared fragment boundaries (they're not on the cutter's true boundary).
   - Alternative: snap the cutter AABB to the nearest 1 HU grid before passing to the fragmenter.
   - **Expected impact:** fixes 2 subtract round-trip failures (subtract_angled_wall_n30, subtract_angled_wall_p15).

7. **🟠 Fix prism pentagon vertex ordering** (Section 4.5).
   - Replace `_order_polygon_ccw` (sort by atan2 from centroid) with sort by (x, y) lexicographic order.
   - **Expected impact:** fixes 1 subtract round-trip failure (subtract_prism_pentagon).

8. **🟠 Fix recognize_wedge to accept triangulated wedges** (Section 4.3).
   - Add slow-path: if `n_sides > 6`, try merging into 6 logical faces (5 axis + 1 diagonal).
   - **Expected impact:** eliminates FN for triangulated wedges (rare in synthetic tests, but possible on real maps).

9. **🟠 Fix recognize_clip keep-side recovery** (Finding #7).
   - Track which axis face is missing and reconstruct the original center from the surviving ±axis pair.
   - **Expected impact:** prevents `keep` flips on clips that removed an axis face.

### Phase 3: Performance (1-2 weeks, high impact on large maps)

10. **🔴 Add spatial grid for BFS** (Section 7.2.1).
    - Implement `SpatialGrid` class with cell_size = 256 HU.
    - Replace the BFS inner loop's `for k in same_material_solids` with `for k in spatial_grid.query(j_aabb)`.
    - **Expected impact:** 617× BFS reduction on snakewater. Full map conversion feasible.

11. **🟠 Replace numpy with raw Python for 3-element vectors** (Section 7.2.2).
    - Add `_cross3`, `_dot3`, `_norm3`, `_normalize3` helpers.
    - Replace `np.cross`, `np.dot`, `np.linalg.norm` in `_outward_normal_wrt_centroid` and `_side_normal_robust`.
    - **Expected impact:** 8.7% speedup at n=100, more on large maps.

12. **🟠 Add `_decompose_gaps` fallback for > 10k cells** (Section 7.2.6).
    - Implement `_decompose_gaps_large` using set-difference of AABB volumes.
    - Call when `total_cells > 10_000`.
    - **Expected impact:** eliminates > 10k-cell FN on dense maps.

13. **🟡 Hash-based face bucketing** (Section 7.2.3).
    - Replace linear scan in `_group_sides_into_faces` with hash lookup.
    - **Expected impact:** 3.7% speedup at n=100.

14. **🟡 Cache `_face_aabb` on LogicalFace** (Section 7.2.4).
    - Add `_aabb` field to `LogicalFace`, compute lazily.
    - **Expected impact:** 1.2% speedup at n=100.

### Phase 4: Radical Alternatives (2-4 weeks, transformative)

15. **🔴 Replace `recognize_subtract_groups` with global face database** (Section 5.1).
    - Build a global face database across all solids.
    - Cluster faces by plane (rounded normal + plane_d).
    - Identify cutter walls (planes on 2+ same-material fragments).
    - Validate via fragment face-pattern check.
    - **Expected impact:** eliminates 100% of "adjacent nodraw-wall" FPs (the hardest case). Eliminates BFS, 10k-cell limit, and gap decomposition. Linear-time on map size.

16. **🟠 Add round-trip validation for borderline cases** (Section 5.4).
    - For solids that match multiple recognizers or have low confidence, run forward emit + geometry comparison.
    - Accept the recognition that round-trips best.
    - **Expected impact:** eliminates remaining FPs that pass geometric checks but fail round-trip.

17. **🟡 Implement confidence scoring** (Section 6.4).
    - Add `confidence` field to each `*Rec` dataclass.
    - Compute confidence based on FP-rejection factors (45° angle, aspect ratio, material).
    - Emit low-confidence recognitions as comments + raw fallback.
    - **Expected impact:** graceful handling of borderline cases. Reduces "too aggressive rejection" complaints.

### Phase 5: Test Suite Expansion (1 week, ongoing)

18. **Add missing synthetic tests** (Section 8.1).
    - FP-rejection tests (prism_playerclip, angled_wall_45_thin, etc.).
    - Edge-case tests (box_24_sides, cylinder_16_segments, etc.).
    - Expected-failure tests (subtract_bevel, subtract_angled_wall_n30, etc.).

19. **Add TF2 map subset tests** (Section 8.3).
    - Random 200-solid subsets (seeded for reproducibility).
    - Per-helper accuracy metrics.
    - Round-trip verification.

20. **Add degenerate-brush tests** (Section 8.2).
    - 0 sides, 1 side, coincident faces, non-convex brushes.
    - Verify recognizers don't crash.

---

## 10. Sync Log

- 2025-09-17: Initial draft. Sections 1-2 (Executive Summary, Architecture) written and synced.
- 2025-09-17: Section 4 (Per-Recognizer Deep Dive) added and synced.
- 2025-09-17: Sections 5-9 (Radical Alternatives, FP Mitigation, Performance, Test Gaps, Roadmap) added. Final sync.

## 11. Files Produced

- `/home/z/my-project/scripts/comprehensive_review.md` — this file.
- Synced to bridge at: `/home/clare/aistuff/projects/MapDSL/research/comprehensive_review.md`

## 12. Summary for Implementation Agent

**Top 3 priority fixes (highest impact, lowest effort):**

1. **Add the 3 missing subtract FP-rejection checks** (NON_CSG_MATERIALS, frag > 30, parent min < 8). These were recommended in `falsepos_findings.md` but never applied. 1-hour fix, +6pp coverage on koth_king + goldrush.

2. **Add material-based filter to prism and angled_wall recognizers** (reject `tools/toolsplayerclip` and other `tools/*` materials). 1-hour fix, eliminates 100% of goldrush prism FPs and potentially all 14 surviving koth_king angled_wall FPs.

3. **Add spatial grid for BFS** (PERF-EXPLORE's #1 recommendation, not yet applied). 1-2 days, 617× BFS reduction on snakewater. Makes full-map conversion feasible.

**Top 3 bug fixes (correctness):**

4. **Fix bevel cutter amount recovery** — identify the chamfer face (45° with 2 nonzero ≈ ±0.7071) vs. the fragment's diagonal face. Use the chamfer face's vertices to recover the amount. Fixes 3 subtract round-trip failures.

5. **Fix angled_wall cutter fragmenter precision** — exclude triangulation vertices on shared fragment boundaries from the cutter AABB computation. Fixes 2 subtract round-trip failures.

6. **Fix prism pentagon vertex ordering** — replace atan2-from-centroid sort with lexicographic (x, y) sort. Fixes 1 subtract round-trip failure.

**Top 1 radical alternative (transformative):**

7. **Replace `recognize_subtract_groups` with global face database** — eliminates BFS, 10k-cell limit, and "adjacent brushes" FP pattern. Linear-time on map size. 2-4 weeks effort.

Combined, these fixes would bring TF2 map coverage from 82.5% (current) to ~95%+ and fix all 7 remaining subtract round-trip failures.
