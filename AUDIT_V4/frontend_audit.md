# MapDSL Frontend Audit (Lexer + AST + Parser)

**Task ID:** AUDIT-V4-A
**Agent:** code-auditor-frontend
**Scope:** `lexer.py` (208 LOC) + `ast_nodes.py` (450 LOC) + `parser.py` (2371 LOC) = 3029 LOC reviewed line-by-line.

## Executive Summary

- **Total LOC reviewed:** 3029
- **Bugs found:** 28 (HIGH: 11, MEDIUM: 17)
- **Dead code instances:** 9
- **Bloat / duplication hotspots:** 11
- **Inconsistencies:** 12
- **Spec/implementation mismatches:** 7
- **Maintainability issues:** 10

**Headline critical findings (all verified with live tests):**

1. **Infinite loops (4 separate sites).** `_parse_helper_args`, `parse_spawnflags_expr` (legacy list), `_parse_preview_decl` (views list), and both prefab/instance `params { }` blocks hang forever on a stray NUMBER, LBRACE, or any token not in their `if` chain. Each lacks a defensive `else: self.advance()` / `else: break`. Confirmed via `timeout 5 python3` → exit 124.
2. **Multi-brush helpers silently flatten inside `brush { }`.** `parse_brush`'s guard at parser.py:550 only catches `stairs`/`hollow`. The other 11 multi-brush / transform helpers (`arch`, `revolve`, `subtract`, `intersect`, `union`, `hull`, `array`, `mirror`, `translate`, `rotate`, `scale`) leak through to `parse_helper_call`, which either flattens all sides into one giant invalid brush (verified: `arch(...)` inside `brush { }` produces a single 48-sided brush, 0 errors) or crashes with `TypeError: 'Brush' object is not iterable` (verified: `translate(ref("w"), 0, 0, 64)` inside `brush { }`).
3. **`parse_coord` implicit-addition bug.** `origin = ($w 5 0)` parses as `(15, 0, 0)` (var+5) instead of `(10, 5, 0)` (var, 5, 0). The `elif self.peek().type == NUMBER:` branch at parser.py:414 silently treats a bare number after `$var` as additive. `_parse_coord_with_arith` does NOT have this bug — the two coord parsers disagree.
4. **`parse_cordon` legacy block ignores `active = false`.** The `active` local variable is parsed but never propagated; `return Cordon(mins, maxs, active=True)` hardcodes `True` (parser.py:1651). Verified: `cordon { active = false }` produces `cordon.active == True`.
5. **`parse_cordon` legacy block rejects `mins = (...)`** even though MAPDSL_GUIDE.md §15 documents that exact form. The parser expects `mins (...)` without the `=`. Verified: `cordon { mins = (...) }` → `expected LPAREN (got EQUALS)`.
6. **`parse_place_on` and `parse_scatter`'s `on` surface syntax only consume one IDENT.** `place on w.face[2]` and `scatter "s" on w.face[2]` both fail because the parser doesn't consume the `[N]` / `(normal ...)` suffix. The lexer produces `w.face` as one IDENT, then leaves `[` `2` `]` as orphan tokens. Only axis-alias forms (`wall1.top`, `wall1.+x`) work — 4 of 6 documented face-ref forms are broken in these two contexts.
7. **Preset-not-found is silent.** `scatter "s" using "nonexistent_preset" on terrain.top { }` produces 0 errors. The parser skips preset copying without recording anything (parser.py:1827).
8. **`parse_color_value` silently drops invalid hex lengths.** `color #FF` (length 2) consumes the `#FF` IDENT, falls through every if-branch, and misparses the rest of the line. Verified: produces a misleading "unexpected token at top level: NUMBER '200'" error instead of "invalid hex color".
9. **`parse_face_override` is a layering violation.** The parser does `from emitter import VMFEmitter` and calls 3 emitter methods (`compute_brush_center`, `fix_winding`, `compute_normal`) at parse time, mutating `Side` objects during parsing.
10. **`parse_face_override` silently drops overrides when sides don't exist yet.** `face +z { mat = "brick" }` placed BEFORE `box(...)` is silently lost (the for-loop iterates an empty `brush.sides`). Verified.
11. **`_resolve_spawnflags` silently skips typos.** `spawnflags = StartsOpn | Toggle` (typo) produces `spawnflags = 32` (only Toggle) with 0 errors. The `except ValueError: pass` at parser.py:1591 swallows unknown flag names without recording a warning.

---

## Critical Bugs (HIGH — silent failures, infinite loops, wrong output)

### BUG-FE-001: `_parse_helper_args` infinite-loops on unexpected tokens
- **File:** parser.py:590-635
- **Description:** The while loop checks for `RPAREN`/`EOF` exit, then dispatches on `LPAREN`/`NUMBER`/`STRING`/`LBRACKET`/`IDENT`. None of these match LBRACE, RBRACE, EQUALS, COLON, ARROW, etc. The trailing `if self.peek().type == TokenType.COMMA: self.advance()` only fires on COMMA. Any other token leaves `peek` unchanged → infinite loop.
- **Trigger:** `box({ invalid })` (LBRACE inside helper args), or any helper call with a stray non-arg token.
- **Impact:** Parser hangs at 100% CPU. Must be killed externally.
- **Verified:** `timeout 5 python3 -c "...box({ invalid })..."` → exit 124.
- **Suggested fix:** Add `else: self.advance()` after the COMMA check, or wrap the dispatch in `else: self.error(...)`.

### BUG-FE-002: `parse_spawnflags_expr` legacy list infinite-loops on non-IDENT/COMMA tokens
- **File:** parser.py:1497-1507
- **Description:**
  ```python
  while self.peek().type != TokenType.RBRACKET:
      if self.peek().type == TokenType.IDENT:
          flags.append(self.advance().value)
      if self.peek().type == TokenType.COMMA:
          self.advance()
  ```
  No `else` branch. A NUMBER, STRING, or any non-IDENT/COMMA/RBRACKET token leaves peek unchanged.
- **Trigger:** `spawnflags = [StartsOpen, 32 Toggle]` (stray number).
- **Impact:** Parser hangs.
- **Verified:** `timeout 5` → exit 124.
- **Suggested fix:** Add `else: self.advance()` or `else: self.error("expected flag name or ','")`.

### BUG-FE-003: `_parse_preview_decl` views list infinite-loops
- **File:** parser.py:1726-1735
- **Description:** Same pattern as BUG-FE-002. `views = [top, 32 perspective]` hangs.
- **Trigger:** Any non-IDENT/COMMA token inside `views = [...]`.
- **Verified:** `timeout 5` → exit 124.
- **Suggested fix:** Add `else: self.advance()`.

### BUG-FE-004: `_parse_prefab` and `_parse_instance` params blocks infinite-loop
- **File:** parser.py:2284-2300 (prefab params), parser.py:2346-2358 (instance params)
- **Description:**
  ```python
  while self.peek().type != TokenType.RBRACE:
      if self.peek().type == TokenType.IDENT:
          param_name = self.advance().value
          self.expect(TokenType.EQUALS)
          val = self.parse_value()
          ...
      if self.peek().type == TokenType.COMMA:
          self.advance()
  ```
  A stray NUMBER/STRING/LBRACE inside `params { }` hangs forever.
- **Trigger:** `prefab "p" { params { 128 } }` or `instance "p" at (0 0 0) { params { 128 } }`.
- **Verified:** Both → exit 124.
- **Suggested fix:** Add `else: self.advance()` (with optional `record_error`).

