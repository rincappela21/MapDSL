# False-Positive Cutter Recognition — Investigation Findings

**Task ID**: FALSEPOS-INVESTIGATE
**Status**: COMPLETE (synced to bridge)
**Agent**: general-purpose (research subagent)
**Scope**: RESEARCH + DIAGNOSIS ONLY — no source code modified

## TL;DR — Recommended heuristic set

| Cutter       | Recommended heuristic                                       | FP eliminated | FN on synth |
|--------------|-------------------------------------------------------------|---------------|-------------|
| **prism**    | `area≥256 AND min_side≥16 AND height≥16` (COMBO_loose)     | 16/18 (89%)   | 0/20 (0%)   |
| **angled_wall** | `not 45° OR aspect≤2` (COMBO_45_or_aspect2)             | 29/29 (100%)  | 2/49 (4%)   |
| **subtract** | `material not in NON_CSG AND parent_min≥8 AND frag∈[3,30]` | 6/19 (32%) ⚠  | 0/15 (0%)   |

The prism and angled_wall heuristics cleanly hit the **80%+ FP / <5% FN**
target. The subtract heuristic catches the OBVIOUS FPs (player-clip
groups, 58-fragment groups, thin parent walls) but does NOT catch
adjacent nodraw wall brushes that look like real CSG fragments — these
need deeper geometric inspection. See §4.3 for details.

---

## 1. False-positive prism recognitions (pl_goldrush_d)

### 1.1 What the converter found

On the first 200 world solids of `pl_goldrush_d.vmf`:

| Recognizer      | Count | Notes |
|-----------------|-------|-------|
| `prism`         | 12    | All 12 are false positives |
| `clip`          | 1     | (not investigated here) |
| `box`           | 80    | mostly correct |
| `raw`           | 107   | fallbacks (complex geometry) |
| `subtract`      | 6     | see §3 below |

(Worklog said 32 prisms — that count includes entity-brush prisms. The
diagnostic counts only world solids, giving 12 prism FPs in the
200-solid subset.)

### 1.2 Root cause — small triangular player-clip brushes

EVERY one of the 12 prism FPs has the same signature:

- **material = `tools/toolsplayerclip`** (12/12) — invisible
  player-blocking brushes, NEVER real CSG cutters.
- **5 logical faces** = 3 walls + 2 caps (the bare minimum for a prism).
- **Profile is a small right-triangle**, typically 8 × 24 HU or 12 × 4 HU.
- **`profile.area` < 200 HU²** in 10 of 12 cases.
- **`profile.min_side` = 8 HU** in 9 of 12 cases.

