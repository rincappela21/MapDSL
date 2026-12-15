# MapDSL v3 Audit — §14 Face References & §15 Place-On

**Task ID:** AUDIT-MAPDSL-V3
**Date:** 2025-09-14
**Auditor:** subagent (general-purpose code audit)
**Scope:** Focused audit of §14 (face/surface referencing) and §15 (place-on) — claims of full implementation in prior audits re-verified against actual code.
**Method:** Bridge-downloaded all relevant source files (`parser.py`, `face_ref.py`, `emitter.py`, `ast_nodes.py`, `scatter.py`, `brush_helpers.py`, `lexer.py`, `displacement.py`) + `design_document.md` + `MAPDSL_GUIDE.md`; read line-by-line; ran live parsing tests with `python3` to confirm behavior.

## TL;DR — Headline findings

**§14 Face References — NOT fully implemented.** Of 7 spec-required face-ref forms, **only 2.5 actually work end-to-end** (axis-alias names like `wall1.top`/`wall1.north`/`wall1.bottom`/`wall1.south`/`wall1.east`/`wall1.west`/`wall1.-x`/`wall1.-y`/`wall1.-z`, and helper-aliases parse-but-don't-resolve). The signed `+x/+y/+z` forms are broken by a lexer bug. Index `face[N]` and normal `face(normal X Y Z)` forms hang the parser in an infinite loop. Helper-aliases (`stairs1.treads`, `hollow1.inner`, `carved.cut`) parse syntactically but cannot resolve because (a) no syntax exists to name a multi-brush helper, and (b) `resolve_face_ref` returns early when the brush name doesn't exist, never reaching the alias-search code.

**§15 Place-On — Mostly works** for the 6 spec forms, but **only when the face_ref is one of the working axis-alias forms**. If the user writes `place on wall1.+x`, `place on wall1.face[2]`, `place on wall1.face(normal 0 0 1)`, or `place on stairs1.treads`, the parser fails (syntax error or infinite loop). The displacement surface placement is partial (only Z-faces handled correctly; normal hardcoded to `(0,0,1)`).

**Scatter `on` syntax — NOT supported.** `scatter "name" on brush.face { ... }` fails with `expected LBRACE (got IDENT 'on')`. Only the preset-using form (`scatter "name" using "preset" on brush.face { ... }`) supports `on`. The plain `on` syntax shown in the spec example at line 3616 of `design_document.md` (`scatter "moss" on stairs1.treads { ... }`) does not work.

**Scatter's `surface = brush.face` does NOT use the general `face_ref.py` module.** `scatter.py` has its own local `parse_face_ref` (line 67) that only supports axis-alias forms. Index, normal, and helper-alias face-refs cannot be used as scatter surfaces.

**MAPDSL_GUIDE.md is inaccurate.** It claims all 6 face-ref forms work (line 299-306), but only axis-alias and helper-alias forms parse, and helper-aliases don't actually resolve.

---

## 1. §14 Face References — Detailed findings

### 1.1 Axis-alias `wall1.top`, `wall1.north`, `wall1.bottom`, etc.

**Verdict:** ✅ **WORKS** for these forms: `top`, `bottom`, `north`, `south`, `east`, `west`, `-x`, `-y`, `-z`.

**Verdict:** ❌ **BROKEN** for these forms: `+x`, `+y`, `+z` (lexer bug).

**Evidence:**

The lexer at `/tmp/lexer.py:110-133` (`read_ident`) allows `.` inside identifiers only when followed by alnum/underscore/`+`-`-`. The branch handling continuation chars after a `.` only allows `-` (line 121: `if c == '-' and (self.peek(1).isalnum() or self.peek(1) == '_')`). It does NOT allow `+`. So `wall1.+x` is tokenized as two tokens: IDENT `wall1.` + IDENT `+x`.

Live test:
```
'wall1.top'   -> [('IDENT', 'wall1.top')]         # single token, works
'wall1.+x'    -> [('IDENT', 'wall1.'), ('IDENT', '+x')]   # TWO tokens, broken
'wall1.-x'    -> [('IDENT', 'wall1.-x')]            # single token, works (by accident)
'wall1.north' -> [('IDENT', 'wall1.north')]         # works
```

The parser (`parser.py:1010-1017`) reads only the first IDENT (`wall1.`) and calls `parse_face_ref("wall1.")` which raises `ValueError: face reference must be 'brush_name.face', got 'wall1.'`.

**End-to-end test result:** `cubemap "cm" at (0 0 64) sides = [wall_n.+x, floor.top]` emits `sides "1"` (only floor.top resolves; wall_n.+x produces stderr warnings and is silently dropped).

**Fix:** In `lexer.py:121`, change `if c == '-'` to `if c in '+-'`:

```python
# Current (broken):
elif c == '-' and (self.peek(1).isalnum() or self.peek(1) == '_'):
    chars.append(self.advance())
# Fixed:
elif c in '+-' and (self.peek(1).isalnum() or self.peek(1) == '_'):
    chars.append(self.advance())
```

### 1.2 Index `wall1.face[2]`

**Verdict:** ❌ **BROKEN** — parser enters infinite loop.

**Evidence:**

`face_ref.parse_face_ref` (`face_ref.py:119-129`) accepts the form `face[N]` as a string — but the lexer tokenizes `wall1.face[2]` as `IDENT('wall1.face')`, `LBRACKET`, `NUMBER(2)`, `RBRACKET` — four tokens, not one.

For `place on wall1.face[2] at uv(0.5 0.5)`:
- Parser reads IDENT `wall1.face` as the face_ref (parser.py:1010-1011).
- `parse_face_ref("wall1.face")` raises `ValueError: unknown face specifier 'face' in 'wall1.face'`.

For `cubemap ... sides = [wall_n.face[2], floor.top]`:
- Parser enters `parse_face_ref_list` (parser.py:1068-1090).
- Consumes `[`, reads IDENT `wall_n.face`, appends to refs.
- Peeks for comma — sees LBRACKET instead, doesn't consume.
- Loop condition: `peek().type != RBRACKET` — peek is LBRACKET, true.
- Loop body: `t = peek()` is LBRACKET, not IDENT/STRING, so neither `if` branch fires.
- After body: peek for comma — no.
- Loop again: peek is STILL LBRACKET — **infinite loop**.

**Live test:** `cubemap "cm" at (0 0 64) sides = [wall_n.face[2], floor.top]` → 10-second timeout (CPU at 100%).

**Fix:** Two changes needed.
1. In `parser.py:parse_face_ref_list`, after appending an IDENT, check if the next token is `[` and consume `[`, `NUMBER`, `]` to extend the ref string. Similarly for `(`...`)`.
2. In `parser.py:parse_place_on`, after reading the IDENT face_ref, check if the next token is `[` or `(` and consume the rest of the face-ref.

A cleaner fix would be to add a dedicated `parse_face_ref_token` method that reads an IDENT plus optional `[N]` or `(normal ...)` suffix and returns the assembled face-ref string.

### 1.3 Normal `wall1.face(normal 0 0 1)`

**Verdict:** ❌ **BROKEN** — same root cause as §1.2.

**Evidence:** `parse_face_ref` accepts the string form, but the lexer breaks `wall1.face(normal 0 0 1)` into 7 tokens: IDENT(`wall1.face`), LPAREN, IDENT(`normal`), NUMBER(`0`), NUMBER(`0`), NUMBER(`1`), RPAREN.

For `place on wall1.face(normal 0 0 1) at uv(0.5 0.5)`:
- Parser reads IDENT `wall1.face` as the face_ref.
- `parse_face_ref("wall1.face")` raises ValueError.
- Parser fails.

For `cubemap ... sides = [wall_n.face(normal 0 0 1)]`:
- `parse_face_ref_list` enters infinite loop (LPAREN triggers same bug as LBRACKET).

**Live test:** `cubemap "cm" at (0 0 64) sides = [wall_n.face(normal 0 0 1)]` → 10-second timeout (CPU at 100%).

**Fix:** Same as §1.2 — teach `parse_face_ref_list` and `parse_place_on` to consume the `(normal ...)` suffix.

### 1.4 Helper-aliases `stairs1.treads`, `stairs1.risers`, `stairs1.sides`, `hollow1.inner`, `hollow1.outer`, `carved_room.cut`, `carved_room.shell`

**Verdict:** ⚠️ **PARTIAL** — parses syntactically, but **resolution always fails** because:
- (a) No syntax exists to name a multi-brush helper. The parser at `parser.py:164-172` accepts `stairs(...)` as a bare top-level call but does NOT accept `stairs "stairs1" (...)` or `stairs1 = stairs(...)`. The stairs helper internally creates brushes named `step_0`, `step_1`, ... (`brush_helpers.py:331`) — none of which match the user-supplied reference name.
- (b) `resolve_face_ref` (`face_ref.py:221-227`) calls `find_brush_by_name(brushes, "stairs1")` first; if that returns None (which it always does for stairs), the function returns `(None, [], warnings)` and never reaches the alias-resolution code at lines 297-323.
- (c) The alias-resolution code at lines 297-323 doesn't actually filter by `brush_name` — it would search ALL brushes for any side with `_helper_alias == alias_name`. The comment at line 305-310 claims to filter by name prefix, but the implementation does not.

**Live test:** `cubemap "cm" at (0 0 64) sides = [stairs1.treads]` (with `stairs(256, 128, 4, "n")` declared) emits `sides ""` (empty string) and prints to stderr: `face_ref: brush 'stairs1' not found in emitted solids (was it named?)`.

**Evidence — code path:**

`brush_helpers.py:325-329` correctly tags sides:
```python
step_sides[0]._helper_alias = "treads"       # TOP
step_sides[riser_idx]._helper_alias = "risers"  # front face
for si in side_indices:
    step_sides[si]._helper_alias = "sides"   # left/right caps
```

But `face_ref.py:218-227` returns early when brush not found:
```python
brush = find_brush_by_name(brushes, ref.brush_name)  # returns None for "stairs1"
if brush is None:
    warnings.append(f"...brush {ref.brush_name!r} is not defined.")
    return None, [], warnings   # ← returns before reaching alias branch
```

And `face_ref.py:297-323` alias branch is unreachable AND doesn't filter by name:
```python
if ref.kind == "alias":
    alias_name = ref.value
    tagged_sides = []
    # Comment says "search brushes whose name starts with the ref's
    # brush_name prefix" — but the loop doesn't check brush names at all.
    for b in brushes:
        for side in b.sides:
            if hasattr(side, '_helper_alias') and side._helper_alias == alias_name:
                tagged_sides.append(side)
```

If two `stairs()` calls existed in the same file, `stairs1.treads` and `stairs2.treads` would both return the same combined list of treads from BOTH stairs.

**Fix:** Three changes needed.

1. **Parser:** Add a naming syntax for multi-brush helpers. Either:
   - `stairs "stairs1" (256, 128, 4, "n")` (string name before parens), or
   - `stairs1 = stairs(256, 128, 4, "n")` (assignment form), or
   - `stairs(256, 128, 4, "n") as "stairs1"` (trailing `as` clause).

2. **brush_helpers.py:** When a name is provided, prefix each emitted brush's name: `Brush(name=f"{user_name}_step_{i}", ...)` instead of `Brush(name=f"step_{i}", ...)`.

3. **face_ref.py:resolve_face_ref:** For `kind == "alias"`, don't return early if `find_brush_by_name` fails. Instead, search brushes whose name starts with `ref.brush_name + "_"` for sides tagged with `_helper_alias == alias_name`. Move the alias branch BEFORE the `find_brush_by_name` call, or only call `find_brush_by_name` for non-alias refs.

### 1.5 `env_cubemap { sides = [...] }` resolution

**Verdict:** ⚠️ **PARTIAL** — works only for axis-alias face-refs. Index and normal forms hang the parser (see §1.2, §1.3). Helper-alias forms silently emit empty `sides=""` (see §1.4).

**Evidence — code path that DOES work:**

Parser (`parser.py:976-977, 1119-1124`) correctly recognizes `sides = [...]` in both the long-form entity and the `cubemap at (...)` shortcut, calls `parse_face_ref_list` which builds the `__faceref_list__ref1,ref2,...` string. Emitter (`emitter.py:412-414, 454-507`) recognizes the prefix, calls `parse_face_ref` + `resolve_face_ref` for each ref, joins resolved side_ids into a space-separated string.

**Live test:** `cubemap "room_cm" at (0 0 64) sides = [wall_n.top, floor.top] size = 0` emits `"sides" "7 1"` — both face-refs resolved correctly to integer side IDs.

**Live test (failure):** `cubemap "cm" at (0 0 64) sides = [wall_n.+x, floor.top]` emits `"sides" "1"` and prints to stderr: `face_ref: face reference must be 'brush_name.face', got 'wall_n.'` then `face_ref: face reference must be 'brush_name.face', got '+x'` (two errors, because the lexer split `wall_n.+x` into two tokens, and each is passed to `parse_face_ref` separately).

### 1.6 `cubemap at (...)` shortcut

**Verdict:** ✅ **WORKS** for the basic form. The shortcut syntax `cubemap "name"? at (x y z) [sides = [...]] [size = N]` is parsed at `parser.py:1092-1141` and expanded into a full `entity "name" env_cubemap { origin = ...; sides = ...; cubemapsize = N }`. Side-ref resolution inherits the same limitations as §1.5.

**Live test:** `cubemap at (0 0 64)` emits a valid env_cubemap entity. `cubemap "room_cm" at (0 0 64) sides = [wall_n.top, floor.top] size = 0` correctly resolves both face-refs.

### 1.7 Scatter `surface = brush.face`

**Verdict:** ⚠️ **PARTIAL** — scatter uses its OWN local `parse_face_ref` (scatter.py:67-84) instead of the general `face_ref.py:parse_face_ref`. The local version ONLY supports axis-alias forms (`top`, `bottom`, `+x`, `-x`, `+y`, `-y`, `+z`, `-z`, `east`, `west`, `north`, `south`). Index, normal, and helper-alias forms all raise `ValueError: unknown face selector`.

**Evidence — scatter.py:67-84:**
```python
def parse_face_ref(ref: str) -> tuple[str, tuple[float, float, float]]:
    """Parse a face reference like "terrain1.top" or "floor.+z".
    Returns (brush_name, target_normal)."""
    if "." not in ref:
        raise ValueError(...)
    brush_name, _, face_name = ref.rpartition(".")
    face_name_lower = face_name.lower()
    if face_name_lower not in _FACE_SELECTORS:
        raise ValueError(
            f"unknown face selector {face_name!r} in {ref!r}; "
            f"valid: {', '.join(sorted(_FACE_SELECTORS))}"
        )
    return brush_name, _FACE_SELECTORS[face_name_lower]
```

`_FACE_SELECTORS` (scatter.py:48-64) only contains axis-alias entries. No `face[N]`, no `face(normal ...)`, no helper-aliases.

Additionally, the surface value is read by `parse_value` (parser.py:356-374) which reads only ONE IDENT token. So `surface = floor1.+x` parses `floor1.` as the value (because the lexer splits it), then chokes on the second `+x` token.

**Live tests:**
- `scatter "x" { surface = floor1.top ... }` → ✅ works
- `scatter "x" { surface = floor1.+x ... }` → ❌ `Parse error at line 1:37: expected 'item', 'exclude', 'align', or scatter attribute in scatter block (got IDENT '+x')`
- `scatter "x" { surface = floor1.face[2] ... }` → ❌ `Parse error at line 1:41: expected 'item', 'exclude', 'align', or scatter attribute in scatter block (got LBRACKET '[')`
- `scatter "x" { surface = stairs1.treads ... }` → ✅ parses OK, but scatter.py's local parse_face_ref raises `ValueError: unknown face selector 'treads'` at emit time → `scatter 'x': unknown face selector 'treads' in 'stairs1.treads'` warning, no entities emitted.

**Fix:** Replace `scatter.py`'s local `parse_face_ref` with the general `face_ref.parse_face_ref` + `face_ref.resolve_face_ref`. Also fix the parser's `parse_value` to handle multi-token face-refs in `surface = ...` context (or special-case `surface` to use a dedicated face-ref parser like the `sides =` case).

### 1.8 The `on` syntax for scatter — `scatter "name" on brush.face { }`

**Verdict:** ❌ **NOT SUPPORTED.** The spec shows this form as an example at `design_document.md:3616` (`scatter "moss" on stairs1.treads { ... }`), but the parser only supports `scatter "name" using "preset" on brush.face { ... }` (preset form) and `scatter "name" { surface = ... }` (attr form).

**Evidence — parser.py:1748-1760:**
```python
def parse_scatter(self) -> Scatter:
    self.expect(TokenType.IDENT, 'scatter')
    name = self.expect(TokenType.STRING).value

    # Check for "using" preset syntax: scatter "name" using "forest" on brush.face { }
    preset_name = None
    preset_surface = None
    if self.peek().type == TokenType.IDENT and self.peek().value == 'using':
        self.advance()
        preset_name = self.expect(TokenType.STRING).value
        self.expect(TokenType.IDENT, 'on')
        preset_surface = self.expect(TokenType.IDENT).value

    self.expect(TokenType.LBRACE)
```

After reading the string name, the parser checks for `'using'`. If absent, it expects LBRACE. If the user writes `scatter "debris" on floor1.top { ... }`, the parser sees IDENT `on` where it expects LBRACE and fails.

**Live test:** `scatter "debris" on floor1.top { density = 0.25 }` → `Parse error at line 1:18: expected LBRACE (got IDENT 'on')`.

**Fix:** After the optional `using` block, also check for a bare `on` clause:

```python
# After optional 'using' preset block:
on_surface = None
if self.peek().type == TokenType.IDENT and self.peek().value == 'on':
    self.advance()
    on_surface = self.expect(TokenType.IDENT).value
    # Also handle multi-token face-refs here (face[N], face(normal ...))
    if self.peek().type == TokenType.LBRACKET:
        # consume [N]
        ...
    elif self.peek().type == TokenType.LPAREN:
        # consume (normal ...)
        ...

if on_surface:
    sc.surface = on_surface

self.expect(TokenType.LBRACE)
```

Note: this also requires the lexer/parser face-ref fixes from §1.2/§1.3 to fully work for index/normal forms.

---

## 2. §15 Place-On — Detailed findings

### 2.1 `place on <face_ref> at uv(u v)`

**Verdict:** ✅ **WORKS** when face_ref is an axis-alias form. ❌ BROKEN for `+x/+y/+z`, `face[N]`, `face(normal ...)`, helper-aliases (same limitations as §14).

**Evidence:** `parse_place_on` (parser.py:990-1066) parses the structure correctly. `compute_uv_placement` (face_ref.py:337-384) computes the world position by interpolating between min/max of the face's 3 plane points projected onto the dominant plane.

**Live tests:**
- `place on wall1.top at uv(0.5 0.5)` → ✅ `kind=uv, val=(0.5, 0.5, 0.0)`
- `place on wall1.+x at uv(0.5 0.5)` → ❌ `face reference must be 'brush_name.face', got 'wall1.'`
- `place on wall1.face[2] at uv(0.5 0.5)` → ❌ `unknown face specifier 'face' in 'wall1.face'`
- `place on wall1.face(normal 0 0 1) at uv(0.5 0.5)` → ❌ same as face[2]

**Caveat:** The compute_uv_placement function uses the face's 3 plane points (Side.plane.p1, p2, p3) which for a box brush are 3 corners of a quad face — not all 4 corners. The min/max bounding box approach gives a correct AABB but the UV interpolation is approximate, not exact per the spec's uaxis/vaxis-based formula (`face_ref.py:377-379` uses min/max of the 3 plane points, not the proper UV-axis projection in §15.2).

### 2.2 `place on <face_ref> at world(x y z)`

**Verdict:** ✅ **WORKS** when face_ref is an axis-alias form. Same face-ref limitations apply.

**Evidence:** `compute_world_placement` (face_ref.py:387-421) projects the point onto the face plane if more than 0.1 HU off, prints a warning. End-to-end test with `place on wall_n.top at uv(0.5 0.5)` correctly places the entity at the resolved face position.

### 2.3 `place on <face_ref> at bary(c1 c2 c3)`

**Verdict:** ✅ **WORKS** when face_ref is an axis-alias form. Same face-ref limitations apply.

**Evidence:** `compute_bary_placement` (face_ref.py:424-443) interpolates `c1*V1 + c2*V2 + c3*V3`. The spec says barycentric coords must sum to 1.0 (±1e-6), but the parser does NOT validate this — it just stores the values. The emitter does not emit a `barycentric_sum_mismatch` error per §15.8.

**Live test:** `place on wall1.top at bary(0.5 0.3 0.2)` → ✅ `kind=bary, val=(0.5, 0.3, 0.2)` (note: sums to 1.0, OK).

**Missing:** No validation that `c1+c2+c3 ≈ 1.0`. Should add a check in `parse_place_on` or `_apply_place_on` to emit the `barycentric_sum_mismatch` error per spec §15.8.

### 2.4 `align to normal [tilt N]`

**Verdict:** ✅ **WORKS.**

**Evidence:** `parse_place_on` (parser.py:1043-1051) handles both `align to normal` and `align to normal tilt N`. `normal_to_angles` (face_ref.py:446-464) computes (pitch, yaw, roll) per spec §15.5 formula. The emitter (`emitter.py:594-613`) sets the `angles` KV. Random tilt uses `entity_id * 31` as seed — deterministic per entity but doesn't honor the enclosing scatter's seed or the file's global seed (spec §15.6 says it should).

**Live tests:**
- `place on wall1.top at uv(0.5 0.5) align to normal` → ✅ `align=True, tilt=0.0`
- `place on wall1.top at uv(0.5 0.5) align to normal tilt 15` → ✅ `align=True, tilt=15.0`

**Minor issue:** `normal_to_angles` uses `roll = 0.0` always (face_ref.py:463). For non-axis-aligned faces, the spec mentions a "forward hint" should determine roll (§15.5). Not implemented.

**Minor issue:** Per spec §15.6, the random tilt seed should come from the enclosing scatter's `seed` or the file's global seed. The emitter uses `entity_id * 31` instead — deterministic but not respecting the user's seed choice. No `placement_no_seed` info message is emitted.

### 2.5 `offset N` or `offset (x y z)`

**Verdict:** ✅ **WORKS.**

**Evidence:** `parse_place_on` (parser.py:1054-1064) handles both scalar (`offset 4`) and triple (`offset (1 2 3)`) forms, setting `offset_is_scalar` accordingly. The emitter (`emitter.py:572-580`) applies the offset along the face normal (scalar) or as a world triple.

**Live tests:**
- `place on wall1.top at uv(0.5 0.5) offset 4` → ✅ `offset=4.0, offset_is_scalar=True`
- `place on wall1.top at uv(0.5 0.5) offset (1 2 3)` → ✅ `offset=(1.0, 2.0, 3.0), offset_is_scalar=False`

### 2.6 Displacement surface placement — `place on terrain.top at world(x y z)`

**Verdict:** ⚠️ **PARTIAL.**

**Evidence:** The emitter (`emitter.py:550-556`) checks for displacement data via `_find_displacement_for_face` (line 766-776). If found AND `placement_kind == "world"`, calls `_displacement_placement` (line 778-887) which bilinearly interpolates the displacement's `distances` grid at the requested world XY.

**Issues with `_displacement_placement`:**

1. **Only Z-faces handled correctly.** For a +Z-face (top), `world_a = x`, `world_b = y` (correct). For +X-face: `world_b = 0` hardcoded (line 839). For +Y-face: `world_b = 0` hardcoded (line 843). Cliff-face displacements won't work.

2. **Normal hardcoded to `(0, 0, 1)`.** Line 886: `normal = (0, 0, 1)  # Simplified — could compute from grid normals`. The spec §15.4 step 7 says: `world_pos = lerp(...) + interpolated_normal * offset`. The current code uses `(0, 0, 1)` as the normal, so `offset N` always offsets in world Z, not along the actual surface normal. This means `align to normal` won't actually align to the slope.

3. **`_find_displacement_for_face` doesn't verify the side matches.** It returns ANY displacement whose `base_brush_name` or `name` matches `brush_name`, without checking whether the displacement is actually on the resolved face. For a brush with displacements on multiple faces (rare but possible), this would return the wrong one.

**End-to-end:** Prior worklog entry (DISPLACEMENT-RENDERING + #10 + #6) claims: "Verified: `place on terrain.top at world(0 0 0)` correctly places prop at z=71.7 (base 8 + peak displacement ~64)." This is accurate for the Z-face case, but the normal-vector issue means `align to normal` is wrong, and non-Z displacements are broken.

**Fix:** In `_displacement_placement`, compute the interpolated normal from `disp.normals_rows` (if present), defaulting to the face's outward normal. Handle X-face and Y-face displacements correctly by computing `world_b` from the appropriate coordinate.

---

## 3. Specific "on" syntax check

**Does `scatter "name" on brush.face { }` work?**

❌ **NO.** Direct parser test:

```
scatter "debris" on floor1.top { density = 0.25 }
→ Parse error at line 1:18: expected LBRACE (got IDENT 'on')
```

**What's needed to make it work:**

1. **Parser change** (`parser.py:parse_scatter`, around line 1758): after the optional `using` preset block, also check for a bare `on <face_ref>` clause. If present, set `sc.surface = <face_ref>`.

2. **Multi-token face-ref handling**: if the user writes `scatter "x" on wall1.face[2] { ... }`, the parser must consume `wall1.face`, `[`, `2`, `]` as a single face-ref. This requires the same fix as §1.2 — a dedicated `parse_face_ref_token` method.

3. **Helper-alias resolution** (per §1.4): if the user writes `scatter "x" on stairs1.treads { ... }`, the surface should resolve to a LIST of faces, and the scatter should distribute items across all of them. The current `expand_scatter` (scatter.py:377-548) assumes a single face — it would need to be refactored to iterate over multiple faces (sum their AABBs, place items proportionally).

4. **scatter.py's local parse_face_ref** must be replaced with the general `face_ref.parse_face_ref` + `resolve_face_ref` (per §1.7).

---

## 4. Guide accuracy — MAPDSL_GUIDE.md

**Verdict:** ⚠️ **INACCURATE.** The guide overstates what's implemented.

### 4.1 Section 8 "Face References & Place-On" claims

| Guide claim (line 299-306) | Reality |
|---|---|
| `wall1.top` works | ✅ True |
| `wall1.+x` works | ❌ **FALSE** — lexer bug breaks this |
| `wall1.north` works | ✅ True |
| `wall1.face[2]` works | ❌ **FALSE** — parser infinite loop |
| `wall1.face(normal 0 0 1)` works | ❌ **FALSE** — parser infinite loop |
| `stairs1.treads` works | ⚠️ **MISLEADING** — parses but never resolves; no syntax to name a stairs helper |

### 4.2 Section 6 "Scatter System" claims

The guide example at line 244 uses `surface = floor1.top` — this works (axis-alias form). The guide does NOT show `surface = floor1.+x` or `surface = floor1.face[2]` examples, so it doesn't actively mislead here. But it also doesn't warn the user that non-axis-alias forms don't work in scatter.

### 4.3 Section 8 "Place-On" examples

Guide line 311-322 shows:
```
place on wall_n.south at uv(0.5 0.5)
place on terrain.top at world(128 96 0)
```
Both work. ✅

Guide line 332 shows:
```
cubemap "room_cm" at (0 0 64) sides = [wall_n.south, wall_s.north, floor.top, ceiling.bottom] size = 0
```
All four refs are axis-alias forms — this works. ✅

### 4.4 Section 19 "Known Limitations"

The guide does NOT list any of the following gaps:
- `+x/+y/+z` face-refs broken (lexer bug)
- `face[N]` face-refs broken (parser infinite loop)
- `face(normal ...)` face-refs broken (parser infinite loop)
- Helper-aliases (`stairs1.treads`, etc.) don't resolve
- `scatter "name" on brush.face { }` syntax not supported
- Scatter `surface = ...` doesn't support index/normal/helper-alias forms
- Displacement placement uses hardcoded `(0, 0, 1)` normal (not the actual surface normal)
- Barycentric placement doesn't validate that coords sum to 1.0

These should all be added to §19 Known Limitations, or the underlying bugs should be fixed.

---

## 5. Gaps found — prioritized fix list

### Priority 1 — Parser hangs / silent failures (BLOCKING)

| # | Issue | File:line | Fix |
|---|---|---|---|
| G1 | `parse_face_ref_list` infinite loop on `wall_n.face[2]` | parser.py:1077-1090 | After appending an IDENT, check for trailing `[N]` or `(normal ...)` and consume it as part of the ref string. |
| G2 | `parse_face_ref_list` infinite loop on `wall_n.face(normal 0 0 1)` | parser.py:1077-1090 | Same fix as G1. |
| G3 | `parse_place_on` reads `wall1.face` instead of `wall1.face[2]` | parser.py:1010-1011 | After reading the IDENT face_ref, check for trailing `[N]` or `(normal ...)` and consume it. |
| G4 | Helper-alias refs silently emit empty `sides=""` for `cubemap` / `env_cubemap.sides` | emitter.py:484-488 | Should be a hard error, not a silent drop. |
| G5 | Helper-alias refs silently produce empty scatter (no entities) for `scatter ... surface = stairs1.treads` | scatter.py:423-426 | Should be a hard error if the alias can't resolve. |

### Priority 2 — Spec features claimed but not working

| # | Issue | File:line | Fix |
|---|---|---|---|
| G6 | Lexer splits `wall1.+x` into `wall1.` + `+x` | lexer.py:121 | Change `if c == '-'` to `if c in '+-'`. One-character fix. |
| G7 | No syntax to name multi-brush helpers (`stairs "stairs1" (...)`) | parser.py:164-172, 716-761 | Add a naming form before parens. Prefix emitted brush names with the user name. |
| G8 | `resolve_face_ref` returns early for alias refs when brush name doesn't exist | face_ref.py:221-227 | For `kind == "alias"`, skip the `find_brush_by_name` check and search by name prefix. |
| G9 | Alias resolution searches ALL brushes, doesn't filter by name prefix | face_ref.py:311-314 | Filter `b.name.startswith(ref.brush_name + "_")` before scanning sides. |
| G10 | `scatter "name" on brush.face { }` syntax not supported | parser.py:1758 | Add a check for bare `on` after the optional `using` block. |
| G11 | Scatter's local `parse_face_ref` (scatter.py:67-84) only supports axis-aliases | scatter.py:67-84 | Replace with `face_ref.parse_face_ref` + `face_ref.resolve_face_ref`. |
| G12 | `parse_value` reads only one IDENT — `surface = floor1.+x` fails | parser.py:356-374 | For `surface` key in scatter, use a dedicated face-ref parser (like `sides` does in entity blocks). |

### Priority 3 — Implementation quality / spec adherence

| # | Issue | File:line | Fix |
|---|---|---|---|
| G13 | `compute_uv_placement` uses 3 plane points (triangle), not 4 corners + uaxis/vaxis | face_ref.py:354-384 | Per spec §15.2, compute UV from the face's texture uaxis/vaxis. |
| G14 | Barycentric placement doesn't validate `c1+c2+c3 ≈ 1.0` | parser.py:1029-1033 or emitter.py:563-565 | Add validation, emit `barycentric_sum_mismatch` error per spec §15.8. |
| G15 | `align to normal tilt N` doesn't use enclosing scatter's seed or file's global seed | emitter.py:600 | Per spec §15.6, use scatter seed or file seed; emit `placement_no_seed` info if none. |
| G16 | `normal_to_angles` always sets `roll = 0.0` | face_ref.py:463 | Per spec §15.5, use a "forward hint" (projection of world +X onto face plane) for non-axis-aligned faces. |
| G17 | `_displacement_placement` only handles Z-faces correctly | emitter.py:832-843 | Implement world_b for X-face and Y-face displacements. |
| G18 | `_displacement_placement` uses hardcoded normal `(0, 0, 1)` | emitter.py:886 | Interpolate the displacement's `normals` grid at the requested world XY. |
| G19 | `_find_displacement_for_face` doesn't verify the displacement is on the resolved side | emitter.py:766-776 | Match by face_selector against the resolved side's normal, not just by brush_name. |
| G20 | MAPDSL_GUIDE.md §8 overstates face-ref support | MAPDSL_GUIDE.md:299-306 | Either fix the bugs or document the limitations in §19. |

---

## 6. Methodology / verification commands

All findings were verified by running live Python tests against the actual downloaded source. Key test scripts used:

```bash
# Test 1: lexer tokenization of face-ref forms
python3 -c "from lexer import lex; print(lex('wall1.+x'))"
# → [IDENT('wall1.'), IDENT('+x'), EOF]  (BROKEN: should be single token)

# Test 2: parse_place_on with various face-refs
python3 -c "
from parser import Parser; from lexer import lex
for src in ['place on wall1.top at uv(0.5 0.5)',
            'place on wall1.+x at uv(0.5 0.5)',
            'place on wall1.face[2] at uv(0.5 0.5)',
            'place on wall1.face(normal 0 0 1) at uv(0.5 0.5)',
            'place on stairs1.treads at uv(0.5 0.5)']:
    try: Parser(lex(src)).parse_place_on(); print('OK:', src)
    except Exception as e: print('FAIL:', src, '→', str(e)[:80])
"
# → Only wall1.top and stairs1.treads parse; rest fail.

# Test 3: cubemap sides resolution (end-to-end)
python3 -c "
src = 'mapdsl v1\ngrid=16\nbrush \"floor\" { box((-128 -128 0),(128 128 8)) }\nbrush \"wall_n\" { box((-128 128 0),(128 144 128)) }\ncubemap \"cm\" at (0 0 64) sides = [wall_n.top, floor.top] size = 0'
from parser import Parser; from lexer import lex; from emitter import VMFEmitter
m = Parser(lex(src)).parse()
print(VMFEmitter(m).emit(m))" 2>&1 | grep '"sides"'
# → "sides" "7 1"  (both refs resolved)

# Test 4: scatter 'on' syntax
python3 -c "
from parser import Parser; from lexer import lex
Parser(lex('scatter \"x\" on floor1.top { density = 0.25 }')).parse_scatter()"
# → SyntaxError: expected LBRACE (got IDENT 'on')

# Test 5: cubemap with face[2] hangs (10s timeout)
python3 -c "
import signal; signal.signal(signal.SIGALRM, lambda *a: (_ for _ in ()).throw(TimeoutError()))
signal.alarm(10)
from parser import Parser; from lexer import lex
src = '...sides = [wall_n.face[2]]...'
Parser(lex(src)).parse_cubemap_shortcut()"
# → TimeoutError (infinite loop in parse_face_ref_list)
```

---

## 7. Conclusion

The previous audits (v1, v2) and the v3 worklog entry claim §14 and §15 are implemented. The reality:

- **§14 Face References:** Of the 7 spec-required forms, **only axis-alias names (top/bottom/north/south/east/west/-x/-y/-z) work end-to-end**. Signed `+x/+y/+z` forms are broken by a one-character lexer bug. Index `face[N]` and normal `face(normal ...)` forms cause parser infinite loops. Helper-aliases (`stairs1.treads` etc.) parse syntactically but cannot resolve because no syntax exists to name a multi-brush helper, AND the resolution code returns early before reaching the alias branch.

- **§15 Place-On:** The 6 placement forms (uv/world/bary × align/offset) work correctly when the face_ref is an axis-alias. The placement math (`compute_uv_placement`, `compute_world_placement`, `compute_bary_placement`, `normal_to_angles`) is correct. Displacement surface placement is partial (only Z-faces, hardcoded normal). Barycentric validation missing.

- **Scatter `on` syntax:** Not supported. `scatter "name" on brush.face { }` fails to parse.

- **Scatter's face-ref handling:** Uses its own local axis-alias-only parser instead of the general `face_ref.py` module. Index/normal/helper-alias forms don't work as scatter surfaces.

- **Guide accuracy:** MAPDSL_GUIDE.md §8 overstates face-ref support. The 4 forms the guide's examples actually use (`top`, `south`, `north`, `bottom`) all work, so the guide's examples run correctly — but the syntax table at line 299-306 lists `+x`, `face[2]`, `face(normal ...)`, and `stairs1.treads` as supported, which is misleading.

**Top 5 fixes by user impact:**
1. **G6** — One-character lexer fix (`if c == '-'` → `if c in '+-'`) to make `+x/+y/+z` face-refs work.
2. **G1+G2+G3** — Teach parser to consume `[N]` and `(normal ...)` suffixes in face-ref contexts (fixes infinite loops + makes index/normal forms work).
3. **G7+G8+G9** — Add naming syntax for multi-brush helpers + fix `resolve_face_ref` to actually search for tagged sides (makes `stairs1.treads` etc. work).
4. **G10** — Add `scatter "name" on brush.face { }` parser support (matches spec example).
5. **G11+G12** — Replace scatter's local face-ref parser with the general one; teach `parse_value` to handle multi-token face-refs in `surface = ...` context.

These 5 fixes would bring §14 and §15 to actual full implementation matching the spec.

— end of audit —
