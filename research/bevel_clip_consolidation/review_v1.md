# Review — Bevel/Clip Consolidation Design (Unified `chamfer()`)

**Reviewer:** REVIEW-BEVEL-CLIP-CONSOLIDATION sub-agent
**Design doc under review:** `/home/clare/aistuff/projects/MapDSL/research/bevel_clip_consolidation/design.md` (934 lines)
**Source verified against:** `/tmp/scatter_impl_src/{brush_helpers.py, vmf_to_mapdsl.py, parser.py, ast_nodes.py, emitter.py}` (line numbers in design match the sandbox copy exactly for `bevel`@1707, `clip_brush`@1885, `bevel_brush`@1969, `recognize_bevel`@1415, `recognize_clip`@1598, `_try_bevel_cutter`@2588, `_try_clip_cutter`@2725, `_classify_gap_cutters`@3182, `emit_solid`@3482, `_emit_bevel`@3703, `_emit_clip`@3719, `_emit_cutter_brush`@3824, HELPERS@2108).
**Context:** `comprehensive_review.md` §2.1 Point 3 (lines 75–81), Finding #2 (line 24), Finding #7 (line 39); `worklog.md` EVAL-GAUNTLET-DESIGN (line 1235: "3 bevel-cutter round-trips" on XFAIL list).

---

## 1. Summary

The consolidation is **directionally sound** — the observation that `bevel` / `clip_brush` / `bevel_brush` are three spellings of "slice a box with one plane" is correct, and the unified `chamfer()` syntax with an edge-selector shorthand + `plane=` long form is a genuine ergonomic improvement. The single-recognizer proposal cleanly eliminates the §2.1 Point 3 order-dependency, and the §9.5 corner-clip extension is a real coverage win.

However, the design has **6 critical issues that will cause wrong behavior or breakage if implemented as written**. The most severe are:

1. **Infinite recursion** between `chamfer()` and its alias wrappers (`bevel` → `chamfer` → `bevel` → …) — §6.1 dispatch matrix and §7.1 alias code are mutually circular.
2. **Parser-dispatch contradiction** — §6.2 adds `chamfer` to `_MULTI_BRUSH_HELPERS` (making it top-level-only), but §12 shows `chamfer((min)(max), …)` *inside* a `brush "wall1" { … }` block.
3. **Return-type inconsistency** — today's `bevel` returns `list[Side]` (so it can be called inside a brush block); `clip_brush`/`bevel_brush` return `Brush`. The unified `chamfer` claims `-> Brush` but must delegate to `bevel` (which returns `list[Side]`) for the bit-exact fast path.
4. **kwarg parser cannot parse `plane=(p) (n)`** — the proposed `_parse_single_value()` consumes one value; `plane=(64 64 32) (0 0 1)` has two consecutive coord tuples.
5. **kwarg-passing breaks every other helper** — `fn(*args, **kwargs)` on `box`/`wedge`/etc. raises `TypeError` unless every helper is wrapped.
6. **Finding #2 "fix" doesn't fix Finding #2** — §6.3's `_try_chamfer_cutter` selects the chamfer face by its 45° normal, but Finding #2's root cause (per `comprehensive_review.md` line 24) is that the fragment's *diagonal* face IS at 45° — the new code picks the same wrong face.

Beyond these, the angle convention is internally inconsistent between §5.1 and §10.6, the `_emit_chamfer` body is left as `...` for two of the four cases, and the claim that "Phases A/B/C are independently mergeable" is wrong (B depends on A's `_slice_brush`; C depends on B's parser changes).

Recommended disposition: **revise and re-review before Phase A begins**. The consolidation is worth doing, but the current design cannot be implemented as written.

---

## 2. Critical Issues (must-fix before implementation)

### C1. Infinite recursion between `chamfer()` and its alias wrappers

**Where:** §6.1 dispatch matrix (line 372–379) and §7.1 alias code (lines 538–553).

§6.1 dispatch matrix says `chamfer` with source `(min, max)` + edge selector + angle 45 **"Delegates to `bevel(min, max, edge, amount, material)`"**. §7.1 shows the alias:

```python
def bevel(min_coord, max_coord, edge, amount=16.0, material="concrete/concretewall001a"):
    import warnings
    warnings.warn("bevel() is deprecated; use chamfer(...)", DeprecationWarning, stacklevel=2)
    return chamfer(source=(min_coord, max_coord),
                   plane_spec=("edge", edge, amount),
                   keep="auto", material=material, angle=45)
```

