# MapDSL — Current Limitations

This document lists features that are NOT yet implemented. Use this as a
reference when authoring maps — avoid relying on these features.

**Last reviewed against the code:** 2026-12-16. The open items are indexed in
[KNOWN_ISSUES.md](KNOWN_ISSUES.md); historical findings live in
[history/](history/).

## NOT Implemented

### CSG Operations (§5.10-5.13)

*Status verified empirically by compiling two overlapping boxes through each
operation — `A = (0 0 0)-(128 128 128)`, `B = (64 64 0)-(192 192 128)`.*

- `subtract(A, B)` — **works.** Produces a correct convex decomposition
  (2 pieces for the boxes above, matching `A \ B`). May still create sliver
  brushes on edge cases.
- `intersect(A, B)` — **works.** Returns the true intersection
  (verified: `(64 64 0)-(128 128 128)`).
- `hull(A, B)` — **works.** Returns the convex envelope
  (verified: `(0 0 0)-(192 192 128)`).
- `union(A, B)` — **works** (fixed in Phase 4). Emits both input brushes
  verbatim, which is the whole definition of union in VMF (VBSP resolves the
  overlap). It used to emit *nothing*: the parser marks a CSG helper's `ref()`
  arguments `_csg_consumed` after the helper returns, and `union_brushes`
  returned those same brush objects, so consuming the inputs consumed the
  result. `union_brushes` now returns detached copies; `tests/verify_fixes.py`
  checks that the emitted VMF contains both boxes and that `subtract` /
  `intersect` still consume their inputs.
- Clipping is implemented with `scipy.spatial` (`HalfspaceIntersection` /
  `ConvexHull`), not Sutherland-Hodgman 3D clipping.

### Displacement Features (§4.11)
- `normals`, `distances`, `offsets`, `offset_normals`, `alphas`,
  `triangle_tags` and `allowed_verts` may be written per-vertex in the
  `.vmdsl` and are emitted verbatim; omitted grids are auto-generated
- `offsets` default to zero even when `distances` is set (design doc §11.6
  step 10 says to derive them from `normals × distances`, but Hammer leaves
  them zero and the engine *adds* both grids — deriving them would displace
  the surface twice). `offset_normals` default to the face normal.
