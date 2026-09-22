# Hash-Based Face Bucketing & Transform Support Research Report

**Task ID:** HASH-TRANSFORM-RESEARCH
**Date:** 2026-09-23

---

## Item 1: Hash-Based Face Bucketing (#8)

### Current State

**`_group_sides_into_faces()`** (vmf_to_mapdsl.py:325) groups coplanar VMF side triangles into `LogicalFace` entries using O(n²) pairwise comparison: for each side, it iterates through all existing faces checking if normal and plane_d match within tolerance.

**`FaceDatabase`** (vmf_to_mapdsl.py:902) already HAS hash-based bucketing! It uses `_plane_key()` which sign-canonicalizes the normal, quantizes it to 0.01 precision (NORMAL_QUANT=100), and rounds plane_d to 1 HU (PLANE_D_QUANT=1.0). Faces are stored in `self.by_plane[key]`.

The O(n²) bottleneck is in `_group_sides_into_faces()` which is called per-solid and doesn't use the FaceDatabase — it's a local grouping before the face database is populated.

### Proposed Fix

Replace the linear scan in `_group_sides_into_faces()` with a hash-based lookup:

```python
def _group_sides_into_faces(sides, normal_tol=FACE_NORMAL_TOL, plane_tol=FACE_PLANE_TOL):
    # ... compute centroid, normals, etc. ...
    
    # Hash bucket: (quantized_normal, quantized_d) -> LogicalFace
    NORMAL_Q = 100  # round to 0.01
    PLANE_D_Q = 1.0  # round to 1 HU
    buckets = {}
    faces = []
    
    for side in sides:
        n = _outward_normal_wrt_centroid(side, centroid)
        if n is None:
            continue
        d = n[0]*float(p1[0]) + n[1]*float(p1[1]) + n[2]*float(p1[2])
        
        # Sign-canonicalize
        sign = 1.0
        for c in n:
            if abs(c) > 1e-6:
                sign = 1.0 if c > 0 else -1.0
                break
        cn = tuple(c * sign for c in n)
        cd = d * sign
        
        # Quantize for bucket key
        key = (round(cn[0] * NORMAL_Q), round(cn[1] * NORMAL_Q), 
               round(cn[2] * NORMAL_Q), round(cd / PLANE_D_Q))
        
        # Find matching face (check bucket + neighbors for boundary cases)
        matched = None
        if key in buckets:
            matched = buckets[key]
        else:
            # Check nearby buckets (within tolerance)
            for dk in [(0,0,0,0), (1,0,0,0), (-1,0,0,0), (0,1,0,0), ...]:
                nkey = tuple(key[i] + dk[i] for i in range(4))
                if nkey in buckets:
                    f = buckets[nkey]
                    if (abs(f.normal[0]-n[0]) < normal_tol and ...):
                        matched = f
                        break
        
        if matched is None:
            matched = LogicalFace(normal=n, plane_d=d)
            faces.append(matched)
            buckets[key] = matched
        # ... append side and points ...
```

### Expected Speedup

- Current: O(n²) per solid where n = number of sides (typically 6-44)
- Hash-based: O(n) average case (hash lookup is O(1))
- For large maps with 5000+ solids, each with ~14 sides: 5000 × 14² = 980,000 comparisons → 5000 × 14 = 70,000 lookups
- **~14x speedup** on the face grouping step
- The FaceDatabase already uses hashing, so the overall pipeline speedup depends on the ratio of grouping vs. database operations

### Correctness Concerns

1. **Boundary faces**: A face whose quantized normal is exactly on a bucket boundary (e.g., normal[0] = 0.005) could be placed in either of two buckets. Solution: check neighboring buckets.
2. **Floating-point noise**: The current tolerance-based comparison handles tiny differences. The hash approach needs slightly larger buckets or neighbor checking.
3. **Sign canonicalization**: Already handled by the FaceDatabase's `_plane_key()`.

### Implementation Effort

~50 lines change in `_group_sides_into_faces()`. Low risk — the function's interface doesn't change, only the internal lookup mechanism.

