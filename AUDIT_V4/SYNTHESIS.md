# MapDSL Audit V4 — Cross-Cutting Synthesis

**Date:** 2025-09-15
**Scope:** Full codebase review of `/home/z/scatter_impl/*.py` (7,256 LOC across 9 files)
**Method:** 3 parallel subagents, each reading their assigned files in full + cross-referencing the rest.

| Slice | Files | LOC | Bugs | Dead | Bloat | Incon | Spec | Maint |
|---|---|---|---|---|---|---|---|---|
| Frontend (A) | lexer.py, ast_nodes.py, parser.py | 3029 | 28 (11 HIGH) | 9 | 11 | 12 | 7 | 10 |
| Midend (B) | brush_helpers.py, scatter.py, displacement.py, face_ref.py | 2721 | 35 (9 HIGH) | 11 | 9 | 8 | 6 | 9 |
| Backend (C) | emitter.py, mapdsl.py | 1506 | 27 (5 HIGH) | 7 | 5 | 7 | 10 | 10 |
| **TOTAL** | **9 files** | **7256** | **90 (25 HIGH)** | **27** | **25** | **27** | **23** | **29** |

Detailed reports: `frontend_audit.md`, `midend_audit.md`, `backend_audit.md` (same directory).

---

## P0 — Critical / silent failures (fix immediately)

These break user workflows silently. None of them emit an error — the user gets a wrong result and no warning.

### 1. Four infinite-loop sites in the parser (FE-001 → FE-004)
**Files:** parser.py:590, 1497, 1726, 2284, 2346

`_parse_helper_args`, legacy spawnflags list, preview views list, prefab/instance params all lack `else: self.advance()` / `else: break` in their while loops. A single stray token (NUMBER, LBRACE, EQUALS, etc.) hangs the parser at 100% CPU forever.

Verified by `timeout 5 python3` → exit 124 on all 4 sites.

**Fix:** Add `else: self.advance()` (with optional `record_error`) after the COMMA check at each of the 4 sites. ~4 lines of code total.

### 2. `mapdsl.py check` subcommand crashes immediately (BE-001)
**File:** mapdsl.py:146

`validate_file(input_path, asset_db_path=None)` is called as `validate_file(args.input, getattr(args, 'assets', None), config)`. Three positional args, two-arg signature. The `check` subcommand is completely unusable.

**Fix:** Either add `config=None` to `validate_file` signature, or drop `config` from the call site.

### 3. Multi-brush helpers silently flatten or crash inside `brush { }` (FE-005)
**File:** parser.py:550

The guard at line 550 only catches `stairs` and `hollow`. The other 11 multi-brush/transform helpers (`arch`, `revolve`, `subtract`, `intersect`, `union`, `hull`, `array`, `mirror`, `translate`, `rotate`, `scale`) leak through to `parse_helper_call`, which silently flattens all sides into one invalid 48-sided brush (list-returning helpers) or crashes with `TypeError: 'Brush' object is not iterable` (Brush-returning helpers).

Verified: `brush "b" { arch(64, 16, 64, 8, 0, 90) }` produces a single 48-sided brush, 0 errors.

**Fix:** Extend the guard list at parser.py:550 from `('stairs', 'hollow')` to all 13 helpers.

### 4. Displacement dropped silently when `fix_winding` flips winding (BE-003)
**File:** emitter.py:159-190 (`fix_winding`) and emitter.py:377-381 (`emit_solid` call site)

`emit_solid` attaches `_displacement` to the original `Side`, then `fix_winding` builds a fresh `Side` that copies `dispinfo` but not `_displacement`. The new Side's `_displacement` attribute is missing, so `emit_side` skips the dispinfo block entirely. Result: terrain vanishes with no warning.

Triggers: CSG outputs (`_halfspaces_to_brush`), manual `Side(...)` definitions, anything flowing through `_expand_instance`.

**Fix:** Copy the `_displacement` attribute in `fix_winding`:
```python
corrected = Side(..., dispinfo=side.dispinfo)
if getattr(side, '_displacement', None) is not None:
    corrected._displacement = side._displacement
```

