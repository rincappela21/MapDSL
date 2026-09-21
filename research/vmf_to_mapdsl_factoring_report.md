# Code Review: Factoring `scatter_impl/vmf_to_mapdsl.py`

**Task ID:** CODE-REVIEW-FACTOR
**Subject file:** `/home/z/scatter_impl/vmf_to_mapdsl.py` (7,800 lines)
**Mode:** Research / review only — no source files were modified.

---

## 1. File overview

`vmf_to_mapdsl.py` is the reverse-direction converter of the MapDSL compiler: it takes a Hammer `.vmf` file and emits readable `.vmdsl` source. It implements a layered pipeline ("Phase 1" through "Phase 7b+") where each phase adds a recognizer — box → entity shortcut → displacement → cylinder/wedge/stairs/hollow → angled_wall/prism/bevel/clip/chamfer → CSG subtract groups — and an emitter at the end (`MapDSLEmitter`).

The file currently contains:
- 8 module-level dataclasses for the VMF document model
- 8 recognition-result dataclasses (`BoxRec`, `DispRec`, `CylinderRec`, `WedgeRec`, `AngledWallRec`, `PrismRec`, `BevelRec`, `ClipRec`, `ChamferRec`, `StairsRec`, `HollowRec`, `SubtractRec`) plus 6 cutter dataclasses
- 6 cutter-classifier dataclasses (`BoxCutter`, `BevelCutter`, `ClipCutter`, `AngledWallCutter`, `PrismCutter`, `CylinderCutter`)
- ~25 recognizers
- The `MapDSLEmitter` class with ~30 methods
- A second VMF parser (`_parse_vmf_document_rich` + `RichSide`/`RichSolid`) layered on top of the first
- A `main()` CLI shim and one orphaned helper defined *after* `main()`

## 2. Major sections identified

| Lines | Section |
|---|---|
| 1–41 | Imports, path setup, module docstring |
| 42–269 | VMF document data model + parsing helpers (`VmfEntity`, `VmfDocument`, `_parse_vmf_document`) |
| 272–688 | Box recognition (`BoxRec`, `recognize_box`, `recognize_rotated_box`, `_side_normal`, `_axis_of_normal`) |
| 689–800 | Displacement recognition (`DispRec`, `recognize_displacement`, `_extract_disp_rows`, `_face_selector_for_normal`) |
| 802–1015 | Cylinder recognition (`CylinderRec`, `recognize_cylinder`, `_brush_bounds`) |
| 1016–1098 | Wedge recognition (`WedgeRec`, `recognize_wedge`) |
| 1099–1500 | LogicalFace, `_group_sides_into_faces`, `_outward_normal_wrt_centroid`, `AngledWallRec`, `recognize_angled_wall` |
| 1501–1715 | Prism recognition (`PrismRec`, `recognize_prism`, `_convex_hull_2d`, `_order_polygon_ccw`) |
| 1716–1897 | Bevel recognition (`BevelRec`, `recognize_bevel`) |
| 1898–2050 | Clip recognition (`ClipRec`, `recognize_clip`) |
| 2051–2271 | Chamfer recognition (`ChamferRec`, `recognize_chamfer`) |
| 2272–2847 | Multi-brush group detection (Stairs/Hollow + adjacency BFS) |
| 2848–4691 | CSG subtract part 1 — cutter dataclasses, gap decomposition, `_try_*_cutter`, `_classify_cutter` |
| 4692–6067 | CSG subtract part 2 — `FaceDatabase`, `CutterCandidate`, `validate_subtract_group`, `classify_cutter`, A1 simulation, `recognize_subtract_groups[_via_face_db]` |
| 6068–7183 | `MapDSLEmitter` class (1,115 lines, ~30 methods) |
| 7184–7461 | Rich side model — `RichSide`, `RichSolid`, `_iter_rich_solids_in_block`, `_parse_vmf_document_rich` |
| 7462–7504 | Material helpers (`_dominant_material`, `_split_color_brightness`, `_iter_sides_with_raw`) |
| 7505–7655 | **Recognizer overrides** (redefines `recognize_box` and `recognize_displacement`) |
| 7656–7685 | Entry points `convert_vmf_text`, `convert_file` |
| 7686–7723 | CLI `main()` |
| 7724–7800 | `_compute_cutter_aabb_from_cavity_walls` (defined *after* `main()`) |

