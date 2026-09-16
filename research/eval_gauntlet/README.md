# Evaluation Gauntlet Tests — VMF→MapDSL Reverse Converter

Companion to `eval_gauntlet_design.md`. 37 `.vmdsl` test files plus a
runner script. See the design doc for the full taxonomy and per-test
specifications.

## Layout

```
eval_gauntlet_tests/
├── README.md                          (this file)
├── run_eval_gauntlet.py               (the runner)
├── reports/                           (runner writes reports here)
├── _work/                             (runner writes intermediate .vmf/.vmdsl here)
├── part_a_fp_reject/                  (12 tests — false positives that should be REJECTED)
├── part_b_tp_recognize/               (12 tests — true positives at minimal/extreme params)
├── part_c_roundtrip/                  ( 7 tests — round-trip fidelity for known-fragile cases)
└── part_d_mixed_stress/               ( 6 tests — realistic mixed maps + stress)
```

## Quick start

```bash
# From the scatter_impl codebase root (the one with vmf_to_mapdsl.py):
python3 /home/z/my-project/scripts/eval_gauntlet_tests/run_eval_gauntlet.py

# Dry-run (parse metadata only, validate headers):
python3 /home/z/my-project/scripts/eval_gauntlet_tests/run_eval_gauntlet.py --dry-run

# Run only Part A:
python3 /home/z/my-project/scripts/eval_gauntlet_tests/run_eval_gauntlet.py --filter A

# Run only test A1:
python3 /home/z/my-project/scripts/eval_gauntlet_tests/run_eval_gauntlet.py --filter A1

# Keep intermediate .vmf files for debugging:
python3 /home/z/my-project/scripts/eval_gauntlet_tests/run_eval_gauntlet.py --keep-artifacts

# Verbose failure output:
python3 /home/z/my-project/scripts/eval_gauntlet_tests/run_eval_gauntlet.py --verbose
```

## Expected results (as of writing — 2025-09-17)

```
PASS:                  16  (regression baseline)
XFAIL (known-failing): 17  (acceptance criteria for upcoming fixes)
UNKNOWN:                4  (surface undocumented behavior)
```

The 17 `XFAIL` tests are the **acceptance criteria** for the
Phase 1–2 fixes described in `comprehensive_review.md` §9. When a fix
lands, run the gauntlet — the corresponding `XFAIL` should flip to
`XPASS`. The runner exits with code `2` if any `XFAIL` becomes `XPASS`,
prompting you to flip the test's `expected` field to `PASS`.

## Adding a new test

1. Pick the part (A/B/C/D) and assign the next ID (e.g., `A13`).
2. Copy an existing test file as a template.
3. Fill in the GAUNTLET metadata header (id, name, flavor, expected,
   expect_helpers, expect_reject_helpers, linked_finding, notes).
4. Write the `.vmdsl` source body.
5. Run `--dry-run --filter <id>` to validate the metadata parses.
6. Add a row to the design doc's `Expected Status Summary Matrix`.
7. Sync the test file + design doc to the bridge.

## Test flavors

| Flavor | What "pass" means |
|---|---|
| FP-REJECT | The reverse converter does NOT emit the helpers in `expect_reject_helpers`. |
| TP-RECOGNIZE | The reverse converter emits helpers with counts ≥ `expect_helpers` values. |
| ROUNDTRIP | After forward → reverse → forward, the two VMFs have matching AABBs. |
| MIXED | TP-RECOGNIZE + (if subtract is in expect_helpers) the subtract count is exactly N (no spurious extras). |
| STRESS | MIXED + wall time ≤ `perf_budget_sec`. |

## Expected status codes

| Code | Meaning |
|---|---|
| `PASS` | Currently expected to pass. A `FAIL` here is a regression. |
| `XFAIL` | Known failure — documents a current bug. A `PASS` here is a "fix landed" — flip the expected. |
| `UNKNOWN` | Undocumented behavior. The runner surfaces the actual result for triage. |

## Runner exit codes

| Code | Meaning |
|---|---|
| 0 | All `PASS` tests passed AND all `XFAIL` tests failed (expected baseline). |
| 1 | One or more `PASS` tests failed (regression). |
| 2 | One or more `XFAIL` tests passed (fix landed — flip the expected). |
| 3 | Runner infrastructure error (compile/reverse crashed for non-test reasons). |
| 4 | One or more `UNKNOWN` tests failed (now they're documented FNs — flip to XFAIL). |
