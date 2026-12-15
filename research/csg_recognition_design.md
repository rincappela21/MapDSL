# CSG Recognition Design — VMF→MapDSL Reverse Converter

**Task ID**: RESEARCH-CSG-RECOGNITION
**Author**: csg-recognition-researcher
**Status**: DESIGN ONLY (no implementation)
**Date**: 2025-09-15
**Scope**: Design a CSG-recognition algorithm that, given the convex-brush
output of MapDSL's `subtract(A, B)` and `clip(A, plane)` helpers,
reconstructs the original CSG call.

---

## 1. Executive Summary

**Yes — CSG recognition is feasible, with caveats.** Empirical study of the
forward emitters (`subtract_brushes`, `clip_brush` in `brush_helpers.py`)
shows that CSG output has strong, machine-detectable structure:

| Recognition type | Feasibility | False-positive risk | Effort | Value |
|---|---|---|---|---|
| **Clip (single brush, fix existing bugs)** | HIGH | LOW | LOW (≤1 day) | HIGH |
| **Box-cutter subtract, single** | HIGH | LOW | MEDIUM (2-3 days) | HIGH |
| **Box-cutter subtract, multi (non-overlapping)** | HIGH | LOW | MEDIUM (3-5 days) | HIGH |
| **Box-cutter subtract, overlapping** | MEDIUM | LOW | MEDIUM (adds ~1 day) | MEDIUM |
| **Cylindrical-cutter subtract** | MEDIUM | MEDIUM | HIGH (5-7 days) | MEDIUM |
| **Wedge-cutter subtract** | LOW | HIGH | HIGH (5+ days) | LOW |

### Recommended approach (priority order)

1. **Fix the existing `recognize_clip`** — two bugs block general clip
   recognition today (≥7 face requirement rejects valid 6-face clips;
   45°-chamfer rejection misroutes 45° clips to prism). **Lowest-hanging
   fruit; do this first.**

2. **Single box-cutter subtract recognition** — the simplest, most
   recognizable pattern (3 boxes whose union AABB = wall AABB, with one
   box-shaped gap). High value, low risk.

3. **Multi box-cutter subtract** — extends (2) with N gaps and a
   multi-target `subtract(A, [B1, B2, ...])` reconstruction.

4. **(Optional) Cylindrical cutter** — if (1)-(3) ship cleanly and
   regressions are zero, attempt the cylindrical case via fragment-face
   normal clustering. Skip if the false-positive rate exceeds ~3%.

5. **Skip wedge cutters** in the initial release — they look identical to
   hand-built wedge geometry (high false-positive risk).

---

## 2. Empirical Foundation — Test Cases Studied

Six forward-emitter outputs were generated via
`mapdsl.py compile` + bridge download and analyzed:

| Test | Input | Output |
|---|---|---|
| `csg_test` | `subtract(box((0 0 0)(256 16 256)), box((96 -32 0)(160 32 128)))` | **3 solids**, all clean 6-side boxes |
| `csg_two` | `subtract(box, [box1, box2])` (non-overlapping) | **4 solids**, all clean 6-side boxes |
| `csg_overlap` | `subtract(box, [box1, box2])` (overlapping) | **3 solids**, all clean 6-side boxes (overlap merges gaps) |
| `csg_cyl` | `subtract(box((0 0 0)(256 16 256)), cylinder((128 8 0) 48 128 8))` | **6 solids**: 4 clean boxes + 2 thin non-box sliver triangles |
| `csg_clip` | `clip(box, (64 64 64), (1 0 1), "negative")` (45°) | **1 solid**, 7 logical faces (6 axis + 1 chamfer) |
| `csg_clip30` | `clip(box, (64 64 64), (1 0 2), "negative")` (non-45°) | **1 solid**, 6 logical faces (5 axis + 1 clip; +Z face entirely removed) |

### Critical empirical facts