**Priority: Low-Medium** — the O(n²) is per-solid (not global), and n is typically small (6-44 sides). The global FaceDatabase already uses hashing. The speedup is real but marginal for typical maps.

---

## Item 2: Transform Support Investigation

### Current Transform Capabilities

| Transform | Forward (DSL→VMF) | Reverse (VMF→DSL) |
|-----------|-------------------|-------------------|
| Position (translate) | ✅ `translate(ref, ...)` | ✅ Detected (box min/max) |
| Rotation (angle=) | ✅ `box(angle=)`, `cylinder(angle=)` | ✅ `recognize_rotated_box`, `recognize_cylinder_rotated` |
| Scale | ✅ `scale(ref, factor)` (uniform only) | ❌ Lost on reverse |
| Shear | ❌ Not supported | ❌ Not supported |
| Bevel (pre-cut) | ✅ `bevel_brush(ref, edge, amount)` | ❌ Lost on reverse (treated as raw sides) |

### Test Results: Sequential Transforms

**bevel_brush → subtract**: The bevel is lost. The reverse converter sees the beveled box as a plain box (with the bevel absorbed into the fragment geometry). The subtract cutter is correctly detected, but the bevel on the parent is lost.

**scale → subtract**: The scale is lost. `scale(ref("box1"), 2.0)` produces a 512³ box, which the reverse converter recognizes as `box((0 0 0) (512 512 256))` — losing the `scale()` call entirely.

**rotate → subtract**: The rotation IS partially recovered! The reverse converter detects the rotated box as `box(... angle=...)`, but the subtract cutter geometry is also rotated, producing `clip()` calls instead of clean `box()` cutters.

### Why Transforms Are Lost

The reverse converter processes each solid independently. When a transform like `bevel_brush` is applied, it modifies the brush's geometry (adds a chamfer face). When `subtract` is then applied, the fragments inherit the modified geometry. The reverse converter sees:
1. Fragment faces that include BOTH the chamfer face (from bevel_brush) AND the subtract cavity faces
2. It can't distinguish "chamfer face from pre-cut bevel" from "chamfer face from bevel cutter"

This is a fundamental ambiguity: **the same geometry can be produced by different DSL sequences**.

### 2a. Scale Detection

**Scale on boxes**: A scaled box produces axis-aligned faces with non-standard dimensions. `recognize_box()` already handles this — it recovers whatever dimensions the box has. The scale factor is implicitly recovered as `recovered_dim / original_dim`, but we don't know the "original" dimension.

**Scale on cylinders (Q3)**: A scaled cylinder produces an elliptical cross-section. The chord plane normals are NOT evenly spaced — they follow the ellipse's normal distribution. This is Q3 (elliptical cylinders), which requires non-linear fitting.

**Feasibility**: Scale detection is only possible if we know the original dimensions (e.g., power-of-2 grid sizes in Hammer). Without that prior, scale is indistinguishable from "a box that was always this size."

### 2b. Shear Detection

A sheared box has non-perpendicular faces. `recognize_rotated_box()` currently requires 3 mutually perpendicular normal pairs — it would reject a sheared box.

**Math**: A shear transform produces a non-orthogonal matrix. The face normals would be:
- For a shear in Y by factor k: n_y' = n_y / sqrt(1 + k²), n_x' = -k·n_y / sqrt(1 + k²)
- This is equivalent to a rotation + non-uniform scale

**Feasibility**: Possible but requires significant new math. Would need to decompose the face normal matrix into rotation × scale × shear components.

### 2c. Sequential Transform Recovery

**Can we recover bevel_brush → subtract?** 

The key insight: if the parent has a bevel, the fragment faces include:
- Parent box walls (axis-aligned)
- Bevel chamfer face (45° non-axis)
- Subtract cutter faces (various)

The bevel chamfer face is distinguishable from subtract cutter faces because:
1. It spans the full parent boundary (not just the cutter region)
2. It has the parent's material (not the cutter's `tools/toolsnodraw`)
3. It's at 45° (a bevel signature)

