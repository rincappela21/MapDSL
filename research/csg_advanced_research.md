# CSG Advanced Recognition Design — VMF→MapDSL Reverse Converter

**Task ID**: RESEARCH-CSG-ADVANCED
**Author**: csg-advanced-researcher
**Status**: DESIGN ONLY (no implementation)
**Date**: 2025-09-15
**Scope**: Design recognition algorithms for the remaining CSG operation
types NOT covered by Phase 7b — non-box cutters (cylinder, prism,
angled_wall), complex cutters (bevel_brush, clip results), nested
CSG, and mixed cutters. Builds on `/home/z/my-project/scripts/csg_recognition_design.md`
(Phase 7a-7d plan).

---

## 1. Executive Summary

**Of the four "advanced" cases studied, three are FEASIBLE via a single
unified algorithm (face-pairing on fragment boundaries). One (nested
CSG) is BLOCKED by a forward-compiler bug.**

| Case | Feasibility | FP risk | Effort | Value | Priority |
|---|---|---|---|---|---|
| **Bevel_brush as cutter** | HIGH | LOW | LOW (2d) | MEDIUM | **P1** |
| **Angled_wall as cutter** | HIGH | MEDIUM | MEDIUM (4d) | MEDIUM | P2 |
| **Prism as cutter** | HIGH | MEDIUM | MEDIUM (3d) | MEDIUM | P3 |
| **Cylinder as cutter** | MEDIUM | MEDIUM | HIGH (6-8d) | MEDIUM | P4 |
| **Nested CSG** | BLOCKED¹ | — | — | LOW | SKIP |
| **Mixed cutters** | LOW | HIGH | HIGH | LOW | SKIP |

¹ Forward compiler silently drops the outer subtract in
`subtract(subtract(A,B),C)`. Recognition is moot until the
forward-compiler bug is fixed. **Use `subtract(A,[B,C,...])` form
instead** — it works correctly and is recognized by Phase 7b.

### Unified approach

The **face-pairing algorithm** described in §2 replaces Phase 7b's
AABB-gap-decomposition with a more general technique that works for
ANY cutter shape:

1. Group fragments (existing Phase 7b logic — same-material face-touching
   connected components forming a clean combined AABB).
2. For each fragment, run the existing `_group_sides_into_faces` to
   get its logical faces (normal + plane_d + points).
3. Find all faces whose normal is **non-axis-aligned** — these are the
   "cutter signature" faces (the cutter's own planes preserved on the
   fragment boundaries).
4. Cluster the non-axis faces by normal direction (within a small
   angular tolerance).
5. Classify the cluster pattern:
   - **0 clusters** → box cutter (Phase 7b AABB-decompose)
   - **1 cluster at exactly 45°** (2 components at ±0.7071) → bevel_brush
   - **1 cluster at arbitrary angle** → prism wall (or single clip)
   - **2-4 clusters at consistent rotation** → angled_wall (rotated box)
   - **N ≥ 4 clusters with normals perpendicular to common axis** → cylinder
   - **Many clusters at random angles** → unknown / raw emission
6. Reconstruct the cutter shape from its boundary faces.
7. Emit appropriate MapDSL (`subtract(A, cutter)` with the right helper).

### Bottom-line recommendation

Implement in this order, deferring cylinder to last:

1. **Phase 7c — bevel_brush cutter** (2 days). Distinctive 45° normal
   makes this the lowest-hanging fruit. Easy FP discriminator (bevel
   chamfer normal has exactly 2 nonzero components at ±0.7071).
2. **Phase 7d — angled_wall cutter** (4 days). Requires rotation-matrix
   fitting but yields a clean rotated-box cutter.
3. **Phase 7e — prism cutter** (3 days). Generalizes 7d to N-sided
   extruded polygon cutters.
4. **Phase 7f — cylinder cutter** (6-8 days, OPTIONAL). Only if 7c-7e
   ship cleanly. Higher FP risk; needs circle fit + segment count
   recovery.
5. **SKIP** nested CSG (forward compiler broken; use multi-cutter form).
6. **SKIP** mixed cutters (high FP risk; users rarely combine cutter
   types in one subtract).

**Total estimated effort for high-value core (Phases 7c-7e): 9 days.
Cylinder extension (7f) optional, additional 6-8 days.**

---

## 2. Face-Pairing Algorithm — The Core Technique

### 2.1 Why face-pairing beats AABB gap decomposition

Phase 7b's `_decompose_gaps` builds a 3D grid from fragment AABB
coordinates and finds empty cells. This works ONLY when:

- All fragments are clean axis-aligned boxes (so their AABBs match
  their actual geometry).
- The cutter is also an axis-aligned box (so the gap is itself an
  axis-aligned cell).

Both assumptions FAIL for non-box cutters:

- Cylinder/angled_wall/bevel cutters produce fragments with non-axis-
  aligned faces — their AABBs OVERSHOOT the actual fragment volume,
  so the gap decomposition produces wrong or empty cells.
- The cutter's own boundary (cylinder surface, rotated walls, chamfer
  face) is NOT an axis-aligned box, so even if the AABB grid found a
  gap, it couldn't represent the cutter shape.

### 2.2 The face-pairing insight

When `subtract_brushes` splits the wall by each cutter plane, the
resulting fragment boundaries include the cutter's planes (each
fragment "outside" the cutter plane inherits that plane as one of its
boundary faces). The forward emitter's `HalfspaceIntersection +
ConvexHull` pipeline re-triangulates but **preserves the plane
equations exactly**.

Therefore: **the cutter's planes are present in the fragment face
set**, as long as we group the (triangulated) sides into logical
faces (which `_group_sides_into_faces` already does — see line 790
of `vmf_to_mapdsl.py`).

### 2.3 Algorithm — `find_internal_faces(fragments) -> list[CutterFace]`

```
INPUT:  list of fragment solids (recognized as belonging to one CSG
        group by the Phase 7b connected-component + clean-AABB test)
OUTPUT: list of CutterFace records: {normal, plane_d, points,
        source_fragment_idx, source_face_idx}

1. For each fragment:
   a. Compute logical faces via _group_sides_into_faces(frag.sides).
   b. For each logical face:
      - Compute outward normal (already done by _group_sides_into_faces
        via _outward_normal_wrt_centroid).
      - Classify as AXIS if _axis_of_normal(normal) is not None,
        else NON_AXIS.
      - Record (fragment_idx, face_idx, normal, plane_d, points, kind).

2. Collect all NON_AXIS faces. These are the "cutter signature"
   candidates. (AXIS faces are either original wall faces or cutter
   cap faces — see §2.4.)

3. Return the list of NON_AXIS faces as CutterFace records.
```

**Complexity**: O(N × F) where N = number of fragments, F = avg faces
per fragment. For a typical wall (5-10 fragments, 6-7 faces each),
this is ~50 faces. Trivial cost.

### 2.4 Cap faces — handling cylinder/angled_wall cap planes

Some cutter types have AXIS-ALIGNED cap faces (e.g., a Z-axis
cylinder has +Z and -Z caps; an angled_wall rotated around Z also
has ±Z caps). These cap planes appear as AXIS faces on the
fragments, indistinguishable from the wall's own ±Z faces.

**Detection**: a cap face is an AXIS face whose `plane_d` is INTERIOR
to the parent wall's AABB. The wall's own ±Z faces are at the wall's
min/max Z; the cutter's cap faces are at interior Z values.

```
parent_min, parent_max = combined AABB of all fragments
for axis_face in axis_faces:
    d = axis_face.plane_d
    axis_idx = _axis_of_normal(axis_face.normal)[0] nonzero index
    if parent_min[axis_idx] + tol < d < parent_max[axis_idx] - tol:
        # This axis face is at an interior coordinate → cutter cap
        cap_faces.append(axis_face)
    else:
        wall_faces.append(axis_face)  # original wall boundary