### 5. Visgroup ID collision between scatter and user visgroups (BE-002)
**File:** emitter.py:1062-1097 + scatter.py:566-571

`scatter.py` allocates visgroup IDs `1, 2, 3, ...` for scatters. `emitter.alloc_visgroup_id()` ALSO starts at `1` for user visgroups. If a file has both, two `visgroup` blocks emit the same `"visgroupid"`.

**Fix:** Have `scatter.py` call `emitter.alloc_visgroup_id()` instead of using its own counter, OR seed the emitter counter with `max(sc.visgroup_id or 0 for sc in scatters) + 1`.

### 6. Skybox + spawn validation run BEFORE instance expansion (BE-004, BE-005)
**File:** emitter.py:1147-1158

`_generate_skybox()` sizes the skybox to the current AABB, then `_expand_instance()` adds new brushes outside that AABB. Result: instance-added brushes are outside the skybox → leak to void. Same problem with spawn validation: instance-added `info_player_start` is never validated.

**Fix:** Move `_expand_instance` BEFORE both `_generate_skybox` and `_validate_player_spawns`.

### 7. Displacement normals wrong for any face not on `+Z` (ME-001, ME-002)
**File:** displacement.py:241-243, 253

`normal_vec[fixed_axis] = 1.0` always uses `+1` regardless of which way the face actually points. For `face = bottom` / `west` / `south` / `-x` / `-y` / `-z`, normals point the wrong way → inverted shading, broken collisions, "DISPINFO" warnings.

Also `startposition` is emitted in `(a, b, fixed)` projection order, not `(x, y, z)` world order — wrong for any non-`+Z` face.

**Fix:** Derive the sign from the matched side's outward normal. Build the startposition tuple in world-coordinate order explicitly.

### 8. `normal_to_angles` returns wrong rotation for `+Z` (floor) face (ME-004)
**File:** face_ref.py:446-464

For a floor placement (normal = `(0, 0, 1)`), the formula returns `pitch = -90°`. Any prop placed with `align to normal` on a floor is rotated 90° around Y, lying on its side. Affects all floor-mounted props.

**Fix:** Use `pitch = math.degrees(math.atan2(math.sqrt(nx*nx + ny*ny), nz))` (which gives 0 for `+Z`, 90 for horizontal), OR short-circuit for the `+Z` case.

### 9. `parse_coord` implicit-addition bug (FE-006)
**File:** parser.py:414-417

`origin = ($w 5 0)` parses as `(w+5, 0, 0)` instead of `(w, 5, 0)`. The `elif self.peek().type == NUMBER:` branch silently treats a bare number after `$var` as additive. Affects every coord parsed via `parse_coord` (NOT via `_parse_coord_with_arith` — the two coord parsers disagree).

**Fix:** Delete lines 414-417. `_parse_coord_with_arith` is the correct behavior.

### 10. `parse_place_on` / `parse_scatter` `on` syntax only consume one IDENT (FE-009)
**File:** parser.py:1026, 1808

`place on w.face[2]` and `scatter "s" on w.face[2]` both fail because the parser doesn't consume the `[N]` / `(normal ...)` suffix. The lexer merges `wall1.top` into one IDENT but `wall1.face[2]` produces multiple tokens. The fix already applied to `parse_face_ref_list` (cubemap `sides`) was NOT applied to these two contexts.

Result: 4 of 6 documented face-ref forms are broken in place-on and scatter-on contexts. Only axis-alias forms work.

**Fix:** Extract the suffix-consuming logic from `parse_face_ref_list` into a shared helper (`_consume_face_ref_tokens()`) and call it from all three sites.

### 11. Cylinder axis=x / axis=y caps have outward winding (ME-003)
**File:** brush_helpers.py:280-284

The fix added axis x/y support to `cylinder()` but the cap face winding is OUTWARD (convention is INWARD). `fix_winding` masks this at emit time, but `face_ref` lookups return the wrong face — `cyl1.east` resolves to the WEST cap.

