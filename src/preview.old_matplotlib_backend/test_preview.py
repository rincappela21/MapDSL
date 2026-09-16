"""Unit tests for the preview subsystem.

Run with:
    python3 test_preview.py
"""
import sys
import tempfile
from pathlib import Path

# Make sure we can find the preview module.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import numpy as np
import trimesh

from preview.vmf_mesh import (
    BrushGeometryError,
    Camera,
    parse_cameras,
    parse_vmf,
    solid_to_mesh,
    Solid,
    Side,
)
from preview.lights import (
    parse_lights,
    find_lights_inside_brushes,
    sun_direction,
    sun_to_matplotlib_azalt,
)
from preview.render import (
    _elev_azim_from_camera,
    render_preview,
    render_vmf_to_png,
)


EXAMPLES = HERE.parent / "examples"


def _ok(msg: str) -> None:
    print(f"  ✓ {msg}")


def _fail(msg: str) -> None:
    print(f"  ✗ {msg}")


# ---------------------------------------------------------------------------
# Test 1: simple_room.vmf parses into 6 watertight brushes with expected volumes
# ---------------------------------------------------------------------------

def test_simple_room_meshes():
    print("\n[Test 1] simple_room.vmf → 6 watertight brushes with correct volumes")
    solids = parse_vmf(str(EXAMPLES / "simple_room.vmf"))
    assert len(solids) == 6, f"expected 6 solids, got {len(solids)}"
    _ok(f"parsed {len(solids)} solids")

    meshes = [solid_to_mesh(s) for s in solids]
    for i, m in enumerate(meshes):
        assert m.is_watertight, f"solid {i} not watertight"
        assert m.volume > 0, f"solid {i} has non-positive volume"
        assert len(m.vertices) == 8, f"solid {i} should have 8 verts, got {len(m.vertices)}"
        assert len(m.faces) == 12, f"solid {i} should have 12 tris, got {len(m.faces)}"
    _ok("all 6 brushes watertight with 8 verts / 12 tris each")

    # Volumes: floor + ceiling = 512*512*8 = 2,097,152
    #          walls = 512*8*200 = 819,200
    floor_vol = meshes[0].volume
    wall_vol = meshes[2].volume
    assert abs(floor_vol - 2_097_152) < 1.0, f"floor vol {floor_vol} != 2097152"
    assert abs(wall_vol - 819_200) < 1.0, f"wall vol {wall_vol} != 819200"
    _ok(f"floor volume = {floor_vol:.0f} (expected 2097152)")
    _ok(f"wall volume   = {wall_vol:.0f} (expected 819200)")


# ---------------------------------------------------------------------------
# Test 2: light_test.vmf stuck-light detection
# ---------------------------------------------------------------------------

def test_stuck_light_detection():
    print("\n[Test 2] light_test.vmf → 1 stuck light detected")
    solids = parse_vmf(str(EXAMPLES / "light_test.vmf"))
    meshes = [solid_to_mesh(s) for s in solids]
    lights = parse_lights(str(EXAMPLES / "light_test.vmf"))

    assert len(lights) == 2, f"expected 2 lights, got {len(lights)}"
    _ok(f"parsed {len(lights)} lights")

    stuck = find_lights_inside_brushes(lights, meshes)
    assert len(stuck) == 1, f"expected 1 stuck light, got {len(stuck)}"
    _ok(f"detected {len(stuck)} stuck light")

    s = stuck[0]
    assert s.light.targetname == "stuck_light"
    assert s.light.classname == "light"
    _ok(f"stuck light: {s.light.targetname} ({s.light.classname}) "
        f"at {s.light.origin.tolist()} inside mesh #{s.mesh_idx}")

    # The light_environment should NOT be flagged (excluded by default).
    assert all(not sl.light.is_environment for sl in stuck)
    _ok("light_environment correctly excluded from stuck check")


# ---------------------------------------------------------------------------
# Test 3: light_environment sun direction math
# ---------------------------------------------------------------------------

