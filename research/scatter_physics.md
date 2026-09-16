# Hammer++ Scatter, Physics, Multi-Grid & Surface Referencing — Research Notes

**Task ID:** RESEARCH-SCATTER-PHYSICS
**Agent:** research-scatter-physics
**Date:** 2026-08-21
**Target DSL:** MapDSL v2 (the DSL specified in `design_document_v2.md`)

This document compiles findings from primary sources on four related topics that the
MapDSL design document v2 currently does not cover:

1. **Hammer++ Scatter tool** — the *Sprinkle Tool* in Hammer++/CS:GO Hammer.
2. **Hammer++ Physics simulation** — the *Physics Tool* and *Move Objects* tool.
3. **Multi-grid systems** — Hammer++ *Microgrid* + concept design for named sub-grids.
4. **Face/surface referencing** — how VMF identifies faces by `side.id` and how
   `env_cubemap` / `info_overlay` use them.
5. **Surface placement** — UV / barycentric / normal-aligned placement on faces and
   displacements.

For each topic, section §6 proposes concrete MapDSL syntax that is consistent with the
existing v2 grammar (named refs, `face = ...` selector, `paint at ...` displacement
helper, `ref("name")`, etc.).

---

## 1. Hammer++ Scatter Tool

### 1.1 What it is called and where it comes from

Hammer++ inherits the **Sprinkle Tool** from CS:GO Hammer. The Hammer++ features page
describes it as:

> "**Sprinkle Tool** — Quickly place pre-defined presets around the map. Ported from
> CSGO Hammer, with some new additions."

The Valve Developer Community wiki (archived — VDC is now behind an Anubis proof-of-work
bot wall) describes it as:

> "The Sprinkle Tool allows for quick placement of pre-defined entities onto your map.
> This is ideal for painting foliage, rocks, litter, etc, but can be used with any
> entity, like decals or NPCs. Sprinkle Tool requires that you make a custom `.txt`
> script before it can place entities."

So the tool is fundamentally **data-driven**: the user authors a *preset file* in
`<gameinfo>/scripts/hammer/sprinkle/<name>.txt` (a Valve KeyValues-format file),
and the tool then "paints" those presets onto the surface under the cursor.

### 1.2 Preset file format (verbatim from VDC)

```
"Agave Plants"                        // The name that appears in the Sprinkle menu
{
    base                              // Base KVs applied to every entity
    {
        "classname" "prop_static"
        "grid"     "64 64"            // Default grid size for this type; overridable in UI
    }
    10                                // Chance weight of this case
    {
        "model" "models/props/de_dust/hr_dust/foliage/agave_plant_01.mdl"
        // Any entity KV can be added: "skin", "rendercolor", "uniformscale", "fademaxdist"...
    }
    10
    {
        "model"       "models/props/de_dust/hr_dust/foliage/agave_plant_02.mdl"
        "rendercolor" "13 204 75"
    }
    10
    {
        "model" "models/props/de_dust/hr_dust/foliage/agave_plant_03.mdl"
        "rendercolor" "13 204 75"
    }
    10                                // 4 cases × weight 10 → each has 1/4 probability
    {
        "model"        "models/props/de_dust/hr_dust/foliage/agave_plant_04.mdl"
        "uniformscale" "1.3"
    }
}
```

**Key observations:**

| Element | Purpose |
|---|---|
| Top-level name (`"Agave Plants"`) | Identifies the preset in the Sprinkle menu. |
| `base { ... }` block | Keyvalues applied to **every** emitted entity (e.g. `classname`, `grid`). |
| `<int> { ... }` case blocks | A weighted variant. Integer weight determines relative probability of this case. |
| Any KV inside a case | Per-variant overrides (`model`, `skin`, `rendercolor`, `uniformscale`, `fademaxdist`, ...). |

**Probability model:** Each case carries an integer *weight*. Probability of a case is
`weight_i / Σ(weights)`. The VDC page confirms: "Since there's 4 cases with the same
chance, each case has a 1/4 chance of being placed."

**Both models AND point entities work** — the tool emits whatever `classname` the `base`
block declares. `prop_static`, `prop_dynamic`, `prop_physics`, `info_overlay`, even NPC
classnames have been reported. So **scatter is not prop-only**; it can scatter any
entity type.

### 1.3 Tool parameters (from VDC Sprinkle wiki)

| Parameter | Range / type | Behaviour |
|---|---|---|
| **Mode** | `Additive` / `Subtractive` / `Replace` / `Overwrite` | Additive adds new entities inside the brush radius. Subtractive erases existing entities inside the radius. Replace = Additive + Subtractive. Overwrite only modifies already-existing sprinkle-created entities. **Note**: tool only affects entities it itself created; it will not touch entities placed by hand. |
| **Density** | 0%–100% | Per-grid-cell probability that an entity is placed. 100% means every grid cell inside the brush gets one. |
| **Random X / Y / Z** | float (max offset) | After placing at the snapped grid point, jitter the entity by a random distance ≤ N on each axis. (Hammer++ only.) Called "Grid Offset" internally. |
| **Item Offset (Z)** | float | Uniformly raises (or lowers) every placement. Useful when the prop has empty space at its base. (Hammer++ only.) |
| **Grid Size** | int (hammer units) | How close together entities can be placed. Defaults to the preset's `grid` value; can be overridden by unticking "Use Grid Size from Definition". Pressing "Use Grid" reads Hammer's current snap-grid size. |
| **Random Yaw** | bool | Randomly rotates each entity on the Z axis (yaw) only. Used to break visual repetition. |
| **Radius** | int | Brush radius (set by holding right-click + moving mouse). |

**Hotkeys (Hammer++ / CS:GO):** `Ctrl+Alt+S` opens the Entity Sprinkle dialog.
Left-click + drag = paint. Right-click + drag = change radius. `Ctrl` + left-click =
temporary Subtractive (eraser).

### 1.4 Surface interaction

The VDC page does not explicitly enumerate which surface types are scatter-able, but the
tool works by clicking in the 3D viewport — it ray-casts from the cursor into the world
and places the entity at the hit point on whatever surface is under the cursor. In
practice this means **brush faces** (any side of any `solid`) and **displacement faces**
both work, as well as **the surfaces of models** if a prop is clicked. The entity's
`origin` is set to the hit point. There is **no automatic normal-alignment** of the
placed entity — only `Random Yaw` rotation is applied. The tool does NOT automatically
snap the pitch/roll of the entity to the face normal.

For terrain-following: the VDC page mentions `Item Offset (Z)` "follows the terrain,
uniformly raises or lowers the placement" — implying the tool **does** sample the
surface height at the placement XY (so sprinkling on a sloped displacement keeps the prop
on the surface), but does not tilt the prop to match the slope.

### 1.5 Storage of scattered objects

Scattered entities become **ordinary individual entities** in the VMF — there is no
"scatter group" wrapper. They are full `entity { "classname" "prop_static" "origin" "..."
"angles" "..." ... }` blocks. The only bookkeeping the tool performs is to remember
"this entity was created by Sprinkle" so that the `Subtractive`/`Overwrite` modes can
target only sprinkle-created entities and leave hand-placed ones alone. This metadata
is stored in the entity's `editor` block (likely as a `comment` or visgroup assignment),
not in a special VMF construct.

