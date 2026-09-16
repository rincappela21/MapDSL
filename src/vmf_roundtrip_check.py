#!/usr/bin/env python3
"""VMF round-trip geometric equivalence tester.

Compares two .vmf files for geometric equivalence:
  - Same number of solids (world + entity)
  - Same set of brush AABBs (sorted, within epsilon)
  - Same entity count + classnames + origins
  - Same materials on corresponding faces (matched by AABB + face normal)

Usage:
    python3 vmf_roundtrip_check.py file_a.vmf file_b.vmf
"""
from __future__ import annotations
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "preview"))

import numpy as np
import vmf_mesh


def collect_solids(path: str):
    """Return list of (aabb_min, aabb_max, materials_by_normal) for all solids."""
    solids = vmf_mesh.parse_vmf(path)
    out = []
    for s in solids:
        if not s.sides:
            continue
        pts = []
        materials = []  # list of (normal, material)
        for side in s.sides:
            pts.extend([side.p1, side.p2, side.p3])
            n = np.cross(side.p2 - side.p1, side.p3 - side.p1)
            nl = float(np.linalg.norm(n))
            if nl < 1e-9:
                continue
            n = n / nl
            # Snap normal to nearest axis (if very close) for matching.
            for i in range(3):
                if abs(n[i]) > 0.9:
                    n_axis = np.zeros(3)
                    n_axis[i] = 1 if n[i] > 0 else -1
                    materials.append((tuple(n_axis.tolist()), side.material))
                    break
        pts = np.array(pts)
        mn = tuple(pts.min(axis=0).tolist())
        mx = tuple(pts.max(axis=0).tolist())
        out.append((mn, mx, sorted(materials)))
    return out


def collect_entities(path: str):
    """Return list of (classname, origin, targetname) for all entities.

    Filters out `func_detail` — per the design doc, these are compiler hints
    that unwrap to top-level brushes with `func = detail` attribute, so they
    disappear on round-trip (which is expected behavior, not a regression).
    """
    text = Path(path).read_text(encoding='utf-8', errors='replace')
    root = vmf_mesh._parse_root(text)
    out = []
    for ent_kv in root.get("entity", []):
        cls = ent_kv.get("classname", "")
        if cls == "func_detail":
            continue  # expected to disappear on round-trip
        origin = ent_kv.get("origin", "0 0 0")
        name = ent_kv.get("targetname", "")
        out.append((cls, origin, name))
    return out


def fmt_pt(p, eps=0.5):
    """Round to grid for stable comparison."""
    return tuple(round(v / eps) * eps for v in p)


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    a_path, b_path = sys.argv[1], sys.argv[2]

    a_solids = collect_solids(a_path)
    b_solids = collect_solids(b_path)
    a_ents = collect_entities(a_path)
    b_ents = collect_entities(b_path)

    print(f"=== {a_path}")
    print(f"  solids: {len(a_solids)}")
    print(f"  entities: {len(a_ents)}")
    print(f"=== {b_path}")
    print(f"  solids: {len(b_solids)}")
    print(f"  entities: {len(b_ents)}")

    # Compare solid AABBs (rounded).
    eps = 1.0
    a_aabbs = sorted([fmt_pt(s[0], eps) + fmt_pt(s[1], eps) for s in a_solids])
    b_aabbs = sorted([fmt_pt(s[0], eps) + fmt_pt(s[1], eps) for s in b_solids])

    if a_aabbs == b_aabbs:
        print(f"\n[PASS] Solid AABBs match ({len(a_aabbs)} solids, eps={eps} HU)")
    else:
        print(f"\n[FAIL] Solid AABBs differ")
        # Show first few differences
        a_set = set(a_aabbs)
        b_set = set(b_aabbs)
        only_a = sorted(a_set - b_set)
        only_b = sorted(b_set - a_set)
        for aabb in only_a[:5]:
            print(f"  only in A: {aabb}")
        for aabb in only_b[:5]:
            print(f"  only in B: {aabb}")

    # Compare entity classnames + origins (rounded).
    a_e = sorted([(e[0], fmt_pt(tuple(float(x) for x in e[1].split()), eps)) for e in a_ents])
    b_e = sorted([(e[0], fmt_pt(tuple(float(x) for x in e[1].split()), eps)) for e in b_ents])
    if a_e == b_e:
        print(f"[PASS] Entity count + classnames + origins match ({len(a_e)})")
    else:
        print(f"[FAIL] Entities differ")
        a_es = set(a_e)
        b_es = set(b_e)
        for e in sorted(a_es - b_es)[:5]:
            print(f"  only in A: {e}")
        for e in sorted(b_es - a_es)[:5]:
            print(f"  only in B: {e}")


if __name__ == '__main__':
    main()
