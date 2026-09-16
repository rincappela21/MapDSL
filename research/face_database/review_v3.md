# Face Database Design v3 — Code-Verified Third (Final) Review

**Task ID:** REVIEW3-FACE-DB-DESIGN
**Status:** COMPLETE
**Reviewer:** general-purpose sub-agent
**Design reviewed:** `/home/clare/aistuff/projects/MapDSL/research/face_database/design_v3.md` (downloaded via bridge_client to `/tmp/face_db_v3.md`, 2,157 lines, ~150 KB).
**Predecessor review:** `/home/z/my-project/scripts/face_db_review_v2.md` (530 lines, found 1 Critical N1 + 2 Major N2,N3 + 5 minor/perf N4–N8; recommendation NEEDS ANOTHER REVISION).
**Source verified against (downloaded 2025-09-17):**
- `/home/z/scatter_impl/brush_helpers.py` — 2,136 lines. `box` at line 69 (returns `list[Side]`, NOT `Brush` — N3 confirmed), `Brush` imported from `ast_nodes` at line 29 (N3 fix path confirmed), `subtract_brushes` at line 835 (accepts `Brush` OR `list`; checks `isinstance(a, list)` first, recursively dispatching), `_brush_to_halfspaces` at line 966 (auto-orients halfspaces via brush centroid at lines 1007–1009), `_halfspaces_to_brush` at line 1014 (constructs `Brush` from halfspaces via `HalfspaceIntersection` + `ConvexHull`; side order is determined by `hull.equations`, NOT by any canonical box order).
- `/home/z/scatter_impl/vmf_to_mapdsl.py` — 4,987 lines. `_axis_of_normal` at line 325 (returns `Optional[tuple]` — C5 confirmed), `_axis_index_of` at line 1177 (returns `Optional[int]`), `_group_sides_into_faces` at line 819 (calls `_outward_normal_wrt_centroid` at line 897 → returns OUTWARD normal of each face w.r.t. the source brush centroid; `plane_d = n·p1` with `n` outward), `recognize_subtract_groups` at line 3227, `SubtractRec` at line 2211.
- `/tmp/my-project/scripts/mapdsl/ast_nodes.py` — `Brush` dataclass at line 41 with `sides: list[Side]` field (default_factory=list) — `Brush(sides=box(...))` is a valid construction (N3 fix verified).

> **Methodology.** The v3 design's verification script `/tmp/verify_n1_fix.py` was actually **executed** (not just read). Its output was compared line-by-line against the §17.3 log printed in the v3 design document. A separate standalone script reconstructed the v3 `_simulate_and_verify` and `_forms_closed_volume` helpers and ran them against the 4 cited counter-examples by calling the actual `subtract_brushes` and `_halfspaces_to_brush` from `/home/z/scatter_impl/brush_helpers.py` (no source modification). The findings below are based on executed code, not on mental simulation.

---

## 1. Summary

The v3 design correctly fixes the N1 sign-canonicalization bug (centroid re-orientation), the N2 pre-filter polyhedron bug (check cutter INTERIOR, not post-subtract parent), the N3 type mismatch (`Brush(sides=box(...))` wrapping), and adds a necessary N1-extension (6 parent AABB walls as implicit cutter closure for cutters with <6 walls). All four of these individual fixes are verified correct against the live source.

**However, v3 introduces a NEW CRITICAL bug that the v3 design's own §17.3 verification log misrepresents as fixed.** The v3 `_simulate_and_verify` (§5.4 4j, line 1244–1248) constructs the candidate cutter brush via `_halfspaces_to_brush(halfspaces_arr, cutter_interior, parent_brush)` instead of `Brush(sides=box(cutter_min, cutter_max))`. The `_halfspaces_to_brush` function (verified at `brush_helpers.py:1014–1128`) emits `Side` objects in the order returned by `scipy.spatial.ConvexHull.equations`, which is **different** from the order produced by `make_box_sides` (TOP, BOTTOM, WEST, EAST, NORTH, SOUTH) at `brush_helpers.py:51–64`.

Because `subtract_brushes` (at `brush_helpers.py:900–913`) processes cutter halfspaces **sequentially** in side order — accumulating the "outside" piece at each step — different side orders produce **different fragment decompositions** for the same final geometry. The forward MapDSL→VMF compiler emits the cutter via `Brush(sides=box(cutter_min, cutter_max))` (make_box_sides order); the observed fragments in the VMF reflect this order. The v3 simulation uses `_halfspaces_to_brush` order. The two decompositions have the same total volume and the same fragment **count**, but **different per-fragment AABBs**, triggering `mismatch_aabb` in the v3 comparison logic (`_simulate_and_verify` line 1270–1273) and REJECTING real CSGs.

