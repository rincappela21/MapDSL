# Scale Detection in MapDSL — Research Report

**Task ID:** SCALE-RESEARCH
**Scope:** Investigate creation-time `scale=` parameters on helpers and reverse
detection of scaled brushes (boxes, cylinders) by `vmf_to_mapdsl.py`.

---

## TL;DR

| Case | Forward (`scale=` or `scale(ref, …)`) | Reverse detection | Notes |
|---|---|---|---|
| Axis-aligned scaled box | ✅ works (via `scale_brush`) | ❌ impossible | Scaled box ≡ unscaled box with different dims |
| Rotated + scaled box | ⚠️ local-frame only | ❌ impossible | Result is a parallelepiped, not a "box" |
| Scaled cylinder (ellipse) | ✅ works (via `scale_brush`) | ⚠️ feasible (NEW) | Reverse fit `(a, b, cx, cy)` from chord planes |
| Creation-time `scale=` kwarg | ❌ not implemented | n/a | Trivial to add (~10 LOC) |

Three concrete deliverables are recommended (in priority order):

1. **Add `scale=` kwarg to `box()`, `cylinder()`, `wedge()`, `prism()`** — small, mechanical change (parser + helper signatures).
2. **Implement ellipse-fitting in `recognize_cylinder`** — empirically verified math (see §3 below); recovers `(a, b, N, center)` from chord plane data.
3. **Document the box indistinguishability limitation** — scaled boxes round-trip as plain boxes with different dimensions; this is fundamental, not a bug.

---

## 1. Creation-Time `scale=` Parameter

### 1.1 Current State

The parser already supports `angle=` and `material=` kwargs on a fixed set of
helpers (`_KWARG_HELPERS = {'box', 'cylinder', 'wedge', 'prism', 'angled_wall'}`
in `parser.py:746`). The dispatch path is:

```python
# parser.py:747
if helper_name in _KWARG_HELPERS:
    args, kwargs = self._parse_box_args()
    ...
    result = fn(*resolved_args, **kwargs)
```

The kwarg parser is `_parse_box_args` (parser.py:902). It recognizes kwargs by
an explicit name list:

```python
elif val in ('angle', 'material'):
    ...
    kwargs[val] = ...
```

Any other identifier (like `scale`) falls through to the `else` branch
(parser.py:959), gets appended as a positional `str`, and the trailing `(2 1 1)`
tuple is parsed as another positional `Coord` — producing the TypeError
observed:

```
TypeError: cylinder() takes from 3 to 7 positional arguments but 8 were given
```

(Confirmed empirically by running `python3 mapdsl.py compile` on a test `.vmdsl`.)

### 1.2 Implementation Sketch

**Parser change** (parser.py:938):

```python
elif val in ('angle', 'material', 'scale'):
    self.advance()  # consume kwarg name
    if self.peek().type == TokenType.EQUALS:
        self.advance()
    if self.peek().type == TokenType.NUMBER:
        kwargs[val] = float(self.advance().value)  # uniform scale
    elif self.peek().type == TokenType.LPAREN:
        kwargs[val] = self._parse_coord_with_arith()  # (sx sy sz)
    elif self.peek().type == TokenType.STRING:
        kwargs[val] = self.advance().value
```

**Helper change** (brush_helpers.py). Add a `scale=` parameter to each of the
five `_KWARG_HELPERS` functions, then apply the per-axis transform to the
sides **before** rotation (so scale is in the local frame, matching
`scale_brush()` semantics):

```python
def _apply_scale_to_sides(sides: list, scale) -> list[Side]:
    """Apply per-axis scale to sides around their geometric center.

    Mirrors _apply_rotation_to_sides. `scale` may be:
      - float → uniform
      - (sx, sy, sz) tuple/Coord → per-axis
    """
    if scale is None:
        return sides
    if isinstance(scale, (int, float)):
        sx = sy = sz = float(scale)
    elif hasattr(scale, 'x'):
        sx, sy, sz = float(scale.x), float(scale.y), float(scale.z)
    else:
        sx, sy, sz = float(scale[0]), float(scale[1]), float(scale[2])
    if sx == 1.0 and sy == 1.0 and sz == 1.0:
        return sides
    # ... compute center, translate → scale → translate back (see scale_brush) ...
    return new_sides

def box(min_coord, max_coord, material="concrete/...", 
        angle=None, scale=None) -> list[Side]:
    sides = make_box_sides(...)  # build axis-aligned
    if scale is not None:
        sides = _apply_scale_to_sides(sides, scale)
    if angle is not None and angle != (0,0,0):
        sides = _apply_rotation_to_sides(sides, angle)
    return sides
```

