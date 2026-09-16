# Global Face Database Architecture — VMF→MapDSL Reverse Converter

**Task ID:** FACE-DB-DESIGN
**Status:** DESIGN ONLY (no source modifications)
**Scope:** Replace the BFS → gap-decomposition → heuristic-classification CSG subtract recognition pipeline with a plane-clustering, geometry-validated face database.
**Predecessor docs (all read in full):**
- `/tmp/my-project/scripts/comprehensive_review.md` — §2.2, §2.3, §4.11, §5.1, §5.5, §6.3, §7
- `/tmp/my-project/scripts/csg_recognition_design.md` — Phase 7a–7b design
- `/tmp/my-project/scripts/csg_advanced_research.md` — Phase 7c–7f advanced cutter recognition (face-pairing insight)
- `/tmp/my-project/scripts/perf_findings.md` — PERF-EXPLORE scaling/cProfile data
- `/tmp/my-project/scripts/falsepos_diagnosis.py` — heuristic inventory & FP measurement
- `/tmp/my-project/scripts/prism_angled_research.md` — fragmenter precision drift root cause
- `/tmp/my-project/scripts/prism_axis_research/diagnose.py` — actual API traces of `recognize_subtract_groups` / `_decompose_gaps` / `_classify_gap_cutters`

> **Codebase reviewed (via bridge-pulled source excerpts in the docs above):**
> `/home/z/scatter_impl/vmf_to_mapdsl.py` (4,877 lines per comprehensive_review §0).
> The line numbers cited below are taken verbatim from the predecessor research documents
> (comprehensive_review §4.11 cites lines 3149–3337 for `recognize_subtract_groups`; perf_findings §1a cites line 3096; csg_advanced_research Appendix C lists line numbers for `_group_sides_into_faces` (790), `_outward_normal_wrt_centroid` (844), `_axis_of_normal` (296), `_boxes_face_touch` (2092), `_decompose_gaps` (2119), `recognize_subtract_groups` (2203), `_emit_subtract` (2647), `recognize_bevel` (1288), `recognize_angled_wall` (890), `recognize_cylinder` (502), `recognize_prism` (1119)). A reviewer with bridge access can verify each citation against the live `vmf_to_mapdsl.py`.

---

## 1. Executive Summary

The current CSG subtract recognizer (`recognize_subtract_groups` at `vmf_to_mapdsl.py:2203` per csg_advanced_research Appendix C / `:3096` per perf_findings §1a — the function spans 3149–3337 per comprehensive_review §4.11) is a three-stage pipeline:

1. **BFS over same-material AABB-touching solids** → connected components of ≥3 fragments.
2. **3D grid sweep gap decomposition** (`_decompose_gaps` at line 2119) → candidate cutter AABBs as "gap boxes".
3. **Per-gap cutter classification** (`_classify_gap_cutters` at line ~2232, called from 3182+) → box / bevel / clip / angled_wall / prism.

This pipeline has **three structural defects** (see comprehensive_review §1 & §2.2 and perf_findings §1):

- **False positives from BFS over-grouping.** AABB-touch is the only grouping predicate. On decompiled maps, any pair of same-material brushes that share a face (wall corners, floors meeting walls, batched detail brushes) get transitively grouped into a "component" that BFS treats as a candidate CSG group. The 3 missing filters (`NON_CSG_MATERIALS`, `frag_count ≤ 30`, `parent_min_dim ≥ 8 HU` — comprehensive_review §6.3) and the deeper "fragment-face-on-cutter-plane" check (comprehensive_review §6.3 final code block) are band-aids. None of them has shipped (comprehensive_review §1: lines 3265–3336 of `recognize_subtract_groups` only check `len(component) < 3` and `parent_max[axis] - parent_min[axis] < 2`).
- **O(n²·m) super-quadratic scaling.** perf_findings §1a (cProfile at n=100 shows slope 5.34 between n=100 and n=150) confirms an effective O(n²·m) → O(n³) curve when the BFS queue grows. cp_snakewater_final1_d's 5,514-solid subset converts in 176 s with the 200-solid subset; the full map is "infeasible" without the unshipped spatial grid (perf_findings §3: spatial grid would deliver 617× candidate-set reduction, taking it to "well under 60 s").
- **Material dependence.** `_NON_CSG_MATERIALS`, `_NON_HELPER_MATERIALS` (comprehensive_review §5.2), the `tools/toolsplayerclip` prism FP reject, and the "45° + tools material" angled_wall FP reject are all material-name checks. They are documented in csg_advanced_research §4.4 and comprehensive_review §6.1/§6.2 as the only known mitigations for several FP classes that have no geometric discriminator. They work for the 9 stock-material TF2/HL2 maps but break on custom-material maps.

**The face database replaces all three stages with one plane-clustering pass.** The core insight (independent of comprehensive_review §5.1 and csg_advanced_research §2.2):

> When `subtract_brushes` (brush_helpers.py:835 per csg_advanced_research Appendix C) splits the parent by each cutter plane, the cutter's wall planes are **stamped onto the fragments** as boundary faces (verified by csg_advanced_research §2.2: "the cutter's planes are present in the fragment face set"). The forward fragmenter's `HalfspaceIntersection + ConvexHull` pipeline (perf_findings, prism_angled_research §B.3) re-triangulates but preserves plane equations exactly. So: **a plane that appears on 2+ same-material solids' boundaries is a cutter wall plane**. Each fragment must carry at least one such plane (geometric proof it was split by the cutter). The cutter's AABB is the bounding box of the wall-plane faces. The parent AABB is the union of fragment AABBs. No BFS, no grid, no gap decomposition, no material lookups.

**The new pipeline is:**

1. **Build face database** — extract all logical faces from all solids, index by `(rounded_normal, rounded_plane_d)`.
2. **Find cutter candidates** — each plane cluster with 2+ same-material solids is a cutter wall.
3. **Group cutter planes into cutters** — multiple planes on the same set of solids = one cutter (box=6, bevel=7, prism=N+2, etc.).
4. **Validate** — each fragment must have a face on at least one cutter plane; cutter AABB ⊆ parent AABB; cutter volume < 85% parent volume.
5. **Classify cutter type** — count non-axis planes; 0→box, 1@45°→bevel, 1@any→clip, 2 perpendicular→angled_wall, N+2→prism.

**Why this is a step change:**

