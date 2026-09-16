# MapDSL — A Domain-Specific Language for the Valve Map Format (VMF)

**Document type:** Language design specification (synthesis).
**Sources:** Synthesised from six prior research artefacts in this directory:
`vmf_spec.md`, `existing_dsls.md`, `llm_dsl_design.md`, `brush_geometry.md`,
`scatter_physics.md`, and `preview_assets.md`.

The document covers the core language (§1–§11, §20 Appendices A–H) plus six
feature sections built on the Hammer++ Sprinkle/Physics and preview/asset-
validation research (§13–§19):

- **§13 Multi-Grid Systems** — named sub-grids (`grids { default; structure; detail; micro }`)
- **§14 Face and Surface Referencing** — named-face refs (`wall1.top`, `wall1.face[2]`, etc.)
- **§15 Surface Placement** — UV / barycentric / displacement placement primitives
- **§16 Scatter (Prop Scattering)** — Hammer++ Sprinkle Tool equivalent
- **§17 Physics Simulation and Baking** — Hammer++ Physics Tool equivalent
- **§18 Preview Rendering** — flat-color preview PNG generation for vision LLMs
- **§19 Asset Validation** — material/model/sound/entity validation against the target game

All additions are backwards-compatible with the core grammar. The Appendix F
reserved-keyword list and Appendix G EBNF cover the full language. A worked
example (Example 6) demonstrates scatter + physics + preview combined.

---

## 1. Executive Summary

**MapDSL** is a compact, LLM-friendly, feature-complete text domain-specific language that
compiles to the **Valve Map Format (VMF)** — the plain-text "source code" format consumed by
Valve's Hammer Editor and the Source 1 engine compilation pipeline (VBSP → VVIS → VRAD → BSP).

### 1.1 Why it exists

VMF is verbose, error-prone, and hostile to programmatic generation. A single 256×256×128
brush with six faces costs ~50 lines of KeyValues text and requires the author to maintain
globally-unique integer IDs, hand-construct `uaxis`/`vaxis` texture projection vectors, and
encode entity I/O as comma-separated strings (`"OnTrigger" "door1,Open,,0,-1"`). When an LLM
is asked to produce a VMF file, the failure rate on each of these elements is high: integer
ID drift across a long generation, uaxis/vaxis math errors, comma-counting errors in I/O
strings, plane winding errors that invert faces.

MapDSL replaces this with:

- **Brush primitives** (`box`, `wedge`, `cylinder`, `stairs`, `arch`, …) that compile to the
  correct plane-point triples with correct winding order.
- **Named references** (`entity "door1" func_door { … }`) instead of integer IDs. The
  compiler assigns IDs at emit time.
- **First-class entity I/O** (`output OnPressed -> door1.Open() after 0.1s`) instead of
  comma-separated strings.
- **QOL helpers** (`hollow()`, `subtract()`, `mirror()`, `array()`, `fit()`, `align`)
  that compile to multiple brushes or to the correct texture axes.
- **Defaults** for all optional fields (a face with no `mat` defaults to
  `tools/toolsnodraw`, a brush with no `align` defaults to `world` alignment, etc.).
- **Comments that survive** — `//` line comments are preserved through the compile step
  (they are stripped by Hammer on round-trip, but MapDSL re-inserts them on each compile).

### 1.2 What it compiles to

MapDSL is a **write-side authoring format only**. It does not round-trip arbitrary VMF
files — round-tripping through Hammer is the responsibility of native VMF tools such as
ValveVMF. MapDSL compiles 1:1 onto the VMF KeyValues tree:

| MapDSL construct | VMF block(s) emitted |
|---|---|
| `mapdsl` header | `versioninfo`, `viewsettings`, empty `visgroups` |
| `sky "name"` / world keyvalues | `world` block (the worldspawn singleton) |
| `brush "name" { … }` | `solid { id … side{…}… editor{…} }` |
| `entity "name" classname { … }` | `entity { id classname … solid{…} editor{…} }` |
| `output Out -> tgt.In()` | `connections { "Out" "tgt,In,,0,1" }` |
| `displacement "name" { … }` | `side { … dispinfo { … } }` (on the base face) |
| `group "name" { … }` | `group { id editor{…} }` plus child editor groupids |
| `camera at x y z look x y z` | `cameras { activecamera camera{…} }` |
| `cordon (min) (max)` | `cordons { cordon { box {…} } }` |

The compiler also auto-emits the editor-bookkeeping blocks (`versioninfo`, `viewsettings`,
`cameras`, `cordons`) that an LLM should never have to track.

### 1.3 Design philosophy in one sentence

> **MapDSL is a thin, familiar, brace-and-keyword variant of VMF whose grammar is small
> enough to be expressed in < 200 EBNF rules — small enough for grammar-constrained
> decoding to drive LLM generation to near-100% syntactic reliability.**

---

## 2. Design Goals

| # | Goal | How MapDSL achieves it |
|---|---|---|
| G1 | **Compact and token-efficient** vs raw VMF | Brush primitives collapse 18 numbers (6 planes × 3 points) into 4 numbers (`box min max`); bare keys, bare numbers, space-separated coordinates; line-per-item lists for long lists; first-class I/O replaces comma-strings. Measured target: 3–5× token reduction vs equivalent VMF. |
| G2 | **LLM-friendly** (easy for AI to read/write/generate) | Brace-delimited blocks (avoid indentation drift); regular LL(1) grammar; tiny closed vocabulary of keywords; defaults for all optional fields; named references (no integer IDs); few-shot-friendly examples ship with the spec. |
| G3 | **Feature-complete** vs VMF | Every VMF block has a MapDSL counterpart: world, entity, solid, side, dispinfo, connections, cameras, cordons, visgroups, group, editor, hidden, versioninfo, viewsettings. |
| G4 | **QOL helpers** for common tasks | 17 brush-construction helpers (`box`, `wedge`, `cylinder`, `polyhedron`, `extrude`, `revolve`, `stairs`, `arch`, `hollow`, `subtract`, `intersect`, `union`, `mirror`, `array`, `translate`, `rotate`, `scale`); 6 texture helpers (`align fit/world/face`, `justify L/R/T/B/C`, `lock`); 4 placement helpers (`at`, `on face N of`, `in trigger near`); auto-ID assignment; auto-naming. |
| G5 | **Human-readable** for map designers | Braces + `key = value` is the most-familiar block syntax to programmers; whitespace-permissive; comments everywhere; named brushes instead of `solid "id" "4123"`. |

### 2.1 Non-goals

- MapDSL does **not** aim to round-trip arbitrary VMF files (use ValveVMF for that).
- MapDSL does **not** target Source 2 / VMAP (a future KV3-targeting variant is out of scope).
- MapDSL does **not** support every legacy Quake-II WAL field (`contents`, `flags` on
  `side`) — Hammer 4.x strips them anyway; they can be re-added via an explicit escape.
- MapDSL does **not** support GoldSrc `.map` or `.rmf` — only Source 1 VMF.

---

## 3. Syntax Design — The Core Decision

This section resolves the explicit conflict between the LLM-design research (which
recommends **indentation-based + bare keys**, citing token efficiency and the unmatched-brace
failure mode) and the existing-DSLs research (which recommends **braces + `key = value;`**,
citing the indentation-drift failure mode in long files and UDMF/TSCN as production
precedent).

### 3.1 The conflict

| Question | LLM-design doc says | Existing-DSLs doc says |
|---|---|---|
| Block delimiters | Indentation (Python/YAML). Token-efficient, avoids unmatched `}`. | Braces `{}`. Avoids indentation drift; UDMF/TSCN precedent. |
| Key format | Bare identifiers, no quotes. | Bare identifiers, no quotes. |
| List format | Line-per-item, no brackets. | Line-per-item for long, `[a b c]` for short. |
| Coordinate format | `x y z` bare triple. | `x y z` bare triple. |
| Comments | `#` for full-line, `//` for trailing. | `//` only (matches VMF prior). |

The two documents agree on keys, lists, and coordinates. They disagree on **block
delimiters** and on **comment syntax**. Both cite "arXiv 2024" papers but arrive at opposite
conclusions about which failure mode is more severe.

### 3.2 Decision: braces + `key = value` (UDMF/TSCN-style)

**MapDSL uses brace-delimited blocks** `{ … }` with `key = value` lines inside. This is
the syntax of UDMF (Universal Doom Map Format, in production use since 2010) and Godot
`.tscn` (in production use since 2014). Both formats were designed for human authoring
and have demonstrated robustness across millions of lines.

### 3.3 Justification

The decision is grounded in five concrete reasons drawn from the research:

**R1. MapDSL files are large.** A real Source map has 1,000–10,000 brushes; a MapDSL file
representing one is 2,000–20,000 lines. The "inconsistent indentation" failure mode
(arXiv 2024 — "Fixing Code Generation Errors for LLMs") **grows linearly with file
length**: every additional indented line is one more chance for the model to drift one
column. Braces are immune to this failure mode because a `}` token unambiguously ends a
block regardless of surrounding whitespace.

**R2. MapDSL inherits the VMF training prior.** Every LLM that has seen VMF in
pre-training has seen brace-delimited `name { "key" "value" }` trees. MapDSL's braces
activate that prior; indentation-based syntax would require the model to override it.

**R3. Braces compose with `key = value;` without ambiguity.** The UDMF/TSCN style
`blockname { key = value; key = value; }` is locally parseable: each line is a complete
statement, the `}` terminates the block, and there is no need for the model to remember
indentation state from 200 lines earlier.

**R4. Brace languages have measurably fewer structural errors in long files.** The
arXiv 2024 "Fixing Code Generation Errors" study finds that
the top error in Python-style indentation languages is "inconsistent indentation", while
the top error in C-style brace languages is "missing closing brace" — but the latter
occurs far less frequently per kilobyte because brace mismatches are visually obvious
and the model can self-correct by emitting a balancing `}`. Indentation errors are
invisible until parse time.

**R5. Token efficiency is recoverable elsewhere.** The 10–15% token savings claimed for
indentation vs braces is small compared to the savings from brush primitives, named
references, and first-class I/O (which together reduce token count by 70–80% vs raw
VMF). The reliability gain in long files is worth the small token cost.

### 3.4 Trade-offs acknowledged

- **Cost:**~3–5 extra tokens per block (`{` + `}` + indentation context).
- **Mitigation:** We compensate with bare keys, bare numbers, bare identifiers, space-
  separated coordinate triples, and line-per-item long lists. The net token reduction vs
  raw VMF is still 3–5×.
- **Hybrid escape:** For very long, flat lists (e.g. 100+ displacement vertex rows), we
  allow line-per-item form **without** leading `-` markers to reduce token count further.

### 3.5 Comment syntax: `//` line comments only

MapDSL uses `//` for line comments (both full-line and trailing), matching the VMF and
Quake MAP training prior. `#` is reserved for entity targetname prefixes (`!player`,
`!self`) and could be confused with `#RRGGBB` color literals. Block comments (`/* … */`)
are **prohibited** because they require bracket-matching across many lines (a known LLM
failure mode — see LLM-design §3 anti-patterns).

### 3.6 Syntax summary table

| Element | Syntax | Example |
|---|---|---|
| Block open | `keyword name? {` | `brush "wall1" {` |
| Block close | `}` (on its own line, indentation-agnostic) | `}` |
| Key/value line | `key = value` (no trailing `;` required) | `origin = 0 0 64` |
| String value | `"…"` (double-quoted; embed `"` via `\"` — see §3.7) | `mat = "BRICK/BRICKWALL031B"` |
| Number value | Bare numeric | `speed = 100` |
| Identifier value | Bare alphanumeric_underscore | `targetname = door_01` |
| Boolean | `true` / `false` | `spawnflags = StartsOpen` |
| Coordinate triple (in keyvalue context) | Bare `x y z` | `origin = 128 64 32` |
| Coordinate triple (in shape-arg context) | Parenthesized `(x y z)` | `box (0 0 0) (256 256 128)` |
| Vector axis | `[x y z offset] scale` (Valve 220 form) | `uaxis = [1 0 0 0] 0.25` |
| Color | `#RRGGBB` hex | `_light = #FFE3BB` |
| Inline list (short) | `[a b c]` space-separated | `smooth = [1 2 3]` |
| Long list | Line-per-item | see §4.4 below |
| Comment (full-line) | `//` at start of line | `// a comment` |
| Comment (trailing) | `//` after a value | `mat = "X" // default` |
| Variable interpolation | `$name` (bare arithmetic allowed — see §4.16.1) | `mat = $wall_mat` |
| Expression | `expr(…)` (function form; optional alias) | `height = expr($count * 16)` |
| I/O connection | `output Out -> tgt.In(params) after Xs fire N` | see §8 |
| Namespace separator | `.` | `door_01.Open()` |

### 3.7 Coordinate formatting rule (canonical)

**Coordinates appear in two distinct contexts with different syntax:**

| Context | Syntax | Example | Reason |
|---|---|---|---|
| **Shape-function arguments**| Parenthesized `(x y z)`, components space-separated (NEVER comma-separated) | `box (-256 -256 -8) (256 256 0)` | A shape function takes one or more coordinate triples as positional args; parens disambiguate the triples from the function name and from each other. |
| **Keyvalue values**| Bare `x y z` (no parens) | `origin = 0 0 64` | A keyvalue takes a single value; the triple is parsed as a `coord` token. Parens would be redundant. |

**This rule is universal.** Every worked example in §10 follows it. Specifically:

- `box (min_x min_y min_z) (max_x max_y max_z)` — two parenthesized triples, space-separated.
  Never `box(min_x, min_y, min_z, max_x, max_y, max_z)` (comma form is **rejected**).
  Never `box (-256, -256, -8) (256, 256, 0)` (commas inside parens are **rejected**).
- `cylinder (cx cy cz) radius R height H segments N axis = A` — center is parenthesized; kwargs are bare.
- `origin = x y z` — bare triple.
- `angles = P Y R` — bare triple (interpreted as angles by FGD type inference).

**Rationale:** LLMs that have seen VMF will already expect bare `x y z` triples in
keyvalues. The parens for shape-args are required to disambiguate multi-arg shapes
(`box` takes 2 triples, `cylinder` takes 1 triple + N scalars). Mixed comma-form would
introduce an LLM-confusing ambiguity.

**Coordinate slots admit `expr`.** Each `x`/`y`/`z` slot in either form may be a
bare number or an arithmetic expression (including `$var` interpolation and
infix arithmetic — see §4.16.1). This lets authors write
`box (-$room_w $room_w 0) ($room_w $room_w + 8 $ceil_h)` and have the
compiler evaluate each slot at compile time. The EBNF `coord` production
admits `expr` in each slot; the bare-arithmetic form is preferred over the
`expr(...)` wrapper (which remains available as a syntactic alias).

### 3.8 String escaping

