# Cylinder Cutter Recognition — Research Findings

**Date:** 2025-01
**Goal:** Add a `_try_cylinder_cutter` recognizer so that subtracting a
cylinder from a box round-trips as `subtract(ref("src"), ref("cyl"))` with a
`cylinder(...)` cutter, instead of today's `prism([...])` fallback.

## 1. Current behavior

`vmf_to_mapdsl.py` already recognizes standalone cylinders (`recognize_cylinder`
at line 836) but does **not** recognize cylinder CUTTERS. When a cylinder is
subtracted from a box, the converter falls through the cutter dispatch
(`_classify_gap_cutters` at line 3875) and one of these things happens,
depending on the cylinder's placement:

| Case                                    | Today's output (cutter type)            | Notes |
|-----------------------------------------|-----------------------------------------|-------|
| Centered, full-height, 8/12-seg, z/x/y | `prism([...N vertices...], h, "axis")`   | Polygon is a regular N-gon — geometrically equivalent. |
| Centered, full-height, 16-seg           | `prism([...7 vertices...])`             | **Broken** — Sutherland-Hodgman half-plane intersection produces degenerate output (vertices with `y=-5.7e-14`). |
| Centered, partial-height (cyl < parent) | `angled_wall((...) (w d h) angle "z")`   | **Wrong type** — angled_wall finds 2 perpendicular pairs among the 12 radial planes and succeeds. |
| Off-center (cyl inside parent, near edge)| `prism([...4 vertices...])`             | **Broken** — half-plane intersection only keeps 4 of 12 planes. |

design_v4.md §10.11 explicitly defers this:
> Cylinder cutters fall through to `_try_prism_cutter` (N=8 or 12 or 16 chord
> planes perpendicular to a common axis). Geometrically equivalent, round-trip
> safe. Future v3 work: add `_try_cylinder_cutter` that fits a circle to the N
> chord planes.

This document proposes that v3 work.

## 2. Fragment geometry analysis

I compiled `subtract(box, cylinder((256 256 0), 64, 256, 12, "z"))` and
examined the resulting fragments:

```
Parent: box((0 0 0) (512 512 256))   6 sides
Cutter: cylinder(12-seg, r=64, h=256)  14 sides (12 curve + 2 caps)
Fragments: 12 solids (one per cylinder segment slice)
```

### 2.1 Fragment counts

| Cylinder | Fragments |
|----------|-----------|
| 8-seg    | 8         |
| 12-seg   | 12        |
| 16-seg   | 16        |

Each fragment is a "pie slice" of the parent box — bounded by 2 chord planes
(from the cylinder) + a few axis-aligned walls (from the parent box).

### 2.2 Non-axis face counts

Across all 12 fragments of a 12-seg cylinder, there are **28 non-axis faces**
total, but only **12 unique planes** after deduplication (each chord plane is
shared by 2+ fragments). The unique planes' normals are:

```
angle (°)   normal (nx, ny, nz)     plane_d
   15       (+0.966 +0.259 0)         +375.35
   45       (+0.707 +0.707 0)         +423.86
   75       (+0.259 +0.966 0)         +375.35
  105       (-0.259 +0.966 0)         +242.84
  135       (-0.707 +0.707 0)          +61.82
  165       (-0.966 +0.259 0)         -119.20
  195       (-0.966 -0.259 0)         -251.72   (= 165° + 180°, opposite plane)
  ...       ... (12 total, evenly spaced 30° apart)
```

### 2.3 Key geometric facts

1. **All 12 normals are perpendicular to the cylinder axis (z)**: their z
   component is ~0. The common zero-axis is the cylinder axis.

2. **The 12 angles are evenly spaced at 360°/N** (30° for N=12). This is the
   defining property of a regular N-gon.

3. **The plane_d values are NOT all the same** (they range from -423 to +423)
   because each plane is at a different position relative to the cylinder
   center. They encode the cylinder center via:
   ```
   n_i · c_perp + s_chord = d_i       (s_chord = -r_chord, see below)
   ```
   Where `c_perp` is the center's perpendicular-plane coordinates and
   `r_chord = R * cos(π/N)` is the chord-to-axis distance.

4. **The plane points are NOT on the cylinder surface.** Each fragment's curved
   face has vertices that include intersection points with the parent box
   walls — these are far from the cylinder axis (e.g., radial distance 256 for
   a 64-radius cylinder). This is the critical difference from
   `recognize_cylinder`, which assumes plane points are on the cylinder surface.

