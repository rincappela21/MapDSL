#!/usr/bin/env python3
"""VMF round-trip geometric equivalence tester.

Compares two .vmf files for geometric equivalence:
  - Same number of solids (world + entity)
  - Same set of brush AABBs (sorted, within epsilon)
  - Same entity count + classnames + origins
  - Same materials on corresponding faces (matched by AABB + face normal)

Usage:
    python -m mapdsl.reverse.roundtrip_check file_a.vmf file_b.vmf
"""
from __future__ import annotations
import sys
from pathlib import Path

import numpy as np
from mapdsl.preview import vmf_mesh


def _side_points(side):
    """The 3 points of a side, as numpy arrays, or None if unusable.

    Handles both vmf_mesh.Side (.p1/.p2/.p3 as np.ndarray) and
    ast_nodes.Side (.plane.p1/.plane.p2/.plane.p3 as Coord).
    """
    if hasattr(side, 'p1'):
        pts = (side.p1, side.p2, side.p3)
    elif hasattr(side, 'plane') and hasattr(side.plane, 'p1'):
        pts = (side.plane.p1, side.plane.p2, side.plane.p3)
    else:
        return None
    out = []
    for p in pts:
        if hasattr(p, 'x'):
            out.append(np.array([p.x, p.y, p.z], dtype=float))
        else:
            out.append(np.array([p[0], p[1], p[2]], dtype=float))
    return out


def _outward_halfspaces(sides, interior):
    """Scipy half-space rows (A x + b <= 0) with normals pointing outward.

    The side's plane comes from its 3 points; `interior` decides which side is
    inside.  A quad face (whose 4th point VMF implies) yields the same plane as
    its 3 given points, so nothing is lost.
    """
    rows = []
    for side in sides:
        trio = _side_points(side)
        if trio is None:
            continue
        a, b, c = (np.asarray(p, dtype=float) for p in trio)
        n = np.cross(b - a, c - a)
        norm = float(np.linalg.norm(n))
        if norm < 1e-9:
            continue
        n = n / norm
        d = float(n @ a)
        if float(n @ interior) > d:      # interior must satisfy n.x <= d
            n, d = -n, -d
        rows.append((float(n[0]), float(n[1]), float(n[2]), -d))
    return rows


def _interior_point(sides, pts):
    """A point strictly inside the brush, or None if there is not one."""
    interior = pts.mean(axis=0)
    rows = _outward_halfspaces(sides, interior)
    if not rows:
        return None
    arr = np.asarray(rows)
    slack = arr[:, :3] @ interior + arr[:, 3]
    if float(slack.max()) < -1e-9:
        return interior
    if float(slack.max()) <= 1e-9:
        return None                      # flat or degenerate: no volume
    # Centroid is outside (a face's triangle poked through): solve for the
    # Chebyshev centre instead -- maximise r s.t. n.x + r <= d.
    try:
        from scipy.optimize import linprog
        a_ub = np.hstack([-arr[:, :3], -np.ones((len(arr), 1))])
        b_ub = arr[:, 3]
        res = linprog(c=[0.0, 0.0, 0.0, -1.0], A_ub=a_ub, b_ub=b_ub,
                      bounds=[(None, None)] * 3 + [(0, None)], method="highs")
        if res.status == 0 and res.x is not None and res.x[3] > 1e-9:
            return np.asarray(res.x[:3], dtype=float)
    except Exception:
        return None
    return None


