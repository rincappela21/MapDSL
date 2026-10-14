#!/usr/bin/env python3
"""Generate MapDSL test files for CSG operations.

Generates .vmdsl files testing each CSG operation (subtract, intersect,
union, hull) with various cutter types (box, bevel, angled_wall, prism,
clip, bevel_brush). Tests both single-cutter and multi-cutter forms.

Output: <repo>/tests/generated/csg_matrix/<op>_<cutter>.vmdsl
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

OUT_DIR = Path(__file__).resolve().parent / "generated" / "csg_matrix"
OUT_DIR.mkdir(parents=True, exist_ok=True)

PARENT_MATERIAL = "dev/dev_measurewall01a"
CUTTER_MATERIAL = "tools/toolsnodraw"


def write_vmdsl(name: str, body: str, comment: str = "") -> Path:
    path = OUT_DIR / f"{name}.vmdsl"
    content = f"// Test: {name}\n"
    if comment:
        content += f"// {comment}\n"
    content += 'mapversion = "1"\n'
    content += 'grid = "1"\n\n'
    content += body
    path.write_text(content, encoding='utf-8')
    return path


def parent_box(name: str = "parent") -> str:
    return (
        f'brush "{name}" {{\n'
        f'    box((0 0 0) (512 512 256))\n'
        f'    mat = "{PARENT_MATERIAL}"\n'
        f'}}\n'
    )


def cutter_box(name: str, mn, mx) -> str:
    return (
        f'brush "{name}" {{\n'
        f'    box(({mn[0]} {mn[1]} {mn[2]}) ({mx[0]} {mx[1]} {mx[2]}))\n'
        f'    mat = "{CUTTER_MATERIAL}"\n'
        f'}}\n'
    )


def cutter_bevel(name: str, mn, mx, edge: str, amount: float) -> str:
    return (
        f'brush "{name}" {{\n'
        f'    bevel(({mn[0]} {mn[1]} {mn[2]}) ({mx[0]} {mx[1]} {mx[2]}), "{edge}", {amount})\n'
        f'    mat = "{CUTTER_MATERIAL}"\n'
        f'}}\n'
    )


def cutter_angled_wall(name: str, center, dims, angle, axis) -> str:
    return (
        f'brush "{name}" {{\n'
        f'    angled_wall(({center[0]} {center[1]} {center[2]}), '
        f'({dims[0]} {dims[1]} {dims[2]}), {angle}, "{axis}")\n'
        f'    mat = "{CUTTER_MATERIAL}"\n'
        f'}}\n'
    )


def cutter_prism(name: str, profile, height, axis) -> str:
    pts = ", ".join(f"({p[0]} {p[1]})" for p in profile)
    return (
        f'brush "{name}" {{\n'
        f'    prism([{pts}], {height}, "{axis}")\n'
        f'    mat = "{CUTTER_MATERIAL}"\n'
        f'}}\n'
    )


def cutter_clip(name_src: str, name_out: str, point, normal) -> str:
    return (
        f'clip(ref("{name_src}"), ({point[0]} {point[1]} {point[2]}), '
        f'({normal[0]:.3f} {normal[1]:.3f} {normal[2]:.3f}), "negative") as {name_out}\n'
    )


def cutter_bevel_brush(name_src: str, name_out: str, edge: str, amount: float) -> str:
    return (
        f'bevel_brush(ref("{name_src}"), "{edge}", {amount}) as {name_out}\n'
    )


# CSG operations: subtract, intersect, union, hull
def gen_subtract_box():
    """subtract(parent, box_cutter) — the simplest case."""
    body = parent_box()
    body += cutter_box("cut1", (128, 128, 32), (384, 384, 224))
    body += 'subtract(ref("parent"), ref("cut1"))\n'
    write_vmdsl("subtract_box", body, "single box cutter")


def gen_subtract_bevel():
    """subtract(parent, bevel_cutter)."""
    body = parent_box()
    body += cutter_bevel("cut1", (128, 128, 32), (384, 384, 224), "top+north", 32)
    body += 'subtract(ref("parent"), ref("cut1"))\n'
    write_vmdsl("subtract_bevel", body, "single bevel cutter")


def gen_subtract_angled_wall():
    """subtract(parent, angled_wall_cutter) at various angles."""
    for angle in [15, 30, 45, -30]:
        name = f"subtract_angled_wall_{angle:+d}".replace("+", "p").replace("-", "n")
        body = parent_box()
        body += cutter_angled_wall("cut1", (256, 256, 128), (192, 32, 192), angle, "z")
        body += 'subtract(ref("parent"), ref("cut1"))\n'
        write_vmdsl(name, body, f"angled_wall cutter angle={angle}")


def gen_subtract_prism():
    """subtract(parent, prism_cutter) with various polygon profiles."""
    profiles = {
        "triangle": [(256, 128), (384, 384), (128, 384)],
        "pentagon": [(256, 128), (384, 200), (350, 350), (160, 350), (130, 200)],
        "hexagon": [(256, 128), (384, 200), (384, 312), (256, 384), (128, 312), (128, 200)],
    }
    for name, profile in profiles.items():
        body = parent_box()
        body += cutter_prism("cut1", profile, 192, "z")
        body += 'subtract(ref("parent"), ref("cut1"))\n'
        write_vmdsl(f"subtract_prism_{name}", body, f"prism cutter ({name})")


def gen_subtract_clip():
    """subtract via clip cutter (clip is a transform, not a brush)."""
    body = parent_box()
    # The clip cutter is itself a clipped box
    body += cutter_box("cut1_src", (128, 128, 32), (384, 384, 224))
    body += cutter_clip("cut1_src", "cut1", (256, 256, 128), (0.707, 0.707, 0))
    body += 'subtract(ref("parent"), ref("cut1"))\n'
    write_vmdsl("subtract_clip", body, "clip cutter (45° diagonal)")


def gen_subtract_bevel_brush():
    """subtract(parent, bevel_brush_cutter)."""
    body = parent_box()
    body += cutter_box("cut1_src", (128, 128, 32), (384, 384, 224))
    body += cutter_bevel_brush("cut1_src", "cut1", "top+north", 32)
    body += 'subtract(ref("parent"), ref("cut1"))\n'
    write_vmdsl("subtract_bevel_brush", body, "bevel_brush cutter")


def gen_subtract_multi_box():
    """subtract(parent, [box1, box2, box3]) — multi-cutter form."""
    body = parent_box()
    body += cutter_box("cut1", (64, 64, 32), (192, 192, 224))
    body += cutter_box("cut2", (320, 320, 32), (448, 448, 224))
    body += cutter_box("cut3", (64, 320, 32), (192, 448, 224))
    body += 'subtract(ref("parent"), [ref("cut1"), ref("cut2"), ref("cut3")])\n'
    write_vmdsl("subtract_multi_box", body, "3 box cutters (multi-cutter)")


def gen_subtract_mixed():
    """subtract(parent, [box, bevel]) — mixed cutter types."""
    body = parent_box()
    body += cutter_box("cut1", (64, 64, 32), (192, 192, 224))
    body += cutter_bevel("cut2", (320, 320, 32), (448, 448, 224), "top+north", 32)
    body += 'subtract(ref("parent"), [ref("cut1"), ref("cut2")])\n'
    write_vmdsl("subtract_mixed_box_bevel", body, "mixed: box + bevel cutters")


def gen_subtract_offset():
    """subtract(parent, box) where the cutter extends beyond the parent."""
    body = parent_box()
    body += cutter_box("cut1", (-64, 192, 32), (192, 320, 224))  # extends in -X
    body += 'subtract(ref("parent"), ref("cut1"))\n'
    write_vmdsl("subtract_box_offset_neg_x", body, "box cutter extends in -X")


def gen_intersect_box():
    """intersect(parent, box_cutter)."""
    body = parent_box()
    body += cutter_box("cut1", (128, 128, 32), (384, 384, 224))
    body += 'intersect(ref("parent"), ref("cut1"))\n'
    write_vmdsl("intersect_box", body, "intersect with box")


def gen_union_box():
    """union(parent, box_cutter) — 2 overlapping boxes."""
    body = (
        f'brush "a" {{\n'
        f'    box((0 0 0) (256 256 256))\n'
        f'    mat = "{PARENT_MATERIAL}"\n'
        f'}}\n'
    )
    body += cutter_box("b", (128, 128, 0), (384, 384, 256))
    body += 'union(ref("a"), ref("b"))\n'
    write_vmdsl("union_box", body, "union of 2 overlapping boxes")


def gen_hull_box():
    """hull(parent, box_cutter) — convex hull of 2 boxes."""
    body = (
        f'brush "a" {{\n'
        f'    box((0 0 0) (256 256 256))\n'
        f'    mat = "{PARENT_MATERIAL}"\n'
        f'}}\n'
    )
    body += cutter_box("b", (384, 384, 0), (512, 512, 256))
    body += 'hull(ref("a"), ref("b"))\n'
    write_vmdsl("hull_box", body, "hull of 2 separated boxes")


def gen_subtract_centered_corner():
    """subtract(parent, box) where the cutter is at a corner of the parent."""
    body = parent_box()
    body += cutter_box("cut1", (0, 0, 0), (128, 128, 256))  # SW corner
    body += 'subtract(ref("parent"), ref("cut1"))\n'
    write_vmdsl("subtract_box_corner_sw", body, "box cutter at SW corner")


def gen_subtract_through_wall():
    """subtract(parent, box) where the cutter goes all the way through."""
    body = parent_box()
    body += cutter_box("cut1", (192, 192, -64), (320, 320, 320))  # extends in Z
    body += 'subtract(ref("parent"), ref("cut1"))\n'
    write_vmdsl("subtract_box_through", body, "box cutter goes through wall")


def main():
    print("Generating CSG matrix test files...")
    gen_subtract_box()
    gen_subtract_bevel()
    gen_subtract_angled_wall()
    gen_subtract_prism()
    gen_subtract_clip()
    gen_subtract_bevel_brush()
    gen_subtract_multi_box()
    gen_subtract_mixed()
    gen_subtract_offset()
    gen_subtract_centered_corner()
    gen_subtract_through_wall()
    gen_intersect_box()
    gen_union_box()
    gen_hull_box()
    files = list(OUT_DIR.glob("*.vmdsl"))
    print(f"Generated {len(files)} test files in {OUT_DIR}")


if __name__ == "__main__":
    main()