### 2.4 Why can't we reuse `recognize_cylinder` directly?

`recognize_cylinder` (line 836) requires:
- N+2 sides on ONE solid (N curved + 2 caps).
- All curved side plane points on the cylinder surface (for radius recovery
  via per-corner Euclidean distance).

Neither holds for a cylinder CUTTER:
- The N chord planes are spread across MULTIPLE fragments.
- The plane points are at parent-box-wall intersections, NOT on the cylinder
  surface.

So we need a dedicated recognizer that:
- Dedupes the planes across fragments.
- Recovers radius from `plane_d` (signed distance from center), not from
  plane-point Euclidean distance.

## 3. Proposed implementation

### 3.1 Algorithm

```
1. Collect non-axis faces from fragments (_collect_non_axis_faces).
2. Filter to faces adjacent to the gap AABB (_faces_adjacent_to_gap).
3. Dedupe by sign-canonical (normal, plane_d) key → N unique planes.
4. Reject if N not in [8, 24].
5. Find common zero-axis across all normals → cylinder axis (must be exactly 1).
6. Compute per-plane angle in the perpendicular plane (atan2 of normal's perp components).
7. Check angular spacing: sorted angles must be 2π/N apart within 12° tolerance.
8. Least-squares solve: n_i · c_perp + s_chord = d_i  (3 unknowns: cx, cy, s_chord).
   → r_chord = |s_chord|.
9. Check residual consistency: max|predicted - d_i| < max(1.0, 0.04 * r_chord).
10. Recover cylinder radius: R = r_chord / cos(π/N).
11. Recover height:
    - Prefer interior axis-aligned faces (_collect_interior_axis_faces) —
      cap planes found inside the parent AABB.
    - Fallback: gap AABB extent along the axis (for through-cuts where caps
      coincide with the parent's top/bottom).
12. Construct emit_center: (cx, cy, z_lo) — cylinder helper expects the START
    cap's center, not the midpoint.
```

### 3.2 New dataclass

Add near `PrismCutter` (line 2914):

```python
@dataclass
class CylinderCutter:
    """Cylinder cutter — emitted as
    `cylinder((cx cy cz), r, h, n, "axis", "mat")`.
    """
    center: tuple
    radius: float
    height: float
    segments: int
    axis: str
    material: str = "tools/toolsnodraw"
```

### 3.3 New function

Add `_try_cylinder_cutter(non_axis_faces, gap_min, gap_max,
fragments, parent_min, parent_max, interior_axis_faces)` immediately BEFORE
`_try_prism_cutter` (line 3660). Body is ~100 lines.

### 3.4 Dispatch integration

In `_classify_gap_cutters` (line 3875), insert cylinder BEFORE angled_wall
(since angled_wall currently misclassifies partial-height cylinders):

```python
cutter = _try_bevel_cutter(...)
if cutter is None:
    cutter = _try_clip_cutter(...)
if cutter is None:
    cutter = _try_cylinder_cutter(non_axis, gmin, gmax,
                                  fragments=fragments,
                                  parent_min=parent_min, parent_max=parent_max,
                                  interior_axis_faces=interior_axis)
if cutter is None:
    cutter = _try_angled_wall_cutter(...)
if cutter is None:
    cutter = _try_prism_cutter(...)
if cutter is None:
    cutter = BoxCutter(...)
```

Also add a cylinder branch in `classify_cutter` (line 4579) — the
face-database dispatch path. Insert in the `len(non_axis) >= 2` branch,
before the angled_wall call.

### 3.5 Emitter integration

In `_emit_cutter_brush` (line ~5720), add a `CylinderCutter` case after
`PrismCutter`:

```python
if isinstance(cutter, CylinderCutter):
    lines = [f'{indent}brush "{name}" {{']
    parts = [
        f"cylinder(({self._fmt_pt(cutter.center)})",
        f" {_fmt_float(cutter.radius)}",
        f" {_fmt_float(cutter.height)}",
        f" {cutter.segments}",
        f' "{cutter.axis}"',
    ]
    if cutter.material:
        parts.append(f' "{cutter.material}"')
    lines.append(f"{indent}    {''.join(parts)})")
    lines.append(f"{indent}}}")
    return "\n".join(lines), f'ref("{name}")'
```

### 3.6 AABB computation for over-cluster splitting

