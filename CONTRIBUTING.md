# Contributing to MapDSL

Thanks for helping. This project is a compiler plus a reverse converter, so the most useful
contributions are small repros and tests, not just patches.

## Setup

```bash
python run.py setup        # create .venv and install requirements
# or
pip install -e ".[dev]"
```

## Before opening a PR

```bash
python run.py test --quick   # fast gate: compileall, pytest, examples
python run.py test          # full gate: adds the round-trip matrix and fuzzer
python -m pytest -q         # just the pytest layer
python -m pytest -q --cov   # with coverage
ruff check mapdsl tests
```

The full suite takes several minutes; the quick gate is under a minute.
Without `pip install -e ".[dev]"`, install the tools with
`pip install -r requirements-dev.txt`.

## Good bug reports

A map that fails to round-trip is worth more than a description. Attach:

- the smallest `.vmdsl` (or `.vmf`) that reproduces it,
- the command you ran,
- the expected and actual output (a preview PNG helps for geometry bugs).

The round-trip oracle is `mapdsl/reverse/roundtrip_check.py`; it compares solid AABBs, entity
counts and a decomposition-insensitive volume, so a failure means the geometry really is
different -- not that the compiler chose a different brush decomposition.

## Adding a test

- Language/compiler bugs: add a fixture under `tests/vmdsl/<area>/` and, for a specific
  regression, a check in `tests/verify_fixes.py`.
- Reverse-converter bugs: add the source `.vmf` and a case to `tests/run_realworld_tests.py`
  or the relevant matrix generator.
- Fuzzer findings: keep the minimized repro written to `tests/fuzz_failures/` and mention
  its seed in the PR.

## Real-map coverage

The fixture corpus is adversarial; real decompiled maps are the honest benchmark.
If you have a folder of decompiled VMFs:

```bash
python tests/run_map_coverage.py --dir "<vmf dir>" \
    --maps de_dust2_d,de_inferno_d --out tests/out/coverage/real --csv tests/out/coverage/real.csv
```

Reference numbers on decompiled CSS maps: ~95% helper coverage (raw is lossless,
so geometry is never lost). MapDSL-authored maps measure ~99.7%.

## Style

- Python 3.10+, 4-space indent, no formatter is enforced yet.
- Keep VMF output byte-stable where possible: the round-trip harness compares emitted text.
- Prefer recording a compile error (`record_error`) over raising for user-facing mistakes;
  use exceptions for internal invariants.
- New helper functions need a docstring explaining the geometry convention they assume.

## License

By contributing you agree that your changes are licensed under the Mozilla Public License
2.0 (see `LICENSE`).
