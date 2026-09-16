# Review — Bevel/Clip Consolidation Design v3 (Unified `chamfer()`)

**Reviewer:** REVIEW3-BEVEL-CLIP-CONSOLIDATION sub-agent
**Design doc under review:** `/home/clare/aistuff/projects/MapDSL/research/bevel_clip_consolidation/design_v3.md` (1,875 lines, downloaded to `/tmp/bevel_clip_design_v3.md`)
**Prior review:** `bevel_clip_review_v2.md` (384 lines) — 3 NEW blocking issues (N1, N2, N3) + 5 minor (N4–N8) + 7 non-blocking (R1–R7)
**Source verified against** (`/home/z/scatter_impl/`):
- `brush_helpers.py` (2,137 lines; verified: `bevel`@1707-1882 returns `list[Side]`, `clip_brush`@1885-1966 returns `Brush`, `bevel_brush`@1969-2103 returns `Brush`, HELPERS@2108-2136)
- `parser.py` (2,843 lines; verified: top-level dispatch list @181-186, `TOP_LEVEL_KEYWORDS`@396-405, `_MULTI_BRUSH_HELPERS`@672-678, `parse_helper_call`@721-762, `_parse_helper_args`@764-826, `parse_multi_brush_helper`@948-1046, `_parse_coord_with_arith`@868-913, consume list @986, `_resolve_ref`@44-71)
- `vmf_to_mapdsl.py` (4,987 lines; verified: `LogicalFace.plane_d`@808 `n·p = d` POSITIVE dot product convention; computation @864-866 `d = n[0]*p1[0] + n[1]*p1[1] + n[2]*p1[2]`; `recognize_bevel` formula @1562-1564; `_try_bevel_cutter`@2588-2722 with vertex-farthest heuristic @2706-2718; `_try_clip_cutter`@2725-2753; `_FACE_NAMES_BY_AXIS`@2581)
- `ast_nodes.py` (462 lines; verified: `Coord`@8-15 `@dataclass`, `Brush`@40-50 `@dataclass` with `sides: list[Side]` field, `Side`@26-37 — all are normal dataclasses supporting `isinstance` checks)

Numerical sanity checks (Python scripts run during review) confirm:
- v3 §5.2.3/§6.3/§9.4/§13 formula for the **45° case**: `amount = 20.000000` ✓ (matches `recognize_bevel` line 1564 exactly)
- v3 §5.2.3 formula for the **30° case**: `amount = 16.905989` ✗ (should be `20.000000` — 15% error)
- v3 §5.2.3 formula for the **60° case**: `amount = 29.282032` ✗ (should be `20.000000` — 46% error)
- Dispatch matrix for all 6 use cases (Cases A, B, C, D, A', B') and all 3 alias wrappers: **all dispatch correctly** ✓

---

## 1. Summary

**The v3 design is READY for implementation, with one documentation correction needed.** All 3 blocking issues (N1, N2, N3) from the v2 review are soundly fixed. The fix approaches are correct, verified against the actual source code, and consistent with the existing `recognize_bevel`/`clip_brush`/`bevel_brush` precedent and the `prism` dual-return-type pattern.

One **MAJOR non-blocking** issue was found during verification: the v3 §5.2.3 derivation claims to "generalize" the amount-recovery formula to non-45° angles using the §4.7 angle convention, but the formula presented is **algebraically wrong for non-45° angles**. The bug is **latent** — the actual pseudocode only computes the formula for 45° cases (the cutter emits `point_normal` form for non-45° angles; the standalone recognizer hardcodes `angle=45.0` for the edge form), so the runtime behavior is correct. But the §5.2.3 derivation's generalization claim is incorrect, and a future implementer following the design to extend edge-form emit to non-45° angles (which §4.7 explicitly contemplates) would produce wrong amounts. This should be corrected before the design is relied upon for non-45° generalization, but it does not block Phase A/B/C/D as specified.