def _solid_volume(sides) -> float:
    """Volume of the brush described by `sides`.

    A VMF brush *is* the intersection of its sides' half-spaces, so that
    intersection is the shape -- and the only definition of its volume that is
    independent of how the emitting code happened to chop its faces up.

    Two earlier implementations of this function were wrong, and both were
    caught by tests/fuzz_roundtrip.py rather than by inspection:

      v1 summed a signed tetrahedron per side, ``dot(p1, cross(p2, p3)) / 3``.
         That assumes each ``side`` spans a whole face as a quad.  The forward
         emitter triangulates, so one face arrives as several sides: the same
         prism measured 1344 HU3 as 20 sides and 501 HU3 as 8 merged sides.
      v2 used the convex hull of the side POINTS.  A helper may emit a face as
         a triangle whose vertices poke outside the clipped solid, so the hull
         of the points over-estimates: `wedge((1025 2 3) (1028 8 5) "s")`
         measured 30 HU3 by hull-of-points and 36 HU3 for its own faithful
         re-emission, while its true volume is 18 HU3 both times.

    Rejecting a false alarm costs a few minutes; believing one costs a wrong
    conclusion about the code, so this now computes the intersection directly.
    """
    pts = []
    for side in sides:
        trio = _side_points(side)
        if trio is not None:
            pts.extend(trio)
    if len(pts) < 4:
        return 0.0
    pts = np.asarray(pts, dtype=float)
    try:
        from scipy.spatial import ConvexHull, HalfspaceIntersection
    except ImportError:  # pragma: no cover - scipy is a project dependency
        return _legacy_solid_volume(sides)

    interior = _interior_point(sides, pts)
    if interior is None:
        return 0.0
    rows = _outward_halfspaces(sides, interior)
    if len(rows) < 4:
        return 0.0
    try:
        hs = HalfspaceIntersection(np.asarray(rows), interior)
        verts = hs.intersections
        if len(verts) < 4:
            return 0.0
        return float(ConvexHull(verts).volume)
    except Exception:
        # QhullError on a degenerate/unbounded set: treat as no volume rather
        # than inventing a number.
        return 0.0


def _legacy_solid_volume(sides) -> float:
    """Pre-Bugfix signed-tetrahedron sum. Wrong for triangulated brushes."""
    total = 0.0
    for side in sides:
        trio = _side_points(side)
        if trio is None:
            continue
        p1, p2, p3 = (np.asarray(p, dtype=float) for p in trio)
        total += float(np.dot(p1, np.cross(p2, p3))) / 3.0
    return abs(total)


def collect_solids(path_or_text: str, is_path: bool = True):
    """Return list of (aabb_min, aabb_max, materials_by_normal, volume) for all solids.

    `is_path=False` takes VMF text directly, which lets the Phase 2 fuzzer
    (`tests/fuzz_roundtrip.py`) reuse this oracle in-process instead of writing
    two temporary files per iteration.
    """
    solids = vmf_mesh.parse_vmf(path_or_text, is_path=is_path)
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


def collect_entities(path_or_text: str, is_path: bool = True):
    """Return list of (classname, origin, targetname) for all entities.

    Filters out `func_detail` — per the design doc, these are compiler hints
    that unwrap to top-level brushes with `func = detail` attribute, so they
    disappear on round-trip (which is expected behavior, not a regression).
    """
    text = (Path(path_or_text).read_text(encoding='utf-8', errors='replace')
            if is_path else path_or_text)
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


# ---------------------------------------------------------------------------
# Attribute fidelity
#
# The geometry comparison above cannot see a lost face attribute: a map whose
# displacements are all flattened, whose UVs default and whose lightmaps are
# reset still has the same half-spaces, the same materials and the same
# volume.  These collectors compare what actually got written, so a silent
# attribute loss fails loudly instead of looking like a clean round-trip.
# ---------------------------------------------------------------------------

# Keys that cannot be compared across a recompile:
#   id/hammerid  — editor-assigned, regenerated.
#   sides        — a list of brush *side ids* (info_overlay, env_cubemap); the
#                  ids are reallocated by the emitter, so the numbers differ
#                  even when every referenced face is correct.
_VOLATILE_ENTITY_KEYS = frozenset({"id", "hammerid", "sides"})


def _norm_value(value) -> str:
    """Normalise a keyvalue for comparison: numbers to 0.01, else text.

    The forward emitter writes coordinates with 6 significant digits, so
    `1191.3199` comes back as `1191.32` — a formatting round-off, not a
    fidelity loss.  Comparing at 0.01 HU keeps that quiet while still catching
    a dropped or altered keyvalue.
    """
    s = str(value).strip()
    parts = s.split()
    try:
        return " ".join(f"{float(t) + 0.0:.2f}" for t in parts)
    except ValueError:
        return s


def _norm_numbers(value) -> str:
    """Normalise a numeric string so `[1 0 0 0] 0.25` == `[ 1 0 0 0 ] 0.2500`."""
    import re
    nums = re.findall(r'-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?', str(value))
    return " ".join(f"{float(x):.4g}" for x in nums)


def _iter_solid_kv(root):
    """Yield each solid's keyvalue dict, world solids first.

    `solid` is normally a list of (kv, child_names) pairs, but an entity that
    happens to have a *keyvalue* called `solid` also lands under that key, as a
    string — hence the type guards.
    """
    blocks = list(root.get("world", [])) + list(root.get("entity", []))
    for block in blocks:
        if not isinstance(block, dict):
            continue
        entries = block.get("solid")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            kv = entry[0] if isinstance(entry, tuple) else entry
            if isinstance(kv, dict):
                yield kv


