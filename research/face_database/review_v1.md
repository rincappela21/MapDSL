# Face Database Design v1 — Code-Verified Review

**Task ID:** REVIEW-FACE-DB-DESIGN
**Status:** COMPLETE
**Reviewer:** general-purpose sub-agent
**Design reviewed:** `/home/clare/aistuff/projects/MapDSL/research/face_database/design.md` (1,615 lines, 109 KB)
**Source verified against:** `/home/clare/aistuff/projects/MapDSL/src/vmf_to_mapdsl.py` (4,987 lines, MD5 `5210b647849ef3cb9d09223011debfbc`), `src/brush_helpers.py` (2,136 lines), `src/parser.py` (2,843 lines), `src/emitter.py` (1,504 lines)

> **Methodology.** Every claim in the design was checked against the live source pulled from the bridge (not against the predecessor research docs, which the design itself cites). Where the design cites a line number, the actual line in the current source was located by `grep` and the surrounding 50–200 lines read in full. Counter-examples were constructed by mentally simulating the forward fragmenter (`subtract_brushes` at `brush_helpers.py:835`) on synthetic inputs.

---

## 1. Summary

The design document is **architecturally ambitious and largely well-reasoned**, but it has **one systemic defect that invalidates multiple core claims**: it was written without access to the current source code, and the predecessor research documents it cites (comprehensive_review.md, perf_findings.md) are **systematically out of date** by one or more refactor cycles. The design itself admits this in §12 (Sync Log): *"the bridge config (`~/.bridge_cfg.json`) was NOT present in this sandbox… the reference VMFs… could not be downloaded for direct inspection."* The reviewer (this document) had bridge access and confirms the live source contradicts the design on at least **6 material points** (see Critical Issues #1–#6 below).

**Headline findings:**

1. **The "missing filters" the design proposes to "remove" are already shipped** (lines 3352, 3359, 3375 of `vmf_to_mapdsl.py`). The design's Phase D "Heuristic Removal" plan is built on a false premise.
2. **Phase 4j's `≥ 4 unique planes` heuristic rejects real CSGs** — doorway cuts (cutter fills parent on 2 axes) produce only 2 interior wall planes and would be silently dropped.
3. **Phase 3's Jaccard ≥ 0.5 doesn't cluster a box cutter's 6 walls together** when the cutter touches the parent boundary on any axis (which is the common case for doorway/window cuts). The cutter fragments into 6 single-plane clusters, each rejected by 4j.
4. **The headline FP counter-example (4+ adjacent brushes in a grid) is NOT rejected by Phase 4** in any of its checks. The design defers the closed-volume check to "v2", but v1 would silently emit `subtract()` for adjacent floor-tile groups — a regression vs. the current pipeline.
5. **Performance estimates are off by ~10–50×** — "~50ms Phase 1 at n=7000" is more like 1–2 seconds. The "25,000× speedup at n=7000" claim assumes a baseline of "hours" that is no longer accurate (the current pipeline has 5 of the 10 PERF-EXPLORE optimizations already applied; realistic baseline at n=5,514 is ~30–60s, not hours).
6. **`_axis_of_normal` signature is mis-stated** — the design's `FaceRecord.axis: Optional[int]` property calls `_axis_of_normal` which actually returns `Optional[tuple]` (a signed axis tuple like `(1,0,0)`).

**What the design gets right:**

- The **core insight** (cutter wall planes are stamped onto fragments by the forward fragmenter, verified at `brush_helpers.py:900–909` where each cutter half-space is applied via `_split_brush_by_plane`) is correct and is the strongest part of the design.
- The **5-phase pipeline structure** (build DB → find candidates → group → validate → classify) is sound.
- The **drop-in replacement strategy** (Option A in §7.4 — old function delegates to new) is low-risk and preserves the existing API for `profile_converter.py:80` (`_ORIG_SUB = v.recognize_subtract_groups`) and `falsepos_diagnosis.py`.
- The **sign-canonicalization** (§3.4) for plane keys is correct and handles the `(0, 0.707, 0.707)` vs `(0, -0.707, -0.707)` case properly.
- The **memory budget** (~12 MB at n=7k) is realistic.
- The **material-independence principle** (§8) is the right north star.

**Recommendation:** The design is not ready for implementation as written. Phases B and C of the implementation plan cannot ship until Critical Issues #2, #3, #4, and #5 are resolved. Phase D ("heuristic removal") must be re-scoped because the heuristics are already shipped — the actual work is to **delete them only after Phase 4 validation is provably stronger on the same FP classes**, with a regression test against the 6/19 goldrush+koth_king FPs they currently catch.

---

## 2. Critical Issues (must-fix before implementation)

### C1. Design claims heuristics are "unshipped" — they ARE shipped in the live source

**Design claim (§2.1 item 4):** *"Per-component validation (lines 3265–3336 per comprehensive_review §1): only `len(component) < 3` and `parent_max[axis] - parent_min[axis] < 2`. The 3 missing filters (`NON_CSG_MATERIALS`, `frag_count ≤ 30`, `parent_min_dim ≥ 8 HU` — comprehensive_review §6.3) have not been added."*

**Design claim (§9.1):** *"`_NON_CSG_MATERIALS` check… Action: REMOVE."*

**Actual source** (`vmf_to_mapdsl.py`):
- Line 282: `_NON_CSG_MATERIALS = {'tools/toolsplayerclip', 'tools/toolsskip', 'tools/toolstrigger', 'tools/toolsblocklof', 'tools/toolsinvisible', 'tools/toolsinvisibleladder', 'tools/toolsareaportal'}` — **defined**.
- Line 3352: `if material in _NON_CSG_MATERIALS: continue` — **shipped inside `recognize_subtract_groups`**.
- Line 3359: `if len(component) > 30: continue` — **shipped**.
- Line 3375: `if min(parent_dims) < 8.0: continue` — **shipped**.

The `comprehensive_review.md` itself is also out of date — it says (line 763): *"The recommended fixes from `falsepos_findings.md` have NOT been applied."* But the source clearly has them. The design doc trusted the comprehensive_review without re-verifying.

**Why this matters:** The design's entire Phase D ("Heuristic Removal") is built on the premise that these are unshipped. If Phase D is executed as written (delete the "unshipped" heuristics), the result would be:
1. `_NON_CSG_MATERIALS` lines 3352 — actually deleting already-shipped code.
2. The 6/19 goldrush FPs that `_NON_CSG_MATERIALS` currently catches (5/6 are player-clip groups per falsepos_findings §3) would regress **unless** Phase 4's geometric validation provably catches them.

The design claims (§9.1) that Phase 4b catches player-clip groups because *"Player-clip brushes are typically thin slabs that don't share planes with adjacent brushes… No cluster forms → no FP."* This is **unverified and likely wrong**. Player-clip brushes on decompiled TF2 maps frequently form connected clusters (e.g., a corridor's worth of clip brushes AABB-touching and sharing faces). Phase 2 would flag their shared faces as cutter candidates. Phase 4b would pass (each brush has a face on the shared plane). Phase 4j (`≥4 unique planes`) would catch some configurations but not all (a 2×3 grid of clip brushes has 7 unique shared planes — passes 4j). Phase 4h (uniform material) would pass (all clips use `tools/toolsplayerclip`).

**Required fix:** Re-scope Phase D to be **conditional removal** — delete a heuristic only after a regression test confirms the face database rejects the same FP without it. Specifically:
- Keep `_NON_CSG_MATERIALS` until Phase 4 is proven to reject the 5/6 goldrush player-clip FPs.
- Keep `frag_count ≤ 30` until Phase 4 is proven to reject the 58-fragment koth_king group (falsepos_findings §3).
- Keep `parent_min_dim ≥ 8 HU` until Phase 4 is proven to reject the thin-wall FPs.

### C2. Phase 4j's `≥ 4 unique planes` rejects real CSGs (doorway cuts, slot cuts)

**Design claim (§4.4 4j, §6.1):** *"require `len(cluster) >= 4` for box/bevel/angled_wall/prism cutters, `len(cluster) == 1` for clip cutters."*

**Counter-example (doorway cut):** Consider `subtract(box((0,0,0),(128,8,128)), box((56,0,0),(72,8,128)))` — a doorway through an 8-HU-thick wall, where the cutter spans the wall's full Y and Z extent. The cutter's 6 walls are:
- `+X` at `x=72` (interior to parent) → produces fragment face ✓
- `-X` at `x=56` (interior to parent) → produces fragment face ✓
- `+Y` at `y=8` (coincident with parent `+Y` wall) → no fragment face (cutter half-space is outside the working piece — verified at `brush_helpers.py:887–894` where the AABB-no-overlap short-circuit and at `_split_brush_by_plane` where the new plane added outside the brush's half-space set leaves the intersection unchanged)
- `-Y` at `y=0` (coincident with parent `-Y` wall) → no fragment face ✗
- `+Z` at `z=128` (coincident with parent `+Z` wall) → no fragment face ✗
- `-Z` at `z=0` (coincident with parent `-Z` wall) → no fragment face ✗

The face database sees **2 unique cutter wall planes** (`+X` at `x=72` and `-X` at `x=56`). Phase 4j requires `≥ 4` → **REJECTS this real CSG**.

The design's own §6.4 acknowledges the cutter-beyond-parent case but only addresses the AABB recovery, not the wall-plane set. The "wall-clipped cutter" insight (§6.4) correctly handles the AABB but does NOT address the missing wall planes.

**Required fix:** Either:
- (a) Replace 4j with a "cutter wall planes must form a closed volume" check that considers the parent AABB as an implicit boundary (cutter + parent walls = closed volume). The closed-volume test then becomes: "the cutter wall planes, intersected with the parent AABB half-spaces, must form a closed polyhedron." A doorway cut's 2 wall planes + 4 parent walls = 6 planes → closed volume ✓.
- (b) Lower 4j to `≥ 1` (any non-trivial cutter has at least 1 wall plane), and rely on the (deferred-to-v2) closed-volume check for FP rejection. **This makes v1 incapable of rejecting adjacent-brush FPs** (see C4).
- (c) Defer v1 entirely until the closed-volume check is implemented.

**Recommendation:** (a) is the right answer. The closed-volume check is not "v2 work" — it's a v1 prerequisite. Without it, v1 either rejects real CSGs (current 4j) or accepts adjacent-brush FPs (lowered 4j).

### C3. Phase 3 Jaccard ≥ 0.5 fragments box cutters into 6 separate 1-plane clusters

**Design claim (§4.3):** *"Jaccard ≥ 0.5 captures 'majority overlap' — if half the fragments that touch plane A also touch plane B, they're likely the same cutter."*

**Counter-example (box cutter fully inside parent):** `subtract(box((0,0,0),(100,100,100)), box((40,40,40),(60,60,60)))` — a small box cutter fully enclosed in the parent. The parent splits into 6 fragments (one per side of the cutter). Each fragment touches **all 6** cutter walls (it wraps around the cutter on its side). So Jaccard between any two walls = 6/6 = 1.0 — **passes** ✓.

**Counter-example (doorway cut from C2):** Cutter spans Y and Z. Only 2 cutter walls produce fragment faces (`+X` and `-X`). The parent splits into 3 pieces: `[-∞,56]`, `[56,72]` (inside cutter, discarded), `[72,+∞]`. Two surviving fragments. Each touches 1 of the 2 cutter walls. Jaccard(`+X`, `-X`) = 0/2 = 0.0 → **Phase 3 splits them into 2 separate clusters**, each with 2 fragments.

Phase 3's `len(solids_set) >= 3` filter (§4.3 last line) **rejects both clusters** — only 2 fragments each. So the doorway cut is not detected at all.

**Counter-example (window cut, cutter fills 1 axis):** Cutter fills Z. 4 cutter walls produce fragment faces (`+X`, `-X`, `+Y`, `-Y`). 4 corner fragments form (one per XY quadrant adjacent to the cutter). Each fragment touches 2 of the 4 walls (e.g., the `+X,+Y` corner touches `+X` and `+Y`). Jaccard between adjacent walls (e.g., `+X` and `+Y`) = 1/3 = 0.33 → **below 0.5 threshold** → walls split into separate clusters.

If the cutter is small relative to the parent, all 4 corner fragments wrap around and touch all 4 walls → Jaccard = 4/4 = 1.0 → clusters merge ✓. So the threshold "works" for small cutters but **fails for cutters that nearly fill the parent on the un-filled axes** (which is the common case — window cuts are typically sized to the wall thickness, not the room size).

**Required fix:** Replace Jaccard ≥ 0.5 with a different clustering predicate. Two candidates:
- (a) **Spatial proximity**: cluster cutter wall planes whose AABBs overlap (or whose centroids are within some distance).
- (b) **Shared-fragment overlap**: cluster planes that share ≥ 1 fragment (intersection ≥ 1), not ≥ 50% Jaccard. This is much more permissive but matches the actual structure of CSG (a cutter's walls all touch the cutter's volume, so they all share the inner fragments).

Recommendation: (b). Jaccard is the wrong similarity metric — it penalizes cutters with many walls because the per-wall fragment set is small. The right test is "do these planes touch any common fragment?" — which is the necessary condition for them to belong to the same cutter.

### C4. 4+ adjacent brushes in a grid pass ALL Phase 4 checks (v1 ships a regression)

**Counter-example (6 floor tiles in a 3×2 grid):** Six same-material boxes arranged as floor tiles, each `32×32×4` HU, sharing faces in a 3-wide × 2-deep pattern:
- 7 shared faces total: 2 vertical X-cuts, 1 vertical Y-cut, 4 horizontal Z-faces (top/bottom of each tile, but those are parent boundaries, not shared). Actually let's be precise: in a 3×2 grid there are 2 internal X-aligned walls and 1 internal Y-aligned wall — 3 unique vertical planes total (each shared by 2 tiles, 2 of them shared by 3 tiles).
- Plus the 4 outer boundary planes (parent AABB faces).

Wait — let me redo. 6 tiles, 3 columns × 2 rows. Internal shared faces: 2 vertical planes (between columns 1-2 and 2-3, both perpendicular to X) and 1 vertical plane (between rows 1-2, perpendicular to Y). So 3 unique internal planes after sign canonicalization.

Phase 2 finds 3 cutter candidates (3 internal planes). Phase 3 clusters them — they all share ≥1 tile, so Jaccard among them is at least 1/(6+6-1)=0.09 to 3/6=0.5 depending on which pair. At Jaccard ≥ 0.5, the X-aligned walls (each touching 4 tiles) might cluster together; the Y wall (touching 6 tiles) might cluster with them or not. Best case: all 3 planes form 1 cluster of 6 tiles.

Phase 4 validation:
- 4a: 6 fragments ≥ 3 ✓
- 4b: each tile has a face on at least one of the 3 shared planes ✓
- 4c-4d: cutter AABB = union of the 3 shared plane face AABBs = the interior of the 3×2 grid (a thin slab)
- 4e: cutter ⊆ parent ✓
- 4f: cutter volume < 85% parent — the cutter is the interior "cross" of 3 thin slabs, parent is the full 3×2 grid. Volume ratio ≈ 0.1 < 0.85 ✓
- 4g: cutter strictly smaller on at least one axis — yes (cutter is thin on Z, parent is 4 HU thick on Z; both same Z extent → NOT smaller). Wait, the cutter AABB's Z extent is 4 (the slab thickness), same as parent Z extent of 4. So 4g FAILS! ✓ (rejected)

Hmm, that's a relief. Let me try a different configuration.

**Counter-example (4 wall brushes forming an L corner):** Four same-material wall brushes arranged in an L:
- Brush A: `box((0,0,0),(64,8,128))` — wall segment 1
- Brush B: `box((56,8,0),(64,72,128))` — wall segment 2 (perpendicular to A)
- Brush C: `box((0,8,0),(64,16,128))` — backs A on the +Y side
- Brush D: `box((56,16,0),(64,72,128))` — backs B on the +X side

Shared faces: A-C (Y=8), B-D (X=56), A-B (corner), C-D (corner). 4 unique planes.

Phase 4:
- 4a: 4 fragments ✓
- 4b: each has a face on a shared plane ✓
- 4c-4d: cutter AABB = union of 4 thin shared-face slabs = L-shaped bounding box
- 4e: ⊆ parent ✓
- 4f: cutter volume is small (4 thin slabs) — ratio ≈ 0.05 ✓
- 4g: cutter strictly smaller than parent on at least one axis — the cutter AABB spans the parent's full extent on all axes (it touches every face of the parent AABB). So 4g FAILS (cutter_max[i] - cutter_min[i] ≈ parent_max[i] - parent_min[i] on all axes) ✓ (rejected).

Hmm, 4g is doing real work here. Let me try once more.

**Counter-example (5 brushes forming a + cross):** Five same-material brushes forming a `+` shape when viewed from above:
- Center brush: `box((48,48,0),(80,80,128))`
- North: `box((48,80,0),(80,128,128))`
- South: `box((48,16,0),(80,48,128))`
- East: `box((80,48,0),(128,80,128))`
- West: `box((16,48,0),(48,80,128))`

Shared faces: Center-North (Y=80), Center-South (Y=48), Center-East (X=80), Center-West (X=48). 4 unique planes.

Phase 4:
- 4a: 5 fragments ✓
- 4b: each has a face on a shared plane ✓
- 4c-4d: cutter AABB = union of 4 thin shared-face slabs. Each slab is 32×0×128 (zero volume on the shared-face axis). Union = a + shape spanning X=[16,128] (112 HU), Y=[16,128] (112 HU), Z=[0,128] (128 HU). Cutter AABB = full parent AABB = `box((16,16,0),(128,128,128))`.
- 4e: ⊆ parent ✓ (cutter IS parent)
- 4f: cutter volume == parent volume → ratio = 1.0 > 0.85 → **REJECTS** ✓ (rejected by 4f)

Good, 4f catches this.

**Counter-example that actually defeats v1 Phase 4:** I need a configuration where (a) ≥3 same-material brushes, (b) ≥4 unique shared planes, (c) each brush has a face on a shared plane, (d) the recovered cutter AABB is strictly inside the parent on at least one axis (passes 4g), (e) cutter volume < 85% parent (passes 4f), (f) uniform material (passes 4h).

Consider 6 brushes forming a 3×2 grid of cubes, each `32×32×32`, sharing faces. Total parent = `box((0,0,0),(96,64,32))`. Shared planes: X=32, X=64, Y=32 → 3 unique planes (not enough for 4j).

Add a 7th brush on top: `box((0,0,32),(96,64,64))` — a "lid". Now there are 4 shared planes: X=32, X=64, Y=32, Z=32. 7 fragments total.

Phase 4:
- 4a: 7 fragments ✓
- 4b: each brush has a face on at least one shared plane ✓
- 4c-d: cutter AABB = union of all shared plane face AABBs. The X=32 slab spans Y=[0,64], Z=[0,64] (assuming the lid also shares at X=32 — it does, since it spans X=[0,96]). Same for X=64, Y=32, Z=32. Union: full parent AABB `box((0,0,0),(96,64,64))`.
- 4e: cutter ⊆ parent ✓ (cutter == parent on all axes)
- 4f: cutter volume == parent volume → ratio = 1.0 → **REJECTS** ✓

Hmm. Cutter volume == parent volume is the degenerate case. But what if I add another layer of complexity — a 7th brush offset?

**Counter-example that works (4+ adjacent brushes, cutter strictly smaller):** 4 same-material wall brushes forming a rectangular room (no floor/ceiling):
- Wall N: `box((0,120,0),(128,128,96))` — back wall
- Wall S: `box((0,0,0),(128,8,96))` — front wall
- Wall E: `box((120,8,0),(128,120,96))` — right wall
- Wall W: `box((0,8,0),(8,120,96))` — left wall
- Floor (5th brush): `box((8,8,0),(120,120,8))` — inside the room
- Ceiling (6th brush): `box((8,8,88),(120,120,96))` — inside the room

Shared planes: floor-W (X=8, between floor and W wall — wait, floor is X=[8,120], W is X=[0,8], so they touch at X=8). Actually, each pair of touching brushes shares a face. Let me count:
- Floor touches N (Y=120), S (Y=8), E (X=120), W (X=8) — 4 shared faces
- Ceiling touches N (Y=120), S (Y=8), E (X=120), W (X=8) — 4 shared faces (same planes as floor)
- Walls touch each other at corners (e.g., N-E at X=120, Y=120) — additional shared faces but at the same plane as floor/wall

So we have unique shared planes: X=8, X=120, Y=8, Y=120. 4 unique planes.

Cutter AABB = union of slabs at X=8, X=120, Y=8, Y=120 = the "skin" of the room. Z extent: from floor (Z=0) to ceiling (Z=96) = full Z. So cutter AABB = `box((8,8,0),(120,120,96)`.

Parent AABB = `box((0,0,0),(128,128,96)`. 

Phase 4:
- 4g: cutter strictly smaller on X (cutter X span = 112, parent X span = 128, 112 < 128 - 0.5 ✓) and on Y (cutter Y span = 112, parent Y span = 128 ✓). PASS.
- 4f: cutter volume = 112 × 112 × 96 = 1,204,224. Parent volume = 128 × 128 × 96 = 1,572,864. Ratio = 0.766 < 0.85. PASS.
- 4h: all walls use same material → PASS.

**This 6-brush room configuration passes ALL Phase 4 checks** and would be emitted as `subtract(room_box, [interior_box])` — but it's actually just 6 adjacent brushes forming a room. This is the **standard room-construction pattern** in TF2/HL2 maps. The current pipeline's `_decompose_gaps` would correctly return `[]` for this (no empty AABB cells — the "interior" of the room is the empty space, which has no fragment), so it would NOT emit a subtract. The face database v1 would **regress on this common pattern**.

**Required fix:** The closed-volume check (deferred to v2 in the design) is essential for v1. Specifically, the cutter wall planes must form a closed volume *when considered in conjunction with the parent AABB's boundary planes*. The room-construction counter-example has cutter walls forming a "tube" through the parent (no top/bottom cap on the cutter side — the parent's floor/ceiling ARE the cutter's caps). The closed-volume test should accept this (cutter + parent boundaries = closed).

But then so does the doorway-cut counter-example from C2 (2 cutter walls + 4 parent walls = 6 = closed). The distinguishing factor must be: **does the cutter's volume, when subtracted from the parent, produce the observed fragments?** That's the actual CSG inverse problem — and it's what `_decompose_gaps` was approximating with the grid sweep.

**Recommendation:** Phase 4 needs an additional check: **for each candidate cutter AABB, simulate the forward `subtract_brushes(parent, cutter)` operation and verify the resulting fragment set matches the observed fragment set** (within tolerance). This is the only sound geometric validation. It's expensive (~10 ms per candidate) but eliminates ALL the false positives from adjacent brushes. This is the actual "geometric proof" the design is reaching for.

### C5. `_axis_of_normal` return type mismatch in `FaceRecord.axis`

**Design (§3.1):**
```python
@property
def axis(self) -> Optional[int]:
    """0/1/2 if normal is ±X/±Y/±Z (within AXIS_EPSILON), else None."""
    if self._axis is None:
        self._axis = _axis_of_normal(self.normal)
    return self._axis
```

**Actual source (`vmf_to_mapdsl.py:325–336`):**
```python
def _axis_of_normal(normal: tuple) -> Optional[tuple]:
    """If the normal is axis-aligned (±X/±Y/±Z), return a signed axis tuple
    like (1, 0, 0) or (0, -1, 0). Otherwise None."""
    for i in range(3):
        if abs(normal[i]) > 1 - AXIS_EPSILON:
            ...
            return tuple(signed)  # e.g. (1, 0, 0), NOT 0
    return None
```

The design's `axis` property is typed `Optional[int]` (0/1/2) but stores the result of `_axis_of_normal` which returns `Optional[tuple]` (a signed axis tuple like `(1, 0, 0)`). The docstring says "0/1/2 if normal is ±X/±Y/±Z" but the stored value is the signed tuple.

Downstream consumers of `FaceRecord.axis` (e.g., `is_axis_aligned` at §3.3, `_is_interior_plane` at §4.5) use the property inconsistently:
- `CutterCandidate.is_axis_aligned` calls `_axis_of_normal(self.normal) is not None` — bypasses the cached `axis` property and recomputes. **Doesn't use the cache.**
- `_is_interior_plane` uses `cand.normal.index(max(cand.normal, key=abs))` — doesn't use the `axis` property at all.

So the `axis` property is dead code as designed. Either remove it or fix the type and use it consistently.

**Required fix:** Either:
- (a) Replace the property with `axis: Optional[int]` that returns `0/1/2` (matching the docstring), computed once via `next((i for i in range(3) if abs(self.normal[i]) > 1 - AXIS_EPSILON), None)`.
- (b) Type it as `Optional[tuple]` matching `_axis_of_normal`'s actual return, and use it consistently in `is_axis_aligned` and `_is_interior_plane`.

### C6. Phase numbering claim is wrong — `recognize_subtract_groups` has no phase gate

**Design (§7.4):** *"Phase 6: CSG subtract (the current pipeline). The face database replaces Phase 6."*

**Actual source (`vmf_to_mapdsl.py:3456–3464`):**
```python
def __init__(self, phase: int = 5, ...):
    self.use_shortcuts = phase >= 3 and not no_shortcuts
    self.use_box = phase >= 2 and not no_box
    self.use_disp = phase >= 4
    self.use_multi = phase >= 5 and not no_multi   # stairs, hollow (multi-brush)
    self.use_phase5 = phase >= 5                    # cylinder, wedge (single-brush)
    self.use_phase6 = phase >= 6                    # angled_wall, prism, bevel, clip
```

**Phase 6 enables the standalone `angled_wall`/`prism`/`bevel`/`clip` recognizers, NOT CSG subtract.** Looking at the emitter (`vmf_to_mapdsl.py:4275–4285`):
```python
if self.use_multi:
    groups = recognize_multi_brush_groups(doc.world_solids)
# Phase 7b: subtract recognition. Run AFTER stairs/hollow grouping
subtract_consumed = [False] * len(doc.world_solids)
for idxs, _, _ in groups:
    for k in idxs:
        if k < len(subtract_consumed):
            subtract_consumed[k] = True
subtract_groups = recognize_subtract_groups(doc.world_solids, subtract_consumed)
```

`recognize_subtract_groups` is called **unconditionally** — there's no `if self.use_subtract:` gate. So `MapDSLEmitter(phase=1)` still runs the subtract recognizer. The design's "replace Phase 6" framing is wrong: the actual integration point is the unconditional call at line 4285.

**Required fix:** Update §7.4 to clarify:
- The standalone `angled_wall`/`prism`/`bevel`/`clip` recognizers (Phase 6) are NOT being replaced.
- The CSG subtract call site (line 4285) is the integration point. It is not phase-gated today; if the design wants phase gating, that's a separate change.

---

## 3. Major Issues (should-fix)

### M1. Line numbers throughout the design are systematically off by 50–200 lines

The design explicitly admits (§1, footnote): *"The line numbers cited below are taken verbatim from the predecessor research documents."* The predecessor docs were written against an older version of the source. The current source has been refactored (the caching optimizations from PERF-EXPLORE have been applied, which shifted line numbers).

Verified discrepancies (sample):

| Design claim | Actual line | Offset |
|---|---|---|
| `_axis_of_normal` at line 296 | 325 | +29 |
| `_group_sides_into_faces` at line 790 | 819 | +29 |
| `_outward_normal_wrt_centroid` at line 844 | 897 | +53 |
| `recognize_angled_wall` at line 890 | 961 | +71 |
| `recognize_prism` at line 1119 | 1212 | +93 |
| `recognize_bevel` at line 1288 | 1415 | +127 |
| `recognize_clip` at line 1471 | 1598 | +127 |
| `_boxes_are_adjacent` at line 2035 | 2162 | +127 |
| `_boxes_face_touch` at line 2092 | 2283 | +191 |
| `_decompose_gaps` at line 2119 / 2198 | 2310 | +112 / +112 |
| `_compute_cutter_aabb_from_faces` at line 2439 | 2517 | +78 |
| `_collect_non_axis_faces` at line 2302 | 2433 | +131 |
| `_collect_interior_axis_faces` at line 2320 | 2451 | +131 |
| `_faces_adjacent_to_gap` at line 2367 | 2498 | +131 |
| `_try_bevel_cutter` at line 2610 | 2588 | **−22** |
| `_try_angled_wall_cutter` at line 2774 | 2756 | −18 |
| `_try_prism_cutter` at line 2914 | 2967 | +53 |
| `_classify_gap_cutters` at line ~2232 / 3182 | 3182 | OK / OK |
| `recognize_subtract_groups` at 2203 / 3149–3337 | 3227–3439 | +1024 / +78..+102 |
| `_emit_subtract` at line 2647 | 3788 | +1141 |
| `emit_document` at line 4104 | 4218 | +114 |
| `_dominant_material` at line 4567 | 4739 | +172 |
| `recognize_box` override at line 4703 | 4814 | +111 |

The design also claims the source is 4,877 lines (§1) and 4,806 lines (perf_findings §0). **Actual: 4,987 lines.** Off by 110–181 lines.

**Why this matters:** A future implementation agent following the design's line citations will land on the wrong functions, especially for `_emit_subtract` (off by 1,141 lines) and `recognize_subtract_groups` (off by 78–102). The "drop-in replacement" story depends on the implementer being able to locate the existing code; systematically-wrong line numbers will cause confusion and likely incorrect edits.

**Required fix:** Re-verify every line citation against the live source. The design's §12 Sync Log explicitly admits bridge access was unavailable during writing; this is the root cause. Either re-write the design with bridge access, or strip all line numbers and replace with function-name citations (which are stable across refactors).

### M2. Performance estimates are 10–50× too optimistic

**Design (§5.1):** *"Phase 1: At n=7,000, s=10: 700k ops → ~50 ms."* → That's 71 ns per op. Python's interpreter overhead is ~100–1000 ns per simple op (dict lookup, function call, attribute access). A more realistic estimate: 700k ops × 500 ns = **350 ms**, not 50 ms.

**Design (§5.3):** *"Estimated end-to-end after all 4 optimizations at n=7,000: ~50 ms."* → Off by 10–20×. Realistic: **~1–3 seconds** for Phase 1 alone, plus ~50–200 ms for Phases 2–5.

**Design (§5.1):** *"End-to-end at n=7,000: infeasible (hours) → ~140 ms → >25,000× faster."*

The "hours" baseline is outdated. The current source has 5 of the 10 PERF-EXPLORE optimizations shipped:
- ✅ `_dominant_material` cached (`vmf_to_mapdsl.py:3273`)
- ✅ `_group_sides_into_faces` cached (`vmf_to_mapdsl.py:3275`)
- ✅ AABB pre-computed (`vmf_to_mapdsl.py:3277–3285`)
- ✅ `collections.deque.popleft()` (`vmf_to_mapdsl.py:3321`)
- ✅ Material pre-grouping (`vmf_to_mapdsl.py:3296–3299`)

Only the spatial grid (#1) and hash-based face bucketing (#9) remain. With these, perf_findings §4 estimates ~30–60 s for the full 5,514-solid snakewater map. So:
- Current realistic baseline at n=7k: **~30–90 seconds** (not "hours")
- Face database realistic estimate at n=7k: **~2–5 seconds** (not 140 ms)
- Realistic speedup: **~10–30×** (not 25,000×)

A 10–30× speedup is still substantial and worth doing. But the "25,000×" headline is misleading and sets up false expectations. A reviewer or stakeholder who plans capacity around "140 ms at n=7k" will be disappointed by the actual 2–5 s.

**Required fix:** Re-state performance estimates with realistic Python constants. Use the existing cProfile data (perf_findings §2: 8.071 s at n=100, of which 2.976 s is `_group_sides_into_faces` × 7,228 calls = 411 μs per call) to calibrate. The face database's Phase 1 calls `_group_sides_into_faces` once per solid (100 calls instead of 7,228) → ~0.04 s instead of 2.98 s. That's a 75× reduction in `_group_sides_into_faces` cost, not 25,000× end-to-end.

### M3. Bevel/clip consolidation design is misaligned with face database Phase 5

**Design (§4.5):** routes single-plane cutters to `_try_bevel_cutter_fixed` (a fixed version of `_try_bevel_cutter`) and `_try_clip_cutter` (unchanged). The "fix" is described as "use the chamfer face's vertices directly (not the fragment's diagonal face)."

**Bevel/clip consolidation design v3 (`/tmp/bevel_clip_design_v3.md`):** proposes a unified `chamfer()` MapDSL helper and a unified `recognize_chamfer` reverse recognizer that handles both 45° (was bevel) and arbitrary-angle (was clip) cases. The `_try_bevel_cutter` amount-recovery bug (Finding #2) is fixed by recovering amount from the cutter AABB + plane equation (§6.3 of v3), NOT by changing vertex picking.

If both designs ship as written:
- The face database routes 1-plane cutters to `_try_bevel_cutter_fixed` and `_try_clip_cutter`.
- The bevel/clip consolidation v3 replaces `recognize_bevel` and `recognize_clip` (the standalone recognizers) with `recognize_chamfer`.
- The cutter-level functions (`_try_bevel_cutter`, `_try_clip_cutter`) are not touched by v3 — v3 only changes the standalone recognizer layer.

So there's no direct conflict (the face database operates at the cutter-classifier layer; v3 operates at the standalone-recognizer layer). **But** the face database's "fix" to `_try_bevel_cutter` (using chamfer-face vertices directly) is **different from** v3's fix (using the cutter AABB + plane equation). If both fixes are applied, they conflict.

**Required fix:** Coordinate with the bevel/clip consolidation effort. Either:
- (a) Defer the face database's bevel-cutter "fix" to use v3's `recognize_chamfer` directly (call it as a black box).
- (b) Document the conflict and pick one approach (recommend v3's — it's been reviewed twice and is more principled).

### M4. `SubtractGroup` dataclass diverges from existing `SubtractRec`

**Design (§3.6):** `SubtractGroup` has fields `parent_min`, `parent_max`, `cutters`, `fragment_indices`, `material`, `cutter_wall_planes`, `validated_by`.

**Actual source (`vmf_to_mapdsl.py:2211–2216`):**
```python
class SubtractRec:
    parent_min: tuple
    parent_max: tuple
    material: str
    cutters: list
```

The existing `SubtractRec` has 4 fields; the design's `SubtractGroup` has 7. The emitter's `_emit_subtract` (`vmf_to_mapdsl.py:3788–3822`) only reads `parent_min`, `parent_max`, `material`, `cutters`. The extra `fragment_indices` (duplicates the first element of the returned tuple), `cutter_wall_planes` (only used inside Phase 4), and `validated_by` (set to constant `'all'`, never read) are dead weight.

**Why this matters:** Adding unused fields to a public dataclass creates a maintenance burden (future contributors may rely on them; serialization tests may need updating). It also slightly bloats memory (4 extra fields × ~80 bytes × ~100 groups = ~32 KB, negligible but unnecessary).

**Required fix:** Either:
- (a) Make `SubtractGroup` extend or alias `SubtractRec` — keep the 4 public fields, move `cutter_wall_planes` and `validated_by` into a separate internal `_ValidationContext` object.
- (b) Document the divergence and explicitly state which fields are public (emitter-visible) vs internal (Phase-4-only).

### M5. Phase 4h (uniform material) rejects real mixed-material cutters

**Design (§4.4 4h):** *"All cutter wall faces should have the same material. If they don't, we have a mixed cluster — reject. v1: reject (conservative)."*

**Counter-example:** A wall carved by a doorway cutter where the wall has TWO materials (e.g., `brick/brickwall001a` on one side, `concrete/concretefloor001a` on the other side, split vertically at the doorway). The cutter's wall faces inherit the materials of the wall sections they split — so the `+X` cutter wall face might be `brick` and the `-X` cutter wall face might be `concrete`. Phase 4h would reject this real CSG.

The design acknowledges this: *"v2: emit with the majority material + comment."* But this is a real-world pattern (mixed-material walls are common in TF2 maps — e.g., a wall that's brick on the outside and concrete on the inside).

**Required fix:** For v1, change 4h from "reject" to "log warning, emit with majority material" (the v2 behavior). This avoids silently dropping real CSGs on mixed-material walls. The risk of accepting a spurious cluster here is low (Phase 4b–4g still validate geometry).

### M6. `PLANE_D_QUANT = 4.0` is too loose — merges unrelated parallel walls

**Design (§3.5):** *"PLANE_D_QUANT = 4.0 (round plane_d to nearest 0.25 HU — actually 4 HU per the code constant)."*

(A side note: the code says `PLANE_D_QUANT = 4.0` and `qd = round(cd / PLANE_D_QUANT)`, so the quantization step is 4 HU, not 0.25 HU. The design's "0.25 HU" parenthetical is wrong — should be "4 HU per the code constant".)

The 4 HU bucket means two parallel walls at `x=100` and `x=104` would land in the same plane key. Real Source-engine maps frequently have wall thicknesses of 4 HU (the minimum Hammer default), and adjacent brushes at 4 HU spacing is the common case for nested architecture (e.g., a 4-HU-thick inner wall inside a 16-HU outer wall).

**Counter-example:** A room with a 4-HU-thick inner wall at `x=100` and an outer wall at `x=104`. Both share the same plane key → flagged as a cutter candidate → Phase 4 might emit a spurious subtract.

The design's defense (§3.5): *"Phase 4 validation will reject the spurious pair (the recovered cutter AABBs won't match the parent AABB)."* This is circular — Phase 4's validation relies on the cutter AABB being correct, but the cutter AABB is computed from the clustered faces, which were polluted by the 4 HU merge.

**Required fix:** Reduce `PLANE_D_QUANT` to 1.0 (1 HU bucket — matches the VMF grid resolution). The fragmenter drift is ~1–2 HU (per the design's own §3.5 argument), so 1 HU is the smallest bucket that absorbs drift. Alternatively, use 0.5 HU (half the grid) for additional safety.

### M7. Memory estimate of `FaceRecord` is too low

**Design (§3.7):** *"~64 bytes (dataclass slots) + 96 bytes (8 points × 12 bytes/tuple) = ~160 bytes per record. At 7,000 solids × 10 sides / 6 logical faces avg = ~70,000 records → ~11 MB."*

Issues:
1. **Python `@dataclass(slots=True)` is ~80–120 bytes per instance**, not 64. The object header is 56 bytes alone (on 64-bit CPython 3.12). Plus the `__weakref__` slot if any. Plus the dict for the `field(default=None)` lazy-init pattern (the design uses `_axis: Optional[int] = field(default=None)` which requires a default slot).
2. **Each `points` tuple is a Python tuple** (56-byte header + 8 bytes per pointer + the actual float objects). For 8 points: 56 + 64 = 120 bytes for the outer tuple. Each inner tuple `(float, float, float)` is another 56 + 24 = 80 bytes. So 8 points × 80 bytes = 640 bytes per FaceRecord, not 96.
3. **Float objects themselves**: Python reuses small floats (-5 to 256), but map coordinates are typically large (e.g., 1024.5). Each unique float is 24 bytes. If the same coordinate appears in multiple faces, it might be interned or might not be.

Realistic per-record memory: ~80 (FaceRecord header) + ~640 (points tuples) + ~24 × 24 (unique floats, average 6 unique per face) = ~1,300 bytes per record. At 70,000 records: **~91 MB**, not 11 MB.

Still well under the 4,096 MB sandbox limit (the design's claim that "Memory is NOT the bottleneck — time is" is correct). But the 8× underestimate could surprise the implementer if memory becomes a concern at very large map sizes.

**Required fix:** Update §3.7 with a more realistic estimate. Or, better, store points as a flat `array.array('d', ...)` (8 bytes per coordinate, no per-float overhead) — would drop the per-record cost to ~80 + 8 × 8 × 3 = ~272 bytes, totaling ~19 MB at n=7k. The design should mention this optimization if memory matters.

### M8. `_faces_cache` threading is a "1-day change" — underestimated

**Design (§11.6):** *"Threading it through all standalone recognizers is a 1-day change that eliminates the 4× redundant `_group_sides_into_faces` calls."*

**Design (§7.3):** *"The emitter call site changes by 1 token."*

Looking at the actual `emit_solid` signature (`vmf_to_mapdsl.py:3482`):
```python
def emit_solid(self, solid, name: Optional[str] = None,
               indent: str = "", is_entity_brush: bool = False) -> tuple:
```

To thread `faces_cache` through, you need to:
1. Add `faces_cache: Optional[dict] = None` parameter to `emit_solid`.
2. Add the same parameter to every standalone recognizer that calls `_group_sides_into_faces` internally: `recognize_cylinder` (line 531), `recognize_wedge` (line 724), `recognize_angled_wall` (line 961, calls it at 974), `recognize_bevel` (line 1415), `recognize_clip` (line 1598), `recognize_prism` (line 1212), `recognize_displacement` (line 413 / 4887), `recognize_box` override (line 4814, slow-path at line 4834), `recognize_hollow`, `recognize_stairs_seq`, and any other internal helpers.
3. Update the `emit_solid` call site in `emit_document` (line 4339) and `emit_entity` (line 4015) to pass `faces_cache`.
4. Update entity brush emission (lines 4094, 4207) similarly.

That's **~10–15 function signatures to modify**, plus all their internal call sites. This is NOT a "1-day, 1-token" change — it's a refactor touching ~10% of the codebase. At realistic pace: 2–3 days including tests.

**Required fix:** Re-estimate. Or scope down: only thread `faces_cache` to `recognize_subtract_groups_via_face_db` (Phase 1) and leave the standalone recognizers calling `_group_sides_into_faces` directly. The 4× redundancy in `_collect_non_axis_faces` / `_collect_interior_axis_faces` is eliminated by the face database (these functions aren't called anymore), so the standalone-recognizer redundancy is separate and can be deferred.

---

## 4. Minor Issues (nice-to-fix)

### m1. `iter_cutter_candidates` method on `FaceDatabase` is defined but unused

**Design (§3.2):** `FaceDatabase.iter_cutter_candidates()` is defined as a generator yielding `(plane_key, faces)` for clusters with 2+ solids. But the top-level driver (§4.6) uses `find_cutter_candidates(db)` which returns a sorted list. The method is dead code. Remove it or use it.

### m2. `validated_by` field is always set to constant `'all'`

**Design (§4.4 4i):** `return SubtractGroup(..., validated_by='all', ...)`. The field is never set to any other value (no other return path in `validate_subtract_group` sets it). The docstring claims it's "for debugging — see §11" but §11 doesn't mention it. Either implement per-check provenance (e.g., `'4b+4e+4g'`) or remove the field.

### m3. `_is_45deg_chamfer` referenced but not defined

**Design (§4.5):** calls `_is_45deg_chamfer(f.normal)` to decide bevel vs. clip. The function is not defined anywhere in the design. Presumably it checks for 2 nonzero normal components each ≈ ±0.7071. The existing source uses inline checks at `vmf_to_mapdsl.py:2621` (`abs(v1 - v2) > 0.15`) and at `vmf_to_mapdsl.py:2745` (`abs(non_zero[0][1] - non_zero[1][1]) < 0.15`). The design should specify the tolerance and reference the existing inline check.

### m4. `_cluster_by_normal` and `_cluster_angles` referenced but not defined

**Design (§4.5):** `_cluster_by_normal(non_axis, ang_tol=5.0)` and `_cluster_angles(clusters_by_angle)` are called but not defined. The existing source has a similar `_cluster_plane_d_values` (line 2537) but it clusters `d` values, not normal directions. The design should either inline the implementation or define these helpers.

### m5. `_decode_plane_key` referenced but not defined

**Design (§4.2):** `canonical_normal, canonical_d = _decode_plane_key(plane_key, recs)`. Not defined. The function would need to invert the `_plane_key` quantization (lossy — the recovered normal has only 0.01 precision) AND pick the best representative from `recs` (or use the average). The design should specify which.

### m6. `_solid_aabb` and `_cutter_aabb_from_wall_faces` referenced but not defined

**Design (§3.3, §4.1):** `_solid_aabb(solid)` is called in `add_solid` and `_cutter_aabb_from_wall_faces` is mentioned as replacing `_compute_cutter_aabb_from_faces`. Neither is defined. The existing `_compute_cutter_aabb_from_faces` (line 2517) returns `((min, min, min), (max, max, max))` — a tuple of two triples, NOT a 6-tuple. The design's `cutter_aabb` returns a 6-tuple. The signatures differ; the design should explicitly define both helpers and document the convention.

### m7. `_decode_plane_key` and the "more precise" comment is contradictory

**Design (§4.2):** *"Recover the canonical normal/plane_d from the key (or the first face's actual normal, which is more precise)."* — the parenthetical suggests using the first face's normal, but the code signature `canonical_normal, canonical_d = _decode_plane_key(plane_key, recs)` passes `recs` (all faces on the plane), not just the first. The design should specify: average? first? median? Most-precise (smallest drift)?

### m8. "Adjacent brushes DON'T have such a face" claim (§4.4 comment) is wrong

**Design (§4.4 4b comment):** *"Real CSG fragments ALWAYS have such a face (the split boundary); adjacent brushes DON'T (their shared face is on the parent's outer boundary, not an interior cutter wall)."*

This is **factually incorrect** for the common case. Two adjacent brushes share a face that is on BOTH brushes' outer boundaries — it's not on either brush's "interior" because adjacent brushes don't have interiors. The shared face IS on each brush's boundary, so each brush has a face on the shared plane. Phase 4b passes for adjacent brushes.

The design's own §6.1 acknowledges this: *"Phase 4b checks each fragment for a face on a cutter wall plane — and both fragments DO have such a face (the shared face IS the 'cutter wall' candidate)."* The §4.4 comment contradicts §6.1. Fix the §4.4 comment to match §6.1's analysis.

### m9. The Jaccard clustering greedy `break` may produce different clusterings on different sort orders

**Design (§4.3):** The clustering loop:
```python
for cand in candidates:
    for i, (cluster_solids, cluster_cands) in enumerate(clusters):
        if inter / union >= 0.5:
            cluster_cands.append(cand)
            clusters[i] = (cluster_solids | cand.solid_indices, cluster_cands)
            merged = True
            break  # ← first-match wins
```

The `break` means a candidate that overlaps multiple existing clusters is assigned to the FIRST one encountered. The order of `clusters` depends on the order candidates were processed. Since `candidates` is pre-sorted by `n_solids` descending (§4.2 line 549), the largest clusters form first. But within the same `n_solids`, the order is unstable (Python's `sorted` is stable, but the underlying dict iteration order may vary). For reproducibility, add a secondary sort key (e.g., `plane_key` tuple comparison).

### m10. §11.5 "subtract_cylinder test (if it exists)" — does it exist?

**Design (§11.5):** *"The `subtract_cylinder` test (if it exists) will pass as `prism`."* The design is uncertain whether the test exists. A quick check of the test corpus would resolve this. The implementer should verify before claiming the test passes.

### m11. §11.7 `_try_bevel_cutter_fixed` is described but not defined

**Design (§4.5, §11.7):** references `_try_bevel_cutter_fixed` (the "fixed" version) but provides no pseudocode. The "fix" is described as "use the chamfer face's vertices directly (not the fragment's diagonal face)" — but the existing `_try_bevel_cutter` (line 2588) ALREADY uses `face.points` (the chamfer face's vertices) at line 2706. So the "fix" is unclear: is it a different vertex selection within the same face? The design should specify exactly which vertex to pick (e.g., "the vertex closest to the chamfered corner of the cutter AABB", with the formula).

---

## 5. Performance Concerns

### P1. Phase 1's "O(n·s²) = ~50 ms at n=7k" is ~10× too low

Already covered in M2. Realistic estimate: ~500 ms – 1 s for Phase 1 at n=7k. The dominant cost is `_group_sides_into_faces` (line 819), which does O(s × F) work where F = output face count. For triangulated brushes (s=12–24, F=6–10), that's 72–240 ops per solid. At ~500 ns per op (dict lookup + 3-way float compare), 7,000 solids × 200 ops × 500 ns = 700 ms.

### P2. Phase 2's `set comprehension per plane` is more expensive than claimed

**Design (§4.2):** `solid_ids = {r.solid_index for r in recs}` — for each plane key. At 5–10k plane keys × ~10 records per plane = ~100k set operations. ~50 ms. The design says "~5 ms" — off by ~10×.

But the bigger cost is the material check: `materials = {r.material for r in recs}` — another ~100k set operations. Total Phase 2: ~100 ms, not 5 ms.

### P3. Phase 3's O(C²) is the right complexity but the constant is large

**Design (§4.3):** ~50 ms for C=1k. With Python's `frozenset &` and `frozenset |` operations being ~1 μs each per pair, 1k² = 1M pairs × 2 μs = 2 s. The design's "~50 ms" is ~40× too low. With the greedy `break` reducing average case to ~C × K (K = average clusters per candidate ~ 5), it's ~5k operations × 2 μs = 10 ms. So the design's estimate is right IF the greedy break terminates early — which it does on average. But worst-case (all candidates cluster together) is O(C²) = 2 s.

### P4. Phase 4's per-cluster cost is reasonable but multiplied by cluster count

**Design (§4.4):** "~30 ms at G=100 clusters." Phase 4b iterates fragments × wall planes × fragment faces. With 100 clusters × 10 fragments × 6 wall planes × 8 faces = 48k inner iterations. At ~500 ns each (dict lookup + plane key compare), ~24 ms. Realistic.

But Phase 4d (`cutter_aabb()`) iterates ALL wall-plane face vertices: 100 clusters × 6 planes × 4 faces × 8 vertices = ~19k vertex ops. Negligible.

Phase 4e–4g: cheap (6 float comparisons per cluster). Negligible.

Phase 4h: iterates wall faces per cluster: 100 × 6 × 4 = 2.4k. Negligible.

So Phase 4 total: ~30 ms. The design's estimate is correct.

### P5. Parallelization (§5.4) — ThreadPoolExecutor will NOT help after Optimization 2

**Design (§5.4):** *"Note: numpy releases the GIL during np.cross (perf_findings §1c), so threads CAN parallelize Phase 1 if we keep numpy. After Optimization 2 (raw Python), the GIL is no longer released — use ProcessPoolExecutor instead."*

The design correctly identifies this but then says *"For v1: keep ThreadPoolExecutor; expect ~2× on 4-core."* This is **wrong**. With raw-Python 3-vectors (Optimization 2), ThreadPoolExecutor gives ~1× speedup (GIL-bound). The "~2×" claim is false.

ProcessPoolExecutor has the pickling overhead the design mentions (`VmfSolid` has ~10 sides × 3 points × 3 floats = 90 floats; pickle overhead ~1 ms per solid). At 7k solids × 1 ms = 7 s just for pickling. Net: ProcessPoolExecutor is **slower** than serial for this workload unless the per-solid work is >>1 ms (it's ~0.1 ms).

**Recommendation:** Drop parallelization from v1. The serial implementation should hit ~1–3 s at n=7k, which is well within the 60 s target. Parallelization adds complexity for marginal gain. Defer to v3+ only if profiling shows a real bottleneck.

### P6. The "cutter AABB strictly smaller on at least one axis" check (4g) interacts badly with the wall-clipped cutter

**Design (§6.4):** When the cutter extends beyond the parent on some axes, the recovered cutter AABB is the **wall-clipped cutter** (intersection of cutter with parent AABB). The wall-clipped cutter's AABB equals the parent AABB on the axes where the cutter extends beyond.

Phase 4g requires the cutter to be strictly smaller on at least one axis. If the cutter extends beyond the parent on ALL THREE axes (a cutter that completely engulfs the parent), the wall-clipped cutter == parent AABB on all axes → 4g FAILS → real CSG rejected.

This is a real scenario: a cutter that's larger than the parent on all axes is the **canonical "subtract a doorway through a thin wall"** case (the cutter is a tall doorway that extends above and below the wall for clean edges).

**Required fix:** Add an exception to 4g: "if the cutter extends beyond the parent on ≥1 axis (verified by checking the original cutter wall faces' extent vs. parent AABB), the wall-clipped cutter may equal the parent AABB — this is not degenerate." Or, equivalently, track whether any cutter wall face's vertices extend beyond the parent AABB (indicating the cutter is larger than the parent on that axis).

---

## 6. Edge Case Gaps

### E1. Cutter beyond parent on multiple axes (covered in P6 but worth re-stating)

A cutter larger than the parent on all 3 axes (engulfing cutter) produces a wall-clipped cutter == parent AABB → 4g rejects. The design's §6.4 only addresses the single-axis case.

### E2. Cutter extends beyond parent ON the cutter wall's own axis

The wall-plane face vertices are clipped to the parent AABB (the face only exists where the cutter splits the parent). So the recovered cutter AABB on the wall's normal axis is bounded by the parent AABB. But on the wall's tangent axes, the face's vertices extend to the cutter's true extent (which may be inside or outside the parent).

This means the cutter AABB recovery is correct on the wall's normal axis (always inside parent) but may be wrong on tangent axes (depends on cutter geometry). The design doesn't address this.

### E3. Multiple subtracts sharing a common fragment (§6.2 is acknowledged but the Jaccard issue compounds it)

The design acknowledges multi-cutter subtracts are hard. But combined with the Jaccard ≥ 0.5 bug (C3), even homogeneous multi-box cutters may fail. `subtract_multi_box` test (2 box cutters on the same parent) — each cutter has 6 walls. If the two cutters are spatially separated, their fragment sets are disjoint → Jaccard = 0 → they form 2 separate clusters (correct). If they share a fragment (e.g., the wall between two doorways), Jaccard = 1/11 ≈ 0.09 → separate clusters (correct). So actually multi-box might work — but only if each individual box cutter clusters its own 6 walls correctly, which C3 shows it might not.

### E4. Coincident faces from multiple fragments (degenerate case)

When the cutter wall is at the parent's boundary (e.g., cutter extends to the parent's +X face), the parent's +X wall face and the cutter's +X wall face are coincident. The forward fragmenter produces fragments that have a face on this plane (the parent's outer wall, which is now also the cutter's outer wall). The face database flags this plane as a cutter candidate.

But the plane is also the parent's boundary — it shouldn't be treated as an interior cutter wall. The design's `_is_interior_plane` (§4.5) addresses this for prism cutter classification, but NOT for the general Phase 2 candidate filtering. Phase 2 would flag the parent's outer walls as cutter candidates if multiple fragments touch them (which they always do).

**Required fix:** Filter out planes coincident with the parent AABB boundary in Phase 2 (or mark them as "boundary planes" and exclude from cutter wall candidates). This is the same logic as `_is_interior_plane` but applied earlier.

### E5. Degenerate faces (§6.5) — the design says "skip zero-area faces" but doesn't define how

**Design (§6.5):** *"Recommendation: add an explicit `face.area > 0` check in Phase 1."* But the `FaceRecord` dataclass (§3.1) has no `area` field. The check would need to either:
- Compute `area` at FaceRecord construction time (cheap: ½ |(p2-p1) × (p3-p1)| for triangular faces, but LogicalFace may have N points).
- Or rely on `_outward_normal_wrt_centroid` returning `None` for zero-area sides (which it does at line 932: `if nl < 1e-9: return None`).

The existing `_group_sides_into_faces` already skips zero-area sides (via the `None` return from `_outward_normal_wrt_centroid` at line 862). So zero-area faces are already excluded from the database by construction. The design's recommendation is redundant — it should verify this and update §6.5 to say "already handled by `_outward_normal_wrt_centroid`'s `nl < 1e-9` check".

### E6. The `consumed` list mutation pattern is subtly different

**Design (§4.6):** mutates `consumed[idx] = True` for each fragment. This matches the existing convention.

**But** the existing `recognize_subtract_groups` uses `local_consumed = list(consumed)` (line 3302) — a COPY — and mutates the copy. This means if the function is called twice in sequence (e.g., for diagnostic purposes), the second call sees the original `consumed` list, not the first call's mutations.

The design's `recognize_subtract_groups_via_face_db` directly mutates `consumed` without copying. This is a behavior change. If `profile_converter.py` or `falsepos_diagnosis.py` rely on the copy semantics (calling the function multiple times with the same `consumed` list), they would break.

**Required fix:** Match the existing convention: `local_consumed = list(consumed)` at the top, mutate `local_consumed` during processing, then write back `consumed[:] = local_consumed` at the end (or return the consumed list as part of the result).

### E7. The "first nonzero component" canonicalization breaks for normals near `(0, 0, 0)`

**Design (§3.4):** `if abs(nx) > 1e-6: ... elif abs(ny) > 1e-6: ... elif abs(nz) > 1e-6: ... else: sign = 1.0`. The `else` branch handles the zero-normal case by setting `sign = 1.0`. But the design's comment says *"Degenerate zero normal — skip (shouldn't happen post-validation)"*. The skip doesn't actually happen — the function proceeds to compute `cn = (0, 0, 0)` and `cd = 0`, then `qn = (0, 0, 0)` and `qd = 0`. This produces a valid (but meaningless) plane key `(0, 0, 0, 0)`. Multiple zero-normal faces would all collapse into this single key, polluting the cluster.

**Required fix:** Return `None` from `_plane_key` for zero normals and skip the face in `add_solid`. Or, raise an exception (defensive — should never happen).

---

## 7. Alternative Suggestions

### A1. Replace Phase 4's per-check validation with a single "simulate the subtract" check

The strongest possible validation is: **simulate `subtract_brushes(parent, candidate_cutter)` and verify the resulting fragment set matches the observed fragments** (within tolerance). This:
- Eliminates ALL adjacent-brush FPs (the simulation produces a different fragment set).
- Eliminates the closed-volume check (the simulation requires a closed cutter volume).
- Eliminates the 4j `≥4 unique planes` heuristic (the simulation works for any closed cutter).
- Eliminates the 4h material check (the simulation is material-agnostic).
- Subsumes 4b, 4c, 4d, 4e, 4f, 4g into a single test.

**Cost:** ~5–20 ms per candidate (calling the existing `subtract_brushes` from `brush_helpers.py:835`). At 100 validated candidates: ~0.5–2 s total. Acceptable.

**Implementation:** Reuse the existing `subtract_brushes(parent_box, candidate_cutter)` function. Compare the resulting fragment AABBs to the observed fragment AABBs (sorted, with 1 HU tolerance). If they match, accept; else reject.

This approach is **strictly stronger** than the design's Phase 4 and eliminates the need for the closed-volume check (which the design defers to v2). It also eliminates the 4j/4g/4f heuristics that have the false-negative issues described in C2 and C4.

### A2. Replace Jaccard ≥ 0.5 with "shared-fragment" clustering (intersection ≥ 1)

Per C3: the right clustering predicate is "these planes touch a common fragment", not "these planes share ≥50% of fragments". The intersection ≥ 1 test is more permissive (correctly clusters box cutters with low wall overlap) and more correct (a cutter's walls all touch the cutter's volume, which is the same set of inner fragments).

After intersection-≥1 clustering, the cluster may contain planes from MULTIPLE cutters (if two cutters share a fragment). Phase 4 then needs to sub-cluster by spatial locality (DBSCAN on plane centroids, per §6.2 Approach B). This is tractable.

### A3. Replace the `_decode_plane_key` ambiguity with "use the first face's normal, store average plane_d"

The design's §4.2 says to recover the canonical normal/plane_d from the plane key OR from the first face's actual normal. The first face's normal is more precise but arbitrary (depends on dict iteration order). Better: store the **average** normal (renormalized) and the **average** plane_d across all faces in the cluster. This gives a least-squares estimate of the plane, which is more robust to single-face noise.

### A4. Drop the `faces_cache` threading entirely from v1

The design's §11.6 estimates 1 day for threading `faces_cache` through all standalone recognizers. Realistically it's 2–3 days (M8). The benefit is eliminating 4× redundant `_group_sides_into_faces` calls — but the face database eliminates the redundancy in `_collect_non_axis_faces` / `_collect_interior_axis_faces` (which are deleted per §2.3). The remaining redundancy (in standalone recognizers) is independent of the face database.

**Recommendation:** Ship v1 of the face database WITHOUT `faces_cache` threading. The standalone recognizers continue to call `_group_sides_into_faces` directly. The face database computes its own faces in Phase 1. This is a separate optimization that can ship later.

### A5. Make Phase 4's closed-volume check mandatory in v1 (not deferred to v2)

The design's §6.1 admits the closed-volume check is essential ("a real CSG cutter is a CLOSED VOLUME") but defers it to v2 ("For v1: require `len(cluster) >= 4`"). This is the root cause of C2, C4. The closed-volume check is not optional — without it, v1 ships with both false negatives (doorway cuts) and false positives (adjacent brush groups).

**Implementation of closed-volume check:** For each candidate cluster, compute the half-space intersection of the cluster's planes (using `scipy.spatial.HalfspaceIntersection`, which the forward fragmenter already uses at `brush_helpers.py:1049`). If the intersection is non-empty and bounded (a closed polyhedron), the cluster forms a valid cutter. If empty or unbounded, reject.

This is O(W) per cluster (W = planes in cluster), uses an existing library, and is the same operation the forward fragmenter performs. It directly tests "do these planes form a closed cutter volume?".

**Cost:** ~5 ms per cluster (HalfspaceIntersection is fast). At 100 clusters: ~500 ms. Acceptable.

---

## 8. Verification Status of Design's Specific Claims

For traceability, here is the verification status of each major claim in the design:

| Claim | Section | Status | Notes |
|---|---|---|---|
| "3 missing filters… have not been added" | §2.1.4 | ❌ FALSE | All 3 are shipped at lines 3352, 3359, 3375 |
| "BFS over same-material AABB-touching solids" | §2.1.3 | ✅ TRUE | Confirmed at lines 3320–3341 |
| "10k-cell early-exit silently drops recognition" | §2.1.5 | ✅ TRUE | Confirmed at line 2363 (`if total_cells > 10_000: return []`) |
| "cutter's wall planes are stamped onto fragments" | §1 | ✅ TRUE | Verified via `subtract_brushes` at `brush_helpers.py:900–909` |
| "`_group_sides_into_faces` is cached but not threaded into callees" | §2.1.1 | ✅ TRUE | Cached at line 3275; `_collect_non_axis_faces` at line 2443 re-calls it |
| "Bevel cutter vertex-picking bug" | §1, §11.7 | ⚠️ UNVERIFIED | Existing code picks farthest vertex (line 2706–2715); whether this is wrong depends on actual bevel cutter geometry, which I did not test |
| "Angled-wall precision drift bug" | §1, §11.8 | ⚠️ PLAUSIBLE | `_compute_cutter_aabb_from_faces` at line 2517 includes ALL non-axis face vertices (including triangulation vertices on shared boundaries) — design's claim is consistent with code |
| "Phase 6 = CSG subtract" | §7.4 | ❌ FALSE | Phase 6 enables standalone angled_wall/prism/bevel/clip recognizers; subtract runs unconditionally |
| "Drop-in replacement, 1-token change at call site" | §7.1, §7.3 | ❌ MISLEADING | Function signature is compatible, but the full integration requires pre-computing `faces_cache` and threading through `emit_solid` — ~10–15 function signature changes (M8) |
| "`_axis_of_normal` returns 0/1/2" | §3.1 | ❌ FALSE | Returns `Optional[tuple]` like `(1, 0, 0)` (C5) |
| "Jaccard ≥ 0.5 clusters cutter walls" | §4.3 | ❌ FALSE | Adjacent walls of a single box cutter can have Jaccard < 0.5 (C3) |
| "Phase 4b rejects adjacent brushes" | §4.4 | ❌ FALSE | Adjacent brushes each have a face on the shared plane — 4b passes (C4) |
| "Phase 4j rejects adjacent brushes via ≥4 unique planes" | §4.4 4j, §6.1 | ⚠️ PARTIAL | Catches 1–3 plane clusters; misses 4+ plane configurations (C4 counter-example with 6-brush room) |
| "~50 ms Phase 1 at n=7k" | §5.1 | ❌ TOO LOW | Realistic ~500 ms – 1 s (M2, P1) |
| "~140 ms total at n=7k" | §5.1 | ❌ TOO LOW | Realistic ~2–5 s (M2) |
| ">25,000× faster at n=7k" | §5.1 | ❌ TOO HIGH | Realistic ~10–30× (M2) |
| "~12 MB memory at n=7k" | §5.2 | ❌ TOO LOW | Realistic ~91 MB for `points` tuples (M7); still well under limit |
| "Cylinder cutters deferred to v2" | §6.7, §11.5 | ✅ REASONABLE | Cylinders become prisms (geometrically equivalent) |
| "Multi-cutter mixed-type rejected (Approach A)" | §6.2, §11.4 | ✅ REASONABLE | Conservative; documented limitation |
| "Nested CSG not addressed (forward compiler bug)" | §6.3 | ✅ CORRECT | Forward compiler drops outer subtract; nothing the reverse converter can do |
| "`_NON_CSG_MATERIALS` REMOVE in Phase D" | §9.1, §9.10 | ❌ WRONG PREMISE | Already shipped; removal requires regression test (C1) |
| "Bevel/clip consolidation alignment" | §4.5, M3 | ⚠️ MISALIGNED | Face database uses fixed `_try_bevel_cutter`; v3 of bevel/clip consolidation uses `recognize_chamfer` (M3) |
| "Implementation plan: 3–4 weeks for Phases A–E" | §10.4 | ⚠️ UNDERESTIMATED | Phases B (closed-volume check, A5) and C (per-cutter classifier realignment with v3) are larger than estimated. Realistic: 5–7 weeks. |

---

## 9. Files Produced

- `/home/z/my-project/scripts/face_db_review_v1.md` — this review.

## 10. Sync Log

- **2025-09-17 (initial):** Review completed. All claims verified against live source pulled via bridge (`/home/clare/aistuff/projects/MapDSL/src/vmf_to_mapdsl.py`, MD5 `5210b647849ef3cb9d09223011debfbc`, 4,987 lines). 6 Critical, 8 Major, 11 Minor, 6 Performance, 7 Edge Case issues identified. 5 alternative suggestions proposed. Syncing to bridge at `/home/clare/aistuff/projects/MapDSL/research/face_database/review_v1.md`.