The 5 deferred v2-review items (N4–N8) and 7 non-blocking concerns (R1–R7) remain deferred to v4; none block implementation.

---

## 2. N1/N2/N3 Verification Results

### N1 — `chamfer()` signature accepts raw positional args — **FIXED ✓**

**v2 issue:** v2's `chamfer(source, plane_spec, keep, material, angle)` signature expected `source` and `plane_spec` as pre-grouped tuples, but `parse_chamfer_call` calls `fn(*resolved_args, **kwargs)` with raw positional args (e.g. `[Coord, Coord, "top+north", 32, "stone"]`). The mismatch silently mapped args to wrong parameters.

**v3 fix:** Redesign `chamfer(*args, keep="auto", material=None, angle=None)` to accept the same raw positional args the parser produces. Form-detection is moved **inside** `chamfer()`:
- `args[0]` is `Coord` → create-and-chamfer (Case A or D); `args[1]` is the max coord.
- `args[0]` is `Brush` → transform-existing (Case B or C).
- plane-spec arg (`args[2]` for create, `args[1]` for transform) is `str` → edge form; `Coord` → point+normal form.

`parse_chamfer_call` is **unchanged** from v2 (it already does `fn(*resolved_args, **kwargs)`). Alias wrappers simplify to forward positional args verbatim.

**Verification:**

1. **`isinstance(args[0], Coord)` vs `isinstance(args[0], Brush)` is valid.** Confirmed against `ast_nodes.py`:
   - `Coord` is a `@dataclass` (lines 8-15) with fields `x, y, z` — normal class, supports `isinstance`.
   - `Brush` is a `@dataclass` (lines 40-50) with field `sides: list[Side]` — normal class, supports `isinstance`.
   - Both are concrete (not abstract), so `isinstance` checks work correctly without any `ABC`/`__subclasshook__` complications.

2. **`_parse_single_value` output matches what `chamfer()` expects.** Verified against `parser.py:_parse_helper_args`@764-826 (the existing logic that `_parse_single_value` is extracted from):
   - `LPAREN` → `_parse_coord_with_arith()` → `Coord` ✓
   - `NUMBER` → `float` ✓
   - `STRING` → `str` ✓
   - `IDENT 'ref'` → `_BrushRef(name)` → `_resolve_ref` → `Brush` ✓
   - For `chamfer((0 0 0) (128 128 128), "top+north", 32, "stone")`: produces `[Coord, Coord, "top+north", 32.0, "stone"]` — matches Case A expectations.

3. **All 6 use cases dispatch correctly.** Verified numerically with a Python script (`/tmp/verify_alias_dispatch2.py`) that mocks the `_impl` functions and traces the dispatch:

| Use case | Input | Dispatched to | `chamfer()` return |
|---|---|---|---|
| Case A: create+edge+45° | `chamfer(Coord, Coord, "top+north", 32, "stone")` | `_bevel_direct` | `list[Side]` ✓ |
| Case B: transform+edge+45° | `chamfer(Brush, "top+north", 32, "stone")` | `_bevel_brush_impl` | `Brush` ✓ |
| Case C: transform+pn | `chamfer(Brush, Coord, Coord, "negative")` | `_clip_brush_impl` | `Brush` ✓ |
| Case D: create+pn (N3 fix) | `chamfer(Coord, Coord, Coord, Coord)` | `_box_from_min_max` → `_clip_brush_impl` → `.sides` unwrap | `list[Side]` ✓ |
| Case A': create+edge+30° (N3 fix) | `chamfer(Coord, Coord, "top+north", 32, angle=30)` | `_box_from_min_max` → `_bevel_brush_impl_angle` → `.sides` unwrap | `list[Side]` ✓ |
| Case B': transform+edge+30° | `chamfer(Brush, "top+north", 32, angle=30)` | `_bevel_brush_impl_angle` | `Brush` ✓ |

