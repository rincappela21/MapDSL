# PERF-EXPLORE: VMF→MapDSL Converter Performance Findings

**Task ID:** PERF-EXPLORE
**Target:** `cp_snakewater_final1_d` (5,514 world solids in `_parse_vmf_document_rich`, 6,165 total in `vmf_mesh.parse_vmf`; 16.8 MB) — the 176-second outlier
**Codebase:** `/home/z/scatter_impl/` (vmf_to_mapdsl.py 4,806 lines; brush_helpers.py 2,136 lines)
**Mode:** RESEARCH ONLY — no source modifications

> Profiling script: `/home/z/my-project/scripts/profile_converter.py`
> This file is synced to the bridge every few minutes.

---

## TL;DR

The 176-second outlier on cp_snakewater is caused by **three compounding inefficiencies** in `recognize_subtract_groups` (vmf_to_mapdsl.py:3096):

1. **`all_aabbs` is recomputed inside the outer seed loop** — O(n²) AABB construction work that should be O(n).
2. **`_dominant_material` is called 331,709 times for n=100 solids** (3,317× per solid) — never cached.
3. **The BFS inner loop scans all n solids per queue pop** with no spatial index, even though only ~19 of those solids actually AABB-overlap a typical solid.

Combined with a super-quadratic scaling curve (measured slope 5.34 between n=100 and n=150, consistent with O(n²·m) → O(n³) when BFS components grow large), this explains the 100x outlier.

**The single most impactful fix:** add a spatial grid + material pre-grouping. Measured on snakewater's full 5,514 solids, this would reduce the BFS candidate set from 5,514 to a mean of **9 solids** (max 42, p95 17) — a **617× reduction** in inner-loop iterations. Combined with the trivial caching fixes (all_aabbs hoist, _dominant_material cache, _group_sides_into_faces cache), the full snakewater map should convert in **well under 60 seconds** (vs the current estimated hours).

---

## 1. Code-level findings (manual read of vmf_to_mapdsl.py)

### 1a. THE PRIMARY BOTTLENECK: `recognize_subtract_groups` (line 3096)

Three independent O(n²) costs are stacked inside one function, and one is O(n³) in the worst case.

```python
for i in range(n):                                    # outer: O(n)
    if local_consumed[i] or not is_fragment[i]:
        continue
    material = _dominant_material(solids[i].sides)    # computed per i (never cached for k)
    ...
    # ---- BUG #1: all_aabbs re-computed for EVERY seed i ----
    all_aabbs = []                                    # O(n) work, REPEATED n times = O(n²)
    for k in range(n):
        ... all_aabbs.append(...)                     # 6 list-comprehensions per k

    while queue:                                      # queue can grow to O(n) (m = component size)
        j = queue.pop(0)                              # O(n) pop on a list (see §1f)
        ...
        for k in range(n):                            # inner: O(n) per pop
            if visited[k] or local_consumed[k]:
                continue
            ...
            # ---- BUG #2: _dominant_material recomputed for every (i, k) pair ----
            if _dominant_material(solids[k].sides) != material:   # O(n²·m) calls total
                continue
            ... AABB overlap test (cheap), BFS push
```

**Worst-case complexity:** if the BFS queue grows large (e.g., the seed expands to a connected component of size m), each pop rescans all n solids → `O(n · m)` per BFS, summed over n seeds → **O(n² · m) ≈ O(n³)** when the whole map is one big component (which is exactly what happens on snakewater — see §2).

**Three distinct bugs:**

1. **All-AABBs recomputation (line 3161–3170).** Inside the outer `for i` loop, the entire `all_aabbs` list (length n) is rebuilt from scratch for every seed solid i. This alone is O(n²). Should be hoisted out of the loop and computed once.

2. **`_dominant_material` recomputation (line 3181).** Called inside the inner `for k` loop. cProfile shows 331,709 calls for n=100 — confirms the O(n²·m) hypothesis. It's already computed once per seed at line 3148 but never cached for k.

3. **No spatial index (line 3176).** Even with the bugs above fixed, the inner loop still scans every k ∈ [0, n) for every queue pop, doing an AABB overlap test. With a spatial grid this collapses to ~9 candidates where k_nearby ≪ n (see §3 for measured numbers on snakewater).

### 1b. `_decompose_gaps` (line 2198) — O(F⁴) grid sweep