Implication for MapDSL: a `scatter` block must expand at compile time into N
`entity { ... }` blocks (one per placed object) in the `world` or `entity` section of
the VMF, with auto-assigned `targetname`s if naming is requested.

### 1.6 Exclusion / masks

The CSGO/Hammer++ Sprinkle Tool does **not** natively support volume masks or slope
limits. Users work around this by:

* Sprinkling on a specific displacement only (limiting the brush to that surface).
* Sprinkling, then manually deleting in unwanted areas.
* Pre-authoring the displacement with `paint_alpha` to control where foliage "blend"
  textures appear, then sprinkling only on the high-alpha areas.

A DSL can do better — see §6.1.4 for an explicit `mask =` clause.

### 1.7 Hammer++ "new additions" (vs. CS:GO Sprinkle)

The Hammer++ features page says only "with some new additions" without enumerating them.
Reddit and community posts (search `sprinkle_02.json`) suggest the additions are UI
polish: per-axis random offsets, the `Item Offset (Z)` terrain-following toggle, and a
Sprinkle Tool toolbar icon (CS:GO exposed it only via the Tools menu). The **preset file
format itself is unchanged** from CS:GO Hammer — `.txt` KeyValues files in
`scripts/hammer/sprinkle/`.

---

## 2. Hammer++ Physics Simulation

### 2.1 The Physics Tool

From the Hammer++ features page (verbatim):

> "**Physics Tool** — Physically simulate entities, ragdolls or brushes to preserve
> their pose when simulation is finished. Drag, explode or shoot objects with left click,
> middle click and right click respectively."

**How it works (synthesis):**

1. The user selects one or more entities/brushes in the editor.
2. Activates the Physics Tool (toolbar button).
3. The tool runs an in-editor **rigid-body simulation** using a Havok-equivalent solver
   (the VBSP++ changelog notes that "VPhysics (Havok) dependency was replaced with
   Box3D" for collision-data generation; the in-editor physics tool likely uses the
   same Box3D engine).
4. The user interacts: **left-click = drag** (apply force toward cursor), **middle-click
   = explode** (radial impulse from cursor), **right-click = shoot** (impulse along
   camera forward).
5. When the user stops interacting and the simulation settles, the tool **bakes the
   final position and angles** into the entity's `origin` and `angles` keyvalues. The
   entity remains a regular VMF entity — it is not converted to a different type.

### 2.2 What can be simulated

The features list names three categories explicitly:

| Object kind | Notes |
|---|---|
| **Entities** | Any `prop_physics`, `prop_dynamic`, `prop_ragdoll`, point entities with physics. |
| **Ragdolls** | `prop_ragdoll` entities — the tool preserves the final pose of every bone. |
| **Brushes** | `func_physbox`, `func_breakable_surf`, `func_brush` — Hammer++ simulates the brush as a rigid body using its collision hull. |

**Ropes** are simulated separately by the *Rope Simulation* feature ("Ropes are
accurately displayed in the editor, like they would be seen in-game. Their physics are
also simulated. This can be toggled in the toolbar.").

### 2.3 Physics parameters

The Hammer++ UI does **not** expose explicit mass / friction / bounce / restitution
sliders in the Physics Tool itself — those properties come from:

* **For props**: the model's `.phy` collision mesh file and the `$surfaceprop` declared
  in the `.vmt` material (e.g. `$surfaceprop "wood"` → Source's `surfaceproperties.txt`
  gives that material its friction, elasticity, density).
* **For brushes**: the `prop_data` block embedded in the brush entity's KV (e.g.
  `func_physbox` can specify `Damagetype`, `explosive_damage`, `mass`, etc.) and the
  `$surfaceprop` of the brush material.
* **For constraints**: standard Source `phys_*` entities (see §2.5) carry their own
  KVs.

The Physics Tool **does** let the user control gravity direction implicitly (by where
they shoot/explode) but does not expose a `gravity = (x y z)` slider. Gravity is world
-Z by default (Source convention).

### 2.4 Bake behaviour

"Preserve their pose when simulation is finished" is the bake behaviour:

* The entity's `origin` and `angles` keyvalues are updated to the simulated final
  position and orientation.
* **No keyframed animation is emitted.** There is no Source entity for "animate along
  a recorded trajectory" that the tool produces; the entity becomes a static snapshot
  at its final pose.
* If the entity was a `prop_static`, it stays `prop_static` at the new origin/angles.
  If it was a `prop_physics`, it stays `prop_physics` (still simulated at runtime by
  the game). If it was a `func_physbox`, the brush's plane equations are recomputed
  for the new transform.
* The tool does **not** support "simulate for N frames then bake" as an explicit
  parameter — the user manually decides when to stop the simulation by toggling the
  tool off.

### 2.5 Source physics constraints (relevant background)

The Source engine defines a full suite of physics-constraint entities (see VDC
*Physics Entity Overview*, archived). All are point entities placed in Hammer and
resolved by VPhysics at runtime:

| Entity | Joint type | Notes |
|---|---|---|
| `phys_constraint` | Rigid (fixed) | "Nail/glue" — attaches two entities rigidly. |
| `phys_ballsocket` | Ball-and-socket | Free rotation around a point. |
| `phys_hinge` | Hinge (1-axis rotation) | Has friction; helper axis shown in Hammer. |
| `phys_lengthconstraint` | Length / rope | Preserves distance; can be rigid (rod) or rope (give). |
| `phys_pulleyconstraint` | Pulley (2 ropes over a pulley) | Sum of distances constant. |
| `phys_ragdollconstraint` | Ragdoll tether | Per-axis movement + friction limits. |
| `phys_slideconstraint` | Slider (1-axis translation) | Like a shower-ring on a rod. |
| `phys_spring` | Spring | Natural length + spring constant. |
| `phys_keepupright` | Torque to keep upright | "Angular Limit" = max degrees/sec. |
| `phys_motor` | Spins target entity | "Load scale" = torque multiplier. |
| `phys_magnet` | Magnetic attachment | Attracts metallic physics objects on contact. |
| `phys_thruster` | Linear force | Along an axis, with optional timer. |
| `phys_torque` | Angular force | Can ignore target's mass. |
| `phys_ragdollmagnet` | Attracts ragdolls | Point or "bar" mode. |
| `phys_convert` | Converts non-physics → physics | Used for triggered "explosion" of a tracktrain. |
| `phys_constraintsystem` | Iteration manager | Solves a group of constraints together to prevent jiggle. |
| `info_constraint_anchor` | Anchor point | Attach a constraint to anywhere on an entity (not just centre of mass). |

All constraints support **force limit** and **torque limit** that, when exceeded, "break"
the constraint and fire an output (used for chained events — e.g. a chandelier that
falls when shot).

A DSL that wants to expose physics baking should support authoring these constraint
entities (they are just regular entities) AND should support the *in-editor* simulation
of a brush setup with these constraints to bake the resting pose. The constraint
entities themselves remain in the VMF — only the brush transforms are baked.

### 2.6 The Move Objects tool (related)

From Hammer++ features page:

> "**Move Objects** — This tool moves selected objects to the nearest floor or ceiling.
> Optionally, the objects can also be aligned by normal to the surface."