```

For the cylinder cutter test (`/tmp/csg_cyl.vmf`), this would find
no cap faces (the cylinder Z range = wall Z range, so cylinder caps
coincide with wall caps). For a cutter that's only PART of the wall's
Z range (e.g., a doorway cutter Z=0-128 in a wall Z=0-256), the
cutter's +Z cap face would be at Z=128, which is interior.

### 2.5 Coplanar pairing — finding "internal" axis faces

For the box-cutter case, Phase 7b finds cutter boxes by AABB difference.
With face-pairing, we can ALSO detect them by finding **pairs of
fragment axis faces that are coplanar with opposite normals** — these
are the "internal" axis faces created when one fragment was split off
from another by a cutter plane.

```
# Group axis faces by (axis_idx, plane_d_abs)
groups = defaultdict(list)
for axis_face in axis_faces:
    ax = _axis_of_normal(axis_face.normal)
    if ax is None: continue
    idx = next(i for i in range(3) if ax[i] != 0)
    sign = ax[idx]
    d = axis_face.plane_d * sign  # normalize: +d always
    groups[(idx, round(d, 2))].append(axis_face)

# A cutter boundary plane (e.g., box cutter's +X face at X=96)
# produces axis faces on BOTH sides:
#   - fragment to the left has +X face at d=96
#   - fragment to the right has -X face at d=-96 (or d=96 normalized)
# Both are recorded in the same group → pair detected.
internal_axis_planes = [g for g in groups.values() if len(g) >= 2]
```

This is more general than AABB gap decomposition because it works
even when fragments have non-axis-aligned faces (AABB decomposition
would over-estimate the gap). But it's also more complex — Phase 7b
already handles the box-cutter case well, so face-pairing is mainly
useful for the NEW cases (cylinder, angled_wall, bevel).

### 2.6 Cutter boundary reconstruction

Once we have the cutter's boundary faces (NON_AXIS faces + interior
AXIS cap faces), we reconstruct the cutter shape:

```
cutter_faces = non_axis_faces + interior_cap_faces
# cutter_faces is now the FULL boundary of the cutter volume.
# Classify by face-count and normal pattern:
n = len(cutter_faces)
if n == 0:
    return Phase7b_BoxCutter(fragments)
elif n == 1 and is_45deg_chamfer(cutter_faces[0]):
    return BevelCutter(cutter_faces)
elif n == 1:
    return ClipCutter(cutter_faces)  # single-plane clip
elif 2 <= n <= 4 and consistent_rotation(cutter_faces):
    return AngledWallCutter(cutter_faces)  # rotated box
elif n >= 4 and all_radial_to_common_axis(cutter_faces):
    return CylinderCutter(cutter_faces)
elif 3 <= n <= 32 and walls_perpendicular_to_cap(cutter_faces):
    return PrismCutter(cutter_faces)
else:
    return UnknownCutter(fragments)  # fall back to raw emission
```

### 2.7 Verification step

After reconstruction, VERIFY the cutter by re-applying it:

```
reconstructed_cutter = build_brush_from_cutter_rec(rec)
re_simulated_fragments = subtract_brushes(parent_wall, reconstructed_cutter)
# Compare re_simulated_fragments to original fragments:
#   - same count?
#   - same combined AABB?
#   - each re_simulated fragment matches some original fragment (AABB
#     or face-set equality within tolerance)?
if not matches(re_simulated_fragments, original_fragments):
    return UnknownCutter(fragments)  # reconstruction failed; fall back
```

This verification catches false positives where the cutter shape was
misidentified. It's expensive (re-runs the full subtract pipeline)
but only runs on candidate matches, not on every solid in the map.

---

## 3. Cylinder Cutter Reconstruction

### 3.1 Empirical observation

Test case `csg_cyl.vmf` (`subtract(box(0 0 0)(256 16 256),
cylinder((128 8 0), 48, 256, 8, "z", ...))`) produces 5 fragments:

| Solid | Sides | Logical faces | Non-axis faces |
|---|---|---|---|
| 0 | 6 | 6 (all axis) | none — clean box (right strip X=176-256) |
| 1 | 5 | 5 | (0.447, -0.894, 0) d=0 — cylinder segment chord |
| 2 | 7 | 6 | (-0.447, 0.894, 0) d=0 — cylinder segment chord (opposite of solid 1) |
| 3 | 5 | 2 (degenerate) | none — zero-volume flat slab at X=80 |
| 4 | 5 | 2 (degenerate) | none — zero-volume flat slab at X=176 |

The 2 non-axis faces have **opposite normals** — they're the same
cutter plane preserved on both fragments it touches. Their normals
are radial: perpendicular to the cylinder axis (Z) and pointing
outward from the cylinder center (128, 8).

**Important**: only 2 of the 8 cylinder segment planes produced
non-axis faces on the fragments. Why? The wall is only 16 HU thick
in Y, while the cylinder is 96 HU thick in Y. So the cylinder
completely crosses the wall in Y — only the segments along the X
direction (left and right of the cylinder) actually split the wall.
The other 6 segments don't intersect the wall's interior.

**Implication**: the number of non-axis faces from a cylinder cutter
depends on HOW MUCH of the cylinder intersects the wall. A wall
completely inside the cylinder's footprint would have ALL N segments
preserved as non-axis faces. A wall thin in one dimension (like our
test) would only have 2.

### 3.2 Detection algorithm

```
INPUT:  non_axis_faces (list of CutterFace records)
OUTPUT: CylinderCutterRec or None

1. Project each face's normal onto the candidate axis plane (try X, Y, Z).
   - For axis = Z: perp_normal = (n[0], n[1], 0)
   - For axis = X: perp_normal = (n[1], n[2], 0)
   - For axis = Y: perp_normal = (n[0], n[2], 0)
   - For each candidate axis, check that ALL non_axis_faces' normals
     are perpendicular to that axis (within tolerance):
       abs(n[axis_idx]) < 0.05
   - If yes, this axis is the cylinder axis.

2. For the chosen axis, compute each face's radial direction and
   perpendicular distance from a candidate center:
   - The face's plane equation is n·p + d = 0 where n is the OUTWARD
     normal of the fragment. The cylinder center is on the opposite
     side, so the radial outward normal of the cylinder is -n.
     Wait — let me reconsider. The fragment is OUTSIDE the cylinder,
     so its boundary face touching the cylinder has an outward normal
     pointing AWAY from the cylinder (i.e., radially outward from
     the cylinder center). So n IS the radial outward normal.
   - For a cylinder centered at C with radius r:
       r = -(n·C + d)   [since the plane is at distance r from C]
       i.e., n·C + d = -r (for outward normal n)
   - For 2+ faces with normals n_i and offsets d_i, we have:
       n_i · C + d_i = -r   for all i
     This is a linear system: solve for (C_x, C_y, r) using least
     squares. For axis=Z, C_z is undetermined by these equations
     (any value works since the cylinder is translation-invariant
     along Z). Use the cylinder's Z range from the cap faces (or
     from the non_axis_faces' Z extent).