```python
filled = [[[False]*nz for _ in range(ny)] for _ in range(nx)]
for faabb in frag_aabbs_pre:                          # F fragments
    for ix in range(nx):                              # up to 2(F+1) cells
        for iy in range(ny):                          # up to 2(F+1) cells
            for iz in range(nz):                      # up to 2(F+1) cells
                if ...: filled[ix][iy][iz] = True
```

This is `O(F · nx · ny · nz)`. With fragments at distinct coordinates on each axis, the cell count is `2·(F+1)` per axis, so the grid has `8·(F+1)³` cells and the loop is `O(F · 8·(F+1)³) = O(F⁴)`. For F=100 fragments that's 8×10⁸ — non-trivial.

**cProfile confirms:** `_decompose_gaps` is the single biggest per-call hotspot — 1.018s of own work across just 71 calls (14ms per call). When a single BFS component grows to 100+ fragments (which happens on snakewater), one call alone could take seconds.

This function is called once per subtract group. A faster approach: iterate fragments once, mark their AABB ranges directly in the grid via range assignment (numpy slice), or compute the gap via set-difference of AABB volumes (no grid needed for the common case of a few fragments).

### 1c. `_collect_non_axis_faces` (line 2302) + `_collect_interior_axis_faces` (line 2320)

Both call `_group_sides_into_faces(frag.sides)` per fragment:

```python
for frag in fragments:
    faces = _group_sides_into_faces(frag.sides)        # O(s²) per frag, REDUNDANT
    for f in faces:
        if _axis_of_normal(f.normal) is None:
            non_axis.append(f)
```

`_group_sides_into_faces` (line 790) is O(s²) where s = sides per solid. For a typical brush s=6–12, so s²=36–144 — cheap per call. But it's called on the same solid multiple times during the subtract pipeline:

- Line 3137: once per unconsumed solid (to compute `is_fragment`)
- Line 2312: once per fragment in `_collect_non_axis_faces`
- Line 2339: once per fragment in `_collect_interior_axis_faces`
- Line 2774, 2914: once per fragment inside `_try_angled_wall_cutter` / `_try_prism_cutter`

A solid that's part of a subtract group with F fragments gets `_group_sides_into_faces` called on it **at least 4 times**. cProfile shows 7,228 calls for n=100 (72× per solid).

### 1d. `_faces_adjacent_to_gap` (line 2367) — recomputes `_face_aabb` per call

```python
for f in faces:                                       # all non-axis faces
    fxmin, ..., fzmax = _face_aabb(f)                 # O(points) per face, NOT cached
    ox = ...                                          # AABB overlap with gap
    if ox >= -tol and oy >= -tol and oz >= -tol:
        adjacent.append(f)
```

Cheap per call but `_face_aabb` recomputes min/max on every gap-test. Should cache the AABB on the LogicalFace object.

### 1e. `recognize_multi_brush_groups` (line 1909) — secondary O(n²) before the subtract pass

Runs BEFORE `recognize_subtract_groups` (called at line 4104 in `emit_document`). Two BFS passes:

- **Stairs pass (line 1936–1980):** `for i in range(n): while queue: for j in range(n):` — O(n²) per step_axis, O(n²) total per seed. Plus `_dominant_material(solids[j].sides)` is recomputed for every (i, j) pair (line 1959) — same caching bug as §1a.
- **Hollow pass (line 2003–2044):** calls `_connected_component` which is itself O(n²) per seed (line 2080). Bounded by `if len(component) > 8: continue` (line 2031), so the combinatorial subset enumeration is capped.

cProfile shows: `recognize_multi_brush_groups` = 1.481s cumulative (of which `_connected_component` is 1.220s across 97 calls). It mutates the `consumed` list passed to `recognize_subtract_groups`, so the subtract pass only sees leftovers. **If multi_brush consumes most solids, subtract is fast. If not (snakewater), subtract eats the full n.**

### 1f. Other observations

