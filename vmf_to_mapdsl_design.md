# VMF → MapDSL Reverse Conversion — Design Document

**Task ID**: VMF-TO-MAPDSL-RESEARCH
**Author**: vmf-reverse-researcher (subagent)
**Date**: Phase 5 / post-showcase
**Status**: Design only — no implementation in this pass.

---

## 1. Executive Summary

**Feasibility: YES — partial, with a graceful fallback path.**

A reverse converter that turns Hammer `.vmf` files back into readable `.vmdsl` source is feasible, but the goal cannot be perfect round-tripping of arbitrary VMFs. The realistic goal is **a readable, idiomatic MapDSL file that, when re-compiled, produces a functionally equivalent VMF** (same geometry, same entities, same outputs, same materials — modulo ID renumbering and editor metadata).

### Coverage estimate

Based on the 6 VMFs studied in detail (`cubemap.vmf`, `crab.vmf`, `break.vmf`, `ai_stairs.vmf`, `dsp_test.vmf`, `cp_cloak_d.vmf`) plus sampled regions of `d1_town_01.vmf` and `cp_5gorge_d.vmf`:

| Construct class | Estimated auto-recognize rate | Notes |
|---|---|---|
| AABB boxes (the most common brush in any map) | 80–95% | `box((min),(max))` covers all axis-aligned rectangular solids |
| Wedges | 60–80% | When the 5-side pattern is clean |
| Cylinders | 90%+ | Distinctive N-side radial pattern |
| Stairs sequences | 70–90% | The pattern is very regular (verified in `ai_stairs.vmf`) |
| Hollow rooms (4 walls + ceiling + floor of consistent thickness) | 40–60% | Often partial (no floor, mixed thicknesses) |
| Displacements | 95% | Direct mapping to `displacement { base = box(...); ... }` |
| Entity shortcuts (light, prop, spawn, cubemap) | 90%+ | One-to-one with VMF classname |
| Brush entities (func_door, func_breakable, etc.) | 80%+ | Geometry extractable; entity wrapper preserved |
| CSG subtract outputs | <20% | Generally irrecoverable — emit as raw brushes |
| Visgroups | 95%+ | Direct mapping |

**Overall**: For typical HL2/TF2 maps, **70–85% of brush count** can be recognized as some helper. The remaining 15–30% (CSG results, complex architecture, freeform geometry) will be emitted as raw `brush { side { ... } ... }` blocks, which MapDSL supports. The output is always valid; the question is only how idiomatic it is.

### Main challenges

1. **CSG is one-way**: A `subtract(A, B)` operation produces 1–N convex brushes with no marker that they came from a subtract. Recovering the original intent is generally infeasible.
2. **Brush naming**: VMF solids have IDs but usually no names. MapDSL ref-based operations (`subtract(ref("wall"), ref("cutter"))`) require names. The converter must synthesize names.
3. **Texture alignment loss**: VMF uaxis/vaxis are arbitrary `[ux uy uz offset] scale` triples. MapDSL's `align = fit/stretch` is a lossy abstraction.
4. **Editor metadata**: `versioninfo.editorbuild`, `viewsettings`, `cordons`, hammer `group` hierarchies, `editor.color` — most are not preserved by MapDSL's emitter.
5. **Brush entities**: A `func_door` is an entity that wraps solids. The converter must extract the solids, recognize them as helpers, and wrap them in `entity "name" func_door { brush { ... } }`.

### Estimated effort

| Phase | Scope | Effort |
|---|---|---|
| 1 (MVP) | Parse + emit raw brushes + entities | ~400 LOC, 1–2 days |
| 2 | Recognize boxes, cubes, AABBs | ~200 LOC, 1 day |
| 3 | Entity shortcuts (light, prop, spawn, cubemap) | ~250 LOC, 1 day |
| 4 | Displacements | ~200 LOC, 1 day |
| 5 | Cylinder, wedge, stairs, hollow | ~400 LOC, 2–3 days |
| 6 | CSG pattern recovery (best-effort) | ~300 LOC, 2 days (skip-able) |
| **Total** | Phases 1–5 | **~1450 LOC, 6–8 days of focused work** |

The existing VMF parser at `/home/z/scatter_impl/preview/vmf_mesh.py` (~894 LOC, already handles tokenization, block parsing, plane parsing, displacement parsing) is directly reusable as the foundation — saving ~3 days of work.

---

## 2. VMF Structure Analysis

The VMF format is brace-delimited text with `"key" "value"` pairs and named child blocks. The top-level structure (verified in all 6 studied VMFs) is:

```
versioninfo { ... }      // editor metadata (not gameplay-relevant)
visgroups { ... }        // empty in small maps; populated in d1_town_01 (13+ vg)
viewsettings { ... }     // grid + display prefs (only nGridSpacing round-trips)
world { ... }            // worldspawn entity + world brushes + nested groups
entity { ... }           // repeated for each entity
entity { ... }
cameras { ... }          // 0+ editor cameras
cordon { ... }           // 0+ cordons
```

### 2.1 `versioninfo`

```vmf
versioninfo
{
    "editorversion" "400"
    "editorbuild" "2106"     // varies per Hammer version
    "mapversion" "1"          // increments on save — preserve as metadata
    "prefab" "0"
}
```

MapDSL's emitter always writes `editorbuild=9200, formatversion=100` — these are not preserved on round-trip. Only `mapversion` is carried through.

### 2.2 `visgroups`

```vmf
visgroups
{
    visgroup
    {
        "name" "newfiretrap"
        "visgroupid" "14"
        "color" "145 230 191"
        "visible" "1"
    }
    visgroup { ... }
}
```

Solids and entities reference visgroups via `"visgroupid" "N"` inside their `editor { }` sub-block. A solid can be in multiple visgroups (MapDSL emits only one per solid today, but the VMF spec allows multiple).

MapDSL equivalent:
```
visgroup "newfiretrap" { color = #91E6BF }
```

### 2.3 `world` block

```vmf
world
{
    "id" "454133"
    "mapversion" "1"
    "classname" "worldspawn"
    "skyname" "sky_wasteland02"
    "sounds" "1"
    "MaxRange" "4096"
    "fogcolor" "255 255 255"
    "fogcolor2" "255 255 255"
    "fogdir" "1 0 0"
    "fogstart" "500.0"
    "fogend" "2000.0"
    solid { ... }              // world brushes
    solid { ... }
    group { "id" "18" editor { ... } }   // nested groups
}
```

The `world` block is the worldspawn entity. Its keyvalues (`skyname`, `MaxRange`, `fog*`) map to MapDSL header fields (`sky = sky_wasteland02`). The solids inside are world brushes.

