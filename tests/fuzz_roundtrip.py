#!/usr/bin/env python3
"""Seeded round-trip fuzzer — ROADMAP.md Phase 2.

Generates random brush soups in MapDSL, runs the whole pipeline

    compile  ->  reverse  ->  recompile

**in-process** (subprocess startup would dominate the runtime), and compares the
first and last VMF with the Phase 0 oracle (`mapdsl/reverse/roundtrip_check.py`).

Why this exists
---------------
`tests/run_tests.py` is a hand-written matrix, so it can only cover shapes
somebody already thought to enumerate.  Before Phase 1 that matrix reported 43%
and the story looked like "recognition is immature"; the truth was that
recognizers were *confidently wrong* about geometry.  This fuzzer explores the
parameter space nobody enumerated -- including shear magnitudes and rotation
angles that are not multiples of 15 degrees, which is precisely where the
brute-force shear recognizers fall over.

Output
------
Every violation is reported with
  * the seed that produced it (and the iteration index inside that seed),
  * a **severity**: the relative volume error, so "how wrong" is a number and
    not just a boolean,
  * a minimized repro written to `tests/fuzz_failures/`.

Usage
-----
    python tests/fuzz_roundtrip.py                     # 200 iterations
    python tests/fuzz_roundtrip.py --iters 2000
    python tests/fuzz_roundtrip.py --seed 12345 --iters 1
    python tests/fuzz_roundtrip.py --replay tests/fuzz_failures/<name>.vmdsl
    python tests/fuzz_roundtrip.py --selftest          # generator sanity only
    python tests/fuzz_roundtrip.py --weights shear=4,box=1
    python tests/fuzz_roundtrip.py --quiet             # summary only

Exit status is non-zero when any iteration violates the round-trip, or when the
generator emits MapDSL that does not compile (a harness bug, reported loudly
rather than skipped).
"""
from __future__ import annotations

