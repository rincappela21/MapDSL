# Bevel/Clip Consolidation Design v3 — Unified `chamfer()` Transform

**Task ID:** REVISE2-BEVEL-CLIP-CONSOLIDATION
**Status:** DESIGN ONLY (no source changes committed); v3 incorporates review fixes for the 3 blocking issues (N1, N2, N3) found in `bevel_clip_review_v2.md`
**Supersedes:** `design_v2.md` (v2 — which itself superseded `bevel_clip_consolidation_design.md` v1)
**Scope:** Consolidate `bevel()`, `clip_brush()`, and `bevel_brush()` MapDSL helpers into a single `chamfer()` transform.
**Author:** revise2-bevel-clip-consolidation sub-agent

**Prior reviews consulted:**
- `bevel_clip_review.md` (v1 review, 514 lines) — 6 Critical, 8 Major, 8 Minor, 7 Technical Correction findings (all addressed in v2)
- `bevel_clip_review_v2.md` (v2 review, 384 lines) — 3 NEW blocking issues (N1, N2, N3) + 5 minor (N4–N8) + 7 non-blocking (R1–R7). v3 fixes N1, N2, N3 (blocking); N4–N8 and R1–R7 noted but not addressed in this revision (they do not block Phase B/C/D).

**Source verified against** (`/tmp/scatter_impl_src/`):
- `brush_helpers.py` (2,137 lines; `bevel` 1707–1882, `clip_brush` 1885–1966, `bevel_brush` 1969–2103, HELPERS registry 2108–2136, `prism` 1602–1704 as dual-mode precedent)
- `vmf_to_mapdsl.py` (4,987 lines; `recognize_bevel` 1415–1580, `recognize_clip` 1598–1733, `_try_bevel_cutter` 2588–2722, `_try_clip_cutter` 2725–2753, `emit_solid` dispatch 3482–3588, `_emit_bevel` 3703–3717, `_emit_clip` 3719–3753, `_emit_cutter_brush` 3824–3906, `_classify_gap_cutters` 3182–3217)
- `parser.py` (2,843 lines; top-level multi-brush dispatch list **180–186**, error-recovery `TOP_LEVEL_KEYWORDS` set 396–405, brush-block guard list `_MULTI_BRUSH_HELPERS` **672–678**, `parse_helper_call` 721–762, `_parse_helper_args` 764–826, `parse_multi_brush_helper` 948–1046)
- `ast_nodes.py` (462 lines — generic `Brush`/`Side` dataclasses, no per-helper AST nodes)
- `emitter.py` (1,504 lines — generic side-based VMF emission; no bevel/clip specialization)

**Context reviewed:**
- `comprehensive_review.md` §2.1 Point 3 (lines 75–81: merge bevel+clip into single chamfer-face recognizer), Finding #2 (line 24: bevel cutter amount bug), Finding #7 (line 39: clip keep-side flip)
- `worklog.md` EVAL-GAUNTLET-DESIGN (line 1235: "3 bevel-cutter round-trips" on XFAIL list)
- `bevel_clip_review.md` — full review with 6 Critical, 8 Major, 8 Minor, 7 Technical Correction findings

---

## 0. Revision Summary (v1 → v2)

This revision adopts reviewer recommendations A1–A5 wholesale and fixes every Critical/Major/Minor issue raised in `bevel_clip_review.md`. Section-by-section:

| Issue | Section | Fix |
|---|---|---|
| C1 (infinite recursion) | §6.1, §7.1 | Original implementations preserved as private `_bevel_direct`/`_clip_brush_impl`/`_bevel_brush_impl`; `chamfer` calls these, not the public aliases |
| C2 (parser dispatch) | §6.2 | Adopt A1: add `chamfer` to top-level dispatch list (parser.py:181–186) **only**; NOT to `_MULTI_BRUSH_HELPERS` (672–678) |
| C3 (return type) | §6.1, §7.1 | Adopt A1: dual-mode return — `list[Side]` when source is `(min,max)`, `Brush` when source is a `Brush` ref |
| C4 (kwarg parser) | §4.1, §4.2, §6.2 | Adopt A3: drop `plane=` kwarg; use positional shorthand for point+normal form; only `angle=NUMBER` (and optionally `keep=STRING`) kwargs |
| C5 (fn(**kwargs)) | §6.2 | Adopt A2: dedicated `parse_chamfer_call` method; other helpers untouched |
| C6 (Finding #2) | §6.3, §9.4 | Adopt A4: recover `amount` from cutter AABB + plane equation, not vertex pairing |
| M1 (angle convention) | §5.1, §5.2.3, §10.6 | Pick ONE convention: `angle` = chamfer angle from face 1's normal; `amount` = inset on face 1; inset on face 2 = `amount * tan(angle)` |
| M2 (source_is_box) | §6.3, §10.7 | Document as known info loss (matches today's bevel_brush); leave as v1 behavior |
| M3 (_parse_single_value) | §6.2 | Specify as new method extracted from `_parse_helper_args`'s inline logic |
| M4 (_emit_chamfer incomplete) | §6.3 | Complete all 4 cases |
| M5 (_wrap_brush missing) | §6.3 | Inline the wrapping (match `_emit_bevel` style); no refactor of other 7 `_emit_*` methods |
| M6 (phase independence) | §11 | State A → B → C → D dependency chain |
| M7 (corner-clip bug) | §5.2.2, §9.5 | Clarify: corner clip removes 2 adjacent axis faces (e.g. +x + y), recover each from surviving opposite face; reject opposite-pair missing |
| M8 (warning inconsistency) | §7.1, §11 | All 3 aliases silent in Phase B; all 3 issue `DeprecationWarning` in Phase D |
| m1–m8 | various | See per-section notes below |

A new §16 "Review Disposition" at the end maps each review issue to the section that fixes it.

---

## 0.1 Revision Summary (v2 → v3) — fixes the 3 blocking issues from `bevel_clip_review_v2.md`

The v2 review (`bevel_clip_review_v2.md`, 384 lines) confirmed that 4 of the 6 v1 Critical fixes are sound (C1, C2, C4, C5) but found 3 NEW blocking issues introduced or left unfixed by v2. v3 fixes all 3:

| v2-review ID | Severity | Issue | v3 Fix Section | Approach |
|---|---|---|---|---|
| **N1** | CRITICAL (blocks Phase B) | `chamfer(source, plane_spec, …)` signature expects pre-grouped tuples, but `parse_chamfer_call` calls `fn(*resolved_args, **kwargs)` with raw positional args — user-written `chamfer(…)` syntax maps positional args to wrong parameters. | §5.1, §6.1, §7.1 | **Redesign `chamfer(∗args, keep="auto", material=None, angle=None)`** to accept raw positional args (matching what the parser produces) and do form-detection **inside** `chamfer()`. `parse_chamfer_call` is unchanged (already does `fn(∗resolved_args, ∗∗kwargs)`). Alias wrappers simplified to forward positional args directly (no tuple construction). |
| **N2** | CRITICAL (blocks Phase C) | Amount-recovery formula has sign errors in §6.3 main pseudocode (`−amount`) and §13 appendix B (`180` instead of `20`, a 9× error). Root cause: mixing `+n·p` convention (matching `LogicalFace.plane_d` at vmf_to_mapdsl.py:808) with `−n·p` convention (`n·x+d=0`). | §5.2.3, §6.3 main, §6.3 cleaner note, §9.4, §13 appendix B | **Pick ONE convention: `+n·p` (positive dot product)**, matching `LogicalFace.plane_d` (vmf_to_mapdsl.py:808 — `plane_d = n · p1`, line 864–866). All 5 formula locations updated to use `amount = (d_corner_pos − chamfer_face.plane_d) / (|n[i]| + |n[j]|)`. Verified numerically: gives 20.0 for the test case (matches `recognize_bevel` line 1564 exactly). |
| **N3** | MAJOR (blocks create-and-clip + create-and-angled-chamfer in brush blocks) | Dispatch matrix returns `Brush` for create-and-clip (row 4) and create-and-angled-chamfer (row 6). Brush-block path requires `list[Side]`; `parse_brush` silently drops `Brush` returns (no error recorded). | §5.1 docstring, §6.1 dispatch matrix, §6.2 step 2 `parse_brush` | **(a) `chamfer()` returns `list[Side]` for ALL `(min, max)` source cases** (extract `.sides` from the `Brush` returned by `_clip_brush_impl` / `_bevel_brush_impl_angle`). **(b) `parse_brush` explicitly `record_error`s when `chamfer()` returns a `Brush` inside a brush block** (transform-existing-in-brush-block misuse), reusing the existing `multi_brush_helper_in_brush_context` error class (R6). |

**v2-review items NOT addressed in v3 (deferred — none block Phase B/C/D):**
- N4 (MINOR): §4.3 disambiguation table inconsistency with §4.2 examples.
- N5 (MINOR): §4.4 vs §5.1/§6.1 default `keep` value discrepancy.
- N6 (MINOR): `parse_chamfer_call`'s `self.pos -= 2` backup is fragile.
- N7 (MINOR): `ChamferCutter` emit code not specified.
- N8 (MINOR — pre-existing): Finding #7 fix doesn't fully recover original box center for arbitrary-angle clips.
- R1–R7: non-blocking concerns (pure-refactor verification, edge cases, test additions).

These can be cleaned up in a v4 revision if needed; they do not block implementation of Phases A–D.

---

## 1. Executive Summary

`bevel`, `clip_brush`, and `bevel_brush` are three syntactic spellings of the **same geometric operation**: slicing a box with a single plane. `bevel` builds the box then slices one edge at 45° (inlined as direct face construction for speed); `bevel_brush` slices an existing box at 45° via the halfspace machinery; `clip_brush` slices an existing box at an arbitrary angle.

The forward helpers differ only in (a) whether the source box is created in-line or taken from a `ref()`, and (b) how the slice plane is specified (edge selector + amount, vs point + normal + keep).

The reverse converter currently runs `recognize_bevel` before `recognize_clip` so that 45° chamfer faces are claimed by `bevel` first — a fragile ordering that the comprehensive review (§2.1 Point 3) explicitly calls out for replacement by a single "single-chamfer-face" recognizer.

This document proposes:

1. **A unified `chamfer()` helper** that subsumes all three. The plane is specified by either an **edge selector** (recovered to a 45° plane by the helper) or an explicit **point + normal**. The source can be either a freshly-created box (min/max pair) or an existing brush (`ref(...)`). Backward-compatible aliases keep `bevel`/`clip`/`bevel_brush` working with a deprecation warning (in Phase D).
2. **A single `recognize_chamfer` reverse recognizer** that handles both 45° and arbitrary-angle single-plane slices, eliminating the order-dependency and fixing the `_try_bevel_cutter` amount-recovery bug (Finding #2) and the `recognize_clip` keep-side recovery bug (Finding #7).
3. **A migration path** with deprecated aliases that emit the new `chamfer()` form on output, so old `.vmdsl` files continue to compile and round-trip files switch to the new form automatically.

No changes to `ast_nodes.py` are required — `chamfer()` is registered in the `HELPERS` table and dispatched by the existing parser logic, exactly as `clip` and `bevel_brush` are today.

---

## 2. Background — Current State

### 2.1 The three helpers

| Helper | Signature | Creates box? | Plane spec | Angle | Return |
|---|---|---|---|---|---|
| `bevel` | `bevel((min) (max), "edge", amount, "material")` | yes (min/max) | edge selector `"top+north"` etc. + scalar `amount` | exactly 45° | `list[Side]` (7 logical faces) |
| `bevel_brush` | `bevel_brush(ref("src"), "edge", amount, "material")` | no (uses ref) | edge selector + amount | exactly 45° | `Brush` (7 logical faces) |
| `clip` | `clip(ref("src"), (point), (normal), "keep", "material")` | no (uses ref) | explicit point + normal | arbitrary | `Brush` (7+ logical faces) |

**Verified** (v1 table omits bevel_brush's face count; corrected per TC6):
- `bevel` (brush_helpers.py:1708) → `list[Side]` (line 1882).
- `clip_brush` (brush_helpers.py:1886) → `Brush` (line 1966).
- `bevel_brush` (brush_helpers.py:1970) → `Brush` (line 2103).
- All three produce 7 logical faces on the post-transform solid (6 box faces + 1 chamfer face) — `bevel` and `bevel_brush` always at 45°; `clip_brush` at any angle (45°+ cases are excluded from `recognize_clip` per line 1639).

### 2.2 Internal observation that motivates the consolidation

`bevel_brush` (lines 1969–2103) is *literally* `clip_brush` with a 45° plane derived from the edge selector (compare lines 2022–2049 in `bevel_brush` to lines 1902–1903 in `clip_brush` — the only differences are how `normal` and `point` are computed; the `HalfspaceIntersection`+`linprog`+`ConvexHull` block at lines 2051–2103 is **identical** to the block at lines 1905–1966 in `clip_brush`).

`bevel` (lines 1707–1882) avoids the halfspace machinery (it builds the 7 faces directly via `add_quad`), but the geometric result is *identical* to `bevel_brush(box(min, max), edge, amount)` — the direct construction is purely a speed/precision optimization. The reverse converter (`recognize_bevel`) confirms this by recognizing the same 6-axis + 1-chamfer shape regardless of which helper produced it.

### 2.3 Reverse converter dispatch (current)

`MapDSLEmitter.emit_solid` (lines 3539–3575) tries recognizers in this order:

1. `recognize_displacement`
2. `recognize_cylinder`
3. `recognize_wedge`
4. `recognize_angled_wall`
5. **`recognize_bevel`** ← must come before clip
6. **`recognize_clip`** ← rejects 45° because bevel already claimed it (line 1639)
7. `recognize_prism`
8. `recognize_box`
9. raw fallback

The bevel-before-clip ordering exists only because the two recognizers are mutually redundant on 45° faces. `recognize_clip` (lines 1638–1640) explicitly bails out when it sees a 45° face:

```python
if len(nonzero) == 2 and all(abs(abs(v) - 0.70710678) < 0.02 for v in nonzero):
    return None  # it's a bevel, not a clip
```

This is the order-dependency the comprehensive review flagged (§2.1 Point 3).

### 2.4 Known bugs the consolidation should fix

| Bug | Source | Cause |
|---|---|---|
| **Finding #2**: subtract_bevel round-trip fails (wrong amount) | `_try_bevel_cutter` 2706–2718 | picks the chamfer-face vertex **farthest from the cutter boundary** as the "shifted corner"; but on real subtract output the diagonal face spans the full cutter, so the recovered `amount` is the cutter's full width. **(See §6.3 for the actual root cause and the plane-equation fix.)** |
| **Finding #7**: clip keep-side recovery flips when an axis face is missing | `recognize_clip` 1716–1723 | `keep` is decided by checking if the box AABB center is on the negative side of the clip plane; but the AABB is reconstructed from the clip-face vertices when an axis face is missing, so the "center" may not be the original box center. |
| **Order-dependency** (§2.1 Point 3): bevel must be tried before clip | dispatch 3547–3564 | both recognizers accept 45° single-chamfer faces; clip bails out by special-casing 45°. |
| **clip can't represent 2-faces-removed corner clips** | `recognize_clip` 1628 (requires ≥5 axis faces) | a clip plane that removes 2 axis faces (corner clip) produces 4 axis + 1 clip = 5 faces, but the AABB recovery code only handles 0 or 1 missing axis face per axis. |

---

## 3. Design Goals & Constraints

### 3.1 Goals

1. **One helper** for "slice a box with one plane" — call it `chamfer()`.
2. **One recognizer** for "box with one non-axis face" — call it `recognize_chamfer`.
3. **Both syntaxes**: edge selector (ergonomic for 45° chamfers) **and** point+normal (general).
4. **Both modes**: create-and-chamfer (today's `bevel`) **and** transform-existing (today's `clip`/`bevel_brush`).
5. **Backward compatibility**: existing `.vmdsl` files using `bevel`/`clip`/`bevel_brush` continue to compile (aliased).
6. **Round-trip improvement**: fix Finding #2 (bevel cutter amount) and Finding #7 (keep-side flip) as part of the rewrite.
7. **Multi-edge chamfers** (chamfering 2+ edges of one box simultaneously) — out of scope for the *initial* consolidation but the design must not preclude it.

### 3.2 Constraints (non-negotiable)

- **NC1** (was C1). The forward helper must produce output **bit-identical** (modulo float noise) to today's `bevel`/`clip`/`bevel_brush` so existing round-trip tests still pass when the alias path is taken. Concretely: the create-and-45°-chamfer path **must** call today's direct-construction body (`_bevel_direct`), not the halfspace pipeline.
- **NC2** (was C2). The recognizer must accept every solid the current recognizers accept (no regression in coverage).
- **NC3** (was C3). The recognizer must reject everything the current recognizers reject (no new false positives, especially the koth_king/goldrush player-clip triangular brushes already on the FP list).
- **NC4** (was C4). No changes to `ast_nodes.py` (the existing `Brush`/`Side` dataclasses are sufficient — `chamfer()` is dispatched by name from the `HELPERS` table just like `clip` is today).
- **NC5** (was C5). The CSG subtract cutter classifier (`_classify_gap_cutters`, lines 3182–3217) must still produce a single `ChamferCutter` dataclass that the emitter can render either as a chamfer-of-box (the unified form) or as the legacy `bevel(...)`/`clip(ref, ...)` form (for files still targeting the old DSL level).
- **NC6** (new in v2). No changes to any other helper's signature. `box`, `wedge`, `cylinder`, `prism`, `angled_wall`, `arch`, `stairs`, `hollow`, `polyhedron`, `extrude`, `revolve`, `translate`, `mirror`, `array`, `rotate`, `scale`, `subtract`, `intersect`, `union`, `hull` must continue to work with the existing `_parse_helper_args` parser path (no `**kwargs` injection).

> **Note on constraint numbering:** v1 used "C1–C5" for design constraints, conflicting with the review's "C1–C6" for critical issues. v2 renames design constraints to **NC1–NC6** ("Non-negotiable Constraint"). Critical issues from the review retain their C1–C6 labels.

### 3.3 Non-goals

- Changing the `subtract()` syntax or its cutter list mechanism.
- Changing `prism`, `angled_wall`, `wedge`, or any other helper.
- Adding multi-edge chamfers (see §9.3 for the future extension).
- Replacing the halfspace/ConvexHull slicing machinery (it stays; the unified helper calls it).
- Per-face material override on the chamfer face (deferred to v2 per §10.5).

---

## 4. Proposed Unified `chamfer()` Syntax

### 4.1 The grammar (informal, v2)

The v1 grammar proposed `plane=(p) (n)` and `edge=STRING` and `keep=STRING` kwarg forms. Per C4 (kwarg parser cannot parse `plane=(p) (n)`) and the reviewer's A3 recommendation, **v2 drops `plane=` and `edge=` and `keep=` as kwarg forms**. The only kwarg is `angle=NUMBER`, which is a single scalar `_parse_single_value` can handle. Point+normal is positional (matches today's `clip` exactly), and so is keep.

```
chamfer_stmt := "chamfer" "(" chamfer_source "," chamfer_plane
                ["," chamfer_keep] ["," chamfer_material]
                ["," "angle" "=" NUMBER] ")"
                # NOTE: only `angle=NUMBER` is a kwarg; everything else is positional.
                # `keep` and `material` are positional trailing strings.

chamfer_source :=
    "(" coord ")" "(" coord ")"          # min/max → create a new box, then chamfer
  | ref "(" STRING ")"                   # existing brush to slice

chamfer_plane :=
    STRING                                # edge selector shorthand, e.g. "top+north" → 45° chamfer
  | "(" coord ")" "(" coord ")"          # positional point + normal (matches today's clip)

chamfer_keep := "negative" | "positive" | "auto"    # STRING, positional
chamfer_material := STRING
```

**Why this shape (v2 fix for C4):** the v1 `plane=(p) (n)` form requires the parser to consume **two consecutive coord tuples** as a single kwarg value. The existing `_parse_helper_args` consumes one coord per call (parser.py:774–777), and the proposed `_parse_single_value` (§6.2 step 2) would also consume one — silently dropping the second coord. Requiring nested parens `plane=((p) (n))` would work but is awkward and unique to chamfer. The positional form `chamfer(ref("b1"), (p), (n), "negative")` matches today's `clip` exactly and reuses the existing parser path unchanged.

### 4.2 Concrete syntax — six use cases (v2)

| Use case | Today | Unified `chamfer()` (v2) |
|---|---|---|
| (a) Create box, chamfer one edge at 45° | `bevel((0 0 0) (128 128 128), "top+north", 32, "stone")` | `chamfer((0 0 0) (128 128 128), "top+north", 32, "stone")` |
| (b) Existing brush, chamfer at 45° | `bevel_brush(ref("b1"), "top+north", 32)` | `chamfer(ref("b1"), "top+north", 32)` |
| (c) Existing brush, arbitrary plane | `clip(ref("b1"), (64 64 32), (0 0 1), "negative")` | `chamfer(ref("b1"), (64 64 32), (0 0 1), "negative")` |
| (d) Existing brush, 30° chamfer by edge | (not possible — user had to compute point+normal) | `chamfer(ref("b1"), "top+north", 32, angle=30)` |
| (e) Create box then slice with arbitrary plane | (not possible — user had to write `box`+`clip` separately) | `chamfer((0 0 0) (128 128 128), (64 64 32), (0 0 1))` |
| (f) Multi-edge chamfer (future) | (not possible) | `chamfer(ref("b1"), [("top+north", 32), ("bottom+east", 16)])` — *see §9.3, not implemented in v1* |

The shorthand (positional) forms mirror today's syntax exactly so that `bevel((min) (max), "edge", amount, "mat")` and `chamfer((min) (max), "edge", amount, "mat")` are semantically identical. Likewise `clip(ref("b1"), (p), (n), "negative")` and `chamfer(ref("b1"), (p), (n), "negative")` are token-for-token identical apart from the helper name.

### 4.3 Argument disambiguation rules

The parser distinguishes the forms by inspecting the first token after `chamfer(`:

| First arg token | Form | Plane spec |
|---|---|---|
| `(` `(` coord `)` `(` coord `)` `)` (two paren-coords back to back) | create-and-chamfer (min/max) | next arg decides plane |
| `ref` `(` STRING `)` | transform-existing | next arg decides plane |
| `STRING` literal (e.g. `"top+north"`) | positional edge selector | edge selector at 45° (or `angle=` overrides) |
| `(` coord `)` `(` coord `)` (two bare paren-coords, **not** preceded by `(` for min/max wrapping) | positional point+normal | arbitrary plane |

The disambiguation is purely positional and matches today's `clip` vs `bevel` distinction exactly — no new ambiguity introduced.

### 4.4 Keep-side semantics

`keep` decides which side of the plane survives. Three values:

- `"negative"` (default): keep the side the normal points *away* from (i.e. `n·x + d ≤ 0`). Matches today's `clip_brush(..., keep="negative")`.
- `"positive"`: keep the side the normal points *toward* (i.e. `n·x + d ≥ 0`).
- `"auto"`: **new** — let the helper decide. For edge-selector specs, `auto` is unambiguous (the chamfer is always on the side of the edge, away from the box interior, so keep="negative" with the chamfer normal pointing outward). For point+normal specs, `auto` falls back to the current heuristic (box-center side) but emits a deprecation-style comment if the heuristic is uncertain (i.e. the center is within `1e-3 * min_dim` of the plane — the "splits in half" case in §9.1).

For the edge-selector path, `keep` is **always** `"negative"` and supplying `keep="positive"` is a hard error (the chamfer would invert the geometry — see §9.2).

### 4.5 Material semantics

Inherited unchanged from today:

- `chamfer((min) (max), "edge", amount, "mat")` — `mat` applies to all 7 faces (matches `bevel`).
- `chamfer(ref("src"), ...)` — material defaults to the source brush's dominant material (matches `clip_brush`/`bevel_brush`). Explicit material overrides all faces.
- When a future per-face material override system is added (already partially present via `face +x { mat = "..." }` syntax, parser 660–663), the chamfer face can be addressed as `face chamfer { mat = "..." }` (proposed selector — out of scope here but reserved).

### 4.6 Naming

`chamfer` was chosen over `bevel` (the better-known name in 3D modeling) because:

- `bevel` today implies "exactly 45°", and using it for arbitrary angles would silently broaden the meaning.
- `clip` today implies "arbitrary plane", and using it for 45° would be fine but loses the ergonomic edge-selector form.
- `chamfer` is the standard CAD term for "slice an edge with a plane" regardless of angle, and is unclaimed in the current DSL.
- The alternative `slice` was rejected because it suggests CSG subtraction rather than a shape transform.
- The alternative `bevel_box`/`clip_brush` pair was rejected because it preserves the bifurcation we're trying to eliminate.

### 4.7 Angle convention (v2 — fixes M1)

**Convention (single, unambiguous):**

- `angle` = the chamfer angle, in degrees, **measured from face 1's normal** (the first face named in the edge selector, e.g. `"top"` in `"top+north"`).
- `amount` = the perpendicular inset on **face 1** (the distance from face 1's original plane to the chamfer edge along face 1's outward normal).
- Inset on face 2 = `amount * tan(angle)`.
- Default `angle = 45°` → symmetric chamfer (today's `bevel`; both insets equal `amount`).
- `angle < 45°` → the chamfer normal leans toward face 1's normal (i.e. the chamfer face is closer to face 1's plane). Face 1 has the **larger** inset (`amount`); face 2 has the **smaller** inset (`amount * tan(angle) < amount`).
- `angle > 45°` → the chamfer normal leans toward face 2's normal. Face 1 has the **smaller** inset; face 2 has the **larger** inset.
- `angle = 0°` → degenerate (chamfer == face 1, no chamfer at all) — raise `ValueError`.
- `angle = 90°` → degenerate (chamfer == face 2, no chamfer at all) — raise `ValueError`.

**Geometric derivation (for §5.2.3 amount recovery):**

Given face 1 normal `n1 = ±e_i` (axis unit vector with sign) and face 2 normal `n2 = ±e_j` (different axis), the chamfer normal direction in the (i, j) plane is:

```python
# Unnormalized outward chamfer normal:
chamfer_normal_unnorm = n1 * cos(angle) + n2 * sin(angle)
# Equivalently (with perpendicular distances d1 = amount on face 1, d2 = amount*tan(angle) on face 2):
chamfer_normal_unnorm = n1 * d1 + n2 * d2  # = n1 * amount + n2 * amount * tan(angle)
# Normalized:
chamfer_normal = chamfer_normal_unnorm / ||chamfer_normal_unnorm||
```

The chamfer plane passes through the point `corner - d1*n1 - d2*n2` where `corner` is the original box corner at the intersection of the two trimmed faces. For the symmetric 45° case (`d1 = d2 = amount`), this reduces to today's `bevel`/`bevel_brush` computation (lines 1758–1764 in `bevel`, 2042–2045 in `bevel_brush`).

**v1 → v2 change:** v1 §5.1 said angle was "from the bisector"; §10.6 said "from the bisector" with `angle=45` giving the equal-components case — these are mutually contradictory (one implies `angle=0` is symmetric, the other `angle=45`). v2 picks the CAD-standard "distance + angle" convention (angle from face 1's normal, amount = inset on face 1) and updates §5.1, §5.2.3, and §10.6 to be consistent.

---

## 5. Semantics

### 5.1 Forward operation (MapDSL → VMF)

The unified helper computes the slicing plane and then either calls the direct-construction fast path (for create-and-45°-chamfer) or the halfspace pipeline (for everything else). Concretely:

> **N1 fix (v3):** v2's signature `chamfer(source, plane_spec, keep="auto", material=None, angle=None)` expected `source` and `plane_spec` as pre-grouped tuples. But `parse_chamfer_call` calls `fn(*resolved_args, **kwargs)` with the **raw** positional args produced by `_parse_single_value` (`[Coord, Coord, "top+north", 32, "stone"]`) — never constructing the tuples. Calling v2's `chamfer(Coord, Coord, "top+north", 32, "stone")` mapped to `source=Coord`, `plane_spec=Coord`, `keep="top+north"`, `material=32`, `angle="stone"` — completely wrong.
>
> v3 redesigns the signature as **`chamfer(*args, keep="auto", material=None, angle=None)`** — accepts the same raw positional args the parser produces, and does form-detection **inside** `chamfer()` based on `args[0]`'s type (`Coord` → create-and-chamfer, `Brush` → transform-existing) and the plane-spec arg's type (`str` → edge form, `Coord` → point+normal form). The alias wrappers (§7.1) are simplified to forward positional args directly (`chamfer(min, max, edge, amount, material, angle=45)`) — no tuple construction needed. `parse_chamfer_call` is **unchanged** from v2 (it already does `fn(*resolved_args, **kwargs)`).

```python
def chamfer(*args, keep="auto", material=None, angle=None):
    """Unified slice-a-box-with-one-plane helper.

    Subsumes bevel(), clip_brush(), and bevel_brush(). See §6.1 for dispatch.

    Accepts the SAME positional args the parser produces (no tuple grouping
    required by the caller). Form detection is internal, based on args[0]'s
    type and the plane-spec arg's type:

      Case A (create-edge):    chamfer(min, max, edge_str, amount[, "mat"])
      Case B (transform-edge): chamfer(brush, edge_str, amount[, "mat"])
      Case C (transform-pn):   chamfer(brush, point, normal[, "keep"[, "mat"]])
      Case D (create-pn):      chamfer(min, max, point, normal[, "keep"[, "mat"]])

    Detection (verified against parser.py:575–611 _parse_single_value output):
      - args[0] is Coord            → create-and-chamfer (Case A or D).
        plane_spec arg = args[2].   args[1] is the max coord.
      - args[0] is Brush            → transform-existing (Case B or C).
        plane_spec arg = args[1].
      - plane_spec arg is str      → edge form (Cases A, B).
      - plane_spec arg is Coord    → point+normal form (Cases C, D).

    Returns:
        list[Side] when source is a (min, max) pair (create-and-chamfer).
                    **All** create-and-chamfer rows return list[Side] in v3 —
                    the Brush returned by _clip_brush_impl and
                    _bevel_brush_impl_angle is unwrapped via .sides (N3 fix).
        Brush      when source is a Brush (transform-existing only).
                    A Brush return inside a brush block is a user error
                    (transform-existing chamfer should use top-level `as`);
                    parse_brush records a chamfer_brush_return_in_brush_block
                    error and drops the Brush (N3 fix).

    The dual return type matches today's prism() helper (brush_helpers.py:1602),
    which returns list[Side] for convex profiles and list[Brush] for concave
    profiles. parse_multi_brush_helper (parser.py:1033–1046) handles both
    shapes via the list[Side]→Brush wrap.
    """
    from ast_nodes import Coord, Brush

    if not args:
        raise ValueError("chamfer() requires at least a source and a plane spec")

    first = args[0]
    if isinstance(first, Coord):
        # Create-and-chamfer: args[0:2] = (min, max)
        if len(args) < 2 or not isinstance(args[1], Coord):
            raise ValueError(
                "chamfer((min)(max), ...) requires both min and max coords"
            )
        min_coord, max_coord = args[0], args[1]
        rest = args[2:]
        source_is_box = True
    elif isinstance(first, Brush):
        # Transform-existing: args[0] = brush
        brush = first
        rest = args[1:]
        source_is_box = False
    else:
        raise TypeError(
            f"chamfer() source must be a Coord or a Brush, got {type(first).__name__}"
        )

    if not rest:
        raise ValueError(
            "chamfer() requires a plane spec (edge string or (point)(normal))"
        )

    if isinstance(rest[0], str):
        # ── Edge form (Cases A, B) ─────────────────────────────────────────
        edge_str = rest[0]
        amount = (
            rest[1] if len(rest) > 1 and isinstance(rest[1], (int, float)) else 16.0
        )
        # Positional material (optional, after amount).
        material_pos = (
            rest[2] if len(rest) > 2 and isinstance(rest[2], str) else None
        )
        mat = material if material is not None else material_pos
        # Edge form: keep is always "auto" (resolves to "negative" per §4.4).
        # Explicit keep="positive" is a hard error (chamfer would invert
        # geometry — see §9.2).
        if keep == "positive":
            raise ValueError(
                'chamfer() edge form does not accept keep="positive" '
                "(chamfer would invert geometry — see §9.2)"
            )

        if source_is_box:
            # Case A: create-and-edge.
            if angle is None or angle == 45:
                # Fast path: bit-identical to today's bevel() (NC1).
                result = _bevel_direct(
                    min_coord, max_coord, edge_str, amount,
                    mat or "concrete/concretewall001a",
                )
                # _bevel_direct returns list[Side] directly — no unwrap needed.
                return result
            else:
                # Angled create-and-chamfer: build box, then run angled path.
                box_brush = _box_from_min_max(min_coord, max_coord, mat)
                result = _bevel_brush_impl_angle(
                    box_brush, edge_str, amount, angle, mat
                )
                # N3 fix: unwrap Brush.sides → list[Side] for create-and-chamfer.
                return result.sides if isinstance(result, Brush) else result
        else:
            # Case B: transform-and-edge.
            if angle is None or angle == 45:
                return _bevel_brush_impl(brush, edge_str, amount, mat)
            else:
                return _bevel_brush_impl_angle(
                    brush, edge_str, amount, angle, mat
                )

    elif isinstance(rest[0], Coord):
        # ── Point+normal form (Cases C, D) ──────────────────────────────────
        if len(rest) < 2 or not isinstance(rest[1], Coord):
            raise ValueError(
                "chamfer() point+normal form requires both (point) and (normal)"
            )
        point, normal = rest[0], rest[1]
        # Positional keep (optional, defaults to "negative" per §4.4).
        keep_pos = "negative"
        material_pos = None
        if len(rest) > 2 and isinstance(rest[2], str):
            keep_pos = rest[2]
        if len(rest) > 3 and isinstance(rest[3], str):
            material_pos = rest[3]
        # kwarg overrides positional (kwarg default "auto" means "use positional").
        k = keep if keep != "auto" else keep_pos
        mat = material if material is not None else material_pos

        if source_is_box:
            # Case D: create-and-pn.
            box_brush = _box_from_min_max(min_coord, max_coord, mat)
            result = _clip_brush_impl(box_brush, point, normal, k, mat)
            # N3 fix: unwrap Brush.sides → list[Side] for create-and-chamfer.
            return result.sides if isinstance(result, Brush) else result
        else:
            # Case C: transform-and-pn.
            return _clip_brush_impl(brush, point, normal, k, mat)

    else:
        raise TypeError(
            f"chamfer() plane spec must be an edge string or a Coord, "
            f"got {type(rest[0]).__name__}"
        )
```

Where the `_impl` functions are the renamed original bodies (see §6.1 and §7.1):

- `_bevel_direct(min, max, edge, amount, material)` → `list[Side]` — body of today's `bevel` (1707–1882), renamed.
- `_clip_brush_impl(brush, point, normal, keep, material)` → `Brush` — body of today's `clip_brush` (1885–1966), renamed.
- `_bevel_brush_impl(brush, edge, amount, material)` → `Brush` — body of today's `bevel_brush` (1969–2103), renamed.
- `_bevel_brush_impl_angle(brush, edge, amount, angle, material)` → `Brush` — **new**: extends `_bevel_brush_impl` to compute the chamfer normal at a non-45° angle (uses the §4.7 formula). Internally calls the same `HalfspaceIntersection` pipeline as `_clip_brush_impl` (extracted into `_slice_brush` per Phase A).
- `_box_from_min_max(min, max, material)` → `Brush` — thin wrapper around `box(min, max, material)` (line 226) that returns a `Brush(sides=...)`.

> **C1 fix (v2):** v1's `chamfer` delegated to the **public** `bevel`/`clip_brush`/`bevel_brush` aliases, while those aliases called `chamfer` back — infinite recursion. v2 has `chamfer` delegate to the **private** `_impl` functions; the public aliases call `chamfer`. No cycle. v3 preserves this structure (aliases call `chamfer(*positional_args, angle=…)` instead of `chamfer(source=…, plane_spec=…)` per the N1 fix, but the call graph is still `bevel → chamfer → _impl` — no cycle).

> **C3 fix (v2):** v1's docstring claimed `-> Brush` but the dispatch matrix delegated the create-and-45° case to `bevel(...)` which returns `list[Side]`. v2 makes the dual return type explicit and matches the precedent set by `prism()` (brush_helpers.py:1602, which returns `list[Side]` for convex profiles and `list[Brush]` for concave).
>
> **N3 fix (v3):** v2's dispatch matrix returned `Brush` for create-and-clip (row 4) and create-and-angled-chamfer (row 6). Brush-block path requires `list[Side]`; `parse_brush` silently dropped the `Brush` returns (no `record_error` called). v3 changes the chamfer body to **always** `return result.sides if isinstance(result, Brush) else result` for create-and-chamfer rows (Cases A, D, and angled-A), so all `(min, max)` source cases yield `list[Side]`. The transform-existing rows (Cases B, C) still return `Brush`; the §6.2 step 2 `parse_brush` modification now explicitly `record_error`s when a `Brush` is returned inside a brush block (reusing `multi_brush_helper_in_brush_context` per R6).

#### 5.1.1 Precision preservation for the create-and-chamfer 45° case

Today's `bevel` builds the 7 faces directly (1707–1882) to avoid the halfspace/ConvexHull pipeline's float noise. To preserve NC1 (bit-identical output to `bevel`), the unified helper must keep the direct-construction fast path for the specific combination:

- `args[0]` is `Coord` (create-new-box)
- plane-spec arg is `str` (edge selector)
- `angle` = `None` or `45`
- `keep` = `"auto"` or `"negative"`

In that case, the helper calls `_bevel_direct(min, max, edge, amount, material)` directly (the renamed body of today's `bevel`) and returns its `list[Side]` result without wrapping. For every other combination (transform-existing, arbitrary angle, plane spec), it goes through the halfspace pipeline.

### 5.2 Reverse operation (VMF → MapDSL)

`recognize_chamfer` is a strict generalization of today's `recognize_bevel` + `recognize_clip`. Algorithm (full pseudocode in §13 Appendix B):

```
1. Group sides into logical faces (existing _group_sides_into_faces).
2. Reject if len(faces) > 8 (a single chamfer produces at most 7; allow 8 to
   tolerate a triangulation artifact that splits one axis face into two).
3. Partition faces into axis_faces and non_axis_faces.
4. Require len(non_axis_faces) == 1.  (Multiple non-axis faces → prism/angled_wall.)
5. The single non-axis face is the chamfer face. Compute its normal n.
6. Reject wedge diagonals: if len(axis_faces) == 5 AND 0.1 < |n.z| < 0.95 AND
   horizontal_component > 0.1, return None (matches today's recognize_clip 1650–1655).
7. Recover the box AABB from axis_faces (handling 0, 1, or 2 adjacent missing
   axis faces — see §5.2.2 and §9.5; today's recognize_clip logic 1657–1698
   extended per M7 fix).
8. Compute the chamfer plane parameters from the chamfer face:
     chamfer_normal = n
     chamfer_point  = centroid(chamfer_face.points)
     chamfer_d      = n · chamfer_point
9. Decide which spec form to emit:
     a. If n has exactly 1 zero component AND the two nonzero components are
        each ≈ ±0.7071 (tol 0.02) AND the chamfer face passes through a box
        corner (within tolerance — see §5.2.1) → emit edge-selector form.
     b. Otherwise → emit point+normal form.
10. Recover the keep side (see §5.2.2 — fixes Finding #7).
11. Recover the amount (for edge-selector form) — see §5.2.3 (fixes Finding #2
    for the standalone case; the subtract-cutter case is handled separately
    in §6.3 via the plane-equation formula in §9.4).
12. Return ChamferRec(...).
```

#### 5.2.1 Distinguishing "bevel" (45° corner chamfer) from "clip at 45°"

This is the subtle case the consolidated recognizer must get right. Both produce a chamfer face with 2 nonzero components ≈ ±0.7071. The difference:

- A `bevel` chamfer face **passes through a corner of the box AABB** (the two shifted vertices are inside the box, the two un-shifted vertices are at the corner where the two trimmed faces meet).
- A `clip` chamfer face **may or may not pass through a corner** — if the user happened to clip at 45° through a corner, it's geometrically a bevel, and emitting `bevel` is correct.

So the rule is: **emit edge-selector form iff the chamfer face passes through a box corner.** This is checked by verifying that **at least 2 of the chamfer face's 4 vertices coincide (within tolerance) with one of the 8 box AABB corners**.

> **m3 fix (v2):** the tolerance is **0.1 HU** for direct-construction bevel output (vertices are exactly at the corner; 0.1 HU tolerates VBSP rounding) and **0.5 HU** for bevel_brush output (ConvexHull introduces float noise up to ~0.1 HU; 0.5 HU gives margin). The check uses the smaller of the two tolerances first, falling back to the larger if the smaller rejects. Too tight → rejects valid bevel_brush outputs; too loose → accepts clips that happen to pass near a corner.

If the chamfer face is at 45° but **doesn't** pass through a corner (e.g. the user clipped a 64×64×64 box with a 45° plane that slices through the middle), the recognizer emits the point+normal form. This is the correct behavior — the user's input was a `clip`, not a `bevel`, and round-tripping preserves their intent.

#### 5.2.2 Keep-side recovery (fixes Finding #7)

Today's logic (`recognize_clip` 1716–1723):

```python
box_center = midpoint(mn, mx)
keep = "negative" if n·box_center < plane_d else "positive"
```

fails when an axis face is missing because `mn`/`mx` are then reconstructed from the clip-face vertices, which don't span the full original box.

**Fix:** track which axis face is missing. For each missing axis face, the original box extended **past** the clip face on that axis — the original bound is recovered from the **surviving opposite face** (the one perpendicular to the missing one). Specifically:

- If the `-x` face is missing (clipped off), `x_min` is recovered from the clip face's x-extent (the clip face's projection on x). `x_max` comes from the surviving `+x` face. This is **today's behavior** for the 5-axis-face case (recognize_clip 1679–1685).
- If the `+x` face is missing, `x_max` is recovered from the clip face's x-extent; `x_min` comes from the surviving `-x` face.

> **M7 fix (v2):** v1 §5.2.2 said "If both `-x` and `+x` are missing (corner clip — see §9.5), the original `x_min`/`x_max` come from the clip face's x-extent." This is wrong because (a) corner clip removes two **adjacent** axis faces (e.g. `+x` and `+y`), NOT two **opposite** faces on the same axis (`+x` and `-x`); (b) for adjacent missing faces, each axis's missing bound is recovered from the **surviving opposite face** on that axis (e.g. if `+x` is missing, `x_max` from chamfer face; `x_min` from `-x` face) — the chamfer face alone doesn't span the full original box width on the chamfered axis. v2 corrects this: for each axis independently, if one of the pair is missing, recover from the surviving mate; if BOTH mates are missing (opposite faces on same axis, geometrically impossible for a single-plane slice of a box), reject.

The keep-side heuristic then runs on the **original** box center, not the post-clip AABB center. This matches today's `clip_brush` semantics (the helper decides keep based on the original box, before clipping).

When the recovered center lies within `1e-3 * min_dim` of the plane (the "splits in half" case, §9.1), the recognizer:
- emits `keep="negative"` (the default)
- emits a `// WARNING: ambiguous keep side — verify` comment so the user knows to check.

#### 5.2.3 Amount recovery for edge-selector form (fixes Finding #2 for standalone)

Today's `recognize_bevel` (1558–1564) recovers `amount` from the plane equation:

```python
expected_d_no_chamfer = (n[n0_axis] * coord_0 + n[n1_axis] * coord_1)   # = +n · corner
chamfer_d = chamfer.plane_d                                              # = +n · p_shifted
amount = (expected_d_no_chamfer - chamfer_d) / math.sqrt(2.0)
```

This works correctly for standalone bevels (and is why the standalone bevel round-trips perfectly per Finding #2's first bullet). The convention is `+n·p` (positive dot product), matching `LogicalFace.plane_d` at vmf_to_mapdsl.py:808 (`plane_d: float  # n·p = d for any point p on the face`, computed at line 864–866 as `d = n[0]*p1[0] + n[1]*p1[1] + n[2]*p1[2]`).

**The bug in Finding #2 is in `_try_bevel_cutter` (subtract context), where the amount is recovered from a different vertex heuristic.** That bug is in the subtract-cutter path, not the standalone recognizer. **The standalone fix is just to retain the plane-equation formula** and generalize it to non-45° angles using the §4.7 convention:

> **N2 fix (v3):** v2 §5.2.3 originally used the `n·x+d=0` convention (`d_orig = -n·corner`, `chamfer_d = -n·p_shifted`) — algebraically equivalent but visually distinct from the existing `LogicalFace.plane_d = +n·p` convention. v2's §6.3 main pseudocode and §13 appendix B then mixed the two conventions (`chamfer_d = +n·p_shifted` via `plane_d`, but `d_orig = -n·corner` via `-n·corner`), producing sign errors (`−amount` in §6.3 main) and magnitude errors (`180` instead of `20` in §13 appendix B — a 9× error). v3 picks the **`+n·p` (positive dot) convention everywhere**, matching `LogicalFace.plane_d`. The formula is now:

```python
# Sign convention: +n·p (positive dot product), matching LogicalFace.plane_d
# at vmf_to_mapdsl.py:808 and computed at lines 864–866.
# The plane equation is n · x = d (NOT n · x + d = 0).
#
# chamfer face's plane constant (chamfer-shifted corner is on this plane):
#   chamfer_d_pos = chamfer_face.plane_d    = +n · p_shifted
#
# "no chamfer" plane (passes through the box AABB corner at face1∩face2):
#   d_corner_pos  = +n · corner
#     where corner_i = mx[i] if n[i] > 0 else mn[i]
#           corner_j = mx[j] if n[j] > 0 else mn[j]
#           corner_k = arbitrary (n[k] ≈ 0, doesn't affect d_corner_pos)
#
# The chamfer plane is shifted INWARD from the corner by `amount` along -n.
# The shift along -n changes n · x by  -amount * (|n[i]| + |n[j]|)
# (the shift vector is -amount * (n[i]/|n[i]|) * e_i - amount * (n[j]/|n[j]|) * e_j,
#  and n · (that vector) = -amount * (|n[i]| + |n[j]|)).
#
# So:   chamfer_d_pos = d_corner_pos - amount * (|n[i]| + |n[j]|)
# Solving for amount:
amount = (d_corner_pos - chamfer_d_pos) / (abs(n[i]) + abs(n[j]))
# For 45° (|n[i]| = |n[j]| = 1/√2): divisor = √2.
# Reduces to: amount = (n·corner - n·p_shifted) / √2
# This matches today's recognize_bevel formula at line 1562–1564 EXACTLY:
#   expected_d_no_chamfer = n[n0_axis] * coord_0 + n[n1_axis] * coord_1   (= +n·corner)
#   chamfer_d = chamfer.plane_d                                            (= +n·p_shifted)
#   amount = (expected_d_no_chamfer - chamfer_d) / sqrt(2)
```

This is robust because it uses the plane equation, which is invariant to how the chamfer face is triangulated. The chamfer face gives `chamfer_d_pos` directly (via `chamfer_face.plane_d`); the box AABB corner gives `d_corner_pos`; the chamfer normal gives the divisor. **This is the same formula used in §9.4 for the subtract-cutter path (A4 fix for C6).**

#### 5.2.4 Distinguishing chamfer from prism (multi-non-axis-face)

`recognize_chamfer` requires `len(non_axis_faces) == 1`. A prism has ≥ 3 non-axis walls. This is the same check `recognize_clip` already does (1631–1632) and is correct.

The remaining ambiguity is a **prism that happens to have 4 of its walls axis-aligned** (e.g. a pentagonal profile where 4 of the 5 walls are axis-aligned and only 1 is diagonal). The comprehensive review §2.1 Point 5 (lines 80–81) notes the current dispatch (clip before prism) misclassifies such prisms as clips. The recommended fix is to **reorder prism before clip/chamfer**. The consolidated `recognize_chamfer` is tried **after** `recognize_prism` in the new dispatch (see §6.4).

---

## 6. Implementation Plan — File-by-File Changes

### 6.1 `brush_helpers.py`

**Rename existing implementations as private `_impl` functions** (preserves bodies verbatim, only renames; this is the C1 fix):

| Old name (today) | New private name | Return type | Body lines (unchanged) |
|---|---|---|---|
| `bevel` | `_bevel_direct` | `list[Side]` | 1707–1882 |
| `clip_brush` | `_clip_brush_impl` | `Brush` | 1885–1966 |
| `bevel_brush` | `_bevel_brush_impl` | `Brush` | 1969–2103 |

The public `bevel`/`clip_brush`/`bevel_brush` names become thin wrappers that call `chamfer(...)` (see §7.1). The `_impl` names are internal (underscore-prefixed); they are NOT registered in `HELPERS`.

**New functions:**

```python
def chamfer(*args, keep="auto", material=None, angle=None):
    """Unified slice-a-box-with-one-plane helper.

    Args (positional — N1 fix: no pre-grouped tuples, raw args from the parser):
        args[0]:    Coord → create-and-chamfer (Case A or D); args[1] is the max coord.
                    Brush → transform-existing (Case B or C).
        plane-spec arg (args[2] for create, args[1] for transform):
                    str → edge form ("top+north") at 45° (or angle≠None).
                    Coord → point+normal form; the next arg is the normal Coord.
        Optional trailing args (positional):
                    For edge form:    amount (float), material (str).
                    For point+normal: keep (str, default "negative"), material (str).

    Kwargs (only these; everything else is positional — N1 fix keeps the parser simple):
        keep:       "negative" | "positive" | "auto" (default; "auto" means use positional)
        material:   optional material override (default None; None means use positional)
        angle:      optional chamfer angle in degrees (default 45, ignored
                    for point+normal form). See §4.7 for convention.

    Returns (N3 fix: all create-and-chamfer rows return list[Side]):
        list[Side] when source is a (min, max) Coord pair (create-and-chamfer).
                    The Brush returned by _clip_brush_impl / _bevel_brush_impl_angle
                    is unwrapped via .sides inside chamfer().
        Brush      when source is a Brush (transform-existing only).

    Dispatch (the body of chamfer() is the pseudocode in §5.1):
        - create-and-45°-chamfer:  delegates to _bevel_direct() for bit-exact output (NC1).
        - transform-existing-45°:  delegates to _bevel_brush_impl().
        - arbitrary plane:         delegates to _clip_brush_impl().
        - arbitrary angle:         new path (_bevel_brush_impl_angle) — computes angled normal,
                                    then calls _slice_brush (extracted in Phase A).
    """
```

The dispatch matrix (v3 — fixes C1 by delegating to `_impl`, not to public aliases; fixes N1 by accepting raw positional args; fixes N3 by returning `list[Side]` for ALL `(min, max)` source rows):

| `args[0]` | plane-spec arg | `angle` | Case | Delegates to | `_impl` return | **`chamfer()` return** |
|---|---|---|---|---|---|---|
| `Coord` (min) | `str` (edge) | `None` or `45` | A | `_bevel_direct(min, max, edge, amount, material)` | `list[Side]` | **`list[Side]`** (pass-through) |
| `Brush` | `str` (edge) | `None` or `45` | B | `_bevel_brush_impl(brush, edge, amount, material)` | `Brush` | `Brush` |
| `Brush` | `Coord` (point) | (ignored) | C | `_clip_brush_impl(brush, point, normal, keep, material)` | `Brush` | `Brush` |
| `Coord` (min) | `Coord` (point) | (ignored) | D | `_clip_brush_impl(box(min,max), point, normal, keep, material)` | `Brush` | **`list[Side]`** (`.sides` unwrap — N3 fix) |
| `Brush` | `str` (edge) | `θ ≠ 45` | B' | **new**: `_bevel_brush_impl_angle(brush, edge, amount, angle, material)` | `Brush` | `Brush` |
| `Coord` (min) | `str` (edge) | `θ ≠ 45` | A' | **new**: build box, then `_bevel_brush_impl_angle(...)` | `Brush` | **`list[Side]`** (`.sides` unwrap — N3 fix) |

> **C3 fix (v2):** the dispatch matrix now lists the **return type per row** explicitly. v1 claimed `-> Brush` but the first row returned `list[Side]`. v2 makes the dual return type first-class (matching `prism` precedent).
>
> **N1 fix (v3):** v2's matrix grouped args into `source` and `plane_spec` tuples; v3 shows the raw positional args (`args[0]` and the plane-spec arg) that the parser produces. Form-detection happens inside `chamfer()` based on `isinstance(args[0], Coord)` vs `isinstance(args[0], Brush)`, and `isinstance(plane_spec_arg, str)` vs `isinstance(plane_spec_arg, Coord)`.
>
> **N3 fix (v3):** rows D and A' (create-and-clip, create-and-angled-chamfer) **now return `list[Side]`**, not `Brush`. The `Brush` returned by `_clip_brush_impl` / `_bevel_brush_impl_angle` is unwrapped via `.sides` inside `chamfer()` (see §5.1 pseudocode). This makes all `(min, max)` source rows uniform — the brush-block path (`parse_brush` extending `brush.sides`) works for all create-and-chamfer cases. Transform-existing rows (B, C, B') still return `Brush`; if such a call appears inside a brush block, `parse_brush` records `multi_brush_helper_in_brush_context` and drops the Brush (see §6.2 step 2).

The `_slice_brush` helper is the extracted common pipeline (HalfspaceIntersection + ConvexHull) currently inlined in `clip_brush` (1941–1966) and `bevel_brush` (2078–2103). Extracting it is a pure refactor with no behavior change (Phase A).

**HELPERS registry** (line 2108–2136): add `chamfer` entry; the existing `bevel`/`clip`/`bevel_brush` entries continue to point to the public wrapper functions (which now delegate to `chamfer`).

```python
HELPERS = {
    ...
    "bevel":       bevel,        # public alias → chamfer() (silent in Phase B, warns in Phase D)
    "clip":        clip_brush,   # public alias → chamfer() (silent in Phase B, warns in Phase D)
    "bevel_brush": bevel_brush,  # public alias → chamfer() (silent in Phase B, warns in Phase D)
    "chamfer":     chamfer,      # unified form
    ...
}
```

### 6.2 `parser.py`

Three changes (v2 — fixes C2, C4, C5, M3):

#### Step 1 — Add `chamfer` to the **top-level dispatch list only** (C2/C3 fix, reviewer A1)

**Edit parser.py:181–186** to add `'chamfer'`:

```python
                if (t.type == TokenType.IDENT
                        and t.value in ('stairs', 'hollow', 'arch', 'revolve',
                                         'subtract', 'intersect', 'union', 'hull',
                                         'array',
                                         'mirror', 'translate', 'rotate', 'scale',
                                         'clip', 'prism', 'bevel_brush',
                                         'chamfer')                       # ← NEW
                        and self.peek(1).type == TokenType.LPAREN):
```

**Also edit parser.py:401** (the `TOP_LEVEL_KEYWORDS` set used for error-recovery skipping) to add `'chamfer'`:

```python
            'skybox', 'let', 'stairs', 'hollow', 'arch', 'revolve', 'clip', 'prism', 'bevel_brush',
            'chamfer',                                                       # ← NEW
            'subtract', 'intersect', 'union', 'hull', 'array', 'mirror', 'translate', 'rotate', 'scale',
```

> **TC5 clarification (v2):** `TOP_LEVEL_KEYWORDS` (parser.py:396–405) is **not** a "reserved keywords list" in the language-design sense — it's used by `_skip_to_top_level_boundary` for error recovery, so the parser knows to stop skipping when it sees a likely top-level statement. Adding `'chamfer'` here is correct (so a malformed `chamfer(...)` doesn't cause the recovery to skip past a valid next `chamfer(...)` statement), but the label "reserved keywords" in v1 was misleading.

> **DO NOT edit parser.py:672–678** (`_MULTI_BRUSH_HELPERS`). Adding `chamfer` here would make `chamfer((min)(max), "edge", amount)` inside a brush block raise `multi_brush_in_brush_block` (parser.py:686–690), breaking the §12 example (the consolidation's primary use case).

> **m1 fix (v2):** v1 §6.2 step 1 said to add `chamfer` "alongside 'clip', 'bevel_brush'" at parser.py:672–678. This was factually wrong on two counts: (a) `bevel_brush` is **not** in `_MULTI_BRUSH_HELPERS` (672–678) — only `clip` is; (b) `bevel_brush` is in the top-level dispatch list (181–186), not the brush-block guard list. v2 corrects the parenthetical: chamfer is added to the top-level list (181–186) "alongside `'clip'`, `'prism'`, and `'bevel_brush'`" — all of which are dual-mode (callable at top-level via `parse_multi_brush_helper`, and inside brush blocks via `parse_helper_call`).

#### Step 2 — New `_parse_single_value` method (M3 fix) and dedicated `parse_chamfer_call` (C5 fix, reviewer A2)

**Extract** the value-parsing logic from `_parse_helper_args` (parser.py:764–826) into a new method `_parse_single_value`. This method handles ONE argument value (Coord, Number, String, IDENT, $var, ref()):

```python
def _parse_single_value(self):
    """Parse a single helper-argument value.

    Extracted from _parse_helper_args (764–826) so it can be shared with
    parse_chamfer_call's kwarg-value parser. Handles:
        - Coord (in parens, possibly with $var arithmetic)
        - Number (float)
        - String
        - list-of-coords [(c1), (c2), ...] or brush ref list [ref("n1"), ...]
        - IDENT (bare, $var, or 'ref("name")')

    Returns the parsed value (Coord, float, str, _BrushRef, or list).
    Consumes exactly ONE argument value. Does NOT consume a trailing comma.
    """
    t = self.peek()
    if t.type == TokenType.LPAREN:
        return self._parse_coord_with_arith()
    if t.type == TokenType.NUMBER:
        return float(self.advance().value)
    if t.type == TokenType.STRING:
        return self.advance().value
    if t.type == TokenType.LBRACKET:
        if self.peek(1).type == TokenType.IDENT and self.peek(1).value == 'ref':
            return self._parse_brush_ref_list()
        else:
            return self._parse_coord_list()
    if t.type == TokenType.IDENT:
        val = t.value
        if val.startswith('$'):
            self.advance()
            var_val = self._resolve_var_ref(val)
            if var_val is None:
                self.record_error(
                    class_name="undefined_variable",
                    message=f"variable {val!r} is not defined",
                )
                result = val
            elif isinstance(var_val, (int, float)):
                result = float(var_val)
            else:
                result = var_val
            return self._try_arith(result)
        elif val == 'ref':
            self.advance()
            self.expect(TokenType.LPAREN)
            ref_name = self.expect(TokenType.STRING).value
            self.expect(TokenType.RPAREN)
            return _BrushRef(ref_name)
        else:
            self.advance()
            return val
    # Unknown token — caller handles (skip or error)
    return None
```

`_parse_helper_args` is refactored to call `_parse_single_value` for each value (preserving the comma-handling logic). This is a pure refactor — same behavior, just deduplicated.

**Then add** a dedicated `parse_chamfer_call` method that handles `chamfer`'s specific syntax (positional + the single `angle=NUMBER` kwarg):

```python
def parse_chamfer_call(self) -> 'list[Side] | Brush':
    """Parse a chamfer(...) call with positional args + optional angle= kwarg.

    Dispatched from both parse_helper_call (brush-block path) and
    parse_multi_brush_helper (top-level path). Returns whatever chamfer()
    returns (list[Side] for create-and-chamfer, Brush for transform-existing).
    """
    import brush_helpers
    helper_name = self.expect(TokenType.IDENT).value   # 'chamfer'
    self.expect(TokenType.LPAREN)

    args = []
    kwargs = {}
    while self.peek().type not in (TokenType.RPAREN, TokenType.EOF):
        # Detect "IDENT = NUMBER" → kwarg (only `angle` is supported as kwarg).
        if (self.peek().type == TokenType.IDENT
                and self.peek(1).type == TokenType.EQUALS):
            key = self.advance().value
            self.advance()  # consume '='
            val = self._parse_single_value()
            if key not in ('angle', 'keep'):
                self.record_error(
                    class_name="unknown_chamfer_kwarg",
                    message=f"chamfer() does not accept kwarg {key!r} "
                            "(supported: angle, keep)",
                )
                # Continue parsing — drop the bad kwarg.
            else:
                kwargs[key] = val
        else:
            v = self._parse_single_value()
            if v is not None:
                args.append(v)
        if self.peek().type == TokenType.COMMA:
            self.advance()
        else:
            break
    self.expect(TokenType.RPAREN)

    # Resolve refs in args
    resolved_args = [self._resolve_ref(a) for a in args]

    fn = brush_helpers.HELPERS['chamfer']
    result = fn(*resolved_args, **kwargs)   # chamfer accepts **kwargs explicitly

    # Match parse_helper_call's return-type handling (749–762)
    if isinstance(result, list) and result and isinstance(result[0], Brush):
        self.record_error(
            class_name="multi_brush_helper_in_brush_context",
            message="chamfer() returned multiple brushes — use at top level",
        )
        return []
    return result
```

**Dispatch wiring (parser.py:705–708 and 948):**

In `parse_brush`'s helper-call branch (parser.py:705–708), add a check for `chamfer` BEFORE the generic `parse_helper_call`. **N3 fix (v3):** the previous v2 code had an inline comment saying "record_error and skip" but did **not** actually call `record_error` — a `Brush` return (transform-existing chamfer inside a brush block) was silently dropped. v3 adds the explicit `record_error` branch (reusing the existing `multi_brush_helper_in_brush_context` class per R6) so the user gets a diagnostic:

```python
            # Brush helper call: box(...), cube(...), wedge(...), etc.
            if t.type == TokenType.IDENT and self.peek(1).type == TokenType.LPAREN:
                if t.value == 'chamfer':
                    helper_sides = self.parse_chamfer_call()
                else:
                    helper_sides = self.parse_helper_call()
                if isinstance(helper_sides, list):
                    brush.sides.extend(helper_sides)
                elif isinstance(helper_sides, Brush):
                    # N3 fix (v3): chamfer() returned a Brush (transform-existing
                    # path inside a brush block — e.g. `brush "c" { chamfer(ref("b"), ...) }`).
                    # This is a misuse: transform-existing chamfer should be at top
                    # level with `as <name>`. Reuse the existing error class
                    # (R6 — same as parse_helper_call 749–762 for list[Brush]).
                    self.record_error(
                        class_name="multi_brush_helper_in_brush_context",
                        message=(
                            "chamfer() with a brush source returns a Brush — "
                            "use it at top level with `as <name>`, not inside a "
                            "brush block"
                        ),
                    )
                    # Skip — do NOT extend brush.sides (the Brush is dropped).
                # (Note: list[Brush] case is already handled inside parse_chamfer_call
                #  via the same error class — see lines 833–838 above.)
                continue
```

In `parse_multi_brush_helper` (parser.py:948+), add a similar check at the start:

```python
    def parse_multi_brush_helper(self) -> list[Brush]:
        import brush_helpers
        helper_name = self.expect(TokenType.IDENT).value
        self.expect(TokenType.LPAREN)

        if helper_name == 'chamfer':
            # Use the dedicated chamfer parser (handles angle= kwarg).
            # parse_chamfer_call expects to consume the IDENT+LPAREN itself,
            # so back up two tokens:
            self.pos -= 2
            result = self.parse_chamfer_call()
            # Wrap into list[Brush] per the existing logic at 1033–1046.
            if isinstance(result, list) and result and isinstance(result[0], Side):
                return [Brush(sides=result)]
            elif isinstance(result, Brush):
                return [result]
            elif isinstance(result, list) and not result:
                return []
            else:
                return [result] if result is not None else []
        # ... existing _parse_helper_args path for all other helpers
```

> **C5 fix (v2):** v1 §6.2 step 3 proposed `fn(*args, **kwargs)` for every helper. This breaks `box`, `cube`, `wedge`, etc. — none accept `**kwargs` (raising `TypeError`). v2 routes ONLY `chamfer` through `parse_chamfer_call`; all other helpers continue to use `_parse_helper_args` + `fn(*resolved_args)` unchanged. **Zero impact on other helpers.** This satisfies NC6.

> **C4 fix (v2):** v1's `_parse_helper_args_with_kwargs` used `_parse_single_value` for each kwarg value, but `plane=(p) (n)` has two consecutive coords — the second would be silently dropped. v2 drops the `plane=` kwarg entirely (per reviewer A3); the only kwargs are `angle=NUMBER` and `keep=STRING`, both single-value, both handled correctly by `_parse_single_value`. The point+normal form is positional (`chamfer(ref, (p), (n), "negative")`), reusing the existing `_parse_helper_args` path.

#### Step 3 — Add `chamfer` to the transform consume list (parser.py:986)

In `parse_multi_brush_helper`, the existing consume logic at line 986 already includes `'clip'` and `'bevel_brush'`. Add `'chamfer'`:

```python
        if helper_name in ('subtract', 'intersect', 'hull', 'union',
                            'mirror', 'translate', 'rotate', 'scale', 'clip', 'bevel_brush',
                            'chamfer'):   # ← NEW
```

This ensures `chamfer(ref("src"), ...)` marks `src` as consumed (matching `bevel_brush`/`clip` behavior).

### 6.3 `vmf_to_mapdsl.py` — recognizers and cutters

**Replace** `recognize_bevel` and `recognize_clip` with a single `recognize_chamfer` per §5.2. The dataclass:

```python
@dataclass
class ChamferRec:
    """Result of successful chamfer recognition (subsumes BevelRec + ClipRec)."""
    min: tuple
    max: tuple
    source_is_box: bool          # True = create-and-chamfer; False = transform-existing
    plane_form: str              # "edge" or "point_normal"
    # edge-selector form:
    edge: Optional[str] = None   # "top+north"
    amount: Optional[float] = None
    angle: Optional[float] = 45.0  # degrees, defaults to 45 for edge form
    # point+normal form:
    point: Optional[tuple] = None
    normal: Optional[tuple] = None
    keep: str = "negative"
    material: str = ""
```

`source_is_box` recovery (v2 — fixes M2, documented as known info loss):

> The recognizer cannot distinguish create-and-chamfer from transform-existing on geometric evidence alone — both produce identical 7-face solids. v2 adopts the v1 behavior (option a in M2): **`source_is_box=True` is emitted whenever the edge-selector form is recovered** (because bevel-style output always has source_is_box=True today), and `source_is_box=False` whenever the point+normal form is recovered (because clip-style input is the more general case).

This matches today's `recognize_bevel`→`bevel` vs `recognize_clip`→`box+clip` distinction. The information loss is: a `chamfer(ref("b1"), "top+north", 32)` (transform-existing at 45°) round-trips as `chamfer((min) (max), "top+north", 32)` (create-and-chamfer) — losing the `ref("b1")`. This matches today's `bevel_brush` behavior (which the comprehensive review §4.6 notes is "Perfect for standalone bevels"; `bevel_brush` round-trip is not listed as tested). The consolidation's stated goal (§3.1 goal 4: "Both modes: create-and-chamfer AND transform-existing") refers to **forward** semantics (the unified helper supports both modes); it does NOT promise round-trip preservation of the source mode. **This is acknowledged as a known limitation, not a regression.**

> **Future extension (out of v1 scope):** if the chamfer face's material differs from the dominant axis-face material, it MAY indicate a transform-existing chamfer (the source brush had a different material before the chamfer). This heuristic is fragile and not implemented in v2; deferred to a future revision.

#### Cutter classifier (v2 — fixes C6, adopts reviewer A4)

**Replace** `_try_bevel_cutter` + `_try_clip_cutter` with a single `_try_chamfer_cutter`. **The amount-recovery bug (Finding #2) is fixed by using the cutter AABB + plane equation, NOT vertex pairing.**

**Root cause of Finding #2 (verified against vmf_to_mapdsl.py:2588–2722):**

Today's `_try_bevel_cutter` identifies the chamfer face via `_faces_adjacent_to_gap` (line 2601) + 45° normal check (lines 2618–2622). Then it recovers `amount` by scanning the chamfer face's vertices and picking the one **farthest from the cutter boundary** (lines 2706–2718):

```python
best_dist = -1
best_pt = face.points[0]
for p in face.points:
    dist = abs(cutter_face_i - float(p[i])) + abs(cutter_face_j - float(p[j]))
    if dist > best_dist:
        best_dist = dist
        best_pt = p
amount_i = abs(cutter_face_i - best_pt[i])
amount_j = abs(cutter_face_j - best_pt[j])
amount = (amount_i + amount_j) / 2
```

**The bug:** on real subtract output, the "chamfer face" identified by `_faces_adjacent_to_gap` IS the cutter's chamfer face — but it spans the **full cutter width** (because the cutter was the bevel-shaped solid, and after subtraction its chamfer face is exposed on the fragment surface). So the FARTHEST vertex from the cutter boundary is at the opposite corner of the chamfer face — distance ≈ cutter_width (e.g. 32 HU if cutter is 32×32×N) — NOT the chamfer inset (e.g. 8 HU). Today's code recovers `amount = cutter_width`, not `amount = chamfer_inset`.

The v1 §6.3 fix proposed "pick the vertex CLOSEST to the boundary". This is also wrong: the closest vertex has distance 0 (a vertex AT the cutter boundary), giving `amount = 0`.

**The actual fix (A4):** recover `amount` from the cutter AABB + chamfer plane equation, bypassing the vertex-pairing heuristic entirely.

```python
def _try_chamfer_cutter(faces, gap_min, gap_max, parent_min, parent_max):
    """Phase 7c (consolidated): classify a gap as a chamfer cutter.

    Handles both 45° (formerly _try_bevel_cutter) and arbitrary-angle
    (formerly _try_clip_cutter) chamfer cutters.
    """
    # 1. Identify the chamfer face via _faces_adjacent_to_gap (today's logic,
    #    lines 2601–2622). For 45°: 2 nonzero components ≈ ±0.7071.
    #    For arbitrary angle: 2 nonzero components not at 45°.
    #    Either way: the face IS the cutter's chamfer face (it spans the full
    #    cutter — that's the geometric reality of subtract output, see Finding #2).
    boundary = _faces_adjacent_to_gap(faces, gap_min, gap_max)
    # ... (dedup opposite faces, lines 2602–2611)
    if len(unique_boundary) != 1:
        return None
    chamfer_face = unique_boundary[0]
    n = chamfer_face.normal
    abs_n = [abs(c) for c in n]
    nonzero = [(i, c) for i, c in enumerate(abs_n) if c > 0.1]
    if len(nonzero) != 2:
        return None
    (i, v1), (j, v2) = nonzero
    is_45 = abs(v1 - v2) < 0.15

    # 2. Recover cutter AABB (today's logic, lines 2628–2690, unchanged).
    cutter_min, cutter_max, cutter_ni, cutter_nj = _recover_cutter_aabb(
        chamfer_face, gap_min, gap_max, parent_min, parent_max, i, j, n)

    # 3. Recover chamfer plane_d (the +n·p positive-dot convention, matching
    #    LogicalFace.plane_d at vmf_to_mapdsl.py:808 and computed at lines 864–866).
    #    Average over all chamfer-face vertices for robustness against triangulation.
    if not chamfer_face.points:
        return None
    # chamfer_d_pos = +n · p_shifted   (positive dot product)
    chamfer_d_pos = sum(
        sum(n[k] * float(p[k]) for k in range(3)) for p in chamfer_face.points
    ) / len(chamfer_face.points)
    # (Equivalent to chamfer_face.plane_d, which is already computed by
    # _group_sides_into_faces at line 866 — either source is fine. We recompute
    # here to be self-contained in this pseudocode block.)

    # 4. Compute d_corner_pos = +n · corner, where corner is the cutter AABB
    #    corner at the intersection of face1 (axis i, sign cutter_ni) and
    #    face2 (axis j, sign cutter_nj). The chamfer plane would have passed
    #    through this corner if amount=0 (i.e. the un-chamfered box corner).
    corner_i = cutter_max[i] if cutter_ni > 0 else cutter_min[i]
    corner_j = cutter_max[j] if cutter_nj > 0 else cutter_min[j]
    # Pick any value for the edge axis k (n[k] ≈ 0, so the k-component is
    # multiplied by ~0 — using the midpoint is safe and exact, not approximate).
    k = ({0, 1, 2} - {i, j}).pop()
    corner_k = (cutter_min[k] + cutter_max[k]) / 2.0
    # d_corner_pos = +n · corner   (positive dot product)
    d_corner_pos = (n[i]*corner_i + n[j]*corner_j + n[k]*corner_k)
    # n[k] ≈ 0, so d_corner_pos = n[i]*corner_i + n[j]*corner_j (the corner_k
    # term vanishes exactly in IEEE 754 because 0 * corner_k == 0).

    # 5. Amount recovery — N2 fix (v3): consistent +n·p convention throughout.
    #    The chamfer plane is shifted INWARD from the corner by `amount` along -n.
    #    The shift changes n·x by  -amount * (|n[i]| + |n[j]|)  along the -n
    #    direction (the shift vector is the sum of -amount on each axis scaled
    #    by n's per-axis sign). Solving for amount:
    #
    #      chamfer_d_pos = d_corner_pos - amount * (|n[i]| + |n[j]|)
    #      ⟹  amount = (d_corner_pos - chamfer_d_pos) / (|n[i]| + |n[j]|)
    #
    #    For 45° (|n[i]| = |n[j]| = 1/√2): divisor = √2.
    #    Reduces to: amount = (n·corner - n·p_shifted) / √2
    #    This matches today's recognize_bevel formula at line 1562–1564 EXACTLY:
    #      expected_d_no_chamfer = n[n0_axis] * coord_0 + n[n1_axis] * coord_1  (= +n·corner)
    #      chamfer_d = chamfer.plane_d                                          (= +n·p_shifted)
    #      amount = (expected_d_no_chamfer - chamfer_d) / sqrt(2)
    amount = (d_corner_pos - chamfer_d_pos) / (abs(n[i]) + abs(n[j]))
    # The sign of amount should be positive (chamfer plane is shifted INWARD
    # from the corner). A negative amount means the chamfer normal points
    # outward (away from the box interior) — geometrically invalid for a
    # cutter, so reject.
    if amount < 0:
        return None

    # 6. Recover edge name (today's logic, lines 2692–2695).
    f1 = _FACE_NAMES_BY_AXIS[i].get(cutter_ni, 'top')
    f2 = _FACE_NAMES_BY_AXIS[j].get(cutter_nj, 'north')
    edge = f"{f1}+{f2}"

    if is_45:
        return ChamferCutter(
            min=tuple(cutter_min), max=tuple(cutter_max),
            plane_form="edge", edge=edge, amount=amount, angle=45.0,
            # point/normal kept for legacy emit compatibility
            point=(corner_i, corner_j, corner_k), normal=tuple(n),
            keep="negative",
        )
    else:
        # Arbitrary angle: emit point+normal form (today's _try_clip_cutter behavior).
        p = chamfer_face.points[0]
        return ChamferCutter(
            min=tuple(cutter_min), max=tuple(cutter_max),
            plane_form="point_normal",
            point=(float(p[0]), float(p[1]), float(p[2])),
            normal=tuple(float(c) for c in n),
            keep="negative",
        )
```

> **C6 fix (v2):** the formula `amount = (d_corner_pos - chamfer_d_pos) / (|n[i]| + |n[j]|)` uses the chamfer face's plane equation (robust to triangulation) and the cutter AABB corner (recovered from gap + parent boundary). It does NOT depend on which vertex is "shifted" vs "un-shifted" — the vertex-pairing heuristic that produced today's bug is eliminated entirely. For the 45° case this reduces to today's `recognize_bevel` formula `amount = (expected_d_no_chamfer - chamfer_d) / sqrt(2)` (verified algebraically: when `|n[i]| = |n[j]| = 1/√2`, divisor = `2/√2 = √2`; signs match the §5.2.3 derivation).
>
> **N2 fix (v3):** v2's main pseudocode mixed conventions: `chamfer_d = +n·p_shifted` (positive dot, matching `LogicalFace.plane_d`) and `d_orig = -n·corner` (negative dot, `n·x+d=0` convention). The resulting formula `amount = (chamfer_d + d_orig) / (|n[i]| + |n[j]|)` gave `-amount` (wrong sign) for the test case. v3 uses **one convention throughout** (`+n·p`, positive dot product, matching `LogicalFace.plane_d` at vmf_to_mapdsl.py:808): both `chamfer_d_pos` and `d_corner_pos` are positive dot products, and the formula is `amount = (d_corner_pos - chamfer_d_pos) / (|n[i]| + |n[j]|)`. Verified numerically: gives `+20.0` for the test case (matches `recognize_bevel` line 1564 exactly). The "Note on plane-constant sign convention" caveat from v2 (which proposed a separate `n·x+d=0` formulation) is removed — the main pseudocode is now authoritative and uses the `+n·p` convention end-to-end.

#### Emitter (v2 — fixes M4, M5; completes all 4 cases)

**Replace** `_emit_bevel` and `_emit_clip` with `_emit_chamfer`. **Inline** the brush wrapping (do NOT add a `_wrap_brush` helper; match `_emit_bevel`'s style at lines 3703–3717):

```python
def _emit_chamfer(self, solid, rec: ChamferRec,
                  name: Optional[str], indent: str,
                  is_detail: bool = False) -> str:
    """Emit a chamfer(...) call in one of four forms depending on rec."""

    # ── Case 1: create-and-chamfer, edge form (today's bevel) ─────────
    #     chamfer((min) (max), "edge", amount, "mat")  inside a brush block
    if rec.source_is_box and rec.plane_form == "edge":
        lines = [f'{indent}brush {self._fmt_name(name)}{"func = detail " if is_detail else ""}{{']
        parts = [
            f"chamfer(({self._fmt_pt(rec.min)}) ({self._fmt_pt(rec.max)})",
            f' "{rec.edge}"',
            f" {_fmt_float(rec.amount)}",
        ]
        if rec.angle and abs(rec.angle - 45) > 0.1:
            parts.append(f" angle={_fmt_float(rec.angle)}")
        if rec.material:
            parts.append(f' "{rec.material}"')
        lines.append(f"{indent}    {''.join(parts)})")
        lines.append(f"{indent}}}")
        return "\n".join(lines)

    # ── Case 2: transform-existing, edge form (today's bevel_brush) ───
    #     brush "name_src" { box((min) (max)) } chamfer(ref("name_src"), "edge", amount) as "name"
    if (not rec.source_is_box) and rec.plane_form == "edge":
        src_name = f"{name}_src" if name else "chamfer_src"
        box_lines = [f'{indent}brush "{src_name}"{"func = detail " if is_detail else ""}{{']
        box_lines.append(f"{indent}    box(({self._fmt_pt(rec.min)}) ({self._fmt_pt(rec.max)}))")
        if rec.material:
            box_lines.append(f'{indent}    mat = "{rec.material}"')
        box_lines.append(f"{indent}}}")
        # Top-level chamfer transform
        chamfer_parts = [
            f'{indent}chamfer(ref("{src_name}"),',
            f' "{rec.edge}"',
            f" {_fmt_float(rec.amount)}",
        ]
        if rec.angle and abs(rec.angle - 45) > 0.1:
            chamfer_parts.append(f", angle={_fmt_float(rec.angle)}")
        if name:
            chamfer_parts.append(f') as {name}')
        else:
            chamfer_parts.append(")")
        box_lines.append("".join(chamfer_parts))
        return "\n".join(box_lines)

    # ── Case 3: create-and-clip (today's box+clip, source_is_box=True) ──
    #     brush "name" { chamfer((min) (max), (point), (normal), "keep", "mat") }
    if rec.source_is_box and rec.plane_form == "point_normal":
        lines = [f'{indent}brush {self._fmt_name(name)}{"func = detail " if is_detail else ""}{{']
        parts = [
            f"chamfer(({self._fmt_pt(rec.min)}) ({self._fmt_pt(rec.max)})",
            f" ({self._fmt_pt(rec.point)}),",
            f" ({self._fmt_pt(rec.normal)}),",
            f' "{rec.keep}"',
        ]
        if rec.material:
            parts.append(f', "{rec.material}"')
        parts.append(")")
        lines.append(f"{indent}    {''.join(parts)}")
        lines.append(f"{indent}}}")
        return "\n".join(lines)

    # ── Case 4: transform-existing, point+normal (today's clip) ────────
    #     brush "name_src" { box((min) (max)) } chamfer(ref("name_src"), (point), (normal), "keep") as "name"
    if (not rec.source_is_box) and rec.plane_form == "point_normal":
        src_name = f"{name}_src" if name else "chamfer_src"
        box_lines = [f'{indent}brush "{src_name}"{"func = detail " if is_detail else ""}{{']
        box_lines.append(f"{indent}    box(({self._fmt_pt(rec.min)}) ({self._fmt_pt(rec.max)}))")
        if rec.material:
            box_lines.append(f'{indent}    mat = "{rec.material}"')
        box_lines.append(f"{indent}}}")
        chamfer_parts = [
            f'{indent}chamfer(ref("{src_name}"),',
            f" ({self._fmt_pt(rec.point)}),",
            f" ({self._fmt_pt(rec.normal)}),",
            f' "{rec.keep}"',
        ]
        if name:
            chamfer_parts.append(f') as {name}')
        else:
            chamfer_parts.append(")")
        box_lines.append("".join(chamfer_parts))
        return "\n".join(box_lines)

    # Should not reach here.
    return self._emit_raw_brush(solid, name, indent, is_detail)
```

> **M4 fix (v2):** v1 left cases 2, 3, 4 as `...`. v2 specifies all four cases in full.
>
> **M5 fix (v2):** v1 called `self._wrap_brush(parts, name, indent, is_detail)`, which doesn't exist. v2 inlines the wrapping (3 lines per case: open `brush "name" {`, append `    {parts})`, close `}`), matching `_emit_bevel`'s style at 3703–3717. The other 7 `_emit_*` methods are NOT refactored — that's a separate cleanup out of scope here.

For backward compatibility, the emitter can be configured (`legacy_emit=True`) to emit `bevel(...)` / `clip(...)` / `bevel_brush(...)` syntax instead of `chamfer(...)`. This is controlled by a new `MapDSLEmitter` flag `legacy_emit: bool = False` (default: unified form). The old `_emit_bevel`/`_emit_clip` methods are **retained** (not deleted) so `--legacy-emit` can dispatch to them.

> **m5 fix (v2):** `--legacy-emit` does NOT truly preserve `bevel_brush` round-trip — a `bevel_brush`-style output is recognized as edge-selector form and emitted as `bevel((min) (max), …)` (create-and-chamfer) by both the legacy and unified emitters. The `ref("src")` is lost in both cases. `--legacy-emit` only controls `chamfer(...)` vs `bevel(...)`/`clip(...)` syntax, not source-mode preservation. Documented.

### 6.4 Dispatch reorder (per comprehensive review §2.1 Point 5)

The new `emit_solid` dispatch order:

1. displacement
2. cylinder
3. wedge
4. angled_wall
5. **prism** ← moved UP from after clip (was 7th, now 5th)
6. **chamfer** ← replaces bevel+clip (6th)
7. box
8. raw

Rationale (per review §2.1 Point 5): a prism with an axis-aligned majority of walls (e.g. pentagonal profile with 4 axis walls + 1 diagonal) would otherwise be misclassified as a chamfer. Trying prism first ensures the multi-non-axis-face case is claimed by prism before chamfer's single-non-axis-face check rejects it. (Comprehensive review §2.1 Point 5 also recommends trying `box` first for performance; that's a separate optimization, not strictly required for correctness, and is left out of v2 to keep the change minimal.)

### 6.5 `ast_nodes.py` — no changes

Per constraint NC4. The unified helper is dispatched by name from `HELPERS`, exactly as `clip` and `bevel_brush` are today. The `Brush.helper_params` dict (already present, line 50) is sufficient to carry any per-instance metadata (e.g. `_chamfer_keep`, `_chamfer_angle`) that the emitter needs.

### 6.6 `emitter.py` — minimal changes

The forward emitter (MapDSL → VMF) processes Brush sides generically and doesn't special-case bevel/clip today (only the rotated-side grid-snap exemption at lines 380–404, which already mentions bevel/clip by name in a comment). The only required change is updating that comment to mention `chamfer`.

### 6.7 Stats dict (v2 — fixes m4)

The stats dict (vmf_to_mapdsl.py:3469–3478) has keys `'bevel'`, `'clip'`, `'subtract_bevel'`, `'subtract_clip'`. After consolidation:

| Old key | New key (v2) | Migration |
|---|---|---|
| `'bevel'` | `'chamfer'` | `emit_solid` increments `'chamfer'` instead of `'bevel'`. The old `'bevel'` key is kept as an alias (incremented alongside `'chamfer'` for one release) so existing tooling that reads `stats['bevel']` doesn't break. |
| `'clip'` | `'chamfer'` (merged) | Same — `'clip'` key kept as alias. |
| `'subtract_bevel'` | `'subtract_chamfer'` | `_classify_gap_cutters` callers increment `'subtract_chamfer'`. |
| `'subtract_clip'` | `'subtract_chamfer'` (merged) | Same. |

**Tooling that reads stats:**
- The eval gauntlet runner (`run_eval_gauntlet.py`) checks `expect_helpers` in test metadata (worklog line 1234). **38 existing test files** in `mapdsl_tests/rev/` match `bevel*` or `clip*` patterns; their golden outputs would change to `chamfer(...)` syntax. Action: update golden files in Phase D (after `--legacy-emit` is available as a fallback during the transition).
- The runner's `expect_helpers` field needs updating to accept `chamfer` (in addition to `bevel`/`clip`/`bevel_brush` for legacy files).

---

## 7. Migration Path

### 7.1 Aliases (backward compatibility) — v2 fixes C1, M8; v3 fixes N1 (positional forwarding)

`bevel`, `clip_brush`, and `bevel_brush` remain in `HELPERS` as thin wrappers that delegate to `chamfer()`. The original bodies are preserved as private `_impl` functions (§6.1).

> **N1 fix (v3):** v2's wrappers constructed `source=…` and `plane_spec=…` tuples explicitly before calling `chamfer(source=…, plane_spec=…)`. v3's `chamfer(∗args, …)` signature accepts raw positional args directly, so the wrappers simplify to forwarding positional args verbatim — no tuple construction. This matches the v3 §5.1 form-detection logic (which inspects `args[0]` and `args[plane_spec_index]` types internally).

**Phase B (silent wrappers):**

```python
def bevel(min_coord, max_coord, edge, amount=16.0, material="concrete/concretewall001a"):
    # Phase B: silent wrapper. Phase D: add DeprecationWarning (see below).
    # N1 fix (v3): forward positional args directly — no tuple construction.
    return chamfer(min_coord, max_coord, edge, amount, material, angle=45)

def clip_brush(brush, point, normal, keep="negative", material=None):
    return chamfer(brush, point, normal, keep, material)

def bevel_brush(brush, edge, amount=16.0, material=None):
    return chamfer(brush, edge, amount, material, angle=45)
```

**Phase D (add `DeprecationWarning` to all three — fixes M8):**

```python
def bevel(min_coord, max_coord, edge, amount=16.0, material="concrete/concretewall001a"):
    import warnings
    warnings.warn(
        "bevel() is deprecated; use chamfer((min) (max), \"edge\", amount, \"mat\")",
        DeprecationWarning, stacklevel=2,
    )
    return chamfer(min_coord, max_coord, edge, amount, material, angle=45)

def clip_brush(brush, point, normal, keep="negative", material=None):
    import warnings
    warnings.warn(
        "clip() is deprecated; use chamfer(ref, (point), (normal), \"keep\")",
        DeprecationWarning, stacklevel=2,
    )
    return chamfer(brush, point, normal, keep, material)

def bevel_brush(brush, edge, amount=16.0, material=None):
    import warnings
    warnings.warn(
        "bevel_brush() is deprecated; use chamfer(ref, \"edge\", amount)",
        DeprecationWarning, stacklevel=2,
    )
    return chamfer(brush, edge, amount, material, angle=45)
```

> **C1 fix (v2):** v1's wrappers called `chamfer(...)` while `chamfer`'s dispatch matrix delegated back to `bevel(...)` etc. — infinite recursion. v2 has `chamfer` delegate to the **private** `_impl` functions (`_bevel_direct`, `_clip_brush_impl`, `_bevel_brush_impl`); the public aliases delegate to `chamfer`. The cycle is broken.
>
> **M8 fix (v2):** v1 added `DeprecationWarning` only to `bevel`, not to `clip_brush` or `bevel_brush`. v2 adds it to all three, and **defers the warnings to Phase D** (per reviewer A5) — Phase B's wrappers are silent so the consolidation can ship without spamming existing scripts.

`clip` (the parser-level alias for `clip_brush` in the HELPERS table at line 2129) is preserved.

### 7.2 Round-trip output strategy

When the reverse converter emits MapDSL for an existing VMF, it emits **unified `chamfer(...)`** syntax by default. Existing `.vmdsl` files written with `bevel(...)`/`clip(...)`/`bevel_brush(...)` will round-trip through the VMF and come back as `chamfer(...)` — this is intentional (the consolidation's whole point).

Users who need byte-stable output (e.g. for diffing against golden files) can pass `--legacy-emit` to the reverse converter, which emits the old form. The flag is available immediately, and the default flips to unified in a future release.

### 7.3 Migration tooling

A one-shot migration script `tools/migrate_bevel_clip_to_chamfer.py` (out of scope to write here, but specified):

- Reads a `.vmdsl` file.
- Replaces `bevel((min) (max), "edge", amount, "mat")` → `chamfer((min) (max), "edge", amount, "mat")`.
- Replaces `bevel_brush(ref("X"), "edge", amount, "mat")` → `chamfer(ref("X"), "edge", amount, "mat")`.
- Replaces `clip(ref("X"), (p), (n), "keep", "mat")` → `chamfer(ref("X"), (p), (n), "keep", "mat")`.
- Comments out (does not delete) the old line above the new one, for review.

### 7.4 Test plan (non-regression)

The existing test corpus at `/home/clare/aistuff/projects/MapDSL/tests/` includes `bevel_*.vmf`, `clip_*.vmf`, `subtract_bevel*`, `subtract_clip*`. The consolidation must not break any of these. Concretely:

| Test category | Expectation |
|---|---|
| `bevel_*` standalone round-trip | passes; output now uses `chamfer((min) (max), "edge", amount, "mat")` |
| `clip_*` standalone round-trip | passes; output now uses `chamfer(ref("src"), (p), (n), "keep")` |
| `subtract_bevel*` (Finding #2) | **now passes** (chamfer-cutter amount recovery fixed via plane-equation formula) |
| `subtract_clip*` | passes (unchanged) |
| `clip_keep_positive` | passes (keep="positive" preserved) |
| `clip_corner_2_faces_removed` (today: rejects) | **now passes** (§9.5 corner-clip handling added) |
| `bevel_amount_0_5`, `bevel_amount_half_min_dim` | pass (alias delegates to same path) |
| goldrush/koth_king FPs (player-clip triangular brushes) | still rejected (the chamfer recognizer's "exactly 1 non-axis face" check rejects them, same as today) |

New tests to add:

| Test name | Verifies |
|---|---|
| `chamfer_edge_45_create` | chamfer((min)(max), "top+north", 32) bit-identical to bevel(...) |
| `chamfer_edge_45_transform` | chamfer(ref, "top+north", 32) bit-identical to bevel_brush(ref, ...) |
| `chamfer_plane` | chamfer(ref, (p), (n), "keep") bit-identical to clip(ref, p, n, "keep") |
| `chamfer_edge_30deg` | chamfer(ref, "top+north", 32, angle=30) — new capability |
| `chamfer_split_in_half_warning` | §9.1 — emits comment |
| `chamfer_amount_too_big` | §9.2 — error raised |
| `chamfer_recognize_45deg_not_at_corner` | §5.2.1 — emits point+normal form, not edge form |
| `chamfer_recognize_corner_clip` | §9.5 — corner clip (2 adjacent axis faces removed) now recognized |
| `chamfer_dedup_pipeline` | verifies Phase A refactor: `_slice_brush` produces identical output to inline `clip_brush`/`bevel_brush` code |

---

## 8. Forward Compiler Changes — Summary

| File | Lines changed | Nature |
|---|---|---|
| `brush_helpers.py` | ~+150 / -0 | rename 3 funcs to `_impl`; add `chamfer(*args, …)` (v3 signature with internal form-detection — N1 fix; ~80 lines) + `_slice_brush()` + `_bevel_brush_impl_angle()`; update HELPERS registry. Alias wrappers simplified (v3 positional-forwarding — N1 fix) saves ~6 lines vs v2. Net +20 lines vs v2 estimate due to the form-detection dispatch in `chamfer()`. |
| `parser.py` | ~+95 / -2 | add `chamfer` to top-level dispatch list + consume list + `TOP_LEVEL_KEYWORDS`; new `_parse_single_value` (extracted); new `parse_chamfer_call` (unchanged from v2); wire `chamfer` dispatch in `parse_brush` (now with explicit `Brush`-return `record_error` branch — N3 fix, +5 lines) and `parse_multi_brush_helper`. |
| `vmf_to_mapdsl.py` | ~+180 / -280 | replace `recognize_bevel`+`recognize_clip` with `recognize_chamfer`; replace `_try_bevel_cutter`+`_try_clip_cutter` with `_try_chamfer_cutter` (plane-equation amount recovery using v3 `+n·p` convention — N2 fix); replace `_emit_bevel`+`_emit_clip` with `_emit_chamfer` (4 cases); reorder prism before chamfer; stats dict migration. |
| `ast_nodes.py` | 0 | no changes (per constraint NC4) |
| `emitter.py` | ~+2 / -2 | update rotated-side comment to mention `chamfer` |

Net: **~+427 / -284** lines (vs v2's +402/-284). The +25-line delta over v2 is attributable to: (a) `chamfer()` form-detection dispatch (+20 lines for the `if isinstance(first, Coord)… elif isinstance(first, Brush)…` branch and the edge-form / point+normal-form sub-branches), and (b) `parse_brush`'s explicit `record_error` branch for the transform-existing-in-brush-block case (+5 lines).

> **TC7 fix (v2):** v1 estimated parser.py at `~+40 / -2`. Per C5 (C5 fix requires routing all helpers' call sites through `parse_chamfer_call` for chamfer, plus `_parse_single_value` extraction, plus `parse_chamfer_call` itself, plus dispatch wiring in 2 places), the realistic estimate is ~+90 / -2.
>
> **v3 delta:** the N3 fix adds ~+5 lines to `parser.py` (the explicit `elif isinstance(helper_sides, Brush): record_error(...)` branch in `parse_brush`). The N1 fix moves form-detection from `parse_chamfer_call` (where v2 left it implicit) to `chamfer()` (now explicit), increasing `brush_helpers.py` by ~+20 lines and decreasing `parser.py` complexity (but not lines, since `parse_chamfer_call` was already correct in v2). The N2 fix is sign-convention-only — no line-count change.

---

## 9. Edge Cases

### 9.1 Chamfer plane passes through the box center (splits it in half)

**Today:** `clip_brush` handles this via the `linprog` fallback (lines 1922–1939) — if the centroid is on the boundary, it finds a strictly interior point with `linprog(c=0, A_ub=halfspaces, b_ub=b_ub - 0.1)`. The chamfer succeeds and produces a valid half-box.

**Unified chamfer:** same `linprog` path is used (inherited from `_clip_brush_impl`). The only behavioral addition is that `recognize_chamfer` emits a `// WARNING: ambiguous keep side — verify` comment when the recovered box center is within `1e-3 * min_dim` of the chamfer plane (the "splits in half" condition), because in that case `keep="negative"` vs `keep="positive"` is a user-intent question the recognizer can't answer from geometry alone.

**User-facing behavior:** no change — the chamfer succeeds. The warning is informational.

### 9.2 Chamfer amount exceeds the box dimension (cuts through to the opposite face)

**Today:** `bevel` raises a `ValueError` indirectly (the `shift_corner` computation produces negative-length face edges, which `make_side` rejects). `clip_brush` succeeds (the ConvexHull handles it) but produces a degenerate sliver.

**Unified chamfer:**

- Edge-selector form: hard error if `amount > min_dim / 2` (today's `recognize_bevel` cap at line 1570 is `min_dim/2 + 1.0`; the forward helper should enforce `min_dim/2`). The error message is `chamfer: amount {amount} exceeds half the minimum box dimension {min_dim/2} — chamfer would invert the geometry`.
- Point+normal form: no check (the user can clip wherever they want; if the result is empty, `_halfspaces_to_brush` returns `None` and `chamfer` returns the source brush unchanged, matching today's `clip_brush` behavior at line 1939).

### 9.3 Multi-edge chamfers (2+ edges simultaneously)

**Out of scope for v1/v2.** The design **does not preclude** it:

- The `plane_spec` argument is structured to accept a list: `plane_spec=[("edge", "top+north", 32), ("edge", "bottom+east", 16)]`. The v2 parser accepts only a single plane; v3 would extend this to a list and apply each slice in sequence (which is mathematically `clip(clip(brush, p1, k1), p2, k2)` — already expressible today via nested `chamfer` calls).
- The reverse recognizer v2 requires `len(non_axis_faces) == 1` and explicitly rejects multi-chamfer solids (they fall through to raw or, eventually, to a future `multi_chamfer` recognizer).

**Nested chamfer calls:** `chamfer(chamfer(ref("b"), "top+north", 32), "top+east", 16)` — the parser's consume logic (parser.py:986, updated per §6.2 step 3) consumes the inner `chamfer(ref("b"), ...)` brush as input to the outer `chamfer`. This works the same as today's nested `bevel_brush(bevel_brush(ref("b"), ...), ...)`. **Not specifically tested in v2; flagged as a follow-up test to add.**

### 9.4 Interaction with the CSG subtract cutter classifier

The `_classify_gap_cutters` dispatcher (3182–3217) currently tries bevel, then clip, then angled_wall, then prism, then falls back to box. After consolidation:

```
1. _try_chamfer_cutter   (1 non-axis face, any angle)  ← subsumes bevel + clip
2. _try_angled_wall_cutter
3. _try_prism_cutter
4. BoxCutter fallback
```

The chamfer cutter is the unified form. **The amount-recovery bug (Finding #2) is fixed inside `_try_chamfer_cutter` by the plane-equation formula** (§6.3 cutter pseudocode, A4 fix for C6; **N2 fix (v3):** uses the `+n·p` convention consistently, matching `LogicalFace.plane_d`):

```python
# Robust amount recovery (does NOT use vertex pairing):
#   1. Identify the chamfer face (45° or arbitrary-angle, 2 nonzero components).
#   2. Recover cutter AABB from gap + parent boundary (today's logic, unchanged).
#   3. chamfer_d_pos = chamfer_face.plane_d    = +n · p_shifted   [+n·p convention]
#      (or recompute as  sum(n[k] * p[k] for k) / len(points)  — both are +n·p.)
#   4. d_corner_pos  = +n · corner               [+n·p convention]
#      where corner_i = cutter_max[i] if n[i] > 0 else cutter_min[i]
#            corner_j = cutter_max[j] if n[j] > 0 else cutter_min[j]
#            corner_k = (cutter_min[k] + cutter_max[k]) / 2   (n[k] ≈ 0, exact)
#   5. amount = (d_corner_pos - chamfer_d_pos) / (|n[i]| + |n[j]|)
#      For 45° (|n[i]| = |n[j]| = 1/√2): amount = (n·corner - n·p_shifted) / √2
#        — matches today's recognize_bevel formula 1562–1564 EXACTLY.
#
# N2 fix (v3): v2 §9.4 used the n·x+d=0 convention with negated values
# (chamfer_d = -n·p, d_no_chamf = -n·corner). Algebraically equivalent for
# the §9.4 standalone summary, but created the appearance of inconsistency
# with §6.3 main (which mixed conventions) and §13 appendix B (which mixed
# conventions and produced a 9× error). v3 standardizes on +n·p throughout.
```

This formula is invariant to how the chamfer face is triangulated and does NOT depend on identifying "shifted" vs "un-shifted" vertices. It bypasses the bug entirely.

> **C6 fix (v2):** v1 §6.3 proposed "pick the vertex CLOSEST to the boundary" (the opposite of today's "FARTHEST" heuristic). This doesn't fix the bug — the closest vertex has distance 0 (a vertex AT the cutter boundary), giving `amount = 0`. The vertex-pairing heuristic is fundamentally unreliable on subtract output because the chamfer face spans the full cutter. v2 eliminates the heuristic entirely and uses the plane equation (which is robust).

### 9.5 Corner clip (clip plane removes 2 adjacent axis faces) — v2 fixes M7

**Today:** `recognize_clip` requires `len(axis_faces) >= 5` (line 1628). A corner clip that removes both `+x` and `+y` faces produces 4 axis faces + 1 chamfer = 5 faces, which **barely** passes the count check, but the AABB recovery code (1657–1698) only handles 0 or 1 missing axis face per axis — if both `+x` and `+y` are missing, the code reaches the `else: return None` branch at 1692.

**Unified chamfer fix (v2 — fixes M7):**

> **Clarification:** corner clip removes two **adjacent** axis faces (e.g. `+x` and `+y`), NOT two **opposite** faces on the same axis (`+x` and `-x`). The v1 §5.2.2 wording "If both `-x` and `+x` are missing (corner clip — see §9.5)" was wrong: opposite-face removal is geometrically impossible for a single-plane slice of a box.

For each axis independently, the AABB recovery now handles three cases:

```python
# Per axis i:
pos = [d for (s, d) in axis_face_d[i] if s > 0]
neg = [d for (s, d) in axis_face_d[i] if s < 0]
if pos and neg:
    # Both ±axis faces present — normal case.
    mx[i] = max(pos)
    mn[i] = -min(neg)
elif pos and not neg:
    # -axis face missing (e.g. -x clipped off).
    # x_min recovered from chamfer face's x-extent.
    # x_max from surviving +x face.
    mx[i] = max(pos)
    coords_i = [float(p[i]) for p in chamfer_face.points]
    if not coords_i:
        return None
    mn[i] = min(coords_i)
elif neg and not pos:
    # +axis face missing.
    mn[i] = -max(neg)
    coords_i = [float(p[i]) for p in chamfer_face.points]
    if not coords_i:
        return None
    mx[i] = max(coords_i)
else:
    # BOTH ±axis faces missing on this axis.
    # Geometrically impossible for a single-plane slice of a box —
    # the clip plane would have to be parallel to this axis AND remove
    # both faces, which doesn't slice the box (it shears it).
    return None
```

**This recognizes corner clips** (e.g. `+x` + `+y` removed): for axis x, `+x` missing → x_max from chamfer face, x_min from `-x` face. For axis y, `+y` missing → y_max from chamfer face, y_min from `-y` face. The chamfer face's extent on each axis provides only the chamfered bound — the surviving opposite face provides the other.

**The v1 §9.5 pseudocode** had a syntax error (`mx[i] = max(coords_i]` — missing closing paren) and recovered BOTH `mn[i]` AND `mx[i]` from the chamfer face for the "both missing" case, which would be wrong (the chamfer face only spans the clipped region, not the full box width). v2 fixes the syntax error and replaces the impossible "both missing" branch with a `return None` (reject).

### 9.6 Degenerate plane (zero normal)

`chamfer(..., (0 0 0) (0 0 0))` — raise `ValueError("chamfer: plane normal must be non-zero")`. Today's `clip_brush` would silently succeed (the halfspace with zero normal is a no-op) and return the source brush unchanged — the unified helper makes this an explicit error.

### 9.7 Chamfer face coincides with an existing box face (no-op slice)

`chamfer(ref("box"), (0 0 128) (0 0 1))` where the box's top face is already at z=128. The slice plane == the existing face. Result: the source brush unchanged (ConvexHull deduplicates the coincident plane). Behavior matches today's `clip_brush`. No special handling needed.

### 9.8 Negative amount in edge-selector form

`chamfer((min) (max), "top+north", -32)` — today's `bevel` would silently produce a chamfer that bulges outward (extending past the box). The unified helper raises `ValueError("chamfer: amount must be non-negative")`.

### 9.9 Edge selector specifies the same axis twice

`chamfer(ref("b"), "top+bottom", 32)` — today's `bevel` raises `ValueError("edge must be on two different axes")` (line 1742). Unified chamfer inherits this check.

### 9.10 Source brush is non-convex — v2 fixes m2/TC2

`_brush_to_halfspaces` does **NOT** return `(None, None)` for non-convex input — that was a v1 misstatement. Looking at brush_helpers.py:966–1011, `_brush_to_halfspaces` returns `(None, None)` only when `halfspaces` is empty or `n_points == 0` (line 1001–1002). For non-convex input, it returns halfspaces with potentially **inconsistent orientations** (the centroid-orientation step at 1007–1009 flips halfspaces whose sign disagrees with the centroid, but for non-convex input the centroid may be outside some faces, producing wrong orientations). The inconsistency manifests later when `HalfspaceIntersection` (line 1942) or `ConvexHull` (line 1947) raises an exception or produces wrong results — NOT as a `(None, None)` return.

**Unified chamfer behavior:** inherits today's behavior — for non-convex input, `HalfspaceIntersection` typically raises `QhullError`, which the `try/except` at lines 1943–1944 catches, returning the source brush unchanged (line 1944). This matches today's `clip_brush`/`bevel_brush` behavior, but is fragile — the design should document this. v2 adds:

> **Documentation note (m2/TC2 fix):** chamfering a non-convex source brush (e.g. a wedge or angled_wall that has been subtracted) is **undefined behavior** — the halfspace-orientation step at brush_helpers.py:1007–1009 may produce inconsistent halfspaces, causing `HalfspaceIntersection` to fail downstream. The `try/except` at the `_slice_brush` level catches this and returns the source brush unchanged. Users should not rely on this behavior. A future revision could add an explicit convexity check (via `ConvexHull` on the source brush's vertices) and raise `ValueError("chamfer: source brush must be convex")` instead.

### 9.11 Displacement faces (v2 — fixes m6)

The design didn't previously mention what happens when `chamfer(...)` is applied to a brush with a displacement face. Today's `clip_brush`/`bevel_brush` don't preserve displacement data (the ConvexHull pipeline discards `Side.dispinfo`). `recognize_displacement` (vmf_to_mapdsl.py:413) runs first in the dispatch, so a chamfered brush with a displacement face would be recognized as a displacement (not a chamfer). The design notes: **`chamfer(ref("src"), …)` on a displacement-capped brush drops the displacement** — matching today's behavior but worth documenting.

### 9.12 Entity brushes (v2 — fixes m7)

The design didn't previously discuss how `chamfer(ref("src"), …)` interacts with entity brushes. Today's `clip`/`bevel_brush` can take refs to entity brushes (entity brushes are registered in `_brush_registry` per parser.py:176–177). The emit path for entity-brush chamfers isn't specified — `_emit_chamfer` is in `emit_solid`, but entity brushes go through `emit_entity` (vmf_to_mapdsl.py:3988+).

**v2 behavior:** `chamfer(ref("entity_brush_name"), …)` works syntactically (the parser resolves the ref via `_brush_registry`), but the chamfered brush is emitted via `emit_solid` (not `emit_entity`), so the result loses its entity classname. **This matches today's `clip`/`bevel_brush` behavior** (they also lose entity context). Documented as a known limitation; a future revision could add an `emit_entity_chamfer` path.

### 9.13 Mixed old+new syntax round-trip (v2 — fixes m8)

If a map uses both `bevel(...)` (old syntax) and `chamfer(...)` (new syntax), the parser handles both (via the HELPERS table aliases). But on reverse conversion, the emitter outputs `chamfer(...)` for both (per §7.2 default). This means a map authored with mixed syntax round-trips to all-`chamfer` syntax. **This is intentional per §7.2**, but the design notes that **mixed-syntax maps lose the `bevel`/`clip` distinction on round-trip** — users who carefully chose `bevel` vs. `clip` for readability will see all `chamfer` after one round-trip. The `--legacy-emit` flag (§7.2) preserves the distinction for users who need it.

---

## 10. Risks & Open Questions

### 10.1 Risk: dedicated `parse_chamfer_call` is new parser surface

v2 introduces a new method (`parse_chamfer_call`) and a new value-parser (`_parse_single_value`, extracted from existing logic). The change is **localized to `chamfer` only** — all other helpers continue through `_parse_helper_args`. This eliminates the v1 risk of breaking other helpers via `fn(*args, **kwargs)` (C5).

**Mitigation:** ship the parser change behind a feature flag (default-on) for one release. If any regression surfaces, the flag flips to off and `chamfer` is dispatched via `parse_helper_call` with no kwargs (the positional shorthand forms still work).

### 10.2 Risk: `recognize_chamfer` rejects something today's recognizers accept

The strictest check in `recognize_bevel` is `len(faces) == 7` (exactly 7). `recognize_clip` is `>= 7`. Unified `recognize_chamfer` proposes `<= 8` (allowing for a triangulation artifact that splits one axis face). If real maps produce chamfer solids with 9+ faces (e.g. due to VBSP tessellation), the recognizer would reject them. **Mitigation:** run the consolidated recognizer against the existing test corpus (goldrush, koth_king, snakewater) before merging; if any standalone chamfer has >8 faces, raise the cap to 10 and add a comment explaining the tessellation source.

### 10.3 Risk: emit form changes break golden-file diffs

Users with golden `.vmdsl` files (e.g. for regression testing) will see all `bevel(...)`/`clip(...)` lines replaced with `chamfer(...)` on the next reverse-converter run. **Mitigation:** the `--legacy-emit` flag (§7.2) preserves the old form. Document this in the release notes.

### 10.4 Open question: should `chamfer` accept a `Brush` produced by another helper?

Today `clip(ref("X"))` requires X to be a named brush. The unified helper should also accept `clip(box((0 0 0) (128 128 128)))` — i.e. an inline helper call producing a Brush, not just a ref. This is already supported by today's `_resolve_ref` mechanism (parser 1011–1012) for inline brush expressions. The unified helper's `source` parameter accepts either `(min, max)` or a `Brush` (from any source, including inline). **This is a minor ergonomic improvement, not a behavior change**, and is included in v2.

### 10.5 Open question: per-face material on the chamfer face

Today's `bevel`/`clip` apply one material to all faces. Users wanting a different material on the chamfer face have no recourse except post-hoc face-override blocks. The unified helper **could** accept `chamfer_face_material="..."` as an optional kwarg. **Decision: defer to v3.** The v2 helper applies one material uniformly; per-face material is handled by the existing `face chamfer { mat = "..." }` syntax (proposed selector, see §4.5).

### 10.6 Angle convention (v2 — fixes M1, replaces v1 §10.6; v3 — N2 sign-convention update)

**Decision (single, unambiguous):** see §4.7. The chamfer angle is measured from face 1's normal (the first face named in the edge selector). `angle=45` (default) gives today's symmetric `bevel`; `angle<45` makes face 1 the larger-inset face; `angle>45` makes face 1 the smaller-inset face. The amount formula `amount = (d_corner_pos − chamfer_d_pos) / (|n[i]| + |n[j]|)` from §5.2.3 (v3 `+n·p` convention — N2 fix) is consistent with this convention for both 45° (symmetric) and non-45° (asymmetric) cases.

### 10.7 `source_is_box` recovery limitation (v2 — fixes M2)

As documented in §6.3, the recognizer cannot distinguish create-and-chamfer from transform-existing on geometric evidence alone. The v2 behavior matches today's `recognize_bevel` (always `source_is_box=True` for edge form) and `recognize_clip` (always `source_is_box=False` for point+normal form). **A `chamfer(ref("b1"), "top+north", 32)` round-trips as `chamfer((min) (max), "top+north", 32)` — losing the `ref("b1")`.** This is acknowledged as a known limitation, not a regression. Future extension (out of v2 scope): use material-difference heuristic to recover some transform-existing cases.

### 10.8 Stats dict migration impact on tooling (v2 — fixes m4)

The eval gauntlet runner (`run_eval_gauntlet.py`) reads `expect_helpers` from test metadata. **38 existing test files** in `mapdsl_tests/rev/` match `bevel*` or `clip*` patterns and have golden outputs that will change to `chamfer(...)` syntax. Action: update golden files in Phase D (after `--legacy-emit` is available as a fallback). The runner's `expect_helpers` field needs updating to accept `chamfer` (in addition to `bevel`/`clip`/`bevel_brush` for legacy files).

---

## 11. Implementation Phasing (v2 — fixes M6)

A four-phase rollout minimizes risk:

### Phase A — Pure refactor (no behavior change)
- Extract `_slice_brush` from `clip_brush` and `bevel_brush` (deduplicate the HalfspaceIntersection pipeline).
- Rename `bevel` body → `_bevel_direct`, `clip_brush` body → `_clip_brush_impl`, `bevel_brush` body → `_bevel_brush_impl`. Public `bevel`/`clip_brush`/`bevel_brush` remain as today (just call the `_impl` functions).
- Verify all existing tests still pass.
- No new syntax.

### Phase B — Add unified helper (additive)
- Implement `chamfer()` in `brush_helpers.py` with dispatch matrix per §6.1.
- Add `chamfer` to parser top-level dispatch list (181–186) + consume list (986) + `TOP_LEVEL_KEYWORDS` (401).
- Add `_parse_single_value` (extracted from `_parse_helper_args`).
- Add `parse_chamfer_call` (dedicated kwarg parser for `chamfer`).
- Wire `chamfer` dispatch in `parse_brush` (705–708) and `parse_multi_brush_helper` (948+).
- Add tests for the new `chamfer()` calls.
- `bevel`/`clip`/`bevel_brush` still work as today (silent wrappers — no deprecation warning yet, per M8/A5).

### Phase C — Unified recognizer
- Implement `recognize_chamfer` per §5.2.
- Implement `_try_chamfer_cutter` per §6.3 (fixes Finding #2 via plane-equation amount recovery).
- Implement keep-side recovery fix per §5.2.2 (fixes Finding #7).
- Implement corner-clip AABB recovery per §9.5 (fixes M7).
- Reorder dispatch: prism before chamfer (§6.4).
- Replace `recognize_bevel`/`recognize_clip` and `_try_bevel_cutter`/`_try_clip_cutter` with the unified versions (delete the old code).
- Implement `_emit_chamfer` (all 4 cases per §6.3) and replace `_emit_bevel`/`_emit_clip`.
- Add `ChamferCutter` dataclass branch in `_emit_cutter_brush`.
- Migrate stats dict keys per §6.7.
- Verify all existing tests still pass, plus the new chamfer tests.

### Phase D — Migration & deprecation
- Add `DeprecationWarning` to `bevel`/`clip_brush`/`bevel_brush` wrappers (all three — fixes M8).
- Add `--legacy-emit` flag to reverse converter.
- Update `MAPDSL_GUIDE.md` to recommend `chamfer` over the aliases.
- Provide the migration script (§7.3).
- Update eval gauntlet runner's `expect_helpers` handling and golden files.

**Dependency chain (v2 — fixes M6):**

> v1 §11 claimed "Phases A, B, C are independently mergeable." This is wrong:
> - **Phase B depends on Phase A:** `chamfer()` (Phase B) calls `_slice_brush` and the `_impl` functions (Phase A's extraction). If Phase B is merged without Phase A, `chamfer` references non-existent functions.
> - **Phase C depends on Phase B:** `recognize_chamfer` (Phase C) emits `chamfer(…)` syntax, which requires Phase B's parser changes (dedicated `parse_chamfer_call` + dispatch list entry). If Phase C is merged without Phase B, the emitted `chamfer(…)` calls fail to parse.
>
> **Correct dependency chain:** **A → B → C → D**. Phase A is independently mergeable (pure refactor). Phases B, C, D must be merged in order. Phase D depends on C.

---

## 12. Appendix A — Side-by-side comparison

### Before (current)

```mapdsl
// Create a beveled box
brush "wall1" {
    bevel((0 0 0) (128 128 128), "top+north", 32, "stone")
}

// Bevel an existing brush
brush "wall2" { box((0 0 0) (128 128 128)) mat = "stone" }
bevel_brush(ref("wall2"), "top+north", 32) as "wall2_bev"

// Clip an existing brush
brush "wall3" { box((0 0 0) (128 128 128)) mat = "stone" }
clip(ref("wall3"), (64 64 32), (0 0 1), "negative") as "wall3_clip"
```

### After (unified, v2 syntax — fixes C4: positional `plane` form)

```mapdsl
// Create a beveled box
brush "wall1" {
    chamfer((0 0 0) (128 128 128), "top+north", 32, "stone")
}

// Bevel an existing brush
brush "wall2" { box((0 0 0) (128 128 128)) mat = "stone" }
chamfer(ref("wall2"), "top+north", 32) as "wall2_bev"

// Clip an existing brush — POSITIONAL point+normal (matches today's clip)
brush "wall3" { box((0 0 0) (128 128 128)) mat = "stone" }
chamfer(ref("wall3"), (64 64 32), (0 0 1), "negative") as "wall3_clip"

// New: 30° chamfer by edge selector
chamfer(ref("wall2"), "top+north", 32, angle=30) as "wall2_30"

// New: create-and-clip in one statement (positional)
chamfer((0 0 0) (128 128 128), (64 64 32), (0 0 1), "stone") as "wall4"
```

> **C4 fix (v2):** v1's §12 used `chamfer(ref("wall3"), plane=(64 64 32) (0 0 1), keep="negative")` — the `plane=(p) (n)` form that the kwarg parser cannot handle (two consecutive coords as a single kwarg value). v2 uses the positional form `chamfer(ref("wall3"), (64 64 32), (0 0 1), "negative")`, which matches today's `clip` syntax exactly and reuses the existing `_parse_helper_args` path unchanged.

---

## 13. Appendix B — Recognizer pseudocode (full)

```python
def recognize_chamfer(solid) -> Optional[ChamferRec]:
    faces = _group_sides_into_faces(solid.sides)
    if not (5 <= len(faces) <= 8):
        return None

    axis_faces, non_axis_faces = partition(faces)
    if len(non_axis_faces) != 1:
        return None  # multi-non-axis → prism/angled_wall territory
    chamfer_face = non_axis_faces[0]
    cn = chamfer_face.normal

    # Wedge-diagonal rejection (today's recognize_clip 1650-1655)
    if len(axis_faces) == 5 and 0.1 < abs(cn[2]) < 0.95:
        horiz = math.sqrt(cn[0]**2 + cn[1]**2)
        if horiz > 0.1:
            return None  # looks like a wedge diagonal

    # Recover box AABB (handles 0, 1, or 2 adjacent missing axis faces per axis)
    # v2 §9.5 fix: each axis handled independently; opposite-pair missing → reject.
    mn, mx = _recover_aabb_per_axis(axis_faces, chamfer_face)  # see §9.5
    if mn is None or mx is None:
        return None
    if any(mx[i] - mn[i] < 1.0 for i in range(3)):
        return None

    # Decide form: edge-selector (45° corner chamfer) vs point+normal
    is_45 = (sum(1 for c in cn if abs(c) < 0.05) == 1
             and all(abs(abs(c) - 0.70710678) < 0.02
                     for c in cn if abs(c) >= 0.05))
    passes_corner = _chamfer_face_passes_through_box_corner(
        chamfer_face, mn, mx,
        tol=0.1,   # for direct-construction bevel output
        tol_loose=0.5,  # for ConvexHull bevel_brush output (m3 fix)
    )
    use_edge_form = is_45 and passes_corner

    # Keep-side recovery (FIX for Finding #7)
    # Use the ORIGINAL box center, not the post-clip AABB center.
    # The original center is the midpoint of the recovered mn/mx.
    box_center = [(mn[i] + mx[i]) / 2 for i in range(3)]
    n_dot_center = sum(cn[i] * box_center[i] for i in range(3))
    chamfer_d = chamfer_face.plane_d
    min_dim = min(mx[i]-mn[i] for i in range(3))
    if abs(n_dot_center - chamfer_d) < 1e-3 * min_dim:
        keep = "negative"  # default; emit warning comment
        ambiguous_keep = True
    else:
        keep = "negative" if n_dot_center < chamfer_d else "positive"
        ambiguous_keep = False

    mat = _dominant_material(solid.sides)

    if use_edge_form:
        # Recover edge selector from chamfer normal (today's recognize_bevel 1499-1541)
        edge = _recover_edge_selector(cn)
        # N2 fix (v3): recover amount via plane equation using the +n·p convention
        # (matching LogicalFace.plane_d at vmf_to_mapdsl.py:808), consistent with
        # §5.2.3, §6.3 main pseudocode, and §9.4. Algebraically equivalent to
        # today's recognize_bevel formula at line 1562–1564:
        #   expected_d_no_chamfer = n[n0_axis] * coord_0 + n[n1_axis] * coord_1  (= +n·corner)
        #   chamfer_d = chamfer.plane_d                                          (= +n·p_shifted)
        #   amount = (expected_d_no_chamfer - chamfer_d) / sqrt(2)
        i, j = [k for k in range(3) if abs(cn[k]) > 0.05]
        corner = [0.0, 0.0, 0.0]
        corner[i] = mx[i] if cn[i] > 0 else mn[i]
        corner[j] = mx[j] if cn[j] > 0 else mn[j]
        # corner[k] for k∉{i,j} is left at 0 (cn[k]≈0, so it doesn't affect d_corner_pos).
        # All values in +n·p (positive dot) convention:
        chamfer_d_pos = chamfer_face.plane_d               # = +n · p_shifted
        d_corner_pos = sum(cn[k] * corner[k] for k in range(3))  # = +n · corner
        amount = (d_corner_pos - chamfer_d_pos) / (abs(cn[i]) + abs(cn[j]))
        # For 45°: amount = (n·corner - n·p_shifted) / √2 — matches recognize_bevel.
        if amount < 0.5 or amount > min_dim / 2:
            return None
        return ChamferRec(
            min=mn, max=mx, source_is_box=True,
            plane_form="edge", edge=edge, amount=amount, angle=45.0,
            keep="negative", material=mat,
        )
    else:
        # Point+normal form
        clip_point = _centroid(chamfer_face.points)
        return ChamferRec(
            min=mn, max=mx, source_is_box=False,
            plane_form="point_normal",
            point=clip_point, normal=tuple(cn),
            keep=keep, material=mat,
        )
```

---

## 14. Appendix C — Concrete files to modify (v3 — corrected; v2 line numbers preserved)

| File | Function/section | Action |
|---|---|---|
| `brush_helpers.py:1707-1882` | `bevel()` body | **rename to `_bevel_direct`** (preserve body verbatim) |
| `brush_helpers.py:1885-1966` | `clip_brush()` body | **rename to `_clip_brush_impl`** (preserve body verbatim) |
| `brush_helpers.py:1969-2103` | `bevel_brush()` body | **rename to `_bevel_brush_impl`** (preserve body verbatim) |
| `brush_helpers.py` (new) | `bevel()` (public alias) | new thin wrapper delegating to `chamfer(*positional_args, angle=45)` — **v3 N1 fix: positional forwarding, no tuple construction** (silent in Phase B) |
| `brush_helpers.py` (new) | `clip_brush()` (public alias) | new thin wrapper delegating to `chamfer(brush, point, normal, keep, material)` (silent in Phase B) |
| `brush_helpers.py` (new) | `bevel_brush()` (public alias) | new thin wrapper delegating to `chamfer(brush, edge, amount, material, angle=45)` (silent in Phase B) |
| `brush_helpers.py` (new) | `chamfer(*args, keep="auto", material=None, angle=None)` + `_slice_brush()` + `_bevel_brush_impl_angle()` | add (per §6.1). **v3 N1 fix:** `chamfer` accepts raw positional args and does form-detection internally (based on `args[0]` type and plane-spec arg type). **v3 N3 fix:** for create-and-chamfer rows, unwrap `Brush.sides` → `list[Side]` before returning. |
| `brush_helpers.py:918-963` | `_split_brush_by_plane` | keep; called by `_slice_brush` |
| `brush_helpers.py:966-1011` | `_brush_to_halfspaces` | keep (shared); document non-convex caveat (m2) |
| `brush_helpers.py:1014-1128` | `_halfspaces_to_brush` | keep (shared) |
| `brush_helpers.py:2108-2136` | `HELPERS` registry | add `"chamfer": chamfer`; existing `bevel`/`clip`/`bevel_brush` entries point to wrappers |
| `parser.py:181-186` | **top-level multi-brush dispatch list** | add `'chamfer'` (NOT 672–678) — m1/TC1 fix |
| `parser.py:401` | `TOP_LEVEL_KEYWORDS` (error recovery) | add `'chamfer'` |
| `parser.py:672-678` | `_MULTI_BRUSH_HELPERS` (brush-block guard) | **DO NOT MODIFY** — C2 fix |
| `parser.py:986` | transform consume list | add `'chamfer'` |
| `parser.py:705-708` | `parse_brush` helper-call dispatch | route `chamfer` to `parse_chamfer_call`; **v3 N3 fix:** add explicit `elif isinstance(helper_sides, Brush): record_error(class_name="multi_brush_helper_in_brush_context", …)` branch (replaces v2's silent-drop) |
| `parser.py:948+` | `parse_multi_brush_helper` | route `chamfer` to `parse_chamfer_call` |
| `parser.py` (new) | `_parse_single_value` | extract from `_parse_helper_args` (764–826) — M3 fix |
| `parser.py` (new) | `parse_chamfer_call` | new dedicated kwarg parser for `chamfer` — C5 fix. **v3 N1 fix:** unchanged from v2 — already does `fn(*resolved_args, **kwargs)` which works with v3's `chamfer(*args, …)` signature. |
| `vmf_to_mapdsl.py:1406-1580` | `BevelRec`, `recognize_bevel` | replace with `ChamferRec` / `recognize_chamfer` |
| `vmf_to_mapdsl.py:1587-1733` | `ClipRec`, `recognize_clip` | fold into `recognize_chamfer` |
| `vmf_to_mapdsl.py:2588-2722` | `_try_bevel_cutter` | replace with `_try_chamfer_cutter` (plane-equation amount recovery — C6 fix; **v3 N2 fix:** use `+n·p` convention via `chamfer_face.plane_d` consistently) |
| `vmf_to_mapdsl.py:2725-2753` | `_try_clip_cutter` | fold into `_try_chamfer_cutter` |
| `vmf_to_mapdsl.py:2231-2255` | `BevelCutter`, `ClipCutter` dataclasses | replace with `ChamferCutter` |
| `vmf_to_mapdsl.py:3182-3217` | `_classify_gap_cutters` | reorder: chamfer first, then angled_wall, prism, box |
| `vmf_to_mapdsl.py:3444-3588` | `MapDSLEmitter.emit_solid` | reorder: prism before chamfer; replace bevel+clip dispatch with single chamfer dispatch |
| `vmf_to_mapdsl.py:3703-3717` | `_emit_bevel` | replace with `_emit_chamfer` case 1 (source_is_box + edge) — **retain for `--legacy-emit`** |
| `vmf_to_mapdsl.py:3719-3753` | `_emit_clip` | replace with `_emit_chamfer` cases 3, 4 — **retain for `--legacy-emit`** |
| `vmf_to_mapdsl.py` (new) | `_emit_chamfer` cases 2 (transform-existing + edge) | add (mirrors today's `_emit_clip` source-box + top-level transform pattern) |
| `vmf_to_mapdsl.py:3824-3906` | `_emit_cutter_brush` | add `ChamferCutter` branch (subsumes Bevel + Clip branches — both forms) |
| `vmf_to_mapdsl.py:3469-3478` | stats dict | replace `'bevel'`/`'clip'` keys with `'chamfer'`; keep old keys as aliases summing into chamfer — m4 fix |
| `emitter.py:380-404` | rotated-side grid-snap exemption comment | update to mention `chamfer` |
| `ast_nodes.py` | — | **no changes** (per constraint NC4) |

---

## 15. Sync points

This document is synced to the bridge at:

```
/home/clare/aistuff/projects/MapDSL/research/bevel_clip_consolidation/design_v3.md
```

Source-of-truth local copy:

```
/home/z/my-project/scripts/bevel_clip_consolidation_design_v3.md
```

Next actions for the implementer (separate task):

1. **Phase A** (refactor): rename `bevel`/`clip_brush`/`bevel_brush` bodies to `_impl`; extract `_slice_brush`; run tests; merge.
2. **Phase B** (additive — depends on A): implement `chamfer(*args, …)` (v3 signature with internal form-detection) + `_parse_single_value` + `parse_chamfer_call` + alias wrappers (v3 positional-forwarding style) + tests; merge.
3. **Phase C** (consolidate — depends on B): replace recognizers, fix Finding #2 and #7 (using the v3 `+n·p` sign convention), reorder dispatch, complete `_emit_chamfer` (4 cases), migrate stats; merge.
4. **Phase D** (deprecate — depends on C): add `DeprecationWarning` to all 3 aliases, add `--legacy-emit` flag, migration script, docs, update gauntlet; merge.

**Phase dependency:** A → B → C → D (per M6 fix). Phase A is independently mergeable; B, C, D must be merged in order.

---

## 16. Review Disposition (v3 — maps every review issue across v1, v2, and v3 reviews to a fix)

### v1-review Critical Issues (all fixed in v2; preserved in v3)

| ID | Issue | Fix section | Approach |
|---|---|---|---|
| C1 | Infinite recursion chamfer↔aliases | §6.1, §7.1 | Rename bodies to `_impl`; `chamfer` delegates to `_impl`, not to public aliases |
| C2 | Parser-dispatch contradiction | §6.2 step 1 | A1: add `chamfer` to top-level list (181–186) only, NOT to `_MULTI_BRUSH_HELPERS` (672–678) |
| C3 | Return-type inconsistency | §6.1, §7.1 | A1: dual-mode return — `list[Side]` for `(min,max)` source, `Brush` for `Brush` source (matches `prism`) — **extended in v3 (N3) to cover ALL `(min,max)` rows, including create-and-clip and create-and-angled-chamfer** |
| C4 | kwarg parser can't parse `plane=(p) (n)` | §4.1, §4.2, §6.2 step 2, §12 | A3: drop `plane=` kwarg; positional point+normal only; single `angle=NUMBER` kwarg |
| C5 | `fn(*args, **kwargs)` raises TypeError | §6.2 step 2 | A2: dedicated `parse_chamfer_call`; other helpers unchanged |
| C6 | Finding #2 "fix" doesn't fix | §6.3, §9.4 | A4: recover `amount` from cutter AABB + plane equation, not vertex pairing — **sign convention fixed in v3 (N2)** |

### v2-review NEW Blocking Issues (fixed in v3)

| ID | Issue | Fix section | Approach |
|---|---|---|---|
| **N1** | `chamfer(source, plane_spec, …)` signature expects pre-grouped tuples, but `parse_chamfer_call` calls `fn(*resolved_args, **kwargs)` with raw positional args — user-written `chamfer(…)` syntax maps args to wrong parameters | §5.1, §6.1, §7.1 | **Redesign `chamfer(*args, keep="auto", material=None, angle=None)`** to accept raw positional args; form-detection moved **inside** `chamfer()` (based on `args[0]` type: `Coord` → create, `Brush` → transform; plane-spec arg type: `str` → edge, `Coord` → point+normal). `parse_chamfer_call` unchanged (already does `fn(*resolved_args, **kwargs)`). Alias wrappers simplified to forward positional args verbatim (no tuple construction). |
| **N2** | Amount-recovery formula has sign errors in §6.3 main pseudocode (−20.0) and §13 appendix B (180.0, 9× error); root cause = mixing `+n·p` and `−n·p` conventions | §5.2.3, §6.3 main, §6.3 cleaner note, §9.4, §13 appendix B | **Pick ONE convention: `+n·p` (positive dot product)**, matching `LogicalFace.plane_d` at vmf_to_mapdsl.py:808. Formula is `amount = (d_corner_pos − chamfer_face.plane_d) / (|n[i]| + |n[j]|)`. Verified numerically: gives 20.0 for the test case (matches `recognize_bevel` line 1564). |
| **N3** | Dispatch matrix returns `Brush` for create-and-clip (row D) and create-and-angled-chamfer (row A'); brush-block path requires `list[Side]`; `parse_brush` silently dropped `Brush` returns (no `record_error`) | §5.1 docstring, §6.1 dispatch matrix, §6.2 step 2 `parse_brush` | **(a)** `chamfer()` always returns `list[Side]` for `(min, max)` source cases (extract `.sides` from `Brush` if needed). **(b)** `parse_brush` explicitly `record_error`s when `chamfer()` returns a `Brush` (transform-existing-in-brush-block misuse), reusing `multi_brush_helper_in_brush_context` (per R6). |

### v2-review Non-Blocking Items (deferred — listed for v4 cleanup, do not block Phase B/C/D)

| ID | Issue | Status |
|---|---|---|
| N4 | §4.3 disambiguation table inconsistent with §4.2 examples (outer-paren form) | Not fixed in v3 (MINOR — design intent is clear: bare coords matching today's `bevel` syntax; §4.2 is authoritative) |
| N5 | §4.4 vs §5.1/§6.1 default `keep` value discrepancy (`"negative"` vs `"auto"`) | Not fixed in v3 (MINOR — both resolve to `"negative"` for edge form; semantic behavior identical) |
| N6 | `parse_chamfer_call`'s `self.pos -= 2` backup is fragile | Not fixed in v3 (MINOR — works correctly; cleaner refactor deferred) |
| N7 | `ChamferCutter` emit code not specified in `_emit_cutter_brush` | Not fixed in v3 (MINOR — implementer can mirror today's `BevelCutter`/`ClipCutter` branches) |
| N8 | §5.2.2 fix doesn't fully recover original box center for arbitrary-angle clips | Not fixed in v3 (MINOR, pre-existing — same as today's `recognize_clip`; documentation-only improvement) |
| R1 | `_slice_brush` extraction must preserve `keep="positive"` sign flip | Verify during Phase A implementation (non-blocking) |
| R2–R7 | Various non-blocking concerns (emitter comments, nested chamfer tests, stats dict schema, error class names) | Verify during implementation (non-blocking) |

### v1-review Major Issues (all fixed in v2; preserved in v3)

| ID | Issue | Fix section |
|---|---|---|
| M1 | Angle convention inconsistent §5.1 vs §10.6 | §4.7 (single convention: angle from face 1's normal; amount = inset on face 1) |
| M2 | source_is_box recovery wrong for transform-existing edge chamfers | §6.3, §10.7 (documented as known info loss, matches today's behavior) |
| M3 | `_parse_single_value` undefined | §6.2 step 2 (specified as new method extracted from `_parse_helper_args`) |
| M4 | `_emit_chamfer` incomplete for 2/4 cases | §6.3 (all 4 cases completed) |
| M5 | `_wrap_brush` doesn't exist | §6.3 (inlined; matches `_emit_bevel` style; no other refactor) |
| M6 | Phase independence claim wrong | §11 (A → B → C → D dependency chain) |
| M7 | Corner-clip AABB recovery bug | §5.2.2, §9.5 (corner clip = 2 adjacent axis faces; recover each from surviving opposite) |
| M8 | DeprecationWarning only on bevel | §7.1, §11 (all 3 aliases silent in B; all warn in D — per A5) |

### v1-review Minor Issues (all fixed in v2; preserved in v3)

| ID | Issue | Fix section |
|---|---|---|
| m1 | "alongside 'clip', 'bevel_brush'" claim wrong | §6.2 step 1, §14 (corrected: top-level list 181–186 alongside `'clip'`, `'prism'`, `'bevel_brush'`) |
| m2 | `_brush_to_halfspaces` non-convex claim wrong | §9.10 (documented: inconsistent orientations cause downstream `HalfspaceIntersection` failure, not `(None, None)` return) |
| m3 | Corner-check tolerance unspecified | §5.2.1 (0.1 HU for direct construction, 0.5 HU for ConvexHull output) |
| m4 | Stats dict migration underspecified | §6.7, §10.8 (38 test files impacted; eval gauntlet runner's `expect_helpers` updated in Phase D) |
| m5 | `--legacy-emit` doesn't preserve bevel_brush round-trip | §6.3, §7.2 (documented: only `chamfer` vs `bevel`/`clip` syntax differs; source-mode lossy in both) |
| m6 | Displacement faces not considered | §9.11 (documented: chamfer drops displacement; matches today's behavior) |
| m7 | Entity brushes not considered | §9.12 (documented: chamfer on entity brush loses entity context; matches today's behavior) |
| m8 | Mixed old+new syntax round-trip | §9.13 (documented: round-trip loses bevel/clip distinction by design) |

### v1-review Technical Corrections (all fixed in v2; preserved in v3)

| ID | Issue | Fix section |
|---|---|---|
| TC1 | `bevel_brush` is NOT at parser.py:672–678 | §6.2 step 1 (corrected location: 181–186) |
| TC2 | `_brush_to_halfspaces` non-convex claim wrong | §9.10 (m2) |
| TC3 | §9.5 pseudocode syntax error | §9.5 (corrected: `mx[i] = max(coords_i)`) |
| TC4 | §5.1 vs §10.6 angle contradiction | §4.7 (M1) |
| TC5 | "reserved keywords list" mislabel | §6.2 step 1 (clarified: error-recovery keyword set, not reserved words) |
| TC6 | §2.1 table omits bevel_brush's face count | §2.1 (corrected: 7 logical faces for all three helpers) |
| TC7 | §8 line-count underestimated | §8 (corrected: parser.py `~+90 / -2`; net `~+402 / -284`) |

### Reviewer Alternative Suggestions (v1-review — all adopted in v2; preserved in v3)

| ID | Suggestion | Adopted in |
|---|---|---|
| A1 | Dual-mode `chamfer` (like `prism`) | §6.1, §6.2, §7.1 |
| A2 | Dedicated `parse_chamfer_call` | §6.2 step 2 |
| A3 | Drop `plane=` kwarg, positional only | §4.1, §4.2, §12 |
| A4 | Recover amount from cutter AABB + plane eqn | §6.3, §9.4 |
| A5 | Postpone DeprecationWarning to Phase D | §7.1, §11 |

---

**End of v3 design.**
