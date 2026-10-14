#!/usr/bin/env python3
"""Generate MapDSL test files for all helper types at varying sizes.

Generates .vmdsl files for each brush helper (box, cube, wedge, cylinder,
polyhedron, extrude, revolve, arch, stairs, hollow, angled_wall, prism,
bevel, clip) at multiple sizes/parameters. Used to test both forward
compilation (VMF generation) and reverse conversion (VMF detection).

Output: <repo>/tests/generated/helper_matrix/<helper>_<variant>.vmdsl
"""
from __future__ import annotations
import sys
from pathlib import Path

# Shared console helper (keeps Unicode output working on Windows).
_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
from console_compat import enable_utf8_console  # noqa: E402

enable_utf8_console()

OUT_DIR = Path(__file__).resolve().parent / "generated" / "helper_matrix"
OUT_DIR.mkdir(parents=True, exist_ok=True)

PARENT_MATERIAL = "dev/dev_measurewall01a"
HELPER_MATERIAL = "tools/toolsnodraw"


def write_vmdsl(name: str, body: str, comment: str = "") -> Path:
    """Write a .vmdsl file with the standard parent box + helper body."""
    path = OUT_DIR / f"{name}.vmdsl"
    content = f"// Test: {name}\n"
    if comment:
        content += f"// {comment}\n"
    content += 'mapversion = "1"\n'
    content += 'grid = "1"\n\n'
    content += body
    path.write_text(content, encoding='utf-8')
    return path


def gen_box_variants():
    """Box helper at various sizes."""
    variants = [
        ("box_small", (0, 0, 0), (64, 64, 64)),
        ("box_medium", (0, 0, 0), (256, 256, 256)),
        ("box_large", (0, 0, 0), (512, 512, 512)),
        ("box_thin_x", (0, 0, 0), (512, 32, 128)),
        ("box_thin_y", (0, 0, 0), (32, 512, 128)),
        ("box_thin_z", (0, 0, 0), (128, 128, 16)),
        ("box_offcenter", (128, 64, 32), (384, 256, 192)),
    ]
    for name, mn, mx in variants:
        body = (
            f'brush "wall" {{\n'
            f'    box(({mn[0]} {mn[1]} {mn[2]}) ({mx[0]} {mx[1]} {mx[2]}))\n'
            f'    mat = "{PARENT_MATERIAL}"\n'
            f'}}\n'
        )
        write_vmdsl(name, body, f"box({mn}, {mx})")


def gen_cube_variants():
    """Cube helper at various sizes."""
    for size in [32, 64, 128, 256, 512]:
        name = f"cube_{size}"
        body = (
            f'brush "wall" {{\n'
            f'    cube((256 256 128) {size})\n'
            f'    mat = "{PARENT_MATERIAL}"\n'
            f'}}\n'
        )
        write_vmdsl(name, body, f"cube at center, size={size}")


def gen_wedge_variants():
    """Wedge helper in all 4 directions."""
    for direction in ["n", "s", "e", "w"]:
        name = f"wedge_{direction}"
        body = (
            f'brush "wall" {{\n'
            f'    wedge((64 64 0) (256 256 128), "{direction}")\n'
            f'    mat = "{PARENT_MATERIAL}"\n'
            f'}}\n'
        )
        write_vmdsl(name, body, f"wedge direction={direction}")


def gen_cylinder_variants():
    """Cylinder helper at various segment counts."""
    for segments in [6, 8, 12, 16]:
        name = f"cylinder_seg{segments}"
        body = (
            f'brush "wall" {{\n'
            f'    cylinder((256 256 128), 96, 192, {segments})\n'
            f'    mat = "{PARENT_MATERIAL}"\n'
            f'}}\n'
        )
        write_vmdsl(name, body, f"cylinder segments={segments}")