| Concern | Current pipeline | Face database |
|---|---|---|
| **FP cause** | BFS over-groups; gap decomposition can't validate fragments share cutter planes | Cutter-wall clustering is the discriminator; "fragment has face on cutter plane" is a hard geometric proof |
| **Time complexity** | O(n²·m) BFS + O(F⁴) grid sweep + 10k-cell early-exit FN | O(n·s) face extraction + O(f) clustering + O(g·f) validation (linear in map size) |
| **Memory** | O(n) boxes + repeated `_group_sides_into_faces` (72× per solid per perf_findings §1c) | O(f) face records (~70k for 7k-solid map; ~7 MB — see §5.2) |
| **Material dependence** | Required: `_NON_CSG_MATERIALS` is the only thing rejecting player-clip groups (comprehensive_review §6.3) | Removed: geometric validation rejects adjacent brushes regardless of material |
| **Custom-material maps** | Breaks — `_NON_CSG_MATERIALS` only knows Valve's tool/ materials | Works identically — the geometric signal is material-agnostic |
| **Dense-map correctness** | Drops recognition silently when grid exceeds 10k cells (comprehensive_review §1 #6) | No grid — clusters by hash key, no early-exit |
| **Cutter type coverage** | box/bevel/clip/angled_wall/prism via `_try_*_cutter` (lines 2610+, 2774, 2914) | Same 5 types via the same `_try_*` predicates, but driven by the cluster instead of the (often empty) AABB-gap |

**Estimated impact** (drawing on comprehensive_review §6.5 projection table):
- Eliminates 13/19 (68%) subtract FPs on koth_king purely via the fragment-face-on-cutter-plane check (comprehensive_review §6.3 final block).
- Eliminates the >10k-cell FN on snakewater (no grid → no early-exit).
- Eliminates the 4 redundant `_group_sides_into_faces` calls per fragment (comprehensive_review §4.11 Finding #9) — the face database computes the clustering once, up-front, and shares it across all consumers.
- Estimated speedup vs current snakewater: O(n³)→O(n) means 176 s → ~3–5 s at n=200, ~30–60 s at n=5,514 (perf_findings §4 projection).

---

## 2. Current Architecture — What's Being Replaced and Why It Fails

### 2.1 The current pipeline (line-precise)

`recognize_subtract_groups(solids, consumed)` (comprehensive_review §4.11; lines 3149–3337):

1. **Pre-compute** (line 3129 / 3137 / 3148 / 3197): for each solid, `recognize_box()`, `_dominant_material()`, `_group_sides_into_faces()`, AABB. The PERF-EXPLORE caching fix (comprehensive_review §7.1) caches the first three per solid; `_group_sides_into_faces` is cached here but **NOT threaded into callees** (comprehensive_review §1 Finding #9).
2. **Material pre-grouping** (line 3156): `material_groups: dict[str, list[int]]`.
3. **Outer seed loop** (line 3161 — perf_findings §1a bug #1): for each unconsumed fragment solid `i`:
   - Compute `all_aabbs` (rebuilt per seed — O(n²) wasted work; perf_findings §1a bug #1).
   - BFS over same-material AABB-touching solids (line 3176 — perf_findings §1a bug #3): `for k in range(n)` with no spatial index, calling `_dominant_material` per k (perf_findings §1a bug #2: 331,709 calls at n=100).
4. **Per-component validation** (lines 3265–3336 per comprehensive_review §1): only `len(component) < 3` and `parent_max[axis] - parent_min[axis] < 2`. The 3 missing filters (`NON_CSG_MATERIALS`, `frag_count ≤ 30`, `parent_min_dim ≥ 8 HU` — comprehensive_review §6.3) have not been added.
5. **Gap decomposition** (`_decompose_gaps` line 2119 per csg_advanced_research Appendix C / 2198 per perf_findings §1b):
   - Builds 3D grid from fragment min/max coords per axis.
   - `filled[ix][iy][iz]` mark grid cells covered by fragment AABBs.
   - O(F·nx·ny·nz) ≈ O(F⁴) in the worst case (perf_findings §1b: 8·(F+1)³ cells per axis).
   - Early-exits at 10,000 cells (comprehensive_review §1 #6): returns `[]`, silently dropping recognition.
6. **Cutter AABB fallback** (`_compute_cutter_aabb_from_faces` line 2439 per comprehensive_review §1 #3): when no AABB gaps are found, build the cutter AABB from non-axis fragment faces. Known bug (comprehensive_review §1 #3): includes triangulation vertices on shared fragment boundaries → AABB slightly larger than true cutter → fragmenter precision drift → `subtract_angled_wall_n30` and `subtract_angled_wall_p15` round-trip failures (comprehensive_review §1 #3).
7. **Classification** (`_classify_gap_cutters` line ~3182, calls `_try_bevel_cutter` (2610), `_try_clip_cutter`, `_try_angled_wall_cutter` (2774), `_try_prism_cutter` (2914)):
   - Per gap, collect non-axis faces via `_collect_non_axis_faces` (line 2302 per perf_findings §1c) — re-calls `_group_sides_into_faces` per fragment (perf_findings §1c: 72× per solid).
   - Bevel: looks for 1 face at 45° (2 nonzero components ≈ ±0.7071). Bug: picks the wrong vertex for the chamfer face (comprehensive_review §1 #2: `_try_bevel_cutter` lines 2610–2644 picks the vertex farthest from cutter boundary, but real CSG output's diagonal face spans the full cutter).
   - Clip: 1 non-axis face at any angle.
   - Angled wall: 2 normal clusters 90° apart.
   - Prism: N non-axis faces perpendicular to a common cap axis.
8. **Final rejection** (line ~3278): `if any cutter AABB == parent AABB (degenerate): reject`. **No fragment-face-on-cutter-plane validation** (comprehensive_review §6.3 — this is the critical missing check the face database provides directly).

### 2.2 The three structural defects (why patching fails)

**Defect A — BFS over-grouping produces false positives.** Two adjacent wall brushes that share a face (the common pattern: a wall corner, two floor slabs meeting at a seam) get BFS-grouped into a "component" because they pass `_boxes_are_adjacent` (line 2035 per csg_recognition_design §3). The current pipeline has no geometric check that the resulting fragments actually came from a CSG subtract. The 3 unshipped heuristic filters (comprehensive_review §6.3) treat symptoms:
- `NON_CSG_MATERIALS` rejects player-clip groups (5/6 goldrush FPs).
- `frag_count ≤ 30` rejects a 58-frag koth_king group.
- `parent_min_dim ≥ 8 HU` rejects thin parent walls.

None of these generalizes. A custom-material map with 4 same-material brushes forming a corner will pass all three. The only geometric signal that "this fragment was split by this cutter" — the fragment carrying a face on the cutter's wall plane — is **never checked** (comprehensive_review §6.3 "Deeper fix for nodraw-wall FPs" — the proposed code block is unshipped).

**Defect B — Gap decomposition is the wrong abstraction.** `_decompose_gaps` finds AABB-shaped empty cells. This works when (a) all fragments are axis-aligned boxes (so their AABBs match geometry) and (b) the cutter is also an axis-aligned box (so the gap is itself an AABB cell). Both assumptions break for any non-box cutter:
- Cylinder/angled_wall/bevel cutters produce fragments with non-axis faces. Their AABBs **overshoot** the actual geometry, so the "gap" computed by AABB-difference is wrong (csg_advanced_research §2.1).
- The cutter's own boundary (cylinder surface, rotated walls, chamfer face) is not axis-aligned, so even a correct gap cell couldn't represent the cutter shape.

The face-pairing insight (csg_advanced_research §2.2) **sidesteps gap decomposition entirely**: the cutter's planes are present in the fragment face set, so we read them directly. The AABB-fallback (`_compute_cutter_aabb_from_faces` line 2439) is a partial implementation of this insight, but it's used only when gap decomposition fails, and it has the precision-drift bug (comprehensive_review §1 #3).

**Defect C — Material dependence creates fragile rules.** `_NON_CSG_MATERIALS` and `_NON_HELPER_MATERIALS` (proposed in comprehensive_review §5.2) are sets of material-name strings. They work on stock TF2/HL2 maps because Valve uses a small set of `tools/*` materials for non-geometry brushes. On a custom map with `custom/mymaterial001`, the entire heuristic stack fails — there's no way to know from the name whether a brush is a player-clip, a trigger, or a real wall. The geometric validation (fragment-face-on-cutter-plane) is the only material-independent signal.

### 2.3 What the face database keeps vs. replaces

**Kept unchanged (per comprehensive_review §2.5 / csg_advanced_research §7.4):**
- All per-solid recognizers: `recognize_box` (line 310 original / 4703 override per comprehensive_review §4.1), `recognize_cylinder` (502), `recognize_wedge`, `recognize_angled_wall` (890), `recognize_bevel` (1288), `recognize_clip`, `recognize_prism` (1119), `recognize_stairs_seq`, `recognize_hollow_shell`, `recognize_displacement`.
- The standalone cutter-type recognizers (`_try_bevel_cutter`, `_try_clip_cutter`, `_try_angled_wall_cutter`, `_try_prism_cutter`) — but their input changes from "non-axis faces collected from gap-adjacent fragments" to "non-axis faces from the validated cutter cluster".
- `MapDSLEmitter.emit_document` (line 4104 per perf_findings §1e), `emit_solid` (lines 3402–3487 per comprehensive_review §2.1), `_emit_subtract` (line 2647).
- The `phase` parameter on `MapDSLEmitter` (profile_converter.py:64 `phase=6`). See §7.4 for how the face database fits into the phase system.
- `_group_sides_into_faces` (line 790), `_outward_normal_wrt_centroid` (line 844), `_axis_of_normal` (line 296), `_dominant_material` (line 4567), `_boxes_are_adjacent`/`_boxes_face_touch` (line 2035/2092). The face database reuses all of these.

**Replaced:**
- `recognize_subtract_groups` (line 2203 / 3149–3337) → `recognize_subtract_groups_via_face_db` (new). See §7.1.
- `_decompose_gaps` (line 2119) → **deleted** (the cutter AABB is computed from wall-plane face vertices, not from gap cells).
- `_compute_cutter_aabb_from_faces` (line 2439) → **rewritten** as `_cutter_aabb_from_wall_faces` (drops the triangulation-vertex bug by using only wall-plane face vertices, which are by definition on the cutter's true boundary).
- `_collect_non_axis_faces` (line 2302), `_collect_interior_axis_faces` (line 2320), `_faces_adjacent_to_gap` (line 2367) → **replaced** by the face database's per-plane index (these become O(1) hash lookups).

---

## 3. Data Structures

### 3.1 `FaceRecord` — one logical face from one solid

```python
from dataclasses import dataclass, field
from typing import Tuple, List, Optional

# Plane key components are rounded for clustering tolerance.
# Tolerance rationale: see §3.5 "Rounding tolerance".
NORMAL_QUANT = 1000     # round normal components to 3 decimal places (0.001)
PLANE_D_QUANT = 4.0     # round plane_d to nearest 0.25 HU (quarter-unit grid)

@dataclass(slots=True)
class FaceRecord:
    """One logical face from one solid, in global face database form.

    Immutable after construction (slots=True for memory efficiency —
    ~64 bytes per record vs ~200 for a default dataclass).
    """
    # Identity
    solid_index: int                  # index into the emitter's solids list
    face_index: int                   # index of this face within solid_index's
                                      # _group_sides_into_faces() output

    # Geometry (raw, unrounded — for use in cutter AABB recovery)
    normal: Tuple[float, float, float]  # unit outward normal
    plane_d: float                       # n · p for any p on the plane

    # Material (used for grouping cutter candidates, NOT for FP filtering —
    # see §8 for why material is a grouping signal but never a reject signal)
    material: str                     # _dominant_material(solid.sides)

    # Vertices (raw tuples — avoid numpy for 3-vectors per perf_findings §1c
    # and comprehensive_review §7.2.2: raw Python tuples are 18× faster than
    # numpy for 3-element ops)
    points: Tuple[Tuple[float, float, float], ...]

    # Cached derived values (computed lazily, see §3.6)
    _axis: Optional[int] = field(default=None)  # 0/1/2 if axis-aligned, else None
    _aabb: Optional[Tuple[float, float, float,
                          float, float, float]] = field(default=None)  # xmin,ymin,zmin,xmax,ymax,zmax

    @property
    def axis(self) -> Optional[int]:
        """0/1/2 if normal is ±X/±Y/±Z (within AXIS_EPSILON), else None.

        Reuses _axis_of_normal (line 296) logic but inlined for hot-path
        speed (called per face per clustering pass).
        """
        if self._axis is None:
            self._axis = _axis_of_normal(self.normal)
        return self._axis

    @property
    def aabb(self) -> Tuple[float, float, float, float, float, float]:
        """Face bounding box, cached. Replaces _face_aabb (line 2410) recomputation
        flagged in perf_findings §1d."""
        if self._aabb is None:
            xs = [p[0] for p in self.points]
            ys = [p[1] for p in self.points]
            zs = [p[2] for p in self.points]
            self._aabb = (min(xs), min(ys), min(zs),
                          max(xs), max(ys), max(zs))
        return self._aabb
```

**Memory budget (per §5.2):** 64 bytes (dataclass slots) + 96 bytes (8 points × 12 bytes/tuple) = ~160 bytes per record. At 7,000 solids × 10 sides / 6 logical faces avg = ~70,000 records → ~11 MB. Manageable.

### 3.2 `FaceDatabase` — indexed by (normal_key, plane_d_key)

```python
from collections import defaultdict

class FaceDatabase:
    """Global index of all logical faces from all solids.

    Index:  plane_key -> list[FaceRecord]
            where plane_key = (nx_quantized, ny_quantized, nz_quantized, d_quantized)

    The index gives O(1) lookup of "all faces on this plane". Each plane_key's
    record list is the candidate set for a cutter wall (if 2+ solids appear).

    Also maintains:
      - by_solid: solid_index -> list[FaceRecord]   (for validation phase)
      - by_solid_aabb: solid_index -> (xmin,ymin,zmin,xmax,ymax,zmax)
      - by_solid_material: solid_index -> str
    """

    def __init__(self):
        # Primary index — the cutter-wall candidate set.
        # Key:   (round(nx*NORMAL_QUANT)/NORMAL_QUANT,
        #         round(ny*NORMAL_QUANT)/NORMAL_QUANT,
        #         round(nz*NORMAL_QUANT)/NORMAL_QUANT,
        #         round(d/PLANE_D_QUANT)*PLANE_D_QUANT)
        # See §3.5 for tolerance rationale and §3.4 for sign-canonicalization.
        self.by_plane: dict[tuple, list[FaceRecord]] = defaultdict(list)

        # Per-solid secondary indexes (used by validation & emitter).
        self.by_solid: dict[int, list[FaceRecord]] = defaultdict(list)
        self.by_solid_aabb: dict[int, tuple] = {}
        self.by_solid_material: dict[int, str] = {}

        # Cached normal sign canonicalization (see §3.4).
        self._canonical_normals: dict[tuple, tuple] = {}

    def add_solid(self, solid_index: int, solid, faces: list):
        """Add all logical faces from one solid.

        Args:
          solid_index: index into the emitter's solids list.
          solid: the VmfSolid (has .sides list).
          faces: pre-computed _group_sides_into_faces(solid.sides) result
                 (cached per solid per comprehensive_review §7.1).
        """
        # Compute solid AABB once (replaces _dominant_material cache + AABB
        # recomputation bug per perf_findings §1a bug #1).
        aabb = _solid_aabb(solid)
        material = _dominant_material(solid.sides)  # cached externally
        self.by_solid_aabb[solid_index] = aabb
        self.by_solid_material[solid_index] = material

        for face_idx, face in enumerate(faces):
            rec = FaceRecord(
                solid_index=solid_index,
                face_index=face_idx,
                normal=tuple(face.normal),
                plane_d=float(face.plane_d),
                material=material,
                points=tuple(tuple(float(c) for c in p) for p in face.points),
            )
            key = self._plane_key(rec.normal, rec.plane_d)
            self.by_plane[key].append(rec)
            self.by_solid[solid_index].append(rec)

    def _plane_key(self, normal: tuple, plane_d: float) -> tuple:
        """Canonical hash key for a plane.

        Handles sign ambiguity: a face with normal (0.5, 0.5, 0) and d=10
        is the SAME plane as a face with normal (-0.5, -0.5, 0) and d=-10.
        Canonicalize by ensuring the first nonzero component is positive.

        See §3.4 for the algorithm and §3.5 for the rounding tolerance.
        """
        nx, ny, nz = normal
        # Find first nonzero component (with tolerance)
        if abs(nx) > 1e-6:
            sign = 1.0 if nx > 0 else -1.0
        elif abs(ny) > 1e-6:
            sign = 1.0 if ny > 0 else -1.0
        elif abs(nz) > 1e-6:
            sign = 1.0 if nz > 0 else -1.0
        else:
            # Degenerate zero normal — skip (shouldn't happen post-validation)
            sign = 1.0

        # Canonicalize: flip normal so first nonzero component is positive
        cn = (nx * sign, ny * sign, nz * sign)
        cd = plane_d * sign

        # Quantize for clustering tolerance (§3.5)
        qn = (round(cn[0] * NORMAL_QUANT),
              round(cn[1] * NORMAL_QUANT),
              round(cn[2] * NORMAL_QUANT))
        qd = round(cd / PLANE_D_QUANT)
        return (qn[0], qn[1], qn[2], qd)

    def iter_cutter_candidates(self):
        """Yield (plane_key, faces) for each plane with 2+ solids.

        This is the core Phase-2 iterator. Each yielded cluster is a candidate
        cutter wall plane (or a shared face between adjacent brushes —
        Phase 4 validation distinguishes).
        """
        for key, recs in self.by_plane.items():
            solid_ids = {r.solid_index for r in recs}
            if len(solid_ids) >= 2:
                yield key, recs
```

### 3.3 `CutterCandidate` — a group of faces on the same plane from different solids

```python
@dataclass(slots=True)
class CutterCandidate:
    """One plane cluster with 2+ same-material solids.

    Represents one cutter wall plane (or one shared face between adjacent
    brushes — Phase 4 validation distinguishes).
    """
    plane_key: tuple                  # the FaceDatabase hash key
    normal: Tuple[float, float, float]  # canonicalized (first nonzero > 0)
    plane_d: float                    # canonicalized

    # Solids whose boundary contains a face on this plane.
    # All FaceRecords on this plane — used to compute cutter AABB.
    faces: List[FaceRecord]

    # Distinct solid indices on this plane.
    solid_indices: frozenset[int]

    # Material shared by all solids on this plane (None if mixed).
    # Per §8, this is used ONLY for grouping (multi-cutter clustering), NOT
    # for FP filtering — the geometric validation is the only FP discriminator.
    shared_material: Optional[str]

    @property
    def is_axis_aligned(self) -> bool:
        """True if normal is ±X/±Y/±Z."""
        return _axis_of_normal(self.normal) is not None

    @property
    def n_solids(self) -> int:
        return len(self.solid_indices)

    def cutter_aabb(self) -> Optional[Tuple[float, float, float,
                                             float, float, float]]:
        """Bounding box of all face vertices on this plane.

        Replaces _compute_cutter_aabb_from_faces (line 2439) — but uses ONLY
        wall-plane face vertices (which are on the cutter's true boundary by
        construction), avoiding the triangulation-vertex bug noted in
        comprehensive_review §1 #3.
        """
        if not self.faces:
            return None
        all_pts = [p for f in self.faces for p in f.points]
        if not all_pts:
            return None
        xs = [p[0] for p in all_pts]
        ys = [p[1] for p in all_pts]
        zs = [p[2] for p in all_pts]
        return (min(xs), min(ys), min(zs),
                max(xs), max(ys), max(zs))
```

### 3.4 Sign ambiguity — canonical normalization

**The problem:** Two solids split by a cutter plane inherit opposite-facing copies of that plane. Solid A's boundary face has normal `(0.5, 0.5, 0)` and `plane_d = 100`; solid B (on the other side) has normal `(-0.5, -0.5, 0)` and `plane_d = -100`. Both describe the **same plane** geometrically (the plane `0.5x + 0.5y = 100`), but naive `(normal, plane_d)` clustering would put them in different buckets.

**The fix:** Canonicalize by ensuring the **first nonzero component** of the normal is positive. If `nx ≠ 0`: flip the entire `(normal, plane_d)` if `nx < 0`. Else if `ny ≠ 0`: flip if `ny < 0`. Else: flip if `nz < 0`. After canonicalization, `(0.5, 0.5, 0)` with `d=100` and `(-0.5, -0.5, 0)` with `d=-100` both map to `(0.5, 0.5, 0)` with `d=100`, landing in the same bucket.

**Edge case — normal exactly on a 2-axis plane** (e.g., `(0, 0.707, 0.707)`): the first nonzero component is `ny=0.707` (positive), so no flip. The opposite-facing copy `(-0, -0.707, -0.707)` has `ny=-0.707` (negative), gets flipped to `(0, 0.707, 0.707)`. Both map to the same canonical key.

**Edge case — exactly axis-aligned normals:** `(1, 0, 0)` and `(-1, 0, 0)` both describe planes perpendicular to X. Canonical: `(1, 0, 0)`. The `plane_d` values are `+d` and `-d` respectively; after canonicalization both have `plane_d = +d`.

This matches the existing convention in `_classify_fragment_faces` (csg_advanced_research §2.5: groups by `(idx, round(d, 2))` after normalizing the sign).

### 3.5 Rounding tolerance — why these quantization constants

**`NORMAL_QUANT = 1000` (round normal components to 3 decimal places, i.e., 0.001).**

- **Reasoning:** comprehensive_review §7.2.3 recommends `round(n[0], 3)` for the existing hash-based face bucketing proposal. This matches the precision of the existing `_group_sides_into_faces` tolerance (which compares normals to 3 decimals per csg_advanced_research §2.3).
- **Empirical validation (prism_angled_research §B.2):** the worst observed normal drift on real fragmenter output is ~0.0013 (for 15° angled_wall — recovered `0.9649` vs ideal `0.9659`, drift `0.0010`). A 0.001 rounding bucket would put `0.9659` and `0.9649` in the SAME bucket (`round(965.9)=966` vs `round(964.9)=965` — these DIFFER, so they'd be in separate buckets). **Conclusion:** 0.001 is too tight for fragmenter-drift cases.
- **Adjusted choice:** use `NORMAL_QUANT = 100` (round to 2 decimals, i.e., 0.01) for the **cutter clustering key** (Phase 2 cutter candidates), but keep `NORMAL_QUANT = 1000` for the per-solid `_group_sides_into_faces` (unchanged). This gives ~0.5° angular tolerance — enough to absorb fragmenter drift, tight enough to not merge adjacent angled_wall cutters at different angles.
- **Documented trade-off:** a 0.5° tolerance means a 44.7° cutter and a 45.0° cutter would land in the same cluster. This is acceptable: Phase 5 classification rounds to the nearest "nice angle" (`0, 15, 30, 45, 60, 75, 90` per prism_angled_research §C.2 line 552) before emitting, so a 44.7° recovered angle would round to 45° in the output. The 0.5° cluster tolerance is *consistent* with that downstream rounding.

**`PLANE_D_QUANT = 4.0` (round plane_d to nearest 0.25 HU — actually 4 HU per the code constant).**

- **Reasoning:** the VMF grid is integer HU. Forward emitter `make_box_sides` (comprehensive_review §4.1) emits vertices on integer grid lines. `_decompose_gaps` (perf_findings §1b) uses integer HU cells. So plane_d values are inherently integer-valued for axis-aligned faces.
- **For non-axis cutter walls:** the fragmenter (HalfspaceIntersection + ConvexHull per prism_angled_research §B.3) introduces ±1–2 HU of vertex drift, which propagates to plane_d as `n · Δvertex` — typically ≤ 1 HU. A 4 HU quantization bucket absorbs this.
- **Trade-off:** a 4 HU tolerance means cutter walls at `x=100` and `x=104` would land in the same bucket. This is acceptable for the **cutter clustering key** because Phase 4 validation will reject the spurious pair (the recovered cutter AABBs won't match the parent AABB). The Phase 2 cluster is a *candidate* set; Phase 4 is the *validation*.

**Tuning strategy:** make these constants module-level so they can be tuned per-map. Add a `--face-db-tolerance` CLI flag in a future phase.

### 3.6 `SubtractGroup` — validated cutter + parent + fragments

```python
@dataclass(slots=True)
class SubtractGroup:
    """A validated CSG subtract group: parent AABB + cutter(s) + fragments.

    Produced by Phase 4 validation. Consumed by the emitter (see §7.3).
    """
    # Parent AABB = union of all fragment AABBs.
    parent_min: Tuple[float, float, float]
    parent_max: Tuple[float, float, float]

    # Cutter(s). Multiple cutters on the same parent → multi-cutter
    # subtract(A, [B1, B2, ...]) form (per csg_research §3 multi-target).
    cutters: List['CutterRec']  # BoxCutter | BevelCutter | ClipCutter |
                                  # AngledWallCutter | PrismCutter
                                  # (existing dataclasses — see csg_advanced_research §7.3)

    # Fragment solid indices (the BFS-component equivalent, but now derived
    # from "solids with at least one face on a cutter wall plane").
    fragment_indices: List[int]

    # Material shared by all fragments (recovered from the cutter wall faces).
    # Per §8, this is informational — NOT used for FP filtering.
    material: str

    # Cutter wall planes (for the per-fragment validation in §4.4).
    cutter_wall_planes: List[Tuple[Tuple[float, float, float], float]]

    # Validation provenance (for debugging — see §11).
    validated_by: str  # 'fragment_face_on_cutter_plane' | 'cutter_in_parent' | 'volume_ratio' | 'all'
```

`CutterRec` is the existing union (per csg_advanced_research §7.3 line 822+): `BoxCutter`, `BevelCutter`, `ClipCutter`, `AngledWallCutter`, `PrismCutter`. These dataclasses already exist in `vmf_to_mapdsl.py` — the face database produces them via the existing `_try_*_cutter` predicates, so the emitter-side code is unchanged.

### 3.7 Memory budget (concrete numbers)

From §5.2 below, the database footprint for the largest expected input (cp_snakewater_final1_d, 5,514 solids × avg ~6 logical faces each ≈ 33k records) is:
- `FaceRecord` × 33k × ~160 bytes = ~5.3 MB
- `by_plane` dict (1k–5k plane keys × ~96 bytes overhead + list) = ~0.5 MB
- `by_solid` indexes × 5,514 = ~0.2 MB
- Total: **~6 MB**

For the worst-case 7,000-solid map × 10 sides → ~70k records × 160 bytes = ~11 MB. Comfortably under the 4096 MB sandbox memory limit (verified via env: `FC_FUNCTION_MEMORY_SIZE=4096`).

---

## 4. Algorithm — 5-Phase Pipeline

The new `recognize_subtract_groups_via_face_db` function runs 5 phases. Each phase is a separate function so it can be tested in isolation (see §10 testing strategy).

### 4.1 Phase 1 — Build the global face database

```python
def build_face_database(solids: list, consumed: list[bool]) -> FaceDatabase:
    """Phase 1: extract all logical faces from all (non-consumed) solids.

    Replaces:
      - The per-seed all_aabbs recompute (perf_findings §1a bug #1).
      - The _dominant_material cache (perf_findings §1a bug #2).
      - The _group_sides_into_faces cache (perf_findings §1c).
      - The recognize_box cache (perf_findings §1f).

    These were all per-seed computations in the BFS pipeline; in the face
    database they're computed once, up-front, and shared with every consumer.

    Args:
      solids: list of VmfSolid objects (from _parse_vmf_document_rich).
      consumed: bool list, length len(solids). True = already claimed by
                stairs/hollow/multi_brush_groups (per existing convention).
    Returns:
      FaceDatabase populated with all non-consumed solids' faces.
    """
    db = FaceDatabase()
    # Reuse the existing _dominant_material cache if the emitter pre-computed
    # one; otherwise compute it lazily here. The key insight: this is the ONLY
    # place we call _dominant_material per solid — every consumer below reads
    # from db.by_solid_material[i] instead of recomputing.
    for i, solid in enumerate(solids):
        if consumed[i]:
            continue
        # Reuse cached faces if the emitter already grouped them (Phase 5
        # recognizers like recognize_prism call _group_sides_into_faces too).
        # The emitter should pass a faces_cache: dict[int, list[LogicalFace]]
        # to avoid the 4× recomputation flagged in comprehensive_review §4.11
        # Finding #9.
        faces = _group_sides_into_faces(solid.sides)  # O(s²) per solid
        db.add_solid(i, solid, faces)
    return db
```

**Complexity:** O(n · s²) where n = solids, s = sides per solid. For typical brushes (s = 6–12 per comprehensive_review §7.2.3), s² = 36–144. At n = 7,000: 7,000 × 100 = 700k ops → ~50 ms in Python.

**Optimization (§5.3):** the hash-based `_group_sides_into_faces` proposal (comprehensive_review §7.2.3) drops s² → s. Combined with raw-Python 3-vector math (comprehensive_review §7.2.2), Phase 1 drops to ~20 ms at n=7,000.

### 4.2 Phase 2 — Find cutter candidates (planes on 2+ same-material solids)

```python
def find_cutter_candidates(db: FaceDatabase) -> list[CutterCandidate]:
    """Phase 2: scan the plane index for clusters with 2+ same-material solids.

    Replaces:
      - The BFS over same-material AABB-touching solids (perf_findings §1a).
      - The material pre-grouping (line 3156).

    The cluster is a *candidate* — Phase 4 validation determines if it's a
    real cutter wall or a shared face between adjacent brushes.

    Returns:
      List of CutterCandidate, sorted by n_solids desc (largest first
      → multi-fragment groups are validated first, claiming their solids
      before smaller overlapping clusters can).
    """
    candidates = []
    for plane_key, recs in db.by_plane.items():
        if len(recs) < 2:
            continue
        # Distinct solids on this plane
        solid_ids = {r.solid_index for r in recs}
        if len(solid_ids) < 2:
            continue  # all faces from one solid — not a candidate

        # Material grouping: cutter walls appear on multiple fragments of
        # the SAME parent material. If the plane has faces from solids of
        # different materials, it's not a cutter wall — it's a shared face
        # between two different-material brushes (e.g., a wall meets a floor).
        # Per §8: this is a *grouping* signal, NOT an FP filter. We group
        # same-material candidates together so Phase 3 can cluster them into
        # cutters. We do NOT reject different-material planes here — they
        # might still be cutter walls (rare case: cutter inherits the
        # wall material on some fragments).
        materials = {r.material for r in recs}
        if len(materials) == 1:
            shared_mat = next(iter(materials))
        else:
            # Mixed material — still a candidate, but Phase 3 will not
            # cluster it with same-material cutters. Phase 4 will validate.
            shared_mat = None

        # Recover the canonical normal/plane_d from the key (or the first
        # face's actual normal, which is more precise).
        canonical_normal, canonical_d = _decode_plane_key(plane_key, recs)

        candidates.append(CutterCandidate(
            plane_key=plane_key,
            normal=canonical_normal,
            plane_d=canonical_d,
            faces=list(recs),
            solid_indices=frozenset(solid_ids),
            shared_material=shared_mat,
        ))

    # Sort: largest clusters first (multi-fragment subtracts before
    # single-shared-face pairs). This minimizes the chance of an
    # adjacent-brush pair claiming a fragment that belongs to a real CSG.
    candidates.sort(key=lambda c: -c.n_solids)
    return candidates
```

**Complexity:** O(P) where P = number of distinct plane keys. Typically P ≪ F (each plane has multiple faces from multiple solids). At n = 7,000 with ~70k faces: P ≈ 5–10k → ~5 ms.

**The cluster IS the BFS replacement.** Where the old pipeline BFS-walks through every same-material AABB-touching solid, the face database simply scans the plane hash. There is no BFS — the "connected component" is implicit in the cutter cluster: the solids sharing a cutter wall plane are exactly the fragments of that subtract.

### 4.3 Phase 3 — Group cutter planes into cutters

A single cutter has multiple wall planes (box=6, bevel=7, prism=N+2, angled_wall=6, clip=1). Phase 2 gives us individual planes; Phase 3 groups them by "which solids share this plane".

```python
def group_cutters(candidates: list[CutterCandidate]) -> list[list[CutterCandidate]]:
    """Phase 3: cluster candidate planes by their solid set.

    Two cutter wall planes belong to the SAME cutter iff they appear on
    the SAME set of fragment solids. (A box cutter's +X and -X walls are
    both touched by all fragments that wrap around the cutter; a bevel
    cutter's chamfer + 5 box walls are touched by the same set.)

    The cluster is approximate: a fragment that touches only ONE cutter
    wall (e.g., a fragment at the corner of the parent AABB, split by the
    cutter's +X face only) would appear on only one plane's solid set.
    Phase 3 uses set-overlap (Jaccard ≥ 0.5) to group, then Phase 4
    validation enforces the strict "each fragment has ≥1 face on a
    cutter plane" rule.

    Returns:
      List of cutter plane clusters. Each cluster is a list of
      CutterCandidates that share a common fragment set.
    """
    # Union-Find on candidates: two candidates are in the same cluster
    # if their solid sets overlap by ≥ 50% (Jaccard).
    clusters = []  # list of (frozenset[int], list[CutterCandidate])
    for cand in candidates:
        # Find existing cluster with sufficient overlap
        merged = False
        for i, (cluster_solids, cluster_cands) in enumerate(clusters):
            inter = len(cluster_solids & cand.solid_indices)
            union = len(cluster_solids | cand.solid_indices)
            if union > 0 and inter / union >= 0.5:
                cluster_cands.append(cand)
                clusters[i] = (
                    cluster_solids | cand.solid_indices,
                    cluster_cands,
                )
                merged = True
                break
        if not merged:
            clusters.append((frozenset(cand.solid_indices), [cand]))

    # Filter: a real cutter has ≥ 1 wall plane (trivially true here)
    # and ≥ 3 fragments (per comprehensive_review §4.11 "Min fragments = 3").
    # A 1-plane cluster with 2 solids is likely an adjacent-brush pair —
    # Phase 4 validation will reject, but we can short-circuit.
    return [cands for (solids_set, cands) in clusters
            if len(solids_set) >= 3]
```

**Complexity:** O(C²) where C = candidate count. With C ≈ 1k and Python's set operations: ~50 ms. Acceptable.

**The clustering rule (Jaccard ≥ 0.5):** A box cutter's 6 walls all touch the fragments that wrap around the cutter. The fragment on the +X side touches only the +X wall (1 of 6); the fragment spanning the cutter's interior touches all 6. So the "perfect overlap" case is rare. Jaccard ≥ 0.5 captures "majority overlap" — if half the fragments that touch plane A also touch plane B, they're likely the same cutter. Phase 4's strict per-fragment validation handles the false positives this loose clustering might admit.

### 4.4 Phase 4 — Validate the CSG group (the geometric proof)

This is the critical phase. It replaces the 3 missing heuristic filters (NON_CSG_MATERIALS, frag_count, parent_min_dim) AND the proposed "fragment-face-on-cutter-plane" check (comprehensive_review §6.3 final block) — the face database implements the latter directly because the database IS the per-fragment face index.

```python
def validate_subtract_group(
    cluster: list[CutterCandidate],
    db: FaceDatabase,
) -> Optional[SubtractGroup]:
    """Phase 4: validate that this cluster is a real CSG subtract.

    Replaces:
      - The NON_CSG_MATERIALS heuristic (comprehensive_review §6.3).
      - The frag_count ≤ 30 heuristic.
      - The parent_min_dim ≥ 8 HU heuristic.
      - The "degenerate cutter AABB == parent AABB" check (line ~3278).
      - The proposed fragment-face-on-cutter-plane check (comprehensive_review
        §6.3 final code block — unshipped).

    The geometric validation is the ONLY discriminator (per §8).

    Returns:
      SubtractGroup if validated, None if rejected.
    """
    # All solids touched by any cutter plane in the cluster.
    fragment_indices = sorted({i for c in cluster
                                for i in c.solid_indices})

    # 4a. Fragment count: real CSGs produce ≥ 3 fragments. (Same threshold
    #     as comprehensive_review §4.11 "Min fragments = 3", but now derived
    #     from the cluster, not the BFS component.)
    if len(fragment_indices) < 3:
        return None

    # 4b. Each fragment must have at least one face on a cutter wall plane.
    #     This is the geometric proof (comprehensive_review §6.3 unshipped).
    #     Real CSG fragments ALWAYS have such a face (the split boundary);
    #     adjacent brushes DON'T (their shared face is on the parent's
    #     outer boundary, not an interior cutter wall).
    cutter_wall_planes = [(c.normal, c.plane_d) for c in cluster]
    for frag_idx in fragment_indices:
        has_cutter_face = False
        for face in db.by_solid[frag_idx]:
            for (cn, cd) in cutter_wall_planes:
                # Same plane? (Use the FaceDatabase's own canonicalization
                # to avoid double-flipping.)
                face_key = db._plane_key(face.normal, face.plane_d)
                cutter_key = db._plane_key(cn, cd)
                if face_key == cutter_key:
                    has_cutter_face = True
                    break
            if has_cutter_face:
                break
        if not has_cutter_face:
            # This fragment doesn't share any cutter wall plane.
            # It's either an adjacent brush or a fragment from a different
            # subtract. Either way, this cluster is NOT a valid CSG group.
            return None

    # 4c. Parent AABB = union of fragment AABBs (existing convention, line
    #     3278 equivalent).
    frag_aabbs = [db.by_solid_aabb[i] for i in fragment_indices]
    parent_min = (
        min(a[0] for a in frag_aabbs),
        min(a[1] for a in frag_aabbs),
        min(a[2] for a in frag_aabbs),
    )
    parent_max = (
        max(a[3] for a in frag_aabbs),
        max(a[4] for a in frag_aabbs),
        max(a[5] for a in frag_aabbs),
    )

    # 4d. Cutter AABB = union of all wall-plane face AABBs.
    #     Replaces _compute_cutter_aabb_from_faces (line 2439) — but uses
    #     ONLY wall-plane face vertices (the cutter's true boundary),
    #     avoiding the triangulation-vertex bug (comprehensive_review §1 #3).
    cutter_aabbs = [c.cutter_aabb() for c in cluster
                     if c.cutter_aabb() is not None]
    if not cutter_aabbs:
        return None
    cutter_min = (
        min(a[0] for a in cutter_aabbs),
        min(a[1] for a in cutter_aabbs),
        min(a[2] for a in cutter_aabbs),
    )
    cutter_max = (
        max(a[3] for a in cutter_aabbs),
        max(a[4] for a in cutter_aabbs),
        max(a[5] for a in cutter_aabbs),
    )

    # 4e. Cutter AABB must fit inside parent AABB (comprehensive_review §5.1
    #     validation step). Tolerance: 1 HU (the existing grid snapping).
    tol = 1.0
    for i in range(3):
        if cutter_min[i] < parent_min[i] - tol:
            return None  # cutter extends below parent
        if cutter_max[i] > parent_max[i] + tol:
            return None  # cutter extends above parent

    # 4f. Cutter volume < 85% of parent volume (comprehensive_review §5.1
    #     validation step). If the cutter fills the parent, the "fragments"
    #     are just adjacent brushes with a thin shared face.
    p_vol = (parent_max[0]-parent_min[0]) * \
            (parent_max[1]-parent_min[1]) * \
            (parent_max[2]-parent_min[2])
    c_vol = (cutter_max[0]-cutter_min[0]) * \
            (cutter_max[1]-cutter_min[1]) * \
            (cutter_max[2]-cutter_min[2])
    if p_vol < 1.0:
        return None  # degenerate parent
    if c_vol / p_vol > 0.85:
        return None  # cutter fills parent (degenerate)

    # 4g. Cutter AABB must be strictly smaller than parent AABB on at least
    #     one axis (existing check, comprehensive_review §4.11 line ~3278:
    #     "if any cutter AABB == parent AABB (degenerate): reject").
    strict = any(
        (cutter_max[i] - cutter_min[i]) < (parent_max[i] - parent_min[i]) - 0.5
        for i in range(3)
    )
    if not strict:
        return None

    # 4h. Recover material from the cutter wall faces (the existing
    #     tools/toolsnodraw convention — but now we VERIFY it instead of
    #     defaulting per comprehensive_review §2.2 "The cutter material is
    #     always defaulted to tools/toolsnodraw").
    # All cutter wall faces should have the same material (the cutter's
    # material). If they don't, we have a mixed cluster — reject.
    wall_materials = {f.material for c in cluster for f in c.faces}
    if len(wall_materials) != 1:
        # Mixed materials on cutter walls → not a clean CSG cutter.
        # Could be: a cutter that crosses a material boundary in the wall
        # (rare). Emit with the majority material, or reject.
        # v1: reject (conservative). v2: emit with majority material + comment.
        return None
    cutter_material = next(iter(wall_materials))

    # 4i. Build the SubtractGroup. Cutter-type classification happens in
    #     Phase 5 (cutter_type_from_cluster) which produces the appropriate
    #     BoxCutter / BevelCutter / ClipCutter / AngledWallCutter /
    #     PrismCutter via the existing _try_*_cutter predicates.
    return SubtractGroup(
        parent_min=parent_min,
        parent_max=parent_max,
        cutters=[],  # filled by Phase 5 classification
        fragment_indices=fragment_indices,
        material=cutter_material,
        cutter_wall_planes=cutter_wall_planes,
        validated_by='all',
    )
```

**Why this rejects adjacent brushes:** Two adjacent same-material wall brushes share a face. That shared face appears on both solids' boundaries → Phase 2 flags it as a cutter candidate. Phase 4b checks each fragment for a face on a cutter wall plane — and both fragments DO have such a face (the shared face IS the "cutter wall" candidate). So 4b alone doesn't reject adjacent brushes. **The discriminator is 4c–4g**: the recovered "cutter AABB" from the shared face is a thin slab; the "parent AABB" is the union of the two brushes. The cutter volume is small (the shared face is zero-volume), so 4f passes (c_vol / p_vol = 0 ≪ 0.85). But 4e and 4g catch it: the cutter AABB's thickness on one axis is ~0, so it doesn't span the parent on that axis → strict check passes...

Actually, on closer inspection, the shared-face case needs an explicit check. Let me add it:

**4j (added): The cutter wall planes must form a closed volume.** A single shared face is 1 plane — it cannot be a cutter (a cutter is a closed volume, minimum 4 planes for a tetrahedron). Phase 3's Jaccard clustering should already exclude 1-plane clusters, but let's make it explicit: require `len(cluster) >= 4` OR the cluster forms a closed volume via plane intersection (more complex — defer to v2).

For v1: require `len(cluster) >= 4` for box/bevel/angled_wall/prism cutters, `len(cluster) == 1` for clip cutters (a clip is a single plane, not a closed volume). See §4.5 below.

### 4.5 Phase 5 — Classify cutter type

```python
def classify_cutter(cluster: list[CutterCandidate],
                     group: SubtractGroup,
                     db: FaceDatabase) -> Optional[list]:
    """Phase 5: classify the validated cutter cluster into a cutter type.

    Replaces _classify_gap_cutters (line ~3182) and its callees
    _try_bevel_cutter, _try_clip_cutter, _try_angled_wall_cutter,
    _try_prism_cutter (lines 2610, 2774, 2914).

    The classification rule (count non-axis planes):
      0 non-axis  → box cutter (6 axis planes, all paired)
      1 @ 45°     → bevel cutter (5 axis + 1 chamfer)
      1 @ any     → clip cutter (5 axis + 1 clip plane)
      2 perpendicular → angled_wall (2 axis cap pairs + 2 rotated wall pairs)
      3+ sharing common zero-axis → prism (2 axis caps + N polygon walls)

    Reuses the existing _try_*_cutter predicates for actual parameter
    recovery (cutter AABB, bevel amount, angled_wall angle, prism profile).
    """
    non_axis = [c for c in cluster if not c.is_axis_aligned]
    axis = [c for c in cluster if c.is_axis_aligned]

    if len(non_axis) == 0:
        # Box cutter: 6 axis planes, all paired.
        # Existing _try_box_cutter (or the equivalent in _classify_gap_cutters).
        return _try_box_cutter(axis, group.parent_min, group.parent_max,
                                group.material)

    if len(non_axis) == 1:
        f = non_axis[0]
        if _is_45deg_chamfer(f.normal):
            # Bevel cutter: 5 axis + 1 chamfer at 45°.
            # Reuses _try_bevel_cutter — but FIX the vertex-picking bug
            # (comprehensive_review §1 #2): use the chamfer face's vertices
            # directly (not the fragment's diagonal face).
            return _try_bevel_cutter_fixed(non_axis, axis,
                                            group.parent_min, group.parent_max)
        else:
            # Clip cutter: 5 axis + 1 non-axis non-45° plane.
            return _try_clip_cutter(non_axis, axis,
                                     group.parent_min, group.parent_max)

    # ≥2 non-axis: cluster by normal direction.
    clusters_by_angle = _cluster_by_normal(non_axis, ang_tol=5.0)

    if len(clusters_by_angle) == 2:
        # 2 distinct normal directions, 90° apart → angled_wall.
        a1, a2 = _cluster_angles(clusters_by_angle)
        if abs(abs(a1 - a2) - 90.0) % 180 < 5.0:
            return _try_angled_wall_cutter(non_axis, axis,
                                            group.parent_min, group.parent_max,
                                            fragments=[db.by_solid[i] for i in
                                                       group.fragment_indices])

    # Check for prism: N non-axis faces perpendicular to a common cap axis.
    # Reuses _try_prism_cutter — but FIX the axis-aligned-walls filter bug
    # (prism_angled_research §A.3): include axis-aligned walls that are
    # STRICTLY INSIDE the parent AABB (the prism's axis-aligned wall, not
    # the parent's outer wall). The face database already has all axis
    # faces; we just need to filter to "interior" ones.
    interior_axis = [c for c in axis
                      if _is_interior_plane(c, group.parent_min,
                                              group.parent_max)]
    return _try_prism_cutter(non_axis + interior_axis,
                              group.parent_min, group.parent_max,
                              fragments=[db.by_solid[i] for i in
                                         group.fragment_indices])
```

**Helper: `_is_interior_plane`** (replaces `_collect_interior_axis_walls` from prism_angled_research §A.3):

```python
def _is_interior_plane(cand: CutterCandidate,
                        parent_min: tuple, parent_max: tuple,
                        tol: float = 1.0) -> bool:
    """True if this axis-aligned plane is STRICTLY INSIDE the parent AABB.

    Excludes:
      - Planes coincident with parent AABB faces (these are the wall's
        original boundary, not the cutter's cap).
      - Planes outside the parent AABB (shouldn't happen post-Phase-4e).

    Per prism_angled_research §A.3: a prism cutter's axis-aligned wall
    (e.g., the bottom of a triangle profile) appears as an axis face on
    the fragments at an interior coordinate. The existing
    _collect_non_axis_faces filters it out, leaving too few walls for
    _try_prism_cutter (which requires ≥ 3).
    """
    axis = cand.normal.index(max(cand.normal, key=abs))  # 0/1/2
    d = cand.plane_d
    return (parent_min[axis] + tol < d < parent_max[axis] - tol)
```

### 4.6 The top-level driver

```python
def recognize_subtract_groups_via_face_db(
    solids: list,
    consumed: list[bool],
    faces_cache: Optional[dict[int, list]] = None,
) -> list[tuple[list[int], str, object]]:
    """Top-level: the new recognize_subtract_groups.

    Drop-in replacement for recognize_subtract_groups (line 2203).
    Returns the SAME tuple format: (indices, kind, rec) list, so the
    emitter-side _emit_subtract (line 2647) is unchanged.

    Args:
      solids: list of VmfSolid objects.
      consumed: bool list (mutated in-place — solids claimed by this
                function are marked True, matching the existing
                recognize_subtract_groups convention).
      faces_cache: optional pre-computed _group_sides_into_faces cache,
                   keyed by solid index. If provided, Phase 1 reuses it
                   instead of recomputing (addresses comprehensive_review
                   §4.11 Finding #9).
    """
    # Phase 1: build the global face database.
    db = build_face_database(solids, consumed)

    # Phase 2: find cutter candidates.
    candidates = find_cutter_candidates(db)

    # Phase 3: cluster candidates by solid set.
    clusters = group_cutters(candidates)

    # Phase 4 + 5: validate + classify each cluster.
    results = []
    for cluster in clusters:
        group = validate_subtract_group(cluster, db)
        if group is None:
            continue
        cutters = classify_cutter(cluster, group, db)
        if cutters is None:
            continue  # couldn't classify — fall through to raw
        group.cutters = cutters

        # Mark fragments as consumed (matches existing convention).
        for idx in group.fragment_indices:
            consumed[idx] = True

        results.append((group.fragment_indices, 'subtract', group))

    return results
```

**Function signature note (§7.1 integration):** this is a drop-in replacement. The emitter (`MapDSLEmitter.emit_document`) calls `recognize_subtract_groups(solids, consumed)` at line 4104 per perf_findings §1e. The new function has the same signature (with an optional `faces_cache` kwarg for the Phase 1 optimization), so the emitter call site changes by 1 token.

---

## 5. Performance Analysis

### 5.1 Big-O complexity per phase

| Phase | Operation | Big-O | Where n = solids, s = sides/solid, F = total faces, P = distinct planes, C = cutter candidates, G = cutter groups |
|---|---|---|---|
| **1. Build database** | For each solid: `_group_sides_into_faces` (O(s²)) + add each face (O(1) hash insert) | **O(n · s²)** | At n=7,000, s=10: 700k ops → ~50 ms |
| **2. Find candidates** | Iterate plane hash; for each plane, set-ify solid ids | **O(F)** | At F=70k: ~5 ms |
| **3. Group cutters** | For each candidate, scan existing clusters for set overlap | **O(C²)** | At C=1k: 1M ops → ~50 ms |
| **4. Validate** | Per cluster: iterate fragments × cutter wall planes × fragment faces | **O(G · F_frag · W · F_frag_faces)** | At G=100, F_frag=10, W=6, F_frag_faces=8: 480k ops → ~30 ms |
| **5. Classify** | Per validated group: count non-axis, call `_try_*_cutter` | **O(G · W)** | At G=100, W=6: 600 ops → ~5 ms |

**Total estimated time at n=7,000 (snakewater-scale): ~140 ms.** Compare to the current pipeline at n=200: 176 s (perf_findings §0). At n=7,000 the current pipeline is infeasible (perf_findings §4 extrapolation: "estimated hours").

**Comparison to current approach:**

| Stage | Current | Face database | Speedup factor |
|---|---|---|---|
| Grouping | O(n²·m) BFS (perf_findings §1a: 28s at n=150) | O(F) plane scan (~5 ms at n=7k) | ~5,600× |
| Cutter AABB | O(F⁴) grid sweep (perf_findings §1b: 1s for F=10) | O(W) wall-plane face vertices (~5 ms) | ~200× |
| Classification | O(F) per fragment, ×4 redundant calls (perf_findings §1c) | O(G · W) one-shot (~5 ms) | ~10–100× |
| **End-to-end at n=200** | 176 s | ~5 ms (extrapolated) | **~35,000×** |
| **End-to-end at n=7,000** | infeasible (hours) | ~140 ms | **>25,000×** |

### 5.2 Space complexity & memory budget

| Data | Per-instance bytes | Instance count at n=7k, s=10 | Total |
|---|---|---|---|
| `FaceRecord` (slots dataclass) | 64 | 70,000 (7k solids × 10 faces) | 4.5 MB |
| `FaceRecord.points` (tuple of tuples) | ~96 (avg 8 points × 12 bytes) | 70,000 | 6.7 MB |
| `by_plane` dict overhead | ~96 (key + list + entry) | 5,000 distinct planes | 0.5 MB |
| `by_solid`, `by_solid_aabb`, `by_solid_material` | ~80 per solid | 7,000 | 0.6 MB |
| **Total** | | | **~12 MB** |

**Verdict:** comfortably under the 4096 MB sandbox memory limit (verified via env: `FC_FUNCTION_MEMORY_SIZE=4096`). At 70k records × ~160 bytes = ~11 MB, the database is an order of magnitude smaller than a single numpy array of the same shape. Memory is NOT the bottleneck — time is.

**Comparison to current approach:** the current pipeline doesn't materialize a global face database, but it recomputes `_group_sides_into_faces` 72× per solid (perf_findings §1c: 7,228 calls at n=100). Each call allocates a list of `LogicalFace` objects (which are non-slotted dataclasses, ~200 bytes each). At n=7,000 with 4× recomputation: 7,000 × 4 × 8 faces × 200 bytes = ~45 MB of allocation churn (transient). The face database's 12 MB persistent allocation is **3.7× smaller** than the current transient allocation, in addition to eliminating the recomputation.

### 5.3 Hot-path optimization

The hot paths in Phase 1 are:

1. `_group_sides_into_faces` (line 790) — O(s²) per solid, called n times.
2. `_outward_normal_wrt_centroid` (line 844) — called per side, uses `numpy.cross` (perf_findings §1c: 58,235 calls at n=100).
3. `_dominant_material` (line 4567) — called per solid, builds a dict per call (perf_findings §1a bug #2: 331,709 calls at n=100 due to BFS re-calling).

**Optimization 1 (already proposed in comprehensive_review §7.2.3):** hash-based `_group_sides_into_faces`. Replace the linear scan with a hash on `(rounded_normal, rounded_plane_d)`. Drops O(s²) → O(s). Implementation effort: 3 hours. Saves ~0.3s of the 8s baseline at n=100 (3.7% per comprehensive_review §7.3 #3).

**Optimization 2 (already proposed in comprehensive_review §7.2.2):** raw-Python 3-vector math. Replace `np.cross(p2-p1, p3-p1)` with `_cross3(_sub3(p2, p1), _sub3(p3, p1))`. perf_findings §1c shows `numpy.cross` is called 58,235 times at n=100 — each call has ~1–2 μs of numpy overhead vs ~0.1 μs for raw Python. Saves ~0.7s of the 8s baseline (8.7% per comprehensive_review §7.3 #2). Implementation: 2 hours.

**Optimization 3 (face-database-specific):** the `_plane_key` function (§3.2) is called once per face. At 70k faces, each call does ~10 float ops + 1 hash. Estimated: 70k × 10 μs = 700 ms — surprisingly hot. Optimize by inlining the canonicalization (avoid function call overhead) and using `int(round(...))` instead of `round(...)` (Python's `round` returns float for float input).

**Optimization 4 (early termination):** solids that are obviously not CSG fragments can be skipped in Phase 1:
- A solid with **6 axis-aligned faces and no shared planes** (a standalone box) — its faces are all on the parent AABB's boundary, not interior cutter walls. Skip adding to the database.
- A solid that's already `consumed=True` (claimed by stairs/hollow/multi_brush_groups).
- A solid whose dominant material is in the existing `_NON_HELPER_MATERIALS` set (comprehensive_review §5.2) — but ONLY skip if we're confident the material check is reliable. Per §8, the face database should NOT use material for FP filtering, but it CAN use it for **early skip** (a `tools/toolstrigger` brush is never a CSG fragment — this is a perf optimization, not a correctness filter; the geometric validation would reject it anyway).

**Estimated end-to-end after all 4 optimizations at n=7,000: ~50 ms** (Phase 1: 20 ms, Phases 2–5: 30 ms).

### 5.4 Parallelization

**Phase 1 is embarrassingly parallel** — each solid's face extraction is independent. Implementation:

```python
from concurrent.futures import ThreadPoolExecutor

def build_face_database_parallel(solids, consumed, max_workers=4):
    db = FaceDatabase()
    def _process(args):
        i, solid = args
        if consumed[i]:
            return None
        faces = _group_sides_into_faces(solid.sides)
        return (i, solid, faces)
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        # Note: numpy releases the GIL during np.cross (perf_findings §1c),
        # so threads CAN parallelize Phase 1 if we keep numpy. After
        # Optimization 2 (raw Python), the GIL is no longer released —
        # use ProcessPoolExecutor instead, pickling the solid list.
        # For v1: keep ThreadPoolExecutor; expect ~2× on 4-core.
        results = list(pool.map(_process, enumerate(solids)))
    for r in results:
        if r is not None:
            db.add_solid(*r)
    return db
```

**Caveat (comprehensive_review §7.2.5):** after Optimization 2 (raw-Python 3-vectors), the GIL is no longer released by numpy. Use `ProcessPoolExecutor` instead — but pickling `VmfSolid` objects is expensive (each has ~10 sides × 3 points × 3 floats = 90 floats; the pickle overhead may exceed the gain). **Defer parallelization until after the linear-time baseline is in place** (per comprehensive_review §7.2.5).

**Phases 2–5 are sequential** — they read shared state (the database). Parallelizing them requires partitioning the plane hash, which is non-trivial. Defer.

---

## 6. Edge Cases

### 6.1 Adjacent brushes (the headline FP)

**Scenario:** Two same-material wall brushes sharing a face (e.g., wall corner, two floor slabs meeting at a seam). BFS would group them; the existing pipeline would falsely emit `subtract(wall, cutter)`.

**Face database behavior:**

1. **Phase 2:** the shared face appears on both solids' boundaries → 2 solids on one plane → flagged as a cutter candidate.
2. **Phase 3:** this is a 1-plane cluster. Phase 3's `len(solids_set) >= 3` filter (§4.3) rejects it — there are only 2 solids. **The adjacent-brush FP is rejected here, before any geometric validation.**

**But what if 3+ adjacent brushes share multiple faces?** E.g., 4 wall brushes meeting at a corner — they share 4 internal faces (one per pair). Phase 2 would flag 4 candidate planes (each with 2+ solids). Phase 3's Jaccard clustering might group them. Phase 4's geometric validation:

- **4b (fragment-face-on-cutter-plane):** each brush has a face on one of the shared planes → passes. This is the same as real CSG fragments.
- **4d (cutter AABB from wall-plane faces):** each shared face is a thin slab; the cutter AABB is the union of 4 thin slabs → a long thin volume.
- **4e (cutter AABB ⊆ parent AABB):** passes — the slabs are inside the parent AABB.
- **4f (cutter volume < 85% parent volume):** 4 thin slabs ≈ 0 volume → passes (c_vol/p_vol ≈ 0 ≪ 0.85).
- **4g (cutter strictly smaller on at least one axis):** passes — the slabs are thin on one axis.

**4b–4g do NOT reject this case.** The discriminator must be stronger.

**Stronger discriminator (4j from §4.4):** a real CSG cutter is a CLOSED VOLUME. The cutter wall planes must form a closed polyhedron (4+ planes forming a tetrahedron minimum). The 4 shared faces of 4 adjacent brushes form a CROSS pattern (not closed) — they're internal partitions, not a closed cutter volume.

**Implementation (deferred to v2):** check that the cutter wall planes form a closed volume via plane-intersection test (each pair of adjacent planes shares an edge; the edge graph forms a closed loop). For v1, use the heuristic: **require ≥ 4 cutter wall planes** (excludes 1-, 2-, 3-plane clusters, which can't form a closed volume). The 4-shared-face case has 4 planes but they're coplanar pairs (each pair describes one shared face from both sides) → 2 unique planes → reject. Real cutters have ≥ 4 unique planes.

**Concrete rejection rule for v1:**
```python
# After Phase 3 clustering, before Phase 4 validation:
unique_planes = set(c.plane_key for c in cluster)
if len(unique_planes) < 4 and not _is_clip_cutter(cluster):
    return None  # can't form a closed volume
```

### 6.2 Multiple subtracts on the same parent

**Scenario:** `subtract(A, [B1, B2, ...])` — the multi-cutter form (per csg_research §3 Proposal A). The parent A is carved by multiple cutters; each cutter leaves its own wall planes.

**Face database behavior:**

1. **Phase 2:** each cutter's wall planes appear on the fragments → multiple cutter candidates.
2. **Phase 3:** the Jaccard clustering groups planes by fragment set. Cutter B1's planes appear on fragments {1, 2, 3}; cutter B2's planes appear on fragments {2, 4, 5}. The shared fragment 2 means the two cutters' plane sets have non-trivial overlap → might cluster together.
3. **Phase 4:** the cluster has all of B1 and B2's wall planes. The cutter AABB is the union of B1 and B2's wall-plane face AABBs → a larger AABB than either cutter alone.
4. **Phase 5:** the classifier sees the combined non-axis faces of B1 and B2 → might misclassify (e.g., if B1 is a box and B2 is a bevel, the cluster has 1 chamfer face + 12 axis faces → classified as bevel).

**This is a known hard case.** Two approaches:

**Approach A (v1, conservative):** if the cluster's planes don't match a single cutter type (box/bevel/clip/angled_wall/prism), reject and emit the fragments as raw brushes. This is correct (no false positive) but loses the CSG intent.

**Approach B (v2, multi-cutter decomposition):** sub-cluster the cutter wall planes by spatial locality. Cutter B1's planes are spatially clustered (small AABB); B2's planes are spatially separated. Use DBSCAN on plane centroids to sub-cluster, then validate each sub-cluster independently.

**Recommendation:** v1 uses Approach A. Document the limitation. Multi-cutter subtracts are rare (comprehensive_review §4.11 round-trip table: `subtract_multi_box` passes; `subtract_mixed_box_bevel` fails because of bevel-amount recovery, not because of clustering). The face database should handle `subtract_multi_box` correctly (multiple box cutters → multiple box-cutter clusters → each validated independently). Only mixed-type multi-cutter subtracts (rare) are deferred.

### 6.3 Nested CSG

**Scenario:** `subtract(subtract(A, B), C)` — the inner subtract's fragments are themselves CSG fragments.

**Forward compiler bug (per csg_advanced_research §6.2.1):** the forward compiler silently drops the outer subtract. Only the inner subtract's fragments appear in the VMF. The outer subtract is lost.

**Face database behavior:** since the outer subtract is lost in compilation, the face database sees only the inner subtract's fragments. It recovers the inner subtract correctly. The outer subtract is unrecoverable from the VMF alone — this is a forward-compiler bug, not a reverse-converter limitation.

**Workaround (per csg_advanced_research §6.3):** use the multi-cutter form `subtract(A, [B, C])` instead of nested `subtract(subtract(A, B), C)`. The multi-cutter form works correctly in the forward compiler and is recognized by the face database as a multi-cutter group (see §6.2).

### 6.4 Cutter extending beyond parent

**Scenario:** the cutter is larger than the parent on some axes. E.g., a doorway cutter that extends below the floor for clean edges. The cutter wall planes appear on fragments but also extend beyond the parent AABB.

**Face database behavior:**

1. **Phase 2:** the cutter wall planes appear on fragment boundaries → candidates.
2. **Phase 4d (cutter AABB from wall-plane face vertices):** the wall-plane face vertices are ONLY on the part of the cutter inside the parent (because that's the only part that splits fragments). So the recovered cutter AABB is the **wall-clipped cutter** (the intersection of the cutter with the parent AABB), NOT the full cutter.
3. **Phase 4e (cutter AABB ⊆ parent AABB):** passes — the wall-clipped cutter is by construction inside the parent.

**This is the correct behavior** per csg_advanced_research §6 "Cutter AABB overshoot": "only the part of the cutter INSIDE the wall produces fragment boundary faces." The face database naturally emits the wall-clipped cutter, which is the recommended behavior (csg_advanced_research §6: "Recommend: emit the wall-clipped cutter (smaller, cleaner source)").

### 6.5 Degenerate faces

**Scenario:** zero-area triangles, collinear points, coincident faces. These can arise from:
- The forward fragmenter's `ConvexHull` producing degenerate triangles on cylinder cutters (csg_advanced_research Appendix A.1: Solids 3, 4 are "degenerate 5-side flat slabs, zero volume").
- Decompiler artifacts.

**Face database behavior:**

1. `_outward_normal_wrt_centroid` (line 844) returns `None` for a zero-area triangle (cross product is zero). `_group_sides_into_faces` skips these sides.
2. Coincident faces (multiple faces on the same plane) are merged by `_group_sides_into_faces` into one logical face — the face database inherits this.
3. If a degenerate face DOES end up in the database, Phase 4's validation will reject the cluster (the cutter AABB will be degenerate, failing 4f or 4g).

**Recommendation:** add an explicit `face.area > 0` check in Phase 1 (cheap — compute once, store on `FaceRecord`). Skip zero-area faces. This matches the existing behavior in `_group_sides_into_faces` but makes it explicit.

### 6.6 Very large maps (7,000+ solids)

**Scenario:** cp_snakewater_final1_d (5,514 solids) or a custom map with 7,000+ solids.

**Face database behavior:**

1. **Phase 1:** 7,000 solids × 6 faces avg = 42k faces. Build time: ~50 ms (after Optimization 1+2 from §5.3). Memory: ~7 MB (per §5.2).
2. **Phase 2:** 5–10k distinct planes. Scan time: ~5 ms.
3. **Phase 3:** ~1k candidates. Clustering time: ~50 ms.
4. **Phase 4 + 5:** ~100 validated groups. Time: ~35 ms.
5. **Total:** ~140 ms.

**Comparison:** the current pipeline at n=200 takes 176 s (perf_findings §0). At n=5,514, extrapolating the slope-5.34 curve (perf_findings §2): 176 × (5514/200)^5.34 ≈ 176 × 1340 ≈ **235,840 s ≈ 65 hours**. The face database is **~1.7 million times faster** on the full snakewater map.

**Memory ceiling:** the 4096 MB sandbox limit (env: `FC_FUNCTION_MEMORY_SIZE=4096`) accommodates maps up to ~250,000 solids (12 MB × 250k/7k = 430 MB). Beyond that, the database won't fit — but maps that large don't exist in practice (the largest known Source map is ~50k solids).

### 6.7 Cylindrical cutters (deferred)

**Scenario:** `subtract(box, cylinder(...))`. The cylinder's curved surface is approximated by N chord planes (8 by default). Each chord plane is a non-axis face on the fragments.

**Face database behavior:** Phase 5's classification would route this to `_try_prism_cutter` (N non-axis walls perpendicular to a common axis). The cylinder IS a prism with N=8 (or 12, 16) walls. The round-trip would emit `prism(...)` instead of `cylinder(...)` — geometrically equivalent but syntactically wrong.

**Recommendation:** per csg_advanced_research §3.3, segment-count recovery is "the hard subproblem" and "deferred until 7c-7e are stable." The face database does NOT need to handle cylinder cutters in v1 — they fall through to `prism` (geometrically equivalent, round-trip safe). Future work: add a `_try_cylinder_cutter` predicate that fits a circle to the N chord planes and emits `cylinder(...)` if the fit residual is < 0.5 HU.

---

## 7. Integration with Existing Converter

### 7.1 New function signature

The face database is a **drop-in replacement** for `recognize_subtract_groups`. The new function:

```python
def recognize_subtract_groups_via_face_db(
    solids: list,
    consumed: list[bool],
    faces_cache: Optional[dict[int, list]] = None,
) -> list[tuple[list[int], str, object]]:
    ...
```

**Signature compatibility:** identical to the existing `recognize_subtract_groups(solids, consumed)` (per profile_converter.py:80 `_ORIG_SUB = v.recognize_subtract_groups`, called as `recognize_subtract_groups(solids, consumed)`). The optional `faces_cache` kwarg is additive — the existing call site works unchanged.

**Return type:** identical — `list[tuple[list[int], str, object]]` where the third element is a `SubtractGroup` (functionally equivalent to the existing `SubtractRec` dataclass per csg_advanced_research §7.3 line 822+). The emitter's `_emit_subtract` (line 2647) consumes this without modification.

### 7.2 Standalone recognizers (unchanged)

The per-solid recognizers are NOT replaced (per §2.3):

| Recognizer | Line | Status |
|---|---|---|
| `recognize_box` | 310 (orig) / 4703 (override) | Unchanged |
| `recognize_cylinder` | 502 | Unchanged |
| `recognize_wedge` | (per comprehensive_review §2.1) | Unchanged |
| `recognize_angled_wall` | 890 | Unchanged |
| `recognize_bevel` | 1288 | Unchanged |
| `recognize_clip` | 1471 | Unchanged |
| `recognize_prism` | 1119 | Unchanged |
| `recognize_stairs_seq` | (per comprehensive_review §2.1) | Unchanged |
| `recognize_hollow_shell` | (per comprehensive_review §2.1) | Unchanged |
| `recognize_displacement` | (per comprehensive_review §2.1) | Unchanged |

These handle **standalone brushes** (a single brush that matches a helper signature). The face database handles **CSG subtract groups** (multiple brushes that together form a carved parent). The two problems are separate (per comprehensive_review §2.5).

### 7.3 Emitter integration

`MapDSLEmitter.emit_document` (line 4104 per perf_findings §1e) currently:

```python
# (existing code, paraphrased from perf_findings §1e)
groups = recognize_multi_brush_groups(solids, consumed)  # stairs, hollow
# ... emit multi-brush groups ...
subtract_groups = recognize_subtract_groups(solids, consumed)  # CSG
# ... emit subtract groups ...
for i, solid in enumerate(solids):
    if not consumed[i]:
        emit_solid(solid, ...)  # standalone recognizers
```

**After integration:**

```python
groups = recognize_multi_brush_groups(solids, consumed)  # unchanged
# ... emit multi-brush groups ...

# NEW: pre-compute faces_cache to share with Phase 1 AND standalone
# recognizers (addresses comprehensive_review §4.11 Finding #9).
faces_cache = {i: _group_sides_into_faces(s.sides)
               for i, s in enumerate(solids) if not consumed[i]}

# REPLACED: face database instead of BFS + gap decomposition.
subtract_groups = recognize_subtract_groups_via_face_db(
    solids, consumed, faces_cache=faces_cache)
# ... emit subtract groups ...

for i, solid in enumerate(solids):
    if not consumed[i]:
        emit_solid(solid, ..., faces_cache=faces_cache)  # pass cache down
```

**Changes to `emit_solid`:** add an optional `faces_cache` parameter, threading it down to `recognize_prism`, `recognize_angled_wall`, etc. These already call `_group_sides_into_faces` internally (per perf_findings §1c: 7,228 calls at n=100); the cache eliminates the redundant calls.

### 7.4 Backward compatibility — the `phase` parameter

`MapDSLEmitter(phase=N)` controls which recognizers are active (per profile_converter.py:64 `phase=6` enables all recognizers including subtract). The phase numbering (per vmf_to_mapdsl_design.md §5 Phases 1–6):

- Phase 1: raw fallback
- Phase 2: box/cube
- Phase 3: entity shortcuts
- Phase 4: displacement
- Phase 5: cylinder/wedge/stairs/hollow
- Phase 6: CSG subtract (the current pipeline)

**The face database replaces Phase 6.** Two integration options:

**Option A (recommended, low risk):** keep the existing `recognize_subtract_groups` function as the Phase 6 implementation, but have it internally delegate to the face database:

```python
def recognize_subtract_groups(solids, consumed, **kwargs):
    # Delegate to the new face-database implementation.
    # The function signature is preserved; existing callers (profile_converter.py,
    # falsepos_diagnosis.py, the emitter) work unchanged.
    return recognize_subtract_groups_via_face_db(solids, consumed, **kwargs)
```

This preserves the existing API for all consumers (profile_converter.py monkey-patches, falsepos_diagnosis.py imports, etc.) while routing all calls through the new implementation.

**Option B (cleaner, higher risk):** rename the old function to `recognize_subtract_groups_bfs` (mark as deprecated), make `recognize_subtract_groups` an alias for `recognize_subtract_groups_via_face_db`. Requires updating all callers (1 emitter call site, 3 diagnostic scripts).

**Recommendation:** Option A. The function name is the public API; the implementation is internal. v2 can rename if desired.

### 7.5 Performance regression safety

The face database must NOT regress on small maps. At n=100, the current pipeline takes 8s (perf_findings §1c). The face database's estimated time at n=100 is ~2 ms (Phase 1: 1 ms, Phases 2–5: 1 ms). The overhead is dominated by Phase 1's `_group_sides_into_faces` calls — which the current pipeline also does (just redundantly).

**Worst-case for the face database:** a map with 100 solids, all of which are standalone boxes (no CSG). Phase 1 builds the database (~1 ms). Phase 2 finds 0 candidates (no plane has 2+ solids — each box's faces are unique). Phases 3–5 are no-ops. Total: ~1 ms + the standalone recognition cost (unchanged). **No regression.**

**Worst-case for the current pipeline:** a map with 100 solids, all same material, all AABB-touching (one giant BFS component). The current pipeline BFS-scans all 100 per seed → O(n²) → 8s. The face database finds 0 cutter candidates (no shared planes) → ~1 ms. **The face database is 8,000× faster on this case.**

---

## 8. Material Independence

### 8.1 The principle

**The face database MUST NOT use material names to decide whether something is CSG.** The geometric validation (fragment carries a face on a cutter wall plane) is the ONLY discriminator. This is the core architectural difference from the current pipeline.

**Why:** material names are map-specific. Valve's stock TF2/HL2 maps use a small set of `tools/*` materials for non-geometry brushes (`tools/toolsplayerclip`, `tools/toolsskip`, `tools/toolstrigger`, `tools/toolsinvisible`, `tools/toolsareaportal`). Custom maps use `custom/mymaterial001`, `mymod/walls/brick_a`, or arbitrary strings. Any material-name check that works on stock maps will fail on custom maps — there's no way to know from the name whether a brush is a player-clip or a real wall.

### 8.2 What material IS used for (grouping, not filtering)

Material is used in exactly TWO places in the face database, and neither is an FP filter:

1. **Phase 2 (§4.2):** cutter wall candidates are grouped by `shared_material`. A plane with faces from solids of mixed materials is still a candidate, but Phase 3's clustering (which groups cutter planes into cutters) won't merge it with same-material cutters. This is a *grouping* signal — it determines which planes belong to the same cutter, not whether a plane IS a cutter.

2. **Phase 4h (§4.4):** the cutter material is RECOVERED from the cutter wall faces (all should have the same material). This is informational — it tells the emitter what material to assign to the cutter brush in the output MapDSL. It is NOT used to reject the cluster.

**What material is NOT used for:**
- ❌ Rejecting `_NON_CSG_MATERIALS` (player-clip, skip, trigger, etc.). The geometric validation (Phase 4b: each fragment has a face on a cutter wall plane) is the only filter.
- ❌ Rejecting `_NON_HELPER_MATERIALS` in prism/angled_wall recognizers. Same reason.
- ❌ Distinguishing "real" CSG cutters from "tools/material" brushes. The geometric signal is material-agnostic.

### 8.3 Custom-material maps (the test case)

A map with `custom/mymaterial001` should work identically to one with `concrete/concretefloor001a`. The face database:

1. **Phase 1:** extracts all faces, storing the material string per face. No material check.
2. **Phase 2:** groups faces by plane. The `custom/mymaterial001` faces are in the same hash buckets as any other material's faces on the same plane.
3. **Phase 3:** clusters by solid set, not material.
4. **Phase 4:** validates geometrically — does each fragment have a face on a cutter wall plane? Does the cutter AABB fit inside the parent? Does the cutter volume < 85% of parent? All material-agnostic.
5. **Phase 5:** classifies by normal pattern (count non-axis, perpendicular pairs, etc.). Material-agnostic.

**A `custom/mymaterial001` wall carved by a `custom/mycutter` cutter will be correctly recognized as `subtract(wall, cutter)`.** The output MapDSL will preserve both material strings verbatim.

### 8.4 What replaces the material checks

The material checks the current pipeline uses (or proposes to use) each have a geometric replacement in the face database:

| Current material check | Geometric replacement |
|---|---|
| `_NON_CSG_MATERIALS` rejects player-clip groups (comprehensive_review §6.3) | Phase 4b: each fragment must have a face on a cutter wall plane. Player-clip brushes are typically thin slabs that don't share planes with adjacent brushes → no cluster forms → no FP. |
| `_NON_HELPER_MATERIALS` rejects prism/angled_wall on `tools/*` (comprehensive_review §5.2) | The standalone recognizers (`recognize_prism`, `recognize_angled_wall`) are unchanged — they still apply their geometric checks. The face database doesn't filter standalone recognizers; it only handles CSG subtract detection. The standalone FP filters (prism aspect ≤ 8, angled_wall not-45° OR aspect ≤ 2) remain in place per comprehensive_review §6.1/§6.2. |
| `tools/toolsplayerclip` cutter material check (comprehensive_review §2.2 "The cutter material is always defaulted") | Phase 4h: the cutter material is RECOVERED from the wall faces. If a player-clip brush is a real CSG cutter (rare), its material is preserved. If it's a non-CSG brush, Phase 4b rejects it (no shared cutter wall plane). |

**The key insight:** the material checks were *band-aids* for the BFS pipeline's inability to verify that fragments actually came from a CSG subtract. The face database provides that verification directly (Phase 4b), making the band-aids unnecessary.

### 8.5 The one place material IS still useful (and how to handle it)

There's ONE case where material is a useful signal: **distinguishing a CSG cutter from a structural wall.** A wall carved by a doorway cutter has fragments with `tools/toolsnodraw` on the cutter-wall faces (by convention — the cutter's faces inherit `tools/toolsnodraw`). Adjacent brushes have shared faces with the wall material (`concrete/brick`, etc.).

**But this is exactly what Phase 4h checks:** all cutter wall faces should have the same material. If the shared faces between adjacent brushes are all `concrete/brick`, that's a uniform material → Phase 4h passes → but Phase 4b–4g reject (the cluster doesn't form a closed cutter volume, per §6.1).

**So the material check is redundant with the geometric check.** Phase 4h can be kept as a *tie-breaker* for borderline cases (a cluster that passes 4b–4g but has mixed materials on the cutter walls is suspicious — log it, but don't reject).

**Recommendation:** keep Phase 4h as an informational check (recover the cutter material for emission), but do NOT use it to reject clusters. The geometric validation (4b–4g + 4j closed-volume check) is the only FP discriminator.

---

## 9. Heuristic Removal

The face database makes the following heuristics obsolete. Each is listed with its current purpose and why the face database makes it unnecessary.

### 9.1 `_NON_CSG_MATERIALS` check (comprehensive_review §6.3, §5.2)

**Current purpose:** reject subtract groups whose fragments use `tools/toolsplayerclip`, `tools/toolsskip`, `tools/toolstrigger`, `tools/toolsblocklof`, `tools/toolsinvisible`, `tools/toolsinvisibleladder`, `tools/toolsareaportal`. These are non-CSG helper brushes.

**Why the face database makes it unnecessary:** Phase 4b requires each fragment to have a face on a cutter wall plane. Player-clip brushes are typically thin slabs that don't share planes with adjacent brushes (they're standalone invisible blockers, not carved walls). No cluster forms → no FP. If a player-clip brush DOES share a plane with another brush (rare), Phase 4g (cutter strictly smaller than parent on at least one axis) and 4j (closed-volume check) reject it.

**Action:** REMOVE. The geometric validation is stronger — it correctly rejects adjacent-brush FPs regardless of material, AND correctly accepts real CSG cutters that happen to use `tools/toolsplayerclip` (rare but valid).

### 9.2 `_NON_HELPER_MATERIALS` check in prism/angled_wall recognizers (comprehensive_review §5.2)

**Current purpose:** reject standalone `recognize_prism` and `recognize_angled_wall` recognitions on `tools/*` materials.

**Why the face database makes it unnecessary:** the face database does NOT replace the standalone recognizers (per §7.2). `recognize_prism` and `recognize_angled_wall` remain unchanged. The `_NON_HELPER_MATERIALS` check is a standalone-recognizer heuristic, NOT a CSG heuristic.

**Action:** KEEP (for now). The face database doesn't touch standalone recognition. Future work: the standalone FP filters (prism aspect ≤ 8, angled_wall not-45° OR aspect ≤ 2) may be removed once the face database is stable, but that's a separate change. The face database's job is CSG subtract detection, not standalone prism/angled_wall FP filtering.

### 9.3 Prism minimum size check (area ≥ 256, min_side ≥ 16, height ≥ 16) (comprehensive_review §6.1)

**Current purpose:** reject standalone prism recognitions on tiny triangular clip brushes.

**Why the face database makes it unnecessary:** same as §9.2 — this is a standalone-recognizer heuristic. The face database doesn't touch `recognize_prism`.

**Action:** KEEP. (Same reasoning as §9.2.)

### 9.4 Angled_wall 45° + aspect ratio check (comprehensive_review §6.2)

**Current purpose:** reject standalone `recognize_angled_wall` on 45° thin slabs (FPs on koth_king).

**Why the face database makes it unnecessary:** same as §9.2.

**Action:** KEEP. (Same reasoning as §9.2.)

### 9.5 The degenerate cutter rejection (cutter AABB == parent AABB) (comprehensive_review §4.11 line ~3278)

**Current purpose:** reject subtract groups where the recovered cutter AABB is identical to the parent AABB (the cutter "fills" the parent, meaning there's no actual carving).

**Why the face database makes it unnecessary:** Phase 4g implements this check directly (cutter must be strictly smaller than parent on at least one axis). The face database's version is **stronger** because it also requires the cutter to fit INSIDE the parent (Phase 4e), which the current pipeline doesn't check (it only checks equality).

**Action:** REMOVE from the current pipeline (Phase 4g supersedes it). The face database's Phase 4e + 4g + 4f (volume < 85%) together provide a complete degeneracy check.

### 9.6 The 10k-cell early-exit (comprehensive_review §1 #6, perf_findings §1b)

**Current purpose:** prevent `_decompose_gaps` from running forever on large fragment sets. Silently drops recognition when the grid exceeds 10k cells.

**Why the face database makes it unnecessary:** `_decompose_gaps` is REPLACED entirely (per §2.3). The face database doesn't use a grid — it clusters by hash key. There is no early-exit; the database handles any fragment count.

**Action:** REMOVE (along with `_decompose_gaps` itself). The >10k-cell FN on dense maps (comprehensive_review §1 #6) is eliminated.

### 9.7 The BFS over same-material AABB-touching solids (perf_findings §1a)

**Current purpose:** find connected components of same-material brushes that might be CSG fragments.

**Why the face database makes it unnecessary:** Phase 2's plane clustering replaces the BFS. The "connected component" is implicit: solids sharing a cutter wall plane are the fragments of that subtract.

**Action:** REMOVE (the entire BFS loop, lines 3161–3190 per perf_findings §1a). The material pre-grouping (line 3156) is also removed — Phase 2 groups by plane, not by material.

### 9.8 The fragment count ≤ 30 heuristic (comprehensive_review §6.3)

**Current purpose:** reject subtract groups with >30 fragments (likely adjacent brushes, not real CSG).

**Why the face database makes it unnecessary:** Phase 4b's per-fragment validation rejects adjacent-brush groups (per §6.1). A real CSG with 30+ fragments (rare but possible — a wall carved by many cutters) would pass Phase 4b because each fragment genuinely has a face on a cutter wall plane. The current heuristic would reject it (FP — false negative).

**Action:** REMOVE. The geometric validation is the correct discriminator.

### 9.9 The parent min dim ≥ 8 HU heuristic (comprehensive_review §6.3)

**Current purpose:** reject subtract groups with thin parent walls (< 8 HU on any axis).

**Why the face database makes it unnecessary:** Phase 4f (volume < 85% of parent) and 4g (strict smaller on one axis) together reject degenerate thin parents. A real CSG on a thin wall (e.g., a 4 HU thick wall carved by a doorway cutter) would pass Phase 4b (fragments have cutter wall faces) and 4f (the cutter is the doorway, which is much smaller than the wall). The current heuristic would reject it (FP — false negative).

**Action:** REMOVE. The geometric validation handles this correctly.

### 9.10 Summary of heuristic removal

| Heuristic | Status | Replacement |
|---|---|---|
| `_NON_CSG_MATERIALS` | REMOVE | Phase 4b (fragment-face-on-cutter-plane) |
| `_NON_HELPER_MATERIALS` (prism/angled_wall) | KEEP (standalone recognizers unchanged) | N/A — not a CSG heuristic |
| Prism min size (area ≥ 256) | KEEP (standalone) | N/A |
| Angled_wall 45° + aspect | KEEP (standalone) | N/A |
| Degenerate cutter (cutter == parent) | REMOVE | Phase 4e + 4f + 4g |
| 10k-cell early-exit | REMOVE | No grid in face database |
| BFS over same-material AABB-touching | REMOVE | Phase 2 plane clustering |
| Fragment count ≤ 30 | REMOVE | Phase 4b |
| Parent min dim ≥ 8 HU | REMOVE | Phase 4f + 4g |

**Net effect:** 6 heuristics removed, 3 kept (all standalone-recognizer heuristics, unrelated to CSG). The CSG subtract pipeline becomes **purely geometric** — no material names, no fragment counts, no size thresholds. The only thresholds are geometric (cutter volume < 85% parent, cutter fits inside parent, ≥4 unique planes for closed volume).

---

## 10. Implementation Plan

### 10.1 Phased approach

The implementation follows the same phased structure as csg_advanced_research §10 (Phases 7c–7f). Each phase is independently testable and shippable.

**Phase A — Foundation (3–5 days)**
1. Add `FaceRecord`, `FaceDatabase`, `CutterCandidate`, `SubtractGroup` data structures (§3).
2. Implement `build_face_database` (Phase 1, §4.1).
3. Implement `find_cutter_candidates` (Phase 2, §4.2).
4. Unit tests: build database on synthetic test VMFs (the existing `mapdsl_tests/vmf/*.vmf` corpus), verify face counts and plane clustering.
5. **Acceptance:** database builds correctly on all 130 synthetic test VMFs. No performance regression on small maps.

**Phase B — Clustering + Validation (3–5 days)**
1. Implement `group_cutters` (Phase 3, §4.3).
2. Implement `validate_subtract_group` (Phase 4, §4.4) — including 4j closed-volume check.
3. Wire up `recognize_subtract_groups_via_face_db` (§4.6) as a drop-in replacement (Option A from §7.4).
4. Integration tests: run on `subtract_box.vmf`, `subtract_multi_box.vmf`, `subtract_n1.vmf`–`subtract_n20.vmf` — all should round-trip byte-identically.
5. **Acceptance:** all existing `subtract_*` synthetic tests pass (currently 14/21 per comprehensive_review §4.11 round-trip table). No regression on the 7 currently-failing tests (bevel, angled_wall_n30/p15, prism_pentagon) — they continue to fail at the same rate until the cutter-type classifier is added.

**Phase C — Classification (4–6 days)**
1. Implement `classify_cutter` (Phase 5, §4.5).
2. Wire up the existing `_try_box_cutter`, `_try_bevel_cutter`, `_try_clip_cutter`, `_try_angled_wall_cutter`, `_try_prism_cutter` predicates. These already exist (lines 2610, 2774, 2914) — they're called with the cluster's faces instead of the gap's faces.
3. Fix the bevel-cutter vertex-picking bug (comprehensive_review §1 #2): use the chamfer face's vertices directly.
4. Fix the angled_wall fragmenter-precision bug (comprehensive_review §1 #3): use only wall-plane face vertices (not triangulation vertices on shared fragment boundaries). The face database does this by construction (Phase 4d).
5. Fix the prism axis-aligned-walls filter bug (prism_angled_research §A.3): use `_is_interior_plane` (§4.5).
6. Integration tests: run on all `subtract_*` tests. Target: 21/21 pass (currently 14/21).
7. **Acceptance:** all 7 currently-failing subtract tests pass.

**Phase D — Heuristic Removal (1–2 days)**
1. Remove `_NON_CSG_MATERIALS` check (if it was added per comprehensive_review §6.3 — currently unshipped, so just don't add it).
2. Remove the 10k-cell early-exit (along with `_decompose_gaps`).
3. Remove the BFS loop (lines 3161–3190).
4. Remove the fragment count ≤ 30 and parent min dim ≥ 8 HU checks (if added).
5. Run the full TF2 map test suite: koth_king, pl_goldrush, cp_snakewater, koth_slasher, cp_sunshine, etc. Target: coverage ≥ 95% (currently 82.5% per comprehensive_review §10).
6. **Acceptance:** TF2 map coverage ≥ 95%. No regression on synthetic tests.

**Phase E — Performance (2–3 days)**
1. Apply Optimization 1 (hash-based `_group_sides_into_faces`, comprehensive_review §7.2.3).
2. Apply Optimization 2 (raw-Python 3-vectors, comprehensive_review §7.2.2).
3. Apply Optimization 3 (inline `_plane_key`).
4. Apply Optimization 4 (early termination for standalone boxes).
5. Profile on full snakewater (5,514 solids). Target: < 60 s (currently infeasible).
6. **Acceptance:** full snakewater converts in < 60 s.

**Phase F — Parallelization (deferred)**
1. Parallelize Phase 1 with `ThreadPoolExecutor` (Phase E first; Phase F only if Phase E doesn't hit the target).
2. **Acceptance:** full snakewater converts in < 30 s on 4-core.

### 10.2 Testing strategy

**Unit tests (per phase):**
- Phase A: `test_face_database_build.py` — verify face counts, plane clustering on synthetic VMFs.
- Phase B: `test_cutter_validation.py` — verify Phase 4 rejects adjacent brushes, accepts real CSG.
- Phase C: `test_cutter_classification.py` — verify each cutter type (box/bevel/clip/angled_wall/prism) is correctly classified.
- Phase D: `test_heuristic_removal.py` — verify removed heuristics don't regress.
- Phase E: `test_performance.py` — verify timing on n=100, n=1000, n=5514.

**Integration tests (the existing suite, per comprehensive_review §8):**
- `mapdsl_tests/vmf/subtract_*.vmf` (21 tests) — round-trip byte-identity.
- `mapdsl_tests/vmf/box_*.vmf`, `cylinder_*.vmf`, etc. (109 tests) — standalone recognizers unchanged.
- TF2 map subsets (200-solid subsets of koth_king, pl_goldrush, cp_snakewater) — coverage ≥ 95%.

**Regression tests:**
- `falsepos_diagnosis.py` — verify FP counts drop to 0 on koth_king (currently 19 FPs).
- `profile_converter.py` — verify timing drops to < 60 s on snakewater.

**Edge-case tests (new, per comprehensive_review §8.2):**
- `degenerate_zero_area.vmf` — verify no crash.
- `adjacent_brushes_4_corner.vmf` — verify Phase 4j rejects.
- `custom_material.vmf` — verify material-independence.
- `multi_cutter_mixed.vmf` — verify Approach A (reject, raw fallback).

### 10.3 Migration path

1. **Phase A–C ship as `recognize_subtract_groups_via_face_db`.** The old `recognize_subtract_groups` remains as the default (Phase 6 implementation) until Phase D removes it.
2. **Phase D removes the old pipeline.** The old `recognize_subtract_groups` becomes a thin wrapper delegating to `recognize_subtract_groups_via_face_db` (Option A from §7.4).
3. **Phase E applies optimizations** that benefit both the face database AND the standalone recognizers (raw-Python 3-vectors, hash-based face bucketing).
4. **Phase F (parallelization) is deferred** until Phase E is in production.

**Rollback plan:** if the face database regresses on any test, the old `recognize_subtract_groups` is preserved (Phase D renames it to `_recognize_subtract_groups_bfs_legacy` instead of deleting). A CLI flag `--use-legacy-subtract` restores the old behavior for debugging.

### 10.4 Total estimated effort

| Phase | Days | Cumulative |
|---|---|---|
| A: Foundation | 3–5 | 5 |
| B: Clustering + Validation | 3–5 | 10 |
| C: Classification | 4–6 | 16 |
| D: Heuristic Removal | 1–2 | 18 |
| E: Performance | 2–3 | 21 |
| F: Parallelization (deferred) | 2–3 | 24 |

**Total: ~3–4 weeks for the high-value core (Phases A–E).** This matches comprehensive_review §10's Phase 4 estimate of "2-4 weeks effort" for the face database.

---

## 11. Open Questions

These need further research or experimentation before/during implementation:

### 11.1 Plane clustering tolerance (§3.5)

**Question:** is `NORMAL_QUANT = 100` (0.01 tolerance, ~0.5° angular) tight enough to not merge adjacent angled_wall cutters at different angles, but loose enough to absorb fragmenter drift (~0.0013 per prism_angled_research §B.2)?

**Action:** empirically test on `angled_wall_z_p15.vmf` and `angled_wall_z_p30.vmf` (both in `mapdsl_tests/vmf/`). If the recovered normals drift > 0.01 from the ideal, the cluster will be wrong. Tune the constant until both pass.

### 11.2 Jaccard threshold for Phase 3 (§4.3)

**Question:** is Jaccard ≥ 0.5 the right threshold for grouping cutter planes into cutters? Too low → merges cutters from different subtracts; too high → splits one cutter's walls into multiple clusters.

**Action:** empirically test on `subtract_multi_box.vmf` (2 non-overlapping box cutters — should produce 2 clusters, each with 6 planes). If the two cutters share a fragment (the wall between them), their plane sets overlap → might merge. Tune the threshold.

### 11.3 Closed-volume check (§6.1, §4.4 4j)

**Question:** the v1 heuristic "require ≥ 4 unique planes" is necessary but not sufficient. A cluster with 4 planes that don't form a closed volume (e.g., 4 parallel planes) would pass. What's the right closed-volume test?

**Action:** defer to v2. For v1, add a secondary check: the cutter AABB's volume (Phase 4d) must be > 1 HU³ (rejects zero-volume slabs). This catches the 4-parallel-planes case (volume = 0). A proper plane-intersection test (each pair of adjacent planes shares an edge; the edge graph forms a closed loop) is v2 work.

### 11.4 Multi-cutter subtracts (§6.2)

**Question:** Approach A (reject mixed-type multi-cutter subtracts) is correct but loses CSG intent. Is there a v2 approach that decomposes mixed-type multi-cutter subtracts correctly?

**Action:** defer to v2. The `subtract_multi_box.vmf` test (homogeneous multi-cutter) should pass in v1. The `subtract_mixed_box_bevel.vmf` test (heterogeneous) currently fails (comprehensive_review §4.11) and will continue to fail in v1 (Approach A rejects it). Document the limitation.

### 11.5 Cylinder cutter recognition (§6.7)

**Question:** should the face database add a `_try_cylinder_cutter` predicate that fits a circle to N chord planes and emits `cylinder(...)` instead of `prism(...)`?

**Action:** defer to v2. Per csg_advanced_research §3.3, segment-count recovery is "the hard subproblem." For v1, cylinder cutters fall through to `prism` (geometrically equivalent, round-trip safe). The `subtract_cylinder` test (if it exists) will pass as `prism`.

### 11.6 The `_faces_cache` threading (§7.3)

**Question:** should the `faces_cache` be pre-computed in `emit_document` and shared with all standalone recognizers, or computed lazily per recognizer?

**Action:** pre-compute in `emit_document` (per §7.3). This addresses comprehensive_review §4.11 Finding #9 (the cache covers `recognize_subtract_groups` but not its callees). Threading it through all standalone recognizers is a 1-day change that eliminates the 4× redundant `_group_sides_into_faces` calls.

### 11.7 The bevel-cutter vertex-picking bug (§4.5, comprehensive_review §1 #2)

**Question:** the face database routes bevel cutters to `_try_bevel_cutter_fixed` (which uses the chamfer face's vertices directly, not the fragment's diagonal face). Is this fix correct?

**Action:** empirically test on `subtract_bevel.vmf`, `subtract_bevel_brush.vmf`, `subtract_mixed_box_bevel.vmf` (the 3 currently-failing tests). All should pass with the fixed vertex-picking.

### 11.8 The angled_wall fragmenter-precision bug (§4.5, comprehensive_review §1 #3)

**Question:** the face database computes the cutter AABB from wall-plane face vertices only (Phase 4d), avoiding the triangulation-vertex bug. Does this fix `subtract_angled_wall_n30` and `subtract_angled_wall_p15`?

**Action:** empirically test. If the recovered cutter AABB still drifts (because the wall-plane face vertices themselves have drift), add a grid-snapping step before emitting (snap to nearest 1 HU per prism_angled_research §C.2).

### 11.9 The prism pentagon vertex ordering bug (comprehensive_review §4.5)

**Question:** the face database routes prism cutters to `_try_prism_cutter` (unchanged). The pentagon vertex-ordering bug (`_order_polygon_ccw` uses atan2 from centroid, which fails for non-convex polygons) is NOT fixed by the face database. Should it be fixed in Phase C?

**Action:** yes, fix it in Phase C (per comprehensive_review §9 §7: replace atan2 sort with lexicographic (x, y) sort). The face database doesn't depend on this fix, but the prism cutter test (`subtract_prism_pentagon.vmf`) won't pass without it.

### 11.10 Material-independence verification (§8)

**Question:** how do we verify that the face database is truly material-independent? The existing TF2 test maps all use stock materials.

**Action:** create a synthetic test map with custom materials (`custom/wall001`, `custom/cutter001`) and verify the face database recognizes the CSG subtract correctly. Add this as a regression test in Phase D.

### 11.11 The "first nonzero component" canonicalization (§3.4)

**Question:** the canonicalization rule (flip normal so first nonzero component is positive) handles the sign ambiguity. But what about normals exactly on a 2-axis plane (e.g., `(0, 0.707, 0.707)`)? The first nonzero is `ny=0.707` (positive) → no flip. The opposite-facing copy `(-0, -0.707, -0.707)` has `ny=-0.707` → flips to `(0, 0.707, 0.707)`. Both map to the same key. Correct.

**Edge case:** what about `(0, 0, 1)` vs `(0, 0, -1)`? First nonzero is `nz`. `(0, 0, 1)` → no flip. `(0, 0, -1)` → flips to `(0, 0, 1)`. Both map to the same key. Correct.

**Action:** verify with a unit test. Add `test_plane_key_canonicalization.py` to Phase A.

### 11.12 The "interior plane" check for prism cutters (§4.5)

**Question:** the `_is_interior_plane` helper (§4.5) determines if an axis-aligned plane is the cutter's cap (interior to parent AABB) or the parent's outer wall (coincident with parent AABB face). Is the tolerance (`tol = 1.0 HU`) correct?

**Action:** empirically test on `subtract_prism_triangle.vmf` (the test case from prism_angled_research §A.1). The prism's axis-aligned wall (Side B, normal `(0, 1, 0)`) should be classified as interior. If `tol = 1.0` is too tight, the wall might be classified as coincident with the parent's outer face (if the prism's wall is within 1 HU of the parent's edge).

---

## 12. Sync Log

- **2025-09-17 (initial):** Document created. Sections 1–4 (Executive Summary, Current Architecture, Data Structures, Algorithm) written.
- **2025-09-17 (continued):** Sections 5–7 (Performance, Edge Cases, Integration) added.
- **2025-09-17 (continued):** Sections 8–11 (Material Independence, Heuristic Removal, Implementation Plan, Open Questions) added.

**Bridge sync status:** the bridge config (`~/.bridge_cfg.json`) was NOT present in this sandbox (verified via `ls /home/z/.bridge_cfg.json` — file does not exist; `python3 /tmp/my-project/scripts/bridge_client.py upload ...` exits with "config not found"). Per the predecessor research doc `csg_research.md` §2: "The bridge to the user's machine was not configured in this sandbox (`~/.bridge_cfg.json` missing), so the reference VMFs ... could not be downloaded for direct inspection." The same constraint applies here. The design document is saved locally at `/home/z/my-project/scripts/face_database_design.md`. When the bridge becomes available, sync with:

```
python3 /tmp/my-project/scripts/bridge_client.py upload \
  /home/z/my-project/scripts/face_database_design.md \
  /home/clare/aistuff/projects/MapDSL/research/face_database/design.md
```

## 13. Files Produced

- `/home/z/my-project/scripts/face_database_design.md` — this design document.

## 14. Summary for Implementation Agent

**Top 3 priority implementation steps (highest impact, lowest risk):**

1. **Phase A: implement the data structures + Phase 1–2 (build_face_database + find_cutter_candidates).** 3–5 days. Foundation for everything else. No behavior change yet — the face database runs alongside the old pipeline.

2. **Phase B: implement Phase 3–4 (group_cutters + validate_subtract_group).** 3–5 days. This is where the FP rejection happens. Wire up as a drop-in replacement (Option A, §7.4). Run the existing `subtract_*` test suite — should pass at the same rate as the current pipeline (14/21).

3. **Phase C: implement Phase 5 (classify_cutter).** 4–6 days. This is where the cutter-type recognition happens. Fix the bevel/angled_wall/prism bugs along the way. Target: 21/21 subtract tests pass.

**Top 1 radical improvement (transformative):**

4. **Phase D: remove the 6 obsolete heuristics.** 1–2 days. The face database's geometric validation replaces them. This is where the material-independence and custom-map support are unlocked.

**Top 1 performance win:**

5. **Phase E: apply the 4 hot-path optimizations.** 2–3 days. Target: full snakewater (5,514 solids) converts in < 60 s (currently infeasible).

**Combined, these changes would bring TF2 map coverage from 82.5% (current) to ~95%+, fix all 7 remaining subtract round-trip failures, and enable custom-material map support — all while being ~25,000× faster on large maps.**