Double-quoted strings use `\"` to embed a literal `"` character. The compiler emits the
escaped `\"` into the VMF (Hammer accepts `\"` in string values per vmf_spec §9.2 quirk
16's recommended workaround). Example:

```
entity "intro_text" game_text {
  message = "He said \"hello\" to the player."    // emits "message" "He said \"hello\" to the player."
}
```

Supported escapes: `\"` (literal quote), `\\` (literal backslash), `\n` (newline),
`\t` (tab). All other `\X` sequences are passed through verbatim (the backslash is
preserved in the emitted VMF, matching Hammer's behaviour).

---

## 4. Language Reference

This section is the formal language reference. It defines every construct the parser must
accept and every construct the compiler must emit.

### 4.1 File structure

A MapDSL file is a sequence of top-level statements. The first non-comment, non-blank
statement must be the `mapdsl` header, which fixes the language version and global
conventions.

```
// Header (mandatory, must be first)
mapdsl v1
convention = source        // right-handed Z-up; +X east; +Y north; 1 HU = 1 inch
grid = 16                  // default snap for auto-snapping
up = z

// Top-level blocks (any order, but only ONE `world` block is permitted)
sky = "sky_wasteland02"
default_mat = "TOOLS/TOOLSNODRAW"

// Variables
let ceiling_h = 192
let wall_mat  = "BRICK/BRICKWALL031B"
let wall_t    = 8              // wall thickness in HU

// Imports
include "prefabs/staircase_8step.mapdsl"

// World brushes (inside the implicit `world` block — see §4.2)
// Bare arithmetic in $var tokens — no expr() needed.
// Coordinate formatting: parens for shape args; bare triples for KVs.
brush "floor"      { box (-256 -256 -8) (256 256 0)                       mat = "CONCRETE/CONCRETEFLOOR001A" }
brush "ceiling"    { box (-256 -256 $ceiling_h) (256 256 $ceiling_h + 8)   mat = "TOOLS/TOOLSSKYBOX" }
brush "wall_n"     { box (-256 256 0) (256 256 + $wall_t $ceiling_h)        mat = $wall_mat }
brush "wall_s"     { mirror(ref("wall_n"), plane y = 0) }
brush "wall_e"     { mirror(ref("wall_n"), plane x = 0) }
brush "wall_w"     { mirror(ref("wall_n"), plane x = 256) }

// Entities
entity "player_spawn" info_player_start {
  origin = 0 -128 8
  angles = 0 90 0
}

entity "door1" func_door {
  movedir = 0 1 0
  speed   = 100
  wait    = 4
  spawnflags = StartsOpen | Toggle
  brush { box (-32 -8 0) (32 8 128)  mat = "WOOD/WOODDOOR001A" }
}

// Cameras (editor-only) —  parenthesized form (canonical)
camera at (0 -512 256) look (0 0 64)

// Cordon (test-compile region; off by default)
cordon off
```

The header and global keyvalues are emitted into `versioninfo`, `viewsettings`, and the
`world` block's keyvalues. The implicit `world` block (worldspawn entity 0) collects all
top-level `brush` and `displacement` blocks that are not inside an `entity`.

### 4.2 Top-level block inventory

| Block | Required | MapDSL syntax | Compiles to |
|---|---|---|---|
| `versioninfo` | yes | Implicit; values taken from header. | `versioninfo { "editorversion" "400" "editorbuild" "<now>" "mapversion" "<n>" "formatversion" "100" "prefab" "0" }` |
| `visgroups` | yes (may be empty) | Top-level `visgroup "name" { … }` declarations. | `visgroups { visgroup {…} }` |
| `viewsettings` | yes | Implicit; values from header `grid`, `show_grid` (see §9.3). | `viewsettings { … }` |
| `world` (worldspawn) | yes, exactly one | Implicit; collects top-level brushes, displacements, and `sky =` keyvalues. | `world { "id" "1" "classname" "worldspawn" "skyname" "…" solid{…} … }` |
| `entity` | zero or more | `entity "name" classname { … }`. | `entity { "id" "N" "classname" "…" … solid{…} editor{…} }` |
| `hidden` | optional | `hidden { brush … / entity … }`. | `hidden { solid{…} }` or `hidden { entity{…} }` |
| `cameras` | yes | `camera at … look …` statements; `activecamera N`. | `cameras { "activecamera" "N" camera{…} }` |
| `cordons` | optional | `cordon on/off` or `cordon (min) (max)`. | `cordons { cordon { box{…} } }` (modern plural form) |
| `visgroup` | optional | `visgroup "name" { color = #RRGGBB; visgroup "child" { … } }`. | `visgroup { "name" "…" "visgroupid" "N" "color" "r g b" }` |
| `group` | optional | `group "name" { brush … / entity … }`. | `group { "id" "N" editor{…} }` plus child editor groupids |

### 4.3 Brush definition syntax — overview

Every brush is a `brush` block. Inside the block, exactly **one brush-shape statement**
must appear first, followed by zero or more texture/face-alignment statements, followed
by zero or more per-face overrides:

```
brush "name"? {
  <shape-statement>            // box(...), wedge(...), cylinder(...), planes(...), ...
  mat = "..."?                 // default material for all faces
  align = fit | world | face?  // default texture alignment
  scale = 0.25?                // default texture scale
  lightmap = 16?               // default lightmap scale
  smooth = [1 2]?              // default smoothing groups (bitmask via list)
  lock = true?                 // texture lock (default true)
  func = detail | wall | ...?  // tie to func_* entity
  visgroup = "name"?           // visgroup membership
  hidden = true?               // emit as `hidden` block
  comment = "..."?             // authoring comment (entities only — see §4.7)
  color = #RRGGBB?             // editor color (entities only — see §4.7)
  logicalpos = "[X Y]"?        // editor logical position (entities only — see §4.7)

  face +x { mat = "..." align = fit }   // per-face override (see §4.6)
  face -x { ... }
  ...
}
```

The shape statement determines the brush's planes; the texture statements apply to all
faces by default; the `face` overrides apply to specific faces. The full list of shape
statements is in §5.

#### 4.3.1 Multi-brush shapes + `func = detail` wrapping

Some shape helpers emit **multiple sub-brushes** rather than a single brush:

| Helper | Sub-brushes |
|---|---|
| `stairs(...)` | `count` wedge brushes |
| `arch(...)` | `segments` trapezoidal brushes |
| `hollow(box(...), thickness T)` | 6 wall brushes |
| `array(ref("x"), count = N, ...)` | N copies of the referenced brush |
| `union(A, B)` | `count(A) + count(B)` brushes (verbatim passthrough — see §5.11) |
| `subtract(A, B)` | 1+ convex pieces (result may split) |
| `hull(A, B)` | 1 convex brush (always — use `union` for non-convex arrangements) |

When such a multi-brush helper is combined with brush-level attributes — in particular
`func = <entity_class>` (e.g. `func = detail`, `func = brush`) — the following wrapping
rule applies (canonical):

1. **All brush-level attributes (`mat`, `align`, `scale`, `lightmap`, `smooth`, `lock`,
   `visgroup`, `hidden`, `comment`) are applied to every emitted sub-brush.**
2. **`func = <entity_class>` collects ALL sub-brushes under a SINGLE `entity` block
   of that class.** The entity has no keyvalues of its own unless set via the `entity`
   attribute (see §4.7); it exists solely to group the sub-brushes.
3. **If `func` is omitted, the sub-brushes are emitted as individual world brushes
   (inside the implicit `world` block).**

Example:

```
// `stairs` emits 16 wedges; `func = detail` wraps them ALL in one func_detail entity.
brush "main_stairs" {
  stairs (0 0 0) width 128 height 128 count 16 dir = +y step_depth = 16
  mat = "STONE/STONESTEP001A"
  func = detail                  // single func_detail containing all 16 step brushes
  smooth = [1]                   // applied to every step
}

// Emitted VMF (abridged):
// entity {
//   "id" "1" "classname" "func_detail"
//   solid { "id" "1" ... smoothing_groups "1" ... }    // step 1
//   solid { "id" "2" ... smoothing_groups "1" ... }    // step 2
//   ...                                                  // 14 more
//   editor { ... }
// }
```

This wrapping rule is the only way to bind `func_detail` (or any brush entity) to a
multi-brush shape — there is no separate `func_detail { ... }` block syntax in MapDSL.
To get the equivalent of "16 separate func_detail entities", use 16 separate `brush`
blocks each with `func = detail` (this is wasteful; prefer the single-entity form).

For finer control, wrap individual sub-brushes in their own `brush` block with their
own `func` attribute — but doing so defeats the convenience of the multi-brush helper.

### 4.4 Brush shapes — quick reference

| Shape | Syntax | Compiles to |
|---|---|---|
| Raw planes (VMF-native) | `planes { plane (p1) (p2) (p3) mat="…"; plane (p1) (p2) (p3) mat="…"; … }` | One `side` per plane, exact input preserved. |
| Axis-aligned cuboid | `box (min_x min_y min_z) (max_x max_y max_z)` | 6 sides with correct clockwise winding. |
| Cube shortcut | `cube size at (x y z)` | `box (x-s/2 y-s/2 z-s/2) (x+s/2 y+s/2 z+s/2)` |
| Wedge / ramp | `wedge (min) (max) dir = +x|-x|+y|-y|+z|-z` | 5–6 sides with one sloped face. |
| Cylinder | `cylinder (cx cy cz) radius R height H segments N axis = x|y|z` | N+2 sides. |
| Polyhedron (convex hull) | `polyhedron [(x1 y1 z1) (x2 y2 z2) …]` | Convex hull of given points; uses quickhull. |
| Extrude | `extrude [(x1 y1) (x2 y2) …] dir = +z distance D` | 2 caps + N side faces. |
| Revolve (lathe) | `revolve [(r1 h1) (r2 h2) …] axis = z segments N` | Side faces around the axis. |
| Stairs | `stairs (cx cy cz) width W height H count N dir = +x|-x|+y|-y step_depth = 16` | N wedge brushes, output as a group. |
| Arch | `arch (cx cy cz) radius R width W height H segments N start = 0deg end = 90deg` | N segment brushes around the arc. |
| Hollow | `hollow(box(...), thickness T)` | 6 wall brushes forming a room shell. |

These shapes are described in detail in §5.

### 4.5 Face / side definition

Each face of a brush is one `side` block in the emitted VMF. In MapDSL, faces are usually
implicit (generated by the shape statement), but can be overridden individually:

```
brush "pill" {
  box (-16 -16 0) (16 16 32)
  mat = "PLASTER/PLASTERWALL001A"     // default for all 6 faces
  align = world

  face +z {                            // top face override
    mat = "TOOLS/TOOLSCLIP"            // invisible clip surface
    align = fit
    lightmap = 8
    smooth = [1]
  }

  face +x {
    uaxis = [0 1 0 0] 0.5              // explicit Valve 220 projection
    vaxis = [0 0 1 0] 0.5
    rotation = 0
  }
}
```

Face selectors: `+x -x +y -y +z -z` for axis-aligned faces; `face N` for the Nth face of a
non-cuboid brush (0-indexed in plane-list order); `face normal = (nx ny nz)` for arbitrary
faces.

Inside a `face` block, the same keyvalues are allowed as on a `brush` (mat, align, scale,
lightmap, smooth, lock, uaxis, vaxis, rotation), plus:

| Key | Type | Default | Meaning |
|---|---|---|---|
| `uaxis` | `[x y z off] scale` | auto | Explicit U texture axis (Valve 220 form). |
| `vaxis` | `[x y z off] scale` | auto | Explicit V texture axis. |
| `rotation` | number | 0 | Display-only rotation in degrees. |
| `lightmap` | int | 16 | Lightmap scale (HU per luxel). |
| `smooth` | `[group_ids]` | `[]` | Smoothing group membership (bitmask via list of group numbers 1–32). |
| `mat` | string | `default_mat` | Material path under `materials/`, no extension. |
| `align` | enum | `world` | `world`, `face`, `fit`, `center`, `L`, `R`, `T`, `B`. |
| `scale` | number | `0.25` | Texture scale multiplier. |
| `lock` | bool | `true` | Texture lock (offsets follow geometry transforms). |
| `contents` | int | (omit) | Legacy Quake II WAL contents flags (rarely needed). |
| `flags` | int | (omit) | Legacy Quake II WAL surface flags (rarely needed). |

### 4.6 Texture mapping

MapDSL supports the full Valve 220 texture projection model. Texture projection is
specified per-face; if `uaxis`/`vaxis` are omitted, the compiler computes them from the
face normal and the `align` mode.

```
// World-aligned texture (default for axis-aligned faces)
face +z {
  mat = "CONCRETE/CONCRETEFLOOR001A"
  align = world            // uaxis = [1 0 0 0] 0.25, vaxis = [0 -1 0 0] 0.25
}

// Face-aligned texture (origin at face's bottom-left vertex)
face +x {
  mat = "BRICK/BRICKWALL031B"
  align = face             // recomputes uaxis/vaxis to lie in the face plane
}

// Fit texture to face (Hammer "Fit" button)
face +z {
  mat = "METAL/METALWALL001A"
  align = fit               // computes scale so texture fills face exactly
}

// Justify L/R/T/B/C (Hammer "Justify" buttons)
face +z { mat = "X" align = L }     // left-edge justify
face +z { mat = "X" align = C }     // center justify

// Explicit projection (advanced; bypasses auto-computation)
face +x {
  mat = "WOOD/WOODFLOOR001A"
  uaxis = [0 1 0 0] 0.5
  vaxis = [0 0 1 0] 0.5
  rotation = 0
}

// Rotation helper (rotates u/v basis by θ, updates uaxis/vaxis accordingly)
face +z {
  mat = "X"
  rotate_texture = 45        // recomputes uaxis/vaxis by 45° about face normal
}
```

Texture alignment modes (mirror Hammer's Face Edit Dialog):

| Mode | Behavior |
|---|---|
| `world` | uaxis/vaxis point along world axes nearest to face-local U/V (default for axis-aligned faces). Texture grid is shared seamlessly across adjacent coplanar AND perpendicular faces (e.g. a wall meeting a floor renders with continuous texture coordinates at the seam). |
| `face` | uaxis/vaxis lie in the face plane; texture origin reset to face's bottom-left corner. Adjacent faces do not share a continuous grid. |
| `fit` | Compute scale and offset so the texture exactly fills the face polygon (Hammer "Fit" button). Requires texture pixel dimensions. |
| `center` / `C` | Center the texture on the face polygon. |
| `L` / `R` / `T` / `B` | Justify to the left/right/top/bottom edge of the face polygon. |

`lock = true` (default) means texture offsets follow geometry transforms (`translate`,
`rotate`, `mirror`, `array`). `lock = false` leaves offsets unchanged when the brush is
transformed (the texture "stays in world space" while the geometry moves under it).

### 4.7 Entity definition syntax

```
entity "name"? classname {
  // Class-specific keyvalues (bare key = value lines)
  origin = x y z
  angles = pitch yaw roll          // degrees
  targetname = name                  // redundant if "name" given in header
  spawnflags = Flag1 | Flag2 | ...  // named flags ORed together (see §4.9)
  <class-keyvalue> = <value>
  ...

  // Optional brush(es) for brush entities
  brush { box ... }                 // inline brush (one or more)
  brush "named_subbrush" { ... }

  // Optional I/O connections (first-class syntax — see §8)
  output OnTrigger -> target.Input(param) after 0.1s fire -1
  output OnStartTouch -> !self.Kill()

  // Optional editor metadata
  color = #RRGGBB
  visgroup = "name"
  hidden = true
  logicalpos = "[1 2]"
  comment = "…"
}
```

If the entity block contains at least one `brush` sub-block, the compiler emits a brush
entity; otherwise it emits a point entity (with mandatory `origin`).

If the header `classname` is omitted, the compiler infers it from context (e.g. a brush
wrapped in `func = detail` becomes `func_detail`).

#### 4.7.1 Entity naming — `targetname` and the `entity "name"` shorthand

Source engine entities are referenced by I/O via the `targetname` keyvalue. MapDSL
exposes this in two equivalent ways:

| Source form | Compiles to |
|---|---|
| `entity "door1" func_door { ... }` (name in the header) | `entity { "classname" "func_door" "targetname" "door1" ... }` |
| `entity func_door { targetname = door1 ... }` (name as KV) | Same as above. |
| `entity "door1" func_door { targetname = door_one ... }` (both) | The `targetname` KV **overrides** the header `"name"`. The compiler emits `"targetname" "door_one"` and emits a `targetname_header_override` warning. |

**Reference resolution:** When an `output OnTrigger -> door1.Open()` line names a
target, the compiler resolves `door1` against ALL entity `targetname` values in the
file (forward references to entities declared later ARE allowed for I/O targets, unlike
brush `ref("name")` which is forward-only — see §4.17.1). The I/O link is checked at
emit-time, after the full AST is parsed.

If no entity has `targetname = door1`, the compiler emits a
`undefined_targetname` warning and emits the connection verbatim (Hammer will reject
it, but the VMF is still produced so the user can debug).

**Special targets** (`!activator`, `!caller`, `!self`, `!player`, `!world`) are NOT
entity targetnames — they are runtime wildcards. They never appear as `targetname`
KVs and are passed through `connections` verbatim.

**Class-name targeting (broadcast):** An I/O target may be a classname (e.g.
`output OnTrigger -> light.TurnOff()`) — all entities of that class receive the input.
The compiler emits this verbatim; the engine resolves it at runtime.

### 4.8 Entity keyvalue syntax

Keyvalues are bare `key = value` lines. The compiler infers the value type from the FGD
definition when present; otherwise it infers from the literal:

| Literal form | Inferred type | Example |
|---|---|---|
| `123` | int | `speed = 100` |
| `1.5` / `-0.25` | dec (float) | `lip = 4.5` |
| `true` / `false` | bool (emitted as `"1"` / `"0"`) | `StartsOpen = true` |
| `0 0 0` | vertex (x y z) | `origin = 128 64 32` |
| `0 90 0` | angles (P Y R) | `angles = 0 90 0` |
| `#FFE3BB` | rgb (color255) | `_light = #FFE3BB` |
| `0 0 0 200` | rgb + brightness | `_light = #FFE3BB 200` |
| `door_01` | targetname | `target = door_01` |
| `"path/with spaces"` | sz (quoted string) | `noise1 = "doors/door_move1.wav"` |
| `StartsOpen \| Toggle` | spawnflags (named flags ORed) | `spawnflags = StartsOpen | Toggle` |
| `[1 2 3]` | list of ints | `smooth = [1 2 3]` |

### 4.9 Spawnflags

Spawnflags are encoded as named flags per the entity's FGD definition. The DSL ORs them
into the integer bitmask on emit.  Three equivalent syntaxes
are accepted:

```
entity "door1" func_door {
  // Form 1 (canonical, OR-notation): bit names joined by `|`
  spawnflags = StartsOpen | Toggle | PassesBlockBullets

  // Form 2 (list-notation, LLM-friendly): bit names in a bracketed list
  spawnflags = [StartsOpen, Toggle, PassesBlockBullets]

  // Form 3 (raw int, escape hatch for classes without FGD):
  spawnflags = 41
}
```

All three forms compile to the same VMF: `"spawnflags" "41"` (where 41 = 1 + 32 + 8).

| Form | When to use |
|---|---|
| `spawnflags = A \| B \| C` (OR-notation) | Default; most familiar to programmers; compact. |
| `spawnflags = [A, B, C]` (list-notation) | LLM-friendly: many models find list literals easier to generate correctly than infix OR. Also makes "add/remove a flag" edits trivial (append/prepend to the list). |
| `spawnflags = 41` (raw int) | Escape hatch for classes without an FGD definition. The compiler emits a `raw_spawnflags_no_fgd` info message noting that flag-name validation was skipped. |

The flag names are normalised (spaces stripped, case-insensitive): `StartsOpen`,
`starts_open`, `STARTS_OPEN`, and `Starts Open` all resolve to the same bit.

If the FGD defines `StartsOpen` (bit 1) and `Toggle` (bit 32) but the user writes
`spawnflags = StartsOpen | FooBar`, the compiler emits
`unknown_spawnflag` error: `FooBar is not defined for func_door. Available: StartsOpen, Toggle, PassesBlockBullets, ...`.

The DSL ships with FGD definitions for all common Source 1 entity classes (see Appendix
C). Unknown classnames fall back to raw int spawnflags.

**Mixing list and OR forms in the same `spawnflags` line is NOT permitted** — pick one
form per declaration. Mixing produces a `spawnflags_form_mix` parse error.

### 4.10 I/O connections — first-class syntax

Entity I/O is the most painful part of raw VMF (comma-separated strings with implicit
empty fields that crash Hammer if any non-final field is omitted). MapDSL lifts it to a
first-class connection graph syntax:

```
output <OutputName> -> <Target>.<Input>(<param>)? after <delay>s? fire <times>?
```

| Field | Required | Default | Example |
|---|---|---|---|
| `OutputName` | yes | — | `OnPressed`, `OnStartTouch`, `OnBreak` |
| `Target` | yes | — | `door1`, `!activator`, `!caller`, `!self`, `!player`, `!world` |
| `Input` | yes | — | `Open`, `Kill`, `Color`, `SetHealth`, `FireUser1` |
| `param` | no | empty string | `255 255 0`, `1`, `""` |
| `delay` | no | `0s` | `0.5s`, `1.23s` |
| `times` (`times_to_fire`) | no | `1` | `1` (once), `-1` (forever), `5` (five times), `0` (never — useful for disabling an output at runtime via `AddOutput`) |

**`times_to_fire` semantics (canonical):**

| Value | Behaviour | VMF emit |
|---|---|---|
| omitted / `1` | Fire once. After firing, the connection is dead until the entity is reset. | `"...,,0,1"` |
| `-1` | Fire forever (no cap). The connection remains active indefinitely. This is the standard value for `OnStartTouch -> door1.Open()` style triggers. | `"...,,0,-1"` |
| `0` | Never fire. Equivalent to disabling the output at compile time. Useful for temporarily stubbing out a connection during development. | `"...,,0,0"` |
| `N` (positive int) | Fire at most N times. The engine tracks a per-connection counter; once it hits N, the connection goes dormant. | `"...,,0,N"` |

Negative values other than `-1` are rejected with `times_to_fire_invalid` error.

Examples:

```
// Simple: fire door1.Open immediately, once.
output OnPressed -> door1.Open()

// With parameter and delay: set color to red after 0.5s, fires forever.
output OnStartTouch -> light1.Color(#FF0000) after 0.5s fire -1

// Special target: kill the activator.
output OnBreak -> !activator.Kill()

// Universal input: AddOutput at runtime.
output OnTrigger -> !self.AddOutput("rendermode 4")

// Multiple outputs on the same event (list them on separate lines).
output OnStartTouch -> door1.Open() after 0s
output OnStartTouch -> door2.Open() after 0s
output OnStartTouch -> relay1.Trigger() after 0.5s

// Empty parameter (use empty quotes).
output OnTrigger -> door1.Color("")
```

The compiler emits each line as a separate property under the `connections {}` block:

```
connections
{
    "OnStartTouch" "door1,Open,,0,1"
    "OnStartTouch" "door2,Open,,0,1"
    "OnStartTouch" "relay1,Trigger,,0.5,-1"
    "OnBreak"      "!activator,Kill,,0,1"
}
```

Special targets (`!activator`, `!caller`, `!self`, `!player`, `!world`) are passed through
verbatim. Inputs starting with `Set`, `AddOutput`, `Kill`, `FireUser1`–`FireUser4`, `Use`
are universal inputs available to all entities.

### 4.11 Displacement syntax

Displacements are stored in VMF as a `dispinfo` sub-block on a `side`. MapDSL provides a
displacement construct that auto-generates all seven required sub-blocks
(`normals`, `distances`, `offsets`, `offset_normals`, `alphas`, `triangle_tags`,
`allowed_verts`):

```
displacement "terrain_nw" {
  // base MUST be a real 3D brush with non-zero volume.
  // A degenerate (zero-volume) box like (-512 -512 0) (512 512 0) would
  // be rejected by VBSP. Use a thin slab whose TOP face (+z) is the
  // displacement surface.
  base = box (-512 -512 -16) (0 0 0)        // 3D box; min_z < max_z
  // face selector — required when the base brush has more
  // than one 4-sided face. Selects WHICH face of `base` becomes the
  // displacement surface.
  face = top                                 // alias for +z (see face-selector table below)
  power = 3                                // 2, 3, or 4 (default 3)
  elevation = 0
  subdiv = false
  flags = 0                                // 2=no phys, 4=no hull, 8=no ray
  mat = "NATURE/GRASSFLOOR001A"
  blend_mat = "NATURE/DIRTFLOOR001A"      // optional: blend material (metadata only — see §4.11.2)

  // Per-vertex data: line-per-row, space-separated triples/scalars.
  // Row count = 2^power + 1 (so 5, 9, or 17 rows).
  normals {
    row0 = 0 0 1  0 0 1  0 0 1  0 0 1  0 0 1  0 0 1  0 0 1  0 0 1  0 0 1
    row1 = ...
    ...
  }
  distances {
    row0 = 0 0 0 0 0 0 0 0 0
    row1 = ...
  }
  alphas {
    row0 = 0 32 64 96 128 160 192 224 255     // 0..255 blend
    ...
  }

  // Optional: paint helpers (compute distances/normals from brush operations).
  paint at (128 128 0) radius 256 height 64 falloff smooth
  paint at (-64 -64 0) radius 128 height -32 falloff linear

  // Optional: triangle tags override.
  triangle_tags {
    row0 = 9 9 9 9 9 9 9 9         // 9 = flat & walkable
    ...
  }
}
```

#### 4.11.1 Displacement face selector (required when base has >1 quadrilateral face)

The `base` brush is a real 3D solid (a `box`, `polyhedron`, `extrude`, `cylinder`, etc.).
A displacement lives on **one** face of that solid — the `side` that receives the `dispinfo`
sub-block. The `face = ...` selector picks which one:

| Selector form | Meaning |
|---|---|
| `face = top` / `face = +z` | The +Z face (default; most common for terrain). |
| `face = bottom` / `face = -z` | The -Z face (e.g. ceiling stalactites). |
| `face = +x` / `-x` / `+y` / `-y` (or `east`/`west`/`north`/`south`) | The named axis face (for vertical cliff faces). Convenience aliases: `east` = `+x`, `west` = `-x`, `north` = `+y`, `south` = `-y` (matching the `+X east; +Y north` convention declared by `convention = source` in the header — see §4.1). Both spellings are accepted by the parser; the signed form is preferred in examples for brevity. |
| `face = N` | The Nth face in the base brush's plane-list order (0-indexed). Required for `cylinder`, `polyhedron`, `extrude`, `revolve` bases whose 4-sided faces aren't axis-aligned. |
| `face = normal (nx ny nz)` | The face whose outward normal is closest (within 1°) to the given unit vector. |

Rules:

1. If `face` is omitted, the compiler defaults to `+z` AND requires the base brush to
   expose exactly one +Z-axis 4-sided face. If the base has zero or multiple +Z
   4-sided faces (e.g. a `cylinder`), the compiler emits a **displacement_face_ambiguous**
   error and requires the user to specify `face = N`.
2. The selected face MUST be a quadrilateral (4 sides after plane-vertex intersection).
   Triangular or N>4-gonal faces are rejected with **displacement_face_not_quad**.
3. The selected face MUST lie on the OUTER shell of the base brush (its normal must
   point outward from the brush centroid); inward-facing faces are rejected.

#### 4.11.2 `blend_mat` emit semantics

VMF has no field for a secondary displacement blend material — Source encodes blend
textures in the material's `.vmt` file (`$basetexture2`), not in `dispinfo`. MapDSL
treats `blend_mat` as **compiler metadata**: it is *not* emitted into the VMF, but
the compiler:

1. Validates that `blend_mat` resolves to a `.vmt` that declares `$basetexture2`
   (if the file is found on the search path).
2. If the `.vmt` is missing or lacks `$basetexture2`, emits a `blend_mat_unresolved`
   warning (the map still compiles; the blend will render as the primary texture).
3. Auto-generates a sidecar `<mapname>.blend_manifest.txt` listing all `blend_mat`
   declarations for external material-authoring workflows.

If `normals`, `distances`, `offsets`, `offset_normals`, `alphas`, `triangle_tags`, and
`allowed_verts` are all omitted, the compiler emits default zero grids of the correct
size for the chosen `power` (and `allowed_verts` row "10" is emitted as
`-1 -1 -1 -1 -1 -1 -1 -1 -1 -1`).

The `paint` helper is a higher-level sculpting primitive — the compiler expands it into
per-vertex `distances` and `normals` modifications. See §5.5.

### 4.12 Visgroup syntax

Visgroups are editor-only organisational groupings (distinct from compile-time
`func_detail`). MapDSL exposes them as top-level declarations and as `visgroup = "name"`
attributes on any block:

```
visgroup "Trees" {
  color = #41FF00
  visgroup "Pine" { color = #41C000 }
  visgroup "Birch" { color = #C0FF40 }
}

brush "pine_01" {
  visgroup = "Trees.Pine"
  box (-64 -64 0) (64 64 256)
  mat = "NATURE/PINETREE001A"
}

brush "birch_01" {
  visgroup = "Trees.Birch"
  box (-32 -32 0) (32 32 192)
}
```

Dotted notation (`Trees.Pine`) resolves the hierarchy at compile time. Visgroups can be
nested arbitrarily; the per-map limit of 128 visgroups is enforced by the compiler.

### 4.13 Camera syntax

 Editor-only 3D viewport cameras. The `at`/`look` triples are
**always parenthesized** — matching the shape-arg coordinate convention from §3.7.
A bare-triple form is not accepted (the parens disambiguate the two triples from
each other and from the surrounding statement keywords).

```
camera at (-1093 1844 408) look (-853 1937 175)
camera at (0 -256 256) look (0 0 64)
activecamera = 0
```

| Field | Required | Default | Notes |
|---|---|---|---|
| `at (x y z)` | yes | — | Camera position (eye). |
| `look (x y z)` | yes | — | Look-at target. |
| `activecamera = N` | no | `-1` (no active camera) | 0-indexed; the Nth `camera` statement becomes the active viewport camera on map load. |

If no `camera` statements appear, the compiler emits `cameras { "activecamera" "-1" }`.

### 4.14 Cordon syntax

 A cordon is a compile-time culling region (used for test-compiling
a small region of a large map). Two canonical forms are accepted — a brace-block
form with one or more `box` statements, and a single-box shorthand.

```
// Form 1 (canonical): brace block with one or more `box` statements.
cordon on {
  box (-1024 -1024 -512) (1024 1024 512)
  box (2048 0 -512) (3072 1024 512)
}

// Form 2 (single-box shorthand): the same shape-arg convention as `brush` blocks.
cordon on box (-1024 -1024 -512) (1024 1024 512)

// Disable culling (default).
cordon off
```

If no `cordon` statement appears, the compiler emits `cordons { "active" "0" }` (modern
plural form, inactive). Multiple `box` statements inside the brace form produce
multiple `cordon { box { ... } }` entries — useful for test-compiling several disjoint
regions simultaneously.

### 4.15 Comments

```
// Full-line comment.
brush "wall" {
  box (-256 -256 0) (256 256 128)   // trailing inline comment
  mat = "BRICK/BRICKWALL031B"
}
```

`//` is the only comment syntax. Block comments (`/* … */`) are not supported. Comments
are preserved by the DSL→VMF compiler and re-emitted as `//` lines above the corresponding
VMF block (Hammer strips them on round-trip, but the DSL re-inserts them on the next
compile).

### 4.16 Variables and expressions

Variables are declared with `let` at the top of any scope (file, block). They are
interpolated with `$name`:

```
let ceiling_h = 192
let wall_mat  = "BRICK/BRICKWALL031B"
let room_w    = 512

brush "wall_n" {
  box (-$room_w $room_w 0) ($room_w $room_w + 8 $ceiling_h)
  mat = $wall_mat
}
```

#### 4.16.0 Variable types

A `let`-bound variable may hold one of three value types:

| Type | Example | Inferred from |
|---|---|---|
| **number** (int or dec) | `let ceiling_h = 192` | A bare numeric literal (with optional `-` sign and `.` decimal). |
| **string**| `let wall_mat = "BRICK/BRICKWALL031B"` | A double-quoted string literal. |
| **coord** (3-tuple) | `let origin = (128 64 0)` | A parenthesized `x y z` triple. Also: `let half = (64 64 32)`. |
| **list** (of numbers) | `let smooth_groups = [1 2 3]` | A bracketed space-separated list. |

Type inference is performed at declaration time and is immutable: a variable cannot be
re-declared with a different type in the same scope. The compiler emits a
`type_mismatch` error if a `$var` is interpolated into a context that requires a
different type (e.g. interpolating a number variable into a string-only slot).

**Coordinate-tuple arithmetic:** When a coord-typed variable is used in arithmetic, the
operation broadcasts component-wise. For example, `$origin + $half` produces the
coord `(origin.x + half.x, origin.y + half.y, origin.z + half.z)`. Mixing coord and
scalar variables is also supported (`$origin + 64` adds 64 to each component).

```
let origin = (128 64 0)
let half   = (64 64 32)
brush "block" {
  box ($origin - $half) ($origin + $half)         // coord ± coord
  box ($origin - 64)   ($origin + 64)             // coord ± scalar (broadcast)
}
```

#### 4.16.1 `$var` interpolation rules (canonical — applies everywhere)

 MapDSL allows **bare arithmetic in `$var` expressions**. The `$name`
sigil begins a single value-substitution token; any infix operator (`+ - * / %`),
comparison (`< > <= >= == !=`), logical (`&& ||`), unary sign (`-`), or function call
that follows the `$name` (and its possible subsequent `$name2` operands) is parsed as
part of the same arithmetic expression. **No `expr()` wrapper is required.**

| Token form | Status | Example |
|---|---|---|
| `$name` (whole token) | Always allowed | `mat = $wall_mat` |
| `$name + N` / `$name - N` / `$name * N` / `$name / N` / `$name % N` | Allowed bare | `$room_w + 8`, `$height / $steps` |
| `$name <op> $name2 <op> N` | Allowed bare | `$width / 2 + $margin` |
| `min($a, $b)`, `max($a, $b)`, `abs($a)`, `sin($a)`, `cos($a)`, `sqrt($a)` | Function calls | `min($room_w, 256)` |
| `-N` (unary minus on literal) | Allowed bare | `box (-128 ...)` |
| `expr(...)` wrapper | Optional alias — equivalent to bare form | `expr($room_w + 8)` == `$room_w + 8` |

The `expr(...)` wrapper remains available as a syntactic alias for cases where the
expression must appear inside a context that disallows arithmetic (e.g. inside a
string literal: `mat = "prefix_${expr($width / 2)}_suffix"`). Outside string
contexts, prefer the bare form for token efficiency.

**Supported operators (single canonical list):**

- Arithmetic: `+ - * / %`
- Comparison: `< > <= >= == !=`
- Logical: `&& ||`
- Functions: `min(...)`, `max(...)`, `abs(...)`, `sin(...)`, `cos(...)`, `sqrt(...)`,
  `deg(...)`, `rad(...)`
- Constants: `pi`, `tau`

The result is always a number (or a coordinate triple if the expression yields one).
A `$var` in a string-valued context (e.g. `mat = $wall_mat`) substitutes verbatim —
no arithmetic is performed in that position.

**Coordinate-form arithmetic:** When `$var` interpolates into a coordinate triple,
each component may be its own arithmetic expression:

```
let origin_x = 128
let half_w   = 64
brush "block" {
  box ($origin_x - $half_w  0 0) ($origin_x + $half_w  16 128)
}
```

### 4.17 Imports and modules

 All `$var` arithmetic uses the bare form (see §4.16.1) — no `expr()`
wrapper required.

```
include "prefabs/staircase_8step.mapdsl"
include "prefabs/doorway.mapdsl" as door          // namespace prefix

prefab "staircase" {
  params {
    height = 128        // default parameter
    width  = 64
    steps  = 8
  }
  brush "step_1" { wedge (-$width / 2 0 0) ($width / 2 16 $height / 8) dir = +x }
  brush "step_2" { wedge (-$width / 2 16 $height / 8) ($width / 2 32 $height / 4) dir = +x }
  // ...
}

instance "staircase" at (256 0 0) {
  params { height = 256, steps = 16 }
}

instance "doorway" at (0 256 0) {
  params { width = 96 }
}
```

`include` textually inserts another MapDSL file. `prefab` defines a parameterised
template (not emitted until instantiated). `instance` emits a prefab at a world position
with parameter overrides. `prefab` parameters default to the declared values; missing
parameters fall back to defaults. See §9.4 for the full prefab/include contract
(file resolution, namespaces, parameter typing, multi-line vs single-line `params`).

### 4.17.1 Scope and forward references

**Reference resolution rule (canonical):** `ref("name")` may reference only brushes
declared **earlier in the same file** or imported via `include`. Forward references
(brushes declared later in the file) are **not** permitted — the parser resolves
references in a single forward pass, which keeps the parser LL(1) and gives clearer
error messages.

```
brush "template_wall" { box (-128 0 0) (128 16 128) mat = "BRICK/BRICKWALL031B" }

brush "mirror_wall" {
  mirror(ref("template_wall"), plane x = 0)        // ✓ references earlier declaration
}

brush "other_wall" {
  mirror(ref("not_yet_defined"), plane x = 0)       // ✗ parse error: forward reference
}

brush "not_yet_defined" { box (-64 0 0) (64 16 128) mat = "BRICK/BRICKWALL031B" }
```

For cross-file references, `include` the file containing the referenced brush before
the `ref(...)` call. Circular references between files are rejected at link time.

**Worked-example rule:** All §10 examples declare template brushes first and reference
them second. The §10.1 example declares `wall_n` before `wall_s` (which mirrors it).

**`@key = value` annotations** (see §9.7) are stripped before reference resolution;
they do not affect the forward-pass order.

### 4.17.2 `params` block formatting

The `params { ... }` block accepts two equivalent forms:

```
// Multi-line form (preferred for > 3 params):
params {
  height = 128
  width  = 64
  steps  = 8
}

// Single-line form (preferred for ≤ 3 params; separator is COMMA, not semicolon):
params { height = 128, width = 64, steps = 8 }
```

The single-line form uses `,` as the separator. Both forms are
parsed identically; choose based on readability.

### 4.17.3 Performance and limits

The Source engine has hard limits that the MapDSL compiler must respect:

| Limit | Value | Notes |
|---|---|---|
| Total brush sides per map | 65,536 | Each `box` = 6 sides; each `cylinder (N=12)` = 14 sides; `array(box, count = 1000)` = 6,000 sides. |
| Total brushes per map | ~16,000 (practical; engine allows more but VBSP gets slow) | Each `func_detail` entity counts as 1 brush towards the entity limit but its sub-brushes count towards the side limit. |
| Total entities per map | 2,048 (single-player), 4,096 (some mods) | Includes `func_detail`, `prop_static`, lights, etc. |
| Displacement vertices per displacement | 17×17 = 289 (power 4) | Power 4 risks physics crash; prefer power 3 (9×9 = 81 verts). |
| Total displacement triangles per map | ~1,000,000 (practical) | Each power-3 displacement = 128 triangles; power-4 = 512 triangles. |

**Compiler behaviour on overflow:**

- Emits `side_limit_overflow` error if the projected total sides > 65,536. Stops emit.
- Emits `entity_limit_overflow` warning at 90% of the entity limit; error at 100%.
- Emits `array_size_warning` for any single `array()` call generating > 1,000 brushes
  (suggests using `prefab` instead).

**Recommended patterns:**

- Prefer `box` over `cylinder` for visleaf-friendly geometry (6 vs 14+ sides).
- Group multi-brush detail work with `func = detail` to reduce world-brush visleaf splits.
- Use `prefab`/`instance` to factor repetition — a 10,000-brush map can be 200 instances
  of 50 prefabs, each ~30 lines.
- Use `hollow(box, T)` instead of 6 separate `box` declarations for room shells (the
  compiler can co-ax the wall brushes to share lightmap seams).

Prefabs are the primary defence against long-context drift — a 10,000-brush map can be
expressed as 200 instances of 50 prefabs, each prefab being a self-contained ~30-line file.

---

## 5. Brush Definition Methods

This section documents every brush-construction method that MapDSL supports. Each is
given with its syntax, the plane-point triples it emits (with correct clockwise-from-
outside winding), and a worked example.

### 5.1 `planes { … }` — the raw VMF way

The lowest-level form. Each `plane` statement is one face, defined by three points in
clockwise-from-outside order:

```
brush "raw_wedge" {
  planes {
    plane (-128 -128 0) (128 -128 0) (128 128 0)       mat = "DEV/REFLECTIVE_WALL"
    plane (-128 128 128) (128 128 128) (128 -128 128)   mat = "DEV/REFLECTIVE_WALL"
    plane (-128 -128 0) (-128 128 0) (-128 128 128)    mat = "DEV/REFLECTIVE_WALL"
    plane (128 -128 0) (128 128 0) (128 128 128)       mat = "DEV/REFLECTIVE_WALL"
    plane (-128 -128 0) (128 -128 0) (128 -128 128)    mat = "DEV/REFLECTIVE_WALL"
    plane (-128 128 0) (128 128 0) (128 128 128)       mat = "DEV/REFLECTIVE_WALL"
  }
}
```

Rules (from VMF spec §5.1):

1. Three points must be non-colinear.
2. Three points must be listed in clockwise order when viewed from outside the brush
   (otherwise the face is inward-facing and invisible).
3. Brush must be convex.
4. Brush must have ≥4 sides.
5. The plane points need not be the actual vertices of the resulting polygon — vertices
   are derived by 3-plane intersection.

The compiler validates winding order against the brush's interior point (computed as the
centroid of all plane points) and emits a warning if a face appears inward.

### 5.2 `box(min, max)` — axis-aligned cuboid

The most common brush shape (~80% of real map brushes). Two opposite corner vertices
define the cuboid:

```
brush "room_floor" {
  box (-256 -256 -8) (256 256 0)
  mat = "CONCRETE/CONCRETEFLOOR001A"
}
```

Emits 6 sides, one per axis direction, each wound clockwise from outside:

```
// +X face: plane (max_x min_y min_z) (max_x max_y min_z) (max_x max_y max_z)
// -X face: plane (min_x max_y min_z) (min_x min_y min_z) (min_x min_y max_z)
// +Y face: plane (max_x max_y min_z) (min_x max_y min_z) (min_x max_y max_z)
// -Y face: plane (min_x min_y min_z) (max_x min_y min_z) (max_x min_y max_z)
// +Z face: plane (min_x min_y max_z) (max_x min_y max_z) (max_x max_y max_z)
// -Z face: plane (max_x max_y min_z) (min_x max_y min_z) (min_x min_y min_z)
```

`cube(S) at (x y z)` is a shortcut for `box (x-S/2 y-S/2 z-S/2) (x+S/2 y+S/2 z+S/2)`.

 **`cube` convenience function — two equivalent syntaxes:**

```
// Form 1: shortcut syntax (positional + `at`)
brush "pillar_cap" {
  cube 64 at (0 0 128)              // → box (-32 -32 96) (32 32 160)
  mat = "STONE/STONEWALL001A"
}

// Form 2: keyword syntax (kwargs only — more LLM-friendly)
brush "pillar_cap" {
  cube size = 64 center = (0 0 128)  // identical output
  mat = "STONE/STONEWALL001A"
}

// Form 3: a `box` with equal X/Y/Z dimensions is mathematically a cube.
// The compiler does NOT auto-rewrite `box (-32 -32 0) (32 32 64)` as a cube
// (the box is non-cubic in Z). Use `cube` for explicit equal-axis cuboids.
```

**`cube` vs `box`:** `box` is the general axis-aligned cuboid (any dimensions);
`cube` is the special case where all three axes have equal extent. The compiler treats
`cube` as syntactic sugar for `box` — the emitted VMF is identical.

The `size` parameter is the full edge length (not the half-extent). `cube 64` produces
a brush spanning 64 HU on each axis, NOT 128 HU.

### 5.3 `wedge(min, max, dir)` — right-triangular prism / ramp

A box with one face replaced by a sloped plane. `dir` is the direction the slope faces
(the slope rises toward the opposite side):

```
brush "ramp_n" {
  wedge (-128 -128 0) (128 128 128) dir = +y
  mat = "DEV/MEASURE_GRID"
}
```

`dir = +y` means the slope rises from `min_y` to `max_y`. The five/six emitted planes
include: 4 vertical side walls (minus the one being sloped), 1 sloped plane, 1 bottom
plane. The top is the sloped plane itself (so the brush is closed and convex).

Direction semantics:

| `dir` | Slope rises along | Sloped plane normal |
|---|---|---|
| `+x` | +X axis | (-1, 0, +slope_z / slope_x) normalised |
| `-x` | -X axis | (+1, 0, +slope_z / slope_x) normalised |
| `+y` | +Y axis | (0, -1, +slope_z / slope_y) normalised |
| `-y` | -Y axis | (0, +1, +slope_z / slope_y) normalised |
| `+z` | +Z axis | (rare; horizontal ramp tilted up) |
| `-z` | -Z axis | (rare; horizontal ramp tilted down) |

### 5.4 `cylinder(center, radius, height, segments, axis)` — N-sided prism

```
brush "pillar" {
  cylinder (0 0 0) radius 64 height 256 segments 12 axis = z
  mat = "STONE/STONEWALL001A"
  smooth = [1]                  // smooth the side faces
}
```

Emits `segments + 2` sides: `segments` rectangular side faces around the perimeter, plus
top and bottom N-gon caps. Side faces are wound clockwise from outside (normal points
radially outward). Caps are wound clockwise when viewed from outside (top: from +Z;
bottom: from -Z).

Recommended segment counts (from TrenchBroom presets): 4, 6, 8, 10, 12, 16, 20, 24.
Higher counts produce smoother columns but consume more brush sides (65,536 side limit
per map).

`axis = x | y | z` (default `z`) chooses the cylinder's long axis.

### 5.5 `polyhedron([points])` — convex hull

```
brush "pyramid" {
  polyhedron [
    (-64 -64 0) (64 -64 0) (64 64 0) (-64 64 0)    // base
    (0 0 128)                                         // apex
  ]
  mat = "DEV/REFLECTIVE_WALL"
}
```

The compiler runs a 3D convex-hull algorithm (QuickHull) on the input points and emits
one `side` per hull face, with correct clockwise-from-outside winding derived from the
hull's outward normals.

**Constraint:** the input points must form a convex hull; the compiler rejects inputs
whose hull is degenerate (all points coplanar, all colinear, etc.).

### 5.6 `extrude([polygon2D], dir, distance)` — extrude a polygon

```
brush "L_shaped_wall" {
  extrude [
    (-128 -64) (128 -64) (128 64) (64 64) (64 128) (-128 128)
  ] dir = +z distance = 128
  mat = "BRICK/BRICKWALL031B"
}
```

Emits 2 cap faces (bottom and top, copies of the input polygon) plus N side faces (one
per edge of the polygon). Polygon vertices must be listed in clockwise order when viewed
from the direction opposite to `dir` (i.e. from below for `dir = +z`).

### 5.7 `revolve([profile_points], axis, angle, segments)` — lathe

```
brush "column" {
  revolve [
    (0 0) (32 0) (32 16) (24 32) (24 256) (32 272) (0 272)
  ] axis = z angle = 360deg segments = 16
  mat = "STONE/STONEWALL001A"
}
```

Revolves a 2D profile (list of `(radius, height)` samples) around the named axis by
`angle` (default `360deg`), generating `segments` quads per profile edge. Useful for
columns, vases, pipes, rounded architectural features.

### 5.8 `stairs(...)` — staircase generator

```
brush "staircase_main" {
  // `step_depth` (was `step_h`) is the step RUN, not the step rise.
  // The step rise is auto-computed as `height / count` unless overridden via
  // `step_height = ...` (see M27 / parameter table below).
  stairs (0 0 0) width 128 height 128 count 8 dir = +y step_depth = 16
  mat = "STONE/STONESTEP001A"
}
```

Emits `count` wedge brushes, one per step, each `count`-indexed in a group named
`staircase_main_step_N`. The staircase rises from `min_z` to `min_z + height` over a
run of `count × step_depth` units in the chosen direction.

Parameters:

| Param | Type | Default | Notes |
|---|---|---|---|
| `width` | int | 128 | Staircase width perpendicular to travel direction. |
| `height` | int | 128 | Total rise (Z span). |
| `count` | int | 8 | Number of steps. |
| `dir` | enum | `+y` | Travel direction (`+x`, `-x`, `+y`, `-y`). |
| `step_depth` | int | 16 | **Step DEPTH (run per step).** Renamed from `step_h`. Default 16 HU (Source convention; player can comfortably step up to 18 HU and walk up a 16-HU-deep tread). |
| `step_height` | int | `height / count` | Step RISE (Z per step). Only set explicitly to override the auto-computed rise (see below). |
| `style` | enum | `straight` | `straight`, `l_shape`, `u_shape`, `spiral`. |

**`step_height` override semantics:**

If `step_height` is set explicitly, it overrides the default of `height / count`. The
staircase rise becomes `step_height × count`, which may differ from `height`. The
compiler emits a `stairs_rise_mismatch` warning when `step_height × count ≠ height`,
showing both values so the user can reconcile. Example:

```
stairs (0 0 0) height 128 count 8 step_height = 12
// → rise = 12 × 8 = 96 (32 short of height=128); emits warning.
```

**Backward-compat alias:** The old `step_h` name is still accepted (with a
`step_h_deprecated` warning) and is treated as `step_depth`. New code should use
`step_depth`.

Style variants:

```
stairs (...) style = straight      // default
stairs (...) style = l_shape       // 90° turn at midpoint
stairs (...) style = u_shape       // 180° switchback
stairs (...) style = spiral        // helical around a central axis
```

All variants emit a `group` block so the staircase can be selected/moved as one unit.

### 5.9 `arch(...)` — archway generator

```
brush "tunnel_arch" {
  arch (0 0 0) radius 128 width 16 height 128 segments 8 start = 0deg end = 90deg
  mat = "STONE/STONEWALL001A"
}
```

Emits `segments` brushes around the arc, each a small trapezoidal extrusion between two
radial slices. `radius` is the outer radius; `width` is the wall thickness
(outer-minus-inner radius). `start` and `end` are the arc's angular bounds (default
`0deg` to `90deg`, a quarter-arch).

For a full round arch (180°), use `start = 0deg end = 180deg`. For a complete ring
(rarely useful but supported), use `start = 0deg end = 360deg`.

### 5.10 `hollow(brush, thickness)` — hollow out a brush

```
brush "room_shell" {
  hollow(box (-256 -256 0) (256 256 256), thickness 16)
  mat = "BRICK/BRICKWALL031B"
}
```

Emits 6 separate wall brushes (one per face of the original box), each `thickness` units
thick, forming a hollow room shell. Each wall is a separate brush so the compiler can
apply different visleaf treatment per face.

The `mat` of the outer faces is the brush's `mat`; the inner faces default to
`tools/toolsnodraw` (override with `inner_mat = "…"`).

### 5.11 `subtract(A, B)` / `intersect(A, B)` / `union(A, B)` / `hull(A, B)` — CSG operations

```
brush "doorway_cut" {
  subtract(
    box (-256 -256 0) (256 256 256),         // the wall stock
    box (-32 -8 0) (32 8 128)                  // the doorway hole
  )
  mat = "BRICK/BRICKWALL031B"
}

brush "intersection_test" {
  intersect(
    box (-64 -64 -64) (64 64 64),
    cylinder (0 0 0) radius 64 height 128 segments 8 axis = z
  )
  mat = "DEV/REFLECTIVE_WALL"
}

// Two distinct merge operations, with clearly separated semantics.
brush "merged_overlap" {
  union(                                       // emit both brushes verbatim; VBSP CSG-resolves the overlap at compile time
    box (-128 -16 0) (128 16 128),
    box (-16 -128 0) (16 128 128)
  )
  mat = "BRICK/BRICKWALL031B"
}

brush "convex_envelope" {
  hull(                                        // compute the convex hull of all input planes — single brush result
    box (-128 -16 0) (128 16 128),
    box (-16 -128 0) (16 128 128)
  )
  mat = "STONE/STONEWALL001A"
}
```

CSG operations are evaluated at compile time and produce one or more convex brushes.
 `subtract` may produce a concave result, in which case the
compiler splits it into multiple convex pieces (each emitted as a separate `solid`).
`intersect` and `union` are also multi-brush-capable (`intersect` returns at most one
convex brush; `union` returns all input brushes verbatim). **`hull` is the exception: it
ALWAYS returns exactly one convex brush** — that is the definition of the convex hull
(the smallest convex polyhedron enclosing all input points). If the input arrangement
would be naturally non-convex (e.g. an L-shape made of two perpendicular boxes), `hull`
fills the concavity to produce a single convex envelope; if the user wants the
non-convex L preserved, they should use `union` instead (which emits multiple brushes).

| Op | Algorithm | Result | Notes |
|---|---|---|---|
| `subtract(A, B)` | For each plane of B (inverted), clip A by Sutherland–Hodgman in 3D. | 1+ convex brushes (A minus B's volume). | Same as Hammer's Carve. Warns if result has > 12 sides or non-axis-aligned planes. |
| `intersect(A, B)` | Clip A by every plane of B; the surviving volume is the intersection. | 1 convex brush (if non-empty). | Always convex (intersection of half-spaces). |
| `union(A, B)` | Emit both input brushes verbatim into the same parent context. No plane-set merge; no CSG. The Source compile pipeline (VBSP) resolves overlaps at compile time. | Exactly `count(A) + count(B)` brushes. | Use this when you want "two overlapping brushes" (the common case). Cheap. The DSL compiler performs no geometry work; it just relabels. |
| `hull(A, B)` | Collect all plane points from A and B; run a 3D convex-hull algorithm (QuickHull) on the union; emit the resulting closed convex polyhedron as a single `solid`. | **Always exactly 1 convex brush.** The convex hull is, by definition, the smallest convex polyhedron enclosing the input points — it is never split. (If the input arrangement is naturally non-convex and the user wants to preserve the concavity, they should use `union` instead.) | Use this when you want "the smallest convex envelope around both brushes" (e.g. bevelled corners, rounded endcaps). |

**`hull` algorithm in detail:**

1. Collect all plane-point triples from A's `side`s and B's `side`s into a single
   point cloud P.
2. Compute the convex hull H = QuickHull(P). H is a closed convex polyhedron defined
   by a set of outward-facing planes.
3. Validate: H must be non-degenerate (volume > 0). If degenerate (all points
   coplanar), emit `hull_degenerate` error.
4. Validate: H's faces must all be convex polygons. If any face is non-convex (rare
   for QuickHull output), triangulate the face and emit additional sides.
5. Emit H as a single `solid` (one `side` per hull face), with clockwise-from-outside
   winding derived from each face's outward normal.
6. If the user needs the brush split (e.g. for visleaf granularity), use `subtract`
   or `intersect` to compose the desired decomposition — `hull` always returns the
   single minimal convex brush.

**Why two operations:**"Boolean union" (set-theoretic OR of
two volumes) and "convex hull" (smallest enclosing convex volume) are
mathematically distinct. The boolean union of two overlapping cubes in an L-shape is
non-convex, whereas the convex hull fills the concavity. MapDSL exposes both:

- `union` = boolean union (cheap: emit both verbatim; VBSP resolves overlap).
- `hull` = convex hull (compiler computes the single envelope).

For L-shapes that need to remain non-convex, use `union` (multiple brushes). For
rounded envelopes, use `hull` (single brush). There is no third "split a non-convex
hull into multiple brushes" operation — that requires BSP partitioning and is left to
Hammer's Hollow/Carve workflows (use `subtract` to compose it manually).

**Warning:** `subtract` is the same operation as Hammer's Carve command, which is
notorious for producing messy brushwork. The compiler will warn if the subtraction
produces a brush with > 12 sides or non-axis-aligned planes.

### 5.12 `mirror(brush, plane)` — reflect across a plane

 Two canonical plane-spec forms are accepted (the
previous third form `plane = X` is redundant and not accepted). All worked
examples use the axis-aligned `plane x|y|z = C` form unless an arbitrary plane
is required.

```
brush "wall_e" {
  mirror(ref("wall_w"), plane x = 0)        // axis-aligned: reflect across X=0
}

brush "floor_south" {
  mirror(ref("floor_north"), plane y = 0)   // axis-aligned: reflect across Y=0
}

brush "skew_wall" {
  mirror(ref("template"), plane = (0 0 0) (1 1 0))   // arbitrary plane: through (0 0 0) with normal (1 1 0)
}
```

Reflects the source brush across the named plane. Plane specifications:

| Form | Meaning | Use case |
|---|---|---|
| `plane x = C` | The X = C plane (axis-aligned). | Standard left/right mirroring. |
| `plane y = C` | The Y = C plane (axis-aligned). | Standard front/back mirroring. |
| `plane z = C` | The Z = C plane (axis-aligned). | Standard top/bottom mirroring. |
| `plane = (px py pz) (nx ny nz)` | Arbitrary plane through `(px py pz)` with outward unit normal `(nx ny nz)`. | Diagonal / non-axis-aligned mirroring. |

Winding order of each face is reversed so the mirrored brush faces outward. Texture UVs
are preserved by default (`lock = true`); they are mirrored along the reflection axis.

`ref("name")` references a previously-declared brush by its MapDSL name (see §9.1 and
the forward-reference rule in §4.17.1 below).

### 5.13 `array(brush, count, offset)` / `array(brush, rows, cols, row_offset, col_offset)` — array

```
brush "pillars" {
  array(ref("pillar_template"), count = 8, offset = (128 0 0))
  // emits 8 brushes at (0 0 0), (128 0 0), (256 0 0), ..., (896 0 0)
}

brush "grid_of_lights" {
  array(ref("light_block"), rows = 4, cols = 6, row_offset = (0 256 0), col_offset = (256 0 0))
  // emits 24 brushes on a 4×6 grid
}

brush "spiral_stairs" {
  array(ref("step"), count = 16, offset = (0 0 16), rotate = (z, 22.5deg))
  // each step is rotated 22.5° about Z and lifted 16 units
}
```

Variants:

- **Linear array**: `count` copies along a translation `offset`.
- **Grid array**: `rows × cols` copies on a 2D grid.
- **Radial array**: `count` copies around a center, each rotated by `360deg / count`.
  Use `array(ref(...), count = 12, rotate = (z, 30deg), around = (0 0 0))`.
- **Compound transforms**: combine `offset`, `rotate`, and `scale` for staircase spirals,
  DNA helixes, etc.

### 5.14 `translate(brush, vec)` / `rotate(brush, axis, angle)` / `scale(brush, factor)` — transforms

```
brush "moved_pillar" {
  translate(ref("pillar_template"), (256 0 0))
}

brush "tilted_panel" {
  rotate(ref("panel_template"), axis = y, angle = 30deg)
}

brush "scaled_block" {
  scale(ref("block_template"), factor = 2.0)
}
```

Transforms apply to the brush's plane points (and to its texture UVs if `lock = true`).
Multiple transforms can be chained:

```
brush "final_pos" {
  translate(rotate(scale(ref("base"), 2.0), axis = z, angle = 45deg), (128 128 0))
}
```

`scale` is uniform by default; non-uniform scale is supported but emits a warning (it
can break convexity invariants and produce non-axis-aligned planes that Hammer re-snaps,
losing precision).

### 5.15 Summary table of all brush shapes and helpers

| # | Construct | Syntax | Output |
|---|---|---|---|
| 1 | Raw planes | `planes { plane (p1)(p2)(p3) mat=…; … }` | 1 brush, sides = input planes |
| 2 | Cuboid | `box (min) (max)` | 1 brush, 6 sides |
| 3 | Cube | `cube S at (x y z)` | 1 brush, 6 sides |
| 4 | Wedge/ramp | `wedge (min) (max) dir = ±x\|±y\|±z` | 1 brush, 5–6 sides |
| 5 | Cylinder | `cylinder (cx cy cz) radius R height H segments N axis = A` | 1 brush, N+2 sides |
| 6 | Polyhedron | `polyhedron [(p1) (p2) …]` | 1 brush, hull sides |
| 7 | Extrude | `extrude [(x y)…] dir = D distance H` | 1 brush, 2+N sides |
| 8 | Revolve | `revolve [(r h)…] axis = A segments N` | 1 brush, segment quads |
| 9 | Stairs | `stairs (cx cy cz) width W height H count N dir = D step_depth = D` | group of N brushes |
| 10 | Arch | `arch (cx cy cz) radius R width W height H segments N start = A end = B` | group of N brushes |
| 11 | Hollow | `hollow(box(...), thickness T)` | 6 brushes (room shell) |
| 12 | CSG subtract | `subtract(A, B)` | 1+ brushes |
| 13 | CSG intersect | `intersect(A, B)` | 1 brush (if non-empty) |
| 14 | Boolean union | `union(A, B)` | `count(A)+count(B)` brushes (verbatim passthrough; VBSP resolves overlap) |
| 14b | Convex hull | `hull(A, B)` | 1 convex brush (QuickHull envelope) |
| 15 | Mirror | `mirror(ref("name"), plane x\|y\|z = C)` or `plane = (p) (n)` | 1 brush |
| 16 | Array linear | `array(ref("x"), count = N, offset = (x y z))` | N brushes |
| 17 | Array grid | `array(ref("x"), rows = R, cols = C, row_offset = …, col_offset = …)` | R×C brushes |
| 18 | Array radial | `array(ref("x"), count = N, rotate = (axis, ang), around = (x y z))` | N brushes around center |
| 19 | Translate | `translate(ref("x"), (x y z))` | 1 brush |
| 20 | Rotate | `rotate(ref("x"), axis = A, angle = θ)` | 1 brush |
| 21 | Scale | `scale(ref("x"), factor = F)` | 1 brush |

---

## 6. Texture Mapping

### 6.1 Default material

The header-level `default_mat` sets the global default material. If unset, it defaults to
`tools/toolsnodraw` (the Source convention for invisible faces). Every face that does not
specify a `mat` inherits this default.

```
default_mat = "TOOLS/TOOLSNODRAW"
default_mat_visible = "DEV/REFLECTIVE_WALL"   // alternate default for visible faces
```

 **`default_mat` and `default_mat_visible` semantics:**

| Field | Default value | Applies to |
|---|---|---|
| `default_mat` | `"TOOLS/TOOLSNODRAW"` | Every face that does not specify a `mat` and does not match the "visible" rule below. |
| `default_mat_visible` | unset (no separate visible default) | Faces marked visible — see rule below. If unset, falls back to `default_mat`. |

**"Visible" face rule (canonical):** A face is **visible** if and only if its outward
normal points **out of the brush's interior toward the enclosing room volume**. In
practice this is approximated by:

- For world brushes: a face is visible if its outward normal points toward the
  nearest empty space (i.e. NOT toward another solid). The compiler performs a
  one-pass coplanarity check against all other world brushes at the same plane;
  faces that are flush against another brush's face are "hidden" (use `default_mat`);
  faces exposed to air are "visible" (use `default_mat_visible` if set).
- For entity brushes (`func_detail`, `func_door`, etc.): ALL faces are visible
  (entities do not seal the map; every face renders).

**Why this rule:** The Source convention is that faces you'll never see (the inside
of a wall, the bottom of a floor, the back of a func_detail) get
`TOOLS/TOOLSNODRAW` to save lightmap and texture memory; faces you will see get the
real material. The `default_mat_visible` KV lets the LLM author a map with a single
"dev texture" for all visible faces and let `default_mat` handle the unseen ones
automatically.