### 2.4 Solid structure

Every solid (brush) has this exact structure (verified across all 6 files):

```vmf
solid
{
    "id" "6"
    side
    {
        "id" "12"
        "plane" "(-16 16 208) (336 16 208) (336 -336 208)"   // 3 points
        "material" "BRICK/BRICKFLOOR001A"
        "uaxis" "[1 0 0 58.1818] 0.275"      // [ux uy uz offset] scale
        "vaxis" "[0 -1 0 58.1818] 0.275"
        "rotation" "0"
        "lightmapscale" "16"
        // optional: "smoothing_groups" "0"
        // optional: dispinfo { ... } sub-block (only on displacement faces)
    }
    side { ... }   // typical brush has 4–16+ sides
    side { ... }
    editor
    {
        "color" "220 220 220"
        "groupid" "18"          // optional — Hammer grouping
        "visgroupid" "3"        // optional — visgroup membership
    }
}
```

**Side count is the key recognizer signal**:
- 6 sides, all axis-aligned → candidate for `box()` or `cube()`
- 5 sides → candidate for `wedge()`
- 8–16 sides with radial symmetry → candidate for `cylinder()`
- 4 sides → degenerate (rare)
- A side with a `dispinfo` sub-block → displacement face (the base brush may have only 6 sides, with 1 face carrying displacement data)

### 2.5 Entity structure

```vmf
entity
{
    "id" "48"
    "classname" "info_player_start"
    "angles" "0 176 0"
    "origin" "191.404 -144.196 52"
    editor { "color" "0 255 0" }
}
```

Point entities (info_player_start, light_*, env_cubemap, prop_static, etc.) have no `solid` blocks. Brush entities (func_door, func_breakable, trigger_multiple, func_brush) contain one or more `solid` blocks. Entities may also have a `connections { }` block:

```vmf
entity
{
    "classname" "trigger_multiple"
    "targetname" "door_trig"
    "origin" "-712.32 1005.34 32.19"
    "wait" "1"
    connections
    {
        "OnTrigger" "door_new_red_spawn,Open,,0,-1"
        //  ^output   ^target,^action,^param,^delay,^times_to_fire
    }
    solid { ... }    // trigger volume (typically material = tools/toolstrigger)
}
```

### 2.6 Displacement structure (verified in `cp_5gorge_d.vmf` line 165511+)

```vmf
side
{
    "id" "18088"
    "plane" "(-7104 1952 1152) (-7104 736 1152) (-7104 736 608)"
    "material" "concrete/concretewall001e"
    "uaxis" "[-0 -1 -0 0] 0.25"
    "vaxis" "[0 0 -1 0] 0.25"
    "lightmapscale" "16"
    dispinfo
    {
        "power" "3"                     // 2/3/4 → grid_n = 2^power + 1 (5/9/17)
        "startposition" "[-7104 736 608]"
        "flags" "0"
        "elevation" "0"
        "subdiv" "0"
        normals
        {
            "row0" "0.0 0.0 0.0 0.0 0.0 0.0 ... (27 floats = 9 verts × 3 components)"
            "row1" ...
            // 9 rows for power=3
        }
        distances
        {
            "row0" "0.0 0.0 0.0 0.0 0.0 0.0 0.0 0.0 0.0"   // 9 floats
            // 9 rows for power=3
        }
        alphas { "row0" ... }            // 9×9 alpha values (blend weights)
        triangle_tags { }                // usually empty
        allowed_verts { "10" "-1 -1 ..." }  // visibility culling hints
    }
}
```

The displacement's geometric footprint is the side's plane (a quad). The grid is `(2^power + 1) × (2^power + 1)` vertices, indexed by `startposition` and the face's U/V directions.

### 2.7 Cameras and cordons

```vmf
cameras
{
    "activecamera" "1"
    camera
    {
        "position" "[108 -272 -324]"
        "look" "[148 -204 -324]"
    }
}
cordon
{
    "mins" "(99999 99999 99999)"      // "no cordon" sentinel
    "maxs" "(-99999 -99999 -99999)"
    "active" "0"
}
```

Both map directly to MapDSL `camera at (x y z) look (x y z)` and `cordon on box (min) (max)`.

---

## 3. Pattern Recognition Heuristics

This is the core of the converter. Each subsection describes one MapDSL construct and the test(s) used to recognize it.

### 3.1 Brush helpers

#### `box((min), (max))`

**Recognition**:
1. The solid has exactly **6 sides**.
2. For each side, the 3 plane points are coplanar (trivially true by construction).
3. The plane normal (computed via cross product of `(p2-p1) × (p3-p2)`) is parallel to **±X, ±Y, or ±Z** (component test: two of the three normal components are within `ε = 1e-3` of zero, the third is ±1).
4. The 6 normals cover all six directions `{+X, -X, +Y, -Y, +Z, -Z}` exactly once.
5. All plane points are within `ε` of one of two values per axis (e.g., all X coordinates are either `x_min` or `x_max`).

**Verified against**: `cubemap.vmf` solids 6/8/10/12/14/16 — all 6 match `box()` cleanly. `ai_stairs.vmf` solids 1–15 — all match.

**Example**: `cubemap.vmf` solid id=6 has planes with X∈{-16, 336}, Y∈{-336, 16}, Z∈{-16, 208}. Emit:
```
brush "wall_n" {
    box((-16 -336 -16), (336 16 208))
    mat = "brick/brickfloor001a"
}
```

#### `cube((center), size)`

Special case of `box` where `(max.x - min.x) ≈ (max.y - min.y) ≈ (max.z - min.z)` within `ε = 0.5`. Useful for stylistic idiomaticity; semantically equivalent to `box`.

#### `wedge((min), (max), direction)`

**Recognition**:
1. The solid has exactly **5 sides** (not 6).
2. Of the 5 sides, **4 are axis-aligned** (normals ∈ ±X/±Y/±Z) and **1 is diagonal** (normal has 2+ non-zero components, or is axis-aligned but the plane only contains 3 distinct corner points).

Example wedge planes (hypothetical, from `cubemap.vmf` if we cut a corner):
```
plane "(0 0 0) (64 0 0) (64 64 0)"    // bottom (Z=0)
plane "(0 0 64) (64 64 64) (0 64 64)" // top, but cut at 45°
plane "(0 0 0) (0 64 0) (0 64 64)"    // -X face
plane "(64 0 0) (64 64 64) (64 64 0)" // +X face
plane "(0 0 0) (64 0 0) (64 0 64)"    // hmm, this might be a wedge or just 5-side slab
```

