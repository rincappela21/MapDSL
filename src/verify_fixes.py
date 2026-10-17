#!/usr/bin/env python3
"""Verify all Phase 1 + Phase 2 fixes work as expected.

Each test exercises one specific fix from the audit.
"""
import sys
from pathlib import Path

# Make sure this script's own directory (src/) is importable on any platform.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from console_compat import enable_utf8_console

enable_utf8_console()

from parser import parse
from emitter import VMFEmitter, emit_vmf
from face_ref import normal_to_angles
from brush_helpers import cylinder
from ast_nodes import Coord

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
        [sys.executable, str(Path(__file__).resolve().parent / 'mapdsl.py'),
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
from ast_nodes import Side, Plane, Brush, Displacement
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
import vmf_to_mapdsl as _v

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
        [sys.executable, str(Path(__file__).resolve().parent / 'vmf_to_mapdsl.py'), '--help'],
        capture_output=True, text=True, encoding='utf-8', errors='replace',
        timeout=60, cwd=str(_REPO_ROOT),
    )
    test("--no-validate is exposed on the CLI", '--no-validate' in _help.stdout,
         "flag missing from --help")
except subprocess.TimeoutExpired:
    test("--no-validate is exposed on the CLI", False, "--help timed out")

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
from preview.vmf_mesh import parse_vmf as _parse_vmf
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

print(f"\n\n=== SUMMARY: {passed} passed, {failed} failed ===")
sys.exit(0 if failed == 0 else 1)
