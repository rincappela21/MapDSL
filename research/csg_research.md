# CSG Research: Constructive Solid Geometry for VMF Brushes

**Task ID:** CSG-RESEARCH
**Agent:** general-purpose (research)
**Date:** 2026-09-14
**Target codebase:** MapDSL compiler — `src/brush_helpers.py` (stubs: `subtract`, `intersect`, `union`, `hull`) and `preview/vmf_mesh.py` (working plane→mesh pipeline).

---

## 1. Executive Summary

VMF brushes are convex polyhedra represented as a list of **half-space** inequalities
(one per `Side`, each `Side` carrying 3 plane points). Because the input brushes are
already convex and the Source engine requires convex output, we should **avoid general
mesh-based CSG libraries** (pycsg / csg.js BSP trees, trimesh boolean ops via Blender/Manifold)
and instead implement CSG directly on the **half-space representation**, reusing the
existing `scipy.spatial.HalfspaceIntersection` + `ConvexHull` machinery already in
`vmf_mesh.py`.

The recommended mapping is:

| Operation | Approach | Output |
|-----------|----------|--------|
| `intersect(A,B)` | Union of half-space sets → re-derive vertices via `HalfspaceIntersection` | 1 convex brush (or empty) |
| `subtract(A,B)` | Iterate B's faces; **split** A's working brush by each face plane; commit the "outside" piece, keep the "inside" piece for the next face; discard what survives all faces | ≤ `n_faces(B)+1` convex brushes |
| `union(A,B)` | Passthrough `[A, B]` (already correct for VMF) | 2 brushes (or 1 if one contains the other) |
| `hull(A,B)` | `ConvexHull` on the combined vertex set of A and B → extract facets → planes | 1 convex brush |

The single new primitive required is **`clip_convex_brush(brush, plane, keep)`** — a
Sutherland–Hodgman-style 3D clipper that splits a convex brush against a single plane,
returning the part on the requested side. `intersect` and `subtract` are both built on it.
Vertex↔plane conversion already exists in `vmf_mesh.py` (`_sides_to_halfspaces`,
`solid_to_mesh`); we only need to add the inverse `mesh_to_sides` (facets → 3 point
planes), which `ConvexHull.equations` + a dedup step provides for free.

This keeps the implementation ~150 lines of pure-Python + numpy, depends only on scipy
+ trimesh (already imported), guarantees convex output, and matches the algorithm
Source's own Hammer uses for the "Carve" command.

---

## 2. Algorithm: Sutherland–Hodgman 3D Clipping

### 2.1 Background

The classic Sutherland–Hodgman algorithm clips a *subject polygon* against a *convex
clip window*, processing one clip edge at a time. Each edge defines a half-plane; the
subject polygon's vertex list is walked and every edge that crosses the half-plane
boundary produces an intersection vertex. The output is the subject polygon truncated
to the inside of that half-plane. Repeating for every clip edge yields the final clipped
polygon. The Wikipedia article describes the 2-D case; the algorithm generalises to 3-D
unchanged when the "clip window" is a single plane (a half-space): the subject becomes a
convex polyhedron and we clip against one half-space at a time.

References (verified via web search, JSON saved under `scripts/csg_search/`):

* Wikipedia, "Sutherland–Hodgman algorithm" — reentrant polygon clipping against convex
  windows; extends naturally to plane-faced volumes in 3-D.
* Reentrant polygon clipping, *Comm. ACM* (Sutherland & Hodgman 1974) — original paper,
  already framed for clipping polygons against irregular convex plane-faced volumes in
  3-D.
* Notus CFD docs, "Polyhedron clipping" — recommends Sugihara's algorithm for clipping a
  convex polyhedron with a half-space (robust version of the same idea).
* Math StackExchange, "clipping a convex N-polygon creates ≤ N+1 vertices" — proves the
  cardinality bound that motivates using vertex lists (not face lists) as the working
  representation.

### 2.2 Two equivalent working representations

For a convex polyhedron there are two convenient internal representations, and the
clipping step looks different in each:

**(a) Half-space list.** `H = [(nᵢ, dᵢ)]` with interior `{x : nᵢ·x + dᵢ ≤ 0 ∀i}`.
Clipping against a new plane `p = (n, d)` keeping the *inside* is literally just
`H' = H ∪ {p}` — a one-line append. Vertices are then re-derived by
`HalfspaceIntersection(H', interior_point)`. This is the representation already used by
`vmf_mesh._sides_to_halfspaces`.

**(b) Vertex list.** `V = [vⱼ]` ordered so that consecutive vertices form edges (or,
more conveniently, a trimesh `Trimesh` carrying `vertices` + `faces`). Clipping against
plane `p` walks each edge `e = (vₐ, v_b)`:

```
d_a = signed_dist(vₐ, p)      # >0 outside, <0 inside, ==0 on plane
d_b = signed_dist(v_b, p)
if d_a < 0 and d_b < 0:        # both inside -> keep v_b
    out.append(v_b)
elif d_a < 0 <= d_b:           # inside -> outside -> emit intersection only
    out.append(lerp(vₐ, v_b, d_a / (d_a - d_b)))
elif d_a >= 0 and d_b < 0:     # outside -> inside -> emit intersection + v_b
    out.append(lerp(vₐ, v_b, d_a / (d_a - d_b)))
    out.append(v_b)
# else both outside -> emit nothing
```

For a closed convex polyhedron you must do this **per face** (not per polyhedron): clip
each triangular face, then re-stitch. The cleanest pattern is to convert to a half-space
list, append the new plane, and re-derive — representation (a). We recommend (a) because
it reuses the existing scipy pipeline and is numerically cleaner (no edge-splitting
artifacts). Representation (b) is useful only if you need the two halves of a split
brush for `subtract`.

### 2.3 Pseudocode: clip / split a convex brush against one plane

```
function split_brush_by_plane(brush, plane):  # plane = (n, d), inside = {x : n·x+d ≤ 0}
    halfspaces = brush_to_halfspaces(brush)            # (N,4), n·x+d ≤ 0 inside
    # INSIDE half = add plane to halfspaces (intersect)
    inside_halfspaces = halfspaces ∪ {plane}
    # OUTSIDE half = add the NEGATED plane to halfspaces (intersect with complement half-space)
    neg_plane = (-n, -d)
    outside_halfspaces = halfspaces ∪ {neg_plane}

    inside_brush  = build_brush(inside_halfspaces)      # may be empty
    outside_brush = build_brush(outside_halfspaces)     # may be empty
    return (inside_brush, outside_brush)                # either may be None
```

`build_brush(halfspaces)` is the existing `solid_to_mesh` flow without the entity_origin
step: Chebyshev-center interior point → `HalfspaceIntersection` → `ConvexHull` →
trimesh → `mesh_to_sides`. A brush is **empty** if `HalfspaceIntersection` raises, if it
yields < 4 vertices, if `ConvexHull` fails, or if the resulting volume ≤ ε.

### 2.4 Edge cases of the clipper

| Case | Detection | Handling |
|------|-----------|----------|
| Plane does not cut brush (brush entirely inside) | outside_brush is empty | inside_brush == original; outside is None |
| Plane does not cut brush (brush entirely outside) | inside_brush is empty | outside_brush == original; inside is None |
| Plane grazes a face (coplanar) | `|signed_dist| < ε` for all vertices | treat as "inside"; no new geometry; or skip the plane entirely |
| Sliver brush produced (near-zero volume) | `mesh.volume < ε` (1e-9) | drop it; treat as empty |
| Floating-point vertex drift after multiple clips | vertices drift off exact plane | snap to grid (Source uses 1-unit grid; snap to 1/128 or 1-unit tolerance) before emitting VMF |
| Non-convex input brush | `HalfspaceIntersection` silently drops a half-space; `solid_to_mesh` raises `BrushGeometryError` | raise / log; do not emit invalid brush |

---

## 3. Implementation Plan per Operation

All four operations take two `Solid` objects (or two lists of `Side`) and return a
`list[Solid]` (because `subtract` and `union` can yield multiple brushes). For
convenience we keep brushes internally as half-space arrays `(N,4)` and only round-trip
through `Side` objects at the API boundary.

### 3.1 `subtract(A, B) -> list[Solid]`  (the hard one)

**Goal:** `A \ B` = the part of A's volume not occupied by B. Result is generally
non-convex; Source requires each output brush convex, so we may emit several brushes.

**Key identity (De Morgan on half-spaces).** For convex B with face half-spaces
`{H₁,…,Hₘ}` (interior = ⋂ Hᵢ):

```
A \ B  =  A ∩ ¬B  =  A ∩ (¬H₁ ∪ ¬H₂ ∪ … ∪ ¬Hₘ)
```