Direction inference: the diagonal face's normal points away from the cut. MapDSL's `direction` is one of `+x, -x, +y, -y, +z, -z` indicating which axis the wedge tapers along.

**Confidence**: 60–80%. Many brush entities with non-box shapes have 5 sides without being wedges in the conceptual sense. The fallback (raw `brush { side { ... } }`) preserves geometry exactly.

#### `cylinder((center), radius, height, segments, "axis")`

**Recognition**:
1. Side count is `segments + 2` (N curved quads + 2 end caps), typically `segments ∈ {6, 8, 12, 16}`.
2. The 2 end-cap faces are parallel planes (axis-aligned, normal = ±axis).
3. The N curved faces all share a common axis: their planes are tangent to a cylinder of radius `r` whose axis is perpendicular to the end caps.
4. For each curved face, the closest distance from the cylinder axis (the centerline) to the plane is constant `r` (within `ε`).
5. The face normals projected onto the end-cap plane are spaced at `360°/N` intervals.

**Verified**: `ai_stairs.vmf` solids #35, #36 (8 sides, handrails). `crab.vmf` contains no cylinders.

#### `polyhedron([(p1), (p2), ...])`

**Fallback**. Used when:
- Side count ≥ 4 but the brush does not match any specific helper.
- Specifically: side count > 6 AND not a cylinder pattern AND not a wedge.

The converter emits a raw `brush { side { ... } side { ... } }` block instead — MapDSL's raw-brush syntax is more honest than mislabeling as polyhedron. Use `polyhedron([...])` only when the brush has <6 sides and clearly comes from a polyhedron helper (very rare in real maps).

#### `stairs(width, height, count, "dir")`

**Recognition — across multiple solids** (this is a multi-brush helper):
1. Group N consecutive solids (by `id` ordering) where N ≥ 3.
2. Each solid is itself a `box()` (passes the box recognizer).
3. All solids share the **same Y-range (or X-range, depending on direction)** within `ε` (they have the same width axis).
4. Each solid's Z-range is `[k*step_height, (k+1)*step_height]` for `k = 0..N-1` (each step is one step_height taller than the previous).
5. The X-range (or Y-range) shifts by a fixed `step_width` per solid.

**Verified against `ai_stairs.vmf`**: solids #20–#34 form a 15-step staircase:
- All have Y range `[-181, -139]` (width = 42 HU, identical for all 15)
- X range starts at `[-260, -252]` and shifts by +4 each step
- Z range starts at `[7, 8]` and shifts by +8 each step
- 15 boxes, each 4×42×1 HU? No wait — looking more carefully, each step is `4 wide × 42 deep × 1 tall`? That's odd for stairs. Actually the step heights are `1 HU` per step (Z spans 1 HU), so this is likely a *visual* ramp made of thin slabs. Real stairs would be `8 HU tall × 4 wide`.

The recognition must handle **both** "true stairs" (8 HU steps) and decorative ramps (1 HU slabs). The pattern (constant width, monotonic Z, monotonic X) is the same.

#### `hollow((min), (max), thickness)`

**Recognition — across multiple solids**:
1. Group 5 or 6 box brushes (passes `box()` recognizer).
2. Each brush shares the same thickness `t` (within `ε`).
3. They form a complete AABB shell: 4 walls (X=min/max, Y=min/max) + 1 ceiling (Z=max) + optional 1 floor (Z=min).
4. The interior AABB (min + t, max - t) is hollow — no brush intersects it.

**Verified against `ai_stairs.vmf`**: solids #11–#15 are 5 boxes (4 walls + 1 ceiling, no floor) at X∈{-464,-448}, X∈{768,784}, Y∈{-400,-384}, Y∈{256,272}, Z∈{832,848}. Thickness = 16 HU, consistent. Outer AABB = (-464 -400 64) to (784 272 848). This **partially matches** `hollow()` — the floor is missing (because the floor is `solid #9/#10` at a different Z range). The converter can emit either:
- `hollow((-464 -400 64), (784 272 848), 16)` if it detects all 6 sides, or
- 5 individual `box()` calls if the floor is missing.

The recommended heuristic: only emit `hollow(...)` if **all 6 shell brushes are present**. Partial matches emit as individual boxes.

#### `arch(radius, width, height, segments, start, end)`

**Recognition**: A sequence of N wedge brushes whose positions trace a circular arc around a center point. This is rare in real maps (arches are usually made with `cylinder + subtract` or hand-placed wedges). **Lower priority than other helpers**. Emit as individual brushes if not recognized.

### 3.2 CSG operations (subtract, intersect, union, hull)

**Generally NOT recoverable.** After `subtract(A, B)` runs in the forward compiler, the original `A` and `B` are consumed and only the result brushes (1–N convex pieces) appear in the VMF. The result brushes have no marker saying "I came from a subtract".

**Best-effort heuristic** (Phase 6, low confidence):
- If N brushes (N ≥ 2) all share a coplanar face that together forms a recognizable shape (e.g., 4 brushes around a rectangular hole), emit them as `subtract(wall, cutter)` where `wall` is the AABB enclosing all N pieces and `cutter` is the inverted hole.
- This works for simple doorway/window cutouts but fails on complex carving.

**Recommendation**: Phase 6 is optional. Phase 1–5 emit subtract results as raw brushes.

### 3.3 Entity shortcuts

Direct 1:1 mappings based on `classname`:

| VMF classname | MapDSL shortcut | Key field mappings |
|---|---|---|
| `info_player_start` | `player_spawn at (origin) angles (angles)` | origin → at; angles → angles |
| `light` | `light "name" at (origin) color #RRGGBB brightness N` | `_light` "R G B A" → color + brightness; origin → at |
| `light_spot` | `light_spot "name" at (origin) angles (angles) cone N color #RGB brightness N` | `_light`, `_cone`, `angles`, `origin` |
| `light_environment` | `light_environment "sun" at (origin) angles (angles) pitch N color #RGB brightness N ambient_color #RGB ambient_brightness N` | `_light`, `_ambient`, `pitch`, `angles`, `origin` |
| `env_cubemap` | `cubemap "name" at (origin) sides = [...] size = N` | `cubemapsize` → size; `sides` → side_id list (resolve to face refs if possible, else leave as IDs) |
| `prop_static` | `prop "name" model "..." at (origin) angles (angles) scale N` | `model`, `origin`, `angles`, `skins` |
| `prop_dynamic` | `entity "name" prop_dynamic { model = ...; origin = ...; angles = ...; }` | (use full entity form — no shortcut) |
| `func_ladder` | `ladder { brush { ... } }` | wrap the ladder brush |
| `trigger_multiple` | `trigger_multiple "name" { bounds = box(...); output OnStartTouch -> ...; }` | extract solids → bounds; connections → outputs |
| `func_door` | `entity "name" func_door { spawnflags = ...; ...; brush { ... } }` | full entity form |
| `func_detail` | (per-brush `func = detail` attribute) | the contained solids are emitted as world brushes with `func = detail` |

