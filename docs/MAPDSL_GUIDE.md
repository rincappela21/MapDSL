# MapDSL — Complete Reference & Usage Guide

**Version:** Phase 5 (all features implemented except physics simulation)
**Target:** Source engine (HL2:DM, Source SDK 2013)

---

## Table of Contents

1. [Quick Start](#1-quick-start)
2. [Language Syntax](#2-language-syntax)
3. [Brush Helpers](#3-brush-helpers)
4. [Entity Shortcuts](#4-entity-shortcuts)
5. [CSG Operations](#5-csg-operations)
6. [Scatter System](#6-scatter-system)
7. [Displacements](#7-displacements)
8. [Face References & Place-On](#8-face-references--place-on)
9. [Prefab & Include System](#9-prefab--include-system)
10. [Preset System](#10-preset-system)
11. [Lighting & Environment](#11-lighting--environment)
12. [Auto-Skybox & Spawn Validation](#12-auto-skybox--spawn-validation)
13. [Texture Alignment](#13-texture-alignment)
14. [Variables & Arithmetic](#14-variables--arithmetic)
15. [Visgroups, Camera, Cordon](#15-visgroups-camera-cordon)
16. [Error Handling](#16-error-handling)
17. [Preview Rendering](#17-preview-rendering)
18. [CLI Reference](#18-cli-reference)
19. [Known Limitations](#19-known-limitations)
20. [Valid Material & Model Names](#20-valid-material--model-names)
21. [Reachability Validation](#21-reachability-validation)

---

## 1. Quick Start

A minimal map:

```
grid = 16
sky = sky_day01_01
skybox = auto

brush "floor" {
    box((-256 -256 0), (256 256 8))
    mat = "concrete/concretefloor023a"
}

player_spawn at (0 0 16) angles (0 90 0)
light_environment "sun" at (0 0 512) angles (0 135 0) pitch -45 color #FFE0C0 brightness 800 ambient_color #7D7264 ambient_brightness 400

camera at (-384 -384 200) look (0 0 64)
```

Compile: `python3 mapdsl.py compile map.vmdsl -o map.vmf`
Preview: `python3 mapdsl.py preview map.vmf -o map.png`

---

## 2. Language Syntax

### Header

```
grid = 16                    # Hammer grid size (HU)
sky = sky_day01_01           # Skybox texture name
skybox = auto                 # Auto-generate 6 skybox walls
skybox_margin = 384           # Gap between map and skybox (default 512)
seed = 1337                  # Global RNG seed for scatter reproducibility
```

### Comments

```
// Line comments only
```

### Coordinates

```
origin = (128 64 32)          # Parenthesized triple
origin = 128 64 32            # Bare triple (also accepted)
```

### Variables

```
let width = 128
let height = 64
let mat = "concrete/concretefloor023a"

brush "wall" {
    box((0 0 0), ($width $height 128))
    mat = $mat
}
```

### Arithmetic

```
box(($width / 2 0 0), ($width * 2 $height / 4 128))
```

Supported operators: `+`, `-`, `*`, `/`

---

## 3. Brush Helpers

### Shape Generators (inside `brush { }` blocks)

| Helper | Syntax | Returns |
|--------|--------|---------|
| `box` | `box((min), (max))` | 6 sides |
| `cube` | `cube((center), size)` | 6 sides |
| `wedge` | `wedge((min), (max), direction)` | 5 sides |
| `frustum` | `frustum((min), (max), top_scale, "axis")` | 6 sides (tapered box) |
| `cylinder` | `cylinder((center), radius, height, segments, "axis")` | N+2 sides |
| `polyhedron` | `polyhedron([(p1), (p2), ...])` | Convex hull sides |
| `extrude` | `extrude([(x y), ...], "z", distance)` | Extruded sides |

### Multi-Brush Helpers (top-level)

| Helper | Syntax | Returns |
|--------|--------|---------|
| `stairs` | `stairs(width, height, count, "dir")` | N brushes |
| `hollow` | `hollow((min), (max), thickness)` | 6 wall brushes |
| `arch` | `arch(radius, width, height, segments, start, end, origin=(x y z))` | N wedge brushes |
| `revolve` | `revolve([(profile)], "axis", segments)` | N segment brushes |

Any multi-brush helper accepts `as <name>` and a trailing attribute block.
This is how a generated ring or staircase becomes `func_detail`:

```
revolve([(288 0 -64) (352 0 -64) (352 0 16) (288 0 16)], "z", 32)
    { func = detail }

stairs(128, 128, 8, "n") as steps { func = detail; grid = structure }
```

`func` and `grid` are applied to every brush the helper returns; other
attributes are compile errors. Plain calls, without the block, emit world
brushes exactly as before. `arch` rings are centred on z=0, so pass
`origin=(x y z)` to place a coping or cornice ring at height without rotating it.

### Brush Transforms (top-level, take `ref("name")`)

| Helper | Syntax | Effect |
|--------|--------|--------|
| `mirror` | `mirror(ref("wall"), "y", 0)` | Mirror across axis at offset |
| `translate` | `translate(ref("wall"), dx, dy, dz)` | Move brush |
| `rotate` | `rotate(ref("wall"), "z", 45)` | Rotate around axis |
| `scale` | `scale(ref("wall"), 2.0)` | Scale uniformly |
| `array` | `array(ref("wall"), count, dx, dy, dz)` | Repeat N times |

### More Shape Helpers

Registered helpers that do not fit the tables above. The material is the last
positional argument unless noted.

| Helper | Syntax | Effect |
|--------|--------|--------|
| `prism` | `prism([(p1) (p2) ...], height, "axis")` | Extrude a 2D profile (the generic extrusion core) |
| `extrude` | `extrude([(x y) ...], "z", distance)` | Extrude 2D pairs along a direction |
| `shear` | `shear(ref("b"), sxy, sxz, syx, syz, szx, szy)` | Shear a brush along all six plane pairs |
| `chamfer` | `chamfer((min) (max), "top+north", amount[, mat][, angle=30])` | Cut one or more box edges |
| `bevel` | `bevel((min) (max), "top", amount)` | Single-edge cut on a box |
| `bevel_brush` | `bevel_brush(ref("b"), "top", amount)` | Same, on an existing brush |
| `clip` | `clip(ref("b"), (point), (normal), "negative")` | Slice a brush along a plane |
| `angled_wall` | `angled_wall((center), (dims), angle, "z")` | Rotated box |

`prism` also accepts `angle=`, `shear=` and `origin=`. `chamfer` also accepts a
brush reference plus an explicit cut plane:
`chamfer(ref("wall"), (128 448 64), (0.707 0.707 0))`, where
`keep = "negative" | "positive"` selects which side survives.

### Brush Attributes

```
brush "wall1" {
    box((0 0 0), (256 16 128))
    mat = "brick/brickwall053a"     # Default material for all faces
    align = fit                      # Texture alignment: fit
    func = detail                    # Wrap in func_detail
    grid = structure                 # Per-brush grid override
    comment = "Load-bearing wall"    # Entity comment (survives Hammer)

    face +z { mat = "concrete/concretefloor023a" }  # Per-face override
    face +x { mat = "brick/brickwall053a" }
}
```

Face selectors: `+x`, `-x`, `+y`, `-y`, `+z`, `-z`, `top`, `bottom`, `north`, `south`, `east`, `west`

---

## 4. Entity Shortcuts

Terse top-level statements that expand to full entity declarations:

```
player_spawn at (0 0 16) angles (0 90 0)

light "main" at (0 0 200) color #FFFFFF brightness 200

light_spot "spot1" at (64 0 200) angles (-45 0 0) cone 45 color #FFAA00 brightness 100

light_environment "sun" at (0 0 256) angles (0 135 0) pitch -45
    color #FFE0C0 brightness 800
    ambient_color #7D7264 ambient_brightness 400

prop "barrel" model "models/props_c17/oildrum001.mdl" at (0 0 16) angles (0 45 0) scale 1.0

cubemap "room_cm" at (0 0 64) sides = [wall_n.top, floor.top] size = 0

ladder { brush { box((-8 -8 0), (8 8 128)) mat = "tools/toolsinvisibleladder" } }

trigger_multiple "door_trig" {
    bounds = box((-48 480 8), (48 512 176))
    wait = 1
    output OnStartTouch -> door1 Toggle()
}

skybox "sky_day01_01"
```

### Full Entity Form

```
entity "door1" func_door {
    spawnflags = StartsOpen | Toggle
    speed = 100
    movedir = "0 1 0"
    origin = (0 508 80)
    brush {
        box((-56 500 8), (56 508 152))
        mat = "wood/wooddoor001a"
    }
    output OnOpen -> light1 TurnOn()
}
```

### Spawnflag Names

| Class | Flags |
|-------|-------|
| func_door | StartsOpen(1), NonSolidToPlayer(4), PassesBlockBullets(8), Toggle(32), NonSolid(64), UseOpens(256), DoorSilent(1024) |
| func_button | DontMove(1), Toggle(32), TouchActivates(64), DamageActivates(128), UseActivates(256) |
| trigger_multiple | Clients(1), NPCs(16), Pushables(32), PhysicsObjects(64), Everything(2048) |
| func_breakable | OnlyBreakOnTrigger(1), Touch(2), Pressure(4), BreakOnSpawn(8) |
| light/light_spot | InitiallyDark(1) |

---

### Editor Organization: `group` and `hidden`

```
group "architecture" {
    brush "wall" { box((0 0 0), (512 16 256)) }
    entity "door1" func_door { origin = 256 8 0 }
}

hidden {
    brush "blockout" { box((0 0 0), (64 64 64)) }
}
```

`group` tags every child brush/entity with one Hammer group (the group block is
emitted once with a numeric id, and members carry `groupid`). `hidden` marks
children as hidden in the editor (`"visgroupshown" "0"`). Both blocks nest; the
innermost group name wins and hidden is sticky. The attributes
`hidden = true` / `hidden = false` also work inside a brush or entity block.

---

## 5. CSG Operations

CSG operations take brush references via `ref("name")` and are top-level statements:

```
brush "wall" { box((-128 -8 0), (128 8 128)) mat = "brick/brickwall053a" }
brush "cutter" { box((-32 -16 8), (32 16 128)) mat = "tools/toolsnodraw" }

subtract(ref("wall"), ref("cutter"))   # Carve a hole — produces 3 brushes
```

| Operation | Syntax | Result |
|-----------|--------|--------|
| `subtract(A, B)` | Remove B's volume from A | Multiple convex brushes (A minus B) |
| `intersect(A, B)` | Keep overlapping volume | 1 brush (A ∩ B) |
| `hull(A, B)` | Convex envelope | 1 brush containing both |
| `union(A, B)` | Passthrough | Both brushes, verbatim (VBSP resolves the overlap) |

**Input brushes are consumed** — the original `wall` and `cutter` are NOT emitted. Only the CSG result brushes appear in the VMF.

---

## 6. Scatter System

Scatter props across a surface with weighted random selection:

```
scatter "debris" {
    surface = floor1.top              # Face reference
    density = 0.25                     # 25% coverage (0..1 or N%)
    cell = 64                          # Grid cell size in HU
    seed = 42                          # Reproducible randomness
    offset = 4                         # HU above surface

    item "models/props_wasteland/rockgranite03c.mdl" {
        weight = 40
        scale = 0.8 to 1.2
        yaw = 0 to 360
    }
    item "models/props_foliage/shrub_01a.mdl" {
        weight = 60
        scale = 0.5 to 1.0
        yaw = 0 to 360
    }

    exclude slope > 45                 # Don't place on steep faces
    exclude height < 4                 # Don't place below Z=4
    exclude volume "building"          # Don't place inside named brush AABB

    align to normal tilt 10            # Align to surface ±10° tilt
}
```

Each scatter block creates a Hammer visgroup named `<scatter_name>_scatter`.

---

## 7. Displacements

Terrain height-mapped surfaces:

```
displacement "terrain" {
    base = box((-256 -256 0), (256 256 8))    # 3D base brush (must have volume)
    face = top                                  # Which face becomes displacement
    power = 3                                   # 2, 3, or 4 (default 3 = 9×9 grid)
    mat = "nature/grassfloor001a"

    paint at (0 0 0) radius 192 height 64 falloff smooth
    paint at (-128 128 0) radius 96 height -32 falloff linear
}
```

Falloff modes: `smooth` (cosine), `linear`, `constant`, `quadratic`

The base brush must be a real 3D solid (non-zero volume) and must be a world
brush — a displacement on a brush entity's solid is an error. The `face`
selector picks which face becomes the displacement surface; it must be a
quadrilateral. If `face` is omitted the base must expose exactly one `+Z`
quad, otherwise the compiler asks for an explicit selector.

A face wider than `129 × lightmapscale` HU has no valid lightmap and VBSP
aborts with `surface is too big to have a lightmap`. Large terrain brushes
need a coarser texel size; 3216 HU at the default 16 is 201 texels, so use
`lightmapscale = 32` (101 texels), or split the base into smaller brushes.

`face` accepts an axis alias (`top`, `-x`, …), a face index, or a direction
for a face no alias can name — a 2:1 terrain slope is the common case:

```
displacement "slope" {
    base = prism([(0 0) (128 0) (128 64) (0 96)] 32 "z")
    face = normal(0.242536 0.970143 0)   # outward normal of the slanted face
    power = 2
    paint at (118 76 16) radius 48 height 24 falloff smooth
}
```

The grid is laid out in the face's own frame (its real corners, its own
in-plane axes), so painting and the emitted `startposition` land on the
surface instead of on a world-axis projection of it. Two keys address that
frame explicitly — both are written by `vmf_to_mapdsl` so a converted map
reproduces the source grids exactly:

* `startposition = (x y z)` — the corner the grid's `row0`/column 0 starts
  from (otherwise derived from the face).
* `normal = (x y z)` — the flat normal written into `normals` when no
  `normals` block is given (otherwise the face's own normal is used; the
  legacy axis snap only applies when the base's half-spaces are unknown).

Every dispinfo grid can also be written out vertex by vertex (row count is
`2^power + 1`, triangle tags are `2^power` rows of `2 * 2^power` tags):

```
displacement "terrain_grids" {
    base = box((-64 -64 -16), (64 64 0))
    face = top
    power = 2                      # 5×5 vertex grid
    subdiv = false                 # Source subdivides at compile time
    flags = 0                      # 2 = no physics, 4 = no hull, 8 = no ray
    distances {
        row0 = 0 0 0 0 0
        row1 = 0 16 32 16 0
        row2 = 0 32 64 32 0
        row3 = 0 16 32 16 0
        row4 = 0 0 0 0 0
    }
    allowed_verts { "0" "-1 -1 -1 -1 -1 -1 -1 -1 -1 -1" }
}
```

Omitted grids are generated: `distances`/`alphas` from `paint`, `offsets` as
zeros, `offset_normals` from the face normal, `triangle_tags` as `9` (flat &
walkable) and `allowed_verts` as `"allowed_count" "0"`. Rows whose length does
not match `power` produce a `displacement_grid_size` warning.

---

## 8. Face References & Place-On

### Face References

| Form | Example | Meaning |
|------|---------|---------|
| Axis-alias | `wall1.top` | Face closest to +Z |
| Signed axis | `wall1.+x` | Face closest to +X |
| Compass | `wall1.north` | Face closest to +Y |
| Index | `wall1.face[2]` | 3rd face (0-indexed) |
| Normal | `wall1.face(normal 0 0 1)` | Face with normal closest to (0,0,1) |
| Helper-alias | `stairs1.treads` | All tread faces of stairs |

### Place-On Statement (inside entity blocks)

```
entity "sconce" prop_static {
    place on wall_n.south at uv(0.5 0.5)    # Center of face
    align to normal                          # Rotate to match face normal
    offset 2                                 # 2 HU off the surface
    model = "models/props_c17/lampshade004.mdl"
}

entity "tree" prop_static {
    place on terrain.top at world(128 96 0)  # World coords on displacement
    align to normal tilt 15
    model = "models/props_foliage/shrub_01a.mdl"
}
```

Placement forms: `uv(u v)`, `world(x y z)`, `bary(c1 c2 c3)`

For displacements, `world(x y z)` follows the sculpted height field via bilinear interpolation.

### Cubemap with Face References

```
cubemap "room_cm" at (0 0 64) sides = [wall_n.south, wall_s.north, floor.top, ceiling.bottom] size = 0
```

The `sides` list resolves to integer `side_id` values in the emitted VMF.

---

## 9. Prefab & Include System

### Including Files

```
include "prefabs/staircase.vmdsl"              # relative to THIS file
include "prefabs/doorway.vmdsl" as door        # namespaced
include "/shared/rails.vmdsl"                  # relative to the project root
include "${MAPDSL_LIB}/trim.vmdsl"            # environment variable
```

`as <ns>` prefixes every declaration in the included file with `<ns>.`, so a
prefab named `doorway` is instantiated as `instance "door.doorway" at ...`.
Two un-namespaced includes that define the same prefab name is a
`name_collision` error. Circular includes are rejected with `circular_include`
and the full chain.

### Defining Prefabs

```
prefab "pillar" {
    params {
        height = 128
        radius = 16
    }
    brush "body" {
        cylinder((0 0 0), 24, 192, 8, "z", "stone/stonewall051a")
    }
    brush "cap" {
        box((-32 -32 192), (32 32 208))
        mat = "stone/stonewall051a"
    }
}
```

### Instantiating Prefabs

```
instance "pillar" at (-200 -200 0) { params { height = 192 } }
instance "pillar" at (200 200 0) { }
```

Each instance expands the prefab's body with the merged parameters bound, so
an override changes the geometry exactly where the body uses it:

```
prefab "staircase" {
    params { height = 128, width = 64, steps = 8 }
    brush "rail_left"  { box((-$width / 2 -8 0), (-$width / 2 + 8 0 $height)) }
    brush "rail_right" { box(( $width / 2 -8 0), ( $width / 2 + 8 0 $height)) }
}

instance "staircase" at (256 0 0) { params { width = 96, height = 192 } }
```

`$param` supports the bare arithmetic forms of §4.16 — `-$width / 2`,
`$height / $steps`, `$w * 2 + 4` — plus a bare `$param` as a helper argument.
Parameters are scoped to the prefab body: they shadow (and do not overwrite) a
same-named `let` in the including file.

Prefab bodies currently accept `brush` and `entity` blocks.

---

## 10. Preset System

Reusable scatter configurations:

```
preset "forest" {
    density = 0.6
    cell = 48
    seed = 42
    offset = 4
    item "models/props_wasteland/rockgranite03c.mdl" {
        weight = 60
        scale = 0.5 to 1.0
        yaw = 0 to 360
    }
    item "models/props_foliage/shrub_01a.mdl" {
        weight = 40
        scale = 0.8 to 1.2
        yaw = 0 to 360
    }
}

scatter "forest_a" using "forest" on terrain1.top { }
scatter "forest_b" using "forest" on terrain2.top { seed = 7 }
```

---

## 11. Lighting & Environment

```
light_environment "sun" at (0 0 512)
    angles (0 135 0) pitch -45
    color #FFE0C0 brightness 800
    ambient_color #7D7264 ambient_brightness 400

light "interior" at (0 0 200) color #FFFFFF brightness 200

light_spot "spotlight" at (64 0 200)
    angles (-45 0 0) cone 45
    color #FFAA00 brightness 100
```

Colors: `#RRGGBB`, `(R G B)`, or bare `R G B` (0-255).

Angles format: `pitch yaw roll` (degrees). Pitch=-45 means sun 45° above horizon.

**Leave static lights unnamed.** A `light`/`light_spot` with a `targetname`
becomes switchable and gets its own VRAD lightmap style; a face can hold only
four styles. Only name lights that an entity output actually switches, and
give lights that switch together the same name. The compiler warns about a
named light that nothing targets (`named_static_light`).

```
light at (0 0 200) color #FFFFFF brightness 200          // static: no name
light "yard" at (0 0 256) color #FFCC88 brightness 300   // switched by output
```

---

## 11a. Reading the Source Compile Log

A clean MapDSL build should show these, in order:

| Log line | What it means | Action |
|---|---|---|
| `N brushes and M brushsides` | VBSP's side count | Compare against the compiler's `S brush sides`; a large gap means geometry is being split. |
| `duplicate plane` | One brush has two sides on the same plane | Must be absent. The compiler now rejects its own output if this appears. |
| `Merged N detail faces` | VBSP collapsed func_detail | Normal; the count grows as more detail brushes meet. |
| `Bad surface extents` | A face exceeds 129 lightmap texels | Raise `lightmapscale` or split the brush; VBSP will not write a BSP. |
| `N lights, M styled` | Named/switchable lights and their styles | `styled` should be 0 unless the map has real switchable lights. |
| `Too many light styles on a face` | More than 4 styles reach one face | Remove targetnames or share one name; those faces lose lighting. |
| `portalclusters` / `numportals` | Vis complexity | Lower is better; compare before/after rather than chasing a target. |
| `PortalFlow ... (N)` and `N seconds elapsed` | Actual vis solve time | Record it; this is the number users feel. |

Always rebuild from `.vmdsl` first. A VMF left over from an older helper
version will produce warnings that the current source does not, and hid
exactly that on Crownspire (see `history/PRACTICAL_AUDIT.md`).

---

## 12. Auto-Skybox & Spawn Validation

### Auto-Skybox

```
skybox = auto                # Generates 6 tools/toolsskybox walls around AABB
skybox_margin = 384          # Gap (default 512 HU)
```

The skybox wraps ALL brush geometry + entity origins. No leaks.

### Spawn Validation

The compiler checks every `info_player_start` against world brushes. If a spawn is inside a brush, it emits a `spawn_inside_brush` warning.

### Leak Check

`check --leak` mirrors VBSP's leak test before you compile: it floods the void
around the world brushes and reports a leak if the void reaches an entity (or,
in a map with no entities, the interior).

```
python run.py check mymap.vmdsl --leak
```

- Only world brushes seal. `func_detail` is ignored, exactly as VBSP does.
- The report includes a coarse path from outside to the leak, so it points at
  a wall gap instead of just saying "leaked".
- `skybox = auto` seals the map at compile time, so the check notes it and skips.
- The grid is adaptive (16 HU minimum, bounded to a few million cells), so it
  is a fast pre-compile check, not a replacement for VBSP.

### Vis/Detail Analysis

`check --vis` reports the structural/detail split and lists world brushes that
are fully enclosed by other brushes:

```
python run.py check mymap.vmdsl --vis
```

An enclosed brush cannot be sealing the map, so marking it `func = detail` is
safe and stops it from splitting visleaves. This is the actionable part of vis
optimisation; an actual visleaf count would require building the BSP.

---

## 13. Texture Alignment

```
brush "wall" {
    box((0 0 0), (256 16 128))
    mat = "brick/brickwall053a"
    align = fit              # Scale texture to cover face exactly once
}
```

`align = fit` computes UV scale = face_dimension / texture_pixels (assumed 512×512). The texture covers the face corner-to-corner.

---

## 14. Variables & Arithmetic

```
let width = 128
let height = 64
let mat = "brick/brickwall053a"

brush "step1" {
    box((0 0 0), ($width $height / 4 128))
    mat = $mat
}
```

Operators in coords and helper args: `$var * N`, `$var / N`, `$var + N`, `$var - N`

---

## 15. Visgroups, Camera, Cordon

### Visgroups

```
visgroup "Architecture" { color = #4080C0 }
visgroup "Details" { color = #C08040 }
```

### Camera (two forms)

```
camera at (-384 -384 200) look (0 0 64)        # Spec form (preferred)

cameras {                                         # Legacy block form
    camera { at = (-384 -384 200) look = (0 0 64) }
}
```

### Cordon (two forms)

```
cordon on box (-768 -768 -64) (768 768 512)    # Spec form

cordon {                                          # Legacy block form
    mins = (-768 -768 -64)
    maxs = (768 768 512)
    active = true
}
```

---

## 16. Error Handling

The compiler collects ALL errors before aborting (doesn't stop on first error):

```
Error: at line 21: Parse error: unknown brush helper: bad_helper
Warning: info_player_start at (0 252 16) is inside a world brush
```

CLI flags:
- `--strict` — promote warnings to errors
- `--no-warn <class>` — suppress a warning class
- `-v` / `--verbose` — show info messages
- `--validate-only` — check without writing .vmf

Exit codes: 0 = success, 1 = errors, 2 = usage error

---

## 17. Preview Rendering

### CLI

```
python3 mapdsl.py preview map.vmf -o map.png --views top,perspective --size 1280
python3 mapdsl.py preview map.vmf --cutaway          # Hide ceiling brushes
```

### Views

| View | Description |
|------|-------------|
| `top` | Orthographic top-down |
| `perspective` | 3/4 angle (default) |
| `north` | Looking from +Y |
| `east` | Looking from +X |
| `iso` | Isometric |
| `camera` | Use VMF's editor camera |
| `camera:N` | Use Nth editor camera |

### DSL Block

```
preview {
    views = [top, perspective]
    resolution = 1280
}
```

### Features

- Per-pixel Z-buffer (proper hidden surface removal)
- Flat shading with directional light
- Material-category tinting (concrete=tan, brick=red, metal=blue-gray, etc.)
- Displacement tessellation (height-mapped terrain renders with hills/valleys)
- Stuck-light detection (red tint)
- Sun-direction arrow (yellow)
- Prop markers (colored squares at prop_static origins)
- Scatter visgroup colors

---

## 18. CLI Reference

```
python run.py compile input.vmdsl [-o output.vmf] [--fgd base.fgd]
python run.py check input.vmdsl [--assets asset_db.json] [--fgd base.fgd] [--leak] [--vis]
python run.py preview input.vmf [-o output.png] [--size N] [--views ...] [--cutaway]
python run.py vmf_to_mapdsl input.vmf -o output.vmdsl [--fgd base.fgd]
```

After `pip install -e .` the same commands are available as `mapdsl ...`
and `vmf-to-mapdsl ...`, or as `python -m mapdsl ...` /
`python -m mapdsl.reverse.converter ...` without installing.

Global flags: `--strict`, `--no-warn <class>`, `-v`, `--validate-only`, `--fgd <file>`

### FGD-driven entity validation

`--fgd` points at a Hammer FGD (`base.fgd`, a mod's game FGD, ...). With it:

- `spawnflags = StartsOpen | Toggle` resolves using **that class's** bit values
  from the FGD, including gaps (`1`, `4`, `8`, `32`, `64` for `func_door`).
  Without `--fgd` the built-in common-flag table is used.
- A classname the FGD does not declare produces an `unknown_entity` **warning**
  (the compile still succeeds — a partial FGD must not block a build).
- A keyvalue the class does not declare produces an `unknown_keyvalue` warning.
- `vmf_to_mapdsl --fgd` writes spawnflags back as **names**
  (`spawnflags = StartsOpen | Toggle`) instead of a bare bitmask. Bits the FGD
  does not describe stay numeric, e.g. `spawnflags = StartsOpen | 4`.

Only the parts of the FGD format that carry entity metadata are modelled
(classes, `base(...)`, keyvalues, spawnflag lists, `input`/`output`); rendering
helpers such as `iconsprite`, `studio` and `choices` are skipped.

---

## 19. Known Limitations

- **CSG subtract**: Produces correct convex pieces but may create sliver brushes on edge cases
- **`intersect`**: Works but returns a single brush (no multi-piece support)
- **`union`**: Works — emits both brushes verbatim. (It used to emit nothing; fixed in Phase 4. See §5.)
- **Displacement**: per-vertex grids (`normals`, `distances`, `offsets`, `offset_normals`, `alphas`, `triangle_tags`, `allowed_verts`) can be authored directly; omitted ones are auto-generated. Invalid bases (brush-entity, zero volume, non-quad face, `power` outside 2–4) are rejected at parse time.
- **Prefabs**: `instance` re-parses the prefab body with its params bound, so overrides reshape the geometry wherever the body uses `$param` (arithmetic included). Bodies support `brush`/`entity`; `output` connections inside a body and `param_type_mismatch` checks are not implemented.
- **Poisson disk sampling**: Not implemented (use `uniform` or `stratified`)
- **FGD parsing**: Implemented for entity metadata (`--fgd`): classnames, keyvalues, spawnflag bit values and I/O signatures. Rendering helpers (`iconsprite`, `studio`, `choices`) are skipped; FGD-driven *asset* validation is not wired up.
- **`align`/`scale`**: `align = world|face|fit`, `scale = N` and `lock = true|false` work at brush level; `align` and `scale` also work per-face. `align = fit` assumes 512×512 textures, justify (`L/R/T/B/C`) and `rotate_texture` are not parsed.
- **Texture lock scope**: only faces with an explicit `uaxis`/`vaxis` have their UV axes carried through `rotate`/`mirror`/`scale`; default-axis faces keep their projection.
- **`@key = value` annotations**: Not parsed
- **Comment preservation**: `//` comments are stripped by lexer
- **Physics simulation (§17)**: Intentionally deferred
- **MDL model rendering**: Props show as colored squares in preview
- **Smooth shading**: Not implemented (flat shading only)
- **Shadows**: Not implemented
- **Sound/particle validation**: Not implemented

---

## 20. Valid Material & Model Names

### Common Materials (confirmed in HL2 VPK)

| Category | Examples |
|----------|----------|
| Concrete | `concrete/concretefloor023a`, `concrete/concretewall001a`, `concrete/concretewall015a` |
| Brick | `brick/brickwall053a`, `brick/brickwall031b` |
| Stone | `stone/stonewall051a`, `stone/marblefloor001b` |
| Metal | `metal/metalwall045a`, `metal/metalwall048a`, `metal/metalgrate001a` |
| Wood | `wood/woodwall020a`, `wood/wooddoor001a`, `wood/woodstair002b` |
| Tile | `tile/tilefloor005a`, `tile/tilefloor001a` |
| Nature | `nature/grassfloor001a`, `nature/dirtfloor001a` |
| Plaster | `plaster/plasterwall035c`, `plaster/plasterceiling002b` |

### Tool Textures

| Material | Purpose |
|----------|---------|
| `tools/toolsnodraw` | Invisible face (default for unseen sides) |
| `tools/toolsskybox` | Skybox surface |
| `tools/toolstrigger` | Trigger volume (mandatory for trigger_*) |
| `tools/toolsclip` | Player clip |
| `tools/toolsplayerclip` | Player-only clip |
| `tools/toolsnpcclip` | NPC clip |
| `tools/toolsskip` | Skip face |
| `tools/toolshint` | Hint brush |
| `tools/toolsinvisibleladder` | Invisible ladder |
| `tools/toolsblockbullets` | Bullet clip |

### Valid prop_static Models

**IMPORTANT**: Not all models can be `prop_static`. Models flagged as physics-only will be deleted by VBSP. Use these confirmed prop_static-compatible models:

| Category | Model Path |
|----------|-----------|
| Rocks | `models/props_wasteland/rockgranite01a.mdl` |
| | `models/props_wasteland/rockgranite02b.mdl` |
| | `models/props_wasteland/rockgranite02c.mdl` |
| | `models/props_wasteland/rockgranite03c.mdl` |
| Foliage | `models/props_foliage/shrub_01a.mdl` |
| Lamps | `models/props_c17/lampshade004.mdl` |

**Avoid** these as prop_static (they require prop_physics):
- `models/props_c17/oildrum001.mdl`
- `models/props_junk/wood_crate001a.mdl`
- `models/props_junk/wood_pallet001a.mdl`
- `models/props_c17/lamp001a.mdl`

---

## Design Tips

1. **Always use `skybox = auto`** — prevents leaks
2. **Place spawns on open ground** — the compiler warns if stuck
3. **Use `func = detail`** on non-structural brushes to reduce visleaf splits.
   Keep floors, walls that seal the play space, and anything a player stands on
   structural; mark terraces, trim, pipes, glass, catwalks and floating decor
   detail. Multi-brush helpers use the trailing block shown in §3. On
   Crownspire this took vvis from 47 s / 2564 portals to 1 s / 664 portals.
4. **Name brushes** that you want to reference via `ref("name")` or face-refs
5. **Use `seed = N`** in the header for reproducible scatter across compiles
6. **Keep grid power-of-two** (1, 2, 4, 8, 16, 32, 64, 128, 256)
7. **Test with preview** before opening in Hammer — catch geometry issues early
8. **Use presets** for repeated scatter configs (saves tokens and ensures consistency)
9. **Use prefabs** for repeated geometry (pillars, crates, doorway frames)
10. **Check prop_static compatibility** — physics-only models will be silently deleted
11. **Use `reach_point`** to validate playability — mark key locations the player should reach
12. **Check entity outputs** — the compiler warns if an output targets a nonexistent entity

---

## 21. Reachability Validation

### Reach Points

Mark points the player should be able to reach from any `info_player_start`:

```
reach_point "courtyard_center" at (-512 0 16)
reach_point "walkway_top" at (-128 320 88)
reach_point "control_room" at (824 576 80)
```

The reachability validator traces paths from each spawn to each reach_point using
a voxel-based BFS with Source engine movement constraints:
- **Step up**: ≤18 HU (walk up stairs without jumping)
- **Jump up**: ≤62 HU (crouch jump)
- **Gap jump**: ≤150 HU horizontal (sprint jump)
- **Crouch height**: 54 HU minimum headroom
- **Fall damage**: warns on drops >200 HU

If no plausible path exists, a warning is emitted:
```
[warning] reach_point_unreachable: reach_point "control_room" at (824 576 80)
is not reachable from any info_player_start — no plausible path exists
(check for walls blocking the path, ledges too high to jump, gaps too wide
to cross, or holes too small to walk through)
```

**Z coordinate tip**: Set Z a few HU ABOVE the floor surface (not on it)
so the voxel cell isn't inside the solid floor. Use `floor_z + 8` or `floor_z + 16`.

### Output Validation

Entity outputs that target nonexistent entities produce a warning:

```
// This produces a warning:
trigger_multiple "trig" {
    bounds = box((0 0 0) (64 64 128))
    output OnStartTouch -> nonexistent_door Toggle()
}

// Warning: entity "trig" output "OnStartTouch -> nonexistent_door.Toggle()"
// targets nonexistent entity "nonexistent_door"
```

Fix by ensuring the target entity exists:
```
entity "my_door" func_door { ... }
trigger_multiple "trig" {
    output OnStartTouch -> my_door Toggle()
}
```