def test_sun_direction_math():
    print("\n[Test 3] light_environment sun direction conversion")
    # Find the light_environment entity in light_test.vmf.
    lights = parse_lights(str(EXAMPLES / "light_test.vmf"))
    env = next(l for l in lights if l.is_environment)
    _ok(f"light_environment: yaw={env.yaw}, pitch={env.pitch}")

    # In light_test.vmf: angles="0 135 0", pitch="-45"
    # Source yaw=135 means sun is to the south-west (positive yaw = clockwise from +X).
    # Source pitch=-45 means sun is 45° above horizon.
    assert env.yaw == 135.0
    assert env.pitch == -45.0
    _ok("yaw/pitch parsed correctly (yaw=135, pitch=-45)")

    # Compute sun direction (direction light travels).
    sun_dir = sun_direction(env)
    # Sun is in NW → photons travel to SE (positive X, negative Y, negative Z).
    assert sun_dir[0] > 0, f"sun_dir X should be positive (sun in NW → east), got {sun_dir[0]}"
    assert sun_dir[1] < 0, f"sun_dir Y should be negative (south), got {sun_dir[1]}"
    assert sun_dir[2] < 0, f"sun_dir Z should be negative (down), got {sun_dir[2]}"
    _ok(f"sun direction: {sun_dir.tolist()} (east/south/down — sun in NW)")

    # matplotlib azdeg/altdeg conversion.
    az, alt = sun_to_matplotlib_azalt(env)
    # mpl_azdeg = (90 - 135) % 360 = -45 % 360 = 315
    assert abs(az - 315.0) < 0.01, f"azdeg should be 315, got {az}"
    # mpl_altdeg = max(0, -(-45)) = 45
    assert abs(alt - 45.0) < 0.01, f"altdeg should be 45, got {alt}"
    _ok(f"matplotlib lightsource: azdeg={az}, altdeg={alt}")


# ---------------------------------------------------------------------------
# Test 4: render_preview produces a non-trivial PNG
# ---------------------------------------------------------------------------

def test_render_preview_produces_png():
    print("\n[Test 4] render_preview produces a non-trivial PNG")
    solids = parse_vmf(str(EXAMPLES / "simple_room.vmf"))
    meshes = [solid_to_mesh(s) for s in solids]

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "test.png"
        result = render_preview(
            meshes, str(out),
            size=512, views=("top", "perspective"),
        )
        assert out.exists(), "PNG file not created"
        assert out.stat().st_size > 5_000, f"PNG too small: {out.stat().st_size}"
        _ok(f"PNG created: {out.stat().st_size} bytes")
        _ok(f"metadata: {result}")


# ---------------------------------------------------------------------------
# Test 5: render_vmf_to_png end-to-end on all example VMFs
# ---------------------------------------------------------------------------

def test_render_all_examples():
    print("\n[Test 5] render_vmf_to_png on all example VMFs")
    vmfs = sorted(EXAMPLES.glob("*.vmf"))
    assert len(vmfs) >= 4, f"expected >=4 example VMFs, found {len(vmfs)}"
    _ok(f"found {len(vmfs)} example VMFs")

    with tempfile.TemporaryDirectory() as tmp:
        for vmf in vmfs:
            out = Path(tmp) / (vmf.stem + "_preview.png")
            result = render_vmf_to_png(
                str(vmf), str(out),
                size=512, views=("top", "perspective"),
                verbose=False,
            )
            assert out.exists(), f"{out} not created"
            assert result["brush_count"] > 0
            _ok(f"{vmf.name}: {result['brush_count']} brushes → "
                f"{result['png_bytes']} bytes")


# ---------------------------------------------------------------------------
# Test 6: brush helpers (cylinder, stairs, wedge) all mesh cleanly
# ---------------------------------------------------------------------------

def test_brush_helpers_mesh_cleanly():
    print("\n[Test 6] brush_helpers_test.vmf: all brushes mesh cleanly")
    solids = parse_vmf(str(EXAMPLES / "brush_helpers_test.vmf"))
    n_solids = len(solids)
    _ok(f"parsed {n_solids} solids")

    n_meshed = 0
    failures = []
    for s in solids:
        try:
            m = solid_to_mesh(s)
            if not m.is_watertight:
                failures.append(f"solid id={s.solid_id} not watertight")
            elif m.volume <= 0:
                failures.append(f"solid id={s.solid_id} zero volume")
            else:
                n_meshed += 1
        except BrushGeometryError as e:
            failures.append(f"solid id={s.solid_id}: {e}")

    _ok(f"meshed {n_meshed}/{n_solids} brushes cleanly")
    if failures:
        for f in failures:
            _fail(f)
    assert not failures, f"{len(failures)} brush(es) failed to mesh cleanly"


# ---------------------------------------------------------------------------
# Test 7: VMF camera parsing
# ---------------------------------------------------------------------------

def test_camera_parsing():
    print("\n[Test 7] parse_cameras() reads VMF cameras block")
    # simple_room.vmf has one camera at position [-512 -512 300], look [0 0 64]
    cams = parse_cameras(str(EXAMPLES / "simple_room.vmf"))
    assert len(cams) == 1, f"expected 1 camera, got {len(cams)}"
    _ok(f"parsed 1 camera from simple_room.vmf")

    c = cams[0]
    assert c.index == 1, f"camera index should be 1, got {c.index}"
    # Position should be (-512, -512, 300)
    np.testing.assert_allclose(c.pos, [-512, -512, 300], atol=0.01)
    np.testing.assert_allclose(c.look, [0, 0, 64], atol=0.01)
    _ok(f"camera #1: pos={c.pos.tolist()}, look={c.look.tolist()}")

    # light_test.vmf also has a camera
    cams2 = parse_cameras(str(EXAMPLES / "light_test.vmf"))
    assert len(cams2) == 1
    _ok(f"parsed 1 camera from light_test.vmf")

    # courtyard_demo.vmf
    cams3 = parse_cameras(str(EXAMPLES / "courtyard_demo.vmf"))
    assert len(cams3) == 1
    _ok(f"parsed 1 camera from courtyard_demo.vmf")


