#!/usr/bin/env python3
"""MapDSL Parser — recursive descent parser that builds an AST from tokens.

Supports the Phase 1 subset of MapDSL:
  - Header key=value pairs
  - brush "name" { side { ... } side { ... } ... }
  - entity classname "name" { keyvalues, brush { ... } }
  - cameras { camera { at (...) look (...) } }
  - cordon { mins (...) maxs (...) }
  - let var = value
  - // comments
"""
from __future__ import annotations
from mapdsl.frontend.lexer import Token, TokenType, lex
from mapdsl.frontend.ast_nodes import *


# Helpers that are written as a statement (`name(args) [as ident]`) and produce
# brushes.  Valid at top level and inside an entity block (a brush-entity solid
# can itself be a chamfered/clipped brush).
MULTI_HELPER_STATEMENTS = frozenset({
    'stairs', 'hollow', 'arch', 'revolve', 'subtract', 'intersect', 'union',
    'hull', 'array', 'mirror', 'translate', 'rotate', 'scale', 'shear',
    'clip', 'prism', 'bevel_brush', 'chamfer',
})


def _parse_coord_triple(text) -> tuple[float, float, float] | None:
    """Parse the string form of a coordinate (`parse_value` strips parens).

    Returns (x, y, z) or None if `text` is not three numbers.
    """
    if not isinstance(text, str):
        return None
    parts = text.split()
    if len(parts) != 3:
        return None
    try:
        return (float(parts[0]), float(parts[1]), float(parts[2]))
    except ValueError:
        return None


# Sentinel class for `ref("name")` brush references inside helper calls.
# The Parser tracks named brushes as they're parsed; when a helper call
# uses `ref("wall1")`, we resolve it to the Brush object at call time.
class _BrushRef:
    """A brush reference — resolved to a Brush object by the parser."""
    def __init__(self, name: str):
        self.name = name


# Texture alignment modes (spec §6.3): world/face/fit plus Hammer's justify
# buttons (L/R/T/B/C, with `center` as an alias for C).
ALIGN_MODES = frozenset({'world', 'face', 'fit'})
JUSTIFY_MODES = frozenset({'L', 'R', 'T', 'B', 'C'})
_ALIGN_ALIASES = {'center': 'C', 'left': 'L', 'right': 'R',
                  'top': 'T', 'bottom': 'B'}
ALL_ALIGN_MODES = ALIGN_MODES | JUSTIFY_MODES


def _normalize_align(value) -> str | None:
    """Return a canonical align mode, or None if it is not one."""
    text = str(value).strip()
    text = _ALIGN_ALIASES.get(text.lower(), text)
    if text.lower() in ALIGN_MODES:
        return text.lower()
    if text.upper() in JUSTIFY_MODES:
        return text.upper()
    return None