def _disp_signature(side_kv) -> tuple:
    """A compact fingerprint of a side's dispinfo block.

    (power, surface count, vertex count, nonzero count, sum|dist|, max|dist|,
    sum(alphas)).  A flattened displacement changes every one of the last
    four; a reordered grid changes the sums.  Exact per-vertex equality is not
    required because the forward emitter may legitimately re-emit rows with
    different float formatting.
    """
    entries = side_kv.get("dispinfo")
    if not entries:
        return ()
    dk = entries[0][0] if isinstance(entries[0], tuple) else entries[0]
    if not isinstance(dk, dict):
        return ()
    power = int(float(dk.get("power", "3")))
    grid_n = (1 << power) + 1

    def rows(name):
        block = dk.get(name)
        if not block:
            return []
        blk = block[0][0] if isinstance(block[0], tuple) else block[0]
        if not isinstance(blk, dict):
            return []
        return [blk.get(f"row{i}", "") for i in range(grid_n)]

    dist = [float(v) for r in rows("distances") for v in r.split()]
    alpha = [float(v) for r in rows("alphas") for v in r.split()]
    nz = sum(1 for v in dist if abs(v) != 0.0)
    return (power, grid_n * grid_n, nz,
            round(sum(abs(v) for v in dist), 2),
            round(max((abs(v) for v in dist), default=0.0), 2),
            round(sum(alpha), 1))


def collect_side_signatures(path_or_text: str, is_path: bool = True) -> list:
    """Every side's (material, uaxis, vaxis, lightmapscale, disp signature)."""
    text = (Path(path_or_text).read_text(encoding="utf-8", errors="replace")
            if is_path else path_or_text)
    root = vmf_mesh._parse_root(text)
    out = []
    for solid_kv in _iter_solid_kv(root):
        for entry in solid_kv.get("side", []):
            side_kv = entry[0] if isinstance(entry, tuple) else entry
            if not isinstance(side_kv, dict):
                continue
            out.append((
                side_kv.get("material", ""),
                _norm_numbers(side_kv.get("uaxis", "")),
                _norm_numbers(side_kv.get("vaxis", "")),
                _norm_numbers(side_kv.get("lightmapscale", "16")),
                _disp_signature(side_kv),
            ))
    return sorted(out)


def collect_entity_signatures(path_or_text: str, is_path: bool = True) -> list:
    """Every entity's (classname, sorted meaningful keyvalues).

    Keys whose value is `0` or empty are skipped: those are the engine
    defaults, and the forward emitter legitimately omits them.  Anything that
    carries information (a target, a model, a message, a colour, a non-zero
    flag) must survive verbatim.
    """
    text = (Path(path_or_text).read_text(encoding="utf-8", errors="replace")
            if is_path else path_or_text)
    root = vmf_mesh._parse_root(text)
    out = []
    for ent in root.get("entity", []):
        if not isinstance(ent, dict):
            continue
        cls = ent.get("classname", "")
        if cls == "func_detail":
            continue          # unwrapped by design
        kvs = tuple(sorted(
            (k, _norm_value(v)) for k, v in ent.items()
            if not isinstance(v, list)
            and k not in _VOLATILE_ENTITY_KEYS
            and _norm_value(v) not in ("", "0.00")
        ))
        out.append((cls, kvs))
    return sorted(out)


def disp_totals(path_or_text: str, is_path: bool = True) -> dict:
    """Aggregate displacement statistics — the terrain-fidelity metric."""
    sigs = [s[4] for s in collect_side_signatures(path_or_text, is_path=is_path) if s[4]]
    return {
        "surfaces": len(sigs),
        "vertices": sum(s[1] for s in sigs),
        "nonzero": sum(s[2] for s in sigs),
        "sum_abs": round(sum(s[3] for s in sigs), 1),
        "max_abs": max((s[4] for s in sigs), default=0.0),
    }


def _multiset_diff(a: list, b: list, label: str) -> tuple:
    """Return (ok, message) for two sorted multidimensional signature lists."""
    from collections import Counter
    ca, cb = Counter(a), Counter(b)
    only_a = list((ca - cb).elements())
    only_b = list((cb - ca).elements())
    if not only_a and not only_b:
        return True, (f"[PASS] {label} match" +
                      (f" ({len(a)} entries)" if a else " (none in either file)"))
    msg = [f"[FAIL] {label} differ: {len(only_a)} only in A, {len(only_b)} only in B"]
    for item in only_a[:3]:
        msg.append(f"  only in A: {item}")
    for item in only_b[:3]:
        msg.append(f"  only in B: {item}")
    return False, "\n".join(msg)