3. Verify radial fit:
   - Compute residual_i = n_i · C + d_i + r for each face.
   - max(|residual_i|) should be < 0.5 HU (within grid tolerance).
   - If not, this isn't a clean cylinder — return None.

4. Recover cylinder parameters:
   - center = (C_x, C_y, z_min)  where z_min is the cutter's bottom Z
     (from cap faces or from min Z of non_axis_face points).
   - radius = r
   - height = z_max - z_min
   - axis = candidate_axis_name ("x", "y", or "z")
   - segments: determined by counting how many DIFFERENT normal
     directions appear in non_axis_faces (cluster by angle, count
     distinct angles). For our test, 2 normals → 1 segment direction
     (the other is its opposite). The actual segment count is 2× the
     number of distinct angles (since each segment has 2 opposite
     sides). BUT this only gives a lower bound — the cylinder could
     have 8 segments but only 2 left the wall.
     → Use the DEFAULT segment count (8) unless the recovered count
       clearly differs. Round to the nearest of [4, 6, 8, 12, 16].

5. Verification (per §2.7): rebuild cylinder brush, re-subtract from
   parent wall, compare fragment set.
```

### 3.3 Segment-count recovery — the hard subproblem

The cylinder cutter test (`csg_cyl.vmf`) has 8 segments but only 2
visible non-axis faces (because the wall is thin in Y). So we CANNOT
recover segments=8 from the geometry alone.

**Mitigation options**:

A. **Use the default** (segments=8). Correct for the common case
   (most mappers don't override segments). Wrong for non-default
   cylinders, but the round-trip is still visually close.

B. **Use the recovered angle spacing**. For 2 visible normals at
   angles θ1 and θ2 (mod π since opposite normals look the same),
   the segment count is `π / |θ1 - θ2|`. For our test, θ1 = 0° and
   θ2 = 0° (same angle, opposite sign), so this gives no info.
   → Only useful when ≥ 3 distinct normal directions appear.

C. **Emit with a comment** noting the segment count is a guess.

**Recommendation**: use option A (default 8) for v1. Document the
limitation. If the user used segments=12 or 16, the round-trip will
be visually different but topologically equivalent (the cylinder
hole is still there, just with different chord counts).

### 3.4 FP risk and mitigation

**False positive scenarios**:
- A hand-built hexagonal pillar placed next to a wall would produce
  6 non-axis faces on the wall. The cylinder recognizer might
  misidentify it.
- An angled_wall cutter (4 non-axis faces at 45°) might be confused
  with a 4-segment cylinder.

**Mitigations**:
- Require radius ≥ 8 HU (reject tiny cylinders).
- Require the recovered center to be INSIDE the parent wall's AABB
  (cylinders outside the wall don't make sense as cutters).
- Require ≥ 3 non-axis faces OR exactly 2 opposite normals at
  non-axis-aligned angles (the minimal cylinder signature).
- The verification step (§2.7) is the strongest protection —
  reconstruct + re-subtract + compare catches all FP cases.

---

## 4. Angled Cutter Reconstruction (Rotated Box Cutter)

### 4.1 Empirical observation

Test case `csg_angled.vmf` (`subtract(box(0 0 0)(256 16 256),
angled_wall((128 8 128), (64 16 128), 45, "z", ...))`) produces 5
fragments:

| Solid | Sides | Non-axis faces |
|---|---|---|
| 0 | 6 | none — clean box below cutter (Z=0-64, full X×Y) |
| 1 | 6 | (-0.707, 0.707, 0) d=-90.51 — rotated wall 1 |
| 2 | 6 | (0.707, 0.707, 0) d=64.17 — rotated wall 2 |
| 3 | 6 | (-0.707, -0.707, 0) d=-64.17 AND (0.707, -0.707, 0) d=79.20 — 2 rotated walls |
| 4 | 6 | (-0.707, 0.707, 0) d=-79.20 AND (0.707, -0.707, 0) d=90.51 — 2 rotated walls |

**Observations**:
- All 4 rotated walls have normals with components ±0.707, ±0.707 —
  the angled_wall cutter was rotated exactly 45° around Z.
- The 4 normals correspond to the 4 walls of a box rotated 45° around
  Z: (cos45, sin45), (sin45, -cos45), (-cos45, -sin45), (-sin45, cos45).
- The 4 walls' plane_d values form 2 opposite pairs: d=±90.51 and
  d=±79.20. The half-difference gives half the cutter width.
- The cutter Z range matches the wall Z range (no interior Z caps).

### 4.2 Detection algorithm

```
INPUT:  non_axis_faces (list of CutterFace records)
OUTPUT: AngledWallCutterRec or None

1. Project each face's normal onto the XY plane (assume Z-axis first;
   if that fails, try X and Y axes).
   - n_xy = (n[0], n[1])  (for Z-axis candidate)
   - Magnitude |n_xy| should be > 0.95 (face is nearly vertical).

2. Compute the angle of each projected normal:
   - θ_i = atan2(n_xy[1], n_xy[0]) mod π
     (mod π because opposite normals are equivalent at this stage)

3. Cluster normals by angle (within ~5° tolerance).
   - For a clean angled_wall, expect 2 distinct clusters 90° apart
     (the 2 axes of the rotated box). Each cluster contains the
     ±normal of one axis pair.

4. Recover the rotation angle:
   - The 2 cluster angles are θ_a and θ_b = θ_a + 90°.
   - The angled_wall helper's `angle` parameter is the rotation of
     the local X-axis from the world X-axis. So angle = θ_a (the
     angle of the first wall pair's outward normal, adjusted for
     sign).
   - For our test, θ_a = 135° (atan2(0.707, -0.707)), θ_b = 45°.
     The angled_wall was rotated 45°, so its local X axis points
     along (cos45, sin45) — i.e., θ_b is the rotation angle.

