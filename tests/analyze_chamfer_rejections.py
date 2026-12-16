#!/usr/bin/env python3
"""Classify the chamfer candidates the self-validation guard rejects.

For every world solid the chamfer recognizer claims, rebuild the candidate VMF
and compare it with the original solid: which gate fails (AABB, volume, plane
set), how many faces the solid has, and whether the claim was the bevel/edge
form or the clip form.  The aggregate is what tells you whether this is one
shape family or many.

Usage:
    python tests/analyze_chamfer_rejections.py <map.vmf> [--limit N]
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
from mapdsl.backend.emitter import emit_vmf  # noqa: E402
from mapdsl.frontend.parser import parse  # noqa: E402
from mapdsl.reverse.chamfer_recognition import recognize_chamfer  # noqa: E402
from mapdsl.reverse.roundtrip_check import _solid_volume  # noqa: E402


def _candidate_solid(text: str):
    ast = parse('mapversion = "1"\ngrid = "1"\n' + text)
    if getattr(ast, "errors", None):
        return None
    from mapdsl.preview.vmf_mesh import parse_vmf
    brushes = parse_vmf(emit_vmf(ast), is_path=False)
    return brushes[0] if len(brushes) == 1 else None


def classify(solid, rec, text):
    hs_o = v._halfspace_set(solid.sides)
    cand = _candidate_solid(text)
    if cand is None:
        return "unparseable", {}
    hs_c = v._halfspace_set(cand.sides)
    aabb_ok = v._aabb_matches(solid.sides, cand.sides)
    vol_o = _solid_volume(solid.sides)
    vol_c = _solid_volume(cand.sides)
    vol_ok = (abs(vol_o - vol_c) <= max(1.0, 0.01 * max(vol_o, vol_c)))
    if not aabb_ok:
        reason = "aabb"
    elif not vol_ok:
        reason = "volume"
    elif hs_o != hs_c:
        reason = "planes"
    else:
        reason = "ok"
    missing = len(hs_o - hs_c)
    extra = len(hs_c - hs_o)
    return reason, {
        "faces": len(v._group_sides_into_faces(solid.sides)),
        "vol_err": (abs(vol_o - vol_c) / max(vol_o, 1.0)),
        "missing": missing, "extra": extra,
        "bevel": bool(getattr(rec, "is_bevel", False)),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("map")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    path = Path(args.map)
    doc = v._parse_vmf_document_rich(path.read_text(encoding="utf-8", errors="replace"))
    emitter = v.MapDSLEmitter(phase=6)
    by_reason = collections.Counter()
    by_faces = collections.Counter()
    by_form = collections.Counter()
    plane_delta = collections.Counter()
    examples = []
    checked = 0
    for solid in doc.world_solids:
        rec = recognize_chamfer(solid)
        if rec is None:
            continue
        name = f"world_{solid.solid_id}"
        text = emitter._emit_chamfer(solid, rec, name, "", is_detail=False)
        text = emitter._maybe_texture_overrides(text, True, "chamfer", solid)
        if emitter._recognition_is_faithful(solid, text):
            by_reason["accepted"] += 1
            continue
        reason, info = classify(solid, rec, text)
        checked += 1
        by_reason[reason] += 1
        by_faces[info.get("faces")] += 1
        by_form["bevel" if info.get("bevel") else "clip"] += 1
        plane_delta[(info.get("missing"), info.get("extra"))] += 1
        if len(examples) < 8:
            examples.append((name, reason, info))
        if args.limit and checked >= args.limit:
            break

    print(f"\n{path.name}: {checked} rejected chamfer candidates")
    print("by reason: ", dict(by_reason))
    print("by form:   ", dict(by_form))
    print("by faces:  ", dict(sorted(by_faces.items(), key=lambda kv: -(kv[1]))))
    print("plane delta (missing, extra):", dict(plane_delta.most_common(10)))
    print("examples:")
    for name, reason, info in examples:
        print(f"  {name}: {reason} {info}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