This is the closest Hammer++ gets to a "snap to surface" command. It is not a physics
simulation — it is a single-shot transform that:

1. Raycasts downward (or upward) from the entity origin to find the nearest floor (or
   ceiling) surface.
2. Moves the entity so its origin lies on that surface.
3. If `align to normal` is on, rotates the entity so its local +Z axis points along
   the surface normal (the "up" of the surface).

This is essentially a **manual version** of what a scatter tool does — and is exactly
the primitive a DSL surface-placement helper wants to call.

---

## 3. Multi-Grid Systems

### 3.1 Vanilla Hammer grid (single grid)

Vanilla Hammer (Source SDK 2013, TF2, CS:GO, etc.) has a **single global snap grid**.
Per the VDC *Hammer Map Menu* page (archived):

> "Snap-Grid increments are powers of two inches; ie: 1\" - 2\" - 4\" - 8\" - 16\" -
> 32\" - 64\" - 128\" - etc. Therefore increase grid size will double the grid unit
> dimension and decrease will halve it."

The grid is stored in the VMF `viewsettings` block:

```
viewsettings
{
    "bSnapToGrid"     "1"
    "bShowGrid"       "1"
    "bShowLogicalGrid" "0"
    "nGridSpacing"    "64"
    "bShow3DGrid"     "0"
}
```

Two hotkeys cycle the grid: `[` halves, `]` doubles. The standard level-design workflow
(mapcore.org, TWHL.info forums) is:

| Grid size | Use |
|---|---|
| 64, 128 | Room-sized structural blocks (walls, floors, ceilings). |
| 32 | Standard architectural geometry. |
| 16 | Detail brushes, displacements. |
| 8 | Trim work, small features, door frames. |
| 4 | Detailed brushwork. |
| 2 | Small props, trim. |
| 1 | Fine vertex microadjustments. |

Multiples of 8 are recommended for player-scale measurements (player hull is
32×32×72 HU). The design_document_v2.md Appendix E.2 already documents this table.

### 3.2 Hammer++ Microgrid

Hammer++ extends the single-grid model with **decimal grids**:

> "**Microgrid** — Decimal point grids are now possible, you can decrease the grid size
> to 0.125, 0.25 and 0.5. Off by default but it can be enabled in options, if you know
> what you're doing. It's also possible to set a custom grid size such as 80x80 in
> View -> Set Grid Size."

So Hammer++ lets the user set:

* Sub-unit grids: `0.125`, `0.25`, `0.5` HU (useful for fine vertex work).
* Non-power-of-two integer grids: e.g. `80×80` (useful for matching a specific
  texture-tile dimension or a non-standard module).
* Different X and Y grid spacings (`80x80` notation implies an X/Y pair).

But this is still a **single grid at a time** — the user changes the active grid
globally. There is no built-in concept of "this brush snaps to grid A, that brush snaps
to grid B".

### 3.3 Multi-grid concept for MapDSL

The user's brief asks for the ability to **declare multiple named grids** in a single
map — e.g. `grid structure = 64` for walls/rooms and `grid detail = 4` for fine props
and trim. Brushes then declare which grid they belong to, and the compiler snaps their
coordinates to that grid.

#### 3.3.1 Why multi-grid matters for LLM authoring

* **Token efficiency**: The LLM can emit logical coords (`(-4 -4 0) (4 4 8)`) for a
  small detail brush on the `detail = 4` grid, and the compiler rounds to the actual
  grid-aligned values. Without this, the LLM must pre-compute grid-aligned coords
  (`(-16 -16 0) (16 16 32)`), which adds arithmetic errors.
* **Separation of concerns**: Structural walls on a 64-grid don't accidentally land
  on 4-unit offsets that break T-junctions / portal alignment; detail trim on a 4-grid
  can sit at any 4-unit multiple inside the wall without leaking.
* **Compile performance**: VBSP/VVIS prefer axis-aligned, grid-aligned, power-of-two
  structural geometry for clean portal cuts. Multi-grid lets the DSL enforce this on
  structural brushes while still permitting fine detail.

#### 3.3.2 Proposed header syntax

Extend the existing `grid = N` header (see design_document_v2.md §9.3) into a
`grids { }` block:

```
mapdsl v1

grids {
    default = 16          // unnamed grid — backwards-compatible with v2 `grid = 16`
    structure = 64        // walls, floors, major architectural blocks
    detail = 4            // trim, small props, fine vertex work
    micro = 0.5           // Hammer++ Microgrid (requires `microgrid = true` option)
}

microgrid = true           // opt-in: allows decimal grid sizes (Hammer++ only)
show_grid = true           // editor display (existing — POLISH-1 NEW-N7)
```

#### 3.3.3 Brush-level grid assignment

Brushes declare their grid with a `grid = <name>` attribute:

```
brush "wall_north" {
    box (-256 -256 0) (256 -192 256)        // snaps to `structure` (64)
    grid = structure
    mat = "BRICK/BRICKWALL031B"
}

brush "trim_top" {
    box (-256 -192 252) (256 -188 256)      // snaps to `detail` (4)
    grid = detail
    mat = "WOOD/WOODFLOOR001A"
}
```

If `grid = <name>` is omitted, the brush uses the `default` grid (preserving v2
behaviour — every coordinate rounds to multiples of the global default).

#### 3.3.4 Cross-grid compatibility rules

* **Two brushes can share a face** even if they're on different grids, as long as the
  shared face's plane equation is identical (same normal + same distance from origin).
  The compiler checks this and emits a `grid_misaligned_shared_face` warning if the two
  grid spacings produce slightly different plane distances.
* **Sub-grids must divide the parent grid**. If `structure = 64` and `detail = 4`,
  then `structure % detail == 0`. This guarantees that every `detail`-grid vertex lies
  on a `structure`-grid vertex — avoiding T-junctions at compile time. The compiler
  rejects incompatible grids with `grid_not_submultiple` error.
* **A single brush can belong to only one grid** at a time. (A wall can't simultaneously
  snap to 64 and to 4.) The `grid` attribute is a single identifier, not a list.
* **The `microgrid = true` option** is required for any decimal grid (0.125, 0.25, 0.5).
  Without it, the compiler rejects decimal grids with `microgrid_disabled`.

#### 3.3.5 Interaction with the existing v2 `grid = N` directive

The existing v2 `grid = N` (single global grid, design_document_v2 §9.3) becomes a
**shorthand** for:

```
grids { default = N }
```

If only `grid = N` is present (no `grids { }` block), every brush snaps to N. This
preserves 100% backwards compatibility with all existing v2 examples. The `grids { }`
block is purely additive.

#### 3.3.6 Interaction with VBSP and viewsettings

The compiler still emits a single `viewsettings.nGridSpacing` value (the `default`
grid) — VBSP and Hammer do not natively understand multiple grids. The multi-grid
system is a **MapDSL compile-time feature**: each brush's coordinates are pre-snapped
in the emitted VMF. The `viewsettings` block reflects the default grid only, so a
human opening the emitted VMF in Hammer++ sees the expected grid spacing.

---

## 4. Face/Surface Referencing

### 4.1 How VMF identifies faces: `side.id`

