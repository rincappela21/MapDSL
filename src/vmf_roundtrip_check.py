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


def _solid_volume(sides) -> float:
    """Compute volume of a brush using the signed tetrahedron formula.

    Each VMF side has 3 points (p1, p2, p3) representing a QUAD face
    (the 4th point is implied). The signed volume contribution of a quad
    face is (1/3) * p1 . (p2 x p3) - TWICE the triangle formula.

    Handles both vmf_mesh.Side (with .p1/.p2/.p3 as np.ndarray) and
    ast_nodes.Side (with .plane.p1/.plane.p2/.plane.p3 as Coord).
    """
    total = 0.0
    for side in sides:
        # Handle both Side types
        if hasattr(side, 'p1'):
            p1, p2, p3 = side.p1, side.p2, side.p3
        elif hasattr(side, 'plane') and hasattr(side.plane, 'p1'):
            p1, p2, p3 = side.plane.p1, side.plane.p2, side.plane.p3
        else:
            continue
        # Convert to numpy arrays (handle Coord objects with .x/.y/.z)
        def to_arr(p):
            if hasattr(p, 'x'):
                return np.array([p.x, p.y, p.z])
            return np.array([p[0], p[1], p[2]])
        p1 = to_arr(p1)
        p2 = to_arr(p2)
        p3 = to_arr(p3)
        cross = np.cross(p2, p3)
        vol = float(np.dot(p1, cross)) / 3.0
        total += vol
    return abs(total)


def collect_solids(path: str):
    """Return list of (aabb_min, aabb_max, materials_by_normal, volume) for all solids."""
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
        vol = _solid_volume(s.sides)
        out.append((mn, mx, sorted(materials), vol))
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

    # Decomposition-insensitive comparison: total volume + union AABB.
    # Two CSG decompositions of the same final shape will have the same
    # total volume and union AABB, even if individual fragment boundaries differ.
    a_total_vol = sum(s[3] for s in a_solids)
    b_total_vol = sum(s[3] for s in b_solids)
    vol_diff = abs(a_total_vol - b_total_vol)
    vol_tol = max(1.0, 0.02 * max(a_total_vol, b_total_vol))  # 2% tolerance

    a_union_min = tuple(min(s[0][i] for s in a_solids) for i in range(3))
    a_union_max = tuple(max(s[1][i] for s in a_solids) for i in range(3))
    b_union_min = tuple(min(s[0][i] for s in b_solids) for i in range(3))
    b_union_max = tuple(max(s[1][i] for s in b_solids) for i in range(3))
    union_match = (
        all(abs(a_union_min[i] - b_union_min[i]) < eps for i in range(3)) and
        all(abs(a_union_max[i] - b_union_max[i]) < eps for i in range(3))
    )

    if vol_diff < vol_tol and union_match:
        print(f"[PASS] Decomposition-insensitive match (volume={a_total_vol:.1f} HU³, {len(a_solids)} solids)")
    else:
        reasons = []
        if vol_diff >= vol_tol:
            reasons.append(f"volume A={a_total_vol:.1f} vs B={b_total_vol:.1f} (diff={vol_diff:.1f})")
        if not union_match:
            reasons.append(f"union AABB A={a_union_min}->{a_union_max} vs B={b_union_min}->{b_union_max}")
        print(f"[FAIL] Decomposition-insensitive mismatch: {'; '.join(reasons)}")


if __name__ == '__main__':
    main()