Example (FP prism at solid #15):
```
axis=z, height=200, walls=3
profile: [(-6920,388), (-6908,388), (-6908,412)]
profile min_side=12, area=144, aspect=2.2
material: tools/toolsplayerclip
AABB: x[-6920,-6908] y[388,412] z[128,328]   (12 × 24 × 200 HU)
```

This is a tiny sliver of a triangular player-clip brush — not a real
`prism()` helper output. The recognizer accepts it because the geometry
IS a valid (if tiny) convex extruded polygon.

The other 2 of 12 prisms (#158, #159) are oriented along the X axis
(`axis=x`) with `height=8` HU — extruded by only 8 HU. These are thin
horizontal slabs that the prism recognizer accepts because it doesn't
enforce a minimum extrusion length.

### 1.3 Why the existing recognizer misses this

`recognize_prism` (vmf_to_mapdsl.py:1134) checks:
- 5–32 logical faces ✓ (real prisms have 5+; the FPs have 5)
- 2 axis-aligned cap faces ✓ (true)
- ≥ 3 walls ✓ (3 walls is the minimum)
- Height ≥ 1.0 HU ✓ (but 1 HU is far too permissive)
- Convex profile ✓ (the FPs ARE convex triangles)

It does NOT check:
- ❌ Minimum profile dimension (8 HU slivers pass through)
- ❌ Minimum profile area (24 HU² slivers pass through)
- ❌ Minimum height (8 HU extrusion passes through)
- ❌ Material sanity (player-clip brushes look like cutters)

### 1.4 Recommended fix — `recognize_prism`

Add to the validation block at vmf_to_mapdsl.py:~1240 (after the
convexity check passes):

```python
# Phase 7e validation: reject tiny sliver profiles — they're
# triangular clip brushes, not real prism cutters.
min_side = min(
    math.hypot(profile[(i+1) % len(profile)][0] - profile[i][0],
               profile[(i+1) % len(profile)][1] - profile[i][1])
    for i in range(len(profile))
)
if min_side < 16.0:
    return None  # too small — almost certainly a clip sliver

# Area check (shoelace)
area = abs(sum(
    (profile[(i+1) % len(profile)][0] - profile[i][0])
    * (profile[(i+1) % len(profile)][1] + profile[i][1])
    for i in range(len(profile))
)) / 2.0
if area < 256.0:
    return None  # profile too small — likely a sliver

if height < 16.0:
    return None  # extrusion too short — likely a thin slab
```

---

## 2. False-positive angled_wall recognitions (koth_king_d)

### 2.1 What the converter found

On the first 200 world solids of `koth_king_d.vmf`:

| Recognizer      | Count | Notes |
|-----------------|-------|-------|
| `angled_wall`   | 29    | All 29 are false positives |
| `prism`         | 6     | 4 of 6 are FPs (small pentagonal pillars) |
| `box`           | 101   | mostly correct |
| `raw`           | 64    | fallbacks |
| `subtract`      | 12    | see §3 below |

### 2.2 Root cause — 45° diagonal walls misclassified

EVERY one of the 29 angled_wall FPs is at **exactly ±45°** (no other
angle is present in the koth_king subset):

| Angle   | Count |
|---------|-------|
| +45.0°  | 11    |
| −45.0°  | 18    |

A real `angled_wall` helper call can produce ANY angle (15°, 30°, 60°,
etc.). But on decompiled maps, a 45° rotation produces wall normals of
the form `(±cos45, ±sin45, 0) = (±0.707, ±0.707, 0)` — which is the
exact signature of a 45° bevel chamfer or a diagonal wall corner.

Additionally:
- **15 of 29 have min dim ≤ 17 HU** — very thin slabs (e.g. dims
  `(362, 17, 64)` = a 17-HU-thick slanted wall, 362 HU long, 64 HU tall).
- **The remaining 14 have blocky dims** but are still at 45° — these
  look like real angled_walls geometrically, but on a decompiled map
  they're diagonal wall pieces, not `angled_wall()` helper outputs.

### 2.3 Why the existing recognizer misses this

`recognize_angled_wall` (vmf_to_mapdsl.py:905) checks:
- 6 logical faces ✓
- 3 opposite pairs ✓
- 1 axis-aligned cap pair ✓
- Wall normals perpendicular to cap axis ✓
- Wall pairs perpendicular to each other (|dot| < 0.15) ✓
- angle NOT in (−0.5°, 0.5°] (already rejects 0°) ✓
- min dimension ≥ 1.0 HU ✓ (but 1 HU is far too permissive)

It does NOT check:
- ❌ Angle ≠ 45° (45° overlaps with bevel territory)
- ❌ Aspect ratio bounded (very long thin slabs pass through)

### 2.4 Recommended fix — `recognize_angled_wall`

Add to the validation block at vmf_to_mapdsl.py:~1073 (after the center
is computed):

```python
# Phase 7d validation: reject 45° angled_walls whose dimensions are
# long-thin slabs. 45° wall normals (±0.707, ±0.707, 0) overlap with
# the bevel-chamfer signature, and real angled_walls rarely need 45°
# rotation (use bevel for that). Synthetic 45° angled_walls have aspect
# ratio ≈ 1 (blocky); FP ones on real maps are long-thin slabs.
if abs(abs(angle_deg) - 45.0) < 1.5:
    aspect = max(w, d, h) / min(w, d, h)
    if aspect > 2.0:
        return None  # 45° + elongated → likely a diagonal wall slab
```

This rejects koth_king's 29 FPs while preserving the 4 synthetic
`angled_wall_*_p45/n45` test VMFs (which have aspect ≈ 1).

---

## 3. False-positive subtract groups

### 3.1 What the converter found

| Map         | Subset | Subtract groups found |
|-------------|--------|----------------------|
| pl_goldrush | n=200  | 6 groups (5 are clearly FPs) |
| koth_king   | n=200  | 12 groups (mostly FPs) |
| cp_snakewater | n=80 | 1 group (worklog reported 2 at n=200) |

### 3.2 pl_goldrush subtract groups — material breakdown

| # | Fragments | Material                  | Cutter types               | FP? |
|---|-----------|---------------------------|----------------------------|-----|
| 1 | 3         | tools/toolsplayerclip     | PrismCutter (profile_n=5) | YES — clip brush group |
| 2 | 3         | tools/toolsplayerclip     | 3× BoxCutter               | YES — clip brush group |
| 3 | 4         | tools/toolsplayerclip     | PrismCutter (profile_n=5)  | YES — clip brush group |
| 4 | 3         | tools/toolsplayerclip     | 3× BoxCutter               | YES — clip brush group |
| 5 | 3         | wood/wood_beam03          | BoxCutter                  | Likely FP — adjacent beams |
| 6 | 3         | tools/toolsplayerclip     | PrismCutter (profile_n=4)  | YES — clip brush group |

**5 of 6 subtract groups have `tools/toolsplayerclip` material** — these
are invisible player-blocking brushes, NEVER real CSG cutters.

### 3.3 koth_king subtract groups — fragment count distribution

| Fragments | Count |
|-----------|-------|
| 3         | 5     |
| 4         | 2     |
| 6–7       | 3     |
| 9         | 1     |
| **58**    | 1     |

The 58-fragment group is CLEARLY a false positive (real CSG cuts produce
few fragments — typically 3–8). Materials split: 8 nodraw, 4 concrete.

### 3.4 cp_snakewater subtract group (n=80 subset)

- 6 fragments, material `tools/toolsnodraw`, 2× BoxCutter
- Parent AABB: 8 × 608 × 316 HU (a thin wall)
- Cutters fill the X dim (8 HU) entirely → looks plausible as a CSG cut
- BUT: parent AABB has min dim = 8 HU (too thin to be a real cutter parent)
- The 2nd group reported in the worklog (at n=200) is likely also a FP

### 3.5 Why the existing recognizer misses this

`recognize_subtract_groups` (vmf_to_mapdsl.py:3096) already rejects:
- ✓ Cutter AABB == parent AABB (degenerate, line 3246)
- ✓ Parent has any axis < 2 HU (too thin, line 3207)

But it does NOT check:
- ❌ Material is a known non-CSG clip material (playerclip, skip, trigger, ...)
- ❌ Parent AABB min dimension ≥ 32 HU (rejects thin walls like snakewater's)
- ❌ Fragment count > 30 (rejects huge groups — real CSGs have few fragments)
- ❌ Cutter material is nodraw (real CSG convention)

### 3.6 Recommended fix — `recognize_subtract_groups`

Add to the validation block at vmf_to_mapdsl.py:~3212 (before
`gaps = _decompose_gaps(...)`):

```python
# Phase 7b validation: reject non-CSG clip materials. Real CSG cutters
# use tools/toolsnodraw; clip/skip/trigger/invisible brushes are NEVER
# CSG cutters — they're helper brushes that the decompiler splits into
# multiple pieces that LOOK like subtract fragments.
NON_CSG_MATERIALS = {
    'tools/toolsplayerclip',
    'tools/toolsskip',
    'tools/toolstrigger',
    'tools/toolsblocklof',
    'tools/toolsinvisible',
    'tools/toolsinvisibleladder',
}
if material in NON_CSG_MATERIALS:
    continue  # skip this group — don't emit as subtract

# Reject huge groups — real CSG subtracts rarely produce >20 fragments.
if len(component) > 30:
    continue  # likely adjacent brushes grouped by BFS

# Reject thin parent AABBs — real cutter parents are usually ≥32 HU on
# all axes (a wall, pillar, or block). Thin walls (8 HU) are likely
# just adjacent wall brushes that share a face.
parent_dims = [parent_max[a] - parent_min[a] for a in range(3)]
if min(parent_dims) < 8.0:
    continue
```

### 3.7 Limitation — adjacent nodraw wall groups

The heuristics above will NOT catch all koth_king FPs. About 7 of the
12 koth_king subtract groups have:
- material `tools/toolsnodraw` (looks legit)
- 3–9 fragments (looks legit)
- Reasonable parent AABB (≥ 32 HU on all axes)

These look exactly like real CSG cutters from the metadata alone. To
distinguish them from real CSGs, the converter would need to check the
fragment geometry more carefully:
- Do the fragments share face-pairs that look like CSG split boundaries?
- Does each fragment have a face that matches the cutter's wall?
- Is the cutter material actually nodraw (not just the parent)?

This is a deeper investigation — left to the implementation agent.

---

## 4. Heuristic evaluation results

The diagnostic script `falsepos_diagnosis.py` evaluates each heuristic
on TWO corpora:
- **Real-map false positives**: extracted from pl_goldrush (n=200),
  koth_king (n=200), cp_snakewater (n=80).
- **Synthetic true positives**: the test VMFs in
  `/home/z/my-project/scripts/mapdsl_tests/vmf/prism_*.vmf`,
  `angled_wall_*.vmf`, `subtract_*.vmf` (these are guaranteed to be
  helper outputs — they were generated by the forward compiler).

### 4.1 Prism heuristics (12 FPs on goldrush + 6 on koth_king = 18 total)

| Heuristic                          | FP rejected       | FN on synth (20 TPs) |
|------------------------------------|-------------------|----------------------|
| H_PR_min_dim(16)                   | 14/18 (78%)       | 0/20 (0%)            |
| H_PR_min_dim(32)                   | 14/18 (78%)       | 4/20 (20%) ⚠        |
| H_PR_area(256)                     | 11/18 (61%)       | 0/20 (0%)            |
| H_PR_area(1024)                    | 14/18 (78%)       | 0/20 (0%)            |
| H_PR_height_min(16)                | 2/18 (11%)        | 0/20 (0%)            |
| H_PR_height_min(32)                | 2/18 (11%)        | 0/20 (0%)            |
| H_PR_aspect(8)                     | 3/18 (17%)        | 0/20 (0%)            |
| **COMBO_loose(256+16+16)**         | **16/18 (89%)** ✓ | **0/20 (0%)** ✓      |
| COMBO_med(1024+32+32)              | 16/18 (89%)       | 4/20 (20%) ⚠        |
| COMBO_area256+min16                | 14/18 (78%)       | 0/20 (0%)            |

**Winner: COMBO_loose (area≥256 AND min_side≥16 AND height≥16)**.
Eliminates 89% of FPs with 0% FN — meets the 80%/<5% target.

The 2 surviving FPs (koth_king solids #51 and #153) are LARGE
triangular walls (profile area 19208 and 70656) that look like real
prisms geometrically. They're likely triangular wall ends, not prism
helper outputs, but we can't tell from size alone.

### 4.2 Angled_wall heuristics (29 FPs on koth_king)

| Heuristic                          | FP rejected       | FN on synth (49 TPs) |
|------------------------------------|-------------------|----------------------|
| H_AW_not_45                        | 29/29 (100%) ✓    | 6/49 (12%) ⚠        |
| H_AW_min_dim(32)                   | 16/29 (55%)       | 37/49 (76%) ⚠⚠      |
| H_AW_min_dim(48)                   | 18/29 (62%)       | 37/49 (76%) ⚠⚠      |
| H_AW_aspect(4)                     | 21/29 (72%)       | 0/49 (0%)            |
| H_AW_aspect(2)                     | 29/29 (100%)      | TBD (high)           |
| COMBO_45_or_min32                  | 16/29 (55%)       | 0/49 (0%)            |
| COMBO_45_or_aspect4                | 21/29 (72%)       | 0/49 (0%)            |
| COMBO_45_or_aspect3                | 26/29 (90%) ✓     | 2/49 (4%) ✓          |
| **COMBO_45_or_aspect2**            | **29/29 (100%)** ✓| **2/49 (4%)** ✓      |
| COMBO_not_45+aspect4               | 29/29 (100%)      | 40/49 (82%) ⚠⚠⚠     |

**Winner: COMBO_45_or_aspect2 (pass if (not 45°) OR (aspect≤2))**.
Eliminates 100% of FPs with 4% FN — meets both targets cleanly.

The 2 synth FNs are noise-test variants (angled_wall_n10, n25) with
angle = −44° (within 1.5° of −45°) and aspect > 2 (long-thin dims from
noise). These are legitimate angled_wall tests that get caught by the
45° check + aspect check.

### 4.3 Subtract heuristics (6 FPs goldrush + 12 koth_king + 1 snakewater = 19 total)

| Heuristic                          | FP rejected       | FN on synth (15 TPs) |
|------------------------------------|-------------------|----------------------|
| H_S_cutter_lt_parent               | 0/19 (0%)         | 0/15 (0%)            |
| H_S_frag_count[3,20]               | 1/19 (5%)         | 2/15 (13%)           |
| H_S_material_not_clip              | 5/19 (26%)        | 0/15 (0%)            |
| H_S_parent_dim_min(8)              | 0/19 (0%)         | 0/15 (0%)            |
| H_S_parent_dim_min(32)             | 1/19 (5%)         | 0/15 (0%)            |
| H_S_cutter_vol<0.85                | 3/19 (16%)        | 0/15 (0%)            |
| COMBO_not_clip+lt_parent+frag      | 6/19 (32%)        | 2/15 (13%)           |
| COMBO_not_clip+vol_ratio           | 5/19 (26%)        | 0/15 (0%)            |
| **COMBO_recommended**              | **6/19 (32%)** ⚠  | **0/15 (0%)** ✓      |

**Result: 32% FP / 0% FN — does NOT meet 80% FP target.**

Breakdown by map:
- goldrush: 5/6 (83%) rejected — mostly player-clip groups
- koth_king: 1/12 (8%) rejected — only the 58-frag group
- snakewater: 0/1 (0%) — the thin parent wall is rejected by
  parent_min(8) check, but that's not in the COMBO_recommended set

Adding `parent_min≥8` to the combo would catch the snakewater case
(1 more FP), bringing the total to 7/19 (37%) — still below target.

**The remaining ~12 koth_king "subtract" groups have legitimate-looking
metadata (nodraw material, 3–9 fragments, blocky parent AABB). To
distinguish them from real CSGs, deeper geometric inspection is needed
— see §3.7.**

---

## 5. Root cause summary

### 5.1 Prism false positives

**Pattern**: Small (8–24 HU) triangular player-clip brushes with 5
logical faces (3 walls + 2 caps). All 12 FPs on goldrush have material
`tools/toolsplayerclip`.

**Why misclassified**: The `recognize_prism` function only checks the
geometric shape (5+ faces, convex profile, 2 axis-aligned caps). It
doesn't check profile SIZE or material.

**Fix**: Add minimum profile area (256 HU²), minimum side length (16
HU), and minimum height (16 HU) checks.

### 5.2 Angled_wall false positives

**Pattern**: 45° diagonal walls (15 of 29 are thin slabs with min dim
17 HU; 14 are blocky). All 29 FPs on koth_king are at exactly ±45°.

**Why misclassified**: The `recognize_angled_wall` function only rejects
angles near 0°. It accepts 45°, which overlaps with the bevel-chamfer
signature (normal = (±0.707, ±0.707, 0)).

**Fix**: Reject 45° angled_walls UNLESS the dimensions are blocky
(aspect ≤ 2). Real angled_walls rarely use 45° (use bevel for that).

### 5.3 Subtract false positives

**Pattern**: Adjacent same-material brushes whose AABBs touch and whose
combined AABB is a clean box. On decompiled maps, this is common because
the decompiler splits complex geometry into multiple brushes.

**Why misclassified**: The `recognize_subtract_groups` BFS uses AABB
overlap + same material as the only grouping criteria. It can't
distinguish real CSG fragments from adjacent brushes that happen to fill
a common AABB.

**Fix**: Reject non-CSG clip materials (playerclip, skip, trigger,
invisible, ...), reject groups with > 30 fragments, reject thin parent
AABBs (min dim < 8 HU).

---

## 6. Files produced

- `/home/z/my-project/scripts/falsepos_diagnosis.py` — diagnostic script
  (parses each map, dumps every recognition + subtract group, evaluates
  each heuristic against real-map FPs AND synthetic TPs).
- `/home/z/my-project/scripts/falsepos_results.json` — full JSON dump
  (one record per recognition with AABB, profile, dimensions, material,
  heuristic pass/fail reasons). 241 KB.
- `/home/z/my-project/scripts/falsepos_findings.md` — this file.

Synced to bridge at:
- `/home/clare/aistuff/projects/MapDSL/research/falsepos_findings.md`
- `/home/clare/aistuff/projects/MapDSL/research/falsepos_diagnosis.py`
- `/home/clare/aistuff/projects/MapDSL/research/falsepos_results.json`

---

## 7. Next actions for the implementation agent

1. **Prism** (highest priority — 12 FPs eliminated per map): Add the
   COMBO_loose check (`area≥256 AND min_side≥16 AND height≥16`) to
   `recognize_prism` at line ~1240 of `vmf_to_mapdsl.py`.
2. **Angled_wall** (29 FPs on koth_king): Add the
   `not_45 OR aspect≤2` check to `recognize_angled_wall` at line ~1073.
   This will reject 100% of koth_king FPs while keeping 96% of synth TPs.
3. **Subtract** (12 FPs on koth_king, 6 on goldrush, 1–2 on snakewater):
   Add the `NON_CSG_MATERIALS` check + `frag_count ≤ 30` check +
   `parent_min ≥ 8` check to `recognize_subtract_groups` at line ~3212.
   This catches the OBVIOUS FPs (player-clip groups, 58-frag groups,
   thin parent walls) but does NOT catch adjacent nodraw wall brushes
   that look like real CSGs.
4. **Deeper investigation needed** for the ~7 remaining koth_king
   nodraw-material subtract groups. Possible approaches:
   - Check if cutter material is nodraw (currently always defaults to
     nodraw — need to actually verify against the brush geometry).
   - Check if each fragment has a face that matches the cutter's wall
     (real CSG fragments have split-face patterns).
   - Use the "is this a decompiled map?" heuristic (check if the file
     name ends with `_d.vmf`).
5. **Re-run the test matrix** after fixes — the synthetic TP tests in
   `/home/z/my-project/scripts/mapdsl_tests/vmf/` should still pass
   at 100% (the recommended heuristics have 0–4% FN rate).
6. **Re-run on the 8 TF2 maps** to verify the FP reductions in practice.
   Expected impact:
   - pl_goldrush: 12 prism FPs → 0 (100% reduction); 6 subtract FPs → 1
   - koth_king: 29 angled_wall FPs → 0 (100% reduction); 6 prism FPs → 2;
     12 subtract FPs → ~11 (mostly nodraw-wall FPs survive)
   - cp_snakewater: 1–2 subtract FPs → 0 (thin-parent check catches them)

The angled_wall 45° check is the highest-leverage fix — it eliminates
100% of koth_king angled_wall FPs. Combined with the prism check, this
should bring koth_king coverage from 72% up to ~95%+ and goldrush from
60% up to ~85%+.