In `_cutter_aabb_for_split` (line 4680), add a `CylinderCutter` case to
compute its AABB for the disconnected-component splitter:

```python
if hasattr(cutter, 'center') and hasattr(cutter, 'radius') and hasattr(cutter, 'axis'):
    c = cutter.center
    r = cutter.radius
    h = cutter.height
    ax_idx = 'xyz'.index(cutter.axis)
    cmin = [c[0], c[1], c[2]]
    cmax = [c[0], c[1], c[2]]
    for i in range(3):
        if i == ax_idx:
            cmin[i] = c[i]
            cmax[i] = c[i] + h
        else:
            cmin[i] = c[i] - r
            cmax[i] = c[i] + r
    return (tuple(cmin), tuple(cmax))
```

(Note: must place this check AFTER the angled_wall check since both have
`center` and `axis` attrs — `CylinderCutter` also has `radius`, which
disambiguates.)

## 4. Validated prototype

I implemented the algorithm in `/tmp/cyl_research/fix.py` and tested it
against 7 cases. **All 7 pass** with exact radius/height/segments/axis/center
recovery:

```
TEST                                STATUS   r        h        N    axis  center
z_axis_seg12_through                PASS     64.00    256.00   12   z     (256, 256, 0)
z_axis_seg8_through                 PASS     64.00    256.00   8    z     (256, 256, 0)
z_axis_seg16_through                PASS     64.00    256.00   16   z     (256, 256, 0)
x_axis_seg12_through                PASS     64.00    256.00   12   x     (0, 256, 256)
y_axis_seg12_through                PASS     64.00    256.00   12   y     (256, 0, 256)
z_axis_seg12_partial_height         PASS     64.00    128.00   12   z     (256, 256, 64)
z_axis_seg12_off_center             PASS     64.00    256.00   12   z     (128, 128, 0)
```

Notable: cases that today's prism cutter breaks (16-seg, off-center, partial
height) all recover correctly with the dedicated cylinder recognizer.

## 5. Edge cases and limitations

### 5.1 Handled

- **All three axes** (x, y, z) — verified.
- **Through-cuts** (cylinder height == parent height along axis) — uses gap
  AABB as height fallback.
- **Partial cuts** (cylinder height < parent height) — uses interior cap planes.
- **Off-center cylinders** — least-squares handles any center position.
- **Segment counts 8, 12, 16** — verified.
- **Even-N only** — implicitly required by `cos(π/N)` formula. Odd N would
  still pass the angular spacing check, but the `r_chord / cos(π/N)` radius
  formula is still valid for odd N (cos(π/N) is defined for all N ≥ 3).
  MapDSL typically uses even N.

### 5.2 Not handled (acceptable for v1)

- **Cylinders extending outside the parent box** (punch-through tunnels).
  The cylinder caps are outside the parent, so the fragmenter doesn't produce
  cap planes. The gap-AABB fallback would give the parent's height, not the
  cylinder's. **Mitigation:** rare in practice; document the limitation.
- **Partial cylinders** (half-cylinder cut where the cylinder is bisected by
  the parent wall). Produces only N/2 chord planes, below MIN_SEGMENTS=8.
  Falls through to prism. **Mitigation:** acceptable; user can still see the
  cutter as a prism.
- **Very low segment counts (N < 8)** — would be indistinguishable from a
  prism, so MIN_SEGMENTS=8 keeps them as prism. Tunable.

### 5.3 False positive risks

- **Angled wall cutter (4 non-axis faces):** Rejected by MIN_SEGMENTS=8.
- **Octagonal prism (8 sides):** Accepted as 8-seg cylinder. This is
  geometrically equivalent — round-trip safe. The user-authored prism is
  preserved as a cylinder, which is acceptable (the visual is the same).
- **Regular hexagonal prism (6 sides):** Rejected by MIN_SEGMENTS=8. Stays as
  prism — preserves the user's intent.
- **Many-axis angled walls with 8+ faces:** An angled wall with rotation angle
  θ has 4 faces (2 perpendicular pairs). A more complex rotated shape (e.g.,
  two overlapping angled walls) could produce 8+ faces. The angular spacing
  check would reject these unless they happen to be evenly spaced — which is
  unlikely unless the shape is genuinely cylindrical.

## 6. Test cases to add

Add to `mapdsl_tests/vmdsl/cylinder_cutter/` (and corresponding `.vmf` files
under `mapdsl_tests/vmf/`):