### BUG-FE-005: Multi-brush / transform helpers inside `brush { }` silently flatten or crash
- **File:** parser.py:550-551 (guard), parser.py:558-588 (parse_helper_call)
- **Description:** The guard at line 550 only catches `stairs` and `hollow`:
  ```python
  if t.type == TokenType.IDENT and t.value in ('stairs', 'hollow') and self.peek(1).type == TokenType.LPAREN:
      self.error(f"{t.value}() generates multiple brushes — use it at top level, not inside a brush block")
  ```
  But the top-level multi-brush dispatch (parser.py:164-169) lists 13 helpers: `stairs, hollow, arch, revolve, subtract, intersect, union, hull, array, mirror, translate, rotate, scale`. The other 11 leak into `parse_helper_call`, which has a flatten fallback:
  ```python
  if isinstance(result, list) and result and isinstance(result[0], Brush):
      all_sides = []
      for b in result:
          all_sides.extend(b.sides)
      return all_sides
  return result   # <-- returns Brush if helper returns Brush (translate/mirror/rotate/scale/intersect/hull)
  ```
  - List-returning helpers (`arch`, `revolve`, `subtract`, `union`, `array`): silently flatten all sides into ONE brush → non-convex, invalid VMF.
  - Brush-returning helpers (`translate`, `mirror`, `rotate`, `scale`, `intersect`, `hull`): `return result` returns a `Brush` object. Caller does `brush.sides.extend(helper_sides)` → `TypeError: 'Brush' object is not iterable` (unhandled — not a SyntaxError, so top-level `try/except SyntaxError` doesn't catch it; parser crashes).
- **Trigger:** `brush "b" { arch(64, 16, 64, 8, 0, 90) }` (silent flatten, 48 sides, 0 errors) or `brush "b" { translate(ref("w"), 0, 0, 64) }` (crash).
- **Verified:** Both behaviors reproduced.
- **Suggested fix:** Extend the guard list at parser.py:550 to all 13 multi-brush/transform helpers, OR remove the flatten fallback in `parse_helper_call` and raise instead.

### BUG-FE-006: `parse_coord` implicit-addition bug
- **File:** parser.py:414-417
- **Description:**
  ```python
  elif self.peek().type == TokenType.NUMBER:
      # Bare number after $var (implicit addition)
      num = self.advance()
      base_val += float(num.value)
  ```
  After a `$var` token, if the next token is a bare NUMBER (not preceded by `+`/`-`/`*`/`/`), the parser implicitly ADDS it to the variable. So `($w 5 0)` parses as `(w+5, 0, 0)` instead of `(w, 5, 0)`.
- **Trigger:** `origin = ($w 5 0)` via `parse_value`'s LPAREN branch (which calls `parse_coord`).
- **Impact:** Silent wrong geometry. Header values, entity KVs, and any coord parsed via `parse_coord` (NOT via `_parse_coord_with_arith`) are affected.
- **Verified:** `let w = 10; origin = ($w 5 0)` → header['origin'] = "15.0 0.0 0.0" (expected "10.0 5.0 0.0").
- **Suggested fix:** Delete the `elif self.peek().type == TokenType.NUMBER:` branch (lines 414-417). `_parse_coord_with_arith` doesn't have this branch and behaves correctly.

### BUG-FE-007: `parse_cordon` legacy `active = false` ignored
- **File:** parser.py:1627-1651
- **Description:**
  ```python
  elif t.type == TokenType.IDENT and t.value == 'active':
      self.advance()
      self.expect(TokenType.EQUALS)
      val = self.parse_value()
      active = val.lower() in ('true', '1', 'yes')   # <-- local var
  ...
  return Cordon(mins, maxs, active=True)   # <-- hardcoded True!
  ```
  The `active` variable is local to the elif branch and never read by the return statement.
- **Trigger:** `cordon { mins = (-100 -100 -100); maxs = (100 100 100); active = false }`.
- **Verified:** `cordon.active == True` even when user set `active = false`.
- **Suggested fix:** Initialize `active = True` before the loop, set `self.active = active` inside the elif, and use the variable in the return: `return Cordon(mins, maxs, active=active)`.

### BUG-FE-008: `parse_cordon` legacy block rejects `mins = (...)` form documented in guide
- **File:** parser.py:1633-1638
- **Description:**
  ```python
  if t.type == TokenType.IDENT and t.value == 'mins':
      self.advance()
      mins = self.parse_coord()   # <-- expects LPAREN immediately, no EQUALS
  ```
  MAPDSL_GUIDE.md §15 shows `mins = (-768 -768 -64)`. The parser doesn't `accept(EQUALS)` after `mins`/`maxs` (but does for `active`). Compare to `parse_cameras` which does `self.accept(TokenType.EQUALS)` after `at`/`look`.
- **Trigger:** `cordon { mins = (-100 -100 -100) ... }`.
- **Verified:** `expected LPAREN (got EQUALS '=')`.
- **Suggested fix:** Add `self.accept(TokenType.EQUALS)` after `self.advance()` for `mins` and `maxs`.

### BUG-FE-009: `parse_place_on` and `parse_scatter` `on` syntax only consume one IDENT for face refs
- **File:** parser.py:1026 (place_on), parser.py:1808 (scatter on)
- **Description:**
  ```python
  ref_tok = self.expect(TokenType.IDENT)   # consumes ONE token
  ref_str = ref_tok.value
  ```
  The lexer merges `wall1.top` into one IDENT, but `wall1.face[2]` and `wall1.face(normal 0 0 1)` produce multiple tokens. `parse_place_on` and `parse_scatter`'s `on` syntax only consume the first IDENT, leaving `[`, `2`, `]` or `(`, `normal`, etc. as orphans. `parse_face_ref_list` (parser.py:1084-1143) was already fixed for the cubemap `sides = [...]` context (per worklog AUDIT-V3), but the same fix was NOT applied to `parse_place_on` or `parse_scatter`.
- **Trigger:** `place on w.face[2] at uv(0.5 0.5)` or `scatter "s" on w.face[2] { }`.
- **Verified:** `place on w.face[2]` → "unknown face specifier 'face' in 'w.face'"; `scatter "s" on w.face[2]` → "expected LBRACE (got LBRACKET '[')".
- **Impact:** 4 of 6 documented face-ref forms are broken in place-on and scatter-on contexts. Only axis-alias forms work.
- **Suggested fix:** Extract the suffix-consuming logic from `parse_face_ref_list` into a shared helper (e.g., `_consume_face_ref_tokens()`) and call it from all three sites.

### BUG-FE-010: `parse_color_value` silently drops invalid hex lengths
- **File:** parser.py:1425-1453
- **Description:**
  ```python
  if t.type == TokenType.IDENT and t.value.startswith('#'):
      self.advance()              # <-- consumes the #RRGGBB IDENT
      hex_str = t.value[1:]
      if len(hex_str) == 6:
          ...
          return f"{r} {g} {b}"
      elif len(hex_str) == 3:
          ...
          return f"{r} {g} {b}"
      # <-- falls through if not 3 or 6 chars, but IDENT already consumed!
  if t.type == TokenType.LPAREN:   # <-- t is now the NEXT token, not the hex
      ...
  ```
  If `hex_str` is length 1, 2, 4, 5, or 7+, the function falls through to the LPAREN/NUMBER/parse_value branches, which operate on the NEXT token (the IDENT was already advanced). This produces misleading downstream errors.
- **Trigger:** `light "l" at (0 0 64) color #FF brightness 200`.
- **Verified:** Produces "unexpected token at top level: NUMBER '200'" — doesn't mention the invalid hex color.
- **Suggested fix:** Add `else: self.error(f"invalid hex color length: {t.value!r}")` after the `elif len(hex_str) == 3:` block. Also catch `int(..., 16)` ValueError for non-hex chars like `#GGG`.

### BUG-FE-011: `_resolve_spawnflags` silently skips unknown flag names (typos)
- **File:** parser.py:1569-1592
- **Description:**
  ```python
  for name in flag_names:
      key = name.lower().replace(' ', '')
      if key in self.SPAWNFLAG_BITS:
          result |= self.SPAWNFLAG_BITS[key]
      else:
          try:
              result |= int(name)
          except ValueError:
              # Unknown flag — skip with a warning
              pass   # <-- comment says "warning" but no warning recorded!
  ```
  The comment says "skip with a warning" but `record_error` is never called. Typos in flag names (e.g., `StartsOpn` instead of `StartsOpen`) are silently dropped.
- **Trigger:** `spawnflags = StartsOpn | Toggle`.
- **Verified:** `spawnflags == 32` (only Toggle), 0 errors recorded.
- **Suggested fix:** Replace `pass` with `self.record_error(class_name="unknown_spawnflag", message=f"unknown spawnflag name: {name!r}", severity="warning")`.

---

## Medium Bugs (MEDIUM — edge cases, error messages, etc.)

### BUG-FE-012: `parse_face_override` drops overrides when sides don't exist yet
- **File:** parser.py:818-844
- **Description:** The for-loop `for side in brush.sides:` iterates whatever sides exist AT THE TIME OF PARSING the face override. If `face +z { mat = "X" }` appears BEFORE `box(...)`, `brush.sides` is empty and the override is silently lost.
- **Trigger:** `brush "b" { face +z { mat = "brick" }; box((0 0 0), (10 10 10)); mat = "metal" }`.
- **Verified:** All sides get "metal" material; the brick override is lost, 0 errors.
- **Suggested fix:** Defer face-override application until AFTER the brush block is fully parsed (collect overrides in a list, apply in a post-pass), OR enforce that face overrides come after the helper call.

### BUG-FE-013: `parse_face_override` is a layering violation (parser imports emitter)
- **File:** parser.py:819-821
- **Description:**
  ```python
  from emitter import VMFEmitter
  emitter = VMFEmitter()
  center = emitter.compute_brush_center(brush.sides)
  ...
  corrected = emitter.fix_winding(side, center)
  n = emitter.compute_normal(corrected.plane)
  ```
  The parser imports the emitter and instantiates it just to call 3 helper methods. This creates a circular dependency risk and couples parse-time to emit-time concerns. `fix_winding` likely mutates the Side during parsing.
- **Suggested fix:** Move `compute_brush_center`, `fix_winding`, `compute_normal` to a shared `geometry_utils.py` module that both parser and emitter import.

### BUG-FE-014: `parse_face_override` `align = fit` parsed but never applied
- **File:** parser.py:810 (parsed), parser.py:844 (TODO)
- **Description:** `override_align = val` stores the value, but the application loop ends with:
  ```python
  # TODO: apply align=fit (Phase 4 texture alignment)
  ```
  The feature is documented in MAPDSL_GUIDE.md §13 as working, but it's a stub.
- **Suggested fix:** Either implement `align = fit` for face overrides, or document it as unsupported in §19 Known Limitations.

### BUG-FE-015: Preset-not-found is a silent failure
- **File:** parser.py:1827
- **Description:**
  ```python
  if preset_name and preset_name in self._preset_registry:
      pf = self._preset_registry[preset_name]
      ...
  # <-- no else: record_error if preset_name set but not found
  ```
  If `preset_name` is provided but not in the registry, the scatter silently gets empty defaults.
- **Trigger:** `scatter "s" using "nonexistent" on terrain.top { }`.
- **Verified:** 0 errors, scatter has no items.
- **Suggested fix:** Add `elif preset_name: self.record_error(class_name="unknown_preset", message=f"preset {preset_name!r} not defined")`.

### BUG-FE-016: `parse_let` cannot resolve chained `$var` references
- **File:** parser.py:462-464
- **Description:**
  ```python
  elif t.type == TokenType.IDENT:
      self.advance()
      self.variables[name] = t.value   # <-- stores literal "$w", not resolved value
  ```
  The IDENT branch stores the literal token value, so `let x = $w` stores `x = "$w"` (the string), not the resolved value of `w`.
- **Trigger:** `let w = 10; let x = $w`.
- **Verified:** `variables == {'w': 10.0, 'x': '$w'}`.
- **Suggested fix:** In the IDENT branch, check `if t.value.startswith('$'):` and resolve via `self.variables.get(t.value[1:], t.value)`.

### BUG-FE-017: `parse_let` silently truncates bare triples
- **File:** parser.py:456-458
- **Description:** The NUMBER branch consumes only ONE number:
  ```python
  elif t.type == TokenType.NUMBER:
      self.advance()
      self.variables[name] = float(t.value)
  ```
  `let x = 1 2 3` stores `x = 1.0` and leaves "2 3" as orphan tokens (which then cause top-level recovery).
- **Trigger:** `let origin = 1 2 3`.
- **Suggested fix:** Either consume all consecutive numbers (like `parse_value` does), or document that `let` only accepts single values.

### BUG-FE-018: `parse_value`'s `$var` resolution returns `str(Coord)` with parens
- **File:** parser.py:379-381
- **Description:**
  ```python
  if t.value.startswith('$'):
      var_val = self.variables.get(t.value[1:], t.value)
      return str(var_val)
  ```
  If `var_val` is a `Coord` (stored via `let origin = (1 2 3)`), `str(Coord)` returns `"(1 2 3)"` (with parens). When used as a KV value, VMF would see `"(1 2 3)"` instead of `"1 2 3"`.
- **Suggested fix:** Check `isinstance(var_val, Coord)` and return `f"{var_val.x} {var_val.y} {var_val.z}"` (no parens).

### BUG-FE-019: Undefined `$var` silently defaults to literal `"$name"` string
- **File:** parser.py:380 (`parse_value`), parser.py:614 (`_parse_helper_args`), parser.py:404/692 (`parse_coord`/`_parse_coord_with_arith`)
- **Description:** `self.variables.get(t.value[1:], t.value)` defaults to the literal `"$name"` string if the variable is undefined. Downstream, the literal string is used where a number/string was expected. For `parse_coord`, `float("$name")` raises ValueError (caught by top-level). For `_parse_helper_args`, the literal string is passed to the helper function, which may crash or produce wrong output.
- **Suggested fix:** Record an error: `if t.value[1:] not in self.variables: self.record_error(class_name="undefined_variable", message=f"variable {t.value!r} not defined")`.

### BUG-FE-020: `parse_cordon` legacy `active` flag parsing is order-dependent
- **File:** parser.py:1639-1643
- **Description:** Even if BUG-FE-007 is fixed, the `active` local is only set inside the elif. If `active = ...` appears multiple times or in different orders, only the last value is used (correctly), but if it never appears, `active` is undefined → `NameError` at the return statement (currently masked by the hardcoded `active=True`).
- **Suggested fix:** Initialize `active = True` before the while loop.

### BUG-FE-021: `parse_value` LPAREN branch uses `parse_coord` (buggy) instead of `_parse_coord_with_arith`
- **File:** parser.py:384-386
- **Description:**
  ```python
  if t.type == TokenType.LPAREN:
      coord = self.parse_coord()   # <-- does NOT support $var * N or $var / N
      return f"{coord.x} {coord.y} {coord.z}"
  ```
  `parse_coord` (parser.py:393-429) only supports `+`/`-` arithmetic on `$var` (and the implicit-addition bug BUG-FE-006). `_parse_coord_with_arith` supports `*`, `/`, `+`, `-`. So `origin = ($w * 2 $h 0)` fails in `parse_value` but works in `box((...))`.
- **Trigger:** `origin = ($w * 2 $h 0)` in header or entity KV.
- **Suggested fix:** Replace `self.parse_coord()` with `self._parse_coord_with_arith()` in `parse_value`'s LPAREN branch. Or unify the two coord parsers (see BLOAT-FE-005).

### BUG-FE-022: `parse_spawnflags_expr` mixed name+number doesn't work
- **File:** parser.py:1512-1520
- **Description:** The named-flags loop:
  ```python
  while True:
      if self.peek().type == TokenType.IDENT:
          flags.append(self.advance().value)
      if self.accept(TokenType.IDENT, '|') or self.accept(TokenType.COMMA):
          continue
      break
  ```
  If the user writes `spawnflags = Toggle 32` (name then number), the loop appends "Toggle", then breaks (peek is NUMBER 32, not `|`/COMMA). The NUMBER 32 is orphaned, causing downstream parse errors.
- **Trigger:** `spawnflags = Toggle 32`.
- **Suggested fix:** Allow NUMBER tokens in the loop (append as int string) or document that mixing names and numbers is unsupported.

### BUG-FE-023: `parse_helper_call`'s flatten fallback for multi-brush helpers is wrong
- **File:** parser.py:581-587
- **Description:**
  ```python
  if isinstance(result, list) and result and isinstance(result[0], Brush):
      all_sides = []
      for b in result:
          all_sides.extend(b.sides)
      return all_sides
  ```
  This silently merges all sides from all returned brushes into one list. The caller (`parse_brush`) then creates ONE brush with all those sides — which is almost certainly non-convex and invalid for VMF. This is the fallback path that BUG-FE-005 hits for `arch`/`revolve`/`subtract`/`union`/`array` inside `brush { }`.
- **Suggested fix:** Remove the fallback and raise `self.error(f"{helper_name}() returns multiple brushes — use it at top level")` instead.

### BUG-FE-024: `parse_displacement` unknown-key branch only consumes `parse_value()` (single token)
- **File:** parser.py:2117-2119
- **Description:**
  ```python
  else:
      # Unknown — skip
      self.parse_value()
  ```
  `parse_value` consumes one value (STRING, NUMBER, IDENT, or LPAREN-coord). But if the unknown key's value is `box((0 0 0), (256 256 128))`, `parse_value` consumes only the IDENT "box" and leaves the arg list as orphans.
- **Trigger:** `displacement "d" { unknown_key = box((0 0 0), (10 10 10)) }`.
- **Suggested fix:** Use a more aggressive skip (e.g., `_recover_to_brace` style depth tracking) for unknown keys, or restrict displacement to a closed set of keys and error on others.

### BUG-FE-025: `parse_color_value` LPAREN branch truncates to int, losing fractional colors
- **File:** parser.py:1442-1444
- **Description:**
  ```python
  if t.type == TokenType.LPAREN:
      coord = self.parse_coord()
      return f"{int(coord.x)} {int(coord.y)} {int(coord.z)}"
  ```
  Colors are typically 0-255 ints, but `int()` truncates (not rounds). `(255.9 0 0)` → "255 0 0". Probably fine in practice, but inconsistent with the bare-triple branch at parser.py:1451 which also uses `int(float(...))`.

### BUG-FE-026: `parse_let` STRING branch stores string, NUMBER branch stores float — inconsistent typing
- **File:** parser.py:453-458
- **Description:** `let x = "hello"` stores a `str`. `let x = 5` stores a `float` (5.0). `let x = (1 2 3)` stores a `Coord`. Downstream `$x` resolution via `parse_value`'s `str(var_val)` produces "hello", "5.0", or "(1 2 3)" respectively. The consumer has no way to know the original type.
- **Suggested fix:** Standardize: always store as string, OR add a type field to variables.

### BUG-FE-027: `parse_value` consumes ALL consecutive NUMBERs for bare triples
- **File:** parser.py:371-376
- **Description:**
  ```python
  if t.type == TokenType.NUMBER:
      parts = [self.advance().value]
      while self.peek().type == TokenType.NUMBER:
          parts.append(self.advance().value)
      return ' '.join(parts)
  ```
  Greedy consumption. `key = 1 2 3` returns "1 2 3". But `key = 1` followed by `next_key = 2` on the same line would also consume "1" only (because `next_key` is IDENT, not NUMBER). However, `key = 1 2 3 4 5` returns "1 2 3 4 5" — useful for coords but wrong for single-value keys. No way to disambiguate without context.
- **Impact:** Low — most value contexts expect either a single number or a coord triple. But the greedy behavior is surprising.

### BUG-FE-028: `_parse_include` debug print to stderr
- **File:** parser.py:2260-2261
- **Description:**
  ```python
  print(f"include: merged {path!r} ({len(sub_ast.brushes)} brushes, "
        f"{len(sub_ast.entities)} entities)", file=sys.stderr)
  ```
  Unconditional `print` to stderr on every `include`. Should be gated behind a `--verbose` flag or removed.
- **Suggested fix:** Use `record_error` with severity="info" or a logger.

---

## Dead Code / Unreachable

### DEAD-FE-001: `_recover_to_brace` (parser.py:80-97) — defined, never called
- **Last referenced:** Only at its definition (line 80). Grep across `/home/z/scatter_impl/` finds no callers.
- **Recommendation:** Delete. The parser uses `_recover_to_top_level` (line 332) instead.

### DEAD-FE-002: `parse_coord_or_value` (parser.py:431-444) — defined, never called
- **Last referenced:** Only at its definition (line 431). No callers anywhere.
- **Recommendation:** Delete.

### DEAD-FE-003: `parse_value`'s `if t.type == TokenType.IDENT and t.value == '|':` branch (parser.py:388-390) — unreachable
- **Description:** The `if t.type == TokenType.IDENT:` branch at parser.py:377-383 returns `t.value` for ALL idents (including `|`). The later `if t.type == TokenType.IDENT and t.value == '|':` check at line 388 is unreachable because the IDENT branch already returned.
- **Recommendation:** Delete lines 387-390.

### DEAD-FE-004: `Brush.helper_type` field (ast_nodes.py:50) — never set, never read
- **Grep result:** Only references are the field declaration (ast_nodes.py:50) and a stale `.bak` file. The parser never assigns `brush.helper_type = ...` and the emitter never reads it.
- **Recommendation:** Delete the field, OR populate it in `parse_brush` (e.g., `brush.helper_type = helper_name` when a helper call is made inside the brush block).

### DEAD-FE-005: `helper_name = t.value` in multi-brush dispatch (parser.py:171) — assigned, never read
- **Description:**
  ```python
  # Peek ahead to see if there's a "as name" after the closing paren
  helper_name = t.value
  multi_brushes = self.parse_multi_brush_helper()
  ```
  The comment mentions "as name" syntax that was never implemented. The variable is dead.
- **Recommendation:** Delete the assignment and the stale comment.

### DEAD-FE-006: `import sys` in `_parse_instance` (parser.py:2331) — unused
- **Description:** `import sys` is imported but `sys` is never referenced inside `_parse_instance`.
- **Recommendation:** Delete the import.

### DEAD-FE-007: 9 redundant lazy `from ast_nodes import X` statements
- **Files:** parser.py:57, 69, 683, 1020, 1957, 2052, 2131, 2269, 2330
- **Description:** The module already has `from ast_nodes import *` at parser.py:15. All names (`Brush`, `CompileError`, `Coord`, `FaceRef`, `PlaceOnStatement`, `Preset`, `Displacement`, `DisplacementPaint`, `Prefab`, `PrefabParam`, `Instance`) are already in scope. The lazy imports are no-ops.
- **Recommendation:** Delete all 9 lazy imports.

### DEAD-FE-008: `parse_face_override`'s `override_align` variable (parser.py:798, 810) — parsed, never applied
- **Description:** `override_align = val` stores the value, but the application loop at parser.py:833-844 never reads it (TODO at line 844).
- **Recommendation:** Either implement `align = fit` for face overrides (see BUG-FE-014) or delete the variable.

### DEAD-FE-009: `parse_brush`'s `sub` variable for nested brush (parser.py:506-507) — undocumented feature
- **Description:**
  ```python
  if t.type == TokenType.IDENT and t.value == 'brush':
      # Nested brush (rare, but valid)
      sub = self.parse_brush()
      brush.sides.extend(sub.sides)
      continue
  ```
  The comment says "rare, but valid" but MAPDSL_GUIDE.md never documents nested brushes. The sides are merged into the parent, losing the nested brush's name. Probably leftover from an early design.
- **Recommendation:** Either document nested brushes in the guide, or delete this branch (it's not in the spec).

---

## Bloat / Duplication

### BLOAT-FE-001: `parse_brush` attribute parsing duplicated (pre-brace and in-brace)
- **File:** parser.py:482-491 (pre-brace) and parser.py:511-535 (in-brace)
- **Description:** Both blocks handle `func`, `grid`, `comment` with identical logic. The in-brace block also handles `mat`, `align`, `lightmapscale`, `smooth`/`smoothing`.
- **Recommendation:** Extract a shared `_parse_brush_attr(brush, attr, val)` helper and call it from both sites.

### BLOAT-FE-002: `parse_coord` and `_parse_coord_with_arith` are 90% duplicated
- **File:** parser.py:393-429 (parse_coord) and parser.py:677-709 (_parse_coord_with_arith)
- **Description:** Both parse `(x y z)` with `$var` and `+`/`-` sign support. `_parse_coord_with_arith` adds `*`/`/` support and calls `_try_arith`. `parse_coord` has the implicit-addition bug (BUG-FE-006). They should be unified.
- **Recommendation:** Delete `parse_coord`, rename `_parse_coord_with_arith` to `parse_coord`, update all call sites.

### BLOAT-FE-003: `face_map` and `normal_map` in `parse_face_override` duplicate the same mapping
- **File:** parser.py:787-792 (face_map) and parser.py:824-828 (normal_map)
- **Description:** Two-step lookup: selector → "+x"/"-x" → (1,0,0)/(-1,0,0). Could be one-step.
- **Recommendation:** Merge into one dict: `{'top': (0,0,1), 'bottom': (0,0,-1), '+x': (1,0,0), ...}`.

### BLOAT-FE-004: `f"{coord.x:.6g} {coord.y:.6g} {coord.z:.6g}"` pattern repeated 8 times
- **File:** parser.py:1168, 1247, 1254, 1291, 1297, 1319, 1323, 1336, 1343
- **Description:** Identical float-formatting pattern for origin/angles KVs.
- **Recommendation:** Add a helper `_fmt_coord(coord) -> str` and call it from all 8 sites.

### BLOAT-FE-005: `parse_scatter` and `_parse_preset_decl` share ~90% of body-parsing logic
- **File:** parser.py:1843-1905 (`_parse_scatter_body`) and parser.py:1964-2003 (`_parse_preset_decl` body)
- **Description:** Both handle `item`, `exclude`, `align`, and the same set of `key = value` attributes (`density`, `cell`, `seed`, `sampling`, `offset`). The only difference is `_parse_preset_decl` doesn't have `surface`.
- **Recommendation:** Extract a shared `_parse_scatter_like_body(target_obj, allow_surface=True)` helper.

### BLOAT-FE-006: `parse()` top-level dispatch is a ~200-line if/elif chain
- **File:** parser.py:134-330
- **Description:** 20+ top-level statement types, each with its own `if t.type == IDENT and t.value == '...':` block. Hard to scan, easy to miss a case.
- **Recommendation:** Use a dispatch table: `{'brush': self.parse_brush, 'entity': self.parse_entity, ...}` with a fallback for header `key = value`.

### BLOAT-FE-007: `parse_brush` is ~87 lines (470-556)
- **Description:** Handles name, pre-brace attrs, side parsing, nested brush, in-brace attrs, face override, helper call, and multi-brush guard. Could be split into `_parse_brush_header`, `_parse_brush_body`, `_apply_brush_attr`.

### BLOAT-FE-008: `parse_displacement` is ~93 lines (2033-2125)
- **Description:** Handles paint, sub-blocks (normals/distances/alphas/triangle_tags), and 8 different key=value attrs. Could be split.

### BLOAT-FE-009: `parse_helper_call` and `parse_multi_brush_helper` share arg-parsing and helper-invocation logic
- **File:** parser.py:558-588 (parse_helper_call) and parser.py:725-777 (parse_multi_brush_helper)
- **Description:** Both: expect IDENT, expect LPAREN, call `_parse_helper_args`, check `HELPERS`, resolve refs, call `fn(*args)`. The only difference is the return-type handling.
- **Recommendation:** Extract a shared `_invoke_helper() -> Any` and let callers handle the return value.

### BLOAT-FE-010: SPAWNFLAG_BITS dict is 40 lines of hardcoded constants
- **File:** parser.py:1527-1567
- **Description:** 25+ spawnflag bit values hardcoded per entity class. The comment at line 1526 acknowledges this: "Long-term this should be driven by FGD parsing (§19.6)".
- **Recommendation:** Move to a separate `spawnflags.py` data module. Low priority (works, just ugly).

### BLOAT-FE-011: Overly defensive `hasattr(s, '_explicit_mat')` check
- **File:** parser.py:524
- **Description:** `if not hasattr(s, '_explicit_mat') or not s._explicit_mat:` — Side is a dataclass; `_explicit_mat` is set ad-hoc by `parse_face_override`. The `hasattr` check is defensive but masks the real issue: `_explicit_mat` should be a proper field on `Side` with a default of `False`.
- **Recommendation:** Add `_explicit_mat: bool = False` to the `Side` dataclass and simplify the check to `if not s._explicit_mat:`.

---

## Inconsistencies

### INCON-FE-001: Mixed error-handling styles (`self.error` raises vs `record_error` records)
- **Description:** `self.error(msg)` (parser.py:99-104) raises `SyntaxError`. `record_error(...)` (parser.py:62-78) records and continues. The codebase uses both interchangeably:
  - `self.error` for syntax errors (expect failures, unknown helpers, malformed blocks).
  - `record_error` for semantic errors (undefined refs, include failures, prefab unsupported items).
- **Impact:** Inconsistent recovery behavior. Some errors abort the current block; others continue.
- **Recommendation:** Migrate all `self.error` calls to `record_error` + `raise SyntaxError` (so the top-level catch still fires but the error is recorded with context).

### INCON-FE-002: Functions annotated `-> X | None` that never return `None`
- **Files:** `_parse_camera_stmt` (parser.py:1655), `_parse_cordon_stmt` (parser.py:1664), `_parse_visgroup_decl` (parser.py:1676), `_parse_preview_decl` (parser.py:1708), `_parse_instance` (parser.py:2328), `parse_entity_shortcut` (parser.py:1198)
- **Description:** All annotated `-> 'Camera | None'` etc. but none have a `return None` path. Misleading.
- **Recommendation:** Drop the `| None` from return annotations, OR add early-return-None paths for error cases.

### INCON-FE-003: `parse_let` stores different types for STRING/NUMBER/IDENT/LPAREN
- **File:** parser.py:453-464
- **Description:** STRING → str, NUMBER → float, LPAREN → Coord, IDENT → str (literal). Downstream `$var` resolution can't predict the type.
- **Recommendation:** See BUG-FE-026.

### INCON-FE-004: `parse_helper_call` typed `-> list[Side]` but can return `Brush` or `list[Brush]`
- **File:** parser.py:558
- **Description:** The return type annotation says `list[Side]`, but the flatten fallback returns `list[Side]` (from `list[Brush]`), and the fallthrough `return result` returns whatever the helper returned (could be `Brush`).
- **Recommendation:** Fix BUG-FE-005/BUG-FE-023 so the return is always `list[Side]`, then the annotation is correct.

### INCON-FE-005: Naming: `helper_name` vs `helper_type` vs `helper_params`
- **Description:** Three different names for related concepts. `brush.helper_type` (ast_nodes.py:50, dead), `helper_name` (local var in `parse_helper_call`/`parse_multi_brush_helper`), `helper_params` (dict on Brush).
- **Recommendation:** Standardize on `helper_type` (the string name) and `helper_params` (the dict). Remove `helper_name` locals in favor of `helper_type`.

### INCON-FE-006: `Connection.times_to_fire` vs local `times` in `parse_connection`
- **File:** ast_nodes.py:68 (`times_to_fire: int = 1`) vs parser.py:1473-1487 (`times = 1`, `times = int(...)`)
- **Description:** The local variable `times` is passed positionally to `Connection(...)` so it works, but the naming mismatch is confusing.
- **Recommendation:** Rename the local to `times_to_fire` or use kwargs.

### INCON-FE-007: `_parse_preset_decl` silently skips unknown tokens; `parse_scatter_body` raises
- **Files:** parser.py:2000 (`_parse_preset_decl` has bare `self.advance()`) vs parser.py:1899 (`_parse_scatter_body` has `self.error(...)`)
- **Description:** Both parse similar scatter-like bodies. Preset silently skips unknowns; scatter raises. Inconsistent.
- **Recommendation:** Unify behavior (both should raise or both should skip).

### INCON-FE-008: String quoting inconsistency in format strings
- **Description:** Mix of single and double quotes in f-strings and error messages. E.g., parser.py:1041 uses `f"...got {placement_kind!r}"` (single quotes via repr), parser.py:814 uses `f"expected key=value..."` (double quotes).
- **Recommendation:** Cosmetic — no action needed, but a linter (black/isort) would normalize.

### INCON-FE-009: `parse_value` LPAREN branch returns `"x y z"` (no parens); IDENT `$var` returns `str(Coord)` (with parens)
- **File:** parser.py:384-386 vs parser.py:379-381
- **Description:** Two different formats for the same logical concept (a coord-as-string value).
- **Recommendation:** See BUG-FE-018.

### INCON-FE-010: `parse_coord` pads to 3 with `0.0`; `parse_coord_or_value` truncates to `Coord(x, 0, 0)` if missing
- **File:** parser.py:426-429 vs parser.py:431-444
- **Description:** `parse_coord` always returns 3 components (padded). `parse_coord_or_value` returns `Coord(x, 0, 0)` if only one number, or `Coord(x, y, 0)` if two. Inconsistent handling of partial coords. (Moot since `parse_coord_or_value` is dead code — DEAD-FE-002.)
- **Recommendation:** Delete `parse_coord_or_value`.

### INCON-FE-011: `_parse_helper_args` accepts missing commas silently
- **File:** parser.py:631-633
- **Description:** `box((0 0 0) (256 256 128))` (no comma between coords) parses successfully because the comma check is optional. Undocumented feature.
- **Recommendation:** Either enforce commas (raise on missing) or document this in the guide.

### INCON-FE-012: Entity shortcuts format coords with `:.6g`; `parse_value` LPAREN uses default `str(float)`
- **File:** parser.py:1247 (`f"{origin.x:.6g}..."`) vs parser.py:386 (`f"{coord.x} {coord.y} {coord.z}"`)
- **Description:** `origin = (1 2 3)` via `parse_value` → "1.0 2.0 3.0". Via entity shortcut → "1 2 3". VMF sees different string representations for the same logical value.
- **Recommendation:** Use `:.6g` everywhere (or a shared `_fmt_coord` helper — see BLOAT-FE-004).

---

## Spec/Implementation Mismatches

### MISMATCH-FE-001: Guide §15 shows `mins = (...)` in cordon legacy block; parser rejects `=`
- **Guide:** MAPDSL_GUIDE.md:498-500 shows `mins = (-768 -768 -64)`.
- **Parser:** parser.py:1633-1635 expects `mins (...)` without `=`.
- **See:** BUG-FE-008.

### MISMATCH-FE-002: Guide §8 documents 6 face-ref forms; place-on and scatter-on only support axis-alias
- **Guide:** MAPDSL_GUIDE.md:299-306 lists axis-alias, signed-axis, compass, index, normal, helper-alias.
- **Parser:** `parse_place_on` (parser.py:1026) and `parse_scatter` `on` syntax (parser.py:1808) only consume one IDENT. Only axis-alias and compass forms work (they lex as single IDENTs).
- **See:** BUG-FE-009.

### MISMATCH-FE-003: Guide §13 documents `align = fit`; face-override `align = fit` is a TODO stub
- **Guide:** MAPDSL_GUIDE.md:446-453 shows `align = fit` working at brush level.
- **Parser:** parser.py:844 has `# TODO: apply align=fit (Phase 4 texture alignment)` in `parse_face_override`.
- **Note:** Brush-level `align = fit` may work (stored in `helper_params['align']`), but face-level doesn't.
- **See:** BUG-FE-014.

### MISMATCH-FE-004: Guide §10 documents preset system; preset-not-found is silent
- **Guide:** MAPDSL_GUIDE.md:399-401 shows `scatter "forest_a" using "forest" on terrain1.top { }`.
- **Parser:** parser.py:1827 silently skips if preset not in registry.
- **See:** BUG-FE-015.

### MISMATCH-FE-005: Guide doesn't document nested brush syntax; parser supports it
- **Guide:** No mention of nested `brush { brush { ... } }`.
- **Parser:** parser.py:504-508 supports it ("rare, but valid").
- **See:** DEAD-FE-009.

### MISMATCH-FE-006: Guide §4 lists `light`, `cubemap` as entity shortcuts; they can't be used as header keys
- **Guide:** Doesn't explicitly forbid `light = ...` as a header, but §2 shows generic `key = value` headers.
- **Parser:** parser.py:278 (`cubemap`) and parser.py:284 (`light`, etc.) catch these keywords as entity shortcuts BEFORE the header `key = value` fallback at parser.py:305. So `light = 5` (header) is misparsed as an entity shortcut and fails.
- **Impact:** Low — `light`/`cubemap` aren't standard header keys. But it's a footgun.

### MISMATCH-FE-007: Guide §16 says spawnflags use the hardcoded table; typos are silently dropped
- **Guide:** MAPDSL_GUIDE.md:204-212 lists flag names per class.
- **Parser:** `_resolve_spawnflags` (parser.py:1569-1592) silently skips unknown names.
- **See:** BUG-FE-011.

---

## Maintainability Issues

### MAINT-FE-001: Magic number `0.1` for normal tolerance in `parse_face_override`
- **File:** parser.py:838
- **Description:** `if abs(n[0] - target[0]) < 0.1 and ...` — the `0.1` tolerance for matching face normals to axis directions is undocumented. Why 0.1? (Probably to tolerate floating-point drift in `compute_normal`.)
- **Recommendation:** Extract to a named constant `_NORMAL_TOLERANCE = 0.1` with a comment explaining the rationale.

### MAINT-FE-002: `parse_face_override` tight coupling with emitter
- **File:** parser.py:819-821
- **Description:** `from emitter import VMFEmitter` inside the parser. Layering violation.
- **See:** BUG-FE-013.

### MAINT-FE-003: Lazy `from ast_nodes import X` statements suggest the file was migrated to `import *` incompletely
- **File:** parser.py:57, 69, 683, 1020, 1957, 2052, 2131, 2269, 2330
- **Description:** 9 redundant lazy imports. Indicates a partial migration from explicit imports to wildcard.
- **See:** DEAD-FE-007.

### MAINT-FE-004: `parse_value` returns `str` for everything, losing type info
- **File:** parser.py:365-391
- **Description:** All values (strings, numbers, coords, idents) are returned as strings. Callers that need numeric values must re-parse with `float()`/`int()`. This is fragile (see BUG-FE-019, BUG-FE-026).
- **Recommendation:** Long-term, return typed values (Union[str, float, Coord]) and let callers coerce. Short-term, document the contract.

### MAINT-FE-005: Lexer's `single` char map mixes operators into IDENT
- **File:** lexer.py:154-162
- **Description:** `'|'`, `'>'`, `'<'`, `'*'`, `'/'` all map to `TokenType.IDENT`. This is unusual — these are typically operators. The parser handles them as IDENTs in specific contexts (spawnflags `|`, exclude `<`/`>`, arithmetic `*`/`/`). Outside those contexts, they'd be misparsed.
- **Recommendation:** Add proper operator token types (`PIPE`, `LT`, `GT`, `STAR`, `SLASH`) for clarity. Low priority (works, just confusing).

### MAINT-FE-006: `_parse_helper_args` accepts missing commas (undocumented feature)
- **File:** parser.py:631-633
- **Description:** `box((0 0 0) (256 256 128))` (no comma) parses. Users may rely on this without realizing it's undocumented.
- **See:** INCON-FE-011.

### MAINT-FE-007: `parse_brush`'s nested brush support is undocumented
- **File:** parser.py:504-508
- **See:** DEAD-FE-009, MISMATCH-FE-005.

### MAINT-FE-008: `_parse_include` uses `print(..., file=sys.stderr)` instead of a logger
- **File:** parser.py:2260-2261
- **See:** BUG-FE-028.

### MAINT-FE-009: SPAWNFLAG_BITS hardcoded per entity class
- **File:** parser.py:1527-1567
- **Description:** 25+ bit values hardcoded. The comment acknowledges FGD parsing should replace this.
- **See:** BLOAT-FE-010.

### MAINT-FE-010: No module-level docstring for `ast_nodes.py` dataclass relationships
- **File:** ast_nodes.py
- **Description:** The file has a one-line docstring but no overview of which AST nodes reference which. `PlaceOnStatement` has a forward reference to `FaceRef` (ast_nodes.py:87) via string annotation. `Entity.place_on` references `PlaceOnStatement` (ast_nodes.py:87). These cross-references are hard to trace.
- **Recommendation:** Add a class diagram or cross-reference table in the module docstring.

---

## Appendix: Full file-by-file notes

### lexer.py (208 LOC)
- **Cleanest of the three files.** No infinite loops, no silent failures.
- **Ident reading (lines 110-136):** Handles `$`, `+`/`-` first chars, `.` continuation (with `+`/`-` lookahead for axis aliases like `wall1.+x`). The `.` check at line 128 is correct.
- **Number reading (lines 91-108):** Handles sign, integer, fraction, exponent. Does NOT handle `1.` (trailing dot) — falls through to error. Minor.
- **String reading (lines 73-89):** Handles escapes (`\n`, `\t`, `\\`, `\"`, `\'`). Unterminated string raises.
- **Tokenize dispatch (lines 138-204):** The `single` char map (line 154) maps `|`, `<`, `>`, `*`, `/` to `IDENT` — unusual but works because the parser handles them contextually. The `#` hex color branch (line 192) consumes `#` + alnum chars as a single IDENT. The `+`/`-` IDENT branch (line 185) is a fallback for arithmetic operators.
- **Issue:** `read_ident`'s `.` continuation check (line 128) allows `wall1.+` (plus with no following alnum) as a single IDENT. Edge case — `parse_face_ref` would reject it.
- **Issue:** No COMMENT tokens are ever produced (lexer skips `//` comments in `skip_whitespace`). The `TokenType.COMMENT` enum value is defined but unused. The parser's `parse()` has a check for `TokenType.COMMENT` (line 142) that never fires.
- **Dead code:** `TokenType.COMMENT` and `TokenType.NEWLINE` are defined but never produced by the lexer.

### ast_nodes.py (450 LOC)
- **Mostly clean.** Dataclasses with sensible defaults.
- **`Coord.__repr__` (line 14-15):** Returns `"(x y z)"` with parens. This causes BUG-FE-018 when `Coord` is stored as a variable and resolved via `parse_value`'s `str(var_val)`.
- **`Side` (lines 27-37):** No `_explicit_mat` field — it's set ad-hoc by `parse_face_override`. Should be a proper field (see BLOAT-FE-011).
- **`Brush.helper_type` (line 50):** Dead field (DEAD-FE-004).
- **`Entity.place_on` (line 87):** Forward reference to `PlaceOnStatement` via string annotation. Works because of `from __future__ import annotations`.
- **`Displacement` (lines 167-206):** 14 fields, all with defaults. Well-documented docstring.
- **`FaceRef` (lines 214-244):** Clean. `source_text`, `is_list`, `kind`, `value` all populated by `parse_face_ref` in `face_ref.py`.
- **`PlaceOnStatement` (lines 252-278):** `offset` field is typed as `float` but can be set to a tuple (parser.py:1075). Type confusion.
- **`Scatter` / `Preset` (lines 324-375):** Near-identical field sets. `Preset` lacks `surface` and `visgroup_id`. Could share a base class.
- **`MapFile` (lines 379-411):** `presets`, `prefabs`, `visgroups` are typed as `list` (untyped) instead of `list[Preset]` / `list[Prefab]` / `list[dict]`. Minor.
- **`CompileError.format` (lines 436-450):** The `elif self.line:` branch at line 442 sets `prefix = ""` — this is a no-op (prefix is already ""). Dead branch.

### parser.py (2371 LOC)
- **Largest file, most issues.** See bugs above.
- **Structure:** Single `Parser` class with 50+ methods. No module-level helpers except `_BrushRef` class (line 21). Could be split into multiple modules (parser_core, parser_brushes, parser_entities, parser_scatter, parser_displacement, parser_prefab).
- **`_BrushRef` (line 21-24):** Sentinel class for `ref("name")` brush references. Clean.
- **`_resolve_ref` (line 44-60):** Returns empty `Brush(sides=[])` on undefined ref. Records error. Good graceful degradation. But the empty brush may produce wrong geometry downstream (e.g., `subtract(ref("undef"), ref("cutter"))` would carve nothing).
- **`record_error` (line 62-78):** Records to `self.errors`. Doesn't raise. Used for semantic errors. Inconsistent with `self.error` (raises) — see INCON-FE-001.
- **`_recover_to_top_level` (line 332-361):** Heuristic recovery. Tracks brace depth and skips to next top-level keyword. Works but can over-skip if a block is unclosed.
- **`parse_value` (line 365-391):** Central value parser. Has the unreachable `|` branch (DEAD-FE-003). Greedy NUMBER consumption (BUG-FE-027). LPAREN uses buggy `parse_coord` (BUG-FE-021).
- **`parse_coord` (line 393-429):** Implicit-addition bug (BUG-FE-006). Duplicated by `_parse_coord_with_arith` (BLOAT-FE-002).
- **`parse_let` (line 448-466):** Can't resolve chained `$var` (BUG-FE-016). Silently truncates bare triples (BUG-FE-017). Type inconsistency (BUG-FE-026).
- **`parse_brush` (line 470-556):** 87 lines. Duplicate attribute parsing (BLOAT-FE-001). Incomplete multi-brush guard (BUG-FE-005). Nested brush undocumented (DEAD-FE-009).
- **`parse_helper_call` (line 558-588):** Flatten fallback is wrong (BUG-FE-023). Type annotation lies (INCON-FE-004).
- **`_parse_helper_args` (line 590-635):** Infinite loop on unexpected tokens (BUG-FE-001). Accepts missing commas (INCON-FE-011).
- **`_try_arith` (line 637-675):** Handles `*`, `/`, `+`, `-` on `$var` and `$var * $other_var`. Clean. But only called from `_parse_coord_with_arith` and `_parse_helper_args` — not from `parse_coord` or `parse_value` (which use inline arithmetic checks).
- **`_parse_coord_with_arith` (line 677-709):** Correct version of `parse_coord`. Should replace it (BLOAT-FE-002).
- **`parse_multi_brush_helper` (line 725-777):** Marks CSG input brushes as consumed. Clean. But the `csg_input_names` set is built from `_BrushRef` args — if the user passes a non-ref arg (e.g., a literal Brush), it's not tracked.
- **`parse_face_override` (line 779-844):** Layering violation (BUG-FE-013). Drops overrides when sides don't exist (BUG-FE-012). `align = fit` TODO (BUG-FE-014). Duplicate maps (BLOAT-FE-003). Magic tolerance (MAINT-FE-001).
- **`parse_side` (line 846-912):** Clean. Handles plane, material, uaxis/vaxis, rotation, lightmapscale, smoothing, unknown keys. The unknown-key branch (line 902-907) silently discards the value — should probably `record_error`.
- **`parse_entity` (line 927-1002):** Clean. Handles brush, output, place, spawnflags, generic KVs. The `sides = [...]` special case (line 992) calls `parse_face_ref_list`.
- **`parse_place_on` (line 1006-1082):** Only consumes one IDENT for face_ref (BUG-FE-009). The `try/except ValueError` around `parse_face_ref` (line 1029-1033) calls `self.error` which raises — propagates up and drops the entire entity.
- **`parse_face_ref_list` (line 1084-1143):** Fixed in AUDIT-V3 to consume `[N]` and `(normal ...)` suffixes. Has defensive `self.advance()` at line 1141. Returns a `"__faceref_list__" + ",".join(refs)` string — magic prefix for the emitter to detect.
- **`parse_cubemap_shortcut` (line 1145-1194):** Clean. Handles name, at, sides, size. The `size` replacement loop (line 1185-1188) is fragile (BLOAT — could use a dict lookup).
- **`parse_entity_shortcut` (line 1198-1231):** Dispatch table for entity shortcuts. Clean.
- **`_parse_light_shortcut` (line 1233-1282):** Handles light and light_environment. The `angles` branch (line 1251-1254) for light_environment is inside an `if classname == 'light_environment':` block — but the `color`/`brightness` branch (line 1261-1269) is outside. So `light "x" at (...) color #FFF brightness 200` works, but the `angles` is only for light_environment. Correct but could be clearer.
- **`_parse_light_spot_shortcut` (line 1284-1313):** Clean. Handles angles, cone, color, brightness.
- **`_parse_player_spawn_shortcut` (line 1315-1324):** Clean.
- **`_parse_prop_shortcut` (line 1326-1348):** Clean. Handles model, at, angles, scale.
- **`_parse_ladder_shortcut` (line 1350-1361):** Clean. Wraps brush in `func_ladder`.
- **`_parse_trigger_shortcut` (line 1363-1423):** Handles bounds (box or brush), outputs, spawnflags, KVs. Overrides material to `tools/toolstrigger`. Clean.
- **`parse_color_value` (line 1425-1453):** Invalid hex length silently dropped (BUG-FE-010). LPAREN truncates to int (BUG-FE-025).
- **`parse_connection` (line 1455-1487):** Clean. Handles output, target, input, parameter, delay, times. The `parameter` parsing (line 1465-1470) accepts STRING or any value. The `after`/`fire` keywords are optional.
- **`parse_spawnflags_expr` (line 1489-1520):** Legacy list infinite loop (BUG-FE-002). Mixed name+number doesn't work (BUG-FE-022).
- **`SPAWNFLAG_BITS` (line 1527-1567):** Hardcoded. Backward-compat aliases included. Documented in comments.
- **`_resolve_spawnflags` (line 1569-1592):** Silently skips typos (BUG-FE-011).
- **`parse_cameras` (line 1596-1623):** Clean. Uses `accept(EQUALS)` for optional `=`.
- **`parse_cordon` (line 1627-1651):** `active = false` ignored (BUG-FE-007). `mins = (...)` rejected (BUG-FE-008).
- **`_parse_camera_stmt` (line 1655-1662):** Clean. Misleading `| None` annotation (INCON-FE-002).
- **`_parse_cordon_stmt` (line 1664-1674):** Clean. Misleading `| None` annotation.
- **`_parse_visgroup_decl` (line 1676-1706):** Clean. Defensive `self.advance()` at line 1703. Recursive (handles child visgroups).
- **`_parse_preview_decl` (line 1708-1754):** Views list infinite loop (BUG-FE-003). Otherwise clean. Defensive `self.advance()` at line 1751.
- **`parse_grids` (line 1758-1772):** Clean. Simple `name = value` pairs.
- **`parse_scatter` (line 1776-1841):** `on` syntax only consumes one IDENT (BUG-FE-009). Preset-not-found silent (BUG-FE-015).
- **`_parse_scatter_body` (line 1843-1905):** Clean. Raises on unknown tokens (contrast with `_parse_preset_decl`).
- **`parse_scatter_item` (line 1907-1949):** Clean. Handles weight, scale/yaw/pitch/roll (with `to` range), unknown KVs.
- **`_parse_preset_decl` (line 1951-2003):** Silently skips unknown tokens (INCON-FE-007). Params block infinite loop (BUG-FE-004).
- **`parse_scatter_exclude` (line 2005-2022):** Clean. Handles slope/height/volume.
- **`_parse_density` (line 2024-2029):** Clean. Handles `50%` and `0.5`.
- **`parse_displacement` (line 2033-2125):** 93 lines. Unknown-key branch only consumes single token (BUG-FE-024). Otherwise clean.
- **`parse_paint` (line 2127-2155):** Clean. Handles paint and paint_alpha.
- **`_parse_row_block` (line 2157-2172):** Clean. Parses `row0 = ...; row1 = ...`.
- **`_parse_include` (line 2176-2261):** Circular include detection. Debug print (BUG-FE-028). Otherwise clean.
- **`_parse_prefab` (line 2263-2326):** Params block infinite loop (BUG-FE-004). Silently skips unsupported body items (records error). Clean.
- **`_parse_instance` (line 2328-2364):** Unused `import sys` (DEAD-FE-006). Params block infinite loop (BUG-FE-004).
- **`parse` (line 2367-2371):** Module-level convenience function. Clean.

---

## Summary of Recommended Actions (Priority Order)

1. **Fix the 4 infinite-loop bugs** (BUG-FE-001, -002, -003, -004). Each is a 1-line `else: self.advance()` addition. HIGH priority — these hang the parser.
2. **Fix the multi-brush helper guard** (BUG-FE-005). Extend parser.py:550 to all 13 helpers. HIGH priority — silent wrong output.
3. **Fix `parse_coord` implicit-addition bug** (BUG-FE-006). Delete lines 414-417. HIGH priority — silent wrong geometry.
4. **Fix `parse_cordon` `active = false`** (BUG-FE-007) and `mins = (...)` (BUG-FE-008). 2-line fixes. HIGH priority — guide examples don't work.
5. **Fix `parse_place_on` / `parse_scatter` face-ref consumption** (BUG-FE-009). Extract shared helper from `parse_face_ref_list`. HIGH priority — 4 of 6 face-ref forms broken.
6. **Fix `parse_color_value` invalid hex** (BUG-FE-010). Add `else: self.error(...)`. MEDIUM priority.
7. **Fix `_resolve_spawnflags` silent typo skip** (BUG-FE-011). Add `record_error`. MEDIUM priority.
8. **Fix preset-not-found silent failure** (BUG-FE-015). Add `elif preset_name: record_error`. MEDIUM priority.
9. **Fix `parse_face_override` ordering bug** (BUG-FE-012). Defer override application. MEDIUM priority.
10. **Move emitter helpers to shared module** (BUG-FE-013). Decouple parser from emitter. MEDIUM priority.
11. **Delete dead code** (DEAD-FE-001 through -009). Cleanup. LOW priority.
12. **Unify `parse_coord` and `_parse_coord_with_arith`** (BLOAT-FE-002, BUG-FE-021). Refactor. LOW priority.
13. **Unify `parse_scatter_body` and `_parse_preset_decl`** (BLOAT-FE-005). Refactor. LOW priority.
14. **Standardize error handling** (INCON-FE-001). Migrate `self.error` to `record_error`. LOW priority.