import argparse
import math
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
SRC_DIR = REPO_ROOT
for _p in (str(SRC_DIR), str(SRC_DIR / "preview")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mapdsl.console_compat import enable_utf8_console  # noqa: E402

enable_utf8_console()

from mapdsl.frontend.parser import parse  # noqa: E402
from mapdsl.backend.emitter import emit_vmf  # noqa: E402
import mapdsl.reverse.converter as v2m  # noqa: E402
import mapdsl.reverse.roundtrip_check as oracle  # noqa: E402

FAILURES_DIR = TESTS_DIR / "fuzz_failures"

PARENT_MATERIAL = "dev/dev_measurewall01a"
MATERIALS = [
    "dev/dev_measurewall01a",
    "concrete/concretefloor023a",
    "metal/metalwall004a",
    "tools/toolsnodraw",
]

# The reverse converter snaps recovered geometry to 0.25 HU (see the `_snap`
# helpers in box_recognition.py), so a faithful round-trip is not bit-exact.
# These thresholds separate "snapping noise" from "different shape";
# `--tolerance` scales both.
DEFAULT_VOL_TOL = 0.01     # 1% of total volume
DEFAULT_HULL_TOL = 1.0     # HU on the union AABB

# How often each shape family is generated.  `shear`/`shear_rot` are the
# interesting-but-expensive half of the space (the shear recognizers brute-force
# a rotation search), so the mix is a parameter rather than a pretence that the
# hard cases are free.
DEFAULT_WEIGHTS = {
    "box": 2.0,
    "cube": 1.0,
    "wedge": 1.0,
    "cylinder": 1.0,
    "prism": 0.5,
    "angled_wall": 1.0,
    "bevel": 0.5,
    "shear": 2.0,
    "shear_rot": 1.0,
    "transform": 0.5,
}

WEDGE_DIRS = ["n", "s", "e", "w"]
AXES = ["x", "y", "z"]


def _grid_val(rng: random.Random, grid: int, lo: int, hi: int) -> int:
    """A coordinate on a `grid`-spaced lattice inside [lo, hi]."""
    return rng.randrange(lo // grid, hi // grid + 1) * grid


def _num(v: float) -> str:
    """Format a float compactly and deterministically (no '-0.0')."""
    if abs(v) < 1e-9:
        return "0"
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return f"{v:.4f}".rstrip("0").rstrip(".")


def _vec(vals) -> str:
    return "(" + " ".join(_num(v) for v in vals) + ")"


def _render_block(spec: "Spec", params: list[tuple[str, str]]) -> str:
    """Render a brush block from a shape spec and its optional parameters.

    Optional parameters are inserted *inside* the helper call's parentheses so
    the base call keeps exactly the argument form the hand-written fixtures use
    (which is what the parser is known to accept).
    """
    call = spec.call
    if params:
        assert call.endswith(")"), call
        call = call[:-1] + ", " + ", ".join(text for _, text in params) + ")"
    return f'brush "{spec.brush}" {{\n    {call}\n    mat = "{spec.mat}"\n}}\n'


@dataclass
class Spec:
    """One generated solid: its text plus enough to rebuild it minimized."""

    kind: str
    brush: str
    call: str
    mat: str
    grid: int
    block: str = ""
    optional: list[tuple[str, str]] = field(default_factory=list)
    verbatim: str = ""          # for multi-brush forms (shear(ref(...)))
    extra: dict = field(default_factory=dict)

    def rendered(self, optional: list[tuple[str, str]]) -> str:
        return _render_block(self, optional)

    def text(self) -> str:
        return self.verbatim or self.block

    def without_param(self, name: str) -> "Spec":
        optional = [(k, t) for (k, t) in self.optional if k != name]
        return Spec(self.kind, self.brush, self.call, self.mat, self.grid,
                    block=self.rendered(optional), optional=optional,
                    verbatim=self.verbatim, extra=self.extra)


def _box_bounds(rng: random.Random, grid: int, origin: tuple,
                span: int = 8) -> tuple[tuple, tuple]:
    mn = tuple(_grid_val(rng, grid, 0, span * grid) + origin[i] for i in range(3))
    dims = tuple(rng.choice([1, 2, 3, 4, 6, 8]) * grid for _ in range(3))
    return mn, tuple(mn[i] + dims[i] for i in range(3))


def _base(kind: str, brush: str, call: str, rng: random.Random,
          grid: int, origin: tuple) -> Spec:
    return Spec(kind, brush, call, rng.choice(MATERIALS), grid,
                extra={"origin": origin})


def _gen_box(rng, grid, origin, brush) -> Spec:
    mn, mx = _box_bounds(rng, grid, origin)
    return _base("box", brush, f"box({_vec(mn)} {_vec(mx)})", rng, grid, origin)


def _gen_cube(rng, grid, origin, brush) -> Spec:
    c = tuple(_grid_val(rng, grid, 0, 8 * grid) + origin[i] for i in range(3))
    size = rng.choice([1, 2, 4, 8]) * grid
    return _base("cube", brush, f"cube({_vec(c)} {size})", rng, grid, origin)


def _gen_wedge(rng, grid, origin, brush) -> Spec:
    mn, mx = _box_bounds(rng, grid, origin, span=6)
    d = rng.choice(WEDGE_DIRS)
    return _base("wedge", brush, f'wedge({_vec(mn)} {_vec(mx)} "{d}")',
                 rng, grid, origin)


def _gen_cylinder(rng, grid, origin, brush) -> Spec:
    c = tuple(_grid_val(rng, grid, 1, 8 * grid) + origin[i] for i in range(3))
    radius = rng.choice([1, 2, 3, 4, 6]) * grid
    height = rng.choice([2, 3, 4, 6]) * grid
    segs = rng.choice([6, 8, 12, 16])
    axis = rng.choice(AXES)
    return _base("cylinder", brush,
                 f'cylinder({_vec(c)} {radius} {height} {segs} "{axis}")',
                 rng, grid, origin)


def _gen_prism(rng, grid, origin, brush) -> Spec:
    n = rng.choice([3, 4, 5, 6, 8])
    cx = rng.randint(2, 6) * grid
    cy = rng.randint(2, 6) * grid
    r = rng.randint(1, 5) * grid
    phase = rng.random() * math.tau
    pts = []
    for i in range(n):
        a = phase + math.tau * i / n
        pts.append((round(cx + r * math.cos(a)), round(cy + r * math.sin(a))))
    pts_s = ", ".join(_vec(p) for p in pts)
    height = rng.choice([2, 3, 4]) * grid
    axis = rng.choice(AXES)
    return _base("prism", brush,
                 f'prism([{pts_s}], {height}, "{axis}")', rng, grid, origin)


def _gen_angled_wall(rng, grid, origin, brush) -> Spec:
    c = tuple(_grid_val(rng, grid, 2, 8 * grid) + origin[i] for i in range(3))
    dims = tuple(rng.choice([1, 2, 3, 4]) * grid for _ in range(3))
    angle = round(rng.choice([15, 30, 45, 60, -15, -30, -45, -60,
                              rng.uniform(-75, 75)]), 2)
    axis = rng.choice(AXES)
    return _base("angled_wall", brush,
                 f'angled_wall({_vec(c)} {_vec(dims)} {_num(angle)} "{axis}")',
                 rng, grid, origin)


def _gen_bevel(rng, grid, origin, brush) -> Spec:
    mn, mx = _box_bounds(rng, grid, origin, span=6)
    # A bevel edge is the intersection of two faces on DIFFERENT axes; the
    # helper raises on same-axis pairs ("top+bottom").
    axis_of = {"top": "z", "bottom": "z", "north": "y", "south": "y",
               "east": "x", "west": "x"}
    a = rng.choice(list(axis_of))
    b = rng.choice([f for f, ax in axis_of.items() if ax != axis_of[a]])
    amount = rng.choice([1, 2, 3, 4]) * grid
    return _base("bevel", brush,
                 f'bevel({_vec(mn)} {_vec(mx)} "{a}+{b}" {amount})',
                 rng, grid, origin)


def _gen_shear(rng, grid, origin, brush, allow_angle: bool) -> Spec:
    mn, mx = _box_bounds(rng, grid, origin)
    if rng.random() < 0.5:
        comps = [round(rng.uniform(-0.8, 0.8), 3) for _ in range(6)]
    else:
        # 3-parameter shorthand is (sxy, syx, szx): in-plane XY shear only.
        comps = [round(rng.uniform(-0.8, 0.8), 3) for _ in range(3)]
    spec = _base("shear" if not allow_angle else "shear_rot", brush,
                 f"box({_vec(mn)} {_vec(mx)})", rng, grid, origin)
    spec.optional.append(("shear", "shear=" + _vec(comps)))
    if allow_angle and rng.random() < 0.7:
        # Deliberately NOT restricted to multiples of 15 degrees: the existing
        # recognizer brute-forces those, so restricting the fuzzer to them
        # would hide the very bug it has to find.
        angles = tuple(round(rng.uniform(-60, 60), 2) for _ in range(3))
        spec.optional.append(("angle", "angle=" + _vec(angles)))
    spec.block = spec.rendered(spec.optional)
    return spec


def _gen_transform(rng, grid, origin, brush) -> Spec:
    """A `shear(ref("src"), ...)` top-level transform of a named brush."""
    mn, mx = _box_bounds(rng, grid, origin, span=6)
    comps = [round(rng.uniform(-0.8, 0.8), 3) for _ in range(6)]
    inner = (f'brush "{brush}" {{\n    box({_vec(mn)} {_vec(mx)})\n'
             f'    mat = "{PARENT_MATERIAL}"\n}}\n')
    outer = f'shear(ref("{brush}"), {", ".join(_num(c) for c in comps)})\n'
    spec = Spec("transform", brush, "", PARENT_MATERIAL, grid)
    spec.verbatim = inner + outer
    return spec


GENERATORS = {
    "box": _gen_box,
    "cube": _gen_cube,
    "wedge": _gen_wedge,
    "cylinder": _gen_cylinder,
    "prism": _gen_prism,
    "angled_wall": _gen_angled_wall,
    "bevel": _gen_bevel,
    "shear": lambda r, g, o, b: _gen_shear(r, g, o, b, allow_angle=False),
    "shear_rot": lambda r, g, o, b: _gen_shear(r, g, o, b, allow_angle=True),
    "transform": _gen_transform,
}


def generate(rng: random.Random, weights: dict[str, float]) -> tuple[str, list[Spec]]:
    """Generate one random map; returns (mapdsl_text, specs).

    Solids are laid out on a 512 HU pitch so they cannot touch, which keeps the
    comparison per-solid and the failure attributable to one shape.
    """
    grid = rng.choice([1, 2, 4, 8, 16])
    kinds = list(weights)
    weights_list = [weights[k] for k in kinds]
    n = rng.randint(1, 4)

    specs: list[Spec] = []
    for i in range(n):
        kind = rng.choices(kinds, weights=weights_list, k=1)[0]
        brush = f"b{i}" if kind != "transform" else f"src{i}"
        spec = GENERATORS[kind](rng, grid, (i * 512, 0, 0), brush)
        if not spec.block and not spec.verbatim:
            spec.block = spec.rendered(spec.optional)
        specs.append(spec)

    return rebuild(specs, grid), specs


def rebuild(specs: list[Spec], grid: int) -> str:
    """Build map text from a list of specs (a subset is still a valid map)."""
    body = "\n".join(s.text() for s in specs)
    return f'mapversion = "1"\ngrid = "{grid}"\n\n{body}'


# ---------------------------------------------------------------------------
# Pipeline + oracle
# ---------------------------------------------------------------------------

@dataclass
class Outcome:
    """What one fuzzed map did through the pipeline."""

    ok: bool = True
    stage: str = ""          # which stage failed ("" == passed)
    detail: str = ""
    severity: float = 0.0    # relative volume error (0 == identical geometry)
    hull_delta: float = 0.0  # HU
    solids_a: int = 0
    solids_b: int = 0
    helper_coverage: float = 0.0
    reverse_text: str = ""
    vmf_a: str = ""
    vmf_b: str = ""


def _compile(text: str) -> tuple[str | None, str]:
    """MapDSL text -> VMF text. Returns (vmf, error).

    A helper raising out of the parser is reported as an error rather than
    killing the run: on generated input it means the generator produced
    nonsense, and on hand-written input it is a finding either way.
    """
    try:
        ast = parse(text)
    except Exception as e:  # noqa: BLE001 - surfaced, never swallowed
        return None, f"CRASH {type(e).__name__}: {e}"
    errs = [e for e in getattr(ast, "errors", ())
            if getattr(e, "severity", "") == "error"]
    if errs:
        return None, "; ".join(getattr(e, "message", str(e)) for e in errs[:3])
    try:
        return emit_vmf(ast), ""
    except Exception as e:  # noqa: BLE001
        return None, f"EMIT CRASH {type(e).__name__}: {e}"


def _reverse(vmf_text: str, validate: bool = True) -> str:
    return v2m.convert_vmf_text(vmf_text, phase=6, validate_recognitions=validate)


def _hull(solids) -> tuple | None:
    if not solids:
        return None
    mn = tuple(min(s[0][i] for s in solids) for i in range(3))
    mx = tuple(max(s[1][i] for s in solids) for i in range(3))
    return mn + mx


def _helper_coverage(reverse_text: str) -> float:
    """Fraction of emitted solids that used a helper instead of `raw`."""
    total = raw = 0
    for line in reverse_text.splitlines():
        if "Helper stats:" in line:
            for part in line.split("Helper stats:")[1].split(","):
                if "=" in part:
                    k, _, val = part.partition("=")
                    try:
                        n = int(val.strip())
                    except ValueError:
                        continue
                    total += n
                    if k.strip() == "raw":
                        raw += n
    return 0.0 if not total else 100.0 * (total - raw) / total


def run_pipeline(text: str, tol_vol: float, tol_hull: float,
                 validate: bool = True) -> Outcome:
    """compile -> reverse -> recompile -> compare. Never raises on misbehaviour."""
    out = Outcome()

    vmf_a, err = _compile(text)
    if vmf_a is None:
        out.ok, out.stage, out.detail = False, "compile", err
        return out
    out.vmf_a = vmf_a

    try:
        rev = _reverse(vmf_a, validate=validate)
    except Exception as e:  # a crash in the converter is the worst kind of bug
        out.ok, out.stage = False, "reverse-crash"
        out.detail = f"{type(e).__name__}: {e}"
        return out
    out.reverse_text = rev
    out.helper_coverage = _helper_coverage(rev)

    vmf_b, err = _compile(rev)
    if vmf_b is None:
        out.ok, out.stage, out.detail = False, "reverse-unparseable", err
        return out
    out.vmf_b = vmf_b

    a = oracle.collect_solids(vmf_a, is_path=False)
    b = oracle.collect_solids(vmf_b, is_path=False)
    out.solids_a, out.solids_b = len(a), len(b)

    if not a and not b:
        out.ok, out.stage, out.detail = False, "empty", "no solids on either side"
        return out
    if len(a) != len(b):
        out.ok, out.stage = False, "solid-count"
        out.detail = f"{len(a)} solid(s) in, {len(b)} out"
        return out

    total_a = sum(s[3] for s in a)
    total_b = sum(s[3] for s in b)
    out.severity = abs(total_a - total_b) / max(total_a, total_b, 1.0)

    ha, hb = _hull(a), _hull(b)
    if ha is not None and hb is not None:
        out.hull_delta = max(abs(ha[i] - hb[i]) for i in range(6))

    if out.severity > tol_vol or out.hull_delta > tol_hull:
        out.ok, out.stage = False, "geometry"
        out.detail = (f"volume {total_a:.1f} -> {total_b:.1f} "
                      f"({100 * out.severity:.2f}%), hull delta {out.hull_delta:.2f} HU")
    return out


# ---------------------------------------------------------------------------
# Minimization
# ---------------------------------------------------------------------------

def minimize(specs: list[Spec], grid: int, tol_vol: float, tol_hull: float,
             validate: bool = True, budget: int = 500) -> tuple[str, Outcome]:
    """Greedily shrink a failing map while it keeps failing.

    Two reductions to a fixpoint: drop whole solids, then drop optional
    parameters off the survivors.  Neither can turn a passing map into a
    failing one, so whatever comes out is still a genuine repro.
    """
    calls = [0]

    def fails_on(subset: list[Spec]) -> tuple[bool, str, Outcome]:
        if not subset or calls[0] >= budget:
            return False, "", Outcome()
        calls[0] += 1
        text = rebuild(subset, grid)
        res = run_pipeline(text, tol_vol, tol_hull, validate=validate)
        return (not res.ok), text, res

    current = list(specs)
    best_text = rebuild(current, grid)
    _f, _t, best_res = fails_on(current)

    # 1) Drop solids.
    changed = True
    while changed and len(current) > 1:
        changed = False
        for i in range(len(current)):
            cand = current[:i] + current[i + 1:]
            if not cand:
                continue
            ok_fail, text, res = fails_on(cand)
            if ok_fail:
                current, best_text, best_res = cand, text, res
                changed = True
                break

    # 2) Drop optional parameters.
    changed = True
    while changed:
        changed = False
        for i, spec in enumerate(current):
            if not spec.optional:
                continue
            for name, _text in list(spec.optional):
                reduced = spec.without_param(name)
                cand = current[:i] + [reduced] + current[i + 1:]
                ok_fail, text, res = fails_on(cand)
                if ok_fail:
                    current, best_text, best_res = cand, text, res
                    changed = True
                    break
            if changed:
                break

    return best_text, best_res


def _slug(text: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in text).strip("_")[:60]


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

def _parse_weights(spec: str) -> dict[str, float]:
    if not spec:
        return dict(DEFAULT_WEIGHTS)
    w: dict[str, float] = {}
    for part in spec.split(","):
        name, _, val = part.partition("=")
        name = name.strip()
        if name not in DEFAULT_WEIGHTS:
            raise SystemExit(f"unknown shape family {name!r}; "
                             f"known: {', '.join(DEFAULT_WEIGHTS)}")
        w[name] = float(val) if val else 1.0
    # Families not named keep their defaults, so `--weights shear=9` boosts
    # shear without silently dropping everything else.
    for k, dv in DEFAULT_WEIGHTS.items():
        w.setdefault(k, dv)
    return w


def _grid_of(text: str) -> int:
    for line in text.splitlines():
        if line.strip().startswith("grid"):
            try:
                return int(line.split("=")[1].strip().strip('"'))
            except (IndexError, ValueError):
                return 1
    return 1


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=0,
                    help="master seed (default 0); iteration i uses seed*100003+i")
    ap.add_argument("--iters", type=int, default=200, help="iterations per seed")
    ap.add_argument("--weights", default="",
                    help="shape-mix override, e.g. shear=4,box=1")
    ap.add_argument("--tolerance", type=float, default=1.0,
                    help="multiplier on the volume/hull tolerances")
    ap.add_argument("--replay", default="",
                    help="run one .vmdsl file through the pipeline and report")
    ap.add_argument("--selftest", action="store_true",
                    help="only check that generated MapDSL compiles")
    ap.add_argument("--no-validate", action="store_true",
                    help="disable Phase 1 recognition validation (A/B runs)")
    ap.add_argument("--quiet", action="store_true", help="summary only")
    ap.add_argument("--no-minimize", action="store_true",
                    help="skip repro minimization (faster triage)")
    args = ap.parse_args(argv)

    tol_vol = DEFAULT_VOL_TOL * args.tolerance
    tol_hull = DEFAULT_HULL_TOL * args.tolerance
    validate = not args.no_validate

    if args.replay:
        text = Path(args.replay).read_text(encoding="utf-8")
        res = run_pipeline(text, tol_vol, tol_hull, validate=validate)
        grid = _grid_of(text)
        print(f"replay: {args.replay}  (grid={grid})")
        print(f"  stage={res.stage or 'PASS'}  {res.detail}")
        print(f"  solids {res.solids_a} -> {res.solids_b}  "
              f"severity={100 * res.severity:.2f}%  hull delta={res.hull_delta:.2f} HU")
        print(f"  helper coverage {res.helper_coverage:.1f}%")
        return 0 if res.ok else 1

    weights = _parse_weights(args.weights)

    if args.selftest:
        bad = 0
        n = max(args.iters, 200)
        families: dict[str, int] = {}
        helpers = 0
        for i in range(n):
            rng = random.Random(args.seed * 100003 + i)
            text, specs = generate(rng, weights)
            helpers += len(specs)
            for s in specs:
                families[s.kind] = families.get(s.kind, 0) + 1
            vmf, err = _compile(text)
            if vmf is None:
                bad += 1
                if bad <= 3:
                    print(f"generator produced invalid MapDSL (index {i}): {err}")
                    print(text)
        print(f"selftest: {n - bad}/{n} generated maps compile")
        # Phase 2 exit criterion: show that the generator actually REACHES the
        # interesting region of the space (shear, rotation) rather than only
        # emitting axis-aligned boxes, which would make a clean fuzz run
        # meaningless.
        print(f"generated solids: {helpers} "
              f"({helpers / max(n, 1):.1f} per map)")
        print("shape families:   "
              + ", ".join(f"{k}={v}" for k, v in sorted(families.items())))
        return 1 if bad else 0

    print("=== MapDSL round-trip fuzzer ===")
    print(f"seed={args.seed} iters={args.iters} tolerance={args.tolerance}x "
          f"(vol {100 * tol_vol:.2f}%, hull {tol_hull:.1f} HU)")
    print(f"validation={'on' if validate else 'off'}")
    print("weights: " + ", ".join(f"{k}={v}" for k, v in sorted(weights.items())))
    print()

    t0 = time.time()
    findings: list[tuple[int, str, Outcome, str]] = []
    invalid = 0
    n_pass = 0
    coverage_sum = 0.0
    worst = 0.0
    t_first: float | None = None

    for i in range(args.iters):
        rng = random.Random(args.seed * 100003 + i)
        text, specs = generate(rng, weights)
        grid = _grid_of(text)
        res = run_pipeline(text, tol_vol, tol_hull, validate=validate)
        coverage_sum += res.helper_coverage

        if res.stage == "compile":
            invalid += 1
            if invalid <= 3:
                print(f"  [{i}] GENERATOR BUG: generated MapDSL does not "
                      f"compile: {res.detail}")
            continue

        if res.ok:
            n_pass += 1
            if not args.quiet and (i + 1) % 50 == 0:
                print(f"  [{i + 1}/{args.iters}] pass={n_pass} "
                      f"fail={len(findings)} ({time.time() - t0:.0f}s)")
            continue

        worst = max(worst, res.severity)
        if t_first is None:
            t_first = time.time() - t0

        repro = text
        if not args.no_minimize:
            repro, _res = minimize(specs, grid, tol_vol, tol_hull, validate=validate)
        kinds = ", ".join(sorted({s.kind for s in specs}))

        FAILURES_DIR.mkdir(parents=True, exist_ok=True)
        name = f"{args.seed}_{i}_{res.stage}_{_slug(res.detail)}"
        path = FAILURES_DIR / f"{name}.vmdsl"
        header = (
            "// FUZZ REPRO — MapDSL round-trip fuzzer (tests/fuzz_roundtrip.py)\n"
            f"// seed={args.seed} iteration={i} stage={res.stage} grid={grid}\n"
            f"// {res.detail}\n"
            f"// solids {res.solids_a} -> {res.solids_b}, "
            f"helper coverage {res.helper_coverage:.1f}%\n"
            f"// shape families: {kinds}\n"
            f"// Reproduce: python tests/fuzz_roundtrip.py --replay {path.as_posix()}\n")
        path.write_text(header + repro, encoding="utf-8")
        findings.append((i, kinds, res, str(path)))

        if not args.quiet:
            print(f"  [{i}/{args.iters}] FAIL {res.stage}: {res.detail}  "
                  f"-> {path.name}")

    dt = time.time() - t0
    print()
    print("=" * 68)
    print("FUZZ SUMMARY")
    print("=" * 68)
    print(f"  iterations:        {args.iters} in {dt:.1f}s "
          f"({1000 * dt / max(args.iters, 1):.0f} ms/iteration)")
    print(f"  pass:              {n_pass}/{args.iters}")
    print(f"  violations:        {len(findings)}")
    print(f"  average helper coverage: {coverage_sum / max(args.iters, 1):.1f}%")
    if worst:
        print(f"  worst relative volume error: {100 * worst:.2f}%")
    if t_first is not None:
        print(f"  first violation after: {t_first:.1f}s")
    if invalid:
        print(f"  GENERATOR BUGS:    {invalid} (generated MapDSL did not compile)")
    if findings:
        by_stage: dict[str, int] = {}
        by_kind: dict[str, int] = {}
        for _i, kinds, res, _p in findings:
            by_stage[res.stage] = by_stage.get(res.stage, 0) + 1
            for k in kinds.split(", "):
                by_kind[k] = by_kind.get(k, 0) + 1
        print("  by stage:          "
              + ", ".join(f"{k}={v}" for k, v in sorted(by_stage.items())))
        print("  by shape:          "
              + ", ".join(f"{k}={v}" for k, v in sorted(by_kind.items())))
        print(f"  repros in:         {FAILURES_DIR}")
    else:
        print("  no violations")
    return 1 if findings or invalid else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