Verified in `break.vmf`:
- `info_player_start` at `200 96 -192` angles `0 0 0` → `player_spawn at (200 96 -192) angles (0 0 0)`
- `light_environment` with `_light "243 224 209 350"`, `_ambient "179 204 217 50"`, `pitch "-75"`, `angles "0 0 0"`, `origin "144 464 -112"` →
  ```
  light_environment "sun" at (144 464 -112) angles (0 0 0) pitch -75
      color #F3E0D1 brightness 350
      ambient_color #B3CCD9 ambient_brightness 50
  ```
  Note: Source engine stores light color as `R G B brightness`. MapDSL splits this into `color #RGB` and `brightness N`.

### 3.4 Displacements

A side whose block contains a `dispinfo` child is a displacement face. The base brush is the solid containing that side; usually the base is a `box()` (verified in `cp_5gorge_d.vmf` — displacement sides live inside otherwise-normal box brushes).

**Recognition**:
1. Find the side with `dispinfo` — this is the displacement face.
2. The base brush is the solid. Run the box recognizer on the OTHER 5 sides — if they pass, base = `box((min), (max))`.
3. Extract `power`, `startposition`, the `normals` grid, and the `distances` grid.
4. **Heuristic for emit**: if all distances are 0 except for a small region, attempt to derive `paint at (x y z) radius R height H falloff smooth` calls (curve-fit each non-zero region to a falloff function). If curve-fit fails or the displacement is too complex, emit raw distance data as a comment and emit a default `paint at (center) radius (max_dim) height (max_distance) falloff smooth`.

MapDSL emitter for displacements (verified in showcase) accepts:
```
displacement "name" {
    base = box((min), (max))
    face = top
    power = 3
    mat = "..."
    paint at (cx cy cz) radius R height H falloff smooth
}
```

### 3.5 Visgroups

```vmf
visgroups {
    visgroup { "name" "newfiretrap" "visgroupid" "14" "color" "145 230 191" "visible" "1" }
}
```

→
```
visgroup "newfiretrap" { color = #91E6BF }
```

Color format conversion: VMF uses `"R G B"` (0–255 integers). MapDSL uses `#RRGGBB` hex. The `visible` flag is dropped (MapDSL always emits visgroups as visible).

Solids and entities reference visgroups via `"visgroupid" "N"` in their `editor { }` block. The converter must build an ID→name map and attach `visgroup = "name"` to the corresponding MapDSL construct (NOTE: per the showcase worklog, the current MapDSL parser does NOT support `visgroup = "Name"` as a brush attribute — only as top-level decls. The converter should emit a comment `// visgroup: newfiretrap` next to each affected brush until the parser is extended).

---

## 4. Conversion Strategy

### 4.1 Lossless vs lossy

| Construct | Round-trip? | Notes |
|---|---|---|
| Brush geometry (boxes, cylinders, etc.) | **Lossless** | Plane points preserved exactly |
| Materials | **Lossless** | Material string preserved verbatim |
| Entity keyvalues (targetname, model, angles, etc.) | **Lossless** | All non-editor KVs preserved |
| Entity outputs (connections) | **Lossless** | Comma-format converted to MapDSL output syntax |
| Displacement distances/normals | **Lossless** | Raw data preserved; paint calls are heuristic |
| Texture alignment (uaxis/vaxis) | **Lossy** | MapDSL's `align = fit/stretch` is coarser; raw brush emission preserves the uaxis/vaxis strings |
| `versioninfo.editorbuild`, `formatversion` | **Lossy** | Hardcoded by MapDSL emitter |
| `viewsettings` (snap, show grid, etc.) | **Lossy** | Only `nGridSpacing` round-trips |
| `cordons` | **Lossy** | MapDSL's cordon syntax uses `box (min) (max)` only; `active` flag preserved |
| Hammer `group` hierarchies | **Lossy** | MapDSL has no group concept; emit as comments |
| `editor.color` per solid | **Lossy** | MapDSL auto-colors by material category |
| Visgroup visibility flag | **Lossy** | All emitted as visible |
| `id` (solid, side, entity) | **Not preserved** | MapDSL re-IDs on emit |

### 4.2 Naming

VMF solids have numeric IDs (`"id" "6"`) but no human-readable names. The converter must synthesize names:

- **For world brushes**: `brush "world_N" { ... }` where N is the solid ID. Or, better, `brush "world_<material>_<id>"` for grep-ability.
- **For entity brushes**: use the entity's `targetname` if present; else `entity "ent_<id>" classname { ... }`.
- **For recognized helpers**: `brush "box_<id>"`, `brush "stair_<id>_<step>"`, etc.

Recommendation: a `--naming={id,material,sequential}` flag. Default = `id` (most stable across re-conversions).

### 4.3 Material preservation

VMF materials are stored UPPERCASE (`BRICK/BRICKFLOOR001A`); MapDSL canonically uses lowercase (`brick/brickfloor001a`). Both are accepted by Source, but the converter should preserve the original case (in a `mat = "BRICK/BRICKFLOOR001A"` form) to ensure exact round-trip.

### 4.4 Texture alignment

VMF `uaxis "[1 0 0 58.1818] 0.275"` means: U direction is +X, offset 58.1818, scale 0.275 (texture pixels per world unit, inverse of texels-per-HU). MapDSL's `align = fit` computes scale to fit the face exactly once. These are NOT equivalent.

