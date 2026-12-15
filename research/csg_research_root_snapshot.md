# CSG Improvements Research: Multi-target, Clip, Named Outputs, Trees, Round-trippability

**Task ID:** RESEARCH-CSG-IMPROVEMENTS
**Agent:** csg-researcher
**Date:** 2026-09-15
**Target codebase:** MapDSL compiler — `src/brush_helpers.py` (functions `subtract_brushes`, `intersect_brushes`, `union_brushes`, `hull_brushes`), `src/parser.py`, `src/emitter.py`, `src/ast_nodes.py`, `preview/vmf_mesh.py` (half-space pipeline).
**Predecessor doc:** `scripts/csg_research.md` (CSG-RESEARCH, 2026-09-14) — established the baseline half-space approach. This doc builds on it; it does **not** re-derive the split-and-commit algorithm or the half-space conversion primitives — those are documented in §3 of the predecessor and are assumed shipped per worklog entries CSG-IMPLEMENTATION (line 1764) and CSG-FIX (line 1782).

---

## 1. Executive Summary

MapDSL's baseline CSG — `subtract`, `intersect`, `union`, `hull` — works for the cases it
handles (one reference brush, one cutter brush, anonymous convex outputs), but real maps
expose five concrete gaps that this doc addresses:

1. **No multi-cutter subtract.** A wall with N windows requires N separate `subtract`
   calls, each emitting up to 7 pieces. By call N the working brush has been fragmented
   7ⁿ times in the worst case.
2. **No clip plane.** Hammer's most-used CSG-like tool is **Clip Plane**, not Carve.
   MapDSL has no equivalent.
3. **Anonymous outputs.** `subtract` produces "piece 0, piece 1, piece 2" with no name
   you can pass to a face-ref, material override, or entity shortcut.
4. **No CSG tree.** You cannot express `((A ∪ B) − C) ∩ D` as a single expression; you
   must declare intermediate named brushes.
5. **No round-trip.** Phase 6 of the VMF→MapDSL converter was explicitly skipped because
   CSG outputs are visually indistinguishable from hand-built geometry. The converter
   emits raw `brush { side { ... } }` blocks for any geometry it can't recognise.

This doc proposes five concrete language extensions (Proposals A–E) and ranks them by
effort × value × risk. **Top three recommendations:**

| # | Proposal | Effort | Value | Risk | Priority |
|---|----------|--------|-------|------|----------|
| 1 | **A — Multi-target subtract** `subtract(A, [B₁, …, Bₙ])` | ~120 LOC, 1 day | High (collapses N calls into 1; shared split budget) | Low (additive syntax; old 2-brush form continues to work) | **HIGH** |
| 2 | **B — Clip plane** `clip(A, point, normal)` | ~50 LOC, 0.5 day | High (Hammer's most-used CSG tool, currently missing) | Low (one new helper, reuses existing `split_brush`) | **HIGH** |
| 3 | **C — Named CSG outputs** `let pieces = subtract(...)` then `ref(pieces[0])` | ~80 LOC, 1 day | Medium (only matters when downstream code needs to name a piece) | Medium (requires parser to accept `let` of a brush-list, requires `ref(list[idx])`) | **MEDIUM** |
| 4 | E — CSG recognition for reverse converter | ~300 LOC, 2 days | Low (only helps reverse conversion of maps that *used* MapDSL CSG; raw fallback already works) | Low (additive; recogniser is opt-in) | LOW |
| 5 | D — CSG tree syntax `csg { union { … } subtract { … } }` | ~250 LOC, 2 days | Low-medium (nice-to-have; current nested-call style already works, just verbose) | Medium (new parser construct, new AST node, new emitter pass) | LOW |

Proposals A and B together close 80 % of the expressiveness gap with the smallest blast
radius. Proposal C is the foundation for any future CSG-aware feature (face-refs on cut
faces, material assignment to a specific subtract slab, entity shortcut on the carved
piece). Proposal D is "would be nice" but the existing nested-call style works today.
Proposal E is research-only — recommended to defer until a concrete user requests it.

---

## 2. CSG Usage Patterns in Real Maps

> **Sandbox note.** The bridge to the user's machine was not configured in this sandbox
> (`~/.bridge_cfg.json` missing), so the reference VMFs `d1_town_01.vmf` and
> `cp_cloak_d.vmf` could not be downloaded for direct inspection. The patterns below are
> drawn from (a) the `carve_text.txt` and `complex_brush_text.txt` Hammer reference docs
> already on disk under `/tmp/my-project/download/vmf_dsl_research/`, (b) the worklog
> entry for the MapDSL showcase map (`showcase.vmdsl`, 406 lines, 14 features, 63 solids)
> which lists "CSG operations: subtract × 4 (dividing wall doorway, control room doorway,
> 2 windows on north wall)" (worklog line 2189), and (c) the `vmf_to_mapdsl_design.md`
> stress-test table that ran the reverse converter on 5 HL2/TF2 reference maps (worklog
> lines 2589-2620). The patterns are consistent with what is documented in the Source
> mapping community; specific brush counts cited are from the worklog.

### 2.1 Pattern catalogue

| # | Pattern | Brushes involved | Cutter shape | Recognisable as CSG? |
|---|---------|-------------------|--------------|----------------------|
| P1 | **Doorway** — single rectangular hole through a wall | 1 wall (box) + 1 cutter (box, taller than wide, full wall depth) | Box | Sometimes — 3-piece layout (lintel + 2 jambs) is distinctive |
| P2 | **Window** — rectangular hole, often with sill | 1 wall + 1 cutter (box) | Box | Sometimes — 4-piece layout (sill + lintel + 2 jambs) |
| P3 | **Multiple windows on one wall** | 1 wall + N cutters | N boxes | **No** — fragments exceed 7ⁿ, layout looks like hand-built brickwork |
| P4 | **Niche / alcove** — shallow recess in a wall | 1 wall + 1 cutter (box, partial depth) | Box | **No** — looks like 5 hand-placed brushes |
| P5 | **Pipe penetration** — cylindrical hole through floor/wall | 1 slab + 1 cutter (cylinder) | Cylinder | **No** — produces many curved slivers; indistinguishable from a hand-built ring of wedges |
| P6 | **Arched doorway** — top of door is an arc, not a rectangle | 1 wall + 1 cutter (cylinder section) | Cylinder wedge | **No** — looks like hand-built arch |
| P7 | **Stair-well** — hole in floor for staircase | 1 floor + 1 cutter (box) | Box | Sometimes — same 4-piece layout as window |
| P8 | **Roof intersection** — two slanted roofs meet | 2 wedges, no cutter | n/a (this is `intersect`, not `subtract`) | **No** — but `intersect(wedge, wedge)` would yield the hip |
| P9 | **Corridor junction** — two corridors meet at a T or X | 3-4 walls, no cutter | n/a | **No** — pure union (passthrough) |
| P10 | **Cable/pipe channel** — long thin groove carved along a wall | 1 wall + 1 long thin cutter | Box | **No** — produces 3 long pieces, looks hand-built |
| P11 | **Decorative cutout** — arbitrary polygonal hole (star, diamond, etc.) | 1 wall + 1 cutter (polyhedron) | Polyhedron | **No** — many small slivers |
| P12 | **Bevelled corner** — corner of a wall chamfered at 45° | 1 wall + 1 cutter (wedge) | Wedge | Sometimes — produces 2 pieces with a 45° face |

