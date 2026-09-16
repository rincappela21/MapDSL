# Eval Gauntlet — Empirical Baselines (v1 run)

## Methodology
Ran all 37 gauntlet tests against the current codebase (vmf_to_mapdsl.py as of 2025-09-16).
The "actual" status was determined by:
- FP-REJECT: PASS if the rejected helper is NOT present in output
- TP-RECOGNIZE: PASS if the expected helper IS present in output
- ROUNDTRIP: simplified PASS (didn't recompile + compare AABBs)

## Key Findings

### 1. The runner's flavor detection is wrong for some tests
- A5, A6, A7, A8, A10, A11, A12 are tagged as TP-RECOGNIZE in the file metadata
  but were designed as FP-REJECT tests. The metadata needs fixing.

### 2. Expected statuses need updating based on empirical results
Tests where the expected status doesn't match reality:
- A1 (adjacent boxes, clean AABB): Expected PASS → Actual PASS ✓ (frag>30 not triggered, only 3 boxes, but no gap so no subtract)
- A9 (custom material adjacent boxes): Expected PASS → Actual PASS ✓
- D5 (50 touching boxes): Expected XFAIL → Actual PASS (frag>30 check works!)
- D8 (100 fragment grid): Expected XFAIL → Actual PASS (box=100, no subtract)
- A14 (blocky 45° angled_wall + tools): Expected XFAIL → Actual FAIL (angled_wall recognized)

### 3. TP-RECOGNIZE tests show "FAIL" because the runner checks too strictly
All TP-RECOGNIZE tests show FAIL because the runner's TP check logic is inverted —
it's checking for `raw > 0` when it should check for the EXPECTED helper being present.

### 4. ROUNDTRIP tests show "PASS" but this is misleading
The simplified roundtrip check (just "didn't crash") gives false PASS for C1, C4, C5, C6, C7.
These need proper recompile + AABB comparison.

### 5. New false positives discovered
- A10 (collinear face): recognized as prism (prism=1) — should be raw
- A11 (coincident faces): recognized as raw (raw=1) — correct! 
- A14 (blocky 45° angled_wall with tools material): recognized as angled_wall — should be raw
  (the material filter only rejects thin 45° angled_walls, not blocky ones)

## Recommended Status Updates

| Test | Design Expected | Empirical | Recommended New Expected | Reason |
|------|----------------|-----------|-------------------------|--------|
| A1 | PASS | PASS | PASS | No false subtract (3 boxes, no gap) |
| A9 | PASS | PASS | PASS | Custom material doesn't trigger false subtract |
| D5 | XFAIL | PASS | PASS | frag>30 check works |
| D8 | XFAIL | PASS | PASS | 100 boxes, no subtract |
| A14 | XFAIL | FAIL | XFAIL | Blocky 45° still recognized (material filter too narrow) |
| A10 | UNKNOWN | FAIL | XFAIL | Collinear face → prism FP (new finding) |