From the VMF format spec (see `vmf_spec.md` §4.6 and the VDC *VMF (Valve Map Format)*
page, archived):

> "The id values should be unique even between solids. That is because the face
> identifier needs to be unique for entities like cubemaps that reference one specific
> face."

Each `side` block in a VMF has an integer `id` that is **globally unique across all
sides in the map**. Side IDs are allocated from the same counter as solids (Hammer
emits them interleaved), but the uniqueness constraint is on sides specifically because
several entity types reference sides by ID:

| Entity | Side-referencing KV | Use |
|---|---|---|
| `env_cubemap` | `sides` (sidelist) | List of brush-side IDs whose material should sample this cubemap for reflections. |
| `info_overlay` | `sides` (sidelist) | List of brush-side IDs the decal is projected onto. |
| `info_overlay_transition` | per-`overlaydata` `sides` | Shore-transition overlays (rare). |
| `func_viscluster` | (implicit) | All faces of the brush are treated as one visibility cluster. |

The `sides` KV is a space-separated list of integers:

```
entity
{
    "id"        "19"
    "classname" "env_cubemap"
    "origin"    "0 0 64"
    "sides"     "3 7 12 18 24"     // ← side IDs this cubemap applies to
    "cubemapsize" "0"
}
```

### 4.2 Why integer IDs are bad for LLM authoring

* The LLM cannot reliably predict what ID Hammer++ will assign to a given side — IDs
  are allocated in order of emission, and a single brush can have anywhere from 4 to
  65,536 sides.
* After a CSG `subtract(A, B)`, the resulting brushes have new IDs that depend on the
  clipping algorithm's face-ordering — non-deterministic from the LLM's perspective.
* Integer IDs are not stable across map edits: inserting a new brush in the middle of
  the file renumbers every subsequent side.
* Naming brushes is already first-class in MapDSL v2 (`brush "wall1" { ... }`) —
  extending the same naming to faces is the natural fit.

### 4.3 Existing MapDSL v2 face selector (review)

The design_document_v2 §4.11.1 *displacement* face selector already supports:

| Selector form | Meaning |
|---|---|
| `face = top` / `face = +z` | The +Z face of the brush. |
| `face = bottom` / `face = -z` | The -Z face. |
| `face = +x` / `-x` / `+y` / `-y` (or `east`/`west`/`north`/`south`) | Axis-aligned face. |
| `face = N` | The Nth face in plane-list order (0-indexed). |
| `face = normal (nx ny nz)` | The face whose outward normal is closest (within 1°) to the given unit vector. |

This selector is currently used only inside `displacement { face = ... }` blocks. The
proposal in §6.2 below generalises it to face references usable anywhere a brush is
named.

### 4.4 The four kinds of face reference

A face reference in MapDSL can take one of four forms, all resolved by the compiler at
the **semantic analysis** stage (after AST is built, before emit — see
design_document_v2 §11 validation table):

| Reference form | Example | Resolves to |
|---|---|---|
| **Named brush + axis alias** | `wall1.top` | The +Z face of brush `wall1`. |
| **Named brush + index** | `wall1.face[2]` | The 3rd face in `wall1`'s plane-list order. |
| **Named brush + normal** | `wall1.face(normal 0 0 1)` | Same as `wall1.top` — the face closest to +Z. |
| **Multi-brush helper face** | `stairs1.face[3]` | The 4th face of the *N*-brush polyhedron emitted by `stairs(...)`. |

### 4.5 Resolving faces after CSG

A CSG `subtract(A, B)` may split brush A into multiple convex pieces, each with its own
face list. The compiler **must** produce a deterministic face ordering for the result
so that `subtract(A,B).face[3]` is well-defined. The natural ordering is:

1. Sort the resulting convex pieces by their bounding-box min-corner (ascending X,
   then Y, then Z).
2. Within each piece, sort faces by their outward normal (ascending X, then Y, then Z),
   with axis-aligned faces first.
3. The combined, sorted face list is the index space of `face[N]`.

The compiler emits a `csg_face_index_unstable` warning if the user references a face
index ≥ 6 on a CSG result (because indices ≥ 6 depend on the splitting algorithm's
tie-breaking). Axis-alias references (`subtract(A,B).top`) are always safe — they
resolve by normal lookup, not by index.

### 4.6 Multi-brush helpers (`stairs`, `arch`, `polyhedron`)

Multi-brush helpers emit **multiple convex brushes**. Their faces are indexed across
the whole emitted set, in emission order. Example: `stairs(steps=8, ...)` emits 8 wedge
brushes, each with 5 faces. `stairs1.face[0]` is the first face of the first wedge;
`stairs1.face[39]` is the last face of the last wedge (8 × 5 = 40 faces, indices 0–39).

For convenience, helper-specific face aliases are recommended:

| Helper | Aliases | Meaning |
|---|---|---|
| `stairs` | `.treads` `.risers` `.sides` | All tread faces, all riser faces, both side faces. Returns a *list*. |
| `arch` | `.inner` `.outer` `.sides` | Inner curve faces, outer curve faces, both cap sides. |
| `hollow(A, t)` | `.inner` `.outer` | Inner shell faces, outer shell faces. |
| `subtract(A,B)` | `.cut` `.shell` | Newly-created cut faces (where B intersected A's surface), remaining original faces. |

List-returning references are used in scatter/overlay contexts (see §6.1, §6.4).

### 4.7 Face references in entity KVs

When an entity needs to reference a face by integer ID (e.g. `env_cubemap.sides`), the
DSL accepts a face-reference list and the compiler resolves each to its integer side ID
at emit time:

```
entity "room_cubemap" env_cubemap {
    origin = (0 0 64)
    sides = [wall_north.top, wall_south.top, wall_east.top, wall_west.top, floor.top]
    cubemapsize = 0
}
```

This compiles to:

```
entity
{
    "id"        "19"
    "classname" "env_cubemap"
    "origin"    "0 0 64"
    "sides"     "3 7 12 18 24"   // resolved side IDs
    "cubemapsize" "0"
}
```

If any referenced face is later removed (e.g. the brush is deleted or its face count
changes after a CSG op), the compiler emits `face_reference_dangling` error.

---

## 5. Surface Placement

### 5.1 The four placement primitives

There are four distinct "place X on a surface" operations a DSL should support:

| # | Primitive | Description |
|---|---|---|
| 1 | **UV placement** | Place an entity at parametric UV coords (u,v) ∈ [0,1]² on a face polygon. |
| 2 | **Barycentric placement** | Place an entity at barycentric coords (c1,c2,c3) on a triangle. Useful for arbitrary triangle meshes (displacements). |
| 3 | **Displacement surface placement** | Place an entity on a displacement's tessellated surface, following the sculpted height field. |
| 4 | **Random scatter** | Place N entities with random positions inside a face polygon (or on a displacement), with optional min-distance constraint (Poisson disk). |

### 5.2 UV placement on a brush face

A planar face has 4 (or N) vertices. To place an entity at UV coords (u, v) ∈ [0,1]²:

1. Compute the face's two in-plane basis vectors `U_axis` and `V_axis` (perpendicular,
   unit length, computed from the face's `uaxis`/`vaxis` texture axes — see
   design_document_v2 §4.6 texture alignment).