**Backward-compat:** If `default_mat_visible` is unset, ALL faces use `default_mat`
(legacy behaviour). If only `default_mat` is set, the visible/hidden distinction is
still computed but both visible and hidden faces resolve to the same `default_mat`
value (so the rule is a no-op).

### 6.2 Per-face material assignment

Inside a brush, the `mat` key sets the default for all faces; a `face` block overrides
individual faces:

```
brush "door_frame" {
  box (-32 -8 0) (32 8 128)
  mat = "WOOD/WOODDOOR001A"          // default for sides + top
  face +z { mat = "TOOLS/TOOLSNODRAW" }   // top invisible (it's a header)
  face -z { mat = "TOOLS/TOOLSNODRAW" }   // bottom invisible
}
```

### 6.3 Texture alignment helpers

| Helper | Effect |
|---|---|
| `align = world` | Reset uaxis/vaxis to nearest world axes perpendicular to face normal (default for axis-aligned faces). **Texture grid is shared seamlessly across adjacent coplanar AND perpendicular faces** — a wall and the floor it meets will have continuous texture coordinates at the seam. |
| `align = face` | Reset uaxis/vaxis to lie in face plane; reset origin to face's bottom-left vertex. Adjacent faces do NOT share a continuous grid. |
| `align = fit` | Scale texture to exactly fill the face polygon (requires texture pixel dimensions from VMT lookup). |
| `align = center` or `C` | Center the texture on the face polygon. |
| `align = L` / `R` / `T` / `B` | Justify texture to left/right/top/bottom edge of face polygon. |
| `rotate_texture = θ` | Rotate uaxis/vaxis basis by θ degrees about the face normal. |
| `lock = true/false` | Whether texture offsets follow geometry transforms (default `true`). |

These mirror Hammer's Face Edit Dialog buttons (six Justify buttons + Align: World/Face).

### 6.4 UV axis specification

For full control, the Valve 220 projection form is supported verbatim:

```
uaxis = [1 0 0 0] 0.25
vaxis = [0 0 -1 0] 0.25
```

Format: `[Ux Uy Uz Uoffset] Uscale`. The bracketed vector is the texture's U direction
in world space plus the translation; the trailing number is the overall scale
(`1.0` = 1 texel per Hammer unit; `0.25` = 4 HU per texel).

The compiler normalises the direction portion to a unit vector on emit (Hammer does this
but does not strictly require it).

### 6.5 Lightmap scale

`lightmap = N` sets luxel size in Hammer units per luxel (default `16`). Lower values =
sharper lighting, larger compile time and memory.

```
face +z { lightmap = 4 }     // sharp shadow detail
face +x { lightmap = 32 }    // blurry, cheap
```

### 6.6 Smoothing groups

`smooth = [g1 g2 g3 …]` sets smoothing group membership (groups 1–32). The compiler ORs
the bits into the `smoothing_groups` integer:

```
face +x { smooth = [1 2] }     // → smoothing_groups "3"
face +y { smooth = [1 2] }     // shared smoothing with +x → phong-shaded seam
face +z { smooth = [] }        // → smoothing_groups "0" (no smoothing)
```

Adjacent faces sharing a smoothing group have lighting interpolated (phong-shaded)
across their shared edge. Up to 32 groups per map.

---

## 7. Entity System

### 7.1 Point entities

```
entity "player_spawn" info_player_start {
  origin = 0 -128 8
  angles = 0 90 0
}

entity "sun" light_environment {
  origin = 0 0 256
  angles = -45 60 0           // pitch yaw roll: -45° sun angle
  _light = #FFFFFF 600         // sun color + brightness
  _ambient = #8090A0 80         // sky ambient color + brightness
  SunSpreadAngle = 0
}

entity "table_light" light {
  origin = 128 64 192
  _light = #FFE3BB 200
  _constant_attn = 0
  _linear_attn = 0
  _quadratic_attn = 1
  _fifty_percent_distance = 256
  _zero_percent_distance = 512
}

entity "spot" light_spot {
  origin = 0 0 256
  angles = 90 0 0              // pointing straight down
  _light = #FFFFFF 300
  _cone = 60                   // outer cone angle
  _inner_cone = 30             // inner cone angle
  _exponent = 1
  _constant_attn = 0
  _linear_attn = 0
  _quadratic_attn = 1
}

entity "barrel" prop_static {
  origin = 256 0 0
  angles = 0 0 0
  model = "props_c17/oildrum001.mdl"
  skin = 0
  solid = 6                     // 0=not solid, 6=use model hull
  fademindist = -1
  fademaxdist = -1
}

entity "trigger_marker" info_target {
  origin = 0 0 64
  targetname = relay_anchor
}
```

### 7.2 Brush entities

A brush entity wraps one or more `brush` blocks:

```
entity "door1" func_door {
  origin = 0 0 0
  movedir = 0 1 0              // slide direction (angles: pitch yaw roll)
  speed = 100
  lip = 4                       // how far the door sticks out when "open"
  wait = 4                      // auto-close after 4 seconds (-1 = never)
  dmg = 0                       // damage dealt when blocked
  noise1 = "doors/door_move1.wav"
  noise2 = "doors/door_stop1.wav"
  spawnflags = StartsOpen       // emit spawnflags "1"
  brush {
    box (-32 -8 0) (32 8 128)
    mat = "WOOD/WOODDOOR001A"
  }
}

entity "trigger_room" trigger_multiple {
  wait = 4                      // refire delay
  filtername = filter_player_only
  spawnflags = 1                // clients only
  brush {
    box (-256 -256 0) (256 256 128)
    mat = "TOOLS/TOOLSTRIGGER"   // mandatory for trigger volumes
  }
  output OnStartTouch -> door1.Open() after 0s
  output OnEndTouch -> door1.Close() after 0s
}

entity "secret_door" func_door_rotating {
  origin = 0 0 64               // pivot point for rotation
  angles = 0 90 0
  distance = 90                  // open 90°
  speed = 50
  spawnflags = StartsOpen | Toggle
  brush {
    box (-32 -4 0) (32 4 128)
    mat = "STONE/STONEWALL001A"
  }
}
```

### 7.3 Entity shortcuts

MapDSL ships with shortcuts that expand to the full entity declaration:

| Shortcut | Expands to |
|---|---|
| `light "name" at (x y z) color #RRGGBB brightness N` | `entity "name" light { origin = (x y z); _light = #RRGGBB N }` |
| `light_spot "name" at (x y z) angles (P Y R) cone N color #RRGGBB brightness N` | Full `light_spot` entity. |
| `light_environment "name" at (x y z) angles (P Y R) sun_color #RRGGBB sun_brightness N ambient_color #RRGGBB ambient_brightness N` | Full `light_environment`. |
| `player_spawn at (x y z) angles (P Y R)` | `entity info_player_start`. |
| `skybox "name"` (top-level) | Sets `world.skyname = "name"`. |
| `cubemap at (x y z)` | `entity env_cubemap { origin = (x y z) }`. |
| `ladder { brush { box ... } }` | `entity func_ladder { brush { ... } }`. |
| `trigger_multiple "name" { bounds = box(...); outputs... }` | Full brush entity with one solid. |
| `trigger_once "name" { bounds = box(...); outputs... }` | Same, `trigger_once` class. |
| `prop "name" model "path.mdl" at (x y z)` | `entity prop_static { origin = ...; model = ... }`. |

### 7.4 Origin keyvalue handling