| Test name                        | Source |
|----------------------------------|--------|
| `cyl_cut_z12.vmdsl`              | `subtract(box, cylinder((256 256 0), 64, 256, 12, "z"))` |
| `cyl_cut_z8.vmdsl`               | 8-seg variant |
| `cyl_cut_z16.vmdsl`              | 16-seg variant (today: BROKEN) |
| `cyl_cut_x12.vmdsl`              | X-axis through-cut |
| `cyl_cut_y12.vmdsl`              | Y-axis through-cut |
| `cyl_cut_partial_h.vmdsl`        | Partial height (today: misclassified as angled_wall) |
| `cyl_cut_offcenter.vmdsl`        | Off-center (today: BROKEN prism recovery) |
| `cyl_cut_multi.vmdsl`            | Two cylinder cutters on one parent |
| `cyl_cut_with_box.vmdsl`         | Cylinder cutter + box cutter on one parent |

The first 7 are round-trip tests (compile → reverse → must match original
MapDSL). The last 2 verify the over-cluster splitter and multi-cutter
dispatch.

## 7. Implementation checklist

Estimated effort: **~150 lines** (cutter recognizer + dataclass + emitter
case + AABB helper + dispatch wiring in 2 places).

- [ ] Add `CylinderCutter` dataclass after `PrismCutter` (line ~2922)
- [ ] Add `_try_cylinder_cutter` function before `_try_prism_cutter` (line ~3660)
- [ ] Wire into `_classify_gap_cutters` (line 3875) — insert cylinder BEFORE angled_wall
- [ ] Wire into `classify_cutter` (line 4579) — insert cylinder in `len(non_axis) >= 2` branch
- [ ] Add `CylinderCutter` case to `_emit_cutter_brush` (line ~5720)
- [ ] Add `CylinderCutter` case to `_cutter_aabb_for_split` (line 4680)
- [ ] Add test cases under `mapdsl_tests/vmdsl/cylinder_cutter/`
- [ ] Run existing test suite to verify no regression

## 8. Code sketch (complete `_try_cylinder_cutter`)