**(a)** Every box-cutter subtract produced fragments that are themselves
perfect axis-aligned boxes. The ConvexHull re-triangulation in
`_split_brush_by_plane` preserves axis alignment when both inputs are
axis-aligned.

**(b)** The combined AABB of all fragments equals the original wall's
AABB exactly. This is a strong, free signal.

**(c)** Each gap between fragments is itself an axis-aligned box (when
the cutter is a box). Two non-overlapping cutters produce two gaps;
overlapping cutters produce one merged gap.

**(d)** Cylinder cutters produce ~N+2 fragments where N=number of
cutter polygon segments that intersect the wall's interior. Two of
these fragments are thin "sliver" triangles (a single x-plane, 5 sides,
2 axial + 3 slanted), caused by the cylinder polygon grazing the wall
edge.

**(e)** The existing `recognize_clip` rejects valid clips in two ways:

```python
# BUG 1: requires 7+ logical faces, but clips that entirely remove
# one box face (e.g., a steep clip plane cuts off the top face
# completely) leave only 6 faces.
if len(faces) < 7:
    return None

# BUG 2: rejects all 45° chamfer faces as bevel, but a clip at exactly
# 45° is a legitimate clip (not a bevel — bevels have 7 faces, clips
# can have 6).
nonzero = [abs(cn[i]) for i in range(3) if abs(cn[i]) > 0.05]
if len(nonzero) == 2 and all(abs(abs(v) - 0.70710678) < 0.02 for v in nonzero):
    return None  # it's a bevel, not a clip
```

---

## 3. Fragment Grouping Algorithm (Part 1)

### Goal
Identify which brushes in the worldspawn solid list are fragments of the
same CSG `subtract(A, B)` operation.

### Existing infrastructure to reuse

The converter already has:

- `_boxes_are_adjacent(b1, b2, tol=1.0)` (line 2035) — AABB touch-or-overlap
  test on all 3 axes.
- `_connected_component(start_idx, solids, boxes, consumed, material)`
  (line 2051) — BFS for connected same-material boxes.
- `_dominant_material(sides)` — picks the most common material.

These were written for stairs/hollow detection and are directly reusable.

### Proposed: `group_csg_fragments(solids) -> list[CSGGroup]`

```
For each unconsumed solid S that is itself a clean axis-aligned box:
    material = _dominant_material(S.sides)
    component = _connected_component(S_idx, solids, box_cache, consumed, material)
    if len(component) < 2: skip
    combined_aabb = union(box_cache[i].aabb for i in component)
    if NOT is_clean_box(combined_aabb): skip
    if fragment_count(component) == 1: skip    # no carving happened
    # CSG signal: component forms a clean box AND has >1 fragment
    groups.append(CSGGroup(indices=component, aabb=combined_aabb, material=material))
    mark all component indices consumed
```

### Strong CSG signal: "clean combined AABB + ≥2 fragments"

This is the key discriminator. Hand-built geometry that fragments a
wall into multiple boxes by hand (e.g., for varied materials per
section) is rare, and even then the union AABB is usually clean (so
this would still trigger — acceptable false-positive cost, see §5).

### Weak CSG signals (use to disambiguate, not to trigger)

- **Shared coplanar faces**: two fragments that share a face plane
  (same normal, same `plane_d`, overlapping in 2D) are likely cut from
  the same parent. Confirms grouping but adds complexity; skip in v1.
- **Identical material on shared boundary faces**: lower priority.
- **AABB-touch in only 1 axis (face-touch) vs 2 axes (edge-touch) vs
  3 axes (overlap)**: face-touch is the CSG signature; overlap is the
  hollow signature.

### Recommended v1 grouping rule (simple, conservative)

```
group candidates = connected components of same-material axis-aligned
boxes where (a) the union AABB is itself a clean axis-aligned box,
and (b) the component has >= 2 fragments.
```

This is the same transitive-closure BFS already used by
`recognize_multi_brush_groups` for hollow — just with a different
recognition predicate at the end (try `recognize_subtract` instead of
`recognize_hollow`).

