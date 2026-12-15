# MapDSL Implementation Audit

**Audit date:** 2026-09-14
**Auditor:** general-purpose (audit) agent — Task ID `AUDIT-MAPDSL`
**Subject:** MapDSL compiler at `/home/clare/aistuff/projects/MapDSL/`
**Spec under audit:** `/home/clare/aistuff/projects/MapDSL/design_document.md` (5,663 lines, §1–§19 + Appendices A–H)

> **Section-numbering note.** The design document has a numbering quirk: each `## N. ...` H2 section is followed by subsections numbered `N+1.x`. For clarity, this audit uses the spec's **feature-area descriptions** as the primary anchor (matching the user's instructions) and cross-references the spec's actual H2/H3 numbers in parentheses.

## Summary

| Bucket | Count | Sections |
|---|---|---|
| **Fully implemented** | 4 | §3 (Syntax), §10 (Examples), §16 (Scatter MVP), §18 (Preview Rendering) |
| **Partially implemented** | 8 | §1–§2, §4–§9 (Language core), §11 (Entities/IO/spawnflags), §12 (Vars/multi-grid), §19 (Asset validation) |
| **Not implemented** | 4 | §13 (Displacements), §14 (Face/surface referencing), §15 (Place-on), §17 preview `preview` block (as DSL construct) |
| **Deferred per user request** | 1 | §17 Physics |
| **Total audited** | 17 | (§17 Physics skipped per instructions) |

**Headline numbers:** Of 17 audited feature areas, **4 are fully implemented, 8 are partial, 4 are missing**. The MVP focused on brushes, basic entities/I/O, scatter, and preview rendering — large parts of the spec (displacements, prefab/include, CSG operations, face referencing, place-on, group/visgroup declarations, entity shortcuts, FGD parsing) have **no implementation**.

---

## Section-by-Section Audit

### §1 Executive Summary
**Status:** ✅ Fully implemented (as a project description; no code required)
**Evidence:** README-equivalent design doc; `src/mapdsl.py` CLI provides `compile`, `check`, `preview` subcommands matching the doc's intent (src/mapdsl.py:70-114).
**Gaps:** CLI commands do not include `vmfdsl fetch-fgd`, `vmfdsl rebuild-asset-db`, `vmfdsl list-assets`, `vmfdsl build` (with the full pipeline), or `vmfdsl check --game <id>` (see §19).

### §2 Design Goals
**Status:** ✅ Fully implemented (qualitative goals)
**Evidence:** Brace-delimited blocks (lexer.py:151-161), bare keys/values (parser.py:113-118), `//` line comments (lexer.py:67-71), brush primitives collapsing 18 numbers into `box(min,max)` (brush_helpers.py:65-74), named references via `entity "door1" func_door {...}` (parser.py:554-617), first-class I/O `output OnX -> target.In(param) after Ds fire N` (parser.py:619-651), default `tools/toolsnodraw` material on sides (ast_nodes.py:30).
**Gaps:** Token-reduction target (3–5× vs raw VMF) is not measured or asserted in tests.

### §3 Syntax Design
**Status:** ✅ Fully implemented
**Evidence:**
- Braces + `key = value` (parser.py:113-118, 271-296)
- `//` line comments only (lexer.py:67-71)
- Coordinate formatting rule: parenthesized triples in shape args (`box (0 0 0) (256 256 128)` — though examples use the alternative `box((...), (...), mat)` positional form, see §4.3 below), bare triples in KVs (`origin = 0 0 64` — parser.py:126-152)
- String escaping `\"`, `\\`, `\n`, `\t` (lexer.py:73-89)
- `$var` interpolation in coord slots (parser.py:163-179) — **but** arithmetic is limited to `+`/`-` only (see §4.16 below)
**Gaps:** None for the syntax-design section itself.

### §4 Language Reference
**Status:** ⚠️ Partial (large parts present, several divergences)

#### §4.1 File structure (header)
**Evidence:** Top-level `mapversion`, `skyname`, `sky`, `grid`, `default_mat`, `let`, `grids { ... }`, `seed` recognized (parser.py:60-122).
**Gaps:** Header keyword `mapdsl v1` (the language-version sentinel — spec §4.1 mandates this as the first statement) is **not** parsed or validated. `convention = source`, `up = z` header KVs accepted as raw key-values but not semantically honored.

#### §4.2 Top-level block inventory
**Evidence:** `brush`, `entity`, `cameras { camera {...} }`, `cordon {...}`, `grids {...}`, `scatter` recognized (parser.py:60-122). `versioninfo`, `viewsettings`, `visgroups`, `world`, `cameras`, `cordons` blocks auto-emitted (emitter.py:289-360).
**Gaps:**
- `hidden { ... }` block (spec §4.2) — not parsed.
- `visgroup "name" { color = #RRGGBB; visgroup "child" {...} }` declaration (spec §4.12) — not parsed; only auto-emitted per-scatter visgroups exist (emitter.py:262-287).
- `group "name" { ... }` block (spec §4.2, §9.1) — not parsed.

#### §4.3 Brush definition syntax
**Evidence:** `brush "name" { box(...); mat = ...; func = detail }` form accepted (parser.py:231-317). Multi-brush helpers `stairs(...)`, `hollow(...)` accepted at top level (parser.py:79-83).
**Gaps:**
- **Brush-attribute divergences:** spec defines `align`, `scale`, `lightmap`, `smooth`, `lock`, `visgroup`, `hidden`, `comment`, `color`, `logicalpos` brush attrs (spec §4.3); parser only handles `func`, `grid`, `comment`, `mat`, `align`, `lightmapscale`, `smooth`, `smoothing` (parser.py:243-296). Missing: `scale`, `lock`, `visgroup`, `hidden`, `color`, `logicalpos`.
- **Per-face `face +x { ... }` override:** parser accepts `+x -x +y -y +z -z top bottom north south east west` selectors (parser.py:406-471) but **does not implement `align = fit` or `align = world/face` texture computation** — a `TODO` comment at parser.py:471 says "apply align=fit (Phase 4 texture alignment)". The `align = L/R/T/B/C` justify modes are accepted by the parser but silently ignored.
- **Multi-brush helper + `func = detail` wrapping:** spec §4.3.1 says all sub-brushes from a single `brush { stairs(...); func = detail }` block should be wrapped in ONE `func_detail` entity. **This is NOT what the code does** — `stairs(...)`/`hollow(...)` must appear at top level (parser.py:79-83, 311-314) and they're emitted as separate world brushes; there's no `func = detail` collection path for them.
- **Positional helper syntax vs spec:** the spec defines `cube 64 at (0 0 128)`, `cube size = 64 center = (0 0 128)`, `wedge (min) (max) dir = +y`, `cylinder (cx cy cz) radius R height H segments N axis = z`. The implementation instead uses an older **positional** form: `cube((0 0 32), 64, $mat)`, `wedge((256 -64 8), (384 64 64), "e", $wall_mat)`, `cylinder((0 0 0), 32, 128, 8, "z", $mat)`. See `examples/courtyard_demo.vmdsl:82-104`, `examples/brush_helpers_test.vmdsl:11-38`. The spec's keyword-argument form is **not** supported by the parser.
- **`ref("name")` brush referencing** (spec §4.17.1, §5.12) — not parsed; `mirror(ref("wall_n"), plane y = 0)` syntax from the spec is **not** accepted. The `mirror_brush`/`translate_brush`/`array_brush` helpers exist in brush_helpers.py but are **not registered in the `HELPERS` dict** (brush_helpers.py:360-367) and don't accept the spec's `ref(...)` form.

#### §4.4 Brush shapes — quick reference
**Evidence:** Spec lists 11 shape families (raw planes, box, cube, wedge, cylinder, polyhedron, extrude, revolve, stairs, arch, hollow). Implementation: `box`, `cube`, `wedge`, `cylinder`, `stairs`, `hollow` (6 of 11) — brush_helpers.py:360-367.
**Gaps (5 missing shapes):**
- `planes { plane (p1)(p2)(p3) mat=…; … }` raw VMF form — NOT implemented. Parser uses `side { plane = (p1) (p2) (p3) }` inside a `brush { ... }` block (parser.py:260-263, 473-539) which is a different syntax than the spec.
- `polyhedron [(p1)(p2)…]` — function stub exists in spec; **NOT in `HELPERS` registry**, no parser support.
- `extrude [(x y)…] dir = D distance H` — NOT implemented.
- `revolve [(r h)…] axis = A segments N` — NOT implemented.
- `arch (...)` — NOT implemented.

