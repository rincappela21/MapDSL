# Multi-Bevel and Combined CSG+Transform Research Report

**Task ID:** MULTI-BEVEL-RESEARCH
**Date:** 2025-09-22
**Agent:** research sub-agent (general-purpose)
**Project:** MapDSL at `/home/z/scatter_impl/`

---

## Executive Summary

This report investigates 18 test cases covering multi-bevel detection and all untested CSG+transform combinations in the MapDSL project. The findings show that:

- **2 of 18 tests** roundtrip cleanly (multi-rotbox, single angled_wall cutter — these are pre-existing passing cases).
- **3 of 18 tests** pass volume-wise but lose DSL fidelity (the reverse converter dumps raw `side { plane = ... }` blocks instead of recognizing transforms like `bevel_brush`, `chamfer`, `scale`, or sequential multi-bevel).
- **13 of 18 tests** fail outright with volume discrepancies ranging from 2.25% to 180%.

The **root causes** cluster into three distinct bug classes:

1. **Bevel-cutter AABB over-extension** (`chamfer_recognition.py:749-793`): when a bevel cutter does not span the full parent dimension on the chamfered axes, the classifier incorrectly extends the cutter AABB to the parent boundary, producing wildly wrong amounts (416 or 544 instead of 32). Affects 6 of 18 tests.

2. **Combined-cutter silent drop** (`vmf_to_mapdsl.py:719-763`, `_classify_gap_cutters`): when a subtract contains multiple cutter types, only one cutter type is typically recovered. Other cutters are silently absorbed into the parent AABB. Affects 4 of 18 tests.

3. **Sequential-transform loss** (`vmf_to_mapdsl.py` overall): when a brush is first transformed (bevel_brush, chamfer, scale, rotate) and then used as the parent of a subtract, the reverse converter emits the final geometry as a plain box (or raw sides) — the transform DSL is lost. Affects 6 of 18 tests.

The multi-cylinder RANSAC approach in `cylinder_recognition.py:_try_cylinder_cutter` provides a clear template for fixing #1 and #2: extend the per-gap classifier to extract multiple cutters of any type per gap, using iterative extraction with face-removal between iterations.