2. Compute the face's UV bounding box: project all face vertices into UV space, find
   `uv_min` and `uv_max`.
3. Interpolate: `world_pos = uv_min + u * (uv_max.x - uv_min.x) * U_axis + v *
   (uv_max.y - uv_min.y) * V_axis`.
4. Place the entity origin at `world_pos`.
5. Optionally align the entity's `angles` to the face normal (see §5.5).
6. Optionally offset along the normal: `world_pos += normal * offset`.

**Hammer++ has an existing precedent**: the *Move Objects* tool (§2.6) does steps 4–6
in one shot — it raycasts to find the surface, then optionally aligns the entity to
the normal. The `info_overlay` entity (§4.1) also defines `BasisOrigin`, `BasisU`,
`BasisV`, `BasisNormal` and four `uv0`..`uv3` points — exactly a UV-frame placement.

### 5.3 Barycentric placement on a triangle

For triangle faces (which displacements tessellate into) or for arbitrary triangle
meshes, use barycentric coordinates (c1, c2, c3) with c1 + c2 + c3 = 1:

* `world_pos = c1 * V1 + c2 * V2 + c3 * V3` (where V1, V2, V3 are triangle vertices).
* The three c-values are the areas of the sub-triangles (V2,V3,P), (V3,V1,P), (V1,V2,P)
  divided by the area of (V1,V2,V3) — see Wikipedia *Barycentric coordinate system*.

Barycentric placement is most useful for displacement sub-triangles (§5.4) and for
random scatter (§5.6 — Stratified sampling subdivides a face into triangles and
samples barycentric coords).

### 5.4 Displacement surface placement

A displacement lives on one `side` of a brush (see design_document_v2 §4.11). The
`dispinfo` sub-block defines a regular (2^power + 1)² grid of vertices, displaced
from the base plane by per-vertex `distances` along per-vertex `normals`. The
displacement surface is tessellated into 2 × (2^power)² triangles.

To place an entity on a displacement surface at world XY = (px, py):

1. Find the displacement's `startposition` (world XY of the bottom-left grid vertex).
2. Compute the displacement's U and V basis vectors (typically world +X and +Y for a
   +Z-facing displacement, but rotated for cliff-face displacements).
3. Compute the displacement grid coords: `gi = (px - start.x) / quad_size`,
   `gj = (py - start.y) / quad_size`. Quad size = `face_width / (2^power)`.
4. Clamp to `[0, 2^power]`. Find the containing quad (floor(gi), floor(gj)).
5. Compute the local (s, t) ∈ [0,1]² inside the quad.
6. Look up the four corner vertices' `distances` and `normals`. Bilinearly interpolate
   the world position:
   `world_pos = lerp(lerp(V00, V10, s), lerp(V01, V11, s), t)`.
7. Place the entity at `world_pos`. Optionally align to the bilinearly-interpolated
   surface normal.

The existing `paint at (x y z) radius R height H falloff F` helper in
design_document_v2 §4.11 already does the inverse operation (modify the displacement
grid based on a world-space brush). The new `place on displacement` primitive reuses
the same machinery.

### 5.5 Aligning rotation to face normal

Each face has an outward normal `n` (unit vector perpendicular to the face plane,
pointing away from the brush interior). To align an entity so its local +Z axis matches
`n`:

* **Yaw** = `atan2(n.y, n.x)` (radians → degrees × 180/π).
* **Pitch** = `atan2(-n.z, sqrt(n.x² + n.y²))`.
* **Roll** = 0 (or determined by a "forward hint" — e.g. the projection of world +X
  onto the face plane).

For axis-aligned faces (top, bottom, +x, -x, +y, -y) this is trivial:

| Face | Normal | Angles (P Y R) |
|---|---|---|
| `top` (+Z) | (0 0 1) | (0 0 0) |
| `bottom` (-Z) | (0 0 -1) | (180 0 0) |
| `+x` (east) | (1 0 0) | (0 90 0) |
| `-x` (west) | (-1 0 0) | (0 -90 0) |
| `+y` (north) | (0 1 0) | (0 180 0) — or (90 0 0) |
| `-y` (south) | (0 -1 0) | (0 0 0) — or (-90 0 0) |

(For non-axis faces, the compiler computes from the normal.)

### 5.6 Random scatter within a face area

For natural-looking distribution (foliage, debris), three sampling strategies are
common:

| Strategy | Use | Properties |
|---|---|---|
| **Uniform random** | Trivial scatter | `N` points uniformly at random in the face polygon. Fast, but produces clumps and gaps. |
| **Stratified / jittered grid** | Balanced scatter | Subdivide the face's UV bounding box into a √N × √N grid; place one point per cell with small random jitter. Even coverage, slight irregularity. |
| **Poisson disk** | Natural scatter | Bridson's algorithm: place points one at a time, reject any within `min_distance` of an existing point. Blue-noise distribution, looks most natural. Slower (O(N log N)). |

The Hammer++ Sprinkle Tool uses essentially **stratified jittered grid** — the `Grid
Size` parameter controls cell size, the `Density` slider controls per-cell probability,
and the `Random X/Y/Z` controls jitter amount. There is no Poisson-disk mode in vanilla
Hammer++ Sprinkle, but a DSL can expose it.

### 5.7 Existing precedent: `info_overlay`'s UV frame

Source's `info_overlay` entity (see VDC wiki, archived — and `vmf_spec.md` §7) defines:

* `BasisOrigin` — origin of the overlay's UV frame (in world coords).
* `BasisU`, `BasisV`, `BasisNormal` — three orthonormal vectors defining the overlay's
  local X, Y, Z axes on the face.
* `uv0`..`uv3` — four points in the overlay's UV frame defining the overlay's four
  corners (each is a `vector3` of (u, v, w) where w is offset-along-normal).

This is exactly the same machinery a DSL needs for "place an entity at UV (u, v) on
face F". The DSL's `place_on_face` primitive can produce the equivalent BasisOrigin /
BasisU / BasisV / BasisNormal data for any entity it places — not just overlays.

---

## 6. Recommended DSL Syntax

### 6.1 Scatter / Sprinkle

#### 6.1.1 Preset declaration (data-driven, like Hammer++)

```
preset "agave_plants" {
    base {
        classname = "prop_static"
        grid = (64 64)                    // default scatter cell size
    }
    10 { model = "models/props/de_dust/hr_dust/foliage/agave_plant_01.mdl" }
    10 { model = "models/props/de_dust/hr_dust/foliage/agave_plant_02.mdl"  rendercolor = (13 204 75) }
    10 { model = "models/props/de_dust/hr_dust/foliage/agave_plant_03.mdl"  rendercolor = (13 204 75) }
    10 { model = "models/props/de_dust/hr_dust/foliage/agave_plant_04.mdl"  uniformscale = 1.3 }
}
```

The integer before each `{ }` is the **weight** (relative probability). Probability of
each case = `weight / Σ(weights)`. The 4-case `10/10/10/10` above gives each a 25%
chance.

#### 6.1.2 Scatter operation