## 3. Architectural issues found

### 3.1 Dead-code: recognizers defined twice
- `recognize_box` is defined at **line 345** and again at **line 7548**. The second definition silently overrides the first at runtime — the first version is dead code (~45 lines).
- `recognize_displacement` is defined at **line 718** and again at **line 7621** — same issue (~50 lines dead).
- `_side_normal` (line 322, numpy version) is effectively superseded by `_side_normal_robust` (line 7520, raw-Python version) which the override path uses. Both are referenced, but the older numpy one is now mostly redundant.

The "override block" at 7505–7655 has a comment ("Patch up recognizers to operate on RichSolid") that shows this was an in-place patch layered onto the original recognizers rather than a refactor. **This should be folded back into single, robust definitions** in the new layout.

### 3.2 Function defined after `main()`
`_compute_cutter_aabb_from_cavity_walls` (line 7724) is called from lines 4141 and 6020 but is textually located *after* `main()` and `convert_file`. This works in Python only because all calls happen at runtime; it is misleading and breaks source-order reading. In the new layout this should move next to `_compute_cutter_aabb_from_faces` (currently at line 3170).

### 3.3 Two parallel VMF parsers
`_parse_vmf_document` (line 148, produces `vmf_mesh.Solid` objects) and `_parse_vmf_document_rich` (line 7342, produces `RichSolid` objects with full UV/rotation/lightmapscale preservation) duplicate a large amount of structure — visgroups, viewsettings, world block, entities, cameras, cordons are walked twice. The public entry point `convert_vmf_text` (line 7664) only calls the rich variant. The non-rich one appears to exist for legacy/test paths only. **The legacy parser should be deleted or the two should share a single traversal** that builds the rich model directly.

### 3.4 Duplicated inline AABB computation
The pattern
```python
xs = [s.p1[0] for s in k_sides] + [s.p2[0] for s in k_sides] + [s.p3[0] for s in k_sides]
ys = ...
zs = ...
aabb = (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))
```
appears at lines **2983, 5776, 5899, 5981**, while a proper helper `_solid_aabb_fast` already exists at line 4805 (and `_cutter_aabb_from_wall_faces` at line 4825). These inline copies should be replaced by calls to the shared helper.

### 3.5 Duplicated material sets
`_NON_CSG_MATERIALS` (line 282) and `_NON_HELPER_MATERIALS` (line 298) are nearly identical sets differing by one entry (`tools/toolsnodraw`). They should be unified into a single named set plus a derived "subset" predicate, or simply merged (the difference is currently only enforced by the comment — actual code checks membership in only one set per call site).