4. **Alias wrappers forward positional args correctly.** Verified for all 3:
   - `bevel(min, max, edge, amount, mat)` → `chamfer(min, max, edge, amount, mat, angle=45)` → dispatches to `_bevel_direct` ✓
   - `clip_brush(brush, point, normal, keep, mat)` → `chamfer(brush, point, normal, keep, mat)` → dispatches to `_clip_brush_impl` ✓
   - `bevel_brush(brush, edge, amount, mat)` → `chamfer(brush, edge, amount, mat, angle=45)` → dispatches to `_bevel_brush_impl` ✓

5. **User-written `chamfer(...)` syntax works** (the v2-blocking case). For `chamfer((0 0 0) (128 128 128), "top+north", 32, "stone")`, `parse_chamfer_call` produces `resolved_args = [Coord, Coord, "top+north", 32.0, "stone"]`, calls `chamfer(*resolved_args)` with default kwargs, and `chamfer()` correctly dispatches to Case A → `_bevel_direct` → returns `list[Side]`. ✓

**New problems introduced:** none.

---

### N2 — Amount-recovery formula uses `+n·p` consistently — **FIXED ✓ (for 45°; see §3.1 for non-45° generalization issue)**

**v2 issue:** v2's amount-recovery formula mixed `+n·p` (positive dot, matching `LogicalFace.plane_d` at vmf_to_mapdsl.py:808) and `−n·p` (negative dot, `n·x+d=0` convention) across the 4 formula locations, producing sign errors (`−20.0` in §6.3 main) and magnitude errors (`180.0` instead of `20.0` in §13 appendix B — a 9× error).

**v3 fix:** Pick ONE convention: `+n·p` (positive dot product), matching `LogicalFace.plane_d`. The formula is now `amount = (d_corner_pos − chamfer_face.plane_d) / (|n[i]| + |n[j]|)` everywhere.

**Verification:**

1. **`LogicalFace.plane_d` is `+n·p` (POSITIVE dot product).** Verified at:
   - `vmf_to_mapdsl.py:808`: `plane_d: float  # n·p = d for any point p on the face`
   - `vmf_to_mapdsl.py:864-866`: `# Compute plane_d = n · p1 using raw Python` / `d = n[0]*float(p1[0]) + n[1]*float(p1[1]) + n[2]*float(p1[2])`
   - Unambiguous: positive dot product, NOT `n·x+d=0`.

2. **The v3 formula is algebraically correct for the 45° case.** Verified numerically (`/tmp/verify_n2_recognize_bevel_match.py`):
   - Test case: box (0,0,0)-(100,100,100), edge="top+north", amount=20.
   - v3 formula: `d_corner_pos = 141.421356`, `chamfer_d_pos = 113.137085`, divisor = `|n[2]| + |n[1]| = 0.707107 + 0.707107 = 1.414214`.
   - `amount_v3 = (141.4214 - 113.1371) / 1.4142 = 20.000000` ✓
   - `recognize_bevel` formula: `expected_d_no_chamfer = 141.421356`, `chamfer_d = 113.137085`, divisor = `sqrt(2) = 1.414214`.
   - `amount_rb = (141.4214 - 113.1371) / 1.4142 = 20.000000` ✓
   - **The two formulas match exactly** (the divisors are equal: `|n[i]| + |n[j]| = sqrt(2)` for 45°).
   - The v3 formula reduces to `recognize_bevel`'s formula at vmf_to_mapdsl.py:1562-1564 when `|n[i]| = |n[j]| = 1/√2`.

3. **All 5 formula locations use the same `+n·p` convention.** Verified by direct reading of v3 §5.2.3 (lines 67-95), §6.3 main pseudocode (lines 110-148), §6.3 N2 fix note (lines 183), §9.4 (lines 90-108), §13 appendix B (lines 1-6 of chunk 6). All use:
   - `chamfer_d_pos = chamfer_face.plane_d` (= `+n·p_shifted`) — positive dot
   - `d_corner_pos = +n · corner` — positive dot
   - `amount = (d_corner_pos - chamfer_d_pos) / (|n[i]| + |n[j]|)` — consistent signs

   No mixing of `−n·p` and `+n·p` conventions. The v2 §6.3 main `−amount` bug and §13 appendix B `180` magnitude bug are both eliminated.