def compare_attributes(a_path: str, b_path: str) -> list:
    """Compare per-side and per-entity attributes between two VMFs.

    Returns a list of (ok, message) pairs.  Keeping this separate from main()
    lets tests and the real-map harness reuse the same judgement.
    """
    results = []
    results.append(_multiset_diff(collect_side_signatures(a_path),
                                  collect_side_signatures(b_path),
                                  "Side attributes (material/uv/lightmap/disp)"))
    results.append(_multiset_diff(collect_entity_signatures(a_path),
                                  collect_entity_signatures(b_path),
                                  "Entity keyvalues"))
    return results


def fmt_pt(p, eps=0.5):
    """Round to grid for stable display."""
    return tuple(round(v / eps) * eps for v in p)


def aabbs_match(a: list, b: list, eps: float = 1.0) -> bool:
    """True if two lists of 6-tuples (min + max) agree within *eps*.

    Comparison used to bucket each coordinate to the nearest eps.  That is
    discontinuous: two solids 0.001 HU apart can land in different buckets
    whenever a bound sits on a .5 boundary, so a geometrically identical
    conversion was reported as different.  Comparing the coordinates
    directly is what "within epsilon" was always meant to mean.
    """
    if len(a) != len(b):
        return False

    def _order_key(aabb):
        # Sort on a canonical form: a -7e-14 coordinate reorders the list
        # against a 0.0 one even though the solids are identical.
        return tuple(0.0 if abs(v) < 1e-6 else v for v in aabb)

    for aa, bb in zip(sorted(a, key=_order_key), sorted(b, key=_order_key)):
        if any(abs(x - y) > eps for x, y in zip(aa, bb)):
            return False
    return True


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    strict = "--strict" in sys.argv
    if len(args) < 2:
        print(__doc__)
        sys.exit(1)
    a_path, b_path = args[0], args[1]
    failures = []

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

    # Compare solid AABBs within a real tolerance.
    eps = 1.0
    a_raw = [tuple(s[0]) + tuple(s[1]) for s in a_solids]
    b_raw = [tuple(s[0]) + tuple(s[1]) for s in b_solids]
    a_aabbs = sorted([fmt_pt(s[0], eps) + fmt_pt(s[1], eps) for s in a_solids])
    b_aabbs = sorted([fmt_pt(s[0], eps) + fmt_pt(s[1], eps) for s in b_solids])

    if aabbs_match(a_raw, b_raw, eps):
        print(f"\n[PASS] Solid AABBs match ({len(a_aabbs)} solids, eps={eps} HU)")
    else:
        print(f"\n[FAIL] Solid AABBs differ")
        failures.append("solids")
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
        failures.append("entities")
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
        failures.append("volume")
        reasons = []
        if vol_diff >= vol_tol:
            reasons.append(f"volume A={a_total_vol:.1f} vs B={b_total_vol:.1f} (diff={vol_diff:.1f})")
        if not union_match:
            reasons.append(f"union AABB A={a_union_min}->{a_union_max} vs B={b_union_min}->{b_union_max}")
        print(f"[FAIL] Decomposition-insensitive mismatch: {'; '.join(reasons)}")

    # Attribute fidelity: what geometry comparison cannot see.
    print()
    for ok, message in compare_attributes(a_path, b_path):
        print(message)
        if not ok:
            failures.append("attributes")

    a_disp = disp_totals(a_path)
    b_disp = disp_totals(b_path)
    same_disp = (a_disp["surfaces"] == b_disp["surfaces"]
                 and a_disp["vertices"] == b_disp["vertices"]
                 and abs(a_disp["sum_abs"] - b_disp["sum_abs"])
                 <= max(1.0, 0.001 * a_disp["sum_abs"]))
    if same_disp:
        print(f"[PASS] Displacement data matches ({a_disp['surfaces']} surfaces, "
              f"{a_disp['vertices']} verts, sum|dist|={a_disp['sum_abs']})")
    else:
        print(f"[FAIL] Displacement data lost: A={a_disp} B={b_disp}")
        failures.append("displacements")

    if strict and failures:
        sys.exit(1)


if __name__ == '__main__':
    main()