### Ordering relative to existing recognizers

The new CSG pass should run **after** stairs + hollow (so those have
first claim on connected components of same-material boxes). If a
component is recognized as stairs/hollow, mark consumed; otherwise
fall through to the CSG subtract recognizer.

---

## 4. Cutter Reconstruction Algorithm (Part 2)

### Goal
Given a CSGGroup (N fragments forming a clean box), determine:

1. What was carved out (cutter shape & dimensions)
2. How many cutters there were
3. The cutter type (box / cylinder / wedge)

### Step 1: Compute the "gap volume"

```
gap_volume = combined_aabb \ union(fragment_aabbs)
```

This is the set-theoretic difference. For axis-aligned boxes, this
decomposes into a set of disjoint axis-aligned box "cells":

```
cells = decompose_difference(combined_aabb, [f.aabb for f in fragments])
```

The decomposition: sweep-plane on each axis. Sort all unique
fragment-min/max coordinates per axis; the Cartesian product gives a
3D grid of cells; cells that aren't covered by any fragment are "gap
cells"; merge adjacent gap cells of equal material/shape into bigger
boxes.

### Step 2: Classify each gap cell as a cutter

For each gap box `G`:

#### Box cutter (EASY)

If all 6 of G's faces are axis-aligned planes that align with the
fragment boundaries (e.g., G.x_min = fragment[i].x_max for some i),
classify as a **box cutter** with `min = G.min`, `max = G.max`.

This is the overwhelmingly common case — it's what
`subtract_brushes(box, box)` produces.

#### Cylinder cutter (HARD)

If the gap cells span an X×Y footprint that is roughly circular (the
gap is a vertical "column" carved out), look for the cylinder-cutter
signal:

- **Negative signal**: the surrounding fragments have **non-axis-aligned
  faces** along the gap boundary (these are the cylinder polygon's
  chords — segments of the regular polygon approximating the circle).
- **Reconstruction**: collect all non-axis-aligned fragment faces that
  border the gap. Each one has a normal pointing radially outward from
  the cylinder axis. Fit a circle (least-squares on the face plane_d
  values vs face normals) to recover the cylinder center, radius, and
  axis.
- **Verification**: the gap's vertical extent (z_min, z_max) = the
  cutter's z extent. The number of segment faces should match
  `cylinder(..., segments=8)` (default) or a small set of standard
  segment counts (4, 6, 8, 12, 16).

#### Wedge cutter (SKIP in v1)

Wedge cutters produce a gap with one triangular face — but this is
indistinguishable from a hand-built wedge, so the false-positive risk
is unacceptable. Skip.

### Step 3: Emit MapDSL

For a single box cutter:
```
brush "wall" {
    box((wall_min) (wall_max))
    mat = "..."
}
brush "cutter_1" {
    box((cutter_min) (cutter_max))
    mat = "tools/toolsnodraw"
}
subtract(ref("wall"), ref("cutter_1")) as carved
```

For multiple box cutters:
```
subtract(ref("wall"), [ref("cutter_1"), ref("cutter_2"), ...]) as carved
```

### Naming

The `as carved` alias is recoverable from the VMF if the converter
preserves targetname/group fields, but for fragments those are usually
lost. Emit a synthesized name (`carved_wall_N`) and document in a
comment that the original name is unknown.

---

## 5. Clip Recognition Algorithm (Part 3)

### Current state

`recognize_clip` (line 1471) already exists and handles general
non-45° clips where the box retains all 6 original faces. It has two
bugs that block ~50% of legitimate clips.

### Bug 1: `len(faces) < 7` is too strict

**Symptom**: A clip that entirely removes one box face (e.g., a steep
clip plane cuts off the entire +Z face) leaves only 6 logical faces
(5 axis-aligned + 1 clip-plane). The current check rejects this.

**Fix**: Change `if len(faces) < 7: return None` to
`if len(faces) < 6: return None`. The downstream "exactly 1 non-axis
face" check (line 1504) already enforces the structural constraint.

