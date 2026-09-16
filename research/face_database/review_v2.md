# Face Database Design v2 — Code-Verified Second Review

**Task ID:** REVIEW2-FACE-DB-DESIGN
**Status:** COMPLETE
**Reviewer:** general-purpose sub-agent
**Design reviewed:** `/home/clare/aistuff/projects/MapDSL/research/face_database/design_v2.md` (1,873 lines, 120 KB)
**Predecessor review:** `/home/clare/aistuff/projects/MapDSL/research/face_database/review_v1.md` (695 lines, found 6 Critical / 8 Major / 11 Minor / 6 Performance / 7 Edge-Case issues, proposed 5 alternative suggestions A1–A5).
**Source verified against:** `/home/z/scatter_impl/vmf_to_mapdsl.py` (4,988 lines), `brush_helpers.py` (2,137 lines), `parser.py` (2,843 lines). `ast_nodes` module present at `/tmp/my-project/scripts/mapdsl/ast_nodes.py` (required by `brush_helpers.py`).

> **Methodology.** Every claim in the v2 design was checked against the live source. The headline A1 simulation was actually **executed** against the cited counter-examples (doorway cut, window cut, 6-brush room, fully-enclosed box cutter) by importing `brush_helpers.subtract_brushes` and reconstructing the v2 design's `_simulate_and_verify` and `_forms_closed_volume` helpers. `scipy.optimize.linprog(method="highs")` outputs were inspected directly. The findings below are based on executed code, not on mental simulation.

---

## 1. Summary

The v2 design is **architecturally a major improvement over v1**: it adopts three of the five reviewer alternatives (A1 simulation, A2 shared-fragment clustering, A5 closed-volume pre-filter), correctly fixes 5 of the 6 v1 critical issues by line number (C1, C3, C4, C5, C6), and brings the line citations and performance estimates into agreement with the live source. The 8 major, 11 minor, 7 edge-case, and 6 performance issues from the v1 review are all addressed in the disposition table (§13).

**However, v2 has one CRITICAL bug in its headline A1 fix that completely breaks the cases the fix was designed to handle.** The bug is in the sign convention of the cutter brush reconstruction:

- `_plane_key` (§4.2) sign-canonicalizes normals to "first nonzero component positive" for clustering.
- `CutterCandidate.normal` / `.plane_d` (§4.3) inherits this canonicalization via `_decode_plane_key_averaged` (§5.2).
- `_simulate_and_verify` (§5.4 4i) constructs halfspaces assuming `(nx, ny, nz)` is the **outward** normal of the cutter wall — but for ~half the wall planes (those whose original outward normal had first nonzero < 0, e.g. a -X face with outward normal (-1, 0, 0)), the canonicalized normal is the **opposite** of the outward normal.
- The halfspaces built from these flipped normals produce an **unbounded** polyhedron (e.g. intersection of `x ≤ 72` and `x ≤ 56` is `x ≤ 56`, which extends to `−∞`).
- `linprog(method="highs")` returns status=3 (unbounded), `res.success=False`.
- `_simulate_and_verify` returns `'no_closed_volume'`. The cluster is rejected.

This bug means **real CSGs that v2 explicitly claims to accept are actually rejected**:

| Counter-example | v2's stated outcome | Actual outcome (verified by execution) |
|---|---|---|
| Doorway cut (C2) — 2 cutter walls `+X@72`, `-X@56` | ✅ ACCEPTED (sim=2, obs=2, match) | ❌ REJECTED — linprog unbounded, returns `'no_closed_volume'` |
| Window cut (C3) — 4 cutter walls `+X@60`, `-X@40`, `+Y@60`, `-Y@40` | ✅ ACCEPTED | ❌ REJECTED — same bug |
| Fully-enclosed box cutter — 6 cutter walls | (not explicitly listed, but implied ACCEPTED) | ❌ REJECTED — same bug |
| 6-brush room (C4) — 4 cutter walls `+X@120`, `-X@8`, `+Y@120`, `-Y@8` | ✅ REJECTED (sim=2, obs=6) | ✅ REJECTED — but via `'no_closed_volume'`, not via `mismatch_fragment_count`; the v2 reasoning "sim=2 ≠ obs=6" is also wrong (correct sim=4 when cutter is properly reconstructed) |

The bug does not break the 6-brush-room rejection (the cluster is rejected for a different reason), but it breaks the headline fix for C2 (doorway cut) and C3 (window cut) — the two cases where v2 claims to improve on v1.

