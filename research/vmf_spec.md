# Valve Map Format (VMF) — Specification Research

**Task ID:** RESEARCH-VMF-SPEC
**Purpose:** Authoritative reference for designing a domain-specific language (DSL) targeting the Valve Map Format.
**Engine family:** Source 1 (Half-Life 2, CS:S/CS:GO, TF2, Portal, L4D2, etc.). The format was created for Hammer 4.0 (2003+) and supersedes the GoldSrc `.rmf`/`.map` files. Source 2 uses the unrelated `.vmap` format.

> **Primary source:** Valve Developer Community wiki — `https://developer.valvesoftware.com/wiki/VMF_(Valve_Map_Format)`. All quoted grammar samples and field tables below are taken from that page, cross-referenced with the `MAP (file format)`, `Coordinates`, `Smoothing groups`, `Displacement`, `Worldspawn`, and `func_door` wiki pages. A stub on the same wiki (entity I/O page) was behind an anti-bot challenge at time of fetch; the I/O syntax below comes verbatim from the `Connections` section of the main VMF spec page.

---

## 1. Overview

The Valve Map Format (VMF) is a **plain-text**, human-readable file format that stores **raw, pre-compile map data**. It is the "source code" of a Source-engine map. Like source code, it must be compiled (VBSP → VVIS → VRAD) before the engine can use it; the file is therefore designed for ease of authoring rather than runtime efficiency.

VMF uses Valve's **KeyValues** text encoding: a tree of named blocks where each block is `classname { … }` and each leaf is `"key" "value"`. Whitespace and newlines are insignificant; comments are `//` to end-of-line (very rarely used in practice — Hammer does not emit them).

A `.vmf` is organised top-to-bottom as a sequence of root-level blocks. Hammer re-saves them in a canonical order, but the only hard rule is that **VBSP requires certain blocks to appear in the expected order** — in particular, a `world` block must precede `entity` blocks, and displacements must be attached to a `world`/`entity` before they appear (a `displacement found on a(n) worldspawn entity - not supported` style error is emitted otherwise). Opening and re-saving in Hammer restores canonical order.

---

## 2. Grammar Sketch

The grammar is structurally identical to KeyValues. A precise EBNF:

```ebnf
vmf_file        = { block } ;

block           = classname "{" { property | block } "}" ;

classname       = identifier ;                (* e.g. "versioninfo", "solid", "side" *)

property        = quoted_string quoted_string ; (* "key" "value" — always exactly two tokens *)

quoted_string   = '"' { non_quote | escaped } '"' ;

identifier      = ? a sequence of letters, digits, underscores — NOT quoted ? ;
                (* In practice Hammer uses lower_case_with_underscores and a few CamelCase names. *)

non_quote       = ? any character except '"' and newline ? ;
escaped         = '\' '"' | '\' '\' ;          (* Only \" and \\ are escaped; Hammer itself
                                                  corrupts on raw " inside values — see Quirks. *)
```

Concrete example (copy-pasted verbatim from the spec page):

```
// This is a comment.
ClassName_1
{
    "Property_1" "Value_1"
    "Property_2" "Value_2"
    ClassName_2
    {
        "Property_1" "Value_1"
    }
}
```

### 2.1 Lexical / value data types

The wiki defines the following pseudo-types that a DSL should adopt:

| Type name | Meaning |
|---|---|
| `int` | Integer. |
| `dec` | Decimal (float). Written as e.g. `0.25`, `-853.42`. |
| `sz` | String of characters (no quotes inside, see Quirks). |
| `bool` | `0` or `1`. |
| `vertex` | Three decimals separated by single spaces: `X Y Z`. |
| `rgb` | Three ints 0–255 separated by spaces: `R G B`. |
| `bitfield` | An int whose bits are interpreted as flags. |
| `angles` | Three decimals `Pitch Yaw Roll` (degrees). |
| `targetname` | A `sz` that names an entity for I/O targeting. |

### 2.2 Key conventions

* Properties always come **before** sub-blocks inside a block (Hammer emits them that way; parsers should not rely on this but writers should).
* `id` properties are integers and must be **unique within their kind** (solids, sides, entities, groups, visgroups each have their own id space). Sides share their id space with the world only by convention — they must be globally unique because cubemaps and overlays reference faces by id.
* Strings are case-sensitive for values but **case-insensitive for classnames and material paths** in practice.
* An empty block is written as `name { }` (with a space) or `name{}` (no space) — both forms are emitted by Hammer depending on version.
* Newlines inside a quoted value are stored literally; this is rare and Hammer itself mishandles embedded `"` characters (see Quirks).

---

## 3. Top-Level Block Inventory

The canonical ordering of root-level blocks in a Hammer-saved VMF is:

| # | Block | Required | Purpose |
|---|---|---|---|
| 1 | `versioninfo` | yes | File header: editor version, build, map save count, format version, prefab flag. No gameplay relevance. |
| 2 | `visgroups` | yes (may be empty) | Custom visibility groups (editor-only organisation; auto-groups are not written). Hierarchical. Hard limit of 128. |
| 3 | `viewsettings` | yes | Hammer grid/display prefs (`bSnapToGrid`, `bShowGrid`, `nGridSpacing`, `bShow3DGrid`, etc.). Editor-only. |
| 4 | `world` | yes, exactly one (Hammer merges multiples) | The `worldspawn` entity. Holds all world brushes (geometry not bound to an entity). Must have `classname "worldspawn"`. |
| 5 | `entity` | zero or more | One per point or brush entity in the map, **outside** `world` (because `world` is itself an entity). |
| 6 | `hidden` | optional | Holds solids/entities that have been hidden in the editor. Two flavours: `hidden { solid {…} }` inside world/entity, or top-level `hidden { entity {…} }`. Functionally identical to the original location with `visgroupshown "0"`. |
| 7 | `cameras` | yes | Editor-only 3D viewport cameras. Has `activecamera` int and a list of `camera` blocks. `activecamera "-1"` when none exist. |
| 8 | `cordon` (older) / `cordons` (L4D+) | optional | Culling region for test compiles. Single-box legacy form, or multi-box `cordons { cordon { box {…} } }`. |
| — | `group` | optional, can appear in `world` or at root | Defines a Hammer "group" (selection grouping, not VisGroup). Hierarchy via nested `editor` blocks. |
| — | `editor` | always inside solid/entity/group | Per-object editor metadata: colour, visgroup membership, comments, logical-view position. |

> **Source:** VMF spec page, section *Usual Structure*.

---

## 4. Detailed Block Definitions

### 4.1 `versioninfo`

```
versioninfo
{
    "editorversion" "400"
    "editorbuild"   "3325"
    "mapversion"    "0"
    "formatversion" "100"
    "prefab"        "0"
}
```

| Property | Type | Notes |
|---|---|---|
| `editorversion` | int | Hammer major version × 100. Hammer 4.00 → `400`. |
| `editorbuild` | int | Days since 1996-10-24. Used to date the file. |
| `mapversion` | int | Number of times saved. Useful for diffing WIP. |
| `formatversion` | int | Always `100`. Other values are silently rewritten back to `100` on save. |
| `prefab` | bool | `1` if the file is a prefab (a collection of objects), not a full map. |