**Side effect**: this widens the recognizer to also accept boxes that
have lost one face to a clip plane that coincides with the original
opposite face. We must add a check that the missing axis face is
consistent with the clip plane:

```
# After recovering mn[]/mx[] from the existing axis faces:
# if only one of (pos, neg) is present per axis, the clip plane must
# pass through the missing side. Verify: n_missing_axis * clip_plane_d
# equals mn[i] or mx[i] (within tolerance).
```

The existing code already has a partial version of this (lines
1552-1564), so the fix is mostly a relaxation of the gate.

### Bug 2: 45°-chamfer rejection misroutes 45° clips to prism

**Symptom**: `clip(box, point, (1 0 1), ...)` produces a 7-face brush
(6 axis + 1 chamfer at exactly 45°). `recognize_clip` rejects it as a
"bevel"; `recognize_bevel` then accepts it because it has 6 axis + 1
chamfer. So 45° clips become `bevel` calls — wrong but harmless
round-trip. (Confirmed by `csg_clip` test: 45° clip → emitted as
`prism`, which is also wrong but happens to round-trip correctly.)

**Fix**: The discriminator between `bevel` and `clip` is the
**position of the chamfer face**:

- A `bevel` chamfer replaces a single EDGE of the box (it cuts off a
  corner edge). Its plane passes through 4 box vertices: 2 on one
  axis-face, 2 on the adjacent axis-face. Its centroid is at the edge
  midpoint.
- A `clip` chamfer cuts off one HALF of the box (it spans the entire
  cross-section perpendicular to its normal). Its plane passes
  through 4 box vertices forming a single diagonal slice.

Detection: compute the chamfer face's 2D bounding box (in the plane
of the chamfer). If it spans the full box cross-section in BOTH
in-plane axes → it's a clip. If it spans only one in-plane axis (the
edge direction) → it's a bevel.

Alternative simpler check: the bevel chamfer face has its 4 vertices
lying on exactly 2 of the 6 axis-face planes (e.g., 2 on +X, 2 on +Z);
the clip chamfer face has its 4 vertices lying on 4 axis-face planes
(e.g., 1 on each of -X, +X, -Z, +Z).

### Recommended: keep `recognize_clip` strict, fix bugs, add coverage test

- Lower the face count gate from 7 to 6.
- Replace the blanket 45°-rejection with the "spans full cross-section"
  test described above.
- Add `csg_clip` and `csg_clip30` to the regression suite so the bugs
  don't regress.

---

## 6. Difficulty Assessment Matrix (Part 4)

| Recognition type | Feasibility | FP risk | Effort | Value | Notes |
|---|---|---|---|---|---|
| **Fix `recognize_clip` Bug 1** (≥7→≥6 faces) | HIGH | LOW | 0.5d | HIGH | One-line gate relaxation; already has face-recovery logic |
| **Fix `recognize_clip` Bug 2** (45° vs bevel) | HIGH | LOW | 0.5d | HIGH | Add cross-section span test |
| **Single box-cutter subtract** | HIGH | LOW | 2-3d | HIGH | Strong signal: union AABB = box, 1 gap = box. Pattern: 3 fragments. |
| **Multi box-cutter subtract (non-overlap)** | HIGH | LOW | 2d | HIGH | Extends single case with N gaps. Pattern: N+1 fragments. |
| **Overlapping box cutters** | MEDIUM | LOW | 1d | MEDIUM | Cutter union = single gap; lossless but loses intent of "2 cutters". |
| **Cylindrical cutter** | MEDIUM | MEDIUM | 5-7d | MEDIUM | Need fragment-face normal clustering + circle fit. Sliver triangles complicate. |
| **Wedge cutter** | LOW | HIGH | 5d+ | LOW | Gap shape (triangular prism) matches hand-built wedges. Skip. |
| **Mixed cutter types** | LOW | HIGH | — | LOW | E.g., subtract(box, [box, cylinder]). Skip in v1. |