Naïvely intersecting A with `¬H₁ ∩ ¬H₂ ∩ …` is **wrong** — that removes the *union* of
the half-spaces (far too much). The correct decomposition is the iterative
"split-and-commit" loop used by Quake/Hammer CSG (confirmed by GameDev.net "CSG
Subtract — How to?!?!" thread: *"For every plane in brush B, split brush A; the backside
becomes brush A."*):

```
def subtract(A, B):
    # Fast path: no intersection at all -> A is unchanged
    if not aabb_intersects(A, B) or not halfspaces_intersect(A, B):
        return [A]
    # Fast path: B contains A -> nothing left
    if brush_contains(B, A):
        return []

    result = []
    work = A                       # a single convex brush we are shrinking
    for face in B.faces:           # half-space H_face of B (interior side toward B)
        inside, outside = split_brush_by_plane(work, face.plane)
        # `outside` = part of `work` on the EXTERIOR side of this B-face
        #            -> guaranteed outside B (since being outside any one face of B
        #               means outside B). Commit it; never cut it again.
        if outside is not None:
            result.append(outside)
        if inside is None:
            # `work` was entirely on the exterior side of this face => `work` ⊆ ¬B
            # and the entire `work` is already in `result` (as `outside`). Stop.
            work = None
            break
        work = inside              # still possibly inside B; keep clipping
    # Anything still in `work` lies inside ALL faces of B = inside B -> discard.
    return result
```

**Why it is correct.** Each iteration partitions the still-possibly-inside remainder
into the slab outside face `i` (committed) and the slab inside face `i` (kept). After
processing all `m` faces, the kept piece equals `A ∩ H₁ ∩ H₂ ∩ … ∩ Hₘ = A ∩ B`, which is
exactly the volume to subtract. The committed slabs are disjoint and their union is
`A \ B`. (Verified on a 2-D square-in-square example: 4 faces of B → 4 committed strips
that tile `A \ B`, plus the central `A ∩ B` discarded.)

**Cardinality.** ≤ `m + 1` output brushes where `m = n_faces(B)` (every face of B may
produce one committed slab; the final interior piece is dropped). For a box `B` this is
≤ 7 brushes — matching Hammer's "Carve" behaviour of fragmenting the subtracted brush.

**Order independence.** The set of output pieces is the same regardless of the order in
which B's faces are processed, but the *shapes* of the pieces differ. Pick a stable order
(sorted by face id, or by plane normal) for reproducibility.

**Materials.** Each committed slab inherits its faces from A's original faces plus the
B-face that cut it. Recommended: copy material from the nearest A face (or `tools/toolsclip`
for the cut face), as Hammer does. The simplest correct behaviour is to keep A's
materials on A-derived faces and assign a configurable "cut material" (default
`tools/toolsnodraw` or the matching B face's material) to the new face introduced by the
cut.

### 3.2 `intersect(A, B) -> list[Solid]`

**Goal:** `A ∩ B`, the overlapping volume. Always convex (intersection of two convex
sets is convex), so the result is a single brush (or empty).

```
def intersect(A, B):
    hs_A = sides_to_halfspaces(A.sides)        # (n,4), interior ≤ 0
    hs_B = sides_to_halfspaces(B.sides)
    combined = np.vstack([hs_A, hs_B])
    try:
        solid = halfspaces_to_solid(combined)  # Chebyshev center -> HalfspaceIntersection -> ConvexHull -> Sides
    except BrushGeometryError:
        return []                               # no overlap (or degenerate)
    if solid is None or volume(solid) <= EPS:
        return []
    return [solid]
```

This is a one-liner around the existing pipeline. No splitting needed. Deduplicate
near-coplanar half-spaces before `HalfspaceIntersection` (Qhull tolerates them but it is
cleaner to drop exact duplicates and merge near-duplicates within 1e-6).

### 3.3 `union(A, B) -> list[Solid]`

**Goal:** `A ∪ B`. In VMF there is no such thing as a single non-convex brush, so a true
boolean union of two overlapping convex brushes (which is non-convex unless one contains
the other) would have to be split into ≥ 2 convex pieces anyway. The pragmatic Source
mapping convention is simply to emit both brushes and let VBSP handle visibility.
Overlapping brushes cause no compile error (only potential z-fighting / micro-overlap
warnings), so the current passthrough is correct:

```
def union(A, B):
    # Optional refinement: if A ⊇ B, return [A]; if B ⊇ A, return [B].
    if brush_contains(A, B): return [A]
    if brush_contains(B, A): return [B]
    return [A, B]
```

`brush_contains(X, Y)` = every vertex of Y satisfies every half-space of X (interior test
with tolerance). Adding the containment short-circuit avoids emitting a redundant fully
occluded brush, which is the one case where passthrough is sub-optimal.

### 3.4 `hull(A, B) -> list[Solid]`

**Goal:** convex hull of `A ∪ B` — the smallest convex polyhedron enclosing both
brushes. Always a single convex brush.

```
def hull(A, B):
    mesh_A = solid_to_mesh(A)
    mesh_B = solid_to_mesh(B)
    all_pts = np.vstack([mesh_A.vertices, mesh_B.vertices])
    hull = scipy.spatial.ConvexHull(all_pts)
    sides = hull_equations_to_sides(hull)       # dedup triangulated facets -> unique planes
    return [Solid(sides=sides, ...)]
```

`hull_equations_to_sides` deduplicates `hull.equations` (one row per triangle due to the
always-on `Qt` triangulation flag in scipy; see scipy issue #10944) by rounding normals
to e.g. 4 decimals and keeping one representative plane per group, then picks three
non-collinear hull vertices lying on that plane to populate the `Side`'s three plane
points. (Alternative: use trimesh's `mesh.merge_vertices()` + `mesh.facets` which gives
coplanar face groups directly.)

---

## 4. Vertex ↔ Plane Conversion

The codebase already has the forward direction; we need the inverse for `intersect`,
`subtract`, and `hull` outputs.

### 4.1 Plane → vertices (already implemented, `vmf_mesh.py`)

| Function | Input | Output | Notes |
|----------|-------|-------|-------|
| `_sides_to_halfspaces(sides)` | `list[Side]` | `(halfspaces (N,4), centroid)` | Re-orients normals so centroid is interior; interior = `n·x+d ≤ 0` |
| `_chebyshev_center(halfspaces)` | `(N,4)` halfspaces | interior `xyz` | LP-maximise the inscribed sphere radius; robust interior seed |
| `solid_to_mesh(solid)` | `Solid` | `trimesh.Trimesh` | `HalfspaceIntersection` + `ConvexHull` + `repair.fix_winding/normals`; raises `BrushGeometryError` on degenerate input |

This pipeline is exactly the clipper's `build_brush` step.

### 4.2 Vertices → planes (new, small)

Two equivalent routes; pick based on whether you already hold a `ConvexHull` (hull op) or
a `trimesh.Trimesh` (intersect/subtract op):

**Route A — from `scipy.spatial.ConvexHull` (used by `hull`):**

```
def hull_equations_to_sides(hull):
    eqs = hull.equations          # (T,4) one per TRIANGULATED triangle
    verts = hull.points           # (V,3)
    # Dedup: round normals + offset, group identical planes within tolerance
    keys = [tuple(np.round(e / (np.linalg.norm(e[:3]) + 1e-12), 4)) for e in eqs]
    unique = {}
    for eq, key in zip(eqs, keys):
        unique.setdefault(key, eq)
    sides = []
    for eq in unique.values():
        n, d = eq[:3], eq[3]
        # Pick 3 non-collinear hull vertices on this plane: |n·v + d| < tol
        on_plane = verts[np.abs(verts @ n + d) < 1e-6]
        p1, p2, p3 = pick_three_noncollinear(on_plane, n)
        sides.append(Side(p1, p2, p3, material=""))
    return sides
```

**Route B — from `trimesh.Trimesh` (used by `intersect`/`subtract`):**

```
def mesh_to_sides(mesh):
    mesh.merge_vertices()
    mesh.merge_faces()                         # weld coplanar triangles into polygons
    sides = []
    for face_idx in mesh.faces_unique:         # one per maximal planar face
        verts = mesh.vertices[mesh.faces[face_idx]]
        p1, p2, p3 = verts[0], verts[1], verts[2]
        # trimesh guarantees outward normal via fix_normals() already applied
        sides.append(Side(p1, p2, p3, material=""))
    return sides
```

`trimesh.Trimesh.faces_unique` + the `merge_faces`/`facets` machinery gives the maximal
planar faces directly, which is cleaner than dedup. Use Route B for `intersect`/`subtract`
(we already have a `Trimesh`), Route A for `hull` (we have a `ConvexHull`).

### 4.3 Round-trip correctness

The plane→vertex→plane round-trip is **not** the identity: the original `Side`'s three
plane points are arbitrary points on the plane, whereas the round-tripped `Side` uses
three hull vertices. This is fine for VMF — VBSP only cares about the *plane equation*,
not which three points define it. The only thing to preserve across the round-trip is
the **outward-normal orientation** (so the brush is non-inverted) and the **material**
per face (which must be matched back to the original `Side` whose plane is closest in
normal+d, within tolerance — see §3.1 materials note).

---

## 5. Library Options

| Option | What it is | Pros | Cons | Verdict |
|--------|-----------|------|------|---------|
| **Hand-roll on scipy half-spaces** (recommended) | `HalfspaceIntersection` + `ConvexHull` + ~100 LOC of clipping | Already in `vmf_mesh.py`; convexity guaranteed by construction; no new deps; matches Hammer semantics | Need to write `split_brush_by_plane`, `mesh_to_sides`, `brush_contains` | ✅ Use this |
| `trimesh.boolean` (union/intersection/difference) | Wraps Blender (`bpy`) or Manifold (`manifold3d`) as the boolean engine | Mature, handles non-convex meshes | Requires Blender binary or Manifold C++ lib; returns *triangulated* meshes (must dedup to planes); overkill for convex-on-convex; heavy new dependency | ❌ Reject |
| `pycsg` (BSP-tree csg.js port) | Pure-Python BSP-tree CSG; `clipTo()` + `invert()` primitives | Pure Python, no native deps; handles arbitrary polyhedra | Operates on triangle meshes, not half-spaces; converts our clean plane representation to a messy triangulated BSP; slow O(n²) split; abandoned (last release 2014) | ❌ Reject (over-engineered for convex inputs) |
| `PyMesh` `mesh_boolean` | Wraps igl/cork/CGAL | Robust | Heavy C++ deps; non-convex-oriented | ❌ Reject |
| Manual Sutherland–Hodgman on edge lists | Walk face edges, compute intersection points | No scipy needed | Reinvents `HalfspaceIntersection`; fiddly stitching; harder to keep robust | ❌ Reject (scipy already does this) |

**Decision:** hand-roll on top of the existing `vmf_mesh.py` scipy pipeline. Convex-input
CSG does not need BSP trees or mesh booleans — those are general tools for non-convex
mesh editing, which we do not have. The half-space approach is both simpler and
guaranteed convex.

For reference, pycsg/csg.js implements `subtract` as `A.clone().clipTo(B.clone().invert())`
where `clipTo` recursively splits a BSP tree by another BSP tree and discards the inside.
That is the BSP generalisation of our `split_and_commit` loop; because our inputs are
already single convex brushes, the BSP tree degenerates to a single node and the general
algorithm collapses to the flat loop in §3.1.

---

## 6. Edge Cases

| Scenario | Detection | `intersect` | `subtract` | `union` | `hull` |
|----------|-----------|-------------|------------|---------|-------|
| A, B disjoint (no overlap) | AABB disjoint, or `HalfspaceIntersection` of combined half-spaces infeasible | `[]` | `[A]` (unchanged) | `[A, B]` | envelope of both |
| B fully contains A (A ⊂ B) | every vertex of A inside every half-space of B; or `intersect` volume ≈ vol(A) | `[A]` | `[]` (A erased) | `[B]` | `[B]` (hull of B∪A = B) |
| A fully contains B | symmetric | `[B]` | `A` minus a B-shaped void (≤ n_faces(B)+1 slabs) | `[A]` | `[A]` |
| Coplanar faces between A and B | dedup within tolerance (1e-6) when combining half-spaces | dedup → single plane | the matching B-face may produce a zero-volume slab → drop with `volume < ε` | n/a | n/a |
| B tangent to A (touching a face) | shared face, zero overlap volume | `[]` (vol ≈ 0) | `[A]` (B only grazes A) | `[A, B]` | envelope |
| Degenerate / non-convex input brush | `solid_to_mesh` raises `BrushGeometryError` | raise / log; emit nothing | raise / log; emit A unchanged | raise / log; emit both | raise / log; skip |
| Sliver output (near-zero volume) | `mesh.volume < 1e-9` | drop | drop that slab | n/a | n/a |
| Tiny floating-point drift on cut face | vertices off exact plane by < 1e-6 | snap to Source grid (integer units, or 1/16) before emitting VMF | same | same | same |
| Brush with < 4 sides (degenerate) | reject at parse time | n/a | n/a | n/a | n/a |
| Subtract where one B-face doesn't cut `work` at all | `split` returns (work, None) or (None, work) | n/a | inside-only → keep work, no commit; outside-only → commit work, stop | n/a | n/a |

**Grid snapping note.** Source maps traditionally use a 1-unit grid (Hammer's default).
After CSG, snap every output vertex to the nearest integer (or nearest 1/16 if
sub-unit precision is needed). This prevents VBSP "T-junction" warnings and keeps faces
exactly planar. Apply as a final pass on `mesh.vertices` before `mesh_to_sides`.

---

## 7. Test Plan

Tests should be runnable both as Python unit tests (asserting on the resulting mesh
volume / vertex count) and as visual smoke tests by compiling to `.vmf` and loading in
Hammer. Put unit tests in `tests/test_csg.py`; put Hammer-loadable `.vmdsl` examples in
`examples/csg_*.vmdsl`.

### 7.1 Unit tests (pytest, no Hammer needed)

| Test | Setup | Assert |
|------|-------|--------|
| `test_intersect_disjoint` | A = box(0..100), B = box(200..300) | `intersect(A,B) == []` |
| `test_intersect_partial` | A = box(0..100), B = box(50..150) | result volume = 50³ = 125000; result is convex (`mesh.is_watertight` and `ConvexHull` succeeds) |
| `test_intersect_contains` | A = box(0..100), B = box(20..80) | result == B (volume 60³, same bounds) |
| `test_intersect_identity` | A = B | result == A |
| `test_subtract_disjoint` | A, B disjoint | `subtract(A,B) == [A]` |
| `test_subtract_erase` | B ⊃ A | `subtract(A,B) == []` |
| `test_subtract_box_from_box` | A = box(0..100), B = box(20..80) | result has ≤ 7 brushes; union of result volumes == vol(A) - vol(A∩B) = 100³ - 60³; every brush convex; no two brushes overlap |
| `test_subtract_cylinder_from_slab` | A = flat slab, B = vertical cylinder | result is slab with cylindrical hole expressed as multiple convex brushes (Hammer-style "carve") |
| `test_subtract_touching` | B shares one face with A, zero overlap | `subtract(A,B) == [A]` |
| `test_union_passthrough` | A, B overlapping | `union(A,B) == [A, B]` |
| `test_union_containment` | B ⊂ A | `union(A,B) == [A]` |
| `test_hull_two_boxes` | A = box(0..100), B = box(50..150) shifted in +x | result is one convex brush bounding both; volume ≥ vol(A)+vol(B) |
| `test_hull_disjoint` | A, B far apart | result is a long convex bridge brush containing both |
| `test_material_preservation` | A has mixed materials; B subtracts from it | A-derived faces keep their materials; cut faces get the configured cut material |
| `test_round_trip` | any brush → mesh → sides → mesh | second mesh volume == first mesh volume within 1e-6 |
| `test_grid_snap` | CSG on off-grid inputs | every output vertex within 1e-9 of an integer |

### 7.2 Hammer visual tests

Compile each `.vmdsl` example and load the `.vmf` in Hammer; verify:

1. `examples/csg_subtract.vmdsl` — a box with a smaller box subtracted from its centre
   (should look like a hollow box / "swiss cheese"). Confirm no "invalid brush" errors
   on load (Map → Check for problems → "Solid is non-convex" must report 0).
2. `examples/csg_intersect.vmdsl` — two overlapping wedges; intersect should yield the
   small overlap region only.
3. `examples/csg_hull.vmdsl` — two separated boxes; hull should be a single convex
   bridge containing both.
4. `examples/csg_subtract_cylinder.vmdsl` — a slab with a cylinder subtracted (Hammer's
   classic "Carve" demo). Confirm VBSP compiles cleanly (`vbsp.exe` exit 0, no "brush
   with duplicate plane" or "leaf portal saw into leaf" errors).
5. `examples/csg_subtract_nested.vmdsl` — subtract a brush that itself was produced by a
   prior subtract (chained CSG); confirms the output brushes are valid inputs to further
   CSG.

### 7.3 Property-based test (optional, Hypothesis)

Generate random convex brushes (random point cloud → `ConvexHull` → sides), run all four
operations, and assert: (a) every output brush is convex and watertight; (b) the
total volume of `subtract` outputs == vol(A) - vol(A∩B) within 1e-6; (c) vol of
`intersect` ≤ min(vol(A), vol(B)); (d) vol of `hull` ≥ vol(A) + vol(B) when disjoint.

---

## 8. Code Sketch

A ~120-line skeleton for the core clipping function and the four operations. This is
pseudocode-grade — names align with `vmf_mesh.py`'s existing `Side`, `Solid`,
`_sides_to_halfspaces`, `_chebyshev_center`, `BrushGeometryError`. Assumes numpy as `np`,
scipy.spatial as `sp`, trimesh, and the existing `solid_to_mesh`.

```python
# src/brush_helpers.py  (or src/csg.py)
"""CSG operations on VMF brushes. All outputs are convex Solids."""
from __future__ import annotations
import numpy as np
from scipy.spatial import ConvexHull, HalfspaceIntersection
from scipy.optimize import linprog
from .vmf_mesh import (Side, Solid, _sides_to_halfspaces,
                       _chebyshev_center, BrushGeometryError)
import trimesh
from trimesh import repair

EPS_VOL = 1e-9
EPS_PLANE = 1e-6
GRID = 1.0  # Source grid: snap to nearest 1 unit

# ---------------------------------------------------------------------------
# Half-space <-> Solid
# ---------------------------------------------------------------------------
def halfspaces_to_solid(halfspaces: np.ndarray) -> Solid | None:
    """Build a convex Solid from (N,4) half-spaces (interior n·x+d ≤ 0).
    Returns None if the region is empty/degenerate."""
    if len(halfspaces) < 4:
        return None
    interior = _chebyshev_center(halfspaces)
    if interior is None:
        return None
    try:
        hs = HalfspaceIntersection(halfspaces, interior)
    except Exception:
        return None
    verts = hs.intersections
    if len(verts) < 4 or not np.all(np.isfinite(verts)):
        return None
    # Dedup near-identical half-spaces (coplanar faces between A and B)
    mesh = trimesh.Trimesh(vertices=verts, process=False)
    if mesh.volume <= EPS_VOL:
        return None
    repair.fix_winding(mesh); repair.fix_normals(mesh)
    sides = _mesh_to_sides(mesh)
    return Solid(sides=sides) if sides else None

def _mesh_to_sides(mesh: trimesh.Trimesh) -> list[Side]:
    """Convert a watertight convex Trimesh back to Side objects (one per
    maximal planar face)."""
    mesh.merge_vertices()
    sides = []
    # trimesh facets = coplanar face groups (handles triangulation)
    facets = mesh.facets if hasattr(mesh, 'facets') and len(mesh.facets) else None
    if facets is not None and len(mesh.facets) > 0:
        for facet_idx, face_ids in enumerate(mesh.facets):
            face_verts = mesh.vertices[mesh.faces[face_ids[0]]]
            p1, p2, p3 = face_verts[0], face_verts[1], face_verts[2]
            sides.append(Side(p1=p1.copy(), p2=p2.copy(), p3=p3.copy()))
    else:
        for tri in mesh.faces:
            v = mesh.vertices[tri]
            sides.append(Side(p1=v[0].copy(), p2=v[1].copy(), p3=v[2].copy()))
    return sides

# ---------------------------------------------------------------------------
# Core primitive: split a convex brush by a plane
# ---------------------------------------------------------------------------
def split_brush(brush: Solid, plane: np.ndarray) -> tuple[Solid | None, Solid | None]:
    """Split `brush` by half-space `plane` = (n, d), interior = {x : n·x+d ≤ 0}.
    Returns (inside, outside) where each may be None if empty."""
    hs = _sides_to_halfspaces(brush.sides)[0]
    n, d = plane[:3], plane[3]
    inside_hs  = np.vstack([hs, [ n[0],  n[1],  n[2],  d]])
    outside_hs = np.vstack([hs, [-n[0], -n[1], -n[2], -d]])
    inside  = halfspaces_to_solid(inside_hs)
    outside = halfspaces_to_solid(outside_hs)
    return inside, outside

# ---------------------------------------------------------------------------
# The four public operations
# ---------------------------------------------------------------------------
def intersect(A: Solid, B: Solid) -> list[Solid]:
    hs_A, _ = _sides_to_halfspaces(A.sides)
    hs_B, _ = _sides_to_halfspaces(B.sides)
    combined = np.vstack([hs_A, hs_B])
    # Dedup near-identical planes (coplanar faces between A and B)
    combined = _dedup_halfspaces(combined)
    s = halfspaces_to_solid(combined)
    return [s] if s is not None else []

def subtract(A: Solid, B: Solid) -> list[Solid]:
    # Fast path: disjoint -> A unchanged
    if not _brushes_intersect(A, B):
        return [A]
    if _brush_contains(B, A):
        return []
    result: list[Solid] = []
    work: Solid | None = A
    hs_B, _ = _sides_to_halfspaces(B.sides)
    for plane in hs_B:
        if work is None:
            break
        inside, outside = split_brush(work, plane)
        if outside is not None:
            result.append(outside)
        if inside is None:
            # work was entirely on the exterior side of this B-face => all of
            # work is outside B and already committed as `outside`.
            work = None
            break
        work = inside
    # whatever survives in `work` lies inside all B faces = inside B -> discard
    return result

def union(A: Solid, B: Solid) -> list[Solid]:
    if _brush_contains(A, B): return [A]
    if _brush_contains(B, A): return [B]
    return [A, B]

def hull(A: Solid, B: Solid) -> list[Solid]:
    from .vmf_mesh import solid_to_mesh
    mA = solid_to_mesh(A); mB = solid_to_mesh(B)
    pts = np.vstack([mA.vertices, mB.vertices])
    ch = ConvexHull(pts)
    sides = _hull_to_sides(ch)
    return [Solid(sides=sides)] if sides else []

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _dedup_halfspaces(hs: np.ndarray, tol: float = 1e-6) -> np.ndarray:
    """Drop near-duplicate (n,d) rows (coplanar faces)."""
    norms = np.linalg.norm(hs[:, :3], axis=1, keepdims=True)
    normed = hs / (norms + 1e-12)
    keep = []
    for i, row in enumerate(normed):
        if not any(np.allclose(row, normed[j], atol=tol) for j in keep):
            keep.append(i)
    return hs[keep]

def _brushes_intersect(A: Solid, B: Solid) -> bool:
    """Cheap AABB overlap + confirm combined half-spaces are feasible."""
    # AABB test
    mA = solid_to_mesh(A); mB = solid_to_mesh(B)
    if np.any(mA.bounds[3:] < mB.bounds[:3]) or np.any(mB.bounds[3:] < mA.bounds[:3]):
        return False
    hs = np.vstack([_sides_to_halfspaces(A.sides)[0],
                    _sides_to_halfspaces(B.sides)[0]])
    return halfspaces_to_solid(_dedup_halfspaces(hs)) is not None

def _brush_contains(X: Solid, Y: Solid) -> bool:
    """True if Y ⊆ X (every Y-vertex satisfies every X half-space)."""
    hs_X, _ = _sides_to_halfspaces(X.sides)
    mY = solid_to_mesh(Y)
    # every vertex of Y must be strictly inside or on every X plane
    return bool(np.all(hs_X[:, :3] @ mY.vertices.T + hs_X[:, 3:4].T <= EPS_PLANE))

def _hull_to_sides(ch: ConvexHull) -> list[Side]:
    """Dedup triangulated ConvexHull facets -> one Side per unique plane."""
    eqs, verts = ch.equations, ch.points
    seen, sides = {}, []
    for eq in eqs:
        n, d = eq[:3], eq[3]
        key = tuple(np.round(n / (np.linalg.norm(n) + 1e-12), 4)) + (round(d, 3),)
        if key in seen:
            continue
        seen[key] = True
        on = verts[np.abs(verts @ n + d) < EPS_PLANE]
        if len(on) < 3:
            continue
        p1, p2, p3 = on[0], on[1], on[2]   # any 3 distinct coplanar pts
        sides.append(Side(p1=p1.copy(), p2=p2.copy(), p3=p3.copy()))
    return sides
```

### 8.1 Implementation order (suggested PRs)

1. **PR 1 — plumbing:** `halfspaces_to_solid`, `_mesh_to_sides`, `_dedup_halfspaces`.
   Add `test_round_trip` and `test_intersect_*` unit tests. ~80 LOC + tests.
2. **PR 2 — `intersect`:** one-liner on top of PR 1. Add the intersect tests. ~10 LOC.
3. **PR 3 — `split_brush` + `subtract`:** the meat. Add `test_subtract_*`. ~50 LOC +
   tests. Wire into the DSL emitter so `subtract(A, B)` actually emits multiple solids.
4. **PR 4 — `hull` + `_hull_to_sides`:** ~30 LOC. Add hull tests.
5. **PR 5 — `union` containment short-circuit + grid snapping final pass:** ~15 LOC.
   Add Hammer-loadable `.vmdsl` examples and run the visual smoke tests.

Total estimated effort: ~150 LOC of new brush-helper code + ~200 LOC of tests, reusing
the existing `vmf_mesh.py` scipy pipeline unchanged.

---

## 9. Sources (web search, JSON saved under `scripts/csg_search/`)

| File | Query | Key source used |
|------|-------|-----------------|
| `sh_clip.json` | Sutherland-Hodgman 3D clipping | Wikipedia "Sutherland–Hodgman algorithm"; Sutherland & Hodgman 1974 *Comm. ACM* "Reentrant polygon clipping" (extends to 3-D plane-faced volumes) |
| `csg_sub.json` | CSG subtract convex polyhedra | GameDev.net "CSG Subtract — How to?!?!" (split A by each plane of B, keep the backside); Notus CFD "Polyhedron clipping" (Sugihara's robust algorithm); alsprogrammingresource.com CSG tutorial (`CSGClipPolygon` recursive clipping) |
| `clip_plane.json` | Convex polyhedron clipping by half-space | Math StackExchange proof "clipping a convex N-polygon creates ≤ N+1 vertices"; researchgate "Clipping a convex polyhedron by a halfspace" (3-step detect-remove-fill) |
| `bsp_split.json` | BSP CSG subtract → multiple convex pieces | Reddit r/gamedev "Constructive Solid Geometry CSG Subtract Algorithm" (splitting a convex brush by a plane yields convex pieces); GameDev.net "CSG Subtract" (break concave result into separate convex parts, subtract part by part); Realtime CSG blog (Sander van Rossen — categorisation code walks the CSG tree per polygon) |
| `trimesh_bool.json` | trimesh.boolean union/intersection/difference | trimesh.org docs (wraps Blender/Manifold; returns triangulated meshes) |
| `pycsg.json` / `pycsg_algo.json` | pycsg clipTo/invert BSP | pythonhosted.org pycsg docs & csg.js docs (Evan Wallace): CSG ops = `clipTo()` + `invert()` on BSP trees) |
| `source_csg.json` | Source SDK Hammer carve CSG | developer.valvesoftware.com "Hammer Carve Command Usage" (subtract a solid from a wall = punch a hole; Hammer fragments the result) |
| `vmf_convex.json` | VMF Source brush convex requirement | developer.valvesoftware.com "Brush" (a brush must be convex); valvedev.info "Intro to Source Mapping" (brushes must be convex or VBSP rejects); hammer-mcp brushwork.md (non-planar face or concave volume = invalid brush) |
| `hull_eq.json` | scipy ConvexHull equations facets | scipy ConvexHull docs (`equations` = hyperplanes); scipy issue #10944 (Qt flag always triangulates square facets → need dedup) |

---

## 10. Next Actions

1. Create `src/csg.py` (or extend `src/brush_helpers.py`) with the code sketch in §8.
2. Add `tests/test_csg.py` with the unit tests in §7.1.
3. Replace the four stubs (`subtract`, `intersect`, `union`, `hull`) in
   `src/brush_helpers.py` with imports from the new module.
4. Wire the DSL: ensure the emitter handles a brush-helper that returns multiple
   `Solid`s (current emitter likely assumes one solid per helper call — verify in
   `emitter.py`).
5. Author `examples/csg_*.vmdsl` and run the §7.2 Hammer visual smoke tests.
6. Property-based test pass (§7.3) with Hypothesis to catch convexity regressions.

**Estimated effort:** 1–2 days of focused work for an implementation that passes all
unit tests and loads cleanly in Hammer.