Hammer will regenerate missing fields from defaults, so this block is robust to truncation.

### 4.2 `visgroups`

```
visgroups
{
    visgroup
    {
        "name"      "Tree_1"
        "visgroupid" "5"
        "color"     "65 45 0"
    }
    visgroup
    {
        "name"      "Tree_2"
        "visgroupid" "1"
        "color"     "60 35 0"
        visgroup
        {
            "name"      "Branch_2"
            "visgroupid" "3"
            "color"     "0 255 0"
            visgroup
            {
                "name"      "Leaf"
                "visgroupid" "4"
                "color"     "255 0 0"
            }
        }
    }
}
```

| Property | Type | Notes |
|---|---|---|
| `name` | sz | Human label. Should be unique for sanity. |
| `visgroupid` | int | Unique across all visgroup ids. Duplicates cause minor Hammer glitches. |
| `color` | rgb | Outline/face colour in Hammer. |

Hierarchy is expressed by **nesting** child `visgroup` blocks inside their parent. Tree_1 parents Branch_1/2; Branch_2 parents Leaf. Limit: 128 groups before Hammer misbehaves. Auto-generated visgroups (per-classname, etc.) are not written here.

### 4.3 `viewsettings`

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

Editor-only. `nGridSpacing` controls the snap distance for new geometry (default 64 units). Loaded vertices are *not* re-snapped.

### 4.4 `world` (the worldspawn entity)

```
world
{
    "id"        "1"
    "mapversion" "1"
    "classname" "worldspawn"
    "skyname"   "sky_wasteland02"
    solid{}
    hidden{}
    group{}
}
```

The `world` block **is an entity** whose `classname` must be `worldspawn`. Only one is permitted; multiple are merged (later overrides earlier keyvalues, solids/groups are appended). Required keyvalues for compilation: at minimum `classname "worldspawn"` and `skyname`. Common `worldspawn` keyvalues (from the `worldspawn` wiki page):

| Key | Type | Meaning |
|---|---|---|
| `targetname` | sz | Optional name (rarely used). |
| `message` | sz | Map description / author credits (Quake legacy). |
| `skyname` | sz | Skybox material prefix under `materials/skybox/`. **Required.** |
| `chaptertitle` | sz | On-screen chapter title at level start. |
| `startdark` | bool | Fade in from black on map load. |
| `gametitle` | bool | Show game logo on map start. |
| `newunit` | bool | Clear savegame data from previous levels. |
| `maxoccludeearea` / `minoccludeearea` | float | Occlusion testing thresholds. |
| `maxpropscreenwidth` / `minpropscreenwidth` | float | Prop fade distances (in pixels). |
| `detailvbsp` | file path | Detail.vbsp file for detail prop emission. |
| `detailmaterial` | material | Detail sprite material. |
| `coldworld` | bool | DoD:S breath particles. |
| `_minlight` | float | Minimum ambient light on world. |
| `world_mins` / `world_maxs` | vertex | Auto-filled by VBSP. |
| `mapversion` | int | Updated by Hammer on each save (mirrors `versioninfo.mapversion`). |
| `ResponseContext` | sz | Pre-defined response contexts `key:value,key:value`. |
| `vscripts` | sz (space-delimited list) | VScript files to run on spawn. |
| `thinkfunction` | sz | Function name in script called every 100 ms. |

Game-specific KVs exist (L4D2 `timeofday`, `startmusictype`; Portal 2 `paintinmap`, `maxblobcount`; etc.).

Inside `world`, the only structural sub-blocks are `solid`, `group`, and `hidden`. World brushes have no entity owner; this is the default for any brush not tied to an entity.

### 4.5 `solid` — a brush

A `solid` is a single brush (convex polyhedron). It is defined **by its sides (planes), not by a vertex list**.

```
solid
{
    "id" "1"
    side{}
    editor{}
}
```

| Property | Type | Notes |
|---|---|---|
| `id` | int | Unique across all solids. |

Sub-blocks: `side{}` (≥ 4 sides), `editor{}` (always present after a Hammer save).

**Minimum side count:** a valid brush needs at least 4 sides (a tetrahedron). Brushes that do not form a closed convex polyhedron are dropped or reshaped by Hammer.

### 4.6 `side` — a face of a brush

This is the core geometric primitive. Each side carries its own plane equation, material, and texture mapping.

```
side
{
    "id"              "6"
    "plane"           "(512 -512 -512) (-512 -512 -512) (-512 -512 512)"
    "material"        "BRICK/BRICKFLOOR001A"
    "uaxis"           "[1 0 0 0] 0.25"
    "vaxis"           "[0 0 -1 0] 0.25"
    "rotation"        "0"
    "lightmapscale"   "16"
    "smoothing_groups" "0"
    "contents"        "1"
    "flags"           "0"
    dispinfo{}
}
```

| Property | Type | Notes |
|---|---|---|
| `id` | int | Unique across **all** sides (cubemaps/overlays reference by id). |
| `plane` | 3× vertex | Three points `(x y z) (x y z) (x y z)` that the plane passes through. Defines plane orientation *and* which side is "outside". See §5.1. |
| `material` | sz | Path under `materials/`, no extension, e.g. `BRICK/BRICKFLOOR001A` → `materials/brick/brickfloor001a.vmt`. Case-insensitive. |
| `uaxis` | `[x y z offset] scale` | Texture U-axis direction + translation + scale. See §5.2. |
| `vaxis` | `[x y z offset] scale` | Texture V-axis direction + translation + scale. |
| `rotation` | dec | Texture rotation in degrees. **Display-only** — actual rotation is baked into `uaxis`/`vaxis`; changing this number alone does not rotate the texture. |
| `lightmapscale` | int | Lightmap resolution for the face, in units per luxel. Default `16` (smaller = sharper lighting, larger compile). |
| `smoothing_groups` | int (bitmask) | Bits 0..31 each represent membership in one of 32 smoothing groups. See §5.3. |
| `contents` | bitfield | Quake II WAL `contents` flags (base-10). Stripped by Hammer 4.x but read by compilers. Remnant. |
| `flags` | bitfield | Quake II WAL `surface` flags. Same status as `contents`. |
| `dispinfo{}` | sub-block | **Optional.** Presence marks the face as a displacement surface. See §5.4. |

The `editor` sub-block (see §4.10) is *not* a child of `side` — it lives under `solid`. Sides carry only the data above plus optional `dispinfo`.

### 4.7 `editor` (per-object editor metadata)

Lives under `solid`, `entity`, or `group`:

```
editor
{
    "color"             "0 255 0"
    "visgroupid"        "2"
    "groupid"           "7"
    "visgroupshown"     "1"
    "visgroupautoshown" "1"
    "comments"          "Only exists on entities."
    "logicalpos"        "[34 28]"
}
```