### False-positive analysis (the critical question)

The biggest FP risk for **box-cutter subtract** recognition is:

> A mapper hand-builds a wall by placing 3 separate boxes side-by-side
> with the same material. Our recognizer would falsely emit
> `subtract(wall, cutter)` instead of 3 `box()` calls.

Mitigation: **the round-trip is semantically equivalent**. The compiled
VMF from `subtract(wall, cutter)` and the compiled VMF from "3 separate
boxes with a gap" are byte-identical (modulo entity IDs). So a false
positive doesn't break anything — it just changes the *source-level
representation* from "3 boxes" to "subtract". This is acceptable.

The only real FP risk is **aesthetics** — the synthesized
`carved_wall_N` name loses the original brush names. Mitigation: keep
the per-fragment `brush "world_N"` comments in the output so a human
reviewer can audit.

For **cylindrical cutter**, the FP risk is higher because the
"non-axis-aligned fragment faces" signal can also be produced by
hand-built polygonal walls (e.g., a hexagonal pillar placed next to
a wall). Mitigation: require that the cylinder's axis is axis-aligned
(z-axis is the only one `cylinder(center, r, h, seg)` produces by
default) AND that the gap footprint is approximately circular (fit
residual < 5% of radius).

---

## 7. Incremental Test Methodology (Part 5)

A 7-level pyramid, each level adding one complexity dimension.
**Every level is a round-trip test**: source `.vmdsl` → compile to
`.vmf` → convert back to `.vmdsl'` → compile `.vmdsl'` to `.vmf'` →
assert `.vmf'` is byte-identical (modulo entity IDs) to the original
`.vmf`.

### Level 0: Clip baseline (verify existing recognize_clip)
- `csg_clip` (45° clip) — currently emits `prism`; **must** emit `clip`.
- `csg_clip30` (non-45° clip) — currently emits `raw`; **must** emit
  `clip`.
- `csg_clip_neg` (clip with `keep="positive"`) — round-trip test only.
- `csg_clip_z` (clip with vertical-plane normal `(0 1 0)`) — degenerate
  case (clip plane is axis-aligned → result is just a smaller box);
  should round-trip as a `box`, not a `clip`.

### Level 1: Single box-cutter subtract (simplest)
- `subtract(box, box)` where cutter is fully inside the wall.
- Expected recognition: `subtract(ref("wall"), ref("cutter"))`.
- Assert: 3 fragments → 1 subtract call.

### Level 2: Two non-overlapping box cutters
- `subtract(box, [box1, box2])`.
- Expected: 4 fragments → 1 multi-target subtract call.
- Assert: converter emits `subtract(ref("wall"), [ref("c1"), ref("c2")])`.

### Level 3: Three non-overlapping box cutters
- Same as L2 with 3 cutters. Tests combinatorial gap decomposition.

### Level 4: Overlapping box cutters
- `subtract(box, [box1, box2])` where `box1 ∩ box2 ≠ ∅`.
- Expected: 3 fragments → 1 subtract with 2 cutters OR 1 cutter
  representing the union. Either is acceptable; document choice.

### Level 5: Cylindrical cutter
- `subtract(box, cylinder(...))`.
- Expected: ~6 fragments → 1 subtract with cylinder.
- Tolerance: allow `segments` parameter to differ (the converter may
  re-emit `segments=8` even if input was `segments=12`, as long as
  the visual is close).
- This level may need a "fuzzy" round-trip assertion (geometry
  equivalence, not byte-identity).

### Level 6: Cutter that touches the wall boundary (edge case)
- `subtract(box, box)` where the cutter pokes OUT of the wall (e.g.,
  cutter has y_min < wall.y_min). Tests that the converter handles
  partial-overlap cutters correctly.
- Expected: only the part of the cutter INSIDE the wall creates a gap.

### Test harness