**Fix:** Swap `p2` and `p3` in all four cap `make_side` calls to flip the winding.

---

## P1 — Significant bugs (fix next sprint)

| # | Bug | File | Impact |
|---|---|---|---|
| 12 | `parse_cordon` `active = false` ignored | parser.py:1651 | Hardcoded `True` return |
| 13 | `parse_cordon` rejects `mins = (...)` (guide-documented form) | parser.py:1633 | Guide example fails |
| 14 | Invalid hex color silently dropped | parser.py:1425-1453 | Misleading downstream errors |
| 15 | Spawnflag typos silently skipped (`except ValueError: pass`) | parser.py:1591 | `StartsOpn` → spawnflags=32, 0 errors |
| 16 | Preset-not-found is silent | parser.py:1827 | `using "nonexistent"` → 0 errors |
| 17 | `face_override` runs `from emitter import ...` (layering violation) | parser.py | Parser imports emitter, mutates Side at parse time |
| 18 | `face_override` silently drops overrides if sides don't exist yet | parser.py | `face +z { mat = "brick" }` before `box()` is lost |
| 19 | Wedge `direction="n"` wrong winding on 3 faces | brush_helpers.py | face_ref lookups fail |
| 20 | Helper-alias resolution searches ALL brushes, ignores `brush_name` prefix | face_ref.py | `stairs1.treads` returns treads from EVERY stairs |
| 21 | `_HELPER_ALIASES` mapping values are dead (stored, never read) | face_ref.py | 13 alias strings unused |
| 22 | `compute_bary_placement` doesn't validate sum≈1.0 | face_ref.py:424-443 | Silent off-plane placements |
| 23 | `_displacement_placement` drops Z coord for X/Y-face displacements | emitter.py:832-844 | Side-face placements land at wrong height |
| 24 | Inline displacement brushes have `disp.mat` on ALL 6 sides | emitter.py | 5 non-displacement faces should be `tools/toolsnodraw` |
| 25 | `alloc_group_id` and `alloc_id` are dead (zero callers) | emitter.py | Unused counter methods |
| 26 | `check_file` in mapdsl.py is dead (superseded by `validate_file`) | mapdsl.py | Unused function |
| 27 | `fix_winding` docstring contradicts code | emitter.py:159 | Docstring says "outward", code does "inward" — code is right |
| 28 | `_split_brush_by_plane` computes `centroid_val` and discards it | brush_helpers.py | Dead variable |
| 29 | `normals_grid` built in `generate_dispinfo` but never read | displacement.py | Dead code |

---

## P2 — Bloat, Duplication, Maintainability

### Triplication hotspots (consolidate)

1. **`_AXIS_ALIASES` map defined in 3 places** (scatter.py, face_ref.py, displacement.py). Should live in a shared `utils.py` or `axis.py`.

2. **`compute_plane_normal` defined in 3 places** (scatter.py, face_ref.py, displacement.py). Same — consolidate.

3. **5 distinct emit methods** in emitter.py that all do the same boilerplate (`emit_solid`, `emit_entity`, `emit_brush_entity`, `emit_brush_entity_with_brushes`, `emit_overlay_entity`). Could share a `_emit_kv_block()` helper.

4. **VMF key-value formatting** repeated in 50+ places as `lines.append(f'\t\t\t"{key}" "{val}"')`. Should be `emit_kv(lines, indent, key, val)`.

5. **Box-side construction** inlined in `brush_helpers.py` instead of calling `make_box_sides()` from multiple helpers.

### Long functions (>80 lines, candidates for splitting)

- `parser.py:550-720` — `parse_brush` (~170 lines)
- `parser.py:1758-1900` — `parse_scatter` (~140 lines)
- `parser.py:2284-2400` — `_parse_prefab` + `_parse_instance` (~120 lines)
- `emitter.py:1147-1239` — `emit()` entry point (~90 lines)
- `brush_helpers.py:810-1000` — `subtract_brushes` (~190 lines)