# ---------------------------------------------------------------------------
# Test 8: camera → matplotlib elev/azim conversion math
# ---------------------------------------------------------------------------

def test_camera_to_elev_azim_math():
    print("\n[Test 8] camera pos/look → matplotlib elev/azim conversion")
    # Camera looking south-east and slightly down.
    # pos = (-512, -512, 300), look = (0, 0, 64)
    # direction d = (512, 512, -236) (positive x, positive y, negative z)
    # → camera looking NE and down
    # → matplotlib should look from the SW and slightly above
    cam = Camera(
        pos=np.array([-512.0, -512.0, 300.0]),
        look=np.array([0.0, 0.0, 64.0]),
        index=1,
    )
    elev, azim = _elev_azim_from_camera(cam, np.zeros(3))
    # d_hat = normalize(512, 512, -236) ≈ (0.657, 0.657, -0.303)
    # atan2(x=0.657, y=0.657) = 45 deg → azim = (45 + 180) % 360 = 225
    # arcsin(-0.303) = -17.6 deg → elev = -(-17.6) = +17.6
    assert abs(azim - 225.0) < 0.5, f"azim should be ~225 (viewer from SW), got {azim}"
    assert 10.0 < elev < 30.0, f"elev should be ~17.6 (looking slightly down), got {elev}"
    _ok(f"camera (looking NE/down): elev={elev:.1f}, azim={azim:.1f} (viewer from SW, slightly above)")

    # Camera looking straight down (top-down view).
    cam_top = Camera(
        pos=np.array([0.0, 0.0, 1000.0]),
        look=np.array([0.0, 0.0, 0.0]),
        index=2,
    )
    elev, azim = _elev_azim_from_camera(cam_top, np.zeros(3))
    # d_hat = (0, 0, -1) → elev = arcsin(-1) = -90, negated = +90 (overhead)
    assert abs(elev - 90.0) < 0.1, f"top-down elev should be 90, got {elev}"
    _ok(f"top-down camera: elev={elev:.1f} (overhead)")


# ---------------------------------------------------------------------------
# Test 9: render with "camera" view produces a non-trivial PNG
# ---------------------------------------------------------------------------

def test_render_with_camera_view():
    print("\n[Test 9] render with 'camera' view (uses VMF's editor camera)")
    # simple_room.vmf has one camera — render with both camera and perspective.
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "camera_test.png"
        result = render_vmf_to_png(
            str(EXAMPLES / "simple_room.vmf"),
            str(out),
            size=512,
            views=("camera", "perspective"),
            verbose=False,
        )
        assert out.exists(), "PNG not created"
        assert out.stat().st_size > 5_000, f"PNG too small: {out.stat().st_size}"
        _ok(f"camera view rendered: {out.stat().st_size} bytes")

    # Auto-detection: passing views=None should pick camera,perspective
    # since simple_room.vmf has a camera block.
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "auto_view.png"
        result = render_vmf_to_png(
            str(EXAMPLES / "simple_room.vmf"),
            str(out),
            size=512,
            views=None,   # auto-detect
            verbose=False,
        )
        _ok(f"auto-detected views: brush_count={result['brush_count']}, "
            f"views={result['view_count']}")


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def main() -> int:
    tests = [
        test_simple_room_meshes,
        test_stuck_light_detection,
        test_sun_direction_math,
        test_render_preview_produces_png,
        test_render_all_examples,
        test_brush_helpers_mesh_cleanly,
        test_camera_parsing,
        test_camera_to_elev_azim_math,
        test_render_with_camera_view,
    ]
    failed = 0
    for t in tests:
        try:
            t()
        except AssertionError as e:
            _fail(f"{t.__name__}: {e}")
            failed += 1
        except Exception as e:
            _fail(f"{t.__name__}: unexpected {type(e).__name__}: {e}")
            failed += 1

    n_total = len(tests)
    print(f"\n{'='*50}")
    if failed == 0:
        print(f"All {n_total} tests passed ✓")
        return 0
    else:
        print(f"{failed}/{n_total} tests FAILED")
        return 1


if __name__ == "__main__":
    sys.exit(main())