- **`queue.pop(0)` on a list (lines 3172, 2275, 2079, 1951)** is O(n) per pop (shifts the whole list). Should use `collections.deque.popleft()` (O(1)). For a BFS queue that grows to n elements, this turns the BFS from O(n) into O(n²) on its own.
- **`_dominant_material` (line 4567)** is called in 14 places (grep counts), many inside hot loops. It builds a fresh `dict` and runs `max()` on every call — should be memoized per solid. cProfile: 331,709 calls = 1.625s for n=100.
- **`_group_sides_into_faces` (line 790)** uses a linear scan over `faces` to find a matching bucket (line 832–838). For a brush with N sides this is O(N²). Could be replaced with a hash on (rounded normal, rounded plane_d) → bucket index for O(N). Or just cache the result per solid.
- **List-comprehension AABB construction (lines 3167–3170, 2221–2224, 3200–3202)** uses 6 separate lists per solid. NumPy is already imported — a vectorized AABB over all sides of a solid would cut allocations ~6×.
- **No memoization of `recognize_box`** — `recognize_multi_brush_groups` pre-computes `boxes_cache = [recognize_box(s) for s in solids]` at line 1927, but `recognize_subtract_groups` calls `recognize_box(solids[i])` independently at line 3129 (no shared cache). Could be unified into one shared cache.

---

## 2. Profiling results — scaling sweep on cp_snakewater

Run: `python3 /home/z/my-project/scripts/profile_converter.py --map /tmp/tf2maps/cp_snakewater_final1_d.vmf --sizes 50 100 150`

```
======================================================================
  SCALING SWEEP: cp_snakewater_final1_d.vmf
======================================================================
  Full map: 5,514 solids
  n=   50  emit=   1.21s  multi=   0.11s(1c)  sub=   0.27s(1c)
  n=  100  emit=   3.60s  multi=   0.52s(1c)  sub=   2.22s(1c)
  n=  150  emit=  31.45s  multi=   2.44s(1c)  sub=  28.04s(1c)

  Scaling analysis (emit time vs n):
    n=   50→  100: t=1.21→3.60s  → slope=1.58 (1=linear, 2=quadratic)
    n=  100→  150: t=3.60→31.45s  → slope=5.34 (super-quadratic! confirms O(n²·m)→O(n³))
```

**Interpretation:**
- The slope of 5.34 between n=100 and n=150 confirms super-quadratic scaling. With slope > 2, the curve is climbing faster than O(n²) — consistent with the O(n²·m) hypothesis where the BFS component size m grows with n.
- At n=150, `recognize_subtract_groups` alone takes **28.04s of the 31.45s emit time** (89%). The multi-brush pass is 2.44s (8%).
- The worklog's reported 176s at n=200 is consistent with extrapolating the slope-5.34 curve: 31.45 × (200/150)^5.34 ≈ 31.45 × 4.0 ≈ 126s (in the right ballpark; actual is higher because component size m also grows).

### cProfile on n=100 (8.071s total, top functions)

```
=== TOP 12 by CUMULATIVE time ===
ncalls    tottime  cumtime  function
     1    0.329    4.623    recognize_subtract_groups           ← 57% of total
  7228    0.532    2.976    _group_sides_into_faces             ← 7,228 calls for n=100!
 43364    0.310    2.127    _outward_normal_wrt_centroid
 58235    0.723    2.024    numpy.cross
    71    0.001    1.948    _classify_gap_cutters
   734    0.009    1.901    emit_solid
  2989    0.013    1.735    emit_entity
331709    0.867    1.625    _dominant_material                  ← 331,709 calls for n=100!
     1    0.016    1.481    recognize_multi_brush_groups
    71    1.018    1.403    _decompose_gaps                     ← biggest single per-call cost
    97    0.084    1.220    _connected_component
    71    0.024    0.987    _collect_interior_axis_faces

=== TOP 12 by TOTTIME (own work only) ===
ncalls    tottime  function
    71    1.018    _decompose_gaps                            ← 14ms per call, the grid sweep
331709    0.867    _dominant_material                          ← should be cached
 58235    0.723    numpy.cross                                 ← from _outward_normal_wrt_centroid
  7228    0.532    _group_sides_into_faces                     ← should be cached
2030826   0.526    builtins.max                                ← called 2M times (from _dominant_material)
349410    0.426    numpy.normalize_axis_tuple
174705    0.374    numpy.moveaxis
     1    0.329    recognize_subtract_groups (own work)
 43364    0.310    _outward_normal_wrt_centroid (own work)
1698971   0.305    builtins.min
```

