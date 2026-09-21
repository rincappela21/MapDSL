# MapDSL Architecture Review Report

**Reviewer:** general-purpose code-review agent
**Scope:** `/home/z/scatter_impl/` (16 Python files, ~19 200 LOC)
**Date:** 2025-09-21
**Task ID:** CODE-REVIEW-ARCH

## Executive Summary

MapDSL is a working VMF↔DSL converter with a sound high-level architecture
(lexer → parser → AST → emitter, plus a separate reverse-converter
`vmf_to_mapdsl.py` and several satellite modules for displacements, scatter,
reachability, and preview rendering). However, the codebase has accumulated
substantial bloat: one 7 800-line file, two pairs of duplicate top-level
function definitions, three independently-maintained "compute plane normal"
helpers, ~12 scattered `import sys` statements, multiple deprecated wrapper
functions that nobody calls, and at least 30 functions over 100 lines. The
most actionable items are summarised below in priority order.

| Priority | Theme | Files Affected | Approx LoC Saved |
| --- | --- | --- | --- |
| HIGH | Duplicate `recognize_box` / `recognize_displacement` definitions (shadowed originals) | vmf_to_mapdsl.py | ~120 |
| HIGH | Dead `_parse_vmf_document` (replaced by `_parse_vmf_document_rich`) | vmf_to_mapdsl.py | ~120 |
| HIGH | 4 separate `compute_plane_normal` implementations with conflicting sign conventions | map_utils, face_ref, scatter, displacement, emitter | ~80 |
| HIGH | Deprecated wrapper functions (`bevel`, `clip_brush`, `bevel_brush`, `angled_wall`) emit `DeprecationWarning` but are still wired into HELPERS | brush_helpers.py | ~150 |
| MEDIUM | 30+ functions over 100 lines, several over 200 lines | vmf_to_mapdsl.py, parser.py, emitter.py | (refactor, not delete) |
| MEDIUM | `error()` method raises `SyntaxError` despite the documented "collect-don't-raise" `record_error()` pattern (39 callers still use `error()`) | parser.py | (consistency) |
| MEDIUM | `parse_coord()` and `_parse_coord_with_arith()` duplicate the same job; only the latter supports full arithmetic | parser.py | ~55 |
| MEDIUM | `_parse_helper_args`, `_parse_box_args`, `_parse_stairs_args`, `_parse_chamfer_args` share 80% of their bodies | parser.py | ~200 |
| MEDIUM | `FACE_MAP` (face-name → axis/sign) defined identically three times in brush_helpers.py | brush_helpers.py | ~30 |
| LOW | Repeated `import sys`, `import math`, `import numpy` inside function bodies (12 in emitter.py, 9 in brush_helpers.py) | emitter.py, brush_helpers.py | (style) |
| LOW | `_NON_CSG_MATERIALS` and `_NON_HELPER_MATERIALS` are byte-for-byte identical sets with different docs | vmf_to_mapdsl.py | ~15 |
| LOW | `self._map` global state on Parser and VMFEmitter makes the modules hard to test | parser.py, emitter.py | (refactor) |

---

## 1. Critical: Duplicate Top-Level Function Definitions

**File:** `vmf_to_mapdsl.py`
**Severity:** HIGH

The file defines two top-level functions named `recognize_box`
(line 345 → ~45 LOC, and line 7548 → ~75 LOC) and two named
`recognize_displacement` (line 718 → ~45 LOC, and line 7621 → ~35 LOC).
Python's last-definition-wins rule means **the first 90 lines of `recognize_box`
and `recognize_displacement` are dead** — they are silently shadowed by the
patched-up versions at the bottom of the file (introduced by the
"Patch up recognizers to operate on RichSolid" block at line 7506).