4. **The cutter pseudocode's `if amount < 0: return None` rejection check is correct for 45° cases.** For a valid 45° chamfer, `d_corner_pos > chamfer_d_pos` (the chamfer plane is shifted inward, so `n·p_shifted < n·corner`), so `amount > 0` and the rejection check passes. ✓

**New problems introduced:** none in the 45° path. However, the v3 §5.2.3 derivation's claim to "generalize it to non-45° angles" introduces a new algebraic error in the documented (not runtime) formula — see §3.1 below.

---

### N3 — `chamfer()` returns `list[Side]` for ALL create cases; `parse_brush` records error for `Brush` returns — **FIXED ✓**

**v2 issue:** v2's dispatch matrix returned `Brush` (not `list[Side]`) for create-and-clip (row 4) and create-and-angled-chamfer (row 6). The brush-block path requires `list[Side]`; a `Brush` return was silently dropped by `parse_brush` (no `record_error` called), contradicting the inline comment that said "record_error and skip".

**v3 fix:**
- (a) `chamfer()` always returns `list[Side]` for `(min, max)` source cases. The `Brush` returned by `_clip_brush_impl` (Case D) and `_bevel_brush_impl_angle` (Case A') is unwrapped via `.sides` inside `chamfer()`:
  ```python
  return result.sides if isinstance(result, Brush) else result
  ```
- (b) `parse_brush` explicitly `record_error`s when `chamfer()` returns a `Brush` inside a brush block (transform-existing-in-brush-block misuse), reusing the existing `multi_brush_helper_in_brush_context` error class per R6.

**Verification:**

1. **The `.sides` unwrap is present in the right places.** Verified in v3 §5.1 pseudocode:
   - Case A (create+edge+45°): returns `_bevel_direct(...)` directly — `_bevel_direct` returns `list[Side]` (verified against `brush_helpers.py:1707` signature `-> list[Side]` and line 1882 `return sides`). No unwrap needed. ✓
   - Case A' (create+edge+θ≠45°): line 212 `return result.sides if isinstance(result, Brush) else result` — unwrap present. ✓
   - Case D (create+pn): line 245 `return result.sides if isinstance(result, Brush) else result` — unwrap present. ✓
   - Transform-existing rows (B, C, B'): return `Brush` directly (no unwrap) — correct for top-level `as` syntax. ✓

2. **The `parse_brush` modification is correct.** Verified against the existing `parse_brush` code at `parser.py:705-710`:
   ```python
   # Existing (today):
   if t.type == TokenType.IDENT and self.peek(1).type == TokenType.LPAREN:
       helper_sides = self.parse_helper_call()
       brush.sides.extend(helper_sides)
       continue
   ```
   The v3 modification adds a `chamfer` check before the generic `parse_helper_call`, plus an explicit `elif isinstance(helper_sides, Brush): record_error(...)` branch:
   ```python
   if t.type == TokenType.IDENT and self.peek(1).type == TokenType.LPAREN:
       if t.value == 'chamfer':
           helper_sides = self.parse_chamfer_call()
       else:
           helper_sides = self.parse_helper_call()
       if isinstance(helper_sides, list):
           brush.sides.extend(helper_sides)
       elif isinstance(helper_sides, Brush):
           self.record_error(
               class_name="multi_brush_helper_in_brush_context",
               message="chamfer() with a brush source returns a Brush — use it at top level...",
           )
       continue
   ```
   This correctly handles all 3 return shapes from `parse_chamfer_call`:
   - `list[Side]` → extends `brush.sides` ✓
   - `Brush` → records error, skips ✓
   - `[]` (empty list, from the `list[Brush]` defensive check inside `parse_chamfer_call`) → extends with empty list (no-op) ✓

3. **`parse_chamfer_call`'s defensive `list[Brush]` check is harmless.** The v3 `chamfer()` never returns `list[Brush]` (it returns `list[Side]` or `Brush`). But `parse_chamfer_call` includes a check:
   ```python
   if isinstance(result, list) and result and isinstance(result[0], Brush):
       self.record_error(class_name="multi_brush_helper_in_brush_context", ...)
       return []
   ```
   This check is defensive (matches `parse_helper_call`@749-762's pattern) and never fires for `chamfer()` in practice. ✓

4. **`parse_multi_brush_helper` correctly wraps the dual return type.** Verified against `parser.py:948-1046`:
   - `list[Side]` → `[Brush(sides=result)]` (line 1037 pattern) ✓
   - `Brush` → `[result]` (line 1039 pattern) ✓
   - The v3 modification adds a `chamfer`-specific branch that calls `parse_chamfer_call` (with the `self.pos -= 2` backup, which is the deferred N6 issue — works correctly but is fragile).

5. **All 6 use cases verified numerically** (`/tmp/verify_alias_dispatch2.py`):
   - Cases A, D, A' (create-and-chamfer): return `list[Side]` ✓
   - Cases B, C, B' (transform-existing): return `Brush` ✓
   - If a transform-existing chamfer is called inside a brush block, `parse_brush`'s `elif isinstance(helper_sides, Brush)` branch fires and records the error. ✓

**New problems introduced:** none.

---

## 3. Remaining Issues

### 3.1 MAJOR (non-blocking, documentation): §5.2.3 non-45° generalization is algebraically wrong

**Where:** v3 §5.2.3 (lines 65-95 of chunk 3), specifically the derivation comment block:
```
# The chamfer plane is shifted INWARD from the corner by `amount` along -n.
# The shift along -n changes n · x by  -amount * (|n[i]| + |n[j]|)
# (the shift vector is -amount * (n[i]/|n[i]|) * e_i - amount * (n[j]/|n[j]|) * e_j,
#  and n · (that vector) = -amount * (|n[i]| + |n[j]|)).
```

And the formula:
```python
amount = (d_corner_pos - chamfer_d_pos) / (abs(n[i]) + abs(n[j]))
```

**The bug:** The derivation assumes the shift vector is `-amount * (n[i]/|n[i]|) * e_i - amount * (n[j]/|n[j]|) * e_j` — i.e. the shift is `amount` along **both** axes. This is only true for the 45° case where the insets on both faces are equal.

Per v3 §4.7 (the angle convention the derivation claims to use):
- `amount` = perpendicular inset on **face 1** (the first face named in the edge selector)
- Inset on **face 2** = `amount * tan(angle)`

So for non-45° angles, the shift on face 2's axis is `amount * tan(angle)`, NOT `amount`. The correct shift vector is:
```
-amount * (n[i]/|n[i]|) * e_i - amount*tan(angle) * (n[j]/|n[j]|) * e_j
```

The correct derivation:
```
n · shift = -amount * |n[i]| - amount*tan(angle) * |n[j]|
chamfer_d_pos = d_corner_pos - amount * (|n[i]| + tan(angle)*|n[j]|)
amount = (d_corner_pos - chamfer_d_pos) / (|n[i]| + tan(angle)*|n[j]|)
```

For 45° (`tan(45°)=1`), this reduces to the v3 formula. For other angles, the v3 formula is wrong.

**Numerical verification** (`/tmp/verify_v3_formula.py`):

| Angle | True `amount` | v3 formula | Correct formula | v3 error |
|---|---|---|---|---|
| 45° | 20.0 | **20.000000** ✓ | 20.000000 | 0% |
| 30° | 20.0 | **16.905989** ✗ | 20.000000 | 15% |
| 60° | 20.0 | **29.282032** ✗ | 20.000000 | 46% |

**Why this is non-blocking (latent):**
1. The v3 §6.3 cutter pseudocode only uses the formula for 45° cases (`if is_45:` branch). For non-45° cases, it emits `point_normal` form (no `amount` field). So the wrong formula is computed but its result is discarded for non-45° cutters.
2. The v3 §13 appendix B standalone recognizer hardcodes `angle=45.0` for the edge form. The formula is only computed when the chamfer normal is at 45° (per the `abs(v1 - v2) < 0.15` check earlier in `recognize_chamfer`). For non-45° cases, the recognizer emits `point_normal` form.
3. The cutter's `if amount < 0: return None` rejection check uses the formula for both 45° and non-45° cases, but for valid chamfers the (wrong) value is still positive, so the check passes correctly.

**Why this should be corrected before relying on the generalization:**
1. The v3 §5.2.3 derivation explicitly claims to "generalize it to non-45° angles using the §4.7 convention" — this claim is incorrect.
2. The v3 §4.7 explicitly contemplates non-45° angles (`angle < 45°`, `angle > 45°`), and the forward helper supports them (Case A' and Case B').
3. A future implementer extending edge-form emit to non-45° angles (e.g. adding a non-45° branch to `recognize_chamfer` that emits `chamfer(ref, "edge", amount, angle=30)`) would use the v3 formula and get wrong amounts.

**Required fix:** Update §5.2.3's derivation to use the correct shift vector. The formula becomes:
```python
# Correct formula (works for ALL angles including 45°):
amount = (d_corner_pos - chamfer_d_pos) / (abs(n[i]) + math.tan(math.radians(angle)) * abs(n[j]))
# Equivalently (since |n[i]| = cos(angle), |n[j]| = sin(angle), and the chamfer normal is unit):
# amount = (d_corner_pos - chamfer_d_pos) * math.cos(math.radians(angle))
# For 45°: reduces to (d_corner_pos - chamfer_d_pos) / sqrt(2) — matches recognize_bevel.
```

Alternatively, if the design does not intend to support non-45° edge-form recognition (only 45° is recognized; non-45° always emits point+normal), then §5.2.3 should drop the "generalize to non-45° angles" claim and explicitly state that the formula is 45°-only.

**Severity:** MAJOR (incorrect algebra in the documented generalization), but **non-blocking** for Phase A/B/C/D as specified (the actual pseudocode only exercises the 45° case, where the formula is correct).

---

### 3.2 Deferred v2-review items (N4–N8, R1–R7) — not addressed in v3, do not block implementation

v3 explicitly defers these to a v4 cleanup. They are listed for completeness:

| ID | Severity | Issue | Status |
|---|---|---|---|
| N4 | MINOR | §4.3 disambiguation table inconsistent with §4.2 examples (outer-paren form) | Deferred to v4 (design intent clear; §4.2 is authoritative) |
| N5 | MINOR | §4.4 vs §5.1/§6.1 default `keep` value discrepancy (`"negative"` vs `"auto"`) | Deferred to v4 (both resolve to `"negative"` for edge form; semantic behavior identical) |
| N6 | MINOR | `parse_chamfer_call`'s `self.pos -= 2` backup is fragile | Deferred to v4 (works correctly; cleaner refactor deferred) |
| N7 | MINOR | `ChamferCutter` emit code in `_emit_cutter_brush` not specified | Deferred to v4 (implementer can mirror today's `BevelCutter`/`ClipCutter` branches) |
| N8 | MINOR (pre-existing) | §5.2.2 fix doesn't fully recover original box center for arbitrary-angle clips | Deferred to v4 (same as today's `recognize_clip`; documentation-only improvement) |
| R1 | non-blocking | `_slice_brush` extraction must preserve `keep="positive"` sign flip | Verify during Phase A implementation |
| R2–R7 | non-blocking | Various (emitter comments, nested chamfer tests, stats dict schema, error class names) | Verify during implementation |

---

### 3.3 Minor observations (not blocking, not new)

- **§6.3 cutter pseudocode line 116-117 (`corner_k` midpoint choice):** The comment says "n[k] ≈ 0, so d_corner_pos = n[i]*corner_i + n[j]*corner_j (the corner_k term vanishes exactly in IEEE 754 because 0 * corner_k == 0)." This is slightly misleading — `n[k]` is computed from the chamfer face's normal and may have a tiny nonzero component (e.g. `1e-16` due to float roundoff), so the term vanishes *approximately*, not *exactly*. Immaterial for the formula's correctness.

- **`parse_chamfer_call` accepts `keep=` as a kwarg (line 308), but §4.1 grammar says only `angle=NUMBER` is a kwarg.** This is the N5 inconsistency in a different form. Not blocking.

- **`chamfer()` raises `TypeError` if `args[0]` is a `list` (e.g. from `_resolve_ref` returning multiple brushes for nested CSG).** This propagates as an uncaught Python exception. Not a design bug (the user wouldn't intentionally write `chamfer([ref("a"), ref("b")], ...)`), but a future improvement could `record_error` instead of `raise`.

---

## 4. Final Recommendation

### **APPROVE for implementation.**

The v3 design soundly fixes all 3 blocking issues (N1, N2, N3) from the v2 review:

- **N1 (CRITICAL):** `chamfer(*args, ...)` signature with internal form-detection is correct, verified against `ast_nodes.py` (Coord and Brush are both `@dataclass` types supporting `isinstance`), `_parse_helper_args` output (matches what `chamfer()` expects), and all 6 use cases + 3 alias wrappers (dispatch verified numerically).
- **N2 (CRITICAL):** The `+n·p` convention is used consistently across all 5 formula locations, matching `LogicalFace.plane_d` at `vmf_to_mapdsl.py:808` and `:864-866`. The 45° formula gives `20.000000`, matching `recognize_bevel` line 1564 exactly. The v2 sign/magnitude errors are eliminated.
- **N3 (MAJOR):** `chamfer()` returns `list[Side]` for all `(min, max)` source cases (`.sides` unwrap present in Cases A' and D). `parse_brush` explicitly `record_error`s for `Brush` returns inside brush blocks, reusing `multi_brush_helper_in_brush_context` per R6.

### Conditions / follow-ups (non-blocking):

1. **§3.1 (MAJOR, non-blocking):** Before extending edge-form recognition/emit to non-45° angles (which §4.7 contemplates), correct the §5.2.3 derivation's shift-vector formula to include the `tan(angle)` factor on `|n[j]|`. The 45° case (which is all the current pseudocode exercises) is correct as-is. **Recommended action:** update §5.2.3's derivation comment block to either (a) fix the formula to `amount = (d_corner_pos - chamfer_d_pos) / (|n[i]| + tan(angle)*|n[j]|)`, or (b) drop the "generalize to non-45° angles" claim and explicitly mark the formula as 45°-only. This is a documentation correction, not a code change.

2. **N4–N8, R1–R7 (MINOR/non-blocking):** Address in a v4 cleanup if desired. None block Phase A/B/C/D.

### Implementation phases (per v3 §11, dependency chain A → B → C → D):

- **Phase A** (pure refactor: rename to `_impl`, extract `_slice_brush`): **ready to implement immediately.** No v3 issues affect Phase A.
- **Phase B** (additive: `chamfer()` + `parse_chamfer_call` + alias wrappers + parser wiring): **ready to implement.** N1 and N3 fixes are sound; verified dispatch for all 6 use cases.
- **Phase C** (consolidate: replace recognizers, fix Finding #2 and #7, reorder dispatch, complete `_emit_chamfer`): **ready to implement.** N2 fix is sound for the 45° case (which is all the recognizer uses). The §3.1 non-45° generalization issue is latent and does not affect Phase C as specified.
- **Phase D** (deprecate: `DeprecationWarning`, `--legacy-emit`, migration script, docs): **ready to implement** after Phase C.

**Disposition: APPROVE for implementation.** The §3.1 documentation correction should be applied before the design is treated as the authoritative reference for non-45° angle chamfer recovery, but it does not block any of the four implementation phases.

---

**End of v3 review.**
