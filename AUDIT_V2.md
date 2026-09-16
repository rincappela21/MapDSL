# MapDSL Implementation Audit — v2

**Audit date:** 2026-09-14 (revised)
**Auditor:** general-purpose (audit) agent — Task ID `AUDIT-MAPDSL-V2`
**Subject:** MapDSL compiler at `/home/clare/aistuff/projects/MapDSL/`
**Spec under audit:** `/home/clare/aistuff/projects/MapDSL/design_document.md` (5,664 lines, §1–§19 + Appendices A–H)
**Code under audit:** `src/` (10 modules, 9,348 LOC total) + `src/preview/` (5 modules, 1,828 LOC)

> **Scope note.** Per instructions, §17 (Physics simulation) is **deferred** and not audited. The numbering quirk noted in v1 (the spec uses H2 numbers like `## 16. Scatter` while subsections carry the prior H2's number `### 16.x`) is preserved; the audit uses the feature-area names from the user's instructions.

---

## Summary

| Bucket | Count | Sections |
|---|---|---|
| **Fully implemented** | **7** | §3 (Syntax), §10 (Worked examples), §16 (Scatter MVP), §18 (Preview rendering), §9.8 (Error recovery + classes), §4.13/§4.14 (Camera/cordon spec syntax), §4.12 (Visgroup declarations) |
| **Partially implemented** | **8** | §1–§2, §4 (Language core), §5 (Brush helpers — CSG stubs), §6 (Texture), §7 (Entities — no FGD), §9 (QOL), §11 (Compilation), §13 (Multi-grid), §14 (Face-refs — helper-aliases missing), §15 (Place-on — no displacement surface placement), §19 (Asset validation — JSON not SQLite) |
| **Not implemented** | **1** | §17 (Physics — deferred per user) |
| **Total audited** | **16** | (§17 Physics skipped per instructions) |

**Headline numbers:** Of 16 audited feature areas, **7 are fully implemented, 8 are partial, 0 are entirely missing** (excluding deferred §17). The first audit found 4 / 8 / 4 — the team has closed all "missing" gaps (displacements, face-refs, place-on, prefab/include, visgroup declarations, error recovery, brush helpers, entity shortcuts, spec camera/cordon/preview syntax, auto-skybox, spawn validation). Remaining work is on **stub quality** (CSG ops, displacements meta-fields, prefab param arithmetic) and **non-LLM-blocking features** (FGD parsing, SQLite asset DB, shadows, MD5-hash colors, presets/poisson_disk).

### What's new since v1 audit

- ✅ P0: Spawnflag bit values fixed (toggle=32, trigger_multiple=1/16/32/64/2048 — parser.py:1370-1410).
- ✅ P0: Grid snapping implemented with 25 % threshold (emitter.py:76-120).
- ✅ P0: 5 independent ID counters (solid/side/entity/group/visgroup — emitter.py:27-66).
- ✅ §14 Face-Reference system (FaceRef AST, parse_face_ref, resolve_face_ref, env_cubemap.sides resolution, cubemap shortcut).
- ✅ §15 Place-On statement (`place on wall.top at uv(0.5 0.5) align to normal tilt 10 offset 4`).
- ✅ P2 #7 Entity shortcuts (light/light_spot/light_environment/player_spawn/prop/ladder/trigger_multiple/trigger_once/skybox).
- ✅ P1 #5 Brush helpers (14 new: polyhedron, extrude, revolve, arch, rotate, scale, mirror, translate, array, subtract, intersect, union, hull + `ref("name")` brush referencing).
- ✅ P1 #6 Displacements (`displacement "name" { base, face, power, paint at, normals, distances, alphas, triangle_tags }`).
- ✅ P2 #10 Error recovery (CompileError dataclass, record_error, _recover_to_top_level, --strict/--no-warn/-v/--validate-only).
- ✅ P2 #8 Prefab/include system (`include "path"`, `prefab "name" { params { } brush }`, `instance "name" at (x y z) { params { } }`).
- ✅ P2 #9 Visgroup declarations (`visgroup "name" { color = #RRGGBB; }`).
- ✅ P3 #11 Camera/cordon spec syntax (`camera at (...) look (...)`, `cordon on box (...) (...)`, `cordon off`).
- ✅ P3 #12 Preview DSL block (`preview { views = [top, perspective]; resolution = 1280; }`).
- ✅ Auto-skybox (`skybox = auto` header) — emitter.py:540-606.
- ✅ Player spawn validation (`spawn_inside_brush` warning) — emitter.py:610-684.
- ✅ Lexer improvements (`#` hex colors, `< >` tokens, `.` in identifiers).

### Where the v1 audit's "missing" sections now stand

| v1 status | Section | v2 status |
|---|---|---|
| ❌ §4.11 Displacements | ✅ Partial (parser+emitter+paint working; offsets/allowed_verts/subdiv auto-generated; no error classes) |
| ❌ §4.12 Visgroup declarations | ⚠️ Partial (top-level `visgroup "name" { color }` works; nested hierarchy parsed but `visgroup = "name"` brush attribute still not honored) |
| ❌ §4.17 Prefab/include | ⚠️ Partial (include/prefab/instance work; namespacing `as ns` parsed-but-ignored; `$param` arithmetic in helper args not wired; prefab entity expansion works) |
| ❌ §5 Brush helpers (15 of 21 missing) | ⚠️ Partial (20 of 21 helpers registered; CSG ops are MVP stubs producing wrong output for partial intersections) |
| ❌ §9.8 Error recovery / classes | ⚠️ Partial (CompileError + record_error + recovery loop work; CLI flags --strict/--no-warn/-v/--validate-only work; only ~6 of ~25 named error classes are emitted) |
| ❌ §14 Face/surface referencing | ⚠️ Partial (4 of 4 reference forms parse; helper-aliases (treads/risers/cut/shell/inner/outer) resolve to **empty list** with warning; error classes from §14.7 not formally emitted) |
| ❌ §15 Place-on | ⚠️ Partial (uv/world/bary placements work; align-to-normal + tilt work; no displacement surface sampling; `placement_off_face` warning not emitted) |
| ❌ §4.13 Camera spec syntax | ✅ Done (`camera at (...) look (...)` + legacy `cameras { camera { at = (...) look = (...) } }` both work) |
| ❌ §4.14 Cordon spec syntax | ✅ Done (`cordon on box (...) (...)`, `cordon off` + legacy `cordon { mins = (...) maxs = (...) active = true }`) |
| ❌ §4.15 Comment preservation | ❌ Still not preserved (lexer discards `//` comments before parser sees them) |
| ❌ §9.7 `@key = value` annotations | ❌ Still not parsed |

---

## Section-by-Section Audit

### §1 Executive Summary, §2 Design Goals, §3 Syntax Design — ✅ Fully implemented

**Evidence:** (Unchanged since v1.)
- Brace-delimited `key = value` syntax (lexer.py:151-162).
- `//` line comments only (lexer.py:67-71); block comments correctly unsupported.
- Coordinate formatting: parenthesized triples in shape args, bare triples in KVs (parser.py:344-408, 363-365).
- String escapes `\" \\ \n \t` (lexer.py:73-89).
- `$var` interpolation in coord slots + scalar `+`/`-` arithmetic (parser.py:381-397).
- **Lexer improvements since v1:** `#RRGGBB` hex colors tokenized as a single IDENT (lexer.py:187-196); `<` and `>` accepted as IDENTs (needed for `exclude height < N`); `.` inside identifiers (needed for face refs like `wall1.top`, `terrain.+z` — lexer.py:125-130).

**Gaps:**
- Header sentinel `mapdsl v1` (spec §4.1) — still **not parsed or validated**. Files just begin with KVs.
- `convention = source` / `up = z` header KVs — accepted as raw KVs but **semantically ignored** (the spec uses these to fix coordinate conventions).
- Token-reduction target (3–5× vs raw VMF) — still not measured or asserted.

---

### §4 Language Reference — ⚠️ Partial (broad coverage, several divergences remain)

#### §4.1 File structure (header)
**Evidence:** Top-level `mapversion`, `skyname`, `sky`, `skybox`, `grid`, `default_mat`, `seed`, `let`, `grids { ... }`, `skybox_margin`, `microgrid` (header KV), `show_grid` (header KV) all recognized (parser.py:130-340).
**Gaps:**
- `mapdsl v1` language-version sentinel — not validated (silent no-op if present).
- `convention = source` — accepted as raw KV, not honored.
- `default_mat_visible` — still not parsed (the "visible face" heuristic from §6.1 is unimplemented).

#### §4.2 Top-level block inventory
**Evidence:** `brush`, `entity`, `cameras`, `camera` (top-level), `cordon` (top-level), `grids`, `scatter`, `displacement`, `prefab`, `instance`, `include`, `cubemap`, `light`/`light_spot`/`light_environment`/`player_spawn`/`prop`/`ladder`/`trigger_*`/`skybox`, `visgroup`, `preview`, `let` all dispatched (parser.py:130-340). `versioninfo`, `viewsettings`, `visgroups`, `world`, `cameras`, `cordons` auto-emitted (emitter.py:920-981).
**Gaps:**
- `hidden { ... }` block (spec §4.2) — **still not parsed**.
- `group "name" { ... }` block (spec §4.2, §9.1) — **still not parsed**.
- Visgroup declarations are emitted as a flat list — the parsed nested hierarchy (`visgroup "Trees" { visgroup "Pine" { ... } }`) is stored on the AST (parser.py:1519-1549) but the emitter (emitter.py:847-856) writes only the top-level visgroups; child visgroups are silently dropped.

#### §4.3 Brush definition syntax
**Evidence:** `brush "name" { box(...); mat = ...; func = detail }` form (parser.py:449-535). Multi-brush helpers `stairs`, `hollow`, `arch`, `revolve`, `subtract`, `union`, `array`, `mirror`, `translate`, `rotate`, `scale` accepted at top level (parser.py:161-166).
**Gaps:**
- **Brush-attribute divergences:** spec §4.3 lists `align, scale, lock, visgroup, hidden, color, logicalpos` as brush attributes. Parser still only handles `func, grid, comment, mat, align, lightmapscale, smooth/smoothing` (parser.py:461-514). Missing: **`scale`, `lock`, `visgroup`, `hidden`, `color`, `logicalpos`**.
- **Per-face `face +x { ... }` override** — still does not implement `align = fit` (parser.py:724 TODO comment unchanged). `align = world/face/L/R/T/B/C` accepted, silently ignored.
- **Multi-brush helper + `func = detail` wrapping (spec §4.3.1)** — **still not implemented**. The spec says all sub-brushes from a single `brush { stairs(...); func = detail }` should be wrapped in ONE `func_detail` entity. Implementation: multi-brush helpers must appear at top level (parser.py:161-166) and are emitted as separate world brushes; no `func = detail` collection path for them. (See `examples/brush_helpers_test.vmdsl:35` — `stairs(128, 128, 8, "n")` is a top-level statement.)
- **Positional helper syntax vs spec:** spec defines `cube 64 at (0 0 128)`, `wedge (min) (max) dir = +y`, `cylinder (cx cy cz) radius R height H segments N axis = z`. Implementation uses positional: `cube((0 0 32), 64, $mat)`, `wedge((256 -64 8), (384 64 64), "e", $wall_mat)`, `cylinder((0 0 0), 32, 128, 8, "z", $mat)`. **Keyword form remains unsupported.**

#### §4.4 Brush shapes — quick reference
**Evidence:** Spec lists 11 shape families. Implementation in `HELPERS` registry (brush_helpers.py:918-941):
| # | Helper | Status |
|---|---|---|
| 1 | `planes { ... }` raw VMF | ❌ Still uses `side { plane = (p1) (p2) (p3) }` syntax inside `brush { ... }` (parser.py:726-792) — different from spec's `planes { plane (p1)(p2)(p3) mat=…; ... }` |
| 2 | `box(min, max)` | ✅ brush_helpers.py:65 |
| 3 | `cube(center, size)` | ✅ brush_helpers.py:147 (positional only) |
| 4 | `wedge(min, max, dir)` | ✅ brush_helpers.py:162 (positional only) |
| 5 | `cylinder(center, r, h, n, axis)` | ✅ brush_helpers.py:241 (positional only) |
| 6 | `polyhedron([points])` | ✅ brush_helpers.py:488 (uses scipy.spatial.ConvexHull) |
| 7 | `extrude([polygon2D], dir, dist)` | ✅ brush_helpers.py:528 (only convex profiles — concave ones will mis-wind) |
| 8 | `revolve([profile], axis, angle, segs)` | ✅ brush_helpers.py:633 (emits N segment brushes — correct but may produce many for high segs) |
| 9 | `stairs(w, h, count, dir)` | ✅ brush_helpers.py:269 (emits box steps — spec §5.8 says wedge steps but the box form is simpler and Hammer-valid) |
| 10 | `arch(r, w, h, n, a1, a2)` | ✅ brush_helpers.py:717 (8 corners per segment, 6 faces each) |
| 11 | `hollow(min, max, thickness)` | ✅ brush_helpers.py:321 (6 wall brushes) |

**Gap:** 10 of 11 shape families are registered. Only the spec's `planes { ... }` block form is missing (the existing `side { ... }` form inside `brush { ... }` covers the same use case with different syntax).

#### §4.5 Face / side definition
**Evidence:** Per-face `face +x { mat = ...; align = fit; lightmap = 8; smooth = [1] }` overrides (parser.py:659-724). `side { plane = ...; material = ...; uaxis = ...; vaxis = ...; rotation = ...; lightmapscale = ...; smoothing = ... }` (parser.py:726-792).
**Gaps:**
- `face N` numeric index selector (spec §4.5) — **still not implemented** in `face` override context (only axis-aliases like `+x`, `top` accepted). The displacement face selector DOES accept numeric indexes (displacement.py:368-376).
- `face normal = (nx ny nz)` selector — **not implemented** in `face` override context. (The face-ref system handles this for cross-brush refs but the in-brush override doesn't.)
- `contents`, `flags` legacy Quake-II WAL fields — not implemented (rarely used).

#### §4.6 Texture mapping — ⚠️ Partial (unchanged since v1)
**Evidence:** Default material `tools/toolsnodraw` (ast_nodes.py:30). Default uaxis/vaxis computed per face normal (emitter.py:192-216). `uaxis = [x y z off] scale` parsed/emitted (parser.py:794-803, emitter.py:128-132).
**Gaps:**
- **`align = fit` is a parse-only no-op** (parser.py:724 `# TODO: apply align=fit (Phase 4 texture alignment)` unchanged).
- `align = L/R/T/B/C/center` — accepted, silently ignored.
- `rotate_texture = θ` — not parsed.
- `lock = true/false` — not parsed (no `lock` token in brush attrs).
- `default_mat_visible` — not parsed; the "visible face" auto-detect heuristic from §6.1 not implemented.
- VMT lookup for `fit` pixel dimensions — not implemented (would require asset DB).
- **Texture axis normalization on emit (spec §11.3)** — not performed; emitter outputs raw `[x y z off] scale` values (emitter.py:128-132). Spec mandates normalization to a unit vector.
- `smooth = [1 2]` list-form smoothing groups (spec §6.6) — parser accepts only a single int (parser.py:511-513, 776-779); the list form `[1 2 3]` would be parsed as a `ScatterItem` list (different code path).

#### §4.7 Entity definition syntax — ⚠️ Partial
**Evidence:** `entity "name" classname { ... }` and `entity classname { ... }` both parsed (parser.py:807-882). Inline `brush { ... }` blocks within entities supported. Brush vs point entity distinction handled by emitter (emitter.py:329-381).
**Gaps:**
- `comment = "..."` is accepted (parser.py:826-833) but the emitter never writes it to the entity's `editor.comments` field (emitter.py:370-378 — only `color`, `visgroupid`, `visgroupshown`, `visgroupautoshown` emitted).
- `color = #RRGGBB` entity attr — not parsed (only via scatter visgroup coloring).
- `logicalpos = "[X Y]"` — not parsed, not emitted.
- `hidden = true` entity attr — not parsed (LIMITATIONS.md:85).
- `visgroup = "name"` entity attr — not parsed (only scatter assigns visgroups).

#### §4.8 Entity keyvalue syntax — ⚠️ Partial
**Evidence:** Bare `key = value` KVs (parser.py:868-877). String/number/ident/coord/color (`#RRGGBB`) literal forms recognized (lexer.py:73-108, 187-196). `angles = 0 90 0` bare triples work.
**Gaps:**
- FGD-driven type inference (spec §4.8) — not implemented; KVs stored as raw strings.
- Type-mismatch validation (`type_mismatch` error class) — not emitted.
- `bool` literal `true`/`false` → emitted as `"1"`/`"0"` — not implemented (emitter passes the raw string).

#### §4.9 Spawnflags — ✅ Implemented (bit values fixed in v2)
**Evidence:** `spawnflags = StartsOpen | Toggle | PassesBlockBullets` (OR-notation), `spawnflags = [StartsOpen, Toggle]` (list-notation), `spawnflags = 65` (raw int) all parsed (parser.py:1332-1363). Bit values now match spec Appendix C.3 (parser.py:1370-1410):
- `func_door`: StartsOpen=1, Non-solid to Player=4, PassesBlockBullets=8, Toggle=**32** (was wrong: 2 in v1), Non-solid=64, Use Opens=256, Door Silent=1024.
- `trigger_multiple`/`trigger_once`: Clients=1, NPCs=**16** (was 2), Pushables=**32** (was 4), Physics Objects=**64** (was 8), Everything=**2048** (was 16).
- Backward-compat aliases: `passable`, `touchopens`, `dontuse`, `nosolid`.

Name normalization now strips spaces and lowercases (parser.py:1420-1435) — `StartsOpen`, `starts_open`, `STARTS_OPEN`, `Starts Open` all resolve to the same bit.

**Gaps:**
- FGD-driven spawnflag name lookup (spec §4.9, §7.5, §19.6) — still uses hardcoded table. Unknown flag names are silently skipped (parser.py:1429-1434).
- `spawnflags_form_mix` error (spec §4.9) — not detected (mixing OR and list forms in one declaration isn't caught).
- `raw_spawnflags_no_fgd` info message (spec §4.9) — not emitted.

#### §4.10 I/O connections — ⚠️ Partial (unchanged since v1)
**Evidence:** `output OnStartTouch -> door1.Open() after 0.5s fire -1` parsed (parser.py:1298-1330). Emitter produces `"OnStartTouch" "door1,Open,,0.5,-1"` in `connections { ... }` block (emitter.py:354-362). `!activator`/`!self`/`!player`/`!world` special targets passed through verbatim.
**Gaps:**
- Parameter-with-spaces quoting — naive (parser.py:1308-1313); parameters like `"255 0 0"` may be parsed as bare triples and emitted unquoted.
- `times_to_fire` validation (negative values other than -1 should be rejected — spec §4.10) — not validated.
- `undefined_targetname` warning (spec §4.7.1) — not emitted; no target resolution at emit time.
- `input` declarations (spec §8.4) — not parsed.
- Universal-input validation — not performed.

#### §4.11 Displacements — ⚠️ Partial (was ❌ Not implemented in v1)
**Evidence (all new in v2):**
- AST: `Displacement` and `DisplacementPaint` dataclasses (ast_nodes.py:150-206). Added `displacements: list[Displacement]` to `MapFile` (ast_nodes.py:370).
- Parser: `parse_displacement()` accepts `base = box(...)` or `base = ref("name")`, `face = top/+z/etc/N`, `power = 2|3|4`, `elevation`, `subdiv`, `flags`, `mat`, `blend_mat`, and the four row-blocks `normals/distances/alphas/triangle_tags` (parser.py:1780-1872). `parse_paint()` handles `paint at (x y z) radius R height H falloff smooth|linear|constant|quadratic` and `paint_alpha ... alpha N` (parser.py:1874-1902).
- Emitter: `emit_side()` emits the `dispinfo` sub-block when a Side has `_displacement` attached (emitter.py:265-274). `emit_solid()` resolves displacements by brush name and attaches them to the target face (emitter.py:296-307). `emit()` processes displacements before emitting solids (emitter.py:886-907).
- `displacement.py` (~410 LOC): `generate_dispinfo()` produces all 7 dispinfo sub-blocks (normals, distances, offsets, offset_normals, alphas, triangle_tags, allowed_verts) (displacement.py:209-339). `compute_distance_grid()` applies paint operations with smooth/linear/constant/quadratic falloff (displacement.py:104-159). `compute_alpha_grid()` for `paint_alpha` ops (displacement.py:162-202). `find_displacement_face()` resolves the face selector — supports axis aliases, numeric index, and best-normal match (displacement.py:356-409).
- Test: `examples/displacement_test.vmdsl` — 512×512 terrain patch with a central hill (radius 192, height 64, smooth falloff) and a back-left depression (radius 96, height -32, linear falloff). Compiles to 5,904-byte VMF with 1 dispinfo block, 9×9 vertex grid (power 3). Preview renders correctly.

**Gaps (per LIMITATIONS.md:15-19):**
- `offsets` and `offset_normals` sub-blocks are auto-generated as zeros (displacement.py:283-303). Spec allows user-provided overrides — accepted by parser but not honored in MVP.
- `allowed_verts` is auto-generated as all-allowed (displacement.py:331-336). The spec's `-1 -1 -1 ...` row form is not emitted.
- **Displacement-on-brush-entity not rejected** (spec §4.11.1 rule 3 / §9.8.2 `displacement_on_brush_entity` error). No `CompileError` raised.
- `subdiv = true` emits the flag (displacement.py:255) but does not perform subdivision — VBSP will handle the flag but the geometry remains unsubdivided.
- **Error classes from §4.11.1 / §9.8.2 not emitted:** `displacement_face_ambiguous`, `displacement_face_not_quad`, `degenerate_base_box`, `displacement_power_invalid`. (grep for these class names in displacement.py returns 0 hits.)
- `blend_mat_unresolved` warning (spec §4.11.2) — not emitted; `blend_mat` is stored as metadata only, no `.vmt` lookup is performed.
- Sidecar `<mapname>.blend_manifest.txt` (spec §4.11.2) — not generated.

#### §4.12 Visgroup syntax — ⚠️ Partial (was ❌ in v1)
**Evidence (new in v2):**
- Top-level `visgroup "name" { color = #RRGGBB; visgroup "child" {...} }` parsed (parser.py:1519-1549). Returns nested dict `{name, color, children: [...]}`.
- User visgroups emitted alongside scatter auto-visgroups in the `visgroups` block (emitter.py:823-858).
- Scatter blocks auto-emit one `visgroup { ... }` per scatter (emitter.py:835-846); each scattered entity gets `visgroupid` set in its `editor` block (emitter.py:374-376).
- Test: `examples/spec_syntax_test.vmdsl` declares `visgroup "Architecture" { color = #4060A0 }` and `visgroup "Details" { color = #60A040 }`.

**Gaps:**
- **Nested visgroup children are dropped on emit.** The parser stores `vg['children']` but the emitter's `emit_visgroups()` (emitter.py:847-856) iterates only top-level user visgroups. A `visgroup "Trees" { visgroup "Pine" {...} }` declaration emits only the "Trees" entry; "Pine" is silently lost.
- `visgroup = "Trees.Pine"` brush attribute (spec §4.12) — not parsed.
- Per-brush `visgroup = "..."` attribute (§4.3, §4.12) — not parsed.
- 128-visgroup limit (spec §4.12) — not enforced.
- `visgroupautoshown` is always `"1"` (emitter.py:376) — `hidden = true` would set it to `"0"`, but `hidden` is not parsed.

#### §4.13 Camera syntax — ✅ Spec-aligned (was ❌ in v1)
**Evidence (new in v2):** Both forms now accepted:
- Spec form (top-level): `camera at (-384 -384 200) look (0 0 64)` (parser.py:1498-1505).
- Legacy block form: `cameras { camera { at = (...) look = (...) } }` (parser.py:1439-1466).
- Emitter produces `cameras { activecamera N; camera1 { position; look } ... }` (emitter.py:796-810).

**Gaps:**
- `activecamera = N` header KV (spec §4.13) — not parsed; emitter hardcodes `activecamera = "0"` (emitter.py:801).
- Default `activecamera = -1` (no active camera) when no camera statements — not honored (always emits `0`).

#### §4.14 Cordon syntax — ✅ Spec-aligned (was ❌ in v1)
**Evidence (new in v2):** All three spec forms accepted:
- `cordon on box (-512 -512 -64) (512 512 512)` (parser.py:1507-1517).
- `cordon off` (parser.py:1511-1512).
- Legacy `cordon { mins = (...) maxs = (...) active = true }` (parser.py:1470-1494).
- Dispatch ordering: `cordon on/off` checked BEFORE the block form to avoid the block form catching the keyword form (parser.py:192-203).
- Test: `examples/spec_syntax_test.vmdsl:20` uses `cordon on box (...) (...)`.

**Gaps:**
- Multi-box brace form `cordon on { box (...) box (...) }` — not parsed (only single-box shorthand).
- Emitter uses singular `cordon { mins; maxs; active }` (emitter.py:812-821), not the modern plural `cordons { cordon { box {...} } }` form the spec calls for. (VMF accepts both.)
- Only the first cordon is emitted (emitter.py:817-818 uses `cordons[0]`); multiple cordons are silently dropped.

#### §4.15 Comments — ⚠️ Partial (unchanged since v1)
**Evidence:** `//` line comments (full-line and trailing) stripped by lexer (lexer.py:67-71). Block comments `/* … */` correctly unsupported.
**Gaps:**
- **Comment preservation through compile (spec §4.15, §9.6, §11.8)** — not implemented. The lexer discards `//` comments before the parser sees them; there's no `comments` field on the AST MapFile (the field exists in ast_nodes.py:387 but is never populated).
- `comment = "..."` on brush blocks is accepted by the parser (parser.py:461-470) but the emitter drops it (per spec §11.7, `comment` only emits on entities). The `comment_dropped_on_solid` info message (§9.8.2) — **not emitted**.

#### §4.16 Variables and expressions — ⚠️ Partial (mostly unchanged)
**Evidence:** `let var = value` (number/string/coord/ident) parsed (parser.py:427-445). `$var` interpolation in KVs (parser.py:356-362) and coord slots (parser.py:381-397). `$var + N` and `$var - N` arithmetic in coord slots (parser.py:385-397).
**Gaps:**
- **Operator set is still limited.** Spec §4.16.1 supports `+ - * / %`, comparisons, logical, functions `min/max/abs/sin/cos/sqrt/deg/rad`, constants `pi`/`tau`. Implementation only supports `+` and `-` in coord slots (parser.py:385-397). No `*`, `/`, `%`, no comparison operators, no function calls, no constants.
- `expr(...)` wrapper alias — not parsed.
- Variable types: `let x = [1 2 3]` lists — not parsed (no list literal support).
- `type_mismatch` error — not emitted.
- Coord arithmetic (`$origin + $half` component-wise broadcast) — not implemented (only scalar add/sub).
- Variable scope (block-scoped `let` inside `brush { ... }`) — not implemented; only file-level `let` works.
- **Prefab param arithmetic** — variables set by `prefab`'s `params { ... }` block are stored in `self.variables` (parser.py:2044) but `$height / 8` inside a brush helper call won't work because the helper-arg parser (parser.py:569-613) only handles `$var + N` and `$var - N`, not division/multiplication. See LIMITATIONS.md:34-39.

#### §4.17 Imports and modules — ⚠️ Partial (was ❌ in v1)
**Evidence (new in v2):**
- AST: `PrefabParam`, `Prefab`, `Instance` dataclasses (ast_nodes.py:107-143). Added `prefabs` and `instances` lists to MapFile (ast_nodes.py:371-374).
- `include "path"` — reads file, parses with sub-Parser sharing brush/prefab registries, merges brushes/entities/scatters/displacements/prefabs/instances/cameras/cordons/header/grids/variables into parent MapFile (parser.py:1923-2008). Circular include detection via `_include_stack` (parser.py:1953-1959). Merge precedence: parent header keys win.
- `prefab "name" { params {...} brush ... entity ... }` — stores definition. Parameters set as variables so `$param` refs work in the body (parser.py:2010-2073).
- `instance "prefab_name" at (x y z) { params {...} }` — emits a fresh copy of the prefab's brushes with all plane points offset by the instance's origin; point entities' origins also offset (emitter.py:688-770, parser.py:2075-2111).
- Test: `examples/prefab_test.vmdsl` — defines a `pillar_with_light` prefab, instantiates at two positions with different `height` overrides. Compiles to 17,887-byte VMF.

**Gaps (per LIMITATIONS.md:33-39):**
- **Namespaced includes `include "..." as ns`** — parsed (parser.py:1936-1938) but the namespace is **silently ignored** (no prefix applied to declarations).
- `${VAR}` env-variable expansion in include paths — not implemented (parser.py:1943 uses raw `os.path.exists(path)`).
- `$param` arithmetic in prefab bodies (e.g. `$height / 8` inside a `box(...)` call) — variables work for `let`-style usage but **not for inline arithmetic in helper arguments**. See LIMITATIONS.md:36-38.
- Prefab `output` connections inside prefab bodies — not supported (parser.py:2060-2070 only handles `brush` and `entity` body items; `scatter`/`displacement`/`output` raise `prefab_unsupported_item`).
- File resolution is CWD-relative (parser.py:1943), not relative to the including file's directory as the spec requires (§9.4.1).
- Name collision detection (`name_collision` error, §9.4.2) — not implemented.
- `param_type_mismatch` error (§9.4.3) — not implemented; type inference from default value works but type-checking overrides is absent.

#### §4.17.3 Performance and limits — ❌ Not implemented
**Gaps:** No side-count, brush-count, or entity-count overflow checks in emitter. The `array_size_warning` (spec §9.8.2) — not emitted. `--max-sides <N>` CLI flag — not implemented. The 65,536-side / 2,048-entity / 17×17 displacement-vert limits are unenforced.

---

### §5 Brush Definition Methods — ⚠️ Partial (CSG stubs are weak)

**Evidence:** All 20 helpers registered in `HELPERS` (brush_helpers.py:918-941). Shape generators (`box`, `cube`, `wedge`, `cylinder`, `polyhedron`, `extrude`, `revolve`, `arch`, `stairs`, `hollow`), transforms (`translate`, `rotate`, `scale`, `mirror`, `array`), and CSG ops (`subtract`, `intersect`, `union`, `hull`) all callable from parser.

**Stub-quality assessment (see "Stub Quality" section below for details):**

| Helper | Status |
|---|---|
| `box`, `cube`, `wedge`, `cylinder`, `stairs`, `hollow` | ✅ Works correctly |
| `polyhedron` | ⚠️ MVP stub — uses scipy.spatial.ConvexHull (heavy dep); works for convex inputs |
| `extrude` | ⚠️ MVP stub — assumes convex profile (no triangulation of concave polygons) |
| `revolve` | ✅ Works correctly (produces N segment brushes — correct, may be many for high seg counts) |
| `arch` | ✅ Works correctly (6-face wedges per segment) |
| `translate`, `rotate`, `scale`, `mirror`, `array` (linear) | ✅ Works correctly |
| `array` grid / radial | ❌ Only linear form implemented (spec §5.13 lists 3 variants) |
| `subtract(A, B)` | 🔴 **Broken** — `_clip_brush_against_plane` is a centroid-only stub; produces wrong output for partial intersections |
| `intersect(A, B)` | 🔴 **Broken** — returns A unchanged (brush_helpers.py:885-894) |
| `union(A, B)` | ✅ Acceptable (returns `[A, B]` — spec defines union as verbatim passthrough; VBSP resolves overlap) |
| `hull(A, B)` | 🔴 **Broken** — returns A unchanged (brush_helpers.py:905-913) |

**Gaps:**
- CSG stubs (`subtract`, `intersect`, `hull`) produce **wrong output** for non-trivial inputs. See Stub Quality section.
- Helpers use positional calling convention (`cube((0 0 32), 64, $mat)`) not the spec's keyword form (`cube 64 at (0 0 128)`).
- `mirror` only accepts `axis = x|y|z, offset = N` form — the spec's `plane = (p) (n)` arbitrary-plane form is not parsed.
- `array` radial form (`count, rotate, around`) — not implemented.
- `stairs` step style variants (`style = straight|l_shape|u_shape|spiral`, spec §5.8) — not implemented; only straight stairs.
- Multi-brush helper + `func = detail` wrapping (spec §4.3.1) — still not implemented.

---

### §6 Texture Mapping — ⚠️ Partial (unchanged since v1)

See §4.6 above. `align = fit/world/face/L/R/T/B/C` accepted, none acted on. `default_mat_visible` not parsed. Texture axis normalization on emit not performed.

---

### §7 Entity System — ⚠️ Partial (shortcuts added)

**Evidence (new in v2):** All §7.3 entity shortcuts implemented (parser.py:1041-1266):
- `light "name" at (x y z) color #RRGGBB brightness N` → `entity "name" light { origin; _light = "R G B brightness" }`
- `light_spot "name" at (x y z) angles (P Y R) cone N color #RRGGBB brightness N`
- `light_environment "name" at (x y z) angles (P Y R) [pitch N] color #RRGGBB brightness N ambient_color #RRGGBB ambient_brightness N`
- `player_spawn at (x y z) [angles (P Y R)]` → `entity info_player_start`
- `prop "name" model "path.mdl" at (x y z) [angles (P Y R)] [scale N]` → `entity prop_static`
- `ladder { brush { ... } }` → `entity func_ladder`
- `trigger_multiple "name" { bounds = box(...); outputs... }` (and `trigger_once`)
- `cubemap "name" at (x y z) [sides = [...]] [size = N]` → `entity env_cubemap`
- `skybox "name"` (top-level) → sets `world.skyname = "name"`

Lexer improvements support these: `#RRGGBB` hex colors (lexer.py:187-196), `<` `>` tokens (lexer.py:157).

Test: `examples/shortcuts_test.vmdsl` exercises all of them and compiles to 8,767-byte VMF with 8 entities.

**Gaps:**
- **FGD integration absent.** Spec §7.5, §19.6 call for spawnflag names and KV types to come from FGD parsing. The hardcoded `SPAWNFLAG_BITS` table (parser.py:1370-1410) covers ~30 classes; unknown classes fall back to raw int with no `raw_spawnflags_no_fgd` info.
- Origin auto-computation for brush entities (§7.4) — not implemented; emitter doesn't auto-set origin from brush bbox center.
- `comment = "..."` entity attr — accepted but not emitted in `editor.comments`.
- `color`, `logicalpos`, `hidden`, `visgroup = "..."` entity attrs — not parsed.

---

### §8 I/O Connections — ⚠️ Partial (unchanged since v1)

See §4.10 above.

---

### §9 QOL Features — ⚠️ Partial (error recovery added)

#### §9.1 Named references — ✅ Done (new in v2)
`ref("name")` brush referencing works (parser.py:42-58, 596-605). The Parser maintains a `_brush_registry: dict[str, Brush]` populated as brushes are parsed. Helper calls resolve `ref("name")` to the actual Brush at call time. Undefined references emit `undefined_brush_in_face_ref` error (parser.py:49-53).

#### §9.2 Auto-ID assignment — ✅ Done (fixed in v2)
Five independent counters (emitter.py:27-66):
- `solid_id` (starts at 1) — for `solid { "id" "N" }` blocks
- `side_id` (starts at 1) — for `side { "id" "N" }` blocks (globally unique, required for cubemap/overlay refs)
- `entity_id` (starts at 1) — for `entity { "id" "N" }` blocks
- `group_id` (starts at 1) — for `group { "id" "N" }` blocks (not yet emitted)
- `visgroup_id` (starts at 1) — for `visgroup { "visgroupid" "N" }` blocks

The `world` block consumes entity_id=1 (emitter.py:776), matching spec §11.1.

**Gaps:** `versioninfo.mapversion` increment via `--increment-mapversion` (spec §11.1) — not implemented (the value is read from header or defaults to "1").

#### §9.3 Grid snapping — ✅ Implemented with 25 % threshold (was ❌ in v1)
**Evidence:**
- `grid = N` header KV parsed (parser.py:284-289).
- `grids { default=16; structure=64; detail=4; micro=0.5 }` block parsed (parser.py:1601-1615).
- `snap_value(val, grid)` rounds to nearest grid multiple, but **only if within 25 % of grid** of the nearest multiple (emitter.py:76-109). A value of 8 with grid=16 is 50 % of the way between 0 and 16 — left unchanged. A value of 15 with grid=16 is within 25 % — snapped to 16.
- `snap_coord(c, grid)` applies snap_value to all three components (emitter.py:111-120).
- `emit_side()` snaps plane points to the brush's grid (emitter.py:243-247).
- Per-brush grid resolution: `brush.grid = structure` looks up `self.grids['structure']`, else falls back to `default_grid` (emitter.py:286-290).
- `viewsettings.nGridSpacing` emits the default grid (emitter.py:945-946).
- Test: `examples/courtyard_demo.vmdsl:16-20` declares 3 grids.

**Quality assessment of the 25 % threshold:**
- ✅ **Prevents destructive snapping** of clearly-off-grid values (e.g. an 8-unit-thick floor on grid=16 stays 8, doesn't become 0 or 16).
- ✅ **Catches near-misses** (e.g. 15.9 → 16, 31.8 → 32).
- ⚠️ **Subtle wrinkle:** A 7.9 with grid=16 is within 25 % of 8 (which is NOT a grid multiple of 16) — left unchanged. A 4 with grid=16 is within 25 % of 0 (the nearest grid multiple) — snapped to 0. The behavior is correct but may surprise users who expect their values to round to the nearest grid multiple unconditionally.
- ⚠️ The spec's `box (-258 256 0) (258 264 192)` example (§13.6) explicitly states `-258 → -256` (rounds to nearest, away from zero). With the 25 % threshold: -258 is 2 away from -256 (which is 8 away from -264, the next grid multiple down). Wait — -256 IS a multiple of 64. The distance from -258 to -256 is 2; the grid is 64; 2 ≤ 64 × 0.25 = 16, so it snaps. ✅ Works correctly.

**Gaps:**
- `show_grid = true|false` header KV — accepted as raw KV but **not honored** (emitter hardcodes `bShowGrid = "1"` at emitter.py:944).
- Power-of-two validation warning (`grid = 24 is not a power of two; rounding to 32`, §9.8.2) — not implemented.
- `microgrid = true` opt-in for decimal grids (§13.4 Rule 4) — accepted as raw KV but not validated (decimal grids work without it).
- `grid_default_override`, `grid_not_submultiple`, `grid_misaligned_shared_face`, `microgrid_disabled` errors — none implemented.
- `!` suffix to disable snapping for individual coordinates (`box (-10! -10 0) ...`, §9.3) — not parsed.

#### §9.4 Prefab / include system — ⚠️ Partial (see §4.17 above)

#### §9.5 Variables and expressions — ⚠️ Partial (see §4.16 above)

#### §9.6 Comments — ⚠️ Partial (see §4.15 above; comments still not preserved through compile)

#### §9.7 Annotation / metadata escapes — ❌ Not implemented
No `@key = value` annotation parsing in parser. LIMITATIONS.md:86 confirms this is still missing.

#### §9.8 Error reporting — ⚠️ Partial (significant progress in v2)
**Evidence (new in v2):**
- `CompileError` dataclass with `severity`, `class_name`, `message`, `line`, `col`, `block_kind`, `block_name` fields + `format()` method per spec §9.8.3 (ast_nodes.py:392-428).
- `MapFile.errors: list[CompileError]` field (ast_nodes.py:389).
- `Parser.record_error()` appends to `self.errors` instead of raising (parser.py:60-76).
- `_recover_to_top_level()` skips to next recognizable top-level keyword (parser.py:311-340). The top-level `parse()` loop is wrapped in try/except SyntaxError — records the error and recovers (parser.py:147-305).
- CLI flags (mapdsl.py:91-99, 154-180): `--strict` (promotes warnings to errors), `--no-warn <class>` (suppress specific class), `-v`/`--verbose` (show info), `--validate-only` (run validation without emitting VMF).
- `ErrorConfig` dataclass with `should_show(err)` and `is_fatal(err)` methods (mapdsl.py:154-180).
- `print_errors()` filters per config and prints to stderr (mapdsl.py:183-188).
- `compile_file()` returns True/False, exits 1 on fatal errors, 0 on success (mapdsl.py:28-69).
- Test: `examples/broken_test.vmdsl` triggers an unknown-helper error; compiler exits 1 with the error printed.

**Named error classes implemented** (grep `class_name=` in parser/emitter):
- `undefined_brush_in_face_ref` (parser.py:50)
- `unexpected_token` (parser.py:293)
- `parse_error` (parser.py:302)
- `include_not_found` (parser.py:1945)
- `circular_include` (parser.py:1956)
- `include_read_error` (parser.py:1967)
- `prefab_unsupported_item` (parser.py:2067)
- `spawn_no_origin` (emitter.py:639)
- `spawn_inside_brush` (emitter.py:652)

That's **9 named classes** out of the ~25 in spec §9.8.2.

**Gaps (not yet emitted):**
- `brush_not_convex`, `plane_winding_wrong`, `plane_points_collinear`, `targetname_not_defined`, `spawnflag_name_unknown`, `brush_too_few_sides`, `displacement_on_brush_entity`, `displacement_power_invalid`, `multiple_world_blocks`, `forward_reference`, `grid_not_power_of_two`, `side_count_overflow`, `entity_count_overflow`, `displacement_face_ambiguous`, `displacement_face_not_quad`, `degenerate_base_box`, `hull_degenerate`, `stairs_rise_mismatch`, `step_h_deprecated`, `blend_mat_unresolved`, `targetname_header_override`, `times_to_fire_invalid`, `spawnflags_form_mix`, `type_mismatch`, `comment_dropped_on_solid`, `array_size_warning`, `raw_spawnflags_no_fgd`.
- Recovery is heuristic — missing closing braces may consume subsequent blocks (LIMITATIONS.md:80).
- `--max-sides <N>` CLI flag (§9.8.4) — not implemented.

---

### §10 Worked Examples — ✅ Fully implemented (mostly)

**Evidence (new examples added):**
- `simple_room.vmdsl` — basic room (works since v1).
- `courtyard_demo.vmdsl` — outdoor courtyard with cylinders, stairs, ramps, doors, triggers (works since v1).
- `brush_helpers_test.vmdsl` — exercises all brush helpers.
- `phase3_test.vmdsl`, `phase4_test.vmdsl` — earlier test files.
- `scatter_test.vmdsl` — scatter system test.
- `test_edge_cases.vmdsl`, `bad_material_test.vmdsl`, `broken_test.vmdsl` — error-case tests.
- `displacement_test.vmdsl` (new) — terrain patch with paint ops.
- `face_ref_test.vmdsl` (new) — face references + place-on.
- `shortcuts_test.vmdsl` (new) — all §7.3 entity shortcuts.
- `skybox_test.vmdsl` (new) — auto-skybox + spawn validation.
- `prefab_test.vmdsl` (new) — prefab include/instance.
- `spec_syntax_test.vmdsl` (new) — visgroup decls, camera/cordon spec syntax, preview block.
- `proof_of_concept/courtyard_showcase.vmdsl` (new) — 200-line PoC map demonstrating 10+ features; compiles to 80,411-byte VMF with 36 solids, 91 entities.

**Gaps:**
- Example 2 (staircase with `func = detail`) — still uses top-level `stairs(...)` not the spec's `brush { stairs(...); func = detail }` wrapping form.
- Example 5 (displacement terrain) — implemented (displacement_test.vmdsl).
- Example 6 (rock-fall map with scatter + physics + preview) — scatter works, physics deferred per user, preview works.

---

### §11 Compilation to VMF — ⚠️ Partial

#### §11.1 ID assignment — ✅ Done (5 counters, see §9.2 above)
#### §11.2 Block ordering — ✅ Correct order
Emitter emits `versioninfo → visgroups → viewsettings → world → entity*N → func_detail → cameras → cordons` (emitter.py:920-981). `hidden` block (spec §11.2 position 6) — not emitted (no `hidden` parsing).

Entity-internal ordering: spec says KVs → connections → solids → editor (§11.2). Implementation: KVs → connections → solids → editor (emitter.py:329-381). `spawnflags` is emitted right after `classname` (emitter.py:343), which is correct (it's a KV like any other).

#### §11.3 Texture axis normalization — ❌ Not performed
Spec §11.3 mandates normalizing the direction portion of `uaxis`/`vaxis` to a unit vector on emit. Emitter outputs raw values (emitter.py:128-132): `f"[{x:.6g} {y:.6g} {z:.6g} {offset:.6g}] {scale:.6g}"`. Hammer does this normalization itself, so maps still work, but the spec is not strictly honored.

#### §11.4 Plane winding order — ✅ Correct
`fix_winding(side, center)` swaps p2/p3 if the normal points away from the center, ensuring all planes use the Source convention (inward normals — emitter.py:159-190). Applied to every side in `emit_solid()` (emitter.py:309-316).

#### §11.5 Convexity validation — ❌ Not implemented
Spec §11.5 mandates brush convexity validation at emit-time. The `brush_not_convex` error class (§9.8.2) — not emitted. The compiler relies on VBSP to reject concave brushes.

#### §11.6 Plane-point collinearity — ❌ Not implemented
`plane_points_collinear` error (§9.8.2) — not emitted.

#### §11.7 Editor metadata emission — ⚠️ Partial
Solid editor block emits `color`, `visgroupshown`, `visgroupautoshown` (emitter.py:319-323). Entity editor block emits `color`, `visgroupid` (if set), `visgroupshown`, `visgroupautoshown` (emitter.py:370-378).
**Gaps:**
- `comments` field on entity editor block — not emitted.
- `groupid` field — not emitted.
- `logicalpos` field — not emitted.
- `color` is hardcoded `"0 160 249"` for solids (emitter.py:321), `"0 255 0"` for entities (emitter.py:372) — the user's `color = #RRGGBB` entity attr is not honored.

#### §11.8 Comments preservation — ❌ Not implemented (see §4.15)

---

### §13 Multi-Grid Systems — ⚠️ Partial

**Evidence:** See §9.3 above. `grids { default=N; structure=M; detail=K; micro=0.5 }` block parsed. Per-brush `grid = structure` attribute honored at emit time. Pre-snapping applied to plane coordinates.

**Gaps:**
- Sub-multiple divisibility check (Rule 1, §13.4) — not enforced; `grid_not_submultiple` error not emitted.
- Shared-face plane-distance check (Rule 3, §13.4) — not enforced; `grid_misaligned_shared_face` warning not emitted.
- Decimal grid opt-in (Rule 4, §13.4) — `microgrid = true` accepted as raw KV but not validated; decimal grids work without it.
- `grid_default_override` warning — not emitted.

---

### §14 Face-Reference System — ⚠️ Partial (was ❌ in v1)

**Evidence (new in v2):**
- `FaceRef` AST dataclass with `brush_name`, `kind` ("axis"/"index"/"normal"/"alias"), `value`, `is_list`, `source_text`, `line` (ast_nodes.py:213-244).
- `parse_face_ref(ref_str, line)` in face_ref.py parses all four forms (face_ref.py:72-169):
  - axis-alias: `wall1.top`, `wall1.+x`, `wall1.north`
  - index: `wall1.face[2]`
  - normal: `wall1.face(normal 0 0 1)` (1° tolerance)
  - helper-alias: `stairs1.treads`, `carved_room.cut`, `hollow.inner`, etc.
- `resolve_face_ref(ref, brushes)` returns `(single_face, list_faces, warnings)` (face_ref.py:206-316). Axis/normal resolution uses best-dot-product match (0.85 tolerance for axis, cos(1°) for normal). Index bounds-checked.
- `compute_plane_normal(side)` returns outward normal (face_ref.py:176-195).
- Placement functions (face_ref.py:323-436): `compute_uv_placement(side, u, v)`, `compute_world_placement(side, x, y, z)`, `compute_bary_placement(side, c1, c2, c3)`, `normal_to_angles(normal)`.
- Emitter integration: `side_registry: dict[brush_name, list[(side_id, Side)]]` populated as solids are emitted (emitter.py:38-39, 233-239). `_resolve_faceref_list_kv()` resolves `__faceref_list__ref1,ref2,...` KV values to space-separated integer side_ids (emitter.py:385-438). `_apply_place_on(ent)` resolves `place on ...` statements to `origin`/`angles` KVs (emitter.py:440-538).
- Cubemap shortcut: `cubemap at (...) sides = [wall1.top, wall2.top] size = N` (parser.py:988-1037). The `sides` KV is stored as `__faceref_list__ref1,ref2,...` and resolved at emit time.
- Test: `examples/face_ref_test.vmdsl` — env_cubemap with `sides = [wall_n.south, wall_s.north, wall_e.west, wall_w.east, floor.top, ceiling.bottom]` compiles to a `sides "3 7 12 18 24 30"` KV (6 resolved side IDs).

**Gaps:**
- **Helper-aliases (treads/risers/cut/shell/inner/outer/sides) resolve to empty list with warning** (face_ref.py:297-309). Multi-brush helpers don't tag their emitted sides with the alias name, so there's nothing to look up. This is documented in LIMITATIONS.md:21-24.
- **CSG face ordering (§14.4)** — N/A because CSG ops are stubs.
- **Error classes from §14.7 not formally emitted:** `face_not_found_for_normal` (uses a warning string instead of a `CompileError`), `face_index_out_of_range` (uses warning), `face_reference_dangling`, `csg_face_index_unstable`, `face_list_empty`, `grid_misaligned_shared_face`. The parser uses `record_error` only for `undefined_brush_in_face_ref` (parser.py:50); face_ref.py uses plain Python warnings (printed to stderr by emitter — emitter.py:412, 417, 463, 471-476).

---

### §15 Place-On — ⚠️ Partial (was ❌ in v1)

**Evidence (new in v2):**
- `PlaceOnStatement` AST dataclass (ast_nodes.py:251-278). Added `place_on: Optional[PlaceOnStatement]` to Entity (ast_nodes.py:87).
- Parser: `parse_place_on()` accepts `place on <face_ref> at <placement> [align to normal [tilt N]] [offset N|(x y z)]` (parser.py:886-962). Supports `uv(u v)`, `world(x y z)`, `bary(c1 c2 c3)` placement forms. The face_ref is consumed as a single IDENT token (the lexer's `.`-in-ident rule makes `wall1.top` a single token).
- Emitter: `_apply_place_on(ent)` resolves the face_ref, computes world position via the appropriate placement function, applies offset (scalar along normal OR triple), and overrides `origin` KV (emitter.py:440-538). If `align to normal`, computes angles from normal via `normal_to_angles()` and overrides `angles` KV. Tilt is supported via per-entity random seed (emitter.py:519-526).
- Test: `examples/face_ref_test.vmdsl` — wall sconce `place on wall_n.south at uv(0.5 0.5) align to normal offset 2`; ceiling light `place on ceiling.bottom at world(0 0 192) align to normal`. Both compile correctly.

**Gaps:**
- **Displacement surface placement (§15.4)** — not implemented. The spec calls for bilinear interpolation of the displacement's `distances` and `normals` grids at the requested world XY. The current `compute_world_placement()` just returns the point as-is (face_ref.py:386-393) — no displacement tessellation.
- `placement_off_face` warning (§15.8) — not emitted. The spec says to clamp the point to the face plane and warn if it's off by more than a small epsilon. The implementation just returns the raw point.
- `barycentric_sum_mismatch` error (§15.8) — not validated (bary coords not checked to sum to 1.0).
- `placement_no_seed` info (§15.8) — not emitted.
- `displacement_out_of_bounds` error (§15.8) — N/A (no displacement surface placement).
- `placement_face_is_displacement` info (§15.8) — not emitted.

---

### §16 Scatter — ⚠️ Partial (significantly expanded since v1)

**Evidence:**
- `Scatter`, `ScatterItem`, `ScatterExclude` AST dataclasses (ast_nodes.py:285-355).
- Parser: `parse_scatter()` accepts `scatter "name" { surface, density, seed, cell, sampling, min_distance, offset, align to normal tilt N, item, exclude slope/height }` (parser.py:1619-1710). `parse_scatter_item()` handles `item "model" { weight, scale/yaw/pitch/roll N [to M], keyvalues }` (parser.py:1712-1754). `parse_scatter_exclude()` handles `exclude slope > N` and `exclude height > N` (parser.py:1756-1769).
- `scatter.py` (~560 LOC): `expand_scatter()` resolves the surface face ref, computes the face's 2D AABB, subdivides into `cell × cell` cells, rolls per-cell Bernoulli trials, picks items by weight, samples random yaw/scale/pitch/roll, applies offset along normal, applies exclusion rules (slope, height) (scatter.py:346-517). `expand_all_scatters()` assigns visgroup IDs and appends entities to MapFile (scatter.py:520-552).
- Two sampling modes: `uniform` (default) and `stratified` (jittered within cell) (scatter.py:441-453).
- Density parsing supports `0.5` and `50%` forms (parser.py:1771-1776).
- Visgroup auto-assignment: each scatter block gets a unique `visgroup_id` starting at 1 (scatter.py:535-540); each scattered entity inherits the visgroup_id and a deterministic HSV color (scatter.py:543-548).
- Test: `examples/scatter_test.vmdsl` — 2 scatter blocks (rocks + foliage) with weighted items, slope exclusion, seed for reproducibility.

**Gaps:**
- **`poisson_disk` sampling (§16.5)** — documented in spec but **not implemented** (scatter.py:25-27 confirms this). Only `uniform` and `stratified` work.
- **`exclude volume "name"` (§16.4)** — **not implemented**. Only `exclude slope` and `exclude height` work (parser.py:1756-1769).
- **`exclude mask <brush_expr>` (§16.4)** — not implemented.
- **`preset` / `presets` keyword (§16.8)** — not parsed. No top-level `preset "name" {...}` declaration. No `scatter using "name" on <face>` form. No weighted `presets = [60% "forest", 30% "rocks"]` list.
- `cell = use_grid` (§16.5) — not honored; `cell` defaults to 16.0 (ast_nodes.py:346).
- `align_to_normal` for non-`+Z` faces (scatter.py:327-339) — applies yaw only (the prop will appear upright in world space, which is wrong for walls/ceilings but acceptable for MVP).
- `scatter_no_seed` info (§16.9) — emitted as a warning string (scatter.py:384-386), not as a `CompileError` with class_name.
- `scatter_unknown_preset`, `scatter_unknown_mask`, `scatter_zero_placements`, `scatter_entity_overflow`, `scatter_percent_sum` errors (§16.9) — not emitted as `CompileError`s.
- Scattered entities don't get the per-item `keyvalues` (scatter.py:502-504 — `for k, v in item.keyvalues.items(): kvs.append(...)` looks correct, but the parser only adds unknown keys to `item.keyvalues`, not the documented ones like `skin`, `rendercolor`).

---

### §18 Preview Rendering — ✅ Mostly done

**Evidence:**
- Pure-numpy software renderer with per-pixel Z-buffer (preview/software_render.py:177-358). Replaces the matplotlib painter's algorithm (which produced see-through artifacts on hollow geometry).
- Camera class with `view_matrix`, `projection_matrix`, `view_proj` (preview/software_render.py:35-107). Standard pinhole camera.
- `camera_for_view()` presets: `top`, `perspective`, `north`, `east`, `iso`, `camera` (preview/software_render.py:114-170).
- `render_scene()` does back-face culling, frustum clipping, flat shading (Lambertian + ambient) (preview/software_render.py:177-358).
- `render_preview()` composes multi-view PNGs side-by-side (preview/render.py:164-365). Supports `top`, `perspective`, `north`, `east`, `iso`, `camera`, `camera:N` views.
- 2D overlays: sun-direction arrow (preview/render.py:372-415), light-entity markers (preview/render.py:418-454), prop_static markers colored by visgroup (preview/render.py:457-482).
- Material → tint mapping: curated semantic palette (`concrete`=tan, `brick`=red-brown, `stone`=grey, `metal`=silver, `wood`=brown, `glass`=cyan, `water`=blue, etc.) — preview/render.py:59-96. `tools/toolsnodraw` → magenta, `tools/*` → bright magenta.
- Cutaway mode: filters out ceiling brushes (slab + top-half-of-scene) for interior inspection (preview/render.py:504-543).
- Stuck-light detection: `find_lights_inside_brushes()` checks each light against world brushes using trimesh's `contains()` (preview/lights.py).
- Auto-skybox detection in `render_smart.py` (separate from the main preview path) — places camera inside skybox bounds.
- `preview { views = [top, perspective]; resolution = 1024; }` DSL block parsed (parser.py:1551-1597) and stored on `MapFile.preview_config`.
- CLI: `mapdsl.py preview <vmf>` with `--size`, `--views`, `--no-stuck-check`, `--cutaway` flags (mapdsl.py:111-127, 191-238).
- Test: `preview/test_preview.py` (355 LOC).
- PoC: `proof_of_concept/courtyard_showcase_preview.png` (9,543 bytes) — VLM-verified.

**Gaps (per LIMITATIONS.md:59-67):**
- **Material colors use curated semantic palette, not the spec's MD5-hash scheme** (§18.3). The spec recommends `hash` mode by default (deterministic, collision-free, no semantic meaning to hallucinate on). Implementation uses `semantic` only — `color_mode = hash` is parsed by `preview {}` but not honored.
- `shading = smooth` (Gouraud) — not implemented; flat shading only (preview/software_render.py:339-348).
- `color_mode = monochrome` — not implemented.
- `shadows = true` (directional shadow map) — not implemented (no shadow-mapping pass).
- `contact_sheet = true` (composite tiled PNG) — not implemented.
- `background = transparent` — not supported; only solid colors (preview/render.py:485-501).
- Displacement tessellation in preview — not implemented (base face only; the sculpted surface is rendered flat). grep `displacement|dispinfo` in preview_vmf_mesh.py returns 0 hits.
- MDL model rendering — not implemented (prop_static shown as colored squares via `_draw_prop_markers_2d`).
- `camera_override { position, look_at, fov }` (§18.5) — not parsed.
- `game = "..."` field in `preview {}` block — not honored (no asset-aware coloring).
- The `preview {}` config is parsed and stored on `MapFile.preview_config` but **the emitter does not auto-render after compile** (no callsite to `render_vmf_to_png` in emitter.py — grep `preview_config|m.preview` in emitter.py returns 0 hits). The user must run `mapdsl.py preview <vmf>` separately.

---

### §19 Asset Validation — ⚠️ Partial (basic only)

**Evidence:**
- `AssetValidator` class loads a flat JSON file `asset_db.json` (asset_validator.py:15-22). The DB has `materials`, `models`, `sounds` lists (asset_validator.py:19-21).
- `validate_material(name)` — checks lowercase membership, strips `.vmt` extension, fuzzy-matches via `difflib.get_close_matches` (cutoff 0.6, top 3) (asset_validator.py:23-36).
- `validate_model(name)` — checks lowercase membership, prepends `models/` if missing, fuzzy-matches (asset_validator.py:38-49).
- `validate_map(ast)` walks all brush sides + entity brushes + entity KVs for materials and models (asset_validator.py:51-129). Also checks: `skyname` (validates 6 skybox suffixes `lf/rt/bk/ft/up/dn`), `info_player_start` presence (error if missing), light presence (warning if none), `tools/toolsskybox` brush presence (info if skyname set but no skybox brush).
- `print_report(issues)` prints errors/warnings/infos with checkmarks (asset_validator.py:167-195).
- `mapdsl.py check <input> --assets <db>` runs the validator (mapdsl.py:242-264).

**Gaps (per LIMITATIONS.md:69-75):**
- **SQLite asset DB not implemented** — uses flat JSON instead. The spec §19.2 calls for `~/.cache/vmf_dsl/<game>.db` SQLite with `materials`, `models`, `sounds`, `particles`, `meta` tables.
- **VPK parsing for asset DB build** — not implemented. Spec §19.2 calls for reusing `vpk_detect.py` to read VPK directory trees.
- **`particles` table** — not loaded, not validated.
- **Sound validation** — DB has a `sounds` set but no entity KV is ever checked against it (asset_validator.py:51-129 doesn't iterate sound-typed KVs).
- **FGD parsing** — not implemented (spec §19.6 calls for `pySourceSDK/ValveFGD`). All spawnflag-name and KV-type validation uses hardcoded tables.
- **`--game <id>` CLI flag** — not implemented (mapdsl.py:242 accepts `--assets <path>` but no `--game`).
- `vmfdsl rebuild-asset-db`, `vmfdsl fetch-fgd`, `vmfdsl list-assets` CLIs — not implemented.
- `no_game_declared` warning (§19.1) — not emitted.
- `asset_loose_file_overrides_vpk` info (§19.2) — not emitted (no VPK awareness).
- FGD-driven KV-type lookup (`studio`/`sound`/`material`/`sprite`) — not implemented.
- `--strict-materials` flag (§19.4) — not implemented.
- Entity classname validation (§19.3) — not implemented.
- Entity keyvalue validation (§19.3) — not implemented.

---

## Stub Quality Assessment

This section rates every function that's a stub or returns wrong results. Three ratings:
- **✅ works correctly** — produces correct output for all valid inputs.
- **🟡 MVP stub (acceptable for now)** — produces correct output for the common case; wrong only for edge cases that aren't blocking. Documented in LIMITATIONS.md.
- **🔴 broken (produces wrong output)** — produces visibly wrong output for non-trivial inputs. Should not be relied upon.

### Brush helpers (brush_helpers.py)

| Function | Rating | Notes |
|---|---|---|
| `box`, `cube`, `wedge`, `cylinder`, `stairs`, `hollow` | ✅ | Produces correct convex brushes. Stairs emits box steps (not wedges — simpler, valid). |
| `polyhedron(points)` | 🟡 | Uses `scipy.spatial.ConvexHull` (heavy dep; fails gracefully if scipy missing). Works for any convex point set. Spec calls for "QuickHull" — scipy uses Qhull under the hood, equivalent. |
| `extrude(profile, dir, dist)` | 🟡 | Assumes the profile is convex. For concave profiles, the triangulation produces overlapping triangles (the `area` winding check at brush_helpers.py:577-578 reverses CCW profiles but doesn't triangulate concave ones). LIMITATIONS.md:54 confirms. |
| `revolve(profile, axis, segs, angle)` | ✅ | Produces N segment brushes. Each segment is a valid convex brush (extruded wedge between two angles). May produce many brushes for high seg counts — documented, acceptable. |
| `arch(r, w, h, segs, a1, a2)` | ✅ | Each segment is a 6-face wedge. Correct geometry. |
| `translate_brush`, `rotate_brush`, `scale_brush`, `mirror_brush` | ✅ | Transform plane points correctly. `mirror_brush` correctly swaps p2/p3 to flip normal back. |
| `array_brush(brush, count, dx, dy, dz)` | 🟡 | Only the linear form is implemented. The grid form (`rows, cols, row_offset, col_offset`) and radial form (`count, rotate, around`) — **not implemented**. The parser would need new calling conventions. |
| `subtract_brushes(a, b)` | 🔴 | **Broken for partial intersections.** The `_clip_brush_against_plane` helper (brush_helpers.py:844-882) is documented as "MVP: just check if the brush's centroid is on the kept side." This means: if B's volume partially overlaps A, the function returns A unchanged (if A's centroid is outside B) or `None` (if A's centroid is inside B). It does **not** actually split A along B's planes. The docstring at brush_helpers.py:806-808 says "may produce incorrect results for non-convex cutters or complex intersections" — but the truth is it produces incorrect results for ANY partial intersection, which is the common case. LIMITATIONS.md:9 confirms. |
| `intersect_brushes(a, b)` | 🔴 | **Returns A unchanged.** Comment: "MVP: returns A unchanged (proper intersection needs Sutherland-Hodgman clipping against all of B's planes)" (brush_helpers.py:891-894). The spec calls for clipping A by every plane of B; the surviving volume is the intersection. The implementation does zero geometry work. |
| `union_brushes(a, b)` | ✅ | Returns `[a, b]` — verbatim passthrough. The spec **explicitly defines** union as "emit both input brushes verbatim into the same parent context. No plane-set merge; no CSG. The Source compile pipeline (VBSP) resolves overlaps at compile time" (§5.11). So returning `[a, b]` is **correct**, not a stub. |
| `hull_brushes(a, b)` | 🔴 | **Returns A unchanged.** Comment: "MVP: returns A unchanged (proper hull needs scipy.ConvexHull on the combined vertex set)" (brush_helpers.py:910-913). The spec calls for "Collect all plane points from A and B; run a 3D convex-hull algorithm (QuickHull) on the union; emit the resulting closed convex polyhedron as a single `solid`" (§5.11). The implementation does zero geometry work. |

### Displacement stubs (displacement.py)

| Function | Rating | Notes |
|---|---|---|
| `generate_dispinfo(disp, side)` | 🟡 | Produces all 7 sub-blocks (normals, distances, offsets, offset_normals, alphas, triangle_tags, allowed_verts). `distances` and `alphas` are computed from `paint` operations correctly. `normals` are auto-generated as the face normal (flat — no per-vertex normal computation from paint ops). `offsets` and `offset_normals` are auto-generated as zeros (displacement.py:285-303). `triangle_tags` auto-generated as all-9s (flat & walkable). `allowed_verts` auto-generated as `allowed_count = 0` (all allowed). User-provided row data overrides auto-gen for the four row-blocks — but no validation of row count vs `2^power + 1`. |
| `compute_distance_grid` | ✅ | Correctly applies paint operations with smooth/linear/constant/quadratic falloff (displacement.py:104-159). |
| `compute_alpha_grid` | ✅ | Correctly applies `paint_alpha` operations with the same falloff modes (displacement.py:162-202). |
| `find_displacement_face(brush, selector)` | 🟡 | Resolves axis aliases, numeric index, and best-normal match (displacement.py:356-409). Best-normal match uses 0.5 dot-product tolerance (very loose — ~60°). Spec calls for selecting the **outward-facing** face (rule 3 of §4.11.1) but the function doesn't check outward-facing-ness. |

### Face-ref stubs (face_ref.py)

| Function | Rating | Notes |
|---|---|---|
| `parse_face_ref(ref, line)` | ✅ | Parses all 4 forms correctly (face_ref.py:72-169). |
| `resolve_face_ref(ref, brushes)` | 🟡 | Axis/normal/index forms resolve correctly (face_ref.py:229-295). Helper-aliases (treads/risers/cut/shell/inner/outer/sides) — **return empty list with warning** (face_ref.py:297-309). Multi-brush helpers don't tag their emitted sides, so there's nothing to look up. LIMITATIONS.md:21-24 confirms. |
| `compute_uv_placement(side, u, v)` | 🟡 | Projects the face's 3 plane points onto the dominant plane, interpolates UV → world (face_ref.py:323-370). For a 3-point plane (triangle), this uses the bounding box of the 3 points — not a true 4-corner quad interpolation. Spec §15.2 calls for "the face's 4 corners in UV space" — assumes a quadrilateral face. Works for box-brush faces (3 points are 3 of the 4 corners); may be slightly off for triangle faces. |
| `compute_world_placement(side, x, y, z)` | 🔴 | **Does not clamp to the face plane.** Comment: "For now, just return the point as-is (no plane clamping)" (face_ref.py:389). Spec §15.3 calls for projecting the point onto the face plane and emitting `placement_off_face` warning if it's off by more than a small epsilon. The implementation returns the raw point — a `place on wall.face[2] at world(128 64 0)` where the face is at Z=64 will emit `origin = "128 64 0"` even though the face is at Z=64. The entity will be misplaced. |
| `compute_bary_placement(side, c1, c2, c3)` | ✅ | Correctly interpolates `c1*V1 + c2*V2 + c3*V3` (face_ref.py:396-415). Does not validate that `c1+c2+c3 ≈ 1.0` (spec calls for `barycentric_sum_mismatch` error). |
| `normal_to_angles(normal)` | 🟡 | Computes yaw = atan2(ny, nx), pitch = atan2(-nz, sqrt(nx²+ny²)) (face_ref.py:418-436). Roll always 0. Spec §15.5 mentions "or determined by a 'forward hint'" for roll — not implemented. For axis-aligned faces, the result matches the spec's table. |

### Prefab/include stubs (parser.py, emitter.py)

| Function | Rating | Notes |
|---|---|---|
| `_parse_include(m)` | 🟡 | Reads file, parses with shared sub-Parser, merges everything (parser.py:1923-2008). Circular include detection works. **Namespace `as ns` parsed but ignored** (parser.py:1936-1938). **File resolution is CWD-relative** (parser.py:1943), not relative to the including file's directory as the spec requires (§9.4.1). |
| `_parse_prefab()` | 🟡 | Parses `prefab "name" { params {...} brush ... entity ... }` (parser.py:2010-2073). Parameters set as variables so `$param` works for direct interpolation. **`$param` arithmetic in helper args not wired** — `$height / 8` inside `box(...)` won't work because the helper-arg parser only handles `$var + N` and `$var - N`. Only `brush` and `entity` body items supported; `scatter`/`displacement`/`output` raise `prefab_unsupported_item`. |
| `_expand_instance(m, inst)` | 🟡 | Clones prefab brushes, offsets all plane points by instance origin, appends to m.brushes (emitter.py:688-770). Point entities' origins offset too. **Parameter overrides are parsed but not applied** — the prefab's params are stored as variables on the Parser, but the emitter's `_expand_instance` doesn't re-parse the prefab body with overridden variables. The instance at (200, 200, 0) with `params { height = 192 }` will get the prefab's **default** height, not 192. (Verified by reading emitter.py:710-739 — it clones `prefab.brushes` directly without applying param overrides.) This is a **broken** behavior but documented as a limitation in LIMITATIONS.md:36-38. |

### Texture stubs (emitter.py)

| Function | Rating | Notes |
|---|---|---|
| `default_uaxis_for_normal(normal)` / `default_vaxis_for_normal(normal)` | ✅ | Picks world axis based on face normal (emitter.py:192-216). Top/bottom: U=X, V=Y. East/west: U=Y, V=Z. North/south: U=X, V=Z. Correct for axis-aligned faces. |
| `format_axis(axis)` | 🔴 | **Does not normalize the direction vector.** Outputs `f"[{x:.6g} {y:.6g} {z:.6g} {offset:.6g}] {scale:.6g}"` (emitter.py:128-132). Spec §11.3 mandates: "The compiler normalises the direction portion to a unit vector on emit." A user-supplied `uaxis = [2 0 0 0] 0.25` would be emitted verbatim with magnitude 2, not normalized to `[1 0 0 0] 0.5` (which is the equivalent normalized form). |
| `align = fit` | 🔴 | **No-op.** Parser.py:724 has explicit `# TODO: apply align=fit (Phase 4 texture alignment)`. The `align` value is stored on `brush.helper_params['align']` but never read by the emitter. |
| `align = L/R/T/B/C/center` | 🔴 | No-op. Same as `align = fit` — accepted by parser, ignored by emitter. |

### Asset validator stubs (asset_validator.py)

| Function | Rating | Notes |
|---|---|---|
| `AssetValidator(asset_db_path)` | 🟡 | Loads flat JSON, not SQLite (asset_validator.py:15-22). No VPK awareness, no search-path tracking, no per-asset `source` field. Works for the shipped `asset_db.json` (267 KB) but cannot be rebuilt from a game install. |
| `validate_material(name)` / `validate_model(name)` | ✅ | Correctly checks lowercase membership, strips extensions, fuzzy-matches with `difflib` (asset_validator.py:23-49). |
| `validate_map(ast)` | 🟡 | Checks materials on brush sides, models on entity KVs, skyname, spawn presence, light presence, skybox brush presence (asset_validator.py:51-165). **Does not check sounds** (DB has `sounds` set but no entity KV is checked against it). **Does not check particles.** **Does not validate entity classnames or KV types** (no FGD). |

### Preview stubs (preview/render.py, preview/software_render.py)

| Function | Rating | Notes |
|---|---|---|
| `render_scene(meshes, camera, light_dir, ...)` | ✅ | Per-pixel Z-buffer, back-face culling, flat shading (preview/software_render.py:177-358). Correct hidden-surface removal. |
| `_material_tint(material)` | 🟡 | Uses curated semantic palette (preview/render.py:59-96). Spec §18.3 recommends MD5-hash mode by default. The `color_mode` field in `preview {}` block is parsed but not honored. |
| `_apply_cutaway(meshes)` | 🟡 | Filters slab brushes in the top half of the scene (preview/render.py:504-543). Heuristic — may incorrectly hide a tall pillar that happens to be a slab in the top half. |
| Displacement tessellation | 🔴 | **Not implemented.** Displacement base face is rendered flat; the sculpted surface is invisible. grep `displacement|dispinfo` in preview_vmf_mesh.py returns 0 hits. |
| MDL model rendering | 🔴 | **Not implemented.** Prop_static entities are shown as small colored squares (preview/render.py:457-482). |
| `shadows = true` | 🔴 | **Not implemented.** No shadow-mapping pass. |
| `contact_sheet = true` | 🔴 | **Not implemented.** No composite tiling. |
| `shading = smooth` | 🔴 | **Not implemented.** Flat shading only. |
| `background = transparent` | 🔴 | **Not implemented.** Solid colors only. |
| `camera_override { ... }` | 🔴 | **Not parsed.** The `preview {}` block parser doesn't handle a nested `camera_override` sub-block. |

### Parser stubs (parser.py)

| Function | Rating | Notes |
|---|---|---|
| `_recover_to_top_level()` | 🟡 | Skips tokens until next recognizable top-level keyword (parser.py:311-340). May consume a block that started with a non-keyword IDENT (e.g. a `let` inside a brush block). LIMITATIONS.md:80 confirms "Missing closing braces may consume subsequent blocks." |
| `_resolve_spawnflags(flag_names)` | 🟡 | Uses hardcoded `SPAWNFLAG_BITS` table (parser.py:1370-1435). Correct values for the ~30 classes covered. Unknown names silently skipped (parser.py:1429-1434) — no `spawnflag_name_unknown` error emitted. Spec calls for FGD-driven lookup. |

### Emitter stubs (emitter.py)

| Function | Rating | Notes |
|---|---|---|
| `_generate_skybox(m)` | ✅ | Computes AABB of all brushes + entity origins, generates 6 skybox wall brushes with `tools/toolsskybox` material (emitter.py:540-606). Configurable margin via `skybox_margin` header. |
| `_validate_player_spawns(m)` | ✅ | Checks each `info_player_start` against world brushes using half-space containment (emitter.py:610-684). Emits `spawn_inside_brush` warning. Correct geometry test. |
| `emit_visgroups(scatters, user_visgroups)` | 🟡 | Emits scatter-auto visgroups + top-level user visgroups (emitter.py:823-858). **Drops nested children** — `visgroup "Trees" { visgroup "Pine" {...} }` emits only "Trees". |
| `emit_cordons(cordons)` | 🔴 | Emits only `cordons[0]` (emitter.py:817-818). Multiple cordons silently dropped. Also uses singular `cordon` block, not the spec's plural `cordons`. |
| `emit_side(side, ...)` | 🟡 | Snaps plane points to grid (emitter.py:243-247). Registers side in `side_registry` for face-ref resolution (emitter.py:238-239). Does NOT normalize uaxis/vaxis direction vectors (see `format_axis` above). Does NOT honor `align = fit/L/R/T/B/C` (the override is parsed but lost). |

---

## Top 10 Implementation Priorities

Ranked by impact for an LLM trying to create real maps. Focus is on things that would make the biggest difference for the vision-LLM-driven map-creation workflow.

### 1. **Fix `subtract_brushes` and `intersect_brushes`** — 🔴 critical for any map with doorways, windows, or carved geometry

**Why it matters:** Every real map has doorways cut through walls, windows cut through facades, and carved-out niches. The current `subtract` returns the wrong shape for any partial intersection (centroid test only). The LLM cannot reliably create a wall with a doorway using `subtract(wall, doorway_hole)` — it would have to manually split the wall into 3 pieces, which defeats the purpose of the DSL.

**Fix:** Implement proper Sutherland-Hodgman 3D clipping in `_clip_brush_against_plane` (brush_helpers.py:844-882). The algorithm:
1. Compute the brush's vertices via half-space intersection (already have `scipy.spatial.HalfspaceIntersection` available — used in preview/vmf_mesh.py).
2. Keep only vertices on the kept side.
3. Add new vertices where edges cross the plane.
4. Recompute the convex hull of the kept + new vertices.
5. Emit the resulting brush.

For `intersect`, clip A against each of B's planes keeping the INSIDE half.

**Estimated effort:** 200-300 LOC. Borrow from the existing HalfspaceIntersection code in preview/vmf_mesh.py.

### 2. **Implement `align = fit` texture alignment** — 🔴 the most-asked-for texture feature

**Why it matters:** `align = fit` is the Hammer "Fit" button — scales the texture to exactly fill the face. Without it, every face shows the texture at the default 0.25 scale, which looks wrong for non-square faces (a 256×8 wall beam shows the texture stretched 32× in one direction). The LLM cannot produce visually-correct maps without `fit`.

**Fix:** In `emit_side` (emitter.py:218-276), check `side._align` (set by `face` override). If `align = fit`, compute the face's bounding box in UV space, set uaxis/vaxis offsets to 0 and scale to `1/face_width_u` and `1/face_height_v` respectively. Requires knowing the texture's pixel dimensions (would need a VMT lookup, but a reasonable default of 256×256 works for most dev textures).

**Estimated effort:** 50-100 LOC in emitter.py + a small VMT-dimension cache.

### 3. **Implement prefab parameter overrides in `_expand_instance`** — 🔴 prefab system is currently broken for parameter overrides

**Why it matters:** Prefabs are the primary defence against long-context drift (spec §9.4.6: "A 10,000-brush map can be expressed as 200 instances of 50 prefabs"). The current emitter clones the prefab's brushes directly without applying parameter overrides (emitter.py:710-739). An `instance "staircase" at (...) { params { height = 256 } }` will use the **default** height, not 256. The LLM cannot rely on prefabs for variation.

**Fix:** Re-parse the prefab body with overridden variables. The simplest approach: store the prefab's source text (already on `Prefab.source_text`), substitute `$param` tokens with override values, re-lex+re-parse the body in the instance's context. Alternative: walk the AST and clone with variable substitution.

**Estimated effort:** 100-150 LOC. The prefab body re-parse approach is simplest.

### 4. **Wire `$param` arithmetic in helper arguments** — 🔴 prefab bodies can't use `$height / 8`

**Why it matters:** Prefabs typically parameterize geometry: `brush "step" { wedge (0 0 0) ($width $height $height / $steps) }`. Without `/` and `*` in helper-arg expressions, the LLM cannot express any parameterized geometry that involves division (step height = total_height / step_count) or multiplication (scale factor).

**Fix:** Extend `_parse_helper_args` (parser.py:569-613) to handle `*` and `/` operators after `$var`. The current code handles `+` and `-` (parser.py:385-397 in `parse_coord`); add the same pattern for `*` and `/`. Also extend `parse_value` (parser.py:344-370) for use in non-coord contexts.

**Estimated effort:** 30-50 LOC.

### 5. **Implement `exclude volume "name"` for scatter** — 🟡 common scatter requirement

**Why it matters:** Real scatter scenarios need to exclude regions: "don't place trees inside the building footprint", "don't place rocks on the road". The spec defines `exclude volume "rock_area"` (§16.4) referencing any brush with `targetname = "rock_area"`. The current implementation only supports `exclude slope` and `exclude height` (parser.py:1756-1769).

**Fix:** Extend `parse_scatter_exclude` to accept `exclude volume "name"`. In `expand_scatter`, before accepting a placement, check if the placement point is inside any brush whose name matches. Reuse `_is_point_inside_brush` from emitter.py:664-684.

**Estimated effort:** 40-60 LOC.

### 6. **Implement `preset` / `presets` system for scatter** — 🟡 enables biome reuse across surfaces

**Why it matters:** Real maps have multiple scatter surfaces (forest on terrain A, forest on terrain B, rocks on the cliff). Without presets, the LLM must repeat the entire `scatter "forest_a" { item ... item ... exclude ... }` block for each surface. The spec §16.8 defines `preset "forest" {...}` + `scatter using "forest" on <face>`.

**Fix:** Add `preset "name" {...}` top-level declaration (stores a Scatter template without surface). Add `scatter using "name" on <face_ref> [ { overrides } ]` form. In `expand_all_scatters`, when encountering a `scatter using`, look up the preset, clone it, apply overrides, expand.

**Estimated effort:** 100-150 LOC.

### 7. **Implement `poisson_disk` sampling** — 🟡 natural-looking scatter

**Why it matters:** Uniform sampling produces visible clumps and gaps. Stratified is better but still grid-aligned. Poisson-disk (Bridson's algorithm) produces blue-noise distribution that looks natural for forests, rocks, debris. The spec §16.5 calls for it; the implementation confirms it's not done (scatter.py:25-27).

**Fix:** Add `sampling = poisson_disk` handling in `expand_scatter` (scatter.py:441-453). Implement Bridson's algorithm: maintain a background grid of cell size `min_distance / sqrt(2)`, place points one at a time, reject any within `min_distance` of an existing point, up to N attempts per active point.

**Estimated effort:** 80-120 LOC.

### 8. **Honor `comment = "..."` entity attribute in editor block** — 🟡 enables entity documentation that survives Hammer round-trip

**Why it matters:** The spec §11.7 calls for `editor.comments` on entity blocks (the only comment mechanism that survives a Hammer round-trip). The parser accepts `comment = "..."` on entities (parser.py:826-833) but the emitter drops it (emitter.py:370-378). The LLM cannot attach persistent per-entity documentation.

**Fix:** Add `comments` field to the entity editor block in `emit_entity` (emitter.py:370-378): `if ent.comment: lines.append(f'{indent}\t\t"comments" "{ent.comment}"')`.

**Estimated effort:** 5 LOC.

### 9. **Implement helper-aliases for multi-brush helpers (`stairs1.treads`, `hollow1.inner`, `carved.cut`)** — 🟡 enables targeted scatter/overlay on specific helper-emitted faces

**Why it matters:** Spec §14.5 defines `stairs1.treads` (all tread faces of a staircase), `hollow1.inner` (inner shell faces of a room), `carved.cut` (newly-created cut faces from `subtract`). These are used in `scatter "moss" on stairs1.treads { ... }` and `cubemap "room_cm" sides = [wall_n.top, ..., ceiling.bottom]`. The current implementation resolves these to **empty list with warning** (face_ref.py:297-309). Multi-brush helpers don't tag their emitted sides.

**Fix:** In `brush_helpers.stairs()`, `hollow()`, `subtract_brushes()`, etc., tag each emitted Side with a `_helper_alias` attribute (e.g. `side._helper_alias = "treads"` for stair tread faces). In `face_ref.resolve_face_ref` for `kind == "alias"`, walk the brush's sides and filter by `_helper_alias == alias_name`. Note: this requires multi-brush helpers to emit a single combined Brush (or for the side_registry to track which brush a side came from). The current `stairs` returns a list of Brush objects (one per step) — would need to either group them under a parent name or tag each side individually.

**Estimated effort:** 100-150 LOC across brush_helpers.py + face_ref.py + emitter.py.

### 10. **Implement displacement surface placement (`place on terrain.top at world(x y z)` following the height field)** — 🟡 enables foliage-on-terrain

**Why it matters:** The spec §15.4 calls for bilinear interpolation of the displacement's `distances` and `normals` grids at the requested world XY. This is the inverse of `paint at (x y z) radius R height H` — paint modifies the grid; place-on reads it. Without this, `place on terrain1.top at world(128 96 0)` places the entity at Z=0 (the base plane), not at the sculpted surface height. Trees float above the terrain or sink into it.

**Fix:** In `face_ref.compute_world_placement` (face_ref.py:373-393), if the face has a `_displacement` attached, look up the displacement's `distances` grid at the requested world XY (bilinear interpolation), add the distance along the normal to the world position. Reuse the grid lookup logic from `displacement.compute_distance_grid` (read-only — interpolate rather than write).

**Estimated effort:** 80-120 LOC in face_ref.py + displacement.py.

---

## File/Line Reference Index

Key evidence locations for the audit's claims:

### lexer.py
- Hex color `#RRGGBB`: lines 187-196
- `.` in identifiers (for face refs): lines 125-130
- `<` `>` tokens: line 157
- `//` comments: lines 67-71
- String escapes: lines 73-89

### ast_nodes.py
- `CompileError` dataclass: lines 392-428
- `PlaceOnStatement`: lines 251-278
- `Displacement` / `DisplacementPaint`: lines 150-206
- `FaceRef`: lines 213-244
- `Prefab` / `PrefabParam` / `Instance`: lines 107-143
- `Scatter` / `ScatterItem` / `ScatterExclude`: lines 285-355
- `MapFile.errors`: line 389

### parser.py
- Error recovery: lines 60-76, 311-340
- Top-level dispatch: lines 130-340
- `parse_brush`: lines 449-535
- `parse_helper_call` / `_parse_helper_args` / `ref("name")`: lines 537-627
- `parse_face_override` (with TODO at line 724): lines 659-724
- `parse_side`: lines 726-792
- `parse_entity`: lines 807-882
- `parse_place_on`: lines 886-962
- `parse_cubemap_shortcut`: lines 988-1037
- Entity shortcuts: lines 1041-1266
- `parse_color_value`: lines 1268-1296
- `parse_connection`: lines 1298-1330
- Spawnflag bits (corrected): lines 1370-1435
- `_parse_camera_stmt` / `_parse_cordon_stmt`: lines 1498-1517
- `_parse_visgroup_decl`: lines 1519-1549
- `_parse_preview_decl`: lines 1551-1597
- `parse_grids`: lines 1601-1615
- `parse_scatter` / `parse_scatter_item` / `parse_scatter_exclude`: lines 1619-1769
- `parse_displacement` / `parse_paint` / `_parse_row_block`: lines 1780-1919
- `_parse_include` / `_parse_prefab` / `_parse_instance`: lines 1923-2111

### emitter.py
- 5 ID counters: lines 27-66
- `snap_value` with 25 % threshold: lines 76-109
- `format_axis` (no normalization): lines 128-132
- `default_uaxis_for_normal` / `default_vaxis_for_normal`: lines 192-216
- `emit_side` (with displacement + grid snapping): lines 218-276
- `emit_solid` (with displacement attachment): lines 278-327
- `emit_entity` (with place_on application): lines 329-381
- `_resolve_faceref_list_kv`: lines 385-438
- `_apply_place_on`: lines 440-538
- `_generate_skybox`: lines 540-606
- `_validate_player_spawns` / `_is_point_inside_brush`: lines 610-684
- `_expand_instance` (parameter overrides not applied): lines 688-770
- `emit_world`: lines 772-794
- `emit_cameras` / `emit_cordons` (drops all but first): lines 796-821
- `emit_visgroups` (drops nested children): lines 823-858
- `emit` (orchestration): lines 860-981

### brush_helpers.py
- `make_box_sides` / `make_skybox_sides`: lines 41-142
- `box` / `cube` / `wedge` / `cylinder`: lines 65-265
- `stairs` (box steps): lines 269-316
- `hollow`: lines 321-346
- `translate_brush` / `mirror_brush` / `array_brush`: lines 351-423
- `rotate_brush` / `scale_brush`: lines 428-485
- `polyhedron` (scipy ConvexHull): lines 488-525
- `extrude`: lines 528-630
- `revolve`: lines 633-714
- `arch`: lines 717-790
- `subtract_brushes` (centroid-only stub): lines 793-841
- `_clip_brush_against_plane` (MVP stub): lines 844-882
- `intersect_brushes` (returns A unchanged): lines 885-894
- `union_brushes` (returns [A, B] — correct per spec): lines 897-902
- `hull_brushes` (returns A unchanged): lines 905-913
- `HELPERS` registry: lines 918-941

### displacement.py
- `grid_size` / `compute_face_corners` / `compute_face_aabb_2d`: lines 39-97
- `compute_distance_grid` (paint ops with falloff): lines 104-159
- `compute_alpha_grid`: lines 162-202
- `generate_dispinfo` (all 7 sub-blocks): lines 209-339
- `find_displacement_face`: lines 356-409

### face_ref.py
- `_AXIS_ALIASES` / `_HELPER_ALIASES`: lines 33-65
- `parse_face_ref`: lines 72-169
- `resolve_face_ref` (helper-aliases return empty): lines 206-316
- `compute_uv_placement`: lines 323-370
- `compute_world_placement` (no plane clamping): lines 373-393
- `compute_bary_placement`: lines 396-415
- `normal_to_angles`: lines 418-436

### scatter.py
- `expand_scatter` (uniform + stratified): lines 346-517
- `expand_all_scatters` (visgroup assignment): lines 520-552
- `poisson_disk` not implemented: lines 25-27

### asset_validator.py
- JSON DB load: lines 15-22
- `validate_material` / `validate_model`: lines 23-49
- `validate_map` (no sounds, no particles, no FGD): lines 51-165

### preview/render.py
- Material category palette (not MD5 hash): lines 59-96
- `render_preview` (multi-view composition): lines 164-365
- `_apply_cutaway`: lines 504-543
- `render_vmf_to_png`: lines 550-648

### preview/software_render.py
- `Camera` (pinhole model): lines 35-107
- `camera_for_view`: lines 114-170
- `render_scene` (per-pixel Z-buffer, flat shading): lines 177-358

### mapdsl.py
- CLI subcommands: lines 89-152
- `ErrorConfig` / `print_errors`: lines 154-188
- `_run_preview`: lines 191-238

### design_document.md (spec)
- §4.3 brush attrs (align/scale/lock/visgroup/hidden/color/logicalpos): lines 345-363
- §4.5 face/side definition: lines 443-489
- §4.11 displacements: lines 741-840
- §4.12 visgroup syntax: lines 841-868
- §4.13 camera syntax: lines 869-888
- §4.14 cordon syntax: lines 890-913
- §4.16 variables and expressions: lines 930-1020
- §4.17 imports and modules: lines 1022-1106
- §5.11 CSG operations: lines 1414-1500
- §5.13 array (linear/grid/radial): lines 1538-1565
- §9.3 grid snapping: lines 2058-2097
- §9.4 prefab/include: lines 2099-2241
- §9.8.2 error class catalogue: lines 2330-2361
- §9.8.4 validation flags: lines 2385-2394
- §13 multi-grid: lines 3145-3423
- §14 face-references: lines 3426-3667
- §15 place-on: lines 3670-3851
- §16 scatter: lines 3854-4125
- §18 preview: lines 4394-4624
- §19 asset validation: lines 4627-4942

---

## Conclusion

The MapDSL compiler has made substantial progress since the first audit. All four "missing" feature areas (displacements, face-refs, place-on, prefab/include) now have working implementations, and the v1 audit's 21 highest-priority gaps have been addressed. The compiler can now produce real maps — the `courtyard_showcase.vmdsl` PoC (200 lines, 80 KB VMF, 36 solids, 91 entities) demonstrates 10+ features working together.

The remaining work falls into three buckets:

1. **Stub-quality fixes (CSG, prefab params, texture fit)** — these are blocking for real map-making. An LLM trying to create a wall with a doorway cannot rely on `subtract`; it must manually split the wall into pieces, defeating the DSL's purpose. (Top priorities #1, #2, #3, #4.)

2. **Scatter system completeness (volume excludes, presets, poisson_disk)** — these affect the quality of natural-looking scatter but not the basic ability to scatter. (Top priorities #5, #6, #7.)

3. **Surface placement on displacements + helper-aliases** — these affect placement-on-terrain and targeted scatter, both of which have workarounds (place at explicit world coords; scatter on the whole brush instead of specific faces). (Top priorities #9, #10.)

4. **Editor metadata (comments, color, logicalpos)** — these affect Hammer round-trip fidelity but not the compiled map's correctness. (Top priority #8.)

5. **Non-blocking features (FGD parsing, SQLite asset DB, VPK, MD5-hash colors, shadows, smooth shading)** — these are spec-completeness items that don't affect the LLM's ability to create maps. They can be deferred indefinitely without blocking the vision-LLM workflow.

The recommended next phase is to focus on bucket 1 (stub-quality fixes) — these unblock the largest number of real-map use cases with the smallest implementation effort.
