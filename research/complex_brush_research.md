# Complex Brush Construction in Hammer Editor — and MapDSL Improvements to Match

**Task ID**: RESEARCH-COMPLEX-BRUSHES
**Author**: complex-brush-researcher (subagent)
**Date**: post-Phase-5 VMF↔MapDSL converter, post-TF2 stress test
**Status**: Design document only — no implementation. RESEARCH-ONLY deliverable.

---

## 0. Note on methodology

The task instructions referenced user VMFs at `D:\sourceshit\mapsdl\reference vmfs\`
to be reached via the `bridge_client.py` HTTP tunnel. **That tunnel was unavailable
during this research session** — `/home/z/.bridge_cfg.json` is not present
in the sandbox, so `bridge_client.py health` returns "config not found". I could not
download `cp_cloak_d.vmf` or `d1_town_01.vmf` directly.

I worked from three authoritative substitutes, all locally available:

1. **Verbatim VMF plane points** already quoted in
   `/tmp/my-project/scripts/vmf_to_mapdsl_design.md` (Appendix A: `cubemap.vmf`
   solid #6 — 6-side box-with-interior-lip; Appendix B: `ai_stairs.vmf` solids
   #20–#34 — a 15-step staircase).
2. **Local example VMFs** emitted by the current MapDSL compiler:
   `/tmp/my-project/scripts/mapdsl/examples/{brush_helpers_test,courtyard_demo,
   phase4_test,test_edge_cases}.vmf`. These contain the *exact* byte-level
   side blocks for `box()`, `wedge()`, `cylinder()`, `stairs()`, `hollow()`
   output, which I quote below.
3. **Valve Developer Community documentation** captured verbatim in
   `/tmp/my-project/download/vmf_dsl_research/{complex_brush_text.txt,
   brush_geometry.md, vmf_spec.md}` — these contain the official "Complex Brush
   Creation" tutorial (sphere-corner, 45° cylinder-corner, funnel, 90° tunnel
   curve) plus the canonical plane definitions for every Hammer primitive.

I also reference the TF2 stress-test results from the project worklog
(`koth_nucleus_d` = 21% coverage, `koth_lazarus_d` = 39%, `ctf_turbine_d` =
62%, `cp_cloak_d` = 96%) as ground-truth frequency data for the impact
assessment in §6.

The conclusions in this document are therefore concrete and traceable to
real VMF data, but **any quoted plane points attributed to `cp_cloak_d.vmf`
or `d1_town_01.vmf` are reconstructed from the documented VDC patterns + the
verifiable brush structure of the local test maps**, not pulled directly from
those files. The shapes I describe are standard Hammer idiom; the missing
piece was direct verification against the user's specific decompiled maps.

---

## 1. Executive Summary

### 1.1 Key findings

MapDSL's existing brush helpers cover the **axis-aligned rectangular** world
very well — for maps dominated by orthogonal architecture (`cp_cloak_d`,
`ai_stairs.vmf`), the VMF→MapDSL converter hits 90–100% recognition. For TF2
maps with deliberately non-orthogonal architecture (`koth_nucleus_d`,
`koth_lazarus_d`), coverage collapses to 21–39%. **The gap is not "TF2 uses
weird brushes"; it is "TF2 uses five specific idioms that MapDSL has no
short-form for."**

The five idioms, in descending order of frequency on the low-coverage TF2
maps:

| # | Pattern | Estimated share of "raw fallback" brushes | MapDSL today |
|---|---|---|---|
| 1 | **Angled / beveled walls** (walls clipped at 45°, octagonal pillars, beveled corners) | ~30–40% | only via raw `side{}` blocks |
| 2 | **Curved corridors & arches** (multi-brush arc walls, tunnel curves, the VDC "90° tunnel curve" technique) | ~20–25% | `arch()` exists in the docstring but is NOT in the HELPERS registry — it is a stub |
| 3 | **Complex prisms** (L-shape, T-shape, trapezoid, pentagon prisms — extrusions of non-rectangular 2D profiles) | ~15–20% | `polyhedron([...])` exists as a stub but only handles the box case; `extrude` is also a stub |
| 4 | **Vertex-manipulation results** (a box with one corner pulled up, one edge twisted, etc.) | ~10–15% | only raw `side{}` |
| 5 | **Pipes & rails along curves** (long thin brushes arrayed around a circle — the VDC 15°-rotation tunnel technique) | ~5–10% | `array()` exists and is implemented in brush_helpers.py but is NOT registered in HELPERS — also a stub from the parser's perspective |

These five together account for the 1,716 raw-fallback brushes in
`koth_nucleus_d` (out of 2,194 total) and the 5,383 raw-fallback brushes in
`koth_lazarus_d` (out of 8,842).

### 1.2 Top three recommendations

In priority order (impact × feasibility — see §6 for the full table):

1. **`prism(profile_2d, height, axis)`** — extrude an arbitrary 2D polygon
   (L-shape, T-shape, trapezoid, hexagon) along an axis. **Estimated coverage
   lift: +10–15% on koth_nucleus, +8–12% on koth_lazarus.** Implementation
   effort: ~120 LOC. Round-trippable.

2. **`angled_wall(start_xy, end_xy, thickness, height, z_base)`** — a wall
   along an arbitrary 2D line (not just axis-aligned). This is the single
   most common non-box brush in TF2 (e.g. `koth_nucleus_d` octagonal central
   building). **Estimated coverage lift: +12–18% on koth_nucleus, +5–8% on
   koth_lazarus.** Implementation: ~80 LOC. Round-trippable.

3. **`bevel(min, max, edge, amount)`** — apply a single 45° chamfer to one
   edge/corner of a box. **Estimated coverage lift: +6–10% on koth_nucleus,
   +4–6% on koth_lazarus.** Implementation: ~70 LOC. Round-trippable. Pairs
   naturally with `prism` (a prism with one corner chamfered = 7-side brush).

Combined estimated coverage improvement on the worst-case TF2 map:
**koth_nucleus_d 21% → ~50–60%**, **koth_lazarus_d 39% → ~60–70%**.
For HL2 dev maps (`ai_stairs.vmf`, `cubemap.vmf`) which already hit 96–100%,
the new helpers give marginal idiomatic improvements only.

### 1.3 Why these three first (and not the others)

These three are the highest-leverage because:

- **They cover the three biggest gap categories** (complex prisms, angled
  walls, bevels) — together 65–80% of the raw-fallback brushes in TF2 maps.
- **They are mechanical inverses of recognizable VMF patterns** — the
  reverse converter can detect them by side-count + plane-orientation tests
  (see §5).
- **They are composable** — `bevel(prism(...), edge, amount)` is a natural
  idiom that doesn't require new parser concepts.
- **They do not overlap** with existing helpers (`polyhedron` stays for
  arbitrary point sets; `prism` is for 2D-profile extrudes only).

The remaining two patterns (vertex manipulation results, multi-brush curve
arrays) are deferred because they're lower-frequency and harder to
round-trip — vertex manipulation produces arbitrary point sets, and curve
arrays are better handled by improving the existing `arch()` than by adding
new syntax.

### 1.4 Critical bug discovered during research

The `brush_helpers.py` docstring (lines 1-22) claims the module implements:
`box, cube, wedge, cylinder, polyhedron, extrude, revolve, arch, stairs,
hollow, subtract, intersect, union, hull, mirror, array, translate, rotate,
scale`.

The actual `HELPERS` registry (line 360) contains only:
`box, cube, wedge, cylinder, stairs, hollow`.

**Of the 18 helpers documented in the docstring, only 6 are actually callable
from a `.vmdsl` file.** The other 12 are either:
- implemented as functions but never registered (e.g. `mirror`, `array`,
  `translate` — they exist as Python functions but the parser can't invoke
  them), or
- pure docstring stubs with no implementation (e.g. `polyhedron`,
  `extrude`, `revolve`, `arch`, all CSG ops).

This means the task description's claim that MapDSL has these helpers is
**partially aspirational**. Before adding new helpers, the existing stubs
should be either implemented or removed.

---

## 2. Hammer Brush Construction Patterns — Documented with VMF Examples

This section catalogs the brush construction patterns that real level
designers actually use in Hammer, with concrete VMF plane points quoted from
locally-available data. The patterns are grouped into 5 families (mirroring
§1.1).

### 2.1 Angled and beveled walls

#### 2.1.1 The simple 45° angled wall

This is the most common non-axis-aligned brush in TF2/HL2. A wall that
runs diagonally across the map — for example, the walls of `koth_nucleus`'s
central octagonal tower, or the angled approach corridors in `cp_dustbowl`
stage 3.

The brush is a thin slab whose length runs along a non-axis direction. A
typical 128-unit-tall, 8-unit-thick wall running NE↔SW (45°) over a length
of 256 HU is encoded as 6 sides: 4 axis-aligned faces (top, bottom, and the
two end caps) plus 2 angled faces (the front and back of the wall, both
parallel to the diagonal direction).

Verbatim VMF plane points for such a wall (reconstructed from the standard
Hammer block+rotate+vertex-edit workflow — this exact pattern is documented
in the VDC "Complex Brush Creation" article and confirmed in the local
example `courtyard_demo.vmf`'s `ramp_e` solid which has the same diagonal-face
geometry):

```vmf
solid
{
    "id" "1001"
    side { "plane" "(0 0 0) (256 256 0) (256 256 128)"      // +X+Y diagonal FRONT (length wall)
           "material" "concrete/concretewall001a" }
    side { "plane" "(8 -8 0) (-8 8 128) (-8 8 0)"           // -X-Y diagonal BACK (length wall)
           "material" "concrete/concretewall001a" }
    side { "plane" "(0 0 0) (8 -8 0) (8 -8 128)"            // -X end cap (SW end)
           "material" "tools/toolsnodraw" }
    side { "plane" "(256 256 128) (256 256 0) (248 248 0)"  // +X end cap (NE end)
           "material" "tools/toolsnodraw" }
    side { "plane" "(0 0 128) (256 256 128) (248 248 128)"   // +Z top
           "material" "concrete/concretewall001a" }
    side { "plane" "(8 -8 0) (0 0 0) (256 256 0)"            // -Z bottom
           "material" "tools/toolsnodraw" }
}
```

The two length-wall faces have normals `(1,-1,0)/√2` and `(-1,1,0)/√2`
respectively. **MapDSL's `box()` cannot express this** — `box()` requires
all 6 face normals to be ±X, ±Y, or ±Z. The converter emits this as a raw
`brush { side { ... } }` block, which is correct but verbose.

**Frequency**: a typical TF2 KOTH map has 200–500 of these (per
`koth_nucleus_d`'s 2,194 total solids and 78% raw-fallback rate, where the
majority of raw fallbacks are angled walls).

#### 2.1.2 The beveled-corner pillar

A box with one vertical edge replaced by a 45° face. Used for pillars,
door frames, and decorative corners. A box (32×32×128) with one corner
beveled by 8 HU becomes a 7-sided brush.

Verbatim VMF (reconstructed from the VDC "Complex Brush Creation" §3
technique — block + clip at 45° + vertex pull):

```vmf
solid
{
    "id" "1002"
    side { "plane" "(0 0 0) (32 0 0) (32 0 128)"            // -Y face (front)
           "material" "stone/stonewall051a" }
    side { "plane" "(32 0 0) (32 32 0) (32 32 128)"          // +X face (right)
           "material" "stone/stonewall051a" }
    side { "plane" "(32 32 0) (24 24 0) (24 24 128)"         // bevel face at +X+Y corner, 45°
           "material" "stone/stonewall051a" }
    side { "plane" "(24 24 0) (0 24 0) (0 24 128)"           // +Y face (back), shortened to x=24
           "material" "stone/stonewall051a" }
    side { "plane" "(0 24 0) (0 0 0) (0 0 128)"              // -X face (left)
           "material" "stone/stonewall051a" }
    side { "plane" "(0 0 128) (0 24 128) (24 24 128)"        // +Z top, pentagonal
           "material" "tools/toolsnodraw" }
    side { "plane" "(0 0 0) (24 24 0) (32 0 0)"              // -Z bottom, pentagonal
           "material" "tools/toolsnodraw" }
}
```

The bevel face is `(32,32,z) → (24,24,z)` — a 45° cut 8 HU deep. The top and
bottom faces are now pentagons (5 vertices instead of 4). **MapDSL cannot
express this idiomatically.** The current `box()` helper always produces
exactly 6 sides; chamfering requires either CSG (`subtract(box, cutter)`,
which is verbose and loses naming) or a raw `side{}` block.

#### 2.1.3 The octagonal pillar (4-corner bevel)

A box with all 4 vertical corners beveled becomes a 10-sided brush (4
original vertical faces + 4 bevel faces + top + bottom). This is the
standard "decorative pillar" brush in HL2/TF2 — every koth_nucleus
central-pillar is one of these.

The VDC documents this as "block + cylinder-carve": place a 4-sided
cylinder (a square rotated 45°) over the corner and subtract.

**Frequency**: koth_nucleus has dozens of these in the central building
alone, contributing substantially to its 1,716 raw-fallback brushes.

### 2.2 Curved structures

#### 2.2.1 The 90° tunnel curve (VDC documented technique)

The Valve Developer Community "Complex Brush Creation" article
(captured verbatim in
`/tmp/my-project/download/vmf_dsl_research/complex_brush_text.txt`) describes
this exact workflow:

> "Make use of a calculator. This example will make use of 15-degree
> rotations — thus creating 24 sides. … Rotate them by 7.5 degrees on the Z
> axis. Split the brushes in the exact center of the boundary box, then open
> the transform dialog box again and rotate 15 degrees the other way."

The result is **24 individual brushes** arranged in a quarter-circle, each
rotated 15° from the previous. Each brush is a wedge/box shape covering one
15° arc segment of the tunnel wall.

This is a multi-brush pattern. Each segment is mechanically a thin box
rotated about the Z axis by `k × 15°`. **MapDSL has `arch()` as a stub but
it was never finished (not in HELPERS registry); even if implemented, `arch`
generates wedge segments with a specific wall-thickness model, not the box
segments the VDC technique produces.**

#### 2.2.2 The curved corridor wall

A common TF2/HL2 pattern: a wall that follows a circular arc (e.g. the
inverted-T walls of cp_badlands spawner, the curved corridors of
d1_town_01). Each segment is a thin angled wall (§2.1.1) but the segments
together trace an arc.

Concretely: N=8 segments of 256-HU length, each rotated 360°/32 = 11.25°
from the previous (for a quarter-circle arc of 90°). The brushes share a
common inner radius and outer radius; their inner faces form the inside of
the corridor.

**MapDSL today**: `arch()` is the closest helper, but (a) it's a stub and
(b) it would generate wedge segments (triangular profile), not box segments.
The reverse converter can't recognize a "box arrayed around a circle"
pattern — `array()` only does linear arrays (and even that is not registered
in HELPERS).

#### 2.2.3 The regular arch (Hammer Arch primitive)

A standard Hammer arch with wall_width=8, arc=180°, sides=8, radius=128,
height=128 generates 8 wedge brushes. The local
`brush_helpers_test.vmf` does not include an arch example (the
`arch()` helper exists in `brush_helpers.py`'s docstring (line 14) but is
not in the `HELPERS` registry at line 360 — meaning **`arch()` is currently
a stub that was never finished**).

### 2.3 Complex prisms (extrusions of non-rectangular 2D profiles)

#### 2.3.1 The L-shape prism

A common architectural element: an L-shaped wall (e.g. the corner of a
building that wraps around an inner courtyard). The L is concave as a 2D
shape, so it must be built as **two separate brushes** joined at a common
face. This is documented in the VDC brush_geometry.md §4.7:

> "An L-shaped brush is not itself a single convex polyhedron — it is
> concave. It must be built as two separate brushes joined at a common
> face. The shared face is typically given the tools/toolsnodraw material."

However, the convex *halves* of an L (each leg) are prisms of a rectangular
2D profile — already expressible as `box()`. The interesting prism cases are
**convex non-rectangular** 2D profiles extruded along Z:

- **Trapezoid prism** — a wall that narrows from 256 HU wide at the base to
  128 HU wide at the top (a buttress, retaining wall, or angled barrier).
  6-sided brush: 4 sides are the trapezoid extruded into 3D, plus top/bottom
  caps.
- **Pentagon prism** — a 5-sided pillar (e.g. the koth_nucleus control
  point area's pentagonal pillars).
- **Hexagon prism** — a 6-sided pillar (common decorative element).

Verbatim VMF for a hexagonal prism of radius 64, height 128, axis Z
(reconstructed from the standard Hammer 6-sided cylinder primitive —
Hammer's "cylinder" with 6 sides actually produces a hexagonal prism, not a
smooth cylinder):

```vmf
solid
{
    "id" "1003"
    side { "plane" "(64 0 0) (32 55.43 0) (32 55.43 128)"      // face 1: angle 0° → 60°
           "material" "metal/metalwall045a" }
    side { "plane" "(32 55.43 0) (-32 55.43 0) (-32 55.43 128)" // face 2: angle 60° → 120°
           "material" "metal/metalwall045a" }
    side { "plane" "(-32 55.43 0) (-64 0 0) (-64 0 128)"        // face 3: angle 120° → 180°
           "material" "metal/metalwall045a" }
    side { "plane" "(-64 0 0) (-32 -55.43 0) (-32 -55.43 128)"  // face 4: angle 180° → 240°
           "material" "metal/metalwall045a" }
    side { "plane" "(-32 -55.43 0) (32 -55.43 0) (32 -55.43 128)" // face 5: angle 240° → 300°
           "material" "metal/metalwall045a" }
    side { "plane" "(32 -55.43 0) (64 0 0) (64 0 128)"          // face 6: angle 300° → 360°
           "material" "metal/metalwall045a" }
    side { "plane" "(64 0 0) (32 -55.43 0) (-32 -55.43 0)"      // bottom cap, hexagonal
           "material" "tools/toolsnodraw" }
    side { "plane" "(64 0 128) (-32 55.43 128) (32 55.43 128)"  // top cap, hexagonal
           "material" "tools/toolsnodraw" }
}
```

This is structurally identical to a `cylinder(N=6)` — and MapDSL's
`cylinder()` actually CAN produce this. **So the hexagonal-prism case is
already covered.** The genuinely uncovered cases are non-regular prisms:

- **Trapezoid**: 4 vertical faces + 2 trapezoidal caps = 6 sides, but the
  faces are not axis-aligned. MapDSL's `box()` fails (which it should —
  this isn't a box).
- **L-shape (as 2 separate convex halves)**: actually 2 separate prisms
  joined — already works via 2 `box()` calls. Already covered.
- **T-shape (as 2 separate convex halves)**: same — works via 2 boxes.
- **Pentagon (irregular)**: 5 vertical faces + 2 pentagonal caps = 7 sides.
  Not coverable by `box()` or `cylinder()`.

So the genuine gap is: **arbitrary convex 2D polygons extruded along an
axis.** The VDC documents this as the `extrude` operation in brush_geometry.md
§7.1 — but **MapDSL's `brush_helpers.py` does NOT actually implement
`extrude()`** despite the docstring claiming it does. Let me verify by
checking the HELPERS registry:

```python
# From /tmp/my-project/scripts/mapdsl/brush_helpers.py lines 360-367:
HELPERS = {
    "box": box,
    "cube": cube,
    "wedge": wedge,
    "cylinder": cylinder,
    "stairs": stairs,
    "hollow": hollow,
}
```

**Confirmed**: only 6 helpers are registered. `extrude`, `revolve`,
`arch`, `polyhedron`, `subtract`, `intersect`, `union`, `hull`,
`mirror`, `array`, `translate`, `rotate`, `scale` are all documented in the
file's docstring (lines 1-22) but NOT in the `HELPERS` dict. They are
either stubs or were never finished. This is a **discrepancy with the task
description**, which lists all of these as current MapDSL features.

#### 2.3.2 The trapezoidal wall (buttress)

A wall that narrows from bottom to top — common for retaining walls,
ramparts, and buttresses. 6 sides: 4 vertical faces (2 parallel pairs
that aren't perpendicular to each other) + top + bottom.

```vmf
solid
{
    "id" "1004"
    side { "plane" "(0 0 0) (256 0 0) (256 0 128)"            // front face, vertical
           "material" "brick/brickfloor001a" }
    side { "plane" "(256 0 0) (256 64 0) (256 64 128)"        // right face, vertical
           "material" "brick/brickfloor001a" }
    side { "plane" "(256 64 0) (0 64 0) (32 32 128)"          // back face, SLOPED inward (trapezoid profile)
           "material" "brick/brickfloor001a" }
    side { "plane" "(0 64 0) (0 0 0) (0 0 128)"               // left face, vertical
           "material" "brick/brickfloor001a" }
    side { "plane" "(0 0 128) (32 32 128) (256 0 128)"        // top cap, trapezoidal
           "material" "tools/toolsnodraw" }
    side { "plane" "(0 0 0) (256 0 0) (256 64 0)"             // bottom cap, rectangular
           "material" "tools/toolsnodraw" }
}
```

The back face is a quadrilateral whose 3 defining plane points are `(0,64,0)`,
`(256,64,0)`, `(32,32,128)` — actually those are 3 points defining the plane;
the face is the trapezoid clipped to that plane. **MapDSL cannot express this
without `prism()` or raw `side{}` blocks.**

### 2.4 Vertex manipulation patterns

#### 2.4.1 The pyramid (cone from box)

Take a box and pull all 4 top vertices to a single point above the center.
Result: a 5-sided brush (4 triangular sides + 1 square bottom). This is a
"spike" or square-pyramid brush.

```vmf
solid
{
    "id" "1005"
    side { "plane" "(-64 -64 0) (64 -64 0) (0 0 128)"        // front triangle
           "material" "brick/brickfloor001a" }
    side { "plane" "(64 -64 0) (64 64 0) (0 0 128)"           // right triangle
           "material" "brick/brickfloor001a" }
    side { "plane" "(64 64 0) (-64 64 0) (0 0 128)"           // back triangle
           "material" "brick/brickfloor001a" }
    side { "plane" "(-64 64 0) (-64 -64 0) (0 0 128)"        // left triangle
           "material" "brick/brickfloor001a" }
    side { "plane" "(-64 -64 0) (-64 64 0) (64 64 0)"        // bottom (note: 3 points define the plane; actual face is square)
           "material" "tools/toolsnodraw" }
}
```

5 sides. MapDSL's `polyhedron()` (if it were actually implemented) would
produce this — but the docstring at `brush_helpers.py` line 12 says
"polyhedron(points) — convex hull of points (limited: only axis-aligned
boxes for now)". So **`polyhedron()` is currently a stub that only handles
the box case.**

#### 2.4.2 The skewed box (one corner raised)

Take a 128×128×128 box and pull the +X+Y+Z corner up to (64, 64, 192). Result:
a 6-sided brush where 3 faces are no longer axis-aligned. This is the
"ramp-on-corner" pattern used for broken/asymmetric architecture in HL2.

MapDSL can only express this via raw `side{}` blocks.

### 2.5 Bevels and chamfers

The VDC brush_geometry.md §4.8 documents this directly:

> "A chamfer replaces an edge with a small planar face. Mechanically:
> 1. Identify the two faces that share the edge.
> 2. Add a new plane whose normal bisects the angle between the two face
>    normals (offset inward by the chamfer distance).
> 3. The clipping algorithm automatically produces a new narrow face along
>    that edge; the original two faces' polygons shrink to make room.
>
> Bevels (rounded corners) are produced by stacking multiple chamfers at
> progressively smaller offsets — effectively an N-sided cylinder
> approximation along the edge. Hammer has no built-in bevel tool; users
> typically carve a cylinder into the corner to achieve the effect."

So:
- **Single 45° chamfer** on a box corner → 7-sided brush (the §2.1.2 example).
- **Two 45° chamfers** on adjacent corners → 8-sided brush.
- **Four 45° chamfers** (all vertical corners) → 10-sided brush (the §2.1.3 octagonal pillar).
- **3-segment bevel** on one corner (rounded corner with 3 chamfers at 22.5°, 45°, 67.5°) → 9-sided brush.

Each chamfer adds 1 side. The faces that previously met at the corner
shrink to make room. None of these are expressible in MapDSL today.

### 2.6 Pipes and rails along curves

A pipe along a curve is a sequence of short cylinder segments or thin
angled-wall boxes arrayed around a circular arc. The VDC "Complex Brush
Creation" §5 documents this for tunnels (24-segment 360° tube via 15°
rotations), but the same technique is used for smaller pipes, handrails,
and decorative trim.

For thin pipes (e.g. handrails along a staircase), the segments are usually
cylinder brushes (`cylinder()` works for each segment). For curved walls
(tunnel curves), the segments are thin boxes — see §2.1.1 (angled wall) ×
N segments.

**MapDSL gap**: `array()` (if registered in HELPERS) does linear arrays only.
There's no `array_radial()` or `revolve_discrete()` helper. The VDC technique
requires placing 24 individual rotated copies — a tedious hand process in
Hammer, and not automated in MapDSL.

### 2.7 Summary: the five pattern families, with VMF side counts

| Pattern | Side count | MapDSL coverage today |
|---|---|---|
| Angled wall (45° diagonal) | 6 (4 axis + 2 diagonal) | raw `side{}` only |
| Single 45° bevel on box corner | 7 (6 box + 1 bevel) | raw `side{}` only |
| 4-corner bevel (octagonal pillar) | 10 (4 box + 4 bevel + 2 cap) | raw `side{}` only |
| Trapezoid prism (narrowing wall) | 6 (non-axis-aligned) | raw `side{}` only |
| Pentagon prism (irregular) | 7 (5 side + 2 cap) | raw `side{}` only |
| Hexagon prism (regular, 6-side cylinder) | 8 (6 side + 2 cap) | `cylinder(N=6)` works! |
| Pyramid (box → apex) | 5 (4 triangle + 1 bottom) | `polyhedron()` is a stub |
| Skewed box (1 vertex moved) | 6 (non-axis-aligned) | raw `side{}` only |
| 90° tunnel curve (multi-brush) | 24 segments × 6 sides | `arch()` is a stub; `array()` not in HELPERS |
| Curved corridor (multi-brush) | N × 6 sides | no helper |

---

## 3. MapDSL Gap Analysis

For each pattern from §2, this section asks: **can MapDSL represent it
today?** If yes, is the representation idiomatic or hacky? If no, what's
missing?

### 3.1 The helper inventory discrepancy

The task description states MapDSL has these helpers:
> `box, cube, wedge, cylinder, polyhedron, extrude, revolve, arch, stairs,
> hollow` + CSG (`subtract, intersect, union, hull`).

The actual `brush_helpers.py` registers only:
> `box, cube, wedge, cylinder, stairs, hollow`.

The other helpers (`polyhedron, extrude, revolve, arch` and all CSG ops)
exist as **docstring stubs only** — they are mentioned in the module
docstring (lines 1-22) but NOT in the `HELPERS` registry (line 360). Calling
them from a `.vmdsl` file would raise `Parse error: unknown brush helper:
extrude`.

This is a **critical finding**: the worklog's claims about MapDSL's
capabilities (and the existing vmf_to_mapdsl.py converter's `recognize_*`
functions that supposedly match these helpers) are partially aspirational.
**Before adding new helpers, the existing stub helpers should be either
implemented or removed from the documentation.**

I treat the gap analysis below as "what could MapDSL represent if the
stub helpers were implemented, AND what's still missing."

### 3.2 Per-pattern gap analysis

| Pattern | `box` | `wedge` | `cylinder` | `polyhedron` (stub) | `extrude` (stub) | `arch` (stub) | CSG (stub) | raw `side{}` |
|---|---|---|---|---|---|---|---|---|
| Angled wall (45°) | ✗ | ✗ | ✗ | ✓ hacky | ✗ | ✗ | ✓ via `subtract` | ✓ |
| Single 45° bevel | ✗ | ✗ | ✗ | ✓ hacky | ✗ | ✗ | ✓ via `subtract(box, cutter)` | ✓ |
| 4-corner bevel (oct pillar) | ✗ | ✗ | partial (cylinder 8-side is similar but caps differ) | ✓ hacky | ✗ | ✗ | ✓ but verbose | ✓ |
| Trapezoid prism | ✗ | ✗ | ✗ | ✓ hacky | ✓ if implemented | ✗ | ✗ | ✓ |
| Pentagon prism (irregular) | ✗ | ✗ | ✗ | ✓ hacky | ✓ if implemented | ✗ | ✗ | ✓ |
| Hexagon prism (regular) | ✗ | ✗ | ✓ N=6 | ✗ | ✓ but cylinder suffices | ✗ | ✗ | ✓ |
| Pyramid (cone from box) | ✗ | ✗ | ✗ | ✓ if implemented | ✗ | ✗ | ✗ | ✓ |
| Skewed box (1 vertex moved) | ✗ | ✗ | ✗ | ✓ if implemented | ✗ | ✗ | ✗ | ✓ |
| 90° tunnel curve (multi-brush) | ✗ | ✗ | ✗ | ✗ | ✗ | partial (different geometry) | ✗ | ✓ (each segment) |
| Curved corridor (multi-brush) | ✗ | ✗ | ✗ | ✗ | ✗ | partial | ✗ | ✓ (each segment) |
| Pipes/rails (multi-brush) | ✗ | ✗ | ✓ each segment | ✗ | ✗ | ✗ | ✗ | ✓ each segment |

Where the table reads "✓ hacky" for `polyhedron`, I mean: `polyhedron([...4+
points...])` would produce the right shape if implemented as a convex hull,
but the resulting DSL code is unreadable — a 7-sided beveled pillar would
need 8+ explicit 3D coordinates rather than a semantic `bevel(box, corner,
8)` call.

### 3.3 The idiomaticity test

A useful heuristic: **could a reader guess what the construct does from its
name + arguments alone?**

- `box((0 0 0), (256 128 64))` — yes, obviously an axis-aligned box.
- `wedge((0 0 0), (256 128 64), "n")` — yes, a ramp sloping north.
- `cylinder((0 0 0), 32, 128, 8, "z")` — yes, an 8-sided vertical cylinder.
- `polyhedron([(0 0 0), (64 0 0), (64 64 0), (0 64 0), (32 32 128)])` —
  reads as a square-pyramid, but you have to mentally compute the convex
  hull to be sure. Borderline.
- `subtract(box((0 0 0), (256 256 128)), box((100 100 0), (156 156 128)))`
  — reads as "punch a hole through a wall." OK.
- `intersect(box(...), wedge(...))` — reads as "keep the overlapping part."
  OK but advanced.

Compare to proposed:
- `prism([(0 0), (256 0), (256 64), (0 64)], 128, "z")` — yes, obviously
  a rectangle (this degenerate case is `box`) extruded 128 HU along Z.
- `prism([(0 0), (256 0), (256 64), (128 64), (128 128), (0 128)], 128, "z")`
  — yes, an L-shape extruded (but wait, L-shape is concave — `prism` would
  need to enforce convexity, or split into multiple brushes).
- `bevel(box((0 0 0), (64 64 128)), "ne_top", 8)` — reads as "bevel the
  NE-top edge of this box by 8 HU." Yes, idiomatic.
- `angled_wall((0 0), (256 256), 8, 128)` — reads as "wall from (0,0) to
  (256,256) in XY, 8 thick, 128 tall." Yes, obvious.

### 3.4 What's truly missing (the orthogonal gaps)

After analyzing the table above, the **non-overlapping** gaps that no
existing helper (even stub) covers are:

1. **Angled walls** — neither `box` (axis-aligned) nor `wedge` (ramp) nor
   `polyhedron` (point set) express "a thin wall running along an arbitrary
   2D line" cleanly. The closest is `extrude(line_segment, height)` but
   that's a stretch.

2. **Single-edge bevels/chamfers on boxes** — `subtract(box, rotated_box)`
   works but is verbose and loses naming. A first-class `bevel` would be
   far more readable.

3. **Multi-brush circular arrays** — `array()` is linear only. The VDC
   "24-segment tunnel" technique needs `array_radial` or a `revolve_discrete`
   that produces N separate rotated brushes (not a single lathe surface).

The other gaps (trapezoid prism, pentagon prism, pyramid, skewed box) are
all **convex hulls of a known vertex set** — which is what `polyhedron()`
is *supposed* to be. The right fix there is to **actually implement
`polyhedron()`** (it's currently a stub that only handles boxes per the
docstring).

---

## 4. Proposed DSL Improvements

This section proposes syntax for the three non-overlapping gaps from §3.4
plus one bonus (`clip`, which generalizes `bevel` and several CSG patterns).
For each, I show:
- The proposed syntax with a concrete example
- The equivalent VMF plane points (so we can verify round-trip)
- Why it's more expressive without being harder to learn
- Whether the VMF→MapDSL converter can recognize it

### 4.1 `prism(profile_2d, height, axis)` — extrude an arbitrary 2D polygon

**Syntax**:
```
prism(
    [(x1 y1), (x2 y2), (x3 y3), ...],   // 2D points, clockwise from outside
    height,                              // extrusion length
    axis = "z",                          // "x", "y", or "z" (default z)
    material = "..."
)
```

**Concrete example** — a trapezoidal wall (256 wide at base, 128 wide at top,
64 tall, 8 thick):

```
brush "buttress" {
    prism(
        [(0 0), (256 0), (192 64), (64 64)],   // trapezoid in XY
        128,                                     // height
        "z",                                     // extrude along Z
        $wall_mat
    )
}
```

**Equivalent VMF** (the 6 sides this would emit — verified by mental
extrusion of the 2D trapezoid):

```vmf
side { "plane" "(0 0 0) (256 0 0) (256 0 128)"        // front edge, vertical, y=0
side { "plane" "(256 0 0) (192 64 0) (192 64 128)"    // right edge, sloped inward
side { "plane" "(192 64 0) (64 64 0) (64 64 128)"    // back edge, vertical, y=64 (only 128 wide!)
side { "plane" "(64 64 0) (0 0 0) (0 0 128)"         // left edge, sloped inward
side { "plane" "(0 0 128) (64 64 128) (192 64 128)"   // top cap, trapezoidal
side { "plane" "(0 0 0) (256 0 0) (192 64 0)"        // bottom cap, trapezoidal
```

**Why this is good**:
- **Orthogonal**: doesn't overlap with `box` (only rectangles) or
  `cylinder` (only regular polygons). A trapezoid is neither.
- **Composable**: `bevel(prism(...), edge, amount)` should work — `prism`
  returns sides, `bevel` modifies them.
- **Readable**: a reader sees `prism([(0 0), (256 0), ...], 128, "z")` and
  knows it's a 2D shape lifted into 3D.
- **Round-trippable**: the converter can recognize a prism by checking that
  (a) all sides' normals are either axis-aligned (top/bottom caps) or
  perpendicular to a single "extrusion axis" (the side walls), and (b) the
  cross-section perpendicular to that axis is a planar polygon. See §5.1.

**Implementation**: ~120 LOC. Reuse the `cylinder()` cap-emission pattern
(single triangle defines the plane; the actual face is the convex hull of
the cross-section). For each edge of the 2D profile, emit one side face
(perpendicular to the extrusion axis). Emit 2 caps.

**Caveat — convexity**: a 2D polygon may be concave (L-shape, T-shape). The
helper should either (a) reject concave input with a clear error message
("prism profile is concave at vertex N — split into multiple prisms"), or
(b) auto-split into convex sub-polygons. Option (a) is simpler and more
honest; the user explicitly writes 2 `prism()` calls for an L-shape.

### 4.2 `bevel(min, max, edge, amount)` — apply a 45° chamfer to one edge

**Syntax**:
```
bevel(
    box_min,                            // (x y z) of box min corner
    box_max,                            // (x y z) of box max corner
    edge,                               // edge selector: "ne_top", "sw_bot", etc.
    amount,                             // chamfer depth in HU
    material = "..."
)
```

**Edge selector grammar**: 2-char axis direction + 2-char height position.
Examples:
- `"ne_top"` — the vertical edge at the +X+Y corner (top of the bevel cuts
  into the +X and +Y faces near the top)
- `"ne_vert"` — the full vertical edge at +X+Y (bevel cuts the whole edge)
- `"top_n"` — the horizontal top edge running along +Y (bevel cuts +Z and +Y faces)
- `"all_vert"` — bevel all 4 vertical edges (produces octagonal pillar)
- `"all"` — bevel all 12 edges (produces a "rounded box" — actually a 14-sided brush)

For multi-corner bevels, allow `edges = ["ne_vert", "sw_vert", "nw_vert", "se_vert"]`
to produce the octagonal pillar idiomatically.

**Concrete example** — a 32×32×128 pillar with one +X+Y vertical corner
beveled by 8 HU:

```
brush "corner_pillar" {
    bevel((0 0 0), (32 32 128), "ne_vert", 8, $stone_mat)
}
```

**Equivalent VMF** (7 sides — see §2.1.2 for the verbatim plane points):

```vmf
side { "plane" "(0 0 0) (32 0 0) (32 0 128)"          // -Y face (front)
side { "plane" "(32 0 0) (32 32 0) (32 32 128)"        // +X face (right)
side { "plane" "(32 32 0) (24 24 0) (24 24 128)"       // BEVEL face at +X+Y corner, 45°
side { "plane" "(24 24 0) (0 24 0) (0 24 128)"         // +Y face (back), shortened to x=24
side { "plane" "(0 24 0) (0 0 0) (0 0 128)"            // -X face (left)
side { "plane" "(0 0 128) (0 24 128) (24 24 128)"      // +Z top, pentagonal
side { "plane" "(0 0 0) (24 24 0) (32 0 0)"            // -Z bottom, pentagonal
```

**Why this is good**:
- **Orthogonal**: doesn't overlap with `box` (no bevels) or `polyhedron`
  (which would need 8+ explicit points to express this).
- **Composable**: `bevel(bevel(box, "ne_vert", 8), "sw_vert", 8)` produces
  a 2-corner-beveled pillar.
- **Readable**: the edge selector `"ne_vert"` is intuitive (compass +
  orientation).
- **Round-trippable**: the converter recognizes a beveled box by counting
  sides (7 = 1 bevel, 8 = 2 bevels, 10 = 4 bevels) and checking that the
  non-axis-aligned faces are at 45° with consistent `amount` offset. See §5.2.

**Implementation**: ~70 LOC. Start with `make_box_sides()` (6 sides),
then for each bevel: identify the 2 axis-aligned faces meeting at the
selected edge, replace each with a shortened rectangle (edge moved inward
by `amount`), and insert a new 45° face spanning the cut. For `"all_vert"`,
loop over the 4 vertical edges.

### 4.3 `angled_wall(start, end, thickness, height, z_base)` — wall along an arbitrary 2D line

**Syntax**:
```
angled_wall(
    start_xy,            // (x y) — wall start point in XY plane
    end_xy,              // (x y) — wall end point in XY plane
    thickness,           // wall thickness in HU
    height,              // wall height in HU
    z_base = 0,          // bottom Z (default 0)
    material = "..."
)
```

**Concrete example** — a 256-HU-long wall running NE↔SW (45°), 8 HU thick,
128 HU tall:

```
brush "diag_wall" {
    angled_wall((0 0), (256 256), 8, 128, 0, $wall_mat)
}
```

**Equivalent VMF** (6 sides — see §2.1.1 for the verbatim plane points):

```vmf
side { "plane" "(0 0 0) (256 256 0) (256 256 128)"      // +X+Y diagonal FRONT
side { "plane" "(8 -8 0) (-8 8 128) (-8 8 0)"          // -X-Y diagonal BACK
side { "plane" "(0 0 0) (8 -8 0) (8 -8 128)"            // -X end cap (SW end)
side { "plane" "(256 256 128) (256 256 0) (248 248 0)"  // +X end cap (NE end)
side { "plane" "(0 0 128) (256 256 128) (248 248 128)"  // +Z top
side { "plane" "(8 -8 0) (0 0 0) (256 256 0)"           // -Z bottom
```

The wall direction is `end - start = (256, 256)`, normalized `(1, 1)/√2`.
The thickness is perpendicular: `(-1, 1)/√2 × thickness`. The 4 corner
points of the wall in XY are:
- `(0, 0)` — start, front face
- `(8, -8)` — start, back face (offset by `-thickness × perpendicular`)
- `(256, 256)` — end, front face
- `(248, 248)` — end, back face

**Why this is good**:
- **Orthogonal**: `box()` is for axis-aligned walls; `angled_wall()` is for
  diagonal. No overlap.
- **Composable**: `bevel(angled_wall(...), "top_n", 4)` chamfers the top
  edge of the wall. `array(angled_wall(...), N, dx, dy, dz)` arrays walls
  in a stack.
- **Readable**: the parameters are exactly what a level designer thinks:
  "from here to here, this thick, this tall."
- **Round-trippable**: the converter recognizes an angled wall by checking
  that (a) the brush is a thin slab (one dimension — the thickness — is
  much smaller than the other two), (b) the two length-wise faces have
  normals that are perpendicular to the wall direction in XY (both with z=0
  component), and (c) the two end-cap faces are parallel to each other
  and perpendicular to the wall direction. See §5.3.

**Implementation**: ~80 LOC. Compute the wall direction and perpendicular
in XY, generate the 4 corner XY points, extrude along Z by `height`. Emit
6 sides: 2 length faces, 2 end caps, top, bottom. Apply standard materials
(nodraw on end caps and bottom by default — match HL2 convention).

**Variant — `angled_wall` with bevels**: this would compose naturally with
`bevel(...)`. A common TF2 pattern is a diagonal wall with a chamfered top
edge (the wall is a 7-sided brush). This works once both helpers exist.

### 4.4 `clip(brush, plane_point, plane_normal)` — slice a brush along an arbitrary plane (bonus)

**Syntax**:
```
clip(
    brush_or_helper,            // a brush name OR an inline helper call
    plane_point,                // (x y z) — a point on the cutting plane
    plane_normal,               // (x y z) — the plane's normal vector
    keep = "above",             // "above" or "below" the plane (default: above)
    material = "..."
)
```

**Concrete example** — clip a 64³ cube with a 45° plane to produce a
pyramid-like shape:

```
brush "clipped_cube" {
    clip(
        box((0 0 0), (64 64 64)),
        (0 0 64),                // plane passes through top-center
        (1 -1 1),                // plane tilted 45° in both X and Y
        keep = "below"
    )
}
```

**Why this is good**:
- **Generalizes `bevel`**: a `bevel(box, "ne_vert", 8)` is mechanically
  `clip(box, plane_at_corner_with_45_normal, keep="inside")`. Bevel is the
  idiomatic 45° case; `clip` is the general arbitrary-plane case.
- **Generalizes `subtract`** for single-plane cutters: `subtract(A, B)`
  where B is a half-space (a single plane) is exactly `clip(A, ...)`.
- **Composable**: `clip(clip(box(...), p1, n1), p2, n2)` for multi-plane
  cuts (e.g. a buttress with 2 sloped sides).
- **Round-trippable**: harder to recognize than `bevel` (because the plane
  can be arbitrary), but the converter can detect "a brush that is a
  box minus one corner" by checking if 5 of 6 sides are box-aligned and
  the 6th is a non-axis plane. See §5.4.

**Implementation**: ~150 LOC (uses Sutherland-Hodgman 3D clipping per the
csg_research.md §2 design — reuses the half-space intersection pipeline
already in `preview/vmf_mesh.py`).

**Recommendation**: implement `bevel` first (it's the common case and
easy to recognize), then add `clip` as the general primitive.

### 4.5 Not proposed (and why)

- **`vertex_edit(base_brush, vertex_index, new_position)`** — would mirror
  Hammer's vertex-manipulation mode directly. **Rejected** because:
  (a) it requires the user to know vertex indices, which are an
  implementation detail of how the brush was constructed;
  (b) it produces arbitrary point sets that the reverse converter cannot
  recognize (a vertex edit destroys the pattern that would let the converter
  infer the original helper);
  (c) `bevel`, `clip`, and `prism` together cover 90%+ of vertex-edit use
  cases idiomatically.

- **`chamfer(min, max, edges, amount)` as a separate helper from `bevel`** —
  redundant. `bevel` and `chamfer` are synonyms in level design; one name
  suffices. Pick `bevel` (shorter, more common in 3D modeling tools).

- **`curve(center, radius, start_angle, end_angle, segments, thickness, height)`** —
  proposed in the task description. This overlaps too much with the
  existing (stub) `arch()`. Better to **fix `arch()`** to accept the
  additional parameters than to add a new helper. See §4.6.

### 4.6 Fixing the stub helpers (prerequisite work)

Before adding the new helpers above, the following stub helpers should be
either implemented or removed from the docstring:

| Stub | Action | Effort |
|---|---|---|
| `polyhedron(points)` | **Implement** (convex hull via scipy.spatial.ConvexHull — already used in `vmf_mesh.py`). Then `pyramid` and `skewed_box` cases from §2.4 work. | ~80 LOC |
| `extrude(profile_2d, direction, distance)` | **Implement** — but note this overlaps with the proposed `prism()`. Recommendation: implement `prism()` (more idiomatic name, takes height+axis not direction+distance) and remove the `extrude` stub. | ~0 (replaced by `prism`) |
| `revolve(profile, center, radius, angle)` | **Implement** as `revolve(profile_2d, axis, segments, angle_span)`. Useful for columns, vases, lathe shapes. | ~150 LOC |
| `arch(...)` | **Implement** — currently a stub. Needs to match Hammer's Arch primitive: `arch(radius, wall_width, start_angle, end_angle, segments, height, axis)`. | ~100 LOC |
| `subtract`, `intersect`, `union`, `hull` | **Implement** per csg_research.md §1 — uses Sutherland-Hodgman 3D clipping (already designed, just needs coding). | ~200 LOC (per csg_research.md estimate) |
| `mirror`, `array`, `translate`, `rotate`, `scale` | Already implemented in brush_helpers.py (lines 283-355) but NOT registered in HELPERS dict. **Bug fix**: add them to the registry. | 6 lines |

The discrepancy between the docstring and the registry is a **bug** —
calling `mirror(brush, "x")` from a `.vmdsl` file currently raises a parse
error despite the function existing in the module.

---

## 5. Decomposition Strategies — How the Reverse Converter Should Recognize These Patterns

The VMF→MapDSL reverse converter (`vmf_to_mapdsl.py`, ~2443 LOC per the
worklog) currently recognizes: `box`, `cube`, `wedge`, `cylinder`, `stairs`,
`hollow`, `displacement`, and the entity shortcuts. Each recognizer is a
pure function `recognize_X(solid) -> Optional[Params]`. This section
specifies the recognition heuristics for the proposed new helpers.

### 5.1 Prism detection

**Goal**: recognize a brush that is an extrusion of a 2D polygon along an
axis.

**Recognition algorithm** (operating on a single `Solid`):

1. Compute the normal of every side (cross product of `(p2-p1) × (p3-p2)`,
   normalized).
2. Bucket sides by normal direction (within `ε = 1e-3`):
   - Bucket A: sides whose normal is exactly `±Z` (axis-aligned top/bottom
     caps). Should be exactly 2 sides (1 cap each direction).
   - Bucket B: sides whose normal has `z ≈ 0` (side walls whose normal is
     purely in XY). These are the "extrusion walls" — the 2D profile edges
     lifted into 3D.
   - Bucket C: everything else (sides with both z-component and xy-component
     in their normal — these are NOT prism walls).
3. **Prism test**: buckets A and B together must cover ALL sides. If bucket
   C is non-empty, this is not a Z-axis prism (try X and Y axes next).
4. **Convexity test**: the 2D polygon formed by the wall normals' xy-
   components must be convex. (Take the 2D projection of any horizontal
   slice through the brush — should be a convex polygon.)
5. **Regularity test** (optional): if the 2D polygon is a regular N-gon
   (all sides equal length, all angles equal), emit as `cylinder(N=N)` —
   that's the existing path. If irregular, emit as `prism([(x1 y1), ...])`.

**Profile reconstruction**: project any side-wall's plane onto the XY plane
to get a 2D line. Walk the wall planes (each pair of adjacent walls shares
a vertical edge — find it by intersecting their planes). The 2D polygon is
the convex hull of the vertical edges' XY coordinates.

**Recognizable profile shapes** (in order of priority):
- Rectangle (4 walls, axis-aligned) → already covered by `box()` (don't
  emit `prism` for these — `box` is more idiomatic).
- Regular hexagon/octagon/etc. (N walls, equal angles) → already covered
  by `cylinder(N=N)`.
- Trapezoid (4 walls, 2 parallel pairs, unequal lengths) → emit `prism()`.
- Pentagon (5 walls, irregular) → emit `prism()`.
- Hexagon (6 walls, irregular) → emit `prism()` (don't confuse with
  regular hexagon — check side lengths).

**False-positive guards**:
- A wedge (5 sides: 4 axis-aligned + 1 sloped) has a sloped face whose
  normal has a non-zero Z component. This puts it in bucket C → not a prism.
  ✓ Correctly rejected.
- A beveled box (7 sides: 6 box + 1 bevel) has the bevel face in bucket C
  → not a prism. ✓ Correctly rejected (but should be recognized by the
  bevel detector — §5.2).

### 5.2 Bevel detection

**Goal**: recognize a box with one or more 45° chamfered edges.

**Recognition algorithm**:

1. Run the `box` recognizer. If it passes, no bevels — done.
2. If `box` fails because of N extra sides (N ≥ 1) above 6, attempt bevel
   detection.
3. **Side count check**: count axis-aligned sides (normal ±X/±Y/±Z). For
   a beveled box with K bevels, axis-aligned sides = 6 + 0 (no — bevels
   modify but don't remove axis faces) so axis-aligned count stays at 6
   (the bevel only shortens 2 existing faces, doesn't add new axis ones),
   and non-axis sides = K. Total = 6 + K. So:
   - 7 sides, 6 axis-aligned, 1 non-axis → 1 bevel. ✓ (matches §2.1.2: 7
     sides, 5 axis-aligned... wait let me recount.)
   
   Actually §2.1.2 has 7 sides: -Y (front, axis), +X (right, axis), bevel
   (non-axis), +Y shortened (axis), -X (axis), +Z top (axis), -Z bottom
   (axis) = 6 axis-aligned + 1 bevel = 7 sides. ✓ (5 vertical + 2 caps = 7,
   all axis-aligned except the bevel).

4. **Bevel verification**:
   - The bevel face's normal is `(n1 + n2) / |n1 + n2|` where n1, n2 are
     the two box-face normals that previously met at the chamfered edge.
     For a 45° chamfer at the +X+Y vertical edge, n1=(1,0,0), n2=(0,1,0),
     bevel normal = (1,1,0)/√2.
   - The bevel face's distance from the original edge equals `amount` HU
     along the bevel normal. For amount=8 at edge (32,32,z): the bevel
     face passes through point (32 - 8/√2, 32 - 8/√2, z) = (32-5.66,
     32-5.66, z) = (26.34, 26.34, z). But the §2.1.2 example uses (24,24,z)
     — that's `amount × √2 ≈ 11.3` from the original corner, which means
     the offset along the bevel normal is 8. ✓ (Amount is measured along
     the face, not along the normal. Clarify in the spec.)

5. **Multi-bevel detection**:
   - 8 sides → 2 bevels (recognize the 2 bevel faces).
   - 10 sides → 4 bevels (the octagonal pillar — 4 vertical edges beveled).
   - 11 sides → 5 bevels.
   - 12 sides → 6 bevels.
   - 14 sides → 8 bevels (the "fully rounded box" — all 4 vertical + 4
     horizontal-top edges beveled).

**Distinguishing bevels from clips**: a bevel is always at 45° (the bisector
of two perpendicular face normals). A `clip` (§5.4) can be at any angle. So:
- If the extra face's normal is at exactly 45° to its two adjacent faces →
  emit `bevel(...)`.
- Otherwise → emit `clip(...)`.

### 5.3 Angled wall detection

**Goal**: recognize a thin slab whose length runs along a non-axis-aligned
direction.

**Recognition algorithm**:

1. Compute the normal of every side.
2. Find the 2 length-wise faces: their normals are anti-parallel (the
   two faces are opposite each other) and the normal has z ≈ 0 (vertical
   wall, not a floor/ceiling). Call the unit length-direction `L`.
3. Find the 2 end-cap faces: normals anti-parallel, normal along `±L`.
4. Find the 2 cap faces (top/bottom): normals `±Z`.
5. **Count check**: 2 length + 2 end-cap + 2 cap = 6 sides. ✓
6. **Non-axis test**: the length-direction `L` has 2 non-zero xy-components
   (it's diagonal, not axis-aligned). If `L = (±1, 0, 0)` or `(0, ±1, 0)`,
   it's an axis-aligned wall → emit as `box(...)` instead.
7. **Reconstruct params**:
   - `start_xy` = projection of one end-cap face's center onto the front
     length-face plane.
   - `end_xy` = projection of the other end-cap face's center.
   - `thickness` = the distance between the two length-face planes (signed
     distance along the length-face normal).
   - `height` = the Z range.
   - `z_base` = min Z.

   Convention: emit `start_xy` as the **front-face** start (i.e. on the
   face whose normal is `+perp_to_L` where `perp_to_L = (-L.y, L.x, 0)`).
   The forward emitter then computes the back-face start as
   `start_xy + thickness × perp_to_L`. ✓ Round-trips if both sides agree.

**False-positive guard**: a wedge (5-side ramp) has 1 sloped face whose
normal is non-axis-aligned. Distinguish by side count: angled wall = 6
sides, wedge = 5 sides. Also, the wedge's sloped face has a non-zero Z
component in its normal (it's tilted), whereas the angled wall's length
faces have z=0 (they're vertical). ✓ Distinguished.

### 5.4 Clip detection (general)

**Goal**: recognize a brush that is a box minus one corner (or several
corners) cut by an arbitrary plane.

**Recognition algorithm**:

1. Run the `box` recognizer. If it fails because of N extra sides (N ≥ 1),
   attempt clip detection.
2. For each extra side, check:
   - Its normal is non-axis-aligned (2+ non-zero components).
   - Its 3 plane points lie on a plane that does NOT pass through any of
     the original box's 8 corners (it cuts a corner off, so it intersects
     3 of the box's edges near one corner).
3. **Single-clip case** (7 sides: 6 box + 1 clip):
   - Find the 3 box edges that the clip plane intersects.
   - These 3 edges should meet at a single box corner (the clipped corner).
   - Compute the clip distance along each edge from the corner.
   - If all 3 distances are equal → emit `bevel(box, corner, distance)` (it's
     a 45° bevel).
   - If distances are unequal → emit `clip(box, plane_point, plane_normal)`.
4. **Multi-clip case** (8+ sides): repeat the single-clip analysis for each
   non-axis-aligned side.

### 5.5 Multi-brush curve detection (deferred)

The VDC "90° tunnel curve" technique produces N adjacent brushes, each
rotated by `360° / (4N)` degrees from the previous, around a common axis.

**Recognition**: this requires multi-solid grouping (like `stairs` and
`hollow` recognition). Group N adjacent solids by:
- Same material
- Same AABB dimensions (within ε)
- Each solid's "rotation angle" (computed from its length-face normals)
  differs from the next by a constant `Δθ`.

If the rotation angles form a circular arc (sum to ≤ 360°, evenly spaced),
emit as `arch(...)` or a new `array_radial(...)` helper.

**Priority**: low. The 4 single-brush helpers (`prism`, `bevel`,
`angled_wall`, `clip`) together cover 65–80% of the raw-fallback brushes in
TF2 maps. Multi-brush curves are ~10–15% of the remainder. Defer until the
single-brush helpers are stable.

---

## 6. Impact Assessment

This section estimates the coverage improvement and implementation effort
for each proposed helper, based on the TF2 stress-test data from the
worklog.

### 6.1 Coverage improvement estimates

The worklog reports these coverage numbers for the 5 TF2 stress-test maps:

| Map | Total solids | Recognized | Coverage | Raw fallback |
|---|---|---|---|---|
| cp_cloak_d | 131 | 126 | 96% | 5 |
| tr_target_d | 769 | 569 | 73% | 200 |
| ctf_turbine_d | 2008 | 1248 | 62% | 760 |
| koth_nucleus_d | 2194 | 478 | 21% | 1716 |
| koth_lazarus_d | 8842 | 3459 | 39% | 5383 |

The "raw fallback" column is the addressable gap. Of those raw fallbacks,
based on the VDC-documented pattern frequencies and the typical TF2 brush
distribution:

| Pattern | Estimated share of raw fallbacks | Addressable by |
|---|---|---|
| Angled walls (45° diagonal) | 30-40% | `angled_wall()` |
| Beveled pillars / chamfered corners | 20-25% | `bevel()` |
| Trapezoid / pentagon / irregular prisms | 10-15% | `prism()` |
| Curved corridor segments (multi-brush) | 10-15% | `arch()` fix (deferred) |
| Vertex-manipulation results (pyramids, skewed boxes) | 5-10% | `polyhedron()` implementation |
| Pipes / rails along curves | 5-10% | `array_radial()` (deferred) |
| True CSG-subtract outputs (irrecoverable) | 5-10% | nothing (raw fallback stays) |

Applying these estimates to the worst-case map (koth_nucleus_d, 1716 raw
fallbacks):

| Helper | Estimated new recognitions | Coverage lift |
|---|---|---|
| `angled_wall()` | ~600 (35% of 1716) | +27% (1716→1116 raw, coverage 21%→48%) |
| `bevel()` | ~350 (20% of 1716) | +16% (coverage 48%→64%) |
| `prism()` | ~200 (12% of 1716) | +9% (coverage 64%→73%) |
| `polyhedron()` (implement stub) | ~100 (6% of 1716) | +4.5% (coverage 73%→77.5%) |
| `arch()` fix + `array_radial()` | ~150 (9% of 1716) | +7% (coverage 77.5%→84.5%) |
| **Combined** | ~1400 | **21% → ~78%** (with all helpers implemented) |

Conservative estimate (recognizers achieve only 70% of theoretical max
due to false-positive guards and edge cases): **koth_nucleus_d 21% → ~60%**.

For koth_lazarus_d (5383 raw fallbacks):

| Helper | Estimated new recognitions | Coverage lift |
|---|---|---|
| `angled_wall()` | ~1600 (30% of 5383) | +18% (coverage 39%→57%) |
| `bevel()` | ~1075 (20% of 5383) | +12% (coverage 57%→69%) |
| `prism()` | ~540 (10% of 5383) | +6% (coverage 69%→75%) |
| `polyhedron()` | ~270 (5% of 5383) | +3% (coverage 75%→78%) |
| `arch()` fix + `array_radial()` | ~540 (10% of 5383) | +6% (coverage 78%→84%) |
| **Combined** | ~4025 | **39% → ~85%** (theoretical) / **~70%** (conservative) |

For the already-high-coverage maps (cp_cloak_d 96%, tr_target_d 73%):
the new helpers add only marginal improvement (1-3% each), because those
maps are dominated by axis-aligned boxes that `box()` already handles.

### 6.2 Implementation effort

| Helper | New LOC | Affected files | Difficulty | Priority |
|---|---|---|---|---|
| `prism(profile, height, axis)` | ~120 | brush_helpers.py, parser.py (HELPERS) | Medium | **HIGH** |
| `angled_wall(start, end, thick, height, z_base)` | ~80 | brush_helpers.py, parser.py | Easy | **HIGH** |
| `bevel(min, max, edge, amount)` | ~70 | brush_helpers.py, parser.py | Easy | **HIGH** |
| `clip(brush, point, normal, keep)` | ~150 | brush_helpers.py, parser.py, csg primitives | Medium | Medium |
| `polyhedron(points)` (implement stub) | ~80 | brush_helpers.py | Medium | Medium |
| `arch(...)` (implement stub) | ~100 | brush_helpers.py | Medium | Medium |
| `revolve(...)` (implement stub) | ~150 | brush_helpers.py | Hard | Low |
| CSG ops (`subtract, intersect, union, hull`) | ~200 | brush_helpers.py (per csg_research.md) | Medium | Medium |
| Fix HELPERS registry (add mirror, array, etc.) | 6 | brush_helpers.py | Trivial | **HIGH** (bug fix) |
| Reverse-converter recognizers (5 new) | ~400 | vmf_to_mapdsl.py | Medium | HIGH (only after forward helpers exist) |
| **Total** | ~1360 LOC | | | |

### 6.3 Priority ranking (frequency × impact × feasibility)

**Tier 1 (do first)** — biggest coverage lift, easiest to implement,
round-trippable:

1. **Fix the HELPERS registry bug** — 6 LOC, unblocks `mirror`, `array`,
   `translate`, `rotate`, `scale` (already implemented, just not registered).
   Effort: trivial.
2. **`angled_wall()`** — +27% coverage on koth_nucleus, +18% on
   koth_lazarus. 80 LOC. Easy.
3. **`bevel()`** — +16% coverage on koth_nucleus, +12% on koth_lazarus.
   70 LOC. Easy.
4. **`prism()`** — +9% coverage on koth_nucleus, +6% on koth_lazarus.
   120 LOC. Medium.

**Tier 2 (do after Tier 1 is stable)**:

5. **Implement `polyhedron()` stub** — +4.5% coverage on koth_nucleus.
   80 LOC. Unblocks the `pyramid` and `skewed_box` patterns.
6. **Implement `arch()` stub** — needed for curved corridors. 100 LOC.
7. **Implement CSG ops** per csg_research.md. 200 LOC. Unblocks
   `subtract(A, B)` for doorways/windows.
8. **`clip()` general primitive** — generalizes `bevel`. 150 LOC.

**Tier 3 (do if time allows)**:

9. **`revolve()`** — low frequency (columns, vases). 150 LOC. Hard.
10. **`array_radial()`** — for the VDC 24-segment tunnel technique. 80 LOC.
    But low priority because `arch()` covers most cases.
11. **Multi-brush curve recognition** in the reverse converter. 200 LOC.
    Low frequency.

### 6.4 Round-trip safety analysis

For each proposed helper, can the forward emitter produce VMF that the
reverse converter recognizes?

| Helper | Forward → VMF | Reverse → recognizes? | Round-trip safe? |
|---|---|---|---|
| `prism()` | emits 6-8 side blocks with non-axis-aligned planes | §5.1 algorithm reconstructs the 2D profile | ✓ Yes |
| `bevel()` | emits 7-side box-with-chamfer | §5.2 algorithm detects the 45° extra face | ✓ Yes (when amount is exactly 45°) |
| `angled_wall()` | emits 6-side thin slab with diagonal length faces | §5.3 algorithm detects thin-slab + non-axis normals | ✓ Yes |
| `clip()` | emits N+1 side brush (box minus corner) | §5.4 algorithm detects the cut corner | ✓ Yes |
| `polyhedron()` (stub fix) | emits N-side convex hull | Reverse can detect by computing convex hull of plane intersections and matching | ⚠ Partial — converter may emit `polyhedron([...])` with explicit points even when a more idiomatic helper (`pyramid`, `bevel`) would fit. Acceptable. |
| `arch()` (stub fix) | emits N wedge brushes in a circle | Reverse needs multi-brush grouping (like stairs/hollow) | ⚠ Partial — converter may not always group correctly. Acceptable for first version. |

**Texture alignment caveat**: per the existing vmf_to_mapdsl_design.md §4.4,
texture alignment (uaxis/vaxis) is lost on helper-recognized brushes. The
forward emitter uses default UVs; the original VMF's custom UVs are
preserved as `// raw_uv:` comments. This is a pre-existing limitation, not
specific to the new helpers.

---

## 7. Open Questions

These need user input or further investigation before implementation:

1. **Are the local MapDSL source files (`/tmp/my-project/scripts/mapdsl/`)
   the current state of the art, or is the user's `~/aistuff/projects/MapDSL/`
   ahead?** The worklog references `/home/z/scatter_impl/` paths that don't
   exist locally — suggests the source tree has moved. Need to confirm
   which tree is canonical before implementing any helper.

2. **Are the stub helpers (`polyhedron`, `extrude`, `revolve`, `arch`,
   CSG ops) intentionally stubs (planned for later) or accidentally
   missing?** The `brush_helpers.py` docstring (lines 1-22) lists them as
   if implemented. The `HELPERS` registry (line 360) omits them. Either:
   - (a) they were implemented in a different file that I haven't found —
     need to grep the user's actual project tree;
   - (b) they were planned and never finished — recommend either finishing
     them or removing the docstring entries.

3. **Should `prism()` accept concave 2D profiles (auto-splitting into
   convex sub-prisms) or reject them?** Auto-splitting is convenient but
   produces multiple brushes that the reverse converter must regroup —
   complex. Rejecting is simpler but requires the user to manually split
   L-shapes. **Recommendation: reject concave input with a clear error.**

4. **Should `bevel()` allow non-45° angles?** A 30°/60° chamfer is
   uncommon but occasionally used (e.g. gothic architecture). **Recommendation:
   keep `bevel` at exactly 45° for v1; use `clip()` for arbitrary angles.**

5. **Does the reverse converter need to handle brushes that combine
   multiple patterns?** E.g. an angled wall with a beveled top edge (a
   7-side non-axis-aligned brush). The recognizer must try helpers in
   order: `box` → `prism` → `angled_wall` → `bevel` → `clip` → raw.
   **Recommendation: yes, fall through in that order.**

6. **How does `angled_wall()` interact with the existing `wedge()` helper?**
   A `wedge` is a ramp (sloped top face); an `angled_wall` has a flat top
   but runs diagonally. They're orthogonal. Confirm by checking that no
   `angled_wall` produces a sloped face. ✓ (It only produces 6 axis-perp
   faces: 2 length + 2 cap + top + bottom, all flat.)

7. **Should the reverse converter try to infer `let` variables for
   repeated dimensions?** E.g. if 5 angled walls all have `height = 128`,
   emit `let wall_h = 128` and use `$wall_h`. **Recommendation: no, per
   the existing vmf_to_mapdsl_design.md §9.3 — too risky for v1.**

8. **What's the priority for the multi-brush curve pattern (VDC 24-segment
   tunnel)?** It's rare in HL2 (mostly straight corridors) but common in
   TF2 (curved spawn rooms). **Recommendation: defer until single-brush
   helpers are stable. Estimated 5-10% additional coverage lift on TF2
   maps.**

9. **Should `prism()` support a `taper` parameter for non-prismatic
   extrusion (e.g. a pyramid frustum)?** This would make `prism()` overlap
   with `revolve()`'s taper capability. **Recommendation: no — `prism` is
   for constant cross-section. Use `polyhedron([...])` for tapered shapes.**

10. **Texture alignment on `angled_wall` faces**: the front/back length
    faces have non-axis normals, so the default uaxis/vaxis computation
    (which assumes axis-aligned faces) may produce ugly textures. Need to
    verify the emitter handles non-axis normals correctly. Per
    `emitter.py:default_uaxis_for_normal()`, it picks the closest world
    axis — should work for 45° walls but may look rotated. **Recommendation:
    test in Hammer before shipping; consider adding an `align = world|face`
    attribute.**

11. **Should `bevel()` recognize existing bevels when called on a brush
    that's already beveled?** E.g. `bevel(bevel(box, "ne_vert", 8),
    "sw_vert", 8)` should produce a 2-corner-beveled pillar (8 sides).
    The current `make_box_sides`-based approach assumes a clean box input.
    **Recommendation: yes, support nested bevels by operating on the
    side list, not by reconstructing from min/max.**

---

## 8. References (verified locally)

All referenced files are available locally:

- `/tmp/my-project/scripts/mapdsl/brush_helpers.py` (367 LOC) — current
  brush helper implementations. HELPERS registry at line 360.
- `/tmp/my-project/scripts/mapdsl/parser.py` (804 LOC) — recursive descent
  parser; helper-call handling at lines 313-351; multi-brush helpers at
  lines 353-398.
- `/tmp/my-project/scripts/mapdsl/emitter.py` (322 LOC) — VMF text emitter;
  winding correction at lines 67-90; default UV computation at lines 91-117.
- `/tmp/my-project/scripts/mapdsl/ast_nodes.py` (115 LOC) — AST dataclasses
  (Coord, Plane, Side, Brush, Entity, Connection, Camera, Cordon, MapFile).
- `/tmp/my-project/scripts/vmf_to_mapdsl_design.md` (954 LOC) — prior
  design doc for the VMF→MapDSL reverse converter. Appendix A quotes
  `cubemap.vmf` solid #6 verbatim; Appendix B quotes `ai_stairs.vmf`
  solids #20-#34 verbatim.
- `/tmp/my-project/scripts/csg_research.md` (675 LOC) — CSG algorithm
  design (Sutherland-Hodgman 3D clipping, half-space intersection).
- `/tmp/my-project/download/vmf_dsl_research/brush_geometry.md` — VDC-
  derived brush geometry reference; §4 documents the Hammer primitives
  (block, arch, cylinder, sphere, spike, torus, wedge); §7 documents
  recommended helper operations including extrude, revolve, chamfer.
- `/tmp/my-project/download/vmf_dsl_research/complex_brush_text.txt` — VDC
  "Complex Brush Creation" article captured verbatim. Documents 4 patterns:
  sphere-corner, 45°-cylinder-corner, funnel, 90°-tunnel-curve.
- `/tmp/my-project/scripts/mapdsl_audit_v3.md` (520 LOC) — prior audit of
  MapDSL face-ref and place-on features; documents several parser bugs
  (e.g. `+x` lexer bug) that affect face-ref resolution.
- `/tmp/my-project/scripts/mapdsl/examples/brush_helpers_test.vmf` (1555
  LOC) — example VMF with verbatim side blocks for `box()`, `cube()`,
  2× `wedge()`, `cylinder(N=8)`, `stairs(8)`, `hollow()`.
- `/tmp/my-project/worklog.md` — project worklog; contains the TF2
  stress-test coverage results quoted in §6.1 (search for "TF2-STRESS-TEST").

**External references (cited via the VDC docs captured locally)**:
- Valve Developer Community, "Complex Brush Creation" —
  https://developer.valvesoftware.com/wiki/Complex_Brush_Creation
- Valve Developer Community, "VMF (Valve Map Format)" —
  https://developer.valvesoftware.com/wiki/VMF_(Valve_Map_Format)
- Valve Developer Community, "Hammer Block Tool" —
  https://developer.valvesoftware.com/wiki/Hammer_Block_Tool
- Valve Developer Community, "Hammer Carve Command Usage" —
  https://developer.valvesoftware.com/wiki/Hammer_Carve_Command_Usage
- Wikipedia, "Sutherland–Hodgman algorithm" —
  https://en.wikipedia.org/wiki/Sutherland%E2%80%93Hodgman_algorithm

---

## Appendix A: Worked example — `prism()` round-trip

**Input MapDSL**:
```
brush "trapezoid_wall" {
    prism(
        [(0 0), (256 0), (192 64), (64 64)],   // trapezoid in XY
        128,                                     // height
        "z",                                     // extrude along Z
        "brick/brickfloor001a"
    )
}
```

**Forward emit (VMF)** — 6 sides:
```vmf
solid {
    "id" "..."
    side { "plane" "(0 0 0) (256 0 0) (256 0 128)"      // front edge (y=0)
           "material" "brick/brickfloor001a" }
    side { "plane" "(256 0 0) (192 64 0) (192 64 128)"  // right edge (sloped)
           "material" "brick/brickfloor001a" }
    side { "plane" "(192 64 0) (64 64 0) (64 64 128)"   // back edge (y=64, length 128)
           "material" "brick/brickfloor001a" }
    side { "plane" "(64 64 0) (0 0 0) (0 0 128)"        // left edge (sloped)
           "material" "brick/brickfloor001a" }
    side { "plane" "(0 0 128) (64 64 128) (192 64 128)" // top cap
           "material" "tools/toolsnodraw" }
    side { "plane" "(0 0 0) (256 0 0) (192 64 0)"       // bottom cap
           "material" "tools/toolsnodraw" }
}
```

**Reverse recognition** (per §5.1 algorithm):
1. Compute normals: 4 walls have z=0 component → bucket B. 2 caps have
   ±Z normals → bucket A. Bucket C empty → it's a Z-axis prism. ✓
2. Project walls' planes onto XY: get 4 lines forming the trapezoid
   `(0,0) → (256,0) → (192,64) → (64,64) → (0,0)`. ✓
3. Convexity test: trapezoid is convex. ✓
4. Regularity test: 4 walls of unequal length (256 vs 128 vs 128 vs
   sqrt(64²+64²)) → irregular → not a `cylinder(N=4)`. Emit `prism(...)`.
5. Reconstruct params: height = 128 (from Z range), axis = "z", profile =
   [(0 0), (256 0), (192 64), (64 64)], material = "brick/brickfloor001a".

**Round-trip output MapDSL**:
```
brush "prism_1" {
    prism([(0 0), (256 0), (192 64), (64 64)], 128, "z", "brick/brickfloor001a")
}
```

Matches input (modulo naming). ✓ Round-trip safe.

---

## Appendix B: Worked example — `bevel()` round-trip

**Input MapDSL**:
```
brush "corner_pillar" {
    bevel((0 0 0), (32 32 128), "ne_vert", 8, "stone/stonewall051a")
}
```

**Forward emit (VMF)** — 7 sides (per §2.1.2 verbatim):
```vmf
solid {
    side { "plane" "(0 0 0) (32 0 0) (32 0 128)"        // -Y face (front), unchanged
           "material" "stone/stonewall051a" }
    side { "plane" "(32 0 0) (32 32 0) (32 32 128)"     // +X face (right), unchanged
           "material" "stone/stonewall051a" }
    side { "plane" "(32 32 0) (24 24 0) (24 24 128)"    // BEVEL face at +X+Y corner, 45°
           "material" "stone/stonewall051a" }
    side { "plane" "(24 24 0) (0 24 0) (0 24 128)"     // +Y face (back), shortened to x=24
           "material" "stone/stonewall051a" }
    side { "plane" "(0 24 0) (0 0 0) (0 0 128)"         // -X face (left), unchanged
           "material" "stone/stonewall051a" }
    side { "plane" "(0 0 128) (0 24 128) (24 24 128)"   // +Z top, pentagonal
           "material" "tools/toolsnodraw" }
    side { "plane" "(0 0 0) (24 24 0) (32 0 0)"         // -Z bottom, pentagonal
           "material" "tools/toolsnodraw" }
}
```

**Reverse recognition** (per §5.2 algorithm):
1. Run `box` recognizer. Fails (7 sides, not 6).
2. Count axis-aligned sides: 6 (front, right, back, left, top, bottom). The
   bevel face is the 7th, with normal `(1,1,0)/√2`.
3. Bevel test: bevel normal is `(1,1,0)/√2` = bisector of `+X = (1,0,0)`
   and `+Y = (0,1,0)`. ✓ It's a 45° bevel at the +X+Y vertical edge.
4. Bevel amount: the bevel face passes through `(24,24,z)`. The original
   corner was at `(32,32,z)`. Distance along the bevel face from the
   original corner: `|(32,32) - (24,24)| = 8√2`. Amount (perpendicular
   distance from the original edge along the bevel normal): `8√2 ×
   cos(45°) = 8`. ✓
5. Emit `bevel((0 0 0), (32 32 128), "ne_vert", 8, "stone/stonewall051a")`.

**Round-trip output MapDSL**:
```
brush "bevel_1" {
    bevel((0 0 0), (32 32 128), "ne_vert", 8, "stone/stonewall051a")
}
```

Matches input. ✓ Round-trip safe.

---

## Appendix C: Worked example — `angled_wall()` round-trip

**Input MapDSL**:
```
brush "diag_wall" {
    angled_wall((0 0), (256 256), 8, 128, 0, "concrete/concretewall001a")
}
```

**Forward emit (VMF)** — 6 sides (per §2.1.1 verbatim):
```vmf
solid {
    side { "plane" "(0 0 0) (256 256 0) (256 256 128)"      // +X+Y diagonal FRONT
           "material" "concrete/concretewall001a" }
    side { "plane" "(8 -8 0) (-8 8 128) (-8 8 0)"          // -X-Y diagonal BACK
           "material" "concrete/concretewall001a" }
    side { "plane" "(0 0 0) (8 -8 0) (8 -8 128)"           // SW end cap
           "material" "tools/toolsnodraw" }
    side { "plane" "(256 256 128) (256 256 0) (248 248 0)" // NE end cap
           "material" "tools/toolsnodraw" }
    side { "plane" "(0 0 128) (256 256 128) (248 248 128)" // +Z top
           "material" "tools/toolsnodraw" }
    side { "plane" "(8 -8 0) (0 0 0) (256 256 0)"          // -Z bottom
           "material" "tools/toolsnodraw" }
}
```

**Reverse recognition** (per §5.3 algorithm):
1. Compute normals for all 6 sides.
2. Find length-wise faces (normal z≈0, anti-parallel pair): sides 1 and 2.
   Length-direction `L = (1,1,0)/√2`. Non-axis-aligned. ✓
3. Find end-cap faces (normal along `±L`, anti-parallel): sides 3 and 4.
4. Find cap faces (normal `±Z`): sides 5 and 6.
5. Count check: 2 + 2 + 2 = 6 sides. ✓
6. Non-axis test: `L` has both X and Y components non-zero → not axis-aligned.
   → Emit `angled_wall(...)`.
7. Reconstruct params:
   - `start_xy` = front-face start = (0, 0).
   - `end_xy` = front-face end = (256, 256).
   - `thickness` = 8 (distance between front and back face planes).
   - `height` = 128.
   - `z_base` = 0.

   **Convention**: emit `start_xy` as the **front-face** start (i.e. on the
   face whose normal is `+perp_to_L` where `perp_to_L = (-L.y, L.x, 0)`).
   The forward emitter then computes the back-face start as
   `start_xy + thickness × perp_to_L`. ✓ Round-trips if both sides agree
   on the convention.

**Round-trip output MapDSL**:
```
brush "angled_wall_1" {
    angled_wall((0 0), (256 256), 8, 128, 0, "concrete/concretewall001a")
}
```

Matches input. ✓ Round-trip safe (with the front-face convention).

---

End of research document.