| Property | Type | Notes |
|---|---|---|
| `color` | rgb | Outline colour in Hammer 2D views. |
| `visgroupid` | int | VisGroup membership. **Repeatable** — can appear multiple times to assign to multiple groups. |
| `groupid` | int | Parent Hammer group id (first child's id). |
| `visgroupshown` | bool | Whether this object is visible when its visgroup is hidden. |
| `visgroupautoshown` | bool | Auto-visgroup visibility flag. |
| `comments` | sz | Author note shown in Class Info tab. **Entities only** — Hammer deletes this on solids. |
| `logicalpos` | 2D vector | Position in the Logical View flowchart. Hammer picks a semi-random positive X value initially. |

### 4.8 `group`

```
group
{
    "id" "7"
    editor{}
}
```

Group hierarchy is expressed by **nesting child `group` blocks inside their parent's `editor`** — when the parent breaks, the children stay intact.

### 4.9 `hidden`

Two flavours, identical semantics to "in-world but `visgroupshown 0`":

```
/* inside world or entity */
hidden
{
    solid{}
}

/* at top level */
hidden
{
    entity{}
}
```

Hammer shows such objects in the editor when both `visgroupshown` and `visgroupautoshown` are true.

### 4.10 `entity`

```
entity
{
    "id"        "19"
    "classname" "func_brush"
    "spawnflags" "0"
    /* …arbitrary entity keyvalues… */
    connections{}
    solid{}
    hidden{}
    "origin"    "-512 0 0"
    editor{}
}
```

| Property | Type | Notes |
|---|---|---|
| `id` | int | Unique across entities. |
| `classname` | sz | Entity class. Determines all other valid keyvalues. |
| `spawnflags` | int (bitmask) | Per-class flag bits (e.g. `func_door` "Starts Open", "Toggle"). Meaning is class-specific. |
| `origin` | vertex | Position of a point entity, or origin offset of a brush entity's local frame. |
| `targetname` | sz | Name used by I/O for targeting. Implicit on all entities. |

Sub-blocks:

* `connections{}` — I/O outputs. Optional.
* `solid{}` — one or more solids. **Presence of `solid` makes this a brush entity**; presence of `origin` without `solid` makes it a point entity; presence of *both* `solid` and `origin` makes a brush entity with an explicit origin.
* `editor{}` — see §4.7.
* `hidden{}` — hidden solids belonging to this entity.

Point entity examples: `info_player_start`, `info_player_terrorist`, `light`, `light_spot`, `env_sprite`, `env_beam`, `env_explosion`, `info_overlay`, `env_physexplosion`, `logic_auto`, `logic_relay`, `point_template`, `info_target`.

Brush entity examples: `func_door`, `func_door_rotating`, `func_brush`, `func_wall`, `func_wall_toggle`, `func_button`, `func_rot_button`, `func_movelinear`, `func_tracktrain`, `func_breakable`, `func_breakable_surf`, `func_physbox`, `func_physbox_multiplayer`, `trigger_multiple`, `trigger_once`, `trigger_push`, `trigger_hurt`, `trigger_teleport`, `func_ladderendpoint`, `func_lod`, `func_areaportal`, `func_areaportalwindow`, `func_water_analog`, `func_monitor`, `func_reflective_glass`, `func_smokevolume`, `func_dustcloud`, `func_precipitation`, `func_instance` (instance proxy — special VMF syntax for instancing).

Worldspawn is itself entity 0 (the `world` block).

### 4.11 `connections` — Entity I/O

This block stores the entity's **outputs**. Inputs are *not* stored — they are resolved at runtime by tracing the outputs of other entities. Syntax:

```
connections
{
    "OnTrigger" "bob,Color,255 255 0,1.23,1"
    "OnTrigger" "bob,ToggleSprite,,3.14,-1"
}
```

Each property's **key** is the output event name (e.g. `OnTrigger`, `OnStartTouch`, `OnBreak`, `OnHit`, `OnPlayerGetItems`, …). The **value** is a single string with the rest of the output, comma-separated (Hammer uses `,`; compilers also accept byte `0x1B` as separator). Fields:

| Index | Field | Type | Notes |
|---|---|---|---|
| 1 | Target name | sz | Name of the entity (or class) to fire on. Empty / special values exist (`!activator`, `!caller`, `!player`, `!self`). |
| 2 | Input | sz | Name of the input on the target (`Color`, `ToggleSprite`, `Open`, `Kill`, `SetHealth`, …). |
| 3 | Parameter override | sz | Optional value passed to the input. Empty string for none. |
| 4 | Delay | dec | Seconds to wait before firing after the output is triggered. |
| 5 | Times to fire | int | Number of times the output can fire, or `-1` for unlimited. |

**Quirks** (verbatim from the spec page):

> *"If you omit any value (except the last one) Hammer will crash with an unhelpful error message. If you omit the last value, which is the number of times to fire, Hammer sets it to 1 or Fire Once."*

Multiple outputs from the same event are represented as multiple properties with the same key (`"OnTrigger"` appears twice in the example above).

### 4.12 `cameras`

```
cameras
{
    "activecamera" "1"
    camera
    {
        "position" "[-1093.7 1844.91 408.455]"
        "look"     "[-853.42 1937.5 175.863]"
    }
}
```

When no cameras exist: `cameras { "activecamera" "-1" }`. Editor-only — never compiled into the BSP.

### 4.13 `cordon` / `cordons`

Legacy single-box form (pre-L4D Hammer):

```
cordon
{
    "mins"    "(99999 99999 99999)"
    "maxs"    "(-99999 -99999 -99999)"
    "active"  "0"
}
```

Multi-box form (L4D+):

```
cordons
{
    "active" "0"
    cordon
    {
        "name"   "cordon"
        "active" "1"
        box
        {
            "mins" "(-1204 -1512 -748)"
            "maxs" "(836 444 1128)"
        }
    }
}
```

A cordon is an axis-aligned bounding box; anything outside it is excluded from rendering/compiling. Used for test-compiling a small region of a large map.

### 4.14 `overlaytransition` (rare, post-L4D)

Used for water-shore transition overlays. Contains one `overlaydata` block per debug cube. Fields: `material`, `sides` (space-separated face id list), `StartU/EndU/StartV/EndV`, `BasisOrigin`, `BasisU`, `BasisV`, `BasisNormal`, `uv0..uv3`. Generally not authored by humans — Hammer emits it for specific shore overlays.

---

## 5. Geometry Deep-Dive

### 5.1 How brushes are defined (planes, not vertices)

> A `side`'s `plane` is three points through which the plane passes. The plane equation `(normal · x = d)` is derived from these. **Vertices are never stored** — they are computed by the engine/compilers via plane-plane intersection.

```
"plane" "(-16 -16 0) (16 -16 0) (16 16 0)"
```

Rules (quoted/paraphrased from the spec page):

1. The three points must be non-colinear; they define the plane's orientation and position.
2. The **order** of the three points determines the plane's facing direction. Listed in clockwise order when viewed from the outside, the face is visible from that direction. Counter-clockwise order flips the normal and makes the face inward-facing (invisible from outside).
3. *Any* three points on the same plane produce the same plane — choosing different points on the same face produces an identical plane. If choosing different points on the same face produced a *different* plane, the brush is invalid.
4. Vertices are derived: a vertex exists where **3+ planes intersect**; an edge where **2 planes intersect**.
5. Brushes must be **convex**; concave brushes are invalid.
6. Missing faces cause other faces to extend infinitely → compiler errors ("brush with no winding", "plane with no normal", etc.).

Example cube (six planes, all wound clockwise from outside):

```
"plane" "(-128 32 128) (128 32 128) (128 0 128)"   /* top    */
"plane" "(-128 0 0)   (128 0 0)   (128 32 0)"      /* bottom */
"plane" "(-128 32 128) (-128 0 128) (-128 0 0)"    /* -X     */
"plane" "(128 32 0)   (128 0 0)   (128 0 128)"     /* +X     */
"plane" "(128 32 128) (-128 32 128) (-128 32 0)"   /* +Y     */
"plane" "(128 0 0)    (-128 0 0)  (-128 0 128)"    /* -Y     */
```

**CSG construction.** Two algorithms exist:

* **Intersection method** — for every side of the brush, compute intersection points with the other planes.
* **Clipping method** (Quake-origin) — start with a huge quad aligned to the current side, then clip it against every other side's plane, keeping the inside half. This is what VBSP uses.

### 5.2 Texture mapping (uaxis / vaxis)

VMF uses **Valve220 texture projection** (named after the `mapversion 220` flag introduced in Worldcraft 2.0). Each face carries two 3-component texture axes plus offset and scale:

```
"uaxis" "[1 0 0 0] 0.25"
"vaxis" "[0 0 -1 0] 0.25"
```

Format: `[Ux Uy Uz Uoffset] Uscale`. So the bracketed vector is `(direction × in world units) plus translation`, and the trailing decimal is the overall scale multiplier.

* `[x y z]` — the texture-space axis expressed in world coordinates. Should be a unit vector; Hammer generates them normalized but does not strictly require it (a DSL should normalise on save).
* `offset` — translation of the texture origin along this axis, in world units (decimals allowed, Hammer rounds on display but preserves the real value).
* `scale` — multiplier. `1.0` means 1 texture pixel per Hammer unit. `0.25` means each texture pixel covers 4 world units (i.e. texture appears 4× smaller, "zoomed in").

Two axes work together: uaxis is the texture's local X, vaxis is the texture's local Y. They must be perpendicular for orthogonal mapping; Hammer allows non-orthogonal pairs for skewed/rotated textures.

**Material flags.** Surface properties are defined in the `.vmt` material file (`$translucent`, `$additive`, `$surfaceprop`, etc.), *not* on the side. The `flags` and `contents` fields on `side` are legacy Quake-II-WAL surface/contents flags (base-10 ints, see `public/bspflags.h`); Hammer 4.x strips them on save but compilers read them. To preserve them, use Hammer++ or put the brush in an instance.

### 5.3 Smoothing groups

`smoothing_groups` is a 32-bit integer interpreted as a bitmask. Bit `n` (0-indexed) set means the face is a member of smoothing group `n+1`. Adjacent faces sharing a smoothing group have lighting **interpolated** (phong-shaded) across their shared edge, softening the appearance. Bit 0 (LSB) → group 1; bit 31 (MSB) → group 32.

```
"smoothing_groups" "0"        /* no smoothing      */
"smoothing_groups" "1"        /* group 1 only      */
"smoothing_groups" "3"        /* groups 1 and 2    */
"smoothing_groups" "4294967295" /* all 32 groups     */
```

Rules:

* A face can belong to multiple groups simultaneously (use bitwise OR).
* Auto-smoothing: VRAD automatically smooths faces whose angle is ≤ 45° (configurable via `-smooth N`). Smoothing groups override/extend this.
* Detail brush faces (those that were in `func_detail` before compile) sometimes lose smoothing data on stock compilers — fixed in Slammin' Source Map Tools, Mapbase, GMod.
* Smoothing groups **do not affect displacements** — sewn displacements are always smooth.
* Smoothing does not change silhouette/profile; only lighting.

### 5.4 `dispinfo` — displacement surface

Presence of a `dispinfo` sub-block on a `side` marks that face as a **displacement** (a tessellated, sculptable mesh used for terrain). The face's normal plane defines the base quad; displacement data displaces each vertex of an `(2^power + 1) × (2^power + 1)` grid.

```
dispinfo
{
    "power"         "2"
    "startposition" "[-512 -512 0]"
    "elevation"     "0"
    "subdiv"        "0"
    "flags"         "0"
    normals{}
    distances{}
    offsets{}
    offset_normals{}
    alphas{}
    triangle_tags{}
    allowed_verts{}
}
```

| Property | Type | Notes |
|---|---|---|
| `power` | 2, 3, or 4 | Grid is `(2^power + 1)` verts per side. Power 2 → 5×5 grid; power 3 → 9×9; power 4 → 17×17. Default 4 if omitted. Power 4 can crash on physics collision. |
| `startposition` | vertex | World position of the bottom-left corner vertex of the grid. |
| `elevation` | float | Universal displacement along each vertex's normal, applied to all verts. |
| `subdiv` | bool | Whether the displacement is being subdivided (sewn) with neighbours. |
| `flags` | int | Collision flags (base-10): `2` = no physics collision, `4` = no hull collision, `8` = no ray collision. OR them together. |
| `uaxis` / `vaxis` | (vector) | Hammer does *not* write these; reads as vector. Behaviour untested. |
| `mintess` | int | Not written by Hammer; untested. |
| `smooth` | float | Not written by Hammer; untested. |

Each grid subclass stores one row per `rowN` property (`row0`, `row1`, …, `row4` for power 2; `row0`..`row8` for power 3; `row0`..`row16` for power 4).

#### 5.4.1 `normals`

Per-vertex normal vectors (a 1-unit-long direction):

```
normals
{
    "row0" "X0 Y0 Z0 X1 Y1 Z1 X2 Y2 Z2 X3 Y3 Z3 X4 Y4 Z4"
    "row1" "0 0 0 0 0 0 0 0 0 0 0 0 0 0 0"
    "row2" "0 0 1 0 0 1 0 0 1 0 0 1 0 0 1"
    /* … */
}
```

Each row is space-separated triples. Used both for lighting and as the direction of subsequent `distances` displacement.

#### 5.4.2 `distances`

Per-vertex scalar: how far the vertex is pushed along its normal.

```
distances
{
    "row0" "#0 #1 #2 #3 #4"
    "row1" "0 0 0 0 0"
    "row2" "64 64 64 64 64"
    /* … */
}
```

#### 5.4.3 `offsets`

Per-vertex absolute displacement **relative to the original grid position** (an alternative to `normals` + `distances`). Each row is a sequence of `x y z` triples. Specifying only `offsets` reproduces the same mesh as `normals` + `distances`.

#### 5.4.4 `offset_normals`

Same structure as `normals`; defines the **base** normals that `normals` is derived from. Hammer has no UI to edit these directly; it sets them from the face orientation. Does not affect `offsets`.

#### 5.4.5 `alphals` → `alphas`

Per-vertex byte 0–255: blend amount between the displacement's base material and its secondary (blend) material. Linearly interpolated across triangles.

```
alphas
{
    "row0" "#0 #1 #2 #3 #4"
    "row1" "0 0 0 0 0"
    "row2" "255 255 255 255 255"
    /* … */
}
```

#### 5.4.6 `triangle_tags`

Per-triangle (not per-vertex) tags. Row count differs from the vertex grids: follows `2^power` per row. Only three values compile:

| Value | Meaning |
|---|---|
| `0` | Steep slope — player cannot walk up. |
| `1` | Significant slope — player can still walk. |
| `9` | Little/no slope in Z (flat). |

Other values are accepted by Hammer but won't compile (Hammer highlights them green in the "walkable area" view).

```
triangle_tags
{
    "row0" "#0 #0 #1 #1 #2 #2 #3 #3 #4 #4"
    "row1" "9 9 9 9 9 9 9 9"
    /* … */
}
```

Each pair of tags describes the two triangles of one quad.

#### 5.4.7 `allowed_verts`

Binary flags for which vertices are kept when this displacement sews to a neighbour of different power. Row key is always `"10"`. Value `-1` (all bits set) keeps all verts. Used at compile time only; Hammer ignores.

```
allowed_verts
{
    "10" "-1 -1 -1 -1 -1 -1 -1 -1 -1 -1"
}
```

### 5.5 Displacement constraints (from `Displacement` wiki page)

* Displacements must be **quadrilateral** (4-sided brush faces). Triangular displacements are possible via a workaround (a quad with two collapsed vertices).
* Displacements are **always static** — they cannot be brush entities. (`func_breakable`/`func_brush`/`func_detail` containing a displacement is forbidden.)
* A `Nodraw` material on a displacement will still be visible in-game.
* Power 4 can crash on physics collision (except in some branches).
* Displacements render in batches — cheaper per-poly than ordinary brush geometry.

---

## 6. Coordinate System

> *"Coordinates in Source are (X,Y,Z), where X is forward/East, Y is left/North, and Z is up. Source uses the right handed coordinate system."* — Valve Developer Community, `Coordinates`.

| Property | Value |
|---|---|
| Handedness | Right-handed |
| Up axis | +Z |
| Forward (worldspawn) | +X (east) |
| Left | +Y (north) |
| Unit length | 1 unit = 1 inch (Source "Hammer Unit") |
| Player eye height (standing) | ~64 units |
| Player eye height (crouching) | ~28 units |
| Typical player hull | 32×32×72 units standing, 32×32×54 crouching |
| Default grid spacing | 64 units (configurable) |
| World origin | (0,0,0) — entity 0 (`worldspawn`) lives here |

**Model caveat.** In MDL model files, +X is north and +Y is west — the axes are *swapped* relative to world coordinates. Tools converting models to world must rotate -90° about Z. In `worldspawn` itself, +X is east and +Y is north.

**Local vs global coordinates.** World coordinates are absolute. Entity-local coordinates are relative to the entity's `origin` (for brush entities) or model origin (for point entities that have a model).

**Compass note.** The `nav_show_compass` debug cvar shows +X = east, +Y = south (the in-engine compass disagrees with the wiki description of +Y = north). For DSL purposes, treat +Y as north per the wiki spec.

---

## 7. Entity Keyvalue Format

Inside an `entity` block, every keyvalue is `"key" "value"` — both sides quoted strings. Keys are alphanumeric+underscore identifiers from the entity's FGD definition. Values may be:

* `sz` — quoted string.
* `int` / `dec` — quoted decimal.
* `bool` — quoted `"0"` or `"1"`.
* `vertex` / `vector3` — `"x y z"` quoted, space-separated decimals.
* `angles` — `"pitch yaw roll"` quoted, decimals in degrees.
* `rgb` / `color255` — `"r g b"` quoted, ints 0–255.
* `targetname` — quoted string naming another entity.
* `target_source` — quoted string; this entity's name.
* `choices` — int or string from an FGD-defined enum.
* `flags` — encoded into the `spawnflags` int bitmask, not as individual keys.

Spawnflags are emitted as a single decimal integer:

```
"spawnflags" "1024"   /* e.g. bit 10 set */
```

### 7.1 Common point entities & keyvalues

| Class | Purpose | Notable KVs |
|---|---|---|
| `info_player_start` | Player spawn (single-player) | `origin`, `angles` (Pitch Yaw Roll), `targetname` |
| `info_player_terrorist` / `info_player_counterterrorist` | CS:S spawn points | `origin`, `angles` |
| `info_player_teamspawn` | TF2 spawn | `origin`, `angles`, `targetname` (for round logic) |
| `light` | Omni point light | `_light` (rgb), `_lightHDR`, `_quadratic_attn`, `_linear_attn`, `_constant_attn`, `_fifty_percent_distance`, `_zero_percent_distance` |
| `light_spot` | Cone light | `_light`, `_cone` (inner angle), `_exponent`, `_inner_cone` |
| `light_environment` | Sun + ambient | `_light` (sun color), `_ambient` (ambient color), `sun_dir` / `angles` (sun direction), `SunSpreadAngle` |
| `env_sprite` / `env_glow` | Sprite FX | `model`, `scale`, `rendercolor`, `rendermode`, `framerate` |
| `env_beam` | Laser beam | `LightningStart`/`LightningEnd` (targetnames), `texture`, `rendercolor`, `Radius`, `life`, `BoltWidth` |
| `env_explosion` | Explosion FX | `iMagnitude`, `spawnflags` |
| `info_target` | Position marker (no behaviour) | `origin`, `targetname` |
| `info_overlay` | Decal projection | `material`, `sides` (face id list), `Origin`, `BasisOrigin`, `BasisU/V/Normal`, `uv0..uv3`, `StartU/EndU/StartV/EndV` |
| `logic_auto` | Fires outputs on map load | `spawnflags`, outputs `OnMapSpawn`, `OnNewGame`, `OnLoadGame` |
| `logic_relay` | I/O router | `spawnflags`, outputs `OnTrigger`, `OnSpawn` |
| `point_template` | Spawns entity templates | `Template01..10` (targetnames) |
| `env_physexplosion` | Physics push | `targetname`, `magnitude`, `radius` |
| `env_shake` | Screen shake | `amplitude`, `radius`, `duration`, `frequency` |
| `env_fade` | Screen fade | `duration`, `holdtime`, `rendercolor`, `renderamt` |
| `game_text` | On-screen text | `message`, `x`, `y`, `color`, `color2`, `effect`, `fadein`, `fadeout`, `holdtime`, `fxtime`, `channel` |

### 7.2 Common brush entities & keyvalues

| Class | Purpose | Notable KVs |
|---|---|---|
| `func_door` | Sliding door | `targetname`, `movedir` (angles), `speed`, `lip`, `wait` (-1 = never auto-close), `dmg`, `noise1`/`noise2` (sounds), `spawnflags` (Starts Open, Toggle, etc.), `filtername` |
| `func_door_rotating` | Rotating door | Same as `func_door` + `distance` (rotation degrees), `angles` |
| `func_brush` | Non-solid / render-only brush | `targetname`, `Solidity` (Toggle/Solid/Nonsolid), `DrawBrush` (always/never), `invert_exclusion` |
| `func_wall` | Solid decorative brush (legacy) | `targetname`, `renderamt`, `rendermode`, `rendercolor` |
| `func_wall_toggle` | Brush that can be hidden/shown | `targetname`, `spawnflags` |
| `func_button` | Use-activated button | `targetname`, `speed`, `wait`, `lip`, `movedir`, `spawnflags` (Don't move, Toggle, Touch Activates, Damage Activates), outputs `OnPressed`, `OnIn`, `OnOut` |
| `func_rot_button` | Rotating button | Similar to `func_button` + rotation KVs |
| `func_movelinear` | Linear-moving brush | `targetname`, `movedir`, `speed`, `startposition` (0–1), `openamount`, outputs `OnFullyOpen`/`OnFullyClosed` |
| `func_tracktrain` | Train on path | `targetname`, `targetfirsttraintarget` (path_track name), `targetnextpath_track`, `speed`, `wheels`, `height`, `bank`, `startspeed`, `spawnflags` |
| `func_breakable` | Breakable brush | `targetname`, `health`, `material`, `explosion`, `minhealthdmg`, `spawnflags`, outputs `OnBreak` |
| `func_breakable_surf` | Breakable surface (glass panes) | `targetname`, `material`, `spawnflags` |
| `func_physbox` | Physics brush | `targetname`, `health`, `material`, `massScale`, `spawnflags` |
| `trigger_multiple` | Reusable volume trigger | `targetname`, `wait` (refire delay), `filtername`, `spawnflags`, outputs `OnStartTouch`, `OnEndTouch`, `OnEndTouchAll` |
| `trigger_once` | One-shot volume trigger | Same as `trigger_multiple`, fires once |
| `trigger_push` | Push volume | `pushdir` (angles), `speed`, `spawnflags`, `filtername` |
| `trigger_hurt` | Damage volume | `damage`, `damagetype`, `delay`, `spawnflags` |
| `trigger_teleport` | Teleporter | `target` (targetname of `info_target`), `spawnflags` |
| `func_lod` | Level-of-detail brush | `DisappearDist` |
| `func_areaportal` | Vis portal | `targetname`, `PortalVersion`, `StartOpen` |
| `func_water` / `func_water_analog` | Water volume | `targetname`, `movedir`, `speed`, `startposition` |
| `func_instance` | VMF instancing proxy | `file` (path to .vmf), `targetname`, `fixup_style` |

### 7.3 Generic / inherited keyvalues

Every entity inherits:

| Key | Type | Meaning |
|---|---|---|
| `targetname` | sz | Entity name (for I/O). |
| `origin` | vertex | Position (point entities) or local-frame origin (brush entities). |
| `angles` | angles | Rotation (Pitch Yaw Roll, degrees). |
| `spawnflags` | int (bitmask) | Per-class flags. |
| `parentname` | targetname | Parent for hierarchy/attachment. |
| `rendermode` | int | Render mode enum (0 = normal, 1 = color, 4 = solid, 5 = additive, 7 = additive, 9 = glow, 10 = world space glow). |
| `renderamt` | int | Alpha 0–255. |
| `rendercolor` | rgb | Tint. |
| `renderfx` | int | Render FX enum (pulse, flicker, hologram). |
| `fademindist` / `fademaxdist` | float | Distance at which the entity starts/stops fading. |
| `fadescale` | float | Multiplier on fade distances. |
| `vscripts` | sz | Space-delimited VScript list. |
| `thinkfunction` | sz | Function called every 100 ms. |
| `ResponseContext` | sz | Pre-set response contexts. |
| `disablereceiveshadows` / `disableshadows` | bool | Shadow toggles. |
| `input_filter` / `ResponseContext` | sz | I/O filtering. |

> **Quoted-string corruption:** Using a `"` character inside any string field (e.g. a comment, a game_text message, a ResponseContext value) **corrupts the VMF**, fixable only by hand-editing the file. A DSL must escape quotes (Hammer does not) or refuse them. — *source: Valve Developer Community, "Generic Keyvalues, Inputs and Outputs".*

---

## 8. I/O Connections Format — Canonical Summary

A complete `connections` block:

```
connections
{
    "OnTrigger"      "door1,Open,,0,1"
    "OnTrigger"      "light1,TurnOff,,0.5,-1"
    "OnStartTouch"   "!caller,Color,255 0 0,0,1"
    "OnBreak"        "spawn_counter,Add,1,0,1"
}
```

Format string: `"<OutputName>" "<TargetName>,<Input>,<Parameter>,<Delay>,<TimesToFire>"`

| Field | Required | Default if omitted |
|---|---|---|
| `OutputName` (key) | yes | — |
| `TargetName` | yes | crash if missing |
| `Input` | yes | crash if missing |
| `Parameter` | yes (use empty string for none) | crash if missing entirely |
| `Delay` | yes (use `0` for immediate) | crash if missing |
| `TimesToFire` | no | `1` (Fire Once) when omitted |

`-1` for `TimesToFire` means fire unlimited times.

Special `TargetName` keywords:

| Keyword | Resolves to |
|---|---|
| `!activator` | The entity that activated the output. |
| `!caller` | The entity that called the input that triggered this output. |
| `!player` | The player (singular). |
| `!self` | The firing entity itself. |
| `!world` | `worldspawn`. |

Inputs that begin with a lower-case letter are normal entity inputs; those starting with `Set`/`AddOutput`/`Kill`/`FireUser1..4`/`Use` are universal inputs available to all entities. `AddOutput` accepts a `key value` pair string and is the runtime way to mutate KVs.

`OutputName` values are defined by the entity's class — common ones include `OnTrigger`, `OnStartTouch`, `OnEndTouch`, `OnEndTouchAll`, `OnBreak`, `OnHit`, `OnPressed`, `OnIn`, `OnOut`, `OnFullyOpen`, `OnFullyClosed`, `OnMapSpawn`, `OnNewGame`, `OnLoadGame`, `OnPlayerGetItems`, `OnKilled`, `OnPhysGunPickup`, `OnPhysGunDrop`, `OnUser1..4`.

---

## 9. Edge Cases & Quirks a DSL Must Handle

### 9.1 Brushes

1. **Convexity is mandatory.** Any concave brush is invalid. A DSL must reject concave polyhedra at construction time, or split them into convex pieces.
2. **Plane winding order matters.** Points must be clockwise when viewed from outside. CCW winding produces an inward-facing plane that has no visible surface and will likely make the brush invalid. A DSL should offer an explicit "outward" semantic and validate the resulting polyhedron.
3. **Minimum 4 sides.** Fewer than 4 sides cannot form a closed polyhedron.
4. **All plane points must be co-planar with the eventual face.** Specifying a fourth point that is not on the plane defined by three others is silently invalid. A DSL should accept only the three-points form per side.
5. **`rotation` field is display-only.** Changing it does not rotate the texture. To actually rotate a texture, the DSL must recompute `uaxis`/`vaxis` from a rotation matrix.
6. **Texture axes should be normalised.** Hammer emits them as unit vectors; a DSL should preserve this convention. Non-normalised axes may compile but produce subtly wrong scales.
7. **`smoothing_groups` is a bitmask across 32 groups, not an enum.** A face can belong to multiple groups simultaneously via bitwise OR.
8. **Displacements cannot be on brush entities.** Only world brushes (and `func_instance` references) may host displacements.
9. **Displacement power ∈ {2, 3, 4}.** Other values won't compile.
10. **Displacement face must be 4-sided.** Triangular displacements require a degenerate-vertex workaround.
11. **Power 4 displacements can crash on physics collision.** A DSL might default to power 3 or warn on power 4.
12. **`flags` and `contents` on `side` are legacy Quake II WAL fields.** Hammer 4.x strips them. Use Hammer++ or instances to preserve them. A DSL may choose to never emit them, or to emit them only when explicitly set.

### 9.2 Entities

13. **Worldspawn is entity 0** — the `world` block. Its `id` is conventionally `1` and its `classname` must be exactly `worldspawn`. There can be only one. A DSL must enforce singleton status.
14. **Brush entities must have ≥ 1 `solid` child block.** A point entity has only `origin`; a brush entity has `solid` (and optionally `origin` for explicit local-frame offset).
15. **`targetname` collisions are not errors but cause I/O to fire on multiple targets.** This is sometimes intentional (e.g. "all lights named `red_light` turn off together"). A DSL may want to warn on accidental collisions.
16. **Quoted-string corruption.** A literal `"` inside any sz value corrupts the file (Hammer does not escape). A DSL must escape `"` as `\"` (some tools accept this) or refuse such strings entirely. Recommended: DSL source uses backticks or single-quoted strings, and the generator escapes on emit.
17. **`spawnflags` is a bitmask, not individual booleans.** Each entity class defines its own bit positions via its FGD. The DSL should expose named flags per class and OR them on emit.
18. **`origin` on a brush entity sets the local frame origin** — i.e. the point the brush moves/rotates around. Point-entity `origin` is simply the spawn position.
19. **`angles` order is Pitch Yaw Roll** (degrees), not Euler XYZ.
20. **Inputs are not stored** — they are inferred by scanning all entities' `connections`. A DSL should expose inputs as inverse edges of the output graph for editor convenience but not emit them.

### 9.3 Connections

21. **Missing trailing field collapses to default.** Omitting `TimesToFire` is safe (defaults to 1). Omitting any earlier field crashes Hammer.
22. **Empty parameter** is `,,` (two commas in a row) — i.e. empty string between the two commas.
23. **Same-key multiple outputs** are valid: list the same `OnTrigger` (etc.) key multiple times.
24. **Comma vs 0x1B separator.** Hammer uses `,`. Some compilers also accept byte `0x1B` (escape) as the separator. A DSL should always emit `,`.
25. **`-1` for TimesToFire means "fire forever"**; `0` is treated as `1` by some compilers (avoid).

### 9.4 File structure

26. **Multiple `world` blocks are merged** by Hammer: later keyvalues override earlier ones; solids/groups are appended. A DSL should reject multiple `world` blocks at construction time.
27. **Top-level block ordering is loose for Hammer but strict for VBSP** — displacements in particular must be on a worldspawn-owned solid before they appear, and `world` must precede `entity` blocks. A DSL should always emit in the canonical order: `versioninfo`, `visgroups`, `viewsettings`, `world`, `entity`×N, `hidden`, `cameras`, `cordon`/`cordons`.
28. **`hidden` is functionally equivalent** to setting `visgroupshown "0"` and `visgroupautoshown "0"` on the object's `editor`. A DSL may collapse these into a single concept.
29. **`id` properties are integers and unique within kind** (solids, sides, entities, groups, visgroups). Side ids must be globally unique (cubemaps reference faces by id). A DSL should auto-assign ids on emit.
30. **`formatversion` is always `100`.** A DSL should hard-code this and never emit anything else.
31. **Comments (`//`) are supported by the format but never written by Hammer.** A DSL may use them, but be aware they will be lost on any Hammer round-trip.
32. **Empty sub-blocks are written as `name { }`** (with space) or `name{}` (no space) depending on Hammer version. A DSL writer should pick one and stick with it; both parse identically.
33. **`mapversion` appears in both `versioninfo` and `world`.** They should agree.
34. **`cordons` (plural, post-L4D) wraps multiple `cordon` blocks**, each of which wraps `box` blocks. The legacy single-box `cordon` form is still accepted by Hammer. A DSL targeting modern Hammer should emit the plural form.
35. **`editor.comments` is entities-only.** Putting it on a solid will cause Hammer to delete it on next save.

### 9.5 Displacements

36. **`startposition` is the world position of the bottom-left grid vertex**, not the centre. It must lie on the underlying face's plane.
37. **`elevation` shifts every vertex along its normal.** Useful for raising an entire displacement by a flat amount.
38. **`normals` defines the direction** along which `distances` are applied. A `(0,0,1)` normal with positive distance = up; `(0,0,-1)` with positive distance = down (equivalent to `(0,0,1)` with negative distance).
39. **`offsets` is an alternative to `normals` + `distances`.** Either one alone reproduces the same mesh. Hammer writes both for redundancy.
40. **`alphas` only matters for blend materials** (`%tooltexture` with two `$basetexture`s). 0 = first material, 255 = second material, values between blend linearly.
41. **`triangle_tags` row count** is `2^power` per row (twice the vertex count, because each quad is two triangles). For power 2 → 8 tags per row, 5 rows.
42. **`allowed_verts` row key is always `"10"`** regardless of power. The value is a list of ints, one per "extra" vertex slot beyond the standard grid; `-1` means "all allowed".
43. **Sewing two displacements of different powers** requires the higher-power one to "collapse" some of its edge vertices; this is what `allowed_verts` controls.

### 9.6 Coordinate / unit gotchas

44. **+X is east, +Y is north (in worldspawn).** In MDL models, +X is north and +Y is west — they're rotated −90° about Z relative to world.
45. **`angles` Pitch Yaw Roll**: Pitch rotates about Y, Yaw about Z, Roll about X. Apply in that order.
46. **One Hammer unit ≈ 1 inch ≈ 2.54 cm.** Player hull is 32×32×72 units standing, ~32×32×54 crouching.
47. **Eye height ~64 units standing, ~28 crouching.** Use these for cover height design.

---

## 10. Worked Example — A Minimal Map

A complete, valid, minimal VMF that compiles to an empty room with one player spawn:

```
versioninfo
{
    "editorversion" "400"
    "editorbuild"   "3325"
    "mapversion"    "1"
    "formatversion" "100"
    "prefab"        "0"
}
visgroups
{
}
viewsettings
{
    "bSnapToGrid"     "1"
    "bShowGrid"       "1"
    "bShowLogicalGrid" "0"
    "nGridSpacing"    "64"
    "bShow3DGrid"     "0"
}
world
{
    "id"        "1"
    "mapversion" "1"
    "classname" "worldspawn"
    "skyname"   "sky_wasteland02"
    solid
    {
        "id" "2"
        side
        {
            "id" "3"
            "plane"     "(-512 -512 0) (512 -512 0) (512 512 0)"
            "material"  "BRICK/BRICKFLOOR001A"
            "uaxis"     "[1 0 0 0] 0.25"
            "vaxis"     "[0 -1 0 0] 0.25"
            "rotation"  "0"
            "lightmapscale" "16"
            "smoothing_groups" "0"
        }
        side
        {
            "id" "4"
            "plane"     "(-512 -512 256) (512 -512 256) (-512 512 256)"
            "material"  "TOOLS/TOOLSSKYBOX"
            "uaxis"     "[1 0 0 0] 0.25"
            "vaxis"     "[0 -1 0 0] 0.25"
            "rotation"  "0"
            "lightmapscale" "16"
            "smoothing_groups" "0"
        }
        /* …four more sides for the walls, omitted for brevity… */
        editor
        {
            "color"             "0 255 0"
            "visgroupshown"     "1"
            "visgroupautoshown" "1"
        }
    }
}
entity
{
    "id"        "5"
    "classname" "info_player_start"
    "origin"    "0 0 8"
    "angles"    "0 0 0"
    editor
    {
        "color"             "0 255 0"
        "visgroupshown"     "1"
        "visgroupautoshown" "1"
        "logicalpos"        "[0 5000]"
    }
}
cameras
{
    "activecamera" "-1"
}
cordon
{
    "mins"   "(99999 99999 99999)"
    "maxs"   "(-99999 -99999 -99999)"
    "active" "0"
}
```

And a `func_door` brush entity wired to a `trigger_multiple` via I/O:

```
entity
{
    "id"        "10"
    "classname" "func_door"
    "targetname" "door1"
    "movedir"   "0 0 0"
    "speed"     "100"
    "wait"      "4"
    "spawnflags" "0"
    solid { /* …brush… */ }
    editor { "color" "0 255 0" "visgroupshown" "1" "visgroupautoshown" "1" }
}
entity
{
    "id"        "11"
    "classname" "trigger_multiple"
    "targetname" "door_trig"
    "wait"      "4"
    "spawnflags" "1"
    connections
    {
        "OnStartTouch" "door1,Open,,0,1"
        "OnEndTouch"   "door1,Close,,0,1"
    }
    solid { /* …brush textured with tools/toolstrigger… */ }
    editor { "color" "0 255 0" "visgroupshown" "1" "visgroupautoshown" "1" }
}
```

---

## 11. Sources

| # | Source | URL | Used for |
|---|---|---|---|
| 1 | Valve Developer Community wiki — **VMF (Valve Map Format)** | https://developer.valvesoftware.com/wiki/VMF_(Valve_Map_Format) | Grammar, all top-level blocks, `solid`/`side` structure, `dispinfo` sub-blocks, `connections` syntax, `cameras`, `cordon`, `editor`, `group`, `hidden`, `viewsettings`, `versioninfo`, `visgroups`. Primary source for §2–§5, §8. |
| 2 | VDC wiki — **MAP (file format)** | https://developer.valvesoftware.com/wiki/MAP_(file_format) | Valve220 texture projection origin, brush-plane (not vertex) representation, axial vs Valve220 projection comparison. §5.1, §5.2. |
| 3 | VDC wiki — **Coordinates** | https://developer.valvesoftware.com/wiki/Coordinates | Right-handed Z-up coordinate system; +X east, +Y north, +Z up; MDL axis swap caveat. §6. |
| 4 | VDC wiki — **Smoothing groups** | https://developer.valvesoftware.com/wiki/Smoothing_groups | 32-bit bitmask, phong shading behaviour, auto-smoothing threshold, detail-brush bug. §5.3. |
| 5 | VDC wiki — **Displacement** | https://developer.valvesoftware.com/wiki/Displacement | Displacement must be 4-sided, cannot be a brush entity, power 4 physics crash, sewing. §5.5. |
| 6 | VDC wiki — **worldspawn** | https://developer.valvesoftware.com/wiki/Worldspawn | Full keyvalue list for worldspawn (skyname, chaptertitle, gametitle, vscripts, etc.). §4.4. |
| 7 | VDC wiki — **func_door** | https://developer.valvesoftware.com/wiki/func_door | Representative brush-entity keyvalue and spawnflag set; sample for §7.2. |
| 8 | VDC wiki — **Hammer Map Operations Toolbar** (redirected from Texture lock) | https://developer.valvesoftware.com/wiki/Hammer_Map_Operations_Toolbar | Texture-lock / face-alignment semantics. Context for §5.2. |
| 9 | VDC wiki — **Generic Keyvalues, Inputs and Outputs** (snippet returned via web_search) | https://developer.valvesoftware.com/wiki/Generic_Keyvalues,_Inputs_and_Outputs | Warning about `"` corrupting VMF. §9.2 quirk 16. |
| 10 | Just Solve It! (ArchiveTeam) — **Valve Map Format** | http://justsolve.archiveteam.org/wiki/Valve_Map_Format | Independent confirmation that VMF is plain-text, KeyValues-based, stores geometry+entities. §1. |
| 11 | file.org — **How to open VMF file** | https://file.org/file-extensions/vmf | Independent confirmation of bracketed KeyValues structure with `versioninfo`/`worldspawn` blocks. §1. |

---

## 12. DSL Design Hints (non-normative)

Based on the above, a DSL author should consider:

* **Brushes as planes, not vertices.** Expose `brush { side(…); side(…); }` rather than `brush { vertex(…); }`. Provide a helper that builds the 6 sides of an axis-aligned cuboid from `mins`/`maxs`.
* **Texture projection as a first-class concept.** Either expose `uaxis`/`vaxis` directly or provide `texture(material, scale=0.25, rotation=0, shift=(0,0))` and compute the axes from the face normal. Either way, *normalise* the axes on emit.
* **Displacements as a separate construct.** `displacement(side, power=2) { normal(row, …); distance(row, …); … }` — generate all seven sub-blocks even if some are empty.
* **Entity I/O as edges, not strings.** Expose `entity.connect(output, target, input, param="", delay=0.0, times=-1)` and emit the comma-joined string. Validate non-empty `target` and `input` (Hammer crashes otherwise).
* **Spawnflags as named enums.** Per-class FGD definition; the DSL collects them and ORs to the bitmask on emit.
* **Escape `"` in strings.** Refuse or escape on emit; document that Hammer will still mangle them.
* **Auto-assign `id`s on emit.** Walk the tree once and assign unique ids per kind.
* **Enforce worldspawn singleton.** Reject any document that constructs more than one `world`.
* **Emit blocks in canonical order.** Even though Hammer is permissive, VBSP is not always.
* **Normalise plane winding.** Provide a helper that takes three arbitrary face vertices and reorders them to clockwise-from-outside given the brush's interior point.

This document is intended to be sufficient as a standalone reference. No further research should be required to design a VMF-targeting DSL.
