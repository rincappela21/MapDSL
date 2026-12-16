#!/usr/bin/env python3
"""Verify all Phase 1 + Phase 2 fixes work as expected.

Each test exercises one specific fix from the audit.
"""
import sys
from pathlib import Path

# Make sure this script's own directory (src/) is importable on any platform.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mapdsl.console_compat import enable_utf8_console

enable_utf8_console()

from mapdsl.frontend.parser import parse
from mapdsl.backend.emitter import VMFEmitter, emit_vmf
from mapdsl.midend.face_ref import normal_to_angles
from mapdsl.midend.brush_helpers import cylinder, arch
from mapdsl.frontend.ast_nodes import Coord

passed = 0
failed = 0

def test(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {detail}")

print("\n=== Phase 1.1: parser infinite-loop fixes ===")
import subprocess
# Each of these should not hang
for src in [
    'brush "b" { box({ invalid }) }',  # FE-001
    'entity "e" func_door { spawnflags = [StartsOpen, 32 Toggle] }',  # FE-002
    'preview { views = [top, 32 perspective] }',  # FE-003
    'prefab "p" { params { 128 } }',  # FE-004a
]:
    try:
        result = subprocess.run(
            [sys.executable, '-c', f'from parser import parse; parse({src!r})'],
            # 20s, not 5s: an infinite loop still trips this, but a cold
            # first import of numpy/scipy (Windows AV scan) no longer does.
            capture_output=True, text=True, timeout=20,
            encoding='utf-8', errors='replace',
            cwd=str(Path(__file__).resolve().parent),
        )
        test(f"no hang: {src[:50]}...", result.returncode in (0, 1),
             f"exit={result.returncode}")
    except subprocess.TimeoutExpired:
        test(f"no hang: {src[:50]}...", False, "TIMED OUT (infinite loop)")

print("\n=== Phase 1.2: check subcommand crash ===")
_REPO_ROOT = Path(__file__).resolve().parent.parent
try:
    result = subprocess.run(
        [sys.executable, '-m', 'mapdsl',
         'check', str(_REPO_ROOT / 'examples' / 'helpers_test.vmdsl')],
        # 60s, not 10s: `check` loads the asset DB and the first run on a cold
        # machine can exceed 10s. Crucially this is guarded — an unguarded
        # TimeoutExpired used to abort the whole suite instead of failing
        # just this one check.
        capture_output=True, text=True, timeout=60,
        encoding='utf-8', errors='replace',
        cwd=str(_REPO_ROOT),
    )
    test("mapdsl.py check doesn't crash", result.returncode == 0,
         f"exit={result.returncode} {result.stderr[:200]}")
except subprocess.TimeoutExpired:
    test("mapdsl.py check doesn't crash", False,
         "TIMED OUT after 60s")

print("\n=== Phase 1.3: multi-brush guard list ===")
# Each of these should error, not silently flatten
# Note: parser error-recovery may also produce secondary errors (e.g. when
# it tries to call the helper at top level with missing args). We just
# check that the FIRST error mentions "top level" or "multiple brushes".
for helper in ['stairs', 'hollow', 'arch', 'revolve', 'subtract', 'intersect',
               'union', 'hull', 'array', 'mirror', 'translate', 'rotate', 'scale']:
    src = f'''brush "w" {{ box((-64 -64 0) (64 64 128)) }}
brush "b" {{ {helper}() }}'''
    ast = parse(src)
    has_err = any("top level" in e.message or
                  "multiple brushes" in e.message or
                  "transforms an input brush" in e.message
                  for e in ast.errors)
    test(f"{helper}() inside brush rejected", has_err,
         f"errors={[e.message for e in ast.errors[:2]]}")

print("\n=== Phase 1.4: parse_coord implicit-addition ===")
src = '''let w = 10
brush "b" {
  box((0 0 0) ($w 5 0))
}'''
ast = parse(src)
test("parse errors = 0", len(ast.errors) == 0)
if ast.brushes:
    sides = ast.brushes[0].sides
    max_x = max(p.x for s in sides for p in [s.plane.p1, s.plane.p2, s.plane.p3])
    max_y = max(p.y for s in sides for p in [s.plane.p1, s.plane.p2, s.plane.p3])
    test("($w 5 0) → (10, 5, 0) not (15, 0, 0)", max_x == 10.0 and max_y == 5.0,
         f"got max=({max_x}, {max_y})")

print("\n=== Phase 1.5: visgroup ID collision ===")
src = '''visgroup "architecture" { color = "128 128 128" }
visgroup "detail" { color = "200 100 50" }
brush "floor" { box((-128 -128 0) (128 128 8)) }
scatter "props" {
  density = 0.5
  surface = floor.top
  item "props/static_barrel" { }
}'''
ast = parse(src)
emitter = VMFEmitter()
vmf = emitter.emit(ast)
import re
# Find the visgroups block and only count IDs INSIDE it
vg_start = vmf.find('visgroups\n\t{')
vg_end = vmf.find('\n\t}', vg_start)
vg_block = vmf[vg_start:vg_end]
ids = re.findall(r'"visgroupid" "(\d+)"', vg_block)
# We should have 3 unique IDs: 1 for scatter, 2 for user visgroups
test("visgroups block has 3 entries (1 scatter + 2 user)", len(ids) == 3,
     f"ids={ids}")
test("all visgroup IDs unique", len(ids) == len(set(ids)),
     f"ids={ids}")

print("\n=== Phase 1.6: instance expansion before skybox ===")
# Hard to test without a full instance setup — just verify order in emit()
import inspect
emit_src = inspect.getsource(VMFEmitter.emit)
inst_idx = emit_src.find('_expand_instance')
sky_idx = emit_src.find('_generate_skybox')
spawn_idx = emit_src.find('_validate_player_spawns')
test("_expand_instance before _generate_skybox", inst_idx < sky_idx,
     f"inst={inst_idx} sky={sky_idx}")
test("_expand_instance before _validate_player_spawns", inst_idx < spawn_idx,
     f"inst={inst_idx} spawn={spawn_idx}")

print("\n=== Phase 1.7: fix_winding preserves _displacement ===")
# Test with a brush whose winding is outward (will trigger fix_winding)
from mapdsl.frontend.ast_nodes import Side, Plane, Brush, Displacement
# Build a brush with outward winding (CW from outside)
outward_side = Side(
    plane=Plane(Coord(0,0,0), Coord(64,64,0), Coord(128,0,0)),  # outward for -Z face
    material="test/test"
)
outward_side._displacement = Displacement(name="test", power=2)
b = Brush(name="test", sides=[outward_side])
b.helper_params = {}
m = parse('brush "stub" { box((0 0 0) (1 1 1)) }')
m.brushes = [b]
emitter = VMFEmitter()
vmf = emitter.emit(m)
test("dispinfo emitted after fix_winding flip", 'dispinfo' in vmf,
     "no dispinfo found in VMF output")

print("\n=== Phase 2.9: face-ref suffix in place_on / scatter ===")
src1 = '''brush "w" { box((-64 -64 0) (64 64 128)) }
entity "e" prop_static {
  place on w.face[2] at uv(0.5 0.5)
  model = "props/static_barrel.mdl"
}'''
ast1 = parse(src1)
test("place on w.face[2] parses", len(ast1.errors) == 0,
     f"errors={[e.message for e in ast1.errors]}")
if ast1.entities and ast1.entities[0].place_on:
    test("face_ref kind is 'index'", ast1.entities[0].place_on.face_ref.kind == 'index',
         f"kind={ast1.entities[0].place_on.face_ref.kind}")

src2 = '''brush "w" { box((-64 -64 0) (64 64 128)) }
scatter "s" on w.face(normal 0 0 1) {
  density = 0.5
  item "props/static_barrel" { }
}'''
ast2 = parse(src2)
test("scatter on w.face(normal 0 0 1) parses", len(ast2.errors) == 0,
     f"errors={[e.message for e in ast2.errors]}")
if ast2.scatters:
    test("surface contains 'normal'", "normal" in ast2.scatters[0].surface,
         f"surface={ast2.scatters[0].surface}")

print("\n=== Phase 2.10: parse_cordon active=false and mins=(...) ===")
src = '''cordon {
  mins = (-100 -100 -100)
  maxs = (100 100 100)
  active = false
}'''
ast = parse(src)
test("cordon with mins= and active=false parses", len(ast.errors) == 0,
     f"errors={[e.message for e in ast.errors]}")
if ast.cordons:
    c = ast.cordons[0]
    test("active=False preserved", c.active == False, f"active={c.active}")
    test("mins correct", c.mins.x == -100 and c.mins.y == -100 and c.mins.z == -100,
         f"mins={c.mins}")

print("\n=== Phase 2.11: normal_to_angles for +Z ===")
test("+Z → (0, 0, 0)", normal_to_angles((0, 0, 1)) == (0.0, 0.0, 0.0),
     f"got {normal_to_angles((0, 0, 1))}")
test("+X → (90, 0, 0)", normal_to_angles((1, 0, 0)) == (90.0, 0.0, 0.0),
     f"got {normal_to_angles((1, 0, 0))}")
test("-Z → (180, 0, 0)", normal_to_angles((0, 0, -1)) == (180.0, 0.0, 0.0),
     f"got {normal_to_angles((0, 0, -1))}")

print("\n=== Phase 2.12: cylinder cap winding for axis=x/y ===")
for axis in ['x', 'y', 'z']:
    cyl = cylinder(Coord(0, 0, 0), 64, 128, 8, axis, "test/test")
    # Find cap sides (perpendicular to the axis)
    cap_sides = []
    for s in cyl:
        if axis == 'x' and s.plane.p1.x == s.plane.p2.x == s.plane.p3.x:
            cap_sides.append(s)
        elif axis == 'y' and s.plane.p1.y == s.plane.p2.y == s.plane.p3.y:
            cap_sides.append(s)
        elif axis == 'z' and s.plane.p1.z == s.plane.p2.z == s.plane.p3.z:
            cap_sides.append(s)
    test(f"axis={axis} has 2 cap sides", len(cap_sides) == 2,
         f"got {len(cap_sides)}")
    # Check each cap is INWARD (normal points toward 0,0,0 or center along axis)
    for i, s in enumerate(cap_sides):
        p1, p2, p3 = s.plane.p1, s.plane.p2, s.plane.p3
        v1 = (p2.x-p1.x, p2.y-p1.y, p2.z-p1.z)
        v2 = (p3.x-p1.x, p3.y-p1.y, p3.z-p1.z)
        nx = v1[1]*v2[2] - v1[2]*v2[1]
        ny = v1[2]*v2[0] - v1[0]*v2[2]
        nz = v1[0]*v2[1] - v1[1]*v2[0]
        # Cap at x=cx=0 should have +X normal (inward); cap at x=cx+h=128 should have -X
        if axis == 'x':
            expected_sign = 1 if s.plane.p1.x == 0 else -1
            test(f"axis={axis} cap {i} (x={s.plane.p1.x}) normal sign",
                 (nx > 0) == (expected_sign > 0),
                 f"nx={nx} expected_sign={expected_sign}")
        elif axis == 'y':
            expected_sign = 1 if s.plane.p1.y == 0 else -1
            test(f"axis={axis} cap {i} (y={s.plane.p1.y}) normal sign",
                 (ny > 0) == (expected_sign > 0),
                 f"ny={ny} expected_sign={expected_sign}")
        else:
            expected_sign = 1 if s.plane.p1.z == 0 else -1
            test(f"axis={axis} cap {i} (z={s.plane.p1.z}) normal sign",
                 (nz > 0) == (expected_sign > 0),
                 f"nz={nz} expected_sign={expected_sign}")

print("\n=== Phase 2.13: displacement normals for negative-axis face ===")
# Use the correct syntax: base = ref("name")
src = '''brush "floor" { box((-128 -128 0) (128 128 8)) }
displacement "ceil" {
  base = ref("floor")
  face = bottom
  power = 2
}'''
ast = parse(src)
test("displacement with face=bottom parses", len(ast.errors) == 0,
     f"errors={[e.message for e in ast.errors]}")

print("\n=== Phase 2.14: invalid hex color error ===")
src = '''light "l" at (0 0 64) color #FF brightness 200'''
ast = parse(src)
test("#FF produces an error mentioning hex color",
     any("hex color" in e.message for e in ast.errors),
     f"errors={[e.message for e in ast.errors]}")

print("\n=== Phase 2.15: unknown spawnflag records warning ===")
src = '''entity "d1" func_door {
  spawnflags = StartsOpen | FooBarBaz
  speed = 100
}'''
ast = parse(src)
test("FooBarBaz spawnflag records a warning",
     any("FooBarBaz" in e.message and e.severity == "warning" for e in ast.errors),
     f"errors={[e.message for e in ast.errors]}")

print("\n=== Phase 1 (ROADMAP): recognition self-validation ===")
# The guard must ACCEPT a recognition that reproduces the solid exactly and
# REJECT one that does not.  These test the mechanism rather than any single
# recognizer bug, so they stay valid as recognition accuracy improves.
import mapdsl.reverse.converter as _v

_ref_ast = parse('brush "a" { box((0 0 0) (128 128 128), "dev/dev_measurewall01a") }')
_ref_solid = _ref_ast.brushes[0] if _ref_ast.brushes else None
_em = _v.MapDSLEmitter()

if _ref_solid is None:
    test("guard test fixture parses", False, "reference box did not parse")
else:
    test("guard accepts an exact re-emission",
         _em._recognition_is_faithful(
             _ref_solid,
             'brush "a" { box((0 0 0) (128 128 128), "dev/dev_measurewall01a") }'),
         "exact re-emission was rejected")
    test("guard rejects a different size",
         not _em._recognition_is_faithful(
             _ref_solid,
             'brush "a" { box((0 0 0) (64 64 64), "dev/dev_measurewall01a") }'),
         "a half-size box was accepted as the same shape")
    test("guard rejects a different shape",
         not _em._recognition_is_faithful(
             _ref_solid,
             'brush "a" { wedge((0 0 0) (128 128 128) "w" "dev/dev_measurewall01a") }'),
         "a wedge was accepted as a box")

test("validation is on by default",
     _v.MapDSLEmitter().validate_recognitions is True)
test("validation can be disabled",
     _v.MapDSLEmitter(validate_recognitions=False).validate_recognitions is False)

try:
    _help = subprocess.run(
        [sys.executable, '-m', 'mapdsl.reverse.converter', '--help'],
        capture_output=True, text=True, encoding='utf-8', errors='replace',
        timeout=60, cwd=str(_REPO_ROOT),
    )
    test("--no-validate is exposed on the CLI", '--no-validate' in _help.stdout,
         "flag missing from --help")
except subprocess.TimeoutExpired:
    test("--no-validate is exposed on the CLI", False, "--help timed out")

print("\n=== Phase 4: FGD parsing (spawnflags, classes, keyvalues) ===")
import mapdsl.backend.fgd as _fgdmod

_FGD_PATH = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "sample.fgd"
_fgd = _fgdmod.load_fgd(_FGD_PATH)
test("FGD parses every class",
     sorted(_fgd.classes) == ['Angles', 'Targetname', 'func_door', 'info_target', 'light'],
     f"classes={sorted(_fgd.classes)}")
# Bit values must be the ones written in the file, gaps included: the sample
# deliberately declares 1, 4, 8, 32, 64 for func_door, matching Hammer's own
# base.fgd.  A positional rewrite would make Toggle=16 and silently change
# every door in the map.
_door_bits = _fgd.spawnflag_bits("func_door")
test("FGD keeps explicit spawnflag bit values",
     _door_bits.get('startsopen') == 1 and _door_bits.get('nonsolidtoplayer') == 4
     and _door_bits.get('toggle') == 32 and _door_bits.get('nonsolid') == 64,
     f"bits={_door_bits}")
test("FGD inherits base-class keyvalues",
     {'targetname', 'speed'} <= _fgd.keyvalues("func_door"),
     f"keys={sorted(_fgd.keyvalues('func_door'))}")
test("FGD resolves multi-level base classes",
     'angles' in _fgd.keyvalues("info_target"),
     f"keys={sorted(_fgd.keyvalues('info_target'))}")
test("FGD marks base classes as non-spawnable",
     not _fgd.is_known("Targetname") and _fgd.is_known("func_door"),
     "base class was treated as a spawnable entity")
test("FGD records I/O signatures",
     'Open' in _fgd.inputs("func_door") and 'OnFullyOpen' in _fgd.outputs("func_door"),
     f"inputs={sorted(_fgd.inputs('func_door'))}")

_src_fgd = '''
entity "d1" func_door {
  spawnflags = StartsOpen | Toggle
  speed = 100
}
'''
_ast_fgd = parse(_src_fgd, fgd=_fgd)
test("FGD drives spawnflag name resolution",
     len(_ast_fgd.errors) == 0 and _ast_fgd.entities[0].spawnflags == 33,
     f"spawnflags={_ast_fgd.entities[0].spawnflags} "
     f"errors={[e.message for e in _ast_fgd.errors]}")

_ast_bad = parse('entity "d" func_door { nope = 1 }\nentity "b" func_brush {}\n', fgd=_fgd)
_classes = {e.class_name for e in _ast_bad.errors}
test("FGD warns on unknown entity class", 'unknown_entity' in _classes,
     f"errors={[e.class_name for e in _ast_bad.errors]}")
test("FGD warns on unknown keyvalue", 'unknown_keyvalue' in _classes,
     f"errors={[e.class_name for e in _ast_bad.errors]}")
test("FGD warnings do not block a compile",
     all(e.severity == 'warning' for e in _ast_bad.errors),
     f"severities={[e.severity for e in _ast_bad.errors]}")

import mapdsl.reverse.converter as _v2m
_door_vmf = '''
world
{
	"id" "1"
	"classname" "worldspawn"
}
entity
{
	"id" "2"
	"classname" "func_door"
	"targetname" "d1"
	"spawnflags" "33"
}
'''
_plain = _v2m.convert_vmf_text(_door_vmf)
_named = _v2m.convert_vmf_text(_door_vmf, fgd=_fgd)
test("reverse emits a numeric spawnflags without an FGD",
     'spawnflags = 33' in _plain, "name lookup ran without an FGD")
test("reverse emits spawnflag NAMES with an FGD",
     'spawnflags = StartsOpen | Toggle' in _named,
     f"got: {[ln.strip() for ln in _named.splitlines() if 'spawnflags' in ln]}")
# The named form must parse back to the same bitmask.
_ast_named = parse(_named, fgd=_fgd)
test("named spawnflags round-trip to the same bitmask",
     len(_ast_named.errors) == 0 and _ast_named.entities[0].spawnflags == 33,
     f"spawnflags={_ast_named.entities[0].spawnflags}")

try:
    _fgdmod.load_fgd(_FGD_PATH.parent / "does_not_exist.fgd")
    test("missing FGD raises FGDParseError", False, "no exception")
except _fgdmod.FGDParseError:
    test("missing FGD raises FGDParseError", True)

print("\n=== Phase 4.3: texture system (align / scale / lock) ===")
import math as _math

from mapdsl.midend.brush_helpers import rotate_brush as _rotate, translate_brush as _translate, \
    mirror_brush as _mirror, scale_brush as _scale

_tex_src = '''
brush "w" {
    box((0 0 0) (64 64 64), "dev/dev_measurewall01a")
    align = face
    scale = 0.5
}
'''
_tex_ast = parse(_tex_src)
_tex_vmf = emit_vmf(_tex_ast)
_axes = [ln for ln in _tex_vmf.splitlines() if '"uaxis"' in ln or '"vaxis"' in ln]
test("align = face emits an axis per side", len(_axes) == 12, f"{len(_axes)} axis lines")
test("scale = N sets the uaxis scale field",
     all(ln.strip().rstrip('"').endswith(' 0.5') for ln in _axes),
     f"first axis line: {_axes[0].strip()!r}")

# The emitted face axes must actually lie IN their face plane: u and v are
# perpendicular to the face normal and to each other.  Check every side of the
# compiled brush against its own plane normal.
_bad_axes = []
for _s in _tex_ast.brushes[0].sides:
    _corr = VMFEmitter().fix_winding(_s, VMFEmitter().compute_brush_center(_tex_ast.brushes[0].sides))
    _n = VMFEmitter().compute_normal(_corr.plane)
    _u, _v = VMFEmitter().compute_face_axes(_corr, _n)
    for _axis, _label in ((_u, 'u'), (_v, 'v')):
        _dot = abs(sum(_axis[i] * _n[i] for i in range(3)))
        if _dot > 1e-6:
            _bad_axes.append((_label, _dot))
    _uv = abs(sum(_u[i] * _v[i] for i in range(3)))
    if _uv > 1e-6:
        _bad_axes.append(('uv', _uv))
    if abs(sum(x * x for x in _u[:3]) ** 0.5 - 1.0) > 1e-6:
        _bad_axes.append(('u-len', 0))
test("align = face axes lie in the face plane and are unit length",
     not _bad_axes, f"bad axes: {_bad_axes[:3]}")

_align_world = parse('brush "w" { box((0 0 0) (64 64 64)) align = world }')
_world_vmf = emit_vmf(_align_world)
test("align = world keeps world-aligned axes",
     '"uaxis" "[1 0 0 0] 0.25"' in _world_vmf or '"uaxis" "[0 1 0 0] 0.25"' in _world_vmf,
     "no world-aligned axis found")

_bad_align = parse('brush "w" { box((0 0 0) (64 64 64)) align = sideways }')
test("unknown align mode warns and falls back to world",
     any(e.class_name == 'invalid_align_mode' for e in _bad_align.errors)
     and '"uaxis" "[1 0 0 0] 0.25"' in emit_vmf(_bad_align),
     f"errors={[e.class_name for e in _bad_align.errors]}")

# Texture lock (spec §6.3, default true): the UV axes follow the geometry.
_tex_brush = parse('''
brush "w" {
    box((0 0 0) (64 64 64))
    face +z { uaxis = [1 0 0 0] 0.25  vaxis = [0 1 0 0] 0.25 }
}
''').brushes[0]

def _u_of(brush):
    return next((s.uaxis for s in brush.sides if s.uaxis), None)

_u0 = _u_of(_tex_brush)
test("texture lock: no transform leaves the axis alone", _u0 == (1.0, 0.0, 0.0, 0.0, 0.25),
     f"u={_u0}")
_rot = _u_of(_rotate(_tex_brush, 'z', 90))
test("texture lock: rotate turns the u axis",
     abs(_rot[0]) < 1e-6 and abs(_rot[1] - 1.0) < 1e-6,
     f"u after 90 deg about Z = {_rot}")
_trans = _u_of(_translate(_tex_brush, 100, 0, 0))
test("texture lock: translate compensates the offset",
     abs(_trans[3] + 100.0) < 1e-6, f"offset={_trans[3]}")
_mir = _u_of(_mirror(_tex_brush, 'x', 0))
test("texture lock: mirror flips the u axis",
     abs(_mir[0] + 1.0) < 1e-6, f"u after mirror = {_mir}")
_sca = _u_of(_scale(_tex_brush, 2.0))
test("texture lock: scale divides the axis by the factor",
     abs(_sca[0] - 0.5) < 1e-6, f"u after 2x scale = {_sca}")

_tex_brush.helper_params['lock'] = False
_unlocked = _u_of(_rotate(_tex_brush, 'z', 90))
test("lock = false leaves the axes untouched",
     _unlocked == (1.0, 0.0, 0.0, 0.0, 0.25), f"u={_unlocked}")
_tex_brush.helper_params.pop('lock')

print("\n=== Phase 4: CSG union no longer consumes its own result ===")
# `union(ref(a), ref(b))` used to emit ZERO solids: the parser marks the ref
# arguments `_csg_consumed` after the helper returns, and `union_brushes`
# returned those same brush objects, so consuming the inputs consumed the
# result as well.  Silent geometry deletion, no error.

def _solid_count(vmf_text: str) -> int:
    return sum(1 for ln in vmf_text.splitlines() if ln.strip() == 'solid')

_union_src = '''
brush "a" { box((0 0 0) (256 256 256), "dev/dev_measurewall01a") }
brush "b" { box((128 128 0) (384 384 256), "dev/dev_measurewall01a") }
union(ref("a"), ref("b"))
'''
_union_ast = parse(_union_src)
test("union() source parses cleanly", len(_union_ast.errors) == 0,
     f"errors={[e.message for e in _union_ast.errors]}")
_union_vmf = emit_vmf(_union_ast)
test("union(a, b) emits two solids", _solid_count(_union_vmf) == 2,
     f"emitted {_solid_count(_union_vmf)} solid(s) — union consumed its own result")

# The other CSG operations must keep consuming their inputs.
_csg_cases = {
    'subtract': 'subtract(ref("a"), ref("b"))',
    'intersect': 'intersect(ref("a"), ref("b"))',
}
for _op, _call in _csg_cases.items():
    _ast = parse('\n'.join([
        'brush "a" { box((0 0 0) (256 256 256), "dev/dev_measurewall01a") }',
        'brush "b" { box((128 128 0) (384 384 256), "dev/dev_measurewall01a") }',
        _call,
    ]) + '\n')
    _n = _solid_count(emit_vmf(_ast))
    test(f"{_op}() consumes its inputs and emits a result", 1 <= _n <= 2 and _n >= 1,
         f"emitted {_n} solids")

# A union result must be geometrically present, not just counted.
from mapdsl.preview.vmf_mesh import parse_vmf as _parse_vmf
_union_solids = _parse_vmf(_union_vmf, is_path=False)
_union_boxes = set()
for _s in _union_solids:
    _xs = [p[0] for _side in _s.sides for p in (_side.p1, _side.p2, _side.p3)]
    _ys = [p[1] for _side in _s.sides for p in (_side.p1, _side.p2, _side.p3)]
    _zs = [p[2] for _side in _s.sides for p in (_side.p1, _side.p2, _side.p3)]
    _union_boxes.add((round(min(_xs)), round(min(_ys)), round(min(_zs)),
                      round(max(_xs)), round(max(_ys)), round(max(_zs))))
test("union result covers both inputs",
     (0, 0, 0, 256, 256, 256) in _union_boxes
     and (128, 128, 0, 384, 384, 256) in _union_boxes,
     f"boxes={sorted(_union_boxes)}")

print("\n=== Phase 4.4: displacement (real grids, subdiv, validation) ===")

# A power-2 base: 5x5 vertex grids, 4x8 triangle tags.
_disp_grid_src = '''
displacement "t" {
    base = box((-64 -64 -16) (64 64 0))
    face = top
    power = 2
    subdiv = true
    flags = 2
    distances {
        row0 = 0 0 0 0 0
        row1 = 0 16 32 16 0
        row2 = 0 32 64 32 0
        row3 = 0 16 32 16 0
        row4 = 0 0 0 0 0
    }
    offsets {
        row0 = 0 0 0  0 0 0  0 0 0  0 0 0  0 0 0
        row1 = 0 0 0  0 0 0  0 0 0  0 0 0  0 0 0
        row2 = 0 0 0  0 0 0  0 0 4  0 0 0  0 0 0
        row3 = 0 0 0  0 0 0  0 0 0  0 0 0  0 0 0
        row4 = 0 0 0  0 0 0  0 0 0  0 0 0  0 0 0
    }
    allowed_verts {
        "0"
        "-1 -1 -1 -1 -1 -1 -1 -1 -1 -1"
    }
}
'''
_disp_ast = parse(_disp_grid_src)
test("displacement with real grids parses without errors",
     len(_disp_ast.errors) == 0,
     f"errors={[e.message for e in _disp_ast.errors]}")
_disp_d = _disp_ast.displacements[0]
test("offsets block reaches the AST", len(_disp_d.offsets_rows) == 5,
     f"{len(_disp_d.offsets_rows)} rows")
test("allowed_verts block reaches the AST",
     _disp_d.allowed_verts_rows == ['0', '-1 -1 -1 -1 -1 -1 -1 -1 -1 -1'],
     f"{_disp_d.allowed_verts_rows!r}")

_disp_vmf = emit_vmf(_disp_ast)
_dispinfo = _disp_vmf[_disp_vmf.index('dispinfo'):]

def _block_rows(text, block):
    """Rows of a dispinfo sub-block, in order."""
    start = text.index(block)
    depth = 0
    rows = []
    for ln in text[start:].splitlines()[1:]:
        if '{' in ln:
            depth += 1
        elif '}' in ln:
            depth -= 1
            if depth <= 0:
                break
        elif '"row' in ln:
            rows.append(ln.strip().split('"')[3])
    return rows

_off = _block_rows(_dispinfo, 'offsets')
test("user offsets are emitted verbatim",
     len(_off) == 5 and _off[2].split()[8] == '4', f"row2={_off[2] if _off else None!r}")
_dist = _block_rows(_dispinfo, 'distances')
test("user distances are emitted verbatim",
     len(_dist) == 5 and _dist[2] == '0 32 64 32 0', f"row2={_dist[2] if _dist else None!r}")
test("allowed_verts entries are emitted verbatim",
     '"-1 -1 -1 -1 -1 -1 -1 -1 -1 -1"' in _dispinfo,
     "allowed_verts row missing")
test("subdiv = true emits \"subdiv\" \"1\"", '"subdiv" "1"' in _dispinfo)
test("flags = 2 is emitted", '"flags" "2"' in _dispinfo)

# Defaults: an untouched surface keeps Hammer's "allowed_count" "0" and a
# zero offsets grid rather than synthesised offset data.
_disp_default = emit_vmf(parse('''
displacement "d" {
    base = box((-64 -64 -16) (64 64 0))
    face = top
    power = 2
}
'''))
test("default allowed_verts is \"allowed_count\" \"0\"",
     '"allowed_count" "0"' in _disp_default)
_default_off = _block_rows(_disp_default[_disp_default.index('dispinfo'):], 'offsets')
test("default offsets are zero (Hammer behaviour, no double displacement)",
     _default_off and all(set(r.split()) == {'0'} for r in _default_off),
     f"{_default_off[:1]!r}")

# --- validation ---------------------------------------------------------
def _disp_errors(src):
    return [e for e in parse(src).errors if e.class_name.startswith('displacement')]

_bad = parse('''
entity "door1" func_door {
    brush "door_brush" { box((0 0 0) (64 64 128)) }
}
displacement "d" {
    base = ref("door_brush")
    face = top
    power = 3
}
''')
test("displacement on a brush entity is an error",
     any(e.class_name == 'displacement_on_brush_entity' and e.severity == 'error'
         for e in _bad.errors),
     f"{[(e.class_name, e.severity) for e in _bad.errors]}")

_degen = _disp_errors('''
displacement "s" {
    base = box((-64 -64 0) (64 64 0))
    face = top
}
''')
test("zero-volume base is rejected",
     any(e.class_name == 'displacement_base_degenerate' for e in _degen),
     f"{_degen}")

_power = _disp_errors('''
displacement "p" {
    base = box((-64 -64 -16) (64 64 0))
    face = top
    power = 5
}
''')
test("power outside 2..4 is rejected",
     any(e.class_name == 'displacement_power_invalid' for e in _power), f"{_power}")

_power4 = _disp_errors('''
displacement "p4" {
    base = box((-64 -64 -16) (64 64 0))
    face = top
    power = 4
}
''')
test("power = 4 warns about physics",
     any(e.class_name == 'displacement_power4_physics' and e.severity == 'warning'
         for e in _power4), f"{_power4}")

_ambig = _disp_errors('''
displacement "c" {
    base = cylinder((0 0 0), 64, 64, 8, "z")
}
''')
test("cylinder base without `face` is ambiguous",
     any(e.class_name == 'displacement_face_ambiguous' for e in _ambig), f"{_ambig}")

# A triangular prism: the triangle caps are 3-sided, so `face = top`
# names a face that cannot hold a displacement.
_notquad = _disp_errors('''
displacement "t" {
    base = prism([(0 0) (128 0) (64 96)] 64 "z")
    face = 1
}
''')
test("non-quad face is rejected",
     any(e.class_name == 'displacement_face_not_quad' for e in _notquad), f"{_notquad}")

_missing = _disp_errors('''
displacement "m" {
    base = ref("nope")
    face = top
}
''')
test("missing base brush is an error",
     any(e.class_name == 'displacement_base_missing' for e in _missing), f"{_missing}")

_rows = _disp_errors('''
displacement "r" {
    base = box((-64 -64 -16) (64 64 0))
    face = top
    power = 3
    distances {
        row0 = 0 0 0
    }
}
''')
test("wrong-sized grid rows warn (not error)",
     any(e.class_name == 'displacement_grid_size' and e.severity == 'warning'
         for e in _rows), f"{_rows}")

print("\n=== Phase 4.5: prefab / include (namespaces, ${VAR}, $param arithmetic) ===")
import os as _os
import tempfile as _tempfile

# --- $param arithmetic ---------------------------------------------------
_arith_src = '''
prefab "p" {
    params { width = 64, height = 128, steps = 8 }
    brush "b" { box((-$width / 2 0 0), ($width / 2 16 $height / $steps)) }
}
instance "p" at (0 0 0)
'''
_arith_ast = parse(_arith_src)
test("$param arithmetic parses (unary minus, division)",
     len(_arith_ast.errors) == 0,
     f"errors={[e.message for e in _arith_ast.errors]}")
_arith_solids = _parse_vmf(emit_vmf(_arith_ast), is_path=False)
_ax = [p[0] for s in _arith_solids for side in s.sides
       for p in (side.p1, side.p2, side.p3)]
_az = [p[2] for s in _arith_solids for side in s.sides
       for p in (side.p1, side.p2, side.p3)]
test("$param arithmetic reaches the emitted geometry",
     _arith_solids and round(min(_ax)) == -32 and round(max(_ax)) == 32
     and round(max(_az)) == 16,
     f"x={min(_ax) if _ax else None}..{max(_ax) if _ax else None}, "
     f"z_max={max(_az) if _az else None}")

# A string variable as a positional helper argument (`box(min, max, $mat)`) is
# the most common `$var` usage in the examples — it must stay a string.
_strvar_src = '''
let mat = "dev/dev_measurewall01a"
brush "b" { box((0 0 0), (64 64 64), $mat) }
'''
_strvar_ast = parse(_strvar_src)
_strvar_vmf = emit_vmf(_strvar_ast)
test("a string $var as a helper argument stays a string",
     not _strvar_ast.errors and 'dev/dev_measurewall01a' in _strvar_vmf,
     f"errors={[e.message for e in _strvar_ast.errors]}")

# --- per-instance overrides re-parse the body ---------------------------
_override_src = '''
prefab "rail" {
    params { width = 64, height = 128 }
    brush "rail" { box((-$width / 2 0 0), ($width / 2 16 $height)) }
}
instance "rail" at (0 0 0)
instance "rail" at (512 0 0) { params { width = 256, height = 64 } }
'''
_ov_solids = _parse_vmf(emit_vmf(parse(_override_src)), is_path=False)
_spans = sorted({(round(min([p[0] for side in s.sides for p in (side.p1, side.p2, side.p3)])),
                  round(max([p[0] for side in s.sides for p in (side.p1, side.p2, side.p3)])))
                 for s in _ov_solids})
test("instance overrides change the clone's geometry, not the whole prefab",
      _spans == [(-32, 32), (384, 640)], f"spans={_spans}")

# --- scoping: params do not leak (§9.4.4) --------------------------------
_scope_src = '''
let height = 64
prefab "p" {
    params { height = 128 }
    brush "in" { box((0 0 0), (16 16 $height)) }
}
brush "out" { box((0 0 0), ($height $height $height)) }
instance "p" at (0 0 0)
'''
_scope_ast = parse(_scope_src)
_scoped_brush = [b for b in _scope_ast.brushes if b.name == 'out'][0]
_out_max_z = max(s.plane.p3.z for s in _scoped_brush.sides if s.plane)
_prefab_brush = _scope_ast.prefabs[0].brushes[0]
_in_max_z = max(s.plane.p3.z for s in _prefab_brush.sides if s.plane)
test("prefab params shadow globals inside the body only",
     _in_max_z == 128 and _out_max_z == 64,
     f"in={_in_max_z}, out={_out_max_z}")

# `let` after a prefab must still reach MapFile.variables (the params restore
# must not rebind the dict the map aliases).
_after_src = '''
let before = 16
prefab "p" { params { h = 128 } brush "b" { box((0 0 0), (16 16 $h)) } }
let after = 32
'''
_after_ast = parse(_after_src)
test("variables declared after a prefab are kept",
     _after_ast.variables.get('after') == 32 and 'h' not in _after_ast.variables,
     f"{_after_ast.variables}")

# --- includes: namespaces, ${VAR}, collisions, path forms ----------------
tmpdir = Path(_tempfile.mkdtemp(prefix="mapdsl_incl_"))
lib = tmpdir / "lib"
lib.mkdir()
(lib / "door.mapdsl").write_text(
    'prefab "doorway" { params { width = 64 } '
    'brush "frame" { box((-$width / 2 0 0), ($width / 2 16 64)) } }\n',
    encoding='utf-8')
(lib / "twin.mapdsl").write_text(
    'prefab "doorway" { params { width = 32 } '
    'brush "frame" { box((0 0 0), (32 32 32)) } }\n',
    encoding='utf-8')

_ns_src = 'include "lib/door.mapdsl" as kit\ninstance "kit.doorway" at (0 0 0)\n'
_ns_path = tmpdir / "map.vmdsl"
_ns_path.write_text(_ns_src, encoding='utf-8')
_ns_ast = parse(_ns_src, source_path=str(_ns_path))
_ns_solids = _parse_vmf(emit_vmf(_ns_ast), is_path=False)
_ns_xmax = max([p[0] for s in _ns_solids for side in s.sides
                for p in (side.p1, side.p2, side.p3)] or [0])
test("`include ... as ns` namespaces the prefab and `ns.name` instantiates it",
     len(_ns_solids) == 1 and round(_ns_xmax) == 32,
     f"solids={len(_ns_solids)} xmax={_ns_xmax}")
test("namespacing renames the declaration, not just the reference",
     [pf.name for pf in _ns_ast.prefabs] == ['kit.doorway'],
     f"{_ns_ast.prefabs}")

_collide_src = ('include "lib/door.mapdsl"\n'
                'include "lib/twin.mapdsl"\n')
_collide_ast = parse(_collide_src, source_path=str(tmpdir / "map.vmdsl"))
test("two un-namespaced includes of the same prefab name collide",
     any(e.class_name == 'name_collision' for e in _collide_ast.errors),
     f"{[(e.class_name, e.message) for e in _collide_ast.errors]}")

_os.environ['MAPDSL_TEST_LIB'] = str(lib)
_env_src = 'include "${MAPDSL_TEST_LIB}/door.mapdsl"\ninstance "doorway" at (0 0 0)\n'
_env_ast = parse(_env_src, source_path=str(tmpdir / "map.vmdsl"))
test("${VAR} in an include path is expanded from the environment",
     len(_env_ast.prefabs) == 1
     and not [e for e in _env_ast.errors if e.severity != 'info'],
     f"prefabs={[p.name for p in _env_ast.prefabs]} "
     f"errors={[e.message for e in _env_ast.errors]}")

_os.environ.pop('MAPDSL_TEST_LIB', None)
_env_bad = parse(_env_src, source_path=str(tmpdir / "map.vmdsl"))
test("an unset ${VAR} is one clear include_env_missing error",
     [e.class_name for e in _env_bad.errors] == ['include_env_missing'],
     f"{[(e.class_name, e.message) for e in _env_bad.errors]}")

# A leading `/` resolves against the project root (the including file's dir).
_root_src = 'include "/lib/door.mapdsl"\ninstance "doorway" at (0 0 0)\n'
_root_ast = parse(_root_src, source_path=str(tmpdir / "map.vmdsl"))
test("`/path` includes resolve against the project root",
     len(_root_ast.prefabs) == 1
     and not [e for e in _root_ast.errors if e.severity != 'info'],
     f"prefabs={[p.name for p in _root_ast.prefabs]} "
     f"errors={[e.message for e in _root_ast.errors]}")

# An include path is relative to the INCLUDING file, including nested ones.
(lib / "nested.mapdsl").write_text('include "door.mapdsl"\n', encoding='utf-8')
_nested_ast = parse('include "lib/nested.mapdsl"\n',
                    source_path=str(tmpdir / "map.vmdsl"))
test("nested includes resolve relative to their own file",
     len(_nested_ast.prefabs) == 1
     and not [e for e in _nested_ast.errors if e.severity != 'info'],
     f"prefabs={[p.name for p in _nested_ast.prefabs]} "
     f"errors={[e.message for e in _nested_ast.errors]}")

import shutil as _shutil
_shutil.rmtree(tmpdir, ignore_errors=True)

print("\n=== Real-world decompiler quirks (found in reference VMFs) ===")

# Spec §4.13: `!activator` and friends are bare special targets in an output.
_special_src = '''
entity "counter" logic_case {
    output OnCase03 -> !activator SetFogController(main_fog) fire -1
    output OnStartTouch -> !self Kill()
}
'''
_special_ast = parse(_special_src)
_special_vmf = emit_vmf(_special_ast)
test("`!activator` / `!self` outputs lex and round-trip",
     not _special_ast.errors and '!activator' in _special_vmf
     and '!self' in _special_vmf,
     f"errors={[e.message for e in _special_ast.errors]}")

# Older decompilers separate the five VMF output fields with 0x1B instead of
# commas; the reverse converter must translate them or it emits a .vmdsl no
# MapDSL build can read.
from mapdsl.reverse.converter import MapDSLEmitter as _MapDSLEmitter
_fmt = _MapDSLEmitter.__dict__['_fmt_output']
_esc = _fmt(None, 'OnCase03', 'storm_relay\x1bTrigger\x1b\x1b0\x1b-1')
_comma = _fmt(None, 'OnCase03', 'storm_relay,Trigger,,0,-1')
test("0x1B-separated outputs convert like comma-separated ones",
     _esc == _comma == 'OnCase03 -> storm_relay Trigger fire -1',
     f"esc={_esc!r} comma={_comma!r}")

test("stray control bytes outside strings are skipped, not fatal",
     not [e for e in parse('brush "b" { box((0 0 0) (8 8 8)) }\x0b').errors
          if e.severity == 'error'],
     "vertical-tab byte rejected")

print("\n=== Phase 5: displacement on slanted faces / verbatim grids ===")

# A 2:1 terrain slope's normal is (0.24 0.97 0), which no axis alias can name.
# `face = normal(...)` selects it by direction; the grid is then laid out in the
# face's own frame instead of being projected onto a world axis.
_slant_src = '''
mapversion = "1"
grid = "1"
displacement "slope" {
    base = prism([(0 0) (128 0) (128 64) (0 96)] 32 "z")
    face = normal(0.242536 0.970143 0)
    power = 2
}
'''
_slant_ast = parse(_slant_src)
test("`face = normal(...)` parses without errors",
     not _slant_ast.errors,
     f"errors={[e.message for e in _slant_ast.errors]}")

_slant_vmf = emit_vmf(_slant_ast)
_slant_start = None
for _line in _slant_vmf.splitlines():
    if '"startposition"' in _line:
        _slant_start = _line.split('"')[3]
        break
# The slope's own corner: the +Z axis projection used to put the grid origin
# at a point that is not on the face at all.
_nums = [float(v) for v in (_slant_start or '""').strip('[]').split()[:3]]
test("slanted displacement grid starts at a real face corner",
     len(_nums) == 3 and abs(_nums[0]) < 1 and
     abs(_nums[1] - 96) < 1 and abs(_nums[2]) < 1,
     f"startposition={_slant_start!r}")
test("slanted face keeps its real normal (not axis-snapped to +Y)",
     '0.242536 0.970143' in _slant_vmf, "normal was snapped")

# Reverse conversion must write the grids back, not strip them to comments: a
# displacement that keeps only its base geometry silently flattens the map.
from mapdsl.reverse.roundtrip_check import disp_totals as _disp_totals
try:
    from mapdsl.reverse.converter import convert_vmf_text as _convert
except Exception:                                    # pragma: no cover
    _convert = None
if _convert is not None:
    _rt_dsl = _convert(_slant_vmf)
    test("reverse converter names a slanted face by direction",
         'face = normal(' in _rt_dsl, _rt_dsl[:400])
    test("reverse converter writes displacement grids (not comments)",
         'distances {' in _rt_dsl and '//   row0' not in _rt_dsl)
    _rt_vmf = emit_vmf(parse(_rt_dsl))
    _before = _disp_totals(_slant_vmf, is_path=False)
    _after = _disp_totals(_rt_vmf, is_path=False)
    test("displacement survives VMF -> DSL -> VMF",
         _before == _after and _before['surfaces'] == 1,
         f"before={_before} after={_after}")

    # A pure shear used to come back from the polar decomposition as a rotation
    # near -180 degrees plus a residual shear: the same shape, but not the one
    # the user wrote and not something anyone can edit.
    _shear_vmf = emit_vmf(parse(
        'mapversion = "1"\ngrid = "1"\n'
        'brush "b" { box((-128 -128 0) (128 128 128) shear=(0.5 0 0)) }\n'))
    _shear_dsl = _convert(_shear_vmf)
    test("pure shear re-emits as shear, without a -180 degree rotation",
         'shear=(' in _shear_dsl and 'angle=(' not in _shear_dsl,
         [ln for ln in _shear_dsl.splitlines() if 'box((' in ln][:1])

print("\n=== Entity helpers (found by --debug-visgroups map runs) ===")

# A brush-entity solid can itself be a chamfered box; the reverse converter
# emits a temp brush plus `chamfer(ref(...))` inside the entity.  The parser
# used to accept only `brush`/`output`/keyvalues there, so the call was a
# syntax error and (on de_inferno) recovery then re-parsed the temp brushes as
# top-level solids, colliding on the name `chamfer_src`.
_ent_src = '''
mapversion = "1"
grid = "1"
entity func_areaportal {
    brush "chamfer_src" {
        box((112 1344 96) (128 1536 288))
        mat = "tools/toolsareaportal"
    }
    chamfer(ref("chamfer_src"), (117.333 1472 256), (0 0.242536 0.970143), "negative")
}
'''
_ent_ast = parse(_ent_src)
test("chamfer() inside an entity parses without errors",
     not _ent_ast.errors,
     f"errors={[e.message for e in _ent_ast.errors]}")
_ent = _ent_ast.entities[0] if _ent_ast.entities else None
test("entity helper consumes its ref source brush",
     _ent is not None and len(_ent.brushes) == 1,
     f"brushes={[-1 if _ent is None else len(_ent.brushes)]}")
_ent_vmf = emit_vmf(_ent_ast)
_ent_solids = len(re.findall(r'^\s*solid\s*$', _ent_vmf, re.M))
test("chamfered brush-entity solid is emitted exactly once",
     _ent_solids == 1, f"solids={_ent_solids}")

print("\n=== Hollow must be a closed shell (de_inferno_d false positive) ===")

# de_inferno_d has a skybox room built as four walls that stop under their own
# ceiling, with nothing below them.  The room is 2032 HU tall with 16 HU walls,
# so the old "5-box shell, one face open" case accepted it (the 16 HU shortfall
# sits inside the 1% span tolerance) and hollow() emitted the missing floor:
# 5632 x 6272 x 16 HU of brand-new solid, +10% world volume.  Same geometry at
# test scale below: 8 HU walls in a 1000 HU room.  The room must now fall
# through to a decomposition that invents nothing, while a closed 6-box shell
# must still be recognised.
def _shell_dsl(with_floor, walls_full_height=False):
    top = 1000 if walls_full_height else 992
    boxes = [
        ('ceiling', (0, 0, 992), (256, 256, 1000)),
        ('wall_n', (0, 248, 0), (256, 256, top)),
        ('wall_s', (0, 0, 0), (256, 8, top)),
        ('wall_e', (248, 0, 0), (256, 256, top)),
        ('wall_w', (0, 0, 0), (8, 256, top)),
    ]
    if with_floor:
        boxes.append(('floor', (0, 0, 0), (256, 256, 8)))
    out = ['mapversion = "1"', 'grid = "1"']
    for name, lo, hi in boxes:
        # A clip material keeps subtract() out of this test: it is about the
        # shell recogniser, not about which helper wins.
        out.append(f'brush "{name}" {{ box(({lo[0]} {lo[1]} {lo[2]}) '
                   f'({hi[0]} {hi[1]} {hi[2]})) '
                   f'mat = "tools/toolsplayerclip" }}')
    return "\n".join(out) + "\n"

_open_dsl = _convert(emit_vmf(parse(_shell_dsl(False))))
test("5-box open shell is not turned into hollow()",
     'hollow(' not in _open_dsl,
     [ln for ln in _open_dsl.splitlines() if 'hollow(' in ln][:1])

# The room floor is empty air in the source, so no emitted brush may span its
# footprint.  hollow's floor brush did: (0 0 0)-(256 256 8).
import mapdsl.reverse.roundtrip_check as _rt
_open_solids = _rt.collect_solids(emit_vmf(parse(_open_dsl)), is_path=False)
_slab = (8, 8, 0, 248, 248, 8)
_invented = [s for s in _open_solids
             if all(s[0][i] <= _slab[i] + 0.5 and s[1][i] >= _slab[i + 3] - 0.5
                    for i in range(3))]
test("no brush is invented in the empty floor region",
     not _invented, f"invented={[s[:2] for s in _invented][:2]}")

# A genuine hollow() written in MapDSL has walls that span the full height
# (they overlap the floor and ceiling slabs), so its own output must still be
# recognised as hollow().
_closed_dsl = _convert(emit_vmf(parse(_shell_dsl(True, walls_full_height=True))))
test("closed 6-box shell is still recognised as hollow()",
     'hollow(' in _closed_dsl,
     [ln for ln in _closed_dsl.splitlines() if 'hollow(' in ln][:1])

print("\n=== Phase 5.2: prism wall gate (box with 2+ corner chamfers) ===")

# The old prism recognizer required ≥3 non-axis walls (a Phase C
# false-positive guard), while recognize_chamfer accepts exactly one.  A box
# with 2+ chamfered corners — a hexagon-profile prism, extremely common on
# decompiled maps (see ROADMAP "Phase 5.2") — was claimed by NEITHER and fell
# to raw.  The gate is now ≥2 non-axis walls; a 1-cut bevel is still
# chamfer's job and must not be stolen.
if _convert is not None:
    # A square base with two opposite corners cut by 45°: 4 axis walls + 2
    # 45° walls = exactly the dead-zone profile.  On the old gate this
    # round-tripped to raw side data instead of prism().
    _p2_dsl = ('mapversion = "1"\ngrid = "1"\n'
               'brush "chamfered_pillar" {\n'
               '    prism([(0 0) (256 0) (256 96) (224 128) (32 128) (0 96)] '
               '128 "z" "dev/dev_measuregeneric01")\n}\n')
    _p2_vmf = emit_vmf(parse(_p2_dsl))
    _p2_back = _convert(_p2_vmf)
    test("box with two 45° corner chamfers round-trips as prism()",
         'prism([' in _p2_back,
         [ln.strip() for ln in _p2_back.splitlines() if 'brush' in ln][:1])
    # And it must be the prism the user wrote: same profile points.
    _p2_line = " ".join(ln.strip() for ln in _p2_back.splitlines() if 'prism([' in ln)
    test("prism profile points survive the round-trip"
         " (0 96) (32 128) both present",
         '(0 96)' in _p2_line and '(32 128)' in _p2_line,
         _p2_line[:200])

    # A box with exactly ONE 45° chamfer must not be claimed by the
    # relaxed prism gate — that shape belongs to recognize_chamfer.
    # (Pre-existing quirk, unrelated to this change: chamfer DOES claim
    # such solids but recovers the wrong edge spec ("north+bottom 16"
    # instead of "top+north 32"), so the validation guard rejects it and
    # it falls back to raw.  Recorded as a Phase 5.3 candidate in
    # ROADMAP.md.  This check guards the actual regression risk of the
    # gate relaxation: prism stealing 1-cut bevels.)
    _bevel_vmf = emit_vmf(parse(
        'mapversion = "1"\ngrid = "1"\n'
        'brush "bevel_wall" {\n'
        '    chamfer((0 0 0) (256 256 128), "top+north", 32)\n'
        '    mat = "dev/dev_measurewall01a"\n}\n'))
    _bevel_back = _convert(_bevel_vmf)
    test("single 45° chamfer is not stolen by the relaxed prism gate",
         'prism([' not in _bevel_back,
         [ln.strip() for ln in _bevel_back.splitlines()
          if 'brush' in ln or 'prism(' in ln][:1])

print("\n=== Phase 5.2b: tool-material prisms recover (material gate off) ===")

# Phase 1 rejected invisible collision volumes (playerclip/skip/trigger/...)
# on _dominant_material alone. Phase 5.2b drops that gate: the solids the
# user reviews in Hammer as big red clip/nodraw volumes are genuine prisms
# and the re-compile validation guard already proves every claim round-trips
# within tolerance, so material alone is no reason to stay raw.
if _convert is not None:
    _clip_dsl = ('mapversion = "1"\ngrid = "1"\n'
                 'brush "clip_beam" {\n'
                 '    prism([(1120 -416) (1456 -416) (1424 -224) '
                 '(1136 -224) (1120 -320)] 1776 "x" '
                 '"tools/toolsplayerclip")\n}\n')
    _clip_vmf = emit_vmf(parse(_clip_dsl))
    _clip_back = _convert(_clip_vmf)
    test("playerclip pentagon-profile beam round-trips as prism()",
         'prism([' in _clip_back,
         [ln.strip() for ln in _clip_back.splitlines() if 'prism(' in ln][:1])
    _clip_line = " ".join(ln.strip() for ln in _clip_back.splitlines()
                          if 'prism([' in ln)
    test("prism keeps tools/toolsplayerclip through the round-trip",
         'toolsplayerclip' in _clip_line,
         _clip_line[:120])

print("\n=== Phase 5.3: parallelogram slabs, shallow shear, near-90 boxes ===")

# The 5.3 recognition work had no fixtures: the shapes below are the three
# classes it was written for, all taken from real TF2/CS maps.
if _convert is not None:
    # A rhombic (parallelogram-profile) beam: a unit box sheared along the cap
    # plane.  Eight HU thick, so the 5.3 prism height floor of 1.0 HU (was 16)
    # is what lets it be a prism at all.  Real case: byre 903.
    _rhombic_vmf = emit_vmf(parse(
        'mapversion = "1"\ngrid = "1"\n'
        'brush "rhombic" {\n'
        '    prism([(12 112) (76 48) (76 72) (36 112)] 8 "x" '
        '"wood/wood_beam03" origin=(-1492 0 0))\n}\n'))
    _rhombic_back = _convert(_rhombic_vmf)
    _rhombic_line = " ".join(ln.strip() for ln in _rhombic_back.splitlines()
                             if 'prism([' in ln)
    test("8-HU rhombic beam round-trips as prism()",
         'prism([' in _rhombic_line and ' 8 "x"' in _rhombic_line,
         _rhombic_line[:160] or _rhombic_back[:200])
    test("rhombic beam keeps its four profile corners",
         '(12 112)' in _rhombic_line and '(76 48)' in _rhombic_line
         and '(36 112)' in _rhombic_line,
         _rhombic_line[:160])

    # The same shape along a different axis: an 8-HU slab.  Its profile is a
    # RECTANGLE, which the 5.3 rectangle test hands to box() rather than to
    # prism() — the prism recognizer must not claim a solid a box describes
    # exactly (that claim re-emits with different plane winding and the guard
    # rejects it, losing the solid to raw).
    _slab_vmf = emit_vmf(parse(
        'mapversion = "1"\ngrid = "1"\n'
        'brush "slab8" { prism([(0 0) (256 0) (256 64) (0 64)] 8 "y") }\n'))
    _slab_back = _convert(_slab_vmf)
    test("rectangular 8-HU slab re-emits as box(), not prism()",
         'box((' in _slab_back and 'prism([' not in _slab_back,
         [ln.strip() for ln in _slab_back.splitlines() if 'box((' in ln][:1])

    # A shallow shear: 0.009 across a 256-HU wall is a real 2.3-HU tilt
    # (dust2 1135).  The emitter used to treat anything below 0.01 as no shear
    # at all, so the box came out axis-aligned and the guard rejected it.
    _shallow_vmf = emit_vmf(parse(
        'mapversion = "1"\ngrid = "1"\n'
        'brush "shallow" {\n'
        '    box((0 0 0) (512 512 256) "dev/dev_measurewall01a" '
        'shear=(0 0 0 0 0.009 0))\n}\n'))
    _shallow_back = _convert(_shallow_vmf)
    _shallow_line = " ".join(ln.strip() for ln in _shallow_back.splitlines()
                             if 'box((' in ln)
    test("0.009 shallow shear survives the round-trip",
         'shear=(0 0 0 0 0.009 0)' in _shallow_line,
         _shallow_line[:160] or _shallow_back[:200])

print("\n=== Phase 5.4: frustum() (tapered box) ===")

# A frustum has six faces, so every older recognizer saw a candidate: box
# rejects it (four sloped walls), prism rejects it (caps not congruent), and
# the antiparallel-pair pairing that identifies a sheared box rejects it too
# (a frustum's opposite walls slope the SAME way, so their normals are mirror
# images, not opposites).  Real case: byre 222, a 24x24 -> 16x16 clip volume.
if _convert is not None:
    _frustum_dsl = ('mapversion = "1"\ngrid = "1"\n'
                    'brush "taper" {\n'
                    '    frustum((-24 -24 -128) (24 24 0), 0.66667, "z", '
                    '"tools/toolsplayerclip")\n}\n')
    _frustum_vmf = emit_vmf(parse(_frustum_dsl))
    _frustum_back = _convert(_frustum_vmf)
    _frustum_line = " ".join(ln.strip() for ln in _frustum_back.splitlines()
                             if 'frustum(' in ln)
    test("tapered box round-trips as frustum()",
         'frustum(' in _frustum_line, _frustum_back[:300])
    test("frustum keeps its bounds and top_scale",
         '(-24 -24 -128)' in _frustum_line and '(24 24 0)' in _frustum_line
         and '0.66667' in _frustum_line,
         _frustum_line[:200])

    # The compiler must reproduce the shape, not just the syntax.  A 48x48
    # base, a 32x32 top and a 128 HU height enclose 207,530 HU^3; treating the
    # taper as an untapered box would give 294,912 HU^3.
    _frustum_solids = _rt.collect_solids(emit_vmf(parse(_frustum_back)),
                                         is_path=False)
    _vol = _frustum_solids[0][3] if _frustum_solids else 0.0
    test("frustum compiles to the tapered volume (2/3-size top cap)",
         abs(_vol - 207530) < 0.02 * 207530,
         f"volume={_vol:.0f} (untapered box would be 294,912)")

print("\n=== Phase 5.5: small profiles, walls misread as sheared caps ===")

# The prism profile floors were 256 HU^2 / 16 HU, tuned before the re-compile
# guard existed.  Measured over the 5.4 residue, the guard accepts 69/83
# claims at 64/4 on dust2 and 27/28 on byre, where the old floors accepted
# none: real ramps and clip slivers are 4-8 HU on their shortest edge.
if _convert is not None:
    # A 3-walled ramp: two sloped walls, so it is not the 1-cut chamfer family
    # (which the prism recognizer deliberately leaves alone).
    _small_vmf = emit_vmf(parse(
        'mapversion = "1"\ngrid = "1"\n'
        'brush "smallramp" { prism([(0 0) (16 0) (8 10)] 128 "z") }\n'))
    _small_back = _convert(_small_vmf)
    _small_line = " ".join(ln.strip() for ln in _small_back.splitlines()
                           if 'prism([' in ln)
    test("80 HU^2 tent-profile ramp round-trips as prism()",
         'prism([' in _small_line and ' 128 "z"' in _small_line,
         _small_line[:160] or _small_back[:200])

    # dust2 589's shape: a trapezoid profile extruded along y, with a 6-HU
    # short edge.  Its two sloped walls are nearly antiparallel (dot -0.985),
    # so the sheared-prism recognizer used to take them for a tilted cap pair,
    # recover a 3-point profile in the wrong frame, and get rejected by the
    # guard — the solid then fell to raw.
    _trap_vmf = emit_vmf(parse(
        'mapversion = "1"\ngrid = "1"\n'
        'brush "trapezoid" { prism([(0 0) (64 0) (58 6) (6 6)] 96 "y") }\n'))
    _trap_back = _convert(_trap_vmf)
    _trap_line = " ".join(ln.strip() for ln in _trap_back.splitlines()
                          if 'prism([' in ln)
    test("trapezoid prism along y is not read as a sheared prism",
         'prism([' in _trap_line and '"y"' in _trap_line
         and 'shear=' not in _trap_back,
         _trap_line[:200] or _trap_back[:240])

print("\n=== Phase 5.6: rotated profiles, long thin profiles ===")


def _nudge_plane_points(vmf_text, delta=0.08):
    """Slide each side's first and third plane point along the face.

    The planes are untouched (both points stay in the face's plane), but the
    points are no longer corners — which is what a decompiled brush's slightly
    rounded plane points look like.  `delta` is 0.08 HU: past the recognizer's
    1/16 HU dedupe grid, but far below the harness's 1-HU AABB rounding.
    """
    pat = re.compile(
        r'\(\s*([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)\s*\)\s*'
        r'\(\s*([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)\s*\)\s*'
        r'\(\s*([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)\s*\)')

    def repl(m):
        vals = [float(g) for g in m.groups()]
        p1, p2, p3 = vals[0:3], vals[3:6], vals[6:9]
        edge = [p2[k] - p1[k] for k in range(3)]
        length = sum(c * c for c in edge) ** 0.5 or 1.0
        u = [c / length * delta for c in edge]
        out = [tuple(p1[k] + u[k] for k in range(3)),
               tuple(p2), tuple(p3[k] - u[k] for k in range(3))]
        return ' '.join('(%.4f %.4f %.4f)' % p for p in out)

    return pat.sub(repl, vmf_text)


if _convert is not None:
    # The profile's vertices are where adjacent wall planes meet, so it is
    # recovered from the half-spaces.  The old route (project the wall points,
    # take the hull) only worked when those points happened to be corners: on a
    # ROTATED profile they sit mid-edge, the hull came out smaller than the
    # solid, and the "every projected point is a hull corner" test refused
    # geometry prism() reproduces exactly (byre 1093/1695).
    # A pentagon profile, not a rotated rectangle: a rotated rectangle is a
    # `box(..., angle=...)` and never reaches the prism path.
    _rot_dsl = ('mapversion = "1"\ngrid = "1"\n'
                'brush "rot" { prism([(0 0) (48 16) (40 60) (14 62) (-16 48)]'
                ' 64 "x") }\n')
    _rot_mid = _nudge_plane_points(emit_vmf(parse(_rot_dsl)))
    _rot_back = _convert(_rot_mid)
    _rot_line = " ".join(ln.strip() for ln in _rot_back.splitlines()
                         if 'prism([' in ln)
    test("rotated-profile prism with rounded plane points round-trips as prism()",
         'prism([' in _rot_line and '"x"' in _rot_line,
         _rot_line[:200] or _rot_back[:240])
    _rot_src = _rt.collect_solids(_rot_mid, is_path=False)
    _rot_dst = _rt.collect_solids(emit_vmf(parse(_rot_back)), is_path=False)
    test("rotated-profile prism keeps its bounds and volume",
         len(_rot_src) == 1 and len(_rot_dst) == 1
         and all(abs(a - b) <= 0.5
                 for a, b in zip(_rot_src[0][0], _rot_dst[0][0]))
         and all(abs(a - b) <= 0.5
                 for a, b in zip(_rot_src[0][1], _rot_dst[0][1])),
         f"{_rot_src[:1]} vs {_rot_dst[:1]}")

    # The aspect cap (8) outlived the size floors it was tuned with and refused
    # every long thin prism — a 600x24 wall profile is aspect 21.  The 3-HU
    # short edge is below the old 4-HU floor and above the 2-HU one.
    _thin_dsl = ('mapversion = "1"\ngrid = "1"\n'
                 'brush "thin" { prism([(0 0) (600 0) (580 24) (20 24)] 128 "z") }\n')
    _thin_back = _convert(emit_vmf(parse(_thin_dsl)))
    _thin_line = " ".join(ln.strip() for ln in _thin_back.splitlines()
                          if 'prism([' in ln)
    test("aspect-21 wall profile is not refused by the prism gate",
         'prism([' in _thin_line and '"z"' in _thin_line,
         _thin_line[:200] or _thin_back[:240])

    _edge_dsl = ('mapversion = "1"\ngrid = "1"\n'
                 'brush "edge" { prism([(0 0) (300 0) (290 3) (5 3)] 128 "z") }\n')
    _edge_back = _convert(emit_vmf(parse(_edge_dsl)))
    _edge_line = " ".join(ln.strip() for ln in _edge_back.splitlines()
                          if 'prism([' in ln)
    test("3-HU profile edge round-trips as prism()",
         'prism([' in _edge_line and '"z"' in _edge_line,
         _edge_line[:200] or _edge_back[:240])

print("\n=== Authoring fixes: revolve() from text, .mdl in the asset DB ===")

# revolve() ran `range(segments)` on the parser's float argument, so no .vmdsl
# could call it at all ('float' object cannot be interpreted as an integer).
# arch() already cast; revolve() did not.
_rev_dsl = ('mapversion = "1"\ngrid = "1"\n'
            'revolve([(0 0 0) (64 0 0) (64 0 32) (0 0 32)], "z", 8, 360,'
            ' "stone/stonewall051a")\n')
_rev_solids = _rt.collect_solids(emit_vmf(parse(_rev_dsl)), is_path=False)
test("revolve() compiles from a .vmdsl (segments arrive as a float)",
     len(_rev_solids) == 8, f"{len(_rev_solids)} solids")

# The profile loop was never closed: the edge from the last profile point back
# to the first was not emitted as a side, so a ring profile's plane set stayed
# open inwards and the solid reached the axis.  An annulus therefore came out
# as a solid disc (a stack of them read as one blob in previews).
from mapdsl.midend.brush_helpers import revolve
from mapdsl.midend.reachability import _point_in_brush

_ring = revolve([Coord(288, 0, -64), Coord(352, 0, -64),
                 Coord(352, 0, 16), Coord(288, 0, 16)], "z", 32, 360)
_axis_hits = sum(1 for b in _ring if _point_in_brush(5, 0, -16, b))
# (318.5 31.2) is inside sector 0, not on its boundary at angle 0
def _in_ring(b):
    return _point_in_brush(318.5, 31.2, -16, b)

_material_hits = sum(1 for b in _ring if _in_ring(b))
test("revolve() closes its ring profile (no solid across the axis)",
     len(_ring) == 32 and _axis_hits == 0 and _material_hits == 1,
     f"{len(_ring)} brushes, {_axis_hits} span the axis, "
     f"{_material_hits} cover the ring wall")

# The asset DB stores model paths without the extension, the way the game's
# manifest does, while maps spell them with .mdl — and validate_material
# already accepted .vmt.  Every real prop was therefore reported missing.
import json as _json
import os
import tempfile as _tempfile
from mapdsl.backend.asset_validator import AssetValidator

_db_path = os.path.join(_tempfile.gettempdir(), "mapdsl_asset_db_test.json")
with open(_db_path, "w", encoding="utf-8") as _f:
    _json.dump({"materials": [],
                "models": ["models/props_c17/oildrum001"],
                "sounds": []}, _f)
_av = AssetValidator(_db_path)
_found, _ = _av.validate_model("models/props_c17/oildrum001.mdl")
_missing, _sug = _av.validate_model("models/props_c17/oildrumbogus.mdl")
test("asset validator accepts a .mdl path stored without the extension",
     _found, "models/props_c17/oildrum001.mdl")
test("asset validator still rejects an unknown model", not _missing, str(_sug))
os.remove(_db_path)

print("\n=== Practical compile fixes: duplicate planes, detail helpers, light names ===")

# A VMF side is a plane.  revolve() builds each flat quad/cap from two
# triangles, so a ring segment used to carry 12 sides for 6 real faces and
# VBSP printed 'duplicate plane' for every second triangle.  The emitter now
# merges them; the helper-level test pins the expected 12 -> 6 shape.
from mapdsl.midend.brush_helpers import collapse_duplicate_planes, _side_plane_key

_ring_raw = revolve([Coord(288, 0, -64), Coord(352, 0, -64),
                     Coord(352, 0, 16), Coord(288, 0, 16)], "z", 8, 360)
_ring_sides, _ring_conflicts = collapse_duplicate_planes(_ring_raw[0].sides)
test("ring segment collapses 12 sides to its 6 real planes",
     len(_ring_raw[0].sides) == 12 and len(_ring_sides) == 6
     and not _ring_conflicts,
     f"{len(_ring_raw[0].sides)} -> {len(_ring_sides)} sides, "
     f"{len(_ring_conflicts)} conflicts")

# ConvexHull triangulates caps without a stable winding; both triangles of a
# face must still collapse.  The crown plug was 28 sides / 10 planes and VBSP
# warned about 8 duplicate planes.
_plug = parse('mapversion = "1"\n'
              'brush "plug" { polyhedron([(-64 -64 0) (64 -64 0) (64 64 0) '
              '(-64 64 0) (-148 -148 96) (148 -148 96) (148 148 96) '
              '(-148 148 96)]) }\n')
_plug_sides, _ = collapse_duplicate_planes(_plug.brushes[0].sides)
_plug_keys = [_side_plane_key(s) for s in _plug_sides]
test("polyhedron cap triangles collapse to one side per plane",
     len(_plug_sides) < len(_plug.brushes[0].sides)
     and len(_plug_keys) == len(set(_plug_keys)),
     f"{len(_plug.brushes[0].sides)} -> {len(_plug_sides)} sides, "
     f"{len(set(_plug_keys))} unique")

_dup_vmf = ('\tsolid\n\t{\n'
            '\t\tside\n\t\t{\n\t\t\t"plane" "(0 0 0) (0 1 0) (1 0 0)"\n\t\t}\n'
            '\t\tside\n\t\t{\n\t\t\t"plane" "(0 0 0) (0 1 0) (1 0 0)"\n\t\t}\n'
            '\t}\n')
_dup_errors = VMFEmitter()._validate_brush_planes(_dup_vmf)
test("duplicate-plane validation rejects a repeated side",
     len(_dup_errors) == 1 and _dup_errors[0].severity == 'error',
     f"{len(_dup_errors)} errors")

# Grid snapping must never move a finished plane.  An 8-HU floor on grid=64
# used to have every Z pulled to 0 or 64, collapsing the brush to zero
# thickness and tripping the duplicate-plane check.  The grid stays an
# authoring hint; emit-time snapping only removes sub-thousandth noise.
import re as _re
_thin_ast = parse('mapversion = "1"\ngrid = 64\n'
                  'brush "floor" { box((-256 -256 0), (256 256 8)) }\n')
_thin_vmf = emit_vmf(_thin_ast)
_thin_z = {float(z) for line in _thin_vmf.splitlines() if '"plane"' in line
           for z in _re.findall(r'-?\d+(?:\.\d+)?(?=\))', line)}
test("grid snapping keeps an 8-HU brush 8 HU thick on grid 64",
     {0.0, 8.0} <= _thin_z
     and not any(e.class_name in ('duplicate_plane', 'degenerate_face')
                 for e in _thin_ast.errors),
     f"z values {sorted(_thin_z)}, errors "
     f"{[e.class_name for e in _thin_ast.errors]}")

# Multi-brush helpers needed a way to become func_detail; without one, every
# revolve ring/stairs/arch stayed a world brush and carved visleaves.
_detail_src = ('mapversion = "1"\ngrid = 1\n'
               'revolve([(0 0 0) (64 0 0) (64 0 32) (0 0 32)], "z", 8, 360) '
               '{ func = detail }\n')
_detail_ast = parse(_detail_src)
_detail_vmf = emit_vmf(_detail_ast)
test("revolve(...) { func = detail } wraps all segments in func_detail",
     '"classname" "func_detail"' in _detail_vmf
     and _solid_count(_detail_vmf) == 8,
     f"{_solid_count(_detail_vmf)} solids")

_bad_attr = parse('mapversion = "1"\nstairs(64, 64, 4, "n") { nope = 1 }\n')
test("unknown helper attribute is reported",
     any(e.class_name == 'unknown_helper_attribute' for e in _bad_attr.errors),
     str([e.class_name for e in _bad_attr.errors]))

# Naming a light creates a switchable lightmap style; a face holds only four.
_lit_unnamed = parse('mapversion = "1"\n'
                     'light at (0 0 64) color #FFFFFF brightness 200\n')
_lit_unnamed_vmf = emit_vmf(_lit_unnamed)
test("unnamed light emits no targetname and no style warning",
     '"targetname"' not in _lit_unnamed_vmf
     and not any(e.class_name == 'named_static_light' for e in _lit_unnamed.errors),
     str([e.class_name for e in _lit_unnamed.errors]))

_lit_named = parse('mapversion = "1"\n'
                   'light "never_switched" at (0 0 64) color #FFFFFF brightness 200\n')
emit_vmf(_lit_named)
test("named static light without a targeting output is warned about",
     any(e.class_name == 'named_static_light' for e in _lit_named.errors),
     str([e.class_name for e in _lit_named.errors]))

# A 3216 HU displacement face at lightmap scale 16 is 201 texels; VBSP aborts
# above 129.  The declaration can now raise the texel size.
_big_disp = parse('mapversion = "1"\n'
                  'displacement "ground" {\n'
                  '    base = box((-1608 -1608 -64) (1608 1608 0))\n'
                  '    face = top\n    power = 3\n    lightmapscale = 32\n'
                  '    mat = "nature/blendrockgrass004a"\n}\n')
_big_disp_vmf = emit_vmf(_big_disp)
test("displacement lightmapscale reaches the emitted face",
     '"lightmapscale" "32"' in _big_disp_vmf,
     "lightmapscale 32 not emitted")

# arch() is centred on z=0, so a horizontal ring (coping, cornice) needs a
# vertical placement.  origin= shifts the whole ring without touching its
# radius or sector angles.
_arch = arch(128, 16, 24, 8, 0, 360, "test/test", origin=Coord(0, 0, 320))
_arch_z = [p.z for b in _arch for s in b.sides for p in (s.plane.p1, s.plane.p2, s.plane.p3)]
test("arch origin raises the whole ring",
     min(_arch_z) == 308 and max(_arch_z) == 332 and len(_arch) == 8,
     f"z {min(_arch_z)}..{max(_arch_z)}, {len(_arch)} segments")

print(f"\n\n=== SUMMARY: {passed} passed, {failed} failed ===")
sys.exit(0 if failed == 0 else 1)