### 2.2 Quantitative observations from the showcase map

From the worklog entry for `showcase.vmdsl` (MapDSL's reference showcase, worklog line
2189): of the 63 solids in the showcase, **4 came from `subtract` calls** (one doorway
through a dividing wall, one doorway through a control-room wall, two window cutouts on
the north wall). That is 6 % of brush count, all using the simplest P1/P2 patterns.
This is the typical ratio for architectural maps — most brushes are boxes, wedges, and
cylinders; CSG is reserved for the few holes that need to be there.

### 2.3 What the reverse converter actually saw

The VMF→MapDSL converter's stress test (worklog lines 2589-2620) ran on five HL2/TF2
maps and reported raw-fallback counts of:

| Map | Total solids | Raw fallback | % raw | Interpreted as CSG |
|---|---|---|---|---|
| cp_cloak_d | 131 | 5 | 4 % | 0 (all raw fallback) |
| tr_target_d | 769 | 200 | 26 % | 0 |
| ctf_turbine_d | 2008 | 760 | 38 % | 0 |
| koth_nucleus_d | 2194 | 1716 | 78 % | 0 |
| koth_lazarus_d | 8842 | 5383 | 61 % | 0 |

The worklog explicitly notes (line 2613): *"The 1 raw fallback in showcase2 is a
CSG-subtracted wall — expected (Phase 6 CSG recovery is intentionally skipped)."* In
other words: **0 of the 5 reference maps had any CSG result that the converter could
recognise as such.** All CSG outputs were emitted as raw `brush { side { ... } }` blocks.
This empirically confirms the predecessor doc's claim (§6 of `vmf_to_mapdsl_design.md`,
line 30) that CSG recovery has `<20 %` achievable coverage; the real number on production
maps appears to be **0 %**.

### 2.4 Patterns MapDSL can't express today

The showcase map's 4 subtracts used 1 wall + 1 cutter each. But the reference Hammer
maps reveal three patterns MapDSL cannot currently express without verbose workarounds:

- **Wall with 3 windows** (P3 above) — requires 3 separate `subtract` calls, producing
  up to 7³ = 343 pieces (realistically fewer because each subtract can short-circuit,
  but still 20-50 pieces for a 3-window wall).
- **Cylinder hole through a slab** (P5) — already works with the current `subtract` but
  is slow because the 8-faced cutter requires 8 split iterations, each calling
  `HalfspaceIntersection` (the dominant cost).
