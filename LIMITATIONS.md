# MapDSL — Current Limitations (as of Phase 5 completion)

This document lists features that are NOT yet implemented. Use this as a
reference when authoring maps — avoid relying on these features.

## NOT Implemented

### CSG Operations (§5.10-5.13)
- `subtract(A, B)` — MVP stub only (centroid-based culling, not proper CSG)
- `intersect(A, B)` — returns A unchanged
- `union(A, B)` — returns [A, B] (no merging)
- `hull(A, B)` — returns A unchanged
- Proper Sutherland-Hodgman 3D clipping is not implemented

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
- FGD parsing not implemented — spawnflag names use a hardcoded table
- Entity classname validation (against FGD) not implemented
- Entity keyvalue validation (against FGD) not implemented
- `group "name" { ... }` block not parsed

### Texture System (§6)
- `align = fit` texture alignment not computed (TODO comment in parser)
- `align = world|face` not implemented
- `scale = N` brush attribute not implemented
- Texture lock (`lock = true`) not implemented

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