```python
# vmf_to_mapdsl.py:345 — ORIGINAL definition, dead code
def recognize_box(solid) -> Optional[BoxRec]:
    """Recognize an axis-aligned box solid. ..."""
    if len(solid.sides) != 6:
        return None
    ...

# vmf_to_mapdsl.py:7548 — OVERRIDE definition, this is what actually runs
def recognize_box(solid) -> Optional[BoxRec]:
    """Recognize an axis-aligned box. ..."""
    ...
```

Every call site (`grep recognize_box vmf_to_mapdsl.py` shows 11 callers
including `recognize_displacement`, `recognize_stairs`, `recognize_hollow`,
`recognize_subtract_groups`, `MapDSLEmitter.emit_solid`, etc.) binds to
the *second* definition.

**Why this matters:**
- A maintainer reading top-down will trust the first definition's docstring
  ("exactly 6 sides") and miss the second definition's slow-path support
  for triangulated boxes (`12 ≤ n_sides ≤ 24`).
- The first definition's `_side_normal()` call returns the wrong sign on
  MapDSL-wound planes; the second fixes this by calling
  `_side_normal_robust()` which negates the cross product. So the first
  definition is not just dead code — it's *broken* dead code that would
  silently mis-recognize boxes if it were ever resurrected.

**Suggested fix:** Delete lines 345–388 (first `recognize_box`) and
718–762 (first `recognize_displacement`). Update the second definitions'
docstrings to merge the explanations. Add a unit-test import
(`from vmf_to_mapdsl import recognize_box`) to a test file so this can't
silently regress again.

---

## 2. Critical: `_parse_vmf_document` Is Dead Code

**File:** `vmf_to_mapdsl.py:148–269`
**Severity:** HIGH

The original `_parse_vmf_document(text)` function (lines 148–269, ~120 LOC)
is **never called**. The single public entry point is `convert_vmf_text`
(line 7660), which calls `_parse_vmf_document_rich` (line 7342) instead.

```python
# vmf_to_mapdsl.py:7660  ← actual entry point
def convert_vmf_text(vmf_text: str, phase: int = 6, ...) -> str:
    doc = _parse_vmf_document_rich(vmf_text)   # NOT _parse_vmf_document
    ...
```

The rich version is a near-verbatim copy of the original, with three
improvements: it uses `RichSolid`/`RichSide` (which preserve UV axes,
rotation, lightmapscale), it handles `func_detail` unwrapping
(line 7410–7415), and it stores visgroup/groupid metadata on the solid.

**Suggested fix:** Delete `_parse_vmf_document` (148–269). Also consider
renaming `_parse_vmf_document_rich` → `_parse_vmf_document` since there's
no longer a "non-rich" alternative. The accompanying `VmfDocument` /
`VmfEntity` dataclasses at lines 49–91 are still in use; keep them.

---

## 3. Critical: Four `compute_plane_normal` Implementations

**Files:** `map_utils.py:31`, `face_ref.py:163`, `scatter.py:77`, `emitter.py:150`, `displacement.py:76`
**Severity:** HIGH

The same geometric operation — *compute the unit outward normal of a
triangle/plane* — is implemented five times across the codebase. They
disagree on:

| Impl | Input | Sign | Degenerate handling |
| --- | --- | --- | --- |
| `map_utils.compute_plane_normal` | p1, p2, p3 | outward (un-normalized) | returns (0,0,0) silently |
| `face_ref.compute_plane_normal` | `Side` | **negated** to outward | prints to stderr, returns (0,0,1) |
| `scatter.compute_plane_normal` | `Plane` | **negated** to outward | prints to stderr, returns (0,0,1) |
| `emitter.compute_normal` (method) | `Plane` | **NOT negated** (returns inward) | returns (0,0,0) |
| `displacement.compute_face_normal` | 4-tuple of corners | outward (un-normalized) | returns (0,0,0) |