For **point entities**, `origin` is the spawn position (entity's anchor in world space).

For **brush entities**, `origin` is the **local-frame origin** — the point the brush
moves/rotates around when animated (`func_door_rotating`, `func_rotating`,
`func_tracktrain`). If omitted, the compiler auto-computes it as the brush bounding box
center; this matches Hammer's default behaviour but is often not what you want for a
rotating door (you typically want the pivot at the hinge, not the center).

```
entity "rotating_panel" func_door_rotating {
  origin = -32 0 0              // pivot at the left edge
  angles = 0 90 0
  distance = 90
  brush {
    box (-32 -4 0) (32 4 128)
    mat = "METAL/METALWALL001A"
  }
}
```

### 7.5 Spawnflags as named flags

Each entity class defines its spawnflag bits via the FGD. MapDSL ships with FGD
definitions for ~200 common Source 1 entity classes. Within an entity block, you can
list flags by name and OR them together:

```
entity "button" func_button {
  spawnflags = DontMove | Toggle | TouchActivates | DamageActivates
  // → spawnflags "1024 + 32 + 16 + ... = N"
}
```

The flag names are normalised (spaces stripped, case-insensitive). For classes without
an FGD definition, fall back to a raw int:

```
spawnflags = 1024
```

### 7.6 Common entity keyvalues (inherited by all entities)

| Key | Type | Notes |
|---|---|---|
| `targetname` | sz | Entity name (for I/O). Optional but recommended. |
| `origin` | vertex | Position (point) or local-frame origin (brush). |
| `angles` | angles (P Y R) | Rotation in degrees. |
| `spawnflags` | int / flag list | Per-class flag bitmask. |
| `parentname` | targetname | Parent for hierarchy/attachment. |
| `rendermode` | int | 0=normal, 1=color, 4=solid, 5/7=additive, 9=glow, 10=world-space glow. |
| `renderamt` | int | Alpha 0–255. |
| `rendercolor` | rgb | Tint. |
| `renderfx` | int | Render FX enum (pulse, flicker, hologram). |
| `fademindist` / `fademaxdist` | dec | Fade distances. |
| `fadescale` | dec | Multiplier on fade distances. |
| `vscripts` | sz | Space-delimited VScript list. |
| `thinkfunction` | sz | Function called every 100 ms. |
| `ResponseContext` | sz | Pre-set response contexts. |
| `disablereceiveshadows` / `disableshadows` | bool | Shadow toggles. |

---

## 8. I/O Connections — First-Class Syntax

Entity I/O in raw VMF is a `connections {}` sub-block on each entity containing
`"OutputName" "Target,Input,Param,Delay,TimesToFire"` strings. Hammer crashes if any
non-final field is omitted, the format is comma-separated with implicit empty fields,
and the same key must be repeated for multiple outputs on the same event.

MapDSL lifts I/O to a first-class connection-graph syntax, with the following properties:

- **One connection per line** — easy to read, easy for LLMs to generate.
- **Arrow notation** — visually mirrors dataflow.
- **Defaults** for parameter (empty string), delay (0s), and times-to-fire (1).
- **Special targets** — `!activator`, `!caller`, `!self`, `!player`, `!world`.
- **Universal inputs** — `Set*`, `AddOutput`, `Kill`, `FireUser1`–`FireUser4`, `Use`.

### 8.1 Syntax

```
output <OutputName> -> <Target>.<Input>(<Param>)? after <Delay>?s? fire <Times>?
```

| Field | Required | Default | Notes |
|---|---|---|---|
| `OutputName` | yes | — | Defined by the source entity's class (e.g. `OnTrigger`, `OnStartTouch`, `OnBreak`, `OnPressed`, `OnMapSpawn`). |
| `Target` | yes | — | `targetname` of the destination entity, or a special keyword (`!activator`, `!caller`, `!self`, `!player`, `!world`). |
| `Input` | yes | — | Input method name on the target (e.g. `Open`, `Close`, `Kill`, `Color`, `SetHealth`). |
| `Param` | no | `""` | Optional parameter. Quoted if it contains spaces or commas. |
| `Delay` | no | `0s` | Seconds to wait before firing. Accepts `0.5s`, `1.23s`, or bare `0.5`. |
| `Times` | no | `1` | `1` = once, `-1` = forever, `N` = N times. |

### 8.2 Examples

```
// Simple immediate fire.
output OnPressed -> door1.Open()

// With parameter (entity receives "255 0 0" as input parameter).
output OnStartTouch -> light1.Color(#FF0000)

// With delay (fires 0.5 seconds after OnTrigger).
output OnTrigger -> relay1.Trigger() after 0.5s

// Fire forever.
output OnThink -> counter1.Add(1) after 0s fire -1

// Fire five times then stop.
output OnBreak -> spawn_counter.Add(1) fire 5

// Special target: kill the activator.
output OnBreak -> !activator.Kill()

// Universal input: AddOutput at runtime.
output OnTrigger -> !self.AddOutput("rendermode 4")

// Multiple outputs on the same event.
output OnStartTouch -> door1.Open() after 0s
output OnStartTouch -> door2.Open() after 0s
output OnStartTouch -> relay1.Trigger() after 0.5s

// Empty parameter (use empty quotes — Hammer requires the comma to be present).
output OnTrigger -> door1.Color("")

// Targeting a class (all entities of that class receive the input).
output OnTrigger -> light.TurnOff()
```

### 8.3 Compilation to VMF

Each `output …` line compiles to one property under the entity's `connections` block:

```
// MapDSL:
// output OnStartTouch -> door1.Open() after 0s
// output OnStartTouch -> relay1.Trigger() after 0.5s fire -1

// Emitted VMF:
connections
{
    "OnStartTouch" "door1,Open,,0,1"
    "OnStartTouch" "relay1,Trigger,,0.5,-1"
}
```

The compiler validates:

- `Target` is non-empty (Hammer crashes otherwise).
- `Input` is non-empty (Hammer crashes otherwise).
- `Param` field is always emitted (even if empty, the comma must be present).
- `Delay` field is always emitted (defaults to `0`).
- `TimesToFire` defaults to `1` (may be omitted — Hammer sets it to 1).

### 8.4 Inputs (not stored in VMF)

Inputs are *not* stored in VMF — they are resolved at runtime by tracing other entities'
outputs. MapDSL provides an editor-only `input` declaration for documentation and
round-tripping (it is stripped on emit):

```
entity "door1" func_door {
  input Open()                   // documentation only; not emitted
  input Close()
  input Toggle()
  output OnFullyOpen -> ...
}
```

---

## 9. QOL Features

### 9.1 Named references (instead of integer IDs)

VMF requires every `solid`, `side`, `entity`, `group`, and `visgroup` to have a unique
integer `id`. Maintaining these counters across a long LLM generation is a top failure
mode (the model loses track, duplicates IDs, or skips numbers — all of which corrupt the
file).

MapDSL eliminates IDs entirely. The compiler walks the tree once at emit time and assigns
sequential IDs per kind:

```
// MapDSL                                    // Emitted VMF
brush "wall_n" { ... }                       solid { "id" "1" ... }
brush "wall_s" { ... }                       solid { "id" "2" ... }
entity "door1" func_door { ... }             entity { "id" "1" ... }
entity "spawn" info_player_start { ... }     entity { "id" "2" ... }
```

Entities are referenced by name (`door1`, `relay1`), never by ID.

### 9.2 Auto-ID assignment

The compiler maintains four independent ID counters (solids, sides, entities, groups),
each starting at 1 and incrementing per object of that kind emitted. Visgroup IDs start
at 1 and increment per visgroup. The `world` block always gets `"id" "1"`. The
`versioninfo.mapversion` increments on each compile.

### 9.3 Grid snapping

The header `grid = N` directive sets the global snap distance. All coordinates in
subsequent blocks are snapped to multiples of `N` (rounding to nearest). This lets the
LLM emit "logical" coordinates (10, 20, 30) that the parser rounds to grid-aligned
values, instead of forcing the model to do arithmetic:

```
mapdsl v1
grid = 16

brush "wall" {
  box (-10 -10 0) (250 250 128)         // snaps to (-16 -16 0) (256 256 128)
  mat = "BRICK/BRICKWALL031B"
}
```

Hammer grid sizes are powers of two: 1, 2, 4, 8, 16, 32, 64, 128, 256, …, 1024. The
compiler validates that `grid` is a power of two and warns if it is not.

To disable snapping for individual coordinates, suffix with `!`:
`box (-10! -10 0) (250 250 128)` leaves the X coordinate unsnapped.

 The optional header `show_grid = true | false` directive controls
whether Hammer's grid overlay is rendered in the 2D/3D viewports when the emitted VMF is
loaded. This is a pure editor display preference — it does **not** affect compile output,
geometry, or snapping behaviour. If omitted, the compiler emits the Hammer default
(`"bShowGrid" "1"`). Example:

```
mapdsl v1
grid = 16
show_grid = false      // editor: hide grid overlay in Hammer viewports
```

Other Hammer `viewsettings` keys (`bSnapToGrid`, `bShow3dGrid`, `nGridSpacing`,
`bShowLogicalGrid`) are auto-emitted with sensible defaults derived from `grid` and
`show_grid`; they are not exposed as MapDSL header KVs. Advanced users can override
them via the raw-KV escape hatch (`@raw_viewsettings_kv` annotation) or by
hand-editing the emitted VMF.

### 9.4 Prefab / include system

 Full contract below. All `$var` arithmetic uses the bare
form (see §4.16.1) — no `expr()` wrapper required.

```
include "prefabs/staircase_8step.mapdsl"
include "prefabs/doorway.mapdsl" as door

prefab "staircase" {
  params {
    height = 128
    width  = 64
    steps  = 8
  }
  brush "step_1" { wedge (-$width / 2 0 0) ($width / 2 16 $height / $steps) dir = +x }
  // ...
}

instance "staircase" at (256 0 0) {
  params { height = 256, steps = 16 }
}

instance "door.doorway" at (0 256 0) {
  params { width = 96 }
}
```

#### 9.4.1 File resolution

| Path form | Resolves to |
|---|---|
| `"prefabs/staircase.mapdsl"` (relative) | Relative to the directory of the including file. |
| `"/maps/prefabs/staircase.mapdsl"` (leading `/`) | Relative to the project root (the directory containing the top-level `mapdsl` file). |
| `"${MAPDSL_LIB}/staircase.mapdsl"` (`${VAR}` expansion) | Environment-variable-expanded absolute path. Useful for shared prefab libraries. |

The compiler tracks include paths in a visited-set; circular includes are rejected
with `circular_include` error showing the chain (`a.mapdsl → b.mapdsl → a.mapdsl`).

#### 9.4.2 Namespaces

`include "..." as <ns>` prefixes every declaration in the included file with `<ns>.`:

```
include "prefabs/doorway.mapdsl" as door

// The doorway.mapdsl file declares `prefab "doorway" { ... }`.
// After namespacing, the prefab is referenced as `door.doorway`:

instance "door.doorway" at (0 256 0) { params { width = 96 } }
```

Namespacing prevents name collisions when two prefab libraries define a prefab with
the same name. Without `as`, the included file's declarations merge into the
including file's global namespace (collisions produce a `name_collision` error).

#### 9.4.3 Parameter typing

`prefab` parameters are untyped at declaration; their type is inferred from the
default value:

```
prefab "staircase" {
  params {
    height = 128       // number (int)
    width  = 64        // number (int)
    steps  = 8         // number (int)
    mat    = "STONE/STONESTEP001A"   // string
    origin = (0 0 0)   // coord (3-tuple)
  }
  ...
}
```

When an `instance` overrides a parameter, the override value must match the declared
type (mismatch produces `param_type_mismatch` error):

```
instance "staircase" at (0 0 0) {
  params { height = "256" }    // ✗ error: expected number, got string
  params { height = 256 }       // ✓
}
```

#### 9.4.4 Parameter scoping

`$param_name` is interpolated inside the `prefab` block. Parameters are NOT visible
outside the prefab body — they do not pollute the including file's variable scope:

```
let height = 64                    // global height (outside prefab)
prefab "staircase" {
  params { height = 128 }          // prefab-local height (shadows global within body)
  brush "step_1" { wedge (0 0 0) ($height 16 16) }    // uses prefab-local height=128
}

// Outside the prefab, $height still refers to the global = 64.
brush "block" { box (0 0 0) ($height $height $height) }   // → (0 0 0) (64 64 64)
```

#### 9.4.5 Instance emission

An `instance` block:

1. Looks up the named prefab (resolves through namespaces if dotted).
2. Substitutes the override params into the prefab body (defaults fill in missing params).
3. Emits the prefab body's brushes/entities at the world position specified by `at (x y z)`,
   translated by `(x, y, z)`.
4. Each instance gets a fresh copy of the prefab's brushes (NOT a reference);
   the emitted VMF contains the full expanded brushes.

`instance` does NOT emit a `func_instance` entity (that's a separate Hammer-side feature
for runtime instancing). MapDSL's `instance` is a compile-time expansion — the resulting
VMF contains the prefab's brushes inlined into the parent map.

#### 9.4.6 Worked prefab example

```
// File: prefabs/staircase.mapdsl
prefab "staircase" {
  params { height = 128, width = 64, steps = 8 }
  brush "rail_left"  { box (-$width / 2 -8 0) (-$width / 2 + 8 0 $height)  mat = "METAL/METALWALL001A" }
  brush "rail_right" { box ( $width / 2 -8 0) ( $width / 2 + 8 0 $height)  mat = "METAL/METALWALL001A" }
  // ... steps ...
}

// File: maps/level_01.mapdsl
include "prefabs/staircase.mapdsl"

instance "staircase" at (256 0 0) {
  params { height = 192, steps = 12 }
}

instance "staircase" at (512 0 0) {
  params { height = 256, steps = 16, width = 96 }
}
```

Each `instance` emits a complete set of staircase brushes at the specified position.

Prefabs are the primary defence against long-context drift (failure mode #8 in the
LLM-design research). A 10,000-brush map can be expressed as 200 instances of 50
prefabs, each prefab being a self-contained ~30-line file.

### 9.5 Variables and expressions

 `let` declares a variable at any scope. `$name` interpolates. Bare
arithmetic is permitted inside `$var` tokens (see §4.16.1 for the full rule); the
`expr(...)` wrapper is an optional alias.

```
let room_size   = 512
let ceiling_h   = 192
let wall_thick = 8
let wall_mat    = "BRICK/BRICKWALL031B"

brush "room_shell" {
  hollow(box (-$room_size -$room_size 0) ($room_size $room_size $ceiling_h), thickness $wall_thick)
  mat = $wall_mat
}

let step_count = $ceiling_h / 16            // 12 steps for a 192-high staircase (bare arithmetic)
brush "staircase" {
  // step_depth (was step_h) is the step RUN.
  stairs (0 0 0) width 128 height $ceiling_h count $step_count dir = +y step_depth = 16
}
```

**Supported operators (single canonical list — also in §4.16.1):**

- Arithmetic: `+ - * / %`
- Comparison: `< > <= >= == !=`
- Logical: `&& ||`
- Functions: `min(...)`, `max(...)`, `abs(...)`, `sin(...)`, `cos(...)`, `sqrt(...)`,
  `deg(...)`, `rad(...)`
- Constants: `pi`, `tau`

Variable types: number, string, coord (3-tuple), list (see §4.16.0).

### 9.6 Comments

```
// Full-line comment.
brush "wall" {
  box (-256 -256 0) (256 256 128)   // trailing inline comment
  mat = "BRICK/BRICKWALL031B"
}
```

`//` is the only comment syntax. Comments are preserved by the compiler and re-emitted
as `//` lines above the corresponding VMF block (Hammer strips them on round-trip, but the
DSL re-inserts them on each compile).

### 9.7 Annotation / metadata escapes

`@key = value` annotations on any block let the LLM "think out loud" without affecting
the compiled map:

```
brush "door_frame" {
  @author = "alice"
  @note   = "this is the doorway header; see ticket #4321"
  @todo   = "re-texture with dev/measure"
  box (-32 -8 0) (32 8 128)
  mat = "WOOD/WOODDOOR001A"
}
```

Annotations are stripped on emit (they do not appear in the VMF). They are preserved in
the DSL source for documentation and CRANE-style reasoning escapes.

### 9.8 Error reporting

The compiler performs **parse-time, semantic, and emit-time validation** with helpful,
line-numbered error messages. Errors abort emit; warnings are printed but emit proceeds
(unless `--strict` is passed, in which case warnings become errors).

#### 9.8.1 Validation phases

| Phase | When | What it checks |
|---|---|---|
| **Parse-time**| As each block is read | Syntax: balanced braces, valid tokens, well-formed `key = value` lines, recognized shape names, recognized attribute names. |
| **Semantic**| After AST is fully built, before emit | Reference resolution (every `ref("name")` resolves to a known brush; every `output -> tgt.In()` resolves to a known entity or special target), type checking (variable types match use sites), spawnflag validation against FGD, grid power-of-two, `face = ...` selector resolves on displacement bases, prefab parameter types match declared defaults. |
| **Emit-time**| During VMF generation | Brush convexity, plane-winding (clockwise-from-outside), plane-point non-collinearity, displacement face is 4-sided, side-count limits (≤ 65,536 sides/map, ≤ ~16,000 brushes/map), entity-count limits. |

Each phase emits messages of one of three severities:

- **Error** — emit aborts. The VMF is NOT produced.
- **Warning** — emit proceeds. The VMF is produced but may not load cleanly in Hammer.
- **Info** — informational; default verbosity is silent (use `-v` to see).

#### 9.8.2 Error class catalogue

| Error class | Severity | Example message |
|---|---|---|
| Brush not convex | error | `Error: brush "L_shape" at line 42 is concave (vertices [3,7,9] form a non-convex hull). Split into 2 brushes.` |
| Plane winding wrong | warning | `Warning: side 3 of brush "wall_n" at line 17 has CCW winding (face inward). Auto-correcting.` |
| Plane points collinear | error | `Error: side 2 of brush "ramp" at line 23: plane points (0 0 0) (0 0 8) (0 0 16) are collinear.` |
| Targetname not defined | warning | `Warning: entity "door1" at line 35 references undefined target "door_nonexistent" in output OnTrigger.` |
| Spawnflag name unknown | error | `Error: entity "door1" at line 35: spawnflag "FooBarBaz" is not defined for func_door. Available: StartsOpen, Toggle, PassesBlockBullets, ...` |
| Brush has <4 sides | error | `Error: brush "tetra" at line 8: only 3 sides defined; minimum is 4.` |
| Displacement on brush entity | error | `Error: displacement "terrain" at line 50 cannot be on entity "func_brush"; displacements must be world brushes.` |
| Displacement power invalid | error | `Error: displacement "terrain" at line 50: power=5 not in {2,3,4}.` |
| Multiple world blocks | error | `Error: only one world block permitted; second world block at line 78.` |
| Forward reference | error | `Error: brush "other_wall" at line 56: ref("not_yet_defined") references a brush declared later (line 60). Forward references are not permitted; reorder or use include.` |
| Circular include | error | `Error: circular include: a.mapdsl includes b.mapdsl includes a.mapdsl.` |
| Grid not power of two | warning | `Warning: grid = 24 is not a power of two; rounding to 32.` |
| Side-count overflow | error | `Error: projected total sides (70,000) exceeds engine limit (65,536). Use fewer array copies or convert details to func_detail.` |
| Entity-count overflow | warning → error | `Warning: entity count (1,900) at 90% of limit (2,048).` → `Error: entity count (2,048) at limit; cannot emit additional entities.` |
| Displacement face ambiguous | error | `Error: displacement "terrain" at line 50: base brush (cylinder) has multiple 4-sided faces. Specify `face = N` to disambiguate.` |
| Displacement face not quad | error | `Error: displacement "terrain" at line 50: selected face 3 has 5 sides; displacement face must be a quadrilateral.` |
| Degenerate base box | error | `Error: displacement "terrain" at line 50: base box (-512 -512 0) (512 512 0) has min_z == max_z (zero volume). Use a 3D box like (-512 -512 -16) (512 512 0).` |
| Hull degenerate | error | `Error: hull(...) at line 71: all input points are coplanar; cannot form a 3D hull.` |
| Stairs rise mismatch | warning | `Warning: stairs "main_stairs" at line 22: step_height × count (96) ≠ height (128). Staircase will end 32 HU short of declared height.` |
| `step_h` deprecated | warning | `Warning: stairs "main_stairs" at line 22: parameter `step_h` is deprecated; rename to `step_depth` (run per step).` |
| blend_mat unresolved | warning | `Warning: displacement "terrain" at line 50: blend_mat "NATURE/DIRTFLOOR001A" has no .vmt or lacks $basetexture2; blend will render as primary texture.` |
| `targetname` header override | warning | `Warning: entity "door1" at line 12: targetname KV "door_one" overrides header name "door1"; emitting "door_one".` |
| `times_to_fire` invalid | error | `Error: entity "door1" at line 14: output OnTrigger fire -5 — only 1, N≥0, or -1 (forever) are permitted.` |
| `spawnflags` form mix | error | `Error: entity "door1" at line 14: cannot mix OR-notation and list-notation in the same spawnflags declaration.` |
| `type_mismatch` | error | `Error: at line 8: variable $wall_mat (string) cannot be used in numeric context (count = $wall_mat).` |
| `comment_dropped_on_solid` | info | `Info: brush "wall_n" at line 17: comment = "..." is dropped on emit (Hammer strips editor.comments from solids).` |
| `array_size_warning` | warning | `Warning: array() at line 34 generates 1500 brushes; consider using prefab instead.` |

#### 9.8.3 Error message format

All messages follow the format:

```
<Severity>: <block_kind> "<name>" at line <N>: <message>
```

Or for top-level statements without a block name:

```
<Severity>: at line <N>: <message>
```

The `<block_kind>` is `brush`, `entity`, `displacement`, `visgroup`, `group`,
`prefab`, `instance`, or `file`. Line numbers are 1-indexed and refer to the MapDSL
source file (NOT the emitted VMF). Include-chained errors show the include stack:

```
Error: in file "prefabs/staircase.mapdsl" (included from maps/level_01.mapdsl:12):
       brush "step_3" at line 24 of staircase.mapdsl: ...
```

#### 9.8.4 Validation command-line flags

| Flag | Effect |
|---|---|
| `--strict` | Promote all warnings to errors. Useful for CI pipelines. |
| `--no-warn <class>` | Suppress a specific warning class (e.g. `--no-warn step_h_deprecated`). |
| `-v` / `--verbose` | Show info messages (default: silent). |
| `--validate-only` | Run parse + semantic + emit-time validation; do not write the .vmf. |
| `--max-sides <N>` | Override the default 65,536 side-count limit (clamp to engine max). |

#### 9.8.5 LLM-friendly error recovery

When the compiler encounters a parse error, it does NOT abort on the first error — it
records the error and attempts to recover by skipping to the next `}` or top-level
statement boundary, then continues parsing. This produces a list of all errors in a
single pass, which is more useful for an LLM that needs to correct multiple issues in
one revision cycle.

After parsing, the error list is printed in source-order with line numbers, and the
compiler exits with code 1 if any errors occurred (warnings do not affect exit code
unless `--strict` is set).

---

## 10. Worked Examples

This section presents five complete MapDSL programs that exercise every feature of the
language. Each is followed by the equivalent VMF that the compiler emits (abridged).

### 10.1 Example 1: A simple room

A 512×512×192 room with 4 walls, a floor, a ceiling, a door, a light, and a player spawn.

```
mapdsl v1
convention = source
grid = 16
sky = "sky_wasteland02"
default_mat = "TOOLS/TOOLSNODRAW"

let room = 256
let ceil_h = 192
let wall_mat = "BRICK/BRICKWALL031B"

brush "floor" {
  box (-$room -$room -8) ($room $room 0)
  mat = "CONCRETE/CONCRETEFLOOR001A"
}

brush "ceiling" {
  // bare arithmetic — no expr() wrapper required.
  box (-$room -$room $ceil_h) ($room $room $ceil_h + 8)
  mat = "TOOLS/TOOLSSKYBOX"
}

brush "wall_n" {
  box (-$room $room 0) ($room $room + 8 $ceil_h)
  mat = $wall_mat
}

brush "wall_s" {
  mirror(ref("wall_n"), plane y = 0)
}

brush "wall_e" {
  box ($room -$room 0) ($room + 8 $room $ceil_h)
  mat = $wall_mat
}

brush "wall_w" {
  mirror(ref("wall_e"), plane x = 0)
}

entity "door1" func_door {
  origin = 0 -256 0
  movedir = 0 1 0
  speed = 100
  wait = 4
  lip = 4
  spawnflags = Toggle
  brush {
    box (-32 -8 0) (32 8 128)
    mat = "WOOD/WOODDOOR001A"
  }
}

light "room_light" at (0 0 160) color #FFE3BB brightness 200

entity "player_spawn" info_player_start {
  origin = 0 0 8
  angles = 0 90 0
}
```

**Equivalent VMF (abridged):**

```
versioninfo { "editorversion" "400" "editorbuild" "..." "mapversion" "1" "formatversion" "100" "prefab" "0" }
visgroups { }
viewsettings { "bSnapToGrid" "1" "bShowGrid" "1" "nGridSpacing" "16" ... }
world {
  "id" "1" "mapversion" "1" "classname" "worldspawn" "skyname" "sky_wasteland02"
  // 6 solids: floor, ceiling, wall_n, wall_s, wall_e, wall_w
  solid { "id" "1" side { "id" "1" "plane" "(-256 -256 0) (256 -256 0) (256 256 0)" "material" "CONCRETE/CONCRETEFLOOR001A" "uaxis" "[1 0 0 0] 0.25" "vaxis" "[0 -1 0 0] 0.25" "rotation" "0" "lightmapscale" "16" "smoothing_groups" "0" } ... }
  // ... 5 more solids ...
}
entity {
  "id" "1" "classname" "func_door" "targetname" "door1" "origin" "0 -256 0" "movedir" "0 1 0" "speed" "100" "wait" "4" "lip" "4" "spawnflags" "32"
  solid { "id" "7" side { ... "material" "WOOD/WOODDOOR001A" ... } ... }
  editor { "color" "0 255 0" "visgroupshown" "1" "visgroupautoshown" "1" }
}
entity {
  "id" "2" "classname" "light" "origin" "0 0 160" "_light" "255 227 187 200"
  editor { ... }
}
entity {
  "id" "3" "classname" "info_player_start" "origin" "0 0 8" "angles" "0 90 0"
  editor { ... }
}
cameras { "activecamera" "-1" }
cordons { "active" "0" }
```

### 10.2 Example 2: A staircase using the stairs helper

A 16-step staircase rising 128 units, with a `func_detail` tie so it doesn't generate
per-step visleaf splits.

```
mapdsl v1
grid = 16

let stair_mat = "STONE/STONESTEP001A"

brush "main_stairs" {
  // step_depth is the step RUN (was step_h, misnamed).
  // func = detail on a multi-brush helper wraps all sub-brushes
  // in ONE func_detail entity (see §4.3.1).
  stairs (0 0 0) width 128 height 128 count 16 dir = +y step_depth = 16
  mat = $stair_mat
  func = detail                  // tie to func_detail (single entity containing 16 step brushes)
  smooth = [1]                   // smooth between adjacent steps
}
```

This expands to 16 wedge brushes wrapped in a `func_detail` entity, each with the
`STONE/STONESTEP001A` material and smoothing group 1.

**Equivalent VMF (abridged):**

```
entity {
  "id" "1" "classname" "func_detail"
  solid { "id" "1" side { "plane" "(-64 0 0) (64 0 0) (64 0 8)" "material" "STONE/STONESTEP001A" "smoothing_groups" "1" ... } ... }
  solid { "id" "2" side { "plane" "(-64 16 8) (64 16 8) (64 16 16)" "material" "STONE/STONESTEP001A" "smoothing_groups" "1" ... } ... }
  // ... 14 more steps ...
  editor { ... }
}
```

### 10.3 Example 3: An archway using the arch helper

A 90-degree arch (quarter-tunnel) connecting two corridors at right angles.

```
mapdsl v1
grid = 16

let arch_mat = "STONE/STONEWALL001A"

brush "corner_arch" {
  arch (0 0 0) radius 128 width 16 height 128 segments 8 start = 0deg end = 90deg
  mat = $arch_mat
  func = detail                    //  arch segments wrapped in func_detail
}

// Walls leading into the arch on both ends.
// Each approach wall gets `func = detail` so the prose matches
// the source: "all tied to a single func_detail group" is achieved by emitting
// each multi-brush helper as its OWN func_detail entity (per §4.3.1, each brush
// block with `func = detail` produces one func_detail). If you want a SINGLE
// func_detail entity containing BOTH the arch AND the two walls, use a single
// `brush` block with a `union(arch(...), box(...), box(...))` shape and
// `func = detail` on that block.
brush "wall_approach_a" {
  box (-128 -128 0) (128 -112 128)
  mat = $arch_mat
  func = detail
}

brush "wall_approach_b" {
  box (112 -128 0) (128 128 128)
  mat = $arch_mat
  func = detail
}
```

This emits 8 segment brushes (the arch) plus 2 approach walls. Each brush block
with `func = detail` compiles to its own `func_detail` entity (3 entities total:
`corner_arch`, `wall_approach_a`, `wall_approach_b`), each containing its own
sub-brushes per the §4.3.1 wrapping rule. To collapse them into a single
`func_detail`, use the `union(...)` form noted above.

**Equivalent VMF (abridged):**

```
entity { "id" "1" "classname" "func_detail"
  // 8 segment solids from the arch
  solid { "id" "1" ... }  ...  solid { "id" "8" ... }
  editor { ... }
}
entity { "id" "2" "classname" "func_detail"
  solid { "id" "9" "plane" "(-128 -128 0) (128 -128 0) (128 -112 128)" "material" "STONE/STONEWALL001A" ... }
  editor { ... }
}
entity { "id" "3" "classname" "func_detail"
  solid { "id" "10" "plane" "(112 -128 0) (128 -128 0) (128 128 128)" "material" "STONE/STONEWALL001A" ... }
  editor { ... }
}
```

### 10.4 Example 4: A trigger volume with I/O

A `trigger_multiple` that opens a door when the player enters and closes it 2 seconds
after they leave.

```
mapdsl v1
grid = 16

entity "door1" func_door {
  origin = 0 -256 0
  movedir = 0 1 0
  speed = 100
  wait = -1                        // never auto-close; we close it via I/O
  spawnflags = Toggle
  brush {
    box (-32 -8 0) (32 8 128)
    mat = "WOOD/WOODDOOR001A"
  }
}

entity "door_trigger" trigger_multiple {
  wait = 1                         // refire delay
  spawnflags = 1                   // clients only
  brush {
    box (-64 -384 0) (64 -128 16)   // trigger volume in front of door
    mat = "TOOLS/TOOLSTRIGGER"
  }
  output OnStartTouch -> door1.Open() after 0s
  output OnEndTouch -> door1.Close() after 2s
}
```

**Equivalent VMF (abridged):**

```
entity {
  "id" "1" "classname" "func_door" "targetname" "door1" "origin" "0 -256 0"
  "movedir" "0 1 0" "speed" "100" "wait" "-1" "spawnflags" "32"
  solid { "id" "1" ... }
  editor { ... }
}
entity {
  "id" "2" "classname" "trigger_multiple" "targetname" "door_trigger"
  "wait" "1" "spawnflags" "1"
  connections {
    "OnStartTouch" "door1,Open,,0,1"
    "OnEndTouch" "door1,Close,,2,1"
  }
  solid { "id" "2" ... "material" "TOOLS/TOOLSTRIGGER" ... }
  editor { ... }
}
```

### 10.5 Example 5: A displacement terrain

A 512×512 displacement with a sculpted hill in the center.

```
mapdsl v1
grid = 16

displacement "terrain_grid" {
  // base MUST be a real 3D box (min_z < max_z). The previous
  // example used (-512 -512 0) (512 512 0), which is a zero-volume degenerate
  // box that VBSP rejects. Now we use a 16-HU-thick slab.
  base = box (-512 -512 -16) (512 512 0)        // 3D box; thickness 16 HU
  // face selector — the TOP face (+z) of the slab becomes the
  // displacement surface. `face = top` is the default; it is explicit here
  // for documentation. For non-axis-aligned bases (cylinder, polyhedron),
  // use `face = N` (the Nth plane-list face, 0-indexed).
  face = top
  power = 3                                      // 9×9 vertex grid
  elevation = 0
  mat = "NATURE/GRASSFLOOR001A"
  blend_mat = "NATURE/DIRTFLOOR001A"             // metadata only — see §4.11.2

  // Auto-generated default grids (all zeros) are emitted for normals,
  // distances, offsets, offset_normals, alphas, triangle_tags, allowed_verts.

  // Sculpting helpers:
  paint at (0 0 0)    radius 256 height 64  falloff smooth
  paint at (-128 -64 0) radius 96  height 32  falloff smooth
  paint at (192 96 0) radius 64  height -24 falloff linear      // depression

  // Alpha blend: paint dirt on the south slope.
  paint_alpha at (-128 -64 0) radius 128 alpha 255 falloff smooth
  paint_alpha at (0 0 0)    radius 256 alpha 0   falloff smooth
}
```

The `paint` helpers expand to per-vertex `distances` and `normals` modifications. The
`paint_alpha` helper modifies the `alphas` grid. The compiler emits the full `dispinfo`
block with all seven sub-blocks populated.

**Equivalent VMF (abridged):**

```
world {
  "id" "1" "classname" "worldspawn" ...
  solid {
    "id" "1"
    side {
      "id" "1"
      // The +Z face is the displacement surface — it lies in
      // the plane z=0 (top of the 16-HU slab).
      "plane" "(-512 -512 0) (512 -512 0) (512 512 0)"
      "material" "NATURE/GRASSFLOOR001A"
      "uaxis" "[1 0 0 0] 0.25"
      "vaxis" "[0 -1 0 0] 0.25"
      "rotation" "0"
      "lightmapscale" "16"
      "smoothing_groups" "0"
      dispinfo {
        "power" "3"
        "startposition" "[-512 -512 0]"              //  auto-computed from the base face's bottom-left vertex
        "elevation" "0"
        "subdiv" "0"
        "flags" "0"
        normals {
          "row0" "0 0 1 0 0 1 0 0 1 0 0 1 0 0 1 0 0 1 0 0 1 0 0 1 0 0 1"
          "row1" "0 0 1 0 0 1 0 0 1 0 0 1 0 0 1 0 0 1 0 0 1 0 0 1 0 0 1"
          // ... 7 more rows, with the painted vertices modified ...
        }
        distances {
          "row0" "0 0 0 0 0 0 0 0 0"
          // ... 8 more rows, with painted distances ...
        }
        offsets { ... }                 // computed from normals + distances
        offset_normals { ... }          // default (0 0 1) grid
        alphas { ... }                   // 0..255 blend values
        triangle_tags { ... }            // 9 = flat & walkable
        allowed_verts { "10" "-1 -1 -1 -1 -1 -1 -1 -1 -1 -1" }
      }
    }
    // 5 more sides for the underlying slab:
    //   -Z (bottom, z=-16), +X, -X, +Y, -Y.
    // (The +Z face above IS the displacement surface — not duplicated.)
    side { "id" "2" "plane" "(512 512 -16) (-512 512 -16) (-512 -512 -16)" "material" "TOOLS/TOOLSNODRAW" ... }   // -Z
    side { "id" "3" "plane" "(512 -512 -16) (512 512 -16) (512 512 0)"    "material" "TOOLS/TOOLSNODRAW" ... }     // +X
    side { "id" "4" "plane" "(-512 512 -16) (-512 -512 -16) (-512 -512 0)" "material" "TOOLS/TOOLSNODRAW" ... }   // -X
    side { "id" "5" "plane" "(512 512 -16) (-512 512 -16) (-512 512 0)"    "material" "TOOLS/TOOLSNODRAW" ... }    // +Y
    side { "id" "6" "plane" "(-512 -512 -16) (512 -512 -16) (512 -512 0)"  "material" "TOOLS/TOOLSNODRAW" ... }    // -Y
    editor { ... }
  }
}
```

### 10.6 Example 6: A rock-fall map using scatter, physics, and preview

This worked example exercises four features together: a multi-grid layout
(§13), a scattered forest of trees (§16) on a displacement surface, a physics-baked
rock pile at the base of a cliff (§17), and a preview-render block (§18) so the
map author can attach the rendered PNGs to the next LLM prompt for revision.

```
mapdsl v1
convention = source
game = "csgo"                               // §19 — enable asset + FGD validation

// Multi-grid header (§13). `default = 16` preserves backwards compatibility.
grids {
    default   = 16
    structure = 64
    detail    = 4
    micro     = 0.5
}
microgrid = true                              // required for the decimal `micro` grid

sky = "sky_wasteland02"
default_mat = "TOOLS/TOOLSNODRAW"

// Preview configuration (§18). The compiler emits 3 PNGs after a successful build.
preview {
    game         = "csgo"
    views        = [top, iso_ne, perspective]
    resolution   = 512
    shading      = flat
    color_mode   = hash
    background   = "#202020"
    output       = "preview/"
}

// Terrain: a sculpted displacement (existing §4.11 syntax).
displacement "terrain" {
    base = box (-512 -512 -16) (512 512 0)
    face = top
    power = 3
    mat = "NATURE/GRASSFLOOR001A"
    paint at (0 0 0)       radius 256 height 64  falloff smooth
    paint at (-128 -64 0)  radius 96  height 32  falloff smooth
    paint at (192 96 0)    radius 64  height -24 falloff linear     // depression
}

// Cliff: a tall structure-grid wall on the east edge of the terrain.
brush "cliff_east" {
    box (480 -512 0) (512 512 256)             // snaps to `structure` (64)
    grid = structure
    mat = "STONE/STONEWALL001A"
}

// Two rock brushes on the structure grid — used as physics bodies for the bake (§17).
brush "rock_brush1" {
    polyhedron [
        (512 -64 0) (560 -32 0) (560 32 0) (512 64 0)
        (528 0 64)  (560 0 48)
    ]
    grid = structure
    mat = "NATURE/ROCKFLOOR001A"
}

brush "rock_brush2" {
    polyhedron [
        (512 80 0) (560 96 0) (560 144 0) (512 160 0)
        (528 120 56) (560 120 32)
    ]
    grid = structure
    mat = "NATURE/ROCKFLOOR001A"
}

// Physics simulation (§17): drop the rocks; bake their resting pose as prop_static.
physics "rockfall" {
    gravity  = (0 0 -800)                      // Source default
    duration = 60                              // 60 frames at 60 Hz = 1 second

    body "rock1" {
        brush       = rock_brush1
        mass        = 100
        friction    = 0.8
        restitution = 0.3                      // 30% bounciness
    }
    body "rock2" {
        brush       = rock_brush2
        mass        = 50
    }

    constraint hinge between rock1, rock2 at (520 32 16)   // rock2 swings around rock1

    bake     = true
    bake_as  = static_prop                     // emit final pose as prop_static
}

// Scatter a forest of trees + bushes on the terrain (§16). Reproducible via `seed`.
scatter "forest_cluster" {
    surface  = terrain.top                     // displacement surface (§14 face ref)
    density  = 0.6                              // 60% coverage
    seed     = 42                               // reproducible random

    item "props/forest/tree_pine_01.mdl" {
        weight = 50                             // 50/100 = 50% probability
        scale  = 0.8 to 1.2                     // random scale range
        yaw    = 0 to 360                       // random rotation
    }
    item "props/forest/rock_01.mdl" {
        weight = 30
        scale  = 0.5 to 1.5
    }
    item "props/forest/bush_01.mdl" {
        weight = 20
        scale  = 0.6 to 1.0
    }

    exclude slope > 45                          // don't place on steep surfaces
    exclude volume "rock_area"                  // don't place in this named volume
    align to normal tilt 10                     // align to surface with up to 10° tilt
    offset 4                                     // 4 units above surface
}

// Named exclusion volume referenced by the scatter block above (§16).
brush "rock_area" {
    box (490 -64 -8) (640 96 64)
    grid = structure
    mat = "TOOLS/TOOLSINVISIBLE"                // editor-only marker
}

// Player spawn and a sun light so the preview renders sensibly.
entity "player_spawn" info_player_start {
    origin = 0 0 8
    angles = 0 90 0
}
entity "sun" light_environment {
    origin  = 0 0 256
    angles  = -45 60 0
    _light  = #FFFFFF 600
    _ambient = #8090A0 80
}
```

**What the compiler does with this file:**

1. **Multi-grid snapping (§13):** The `cliff_east`, `rock_brush1`, `rock_brush2`, and
   `rock_area` brushes all carry `grid = structure` so their coordinates are pre-snapped
   to multiples of 64 in the emitted VMF. The displacement terrain and the player spawn
   use the default `16` grid. The emitted `viewsettings.nGridSpacing` is `16` (the
   `default` grid), so opening the VMF in Hammer++ shows a 16-HU grid.

2. **Physics bake (§17):** The compiler runs an in-editor Box3D simulation of the two
   rock bodies with the hinge constraint, gravity `(0 0 -800)`, for 60 frames. The
   final resting pose of each rock is emitted as a `prop_static` entity (because
   `bake_as = static_prop`) with `model` set to a brush-derived collision hull and the
   baked `origin` / `angles`. The original `rock_brush1` / `rock_brush2` world brushes
   are removed from the emit (their geometry has been folded into the props). The hinge
   constraint is also dropped (it served its purpose during simulation; a static prop
   does not need a runtime constraint).

3. **Scatter expansion (§16):** The `scatter "forest_cluster"` block is expanded at
   compile time to N individual `entity { "classname" "prop_static" ... }` blocks —
   one per generated placement — based on `density = 0.6`, `seed = 42`, and the
   weighted item list (50% / 30% / 20% probabilities). Placements inside the
   `rock_area` volume or on slopes > 45° are excluded. Each placement's `origin` is
   computed by sampling the displacement surface (§15) at the chosen UV / world XY;
   each placement's `angles` align to the surface normal (with up to 10° random tilt).
   Each placement's `angles` and `scale` are randomised within the declared ranges.
   All scattered entities are auto-visgrouped as `forest_cluster_scatter` for easy
   cleanup in Hammer++.

4. **Asset validation (§19):** Because `game = "csgo"` is declared in the header, the
   compiler validates every material (`NATURE/GRASSFLOOR001A`, `STONE/STONEWALL001A`,
   `NATURE/ROCKFLOOR001A`, `TOOLS/TOOLSNODRAW`, `TOOLS/TOOLSINVISIBLE`,
   `TOOLS/TOOLSSKYBOX`) and every model reference (`props/forest/tree_pine_01.mdl`,
   `props/forest/rock_01.mdl`, `props/forest/bush_01.mdl`) against the csgo asset DB
   at `~/.cache/vmf_dsl/csgo.db`. The entity classnames (`info_player_start`,
   `light_environment`, `prop_static`) are validated against the csgo FGD. A missing
   asset produces a `did you mean ...` suggestion.

5. **Preview rendering (§18):** After a successful compile and asset validation, the
   compiler renders three flat-color preview PNGs to `preview/map_top.png`,
   `preview/map_iso_ne.png`, and `preview/map_perspective.png` at 512×512 each.
   Materials are hashed to flat RGB colours (e.g. `NATURE/GRASSFLOOR001A` → some
   deterministic colour; `STONE/STONEWALL001A` → a different colour). The total
   render time for a map this size is ~3 s. The resulting PNGs are designed to be
   attached to the next LLM prompt for revision.

**Equivalent VMF (heavily abridged):**

```
versioninfo { "editorversion" "400" "mapversion" "1" "formatversion" "100" "prefab" "0" }
visgroups { }
viewsettings { "bSnapToGrid" "1" "bShowGrid" "1" "nGridSpacing" "16" ... }
world {
  "id" "1" "classname" "worldspawn" "skyname" "sky_wasteland02"
  solid { "id" "1" side { "id" "1" "plane" "(-512 -512 0) (512 -512 0) (512 512 0)" "material" "NATURE/GRASSFLOOR001A" ... dispinfo { ... } } ... }    // terrain
  solid { "id" "7" side { ... "plane" "(448 -512 0) (512 -512 0) (512 -512 256)" "material" "STONE/STONEWALL001A" ... } ... }                       // cliff_east — `480` snaps down to `448` on the 64-grid
  // ... rock_brush1 / rock_brush2 are NOT emitted as world solids — they were folded into the baked props below ...
}
entity { "id" "1" "classname" "prop_static" "origin" "528 0 38" "angles" "12 47 5" "model" "..." ... editor { "color" "..." "visgroupshown" "1" "visgroupid" "7" } }    // baked rock1 — origin/angles NOT grid-snapped (continuous-space physics output)
entity { "id" "2" "classname" "prop_static" "origin" "534 120 22" "angles" "8 213 3" "model" "..." ... }                                                                  // baked rock2 — same: continuous-space pose, not snapped
entity { "id" "3" "classname" "prop_static" "origin" "-128 -64 4"  "angles" "0 142 0" "model" "props/forest/tree_pine_01.mdl" "uniformscale" "1.1" ... editor { "visgroupid" "12" } }
entity { "id" "4" "classname" "prop_static" "origin" "192 96 4"   "angles" "0 17 0"  "model" "props/forest/bush_01.mdl"   "uniformscale" "0.8" ... }                   // scattered bush
// ... ~80 more scattered props omitted ...
entity { "id" "84" "classname" "info_player_start" "origin" "0 0 8" "angles" "0 90 0" ... }
entity { "id" "85" "classname" "light_environment" "origin" "0 0 256" "angles" "-45 60 0" "_light" "255 255 255 600" "_ambient" "128 144 160 80" ... }
cameras { "activecamera" "-1" }
cordons { "active" "0" }
// preview PNGs emitted to ./preview/map_top.png, ./preview/map_iso_ne.png, ./preview/map_perspective.png
```

**Notes on the example:**

- **Off-grid coordinates in `cliff_east`.** The MapDSL source declared
  `box (480 -512 0) (512 512 256)` with `grid = structure` (64). The compiler
  pre-snaps each coordinate to the nearest multiple of 64 before emit, so the
  emitted `solid` shows `plane (448 -512 0) (512 -512 0) (512 -512 256)` —
  `480` rounds down to `448` (nearest multiple of 64 below). The
  `polyhedron [...]` brushes have similarly off-grid source coordinates (`560`,
  `528`, etc.) that snap down to `512` in the emitted VMF. Compare the MapDSL
  source above with the emitted VMF here to see the snapping in action.
- **Baked prop_static `origin`/`angles` are NOT grid-snapped.** The origin
  `"528 0 38"` and angles `"12 47 5"` on the baked `prop_static` entities are
  NOT multiples of the structure grid (64) — they come from the physics
  solver's continuous-space output and are emitted verbatim. This is correct
  behaviour: baked poses reflect where the physics solver actually placed the
  bodies, not where the snap grid would have put them.
- **Example 6 does not exercise `env_cubemap { sides = [...] }` (§12.6) or a
  direct `place on wall1.top at uv(...)` inside an entity (§12.2).** These
  constructs are exercised in §12.6 and §12.2 respectively. Adding a `cubemap`
  entity with a `sides = [...]` list to Example 6 would close the loop on §14
  in this worked example; it is left out here for brevity and to keep the
  example focused on scatter + physics + preview. Example 6 also does not
  exercise `env_cubemap` / cubemap baking — that is acceptable for this
  example's scope.

---

## 11. Compilation to VMF

This section documents how each MapDSL construct maps to the emitted VMF.

### 11.1 ID assignment

The compiler walks the AST in emission order and assigns IDs sequentially per kind:

| Kind | Counter | Starts at | Notes |
|---|---|---|---|
| `solid` (brush) | `solid_id` | 1 | Includes both world and entity brushes, in emission order. |
| `side` (face) | `side_id` | 1 | Globally unique across all brushes (cubemaps reference sides by id). |
| `entity` | `entity_id` | 1 | The `entity` counter is **independent** of the `world` block. The `world` block is assigned `id = 1` (convention); it is NOT entity 0. The first non-worldspawn `entity` block emitted gets `id = 1`; subsequent entities increment from there. |
| `group` | `group_id` | 1 | Includes nested groups. |
| `visgroup` | `visgroup_id` | 1 | Includes nested visgroups. |

The `world` block always gets `"id" "1"`. The `versioninfo.mapversion` field defaults to `1` and increments only when the compiler is invoked with `--increment-mapversion` and finds an existing `.vmf` at the output path (it reads the existing `mapversion` and adds 1). If no existing `.vmf` is found, or if the flag is omitted, `mapversion = 1` is emitted.

### 11.2 Block ordering

VMF blocks are emitted in the canonical Hammer order to satisfy VBSP:

```
1. versioninfo
2. visgroups
3. viewsettings
4. world (singleton; contains all top-level brushes, displacements, groups, hidden blocks)
5. entity × N (each contains solids, connections, editor, hidden blocks)
6. hidden (top-level, if any)
7. cameras
8. cordons (modern plural form)
```

Within `world`, solids are emitted in declaration order. Within an `entity`, the
keyvalues come first, then `connections`, then `solid` blocks, then `editor`. This
matches Hammer's canonical emit order (Hammer is permissive but VBSP is not always).

### 11.3 Texture axis normalisation

The compiler normalises texture axes on emit:

1. The direction portion `[Ux Uy Uz]` of `uaxis`/`vaxis` is normalised to a unit vector
   (Hammer generates them normalised but does not strictly require it).
2. If `align = world` and the face is axis-aligned, the direction is snapped to the
   nearest world axis perpendicular to the face normal.
3. If `align = fit`, the scale and offset are computed from the face polygon bounding
   box and the texture's pixel dimensions (loaded from the VMT).
4. If `rotate_texture = θ` is specified, the uaxis/vaxis vectors are rotated by θ
   about the face normal: `u' = u·cos(θ) + v·sin(θ)`, `v' = -u·sin(θ) + v·cos(θ)`.

### 11.4 Plane winding order

For brushes generated from shape helpers (`box`, `wedge`, `cylinder`, etc.), the
compiler emits plane points in **clockwise-from-outside** order (the VMF convention).
The brush's interior point (centroid of all plane points) is computed and each face's
winding is validated to ensure the normal points outward.

For raw `planes { plane (p1)(p2)(p3) }` declarations, the compiler trusts the input
winding but emits a warning if it detects an inward-facing normal (which would make the
face invisible).

### 11.5 Entity I/O string format

Each `output Out -> tgt.In(param) after Ds fire N` line compiles to:

```
"Out" "tgt,In,param,D,N"
```

Rules:

- If `param` is omitted, the empty string is emitted (the comma must be present).
- If `after` is omitted, `0` is emitted.
- If `fire N` is omitted, `1` is emitted.
- Special targets (`!activator`, `!caller`, `!self`, `!player`, `!world`) are passed
  through verbatim.
- Universal inputs accepted on any target include:
  `Set*` (e.g. `SetParent`, `SetHealth`), `AddOutput`, `Kill`, `Use`, `Enable`,
  `Disable`, `Toggle`, `FireUser1`–`FireUser4` (and the
  corresponding `OnUser1`–`OnUser4` outputs that they fire).
- The same output name can appear multiple times in a single entity's `connections`
  block (Hammer requires this for multiple outputs on the same event).

### 11.6 Displacement emission

A `displacement` block compiles to a `solid` block with one `side` carrying a `dispinfo`
sub-block. The compiler:

1. Validates the base brush has non-zero volume (rejects degenerate slabs like
   `box (-512 -512 0) (512 512 0)` with `min_z == max_z`).
2. Validates the displacement is on a world brush (not a brush entity) — errors out
   otherwise.
3. Resolves the `face = ...` selector to identify which `side` of
   the base brush becomes the displacement surface. If `face` is omitted, defaults to
   `+z` and requires the base to expose exactly one +Z 4-sided face; otherwise emits
   `displacement_face_ambiguous` error.
4. Validates the selected face is 4-sided (quadrilateral). Triangular or N>4-gonal
   faces are rejected with `displacement_face_not_quad`.
5. Validates `power` is in `{2, 3, 4}` (warns on `4` due to physics crash risk).
6. Computes the vertex grid size (`2^power + 1` per side).
7. Computes `dispinfo.startposition` from the base face's
   bottom-left vertex (lowest x, then lowest y, in face-local UV space).
8. Emits default zero-filled grids for any of `normals`, `distances`, `offsets`,
   `offset_normals`, `alphas`, `triangle_tags` that were not explicitly specified.
9. Always emits `allowed_verts { "10" "-1 -1 -1 -1 -1 -1 -1 -1 -1 -1" }` unless
   overridden.
10. Computes `offsets` from `normals × distances` if `offsets` was omitted (or vice
    versa).
11. Computes `offset_normals` from the face normal if not specified.
12. Default `triangle_tags` value is `9` (flat & walkable).
13. `blend_mat` is NOT emitted into `dispinfo`; it is compiler
    metadata. Emits a `blend_mat_unresolved` warning if the referenced `.vmt` cannot
    be found or lacks `$basetexture2`.

### 11.7 Editor metadata emission

Each `solid` and `entity` gets an `editor` sub-block with:

```
editor {
    "color"             "R G B"          // from color = #RRGGBB (default "0 255 0")
    "visgroupid"        "N"               // from visgroup = "name" (optional, repeatable)
    "groupid"           "N"               // from group = "name" (optional)
    "visgroupshown"     "1"               // from hidden = true → "0"
    "visgroupautoshown" "1"
    "comments"          "..."             // entities only, from comment = "..."
    "logicalpos"        "[X Y]"           // from logicalpos = "[X Y]" (entities)
}
```

**`comments` field scope:** `editor.comments` is emitted ONLY
on `entity` blocks, never on `solid` blocks. Hammer strips `editor.comments` from solids
on round-trip, so emitting them is wasted bytes. MapDSL `comment = "..."` on a `brush`
block (not an entity) is accepted in source but is silently dropped on emit (a
`comment_dropped_on_solid` warning is emitted at verbosity ≥ 1).

### 11.8 Comments preservation

MapDSL `//` comments above a block are emitted as `//` lines immediately above the
corresponding VMF block. Hammer strips these on round-trip, but the MapDSL compiler
re-inserts them on each compile (the comments live in the DSL source, not in the VMF).

**Three "comment" mechanisms — clear separation:**

| Mechanism | Source syntax | Emitted as | Survives Hammer round-trip? | Use case |
|---|---|---|---|---|
| `//` line comment | `// text` in DSL | `//` line above the VMF block | No (Hammer strips) | Authoring notes, LLM "thinking out loud" |
| `@note = "..."` annotation | `@note = "text"` on a block | Stripped (not in VMF) | No | LLM reasoning escape (CRANE-style) — see §9.7 |
| `comment = "..."` entity attribute | `comment = "text"` in `entity` block | `editor.comments` on entities only | Yes (Hammer preserves `editor.comments` on entities) | Permanent per-entity documentation |

`@key = value` annotations and `//` line comments are authoring-time only; `comment`
is the only mechanism that survives a Hammer round-trip, and only on entities.

---

## 12. Multi-Grid Systems

 This section documents how the DSL supports multiple **named grids**
within a single map, so that structural geometry (walls, floors) can be snapped to a
coarse grid (e.g. 64 HU) while detail work (trim, props) snaps to a finer grid
(e.g. 4 HU) and micro vertex work uses a sub-unit grid (e.g. 0.5 HU). This is a
compile-time snapping feature: the compiler pre-snaps each brush's coordinates to its
declared grid, then emits a single `viewsettings.nGridSpacing` (the default grid) for
Hammer to display. Hammer and VBSP themselves have no concept of multiple grids — the
multi-grid system is a MapDSL authoring convenience.

The research basis for this section is Hammer++ Microgrid
and the multi-grid concept design (see Appendix H, `scatter_physics.md`). Vanilla Hammer has a single global grid
(`viewsettings.nGridSpacing`); Hammer++ extends this with decimal grids (0.125, 0.25,
0.5) and non-power-of-two integer grids (e.g. 80×80), but still **one grid at a time**.
MapDSL's multi-grid system is the first-class authoring layer that Hammer++ itself
does not expose.

### 13.1 The `grids { ... }` header block

The existing header directive `grid = N` (see §9.3) is preserved verbatim. As a
shorthand, `grid = N` is equivalent to `grids { default = N }`. To declare multiple
named grids, use a `grids { ... }` block at the top of the file (after the `mapdsl`
header, alongside `sky`, `default_mat`, etc.):

```
mapdsl v1

grids {
    default   = 16          // unnamed grid — backwards-compatible with `grid = 16`
    structure = 64          // walls, floors, major architectural blocks
    detail    = 4           // trim, small props, fine vertex work
    micro     = 0.5         // Hammer++ Microgrid (requires `microgrid = true`)
}

microgrid = true              // opt-in: allows decimal grid sizes (Hammer++ only)
show_grid = true              // editor display preference (see §9.3)
```

The four canonical grid roles (and the names used in this spec's examples) are:

| Name | Typical size | Use |
|---|---|---|
| `default` | 16 | The fallback grid for brushes without an explicit `grid =` attribute. Sets `viewsettings.nGridSpacing` in the emitted VMF. |
| `structure` | 64 | Walls, floors, ceilings, major architectural blocks. VBSP/VVIS prefer axis-aligned, grid-aligned, power-of-two structural geometry for clean portal cuts. |
| `detail` | 4 | Trim work, small features, fine vertex work, props. |
| `micro` | 0.5 | Hammer++ Microgrid. Sub-unit vertex microadjustments. Requires `microgrid = true`. |

These four names are **conventions**, not hard-coded — the user may declare any
arbitrary set of named grids (`grid walls = 32`, `grid ceiling_tiles = 8`). The
compiler accepts any identifier. The four above are the recommended defaults and are
used in all examples in this section.

### 13.2 Brush-level grid assignment

A brush declares its grid with the `grid = <name>` attribute inside its block:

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

brush "detail_carving" {
    polyhedron [ ... ]                       // micro-grid vertex work
    grid = micro
    mat = "STONE/STONEWALL052C"
}

// Brush with no `grid =` → uses `default` (16) — backwards compatible.
brush "default_grid_brush" {
    box (0 0 0) (32 32 32)
    mat = "METAL/METALWALL061A"
}
```

If `grid = <name>` is omitted, the brush uses the `default` grid (preserving
backwards compatibility — every coordinate rounds to multiples of the global default). If the
`grids { }` block is absent (only `grid = N` is present), all brushes use `N`.

The `grid` attribute is also accepted on `entity` blocks (it propagates to the
entity's inline `brush` children) and on `displacement` blocks (it snaps the base
brush's coordinates; the `dispinfo` vertex grid is not affected — that is determined
by `power`).

### 13.3 Backwards compatibility with `grid = N`

The header `grid = N` directive (see §9.3) becomes a **shorthand** for
`grids { default = N }`. The two forms are exactly equivalent:

```
// Single-grid form (still accepted, still canonical for single-grid maps):
mapdsl v1
grid = 16

// Equivalent multi-grid form:
mapdsl v1
grids { default = 16 }
```

If only `grid = N` is present (no `grids { }` block), every brush snaps to `N`. If
both are present (`grids { ... }` AND a top-level `grid = N`), the top-level `grid`
sets the `default` and the named grids add additional named slots. If both specify
`default`, the explicit `grids { default = ... }` wins (and the compiler emits a
`grid_default_override` warning). This preserves 100% backwards compatibility with
all existing examples — the `grids { }` block is purely additive.

### 13.4 Sub-multiple compatibility rules

Named grids must satisfy a sub-multiple relationship so that every vertex on a
finer grid lands on a vertex of every coarser grid that contains it. This avoids
T-junctions and portal-cuts that VBSP would otherwise introduce at compile time.

**Rule 1 — sub-multiple divisibility:** For two grids `A` (coarser, larger spacing)
and `B` (finer, smaller spacing), `A`'s spacing must be an exact integer multiple of
`B`'s spacing: `A.spacing / B.spacing` must be an integer (or, for decimal grids,
must yield an exact quotient to ≥6 decimal places). The compiler rejects incompatible
grids with a `grid_not_submultiple` error:

```
grids {
    structure = 64
    detail    = 4            // 64 / 4 = 16 — exact sub-multiple, OK
    micro     = 0.5          // 4 / 0.5 = 8 — exact sub-multiple, OK
    bad       = 5            // 64 / 5 = 12.8 — NOT a sub-multiple → error
}
```

**Rule 2 — a single brush can belong to only one grid at a time.** The `grid`
attribute is a single identifier, not a list. (A wall cannot simultaneously snap to
64 and to 4.) If a brush needs to align to two different grids, the user must split
it into two brushes.

**Rule 3 — shared faces across different grids.** Two brushes on different grids can
share a face **if and only if** the shared face's plane equation is identical (same
normal + same distance from origin). The compiler checks this and emits a
`grid_misaligned_shared_face` warning if the two grid spacings produce slightly
different plane distances. The fix is to either (a) put both brushes on the same grid
or (b) ensure the shared face lies on a plane that is a multiple of both grid
spacings (which is always the case if Rule 1 holds).

**Rule 4 — decimal grids require `microgrid = true`.** Decimal grid sizes (0.125,
0.25, 0.5, etc.) are a Hammer++ feature. Without `microgrid = true` in the header,
the compiler rejects decimal grids with a `microgrid_disabled` error:

```
mapdsl v1
grids {
    detail = 4
    micro  = 0.5        // 0.5 requires `microgrid = true`
}
// error: `micro` grid (0.5) requires `microgrid = true` in header
```

The `grids { }` block uses **newline as the separator** — one `key = value` per
line, matching the brace-block convention used by `brush { }` and `entity { }`.
Commas and semicolons are not accepted as separators inside `grids { }`.

Vanilla Hammer (Source SDK 2013, TF2, CS:GO, etc.) does not support decimal grids —
the user must explicitly opt in via `microgrid = true` to acknowledge this.

**Rule 5 — power-of-two validation is relaxed for non-`structure` grids.** The
warning "grid = 24 is not a power of two; rounding to 32" (§9.3, §9.8.2) applies only
to the `default` grid (the one emitted as `viewsettings.nGridSpacing`). Named grids
(`structure`, `detail`, `micro`) may be any value, including non-powers-of-two (e.g.
`detail = 6` is valid; the resulting snapped coordinates are simply multiples of 6).
VBSP does not care about per-brush snapping alignment as long as each individual
brush's planes are axis-aligned and consistent.

### 13.5 Interaction with VBSP and `viewsettings`

The compiler still emits a single `viewsettings.nGridSpacing` value (the `default`
grid) — VBSP and Hammer do not natively understand multiple grids. The multi-grid
system is a **MapDSL compile-time feature**: each brush's coordinates are pre-snapped
in the emitted VMF. The `viewsettings` block reflects the default grid only, so a
human opening the emitted VMF in Hammer++ sees the expected grid spacing.

```
viewsettings
{
    "bSnapToGrid"     "1"
    "bShowGrid"       "1"
    "bShowLogicalGrid" "0"
    "nGridSpacing"    "16"               // ← the `default` grid only
    "bShow3DGrid"     "0"
}
```

Each `solid` in the emitted VMF has its `plane` coordinates already snapped to the
appropriate grid. Hammer's grid display (the `[` and `]` hotkeys) is irrelevant to
the actual geometry — the geometry is already aligned.

### 13.6 Worked example: a room with 64-grid walls and 4-grid trim

```
mapdsl v1

grids {
    default   = 16
    structure = 64
    detail    = 4
}

let room_w = 256
let ceil_h = 192
let wall_mat  = "BRICK/BRICKWALL031B"
let trim_mat  = "WOOD/WOODFLOOR001A"

// Structural walls on the 64-grid. The compiler snaps to multiples of 64.
brush "wall_north" {
    box (-$room_w $room_w 0) ($room_w $room_w + 8 $ceil_h)
    grid = structure
    mat = $wall_mat
}

brush "wall_south" {
    mirror(ref("wall_north"), plane y = 0)
    // grid = structure is inherited from the source brush via mirror()
}

// Detail trim on the 4-grid. The 4-grid divides 64 (Rule 1: 64 / 4 = 16, exact).
brush "trim_north_top" {
    box (-$room_w $room_w $ceil_h - 4) ($room_w $room_w + 8 $ceil_h)
    grid = detail
    mat = $trim_mat
}

brush "trim_south_top" {
    mirror(ref("trim_north_top"), plane y = 0)
}
```

The emitted VMF has each brush's plane coordinates pre-snapped to the appropriate
grid. `wall_north`'s `box (-256 256 0) (256 264 192)` is already a multiple of 64 on
every axis (so no visible change in the emitted values). `trim_north_top`'s
`box (-256 256 188) (256 264 192)` is snapped to multiples of 4 — the `188` value
(`ceil_h - 4 = 192 - 4 = 188`) is divisible by 4, so it is unchanged. The shared face
between the wall (`y=256..264`) and the trim (`y=256..264`) is identical on both
brushes, satisfying Rule 3.

If the user had written `box (-256 256 187) (256 264 192)` (off by 1 HU on the
bottom Z), the compiler would round `187` to `188` (the nearest multiple of 4),
silently fixing the inconsistency. This is the LLM-friendliness benefit of multi-grid:
the model can emit "logical" coordinates and let the compiler round them.

**Snapping in action.** To make the snapping visible, consider a brush declared
on the `structure` grid (64) with off-grid coordinates:

```
brush "off_grid_pillar" {
    box (-258 256 0) (258 264 192)        // -258 and 258 are NOT multiples of 64
    grid = structure
    mat = "BRICK/BRICKWALL031B"
}
```

The compiler rounds each coordinate to the nearest multiple of 64 before emit:

```
// Emitted VMF (the brush is pre-snapped to the 64-grid):
solid {
    "id" "..."
    side { "plane" "(-256 256 0) (256 256 0) (256 264 0)" ... }     // -258 → -256, 258 → 256
    side { "plane" "(256 264 192) (256 256 192) (-256 256 192)" ... }
    ...
}
```

`-258` snaps to `-256` (nearest multiple of 64 below); `258` snaps to `256`
(nearest multiple of 64 below — half-way values round down). The user can write
"logical" numbers and trust the compiler to produce grid-aligned VMF.

---

## 13. Face and Surface Referencing

 This section documents how MapDSL authors can reference specific faces
of named brushes — by axis alias, by index, by normal, or by helper-alias — and how
the compiler resolves these references to the integer `side.id` values that VMF
requires for entities like `env_cubemap` and `info_overlay`.

The research basis for this section is the VMF face/surface
referencing system (see Appendix H, `scatter_physics.md`). VMF identifies
faces by globally-unique integer `side.id` (see `vmf_spec.md` §4.6). Several VMF
entity types reference sides by ID — `env_cubemap.sides`, `info_overlay.sides` — and
CSG `subtract(A, B)` may split brush A into multiple convex pieces, each with its own
face list. Integer IDs are not stable across edits and not predictable by an LLM.
MapDSL therefore introduces **named face references** that the compiler resolves at
the **semantic analysis** stage (after the AST is built, before emit — see §9.8.1
validation table).

### 14.1 Named brush references (recap)

Every `brush` block in MapDSL may have a name in its header:

```
brush "wall1" {
    box (0 0 0) (256 16 128)
    mat = "BRICK/BRICKWALL031B"
}
```

The name `wall1` is used for **brush referencing** via `ref("wall1")` (see §4.17.1,
§9.1) and for **face referencing** via the dotted notation `wall1.top`,
`wall1.face[2]`, etc. (this section). The same name is also used as the brush's
in-VMF `targetname` if the brush is later tied to an entity via `func =`.

The forward-reference rule of §4.17.1 applies: `wall1` must be declared earlier in
the file (or imported via `include`) before any face reference to it can be parsed.
Cross-file face references require `include`-ing the file containing the named brush
before the reference.

### 14.2 Face reference forms

A face reference is a brush name optionally followed by a face specifier. The following face reference forms are accepted:

| Reference form | Example | Resolves to |
|---|---|---|
| **Named brush + axis alias**| `wall1.top` | The face whose outward normal is closest to +Z of brush `wall1`. For an axis-aligned brush this is the +Z face; for a tilted brush it is the face nearest to +Z. |
| **Named brush + axis alias (signed)**| `wall1.+x` | The face whose outward normal is closest to +X. |
| **Named brush + axis alias (compass)**| `wall1.north` | The face whose outward normal is closest to +Y (alias for `+y` — see §4.11.1). |
| **Named brush + index**| `wall1.face[2]` | The 3rd face in `wall1`'s plane-list order (0-indexed). |
| **Named brush + normal**| `wall1.face(normal 0 0 1)` | The face whose outward normal is closest (within 1°) to `(0 0 1)`. Equivalent to `wall1.top`. |
| **Multi-brush helper alias**| `stairs1.treads` | All tread faces of the `stairs(...)` helper (returns a list). |
| **CSG cut alias**| `carved_room.cut` | Newly-created cut faces (where B intersected A's surface) from `subtract(A, B)`. Returns a list. |

**`top` is a "nearest +Z" alias, not a strict axis check.** For an axis-aligned
brush, the face whose outward normal is closest to +Z is exactly the +Z face.
For a tilted brush (`wedge`, `polyhedron`, CSG results, displacement surfaces),
the `top` alias resolves to whichever face's outward normal is closest to the
+Z direction — it is not necessarily an axis-aligned face. The same
"nearest-axis" rule applies to the other axis aliases (`bottom`, `+x`, `-x`,
`+y`, `-y`, `east`, `west`, `north`, `south`).

**`face_selector` vs `face_ref` (EBNF note).** The grammar defines two related
productions in Appendix G: `face_selector` is the **intra-brush** form used
inside `displacement { face = ... }` blocks (selects a face of the current
brush); `face_ref` is the **cross-brush** form used inside `entity { }` KVs
(e.g. `env_cubemap.sides`), `scatter { surface = ... }`, and `place on ...`
placement statements (references a face of a named brush by dotted notation).
Both accept the same axis-alias token set; the syntactic distinction is
purely positional — `face_selector` appears as the RHS of `face =` inside a
`displacement` block, while `face_ref` appears as a value in entity KVs and
placement statements.

**Axis aliases** are the same set used by the `displacement` face selector in
§4.11.1:

| Alias | Signed form | Compass alias |
|---|---|---|
| `top` | `+z` | — |
| `bottom` | `-z` | — |
| `east` | `+x` | `east` |
| `west` | `-x` | `west` |
| `north` | `+y` | `north` |
| `south` | `-y` | `south` |

The signed form (`+x`, `-z`, etc.) is preferred for brevity in examples; the alias
form (`top`, `bottom`, `east`, etc.) is preferred for readability. Both spellings
are accepted by the parser.

**Normal-form references** accept any unit vector — not just axis-aligned. For
example, `wall1.face(normal 0.707 0 0.707)` resolves to whichever face of `wall1`
has an outward normal closest to that 45° diagonal. The compiler reports a
`face_not_found_for_normal` error if no face's normal is within 1° of the requested
direction.

### 14.3 Face reference resolution

The compiler maps named face references to integer `side.id` values at the
**semantic analysis** stage of compilation (see §9.8.1 validation phases):

1. **Parse-time:** The compiler stores the face reference as a structured token
   `(brush_name, face_spec)` in the AST. No resolution happens yet.
2. **Semantic analysis:** After the full AST is built, the compiler walks every
   face reference in the file. For each `(brush_name, face_spec)`:
   - Look up `brush_name` in the brush registry (which includes imported brushes).
     If not found, emit `undefined_brush_in_face_ref` error.
   - Compute the brush's face list (a list of `(side_id, plane, normal)` tuples).
     For a single-brush shape helper (`box`, `wedge`, `cylinder`, etc.), this is
     the brush's own `side` list. For a multi-brush helper (`stairs`, `arch`,
     `hollow`), this is the concatenated face list of all emitted sub-brushes.
   - Resolve `face_spec` against the face list per §12.2.
   - Bind the reference to the resolved `side_id` (or list of `side_id`s for
     list-returning aliases).
3. **Emit-time:** When the entity that uses the face reference is emitted (e.g. an
   `env_cubemap` with `sides = [wall1.top, ...]`), the compiler substitutes the
   resolved `side_id` integers into the emitted VMF KV.

If any referenced face is removed between parse-time and emit-time (e.g. a brush is
deleted or its face count changes after a CSG op), the compiler emits a
`face_reference_dangling` error.

### 14.4 CSG face ordering (deterministic)

A CSG `subtract(A, B)` may split brush A into multiple convex pieces, each with its
own face list. The compiler **must** produce a deterministic face ordering so that
`subtract(A,B).face[3]` is well-defined across compiles. The canonical ordering is:

1. **Sort resulting convex pieces** by their bounding-box min-corner (ascending X,
   then Y, then Z). This makes `face[N]` indexes refer to the same piece every
   compile.
2. **Within each piece, sort faces** by their outward normal (ascending X, then Y,
   then Z), with axis-aligned faces first (in the order `+x, -x, +y, -y, +z, -z`),
   followed by non-axis-aligned faces (sorted by their normalised normal vector).
3. **The combined, sorted face list** is the index space of `face[N]` for the CSG
   result. `subtract(A,B).face[0]` is the +X face of the lowest-min-corner piece.

For `intersect(A, B)` and `hull(A, B)` (which always produce exactly one convex
brush — see §5.11), the same sorting applies but there is only one piece.

For `union(A, B)` (verbatim passthrough), no CSG re-splitting occurs; the face list
is the concatenation of A's faces (in original order) followed by B's faces.

The compiler emits a `csg_face_index_unstable` warning when the user references a
face index ≥ 6 on a CSG result, because indexes ≥ 6 depend on the splitting
algorithm's tie-breaking (axis-aligned faces fill indexes 0–5 deterministically;
indexes 6+ are non-axis-aligned faces whose order may shift across compiler
versions). Axis-alias references (`subtract(A,B).top`, `subtract(A,B).+x`) are
always safe — they resolve by normal lookup, not by index.

### 14.5 Multi-brush helper face aliases

Multi-brush helpers (`stairs`, `arch`, `hollow`, `subtract`, `intersect`, `union`,
`hull`) emit **multiple convex brushes**. Their faces are indexed across the whole
emitted set, in emission order. Example: `stairs(steps=8, ...)` emits 8 wedge
brushes, each with 5 faces. `stairs1.face[0]` is the first face of the first wedge;
`stairs1.face[39]` is the last face of the last wedge (8 × 5 = 40 faces, indices
0–39).

**Stair face index map** (for `stairs(steps=8, dir = +y)`):

| Index range | Per wedge | Face kind |
|---|---|---|
| `[0..4]` | wedge 0 (step 1, lowest) | `0` = +x side, `1` = -x side, `2` = -y back, `3` = -z bottom, `4` = +y sloped tread |
| `[5..9]` | wedge 1 (step 2) | same per-wedge layout, indices +5 |
| `[10..14]` | wedge 2 (step 3) | +5 |
| ... | ... | ... |
| `[35..39]` | wedge 7 (step 8, highest) | +5 |

So `stairs1.treads` returns indices `[4, 9, 14, 19, 24, 29, 34, 39]` (one tread
per wedge), and `stairs1.risers` returns the matching `+y`-facing vertical front
face of each wedge. The exact per-wedge face ordering follows the §12.4 axis-aligned
ordering (`+x, -x, +y, -y, +z, -z`) where applicable; non-axis-aligned faces (the
sloped tread) come last.

For convenience, helper-specific face aliases return **lists** of faces:

| Helper | Alias | Meaning | Returns |
|---|---|---|---|
| `stairs` | `.treads` | All tread faces (the horizontal top of each step) | list of `side_id`s |
| `stairs` | `.risers` | All riser faces (the vertical front of each step) | list |
| `stairs` | `.sides` | Both side faces (the two end-caps of the staircase) | list of 2 |
| `arch` | `.inner` | Inner curve faces (the concave side of the arch) | list |
| `arch` | `.outer` | Outer curve faces (the convex side) | list |
| `arch` | `.sides` | Both cap sides | list of 2 |
| `hollow(A, t)` | `.inner` | Inner shell faces (facing into the room) | list |
| `hollow(A, t)` | `.outer` | Outer shell faces (facing out of the room) | list |
| `subtract(A,B)` | `.cut` | Newly-created cut faces (where B intersected A's surface) | list |
| `subtract(A,B)` | `.shell` | Remaining original faces of A (not cut by B) | list |

List-returning references are used in scatter/overlay contexts (see §15, §16):

```
scatter "moss" on stairs1.treads { ... }            // scatter moss on every tread
overlay "warning_stripe" on arch1.inner { ... }      // decal on the inner arch curve
cubemap "room_cm" {
    sides = [wall_n.top, wall_s.top, wall_e.top, wall_w.top, floor.top, ceiling.bottom]
}
```

If a list-returning alias resolves to zero faces (e.g. `subtract(A,B).cut` when B did
not actually intersect A's surface), the compiler emits a `face_list_empty` warning.

### 14.6 Face references in entity KVs (resolved to integer `side_id`)

When an entity needs to reference a face by integer ID — most commonly `env_cubemap`
and `info_overlay` — the DSL accepts a face-reference list and the compiler resolves
each to its integer `side_id` at emit time:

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
    "sides"     "3 7 12 18 24"   // resolved side IDs (space-separated list of integers)
    "cubemapsize" "0"
}
```

The `sides` KV is always emitted as a space-separated string of integers, matching
the VMF convention (see `vmf_spec.md` §7 and the `info_overlay` documentation).

### 14.7 Error classes for face references

| Error class | Severity | Example message |
|---|---|---|
| `undefined_brush_in_face_ref` | error | `Error: face reference wall1.top at line 35: brush "wall1" is not defined.` |
| `face_not_found_for_normal` | error | `Error: face reference wall1.face(normal 0.707 0 0.707) at line 42: no face of brush "wall1" has a normal within 1° of (0.707 0 0.707).` |
| `face_index_out_of_range` | error | `Error: face reference wall1.face[12] at line 47: brush "wall1" has 6 faces; index 12 is out of range [0..5].` |
| `face_reference_dangling` | error | `Error: face reference stairs1.treads at line 53: brush "stairs1" was removed or modified by a CSG op after the reference was parsed.` |
| `csg_face_index_unstable` | warning | `Warning: face reference carved_room.face[8] at line 61: face indices ≥ 6 on CSG results depend on splitting tie-breaking; prefer an axis-alias reference like carved_room.top.` |
| `face_list_empty` | warning | `Warning: face list carved_room.cut at line 67: subtract() produced 0 cut faces; the referenced list is empty.` |
| `grid_misaligned_shared_face` | warning | `Warning: brushes "wall1" (grid=structure) and "trim1" (grid=detail) share a face whose plane distance differs by 0.5 HU after snapping; visleaf seams may be visible.` |

---

## 14. Surface Placement

 This section documents how to place entities (or props, or overlays)
on specific faces or surfaces of brushes, using UV coordinates, world coordinates,
barycentric coordinates, or displacement surface sampling. The placement primitive
is `place on <face_ref> at <coords>`.

The research basis for this section is the Source `info_overlay`
UV-frame placement system (see Appendix H, `scatter_physics.md`). Source's
`info_overlay` entity already defines a UV-frame placement machinery
(`BasisOrigin`, `BasisU`, `BasisV`, `BasisNormal`, `uv0`..`uv3`); MapDSL's
`place on` primitive generalises this to any entity, not just overlays.

### 15.1 The `place on` syntax

A `place on` statement may appear inside an `entity` block (to set the entity's
`origin` and `angles` based on a face) or as a top-level directive that emits a new
entity. The canonical form:

```
place on <face_ref> at <placement> [align to normal [tilt <degrees>]] [offset <offset>]
```

Where:

| Component | Form | Meaning |
|---|---|---|
| `<face_ref>` | `wall1.top`, `wall1.face[2]`, `terrain.top`, etc. (see §14) | The target face or surface. |
| `<placement>` | `uv(u v)` or `world(x y z)` or `bary(c1 c2 c3)` | The parametric coordinate system to use. |
| `align to normal [tilt N]` | `align to normal` or `align to normal tilt 15` | Align entity rotation to face normal. The optional `tilt N` suffix adds up to ±N° of random per-axis tilt (uniform distribution; seeded by the enclosing scatter's `seed` or the file's global seed). The `tilt` clause is part of the `align` component — it cannot appear standalone. |
| `offset` | `<distance>` (single number) or `(x y z)` (world triple) | World-space offset from the placement point along the face normal (single number) or in arbitrary direction (triple). |

### 15.2 UV placement on a brush face

Place an entity at parametric UV coords `(u, v) ∈ [0, 1]²` on a face polygon:

```
entity "wall_sconce" prop_static {
    place on wall1.top at uv(0.5 0.5)            // center of the top face
    align to normal                              // rotate so entity +Z matches face normal
    offset 4                                      // 4 HU above the face plane
    model = "models/props/sconce.mdl"
}
```

The compiler resolves `wall1.top` to a face (see §14), computes the face's two
in-plane basis vectors `U_axis` and `V_axis` from the face's `uaxis`/`vaxis` texture
axes (see §4.6 texture alignment), projects all face vertices into UV space to find
`uv_min` and `uv_max`, then interpolates:

```
world_pos = uv_min + u * (uv_max.x - uv_min.x) * U_axis + v * (uv_max.y - uv_min.y) * V_axis
```

The entity's `origin` is set to `world_pos + normal * offset`. The entity's `angles`
is set to the face normal's pitch/yaw/roll (see §12.5) if `align to normal` is
specified; otherwise the entity's declared `angles` (if any) is preserved.

### 15.3 World-coordinate placement on a specific face

Place an entity at an explicit world `(x y z)` coordinate on a specific face. The
face reference constrains the placement to lie on the face's plane (the compiler
verifies this and emits a `placement_off_face` warning if the point is not on the
plane):

```
entity "vent" prop_static {
    place on wall1.face[2] at world(128 64 0)   // world coords on the 3rd face of wall1
    align to normal
    model = "models/props/vent.mdl"
}
```

For displacement surfaces, the world-coordinate form samples the displacement's
height field at the given world XY (see §12.4).

### 15.4 Displacement surface placement (bilinear interpolation)

Place an entity on a displacement surface at a world XY, following the sculpted
height field:

```
entity "tree" prop_static {
    place on terrain1.top at world(128 96 0)   // follow displacement surface height
    align to normal tilt 15                     // align to slope with up to 15° random tilt
    offset 0                                    // 0 = exactly on the surface
    model = "models/props/tree.mdl"
}
```

The compiler computes the placement by bilinearly interpolating the displacement's
`distances` and `normals` grids at the requested world XY:

1. Find the displacement's `startposition` (world XY of the bottom-left grid vertex).
2. Compute the displacement's U and V basis vectors (typically world +X and +Y for
   a +Z-facing displacement, but rotated for cliff-face displacements).