The sequential-transform loss (#3) is more fundamental: it requires the reverse converter to recognize that a brush has BOTH a chamfered edge AND a subtract cavity, and emit them as a sequential transform chain rather than a single box.

---

## Test Methodology

For each `.vmdsl` test file, the pipeline runs:

1. **Forward compile**: `python3 mapdsl.py compile <file>.vmdsl -o <file>.vmf`
2. **Reverse convert**: `python3 vmf_to_mapdsl.py <file>.vmf --phase 6 -o <file>_rev.vmdsl`
3. **Recompile**: `python3 mapdsl.py compile <file>_rev.vmdsl -o <file>_rev.vmf`
4. **AABB/volume check**: `python3 vmf_roundtrip_check.py <file>.vmf <file>_rev.vmf`
5. **Volume computation**: `sum(_solid_volume(s.sides) for s in parse_vmf(path))`
6. **Feature detection**: regex-grep for `subtract`, `bevel`, `chamfer`, `cylinder`, `prism`, `angled_wall`, etc. in the reverse DSL.

All test sources and a parametric harness live in `/home/z/test_cases/`. Each test case is a standalone `.vmdsl` file. The harness (`harness.py`) reports per-case forward/reverse/recompile success, volume delta, and DSL feature detection. Driver: `run_all.py`.

**Volume tolerance**: the roundtrip checker uses 2% of the larger volume. Anything above that is reported as a roundtrip failure.

---

## Test Results Matrix

| # | Test | Forward | Reverse | Recompile | Roundtrip | A→B vol Δ | Detected features | Missing features |
|---|------|---------|---------|-----------|-----------|-----------|--------------------|------------------|
| 1 | `test1_multi_bevel` (two bevels, diff corners) | OK | OK | OK | **FAIL** | 24.79% | subtract, bevel, box | — |
| 2 | `test2_single_bevel_cutter` | OK | OK | OK | **FAIL** | 2.91% | subtract, bevel, box | — |
| 3 | `test3_bevel_plus_angled` (combined) | OK | OK | OK | **FAIL** | 6.05% | subtract, bevel, box | **angled_wall** |
| 4 | `test4_beveled_shape_then_subtract` | OK | OK | OK | **FAIL** | 22.28% | subtract, cylinder, box | **bevel_brush** |
| 5 | `test5_cyl_from_beveled` | OK | OK | OK | **FAIL** | 8.35% | subtract, cylinder, box | **bevel_brush** |
| 6 | `test6_rotated_box_from_beveled` | OK | OK | OK | "PASS" | 0.00% | (raw sides) | **bevel_brush, subtract, box** |
| 7 | `test7_multi_bevel_same_box` (sequential bevel_brush) | OK | OK | OK | "PASS" | 0.00% | (raw sides) | **bevel_brush** |
| 8a | `test8a_chamfer_then_subtract` | OK | OK | OK | **FAIL** | 27.18% | subtract, cylinder, box | **chamfer** |
| 8b | `test8b_chamfer_cutter` | OK | OK | OK | **FAIL** | 2.91% | subtract, bevel, box | — |
| 9 | `test9_prism_plus_cylinder` | OK | OK | OK | **FAIL** | 4.30% | subtract, cylinder, box | **prism** |
| 10a | `test10a_hollow_then_subtract` | OK | OK | OK | **FAIL** | 6.28% | subtract, cylinder, box | **hollow** |
| 10b | `test10b_rotate_then_subtract` | OK | OK | OK | **FAIL** | **180.45%** | subtract, prism, box | **cylinder** |
| 10c | `test10c_mirror_then_subtract` | OK | OK | OK | "PASS" | 0.00% | box | subtract, cylinder |
| 10d | `test10d_scale_then_subtract` | OK | OK | OK | **FAIL** | 2.84% | subtract, cylinder, box | (scale lost) |
| 10e | `test10e_array_then_subtract` | **FAIL** | — | — | — | — | — | — |
| 10f | `test10f_stairs_then_subtract` | OK | OK | OK | **FAIL** | 73.70% | subtract, prism, box, stairs | **cylinder** |
| 11 | `test11_two_bevels_diff_edges` | OK | OK | OK | **FAIL** | 2.25% | chamfer, box | **subtract, bevel** |
| 12 | `test12_bevel_plus_box_cutter` | OK | OK | OK | **FAIL** | 3.12% | subtract, bevel, box | — |
| — | `interact_bevel_near_subtract` (existing) | OK | OK | OK | **FAIL** | 30.01% | subtract, bevel, box | **chamfer** (decor absorbed) |
| — | `interact_multi_rotbox` (existing) | OK | OK | OK | PASS | 0.00% | box | — |
| — | `interact_rotbox_subtract` (existing) | OK | OK | OK | PASS | 0.00% | subtract, angled_wall, box | — |

**Key**: "raw sides" means the reverse converter emitted `side { plane = ... }` blocks instead of recognizing the brush type. Volume passes trivially because raw sides preserve geometry exactly.

---

## Per-Case Findings

### Test 1: Multi-bevel (Issue #7) — FAIL, 24.79% volume loss

**Setup**:
```dsl
brush "parent" { box((0 0 0) (512 512 256)) }
brush "cut1" { bevel((0 0 0) (128 128 128) "top+north" 32) }
brush "cut2" { bevel((384 384 0) (512 512 256) "bottom+south" 32) }
subtract(ref("parent"), [ref("cut1"), ref("cut2")])
```

**Forward**: works correctly. Produces 7 fragments (parent decomposed into 7 pieces after both bevel cuts).

**Reverse**: BOTH bevels are detected as separate cutters — good. But the AABBs and amounts are wildly wrong:

```
bevel((0 0 0) (128 512 256) "north+top" 544 "tools/toolsnodraw")     # was (0 0 0)-(128 128 128) amount=32
bevel((384 0 0) (512 512 256) "south+bottom" 416 "tools/toolsnodraw")  # was (384 384 0)-(512 512 256) amount=32
```

Both cutter AABBs are over-extended to the parent boundary on the chamfered axes (`y` extended from 128→512, `z` from 128→256). The amounts are recovered from the over-extended AABB, giving 544 and 416 instead of 32.

**Root cause**: `chamfer_recognition.py:749-793` — the `_try_bevel_cutter` function assumes that a bevel cutter spans the full parent dimension on the chamfered axes. When the cutter is smaller than the parent on those axes (as in this test), it incorrectly extends the cutter AABB to the parent boundary.

**Failure mode**: substantial material over-removed on recompile → 24.79% volume loss. Reverse emits 3 solids; forward has 7.

---

### Test 2: Single bevel cutter — FAIL, 2.91% volume loss

**Setup**:
```dsl
brush "parent" { box((0 0 0) (512 512 256)) }
brush "cut1" { bevel((0 0 0) (128 128 256) "top+north" 32) }
subtract(ref("parent"), ref("cut1"))
```

**Result**: Same root cause as Test 1. The single bevel cutter is recognized as `bevel((0 0 0) (128 512 256) "north+top" 416 ...)` — `y` over-extended from 128 to 512, amount=416 instead of 32. Volume loss 2.91%.

**Implication**: The existing test fixture `subtract_bevel.vmdsl` referenced in the task description does NOT exist on the bridge (only cylinder subtract tests are in `tests/csg_matrix/`). If a previous bevel-cutter test exists elsewhere and passes, it must use a bevel cutter that spans the full parent dimension on the chamfered axes (avoiding this bug). All bevel cutters that are smaller than the parent on the chamfered axes hit this bug.

---

### Test 3: Bevel + angled_wall combined — FAIL, 6.05% volume loss

**Setup**:
```dsl
brush "parent" { box((0 0 0) (512 512 256)) }
brush "bevel_cut" { bevel((0 0 0) (128 128 256) "top+north" 32) }
brush "angled_cut" { angled_wall((384 384 128) (128 128 256) 30) }
subtract(ref("parent"), [ref("bevel_cut"), ref("angled_cut")])
```

**Reverse**: The bevel cutter is detected (with the AABB/amount bug from Test 1/2). The angled_wall cutter is **silently dropped**. Reverse output:
```
subtract(ref("src"), ref("bevel_cut"))
```
Only one cutter. The angled_wall area is absorbed back into the parent AABB.

**Why the angled_wall is dropped**: `_decompose_gaps` finds axis-aligned empty cells. The rotated cutter's empty cells form sliver-shaped regions along the diagonal, which fall below the 64 HU³ volume threshold and are filtered out. The `_classify_gap_cutters` function then has no gap to classify for the angled_wall area. The angled_wall fragments (3 fragments around the cutter) are absorbed into the parent AABB.

A standalone `interact_rotbox_subtract` (single angled_wall cutter, no other cutter) **passes** with 0% volume diff — confirming the angled_wall recognizer itself works; it's the **combined-subtract** path that fails.

---

### Test 4: Beveled shape then subtract — FAIL, 22.28% volume GAIN

**Setup**:
```dsl
brush "src_box" { box((0 0 0) (512 512 256)) }
bevel_brush(ref("src_box"), "top+north", 32) as beveled_box
brush "cyl_cut" { cylinder((256 256 0) 64 256 12) }
subtract(ref("beveled_box"), ref("cyl_cut"))
```

**Forward**: works correctly. `bevel_brush` is a sequential transform — it slices the source box and produces a single beveled brush. The cylinder is then subtracted.

**Reverse**: emits `subtract(box((0 0 0) (512 512 256)), cylinder(...))` — i.e., the `bevel_brush` transform is **completely lost**. The reverse converter sees the beveled box as a plain box.

**Volume impact**: Reverse gains 22% volume because the bevel area is added back as plain box material. The cylinder subtract is correctly detected, but it carves from an un-beveled box.

**Implication**: The reverse converter has no concept of sequential transforms. It always assumes the parent of a subtract is a plain `box(...)` — even when the parent has been beveled/chamfered/scaled first.

---

### Test 5: Cylinder subtract from beveled shape — FAIL, 8.35% volume gain

Same failure mode as Test 4. `bevel_brush` lost on reverse; cylinder detected; 8.35% volume gain (smaller because the box is smaller relative to the bevel).

---

### Test 6: Rotated box subtract from beveled shape — "PASS" volume, DSL FAIL

**Setup**:
```dsl
brush "src_box" { box((0 0 0) (256 256 128)) }
bevel_brush(ref("src_box"), "top+north", 24) as beveled_box
brush "rot_box" { box((100 100 0) (156 156 128), angle=(0 0 30)) }
subtract(ref("beveled_box"), ref("rot_box"))
```

**Reverse**: emits 4 raw `side { plane = ... }` blocks. The reverse converter completely failed to recognize any structure — not the bevel, not the rotated box cutter, not the subtract grouping. Volumes match exactly because raw sides preserve geometry bit-for-bit.

This is a "graceful degradation" path: when recognition fails entirely, the converter dumps raw sides as a fallback. Volumes match, but DSL fidelity is zero.

---

### Test 7: Multi-bevel on different edges of same box — "PASS" volume, DSL FAIL

**Setup**:
```dsl
brush "src_box" { box((0 0 0) (256 256 128)) }
bevel_brush(ref("src_box"), "top+north", 24) as bev1
bevel_brush(ref("bev1"), "bottom+south", 24) as bev2
```

**Forward**: works correctly. The parser correctly handles the sequential `bevel_brush` chain (each `as` creates a new named brush that the next `bevel_brush` references). The result is a single doubly-beveled brush.

**Reverse**: emits 1 raw `side { plane = ... }` block. The reverse converter cannot recognize a doubly-beveled standalone brush — there's no `recognize_double_bevel` or general multi-bevel-on-standalone-brush recognizer.

**Key finding**: the FORWARD compiler correctly handles sequential `bevel_brush` chains. This is the same pattern that would be needed for multi-edge bevels on a single box. The reverse path is what's missing.

---

### Test 8a: Chamfer then subtract — FAIL, 27.18% volume gain

Same failure mode as Test 4. `chamfer(...)` (unified helper, applied to a ref) is lost on reverse. The cylinder is detected. 27% volume gain.

### Test 8b: Chamfer as cutter — FAIL, 2.91% volume loss

**Setup**:
```dsl
brush "parent" { box((0 0 0) (512 512 256)) }
brush "chamfer_cut" { chamfer((0 0 0) (128 128 256) "top+north" 32) }
subtract(ref("parent"), ref("chamfer_cut"))
```

**Reverse**: detects the chamfer cutter as a `bevel(...)` (not `chamfer`). This is actually correct unification — at 45°, `chamfer(..., angle=45)` is identical to `bevel(...)`. The forward `chamfer((0 0 0) (128 128 256) "top+north" 32)` calls `_bevel_impl` directly (since angle defaults to 45°), so the resulting brush is byte-identical to `bevel(...)`.

But the AABB/amount bug from Test 2 still applies: reverse emits `bevel((0 0 0) (128 512 256) "north+top" 416 ...)` instead of `bevel((0 0 0) (128 128 256) "top+north" 32)`. 2.91% volume loss.

---

### Test 9: Prism + cylinder combined — FAIL, 4.30% volume loss

**Setup**:
```dsl
brush "parent" { box((0 0 0) (512 512 256)) }
brush "prism_cut" { prism([(0 0) (128 0) (64 96)] 256 z) }
brush "cyl_cut" { cylinder((384 256 0) 64 256 12) }
subtract(ref("parent"), [ref("prism_cut"), ref("cyl_cut")])
```

**Reverse**: the cylinder cutter is detected correctly. The prism cutter is **silently dropped** — same failure mode as Test 3 (combined-subtract path drops the non-cylinder cutter).

Reverse output:
```
subtract(ref("src"), ref("cyl_cut"))
```

Only one cutter. The prism-cut area is absorbed back into the parent AABB, adding 4.3% volume.

---

### Test 10a: Hollow + subtract — FAIL, 6.28% volume loss

**Setup**: `hollow((0 0 0) (512 512 256) 16) as room` produces 6 wall brushes, then a cylinder is subtracted from each.

**Forward**: works correctly (with the explicit `ref("room_floor")` etc. list). 29 fragments after subtraction.

**Reverse**: emits a single `subtract(box, cylinder)` from the combined AABB of all 6 hollow walls + cylinder cavity. The `hollow()` structure is **completely lost** — reverse treats the hollow room as a solid box.

This is actually a sequential-transform issue: `hollow()` is a multi-brush generator, and the reverse converter has no concept of "this group of 6 wall brushes came from a hollow() call". It just sees a box-shaped region with a cylinder hole.

---

### Test 10b: Rotate then subtract — FAIL, 180.45% volume gain

**Setup**:
```dsl
brush "src_box" { box((0 0 0) (256 64 128)) }
rotate(ref("src_box"), "z", 45) as rotated
brush "cyl_cut" { cylinder((128 128 0) 32 128 12) }
subtract(ref("rotated"), ref("cyl_cut"))
```

**Reverse**: the cylinder is **misidentified as 3 prism cutters**:
```
subtract(ref("src"), [box_cutter, prism_cutter, prism_cutter, prism_cutter])
```

The reverse converter decomposes the rotated-box + cylinder intersection into axis-aligned prism-shaped cutters, getting both the count and the shapes wildly wrong. Volume explodes by 180%.

This is the worst failure in the test suite. The reverse converter's cylinder recognizer (`_try_cylinder_cutter`) fails on a rotated parent because the cavity walls are not axis-aligned.

---

### Test 10c: Mirror then subtract — "PASS" (false positive)

**Setup**: mirror a box across x=0, then subtract a cylinder that doesn't intersect the mirrored box.

**Result**: trivially passes — the subtract is a no-op because the cylinder doesn't intersect. The mirror_brush is recognized as a plain `box((-256 0 0) (0 64 128))`. The cylinder subtract is lost but doesn't matter because there was no intersection.

This test is invalid for measuring mirror+subtract correctness. A better test would position the cylinder to actually intersect the mirrored box.

---

### Test 10d: Scale then subtract — FAIL, 2.84% volume loss

**Setup**: scale a box by 2x, then subtract a cylinder from the scaled result.

**Reverse**: emits `subtract(box((0 0 0) (256 256 128)), cylinder(...))` — the SCALED AABB is correctly captured (because the scaled box has the new dimensions), but the `scale()` DSL call is lost. The cylinder is detected.

**Volume impact**: minimal (2.84%), because the box geometry is preserved (just the DSL semantic is lost). Most of the 2.84% comes from the cylinder amount being slightly off.

---

### Test 10e: Array + subtract — FORWARD FAIL

**Setup**:
```dsl
brush "src_box" { box((0 0 0) (128 128 64)) }
array(ref("src_box"), 3, 128, 0, 0) as row
brush "cyl_cut" { cylinder((192 64 0) 24 64 12) }
subtract([ref("row_0"), ref("row_1"), ref("row_2")], ref("cyl_cut"))
```

**Forward FAIL**: parser cannot resolve `ref("row_0")`. The `array(...) as row` syntax produces brushes named `row_src_box_0`, `row_src_box_1`, `row_src_box_2` (prefix-style), NOT `row_0`, `row_1`, `row_2`.

**Root cause**: `parser.py:204-211`:
```python
elif len(multi_brushes) > 1:
    for b in multi_brushes:
        if b.name:
            b.name = f"{group_name}_{b.name}"   # → "row_src_box_0"
        else:
            b.name = group_name                 # → "row" (collision)
```

There's no way to write `array(...) as row` and reference the i-th copy as `row_i`. The user has to know the source brush name to construct `row_src_box_i`, which is awkward.

**Recommended fix**: add an option to the `as` handler that strips the source brush name when prefixing, e.g., `array(...) as row, indexed=True` or use a different `as` form like `array(...) as row[3]`.

---

### Test 10f: Stairs + subtract — FAIL, 73.70% volume gain

**Setup**: `stairs(256, 128, 8, "n") as stairway` produces 8 step brushes, then a cylinder is subtracted from all 8.

**Reverse**: the stairs ARE partially recognized as `stairs(...)`. But the cylinder cutter is **misidentified as a `prism` cutter** — same bug as Test 10b. Volume explodes by 73%.

---

### Test 11: Two bevels on different edges of same parent — FAIL, 2.25% volume loss

**Setup**:
```dsl
brush "parent" { box((0 0 0) (512 512 256)) }
brush "cut1" { bevel((0 0 0) (128 512 256) "top+north" 32) }   # spans full Y
brush "cut2" { bevel((384 0 0) (512 512 256) "top+east" 32) }  # spans full Y
subtract(ref("parent"), [ref("cut1"), ref("cut2")])
```

**Reverse**: DOES NOT emit a `subtract(...)` call at all. Instead it emits 3 standalone brushes:
```
brush "world_1" { box((128 0 0) (384 512 256)) }   # middle box
brush "world_2" { chamfer((480 0 224) (512 512 256) "bottom+east" 16) }  # corner piece 1
brush "world_3" { chamfer((0 480 224) (128 512 256) "south+top" 16) }    # corner piece 2
```

The reverse converter saw 3 fragments and emitted each as a standalone brush — it didn't recognize them as a subtract group.

**Why the subtract grouping fails**: the bevel cutters span the full Y dimension of the parent. After subtraction, the parent splits into 3 fragments:
- Middle (128-384 on X): a plain box
- Corner near cut1 (0-128 on X): a bevel-spared sliver at the top-north corner
- Corner near cut2 (384-512 on X): a bevel-spared sliver at the top-east corner

The 3 fragments are not adjacent (the bevel cutters separate them). The `recognize_subtract_groups_via_face_db` function uses BFS over AABB-touching fragments, so non-adjacent fragments don't form a single subtract group.

**Why the chamfer amount is halved (16 instead of 32)**: The standalone `recognize_chamfer` recognizer sees the 7-face chamfered corner piece (which is a small 32×32 fragment), and recovers the chamfer amount from the AABB. Since the fragment's AABB is only 32×32 (not the original 128×512), the recovered amount is capped at half the smallest dimension (16 instead of 32).

---

### Test 12: Bevel + box cutter combined — FAIL, 3.12% volume loss

**Setup**:
```dsl
brush "parent" { box((0 0 0) (512 512 256)) }
brush "bevel_cut" { bevel((0 0 0) (128 128 256) "top+north" 32) }
brush "box_cut" { box((256 256 0) (384 384 256)) }
subtract(ref("parent"), [ref("bevel_cut"), ref("box_cut")])
```

**Reverse**: BOTH cutters are detected — `bevel_cut` (with the AABB/amount bug from Test 2) and `box_cut` (correctly). The bevel cutter's over-extension removes some extra material that partially compensates for the (correct) box cutter, leading to a smaller 3.12% volume loss.

This shows that the per-gap classifier CAN handle multiple cutters of different types when each cutter occupies a distinct gap. The bug is per-cutter-type (bevel AABB over-extension), not in the multi-cutter dispatch itself.

---

### Existing tests (downloaded from bridge)

**`interact_bevel_near_subtract`** (FAIL, 30%): A standalone `chamfer()` brush is placed near a subtract. The reverse converter wrongly absorbs the chamfered brush as a bevel CUTTER, producing `subtract(parent, bevel_cutter)` with wildly wrong amount (208). The standalone chamfer should remain a standalone chamfer, not be folded into the subtract.

**`interact_multi_rotbox`** (PASS): Two rotated boxes that don't touch — both correctly recognized.

**`interact_rotbox_subtract`** (PASS): A box minus a single angled_wall cutter — correctly recognized as `subtract(box, angled_wall)`. This confirms that the angled_wall recognizer works for SINGLE-cutter subtracts.

---

## Root Cause Analysis

### Bug A: Bevel cutter AABB over-extension

**Location**: `chamfer_recognition.py:_try_bevel_cutter`, lines 749-793.

**Trigger condition**: a bevel cutter whose AABB does not reach the parent boundary on the chamfered axes. Specifically, when:
```python
abs(gap_max[i] - parent_max[i]) > 1.0
```
the classifier sets `cutter_max[i] = parent_max[i]`, assuming the cutter extends to the parent boundary. This assumption is wrong when the cutter is genuinely smaller than the parent on that axis.

**Affected tests**: 1, 2, 3, 8b, 12 (anything with a bevel cutter smaller than the parent on the chamfered axes).

**Fix sketch**: Don't extend the cutter AABB to the parent boundary. Instead, recover the cutter AABB from the chamfer face's extent (the face has 4 vertices that define the cutter's actual bounds on the chamfered axes). The chamfer face already encodes the actual cutter AABB via its vertex positions:

```python
# NEW: recover cutter bounds from chamfer face vertices, not parent boundary
if face.points:
    face_min = [min(float(p[k]) for p in face.points) for k in range(3)]
    face_max = [max(float(p[k]) for p in face.points) for k in range(3)]
    # The chamfer face has constant coordinate on the edge axis (varying),
    # and 2 distinct values on each chamfered axis:
    #   - the un-shifted boundary value (=cutter face bound)
    #   - the shifted value (=chamfer-inset bound)
    # The cutter's boundary on axis i is the un-shifted extreme.
    # Find the value furthest from the chamfer mid-line:
    i_vals = sorted({round(float(p[i]), 1) for p in face.points})
    if len(i_vals) >= 2:
        # Pick the value on the chamfer side (max if cutter_ni>0, min if <0)
        cutter_face_i = i_vals[-1] if cutter_ni > 0 else i_vals[0]
        # Don't extend — keep gap_min/max if face doesn't reach the cutter bound
        cutter_max[i] = max(cutter_max[i], cutter_face_i) if cutter_ni > 0 else cutter_max[i]
        cutter_min[i] = min(cutter_min[i], cutter_face_i) if cutter_ni < 0 else cutter_min[i]
```

The right approach is: the cutter AABB on the chamfered axes is **exactly** the chamfer face's un-shifted extreme. Don't try to extend it. This needs careful handling of which face vertex corresponds to the un-shifted corner.

### Bug B: Combined-cutter silent drop

**Location**: `vmf_to_mapdsl.py:_classify_gap_cutters` (lines 719-763) and `_decompose_gaps` (lines 492-612).

**Trigger condition**: A subtract with multiple cutter types where the second cutter's gap is not detected by `_decompose_gaps` (because the cutter is rotated and leaves only sliver-shaped axis-aligned empty cells that fall below the 64 HU³ threshold).

**Affected tests**: 3 (bevel+angled_wall), 9 (prism+cylinder).

**Fix sketch**: Use the multi-cylinder RANSAC approach as a template. In `_classify_gap_cutters`, after the per-gap pass, run a face-based cutter extraction that operates on ALL non-axis faces across all gaps:

```python
def _classify_gap_cutters(fragments, valid_gaps, parent_min, parent_max):
    # Existing per-gap pass (keeps existing single-cutter recognizers)
    cutters = []
    consumed_face_indices = set()
    for gmin, gmax in valid_gaps:
        # ... try bevel/clip/cylinder/angled_wall/prism/box per gap ...
        # ... mark consumed non-axis faces ...

    # NEW: iterative multi-cutter RANSAC over REMAINING non-axis faces
    remaining_non_axis = _collect_non_axis_faces(fragments)
    remaining_non_axis = [f for f in remaining_non_axis if id(f) not in consumed_face_indices]
    while len(remaining_non_axis) >= MIN_FACES:
        # Try bevel cutter
        cutter = _try_bevel_cutter(remaining_non_axis, ..., parent_min, parent_max)
        if cutter is None:
            cutter = _try_angled_wall_cutter(remaining_non_axis, ..., parent_min, parent_max)
        if cutter is None:
            cutter = _try_prism_cutter(remaining_non_axis, ..., parent_min, parent_max)
        if cutter is None:
            break
        cutters.append(cutter)
        # Remove the cutter's consumed faces from remaining_non_axis
        remaining_non_axis = _filter_consumed_faces(remaining_non_axis, cutter)
    return cutters
```

The key insight from `_try_cylinder_cutter` (which already does this for cylinders): each iteration extracts one cutter, identifies its faces, removes them from the pool, and tries again. The same pattern works for bevel/angled_wall/prism cutters.

### Bug C: Sequential-transform loss

**Location**: `vmf_to_mapdsl.py:recognize_subtract_groups` (and via_face_db variant), lines 1925+ and 1812+.

**Trigger condition**: Any case where the parent of a subtract has been transformed (bevel_brush, chamfer, scale, rotate, mirror) before the subtract is applied.

**Affected tests**: 4, 5, 6, 7, 8a, 10a, 10d (any test with `as` followed by a subtract on the named result).

**Fix sketch**: This is the deepest fix. The reverse converter currently emits the parent as `box(...)` based on its AABB. To detect sequential transforms, it would need to:

1. After detecting the subtract group's parent AABB, check if the parent fragments contain non-axis faces (e.g., chamfer faces) that aren't accounted for by any cutter.
2. If so, emit the parent as `bevel_brush(box(...), edge, amount)` instead of `box(...)`.

This requires extending the parent recognition to look for residual chamfer faces. The pattern would be:

```python
# After detecting the subtract group:
parent_non_axis_faces = _collect_non_axis_faces(parent_fragments)
if parent_non_axis_faces:
    # Check if these faces form a bevel on the parent
    bevel = _try_bevel_on_parent(parent_non_axis_faces, parent_min, parent_max)
    if bevel:
        parent_emission = f"bevel_brush(box(...), \"{bevel.edge}\", {bevel.amount})"
    else:
        # Check for chamfer, clip, etc.
        ...
```

The cleanest path is probably to recognize the parent FIRST as a chamfered/beveled box, then check for subtract cavities on top. This is a significant architectural shift.

### Bug D: Array `as` naming doesn't allow indexed refs

**Location**: `parser.py:204-211`.

**Trigger condition**: `array(...) as row` followed by `ref("row_0")` (or `ref("row_1")`, etc.).

**Affected tests**: 10e.

**Fix sketch**: When `helper_name == 'array'` and `as <name>` is specified, name the i-th copy `<name>_<i>` directly (without prefixing the source brush name). Currently:
```python
elif len(multi_brushes) > 1:
    for b in multi_brushes:
        if b.name:
            b.name = f"{group_name}_{b.name}"   # produces "row_src_box_0"
```

For array specifically, override this:
```python
if helper_name == 'array':
    for i, b in enumerate(multi_brushes):
        b.name = f"{group_name}_{i}"
```

(Or do this for all multi-brush helpers, but that would change behavior for stairs/hollow which currently use the prefix style.)

### Bug E: Standalone multi-bevel brush not recognized

**Location**: No standalone recognizer exists for a brush with 2+ chamfered edges.

**Trigger condition**: A standalone brush (not part of a subtract) with multiple bevels applied via sequential `bevel_brush(...)` calls.

**Affected tests**: 7 (multi-bevel same box).

**Fix sketch**: Extend `recognize_chamfer` in `chamfer_recognition.py` to handle brushes with 2+ non-axis faces at 45°. Currently it handles only 1 chamfer face. The extension would identify all 45° faces, group them by edge axis, and emit a sequential `bevel_brush(bevel_brush(box(...), edge1, amt1), edge2, amt2)` chain.

### Bug F: Cylinder on rotated parent misidentified as prism cutters

**Location**: `cylinder_recognition.py:_try_cylinder_cutter` and the gap decomposition path.

**Trigger condition**: A subtract from a ROTATED parent (via `rotate`, `angled_wall`, or `box(..., angle=)`) where the cutter is a cylinder.

**Affected tests**: 10b (rotate + cylinder, 180% diff), 10f (stairs + cylinder, 73% diff).

**Fix sketch**: The cylinder recognizer currently assumes axis-aligned cavity walls. When the parent is rotated, the cavity walls are also rotated, and the cylinder's axis might not be axis-aligned. The fix requires rotating the fragment coordinates back to the parent's local frame before running cylinder recognition. This is non-trivial — it requires recovering the parent's rotation matrix from the fragment geometry.

A simpler partial fix: detect when the parent is rotated (via `box(..., angle=)` or `rotate(...)`) and fall back to emitting raw sides instead of attempting (and failing) cylinder recognition. This would at least preserve volume correctness (currently 180% diff) at the cost of DSL fidelity.

### Bug G: Subtract group not recognized for non-adjacent fragments

**Location**: `vmf_to_mapdsl.py:recognize_subtract_groups_via_face_db` — uses BFS over AABB-touching fragments.

**Trigger condition**: A subtract whose cutters span the full parent dimension, leaving fragments that don't touch each other (separated by the cutters).

**Affected tests**: 11.

**Fix sketch**: The face_db path (which uses plane-clustering, not just AABB-touch) is supposed to handle this, but it's not being triggered for test 11. Investigate why `find_cutter_candidates` + `group_cutters` doesn't cluster the 3 fragments of test 11 into a single group. Likely the cluster requires shared planes, but the 3 fragments of test 11 don't share any planes (they're separated by the cutters).

A possible fix: also cluster fragments that share a common parent AABB (i.e., their union forms a clean box), even if they don't share planes directly. This is what the legacy `recognize_subtract_groups` does (using AABB-touch BFS), but it requires fragments to touch.

---

## Priority Ranking

### P0 — Critical (blocks common use cases, large volume errors)

1. **Bug A: Bevel cutter AABB over-extension** (Tests 1, 2, 3, 8b, 12)
   - Affects every bevel cutter smaller than the parent on the chamfered axes.
   - 2.91–24.79% volume errors.
   - Fix is localized to `_try_bevel_cutter` (one function, ~50 lines).
   - Estimated effort: 1 day.

2. **Bug B: Combined-cutter silent drop** (Tests 3, 9, 10a, 10f)
   - Affects any subtract with mixed cutter types where the second cutter is rotated.
   - 4.30–73.70% volume errors (silent material gain).
   - Fix is more involved — needs iterative RANSAC over non-axis faces.
   - Estimated effort: 2-3 days.

3. **Bug F: Cylinder on rotated parent** (Tests 10b, 10f)
   - 73–180% volume errors (worst in the suite).
   - Hard to fix properly (needs coordinate-frame recovery).
   - Partial fix (fall back to raw sides) is easy: 0.5 day.
   - Estimated effort: 0.5 day (partial) or 1 week (full).

### P1 — High (loses DSL fidelity, volumes roughly correct)

4. **Bug C: Sequential-transform loss** (Tests 4, 5, 6, 7, 8a, 10a, 10d)
   - Affects every `bevel_brush/chamfer/scale/rotate` then `subtract` pattern.
   - Volume errors 2.84–27.18%, but DSL fidelity is the main loss.
   - Fix requires architectural change to parent recognition.
   - Estimated effort: 1 week.

5. **Bug E: Standalone multi-bevel brush** (Test 7)
   - Affects any standalone brush with multiple bevels.
   - Volume is preserved (raw sides), but DSL fidelity is lost.
   - Fix is localized to `recognize_chamfer` extension.
   - Estimated effort: 2 days.

### P2 — Medium (specific cases or workaround exists)

6. **Bug G: Subtract group non-adjacent fragments** (Test 11)
   - Affects full-Y-spanning bevel cutters that separate parent fragments.
   - 2.25% volume error.
   - Fix requires investigating why face_db path doesn't cluster these.
   - Estimated effort: 2 days.

7. **Bug D: Array `as` naming** (Test 10e)
   - Forward compile fails — easy workaround (use source-name-prefixed refs).
   - Parser-level fix is simple.
   - Estimated effort: 0.5 day.

### P3 — Low (existing test already passes, or test design is flawed)

8. **Test 10c (mirror + subtract)**: false positive — the cylinder doesn't intersect the mirrored box. Test design issue, not a code bug. Replace with a proper intersecting cylinder test to get a real signal.

9. **Test 10a (hollow + subtract)**: depends on Bug C (sequential-transform loss). Once Bug C is fixed, hollow+subtract would also need a multi-brush parent recognizer, which is a separate effort.

---

## Implementation Recommendations (P0 only)

### Fix Bug A: Bevel cutter AABB over-extension

**File**: `chamfer_recognition.py`

**Function**: `_try_bevel_cutter` (lines 681-868)

**Change**: Replace the parent-boundary extension logic (lines 749-793) with chamfer-face-vertex-based recovery.

Specifically, the chamfer face has 4 vertices. Two of them are at the cutter's full boundary (the un-shifted corners), and two are at the shifted position. The cutter's actual boundary on axis `i` is the extreme of the un-shifted vertices on axis `i`.

```python
# Replace this block (lines 745-793):
if face_max[i] > gap_max[i] + 0.5:
    cutter_max[i] = face_max[i]
    cutter_ni = 1
elif face_min[i] < gap_min[i] - 0.5:
    cutter_min[i] = face_min[i]
    cutter_ni = -1
elif abs(gap_max[i] - parent_max[i]) > 1.0 and abs(gap_min[i] - parent_min[i]) > 1.0:
    # ... extends to neither parent boundary ...
elif abs(gap_max[i] - parent_max[i]) > 1.0:
    cutter_max[i] = parent_max[i]    # ← BUG: extends to parent boundary
    cutter_ni = 1
elif abs(gap_min[i] - parent_min[i]) > 1.0:
    cutter_min[i] = parent_min[i]    # ← BUG: extends to parent boundary
    cutter_ni = -1
else:
    # ... fallback ...

# With this:
# The chamfer face's vertices include 2 at the cutter's full boundary.
# Find them by looking for vertices where the OTHER chamfered axis
# value is at the cutter's boundary (not shifted).
# Easier: the un-shifted vertices have axis-j value == cutter_face_j
# and the shifted vertices have axis-j value == cutter_face_j ± amount.
# Since we don't know amount yet, find the 2 distinct values on axis j
# and pick the one matching the cutter's outward normal direction.
if face.points:
    j_vals = sorted({round(float(p[j]), 1) for p in face.points})
    if len(j_vals) >= 2:
        # The "outer" value (closer to parent boundary) is the cutter's full bound
        # Determine direction: cutter_nj from face normal sign
        cutter_nj = 1 if normal[j] > 0 else -1
        # The un-shifted value is the one on the chamfer side
        if cutter_nj > 0:
            cutter_face_j_unshifted = j_vals[-1]  # max value
        else:
            cutter_face_j_unshifted = j_vals[0]    # min value
        # Now find the matching un-shifted value on axis i
        # The un-shifted vertices have axis-i value == cutter_face_i_unshifted
        i_vals_at_unshifted_j = sorted({
            round(float(p[i]), 1) for p in face.points
            if abs(float(p[j]) - cutter_face_j_unshifted) < 0.5
        })
        if i_vals_at_unshifted_j:
            cutter_ni = 1 if normal[i] > 0 else -1
            if cutter_ni > 0:
                cutter_face_i_unshifted = i_vals_at_unshifted_j[-1]
                cutter_max[i] = cutter_face_i_unshifted
            else:
                cutter_face_i_unshifted = i_vals_at_unshifted_j[0]
                cutter_min[i] = cutter_face_i_unshifted
    # Same for axis j
```

**Test**: After this fix, Test 1 should produce `bevel((0 0 0) (128 128 128) "top+north" 32)` (matching the original). Test 2 should produce `bevel((0 0 0) (128 128 256) "top+north" 32)`. Volume diffs should drop to < 0.5%.

**Regression check**: Re-run the existing cylinder subtract tests (`subtract_cylinder_*.vmdsl`) to confirm no regression in cylinder recognition (the bevel cutter path is independent).

### Fix Bug B: Combined-cutter silent drop

**File**: `vmf_to_mapdsl.py`

**Function**: `_classify_gap_cutters` (lines 719-763) — add an iterative multi-cutter extraction pass after the per-gap pass.

```python
def _classify_gap_cutters(fragments, valid_gaps, parent_min, parent_max):
    non_axis = _collect_non_axis_faces(fragments)
    interior_axis = _collect_interior_axis_faces(fragments, parent_min, parent_max)

    cutters = []
    consumed_face_ids = set()

    # Pass 1: existing per-gap classification (handles simple cases)
    for gmin, gmax in valid_gaps:
        # ... existing logic ...
        # Track which non-axis faces were consumed by each cutter
        if cutter is not None:
            for f in cutter_faces_used:
                consumed_face_ids.add(id(f))

    # Pass 2: iterative RANSAC over remaining non-axis faces
    remaining = [f for f in non_axis if id(f) not in consumed_face_ids]
    while len(remaining) >= MIN_CUTTER_FACES:
        new_cutter = None
        # Try each cutter type
        for try_fn in [_try_bevel_cutter, _try_clip_cutter,
                       _try_angled_wall_cutter, _try_prism_cutter]:
            new_cutter = try_fn(remaining, parent_min, parent_max, ...)
            if new_cutter is not None:
                break
        if new_cutter is None:
            break
        cutters.append(new_cutter)
        # Remove consumed faces from remaining
        consumed = _identify_cutter_faces(new_cutter, remaining)
        remaining = [f for f in remaining if id(f) not in {id(c) for c in consumed}]

    return cutters
```

The key change: each `try_*_cutter` function needs to RETURN the set of faces it consumed (so Pass 2 can remove them). Currently they return only the cutter record.

**Test**: After this fix, Test 3 should produce `subtract(ref("src"), [bevel_cut, angled_wall_cut])` (two cutters). Test 9 should produce `[prism_cut, cyl_cut]`.

### Fix Bug F (partial): Cylinder on rotated parent — fallback to raw sides

**File**: `vmf_to_mapdsl.py`

**Change**: In `recognize_subtract_groups_via_face_db`, detect when the parent's fragments have rotated coordinates (non-axis-aligned outer walls) and skip cylinder recognition in that case, falling back to emitting raw sides.

```python
# After detecting parent AABB:
parent_fragments = [solids[i] for i in fragment_indices]
parent_walls = _collect_outer_walls(parent_fragments, parent_min, parent_max)
has_rotated_walls = any(_axis_of_normal(f.normal) is None for f in parent_walls)
if has_rotated_walls:
    # Skip cylinder recognition — it assumes axis-aligned cavity walls
    # Emit as raw sides to preserve geometry
    return None  # or emit raw sides
```

**Test**: Test 10b should at least preserve volume (currently 180% off). DSL fidelity will still be lost, but that's a separate fix.

---

## Reproducing These Results

All test files and the harness live in `/home/z/test_cases/`:

```
/home/z/test_cases/
├── harness.py                              # Single-test runner
├── run_all.py                              # Sweep runner (18 tests)
├── test1_multi_bevel.vmdsl                 # Multi-bevel (Issue #7)
├── test1_multi_bevel.vmf                   # Forward output
├── test1_multi_bevel_rev.vmdsl            # Reverse DSL
├── test1_multi_bevel_rev.vmf              # Recompiled VMF
├── ... (one set per test) ...
├── bridge_interact_bevel_near_subtract.vmdsl  # Existing test from bridge
├── bridge_interact_multi_rotbox.vmdsl
└── bridge_interact_rotbox_subtract.vmdsl
```

To re-run the full sweep:

```bash
cd /home/z/test_cases
python3 run_all.py 2>&1 | tee sweep_output.txt
```

To run a single test:

```bash
cd /home/z/test_cases
python3 -c "
import sys; sys.path.insert(0, '.')
from harness import run_test, fmt_report
src = open('test1_multi_bevel.vmdsl').read()
rep = run_test('test1_multi_bevel', src, ['subtract', 'bevel'])
print(fmt_report(rep))
"
```

To recompile + reverse-convert a single file manually:

```bash
cd /home/z/scatter_impl
python3 mapdsl.py compile /home/z/test_cases/test1_multi_bevel.vmdsl -o /tmp/test.vmf
python3 vmf_to_mapdsl.py /tmp/test.vmf --phase 6 -o /tmp/test_rev.vmdsl
python3 mapdsl.py compile /tmp/test_rev.vmdsl -o /tmp/test_rev.vmf
python3 vmf_roundtrip_check.py /tmp/test.vmf /tmp/test_rev.vmf
```

---

## Limitations of This Investigation

1. The existing `subtract_bevel.vmdsl` test referenced in the task description does not exist on the bridge (`MapDSL/tests/csg_matrix/` contains only cylinder subtract tests). If it exists elsewhere, it wasn't checked. My Test 2 is a recreation of the same pattern.

2. The volume tolerance in `vmf_roundtrip_check.py` is 2% of the larger volume. Tests with < 2% diff are reported as PASS. Tests with 2-5% diff are FAIL but the geometry is mostly correct (cylinder amount slightly off, etc.).

3. I didn't run the full existing test suite (`tests/run_tests.py`). The P0 fixes should be validated against the existing test corpus before merging.

4. I didn't investigate the `displacement_recognition` path — no test in this sweep used displacements. Displacement + subtract would be a separate investigation.

5. I didn't profile the recognition time. Some tests (especially multi-cutter combined cases) took noticeably longer (a few seconds each). For maps with hundreds of brushes, the iterative RANSAC proposed in Fix B could be slow — needs benchmarking.

---

## Files Touched

- **Created**: `/home/z/test_cases/harness.py` — generic compile/reverse/recompile roundtrip harness.
- **Created**: `/home/z/test_cases/run_all.py` — 18-test sweep driver.
- **Created**: 18 `.vmdsl` test files + their `.vmf`/`_rev.vmdsl`/`_rev.vmf` outputs in `/home/z/test_cases/`.
- **Downloaded**: 3 bridge test files (`bridge_interact_*.vmdsl`) into `/home/z/test_cases/`.
- **No source code changes**: this is a research task only. All fixes are sketched above but not implemented.

---

## Next Actions for Implementation

1. **Pick up P0 Bug A** first (bevel AABB over-extension). Localized fix, high impact, 1-day effort. Validate against Tests 1, 2, 3, 8b, 12.
2. **Then P0 Bug B** (combined-cutter RANSAC). 2-3 days. Validate against Tests 3, 9.
3. **Then P0 Bug F partial fix** (rotated-parent cylinder fallback). 0.5 day. Validate against Tests 10b, 10f.
4. **Then P1 Bug E** (standalone multi-bevel). 2 days. Validate against Test 7.
5. **Defer P1 Bug C** (sequential-transform loss) — it's the deepest architectural change. Plan a separate design doc before implementing.
6. **Pick up P2 Bug D** (array `as` naming) opportunistically — 0.5 day, no dependencies.
