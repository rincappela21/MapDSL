# Review — Bevel/Clip Consolidation Design v2 (Unified `chamfer()`)

**Reviewer:** REVIEW2-BEVEL-CLIP-CONSOLIDATION sub-agent
**Design doc under review:** `/home/clare/aistuff/projects/MapDSL/research/bevel_clip_consolidation/design_v2.md` (1,659 lines)
**Prior review:** `bevel_clip_review.md` (v1, 514 lines) — 6 Critical, 8 Major, 8 Minor, 7 Technical Correction findings
**Source verified against** (`/home/z/scatter_impl/`):
- `brush_helpers.py` (2,137 lines; verified: `bevel`@1707, `clip_brush`@1885, `bevel_brush`@1969, `prism`@1602, HELPERS@2108–2136)
- `parser.py` (2,843 lines; verified: top-level dispatch list @181–186, `TOP_LEVEL_KEYWORDS`@396–405, `_MULTI_BRUSH_HELPERS`@672–678, `parse_helper_call`@721–762, `_parse_helper_args`@764–826, `parse_multi_brush_helper`@948–1046, `_parse_coord_with_arith`@868–913, consume list @986)
- `vmf_to_mapdsl.py` (4,987 lines; verified: `BevelRec`@1406, `recognize_bevel`@1415–1580, `ClipRec`@1588, `recognize_clip`@1598–1733, `BevelCutter`@2232, `ClipCutter`@2245, `_faces_adjacent_to_gap`@2498, `_FACE_NAMES_BY_AXIS`@2581, `_try_bevel_cutter`@2588–2722, `_try_clip_cutter`@2725–2753, `_classify_gap_cutters`@3182–3217, `_emit_bevel`@3703–3717, `_emit_clip`@3719–3753, LogicalFace.plane_d convention @808 (`n·p = d` — POSITIVE dot product))
- `ast_nodes.py` (462 lines; verified: `Brush.helper_params`@50)
- `emitter.py` (1,504 lines; verified: rotated-side comment @382)
- Context: `worklog.md` EVAL-GAUNTLET-DESIGN @1203–1246 (3 bevel-cutter XFAILs @1235)

A numerical sanity check (Python script run during review) confirms the sign-convention analysis in §3.2:
- §5.2.3/§9.4 formula (consistent `n·x+d=0` convention): `amount = 20.000000` ✓
- §6.3 main pseudocode formula (mixed conventions): `amount = -20.000000` ✗ wrong sign
- §13 appendix B formula (mixed conventions via `plane_d`): `amount = 180.000000` ✗ wrong magnitude (9× error)
- Existing `recognize_bevel` line 1564 formula: `amount = 20.000000` ✓

---

## 1. Summary

The v2 design is a **substantial improvement** over v1 — the author has clearly engaged with all 29 v1 findings and the §0 revision-summary table maps each issue to a concrete fix. **4 of the 6 Critical issues (C1, C2, C4, C5) are soundly fixed and verified against the source code.** The dual-mode dispatch model (top-level via `parse_multi_brush_helper`, brush-block via `parse_helper_call` / dedicated `parse_chamfer_call`) is correct in principle and consistent with the existing `prism` precedent (verified: `prism`@1602 returns `list[Side]` for convex profiles and `list[Brush]` for concave profiles — the dual-return-type precedent the design cites is real).

However, **2 of the 6 Critical issues (C3, C6) are only partially fixed**, and the v2 fixes introduce **3 new MAJOR issues** that were not in v1:

1. **N1 (blocking): `chamfer()` signature vs `parse_chamfer_call` mismatch.** The `chamfer(source, plane_spec, keep, material, angle)` signature in §5.1/§6.1 expects `source` and `plane_spec` as **tuples** (e.g. `source=(min, max)`, `plane_spec=("edge", "top+north", 32)`). But `parse_chamfer_call` (§6.2 step 2) calls `fn(*resolved_args, **kwargs)` with **raw positional args** (`[Coord, Coord, "top+north", 32, "stone"]`) and never constructs the tuples. Calling `chamfer(Coord, Coord, "top+north", 32, "stone")` would map to `source=Coord, plane_spec=Coord, keep="top+north", material=32, angle="stone"` — completely wrong. The alias wrappers (§7.1) construct the tuples correctly (`chamfer(source=(min, max), plane_spec=("edge", edge, amount), …)`), so they work; but user-written `chamfer(...)` syntax does not. This blocks Phase B.