3. Compute the displacement grid coords: `gi = (px - start.x) / quad_size`,
   `gj = (py - start.y) / quad_size`. Quad size = `face_width / (2^power)`.
4. Clamp to `[0, 2^power]`. Find the containing quad `(floor(gi), floor(gj))`.
5. Compute the local `(s, t) ∈ [0, 1]²` inside the quad.
6. Look up the four corner vertices' `distances` and `normals`. Bilinearly
   interpolate the world position:
   `world_pos = lerp(lerp(V00, V10, s), lerp(V01, V11, s), t)`.
7. Place the entity at `world_pos + interpolated_normal * offset`.

This is the inverse of the existing `paint at (x y z) radius R height H falloff F`
displacement helper (§4.11) — `paint` modifies the displacement grid based on a
world-space brush; `place on displacement.top at world(...)` reads the displacement
grid to compute a world-space position.

### 15.5 Aligning rotation to face normal

Each face has an outward normal `n` (unit vector perpendicular to the face plane,
pointing away from the brush interior). To align an entity so its local +Z axis
matches `n`:

- **Yaw**= `atan2(n.y, n.x)` (radians → degrees × 180/π).
- **Pitch**= `atan2(-n.z, sqrt(n.x² + n.y²))`.
- **Roll**= 0 (or determined by a "forward hint" — e.g. the projection of world +X
  onto the face plane).