```
scatter "forest NE" on terrain.top {
    preset  = "agave_plants"             // references the preset above
    density = 0.6                        // 0..1 — chance per cell
    cell    = 32                         // grid cell size (HU); defaults to preset's `grid`
    seed    = 42                         // RNG seed; same seed → same placement
    mode    = additive                   // additive | subtractive | replace | overwrite
    random_yaw   = true                  // random yaw rotation
    random_pitch = 0                     // degrees (default 0; landscape props don't tilt)
    random_roll  = 0
    offset  = (0 0 4)                    // world-space offset added to every placement
    normal_align = false                 // align entity up-axis to face normal?
    bounds  = box (-1024 -1024 0) (1024 1024 256)   // restrict scatter to this AABB
    mask    = ref("no_build_zone")       // (optional) exclude areas inside this trigger brush
    slope_min = 0                        // (optional) only scatter on faces with slope ≥ N°
    slope_max = 45                       // (optional) only scatter on faces with slope ≤ N°
    sampling = poisson_disk              // uniform | stratified | poisson_disk
    min_distance = 24                    // for poisson_disk: min spacing between placements
}
```

**Semantics:**

* `on <face_ref>` — the face or face-list to scatter on. Accepts `terrain.top`
  (top face of displacement `terrain`), `wall1.face[2]`, `stairs1.treads` (list), etc.