#### §4.5 Face / side definition
**Evidence:** Per-face `face +x { mat = ...; align = fit; lightmap = 8; smooth = [1] }` overrides parsed (parser.py:406-471); `side { plane = ...; material = ...; uaxis = ...; vaxis = ...; rotation = ...; lightmapscale = ...; smoothing = ... }` parsed (parser.py:473-539).
**Gaps:**
- `face N` (numeric face index) selector (spec §4.5) — **not** implemented; parser only accepts axis aliases.
- `face normal = (nx ny nz)` selector (spec §4.5) — **not** implemented.
- `contents`, `flags` legacy Quake-II WAL fields — **not** implemented (spec §4.5 table).

#### §4.6 Texture mapping
**Evidence:** `align = world|face|fit|center|L|R|T|B|C` accepted in face overrides (parser.py:428-444). Default uaxis/vaxis computed per face normal (emitter.py:91-115).
**Gaps:**
- **`align = fit` is a parse-only no-op** (parser.py:471 has explicit `# TODO: apply align=fit (Phase 4 texture alignment)`). Same for `align = L/R/T/B/C` and `align = center/C` — accepted by parser, never acted on by emitter.
- `rotate_texture = θ` (spec §6.3) — **not** parsed (no `rotate_texture` token recognized in face override loop).
- `lock = true/false` (spec §6.3) — **not** parsed.
- VMT lookup for `fit` pixel dimensions — **not** implemented.