def _truthy(value) -> bool:
    """Interpret a MapDSL boolean-ish value (`hidden = true`)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() not in ('false', '0', 'no', 'off', '')


class Parser:
    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.pos = 0
        self.variables: dict = {}
        # Track named brushes for ref("name") resolution.
        # Maps brush name → Brush object. Populated as brushes are parsed.
        self._brush_registry: dict = {}
        # Phase 5 §9.8: collected errors. We append to this instead of raising.
        self.errors: list = []
        # Phase 5 §4.17: prefab registry (name → Prefab object)
        self._prefab_registry: dict = {}
        # Phase 5 §16.8: preset registry (name → Preset object)
        self._preset_registry: dict = {}
        # Phase 5 §4.17: include visited-set (for circular include detection)
        self._include_stack: list = []   # list of absolute file paths
        # §9.4.1 path resolution: the project root (directory of the top-level
        # file, used for `/`-rooted includes) and the directory of the file
        # currently being parsed (used for relative includes).
        self._root_dir: str | None = None
        self._current_dir: str | None = None
        # Phase 4.1 (ROADMAP.md): optional FGD class database. When present it
        # supplies spawnflag bit values, and classname/keyvalue validation
        # becomes possible.  None = behave exactly as before (hardcoded table).
        self.fgd = None
        # Classname of the entity currently being parsed, so spawnflag names
        # can be resolved against the right class.
        self._entity_class = None

    def _resolve_ref(self, arg):
        """If arg is a _BrushRef, resolve it to a Brush from the registry.
        If arg is a list, resolve each element. Otherwise return arg unchanged.

        For nested CSG: when a ref name matches multiple brushes (e.g.
        subtract(...) as step1 produces 3 brushes), return a LIST of
        all matching brushes so the next subtract can carve each one.
        """
        if isinstance(arg, _BrushRef):
            # For nested CSG: a previous subtract(...) as step1 might have
            # produced multiple brushes named "step1". The _brush_registry
            # only keeps the LAST one (dict overwrite). Search m.brushes
            # for ALL brushes with that name.
            if hasattr(self, '_map') and self._map:
                matches = [b for b in self._map.brushes if b.name == arg.name]
                if len(matches) > 1:
                    return matches  # Return list for nested CSG
            brush = self._brush_registry.get(arg.name)
            if brush is None:
                self.record_error(
                    class_name="undefined_brush_in_face_ref",
                    message=f'ref({arg.name!r}): brush {arg.name!r} not found. '
                             "Brushes must be declared before being referenced.",
                )
                from mapdsl.frontend.ast_nodes import Brush
                return Brush(sides=[])
            return brush
        elif isinstance(arg, list):
            return [self._resolve_ref(a) for a in arg]
        return arg

    def record_error(self, message: str, class_name: str = "syntax_error",
                      severity: str = "error", line: int = 0, col: int = 0,
                      block_kind: str = "", block_name: str = ""):
        """Record a compiler error/warning/info (per spec §9.8).

        Does NOT raise — the parser continues and collects more errors.
        """
        from mapdsl.frontend.ast_nodes import CompileError
        if line == 0:
            t = self.peek()
            line = t.line
            col = t.col
        err = CompileError(
            severity=severity, class_name=class_name, message=message,
            line=line, col=col, block_kind=block_kind, block_name=block_name,
        )
        self.errors.append(err)

    def _recover_to_brace(self):
        """Skip tokens until we hit a `}` (matching the current block's end)
        or EOF. Used for error recovery — lets the parser continue past a
        broken block and report errors in subsequent blocks.

        Currently unused — the parser uses `_recover_to_top_level` instead.
        Kept here in case future block-level recovery is needed.
        """
        depth = 0
        while self.peek().type != TokenType.EOF:
            t = self.peek()
            if t.type == TokenType.LBRACE:
                depth += 1
                self.advance()
            elif t.type == TokenType.RBRACE:
                if depth == 0:
                    return   # stop at the closing brace of the current block
                depth -= 1
                self.advance()
            else:
                self.advance()

    def error(self, msg: str, token: Token = None):
        """OLD error method — raises SyntaxError. Kept for backward-compat
        but prefer record_error() for new code.
        """
        t = token or self.peek()
        raise SyntaxError(f"Parse error at line {t.line}:{t.col}: {msg} (got {t.type.name} {t.value!r})")

    def peek(self, offset: int = 0) -> Token:
        idx = self.pos + offset
        return self.tokens[idx] if idx < len(self.tokens) else self.tokens[-1]

    def advance(self) -> Token:
        t = self.peek()
        self.pos += 1
        return t

    def expect(self, ttype: TokenType, value: str = None) -> Token:
        t = self.peek()
        if t.type != ttype:
            self.error(f"expected {ttype.name}", t)
        if value is not None and t.value != value:
            self.error(f"expected {value!r}", t)
        return self.advance()

    def accept(self, ttype: TokenType, value: str = None) -> bool:
        t = self.peek()
        if t.type != ttype:
            return False
        if value is not None and t.value != value:
            return False
        self.advance()
        return True

    # ─── Top-level parse ──────────────────────────────────────────

    def parse(self) -> MapFile:
        m = MapFile()
        self._map = m
        m.variables = self.variables

        while self.peek().type != TokenType.EOF:
            t = self.peek()

            # Skip standalone comments
            if t.type == TokenType.COMMENT:
                self.advance()
                continue

            # Wrap each top-level statement in try/except for error recovery.
            # If a statement fails to parse, record the error and skip to the
            # next top-level boundary.
            try:
                if t.type == TokenType.IDENT and t.value == 'let':
                    self.parse_let()
                    continue

                # brush "name" { ... }
                if t.type == TokenType.IDENT and t.value == 'brush':
                    brush = self.parse_brush()
                    m.brushes.append(brush)
                    # Register the brush by name for ref("name") lookups.
                    if brush.name:
                        self._brush_registry[brush.name] = brush
                    continue

                # Multi-brush helpers
                if (t.type == TokenType.IDENT
                        and t.value in MULTI_HELPER_STATEMENTS
                        and self.peek(1).type == TokenType.LPAREN):
                    m.brushes.extend(self._parse_multi_helper_statement())
                    continue

                # entity classname "name" { ... }
                if t.type == TokenType.IDENT and t.value == 'entity':
                    ent = self.parse_entity()
                    m.entities.append(ent)
                    continue

                # cameras { ... } — block form (existing)
                if t.type == TokenType.IDENT and t.value == 'cameras':
                    m.cameras = self.parse_cameras()
                    continue

                # camera at (...) look (...) — spec §4.2 top-level camera statement
                if t.type == TokenType.IDENT and t.value == 'camera' \
                        and self.peek(1).type == TokenType.IDENT and self.peek(1).value == 'at':
                    cam = self._parse_camera_stmt()
                    if cam:
                        m.cameras.append(cam)
                    continue

                # cordon on/off — spec §4.2 top-level cordon statement
                # (check BEFORE the block form `cordon { ... }`)
                if t.type == TokenType.IDENT and t.value == 'cordon' \
                        and self.peek(1).type == TokenType.IDENT \
                        and self.peek(1).value in ('on', 'off'):
                    cordon = self._parse_cordon_stmt()
                    if cordon:
                        m.cordons.append(cordon)
                    continue

                # cordon { ... } — block form (existing)
                if t.type == TokenType.IDENT and t.value == 'cordon':
                    m.cordons.append(self.parse_cordon())
                    continue

                # grids { ... }
                if t.type == TokenType.IDENT and t.value == 'grids':
                    m.grids = self.parse_grids()
                    continue

                # visgroup "name" { color = ...; visgroup "child" { ... } }
                # §4.12 top-level visgroup declaration
                if t.type == TokenType.IDENT and t.value == 'visgroup' \
                        and self.peek(1).type == TokenType.STRING:
                    vg = self._parse_visgroup_decl()
                    if vg:
                        m.visgroups.append(vg)
                    continue

                # reach_point "name" at (x y z) — mark a point the player
                # should be able to reach from any info_player_start.
                # The reachability validator runs at emit time and warns
                # if no plausible path exists.
                if t.type == TokenType.IDENT and t.value == 'reach_point' \
                        and self.peek(1).type == TokenType.STRING:
                    rp = self._parse_reach_point()
                    if rp:
                        m.reach_points.append(rp)
                    continue

                # preview { ... } — §18 compile-time preview config
                if t.type == TokenType.IDENT and t.value == 'preview' \
                        and self.peek(1).type == TokenType.LBRACE:
                    pv = self._parse_preview_decl()
                    if pv:
                        m.preview_config = pv
                    continue

                # scatter "name" { ... }
                if t.type == TokenType.IDENT and t.value == 'scatter':
                    sc = self.parse_scatter()
                    m.scatters.append(sc)
                    continue

                # preset "name" { ... } — §16.8 reusable scatter config
                if t.type == TokenType.IDENT and t.value == 'preset' \
                        and self.peek(1).type == TokenType.STRING:
                    pf = self._parse_preset_decl()
                    if pf is not None:
                        m.presets.append(pf)
                        self._preset_registry[pf.name] = pf
                    continue

                # displacement "name" { ... }
                if t.type == TokenType.IDENT and t.value == 'displacement':
                    disp = self.parse_displacement()
                    m.displacements.append(disp)
                    continue

                # §4.17 Prefab/include system
                if t.type == TokenType.IDENT and t.value == 'include':
                    self._parse_include(m)
                    continue

                if t.type == TokenType.IDENT and t.value == 'prefab':
                    pf = self._parse_prefab()
                    m.prefabs.append(pf)
                    self._prefab_registry[pf.name] = pf
                    continue

                if t.type == TokenType.IDENT and t.value == 'instance':
                    inst = self._parse_instance()
                    if inst is not None:
                        m.instances.append(inst)
                    continue

                # cubemap at (...) [sides = [...]]
                if t.type == TokenType.IDENT and t.value == 'cubemap':
                    ent = self.parse_cubemap_shortcut()
                    m.entities.append(ent)
                    continue

                # §7.3 entity shortcuts
                if t.type == TokenType.IDENT and t.value in (
                    'light', 'light_spot', 'light_environment',
                    'player_spawn', 'prop', 'ladder',
                    'trigger_multiple', 'trigger_once', 'trigger_teleport', 'trigger_push',
                ):
                    ent = self.parse_entity_shortcut(t.value)
                    if ent is not None:
                        m.entities.append(ent)
                    continue

                # `skybox "name"` — header shortcut (only if followed by a string)
                # `skybox = auto` or `skybox = sky_day01_01` is handled as a
                # regular header key=value below.
                if (t.type == TokenType.IDENT and t.value == 'skybox'
                        and self.peek(1).type == TokenType.STRING):
                    self.advance()
                    sky_name = self.expect(TokenType.STRING).value
                    m.header['skyname'] = sky_name
                    continue

                # group "name" { brush/entity ... } / hidden { ... } (§11)
                if t.type == TokenType.IDENT and t.value == 'group':
                    self.advance()
                    gname = None
                    if self.peek().type in (TokenType.STRING, TokenType.IDENT):
                        gname = self.advance().value
                    self._parse_container(group=gname)
                    continue
                if (t.type == TokenType.IDENT and t.value == 'hidden'
                        and self.peek(1).type == TokenType.LBRACE):
                    self.advance()
                    self._parse_container(hidden=True)
                    continue

                # Header key = value
                if t.type == TokenType.IDENT:
                    key = self.advance().value
                    self.expect(TokenType.EQUALS)
                    val = self.parse_value()
                    m.header[key] = val
                    continue

                # Unrecognized token — record error and skip.
                self.record_error(
                    class_name="unexpected_token",
                    message=f"unexpected token at top level: {t.type.name} {t.value!r}",
                )
                self.advance()

            except SyntaxError as e:
                # Error recovery: record the error and skip to the next
                # top-level boundary.
                self.record_error(
                    class_name="parse_error",
                    message=str(e),
                )
                self._recover_to_top_level()

        # §11.6: displacement validation needs the whole map (base brushes,
        # brush entities), so it runs once parsing is finished. Errors land in
        # the same list as syntax errors, which keeps `compile`/`check` exit
        # codes honest.
        if m.displacements:
            try:
                import mapdsl.midend.displacement as _disp_mod
                self.errors.extend(_disp_mod.validate(m))
            except Exception as e:      # never let validation mask a parse
                self.record_error(
                    class_name="displacement_validation_failed",
                    severity="warning",
                    message=f"displacement validation crashed: {e}",
                )

        # Copy collected errors to the MapFile.
        m.errors = self.errors
        return m

    def _parse_container(self, group: str | None = None,
                         hidden: bool = False) -> None:
        """Parse a ``group "name" { ... }`` or ``hidden { ... }`` body.

        Children are tagged and appended to the map.  Nested blocks are
        allowed; the innermost ``group`` name wins and ``hidden`` is sticky.
        """
        m = self._map
        self.expect(TokenType.LBRACE)
        shortcut_kinds = {
            'light', 'light_spot', 'light_environment', 'player_spawn', 'prop',
            'ladder', 'trigger_multiple', 'trigger_once', 'trigger_teleport',
            'trigger_push',
        }
        while self.peek().type not in (TokenType.RBRACE, TokenType.EOF):
            t = self.peek()
            if t.type == TokenType.COMMENT:
                self.advance()
                continue
            if t.type == TokenType.IDENT and t.value == 'brush':
                brush = self.parse_brush()
                brush.group = group
                brush.hidden = brush.hidden or hidden
                m.brushes.append(brush)
                if brush.name:
                    self._brush_registry[brush.name] = brush
                continue
            if (t.type == TokenType.IDENT
                    and t.value in MULTI_HELPER_STATEMENTS
                    and self.peek(1).type == TokenType.LPAREN):
                for brush in self._parse_multi_helper_statement():
                    brush.group = group
                    brush.hidden = brush.hidden or hidden
                    m.brushes.append(brush)
                continue
            if t.type == TokenType.IDENT and t.value == 'entity':
                ent = self.parse_entity()
                ent.group = group
                ent.hidden = ent.hidden or hidden
                m.entities.append(ent)
                continue
            if t.type == TokenType.IDENT and t.value in shortcut_kinds:
                ent = self.parse_entity_shortcut(t.value)
                if ent is not None:
                    ent.group = group
                    ent.hidden = ent.hidden or hidden
                    m.entities.append(ent)
                continue
            if t.type == TokenType.IDENT and t.value == 'cubemap':
                ent = self.parse_cubemap_shortcut()
                ent.group = group
                ent.hidden = ent.hidden or hidden
                m.entities.append(ent)
                continue
            if t.type == TokenType.IDENT and t.value == 'displacement':
                m.displacements.append(self.parse_displacement())
                continue
            if t.type == TokenType.IDENT and t.value == 'group':
                self.advance()
                child = group
                if self.peek().type in (TokenType.STRING, TokenType.IDENT):
                    child = self.advance().value
                self._parse_container(group=child, hidden=hidden)
                continue
            if t.type == TokenType.IDENT and t.value == 'hidden':
                self.advance()
                self._parse_container(group=group, hidden=True)
                continue
            self.record_error(
                class_name="container_unsupported_item",
                message=(f"{t.value!r} is not supported inside a group/hidden "
                         "block (expected brush, entity, displacement or a "
                         "nested block)"),
            )
            self.advance()
        self.expect(TokenType.RBRACE)

    def _parse_multi_helper_statement(self) -> list:
        """Parse `stairs(...)`, `chamfer(ref(...), ...) as name`, etc.

        Used both at top level and inside an `entity { }` block, because the
        reverse converter can emit a helper for a brush-entity solid (a
        chamfered `func_areaportal` brush, for example).  The caller owns the
        destination list; consumed `ref(...)` brushes are marked by
        `parse_multi_brush_helper` and are filtered out by the entity path.
        """
        multi_brushes = self.parse_multi_brush_helper()
        # BUG-ME-006: optional `as <name>` so multi-brush helper output can
        # be referenced via face-refs like `stairs1.treads`.
        if (self.peek().type == TokenType.IDENT
                and self.peek().value == 'as'):
            self.advance()   # consume `as`
            group_name = self.expect(TokenType.IDENT).value
            # For single-brush transforms (clip, bevel_brush) the `as` name
            # IS the brush name.  Multi-brush helpers prefix each sub-brush:
            # stairs() as s1 -> s1_step_0, s1_step_1, ...
            if len(multi_brushes) == 1:
                multi_brushes[0].name = group_name
            elif len(multi_brushes) > 1:
                for b in multi_brushes:
                    b.name = f"{group_name}_{b.name}" if b.name else group_name
            # If multi_brushes is empty (e.g. subtract where cutter == parent),
            # there is nothing to name.
            for b in multi_brushes:
                b.helper_params['_group_name'] = group_name
        # Optional trailing attribute block, so a multi-brush helper can be
        # marked as detail geometry:
        #     revolve([...], "z", 32) { func = detail }
        # Without this, rings/stairs/arches made by a helper had no way to
        # become func_detail, which is the single largest vis optimisation in
        # Source.  Brush blocks already accept `func = detail`; this gives the
        # same attribute to every brush the helper returned.
        if self.peek().type == TokenType.LBRACE:
            attrs = self._parse_multi_helper_attrs()
            for b in multi_brushes:
                if 'func' in attrs:
                    b.func = attrs['func']
                if 'grid' in attrs:
                    b.grid = attrs['grid']
        # Register all sub-brushes by name for ref() lookups.
        for b in multi_brushes:
            if b.name:
                self._brush_registry[b.name] = b
        return multi_brushes

    def _parse_multi_helper_attrs(self) -> dict:
        """Parse `{ func = detail; grid = structure }` after a helper call."""
        self.expect(TokenType.LBRACE)
        attrs = {}
        while self.peek().type not in (TokenType.RBRACE, TokenType.EOF):
            t = self.peek()
            if t.type == TokenType.IDENT:
                key = self.advance().value
                self.expect(TokenType.EQUALS)
                value = self.parse_value()
                if key in ('func', 'grid'):
                    attrs[key] = value
                else:
                    self.record_error(
                        class_name="unknown_helper_attribute",
                        message=(
                            f"unknown helper attribute {key!r} after {value!r}; "
                            "only `func` and `grid` are accepted"
                        ),
                    )
            elif t.type == TokenType.COMMA:
                self.advance()
            else:
                self.advance()
        self.expect(TokenType.RBRACE)
        return attrs

    def _recover_to_top_level(self):
        """Skip tokens until we reach a likely top-level statement boundary.

        Heuristic: skip until we see an IDENT that's a known top-level keyword
        (brush, entity, scatter, displacement, etc.) at brace depth 0, or EOF.
        """
        depth = 0
        TOP_LEVEL_KEYWORDS = {
            'brush', 'entity', 'cameras', 'cordon', 'grids', 'scatter',
            'displacement', 'cubemap', 'light', 'light_spot', 'light_environment',
            'player_spawn', 'prop', 'ladder', 'trigger_multiple', 'trigger_once',
            'trigger_teleport', 'trigger_push',
            'skybox', 'let', 'include', 'prefab', 'instance', 'preset',
            'visgroup', 'preview',
        } | MULTI_HELPER_STATEMENTS
        while self.peek().type != TokenType.EOF:
            t = self.peek()
            if t.type == TokenType.LBRACE:
                depth += 1
                self.advance()
            elif t.type == TokenType.RBRACE:
                depth -= 1
                self.advance()
                if depth <= 0:
                    depth = 0
            elif depth == 0 and t.type == TokenType.IDENT and t.value in TOP_LEVEL_KEYWORDS:
                return   # likely start of a new top-level statement
            else:
                self.advance()

    # ─── Value parsing ─────────────────────────────────────────────

    def _resolve_var_ref(self, token_value: str):
        """Resolve a `$name` reference (BUG-FE-019 fix).

        Returns the resolved value (str/float/Coord) from `self.variables`,
        or `None` if undefined (the caller is expected to record_error).
        """
        var_name = token_value[1:]   # strip leading '$'
        if var_name not in self.variables:
            return None
        return self.variables[var_name]

    def _format_var_value(self, var_val) -> str:
        """Format a variable's stored value for use as a VMF KV string.

        BUG-FE-018: previously `str(var_val)` was used, which on a `Coord`
        object returns `"(1 2 3)"` (with parens) — VMF parsers expect
        `"1 2 3"`. Now we special-case Coord.
        """
        from mapdsl.frontend.ast_nodes import Coord
        if isinstance(var_val, Coord):
            return f"{var_val.x} {var_val.y} {var_val.z}"
        return str(var_val)

    def parse_value(self) -> str:
        """Parse a value: string, number, ident, coord, or bare triple (x y z)."""
        t = self.peek()
        if t.type == TokenType.STRING:
            self.advance()
            return t.value
        if t.type == TokenType.NUMBER:
            # Could be a single number or a bare triple (x y z)
            parts = [self.advance().value]
            while self.peek().type == TokenType.NUMBER:
                parts.append(self.advance().value)
            return ' '.join(parts)
        if t.type == TokenType.IDENT:
            self.advance()
            if t.value.startswith('$'):
                # BUG-FE-019: record an error for undefined $var rather than
                # silently returning the literal "$name" string.
                var_val = self._resolve_var_ref(t.value)
                if var_val is None:
                    self.record_error(
                        class_name="undefined_variable",
                        message=f"variable {t.value!r} is not defined — "
                                "declare it with `let` before using it",
                    )
                    return t.value   # fall back to literal for recovery
                return self._format_var_value(var_val)
            # Could be followed by more tokens (e.g. "StartsOpen" or "0 1 0")
            return t.value
        if t.type == TokenType.LPAREN:
            # BUG-FE-021: previously used parse_coord (which only supports
            # `+`/`-` arithmetic and has the FE-006 implicit-addition bug).
            # _parse_coord_with_arith supports `*`, `/`, `+`, `-` and is the
            # canonical coord parser used everywhere else.
            coord = self._parse_coord_with_arith()
            return f"{coord.x} {coord.y} {coord.z}"
        # Handle | as part of spawnflags (already handled separately)
        if t.type == TokenType.IDENT and t.value == '|':
            self.advance()
            return '|'
        self.error("expected a value", t)

    def parse_coord(self) -> Coord:
        """Parse (x y z) — space-separated values inside parens.
        Supports variable references and arithmetic: ($var + 8)"""
        self.expect(TokenType.LPAREN)
        parts = []
        while self.peek().type != TokenType.RPAREN and self.peek().type != TokenType.EOF:
            t = self.peek()
            if t.type == TokenType.NUMBER:
                parts.append(float(self.advance().value))
            elif t.type == TokenType.IDENT and t.value.startswith('$'):
                self.advance()
                # BUG-FE-019: report undefined $var instead of silently
                # defaulting to 0.
                var_val = self._resolve_var_ref(t.value)
                if var_val is None:
                    self.record_error(
                        class_name="undefined_variable",
                        message=f"variable {t.value!r} is not defined — "
                                "declare it with `let` before using it",
                    )
                    base_val = 0.0
                elif isinstance(var_val, (int, float)):
                    base_val = float(var_val)
                else:
                    # Variable holds a non-numeric value (string/Coord) —
                    # cannot be used as a coord component.
                    self.record_error(
                        class_name="variable_not_numeric",
                        message=f"variable {t.value!r} = {var_val!r} cannot be used as a coordinate component",
                    )
                    base_val = 0.0
                # Check for arithmetic: $var + 8 or $var - 4
                if self.peek().type == TokenType.IDENT and self.peek().value == '+':
                    self.advance()
                    num = self.expect(TokenType.NUMBER)
                    base_val += float(num.value)
                elif self.peek().type == TokenType.IDENT and self.peek().value == '-':
                    self.advance()
                    num = self.expect(TokenType.NUMBER)
                    base_val -= float(num.value)
                parts.append(base_val)
            elif t.type == TokenType.IDENT and t.value in ('+', '-'):
                sign = self.advance().value
                num = self.expect(TokenType.NUMBER)
                parts.append(float(sign + num.value))
            else:
                break

        while len(parts) < 3:
            parts.append(0.0)
        self.expect(TokenType.RPAREN)
        return Coord(parts[0], parts[1], parts[2])

    # ─── let binding ───────────────────────────────────────────────

    def parse_let(self):
        self.expect(TokenType.IDENT, 'let')
        name = self.expect(TokenType.IDENT).value
        self.expect(TokenType.EQUALS)
        t = self.peek()
        if t.type == TokenType.STRING:
            self.advance()
            self.variables[name] = t.value
        elif t.type == TokenType.NUMBER:
            self.advance()
            # BUG-FE-017: previously consumed only ONE number, so `let origin = 1 2 3`
            # stored origin=1.0 and left "2 3" as orphan tokens. Now we consume
            # the bare triple (mirrors parse_value's NUMBER branch).
            parts = [t.value]
            while self.peek().type == TokenType.NUMBER:
                parts.append(self.advance().value)
            if len(parts) == 1:
                self.variables[name] = float(parts[0])
            else:
                # Store as a Coord so downstream $var resolution knows it's a
                # 3D vector (BUG-FE-018 fix makes _format_var_value emit
                # "x y z" without parens).
                self.variables[name] = Coord(float(parts[0]),
                                             float(parts[1]) if len(parts) > 1 else 0.0,
                                             float(parts[2]) if len(parts) > 2 else 0.0)
        elif t.type == TokenType.LPAREN:
            coord = self.parse_coord()
            self.variables[name] = coord
        elif t.type == TokenType.IDENT:
            self.advance()
            # BUG-FE-016: previously stored the literal "$w" string for
            # chained $var references. Now we resolve the variable and
            # store the resolved value (so `let x = $w` works).
            if t.value.startswith('$'):
                var_val = self._resolve_var_ref(t.value)
                if var_val is None:
                    self.record_error(
                        class_name="undefined_variable",
                        message=f"variable {t.value!r} is not defined — "
                                "declare it with `let` before using it",
                    )
                    self.variables[name] = t.value   # fall back to literal for recovery
                else:
                    self.variables[name] = var_val
            else:
                self.variables[name] = t.value
        else:
            self.error("expected value after let")

    # ─── Brush parsing ─────────────────────────────────────────────

    def parse_brush(self) -> Brush:
        self.expect(TokenType.IDENT, 'brush')

        # Optional name
        name = None
        if self.peek().type == TokenType.STRING:
            name = self.advance().value

        # Optional attributes before {
        brush = Brush(name=name)

        # Parse pre-brace attributes: func = detail, grid = structure
        while self.peek().type == TokenType.IDENT and self.peek().value in ('func', 'grid', 'comment', 'hidden'):
            attr = self.advance().value
            self.expect(TokenType.EQUALS)
            val = self.parse_value()
            if attr == 'func':
                brush.func = val
            elif attr == 'grid':
                brush.grid = val
            elif attr == 'comment':
                brush.comment = val
            elif attr == 'hidden':
                brush.hidden = _truthy(val)

        self.expect(TokenType.LBRACE)

        # Parse sides (face definitions) or sub-brushes
        while self.peek().type != TokenType.RBRACE:
            t = self.peek()

            if t.type == TokenType.IDENT and t.value == 'side':
                side = self.parse_side()
                brush.sides.append(side)
                continue

            if t.type == TokenType.IDENT and t.value == 'brush':
                # Nested brush (rare, but valid)
                sub = self.parse_brush()
                brush.sides.extend(sub.sides)
                continue

            # Brush attributes (func, grid, mat, align, scale, lock,
            # lightmapscale, smoothing, comment)
            if t.type == TokenType.IDENT and t.value in ('func', 'grid', 'comment', 'hidden', 'mat', 'align', 'scale', 'lock', 'lightmapscale', 'rotate_texture', 'smooth', 'smoothing') and self.peek(1).type == TokenType.EQUALS:
                attr = self.advance().value
                self.expect(TokenType.EQUALS)
                val = self.parse_value()
                if attr == 'func':
                    brush.func = val
                elif attr == 'grid':
                    brush.grid = val
                elif attr == 'comment':
                    brush.comment = val
                elif attr == 'hidden':
                    brush.hidden = _truthy(val)
                elif attr == 'mat':
                    # Set material on all sides that don't have an explicit material
                    for s in brush.sides:
                        if not hasattr(s, '_explicit_mat') or not s._explicit_mat:
                            s.material = val
                    brush.helper_params['mat'] = val
                elif attr == 'align':
                    mode = _normalize_align(val)
                    if mode is None:
                        self.record_error(
                            class_name="invalid_align_mode",
                            severity="warning",
                            message=(f"align = {val!r} is not one of "
                                     "world | face | fit | L | R | T | B | C "
                                     "— using world"),
                            block_kind="brush", block_name=brush.name or '',
                        )
                        mode = 'world'
                    brush.helper_params['align'] = mode
                elif attr == 'rotate_texture':
                    try:
                        brush.helper_params['rotate_texture'] = float(val)
                    except (TypeError, ValueError):
                        self.record_error(
                            class_name="invalid_texture_rotation",
                            message=f"rotate_texture = {val!r} is not a number",
                            block_kind="brush", block_name=brush.name or '',
                        )
                elif attr == 'scale':
                    # `scale = 0.25` — texture scale (spec §4.3). It is the VMF
                    # `uaxis` scale field, NOT a geometry scale, so it must not
                    # be confused with the top-level `scale(ref("b"), ...)`.
                    try:
                        brush.helper_params['tex_scale'] = float(val)
                    except (TypeError, ValueError):
                        self.record_error(
                            class_name="invalid_texture_scale",
                            message=f"scale = {val!r} is not a number",
                            block_kind="brush", block_name=brush.name or '',
                        )
                elif attr == 'lock':
                    brush.helper_params['lock'] = val not in (False, 'false', 0)
                elif attr == 'lightmapscale':
                    for s in brush.sides:
                        s.lightmapscale = int(float(val))
                elif attr in ('smooth', 'smoothing'):
                    for s in brush.sides:
                        s.smoothing_groups = int(float(val))
                continue

            # Per-face override: face +x { mat = "..." } etc.
            if t.type == TokenType.IDENT and t.value == 'face':
                self.parse_face_override(brush)
                continue

            # Multi-brush / transform helpers — return list of Brushes or
            # a transformed Brush that should NOT be flattened into a
            # single brush's sides list. They must be used at top level
            # (or assigned to a `let`/variable).
            # See dispatch list at parser.py:164-169 for the canonical set.
            # Check BEFORE the generic helper-call branch below, otherwise
            # the generic branch matches first and silently flattens.
            _MULTI_BRUSH_HELPERS = (
                'stairs', 'hollow',
                'arch', 'revolve',
                'subtract', 'intersect', 'union', 'hull',
                'array', 'mirror', 'translate', 'rotate', 'scale', 'shear',
                'clip',
            )
            if t.type == TokenType.IDENT and t.value in _MULTI_BRUSH_HELPERS and self.peek(1).type == TokenType.LPAREN:
                # Use record_error (not error()) so we can recover by skipping
                # past the helper(args) call and continuing inside the brush block.
                # error() would raise SyntaxError, which the outer try/except
                # catches and recovers from by skipping to a top-level boundary —
                # but that leaves the helper() call in the stream, causing a
                # downstream TypeError when parse() re-dispatches it.
                self.record_error(
                    class_name="multi_brush_in_brush_block",
                    message=f"{t.value}() generates multiple brushes or transforms an input brush — use it at top level, not inside a brush block",
                )
                # Skip the helper name and its argument list (...)
                self.advance()  # consume the helper name
                if self.peek().type == TokenType.LPAREN:
                    # Skip everything until the matching RPAREN
                    depth = 1
                    self.advance()  # consume (
                    while depth > 0 and self.peek().type != TokenType.EOF:
                        if self.peek().type == TokenType.LPAREN:
                            depth += 1
                        elif self.peek().type == TokenType.RPAREN:
                            depth -= 1
                        self.advance()
                continue

            # Brush helper call: box(...), cube(...), wedge(...), etc.
            if t.type == TokenType.IDENT and self.peek(1).type == TokenType.LPAREN:
                helper_sides = self.parse_helper_call()
                brush.sides.extend(helper_sides)
                continue

            self.error("expected 'side', helper call, or '}' in brush block", t)

        self.expect(TokenType.RBRACE)

        # Apply any deferred face overrides now that all sides are populated.
        # (BUG-FE-012: previously overrides were applied immediately during
        # parsing, so a `face +z { ... }` appearing BEFORE the helper call
        # was silently dropped because brush.sides was empty.)
        self._apply_pending_face_overrides(brush)
        return brush

    def _invoke_helper(self, helper_name: str, fn, args: list, kwargs: dict | None = None):
        """Call a brush helper, turning bad user arguments into compile errors.

        Helpers raise TypeError (wrong arity) or ValueError (impossible
        shape) for malformed input; leaking those as a Python traceback
        turns a typo into a crash.  Internal bugs still surface because
        only those two exception types are caught.
        """
        try:
            return fn(*args, **(kwargs or {}))
        except (TypeError, ValueError) as exc:
            self.record_error(
                class_name="helper_argument_error",
                message=f"{helper_name}(): {exc}",
            )
            return []

    def parse_helper_call(self) -> list[Side]:
        """Parse a brush helper call like box((min), (max)) or cylinder((center), r, h, n).
        Returns a list of Side objects."""
        import mapdsl.midend.brush_helpers as brush_helpers

        helper_name = self.expect(TokenType.IDENT).value
        self.expect(TokenType.LPAREN)

        # Phase B: chamfer() needs dedicated kwarg parsing (angle=, keep=, material=)
        if helper_name == 'chamfer':
            args, kwargs = self._parse_chamfer_args()
            if helper_name not in brush_helpers.HELPERS:
                self.error(f"unknown brush helper: {helper_name}")
            resolved_args = [self._resolve_ref(a) for a in args]
            fn = brush_helpers.HELPERS[helper_name]
            result = self._invoke_helper(helper_name, fn, resolved_args, kwargs)
            if isinstance(result, list) and result and isinstance(result[0], Brush):
                self.record_error(
                    class_name="multi_brush_helper_in_brush_context",
                    message=f"{helper_name}() returns multiple brushes — use it at top level",
                )
                return []
            return result

        _KWARG_HELPERS = {'box', 'cylinder', 'wedge', 'prism', 'angled_wall',
                          'frustum'}
        if helper_name in _KWARG_HELPERS:
            args, kwargs = self._parse_box_args()
            if helper_name == 'prism':
                args = self._remap_prism_profile(args)
            if helper_name not in brush_helpers.HELPERS:
                self.error(f"unknown brush helper: {helper_name}")
            resolved_args = [self._resolve_ref(a) for a in args]
            fn = brush_helpers.HELPERS[helper_name]
            result = self._invoke_helper(helper_name, fn, resolved_args, kwargs)
            # Handle concave prism returning list[Brush] instead of list[Side]
            if isinstance(result, list) and result and isinstance(result[0], Brush):
                # Flatten all brush sides into a single list
                all_sides = []
                for b in result:
                    all_sides.extend(b.sides)
                return all_sides
            return result

        args = self._parse_helper_args()

        # Call the appropriate helper function
        if helper_name not in brush_helpers.HELPERS:
            self.error(f"unknown brush helper: {helper_name}")

        # Resolve any ref("name") brush references in args.
        resolved_args = [self._resolve_ref(a) for a in args]

        fn = brush_helpers.HELPERS[helper_name]
        result = self._invoke_helper(helper_name, fn, resolved_args)
        # Helpers that return list[Side] (box, cube, wedge, cylinder, polyhedron, extrude)
        # vs list[Brush] (stairs, hollow, arch, revolve, array, subtract, union, etc.)
        # We need to return list[Side] here. Multi-brush helpers should NOT
        # be called via parse_helper_call — they should be top-level decls
        # (caught earlier in parse_brush via _MULTI_BRUSH_HELPERS guard).
        # BUG-FE-023: previously a list[Brush] result was silently flattened
        # into one brush's sides list, producing an invalid non-convex
        # 48-sided (or worse) brush. Now we raise an error so the user
        # knows they need to move the helper to top level.
        if isinstance(result, list) and result and isinstance(result[0], Brush):
            self.record_error(
                class_name="multi_brush_helper_in_brush_context",
                message=(
                    f"{helper_name}() returns multiple brushes — "
                    "use it at top level (not inside a brush, displacement "
                    "base, or trigger brush block)"
                ),
            )
            # Return an empty side list so parsing continues. The error
            # has already been recorded; the resulting brush will have no
            # sides (invalid, but downstream emitter will catch it).
            return []
        return result

    def _parse_helper_args(self) -> list:
        """Parse a comma-separated list of helper arguments.

        Handles: Coord (in parens), Number, String, IDENT, $var, ref("name"),
        list-of-coords [(c1), (c2), ...], and $param arithmetic
        ($var * N, $var / N, $var + N, $var - N).
        """
        args = []
        while self.peek().type != TokenType.RPAREN and self.peek().type != TokenType.EOF:
            t = self.peek()
            if t.type == TokenType.LPAREN:
                # Could be a coord with $var arithmetic inside: ($w / 2 0 0)
                coord = self._parse_coord_with_arith()
                args.append(coord)
            elif t.type == TokenType.NUMBER:
                args.append(float(self.advance().value))
            elif t.type == TokenType.STRING:
                args.append(self.advance().value)
            elif t.type == TokenType.LBRACKET:
                # Could be a coord list [(x y z), ...] or a brush ref list
                # [ref("name1"), ref("name2"), ...]. Peek ahead to decide.
                if self.peek(1).type == TokenType.IDENT and self.peek(1).value == 'ref':
                    args.append(self._parse_brush_ref_list())
                else:
                    args.append(self._parse_coord_list())
            elif t.type == TokenType.IDENT:
                val = t.value
                if val.startswith('$'):
                    self.advance()
                    # BUG-FE-019: report undefined $var instead of silently
                    # passing the literal "$name" string to the helper.
                    var_val = self._resolve_var_ref(val)
                    if var_val is None:
                        self.record_error(
                            class_name="undefined_variable",
                            message=f"variable {val!r} is not defined — "
                                    "declare it with `let` before using it",
                        )
                        result = val   # fall back to literal for recovery
                    elif isinstance(var_val, (int, float)):
                        result = float(var_val)
                    else:
                        result = var_val
                    # Check for arithmetic: $var * N, $var / N, $var + N, $var - N
                    result = self._try_arith(result)
                    args.append(result)
                elif val == 'ref':
                    self.advance()
                    self.expect(TokenType.LPAREN)
                    ref_name = self.expect(TokenType.STRING).value
                    self.expect(TokenType.RPAREN)
                    args.append(_BrushRef(ref_name))
                else:
                    self.advance()
                    args.append(val)
            else:
                # Unknown token inside helper args — skip to avoid infinite loop.
                self.advance()
            if self.peek().type == TokenType.COMMA:
                self.advance()

        self.expect(TokenType.RPAREN)
        return args

    def _parse_stairs_args(self) -> tuple:
        """Parse stairs() arguments with optional step_depth= kwarg.

        Syntax: stairs(width, height, count, "dir", "mat", step_depth=N)
        Returns (args, kwargs) where args is [width, height, count, direction, ...]
        and kwargs is {'step_depth': float, 'material': str}.
        """
        args = []
        kwargs = {}
        while self.peek().type != TokenType.RPAREN and self.peek().type != TokenType.EOF:
            t = self.peek()

            if t.type == TokenType.NUMBER:
                args.append(float(self.advance().value))
            elif t.type == TokenType.STRING:
                args.append(self.advance().value)
            elif t.type == TokenType.IDENT:
                val = t.value
                if val == 'ref':
                    self.advance()
                    self.expect(TokenType.LPAREN)
                    ref_name = self.expect(TokenType.STRING).value
                    self.expect(TokenType.RPAREN)
                    args.append(_BrushRef(ref_name))
                elif val in ('step_depth', 'material', 'angle'):
                    # Kwarg: consume the name, '=', and the value
                    self.advance()
                    if self.peek().type == TokenType.EQUALS:
                        self.advance()
                    if self.peek().type == TokenType.NUMBER:
                        kwargs[val] = float(self.advance().value)
                    elif self.peek().type == TokenType.LPAREN:
                        # Parse as coord tuple: (rx ry rz)
                        coord = self._parse_coord_with_arith()
                        kwargs[val] = coord
                    elif self.peek().type == TokenType.STRING:
                        kwargs[val] = self.advance().value
                    else:
                        self.advance()
                else:
                    self.advance()
                    args.append(val)
            else:
                self.advance()

            if self.peek().type == TokenType.COMMA:
                self.advance()

        self.expect(TokenType.RPAREN)
        return args, kwargs

    def _parse_box_args(self) -> tuple:
        """Parse box() arguments with optional angle= kwarg.

        Syntax: box((min) (max), "mat", angle=(rx ry rz))
        Returns (args, kwargs) where args is [min_coord, max_coord, ...]
        and kwargs is {'angle': (rx, ry, rz), 'material': str}.

        Reuses the chamfer kwarg parsing approach.
        """
        args = []
        kwargs = {}
        from mapdsl.frontend.ast_nodes import Coord
        while self.peek().type != TokenType.RPAREN and self.peek().type != TokenType.EOF:
            t = self.peek()

            if t.type == TokenType.LPAREN:
                coord = self._parse_coord_with_arith()
                args.append(coord)
            elif t.type == TokenType.LBRACKET:
                # Profile list [(x y), ...] or brush ref list [ref("name"), ...]
                if self.peek(1).type == TokenType.IDENT and self.peek(1).value == 'ref':
                    args.append(self._parse_brush_ref_list())
                else:
                    args.append(self._parse_coord_list())
            elif t.type == TokenType.IDENT and t.value.startswith('$'):
                # §4.16.1: `$param` (and `$param * N`) as a positional arg.
                args.append(self._parse_var_arg())
            elif t.type == TokenType.NUMBER:
                args.append(float(self.advance().value))
            elif t.type == TokenType.STRING:
                args.append(self.advance().value)
            elif t.type == TokenType.IDENT:
                val = t.value
                if val == 'ref':
                    self.advance()
                    self.expect(TokenType.LPAREN)
                    ref_name = self.expect(TokenType.STRING).value
                    self.expect(TokenType.RPAREN)
                    args.append(_BrushRef(ref_name))
                elif val in ('angle', 'material', 'scale', 'shear', 'origin'):
                    # Kwarg: consume the name, '=', and the value
                    self.advance()  # consume the kwarg name
                    if self.peek().type == TokenType.EQUALS:
                        self.advance()  # consume '='
                    # Parse the value
                    if self.peek().type == TokenType.NUMBER:
                        # angle might be a single number or a coord tuple
                        # For angle=(rx ry rz), the lexer produces LPAREN NUMBER ... RPAREN
                        # but we're at NUMBER, so this might be a single-number kwarg
                        kwargs[val] = float(self.advance().value)
                    elif (self.peek().type == TokenType.IDENT
                          and self.peek().value.startswith('$')):
                        kwargs[val] = self._parse_var_arg()
                    elif (self.peek().type == TokenType.IDENT
                          and self.peek().value in ('-', '+')):
                        kwargs[val] = self._parse_scalar_with_arith()
                    elif self.peek().type == TokenType.LPAREN:
                        if val == 'shear':
                            # shear can have 3 or 6 elements — use the tuple parser
                            # which returns ALL numbers (not just the first 3)
                            kwargs[val] = self._parse_tuple_with_arith()
                        else:
                            # angle, scale: always 3-element → use Coord parser
                            coord = self._parse_coord_with_arith()
                            kwargs[val] = coord
                    elif self.peek().type == TokenType.STRING:
                        kwargs[val] = self.advance().value
                    elif self.peek().type == TokenType.IDENT:
                        kwargs[val] = self.advance().value
                    else:
                        self.advance()  # skip unknown
                else:
                    self.advance()
                    args.append(val)
            else:
                self.advance()

            if self.peek().type == TokenType.COMMA:
                self.advance()

        self.expect(TokenType.RPAREN)
        return args, kwargs

    def _remap_prism_profile(self, args) -> list:
        """Phase 5.2b: route text-path prism profile pairs into the right slots.

        Profiles are emitted as `(a b)` pairs (first two numbers inside
        parens) in the perpendicular plane. `parse_coord` fills them into
        Coord(x=a, y=b, z=0) regardless of axis, while `brush_helpers.prism`
        reads the profile from the two cross-section slots:
        axis 'z' → (x, y), axis 'x' → (y, z), axis 'y' → (x, z).

        Without this remap every text-authored prism on axis 'x'/'y' kept
        only the second pair component and degenerated to a razor-thin
        solid whose walls all shared a point — exactly the shape the
        recognition guard then (correctly) refused to reproduce. The remap
        only runs for plain 2D pairs (a Coord with z == 0); coordinates
        from $vars or 3D literals pass through untouched.
        """
        from mapdsl.frontend.ast_nodes import Coord
        if not args:
            return args
        profile = args[0]
        axis = args[2] if len(args) > 2 else 'z'
        if not isinstance(axis, str) or not isinstance(profile, list):
            return args
        if any(isinstance(c, _BrushRef) for c in profile):
            return args
        out = []
        for c in profile:
            if not isinstance(c, Coord) or getattr(c, 'z', 0.0) != 0.0:
                out.append(c)
                continue
            a, b = c.x, c.y
            if axis == 'x':
                out.append(Coord(0.0, a, b))
            elif axis == 'y':
                out.append(Coord(a, 0.0, b))
            elif axis == 'z':
                out.append(Coord(a, b, 0.0))
            else:
                out.append(c)
        return [out] + list(args[1:])

    def _parse_chamfer_args(self) -> tuple:
        """Parse chamfer() arguments with optional kwargs (angle=, keep=, material=).

        Returns (args, kwargs) where args is the positional list and kwargs
        is a dict of keyword arguments.

        Handles the same positional arg types as _parse_helper_args, plus:
        - IDENT followed by '=' → keyword argument (angle=30, keep="negative", material="stone")
        """
        args = []
        kwargs = {}
        while self.peek().type != TokenType.RPAREN and self.peek().type != TokenType.EOF:
            t = self.peek()

            # Check for kwarg: IDENT '=' value
            if t.type == TokenType.IDENT and not t.value.startswith('$') and t.value != 'ref':
                # Peek ahead for '=' (which the lexer might tokenize as IDENT or as part of the value)
                # In MapDSL, kwargs are written as: angle=30, keep="negative"
                # The lexer tokenizes 'angle' as IDENT, '=' as... let me check
                # Actually, '=' might not be a separate token type. Let me check.
                # The lexer has: IDENT, NUMBER, STRING, LPAREN, RPAREN, LBRACKET, RBRACKET, COMMA
                # '=' is not in the token list — it would be tokenized as part of the IDENT
                # or as an unknown character.
                #
                # Actually, looking at the lexer source, '=' is not a recognized token.
                # The MapDSL syntax uses '=' for assignments like: mat = "stone", grid = "1"
                # These are parsed at the statement level, not inside helper calls.
                #
                # For chamfer kwargs, we need to use a different approach.
                # The design doc says: "only angle=NUMBER is a kwarg"
                # But the parser can't handle '=' inside helper args.
                #
                # Solution: parse kwargs as IDENT IDENT pairs where the first IDENT
                # is the kwarg name (e.g., "angle") and the next token is the value.
                # The '=' is optional — if present, it's consumed as an unknown token.
                #
                # Actually, let me check if the lexer handles '=' at all:
                pass  # fall through to normal parsing

            if t.type == TokenType.LPAREN:
                coord = self._parse_coord_with_arith()
                args.append(coord)
            elif t.type == TokenType.NUMBER:
                args.append(float(self.advance().value))
            elif t.type == TokenType.STRING:
                args.append(self.advance().value)
            elif t.type == TokenType.LBRACKET:
                if self.peek(1).type == TokenType.IDENT and self.peek(1).value == 'ref':
                    args.append(self._parse_brush_ref_list())
                else:
                    args.append(self._parse_coord_list())
            elif t.type == TokenType.IDENT:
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
                    result = self._try_arith(result)
                    args.append(result)
                elif val == 'ref':
                    self.advance()
                    self.expect(TokenType.LPAREN)
                    ref_name = self.expect(TokenType.STRING).value
                    self.expect(TokenType.RPAREN)
                    args.append(_BrushRef(ref_name))
                elif val in ('angle', 'keep', 'material'):
                    # Kwarg: consume the name, '=', and the value
                    self.advance()  # consume the kwarg name
                    # Expect '=' (the lexer produces TokenType.EQUALS for '=')
                    if self.peek().type == TokenType.EQUALS:
                        self.advance()  # consume '='
                    # Parse the value
                    if self.peek().type == TokenType.NUMBER:
                        kwargs[val] = float(self.advance().value)
                    elif self.peek().type == TokenType.STRING:
                        kwargs[val] = self.advance().value
                    elif self.peek().type == TokenType.IDENT:
                        kwargs[val] = self.advance().value
                    else:
                        self.advance()  # skip unknown
                else:
                    self.advance()
                    args.append(val)
            else:
                self.advance()

            if self.peek().type == TokenType.COMMA:
                self.advance()

        self.expect(TokenType.RPAREN)
        return args, kwargs

    def _try_arith(self, base_value) -> float:
        """Apply any trailing `op operand` pairs to a scalar.

        Handles chains such as `$height / $steps * 2` (§4.16.1 bare form): each
        operator is consumed together with a NUMBER or `$var` operand, left to
        right. Stops as soon as the next token is not an operator, so a coord
        like `($w / 2 0 0)` keeps its component boundaries.
        """
        if not isinstance(base_value, (int, float)):
            return base_value
        value = float(base_value)
        while True:
            t = self.peek()
            if t.type != TokenType.IDENT or t.value not in ('*', '/', '+', '-'):
                return value
            nxt = self.peek(1)
            if nxt.type == TokenType.NUMBER:
                self.advance()          # operator
                self.advance()          # operand
                n = float(nxt.value)
            elif nxt.type == TokenType.IDENT and nxt.value.startswith('$'):
                self.advance()          # operator
                self.advance()          # operand
                ov = self._resolve_var_ref(nxt.value)
                if not isinstance(ov, (int, float)):
                    return value
                n = float(ov)
            else:
                return value
            if t.value == '*':
                value *= n
            elif t.value == '/':
                if n != 0:
                    value /= n
            elif t.value == '+':
                value += n
            else:
                value -= n

    def _parse_var_arg(self):
        """A `$var` used as a helper argument.

        Numeric variables go through `_parse_scalar_with_arith` (so `$w / 2`
        works); string variables — the common `box(min, max, $mat)` form — are
        passed through as-is; anything else is returned unchanged.
        """
        t = self.peek()
        val = self._resolve_var_ref(t.value)
        if val is None:
            self.advance()
            self.record_error(
                class_name="undefined_variable",
                message=f"variable {t.value!r} is not defined — "
                        "declare it with `let` before using it",
            )
            return t.value
        if isinstance(val, str):
            self.advance()
            return val
        if isinstance(val, (int, float)):
            return self._parse_scalar_with_arith()
        self.advance()
        return val

    def _parse_scalar_with_arith(self) -> float:
        """Parse one numeric component: `[-]NUMBER`, `[-]$var`, plus arithmetic.

        Covers the spec's `-$width / 2` form as well as `$height / $steps`.
        Returns 0.0 (after recording a diagnostic) for undefined or
        non-numeric variables so parsing can continue.
        """
        sign = 1.0
        if (self.peek().type == TokenType.IDENT
                and self.peek().value in ('+', '-')):
            if self.peek().value == '-':
                sign = -1.0
            self.advance()
        t = self.peek()
        if t.type == TokenType.NUMBER:
            # No `_try_arith` here: `(-8 -4 0)` must stay two components, not
            # become `-8 - 4`. Arithmetic only follows `$var` (§4.16.1).
            self.advance()
            return sign * float(t.value)
        if t.type == TokenType.IDENT and t.value.startswith('$'):
            self.advance()
            val = self._resolve_var_ref(t.value)
            if val is None:
                self.record_error(
                    class_name="undefined_variable",
                    message=f"variable {t.value!r} is not defined — "
                            "declare it with `let` before using it",
                )
                return 0.0
            if not isinstance(val, (int, float)):
                self.record_error(
                    class_name="variable_not_numeric",
                    message=f"variable {t.value!r} = {val!r} cannot be used "
                            "as a coordinate component",
                )
                return 0.0
            return sign * self._try_arith(float(val))
        return 0.0

    def _parse_coord_with_arith(self) -> 'Coord':
        """Parse a coord that may contain $var arithmetic: ($w / 2 0 0).

        Each component can be: a number, a $var, or $var followed by
        * N or / N.
        """
        from mapdsl.frontend.ast_nodes import Coord
        self.expect(TokenType.LPAREN)
        parts = []
        while self.peek().type != TokenType.RPAREN and self.peek().type != TokenType.EOF:
            t = self.peek()
            if t.type == TokenType.NUMBER:
                parts.append(float(self.advance().value))
            elif t.type == TokenType.IDENT and t.value.startswith('$'):
                parts.append(self._parse_scalar_with_arith())
            elif t.type == TokenType.IDENT and t.value in ('+', '-'):
                # `-8` or `-$width / 2` — a signed component.
                parts.append(self._parse_scalar_with_arith())
            else:
                break
        while len(parts) < 3:
            parts.append(0.0)
        self.expect(TokenType.RPAREN)
        return Coord(parts[0], parts[1], parts[2])

    def _parse_tuple_with_arith(self) -> tuple:
        """Parse a tuple of arbitrary length that may contain $var arithmetic.

        Unlike _parse_coord_with_arith (which always returns a 3-element Coord),
        this returns ALL parsed numbers as a tuple. Used for shear=(sxy sxz syx syz szx szy)
        which needs 6 elements.
        """
        self.expect(TokenType.LPAREN)
        parts = []
        while self.peek().type != TokenType.RPAREN and self.peek().type != TokenType.EOF:
            t = self.peek()
            if t.type == TokenType.NUMBER:
                parts.append(float(self.advance().value))
            elif t.type == TokenType.IDENT and t.value.startswith('$'):
                parts.append(self._parse_scalar_with_arith())
            elif t.type == TokenType.IDENT and t.value in ('+', '-'):
                parts.append(self._parse_scalar_with_arith())
            else:
                break
        self.expect(TokenType.RPAREN)
        return tuple(parts)

    def _parse_brush_ref_list(self) -> list:
        """Parse [ref("name1"), ref("name2"), ...] — a list of brush refs."""
        self.expect(TokenType.LBRACKET)
        refs = []
        while self.peek().type != TokenType.RBRACKET:
            if self.peek().type == TokenType.IDENT and self.peek().value == 'ref':
                self.advance()
                self.expect(TokenType.LPAREN)
                ref_name = self.expect(TokenType.STRING).value
                self.expect(TokenType.RPAREN)
                refs.append(_BrushRef(ref_name))
            elif self.peek().type == TokenType.COMMA:
                self.advance()
            else:
                self.error("expected ref('name') or ',' in brush ref list", self.peek())
                self.advance()
        self.expect(TokenType.RBRACKET)
        return refs

    def _parse_coord_list(self) -> list:
        """Parse [(x y z), (x y z), ...] — a list of Coord objects."""
        self.expect(TokenType.LBRACKET)
        coords = []
        while self.peek().type != TokenType.RBRACKET:
            if self.peek().type == TokenType.LPAREN:
                coords.append(self.parse_coord())
            elif self.peek().type == TokenType.COMMA:
                self.advance()
            else:
                self.error("expected (x y z) or ',' in coord list", self.peek())
        self.expect(TokenType.RBRACKET)
        return coords

    def parse_multi_brush_helper(self) -> list[Brush]:
        """Parse a multi-brush helper like stairs(w, h, count, dir) or hollow(min, max, t).
        Returns a list of Brush objects."""
        import mapdsl.midend.brush_helpers as brush_helpers

        # Track current brushes for multi-brush ref resolution (nested CSG)
        self._current_brushes = self._map.brushes if hasattr(self, '_map') and self._map else []

        helper_name = self.expect(TokenType.IDENT).value
        self.expect(TokenType.LPAREN)

        # Phase B: chamfer() needs dedicated kwarg parsing (angle=, keep=, material=)
        if helper_name == 'chamfer':
            args, kwargs = self._parse_chamfer_args()
            if helper_name not in brush_helpers.HELPERS:
                self.error(f"unknown helper: {helper_name}")
            # Handle ref consumption (same as clip/bevel_brush)
            csg_input_names = set()
            for arg in args:
                if isinstance(arg, _BrushRef):
                    csg_input_names.add(arg.name)
            resolved_args = [self._resolve_ref(a) for a in args]
            fn = brush_helpers.HELPERS[helper_name]
            result = fn(*resolved_args, **kwargs)
            # Mark consumed brushes
            if csg_input_names:
                for name in csg_input_names:
                    if hasattr(self, '_map') and self._map:
                        for b in self._map.brushes:
                            if b.name == name:
                                b.helper_params['_csg_consumed'] = True
                    # Entity brushes are not in m.brushes, so always mark the
                    # registry entry as well (it points at the same object).
                    brush = self._brush_registry.get(name)
                    if brush is not None:
                        brush.helper_params['_csg_consumed'] = True
            # Return as list[Brush]
            if isinstance(result, list) and result and isinstance(result[0], Brush):
                return result
            elif isinstance(result, list) and result and isinstance(result[0], Side):
                return [Brush(sides=result)]
            elif isinstance(result, Brush):
                return [result]
            elif isinstance(result, list) and not result:
                return []
            else:
                return [result] if result is not None else []

        # stairs() with optional step_depth=/angle= kwarg
        if helper_name == 'stairs':
            args, kwargs = self._parse_stairs_args()
            if helper_name not in brush_helpers.HELPERS:
                self.error(f"unknown helper: {helper_name}")
            resolved_args = [self._resolve_ref(a) for a in args]
            fn = brush_helpers.HELPERS[helper_name]
            result = fn(*resolved_args, **kwargs)
            if isinstance(result, list) and result and isinstance(result[0], Brush):
                return result
            elif isinstance(result, list) and result and isinstance(result[0], Side):
                return [Brush(sides=result)]
            elif isinstance(result, Brush):
                return [result]
            elif isinstance(result, list) and not result:
                return []
            else:
                return [result] if result is not None else []

        # arch() with optional origin= kwarg (rings need a vertical placement;
        # the helper's own z is centred on 0).
        if helper_name == 'arch':
            args, kwargs = self._parse_box_args()
            if helper_name not in brush_helpers.HELPERS:
                self.error(f"unknown helper: {helper_name}")
            resolved_args = [self._resolve_ref(a) for a in args]
            fn = brush_helpers.HELPERS[helper_name]
            result = fn(*resolved_args, **kwargs)
            return result if isinstance(result, list) else [result]

        # hollow() with optional angle= kwarg (uses _parse_box_args for coord support)
        if helper_name == 'hollow':
            args, kwargs = self._parse_box_args()
            if helper_name not in brush_helpers.HELPERS:
                self.error(f"unknown helper: {helper_name}")
            resolved_args = [self._resolve_ref(a) for a in args]
            fn = brush_helpers.HELPERS[helper_name]
            result = fn(*resolved_args, **kwargs)
            if isinstance(result, list) and result and isinstance(result[0], Brush):
                return result
            elif isinstance(result, list) and result and isinstance(result[0], Side):
                return [Brush(sides=result)]
            elif isinstance(result, Brush):
                return [result]
            elif isinstance(result, list) and not result:
                return []
            else:
                return [result] if result is not None else []

        args = self._parse_helper_args()

        if helper_name not in brush_helpers.HELPERS:
            self.error(f"unknown helper: {helper_name}")

        # Track which brush names are consumed as inputs.
        # CSG ops AND transforms (mirror/translate/rotate/scale/array) consume
        # their input brushes — the original is replaced by the result.
        csg_input_names = set()
        # Check for a `consume` argument (3rd arg to subtract).
        # Default: consume=True (cutters are removed from output).
        # If consume=False, cutters are kept visible in the map.
        # For subtract: the FIRST argument (the brush being carved) is ALWAYS
        # consumed. The CUTTERS (second arg) are consumed only if consume=true.
        # consume=false means "keep the cutter brushes visible" (e.g. for
        # window frames, door frames that should remain in the map).
        keep_cutters = False
        if helper_name == 'subtract' and len(args) >= 3:
            third = args[2]
            if isinstance(third, bool):
                keep_cutters = not third
            elif isinstance(third, (int, float)):
                keep_cutters = not bool(third)
            elif isinstance(third, str):
                keep_cutters = third.lower() in ('false', '0', 'no', 'keep')

        if helper_name in ('subtract', 'intersect', 'hull', 'union',
                            'mirror', 'translate', 'rotate', 'scale', 'shear', 'clip', 'bevel_brush'):
            for i, arg in enumerate(args):
                if isinstance(arg, _BrushRef):
                    # First arg to subtract is always consumed (it's the brush being carved)
                    # For other transforms (clip, bevel_brush, etc.), the input is always consumed
                    if helper_name == 'subtract' and i == 0:
                        csg_input_names.add(arg.name)
                    elif helper_name == 'subtract' and i == 1 and not keep_cutters:
                        csg_input_names.add(arg.name)
                    elif helper_name == 'subtract' and i == 1 and keep_cutters:
                        pass  # keep the cutter visible
                    else:
                        csg_input_names.add(arg.name)
                elif isinstance(arg, list):
                    # Multi-target subtract: [ref("B1"), ref("B2"), ...]
                    for sub_arg in arg:
                        if isinstance(sub_arg, _BrushRef):
                            if not keep_cutters:
                                csg_input_names.add(sub_arg.name)
        # array() also consumes its input but produces multiple copies
        if helper_name == 'array':
            for arg in args:
                if isinstance(arg, _BrushRef):
                    csg_input_names.add(arg.name)

        # Resolve any ref("name") brush references in args.
        resolved_args = [self._resolve_ref(a) for a in args]

        fn = brush_helpers.HELPERS[helper_name]
        result = fn(*resolved_args)

        # For CSG operations: mark the input brushes as consumed so
        # the emitter skips them. We do this by setting a flag on the
        # brush objects themselves.
        if csg_input_names:
            for name in csg_input_names:
                # Consume ALL brushes with this name (handles multi-brush results)
                if hasattr(self, '_map') and self._map:
                    for b in self._map.brushes:
                        if b.name == name:
                            b.helper_params['_csg_consumed'] = True
                # Also mark the registry entry: entity brushes live only there.
                brush = self._brush_registry.get(name)
                if brush is not None:
                    brush.helper_params['_csg_consumed'] = True

        # Multi-brush helpers return lists of Brush objects
        if isinstance(result, list) and result and isinstance(result[0], Brush):
            return result
        # Single brush helpers wrapped in a list
        elif isinstance(result, list) and result and isinstance(result[0], Side):
            return [Brush(sides=result)]
        elif isinstance(result, Brush):
            return [result]
        elif isinstance(result, list) and not result:
            # Empty result (e.g., subtract where cutter == parent produces
            # no fragments). Return empty list — the `as` clause handler
            # will skip naming since there are no brushes.
            return []
        else:
            return [result] if result is not None else []

    def parse_face_override(self, brush: Brush):
        """Parse a per-face override: face +x { mat = "..." align = fit }

        BUG-FE-012: Previously, override application iterated brush.sides
        immediately — if the override appeared BEFORE the helper call that
        creates the sides (e.g., `face +z {mat=...}; box((0 0 0), (10 10 10))`),
        brush.sides was empty and the override was silently dropped.

        We now DEFER application: collect overrides in
        brush.helper_params['_pending_face_overrides'] and apply them
        in a post-pass once the brush block is fully parsed.
        """
        self.expect(TokenType.IDENT, 'face')

        # Face selector: +x, -x, +y, -y, +z, -z, top, bottom, north, south, east, west
        face_sel = self.expect(TokenType.IDENT).value

        # Normalize to axis direction
        face_map = {
            'top': '+z', 'bottom': '-z',
            'north': '+y', 'south': '-y',
            'east': '+x', 'west': '-x',
            '+x': '+x', '-x': '-x', '+y': '+y', '-y': '-y', '+z': '+z', '-z': '-z',
        }
        target_normal = face_map.get(face_sel.lower(), face_sel)

        self.expect(TokenType.LBRACE)

        override_mat = None
        override_align = None
        override_lightmap = None
        override_scale = None
        override_uaxis = None
        override_vaxis = None
        override_rotation = None

        while self.peek().type != TokenType.RBRACE:
            t = self.peek()
            if t.type == TokenType.IDENT:
                key = self.advance().value
                self.expect(TokenType.EQUALS)
                if key in ('uaxis', 'vaxis'):
                    # Explicit Valve 220 projection (spec §6.4):
                    # `uaxis = [x y z offset] scale`.
                    axis = self.parse_axis()
                    if key == 'uaxis':
                        override_uaxis = axis
                    else:
                        override_vaxis = axis
                    continue
                val = self.parse_value()
                if key == 'mat':
                    override_mat = val
                elif key == 'align':
                    mode = _normalize_align(val)
                    if mode is None:
                        self.record_error(
                            class_name="invalid_align_mode",
                            severity="warning",
                            message=(f"align = {val!r} is not one of "
                                     "world | face | fit | L | R | T | B | C "
                                     "— using world"),
                            block_kind="brush", block_name=brush.name or '',
                        )
                        mode = 'world'
                    override_align = mode
                elif key == 'rotate_texture':
                    try:
                        override_rotation = float(val)
                    except (TypeError, ValueError):
                        self.record_error(
                            class_name="invalid_texture_rotation",
                            message=f"rotate_texture = {val!r} is not a number",
                            block_kind="brush", block_name=brush.name or '',
                        )
                elif key == 'scale':
                    try:
                        override_scale = float(val)
                    except (TypeError, ValueError):
                        self.record_error(
                            class_name="invalid_texture_scale",
                            message=f"scale = {val!r} is not a number",
                            block_kind="brush", block_name=brush.name or '',
                        )
                elif key == 'lightmapscale':
                    override_lightmap = int(float(val))
            else:
                self.error("expected key=value in face override", t)

        self.expect(TokenType.RBRACE)

        # Defer application — store on brush and apply after the brush body
        # is fully parsed (see _apply_pending_face_overrides).
        pending = brush.helper_params.setdefault('_pending_face_overrides', [])
        pending.append({
            'face_sel': face_sel,
            'target_normal': target_normal,
            'mat': override_mat,
            'align': override_align,
            'lightmap': override_lightmap,
            'scale': override_scale,
            'uaxis': override_uaxis,
            'vaxis': override_vaxis,
            'rotation': override_rotation,
        })

    def _apply_pending_face_overrides(self, brush: Brush):
        """Apply deferred face overrides (BUG-FE-012 fix).

        Called from parse_brush() AFTER all sides/helper-calls have been
        consumed, so brush.sides is fully populated. This guarantees that
        `face +z { mat = "X" }; box((0 0 0), (10 10 10))` (override BEFORE
        the helper call) and the reverse order both work correctly.
        """
        pending = brush.helper_params.pop('_pending_face_overrides', None)
        if not pending:
            return
        if not brush.sides:
            # Nothing to apply to — at least warn the user.
            self.record_error(
                class_name="face_override_no_sides",
                message=f"face override(s) on brush {brush.name!r} have no sides to apply to — brush is empty",
            )
            return

        # Lazy import to avoid parser↔emitter cycle at module load time.
        from mapdsl.backend.emitter import VMFEmitter
        emitter = VMFEmitter()
        center = emitter.compute_brush_center(brush.sides)

        # Compute the target normal direction
        normal_map = {
            '+x': (1, 0, 0), '-x': (-1, 0, 0),
            '+y': (0, 1, 0), '-y': (0, -1, 0),
            '+z': (0, 0, 1), '-z': (0, 0, -1),
        }

        for ov in pending:
            target = normal_map.get(ov['target_normal'])
            if target is None:
                # Unknown face selector — skip with a warning.
                self.record_error(
                    class_name="face_override_unknown_selector",
                    message=f"face selector {ov['face_sel']!r} on brush {brush.name!r} is not recognized",
                )
                continue
            matched_any = False
            for side in brush.sides:
                if side.plane:
                    corrected = emitter.fix_winding(side, center)
                    n = emitter.compute_normal(corrected.plane)
                    if (abs(n[0] - target[0]) < 0.1 and
                            abs(n[1] - target[1]) < 0.1 and
                            abs(n[2] - target[2]) < 0.1):
                        matched_any = True
                        if ov['mat']:
                            side.material = ov['mat']
                            side._explicit_mat = True
                        if ov['lightmap']:
                            side.lightmapscale = ov['lightmap']
                        if ov['align']:
                            # Per-face alignment: world/face/fit (Phase 4.3).
                            side.align_mode = ov['align']
                        if ov['scale'] is not None:
                            side.tex_scale = ov['scale']
                        if ov['uaxis'] is not None:
                            side.uaxis = ov['uaxis']
                        if ov['vaxis'] is not None:
                            side.vaxis = ov['vaxis']
                        if ov['rotation'] is not None:
                            # Marker, not side.rotation: emit_side rotates the
                            # projection basis for it and writes the key.
                            side._rotate_texture = ov['rotation']
            if not matched_any:
                # Override didn't match any side — record a warning so the
                # user knows their override was a no-op.
                self.record_error(
                    class_name="face_override_no_match",
                    severity="warning",
                    message=f"face override {ov['face_sel']!r} on brush {brush.name!r} did not match any side",
                )
    
    def parse_side(self) -> Side:
        self.expect(TokenType.IDENT, 'side')
        self.expect(TokenType.LBRACE)

        side = Side(plane=None)

        while self.peek().type != TokenType.RBRACE:
            t = self.peek()

            if t.type == TokenType.IDENT and t.value == 'plane':
                self.advance()
                # plane = (p1) (p2) (p3) — each coord in its own parens
                # The '=' is optional; the lexer produces LPAREN after it
                self.accept(TokenType.EQUALS)
                p1 = self.parse_coord()
                p2 = self.parse_coord()
                p3 = self.parse_coord()
                side.plane = Plane(p1, p2, p3)
                continue

            if t.type == TokenType.IDENT and t.value == 'material':
                self.advance()
                self.expect(TokenType.EQUALS)
                side.material = self.parse_value()
                continue

            if t.type == TokenType.IDENT and t.value == 'uaxis':
                self.advance()
                self.expect(TokenType.EQUALS)
                side.uaxis = self.parse_axis()
                continue

            if t.type == TokenType.IDENT and t.value == 'vaxis':
                self.advance()
                self.expect(TokenType.EQUALS)
                side.vaxis = self.parse_axis()
                continue

            if t.type == TokenType.IDENT and t.value == 'rotation':
                self.advance()
                self.expect(TokenType.EQUALS)
                side.rotation = float(self.parse_value())
                continue

            if t.type == TokenType.IDENT and t.value == 'lightmapscale':
                self.advance()
                self.expect(TokenType.EQUALS)
                side.lightmapscale = int(float(self.parse_value()))
                continue

            if t.type == TokenType.IDENT and t.value == 'smoothing':
                self.advance()
                self.expect(TokenType.EQUALS)
                side.smoothing_groups = int(float(self.parse_value()))
                continue

            # Unknown key=value — store as raw attribute
            if t.type == TokenType.IDENT:
                key = self.advance().value
                self.expect(TokenType.EQUALS)
                val = self.parse_value()
                continue

            self.error("expected key=value or '}' in side block", t)

        self.expect(TokenType.RBRACE)
        return side

    def parse_axis(self) -> tuple:
        """Parse a texture axis: [x y z offset] scale"""
        self.expect(TokenType.LBRACKET)
        x = float(self.expect(TokenType.NUMBER).value)
        y = float(self.expect(TokenType.NUMBER).value)
        z = float(self.expect(TokenType.NUMBER).value)
        offset = float(self.expect(TokenType.NUMBER).value)
        self.expect(TokenType.RBRACKET)
        scale = float(self.expect(TokenType.NUMBER).value)
        return (x, y, z, offset, scale)

    # ─── Entity parsing ────────────────────────────────────────────

    def parse_entity(self) -> Entity:
        self.expect(TokenType.IDENT, 'entity')

        # Design doc syntax: entity "name" classname { ... }
        # The name (quoted string) comes FIRST, then the classname (bareword)
        name = None
        classname = None

        if self.peek().type == TokenType.STRING:
            # entity "name" classname { ... }
            name = self.advance().value
            classname = self.expect(TokenType.IDENT).value
        else:
            # entity classname { ... } (no name — anonymous entity)
            classname = self.expect(TokenType.IDENT).value

        ent = Entity(classname=classname, name=name)

        # Phase 4.1: validate the classname against the FGD, if one was given.
        # A warning, not an error: `--fgd` is opt-in and a partial FGD (or a
        # game-specific class from a mod) must not stop a compile.
        if self.fgd is not None and not self.fgd.is_known(classname):
            self.record_error(
                class_name="unknown_entity",
                severity="warning",
                message=(f"entity class {classname!r} is not declared in "
                         f"{getattr(self.fgd, 'path', 'the FGD')}"),
                block_kind="entity", block_name=classname,
            )
        self._entity_class = classname

        # Pre-brace attributes
        while self.peek().type == TokenType.IDENT and self.peek().value in ('func', 'comment', 'hidden'):
            attr = self.advance().value
            self.expect(TokenType.EQUALS)
            val = self.parse_value()
            if attr == 'func':
                ent.func = val
            elif attr == 'comment':
                ent.comment = val
            elif attr == 'hidden':
                ent.hidden = _truthy(val)

        self.expect(TokenType.LBRACE)

        while self.peek().type != TokenType.RBRACE:
            t = self.peek()

            # brush { ... } inside entity (brush entity)
            if t.type == TokenType.IDENT and t.value == 'brush':
                brush = self.parse_brush()
                ent.brushes.append(brush)
                # Register the name so `ref("name")` in a following helper
                # statement inside this entity can resolve it.
                if brush.name:
                    self._brush_registry[brush.name] = brush
                continue

            # Helper statement inside an entity.  The reverse converter emits
            # these for brush-entity solids it recognised (e.g. a chamfered
            # func_areaportal brush): `brush "x_src" { box(...) }` followed by
            # `chamfer(ref("x_src"), ...)`.  The helper's output becomes the
            # entity's brush and the consumed source is dropped, matching the
            # top-level semantics.
            if (t.type == TokenType.IDENT
                    and t.value in MULTI_HELPER_STATEMENTS
                    and self.peek(1).type == TokenType.LPAREN):
                ent.brushes.extend(self._parse_multi_helper_statement())
                ent.brushes = [b for b in ent.brushes
                               if not b.helper_params.get('_csg_consumed')]
                continue

            # output OnOpen -> door1 Close() after 0.1 fire 1
            if t.type == TokenType.IDENT and t.value == 'output':
                conn = self.parse_connection()
                ent.connections.append(conn)
                continue

            # §15: place on <face_ref> at <placement> [align to normal [tilt N]] [offset N]
            if t.type == TokenType.IDENT and t.value == 'place':
                stmt = self.parse_place_on()
                ent.place_on = stmt
                continue

            # spawnflags = [StartOpen, Toggle] or spawnflags = 65
            if t.type == TokenType.IDENT and t.value == 'spawnflags':
                self.advance()
                self.expect(TokenType.EQUALS)
                ent.spawnflags = self.parse_spawnflags_expr()
                continue

            # key = value (also handles `sides = [...]` for env_cubemap —
            # the value is a string like "wall1.top, wall2.top" which the
            # emitter resolves to integer side_id list)
            if t.type == TokenType.IDENT:
                key = self.advance().value
                self.expect(TokenType.EQUALS)
                # Special case: `sides = [a, b, c]` parses as a bracketed list.
                if key == 'sides' and self.peek().type == TokenType.LBRACKET:
                    val = self.parse_face_ref_list()
                else:
                    val = self.parse_value()
                if key == 'hidden':
                    # Editor flag, not a VMF keyvalue.
                    ent.hidden = _truthy(val)
                    continue
                ent.keyvalues.append(KeyValue(key, val))
                continue

            self.error("expected key=value, 'brush', 'output', 'place', or '}'", t)

        self.expect(TokenType.RBRACE)

        # Phase 4.1: validate keyvalues against the FGD (warnings only).
        if self.fgd is not None and self.fgd.is_known(classname):
            known = self.fgd.keyvalue_names(classname)
            # Keys the compiler synthesises itself, plus the universal
            # keyvalues every entity has in Hammer regardless of its FGD entry
            # (an FGD only lists a base class's keys once, and hand-written
            # ones often omit `origin`/`angles` entirely).
            special = {'func', 'sides', 'comment', 'spawnflags', 'targetname',
                       'origin', 'angles', 'classname'}
            for kv in ent.keyvalues:
                key = kv.key.lower().replace('_', '')
                if key in special or key in known:
                    continue
                self.record_error(
                    class_name="unknown_keyvalue",
                    severity="warning",
                    message=(f"keyvalue {kv.key!r} is not declared for "
                             f"{classname!r} in the FGD"),
                    block_kind="entity", block_name=classname,
                )
        return ent

    # ─── Place-On statement (§15) ──────────────────────────────────

    def parse_place_on(self) -> 'PlaceOnStatement':
        """Parse `place on <face_ref> at <placement> [align to normal [tilt N]] [offset N]`.

        Grammar (spec §15.1):
            place_on_stmt = "place", "on", face_ref_str, "at", placement,
                            [ "align", "to", "normal", [ "tilt", NUMBER ] ],
                            [ "offset", (NUMBER | coord) ]

        The face_ref_str is consumed as a bare IDENT (which may contain dots
        thanks to the lexer's `.`-in-ident rule). The placement is one of:
            uv(u v)        — 2 floats in parens
            world(x y z)   — 3 floats in parens
            bary(c1 c2 c3) — 3 floats in parens (must sum to 1)
        """
        from mapdsl.frontend.ast_nodes import FaceRef, PlaceOnStatement
        self.expect(TokenType.IDENT, 'place')
        self.expect(TokenType.IDENT, 'on')

        # Face reference — read as a single IDENT token (lexer already
        # merges `wall1.top` into one IDENT). Then consume any optional
        # `[N]` or `(normal ...)` suffix that follows.
        ref_tok = self.expect(TokenType.IDENT)
        ref_str = self._consume_face_ref_suffix(ref_tok.value)
        # Validate it parses as a face ref.
        try:
            from mapdsl.midend.face_ref import parse_face_ref
            face_ref = parse_face_ref(ref_str, line=ref_tok.line)
        except ValueError as e:
            self.error(str(e), ref_tok)

        # "at" <placement>
        self.expect(TokenType.IDENT, 'at')
        placement_kind_tok = self.expect(TokenType.IDENT)
        placement_kind = placement_kind_tok.value
        if placement_kind not in ('uv', 'world', 'bary'):
            self.error(
                f"placement kind must be 'uv', 'world', or 'bary', got {placement_kind!r}",
                placement_kind_tok,
            )
        # Parse the (x y z) or (u v) tuple.
        coord = self.parse_coord()
        if placement_kind == 'uv':
            placement_value = (coord.x, coord.y, 0.0)
        else:
            placement_value = (coord.x, coord.y, coord.z)

        stmt = PlaceOnStatement(
            face_ref=face_ref,
            placement_kind=placement_kind,
            placement_value=placement_value,
            line=ref_tok.line,
        )

        # Optional "align to normal [tilt N]"
        if self.peek().type == TokenType.IDENT and self.peek().value == 'align':
            self.advance()
            self.expect(TokenType.IDENT, 'to')
            self.expect(TokenType.IDENT, 'normal')
            stmt.align_to_normal = True
            # Optional "tilt N"
            if self.peek().type == TokenType.IDENT and self.peek().value == 'tilt':
                self.advance()
                stmt.tilt = float(self.expect(TokenType.NUMBER).value)

        # Optional "offset N" or "offset (x y z)"
        if self.peek().type == TokenType.IDENT and self.peek().value == 'offset':
            self.advance()
            if self.peek().type == TokenType.LPAREN:
                # World-space triple offset.
                coord = self.parse_coord()
                stmt.offset = (coord.x, coord.y, coord.z)
                stmt.offset_is_scalar = False
            else:
                # Scalar offset (along normal).
                stmt.offset = float(self.expect(TokenType.NUMBER).value)
                stmt.offset_is_scalar = True

        return stmt

    def _consume_face_ref_suffix(self, ref_str: str) -> str:
        """Consume the optional `[N]` or `(normal X Y Z)` suffix that may
        follow a face-ref IDENT.

        The lexer merges dotted idents like `wall1.top` into ONE token,
        but `wall1.face[2]` and `wall1.face(normal 0 0 1)` produce
        multiple tokens. This helper is called AFTER the leading IDENT
        has been consumed; it checks if the next token is `[` or `(` and,
        if so, consumes the full suffix and appends it to `ref_str`.

        Used by `parse_place_on`, `parse_scatter` (for the `on` syntax),
        and `parse_face_ref_list`.

        Returns the (possibly extended) ref_str.
        """
        # Only consume suffix if the IDENT ends with `.face` (or contains `.face`).
        # Otherwise the `[` or `(` belongs to something else.
        if not (ref_str.endswith('.face') or
                (ref_str.endswith('face') and '.' in ref_str)):
            return ref_str

        nt = self.peek()
        if nt.type == TokenType.LBRACKET:
            # face[N] — consume the bracket and number
            self.advance()  # [
            num = self.expect(TokenType.NUMBER).value
            self.expect(TokenType.RBRACKET)
            ref_str += f"[{num}]"
        elif nt.type == TokenType.LPAREN:
            # face(normal X Y Z) — consume everything until )
            self.advance()  # (
            # Expect "normal" keyword
            if self.peek().type == TokenType.IDENT and self.peek().value == 'normal':
                self.advance()
                # Read 3 numbers
                parts = []
                for _ in range(3):
                    if self.peek().type == TokenType.NUMBER:
                        parts.append(self.advance().value)
                    elif self.peek().type == TokenType.IDENT and self.peek().value in ('-', '+'):
                        sign = self.advance().value
                        num = self.expect(TokenType.NUMBER).value
                        parts.append(sign + num)
                self.expect(TokenType.RPAREN)
                ref_str += f"(normal {' '.join(parts)})"
            else:
                # Unknown parenthesized form — consume until )
                depth = 1
                while depth > 0 and self.peek().type != TokenType.EOF:
                    if self.peek().type == TokenType.LPAREN:
                        depth += 1
                    elif self.peek().type == TokenType.RPAREN:
                        depth -= 1
                    self.advance()
        return ref_str

    def parse_face_ref_list(self) -> str:
        """Parse `[face_ref, face_ref, ...]` and return as comma-joined string.

        Each face_ref can be: wall1.top, wall1.+x, wall1.face[2],
        wall1.face(normal 0 0 1), etc. The lexer merges dotted idents
        (wall1.top) into a single token, but face[N] and face(normal...)
        produce multiple tokens that we consume via _consume_face_ref_suffix.
        """
        self.expect(TokenType.LBRACKET)
        refs: list[str] = []
        while self.peek().type != TokenType.RBRACKET and self.peek().type != TokenType.EOF:
            t = self.peek()
            if t.type == TokenType.STRING:
                refs.append(self.advance().value)
            elif t.type == TokenType.IDENT:
                ref_str = self.advance().value
                ref_str = self._consume_face_ref_suffix(ref_str)
                refs.append(ref_str)
            if self.peek().type == TokenType.COMMA:
                self.advance()
            elif self.peek().type != TokenType.RBRACKET and self.peek().type != TokenType.EOF:
                # Unexpected token — skip to avoid infinite loop
                self.advance()
        self.expect(TokenType.RBRACKET)
        return "__faceref_list__" + ",".join(refs)

    def parse_cubemap_shortcut(self) -> Entity:
        """Parse `cubemap "name"? at (x y z) [sides = [...]] [size = N]`.

        Spec §7.3 / §14.6 — env_cubemap shortcut. Expands to a full
        `entity "name" env_cubemap { origin = ...; sides = ...; cubemapsize = N }`.

        Examples:
            cubemap at (0 0 64)
            cubemap "room_cm" at (0 0 64) sides = [wall_n.top, wall_s.top]
            cubemap at (128 64 32) size = 0
        """
        self.expect(TokenType.IDENT, 'cubemap')

        # Optional name
        name = None
        if self.peek().type == TokenType.STRING:
            name = self.advance().value

        # "at" <coord>
        self.expect(TokenType.IDENT, 'at')
        origin_coord = self.parse_coord()

        kvs = [
            KeyValue("origin", f"{origin_coord.x:.6g} {origin_coord.y:.6g} {origin_coord.z:.6g}"),
            KeyValue("cubemapsize", "0"),   # default
        ]

        # Optional "sides = [...]"
        if self.peek().type == TokenType.IDENT and self.peek().value == 'sides':
            self.advance()
            self.expect(TokenType.EQUALS)
            sides_val = self.parse_face_ref_list()
            kvs.append(KeyValue("sides", sides_val))

        # Optional "size = N"
        if self.peek().type == TokenType.IDENT and self.peek().value == 'size':
            self.advance()
            self.expect(TokenType.EQUALS)
            size_val = self.parse_value()
            # Replace the default cubemapsize KV.
            for i, kv in enumerate(kvs):
                if kv.key == "cubemapsize":
                    kvs[i] = KeyValue("cubemapsize", size_val)
                    break

        return Entity(
            classname="env_cubemap",
            name=name,
            keyvalues=kvs,
        )

    # ─── Entity shortcuts (§7.3) ──────────────────────────────────

    def parse_entity_shortcut(self, kind: str) -> 'Entity | None':
        """Parse an entity shortcut statement (§7.3).

        Each shortcut expands to a full `entity "name" classname { ... }`
        at parse time. The shortcut forms are:

          light "name"? at (x y z) color #RRGGBB brightness N
          light_spot "name"? at (x y z) angles (P Y R) cone N color #RRGGBB brightness N
          light_environment "name"? at (x y z) angles (P Y R) ...
          player_spawn at (x y z) [angles (P Y R)]
          prop "name"? model "path.mdl" at (x y z) [angles (P Y R)]
          ladder { brush { ... } }
          trigger_multiple "name"? { bounds = box(...); outputs... }
          trigger_once "name"? { bounds = box(...); outputs... }

        Returns the expanded Entity, or None if parsing failed.
        """
        self.expect(TokenType.IDENT, kind)

        if kind == 'light':
            return self._parse_light_shortcut(classname='light')
        if kind == 'light_spot':
            return self._parse_light_spot_shortcut()
        if kind == 'light_environment':
            return self._parse_light_shortcut(classname='light_environment')
        if kind == 'player_spawn':
            return self._parse_player_spawn_shortcut()
        if kind == 'prop':
            return self._parse_prop_shortcut()
        if kind == 'ladder':
            return self._parse_ladder_shortcut()
        if kind in ('trigger_multiple', 'trigger_once', 'trigger_teleport', 'trigger_push'):
            return self._parse_trigger_shortcut(kind)
        return None

    def _parse_light_shortcut(self, classname: str = 'light') -> Entity:
        """Parse `light "name"? at (x y z) color #RRGGBB brightness N`.

        For light_environment, also accepts `angles (P Y R)` and
        `ambient_color #RRGGBB ambient_brightness N`.
        """
        # Optional name
        name = None
        if self.peek().type == TokenType.STRING:
            name = self.advance().value

        # "at" <coord>
        self.expect(TokenType.IDENT, 'at')
        origin = self.parse_coord()
        kvs = [KeyValue("origin", f"{origin.x:.6g} {origin.y:.6g} {origin.z:.6g}")]

        # For light_environment: optional "angles (P Y R)"
        if classname == 'light_environment':
            if self.peek().type == TokenType.IDENT and self.peek().value == 'angles':
                self.advance()
                ang = self.parse_coord()
                kvs.append(KeyValue("angles", f"{ang.x:.6g} {ang.y:.6g} {ang.z:.6g}"))
                # Optional "pitch N"
                if self.peek().type == TokenType.IDENT and self.peek().value == 'pitch':
                    self.advance()
                    kvs.append(KeyValue("pitch", self.parse_value()))

        # Optional "color #RRGGBB" or "color R G B"
        if self.peek().type == TokenType.IDENT and self.peek().value == 'color':
            self.advance()
            color_str = self.parse_color_value()
            # Optional "brightness N"
            brightness = "200"
            if self.peek().type == TokenType.IDENT and self.peek().value == 'brightness':
                self.advance()
                brightness = self.parse_value()
            kvs.append(KeyValue("_light", f"{color_str} {brightness}"))

        # For light_environment: optional "ambient_color ... ambient_brightness N"
        if classname == 'light_environment':
            if self.peek().type == TokenType.IDENT and self.peek().value == 'ambient_color':
                self.advance()
                amb_color = self.parse_color_value()
                amb_brightness = "400"
                if self.peek().type == TokenType.IDENT and self.peek().value == 'ambient_brightness':
                    self.advance()
                    amb_brightness = self.parse_value()
                kvs.append(KeyValue("_ambient", f"{amb_color} {amb_brightness}"))

        return Entity(classname=classname, name=name, keyvalues=kvs)

    def _parse_light_spot_shortcut(self) -> Entity:
        """Parse `light_spot "name"? at (x y z) [angles (P Y R)] [cone N] [color ...] [brightness N]`."""
        name = None
        if self.peek().type == TokenType.STRING:
            name = self.advance().value
        self.expect(TokenType.IDENT, 'at')
        origin = self.parse_coord()
        kvs = [KeyValue("origin", f"{origin.x:.6g} {origin.y:.6g} {origin.z:.6g}")]

        # Optional "angles (P Y R)"
        if self.peek().type == TokenType.IDENT and self.peek().value == 'angles':
            self.advance()
            ang = self.parse_coord()
            kvs.append(KeyValue("angles", f"{ang.x:.6g} {ang.y:.6g} {ang.z:.6g}"))
        # Optional "cone N" (outer cone angle)
        if self.peek().type == TokenType.IDENT and self.peek().value == 'cone':
            self.advance()
            cone = self.parse_value()
            kvs.append(KeyValue("_cone", cone))
        # Optional "color" + "brightness"
        if self.peek().type == TokenType.IDENT and self.peek().value == 'color':
            self.advance()
            color_str = self.parse_color_value()
            brightness = "200"
            if self.peek().type == TokenType.IDENT and self.peek().value == 'brightness':
                self.advance()
                brightness = self.parse_value()
            kvs.append(KeyValue("_light", f"{color_str} {brightness}"))

        return Entity(classname='light_spot', name=name, keyvalues=kvs)

    def _parse_player_spawn_shortcut(self) -> Entity:
        """Parse `player_spawn at (x y z) [angles (P Y R)]`."""
        self.expect(TokenType.IDENT, 'at')
        origin = self.parse_coord()
        kvs = [KeyValue("origin", f"{origin.x:.6g} {origin.y:.6g} {origin.z:.6g}")]
        if self.peek().type == TokenType.IDENT and self.peek().value == 'angles':
            self.advance()
            ang = self.parse_coord()
            kvs.append(KeyValue("angles", f"{ang.x:.6g} {ang.y:.6g} {ang.z:.6g}"))
        return Entity(classname='info_player_start', name=None, keyvalues=kvs)

    def _parse_prop_shortcut(self) -> Entity:
        """Parse `prop "name"? model "path.mdl" at (x y z) [angles (P Y R)] [scale N]`."""
        name = None
        if self.peek().type == TokenType.STRING:
            name = self.advance().value
        self.expect(TokenType.IDENT, 'model')
        model = self.expect(TokenType.STRING).value
        self.expect(TokenType.IDENT, 'at')
        origin = self.parse_coord()
        kvs = [
            KeyValue("origin", f"{origin.x:.6g} {origin.y:.6g} {origin.z:.6g}"),
            KeyValue("model", model),
        ]
        # Optional "angles (P Y R)"
        if self.peek().type == TokenType.IDENT and self.peek().value == 'angles':
            self.advance()
            ang = self.parse_coord()
            kvs.append(KeyValue("angles", f"{ang.x:.6g} {ang.y:.6g} {ang.z:.6g}"))
        # Optional "scale N"
        if self.peek().type == TokenType.IDENT and self.peek().value == 'scale':
            self.advance()
            kvs.append(KeyValue("uniformscale", self.parse_value()))
        return Entity(classname='prop_static', name=name, keyvalues=kvs)

    def _parse_ladder_shortcut(self) -> Entity:
        """Parse `ladder { brush { ... } }` → `entity func_ladder { brush { ... } }`."""
        self.expect(TokenType.LBRACE)
        ent = Entity(classname='func_ladder', name=None)
        while self.peek().type != TokenType.RBRACE:
            if self.peek().type == TokenType.IDENT and self.peek().value == 'brush':
                brush = self.parse_brush()
                ent.brushes.append(brush)
            else:
                self.error("expected 'brush' inside ladder block", self.peek())
        self.expect(TokenType.RBRACE)
        return ent

    def _parse_trigger_shortcut(self, classname: str) -> Entity:
        """Parse `trigger_multiple "name"? { bounds = box(...); outputs... }`.

        The `bounds` attribute is required and defines the trigger volume.
        Inside the block, `output` statements define I/O connections.
        """
        name = None
        if self.peek().type == TokenType.STRING:
            name = self.advance().value
        self.expect(TokenType.LBRACE)
        ent = Entity(classname=classname, name=name)

        # The trigger's brush must use tools/toolstrigger material.
        TRIGGER_MAT = "tools/toolstrigger"

        while self.peek().type != TokenType.RBRACE:
            t = self.peek()
            # bounds = box(...)  OR  bounds = brush { ... }
            if t.type == TokenType.IDENT and t.value == 'bounds':
                self.advance()
                self.expect(TokenType.EQUALS)
                # Accept either box(...) helper or a full brush { ... } block.
                if self.peek().type == TokenType.IDENT and self.peek().value == 'brush':
                    brush = self.parse_brush()
                    # Override material on all sides to tools/toolstrigger
                    for side in brush.sides:
                        side.material = TRIGGER_MAT
                    ent.brushes.append(brush)
                elif self.peek().type == TokenType.IDENT and self.peek(1).type == TokenType.LPAREN:
                    # box(...) helper call
                    sides = self.parse_helper_call()
                    # Override material
                    for side in sides:
                        side.material = TRIGGER_MAT
                    brush = Brush(sides=sides)
                    ent.brushes.append(brush)
                else:
                    self.error("expected box(...) or brush { ... } after bounds =")
                continue
            # output OnStartTouch -> door1 Open() after 0 fire 1
            if t.type == TokenType.IDENT and t.value == 'output':
                conn = self.parse_connection()
                ent.connections.append(conn)
                continue
            # spawnflags = ...
            if t.type == TokenType.IDENT and t.value == 'spawnflags':
                self.advance()
                self.expect(TokenType.EQUALS)
                ent.spawnflags = self.parse_spawnflags_expr()
                continue
            # key = value (any other KVs like wait, filtername)
            if t.type == TokenType.IDENT:
                key = self.advance().value
                self.expect(TokenType.EQUALS)
                val = self.parse_value()
                ent.keyvalues.append(KeyValue(key, val))
                continue
            self.error(f"expected 'bounds', 'output', or key=value in {classname} block", t)

        self.expect(TokenType.RBRACE)
        return ent

    def parse_color_value(self) -> str:
        """Parse a color value: #RRGGBB, "R G B", or (R G B)."""
        t = self.peek()
        if t.type == TokenType.IDENT and t.value.startswith('#'):
            # Hex color #RRGGBB
            self.advance()
            hex_str = t.value[1:]
            try:
                if len(hex_str) == 6:
                    r = int(hex_str[0:2], 16)
                    g = int(hex_str[2:4], 16)
                    b = int(hex_str[4:6], 16)
                    return f"{r} {g} {b}"
                elif len(hex_str) == 3:
                    r = int(hex_str[0] * 2, 16)
                    g = int(hex_str[1] * 2, 16)
                    b = int(hex_str[2] * 2, 16)
                    return f"{r} {g} {b}"
                else:
                    # Invalid hex length — don't fall through to other branches
                    # (the IDENT was already consumed); raise a clear error.
                    self.error(
                        f"invalid hex color {t.value!r}: expected #RGB or #RRGGBB "
                        f"(got {len(hex_str)} hex digits)"
                    )
                    return "255 255 255"  # fallback for recovery
            except ValueError:
                # Non-hex characters in the string (e.g. #GGG)
                self.error(
                    f"invalid hex color {t.value!r}: contains non-hex characters"
                )
                return "255 255 255"  # fallback for recovery
        if t.type == TokenType.LPAREN:
            coord = self.parse_coord()
            # BUG-FE-025: round (don't truncate) so (255.9 0 0) → "256 0 0"
            # rather than "255 0 0". Matches the bare-triple branch below.
            return f"{int(round(coord.x))} {int(round(coord.y))} {int(round(coord.z))}"
        # Bare "R G B" triple
        if t.type == TokenType.NUMBER:
            parts = [self.advance().value]
            while self.peek().type == TokenType.NUMBER:
                parts.append(self.advance().value)
            if len(parts) >= 3:
                # BUG-FE-025: use round() (consistent with LPAREN branch).
                return f"{int(round(float(parts[0])))} {int(round(float(parts[1])))} {int(round(float(parts[2])))}"
        # Fallback: parse as value
        return self.parse_value()

    def parse_connection(self) -> Connection:
        self.expect(TokenType.IDENT, 'output')
        output_name = self.expect(TokenType.IDENT).value
        self.expect(TokenType.ARROW)
        target = self.expect(TokenType.IDENT).value

        # Input name (possibly with parentheses for parameter)
        input_name = self.expect(TokenType.IDENT).value

        parameter = ""
        if self.accept(TokenType.LPAREN):
            if self.peek().type == TokenType.STRING:
                parameter = self.advance().value
            elif self.peek().type != TokenType.RPAREN:
                parameter = self.parse_value()
            self.expect(TokenType.RPAREN)

        delay = 0.0
        times = 1
        if self.peek().type == TokenType.IDENT and self.peek().value == 'after':
            self.advance()
            delay_str = self.expect(TokenType.NUMBER).value
            delay = float(delay_str)
            # Optional 's' suffix
            if self.peek().type == TokenType.IDENT and self.peek().value == 's':
                self.advance()

        if self.peek().type == TokenType.IDENT and self.peek().value == 'fire':
            self.advance()
            times_str = self.expect(TokenType.NUMBER).value
            times = int(float(times_str))

        return Connection(output_name, target, input_name, parameter, delay, times)

    def parse_spawnflags_expr(self) -> int:
        """Parse spawnflags expression: named flags ORed together, or raw int.
        
        Examples:
          spawnflags = StartsOpen | Toggle
          spawnflags = 65
          spawnflags = [StartsOpen, Toggle]  (legacy list syntax)
        """
        if self.peek().type == TokenType.LBRACKET:
            # Legacy list syntax: [Flag1, Flag2, ...]
            self.advance()
            flags = []
            while self.peek().type != TokenType.RBRACKET:
                if self.peek().type == TokenType.IDENT:
                    flags.append(self.advance().value)
                elif self.peek().type == TokenType.COMMA:
                    self.advance()
                else:
                    # Unknown token in spawnflag list — skip to avoid hang.
                    self.error(f"expected flag name or ',' in spawnflags list, got {self.peek().type} '{self.peek().value}'")
                    self.advance()
            self.expect(TokenType.RBRACKET)
            return self._resolve_spawnflags(flags)
        
        if self.peek().type == TokenType.NUMBER:
            return int(float(self.advance().value))
        
        # Named flags ORed with |
        flags = []
        while True:
            if self.peek().type == TokenType.IDENT:
                flags.append(self.advance().value)
                # BUG-FE-022: support mixed name+number form like
                # `spawnflags = Toggle 32` — the NUMBER is ORed into the
                # resolved value. We record the raw number as an int
                # string and let _resolve_spawnflags handle it.
                if self.peek().type == TokenType.NUMBER:
                    num_tok = self.advance()
                    flags.append(int(float(num_tok.value)))
            elif self.peek().type == TokenType.NUMBER:
                # Pure-number token in the middle of a spawnflags expr —
                # treat as a raw bit value to OR in.
                num_tok = self.advance()
                flags.append(int(float(num_tok.value)))
            if self.accept(TokenType.IDENT, '|') or self.accept(TokenType.COMMA):
                continue
            break
        return self._resolve_spawnflags(flags)
    
    # Common spawnflag bit values (per spec Appendix C.3).
    # These are the canonical Source engine spawnflag bit values per
    # entity class. Names are normalized (case-insensitive, spaces
    # stripped) before lookup. Long-term this should be driven by
    # FGD parsing (§19.6) — for now the most common classes are hardcoded.
    SPAWNFLAG_BITS = {
        # ─── func_door (and func_door_rotating) ───
        # Spec Appendix C.3
        'startsopen':          1,      # "Starts Open"
        'nonsolidtoPlayer':    4,      # "Non-solid to Player" (was wrong: 8)
        'passesblockbullets':  8,      # "Passes BlockBullets"
        'toggle':              32,     # "Toggle" (was wrong: 2)
        'nonsolid':            64,     # "Non-solid"
        'useopens':            256,    # "Use Opens" (was wrong: 64)
        'doorsilent':          1024,   # "Door Silent" (was wrong: 32)
        # Backward-compat aliases for the old (wrong) names
        'passable':            4,      # alias for Non-solid to Player
        'touchopens':          8,      # alias for PassesBlockBullets
        'dontuse':             4,      # alias for Non-solid to Player
        'nosolid':             64,     # alias for Non-solid
        # ─── func_button ───
        # Spec Appendix C.3
        'dontmove':            1,      # "Don't move"
        # 'toggle':           32,      # shared with func_door
        'touchactivates':      64,     # "Touch Activates"
        'damageactivates':     128,    # "Damage Activates"
        'useactivates':        256,    # "Use Activates" (shared with func_door's Use Opens)
        # ─── trigger_multiple / trigger_once ───
        # Spec Appendix C.3 — was wrong (used 1/2/4/8/16)
        'clients':             1,      # "Clients"
        'npcs':                16,     # "NPCs" (was wrong: 2)
        'pushables':           32,     # "Pushables" (was wrong: 4)
        'physicsobjects':      64,     # "Physics Objects" (was wrong: 8)
        'everything':          2048,   # "Everything" (was wrong: 16)
        # ─── func_breakable ───
        # Spec Appendix C.3
        'onlybreakontrigger':  1,      # "Only Break on Trigger"
        'touch':               2,      # "Touch"
        'pressure':            4,      # "Pressure"
        'breakonspawn':        8,      # "Break on Spawn"
        # ─── light / light_spot ───
        # Spec Appendix C.3
        'initiallydark':       1,      # "Initially Dark"
        # ─── generic / shared ───
        'startson':            1,      # generic "Starts On" for things like logic_relay
    }

    def _resolve_spawnflags(self, flag_names: list) -> int:
        """Resolve named spawnflag constants to a bitmask.

        Names are normalized: lowercased, spaces stripped (NOT replaced
        with underscores — so 'Touch Activates' and 'TouchActivates'
        both normalize to 'touchactivates'). This matches the spec §4.9
        convention: 'StartsOpen, starts_open, STARTS_OPEN, and Starts
        Open all resolve to the same bit.'
        """
        result = 0
        # Phase 4.1: an FGD, when supplied, is authoritative for the class
        # being parsed — it knows the class's real bit values, including gaps
        # (`1 : "Starts Open"`, `4 : "Non-solid to Player"`, ...). The
        # hardcoded table stays as the fallback for maps compiled without one.
        fgd_bits = {}
        if self.fgd is not None and self._entity_class:
            fgd_bits = self.fgd.spawnflag_bits(self._entity_class)
        for name in flag_names:
            # Allow int values to be OR'd directly (BUG-FE-022 fix: mixed
            # name+number spawnflags like `Toggle 32`).
            if isinstance(name, int):
                result |= name
                continue
            # Strip spaces (so 'Touch Activates' → 'touchactivates')
            # and lowercase. Spec §4.9 says spaces/case are normalized.
            key = name.lower().replace(' ', '')
            if key in fgd_bits:
                result |= fgd_bits[key]
            elif key in self.SPAWNFLAG_BITS:
                result |= self.SPAWNFLAG_BITS[key]
            else:
                # Unknown flag name — try as raw integer
                try:
                    result |= int(name)
                except ValueError:
                    # Unknown flag — record a warning so the user sees the typo
                    # (previously this silently `pass`ed, hiding typos like
                    # `StartsOpn` from the user).
                    self.record_error(
                        class_name="unknown_spawnflag",
                        severity="warning",
                        message=f"unknown spawnflag name {name!r} — skipping (check spelling or use an integer)",
                    )
        return result

    # ─── Cameras ──────────────────────────────────────────────────

    def parse_cameras(self) -> list[Camera]:
        self.expect(TokenType.IDENT, 'cameras')
        self.expect(TokenType.LBRACE)
        cameras = []
        while self.peek().type != TokenType.RBRACE:
            if self.peek().type == TokenType.IDENT and self.peek().value == 'camera':
                self.advance()
                self.expect(TokenType.LBRACE)
                pos = look = None
                while self.peek().type != TokenType.RBRACE:
                    t = self.peek()
                    if t.type == TokenType.IDENT and t.value == 'at':
                        self.advance()
                        self.accept(TokenType.EQUALS)
                        pos = self.parse_coord()
                    elif t.type == TokenType.IDENT and t.value == 'look':
                        self.advance()
                        self.accept(TokenType.EQUALS)
                        look = self.parse_coord()
                    else:
                        self.error("expected 'at' or 'look' in camera", t)
                self.expect(TokenType.RBRACE)
                if pos and look:
                    cameras.append(Camera(pos, look))
            else:
                self.error("expected 'camera' in cameras block")
        self.expect(TokenType.RBRACE)
        return cameras

    # ─── Cordon ───────────────────────────────────────────────────

    def parse_cordon(self) -> Cordon:
        self.expect(TokenType.IDENT, 'cordon')
        self.expect(TokenType.LBRACE)
        mins = maxs = None
        active = True  # default; user can override with `active = false`
        while self.peek().type != TokenType.RBRACE:
            t = self.peek()
            if t.type == TokenType.IDENT and t.value == 'mins':
                self.advance()
                # Accept both `mins (...)` and `mins = (...)` (the latter
                # is the form documented in MAPDSL_GUIDE.md §15).
                self.accept(TokenType.EQUALS)
                mins = self.parse_coord()
            elif t.type == TokenType.IDENT and t.value == 'maxs':
                self.advance()
                self.accept(TokenType.EQUALS)
                maxs = self.parse_coord()
            elif t.type == TokenType.IDENT and t.value == 'active':
                self.advance()
                self.expect(TokenType.EQUALS)
                val = self.parse_value()
                active = val.lower() in ('true', '1', 'yes')
            else:
                self.error("expected 'mins', 'maxs', or 'active' in cordon")
                self.advance()  # recover
        self.expect(TokenType.RBRACE)
        if not mins:
            mins = Coord(0, 0, 0)
        if not maxs:
            maxs = Coord(0, 0, 0)
        return Cordon(mins, maxs, active=active)

    # ─── Spec-aligned camera/cordon/visgroup/preview (§4.2, §4.12, §18) ──

    def _parse_camera_stmt(self) -> 'Camera | None':
        """Parse `camera at (x y z) look (x y z)` — spec §4.2 top-level form."""
        self.expect(TokenType.IDENT, 'camera')
        self.expect(TokenType.IDENT, 'at')
        pos = self.parse_coord()
        self.expect(TokenType.IDENT, 'look')
        look = self.parse_coord()
        return Camera(pos=pos, look=look)

    def _parse_cordon_stmt(self) -> 'Cordon | None':
        """Parse `cordon on box (min) (max)` or `cordon off` — spec §4.2."""
        self.expect(TokenType.IDENT, 'cordon')
        state = self.expect(TokenType.IDENT).value
        if state == 'off':
            return Cordon(mins=Coord(0,0,0), maxs=Coord(0,0,0), active=False)
        # cordon on — expect box (...) (...)
        self.expect(TokenType.IDENT, 'box')
        mins = self.parse_coord()
        maxs = self.parse_coord()
        return Cordon(mins=mins, maxs=maxs, active=True)

    def _parse_reach_point(self) -> 'ReachPoint | None':
        """Parse `reach_point "name" at (x y z)` — mark a reachability test point.

        The reachability validator traces paths from info_player_start entities
        to each reach_point and warns if no plausible path exists.
        """
        from mapdsl.frontend.ast_nodes import ReachPoint
        self.expect(TokenType.IDENT, 'reach_point')
        name = self.expect(TokenType.STRING).value
        self.expect(TokenType.IDENT, 'at')
        pos = self.parse_coord()
        line = self.peek().line  # approximate line for error reporting
        return ReachPoint(name=name, pos=pos, line=line)

    def _parse_visgroup_decl(self) -> 'dict | None':
        """Parse `visgroup "name" { color = #RRGGBB; visgroup "child" { ... } }`.

        Returns a dict with 'name', 'color', 'visgroupid', 'children'.
        The emitter assigns the visgroupid.
        """
        self.expect(TokenType.IDENT, 'visgroup')
        name = self.expect(TokenType.STRING).value
        self.expect(TokenType.LBRACE)

        vg = {'name': name, 'color': None, 'children': []}

        while self.peek().type != TokenType.RBRACE:
            t = self.peek()
            if t.type == TokenType.IDENT and t.value == 'color':
                self.advance()
                self.expect(TokenType.EQUALS)
                color_str = self.parse_color_value()
                vg['color'] = color_str
                continue
            if t.type == TokenType.IDENT and t.value == 'visgroup' \
                    and self.peek(1).type == TokenType.STRING:
                child = self._parse_visgroup_decl()
                if child:
                    vg['children'].append(child)
                continue
            # Unknown — skip
            self.advance()

        self.expect(TokenType.RBRACE)
        return vg

    def _parse_preview_decl(self) -> 'dict | None':
        """Parse `preview { views = [top, perspective]; resolution = 1024; ... }`.

        Returns a dict with preview config that the emitter can pass to the
        preview renderer after a successful compile.
        """
        self.expect(TokenType.IDENT, 'preview')
        self.expect(TokenType.LBRACE)

        config = {}
        while self.peek().type != TokenType.RBRACE:
            t = self.peek()
            if t.type == TokenType.IDENT and self.peek(1).type == TokenType.EQUALS:
                key = self.advance().value
                self.expect(TokenType.EQUALS)

                if key == 'views':
                    # Parse [view1, view2, ...] (LBRACKET form)
                    if self.peek().type == TokenType.LBRACKET:
                        self.advance()
                        views = []
                        while self.peek().type != TokenType.RBRACKET:
                            if self.peek().type == TokenType.IDENT:
                                views.append(self.advance().value)
                            elif self.peek().type == TokenType.COMMA:
                                self.advance()
                            else:
                                # Unknown token in views list — skip to avoid hang.
                                self.error(f"expected view name or ',' in views list, got {self.peek().type} '{self.peek().value}'")
                                self.advance()
                        self.expect(TokenType.RBRACKET)
                        config['views'] = views
                    else:
                        val = self.parse_value()
                        config['views'] = [v.strip() for v in val.split(',') if v.strip()]
                elif key == 'resolution':
                    val = self.parse_value()
                    try:
                        config[key] = int(float(val))
                    except (ValueError, TypeError):
                        config[key] = 1024
                elif key in ('shadows', 'contact_sheet'):
                    val = self.parse_value()
                    config[key] = val.lower() in ('true', '1', 'yes')
                else:
                    config[key] = self.parse_value()
                continue
            self.advance()

        self.expect(TokenType.RBRACE)
        return config

    # ─── Grids ────────────────────────────────────────────────────

    def parse_grids(self) -> dict:
        self.expect(TokenType.IDENT, 'grids')
        self.expect(TokenType.LBRACE)
        grids = {}
        while self.peek().type != TokenType.RBRACE:
            t = self.peek()
            if t.type == TokenType.IDENT:
                name = self.advance().value
                self.expect(TokenType.EQUALS)
                val = self.parse_value()
                grids[name] = float(val)
            else:
                self.error("expected grid name in grids block")
        self.expect(TokenType.RBRACE)
        return grids

    # ─── Scatter (§16) ────────────────────────────────────────────

    def parse_scatter(self) -> Scatter:
        """Parse a `scatter "name" { ... }` block.

        Grammar (Phase 5 MVP subset):
            scatter_decl  = "scatter", STRING, "{", { scatter_attr }, "}"
            scatter_attr  = "surface", "=", value
                           | "density", "=", value
                           | "cell", "=", value
                           | "seed", "=", value
                           | "sampling", "=", IDENT
                           | "offset", "=", value
                           | "align", "to", "normal", [ "tilt", NUMBER ]
                           | item_decl
                           | exclude_decl
            item_decl     = "item", STRING, "{", { item_attr }, "}"
            item_attr     = "weight", "=", NUMBER
                           | "scale", "=", NUMBER, [ "to", NUMBER ]
                           | "yaw", "=", NUMBER, [ "to", NUMBER ]
                           | "pitch", "=", NUMBER, [ "to", NUMBER ]
                           | "roll", "=", NUMBER, [ "to", NUMBER ]
                           | IDENT, "=", value
            exclude_decl  = "exclude", ( slope_excl | height_excl )
            slope_excl    = "slope", ( ">" | "<" ), NUMBER
            height_excl   = "height", ( ">" | "<" ), NUMBER
        """
        self.expect(TokenType.IDENT, 'scatter')
        name = self.expect(TokenType.STRING).value

        # Check for "on" syntax: scatter "name" on brush.face { }
        # (alternative to surface = brush.face inside the block)
        if self.peek().type == TokenType.IDENT and self.peek().value == 'on':
            self.advance()
            surface_ref = self._consume_face_ref_suffix(self.expect(TokenType.IDENT).value)
            sc = Scatter(name=name, surface=surface_ref)
            self.expect(TokenType.LBRACE)
            self._parse_scatter_body(sc)
            return sc

        # Check for "using" preset syntax: scatter "name" using "forest" on brush.face { }
        preset_name = None
        preset_surface = None
        if self.peek().type == TokenType.IDENT and self.peek().value == 'using':
            self.advance()
            preset_name = self.expect(TokenType.STRING).value
            self.expect(TokenType.IDENT, 'on')
            preset_surface = self._consume_face_ref_suffix(self.expect(TokenType.IDENT).value)

        self.expect(TokenType.LBRACE)

        # If using a preset, copy its defaults.
        sc = Scatter(name=name)
        if preset_name and preset_name in self._preset_registry:
            pf = self._preset_registry[preset_name]
            sc.density = pf.density
            sc.cell = pf.cell
            sc.sampling = pf.sampling
            sc.offset = pf.offset
            sc.align_to_normal = pf.align_to_normal
            sc.tilt = pf.tilt
            sc.items = list(pf.items)
            sc.excludes = list(pf.excludes)
            if preset_surface:
                sc.surface = preset_surface
        elif preset_name:
            # BUG-FE-015: preset name was supplied but not found in registry —
            # previously this was a silent failure (scatter got empty defaults).
            self.record_error(
                class_name="unknown_preset",
                message=f"preset {preset_name!r} is not defined — scatter will be empty",
            )
            if preset_surface:
                sc.surface = preset_surface

        self._parse_scatter_body(sc)
        return sc

    def _parse_scatter_body(self, sc: Scatter):
        """Parse the body of a scatter block (after the opening { )."""
        while self.peek().type != TokenType.RBRACE:
            t = self.peek()

            # item "model.mdl" { ... }
            if t.type == TokenType.IDENT and t.value == 'item':
                item = self.parse_scatter_item()
                sc.items.append(item)
                continue

            # exclude slope > N  |  exclude height > N
            if t.type == TokenType.IDENT and t.value == 'exclude':
                ex = self.parse_scatter_exclude()
                sc.excludes.append(ex)
                continue

            # align to normal [tilt N]
            if t.type == TokenType.IDENT and t.value == 'align':
                self.advance()
                self.expect(TokenType.IDENT, 'to')
                self.expect(TokenType.IDENT, 'normal')
                sc.align_to_normal = True
                # Optional tilt N
                if self.peek().type == TokenType.IDENT and self.peek().value == 'tilt':
                    self.advance()
                    sc.tilt = float(self.expect(TokenType.NUMBER).value)
                continue

            # All other attributes are key = value
            if t.type == TokenType.IDENT and self.peek(1).type == TokenType.EQUALS:
                key = self.advance().value
                self.expect(TokenType.EQUALS)
                val = self.parse_value()

                if key == 'surface':
                    sc.surface = val
                elif key == 'density':
                    sc.density = self._parse_density(val)
                elif key == 'cell':
                    sc.cell = float(val)
                elif key == 'seed':
                    sc.seed = int(float(val))
                elif key == 'sampling':
                    if val not in ('uniform', 'stratified'):
                        self.error(
                            f"sampling must be 'uniform' or 'stratified', got {val!r}"
                        )
                    sc.sampling = val
                elif key == 'min_distance':
                    sc.min_distance = float(val)
                elif key == 'offset':
                    sc.offset = float(val)
                # Unknown keys are silently ignored (forward-compat).
                continue

            self.error(
                "expected 'item', 'exclude', 'align', or scatter attribute "
                "in scatter block", t
            )

        self.expect(TokenType.RBRACE)
        return sc

    def parse_scatter_item(self) -> ScatterItem:
        """Parse `item "models/..." { weight = 50; scale = 0.8 to 1.2; ... }`."""
        self.expect(TokenType.IDENT, 'item')
        model = self.expect(TokenType.STRING).value
        self.expect(TokenType.LBRACE)

        item = ScatterItem(model=model)

        while self.peek().type != TokenType.RBRACE:
            t = self.peek()
            if t.type == TokenType.IDENT and self.peek(1).type == TokenType.EQUALS:
                key = self.advance().value
                self.expect(TokenType.EQUALS)
                val = self.parse_value()

                if key == 'weight':
                    item.weight = int(float(val))
                elif key in ('scale', 'yaw', 'pitch', 'roll'):
                    # Could be "N" or "N to M"
                    if self.peek().type == TokenType.IDENT and self.peek().value == 'to':
                        self.advance()  # consume 'to'
                        high = float(self.expect(TokenType.NUMBER).value)
                        rng_val = (float(val), high)
                    else:
                        rng_val = float(val)
                    if key == 'scale':
                        item.scale = rng_val
                    elif key == 'yaw':
                        item.yaw = rng_val
                    elif key == 'pitch':
                        item.pitch = rng_val
                    elif key == 'roll':
                        item.roll = rng_val
                else:
                    # Unknown key — store as extra keyvalue to be emitted
                    # on the prop_static entity.
                    item.keyvalues[key] = val
                continue

            self.error(f"expected item attribute in 'item {model!r}' block", t)

        self.expect(TokenType.RBRACE)
        return item

    def _parse_preset_decl(self):
        """Parse `preset "name" { density = 0.6; item "tree.mdl" { ... }; ... }`.

        A preset is a reusable scatter config (§16.8). It has the same
        attributes as a scatter block minus the `surface` field.
        """
        from mapdsl.frontend.ast_nodes import Preset
        self.expect(TokenType.IDENT, 'preset')
        name = self.expect(TokenType.STRING).value
        self.expect(TokenType.LBRACE)

        pf = Preset(name=name)

        while self.peek().type != TokenType.RBRACE:
            t = self.peek()
            if t.type == TokenType.IDENT and t.value == 'item':
                item = self.parse_scatter_item()
                pf.items.append(item)
                continue
            if t.type == TokenType.IDENT and t.value == 'exclude':
                ex = self.parse_scatter_exclude()
                pf.excludes.append(ex)
                continue
            if t.type == TokenType.IDENT and t.value == 'align':
                self.advance()
                self.expect(TokenType.IDENT, 'to')
                self.expect(TokenType.IDENT, 'normal')
                pf.align_to_normal = True
                if self.peek().type == TokenType.IDENT and self.peek().value == 'tilt':
                    self.advance()
                    pf.tilt = float(self.expect(TokenType.NUMBER).value)
                continue
            if t.type == TokenType.IDENT and self.peek(1).type == TokenType.EQUALS:
                key = self.advance().value
                self.expect(TokenType.EQUALS)
                val = self.parse_value()
                if key == 'density':
                    pf.density = self._parse_density(val)
                elif key == 'cell':
                    pf.cell = float(val)
                elif key == 'seed':
                    pf.seed = int(float(val))
                elif key == 'sampling':
                    if val not in ('uniform', 'stratified'):
                        self.error(f"sampling must be 'uniform' or 'stratified', got {val!r}")
                    pf.sampling = val
                elif key == 'offset':
                    pf.offset = float(val)
                continue
            self.advance()

        self.expect(TokenType.RBRACE)
        return pf

    def parse_scatter_exclude(self) -> ScatterExclude:
        """Parse `exclude slope > N`, `exclude height > N`, or `exclude volume "name"`."""
        self.expect(TokenType.IDENT, 'exclude')
        kind_tok = self.expect(TokenType.IDENT)
        kind = kind_tok.value
        if kind not in ('slope', 'height', 'volume'):
            self.error(f"exclude kind must be 'slope', 'height', or 'volume', got {kind!r}",
                       kind_tok)
        if kind == 'volume':
            # exclude volume "rock_area" — expects a string brush name
            name = self.expect(TokenType.STRING).value
            return ScatterExclude(kind='volume', volume_name=name)
        op_tok = self.peek()
        if op_tok.type != TokenType.IDENT or op_tok.value not in ('>', '<'):
            self.error("expected '>' or '<' after exclude kind", op_tok)
        op = self.advance().value
        threshold = float(self.expect(TokenType.NUMBER).value)
        return ScatterExclude(kind=kind, op=op, threshold=threshold)

    def _parse_density(self, val: str) -> float:
        """Parse density value: float in [0, 1], or percentage like '50%'."""
        s = str(val).strip()
        if s.endswith('%'):
            return float(s[:-1]) / 100.0
        return float(s)

    # ─── Displacement (§4.11) ──────────────────────────────────────

    def parse_displacement(self) -> 'Displacement':
        """Parse a `displacement "name" { ... }` block.

        Grammar (spec §4.11):
            displacement_decl = "displacement", string, "{", { disp_attr }, "}"
            disp_attr = "base", "=", (shape_stmt | ref("name"))
                       | "face", "=", face_selector
                       | "power", "=", ("2" | "3" | "4")
                       | "elevation", "=", number
                       | "subdiv", "=", bool
                       | "flags", "=", integer
                       | "mat", "=", string
                       | "blend_mat", "=", string
                       | "normals", "{", { row_assign }, "}"
                       | "distances", "{", { row_assign }, "}"
                       | "alphas", "{", { row_assign }, "}"
                       | "triangle_tags", "{", { row_assign }, "}"
                       | paint_stmt
        """
        from mapdsl.frontend.ast_nodes import Displacement, DisplacementPaint
        self.expect(TokenType.IDENT, 'displacement')
        name = self.expect(TokenType.STRING).value
        self.expect(TokenType.LBRACE)

        disp = Displacement(name=name)

        while self.peek().type != TokenType.RBRACE:
            t = self.peek()

            # paint at (x y z) radius R height H [falloff F]
            # paint_alpha at (x y z) radius R alpha N [falloff F]
            if t.type == TokenType.IDENT and t.value in ('paint', 'paint_alpha'):
                paint = self.parse_paint(t.value == 'paint_alpha')
                disp.paints.append(paint)
                continue

            # Sub-blocks: normals { ... }, distances { ... }, alphas { ... },
            # triangle_tags { ... }, offsets { ... }, offset_normals { ... }
            if t.type == TokenType.IDENT and t.value in (
                    'normals', 'distances', 'alphas', 'triangle_tags',
                    'offsets', 'offset_normals'):
                block_name = self.advance().value
                rows = self._parse_row_block()
                if block_name == 'normals':
                    disp.normals_rows = rows
                elif block_name == 'distances':
                    disp.distances_rows = rows
                elif block_name == 'alphas':
                    disp.alphas_rows = rows
                elif block_name == 'triangle_tags':
                    disp.triangle_tags_rows = rows
                elif block_name == 'offsets':
                    disp.offsets_rows = rows
                elif block_name == 'offset_normals':
                    disp.offset_normals_rows = rows
                continue

            # allowed_verts { "10" "-1 -1 -1 ..." } — count followed by flags.
            # Kept verbatim: Source's encoding is a per-surface list of up to
            # 10 allowed vertices, not a per-vertex grid.
            if t.type == TokenType.IDENT and t.value == 'allowed_verts':
                self.advance()
                disp.allowed_verts_rows = self._parse_allowed_verts_block()
                continue

            # All other attributes are key = value
            if t.type == TokenType.IDENT and self.peek(1).type == TokenType.EQUALS:
                key = self.advance().value
                self.expect(TokenType.EQUALS)

                if key == 'base':
                    # base = box(...) or base = ref("name")
                    if self.peek().type == TokenType.IDENT and self.peek().value == 'ref':
                        self.advance()
                        self.expect(TokenType.LPAREN)
                        ref_name = self.expect(TokenType.STRING).value
                        self.expect(TokenType.RPAREN)
                        disp.base_brush_name = ref_name
                    else:
                        # Inline shape: base = box(...) or cube(...) etc.
                        sides = self.parse_helper_call()
                        disp.base_inline_sides = sides
                elif key == 'face':
                    # `face = normal(nx ny nz)` selects the face whose outward
                    # normal points that way — needed for slanted surfaces,
                    # which no axis alias can name.
                    if (self.peek().type == TokenType.IDENT
                            and self.peek().value == 'normal'):
                        self.advance()
                        coords = self.parse_value()
                        disp.face_selector = f"normal {coords}".strip()
                    else:
                        disp.face_selector = self.parse_value()
                    disp.face_explicit = True
                elif key == 'startposition':
                    vals = _parse_coord_triple(self.parse_value())
                    if vals is None:
                        self.record_error(
                            class_name="invalid_startposition",
                            message="startposition needs a (x y z) coordinate",
                        )
                    else:
                        disp.startposition = vals
                elif key == 'normal':
                    vals = _parse_coord_triple(self.parse_value())
                    if vals is None:
                        self.record_error(
                            class_name="invalid_normal",
                            message="normal needs a (x y z) coordinate",
                        )
                    else:
                        disp.normal = vals
                elif key == 'power':
                    val = self.parse_value()
                    disp.power = int(float(val))
                elif key == 'elevation':
                    disp.elevation = float(self.parse_value())
                elif key == 'subdiv':
                    val = self.parse_value().lower()
                    disp.subdiv = val in ('true', '1', 'yes')
                elif key == 'flags':
                    disp.flags = int(float(self.parse_value()))
                elif key == 'mat':
                    disp.mat = self.parse_value()
                elif key == 'blend_mat':
                    disp.blend_mat = self.parse_value()
                elif key == 'lightmapscale':
                    disp.lightmapscale = int(float(self.parse_value()))
                else:
                    # BUG-FE-024: previously this called parse_value(),
                    # which only consumes one token (NUMBER/STRING/IDENT/
                    # LPAREN-coord). If the unknown key's value was a
                    # helper call like `box((0 0 0), (256 256 128))`,
                    # parse_value() consumed only the IDENT "box" and left
                    # the arg list as orphan tokens, causing downstream
                    # parse errors. Now we use a brace/paren-depth-aware
                    # skip that consumes everything until the next
                    # key=value pair or the closing `}` of the displacement.
                    self.record_error(
                        class_name="unknown_displacement_attr",
                        severity="warning",
                        message=f"unknown displacement attribute {key!r} — skipping value",
                    )
                    # Skip the value: consume tokens until we see either
                    # `IDENT EQUALS` (next key) at depth 0, or RBRACE
                    # (end of displacement block).
                    depth = 0
                    while self.peek().type != TokenType.EOF:
                        cur = self.peek()
                        nxt = self.peek(1)
                        if depth == 0 and cur.type == TokenType.IDENT and nxt.type == TokenType.EQUALS:
                            break
                        if depth == 0 and cur.type == TokenType.RBRACE:
                            break
                        if cur.type == TokenType.LPAREN or cur.type == TokenType.LBRACE or cur.type == TokenType.LBRACKET:
                            depth += 1
                        elif cur.type == TokenType.RPAREN or cur.type == TokenType.RBRACE or cur.type == TokenType.RBRACKET:
                            if depth == 0:
                                break   # unbalanced — bail
                            depth -= 1
                        self.advance()
                continue

            self.error(f"expected displacement attribute or '}}' in '{name}' block", t)

        self.expect(TokenType.RBRACE)
        return disp

    def parse_paint(self, is_alpha: bool = False) -> 'DisplacementPaint':
        """Parse `paint at (x y z) radius R height H [falloff F]` or
        `paint_alpha at (x y z) radius R alpha N [falloff F]`.
        """
        from mapdsl.frontend.ast_nodes import DisplacementPaint
        self.advance()  # consume 'paint' or 'paint_alpha'
        self.expect(TokenType.IDENT, 'at')
        origin = self.parse_coord()
        self.expect(TokenType.IDENT, 'radius')
        radius = float(self.parse_value())

        if is_alpha:
            self.expect(TokenType.IDENT, 'alpha')
            alpha_val = int(float(self.parse_value()))
            height = 0.0
        else:
            self.expect(TokenType.IDENT, 'height')
            height = float(self.parse_value())
            alpha_val = 0

        falloff = "smooth"
        if self.peek().type == TokenType.IDENT and self.peek().value == 'falloff':
            self.advance()
            falloff = self.parse_value()

        return DisplacementPaint(
            origin=origin, radius=radius, height=height,
            falloff=falloff, is_alpha=is_alpha, alpha_value=alpha_val,
        )

    def _parse_row_block(self) -> list[str]:
        """Parse `{ row0 = ...; row1 = ...; ... }` — returns list of row strings."""
        self.expect(TokenType.LBRACE)
        rows = []
        while self.peek().type != TokenType.RBRACE:
            t = self.peek()
            if t.type == TokenType.IDENT and t.value.startswith('row'):
                self.advance()
                self.expect(TokenType.EQUALS)
                # A row is a run of space-separated numbers. Read the whole
                # run rather than one value so `row0 = 0 0 1 0 0 1` is a row
                # and not a single 2-tuple.
                num_parts = []
                while self.peek().type in (TokenType.NUMBER, TokenType.STRING):
                    num_parts.append(self.advance().value)
                if not num_parts:
                    self.error(f"expected numbers after {t.value} =", self.peek())
                    continue
                rows.append(' '.join(num_parts))
            elif t.type == TokenType.COMMA:
                self.advance()
            else:
                self.error("expected 'rowN' in row block", t)
                self.advance()   # avoid an infinite loop on junk
        self.expect(TokenType.RBRACE)
        return rows

    def _parse_allowed_verts_block(self) -> list[str]:
        """Parse `{ "10" "-1 -1 ..." }` — verbatim string entries.

        Returns a list of the quoted values, in order (count first).
        """
        self.expect(TokenType.LBRACE)
        entries = []
        while self.peek().type != TokenType.RBRACE:
            t = self.peek()
            if t.type == TokenType.STRING:
                self.advance()
                entries.append(t.value)
            elif t.type in (TokenType.NUMBER,):
                entries.append(self.advance().value)
            elif t.type == TokenType.IDENT and self.peek(1).type == TokenType.EQUALS:
                # Tolerate `rowN = ...` spelling for symmetry with the other
                # grids — Source uses positional strings, but accepting both
                # costs nothing.
                self.advance()
                self.expect(TokenType.EQUALS)
                entries.append(self.parse_value())
            else:
                self.error("expected quoted entry in allowed_verts", t)
                self.advance()
        self.expect(TokenType.RBRACE)
        return entries

    # ─── Prefab/include system (§4.17) ────────────────────────────

    def _parse_include(self, m: MapFile) -> None:
        """Parse `include "path" [as namespace]`.

        Reads the file, parses it, and merges its brushes/entities/etc.
        into the current MapFile.
        """
        import os
        import re
        from pathlib import Path
        self.expect(TokenType.IDENT, 'include')
        path = self.expect(TokenType.STRING).value

        # Optional `as <namespace>` (§9.4.2).
        namespace = None
        if self.peek().type == TokenType.IDENT and self.peek().value == 'as':
            self.advance()
            namespace = self.expect(TokenType.IDENT).value
            if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', namespace):
                self.record_error(
                    class_name="invalid_namespace",
                    message=f"include namespace {namespace!r} is not a valid "
                            "identifier",
                )
                namespace = None

        # §9.4.1 path forms:
        #   "prefabs/x.mapdsl"       relative to the including file
        #   "/prefabs/x.mapdsl"      relative to the project root
        #   "${LIB}/x.mapdsl"        environment variable expansion
        env_ok = True

        def _expand_env(text: str, where: str) -> str:
            nonlocal env_ok

            def repl(mo):
                nonlocal env_ok
                var = mo.group(1)
                if var not in os.environ:
                    env_ok = False
                    self.record_error(
                        class_name="include_env_missing",
                        message=f"{where}: environment variable ${{{var}}} is "
                                "not set",
                    )
                    return ""
                return os.environ[var]
            return re.sub(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}', repl, text)

        path = _expand_env(path, 'include')
        if not env_ok:
            # The path cannot resolve without the variable — a second
            # "file not found" for the mangled path helps nobody.
            return

        if path.startswith('/'):
            base = self._root_dir or os.getcwd()
            path = os.path.join(base, path.lstrip('/'))
        elif not os.path.isabs(path):
            base = self._current_dir or os.getcwd()
            path = os.path.join(base, path)

        if not os.path.exists(path):
            self.record_error(
                class_name="include_not_found",
                message=f'include: file not found: {path!r}',
            )
            return

        abs_path = os.path.abspath(path)

        # Circular include detection.
        if abs_path in self._include_stack:
            chain = " → ".join(self._include_stack + [abs_path])
            self.record_error(
                class_name="circular_include",
                message=f'circular include: {chain}',
            )
            return

        # Read and parse the included file.
        try:
            with open(path, 'r', encoding='utf-8') as f:
                included_source = f.read()
        except Exception as e:
            self.record_error(
                class_name="include_read_error",
                message=f'include: could not read {path!r}: {e}',
            )
            return

        # Parse the included source into a sub-AST.
        self._include_stack.append(abs_path)
        sub_tokens = lex(included_source)
        sub_parser = Parser(sub_tokens)
        # Share the brush and prefab registries.
        sub_parser._brush_registry = self._brush_registry
        sub_parser._prefab_registry = self._prefab_registry
        sub_parser._include_stack = self._include_stack
        # Nested includes resolve against THIS file's directory; a leading
        # `/` keeps resolving against the top-level project root.
        sub_parser._root_dir = self._root_dir
        sub_parser._current_dir = os.path.dirname(abs_path)
        sub_parser.fgd = self.fgd
        sub_ast = sub_parser.parse()
        self._include_stack.pop()

        # §9.4.2: `as <ns>` prefixes every declaration with `<ns>.`.
        if namespace:
            self._apply_namespace(sub_ast, namespace)
        else:
            # Un-namespaced merges share one namespace: two prefabs with the
            # same name would silently shadow each other.
            existing = {pf.name for pf in m.prefabs}
            for pf in sub_ast.prefabs:
                if pf.name in existing:
                    self.record_error(
                        class_name="name_collision",
                        message=f"include: prefab {pf.name!r} is already "
                                "defined — use `as <namespace>` to keep both",
                    )

        # Merge errors from the sub-parser.
        self.errors.extend(sub_parser.errors)

        # Merge the sub-AST into m.
        m.brushes.extend(sub_ast.brushes)
        m.entities.extend(sub_ast.entities)
        m.scatters.extend(sub_ast.scatters)
        m.displacements.extend(sub_ast.displacements)
        m.prefabs.extend(sub_ast.prefabs)
        m.instances.extend(sub_ast.instances)
        if sub_ast.cameras:
            m.cameras = sub_ast.cameras
        m.cordons.extend(sub_ast.cordons)
        # Merge header keys (sub-file keys don't override parent).
        for k, v in sub_ast.header.items():
            if k not in m.header:
                m.header[k] = v
        # Merge grids.
        for k, v in sub_ast.grids.items():
            if k not in m.grids:
                m.grids[k] = v
        # Merge variables.
        self.variables.update(sub_parser.variables)

        # BUG-FE-028: previously an unconditional `print(..., file=sys.stderr)`
        # ran on every include. Demoted to a compiler "info" record so it
        # appears in the structured error list (and respects --strict /
        # --quiet). The emitter / mapdsl.py can filter on severity="info".
        self.record_error(
            class_name="include_merged",
            severity="info",
            message=f'include: merged {path!r} ({len(sub_ast.brushes)} brushes, '
                    f'{len(sub_ast.entities)} entities)',
        )

    def _apply_namespace(self, sub_ast, namespace: str) -> None:
        """Prefix every declaration in `sub_ast` with `<namespace>.`.

        Brushes are renamed in the shared registry, brush entities keep their
        classname but get a namespaced targetname, and prefabs are renamed and
        re-registered. `instance` statements inside the included file keep
        working: references to prefabs *defined in that same file* are
        rewritten to the namespaced name.
        """
        prefix = f"{namespace}."

        def rename_brush(brush) -> None:
            if not brush.name:
                return
            old = brush.name
            if self._brush_registry.get(old) is brush:
                del self._brush_registry[old]
            brush.name = prefix + old
            self._brush_registry[brush.name] = brush

        for brush in sub_ast.brushes:
            rename_brush(brush)

        for ent in sub_ast.entities:
            if ent.name:
                ent.name = prefix + ent.name
            for brush in ent.brushes:
                rename_brush(brush)

        local_prefabs = {pf.name for pf in sub_ast.prefabs}
        for pf in sub_ast.prefabs:
            self._prefab_registry.pop(pf.name, None)
            pf.name = prefix + pf.name
            self._prefab_registry[pf.name] = pf

        for inst in sub_ast.instances:
            if inst.prefab_name in local_prefabs:
                inst.prefab_name = prefix + inst.prefab_name

    def _parse_prefab(self) -> 'Prefab':
        """Parse `prefab "name" { params { ... } brush ... entity ... }`.

        Stores the prefab definition. The body is NOT emitted directly —
        it's expanded when an `instance` references it.
        """
        from mapdsl.frontend.ast_nodes import Prefab, PrefabParam
        self.expect(TokenType.IDENT, 'prefab')
        name = self.expect(TokenType.STRING).value
        self.expect(TokenType.LBRACE)

        pf = Prefab(name=name)
        body_start = self.pos   # first token inside the braces
        # `params { ... }` is prefab metadata, not body: the body tokens kept
        # for per-instance re-parsing must start after it.
        seen_body_item = False
        body_start_after_params = None

        # §9.4.4: params are scoped to the prefab body. Save the outer scope
        # and restore it once the body has been parsed, so `params { height
        # = 128 }` does not leak into the including file's variables.
        saved_variables = dict(self.variables)

        # Parse the body — same dispatch as top-level, but stored on the prefab.
        while self.peek().type != TokenType.RBRACE:
            t = self.peek()

            # params { height = 128; width = 64; ... }
            if t.type == TokenType.IDENT and t.value == 'params':
                self.advance()
                self.expect(TokenType.LBRACE)
                while self.peek().type != TokenType.RBRACE:
                    if self.peek().type == TokenType.IDENT:
                        param_name = self.advance().value
                        self.expect(TokenType.EQUALS)
                        val = self.parse_value()
                        # Try to convert to float, else keep as string.
                        try:
                            val = float(val)
                        except (ValueError, TypeError):
                            pass
                        pf.params.append(PrefabParam(
                            name=param_name, default_value=val))
                        # Also set as a variable so $param refs work.
                        self.variables[param_name] = val
                    elif self.peek().type == TokenType.COMMA:
                        self.advance()
                    else:
                        # Unknown token in params block — skip to avoid hang.
                        self.error(f"expected param name in prefab params, got {self.peek().type} '{self.peek().value}'")
                        self.advance()
                self.expect(TokenType.RBRACE)
                if not seen_body_item and body_start_after_params is None:
                    body_start_after_params = self.pos
                continue

            # Parse body items (brush, entity, etc.) using the same
            # top-level dispatch logic. For MVP, we just parse them
            # and store on the prefab.
            if t.type == TokenType.IDENT and t.value == 'brush':
                seen_body_item = True
                brush = self.parse_brush()
                pf.brushes.append(brush)
                if brush.name:
                    self._brush_registry[brush.name] = brush
                continue

            if t.type == TokenType.IDENT and t.value == 'entity':
                seen_body_item = True
                ent = self.parse_entity()
                pf.entities.append(ent)
                continue

            # Skip other items we don't support in prefab bodies yet.
            self.record_error(
                class_name="prefab_unsupported_item",
                message=f"unsupported statement in prefab body: {t.value!r}",
            )
            self.advance()

        body_end = self.pos     # the closing brace index
        if body_start_after_params is not None:
            body_start = body_start_after_params
        # The slice needs its own EOF terminator: Parser.peek() falls back to
        # the last token, so a body ending in `}` would make the re-parsing
        # instance expansion loop on the brace forever.
        brace = self.tokens[body_end] if body_end < len(self.tokens) else None
        pf.body_tokens = self.tokens[body_start:body_end] + [
            Token(TokenType.EOF, '', brace.line if brace else 0,
                  brace.col if brace else 0)
        ]
        self.expect(TokenType.RBRACE)
        # Restore in place: `MapFile.variables` aliases this dict, so rebinding
        # it would drop every `let` declared after the prefab.
        self.variables.clear()
        self.variables.update(saved_variables)
        return pf

    def _parse_instance(self) -> 'Instance | None':
        """Parse `instance "prefab_name" at (x y z) { params { ... } }`."""
        from mapdsl.frontend.ast_nodes import Instance
        import sys
        self.expect(TokenType.IDENT, 'instance')
        prefab_name = self.expect(TokenType.STRING).value
        self.expect(TokenType.IDENT, 'at')
        origin = self.parse_coord()

        param_overrides = {}
        # Optional { params { ... } } block
        if self.peek().type == TokenType.LBRACE:
            self.expect(TokenType.LBRACE)
            while self.peek().type != TokenType.RBRACE:
                t = self.peek()
                if t.type == TokenType.IDENT and t.value == 'params':
                    self.advance()
                    self.expect(TokenType.LBRACE)
                    while self.peek().type != TokenType.RBRACE:
                        if self.peek().type == TokenType.IDENT:
                            param_name = self.advance().value
                            self.expect(TokenType.EQUALS)
                            val = self.parse_value()
                            try:
                                val = float(val)
                            except (ValueError, TypeError):
                                pass
                            param_overrides[param_name] = val
                        elif self.peek().type == TokenType.COMMA:
                            self.advance()
                        else:
                            # Unknown token in instance params — skip to avoid hang.
                            self.error(f"expected param name in instance params, got {self.peek().type} '{self.peek().value}'")
                            self.advance()
                    self.expect(TokenType.RBRACE)
                else:
                    self.advance()
            self.expect(TokenType.RBRACE)

        return Instance(prefab_name=prefab_name, origin=origin,
                         param_overrides=param_overrides)


def parse(source: str, fgd=None, source_path: str | None = None) -> MapFile:
    """Parse MapDSL source code into an AST.

    `fgd` is an optional `fgd.FGD` (see `fgd.load_fgd`).  When given, it
    supplies spawnflag bit values for the entity's own class and enables
    classname / keyvalue validation as warnings.  Without it the compiler
    behaves exactly as before.

    `source_path` is the file the source came from. Include paths resolve
    relative to it, and its directory becomes the project root for
    `/`-rooted includes (§9.4.1).
    """
    import os
    tokens = lex(source)
    parser = Parser(tokens)
    parser.fgd = fgd
    if source_path:
        parser._current_dir = os.path.dirname(os.path.abspath(source_path))
        parser._root_dir = parser._current_dir
    return parser.parse()