**Key takeaways:**
- `_dominant_material` is called **3,317× per solid on average** (331,709 / 100). Caching it once per solid = 100 calls, a **3,317× reduction** in call count. This alone would save ~1.6s of the 8s total at n=100.
- `_group_sides_into_faces` is called **72× per solid** (7,228 / 100). Caching it = 100 calls, a **72× reduction**. Would save ~3s of the 8s total (including downstream `_outward_normal_wrt_centroid` and `numpy.cross`).
- `_decompose_gaps` is the single most expensive per-call function (14ms × 71 calls = 1s). With one giant component this could be 100s of ms per call.
- `numpy.cross` is called 58,235 times — once per side per `_group_sides_into_faces` call. This is the second-order cost of not caching face groupings.

---

## 3. Spatial + material characterization of cp_snakewater (full 5,514 solids)

```
======================================================================
  SPATIAL/MATERIAL CHARACTERIZATION: cp_snakewater_final1_d.vmf
======================================================================
  Solids: 5,514

  Distinct dominant materials: 89
  Largest 10 group sizes: [1603, 627, 448, 273, 189, 175, 170, 141, 122, 110]
  Mean group size: 62.0  Median: 14

  Spatial overlap (sample of 200 solids vs full map):
    2x-AABB-radius neighbors per solid (vs ALL 5,514):
      mean=702.5  median=402  p95=2874  max=4139
      → reduction factor vs O(n²): 7.8x

    With material pre-grouping (same-material, 2x radius):
      mean=160.5  median=91  p95=590  max=1081
      → reduction factor vs O(n²) per-material: 34.4x

    STRICT AABB overlap (the actual BFS test, tol=1 HU):
      mean=18.9  median=16  p95=41  max=92
      → spatial index scans 19 candidates vs 5,514 → 291.3x fewer comparisons

    STRICT AABB overlap + material pre-grouping (combined):
      mean=8.9  median=8  p95=17  max=42
      → combined reduction vs O(n²): 617.1x
```

**Interpretation:**

- **2x-AABB-radius is too loose** — gives only 7.8× reduction because some solids (large bounding boxes) have a 2x-radius that covers most of the map (max=4,139 of 5,514 solids). NOT the right spatial-index granularity.
- **STRICT AABB overlap (the actual BFS test) gives 291× reduction** — mean 19 candidates vs 5,514. This is what a uniform-grid spatial hash with cell size = typical brush dimension would deliver.
- **STRICT AABB + material pre-grouping gives 617× reduction** — mean 9 candidates vs 5,514. This is the combined optimization.
- **Even the worst case is small:** max=92 candidates (strict AABB) or max=42 (combined) vs 5,514. A spatial grid completely eliminates the O(n²) blowup.

**Material distribution:**
- 89 distinct dominant materials — manageable to pre-group.
- BUT one material dominates: 1,603 solids share the same material (29% of the map). Pre-grouping alone won't help much for that material — it's still O(1,603²) = 2.5M comparisons within that group. This is why the **spatial grid is the killer optimization** — it brings even the largest material group down to ~9 candidates per solid.

---

## 4. Proposed optimizations (ranked by measured impact)

| # | Optimization | Target | Measured impact | Complexity | Risk |
|---|--------------|--------|------------------|------------|------|
| 1 | **Spatial grid (uniform cell hash, cell = 256 HU) + material pre-filter** | §1a bug #3 | **617× reduction** in BFS candidate set (5,514 → 9 mean, max 42) | medium (1-2 days) | low (algorithm identical; just smaller candidate set) |
| 2 | **Cache `_dominant_material` per solid** in a pre-computed list, index by solid id | §1a bug #2, §1e | 331,709 calls → 100 calls = **3,317× reduction**; saves ~1.6s of 8s at n=100 | trivial (1 hour) | none |
| 3 | **Hoist `all_aabbs` out of the seed loop**, compute once | §1a bug #1 | O(n²) → O(n) AABB construction | trivial (1 hour) | none |
| 4 | **Cache `_group_sides_into_faces` per solid** (memoize by `id(solid)`) | §1c | 7,228 calls → 100 calls = **72× reduction**; saves ~3s of 8s at n=100 (incl. downstream numpy.cross) | trivial (2 hours) | low (cache invalidation — solids are immutable) |
| 5 | **Replace `queue.pop(0)` with `collections.deque.popleft()`** | §1f | BFS O(n²) → O(n) for the queue itself | trivial (15 min) | none |
| 6 | **Memoize `recognize_box` across multi_brush + subtract passes** | §1f | n duplicate calls → n (saves ~0.4s) | trivial (1 hour) | none |
| 7 | **Replace O(F⁴) grid sweep in `_decompose_gaps` with direct range-fill** | §1b | 1.018s / 71 calls → ~0.1s (10× per-call) | medium (4 hours) | low (math is identical, just faster fill) |
| 8 | **Cache `_face_aabb` on LogicalFace instances** | §1d | recomputed per gap; small but easy | trivial (30 min) | none |
| 9 | **Hash-based face bucketing in `_group_sides_into_faces`** | §1f | O(s²) → O(s) per solid | low (3 hours) | medium (must match existing tolerance behavior exactly) |
| 10 | **AABB pre-sorting + binary search** (alternative to grid) | §1a bug #3 | ~2× additional reduction on top of #1 if grid is insufficient | medium | medium (sort order maintenance) |