def gen_stairs_variants():
    """Stairs helper in all 4 directions with various counts."""
    for direction in ["n", "s", "e", "w"]:
        for count in [4, 8, 16]:
            name = f"stairs_{direction}_{count}"
            # stairs is a multi-brush helper — must be at top level, not in brush block
            body = (
                f'stairs(256, 192, {count}, "{direction}") as wall\n'
            )
            write_vmdsl(name, body, f"stairs direction={direction} count={count}")


def gen_hollow_variants():
    """Hollow helper at various thicknesses."""
    for thickness in [8, 16, 32, 64]:
        name = f"hollow_t{thickness}"
        # hollow is a multi-brush helper — must be at top level
        body = (
            f'hollow((0 0 0) (512 512 256), {thickness}) as wall\n'
        )
        write_vmdsl(name, body, f"hollow thickness={thickness}")


def gen_angled_wall_variants():
    """Angled_wall helper at various angles and axes."""
    angles_z = [15, 30, 45, 60, -15, -30, -45, -60]
    for angle in angles_z:
        name = f"angled_wall_z_{angle:+d}".replace("+", "p").replace("-", "n")
        body = (
            f'brush "wall" {{\n'
            f'    angled_wall((256 256 128), (192 32 192), {angle}, "z")\n'
            f'    mat = "{PARENT_MATERIAL}"\n'
            f'}}\n'
        )
        write_vmdsl(name, body, f"angled_wall angle={angle} axis=z")
    # X and Y axes
    for axis in ["x", "y"]:
        for angle in [30, 45, -30]:
            name = f"angled_wall_{axis}_{angle:+d}".replace("+", "p").replace("-", "n")
            body = (
                f'brush "wall" {{\n'
                f'    angled_wall((256 256 128), (32 192 192), {angle}, "{axis}")\n'
                f'    mat = "{PARENT_MATERIAL}"\n'
                f'}}\n'
            )
            write_vmdsl(name, body, f"angled_wall angle={angle} axis={axis}")


def gen_prism_variants():
    """Prism helper with various polygon profiles."""
    # Triangle
    name = "prism_triangle"
    body = (
        f'brush "wall" {{\n'
        f'    prism([(256 128) (384 384) (128 384)], 192, "z")\n'
        f'    mat = "{PARENT_MATERIAL}"\n'
        f'}}\n'
    )
    write_vmdsl(name, body, "prism triangle")
    # Pentagon
    name = "prism_pentagon"
    body = (
        f'brush "wall" {{\n'
        f'    prism([(256 128) (384 200) (350 350) (160 350) (130 200)], 192, "z")\n'
        f'    mat = "{PARENT_MATERIAL}"\n'
        f'}}\n'
    )
    write_vmdsl(name, body, "prism pentagon")
    # Hexagon
    import math
    hex_pts = []
    for i in range(6):
        ang = math.radians(60 * i + 30)
        x = 256 + 128 * math.cos(ang)
        y = 256 + 128 * math.sin(ang)
        hex_pts.append(f"({x:.0f} {y:.0f})")
    name = "prism_hexagon"
    body = (
        f'brush "wall" {{\n'
        f'    prism([{', '.join(hex_pts)}], 192, "z")\n'
        f'    mat = "{PARENT_MATERIAL}"\n'
        f'}}\n'
    )
    write_vmdsl(name, body, "prism hexagon")
    # Octagon
    oct_pts = []
    for i in range(8):
        ang = math.radians(45 * i + 22.5)
        x = 256 + 128 * math.cos(ang)
        y = 256 + 128 * math.sin(ang)
        oct_pts.append(f"({x:.0f} {y:.0f})")
    name = "prism_octagon"
    body = (
        f'brush "wall" {{\n'
        f'    prism([{', '.join(oct_pts)}], 192, "z")\n'
        f'    mat = "{PARENT_MATERIAL}"\n'
        f'}}\n'
    )
    write_vmdsl(name, body, "prism octagon")
    # X axis
    name = "prism_x_axis"
    body = (
        f'brush "wall" {{\n'
        f'    prism([(256 128) (384 384) (128 384)], 192, "x")\n'
        f'    mat = "{PARENT_MATERIAL}"\n'
        f'}}\n'
    )
    write_vmdsl(name, body, "prism x-axis triangle")


