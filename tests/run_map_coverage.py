#!/usr/bin/env python3
"""Recognition + displacement coverage over a folder of decompiled .vmf maps.

For every map this reports:

  * solids processed, helper breakdown and coverage (recognised vs `raw`)
  * how many `dispinfo` surfaces the source has and how many `displacement`
    blocks the .vmdsl contains, plus the vertex counts of both
  * whether the per-vertex distance grids survived (surfaces AND vertices)

Example:
    python tests/run_map_coverage.py \
        --dir "D:/maps/decompiled tf2 maps" \
        --maps arena_byre_d,arena_nucleus_d \
        --out tests/out/coverage/vmdsl --csv tests/out/coverage/vmdsl.csv

The old (pre-Phase-5) build can be measured from a git worktree by running
this same script with that worktree's interpreter; `--tag` labels the CSV.
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
import time
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _TESTS_DIR.parent
_SRC_DIR = _REPO_ROOT
for _p in (str(_SRC_DIR), str(_SRC_DIR / "preview")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import mapdsl.reverse.converter as v
from mapdsl.console_compat import enable_utf8_console

enable_utf8_console()


# ---------------------------------------------------------------------------
# Displacement accounting (text level, so nothing is re-rounded)
# ---------------------------------------------------------------------------

_VMDSL_ROW_RE = re.compile(r'^row(\d+)\s*=\s*(.*)$')
_ROW_RE = re.compile(r'"?row(\d+)"?\s+"(.*?)"\s*$')
_DISPINFO_RE = re.compile(r'^\s*dispinfo\s*$')
_KEY_RE = re.compile(r'^\s*"?(normals|distances|alphas|triangle_tags|offsets|'
                     r'offset_normals)"?\s*$')


def source_displacements(vmf_text: str) -> tuple[int, int]:
    """Return (surfaces, distance vertices) for the source VMF.

    Counts `dispinfo` blocks and sums the values in their `distances` grids.
    Keys are quoted in Hammer output and bare in VMEX output, so both forms
    are accepted.
    """
    surfaces = 0
    verts = 0
    in_dist = False
    for line in vmf_text.splitlines():
        if _DISPINFO_RE.match(line):
            surfaces += 1
            continue
        if _KEY_RE.match(line):
            in_dist = line.strip().strip('"') == 'distances'
            continue
        if in_dist:
            if line.strip() == '}':
                in_dist = False
                continue
            m = _ROW_RE.match(line.strip())
            if m:
                verts += len(m.group(2).split())
    return surfaces, verts


def dsl_displacements(vmdsl_text: str) -> tuple[int, int]:
    """Return (blocks, distance vertices) for converted MapDSL text.

    Tracks brace depth so the `}` that closes a `normals`/`alphas` sub-block
    is not mistaken for the end of the displacement block itself.
    """
    blocks = 0
    verts = 0
    in_block = False
    in_dist = False
    depth = 0
    dist_depth = 0
    for line in vmdsl_text.splitlines():
        s = line.strip()
        if not in_block:
            if s.startswith('displacement "') and s.endswith('{'):
                blocks += 1
                in_block = True
                in_dist = False
                depth = 1
            continue
        if not in_dist and s.startswith('distances'):
            in_dist = True
            dist_depth = depth + 1          # brace level of the rows
        elif in_dist and depth == dist_depth:
            m = _VMDSL_ROW_RE.match(s)
            if m:
                verts += len(m.group(2).split())
        depth += s.count('{') - s.count('}')
        if in_dist and depth < dist_depth:
            in_dist = False
        if depth <= 0:
            in_block = False
            in_dist = False
    return blocks, verts


# ---------------------------------------------------------------------------
# Conversion + reporting
# ---------------------------------------------------------------------------

def _stats_from_output(text: str) -> dict:
    stats: dict[str, int] = {}
    for line in text.splitlines():
        if 'Helper stats:' not in line:
            continue
        for part in line.split('Helper stats:')[1].split(','):
            if '=' not in part:
                continue
            key, val = part.split('=', 1)
            try:
                stats[key.strip()] = int(val.strip())
            except ValueError:
                pass
    return stats


def analyze(vmf_path: Path, out_dir: Path | None) -> dict:
    name = vmf_path.stem
    text = vmf_path.read_text(encoding='utf-8', errors='replace')
    src_surfaces, src_verts = source_displacements(text)

    t0 = time.time()
    try:
        result = v.convert_vmf_text(text, phase=6)
    except Exception as exc:                    # keep going on a bad map
        return {'map': name, 'error': f'{type(exc).__name__}: {exc}',
                'seconds': time.time() - t0}
    elapsed = time.time() - t0

    stats = _stats_from_output(result)
    total = sum(stats.values())
    raw = stats.get('raw', 0)
    recognized = total - raw
    coverage = 100.0 * recognized / total if total else 0.0

    conv_surfaces, conv_verts = dsl_displacements(result)
    disp_pass = (src_surfaces, src_verts) == (conv_surfaces, conv_verts)

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f'{name}.vmdsl').write_text(result, encoding='utf-8')

    return {
        'map': name,
        'solids': total,
        'recognized': recognized,
        'raw': raw,
        'coverage': coverage,
        'src_disp': src_surfaces,
        'conv_disp': conv_surfaces,
        'src_verts': src_verts,
        'conv_verts': conv_verts,
        'disp_pass': disp_pass,
        'seconds': elapsed,
        'stats': stats,
    }


def _print_row(r: dict) -> None:
    if 'error' in r:
        print(f"  {r['map']:<34s} ERROR: {r['error']}")
        return
    disp = ('OK' if r['disp_pass']
            else f"LOST {r['src_disp']}->{r['conv_disp']} surf, "
                 f"{r['src_verts']}->{r['conv_verts']} verts")
    print(f"  {r['map']:<34s} {r['solids']:>6,} solids "
          f"{r['coverage']:>6.1f}%  raw={r['raw']:<5,} "
          f"disp {r['conv_disp']:>4}/{r['src_disp']:<4} {disp:<28s} "
          f"{r['seconds']:6.1f}s")


def main() -> int:
    ap = argparse.ArgumentParser(
        description='Recognition + displacement coverage over .vmf files.')
    ap.add_argument('--dir', required=True, help='Directory of .vmf maps')
    ap.add_argument('--maps', default='',
                    help='Comma-separated stems to run (default: every .vmf)')
    ap.add_argument('--limit', type=int, default=0,
                    help='Only the first N maps after filtering')
    ap.add_argument('--out', default='',
                    help='Directory for the converted .vmdsl (default: none)')
    ap.add_argument('--csv', default='',
                    help='Write per-map results as CSV here')
    ap.add_argument('--tag', default='',
                    help='Build label recorded in the CSV (e.g. phase4)')
    args = ap.parse_args()

    map_dir = Path(args.dir)
    if not map_dir.is_dir():
        print(f'error: not a directory: {map_dir}', file=sys.stderr)
        return 2

    if args.maps:
        wanted = {m.strip() for m in args.maps.split(',') if m.strip()}
        paths = sorted(p for p in map_dir.glob('*.vmf') if p.stem in wanted)
        missing = wanted - {p.stem for p in paths}
        if missing:
            print(f'warning: not found: {", ".join(sorted(missing))}',
                  file=sys.stderr)
    else:
        paths = sorted(map_dir.glob('*.vmf'))
    if args.limit:
        paths = paths[:args.limit]
    if not paths:
        print('error: no .vmf files matched', file=sys.stderr)
        return 2

    out_dir = Path(args.out) if args.out else None
    print(f'Coverage run over {len(paths)} map(s) in {map_dir}')
    print(f'{"map":<36s} {"solids":>11s} {"cover":>7s}  {"raw":<9s} '
          f'{"displacements":<9s} {"result":<28s} {"time":>7s}')
    print('-' * 110)

    results = []
    for path in paths:
        r = analyze(path, out_dir)
        results.append(r)
        _print_row(r)

    ok = [r for r in results if 'error' not in r]
    if ok:
        total_solids = sum(r['solids'] for r in ok)
        total_raw = sum(r['raw'] for r in ok)
        cov = 100.0 * (total_solids - total_raw) / total_solids if total_solids else 0.0
        disp_maps = sum(1 for r in ok if r['src_disp'])
        disp_ok = sum(1 for r in ok if r['src_disp'] and r['disp_pass'])
        print('-' * 110)
        print(f'  TOTAL {total_solids:,} solids, {cov:.1f}% coverage, '
              f'raw={total_raw:,}; displacements preserved on '
              f'{disp_ok}/{disp_maps} maps with terrain')
        print(f'  Time: {sum(r["seconds"] for r in ok):.1f}s')

    if args.csv:
        rows = [{k: r.get(k, '') for k in
                 ('map', 'solids', 'recognized', 'raw', 'coverage',
                  'src_disp', 'conv_disp', 'src_verts', 'conv_verts',
                  'disp_pass', 'seconds')} | {'tag': args.tag, 'error': r.get('error', '')}
                for r in results]
        csv_path = Path(args.csv)
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with csv_path.open('w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        print(f'  CSV: {csv_path}')

    return 0 if all('error' not in r for r in results) else 1


if __name__ == '__main__':
    sys.exit(main())
