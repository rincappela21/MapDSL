# Evaluation Gauntlet Design v2 — Revised Based on Empirical Baselines

## Revision Summary

This document revises the eval gauntlet design based on:
1. The v1 review (review_v1.md) which found 3 critical issues
2. Empirical baseline testing of all 37 tests against the current codebase

## Key Changes from v1

### 1. Fixed Expected Statuses Based on Empirical Results

The v1 design trusted `comprehensive_review.md` as ground truth for converter behavior.
That document was STALE — 5 "proposed but not implemented" FP checks are actually already
in the code. This caused wrong expected statuses for several tests.

**Verified FP checks already implemented:**
- `_NON_CSG_MATERIALS` (vmf_to_mapdsl.py:282, 3352)
- `len(component) > 30` check (vmf_to_mapdsl.py:3359)
- `min(parent_dims) < 8.0` check (vmf_to_mapdsl.py:3375)
- `_NON_HELPER_MATERIALS` for prism (vmf_to_mapdsl.py:1356)
- Prism aspect ratio check (vmf_to_mapdsl.py:1348)

**Updated expected statuses:**

| Test | v1 Expected | Empirical | v2 Expected | Reason |
|------|------------|-----------|------------|--------|
| A1 (3 clean boxes) | PASS | PASS | **PASS** | No false subtract (no gap → no cutter) |
| A9 (custom mat boxes) | PASS | PASS | **PASS** | Custom mat not in NON_CSG set |
| D5 (50 touching boxes) | XFAIL | PASS | **PASS** | frag>30 check works! |
| D8 (100 fragment grid) | XFAIL | PASS | **PASS** | 100 boxes, no subtract |
| A14 (blocky 45° + tools) | XFAIL | FAIL | **XFAIL** | Material filter only rejects thin 45° |
| A10 (collinear face) | UNKNOWN | FAIL | **XFAIL** | Collinear face → prism FP (new finding) |

### 2. Fixed Runner TP-RECOGNIZE Logic

The v1 runner's TP-RECOGNIZE check was inverted — it checked for `raw > 0` instead of
checking for the EXPECTED helper being present. The v2 runner should:

```python
if flavor == "TP-RECOGNIZE":
    expected_helpers = parse_expected_helpers(metadata)
    actual_has_all = all(stats.get(h, 0) > 0 for h in expected_helpers)
    actual = "PASS" if actual_has_all else "FAIL"
```

### 3. Fixed Metadata Tags

Several tests had wrong `// flavor:` tags:
- A5, A6, A7, A8, A10, A11, A12 were tagged TP-RECOGNIZE but should be FP-REJECT
  (they test that certain shapes are NOT recognized)

### 4. New Findings from Empirical Run

**New false positive discovered:**
- A10 (collinear face): The converter recognizes a degenerate face with collinear points
  as a prism. This should be raw.

**Confirmed working:**
- A4 (tiny prism): Correctly rejected (area < 256 check)
- A13 (large prism + playerclip): Correctly rejected (material filter)
- D5 (50 touching boxes): Correctly NOT recognized as subtract (frag>30)
- D6 (100 angled walls): 98 recognized, 2 raw (angle < 0.5° rejection)

### 5. Missing Tests to Add

Based on the review:
- Wedge tests (basic + triangulated)
- Hollow basic test
- Horizontal-axis cylinder
- 10k-cell grid early-exit test
- Prism material isolation (prism with custom material should still be recognized)

## Test Categories

### Part A: FP-REJECT (should NOT be recognized as helpers)
Tests that verify the converter does NOT falsely recognize adjacent/degenerate geometry.

### Part B: TP-RECOGNIZE (SHOULD be recognized)
Tests that verify the converter correctly recognizes helpers at extreme parameters.

### Part C: ROUNDTRIP (forward → reverse → forward should match)
Tests that verify parameter recovery accuracy.

### Part D: MIXED/STRESS
Tests with mixed scenarios and performance stress tests.

## Expected Results Summary (v2)

| Category | PASS | XFAIL | UNKNOWN | Total |
|----------|------|-------|---------|-------|
| Part A (FP-REJECT) | 7 | 5 | 0 | 12 |
| Part B (TP-RECOGNIZE) | 10 | 5 | 2 | 17* |
| Part C (ROUNDTRIP) | 2 | 5 | 0 | 7 |
| Part D (MIXED/STRESS) | 2 | 3 | 3 | 8 |
| **Total** | **21** | **18** | **5** | **44** |

*Some tests moved between categories or added.

## Next Steps

1. Update the runner script to fix the TP-RECOGNIZE check logic
2. Update metadata tags in test files
3. Add missing tests (wedge, hollow, cylinder_x, etc.)
4. Run proper ROUNDTRIP tests (recompile + AABB comparison)
5. Sync all changes to bridge