**Proposed approach**: Before running the subtract recognizer, check if the parent has any non-axis faces that span the full parent boundary. If so, extract them as pre-cut transforms (bevel_brush, clip, etc.) and remove them from the fragment set before subtract recognition.

**Feasibility**: Medium — the detection is straightforward (check face material + span), but the interaction with the subtract recognition is complex.

### 2d. Transform Recovery from CSG Fragments

**Can we detect that the parent was pre-rotated?**

When `rotate(ref("box1"), "z", 30)` is applied before subtract:
1. The parent box has rotated walls (non-axis-aligned)
2. The subtract cutter produces fragments with BOTH rotated parent walls AND cutter faces

The reverse converter currently detects the rotated parent as `box(... angle=...)` but then treats the subtract as operating on the rotated box. The cutter geometry is also rotated, so the cutter recognizer sees rotated cutter faces and may misclassify them.

**Proposed approach**: 
1. Detect the parent's rotation from its wall faces
2. Inverse-rotate the fragment faces to "undo" the parent rotation
3. Run the subtract recognizer on the un-rotated faces
4. Apply the rotation back to the cutter parameters

**Feasibility**: Medium-Hard — the inverse rotation step is straightforward, but the face extraction (which faces are parent walls vs. cutter faces) is the challenge.

### 2e. Connection to Q3/Q4

**Q3 (elliptical cylinders)** = scale detection on a cylinder. If we implement per-axis scale detection, Q3 is a natural extension — a scaled cylinder has elliptical cross-section, and the scale factors (a, b) are the semi-axes.

**Q4 (combined rotated + elliptical)** = rotation + scale on a cylinder. If we implement both rotation detection (already done in Q2) and scale detection, Q4 composes them.

**Conclusion**: Transform support WOULD naturally enable Q3/Q4, but only if the scale detection is per-axis (not just uniform scale). The current `scale_brush()` only supports uniform scaling, so the DSL syntax would need to be extended first.

---

## Implementation Priority

| Item | Effort | Impact | Priority |
|------|--------|--------|----------|
| Hash face bucketing | ~50 lines | ~14x speedup on face grouping | Low-Medium |
| Bevel_brush→subtract detection | ~200 lines | Recovers pre-cut transforms | Medium |
| Rotate→subtract detection | ~300 lines | Recovers rotated parents | Medium-Hard |
| Scale detection (boxes) | ~100 lines | Marginal (boxes already recover dims) | Low |
| Scale detection (cylinders/Q3) | ~500 lines | Enables elliptical cylinders | Medium |
| Shear detection | ~500+ lines | No current demand | Low |
| Per-axis scale DSL syntax | ~100 lines parser+helper | Enables Q3/Q4 | Medium |

### Recommended Next Steps

1. **Hash face bucketing** — quick win, ~50 lines, measurable speedup on large maps
2. **Bevel_brush→subtract detection** — highest user-visible impact, recovers pre-cut transforms
3. **Per-axis scale DSL syntax** — unblocks Q3 (elliptical cylinders)
4. **Scale detection on cylinders** — implements Q3

---

## Conclusions

1. **Hash bucketing is straightforward** — the FaceDatabase already uses hashing, we just need to apply the same technique to `_group_sides_into_faces()`. Low risk, measurable speedup.

2. **Transform recovery is feasible but complex** — the fundamental challenge is disambiguating pre-cut transforms from cutter geometry. The material-based heuristic (parent material vs. `tools/toolsnodraw`) is the key discriminator.

3. **Q3/Q4 are natural extensions of transform support** — per-axis scale detection on cylinders would enable elliptical cylinder recognition. The math is non-linear fitting (ellipse from chord plane normals), which is harder than the circle fitting used for regular cylinders.

4. **Sequential transform recovery (bevel→subtract) is the highest-value target** — it would fix 6 of the 18 test cases from the multi-bevel research report. The approach: detect parent-side chamfer faces by material + span, extract them as pre-cut transforms, then run subtract recognition on the remaining faces.