```python
CYL_MIN_SEGMENTS = 8
CYL_MAX_SEGMENTS = 24
CYL_ANGLE_TOL_DEG = 12.0
CYL_CHORD_TOL_FRAC = 0.04
CYL_CHORD_TOL_ABS = 1.0


def _try_cylinder_cutter(non_axis_faces, gap_min, gap_max,
                          fragments=None, parent_min=None, parent_max=None,
                          interior_axis_faces=None):
    """Try to classify the gap as a cylinder cutter.

    A cylinder cutter produces N radial chord planes on the fragments
    (N = segments, typically 8/12/16), evenly spaced around a common axis.
    Each plane is shared by multiple fragments, so dedup is required.
    """
    boundary = _faces_adjacent_to_gap(non_axis_faces, gap_min, gap_max)
    if len(boundary) < CYL_MIN_SEGMENTS:
        return None

    # Dedupe by sign-canonical (normal, plane_d) key.
    # Same chord plane appears in 2+ fragments.
    unique = {}
    for f in boundary:
        n = f.normal
        if not f.points:
            continue
        p = f.points[0]
        d = sum(n[i] * float(p[i]) for i in range(3))
        sign = 1.0
        for c in n:
            if abs(c) > 1e-6:
                sign = 1.0 if c > 0 else -1.0
                break
        cn = tuple(round(c * sign, 2) for c in n)
        cd = round(d * sign, 1)
        key = (cn, cd)
        if key not in unique:
            unique[key] = (n, d)

    N = len(unique)
    if N < CYL_MIN_SEGMENTS or N > CYL_MAX_SEGMENTS:
        return None

    items = list(unique.values())
    normals = [it[0] for it in items]
    plane_ds = [it[1] for it in items]

    # 1. Common zero-axis = cylinder axis
    zero_axes_per_face = [set(i for i, c in enumerate(n) if abs(c) < 0.05)
                          for n in normals]
    common_zero = set.intersection(*zero_axes_per_face) if zero_axes_per_face else set()
    if len(common_zero) != 1:
        return None
    axis_idx = common_zero.pop()
    axis_name = 'xyz'[axis_idx]
    perp_axes = [i for i in range(3) if i != axis_idx]

    # 2. Angular spacing check (2π/N apart)
    angles = [math.atan2(n[perp_axes[1]], n[perp_axes[0]]) for n in normals]
    expected_spacing = 2 * math.pi / N
    angle_tol = math.radians(CYL_ANGLE_TOL_DEG)
    angles_norm = sorted(a % (2 * math.pi) for a in angles)
    for i in range(N):
        a1 = angles_norm[i]
        a2 = angles_norm[(i + 1) % N]
        diff = (a2 - a1) % (2 * math.pi)
        if abs(diff - expected_spacing) > angle_tol:
            return None

    # 3. Least-squares: n_i · c_perp + s_chord = d_i
    #    Fragment normals point TOWARD the cylinder center, so s_chord = -r_chord.
    import numpy as np
    A = np.zeros((N, 3))
    b = np.zeros(N)
    for i, (n, d) in enumerate(zip(normals, plane_ds)):
        A[i, 0] = n[perp_axes[0]]
        A[i, 1] = n[perp_axes[1]]
        A[i, 2] = 1.0
        b[i] = d
    sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    cx, cy, s_chord = sol
    r_chord = abs(s_chord)
    if r_chord < 1.0:
        return None

    # 4. Residual consistency check
    predicted = A @ sol
    residual_errs = np.abs(predicted - b)
    r_tol = max(CYL_CHORD_TOL_ABS, CYL_CHORD_TOL_FRAC * r_chord)
    if np.max(residual_errs) > r_tol:
        return None

    # 5. Cylinder radius: R = r_chord / cos(π/N)
    R = r_chord / math.cos(math.pi / N)
    if R < 1.0:
        return None

    # 6. Height from cap planes (interior axis-aligned faces) or gap fallback
    cap_axis_vals = []
    if interior_axis_faces is not None:
        gap_axis = _faces_adjacent_to_gap(interior_axis_faces, gap_min, gap_max)
        for f in gap_axis:
            ax = _axis_of_normal(f.normal)
            if ax is None:
                continue
            if _axis_index_of(ax) != axis_idx:
                continue
            if not f.points:
                continue
            cap_axis_vals.append(float(f.points[0][axis_idx]))
    if len(cap_axis_vals) >= 2:
        z_lo, z_hi = min(cap_axis_vals), max(cap_axis_vals)
        height = z_hi - z_lo
    else:
        height = gap_max[axis_idx] - gap_min[axis_idx]
        z_lo = gap_min[axis_idx]
    if height < 1.0:
        return None

    # 7. Emit center: (cx, cy, z_lo) — cylinder helper expects start cap center
    emit_center = [0.0, 0.0, 0.0]
    emit_center[perp_axes[0]] = cx
    emit_center[perp_axes[1]] = cy
    emit_center[axis_idx] = z_lo
    emit_center = [0.0 if abs(c) < 1e-9 else c for c in emit_center]

    return CylinderCutter(
        center=tuple(emit_center),
        radius=float(R),
        height=float(height),
        segments=N,
        axis=axis_name,
    )
```

## 9. Round-trip safety

The `cylinder(center, r, h, n, axis)` helper in `brush_helpers.py:322`
generates exactly N chord planes at distance `R * cos(π/N)` from the axis
(standard N-gon inscribed in a circle of radius R). The reverse converter
recovers:

- `center` ← least-squares fit (sub-HU precision)
- `r` ← `r_chord / cos(π/N)` (exact when fragments are clean)
- `h` ← cap planes or gap AABB (exact for through-cuts and partial cuts)
- `n` ← unique plane count (exact)
- `axis` ← common zero-axis (exact)

Recompiling the recovered `cylinder(...)` produces the same N chord planes
(within floating-point tolerance), so the round-trip is byte-identical for
clean inputs. For Hammer-grid-snapped inputs (integer coordinates), the
recovered values snap back to integers cleanly.

## 10. Summary

Adding cylinder cutter recognition is a focused, well-bounded change:

- **~100 lines** for `_try_cylinder_cutter`.
- **5 integration points**: dataclass, dispatch (×2), emitter, AABB helper.
- **Reuses** existing helpers: `_collect_non_axis_faces`,
  `_collect_interior_axis_faces`, `_faces_adjacent_to_gap`,
  `_axis_of_normal`, `_axis_index_of`.
- **Fixes 3 bugs** in today's prism-fallback behavior (16-seg, partial
  height, off-center).
- **No regression risk** for non-cylinder cutters — the angular spacing
  check is strict enough to reject angled walls, bevels, and clips.

The prototype validates the approach on 7 test cases covering all three
axes, three segment counts, partial heights, and off-center placement.
