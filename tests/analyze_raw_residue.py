#!/usr/bin/env python3
"""Characterize the solids that fall back to raw on a real map.

For each raw world solid: how many logical faces, how many are axis-aligned,
size, volume, material, and whether it was guard-rejected or simply never
claimed.  The aggregate is what tells you which shape family to attack.

Usage:
    python tests/analyze_raw_residue.py <map.vmf> [--top N]
"""
from __future__ import annotations

import argparse
import collections
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from mapdsl.console_compat import enable_utf8_console  # noqa: E402

enable_utf8_console()

import mapdsl.reverse.converter as v  # noqa: E402
from mapdsl.reverse.roundtrip_check import _solid_volume  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("map")
    ap.add_argument("--top", type=int, default=15)
    args = ap.parse_args()

    path = Path(args.map)
    doc = v._parse_vmf_document_rich(path.read_text(encoding="utf-8", errors="replace"))
    emitter = v.MapDSLEmitter(phase=6)
    emitter.emit_document(doc)

    rejected = {name for name, _kind in emitter.rejected_candidates}
    solids = {f"world_{s.solid_id}": s for s in doc.world_solids}
    raw = [name for name, ok in emitter.recognition_map.items() if not ok]
    raw_world = [n for n in raw if n in solids]

    groups: collections.Counter = collections.Counter()
    sizes: collections.Counter = collections.Counter()
    mats: collections.Counter = collections.Counter()
    reasons: collections.Counter = collections.Counter()
    examples = []

    for name in raw_world:
        solid = solids[name]
        faces = v._group_sides_into_faces(solid.sides)
        n_axis = sum(1 for f in faces if v._axis_of_normal(f.normal) is not None)
        materials = collections.Counter(s.material for s in solid.sides)
        mat = materials.most_common(1)[0][0] if materials else ""
        pts = [p for s in solid.sides for p in (s.p1, s.p2, s.p3)]
        xs = [float(p[0]) for p in pts]
        ys = [float(p[1]) for p in pts]
        zs = [float(p[2]) for p in pts]
        dims = (max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))
        try:
            vol = _solid_volume(solid.sides)
        except Exception:
            vol = 0.0
        groups[(len(faces), n_axis)] += 1
        sizes["tiny" if vol < 512 else "small" if vol < 8192
              else "medium" if vol < 65536 else "large"] += 1
        mats[mat] += 1
        reasons["guard-rejected" if name in rejected else "no claim"] += 1
        if len(examples) < args.top:
            examples.append((name, len(faces), n_axis, tuple(round(d, 1) for d in dims),
                             round(vol, 1), mat))

    print(f"\n{path.name}: {len(raw_world)} raw world solids "
          f"of {len(doc.world_solids)}")
    print(f"reasons: {dict(reasons)}")
    print(f"size buckets: {dict(sizes)}")
    print(f"\nfaces/axis-aligned (faces, n_axis) -> count:")
    for (nfaces, naxis), n in groups.most_common(args.top):
        print(f"  ({nfaces:3d} faces, {naxis:3d} axis)  {n}")
    print(f"\ntop materials:")
    for mat, n in mats.most_common(args.top):
        print(f"  {n:5d}  {mat}")
    print(f"\nexamples:")
    for name, nf, na, dims, vol, mat in examples:
        print(f"  {name}: {nf} faces ({na} axis) dims={dims} vol={vol} {mat}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