If `bevel` calls `chamfer` and `chamfer` delegates to `bevel`, every `bevel(...)` call recurses forever (until Python's recursion limit). The same applies to `clip_brush` ↔ `chamfer` and `bevel_brush` ↔ `chamfer`.

**Fix:** the design must explicitly preserve the original implementations as **private** functions (e.g. `_bevel_direct(min, max, edge, amount, material)`, `_clip_brush_impl(brush, point, normal, keep, material)`, `_bevel_brush_impl(brush, edge, amount, material)`) and have `chamfer` delegate to those. The public `bevel`/`clip_brush`/`bevel_brush` wrappers call `chamfer`, and `chamfer` calls the `_impl` functions — breaking the cycle. §5.1.1 already gestures at this ("the helper calls today's `bevel(min, max, edge, amount, material)` directly") but §6.1 and §7.1 contradict it.

### C2. Parser-dispatch contradiction — `chamfer` cannot be both top-level-only and brush-block-callable

**Where:** §6.2 step 1 (line 400) vs §12 Appendix A (lines 786–788).

§6.2 step 1 says:

> Add "chamfer" to the multi-brush dispatch lists at parser.py:181–186 **and 672–678** (alongside 'clip', 'bevel_brush'). This makes chamfer(...) parse as a top-level transform statement.

`parser.py:672–678` is `_MULTI_BRUSH_HELPERS`, the **brush-block guard list**. Any helper in this list, when called inside `brush "name" { … }`, triggers `record_error(class_name="multi_brush_in_brush_block", …)` at parser.py:686–690 and is skipped.

But §12 shows:

```mapdsl
brush "wall1" {
    chamfer((0 0 0) (128 128 128), "top+north", 32, "stone")
}
```

If `chamfer` is in `_MULTI_BRUSH_HELPERS`, this raises a `multi_brush_in_brush_block` error and produces an empty brush. The §12 example is the **primary use case** (create-and-chamfer, replacing `bevel(...)`), so this is not a minor inconsistency — it breaks the consolidation's main value proposition.

Note: today's `bevel` is **not** in `_MULTI_BRUSH_HELPERS` (only `clip` is; `bevel_brush` is in the top-level dispatch list at 181–186 but not in `_MULTI_BRUSH_HELPERS` — see Technical Correction TC1). `bevel` is dispatched via `parse_helper_call` (parser.py:721–762), which expects `list[Side]` return and extends `brush.sides`. The design must preserve this dual-path behavior for `chamfer`.

**Fix:** add `chamfer` to the top-level dispatch list at parser.py:181–186 **only** (NOT to `_MULTI_BRUSH_HELPERS` at 672–678). Then `chamfer` dispatches like `prism`/`bevel_brush`:
- At top level → `parse_multi_brush_helper` → `Brush` return path (transform-existing case).
- Inside a brush block → `parse_helper_call` → `list[Side]` return path (create-and-chamfer case).

This requires `chamfer` to return `list[Side]` when source is `(min, max)` and `Brush` when source is a `Brush` ref (see C3). `parse_multi_brush_helper` (parser.py:1033–1039) already wraps `list[Side]` into `Brush(sides=result)` for the top-level case, so the dual-path works.

### C3. Return-type inconsistency — `chamfer` cannot return both `list[Side]` and `Brush`

**Where:** §6.1 docstring (line 360: "Returns: Brush") vs §6.1 dispatch matrix (line 374: "Delegates to `bevel(...)`").

Today's `bevel` (brush_helpers.py:1707–1882) returns `list[Side]` (line 1882: `return sides`). Today's `clip_brush` (1885–1966) and `bevel_brush` (1969–2103) return `Brush` (lines 1966, 2103).

The design's `chamfer` claims `-> Brush`, but its dispatch matrix delegates the create-and-45°-chamfer case to `bevel(...)`, which returns `list[Side]`. So `chamfer`'s actual return type depends on the dispatch path:
- `(min, max)` + edge + 45° → `list[Side]` (from `bevel`)
- `Brush` + edge + 45° → `Brush` (from `bevel_brush`)
- `Brush` + plane → `Brush` (from `clip_brush`)

This is a problem for both call paths:
- **Inside a brush block** (`parse_helper_call`): expects `list[Side]`. If `chamfer` returns `Brush`, the check at parser.py:749–761 raises `multi_brush_helper_in_brush_context`.
- **At top level** (`parse_multi_brush_helper`): handles both `list[Side]` (wrapped into `Brush`) and `Brush` (returned as-is) via the fallback at parser.py:1033–1039. This path works.

So the brush-block path only works if `chamfer` returns `list[Side]` for the create-and-chamfer case. The design must either:
1. Make `chamfer` return `list[Side]` when `source` is `(min, max)` and `Brush` when `source` is a `Brush` ref (dual-mode, like `prism`), OR
2. Make `chamfer` always return `Brush` and remove the §12 brush-block example (top-level only, like `clip`).

Option 1 is what the design implicitly assumes but doesn't state; option 2 breaks the §12 example.

### C4. kwarg parser cannot parse `plane=(64 64 32) (0 0 1)`

**Where:** §6.2 step 2 (lines 404–424) and §4.2 case (c) (line 152).

The proposed `_parse_helper_args_with_kwargs` calls `self._parse_single_value()` for each kwarg value:

```python
val = self._parse_single_value()
kwargs[key] = val
```

But the syntax `plane=(64 64 32) (0 0 1)` (§4.2 case c, line 152; §4.1 grammar line 137) has **two consecutive coord tuples** as the value. `_parse_single_value()` — which doesn't exist in the current parser (see Major Issue M3) — would consume only the first coord `(64 64 32)`, then the comma-separator logic at line 419 (`if self.peek().type == TokenType.COMMA: self.advance()`) would NOT fire (the next token is `(`, not `,`), so the loop would `break` at line 422. The second coord `(0 0 1)` would be lost.

Result: `chamfer(ref("b1"), plane=(64 64 32) (0 0 1), keep="negative")` parses as `kwargs={'plane': Coord(64,64,32)}` and `args=[ref("b1")]`, with `(0 0 1)` silently dropped. The helper would then receive a plane with no normal.

**Fix options:**
- **(a)** Require the long form to use nested parens: `plane=((64 64 32) (0 0 1))`. This makes `_parse_single_value` parse a single value (a 2-tuple of Coords). The grammar in §4.1 must be updated.
- **(b)** Special-case `plane=` in the kwarg parser to consume two consecutive coords.
- **(c)** Drop the `plane=` kwarg and require the positional shorthand `chamfer(ref("b1"), (p), (n), keep="negative")` (§4.3 line 170) for the point+normal form. This avoids the multi-value kwarg issue entirely but loses the `keep=` keyword in this form.

Option (a) is cleanest. The design should pick one and update §4.1, §4.2, and §12 consistently.

### C5. `fn(*args, **kwargs)` breaks every helper that doesn't accept `**kwargs`

**Where:** §6.2 step 3 (line 426).

> Update `parse_multi_brush_helper` (948+) to pass kwargs through to the helper. The simplest approach: helpers that don't accept `**kwargs` simply ignore them; `chamfer` accepts them explicitly.

This is **not how Python works**. Calling `box(*args, keep="negative")` raises `TypeError: box() got an unexpected keyword argument 'keep'`. The design's claim that "helpers that don't accept `**kwargs` simply ignore them" is false.

The current call sites are:
- `parse_helper_call` (parser.py:739): `result = fn(*resolved_args)`
- `parse_multi_brush_helper` (parser.py:1015): `result = fn(*resolved_args)`

If the design changes these to `fn(*resolved_args, **kwargs)`, every helper (`box`, `cube`, `wedge`, `cylinder`, `stairs`, `hollow`, `polyhedron`, `extrude`, `revolve`, `arch`, `angled_wall`, `prism`, `translate`, `mirror`, `array`, `rotate`, `scale`, `subtract`, `intersect`, `union`, `hull`) would need to accept `**kwargs` or be wrapped. That's 20+ helpers to modify — far more invasive than the "+40 lines in parser.py" claimed in §8.

**Fix:** only pass kwargs when `helper_name == 'chamfer'`. Or: add a `**_extra` sink to every helper signature. Or: dispatch `chamfer` through a dedicated `parse_chamfer_call` method that uses the kwarg parser, leaving `parse_helper_args` untouched for all other helpers. The last option is the least invasive and is recommended.

### C6. The Finding #2 "fix" doesn't fix Finding #2

**Where:** §6.3 `_try_chamfer_cutter` pseudocode (lines 456–480) and §9.4 (lines 645–656).

`comprehensive_review.md` line 24 (Finding #2) states the root cause:

> `_try_bevel_cutter` at lines 2610–2644 picks the chamfer-face vertex **farthest from the cutter's boundary** as the "shifted corner", but on real subtract output the fragment's diagonal face is **not the chamfer face** — it spans the full cutter. The recovered `amount` is therefore the cutter's full width, not the chamfer inset.

The current `_try_bevel_cutter` (vmf_to_mapdsl.py:2588–2722) identifies the chamfer face via `_faces_adjacent_to_gap` (line 2601) + 45° normal check (lines 2616–2622). The design's `_try_chamfer_cutter` uses the **same identification logic**:

> # 1. Among `faces`, find the one whose normal has 2 nonzero components
> #    each ≈ ±0.7071 (tol 0.02). That's the chamfer face.

If the fragment's diagonal face IS at 45° (which it is — it's the cutter's chamfer face exposed on the fragment surface), the design's step 1 picks the **same face** as today's code. The "pick closest vertex" fix (lines 467–476) changes which vertex is used for amount recovery, but doesn't address the root cause: the face identified is the fragment's diagonal face, not the cutter's original chamfer face.

For a fragment where the chamfer face spans the full cutter width (the case Finding #2 describes), ALL 4 vertices are at the cutter boundary — the "closest to boundary" vertex has distance 0, giving `amount = 0` (or undefined). The "farthest from boundary" vertex has distance = cutter width, giving `amount = cutter width` (today's bug). Neither is correct.

**Fix:** the design needs to explain how to distinguish the cutter's chamfer face from the fragment's diagonal face on subtract output. Possible approaches:
- Use the cutter AABB (recovered from gap + parent boundary extension) to identify which face vertices are "interior" to the cutter (shifted) vs. "on the cutter boundary" (un-shifted). The amount is the distance from the interior vertices to the cutter boundary, measured along the chamfer normal.
- Or: use the `_decompose_gaps` gap AABB to recover the cutter box, then compute the chamfer face from the cutter box + edge selector, bypassing the fragment's face entirely.

The design's current pseudocode doesn't do either. This issue means `subtract_bevel`, `subtract_bevel_brush`, and `subtract_mixed_box_bevel` will continue to fail (the 3 XFAIL tests in the eval gauntlet per worklog line 1235).

---

## 3. Major Issues (should-fix)

### M1. Angle convention is inconsistent between §5.1 and §10.6

**Where:** §5.1 (line 225) vs §10.6 (line 725).

§5.1:
> the normal is computed as: project the two face normals (each ±axis) onto the plane spanned by them, **rotate by `angle` from the bisector**. For `angle=45` this reduces to the equal-components case.

This says angle is measured **from the bisector**. If the bisector is at 45° from each face (the equal-components case), then `angle=0` from the bisector gives the equal-components chamfer (today's bevel). `angle=45` from the bisector would rotate the normal to align with one face — degenerate.

§10.6:
> the chamfer leans **symmetrically** — the angle is measured from the bisector of the two face normals, so **`angle=45` produces an equal-components chamfer** (today's bevel), `angle=30` produces a chamfer that cuts 30° from one face and 60° from the other.

This says `angle=45` gives the equal-components chamfer, contradicting §5.1 (where `angle=0` from bisector gives equal-components). Also, §10.6 says "symmetrically" but then describes an **asymmetric** result (30° from one face, 60° from the other) — these are contradictory within the same paragraph.

The amount formula in §5.2.3 (`amount_along_normal = amount * (cos θ + sin θ)`) is correct **only** for the symmetric case where both face normals are cut at angle θ from the original corner. For the asymmetric case (one face at θ, the other at 90°−θ), the formula is different and depends on which face is "shallow" vs. "steep".

**Fix:** pick ONE convention and state it unambiguously. Recommendation: `angle` = the chamfer angle measured from face 1's normal (the first face in the edge selector, e.g. "top" in "top+north"). `angle=45` gives today's bevel (symmetric). `angle=30` cuts 30° from "top" and 60° from "north" (asymmetric, top is the shallow face). Then update §5.1, §5.2.3, and §10.6 to be consistent, and derive the correct amount formula for the asymmetric case.

### M2. `source_is_box` recovery is wrong for transform-existing edge-selector chamfers

**Where:** §6.3 (line 451).

> In practice, **`source_is_box=True` is emitted whenever the edge-selector form is recovered** (because bevel-style output always has `source_is_box=True`), and `source_is_box=False` whenever the point+normal form is recovered.

This conflates the plane spec (edge vs. point+normal) with the source mode (create vs. transform). A `chamfer(ref("b1"), "top+north", 32)` (transform-existing at 45°, §4.2 case b) produces an edge-selector chamfer face, but `source_is_box` should be `False` (it was a transform-existing call). The design's heuristic emits `source_is_box=True`, producing `chamfer((min) (max), "top+north", 32)` on round-trip — **losing the `ref("b1")` reference**.

This matches today's behavior (`bevel_brush` output is recognized by `recognize_bevel` and emitted as `bevel((min) (max), …)` — see `comprehensive_review.md` §4.6 line 366: "Perfect for standalone bevels"; `bevel_brush` round-trip is not listed as tested). So this is not a regression, but it's a **missed opportunity**: the consolidation's stated goal (§3.1 goal 4: "Both modes: create-and-chamfer AND transform-existing") implies that `chamfer(ref("b1"), "edge", 32)` should round-trip as `chamfer(ref("b1"), "edge", 32)`, not collapse to `chamfer((min) (max), "edge", 32)`.

**Fix:** the recognizer cannot distinguish create-and-chamfer from transform-existing on geometric evidence alone (both produce identical 7-face solids). The design should either:
- **(a)** Acknowledge this is a known information loss and document it (matching today's behavior), OR
- **(b)** Add a heuristic: if the chamfer face's material differs from the dominant axis-face material, it's likely a transform-existing chamfer (the source brush had a different material before the chamfer). This is fragile but recovers some cases.

### M3. `_parse_single_value()` is referenced but undefined

**Where:** §6.2 step 2 (line 415).

The proposed kwarg parser calls `val = self._parse_single_value()`, but this method does not exist in the current parser. The current parser's `_parse_helper_args` (parser.py:764–826) handles value parsing inline (Coord, Number, String, IDENT, $var, ref(), bracket-list). The design doesn't specify whether `_parse_single_value` is a new method (extracting the inline logic) or a reference to existing logic.

**Fix:** specify `_parse_single_value` as a new method that parses a single value (Coord / Number / String / $var / ref()) and is shared between `_parse_helper_args` and `_parse_helper_args_with_kwargs`. Or: reuse `_parse_helper_args`'s inline logic by extracting it into `_parse_single_value`.

### M4. `_emit_chamfer` is incomplete for 2 of 4 cases

**Where:** §6.3 (lines 484–501).

The pseudocode shows the `source_is_box + edge` case (create-and-chamfer, today's `bevel` form) in full, but leaves the other three cases as `...`:

```python
    if rec.plane_form == "edge":
        # transform-existing at 45°
        # emit a source box + chamfer(ref, edge, amount)
        ...
    # point+normal form
    ...
```

The transform-existing edge case requires emitting a source `brush "name_src" { box((min) (max)) }` followed by `chamfer(ref("name_src"), "edge", amount) as "name"` — mirroring today's `_emit_clip` (vmf_to_mapdsl.py:3719–3753). The point+normal case requires `chamfer(ref("name_src"), plane=(p) (n), keep="…") as "name"` — but this hits C4 (the kwarg parser can't parse `plane=(p) (n)`).

Without these two cases, the design cannot emit the output of `recognize_clip` (point+normal form) or `bevel_brush` (transform-existing edge form). This blocks Phase C entirely.

**Fix:** complete the `_emit_chamfer` pseudocode for all four cases, and verify each emitted form is parseable by the Phase B parser.

### M5. `_wrap_brush` method doesn't exist in the emitter

**Where:** §6.3 (line 494).

The `_emit_chamfer` pseudocode calls `self._wrap_brush(parts, name, indent, is_detail)`, but this method does not exist in `MapDSLEmitter` (verified via grep — only `_fmt_name`, `_fmt_pt`, `_fmt_float` exist as format helpers). The existing `_emit_bevel` (vmf_to_mapdsl.py:3703–3717) inlines the wrapping:

```python
lines = [f"{indent}brush {self._fmt_name(name)}{'func = detail ' if is_detail else ''}{{"]
lines.append(f"{indent}    {''.join(parts)})")
lines.append(f"{indent}}}")
```

**Fix:** either add a `_wrap_brush` helper method (refactoring the 7 existing `_emit_*` methods to use it — a worthwhile cleanup), or inline the wrapping in `_emit_chamfer`. The design should specify which.

### M6. Phase independence claim is wrong

**Where:** §11 (line 760).

> Phases A, B, C are independently mergeable.

They are not:
- **Phase B depends on Phase A:** `chamfer()` (Phase B) calls `_slice_brush` (Phase A's extraction). If Phase B is merged without Phase A, `chamfer` references a non-existent function.
- **Phase C depends on Phase B:** `recognize_chamfer` (Phase C) emits `chamfer(…)` syntax, which requires Phase B's parser changes (kwarg parser + dispatch list entry). If Phase C is merged without Phase B, the emitted `chamfer(…)` calls fail to parse.

Phase A is independently mergeable (pure refactor). Phases B and C must be merged in order (A → B → C). Phase D depends on C.

**Fix:** update §11 to state the actual dependency chain: "Phase A is independently mergeable. Phases B and C must be merged in order (B after A, C after B). Phase D after C."

### M7. Corner-clip AABB recovery pseudocode has a bug and incomplete keep-side logic

**Where:** §9.5 (lines 664–675).

The pseudocode:
```python
elif not pos and not neg:
    coords_i = [float(p[i]) for p in chamfer_face.points]
    if not coords_i:
        return None
    mn[i] = min(coords_i)
    mx[i] = max(coords_i]   # ← syntax error: missing closing paren
```

The `max(coords_i]` has a bracket/paren mismatch. More substantively, when BOTH `+x` and `-x` axis faces are missing (corner clip), recovering `mn[i]`/`mx[i]` from the chamfer face's vertex extent on axis `i` gives the **post-clip** extent, not the **original box** extent. The original box extended past the chamfer face on both sides of axis `i` — but the chamfer face only spans the clipped region.

§5.2.2 (line 297) says:
> If both `-x` and `+x` are missing (corner clip — see §9.5), the original `x_min`/`x_max` come from the clip face's x-extent.

This is incorrect for a corner clip that removes both `+x` and `+y` (not `+x` and `-x`). The corner clip removes two **adjacent** faces (e.g., `+x` and `+y`), not two **opposite** faces (`+x` and `-x`). For adjacent missing faces, the original box extent on the missing axes is NOT recoverable from the chamfer face alone — the chamfer face only spans the corner region, not the full box width.

**Fix:** clarify that corner clip removes two **adjacent** axis faces (e.g., `+x` + `+y`), not two opposite faces. For each missing axis face, recover the bound from the **surviving opposite face** (e.g., if `+x` is missing, `x_max` comes from the chamfer face's x-extent; `x_min` comes from the surviving `-x` face). If both `+x` and `-x` are missing (opposite faces, which would mean the clip plane is parallel to the x-axis — geometrically impossible for a single-plane slice of a box), reject.

### M8. `DeprecationWarning` only on `bevel`, not on `clip_brush` or `bevel_brush`

**Where:** §7.1 (lines 538–553).

The `bevel` wrapper issues a `DeprecationWarning`, but the `clip_brush` and `bevel_brush` wrappers do not:

```python
def clip_brush(brush, point, normal, keep="negative", material=None):
    return chamfer(...)   # no warning

def bevel_brush(brush, edge, amount=16.0, material=None):
    return chamfer(...)   # no warning
```

This is inconsistent. If the goal is to nudge users toward `chamfer`, all three aliases should warn. The design's §7.1 text says "Each wrapper issues a `DeprecationWarning`" but the code doesn't match.

**Fix:** add `warnings.warn(...)` to all three wrappers, or remove it from `bevel` (if the goal is silent backward compat).

---

## 4. Minor Issues (nice-to-fix)

### m1. `bevel_brush` is NOT in `_MULTI_BRUSH_HELPERS` — design's claim is wrong

**Where:** §6.2 step 1 (line 400) and §14 (line 895).

The design says to add `chamfer` to parser.py:672–678 "alongside 'clip', 'bevel_brush'". But `_MULTI_BRUSH_HELPERS` (parser.py:672–678) contains only `clip` — NOT `bevel_brush` or `prism`:

```python
_MULTI_BRUSH_HELPERS = (
    'stairs', 'hollow', 'arch', 'revolve',
    'subtract', 'intersect', 'union', 'hull',
    'array', 'mirror', 'translate', 'rotate', 'scale',
    'clip',
)
```

`bevel_brush` is in the **top-level dispatch list** (parser.py:181–186) but NOT in `_MULTI_BRUSH_HELPERS`. This means `bevel_brush` is callable inside a brush block syntactically, but `parse_helper_call` (parser.py:749–761) catches its `Brush` return and raises `multi_brush_helper_in_brush_context` at runtime. The design's parenthetical "(alongside 'clip', 'bevel_brush')" at 672–678 is factually wrong.

### m2. `_brush_to_halfspaces` does NOT return `(None, None)` for non-convex input

**Where:** §9.10 (line 695).

> `_brush_to_halfspaces` already returns `(None, None)` for non-convex input (the centroid-orientation step at 1008–1009 produces inconsistent signs).

This is incorrect. Looking at brush_helpers.py:966–1011, `_brush_to_halfspaces` returns `(None, None)` only when `halfspaces` is empty or `n_points == 0` (line 1001–1002). For non-convex input, it returns halfspaces with potentially inconsistent orientations (the centroid-orientation step at 1007–1009 flips halfspaces whose sign disagrees with the centroid, but for non-convex input the centroid may be outside some faces, producing wrong orientations). The inconsistency manifests later when `HalfspaceIntersection` or `ConvexHull` fails or produces wrong results — not as a `(None, None)` return.

**Fix:** §9.10 should say "the orientation step at 1007–1009 may produce inconsistent halfspaces for non-convex input, causing `HalfspaceIntersection` to fail downstream" rather than claiming `_brush_to_halfspaces` detects non-convexity.

### m3. Corner-check tolerance for "chamfer face passes through box corner" is unspecified

**Where:** §5.2.1 (line 279).

> This is checked by verifying that 2 of the chamfer face's 4 vertices coincide (within tolerance) with one of the 8 box AABB corners.

The tolerance is not specified. For `bevel()` direct construction (brush_helpers.py:1707–1882), the un-shifted vertices are exactly at the corner (no float error). For `bevel_brush()` (ConvexHull pipeline, lines 2078–2103), the vertices have float noise from `HalfspaceIntersection`. A tolerance of 0.01–0.1 HU is reasonable, but the design should specify it. Too tight → rejects valid bevel_brush outputs; too loose → accepts clips that happen to pass near a corner.

### m4. Stats dict migration is underspecified

**Where:** §14 (line 907).

> replace `'bevel'`/`'clip'` keys with `'chamfer'` (keep old keys as aliases summing into chamfer)

The stats dict (vmf_to_mapdsl.py:3469–3478) has keys `'bevel'`, `'clip'`, `'subtract_bevel'`, `'subtract_clip'`. The design says to replace these with `'chamfer'` / `'subtract_chamfer'` but keep old keys as aliases. This requires:
1. Updating `emit_solid` to increment `'chamfer'` instead of `'bevel'`/`'clip'`.
2. Updating `_classify_gap_cutters` callers to increment `'subtract_chamfer'`.
3. Updating any tooling that reads the stats dict (test runners, the eval gauntlet runner per worklog line 1229) to handle the new keys.

The design doesn't identify which tooling reads these keys. The eval gauntlet runner (`run_eval_gauntlet.py`) checks `expect_helpers` in test metadata (worklog line 1234) — if tests expect `bevel`/`clip` in the stats, they'd break. **38 existing test files** in `mapdsl_tests/rev/` match `bevel*` or `clip*` patterns; their golden outputs would change to `chamfer(...)` syntax.

### m5. `--legacy-emit` doesn't preserve original semantics for all cases

**Where:** §7.2 (line 563).

`--legacy-emit` emits old syntax (`bevel(...)` / `clip(...)` / `bevel_brush(...)`). But per M2, a `bevel_brush` output is recognized as edge-selector form and emitted as `bevel((min) (max), …)` (create-and-chamfer) — losing the `ref("src")`. `--legacy-emit` would emit `bevel(...)` instead of `chamfer(...)`, but it would still be the **wrong** `bevel(...)` form (create-and-chamfer instead of transform-existing). So `--legacy-emit` doesn't truly preserve the original syntax for `bevel_brush` round-trips.

### m6. Displacement faces not considered

The design doesn't mention what happens when `chamfer(...)` is applied to a brush with a displacement face. Today's `clip_brush`/`bevel_brush` don't preserve displacement data (the ConvexHull pipeline discards `Side.dispinfo`). `recognize_displacement` (vmf_to_mapdsl.py:413) runs first in the dispatch, so a chamfered brush with a displacement face would be recognized as a displacement (not a chamfer). The design should note that `chamfer(ref("src"), …)` on a displacement-capped brush drops the displacement — matching today's behavior but worth documenting.

### m7. Entity brushes not considered

The design doesn't discuss how `chamfer(ref("src"), …)` interacts with entity brushes. Today's `clip`/`bevel_brush` can take refs to entity brushes (entity brushes are registered in `_brush_registry` per parser.py:176–177). The emit path for entity-brush chamfers isn't specified — `_emit_chamfer` is in `emit_solid`, but entity brushes go through `emit_entity` (vmf_to_mapdsl.py:3988+). If a chamfer transform is applied to an entity brush, the result needs to be emitted inside the entity block. The design should confirm this works (or document the limitation).

### m8. VMF round-trip with mixed old/new syntax not addressed

If a map uses both `bevel(...)` (old syntax) and `chamfer(...)` (new syntax), the parser handles both (via the HELPERS table aliases). But on reverse conversion, the emitter would output `chamfer(...)` for both (per §7.2 default). This means a map authored with mixed syntax round-trips to all-`chamfer` syntax. This is intentional per §7.2, but the design should note that **mixed-syntax maps lose the `bevel`/`clip` distinction on round-trip** — users who carefully chose `bevel` vs. `clip` for readability will see all `chamfer` after one round-trip.

---

## 5. Technical Corrections

### TC1. `bevel_brush` is NOT at parser.py:672–678

**Where:** §6.2 step 1 (line 400), §14 (line 895).

The design says "alongside 'clip', 'bevel_brush'" at parser.py:672–678. But `_MULTI_BRUSH_HELPERS` (parser.py:672–678) contains: `stairs, hollow, arch, revolve, subtract, intersect, union, hull, array, mirror, translate, rotate, scale, clip`. **`bevel_brush` is NOT in this list.** Only `clip` is. `bevel_brush` is in the top-level dispatch list at parser.py:181–186.

### TC2. `_brush_to_halfspaces` non-convex claim is wrong

**Where:** §9.10 (line 695). See Minor Issue m2 above.

### TC3. §9.5 pseudocode syntax error

**Where:** §9.5 (line 672).

`mx[i] = max(coords_i]` — missing closing parenthesis. Should be `mx[i] = max(coords_i)`.

### TC4. §5.1 vs §10.6 angle convention contradiction

**Where:** §5.1 (line 225) vs §10.6 (line 725). See Major Issue M1 above.

### TC5. §14 claims parser.py:401 is the "reserved keywords list"

**Where:** §14 (line 894).

> | `parser.py:401` | reserved keywords list | add `'chamfer'` |

parser.py:401 is inside `_skip_to_top_level_boundary`'s `TOP_LEVEL_KEYWORDS` set (line 396–405), used for error-recovery skipping. It's not a "reserved keywords list" in the traditional sense (it doesn't prevent `chamfer` from being used as a variable name or brush name). Adding `chamfer` here is correct (so error recovery can skip past a failed `chamfer(...)` call), but the label "reserved keywords list" is misleading.

### TC6. §2.1 table says `bevel` returns "7 logical faces" but `clip` returns "7+"

**Where:** §2.1 table (line 41).

The table says `bevel` returns `list[Side]` (7 logical faces) and `clip` returns `Brush`. This is correct. But the table's "Angle" column says `bevel` is "exactly 45°" while `clip` is "arbitrary". This is correct for the forward helpers. However, the table omits `bevel_brush`'s return type — it says `Brush` (line 42) but doesn't note that `bevel_brush` also produces 7 logical faces (same as `bevel`). Minor, but the table should be consistent.

### TC7. §8 line-count claim for parser.py is underestimated

**Where:** §8 (line 610).

> `parser.py` | ~+40 / -2 | add `chamfer` to dispatch lists; new kwarg parser; pass kwargs to helper

Per C5, passing kwargs to every helper requires either wrapping 20+ helpers or dispatching `chamfer` through a dedicated path. The "+40 lines" estimate covers only the kwarg parser (~20 lines) + dispatch list entries (~3 lines) + consume list (~1 line). It doesn't cover the helper-wrapping or dedicated-dispatch-path code (~30–50 lines). Realistic estimate: ~+70–90 lines.

---

## 6. Alternative Suggestions

### A1. Dual-mode `chamfer` (like `prism`) — recommended fix for C2/C3

Make `chamfer` dual-mode like today's `prism`:
- Add `chamfer` to the top-level dispatch list (parser.py:181–186) — allows top-level `chamfer(ref("src"), …) as "name"`.
- Do NOT add `chamfer` to `_MULTI_BRUSH_HELPERS` (parser.py:672–678) — allows `chamfer((min) (max), …)` inside brush blocks.
- `chamfer` returns `list[Side]` when `source` is `(min, max)` (create-and-chamfer, dispatched via `parse_helper_call`) and `Brush` when `source` is a `Brush` ref (transform-existing, dispatched via `parse_multi_brush_helper`).

This mirrors exactly how `prism` works today (prism is in the top-level dispatch list but not in `_MULTI_BRUSH_HELPERS`; `parse_multi_brush_helper` wraps its `list[Side]` return into a `Brush` via parser.py:1036–1037). The dual return type is unusual but already precedented.

### A2. Dedicated `parse_chamfer_call` — recommended fix for C5

Instead of modifying `_parse_helper_args` (shared by all helpers), add a dedicated `parse_chamfer_call` method that handles `chamfer`'s specific syntax (positional + kwargs). Dispatch `chamfer` to this method from both `parse_helper_call` (brush-block path) and `parse_multi_brush_helper` (top-level path). This:
- Avoids touching the shared `_parse_helper_args` (no risk to other helpers).
- Avoids the `fn(*args, **kwargs)` TypeError issue (C5).
- Localizes the kwarg parser to `chamfer` only.

### A3. Drop `plane=` kwarg, use positional shorthand only — recommended fix for C4

The design's §4.3 already defines a positional shorthand for point+normal: `chamfer(ref("b1"), (p), (n), keep="negative")` (line 170). This avoids the multi-value kwarg issue entirely. The `plane=` kwarg form (`plane=(p) (n)`) is syntactic sugar that introduces parsing complexity for marginal ergonomic gain.

**Recommendation:** drop the `plane=` kwarg. Use:
- Edge form: `chamfer(ref("b1"), "top+north", 32)` (positional)
- Plane form: `chamfer(ref("b1"), (p), (n), "negative")` (positional, matching today's `clip`)
- Angle form: `chamfer(ref("b1"), "top+north", 32, angle=30)` (single kwarg `angle=`, which is a single Number value — no multi-value issue)

The `keep=` kwarg is similarly avoidable: `chamfer(ref("b1"), (p), (n), "negative")` uses positional `keep` (matching today's `clip`). The only kwarg that needs the new parser is `angle=`, which is a single Number — `_parse_single_value` handles that fine.

This reduces the kwarg parser to handling a single `angle=NUMBER` pattern, dramatically simplifying the parser change and eliminating C4 entirely.

### A4. Finding #2 fix — recover amount from cutter AABB, not fragment face

Instead of trying to identify the "chamfer face" on the fragment (which is unreliable per C6), recover the amount from the **cutter AABB** (already computed by `_try_bevel_cutter` at lines 2628–2690) and the chamfer normal:

1. The cutter AABB gives the cutter's box bounds (before chamfering).
2. The chamfer normal gives the chamfer plane orientation.
3. The chamfer plane passes through the point `corner - amount * (n1 + n2)` where `corner` is the chamfered box corner and `n1`, `n2` are the two trimmed face normals.
4. The chamfer plane's `d` value (from the fragment's chamfer face) gives: `d = n · (corner - amount * (n1 + n2))`.
5. Solve for `amount`: `amount = (n · corner - d) / (n · (n1 + n2))`.

This bypasses the vertex-pairing heuristic entirely and uses the plane equation (which is robust to fragment triangulation). The design's §5.2.3 already uses this approach for the standalone recognizer — the cutter path should use the same formula.

### A5. Postpone the `DeprecationWarning` to Phase D — recommend for M8

Phase B adds `chamfer` without deprecating `bevel`/`clip`/`bevel_brush`. Phase D adds the warnings. This is already the design's phasing (§11). But §7.1's alias code shows the warning in the `bevel` wrapper — this should only be added in Phase D, not Phase B. The design should clarify that the Phase B alias wrappers are **silent** (no warning), and the warnings are added in Phase D.

---

## 7. Coverage of Review Criteria

### A. Syntax Design
- **Ergonomics:** the unified `chamfer()` with edge-selector shorthand is more ergonomic than `bevel`+`clip` separately for the 45° case (§4.2 case a, b). For the arbitrary-plane case, `chamfer(ref("b1"), (p), (n), "negative")` is identical to today's `clip(ref("b1"), (p), (n), "negative")` — no ergonomic gain, no loss.
- **All use cases covered:** yes, modulo the kwarg parser issues (C4) and the `_emit_chamfer` incompleteness (M4).
- **kwarg compatibility:** NOT compatible with the current parser without the proposed `_parse_helper_args_with_kwargs` (C4, C5). The positional shorthand forms ARE compatible.
- **Ambiguous cases:** §4.3 disambiguation table is reasonable. The `STRING` literal vs `edge=STRING` distinction is clear (positional vs. keyword). The two-paren-coords `(min) (max)` vs `plane=(p) (n)` is clear in positional form but broken in kwarg form (C4).
- **Backward compatibility:** the alias approach is sound IF the circular dependency (C1) is fixed. Old `.vmdsl` files will compile (the aliases call `chamfer` which delegates to the original logic). But the `DeprecationWarning` (M8) should be consistent.

### B. Implementation Plan
- **Line counts:** `brush_helpers.py +120` is realistic for `chamfer` + `_slice_brush` + 3 wrappers, but only if the original implementations are kept (not replaced by wrappers — see C1). `parser.py +40` is underestimated (TC7). `vmf_to_mapdsl.py +150/-250` is plausible for the recognizer consolidation.
- **Phase independence:** NOT independently mergeable (M6). A → B → C → D.
- **Phase A behavioral changes:** none — `_slice_brush` extraction is a pure refactor of identical pipelines (clip_brush:1905–1966, bevel_brush:2051–2103). Verified: the linprog fallback, material handling, and HalfspaceIntersection calls are identical.
- **Hidden dependencies:** B depends on A's `_slice_brush`; C depends on B's parser changes (M6).

### C. Reverse Converter Impact
- **Finding #2 (bevel amount):** the design's fix is underspecified and likely doesn't fix the bug (C6). Recommend A4.
- **Finding #7 (keep-side):** the §5.2.2 fix (use original box center, not post-clip AABB center) is correct in principle. But the corner-clip case (M7) is buggy.
- **"Chamfer face passes through box corner" heuristic:** sound for bevel/bevel_brush outputs (2 of 4 vertices are exactly at the corner). Tolerance unspecified (m3).
- **5-axis-face case:** handled by §5.2 step 7 (recover AABB from surviving ±axis pair). Correct.
- **Dispatch reorder (prism before chamfer):** safe — prism requires ≥3 non-axis walls (recognize_prism line 1631–1632 equivalent), chamfer requires exactly 1 non-axis face. A prism with 4 axis walls + 1 diagonal would be claimed by chamfer (1 non-axis face) before prism sees it. Reordering prism first fixes this. But the reorder must also handle the case where prism rejects (e.g., profile too small) and chamfer should then try — the design's §6.4 reorder handles this via fall-through.

### D. Edge Cases
- **"Chamfer cuts through to opposite face":** §9.2 handles this (hard error for edge form if `amount > min_dim/2`; no check for plane form, matching today's `clip_brush`).
- **Chamfering a non-box brush:** §9.10 claims `_brush_to_halfspaces` returns `(None, None)` for non-convex input — this is wrong (TC2/m2). In practice, chamfering a wedge or angled_wall would produce inconsistent halfspaces and likely fail downstream (HalfspaceIntersection raises). The design should document this.
- **Multiple chamfers (chamfer + chamfer):** §9.3 says out of scope for v1. The recognizer rejects (`len(non_axis_faces) != 1` → return None). Expressible via nested `chamfer(chamfer(ref("b"), …), …)` calls — but the parser's consume logic (parser.py:986) would consume the inner brush. The design doesn't discuss nested chamfer calls.
- **CSG cutter classification:** §9.4 covers the `_classify_gap_cutters` reorder. The `ChamferCutter` dataclass subsumes `BevelCutter` + `ClipCutter`. But the `_emit_cutter_brush` for `ChamferCutter` is not specified (§14 says "add ChamferCutter branch" but doesn't show the code).

### E. Migration & Compatibility
- **DeprecationWarning:** works via Python's `warnings` module (not a parser feature). The parser doesn't "support warnings" per se — the helper function issues the warning at call time. Consistent warnings across all 3 aliases needed (M8).
- **`--legacy-emit` flag:** realistic — add a `legacy_emit: bool = False` param to `MapDSLEmitter.__init__` and dispatch to `_emit_bevel`/`_emit_clip` (legacy) or `_emit_chamfer` (unified) in `emit_solid`. The old `_emit_*` methods must be retained (not deleted) for this to work. The design doesn't explicitly say to retain them.
- **Mixed old+new syntax:** parser handles both (aliases + `chamfer` in HELPERS). Reverse converter emits all-`chamfer` by default (m8).
- **Test suite impact:** 38 existing `bevel*`/`clip*` test files in `mapdsl_tests/rev/` would have golden-output changes. 3 `subtract_bevel*` tests on XFAIL (worklog line 1235) would need the C6 fix to pass.

### F. Missing Considerations
- **Displacement faces:** not considered (m6). Today's behavior: `clip_brush`/`bevel_brush` drop displacement data. `chamfer` would inherit this.
- **Entity brushes:** not considered (m7). Today's `clip`/`bevel_brush` can take entity-brush refs; `chamfer` should too. Emit path unspecified.
- **CSG subtract cutter chamfered:** §9.4 covers the classifier, but the cutter brush itself being chamfered (a chamfered cutter subtracted from a chamfered parent) is not discussed. This would be a `ChamferCutter` on a chamfered parent — the `_emit_cutter_brush` for `ChamferCutter` needs to emit `chamfer(...)` syntax, which requires the parser to support `chamfer` at top level (already planned).
- **VMF round-trip:** the design's §7.2 says reverse converter emits `chamfer(...)` by default. Round-trip (VMF → MapDSL → VMF) would use `chamfer` instead of `bevel`/`clip`. The forward emitter (emitter.py) processes Brush sides generically — no bevel/clip/chamfer specialization (confirmed: only a comment at line 380–404 mentions bevel/clip). So the VMF output is identical regardless of which helper produced the Brush. Round-trip is geometrically lossless; the only change is the MapDSL source syntax.

---

## 8. Recommended Next Actions for the Design Author

1. **Fix C1 (circular dependency):** explicitly preserve original implementations as `_bevel_direct` / `_clip_brush_impl` / `_bevel_brush_impl`; have `chamfer` delegate to those, not to the public aliases.
2. **Fix C2/C3 (parser dispatch):** adopt A1 (dual-mode `chamfer`, add to 181–186 only, NOT to 672–678). Update §6.2 and §12.
3. **Fix C4 (kwarg parser):** adopt A3 (drop `plane=` and `keep=` kwargs; use positional shorthand + single `angle=NUMBER` kwarg). Update §4.1, §4.2, §12.
4. **Fix C5 (kwargs to helpers):** adopt A2 (dedicated `parse_chamfer_call`). Update §6.2.
5. **Fix C6 (Finding #2):** adopt A4 (recover amount from cutter AABB + plane equation, not vertex pairing). Update §6.3 and §9.4.
6. **Fix M1 (angle convention):** pick one convention (recommend: angle from face 1's normal, 45° = symmetric). Update §5.1, §5.2.3, §10.6 consistently.
7. **Fix M4/M5 (incomplete emitter):** complete `_emit_chamfer` for all 4 cases; add or inline `_wrap_brush`.
8. **Fix M6 (phase deps):** update §11 to state A → B → C → D dependency chain.
9. **Fix M8 (consistent warnings):** add `DeprecationWarning` to all 3 aliases in Phase D.
10. **Re-review** after these revisions before beginning Phase A implementation.
