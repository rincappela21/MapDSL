# Bevel/Clip Consolidation Design — Unified `chamfer()` Transform

**Task ID:** BEVEL-CLIP-CONSOLIDATION-DESIGN
**Status:** DESIGN ONLY (no source changes committed)
**Scope:** Consolidate `bevel()`, `clip()`, and `bevel_brush()` MapDSL helpers into a single `chamfer()` transform.
**Author:** bevel-clip-consolidation-design sub-agent
**Source reviewed:**
- `/home/clare/aistuff/projects/MapDSL/src/brush_helpers.py` (2,137 lines; `bevel` 1707–1882, `clip_brush` 1885–1966, `bevel_brush` 1969–2103, HELPERS registry 2108–2136)
- `/home/clare/aistuff/projects/MapDSL/src/vmf_to_mapdsl.py` (4,987 lines; `recognize_bevel` 1415–1580, `recognize_clip` 1598–1733, `_try_bevel_cutter` 2588–2722, `_try_clip_cutter` 2725–2753, `emit_solid` dispatch 3482–3588, `_emit_bevel` 3703–3717, `_emit_clip` 3719–3753, `_emit_cutter_brush` 3824–3906, `_classify_gap_cutters` 3182–3217)
- `/home/clare/aistuff/projects/MapDSL/src/parser.py` (2,844 lines; multi-brush dispatch list 180–227 and 672–678, ref/arg resolution 920–1039)
- `/home/clare/aistuff/projects/MapDSL/src/ast_nodes.py` (462 lines — generic `Brush`/`Side` dataclasses, no per-helper AST nodes)
- `/home/clare/aistuff/projects/MapDSL/src/emitter.py` (1,504 lines — generic side-based VMF emission; no bevel/clip specialization)
- `comprehensive_review.md` §2.1 Point 3, §4.6, §4.7, §7 (Finding #2 bevel-cutter amount bug, Finding #7 keep-side recovery bug, dispatch order discussion lines 55–81)

---

## 1. Executive Summary

`bevel`, `clip_brush`, and `bevel_brush` are three syntactic spellings of the **same geometric operation**: slicing a box with a single plane. `bevel` builds the box then slices one edge at 45° (inlined as direct face construction for speed); `bevel_brush` slices an existing box at 45° via the halfspace machinery; `clip_brush` slices an existing box at an arbitrary angle.

The forward helpers differ only in (a) whether the source box is created in-line or taken from a `ref()`, and (b) how the slice plane is specified (edge selector + amount, vs point + normal + keep).

The reverse converter currently runs `recognize_bevel` before `recognize_clip` so that 45° chamfer faces are claimed by `bevel` first — a fragile ordering that the comprehensive review (§2.1 Point 3, lines 75–79) explicitly calls out for replacement by a single "single-chamfer-face" recognizer.

This document proposes:

1. **A unified `chamfer()` helper** that subsumes all three. The plane can be specified by either an **edge selector** (recovered to a 45° plane by the helper) or an explicit **point + normal**. The source can be either a freshly-created box (min/max pair) or an existing brush (`ref(...)`). Backward-compatible aliases keep `bevel`/`clip`/`bevel_brush` working with a deprecation warning.
2. **A single `recognize_chamfer` reverse recognizer** that handles both 45° and arbitrary-angle single-plane slices, eliminating the order-dependency and the existing `recognize_clip` keep-side bug (Finding #7) and the `_try_bevel_cutter` amount-recovery bug (Finding #2).
3. **A migration path** with deprecated aliases that emit the new `chamfer()` form on output, so old `.vmdsl` files continue to compile and round-trip files switch to the new form automatically.

No changes to `ast_nodes.py` are required — `chamfer()` is registered in the `HELPERS` table and dispatched by the existing parser logic, exactly as `clip` and `bevel_brush` are today.

---

## 2. Background — Current State

### 2.1 The three helpers

| Helper | Signature | Creates box? | Plane spec | Angle | Return |
|---|---|---|---|---|---|
| `bevel` | `bevel((min) (max), "edge", amount, "material")` | yes (min/max) | edge selector `"top+north"` etc. + scalar `amount` | exactly 45° | `list[Side]` (7 logical faces) |
| `bevel_brush` | `bevel_brush(ref("src"), "edge", amount, "material")` | no (uses ref) | edge selector + amount | exactly 45° | `Brush` |
| `clip` | `clip(ref("src"), (point), (normal), "keep", "material")` | no (uses ref) | explicit point + normal | arbitrary | `Brush` |

### 2.2 Internal observation that motivates the consolidation

`bevel_brush` (lines 1969–2103) is *literally* `clip_brush` with a 45° plane derived from the edge selector:

```python
# bevel_brush computes:
normal = [0,0,0]
normal[axis_idx[f1[0]]] = f1[1]   # s1 on f1's axis
normal[axis_idx[f2[0]]] = f2[1]   # s2 on f2's axis
# point at (axis-edge-center, f1_val - s1*amount, f2_val - s2*amount)
# then calls the SAME HalfspaceIntersection pipeline as clip_brush.
```

`bevel` (lines 1707–1882) avoids the halfspace machinery (it builds the 7 faces directly), but the geometric result is *identical* to `bevel_brush(box(min, max), edge, amount)` — the direct construction is purely a speed/precision optimization. The reverse converter (`recognize_bevel`) confirms this by recognizing the same 6-axis + 1-chamfer shape regardless of which helper produced it.

### 2.3 Reverse converter dispatch (current)

`MapDSLEmitter.emit_solid` (lines 3539–3575) tries recognizers in this order:

1. `recognize_displacement`
2. `recognize_cylinder`
3. `recognize_wedge`
4. `recognize_angled_wall`
5. **`recognize_bevel`** ← must come before clip
6. **`recognize_clip`** ← rejects 45° because bevel already claimed it
7. `recognize_prism`
8. `recognize_box`
9. raw fallback

The bevel-before-clip ordering exists only because the two recognizers are mutually redundant on 45° faces. `recognize_clip` (lines 1639–1640) explicitly bails out when it sees a 45° face:

```python
if len(nonzero) == 2 and all(abs(abs(v) - 0.70710678) < 0.02 for v in nonzero):
    return None  # it's a bevel, not a clip
```

This is the order-dependency the comprehensive review flagged (§2.1 Point 3).

### 2.4 Known bugs the consolidation should fix

| Bug | Source | Cause |
|---|---|---|
| **Finding #2**: subtract_bevel round-trip fails (wrong amount) | `_try_bevel_cutter` 2706–2718 | picks the chamfer-face vertex **farthest from the cutter boundary** as the "shifted corner"; on real subtract output the diagonal face spans the full cutter, so the recovered `amount` is the cutter's full width. |
| **Finding #7**: clip keep-side recovery flips when an axis face is missing | `recognize_clip` 1716–1723 | `keep` is decided by checking if the box AABB center is on the negative side of the clip plane; but the AABB is reconstructed from the clip-face vertices when an axis face is missing, so the "center" may not be the original box center. |
| **Order-dependency** (§2.1 Point 3): bevel must be tried before clip | dispatch 3547–3564 | both recognizers accept 45° single-chamfer faces; clip bails out by special-casing 45°. |
| **clip can't represent 2-faces-removed corner clips** | `recognize_clip` 1628 (requires ≥5 axis faces) | a clip plane that removes 2 axis faces (corner clip) produces 4 axis + 1 clip = 5 faces, but the AABB recovery code only handles 0 or 1 missing axis face per axis. |

---

## 3. Design Goals & Constraints

### 3.1 Goals

1. **One helper** for "slice a box with one plane" — call it `chamfer()`.
2. **One recognizer** for "box with one non-axis face" — call it `recognize_chamfer`.
3. **Both syntaxes**: edge selector (ergonomic for 45° chamfers) **and** point+normal (general).
4. **Both modes**: create-and-chamfer (today's `bevel`) **and** transform-existing (today's `clip`/`bevel_brush`).
5. **Backward compatibility**: existing `.vmdsl` files using `bevel`/`clip`/`bevel_brush` continue to compile (aliased).
6. **Round-trip improvement**: fix Finding #2 (bevel cutter amount) and Finding #7 (keep-side flip) as part of the rewrite.
7. **Multi-edge chamfers** (chamfering 2+ edges of one box simultaneously) — out of scope for the *initial* consolidation but the design must not preclude it.

### 3.2 Constraints (non-negotiable)

- C1. The forward helper must produce output **bit-identical** (modulo float noise) to today's `bevel`/`clip`/`bevel_brush` so existing round-trip tests still pass when the alias path is taken.
- C2. The recognizer must accept every solid the current recognizers accept (no regression in coverage).
- C3. The recognizer must reject everything the current recognizers reject (no new false positives, especially the koth_king/goldrush player-clip triangular brushes already on the FP list).
- C4. No changes to `ast_nodes.py` (the existing `Brush`/`Side` dataclasses are sufficient — `chamfer()` is dispatched by name from the `HELPERS` table just like `clip` is today).
- C5. The CSG subtract cutter classifier (`_classify_gap_cutters`, lines 3182–3217) must still produce a single `ChamferCutter` dataclass that the emitter can render either as a chamfer-of-box (the unified form) or as the legacy `bevel(...)`/`clip(ref, ...)` form (for files still targeting the old DSL level).

### 3.3 Non-goals

- Changing the `subtract()` syntax or its cutter list mechanism.
- Changing `prism`, `angled_wall`, `wedge`, or any other helper.
- Adding multi-edge chamfers (see §9.4 for the future extension).
- Replacing the halfspace/ConvexHull slicing machinery (it stays; the unified helper calls it).

---

## 4. Proposed Unified `chamfer()` Syntax

### 4.1 The grammar (informal)

```
chamfer_stmt := "chamfer" "(" chamfer_source "," chamfer_plane ["," chamfer_keep] ["," chamfer_material] ")"

chamfer_source :=
    "(" coord ")" "(" coord ")"          # min/max → create a new box, then chamfer
  | ref "(" STRING ")"                   # existing brush to slice

chamfer_plane :=
    "edge" "=" STRING "," "amount" "=" NUMBER     # edge selector + inset distance (45°)
  | "edge" "+" STRING                              # shorthand: "top+north"
  | "plane" "=" "(" coord ")" "(" coord ")"        # point + normal (arbitrary angle)
  | "(" coord ")" "(" coord ")"                   # shorthand: bare (point) (normal)

chamfer_keep := "keep" "=" ("negative" | "positive" | "auto")
chamfer_material := STRING
```

To avoid bikeshedding, the design proposes **keyword-anchored** arguments in the long form and **positional** shorthand for the two most common cases. Both forms are accepted by the same parser path.

### 4.2 Concrete syntax — six use cases

| Use case | Today | Unified `chamfer()` |
|---|---|---|
| (a) Create box, chamfer one edge at 45° | `bevel((0 0 0) (128 128 128), "top+north", 32, "stone")` | `chamfer((0 0 0) (128 128 128), "top+north", 32, "stone")` |
| (b) Existing brush, chamfer at 45° | `bevel_brush(ref("b1"), "top+north", 32)` | `chamfer(ref("b1"), "top+north", 32)` |
| (c) Existing brush, arbitrary plane | `clip(ref("b1"), (64 64 32), (0 0 1), "negative")` | `chamfer(ref("b1"), plane=(64 64 32) (0 0 1), keep="negative")` |
| (d) Existing brush, 30° chamfer by edge | (not possible — user had to compute point+normal) | `chamfer(ref("b1"), edge="top+north", angle=30)` |
| (e) Create box then slice with arbitrary plane | (not possible — user had to write `box`+`clip` separately) | `chamfer((0 0 0) (128 128 128), plane=(64 64 32) (0 0 1))` |
| (f) Multi-edge chamfer (future) | (not possible) | `chamfer(ref("b1"), [("top+north", 32), ("bottom+east", 16)])` — *see §9.4, not implemented in v1* |

The shorthand (positional) forms mirror today's syntax exactly so that `bevel((min) (max), "edge", amount, "mat")` and `chamfer((min) (max), "edge", amount, "mat")` are semantically identical.

### 4.3 Argument disambiguation rules

The parser distinguishes the four plane-spec forms by inspecting the first token after `chamfer(`:

| First arg token | Form | Plane spec |
|---|---|---|
| `(` `(` coord `)` `(` coord `)` `)` (two paren-coords back to back) | create-and-chamfer (min/max) | next arg decides plane |
| `ref` `(` STRING `)` | transform-existing | next arg decides plane |
| `edge` `=` STRING | explicit plane spec (edge keyword) | edge selector |
| `plane` `=` `(` coord `)` `(` coord `)` | explicit plane spec (plane keyword) | point+normal |
| `STRING` literal (e.g. `"top+north"`) | positional shorthand: edge selector | edge selector at 45° |
| `(` coord `)` `(` coord `)` (two bare paren-coords) | positional shorthand: point+normal | arbitrary plane |

This means **every existing `bevel`/`bevel_brush`/`clip` call maps to a `chamfer` call with the same token sequence** (modulo the helper name) — which is what makes the aliasing strategy in §7 trivial.

### 4.4 Keep-side semantics

`keep` decides which side of the plane survives. Three values:

- `"negative"` (default): keep the side the normal points *away* from (i.e. `n·x + d ≤ 0`). Matches today's `clip_brush(..., keep="negative")`.
- `"positive"`: keep the side the normal points *toward* (i.e. `n·x + d ≥ 0`).
- `"auto"`: **new** — let the helper decide. For edge-selector specs, `auto` is unambiguous (the chamfer is always on the side of the edge, away from the box interior, so keep="negative" with the chamfer normal pointing outward). For point+normal specs, `auto` falls back to the current heuristic (box-center side) but emits a deprecation-style comment if the heuristic is uncertain (i.e. the center is within `1e-3 * min_dim` of the plane — the "splits in half" case in §9.1).

For the edge-selector path, `keep` is **always** `"negative"` and supplying `keep="positive"` is a hard error (the chamfer would invert the geometry — see §9.2).

### 4.5 Material semantics

Inherited unchanged from today:

- `chamfer((min) (max), "edge", amount, "mat")` — `mat` applies to all 7 faces (matches `bevel`).
- `chamfer(ref("src"), ...)` — material defaults to the source brush's dominant material (matches `clip_brush`/`bevel_brush`). Explicit material overrides all faces.
- When a future per-face material override system is added (already partially present via `face +x { mat = "..." }` syntax, parser 660–663), the chamfer face can be addressed as `face chamfer { mat = "..." }` (proposed selector — out of scope here but reserved).

### 4.6 Naming

`chamfer` was chosen over `bevel` (the better-known name in 3D modeling) because:

- `bevel` today implies "exactly 45°", and using it for arbitrary angles would silently broaden the meaning.
- `clip` today implies "arbitrary plane", and using it for 45° would be fine but loses the ergonomic edge-selector form.
- `chamfer` is the standard CAD term for "slice an edge with a plane" regardless of angle, and is unclaimed in the current DSL.
- The alternative `slice` was rejected because it suggests CSG subtraction rather than a shape transform.
- The alternative `bevel_box`/`clip_brush` pair was rejected because it preserves the bifurcation we're trying to eliminate.

---

## 5. Semantics

### 5.1 Forward operation (MapDSL → VMF)

The unified helper computes the slicing plane and then calls the existing `_split_brush_by_plane` / halfspace-intersection machinery. Concretely:

```python
def chamfer(source, plane_spec, keep="auto", material=None, angle=None):
    brush = _resolve_source(source, material)   # Box(min,max) or ref-brush
    nx, ny, nz, d = _resolve_plane(plane_spec, brush, angle)
    if keep == "auto":
        keep = _infer_keep(nx, ny, nz, d, brush, plane_spec)  # "negative" for edge-spec; heuristic for plane-spec
    return _slice_brush(brush, nx, ny, nz, d, keep, material)
```

Where:

- `_resolve_source` builds a `Brush` from `(min, max)` (calling today's `box(min, max, material)`) or returns the ref brush unchanged. This is the only place the create-vs-transform distinction lives.
- `_resolve_plane` returns the slicing plane in `n·x + d = 0` form:
  - **edge-selector path** — compute the 45° normal `(0, ±1, ±1)/√2` (or axis-permuted) from the two FACE_MAP entries (mirror of today's `bevel_brush` 2025–2029); compute the point as today (2042–2045); derive `d = -n·point`.
  - **point+normal path** — `n` = supplied normal (normalized), `d = -n·point` (mirror of today's `clip_brush` 1902–1903).
  - **edge-selector + angle path** (new) — the edge defines which two faces meet and on which side; `angle` controls the chamfer angle. The normal is computed as: project the two face normals (each ±axis) onto the plane spanned by them, rotate by `angle` from the bisector. For `angle=45` this reduces to the equal-components case.
- `_slice_brush` is a thin wrapper around today's `HalfspaceIntersection`+`ConvexHull` block (currently duplicated in `clip_brush` 1941–1966 and `bevel_brush` 2078–2103) — the consolidation **deduplicates** this code path.

#### 5.1.1 Precision preservation for the create-and-chamfer 45° case

Today's `bevel` builds the 7 faces directly (1707–1882) to avoid the halfspace/ConvexHull pipeline's float noise. To preserve C1 (bit-identical output to `bevel`), the unified helper must keep a direct-construction fast path for the specific combination:

- `chamfer_source` = `(min) (max)` (create-new-box)
- `plane_spec` = edge selector
- `angle` = `None` or `45`
- `keep` = `"auto"` or `"negative"`

In that case, the helper calls today's `bevel(min, max, edge, amount, material)` directly (the alias path described in §7.1). For every other combination (transform-existing, arbitrary angle, plane spec), it goes through the halfspace pipeline.

### 5.2 Reverse operation (VMF → MapDSL)

`recognize_chamfer` is a strict generalization of today's `recognize_bevel` + `recognize_clip`. Algorithm:

```
1. Group sides into logical faces (existing _group_sides_into_faces).
2. Reject if len(faces) > 8 (a single chamfer produces at most 7; allow 8 to
   tolerate a triangulation artifact that splits one axis face into two).
3. Partition faces into axis_faces and non_axis_faces.
4. Require len(non_axis_faces) == 1.  (Multiple non-axis faces → prism/angled_wall.)
5. The single non-axis face is the chamfer face. Compute its normal n.
6. Reject wedge diagonals: if len(axis_faces) == 5 AND 0.1 < |n.z| < 0.95 AND
   horizontal_component > 0.1, return None (matches today's recognize_clip 1650–1655).
7. Recover the box AABB from axis_faces (handling 0 or 1 missing axis face per
   axis — today's recognize_clip logic 1657–1698, refactored to also handle
   the 2-faces-missing corner-clip case described in §9.5).
8. Compute the chamfer plane parameters from the chamfer face:
     chamfer_normal = n
     chamfer_point  = centroid(chamfer_face.points)
     chamfer_d      = n · chamfer_point
9. Decide which spec form to emit:
     a. If n has exactly 1 zero component AND the two nonzero components are
        each ≈ ±0.7071 (tol 0.02) AND the chamfer face lies at a box corner
        (i.e. its 4 vertices are at the intersection of the two trimmed box
        faces and the inset line — see §5.2.1) → emit edge-selector form.
     b. Otherwise → emit point+normal form.
10. Recover the keep side (see §5.2.2 — fixes Finding #7).
11. Recover the amount (for edge-selector form) — see §5.2.3 (fixes Finding #2
    for the standalone case; the subtract-cutter case is handled separately
    in §6.3).
12. Return ChamferRec(...).
```

#### 5.2.1 Distinguishing "bevel" (45° corner chamfer) from "clip at 45°"

This is the subtle case the consolidated recognizer must get right. Both produce a chamfer face with 2 nonzero components ≈ ±0.7071. The difference:

- A `bevel` chamfer face **passes through a corner of the box AABB** (the two shifted vertices are inside the box, the two un-shifted vertices are at the corner where the two trimmed faces meet).
- A `clip` chamfer face **may or may not pass through a corner** — if the user happened to clip at 45° through a corner, it's geometrically a bevel, and emitting `bevel` is correct.

So the rule is: **emit edge-selector form iff the chamfer face passes through a box corner.** This is checked by verifying that 2 of the chamfer face's 4 vertices coincide (within tolerance) with one of the 8 box AABB corners.

If the chamfer face is at 45° but **doesn't** pass through a corner (e.g. the user clipped a 64×64×64 box with a 45° plane that slices through the middle), the recognizer emits the point+normal form. This is the correct behavior — the user's input was a `clip`, not a `bevel`, and round-tripping preserves their intent.

#### 5.2.2 Keep-side recovery (fixes Finding #7)

Today's logic (`recognize_clip` 1716–1723):

```python
box_center = midpoint(mn, mx)
keep = "negative" if n·box_center < plane_d else "positive"
```

fails when an axis face is missing because `mn`/`mx` are then reconstructed from the clip-face vertices, which don't span the full original box.

**Fix:** track which axis face is missing. For each missing axis face, the original box extended **past** the clip face on that axis — the original bound is recovered from the **other** axis faces (the ones perpendicular to the missing one). Specifically:

- If the `-x` face is missing (clipped off), the original `x_min` is `min(clip_face_x_coords)` (the clip face's projection on x). The original `x_max` comes from the surviving `+x` face. This is **today's behavior** for the 5-axis-face case (recognize_clip 1679–1685).
- If both `-x` and `+x` are missing (corner clip — see §9.5), the original `x_min`/`x_max` come from the clip face's x-extent. The "box center" for keep-side determination is then `(x_min+x_max)/2` etc.

The keep-side heuristic then runs on the **original** box center, not the post-clip AABB center. This matches today's `clip_brush` semantics (the helper decides keep based on the original box, before clipping).

When the recovered center lies within `1e-3 * min_dim` of the plane (the "splits in half" case, §9.1), the recognizer:
- emits `keep="negative"` (the default)
- emits a `// WARNING: ambiguous keep side — verify` comment so the user knows to check.

#### 5.2.3 Amount recovery for edge-selector form (fixes Finding #2 for standalone)

Today's `recognize_bevel` (1558–1564) recovers `amount` from the plane equation:

```python
amount = (expected_d_no_chamfer - chamfer_d) / sqrt(2)
```

where `expected_d_no_chamfer` is computed from the box AABB and the chamfer normal. This works correctly for standalone bevels (and is why the standalone bevel round-trips perfectly per Finding #2's first bullet).

The bug in Finding #2 is in `_try_bevel_cutter` (subtract context), where the amount is recovered from a different vertex heuristic. **That bug is in the subtract-cutter path, not the standalone recognizer.** The fix is described in §6.3.

For the standalone `recognize_chamfer`, the existing formula is retained and generalized to non-45° angles:

```python
# For edge-selector form at angle θ:
#   The chamfer face passes through the shifted corner, which is inset by
#   amount along each of the two trimmed face normals.
#   For 45°: amount_along_normal = amount * sqrt(2).
#   For arbitrary θ: amount_along_normal = amount * (cos θ + sin θ).
#   plane_d = n · (corner - amount*sum_of_face_normals)
#   Solve for amount.
```

#### 5.2.4 Distinguishing chamfer from prism (multi-non-axis-face)

`recognize_chamfer` requires `len(non_axis_faces) == 1`. A prism has ≥ 3 non-axis walls. This is the same check `recognize_clip` already does (1631–1632) and is correct.

The remaining ambiguity is a **prism that happens to have 4 of its walls axis-aligned** (e.g. a pentagonal profile where 4 of the 5 walls are axis-aligned and only 1 is diagonal). The comprehensive review §2.1 Point 5 (lines 80–81) notes the current dispatch (clip before prism) misclassifies such prisms as clips. The recommended fix is to **reorder prism before clip/chamfer**. The consolidated `recognize_chamfer` should likewise be tried **after** `recognize_prism` in the new dispatch (see §6.4).

---

## 6. Implementation Plan — File-by-File Changes

### 6.1 `brush_helpers.py`

**New function** `chamfer(source, plane_spec, keep="auto", material=None, angle=None)`.

```python
def chamfer(source, plane_spec, keep="auto", material=None, angle=None):
    """Unified slice-a-box-with-one-plane helper.

    Subsumes bevel(), clip_brush(), and bevel_brush().

    Args:
        source:     either (min, max) tuple of Coord → creates a new box
                    or a Brush (typically from ref()) → slices that brush.
        plane_spec: either ("edge", "top+north") with amount float → 45° chamfer
                    or ("plane", point, normal) → arbitrary slice
                    or ("edge", "top+north", amount, angle) → angled chamfer
        keep:       "negative" | "positive" | "auto"
        material:   optional material override
        angle:      optional chamfer angle in degrees (default 45, ignored
                    for plane-spec form)

    Returns: Brush (the chamfered solid).

    Dispatch:
        - create-and-45°-chamfer:  delegates to bevel() for bit-exact output.
        - transform-existing-45°:  delegates to bevel_brush().
        - arbitrary plane:         delegates to clip_brush().
        - arbitrary angle:         new path (computes normal, calls _slice).
    """
```

The dispatch matrix:

| `source` | `plane_spec` | `angle` | Delegates to |
|---|---|---|---|
| `(min, max)` | edge selector + amount | `None` or `45` | `bevel(min, max, edge, amount, material)` |
| `Brush` | edge selector + amount | `None` or `45` | `bevel_brush(brush, edge, amount, material)` |
| `Brush` | point + normal | (ignored) | `clip_brush(brush, point, normal, keep, material)` |
| `(min, max)` | point + normal | (ignored) | `clip_brush(box(min,max,material), point, normal, keep, material)` |
| `Brush` | edge selector + amount | `θ ≠ 45` | **new**: compute angled normal, call `_slice_brush` |
| `(min, max)` | edge selector + amount | `θ ≠ 45` | **new**: build box, then call the angled path above |

The `_slice_brush` helper is the extracted common pipeline (HalfspaceIntersection + ConvexHull) currently inlined in `clip_brush` and `bevel_brush`. Extracting it is a pure refactor with no behavior change.

**Alias functions** `bevel`, `bevel_brush`, `clip_brush` retained as thin wrappers (see §7.2). New `chamfer` registered in `HELPERS`:

```python
HELPERS = {
    ...
    "bevel": bevel,           # alias for chamfer(min,max,edge,amount,mat)
    "clip": clip_brush,       # alias for chamfer(ref,plane,keep,mat)
    "bevel_brush": bevel_brush,  # alias for chamfer(ref,edge,amount,mat)
    "chamfer": chamfer,       # unified form
    ...
}
```

### 6.2 `parser.py`

Three small changes:

1. **Add `"chamfer"` to the multi-brush dispatch lists** at parser.py:181–186 and 672–678 (alongside `'clip'`, `'bevel_brush'`). This makes `chamfer(...)` parse as a top-level transform statement.

2. **Add a keyword-argument parser** for the new `keep=`, `angle=`, `plane=`, `edge=` forms. Today `_parse_helper_args` (764+) only handles positional args. A new `_parse_kwargs` extension is needed:

```python
def _parse_helper_args_with_kwargs(self) -> tuple[list, dict]:
    """Parse positional args + keyword args: foo(a, b, key=val, key2=val2)."""
    args = []
    kwargs = {}
    while self.peek().type != TokenType.RPAREN:
        # Detect "IDENT =" pattern → keyword arg
        if (self.peek().type == TokenType.IDENT
                and self.peek(1).type == TokenType.EQUALS):
            key = self.advance().value
            self.advance()  # consume '='
            val = self._parse_single_value()
            kwargs[key] = val
        else:
            args.append(self._parse_single_value())
        if self.peek().type == TokenType.COMMA:
            self.advance()
        else:
            break
    return args, kwargs
```

3. **Update `parse_multi_brush_helper` (948+)** to pass kwargs through to the helper. The simplest approach: helpers that don't accept `**kwargs` simply ignore them; `chamfer` accepts them explicitly.

### 6.3 `vmf_to_mapdsl.py` — recognizers and cutters

**Replace** `recognize_bevel` and `recognize_clip` with a single `recognize_chamfer` per §5.2. The dataclass:

```python
@dataclass
class ChamferRec:
    """Result of successful chamfer recognition (subsumes BevelRec + ClipRec)."""
    min: tuple
    max: tuple
    source_is_box: bool          # True = create-and-chamfer; False = transform-existing
    plane_form: str              # "edge" or "point_normal"
    # edge-selector form:
    edge: Optional[str] = None   # "top+north"
    amount: Optional[float] = None
    angle: Optional[float] = 45.0  # degrees, defaults to 45 for edge form
    # point+normal form:
    point: Optional[tuple] = None
    normal: Optional[tuple] = None
    keep: str = "negative"
    material: str = ""
```

`source_is_box` is recovered by checking whether the brush's faces match the `box()` helper's exact side structure on the untrimmed faces — essentially, if the 6 (or 5) axis-aligned faces form a closed axis-aligned AABB and the chamfer face's material equals the dominant material, it's a create-and-chamfer; if there's evidence of an earlier transform (e.g. per-face material variation, or the AABB doesn't line up with the chamfer plane passing through a corner), it's a transform-existing. In practice, **`source_is_box=True` is emitted whenever the edge-selector form is recovered** (because bevel-style output always has `source_is_box=True`), and `source_is_box=False` whenever the point+normal form is recovered (because clip-style input is the more general case). This matches today's `recognize_bevel`→bevel vs `recognize_clip`→box+clip distinction.

**Cutter classifier:** replace `_try_bevel_cutter` + `_try_clip_cutter` with a single `_try_chamfer_cutter`. The amount-recovery bug (Finding #2) is fixed by **identifying the chamfer face explicitly** (the face at 45° with 2 nonzero components ≈ ±0.7071) and using its vertices — not the fragment's diagonal face — to recover the inset distance:

```python
def _try_chamfer_cutter(faces, gap_min, gap_max, parent_min, parent_max):
    # 1. Among `faces`, find the one whose normal has 2 nonzero components
    #    each ≈ ±0.7071 (tol 0.02). That's the chamfer face.
    chamfer_face = _find_45deg_face(faces)
    if chamfer_face is None:
        # Fall back to arbitrary-angle: any non-axis face with len(nonzero) == 2.
        chamfer_face = _find_two_nonzero_face(faces)
    if chamfer_face is None:
        return None
    # 2. Recover cutter AABB by extending gap to parent boundary on the
    #    chamfered axes (today's logic, lines 2642–2690).
    # 3. Recover amount: find the 2 vertices of the chamfer face that are
    #    NOT at the cutter boundary (the "shifted" vertices). Distance from
    #    the cutter boundary to either shifted vertex = amount.
    #    (Today's bug picked the FARTHEST vertex from the boundary, which
    #     on subtract output is the opposite corner of the chamfer face
    #     — the full cutter width — not the shifted inset.)
    #    FIX: pick the vertex CLOSEST to the boundary along the chamfer
    #    normal direction.
    boundary_vertex, shifted_vertex = _pair_chamfer_vertices(chamfer_face, cutter_bounds)
    amount = abs(boundary_vertex - shifted_vertex) projected onto chamfer normal
    return ChamferCutter(min=cutter_min, max=cutter_max,
                         edge=edge, amount=amount, angle=angle,
                         point=..., normal=..., keep=...)
```

**Emitter:** replace `_emit_bevel` and `_emit_clip` with `_emit_chamfer`:

```python
def _emit_chamfer(self, solid, rec: ChamferRec, name, indent, is_detail=False):
    if rec.source_is_box and rec.plane_form == "edge":
        # Today's bevel() form — create-and-chamfer
        parts = [f"chamfer(({self._fmt_pt(rec.min)}) ({self._fmt_pt(rec.max)})",
                 f' "{rec.edge}"', f" {_fmt_float(rec.amount)}"]
        if rec.angle and abs(rec.angle - 45) > 0.1:
            parts.append(f" angle={_fmt_float(rec.angle)}")
        if rec.material:
            parts.append(f' "{rec.material}"')
        return self._wrap_brush(parts, name, indent, is_detail)

    if rec.plane_form == "edge":
        # transform-existing at 45°
        # emit a source box + chamfer(ref, edge, amount)
        ...
    # point+normal form
    ...
```

For backward compatibility, the emitter can be configured (`legacy_emit=True`) to emit `bevel(...)` / `clip(...)` syntax instead of `chamfer(...)`. This is controlled by a new `MapDSLEmitter` flag, defaulting to `legacy_emit=False` (emit unified form).

### 6.4 Dispatch reorder (per comprehensive review §2.1 Point 5)

The new `emit_solid` dispatch order:

1. displacement
2. cylinder
3. wedge
4. angled_wall
5. **prism** ← moved UP from after clip (was 7th, now 5th)
6. **chamfer** ← replaces bevel+clip (6th)
7. box
8. raw

Rationale (per review §2.1 Point 5): a prism with an axis-aligned majority of walls (e.g. pentagonal profile with 4 axis walls + 1 diagonal) would otherwise be misclassified as a chamfer. Trying prism first ensures the multi-non-axis-face case is claimed by prism before chamfer's single-non-axis-face check rejects it.

### 6.5 `ast_nodes.py` — no changes

Per constraint C4. The unified helper is dispatched by name from `HELPERS`, exactly as `clip` and `bevel_brush` are today. The `Brush.helper_params` dict (already present, line 50) is sufficient to carry any per-instance metadata (e.g. `_chamfer_keep`, `_chamfer_angle`) that the emitter needs.

### 6.6 `emitter.py` — minimal changes

The forward emitter (MapDSL → VMF) processes Brush sides generically and doesn't special-case bevel/clip today (only the rotated-side grid-snap exemption at lines 380–404, which already mentions bevel/clip by name in a comment). The only required change is updating that comment to mention `chamfer`.

---

## 7. Migration Path

### 7.1 Aliases (backward compatibility)

`bevel`, `clip_brush`, and `bevel_brush` remain in `HELPERS` as thin wrappers:

```python
def bevel(min_coord, max_coord, edge, amount=16.0, material="concrete/concretewall001a"):
    import warnings
    warnings.warn("bevel() is deprecated; use chamfer((min) (max), \"edge\", amount, \"mat\")",
                  DeprecationWarning, stacklevel=2)
    return chamfer(source=(min_coord, max_coord),
                  plane_spec=("edge", edge, amount),
                  keep="auto", material=material, angle=45)

def clip_brush(brush, point, normal, keep="negative", material=None):
    return chamfer(source=brush, plane_spec=("plane", point, normal),
                  keep=keep, material=material)

def bevel_brush(brush, edge, amount=16.0, material=None):
    return chamfer(source=brush, plane_spec=("edge", edge, amount),
                  keep="auto", material=material, angle=45)
```

Each wrapper issues a `DeprecationWarning` so users see the migration nudge but existing scripts continue to work.

`clip` (the parser-level alias for `clip_brush` in the HELPERS table at line 2129) is preserved.

### 7.2 Round-trip output strategy

When the reverse converter emits MapDSL for an existing VMF, it should emit **unified `chamfer(...)`** syntax by default. Existing `.vmdsl` files written with `bevel(...)`/`clip(...)`/`bevel_brush(...)` will round-trip through the VMF and come back as `chamfer(...)` — this is intentional (the consolidation's whole point).

Users who need byte-stable output (e.g. for diffing against golden files) can pass `--legacy-emit` to the reverse converter, which emits the old form. The flag is available immediately, and the default flips to unified in a future release.

### 7.3 Migration tooling

A one-shot migration script `tools/migrate_bevel_clip_to_chamfer.py` (out of scope to write here, but specified):

- Reads a `.vmdsl` file
- Replaces `bevel((min) (max), "edge", amount, "mat")` → `chamfer((min) (max), "edge", amount, "mat")`
- Replaces `bevel_brush(ref("X"), "edge", amount, "mat")` → `chamfer(ref("X"), "edge", amount, "mat")`
- Replaces `clip(ref("X"), (p), (n), "keep", "mat")` → `chamfer(ref("X"), plane=(p) (n), keep="keep", "mat")`
- Comments out (does not delete) the old line above the new one, for review.

### 7.4 Test plan (non-regression)

The existing test corpus at `/home/clare/aistuff/projects/MapDSL/tests/` includes `bevel_*.vmf`, `clip_*.vmf`, `subtract_bevel*`, `subtract_clip*`. The consolidation must not break any of these. Concretely:

| Test category | Expectation |
|---|---|
| `bevel_*` standalone round-trip | passes; output now uses `chamfer((min) (max), "edge", amount, "mat")` |
| `clip_*` standalone round-trip | passes; output now uses `chamfer(ref("src"), plane=(p) (n), keep=...)` |
| `subtract_bevel*` (Finding #2) | **now passes** (chamfer-cutter amount recovery fixed) |
| `subtract_clip*` | passes (unchanged) |
| `clip_keep_positive` | passes (keep="positive" preserved) |
| `clip_corner_2_faces_removed` (today: rejects) | **now passes** (§9.5 corner-clip handling added) |
| `bevel_amount_0_5`, `bevel_amount_half_min_dim` | pass (alias delegates to same path) |
| goldrush/koth_king FPs (player-clip triangular brushes) | still rejected (the chamfer recognizer's "exactly 1 non-axis face" check rejects them, same as today) |

New tests to add:

| Test name | Verifies |
|---|---|
| `chamfer_edge_45_create` | chamfer((min)(max), "top+north", 32) bit-identical to bevel(...) |
| `chamfer_edge_45_transform` | chamfer(ref, "top+north", 32) bit-identical to bevel_brush(ref, ...) |
| `chamfer_plane` | chamfer(ref, plane=(p)(n)) bit-identical to clip(ref, p, n) |
| `chamfer_edge_30deg` | chamfer(ref, "top+north", 32, angle=30) — new capability |
| `chamfer_split_in_half_warning` | §9.1 — emits comment |
| `chamfer_amount_too_big` | §9.2 — error raised |
| `chamfer_recognize_45deg_not_at_corner` | §5.2.1 — emits point+normal form, not edge form |
| `chamfer_recognize_corner_clip` | §9.5 — corner clip (2 axis faces removed) now recognized |

---

## 8. Forward Compiler Changes — Summary

| File | Lines changed | Nature |
|---|---|---|
| `brush_helpers.py` | ~+120 / -0 | new `chamfer()` + extracted `_slice_brush` + 3 alias wrappers; `bevel`/`clip_brush`/`bevel_brush` retained as wrappers |
| `parser.py` | ~+40 / -2 | add `chamfer` to dispatch lists; new kwarg parser; pass kwargs to helper |
| `vmf_to_mapdsl.py` | ~+150 / -250 | replace `recognize_bevel`+`recognize_clip` with `recognize_chamfer`; replace `_try_bevel_cutter`+`_try_clip_cutter` with `_try_chamfer_cutter`; replace `_emit_bevel`+`_emit_clip` with `_emit_chamfer`; reorder prism before chamfer |
| `ast_nodes.py` | 0 | no changes (per constraint C4) |
| `emitter.py` | ~+2 / -2 | update rotated-side comment to mention `chamfer` |

Net: +312 / -254 lines, a roughly flat refactor that **reduces** the recognizers from 2 to 1 and the cutter classifiers from 2 to 1, fixing two known bugs (Finding #2, Finding #7) as a side effect.

---

## 9. Edge Cases

### 9.1 Chamfer plane passes through the box center (splits it in half)

**Today:** `clip_brush` handles this via the `linprog` fallback (lines 1922–1939) — if the centroid is on the boundary, it finds a strictly interior point with `linprog(c=0, A_ub=halfspaces, b_ub=b_ub - 0.1)`. The chamfer succeeds and produces a valid half-box.

**Unified chamfer:** same `linprog` path is used. The only behavioral addition is that `recognize_chamfer` emits a `// WARNING: ambiguous keep side — verify` comment when the recovered box center is within `1e-3 * min_dim` of the chamfer plane (the "splits in half" condition), because in that case `keep="negative"` vs `keep="positive"` is a user-intent question the recognizer can't answer from geometry alone.

**User-facing behavior:** no change — the chamfer succeeds. The warning is informational.

### 9.2 Chamfer amount exceeds the box dimension (cuts through to the opposite face)

**Today:** `bevel` raises a `ValueError` indirectly (the shift_corner computation produces negative-length face edges, which `make_side` rejects). `clip_brush` succeeds (the ConvexHull handles it) but produces a degenerate sliver.

**Unified chamfer:**

- Edge-selector form: hard error if `amount > min_dim / 2` (today's `recognize_bevel` cap at line 1570 is `min_dim/2 + 1.0`; the forward helper should enforce `min_dim/2`). The error message is `chamfer: amount {amount} exceeds half the minimum box dimension {min_dim/2} — chamfer would invert the geometry`.
- Point+normal form: no check (the user can clip wherever they want; if the result is empty, `_halfspaces_to_brush` returns `None` and `chamfer` returns the source brush unchanged, matching today's `clip_brush` behavior at line 1939).

### 9.3 Multi-edge chamfers (2+ edges simultaneously)

**Out of scope for v1.** The design **does not preclude** it:

- The `plane_spec` argument is structured to accept a list: `plane_spec=[("edge", "top+north", 32), ("edge", "bottom+east", 16)]`. The v1 parser accepts only a single plane; v2 would extend this to a list and apply each slice in sequence (which is mathematically `clip(clip(brush, p1, k1), p2, k2)` — already expressible today via nested `clip` calls).
- The reverse recognizer v1 requires `len(non_axis_faces) == 1` and explicitly rejects multi-chamfer solids (they fall through to raw or, eventually, to a future `multi_chamfer` recognizer).

### 9.4 Interaction with the CSG subtract cutter classifier

The `_classify_gap_cutters` dispatcher (3182–3217) currently tries bevel, then clip, then angled_wall, then prism, then falls back to box. After consolidation:

```
1. _try_chamfer_cutter   (1 non-axis face, any angle)  ← subsumes bevel + clip
2. _try_angled_wall_cutter
3. _try_prism_cutter
4. BoxCutter fallback
```

The chamfer cutter is the unified form. The amount-recovery bug (Finding #2) is fixed inside `_try_chamfer_cutter` by the vertex-pairing fix described in §6.3.

### 9.5 Corner clip (clip plane removes 2 axis faces)

**Today:** `recognize_clip` requires `len(axis_faces) >= 5` (line 1628). A corner clip that removes both `+x` and `+y` faces produces 4 axis faces + 1 chamfer = 5 faces, which **barely** passes the count check, but the AABB recovery code (1657–1698) only handles 0 or 1 missing axis face per axis — if both `+x` and `+y` are missing, the `pos` list for x is empty AND the `pos` list for y is empty, and the code falls into the `else: return None` branch at 1692.

**Unified chamfer fix:** extend the AABB recovery to handle 2 missing axis faces:

```python
# For each axis, if both + and - are missing, recover both mn[i] and mx[i]
# from the chamfer face's vertex extent on that axis.
elif not pos and not neg:
    coords_i = [float(p[i]) for p in chamfer_face.points]
    if not coords_i:
        return None
    mn[i] = min(coords_i)
    mx[i] = max(coords_i]
```

This recognizes corner clips. The keep-side recovery (§5.2.2) then uses the reconstructed AABB center.

### 9.6 Degenerate plane (zero normal)

`chamfer(..., plane=(0 0 0) (0 0 0))` — raise `ValueError("chamfer: plane normal must be non-zero")`. Today's `clip_brush` would silently succeed (the halfspace with zero normal is a no-op) and return the source brush unchanged — the unified helper makes this an explicit error.

### 9.7 Chamfer face coincides with an existing box face (no-op slice)

`chamfer(ref("box"), plane=(0 0 128) (0 0 1))` where the box's top face is already at z=128. The slice plane == the existing face. Result: the source brush unchanged (ConvexHull deduplicates the coincident plane). Behavior matches today's `clip_brush`. No special handling needed.

### 9.8 Negative amount in edge-selector form

`chamfer((min) (max), "top+north", -32)` — today's `bevel` would silently produce a chamfer that bulges outward (extending past the box). The unified helper raises `ValueError("chamfer: amount must be non-negative")`.

### 9.9 Edge selector specifies the same axis twice

`chamfer(ref("b"), "top+bottom", 32)` — today's `bevel` raises `ValueError("edge must be on two different axes")` (line 1742). Unified chamfer inherits this check.

### 9.10 Source brush is non-convex

`_brush_to_halfspaces` already returns `(None, None)` for non-convex input (the centroid-orientation step at 1008–1009 produces inconsistent signs). Unified chamfer inherits this — it returns the source brush unchanged, matching today's `clip_brush`/`bevel_brush` behavior.

---

## 10. Risks & Open Questions

### 10.1 Risk: keyword-arg parser is new syntax

The parser currently only supports positional helper args. Adding `key=value` syntax is a small grammar extension but it touches `_parse_helper_args` (764+) which is shared by every helper. The change must be **additive** (positional args still work) and must not introduce ambiguity with the existing `attr = value` brush-block syntax (parser 644–658, where `mat = "..."` is an attribute, not a function arg). The disambiguation: keyword args appear **only inside `(...)`**, while brush-block attributes appear **only inside `{ ... }`**. The parser context already distinguishes these.

**Mitigation:** ship the kwarg parser behind a feature flag for one release, default-on only for `chamfer`.

### 10.2 Risk: `recognize_chamfer` rejects something today's recognizers accept

The strictest check in `recognize_bevel` is `len(faces) == 7` (exactly 7). `recognize_clip` is `>= 7`. Unified `recognize_chamfer` proposes `<= 8` (allowing for a triangulation artifact that splits one axis face). If real maps produce chamfer solids with 9+ faces (e.g. due to VBSP tessellation), the recognizer would reject them. **Mitigation:** run the consolidated recognizer against the existing test corpus (goldrush, koth_king, snakewater) before merging; if any standalone chamfer has >8 faces, raise the cap to 10 and add a comment explaining the tessellation source.

### 10.3 Risk: emit form changes break golden-file diffs

Users with golden `.vmdsl` files (e.g. for regression testing) will see all `bevel(...)`/`clip(...)` lines replaced with `chamfer(...)` on the next reverse-converter run. **Mitigation:** the `--legacy-emit` flag (§7.2) preserves the old form. Document this in the release notes.

### 10.4 Open question: should `chamfer` accept a `Brush` produced by another helper?

Today `clip(ref("X"))` requires X to be a named brush. The unified helper should also accept `clip(box((0 0 0) (128 128 128)))` — i.e. an inline helper call producing a Brush, not just a ref. This is already supported by today's `_resolve_ref` mechanism (parser 1011–1012) for inline brush expressions, but `clip_brush`'s signature doesn't accept the result directly. The unified helper's `source` parameter should accept either `(min, max)` or a `Brush` (from any source, including inline). **This is a minor ergonomic improvement, not a behavior change**, and is included in v1.

### 10.5 Open question: per-face material on the chamfer face

Today's `bevel`/`clip` apply one material to all faces. Users wanting a different material on the chamfer face have no recourse except post-hoc face-override blocks. The unified helper **could** accept `chamfer_face_material="..."` as an optional kwarg. **Decision: defer to v2.** The v1 helper applies one material uniformly; per-face material is handled by the existing `face chamfer { mat = "..." }` syntax (proposed selector, see §4.5).

### 10.6 Open question: angle direction sign

When the user specifies `angle=30` for an edge-selector chamfer, does the chamfer lean "inward toward the box" (cutting more from one face) or "outward toward the corner" (cutting more from the other)? **Decision:** the chamfer leans **symmetrically** — the angle is measured from the bisector of the two face normals, so `angle=45` produces an equal-components chamfer (today's bevel), `angle=30` produces a chamfer that cuts 30° from one face and 60° from the other. The user specifies which face gets the steeper cut by the order in the edge selector: `"top+north"` → `top` is the shallow face (30° from `top`'s normal), `north` is the steep face (60°). This is the natural convention and matches CAD chamfer semantics.

---

## 11. Implementation Phasing

A four-phase rollout minimizes risk:

### Phase A — Pure refactor (no behavior change)
- Extract `_slice_brush` from `clip_brush` and `bevel_brush` (deduplicate the HalfspaceIntersection pipeline).
- Verify all existing tests still pass.
- No new syntax.

### Phase B — Add unified helper (additive)
- Implement `chamfer()` in `brush_helpers.py` with dispatch matrix per §6.1.
- Add `chamfer` to parser dispatch lists.
- Add kwarg parser (`_parse_helper_args_with_kwargs`).
- Add tests for the new `chamfer()` calls.
- `bevel`/`clip`/`bevel_brush` still work as today (no deprecation warning yet).

### Phase C — Unified recognizer
- Implement `recognize_chamfer` per §5.2.
- Implement `_try_chamfer_cutter` per §6.3 (fixes Finding #2).
- Implement keep-side recovery fix per §5.2.2 (fixes Finding #7).
- Reorder dispatch: prism before chamfer (§6.4).
- Replace `recognize_bevel`/`recognize_clip` and `_try_bevel_cutter`/`_try_clip_cutter` with the unified versions (delete the old code).
- Update `_emit_bevel`/`_emit_clip` → `_emit_chamfer`.
- Verify all existing tests still pass, plus the new chamfer tests.

### Phase D — Migration & deprecation
- Add `DeprecationWarning` to `bevel`/`clip`/`bevel_brush` wrappers.
- Add `--legacy-emit` flag to reverse converter.
- Update `MAPDSL_GUIDE.md` to recommend `chamfer` over the aliases.
- Provide the migration script (§7.3).

Phases A, B, C are independently mergeable. Phase D is a documentation/UX release.

---

## 12. Appendix A — Side-by-side comparison

### Before (current)

```mapdsl
// Create a beveled box
brush "wall1" {
    bevel((0 0 0) (128 128 128), "top+north", 32, "stone")
}

// Bevel an existing brush
brush "wall2" { box((0 0 0) (128 128 128)) mat = "stone" }
bevel_brush(ref("wall2"), "top+north", 32) as "wall2_bev"

// Clip an existing brush
brush "wall3" { box((0 0 0) (128 128 128)) mat = "stone" }
clip(ref("wall3"), (64 64 32), (0 0 1), "negative") as "wall3_clip"
```

### After (unified)

```mapdsl
// Create a beveled box
brush "wall1" {
    chamfer((0 0 0) (128 128 128), "top+north", 32, "stone")
}

// Bevel an existing brush
brush "wall2" { box((0 0 0) (128 128 128)) mat = "stone" }
chamfer(ref("wall2"), "top+north", 32) as "wall2_bev"

// Clip an existing brush
brush "wall3" { box((0 0 0) (128 128 128)) mat = "stone" }
chamfer(ref("wall3"), plane=(64 64 32) (0 0 1), keep="negative") as "wall3_clip"

// New: 30° chamfer by edge selector
chamfer(ref("wall2"), "top+north", 32, angle=30) as "wall2_30"

// New: create-and-clip in one statement
chamfer((0 0 0) (128 128 128), plane=(64 64 32) (0 0 1), "stone") as "wall4"
```

---

## 13. Appendix B — Recognizer pseudocode (full)

```python
def recognize_chamfer(solid) -> Optional[ChamferRec]:
    faces = _group_sides_into_faces(solid.sides)
    if not (5 <= len(faces) <= 8):
        return None

    axis_faces, non_axis_faces = partition(faces)
    if len(non_axis_faces) != 1:
        return None  # multi-non-axis → prism/angled_wall territory
    chamfer_face = non_axis_faces[0]
    cn = chamfer_face.normal

    # Wedge-diagonal rejection (today's recognize_clip 1650-1655)
    if len(axis_faces) == 5 and 0.1 < abs(cn[2]) < 0.95:
        horiz = math.sqrt(cn[0]**2 + cn[1]**2)
        if horiz > 0.1:
            return None  # looks like a wedge diagonal

    # Recover box AABB (handles 0, 1, or 2 missing axis faces per axis)
    mn, mx, missing_per_axis = _recover_aabb(axis_faces, chamfer_face)
    if mn is None or mx is None:
        return None
    if any(mx[i] - mn[i] < 1.0 for i in range(3)):
        return None

    # Decide form: edge-selector (45° corner chamfer) vs point+normal
    is_45 = (sum(1 for c in cn if abs(c) < 0.05) == 1
             and all(abs(abs(c) - 0.70710678) < 0.02
                     for c in cn if abs(c) >= 0.05))
    passes_corner = _chamfer_face_passes_through_box_corner(chamfer_face, mn, mx)
    use_edge_form = is_45 and passes_corner

    # Keep-side recovery (FIX for Finding #7)
    # Use the ORIGINAL box center, not the post-clip AABB center.
    # The original center is the midpoint of the recovered mn/mx.
    box_center = [(mn[i] + mx[i]) / 2 for i in range(3)]
    n_dot_center = sum(cn[i] * box_center[i] for i in range(3))
    chamfer_d = chamfer_face.plane_d
    if abs(n_dot_center - chamfer_d) < 1e-3 * min(mx[i]-mn[i] for i in range(3)):
        keep = "negative"  # default; emit warning comment
        ambiguous_keep = True
    else:
        keep = "negative" if n_dot_center < chamfer_d else "positive"
        ambiguous_keep = False

    mat = _dominant_material(solid.sides)

    if use_edge_form:
        # Recover edge selector from chamfer normal (today's recognize_bevel 1499-1541)
        edge = _recover_edge_selector(cn)
        amount = _recover_amount_45(chamfer_face, mn, mx, edge)
        if amount < 0.5 or amount > min(mx[i]-mn[i] for i in range(3)) / 2:
            return None
        return ChamferRec(
            min=mn, max=mx, source_is_box=True,
            plane_form="edge", edge=edge, amount=amount, angle=45.0,
            keep="negative", material=mat,
        )
    else:
        # Point+normal form
        clip_point = _centroid(chamfer_face.points)
        return ChamferRec(
            min=mn, max=mx, source_is_box=False,
            plane_form="point_normal",
            point=clip_point, normal=tuple(cn),
            keep=keep, material=mat,
        )
```

---

## 14. Appendix C — Concrete files to modify

| File | Function/section | Action |
|---|---|---|
| `brush_helpers.py:1707-1882` | `bevel()` | wrap with deprecation warning; delegate to `chamfer()` |
| `brush_helpers.py:1885-1966` | `clip_brush()` | wrap; delegate to `chamfer()` |
| `brush_helpers.py:1969-2103` | `bevel_brush()` | wrap; delegate to `chamfer()` |
| `brush_helpers.py:918-963` | `_split_brush_by_plane` | keep; called by `_slice_brush` |
| `brush_helpers.py:966-1011` | `_brush_to_halfspaces` | keep (shared) |
| `brush_helpers.py:1014-1128` | `_halfspaces_to_brush` | keep (shared) |
| `brush_helpers.py:2108-2136` | `HELPERS` registry | add `"chamfer": chamfer` |
| `brush_helpers.py` (new) | `chamfer()` + `_slice_brush()` | add |
| `parser.py:181-186` | multi-brush dispatch list | add `'chamfer'` |
| `parser.py:401` | reserved keywords list | add `'chamfer'` |
| `parser.py:672-678` | in-brush-block guard list | add `'chamfer'` |
| `parser.py:986` | transform consume list | add `'chamfer'` |
| `parser.py:764+` | `_parse_helper_args` | extend to `_parse_helper_args_with_kwargs` |
| `vmf_to_mapdsl.py:1406-1580` | `BevelRec`, `recognize_bevel` | replace with `ChamferRec` / `recognize_chamfer` |
| `vmf_to_mapdsl.py:1587-1733` | `ClipRec`, `recognize_clip` | fold into `recognize_chamfer` |
| `vmf_to_mapdsl.py:2588-2722` | `_try_bevel_cutter` | replace with `_try_chamfer_cutter` (fixes Finding #2) |
| `vmf_to_mapdsl.py:2725-2753` | `_try_clip_cutter` | fold into `_try_chamfer_cutter` |
| `vmf_to_mapdsl.py:2231-2255` | `BevelCutter`, `ClipCutter` dataclasses | replace with `ChamferCutter` |
| `vmf_to_mapdsl.py:3182-3217` | `_classify_gap_cutters` | reorder: chamfer first, then angled_wall, prism, box |
| `vmf_to_mapdsl.py:3444-3588` | `MapDSLEmitter.emit_solid` | reorder: prism before chamfer; replace bevel+clip dispatch with single chamfer dispatch |
| `vmf_to_mapdsl.py:3703-3753` | `_emit_bevel`, `_emit_clip` | replace with `_emit_chamfer` |
| `vmf_to_mapdsl.py:3824-3906` | `_emit_cutter_brush` | add `ChamferCutter` branch (subsumes Bevel + Clip branches) |
| `vmf_to_mapdsl.py:3469-3478` | stats dict | replace `'bevel'`/`'clip'` keys with `'chamfer'` (keep old keys as aliases summing into chamfer) |
| `emitter.py:380-404` | rotated-side grid-snap exemption comment | update to mention `chamfer` |
| `ast_nodes.py` | — | **no changes** (per constraint C4) |

---

## 15. Sync points

This document is synced to the bridge at:

```
/home/clare/aistuff/projects/MapDSL/research/bevel_clip_consolidation/design.md
```

Source-of-truth local copy:

```
/home/z/my-project/scripts/bevel_clip_consolidation_design.md
```

Next actions for the implementer (separate task):

1. **Phase A** (refactor): extract `_slice_brush`, run tests, merge.
2. **Phase B** (additive): implement `chamfer()` + kwarg parser + tests, merge.
3. **Phase C** (consolidate): replace recognizers, fix Finding #2 and #7, reorder dispatch, merge.
4. **Phase D** (deprecate): add warnings, `--legacy-emit` flag, migration script, docs.

Each phase is independently mergeable and independently revertable if regression is found.