- `allowed_verts` defaults to `"allowed_count" "0"` (Hammer's "no
  restriction" encoding)
- Displacement-on-brush-entity is rejected (`displacement_on_brush_entity`),
  as are zero-volume bases, unresolved/non-quad faces, ambiguous default `+Z`
  faces, and `power` outside 2–4
- `subdiv = true` emits the flag but does not change the emitted grid —
  Source performs the subdivision at compile time
- A brush carrying displacements on **more than one face** is supported: the
  reverse converter emits the base brush once and one `displacement` block per
  face, each referencing it (covered by `tests/unit/test_displacement_multi.py`)
- Slanted faces work through `face = normal(nx ny nz)`; the grid is built in
  the face's own frame, so it is correct for a slope and not just an
  axis-aligned face. Faces that are quads but not rectangles (clipped
  trapezoids) still fall back to the old projected grid
- The reverse converter writes every grid back verbatim (`normals`,
  `distances`, `alphas`, `triangle_tags`, `offsets`, `offset_normals`,
  `allowed_verts`, plus `startposition`/`normal`), so a VMF→MapDSL→VMF
  round-trip preserves per-vertex height data exactly

### Face-Reference System (§14)
- Helper-aliases (`stairs1.treads`, `carved_room.cut`, `hollow.inner`, etc.)
  parse syntactically but resolve to empty lists (multi-brush helpers don't
  tag their emitted sides yet)
- CSG face ordering (§14.4) is not implemented: CSG output brushes carry no
  face-role tags, so aliases like `carved.cut` cannot resolve on them
- Error classes from §14.7 are not formally emitted

### Place-On (§15)
- Displacement surface placement (§15.4) — no displacement tessellation
- `placement_off_face` warning not emitted (world-coord placement doesn't
  clamp to the face plane)

### Prefab/Include (§4.17)
- Include paths resolve against the including file; `/`-rooted paths against the
  project root, and `${VAR}` expands from the environment
  (`include_env_missing` when unset)
- `include "..." as ns` prefixes every declaration with `ns.` (brushes,
  brush-entity names, prefabs, and `instance` statements that refer to prefabs
  from the same file). Two un-namespaced includes that define the same prefab
  raise `name_collision`
- `$param` arithmetic in prefab bodies: `- $width / 2`, `$height / $steps`,
  `$w * 2 + 4` and bare `$param` helper arguments all resolve before the
  helper runs
- Prefab params are scoped to the body — they no longer leak into the
  including file's variables
- Prefab `output` connections inside prefab bodies not supported
- Prefab bodies support `brush` and `entity` only; `scatter`, `displacement`,
  `visgroup` and nested `prefab` blocks inside a prefab are rejected with
  `prefab_unsupported_item`
- `param_type_mismatch` (§9.4.3) is not enforced: an override is coerced where
  the body uses it, so `height = "256"` warns only when the arithmetic fails

### Entity System (§7)
- FGD parsing covers entity metadata only (classes, `base(...)`, keyvalues,
  spawnflag lists, `input`/`output`). Rendering helpers (`iconsprite`,
  `studio`, `choices`, `tag`) are skipped, and FGD data is not used for asset
  validation. Pass `--fgd base.fgd` to enable it; without the flag the built-in
  common-spawnflag table is used, exactly as before.
- Entity classname / keyvalue validation against an FGD is **advisory**
  (`unknown_entity`, `unknown_keyvalue` warnings). It is not an error even under
  `--fgd`, because a partial or mod-specific FGD must not block a compile;
  `--strict` promotes those warnings to errors.
- `group "name" { ... }` is parsed and emitted as VMF group metadata plus
  `groupid` on the members; hidden items are emitted with
  `"visgroupshown" "0"` rather than a physical `hidden { }` wrapper

### Texture System (§6)
- `align = world|face|fit`, `scale = N` and `lock = true|false` are implemented
  at brush level and (except `lock`) per-face via `face +x { ... }`.
- **Texture lock only moves axes that are explicit.** Faces with no `uaxis` /
  `vaxis` get a world-aligned projection computed at emit time, and there is no
  per-face tuple to carry through a transform, so those faces keep their old
  projection. Author `uaxis`/`vaxis` (or `align = face`) on any face whose
  texture must survive a `rotate` / `mirror` / `scale`.
- `align = fit` assumes a 512×512 texture; it does not look up real VMT
  dimensions.
- Justify helpers (`align = L|R|T|B|C`, `center`) and `rotate_texture = θ` are
  supported at brush and per-face level. The reverse converter writes explicit
  `uaxis`/`vaxis`/`rotate_texture` back as face overrides for axis-aligned
  faces; non-axis faces keep re-derived axes.
- `align = world` does not try to make the grid *continuous* across
  perpendicular faces (it uses the nearest world axes per face, as before).

### Reverse Conversion (VMF → MapDSL)
- Helper recognition is self-validating: a candidate that does not reproduce the
  original solid falls back to exact `raw` side data, so coverage is lost rather
  than geometry. On the 91-fixture stress corpus that is **94.8% helper coverage**
  with the guard on, the same as with it off; the remaining 5 solids have no
  recognizer candidate (complex CSG groups and shapes outside the current
  families). Sheared boxes recover their original pure shear instead of a
  valid-looking rotation near -180°.
- Per-face texture data (`uaxis`/`vaxis`/rotation) is written back as `face`
  overrides for axis-aligned faces on recognised solids; non-axis faces still
  get re-derived axes, so `vmf_roundtrip_check` reports side-attribute
  differences on real maps even when the geometry is identical.

#### Decompiler quirks (found on real TF2 maps)
- Outputs written with `0x1B` field separators (VMEX-era decompilers) are
  translated to the comma form instead of being copied verbatim into the
  `.vmdsl`, and stray control bytes outside strings are skipped by the lexer
- `!activator` / `!caller` / `!self` / `!player` / `!world` lex as single
  identifiers and are not reported as dangling output targets (§4.13)
- Displacements are no longer limited to recognised boxes: a terrain brush on
  an extruded prism is emitted as a named base brush plus `base = ref(...)`.
  On `arena_byre_d.vmf` **277 of 277** displacements survive the round-trip
  (`sum|dist| = 23949.3`, identical); `koth_winter_ridge_d.vmf` keeps all 180
  (`sum|dist| = 706221.3`)
- `hollow()` is only recognised from a **closed** six-box shell. A room built
  as five separate brushes (four walls that stop under their own ceiling, or a
  floor provided by a different brush) stays five brushes — or becomes a
  `subtract()` — instead of being completed with an invented sixth box.
  `hollow()` always emits six, so the old 5-box allowance fabricated geometry:
  five open-topped skybox rooms on `de_inferno_d` each gained a
  5632 × 6272 × 16 HU floor (+9.9% world volume). With the guard, that map
  round-trips to 5168 vs 5168 solids with identical volume.
- A displaced brush is never folded into a `stairs`/`hollow`/`subtract`
  cluster any more: those helpers emit their own brushes and would silently
  flatten the terrain (36 of the byre displacements used to disappear this
  way)
- On `koth_winter_ridge_d.vmf` the round-trip completes with four
  `displacement_power4_physics` advisories (one per power-4 surface) and no
  errors

### Brush Helpers
- `polyhedron` works but uses scipy.spatial.ConvexHull (requires scipy)
- `extrude` requires the profile to be convex (no concave profile support)
- `revolve` creates individual segment brushes (correct, but may produce
  many brushes for high segment counts)

### Preview Rendering (§18)
- Material colors use a curated semantic palette (not the spec's MD5-hash scheme)
- `shading = smooth` not implemented (flat shading only)
- `color_mode = hash|monochrome` not implemented (semantic only)
- `shadows = true` not implemented (no shadow maps)
- `contact_sheet = true` not implemented
- `background = transparent` not supported (solid colors only)
- Displacement tessellation in preview not implemented (base face only)
- MDL model rendering not implemented (prop_static shown as colored squares)

### Asset Validation (§19)
- SQLite asset DB not implemented (uses flat JSON)
- VPK parsing for asset DB build not implemented
- Sound validation not implemented
- Particle validation not implemented
- `--game <id>` CLI flag not implemented
- `vmfdsl rebuild-asset-db` / `fetch-fgd` / `list-assets` CLIs not implemented

### Error Recovery (§9.8)
- Recovery is heuristic (skip to next top-level keyword)
- Not all ~25 named error classes from §9.8.2 are implemented
- Missing closing braces may consume subsequent blocks
- `--max-sides <N>` flag not implemented

### Other
- Physics simulation (§17) — intentionally deferred
- `hidden { ... }` blocks and `hidden = true` attributes are parsed; the VMF
  representation is the editor flag, not a `hidden` wrapper
- `@key = value` annotations not implemented
- `comment = "..."` on entities is accepted but not emitted in editor block
- `logicalpos` field not emitted