2. **N2 (blocking): Amount-recovery formula has sign errors in 2 of the 4 pseudocode locations.** The §6.3 main pseudocode (line 858) and §13 appendix B (line 1510) use **mixed sign conventions** (`chamfer_d` = `+n·p` matching the existing `LogicalFace.plane_d` convention at vmf_to_mapdsl.py:808; `d_orig`/`d_no_chamfer` = `-n·corner` matching the `n·x+d=0` convention). This mixing produces `-amount` (§6.3 main) or `2·n·corner/√2 − amount` (§13 appendix B — a 9× error in the test case: 180 instead of 20). Only §5.2.3, §9.4, and the §6.3 "cleaner formulation" note (lines 893–899) use consistent conventions and are algebraically correct (verified numerically: they reduce to today's `recognize_bevel` formula at line 1564 for the 45° case).

3. **N3 (blocking): C3 fix is incomplete for non-45° create-and-chamfer cases.** The dispatch matrix (§6.1) correctly returns `list[Side]` for the create-and-45°-edge case (row 1, via `_bevel_direct`), but returns `Brush` for create-and-clip (row 4, via `_clip_brush_impl`) and create-and-angled-chamfer (row 6, via `_bevel_brush_impl_angle`). The brush-block path requires `list[Side]`; a `Brush` return is silently dropped by the §6.2 step 2 `parse_brush` modification (`if isinstance(helper_sides, list): brush.sides.extend(helper_sides)` — `Brush` is not a `list`, so extend is skipped and **no error is recorded**, contradicting the inline comment that says "record_error and skip"). This means `brush "w" { chamfer((min)(max), (point), (normal)) }` (the §6.3 case 3 emitter output, and the §4.2 case (e) user syntax) silently produces an empty brush.

**Recommended disposition: revise and re-review before Phase B begins.** The consolidation is still worth doing and the v2 architecture (private `_impl` functions, dual-mode dispatch, plane-equation amount recovery, dedicated `parse_chamfer_call`) is correct in principle — but the 3 blocking issues above must be resolved before any implementation can proceed. C1, C2, C4, C5 are ready as written; C3 and C6 need another pass.

---

## 2. Verification of v1 Fixes

### C1 — Infinite recursion between `chamfer()` and alias wrappers — **FIXED ✓**

**v1 issue:** `chamfer` delegated to public `bevel`/`clip_brush`/`bevel_brush`; the public aliases called `chamfer` back — infinite recursion.

**v2 fix:** Rename original bodies to private `_bevel_direct` / `_clip_brush_impl` / `_bevel_brush_impl` (§6.1 table at line 457; §14 Appendix C at lines 1535–1537). `chamfer` dispatches to the `_impl` functions (§5.1 pseudocode lines 296–319); the public aliases dispatch to `chamfer` (§7.1 lines 1053–1066). The call graph is `bevel → chamfer → _bevel_direct` — no cycle.

**Verified against source:** `bevel`@1707–1882, `clip_brush`@1885–1966, `bevel_brush`@1969–2103 exist at the stated line ranges and have the stated return types (`list[Side]`, `Brush`, `Brush` respectively). Renaming them to `_impl` and adding thin wrappers is a sound refactor.

**New problems introduced:** none.

---

### C2 — Parser-dispatch contradiction — **FIXED ✓**

**v1 issue:** v1 §6.2 step 1 said to add `chamfer` to BOTH the top-level dispatch list (181–186) AND `_MULTI_BRUSH_HELPERS` (672–678), but §12 showed `chamfer((min)(max), ...)` inside a brush block — which `_MULTI_BRUSH_HELPERS` would reject via `multi_brush_in_brush_block` error at parser.py:686–690.

**v2 fix:** §6.2 step 1 (lines 525–552) adds `chamfer` to the top-level list (181–186) **only**, with an explicit "DO NOT edit parser.py:672–678" callout at line 550 and an "m1 fix" note at line 552 correcting the v1 misstatement that `bevel_brush` is in `_MULTI_BRUSH_HELPERS`.

**Verified against source:**
- `parser.py:181–186` top-level dispatch list contains `'clip', 'prism', 'bevel_brush'` — adding `'chamfer'` here makes it dispatch via `parse_multi_brush_helper` at top level. ✓
- `parser.py:672–678` `_MULTI_BRUSH_HELPERS` contains `stairs, hollow, arch, revolve, subtract, intersect, union, hull, array, mirror, translate, rotate, scale, clip` — `bevel_brush` and `prism` are NOT in this list (confirming v1's m1/TC1 correction). ✓
- `parser.py:705–708` (brush-block helper dispatch): the v2 modification (§6.2 step 2 lines 678–690) checks `if t.value == 'chamfer'` BEFORE the generic `parse_helper_call`, routing to `parse_chamfer_call`. ✓

**New problems introduced:** none for C2 itself, but see N1 (the `parse_chamfer_call` it routes to has a signature mismatch with `chamfer()`).

---

### C3 — Return-type inconsistency — **PARTIALLY FIXED ✗ (see N3)**

**v1 issue:** v1's `chamfer` claimed `-> Brush` but delegated the create-and-45° case to `bevel(...)` which returns `list[Side]`.

**v2 fix:** §5.1 docstring (lines 281–289) and §6.1 dispatch matrix (lines 495–502) make the dual return type explicit per-row: `list[Side]` for `(min, max)` source + edge + 45°; `Brush` for all other rows. The design cites the `prism` precedent (brush_helpers.py:1602) — **verified**: `prism` returns `list[Side]` for convex profiles (line 1704) and `list[Brush]` for concave profiles (line 1653). Dual return type is real and precedented.

**Verified against source:** `parse_multi_brush_helper` (parser.py:1033–1046) wraps `list[Side]` into `Brush(sides=result)` (line 1037) and passes `Brush` through (line 1039). The dual-path dispatch works at top level.

**Where the fix is incomplete (N3):** The dispatch matrix returns `Brush` (not `list[Side]`) for two create-and-chamfer cases:
- Row 4: `(min, max)` + point+normal → `_clip_brush_impl(box(min,max,...), ...)` → `Brush` (per `_clip_brush_impl`@1966).
- Row 6: `(min, max)` + edge + θ≠45° → `_bevel_brush_impl_angle(...)` → `Brush`.

But the brush-block path (`parse_brush` @705–708 → `parse_chamfer_call`) requires `list[Side]` — it does `brush.sides.extend(helper_sides)` only when `isinstance(helper_sides, list)`. A `Brush` return is silently dropped. The v2 `parse_brush` modification (§6.2 step 2 lines 685–690) has an inline comment saying "record_error and skip — same as bevel_brush today" but the **code does not actually call `record_error`** — it just `continue`s past the dropped Brush. This is a silent failure with no diagnostic.

**Impact:**
- The §6.3 case 3 emitter (lines 955–968) emits `brush "name" { chamfer((min)(max), (point), (normal), "keep", "mat") }` — but chamfer returns `Brush` for this case, so the brush block silently produces an empty brush.
- The §4.2 case (e) user syntax `chamfer((0 0 0) (128 128 128), (64 64 32), (0 0 1))` inside a brush block has the same problem.
- Note: §6.3 case 3 is **dead code** in the reverse converter (the M2 fix at §6.3 line 760 sets `source_is_box=True` only for the edge form, never for point+normal), so the emitter never produces case 3. But user-written case 3 inside a brush block still silently fails.

**Required fix:** Either (a) make `chamfer` return `list[Side]` for **all** `(min, max)` source cases (extract `.sides` from the `Brush` returned by `_clip_brush_impl` / `_bevel_brush_impl_angle`), OR (b) add an explicit `record_error(class_name="chamfer_brush_return_in_brush_block", ...)` branch in `parse_brush` when `helper_sides` is a `Brush` (not a `list`). Option (a) is cleaner and matches the `prism` precedent more closely.

---

### C4 — kwarg parser cannot parse `plane=(p) (n)` — **FIXED ✓**

**v1 issue:** v1's `_parse_helper_args_with_kwargs` used `_parse_single_value` for each kwarg value, but `plane=(64 64 32) (0 0 1)` has two consecutive coord tuples — the second would be silently dropped.

**v2 fix:** §4.1 (lines 158–181) drops the `plane=` kwarg entirely. The only kwargs are `angle=NUMBER` and optionally `keep=STRING`, both single-value. §6.2 step 2 (lines 633–647) detects `IDENT EQUALS` and calls `_parse_single_value` for the value. Point+normal is positional: `chamfer(ref("b1"), (p), (n), "negative")` — matches today's `clip` syntax token-for-token.

**Verified against source:** `_parse_coord_with_arith` (parser.py:868–913) consumes exactly ONE coord tuple `(x y z)` (opens LPAREN, parses 3 components, expects RPAREN). So `_parse_single_value` calling `_parse_coord_with_arith` for `angle=30` would consume `30` (a NUMBER → `float`), and for `keep="negative"` would consume `"negative"` (a STRING → `str`). Both are single-value; no drop. ✓

**New problems introduced:** none for C4 itself. (The broader `parse_chamfer_call` → `chamfer()` signature mismatch is N1, not a C4 regression.)

---

### C5 — `fn(*args, **kwargs)` raises TypeError on other helpers — **FIXED ✓**

**v1 issue:** v1 §6.2 step 3 proposed changing `parse_helper_call` and `parse_multi_brush_helper` to call `fn(*resolved_args, **kwargs)`, which would raise `TypeError` on every helper that doesn't accept `**kwargs` (box, cube, wedge, …).

**v2 fix:** §6.2 step 2 (lines 616–672) adds a dedicated `parse_chamfer_call` method. §6.2 step 2 dispatch wiring (lines 678–690 in `parse_brush`; lines 696–717 in `parse_multi_brush_helper`) routes ONLY `chamfer` to `parse_chamfer_call`; all other helpers continue through `_parse_helper_args` + `fn(*resolved_args)` unchanged. NC6 (line 142) explicitly states this constraint.

**Verified against source:** `parse_helper_call`@721–762 calls `fn(*resolved_args)` (line 739) — no kwargs. `parse_multi_brush_helper`@948–1046 calls `fn(*resolved_args)` (line 1015) — no kwargs. The v2 modification adds a `chamfer`-only branch BEFORE these generic call sites, so other helpers are untouched. ✓

**New problems introduced:** The `parse_multi_brush_helper` wiring (§6.2 step 2 lines 701–717) uses `self.pos -= 2` to back up the parser after consuming `IDENT LPAREN`, so `parse_chamfer_call` can re-consume them. This is **fragile** (depends on exactly 2 tokens being consumed) and inelegant — a cleaner design would have `parse_chamfer_call` accept the already-consumed `helper_name` as a parameter. **Minor concern, not blocking.** Also see N1 for the broader issue that `parse_chamfer_call`'s `fn(*resolved_args, **kwargs)` call doesn't match `chamfer()`'s `(source, plane_spec, ...)` signature.

---

### C6 — Finding #2 "fix" doesn't fix Finding #2 — **PARTIALLY FIXED ✗ (see N2)**

**v1 issue:** v1 §6.3's `_try_chamfer_cutter` selected the chamfer face by its 45° normal, then picked the vertex "closest to boundary" — but Finding #2's root cause is that the fragment's diagonal face IS at 45° and spans the full cutter, so vertex-pairing heuristics (closest OR farthest) both give wrong amounts.

**v2 fix:** §6.3 (lines 766–886) and §9.4 (lines 1197–1223) replace the vertex-pairing heuristic with the **plane-equation formula**: `amount = (chamfer_d − d_orig) / (|n[i]| + |n[j]|)`, where `chamfer_d` is the chamfer plane's constant and `d_orig` is the no-chamfer plane's constant (through the cutter AABB corner). This is robust to triangulation and bypasses the vertex-pairing bug entirely.

**Verified against source:** The existing `_try_bevel_cutter`@2588–2722 uses `_faces_adjacent_to_gap` (line 2601) + 45° normal check (line 2621) to identify the chamfer face, then picks the "farthest from boundary" vertex (line 2713) — the bug the design targets. The v2 §6.3 pseudocode reuses `_faces_adjacent_to_gap` (line 805) and the 45° check (line 816), but replaces the vertex loop (lines 2706–2718) with the plane-equation formula (lines 826–858). The cutter AABB recovery (lines 2628–2690) is reused unchanged (§6.3 line 819 calls `_recover_cutter_aabb`).

**Verified algebraically and numerically:** the formula `amount = (n·corner − n·p_shifted) / (|n[i]| + |n[j]|)` recovers the correct amount for 45° (reduces to today's `recognize_bevel` formula at line 1564: `amount = (expected_d_no_chamfer − chamfer_d) / √2`, where `expected_d_no_chamfer = n·corner` and `chamfer_d = +n·p_shifted`). A Python script (run during review) on a 100×100×100 box with `bevel "top+north" amount=20` recovers `amount = 20.000000` for the consistent-convention formula. ✓

**Where the fix is incomplete (N2):** The design provides **four** versions of the formula, two of which are wrong:

| Location | `chamfer_d` convention | `d_orig` convention | Formula | Result |
|---|---|---|---|---|
| §5.2.3 (line 434) | `n·x+d=0` (negative dot) | `n·x+d=0` (negative dot) | `(chamfer_d − d_orig) / (|n[i]|+|n[j]|)` | **20.0 ✓** |
| §6.3 main pseudocode (line 858) | `+n·p` (positive dot, mixed) | `−n·corner` (negative dot, mixed) | `(chamfer_d + d_orig) / (|n[i]|+|n[j]|)` | **−20.0 ✗** wrong sign |
| §6.3 "cleaner formulation" note (line 899) | `−n·p` (negative dot) | `−n·corner` (negative dot) | `(d_chamfer − d_no_chamf) / (|n[i]|+|n[j]|)` | **20.0 ✓** |
| §9.4 (line 1216) | `−n·p` (negative dot) | `−n·corner` (negative dot) | `(chamfer_d − d_no_chamf) / (|n[i]|+|n[j]|)` | **20.0 ✓** |
| §13 appendix B (line 1510) | `+n·p` (positive dot, via `chamfer_face.plane_d` — the existing `LogicalFace.plane_d` convention at vmf_to_mapdsl.py:808) | `−n·corner` (negative dot, mixed) | `(chamfer_d − d_no_chamfer) / (|n[i]|+|n[j]|)` | **180.0 ✗** wrong magnitude (9× error) |

The §6.3 main pseudocode acknowledges the sign issue at lines 859–861 ("If negative, the chamfer is on the opposite side — flip or reject") — but flipping a negative amount loses the diagnostic that the chamfer is on the expected side. The §13 appendix B pseudocode has no such acknowledgment and would produce wildly wrong amounts (180 instead of 20 in the test case).

**Verified `LogicalFace.plane_d` convention:** vmf_to_mapdsl.py:808 (`plane_d: float  # n·p = d for any point p on the face`) and line 864 (`# Compute plane_d = n · p1 using raw Python`) confirm `plane_d` uses the **positive** dot-product convention (`plane_d = +n·p`), NOT the `n·x+d=0` convention. The §13 appendix B's use of `chamfer_face.plane_d` as `chamfer_d` (line 1487) inherits this positive convention, then mixes it with the negative-convention `d_no_chamfer = −n·corner` (line 1509) — producing the 9× error.

**Required fix:** Pick ONE convention and use it consistently across all four locations. Recommendation: use the existing `plane_d = +n·p` (positive dot) convention throughout (since `chamfer_face.plane_d` already provides this), and write the formula as:
```python
# All values in +n·p (positive dot) convention:
chamfer_d_pos  = chamfer_face.plane_d              # = +n·p_shifted
d_corner_pos   = sum(cn[k] * corner[k] for k in range(3))  # = +n·corner
amount = (d_corner_pos - chamfer_d_pos) / (abs(cn[i]) + abs(cn[j]))
# For 45°: reduces to (n·corner - n·p_shifted) / √2  — matches recognize_bevel line 1564.
```
This matches the existing `recognize_bevel` formula exactly (line 1562–1564: `expected_d_no_chamfer = n·corner`; `amount = (expected_d_no_chamfer − chamfer_d) / √2`) and avoids the convention-mixing bug.

---

## 3. New Issues Found in v2

### N1 (CRITICAL — blocks Phase B): `chamfer()` signature vs `parse_chamfer_call` mismatch

**Where:** §5.1 (line 276) and §6.1 (line 466) define `chamfer(source, plane_spec, keep="auto", material=None, angle=None)` where `source` is a `(min, max)` tuple and `plane_spec` is a `("edge", edge_str, amount)` or `("plane", point, normal)` tuple. §6.2 step 2 `parse_chamfer_call` (lines 661–662) does `fn(*resolved_args, **kwargs)` where `resolved_args` is the **raw** list of parsed positional values.

**The mismatch:** For user-written `chamfer((0 0 0) (128 128 128), "top+north", 32, "stone")`, `parse_chamfer_call` produces `resolved_args = [Coord(0,0,0), Coord(128,128,128), "top+north", 32.0, "stone"]`. Calling `chamfer(*resolved_args)` maps to:
- `source = Coord(0,0,0)` — should be `(Coord(0,0,0), Coord(128,128,128))` tuple
- `plane_spec = Coord(128,128,128)` — should be `("edge", "top+north", 32)` tuple
- `keep = "top+north"` — should be `"auto"`
- `material = 32.0` — should be `"stone"`
- `angle = "stone"` — should be `None`

The `chamfer` body (§5.1 lines 291–319) immediately does `if isinstance(source, tuple) and len(source) == 2:` — which fails (source is a `Coord`, not a `tuple`), so the create-and-chamfer path is never taken; the transform-existing path runs instead with `brush = source = Coord`, which crashes inside `_bevel_brush_impl(brush=Coord, ...)` when it tries to iterate `brush.sides`.

**The alias wrappers (§7.1) work** because they construct the tuples explicitly:
```python
def bevel(min_coord, max_coord, edge, amount=16.0, material="..."):
    return chamfer(source=(min_coord, max_coord),
                  plane_spec=("edge", edge, amount),
                  keep="auto", material=material, angle=45)
```
But user-written `chamfer(...)` syntax does not work because `parse_chamfer_call` doesn't construct the tuples.

**The design does not specify how to bridge this gap.** Options:
- **(a)** `parse_chamfer_call` detects the form (by inspecting the first 1–2 tokens) and constructs `source` / `plane_spec` tuples before calling `chamfer(source=..., plane_spec=..., ...)`. This requires non-trivial lookahead logic (the §4.3 disambiguation table is a starting point, but the rules are inconsistent — see N4 below).
- **(b)** `chamfer` accepts raw positional args via `*args` and does its own form-detection internally (e.g. `if len(args) >= 2 and isinstance(args[0], Coord) and isinstance(args[1], Coord): source = (args[0], args[1]); rest = args[2:]`).
- **(c)** `chamfer` has a signature matching today's `bevel` / `clip_brush` / `bevel_brush` separately (e.g. `chamfer_min_max_edge(min, max, edge, amount, material=None, angle=None)`, `chamfer_ref_edge(brush, edge, amount, material=None, angle=None)`, `chamfer_ref_plane(brush, point, normal, keep="negative", material=None)`, `chamfer_min_max_plane(min, max, point, normal, keep="negative", material=None)`) — but this loses the "unified" property.

**Impact:** Phase B cannot ship user-written `chamfer(...)` syntax. The alias wrappers (Phase B silent) work because they bypass `parse_chamfer_call`. But the §12 Appendix A examples (lines 1421, 1426, 1430, 1433, 1436) all use `chamfer(...)` directly — none of them would parse correctly.

**Required fix:** Specify EITHER (a) the tuple-construction logic in `parse_chamfer_call` (with worked examples for all 6 use cases in §4.2), OR (b) a `chamfer(*args, **kwargs)` signature with internal form-detection (with a dispatch table mapping `(len(args), types of args[0:3])` → form).

---

### N2 (CRITICAL — blocks Phase C): Amount-recovery formula sign errors in §6.3 main pseudocode and §13 appendix B

See §2 C6 analysis above. The §6.3 main pseudocode (line 858) gives `−amount` (wrong sign); the §13 appendix B pseudocode (line 1510) gives `2·n·corner/√2 − amount` (wrong magnitude — 180 instead of 20 in the test case). Both stem from mixing the `+n·p` (positive dot, matching existing `LogicalFace.plane_d` at vmf_to_mapdsl.py:808) and `−n·p` (negative dot, `n·x+d=0` convention) without a sign flip.

**Required fix:** See C6 "Required fix" above — pick ONE convention and use it in all four formula locations (§5.2.3, §6.3 main, §6.3 cleaner note, §9.4, §13 appendix B). The §6.3 "Note on plane-constant sign convention" (lines 890–900) already provides the correct cleaner formulation; the main pseudocode (lines 826–858) and appendix B (lines 1487–1510) just need to be updated to match it.

---

### N3 (MAJOR — blocks create-and-clip and create-and-angled-chamfer in brush blocks): C3 fix incomplete for non-45° create cases

See §2 C3 analysis above. The dispatch matrix returns `Brush` (not `list[Side]`) for rows 4 (create-and-clip) and 6 (create-and-angled-chamfer), but the brush-block path requires `list[Side]`. The §6.2 step 2 `parse_brush` modification silently drops `Brush` returns without recording an error.

**Required fix:** See C3 "Required fix" above.

---

### N4 (MINOR — confusing but not blocking): §4.3 disambiguation table inconsistent with §4.2 examples

**Where:** §4.3 (lines 200–205) vs §4.2 (lines 185–192).

§4.3 says the create-and-chamfer (min/max) form is `((coord)(coord))` — with **outer parens** wrapping the two coord tuples. But §4.2 case (a) shows `chamfer((0 0 0) (128 128 128), "top+north", 32, "stone")` — **no outer parens**. Likewise §4.2 case (e) shows `chamfer((0 0 0) (128 128 128), (64 64 32), (0 0 1))` — no outer parens.

Today's `bevel` syntax (brush_helpers.py:1723) is `bevel((0 0 0) (128 128 128), "top+north", 32)` — no outer parens, two bare coord tuples as the first two positional args.

If §4.3's outer-paren form were adopted, the alias `bevel(...)` would need to translate to `chamfer(((min)(max)), ...)` — breaking token-for-token backward compatibility. The §7.1 alias wrappers avoid this by calling `chamfer(source=(min, max), ...)` directly (constructing the tuple in Python, not in syntax).

**Required fix:** Update §4.3 to match §4.2 — the create-and-chamfer form is `(coord)(coord)` (two bare coords, no outer parens), matching today's `bevel` syntax. The parser distinguishes create-and-chamfer from transform-existing by inspecting the first token (`(` for create, `ref` for transform). The parser distinguishes edge form from point+normal form by inspecting the SECOND arg (`STRING` for edge, `(` for point+normal). This is a 2-token lookahead, not the 7-token pattern in §4.3.

---

### N5 (MINOR): §4.4 vs §5.1/§6.1 default `keep` value discrepancy

**Where:** §4.4 (line 213) says `"negative"` is the default; §5.1 (line 276) and §6.1 (line 466) say `keep="auto"` is the default.

§4.4 also says "For the edge-selector path, `keep` is **always** `"negative"`" — which makes the default `"auto"` resolve to `"negative"` for edge form. So the behavior is consistent (both default to `"negative"` for edge form), but the stated default value differs.

**Required fix:** Pick one. Recommendation: `keep="auto"` (matching §5.1/§6.1) — §4.4 should say "`"auto"` (default — resolves to `"negative"` for edge form, falls back to box-center heuristic for point+normal form)".

---

### N6 (MINOR): `parse_chamfer_call`'s `self.pos -= 2` backup in `parse_multi_brush_helper` is fragile

**Where:** §6.2 step 2 (lines 701–706).

```python
if helper_name == 'chamfer':
    self.pos -= 2
    result = self.parse_chamfer_call()
```

`parse_multi_brush_helper` consumes `IDENT LPAREN` (2 tokens) via `self.expect(...)` at lines 956–957, then for `chamfer` backs up 2 tokens so `parse_chamfer_call` can re-consume them (since `parse_chamfer_call` starts with `helper_name = self.expect(TokenType.IDENT).value`).

This works but is fragile — if someone adds a side-effect to `expect` (e.g. error tracking, position logging), the backup would skip it. A cleaner design: `parse_chamfer_call(self, helper_name: str)` accepts the already-consumed `helper_name` as a parameter.

**Required fix:** Refactor `parse_chamfer_call` to accept `helper_name` (already consumed) and start parsing from the `LPAREN`. Update both call sites (parse_brush line 682, parse_multi_brush_helper line 706) to pass `helper_name`.

---

### N7 (MINOR): `ChamferCutter` emit code not specified

**Where:** §14 Appendix C (line 1564) says "add `ChamferCutter` branch" to `_emit_cutter_brush` but doesn't show the code.

The `_emit_cutter_brush` function (vmf_to_mapdsl.py:3824–3906) currently has branches for `BoxCutter`, `BevelCutter`, `ClipCutter`, `AngledWallCutter`, `PrismCutter`. The v2 consolidation replaces `BevelCutter` + `ClipCutter` with `ChamferCutter` — the emitter needs a new branch that handles both edge-form and point+normal-form chamfer cutters.

**Required fix:** Add a §6.3 subsection (or §14 entry) showing the `ChamferCutter` branch in `_emit_cutter_brush` — mirroring today's `BevelCutter` branch (which emits `bevel((min)(max), "edge", amount, "mat")`) for the edge form, and today's `ClipCutter` branch (which emits `clip(ref, point, normal, keep)`) for the point+normal form.

---

### N8 (MINOR — pre-existing, not v2-introduced): Finding #7 "fix" doesn't fully recover the original box center for arbitrary-angle clips

**Where:** §5.2.2 (lines 390–413).

The design says "The keep-side heuristic then runs on the **original** box center, not the post-clip AABB center." But for an arbitrary-angle clip that **entirely removes** an axis face (e.g. a 60° clip that removes the `+y` face), the original `y_max` is unrecoverable from the post-clip solid — the chamfer face's y-extent gives the chamfered y_max (the new bound), not the original. The `−y` face provides `y_min` (original), but `y_max` is lost.

The §5.2.2 fix correctly notes that the surviving opposite face provides one bound and the chamfer face provides the other — but the chamfer face's bound is the **chamfered** bound, not the **original** bound. So the "original box center" the heuristic computes is actually the **post-clip AABB center**, which is the same as today's behavior.

**This is not a regression** — today's `recognize_clip` (line 1721–1723) also uses the post-clip AABB center. The §5.2.2 "fix" is really just a clarification that the per-axis recovery (already in today's code at lines 1679–1691) is the right approach, plus a new `// WARNING: ambiguous keep side` comment for the splits-in-half case (§9.1).

**Required fix:** Acknowledge in §5.2.2 that for arbitrary-angle clips that entirely remove an axis face, the original box center is unrecoverable and the heuristic uses the post-clip AABB center (same as today). The fix is a documentation improvement, not a behavior change. Finding #7 is NOT actually fixed for the arbitrary-angle-clip-removes-axis-face case — it's only fixed for the 45°-chamfer case (where the chamfer face spans the full original box width on the edge axis).

---

## 4. Remaining Concerns (non-blocking)

### R1. Phase A `_slice_brush` extraction is a pure refactor but unverified

The design claims (§11 Phase A, §6.1 line 506) that extracting `_slice_brush` from `clip_brush` (lines 1941–1966) and `bevel_brush` (lines 2078–2103) is a "pure refactor with no behavior change." Verified: the two pipeline blocks ARE nearly identical (both use `HalfspaceIntersection` + `linprog` fallback + `ConvexHull` + side reconstruction). But there are subtle differences:
- `clip_brush` line 1910–1912: `clip_hs = np.array([[nx, ny, nz, d]])` for `keep="negative"`, `[[-nx, -ny, -nz, -d]]` for `keep="positive"`.
- `bevel_brush` line 2056: `clip_hs = np.array([[nx, ny, nz, d]])` — always `keep="negative"` (no positive option).

So `_slice_brush` must accept a `keep` parameter and apply the sign flip. The design doesn't explicitly call this out, but it's implied by §5.1 line 318 (`_clip_brush_impl(brush, point, normal, keep, material)` — passes `keep` through). **Verify in implementation: the extracted `_slice_brush` must handle both `keep="negative"` and `keep="positive"` via the sign-flip at clip_brush line 1912.**

### R2. `_emit_chamfer` case 2 (transform-existing edge) emits no material on the chamfer transform

§6.3 case 2 (lines 929–951) emits:
```mapdsl
brush "name_src" { box((min)(max)) mat = "..." }
chamfer(ref("name_src"), "edge", amount) as "name"
```
The chamfer transform has no explicit material — it inherits from the source brush. §4.5 (line 224) confirms this is correct: "`chamfer(ref("src"), ...)` — material defaults to the source brush's dominant material." ✓ Not a bug, but worth noting that the emitter relies on the source brush having the right material.

### R3. Nested chamfer calls (§9.3) flagged as untested

§9.3 (line 1195) notes: "`chamfer(chamfer(ref("b"), "top+north", 32), "top+east", 16)` — the parser's consume logic (parser.py:986, updated per §6.2 step 3) consumes the inner `chamfer(ref("b"), ...)` brush as input to the outer `chamfer`. This works the same as today's nested `bevel_brush(bevel_brush(ref("b"), ...), ...)`. **Not specifically tested in v2; flagged as a follow-up test to add.**"

This is a sound design (the consume logic at parser.py:986 already handles `bevel_brush`; adding `chamfer` to the consume list per §6.2 step 3 extends this). But the test should be added to the §7.4 test plan.

### R4. `--legacy-emit` flag implementation not specified

§6.3 (line 1000) says the emitter can be configured with `legacy_emit: bool = False` and the old `_emit_bevel`/`_emit_clip` methods are "retained (not deleted)" for `--legacy-emit` to dispatch to. But the actual dispatch wiring (e.g. `if self.legacy_emit: return self._emit_bevel(...)`) is not shown. Minor — the implementer can infer this.

### R5. Stats dict migration (§6.7) may break the eval gauntlet runner

§6.7 (lines 1027–1041) and §10.8 acknowledge that 38 existing test files in `mapdsl_tests/rev/` match `bevel*`/`clip*` patterns and their golden outputs would change to `chamfer(...)` syntax. The eval gauntlet runner's `expect_helpers` field needs updating. This is documented as a Phase D action, but the design doesn't specify the exact `expect_helpers` schema change (does it accept a list including `chamfer`? does it migrate old keys to new?). **Verify with the gauntlet runner's actual implementation before Phase D.**

### R6. `chamfer_brush_return_in_brush_block` error class not defined

The §6.2 step 2 `parse_brush` modification (lines 685–690) has a comment saying "record_error and skip" for the case where chamfer returns a `Brush` inside a brush block, but the code doesn't actually call `record_error`. If N3 is fixed by adding the `record_error` call, a new error class name is needed (e.g. `chamfer_brush_return_in_brush_block` or reuse `multi_brush_helper_in_brush_context`). The design should specify this.

### R7. The §6.3 cutter pseudocode line 837 picks an arbitrary `corner_k`

```python
k = ({0, 1, 2} - {i, j}).pop()
corner_k = (cutter_min[k] + cutter_max[k]) / 2.0
# d_orig = -n · corner (in the n·x + d = 0 convention)
d_orig = -(n[i]*corner_i + n[j]*corner_j + n[k]*corner_k)
# n[k] ≈ 0, so d_orig ≈ -(n[i]*corner_i + n[j]*corner_j)
```

Since `n[k] ≈ 0` (the chamfer normal has no component on the edge axis), `corner_k` doesn't affect `d_orig`. The midpoint is a safe choice. But the comment "n[k] ≈ 0, so d_orig ≈ ..." is misleading — `d_orig` is EXACTLY `-(n[i]*corner_i + n[j]*corner_j)` (not approximately), because `n[k] * corner_k = 0 * corner_k = 0` exactly (in IEEE 754). **Minor: drop the "≈" or clarify it's exact.**

---

## 5. Coverage of Review Criteria

### A. Syntax Design
- **Ergonomics:** the unified `chamfer()` with positional shorthand for all 6 use cases (§4.2) is ergonomic and matches today's `bevel`/`clip`/`bevel_brush` syntax token-for-token (modulo the helper name). The `angle=NUMBER` kwarg is the only new syntactic surface. ✓
- **All use cases covered:** yes, modulo N1 (signature mismatch) and N3 (Brush return in brush block). The 6 use cases in §4.2 are syntactically valid; the issue is that the parser doesn't correctly bridge syntax to the `chamfer()` signature.
- **kwarg compatibility:** C4 is fixed — only `angle=NUMBER` and `keep=STRING` kwargs, both single-value, both handled by `_parse_single_value`. ✓
- **Backward compatibility:** the alias wrappers (§7.1) construct the `source`/`plane_spec` tuples correctly, so `bevel(...)` / `clip(...)` / `bevel_brush(...)` calls work via the wrappers. ✓ (But user-written `chamfer(...)` does not — see N1.)

### B. Implementation Plan
- **Line counts:** §8 (lines 1155–1165) revises v1's underestimate per TC7: `parser.py ~+90/-2` (was +40/-2); net `~+402/-284` (was +312/-254). The parser estimate is now realistic (covers `_parse_single_value` extraction ~30 lines, `parse_chamfer_call` ~40 lines, dispatch wiring ~20 lines). ✓
- **Phase independence:** §11 (lines 1387–1393) correctly states A → B → C → D dependency chain (fixes M6). ✓
- **Phase A behavioral changes:** none — `_slice_brush` extraction + `_impl` renaming are pure refactors. ✓ (modulo R1).

### C. Reverse Converter Impact
- **Finding #2 (bevel cutter amount):** the plane-equation approach (§6.3, §9.4) is correct in principle and algebraically equivalent to today's `recognize_bevel` formula for the 45° case. **But the §6.3 main pseudocode and §13 appendix B have sign errors (N2)** — the implementer must use the §5.2.3 or §6.3 "cleaner formulation" formula.
- **Finding #7 (keep-side flip):** §5.2.2 fix is a clarification, not a behavior change (N8). The 45°-chamfer case works correctly (chamfer face spans full box width on edge axis); the arbitrary-angle-clip case is unrecoverable (original box center lost).
- **Dispatch reorder (prism before chamfer):** §6.4 (lines 1004–1017) is sound — prism requires ≥3 non-axis walls; chamfer requires exactly 1. Trying prism first prevents misclassifying a 4-axis-wall + 1-diagonal prism as a chamfer. ✓
- **Corner-clip handling (§9.5):** correctly relaxes the face-count check from `>= 7` (today's `recognize_clip` line 1614) to `5 <= len(faces) <= 8` (§13 line 1448). The per-axis AABB recovery (§9.5 lines 1235–1264) is essentially today's logic (lines 1679–1691) extended to handle the `else: return None` case for opposite-pair missing (geometrically impossible — correct to reject). ✓

### D. Edge Cases
- **Chamfer amount > min_dim/2 (§9.2):** hard error for edge form; no check for plane form. Matches today's behavior. ✓
- **Chamfering non-convex brush (§9.10):** correctly documents that `_brush_to_halfspaces` does NOT return `(None, None)` for non-convex input (fixes v1's m2/TC2 misstatement); the `try/except` at the `_slice_brush` level catches `QhullError` and returns the source brush unchanged. ✓
- **Multiple chamfers (§9.3):** out of scope for v2; design doesn't preclude it. ✓
- **Displacement faces (§9.11) and entity brushes (§9.12):** documented as matching today's behavior (chamfer drops displacement data; entity context lost). ✓

### E. Migration & Compatibility
- **DeprecationWarning (§7.1, §11):** all 3 aliases silent in Phase B; all warn in Phase D (fixes M8). ✓
- **`--legacy-emit` flag (§6.3, §7.2):** realistic; old `_emit_bevel`/`_emit_clip` retained. m5 fix documents that `bevel_brush` round-trip is lossy in both legacy and unified modes (source-mode not preserved). ✓
- **Test suite impact (§6.7, §10.8):** 38 test files impacted; Phase D action item. ✓ (modulo R5).

### F. Missing Considerations
- **CSG cutter chamfered:** §9.4 covers the `ChamferCutter` classifier, but the `_emit_cutter_brush` branch for `ChamferCutter` is not specified (N7).
- **VMF round-trip:** geometrically lossless (emitter.py processes Brush sides generically; only the MapDSL source syntax changes). ✓

---

## 6. Recommendation

**The v2 design is NOT ready for implementation.** It needs **one more revision round** to resolve the 3 blocking issues (N1, N2, N3) before Phase B can begin.

### What's ready now (can proceed in parallel with the revision):
- **Phase A** (pure refactor: rename to `_impl`, extract `_slice_brush`): **ready to implement**. All v1 issues with Phase A are resolved (C1's `_impl` renaming is sound; M6's phase dependency is correctly stated as A → B → C → D). The Phase A refactor is independently mergeable and reversible.
- **C2 fix** (add `chamfer` to top-level dispatch list only): ready to land alongside Phase B.
- **C4 fix** (drop `plane=` kwarg, positional point+normal): ready to land alongside Phase B.
- **C5 fix** (dedicated `parse_chamfer_call`): ready to land alongside Phase B, modulo N1 (the `parse_chamfer_call` → `chamfer()` signature bridge must be specified).
- **§9.5 corner-clip handling**: ready to land alongside Phase C.
- **§6.4 dispatch reorder (prism before chamfer)**: ready to land alongside Phase C.

### What needs another revision:
- **N1 (CRITICAL):** Specify how `parse_chamfer_call` bridges the syntax-to-signature gap — either (a) tuple-construction logic in `parse_chamfer_call`, or (b) `chamfer(*args, **kwargs)` signature with internal form-detection. Update §5.1, §6.1, §6.2 step 2, and §12 consistently.
- **N2 (CRITICAL):** Pick ONE sign convention for the amount-recovery formula and use it consistently across §5.2.3, §6.3 main pseudocode, §6.3 "cleaner formulation" note, §9.4, and §13 appendix B. Recommendation: use the existing `+n·p` (positive dot) convention throughout (matching `LogicalFace.plane_d` at vmf_to_mapdsl.py:808) and write the formula as `amount = (n·corner − chamfer_face.plane_d) / (|n[i]| + |n[j]|)`.
- **N3 (MAJOR):** Make `chamfer` return `list[Side]` for ALL `(min, max)` source cases (extract `.sides` from the `Brush` returned by `_clip_brush_impl` / `_bevel_brush_impl_angle`), OR add an explicit `record_error` branch in `parse_brush` when `helper_sides` is a `Brush` (not a `list`). Update §5.1 dispatch matrix and §6.2 step 2 `parse_brush` modification.

### Minor cleanups for the next revision:
- N4: §4.3 disambiguation table — drop the outer-paren form for `(min)(max)` (use bare coords matching today's `bevel` syntax).
- N5: §4.4 default `keep` value — align with §5.1/§6.1 (`keep="auto"`).
- N6: `parse_chamfer_call` — accept `helper_name` as a parameter (avoid `self.pos -= 2` backup).
- N7: Add `_emit_cutter_brush` `ChamferCutter` branch pseudocode.
- N8: §5.2.2 — acknowledge that the "original box center" is unrecoverable for arbitrary-angle clips that remove an axis face; the fix is a documentation improvement, not a behavior change.
- R1: Verify `_slice_brush` extraction preserves the `keep="positive"` sign flip at clip_brush line 1912.
- R3: Add nested-chamfer test to §7.4 test plan.
- R6: Specify the error class name for the `chamfer_brush_return_in_brush_block` case (or reuse `multi_brush_helper_in_brush_context`).

### Overall assessment:
The v2 design is **substantially better than v1** — the author has engaged seriously with all 29 v1 findings, the §0 revision-summary table is a model of clear issue-tracking, and the §16 "Review Disposition" appendix maps every issue to a fix. The architecture (private `_impl` functions, dual-mode dispatch, plane-equation amount recovery, dedicated `parse_chamfer_call`) is sound. The remaining issues (N1, N2, N3) are **implementation-detail bugs in the pseudocode**, not architectural flaws — they can be fixed without re-thinking the design. After one more revision round to resolve these 3 blocking issues and the 8 minor cleanups, the design should be ready for Phase B implementation.

**Disposition: revise and re-review.** The reviewer is available for a v3 review once N1, N2, N3 are resolved.