* `cell` overrides the preset's `grid` cell size. `cell = use_grid` reads the active
  MapDSL `grid` setting (Hammer++'s "Use Grid" button equivalent).
* `seed` makes scatter reproducible — re-running the compiler with the same seed
  produces identical placements.
* `bounds`, `mask`, `slope_min`, `slope_max` are explicit exclusion controls that the
  vanilla Sprinkle Tool lacks.
* `sampling` chooses the placement algorithm. `poisson_disk` requires `min_distance`.

#### 6.1.3 Multi-preset scatter (probability across presets)

```
scatter "forest NE" on terrain.top {
    presets = [
        60 % "agave_plants",             // 60% chance per cell → agave_plants preset
        30 % "desert_rocks",
        10 % "litter_debris",
    ]
    cell = 32
    density = 0.4
    seed = 7
    random_yaw = true
}
```

The percentages must sum to 100 (compiler emits `scatter_percent_sum` warning
otherwise).

#### 6.1.4 Mask / exclusion volume

```
brush "no_build_zone" {
    box (256 256 0) (768 768 256)
    mat = "TOOLS/TOOLSINVISIBLE"        // editor-only marker
}

scatter "forest NE" on terrain.top {
    preset = "agave_plants"
    mask = subtract(ref("no_build_zone"), ref("terrain"))    // exclude this volume
    ...
}
```

The `mask` clause accepts any brush expression; the compiler CSG-subtracts the mask
from the placement area before sampling.

#### 6.1.5 Storage in VMF

The `scatter` block expands at compile time to N individual `entity { ... }` blocks
(one per placement). Each entity inherits the preset's `base` KVs and the chosen case's
overrides. The `origin` and `angles` are computed per-placement. Example emit:

```
entity
{
    "id"        "101"
    "classname" "prop_static"
    "origin"    "128 64 16"
    "angles"    "0 47 0"               // random yaw
    "model"     "models/props/de_dust/hr_dust/foliage/agave_plant_02.mdl"
    "rendercolor" "13 204 75"
    "uniformscale" "1.0"
    editor { visgroup "forest_NE_scatter" }   // auto-visgrouped for easy cleanup
}
```

All scattered entities get auto-assigned to a visgroup named after the scatter block
(`forest_NE_scatter`), making them easy to select/delete in Hammer++.

---

### 6.2 Face references (generalised)

#### 6.2.1 Named-brush face reference

```
brush "wall1" {
    box (0 0 0) (256 16 128)
    mat = "BRICK/BRICKWALL031B"
}

// Reference the top face of wall1:
entity "ceiling_light" light {
    place on wall1.top at uv(0.5, 0.5)         // center of the face
    offset = (0 0 16)                            // 16 HU below the face
    normal_align = false
    color = #FFEEBB brightness 200
}
```

#### 6.2.2 Face reference forms (EBNF)

```
face_ref      = brush_name, [ ".", face_spec ] ;
face_spec     = axis_alias
              | "face", "[", integer, "]"
              | "face", "(", "normal", coord3, ")"
              | helper_alias ;
axis_alias    = "top" | "bottom" | "+x" | "-x" | "+y" | "-y" | "+z" | "-z"
              | "east" | "west" | "north" | "south" ;
helper_alias  = "treads" | "risers" | "sides" | "inner" | "outer"
              | "cut" | "shell" ;                    // multi-brush helpers
```

#### 6.2.3 Face-list references

For scatters / overlays that span multiple faces:

```
scatter "trim" on [stairs1.treads, stairs1.sides] { ... }
overlay "border" on [wall1.top, wall1.face[2], wall2.top] { ... }
cubemap "room_cm" {
    sides = [wall_n.top, wall_s.top, wall_e.top, wall_w.top, floor.top, ceiling.bottom]
}
```

The compiler resolves each list element to its integer side ID at emit time.

#### 6.2.4 Resolving faces after CSG

```
brush "carved_room" {
    shape = subtract(box (-256 -256 0) (256 256 256), ref("doorway_cut"))
}

// Reference the newly-created "cut" face (where the doorway was carved through):
entity "door_frame" prop_static {
    place on carved_room.cut at uv(0.5, 0.5) offset (0 0 0)
    model = "models/props/door_frame.mdl"
}
```

If the CSG produces multiple "cut" faces, `carved_room.cut` resolves to a list and the
user can index further: `carved_room.cut[0]`, `carved_room.cut[1]`. The compiler emits
`csg_face_index_unstable` warning when the user indexes beyond the deterministic part
of the face ordering.

---

### 6.3 Physics simulation

#### 6.3.1 Static-pose bake (Hammer++ Physics Tool equivalent)

```
brush "stack_of_crates" {
    shape = union(
        ref("crate_a"),
        ref("crate_b") at (0 0 32),
        ref("crate_c") at (16 8 64),
    )
    simulate {
        gravity = (0 0 -800)              // HU/s²; Source default
        steps = 240                       // ~4 seconds at 60 Hz
        settle_threshold = 2             // stop early if max velocity < 2 HU/s
        bake = true                      // bake final pose into entity KV
        solver = box3d                    // box3d (Hammer++ default) | havok
    }
}
```

**Semantics:**

* `gravity` — world gravity vector in HU/s². Default `(0 0 -800)` (Source convention).
* `steps` — number of simulation steps to run. At 60 Hz, 240 steps = 4 seconds.
* `settle_threshold` — early-exit: stop if all simulated objects have velocity below
  this for ≥ 30 consecutive steps.
* `bake = true` — write the final `origin` and `angles` back into the brush/entity KV.
  If `false`, the simulation runs but does not modify the VMF (useful for "what-if"
  previews in a future editor integration).
* `solver` — choose the physics backend. `box3d` is what Hammer++ uses (per the VBSP++
  changelog); `havok` is the legacy VPhysics backend.

The result of `bake = true`: the brush's plane equations are recomputed for the new
transform, and the VMF is emitted with the simulated final pose. No keyframe animation
is produced.

#### 6.3.2 Constraints

Constraints are authored as regular entities (no new DSL syntax needed — they already
work in MapDSL v2):

```
entity "door_hinge" phys_hinge {
    attach1 = ref("door_panel")
    attach2 = ref("door_frame")              // or "world" for world-attached
    origin  = (0 0 0)                        // hinge axis passes through this point
    axis    = (0 0 1)                        // rotation axis (Z = door swings horizontally)
    friction = 5
    load_scale = 1
}

entity "door_spring" phys_spring {
    attach1 = ref("door_panel")
    attach2 = "world"
    origin  = (0 0 64)
    length = 32
    spring_constant = 50
    damping = 5
}

entity "door_system" phys_constraintsystem {
    additional_iterations = 5               // tighter solver for the hinge+spring pair
}
```

#### 6.3.3 Baking with constraints

```
brush "chandelier" {
    shape = ref("chandelier_body")
    simulate {
        constraints = [ref("chandelier_hinge"), ref("chandelier_spring")]
        gravity = (0 0 -800)
        steps = 300
        bake = true
    }
}
```

The compiler:

1. Emits the constraint entities as-is into the VMF (they remain `phys_hinge` /
   `phys_spring` etc. — they are runtime entities, not editor-only).
2. Runs the in-editor simulation honouring the constraints.
3. Bakes the final pose of the brush (and any constrained child brushes) into their
   `origin`/`angles` KV.

The constraints **stay in the BSP** so the in-game physics continues to simulate them
at runtime — the bake only fixes the *initial resting pose* so the chandelier doesn't
fall through the floor on map load.

#### 6.3.4 Move Objects tool (one-shot snap to surface)

```
brush "crate" {
    box (0 0 0) (32 32 32)
    move_to_surface {
        direction = down                    // down | up | +x | -x | +y | -y | custom (nx ny nz)
        target = ref("floor_brush")         // optional: snap to this specific brush; else nearest
        align_normal = true                // rotate to match surface normal (Pitch+Roll)
        offset = 0                          // world-space offset along normal
    }
}
```

This is the MapDSL equivalent of Hammer++'s Move Objects tool: it raycasts from the
brush's origin in the given direction, finds the first hit surface, moves the brush
so its origin lies on that surface, and (if `align_normal`) rotates the brush to match
the surface normal.

---

### 6.4 Surface placement primitives

#### 6.4.1 `place on <face> at uv(u, v)`

```
entity "wall_sconce" prop_static {
    place on wall1.top at uv(0.25, 0.5)         // 25% across, 50% down the face
    offset = (0 0 -4)                           // 4 HU below the face plane
    normal_align = true                         // rotate to face normal (down here)
    model = "models/props/sconce.mdl"
}
```

Resolves to:

* `origin` = world position from UV interpolation (§5.2).
* `angles` = computed from face normal (§5.5), unless `normal_align = false`.

#### 6.4.2 `place on <disp> at world (x y)`

```
entity "tree" prop_static {
    place on terrain.top at world (128 96)      // follow displacement surface height
    offset = (0 0 0)
    normal_align = true                         // tilt to slope
    model = "models/props/tree.mdl"
}
```

Resolves to the displacement surface height at world XY = (128, 96) using bilinear
interpolation of the displacement's `distances` and `normals` grids (§5.4).

#### 6.4.3 `place on <face> at bary(c1 c2 c3)`

```
entity "rock" prop_physics {
    place on cliff_face.face[2] at bary(0.5 0.3 0.2)
    model = "models/props/rock.mdl"
}
```

For triangle faces (rare on world brushes; common on displacement sub-triangles).

#### 6.4.4 `place on <face> random`

```
scatter "rock_field" on terrain.top {
    preset = "rocks"
    count = 50                                  // explicit count (alternative to density)
    sampling = poisson_disk
    min_distance = 32
    seed = 99
    normal_align = true                         // rocks tilt to match slope
    slope_max = 60                              // don't place on cliffs > 60°
}
```

#### 6.4.5 Overlay entity helper

```
overlay "graffiti" on wall1.face[2] {
    material = "decals/graffiti01"
    uv = (0 0) (1 1)                            // uv0 uv1; default fills the whole face
    basis_origin = auto                         // auto = face centroid
    basis_normal = auto                         // auto = face normal
    render_order = 0
}
```

This compiles to a `info_overlay` entity with `sides` set to the resolved side ID of
`wall1.face[2]`, and `BasisOrigin`/`BasisU`/`BasisV`/`BasisNormal` computed from the
face's UV frame.

---

### 6.5 Multi-grid (recap)

```
mapdsl v1

grids {
    default   = 16
    structure = 64
    detail    = 4
    micro     = 0.5
}
microgrid = true

brush "wall_north" {
    box (-256 -8 0) (256 8 128)                 // snaps to structure (64)
    grid = structure
    mat = "BRICK/BRICKWALL031B"
}

brush "trim_top" {
    box (-256 -8 124) (256 8 128)               // snaps to detail (4)
    grid = detail
    mat = "WOOD/WOODFLOOR001A"
}

brush "detail_carving" {
    polyhedron (...)                            // micro-grid vertex work
    grid = micro
    mat = "STONE/STONEWALL052C"
}

// Brush with no `grid =` → uses `default` (16) — backwards compatible with v2.
brush "default_grid_brush" {
    box (0 0 0) (32 32 32)
    mat = "METAL/METALWALL061A"
}
```

---

## 7. Sources

### 7.1 Primary sources fetched in full

| # | Source | URL | Used for |
|---|---|---|---|
| 1 | Hammer++ Features page (ficool2.github.io) | https://ficool2.github.io/HammerPlusPlus-Website/ | All Hammer++ feature descriptions (Sprinkle Tool, Physics Tool, Move Objects, Microgrid, Face Edit improvements, Merge Tool, Polygon Tool, Gizmo, Pivot). |
| 2 | Hammer++ features.html source on GitHub | https://github.com/ficool2/HammerPlusPlus-Website/blob/main/features.html | Verbatim feature blurbs (same content as #1, source-of-truth HTML). |
| 3 | Hammer++ tools.html source on GitHub | https://github.com/ficool2/HammerPlusPlus-Website/blob/main/tools.html | VBSP++/VVIS++/VRAD++/BSPZIP++/StudioMDL++ changelog (Box3D physics backend, prop formats, displacement power 4, etc.). |
| 4 | VDC wiki — Sprinkle (archived) | https://web.archive.org/web/2024/https://developer.valvesoftware.com/wiki/Sprinkle | Sprinkle tool preset format, all UI parameters (Mode, Density, Random X/Y/Z, Item Offset, Grid Size, Random Yaw), hotkeys, definition-file location. |
| 5 | VDC wiki — Hammer Map Menu (archived) | https://web.archive.org/web/2025/https://developer.valvesoftware.com/wiki/Hammer_Map_Menu | Snap-to-Grid powers-of-two behaviour, `[` / `]` halve/double hotkeys, `viewsettings` block format. |
| 6 | VDC wiki — Physics Entity Overview (archived) | https://web.archive.org/web/2025/https://developer.valvesoftware.com/wiki/Physics_Entity_Overview | All Source phys_* constraint entities (constraint, ballsocket, hinge, lengthconstraint, pulleyconstraint, ragdollconstraint, slideconstraint, spring, keepupright, motor, magnet, thruster, torque, ragdollmagnet, convert, constraintsystem, info_constraint_anchor). |
| 7 | VDC wiki — info_overlay (archived) | https://web.archive.org/web/2025/https://developer.valvesoftware.com/wiki/Info_overlay | `sides` (sidelist) KV, BasisOrigin/BasisU/BasisV/BasisNormal, uv0..uv3, "Brush faces" Ctrl-click selection workflow. |
| 8 | VDC wiki — prop_static (archived) | https://web.archive.org/web/2025/https://developer.valvesoftware.com/wiki/Prop_static | `prop_static` collision modes (0/2/6), uniformscale, lighting origin, fade distances, prop_combine. |
| 9 | VDC wiki — VMF (Valve Map Format) (archived) | https://web.archive.org/web/2025/https://developer.valvesoftware.com/wiki/VMF_(Valve_Map_Format) | `viewsettings` block fields (`bSnapToGrid`, `bShowGrid`, `bShowLogicalGrid`, `nGridSpacing`, `bShow3DGrid`); `side.id` uniqueness rule ("The id values should be unique even between solids. That is because the face identifier needs to be unique for entities like cubemaps that reference one specific face."); `dispinfo` sub-block structure (normals, distances, offsets, offset_normals, alphas, triangle_tags, allowed_verts). |
| 10 | VDC wiki — Hammer++ (archived) | https://web.archive.org/web/2025/https://developer.valvesoftware.com/wiki/Hammer%2B%2B | Supported games, feature summary ("physics simulation, gizmo manipulation, drawing of polygon shapes, convex brush merging"), known caveats. |
| 11 | VDC wiki — Hammer Face Edit Dialog (extracted from existing `face_edit_text.txt`) | https://developer.valvesoftware.com/wiki/Hammer_Face_Edit_Dialog | UV Vectors 3×2 matrix (Hammer++), Align World/Face, Justify L/R/T/B/C/Fit, smoothing groups, Apply Nodraw button, randomise X/Y shift buttons (Hammer++). |
| 12 | Existing project research — `vmf_spec.md` | `/home/z/my-project/download/vmf_dsl_research/vmf_spec.md` | `side.id` global uniqueness (§4.6), `dispinfo` sub-block fields (§5.4), `info_overlay` `sides` KV (§7), plane-winding (§5.1). |
| 13 | Existing design document — `design_document_v2.md` | `/home/z/my-project/download/vmf_dsl_research/design_document_v2.md` | Existing `grid = N` (§9.3), `show_grid = true|false` (POLISH-1 NEW-N7), `face = top|+z|N|normal(...)` selector (§4.11.1), `paint at (x y z) radius R height H` displacement helper (§4.11), `ref("name")` named references (§4.17.1), CSG `subtract/intersect/union/hull` (§5.11), grid power-of-two warning (§9.6), Appendix E.2 grid-size table. |

### 7.2 Secondary sources (search-result snippets only — VDC pages behind Anubis bot-wall)

| # | Source | URL / search query | Used for |
|---|---|---|---|
| 14 | Reddit r/hammer — Problem with the Sprinkler tool | https://www.reddit.com/r/hammer/comments/10rpbm4/problem_with_the_sprinkler_tool | Sprinkle preset textures must be UnlitGeneric under `\sprinkle***` path; community confirmation of `.txt` format. |
| 15 | YouTube — Sprinkle tool (how to draw the forest) | https://www.youtube.com/watch?v=_e9gA8Vy3hI | Workflow demo of CS:GO Sprinkle Tool for foliage. |
| 16 | Creators Area — Sprinkle tool sur Hammer (French tutorial) | https://creatorsarea.fr/tutoriels/astuces-en-mapping-sur-source/sprinkle-tool-sur-hammer | "Saupoudrer" (sprinkle) overview; workflow tips. |
| 17 | GitHub — Improved 3D map creation tools (similar to Hammer++) | (search result snippet only) | Confirms Hammer++ feature list: "Foliage painting; Mesh extruder; Collision shapes built in; 'baked' physics simulations; Displacements". |
| 18 | Mapcore — Favorite grid size in Hammer? | https://www.mapcore.org/threads/favorite-grid-size-in-hammer.2680/ | Community convention: 32 for basic brushwork, 16/8 for detail. |
| 19 | TWHL — Source SDK Hammer Dimensions Problem | https://twhl.info/ | "Multiples of 8 HU for player-scale measurements" convention. |
| 20 | Steam Community — 0.75 vs 1.0 Source Engine Unit Size Comparison | https://steamcommunity.com/ | "Units are often counted as multiples of 16, typically 16, 32, 64 and 128 for normal scale brushwork." |
| 21 | GitHub Issue #151 — Allow custom grid size (Source 2 / Hammer feature request) | https://github.com/.../issues/151 | Feature request for custom (non-power-of-two) grid sizes; pre-Hammer++ context. |
| 22 | Wikipedia — Barycentric coordinate system | https://en.wikipedia.org/wiki/Barycentric_coordinate_system | Mathematical definition of barycentric coords for triangle placement. |
| 23 | scratchapixel — Barycentric Coordinates | https://www.scratchapixel.com/.../barycentric-coordinates | Barycentric as areas of sub-triangles over parent triangle area. |
| 24 | SciPy v1.18 manual — PoissonDisk | https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.qmc.PoissonDisk.html | Poisson disk sampling algorithm reference. |
| 25 | cemyuksel — Poisson Disk Sampling | https://www.cemyuksel.com/research/poissondisk/ | Blue-noise distribution properties; uniformly-distributed sample points. |
| 26 | VDC wiki — Complex Brush Creation (archived, snippet only) | https://developer.valvesoftware.com/wiki/Complex_Brush_Creation | Ctrl+F face selection workflow. |
| 27 | VDC wiki — Hammer Face Edit Disps (snippet only) | https://developer.valvesoftware.com/wiki/Hammer_Face_Edit_Disps | Displacement tab face selection: left-click + Ctrl for multi-face. |
| 28 | VDC wiki — WiseDisplacement01: Displacement basics (snippet only) | https://developer.valvesoftware.com/wiki/WiseDisplacement01 | "Keep in mind objects will need to be placed above the displacement surfaces so they aren't stuck when spawned in the game." |

### 7.3 Methodological notes

* **Valve Developer Community (VDC) wiki is now behind an Anubis proof-of-work bot-wall.**
  Direct `page_reader` fetches to `developer.valvesoftware.com` return a 1,436-byte
  "Making sure you're not a bot!" challenge page. To retrieve the original content, all
  VDC URLs were fetched via `web.archive.org` (Wayback Machine), which serves the
  archived HTML to bots without the challenge.
* **Hammer++ official site (ficool2.github.io) and GitHub source are NOT behind the
  bot-wall** — fetched directly with `page_reader`.
* **Search-result snippets** from `z-ai web_search` returned only `host_name` (no full
  URL) for many results; for those, the host name and page title were enough to identify
  the canonical URL (e.g. `ficool2.github.io` → `https://ficool2.github.io/HammerPlusPlus-Website/features.html`).
* **Rate limiting (HTTP 429)** from the search API was encountered after ~25 search
  queries; recovered by switching to direct `page_reader` fetches of known URLs.