For axis-aligned faces, the result is trivial:

| Face | Normal | Angles (P Y R) |
|---|---|---|
| `top` (+Z) | (0 0 1) | (0 0 0) |
| `bottom` (-Z) | (0 0 -1) | (180 0 0) |
| `+x` (east) | (1 0 0) | (0 90 0) |
| `-x` (west) | (-1 0 0) | (0 -90 0) |
| `+y` (north) | (0 1 0) | (0 180 0) — or (90 0 0) |
| `-y` (south) | (0 -1 0) | (0 0 0) — or (-90 0 0) |

For non-axis-aligned faces (wedges, polyhedra, CSG results, displacement surfaces),
the compiler computes the angles from the normal.

### 15.6 `align to normal tilt N` (random tilt)

For natural-looking placement on slopes (foliage, debris), `align to normal tilt N`
aligns the entity's +Z axis to the face normal **plus** a random angular offset of
up to `N` degrees in each of pitch and roll:

```
align to normal tilt 15          // ±15° random tilt from the surface normal
```

The random values are drawn from a uniform distribution `[-N, +N]` per axis, seeded
by the `seed` parameter of the enclosing `scatter` block (if any) or by the file's
global seed (set via `seed = N` in the header — see §12.6). Without a seed, the
placement is non-deterministic across compiles (the compiler emits a
`placement_no_seed` info message).

### 15.7 Barycentric coordinates for triangle faces

For triangle faces (rare on world brushes; common on displacement sub-triangles), use
barycentric coordinates `(c1, c2, c3)` with `c1 + c2 + c3 = 1`:

```
entity "rock" prop_physics {
    place on cliff_face.face[2] at bary(0.5 0.3 0.2)
    model = "models/props/rock.mdl"
}
```

The compiler resolves the world position as `c1 * V1 + c2 * V2 + c3 * V3` where V1,
V2, V3 are the triangle's vertices. The `c` values must sum to within `1e-6` of 1.0
(otherwise the compiler emits a `barycentric_sum_mismatch` error).

Barycentric placement is most useful for displacement sub-triangles (where each
displacement quad is split into 2 triangles at tessellation time) and for stratified
sampling (see §12.5 — subdivide a face into triangles and sample barycentric
coords within each).

### 15.8 Error classes for surface placement

| Error class | Severity | Example message |
|---|---|---|
| `placement_off_face` | warning | `Warning: place on wall1.face[2] at world(128 64 0) at line 47: point (128 64 0) is 2.3 HU off the face plane; clamping to the plane.` |
| `barycentric_sum_mismatch` | error | `Error: place on cliff.face[2] at bary(0.5 0.3 0.2) at line 53: barycentric coords sum to 1.0 (must equal 1.0 ± 1e-6).` |
| `placement_no_seed` | info | `Info: place on terrain.top with tilt 15 at line 61: no seed in scope; placement will be non-deterministic across compiles. Add \`seed = N\` to the header or enclosing scatter block.` |
| `displacement_out_of_bounds` | error | `Error: place on terrain.top at world(1024 96 0) at line 67: world XY (1024, 96) is outside the displacement's 0..512 × 0..512 grid bounds.` |
| `placement_face_is_displacement` | info | `Info: place on terrain.top at uv(0.5 0.5) at line 71: face is a displacement; UV coordinates sample the base plane, not the sculpted surface. Use \`at world(x y z)\` for displacement surface following.` |

---

## 15. Scatter (Prop Scattering)

 This section documents the scatter system — the MapDSL equivalent of
Hammer++'s Sprinkle Tool. The Sprinkle Tool is
data-driven via `.txt` KeyValues preset files in `scripts/hammer/sprinkle/`; MapDSL
replaces this with first-class DSL syntax that supports per-case weights, exclusion
masks (slope, volume, height range), grid snapping, and reproducible randomness via a
`seed` parameter.

### 16.1 The `scatter` block

```
scatter "forest_cluster" {
    surface = terrain1.top                    // §14 face reference (face or face-list)
    density = 0.6                               // 60% coverage (0..1)
    seed    = 42                                // reproducible random

    item "props/forest/tree_pine_01.mdl" {
        weight = 50                             // 50/100 = 50% probability
        scale  = 0.8 to 1.2                     // random scale range
        yaw    = 0 to 360                       // random yaw rotation
    }
    item "props/forest/rock_01.mdl" {
        weight = 30
        scale  = 0.5 to 1.5
    }
    item "props/forest/bush_01.mdl" {
        weight = 20
        scale  = 0.6 to 1.0
    }

    exclude slope > 45                          // don't place on steep surfaces
    exclude volume "rock_area"                  // don't place in this named volume
    align to normal tilt 10                     // align to surface with up to 10° tilt
    offset 4                                     // 4 units above surface
}
```

The `scatter` block is a top-level statement (sibling to `brush`, `entity`,
`displacement`, etc.). It expands at compile time to N individual
`entity { "classname" "prop_static" ... }` blocks (one per generated placement),
each with computed `origin`, `angles`, `model`, and per-case keyvalues.

### 16.2 How `density` works (coverage percentage)

`density` is a real number in `[0.0, 1.0]` (or equivalently `0%` to `100%`) that
controls the **per-cell probability** of placing an item. The scatter algorithm
subdivides the target surface into a regular grid of `cell_size × cell_size` cells
(default `cell_size` = the file's `default` grid; override with `cell = N`), then
for each cell rolls a random number in `[0, 1)`. If the roll is less than `density`,
the cell receives one item; otherwise it receives none.

- `density = 0.0` — no items placed (the scatter block is a no-op).
- `density = 0.5` — each cell has a 50% chance of receiving one item.
- `density = 1.0` — every cell receives exactly one item (uniform tiling).

The expected total item count is `density × (surface_area / cell_size²)`. For a
1024×1024 displacement with `cell = 32` and `density = 0.6`, the expected count is
`0.6 × (1024 / 32)² = 0.6 × 1024 = ~614 items`.

### 16.3 How `weight` and probability work (weighted cases)

Each `item` block carries an integer `weight` (default 1). The probability of a
given item being placed in a chosen cell is:

```
P(item_i) = weight_i / sum(weights)
```

For the example in §12.1 with weights 50, 30, 20 (sum = 100):

- `tree_pine_01.mdl` is placed with probability 50/100 = 50%.
- `rock_01.mdl` is placed with probability 30/100 = 30%.
- `bush_01.mdl` is placed with probability 20/100 = 20%.

The weights need not sum to 100 — they are normalised internally. `weight = 1` for
each of three items gives each a 1/3 chance. The Hammer++ Sprinkle Tool uses the same
weight/sum-of-weights scheme.

### 16.4 Exclusion masks (slope, volume, height range)

The `exclude` clause adds exclusion rules that prevent placement in certain
regions of the target surface:

| Exclusion form | Example | Effect |
|---|---|---|
| `exclude slope > N` | `exclude slope > 45` | Don't place on faces whose surface normal is more than N° from vertical (i.e. on steep slopes). |
| `exclude slope < N` | `exclude slope < 5` | Don't place on nearly-flat surfaces (useful for "place rocks only on slopes"). |
| `exclude volume "name"` | `exclude volume "rock_area"` | Don't place inside the bounding volume of the named brush (any brush with `targetname = "rock_area"` or `brush "rock_area" { ... }`). |
| `exclude height < Z` | `exclude height < 32` | Don't place below world Z = 32. |
| `exclude height > Z` | `exclude height > 512` | Don't place above world Z = 512. |
| `exclude mask <brush_expr>` | `exclude mask subtract(ref("no_build_zone"), ref("terrain"))` | CSG-subtract the mask brush from the placement area before sampling. |

Multiple `exclude` clauses may appear in a single `scatter` block; they combine with
AND (a placement is excluded if any one rule rejects it). The compiler evaluates
exclusions after the surface grid is built but before the random rolls.

### 16.5 Grid snapping of scattered objects

By default, scattered items are placed at the center of each qualifying grid cell.
The `cell = N` parameter controls the cell size:

```
scatter "forest_cluster" {
    surface = terrain1.top
    cell    = 32                              // 32 HU cells; ~16 items per 128×128 patch
    density = 0.6
    ...
}
```

If `cell` is omitted, the scatter defaults to `cell = use_grid` — i.e. it reads the
file's active `default` grid setting (Hammer++'s "Use Grid" toggle equivalent). This
is the recommended default because it keeps scatter density visually consistent with
the structural grid. For finer-grained placement, set `cell = 4` (or even `cell = 1`);
for sparse placement, set `cell = 128`. Explicit `cell = use_grid` is also accepted
and behaves identically to omitting the parameter.

Three sampling strategies are available (the Hammer++ Sprinkle Tool only supports the
first):

| Strategy | Use | Properties |
|---|---|---|
| `uniform` (default) | Trivial scatter | N points uniformly at random in the surface grid. Fast, but produces clumps and gaps. |
| `stratified` | Balanced scatter | Subdivide the surface's UV bounding box into a √N × √N grid; place one point per cell with small random jitter. Even coverage, slight irregularity. This is closest to Hammer++ Sprinkle's actual behaviour. |
| `poisson_disk` | Natural scatter | Bridson's algorithm: place points one at a time, reject any within `min_distance` of an existing point. Blue-noise distribution, looks most natural. Slower (O(N log N)). Requires `min_distance = N`. |

```
scatter "forest_cluster" {
    surface      = terrain1.top
    density      = 0.4
    sampling     = poisson_disk               // alternative: uniform | stratified
    min_distance = 24                          // required for poisson_disk
    seed         = 7
    ...
}
```

### 16.6 Storage: scattered objects become individual entities in the VMF

The `scatter` block expands at compile time to N individual `entity { ... }` blocks
(one per placement), each inheriting the chosen item's keyvalues and the computed
`origin` / `angles`. There is **no "scatter group" wrapper** in the emitted VMF —
scattered entities are ordinary `prop_static` (or whatever the `base` declares)
entities, indistinguishable from hand-placed ones.

Each scattered entity is auto-assigned to a visgroup named after the scatter block
(`forest_cluster_scatter` in the example), making them easy to select/delete in
Hammer++. Example emit:

```
entity
{
    "id"        "101"
    "classname" "prop_static"
    "origin"    "128 64 16"
    "angles"    "0 47 0"                       // random yaw
    "model"     "models/props/forest/tree_pine_01.mdl"
    "uniformscale" "1.1"
    editor { "visgroupid" "12" "color" "0 255 0" }     // 12 = the auto-created forest_cluster_scatter visgroup's ID
}
// ... N-1 more scattered entities ...
```

If the user wants to delete all scattered entities, they can delete the
`forest_cluster_scatter` visgroup in Hammer++ — that's the auto-cleanup path that
Hammer++ Sprinkle also exposes.

### 16.7 Reproducibility: the `seed` parameter makes scatter deterministic

The `seed = N` parameter (any 32-bit integer) seeds the pseudo-random number
generator used by the scatter algorithm. Re-running the compiler with the same seed
produces identical placements (same cells chosen, same items picked, same `yaw` /
`scale` / `tilt` random values).

Without a `seed`, the scatter is non-deterministic across compiles — the compiler
uses the current time as the seed. The compiler emits a `scatter_no_seed` info
message in this case, recommending that the user add an explicit `seed` for
reproducibility.

A top-level `seed = N` header directive (sibling to `grid =`, `sky =`, etc.) sets a
file-global default seed that all `scatter` blocks inherit unless they specify their
own. This is the recommended pattern for maps with multiple scatters — one global
seed gives the whole map reproducible randomness:

```
mapdsl v1
grid = 16
seed = 1337                                // file-global default

scatter "forest_a" { ... }                  // uses seed 1337
scatter "forest_b" { seed = 42, ... }       // overrides with 42
scatter "rocks"    { ... }                  // uses seed 1337
```

### 16.8 Presets: reusable scatter configurations

The `preset` / `presets` keyword (appearing in the EBNF `scatter_attr` productions
and the `scatter_unknown_preset` error class) lets the user define a named scatter
configuration once and reuse it across multiple surfaces. This mirrors Hammer++'s
`.txt` KeyValues preset files in `scripts/hammer/sprinkle/` (Hammer++'s
preset-file convention) but is a first-class DSL construct — no external file
lookup, no string-typed KV conventions.

**Defining a preset.** A `preset` block is a top-level declaration (sibling to
`scatter` itself). Its body is identical to a `scatter` block minus the `surface`
field — i.e. it carries `density`, `seed`, `cell`, `sampling`, `item { ... }`,
`exclude { ... }`, `align`, and `offset`, but no target face:

```
preset "forest" {
    density = 0.6
    seed    = 42
    cell    = 32
    item "props/forest/tree_pine_01.mdl" { weight = 50; scale = 0.8 to 1.2 }
    item "props/forest/rock_01.mdl"     { weight = 30; scale = 0.5 to 1.5 }
    item "props/forest/bush_01.mdl"     { weight = 20; scale = 0.6 to 1.0 }
    exclude slope > 45
    align to normal tilt 10
}
```

**Referencing a preset.** `scatter using "forest" on <face_ref>` instantiates the
named preset on the given surface:

```
scatter using "forest" on terrain1.top
scatter using "forest" on terrain2.top
scatter using "forest" on cliff_face.top
```

Each instantiation expands to its own set of `entity { ... }` blocks — the preset
is **copied** at compile time, not shared, so there is no runtime link between
the three placements. Each instantiation inherits the preset's `seed` (so the
three placements are deterministic and identical modulo the surface), but
per-instantiation overrides are allowed inside a trailing `{ ... }` block:

```
scatter using "forest" on terrain1.top { seed = 7 }      // override seed only
scatter using "forest" on terrain2.top { density = 0.4 } // thinner coverage
```

**Weighted preset lists.** `presets = [60% "forest", 30% "rocks", 10% "bushes"]`
lets each cell choose between multiple named presets with weighted probability
(same weighted-sum scheme as `item { weight = N }`, but at the preset level).
This is the recommended way to layer multiple biomes onto a single large surface:

```
scatter "mixed_terrain" {
    surface = terrain1.top
    presets = [60% "forest", 30% "rocks", 10% "bushes"]
    cell    = 32
}
```

The EBNF for both forms is given in Appendix G (productions `scatter_attr` and
`preset_weight = number, "%", string`).

If a referenced preset name is not defined in the current file or in any
`include`d file, the compiler emits a `scatter_unknown_preset` error (see §12.9).

### 16.9 Error classes for scatter

