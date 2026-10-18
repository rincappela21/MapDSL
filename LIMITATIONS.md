# MapDSL — Current Limitations (as of Phase 5 completion)

This document lists features that are NOT yet implemented. Use this as a
reference when authoring maps — avoid relying on these features.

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
  result. `union_brushes` now returns detached copies; `src/verify_fixes.py`
  checks that the emitted VMF contains both boxes and that `subtract` /
  `intersect` still consume their inputs.
- Clipping is implemented with `scipy.spatial` (`HalfspaceIntersection` /
  `ConvexHull`), not Sutherland-Hodgman 3D clipping.

### Displacement Features (§4.11)
- `offsets` and `offset_normals` sub-blocks are auto-generated as zeros
- `allowed_verts` is auto-generated (all allowed)
- Displacement-on-brush-entity not rejected (spec requires error)
- `subdiv = true` not fully implemented (emits flag but no subdivision)

### Face-Reference System (§14)
- Helper-aliases (`stairs1.treads`, `carved_room.cut`, `hollow.inner`, etc.)
  parse syntactically but resolve to empty lists (multi-brush helpers don't
  tag their emitted sides yet)
- CSG face ordering (§14.4) — N/A (no CSG)
- Error classes from §14.7 are not formally emitted

### Place-On (§15)
- Displacement surface placement (§15.4) — no displacement tessellation
- `placement_off_face` warning not emitted (world-coord placement doesn't
  clamp to the face plane)

### Prefab/Include (§4.17)
- Namespaced includes (`include "..." as ns`) — parsed but `as` is ignored
- `${VAR}` env-variable expansion in include paths
- `$param` arithmetic in prefab bodies (e.g. `$height / 8` inside brush
  helper calls) — variables work for `let`-style usage but not for inline
  arithmetic in helper arguments
- Prefab `output` connections inside prefab bodies not supported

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
- `group "name" { ... }` block not parsed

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
- Justify helpers (`align = L|R|T|B|C`) and `rotate_texture = θ` are not parsed.
- `align = world` does not try to make the grid *continuous* across
  perpendicular faces (it uses the nearest world axes per face, as before).

### Reverse Conversion (VMF → MapDSL)
- Helper recognition is self-validating: a candidate that does not reproduce the
  original solid falls back to exact `raw` side data, so coverage is lost rather
  than geometry. On the 88-fixture stress corpus that is **71.1% helper coverage**
  (95.6% without the guard); the remaining 27 rejected solids are listed with
  their measured cause in [ROADMAP.md](ROADMAP.md#remaining-rejections-27-solids-documented-rather-than-hidden).
  The main classes are sheared cylinders/prisms/wedges (a `prism_shear` guess is
  reached first and does not model a sheared circular cross-section) and sheared
  boxes (the exact parallelepiped factorisation returns a valid but non-canonical
  rotation+shear pair instead of the intended pure shear).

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
- `hidden { ... }` block not parsed
- `@key = value` annotations not implemented
- `comment = "..."` on entities is accepted but not emitted in editor block
- `logicalpos` field not emitted