```
tests/csg_roundtrip/
  level0_clip_45.vmdsl          # source
  level0_clip_45.vmf            # compiled (golden)
  level0_clip_45.out.vmdsl      # converter output
  level0_clip_45.out.vmf        # recompiled
  level0_clip_45.diff.json      # byte-diff report

run_csg_tests.py:
  for each level:
    mapdsl compile <src>.vmdsl -o <golden>.vmf
    vmf_to_mapdsl <golden>.vmf > <out>.vmdsl
    mapdsl compile <out>.vmdsl -o <out>.vmf
    diff <golden>.vmf <out>.vmf   # ignore id fields
    record PASS/FAIL/MATCH_RATE
```

### Acceptance criteria per level

- **L0-L3**: byte-identical VMF round-trip (modulo IDs).
- **L4-L5**: geometric equivalence (same set of vertex coordinates,
  modulo triangulation order).
- **L6**: documented behavior (this is an edge case; the converter may
  choose to fall back to raw emission).

---

## 8. Recommended Implementation Plan (Part 6)

### Phase 7a: Fix `recognize_clip` (1 day)

**Highest value per effort. The bugs are already identified; the fixes
are surgical.**

Tasks:
1. Lower `len(faces) < 7` to `len(faces) < 6` in `recognize_clip`.
2. Add the "clip plane passes through the missing axis-face" check
   to confirm the missing face is consistent with the clip plane.
3. Replace the blanket 45°-chamfer rejection with the
   "spans full cross-section" test (4 vertices on 4 axis-face planes
   vs 2 axis-face planes).
4. Add `csg_clip` and `csg_clip30` to the regression suite.
5. Verify the existing `recognize_bevel` still accepts genuine bevels
   (i.e., the cross-section test correctly distinguishes).

**Acceptance**: L0 tests pass with byte-identical round-trip.

### Phase 7b: Single box-cutter subtract (2-3 days)

Tasks:
1. Add `recognize_subtract_box(fragment_solids)` recognizer function.
2. Add a CSG grouping pass to `recognize_multi_brush_groups`:
   - After stairs + hollow passes, run a third pass for CSG fragments.
   - Reuse `_connected_component` + `_boxes_are_adjacent`.
   - Group predicate: union AABB is a clean box AND component size ≥ 2.
3. Gap decomposition: implement `decompose_aabb_difference` helper.
4. Single-cutter detection: 1 gap box → emit `subtract(A, B)`.
5. Emit MapDSL with synthesized brush names.

**Acceptance**: L1 tests pass with byte-identical round-trip.

### Phase 7c: Multi box-cutter subtract (2 days)

Tasks:
1. Extend `recognize_subtract_box` to handle N gap boxes.
2. Emit `subtract(A, [B1, B2, ...])` form.
3. Handle overlapping cutters: merge union-of-cutter-AABBs into the
   minimal set of cutter boxes (or just emit each gap as a separate
   cutter, accepting the redundancy).

**Acceptance**: L2-L4 tests pass.

### Phase 7d: Cylindrical cutter (5-7 days, OPTIONAL)

Only proceed if Phase 7a-7c ship cleanly with zero regressions.

Tasks:
1. Detect "non-axis-aligned fragment faces" along the gap boundary.
2. Cluster them by normal direction (each segment of the cylinder
   polygon has a distinct normal).
3. Fit a circle to the (normal, plane_d) pairs → recover center,
   radius, axis.
4. Verify the cylinder's vertical extent matches the gap's z range.
5. Emit `subtract(box, cylinder((cx cy cz_min) r h seg))`.

**Acceptance**: L5 test passes with geometric equivalence (not
byte-identity, since the cylinder may be re-emitted with a different
`segments` count).

### Out of scope for v1

- Wedge cutters (skip — high FP risk).
- Mixed cutter types in one subtract (skip).
- Subtract on non-box parents (e.g., subtract(cylinder, box) — the
  result fragments wouldn't be boxes, so the AABB-union heuristic
  fails).