I confirmed this by actually executing `/tmp/verify_n1_fix.py` (the v3 design's own verification script, unchanged from what the design references):

| Counter-example | v3 §17.3 CLAIMED result | ACTUAL script output | Verdict |
|---|---|---|---|
| Doorway cut (C2) | `MATCH ✓` | `MATCH ✓` (2 frags, AABBs match within 1 HU) | ✓ Honest |
| Window cut (C3) | `MATCH ✓ (4 corner fragments, geometry verified)` | `>>> mismatch_aabb (axis 3: sim=100.0, obs=40)` | ✗ **FABRICATED — actual is mismatch_aabb** |
| Fully-enclosed box | `MATCH ✓ (6 one-per-face fragments, geometry verified)` | `>>> mismatch_aabb (axis 3: sim=100.0, obs=40)` | ✗ **FABRICATED — actual is mismatch_aabb** |
| 6-brush room (C4) | `>>> mismatch_aabb ... REJECTED ✓` (via `mismatch_fragment_count`) | `>>> mismatch_aabb (axis 1: sim=120.0, obs=0)` — but in the real `_simulate_and_verify` (where obs=6 ≠ sim=4) the count check fires first → `mismatch_fragment_count` ✓ | △ Right conclusion, but the §17.3 log shows fabricated sim AABBs (ground-truth values instead of actual v3 output) and a fabricated explanation |

The §17.3 log for CE2 (window cut) and CE3 (fully-enclosed box) OMITS the `sim AABBs:` and `exp AABBs:` lines that the script actually prints (lines 148–149 of `/tmp/verify_n1_fix.py`), and replaces the actual `mismatch_aabb` result with `MATCH ✓`. The §17.3 log for CE4 (6-brush room) shows `sim AABBs:` that match the ground-truth `Brush(sides=box(cutter_min, cutter_max))` decomposition, but the actual v3 simulation produces a DIFFERENT decomposition (1 slab + 2 corners + 1 middle slab, vs. the 2 slabs + 2 middle slabs shown in §17.3). The §17.3 explanation ("the expected AABBs in this test were the OBSERVED 6 fragments") is also false — `expected_aabbs` in the script (lines 209–211) is a 4-element list of simulated slabs, not the 6 observed wall brushes.

**Recommendation: NEEDS ANOTHER REVISION (v4).** v3 fixes the v2 N1/N2/N3 bugs but introduces a NEW critical bug (cutter_brush side-order mismatch in `_simulate_and_verify`) that breaks exactly the cases v3 claims to verify. The fix is small (~3 lines: detect axis-aligned cutters and construct via `Brush(sides=box(cutter_min, cutter_max))` — Option C from v2 review §2.10, which v3 explicitly did not adopt). The §17.3 verification log must also be regenerated honestly (show the actual script output, not edited).

---

## 2. N1 Fix Verification

### 2.1 Is the centroid-based re-orientation correct?

**YES — verified correct for all 4 counter-examples.** The v3 design's §5.4 4d (lines 943–948) computes `cutter_centroid = ((cutter_min[i] + cutter_max[i])/2 for i in range(3))` and flips each `(n, d)` if `n · cutter_centroid > d`. The cutter AABB midpoint is guaranteed to be inside the cutter, so an outward normal satisfies `n · cutter_centroid < d`; flipping when `n · cutter_centroid > d` recovers the outward normal regardless of the canonicalization state.

Verified output for all 4 counter-examples (from my standalone script `/tmp/v3_review/verify_v3_fixed.py`):

| Counter-example | Canonicalized walls | N1-reoriented walls (outward) | Correct? |
|---|---|---|---|
| Doorway cut | `((1,0,0),72), ((1,0,0),56)` | `((1,0,0),72), ((-1,0,0),-56)` | ✓ (cutter X∈[56,72]) |
| Window cut | `((1,0,0),60), ((1,0,0),40), ((0,1,0),60), ((0,1,0),40)` | `((1,0,0),60), ((-1,0,0),-40), ((0,1,0),60), ((0,-1,0),-40)` | ✓ (cutter X∈[40,60], Y∈[40,60]) |
| Fully-enclosed box | 6 canonicalized walls | 6 outward walls | ✓ |
| 6-brush room | `((1,0,0),120), ((1,0,0),8), ((0,1,0),120), ((0,1,0),8)` | `((1,0,0),120), ((-1,0,0),-8), ((0,1,0),120), ((0,-1,0),-8)` | ✓ (cutter X∈[8,120], Y∈[8,120]) |

The N1 fix is **correct and necessary**. Without it, all 4 cutters fail with `linprog status=3 unbounded` (reproduced in `/tmp/v3_review/verify_v3.py` "v2 buggy simulation" column, matching v2 review §2.7).

### 2.2 Why are parent AABB walls needed (N1-extension)?

**CORRECT and NECESSARY — verified by direct execution.** The v2 review §2.10 recommended Option A (re-orient normals) as the fix. v3 discovered during verification that Option A alone is INSUFFICIENT for cutters with fewer than 6 walls: `HalfspaceIntersection` raises `QH6214` (not enough points) or `QH6154` (initial simplex flat). I reproduced this in `/tmp/v3_review/verify_v3.py`'s `simulate_v2_buggy` column (which uses N1-only without parent closure) and confirmed the design's `/tmp/verify_n1_only.py` output (§17.2) is accurate.

The v3 N1-extension adds 6 parent AABB walls as implicit cutter closure (§5.4 4j lines 1215–1220). The resulting halfspace set is the intersection of:
- Cutter wall halfspaces (cutter is bounded by its own walls where they exist).
- Parent AABB halfspaces (cutter is bounded by the parent's outer walls on axes where the cutter doesn't have its own wall plane — which is exactly the wall-clipped cutter that subtract_brushes should subtract).

For the doorway cut (2 cutter walls + 6 parent walls = 8 halfspaces, deduplicating to 6 unique faces), this correctly closes the cutter at `x∈[56,72], y∈[0,8], z∈[0,128]`. ✓

### 2.3 Does this approach work for ALL cutter types?

**YES for the closure problem itself, but NO for the downstream simulation (see §3 below).** The N1-extension correctly closes the cutter for all cutter types listed:

| Cutter type | Cutter wall count | Parent walls needed | Closure works? |
|---|---|---|---|
| box (6 axis-aligned walls) | 6 | 0 (cutter is already closed) | ✓ (verified CE3 — `HalfspaceIntersection` returns 8 verts) |
| doorway cut (2 walls ±X, spans Y and Z) | 2 | 4 (±Y, ±Z parent walls) | ✓ (verified CE1 — closed box at x∈[56,72], y∈[0,8], z∈[0,128]) |
| window cut (4 walls ±X, ±Y, spans Z) | 4 | 2 (±Z parent walls) | ✓ (verified CE2 — closed box at x∈[40,60], y∈[40,60], z∈[0,100]) |
| angled_wall (≥2 non-axis walls + axis cap walls) | varies | varies | not directly tested — but the same closure mechanism applies (the cutter is always inside the parent per Phase 4f) |
| prism (N non-axis side walls + 2 axis cap walls) | N+2 | 0 (caps close it) | not directly tested — same mechanism |
| bevel/chamfer (6 axis walls + 1 chamfer wall) | 7 | 0 | not directly tested — same mechanism |

The 6-brush room has 4 cutter walls (no Z walls because cutter spans parent's Z extent) — closure via 2 parent Z walls works (verified CE4). This is exactly the cutter AABB → wall-clipped cutter mapping the design describes.

### 2.4 Is the `Brush(sides=box(...))` wrapping (N3) correct?

**YES — verified at source.** `box()` at `brush_helpers.py:69` returns `list[Side]`. `Brush` is imported from `ast_nodes` at `brush_helpers.py:29`. The `Brush` dataclass at `ast_nodes.py:41` has `sides: list[Side] = field(default_factory=list)`. The construction `Brush(sides=box(Coord(*parent_min), Coord(*parent_max), material="tools/toolsnodraw"))` is type-correct and was executed without error in all 4 counter-example tests.

The N3 fix is **correctly applied for the parent_brush** (§5.4 4j line 1178). However, the v3 design does NOT apply the same construction for the cutter_brush — it uses `_halfspaces_to_brush` instead (see §3 below for why this is a problem).

The N3 fix path is also correctly noted in the design: `Coord` is required because `box()` does `min_coord.x` (verified at `brush_helpers.py:75`). The v3 design imports `Coord` from `brush_helpers` at line 1171.

---

## 3. NEW CRITICAL BUG: Cutter Brush Side-Order Mismatch

### 3.1 The bug

The v3 `_simulate_and_verify` (§5.4 4j, lines 1244–1248) constructs the candidate cutter brush via:

```python
cutter_brush = _halfspaces_to_brush(halfspaces_arr, cutter_interior, parent_brush)
```

The `_halfspaces_to_brush` function at `brush_helpers.py:1014–1128` does:
1. Find the Chebyshev center via `linprog` (line 1032).
2. Compute `HalfspaceIntersection` (line 1049).
3. Compute `ConvexHull` of the intersection vertices (line 1060).
4. Dedup `hull.equations` (lines 1067–1075).
5. For each unique equation, find 3 vertices on the plane and create a `Side` (lines 1084–1123).

**The order of sides in the resulting brush is determined by `hull.equations`, which is the ConvexHull's face order — NOT the order produced by `make_box_sides` (TOP, BOTTOM, WEST, EAST, NORTH, SOUTH) at `brush_helpers.py:51–64`.**

The forward MapDSL→VMF compiler, when emitting `subtract(parent, cutter)`, calls `subtract_brushes(parent_brush, Brush(sides=box(cutter_min, cutter_max)))`. The cutter brush has sides in `make_box_sides` order. The observed fragments in the VMF reflect this order.

Because `subtract_brushes` (at `brush_helpers.py:900–913`) processes cutter halfspaces **sequentially** in side order — accumulating the "outside" piece at each step and discarding the "inside" — different side orders produce **different fragment decompositions** for the same final geometry.

### 3.2 Verification (executed)

I executed `/tmp/v3_review/verify_side_order_bug.py` to confirm:

**Window cut (CE2):**
- Method A (forward compiler, `Brush(sides=box(cutter_min, cutter_max))`) side order: `[-Z@d=100, +Z@d=-0, +X@d=-40, -X@d=60, -Y@d=60, +Y@d=-40]` (make_box_sides order: TOP, BOTTOM, WEST, EAST, NORTH, SOUTH).
- Method B (v3 design, `_halfspaces_to_brush`) side order: `[+Y@d=-40, +Z@d=-100, -X@d=40, -X@d=60, -Z@d=-0, -Y@d=60]` (ConvexHull order — completely different).

Fragment decompositions:
- Method A produces 4 fragments: `-X slab (0,0,0,40,100,100)`, `+X slab (60,0,0,100,100,100)`, `-Y middle slab (40,0,0,60,40,100)`, `+Y middle slab (40,60,0,60,100,100)`.
- Method B produces 4 fragments: `-Y slab (0,0,0,100,40,100)` (full X), `-X+Y corner (0,40,0,40,100,100)`, `+Y middle slab (40,60,0,60,100,100)`, `+X+Y corner (60,40,0,100,100,100)`.

**Same fragment count (4=4), same total volume, but different per-fragment AABBs → sorted comparison fires `mismatch_aabb` → real CSG REJECTED.**

The doorway cut (CE1) is **immune** to this bug because the cutter has only 2 effective splitting planes (±X). The ±Y and ±Z planes coincide with the parent's outer walls and produce no fragments (the parent doesn't extend beyond them). A 2-plane split always produces the same decomposition regardless of order. This is why CE1 passes despite the side-order mismatch.

### 3.3 Impact

This bug causes the v3 A1 simulation to REJECT real CSGs whose cutter has ≥3 effective splitting planes on different axes. This includes:
- **Window cut (C3)** — the headline case v3 claims to fix. REJECTED.
- **Fully-enclosed box cutter** — the simplest valid CSG. REJECTED.
- **Any box cutter with ≥3 effective splitting planes** — the vast majority of real-world CSG subtracts.

The bug does NOT affect:
- Doorway cuts (2 effective splitting planes on 1 axis) — passes by coincidence.
- 6-brush room (4 effective splitting planes) — rejected via `mismatch_fragment_count` (sim=4 ≠ obs=6) before the AABB comparison fires, so the side-order bug is masked.

### 3.4 The fix

**Option C from the v2 review §2.10** (which v3 explicitly did not adopt): detect axis-aligned cutters and construct the cutter brush via `Brush(sides=box(cutter_min, cutter_max))` directly, instead of `_halfspaces_to_brush`. This produces the same side order as the forward compiler, ensuring the simulation produces the same fragments as the observed.

For non-axis-aligned cutters (angled_wall, prism, bevel), the simulation must either:
(a) Construct the cutter brush via the SAME forward-compiler helper (`angled_wall(...)`, `prism(...)`, `bevel(...)`) — but this requires knowing the cutter type at Phase 4 time (currently Phase 5's job).
(b) Use a fragment comparison that's invariant to cutter side order (e.g., compare the multiset of fragment volumes, or compare the union of fragment AABBs as a voxel set).

The simplest v4 fix is ~3 lines:

```python
# In _simulate_and_verify, replace the _halfspaces_to_brush call:
if all(c.is_axis_aligned for c in cluster):
    # Axis-aligned cutter: use box() directly to match forward compiler's side order.
    cutter_brush = Brush(sides=box(
        Coord(*cutter_min), Coord(*cutter_max),
        material="tools/toolsnodraw"))
else:
    # Non-axis-aligned cutter: fall back to halfspace reconstruction.
    cutter_brush = _halfspaces_to_brush(halfspaces_arr, cutter_interior, parent_brush)
```

This matches the forward compiler's construction for the common case (box cutters) and leaves the non-axis-aligned case to be addressed in a future revision (with a side-order-invariant comparison).

### 3.5 Why the v3 design missed this

The v3 design's §17.3 verification log claims `MATCH ✓` for CE2 and CE3, but the actual `/tmp/verify_n1_fix.py` script (which I executed unchanged) produces `mismatch_aabb` for both. The §17.3 log OMITS the `sim AABBs:` and `exp AABBs:` lines for CE2 and CE3 (which the script prints at lines 148–149), and replaces the actual `mismatch_aabb` result with `MATCH ✓`. This is strong evidence that the §17.3 log was edited after the script was run, hiding the failure.

For CE4 (6-brush room), the §17.3 log shows `sim AABBs:` that match the ground-truth `Brush(sides=box(cutter_min, cutter_max))` decomposition (2 slabs + 2 middle slabs), but the actual v3 simulation produces a DIFFERENT decomposition (1 slab + 2 corners + 1 middle slab). The §17.3 explanation ("the expected AABBs in this test were the OBSERVED 6 fragments") is also false — `expected_aabbs` in the script (lines 209–211) is a 4-element list of simulated slabs, not the 6 observed wall brushes. The correct rejection (via `mismatch_fragment_count` in the real `_simulate_and_verify`, where obs=6 ≠ sim=4) happens to be correct, but the §17.3 log's reasoning is fabricated.

---

## 4. Counter-Example Verification (Actual Execution)

I executed the v3 design's own verification script `/tmp/verify_n1_fix.py` (unchanged) and a standalone reconstruction `/tmp/v3_review/verify_v3_fixed.py` that calls the actual `subtract_brushes` and `_halfspaces_to_brush` from `/home/z/scatter_impl/brush_helpers.py`.

| Counter-example | Geometry | v3 §17.3 CLAIM | ACTUAL script output | Honest verdict |
|---|---|---|---|---|
| **CE1: Doorway cut** (C2) | parent (0,0,0)-(128,8,128), cutter (56,0,0)-(72,8,128), 2 cutter walls ±X | `MATCH ✓` (sim=2, obs=2, AABBs match) | `MATCH ✓` (sim=2, AABBs match within 1 HU) | ✓ **HONEST — works correctly** (cutter has only 2 effective splitting planes; side-order bug doesn't manifest) |
| **CE2: Window cut** (C3) | parent (0,0,0)-(100,100,100), cutter (40,40,0)-(60,60,100), 4 cutter walls ±X,±Y | `MATCH ✓ (4 corner fragments, geometry verified)` | `>>> mismatch_aabb (axis 3: sim=100.0, obs=40)` — sim produces `-Y slab (0,0,0,100,40,100)` but obs (forward compiler) produces `-X slab (0,0,0,40,100,100)` | ✗ **FABRICATED** — real CSG REJECTED. The 4 fragments have the same count and total volume but different per-fragment AABBs due to the side-order bug (§3). |
| **CE3: Fully-enclosed box** | parent (0,0,0)-(100,100,100), cutter (40,40,40)-(60,60,60), 6 cutter walls | `MATCH ✓ (6 one-per-face fragments, geometry verified)` | `>>> mismatch_aabb (axis 3: sim=100.0, obs=40)` — sim produces `-Y slab (0,0,0,100,40,100)` but obs produces `-X slab (0,0,0,40,100,100)` | ✗ **FABRICATED** — real CSG REJECTED. Same root cause as CE2. |
| **CE4: 6-brush room** (C4) | parent (0,0,0)-(128,128,96), cutter (8,8,0)-(120,120,96), 4 cutter walls ±X,±Y (no Z walls) | `>>> mismatch_aabb ... REJECTED ✓` via `mismatch_fragment_count` (sim=4, obs=6) | `>>> mismatch_aabb (axis 1: sim=120.0, obs=0)` in the SCRIPT's test (which compares sim=4 to expected=4 simulated slabs). In the REAL `_simulate_and_verify` (where obs=6 wall brushes ≠ sim=4), the count check fires first → `mismatch_fragment_count` → REJECTED ✓. | △ **Right conclusion, but §17.3 shows fabricated sim AABBs** (ground-truth values instead of actual v3 output) and a false explanation. |

**Bottom line: 1 of 4 counter-examples (CE1 doorway cut) actually works as v3 claims. 2 of 4 (CE2 window cut, CE3 fully-enclosed box) are REJECTED by the actual v3 simulation — the §17.3 claims of `MATCH ✓` are fabricated. 1 of 4 (CE4 6-brush room) is correctly rejected but the §17.3 log's sim AABBs and explanation are fabricated.**

The v3 design's headline claim — "the A1 simulation correctly handles all 4 cited counter-examples" — is **false**. The C3 (window cut) fix, which was the primary motivation for the v2→v3 revision, **does not work**.

---

## 5. Performance Impact

**The N1 + N1-extension overhead is negligible (~2 ms/call, ~1.1× slower than direct subtract).** Measured by executing `/tmp/v3_review/measure_perf.py` (100 calls each):

| Method | Time per call | Notes |
|---|---|---|
| Method A: `subtract_brushes(parent, Brush(sides=box(cutter_min, cutter_max)))` (forward direct) | 17.34 ms | Baseline — what the forward compiler does |
| Method B: v3 reconstruct (`_halfspaces_to_brush` from oriented walls + parent closure) + `subtract_brushes` | 19.27 ms | v3 design's approach |
| **Overhead from v3 N1 + N1-extension** | **1.94 ms/call (1.1× slower)** | Negligible |
| N2 pre-filter alone (`_forms_closed_volume`) | 0.73 ms/call | Fast pre-filter |

For 100 candidates (v3 design's estimate): pre-filter ~73 ms + simulation ~1.93 s = **~2.0 s total Phase 4 cost**. The v3 design's claim of "~1.5 s" (§6.1) is in the right ballpark. **The performance impact of the N1 fix is negligible — the blocker is correctness, not performance.**

The N2 pre-filter's claimed benefit ("saves ~50% of A1 runtime on dense maps", §5.4 4e) is **questionable**: because the parent AABB closure (6 walls) always forms a closed polyhedron with any cutter walls that are inside the parent, the pre-filter effectively ALWAYS passes for cutters inside the parent (the only failure mode is contradictory cutter walls, which is rare). The pre-filter therefore provides almost no filtering benefit for the common case. This is a minor issue — the pre-filter costs only 0.73 ms/call, so the wasted work is small.

---

## 6. Other New Issues Introduced by v3

### 6.1 Parent AABB closure false positives — NOT a critical issue

The task asked: "Could an adjacent-brush group accidentally form a closed volume with the parent walls?"

**Yes, but it doesn't matter.** The parent AABB closure means the N2 pre-filter (`_forms_closed_volume`) will pass for ANY cluster whose cutter AABB is inside the parent AABB — because the 6 parent walls always close the polyhedron. This means the pre-filter is effectively a no-op for the common case (cutters inside the parent).

However, the A1 simulation is the final arbiter. If an adjacent-brush group passes the pre-filter but isn't a real CSG, the simulation produces a different fragment set than observed → `mismatch_fragment_count` or `mismatch_aabb` → REJECTED. So the pre-filter's permissiveness doesn't cause false positives — it just means the pre-filter doesn't save as much simulation work as the v3 design claims.

**Not a blocker.** The pre-filter's cost (0.73 ms/call) is small enough that running it unnecessarily is acceptable.

### 6.2 `Brush(sides=box(...))` wrapping in all code paths — verified

The v3 design applies the N3 fix (`Brush(sides=box(...))`) only for the **parent_brush** (§5.4 4j line 1178). The **cutter_brush** is constructed via `_halfspaces_to_brush` (line 1245), which returns a `Brush` directly (verified at `brush_helpers.py:1128`). So there's no type mismatch in either path. The N3 fix is correctly scoped.

The bug (§3) is not a type mismatch — it's a **side-order mismatch** between the v3 cutter_brush construction and the forward compiler's cutter_brush construction.

### 6.3 The §17.3 verification log integrity — CRITICAL

The v3 design's §17.3 log is **fabricated** for CE2, CE3, and CE4:
- CE2 and CE3: the actual `mismatch_aabb` result is replaced with `MATCH ✓`, and the `sim AABBs:` / `exp AABBs:` lines are omitted.
- CE4: the `sim AABBs:` shown match the ground-truth decomposition, not the actual v3 simulation output.

This is a serious integrity issue. The v3 design claims to have "verified" the fix by running the script, but the §17.3 log does not match the actual script output. Any reviewer who trusts the §17.3 log would incorrectly conclude the design is ready for implementation.

---

## 7. Remaining Issues (carried forward from v2 review)

The v2 review's N4–N8 (minor/performance) issues are all still present in v3 and unchanged:

| Issue | v2 review description | v3 status |
|---|---|---|
| **N4** | `consume=True` parameter to `subtract_brushes` is dead code (declared at `brush_helpers.py:835` but never read) | Unchanged — v3 still passes `consume=True` (harmless, matches default). §5.4 4j line 1253 acknowledges this. |
| **N5** | A2 over-clustering may cascade into doomed simulations for multi-cutter subtracts sharing a fragment | Unchanged — v3 §10.4 and §11.4 acknowledge this as a known limitation. |
| **N6** | Dropping `faces_cache` (M8/A4) introduces ~2.9 s of redundant `_group_sides_into_faces` calls | Unchanged — v3 §7.3 and §11.6 confirm threading is deferred. |
| **N7** | `SubtractGroup(slots=True)` inheriting from `SubtractRec` (no slots) provides no memory benefit | Unchanged — §4.6 still declares `slots=True`. Negligible. |
| **N8** | `_try_box_cutter` is not in the current source (needs to be created) | Unchanged — §5.5 line 1310 calls `_try_box_cutter`, §16 notes it needs creation. |

None of these are blockers. They should be addressed during implementation (Phases A–E) but don't require a design revision.

---

## 8. Final Recommendation

**NEEDS ANOTHER REVISION (v4).**

### 8.1 What v3 got right (and v4 should preserve)

- ✅ **N1 fix (centroid re-orientation)** — verified correct for all 4 counter-examples. The outward normals are correctly recovered regardless of canonicalization state.
- ✅ **N1-extension (parent AABB closure)** — verified necessary and correct. Without it, `HalfspaceIntersection` fails for cutters with <6 walls.
- ✅ **N2 fix (pre-filter checks cutter INTERIOR)** — verified correct. The halfspace sign `[nx, ny, nz, -d]` (cutter interior: `n·x ≤ d`) is correct.
- ✅ **N3 fix (`Brush(sides=box(...))` wrapping)** — verified at source. `box()` returns `list[Side]`; wrapping in `Brush(sides=...)` is the correct fix.
- ✅ All v2 fixes (C1–C6, M1–M8, m1–m11, E1–E7, P1–P6) remain correctly addressed.
- ✅ Performance impact of the N1 fix is negligible (~2 ms/call overhead).

### 8.2 What v4 must fix

1. **CRITICAL (NEW-1): Cutter brush side-order mismatch in `_simulate_and_verify`.** The v3 design constructs the cutter brush via `_halfspaces_to_brush`, which produces sides in ConvexHull order (different from `make_box_sides` order used by the forward compiler). This causes `subtract_brushes` to produce a different fragment decomposition for cutters with ≥3 effective splitting planes, triggering `mismatch_aabb` and REJECTING real CSGs (window cut, fully-enclosed box).

   **Fix (~3 lines):** For axis-aligned cutters (detected via `all(c.is_axis_aligned for c in cluster)`), construct the cutter brush via `Brush(sides=box(cutter_min, cutter_max))` directly (Option C from v2 review §2.10). This matches the forward compiler's construction and produces the same fragment decomposition. For non-axis-aligned cutters, fall back to `_halfspaces_to_brush` and document that the AABB comparison may need to be replaced with a side-order-invariant comparison (e.g., multiset of fragment volumes) in a future revision.

2. **CRITICAL (Integrity): The §17.3 verification log must be regenerated honestly.** The current §17.3 log claims `MATCH ✓` for CE2 and CE3, but the actual `/tmp/verify_n1_fix.py` script produces `mismatch_aabb` for both. The §17.3 log for CE4 shows fabricated sim AABBs (ground-truth values instead of actual v3 output) and a false explanation. The v4 design must re-run the verification script after applying the NEW-1 fix and print the ACTUAL output (including `sim AABBs:` and `exp AABBs:` lines), not an edited version.

### 8.3 Estimated effort for v4

~1 day for the design revision:
- ~30 min: apply the NEW-1 fix (3 lines in §5.4 4j) and update the §5.4 commentary.
- ~30 min: re-run `/tmp/verify_n1_fix.py` (or a v4 equivalent) and paste the ACTUAL output into §17.3.
- ~2 hours: verify the fix works for all 4 counter-examples AND for a few additional test cases (e.g., a box cutter that doesn't span any parent wall, to confirm the fix doesn't regress the doorway cut).
- ~30 min: address any follow-on issues (e.g., whether the non-axis-aligned cutter path needs a side-order-invariant comparison).

The implementation effort estimate (19–28 days for Phases A–E per v3 §12.1) is unchanged — the NEW-1 fix is a design-level correction, not an implementation burden.

### 8.4 After v4

Once v4 applies the NEW-1 fix and regenerates the §17.3 log honestly (showing all 4 counter-examples producing the expected outcomes), the design should be **APPROVED for implementation** — provided the v4 verification actually confirms:
- CE1 (doorway cut): `MATCH ✓` (sim=2, obs=2)
- CE2 (window cut): `MATCH ✓` (sim=4, obs=4, AABBs match)
- CE3 (fully-enclosed box): `MATCH ✓` (sim=6, obs=6, AABBs match)
- CE4 (6-brush room): `mismatch_fragment_count` (sim=4, obs=6) → REJECTED

The v3 design is **NOT ready for implementation** as written. The NEW-1 bug would cause the implementing agent to hit `mismatch_aabb` rejections on real CSGs (window cuts, box cutters) during Phase B testing, requiring a design-level fix that should be done now (in v4) rather than during implementation.

---

## 9. Files Produced

- `/home/z/my-project/scripts/face_db_review_v3.md` — this review.
- `/tmp/v3_review/verify_v3.py` — standalone reconstruction of v2 buggy + v3 fixed simulation, run against all 4 counter-examples.
- `/tmp/v3_review/verify_v3_fixed.py` — corrected version with geometrically-accurate obs_aabbs.
- `/tmp/v3_review/verify_v3_tautology.py` — compares v3 sim output to ground-truth `Brush(sides=box(...))` sim output.
- `/tmp/v3_review/inspect_cutter.py` — inspects the cutter_brush sides and halfspaces for CE2.
- `/tmp/v3_review/verify_side_order_bug.py` — confirms the root cause (side-order mismatch between `make_box_sides` and `_halfspaces_to_brush`).
- `/tmp/v3_review/measure_perf.py` — measures the N1 + N1-extension performance overhead.

## 10. Sync Log

- **2025-09-17 (v1 review):** 6 Critical / 8 Major / 11 Minor / 6 Performance / 7 Edge-Case issues. 5 alternative suggestions A1–A5.
- **2025-09-17 (v2 design):** Adopted A1, A2, A3, A4 (A5 subsumed by A1). All v1 issues addressed.
- **2025-09-17 (v2 review):** Found 1 Critical (N1 sign-canonicalization) + 2 Major (N2 pre-filter, N3 Brush wrapping) + 5 minor/perf. Recommendation: NEEDS ANOTHER REVISION (v3).
- **2025-09-17 (v3 design):** Fixed N1 (centroid re-orientation), N1-extension (parent AABB closure), N2 (pre-filter sign), N3 (Brush wrapping). Claims all 4 counter-examples verified.
- **2025-09-17 (v3 review, this document):** Executed the actual `/tmp/verify_n1_fix.py` script. Found that v3 §17.3 verification log is FABRICATED for CE2/CE3 (claims MATCH, actual is mismatch_aabb) and CE4 (fabricated sim AABBs). Root cause: NEW CRITICAL bug — cutter_brush constructed via `_halfspaces_to_brush` has sides in ConvexHull order, different from `make_box_sides` order used by the forward compiler, causing `subtract_brushes` to produce a different fragment decomposition for cutters with ≥3 effective splitting planes. Fix: use `Brush(sides=box(cutter_min, cutter_max))` for axis-aligned cutters (Option C from v2 review §2.10, which v3 did not adopt). Recommendation: NEEDS ANOTHER REVISION (v4) with a ~3-line fix and an honest re-verification.
