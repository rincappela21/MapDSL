#!/usr/bin/env python3
"""Generate MapDSL test files with increasing counts of a single helper/CSG op.

Tests the scaling limits of both forward compilation and reverse conversion.
For example: 1, 5, 10, 25, 50 angled_wall brushes, or 1, 3, 6, 10 subtract
operations with different cutter types.

Output: <repo>/tests/generated/count_sweep/<helper>_<count>.vmdsl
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

OUT_DIR = Path(__file__).resolve().parent / "generated" / "count_sweep"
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


def gen_box_sweep():
    """N boxes in a grid."""
    for n in [1, 5, 10, 25, 50]:
        body = ""
        cols = int(n ** 0.5) + 1
        for i in range(n):
            col = i % cols
            row = i // cols
            x = col * 96
            y = row * 96
            body += (
                f'brush "box_{i}" {{\n'
                f'    box(({x} {y} 0) ({x+64} {y+64} 64))\n'
                f'    mat = "{PARENT_MATERIAL}"\n'
                f'}}\n'
            )
        write_vmdsl(f"box_n{n}", body, f"{n} boxes in a grid")


def gen_angled_wall_sweep():
    """N angled_wall brushes, each rotated to a different angle."""
    for n in [1, 5, 10, 25]:
        body = ""
        for i in range(n):
            angle = (i * 17) % 90  # varied angles
            x = 64 + (i % 5) * 96
            y = 64 + (i // 5) * 96
            body += (
                f'brush "aw_{i}" {{\n'
                f'    angled_wall(({x} {y} 64), (64 16 64), {angle}, "z")\n'
                f'    mat = "{PARENT_MATERIAL}"\n'
                f'}}\n'
            )
        write_vmdsl(f"angled_wall_n{n}", body, f"{n} angled_walls at varied angles")


def gen_cylinder_sweep():
    """N cylinders of various sizes."""
    for n in [1, 5, 10, 25]:
        body = ""
        for i in range(n):
            x = 64 + (i % 5) * 96
            y = 64 + (i // 5) * 96
            body += (
                f'brush "cyl_{i}" {{\n'
                f'    cylinder(({x} {y} 64), 32, 64, 8)\n'
                f'    mat = "{PARENT_MATERIAL}"\n'
                f'}}\n'
            )
        write_vmdsl(f"cylinder_n{n}", body, f"{n} cylinders")


def gen_subtract_sweep():
    """N subtract operations on a single parent (multi-cutter form)."""
    for n in [1, 3, 6, 10, 20]:
        body = (
            f'brush "parent" {{\n'
            f'    box((0 0 0) (512 512 256))\n'
            f'    mat = "{PARENT_MATERIAL}"\n'
            f'}}\n'
        )
        cutter_refs = []
        for i in range(n):
            col = i % 5
            row = i // 5
            x = 64 + col * 96
            y = 64 + row * 96
            body += (
                f'brush "cut{i}" {{\n'
                f'    box(({x} {y} 32) ({x+64} {y+64} 224))\n'
                f'    mat = "{CUTTER_MATERIAL}"\n'
                f'}}\n'
            )
            cutter_refs.append(f'ref("cut{i}")')
        body += f'subtract(ref("parent"), [{", ".join(cutter_refs)}])\n'
        write_vmdsl(f"subtract_n{n}", body, f"{n} box cutters in one subtract")


def gen_stairs_sweep():
    """N stairs brushes."""
    for n in [1, 5, 10]:
        body = ""
        for i in range(n):
            # stairs is a multi-brush helper — must be at top level
            body += f'stairs(128, 128, 8, "n") as st_{i}\n'
        write_vmdsl(f"stairs_n{n}", body, f"{n} stairs brushes")


def gen_prism_sweep():
    """N prism brushes (varied profiles)."""
    import math
    for n in [1, 3, 6, 10]:
        body = ""
        for i in range(n):
            sides = 3 + (i % 6)  # 3 to 8 sides
            x_center = 96 + (i % 5) * 96
            y_center = 96 + (i // 5) * 96
            pts = []
            for j in range(sides):
                ang = 2 * math.pi * j / sides
                px = x_center + 32 * math.cos(ang)
                py = y_center + 32 * math.sin(ang)
                pts.append(f"({px:.0f} {py:.0f})")
            body += (
                f'brush "pr_{i}" {{\n'
                f'    prism([{", ".join(pts)}], 64, "z")\n'
                f'    mat = "{PARENT_MATERIAL}"\n'
                f'}}\n'
            )
        write_vmdsl(f"prism_n{n}", body, f"{n} prisms with {sides} sides each")


def gen_bevel_sweep():
    """N bevel brushes on different edges."""
    edges = [
        "top+north", "top+south", "top+east", "top+west",
        "bottom+north", "bottom+south", "bottom+east", "bottom+west",
        "north+east", "north+west", "south+east", "south+west",
    ]
    for n in [1, 4, 8, 12]:
        body = ""
        for i in range(n):
            edge = edges[i % len(edges)]
            x = (i % 4) * 128
            y = (i // 4) * 128
            body += (
                f'brush "bv_{i}" {{\n'
                f'    bevel(({x} {y} 0) ({x+64} {y+64} 64), "{edge}", 16)\n'
                f'    mat = "{PARENT_MATERIAL}"\n'
                f'}}\n'
            )
        write_vmdsl(f"bevel_n{n}", body, f"{n} bevels on various edges")


def main():
    print("Generating count sweep test files...")
    gen_box_sweep()
    gen_angled_wall_sweep()
    gen_cylinder_sweep()
    gen_subtract_sweep()
    gen_stairs_sweep()
    gen_prism_sweep()
    gen_bevel_sweep()
    files = list(OUT_DIR.glob("*.vmdsl"))
    print(f"Generated {len(files)} test files in {OUT_DIR}")


if __name__ == "__main__":
    main()