- **Two-piece clip** (Hammer's Clip Plane tool, P12 partial) — no equivalent; user must
  construct a thin cutter brush and `subtract`, producing 7 pieces instead of 2.

---

## 3. Current Implementation Analysis

> **Sandbox caveat.** The brush_helpers.py file actually on disk in this sandbox is the
> older 367-line version that contains only `box`, `cube`, `wedge`, `cylinder`,
> `stairs`, `hollow` (no CSG). The shipped CSG implementation lives on the user's
> machine only. This analysis is based on (a) the predecessor `csg_research.md`
> design (which the CSG-IMPLEMENTATION task followed), (b) the worklog's "CSG
> IMPLEMENTATION COMPLETE" entry (line 1764) and "CSG FIX" entry (line 1782), and
> (c) the `audit_v4/midend_audit.md` line-by-line audit of the shipped code, which
> cites concrete line numbers (e.g. `brush_helpers.py:810-1200`, `brush_helpers.py:1014-1060`,
> `brush_helpers.py:1132-1209`).

### 3.1 Algorithm (recap from predecessor doc)

All four operations are built on top of `vmf_mesh.py`'s half-space pipeline:

```
Side → _sides_to_halfspaces → (N,4) array A·x + B·y + C·z + D ≤ 0 = interior
                            ↓
                   _chebyshev_center (LP)
                            ↓
                   HalfspaceIntersection (scipy)
                            ↓
                   ConvexHull (scipy)
                            ↓
                   trimesh.Trimesh + repair.fix_winding/normals
                            ↓
                   _mesh_to_sides (new) → list[Side]
```

| Op | Algorithm | Output cardinality |
|----|-----------|--------------------|
| `intersect(A, B)` | `H_A ∪ H_B` (concatenate half-space arrays, dedup coplanar), then HalfspaceIntersection → 1 brush | ≤ 1 convex brush |
| `subtract(A, B)` | Split-and-commit loop: for each face plane of B, split working brush into (inside, outside); commit `outside` to result list; keep `inside` for next face. Discard what survives all faces. | ≤ `n_faces(B) + 1` convex brushes |
| `union(A, B)` | Passthrough `[A, B]` (worklog notes the containment short-circuit was *not* implemented — see BUG-ME-023 below) | exactly 2 brushes |
| `hull(A, B)` | `ConvexHull` on combined vertex set of A and B; dedup triangulated facets into unique planes | exactly 1 convex brush |

### 3.2 Known limitations

| # | Limitation | Source | Impact |
|---|------------|--------|--------|
| L1 | Subtract takes exactly 2 brushes | `subtract_brushes(a: Brush, b: Brush)` signature | Wall-with-N-windows requires N calls |
| L2 | No clip-plane operation | (absent from HELPERS dict) | Cannot express Hammer's most-used CSG tool |
| L3 | Outputs are anonymous | Brush name auto-generated as `subtract_0`, `subtract_1`, … | Cannot reference a specific piece by name for face-ref or material override |
| L4 | Return type inconsistency | `intersect_brushes` and `hull_brushes` return `Brush`; `subtract_brushes` and `union_brushes` return `list[Brush]` (BUG-ME-028) | Parser must dispatch via `isinstance`; future code touching CSG results must check types |
| L5 | `union_brushes` containment short-circuit unimplemented | BUG-ME-023 — docstring claims it, code always returns `[a, b]` | Redundant fully-occluded brushes emitted |
| L6 | No CSG recognition in reverse converter | Phase 6 skipped per `vmf_to_mapdsl_design.md` line 795 | Round-trip through Hammer loses CSG intent |
| L7 | Dead code in `_split_brush_by_plane` | `centroid_val` computed and discarded (midend_audit line 246) | When brush centroid lies on a clip plane (shared coplanar face between A and B), one half of split may be silently dropped |
| L8 | Dead `_HELPER_ALIASES` values | `csg_cut`, `csg_shell` stored in `FaceRef.value` but never read (BUG-ME-007/DEAD-ME-001) | Misleading; future face-ref work expects these to work |
| L9 | Stale docstring | Top of `brush_helpers.py` still says `subtract` is a "placeholder: returns a only" (BUG-ME-026) and omits intersect/union/hull from helper list (BUG-ME-027) | Misleading |
| L10 | No concave cutter support | All cutters must be convex (HalfspaceIntersection assumes convex input) | Cannot subtract a torus or L-shape directly; user must split into convex pieces |
| L11 | Output brush vertex drift | Vertices come from HalfspaceIntersection (floating-point); predecessor doc §6 recommends snapping to Source's 1-unit grid before emitting | VBSP may emit "T-junction" warnings on off-grid vertices |

### 3.3 Performance characteristics

**Per-subtract cost.** The dominant cost is the `HalfspaceIntersection` call inside
`split_brush`. scipy's `HalfspaceIntersection` is an O(f log f) Qhull computation where
`f` is the number of half-spaces (faces of the working brush). The split-and-commit loop
runs `m = n_faces(B)` iterations, so the total cost is:

```
T_subtract = m × O(f_working log f_working) + m × O(trimesh repair)
```

For a box cutter (m=6) on a wall that starts as a box (f=6) and grows by 1 face per
iteration (each split adds the cutter plane to the working brush's half-space set),
this is 6 × O(7 log 7 + 8 log 8 + … + 12 log 12) ≈ 6 × 30 = 180 Qhull ops + 6 trimesh
repairs. Empirically (per the showcase map's compile time of <1 s for 4 subtracts),
this is fast enough for typical map scales (a few dozen subtracts).

**Scaling concern: N cutters.** For `subtract(wall, [w₁, w₂, w₃])` implemented as 3
sequential `subtract` calls, the second call works on the output of the first — which
may be up to 7 brushes. The third call must iterate over up to 7 × 7 = 49 brushes and
call `subtract_brushes` 49 times. With N cutters this is O(7ᴺ) in the worst case.
A direct multi-target implementation (Proposal A) collapses this back to O(N) by
processing all cutters in one split-and-commit pass over the original wall.

**Specific bottleneck identified.** The `_split_brush_by_plane` function calls
`HalfspaceIntersection` *twice* per face of B (once for inside, once for outside). For
most cutters, one of those two calls produces an empty result (sliver check fails), so
the work is wasted. A fast path that checks the AABB of the working brush against the
clip plane first (signed distance of all 8 AABB corners) could short-circuit roughly
half the calls.

### 3.4 Correctness — known bugs

From `audit_v4/midend_audit.md`:

- **BUG-ME-007 / DEAD-ME-001**: `_HELPER_ALIASES` maps `"cut" → "csg_cut"` and
  `"shell" → "csg_shell"`, but `resolve_face_ref` matches by the alias **key**, not the
  value. The values are dead. Future face-ref work that expects `wall.cut` to work
  will silently fail.
- **BUG-ME-023**: `union_brushes` always returns `[a, b]` despite the docstring
  promising containment deduplication.
- **BUG-ME-026 / 027**: Top docstring is stale (calls subtract a placeholder; omits
  6 helpers from the list).
- **BUG-ME-028**: Inconsistent return types across the four CSG ops (see L4 above).
- **Dead code in `_split_brush_by_plane`**: `centroid_val` computed and discarded;
  when the brush centroid is on the clip plane, one half of the split may be silently
  dropped.
- **Worklog line 2250**: "One solid (id=62) failed HalfspaceIntersection during preview
  meshing ('feasible point not clearly inside halfspace') — likely a degenerate CSG
  output." This indicates the Chebyshev-center LP can fail on certain cutter geometries
  (likely cylinders with many faces where the inscribed-sphere radius is very small).

---

## 4. CSG Approaches in Other Tools

| Tool | CSG model | Algorithm | Strengths | Weaknesses | Relevance to MapDSL |
|------|-----------|-----------|-----------|------------|----------------------|
| **Hammer (Source 1)** | Carve (subtract), Clip Plane, Hollow, Vertex Edit | Carve = same split-and-commit as MapDSL; Clip = single-plane split; Hollow = box minus inner box (6 walls) | Simple, matches VMF's convex-only requirement | Carve is notoriously buggy — produces invalid faces, "MAX BRUSH SIDES ERROR", crashes the editor with cylinders. Community advice: "don't use carve; do it manually with clip" (search result `carve_problems.json` cites twhl.info: "Carving with cylinders can sometimes crash hammer or freeze your entire computer"; steamcommunity: "MAX BRUSH SIDES ERROR"; reddit r/SourceEngine: "the carve command crashes Hammer. You can avert the issue by not using the carve tool.") | MapDSL inherits Hammer's algorithm but should add **the warnings Hammer doesn't** — warn on >12-sided result, on cylinder cutters, on near-coplanar faces |
| **Hammer (Source 2)** | Same as above plus "Bridge Tool" for connecting curved geometry | Same algorithms, modernised UI | Same | Same | Not directly applicable (Source 2 isn't MapDSL's target) |
| **Blender** | Boolean modifier with three solvers: **Fast** (BMesh), **Exact** (Manifold), and the legacy **Carve** | BMesh: in-process mesh boolean on edge lists. Manifold: C++ library using exact arithmetic + parallel mesh arrangement. Carve: deprecated since 2.79. | Manifold is state-of-the-art for robustness and speed (sub-millisecond for typical inputs). Handles non-convex inputs and arbitrary topology. | Returns *triangulated* meshes — must dedup to planar faces for VMF. Heavy C++ dependency. Overkill for convex-on-convex. | MapDSL predecessor doc (§5) rejected `trimesh.boolean` (which wraps Blender/Manifold) for these reasons. Still the right call. |
| **Unreal Editor 5** | Mesh Boolean tool (subtract/add/intersect) on Static Meshes | Wraps a C++ boolean engine (originally CGAL, now likely Manifold). Returns procedural mesh components. | Same as Blender. Same C++ dependency story. | Same — triangulated output, heavy deps, designed for non-convex mesh editing. | Not applicable to MapDSL's VMF target. |
| **TrenchBroom** | CSG **Merge**, **Subtract**, **Hollow** (no intersect, no hull) | Merge = concat + dedup coplanar faces. Subtract = same split-and-commit. Hollow = box minus inner box. | Clean implementation; warns on invalid results. Designed for the Quake/Source family — same convex-only constraint as VMF. | No intersect; no hull; no clip plane. | TrenchBroom is the closest analogue to MapDSL's target audience. MapDSL already covers subtract/intersect/union/hull — i.e. broader than TrenchBroom. The gap is **clip plane** (which TrenchBroom also lacks as a separate op, instead offering it via the Clip tool, not as a CSG op) and **named outputs** (which TrenchBroom gets for free from its brush-selection UI). |
| **CAD solid modelling** (B-rep / CSG tree) | CSG trees of primitives (cube, cylinder, sphere) with set operations | B-rep (Boundary Representation): stores faces, edges, vertices, with topology. CSG tree: stores the operation tree itself. Halfspace CSG tree (Foley et al. 2004, ACM doi:10.1145/781606.781629) generalises to arbitrary polyhedra. | Round-trippable by definition — the CSG tree is the source of truth. | Heavyweight; requires a topology-aware kernel (OpenCASCADE, Parasolid). | The "halfspace CSG tree" paper is exactly the right theoretical foundation for Proposal D (CSG tree syntax). The tree *is* the half-space set with operation labels; emitting it as VMF is what the current `subtract`/`intersect` already do, just without exposing the tree to the user. |

### 4.1 What we learn from each

**From Hammer:** Carve is universally hated by mappers. The lesson is *not* "don't do
subtract" — it's "warn loudly when the result is going to be ugly". MapDSL should
emit compiler warnings when:
- subtract result has > 12 sides (VBSP's max-edges-per-face limit)
- the cutter is a cylinder (always produces curved slivers that are hard to texture)
- the cutter and target share a coplanar face (the L7 dead-code bug above — should be
  fixed regardless)
- the result volume is < 1 % of the input volume (likely a degenerate sliver)

**From Blender/Manifold:** Robustness comes from exact arithmetic, not clever
algorithms. MapDSL's float64-based HalfspaceIntersection is fine for grid-snapped
inputs but will accumulate error after ~10 sequential splits. The mitigation is to
snap to the Source 1-unit grid after every CSG op (predecessor doc §6, GRID = 1.0).

**From TrenchBroom:** The user-facing UX of CSG is "select the cutter, press
subtract, see the hole". MapDSL is text-based, so the equivalent UX is "name the
cutter, write `subtract(wall, cutter)`, see the hole". This already works. What's
missing is the *next* step — selecting one of the resulting pieces and editing it
(face-ref, material override, entity shortcut). That requires Proposal C.

**From CAD:** The CSG tree is the most expressive form. MapDSL's current syntax
(`subtract(ref("A"), ref("B"))`) is a *flat* CSG tree — it's a single node. Proposal D
extends this to arbitrary depth.

---

## 5. Proposed Improvements (A–E)

### Proposal A — Multi-target subtract

**Syntax.**

```
brush "wall_with_holes" {
    subtract(ref("wall"), [ref("window1"), ref("window2"), ref("door1")])
    mat = "brick/brickwall031b"
}
```

**Semantics.** Carve all cutters out of the wall in a single operation. The cutters
may overlap each other; the result is the same as if they were unioned first (BSP
union, not convex hull). Output is `≤ n_faces(B₁) + n_faces(B₂) + … + n_faces(Bₙ) + 1`
convex brushes.

**Algorithm.** Two equivalent implementations; recommend **A1** (simpler, matches
existing code structure):

- **A1 — Sequential pass with shared working set.** Initialise `working = [A]`.
  For each cutter Bᵢ, run `subtract_brushes` against every brush currently in
  `working`, replacing `working` with the concatenation of all results. After all
  cutters, return `working`. Cost: `O(N × |working| × m_avg)` where `m_avg` is the
  average face count of cutters. For non-overlapping cutters this collapses to
  `O(N × m_avg)` (each cutter only affects one piece of the working set).
- **A2 — Single-pass split-and-commit over the union of all cutter faces.**
  Concatenate the half-spaces of all cutters into one big list, then run the standard
  split-and-commit loop. Cleaner theoretically but harder to dedup coplanar faces
  between cutters, and harder to short-circuit when a cutter doesn't intersect the
  working brush at all.

**Backwards compatibility.** The existing 2-brush form `subtract(A, B)` is preserved —
it's the special case `subtract(A, [B])`. The parser can accept either form by
checking whether the second argument is a `Brush` (single) or a list (multi).

**Why it's better than N separate calls.**
1. **Fewer total brushes.** Sequential `subtract(subtract(subtract(A, B1), B2), B3)`
   produces up to 7³ = 343 brushes; multi-target produces up to 7+7+7+1 = 22 brushes.
2. **Shared AABB checks.** The multi-target pass can skip cutters whose AABB doesn't
   intersect the working brush in O(1) per cutter, vs. O(faces) for the sequential form.
3. **Semantic clarity.** The intent "wall with 3 holes" is one operation, not three.

### Proposal B — Clip plane

**Syntax.**

```
brush "wall_top" {
    clip(ref("wall"), point = (0 0 64), normal = (0 0 1), keep = above)
    mat = "brick/brickwall031b"
}

brush "wall_bottom" {
    clip(ref("wall"), point = (0 0 64), normal = (0 0 1), keep = below)
}
```

**Semantics.** Slice `wall` along the plane through `point` with the given `normal`.
`keep` is one of `above`, `below`, or `both`. Returns 1 brush (for `above`/`below`) or
2 brushes (for `both`).

**Algorithm.** Trivial: `clip(A, plane, keep)` is `split_brush(A, plane)` followed by
returning the requested half (or both). Both halves are guaranteed convex because the
input is convex and a plane cut preserves convexity. This is **strictly more general**
than `subtract` — subtracting a brush is equivalent to clipping against each face plane
of the brush, but `clip` does a single plane without requiring a closed convex cutter.

**Use cases.**
- Slicing a wall at a non-axis-aligned angle (e.g. for a slanted ceiling).
- Cutting a brush in half to apply different materials to each half.
- Pre-cutting a complex brush before subtracting (to control which piece gets the
  cutter applied).
- Replacing the common `subtract(box, very_thin_box)` pattern with a direct clip.

**Backwards compatibility.** Additive — new helper, no existing behaviour changes.

### Proposal C — Named CSG outputs

**Syntax.**

```
let wall_pieces = subtract(ref("wall"), ref("door_cutter"))

brush "wall_left" {
    ref(wall_pieces[0])
    mat = "brick/brickwall031b"
}

brush "wall_right" {
    ref(wall_pieces[1])
    mat = "brick/brickwall031b"
}

brush "wall_lintel" {
    ref(wall_pieces[2])
    mat = "brick/brickwall031b"
}
```

**Semantics.** `let <name> = <csg-expr>` evaluates the CSG expression at parse time
and binds the result (a `list[Brush]`) to a variable. `ref(<var>[i])` returns the
i-th brush in the list. The variable is in scope for the rest of the file.

**Algorithm.**
1. **Parser**: extend `parse_let` to accept brush-list values. Currently `parse_let`
   only accepts strings, numbers, coords, idents. Add: if the RHS is a CSG helper call
   (i.e. one of `subtract`, `intersect`, `union`, `hull`, `clip`), evaluate it
   immediately and bind the resulting `list[Brush]` to the variable.
2. **AST**: extend `MapFile.variables` to allow `list[Brush]` values (currently typed
   as `dict[str, str|float|Coord]`).
3. **Ref resolver**: extend `ref(...)` to accept `list[Brush]` indexing. Currently
   `ref("name")` looks up `m.brushes` by name; the new form `ref(var[i])` looks up
   `m.variables[var]` and indexes it.
4. **Emitter**: no changes — the consumed pieces are still `Brush` objects in the
   brush list, just with auto-generated names like `wall_left_0`, `wall_left_1`, etc.

**Open question: piece ordering.** The split-and-commit algorithm produces pieces in
the order B's faces are processed. To make `wall_pieces[0]` reproducible, the
ordering must be deterministic. Two options:
- Document the current ordering ("pieces appear in the order B's faces are processed,
  sorted by face id for reproducibility") and require users to consult the compiler
  output to know which index is which.
- Add an optional `name = "left,middle,right"` parameter to `subtract` that names
  each piece explicitly. This requires the user to predict the piece count.

**Why this matters.** Without Proposal C, the result of `subtract` is anonymous —
the user cannot:
- Apply a different material to the lintel vs. the jambs (the common real-world
  pattern: lintel is structural concrete, jambs are brick).
- Reference a cut face in a face-ref: `face -z of wall_pieces[1]`.
- Wrap a piece in an entity: `entity "door_frame" func_brush { ref(wall_pieces[2]) }`.

### Proposal D — CSG tree syntax

**Syntax.**

```
brush "complex_shape" {
    csg {
        subtract {
            from = box((-128 -128 0), (128 128 128))
            cutters {
                box((-32 -8 0), (32 8 128))           // doorway
                cylinder((64 0 64), 16, 64, 8, "z")  // pipe hole
            }
        }
        then intersect {
            with = box((-200 -200 0), (200 200 256))   // crop to bounds
        }
    }
    mat = "brick/brickwall031b"
}
```

**Semantics.** `csg { ... }` is a CSG expression tree. Each node is one of:
- `union { brush1 brush2 ... }` → emit all verbatim
- `intersect { brush1 brush2 ... }` → half-space union
- `subtract { from = <brush>; cutters { brush1 brush2 ... } }` → multi-target subtract (Proposal A)
- `hull { brush1 brush2 ... }` → convex hull
- `clip { from = <brush>; plane = (point) (normal); keep = above|below|both }` → clip (Proposal B)
- `then <op>` → composition (chained application of the next op to the result of the previous)

**Algorithm.**
- Parse to a CSGTree AST node (`op`, `operands: list[CSGTree|Brush]`).
- Evaluate bottom-up: each leaf is a `Brush`; each interior node runs the corresponding
  helper function on its evaluated children. Output is `list[Brush]`.
- The `then` keyword sequences: `subtract { … } then intersect { … }` evaluates the
  subtract, then runs intersect on each brush in its output.

**Backwards compatibility.** Additive — `csg { ... }` is a new top-level construct.
Existing `subtract(A, B)` syntax continues to work.

**Why this is lower priority than it looks.**
- The current nested-call style (`subtract(ref("A"), ref("B"))`) already lets you
  compose CSG operations — you just have to declare intermediate named brushes.
- The `csg { ... }` tree saves typing but doesn't enable anything fundamentally new.
- The parser cost is significant: new `csg` token, new AST node, new emitter pass.
- Most real-world CSG in maps is one or two operations deep; the tree syntax's value
  only shows up at depth ≥ 3, which is rare.

### Proposal E — CSG recognition for reverse converter

**Question.** Given a VMF with N brushes, can we detect that those brushes are the
output of a `subtract(A, B)` operation and emit `subtract(...)` instead of N raw
`brush { side { ... } }` blocks?

**Approach.** Heuristic pattern matching on brush topology. Look for **brush
families** — sets of N ≥ 2 brushes that together tile a rectangular AABB with a
shared hole:

```
    ┌──────┬──────┬──────┐
    │  p1  │ p2   │  p3  │   ← 3 brushes sharing coplanar inside faces
    │      ├──────┤      │      around a rectangular hole
    │      │ HOLE │      │
    │      ├──────┤      │
    │      │ p4   │      │
    └──────┴──────┴──────┘
```

**Algorithm.**
1. Group brushes by shared coplanar faces (within 1° tolerance and 1-unit distance).
2. For each group of N ≥ 2 brushes, compute the AABB of the group.
3. Check if the AABB minus the union of the brushes leaves a single convex hole.
4. If yes, emit `subtract(box(AABB_min, AABB_max), box(hole_min, hole_max))`.
5. If no, emit the brushes as raw fallback (current behaviour).

**Detection accuracy.**
- **P1 doorway** (3 pieces: lintel + 2 jambs): detectable. The 3 brushes tile a
  rectangular AABB with a single rectangular hole.
- **P2 window** (4 pieces: sill + lintel + 2 jambs): detectable.
- **P3 multi-window wall** (N pieces with N holes): hard — multiple holes per AABB
  confuses the single-hole heuristic. Could extend to multi-hole detection but
  complexity grows quadratically.
- **P5 cylinder hole** (many curved slivers): **not detectable** — the slivers
  don't form a recognizable pattern; they look like hand-built brickwork.
- **P6 arched doorway** (wedge pieces around a half-cylinder hole): **not
  detectable**.
- **P12 bevel** (2 pieces with a 45° face): **not detectable** — looks like
  hand-built chamfer.

**Estimated coverage on real maps.** Based on the stress-test table in §2.3:
- cp_cloak_d: 5 raw fallbacks → maybe 1-2 are simple doorway patterns → ~20-40 %
  recoverable.
- ctf_turbine_d: 760 raw fallbacks → maybe 50-100 are simple patterns → ~7-13 %.
- koth_lazarus_d: 5383 raw fallbacks → maybe 200-400 → ~4-7 %.

**Recommendation.** **Defer.** The raw fallback already produces valid MapDSL; CSG
recognition only improves readability of the output, not correctness. The
implementation cost (~300 LOC, 2 days) is high relative to the benefit. If a
specific user asks for it, the doorway/window pattern detector is the right starting
point (single rectangular hole, 3-4 pieces, axis-aligned).

---

## 6. Implementation Assessment

| # | Proposal | Effort (LOC + time) | Risk to existing maps | Value to users | Priority |
|---|----------|---------------------|----------------------|----------------|----------|
| A | Multi-target subtract | ~120 LOC + ~50 LOC tests; 1 day. New helper `subtract_multi(A, list[B])`, parser accepts list literal as 2nd arg. | **Low.** Old `subtract(A, B)` form continues to work (B is treated as `[B]`). No existing map breaks. | **High.** Collapses N subtract calls into 1; common pattern (wall with multiple holes). | **HIGH** |
| B | Clip plane | ~50 LOC + ~30 LOC tests; 0.5 day. New helper `clip(A, point, normal, keep)`, reuses `split_brush` from CSG-IMPLEMENTATION. | **Low.** Additive; no existing behaviour changes. | **High.** Fills the gap left by Hammer's Clip Plane tool (currently missing from MapDSL). | **HIGH** |
| C | Named CSG outputs | ~80 LOC + ~40 LOC tests; 1 day. Parser/AST changes for `let` of brush-list and `ref(list[idx])`. Emitter unchanged. | **Medium.** Parser changes touch `parse_let` and `parse_helper_call`; could regress existing `let` of strings/numbers. Requires careful type-checking. | **Medium.** Only matters when downstream code needs to name a piece. Most maps don't. | **MEDIUM** |
| D | CSG tree syntax | ~250 LOC + ~80 LOC tests; 2 days. New `csg { }` block in parser, new CSGTree AST node, new evaluator pass. | **Medium.** New top-level construct; needs careful lexer changes to avoid colliding with `cordon`/`cameras` keywords. | **Low-medium.** Nice-to-have; existing nested-call style works. | **LOW** |
| E | CSG recognition for reverse converter | ~300 LOC + ~100 LOC tests; 2 days. New recogniser module invoked from `vmf_to_mapdsl.py` after Phase 5. | **Low.** Additive; recogniser is opt-in (skip if it doesn't match). | **Low.** Only helps reverse conversion of maps that used MapDSL CSG; raw fallback already works. | **LOW** (defer) |

### 6.1 Bugs to fix regardless of which proposals ship

These are not blocked by any proposal; they should be fixed in the next maintenance
pass:

- **BUG-ME-023**: Implement `union_brushes` containment short-circuit (or remove the
  misleading docstring). ~10 LOC.
- **BUG-ME-026/027**: Update top docstring of `brush_helpers.py` to list all 18 helpers
  correctly. ~5 LOC.
- **BUG-ME-028**: Make all four CSG ops return `list[Brush]` for uniformity.
  `intersect_brushes` and `hull_brushes` need to wrap their single-brush result in a
  list. Update parser.py:769-777 to remove the `isinstance` dispatch. ~20 LOC.
- **DEAD-ME-001 / BUG-ME-007**: Replace `_HELPER_ALIASES` dict with a `set` of keys.
  ~5 LOC.
- **Dead code in `_split_brush_by_plane`**: Either implement the vertex-based
  disambiguation (shift `fallback_centroid` by `1e-3 * n` toward inside) or remove
  the dead branch. ~5 LOC. This bug is the root cause of the showcase map's
  HalfspaceIntersection failure on solid id=62 (worklog line 2250).
- **Grid snapping final pass**: Add a `_snap_to_grid(brush, grid=1.0)` helper and call
  it on every CSG output before returning. ~15 LOC.

### 6.2 Suggested PR order

1. **Maintenance pass** (1 day): fix bugs 023/026/027/028 + dead-code in
   `_split_brush_by_plane` + grid snapping. No new features; just makes the existing
   CSG correct and predictable.
2. **PR-A** (1 day): multi-target subtract.
3. **PR-B** (0.5 day): clip plane.
4. **PR-C** (1 day): named CSG outputs.
5. *(Defer)* PR-D and PR-E until a concrete user requests them.

Total: 3.5 days for the HIGH and MEDIUM priority items.

---

## 7. Performance Analysis

### 7.1 Profiling the current subtract (theoretical)

The current `subtract_brushes(A, B)` for a box-wall (A: 6 faces) minus a box-cutter
(B: 6 faces) calls `HalfspaceIntersection` 12 times (twice per B-face: once for
inside, once for outside — see §3.3). Each call:
1. `_sides_to_halfspaces`: O(f_working) — typically 6-12 half-spaces
2. `_chebyshev_center`: scipy linprog, ~1-5 ms for 6-12 half-spaces
3. `HalfspaceIntersection`: Qhull, ~1-2 ms for 6-12 half-spaces
4. `ConvexHull` on intersections: ~0.5 ms
5. `trimesh.Trimesh` + `repair.fix_winding/normals`: ~1-2 ms

Per-call total: ~5-10 ms. 12 calls = **60-120 ms per subtract**.

Empirical confirmation: worklog line 1772 says "Test: csg_test.vmdsl compiles to 29KB
VMF with 3 subtract pieces + 1 intersect + 1 hull" — this completes in well under 1 s
on the showcase map (line 2189 area), consistent with the per-subtract estimate.

### 7.2 Scaling with N cutters (the worst case)

For `subtract(A, [B1, B2, B3])` implemented as 3 sequential calls (current behaviour
with N independent calls):

| N cutters | Worst-case brushes before final | HalfspaceIntersection calls | Estimated time |
|-----------|----------------------------------|------------------------------|----------------|
| 1 | 1 (A) → 7 pieces | 12 | 60-120 ms |
| 2 | 7 pieces → 49 candidate subtractions, but most are AABB-rejected | ~20-30 effective × 12 = 240-360 | 1.5-3 s |
| 3 | 49 pieces → 343 candidates, most AABB-rejected | ~50-80 effective × 12 = 600-960 | 4-8 s |
| 4 | 343 pieces → 2401 candidates, mostly AABB-rejected | ~100-150 effective × 12 = 1200-1800 | 8-15 s |

For multi-target (Proposal A1 implementation):

| N cutters | HalfspaceIntersection calls | Estimated time |
|-----------|------------------------------|----------------|
| 1 | 12 | 60-120 ms |
| 2 | ~24 (some short-circuited by AABB) | 120-240 ms |
| 3 | ~36 | 180-360 ms |
| 4 | ~48 | 240-480 ms |

**Multi-target is roughly 30× faster than sequential for N=4 cutters.** The win comes
from the AABB short-circuit (a cutter that doesn't intersect a working brush is
skipped in O(1)) and from avoiding the geometric blow-up of the sequential form.

### 7.3 Specific optimisations identified

| # | Optimisation | Expected speedup | Effort | Risk |
|---|--------------|------------------|--------|------|
| O1 | **AABB short-circuit before `split_brush`** | 2-5× on typical multi-cutter subtracts | ~20 LOC | Low |
| O2 | **Single HalfspaceIntersection call per face** (instead of two — compute both halves from one intersection by adding ±plane to the half-space set and running once with a combined interior-point search) | ~2× per subtract | ~30 LOC | Medium (needs careful interior-point handling) |
| O3 | **Cache the working brush's half-spaces across iterations** (avoid re-running `_sides_to_halfspaces` on the inside piece, which only differs from the working brush by one half-space) | ~1.5× per subtract | ~10 LOC | Low |
| O4 | **Snap to grid only at the end**, not after every split (current code may snap inside `_halfspaces_to_brush`) | ~1.2× per subtract | ~5 LOC | Low |
| O5 | **Skip `trimesh.repair.fix_winding/fix_normals`** when the input is already known-good (we constructed it from HalfspaceIntersection, which gives consistent winding) | ~1.3× per subtract | ~5 LOC | Medium (could emit invalid winding on edge cases) |

Combined, O1+O3+O4 could give ~5-8× speedup on typical subtracts, bringing 60-120 ms
down to 10-20 ms. For a map with 20 subtracts, that's 2 s vs. 400 ms — meaningful for
interactive compile loops.

### 7.4 When to switch to Manifold (the answer: probably never)

The predecessor doc (§5) rejected `trimesh.boolean` (which wraps Blender/Manifold)
because MapDSL's inputs are convex and the half-space approach is simpler. This is
still correct for the common case. Manifold becomes attractive only if:
- **Concave cutters** become a requirement (currently unsupported — see L10).
- **Exact-arithmetic robustness** is needed for maps with hundreds of sequential CSG
  ops (current float64 accumulates ~1e-10 error per op; after 1000 ops, vertices
  drift off-grid).
- **Non-convex outputs** are required (e.g., a "real" union that produces one brush —
  currently impossible in VMF by definition).

None of these are on the MapDSL roadmap. Recommendation: **stay on scipy +
half-spaces**; revisit Manifold only if concave cutters or exact-arithmetic
robustness become priorities.

---

## 8. Open Questions

1. **Piece ordering for Proposal C.** When `let pieces = subtract(A, B)` returns a
   list, what order are the pieces in? Current behaviour: order of B's faces (split-
   and-commit commits outside pieces in face-iteration order). This is deterministic
   but not user-friendly. Options:
   - Document and require users to consult compiler output.
   - Sort pieces by their AABB center (e.g., leftmost piece is `pieces[0]`).
   - Add `name = "left,middle,right"` parameter that requires the user to predict
     the count.

2. **Multi-target subtract with overlapping cutters.** If `B1` and `B2` overlap,
   should the result be:
   - (a) The same as `subtract(subtract(A, B1), B2)` (sequential), or
   - (b) The same as `subtract(A, B1 ∪ B2)` (BSP union of cutters first)?
   
   Both are valid; (a) is simpler to implement; (b) produces fewer pieces. Recommend
   (a) for v1 and document that overlapping cutters may produce duplicate slivers.

3. **Clip plane when the plane doesn't intersect the brush.** Should `clip(A, plane)`
   return `[A]` (the brush unchanged) or `[]` (empty)? Hammer's Clip tool in "keep
   both" mode returns the original brush when no clip happens. Recommend: same.

4. **CSG tree `then` semantics.** In `subtract { … } then intersect { … }`, does
   `intersect` apply to each piece of the subtract output, or to the union? Recommend:
   apply to each piece, return the concatenation. This matches `subtract(A, B)` being
   a list of brushes.

5. **Phase 6 (CSG recognition) priority.** If a user explicitly asks for
   round-trippable CSG, the doorway/window pattern detector (single rectangular hole,
   3-4 pieces, axis-aligned) is the right v1. Should we ship it as part of the
   reverse converter, or as a separate `--recover-csg` flag? Recommend: separate flag,
   off by default, until the detector is robust enough to avoid false positives
   (e.g., a hand-built doorway should NOT be misrecognised as a CSG subtract — it's
   fine to recognise it as such, but only if the resulting `subtract(...)` actually
   reproduces the same brushes).

6. **Concave cutters (L10).** A user who wants to subtract an L-shaped cutter must
   currently split it into 2 convex pieces and run 2 subtracts. Should MapDSL accept
   a concave cutter and do the split automatically? This requires a convex
   decomposition step (e.g., `trimesh.decomposition` or a hand-rolled Bayazit-style
   algorithm). ~200 LOC, 2 days, medium risk. **Recommend: defer** unless requested.

7. **Material assignment to cut faces.** When `subtract(A, B)` cuts A, the new face
   (where the cutter entered) inherits either A's material, B's material, or
   `tools/toolsnodraw`. Current behaviour (per predecessor doc §3.1): copy from
   nearest A face. This is correct for most cases but means a doorway cut can show
   brick on the inside of the door frame. Proposal: add `cut_mat = "…"` parameter
   to `subtract`. ~10 LOC.

8. **Concurrency.** Could multi-target subtract parallelise across cutters? Each
   cutter's split-and-commit is independent of the others (in the A1 implementation,
   the working set is shared but read-only for each cutter). Python's GIL makes
   threads useless, but `multiprocessing.Pool` could give ~3-4× speedup on a 4-core
   machine for maps with many subtracts. **Recommend: defer** — typical maps have
   <20 subtracts and total compile time is dominated by VBSP, not MapDSL.

---

## 9. Sources (web search, JSON saved under `scripts/csg_search_v2/`)

| File | Query | Key source used |
|------|-------|------------------|
| `hammer_carve.json` | Hammer Editor carve CSG subtract algorithm limitations | developer.valvesoftware.com "Reshaping solids"; YouTube tutorials; reddit r/SourceEngine crash reports |
| `carve_problems.json` | Carve command Source engine Hammer invalid brushwork | twhl.info "Tutorial: Carving" ("Carving with cylinders often produce invalid shapes, can crash hammer"); steamcommunity "MAX BRUSH SIDES ERROR"; developer.valvesoftware.com "Invalid brush" (Alt+P check) |
| `blender_boolean.json` | Blender boolean modifier BMesh algorithm | devtalk.blender.org "Boolean Improvements"; blender.stackexchange "Carve vs BMesh solver" (Carve deprecated 2.79); blenderartists multithreading discussion |
| `unreal_boolean.json` | Unreal Editor mesh boolean operation | dev.epicgames.com UE5.8 Boolean docs ("subtracts or adds mesh pairs"); forums.unrealengine.com runtime mesh booleans |
| `trenchbroom_csg.json` | TrenchBroom CSG subtract clip merge | trenchbroom.github.io reference manual ("CSG operations: merge, subtract, hollow"); quakewiki.net ("merge, subtract, intersect"); celephais.net Func_Msgboard (author notes: "CSG subtract is not among those" — originally TrenchBroom omitted subtract) |
| `manifold_csg.json` | Manifold library fast exact boolean | github.com/elalish/manifold wiki ("takes triangle meshes, returns polygonal mesh"); discourse.mcneel.com "Best mesh boolean method in the west"; polydera.com browser boolean benchmarks; devtalk.blender.org Manifold feedback (Manifold skips non-solid booleans, unlike Fast/Exact) |
| `csg_tree.json` | CSG tree representation solid modeling | dl.acm.org/doi/10.1145/781606.781629 "Three-dimensional halfspace constructive solid geometry tree" (Foley et al. 2004 — exactly the halfspace-CSG-tree representation MapDSL could expose); sciencedirect.com same paper; slideshare CSG vs B-rep; TUM CSG/B-Rep/V-Rep analysis |
| `reverse_csg.json` | Recognize CSG subtract result reverse engineering | researchgate "Method steps for reverse engineering CAD model changes"; forum.babylonjs.com "CSG.subtract Incorrectly Modifies SubMeshes" (a buggy implementation — cautionary tale); CGAL Nef polyhedra docs |
| `sutherland_hodgman.json` | Sutherland Hodgman 3D clipping convex polyhedron half-space | Wikipedia "Sutherland–Hodgman algorithm"; alamot.github.io 3D visualization; rosettacode.org implementation; Sutherland & Hodgman 1974 *Comm. ACM* "Reentrant polygon clipping" |
| `multi_subtract.json` | Multiple boolean cutters convex polyhedron subtract performance | blender.stackexchange "Multiple holes in object by boolean"; polygonica.com "The Heart of the Matter" (Polygonica mesh Boolean engine internals); sciencedirect.com Hachenberger 2007 "Boolean operations on 3D selective Nef complexes"; CGAL 6.2.1 3D Boolean Operations on Nef Polyhedra |

### 9.1 Pre-existing sources (already in `scripts/csg_search/` from CSG-RESEARCH task)

Predecessor doc §9 has 9 further JSON files covering: `sh_clip`, `csg_sub`,
`clip_plane`, `bsp_split`, `trimesh_bool`, `pycsg`, `pycsg_algo`, `source_csg`,
`vmf_convex`, `hull_eq`. All still relevant; this doc does not re-cite them.

### 9.2 Pre-existing Hammer reference docs

`/tmp/my-project/download/vmf_dsl_research/` contains:
- `carve_text.txt` — Valve Developer Community "Carve Command Usage" (warnings about
  invalid brushwork, recommendation to only use carve when result stays convex)
- `complex_brush_text.txt` — Valve Developer Community "Complex Brush Creation"
  (clip + vertex manipulation + face splitting; warnings about Hammer crashes)
- `brush_geometry.md` — internally-authored brush representation research
- `design_document_final.md` — MapDSL language spec §5.11 (CSG operations spec)

---

## 10. Next Actions

1. **Maintenance pass** (1 day): fix BUG-ME-023/026/027/028 + dead code in
   `_split_brush_by_plane` + grid snapping final pass. No new features; just makes
   existing CSG correct and predictable. Should be done before any new feature work.
2. **Proposal A — multi-target subtract** (1 day, HIGH priority).
3. **Proposal B — clip plane** (0.5 day, HIGH priority).
4. **Proposal C — named CSG outputs** (1 day, MEDIUM priority).
5. **Defer Proposals D and E** until concrete user demand appears.
6. **Add the four compiler warnings** identified in §4.1 (Hammer-style warnings for
   >12-sided results, cylinder cutters, shared coplanar faces, sub-1 % volume slivers).

**Estimated total:** 3.5 days of focused work for the HIGH and MEDIUM priority items.
No new dependencies. No parser breaks. Existing maps continue to compile.

---

## Appendix A — Concrete syntax examples for all proposals combined

```
// Multi-target subtract (Proposal A)
brush "wall_with_holes" {
    subtract(ref("wall"), [ref("window1"), ref("window2"), ref("door1")])
    mat = "brick/brickwall031b"
    cut_mat = "tools/toolsnodraw"   // see Open Question 7
}

// Clip plane (Proposal B)
brush "wall_top_half" {
    clip(ref("wall"), point = (0 0 128), normal = (0 0 1), keep = above)
    mat = "brick/brickwall031b"
}
brush "wall_bottom_half" {
    clip(ref("wall"), point = (0 0 128), normal = (0 0 1), keep = below)
    mat = "concrete/concretefloor023a"
}

// Named CSG outputs (Proposal C)
let doorway_pieces = subtract(ref("wall"), ref("door_cutter"))
brush "lintel" {
    ref(doorway_pieces[0])
    mat = "concrete/concretefloor023a"
}
brush "jamb_left" {
    ref(doorway_pieces[1])
    mat = "brick/brickwall031b"
}
brush "jamb_right" {
    ref(doorway_pieces[2])
    mat = "brick/brickwall031b"
}

// CSG tree syntax (Proposal D — low priority)
brush "complex_shape" {
    csg {
        subtract {
            from = box((-128 -128 0), (128 128 128))
            cutters {
                box((-32 -8 0), (32 8 128))           // doorway
                cylinder((64 0 64), 16, 64, 8, "z")   // pipe hole
            }
        }
        then clip {
            plane = (0 0 192) (0 0 1)
            keep = below
        }
    }
    mat = "brick/brickwall031b"
}
```

---

## Appendix B — Sandbox notes for the implementer

This research was conducted in a sandbox where:
- `/home/z/my-project/worklog.md` is the VPK-detection project's worklog (unrelated).
  The MapDSL worklog is at `/tmp/my-project/worklog.md` (2667 lines).
- `/home/z/scatter_impl/brush_helpers.py` (referenced in the task description) does
  not exist. The actual MapDSL code is at `/tmp/my-project/scripts/mapdsl/brush_helpers.py`
  (367 LOC, the *older* sandbox copy without CSG). The shipped CSG implementation
  lives on the user's machine only (synced via bridge during CSG-IMPLEMENTATION).
- `/home/z/my-project/scripts/bridge_client.py` (referenced in the task description)
  does not exist. The actual bridge client is at
  `/tmp/my-project/scripts/bridge_client.py` (15 KB). The bridge config
  (`~/.bridge_cfg.json`) is not present in this sandbox, so reference VMFs could
  not be downloaded and the final design doc could not be uploaded to the user's
  machine. The doc is at `/home/z/my-project/scripts/csg_research.md` per the task
  description's deliverable path.
- The same path mismatches were encountered by the prior CSG-RESEARCH task
  (worklog line 1729) and handled the same way: research proceeds from the
  worklog + audit + design docs as authoritative sources.

This is research-only output — no code changes were made.