The `face_ref` and `scatter` versions both already delegate to
`map_utils.compute_plane_normal`, then *each independently* adds the
"normalize + warn on degenerate" wrapper. `emitter.compute_normal` is
the odd one out: it returns the *inward* normal (the cross product as-is
for MapDSL's CW-from-outside winding), which is opposite to the
documented "outward" convention used elsewhere. Callers must remember to
negate it (`scatter.find_face` line 128, `_apply_place_on` line 709 etc.).

**Why this matters:**
- New contributors must read 5 different functions to learn the winding
  convention.
- BUG-ME-014 (a documented bug in `face_ref.py:181`) and BUG-BE-007
  (`emitter.py:1078`) both stem from this exact confusion.

**Suggested fix:** Define one canonical `outward_normal(plane_or_side)`
in `map_utils.py` that takes a `Plane` and returns the outward unit
normal (negated cross product, with degenerate → `(0, 0, 1)` + warning
routed through a callback or returned alongside a sentinel). Replace
all four other definitions with thin wrappers that adapt the input
shape (`Side` → use `.plane`, 4-corners → use first 3).

---

## 4. High: Deprecated Wrappers Still Wired Into HELPERS Registry

**File:** `brush_helpers.py:1372, 2042, 2082, 2168, 2376`
**Severity:** HIGH

The file declares four helpers as deprecated:

| Function | Line | Deprecated-by |
| --- | --- | --- |
| `angled_wall` | 1372 | `box(..., angle=(...))` |
| `bevel` | 2042 | `chamfer(...)` |
| `clip_brush` | 2082 | `chamfer(...)` |
| `bevel_brush` | 2168 | `chamfer(...)` |

Each one `warnings.warn(...DeprecationWarning...)` on every call. Yet
they are still listed in the `HELPERS` dict (lines 2388, 2390, 2398, 2399)
which is what the parser's generic dispatch uses to resolve helper names.
This means **every time a user writes `bevel(...)` or `clip(...)` they
get a runtime warning**, but the code path is still alive and tested.

The wrapper bodies are also redundant: `_bevel_impl` (185 LOC, line 1853)
is invoked only by `bevel` (a deprecated wrapper) and by `chamfer` (the
replacement). Same for `_clip_brush_impl` (19 LOC, line 2062) and
`_bevel_brush_impl` (66 LOC, line 2102).

**Suggested fix:** Two options:
1. **Commit to the deprecation.** Set a removal date in the docstring,
   add a one-time warning per process (use `warnings.simplefilter("once")`),
   and stop maintaining the `_impl` variants separately — have the
   deprecated wrappers directly call `chamfer(...)` and delete the
   `_impl` functions. This already happens for `angled_wall` (which
   calls `box(...)`); apply the same pattern to the others.
2. **Drop the deprecation.** If backward compatibility is permanent,
   remove the `DeprecationWarning` (noise the user can't act on) and
   update the docstrings to say "see also: chamfer()" instead.

Either way, ~150 LOC of `_impl` indirection can go.

---

## 5. High: 30+ Functions Over 100 Lines

**File:** mostly `vmf_to_mapdsl.py` (29 of 32), `parser.py` (3), `emitter.py` (1), `brush_helpers.py` (1)
**Severity:** MEDIUM

A line-count sweep found 32 functions exceeding 100 lines. The worst
offenders (sorted by length):

| File:Line | Function | LOC | What it does |
| --- | --- | --- | --- |
| vmf_to_mapdsl.py:390 | `recognize_rotated_box` | 283 | Euler-angle decomposition with brute-force permutation search |
| parser.py:150 | `Parser.parse` | 239 | Top-level dispatch loop with 14 cases |
| vmf_to_mapdsl.py:5844 | `recognize_subtract_groups` | 236 | Legacy subtract-group detection |
| vmf_to_mapdsl.py:2073 | `recognize_chamfer` | 225 | Unified chamfer recognizer |
| vmf_to_mapdsl.py:3460 | `_try_angled_wall_cutter` | 218 | Cavity cutter classification |
| vmf_to_mapdsl.py:4423 | `_try_prism_cutter` | 215 | Cavity cutter classification |
| vmf_to_mapdsl.py:4115 | `_try_cylinder_cutter` | 204 | Cavity cutter classification |
| emitter.py:1304 | `VMFEmitter.emit` | 185 | Pre-emit pipeline (8 stages) + serialisation |
| brush_helpers.py:1499 | `_split_concave_profile` | 164 | Polygon split with axis-aligned fast path |
| parser.py:1185 | `parse_multi_brush_helper` | 155 | Multi-brush dispatch + CSG consumption marking |

**Why this matters:** None of these are inherently wrong, but functions
>150 LOC are hard to test in isolation, hard to review (one PR comment
can't anchor to a specific phase), and tend to accumulate local helpers
that hide intent. `VMFEmitter.emit` (lines 1304–1486) is a particularly
clear example: it interleaves (1) grid setup, (2) displacement
materialisation, (3) scatter expansion, (4) instance expansion,
(5) skybox generation, (6) spawn validation, (7) output validation,
(8) text serialisation — 8 distinct phases that should each be their
own method.

**Suggested fix:** For each long function, identify the phase boundaries
and extract `_phase_*` helpers. The cutter-classification functions
(`_try_bevel_cutter`, `_try_clip_cutter`, `_try_angled_wall_cutter`,
`_try_prism_cutter`, `_try_cylinder_cutter`) share an enormous amount
of structure (they all start with "find axis-aligned pair, then non-axis
faces, then compute cutter AABB") and could share a common
`_classify_cutter_template` with per-shape hooks.

---

## 6. Medium: `Parser.error()` vs `record_error()` Inconsistency

**File:** `parser.py:115` (definition), 39 callers
**Severity:** MEDIUM

The parser has two parallel error-reporting APIs:

```python
def error(self, msg, token=None):           # line 115 — raises SyntaxError
    raise SyntaxError(...)

def record_error(self, message, ...):        # line 75 — appends to self.errors
    self.errors.append(CompileError(...))
```

The documented design (per the §9.8 spec referenced in the docstring of
`record_error`) is "collect errors and recover, don't raise." Yet 39 call
sites use `self.error(...)` (which raises) and 25 use
`self.record_error(...)` (which collects). The `parse()` top-level loop
catches `SyntaxError` and converts it to a recorded error (line 376),
so the difference is invisible to end users, but the codebase reads as
two coexisting philosophies.

Worse: the `_recover_to_brace` method (line 93) is explicitly marked
"Currently unused" in its docstring, and `error()` is called from
`expect()`, `accept()`, `parse_value()`, `parse_coord()`, `parse_let()`,
`parse_brush()`, `parse_helper_call()`, `parse_multi_brush_helper()`,
`parse_face_override()`, `parse_side()`, `parse_entity()`,
`parse_place_on()`, `parse_cubemap_shortcut()`, etc.

**Suggested fix:** Convert every `self.error(msg, t)` call to
`self.record_error(class_name="syntax_error", message=msg)` followed by
`raise _RecoverableError()` (a private exception the top-level loop
already catches). Then `error()` can be deleted. The migration is
mechanical: 39 sites, each a one-liner change.

---

## 7. Medium: `parse_coord()` vs `_parse_coord_with_arith()`

**File:** `parser.py:487` and `parser.py:1105`
**Severity:** MEDIUM

Two coord parsers coexist. The legacy `parse_coord` (55 LOC) supports
only `+` / `-` arithmetic on `$var`. The newer `_parse_coord_with_arith`
(48 LOC) supports `*` / `/` / `+` / `-`. The docstring at line 478
explicitly notes that `parse_coord` has "the FE-006 implicit-addition bug"
and recommends using `_parse_coord_with_arith` everywhere.

A `grep` of the parser shows **20 call sites** of `parse_coord` and
**5 call sites** of `_parse_coord_with_arith`. Both are still in active
use; the bug-fix hasn't been propagated.

**Suggested fix:** Make `parse_coord` a thin alias for
`_parse_coord_with_arith` (or vice versa — pick the better name) and
delete the other. This is a behaviour-preserving change because
`_parse_coord_with_arith` is strictly more permissive.

---

## 8. Medium: Four Arg-Parser Functions Share 80% of Their Bodies

**File:** `parser.py:790, 854, 901, 964`
**Severity:** MEDIUM

| Function | LOC | Specifics |
| --- | --- | --- |
| `_parse_helper_args` | 64 | Generic helper args, no kwargs |
| `_parse_stairs_args` | 47 | + `step_depth=` / `material=` kwargs |
| `_parse_box_args` | 63 | + `angle=` / `material=` kwargs |
| `_parse_chamfer_args` | 101 | + `angle=` / `keep=` / `material=` kwargs |

Each function has the same outer skeleton:
```python
while peek != RPAREN and peek != EOF:
    if LPAREN:    args.append(parse_coord_with_arith())
    elif NUMBER:  args.append(float(...))
    elif STRING:  args.append(...)
    elif LBRACKET: args.append(parse_list())
    elif IDENT:
        if $var:        resolve_and_maybe_arith()
        elif ref:       args.append(_BrushRef(...))
        elif <kwarg>:  kwargs[...] = ...
        else:           args.append(...)
    if peek == COMMA: advance()
expect(RPAREN)
return args, kwargs
```

The only differences are the set of recognised kwargs (`stairs`:
`{step_depth, material}`; `box`: `{angle, material}`; `chamfer`:
`{angle, keep, material}`) and whether kwargs are returned at all.

The `_parse_chamfer_args` body (101 LOC) also has a 25-line dead
comment block at lines 980–1001 explaining that the lexer doesn't
tokenise `=` separately, then "Actually, looking at the lexer source,
'=' is not a recognized token" — but the lexer DOES have `EQUALS` as a
token type (`lexer.py:13`), and the code just below the comment uses
`TokenType.EQUALS`. The comment is stale and misleading.

**Suggested fix:** Define one `_parse_helper_args_with_kwargs(allowed_kwargs)`
function. Call it as `_parse_helper_args_with_kwargs({'angle', 'material'})`
from `box`, as `_parse_helper_args_with_kwargs({'step_depth', 'material'})`
from `stairs`, etc. Net savings: ~200 LOC.

---

## 9. Medium: `FACE_MAP` Duplicated Three Times in `brush_helpers.py`

**File:** `brush_helpers.py:1863, 2110, 2306`
**Severity:** MEDIUM

The exact same dict literal:
```python
FACE_MAP = {
    'top': ('z', 1), 'bottom': ('z', -1),
    'north': ('y', 1), 'south': ('y', -1),
    'east': ('x', 1), 'west': ('x', -1),
    '+z': ('z', 1), '-z': ('z', -1),
    '+y': ('y', 1), '-y': ('y', -1),
    '+x': ('x', 1), '-x': ('x', -1),
}
```
appears in `_bevel_impl`, `_bevel_brush_impl`, and
`_bevel_brush_impl_angle`. There's also a near-duplicate `face_map`
dict literal in `parser.py:1358` and a `normal_map` dict at
`parser.py:1425` that is a subset of the same data.

**Suggested fix:** Promote `FACE_MAP` to a module-level constant in
`map_utils.py` (alongside `AXIS_ALIASES`). Replace all 5 occurrences
with imports.

---

## 10. Medium: `_NON_CSG_MATERIALS` and `_NON_HELPER_MATERIALS` Are the Same Set

**File:** `vmf_to_mapdsl.py:282` and `:298`
**Severity:** LOW

```python
_NON_CSG_MATERIALS = {
    'tools/toolsplayerclip', 'tools/toolsskip', 'tools/toolstrigger',
    'tools/toolsblocklof', 'tools/toolsinvisible',
    'tools/toolsinvisibleladder', 'tools/toolsareaportal',
}
_NON_HELPER_MATERIALS = {
    'tools/toolsplayerclip', 'tools/toolsskip', 'tools/toolstrigger',
    'tools/toolsblocklof', 'tools/toolsinvisible',
    'tools/toolsinvisibleladder', 'tools/toolsareaportal',
}
```

Byte-for-byte identical. The two docstrings describe different *purposes*
(one for "skip CSG-subtract recognition", the other for "skip
helper-output recognition"), but the data is the same and they're used
in complementary code paths.

**Suggested fix:** Merge into one `_NON_GEOMETRY_MATERIALS` set with a
single docstring covering both purposes.

---

## 11. Medium: `self._map` Global State on Parser and Emitter

**File:** `parser.py:57, 152` and `emitter.py:39, 1306`
**Severity:** MEDIUM

Both `Parser` and `VMFEmitter` store the `MapFile` under test as
`self._map` and read it from methods that *should* be pure
(`_resolve_ref`, `_find_displacement_for_face`, `_displacement_placement`,
`_expand_instance`, `_apply_place_on`, etc.). This makes them
non-reentrant: you cannot run two parses concurrently in the same
process, and unit-testing any single method requires constructing a full
`MapFile`.

The emitter compounds this with `self._disp_by_brush` (line 1323) and
`self.side_registry` (line 37) — both populated during `emit()` but
read by methods like `_resolve_faceref_list_kv` that the spec says
should be idempotent.

**Suggested fix:** Pass `MapFile` (or a `BuildContext` containing it) as
an explicit argument to the methods that need it. Reserve `self` state
for genuinely emitter-wide configuration (ID counters, grid settings).

---

## 12. Low: Repeated Local Imports

**Files:** `emitter.py` (12× `import sys`), `brush_helpers.py` (9× `import math`, 4× `import numpy`, 4× `from scipy.spatial import ...`), `vmf_to_mapdsl.py` (5× `import math`)

These work but are noise. Python caches imports, so the runtime cost is
negligible, but they signal that the function was originally written
without checking what's already imported at module level.

**Suggested fix:** Move all `import math`, `import sys`, `import numpy
as np`, `from scipy.spatial import ConvexHull, HalfspaceIntersection`,
and `from scipy.optimize import linprog` to the top of each module that
uses them. Then delete the local imports.

---

## 13. Low: 21 `print(..., file=sys.stderr)` Calls in `emitter.py`

**File:** `emitter.py:360, 418, 489, 567, 596, 601, 610, 644, 653, 655, 681, 794, 1112, 1193, 1357, 1366, 1408, 1417`

The codebase already has a structured `CompileError` / `record_error`
pipeline (§9.8 spec). `emitter.py` uses it for some warnings
(`_validate_vmf_faces`, `_validate_player_spawns`) but bypasses it for
others (`place_on`, `face_ref`, `instance`, `displacement`,
`reachability`). The result is that a `--strict` build can promote some
warnings to errors but not others, and the `print_errors` filter in
`mapdsl.py:166` only sees the structured ones.

**Suggested fix:** Replace every `print(f"...: WARNING ...", file=sys.stderr)`
in the emitter with `m.errors.append(CompileError(severity="warning",
class_name=..., message=...))`. This requires the methods to have
access to `m` (the MapFile) — which they already do via `self._map`.

---

## 14. Low: Stale TODO and Removed-Heuristic Comments

**File:** `parser.py:1454`, `vmf_to_mapdsl.py:1442, 1424`

- `parser.py:1454` has `# TODO: apply align=fit (Phase 4 texture
  alignment, BUG-FE-014)` — open since at least Phase 4, and the file
  is now in Phase 6.
- `vmf_to_mapdsl.py:1424-1429` contains "(P3 D heuristic removed: 45°
  + high aspect ratio rejection)" — a 6-line comment explaining code
  that no longer exists.
- `vmf_to_mapdsl.py:1442` has "(P3 D heuristic removed:
  `_NON_HELPER_MATERIALS` check for angled_wall)" — but the check IS
  still there at line 1667. The comment contradicts the code.
- `vmf_to_mapdsl.py:1424-1429` documents a heuristic that was removed
  but the surrounding logic remains.

**Suggested fix:** File a tracking issue for the open TODO. Delete
"removed" comments — git history preserves them.

---

## Architectural Recommendations

Beyond the per-issue fixes above, three structural changes would have
outsized impact:

### A. Split `vmf_to_mapdsl.py` (7 800 LOC) into a Package

Suggested layout:
```
vmf_to_mapdsl/
  __init__.py            # re-exports convert_vmf_text, convert_file
  document.py            # VmfDocument, VmfEntity, VmfVisgroup, VmfCordon, VmfCamera
  rich_solid.py          # RichSide, RichSolid, _iter_rich_solids_in_block
  parse_vmf.py           # _parse_vmf_document (was _rich), _safe_float, _safe_int
  recognizers/
    __init__.py          # public recognize_* dispatch
    box.py               # recognize_box, recognize_rotated_box
    displacement.py      # recognize_displacement
    cylinder.py          # recognize_cylinder + _try_cylinder_cutter
    wedge.py             # recognize_wedge
    angled_wall.py       # recognize_angled_wall + _try_angled_wall_cutter
    prism.py             # recognize_prism + _try_prism_cutter
    chamfer.py           # recognize_chamfer, recognize_bevel, recognize_clip
    stairs.py            # recognize_stairs
    hollow.py            # recognize_hollow
    subtract.py          # recognize_subtract_groups, recognize_subtract_groups_via_face_db
    groups.py            # recognize_multi_brush_groups
  face_database.py       # FaceRecord, FaceDatabase, CutterCandidate
  emit.py                # MapDSLEmitter
```

This brings every file under ~800 LOC and makes the recognizers
individually testable. The current 7 800-line file has 67 top-level
functions, which is well beyond the limit where `grep`-based navigation
remains effective.

### B. Introduce a `Winding`/`Normal` Abstraction

Define a small `Normal` class (or `np.ndarray` of shape `(3,)` with a
`.outward` flag) and make every helper that computes or stores a
normal use it. The current mix of "outward tuples" / "inward tuples" /
"un-normalised tuples" / "numpy arrays" causes the kind of sign bugs
documented as BUG-ME-014, BUG-BE-007, BUG-ME-008, etc. (4 of the 54
BUG-* comments in the codebase are normal-sign bugs).

### C. Replace `MapDSLEmitter.stats` Dict with a `dataclass`

`vmf_to_mapdsl.py:6095` initialises `self.stats` as a dict with 13
string keys. Adding a new recognizer requires remembering to add a
key here AND a corresponding `if recognized: self.stats[kind] += 1`
in `emit_solid`. A `@dataclass class RecognitionStats` with a
`increment(kind: str)` method would prevent the dict from getting out
of sync (it currently has `'bevel'` and `'clip'` keys that are only
ever incremented in legacy_emit mode).

---

## Methodology

This review was conducted by:
1. Reading every file >200 LOC in full (`brush_helpers.py`,
   `emitter.py`, `parser.py`, `vmf_to_mapdsl.py`, `ast_nodes.py`,
   `face_ref.py`, `lexer.py`, `mapdsl.py`, `map_utils.py`).
2. Grepping for duplicated identifiers (`grep recognize_box`,
   `grep compute_plane_normal`, `grep FACE_MAP`, `grep make_box_sides`).
3. Counting function lengths with an `awk` script.
4. Cross-referencing call sites with definitions (`grep -n` on
   function names).
5. Spot-checking BUG-* comments to verify they document real issues
   and aren't stale.

No code was modified. All findings are observable from the source as
of the time of writing.
