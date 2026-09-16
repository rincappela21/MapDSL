# VMF Brush Geometry: Math, Format, and Helper Operations

**Task ID:** RESEARCH-BRUSH-GEOMETRY
**Author:** research-brush-geometry
**Purpose:** Investigate the mathematics of brush definition in the Valve Map Format (VMF) and identify helper operations that would simplify brush creation in a domain-specific language (DSL).

---

## Table of Contents

1. [Brush Representation](#1-brush-representation)
2. [Texture Mapping](#2-texture-mapping)
3. [Displacement Surfaces](#3-displacement-surfaces)
4. [Common Construction Patterns](#4-common-construction-patterns)
5. [Entity Placement](#5-entity-placement)
6. [Grid and Snapping](#6-grid-and-snapping)
7. [Recommended Helper Operations](#7-recommended-helper-operations)
8. [Sources](#8-sources)

---

## 1. Brush Representation

### 1.1 Definition: Half-space intersection

A brush in the Valve Map Format (VMF) is a **convex polyhedron defined as the bounded intersection of half-spaces**, where each half-space is described by a plane. Source: [Valve Developer Community: VMF (Valve Map Format)](https://developer.valvesoftware.com/wiki/VMF_(Valve_Map_Format)), [Stack Overflow: Quake MAP brushes](https://stackoverflow.com/questions/29628560/quake-map-brushes).

In the .vmf file, a brush is encoded as a `solid` block:

```
solid
{
    "id" "1"
    side
    {
        "id" "6"
        "plane" "(512 -512 -512) (-512 -512 -512) (-512 -512 512)"
        "material" "BRICK/BRICKFLOOR001A"
        "uaxis" "[1 0 0 0] 0.25"
        "vaxis" "[0 0 -1 0] 0.25"
        "rotation" "0"
        "lightmapscale" "16"
        "smoothing_groups" "0"
        "contents" "1"
        "flags" "0"
        dispinfo { ... }     // only present when face is a displacement
    }
    side { ... }
    side { ... }
    ...
    editor { ... }
}
```

Each `side` declares one plane of the brush; the **vertices are never stored** in the file. They are recomputed by Hammer (or by the compiler, VBSP) by intersecting the planes with one another.

### 1.2 Plane definition (3 points, clockwise from outside)

The plane is defined by **three points** in 3D space:

```
"plane" "(x1 y1 z1) (x2 y2 z2) (x3 y3 z3)"
```

Key rules, quoted from the VDC page:

> "The plane is defined using these three points. The first marks the bottom left of the face, the second marks the top left, and the third marks the top right. **When viewed from the top this forms a clockwise order, this means the plane will be facing upwards.**"

Concretely:

* The three points **must** be non-collinear (otherwise the plane is undefined).
* The points **must** lie on the plane the face occupies — they are *not* the actual vertices of the resulting polygon (those are produced by clipping against the other planes).
* **Winding order matters**: when the three points are viewed from the side of the plane that should be "outside" the brush, they must appear in clockwise order. Reversing the order flips the face normal (and therefore the direction the texture renders from / the direction the face is visible from).
* "All of the above definitions will create the same plane. The sequential points chosen to define the plane will form the same plane regardless, if choosing different points on the same face forms a different plane then that brush is invalid." (VDC)

### 1.3 How vertices are computed

VDC states (Hammer Carve Command Usage page):

> "When Hammer reads the map file, it finds the places where **three planes intersect** and creates vertices at those locations."

Therefore, the algorithm to derive a brush's geometry from its sides is:

1. For every combination of 3 planes, compute their intersection point (if it exists).
2. Test whether that point is **on the inside or boundary of every other plane** of the brush. Discard it if it lies outside any plane (it is not part of the polyhedron).
3. The surviving points are the brush's vertices.
4. Edges are formed between any two vertices that share two common planes; faces are the convex polygons bounded by those edges.

This is essentially the **H-representation → V-representation** conversion of a convex polyhedron (also supported by libraries like `scipy.spatial.HalfspaceIntersection` and `Polyhedra.jl` in Julia — see [SciPy HalfspaceIntersection docs](https://docs.scipy.org), [JuliaPolyhedra](http://juliapolyhedra.github.io)).

### 1.4 Convexity requirement

A valid brush **must** be convex. Quoting the VDC and supporting search results:

* Source only does CONVEX shapes. ([YouTube tutorial source](https://www.youtube.com/watch?v=zQL1n5-zNiM))
* "Each stored brush should be valid, due to the way Hammer calculates and represents brushes a non valid brush will cause errors either in Hammer or in game." (VDC)
* A solid must have **at least four sides** (a tetrahedron is the minimum).
* Faces must remain perfectly flat after vertex manipulation — if a face "bends" (its 4+ vertices are no longer co-planar), Hammer reports a "malformed solid" / invalid brush error.

### 1.5 What happens when planes don't form a closed shape

If the planes do not bound a finite convex volume:

* **Open / non-closed plane set** → the resulting "polyhedron" is unbounded; Hammer will refuse to load the brush, or VBSP will discard it.
* **Concave brushwork** (planes describe a non-convex volume) → Hammer reports "invalid solid structure"; the brush may be silently dropped from the compiled BSP.
* **Floating-point precision loss** → vertices that should coincide drift by tiny fractions of a hammer unit, producing "off-grid" errors (search_03_winding.json mentions HammerPatch fixing this by recomputing vertices from plane points).

### 1.6 Two CSG methods documented by Valve

VDC describes both methods of converting the plane list into a final shape:

> "There exist two main methods of obtaining the final shape — intersection method and clipping method (originally used in Quake)."
>
> * **Intersection method**: for every side of the brush, calculate the intersection points with other planes.
> * **Clipping method**: start with a big quad spanning the entire map area, aligned with the currently constructed side, being repeatedly clipped using the planes of other sides. The final shape of a side is obtained by cutting it and leaving only the portion that is inside the volume of a brush.

The clipping method is **Sutherland–Hodgman polygon clipping** ([Wikipedia: Sutherland–Hodgman](https://en.wikipedia.org/wiki/Sutherland%E2%80%93Hodgman_algorithm)) applied in 3D — for each face, take a large coplanar quad and clip it against every other plane of the brush. This is the most robust method when implementing a VMF→geometry converter, because it directly produces the polygons needed for rendering.

### 1.7 BSP plane equation (post-compile)

After VBSP compiles the .vmf into a .bsp, planes are stored as the implicit equation `F(x, y, z) = Ax + By + Cz - D` (or equivalently `n·p + d = 0` with `d = -D`), and a brush side is stored as a `bsp_brushside_t` referencing a `bsp_plane_t` index plus a texture/material index. ([Quake 2 BSP spec on GitHub](https://github.com/jayschwa/Quake2.jl/blob/master/docs/BSP.spec.md), [Quake spec 3.4](https://www.gamers.org/dEngine/quake/spec/quake-spec34/qkspec_4.htm))

The half-space convention is `F(x, y, z) < 0` = "inside" the brush.

---

## 2. Texture Mapping

### 2.1 uaxis / vaxis format

Each `side` carries a texture projection defined by **two 4-component vectors** plus an overall scale:

```
"uaxis" "[Ux Uy Uz Uoff] Uscale"
"vaxis" "[Vx Vy Vz Voff] Vscale"
```

Source: [VDC VMF page](https://developer.valvesoftware.com/wiki/VMF_(Valve_Map_Format)).

* `Ux Uy Uz` is the world-space direction along which the texture's **u (horizontal)** axis is projected. Must be a unit-length vector in most cases, though Hammer accepts non-normalized values and rescales internally.
* `Uoff` is the **translation** (in world units) of the texture origin along the u axis.
* `Uscale` is the overall **scale** applied to the u axis *in addition to* the vector magnitude. At scale 1.0, 1 texel = 1 Hammer unit. At 0.25, 1 texel = 4 HU (the texture is shrunk by a factor of 4 — equivalently, 4× more texture fits per HU).
* Same for `vaxis` along the **v (vertical)** axis.

So the UV coordinate of a point `p = (x, y, z)` on the face is:

```
u = (Ux·x + Uy·y + Uz·z + Uoff) * Uscale
v = (Vx·x + Vy·y + Vz·z + Voff) * Vscale
```

(This is the standard "world-aligned projection" model used by Quake, GoldSrc, and Source.)

### 2.2 Rotation

The `"rotation"` field is **display-only** — it does not affect the actual texture placement. From VDC:

> "The rotation is built into the uaxis and vaxis, this value is merely displayed to the user, changing it does not change the texture's rotation, just the value displayed to the user."

To actually rotate a texture by angle `θ` about the face normal, the uaxis/vaxis vectors must be rotated:

```
u' =  u·cos(θ) + v·sin(θ)
v' = -u·sin(θ) + v·cos(θ)
```

where `u = (Ux,Uy,Uz)` and `v = (Vx,Vy,Vz)` are the original (perpendicular, in-plane) basis vectors.

### 2.3 Texture scale

* `Uscale`/`Vscale` greater than 1 enlarges the texture; less than 1 shrinks it.
* Negative values **mirror** the texture along that axis (VDC: "Negative values will flip textures and Hammer will generate errors about textures shown in a plane the surface does not occupy.")
* The `"lightmapscale"` field is independent — it controls luxel size (default 16 HU/luxel; lower = higher lightmap resolution, higher compile cost).

### 2.4 Texture lock

When the user toggles **Texture Lock** in Hammer and moves a brush, the texture stays "glued" to the brush. Mechanically this is achieved by adjusting the `Uoff` and `Voff` of every side so that `(Ux·x + Uy·y + Uz·z + Uoff) * Uscale` produces the same UVs at the new vertex positions. Without texture lock, the offsets stay constant and the texture effectively shifts in world space because the underlying geometry moves underneath the projected grid.

### 2.5 Justify buttons (Hammer Face Edit Dialog)

The six "Justify" buttons on the Face Edit dialog perform per-face UV fitting:

| Button | Action |
|--------|--------|
| **L** (Left)   | Align texture to the left edge of the face polygon |
| **R** (Right)  | Align texture to the right edge of the face polygon |
| **T** (Top)    | Align texture to the top edge of the face polygon |
| **B** (Bottom) | Align texture to the bottom edge of the face polygon |
| **Fit**        | Scale texture so it fits exactly across the face (computes Uscale and Vscale from face bounding box and texture resolution) |
| **C** (Center) | Center the texture on the face polygon |

(Source: [VDC Hammer Face Edit Dialog](https://developer.valvesoftware.com/wiki/Hammer_Face_Edit_Dialog))

To compute Fit, you need the face's bounding box in face-local coordinates (after projecting onto u/v axes):

```
width  = max(p·u) - min(p·u)
height = max(p·v) - min(p·v)
Uscale = textureWidthPx  / width
Vscale = textureHeightPx / height
Uoff   = -min(p·u)
Voff   = -min(p·v)
```

### 2.6 Align: World vs Face

* **World alignment** — the uaxis/vaxis vectors are world-space axes (e.g. `[1 0 0 0] 0.25` and `[0 1 0 0] 0.25` for a floor). The texture projects from world space and is **shared seamlessly** across adjacent coplanar or perpendicular faces.
* **Face alignment** — the uaxis/vaxis vectors lie in the plane of the face (perpendicular to its normal). The texture origin is reset to the face's bottom-left corner; adjacent faces will not share a continuous texture grid.

(Toggling these in Hammer simply recomputes the uaxis/vaxis based on the face normal.)

### 2.7 Treat as one

When multiple faces are selected and **"Treat as one"** is checked, Hammer computes the UV bounds across the *combined* selection, allowing a single texture to span several faces (useful for fitting a texture across a multi-brush surface).

---

## 3. Displacement Surfaces

### 3.1 What a displacement is

A displacement is a brush face that has been **subdivided into a regular grid of vertices** that can be sculpted along their normals. Displacements render in batches and are typically used for terrain. (Source: [VDC Displacement page](https://developer.valvesoftware.com/wiki/Displacement))

Key constraints:

* Must be **four-sided** (the base face must be a quadrilateral).
* Must be **static** — cannot be part of a brush entity (no `func_breakable`, `func_detail`, `func_brush`, etc.).
* Does **not** seal against leaks — only world brushes do.
* Per-map limit: **2048** displacements in most Source games; 4096 in CS:GO; 16384 in L4D; 32768 in some newer branches.
* Power-4 displacements are *not* compressed by stock compilers and may cause physics crashes — Valve advises against using them.

### 3.2 dispinfo structure

A `dispinfo` subclass appears on a side block when that side is a displacement:

```
dispinfo
{
    "power"         "2"
    "startposition" "[-512 -512 0]"
    "elevation"     "0"
    "subdiv"        "0"
    "flags"         "0"
    normals         { "row0" "0 0 1 0 0 1 ..." ... }
    distances       { "row0" "0 0 0 ..."     ... }
    offsets         { "row0" "0 0 0 ..."     ... }
    offset_normals  { "row0" "0 0 1 ..."     ... }
    alphas          { "row0" "0 0 0 ..."     ... }
    triangle_tags   { "row0" "0 1 0 1 ..."   ... }
    allowed_verts   { "10" "-1 -1 -1 ..."    }
}
```

### 3.3 Power field and grid size

The `"power"` field is one of `2`, `3`, or `4` (if omitted, Hammer assumes 4). The number of vertices per side is `2^power + 1`:

| Power | Vertices per row | Total vertices | Triangles |
|-------|------------------|----------------|-----------|
| 2     | 5                | 25             | 32        |
| 3     | 9                | 81             | 128       |
| 4     | 17               | 289            | 512       |

(VDC: "All grid based subclasses follow a similar system, the equation `2^n + 1` is used to determine the number of rows where `n` is the power.")

### 3.4 Vertex storage model

Every displacement stores **per-vertex** data in five parallel grids:

1. **normals** — a unit-length normal vector per vertex, used for lighting and as the direction along which displacement is applied. Format: `X Y Z X Y Z ...` per row.
2. **distances** — a scalar per vertex: how far the vertex is displaced along its normal. Format: `d0 d1 d2 ...` per row.
3. **offsets** — an explicit XYZ offset per vertex *relative to its base grid position*. According to VDC, `offsets` alone recreates the same shape as `normals + distances` combined. Format: `X Y Z X Y Z ...` per row.
4. **offset_normals** — read-only "default" normals that the `normals` field is based from. Hammer regenerates these from the face orientation and never writes user input here.
5. **alphas** — an integer 0..255 per vertex, used to blend two materials in a blended material setup. Linearly interpolated across triangles.

The actual rendered vertex position is:

```
final_position[i] = startposition + base_grid_position[i] + offsets[i]
                  (equivalent to: startposition + base_grid_position[i] + normals[i] * distances[i])
```

A universal `elevation` (float) is added to all vertices along their normals before any per-vertex displacement.

### 3.5 Per-triangle data

* **triangle_tags** — one byte per triangle (not per vertex). Follows `2^power` triangles per row. Only values `0`, `1`, `9` compile:
  * `9` — triangle is nearly flat (walkable surface).
  * `1` — triangle has a significant slope but is still walkable.
  * `0` — triangle is too steep to walk on.

* **allowed_verts** — a 10-element integer array of bitflags. A false bit removes the corresponding border vertex from the compiled mesh (used to make T-junctions between adjacent displacements of different resolutions). `-1` = all bits set = all vertices kept.

### 3.6 Subdiv flag

The `"subdiv"` boolean marks whether the displacement is being **subdivided** (smoothed against neighbouring displacements). The Subdivide command in Hammer forces every vertex of the selected displacements onto a smooth curve through its neighbours' positions — useful for curved tunnels.

---

## 4. Common Construction Patterns

The Hammer Block Tool offers seven primitives: **arch, block, cylinder, sphere, spike (cone), torus, wedge** ([VDC Block Tool](https://developer.valvesoftware.com/wiki/Hammer_Block_Tool), [GameBanana tutorial](https://gamebanana.com)). Below are the plane definitions for the most common shapes.

### 4.1 Cuboid (box) — 6 planes

A 256×256×128 box centered at the origin, with vertices at ±128 in x/y and 0..128 in z. The 6 planes are (in clockwise-when-viewed-from-outside order):

```
// +X face (right)
"plane" "(128 -128 0) (128 128 0) (128 128 128)"
// -X face (left)
"plane" "(-128 128 0) (-128 -128 0) (-128 -128 128)"
// +Y face (back)
"plane" "(128 128 0) (-128 128 0) (-128 128 128)"
// -Y face (front)
"plane" "(-128 -128 0) (128 -128 0) (128 -128 128)"
// +Z face (top)
"plane" "(-128 -128 128) (128 -128 128) (128 128 128)"
// -Z face (bottom)
"plane" "(128 128 0) (-128 128 0) (-128 -128 0)"
```

**Helper pseudocode:**
```
function makeBox(min, max):
    planes = []
    planes += faceForAxis(+X, min, max)
    planes += faceForAxis(-X, min, max)
    planes += faceForAxis(+Y, min, max)
    planes += faceForAxis(-Y, min, max)
    planes += faceForAxis(+Z, min, max)
    planes += faceForAxis(-Z, min, max)
    return Brush(planes)
```

### 4.2 Wedge / ramp — 5 planes

A ramp from z=0 at one end to z=128 at the other. Start with a 256×256×128 box, then replace one vertical end with a sloped plane:

```
// +X face: replace vertical with sloped
"plane" "(128 -128 0) (128 128 0) (128 128 128)"  // SLOPED (rises from x=128,z=0 to x=128,z=128)
// -X face (left wall) — kept vertical
"plane" "(-128 128 0) (-128 -128 0) (-128 -128 128)"
// +Y face (back)
"plane" "(128 128 0) (-128 128 0) (-128 128 128)"
// -Y face (front)
"plane" "(-128 -128 0) (128 -128 0) (128 -128 128)"
// +Z face (top — now triangular)
"plane" "(-128 -128 128) (128 -128 128) (128 128 128)"
// -Z face (bottom)
"plane" "(128 128 0) (-128 128 0) (-128 -128 0)"
```

(Note: this is technically 6 sides because the "sloped" plane and the bottom still exist. A true 5-sided wedge removes the +X face's vertical variant — only the slope remains. The exact count depends on which axis the ramp rises along.)

### 4.3 Cylinder — N side faces + 2 caps

For an N-sided cylinder of radius r and height h, centered at origin with axis +Z:

```
for i in 0..N-1:
    a0 = (i    / N) * 2π
    a1 = ((i+1) / N) * 2π
    p0 = (r·cos(a0), r·sin(a0), 0)
    p1 = (r·cos(a1), r·sin(a1), 0)
    p2 = (r·cos(a1), r·sin(a1), h)
    plane = (p1, p0, p2)   // clockwise from outside (normal points outward)

// +Z cap (top):  N-gon listed clockwise from above
// -Z cap (bottom): N-gon listed clockwise from below
```

Common side counts in level design: 8, 12, 16, 24. Higher counts are visually smoother but more expensive on brushsides and prone to off-grid vertices (TrenchBroom presets — [slipseer](https://www.slipseer.com) — list 4, 6, 8, 10, 12, 16, 20, 24).

### 4.4 Sphere (approximated) — many faces

Hammer's "sphere" primitive generates a UV-sphere-like approximation. It is widely **discouraged** because:

* It produces non-convex faces (4-sided polygons on a curved surface are not coplanar).
* Off-grid vertices accumulate floating-point error.
* Brushsides count grows rapidly, exhausting the 65,536-brush-sides-per-map limit.

Better practice is to use displacements, models (via Propper), or a low-poly icosphere built from triangular brushes. A sphere of radius r with N latitude bands and M longitude segments has roughly N×M quadrilateral faces.

### 4.5 Stairs — repeated wedges or single angled brush

Two common patterns:

* **Stepped stairs** — a stack of N wedge brushes, each `stepDepth × stairWidth × stepHeight` units, offset by `stepDepth` in x and `stepHeight` in z. Typical values: stepHeight=8, stepDepth=16 (per [worldofleveldesign.com](https://www.worldofleveldesign.com)).
* **Ramp stairs** — a single wedge brush with a steep slope. Cheap on brushsides but only useful for cosmetic ramps; player movement over them is jerky compared to true steps.

### 4.6 Arch — curved arrangement

Hammer's Arch primitive takes parameters: wall width, arc (in degrees), number of sides, radius. Each "side" of the arch is a small wedge arranged along a circular path. The 90-degree tunnel curve technique documented in [VDC Complex Brush Creation](https://developer.valvesoftware.com/wiki/Complex_Brush_Creation) demonstrates the manual approach:

1. Build a single wedge segment aligned to one end of the arch.
2. Use the Transform dialog (Ctrl+M) to rotate-copy the brush around the arch's center axis by the segment angle (e.g. 15° for a 24-segment 360° arch).
3. Repeat N times to complete the curve.
4. Resize the entire assembly to land all vertices on the grid (avoid off-grid error accumulation).
5. Tie to `func_detail` so the segments do not produce per-segment visibility splits.

### 4.7 Corner piece (L-shaped)

An L-shaped brush is **not** itself a single convex polyhedron — it is concave. It must be built as **two separate brushes** joined at a common face. The shared face is typically given the `tools/toolsnodraw` material.

### 4.8 Bevels / chamfers

A chamfer replaces an edge with a small planar face. Mechanically:

1. Identify the two faces that share the edge.
2. Add a new plane whose normal bisects the angle between the two face normals (offset inward by the chamfer distance).
3. The clipping algorithm automatically produces a new narrow face along that edge; the original two faces' polygons shrink to make room.

Bevels (rounded corners) are produced by stacking multiple chamfers at progressively smaller offsets — effectively an N-sided cylinder approximation along the edge. Hammer has no built-in bevel tool; users typically carve a cylinder into the corner to achieve the effect.

---

## 5. Entity Placement

### 5.1 Point entities vs brush entities

Both are stored in `entity {}` blocks. The difference is whether the entity has `solid {}` subclasses or only an `origin`:

```
// Point entity — only an origin
entity
{
    "id" "19"
    "classname" "light"
    "origin" "-512 0 256"
    "_light" "255 227 187 200"
}

// Brush entity — has solid(s), may also have origin
entity
{
    "id" "20"
    "classname" "func_door"
    "origin" "-512 0 0"
    "angles" "0 90 0"
    solid { ... }
    solid { ... }
}
```

(Source: [VDC VMF page](https://developer.valvesoftware.com/wiki/VMF_(Valve_Map_Format)) — "Defining only an origin will make it a point based entity"; "having both an origin and solid will make it a brush based entity with an origin property.")

### 5.2 The "origin" keyvalue

For **point entities**, `origin` is the location of the entity in world space (eye position for a light, spawn point for a player, etc.).

For **brush entities**, `origin` is the **center of rotation** used when the entity rotates (e.g. `func_door_rotating`, `func_rotating`, `func_tracktrain`). It is also used as the targeting reference for entities like `env_beam` (per [TWHL: Brush Entity](https://twhl.info/wiki/page/Brush_Entity/9778)). Hammer computes the origin automatically from the brush bounding box if not specified, but it can be overridden.

To author an origin for a brush entity, the user places a `info_null` or uses the **"Origin" helper tool**, then ties the brushes to the desired entity class with the origin set.

### 5.3 Light entities

| Entity | Type | Purpose |
|--------|------|---------|
| `light`               | point        | Omnidirectional point light |
| `light_spot`          | point        | Cone-shaped spotlight with inner/outer angles |
| `light_environment`   | point        | Sun light + sky ambient; one per map; defines sun direction and color |
| `light_dynamic`        | point        | Moveable light that can be parented to other entities; affects props dynamically |
| `info_lighting`       | point        | Provides a lighting reference point for prop_static vertex lighting |

Common keyvalues:

* `_light` — RGB brightness (e.g. `"255 227 187 300"` — last number is brightness/Intensity).
* `_light` (light_environment) — sun color and intensity.
* `_ambient` (light_environment) — sky ambient color.
* `pitch`/`angles` — direction for `light_spot` and `light_environment`.
* `_inner_cone` / `_cone` — spotlight inner/outer angles.
* `_constant_attn`, `_linear_attn`, `_quadratic_attn` — attenuation coefficients.

### 5.4 Triggers

Triggers are **brush entities** whose solids are invisible volumes that fire outputs when another entity enters them. Common variants:

* `trigger_once` — fires once, then deletes itself.
* `trigger_multiple` — fires each time an entity touches (configurable delay).
* `trigger_teleport` — teleports touching entities to a target.
* `trigger_hurt` — damages touching entities.
* `trigger_push` — applies a force vector.
* `trigger_transition` — used for level transitions.

Triggers use the `tools/toolstrigger` material on all faces (rendered invisible, no collision). Outputs are stored in the `connections {}` subclass:

```
connections
{
    "OnTrigger" "bob,Color,255 255 0,1.23,1"
    // Format: <target>,<input>,<parameter>,<delay>,<times-to-fire (-1 = always)>
}
```

### 5.5 Ladders

In Source, ladders are `func_ladder` brush entities. Quoting VDC ([Working ladders](https://developer.valvesoftware.com/wiki/Working_ladders)):

> "Any texture can be used on `func_ladder`; VBSP automatically assigns ladder contents to `func_ladder` brushes."

When compiled, VBSP marks the volume of every `func_ladder` brush as "ladder contents" — touching this volume causes the player to enter ladder-climb movement mode. Typically the visible ladder geometry is a separate `func_wall` or world brush placed just behind the `func_ladder` brush.

---

## 6. Grid and Snapping

### 6.1 Unit scale

Source engine uses **Hammer units (HU)**, where `1 HU ≈ 1 inch ≈ 2.54 cm` (per [VDC Dimensions](https://developer.valvesoftware.com/wiki/Dimensions_(Half-Life_2_and_Counter-Strike:_Source))). Skybox grid units use a different scale (`1 skybox unit = 1 HU` in the main map, mapped to 16× scale in the 3D skybox).

### 6.2 Grid sizes — powers of two

Hammer's grid is restricted to **powers of two** inches. From [VDC Hammer Map Menu](https://developer.valvesoftware.com/wiki/Hammer_Map_Menu):

> "Snap-grid increments are powers of two inches; i.e.: 1\" – 2\" – 4\" – 8\" – 16\" – 32\" – 64\" – 128\" – etc."

Available grid sizes: **1, 2, 4, 8, 16, 32, 64, 128, 256, …**

* **16** — fine detail, trims, small props.
* **32** — common for door frames, small obstacles.
* **64** — most architectural geometry (walls, floors) is built at this grid.
* **128** — large structures, room-sized blocks.
* **256+** — outdoor terrain, level bounds.

When `bSnapToGrid` is true in the `viewsettings` block, all user interactions snap to multiples of `nGridSpacing`. Loaded vertices are *not* re-snapped (this is why off-grid brushes survive a save/load cycle but become annoying when editing).

### 6.3 Player collision hull

From VDC Dimensions:

| Property | Standing | Crouching |
|----------|----------|-----------|
| Width × Length | 32 × 32 HU | 32 × 32 HU |
| Height | 72 HU | 36 HU |
| Eye height | 64 HU | 28 HU |
| Max step height | 18 HU | 18 HU |
| Max walkable slope | 45.57° | 45.57° |

CS:S uses a slightly taller crouched hull (45 HU) and a taller standing hull (62 HU vs 72 HU). (Per the same VDC page.)

Minimum passable gap between two obstacles:

* 33 HU when walls are axis-aligned.
* 46 HU when walls are at 45°.
* 65 HU when walls are skewed and at 45°.

### 6.4 Common architectural dimensions

| Element | Typical size (HU) |
|---------|-------------------|
| Normal door width | 48 |
| Normal door width (with frame) | 56 |
| Wide door / double door | 64+ |
| Normal door height | 108 |
| Normal corridor width | 64 |
| Wide corridor width | 96, 128 |
| Normal corridor height | 128 |
| Wall height (typical) | 128 |
| Tall wall / high ceiling | 192, 256 |
| Max step height | 18 |
| Stair step height | 8 |
| Stair step depth | 16 |

Sources: [worldofleveldesign.com](https://www.worldofleveldesign.com/categories/csgo-tutorials/csgo-clip-vs-playerclip.php), [VDC Dimensions](https://developer.valvesoftware.com/wiki/Dimensions).

---

## 7. Recommended Helper Operations

The following operations would significantly simplify VMF authoring in a DSL. Each is given with pseudocode that operates over the brush-as-list-of-planes representation.

### 7.1 Extrusion

**Purpose:** Define a 2D polygon (in XY) and extrude it along an axis to form a brush.

```
function extrude(polygon2D, axis, distance):
    // polygon2D: list of (x,y) points in clockwise order
    // axis: 'z' (default), 'x', or 'y'
    // distance: extrusion length
    planes = []
    // Top and bottom caps
    planes += planeFromPolygon(polygon2D, axis=axis, offset=0)        // bottom
    planes += planeFromPolygon(polygon2D, axis=axis, offset=distance) // top
    // Side faces — one per edge of the polygon
    for each edge (p_i, p_i+1) in polygon2D:
        q_i, q_i+1 = extrude points along axis by `distance`
        planes += makePlane(p_i, p_i+1, q_i+1)   // clockwise from outside
    return Brush(planes)
```

Use cases: walls, corridors, pipes, beams.

### 7.2 Revolution (lathe)

**Purpose:** Revolve a 2D profile around an axis to form a brush (cylinder, column, vase).

```
function revolve(profile2D, axis, segments):
    // profile2D: list of (r, h) samples along the axis
    planes = []
    angleStep = 2π / segments
    // Top and bottom caps (if profile is closed)
    planes += capPlane(profile2D[0], axis)
    planes += capPlane(profile2D[-1], axis)
    // Side faces — for each profile edge, generate `segments` quads around the axis
    for each edge (s_i, s_i+1) in profile2D:
        for k in 0..segments-1:
            a0 = k * angleStep
            a1 = (k+1) * angleStep
            p0 = polarToCartesian(s_i.r,   s_i.h,   a0, axis)
            p1 = polarToCartesian(s_i.r,   s_i.h,   a1, axis)
            p2 = polarToCartesian(s_i+1.r, s_i+1.h, a1, axis)
            planes += makePlane(p1, p0, p2)   // outward-facing
    return Brush(planes)
```

Use cases: columns, pillars, pipes, vases.

### 7.3 Boolean operations (CSG)

**Purpose:** Combine brushes via union, subtract, intersect.

```
function csgUnion(A, B):
    // Result = A ∪ B (still a brush if A∪B is convex; otherwise split into brushes)
    if !isConvex(A ∪ B): return splitIntoConvexBrushes(A ∪ B)
    return Brush(planes(A) ∪ planes(B) minus redundant planes)

function csgSubtract(A, B):
    // Result = A minus the volume of B
    // For each plane of B, invert it (flip normal) and clip A by it
    result = [A]
    for plane in planes(B):
        newResult = []
        for brush in result:
            newResult += clipBrushByPlane(brush, plane)
        result = newResult
    return result

function csgIntersect(A, B):
    // Result = A ∩ B
    return Brush(planes(A) ∪ planes(B))
```

The clipping step uses Sutherland–Hodgman in 3D. **Warning** (per [VDC Carve](https://developer.valvesoftware.com/wiki/Hammer_Carve_Command_Usage)): subtract often creates messy brushwork — only use when the result is still convex and does not need to be split.

### 7.4 Mirror / reflect

**Purpose:** Reflect a brush across an arbitrary plane.

```
function mirror(brush, mirrorPlane):
    // mirrorPlane defined by point p0 and normal n
    newPlanes = []
    for plane in brush.planes:
        // Reflect each plane: invert normal, reflect a point
        reflectedNormal = plane.normal - 2*(plane.normal·n)*n
        reflectedPoint  = reflect(plane.anyPoint, mirrorPlane)
        // Reverse winding order so face points outward in the mirror
        newPlanes += Plane(reflectedPoint, -reflectedNormal)
    return Brush(newPlanes)
```

Use cases: symmetric layouts, mirror-match geometry.

### 7.5 Array (linear / grid / radial)

**Purpose:** Repeat a brush along a line, on a grid, or around a center.

```
function arrayLinear(brush, count, offset):
    result = []
    for i in 0..count-1:
        result += translate(brush, offset * i)
    return result

function arrayGrid(brush, cols, rows, dx, dy):
    result = []
    for i in 0..cols-1:
        for j in 0..rows-1:
            result += translate(brush, (dx*i, dy*j, 0))
    return result

function arrayRadial(brush, count, radius, axis='z'):
    result = []
    for i in 0..count-1:
        angle = (i / count) * 2π
        result += rotateAboutAxis(brush, axis, angle)
        result += translate(result[-1], (radius*cos(angle), radius*sin(angle), 0))
    return result
```

Use cases: pillars, windows, fences, staircases, circular layouts.

### 7.6 Transform — translate / rotate / scale

**Purpose:** Move, rotate, or scale a brush.

```
function translate(brush, vec):
    return Brush(planes = [p.translate(vec) for p in brush.planes])

function rotate(brush, axis, angle):
    return Brush(planes = [p.rotate(axis, angle) for p in brush.planes])

function scale(brush, factor):
    // Scale all plane points around the brush centroid.
    // WARNING: non-uniform scale breaks convexity invariants and may produce
    // non-axis-aligned planes that Hammer then re-snaps, losing precision.
    return Brush(planes = [p.scale(brush.centroid, factor) for p in brush.planes])
```

Note: Texture UVs do not automatically follow unless texture lock is enabled — see §2.4.

### 7.7 Bevel / chamfer

**Purpose:** Replace sharp edges with small planar or curved faces.

```
function chamferEdges(brush, edges, distance):
    for edge in edges:
        // Find the two planes sharing this edge
        p1, p2 = planesAdjacentTo(brush, edge)
        // New plane: bisector offset inward by `distance`
        bisectorNormal = normalize(normalize(p1.normal) + normalize(p2.normal))
        pointOnEdge    = any point on `edge`
        offsetPoint    = pointOnEdge - bisectorNormal * distance
        newPlane       = Plane(offsetPoint, bisectorNormal)
        brush.planes += newPlane
    return brush

function bevelEdges(brush, edges, segments, radius):
    // Repeated chamfer with decreasing distance to approximate a rounded edge.
    for i in 1..segments:
        d = radius * cos(π/2 * i/segments)
        brush = chamferEdges(brush, edges, d)
    return brush
```

### 7.8 Hollow

**Purpose:** Convert a solid brush into a hollow shell (a "room").

```
function hollow(brush, wallThickness):
    // Outer brush unchanged; create inner brush shrunk by wallThickness along all 6 axes
    innerMin = brush.min + wallThickness
    innerMax = brush.max - wallThickness
    innerBrush = makeBox(innerMin, innerMax)
    // Use csgSubtract to carve the inner volume out of the outer brush,
    // producing 6 wall brushes (one per face of the original).
    return csgSubtract(brush, innerBrush)
```

Hammer's built-in "Hollow" command produces exactly this — N wall brushes. Each wall is a separate brush so the compiler can apply different visleaf treatment per face.

### 7.9 Texture alignment helpers

```
function alignToWorld(face):
    // Reset uaxis/vaxis to nearest world axes perpendicular to face.normal
    u, v = nearestWorldAxes(face.normal)
    face.uaxis = [u.x, u.y, u.z, 0, 0.25]
    face.vaxis = [v.x, v.y, v.z, 0, 0.25]
    face.rotation = 0

function alignToFace(face):
    // Reset offset so texture origin is at face's bottom-left corner
    p = faceBottomLeftVertex(face)
    face.uaxis[3] = -(dot(face.uaxis.xyz, p))
    face.vaxis[3] = -(dot(face.vaxis.xyz, p))

function fitToFace(face, textureWidthPx, textureHeightPx):
    bbox = faceBoundingBoxInLocalUV(face)
    face.uaxis.scale = textureWidthPx  / bbox.width
    face.vaxis.scale = textureHeightPx / bbox.height
    alignToFace(face)

function justify(face, mode):  // mode ∈ {L, R, T, B, C}
    bbox = faceBoundingBoxInLocalUV(face)
    switch mode:
        case 'L': face.uaxis.offset = -bbox.minU
        case 'R': face.uaxis.offset = -bbox.maxU + (face.width / textureWidthPx)
        case 'T': face.vaxis.offset = -bbox.maxV + (face.height / textureHeightPx)
        case 'B': face.vaxis.offset = -bbox.minV
        case 'C': face.uaxis.offset = -(bbox.minU + bbox.maxU) / 2
                  face.vaxis.offset = -(bbox.minV + bbox.maxV) / 2
```

### 7.10 Stairs generator

```
function makeStairs(width, height, depth, count, direction):
    // direction: 'N' | 'S' | 'E' | 'W'
    stepHeight = height / count
    stepDepth  = depth  / count
    result = []
    for i in 0..count-1:
        stepBottomZ = i * stepHeight
        stepTopZ    = (i+1) * stepHeight
        stepX       = i * stepDepth   // along the direction of travel
        // Each step is a wedge: floor at stepBottomZ, rises to stepTopZ
        step = makeWedge(
            min = (stepX,           -width/2, stepBottomZ),
            max = (stepX+stepDepth,  width/2, stepTopZ),
            riseAxis = direction
        )
        result += step
    return result
```

Typical defaults: width=128, stepHeight=8, stepDepth=16, count = total/8.

### 7.11 Arch generator

```
function makeArch(radius, wallWidth, startAngle, endAngle, segments, height, axis='z'):
    // radius: outer radius; wallWidth: thickness of arch wall
    innerRadius = radius - wallWidth
    angleSpan = endAngle - startAngle
    angleStep = angleSpan / segments
    brushes = []
    for i in 0..segments-1:
        a0 = startAngle + i * angleStep
        a1 = startAngle + (i+1) * angleStep
        // Define 8 planes: outer arc, inner arc, two side caps, top, bottom, and two radial caps
        outer0 = polarToCartesian(radius,       a0, axis)
        outer1 = polarToCartesian(radius,       a1, axis)
        inner0 = polarToCartesian(innerRadius,  a0, axis)
        inner1 = polarToCartesian(innerRadius,  a1, axis)
        // Extrude this 2D trapezoid along the axis by `height`
        brushes += extrudeTrapezoid([outer0, outer1, inner1, inner0], axis, height)
    return brushes
```

### 7.12 Displacement helpers (advanced)

```
function makeDisplacement(baseFace, power=3):
    // Create a dispinfo block on the given face.
    n = 2^power + 1
    dispinfo = {
        power: power,
        startposition: baseFace.bottomLeftVertex,
        elevation: 0,
        subdiv: false,
        normals:        // grid of (0,0,1) by default
        distances:      // grid of 0 by default
        offsets:        // grid of (0,0,0) by default
        offset_normals: // grid of baseFace.normal
        alphas:         // grid of 0
        triangle_tags:  // grid of 9 (flat & walkable)
        allowed_verts:  // all -1
    }
    return dispinfo

function paintGeometry(displacement, brush, radius, strength, direction='normal'):
    // For each vertex within `radius` of brush position:
    //   move it along (normal, x, y, z) by `strength`
    for v in displacement.vertices:
        if distance(v.position, brush.position) <= radius:
            v.distance += strength * falloff(distance, radius)
            // Recompute v.offsets to match the new position
```

### 7.13 Snapping helper

```
function snapToGrid(brush, gridSize=16):
    for plane in brush.planes:
        for p in plane.points:
            p.x = round(p.x / gridSize) * gridSize
            p.y = round(p.y / gridSize) * gridSize
            p.z = round(p.z / gridSize) * gridSize
    // After snapping, re-validate convexity (snapping may have introduced concavity)
    if !isConvex(brush):
        raise SnapError("snapping produced concave brush")
```

### 7.14 Validation helper

```
function validateBrush(brush):
    // Returns list of problems found.
    issues = []
    if brush.sides.length < 4:
        issues += "Brush has fewer than 4 sides"
    if !isConvex(brush):
        issues += "Brush is not convex"
    for side in brush.sides:
        if !isPlanar(side.points):
            issues += "Side has non-coplanar points"
        if isDegenerate(side.points):
            issues += "Side is degenerate (collinear points)"
    // Check that the brush bounds a finite volume
    if isUnbounded(brush.planes):
        issues += "Brush is unbounded (planes do not close)"
    return issues
```

### 7.15 Summary of recommended DSL operations

| Operation | Inputs | Output | Notes |
|-----------|--------|--------|-------|
| `box(min, max)` | 2 vertices | Brush | Most common primitive |
| `wedge(min, max, slope_axis)` | bounds + axis | Brush | Ramp/stair step |
| `cylinder(center, radius, height, segments, axis)` | center + dimensions | Brush | N-sided prism |
| `sphere(center, radius, segments)` | center + dimensions | Brush[] | Often invalid; warn user |
| `extrude(polygon2D, axis, distance)` | polygon + extrusion | Brush | Walls, pipes |
| `revolve(profile2D, axis, segments)` | profile + axis | Brush[] | Columns, vases |
| `csg.union(A, B)` / `.subtract(A, B)` / `.intersect(A, B)` | 2 brushes | Brush[] | Carve/hollow |
| `mirror(brush, plane)` | brush + plane | Brush | Symmetry |
| `array.linear(brush, count, offset)` / `.grid(...)` / `.radial(...)` | brush + layout | Brush[] | Repetition |
| `transform.translate(brush, vec)` / `.rotate(...)` / `.scale(...)` | brush + transform | Brush | Movement |
| `bevel(brush, edges, distance)` / `chamfer(...)` | brush + edges | Brush | Rounded corners |
| `hollow(brush, thickness)` | brush + thickness | Brush[] | Room shells |
| `texture.alignWorld(face)` / `.alignFace(face)` / `.fit(face)` / `.justify(face, mode)` | face | face | Texture alignment |
| `makeStairs(width, height, depth, count, dir)` | dimensions | Brush[] | Staircase |
| `makeArch(radius, wallWidth, startAng, endAng, segments, height)` | dimensions | Brush[] | Arches |
| `makeDisplacement(face, power)` | face + power | dispinfo | Terrain base |
| `snapToGrid(brush, gridSize)` | brush + size | Brush | Alignment |
| `validateBrush(brush)` | brush | issues[] | Quality check |

---

## 8. Sources

### Primary documentation (Valve Developer Community)

* [VMF (Valve Map Format)](https://developer.valvesoftware.com/wiki/VMF_(Valve_Map_Format)) — definitive specification of solid/side/dispinfo/entity.
* [Displacement](https://developer.valvesoftware.com/wiki/Displacement) — displacement fundamentals, power levels, limits.
* [Hammer Face Edit Dialog](https://developer.valvesoftware.com/wiki/Hammer_Face_Edit_Dialog) — texture alignment UI (Justify, Align: World/Face, Treat as one).
* [Hammer Block Tool](https://developer.valvesoftware.com/wiki/Hammer_Block_Tool) — primitives list (block, wedge, cylinder, sphere, spike, torus, arch).
* [Hammer Carve Command Usage](https://developer.valvesoftware.com/wiki/Hammer_Carve_Command_Usage) — vertex manipulation, clipping, carving, precision loss notes.
* [Complex Brush Creation](https://developer.valvesoftware.com/wiki/Complex_Brush_Creation) — sphere-corner, cylinder-corner, funnel, 90-degree tunnel curve techniques.
* [Hammer Map Menu](https://developer.valvesoftware.com/wiki/Hammer_Map_Menu) — grid size powers-of-two.
* [Dimensions (Half-Life 2 and Counter-Strike: Source)](https://developer.valvesoftware.com/wiki/Dimensions_(Half-Life_2_and_Counter-Strike:_Source)) — full player hull, door, corridor, jump distances.
* [Generic Keyvalues, Inputs and Outputs](https://developer.valvesoftware.com/wiki/Generic_Keyvalues,_Inputs_and_Outputs) — origin, angles, pitch/yaw.
* [Triggers](https://developer.valvesoftware.com/wiki/Triggers) — trigger_once, trigger_multiple, etc.
* [Working ladders](https://developer.valvesoftware.com/wiki/Working_ladders) — func_ladder.
* [light_dynamic](https://developer.valvesoftware.com/wiki/light_dynamic) — dynamic light keyvalues.
* [UV map](https://developer.valvesoftware.com/wiki/UV_map) — UV concept.

### Brush geometry / format internals

* [Stack Overflow: Quake MAP brushes](https://stackoverflow.com/questions/29628560/quake-map-brushes) — implicit plane equation by 3 points.
* [Quake 2 BSP File Format (GitHub: jayschwa)](https://github.com/jayschwa/Quake2.jl/blob/master/docs/BSP.spec.md) — `F(x,y,z) = Ax + By + Cz - D` half-space convention.
* [Quake Specs v3.4 §4 (gamers.org)](https://www.gamers.org/dEngine/quake/spec/quake-spec34/qkspec_4.htm) — plane equations and front/back determination.
* [Merlin3D: Importing Quake 1 Levels from .map files](https://merlin3d.wordpress.com/2018/09/10/importing-quake-1-levels-from-map-files) — `Ax + By + Cz - D = 0` form.
* [Reddit r/howdidtheycodeit: brush engines](https://www.reddit.com/r/howdidtheycodeit/comments/yzpvcy/earlier_3d_engineseditors_that_used_brushes_and) — brush = convex polyhedron defined by intersected planes.
* [GameDev.net: Quake MAP files to indexed vertices](https://gamedev.net/forums/topic/697918-quake-map-files-to-indexed-vertices) — vertex winding order computation.
* [GameDev.net: Intersection of two convex polyhedrons](https://gamedev.net) — half-space union for intersection.
* [MathOverflow: vertices → half-space representation](https://mathoverflow.net) — V-rep ↔ H-rep conversion.
* [Math StackExchange: bounded intersection of half-spaces is a polyhedron](https://math.stackexchange.com) — formal basis.
* [SciPy HalfspaceIntersection docs](https://docs.scipy.org) — practical implementation reference.
* [JuliaPolyhedra: Representation](http://juliapolyhedra.github.io) — H-representation via halfspaces.
* [HAL Inria: polyhedral intersection detection review](https://inria.hal.science) — Minkowski-sum approach.

### CSG / clipping algorithm

* [Wikipedia: Sutherland–Hodgman algorithm](https://en.wikipedia.org/wiki/Sutherland%E2%80%93Hodgman_algorithm) — polygon clipping method (the clipping method Valve cites).
* [Rosetta Code: Sutherland–Hodgman polygon clipping](https://rosettacode.org/wiki/Sutherland-Hodgman_polygon_clipping).
* [Sunshine's Homepage: Sutherland–Hodgman](https://www.sunshine2k.de/coding/java/SutherlandHodgman/SutherlandHodgman.html).
* [Georgia Tech: Computer Graphics – Clipping](https://sites.cc.gatech.edu/grads/h/Hao-wei.Hsieh/Haowei.Hsieh/mm.html).
* [OpenArena Mapping Manual: Brush manipulation](https://openarena.fandom.com/wiki/Mapping_manual/Brush_manipulation) — CSG Hollow behaviour.

### Hammer community & tutorials

* [TWHL: Brush Entity](https://twhl.info/wiki/page/Brush_Entity/9778) — brush entities, origin as center of rotation.
* [TWHL: light_environment](https://twhl.info) — light_environment keyvalues.
* [TWHL: Tutorial Ladders](https://twhl.info) — func_ladder + func_wall pairing.
* [Valve Developer Union: Intro to Source Mapping](https://valvedev.info/guides/intro-to-source-mapping/creating-entities) — entity creation workflow.
* [World of Level Design: Hammer Player Scale](https://www.worldofleveldesign.com) — door/corridor/wall dimensions reference.
* [World of Level Design: CS:GO Ladders](https://www.worldofleveldesign.com/categories/csgo-tutorials/csgo-clip-vs-playerclip.php) — ladder construction.
* [TF2Maps: Skewing textures in Hammer](https://tf2maps.net) — Align to View mode.
* [TF2Maps: All About Light](https://tf2maps.net) — light_spot ratios.
* [Mapcore: Favorite grid size in Hammer](https://www.mapcore.org) — community grid size conventions.
* [slipseer: Brush primitives for TrenchBroom](https://www.slipseer.com) — preset cylinder side counts (4, 6, 8, 10, 12, 16, 20, 24).
* [GameBanana: Introduction to Hammer](https://gamebanana.com) — primitive list overview.
* [Reddit r/hammer: Structure of VMF files](https://www.reddit.com/r/hammer/comments/lwzkr7/structure_of_vmf_files) — entities vs world brushes.
* [crashfort/HammerPatch (GitHub)](https://github.com/crashfort/HammerPatch) — vertex precision fix by recomputing from plane points.

### Existing VMF libraries (for reference)

* [pySourceSDK/ValveVMF (Python)](https://github.com/pySourceSDK/ValveVMF) — parse & edit .vmf.
* [BHSPitMonkey/vmflib (C++)](https://github.com/BHSPitMonkey/vmflib) — C++ VMF library with Solid/Side modelling classes.
* [LaVashikk/vmf-forge (Rust)](https://github.com/LaVashikk/vmf-forge) — Rust parser/serializer.
* [Dylancyclone/VMF2OBJ](https://github.com/Dylancyclone/VMF2OBJ) — VMF → OBJ geometry converter (includes brush CSG).
* [Godot Asset Library: VMFLib](https://godotengine.org) — Godot addon creating VMF for Portal 2.

---

## Appendix A: Quick reference — VMF plane example with CSG construction

From the VDC page, a six-sided brush defined by these six planes (a rectangular prism spanning x∈[-128,128], y∈[0,32], z∈[0,128]):

```
"plane" "(-128 32 128) (128 32 128) (128 0 128)"   // top (+Z)
"plane" "(-128 0 0) (128 0 0) (128 32 0)"          // bottom (-Z)
"plane" "(-128 32 128) (-128 0 128) (-128 0 0)"    // left (-X)
"plane" "(128 32 0) (128 0 0) (128 0 128)"         // right (+X)
"plane" "(128 32 128) (-128 32 128) (-128 32 0)"   // back (+Y)
"plane" "(128 0 0) (-128 0 0) (-128 0 128)"        // front (-Y)
```

The vertices of this brush are recovered by intersecting every triple of planes and discarding points outside any of the remaining planes. The eight surviving corners form the cuboid.

---

*Document end.*