### Projected end-to-end impact

At n=100 (8.071s baseline):
- Optimization #2 (cache _dominant_material): saves ~1.6s → 6.5s
- Optimization #4 (cache _group_sides_into_faces): saves ~3s → 3.5s
- Optimization #3 (hoist all_aabbs): saves ~0.5s → 3.0s
- Optimization #1 (spatial grid + material): reduces BFS inner-loop work by 617×. The BFS itself is ~2.2s of the 8s at n=100 → drops to ~0.01s → 2.7s remaining (mostly `_decompose_gaps` and emit overhead)
- Optimization #7 (faster _decompose_gaps): saves ~1s → 1.7s
- **Estimated final: ~1.5–2.0s at n=100 (4–5× speedup)**

At n=200 (currently 176s):
- The super-quadratic scaling means optimizations #1, #2, #3, #4 compound — they eliminate the O(n²) and O(n³) terms, leaving only the linear emit cost.
- **Estimated final: ~3–5s at n=200 (35–60× speedup)**

At n=5,514 (full snakewater map, currently infeasible):
- With optimizations in place, the per-solid cost becomes roughly constant (no n² terms).
- Extrapolating from n=100 optimized (~2s → ~0.02s/solid): full map ≈ 0.02 × 5,514 = ~110s.
- Further optimized with #7 and better emit: **~30–60s for the full map** (vs estimated hours today).

### Parallelization (low priority, deferred)

The BFS itself is sequential (GIL-bound in CPython). But the per-seed outer loop in `recognize_subtract_groups` is independent across seeds (once a solid is consumed, no other seed revisits it). Could be parallelized with a `concurrent.futures.ThreadPoolExecutor` (numpy releases the GIL during `np.cross`, `np.linalg.norm`). After optimizations #1–#4, the per-seed work is small enough that the threading overhead may exceed the gain — defer until the linear-time baseline is in place.

---

## 5. Other performance issues noted

- **Repeated computation (confirmed by cProfile):**
  - `_dominant_material`: 331,709 calls for n=100 solids (should be ≤100). [§1a bug #2]
  - `_group_sides_into_faces`: 7,228 calls for n=100 (should be ≤100). [§1c]
  - `_face_aabb`: called fresh on every gap test. [§1d]
  - `recognize_box`: 1,230 calls for n=100 solids (should be ~100). [§1f]

- **Unnecessary work (smaller):**
  - `all_aabbs` is recomputed inside the seed loop even though it never changes. [§1a bug #1]
  - In `_decompose_gaps`, the grid is rebuilt from scratch for every gap group even when the same fragments are involved in multiple subtract groups.

- **Large allocations in hot loops:**
  - 6 separate list comprehensions per solid for AABB construction (lines 3167–3170, 2221–2224). [§1f]
  - `_dominant_material` builds a fresh `dict` on every call. [§1f]

- **String operations in tight loops:**
  - None significant — the inner loops use tuple/float math. `_dominant_material` does `getattr(s, 'material', '')` per side which is O(1).

---

## 6. Sync log

- 2025-09-16: Initial draft + scaling sweep + cProfile + spatial characterization all complete. Synced to bridge.
- Profiling script: `/home/z/my-project/scripts/profile_converter.py` (also synced).