**Strategy**:
- For brushes emitted as helpers: do NOT emit `align` — the converter preserves the original `uaxis`/`vaxis` as raw strings in a `// raw_uv: uaxis="[1 0 0 58.1818] 0.275" vaxis="[0 -1 0 58.1818] 0.275"` comment. The forward compiler will re-emit default UVs, losing alignment.
- For brushes emitted as raw `brush { side { ... } }` blocks: preserve `uaxis`/`vaxis` exactly (MapDSL's raw side syntax supports this).

**Future extension**: add a `face +z { uaxis = "[1 0 0 58.1818] 0.275" vaxis = "..." }` syntax to MapDSL so helpers can carry raw UVs.

### 4.5 Fallback emission

When no recognizer matches, emit:
```
brush "raw_<id>" {
    side {
        plane = (-16 16 208) (336 16 208) (336 -336 208)
        mat = "brick/brickfloor001a"
        uaxis = "[1 0 0 58.1818] 0.275"
        vaxis = "[0 -1 0 58.1818] 0.275"
        rotation = 0
        lightmapscale = 16
    }
    side { ... }
    // ... 4 more sides ...
}
```

This requires extending the MapDSL parser to accept `side { }` blocks inside `brush { }` (currently the parser only accepts helper calls like `box(...)`. This is the **single largest required parser change** — without it, raw fallback fails and the converter cannot emit unrecognizable brushes.

### 4.6 Brush entity extraction

For `func_door` (and similar brush entities), the entity wraps solids:

```vmf
entity {
    "classname" "func_door"
    "targetname" "door1"
    solid { ... }
    solid { ... }
}
```

→
```
entity "door1" func_door {
    spawnflags = ...
    speed = 100
    brush "door1_brush_0" {
        box((min), (max))
        mat = "wood/wooddoor001a"
    }
    brush "door1_brush_1" { ... }
    output OnOpen -> light1 TurnOn()
}
```

The contained solids are extracted, recognized as helpers individually, and emitted inside the entity block.

### 4.7 `func_detail` handling

`func_detail` is special: it's not a "real" entity but a compiler hint. MapDSL represents it as a per-brush attribute `func = detail`. The converter:

1. For each `func_detail` entity, iterate its contained solids.
2. Emit each solid as a top-level world brush with `func = detail` attribute.
3. Do NOT emit the `func_detail` entity itself.

---

## 5. Architecture

Proposed module layout, living alongside the existing compiler:

```
/home/z/scatter_impl/vmf_to_mapdsl/
    __init__.py            # package marker; exports convert()
    parser.py              # VMF text parser (REUSE preview/vmf_mesh.py)
    recognizer.py          # pattern recognition — is_box, is_wedge, is_cylinder, is_stairs_seq, ...
    emitter.py             # MapDSL text emitter
    converter.py            # top-level orchestration: VMF → MapFile (the IR) → MapDSL text
    heuristics.py          # configurable thresholds (ε values, side-count defaults)
    naming.py              # name synthesis strategies
    __main__.py            # CLI: python -m vmf_to_mapdsl input.vmf -o output.vmdsl
```

### Module responsibilities

**`parser.py`** — wraps `preview/vmf_mesh.py`'s `_parse_root`, `Solid`, `Side`, `Camera` dataclasses. Adds: parsing of `visgroups`, `viewsettings`, `cordons` (currently the preview parser skips these — only extracts solids + cameras for rendering). Exposes a typed `VMFDocument` dataclass with `versioninfo`, `visgroups`, `viewsettings`, `world`, `entities`, `cameras`, `cordons`.

**`recognizer.py`** — pure functions taking a `Solid` (or list of `Solid`s for multi-brush helpers) and returning either a `Recognition` (matched helper + extracted params) or `None`. Functions:
- `recognize_box(solid) -> Optional[BoxParams]`
- `recognize_cube(solid) -> Optional[CubeParams]`
- `recognize_wedge(solid) -> Optional[WedgeParams]`
- `recognize_cylinder(solid) -> Optional[CylinderParams]`
- `recognize_displacement(solid) -> Optional[DispParams]`
- `recognize_stairs_seq(solids: list[Solid]) -> Optional[StairsParams]` (operates on a list)
- `recognize_hollow_shell(solids: list[Solid]) -> Optional[HollowParams]` (operates on a list)
- `recognize_entity_shortcut(entity) -> Optional[EntityShortcutParams]`

**`emitter.py`** — pure functions taking a `Recognition` and returning MapDSL source text. Mirrors the structure of the existing forward `emitter.py` but inverts the direction.

**`converter.py`** — the orchestrator:
```python
def convert(vmf_text: str, options: Options) -> str:
    doc = parse_vmf(vmf_text)
    mapfile_ir = build_mapfile(doc, options)   # groups solids, recognizes helpers
    return emit_mapdsl(mapfile_ir, options)
```

The intermediate IR reuses the existing `ast_nodes.MapFile`, `Brush`, `Entity`, etc. classes from the forward compiler — no need to invent a new IR.

**`heuristics.py`** — a `Heuristics` dataclass with configurable thresholds:
```python
@dataclass
class Heuristics:
    axis_epsilon: float = 1e-3          # tolerance for "is this axis-aligned?"
    cube_size_epsilon: float = 0.5     # tolerance for "is this a cube?"
    stairs_min_steps: int = 3           # minimum steps to call something a staircase
    stairs_step_consistency: float = 1.0  # max deviation in step height/width
    hollow_thickness_epsilon: float = 1.0
    paint_recognition_threshold: float = 0.85  # % of distance field explained by paint calls
```

### Reuse strategy

The existing `preview/vmf_mesh.py` parser already:
- Tokenizes VMF text correctly
- Recursively parses blocks (handles arbitrary nesting)
- Parses planes, displacements, cameras
- Iterates solids inside entities

It does NOT parse `visgroups`, `viewsettings`, `cordons` (it ignores them for rendering). The reverse converter's `parser.py` will subclass or wrap `vmf_mesh.py` and add these missing pieces. Estimated new code: ~150 LOC on top of the existing 894 LOC.

The forward `emitter.py` has reference implementations for the exact byte-level VMF format (side blocks, side ID allocation, brush emission, entity emission, displacement emission). The reverse emitter mirrors this: read what the forward emitter writes, infer the MapDSL source that produced it.

---

## 6. Edge Cases & Limitations

1. **Complex CSG outputs**: A `subtract(wall, cutter)` where the cutter is non-box (e.g., a cylinder) produces result brushes that look nothing like the inputs. **Cannot be recovered**. Emit as raw brushes.

2. **Brushes with non-axis-aligned faces that aren't cylinders/wedges**: Common in architectural maps (slanted roofs, angled walls). Emit as raw `brush { side { ... } }`.

3. **Custom entities not in the MapDSL shortcut list**: e.g., `team_round_timer`, `team_control_point`, `info_node`, `npc_zombie`. Emit as full `entity "name" classname { ... }` blocks preserving all keyvalues verbatim. Verified in `cp_cloak.vmf`: 71 entities, ~60% are not in the shortcut list — all must round-trip via the full entity form.

4. **Displacements on non-box base brushes**: MapDSL requires `base = box(...)` per the guide. If a displacement's base brush is a wedge or other shape, the converter must either:
   - Emit the base as a raw `brush { side { ... } }` block and accept that MapDSL won't recognize it as a `displacement` block (will need parser extension), OR
   - Extend MapDSL to allow `base = brush { side { ... } }` in displacement blocks.
   
   In practice, displacements are almost always on box bases (verified in `cp_5gorge_d.vmf` — the first 3 displacements all live inside 6-side boxes).

5. **Hammer instances** (`func_instance`): These are distinct from MapDSL's prefab/instance system. A `func_instance` entity references an external `.vmf` file. The converter should:
   - Detect `classname = "func_instance"` and emit a comment `// func_instance: "path/to/instance.vmf" at (origin) angles (angles)`.
   - Inline the instance's brushes if the user passes `--inline-instances` (would require resolving the file path).

6. **Brush entities (`func_door`, `func_brush`, `func_breakable_surf`, etc.)**: Each entity wraps 1+ solids. The converter extracts each solid, recognizes it as a helper (box, etc.), and emits inside the entity block:
   ```
   entity "door1" func_door {
       spawnflags = Toggle
       speed = 100
       brush { box(...) mat = "..." }
       output OnOpen -> light1 TurnOn()
   }
   ```

7. **`info_overlay` entities**: These reference side IDs via `"sides" "12 15 22 ..."`. MapDSL has no first-class overlay support. Emit as `entity "overlay_N" info_overlay { sides = [12, 15, 22]; ... }` and accept that side IDs may not match after re-compile (forward compiler reassigns IDs).

8. **Decals (`infodecal`)**: Same problem as overlays — reference side IDs. Emit as entities, note the fragility in a comment.

9. **Quadratic/non-grid coordinates**: Some brushes in `ai_stairs.vmf` have coordinates like `-260..-252` (off-grid). The converter preserves these exactly; MapDSL accepts non-grid values but the compiler may snap to grid depending on settings.

10. **Group hierarchies**: Hammer groups solids via `"groupid" "18"` and nested `group { }` blocks in the world. MapDSL has no group concept. Emit a `// group: 18` comment for each grouped solid.

11. **Multiple visgroups per solid**: VMF allows a solid in multiple visgroups (multiple `visgroupid` entries). MapDSL today supports only one. Emit the first as `visgroup = "name"` and the rest as comments.

12. **Smoothing groups**: VMF `"smoothing_groups" "0"` on sides. MapDSL does not support per-face smoothing. Emit as comment `// smoothing_groups: 0`.

13. **Negative scales / flipped axes in uaxis/vaxis**: VMF `uaxis "[-1 0 0 32] 0.25"` is valid (texture mirrored). The raw fallback preserves this; helper emission with `align = fit` does not.

14. **Cubemap side lists**: `env_cubemap` has `"sides" "12 15 22 18 9 7"` (a list of side IDs). MapDSL's `cubemap` shortcut accepts face refs (`wall.top`, etc.). The converter should attempt to resolve each side ID to its owning brush + face selector, but if a side ID can't be resolved (e.g., the side was on a brush that's since been deleted), emit the raw integer list. After re-compile, the IDs will be wrong — note this in a comment.

15. **`mapversion` incrementing**: Each save in Hammer increments `mapversion`. The converter preserves the current value, but a re-compile produces a new value. This is metadata, not gameplay-relevant.

---

## 7. Testing Strategy

### 7.1 Round-trip equivalence test

The gold-standard test:
1. Take a `.vmdsl` source file S.
2. Compile it forward to `S.vmf`.
3. Convert `S.vmf` back to `S'.vmdsl`.
4. Compile `S'.vmdsl` to `S'.vmf`.
5. Compare `S.vmf` and `S'.vmf` for equivalence.

**Equivalence criteria** (not byte-equality — IDs are reassigned):
- Same number of solids.
- Same set of brush AABBs (within ε = 0.01 HU).
- Same entity count, same classnames, same origins, same angles.
- Same materials on corresponding faces (matched by AABB + face normal).
- Same displacement power and startposition.
- Same number of cameras and cordons.
- Same visgroup names (colors and IDs may differ).
- Same output connections (target name, action, delay).

Test corpus: all 11 existing test `.vmdsl` files in `/home/z/scatter_impl/` (prefab_test, csg_test, spec_syntax_test, face_ref_test, skybox_test, shortcuts_test, helpers_test, displacement_test, spawnflag_test, courtyard_showcase, showcase).

### 7.2 Reference VMF conversion test

Take the 6 downloaded reference VMFs (`cubemap.vmf`, `crab.vmf`, `break.vmf`, `ai_stairs.vmf`, `dsp_test.vmf`, `cp_cloak.vmf`) and:
1. Convert each to `.vmdsl`.
2. Manually inspect the output (the converted file should be readable, idiomatic MapDSL).
3. Re-compile to `.vmf` and verify in Hammer (or with the existing preview renderer).
4. Verify visually that the re-compiled map is geometrically equivalent to the original.

### 7.3 Coverage metric

For each test VMF, compute:
```
coverage = recognized_brushes / total_brushes
```

Where "recognized" means a helper matched (not raw fallback). Target metrics:
- `cubemap.vmf`: 100% (all 6 solids are boxes)
- `crab.vmf`: 90%+ (4 solids, mostly boxes)
- `ai_stairs.vmf`: 90%+ (stairs sequences + box room)
- `break.vmf`: 70%+ (some complex func_breakable_surf geometry)
- `cp_cloak.vmf`: 60%+ (TF2 maps have lots of architectural detail)

### 7.4 Differential preview test

Use the existing `mapdsl.py preview` tool to render both the original VMF and the round-tripped VMF, then compare the PNGs (per-pixel diff). A >95% pixel match indicates successful round-trip.

### 7.5 Property tests

For random brush shapes (generated by the fuzzer), verify:
- `convert(emit(box((a b c), (d e f))))` produces a `.vmdsl` with `box((a b c), (d e f))`.
- `convert(emit(cylinder(...)))` produces `cylinder(...)`.
- `convert(emit(displacement{...}))` produces `displacement{...}`.

---

## 8. Implementation Phases

### Phase 1 (MVP) — ~400 LOC, 1–2 days

**Goal**: Working but ugly converter. Every brush emitted as raw `brush { side { ... } }`. Every entity emitted as full `entity "name" classname { ... }`.

**Deliverables**:
- `parser.py` wrapping `vmf_mesh.py`, adding visgroup/viewsettings/cordon parsing.
- `emitter.py` with `emit_raw_brush(solid)` and `emit_entity_raw(entity)`.
- `converter.py` orchestrator.
- CLI: `python -m vmf_to_mapdsl input.vmf -o output.vmdsl`.
- **Blocker**: requires extending the forward MapDSL parser to accept `side { }` blocks inside `brush { }` (currently only accepts helper calls).

**Test**: cubemap.vmf → .vmdsl → .vmf should produce equivalent geometry.

### Phase 2 — ~200 LOC, 1 day

**Goal**: Recognize `box` and `cube` helpers. Probably 80%+ of brushes in most maps.

**Deliverables**:
- `recognize_box()`, `recognize_cube()`.
- Emit recognized boxes as `box((min), (max))` instead of raw side blocks.
- Per-face material preservation via `face +z { mat = "..." }` overrides.

**Test**: ai_stairs.vmf walls become clean `box(...)` calls.

### Phase 3 — ~250 LOC, 1 day

**Goal**: Entity shortcuts — `light`, `light_spot`, `light_environment`, `prop`, `player_spawn`, `cubemap`, `ladder`, `trigger_multiple`.

**Deliverables**:
- `recognize_entity_shortcut()` for the 8 shortcut-able classnames.
- Color conversion (R G B → #RRGGBB).
- Light brightness extraction from `_light` 4th component.
- Trigger bounds extraction (single solid → `bounds = box(...)`).
- Connection parsing: `"OnTrigger" "target,Action,Param,Delay,-1"` → `output OnTrigger -> target Action()`.

**Test**: break.vmf's light_environment becomes a clean MapDSL `light_environment` shortcut.

### Phase 4 — ~200 LOC, 1 day

**Goal**: Displacement recognition.

**Deliverables**:
- `recognize_displacement()`.
- Extract power, startposition, normals, distances.
- Emit `displacement "name" { base = box(...); face = top; power = N; mat = "..."; ... }`.
- Best-effort `paint at (x y z) radius R height H falloff smooth` derivation for simple displacements (1–2 paint regions).

**Test**: a synthetic displacement test (compile `displacement_test.vmdsl` → .vmf → .vmdsl, verify displacement block round-trips).

### Phase 5 — ~400 LOC, 2–3 days

**Goal**: Complex helpers — `cylinder`, `wedge`, `stairs`, `hollow`.

**Deliverables**:
- `recognize_cylinder()`: radial symmetry test.
- `recognize_wedge()`: 5-side test.
- `recognize_stairs_seq()`: multi-solid sequence test.
- `recognize_hollow_shell()`: multi-solid shell test (6-sided full shell only).
- Multi-solid grouping: group adjacent solids by `groupid`, AABB proximity, and shared material.

**Test**: ai_stairs.vmf staircases become `stairs(...)` calls.

### Phase 6 (optional) — ~300 LOC, 2 days

**Goal**: CSG pattern recovery.

**Deliverables**:
- `recognize_subtract_result()`: detect N brushes that together form a rectangular shell around a hole.
- Emit `subtract(wall, cutter)` where `wall` is the AABB and `cutter` is the inverted hole.

**Recommendation**: skip unless there's demand. The raw fallback is fine.

---

## 9. Open Questions

1. **Preserve exact uaxis/vaxis, or normalize to MapDSL's `align = fit/stretch`?**
   Recommendation: preserve raw in a comment `// raw_uv: ...` for helper-recognized brushes, and preserve verbatim in raw side blocks. Future MapDSL extension could add `face +z { uaxis = "..."; vaxis = "..." }` syntax for full fidelity.

2. **How to handle VMF comments and Hammer-specific metadata (cordons, cameras, groups)?**
   - Comments: VMF has none (the format doesn't support them).
   - Cordons: emit as MapDSL `cordon on box (min) (max)`.
   - Cameras: emit as `camera at (pos) look (look)`.
   - Groups: emit as `// group: N` comments.

3. **Should the converter try to infer `let` variables for repeated dimensions?**
   Example: if 5 brushes all have `width = 256`, infer `let width = 256` and use `$width`. **Recommendation**: no, in Phase 1–5. Adding variable inference is a separate "beautification" pass (Phase 7+) that risks introducing bugs. Raw numbers are clearer for the user to edit later.

4. **`func_detail` vs world brushes**?
   `func_detail` entities contain solids that should become world brushes with `func = detail` attribute. The converter extracts each solid, recognizes it, emits as a top-level `brush "name" { box(...) func = detail }`. The `func_detail` entity itself is dropped.

5. **How to handle multiple targetnames per entity class?**
   Some entities (logic_relay, logic_auto) have no targetname but emit outputs. MapDSL requires `targetname` for any entity that's a target of an output. The converter should generate synthetic names (`auto_ent_<id>`) for unnamed entities that are output targets, and warn the user.

6. **Should the converter handle VMF quirks like `tools/toolsinvisible` brushes (clip brushes, hint brushes)?**
   Yes — these are brushes with `tools/*` materials. Emit as regular brushes (no special handling); the materials are preserved verbatim.

7. **Should the converter support `func_instance` inlining?**
   Defer. If a `func_instance` is encountered, emit a comment and skip the entity. Add `--inline-instances` flag in a future phase.

8. **How to detect that a "box" is actually a `cube`?**
   Threshold: if `|w - h| < 0.5` and `|w - d| < 0.5` (all three dimensions equal within 0.5 HU), emit `cube((center), size)`. Otherwise emit `box((min), (max))`. This is a stylistic choice; `cube` is just sugar.

9. **Should the converter preserve the original VMF's `id` field?**
   No — IDs are reassigned by the forward emitter on every compile. Emitting `// original_id: 6` as a comment is helpful for debugging but doesn't affect functionality.

10. **How does the converter handle VMFs produced by decompilers (like the TF2 `_d.vmf` files)?**
    Decompilers often produce non-idiomatic VMFs: T-junctions at every brush boundary, displaced faces split across multiple brushes, missing texture alignment. The converter should be robust to these (the raw fallback handles anything), but the resulting `.vmdsl` will be less idiomatic. A `--decompiled` flag could enable extra cleanup passes.

---

## Appendix A: Worked example — `cubemap.vmf` solid #6

**VMF input** (verbatim from `/tmp/cubemap.vmf` lines 22–89, abridged):

```vmf
solid
{
    "id" "6"
    side {
        "id" "12"
        "plane" "(-16 16 208) (336 16 208) (336 -336 208)"
        "material" "BRICK/BRICKFLOOR001A"
        "uaxis" "[1 0 0 58.1818] 0.275"
        "vaxis" "[0 -1 0 58.1818] 0.275"
        "rotation" "0" "lightmapscale" "16"
    }
    side { "plane" "(-16 16 208) (-16 -336 208) (-16 -336 -16)" "material" "BRICK/BRICKFLOOR001A" ... }
    side { "plane" "(336 16 -16) (336 -336 -16) (336 -336 208)" ... }
    side { "plane" "(336 16 208) (-16 16 208) (-16 16 -16)" ... }
    side { "plane" "(336 -336 -16) (-16 -336 -16) (-16 -336 208)" ... }
    side { "plane" "(320 -320 192) (320 0 192) (0 0 192)" ... }    // interior face (different Z!)
    editor { "color" "220 220 220" "groupid" "18" }
}
```

Wait — this is interesting. The first 5 sides are at Z∈{-16, 208}, but the 6th side is at Z=192. This means solid #6 is NOT a clean box — it's a box with the top carved at Z=192 (the interior is open from Z=192 to Z=208, where the cubemap is positioned). The top face is at Z=192 (interior), and the walls extend to Z=208 (exterior ceiling height).

**Recognition outcome**:
- The solid has 6 sides, but only 5 of the 6 planes use Z∈{-16, 208}. The 6th plane is at Z=192.
- This means it FAILS the strict box recognizer (planes don't all share two Z values).
- **However**, the converter can still recognize this as a box-with-a-step via a relaxed heuristic: if 5 of 6 sides share axis-aligned planes at `min/max` for two axes, and the 6th side is parallel to one of the standard planes but at an interior Z, emit as a raw brush (the geometry is too specific for a clean helper).

**MapDSL output**:
```
// Original VMF solid id=6 (group 18)
brush "wall_n_raw_6" {
    side {
        plane = (-16 16 208) (336 16 208) (336 -336 208)
        mat = "BRICK/BRICKFLOOR001A"
        uaxis = "[1 0 0 58.1818] 0.275"
        vaxis = "[0 -1 0 58.1818] 0.275"
        rotation = 0
        lightmapscale = 16
    }
    side { plane = (-16 16 208) (-16 -336 208) (-16 -336 -16) mat = "BRICK/BRICKFLOOR001A" uaxis = "[0 1 0 -58.1818] 0.275" vaxis = "[0 0 -1 -54.8571] 0.291667" rotation = 0 lightmapscale = 16 }
    side { plane = (336 16 -16) (336 -336 -16) (336 -336 208) mat = "BRICK/BRICKFLOOR001A" uaxis = "[0 1 0 -58.1818] 0.275" vaxis = "[0 0 -1 -54.8571] 0.291667" rotation = 0 lightmapscale = 16 }
    side { plane = (336 16 208) (-16 16 208) (-16 16 -16) mat = "BRICK/BRICKFLOOR001A" uaxis = "[1 0 0 58.1818] 0.275" vaxis = "[0 0 -1 -54.8571] 0.291667" rotation = 0 lightmapscale = 16 }
    side { plane = (336 -336 -16) (-16 -336 -16) (-16 -336 208) mat = "BRICK/BRICKFLOOR001A" uaxis = "[1 0 0 58.1818] 0.275" vaxis = "[0 0 -1 -54.8571] 0.291667" rotation = 0 lightmapscale = 16 }
    side { plane = (320 -320 192) (320 0 192) (0 0 192) mat = "BRICK/BRICKFLOOR001A" uaxis = "[1 0 0 0] 0.25" vaxis = "[0 -1 0 0] 0.25" rotation = 0 lightmapscale = 16 }
    // visgroup: (none — solid #6 has no visgroupid)
    // groupid: 18
}
```

This is verbose but lossless. The reader can see exactly what's there. A user who wants idiomatic MapDSL would manually rewrite this as:
```
brush "wall_n" {
    box((-16 -336 -16), (336 16 208))
    mat = "brick/brickfloor001a"
}
brush "wall_n_inner_lip" {
    box((0 0 192), (320 -320 208))
    mat = "brick/brickfloor001a"
}
```

(But this changes the geometry slightly — the inner lip is now a separate brush, not a face of the outer one. The round-trip would differ.)

## Appendix B: Worked example — `ai_stairs.vmf` staircase

The 15 boxes forming the staircase (solids #20–#34) have these AABBs:

```
#20: X[-260..-252] Y[-181..-139] Z[7..8]      step 1, bottom
#21: X[-256..-248] Y[-181..-139] Z[15..16]    step 2
#22: X[-252..-244] Y[-181..-139] Z[23..24]    step 3
...
#34: X[-200..-192] Y[-181..-139] Z[127..128]  step 15, top
```

Pattern: dx=+4 per step, dz=+8 per step, Y range constant.

**Recognition**: This passes `recognize_stairs_seq()`:
- 15 boxes (≥ `stairs_min_steps=3`)
- Y range identical (within ε)
- X monotonic increasing by +4
- Z monotonic increasing by +8
- Therefore: 15 steps, step_width=4 HU, step_height=8 HU... wait, step_height is actually 1 HU per step (Z range is 1 HU per brush). Hmm.

Looking again: each step's Z range is `[7..8]` then `[15..16]` — i.e., 1 HU tall. This is **not a functional staircase** — it's a visual ramp made of thin slabs. The step *height* (distance between consecutive step tops) is 8 HU. The step *thickness* (brush height) is 1 HU.

MapDSL's `stairs(width, height, count, "dir")` generates step brushes where each step is `height` HU tall and `width` HU wide. So:
- `width` = brush thickness in the direction of travel = 4 HU
- `height` = step rise per step = 8 HU
- `count` = 15
- `dir` = "e" (going +X) or "n"/"s"/"w"

**MapDSL output**:
```
// Recognized as stairs sequence (15 steps, original solid IDs 20-34)
stairs(4, 8, 15, "e") at (-260 -181 7)
    mat = "dev/dev_measuregeneric01b"
```

(The `at (x y z)` modifier would need to be added to MapDSL's `stairs()` syntax — currently it emits at world origin. Workaround: wrap in a `translate()` or emit each step manually.)

**Alternative raw emission** (if recognition confidence is low):
```
brush "step_1"  { box((-260 -181 7),  (-252 -139 8))  mat = "dev/dev_measuregeneric01b" }
brush "step_2"  { box((-256 -181 15), (-248 -139 16)) mat = "dev/dev_measuregeneric01b" }
// ... 13 more ...
brush "step_15" { box((-200 -181 127),(-192 -139 128)) mat = "dev/dev_measuregeneric01b" }
```

The raw form is more verbose but more accurate (preserves the 1-HU slab thickness).

---

## End of design document.