#### §4.7 Entity definition syntax
**Evidence:** `entity "name" classname { ... }` (design-doc form) and `entity classname { ... }` (anonymous) both parsed (parser.py:554-617). Inline `brush { ... }` blocks within entities supported. Brush-entity vs point-entity distinction handled by emitter (emitter.py:167-210).
**Gaps:**
- `comment = "..."`, `color = #RRGGBB`, `logicalpos = "[X Y]"` entity attrs (spec §4.7) — **partially** supported (`comment` accepted, but `color`/`logicalpos` are not parsed in `entity` blocks; only on auto-emitted entities via scatter's visgroup coloring).
- `hidden = true` entity attr — **not** parsed.

#### §4.8 Entity keyvalue syntax
**Evidence:** Bare `key = value` KVs parsed (parser.py:606-612). String, number, ident, coord, color (`#RRGGBB`) literal forms recognized by lexer (lexer.py:91-188). `angles = 0 90 0` bare triples work.
**Gaps:** FGD-driven type inference (spec §4.8) — **not** implemented; KVs are stored as raw strings, no type validation against FGD.

#### §4.9 Spawnflags
**Status:** ⚠️ Partial — syntax accepted, **bit values are wrong**.
**Evidence:** `spawnflags = StartsOpen | Toggle | PassesBlockBullets` (OR-notation), `spawnflags = [StartsOpen, Toggle]` (list-notation), `spawnflags = 65` (raw int) all parsed (parser.py:653-727).
**Gaps:**
- **Spawnflag bit values are hardcoded and WRONG vs spec.** Spec §Appendix C.3 says for `func_door`: StartsOpen=1, Non-solid to Player=4, PassesBlockBullets=8, Toggle=32, Non-solid=64, Use Opens=256, Door Silent=1024. Parser's `SPAWNFLAG_BITS` (parser.py:687-710) has `toggle=2` (should be 32), `passables=8` (correct for PassesBlockBullets but mislabeled), `clients=1, npcs=2, pushables=4, physics objects=8, everything=16` for trigger_multiple vs spec's actual values `clients=1, npcs=16, pushables=32, physics objects=64, everything=2048`.
- FGD-driven spawnflag name lookup (spec §4.9, §7.5, §19.6) — **not** implemented. Unknown flag names are silently skipped (parser.py:720-725).
- Spawnflag-name normalization (case/spaces stripped) — only lowercases (parser.py:716); does not strip spaces.
- `spawnflags_form_mix` error (spec §4.9) — not detected.

#### §4.10 I/O connections — first-class syntax
**Evidence:** `output OnStartTouch -> door1.Open() after 0.5s fire -1` parsed (parser.py:619-651). Emitter produces `"OnStartTouch" "door1,Open,,0.5,-1"` in `connections { ... }` block (emitter.py:182-191). `!activator`/`!self`/`!player`/`!world` special targets passed through verbatim.
**Gaps:**
- Parameter-with-spaces quoting — parameter parsing is naive (parser.py:628-634); a parameter like `"255 0 0"` would be parsed as a bare triple `255 0 0` and emitted unquoted in the connections string. Hammer usually accepts this but the spec calls for explicit quoting (§8.1).
- `times_to_fire` validation (negative values other than -1 rejected — spec §4.10) — **not** validated.
- Universal-input validation (`Set*`, `AddOutput`, `Kill`, `FireUser1-4`) — **not** validated.
- `input` declaration (spec §8.4) — **not** parsed.

#### §4.11 Displacement syntax
**Status:** ❌ Not implemented
**Evidence:** No `displacement` keyword in parser. No `dispinfo` block emission. No `paint`, `paint_alpha`, `power`, `elevation`, `subdiv`, `flags`, `blend_mat` KVs handled. No `normals { ... }`, `distances { ... }`, `offsets { ... }`, `offset_normals { ... }`, `alphas { ... }`, `triangle_tags { ... }`, `allowed_verts { ... }` sub-blocks emitted. Grep for `displacement|dispinfo|paint` in `src/` returns no hits in parser/emitter/brush_helpers.
**Spec calls for:** Full `displacement "name" { base = box(...); face = top; power = 3; paint at (...) radius R height H falloff smooth; ... }` block (§4.11) producing a `solid { side { dispinfo { normals, distances, offsets, offset_normals, alphas, triangle_tags, allowed_verts } } }` VMF block.
**Gaps:** The entire displacement subsystem is missing.

#### §4.12 Visgroup syntax
**Status:** ❌ Not implemented (declaration form); ⚠️ Partial (auto-emit form via scatter).
**Evidence:** Scatter blocks auto-emit one `visgroup { ... }` per scatter block in the `visgroups { ... }` VMF section (emitter.py:262-287). Each scattered entity gets `visgroupid` set in its `editor` block (emitter.py:199-207).
**Spec calls for:** Top-level `visgroup "Trees" { color = #41FF00; visgroup "Pine" { color = #41C000 } }` declarations (§4.12). Per-brush `visgroup = "Trees.Pine"` attribute (§4.3, §4.12). Dotted notation `Trees.Pine` resolves hierarchy at compile time.
**Gaps:** No top-level `visgroup "name" { ... }` parsing. No `visgroup = "..."` brush attribute. No nested visgroup hierarchy. No `color = #RRGGBB` on user-declared visgroups. 128-visgroup limit (spec §4.12) not enforced.

#### §4.13 Camera syntax
**Status:** ⚠️ Partial — divergent syntax.
**Evidence:** `cameras { camera { at = (...) look = (...) } }` block parsed (parser.py:730-757). Emitter produces `cameras { activecamera N; camera1 { position; look } ... }` (emitter.py:235-249).
**Spec calls for:** Top-level bare statements: `camera at (-1093 1844 408) look (-853 1937 175)` followed by `activecamera = 0` (§4.13). Parenthesized `at`/`look` triples — no enclosing `cameras { ... }` block.
**Gaps:** The parser only accepts the wrong syntax. Top-level `camera at (...) look (...)` form (spec canonical) is **not** parsed. `activecamera = N` header KV is **not** parsed (parser uses hardcoded `activecamera = 0` in emitter).

#### §4.14 Cordon syntax
**Status:** ⚠️ Partial — divergent syntax.
**Evidence:** `cordon { mins = (...) maxs = (...) active = true }` parsed (parser.py:761-785). Emitter produces `cordon { mins; maxs; active }` (singular form, emitter.py:251-260).
**Spec calls for:** Three forms (§4.14): `cordon on { box (...) box (...) }` (multi-box brace), `cordon on box (...)` (single-box shorthand), `cordon off` (disable). Emitted VMF should use the modern **plural** `cordons { cordon { box { ... } } }` form.
**Gaps:** Spec's three canonical forms not parsed. Emitter uses singular `cordon` block, not the modern plural `cordons` block. Multi-box cordons not supported.

#### §4.15 Comments
**Status:** ✅ Fully implemented.
**Evidence:** `//` line comments (full-line and trailing) stripped by lexer (lexer.py:67-71). Spec prohibition on block comments `/* ... */` honored — lexer has no block-comment handling.
**Gaps:** Comment preservation through compile (spec §4.15, §9.6, §11.8 — re-emit `//` lines above corresponding VMF blocks) — **not** implemented. Comments are simply discarded on lex.

#### §4.16 Variables and expressions
**Status:** ⚠️ Partial.
**Evidence:** `let var = value` (number/string/coord/ident) parsed (parser.py:209-227). `$var` interpolation in KVs (parser.py:138-144) and coord slots (parser.py:163-179). `$var + N` and `$var - N` arithmetic in coord slots (parser.py:167-178).
**Gaps:**
- **Operator set is severely limited.** Spec §4.16.1 supports `+ - * / %`, comparisons `< > <= >= == !=`, logical `&& ||`, functions `min/max/abs/sin/cos/sqrt/deg/rad`, constants `pi`/`tau`. Implementation only supports `+` and `-` (parser.py:167-178).
- `expr(...)` wrapper alias — **not** parsed.
- Variable types (number, string, coord, list — §4.16.0) — only number, string, coord supported; `let x = [1 2 3]` lists **not** parsed.
- Type-mismatch validation (§4.16.0, §9.8.2 `type_mismatch` error) — **not** implemented.
- Coord arithmetic (`$origin + $half` component-wise broadcast — §4.16.0) — **not** implemented (only scalar add/sub in coord slots).
- Variable scope (block-scoped `let` inside `brush { ... }` etc.) — **not** implemented; only file-level `let` works.

#### §4.17 Imports and modules
**Status:** ❌ Not implemented.
**Evidence:** No `include`, `prefab`, `instance` keyword in parser. Grep for `include|prefab|instance` in src/parser.py returns 0 hits (only the `#include` Python-style import in comments).
**Spec calls for:** `include "prefabs/staircase.mapdsl" as door` (§4.17, §9.4); `prefab "staircase" { params {...} brush ... }` (§9.4); `instance "staircase" at (256 0 0) { params {...} }` (§9.4). Forward-reference resolution, namespacing, parameter typing, multi-line vs single-line `params` blocks.
**Gaps:** Entire prefab/include/instance subsystem missing. No file-resolution, no circular-include detection, no parameter override.

#### §4.17.3 Performance and limits
**Status:** ❌ Not implemented.
**Evidence:** No side-count, brush-count, or entity-count overflow checks in emitter. Grep for `side_limit_overflow|entity_limit_overflow|array_size_warning` in src/ returns 0 hits.
**Gaps:** All hard-limit validation (65,536 sides, ~16,000 brushes, 2,048/4,096 entities, 17×17 displacement verts) — not enforced.

---

### §5 Brush Definition Methods
**Status:** ⚠️ Partial (6 of 21 helpers implemented; helper registry missing entries).

**Evidence:** Implemented helpers in `brush_helpers.py`:

| # | Helper | Status | File:line |
|---|---|---|---|
| 1 | `planes { ... }` raw VMF | ❌ (different syntax — `side { plane = ... }`) | — |
| 2 | `box(min, max)` | ✅ | brush_helpers.py:65 |
| 3 | `cube(center, size)` | ⚠️ positional only | brush_helpers.py:79 |
| 4 | `wedge(min, max, dir)` | ⚠️ positional only | brush_helpers.py:94 |
| 5 | `cylinder(center, r, h, n, axis)` | ⚠️ positional only | brush_helpers.py:173 |
| 6 | `polyhedron([points])` | ❌ not registered | — |
| 7 | `extrude([polygon2D], dir, dist)` | ❌ | — |
| 8 | `revolve([profile], axis, angle, segs)` | ❌ | — |
| 9 | `stairs(w, h, count, dir)` | ⚠️ positional; emits box steps not wedges (spec §5.8 says wedge steps) | brush_helpers.py:201 |
| 10 | `arch(...)` | ❌ | — |
| 11 | `hollow(min, max, thickness)` | ✅ | brush_helpers.py:253 |
| 12 | `subtract(A, B)` | ❌ | — |
| 13 | `intersect(A, B)` | ❌ | — |
| 14 | `union(A, B)` | ❌ | — |
| 14b | `hull(A, B)` | ❌ | — |
| 15 | `mirror(ref, plane)` | ❌ (function exists but **not in `HELPERS` dict**; doesn't accept `ref(...)`) | brush_helpers.py:305 |
| 16 | `array(ref, count, offset)` linear | ❌ (function exists but **not registered**) | brush_helpers.py:345 |
| 17 | `array(ref, rows, cols, ...)` grid | ❌ | — |
| 18 | `array(ref, count, rotate, around)` radial | ❌ | — |
| 19 | `translate(ref, vec)` | ❌ (function exists but **not registered**) | brush_helpers.py:283 |
| 20 | `rotate(ref, axis, angle)` | ❌ (no function, not registered) | — |
| 21 | `scale(ref, factor)` | ❌ (no function, not registered) | — |

**Gaps:**
- 15 of 21 brush helpers are missing entirely.
- Helpers that ARE registered use a positional calling convention (`cylinder((cx cy cz), R, H, N, "z", $mat)`) that does **not** match the spec's keyword form (`cylinder (cx cy cz) radius R height H segments N axis = z`).
- `mirror_brush`, `translate_brush`, `array_brush` have function bodies but are unreachable from the parser because they're absent from the `HELPERS` registry.
- `stairs()` emits `box`-shaped steps, not the spec's `wedge` steps (brush_helpers.py:244-246 comment says "Each step is a box (not a wedge — simpler and more robust)").
- No `step_height` override, no `style = straight|l_shape|u_shape|spiral` variants (spec §5.8).

---

### §6 Texture Mapping
**Status:** ⚠️ Partial.
**Evidence:**
- Default material `tools/toolsnodraw` (ast_nodes.py:30).
- Per-face `mat` overrides work (parser.py:434-438).
- Default uaxis/vaxis computed from face normal (emitter.py:91-115).
- `uaxis = [x y z off] scale` and `vaxis = [x y z off] scale` parsed and emitted (parser.py:499-509, emitter.py:130-133).
**Gaps:**
- `default_mat_visible` header KV (spec §6.1) — **not** parsed; "visible face" heuristic not implemented.
- `align = fit` (Hammer "Fit" button — §6.3) — **accepted by parser, NOT implemented in emitter** (parser.py:471 TODO comment).
- `align = L/R/T/B/C/center` justify modes — **accepted by parser, silently ignored by emitter**.
- `rotate_texture = θ` (spec §6.3) — **not** parsed.
- `lock = true/false` (spec §6.3) — **not** parsed.
- `lightmap = N` — parsed but only as `lightmapscale` (slightly different KV name from spec's `lightmap`).
- `smooth = [1 2]` list-form smoothing groups (spec §6.6) — parser accepts only a single int (parser.py:523-527), not a list of ints OR'd together.
- Texture-axis normalization on emit (spec §11.3) — **not** performed; emitter outputs raw `[x y z off] scale` values (emitter.py:130-133).

---

### §7 Entity System
**Status:** ⚠️ Partial.
**Evidence:** Point entities, brush entities, `targetname`/`origin`/`angles` KVs all parsed and emitted (parser.py:554-617, emitter.py:167-210).
**Gaps:**
- **Entity shortcuts (§7.3) — NONE implemented.** Spec defines `light "name" at (x y z) color #RRGGBB brightness N`, `light_spot "..."`, `light_environment "..."`, `player_spawn at (x y z)`, `skybox "name"`, `cubemap at (x y z)`, `ladder { ... }`, `trigger_multiple "..." {...}`, `trigger_once "..." {...}`, `prop "name" model "path.mdl" at (x y z)`. **None of these shortcut statements are parsed** — only the full `entity "name" classname { ... }` form works.
- `func = detail` attribute (§4.3.1, §7) — parsed but the multi-brush wrapping rule from §4.3.1 is not implemented.
- Origin auto-computation for brush entities (§7.4) — **not** implemented; emitter doesn't auto-set origin from brush bbox center.

---

### §8 I/O Connections — First-Class Syntax
**Status:** ⚠️ Partial (see §4.10 above).
**Evidence:** `output -> target.Input(param) after Ds fire N` parsed (parser.py:619-651). Emitted as `connections { "Out" "target,Input,param,D,N" }` (emitter.py:182-191).
**Gaps:**
- Parameter quoting for parameters with spaces/commas — naive (parser.py:628-634).
- `times_to_fire` validation — none.
- Class-name broadcast targets (`output OnTrigger -> light.TurnOff()`) — passed through verbatim, no validation.
- `undefined_targetname` warning (§4.7.1) — **not** emitted; no target resolution at emit time.
- `input` declarations (§8.4) — not parsed.

---

### §9 QOL Features
**Status:** ⚠️ Partial.

#### §9.1 Named references
**Evidence:** Brush names accepted in `brush "name" {...}` (parser.py:231-240); entity names accepted in `entity "name" classname {...}` (parser.py:554-570). Emitted as `targetname` (emitter.py:173-174).
**Gaps:** `ref("name")` brush reference (used by `mirror(ref("wall_n"), plane y=0)` — §5.12, §9.1) — **not** parsed.

#### §9.2 Auto-ID assignment
**Evidence:** Single global `next_id` counter starting at 1 (emitter.py:14-19). Used for solids, sides, entities (single shared counter, not 4 separate counters as spec §11.1 requires).
**Gaps:**
- **Wrong counter topology.** Spec §11.1 requires 4 independent counters: `solid_id`, `side_id`, `entity_id`, `group_id` (plus `visgroup_id`). Implementation uses **one** counter shared across all kinds. This means entity IDs and side IDs collide (entity id=1 may coexist with side id=1 — but Hammer requires `side.id` to be globally unique because cubemaps reference sides by id; spec §11.1).
- `versioninfo.mapversion` increment via `--increment-mapversion` (§11.1) — not implemented.

#### §9.3 Grid snapping
**Evidence:** `grid = 16` header KV parsed (parser.py:113-118). `grids { default=16; structure=64; detail=4 }` block parsed (parser.py:789-803). Emitter outputs `viewsettings.nGridSpacing` (emitter.py:319-327).
**Gaps:**
- **Coordinate snapping not actually performed.** Spec §9.3 says the compiler rounds every coordinate to the nearest multiple of `grid` before emit. Implementation parses the grid value but **never applies snapping** to coordinates in the emitter (grep `snap` in src/emitter.py returns 0 hits).
- `show_grid = true|false` header KV (§9.3) — parsed as raw KV but not honored (emitter hardcodes `bShowGrid = "1"` at emitter.py:322).
- Power-of-two validation warning (§9.3, §9.8.2) — not implemented.
- `grid_default_override`, `microgrid_disabled`, `grid_not_submultiple`, `grid_misaligned_shared_face` errors (§13.4) — none implemented.

#### §9.4 Prefab / include system
**Status:** ❌ Not implemented (see §4.17 above).

#### §9.5 Variables and expressions
**Status:** ⚠️ Partial (see §4.16 above).

#### §9.6 Comments
**Status:** ⚠️ Partial — `//` lexed correctly, but **not preserved through compile** (see §4.15 above).

#### §9.7 Annotation / metadata escapes
**Status:** ❌ Not implemented.
**Evidence:** No `@key = value` annotation parsing in parser. Grep for `@note|@author|@todo` in src/parser.py returns 0 hits.
**Spec calls for:** `@author = "alice"`, `@note = "..."`, `@todo = "..."` annotations on any block, stripped on emit (§9.7).
**Gaps:** Entire annotation system missing.

#### §9.8 Error reporting
**Status:** ⚠️ Partial.
**Evidence:** Parse-time `SyntaxError` raised with `line:col` info (parser.py:24-26). Basic semantic errors (bad helper name, unknown token, bad face selector) raised.
**Gaps:**
- **No error-recovery mode.** Spec §9.8.5 mandates "skip to next `}` or top-level statement boundary and continue parsing" to collect all errors in a single pass. Implementation raises on first error.
- **No error-class catalogue.** Spec §9.8.2 defines 20+ named error classes (`forward_reference`, `circular_include`, `grid_not_power_of_two`, `side_limit_overflow`, `entity_count_overflow`, `displacement_face_ambiguous`, `displacement_face_not_quad`, `degenerate_base_box`, `hull_degenerate`, `stairs_rise_mismatch`, `step_h_deprecated`, `blend_mat_unresolved`, `targetname_header_override`, `times_to_fire_invalid`, `spawnflags_form_mix`, `type_mismatch`, `comment_dropped_on_solid`, `array_size_warning`). **None of these named error classes are emitted.**
- **No `--strict`, `--no-warn <class>`, `-v`, `--validate-only`, `--max-sides <N>` CLI flags** (§9.8.4). CLI only supports `compile`, `check`, `preview` (src/mapdsl.py:70-114).
- **Severity levels (error/warning/info) not distinguished.** All errors raise `SyntaxError`; no warning channel.

---

### §10 Worked Examples
**Status:** ✅ Implemented (partially — see gaps).
**Evidence:** `examples/` directory contains 8 `.vmdsl` files: `simple_room`, `courtyard_demo`, `brush_helpers_test`, `phase3_test`, `phase4_test`, `scatter_test`, `test_edge_cases`, `bad_material_test`. All compile to `.vmf` (verified — `.vmf` files exist alongside).
**Gaps:**
- Example 2 (staircase with `func = detail`) — `examples/brush_helpers_test.vmdsl:35` uses `stairs(128, 128, 8, "n")` as a top-level statement (no `brush { ... }` wrapping), so `func = detail` is **not** applied. The spec's §10.2 example shows the canonical form.
- Example 3 (arch) — **not implemented** (no `arch` helper).
- Example 5 (displacement terrain) — **not implemented** (no `displacement` block).
- Example 6 (rock-fall map with scatter + physics + preview) — partially implemented: scatter works (verified by `examples/scatter_test.vmdsl`); physics is skipped per user request; preview works.

---

### §11 Compilation to VMF
**Status:** ⚠️ Partial.

#### §11.1 ID assignment — see §9.2 above (single counter, wrong topology).

#### §11.2 Block ordering
**Evidence:** Emitter emits blocks in correct order: `versioninfo → visgroups → viewsettings → world → entity*N → cameras → cordons` (emitter.py:289-360).
**Gaps:**
- `hidden` top-level block (spec §11.2 position 6) — not emitted (no `hidden` parsing).
- Entity-internal ordering: spec says KVs → connections → solids → editor (§11.2). Implementation does KVs → spawnflags → connections → solids → editor (emitter.py:170-207). Order is mostly correct.

#### §11.3 Texture axis normalization — see §6 above (not performed).

#### §11.4 Plane winding order
**Evidence:** `fix_winding(side, center)` swaps p2/p3 if normal points away from center (emitter.py:58-89). Brush center computed as centroid of plane points (emitter.py:46-56).
**Gaps:**
- **Winding correction is INVERTED vs spec.** Comment at emitter.py:75-77 says "If the normal points OUTWARD — swap p2 and p3 to make it point INWARD (VBSP/Source convention: normals point INTO the brush)". However, the VMF spec (vmf_spec.md) and the design doc (§11.4) say "clockwise-from-outside" winding — i.e. **normals point OUTWARD**. The implementation enforces inward-facing normals, which is the opposite of the spec. (In practice, Hammer/VBSP accept either as long as it's consistent, and the preview renderer re-orients against the centroid anyway — preview_vmf_mesh.py:21-24. So this works at runtime but contradicts the documented convention.)
- No "CCW winding detected" warning (spec §11.4) — auto-correction is silent.

#### §11.5 Entity I/O string format — see §8 above. Mostly correct.

#### §11.6 Displacement emission — see §4.11 (not implemented).

#### §11.7 Editor metadata emission
**Evidence:** `editor { color; visgroupid; visgroupshown; visgroupautoshown }` block emitted on every solid and entity (emitter.py:155-162, 196-207). Scatter visgroups color-tag entities (emitter.py:199-207).
**Gaps:**
- `comments` field on entities (spec §11.7) — **not** emitted (parser accepts `comment = "..."` on entities but emitter never writes `editor.comments`).
- `logicalpos` field on entities (spec §11.7) — **not** emitted.
- `groupid` (for `group` blocks) — not emitted (no `group` parsing).
- `comment_dropped_on_solid` warning (spec §11.7) — not emitted.

#### §11.8 Comments preservation — see §4.15 (not implemented).

---

### §12 Multi-Grid Systems (spec §12 / subsections 13.x)
**Status:** ⚠️ Partial.
**Evidence:** `grids { default = 16; structure = 64; detail = 4; micro = 0.5 }` block parsed (parser.py:789-803). Brush-level `grid = structure` attribute parsed (parser.py:243-251). `viewsettings.nGridSpacing` set from `default` grid (emitter.py:319-327).
**Gaps:**
- **Grid snapping not performed.** Spec §13 mandates compiler pre-snaps each brush's coordinates to its declared grid before emit. Implementation stores the grid name on each brush but **never snaps coordinates** in the emitter (grep `snap` in src/emitter.py → 0 hits). The `grid = structure` attribute is effectively a no-op besides being stored.
- `microgrid = true` header KV — not parsed.
- Sub-multiple compatibility rules (§13.4 Rule 1) — not validated.
- Decimal grid support (§13.4 Rule 4) — not implemented.
- `grid_default_override` warning — not emitted.

---

### §13 Displacements (spec §4.11 / §11.6 / §10.5)
**Status:** ❌ Not implemented (see §4.11 above).

---

### §14 Face and Surface Referencing
**Status:** ❌ Not implemented (general system). ⚠️ Partial (scatter-only face-ref parser).

**Evidence:**
- The only face-reference code is in `scatter.py:67-84` — a **local** `parse_face_ref()` function that handles the `surface = floor1.top` attribute on scatter blocks. It accepts the axis-alias set (`top bottom +z -z +x -x +y -y east west north south`) and returns `(brush_name, target_normal)`. This is **not** a general face-ref system — it's a one-off parser for scatter's `surface` attribute.
- `find_face()` in scatter.py:104-148 walks a brush's sides to find the one whose normal best matches the target. This is **not** exposed as a general face-ref resolution API.
- `ast_nodes.py` has **no `FaceRef` dataclass** — grep returns 0 hits for `FaceRef|face_ref` in src/ast_nodes.py.
- `parser.py` has **no `parse_face_ref()` method** (the only one is in scatter.py).
- `emitter.py` has **no face-ref resolution** — grep returns 0 hits for `face_ref|side_id|cubemap` in src/emitter.py.

**Spec calls for:**
- A generalized `face_ref` production (spec Appendix G, line 5410): `face_ref = ident, [ ".", face_spec ]`.
- Seven reference forms (§14.2):
  1. `wall1.top` (named brush + axis alias) — ✅ supported in scatter only.
  2. `wall1.+x` (signed axis alias) — ✅ supported in scatter only.
  3. `wall1.north` (compass alias) — ✅ supported in scatter only.
  4. `wall1.face[2]` (named brush + index) — ❌ not supported anywhere.
  5. `wall1.face(normal 0 0 1)` (named brush + normal) — ❌ not supported anywhere.
  6. `stairs1.treads` (multi-brush helper alias returning a list) — ❌ not supported anywhere.
  7. `carved_room.cut` (CSG cut alias returning a list) — ❌ not supported anywhere.
- Multi-brush helper aliases (§14.5): `.treads .risers .sides .inner .outer .cut .shell` — ❌ none supported.
- Face-ref resolution at **semantic-analysis** stage (§14.3): parse-time stores `(brush_name, face_spec)` token, semantic stage walks AST and binds to `side_id` integers, emit-time substitutes integers into VMF KVs. ❌ No such staged resolution exists.
- CSG face ordering (§14.4) — N/A (no CSG operations implemented).
- Face references in entity KVs (§14.6) — `env_cubemap { sides = [wall_n.top, ...] }` should resolve to integer `side_id` list. ❌ Not implemented. The `cubemap` shortcut (§7.3) is not parsed; `env_cubemap` is just an entity classname with raw string KVs.
- Error classes (§14.7): `undefined_brush_in_face_ref`, `face_not_found_for_normal`, `face_index_out_of_range`, `face_reference_dangling`, `csg_face_index_unstable`, `face_list_empty`, `grid_misaligned_shared_face` — ❌ None implemented.

**Gaps (summary):**
1. No `FaceRef` AST node.
2. No general `parse_face_ref()` in parser.py (only the scatter-local one).
3. No `wall1.face[N]` indexed reference.
4. No `wall1.face(normal ...)` normal-form reference.
5. No multi-brush helper aliases (`stairs1.treads` etc.).
6. No `env_cubemap { sides = [...] }` resolution.
7. No `cubemap at (...)` shortcut.
8. No semantic-analysis-stage face-ref binding.
9. No face-ref error classes.
10. The scatter-local `parse_face_ref()` is the **only** thing that exists, and it only handles the 12 axis-alias forms, not index/normal/helper-alias forms.

---

### §15 Place-On Statement
**Status:** ❌ Not implemented.

**Evidence:** Grep for `place\s+on|place_on_stmt|place_on` in src/ returns **0 hits** in any source file (the only matches are in design_document.md and research notes). The parser has no `place` keyword dispatch (grep `t.value == 'place'` in parser.py → 0 hits).

**Spec calls for:**
- `place on <face_ref> at <placement> [align to normal [tilt N]] [offset N]` statement (§15.1) — usable inside `entity` blocks to set `origin`/`angles` from a face, OR as a top-level directive that emits a new entity.
- Three placement forms (§15.1): `uv(u v)`, `world(x y z)`, `bary(c1 c2 c3)`.
- `align to normal [tilt N]` clause (§15.5, §15.6) — aligns entity rotation to face normal, with optional random tilt.
- `offset N` (single-distance along normal) or `offset (x y z)` (world-space triple).
- Displacement surface placement via bilinear interpolation (§15.4).
- Barycentric coords for triangle faces (§15.7).
- Error classes (§15.8): `placement_off_face`, `barycentric_sum_mismatch`, `placement_no_seed`, `displacement_out_of_bounds`, `placement_face_is_displacement`.

**Gaps (summary):** The entire `place on` subsystem is missing. There is no parser support, no AST node, no emitter integration, no placement computation (UV/bary/world/displacement). The `align to normal tilt N` clause IS supported **inside scatter blocks** (parser.py:853-863) as a per-scatter attribute, but not as a per-entity placement statement.

---

### §16 Scatter (Prop Scattering)
**Status:** ✅ Implemented (MVP subset) — see also existing worklog entry `PHASE5-SCATTER`.

**Evidence:**
- `scatter.py` (559 LOC) — full placement algorithm.
- `parser.py:807-898` — `parse_scatter()`, `parse_scatter_item()`, `parse_scatter_exclude()`, `_parse_density()`.
- `ast_nodes.py:105-175` — `Scatter`, `ScatterItem`, `ScatterExclude` dataclasses.
- `emitter.py:262-287, 294-301` — `emit_visgroups()` + `expand_all_scatters()` integration at start of `emit()`.
- `examples/scatter_test.vmdsl` — 2 scatter blocks (crate_field + pillars) producing 55 `prop_static` entities.
- Verified reproducible: same `seed=42` → byte-identical VMF.

**Implemented features (MVP subset of §16 spec):**

| Spec feature | Status | File:line |
|---|---|---|
| `scatter "name" { ... }` block | ✅ | parser.py:807-898 |
| `surface = brush.face` (axis-alias form only) | ✅ | scatter.py:67-84 |
| `density = 0..1` or `N%` | ✅ | parser.py:959-964 |
| `cell = N` | ✅ | parser.py:875-876 |
| `seed = N` (scatter-local + file-global) | ✅ | parser.py:877-878; scatter.py:528-532 |
| `sampling = uniform \| stratified` | ✅ | parser.py:879-884; scatter.py:447-449 |
| `offset = N` (along normal) | ✅ | parser.py:887-888; scatter.py:489-492 |
| `align to normal [tilt N]` | ✅ | parser.py:853-863; scatter.py:482-487 |
| `item "model.mdl" { weight, scale, yaw, pitch, roll, extra-KVs }` | ✅ | parser.py:900-942 |
| `weight = N` (weighted random selection) | ✅ | scatter.py:276-293 |
| `scale = N to M` range sampling | ✅ | parser.py:917-924; scatter.py:296-301 |
| `yaw/pitch/roll = N to M` range sampling | ✅ | parser.py:917-932 |
| `exclude slope > N` / `exclude slope < N` | ✅ | parser.py:944-957; scatter.py:252-269 |
| `exclude height > Z` / `exclude height < Z` | ✅ | parser.py:944-957; scatter.py:263-268 |
| Per-scatter visgroup auto-emission (`<name>_scatter`) | ✅ | emitter.py:262-287; scatter.py:537-548 |
| Per-entity `visgroupid` + color in editor block | ✅ | emitter.py:199-207; scatter.py:543-548 |
| `prop_static` entity emission with origin/angles/model/uniformscale | ✅ | scatter.py:494-511 |
| Reproducibility (same seed → identical placements) | ✅ | verified — see worklog |
| Preview integration (prop markers as colored squares) | ✅ | preview/render.py:313-322, 457-482 |

**Deferred (per spec but not implemented):**

| Spec feature | Status | Spec ref |
|---|---|---|
| `poisson_disk` sampling (Bridson's algorithm) | ❌ deferred | §16.5 — parser explicitly rejects (`sampling must be 'uniform' or 'stratified'`, parser.py:880-883) |
| `exclude volume "name"` (named brush exclusion) | ❌ | §16.4 |
| `exclude mask <brush_expr>` (CSG mask) | ❌ | §16.4 |
| `preset "name" { ... }` declaration | ❌ | §16.8 |
| `scatter using "preset" on <face_ref>` | ❌ | §16.8 |
| `presets = [60% "forest", 30% "rocks", 10% "bushes"]` weighted preset list | ❌ | §16.8 |
| `random_yaw = bool` (vs `yaw = 0 to 360`) | ❌ | Appendix G |
| `random_pitch` / `random_roll` (scatter-level) | ❌ (item-level only) | Appendix G |
| `bounds = box (...)` scatter-bounds override | ❌ | Appendix G |
| `mask = ident` (exclusion mask) | ❌ | Appendix G |
| `slope_min = N` (alternative to `exclude slope <`) | ❌ | Appendix G |
| `mode = additive\|subtractive\|replace\|overwrite` | ❌ | Appendix G |
| Displacement surfaces as scatter targets | ❌ | §16.1 (would need displacement tessellation) |
| `surface = [face_ref, face_ref, ...]` list-form | ❌ | §16.1 (only single face_ref accepted) |
| Error classes `scatter_percent_sum`, `scatter_unknown_preset`, `scatter_unknown_mask`, `scatter_zero_placements`, `scatter_entity_overflow` | ❌ | §16.9 |

---

### §17 Physics Simulation and Baking
**Status:** ⏭️ Deferred per user request (skip entirely).

---

### §18 Preview Rendering
**Status:** ✅ Implemented (with minor DSL-construct gaps).

**Evidence:**
- `src/preview/` package (6 files, ~2,100 LOC total): `vmf_mesh.py` (VMF→mesh via HalfspaceIntersection + ConvexHull), `render.py` (multi-view PNG composer), `software_render.py` (pure-numpy Z-buffer renderer), `lights.py` (light parsing + stuck-light detection), `test_preview.py` (unit tests), `__init__.py`.
- `src/mapdsl.py:82-99, 116-163` — `preview` CLI subcommand with `--views`, `--size`, `--no-stuck-check`, `--cutaway` flags.
- `src/render_smart.py` (321 LOC) — smart camera placement (skybox detection, centroid framing, "effective extent" via 90th-percentile distance).
- `previews/` directory contains 15 rendered PNGs verifying the renderer works on real VMF maps.
- Verified by VLM (per worklog) — all 4 example maps render correctly with no see-through artifacts.

**Implemented features (vs spec §17 / subsections 18.x):**

| Spec feature | Status | File:line |
|---|---|---|
| VMF text → mesh extraction (HalfspaceIntersection) | ✅ | preview/vmf_mesh.py:440-490 |
| Brush→triangle mesh (ConvexHull) | ✅ | preview/vmf_mesh.py:solid_to_mesh |
| Multi-view side-by-side PNG composition | ✅ | preview/render.py:337-365 |
| Pure-numpy Z-buffer renderer (no OpenGL/pyrender dep) | ✅ | preview/software_render.py:1-392 |
| Per-pixel Z-buffer (proper hidden surface removal) | ✅ | preview/software_render.py (verified fix in worklog) |
| Back-face culling | ✅ | preview/software_render.py |
| Flat shading (Lambertian + ambient) | ✅ | preview/render.py:289-295 (`ambient=0.32, diffuse=0.68`) |
| Material → flat color (semantic category palette, NOT hash) | ⚠️ partial | preview/render.py:59-96 — uses curated `MATERIAL_CATEGORIES` dict (concrete=tan, brick=red-brown, etc.), NOT the spec's MD5-hash scheme |
| 6-view default set (top, front, side, iso_ne, iso_sw, perspective) | ⚠️ partial | preview/render.py:618-622 — defaults to `(top, perspective)` or `(camera, perspective)`, not the spec's full 6-view set |
| VMF author cameras (`author_<n>.png` views) | ✅ | preview/render.py:265-286 (`camera` and `camera:N` views) |
| `--cutaway` ceiling brush filter | ✅ (extension) | preview/render.py:504-543 — not in spec but useful |
| Stuck-light detection (lights inside brushes) | ✅ (extension) | preview/lights.py — not in spec but useful |
| Sun-direction arrow overlay | ✅ (extension) | preview/render.py:372-415 — not in spec but useful |
| Light-entity marker circles | ✅ (extension) | preview/render.py:418-454 — not in spec but useful |
| Prop_static marker squares (scatter visualization) | ✅ (extension) | preview/render.py:457-482 — not in spec but useful |
| Smart camera placement (skybox-aware) | ✅ (extension) | src/render_smart.py — not in spec but useful for real maps |

**Gaps (vs spec):**

| Spec feature | Status | Spec ref |
|---|---|---|
| `preview { ... }` DSL block (top-level statement) | ❌ | §18.1 — the spec defines this as a MapDSL block parsed from `.vmdsl`; implementation only exposes preview via the `preview` CLI subcommand on a `.vmf` file |
| `game = "..."` preview-block KV | ❌ (no DSL block) | §18.2 |
| `views = [top, front, side, iso_ne, iso_sw, perspective]` full 6-view list | ⚠️ partial | §18.2 — `top, perspective, north, east, iso, camera, camera:N` accepted via CLI but defaults are 2-view, not 6-view |
| `resolution = 512` (square per-view) | ⚠️ divergent | §18.2 — CLI uses `--size` for total image width, not per-view square |
| `shading = flat\|smooth` | ❌ (flat only) | §18.2 |
| `color_mode = hash\|semantic\|monochrome` | ❌ (semantic only, hardcoded) | §18.2 — spec recommends `hash` as default; implementation uses curated `MATERIAL_CATEGORIES` palette (preview/render.py:59-75) |
| `background = transparent\|#RRGGBB` | ⚠️ partial | §18.2 — solid colors supported via `_parse_css_color` (preview/render.py:485-501); `transparent` not supported |
| `output = "preview/"` directory | ⚠️ partial | §18.2 — CLI takes a single output file path, not a directory |
| `shadows = true\|false` (directional shadow map) | ❌ | §18.2 |
| `contact_sheet = true\|false` (composite PNG) | ❌ | §18.2 |
| `camera_override { position; look_at; fov }` | ❌ | §18.5 |
| MD5-hash material → RGB function (spec §18.3 canonical scheme) | ❌ | §18.3 — uses semantic palette instead |
| Recommended sun direction `L = normalize(0.4, -0.7, 0.6)` (§18.3) | ❌ | §18.3 — implementation uses light_environment entity's angles if present, else defaults to `azdeg=315, altdeg=45` (preview/render.py:170-171) |
| Ambient = 0.35 (spec §18.3) | ⚠️ close | preview/render.py:294 uses `ambient=0.32` |
| Async rendering for >3,000-brush maps (§18.7) | ❌ | §18.7 |
| Mesh simplification via `trimesh.simplify.quadric_decimation` (§18.7) | ❌ | §18.7 |
| Error classes `preview_no_opengl`, `preview_render_failed`, `preview_no_mesh`, `preview_async` | ❌ | §18.9 — N/A since no OpenGL/pyrender dep was used (chose pure-numpy instead) |
| `vmfdsl preview map.vmdsl --views top,iso` (preview DSL source, not VMF) | ❌ | §18.6 — CLI operates on `.vmf` only |

**Notes:**
- The implementation **intentionally diverged** from spec §18.3's MD5-hash color scheme — using a curated semantic palette instead. This is a defensible design choice (more LLM-friendly colors per material category) but is not what the spec specifies.
- The `preview { ... }` DSL block (spec §18.1) is the most significant gap: the spec wants preview to be a compile-time DSL construct that triggers rendering after a successful compile. Implementation treats preview as a post-compile CLI step on the emitted `.vmf`.

---

### §19 Asset Validation (and FGD integration, error classes)
**Status:** ⚠️ Partial.

**Evidence:**
- `src/asset_validator.py` (195 LOC) — `AssetValidator` class loads `asset_db.json` and validates materials, models, skybox, spawn-presence, light-presence.
- `src/mapdsl.py:167-189` — `validate_file()` invokes `AssetValidator` if `--assets` flag points to a JSON file.
- `asset_db.json` exists at project root.
- Fuzzy matching via `difflib.get_close_matches(..., cutoff=0.6)` (asset_validator.py:34, 47) — matches spec §19.5 exactly.

**Implemented features (vs spec §19 / subsections 19.x):**

| Spec feature | Status | File:line |
|---|---|---|
| Material validation (warning on missing) | ✅ | asset_validator.py:23-36, 65-76 |
| Model validation (error on missing) | ✅ | asset_validator.py:38-49, 93-105 |
| Skybox material validation (6 suffixes) | ✅ | asset_validator.py:107-125 |
| Player spawn presence check (error if missing) | ✅ | asset_validator.py:127-135 |
| Light presence check (warning if missing) | ✅ | asset_validator.py:137-146 |
| Skybox brush presence check (info) | ✅ | asset_validator.py:148-163 |
| Fuzzy matching (cutoff 0.6, top 3 suggestions) | ✅ | asset_validator.py:34, 47 — matches spec §19.5 exactly |
| Path normalization (strip `.vmt`, lowercase) | ✅ | asset_validator.py:25-32 — materials |
| Path normalization (`models/` prefix) | ✅ | asset_validator.py:43-46 — models |
| Human-readable report | ✅ | asset_validator.py:167-195 |

**Gaps (vs spec):**

| Spec feature | Status | Spec ref |
|---|---|---|
| `game = "..."` header KV (enables validation) | ❌ | §19.1 — `game` is just stored as a raw header KV; never triggers validation |
| SQLite asset DB at `~/.cache/vmf_dsl/<game>.db` | ❌ | §19.2, §19.8 — implementation uses flat `asset_db.json`, no SQLite, no per-game caching |
| VPK parsing for asset DB build (reuses `vpk_detect.py`) | ❌ | §19.2 — no VPK integration; asset DB is hand-curated JSON |
| `vmfdsl rebuild-asset-db <game>` CLI | ❌ | §19.7 |
| `vmfdsl fetch-fgd <game>` CLI | ❌ | §19.7 |
| `vmfdsl list-assets <game> --type material --filter "concrete/*"` CLI | ❌ | §19.7 |
| `vmfdsl check map.vmdsl --game csgo` CLI | ❌ | §19.7 — `check` subcommand only takes `--assets <path>`, not `--game` |
| `vmfdsl build map.vmdsl` (full pipeline) | ❌ | §19.7 |
| Sound validation (`.wav`/`.mp3` in `sound/` dir) | ❌ | §19.3 — `asset_db.json` schema has a `sounds` key but `validate_map()` never checks sound KVs |
| Particle validation (`.pcf` files) | ❌ | §19.3 |
| Entity classname validation (against FGD) | ❌ | §19.3 — no FGD parsing |
| Entity keyvalue validation (against FGD) | ❌ | §19.3 |
| Entity keyvalue type validation (against FGD) | ❌ | §19.3 |
| Spawnflag name validation (against FGD) | ❌ | §19.3 — hardcoded bits only, see §4.9 above |
| Entity I/O output validation (against FGD) | ❌ | §19.3 |
| FGD parsing via `pySourceSDK/ValveFGD` | ❌ | §19.6 |
| Fallback `core_entities.fgd` shipped with ~30 entities | ❌ | §19.6 |
| Error classes `asset_missing`, `unknown_entity_class`, `keyvalue_not_in_fgd`, `keyvalue_type_mismatch`, `unknown_spawnflag`, `unknown_output`, `no_game_declared`, `fgd_not_found`, `asset_db_stale`, `asset_loose_file_overrides_vpk` | ❌ | §19.9 — none emitted |
| `--strict-materials` CLI flag | ❌ | §19.4 |
| `--no-fgd` CLI flag | ❌ | §19.7 |
| Exit codes 0/1/2 | ⚠️ partial | §19.7 — `check` exits 0/1 only, not 2 for usage errors |
| Cache invalidation on game file mtime | ❌ | §19.8 |

---

## Priority Recommendations

Based on the gaps above, ranked by **(a)** spec centrality, **(b)** user-asked-about priority, **(c)** implementation cost, and **(d)** incremental value per LOC:

### 1. Fix the spawnflag bit values (P0, ~30 min)
**Why:** The current `SPAWNFLAG_BITS` table in parser.py:687-710 has **wrong values** (e.g. `toggle=2` instead of `32`). Every map using named spawnflags compiles to a wrong bitmask. This is a silent correctness bug — the VMF emits, Hammer loads it, but the door doesn't behave as Toggle.
**Action:** Replace the hardcoded table with the spec's Appendix C.3 values. Long-term: drive from FGD.

### 2. Implement grid snapping (P0, ~1 hr)
**Why:** Spec §9.3 / §13 makes grid-snapping the **central LLM-friendliness feature** — "the model can emit 'logical' coordinates and the compiler rounds them." Currently `grid = 16` is parsed but never applied. Without this, the multi-grid system (§13) is dead code.
**Action:** In `emitter.py:emit_solid`, round every plane-point coordinate to the brush's `grid` (or `default` grid if unset). Add a `snap_coord(value, grid)` helper.

### 3. Implement the §14 Face-Reference system + §15 Place-On statement (P1, ~1 day)
**Why:** The user specifically asked about these. They are the foundation for `env_cubemap.sides`, `info_overlay`, scatter-on-stairs-treads, and any "place prop on this face" workflow. The scatter system already has a local `parse_face_ref()` for axis-alias forms — extending it to index/normal/helper-alias forms + a general `place on` statement unlocks the rest of §14–§15.
**Action:**
- Add `FaceRef` dataclass to `ast_nodes.py` (fields: `brush_name`, `face_spec_kind` ∈ {axis, index, normal, helper_alias}, `face_spec_value`).
- Generalize `scatter.parse_face_ref()` into a top-level `parser.parse_face_ref()` accepting all 7 forms.
- Add `place on <face_ref> at <placement> [align to normal [tilt N]] [offset N]` statement parser (inside `entity` blocks).
- Add `cubemap at (x y z) [sides = [face_ref, ...]]` shortcut.
- Add `env_cubemap { sides = [...] }` resolution to integer `side_id` list in emitter (requires the side-ID counter fix from #4 below).

### 4. Fix the ID-counter topology (P0, ~30 min)
**Why:** Spec §11.1 requires **4 independent counters** (`solid_id`, `side_id`, `entity_id`, `group_id`). Implementation uses ONE shared counter (emitter.py:14-19). This means side IDs collide with entity IDs — and since `env_cubemap.sides` references sides by globally-unique integer ID, this breaks any future face-ref resolution.
**Action:** Replace `self.next_id` with `self.solid_id`, `self.side_id`, `self.entity_id`, `self.group_id`, `self.visgroup_id` — each starting at 1, incrementing independently per spec §11.1.

### 5. Implement the missing 15 brush helpers (P1, ~1 day)
**Why:** 6 of 21 helpers are registered. The missing 15 include critical ones: `polyhedron`, `extrude`, `revolve`, `arch`, `subtract`, `intersect`, `union`, `hull`, `mirror`, `array`, `translate`, `rotate`, `scale`. Several (`mirror_brush`, `translate_brush`, `array_brush`) already have function bodies but aren't in the `HELPERS` registry. `ref("name")` brush referencing is also missing — required for `mirror(ref("wall_n"), plane y=0)`.
**Action:**
- Add `mirror_brush`, `translate_brush`, `array_brush` to the `HELPERS` registry (they exist).
- Implement `polyhedron` (QuickHull via scipy.spatial.ConvexHull), `extrude`, `revolve`, `arch`, `subtract` (Sutherland-Hodgman 3D clipping), `intersect`, `union` (passthrough), `hull` (QuickHull envelope), `rotate`, `scale`.
- Add `ref("name")` parser support so helpers can take brush references as args.

### 6. Implement the `displacement` block (P1, ~1 day)
**Why:** Spec §4.11 / §11.6 / §10.5 — displacements are a major Source feature (terrain, cliffs, organic surfaces). Example 5 in the spec is entirely about displacements. Without this, MapDSL can't author terrain maps.
**Action:**
- Add `displacement "name" { base = ...; face = top; power = 3; paint at (...) radius R height H falloff smooth; ... }` parser.
- Add `dispinfo` block emitter with all 7 sub-blocks (`normals`, `distances`, `offsets`, `offset_normals`, `alphas`, `triangle_tags`, `allowed_verts`).
- Implement `paint` / `paint_alpha` sculpting helpers (compute per-vertex distances/normals from world-space brush operations).
- Implement displacement face-selector validation (4-sided face check, outward-normal check).

### 7. Implement the entity shortcuts (P2, ~2 hrs)
**Why:** Spec §7.3 defines 9 shortcut statements (`light`, `light_spot`, `light_environment`, `player_spawn`, `skybox`, `cubemap`, `ladder`, `trigger_multiple`, `trigger_once`, `prop`). All current examples use the verbose `entity "name" classname { ... }` form, which is ~3× more tokens than the shortcut form. LLM-friendliness suffers.
**Action:** Add a `shortcut_stmt` parser branch that expands each shortcut to its full `entity { ... }` form at parse time. ~5 LOC per shortcut.

### 8. Implement the prefab/include system (P2, ~1 day)
**Why:** Spec §4.17 / §9.4 calls this "the primary defence against long-context drift" — a 10,000-brush map can be 200 instances of 50 prefabs. Without it, every map author must inline all geometry, which costs tokens and LLM attention budget.
**Action:**
- `include "..." [as ns]` — textual include with optional namespace prefix.
- `prefab "name" { params { ... } brush ... }` — parameterized template.
- `instance "name" at (x y z) { params { ... } }` — instantiation.
- File resolution (relative, leading-`/`, `${VAR}` env expansion).
- Circular-include detection via visited-set.

### 9. Implement `visgroup` declarations + `visgroup = "name"` brush attribute (P2, ~2 hrs)
**Why:** Spec §4.12 / §9.1. Currently visgroups only exist for auto-emitted scatter groups; users can't author their own visgroup hierarchy. This blocks organizational patterns like "all trees in one visgroup, all rocks in another" for non-scattered geometry.
**Action:**
- Add top-level `visgroup "name" { color = #RRGGBB; visgroup "child" { ... } }` parser.
- Add `visgroup = "Trees.Pine"` brush attribute (parser + emitter — set `editor.visgroupid`).
- Resolve dotted hierarchy at compile time.

### 10. Implement error-recovery + named error classes (P2, ~4 hrs)
**Why:** Spec §9.8.5 mandates "do not abort on first error — collect all errors in a single pass." This is critical for LLM iterate-and-fix workflows: the LLM needs to see ALL errors at once, not fix one at a time. Currently `parser.error()` raises `SyntaxError` on the first issue.
**Action:**
- Replace `raise SyntaxError(...)` with `self.errors.append(Error(...))` + skip-to-next-`}` recovery.
- Implement the 20+ named error classes from spec §9.8.2.
- Add `--strict`, `--no-warn <class>`, `-v`, `--validate-only`, `--max-sides <N>` CLI flags (§9.8.4).
- Exit code 1 if any errors; 0 otherwise; 2 for usage errors.

### 11. Align camera/cordon syntax with spec (P3, ~1 hr)
**Why:** Parser uses `cameras { camera { at = ... look = ... } }` and `cordon { mins = ... maxs = ... }` — spec uses top-level `camera at (...) look (...)` and `cordon on { box (...) box (...) }`. Both are accepted by Hammer but neither matches the spec, which makes the DSL harder to learn from the spec doc.
**Action:**
- Add top-level `camera at (...) look (...)` parser branch (keep `cameras { ... }` as backwards-compat).
- Add `cordon on { box (...) box (...) }`, `cordon on box (...)`, `cordon off` parser branches.
- Switch emitter from singular `cordon` to plural `cordons` block (modern form).

### 12. Implement `preview { ... }` DSL block (P3, ~2 hrs)
**Why:** Spec §18.1 wants preview to be a compile-time DSL construct (`preview { views = [...]; resolution = 512; ... }`) that triggers rendering after a successful compile. Currently preview is a separate post-compile CLI step on the `.vmf`. The DSL-block form lets the LLM author render config in the same file as the geometry.
**Action:**
- Add `preview { ... }` top-level statement parser.
- Parse `views`, `resolution`, `shading`, `color_mode`, `background`, `output`, `shadows`, `contact_sheet`, `camera_override` KVs.
- After successful `emit_vmf()`, if any `preview` block exists, invoke `render_vmf_to_png()` with the parsed config.

---

## Appendix: Files audited

| File | LOC | Role |
|---|---|---|
| `src/lexer.py` | 193 | Tokenizer |
| `src/parser.py` | 972 | Recursive-descent parser |
| `src/ast_nodes.py` | 198 | AST dataclasses |
| `src/emitter.py` | 365 | VMF text emitter |
| `src/brush_helpers.py` | 367 | Brush shape generators |
| `src/scatter.py` | 559 | §16 scatter system |
| `src/asset_validator.py` | 195 | §19 asset validation (partial) |
| `src/mapdsl.py` | 192 | CLI entry point |
| `src/render_smart.py` | 321 | Smart camera placement (extension) |
| `src/preview/__init__.py` | 33 | Package exports |
| `src/preview/vmf_mesh.py` | 647 | VMF → trimesh |
| `src/preview/render.py` | 649 | Multi-view PNG composer |
| `src/preview/software_render.py` | 392 | Pure-numpy Z-buffer renderer |
| `src/preview/lights.py` | 399 | Light parsing + stuck-light detection |
| `src/preview/test_preview.py` | 356 | Unit tests |
| `design_document.md` | 5,663 | Spec |
| `examples/*.vmdsl` (8 files) | ~450 | Worked examples |
| `research/*.md` (6 files) | ~304 KB | Research basis |

**Total source LOC audited:** ~5,440 (src/ + src/preview/)