def gen_bevel_variants():
    """Bevel helper on all 12 edges."""
    edges = [
        "top+north", "top+south", "top+east", "top+west",
        "bottom+north", "bottom+south", "bottom+east", "bottom+west",
        "north+east", "north+west", "south+east", "south+west",
    ]
    for edge in edges:
        # Sanitize name
        name_edge = edge.replace("+", "_")
        name = f"bevel_{name_edge}"
        body = (
            f'brush "wall" {{\n'
            f'    bevel((128 128 0) (384 384 256), "{edge}", 32)\n'
            f'    mat = "{PARENT_MATERIAL}"\n'
            f'}}\n'
        )
        write_vmdsl(name, body, f"bevel edge={edge} amount=32")
    # Various amounts
    for amount in [8, 16, 32, 64]:
        name = f"bevel_top_north_amt{amount}"
        body = (
            f'brush "wall" {{\n'
            f'    bevel((128 128 0) (384 384 256), "top+north", {amount})\n'
            f'    mat = "{PARENT_MATERIAL}"\n'
            f'}}\n'
        )
        write_vmdsl(name, body, f"bevel top+north amount={amount}")


def gen_clip_variants():
    """Clip helper with various plane orientations."""
    # Various normals
    clips = [
        ("clip_pos_x", (256, 256, 128), (1, 0, 0)),
        ("clip_neg_x", (256, 256, 128), (-1, 0, 0)),
        ("clip_pos_y", (256, 256, 128), (0, 1, 0)),
        ("clip_neg_y", (256, 256, 128), (0, -1, 0)),
        ("clip_pos_z", (256, 256, 128), (0, 0, 1)),
        ("clip_neg_z", (256, 256, 128), (0, 0, -1)),
        ("clip_diag_xy", (256, 256, 128), (0.707, 0.707, 0)),
        ("clip_diag_yz", (256, 256, 128), (0, 0.707, 0.707)),
        ("clip_diag_xz", (256, 256, 128), (0.707, 0, 0.707)),
        ("clip_30deg_xy", (256, 256, 128), (0.866, 0.5, 0)),
    ]
    for name, point, normal in clips:
        body = (
            f'brush "src" {{\n'
            f'    box((64 64 0) (448 448 256))\n'
            f'    mat = "{PARENT_MATERIAL}"\n'
            f'}}\n'
            f'clip(ref("src"), ({point[0]} {point[1]} {point[2]}), '
            f'({normal[0]:.3f} {normal[1]:.3f} {normal[2]:.3f}), "negative") as wall\n'
        )
        write_vmdsl(name, body, f"clip point={point} normal={normal}")


def gen_bevel_brush_variants():
    """Bevel_brush helper (applied to an existing brush)."""
    edges = ["top+north", "bottom+east", "north+west", "south+east"]
    for edge in edges:
        name_edge = edge.replace("+", "_")
        name = f"bevel_brush_{name_edge}"
        body = (
            f'brush "src" {{\n'
            f'    box((128 128 0) (384 384 256))\n'
            f'    mat = "{PARENT_MATERIAL}"\n'
            f'}}\n'
            f'bevel_brush(ref("src"), "{edge}", 32) as wall\n'
        )
        write_vmdsl(name, body, f"bevel_brush edge={edge}")


def main():
    print("Generating helper matrix test files...")
    gen_box_variants()
    gen_cube_variants()
    gen_wedge_variants()
    gen_cylinder_variants()
    gen_stairs_variants()
    gen_hollow_variants()
    gen_angled_wall_variants()
    gen_prism_variants()
    gen_bevel_variants()
    gen_clip_variants()
    gen_bevel_brush_variants()
    files = list(OUT_DIR.glob("*.vmdsl"))
    print(f"Generated {len(files)} test files in {OUT_DIR}")


if __name__ == "__main__":
    main()