The **order matters**: scale then rotate. This matches what users typically
expect — `box((0 0 0) (256 256 128), angle=(0 0 45), scale=(2 1 1))` should
first stretch X by 2× (in local frame), then rotate the stretched box by 45°.

### 1.3 Difference Between `scale=` and `scale(ref(), …)`

Geometrically: **nothing** — they produce identical VMF output. The
difference is **semantic and ergonomic**:

| Aspect | `box((0 0 0) (256 256 128), scale=(2 1 0.5))` | `scale(ref("b"), 2, 1, 0.5)` |
|---|---|---|
| Stages | 1 (atomic box creation) | 2 (create box, then scale) |
| Naming | One named brush | Two brushes in registry (orig + scaled) |
| `as` syntax | n/a | Required: `scale(ref("b"), …) as s` |
| CSG cutter | Direct: `subtract(ref("b"), …)` | Direct: same |
| Reverse detection | Identical to a plain box of `(-128 0 32) (384 256 96)` | Identical |

A creation-time `scale=` is purely syntactic sugar that:
- avoids polluting the brush registry with intermediate brushes
- makes the user intent explicit (the box was DESIGNED to be 2:1:0.5 — not just "ended up 512×256×64")

### 1.4 Elliptical Cylinder Case (Q3)

`cylinder((0 0 0) 64 256 12 "z" "mat", scale=(2 1 1))` **would** produce a
12-sided polygon whose XY projection is an ellipse with semi-axes (128, 64).
This is the famous "elliptical cylinder" from Quake 3 / Radiant.

Currently `scale_brush(ref("cyl(... 12 ...)"), 2, 1, 1)` achieves the same
effect (verified empirically). Adding `scale=` to `cylinder()` would let
users write the intent inline without `ref(...)`:

```dsl
brush "pipe" { cylinder((0 0 0) 64 256 12 "z" "metal" scale=(2 1 1)) }
```

vs the current:

```dsl
brush "pipe_base" { cylinder((0 0 0) 64 256 12 "z" "metal") }
scale(ref("pipe_base"), 2, 1, 1) as pipe
```

---

## 2. Reverse Detection of Scaled Boxes

### 2.1 Fundamental Limitation

**A scaled box is geometrically indistinguishable from an unscaled box with
different dimensions.** There is no metadata in the VMF that records the
transform history — only the final vertex positions survive.

This is proven empirically:

```dsl
brush "orig_box" { box((0 0 0) (256 256 128), "dev/gray") }
scale(ref("orig_box"), 2.0, 1.0, 0.5) as scaled_box
```

Compiles and reverse-converts to:

```dsl
brush "world_1" { box((-128 0 32) (384 256 96)) ... }
```

The dimensions `(-128 0 32) (384 256 96)` correspond exactly to scaling the
original box around its center (128, 128, 64):
- new_x_dim = 256 * 2 = 512 → range (128−256, 128+256) = (-128, 384) ✓
- new_y_dim = 256 * 1 = 256 → range (128−128, 128+128) = (0, 256) ✓
- new_z_dim = 128 * 0.5 = 64 → range (64−32, 64+32) = (32, 96) ✓

**The reverse converter has no way to know whether the user originally typed
`box((-128 0 32) (384 256 96))` or `scale(ref("box((0 0 0) (256 256 128))"), 2, 1, 0.5)`.**

### 2.2 Why `recognize_box` Already Handles This (Trivially)

`recognize_box()` (box_recognition.py:83) just reads min/max from the side
vertices. It doesn't care whether the dimensions are "power-of-2" or "round"
or "looks-like-a-scaled-version-of-something-else". Any axis-aligned 6-sided
brush with the expected normals is recognized as a box.

`recognize_rotated_box()` (box_recognition.py:166) goes further and recovers
the rotation matrix from the 6 face normals. It checks orthogonality
(`dot01, dot02, dot12 < 0.02`) — which scaled-and-rotated boxes fail (see
§4 below).

### 2.3 Recommendation