### Naming inconsistencies

- Return types: helpers return Brush / list[Brush] / dict / None — no convention.
- `name` parameter sometimes called `brush_name`, `id`, `n` — no consistency.
- Indentation in VMF output: tab characters used, but some emit methods use spaces.
- Error handling: some raise, some return None, some call `record_error`, some `print()`.

### Magic numbers (extract as constants)

- `grid_size = 16` hardcoded in 6+ places (snap_to_grid calls).
- `lightmap_scale = 16` default in 4 places.
- `0.03125` (= 1/32) for UV scale in 3 places.
- `0.001` epsilon for normal comparison in face_ref.py.

---

## Recommended fix order

**Phase 1 (this week, ~2 hours of work):**
1. Fix the 4 infinite-loop sites (FE-001 → FE-004) — 4 lines each.
2. Fix `check` subcommand crash (BE-001) — 1 line.
3. Extend multi-brush guard list (FE-005) — 1 line.
4. Delete `parse_coord` implicit-addition branch (FE-006) — 4 lines.
5. Fix visgroup ID collision (BE-002) — ~5 lines.
6. Move instance expansion before skybox/spawn validation (BE-004, BE-005) — reorder 3 lines.
7. Copy `_displacement` in `fix_winding` (BE-003) — 2 lines.

**Phase 2 (next sprint, ~4 hours):**
8. Extract `_consume_face_ref_tokens()` shared helper (FE-009).
9. Fix `parse_cordon` `active` and `mins =` (FE-007, FE-008).
10. Fix `normal_to_angles` for `+Z` (ME-004).
11. Fix cylinder cap winding for axis=x/y (ME-003).
12. Fix displacement normals for negative-axis faces (ME-001, ME-002).
13. Add `else: self.error(...)` to `parse_color_value` invalid hex (FE-010).
14. Replace `except ValueError: pass` with `record_error` for spawnflag typos (FE-011).

**Phase 3 (cleanup, ~3 hours):**
15. Delete dead code: `alloc_group_id`, `alloc_id`, `check_file`, `_HELPER_ALIASES` values, `normals_grid`, `centroid_val`.
16. Consolidate `_AXIS_ALIASES` + `compute_plane_normal` into shared utils module.
17. Extract `_emit_kv_block()` helper in emitter.
18. Fix `fix_winding` docstring (or, better, the docstring correctly describes intent — leave it; code is right).
19. Audit each long function for splitting opportunities.

**Phase 4 (longer-term, deferred):**
20. Investigate "concave shapes representable as single brushes" in Hammer (user-mentioned, see worklog CSG-FIX entry).

---

## Notes on the audit itself

- All 3 subagents verified critical findings with live `python3`/`timeout` tests where possible.
- The midend audit found that the emitter's `fix_winding` masks a LOT of latent winding bugs in `brush_helpers.py` (cylinder caps, wedge faces). These don't show up in final VMF, but DO show up when face_ref lookups try to find specific faces. The right fix is to make the helpers emit correct winding in the first place, not rely on `fix_winding`.
- The backend audit clarified that preview rendering is NOT in emitter.py — it lives in `/home/z/scatter_impl/preview/` (out of scope). The brief's claim that "emitter also runs preview" was inaccurate.
- `light_environment` is a user-declared entity shortcut, NOT auto-generated by `skybox = auto` — the brief's hint about that was a false alarm.

---

## Files for the user to look at

- **This synthesis:** `/home/z/my-project/scripts/audit_v4/SYNTHESIS.md`
- **Frontend report:** `/home/z/my-project/scripts/audit_v4/frontend_audit.md` (755 lines)
- **Midend report:** `/home/z/my-project/scripts/audit_v4/midend_audit.md` (1206 lines)
- **Backend report:** `/home/z/my-project/scripts/audit_v4/backend_audit.md` (784 lines)
- **Worklog entries:** `/home/z/my-project/worklog.md` (sections AUDIT-V4-A, AUDIT-V4-B, AUDIT-V4-C at the bottom)