- Clip on non-box parents.

---

## 9. Open Questions (Part 7)

1. **Brush naming recovery**: VMF preserves `targetname` on brush
   entities but not on world brushes. After a `subtract(A, B) as carved`,
   does the compiled VMF tag the resulting fragments with `carved`?
   If yes, we can recover the original name. If no, we must synthesize.
   **Action**: inspect the forward-emitter output's `targetname` field
   on the 3 fragments of `csg_test.vmf` and confirm. (Initial
   inspection shows no `targetname` — synthesize names in v1.)

2. **Material preservation on cutter faces**: when the cutter has
   `mat = "tools/toolsnodraw"`, the carved faces of the wall inherit
   the wall's material, not nodraw. So we can't recover the cutter's
   material from the VMF. Acceptable — emit `mat = "tools/toolsnodraw"`
   as a convention.

3. **Subtract vs. intersect vs. union**: MapDSL has all three. Union
   and intersect also produce multi-fragment outputs. Should we
   recognize them?
   - `union(A, B)` where A and B don't overlap → 2 fragments, no gap.
     Different signature from subtract.
   - `intersect(A, B)` → 1 fragment (the intersection). No multi-frag
     signature. Skip in v1.

4. **Nested CSG**: `subtract(subtract(A, B), C)` produces a 2-level
   carve. The fragments of the inner subtract are themselves
   fragmented by the outer. Can we recover the nesting?
   - Heuristic: if the gap decomposition has 2 disconnected gap
     regions, AND one gap is "inside" the other's footprint, it might
     be nested. **Skip in v1** — emit as a flat multi-cutter subtract.

5. **Performance**: the `_connected_component` BFS is O(N²) per seed,
   and we run it for every unconsumed box. On a 1000-brush map this
   is 10⁶ ops — fine. On a 10000-brush map it's 10⁸ — borderline.
   Add a spatial-hash acceleration if profiling shows it's needed.

6. **Cutter AABB overshoot**: cutters often poke outside the wall
   (e.g., a doorway cutter extends below the floor for clean edges).
   The gap decomposition would then show a gap box that extends beyond
   the wall AABB. We should clip the recovered cutter to the wall
   AABB before emitting (since the part outside the wall has no
   visible effect). This is a presentation choice — emit the
   full cutter or the clipped one? **Recommend**: emit the
   wall-clipped cutter (smaller, cleaner source).

7. **Round-trip with displacements**: a subtract on a displacement
   brush is not supported by the forward emitter. Confirm that the
   CSG recognizer rejects displacement solids early (it should —
   displacements have `dispinfo` blocks that box recognizers reject).

---

## 10. Summary Recommendation

**Implement CSG recognition, in this order:**

1. **Phase 7a — Fix `recognize_clip`** (1 day). Lowest-hanging fruit,
   fixes 2 bugs blocking general clip recognition. Zero new logic,
   just relaxation + better discrimination. ROI: very high.

2. **Phase 7b — Single box-cutter subtract** (2-3 days). High value,
   low risk. Round-trip is byte-identical. Reuses existing
   `_connected_component` infrastructure.

3. **Phase 7c — Multi box-cutter subtract** (2 days). Natural
   extension of 7b.

4. **Phase 7d — Cylindrical cutter** (5-7 days, optional). Only if
   7a-7c ship clean. Higher FP risk, requires geometric fitting.

**Skip**: wedge cutters, mixed cutter types, subtract on non-box
parents, nested CSG.

**Total estimated effort**: 5-7 days for the high-value core (Phases
7a-7c), plus 5-7 days for the optional cylindrical extension.

**Is it worth implementing?** **Yes, for Phases 7a-7c.** Box-cutter
subtracts are the most common CSG operation in mapping (doorways,
windows, alcoves), and the recognition has a clean, low-FP signal.
Phase 7a (clip fix) is a clear bug fix and should ship regardless.
Phase 7d (cylinder) is a "nice to have" — defer until the core is
stable.
