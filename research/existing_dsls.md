# Existing DSLs & Formats for Map/Level Design

**Task ID:** RESEARCH-EXISTING-DSLS
**Agent:** research-existing-dsls
**Date:** 2026-09-13
**Purpose:** Survey existing domain-specific languages and file formats for brush-based / level / map design — focusing on Source engine / VMF, with side glances at Quake, Radiant, TrenchBroom, Unity, Unreal, Godot, Doom, and the research literature on LLM-friendly DSL design — to inform the design of a new VMF-targeting DSL suitable for LLM generation.

---

## 0. Methodology

- Twenty-three targeted web searches were run via the `z-ai` CLI `web_search` function (results saved as `search_*.json` in this same directory). Topics spanned:
  1. Valve Map Format (VMF) structure and syntax
  2. Hammer Editor internals
  3. Quake / Radiant / TrenchBroom .map formats (brush-based sibling formats)
  4. Python VMF libraries (ValveVMF / PySourceSDK, etc.)
  5. Source engine map compilation pipeline (VBSP, VVIS, VRAD)
  6. Source 2 Hammer / VMAP / DMX
  7. Other game engine scene formats (Unity .unity, Unreal Blueprints, Godot .tscn, Doom UDMF / WAD)
  8. LLM-driven DSL generation research (Grammar Prompting, DSL-Xpert, Microsoft DSL Copilot, Text2DSL)
  9. Structured-output format comparisons (JSON vs YAML vs Markdown vs TOML vs S-expressions vs TOON)
  10. Constrained decoding and grammar-constrained generation
  11. Brush geometry internals: half-spaces, winding order, plane point ordering, CSG, displacements, UV projection, texture alignment
- Sources include the Valve Developer Community wiki, quakewiki.org, book.leveldesignbook.com, source2.wiki, GitHub repos, the level-design community (TWHL, TF2Maps, valvedev.info, slipseer, worldofleveldesign), academic papers (arXiv, ACM DL, ScienceDirect, NeurIPS), Martin Fowler's blog, OpenAI Community, devblogs.microsoft.com, and various Stack Exchange / Reddit threads.
- Eleven additional prior searches (`search_01_*` through `search_11_*`) were already present in this directory from earlier research and were re-read and incorporated.
- Where snippets were insufficient, general domain knowledge of the VMF specification was used to fill in concrete syntax examples; every such example is labeled "per the VMF spec" or "representative example" rather than presented as a verbatim quote.

---

## 1. Hammer Editor and the Valve Map Format (VMF)

### 1.1 What VMF is

