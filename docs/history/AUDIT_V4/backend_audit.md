# MapDSL Backend Audit (emitter + CLI)

**Scope**: `/home/z/scatter_impl/emitter.py` (1239 LOC) and `/home/z/scatter_impl/mapdsl.py` (267 LOC)
**Auditor**: code-auditor-backend
**Date**: AUDIT-V4-C
**Method**: full file read, cross-reference with `ast_nodes.py`, `displacement.py`, `scatter.py`, `brush_helpers.py`, `face_ref.py`; live runtime test of the `check` subcommand to confirm one bug.

---

## Executive Summary

- **Total LOC reviewed**: 1506 (emitter.py 1239 + mapdsl.py 267)
- **Bugs found**: 27 (HIGH: 5, MEDIUM: 16, LOW: 6)
- **Dead code instances**: 7
- **Bloat/duplication hotspots**: 5
- **Inconsistencies**: 7
- **Spec/implementation mismatches**: 10
- **Maintainability issues**: 10

### Top-5 worst bugs (must-fix)

1. **BUG-BE-001** — `python3 mapdsl.py check <file>` raises `TypeError` immediately. The entire `check` subcommand is unusable. Confirmed live: `TypeError: validate_file() takes from 1 to 2 positional arguments but 3 were given`.
2. **BUG-BE-002** — visgroup ID collision: `scatter.py` allocates visgroup IDs `1,2,3,…` for scatters; `emitter.alloc_visgroup_id()` also starts at `1` for user visgroups. If a file has both, two `visgroup` blocks share the same `"visgroupid"`.
3. **BUG-BE-003** — displacements are silently dropped whenever `fix_winding()` decides to flip the plane winding (it returns a NEW `Side` that copies `side.dispinfo` but not the dynamic `_displacement` attribute that `emit_side` looks for).
4. **BUG-BE-004 / BUG-BE-005** — `emit()` runs `_generate_skybox()` and `_validate_player_spawns()` BEFORE `_expand_instance()`. Instance-added brushes are outside the skybox AABB; instance-added `info_player_start` entities are never validated.
5. **BUG-BE-008** — inline displacement brushes have `disp.mat` written to ALL six sides of the base box; the five non-displacement faces should be `tools/toolsnodraw` (or the user's chosen material), not the displacement blend material.

---

## Critical Bugs (HIGH)

### BUG-BE-001: `check` subcommand crashes with TypeError
- **File**: `mapdsl.py:146`
- **Code**:
  ```python
  elif args.command == 'check':
      ok = validate_file(args.input, getattr(args, 'assets', None), config)
  ```
  but `validate_file` (line 242) is declared as:
  ```python
  def validate_file(input_path: str, asset_db_path: str = None):
  ```
- **Trigger**: any invocation `python3 mapdsl.py check <file>` (with or without `--assets`).
- **Impact**: The `check` subcommand — one of three documented top-level commands — is completely unusable. Confirmed by running `python3 mapdsl.py check /dev/null`:
  ```
  TypeError: validate_file() takes from 1 to 2 positional arguments but 3 were given
  ```
- **Suggested fix**: change `validate_file` signature to `def validate_file(input_path, asset_db_path=None, config=None):` and use `config` inside, OR drop `config` from the call site.

### BUG-BE-002: Visgroup ID collision between scatter and user visgroups
- **File**: `emitter.py:1062-1097` (combined with `scatter.py:566-571`)
- **Code**:
  ```python
  # scatter.py:
  next_visgroup_id = 1
  for scatter in m.scatters:
      scatter.visgroup_id = next_visgroup_id
      next_visgroup_id += 1
  ...
  # emitter.py emit_visgroups():
  for sc in scatters:
      ... lines.append(f'\t\t\t"visgroupid" "{sc.visgroup_id}"')   # 1, 2, 3, ...
  ...
  if has_user:
      for vg in user_visgroups:
          vid = self.alloc_visgroup_id()                             # also 1, 2, 3, ...
          lines.append(f'\t\t\t"visgroupid" "{vid}"')
  ```
- **Trigger**: any `.vmdsl` file with both a `scatter "..." { ... }` block AND a `visgroup "..." { ... }` declaration.
- **Impact**: two `visgroup` blocks emit the same `"visgroupid"`. Hammer displays duplicate visgroups, the second wins (or both appear as one), and entity→visgroup tagging becomes ambiguous.
- **Suggested fix**: have `scatter.py` call `emitter.alloc_visgroup_id()` instead of using its own counter, OR seed `self.visgroup_id = max(sc.visgroup_id or 0 for sc in scatters) + 1` before allocating user IDs in `emit_visgroups`.

### BUG-BE-003: Displacement dropped when `fix_winding` flips winding
- **File**: `emitter.py:159-190` (`fix_winding`) and `emitter.py:377-381` (the call site in `emit_solid`)
- **Code**:
  ```python
  # emit_solid attaches the disp BEFORE iterating sides:
  target_side._displacement = disp        # dynamic attribute on the Side
  ...
  for side in brush.sides:
      corrected = self.fix_winding(side, center)
      lines.append(self.emit_side(corrected, ...))
  # fix_winding builds a fresh Side that copies dispinfo but NOT _displacement:
  corrected = Side(
      plane=Plane(side.plane.p1, side.plane.p3, side.plane.p2),
      material=side.material,
      ...
      dispinfo=side.dispinfo,           # <-- only the legacy field is copied
  )
  # emit_side then looks for the dynamic attribute:
  if hasattr(side, '_displacement') and side._displacement is not None:
      ... emit dispinfo ...
  ```
- **Trigger**: any displacement attached to a face whose plane winding points outward (`dot > 0` in `fix_winding`). Common cases that escape the bug: brush helpers (`make_box_sides`) already use the inward-normal convention so `fix_winding` is a no-op. Common cases that TRIGGER the bug: CSG outputs (`_halfspaces_to_brush`), manual `Side(...)` definitions with outward winding, anything that flows through `_expand_instance` (it clones sides but doesn't normalise winding).
- **Impact**: the `dispinfo` block is silently never emitted for that face. Hammer shows a flat face instead of the displaced terrain, with no warning. The user-visible "displacement vanished" symptom is intermittent — depends on which face of which brush type was chosen.
- **Suggested fix**: copy the attribute in `fix_winding`:
  ```python
  corrected = Side(..., dispinfo=side.dispinfo)
  if getattr(side, '_displacement', None) is not None:
      corrected._displacement = side._displacement
  return corrected
  ```

### BUG-BE-004: Skybox AABB built BEFORE instance expansion
- **File**: `emitter.py:1147-1158` (the order in `emit()`)
- **Code**:
  ```python
  if m.header.get('skybox') == 'auto' or m.header.get('auto_skybox'):
      self._generate_skybox(m)              # <-- skybox sized to current AABB
  spawn_errors = self._validate_player_spawns(m)
  m.errors.extend(spawn_errors)
  for inst in m.instances:
      self._expand_instance(m, inst)        # <-- new brushes appear AFTER
  ```
- **Trigger**: a file with both `skybox = auto` and an `instance "prefab" at (...)` whose origin places prefab brushes outside the original AABB.
- **Impact**: instance brushes that poke outside the original AABB are outside the skybox. Visual: hole in the skybox, leaks to black void, VBSP "LEAK" errors.
- **Suggested fix**: move `_expand_instance` to BEFORE `_generate_skybox` (and before `_validate_player_spawns`).

### BUG-BE-005: Spawn validation runs BEFORE instance expansion
- **File**: `emitter.py:1151-1158`
- **Code**: same block as BUG-BE-004 — spawn_errors are collected before `for inst in m.instances: self._expand_instance(m, inst)`.
- **Trigger**: a prefab that contains an `info_player_start` (or any spawn-capable entity) instantiated via `instance "..." at (...)`.
- **Impact**: spawn-inside-brush check never runs on instance-added spawns. False negative: player spawns inside a wall with no warning emitted.
- **Suggested fix**: move spawn validation to AFTER `_expand_instance`.

---

## Medium Bugs (MEDIUM)

### BUG-BE-006: `_displacement_placement` drops the Z coordinate for X/Y-face displacements
- **File**: `emitter.py:832-844`
- **Code**:
  ```python
  if a_axis == 0 and b_axis == 1:
      # Z face — a=X, b=Y
      world_a = x
      world_b = y
  elif a_axis == 1 and b_axis == 2:
      # X face — a=Y, b=Z
      world_a = y
      world_b = 0  # not used for top-face placement   <-- b (Z) lost
  else:
      # Y face — a=X, b=Z
      world_a = x
      world_b = 0  # not used for top-face placement   <-- b (Z) lost
  ```
- **Trigger**: `place on <X-face-displacement>.top at world(x y z)` — the Z coordinate of `world(x y z)` is ignored when the displacement is on an X-face or Y-face.
- **Impact**: placements on side-face displacements all collapse onto a single b-row of the displacement grid. The entity lands at the wrong height.
- **Suggested fix**: `world_b = z` in both branches; the bilinear interpolation already supports the 2-D grid in `(a, b)`.

### BUG-BE-007: `_displacement_placement` returns hardcoded normal `(0, 0, 1)`
- **File**: `emitter.py:886`
- **Code**: `normal = (0, 0, 1)  # Simplified — could compute from grid normals`
- **Trigger**: any `place on <displacement>.top align normal` or `align_to_normal=True` for a side-face or upside-down displacement.
- **Impact**: `align_to_normal` tilts the entity as if the face were +Z, regardless of actual face direction. Entities placed on side-face displacements end up lying on their side instead of standing on the face.
- **Suggested fix**: compute the average normal from `disp.normals_rows`, or at least return the plane normal of the target side.

### BUG-BE-008: Inline-displacement `disp.mat` written to ALL sides of the base brush
- **File**: `emitter.py:1122-1129`
- **Code**:
  ```python
  elif disp.base_inline_sides:
      new_brush = _Brush(name=disp.name, sides=disp.base_inline_sides)
      if disp.mat:
          for s in new_brush.sides:
              s.material = disp.mat        # <-- ALL sides, including the 5 non-disp faces
      m.brushes.append(new_brush)
  ```
- **Trigger**: any `displacement "name" { base = box(...); mat = "nature/blend"; ... }` — the inline box's five non-displacement faces also get `nature/blend` instead of `tools/toolsnodraw`.
- **Impact**: VBSP treats those faces as visible blend surfaces → unintended textured walls inside the brush, possible compile warnings about unused displacement adjacency, leak risk if the blend material is non-solid.
- **Suggested fix**: only set `s.material = disp.mat` on the side returned by `find_displacement_face(new_brush, disp.face_selector)`; set the others to `tools/toolsnodraw` (or keep their original material).

### BUG-BE-009: `fix_winding` docstring contradicts the code
- **File**: `emitter.py:159-163`
- **Code**:
  ```python
  def fix_winding(self, side: Side, center: Coord) -> Side:
      """Ensure plane points are clockwise from outside (normal points away from center).

      If the normal points toward the center, swap p2 and p3 to flip the winding.
      Returns a new Side with corrected winding.
      """
  ```
  but the body (lines 176-189) swaps when `dot > 0` (normal points AWAY from center), making it point TOWARD center. The actual VBSP convention is "normals point INTO the brush" (see the inline comment on line 178: `# (VBSP/Source convention: normals point INTO the brush)`), so the code is correct and the docstring is wrong.
- **Impact**: any maintainer reading the docstring will conclude the opposite of what the code does, and may "fix" the winding back to outward — breaking Hammer compilation.
- **Suggested fix**: rewrite docstring to: "Ensure plane normals point INTO the brush (VBSP convention: CW from outside = inward normal). If the computed normal already points outward (dot>0), swap p2 and p3 to flip it inward."

### BUG-BE-010: No string escaping for VMF keyvalues, targetname, classname, material, comments
- **File**: `emitter.py:305, 402, 405, 408, 414, 416, 426, 438, 444` (and many more)
- **Code**: e.g. `lines.append(f'{indent}\t"material" "{side.material}"')`, `lines.append(f'{indent}\t"classname" "{ent.classname}"')`, `lines.append(f'{indent}\t\t"comments" "{ent.comment}"')`.
- **Trigger**: any user-supplied string containing a `"` or `\`. Examples: `material = "custom/mat\"red\""`; `comment = "she said \"hi\""`; connection parameter containing `"`; targetname containing `\`.
- **Impact**: VMF parser breaks on the unescaped quote — Hammer fails to open the file, or silently truncates the value.
- **Suggested fix**: add a `_vmf_escape(s)` helper that replaces `\\` → `\\\\` and `"` → `\\"` and route every user-supplied string through it.

### BUG-BE-011: World block uses `alloc_entity_id` instead of a dedicated `world_id` counter
- **File**: `emitter.py:1004-1008` (and the misleading comment)
- **Code**:
  ```python
  def emit_world(self, brushes, header):
      lines = ["\tworld"]
      lines.append("\t{")
      # World block uses an entity_id (per spec §11.1: world is entity 1).
      lines.append(f'\t\t"id" "{self.alloc_entity_id()}"')
  ```
- **Trigger**: any file. The world always consumes `entity_id` counter slot 1, so the first emitted entity starts at id 2.
- **Impact**: per the audit task brief, the recent fix was supposed to introduce "5 separate ID counters (world/solid/entity/face/visgroup)". The emitter instead has `solid_id`, `side_id`, `entity_id`, `group_id` (NEVER USED), `visgroup_id`. There is no `world_id`; the world hijacks `entity_id`. Functionally the world still gets id=1 (because `entity_id` starts at 1), but the spec is not honoured and `group_id` is dead code.
- **Suggested fix**: add `self.world_id = 1` and `alloc_world_id()`; use it in `emit_world`. Or document that the spec was changed and `group_id` is deprecated.

### BUG-BE-012: Skybox AABB excludes brush-entity brushes
- **File**: `emitter.py:634-642`
- **Code**:
  ```python
  for brush in m.brushes:
      for side in brush.sides:
          ...
          all_x.append(p.x); all_y.append(p.y); all_z.append(p.z)
  ```
  Only iterates `m.brushes`. Brushes inside entities (e.g., `func_door.brushes`, `func_brush.brushes`, `func_detail` brushes which were filtered out earlier as `func='detail'`) are not counted toward the skybox AABB. (Note: detail brushes are still in `m.brushes` at this point — they're only filtered later in `emit()` line 1190. But brushes inside `Entity.brushes` are NOT in `m.brushes` at all.)
- **Trigger**: a map with a `func_door` or other brush entity whose brushes extend beyond the world AABB.
- **Impact**: skybox is sized to world brushes only; the brush entity may poke through the skybox wall.
- **Suggested fix**: iterate `m.entities` and include `ent.brushes` plane points in the AABB.

### BUG-BE-013: Spawn validation excludes only `func='detail'`, not other brush-entity brushes
- **File**: `emitter.py:697`
- **Code**: `world_brushes = [b for b in m.brushes if b.func != 'detail']`
- **Trigger**: a `func_brush` brush (solid, blocks the player) that contains an `info_player_start` origin.
- **Impact**: `func_brush` and `func_door` brushes are not in `m.brushes` (they're in `ent.brushes`), so they're never checked at all. A spawn inside a `func_brush` wall is not flagged. (Note: this may be intentional — func_brush can be non-solid — but the check is still incomplete for solid brush entities.)
- **Suggested fix**: collect world brushes from BOTH `m.brushes` and `[b for ent in m.entities for b in ent.brushes if ent.classname in SOLID_BRUSH_ENTITIES]`.

### BUG-BE-014: `cordons` block hardcodes `"active" "1"` even if all cordons are inactive
- **File**: `emitter.py:1050`
- **Code**: `lines.append(f'\t\t"active" "1"')`
- **Trigger**: a file with `cordon "name" { active = false; ... }` for every cordon.
- **Impact**: Hammer shows the cordon system as "active" even though no individual cordon is. Cosmetic / UX inconsistency.
- **Suggested fix**: `lines.append(f'\t\t"active" "{"1" if any(c.active for c in cordons) else "0"}"')`.

### BUG-BE-015: `_expand_instance` doesn't make targetnames unique
- **File**: `emitter.py:973-996`
- **Code**:
  ```python
  new_ent = _Entity(
      classname=ent.classname,
      name=ent.name,         # <-- same name as the prefab's entity
      keyvalues=new_kvs,
      spawnflags=ent.spawnflags,
  )
  m.entities.append(new_ent)
  ```
- **Trigger**: two `instance "prefab" at (...)` calls of a prefab whose body contains a named entity (e.g., a `func_door "door1"`).
- **Impact**: both instances get an entity named `door1`. Source I/O referencing `door1` targets both; outputs fire on both doors simultaneously. Hammer warns "duplicate targetname".
- **Suggested fix**: suffix the targetname with the instance origin, e.g., `name=f"{ent.name}_{int(ox)}_{int(oy)}_{int(oz)}"` (or counter), and rewrite any targetname references in connection targets accordingly.

### BUG-BE-016: World block `classname` emitted LAST instead of after `id`/`mapversion`
- **File**: `emitter.py:1009-1020`
- **Code**:
  ```python
  lines.append(f'\t\t"id" "{self.alloc_entity_id()}"')
  lines.append(f'\t\t"mapversion" "{header.get("mapversion", "0")}"')
  if 'skyname' in header:
      lines.append(f'\t\t"skyname" "{header["skyname"]}"')
  if 'maxpropscreenwidth' in header:
      ...
  if 'detailmaterial' in header:
      ...
  if 'detailvbsp' in header:
      ...
  lines.append('\t\t"classname" "worldspawn"')      # <-- last, not third
  ```
- **Trigger**: every emit.
- **Impact**: VMF is order-independent so this is not a parse failure, but Hammer-exported VMFs always put `classname` right after `id`/`mapversion`. Diffing the emitted file against a Hammer-exported reference produces noise. Some downstream tools (e.g., certain VBSP versions, VMF diff tools) assume `classname` appears early.
- **Suggested fix**: move the `classname` append to right after `mapversion`.

### BUG-BE-017: `_apply_place_on` tilt seed uses counter BEFORE allocation
- **File**: `emitter.py:397-401` (call order) + `emitter.py:597-604` (seed calc)
- **Code**:
  ```python
  def emit_entity(self, ent, indent="\t"):
      self._apply_place_on(ent)                   # <-- called BEFORE alloc_entity_id()
      lines = [f"{indent}entity"]
      lines.append(f"{indent}{{")
      lines.append(f'{indent}\t"id" "{self.alloc_entity_id()}"')
  ...
  # inside _apply_place_on:
  seed_val = (self.entity_id * 31) % (2**31)      # <-- counter, not allocated id
  ```
- **Trigger**: two entities with `place on ... tilt 5`; both have `_apply_place_on` called before their respective `alloc_entity_id()`.
- **Impact**: the seed uses the NEXT-to-be-allocated id, which equals the eventual id (because `alloc_entity_id` returns the current value then increments). So the seed IS deterministic per entity position. **Not a correctness bug**, but fragile: any future change to `emit_entity`'s ordering (e.g., allocating the id first) silently shifts all tilt seeds, breaking reproducibility of existing maps.
- **Suggested fix**: capture `eid = self.alloc_entity_id()` once at the top of `emit_entity`, use it both for the `"id"` line and for the tilt seed.

### BUG-BE-018: Connection `parameter` not escaped; commas break the output format
- **File**: `emitter.py:423-426`
- **Code**:
  ```python
  for conn in ent.connections:
      param = conn.parameter or ""
      conn_str = f"{conn.target},{conn.input_name},{param},{conn.delay:.6g},{conn.times_to_fire}"
      lines.append(f'{indent}\t\t"{conn.output}" "{conn_str}"')
  ```
- **Trigger**: a connection whose `parameter` contains a comma, e.g., `parameter = "hello, world"`.
- **Impact**: the comma in the parameter splits it into two fields; Hammer reads `parameter="hello"`, `delay=" world"`, parsing the latter as a float fails or yields 0.
- **Suggested fix**: VMF connection params are comma-separated by spec; if a param needs a comma it must be quoted with backslash-escape, or the spec disallows commas in params. At minimum, validate `',' not in param` and warn.

### BUG-BE-019: `format_coord` / `format_axis` emit `-0` for negative zero
- **File**: `emitter.py:122-132`
- **Code**: `f"{c.x:.6g} {c.y:.6g} {c.z:.6g}"` — `f"{-0.0:.6g}"` yields `"-0"`.
- **Trigger**: any coordinate that comes out of a subtraction yielding negative zero (e.g., `0.0 - 0.0`, or CSG clipping producing `-0.0`).
- **Impact**: VMF parsers should accept `-0`, but some downstream tools may treat `-0` as a distinct value from `0`. Cosmetic at worst; can cause diff noise.
- **Suggested fix**: `f"{c.x + 0.0:.6g}"` doesn't help; use `f"{0.0 if c.x == 0 else c.x:.6g}"` or normalise to `+0.0` first.

### BUG-BE-020: `emit_visgroups` uses 2-tab indent for `visgroup` blocks
- **File**: `emitter.py:1072-1095`
- **Code**:
  ```python
  lines.append("visgroups")           # 0 tabs (top-level)
  lines.append("\t{")                  # 1 tab for the brace (consistent)
  ...
  lines.append("\t\tvisgroup")        # 2 tabs for child block
  lines.append("\t\t{")
  lines.append(f'\t\t\t"name" "{sc.name}_scatter"')   # 3 tabs for KV
  ```
  But other top-level blocks (e.g., `cameras`, `cordons`) use 2-tab indentation for their CHILDREN (1-tab shift), and the `visgroups` block is at 0 tabs. So `visgroup` children should be at 1 tab, not 2.
- **Impact**: cosmetic; Hammer parses whitespace-insensitively.
- **Suggested fix**: use `\tvisgroup` and `\t\t"name"` (matching `cameras`/`cordons`), or harmonise ALL top-level block indentation to 0 tabs (preferred — see INCON-BE-003).

### BUG-BE-021: Top-level blocks use inconsistent indentation (0 or 1 tab)
- **File**: `emitter.py` overall
- **Code**:
  | Block        | Header indent | Source           |
  |--------------|---------------|-------------------|
  | versioninfo  | 0 tabs        | `emit()` L1161   |
  | visgroups    | 0 tabs        | `emit_visgroups` |
  | viewsettings | 0 tabs        | `emit()` L1177   |
  | world        | 1 tab         | `emit_world` L1005 |
  | entity      | 1 tab         | `emit_entity` L399 |
  | cameras     | 1 tab         | `emit_cameras` L1031 |
  | cordons     | 1 tab         | `emit_cordons` L1048 |
- **Impact**: cosmetic but produces visually uneven VMF; some VMF parsers/validators in the wild are strict about top-level blocks starting at column 0.
- **Suggested fix**: standardise on 0 tabs for ALL top-level block headers and shift inner KVs accordingly.

---

## Low-Severity Issues (LOW)

### BUG-BE-022: `hsv_to_rgb` produces ints but `r g b` are emitted without zero-padding
- **File**: `emitter.py:1084`, `scatter.py:586-590`
- **Code**: `lines.append(f'\t\t\t"color" "{r} {g} {b}"')` with `r,g,b` as 0-255 ints.
- **Impact**: e.g., `"color" "0 255 0"` is valid; Hammer accepts. Purely cosmetic — Hammer-exported VMFs sometimes pad to `"  0 255   0"`.
- **Suggested fix**: leave as-is (no real issue).

### BUG-BE-023: `format_axis` `if axis is None: return None` is dead defensive code
- **File**: `emitter.py:128-130`
- **Code**:
  ```python
  def format_axis(self, axis: tuple) -> str:
      if axis is None:
          return None
      ...
  ```
- **Impact**: dead branch; the caller (emit_side) guarantees uaxis/vaxis are non-None at this point. If it ever DID return None, the caller's f-string would emit `"uaxis" "None"` which is invalid VMF. The defensive code masks the real bug rather than fixing it.
- **Suggested fix**: drop the None check, or change to raise.

### BUG-BE-024: `hasattr(self, '_disp_by_brush')` in `emit_solid` is paranoid
- **File**: `emitter.py:358`
- **Code**: `if brush.name and hasattr(self, '_disp_by_brush'):`
- **Impact**: `_disp_by_brush` is always set in `emit()` before any `emit_solid` call. The `hasattr` always returns True. The only path that calls `emit_solid` without going through `emit()` first is `parser.py:819-820`'s VMFEmitter-instantiation, but the parser doesn't call `emit_solid` — it only uses the math helpers.
- **Suggested fix**: `if brush.name and self._disp_by_brush:` (after ensuring `_disp_by_brush` is initialised in `__init__`).

### BUG-BE-025: `hasattr(self, '_map')` in `_find_displacement_for_face` is redundant
- **File**: `emitter.py:771`
- **Code**: `if not hasattr(self, '_map') or self._map is None:`
- **Impact**: `_map` is initialised to `None` in `__init__` (line 41). `hasattr` always returns True. The check is equivalent to `if self._map is None:`.
- **Suggested fix**: simplify to `if self._map is None: return None`.

### BUG-BE-026: `if ent.spawnflags:` truthy check skips spawnflags=0 silently
- **File**: `emitter.py:407-408`
- **Code**:
  ```python
  if ent.spawnflags:
      lines.append(f'{indent}\t"spawnflags" "{ent.spawnflags}"')
  ```
- **Impact**: spawnflags=0 (default) is skipped, which is the correct Hammer behaviour. But if a user explicitly sets `spawnflags = 0`, the emitter treats it the same as "unset" — silent inconsistency.
- **Suggested fix**: `if ent.spawnflags is not None and ent.spawnflags != 0:` (explicit), or document the behaviour.

### BUG-BE-027: `_validate_player_spawns` doesn't iterate entity brushes
- **File**: `emitter.py:696-740`
- **Code**: `world_brushes = [b for b in m.brushes if b.func != 'detail']`
- **Impact**: brushes inside brush entities (`func_door.brushes`, `func_brush.brushes`, etc.) are stored on `Entity.brushes`, not `m.brushes`. They're never checked. See also BUG-BE-013.
- **Suggested fix**: see BUG-BE-013.

---

## Dead Code / Unreachable

### DEAD-BE-001: `alloc_group_id` method
- **File**: `emitter.py:58-61`
- **Code**:
  ```python
  def alloc_group_id(self) -> int:
      i = self.group_id
      self.group_id += 1
      return i
  ```
- **Verification**: `rg "alloc_group_id" /home/z/scatter_impl` → only the definition appears; zero callers. The docstring even says `group { ... }` blocks are "not yet emitted".
- **Suggested fix**: delete, OR implement `group` block emission (Source supports `group` for editor organisation).

### DEAD-BE-002: `alloc_id` backward-compat method
- **File**: `emitter.py:71-74`
- **Code**:
  ```python
  def alloc_id(self) -> int:
      return self.alloc_side_id()
  ```
- **Verification**: `rg "alloc_id\b" /home/z/scatter_impl` → only the definition appears; zero callers (the docstring's "existing scatter.py emit_visgroups code" no longer exists — `scatter.py` uses `next_visgroup_id` directly, see BUG-BE-002).
- **Suggested fix**: delete.

### DEAD-BE-003: `check_file` function in `mapdsl.py`
- **File**: `mapdsl.py:72-86`
- **Code**: a 14-line function that parses and prints stats but never runs asset validation.
- **Verification**: `rg "check_file" /home/z/scatter_impl` → only the definition appears. The `check` subcommand dispatches to `validate_file` instead (line 146).
- **Suggested fix**: delete `check_file`; it's superseded by `validate_file`.

### DEAD-BE-004: `compute_plane_normal` import in `_resolve_faceref_list_kv`
- **File**: `emitter.py:474`
- **Code**: `from face_ref import parse_face_ref, resolve_face_ref, compute_plane_normal`
- **Verification**: `compute_plane_normal` is never used inside `_resolve_faceref_list_kv` (only `parse_face_ref` and `resolve_face_ref` are called).
- **Suggested fix**: drop `compute_plane_normal` from the import.

### DEAD-BE-005: `if axis is None: return None` branch in `format_axis`
- **File**: `emitter.py:128-130`
- **Code**: see BUG-BE-023. The branch is unreachable and the return value (`None`) would be emitted as the literal string `"None"` by the caller.
- **Suggested fix**: delete the branch.

### DEAD-BE-006: `from ast_nodes import Brush` inside `_resolve_faceref_list_kv`
- **File**: `emitter.py:493`
- **Code**: `from ast_nodes import Brush` — but `emitter.py` line 9 already does `from ast_nodes import *`, so `Brush` is already in scope.
- **Verification**: same redundancy in `emit_solid`'s lazy imports.
- **Suggested fix**: delete the local import; use the top-level `Brush`.

### DEAD-BE-007: 27 lazy/redundant imports inside functions
- **File**: `emitter.py:96, 328, 333, 360, 365, 468, 474, 493, 516, 522, 527, 536, 601, 626, 627, 628, 693, 694, 749, 786, 787, 816, 906, 907, 974, 1123, 1131, 1137, 1140`
- **Code**: repeated `import math` (3x), `import sys` (8x), `from ast_nodes import ...` (4x with various aliases), `import displacement as _disp_mod` (2x), `from face_ref import (...)` (2x), `import brush_helpers` (1x), `import scatter as _scatter_mod` (1x), `import random` (1x).
- **Verification**: `math` is already at top (line 8); `ast_nodes.*` already at top (line 9); `sys`, `random`, `displacement`, `face_ref`, `brush_helpers`, `scatter` are NOT at top — those would need to be added, but care must be taken for circular-import risk (`scatter.py` and `face_ref.py` may import `emitter.py`).
- **Suggested fix**: hoist `sys`, `random` to top; hoist `displacement`, `face_ref`, `brush_helpers`, `scatter` to top if no circular dependency (check each module's imports); remove all redundant `ast_nodes` and `math` lazy imports.

---

## Bloat / Duplication

### BLOAT-BE-001: Four nearly-identical block-emission methods
- **File**: `emitter.py:1004-1097`
- **Methods**: `emit_world`, `emit_cameras`, `emit_cordons`, `emit_visgroups`
- **Pattern**: each one builds `["<header>", "\t{", ...children..., "\t}"]` with hard-coded per-method indents. The only meaningful differences are the block name, the child-block name (`solid`/`camera{i+1}`/`cordon`/`visgroup`), and the child KV list.
- **Suggested fix**: factor out a helper `_emit_block(name, kvs, children, indent=0)` that takes the block name, a list of (key, value) KVs, and a list of child block dicts; each emit_* becomes a 5-line wrapper.

### BLOAT-BE-002: Duplicated "look up brush in side_registry → build temp_brush → resolve_face_ref" pattern
- **File**: `emitter.py:483-507` (`_resolve_faceref_list_kv`) and `emitter.py:529-545` (`_apply_place_on`)
- **Code**: both functions independently do:
  ```python
  sides = self.side_registry.get(ref.brush_name, [])
  if not sides:
      print(f"... not found ...", file=sys.stderr)
      return
  brush_sides = [s for (_id, s) in sides]
  from ast_nodes import Brush
  temp_brush = Brush(name=ref.brush_name, sides=brush_sides)
  single_face, list_faces, warnings = resolve_face_ref(ref, [temp_brush])
  for w in warnings:
      print(f"...: {w}", file=sys.stderr)
  ```
- **Suggested fix**: extract a `_resolve_brush_face_ref(ref) -> tuple[Optional[Side], list[Side]]` helper.

### BLOAT-BE-003: `emit()` is 124 lines and does 8 unrelated things
- **File**: `emitter.py:1099-1221`
- **Responsibilities**: (1) apply grid config; (2) materialise displacements; (3) expand scatters; (4) generate skybox; (5) validate spawns; (6) expand instances; (7) emit versioninfo; (8) emit visgroups; (9) emit viewsettings; (10) filter world/detail brushes; (11) emit world; (12) emit entities; (13) emit func_detail; (14) emit cameras; (15) emit cordons.
- **Suggested fix**: extract `_preprocess(m)` (steps 1-6) and `_emit_header(m)` / `_emit_footer(m)` (versioninfo/visgroups/viewsettings and cameras/cordons respectively). `emit()` becomes a 10-line orchestrator.

### BLOAT-BE-004: Redundant aliases in local imports
- **File**: `emitter.py:627, 907, 974, 1123`
- **Code**: `from ast_nodes import Brush as _Brush`, `from ast_nodes import Brush as _Brush, Side as _Side, Plane as _Plane, Coord as _Coord`, `from ast_nodes import Entity as _Entity, KeyValue as _KV`, etc.
- **Impact**: these symbols are already in scope via the top-level `from ast_nodes import *`. The `_`-prefixed aliases add visual noise for no benefit.
- **Suggested fix**: delete the local imports; use the unprefixed names directly.

### BLOAT-BE-005: Magic numbers throughout
- **File**: scattered across `emitter.py`
- **Examples**:
  - `512.0` — skybox margin default (`emitter.py:666`)
  - `0.25` — default texture scale (`emitter.py:196, 198, 200, 206, 208, 210`)
  - `47` — hue step per visgroup (`emitter.py:1078`, also in `scatter.py:577`)
  - `0.85, 0.95` — HSV saturation/value (`emitter.py:1079`, also in `scatter.py:578`)
  - `31` — seed multiplier (`emitter.py:600`)
  - `0.5` — best_dot threshold for face match (`displacement.py:407`, `face_ref.py` similar)
  - `400, 9200` — editor version/build (`emitter.py:1163-1164`)
  - `0.25` — 25% snapping tolerance (`emitter.py:107`)
  - `0 160 249` — solid editor color (`emitter.py:386`)
  - `0 255 0` — entity editor color default (`emitter.py:437`)
- **Suggested fix**: hoist to module-level constants (`SKYBOX_DEFAULT_MARGIN = 512.0`, `DEFAULT_TEXTURE_SCALE = 0.25`, `VISGROUP_HUE_STEP = 47`, `EDITOR_VERSION = 400`, `EDITOR_BUILD = 9200`, `SOLID_EDITOR_COLOR = "0 160 249"`, etc.).

---

## Inconsistencies

### INCON-BE-001: Return-type inconsistency across emit functions
- **File**: `emitter.py`
- **Pattern**:
  | Method                       | Returns | Mutates |
  |------------------------------|---------|---------|
  | `emit_side`                  | str     | side_registry |
  | `emit_solid`                 | str     | side_registry, allocates IDs |
  | `emit_entity`                | str     | ent.keyvalues (via _apply_place_on) |
  | `emit_world`                 | str     | allocates IDs |
  | `emit_cameras`               | str     | — |
  | `emit_cordons`               | str     | — |
  | `emit_visgroups`             | str     | allocates visgroup IDs |
  | `emit`                       | str     | m.brushes, m.entities, m.errors |
  | `_generate_skybox`           | None    | m.brushes |
  | `_validate_player_spawns`    | list    | (caller mutates m.errors) |
  | `_is_point_inside_brush`     | bool     | — |
  | `_expand_instance`           | None    | m.brushes, m.entities |
  | `_resolve_faceref_list_kv`   | str     | — |
  | `_apply_place_on`            | None    | ent.keyvalues, ent.place_on |
  | `_find_displacement_for_face`| Side/None | — |
  | `_displacement_placement`   | tuple    | — |
- **Impact**: hard to reason about side-effects without reading each method.
- **Suggested fix**: standardise — either (a) all emit_* methods return str AND have no side effects beyond ID allocation, or (b) all emit_* methods write to a buffer and return None. Pick one.

### INCON-BE-002: Indent parameters differ across emit_* methods
- **File**: `emitter.py:272, 340, 394, 1004, 1028, 1044, 1062`
- **Defaults**:
  - `emit_side(indent="\t\t\t")` — 3 tabs
  - `emit_solid(indent="\t\t")` — 2 tabs
  - `emit_entity(indent="\t")` — 1 tab
  - `emit_world` — no indent param, hard-coded "\tworld"
  - `emit_cameras` — no indent param, hard-coded "\tcameras"
  - `emit_cordons` — no indent param, hard-coded "\tcordons"
  - `emit_visgroups` — no indent param, hard-coded "visgroups"
- **Impact**: callers must remember which signature each method has; can't pass a uniform indent.
- **Suggested fix**: all emit_* methods take `indent: int = 0` (number of tabs) and compute the actual tab string internally.

### INCON-BE-003: Top-level block indentation is mixed (0 or 1 tab)
- See BUG-BE-021.

### INCON-BE-004: Two visgroup-ID counters in two files
- **File**: `emitter.py:63-66` (`alloc_visgroup_id`, starts at 1) AND `scatter.py:566-571` (`next_visgroup_id`, also starts at 1)
- **Impact**: see BUG-BE-002.
- **Suggested fix**: single source of truth — either scatter.py calls `emitter.alloc_visgroup_id()`, or `emit_visgroups` reads `max(sc.visgroup_id) + 1` as its starting counter.

### INCON-BE-005: Error-handling policy is mixed
- **File**: throughout `emitter.py`
- **Patterns observed**:
  1. `print(f"...: {w}", file=sys.stderr)` — used by `_resolve_faceref_list_kv`, `_apply_place_on`, `_generate_skybox`, `_expand_instance`, displacement warnings (most common, ~10 sites)
  2. `m.errors.append(CompileError(...))` — used by `_validate_player_spawns` (the only proper use)
  3. `print(..., file=sys.stderr)` (no module prefix) — used by `emit()` for scatter warnings (line 1141)
  4. Silent skip — used by `_resolve_faceref_list_kv` when no faces resolve (returns empty string)
- **Impact**: warnings don't appear in the structured error stream, so `--strict` and `--no-warn` flags in `mapdsl.py` don't apply to them. The user can't suppress or promote them.
- **Suggested fix**: route ALL warnings/errors through `m.errors.append(CompileError(...))` so they flow through `ErrorConfig.should_show` and `is_fatal`.

### INCON-BE-006: `Side.dispinfo` (typed field) vs `Side._displacement` (dynamic attribute)
- **File**: `ast_nodes.py:37` (`dispinfo: Optional[dict] = None`) vs `emitter.py:327, 363` (`_displacement`)
- **Impact**: `Side.dispinfo` is declared but never set anywhere in the codebase (verified via grep — only the dataclass default). The emitter uses a dynamic `_displacement` attribute instead. Two parallel mechanisms for the same concept; `fix_winding` copies `dispinfo` but not `_displacement` (BUG-BE-003).
- **Suggested fix**: declare `_displacement: Optional['Displacement'] = None` in the `Side` dataclass (with proper typing), delete the unused `dispinfo` field, and update `fix_winding` to copy it.

### INCON-BE-007: `*`-import vs explicit names
- **File**: `emitter.py:9` (`from ast_nodes import *`) vs `mapdsl.py:23-25` (explicit `from lexer import lex; from parser import parse; from emitter import emit_vmf`)
- **Impact**: `emitter.py`'s wildcard import makes it unclear which AST classes are actually used. Refactoring `ast_nodes.py` (renaming or deleting classes) could silently break the emitter.
- **Suggested fix**: replace `from ast_nodes import *` with explicit `from ast_nodes import Coord, Plane, Side, Brush, Entity, KeyValue, Connection, MapFile, Camera, Cordon, Displacement, ...`.

---

## Spec/Implementation Mismatches

### MISMATCH-BE-001: Docstring claims 4 ID counters; task spec says 5
- **File**: `emitter.py:14-20`
- **Code**: docstring lists `solid_id`, `side_id`, `entity_id`, `group_id`, plus `visgroup_id` (5 total, but `group_id` is dead).
- **Task spec**: "5 separate ID counters (world/solid/entity/face/visgroup)".
- **Mismatch**: there is no `world_id` counter (world uses `entity_id`); `group_id` is dead code; `face` and `side` are the same thing under different names.
- **Suggested fix**: rename `group_id` to `world_id` and use it in `emit_world`; delete the dead `group_id` field; document the 5-counter model in the docstring.

### MISMATCH-BE-002: `fix_winding` docstring vs code (normals inward vs outward)
- See BUG-BE-009.

### MISMATCH-BE-003: `versioninfo` hardcodes `editorversion "400"` and `editorbuild "9200"`
- **File**: `emitter.py:1163-1164`
- **Code**:
  ```python
  parts.append('\t"editorversion" "400"')
  parts.append('\t"editorbuild" "9200"')
  ```
- **Mismatch**: Hammer's actual editor version varies by install (modern Hammer is editorversion 400+ with editorbuild 5xxx-9xxx). Hardcoded values may confuse version-detection in downstream tools. Spec §11.1 (referenced by the docstring) doesn't mandate specific values.
- **Suggested fix**: make configurable via header (`editorversion`/`editorbuild` keys), default to current values.

### MISMATCH-BE-004: `formatversion` hardcoded to `"100"`
- **File**: `emitter.py:1166`
- **Code**: `parts.append('\t"formatversion" "100"')`
- **Mismatch**: some VMF specs use `"1"` (older) or `"100"` (newer). Modern Hammer uses `"1"` for prefab=0 and `"100"` is uncommon. Need to verify which spec MapDSL targets.
- **Suggested fix**: confirm with MAPDSL_GUIDE.md / design_document.md.

### MISMATCH-BE-005: `viewsettings` hardcodes `bSnapToGrid="1"`, `bShowGrid="1"`, `bShow3DGrid="0"`
- **File**: `emitter.py:1179-1183`
- **Code**:
  ```python
  parts.append('\t"bSnapToGrid" "1"')
  parts.append('\t"bShowGrid" "1"')
  grid_size = m.grids.get('default', m.header.get('grid', '16'))
  parts.append(f'\t"nGridSpacing" "{int(grid_size)}"')
  parts.append('\t"bShow3DGrid" "0"')
  ```
- **Mismatch**: not configurable from the .vmdsl header. Users who want grid off or 3D grid on have no way to express it.
- **Suggested fix**: read from `m.header` with defaults.

### MISMATCH-BE-006: `cameras` block hardcodes `"activecamera" "0"`
- **File**: `emitter.py:1033`
- **Code**: `lines.append('\t\t"activecamera" "0"')`
- **Mismatch**: always selects camera 0 as active, even if the user defined camera 1 as the "main" one. No way to override.
- **Suggested fix**: take from `m.header.get('activecamera', 0)` or from a `Camera.active` field.

### MISMATCH-BE-007: mapdsl.py docstring mentions `--preview/--no-preview` flags
- **File**: `mapdsl.py:1-13`
- **Code**:
  ```
  Usage:
      python3 mapdsl.py compile input.vmdsl [-o output.vmf]
      python3 mapdsl.py check input.vmdsl
      python3 mapdsl.py preview input.vmf [-o output.png] [--size 1024] [--views top,perspective]
  ```
  The audit task description also mentions "`--preview/--no-preview` flags". But argparse defines `preview` as a SUBCOMMAND, not a flag. There is no `--preview` or `--no-preview` boolean flag.
- **Mismatch**: documentation claims flags that don't exist. The audit task brief itself may be based on stale docs.
- **Suggested fix**: either add `--preview`/`--no-preview` as compile-time flags (controlling whether preview is auto-generated after compile), OR update the docstring and the audit task brief to match the actual subcommand design.

### MISMATCH-BE-008: `_run_preview` doesn't signal success/failure; `main()` doesn't sys.exit
- **File**: `mapdsl.py:148-149, 191-238`
- **Code**:
  ```python
  elif args.command == 'preview':
      _run_preview(args)
  # no sys.exit() here
  ```
  `_run_preview` returns `None` and prints a success message; if `render_vmf_to_png` raises, the exception propagates uncaught.
- **Mismatch**: `compile` and `check` use `sys.exit(0 if ok else 1)`; `preview` doesn't. Calling `python3 mapdsl.py preview ...` from a build script can't reliably detect failure.
- **Suggested fix**: have `_run_preview` return a bool; `sys.exit(0 if _run_preview(args) else 1)`.

### MISMATCH-BE-009: `validate_file` ignores the `config` argument (when not crashing)
- **File**: `mapdsl.py:242-264`
- **Code**: `validate_file` doesn't accept `config` (per signature). Even if BUG-BE-001 is fixed by accepting `config`, the function never calls `print_errors(ast.errors, config)` or consults `config.is_fatal`. Errors collected by the parser are silently dropped (only the function's own `print(...)` statements run).
- **Mismatch**: the global `--strict` flag should make warnings fatal in `check` mode too, but it doesn't.
- **Suggested fix**: accept `config`, call `print_errors(ast.errors, config)`, return `not any(config.is_fatal(e) for e in ast.errors)`.

### MISMATCH-BE-010: `world` block `"id"` uses `alloc_entity_id` (BUG-BE-011 restated as spec mismatch)
- See BUG-BE-011.

---

## Maintainability Issues

### MAINT-BE-001: 27 lazy/redundant imports inside functions
- See DEAD-BE-007.

### MAINT-BE-002: Hard-coded tab strings scattered throughout
- **File**: `emitter.py` overall — `"\t"`, `"\t\t"`, `"\t\t\t"`, `"\t\t\t\t"` appear in 30+ places.
- **Impact**: changing the indentation convention (e.g., to spaces) requires touching every line.
- **Suggested fix**: define `_T = "\t"` and compute indents as `_T * n`, or use a small `_indent(n: int) -> str` helper.

### MAINT-BE-003: Magic numbers (see BLOAT-BE-005)
- Same content; cross-listed for completeness.

### MAINT-BE-004: Implicit global state on the emitter instance
- **File**: `emitter.py:41, 1118, 1118, 39, 1101`
- **Code**:
  ```python
  self._map: 'MapFile' = None             # set in emit()
  self.side_registry: dict = {}           # mutated by emit_side()
  self._disp_by_brush: dict = {}          # set in emit()
  ```
- **Impact**: methods like `_find_displacement_for_face` and `_apply_place_on` reach into `self._map` and `self.side_registry` without these being constructor params. Calling `emit_solid` standalone (e.g., from parser.py) silently produces no side_registry entries, breaking face-ref resolution later.
- **Suggested fix**: pass a context object explicitly, or document the precondition "emit_solid must be called from within emit()".

### MAINT-BE-005: Missing docstrings on 5 public emit_* methods
- **File**: `emitter.py:1099` (`emit`), `1004` (`emit_world`), `1028` (`emit_cameras`), `1044` (`emit_cordons`), `1062` (`emit_visgroups` — has a brief docstring but it's incomplete).
- **Impact**: new contributors can't tell what these methods do, what they mutate, or what they return without reading the body.
- **Suggested fix**: add Google-style or NumPy-style docstrings.

### MAINT-BE-006: Wildcard import `from ast_nodes import *`
- See INCON-BE-007.

### MAINT-BE-007: Stream-of-consciousness docstring in `snap_value`
- **File**: `emitter.py:76-95`
- **Code**: the docstring contains the line `# wait, that's also left unchanged.` and an extended self-correcting explanation that reads like a draft, not documentation:
  ```
  A value of 7.9 with grid=16 is within 25% of 8 (which
  is not a grid multiple of 16) — wait, that's also left unchanged.
  Effectively this means: only "nearly-on-grid" values get snapped,
  while clearly-off-grid values are preserved as-is.
  ```
- **Impact**: unprofessional; the logic is correct but the explanation is confusing.
- **Suggested fix**: rewrite as a clean 3-line summary: "Snap `val` to the nearest multiple of `grid` if it's within 25% of that multiple; otherwise leave unchanged. Uses round-half-away-from-zero."

### MAINT-BE-008: `emit()` mutates `m` (the AST) in 3 places
- **File**: `emitter.py:1128` (`m.brushes.append(new_brush)`), `1152` (`m.errors.extend(spawn_errors)`), `1198` (implicitly, via `emit_entity` calling `_apply_place_on` which mutates `ent.keyvalues`).
- **Impact**: calling `emit(m)` twice on the same `MapFile` produces double-entities (scatter expansion runs twice, skybox brushes are added again). The function looks pure (returns str) but isn't.
- **Suggested fix**: document this prominently, OR work on a deep copy of `m`.

### MAINT-BE-009: Inconsistent stderr-prefix on warnings
- **File**: throughout `emitter.py`
- **Code**: `print(f"skybox: ...", file=sys.stderr)`, `print(f"displacement: WARNING ...", file=sys.stderr)`, `print(f"scatter: {w}", file=sys.stderr)`, `print(f"face_ref: {e}", file=sys.stderr)`, `print(f"place_on: ...", file=sys.stderr)`, `print(f"instance: WARNING ...", file=sys.stderr)`.
- **Impact**: no consistent prefix scheme; some say "WARNING", some don't; user can't grep uniformly.
- **Suggested fix**: adopt `f"[{module}] {severity}: {msg}"` consistently, or route through `CompileError` (see INCON-BE-005).

### MAINT-BE-010: `mapdsl.py` has both top-level flags and per-subcommand flags; UX is confusing
- **File**: `mapdsl.py:92-128`
- **Code**: `--strict`, `--no-warn`, `-v`, `--validate-only` are top-level (must come BEFORE the subcommand). `compile`'s `-o`, `check`'s `--assets`, `preview`'s `--size`/`--views`/`--no-stuck-check`/`--cutaway` are per-subcommand. Users naturally try `python3 mapdsl.py compile --strict input.vmdsl` which fails because `--strict` isn't on the `compile` subparser.
- **Impact**: UX friction; common mistake.
- **Suggested fix**: define the global flags on EACH subparser (via `parents=[common_parser]`), so they work in both positions.

---

## Appendix: Full file-by-file notes

### emitter.py (1239 LOC)

**Structure**:
- L1-9: imports (`from ast_nodes import *` is wildcard — INCON-BE-007)
- L12-74: `VMFEmitter` class, ID counters (5 alloc methods, 2 dead — DEAD-BE-001, DEAD-BE-002)
- L76-157: grid snapping + plane math (`snap_value` has stream-of-consciousness docstring — MAINT-BE-007)
- L159-270: winding fix + UV axis computation (`fix_winding` docstring contradicts code — BUG-BE-009; `compute_fit_axes` has a magic 512 — BLOAT-BE-005)
- L272-338: `emit_side` (handles displacement via dynamic `_displacement` attr — INCON-BE-006; lost on winding flip — BUG-BE-003)
- L340-392: `emit_solid` (attaches displacements before iterating sides; uses `hasattr` paranoia — DEAD-BE-024)
- L394-450: `emit_entity` (calls `_apply_place_on` before `alloc_entity_id` — BUG-BE-017; no escaping — BUG-BE-010)
- L452-507: `_resolve_faceref_list_kv` (dead `compute_plane_normal` import — DEAD-BE-004)
- L509-616: `_apply_place_on` (X/Y-face displacement Z dropped — BUG-BE-006; hardcoded normal — BUG-BE-007)
- L618-684: `_generate_skybox` (magic 512 margin — BLOAT-BE-005; doesn't include entity brushes — BUG-BE-012)
- L686-762: `_validate_player_spawns` + `_is_point_inside_brush` (only excludes detail — BUG-BE-013/BUG-BE-027)
- L766-887: `_find_displacement_for_face` + `_displacement_placement` (redundant hasattr — DEAD-BE-025; Z dropped — BUG-BE-006)
- L889-1002: `_expand_instance` (no unique targetname — BUG-BE-015; redundant aliases — BLOAT-BE-004)
- L1004-1026: `emit_world` (uses `alloc_entity_id` not `world_id` — BUG-BE-011; classname last — BUG-BE-016; 1-tab indent — BUG-BE-021)
- L1028-1060: `emit_cameras` / `emit_cordons` (1-tab indent — BUG-BE-021; hardcoded activecamera/active — MISMATCH-BE-006, BUG-BE-014)
- L1062-1097: `emit_visgroups` (2-tab visgroup indent — BUG-BE-020; visgroup ID collision — BUG-BE-002)
- L1099-1221: `emit` (124 lines, 8 responsibilities — BLOAT-BE-003; ordering bugs — BUG-BE-004/005; mutates `m` — MAINT-BE-008)
- L1224-1239: `emit_vmf` convenience function

**Notable absences** (referenced in audit task brief but NOT in emitter.py):
- No preview rendering / z-buffer / numpy code. The brief's claim that "the emitter also runs the preview rendering pipeline (numpy Z-buffer software renderer)" is incorrect — preview lives in `/home/z/scatter_impl/preview/` (not in scope for this audit).
- No `light_environment` auto-add. The brief flagged this as a concern, but light_environment is a user-declared entity shortcut (verified: every test file has `light_environment "sun" at ...`); `skybox=auto` is only documented to generate the 6 wall brushes.

### mapdsl.py (267 LOC)

**Structure**:
- L1-26: imports + sys.path manipulation
- L28-69: `compile_file` (works correctly; uses `ErrorConfig`)
- L72-86: `check_file` (DEAD-BE-003 — superseded by `validate_file`)
- L89-152: `main` argparse setup + dispatch (calls `validate_file` with 3 args — BUG-BE-001; `--preview/--no-preview` flags missing — MISMATCH-BE-007; preview doesn't sys.exit — MISMATCH-BE-008; global flags not on subparsers — MAINT-BE-010)
- L154-180: `ErrorConfig` dataclass (works correctly; `is_fatal`/`should_show` are sound)
- L183-188: `print_errors` (works correctly)
- L191-238: `_run_preview` (works correctly for the happy path; doesn't return success — MISMATCH-BE-008)
- L242-264: `validate_file` (signature mismatch with caller — BUG-BE-001; ignores config — MISMATCH-BE-009; doesn't call print_errors)
- L266-267: `__main__` guard

**Critical bug**: the `check` subcommand is completely broken (BUG-BE-001). Confirmed by live execution:
```
$ python3 mapdsl.py check /dev/null
TypeError: validate_file() takes from 1 to 2 positional arguments but 3 were given
```

**Verification commands run during audit**:
- `wc -l` on emitter.py and mapdsl.py (1239 / 267 LOC)
- `rg "alloc_group_id|alloc_id\b|check_file"` → confirmed dead code
- `rg "TODO|FIXME|HACK|XXX|NotImplementedError"` → no matches (clean on this front)
- `python3 mapdsl.py check /dev/null` → confirmed BUG-BE-001 TypeError
- `inspect.signature(validate_file)` → confirmed 2-arg signature
- `rg "light_environment"` → confirmed it's a user entity, not auto-generated

---

## Recommended fix order (priority)

1. **BUG-BE-001** (check subcommand crash) — 1-line signature change, unblocks an entire CLI command.
2. **BUG-BE-002** (visgroup ID collision) — single source of truth for visgroup IDs.
3. **BUG-BE-003** (displacement dropped on winding flip) — 2-line fix in `fix_winding`.
4. **BUG-BE-004 + BUG-BE-005** (emit ordering) — move `_expand_instance` above skybox+validation.
5. **BUG-BE-008** (displacement material applied to all sides) — restrict to displacement face only.
6. **BUG-BE-010** (no string escaping) — add `_vmf_escape` helper, route all user strings through it.
7. **DEAD-BE-001, DEAD-BE-002, DEAD-BE-003** (dead alloc methods + check_file) — delete.
8. **INCON-BE-005** (error-handling policy) — route all stderr prints through `CompileError`.
9. **BLOAT-BE-003** (split `emit()`) — biggest readability win.
10. **BUG-BE-009** (fix_winding docstring) — small but high-confusion-cost.