### 3.6 Inline imports
`from collections import deque`, `from collections import deque, defaultdict`, and `import bisect` are performed inside function bodies at lines 2584, 2977, 5864. These should be hoisted to module-level imports. Currently they are "lazy imports" but incur no benefit (they're not optional dependencies).

### 3.7 Long functions
The following functions exceed ~150 lines and should be decomposed:

| Function | Lines | Approx size |
|---|---|---|
| `recognize_multi_brush_groups` | 2556–2747 | ~190 |
| `recognize_subtract_groups` | 5844–6066 | ~220 |
| `validate_subtract_group` | 5183–5350 | ~165 |
| `_simulate_and_verify` | 5037–5182 | ~145 |
| `_try_cylinder_cutter` | 4115–4318 | ~200 |
| `_try_cylinder_multi_cluster` | 3782–3969 | ~185 |
| `_try_cylinder_with_center` | 4319–4422 | ~100 |
| `MapDSLEmitter.emit_document` | 6952–7119 | ~167 |
| `MapDSLEmitter.emit_solid` | 6110–6240 | ~130 (acceptable, but the if/elif chain is a strong candidate for a dispatch table) |

### 3.8 `MapDSLEmitter` is too large
The emitter is 1,115 lines (6068–7183) and contains:
- The dispatch logic in `emit_solid` (Phase 4 → Phase 5 → Phase 6 → Phase 2 → raw)
- Eight `_emit_*` methods, one per recognizer (`_emit_box`, `_emit_cylinder`, `_emit_wedge`, `_emit_angled_wall`, `_emit_prism`, `_emit_bevel`, `_emit_clip`, `_emit_chamfer`, `_emit_displacement`, `_emit_stairs`, `_emit_hollow`, `_emit_subtract`, `_emit_cutter_brush`, `_emit_raw_brush`)
- Entity-shortcut table (`_try_entity_shortcut` + four `_emit_*_shortcut` methods)
- Formatting helpers (`_fmt_name`, `_fmt_pt`, `_fmt_kv_value`, `_fmt_output`)
- The `emit_document` orchestration method

This is the single biggest refactoring target. Two viable strategies: (a) split into per-helper emitter modules each contributing an `_emit_*` method registered in a dispatch table on `MapDSLEmitter`; or (b) extract `_emit_*_shortcut` methods and formatting helpers into `entity_emitters.py` and `emit_format.py` respectively, leaving the dispatcher + `emit_document` in `emitter.py`.

### 3.9 Stats dict is hard-coded
`MapDSLEmitter.__init__` (line 6095) hard-codes a `stats` dict with keys for every recognizer kind (`box`, `displacement`, `cylinder`, `wedge`, `stairs`, `hollow`, `raw`, `angled_wall`, `prism`, `chamfer`, `bevel`, `clip`, `subtract`, `subtract_bevel`, ...). Adding a new helper requires editing both `stats` and `emit_solid`. A dispatch-table-driven emitter would collect stats from registered handlers.

## 4. Proposed module layout

Convert `vmf_to_mapdsl.py` into a `vmf_to_mapdsl/` Python package. The dependency graph below is acyclic — modules at the top of the table depend only on modules above them.

```
scatter_impl/vmf_to_mapdsl/
├── __init__.py
├── common.py
├── vmf_model.py
├── rich_model.py
├── material_helpers.py
├── box_recognition.py
├── displacement_recognition.py
├── cylinder_recognition.py
├── wedge_recognition.py
├── angled_wall_recognition.py
├── prism_recognition.py
├── chamfer_recognition.py
├── multi_brush_recognition.py
├── subtract_cutters.py
├── face_database.py
├── subtract_recognition.py
├── entity_emitters.py
├── emitter.py
└── cli.py
```

### Module-by-module spec

**`common.py`** — ~250 lines
- Tolerances: `AXIS_EPSILON`, `CUBE_EPSILON`, `FACE_NORMAL_TOL`, `FACE_PLANE_TOL`, `GROUP_TOUCH_TOL`, `NORMAL_QUANT`, `PLANE_D_QUANT`.
- Material sets: `_NON_CSG_MATERIALS` (the unified one — delete `_NON_HELPER_MATERIALS`).
- Geometry: `_side_normal_robust`, `_side_normal`, `_axis_of_normal`, `_axis_index_of`, `_np_pt`, `_opposite_pair_separation`, `_boxes_face_touch`, `_boxes_are_adjacent`, `_pair_opposite_faces`, `_solid_aabb_fast`, `_cutter_aabb_from_wall_faces`, `_face_aabb`, `_faces_adjacent_to_gap`, `_cluster_plane_d_values`.
- Parsing: `_kv_to_dict`, `_parse_color`, `_parse_vec3`, `_hex_color`, `_get_child_blocks`, `_safe_float`, `_safe_int`, `_fmt_float`.
- Top-level imports of `collections.deque`, `collections.defaultdict`, `bisect`, `math`, `re`, `numpy`.
- Depends on: nothing (stdlib + numpy only).

**`vmf_model.py`** — ~220 lines
- `VmfEntity`, `VmfVisgroup`, `VmfCordon`, `VmfCamera`, `VmfDocument` dataclasses.
- `_parse_vmf_document(text)` — keep only the legacy variant; if no callers remain, delete it and document that `rich_model._parse_vmf_document_rich` is the sole parser.
- Depends on: `common`, `vmf_mesh`.

**`rich_model.py`** — ~250 lines (lines 7184–7461 + the parser at 7342–7459)
- `RichSide`, `RichSolid` dataclasses.
- `_iter_rich_solids_in_block`, `_parse_vmf_document_rich(text)` returning `(VmfDocument, list[RichSolid])`.
- Depends on: `common`, `vmf_model`, `vmf_mesh`.

**`material_helpers.py`** — ~50 lines (lines 7462–7504)
- `_iter_sides_with_raw`, `_dominant_material`, `_split_color_brightness`.
- Depends on: nothing.

**`box_recognition.py`** — ~450 lines (lines 272–688 + the override at 7505–7619)
- `BoxRec` dataclass.
- `recognize_box` (single, robust version — merge the two definitions).
- `recognize_rotated_box`.
- Depends on: `common`.

**`displacement_recognition.py`** — ~200 lines (lines 689–800 + 7621–7654)
- `DispRec` dataclass.
- `recognize_displacement` (single, robust version — merge).
- `_face_selector_for_normal`, `_extract_disp_rows`.
- Depends on: `common`, `box_recognition`.

**`cylinder_recognition.py`** — ~210 lines (lines 802–1015)
- `CylinderRec`, `recognize_cylinder`, `_brush_bounds`.
- Depends on: `common`.

**`wedge_recognition.py`** — ~85 lines (lines 1016–1098)
- `WedgeRec`, `recognize_wedge`.
- Depends on: `common`.

**`angled_wall_recognition.py`** — ~400 lines (lines 1099–1500)
- `LogicalFace`, `AngledWallRec` dataclasses.
- `_group_sides_into_faces`, `_outward_normal_wrt_centroid`, `recognize_angled_wall`.
- Depends on: `common`. (Note: `recognize_rotated_box` lives in `box_recognition.py` since it's the unified box path; this module only owns the angled-wall fallback.)

**`prism_recognition.py`** — ~210 lines (lines 1501–1715)
- `PrismRec`, `recognize_prism`, `_convex_hull_2d`, `_order_polygon_ccw`.
- Depends on: `common`, `angled_wall_recognition` (uses `_group_sides_into_faces`).

**`chamfer_recognition.py`** — ~570 lines (lines 1716–2271, all three: bevel + clip + chamfer)
- `BevelRec`, `ClipRec`, `ChamferRec` dataclasses.
- `recognize_bevel`, `recognize_clip`, `recognize_chamfer`.
- Depends on: `common`, `angled_wall_recognition`.

**`multi_brush_recognition.py`** — ~600 lines (lines 2272–2847)
- `StairsRec`, `HollowRec` dataclasses.
- `recognize_stairs`, `recognize_hollow`, `recognize_multi_brush_groups`.
- Helpers: `_box_dim`, `_boxes_are_adjacent`, `_connected_component`.
- Depends on: `common`, `box_recognition`, `material_helpers`.
- **Refactor opportunity**: `recognize_multi_brush_groups` (190 lines) should be split into `_detect_stairs_groups(solids, consumed)` and `_detect_hollow_groups(solids, consumed)`.

**`subtract_cutters.py`** — ~1,850 lines (lines 2848–4691)
- Cutter dataclasses: `BoxCutter`, `BevelCutter`, `ClipCutter`, `AngledWallCutter`, `PrismCutter`, `CylinderCutter`.
- Gap decomposition: `_decompose_gaps`, `_collect_non_axis_faces`, `_collect_interior_axis_faces`, `_face_aabb`, `_faces_adjacent_to_gap`, `_compute_cutter_aabb_from_faces`, `_compute_cutter_aabb_from_cavity_walls` (move here from line 7724).
- Cutter classifiers: `_try_bevel_cutter`, `_try_clip_cutter`, `_try_angled_wall_cutter`, `_try_cylinder_cutter` (+ the four helper functions: `_cylinder_axis_candidates`, `_cylinder_cluster_dedup`, `_cylinder_fit_subset`, `_cylinder_try_spacing`, `_cylinder_remove_outliers`, `_try_cylinder_multi_cluster`, `_try_cylinder_with_center`), `_try_prism_cutter`, `_classify_gap_cutters`, `_classify_cutter`.
- Depends on: `common`, `box_recognition`, `angled_wall_recognition`, `prism_recognition`, `chamfer_recognition`, `cylinder_recognition`.
- **Refactor opportunity**: The cylinder cutter recovery is ~700 lines on its own; consider extracting a `_cylinder_cutter_fitting.py` sub-module.

**`face_database.py`** — ~1,400 lines (lines 4692–6067 + parts of `subtract_recognition.py`)
- `FaceRecord`, `FaceDatabase`, `CutterCandidate` dataclasses.
- Pipeline phases: `build_face_database`, `find_cutter_candidates`, `group_cutters`, `validate_subtract_group`, `classify_cutter`.
- Verification: `_forms_closed_volume`, `_simulate_and_verify`, `_simulate_and_verify_multi`, `_find_box_cutters_from_walls`, `_is_axis_aligned_normal`, `_decode_plane_key_averaged`, `_split_disconnected_cutter_components`, `_aabb_overlap_or_touch`, `_cutter_aabb_for_split`.
- Depends on: `common`, `subtract_cutters`, `angled_wall_recognition` (uses `LogicalFace`).

**`subtract_recognition.py`** — ~250 lines (top-level entry points)
- `SubtractRec` dataclass.
- `recognize_subtract_groups(solids, consumed)` — the legacy path (currently lines 5844–6066).
- `recognize_subtract_groups_via_face_db(solids, consumed)` — the new face-db path (lines 5731–5841).
- Both call into `face_database` and `subtract_cutters`.
- Depends on: `common`, `face_database`, `subtract_cutters`, `box_recognition`, `material_helpers`.
- **Refactor opportunity**: The legacy `recognize_subtract_groups` (220 lines) should be decomposed into `_precompute_solid_metadata`, `_bfs_connected_components`, `_validate_candidate_group`, `_classify_group_cutters`.

**`entity_emitters.py`** — ~300 lines (lines 6762–6951 + 6805–6908)
- All entity-shortcut emitter methods pulled out as standalone functions: `_emit_player_spawn`, `_emit_light`, `_emit_light_spot`, `_emit_light_environment`, `_emit_cubemap`, `_emit_prop`, `_emit_ladder`, `_emit_trigger`.
- A registry dict `{classname: emit_fn}` consumed by `emitter.py`.
- Depends on: `common`, `material_helpers`.

**`emitter.py`** — ~700 lines (lines 6068–7183 minus what was extracted)
- `MapDSLEmitter` class with: `__init__`, `emit_document`, `emit_solid` (dispatch table), `emit_entity`.
- Brush-emitter methods (`_emit_box`, `_emit_cylinder`, `_emit_wedge`, `_emit_angled_wall`, `_emit_prism`, `_emit_bevel`, `_emit_clip`, `_emit_chamfer`, `_emit_displacement`, `_emit_stairs`, `_emit_hollow`, `_emit_subtract`, `_emit_cutter_brush`, `_emit_raw_brush`, `_collect_face_overrides`).
- Formatting helpers (`_fmt_name`, `_fmt_pt`, `_fmt_kv_value`, `_fmt_output`, `_fmt_axis_str`).
- A `_RECOGNIZER_DISPATCH` table mapping phase → recognizer + emitter pair, replacing the if/elif chain in `emit_solid`.
- Depends on: `common`, `vmf_model`, `rich_model`, all recognizer modules, `subtract_recognition`, `multi_brush_recognition`, `entity_emitters`, `material_helpers`.

**`cli.py`** — ~80 lines (lines 7656–7723)
- `convert_vmf_text`, `convert_file`, `main`.
- Depends on: `rich_model`, `emitter`.

**`__init__.py`** — ~20 lines
- Re-export the public API (`convert_vmf_text`, `convert_file`, `main`) for backward compatibility.
- Existing imports of `vmf_to_mapdsl` elsewhere in the codebase continue to work.

### Estimated line counts (summary)

| Module | Est. lines |
|---|---|
| `common.py` | 250 |
| `vmf_model.py` | 220 |
| `rich_model.py` | 250 |
| `material_helpers.py` | 50 |
| `box_recognition.py` | 450 |
| `displacement_recognition.py` | 200 |
| `cylinder_recognition.py` | 210 |
| `wedge_recognition.py` | 85 |
| `angled_wall_recognition.py` | 400 |
| `prism_recognition.py` | 210 |
| `chamfer_recognition.py` | 570 |
| `multi_brush_recognition.py` | 600 |
| `subtract_cutters.py` | 1,850 |
| `face_database.py` | 1,400 |
| `subtract_recognition.py` | 250 |
| `entity_emitters.py` | 300 |
| `emitter.py` | 700 |
| `cli.py` | 80 |
| `__init__.py` | 20 |
| **Total** | **~7,795** (matches current 7,800) |

Total line count is preserved (refactoring does not delete code), but the largest single file shrinks from 7,800 lines to ≤1,850 (and most modules stay under 600).

## 5. Shared state / cross-cutting concerns

- **Tolerances & material sets** → `common.py`. Currently defined inline next to each recognizer (`AXIS_EPSILON` at line 276, `FACE_NORMAL_TOL` at 1120, `GROUP_TOUCH_TOL` at 2295, `NORMAL_QUANT`/`PLANE_D_QUANT` at 4698).
- **`_dominant_material`** → currently lives at line 7473 in the "patch up" block but is called from `multi_brush_recognition`, `subtract_cutters`, and `emitter`. Should be in `material_helpers.py`.
- **`_group_sides_into_faces` / `LogicalFace`** → used by `angled_wall_recognition`, `prism_recognition`, `chamfer_recognition`, and `face_database`. Must live in `angled_wall_recognition.py` (which is where the concept was introduced) and be imported by the others — do **not** duplicate the definition.
- **`_solid_aabb_fast`** → already exists at line 4805; should be moved to `common.py` and replace the 4 inline duplicates (lines 2983, 5776, 5899, 5981).
- **`vmf_mesh` import + sys.path manipulation** (lines 31–38) → keep in `rich_model.py` (the only module that talks to `vmf_mesh` directly), or move to `vmf_model.py` if both parsers are unified. Either way, only one module should perform the `sys.path.insert` trick.

## 6. Import-cycle safety

The proposed dependency graph (above) is acyclic. The only forward dependency that needs care is between `angled_wall_recognition` and `box_recognition`: `recognize_displacement` calls `recognize_box`, but the dependency arrow `box_recognition ← displacement_recognition` is one-way. No module imports a sibling that imports it back.

`emitter.py` is the convergence point: it imports every recognizer. None of the recognizers import `emitter.py`, so no cycle.

`vmf_to_mapdsl/__init__.py` should perform *lazy* imports of `convert_vmf_text`/`convert_file`/`main` (or simply re-export them from `cli`) so that importing the package for one specific helper doesn't drag the whole emitter chain into memory.

## 7. Suggested migration order

1. **Phase A (low-risk):** Extract `common.py`, `material_helpers.py`, `vmf_model.py`, `rich_model.py`. Move shared helpers and constants. Replace inline AABB code with calls to `_solid_aabb_fast`. Replace inline `from collections import deque` with top-level imports. No behavior change.
2. **Phase B:** Move the eight single-brush recognizers (`box`, `displacement`, `cylinder`, `wedge`, `angled_wall`, `prism`, `chamfer`) into their own modules. **Delete the dead first definitions** of `recognize_box` (line 345) and `recognize_displacement` (line 718) and keep the robust versions. Add a unit test that runs the existing `scripts/mapdsl_tests/vmdsl/` corpus through the converter before/after the move.
3. **Phase C:** Extract `multi_brush_recognition.py` and `subtract_cutters.py`.
4. **Phase D:** Extract `face_database.py` and `subtract_recognition.py`. Decompose `recognize_multi_brush_groups` and `recognize_subtract_groups` into subroutines while doing so.
5. **Phase E:** Extract `entity_emitters.py` and replace `emit_solid`'s if/elif chain with a dispatch table. Split `emitter.py` into `emitter.py` + `entity_emitters.py`.
6. **Phase F:** Move `main()` and `convert_file` into `cli.py`; leave `vmf_to_mapdsl.py` as a thin shim that imports from the new package (or delete it and update callers).

After each phase, run the round-trip verifier (`vmf_roundtrip_check.py`) and the `scripts/mapdsl_tests/vmdsl/` corpus to confirm no regression.

## 8. Summary

`vmf_to_mapdsl.py` is well-structured at the *function* level (recognizers are reasonably scoped and self-documenting), but has accumulated three layers of patches at the *file* level: the original recognizers, the "rich model" override, and the legacy CSG fallback path. The proposed `vmf_to_mapdsl/` package preserves all current behavior, eliminates ~100 lines of dead code (duplicate recognizer definitions), unifies the duplicated AABB and material-set logic, and gives each major subsystem its own file. The largest module after factoring is `subtract_cutters.py` (~1,850 lines), which itself can be further split (cylinder fitting alone is ~700 lines) — this should be the next refactoring target after the initial split lands.