Per the Valve Developer Community wiki (https://developer.valvesoftware.com/wiki/VMF_(Valve_Map_Format), 2006–2026), a `.vmf` file is the **plain-text source code of a map** authored in Valve Hammer Editor (the Source 1 in-house level editor). Like any source file, it must be compiled via VBSP/VVIS/VRAD into a binary `.bsp` before it can be played. VMF is a KeyValues-style hierarchical text format: a tree of named classes, each containing key/value property pairs and child classes, delimited by braces.

### 1.2 Top-level structure

A typical VMF file looks like this (representative example synthesized from the spec and the reddit `r/gamedev` thread on VMF quads):

```
versioninfo
{
    "editorversion" "400"
    "editorbuild" "8864"
    "mapversion" "1"
    "formatversion" "100"
    "prefab" "0"
}
visgroups
{
}
viewsettings
{
    "bSnapToGrid" "1"
    "bShowGrid" "1"
    "bShowLogicalGrid" "0"
    "nGridSpacing" "64"
}
world
{
    "id" "1"
    "mapversion" "1"
    "classname" "worldspawn"
    "skyname" "sky_day01_01"
    "maxpropscreenwidth" "-1"
    solid
    {
        "id" "2"
        side
        {
            "id" "3"
            "plane" "(0 0 0) (64 0 0) (0 64 0)"
            "material" "BRICK/BRICKWALL031B"
            "uaxis" "[1 0 0 0] 0.25"
            "vaxis" "[0 0 -1 0] 0.25"
            "rotation" "0"
            "lightmapscale" "16"
            "smoothing_groups" "0"
        }
        side
        {
            "id" "4"
            "plane" "(...)"
            ...
        }
        ...
    }
    entity
    {
        "id" "100"
        "classname" "info_player_start"
        "origin" "128 128 64"
        "angles" "0 0 0"
    }
}
cameras
{
}
cordon
{
}
```

### 1.3 Anatomy of a brush (`solid`)

- A `solid` is **a list of `side` definitions**, each defining an **infinite plane** by three points. The plane's half-space is determined by the winding order of those three points — the convention is **clockwise when viewed from outside the brush** (so that the normal points outward). The Valve wiki states "the first marks the bottom left of the face, the second marks the top left, and the third marks the top right" — i.e. a clockwise winding when seen from outside.
- Vertices of the final brush are **not stored explicitly**; they are recomputed by Hammer / VBSP as intersections of three planes. This is why the `crashfort/HammerPatch` project (https://github.com/crashfort/HammerPatch) notes that "vertices' positions are recalculated every time from plane points" — Hammer loses precision in this round-trip.
- Each `side` carries texture alignment as **uaxis/vaxis vectors** of the form `[x y z offset] scale`, plus `rotation`, `lightmapscale`, and `smoothing_groups`.
- Brushes must be **convex** (Source only supports convex shapes; concave brushes must be split — see the Hammer tutorial video series by 3kliksphilip / TopHATTwaffle).

### 1.4 Anatomy of an `entity`

Entities are class-keyed nodes that may or may not include a `solid` block (brush entities like `func_door` do; point entities like `info_player_start` don't). They carry `origin`, `angles`, targetnames, and any class-specific keyvalues.

### 1.5 Entity I/O (inputs/outputs)

Per valvedev.info (https://valvedev.info, "Entity Interactions in Source's Input/Output System", 2018): the Source engine's I/O system is a **declarative connection graph embedded in entity keyvalues**. An entity can carry a `connections` block:

```
entity
{
    "id" "101"
    "classname" "func_button"
    "targetname" "btn_door_open"
    connections
    {
        "OnPressed" "door_01,Open,,0,-1"
    }
    solid { ... }
}
```

The format is `<OutputName> "<target>,<input>,<parameter>,<delay>,<times_to_fire>"`. This is essentially a **mini-DSL for event wiring** that lives inside the entity definition.

### 1.6 Displacements

Per the Valve wiki (https://developer.valvesoftware.com/wiki/Displacement) and the `dispinfo` class documentation, displacements are stored as a child block of a `side`:

```
side
{
    ...
    dispinfo
    {
        "power" "2"
        "startposition" "[0 0 0]"
        "elevation" "0"
        "subdiv" "0"
        normals { ... row-by-row normal vectors ... }
        distances { ... per-vertex distance along normal ... }
        offsets { ... }
        offset_normals { ... }
        alphas { ... blend amounts ... }
        triangle_tags { ... }
        allowed_verts { ... }
    }
}
```

Power is 2, 3, or 4 (the subdivision power, giving 5×5, 9×9, or 17×17 vertex grids). Power 4 is generally discouraged because it can cause compile errors. **Displacement data is enormous and verbose** — every vertex's normal, distance, offset, offset-normal, alpha, and triangle tag is enumerated explicitly.

### 1.7 What VMF handles well

- **Lossless round-trip** with Hammer (every property, ID, visgroup assignment, camera position is preserved).
- **Human-readable** plain text — diff-friendly for version control.
- **Hierarchical KeyValues** maps cleanly onto tree-walking parsers in any language.
- **Self-describing**: every node is a class with named properties (no positional confusion).

### 1.8 What VMF handles poorly

- **Verbosity**: every brush face requires ~8 key/value pairs; a 1000-brush map easily exceeds 50,000 lines.
- **Plane-point redundancy**: 3 points per face when 1 plane (normal + distance) would do; winding-order ambiguity causes flipped faces.
- **No CSG primitives**: hollow, carve, intersect are Hammer-edit-time operations, not file-format features (the `Hammer_Carve_Command_Usage` wiki page is explicit about this).
- **Implicit IDs**: every `solid`, `side`, `entity` has an integer `id` that must be globally unique and is required by Hammer; an LLM that loses track of IDs produces a corrupt file.
- **Displacement verbosity**: ~6 per-vertex attribute arrays per face.
- **Texture alignment UX**: uaxis/vaxis are an awkward `[3-vector + offset] scale` syntax that is non-trivial for humans (and LLMs) to construct correctly for non-axis-aligned faces.
- **Entity I/O strings**: comma-separated, with implicit empty fields; easily malformed.
- **No comments**: VMF (KeyValues) supports `//` comments in theory but Hammer strips them on save, so they're effectively useless.

### 1.9 Sources for §1

- https://developer.valvesoftware.com/wiki/VMF_(Valve_Map_Format)
- https://developer.valvesoftware.com/wiki/Hammer_Carve_Command_Usage
- https://developer.valvesoftware.com/wiki/Hammer_Face_Edit_Dialog
- https://developer.valvesoftware.com/wiki/Displacement
- https://developer.valvesoftware.com/wiki/MAP_(file_format)
- https://valvedev.info/articles/what-goes-into-compiling-a-source-map/
- https://valvedev.info/articles/entity-interactions-in-sources-input-output-system/
- https://justsolve.archiveteam.org/wiki/Valve_Map_Format
- https://github.com/crashfort/HammerPatch
- https://www.reddit.com/r/gamedev/comments/4vjg1i/valve_map_file_vmf_need_help_on_finding_out_how/
- https://gamebanana.com/tuts/19763 (Hammer VMF→MAP export is unreliable — confirms plane-point representation differs from .map)
- https://www.youtube.com/watch?v=GBL1aW2fe_E ("What is a VMF File?")
- https://github.com/Dylancyclone/VMF2OBJ

---

## 2. Brush-Based Sibling Formats: Quake MAP, Radiant, TrenchBroom

### 2.1 Quake MAP format (the original)

Per quakewiki.org (https://quakewiki.org/wiki/Quake_Map_Format), book.leveldesignbook.com (https://book.leveldesignbook.com/level-design/map-formats/map, 2024), and the original Quake MAP specs at gamers.org (1996), the `.map` format is **a 3D file format devised for Quake 1 (1996)** and now emerging as the de-facto standard for brush-based level editors. It is plain text and slightly JSON-like.

**Classic Quake 1 brush syntax:**

```
{
  ( 256 64 16 ) ( 256 64 0 ) ( 256 0 16 ) wood_wood5 0 0 0 1 1
  ( ... next face ... )
  ( ... next face ... )
}
```

Each face line is: `(x1 y1 z1) (x2 y2 z2) (x3 y3 z3) texture_name [offset_x offset_y] [rotation] [scale_x scale_y]` — the exact field count varies between Quake 1 (3 numbers), Quake 2/3 (4 numbers), and the "Valve 220" variant (u/v axis vectors).

**An entity block wraps brushes:**

```
{
  "classname" "info_player_start"
  "origin" "128 128 24"
  "angle" "90"
}
{
  "classname" "func_door"
  "targetname" "door_01"
  "speed" "100"
  {
    ( ... brush ... )
  }
}
```

Comments use C-style `//`. Files contain a flat sequence of entity blocks; the first block (whose `classname` is `worldspawn`) holds the world brushes.

### 2.2 Quake 3 / Radiant brushDef (Brush Primitives)

Per the TrenchBroom issue (https://github.com/TrenchBroom/TrenchBroom/issues/2425) and NetRadiant-Custom wiki, Quake 3 introduced a **brushDef** block with a different texture-projection model:

```
{
  brushDef
  {
    ( 0 0 0 ) ( 0 0 1 ) ( 0 1 0 ) ( ( 0.015625 0 0 ) ( 0 0.015625 0 ) ) common/caulk 0 0 0
    ( ... )
  }
}
```

The `( ( su sz tu ) ( sv sz tv ) )` matrix is a **parallel texture projection** — two texture-space basis vectors and an offset. This is the model VMF eventually borrowed (it appears in the uaxis/vaxis fields).

### 2.3 Valve 220 MAP format

Per the Valve Developer Community wiki (https://developer.valvesoftware.com/wiki/MAP_(file_format), updated Sept 2026), the **"Valve 220"** variant extended classic Quake MAP to carry explicit u/v axis vectors per face — exactly the same idea as VMF's uaxis/vaxis. TrenchBroom allows choosing between classic Quake, Quake 2, and Valve 220 formats when creating a map.

### 2.4 TrenchBroom

Per the TrenchBroom reference manual (https://trenchbroom.github.io/manual/) and the Level Design Book (https://book.leveldesignbook.com/level-design/editors/trenchbroom, 2025):

- TrenchBroom is a **modern, open-source, cross-platform brush-based level editor**.
- Native file format is **plain-text Quake .MAP** (it can read both classic and Quake 3 brushDef styles, plus Valve 220 UVs).
- Supports a "Quake 3 (Valve)" hybrid format that combines brush primitives' expressiveness with Valve-220 UVs.
- Designed for Quake 1/2/3, Half-Life/GoldSrc, and many Quake-engine derivatives.

### 2.5 Radiant (GtkRadiant / NetRadiant / NetRadiant-Custom)

Per https://developer.valvesoftware.com/wiki/NetRadiant-Custom, https://icculus.org/gtkradiant/documentation/q3radiant_manual/, and jkhub.org:

- GtkRadiant is the **id Software / Loki-descended level editor** for Quake 3, Doom 3, and Half-Life.
- Reads/writes the same `.map` format (with engine-specific quirks).
- NetRadiant-Custom is a community fork that lets mappers toggle between axial projection, brushDef, and Valve 220 brush formats as a preference.

### 2.6 Comparison: VMF vs Quake MAP family

| Property | Quake MAP (classic) | Quake 3 brushDef | Valve 220 MAP | VMF |
|---|---|---|---|---|
| Syntax | Brace-delimited, line-per-face | Brace-nested blocks with texture matrix | Brace-delimited, face has `[u-axis] [v-axis]` | KeyValues classes, one property per line |
| Plane spec | 3 parenthesized 3-points | 3 points + matrix | 3 points + 2 axis vectors | 3 points (same string) |
| Texture | Name + 3-5 numbers | Parallel projection matrix | u/v axis vectors `[x y z off] scale` | uaxis/vaxis (same as Valve 220) |
| IDs | None — implicit ordering | None | None | Explicit integer `id` per object |
| Comments | `//` supported, preserved | `//` | `//` | `//` syntax exists but Hammer strips on save |
| Entities | Flat list of brace-blocks | Same | Same | Nested under `world` (worldspawn) and `entity` |
| Displacements | Not supported | Not supported | Not supported | Full `dispinfo` block |
| Editor metadata | None | None | None | cameras, visgroups, cordon, viewsettings |
| Compile target | Quake BSP, Half-Life BSP | Quake 3 BSP | Quake/Half-Life BSP | Source BSP via VBSP/VVIS/VRAD |
| Verbosity | Compact (1 line/face) | Medium | Medium | Very verbose (~8 lines/face) |

### 2.7 What a new VMF DSL should borrow from .map

- **One-line-per-face brush syntax** — dramatic token reduction (~8×).
- **C-style `//` comments that are preserved** — VMF strips them.
- **Implicit ordering / no required IDs** — VMF's `id` integers are pure editor bookkeeping; an LLM-targeted intermediate format can drop them.
- **Brace-delimited brush blocks** (visually unambiguous, easy for both humans and LLMs to balance).
- **The Valve 220 u/v-axis texture syntax** for non-trivial alignment, but provide **shorthand defaults** (`"material" "BRICK/BRICKWALL031B"` with no axis → axis-aligned fit).

### 2.8 What a new VMF DSL should avoid from .map

- **Three-point plane specification** — it is *redundant* (3 points encode 1 plane + an arbitrary winding hint). An LLM-friendly DSL should accept a more compact "axis-aligned box" primitive or an explicit `(normal_x normal_y normal_z distance)` form, and only require 3-point notation for arbitrary planes.
- **Positional texture fields** (the `0 0 0 1 1` suffix in classic Quake) — too easy to miscount.
- **Mixing multiple brush-format variants in one file** (the Quake 3 vs brushDef vs Valve-220 problem TrenchBroom has to navigate).

### 2.9 Sources for §2

- https://quakewiki.org/wiki/Quake_Map_Format
- https://www.gamers.org/pub/Quake/level_editing/fileform.html (Quake MAP Specs, 1996)
- https://book.leveldesignbook.com/level-design/map-formats/map (2024)
- https://book.leveldesignbook.com/level-design/editors/trenchbroom (2025)
- https://trenchbroom.github.io/manual/
- https://github.com/TrenchBroom/TrenchBroom/issues/2425 (Quake 3 brush format discussion)
- https://developer.valvesoftware.com/wiki/MAP_(file_format)
- https://developer.valvesoftware.com/wiki/NetRadiant-Custom
- https://icculus.org/gtkradiant/documentation/q3radiant_manual/ch02/pg2_1.htm
- https://spawnhost.wordpress.com/articles/quake-1-radiant-tutorial (2019)
- https://quark.sourceforge.io/ (Quake Army Knife face formats reference)
- https://bugs.thedarkmod.com/view.php?id=5711 (brush format exporter details)
- https://dev.to/azure/quake-engine-maps-in-threejs (parsing notes)

---

## 3. Source 2 Hammer / VMAP

Per the Valve Developer Community wiki (https://developer.valvesoftware.com/wiki/VMAP, 2026) and source2.wiki (https://www.source2.wiki/File_Formats, 2026):

- **VMAP is Source 2's native map format**, replacing VMF.
- It is **a DMX file under binary serialization** by default (text-DMX export is also possible).
- DMX is a KeyValues successor (KV3) supporting typed data (vectors, matrices, arrays, element references).
- Source 2 uses separate `.vmdl` (model), `.vmat` (material), `.vxml`/`.vsnd`/`.vtex` files, breaking the monolithic VMF into modular assets.
- Hammer for Source 2 can import VMF for migration purposes.

**Relevance to a new VMF DSL:** Source 2 is mostly out of scope for this project (which targets Source 1 / VMF), but its **modular asset breakdown** is a useful design hint — separating geometry from entity logic from materials is more LLM-friendly than VMF's monolithic tree.

---

## 4. Python Libraries for VMF

### 4.1 ValveVMF (pySourceSDK)

- Repo: https://github.com/pySourceSDK/ValveVMF
- PyPI: https://pypi.org/project/valvevmf/
- TF2Maps announcement: https://tf2maps.net/threads/pysourcesdk-source-engine-resources-for-python.27160/ (2021)

ValveVMF is a Python library that parses `.vmf` files into Python objects (a tree of `VClass` nodes with `VProperty` children), allows modification, and serializes back to VMF. It exposes brush/solid/side/entity as Python objects.

### 4.2 PySourceSDK (umbrella)

Per TF2Maps (2021): PySourceSDK is a collection of Python tools for Source engine work, including:
- **ValveVMF** — VMF parsing/editing
- **ValveMDL** — model file parsing
- **ValveFGD** — FGD (entity definition) parsing

This is the closest thing to an "official" Python VMF ecosystem.

### 4.3 plumber_core (Rust, but referenced for VMF→generic 3D)

- Repo: https://github.com/lasa01/plumber_core
- A Rust library for converting Source VMF maps (and related files) into a generic 3D format, primarily for a Blender importer. Mentioned here as a reference for VMF parsing pipelines, even though it's not Python.

### 4.4 vmf-forge (Rust)

- Repo: https://github.com/LaVashikk/vmf-forge
- Rust parser/serializer for VMF.

### 4.5 map2vmf (Python)

- Repo: https://github.com/Ammarillo/map2vmf
- A Python GUI that converts Source `.map` files to `.vmf`. Useful as a reference for the MAP↔VMF syntactic differences.

### 4.6 VMFLib (Godot)

- https://godotengine.org/asset-library/asset/VMFLib — a Godot addon that creates VMF files and exports to BSP, targeted at Portal 2.

### 4.7 VMF Optimizer

- https://developer.valvesoftware.com/wiki/VMF_Optimizer — an open-source program that reduces VMF file size by collapsing redundant brush data. Useful precedent for what counts as "redundant" in VMF.

### 4.8 Other Source-Python ecosystem

- "Adding Python to Source" (https://developer.valvesoftware.com/wiki/Adding_Python_to_Source, 2024) — describes the difficulty of embedding Python in Source itself (out of scope, but documents the broader Python↔Source landscape).
- Metastruct/map-compiling-toolkit (https://github.com/Metastruct/map-compiling-toolkit) — wraps vbsp/vvis/vrad for batch compiling.

### 4.9 What these libraries tell us about a new DSL

- The Python ecosystem for VMF is **thin but functional**. ValveVMF gives you object-level access to the same tree Hammer reads/writes, but **it does not provide a higher-level DSL**. You still write the same verbose tree, just via Python method calls.
- A new VMF DSL should sit **above** ValveVMF (or a similar parser) — compile the DSL into VMF, and let ValveVMF/ValveVMF-equivalent libraries do the low-level serialize/parse.
- None of the existing libraries address **LLM generation** as a design goal. That is the gap this project targets.

---

## 5. Source Engine Map Compilation Pipeline

Per https://developer.valvesoftware.com/wiki/VBSP, https://valvedev.info/articles/what-goes-into-compiling-a-source-map/, https://dev.wallworm.com/development/bsp/bsp-compile-log/, and the Slammin' Source Map Tools page (https://developer.valvesoftware.com/wiki/Slammin'_Source_Map_Tools, 2026):

- **VBSP** (Valve Binary Space Partitioning) — first stage. Reads the VMF, computes the BSP tree from brushes, splits along partition planes, generates the initial face list, writes the .bsp. Also writes the .prt (portal file) used by VVIS.
- **VVIS** (Valve Visible Information Set) — second stage. Computes the Potentially Visible Set (PVS) from the portal file. Often the slowest stage for complex maps.
- **VRAD** (Valve Radiosity Simulator) — third stage. Bakes static lighting onto faces and displacements.
- **VBSP "Only Entities" mode** (https://robmaister.com/2010/08/10/proper-use-of-the-only-entities-option-for-vbsp/) — overwrites entity values in an existing .bsp without re-running geometry compilation; useful for tweaking entity I/O without rebuilding.

**Relevance to a new VMF DSL:** A new DSL doesn't need to interact with VBSP/VVIS/VRAD directly — it only needs to produce valid VMF that VBSP will accept. The compile pipeline is a downstream consumer; the DSL→VMF compiler just needs to know what VBSP rejects (invalid brush geometry, missing required keyvalues, mismatched entity I/O targets).

---

## 6. Other Game Engine Scene/Level Formats (Inspiration)

### 6.1 Unity — `.unity` YAML scenes

Unity scenes are serialized as YAML documents where each object is a `--- !u!CLASS_ID &OBJECT_ID` block. Example:

```yaml
--- !u!1 &100000
GameObject:
  m_ObjectHideFlags: 0
  m_Name: PlayerSpawn
  m_Transform: {fileID: 100004}
  m_Layer: 0
--- !u!4 &100004
Transform:
  m_GameObject: {fileID: 100000}
  m_LocalPosition: {x: 0, y: 1, z: 0}
  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}
```

- **Strengths**: typed, references via fileID, diff-friendly.
- **Weaknesses**: very verbose, opaque to humans without Unity, references break if fileIDs are manually edited.
- **Applicable to VMF?** Partially — Unity's `fileID` reference pattern is similar to VMF's `targetname`/entity-id system. YAML as the wire format is worth considering (see §7 on token efficiency).

### 6.2 Unreal Engine — Level Blueprints + .umap

- Levels are saved as `.umap` (binary, sometimes with a text-export form).
- Behavior is authored in **Level Blueprints** — a visual node-based scripting language (per https://dev.epicgames.com/documentation/unreal-engine/introduction-to-blueprints-visual-scriptting/).
- A 2024 community push ("Please, stop using Level Blueprints" — https://ukustra.medium.com/please-stop-using-level-blueprints-now-691246c3ad41) argues for moving level scripting out of blueprints and into the level data itself, with explicit data assets.
- A Reddit thread (https://www.reddit.com/r/unrealengine/comments/1gkw047/working_on_a_level_scripting_tool_for_unreal/) describes a tool to do exactly this — moving scripting into a textual "level" representation.

- **Applicable to VMF?** Strongly relevant: the Source community has the same pain point (entity I/O is buried inside entity keyvalues). The UE5 trend toward "data-driven level scripting" mirrors what a new VMF DSL should do: lift entity I/O connections out of opaque strings into first-class data.

### 6.3 Godot — `.tscn` (Text Scene)

Per https://docs.godotengine.org/en/3.1/development/file_formats/tscn.html and https://dev.to/azure/godot-engine-tscn:

- TSCN is the **plain-text scene format**. It represents a single scene tree as a tab-indented block:
```
[gd_scene load_steps=2 format=2]

[ext_resource path="res://player.gd" type="Script" id=1]

[node name="Player" type="KinematicBody"]
script = ExtResource( 1 )

[node name="Mesh" type="MeshInstance" parent="."]
mesh = SubResource( 1 )
```

- **Strengths**: extremely compact (section-per-node, attribute-style key=value), comments preserved, VCS-friendly, easy to type by hand.
- **Weaknesses**: external resource references (`ExtResource`) can dangle; the bracket-syntax is custom (not standard INI or TOML).
- **Applicable to VMF?** **Yes, strongly.** TSCN's design — bracketed node headers with attribute-style key=value pairs on indented lines — is **directly portable** to a VMF DSL. A `.vmf-dsl` file with `[brush name="wall"]` sections would be much more LLM-friendly than KeyValues trees.

### 6.4 Doom — WAD / UDMF

Per https://wiki.srb2.org/wiki/UDMF, https://doomwiki.org/wiki/Linedef, https://bookdown.org/Introduction_to_the_Doom_Engine/:

- Original Doom maps are binary structures in WAD files: `vertices[]`, `linedefs[]`, `sectors[]`, `things[]`, `segs[]`, `subsectors[]`. Very compact, totally opaque to humans.
- **UDMF** (Universal Doom Map Format, https://wiki.srb2.org/wiki/UDMF, 2024) is the **plain-text successor**:
```
namespace = "ZDoom";

thing // player 1 start
{
    x = 64.0;
    y = 96.0;
    type = 1;
}

linedef
{
    v1 = 1;
    v2 = 2;
    sidefront = 0;
    blocking = true;
}
```

- **Strengths**: UDMF uses a simple `key = value;` block syntax — **trivial to parse, trivial for LLMs to generate**. Semicolons terminate statements (unambiguous). Comments with `//`.
- **Weaknesses**: Doom maps are 2D (sector-based, not brush-based) so the data model doesn't translate directly to VMF's 3D brushes. But the **syntactic style** is a great model.
- **Applicable to VMF?** Yes — UDMF's `blockname { key = value; ... }` is one of the cleanest map-DSL syntaxes in production. A new VMF DSL should seriously consider this exact style.

---

## 7. What Makes a Good DSL for LLMs?

This is the most important section for the new VMF DSL design. Findings are drawn from academic literature and engineering blog posts on LLM-driven DSL code generation.

### 7.1 The research literature

| Source | Key finding |
|---|---|
| **Martin Fowler, "DSLs Enable Reliable Use of LLMs"** (https://martinfowler.com/articles/dsls-enable-reliable-llms.html, Jul 2026) | "A DSL strips the variation away. Giving the model a few examples is enough to reliably generate the correct syntax." DSLs **harness** LLMs by reducing the surface area of possible outputs. |
| **Wang et al., "Grammar Prompting for Domain-Specific Language Generation"** (NeurIPS 2023, https://proceedings.neurips.cc/paper_files/paper/2023) | Augmenting the LLM prompt with the DSL's grammar (BNF) **substantially improves** generation accuracy on DSL tasks, including semantic parsing and code synthesis. |
| **Lamas et al., "DSL-Xpert 2.0"** (ScienceDirect, 2025, https://www.sciencedirect.com/science/article/pii/S0950584925002939) | LLMs can generate DSL code, validate grammar rules, and create documentation — but only when given **project-specific grammar definitions and usage samples**. |
| **"A Comparative Study of DSL Code Generation"** (arXiv, Jul 2024) | "LLMs struggle with custom function names in DSLs. This leads to higher hallucination rates and syntax errors." Custom identifiers are the #1 failure mode. |
| **"Where Do LLMs Fail When Generating Code"** (arXiv, Jun 2024) | Errors concentrate in **complex syntactic characteristics**: missing code blocks, incorrect bracket nesting, inconsistent indentation. |
| **"On the Effectiveness of LLMs in Domain-Specific Code Generation"** (ACM DL, Feb 2025) | LLMs exhibit **sub-par performance** on DSLs not represented in their training data. |
| **Microsoft DevBlogs, "AI Coding Agents and DSLs"** (Dec 2025, https://devblogs.microsoft.com/uncategorized/ai-coding-agents-and-dsls/) | "When a DSL has little or no presence in the model's training data, the model has: No reliable recall of the grammar." Solution: **few-shot examples + grammar in prompt**. |
| **Microsoft `dsl-copilot`** (https://github.com/microsoft/dsl-copilot) | A vetted workflow for enhancing LLM proficiency in custom DSLs: (1) grammar in prompt, (2) few-shot examples, (3) validation feedback loop. |
| **Text2DSL** (arXiv, Jun 2026, https://arxiv.org/abs/2606.22586) | Formalizes Text→DSL as a distinct task class. Benchmarks show structured prompting (chain-of-thought + grammar + examples) is essential. |
| **Langdev StackExchange, "What would an AI-targeted programming language look like?"** (Jun 2026, https://langdev.stackexchange.com/) | Community consensus: an AI-targeted language should have (a) minimal syntax, (b) no significant whitespace, (c) explicit delimiters, (d) regular grammar (LL/LR-parseable, no context-sensitivity), (e) no reserved keywords that collide with common identifiers. |
| **"Fixing Code Generation Errors for LLMs"** (arXiv, Sep 2024) | Top error: **inconsistent indentation** (Python-style). Curly-brace languages have fewer structural errors. |
| **Composo.ai, "An Ontology of LLM Failure Modes"** (Apr 2026) | Naming/symbol errors (wrong function names, wrong variable references) are the dominant failure class for DSLs. Mitigation: **constrained vocabulary** (a small fixed set of keywords). |

### 7.2 Token efficiency of structured formats

Empirical token-cost comparisons (per https://community.openai.com/t/markdown-is-15-more-token-efficient-than-json/ and https://www.improvingagents.com/which-nested-data-format-do-llms-understand-best/):

| Format | Relative token cost (vs JSON=100) | Notes |
|---|---|---|
| JSON | 100 | Strict, machine-oriented, no comments, verbose quotes/braces |
| TOML | ~90 | Section-based, good for flat config, awkward for deep trees |
| YAML | ~89 | Indentation-significant — LLMs struggle with deep nesting |
| Markdown | ~84 | Most token-efficient; LLMs have the most training exposure |
| CSV | varies | Excellent for tabular data; weak for nested |
| S-expressions | ~85 | Minimal syntax, minimal parser, regular grammar |
| TOON | ~70 | Compact, custom, designed specifically for LLM token reduction |

**Caveat** (per https://curiouslychase.com/yaml-vs-json-llm-token-efficiency/, Oct 2025): the "~30% YAML savings" claims often compare pretty-printed JSON against compact YAML. **Compact JSON ≈ compact YAML** in token cost. The real differentiator is **structure complexity**, not format choice.

### 7.3 Synthesis: rules for an LLM-friendly VMF DSL

Drawing on the literature, the failure-mode analyses, the format comparisons, and the practical examples from TSCN/UDMF/Quake-MAP:

**DO** in a new VMF DSL:

1. **Use brace-delimited blocks** (`{ ... }`), not significant indentation. LLMs fail on indentation-sensitive syntax far more often than on brace syntax (arXiv 2024).
2. **Use `key = value;` lines** with explicit semicolons (UDMF style) or `key "value"` lines (KeyValues style). Avoid positional fields — they cause off-by-one counting errors.
3. **Provide high-level primitives** for common cases: `box`, `ramp`, `cylinder`, `sphere` (compiled to brush planes). LLMs hallucinate raw plane-point triplets easily; primitives constrain the output space.
4. **Use named entities, not integer IDs.** Let `targetname` serve as the reference; let the compiler generate integer `id`s. This eliminates the "lost ID" failure mode.
5. **Default all optional fields**. A face with no texture info should default to a sensible `tools/toolsskip` or last-used material, not error out.
6. **Make entity I/O first-class syntax**, not a comma-separated string:
   - Instead of VMF's `"OnPressed" "door_01,Open,,0,-1"`
   - Use: `on Pressed -> door_01.Open(delay=0)`
7. **Keep the grammar regular** (LL/LR-parseable, no context-sensitivity). The Wang et al. NeurIPS paper shows grammar prompting only works if the grammar is in a standard form (EBNF/BNF) the LLM recognizes.
8. **Use few-shot examples in the system prompt** that exercise the full grammar (every primitive, every optional field, every entity-I/O pattern).
9. **Emit comments that survive the compile** — VMF strips them, but the DSL can preserve them as `// ...` lines that the DSL→VMF compiler maps to `_comment` keys (KeyValues does support comments, Hammer just doesn't preserve them — a DSL→VMF compiler can re-add them on each compile).
10. **Validate at parse time, not at compile time.** Surface errors like "brush must be convex", "plane 3 points are collinear", "targetname referenced but not defined" immediately so the LLM can fix them in a feedback loop.

**AVOID** in a new VMF DSL:

1. **Significant indentation** (Python/YAML style). High LLM failure rate per the indentation-vs-braces literature.
2. **Positional fields** (classic Quake MAP texture suffix `0 0 0 1 1`). Counting errors are a dominant failure mode.
3. **Implicit integer IDs that must be globally unique.** LLMs cannot reliably maintain a counter across a long generation.
4. **Three-point plane specification as the only option.** Require it for non-axis-aligned faces, but provide `box(min, max)`, `plane(normal, distance)`, and `polygon([...vertices])` primitives.
5. **Comma-separated entity-I/O strings** with implicit empty fields.
6. **Verbosity** — every key the LLM must emit is another chance to typo or omit. Prefer short canonical names (`mat` over `material` is debatable, but **pick one and stick with it**).
7. **Context-sensitive grammar** — keep it strictly regular.
8. **Reserved keywords that collide with common identifiers** (avoid using `class`, `default`, `material` as keywords if mappers might want to use them as targetnames).
9. **Mixing multiple syntax variants** (the Quake 1 vs Quake 2 vs Quake 3 vs Valve 220 problem).
10. **Binary or non-printable characters** — the DSL must be pure ASCII/UTF-8 text, fully diffable.

### 7.4 The "evidence aliases" / "TOON tables" frontier

Per https://mightybot.ai/best-structured-prompt-formats-for-llms-ranked/ (Jul 2026) and https://www.piotr-sikora.com/toon-vs-json-vs-yaml-vs-csv-for-llm-applications/ (Nov 2025): the frontier of LLM-friendly structured formats is moving toward **even more compact representations** like TOON (Token-Optimized Object Notation). For a VMF DSL that an LLM must generate **token-efficiently**, this suggests:

- The DSL should be **minimally tokenized** (favor single-character delimiters that tokenize as one BPE token over multi-char ones that don't).
- But it must remain **human-readable** (mappers will hand-edit DSL files) — so don't go full TOON.

A balanced choice: standard ASCII punctuation (`{ } [ ] ( ) , ; = "`) which all tokenize as single tokens in modern BPE tokenizers, plus short alphabetic keywords.

---

## 8. Summary Table

| Name | Target Engine | Syntax Style | Strengths | Weaknesses | Applicable to VMF? |
|---|---|---|---|---|---|
| **VMF (Valve Map Format)** | Source 1 (Hammer 4) | KeyValues tree (braces + `"key" "value"`) | Lossless Hammer round-trip; self-describing; hierarchical | Very verbose (~8 lines/face); required integer IDs; plane-point redundancy; comments stripped; entity I/O buried in comma-strings; no CSG primitives | This is the target — the DSL must compile *to* VMF |
| **Quake MAP (classic, 1996)** | Quake 1 / GoldSrc | Brace-delimited, line-per-face, positional fields | Compact (1 line/face); comments preserved; widely supported | Positional texture fields (counting errors); no displacements; winding-order ambiguity | Yes — borrow one-line face syntax, brace blocks, comments |
| **Quake 3 brushDef** | Quake 3 / id Tech 3 | Nested brace blocks with texture matrix | Parallel texture projection (expressive) | Verbose matrix; competes with classic format | Partially — borrow the texture-projection concept (already in VMF as uaxis/vaxis) |
| **Valve 220 MAP** | Quake/GoldSrc | Like Quake MAP but with `[u-axis] [v-axis]` per face | Explicit UV vectors (precise alignment) | More verbose than classic Quake | Yes — VMF already inherits this; a DSL can default to axis-aligned and only require uaxis/vaxis for advanced cases |
| **TrenchBroom .map** | Modern Quake-family engines | Quake MAP (multiple variants supported) | Cross-editor, cross-engine; reads/writes multiple brush formats | Format-compatibility pitfalls | Yes — TrenchBroom is the *modern* brush editor; studying its multi-format support informs VMF DSL defaults |
| **Radiant / GtkRadiant / NetRadiant** | Quake 3, Doom 3, etc. | Quake MAP variants | Toggleable brush formats | Same MAP format complexity | Yes — same lessons as TrenchBroom |
| **VMAP (Source 2)** | Source 2 (Hammer 5) | DMX (binary or text-KV3) | Modular assets (vmdl/vmat/vtex separate); typed data | Binary by default (not LLM-friendly); KV3 less LLM-familiar than JSON | Inspiration only — modular asset separation is a good design hint |
| **Unity .unity (YAML)** | Unity | YAML with `!u!CLASS_ID &ID` references | Typed, VCS-friendly, references via fileID | Verbose; opaque without Unity | Partially — YAML wire format is token-efficient; reference-by-name pattern translates |
| **Unreal .umap + Blueprints** | Unreal Engine 5 | Binary .umap + visual Blueprint scripting | Powerful scripting; visual | Binary opaque; blueprints are not text | Partially — trend toward "data-driven level scripting" mirrors what VMF DSL should do for entity I/O |
| **Godot .tscn** | Godot | INI-like bracketed sections, `key = value` per line | Very compact; human-writable; comments preserved; VCS-friendly | Custom bracket syntax; ExtResource refs can dangle | **Strongly yes** — section-per-node, attribute-style syntax directly portable to VMF DSL |
| **Doom WAD (binary)** | Doom / id Tech 1 | Binary `vertices[]`, `linedefs[]`, `sectors[]` | Ultra-compact | Binary, opaque, sector-based (2D, not brushes) | No — wrong data model |
| **UDMF (Universal Doom Map Format)** | Doom / ZDoom / SRB2 / id Tech family | Plain-text `key = value;` blocks | Trivial to parse; semicolon-terminated; comments; LLM-friendly | 2D sector model | **Strongly yes** — `blockname { key = value; }` is a model syntax for the new VMF DSL |
| **ValveVMF (Python lib)** | VMF parser/serializer | Python object tree | Object-level access to VMF tree | No DSL — you still write the verbose tree | Yes — a new VMF DSL should compile *to* VMF via ValveVMF (or equivalent) |
| **VMF Optimizer** | VMF (post-processing) | CLI tool | Demonstrates what's redundant in VMF | Not a format | Reference — tells the DSL what to drop (IDs, visgroups, camera data) |
| **S-expressions (Lisp)** | General | `(atom atom ...)` nested lists | Minimal syntax; regular grammar; minimal parser | Unfamiliar to most LLM training data; parentheses-counting errors | Worth considering for a *very* minimal DSL — but unfamiliarity hurts |
| **JSON / YAML / TOML** | General config | Standard serialization formats | LLMs have huge training exposure; parsers everywhere | JSON verbose; YAML indentation-significant; TOML weak for deep trees | Worth considering as the wire format — JSON or TOML is a reasonable choice |
| **TOON** | LLM-targeted | Custom compact token-optimized | Minimal token cost | Obscure; tooling immature | Aspirational reference — informs token-efficiency thinking |

---

## 9. Concrete Recommendations for the New VMF DSL

Synthesizing everything above, the new VMF DSL should:

1. **Be a strict superset of "the minimal subset of VMF that an LLM can reliably generate."** Don't try to round-trip arbitrary VMF files through the DSL — that's what ValveVMF is for. The DSL is a **write-side authoring format** that compiles down to VMF.
2. **Use a UDMF/TSCN-style syntax**: bracketed sections with `key = value;` lines and `{ }` block nesting.
3. **Provide brush primitives**: `box`, `wedge`, `ramp`, `cylinder`, `pyramid`, `prism`, plus `polyhedron(planes=[...])` for arbitrary cases.
4. **Default the texture** to `tools/toolsnodraw` or a project-wide default; require explicit material only when it matters.
5. **Reference entities by name, not by integer id**: `entity Player { ... }` then `on Pressed -> Door.Open`.
6. **Lift entity I/O to first-class syntax**: `output OnPressed -> target_name.InputName(parameter="...", delay=0, fire_count=-1)`.
7. **Generate VMF integer IDs, visgroups, cameras, and cordon blocks automatically** at compile time — these are pure editor bookkeeping that an LLM should never have to track.
8. **Validate aggressively at parse time** with helpful, line-numbered error messages.
9. **Ship with a few-shot prompt template** containing 5–10 worked examples exercising every primitive and entity-I/O pattern.
10. **Emit comments through to VMF as `_comment` keys** (KeyValues supports this — Hammer strips them, but VBSP preserves them, and round-tripping through ValveVMF preserves them).

### 9.1 Sketch of the proposed DSL syntax (illustrative, not final)

```
// A simple room with a door and a player spawn
map skyname="sky_day01_01" {

  brush "walls" {
    box  min=(-256 -256 0)   max=(256 256 192)  hollow=8  mat="BRICK/BRICKWALL031B"
  }

  brush "floor" {
    box  min=(-256 -256 -8)  max=(256 256 0)   mat="CONCRETE/CONCRETEFLOOR001A"
  }

  entity "door_01" classname="func_door" {
    speed=100
    lip=0
    brush { box min=(64 -8 0) max=(192 8 192) mat="WOOD/WOODDOOR001A" }
  }

  entity "btn_open" classname="func_button" {
    spawnflags=1024
    brush { box min=(200 -16 64) max=(216 -8 128) mat="TOOLS/TOOLSTRIGGER" }
    on Pressed -> door_01.Open(delay=0, fire_count=-1)
  }

  entity "Player" classname="info_player_start" {
    origin=(0 0 64)
    angles=(0 90 0)
  }
}
```

That compiles to a VMF file roughly **3–4× longer** in line count and **5–10× longer** in token count — every saving matters when an LLM is paying per token.

---

## 10. Gaps and Open Questions

- **No prior "VMF DSL" exists.** Searches for "Hammer map DSL", "Hammer DSL", "VMF generator Python" surfaced no prior art on a *purpose-built text DSL for VMF*. The closest things are ValveVMF (a parser, not a DSL) and a handful of procedural generators (the Reddit `r/proceduralgeneration` Half-Life generator post, the `map2vmf` converter). This means the project has a green field — no incumbent to displace, but also no prior lessons to inherit.
- **Grammar-prompting benchmarks on geometric DSLs are sparse.** The Text2DSL and DSL-Xpert papers focus on semantic-parsing / policy DSLs, not spatial ones. We will need to validate empirically that grammar prompting helps for VMF generation.
- **Constrained-decoding integration** (per the `lmql`, `outlines`, grammar-constrained-decoding literature) is a possible future direction — a CFG for the DSL could be enforced at decode time, eliminating syntactic errors entirely. This is out of scope for the DSL design itself but should be kept in mind.
- **Source 2 / VMAP migration** is not addressed — the DSL targets Source 1 / VMF only. A future Source 2 variant would need to target KV3/DMX.

---

## 11. Source Index (canonical URLs)

### VMF / Source 1
- https://developer.valvesoftware.com/wiki/VMF_(Valve_Map_Format)
- https://developer.valvesoftware.com/wiki/MAP_(file_format)
- https://developer.valvesoftware.com/wiki/VBSP
- https://developer.valvesoftware.com/wiki/Hammer_Carve_Command_Usage
- https://developer.valvesoftware.com/wiki/Hammer_Face_Edit_Dialog
- https://developer.valvesoftware.com/wiki/Displacement
- https://developer.valvesoftware.com/wiki/Authoring_a_Brush_Entity
- https://developer.valvesoftware.com/wiki/Authoring_a_Logical_Entity
- https://developer.valvesoftware.com/wiki/VMF_Optimizer
- https://developer.valvesoftware.com/wiki/Adding_Python_to_Source
- https://developer.valvesoftware.com/wiki/Slammin'_Source_Map_Tools
- https://valvedev.info/articles/what-goes-into-compiling-a-source-map/
- https://valvedev.info/articles/entity-interactions-in-sources-input-output-system/
- https://valvedev.info/articles/intro-to-source-mapping-navigating-hammer-and-making-a-basic-room/
- https://www.worldofleveldesign.com/categories/csgo-tutorials/csgo-clip-vs-playerclip.php
- https://justsolve.archiveteam.org/wiki/Valve_Map_Format
- https://fileinfo.com/extension/vmf
- https://www.solvusoft.com/file-extensions/file-vmf/
- https://github.com/crashfort/HammerPatch
- https://github.com/Dylancyclone/VMF2OBJ
- https://github.com/Metastruct/map-compiling-toolkit
- https://gamebanana.com/tuts/19763

### Source 2 / VMAP
- https://developer.valvesoftware.com/wiki/VMAP
- https://www.source2.wiki/File_Formats
- https://tf2maps.net/threads/how-to-start-a-project-using-source-2s-hammer.27160/

### Quake MAP family
- https://quakewiki.org/wiki/Quake_Map_Format
- https://www.gamers.org/pub/Quake/level_editing/fileform.html
- https://book.leveldesignbook.com/level-design/map-formats/map
- https://book.leveldesignbook.com/level-design/editors/trenchbroom
- https://trenchbroom.github.io/manual/
- https://github.com/TrenchBroom/TrenchBroom/issues/2425
- https://developer.valvesoftware.com/wiki/NetRadiant-Custom
- https://icculus.org/gtkradiant/documentation/q3radiant_manual/ch02/pg2_1.htm
- https://spawnhost.wordpress.com/articles/quake-1-radiant-tutorial/
- https://www.slipseer.com/threads/bals-quake-mapping-tips-tricks.2831/
- https://quark.sourceforge.io/
- https://bugs.thedarkmod.com/view.php?id=5711
- https://dev.to/azure/quake-engine-maps-in-threejs

### Python VMF ecosystem
- https://github.com/pySourceSDK/ValveVMF
- https://pypi.org/project/valvevmf/
- https://tf2maps.net/threads/pysourcesdk-source-engine-resources-for-python.27160/
- https://github.com/lasa01/plumber_core
- https://github.com/LaVashikk/vmf-forge
- https://github.com/Ammarillo/map2vmf
- https://godotengine.org/asset-library/asset/VMFLib

### Other engines
- https://docs.unity3d.com/Manual/ScriptingSection.html (Unity scripting)
- https://dev.epicgames.com/documentation/unreal-engine/introduction-to-blueprints-visual-scripting-in-unreal-engine/
- https://ukustra.medium.com/please-stop-using-level-blueprints-now-691246c3ad41
- https://www.reddit.com/r/unrealengine/comments/1gkw047/working_on_a_level_scripting_tool_for_unreal/
- https://docs.godotengine.org/en/3.1/development/file_formats/tscn.html
- https://dev.to/azure/godot-engine-tscn
- https://wiki.srb2.org/wiki/UDMF
- https://doomwiki.org/wiki/Linedef
- https://bookdown.org/Introduction_to_the_Doom_Engine/persistent-data-formats.html
- https://edge.sourceforge.net/doomref/

### LLM/DSL research
- https://martinfowler.com/articles/dsls-enable-reliable-llms.html (Jul 2026)
- https://proceedings.neurips.cc/paper_files/paper/2023 (Grammar Prompting — Wang et al.)
- https://www.sciencedirect.com/science/article/pii/S0950584925002939 (DSL-Xpert 2.0)
- https://dl.acm.org/doi/full/10.1145/3697012 (Effectiveness of LLMs in DSL code gen)
- https://arxiv.org/abs/2606.22586 (Text2DSL)
- https://arxiv.org/abs/2406.11283 (Where Do LLMs Fail When Generating Code)
- https://arxiv.org/abs/2409.00834 (Fixing Code Generation Errors for LLMs)
- https://devblogs.microsoft.com/uncategorized/ai-coding-agents-and-dsls/ (Dec 2025)
- https://github.com/microsoft/dsl-copilot
- https://github.com/Saibo-creator/Awesome-LLM-Constrained-Decoding
- https://github.com/eth-sri/lmql
- https://langdev.stackexchange.com/questions/4836/what-would-an-ai-targeted-programming-language-look-like (Jun 2026)
- https://langdev.stackexchange.com/questions/1099/studies-on-learnability-of-braces-vs-indentation-for-code-blocks
- https://www.composo.ai/blog/an-ontology-of-llm-failure-modes (Apr 2026)
- https://community.openai.com/t/markdown-is-15-more-token-efficient-than-json/488425
- https://www.improvingagents.com/which-nested-data-format-do-llms-understand-best/
- https://curiouslychase.com/yaml-vs-json-for-llm-token-efficiency/
- https://www.augmentcode.com/blog/baml-vs-poml-vs-yaml-vs-json-for-llm-prompts
- https://www.piotr-sikora.com/toon-vs-json-vs-yaml-vs-csv-for-llm-applications/
- https://mightybot.ai/best-structured-prompt-formats-for-llms-ranked/
- https://en.wikipedia.org/wiki/S-expression
- https://uwplse.org/2025/12/09/S-expressions.html

### Brush geometry math
- https://www.sciencedirect.com/science/article/pii/S0925772122001431 (polyhedron/plane intersection)
- https://docs.scipy.org/doc/scipy/reference/generated/scipy.spatial.HalfspaceIntersection.html
- https://juliapolyhedra.github.io/Polyhedra.jl/stable/representation/

---

*End of report.*