**Document the limitation, don't try to detect it.** Adding "heuristic"
detection (e.g., "this 512×256×64 box looks like it might be a 2× scaled
256×256×128 box") would be brittle and produce wrong results for legitimately
different-sized boxes. The information loss is fundamental.

If preservation of intent is critical, the user can add a comment:

```dsl
brush "wall" { box((-128 0 32) (384 256 96))  // = scale(box((0 0 0) (256 256 128)), 2, 1, 0.5) }
```

---

## 3. Reverse Detection of Scaled Cylinders (Q3)

### 3.1 The Core Problem

`recognize_cylinder` (cylinder_recognition.py:102) enforces two constraints
that an ellipse violates:

1. **Equal radii** (line 224): `if any(abs(r - avg_radius) > r_tol for r in radii)`
   — measures vertex-to-axis distances, which vary for an ellipse
   (vertex at `(a, 0)` is distance `a` from center; vertex at `(0, b)` is
   distance `b`).

2. **Evenly spaced geometric angles** (line 234):
   `if abs(diff - expected_spacing) > angle_tol` — for an ellipse, the
   parametric angles are evenly spaced (θ = 2π·i/N), but the *geometric*
   angles of the chord normals are NOT (they're transformed by the ellipse's
   eccentricity).

Empirically, an N=12 cylinder scaled by (2, 1, 1) (so a=128, b=64) produces
chord normals with these geometric angles:

```
i= 0  geom_angle=  28.19°   (NOT 15°)
i= 1  geom_angle=  63.43°   (NOT 45°)
i= 2  geom_angle=  82.37°   (NOT 75°)
i= 3  geom_angle=  97.63°   (NOT 105°)
i= 4  geom_angle= 116.57°   (NOT 135°)
i= 5  geom_angle= 151.81°   (NOT 165°)
...
```

The drift reaches ~14° at θ=15° (geometric 28.19° vs expected 15°), well
outside the 12° tolerance — so `recognize_cylinder` rejects it. The brush
falls through to `recognize_prism`, which accepts any convex polygon, and
gets emitted as `prism([...12 vertices...], 256, "z", "mat")`.

This is **lossy**: the user wrote a cylinder, the round-trip output is a
prism. The geometry is preserved, but the intent is lost.

### 3.2 The Math: Ellipse Chord Plane Inversion

For an ellipse centered at the origin with semi-axes (a, b), the chord
between vertices at parametric angles θ₁ and θ₂ = θ₁ + 2π/N has:

- **Midpoint:** (a·cos(θₘ), b·sin(θₘ)) where θₘ = (θ₁ + θ₂)/2
- **Un-normalized outward normal:** n_un = (b·cos(θₘ), a·sin(θₘ))
- **Plane equation** (using unit normal):
  `d = (a·b·cos(π/N)) / |n_un|`

The key insight is that **`a·b·cos(π/N)` is constant for all chord planes
of the same N-gon**. The un-normalized normal direction encodes the
parametric angle:

```
cos(θₘ) = n_un.x / b   ⟹   cos(θₘ) = (a·cos(π/N)/d) · n_unit.x
sin(θₘ) = n_un.y / a   ⟹   sin(θₘ) = (b·cos(π/N)/d) · n_unit.y
```

### 3.3 Empirical Verification

I extracted the 12 chord planes from a VMF of `scale(cylinder(64, 12),
2, 1, 1)` and applied the inversion formula. **Every chord plane recovered
the correct parametric angle to within floating-point precision** (max
error 0.000°):

```
i= 0  n=(+0.88, +0.47)  d= 112.82  → param θ_m =  15.00°  ✓
i= 1  n=(+0.45, +0.89)  d=  78.20  → param θ_m =  45.00°  ✓
i= 2  n=(+0.13, +0.99)  d=  63.43  → param θ_m =  75.00°  ✓
...
i=11  n=(+0.88, -0.47)  d= 112.82  → param θ_m = 345.00°  ✓
```

This proves the math is sound. The algorithm works.

### 3.4 Proposed Algorithm

```python
def recognize_elliptical_cylinder(solid) -> Optional[CylinderRec]:
    """Detect an N-segment cylinder that was scaled into an ellipse.

    Algorithm:
      1. Find 2 axis-aligned caps (same as recognize_cylinder)
      2. Collect N chord planes (8 ≤ N ≤ 16), compute (n_unit, d) for each
      3. Estimate center (cx, cy) as the centroid of all chord midpoints
         (projected onto the cap plane)
      4. Subtract center from plane_d: d_local = d - cx·n_x - cy·n_y
      5. For each candidate N in {8..16}:
         a. Compute k = cos(π/N)
         b. Solve linear LS: [n_x², n_y²] · [a², b²]^T = (d_local / k)²
            (This gives us (a², b²) — i.e., the squared semi-axes)
         c. For each plane, compute θ_m from (a, b, n_unit, d_local) using
            the formulas in §3.2
         d. Check that the θ_m values are evenly spaced (2π/N apart)
         e. If yes, return success with (a, b, N, center, height)
      6. If no N works, return None (not an ellipse)
    """
```

**Output:** `CylinderRec` needs a new optional field `scale: tuple = None`
to carry the recovered (sx, sy, sz) where `sx = a/r_base, sy = b/r_base,
sz = 1.0` (we can only detect the per-axis scale relative to a *hypothetical*
base cylinder; the "true" base radius is ambiguous — could be 64 → 2× or 32 → 4×).

For the reverse emit, the simplest approach is:

```dsl
brush "ellip" { cylinder((cx cy 0) 64 256 12 "z" "mat" scale=(2 1 1)) }
```

where we assume the base radius is 64 (the most common default). This loses
some information (the user might have used radius=32 with scale=4) but
produces a syntactically valid, semantically equivalent DSL.

### 3.5 Integration With Existing Recognizers

The detection order in `vmf_to_mapdsl.py:2303` is currently:

```
1. recognize_cylinder (axis-aligned circular)
2. recognize_cylinder_rotated (tilted but still circular)
3. recognize_wedge
4. recognize_rotated_box
5. recognize_angled_wall
6. recognize_prism
7. recognize_chamfer
```

The new `recognize_elliptical_cylinder` should slot in **between step 2 and
step 3** — after circular cylinders (which are a special case a=b of the
ellipse) but before prism (which currently catches the elliptical case as a
fallback). For consistency, the circular case should remain a separate
recognizer (cleaner output: `cylinder((c) r h n ...)` vs.
`cylinder((c) r h n ... scale=(1 1 1))`).

### 3.6 Limitations of Ellipse Detection

- **Concise scale only**: We can detect per-axis scaling aligned with the
  cylinder's local X/Y axes. If the cylinder was rotated THEN scaled, the
  result is a tilted ellipse, which requires combining the rotated-cylinder
  detection (§3.5 of `recognize_cylinder_rotated`) with ellipse fitting.
  This is a research problem (need to fit a 3D ellipse in an arbitrary
  plane) — feasible but non-trivial.
- **Scale ambiguity**: We recover (a, b) but cannot distinguish
  `r=64, scale=(2,1)` from `r=32, scale=(4,0.5)`. Convention: pick the
  largest "nice" base radius (e.g., divisor of 64).
- **Segment count ambiguity**: With noisy data, N and N+1 are
  indistinguishable for large N. The 8..16 range limit matches the forward
  compiler's typical outputs.

---

## 4. Per-Axis Scale on Rotated Brushes

If a brush is both rotated AND scaled (in either order), the result is
**generally not detectable** because the transform history is baked into the
geometry in a way that breaks the box recognizer's orthogonality check.

### 4.1 The Problem

`recognize_rotated_box` requires all 3 face normal pairs to be mutually
perpendicular (box_recognition.py:232):

```python
if abs(dot01) > 0.02 or abs(dot02) > 0.02 or abs(dot12) > 0.02:
    return None  # not mutually perpendicular → not a box
```

If we scale a box by (2, 1, 1) **after** rotating it 45° around Z, the
resulting face normals are no longer perpendicular — they're the rotated
axes stretched, which breaks the box invariant.

### 4.2 Empirical Test

```dsl
brush "orig" { box((0 0 0) (256 256 128), angle=(0 0 30)) }
scale(ref("orig"), 2.0, 1.0, 1.0) as scaled_rot
```

Reverse-converting this VMF yields:

```
// Recognized 0/1 world brushes (0% coverage)
// Helper stats: raw=1
```

The brush is emitted as `raw` (the fallback when no recognizer matches).
This is correct behavior — there is no box-like DSL construct that produces
a parallelepiped shape.

### 4.3 Forward Compiler Order

The forward compiler applies transforms in **declaration order**:
`scale(ref("orig"), …)` applies the scale to the already-rotated box, so
the scale is in WORLD frame (after rotation). This is different from the
proposed creation-time `scale=` kwarg, which would apply in LOCAL frame
(before rotation). The DSL spec should pick one convention and document it.

Recommendation: **creation-time `scale=` is local-frame** (pre-rotation),
matching the mental model "design the box, then rotate it into place".
The `scale()` helper stays as world-frame (post-creation) for flexibility.

### 4.4 Recommendation

Don't attempt reverse detection. If the user wants a parallelepiped, they
should construct it via `polyhedron([...8 vertices...])` directly. The
current behavior (emit as `raw`) is acceptable.

---

## 5. Scale in CSG Fragments

When a scaled brush is used as a CSG cutter, the cut faces inherit the
scaled geometry. **Same indistinguishability problem as §2** — the
fragments look identical regardless of whether the cutter was created
scaled or just had different dimensions to begin with.

### 5.1 Empirical Test

```dsl
brush "parent" { box((-256 -256 0) (256 256 256), "dev/gray") }
brush "cutter_base" { box((-64 -64 0) (64 64 256), "tools/toolsnodraw") }
scale(ref("cutter_base"), 2.0, 1.0, 1.0) as scaled_cutter
subtract(ref("parent"), ref("scaled_cutter")) as carved
```

Reverse-converting this VMF yields:

```dsl
brush "subtract_2_src" { box((-256 -256 0) (256 256 256)) ... }
brush "subtract_2_cut1" { box((-128 -64 0) (128 64 256)) ... }
subtract(ref("subtract_2_src"), ref("subtract_2_cut1")) as subtract_2
```

The cutter `box((-64 -64 0) (64 64 256))` scaled by (2, 1, 1) becomes
`box((-128 -64 0) (128 64 256))` — exactly what we'd see if the user had
just created `box((-128 -64 0) (128 64 256))` directly. **Indistinguishable.**

### 5.2 Recommendation

Same as §2: document the limitation. The subtract recognizer
(`recognize_subtract_groups` in vmf_to_mapdsl.py:2002) handles the
subtraction pattern correctly — it just can't recover that the cutter
was originally a different-sized brush that got scaled.

For cylindrical cutters, the same ellipse detection from §3 could be applied
to the curved cutter walls. The `_try_cylinder_cutter` function
(cylinder_recognition.py:977) currently uses the same circular fit as the
standalone recognizer — extending it to elliptical fit is a natural follow-up.

---

## 6. Implementation Recommendations

### Phase 1 (high-value, low-effort): Add `scale=` kwarg

**Files to change:**
- `parser.py:938` — add `'scale'` to the kwarg name list
- `brush_helpers.py` — add `scale=None` parameter to `box`, `cylinder`,
  `wedge`, `prism`, `angled_wall`; add `_apply_scale_to_sides` helper

**Estimated effort:** ~50 LOC, ~1 hour of work.

**Test plan:**
- `box((0 0 0) (256 256 128), scale=(2 1 0.5))` should produce identical VMF to
  `scale(ref("box((0 0 0) (256 256 128))"), 2, 1, 0.5)`
- `cylinder((0 0 0) 64 256 12 "z" "mat", scale=(2 1 1))` should produce
  an elliptical cylinder (verify chord normals match expected ellipse math)
- Round-trip the elliptical cylinder through `vmf_to_mapdsl.py` — should
  currently emit as `prism([...])` (lossy but correct)

### Phase 2 (high-value, medium-effort): Elliptical Cylinder Detection

**Files to change:**
- `cylinder_recognition.py` — add `recognize_elliptical_cylinder` function
- `cylinder_recognition.py` — add `scale: tuple = None` field to
  `CylinderRec` dataclass
- `vmf_to_mapdsl.py:2310` — slot the new recognizer between
  `recognize_cylinder_rotated` and `recognize_wedge`
- `vmf_to_mapdsl.py:_emit_cylinder` — emit `scale=(sx sy sz)` kwarg when present

**Estimated effort:** ~150 LOC, ~4 hours of work + testing.

**Test plan:**
- Reverse-convert the elliptical cylinder VMF from Phase 1 — should now
  emit as `cylinder((0 0 0) 64 256 12 "z" "mat" scale=(2 1 1))` instead
  of `prism([...])`
- Test with various N (8, 12, 16) and various scale ratios (1.5, 2, 3)
- Test failure modes: a genuine 12-sided prism (non-elliptical polygon)
  should NOT match the ellipse recognizer

### Phase 3 (low-value, document only): Limitation Notes

Add comments / docs noting that:
- Scaled boxes round-trip as plain boxes (§2)
- Scaled+rotated boxes round-trip as `raw` (§4)
- Scaled CSG cutters round-trip as plain boxes of the final size (§5)

No code changes needed — these are fundamental information-theoretic limits.

---

## 7. Appendix: Test Commands

```bash
# Phase 1 verification: creation-time scale= (after implementing)
cat > /tmp/test.vmdsl << 'EOF'
brush "b" { box((0 0 0) (256 256 128), "dev/gray", scale=(2 1 0.5)) }
EOF
python3 mapdsl.py compile /tmp/test.vmdsl -o /tmp/test.vmf
python3 vmf_to_mapdsl.py /tmp/test.vmf
# Expect: brush "world_1" { box((-128 0 32) (384 256 96)) ... }

# Phase 2 verification: elliptical cylinder detection (after implementing)
cat > /tmp/test.vmdsl << 'EOF'
brush "b" { cylinder((0 0 0) 64 256 12 "z" "dev/gray", scale=(2 1 1)) }
EOF
python3 mapdsl.py compile /tmp/test.vmdsl -o /tmp/test.vmf
python3 vmf_to_mapdsl.py /tmp/test.vmf
# Expect: brush "world_1" { cylinder((0 0 0) 64 256 12 "z" "dev/gray" scale=(2 1 1)) }
```

## 8. Appendix: Empirical Math Reference

For an ellipse with semi-axes (a, b), the chord plane between parametric
angles θ₁ and θ₂ (with midpoint θₘ = (θ₁+θ₂)/2, half-spacing Δ = π/N):

```
n_unnorm = (b·cos(θₘ), a·sin(θₘ))         # un-normalized outward normal
|n_unnorm| = √(b²·cos²(θₘ) + a²·sin²(θₘ))   # varies with θₘ
n_unit = n_unnorm / |n_unnorm|              # unit normal

# Plane passes through midpoint (a·cos(θₘ)·cos(Δ), b·sin(θₘ)·cos(Δ)):
d = n_unit · midpoint = a·b·cos(Δ) / |n_unnorm|

# Note: a·b·cos(Δ) = a·b·cos(π/N) is CONSTANT for all chord planes of the
# same N-gon, regardless of θₘ.
```

**Linear fit for (a², b²):**

Given (n_unit.x, n_unit.y, d) for each chord plane, and knowing N (so we know
cos(π/N)):

```
(n_unit.x)² · a² + (n_unit.y)² · b² = (d / cos(π/N))²
```

This is linear in (a², b²) — solve via least squares. Center offset (cx, cy)
is recovered separately (centroid of chord midpoints) and subtracted from d
before the fit.

**Parametric angle recovery (for verification):**

```
cos(θₘ) = (a · cos(π/N) / d) · n_unit.x
sin(θₘ) = (b · cos(π/N) / d) · n_unit.y
θₘ = atan2(sin(θₘ), cos(θₘ))
```

Verified empirically to recover θₘ with <0.001° error for the test case
(a=128, b=64, N=12).

---

## 9. Summary

- **Creation-time `scale=`**: trivial to add (parser + helper signatures). The
  math is already in `scale_brush` — just expose it as a kwarg.
- **Reverse detection of scaled boxes**: impossible (information-theoretic
  limit). Document and move on.
- **Reverse detection of scaled cylinders (Q3)**: feasible with a new
  `recognize_elliptical_cylinder` function. Math is verified. ~150 LOC.
- **Rotated+scaled boxes**: produce parallelepipeds; not detectable as boxes.
- **Scaled CSG cutters**: same indistinguishability as scaled boxes for box
  cutters; elliptical cylinder cutter detection is a natural follow-up to
  Phase 2.

The recommended priority is Phase 1 (creation-time `scale=`) → Phase 2
(ellipse detection) → Phase 3 (documentation). Phase 1 is a one-hour
ergonomic improvement; Phase 2 is a four-hour feature that unlocks
elliptical-cylinder round-tripping, which is the headline Q3 deliverable.