5. Recover the cutter center and dimensions:
   - For each normal cluster (axis), we have 2 face planes with
     normals n_+ and n_- = -n_+, at distances d_+ and d_-.
   - The cutter center on this axis: c_axis = (d_+ - d_-) / 2
     (in the n_+ direction).
   - The cutter half-width on this axis: w_axis = (d_+ + d_-) / 2
   - Convert to world coordinates: 
     center = c_axis_1 * n_+ + c_axis_2 * m_+   (where m is the
     other cluster's outward normal)
     dimensions = 2 * (w_axis_1, w_axis_2, height)

6. Recover the Z range:
   - From cap faces (if cutter Z range is interior to wall Z range).
   - Else from non_axis_faces' Z extent (cutter Z = wall Z).
   - Height = z_max - z_min.

7. Determine the angled_wall axis:
   - The axis perpendicular to all 4 rotated wall normals is the
     rotation axis. For Z-axis rotation, all wall normals have
     n[2] ≈ 0.

8. Verification (§2.7).
```

### 4.3 Distinguishing from a 4-segment cylinder

A 4-segment cylinder (square prism) along Z would produce 4 non-axis
faces with normals at 0°, 90°, 180°, 270° — i.e., 2 clusters 90° apart.
That's the same pattern as a 45° angled_wall rotated by 0°.

**Discriminator**: the angled_wall helper's angle parameter is in
(-90°, 90°]. A 0° angled_wall produces axis-aligned walls —
indistinguishable from a regular box cutter (caught by Phase 7b).
A 45° angled_wall produces the distinctive ±0.707 normals. A
4-segment cylinder at 0° produces axis-aligned normals (caught by
Phase 7b).

**Therefore**: if the recovered rotation angle is in {0°, 90°, 180°,
270°}, classify as Phase 7b box cutter (it's a non-rotated box).
Otherwise classify as angled_wall.

A 4-segment cylinder rotated by 45° would produce the same pattern
as a 45° angled_wall — these are geometrically identical and
indistinguishable. Default to angled_wall (the more common intent).

### 4.4 FP risk and mitigation

**False positive scenarios**:
- A hand-built rotated wall (e.g., a doorway rotated 45°) would
  produce the same 4-non-axis-face pattern. The recognizer would
  emit it as `subtract(wall, angled_wall(...))` instead of 5 boxes.
  - This is acceptable: the round-trip is geometrically equivalent.
- An angled_wall piece placed against the wall (not subtracted) would
  also produce a 4-non-axis-face pattern on the wall.
  - Mitigation: require the cutter's projected AABB to be INSIDE the
    wall's AABB (a real cutter is bounded by the wall).

---

## 5. Complex Cutter Reconstruction (Bevel_brush / Clip as Cutter)

### 5.1 Empirical observation

Test case `csg_bevel_cut.vmf` (`bevel_brush(ref("cutter_src"),
"top+north", 32) as cutter; subtract(ref("wall"), ref("cutter"))`)
produces 4 fragments:

| Solid | Sides | Non-axis faces |
|---|---|---|
| 0 | 6 | none — clean box (bottom strip Z=0-96) |
| 1 | 6 | none — clean box (left strip X=0-96, Z=96-256) |
| 2 | 6 | none — clean box (right strip X=160-256, Z=96-256) |
| 3 | 6 | (0, -0.707, -0.707) d=-101.82 — the chamfer face |

**Observations**:
- Only 1 non-axis face across all fragments — the chamfer face from
  the bevel_brush.
- The chamfer normal has 2 nonzero components, each at ±0.7071 —
  the distinctive 45° bevel signature.
- The chamfer plane passes through the points where the cutter's
  top+north edge was chamfered by 32 HU on each axis.

### 5.2 Detection algorithm — bevel_brush cutter

```
INPUT:  non_axis_faces (list of CutterFace records), axis_faces
OUTPUT: BevelCutterRec or None

1. Require len(non_axis_faces) == 1.
   (Bevel_brush adds exactly 1 chamfer plane to the cutter, which
   produces 1 non-axis face on the surrounding fragments.)

2. Verify the face is a 45° chamfer:
   - nonzero = [abs(n[i]) for i in range(3) if abs(n[i]) > 0.05]
   - len(nonzero) == 2 AND all(abs(v - 0.70710678) < 0.02 for v in nonzero)
   - If not, this is a clip plane (not a bevel) — see §5.4.

3. Determine the chamfer edge:
   - The 0-component of the normal is the EDGE AXIS.
     For our test: n = (0, -0.707, -0.707), edge axis = X.
   - The 2 nonzero axes are the TRIMMED FACES (top+north → Z and Y).
   - Signs of nonzero components give the face directions:
     n[1] = -0.707 → trimmed face is +Y (north, since chamfer normal
       points away from trimmed face, so trimmed face is on opposite
       side: +Y direction)
     n[2] = -0.707 → trimmed face is +Z (top, similar reasoning)
   - Edge spec: "top+north" (matching the bevel_brush helper's order
     via the cyclic rule from recognize_bevel).

4. Recover the cutter AABB:
   - The 5 axis-aligned faces of the cutter survive as axis faces on
     the fragments:
     - 4 untouched axis faces (e.g., -X, +X, -Y, -Z for a top+north
       bevel) appear at the cutter's axis bounds.
     - The 2 trimmed axis faces (+Y, +Z) appear only on the OTHER
       fragments (not on the chamfer fragment) because the bevel
       plane replaces them on the chamfer fragment.
   - Combined: the cutter AABB = bounding box of all axis faces that
     are at INTERIOR coordinates of the parent wall.
   - For our test: cutter AABB = (96, 0, 96) to (160, 16, 192).

5. Recover the chamfer amount:
   - The chamfer plane passes through points where the trimmed axis
     face values are reduced by `amount`.
   - For "top+north" bevel:
     chamfer plane equation: n · p + d = 0
     passes through point (cutter_x_center, max_Y - amount, max_Z - amount)
   - Solve: amount = (n[1] * max_Y + n[2] * max_Z - d) / (n[1] + n[2])
     (n[1] and n[2] are both -0.707, so this becomes:
      amount = (-0.707*max_Y - 0.707*max_Z - d) / -1.414
            = (0.707*max_Y + 0.707*max_Z + d) / 1.414)
   - For our test: max_Y=16, max_Z=192, d=-101.82
     amount = (0.707*16 + 0.707*192 + (-101.82)) / 1.414
            = (11.31 + 135.76 - 101.82) / 1.414
            = 45.25 / 1.414
            = 32.0 ✓

6. Verification (§2.7).
```

### 5.3 The cutter is a BEVELED BOX, not a bevel_brush call

Important distinction: when the user writes
`bevel_brush(ref("cutter_src"), "top+north", 32) as cutter`,
the resulting `cutter` is a 7-sided beveled box. When we recognize
the cutter geometry, we emit:

```mapdsl
brush "cutter_src" { box((96 0 96) (160 16 192)) mat = "tools/toolsnodraw" }
bevel_brush(ref("cutter_src"), "top+north", 32) as cutter
subtract(ref("wall"), ref("cutter")) as carved
```

We DO NOT emit `box(...)` directly with the chamfer — we preserve the
bevel_brush call structure. This is the "intent-preserving" form.

If the user instead hand-built a 7-sided chamfered brush (without
using bevel_brush), our recognizer would still produce the same
output — which is semantically equivalent. So this is a "lossy in
intent but lossless in geometry" recognition.

### 5.4 Clip cutter — variant of bevel cutter

A clip_brush on a cutter_src box produces a 7-sided cutter (6 axis
faces + 1 clip plane). When used as a cutter, it leaves 1 non-axis
face on the surrounding fragments — same as bevel_brush.

**Discriminator (bevel vs clip)**:
- **Bevel**: chamfer normal is at EXACTLY 45° (2 components at ±0.7071).
- **Clip**: chamfer normal can be at ANY angle.

```
if is_45deg_chamfer(face):
    return BevelCutterRec(...)
else:
    return ClipCutterRec(point=..., normal=..., keep="negative")
```

For the clip case, recover the clip parameters (point, normal, keep)
using the same logic as `recognize_clip` — see lines 1573-1596 of
`vmf_to_mapdsl.py` for the centroid-based point recovery and
keep-side determination.

### 5.5 FP risk and mitigation

**Low FP risk** — the bevel_brush signature (exactly 1 non-axis face
at 45°) is very distinctive. The only FP scenario is a hand-built
chamfered cutter, which produces a semantically equivalent result.

**Verification step is essential** — even with the strong signature,
re-apply the cutter and compare fragments.

---

## 6. Nested CSG Detection (Sequential Subtracts)

### 6.1 Empirical observation — forward compiler is BROKEN

Test cases `csg_nested.vmf`, `csg_nested2.vmf`, `csg_nested3.vmf`
all reveal a **forward-compiler bug**: when the user writes
`subtract(subtract(A, B), C)`, the outer subtract is silently
dropped — only the first subtract's fragments survive.

| Test | Source | Expected fragments | Actual fragments |
|---|---|---|---|
| `csg_nested2.vmf` | `subtract(subtract(wall, door), window)` | 6 fragments (3 from door + 3 more from window) | 2 fragments (only first subtract kept) |
| `csg_nested3.vmf` | `subtract(subtract(wall, window), door)` (reversed) | 6 fragments | 3 fragments (only first subtract kept) |

The forward compiler's `subtract_brushes(a, b)` function expects
`a` to be a single Brush. When `a` is a list of fragments (the
result of a previous subtract), the second subtract doesn't process
each fragment — it processes only the first one, or none.

### 6.2 Recommendation: SKIP nested CSG recognition

**Three reasons to skip**:

1. **Forward compiler bug**: recognition is moot if the geometry
   isn't produced correctly in the first place. Fixing the forward
   compiler is out of scope for this research (it's a separate
   task — forward-compiler bug fix).

2. **Multi-cutter form is preferred anyway**: the user can express
   the same intent with `subtract(A, [B, C, ...])`, which works
   correctly (verified in test `csg_multi.vmf` — 6 clean fragments).

3. **Even if fixed, recognition is hard**: the nested subtract
   produces a deeply fragmented set of brushes. Determining the
   ORDER of subtracts from the fragments alone is ambiguous (multiple
   orderings can produce the same final geometry). Best to emit as
   a single multi-cutter subtract.

### 6.3 Future: if forward compiler is fixed

If `subtract(subtract(A, B), C)` is fixed to apply C to each
fragment of `subtract(A, B)`, then nested CSG produces:

- Outer cutter (C) leaves ITS cutter planes on the fragments of the
  inner subtract. The cutter boundary of C appears in ADDITION to
  the cutter boundaries of B.
- The fragments form 2 distinct "layers": those touching B's
  boundaries, and those touching C's boundaries.

Recognition approach (IF compiler fixed):

1. Find ALL non-axis faces across all fragments.
2. Cluster by normal direction.
3. If 2 distinct cluster groups exist (e.g., 4 radial normals for B
   + 4 rotated normals for C), it's likely nested CSG with 2 cutters.
4. Determine order: which cutter's faces are on fragments that ALSO
   have the other cutter's faces? The "outer" cutter (applied
   second) touches the inner cutter's fragments.
5. Emit as 2 separate `subtract` calls, or as a single multi-cutter
   `subtract(A, [B, C])` (which is semantically equivalent for
   non-overlapping cutters).

**Skip this for v1** — too complex, forward compiler broken, and
multi-cutter form is preferred.

---

## 7. Unified Algorithm Proposal

### 7.1 Pipeline overview

The unified CSG recognition pipeline replaces Phase 7b's pure
AABB-decomposition with a hybrid approach:

```
def recognize_subtract_advanced(solids, consumed):
    # Step 1: Existing Phase 7b grouping (unchanged)
    groups = recognize_subtract_groups(solids, consumed)
    results = []
    for indices, kind, rec in groups:
        if kind != 'subtract':
            results.append((indices, kind, rec))
            continue

        # Step 2: NEW — gather non-axis faces from fragments
        fragments = [solids[i] for i in indices]
        non_axis_faces, interior_cap_faces, internal_axis_faces = (
            _classify_fragment_faces(fragments, rec.parent_min,
                                      rec.parent_max))

        # Step 3: Classify cutter type
        cutter_type = _classify_cutter(non_axis_faces, interior_cap_faces,
                                       internal_axis_faces, rec)

        # Step 4: Reconstruct cutter
        if cutter_type == 'box':
            # Existing Phase 7b AABB-decompose (gaps)
            new_rec = rec  # unchanged
        elif cutter_type == 'bevel':
            new_rec = _reconstruct_bevel_cutter(non_axis_faces,
                                                interior_cap_faces, rec)
        elif cutter_type == 'clip':
            new_rec = _reconstruct_clip_cutter(non_axis_faces,
                                                interior_cap_faces, rec)
        elif cutter_type == 'angled_wall':
            new_rec = _reconstruct_angled_wall_cutter(non_axis_faces,
                                                       interior_cap_faces, rec)
        elif cutter_type == 'prism':
            new_rec = _reconstruct_prism_cutter(non_axis_faces,
                                                 interior_cap_faces, rec)
        elif cutter_type == 'cylinder':
            new_rec = _reconstruct_cylinder_cutter(non_axis_faces,
                                                     interior_cap_faces, rec)
        else:
            # Unknown — fall back to raw emission
            results.append((indices, 'raw', None))
            continue

        # Step 5: Verify
        if not _verify_cutter_reconstruction(new_rec, fragments, rec):
            results.append((indices, 'raw', None))
            continue

        results.append((indices, 'subtract', new_rec))

    return results
```

### 7.2 Cutter-type classifier

```
def _classify_cutter(non_axis_faces, interior_cap_faces,
                     internal_axis_faces, rec):
    n = len(non_axis_faces)

    if n == 0:
        return 'box'  # all cutters are axis-aligned → Phase 7b

    if n == 1:
        f = non_axis_faces[0]
        if _is_45deg_chamfer(f.normal):
            return 'bevel'
        else:
            return 'clip'

    # n >= 2: cluster by normal direction
    clusters = _cluster_by_normal(non_axis_faces, ang_tol=5.0)

    if len(clusters) == 2:
        # 2 distinct normal directions, 90° apart → angled_wall
        a1, a2 = _cluster_angles(clusters)
        if abs(abs(a1 - a2) - 90.0) % 180 < 5.0:
            return 'angled_wall'

    # Check for radial pattern (cylinder)
    if _all_normals_perpendicular_to_common_axis(non_axis_faces):
        if len(clusters) >= 2:
            return 'cylinder'

    # Check for prism pattern (N-sided extruded polygon)
    if _has_cap_faces_perpendicular_to_walls(non_axis_faces,
                                              interior_cap_faces):
        return 'prism'

    return 'unknown'
```

### 7.3 Emission — extending `_emit_subtract`

The existing `_emit_subtract` (line 2647) emits box cutters. Extend
it to handle the new cutter types:

```python
def _emit_subtract(self, rec, name, indent=""):
    # Parent box (unchanged)
    lines = [self._emit_parent_box(rec, name, indent)]

    cutter_refs = []
    for i, cutter in enumerate(rec.cutters):
        if isinstance(cutter, BoxCutter):
            lines.append(self._emit_box_cutter(cutter, name, i, indent))
        elif isinstance(cutter, BevelCutter):
            lines.append(self._emit_bevel_cutter(cutter, name, i, indent))
        elif isinstance(cutter, ClipCutter):
            lines.append(self._emit_clip_cutter(cutter, name, i, indent))
        elif isinstance(cutter, AngledWallCutter):
            lines.append(self._emit_angled_wall_cutter(cutter, name, i, indent))
        elif isinstance(cutter, CylinderCutter):
            lines.append(self._emit_cylinder_cutter(cutter, name, i, indent))
        elif isinstance(cutter, PrismCutter):
            lines.append(self._emit_prism_cutter(cutter, name, i, indent))
        cutter_refs.append(f'ref("{cutter.name}")')

    # Subtract call (unchanged)
    ...
```

For a bevel cutter, the emission is:

```mapdsl
brush "carved_cut1_src" {
    box((96 0 96) (160 16 192))
    mat = "tools/toolsnodraw"
}
bevel_brush(ref("carved_cut1_src"), "top+north", 32) as carved_cut1
```

For an angled_wall cutter:

```mapdsl
brush "carved_cut1" {
    angled_wall((128 8 96), (64 16 192), 45, "z", "tools/toolsnodraw")
}
```

For a cylinder cutter:

```mapdsl
brush "carved_cut1" {
    cylinder((128 8 0), 48, 256, 8, "z", "tools/toolsnodraw")
}
```

### 7.4 Ordering relative to existing recognizers

The Phase 7c-7f recognizers run AFTER Phase 7b (which already handles
box cutters). They only fire when Phase 7b's AABB-decompose fails to
find valid gaps (because non-axis faces exist on the fragments).

Specifically:

```
1. Phase 7b: recognize_subtract_groups — finds box-cutter subtracts.
2. Phase 7c-7f: for each group that Phase 7b found BUT couldn't
   decompose into box cutters (because fragments have non-axis
   faces), apply the advanced cutter recognizers.
```

This means the new code only runs when there's a non-box cutter to
find. Zero overhead for pure-box-cutter maps.

---

## 8. Difficulty Assessment Matrix

| Case | Feasibility | FP risk | Effort | Value | Priority |
|---|---|---|---|---|---|
| **Bevel_brush as cutter** | HIGH | LOW | LOW (2d) | MEDIUM | **P1** |
| **Angled_wall as cutter** | HIGH | MEDIUM | MEDIUM (4d) | MEDIUM | P2 |
| **Prism as cutter** | HIGH | MEDIUM | MEDIUM (3d) | MEDIUM | P3 |
| **Cylinder as cutter** | MEDIUM | MEDIUM | HIGH (6-8d) | MEDIUM | P4 (optional) |
| **Clip result as cutter** | HIGH | LOW | LOW (1d, builds on P1) | LOW | P5 |
| **Nested CSG** | BLOCKED | — | — | LOW | SKIP |
| **Mixed cutters** | LOW | HIGH | HIGH | LOW | SKIP |
| **Bevel + box (multi-cutter)** | MEDIUM | MEDIUM | MEDIUM | LOW | SKIP |

### 8.1 False-positive analysis per case

**Bevel_brush cutter (LOW FP)**:
- Distinctive signature: exactly 1 non-axis face at exactly 45°.
- Only FP scenario: hand-built chamfered cutter (semantically
  equivalent, so acceptable).
- Mitigation: verification step (re-subtract and compare).

**Angled_wall cutter (MEDIUM FP)**:
- Signature: 2 normal clusters 90° apart.
- FP scenarios: hand-built rotated walls, rotated doorways.
- Mitigation: require cutter AABB inside parent wall AABB;
  verification step.

**Prism cutter (MEDIUM FP)**:
- Signature: N non-axis faces perpendicular to a common cap axis.
- FP scenarios: hand-built polygonal pillars, hexagonal columns.
- Mitigation: require cutter inside parent wall; verification.

**Cylinder cutter (MEDIUM FP)**:
- Signature: N radial non-axis faces (perpendicular to common axis).
- FP scenarios: hand-built polygonal pillars (hex/octagon).
- Mitigation: require radial fit residual < 0.5 HU; default
  segments=8; verification.

**Nested CSG (BLOCKED)**:
- Forward compiler bug — recognition is moot.
- If fixed: high FP risk (multiple orderings produce same geometry).
- Mitigation: emit as single multi-cutter subtract.

**Mixed cutters (HIGH FP)**:
- Signature: multiple cluster groups (e.g., 2 radial + 2 rotated).
- Hard to distinguish from a single complex cutter.
- Mitigation: don't try — skip and fall back to raw emission.

### 8.2 Implementation effort per case

**Bevel cutter (2d)**:
- Reuse recognize_bevel's chamfer detection (line 1288).
- Reuse recognize_clip's plane-point recovery (line 1573).
- Add: gather fragment faces, classify, emit bevel_brush call.

**Angled_wall cutter (4d)**:
- Implement rotation-angle recovery (cluster normals, compute angle).
- Implement dimension recovery (from plane_d differences).
- Reuse recognize_angled_wall's verification patterns.
- Emit angled_wall call.

**Prism cutter (3d)**:
- Generalizes angled_wall (N walls instead of 4).
- Reuse recognize_prism's profile extraction (line 1199).
- Emit prism call.

**Cylinder cutter (6-8d)**:
- Implement radial normal clustering.
- Implement circle fit (least-squares on (normal, plane_d) pairs).
- Implement segment count recovery (best-effort, default 8).
- Implement verification (re-subtract with reconstructed cylinder).
- Higher uncertainty — may need iteration to get right.

---

## 9. Test Methodology

### 9.1 Test pyramid (extends Phase 7b's L0-L6 to L7-L12)

Each level is a round-trip test: source `.vmdsl` → compile to
`.vmf` → convert back to `.vmdsl'` → recompile to `.vmf'` → assert
`.vmf'` matches `.vmf` (modulo entity IDs).

| Level | Test | Acceptance |
|---|---|---|
| **L7** | Bevel_brush cutter, single | byte-identical round-trip |
| **L8** | Bevel_brush cutter + box cutter (multi-cutter) | byte-identical |
| **L9** | Angled_wall cutter (45°) | byte-identical |
| **L10** | Angled_wall cutter (30°, non-45°) | byte-identical |
| **L11** | Prism cutter (triangular profile) | byte-identical |
| **L11b** | Prism cutter (hexagonal profile) | byte-identical |
| **L12** | Cylinder cutter (default 8 segments) | geometric equivalence¹ |
| **L12b** | Cylinder cutter (12 segments) | geometric equivalence² |

¹ Cylinder may be re-emitted with different segment count — assert
the carved volume matches (set-difference of original wall minus
carved fragments equals the cylinder volume, within tolerance).

² If we can't recover segment count, re-emit with 8. Geometric
equivalence requires the cylinder hole to be approximately the same
shape (chord count may differ).

### 9.2 Test cases per level

**L7 — Bevel cutter single** (`level7_bevel_cut.vmdsl`):
```mapdsl
grid = 16
brush "wall" { box((0 0 0) (256 16 256)) mat = "brick/brickwall053a" }
brush "cutter_src" { box((96 0 96) (160 16 192)) mat = "tools/toolsnodraw" }
bevel_brush(ref("cutter_src"), "top+north", 32) as cutter
subtract(ref("wall"), ref("cutter")) as carved
```
Expected output (after conversion):
```mapdsl
brush "wall" { box((0 0 0) (256 16 256)) mat = "brick/brickwall053a" }
brush "carved_cut1_src" {
    box((96 0 96) (160 16 192))
    mat = "tools/toolsnodraw"
}
bevel_brush(ref("carved_cut1_src"), "top+north", 32) as carved_cut1
subtract(ref("wall"), ref("carved_cut1")) as carved
```

**L9 — Angled_wall cutter** (`level9_angled_cut.vmdsl`):
```mapdsl
grid = 16
brush "wall" { box((0 0 0) (256 16 256)) mat = "brick/brickwall053a" }
brush "cutter" { angled_wall((128 8 128), (64 16 128), 45, "z", "tools/toolsnodraw") }
subtract(ref("wall"), ref("cutter")) as carved
```
Expected output: same structure (recognizer should round-trip the
angled_wall call).

**L12 — Cylinder cutter** (`level12_cyl_cut.vmdsl`):
```mapdsl
grid = 16
brush "wall" { box((0 0 0) (256 16 256)) mat = "brick/brickwall053a" }
brush "pipe" { cylinder((128 8 0), 48, 256, 8, "z", "tools/toolsnodraw") }
subtract(ref("wall"), ref("pipe")) as carved
```
Expected: round-trip with possibly different segment count.

### 9.3 Negative tests (must NOT match)

- **Hand-built chamfered wall** (no bevel_brush used): the converter
  should NOT emit `bevel_brush` for a brush that was hand-built as a
  chamfered box. (Currently it WOULD — this is acceptable since the
  round-trip is semantically equivalent, but document it.)
- **Angled wall as a solid (not a cutter)**: a 45° rotated box placed
  alone in the map should be recognized as `angled_wall`, NOT as
  `subtract(..., angled_wall(...))`.
- **Cylinder as a solid (not a cutter)**: similar — `cylinder(...)`
  standalone, not as a cutter.

### 9.4 Acceptance criteria

- L7-L11: byte-identical VMF round-trip (modulo entity IDs).
- L12: geometric equivalence — same carved volume, modulo cylinder
  segment count.
- All negative tests: must NOT trigger the new recognizers (fall
  through to existing single-brush recognizers).
- Zero regressions on Phase 7b test suite (L0-L6 from prior research).

### 9.5 Test harness — extends existing

Reuse the `run_csg_tests.py` harness from the prior research's §7.
Add L7-L12 directories with the new test cases.

---

## 10. Recommended Implementation Plan

### Phase 7c: Bevel_brush as cutter (P1, 2 days)

**Tasks**:
1. Add `_classify_fragment_faces` helper — gathers non-axis,
   interior-cap, and internal-axis faces from a fragment list.
2. Add `_is_45deg_chamfer(normal)` predicate (reuse recognize_bevel's
   pattern).
3. Add `_reconstruct_bevel_cutter` — recovers cutter AABB, edge
   spec, and amount from the chamfer face + axis faces.
4. Extend `_emit_subtract` to emit `bevel_brush` cutter syntax.
5. Add L7 test case to regression suite.
6. Verify: zero regressions on L0-L6.

**Acceptance**: L7 passes with byte-identical round-trip.

### Phase 7d: Angled_wall as cutter (P2, 4 days)

**Tasks**:
1. Add `_cluster_by_normal(faces, ang_tol)` helper.
2. Add `_reconstruct_angled_wall_cutter` — recovers rotation angle,
   center, dimensions, axis from the 4 rotated wall faces.
3. Add discriminator: 0°/90°/180°/270° → Phase 7b box cutter.
4. Extend `_emit_subtract` for angled_wall cutter syntax.
5. Add L9, L10 test cases.

**Acceptance**: L9, L10 pass with byte-identical round-trip.

### Phase 7e: Prism as cutter (P3, 3 days)

**Tasks**:
1. Add `_reconstruct_prism_cutter` — generalizes angled_wall to
   N-sided extruded polygon (reuse recognize_prism's profile
   extraction).
2. Extend `_emit_subtract` for prism cutter syntax.
3. Add L11, L11b test cases.

**Acceptance**: L11, L11b pass with byte-identical round-trip.

### Phase 7f: Cylinder as cutter (P4, OPTIONAL, 6-8 days)

**Tasks**:
1. Add `_all_normals_perpendicular_to_common_axis` predicate.
2. Add `_reconstruct_cylinder_cutter` — radial fit, circle solve,
   segment count recovery.
3. Add `_verify_cylinder_reconstruction` — re-subtract and compare
   carved volumes (not byte-identical, since segment count may
   differ).
4. Extend `_emit_subtract` for cylinder cutter syntax.
5. Add L12, L12b test cases with geometric-equivalence assertions.

**Acceptance**: L12 passes with geometric equivalence. L12b may
fail if segment count can't be recovered — document the limitation.

### Phase 7g: Clip result as cutter (P5, 1 day, after P1)

**Tasks**:
1. Reuse Phase 7c's classifier — clip cutter has 1 non-axis face
   NOT at 45°.
2. Reuse recognize_clip's plane-point recovery.
3. Extend `_emit_subtract` for clip_brush cutter syntax.
4. Add L7b test case (clip cutter).

**Acceptance**: L7b passes with byte-identical round-trip.

### Out of scope

- **Nested CSG**: forward compiler broken; user should use multi-
  cutter form. If forward compiler is fixed in the future, revisit.
- **Mixed cutter types in one subtract**: high FP risk, low value.
  Skip.
- **Bevel_brush + box cutter (multi-cutter)**: complex emission;
  defer until single-cutter cases are stable.

### Total estimated effort

- Phases 7c-7e (high-value core): 9 days.
- Phase 7f (cylinder, optional): 6-8 additional days.
- Phase 7g (clip cutter, after 7c): 1 additional day.

**Recommendation**: implement 7c → 7d → 7e first. Reassess after
each phase — if FP rate exceeds 3%, halt and re-evaluate.

---

## 11. Summary Recommendation

**The face-pairing approach is the right unifying technique.** It
replaces Phase 7b's AABB-decomposition with a more general method
that handles ANY cutter shape by examining the cutter's planes
preserved on fragment boundaries.

**Implementation priority** (highest value per effort first):

1. **Phase 7c — Bevel_brush cutter** (2d). Lowest effort, distinctive
   signature, low FP risk. Ship first.
2. **Phase 7d — Angled_wall cutter** (4d). Medium effort, requires
   rotation fitting. Ship second.
3. **Phase 7e — Prism cutter** (3d). Natural extension of 7d.
4. **Phase 7g — Clip cutter** (1d). Builds on 7c.
5. **Phase 7f — Cylinder cutter** (6-8d, OPTIONAL). Higher risk,
   needs circle fit. Defer until 7c-7e are stable.

**Skip**:
- Nested CSG (forward compiler broken — fix the compiler first;
  use multi-cutter form as workaround).
- Mixed cutters (high FP risk, low value).

**Verification is essential**: every cutter reconstruction must be
verified by re-applying the cutter and comparing the resulting
fragments to the originals. This is the strongest FP protection.

**Estimated total effort for high-value core (7c-7e + 7g): 10 days.
Optional cylinder extension (7f): 6-8 additional days.**

---

## Appendix A: Empirical Test Data

### A.1 Cylinder cutter (`/tmp/csg_cyl.vmf`)

Source:
```mapdsl
grid = 16
brush "wall" { box((0 0 0) (256 16 256)) mat = "brick/brickwall053a" }
brush "pipe" { cylinder((128 8 0), 48, 256, 8, "z", "tools/toolsnodraw") }
subtract(ref("wall"), ref("pipe")) as carved
```

5 fragments:
- Solid 0: clean box (right strip X=176-256, full Y, full Z).
- Solid 1: 5-face fragment with non-axis face (0.447, -0.894, 0) d=0
  — cylinder segment chord.
- Solid 2: 6-face fragment with non-axis face (-0.447, 0.894, 0) d=0
  — cylinder segment chord (opposite of Solid 1).
- Solid 3, 4: degenerate 5-side flat slabs (zero volume, ConvexHull
  artifacts at X=80 and X=176).

### A.2 Angled_wall cutter (`/tmp/csg_angled.vmf`)

Source:
```mapdsl
brush "wall" { box((0 0 0) (256 16 256)) mat = "brick/brickwall053a" }
brush "cutter" { angled_wall((128 8 128), (64 16 128), 45, "z", "tools/toolsnodraw") }
subtract(ref("wall"), ref("cutter")) as carved
```

5 fragments:
- Solid 0: clean box (below cutter, Z=0-64, full X×Y).
- Solids 1-4: 6-face fragments with 1-2 non-axis faces each.
  Normals at ±0.707 ±0.707 (4 rotated walls of the 45° cutter).

### A.3 Bevel_brush cutter (`/tmp/csg_bevel_cut.vmf`)

Source:
```mapdsl
brush "wall" { box((0 0 0) (256 16 256)) mat = "brick/brickwall053a" }
brush "cutter_src" { box((96 0 96) (160 16 192)) mat = "tools/toolsnodraw" }
bevel_brush(ref("cutter_src"), "top+north", 32) as cutter
subtract(ref("wall"), ref("cutter")) as carved
```

4 fragments:
- Solids 0, 1, 2: clean axis-aligned boxes (3 of the 4 surrounding
  pieces).
- Solid 3: 6-face fragment with 1 non-axis face (0, -0.707, -0.707)
  d=-101.82 — the chamfer face.

### A.4 Nested CSG (`/tmp/csg_nested2.vmf`, `csg_nested3.vmf`)

Source (nested2):
```mapdsl
brush "wall" { box((0 0 0) (256 16 256)) mat = "brick/brickwall053a" }
brush "door" { box((96 0 0) (160 16 128)) mat = "tools/toolsnodraw" }
subtract(ref("wall"), ref("door")) as carved
brush "window" { box((112 0 160) (144 16 224)) mat = "tools/toolsnodraw" }
subtract(ref("carved"), ref("window")) as final
```

**Forward compiler bug**: only 2 fragments emitted (only the first
subtract's result kept; the second subtract was silently dropped).
Same bug with reversed subtract order (3 fragments, again only
first subtract applied).

### A.5 Multi-cutter single subtract (`/tmp/csg_multi.vmf`)

Source:
```mapdsl
brush "wall" { box((0 0 0) (256 16 256)) mat = "brick/brickwall053a" }
brush "door" { box((96 0 0) (160 16 128)) mat = "tools/toolsnodraw" }
brush "window" { box((112 0 160) (144 16 224)) mat = "tools/toolsnodraw" }
subtract(ref("wall"), [ref("door"), ref("window")]) as carved
```

6 fragments, all clean axis-aligned boxes. Phase 7b already handles
this correctly. **This is the recommended workaround for nested
CSG.**

### A.6 Prism cutter (`/tmp/csg_prism_cut.vmf`)

Source:
```mapdsl
brush "wall" { box((0 0 0) (256 16 256)) mat = "brick/brickwall053a" }
brush "cutter" { prism([(64 0) (192 0) (128 64)], 256, "z", "tools/toolsnodraw") }
subtract(ref("wall"), ref("cutter")) as carved
```

2 fragments:
- Solid 0: 6-face fragment with 1 non-axis face (-0.707, -0.707, 0)
  d=-135.76 — slanted wall 1.
- Solid 1: 6-face fragment with 1 non-axis face (0.707, -0.707, 0)
  d=45.25 — slanted wall 2.

---

## Appendix B: Open Questions

1. **Bevel_brush cutter edge spec recovery**: the chamfer normal
   gives the trimmed face axes (e.g., Y and Z), but the SIGN
   convention for "top+north" vs "north+top" needs verification.
   The recognize_bevel code (line 1383) has the cyclic-order rule;
   reuse it. **Action**: verify the edge spec round-trips correctly
   in L7 test.

2. **Angled_wall rotation angle ambiguity**: a 45° rotation produces
   the same geometry as a -45° rotation (the box is symmetric).
   Which sign to emit? The recognize_angled_wall code should have
   this logic; verify it handles the cutter case correctly.

3. **Cylinder segment count**: as noted in §3.3, the segment count
   can't be reliably recovered from the fragments. Default to 8.
   Document the limitation. Future work: if the user explicitly used
   `segments=12`, the cylinder hole has more chord faces — count
   them when possible.

4. **Performance**: face-pairing is O(N×F) per group — trivial for
   typical maps. For a 1000-fragment mega-map, still under 1ms per
   group. No optimization needed for v1.

5. **Verification cost**: re-running `subtract_brushes` to verify
   each candidate is expensive (could add 100ms per candidate). Only
   run verification when the recognizer is confident enough to emit
   a cutter. Skip verification for the Phase 7b box-cutter path
   (already well-tested).

6. **Cutter AABB overshoot**: cutters may extend beyond the wall
   (e.g., a doorway cutter extends below the floor). The face-pairing
   approach handles this naturally — only the part of the cutter
   INSIDE the wall produces fragment boundary faces. Emit the
   wall-clipped cutter (smaller, cleaner source) or the full cutter?
   **Recommend**: emit the wall-clipped cutter.

7. **Multi-cutter with mixed types**: e.g.,
   `subtract(wall, [box_cutter, cylinder_cutter])`. The face-pairing
   approach can detect this (2 distinct cutter signatures in one
   group). Should we emit each cutter separately?
   - **Recommend**: defer to v2. For v1, require all cutters in a
     multi-cutter subtract to be the same type (else fall back to
     raw emission).

8. **Bevel_brush with multiple edges**: a cutter that has multiple
   bevels applied (`bevel_brush(bevel_brush(box, "top+north", 16),
   "bottom+south", 16)`) produces a 8-face cutter with 2 chamfer
   faces. The recognizer should handle this — it'd find 2 non-axis
   faces at 45° each. **Action**: add L7c test case for this.

---

## Appendix C: Code Locations (for implementation reference)

- `vmf_to_mapdsl.py` line 790: `_group_sides_into_faces` — the
  foundation face-grouping function. Reuse as-is.
- `vmf_to_mapdsl.py` line 844: `_outward_normal_wrt_centroid` —
  picks outward normal direction geometrically. Reuse.
- `vmf_to_mapdsl.py` line 296: `_axis_of_normal` — classifies a
  normal as axis-aligned or not. Reuse.
- `vmf_to_mapdsl.py` line 2092: `_boxes_face_touch` — strict face-
  touch predicate for fragment grouping. Reuse.
- `vmf_to_mapdsl.py` line 2119: `_decompose_gaps` — Phase 7b AABB-
  decomposition. Keep as-is for box cutters.
- `vmf_to_mapdsl.py` line 2203: `recognize_subtract_groups` —
  Phase 7b entry point. Add `_classify_cutter` call inside this
  function (or in a wrapper) to dispatch to Phase 7c-7f.
- `vmf_to_mapdsl.py` line 2647: `_emit_subtract` — emit logic.
  Extend to handle new cutter types.
- `vmf_to_mapdsl.py` line 1288: `recognize_bevel` — chamfer
  detection logic. Reuse `_is_45deg_chamfer` pattern.
- `vmf_to_mapdsl.py` line 890: `recognize_angled_wall` — rotation
  detection logic. Reuse for angled_wall cutter.
- `vmf_to_mapdsl.py` line 502: `recognize_cylinder` — radial normal
  + circle fit logic. Reuse for cylinder cutter.
- `vmf_to_mapdsl.py` line 1119: `recognize_prism` — profile
  extraction logic. Reuse for prism cutter.
- `brush_helpers.py` line 835: `subtract_brushes` — forward
  emitter. Reuse for verification step (re-apply cutter and compare).