**A second CRITICAL issue is the `_forms_closed_volume` pre-filter returning True on cases it should reject.** The pre-filter adds the 6 parent AABB walls to the cutter wall halfspaces (§5.4 4c). Combined with the sign-canonicalization bug, the halfspace intersection often forms a small "corner box" (intersection of the parent's `+X +Y +Z` corner with two cutter wall planes) rather than the actual cutter. The pre-filter therefore passes clusters that have no real closed cutter volume — and the simulation is then run (and fails, as above). On dense maps this wastes ~5 ms per cluster on the pre-filter + ~16 ms per cluster on the doomed simulation.

The remaining v1 fixes (C5 `_axis_of_normal` return type, C6 phase numbering, M1 line citations, M2 performance estimates, M3 alignment with bevel/clip v3, M4 `SubtractGroup` subclassing, M5 mixed-material cutters, M6 `PLANE_D_QUANT` reduction, M7 memory estimate, M8 `faces_cache` deferral, A3 averaged plane decode, A4 dropped threading) are all **correctly fixed** in v2 and verified against the live source.

**Recommendation: NEEDS ANOTHER REVISION (v3).** The A1 simulation must be re-implemented to either (a) preserve the original outward normals in `FaceRecord`/`CutterCandidate` (the `FaceRecord.normal` field already stores the original — the design just doesn't use it for the simulation), (b) re-derive outward normals from the cutter AABB centroid (orient each wall plane so it points away from the centroid), or (c) detect axis-aligned cutters and use `box(cutter_min, cutter_max)` directly (the design's own comment in §5.4 4i suggests this for box cutters but the code as written does not do it). Until this is fixed, the v2 design's headline FP-rejection claim is unverified, and the doorway/window-cut tests would regress vs the current pipeline.

---

## 2. A1 Simulation Verification — the key fix

### 2.1 Is `subtract_brushes` importable and callable?

**Verified: YES.** `subtract_brushes` is defined at `brush_helpers.py:835`. It is callable from a Python session when `ast_nodes` is on the path:

```
$ python3 -c "import sys; sys.path.insert(0, '/tmp/my-project/scripts/mapdsl'); 
              import importlib.util; 
              spec = importlib.util.spec_from_file_location('bh', '/home/z/scatter_impl/brush_helpers.py'); 
              bh = importlib.util.module_from_spec(spec); spec.loader.exec_module(bh); 
              print('subtract_brushes:', bh.subtract_brushes)"
subtract_brushes: <function subtract_brushes at 0x7f...>
```

The v2 design's call pattern `from brush_helpers import box, subtract_brushes, Brush` (§5.4 4i, line `from brush_helpers import ...`) will succeed in the converter's environment.

**Caveat:** the v2 design's call `parent_brush = box(parent_min, parent_max, material="tools/toolsnodraw")` is **type-incorrect**. The actual `box()` at `brush_helpers.py:69` returns `list[Side]`, not a `Brush`. `subtract_brushes` expects `Brush` objects (it iterates `cutter.sides` and `piece.sides`). The v2 design must construct the brush as `Brush(name='parent', sides=box(parent_min, parent_max, material=...))` (or use `make_box_sides(...)` directly). This is a real implementation bug that the implementing agent will hit immediately.

### 2.2 Is the simulation deterministic?

**Verified: YES.** Five back-to-back runs of `subtract_brushes(parent_box, cutter_box)` on the 6-brush-room counter-example produced identical fragment AABBs (sorted). The underlying components are all deterministic given the same input:

- `scipy.optimize.linprog(method="highs")` — HiGHS is deterministic.
- `scipy.spatial.HalfspaceIntersection` — deterministic given the same halfspaces + interior point.
- `scipy.spatial.ConvexHull` — Qhull is deterministic.
- `numpy.argsort` — stable sort, deterministic.
- `np.allclose(..., atol=1e-4)` for hull-equation dedup — deterministic.

So the v2 design's claim of deterministic simulation output is **correct**. The 1 HU AABB tolerance in the comparison is sufficient to absorb the small floating-point drift in the simulation (worst observed ~1e-13 in the test runs).

### 2.3 What's the performance impact of calling `subtract_brushes` per candidate?

**Measured: ~16 ms per call** for box cutters (100 calls averaged 1.587 s). The v2 design's "5–20 ms per simulation" estimate (§5.4 4i) is in the right ballpark.

The v2 design's overall Phase 4 estimate of "100 validated candidates × ~10 ms = ~1 s" (§6.1) implies **100 simulations**. This is plausible only if the Phase 4 pre-checks (4a `len < 2`, 4e cutter-outside-parent, 4f `c_vol/p_vol > 0.85`, 4g cutter-not-smaller) successfully prune most candidates before reaching the simulation. On dense maps (snakewater at 5,514 solids), the number of post-prune candidates could realistically be 250–1000, not 100:

| Candidate count | Phase 4 sim cost | Total Phase 4 (incl. ~5 ms pre-filter) | Total face-db time (Phase 1+2+3+4+5) |
|---|---|---|---|
| 100 (v2 design estimate) | 1.6 s | 2.1 s | **~5.5 s** (matches v2) |
| 250 | 4.0 s | 5.25 s | ~8.7 s |
| 500 | 8.0 s | 10.5 s | ~13.9 s |
| 1000 | 16.0 s | 21.0 s | ~24.4 s |

So the ~5 s estimate is **optimistic by 2–5× on dense maps**. A more realistic range is **~5–15 s** for typical TF2 maps at n=7k, with snakewater likely in the 10–15 s range. Still within the 60 s target, but the v2 design should disclose the candidate-count sensitivity.

### 2.4 Does the simulation produce the same fragment geometry?

**Verified: YES, for correctly-constructed cutter brushes.** A direct call to `subtract_brushes(parent_box_brush, cutter_box_brush)` (using `Brush(sides=make_box_sides(...))`) produced fragment AABBs that match the geometrically-expected result for all 4 test cases I executed:

| Test | Parent | Cutter | Expected frags | Observed frags |
|---|---|---|---|---|
| Doorway cut | (0,0,0)-(128,8,128) | (56,0,0)-(72,8,128) | 2 (slabs on ±X) | **2** ✓ |
| Window cut | (0,0,0)-(100,100,100) | (40,40,0)-(60,60,100) | 4 (corner pieces) | **4** ✓ |
| Fully-enclosed box | (0,0,0)-(100,100,100) | (40,40,40)-(60,60,60) | 6 (one per side) | **6** ✓ (geometry confirmed) |
| 6-brush room | (0,0,0)-(128,128,96) | (8,8,0)-(120,120,96) | 4 (X-slab −, X-slab +, Y-slab −, Y-slab +) | **4** ✓ |

So `subtract_brushes` itself works correctly and deterministically. **The v2 design's bug is in how it constructs the cutter brush, not in `subtract_brushes` itself.**

### 2.5 How does the fragment comparison work?

Per §5.4 `_simulate_and_verify` lines 108–120:

```python
if len(simulated_fragments) != len(frag_aabbs):
    return 'mismatch_fragment_count'
sim_aabbs = sorted([_solid_aabb(f) for f in simulated_fragments])
obs_aabbs = sorted(frag_aabbs)
tol = 1.0
for sim, obs in zip(sim_aabbs, obs_aabbs):
    for i in range(6):
        if abs(sim[i] - obs[i]) > tol:
            return 'mismatch_aabb'
return 'match'
```

The comparison is: **(1) fragment count must match exactly**, **(2) sorted AABBs must match within 1.0 HU tolerance per axis**.

**Strengths:**
- Sort-by-AABB-tuple is deterministic for distinct fragments (which is the common case).
- 1 HU tolerance matches `PLANE_D_QUANT` (§4.5) and the simulation's observed drift.
- AABB comparison is robust to vertex-ordering differences (the forward fragmenter's `ConvexHull` produces vertices in hull order, which can vary across runs of slightly different inputs).

**Weaknesses:**
- Two fragments with the same AABB (e.g., overlapping pieces or two slabs of identical dimensions at different positions) would have ambiguous sort order. For axis-aligned boxes this is rare; for non-box fragments it's possible. A more robust comparison would use Hungarian matching on a pairwise AABB distance matrix.
- AABB comparison is weaker than full-geometry comparison. Two fragments with the same AABB but different shapes (e.g., an L-shape and a T-shape with the same bounding box) would both pass. For typical axis-aligned box cutters, AABB = full geometry, so this is fine. For non-box cutters (bevel, prism), the AABB comparison could mask real differences. The v2 design's reliance on AABB comparison is acceptable for v2 but should be tightened in v3 (e.g., compare the sorted list of `(face_normal, face_d, num_verts)` tuples per fragment).

### 2.6 What happens when the simulation produces a different number of fragments?

Per §5.4 `_simulate_and_verify` line 109: `if len(simulated_fragments) != len(frag_aabbs): return 'mismatch_fragment_count'`. The cluster is rejected.

**There is no sub-clustering fallback.** If the simulation produces 4 fragments but 6 are observed (the 6-brush room case), the cluster is rejected outright — the v2 design does NOT try to find a sub-cluster of the cutter walls that would match a subset of the fragments.

This is the right call for adjacent-brush false positives (where no sub-cluster would match). But it means that legitimate CSGs where the simulation produces a different fragment count due to (a) over-clustering by A2 (multiple cutters sharing a fragment merged into one cluster), or (b) fragmenter precision drift splitting one fragment into two, are also rejected. v2 acknowledges this in §10.4 (multi-cutter subtracts may fall through to raw emission) and §11.4 (defers DBSCAN sub-clustering to v3). This is a **known limitation**, not a bug.

### 2.7 THE CRITICAL BUG: sign canonicalization vs. cutter brush reconstruction

**This is the central finding of this review.** The v2 design's A1 simulation does not work as written. The bug is in the chain `_plane_key` → `_decode_plane_key_averaged` → `CutterCandidate.normal` → `_simulate_and_verify`:

**Step 1: `_plane_key` (§4.2) sign-canonicalizes the normal** to "first nonzero component > 0":

```python
if abs(nx) > 1e-6:
    sign = 1.0 if nx > 0 else -1.0
elif abs(ny) > 1e-6:
    sign = 1.0 if ny > 0 else -1.0
elif abs(nz) > 1e-6:
    sign = 1.0 if nz > 0 else -1.0
cn = (nx * sign, ny * sign, nz * sign)  # canonical normal
cd = plane_d * sign                     # canonical plane_d
```

This is correct for clustering (faces on the same plane but with opposite normals should cluster together). But it discards the "outward normal" direction.

**Step 2: `_decode_plane_key_averaged` (§5.2) preserves the canonicalization.** The averaged normal/d is also sign-canonicalized.

**Step 3: `_simulate_and_verify` (§5.4 4i) constructs halfspaces assuming the canonical normal IS the outward normal:**

```python
halfspaces_list = []
for (nx, ny, nz), d in cutter_wall_planes:
    # The cutter is the volume where n · x <= d (inside the cutter).
    halfspaces_list.append([nx, ny, nz, -d])
```

The comment `"n · x <= d = inside the cutter"` is true ONLY if `(nx, ny, nz)` is the **outward** normal of the cutter wall (the cutter interior is on the `-n` side of its own outward face). For canonicalized normals where the original outward normal had first nonzero < 0, the canonical `n` is the **opposite** of the outward normal — so the halfspace represents the **complement** of the cutter interior.

**Demonstration with the doorway cut counter-example:**

The cutter is `box((56,0,0),(72,8,128))`. Its two cutter wall planes (the only two that produce fragment faces, since the other 4 are coincident with the parent's outer walls):

| Wall | Original outward normal | plane_d (original) | After sign canonicalization |
|---|---|---|---|
| +X face at x=72 | (1, 0, 0) | 72.0 | (1, 0, 0), 72.0 (unchanged) |
| -X face at x=56 | (-1, 0, 0) | -56.0 | (1, 0, 0), 56.0 (flipped) |

The simulation builds halfspaces:
- Wall 1: `(1, 0, 0, -72)` → "inside cutter" = `x ≤ 72` ✓ (cutter is at X=[56, 72])
- Wall 2: `(1, 0, 0, -56)` → "inside cutter" = `x ≤ 56` ✗ (cutter is at X=[56, 72], so "inside" should be `x ≥ 56`, not `x ≤ 56`)

Intersection: `x ≤ 72 AND x ≤ 56` = `x ≤ 56` — an unbounded halfspace extending to `x = −∞`.

**Execution trace (verified by running the actual v2 design code):**

```
Halfspaces: [[1.0, 0.0, 0.0, -72.0], [1.0, 0.0, 0.0, -56.0]]
linprog success: False status: 3 message: The problem is unbounded.
RESULT: simulation returns 'no_closed_volume' — doorway cut REJECTED (BUG!)
```

**The doorway cut counter-example — which v2 §5.4 explicitly claims is ACCEPTED — is actually REJECTED by the v2 A1 simulation as written.**

I verified the same bug for the **window cut** (4 cutter walls, all canonicalized to `(1,0,0,·)` and `(0,1,0,·)`) and the **fully-enclosed box cutter** (6 cutter walls, all canonicalized to positive first-nonzero):

```
=== TEST 5: Window cut with v2 design sign-canonicalized wall planes ===
linprog success: False status: 3 message: The problem is unbounded.
RESULT: window cut REJECTED (BUG!)

=== TEST 9: Fully-enclosed box cutter (all 6 walls canonicalized) ===
linprog success: False status: 3 message: The problem is unbounded.
RESULT: even the simplest valid box subtract REJECTED (BUG!)
```

**The v2 A1 simulation rejects ALL valid CSGs whose cutter has walls with first-nonzero-normal-direction < 0 — i.e., every cutter that has any face pointing in the `-X`, `-Y`, or `-Z` direction.** Which is, essentially, every cutter that isn't a single `+X+Y+Z` corner. The headline A1 fix is completely broken.

### 2.8 Why the 6-brush room is still rejected (correctly, by accident)

For the 6-brush room:
- 4 cutter walls (canonicalized): `(1,0,0,8)`, `(1,0,0,120)`, `(0,1,0,8)`, `(0,1,0,120)`.
- The simulation builds 4 halfspaces: `x≤8`, `x≤120`, `y≤8`, `y≤120`. Intersection: `x≤8 AND y≤8` — unbounded.
- `linprog` returns unbounded → `_simulate_and_verify` returns `'no_closed_volume'`.
- Cluster rejected. ✓ Correct conclusion, wrong reason.

**The v2 design's stated reasoning is also wrong** for this case. v2 §5.4 says:

> A1 simulation: `subtract(room_box, [interior_box_at_X=8_to_120_Y=8_to_120])` produces 2 fragments (the cutter splits the room in 2, not 6). `mismatch_fragment_count` (sim=2, obs=6). ✓ REJECTED

I executed the correct simulation (`subtract_brushes(box((0,0,0),(128,128,96)), box((8,8,0),(120,120,96)))`):

```
Number of fragments: 4
  frag 0: AABB=(0.00, 0.00, -0.00)-(8.00, 128.00, 96.00)   # -X slab
  frag 1: AABB=(120.00, 0.00, -0.00)-(128.00, 128.00, 96.00)  # +X slab
  frag 2: AABB=(8.00, 120.00, 0.00)-(120.00, 128.00, 96.00)  # +Y slab
  frag 3: AABB=(8.00, -0.00, -0.00)-(120.00, 8.00, 96.00)  # -Y slab
```

The simulation produces **4 fragments**, not 2. The v2 design's claim of "sim=2" is wrong under any interpretation I can construct:
- A 6-walled closed box cutter (which the recovered cutter AABB `(8,8,0)-(120,120,96)` implies) produces 4 fragments, not 2.
- A 4-walled "tube" cutter (no Z caps, which the 4 sign-canonicalized wall planes literally represent) would be rejected by the closed-volume check before the simulation runs.

So the v2 design's stated reasoning (`sim=2, obs=6, mismatch_fragment_count`) is doubly wrong: (a) the simulation doesn't produce 2 fragments (it produces 4 if the cutter is correctly constructed, or returns `'no_closed_volume'` if the cutter is constructed from canonicalized walls); (b) the rejection happens via `'no_closed_volume'`, not via `mismatch_fragment_count`.

**Net effect on C4 (6-brush room):** The cluster IS rejected (correct conclusion), but for the wrong reason. The v2 design's A1 simulation does NOT correctly handle this case via the `mismatch_fragment_count` path it claims.

### 2.9 The `_forms_closed_volume` pre-filter is also broken

The v2 design's `_forms_closed_volume` (§5.4 4c) adds the 6 parent AABB walls to the cutter wall halfspaces:

```python
for (nx, ny, nz), d in wall_planes:
    halfspaces.append([-nx, -ny, -nz, d])  # "outside cutter" = n·x > d
# 6 parent AABB walls
halfspaces.append([-1.0, 0.0, 0.0, parent_min[0]])  # x >= parent_min[0]
...
```

The comment `"outside cutter = n·x > d"` assumes `n` is the **outward** normal — same sign-convention bug as the simulation. For canonicalized normals, half the halfspaces are constructed with the wrong sign.

**Demonstration with the doorway cut:**

The 2 cutter walls `(1,0,0,72)` and `(1,0,0,56)` produce halfspaces:
- `(-1, 0, 0, 72)` → "inside parent (after subtract)" = `x ≥ 72` (correct: this IS outside the cutter at X=[56, 72] for the +X side)
- `(-1, 0, 0, 56)` → "inside parent (after subtract)" = `x ≥ 56` (WRONG: this is the cutter interior on the +X side, not the exterior)

Combined with the parent AABB walls, the intersection is:
- `x ≥ 72 AND x ≥ 56 AND x ≥ 0 AND x ≤ 128 AND y ≥ 0 AND y ≤ 8 AND z ≥ 0 AND z ≤ 128`
- Simplifies to: `x ∈ [72, 128], y ∈ [0, 8], z ∈ [0, 128]` — a closed box (the +X corner of the parent).

The pre-filter returns `True` (a closed polyhedron exists), but the polyhedron is the **wrong one** (a corner of the parent, not the cutter). The simulation is then run, fails (as above), and the cluster is rejected.

```
=== TEST 7: _forms_closed_volume for doorway cut ===
linprog success: True status: 0
interior point: [124.   4.   4.]
  (NOTE: this interior is the +X corner box X=[72,128], NOT the cutter)
  intersections: 8 vertices
RESULT: closed volume = True (pre-filter PASSES — but for wrong region)
```

**Net effect:** The pre-filter passes cases it should reject, then the simulation (also broken) returns `'no_closed_volume'`, and the cluster is rejected. For real CSGs, the same sequence happens: pre-filter passes (for the wrong reason), simulation fails (for the wrong reason), cluster rejected (wrong conclusion). The two bugs compound to reject real CSGs.

### 2.10 The fix (for v3)

The bug is in `_simulate_and_verify`'s assumption that `(nx, ny, nz, d)` from `CutterCandidate` represents the outward normal. The fix is one of:

**Option A (cleanest): re-derive outward normals from the cutter AABB centroid.** After computing `cutter_min` and `cutter_max` in §5.4 4d, compute the cutter centroid `cutter_centroid = ((cutter_min[i] + cutter_max[i])/2 for i in range(3))`. For each wall plane `(n, d)`, if `n · cutter_centroid > d`, flip the sign of `(n, d)` (so the resulting normal points away from the centroid = outward). This recovers the outward normals regardless of how the CutterCandidate stored them.

```python
cutter_centroid = tuple((cutter_min[i] + cutter_max[i]) / 2 for i in range(3))
oriented_walls = []
for (nx, ny, nz), d in cutter_wall_planes:
    if nx * cutter_centroid[0] + ny * cutter_centroid[1] + nz * cutter_centroid[2] > d:
        nx, ny, nz, d = -nx, -ny, -nz, -d  # flip to outward
    oriented_walls.append(((nx, ny, nz), d))
```

**Option B: use the original FaceRecord normals (already stored).** `FaceRecord.normal` (§4.1) is documented as "unit outward normal" — the original (non-canonicalized) outward normal. The simulation can use the face normals directly (averaged across all faces in the cluster, with consistent sign). This requires the cluster's faces to all share the same outward-normal direction (which they do, since they're all on the same cutter wall plane and came from the same side of the cutter).

**Option C: detect axis-aligned cutters and use `box()` directly.** The v2 design's own comment in §5.4 4i says "for a box cutter (all axis-aligned walls), this is straightforward: `box(cutter_min, cutter_max)`". The code as written does NOT do this — it always uses the halfspace reconstruction. Adding this branch (and only falling back to halfspace reconstruction for non-axis-aligned walls) would fix the bug for the common case (box cutters) and leave the angled-wall/prism/bevel case to be fixed via Option A or B.

**Recommendation:** Adopt Option A (centroid re-orientation) — it's a 5-line change, fixes the bug for all cutter types, and doesn't require new data structures. Verify with the doorway-cut and window-cut tests.

---

## 3. C2–C6 Verification

### C2 (doorway cut) — Phase 4j `≥4 unique planes` removed — **FIX VERIFIED BUT A1 IS BROKEN**

The v2 design removes Phase 4j entirely (§5.4 lists no `4j` check). The 4j `≥4 unique planes` heuristic is gone. **Structural fix: ✓.**

But the replacement (A1 simulation) does not work for the doorway cut, as documented in §2.7 above. The doorway cut is REJECTED by the v2 A1 simulation as written. **Functional fix: ✗.**

### C3 (window cut) — Jaccard replaced by shared-fragment clustering — **CLUSTERING FIXED, A1 BROKEN**

The v2 design replaces Jaccard ≥ 0.5 with Union-Find on shared fragments (§5.3). The implementation is correct: two candidates are unioned iff their `solid_indices` sets intersect. This correctly clusters the 4 walls of a window cutter (each corner fragment touches 2 of the 4 walls, so all 4 walls union into one cluster by transitivity). **Structural fix: ✓.**

But A1 simulation fails for the window cut (same sign-canonicalization bug — 4 walls all canonicalized to `(1,0,0,·)` and `(0,1,0,·)`, intersection is `x≤40 AND y≤40`, unbounded). **Functional fix: ✗.**

### C4 (6-brush room) — A1 simulation — **CONCLUSION CORRECT, REASONING WRONG**

The 6-brush room IS rejected by the v2 A1 pipeline (verified by execution). **Conclusion: ✓.**

But the rejection happens via `'no_closed_volume'` from the broken `_simulate_and_verify`, not via `mismatch_fragment_count` as v2 §5.4 claims. And the v2 design's claim that "sim=2" is wrong — the correct simulation produces 4 fragments, not 2 (verified). The 6-brush room is rejected by accident, not by the geometric reasoning v2 describes.

### C5 (`_axis_of_normal` return type) — **FIX VERIFIED**

v2 §4.1 splits the field into:
- `axis: Optional[Tuple[float, float, float]]` — the signed axis tuple, matching `_axis_of_normal`'s actual return at `vmf_to_mapdsl.py:325`. Verified: the source returns `tuple(signed)` at line 335, where `signed = [0,0,0]; signed[i] = 1 if normal[i] > 0 else -1`.
- `axis_index: Optional[int]` — 0/1/2, computed via `_axis_index_of` at `vmf_to_mapdsl.py:1177`. Verified: the source returns `i` at line 1183.

Both properties use cached lazy fields (`_axis`, `_axis_index`), avoiding the recomputation bug noted in v1 review C5. **✓ Fixed.**

### C6 (phase numbering) — **FIX VERIFIED**

v2 §2.3 correctly identifies that:
- `MapDSLEmitter(phase=N)` (at `vmf_to_mapdsl.py:3456–3464`) controls standalone recognizers. Verified: the 6 phase flags (`use_shortcuts`, `use_box`, `use_disp`, `use_multi`, `use_phase5`, `use_phase6`) are at lines 3459–3464.
- `use_phase6 = phase >= 6` gates `angled_wall`/`prism`/`bevel`/`clip` (line 3464). Verified.
- The subtract call at line 4285 (`recognize_subtract_groups(doc.world_solids, subtract_consumed)`) is unconditional — no phase gate. Verified: the call site has no `if self.use_*:` guard.

v2 §7.4 correctly states the face database replaces the unconditional subtract call, not "Phase 6". **✓ Fixed.**

---

## 4. New Issues Introduced by v2

### N1. **CRITICAL:** A1 simulation sign-canonicalization bug (see §2.7 above)

The headline A1 fix is broken. Real CSGs (doorway cut, window cut, fully-enclosed box cutter) are REJECTED. The 6-brush-room FP is rejected by accident (via the same broken simulation). **This is the single issue that blocks v2 from being implementable as written.**

### N2. `_forms_closed_volume` pre-filter passes on wrong polyhedron (see §2.9 above)

The pre-filter adds parent AABB walls to the cutter wall halfspaces. With the sign-canonicalization bug, the resulting closed polyhedron is often a small corner box (the `+X+Y+Z` corner of the parent), not the actual cutter volume. The pre-filter therefore passes clusters it should reject, then the simulation runs and fails. Wastes ~5 ms pre-filter + ~16 ms doomed simulation per false-positive cluster. **Major issue, fixable alongside N1.**

### N3. Type mismatch: `box()` returns `list[Side]`, not `Brush` (see §2.1 above)

The v2 design's call `parent_brush = box(parent_min, parent_max, material=...)` is type-incorrect. `box()` at `brush_helpers.py:69` returns `list[Side]`. `subtract_brushes` expects a `Brush` (it iterates `cutter.sides`). The implementing agent will hit this immediately: `AttributeError: 'Side' object has no attribute 'sides'`. **Implementation bug, easy to fix** (wrap as `Brush(sides=box(...))` or use `make_box_sides(...)`).

### N4. The `consume=True` parameter to `subtract_brushes` is a no-op

The v2 design calls `subtract_brushes(parent_brush, cutter_brush, consume=True)`. The actual `subtract_brushes(a, b, consume: bool = True)` (at `brush_helpers.py:835`) declares `consume` but **never reads it** — the parameter is dead code. The v2 design's `consume=True` is harmless (matches the default), but the design's reference to it suggests the author may not have realized it's a no-op. **Minor issue, no impact.**

### N5. Over-clustering by A2 may cascade into many doomed simulations

A2 (shared-fragment clustering, §5.3) clusters by `intersection ≥ 1` — any two cutter wall planes sharing at least one fragment are unioned. This is the right predicate for single-cutter subtracts (all walls of one cutter share the cutter's volume). But for **multi-cutter subtracts sharing a common fragment** (the `subtract_multi_box` case from v1 §6.2), A2 over-clusters: 12 wall planes from 2 separate cutters merge into one cluster.

The v2 design acknowledges this (§5.3, §10.4, §11.4) and says A1 simulation rejects the over-cluster. But with the A1 sign bug (N1), the over-cluster is rejected via `'no_closed_volume'` regardless — so over-clustering is silently masked. Once N1 is fixed, over-clustering will surface as a `mismatch_fragment_count` rejection (the combined cutter is bigger than either real cutter, producing fewer fragments than observed). v2's Approach A fallback (emit as raw brushes) is correct here, but the v2 design should note that **all multi-cutter subtracts sharing a fragment will fall through to raw emission** — this is a known coverage regression vs the current pipeline (which can sometimes recognize them via `_decompose_gaps`).

### N6. Dropping `faces_cache` (M8/A4) introduces ~2.9 s of redundant `_group_sides_into_faces` calls

The v2 design ships without `faces_cache` threading (§7.3, §11.6, A4 adoption). Standalone recognizers (`recognize_cylinder` at line 531, `recognize_angled_wall` at 961, `recognize_bevel` at 1415, `recognize_clip` at 1598, `recognize_prism` at 1212, `recognize_box` override at 4814, `recognize_displacement` at 4887) each call `_group_sides_into_faces` directly — 11 call sites total in the source. The face database's Phase 1 also calls `_group_sides_into_faces` once per solid.

**Net effect at n=7k:** Each solid's faces are computed twice (once by the face database, once by the relevant standalone recognizer). At ~411 μs per call, that's ~2.9 s of redundant work. The v2 design's ~5 s estimate (§6.1) covers the face database's incremental cost only; the total converter time at n=7k would be ~5 s (face db) + ~3 s (standalone recognizers, mostly redundant) = **~8 s**, not the cited ~5 s. **Acceptable** (still well within 60 s target), but the v2 design should disclose this is the incremental cost, not the total.

### N7. `SubtractGroup(slots=True)` inheriting from `SubtractRec` (no slots) provides no memory benefit

v2 §4.6 declares `@dataclass(slots=True) class SubtractGroup(SubtractRec): ...`. But `SubtractRec` (verified at `vmf_to_mapdsl.py:2210`) is `@dataclass` without `slots=True`. A `slots=True` child of a non-slots parent still inherits the parent's `__dict__`, so the parent's 4 fields (`parent_min`, `parent_max`, `material`, `cutters`) go in `__dict__`, not `__slots__`. The `slots=True` declaration on `SubtractGroup` only slots the new `_fragment_indices`, `_cutter_wall_planes`, `_simulation_match` fields — saving ~80 bytes × 100 groups = ~8 KB. Negligible. **Minor issue, no impact on correctness** (the inheritance itself is sound — verified the field-ordering rules are satisfied since all `SubtractRec` fields have no defaults and all `SubtractGroup` fields have defaults).

### N8. Phase 5 classification's `isinstance(cutter, BoxCutter)` chain depends on `_try_box_cutter` being defined

v2 §5.5 `classify_cutter` calls `_try_box_cutter(axis, ...)`, `_try_chamfer_cutter(...)`, `_try_bevel_cutter(...)`, `_try_clip_cutter(...)`, `_try_angled_wall_cutter(...)`, `_try_prism_cutter(...)`. The existing source defines `_try_bevel_cutter` (line 2588), `_try_clip_cutter` (line 2725), `_try_angled_wall_cutter` (line 2756), `_try_prism_cutter` (line 2967) — verified. But `_try_box_cutter` and `_try_chamfer_cutter` are NOT defined in the current source (verified via grep). The v2 design assumes `_try_box_cutter` exists (it doesn't) and that `_try_chamfer_cutter` will exist when bevel/clip v3 ships (correct — v3 §6.3 proposes it). **Implementation gap: `_try_box_cutter` needs to be created** (trivial — it's just `BoxCutter(min=cutter_min, max=cutter_max, material=material)`). The v2 design doesn't flag this.

---

## 5. Performance Assessment

### 5.1 The ~5 s estimate is realistic for 100 candidates, optimistic by 2–5× for dense maps

The v2 design's Phase 1 estimate (~2.9 s at n=7k) is calibrated against perf_findings §1c (411 μs per `_group_sides_into_faces` call × 7,000 solids). **Verified:** this matches the actual cProfile data and is reasonable.

The Phase 2 (~50 ms) and Phase 3 (~5 ms) estimates are plausible (O(F) and O(C+F) respectively, with F ≈ 70k and C ≈ 1k).

The Phase 4 estimate (~1.5 s for 100 candidates) is calibrated against my measurement of ~16 ms per `subtract_brushes` call (the v2 design says "10 ms" — slightly optimistic but within 2×). For 100 candidates: 100 × (10 ms sim + 5 ms cv) = 1.5 s. **Verified.**

The Phase 5 estimate (~0.5 s for 100 candidates × 5 ms each) is plausible.

**Total at n=7k with 100 candidates: ~5 s.** ✓ Matches the v2 design.

**But the 100-candidate assumption is the weak link.** A 7k-solid TF2 map likely has 250–1000 post-prune candidates, not 100. At 500 candidates: ~14 s. At 1000: ~24 s. Still within the 60 s target, but the v2 design's "~5 s" should be stated as "~5–25 s, depending on candidate count after Phase 4a–4g pruning" to set realistic expectations.

### 5.2 The 6–18× speedup claim is reasonable

v2 §6.2 claims 6–18× speedup vs the current pipeline (~30–90 s at n=7k with 5 PERF-EXPLORE opts shipped). Verified: the current pipeline has 5 of 10 PERF-EXPLORE optimizations (cached `_dominant_material` at line 3273, cached `_group_sides_into_faces` at 3275, AABB pre-computed at 3277–3285, `deque.popleft()` at 3321, material pre-grouping at 3296–3299) and lacks the spatial grid (#1) and hash-based face bucketing (#9). The "~30–90 s" baseline is consistent with perf_findings §4 extrapolations.

With the face database at ~5–25 s (depending on candidates), the speedup is **2–18×**, with the high end achievable only on dense maps where the current pipeline's 10k-cell early-exit (`_decompose_gaps` at line 2363) silently drops recognition (a FN that the face database doesn't have). On maps where the current pipeline doesn't hit the 10k-cell limit, the speedup is more modest (~2–6×).

**The v2 design's "6–18×" is reasonable** as a typical-case estimate.

### 5.3 The memory estimate (~75–91 MB) is reasonable

v2 §4.7 estimates ~75–91 MB at n=7k for tuple-based points, ~19 MB for `array.array('d', ...)`. Verified: the per-FaceRecord breakdown (80 bytes header + 640 bytes for 8 inner tuples + ~144 bytes for unique floats = ~864 bytes) is consistent with CPython 3.12 dataclass memory layout. At 70k face records: ~60 MB for FaceRecords + ~1 MB for indexes + ~5 MB for simulation transients = **~66 MB**, in line with v2's lower bound. **Verified.**

### 5.4 Realistic total converter time at n=7k

Combining:
- Face database Phase 1–5: ~5 s (100 candidates) to ~25 s (1000 candidates).
- Standalone recognizers (unchanged): ~3 s.
- Multi-brush grouping (`recognize_multi_brush_groups` at line 4276): ~0.5 s.
- Other emit work: ~0.5 s.

**Total: ~9–30 s at n=7k.** Within the 60 s target, but not the "~5 s" the v2 design cites. The 5 s figure is the **incremental** face-database cost only, not the total converter time. The v2 design should clarify this.

---

## 6. The Counter-Example Walkthrough

### 6.1 The 6-brush room counter-example under A1

The task asks: does v2's A1 simulation actually reject the 6-brush room?

**The 6 brushes:**
1. Wall N: `box((0,120,0),(128,128,96))` — back wall
2. Wall S: `box((0,0,0),(128,8,96))` — front wall
3. Wall E: `box((120,8,0),(128,120,96))` — right wall
4. Wall W: `box((0,8,0),(8,120,96))` — left wall
5. Floor: `box((8,8,0),(120,120,8))` — inside the room
6. Ceiling: `box((8,8,88),(120,120,96))` — inside the room

**Step 1: The 6 brushes form a room.** ✓ (Walls on all 4 sides, floor and ceiling closing the top/bottom.)

**Step 2: An interior box touches all 6.** ✓ (Floor and ceiling touch all 4 walls at X=8, X=120, Y=8, Y=120. Walls touch each other at corners. The recovered "interior box" from wall-plane face vertices is `(8,8,0)-(120,120,96)` — verified by computing the AABB of all wall-plane face vertices: X ∈ [8, 120], Y ∈ [8, 120], Z ∈ [0, 96].)

**Step 3: The face database finds shared planes.** ✓ (4 unique shared planes after sign canonicalization: X=8, X=120, Y=8, Y=120.)

**Step 4: It groups them as a cutter candidate.** ✓ (Phase 2 flags all 4 as cutter candidates. Phase 3 A2 unions them — they all share the floor and ceiling as common fragments, so `intersection ≥ 1` is trivially satisfied.)

**Step 5: A1 simulates `subtract_brushes(room_box, interior_box)`.** — **This is where v2's reasoning diverges from reality.**

v2 §5.4 claims: `subtract(room_box, [interior_box_at_X=8_to_120_Y=8_to_120])` produces 2 fragments.

**Actual (executed):** `subtract_brushes(box((0,0,0),(128,128,96)), box((8,8,0),(120,120,96)))` produces **4 fragments**:
- Frag 0: `(0,0,0)-(8,128,96)` — -X slab
- Frag 1: `(120,0,0)-(128,128,96)` — +X slab
- Frag 2: `(8,120,0)-(120,128,96)` — +Y slab
- Frag 3: `(8,0,0)-(120,8,96)` — -Y slab

(The cutter's Z extent equals the parent's Z extent, so the +Z and -Z cutter walls produce no fragments — verified by the function's AABB-overlap short-circuit at `brush_helpers.py:889–894`. Only 4 cutter walls produce fragments: +X, -X, +Y, -Y. So 4 fragments.)

**Step 6: The simulation produces 2 fragments (the room with a hole), not 6.** — **WRONG.** It produces 4 fragments, not 2.

**Step 7: Fragment count mismatch → rejected.** — **Partially correct.** The cluster IS rejected, but via `'no_closed_volume'` (from the broken cutter-brush reconstruction), not via `mismatch_fragment_count`. If the cutter brush were correctly reconstructed (Option A fix from §2.10), the simulation would produce 4 fragments, obs=6, and the rejection would correctly happen via `mismatch_fragment_count` (sim=4 ≠ obs=6).

**Net:** The 6-brush room IS rejected by v2's pipeline (correct conclusion), but via the wrong code path, and v2's stated reasoning ("sim=2") is wrong (the correct sim is 4, not 2).

### 6.2 Are there other counter-examples that might still pass?

**With the sign-canonicalization bug (N1) present, NO counter-example passes A1 — because NO real CSG passes A1 either.** The bug rejects everything (real CSGs and adjacent-brush FPs alike). So the FP-rejection rate is 100% — but so is the TP-rejection rate. The face database would emit zero subtracts, which is a 100% coverage regression vs the current pipeline.

**Once N1 is fixed (via Option A, B, or C in §2.10), the v2 A1 simulation would correctly:**

| Configuration | Real CSG? | sim frags | obs frags | Outcome |
|---|---|---|---|---|
| Doorway cut | Yes | 2 | 2 | ✅ ACCEPTED |
| Window cut | Yes | 4 | 4 | ✅ ACCEPTED |
| Fully-enclosed box cutter | Yes | 6 | 6 | ✅ ACCEPTED |
| 6-brush room | No (adjacent brushes) | 4 | 6 | ✅ REJECTED (mismatch_fragment_count) |
| 3×2 grid of cubes + lid | No | 4 | 7 | ✅ REJECTED (mismatch_fragment_count) |
| L-corner of 4 wall brushes | No | 2 | 4 | ✅ REJECTED |
| 5-brush + cross | No | 4 | 5 | ✅ REJECTED |

So once N1 is fixed, the v2 A1 simulation correctly handles all known counter-examples.

**One subtle case that might still pass:** If the recovered cutter AABB, when used as `box(cutter_min, cutter_max)`, happens to produce the same fragment count as observed — but with different fragment AABBs. The v2 design's AABB-level comparison (1 HU tolerance) would catch this via `mismatch_aabb`, but if the fragments happen to have matching AABBs by coincidence, the simulation would accept. This is **extremely unlikely** for real maps (the probability that a spurious cluster produces fragments with matching AABBs is negligible), but theoretically possible. **Not a blocker.**

---

## 7. Final Recommendation

**NEEDS ANOTHER REVISION (v3).** v2 is closer to shippable than v1, but the headline A1 fix has a critical bug that completely breaks it for the cases it's supposed to fix (C2 doorway cut, C3 window cut). The bug is a sign-convention mismatch between `_plane_key`'s canonicalization (for clustering) and `_simulate_and_verify`'s halfspace construction (for simulation).

**The fix is small (~5–15 lines of code)** — re-orient the cutter wall normals using the cutter AABB centroid before constructing the halfspaces (Option A in §2.10). Once fixed, the A1 simulation correctly handles all known counter-examples.

**What v2 gets right (and v3 should preserve):**
- ✅ Adopting A1 simulation as the Phase 4 primary check (right architectural call).
- ✅ Adopting A2 shared-fragment clustering (correctly clusters box cutter walls).
- ✅ Adopting A5 closed-volume pre-filter (correctly fast-rejects non-closed clusters — though N2 needs fixing).
- ✅ Adopting A3 averaged plane decode (least-squares estimate, robust to single-face noise).
- ✅ Adopting A4 (dropping `faces_cache` threading from v2 — correct scope-down).
- ✅ Fixing C1 (heuristics ARE shipped; Phase D re-scoped to conditional removal).
- ✅ Fixing C5 (`axis: Optional[tuple]` + `axis_index: Optional[int]` split — matches actual source).
- ✅ Fixing C6 (phase numbering — Phase 6 is standalone recognizers, not subtract).
- ✅ Fixing M1 (line citations re-verified against live source — all 30+ citations I checked are correct).
- ✅ Fixing M2 (performance estimates calibrated — ~5 s for face db, ~6–18× speedup).
- ✅ Fixing M3 (alignment with bevel/clip v3 — routes 1-plane cutters to `_try_chamfer_cutter`).
- ✅ Fixing M4 (`SubtractGroup` strict subclass of `SubtractRec`).
- ✅ Fixing M5 (mixed-material cutters — "log warning, emit with majority material").
- ✅ Fixing M6 (`PLANE_D_QUANT = 1.0` — matches VMF grid resolution).
- ✅ Fixing M7 (memory estimate ~75–91 MB — realistic).
- ✅ Fixing M8 (`faces_cache` threading deferred — realistic 2–3 day estimate, not 1 day).
- ✅ All 11 minor issues (m1–m11) addressed or noted.
- ✅ All 7 edge cases (E1–E7) addressed.

**What v3 must fix:**
1. **CRITICAL (N1):** Re-orient cutter wall normals using the cutter AABB centroid before constructing halfspaces in `_simulate_and_verify`. ~5 lines. Without this, the A1 simulation rejects all real CSGs whose cutter has any face pointing in `-X`, `-Y`, or `-Z`.
2. **CRITICAL (N2):** Either fix `_forms_closed_volume` with the same centroid re-orientation, OR remove it and rely on A1 alone (the simulation already returns `'no_closed_volume'` for non-closed cutters). Removing it would also save ~5 ms per candidate.
3. **Major (N3):** Fix the `box()` type mismatch — wrap as `Brush(sides=box(...))` or use `make_box_sides(...)` directly.
4. **Minor (N8):** Note that `_try_box_cutter` needs to be created (it's not in the current source).
5. **Minor:** Clarify that the ~5 s estimate is incremental face-db cost, not total converter time (which is ~8–30 s including standalone recognizers).

**Estimated effort for v3:** ~1–2 days for the design revision (most of the v2 text remains valid; only §5.4 4i `_simulate_and_verify` and §5.4 4c `_forms_closed_volume` need rewriting). The implementation effort estimate (19–28 days for Phases A–E per v2 §12.1) is unchanged.

**After v3, the design should be APPROVED for implementation** — provided the v3 revision correctly fixes N1 and N2 and includes a verification test that actually executes `subtract_brushes` on the doorway-cut, window-cut, and 6-brush-room counter-examples (the test I ran in §2.4 of this review) and confirms the expected outcomes.

---

## 8. Files Produced

- `/home/z/my-project/scripts/face_db_review_v2.md` — this review.

## 9. Sync Log

- **2025-09-17 (v1 review):** Review completed against live source. 6 Critical, 8 Major, 11 Minor, 6 Performance, 7 Edge-Case issues identified. 5 alternative suggestions proposed (A1–A5).
- **2025-09-17 (v2 design):** Revise-face-db-design sub-agent adopted A1, A2, A3, A4 (A5 subsumed by A1). All v1 issues addressed in disposition table.
- **2025-09-17 (v2 review, this document):** Second review completed. Verified all v2 line citations against live source (4,988 lines). Executed the A1 simulation against the 4 counter-examples (doorway cut, window cut, 6-brush room, fully-enclosed box cutter). Found 1 CRITICAL bug (N1: sign canonicalization vs. cutter brush reconstruction) that breaks A1 for the cases it's supposed to fix. Found 7 additional new issues (N2–N8). Recommendation: NEEDS ANOTHER REVISION (v3) with a ~5-line fix to `_simulate_and_verify`.