| Error class | Severity | Example message |
|---|---|---|
| `scatter_percent_sum` | warning | `Warning: scatter "forest" at line 53: percentages 60 + 30 + 20 = 110 (must equal 100 ± 1).` |
| `scatter_no_seed` | info | `Info: scatter "forest" at line 53: no seed; placement will be non-deterministic across compiles. Add \`seed = N\` for reproducibility.` |
| `scatter_unknown_preset` | error | `Error: scatter "forest" at line 53: preset "agave_plants" is not defined in this file or any include.` |
| `scatter_unknown_mask` | error | `Error: scatter "forest" at line 60: exclude volume "rock_area" — no brush named "rock_area" is defined.` |
| `scatter_zero_placements` | warning | `Warning: scatter "forest" at line 53: all candidate cells were excluded; 0 items placed.` |
| `scatter_entity_overflow` | error | `Error: scatter "forest" at line 53: projected placements (2150) plus existing entities (1900) exceeds engine entity limit (2048). Reduce density or cell size.` (Entity limit is the Source SDK 2013 baseline of 2048; CS:GO and later engines allow 4096 — the compiler reads the active game's limit from the asset DB.) |

---

## 16. Physics Simulation and Baking

This section documents how to define physics bodies and bake their
final resting pose into the emitted VMF. This is the MapDSL equivalent of Hammer++'s
Physics Tool, which simulates entities/brushes
interactively and "preserves their pose when simulation is finished" by writing the
final `origin` and `angles` back into the entity KV. MapDSL exposes this as a
declarative `physics { ... }` block that the compiler executes at emit time.

**`move_to_surface` is subsumed by `place on ... offset ...`.** Hammer++ exposes a
separate "Move Objects to Surface" tool; MapDSL does not need a separate construct
because §15's `place on <face_ref> at <placement> offset <N>` already covers the same
use case more generally — it places an entity on a face with an offset along the
face normal. The same primitive is used inside `scatter { ... }` blocks (§16) for
mass surface placement.

### 17.1 The `physics` block

```
physics "rockfall" {
    gravity  = (0 0 -800)                     // custom gravity (default: 0 0 -800)
    duration = 60                              // simulate 60 frames (at 60 Hz = 1 second)

    body "rock1" {
        brush       = rock_brush1               // §14 brush reference (named brush)
        mass        = 100                       // kg
        friction    = 0.8                       // 0..1
        restitution = 0.3                       // 0..1 (bounciness; 0.3 = 30% energy retained)
    }
    body "rock2" {
        brush       = rock_brush2
        mass        = 50
    }

    constraint hinge between rock1, rock2 at (0 0 64)   // hinge at world point (0 0 64)

    bake     = true                            // bake final positions
    bake_as  = static_prop                     // emit as prop_static (default)
}
```

The `physics` block is a top-level statement (sibling to `brush`, `entity`,
`scatter`, etc.). The compiler executes the simulation at emit time, after all
brushes and entities have been parsed and validated, and produces N baked
placements as specified by `bake_as`.

### 17.2 How physics bodies are defined

A physics body is declared with a `body "name" { ... }` block inside `physics`:

| Field | Type | Default | Meaning |
|---|---|---|---|
| `brush` | brush_ref | (required) | Reference to a previously-declared brush (see §14). The brush's plane equations become the body's collision hull. |
| `mass` | number (kg) | computed from volume × density | Body mass. If omitted, the compiler computes `mass = volume × density(material)` using Source's `surfaceproperties.txt` density table. |
| `friction` | number (0..1) | from material's `$surfaceprop` | Coulomb friction coefficient. 0 = frictionless, 1 = max friction. |
| `restitution` | number (0..1) | from material's `$surfaceprop` | Bounciness. 0 = no bounce, 1 = perfect elastic collision. |
| `linear_damping` | number | 0.1 | Linear velocity damping per second. |
| `angular_damping` | number | 0.1 | Angular velocity damping per second. |

For props (which already have a `.phy` collision mesh), the `brush` field may be
omitted in favour of `model = "path.mdl"`:

```
body "barrel1" {
    model       = "props_c17/oildrum001.mdl"
    mass        = 30
}
```

The body's collision shape comes from the model's `.phy` file (Source's compiled
collision mesh format).

### 17.3 Constraint types

Constraints are declared with the `constraint <type> between <body_a>, <body_b> at <point>` form. The full set of constraint types maps directly to Source's
`phys_*` entities:

| Constraint type | Source entity | Behaviour |
|---|---|---|
| `hinge` | `phys_hinge` | Hinge (1-axis rotation) around an axis through the given point. Has `friction`. |
| `ballsocket` | `phys_ballsocket` | Ball-and-socket: free rotation around the given point, no translation. |
| `slider` | `phys_slideconstraint` | Slider (1-axis translation) along an axis. Like a shower-ring on a rod. |
| `spring` | `phys_spring` | Spring with natural length and spring constant. |
| `length` | `phys_lengthconstraint` | Length constraint: preserves distance between two points; can be rigid (rod) or rope (give). |
| `pulley` | `phys_pulleyconstraint` | Pulley: sum of distances constant. |
| `ragdoll` | `phys_ragdollconstraint` | Ragdoll tether with per-axis movement + friction limits. |
| `rigid` | `phys_constraint` | Rigid (fixed): "nail/glue" — attaches two bodies rigidly. |
| `keepupright` | `phys_keepupright` | Torque to keep target body upright. |
| `motor` | `phys_motor` | Spins target body around an axis. |
| `magnet` | `phys_magnet` | Magnetic attachment (attracts metallic physics objects on contact). |

**Note (curated subset):** The 11 constraint types above are a curated subset of
the 17 `phys_*` constraint entities that Source exposes. The remaining 6
(`phys_convert`, `phys_constraintsystem`, `phys_info_constraint_anchor`,
`phys_ragdollmagnet`, `phys_motor` advanced variant, and `phys_magnet` advanced
variant) are advanced entities that do not have a clean DSL mapping. They can be
referenced by raw classname if needed — e.g.
`constraint phys_constraintsystem between rock1, rock2 at (0 0 64) { ... }` — in
which case the compiler emits the corresponding `phys_*` entity verbatim and
performs only light KV validation (no first-class DSL semantics).

Constraint-specific keyvalues (e.g. `friction`, `axis`, `spring_constant`,
`damping`, `length`, `load_scale`) appear inside the constraint block:

```
constraint hinge between rock1, rock2 at (520 32 16) {
    axis       = (0 0 1)                      // rotation axis (Z = swings horizontally)
    friction   = 5
    load_scale = 1
}

constraint spring between rock1, world at (0 0 64) {
    length           = 32
    spring_constant  = 50
    damping          = 5
}
```

The keyword `world` may be used as `body_b` to attach the constraint to the world
instead of to another body. The constraint then has only one attach point.

### 17.4 Simulation duration (frames or seconds)

The `duration` parameter sets how long the simulation runs:

```
duration = 60                  // 60 frames at 60 Hz = 1 second
duration = 4s                  // 4 seconds (alternative syntax; converted to frames internally)
duration = 240                 // 240 frames = 4 seconds
```

The compiler also supports an early-exit threshold:

```
duration = 600                                  // max 10 seconds
settle_threshold = 2                            // stop early if max velocity < 2 HU/s for ≥ settle_steps consecutive steps
settle_steps     = 30                           // (default 30) number of consecutive steps the velocity must stay below threshold
```

| Parameter | Type | Default | Meaning |
|---|---|---|---|
| `settle_threshold` | number (HU/s) | `2` | Maximum body velocity considered "at rest". |
| `settle_steps` | int | `30` | Consecutive steps the velocity must remain below `settle_threshold` before the simulation is considered settled. Higher values require longer stable periods (more conservative); lower values settle faster but may bake before bodies truly stop. |

If the simulation settles before `duration` frames have elapsed, the compiler stops
and bakes the current pose. If the simulation does not settle within `duration`
frames, the compiler bakes whatever pose the bodies are in at frame `duration` and
emits a `physics_not_settled` warning.

### 17.5 Baking options

The `bake` and `bake_as` fields control what the compiler emits:

| `bake_as` value | What gets emitted | Original brush handling |
|---|---|---|
| `static_prop` (default) | The body's final pose as a `prop_static` entity, with `model` set to a brush-derived collision hull and `origin` / `angles` set to the baked pose. | The original `brush = ...` world brush is **removed** from the emit (its geometry has been folded into the prop). |
| `keyframed` | The body's pose sampled at every K-th frame as a series of `prop_dynamic` entities with `prop_dynamic_ornament` parents animating along a `path_track`. Produces a keyframed animation. | Original brush removed. |
| `original_brush` | The original brush at its final position/orientation. No entity is emitted — the brush is translated/rotated to its baked pose. | Original brush is moved (not removed); its plane equations are recomputed for the new transform. |

The constraint entities (`phys_hinge`, `phys_spring`, etc.) are emitted only if
`bake_as = original_brush` (so the in-game physics continues to simulate them at
runtime). For `bake_as = static_prop` and `bake_as = keyframed`, the constraints are
**dropped** at emit time — a static prop does not need a runtime constraint.

The default is `bake_as = static_prop` because it produces the smallest VMF (one
entity per body, no constraint entities, no keyframed animation data). It is also
the closest match to what Hammer++'s Physics Tool produces ("the entity
becomes a static snapshot at its final pose", "no keyframe animation is
produced").

### 17.6 What gets emitted to VMF

For the example in §12.1 with `bake = true, bake_as = static_prop`:

```
// The original world brushes "rock_brush1" and "rock_brush2" are NOT emitted.
// They have been replaced by their baked prop_static equivalents:
entity
{
    "id"        "1"
    "classname" "prop_static"
    "origin"    "528 0 38"                      // baked final position
    "angles"    "12 47 5"                       // baked final orientation
    "model"     "models/_mapdsl_baked/rockfall_rock1.mdl"   // auto-generated collision hull
    "solid"     "6"                             // use model hull for collisions
    editor { "color" "0 255 0" "visgroupid" "7" }     // 7 = the auto-created rockfall_physics_bake visgroup's ID
}
entity
{
    "id"        "2"
    "classname" "prop_static"
    "origin"    "534 120 22"
    "angles"    "8 213 3"
    "model"     "models/_mapdsl_baked/rockfall_rock2.mdl"
    "solid"     "6"
    editor { "color" "0 255 0" "visgroupid" "7" }
}
// The constraint phys_hinge is NOT emitted — bake_as = static_prop drops it.
```

The auto-generated `models/_mapdsl_baked/<physics_name>_<body_name>.mdl` files are
emitted alongside the VMF as compiled `.mdl` + `.vvd` + `.vtx` + `.phy` quadruples,
ready for VBSP to consume. The compiler invokes Source's `studiomdl` (or the
project's own MDL compiler if studiomdl is unavailable) to compile these — the
project MDL compiler is a future implementation detail (a `vmf_dsl/mdl_compiler.py`
module that wraps `studiomdl` and exposes the same Python interface). If
`studiomdl` is not on the path, the compiler emits a `physics_no_mdl_compiler`
warning and falls back to `bake_as = original_brush` (so the map still compiles,
just with the brush at its final position rather than as a prop).

### 17.7 Collisions

Simulated objects collide with:

- **World geometry** — every `solid` in the `world` block is a static collision
  surface (zero mass, infinite friction). The compiler builds the world's collision
  hull from the union of all world `solid`s.
- **Other simulated bodies** — every `body` in the same `physics` block collides
  with every other body. Bodies in different `physics` blocks do NOT collide with
  each other (each `physics` block is an isolated simulation).
- **Displacement surfaces** — displacement faces (see §4.11) become collision
  surfaces with their sculpted height field. The compiler tessellates the
  displacement into triangles and feeds them to the physics solver as a triangle
  mesh collider.

**Note (in-game collision differs from simulation collision).** The "different
`physics` blocks do not collide" rule applies only to the **simulation phase**.
After baking, two `prop_static` entities produced by different `physics` blocks
DO collide in-game (because `solid = 6` gives each prop a per-model collision hull,
and Source's runtime collision system treats every `prop_static` as an independent
collider). This is correct engine behaviour but can surprise users who expected
the simulation-phase isolation to carry over to runtime.

Brush entities (`func_door`, `func_breakable_surf`, etc.) are **not** automatically
included in the collision world — the user must explicitly opt them in via
`collide_with = "entity_name"` inside the `physics` block:

```
physics "rockfall" {
    ...
    collide_with = [ref("func_door_1"), ref("func_breakable_glass")]
    ...
}
```

### 17.8 Error classes for physics

| Error class | Severity | Example message |
|---|---|---|
| `physics_unknown_body` | error | `Error: physics "rockfall" at line 53: body "rock3" is not defined in this physics block.` |
| `physics_unknown_brush` | error | `Error: physics "rockfall" at line 55: brush = "rock_brush_undefined" — no brush with this name exists.` |
| `physics_unknown_constraint` | error | `Error: physics "rockfall" at line 60: constraint "spider" is not a known constraint type. Available: hinge, ballsocket, slider, spring, length, pulley, ragdoll, rigid, keepupright, motor, magnet.` |
| `physics_not_settled` | warning | `Warning: physics "rockfall" at line 53: simulation did not settle within 600 frames; baking current pose.` |
| `physics_no_mdl_compiler` | warning | `Warning: physics "rockfall" at line 53: studiomdl not found on PATH; falling back to bake_as = original_brush.` |
| `physics_solver_crashed` | error | `Error: physics "rockfall" at line 53: Box3D solver crashed at frame 47 (NaN detected in body "rock2"). Reduce duration or check constraint setup.` |
| `physics_invalid_resting_position` | warning | `Warning: physics "rockfall" at line 53: body "rock1" ended in an invalid resting position (penetrates body "rock2" by 12 HU, or fell through the world). Bake proceeded; visually verify the preview before shipping.` |

The `physics_invalid_resting_position` warning fires when the simulation produces a
non-NaN but physically implausible resting pose — typically a body penetrating another
body or falling through the world collision mesh. The bake proceeds (the final pose
is still written), but the user is encouraged to review the preview render before
shipping. The `physics_solver_crashed` error fires separately when the solver itself
detects a NaN and aborts.

---

## 17. Preview Rendering

 This section documents the preview rendering system — the MapDSL
equivalent of the preview-rendering research (see Appendix H,
`preview_assets.md`). After a
successful compile, the compiler emits flat-color PNG previews of the map from
multiple angles, designed to be attached to the next LLM prompt for revision.
Materials are hashed to flat RGB colours and rendered with simple Lambertian
shading so the LLM sees spatial structure, not texture art.

### 18.1 The `preview` block

```
preview {
    game       = "hl2"                          // for asset-aware coloring (§19)
    views      = [top, front, side, iso_ne, iso_sw, perspective]
    resolution = 512                              // 512×512 per view
    shading    = flat                             // flat-color with simple lighting
    color_mode = hash                             // hash material name → unique color
    // or: color_mode = semantic                  // use curated palette
    background = transparent                       // or: "#202020"
    output     = "preview/"                        // directory for PNG files
}
```

The `preview` block is a top-level statement (sibling to `brush`, `entity`,
`scatter`, etc.). It controls the preview rendering that the compiler runs after a
successful compile. If omitted, the compiler renders no preview (the user must
explicitly request one via the `preview` CLI command — see §12.6).

### 18.2 Field reference

| Field | Type | Default | Meaning |
|---|---|---|---|
| `game` | string | (inherits from header `game = ...`) | Game ID for asset-aware coloring. If `game` is set in the header (§19), the preview uses the same game's material palette. |
| `views` | list of enum | `[top, front, side, iso_ne, iso_sw, perspective]` | Which camera views to render. Any subset is accepted. |
| `resolution` | int (pixels) | `512` | Side length of each rendered PNG (square images). Typical: 256 (thumbnail), 512 (default), 1024 (detail). |
| `shading` | enum | `flat` | `flat` (one normal per face, Lambertian) or `smooth` (Gouraud — not recommended for previews, blurs brush edges). |
| `color_mode` | enum | `hash` | `hash` (MD5 hash of material name → RGB), `semantic` (curated palette by material category), `monochrome` (all faces the same grey, for pure-geometry review). |
| `background` | string | `"#202020"` | `transparent` (RGBA, alpha=0 outside map silhouette — useful for top-down) or a hex color `#RRGGBB`. |
| `output` | string (path) | `"preview/"` | Directory for the emitted PNG files. Created if it does not exist. Relative to the `.vmdsl` file's directory. |
| `shadows` | bool | `false` | If `true`, render with a directional shadow map (slower, ~0.5s/view extra; gives strong depth cues). |
| `contact_sheet` | bool | `false` | If `true`, also emit a single composite PNG with all views tiled (3×2 grid, each labeled). |

**`game` field scope (preview vs header).** The preview block's `game` overrides
the header `game` **only for the preview renderer's color palette** (so a CS:GO
map can be previewed with HL2's material palette if the author prefers). The
header `game` still drives **asset and FGD validation** (§19) — e.g. if the
header declares `game = "csgo"`, the compiler validates every material/model/sound
against the CS:GO asset DB and FGD, regardless of what the preview block sets
its `game` field to. A typical use of the preview-block override is to swap to
`"hl2"` for a cleaner dev-texture palette when previewing a map that targets a
mod with a noisier material set.

### 18.3 How flat-color rendering works (hash material → RGB, Lambertian shading)

**Material → colour assignment:** Each material name is hashed to a flat RGB colour
using MD5 (deterministic, fast, well-distributed). The first 3 bytes of the MD5
digest give the `(R, G, B)` triple:

```python
import hashlib
def material_to_rgb(material_name: str) -> tuple[int, int, int]:
    h = hashlib.md5(material_name.lower().strip().encode()).digest()
    return (h[0], h[1], h[2])
```

Properties of this scheme:

- **Deterministic** — the same material renders the same colour on every map, so an
  LLM that has seen `concrete/concretefloor001` once recognises it again.
- **Collision-free in practice** — 24-bit space ≫ number of unique Source materials
  (~5–15k per game).
- **No semantic meaning** — concrete is not necessarily grey, metal not necessarily
  silver. This is a feature: it prevents the LLM from inventing "this wall is
  concrete because it's grey" hallucinations. The LLM must rely on the *spatial*
  signal.

The alternative `color_mode = semantic` uses a hand-curated `material_palette.json`
mapping known material categories to fixed colours (e.g. `tools/toolsnodraw` → grey,
`tools/toolsskybox` → sky blue, `nature/rock*` → brown, `concrete/*` → light grey,
`wood/*` → brown, `metal/*` → silver, `glass/*` → cyan, `water/*` → blue). When a
material isn't in the palette, the hash fallback is used. **Recommend starting with
`hash`-only and adding the semantic palette only if LLM accuracy suffers.**

**Shading:** Lambertian + ambient — the standard "diffuse shading" used by every
intro graphics course:

```
C_final = C_base * (ambient + (1 - ambient) * max(0, dot(N, L)))
```

Where:

- `L` = normalised direction to the directional light (the "sun"). Recommended:
  `L = normalize(0.4, -0.7, 0.6)` — a high sun so vertical walls are well-lit and
  floor/ceiling are differentiated.
- `ambient` = 0.35 — strong enough that shadowed faces are visible, weak enough
  that the sun direction is perceptible.
- `C_base` = the flat colour from above.
- `N` = the per-face outward normal (flat shading — one normal per face, not
  Gouraud or Phong).

This is `pyrender`'s default `Mesh.from_trimesh(mesh, smooth=False)` mode.

### 18.4 Camera placement (auto-center on map bbox, orbit at 45-degree intervals)

After brush→mesh extraction (which uses ValveVMF's parser and the existing
brush-geometry algorithm from §5 / `brush_geometry.md`), the compiler computes the
map's bounding box and centroid. Camera placement is automatic — the user does not
need to specify camera positions unless using `camera_override` (§12.5).

The default 6-view set, all targeting the map's centroid:

| View name | Camera Direction | FOV | Projection | Use |
|---|---|---|---|---|
| `top` | `(0, 0, +1)` looking down | 45° | Orthographic | Best for layout / floorplan |
| `front` | `(0, -1, 0)` looking north | 50° | Perspective | Front elevation |
| `side` | `(+1, 0, 0)` looking west | 50° | Perspective | Side elevation |
| `iso_ne` | `(+1, -1, +0.7)` normalised | 50° | Perspective | "Hero" shot — north-east isometric |
| `iso_sw` | `(-1, +1, +0.7)` normalised | 50° | Perspective | Back-side hero — south-west isometric |
| `perspective` | `(+0.7, -0.7, +1)` normalised | 35° | Perspective | Classic isometric / 3/4 view |

For perspective views, the camera eye is placed at
`center + direction × (diag × 1.4)` where `diag` is the bounding-box diagonal —
this guarantees the whole map fits in frame with ~20% margin.

For orthographic top-down, the view's `scale = diag × 0.6` so the map fills the
frame.

If the VMF `cameras` block declares any author cameras (see §4.13), the compiler
additionally renders each one labeled `author_<n>.png` — these are the author's
"intended" views of the map and are often the most informative single shots.

### 18.5 `camera_override` (custom camera)

For maps where the auto-bbox cameras don't capture the desired angle, the user can
override the default set with a single custom view:

```
preview {
    views = [perspective]                     // emit only the override view
    camera_override {
        position = (1024 -512 768)             // camera eye
        look_at  = (0 0 256)                   // look-at target
        fov      = 50                          // field of view in degrees
    }
}
```

When `camera_override` is present, the `views` list is ignored (the override is the
only camera rendered). This is useful for "show me this specific corner of the map"
previews. The current single-override design is a deliberate simplification: the
default 6-view set already covers the standard layout / elevation / isometric
compositions, and an author who needs both the default views AND a custom view can
simply omit `camera_override` and instead add author cameras via the VMF `cameras`
block (§4.13) — the renderer emits each author camera as an additional labeled
`author_<n>.png` view alongside the default set.

### 18.6 The `preview` CLI command

The MapDSL CLI exposes a standalone `preview` command for re-rendering a map
without re-compiling:

```
vmfdsl preview map.vmdsl --views top,iso               # render only top and iso views
vmfdsl preview map.vmdsl --resolution 1024             # high-detail render
vmfdsl preview map.vmdsl --shadows                     # enable directional shadow map
vmfdsl preview map.vmdsl --contact-sheet                # emit one composite PNG
vmfdsl preview map.vmdsl --output ./preview/            # custom output directory
```

The CLI flags override the corresponding fields in the `preview { }` block. If the
block is absent, the CLI defaults apply (6-view set, 512², no shadows, solid
`#202020` background, `preview/` output dir).

### 18.7 Performance

Empirically (see Appendix A and the preview rendering research):

| Map size | Brushes | Faces | Parse | Brush→mesh | Render ×6 views (CPU) | Mode | Total |
|---|---|---|---|---|---|---|---|
| Tiny (1 room) | ~20 | ~120 | 30 ms | 80 ms | 1.5 s | sync | **1.7 s**|
| Small (CS:GO de_dust2 short) | ~500 | ~3k | 100 ms | 600 ms | 3 s | sync | **3.9 s**|
| Medium (HL2 d1_trainstation_01) | ~2k | ~12k | 250 ms | 1.5 s | 5 s | sync | **7.3 s**|
| Large (Portal 2 sp_a2_bts1) | ~5k | ~30k | 600 ms | 4 s | 8 s (with mesh simplification) | async | **14 s**⚠ |
| Huge (L4D2 c5m1_waterfront) | ~10k | ~60k | 1.2 s | 8 s | 12 s (simplified) | async | **24 s**⚠ |

The **Mode** column distinguishes **sync** (VMF emit and preview render happen
in the same process invocation; the user sees the VMF and PNGs together) from
**async** (the VMF is emitted synchronously as the hard deliverable; preview
rendering is delegated to a background task and the PNGs appear 5–15 s later
via filesystem watch). The compiler switches to async mode automatically when
the brush count exceeds ~3,000.

For Small/Medium maps (the typical case), the 10-second target is comfortably met.
Large/Huge maps fall back to **async rendering** — the VMF is emitted synchronously
(the build's hard deliverable) and previews render in a background task; the user
gets the VMF immediately and the PNGs appear 5–15 s later via filesystem watch.

Mesh simplification (collapsing coplanar adjacent faces of the same material before
sending to pyrender) typically cuts face count 3–5× with no visible quality loss for
a preview. trimesh's `trimesh.simplify.quadric_decimation` is used.

### 18.8 Integration with vision LLMs

The PNG files emitted by the preview renderer are designed to be attached to the
next LLM prompt for revision. The recommended workflow:

1. Author writes a MapDSL file describing the intended map.
2. Compiler emits the VMF and the preview PNGs.
3. Author attaches the PNGs (or the contact sheet) to the next LLM prompt:
   "Here is my map's preview from 3 angles. The north wall looks too short;
   please revise the MapDSL to make it 256 HU taller."
4. LLM reads the spatial structure from the flat-color render and proposes edits.

The flat-color rendering scheme is specifically designed to suppress texture detail
(which would distract the LLM) while preserving spatial structure (which the LLM
needs). Empirically, vision LLMs (GPT-4V, Claude, Gemini) accept 512×512 PNGs at
~765 tokens per image (OpenAI's tile-based billing) and reliably identify brush
edges, room layouts, and prop placements from the flat-color renders.

### 18.9 Error classes for preview

| Error class | Severity | Example message |
|---|---|---|
| `preview_no_opengl` | warning | `Warning: preview at line 80: no EGL or OSMesa backend available; skipping preview. Install \`pyrender[osmesa]\` to enable.` |
| `preview_render_failed` | warning | `Warning: preview at line 80: pyrender.OffscreenRenderer failed for view "iso_ne": "out of memory". Skipping this view; other views may still render.` |
| `preview_no_mesh` | warning | `Warning: preview at line 80: map contains 0 visible brushes; nothing to render. Skipping preview.` |
| `preview_async` | info | `Info: preview at line 80: map size "Large" (>5k brushes); rendering asynchronously. PNGs will appear in ./preview/ within 15 s.` |

---

## 18. Asset Validation

 This section documents the asset validation system — the MapDSL
equivalent of the asset-validation research (see Appendix H,
`preview_assets.md`). When the header
declares a target game (e.g. `game = "csgo"`), the compiler validates every material,
model, sound, entity classname, and entity keyvalue reference in the file against
the actual game content. Missing assets produce errors or warnings with
"did-you-mean" suggestions.

### 19.1 The `game = "..."` header key

Add a top-level `game` key to the header (sibling to `grid`, `sky`,
`default_mat`, etc.):

```
mapdsl v1
game = "csgo"                                   // enables asset + FGD validation
convention = source
grid = 16
...
```

The value is one of the supported game IDs:

| Game ID | Game | Steam App ID |
|---|---|---|
| `csgo` | Counter-Strike: Global Offensive | 730 |
| `css` | Counter-Strike: Source | 240 |
| `hl2` | Half-Life 2 | 220 |
| `hl2ep1` | Half-Life 2: Episode One | 420 |
| `hl2ep2` | Half-Life 2: Episode Two | 420 |
| `portal2` | Portal 2 | 620 |
| `tf2` | Team Fortress 2 | 440 |
| `gmod` | Garry's Mod | 4000 |
| `l4d2` | Left 4 Dead 2 | 550 |

If `game` is omitted, the compiler emits a `no_game_declared` warning and skips
asset + entity validation:

```
warning[no_game_declared]: no `game = ...` header; asset & entity validation skipped.
  Build will still produce a VMF but typos in material/model names will not be caught.
```

The map still compiles; only validation is disabled.

### 19.2 How the asset DB is built (game directory walk + VPK parsing)

The asset DB is a SQLite file at `~/.cache/vmf_dsl/<game>.db`. It is built by
walking the game's install directory and parsing every VPK file listed in the game's
`gameinfo.txt` `SearchPaths` block. The build process:

1. **Locate the game install** via the Steam manifest. The existing
   `steam_app_lookup.py` in `/home/z/my-project/scripts/inspection/` already does
   Steam app-ID resolution.
2. **Parse `gameinfo.txt`** to get the ordered `SearchPaths` list. Each entry is
   one of:
   - `|gameinfo_path|.` — the game's own folder.
   - `|all_source_engine_paths|<dir>` — relative to Source SDK base.
   - A literal path (rare; usually relative).
   - A VPK file reference (`Game pak01` → resolve to `pak01_dir.vpk`).
3. **For each search path:**
   - If it's a folder: `os.walk` and collect every `.vmt`, `.vtf`, `.mdl`, `.wav`,
     `.mp3`, `.pcf`. Record `(relative_path, search_path_index, source_folder)`.
   - If it's a VPK: use the existing **`vpk_detect.py`** (6329 LOC, in
     `/home/z/my-project/scripts/vpk_detect.py` and `/home/z/my-project/upload/vpk_detect.py`)
     to read the VPK's directory tree without unpacking the file (VPK v1 has a
     single `directory` block at the head listing every contained file). Record
     `(relative_path, search_path_index, vpk_filename)`.
4. **Build a SQLite DB** with this schema:

```sql
CREATE TABLE materials (
    path        TEXT PRIMARY KEY,   -- e.g. "concrete/concretefloor001" (no ext, no "materials/" prefix)
    ext         TEXT,               -- "vmt"
    search_path INTEGER,            -- which SearchPaths entry resolved it
    source      TEXT                -- folder path OR vpk filename
);
CREATE TABLE models (
    path        TEXT PRIMARY KEY,   -- e.g. "props/cs_office/file_cabinet1.mdl"
    ext         TEXT,
    search_path INTEGER,
    source      TEXT
);
CREATE TABLE sounds (
    path        TEXT PRIMARY KEY,
    ext         TEXT,
    search_path INTEGER,
    source      TEXT
);
CREATE TABLE particles (
    path        TEXT PRIMARY KEY,
    ext         TEXT,
    search_path INTEGER,
    source      TEXT
);
CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
-- meta rows: game_name, game_dir, steam_app_id, manifest_version, build_date, vpk_count, file_count
```

5. **Cache the DB** at `~/.cache/vmf_dsl/<game>.db`. Rebuild only when:
   - The DB file doesn't exist, OR
   - The newest mtime of any file in any search path > `meta.build_date`, OR
   - The user passes `--rebuild-asset-db`.

A typical Source game (CS:GO) has ~50–100k files; the DB build takes 30 s to 5 min
depending on VPK count. Cached lookups are then microseconds.

**Loose-file override warning.** The asset DB records each asset's `search_path`
index, which mirrors Source's `gameinfo.txt` `SearchPaths` order. Loose files
(unpacked files in a folder search path) always take precedence over VPK-packed
copies of the same path — so a `materials/my_mod/wall.vmt` you drop into the
game's `materials/` folder will override the VPK's `materials/my_mod/wall.vmt`
at runtime, even though the VPK version is the "shipped" one. The compiler
emits an `asset_loose_file_overrides_vpk` info message when it detects this
situation during validation, so the user knows their loose edit will be the
one that ships.

The existing `vpk_detect.py` and `build_db.py` are reused. The DSL's
`vmf_dsl/asset_db.py` module (~300 LOC) imports `vpk_detect.py`'s
`parse_vpk_directory()` function (or copies the ~80 LOC of header-parsing code) and
builds the per-game asset DB described above. **The VPK-listing extraction code is
reused; the DB schema is rewritten** (the existing `cache_browser` schema with
`blobs`/`files`/`dats` tables is incompatible with what the DSL needs).

### 19.3 What gets validated

| Reference kind | DSL syntax | Resolves to | Severity if missing |
|---|---|---|---|
| Material | `mat = "concrete/concretefloor001"` (in brush / face) | `materials/concrete/concretefloor001.vmt` in DB | WARNING (engine falls back to default) |
| Model | `model = "props/cs_office/file_cabinet1.mdl"` (in entity) | `models/props/cs_office/file_cabinet1.mdl` in DB | **ERROR** (prop_static refuses to spawn) |
| Sound | `message = "ambient/alarms/apc_alarm_loop1.wav"` (in `ambient_generic`) | `sound/ambient/alarms/apc_alarm_loop1.wav` in DB | WARNING (silent ambient is annoying but not fatal) |
| Particle | `effect_name = "env_fire_medium"` (in info_particle_system) | effect name in any `.pcf` in DB | WARNING |
| Entity classname | `entity "name" prop_static { ... }` (header) | classname in FGD | **ERROR** (unknown entity class) |
| Entity keyvalue | `entity prop_static { wait = 1 }` (KV) | KV declared in FGD for `prop_static` | WARNING (KV may be valid for parent class) |
| Entity keyvalue type | `entity prop_static { angles = "foo" }` | KV value matches FGD-declared type | **ERROR** (type mismatch) |
| Spawnflag name | `spawnflags = StartsOpen | FooBar` | each name in FGD's `flags` block | **ERROR** if name not defined |
| Entity I/O output | `output OnStartTouch -> ...` | output declared in FGD | **ERROR** (entity has no such output) |

**Path normalisation rules:**

- **Materials** — strip directory prefix `materials/` and `.vmt` extension. The DSL
  `mat = "concrete/concretefloor001"` resolves to
  `materials/concrete/concretefloor001.vmt`.
- **Models** — keep the `models/` prefix and `.mdl` extension. The DSL
  `model = "props/cs_office/file_cabinet1.mdl"` resolves to
  `models/props/cs_office/file_cabinet1.mdl`. The DSL also accepts
  `model = "models/props/cs_office/file_cabinet1.mdl"` (with prefix) — the
  compiler normalises either form.
- **Sounds** — keep `sound/` prefix and extension. `message = "ambient/alarms/apc_alarm_loop1.wav"`
  (on `ambient_generic`) → `sound/ambient/alarms/apc_alarm_loop1.wav`. Sound KVs
  appear under several names in different entities (`message` on
  `ambient_generic`, `noise`/`noise1`/`noise2` on `func_door`/`func_button`, etc.);
  the FGD-driven lookup below handles whichever KV the FGD declares as type
  `sound`.
- **FGD-driven asset lookups** — the FGD declares keyvalue types like `studio`
  (model), `sound`, `material`, `sprite` (VTF). These tell the compiler which
  keyvalues should be looked up in which DB table:

```python
KV_ASSET_TABLE = {
    "studio":    "models",
    "sound":     "sounds",
    "material":  "materials",
    "sprite":    "materials",   # sprites are VTFs which live under materials/
}
```

### 19.4 Error severity

| Severity | When | Examples |
|---|---|---|
| **ERROR** (emit aborts) | VMF will not compile, or compile will produce a broken map. | Missing model, unknown entity classname, keyvalue type mismatch, undefined spawnflag name. |
| **WARNING** (emit proceeds) | VMF will compile but engine behaviour will differ from intent. | Missing material (engine substitutes magenta/black checkerboard), missing sound (silent), missing texture for sprite, spawnflags with undefined bits, unknown keyvalue (KV may be valid for parent class). |
| **INFO** (default silent) | Successful validation summary. | "validated 47 entity refs against 23,491 materials in csgo.db" |

The `--strict-materials` CLI flag promotes missing-material warnings to errors
(useful for CI pipelines where any missing asset should block the build).

### 19.5 Fuzzy matching for suggestions

When an asset reference does not resolve, the compiler runs a fuzzy-match against
the DB to suggest the closest valid alternatives:

```
error[asset_missing]: material 'concrete/concreteflor001' not found in game 'csgo'
  ┌─ maps/de_dust2_preview.vmdsl:42:9
  │
42│         mat = "concrete/concreteflor001"
  │         ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ did you mean:
  │                                              - concrete/concretefloor001
  │                                              - concrete/concretefloor001a
  │                                              - concrete/concretefloor002
```

The fuzzy match uses Python's `difflib.get_close_matches` with a cutoff of 0.6
(string similarity ratio). The top 5 closest matches are listed. For very common
typos (e.g. `concreteflor` vs `concretefloor`), the first suggestion is usually
the correct one.

### 19.6 FGD parsing

Entity classname and keyvalue validation uses the game's FGD (Forge Game Data) file.
The FGD is a plain-text file (shipped with the game's SDK install) that defines every
entity class the game makes available — its classname, base classes, keyvalues with
types, spawnflags, inputs, and outputs.

**Parser:** the DSL uses **`pySourceSDK/ValveFGD`** — same family as `ValveVMF`.
It parses base classes, keyvalue types, spawnflags, inputs, outputs, and returns
a Python class hierarchy.

**FGD file locations:**

| Game | FGD location | Filename |
|---|---|---|
| CS:GO | `<csgo>/sdk_content/fgd/` or downloaded separately | `csgo.fgd` |
| Half-Life 2 | `<hl2>/bin/` | `halflife2.fgd` |
| Half-Life 2: Episode One | `<hl2ep1>/bin/` | `halflife2.fgd` (inherits from HL2; ships the same file) |
| Half-Life 2: Episode Two | `<hl2ep2>/bin/` | `halflife2.fgd` (inherits from HL2; ships the same file) |
| Portal 2 | `<portal2>/bin/` | `portal2.fgd` |
| TF2 | `<tf2>/bin/` | `tf.fgd` |
| CS:S | `<css>/bin/` | `cstrike.fgd` |
| Left 4 Dead 2 | `<l4d2>/bin/` | `left4dead2.fgd` |
| Garry's Mod | `<gmod>/bin/` | `garrysmod.fgd` (huge — includes all mounted games) |

Note: the Episode One and Episode Two games do not ship their own FGD; they
inherit `halflife2.fgd` from the parent Source SDK base. The compiler resolves
the FGD by Steam app ID and walks `|all_source_engine_paths|hl2/bin/` as a
search-path fallback.

If the FGD isn't present (game installed but SDK not downloaded), the compiler:

1. Prints a one-line warning: `FGD for game 'csgo' not found; entity validation
   disabled. Run 'vmfdsl fetch-fgd csgo' to install.`
2. Falls back to a shipped **`core_entities.fgd`** — a minimal hand-curated FGD
   covering the ~30 entities every Source game shares (`info_player_*`,
   `prop_static`, `prop_physics`, `light`, `light_spot`, `light_environment`,
   `trigger_multiple`, `trigger_once`, `func_door`, `func_button`, `env_sprite`,
   `env_shake`, `env_explosion`, `logic_relay`, `logic_auto`, `point_template`,
   etc.). This means the DSL works out-of-the-box for basic maps even when the
   game's FGD is unavailable.

The `vmfdsl fetch-fgd <game>` CLI command downloads the FGD from a known mirror
(e.g. the Source SDK GitHub, or Valve's VDC wiki attachments — many are hosted
there) to `~/.cache/vmf_dsl/fgd/<game>.fgd`.

### 19.7 CLI: `vmfdsl check map.vmdsl --game csgo`

The MapDSL CLI exposes several commands for asset validation:

```
vmfdsl check map.vmdsl                       # parse + FGD-less semantic checks only (no asset DB lookup)
vmfdsl check map.vmdsl --game csgo           # explicit game override (overrides header `game = ...`)
vmfdsl check map.vmdsl --strict-materials    # promote material-missing warnings to errors
vmfdsl check map.vmdsl --no-fgd              # skip FGD-based entity validation

vmfdsl build map.vmdsl                       # full pipeline: parse + validate + emit VMF + render preview
vmfdsl preview map.vmf                       # render preview of an existing VMF (see §12.6)
vmfdsl fetch-fgd csgo                        # download the csgo FGD to ~/.cache/vmf_dsl/fgd/
vmfdsl rebuild-asset-db csgo                 # force-rebuild the manifest DB at ~/.cache/vmf_dsl/csgo.db
vmfdsl list-assets csgo --type material --filter "concrete/*"
                                            # query the manifest DB (interactive debugging)
```

**`check` without `--game` (and with no header `game = ...`):** the compiler
performs only **FGD-less parsing checks** — syntax validation, brace balancing,
forward-reference resolution, type-checking of `$var` interpolation, and shape-
helper argument validation. Asset and entity-classname validation are skipped
because no asset DB or FGD has been loaded. To get the full validation pass,
either add `game = "..."` to the header or pass `--game <id>` on the command
line.

Exit codes:

- `0` — clean compile (no errors, warnings allowed).
- `1` — at least one error.
- `2` — usage error (bad CLI args, missing game, etc.).

### 19.8 Caching: asset DB stored at `~/.cache/vmf_dsl/<game>.db`

The asset DB is cached at `~/.cache/vmf_dsl/<game>.db` (e.g.
`~/.cache/vmf_dsl/csgo.db`). The DB is rebuilt automatically when:

- The DB file doesn't exist (first run for this game).
- The newest mtime of any file in any search path > `meta.build_date` (the game was
  updated since the last DB build).
- The user passes `--rebuild-asset-db` to force a rebuild.

The DB build takes 30 s to 5 min depending on VPK count and disk speed. Cached
lookups are then microseconds — the validation pass over a typical map (a few
thousand asset references) takes <1 s.

The FGD is cached at `~/.cache/vmf_dsl/fgd/<game>.fgd`. The compiler re-downloads
the FGD only when `vmfdsl fetch-fgd <game>` is explicitly run (the FGD does not
change between game updates — only major SDK releases change it).

### 19.9 Error classes for asset validation

| Error class | Severity | Example message |
|---|---|---|
| `asset_missing` | error (model) / warning (material) / warning (sound) | `Error: model 'props/cs_office/file_cabinet1.mdl' not found in game 'csgo'. Did you mean: props/cs_office/file_cabinet2.mdl?` |
| `unknown_entity_class` | error | `Error: entity "spawn" nonexistent_thing at line 47: classname not in csgo.fgd. Did you mean: info_player_terrorist?` |
| `keyvalue_not_in_fgd` | warning | `Warning: entity "door1" func_door at line 53: keyvalue 'wait' is not documented in csgo.fgd for func_door. Available: movedir, speed, lip, wait, dmg, noise1, noise2, spawnflags, filtername.` |
| `keyvalue_type_mismatch` | error | `Error: entity "spawn" info_player_start at line 47: keyvalue 'angles' expects type 'angles' (3-component vector); got "foo".` |
| `unknown_spawnflag` | error | `Error: entity "door1" func_door at line 53: spawnflag 'FooBar' is not defined for func_door. Available: StartsOpen, Toggle, PassesBlockBullets, ...` |
| `unknown_output` | error | `Error: entity "spawn" info_player_start at line 47: output 'OnStartTouch' is not defined for info_player_start. Available outputs: (none).` |
| `no_game_declared` | warning | `Warning: no \`game = ...\` header; asset & entity validation skipped. Build will still produce a VMF but typos in material/model names will not be caught.` |
| `fgd_not_found` | warning | `Warning: FGD for game 'csgo' not found at ~/.cache/vmf_dsl/fgd/csgo.fgd; entity validation disabled. Run 'vmfdsl fetch-fgd csgo' to install. Falling back to core_entities.fgd (subset of entity classes only).` |
| `asset_db_stale` | info | `Info: csgo.db is older than the newest file in /home/.../csgo/materials/ (DB: 2026-08-01, file: 2026-08-21). Run 'vmfdsl rebuild-asset-db csgo' to refresh.` |

---

## 19. Appendix — Reference Tables

### Appendix A: All brush definition methods (quick reference)

| Method | Syntax | Output |
|---|---|---|
| Raw planes | `planes { plane (p1)(p2)(p3) mat=…; … }` | 1 brush, sides = input planes |
| Cuboid | `box (min) (max)` | 1 brush, 6 sides |
| Cube | `cube S at (x y z)` | 1 brush, 6 sides |
| Wedge | `wedge (min) (max) dir = ±x\|±y\|±z` | 1 brush, 5–6 sides |
| Cylinder | `cylinder (cx cy cz) radius R height H segments N axis = A` | 1 brush, N+2 sides |
| Polyhedron | `polyhedron [(p1)(p2)…]` | 1 brush, hull sides |
| Extrude | `extrude [(x y)…] dir = D distance H` | 1 brush, 2+N sides |
| Revolve | `revolve [(r h)…] axis = A segments N` | 1 brush, segment quads |
| Stairs | `stairs (cx cy cz) width W height H count N dir = D step_depth = D` | group of N brushes |
| Arch | `arch (cx cy cz) radius R width W height H segments N start = A end = B` | group of N brushes |
| Hollow | `hollow(box(...), thickness T)` | 6 brushes (room shell) |
| CSG subtract | `subtract(A, B)` | 1+ brushes |
| CSG intersect | `intersect(A, B)` | 1 brush |
| Boolean union | `union(A, B)` | `count(A)+count(B)` brushes (verbatim passthrough) |
| Convex hull | `hull(A, B)` | 1 convex brush (QuickHull envelope) |
| Mirror | `mirror(ref("name"), plane x\|y\|z = C)` or `plane = (p) (n)` | 1 brush |
| Array linear | `array(ref("x"), count = N, offset = (x y z))` | N brushes |
| Array grid | `array(ref("x"), rows = R, cols = C, row_offset = …, col_offset = …)` | R×C brushes |
| Array radial | `array(ref("x"), count = N, rotate = (axis, ang), around = (x y z))` | N brushes |
| Translate | `translate(ref("x"), (x y z))` | 1 brush |
| Rotate | `rotate(ref("x"), axis = A, angle = θ)` | 1 brush |
| Scale | `scale(ref("x"), factor = F)` | 1 brush |

### Appendix B: All helper operations (quick reference)

| Helper | Syntax | Effect |
|---|---|---|
| `align = world` | `face +z { align = world }` | Reset uaxis/vaxis to nearest world axes. |
| `align = face` | `face +z { align = face }` | Reset origin to face's bottom-left vertex. |
| `align = fit` | `face +z { align = fit }` | Scale texture to fill face exactly. |
| `align = C` | `face +z { align = C }` | Center texture on face. |
| `align = L/R/T/B` | `face +z { align = L }` | Justify to edge. |
| `rotate_texture = θ` | `face +z { rotate_texture = 45 }` | Rotate u/v basis by θ degrees. |
| `lock = true/false` | `brush { lock = true }` | Texture lock toggle. |
| `smooth = [g1 g2]` | `face +z { smooth = [1 2] }` | Smoothing group membership. |
| `lightmap = N` | `face +z { lightmap = 8 }` | Lightmap scale (HU/luxel). |
| `paint at (x y z) radius R height H falloff F` | inside `displacement` | Displacement sculpting helper. |
| `paint_alpha at (x y z) radius R alpha A falloff F` | inside `displacement` | Alpha blend painting. |
| `grid = N` (top-level) | `grid = N` in header | Global snap distance (see §9.3). |
| `auto_name = "prefix_{n}"` | top-level directive | Auto-increment targetnames. |
| `ref("name")` | inside expressions | Reference a previously-declared brush. |
| `expr(…)` | anywhere a number is expected | Arithmetic expression. |

### Appendix C: Common entity classnames and their keyvalues

#### C.1 Point entities

| Class | Purpose | Notable keyvalues |
|---|---|---|
| `info_player_start` | Player spawn (single-player) | `origin`, `angles`, `targetname` |
| `info_player_terrorist` / `info_player_counterterrorist` | CS:S spawn | `origin`, `angles` |
| `info_player_teamspawn` | TF2 spawn | `origin`, `angles`, `targetname` |
| `info_target` | Position marker (no behaviour) | `origin`, `targetname` |
| `info_node` / `info_node_hint` | AI navigation node | `origin`, `nodeid`, `hinttype` |
| `light` | Omni point light | `_light`, `_lightHDR`, `_constant_attn`, `_linear_attn`, `_quadratic_attn`, `_fifty_percent_distance`, `_zero_percent_distance` |
| `light_spot` | Cone light | `_light`, `_cone`, `_inner_cone`, `_exponent`, `_constant_attn`, `_linear_attn`, `_quadratic_attn` |
| `light_environment` | Sun + sky ambient (one per map) | `_light` (sun), `_ambient` (sky), `angles` (sun dir), `SunSpreadAngle` |
| `light_dynamic` | Moveable dynamic light | `_light`, `brightness`, `distance`, `_cone` |
| `info_lighting` | Lighting reference for prop_static | `origin`, `targetname` |
| `env_sprite` / `env_glow` | Sprite FX | `model`, `scale`, `rendercolor`, `rendermode`, `framerate` |
| `env_beam` | Laser beam | `LightningStart`/`LightningEnd`, `texture`, `rendercolor`, `Radius`, `life`, `BoltWidth` |
| `env_explosion` | Explosion FX | `iMagnitude`, `spawnflags` |
| `env_physexplosion` | Physics push | `targetname`, `magnitude`, `radius` |
| `env_shake` | Screen shake | `amplitude`, `radius`, `duration`, `frequency` |
| `env_fade` | Screen fade | `duration`, `holdtime`, `rendercolor`, `renderamt` |
| `env_smokestack` | Smokestack particle | `InitialState`, `SpreadSpeed`, `Speed`, `StartSize`, `EndSize`, `rate`, `JetLength`, `WindAngle`, `WindSpeed`, `rendercolor`, `SmokeMaterial` |
| `env_steam` | Steam jet | `InitialState`, `Type`, `SpreadSpeed`, `Speed`, `StartSize`, `EndSize`, `rate`, `JetLength`, `rendercolor` |
| `env_laser` | Laser beam (alt to env_beam) | `LaserTarget`, `texture`, `rendercolor`, `Width` |
| `env_mortar_control` | Mortar controller | `m_iszPlayerName` |
| `env_terrain_morph` | Terrain morph (rare) | `targetname` |
| `info_overlay` | Decal projection | `material`, `sides`, `Origin`, `BasisOrigin`, `BasisU`, `BasisV`, `BasisNormal`, `uv0`–`uv3`, `StartU`, `EndU`, `StartV`, `EndV` |
| `logic_auto` | Fires outputs on map load | `spawnflags`, outputs `OnMapSpawn`, `OnNewGame`, `OnLoadGame` |
| `logic_relay` | I/O router | `spawnflags`, outputs `OnTrigger`, `OnSpawn` |
| `logic_timer` | Periodic timer | `RefireTime`, `UseRandomTime`, `UpperRandomBound`, `LowerRandomBound`, outputs `OnTimer` |
| `logic_branch` | Branching logic | `targetname`, outputs `OnTrue`, `OnFalse` |
| `logic_case` | Multi-case switch | `case01`–`case16`, outputs `OnCase01`–`OnCase16` |
| `math_counter` | Numeric counter | `startvalue`, `min`, `max`, outputs `OutValue`, `OnHitMin`, `OnHitMax` |
| `point_template` | Spawns entity templates | `Template01`–`Template10` |
| `game_text` | On-screen text | `message`, `x`, `y`, `color`, `color2`, `effect`, `fadein`, `fadeout`, `holdtime`, `fxtime`, `channel` |
| `game_player_equip` | Equips players on spawn | `item_<name>` KVs |
| `point_viewcontrol` | Camera control | `targetname`, `fov`, `wait` |

#### C.2 Brush entities

| Class | Purpose | Notable keyvalues |
|---|---|---|
| `func_door` | Sliding door | `targetname`, `movedir`, `speed`, `lip`, `wait` (-1 = never auto-close), `dmg`, `noise1`/`noise2`, `spawnflags`, `filtername` |
| `func_door_rotating` | Rotating door | Same as `func_door` + `distance` (rotation degrees), `angles` |
| `func_brush` | Non-solid / render-only brush | `targetname`, `Solidity` (Toggle/Solid/Nonsolid), `DrawBrush`, `invert_exclusion` |
| `func_wall` | Solid decorative brush (legacy) | `targetname`, `renderamt`, `rendermode`, `rendercolor` |
| `func_wall_toggle` | Brush that can be hidden/shown | `targetname`, `spawnflags` |
| `func_button` | Use-activated button | `targetname`, `speed`, `wait`, `lip`, `movedir`, `spawnflags`, outputs `OnPressed`, `OnIn`, `OnOut` |
| `func_rot_button` | Rotating button | Similar to `func_button` + rotation KVs |
| `func_movelinear` | Linear-moving brush | `targetname`, `movedir`, `speed`, `startposition` (0–1), `openamount`, outputs `OnFullyOpen`/`OnFullyClosed` |
| `func_tracktrain` | Train on path | `targetname`, `targetfirsttraintarget`, `targetnextpath_track`, `speed`, `wheels`, `height`, `bank`, `startspeed`, `spawnflags` |
| `func_breakable` | Breakable brush | `targetname`, `health`, `material`, `explosion`, `minhealthdmg`, `spawnflags`, outputs `OnBreak` |
| `func_breakable_surf` | Breakable surface (glass panes) | `targetname`, `material`, `spawnflags` |
| `func_physbox` | Physics brush | `targetname`, `health`, `material`, `massScale`, `spawnflags` |
| `func_physbox_multiplayer` | MP physics brush | Similar to `func_physbox` + MP-specific |
| `trigger_multiple` | Reusable volume trigger | `targetname`, `wait`, `filtername`, `spawnflags`, outputs `OnStartTouch`, `OnEndTouch`, `OnEndTouchAll` |
| `trigger_once` | One-shot volume trigger | Same as `trigger_multiple`, fires once |
| `trigger_push` | Push volume | `pushdir`, `speed`, `spawnflags`, `filtername` |
| `trigger_hurt` | Damage volume | `damage`, `damagetype`, `delay`, `spawnflags` |
| `trigger_teleport` | Teleporter | `target`, `spawnflags` |
| `trigger_transition` | Level transition | `targetname` |
| `func_ladder` | Climbable volume | `targetname` ( Brushes use any texture; VBSP assigns ladder contents ) |
| `func_ladderendpoint` | Ladder top/bottom marker | `origin`, `targetname` |
| `func_lod` | Level-of-detail brush | `DisappearDist` |
| `func_areaportal` | Vis portal | `targetname`, `PortalVersion`, `StartOpen` |
| `func_areaportalwindow` | Vis portal window | `targetname`, `target`, `FadeStartDist`, `FadeDist` |
| `func_water` / `func_water_analog` | Water volume | `targetname`, `movedir`, `speed`, `startposition` |
| `func_monitor` | Renders another camera's view | `targetname`, `target` |
| `func_reflective_glass` | Reflective glass | `targetname`, `Bottom` |
| `func_smokevolume` | Smoke volume | `targetname`, `ParticleSpacing`, `Density`, `rendercolor`, `SmokeMaterial` |
| `func_dustcloud` | Dust cloud volume | `targetname`, `ParticleSpacing`, `Density`, `rendercolor` |
| `func_precipitation` | Rain / snow volume | `drawdist`, `preciptype` (rain=0, snow=1, ash=2, ashfall=3, particles=4) |
| `func_instance` | VMF instancing proxy | `file`, `targetname`, `fixup_style` |

#### C.3 Common spawnflags (per class — abbreviated)

| Class | Flag name | Bit value |
|---|---|---|
| `func_door` | Starts Open | 1 |
| `func_door` | Non-solid to Player | 4 |
| `func_door` | Passes BlockBullets | 8 |
| `func_door` | Toggle | 32 |
| `func_door` | Non-solid | 64 |
| `func_door` | Use Opens | 256 |
| `func_door` | Door Silent | 1024 |
| `trigger_multiple` | Clients | 1 |
| `trigger_multiple` | NPCs | 16 |
| `trigger_multiple` | Pushables | 32 |
| `trigger_multiple` | Physics Objects | 64 |
| `trigger_multiple` | Everything | 2048 |
| `func_button` | Don't move | 1 |
| `func_button` | Toggle | 32 |
| `func_button` | Touch Activates | 64 |
| `func_button` | Damage Activates | 128 |
| `func_button` | Use Activates | 256 |
| `func_breakable` | Only Break on Trigger | 1 |
| `func_breakable` | Touch | 2 |
| `func_breakable` | Pressure | 4 |
| `func_breakable` | Break on Spawn | 8 |
| `light` | Initially Dark | 1 |
| `light_spot` | Initially Dark | 1 |

### Appendix D: Common material names

#### D.1 Tool textures

| Material | Purpose |
|---|---|
| `TOOLS/TOOLSNODRAW` | Invisible face (default for unseen brush sides). |
| `TOOLS/TOOLSSKIP` | Skip face (compilers ignore). |
| `TOOLS/TOOLSHINT` | Hint brush (VVIS optimization). |
| `TOOLS/TOOLSAREAPORTAL` | Area portal surface. |
| `TOOLS/TOOLSCLIP` | Player clip (invisible, blocks player movement). |
| `TOOLS/TOOLSPLAYERCLIP` | Player-only clip (blocks players, not NPCs). |
| `TOOLS/TOOLSNPCCLIP` | NPC clip. |
| `TOOLS/TOOLSTRIGGER` | Trigger volume (mandatory for `trigger_*` entities). |
| `TOOLS/TOOLSSKYBOX` | Skybox surface (renders sky). |
| `TOOLS/TOOLSBLACK` | Pure black (unlit). |
| `TOOLS/TOOLSINVISIBLE` | Invisible but solid. |
| `TOOLS/TOOLSINVISIBLELADDER` | Invisible ladder surface. |
| `TOOLS/TOOLSBLOCKBULLETS` | Bullet clip (blocks bullets, not players). |
| `TOOLS/TOOLSBLOCKLOS` | Blocks line-of-sight checks. |
| `TOOLS/TOOLSBLOCKLIGHT` | Blocks light (shadow caster). |

#### D.2 Common surface materials (case-insensitive)

| Material | Typical use |
|---|---|
| `BRICK/BRICKWALL031B` | Brick walls. |
| `BRICK/BRICKFLOOR001A` | Brick floors. |
| `CONCRETE/CONCRETEWALL001A` | Concrete walls. |
| `CONCRETE/CONCRETEFLOOR001A` | Concrete floors. |
| `CONCRETE/CONCRETECEILING001A` | Concrete ceilings. |
| `STONE/STONEWALL001A` | Stone walls. |
| `STONE/STONESTEP001A` | Stone stair treads. |
| `WOOD/WOODWALL001A` | Wood walls. |
| `WOOD/WOODFLOOR001A` | Wood floors. |
| `WOOD/WOODDOOR001A` | Wood door surfaces. |
| `METAL/METALWALL001A` | Metal walls. |
| `METAL/METALFLOOR001A` | Metal floors. |
| `PLASTER/PLASTERWALL001A` | Plaster walls. |
| `TILE/TILEFLOOR001A` | Tile floors. |
| `NATURE/GRASSFLOOR001A` | Grass (displacement terrain). |
| `NATURE/DIRTFLOOR001A` | Dirt (displacement terrain, blend target). |
| `NATURE/ROCKFLOOR001A` | Rock (displacement terrain). |
| `DEV/REFLECTIVE_WALL` | Reflective dev wall (lighting preview). |
| `DEV/MEASURE_GRID` | Grid measurement texture (16 HU per cell). |
| `DEV/DEV_MEASUREGENERIC01` | Generic dev measurement. |

### Appendix E: Grid / unit reference

#### E.1 Source engine units

| Unit | Value |
|---|---|
| 1 Hammer Unit (HU) | 1 inch = 2.54 cm |
| Player eye height (standing) | ~64 HU |
| Player eye height (crouching) | ~28 HU |
| Player hull (standing) | 32 × 32 × 72 HU |
| Player hull (crouching) | 32 × 32 × 36 HU (CS:S: 32×32×45) |
| Max step height | 18 HU |
| Max walkable slope | 45.57° |
| Default grid spacing | 64 HU (configurable) |
| Standard door width | 48 HU (56 with frame) |
| Standard door height | 108 HU |
| Corridor width (normal) | 64 HU |
| Corridor width (wide) | 96–128 HU |
| Wall height (typical) | 128 HU |
| Wall height (tall) | 192–256 HU |
| Stair step height | 8 HU |
| Stair step depth | 16 HU |

#### E.2 Hammer grid sizes (powers of two)

| Size (HU) | Typical use |
|---|---|
| 1 | Fine detail, vertex microadjustments. |
| 2 | Small props, trims. |
| 4 | Detailed brushwork. |
| 8 | Trim work, small features. |
| 16 | Detail brushes, displacements. |
| 32 | Door frames, small obstacles. |
| 64 | Standard architectural geometry (walls, floors). |
| 128 | Room-sized blocks, large structures. |
| 256 | Outdoor terrain features, level bounds. |
| 512+ | Level bounds, skybox grid. |

#### E.3 Coordinate system

| Property | Value |
|---|---|
| Handedness | Right-handed |
| Up axis | +Z |
| Forward (worldspawn) | +X (east) |
| Left/North | +Y |
| World origin | (0, 0, 0) — worldspawn lives here |
| MDL axis caveat | In MDL models, +X is north and +Y is west (swapped relative to world). |
| `angles` order | Pitch Yaw Roll (degrees); Pitch about Y, Yaw about Z, Roll about X. |

#### E.4 Displacement power reference

| Power | Vertices per row | Total vertices | Triangles |
|---|---|---|---|
| 2 | 5 | 25 | 32 |
| 3 | 9 | 81 | 128 |
| 4 | 17 | 289 | 512 (may crash physics — avoid) |

`triangle_tag` values that compile:

| Value | Meaning |
|---|---|
| `9` | Flat surface — walkable. |
| `1` | Significant slope — still walkable. |
| `0` | Too steep — not walkable. |

### Appendix F: Reserved keywords

The following identifiers are reserved keywords and cannot be used as targetnames,
visgroup names, or variable names **in the syntactic context where the keyword is
active**. Most reservations are scoped: `spring`, `motor`, `magnet`, `length`,
`default`, `cell`, `body`, `mass`, `friction`, `to`, `cut`, `shell`, `game`, and
the other common-English words below are reserved only as the **syntactic tokens
they denote** (e.g. `spring` is reserved only as a `constraint_type` keyword
inside `constraint spring between ...`, not as a global targetname); an LLM may
still emit `entity "spring" prop_physics { ... }` without triggering a
`reserved_keyword_as_name` error. A small set of globally-reserved keywords
(those that appear as block openers, shape names, or header KVs) are listed
first; the context-scoped keywords follow.

**Globally reserved (cannot be used as a targetname, visgroup name, or variable
name anywhere in the file):**

```
mapdsl, v1, v2
convention, source, goldsrc
grid, snap, up
sky, skyname
default_mat, default_mat_visible
let, expr
include, prefab, instance
params, at, with
brush, entity, displacement, group, visgroup, hidden, camera, cordon, light, light_spot,
light_environment, prop, ladder, trigger_multiple, trigger_once
box, cube, wedge, cylinder, polyhedron, extrude, revolve, stairs, arch, hollow
planes, plane
face, top, bottom, north, south, east, west, mat, material, align, scale, lightmap, smooth, lock, rotation, uaxis, vaxis,
rotate_texture
contents, flags
func, detail, wall, brush, illusionary
origin, angles, targetname, spawnflags, parentname
color, comment, visgroupshown, visgroupautoshown, logicalpos
output, input, after, fire, true, false, none
paint, paint_alpha, radius, height, falloff, alpha, smooth, linear
mirror, plane, x, y, z
subtract, intersect, union, hull
translate, rotate, scale
array, count, rows, cols, row_offset, col_offset, around
ref
```

**Context-scoped reserved keywords (reserved only in their respective syntactic
positions):**

```
// §13 Multi-Grid header
grids, microgrid, structure, detail, micro, default

// §19 asset validation header key
game

// §16 scatter randomness seed
seed

// §16 scatter block (active inside `scatter { ... }`)
surface, density, weight, exclude, slope, volume
preset, item, sampling, uniform, stratified, poisson_disk,
min_distance, cell

// §14 face helper aliases (active as the dotted suffix of a `face_ref`)
treads, risers, sides, inner, outer, cut, shell

// §15 surface placement (active inside `place on ...` statements)
place, on, uv, world, bary, normal, tilt, offset

// §15 align-to-normal (active as the `align to normal [tilt N]` clause)
align, to

// §16 scatter block opener
scatter

// §17 physics block (active inside `physics { ... }`)
physics, body, constraint, hinge, ballsocket, slider, spring,
length, pulley, ragdoll, rigid, keepupright, motor, magnet,
mass, friction, restitution, linear_damping, angular_damping,
duration, gravity, bake, bake_as, static_prop, keyframed,
original_brush, settle_threshold, settle_steps, collide_with, between

// §18 preview block (active inside `preview { ... }`)
preview, views, resolution, shading, color_mode, background,
output, shadows, contact_sheet, camera_override, position,
look_at, fov, transparent, flat, hash, semantic, monochrome
```

**Notes on overloading and scoping:**

- **`align`** appears in two contexts: as a brush attribute (`align = world|face|fit`
  — global) and as the placement-statement prefix `align to normal [tilt N]`
  (§15 — context-scoped to `place on` and `scatter { ... }`). The compiler
  disambiguates by position; both uses are accepted.
- **`to`** is overloaded: it appears in scatter item ranges (`scale = 0.8 to 1.2`)
  and in placement statements (`align to normal`). Both uses are context-scoped.
- **`cut` and `shell`** are context-scoped to the trailing dotted suffix of a
  `face_ref` on a CSG result (e.g. `subtract(A,B).cut`). They are not reserved
  as global targetnames.
- **`spring`, `motor`, `magnet`, `length`, `body`, `mass`, `friction`, `cell`,
  `game`, `default`** are all context-scoped to their respective block types
  (constraint types, physics body fields, scatter cell config, header keys).
  They are freely usable as targetnames elsewhere.

Reserved keyword collisions: if an LLM emits a **globally-reserved** keyword as a
`targetname` (e.g. `entity "scatter" info_player_start { ... }`), the parser
emits a `reserved_keyword_as_name` error and suggests renaming to `scatter_1` or
similar. Context-scoped keywords used as targetnames do not trigger this error.

### Appendix G: Grammar sketch (EBNF)

A simplified EBNF showing the top-level structure. The full grammar is regular (LL(1))
and expressible in < 200 production rules — small enough for grammar-constrained
decoding to enforce at decode time.

The grammar covers:
- `target` (with `!` prefix), `param`, `shortcut_stmt` (light/cubemap/etc.),
  `cordon_stmt`, `face_selector`, `displacement_subblock`, `paint_stmt`, `coord2d`,
  `brush_attr`, `entity_attr`, `face_attr`. The `value` production admits all of
  these forms.
- Productions for the new feature sections:
  - `game`, `grids`, `microgrid`, `seed` global KVs (§13, §16, §19)
  - `scatter_decl` (§16), `physics_decl` (§17), `preview_decl` (§18) top-level blocks
  - `place_on_stmt` (§15) entity-internal statement
  - `face_ref` (§14) — generalised face reference used by §15, §16, §18
  - `grid_attr` on `brush_decl` / `entity_decl` / `displacement_decl` (§13)

```ebnf
file            = header, { top_level_stmt } ;
header          = "mapdsl", version, { global_kv } ;
global_kv       = ( "convention" | "grid" | "show_grid" | "up" | "sky" | "skyname"
                  | "default_mat" | "default_mat_visible" | "activecamera"
                  | "game" | "microgrid" | "seed"                       //
                  | "grids", "{", { grid_decl }, "}" ), "=", value ;   //
                // `show_grid` = bool; editor display preference (see §9.3).
                // `snap` is intentionally NOT in this list — use `grid` instead.
                // `game` (§19), `microgrid` (§13), `seed` (§16), `grids { }` (§13).

grid_decl       = ident, "=", number ;                                          //  §13
                // e.g. `default = 16`, `structure = 64`, `detail = 4`, `micro = 0.5`

top_level_stmt  = let_stmt
                | include_stmt
                | prefab_decl
                | instance_stmt
                | brush_decl
                | entity_decl
                | displacement_decl
                | visgroup_decl
                | group_decl
                | camera_stmt
                | cordon_stmt
                | shortcut_stmt                                                //
                | scatter_decl                                                 //  §16
                | physics_decl                                                  //  §17
                | preview_decl ;                                               //  §18

let_stmt        = "let", ident, "=", value ;
include_stmt    = "include", string, [ "as", ident ] ;
prefab_decl     = "prefab", string, "{", params_block, { top_level_stmt }, "}" ;
instance_stmt   = "instance", string, "at", coord, [ "{", params_block, "}" ] ;

brush_decl      = "brush", [ string ], "{", shape_stmt, { brush_attr }, { face_block }, "}" ;
shape_stmt      = box_shape | wedge_shape | cylinder_shape | polyhedron_shape
                | extrude_shape | revolve_shape | stairs_shape | arch_shape
                | hollow_shape | subtract_shape | intersect_shape | union_shape | hull_shape
                | mirror_shape | array_shape | translate_shape | rotate_shape
                | scale_shape | planes_shape ;

// brush-level attribute productions
brush_attr      = "mat", "=", value
                | "align", "=", align_mode
                | "scale", "=", number
                | "lightmap", "=", number
                | "smooth", "=", list
                | "lock", "=", bool
                | "func", "=", ident                // detail, wall, brush, illusionary, ...
                | "visgroup", "=", string
                | "hidden", "=", bool
                | "comment", "=", string
                | "color", "=", color
                | "logicalpos", "=", string
                | "grid", "=", ident ;             //  §13 — named-grid assignment
align_mode      = "world" | "face" | "fit" | "center" | "C" | "L" | "R" | "T" | "B" ;

// face selector + face attribute productions
face_block      = "face", face_selector, "{", { face_attr }, "}" ;
face_selector   = axis_face | index_face | normal_face ;
axis_face       = ( "+" | "-" ), ( "x" | "y" | "z" )
                | "top" | "bottom" | "north" | "south" | "east" | "west" ;   // aliases
index_face      = integer ;                                                    // 0-indexed
normal_face     = "normal", coord ;                                           // unit vector
face_attr       = brush_attr                                                  // inherits all brush attrs
                | "uaxis", "=", "[", coord, number, "]", number              // Valve 220 form
                | "vaxis", "=", "[", coord, number, "]", number
                | "rotation", "=", number
                | "rotate_texture", "=", number ;

// §14 — generalised face reference (used by §15 place_on, §16 scatter, §18 cubemap)
// Note (lexer): `+x`/`-x`/`+y`/`-y`/`+z`/`-z` are 2-character tokens — the lexer must
// recognise them as a single token (not `+` followed by `x`). The `axis_alias`
// production lists them as string literals for clarity.
face_ref        = ident, [ ".", face_spec ] ;
face_spec       = axis_alias
                | "face", "[", integer, "]"
                | "face", "(", "normal", coord, ")"
                | helper_alias ;
axis_alias      = "top" | "bottom" | "+x" | "-x" | "+y" | "-y" | "+z" | "-z"
                | "east" | "west" | "north" | "south" ;
helper_alias    = "treads" | "risers" | "sides" | "inner" | "outer"
                | "cut" | "shell" ;                    // multi-brush helpers (§12.5); context-scoped to a face_ref suffix
face_ref_list   = "[", face_ref, { ",", face_ref }, "]" ;                       // list form

entity_decl     = "entity", [ string ], classname, "{", { entity_attr }, { brush_decl },
                  { output_stmt }, { place_on_stmt }, "}" ;                     //  place_on_stmt
classname       = ident ;                                                     // info_player_start, func_door, ...
entity_attr     = "targetname", "=", ident
                | "origin", "=", coord
                | "angles", "=", coord                                       // P Y R
                | "spawnflags", "=", spawnflags_value
                | "parentname", "=", ident
                | "color", "=", color
                | "visgroup", "=", string
                | "hidden", "=", bool
                | "comment", "=", string
                | "logicalpos", "=", string
                | "grid", "=", ident                                          //  §13 — propagated to inline brushes
                | ident, "=", value ;                                        // any class-specific KV
spawnflags_value = integer                                                   // raw int form
                | ident, { "|", ident }                                       // OR-notation form
                | "[", ident, { ",", ident }, "]" ;                          // list-notation form

// target admits `!activator` etc.
output_stmt     = "output", ident, "->", target, ".", ident, "(", [ param ], ")",
                  [ "after", delay, [ "s" ] ], [ "fire", times ] ;
target          = "!" ident                                                  // !activator, !self, !player, !world, !caller
                | ident ;                                                     // entity targetname or classname (broadcast)
param           = number | string | coord | color | "" ;                     //  empty string allowed
delay           = number ;                                                   // seconds (e.g. 0.5, 1.23, 0)
times           = "-1" | integer ;                                          // -1 = forever; 0 = never; N = N times

// §15 — surface placement statement (inside entity_decl or scatter item)
place_on_stmt   = "place", "on", face_ref, "at", placement,
                  [ "align", align_to_normal ], [ "offset", offset_value ] ;
placement       = "uv", "(", number, number, ")"                              // space-separated (no comma)
                | "world", "(", number, number, number, ")"
                | "bary", "(", number, number, number, ")" ;
align_to_normal = "to", "normal", [ "tilt", number ] ;
offset_value    = number                                                     // single-distance offset along normal
                | "(", number, number, number, ")" ;                        // arbitrary world-space offset

// §16 — scatter / sprinkle block
scatter_decl    = "scatter", string, "{", { scatter_attr }, "}" ;
scatter_attr    = "surface", "=", ( face_ref | face_ref_list )
                | "density", "=", number                                    // 0.0 .. 1.0
                | "cell", "=", ( number | "use_grid" )                     // grid cell size (HU) or active grid (default)
                | "seed", "=", integer
                | "sampling", "=", sampling_mode
                | "min_distance", "=", number
                | "mode", "=", scatter_mode
                | "random_yaw", "=", bool
                | "random_pitch", "=", number
                | "random_roll", "=", number
                | "normal_align", "=", bool
                | "offset", "=", coord
                | "bounds", "=", "box", coord, coord
                | "mask", "=", ident                                        // brush expression (exclusion mask)
                | "slope_min", "=", number
                | "exclude", exclude_clause
                | "align", align_to_normal
                | "preset", "=", string                                     // §16 preset reference
                | "presets", "=", "[", preset_weight, { ",", preset_weight }, "]"
                | item_decl ;
sampling_mode   = "uniform" | "stratified" | "poisson_disk" ;
scatter_mode    = "additive" | "subtractive" | "replace" | "overwrite" ;
exclude_clause  = "slope", ( ">" | "<" ), number
                | "volume", string
                | "height", ( ">" | "<" ), number
                | "mask", ident ;
item_decl       = "item", string, "{", { item_attr }, "}" ;
item_attr       = "weight", "=", integer
                | "scale", "=", number, "to", number
                | "yaw", "=", number, "to", number
                | "pitch", "=", number, "to", number
                | "roll", "=", number, "to", number
                | ident, "=", value ;                                        // any class-specific KV (e.g. skin, rendercolor)
preset_weight   = number, "%", string ;                                      // e.g. `60 % "agave_plants"`

// §17 — physics simulation and baking block
physics_decl    = "physics", string, "{", { physics_attr }, "}" ;
physics_attr    = "gravity", "=", coord
                | "duration", "=", ( integer | number, "s" )
                | "settle_threshold", "=", number
                | "settle_steps", "=", integer
                | "solver", "=", ( "box3d" | "havok" )
                | "bake", "=", bool
                | "bake_as", "=", bake_mode
                | "collide_with", "=", "[", ident, { ",", ident }, "]"
                | body_decl
                | constraint_decl ;
bake_mode       = "static_prop" | "keyframed" | "original_brush" ;
body_decl       = "body", string, "{", { body_attr }, "}" ;
body_attr       = "brush", "=", ident
                | "model", "=", string
                | "mass", "=", number
                | "friction", "=", number
                | "restitution", "=", number
                | "linear_damping", "=", number
                | "angular_damping", "=", number ;
constraint_decl = "constraint", constraint_type, "between", ident, ",", ident,
                  "at", coord, [ "{", { constraint_attr }, "}" ] ;
constraint_type = "hinge" | "ballsocket" | "slider" | "spring" | "length"
                | "pulley" | "ragdoll" | "rigid" | "keepupright"
                | "motor" | "magnet" ;
constraint_attr = ident, "=", value ;                                        // e.g. axis = (0 0 1), friction = 5
                // Note (semantic validation): the permissive `ident = value` shape keeps
                // the grammar LL(1); constraint-specific KVs (axis, friction, spring_constant,
                // damping, length, load_scale, etc.) are validated **semantically** against
                // the constraint_type — e.g. `hinge` requires `axis`, `spring` requires
                // `spring_constant`, `length` requires `length`, etc. A KV that does not
                // match the constraint type emits a `constraint_kv_mismatch` warning.

// §18 — preview rendering block
preview_decl    = "preview", "{", { preview_attr }, "}" ;
preview_attr    = "game", "=", string
                | "views", "=", "[", view_name, { ",", view_name }, "]"
                | "resolution", "=", integer                                // 256 | 512 | 1024
                | "shading", "=", ( "flat" | "smooth" )
                | "color_mode", "=", ( "hash" | "semantic" | "monochrome" )
                | "background", "=", ( "transparent" | color )
                | "output", "=", string                                     // output directory
                | "shadows", "=", bool
                | "contact_sheet", "=", bool
                | "camera_override_block" ;
view_name       = "top" | "front" | "side" | "iso_ne" | "iso_sw"
                | "iso_45" | "perspective" | "author_0" | "author_1" | ident ;
camera_override_block = "camera_override", "{", { camera_override_attr }, "}" ;
camera_override_attr = "position", "=", coord
                | "look_at", "=", coord
                | "fov", "=", number ;

// shortcut statements (expand to entity_decl at parse time)
shortcut_stmt   = light_stmt | light_spot_stmt | light_env_stmt
                | player_spawn_stmt | cubemap_stmt | prop_stmt | ladder_stmt ;
light_stmt      = "light", [ string ], "at", coord,
                  "color", color, "brightness", number ;
player_spawn_stmt = "player_spawn", "at", coord, [ "angles", coord ] ;
cubemap_stmt    = "cubemap", "at", coord, [ "sides", "=", face_ref_list ] ;   //  sides optional
prop_stmt       = "prop", [ string ], "model", string, "at", coord ;
ladder_stmt     = "ladder", "{", { brush_decl }, "}" ;

// cordon statement
cordon_stmt     = "cordon", ( "off" | "on", box_or_block ) ;
box_or_block    = "box", coord, coord                                        // single-box shorthand
                | "{", { "box", coord, coord }, "}" ;                         // multi-box block form

camera_stmt     = "camera", "at", coord, "look", coord ;                     //  parenthesized

displacement_decl = "displacement", string, "{", { disp_attr }, "}" ;
disp_attr       = "base", "=", shape_stmt
                | "face", "=", face_selector                                  //
                | "power", "=", ( "2" | "3" | "4" )
                | "elevation", "=", number
                | "subdiv", "=", bool
                | "flags", "=", integer
                | "mat", "=", string
                | "blend_mat", "=", string                                  // metadata only (§4.11.2)
                | "grid", "=", ident                                          //  §13 — snaps base brush coords
                | "normals", "{", { row_assign }, "}"
                | "distances", "{", { row_assign }, "}"
                | "offsets", "{", { row_assign }, "}"
                | "offset_normals", "{", { row_assign }, "}"
                | "alphas", "{", { row_assign }, "}"
                | "triangle_tags", "{", { row_assign }, "}"
                | paint_stmt ;                                                //
row_assign      = "row", integer, "=", number, { number } ;
paint_stmt      = ( "paint" | "paint_alpha" ), "at", coord,
                  "radius", number,
                  ( "height", number | "alpha", integer ),
                  [ "falloff", falloff_mode ] ;
falloff_mode    = "smooth" | "linear" | "constant" | "quadratic" ;

visgroup_decl   = "visgroup", string, "{", { visgroup_attr }, { visgroup_decl }, "}" ;
visgroup_attr   = "color", "=", color ;
group_decl      = "group", [ string ], "{", { brush_decl | entity_decl }, "}" ;

// coord2d for extrude/revolve profiles
// Precedence note for `value`: a `face_ref` like `wall1.top` is only parsed as
// such in contexts that expect one (entity `sides` KV, scatter `surface` attr,
// `place on` target, cubemap `sides` list). In other contexts (e.g. an arbitrary
// KV value on a custom entity), the same token sequence is parsed as a string.
// This keeps the grammar LL(1) — the parser selects the `face_ref` alternative
// only when the surrounding production explicitly calls for one.
value           = number | string | coord | coord2d | color | ident | "true" | "false" | "none"
                | expr_call | list | spawnflags_value
                | face_ref ;                                                  //  §14 — face references as values
coord           = "(", coord_slot, coord_slot, coord_slot, ")"                // parenthesized (shape args)
                | coord_slot, coord_slot, coord_slot ;                        // bare (keyvalue values)
coord_slot      = number | expr ;                                              // each slot admits expr (incl. $var arithmetic — see §4.16.1, §3.7)
coord2d         = "(", coord_slot, coord_slot, ")"                             // for extrude/revolve
                | coord_slot, coord_slot ;
color           = "#", 6 hex_digits ;
list            = "[", { value, [ whitespace ] }, "]" ;
expr_call       = "expr", "(", expr_body, ")" ;                              // optional alias for bare arithmetic
```

**Counting production rules:** the above sketch contains ~110 productions. The full grammar (with all shape-helper sub-productions
like `box_shape`, `cylinder_shape`, etc., each expanding to ~5 rules) brings the
total to ~180 productions, still under the < 200 EBNF rule target from §1.3.

### Appendix H: References (synthesised from the research artefacts)

The source research documents in this directory provide the complete bibliographic
basis for this design:

1. **`vmf_spec.md`** — Valve Developer Community wiki, "VMF (Valve Map Format)" and
   cross-referenced pages (Coordinates, Smoothing groups, Displacement, Worldspawn,
   func_door, MAP file format, Hammer Face Edit Dialog, Hammer Map Operations Toolbar,
   Generic Keyvalues Inputs and Outputs). 11 primary URLs cited.
2. **`existing_dsls.md`** — Survey of VMF, Quake MAP, TrenchBroom, Radiant, Source 2
   VMAP, Unity YAML, Unreal Blueprints, Godot TSCN, Doom UDMF, and Python VMF libraries
   (ValveVMF, plumber_core, vmf-forge, map2vmf, Godot VMFLib). 90+ URLs cited.
3. **`llm_dsl_design.md`** — LLM code generation research (Fowler 2026, Microsoft
   DevBlogs 2025, DSL-Xpert 2.0, Wang et al. NeurIPS 2023, Text2DSL arXiv 2026),
   token efficiency comparisons (Markdown/YAML/JSON/TOML/CSV/S-expressions/TOON),
   constrained decoding (Outlines, LMQL, GCD, CRANE), long-context drift, and failure
   mode taxonomies. 100 sources cited.
4. **`brush_geometry.md`** — Brush representation (H-rep, plane winding, vertex recovery
   via 3-plane intersection), texture mapping (Valve 220 projection, Justify buttons,
   Align World/Face), displacement surfaces (power 2/3/4, all seven sub-blocks),
   common construction patterns (cuboid/wedge/cylinder/sphere/stairs/arch/L-shape/bevel),
   entity placement, grid and snapping (player hull 32×32×72, door/corridor/wall
   dimensions), and 15+ recommended helper operations with pseudocode. 92 sources cited.

Two additional research artefacts provide the basis for the new feature sections (§13–§19):

5. **`scatter_physics.md`** — Hammer++ Sprinkle Tool, Physics Tool, Move Objects tool,
   Microgrid, multi-grid concept design, VMF face/surface referencing via `side.id`,
   and surface placement primitives (UV / barycentric / displacement). 28 sources cited
   (12 fetched in full via Wayback Machine — VDC is now behind an Anubis proof-of-work
   bot wall — plus the Hammer++ official site and GitHub source). Underlies §13, §14,
   §15, §16, §12.
6. **`preview_assets.md`** — Preview rendering stack (ValveVMF → trimesh → pyrender
   with OSMesa/EGL), flat-colour rendering design (MD5-hash material → RGB, Lambertian
   shading, optional semantic palette), camera placement (6-view auto-bbox set),
   asset validation (SQLite manifest DB per game, reuses `vpk_detect.py` for VPK
   parsing), and FGD parsing (ValveFGD). Underlies §18, §19, and parts of §16 (asset
   validation for scatter models).

This design document is intended to be sufficient as a standalone specification. No
further research should be required to implement the MapDSL parser and compiler,
including the new feature sections.

---

*End of design document.*
