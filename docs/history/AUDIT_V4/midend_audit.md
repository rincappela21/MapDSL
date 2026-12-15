# MapDSL Midend Audit (brush_helpers + scatter + displacement + face_ref)

**Task ID:** AUDIT-V4-B
**Date:** 2025-09-15
**Auditor:** code-auditor-midend (subagent)
**Scope:** midend slice — `/home/z/scatter_impl/brush_helpers.py` (1258 LOC), `/home/z/scatter_impl/scatter.py` (590 LOC), `/home/z/scatter_impl/displacement.py` (409 LOC), `/home/z/scatter_impl/face_ref.py` (464 LOC). Total: **2721 LOC** reviewed line-by-line.
**Cross-reference:** `/home/z/poc_map/MAPDSL_GUIDE.md` (662 LOC), `/home/z/scatter_impl/ast_nodes.py` (451 LOC), `/home/z/scatter_impl/parser.py` (2371 LOC, scoped reads), `/home/z/scatter_impl/emitter.py` (1239 LOC, scoped reads), prior audits v1–v3.

---

## Executive Summary

- **Total LOC reviewed:** 2,721 (4 files)
- **Bugs found:** 35
  - **HIGH:** 9
  - **MEDIUM:** 14
  - **LOW:** 12
- **Dead code / unreachable instances:** 11
- **Bloat / duplication hotspots:** 9
- **Inconsistencies:** 8
- **Spec/implementation mismatches:** 6
- **Maintainability issues:** 9

**Headline critical bugs (HIGH):**

1. **Displacement normals point the wrong way for any face whose outward normal is on a negative axis** (`bottom`, `west`, `south`, `-x`, `-y`, `-z`). The grid is hard-coded to `+fixed_axis` regardless of selector direction.
2. **Displacement `startposition` is emitted in `(a, b, fixed)` projection order, not `(x, y, z)` world order** — wrong for any non-`+Z` face.
3. **Cylinder axis=`x` and axis=`y` cap faces have OUTWARD winding**, violating the MapDSL convention. The emitter's `fix_winding` masks this at emit time, but any `face_ref` lookup on these caps resolves to the WRONG face (e.g., `cyl1.east` returns the west cap).
4. **`normal_to_angles` returns `pitch=-90°` for a `+Z` (floor) face** — should be `(0, yaw, 0)`. Props placed with `align to normal` on floors will be rotated 90° around Y, lying on their side.
5. **`compute_bary_placement` does not validate `c1+c2+c3 == 1.0`** despite the docstring saying so — silently produces points off the face plane.
6. **Helper-alias resolution searches ALL brushes, ignoring the `brush_name` prefix** — `stairs1.treads` returns treads from every stairs in the map.
7. **`_HELPER_ALIASES` mapping values (`"stairs_tread"`, `"csg_cut"`, etc.) are dead** — stored in `FaceRef.value` but never read.
8. **Wedge `direction="n"` has wrong winding on tall wall, short wall, and sloped face** (geometric normals point OUTWARD, convention requires INWARD). Same emit-mask applies; face_ref lookups on these faces fail.
9. **`_split_brush_by_plane` has dead code** computing `centroid_val` and then doing nothing with it.

**Mitigations already in place:** the emitter's `fix_winding` (emitter.py:159) auto-corrects outward→inward at emit time, so the final VMF is geometrically valid for axis-aligned boxes and the box-based helpers. Latent winding bugs only surface via face_ref / scatter / displacement lookups on non-`+Z` faces of cylinders, wedges, and similar.

---

## Critical Bugs (HIGH)

### BUG-ME-001: Displacement normals hardcoded to `+fixed_axis` — wrong for `bottom`/`west`/`south`/`-x`/`-y`/`-z` faces

- **File:** `displacement.py:241-243`
- **Code:**
  ```python
  # For simplicity, use +1 on the fixed axis (assuming outward-facing).
  normal_vec = [0.0, 0.0, 0.0]
  normal_vec[fixed_axis] = 1.0
  ```
- **Description:** For any displacement whose selected face has outward normal along a negative axis (e.g. `face = bottom` → outward `-Z`, or `face = west` → outward `-X`), the auto-generated `normals` and `offset_normals` grids are filled with the **positive** unit vector on the fixed axis. Source expects per-vertex normals to point along the face's outward direction; inverted normals make VBSP/Hammer treat the displacement as facing into the brush, producing inverted lighting, broken collisions, and "displacement normal inverted" warnings.
- **Trigger:** `displacement "ceil" { base = box(...); face = bottom; power = 3; }` (or `face = west`, `south`, `-x`, `-y`, `-z`).
- **Impact:** Displacement surface renders with inverted shading / collision. VBSP may emit `DISPINFO` warnings.
- **Suggested fix:** Derive the sign from `find_displacement_face`'s matched outward normal:
  ```python
  matched_side = find_displacement_face(template_brush, selector)
  outward = compute_plane_normal(matched_side)  # face_ref version
  normal_vec = [outward[0], outward[1], outward[2]]
  ```

---

### BUG-ME-002: Displacement `startposition` emitted in `(a, b, fixed)` projection order — not `(x, y, z)`

- **File:** `displacement.py:253`
- **Code:**
  ```python
  lines.append(f'\t\t\t\t"startposition" "[{min_a:.6g} {min_b:.6g} {sum(c[fixed_axis] for c in corners) / 4:.6g} 1]"')
  ```
- **Description:** For a `+Z` face, `a_axis=0` (X) and `b_axis=1` (Y) so the emitted order is `(X Y Z 1)` — correct. But for a `+X` face, `a_axis=1` (Y) and `b_axis=2` (Z), so the order is `(Y Z X 1)` — wrong. For a `+Y` face, the order is `(X Z Y 1)` — wrong. Source requires `startposition` in world `(x y z w)` order.
- **Trigger:** `displacement "wall_disp" { base = box(...); face = east; power = 3; }` (or any non-`+Z` selector).
- **Impact:** Hammer/VBSP interpret the start position incorrectly; the displacement may render offset from the base brush or fail to compile.
- **Suggested fix:** Build the world-coordinate tuple explicitly:
  ```python
  sp = [0.0, 0.0, 0.0]
  sp[a_axis] = min_a
  sp[b_axis] = min_b
  sp[fixed_axis] = sum(c[fixed_axis] for c in corners) / 4
  lines.append(f'\t\t\t\t"startposition" "[{sp[0]:.6g} {sp[1]:.6g} {sp[2]:.6g} 1]"')
  ```

---

### BUG-ME-003: Cylinder axis=`x` and axis=`y` cap faces have OUTWARD winding (wrong per convention)

- **File:** `brush_helpers.py:280-284`
- **Code:**
  ```python
  elif axis == "x":
      sides.append(make_side(cx, cy + radius, cz, cx, cy - radius, cz, cx, cy, cz + radius, material))
      sides.append(make_side(cx + height, cy + radius, cz, cx + height, cy, cz + radius, cx + height, cy - radius, cz, material))
  elif axis == "y":
      sides.append(make_side(cx + radius, cy, cz, cx, cy, cz + radius, cx - radius, cy, cz, material))
      sides.append(make_side(cx + radius, cy + height, cz, cx - radius, cy + height, cz, cx, cy + height, cz + radius, material))
  ```
- **Description:** MapDSL convention (per `brush_helpers.py:45` docstring "all normals point INWARD") is that the geometric normal of `(p1, p2, p3)` should point toward the brush center. For axis=`x` and axis=`y` caps, the winding gives an OUTWARD normal instead. Verified by cross-product math: axis=`x` back-cap geometric normal = `(-1, 0, 0)` (outward, since cylinder extends `+X` from `cx`); axis=`x` front-cap geometric normal = `(+1, 0, 0)` (outward); axis=`y` caps similarly outward.
- **Mitigation:** The emitter's `fix_winding` (emitter.py:159-184) auto-flips to inward at emit time, so the final VMF is geometrically valid. But `face_ref.compute_plane_normal` (face_ref.py:176-195) reads the pre-emit winding and negates to "outward" — returning the wrong direction for these caps.
- **Trigger:** `cyl1 = cylinder((0 0 0), 64, 128, 8, "x"); cubemap "cm" sides = [cyl1.east]` — `cyl1.east` resolves to the WEST cap instead of the EAST cap.
- **Impact:** Face references on `axis=x`/`axis=y` cylinder caps return the wrong face. (axis=`z` cylinder is unaffected — its caps have correct inward winding.)
- **Suggested fix:** Swap `p2` and `p3` in all four cap `make_side` calls to flip the winding.

---

### BUG-ME-004: `normal_to_angles` returns `pitch=-90°` for `+Z` face normal — should be `(0, yaw, 0)`

- **File:** `face_ref.py:446-464`
- **Code:**
  ```python
  nx, ny, nz = normal
  # Spec §15.5: Yaw = atan2(n.y, n.x); Pitch = atan2(-n.z, sqrt(n.x²+n.y²))
  yaw = math.degrees(math.atan2(ny, nx))
  pitch = math.degrees(math.atan2(-nz, math.sqrt(nx * nx + ny * ny)))
  roll = 0.0
  return (pitch, yaw, roll)
  ```
- **Description:** The docstring at line 450 says "the entity's +Z axis should match the face normal." For a floor placement (normal = `(0, 0, 1)`), the entity's `+Z` should remain `+Z` — i.e., identity rotation `(0, 0, 0)`. The formula returns `pitch = atan2(-1, 0) = -90°`, which rotates the prop 90° around Y, lying it on its side. For a `+X` (east wall) normal, the formula returns `pitch = atan2(0, 1) = 0°` — also wrong; aligning `+Z` to `+X` requires a 90° Y rotation.
- **Trigger:** `entity "sconce" prop_static { place on wall.top at uv(0.5 0.5) align to normal; model = "..." }` — prop is rotated 90° around Y, appearing horizontal instead of upright.
- **Impact:** Any `align to normal` placement produces visually wrong prop orientation. Used in emitter.py:595.
- **Suggested fix:** For the standard "stand prop up, with `+Z` aligned to face normal" semantics, compute the rotation that maps `(0, 0, 1)` to the target normal:
  ```python
  # When normal == +Z, no rotation. When normal == +X, pitch=90. Etc.
  pitch = math.degrees(math.atan2(math.sqrt(nx*nx + ny*ny), nz))  # 0 for +Z, 90 for horizontal
  yaw = math.degrees(math.atan2(ny, nx))                            # direction in XY plane
  roll = 0.0
  # (This assumes Source applies pitch-then-yaw; verify with Hammer test.)
  ```
  Or short-circuit for the common `+Z` case: `if abs(nz) > 0.99: return (0, 0, 0)`.

---

### BUG-ME-005: `compute_bary_placement` does not validate `c1+c2+c3 ≈ 1.0`

- **File:** `face_ref.py:424-443`
- **Code:**
  ```python
  def compute_bary_placement(side: Side, c1: float, c2: float, c3: float
                              ) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
      """... c1, c2, c3: barycentric weights (must sum to ~1.0)."""
      p1, p2, p3 = side.plane.p1, side.plane.p2, side.plane.p3
      x = c1 * p1.x + c2 * p2.x + c3 * p3.x
      y = c1 * p1.y + c2 * p2.y + c3 * p3.y
      z = c1 * p1.z + c2 * p2.z + c3 * p3.z
      ...
  ```
- **Description:** Docstring says "must sum to ~1.0" but no check is performed. If the user writes `bary(0.3 0.3 0.3)`, the function silently computes a point at 0.9×scale, which is OFF the face plane (it's still on the plane because the 3 vertices are coplanar, but the position is wrong relative to the intended triangle coverage).
- **Trigger:** `place on wall.top at bary(0.3 0.3 0.3)` — sums to 0.9, point ends up at 90% of intended position toward the centroid.
- **Impact:** Silently wrong placement; user gets no feedback. Flagged as missing in audit v3 (G12).
- **Suggested fix:**
  ```python
  total = c1 + c2 + c3
  if abs(total - 1.0) > 1e-3:
      # warn or normalize
      c1, c2, c3 = c1/total, c2/total, c3/total
  ```

---

### BUG-ME-006: Helper-alias resolution ignores `brush_name` — returns sides from ALL brushes

- **File:** `face_ref.py:303-316`
- **Code:**
  ```python
  alias_name = ref.value
  tagged_sides = []
  # Search ALL brushes (not just the named one) ...
  # For the MVP, we search brushes whose name starts with the ref's
  # brush_name prefix (e.g. "step_0" matches if the user wrote
  # "stairs1.treads" and we registered the stairs as "stairs1_step_0").
  for b in brushes:
      for side in b.sides:
          if hasattr(side, '_helper_alias') and side._helper_alias == alias_name:
              tagged_sides.append(side)
  if tagged_sides:
      return tagged_sides[0], tagged_sides, warnings
  ```
- **Description:** The docstring says the search filters by name prefix (`stairs1_step_0` matching `stairs1.treads`), but the **actual code does NOT filter** — it iterates ALL brushes' sides and collects every side tagged with the alias name. So `stairs1.treads` returns treads from `stairs2`, `stairs3`, etc.
- **Trigger:** Two stairs in a map:
  ```
  stairs(256, 64, 4, "n") as stairs1
  stairs(256, 64, 4, "n") as stairs2
  cubemap "cm" sides = [stairs1.treads]  # returns treads from BOTH stairs
  ```
- **Impact:** Wrong face list passed to cubemap/place-on; cubemap may reference faces outside the intended brush.
- **Suggested fix:** Add the prefix filter the docstring promises:
  ```python
  for b in brushes:
      if not b.name or not b.name.startswith(ref.brush_name):
          continue
      for side in b.sides:
          if getattr(side, '_helper_alias', None) == alias_name:
              tagged_sides.append(side)
  ```
  (Note: requires the parser to actually name multi-brush helper output with the user-supplied prefix. Per worklog, current behaviour is `step_0`, `step_1`, … with no group prefix. Both fixes needed.)

---

### BUG-ME-007: `_HELPER_ALIASES` mapping values are dead code

- **File:** `face_ref.py:57-65`
- **Code:**
  ```python
  _HELPER_ALIASES = {
      "treads": "stairs_tread",
      "risers": "stairs_riser",
      "sides":  "stairs_side",
      "cut":    "csg_cut",
      "shell":  "csg_shell",
      "inner":  "hollow_inner",
      "outer":  "hollow_outer",
  }
  ```
- **Description:** The keys (`"treads"`, `"risers"`, etc.) are used to recognise alias references at parse time. The values (`"stairs_tread"`, `"csg_cut"`, etc.) are stored in `FaceRef.value` (face_ref.py:112) but never read back — `resolve_face_ref` matches sides by the alias **key** string (line 313: `side._helper_alias == alias_name`), not the value. The `brush_helpers.stairs()` function tags sides with the **key** ("treads", "risers", "sides") at brush_helpers.py:347-350, never with the value.
- **Impact:** Dead code, but misleads future maintainers into thinking there's a separate "internal ID" namespace.
- **Suggested fix:** Replace `_HELPER_ALIASES` with a `set` of recognised alias names:
  ```python
  _HELPER_ALIASES = {"treads", "risers", "sides", "cut", "shell", "inner", "outer"}
  ```

---

### BUG-ME-008: Wedge `direction="n"` has wrong winding on tall wall, short wall, and sloped face

- **File:** `brush_helpers.py:175-189`
- **Code (tall wall, line 180):**
  ```python
  make_side(x1, y2, z1,  x1, y2, z2,  x2, y2, z2,  material),
  ```
- **Description:** Cross-product of `(p2-p1) × (p3-p2)` = `(0, Δz, 0) × (Δx, 0, 0)` = `(0, +Δz*Δx, 0)` = `+Y`. The tall wall is at `y=y2` (+Y face of the wedge), so OUTWARD = `+Y` and INWARD = `-Y`. The computed geometric normal is `+Y` (outward), violating the MapDSL convention. Same problem for the short wall (line 182) and the sloped face (line 188). Direction `"s"` tall/short walls happen to be correct because they're at `-Y`, where `+Y` IS inward.
- **Mitigation:** Emitter's `fix_winding` masks this at emit time. `face_ref`/`scatter`/`displacement` lookups on these specific faces would fail. Boxes use `make_box_sides` which has correct winding throughout.
- **Trigger:** `wall = wedge((0 0 0), (256 64 128), "n"); cubemap "cm" sides = [wall.north]` — resolves to the wrong face (one of the side triangles instead of the tall wall).
- **Impact:** Face references to wedge faces (other than the bottom) fail or return wrong faces. The MVP officially supports only boxes for face_ref (scatter docstring admits this), so this is latent for now.
- **Suggested fix:** Swap `p2` and `p3` in the tall wall, short wall, and sloped face `make_side` calls for direction `"n"`. Or rely on `fix_winding` and document that face_ref on wedges is unsupported.

---

### BUG-ME-009: `_split_brush_by_plane` dead-code branch on `centroid_val`

- **File:** `brush_helpers.py:894-897`
- **Code:**
  ```python
  centroid_val = nx * centroid[0] + ny * centroid[1] + nz * centroid[2] + d
  if abs(centroid_val) < 1e-6:
      # Centroid is ON the plane — ambiguous. Try to determine from vertices.
      pass
  ```
- **Description:** `centroid_val` is computed and compared against `1e-6`, but the `if` body is just `pass`. The comment says "Try to determine from vertices" but the code does nothing. This is dead code; the function then proceeds unconditionally to build `clip_outside` and `clip_inside` half-spaces.
- **Impact:** When the brush's centroid is on the clip plane (geometrically ambiguous case), `_halfspaces_to_brush` is called with the brush's own centroid as `fallback_centroid`. If the centroid is exactly on the new clip plane, the `slacks >= 0` check at line 1002 may return True for one of the two pieces (whichever side has `centroid_val == 0`), and that piece is dropped — silently producing an empty result for one half of the split.
- **Trigger:** CSG subtract/intersect on a brush whose centroid lies on a face plane of the other brush (e.g., two coincident faces on shared axis-aligned bounds).
- **Impact:** CSG operation may produce fewer pieces than expected, or none.
- **Suggested fix:** Either remove the dead branch, or implement the vertex-based disambiguation (e.g., shift `fallback_centroid` by `1e-3 * n` toward the inside direction before calling `_halfspaces_to_brush` for the inside piece).

---

## Medium Bugs (MEDIUM)

### BUG-ME-010: Scatter `find_face` tolerance `0.15` (≈31°) too loose

- **File:** `scatter.py:106, 146`
- **Code:**
  ```python
  def find_face(brushes, brush_name, target_normal, tolerance: float = 0.15):
      ...
      if best_side is None or best_dot < 1.0 - tolerance:
          return None
  ```
- **Description:** The tolerance is on the dot product. `1.0 - 0.15 = 0.85` corresponds to `acos(0.85) ≈ 31.8°` acceptance half-angle. For a `+Z` target on a slightly-rotated box (e.g., 25° tilt), a side face could spuriously match. Compare to `face_ref.py:243` which uses the same `0.85` threshold but `displacement.py:407` uses `0.5` (60°). No rationale for the choice.
- **Impact:** Scatter placement may target the wrong face on brushes whose faces aren't perfectly axis-aligned (e.g., a wedge or rotated box).
- **Suggested fix:** Tighten to `tolerance=0.05` (≈87°; only nearly-axis-aligned faces match) or document the choice.

---

### BUG-ME-011: `compute_distance_grid` accumulates heights additively — surprising semantics

- **File:** `displacement.py:157`
- **Code:**
  ```python
  grid[i][j] += paint.height * factor
  ```
- **Description:** Multiple overlapping paints SUM their height contributions. For two `paint at (0 0 0) radius 64 height 32` operations, the center vertex gets `+64` instead of `+32`. The docstring does not state whether this is intentional. By contrast, `compute_alpha_grid` (line 200) uses `max()` for alpha.
- **Impact:** Users expecting "last paint wins" or "max height wins" semantics get surprising results.
- **Suggested fix:** Document the additive behaviour in the spec, or switch to `max()` for consistency with alpha, or expose a `mode` parameter.

---

### BUG-ME-012: `compute_alpha_grid` truncates with `int()` instead of `round()`

- **File:** `displacement.py:200`
- **Code:**
  ```python
  grid[i][j] = max(grid[i][j], int(paint.alpha_value * factor))
  ```
- **Description:** `int()` truncates toward zero. For `alpha_value=255, factor=0.5`, `int(127.5) = 127` (rounded down) instead of `128`. Over many vertices, this introduces a slight darkening bias.
- **Impact:** Minor alpha inaccuracy (~1 unit) on roughly half the vertices.
- **Suggested fix:** `int(round(paint.alpha_value * factor))`.

---

### BUG-ME-013: `triangle_tags` block emits one extra row

- **File:** `displacement.py:326-328`
- **Code:**
  ```python
  for i in range(grid_n):
      row_str = " ".join("9" for _ in range(2 * (grid_n - 1)))
      lines.append(f'\t\t\t\t\t"row{i}" "{row_str}"')
  ```
- **Description:** Source displacement `triangle_tags` has `(grid_n - 1)` rows of triangles, each with `2 * (grid_n - 1)` tags. The code emits `grid_n` rows (one extra). For power=2 (grid_n=5), this gives 5 rows × 8 tags = 40 tags, but only 32 triangles exist. The extra row's tags are ignored by VBSP but produce a malformed-looking VMF and may trigger validation warnings.
- **Impact:** VBSP may emit warnings; some strict validators may reject the dispinfo.
- **Suggested fix:** `for i in range(grid_n - 1):` (or verify against Source SDK spec — sample VMFs from Hammer would settle this).

---

### BUG-ME-014: `compute_plane_normal` silently returns `+Z` for degenerate planes — masks corruption

- **File:** `scatter.py:99-100`, `face_ref.py:192-194`, `displacement.py:397-399`
- **Code (scatter.py):**
  ```python
  if L < 1e-9:
      return (0.0, 0.0, 1.0)
  ```
- **Description:** `compute_plane_normal` (and its duplicates in face_ref.py and inline in displacement.py) silently returns `(0, 0, 1.0)` when the cross-product magnitude is below `1e-9`. This masks real geometry corruption (e.g., a side with 3 collinear points, which shouldn't happen for valid brushes).
- **Impact:** Degenerate faces silently get `+Z` normal, which may spuriously match `top` selectors in face-ref resolution, scatter surface lookups, and displacement face selection.
- **Suggested fix:** Log a warning when `L < 1e-9` so the user knows a face is degenerate, or raise `ValueError("degenerate plane on side ...")`.

---

### BUG-ME-015: Scatter `align_to_normal` only handles `+Z` faces; `−Z` (ceiling) treated as `+Z`

- **File:** `scatter.py:358-370`
- **Code:**
  ```python
  if abs(normal[2]) > 0.9:
      # Optionally add random tilt
      if tilt_deg > 0:
          pitch = rng.uniform(-tilt_deg, tilt_deg)
          roll = rng.uniform(-tilt_deg, tilt_deg)
      else:
          pitch = 0.0
          roll = 0.0
      return (pitch, yaw_deg, roll)
  return (0.0, yaw_deg, 0.0)
  ```
- **Description:** `abs(normal[2]) > 0.9` matches both `+Z` (top) and `-Z` (bottom/ceiling) faces. For a `-Z` face, the prop should be flipped 180° around X or Y (so its `+Z` points DOWN). The code returns `(0, yaw, 0)` — same as `+Z` — leaving the prop upright when it should be upside-down on a ceiling.
- **Trigger:** `scatter "drips" { surface = ceiling.bottom; align to normal; }`.
- **Impact:** Ceiling props appear upright (clipping through the ceiling) instead of hanging.
- **Suggested fix:** Check sign of `normal[2]`:
  ```python
  if normal[2] > 0.9:
      return (pitch, yaw_deg, roll)        # floor: upright
  elif normal[2] < -0.9:
      return (180 + pitch, yaw_deg, roll)  # ceiling: flipped
  ```

---

### BUG-ME-016: `find_face` (scatter) accepts degenerate sides as candidates

- **File:** `scatter.py:131-144`
- **Code:**
  ```python
  for side in brush.sides:
      if not side.plane:
          continue
      n_in = compute_plane_normal(side.plane)
      n_out = (-n_in[0], -n_in[1], -n_in[2])
      d = (n_out[0] * target[0] + n_out[1] * target[1]
           + n_out[2] * target[2])
      if d > best_dot:
          best_dot = d
          best_side = side
          best_normal = n_out
  ```
- **Description:** `compute_plane_normal` (scatter.py:99-100) returns `(0, 0, 1.0)` for degenerate (zero-length cross product) sides. A degenerate side gets `n_out = (0, 0, -1)`, and `dot with target=(0,0,1)` is `-1`. Since `best_dot` starts at `-2.0`, this degenerate side updates `best_dot` to `-1.0`. The tolerance check at line 146 (`best_dot < 1.0 - 0.15 = 0.85`) would then reject this match (returns None). So in isolation, this doesn't cause a wrong match — but combined with BUG-ME-014 (silent `+Z` for degenerate), the broader issue is that degenerate sides pollute the candidate set.
- **Impact:** Low — tolerance check saves us in practice. Latent issue if tolerance is loosened.
- **Suggested fix:** Skip degenerate sides explicitly:
  ```python
  if L < 1e-9:
      continue   # degenerate plane — skip
  ```

---

### BUG-ME-017: `array_brush` does not propagate `helper_type` / `helper_params` to copies

- **File:** `brush_helpers.py:451-461`
- **Code:**
  ```python
  def array_brush(brush: Brush, count: int, dx: float, dy: float, dz: float) -> list[Brush]:
      result = []
      for i in range(int(count)):
          offset_x = dx * i
          offset_y = dy * i
          offset_z = dz * i
          b = translate_brush(brush, offset_x, offset_y, offset_z)
          b.name = f"{brush.name}_{i}" if brush.name else None
          result.append(b)
      return result
  ```
- **Description:** `translate_brush` (line 408) preserves `func` and `grid` but not `helper_type` or `helper_params`. If the input brush had `helper_params['_csg_consumed'] = True` or other metadata, the copies lose it. More importantly, if the input brush was tagged as a stairs/hollow helper output, the arrayed copies lose their helper_type. This may affect later emitter logic that filters by helper_type.
- **Trigger:** `array(ref("stairs1_step_0"), 3, 64, 0, 0)` — the arrayed copies lose the helper_type tag.
- **Impact:** Low — emitter doesn't currently filter by helper_type for emit, but future extensions may.
- **Suggested fix:** Add `helper_type=brush.helper_type, helper_params=dict(brush.helper_params)` to the `Brush(...)` constructor call in `translate_brush` (line 408).

---

### BUG-ME-018: `expand_scatter` uses `time.time()` for non-deterministic seed (low entropy)

- **File:** `scatter.py:413-414`
- **Code:**
  ```python
  import time
  seed = int(time.time())
  ```
- **Description:** `time.time()` returns seconds since epoch (float). Two compiles within the same second get the same seed. Should use `time.time_ns()` for nanosecond precision.
- **Impact:** Two compiles in the same wall-clock second produce identical scatter placements (extremely rare but possible).
- **Suggested fix:** `seed = time.time_ns() & 0xFFFFFFFF` (32-bit mask for `random.Random`).

---

### BUG-ME-019: `is_excluded` recomputes brush AABB on every placement

- **File:** `scatter.py:282-299`
- **Code:**
  ```python
  for brush in brushes:
      if brush.name != ex.volume_name:
          continue
      all_x, all_y, all_z = [], [], []
      for side in brush.sides:
          if not side.plane:
              continue
          for p in [side.plane.p1, side.plane.p2, side.plane.p3]:
              all_x.append(p.x); all_y.append(p.y); all_z.append(p.z)
      if not all_x:
          continue
      if (min(all_x) <= point[0] <= max(all_x) and ...):
          return True
  ```
- **Description:** For each placement candidate, the function iterates all brushes looking for the named volume, then recomputes its AABB from scratch. With N placements and B brushes, this is O(N×B×Sides). Should be cached once per scatter expansion.
- **Impact:** Performance: large maps with many scatters + volume excludes compile slowly.
- **Suggested fix:** Pre-compute a `{brush_name: (min, max)}` dict at the start of `expand_scatter`.

---

### BUG-ME-020: Stratified sampling docstring describes a different algorithm than the implementation

- **File:** `scatter.py:19-23` (module docstring) vs `scatter.py:478-484` (implementation)
- **Code (docstring):**
  ```
  - "stratified": subdivide the surface's UV AABB into a √N × √N grid;
                  place one point per cell with small random jitter.
  ```
- **Code (impl):**
  ```python
  if scatter.sampling == "stratified":
      center_a += rng.uniform(-0.3, 0.3) * cell_size_a
      center_b += rng.uniform(-0.3, 0.3) * cell_size_b
  ```
- **Description:** The docstring claims stratified subdivides into a √N × √N grid (where N is presumably the total desired count). The implementation uses the same `cells_a × cells_b` grid as `uniform` mode, just adding jitter. So `stratified` behaves identically to `uniform` except for jitter — no actual stratification logic.
- **Impact:** Misleading documentation; users expecting true stratified sampling (Bridson-style) get jittered uniform.
- **Suggested fix:** Either implement true stratification (compute target count from density, derive grid as `√N × √N`, place one point per cell with jitter), or update the docstring to say "stratified: same as uniform but with per-cell jitter".

---

### BUG-ME-021: `find_displacement_face` tolerance `0.5` (60°) too loose; inconsistent with scatter/face_ref

- **File:** `displacement.py:407`
- **Code:**
  ```python
  if best_dot < 0.5:
      return None
  return best_side
  ```
- **Description:** `0.5` corresponds to `acos(0.5) = 60°`. So a face whose normal is 60° off the target axis can still be selected. `scatter.py` uses `0.85` (≈31°); `face_ref.py` uses `0.85` (axis) or `cos(1°)` (normal form). Three different tolerances for the same conceptual operation.
- **Impact:** Displacement may attach to a wrong face on a brush whose faces aren't perfectly axis-aligned.
- **Suggested fix:** Standardise on `0.85` (or stricter) across all three modules.

---

### BUG-ME-022: `compute_world_placement` prints warning to stderr instead of returning it

- **File:** `face_ref.py:413-416`
- **Code:**
  ```python
  if abs(dist) > 0.1:
      print(f"place_on: WARNING point ({x:.0f} {y:.0f} {z:.0f}) is "
            f"{dist:.1f} HU off the face plane; clamping.",
            file=sys.stderr)
  ```
- **Description:** The function returns `(world_pos, normal)` but emits warnings via `print(..., file=sys.stderr)`. The caller (emitter.py:562) cannot capture this warning into its warnings list, so it doesn't appear in the compile summary or `--strict` promotion.
- **Impact:** Warnings don't surface in compiler output (only on stderr); `--strict` cannot promote them to errors.
- **Suggested fix:** Add a `warnings: list[str]` parameter or return a 3-tuple `(pos, normal, warnings)`.

---

### BUG-ME-023: `union_brushes` docstring claims containment short-circuit that the implementation lacks

- **File:** `brush_helpers.py:1144-1150`
- **Code:**
  ```python
  def union_brushes(a: Brush, b: Brush) -> list[Brush]:
      """CSG union: combine A and B into a brush group.

      For VMF, this is just [A, B] (VMF doesn't support non-convex brushes).
      If one brush fully contains the other, returns just the containing one.
      """
      return [a, b]
  ```
- **Description:** The docstring promises "If one brush fully contains the other, returns just the containing one." The implementation always returns `[a, b]`. The containment check is unimplemented.
- **Impact:** Misleading documentation; users expecting deduplication get redundant brushes (Hammer handles this fine, but the emitted VMF is larger than necessary).
- **Suggested fix:** Either implement the containment check (using `_brush_to_halfspaces` + HalfspaceIntersection), or remove the misleading sentence from the docstring.

---

## Low Bugs (LOW)

### BUG-ME-024: `scale_brush` scales about world origin — counterintuitive

- **File:** `brush_helpers.py:507-523`
- **Code:**
  ```python
  def scale_brush(brush: Brush, factor: float) -> Brush:
      """Scale a brush by `factor` (uniform). Origin stays at world origin."""
      ...
      Coord(p.p1.x * factor, p.p1.y * factor, p.p1.z * factor),
  ```
- **Description:** Scaling a brush at `(100, 0, 0)` by `factor=2` moves it to `(200, 0, 0)` — the brush is translated as well as resized. Most users expect scaling to keep the brush "in place" (scaling about its centroid or a specified origin). The docstring is honest about the behaviour, but it's a footgun.
- **Impact:** Surprising behaviour; users must wrap with `translate` to compensate.
- **Suggested fix:** Add an optional `origin: Optional[Coord] = None` parameter; if None, use the brush centroid.

---

### BUG-ME-025: `polyhedron` docstring says "limited: only axis-aligned boxes for now" but uses ConvexHull

- **File:** `brush_helpers.py:12` (top docstring) and `brush_helpers.py:526-563`
- **Description:** The module-level docstring at line 12 says `polyhedron(points) — convex hull of points (limited: only axis-aligned boxes for now)`. The actual implementation uses `scipy.spatial.ConvexHull` for general convex hulls. The "limited" note is stale.
- **Impact:** Misleading documentation.
- **Suggested fix:** Update line 12 to: `polyhedron(points) — convex hull of points (uses scipy.spatial.ConvexHull)`.

---

### BUG-ME-026: Top-level docstring lists `subtract`, `rotate` as placeholders — stale

- **File:** `brush_helpers.py:16, 20`
- **Code:**
  ```python
  subtract(a, b)              — CSG subtract (placeholder: returns a only)
  ...
  rotate(brush, axis, angle) — rotate a brush (placeholder: axis-aligned only)
  ```
- **Description:** Both `subtract_brushes` and `rotate_brush` are now fully implemented (per worklog CSG-IMPLEMENTATION). The top docstring is stale.
- **Suggested fix:** Update both lines.

---

### BUG-ME-027: Top docstring omits `polyhedron`, `extrude`, `revolve`, `arch`, `intersect`, `union`, `hull` from the helpers list

- **File:** `brush_helpers.py:7-22`
- **Description:** The docstring lists 12 helpers; the `HELPERS` dict at line 1235 has 18. The 6 missing ones are major features (CSG ops, polyhedron, extrude, revolve, arch).
- **Suggested fix:** Update the docstring to list all 18 helpers, or remove the per-helper comment block (the `HELPERS` dict is the source of truth).

---

### BUG-ME-028: `intersect_brushes` and `hull_brushes` return `Brush` while `subtract_brushes` and `union_brushes` return `list[Brush]`

- **File:** `brush_helpers.py:1122` (`intersect_brushes -> Brush`), `brush_helpers.py:1153` (`hull_brushes -> Brush`), `brush_helpers.py:831` (`subtract_brushes -> list[Brush]`), `brush_helpers.py:1144` (`union_brushes -> list[Brush]`)
- **Description:** All four CSG ops live in the same `HELPERS` dict, but they have inconsistent return types. The parser handles this at `parser.py:769-777` via `isinstance` checks, but the inconsistency is a maintainability hazard.
- **Impact:** Future code touching CSG results must check types; easy to forget.
- **Suggested fix:** Pick one return type (probably `list[Brush]` for uniformity) and wrap single-brush results in a list.

---

### BUG-ME-029: `array_brush` index 0 is identical to the input brush (no offset)

- **File:** `brush_helpers.py:451-461`
- **Code:**
  ```python
  for i in range(int(count)):
      offset_x = dx * i
      ...
      b = translate_brush(brush, offset_x, offset_y, offset_z)
  ```
- **Description:** For `i=0`, offsets are all 0, so the first arrayed brush is a verbatim copy of the input. If the input brush is also emitted (it shouldn't be, since `array` is in the CSG-consumed list per parser.py:748), this would create a duplicate. Even when the input IS consumed, having `i=0` be a no-op copy means the array produces N copies at offsets `0, dx, 2dx, …, (N-1)dx` rather than `dx, 2dx, …, N*dx`. The docstring doesn't specify which behaviour is intended.
- **Impact:** Mild confusion about whether `array(ref("wall"), 5, 64, 0, 0)` produces 5 walls at offsets `0, 64, 128, 192, 256` or `64, 128, 192, 256, 320`.
- **Suggested fix:** Document the behaviour, or change to `offset = dx * (i + 1)` if 1-indexed is intended.

---

### BUG-ME-030: `is_excluded` doesn't handle `op` values other than `>` and `<`

- **File:** `scatter.py:267-276`
- **Code:**
  ```python
  if ex.op == ">" and slope > ex.threshold:
      return True
  if ex.op == "<" and slope < ex.threshold:
      return True
  ```
- **Description:** Only `>` and `<` are supported. If a future parser change allows `>=`, `<=`, or `==`, the exclude silently does nothing.
- **Impact:** Future parser extension would silently break excludes.
- **Suggested fix:** Add an `else` branch logging an unknown operator.

---

### BUG-ME-031: `pick_item` falls back to `items[-1]` on float edge case — biased toward last item

- **File:** `scatter.py:323-324`
- **Code:**
  ```python
  if r < cumulative:
      return it
  ...
  return items[-1]
  ```
- **Description:** If `r == total` exactly (floating-point edge case), the loop falls through and returns `items[-1]`. This biases selection toward the last item, though the probability is vanishingly small (~1 in 2^53).
- **Impact:** Negligible statistical bias.
- **Suggested fix:** None needed; document as "negligible bias on float boundary".

---

### BUG-ME-032: `parse_face_ref` regex for `face(normal ...)` doesn't allow scientific notation

- **File:** `face_ref.py:132`
- **Code:**
  ```python
  m = re.match(r'^face\s*\(\s*normal\s+([\-\d.\s]+)\)$', face_spec, re.IGNORECASE)
  ```
- **Description:** The character class `[\-\d.\s]` allows hyphen, digits, dot, whitespace — but NOT `e` or `E`. So `face(normal 1e-3 0 0)` fails to match. This is rare (most users write `0.001`), but a real limitation.
- **Impact:** Scientific notation in normal-form face refs fails to parse, raising `ValueError`.
- **Suggested fix:** Use a more permissive regex or split on whitespace and try `float()` on each part (which already happens at line 140-144).

---

### BUG-ME-033: `expand_all_scatters` doesn't validate `next_visgroup_id` overflow

- **File:** `scatter.py:566-571`
- **Code:**
  ```python
  next_visgroup_id = 1
  for scatter in m.scatters:
      scatter.visgroup_id = next_visgroup_id
      next_visgroup_id += 1
  ```
- **Description:** Source visgroup IDs are typically stored as 16-bit or 32-bit integers; very large maps could overflow. No upper bound check.
- **Impact:** Theoretical; would only trigger with >32K scatters.
- **Suggested fix:** None needed; document as low-priority.

---

### BUG-ME-034: `compute_plane_normal` (face_ref.py) returns `(0, 0, 1.0)` for degenerate plane — masks errors

- **File:** `face_ref.py:183-184, 192-194`
- **Code:**
  ```python
  if not side.plane:
      return (0.0, 0.0, 1.0)
  ...
  if L < 1e-9:
      return (0.0, 0.0, 1.0)
  ```
- **Description:** For a side with no plane, or a degenerate plane (collinear points), the function silently returns `+Z`. This masks real geometry corruption.
- **Impact:** Degenerate faces silently get `+Z` normal, which may match `top` selectors spuriously.
- **Suggested fix:** Raise `ValueError("degenerate plane on side ...")` or log a warning.

---

### BUG-ME-035: `hsv_to_rgb` is module-level but only used inside `expand_all_scatters`

- **File:** `scatter.py:586-590`
- **Description:** Minor: `hsv_to_rgb` is a private helper that could be nested inside `expand_all_scatters` or moved to a `utils.py`. Not a bug, but adds public surface area to the scatter module.
- **Suggested fix:** Move inside `expand_all_scatters` or rename to `_hsv_to_rgb`.

---

## Dead Code / Unreachable

### DEAD-ME-001: `_HELPER_ALIASES` mapping values are dead (also BUG-ME-007)

- **File:** `face_ref.py:57-65`
- **Code:** See BUG-ME-007.
- **Description:** Values like `"stairs_tread"`, `"csg_cut"` are stored in `FaceRef.value` but never read. Grep confirms no other file references these strings.
- **Suggested fix:** Replace dict with a `set` of keys.

---

### DEAD-ME-002: `extrude` `ax_a, ax_b, ax_c` variables are computed but never read

- **File:** `brush_helpers.py:589-595`
- **Code:**
  ```python
  if direction == "z":
      ax_a, ax_b, ax_c = 0, 1, 2   # profile in XY, extrude along Z
  elif direction == "x":
      ax_a, ax_b, ax_c = 1, 2, 0   # profile in YZ, extrude along X
  elif direction == "y":
      ax_a, ax_b, ax_c = 0, 2, 1   # profile in XZ, extrude along Y
  else:
      raise ValueError(f"unknown direction: {direction}")
  ```
- **Description:** All three variables `ax_a, ax_b, ax_c` are assigned but never used. The actual profile-2D extraction at line 597-605 uses another `if direction == "z" elif "x" elif "y"` chain.
- **Suggested fix:** Delete the dead if-elif block (lines 588-595). The `direction` validation happens later via the actual extraction chain.

---

### DEAD-ME-003: `polyhedron` computes `centroid` but never uses it

- **File:** `brush_helpers.py:547-549`
- **Code:**
  ```python
  # Compute centroid for winding orientation.
  centroid = pts.mean(axis=0)
  ```
- **Description:** The docstring says the centroid is for "winding orientation", but the actual winding logic at line 558-562 just swaps v1 and v2 unconditionally (assuming scipy hulls give outward normals). `centroid` is computed and discarded.
- **Suggested fix:** Delete the centroid computation.

---

### DEAD-ME-004: `_split_brush_by_plane` `centroid_val` / `if abs(centroid_val) < 1e-6: pass`

- **File:** `brush_helpers.py:894-897`
- **Code:**
  ```python
  centroid_val = nx * centroid[0] + ny * centroid[1] + nz * centroid[2] + d
  if abs(centroid_val) < 1e-6:
      # Centroid is ON the plane — ambiguous. Try to determine from vertices.
      pass
  ```
- **Description:** `centroid_val` is computed but only used in a `pass`-bodied `if`. See BUG-ME-009.
- **Suggested fix:** Either implement the disambiguation or delete the dead code.

---

### DEAD-ME-005: `_split_brush_by_plane` imports `linprog` but never uses it

- **File:** `brush_helpers.py:886`
- **Code:**
  ```python
  from scipy.optimize import linprog
  ```
- **Description:** `linprog` is only used in `_halfspaces_to_brush` (line 981, 990). `_split_brush_by_plane` imports it at line 886 but never calls it. The import is at function scope, so it's evaluated every call (minor perf hit) but otherwise unused.
- **Suggested fix:** Delete the import from `_split_brush_by_plane`.

---

### DEAD-ME-006: `displacement.py` imports `Coord`, `DisplacementPaint`, `Plane` but never uses them

- **File:** `displacement.py:31`
- **Code:**
  ```python
  from ast_nodes import (
      Brush, Coord, Displacement, DisplacementPaint, Plane, Side,
  )
  ```
- **Description:** Grep confirms `Coord`, `DisplacementPaint`, and `Plane` are never referenced in `displacement.py`. They're imported "just in case".
- **Suggested fix:** Trim to `from ast_nodes import Brush, Displacement, Side`.

---

### DEAD-ME-007: `compute_distance_grid` / `compute_alpha_grid` early-return for empty paints is redundant

- **File:** `displacement.py:119-120`
- **Code:**
  ```python
  if not disp.paints:
      return grid
  ```
- **Description:** If `disp.paints` is empty, the inner `for paint in disp.paints` loop wouldn't execute, and the grid (already initialized to zeros) would be returned anyway. The early return is a micro-optimization that adds 2 lines for negligible speedup.
- **Suggested fix:** Optional — can keep for clarity or remove for brevity.

---

### DEAD-ME-008: `scatter.py` line-281 local `from ast_nodes import Brush` is redundant

- **File:** `scatter.py:281`
- **Code:**
  ```python
  elif ex.kind == "volume":
      if brushes is None:
          continue
      from ast_nodes import Brush
      for brush in brushes:
  ```
- **Description:** `Brush` is already imported at the top of the file (line 36-39: `from ast_nodes import (Brush, Coord, Entity, KeyValue, MapFile, Plane, Scatter, ScatterExclude, ScatterItem, Side,)`). The local import at line 281 is dead.
- **Suggested fix:** Delete the local import.

---

### DEAD-ME-009: `compute_world_placement` redundant `import math`

- **File:** `face_ref.py:403`
- **Code:**
  ```python
  def compute_world_placement(...):
      import math
      import sys
      normal = compute_plane_normal(side)
  ```
- **Description:** `math` is already imported at the top of `face_ref.py` (line 22). The local import is redundant. `sys` is needed for `file=sys.stderr`.
- **Suggested fix:** Delete `import math`; keep `import sys` (or move to top).

---

### DEAD-ME-010: `normals_grid` list built in `generate_dispinfo` but never used

- **File:** `displacement.py:244-247`
- **Code:**
  ```python
  if disp.normals_rows:
      normals_grid = [[float(x) for x in row.split()] for row in disp.normals_rows]
  else:
      normals_grid = [[normal_vec[0], normal_vec[1], normal_vec[2]] for _ in range(grid_n * grid_n)]
  ```
- **Description:** `normals_grid` is built (parsing user input or generating defaults) but never accessed later. The actual `normals` block emission (lines 261-269) iterates `disp.normals_rows` directly (user-provided) or rebuilds the row from `normal_vec` (default). `normals_grid` is wasted work.
- **Suggested fix:** Delete the `normals_grid` construction; the emission code doesn't need it.

---

### DEAD-ME-011: `TODO` comment in `parser.py:844` for `align=fit` — already implemented in emitter

- **File:** `parser.py:844`
- **Code:**
  ```python
  # TODO: apply align=fit (Phase 4 texture alignment)
  ```
- **Description:** Per worklog (BATCH 2 + 4), `align=fit` is implemented in `emitter.py:compute_fit_axes()` (around line 240). The TODO in parser.py is stale. (Note: this file is outside the assigned slice, but the TODO was found while grepping.)
- **Suggested fix:** Remove the TODO comment.

---

## Bloat / Duplication

### BLOAT-ME-001: `_AXIS_ALIASES` / `_FACE_SELECTORS` / `_FACE_SELECTORS_AXIS` defined three times

- **Files:** `face_ref.py:35-51`, `scatter.py:48-64`, `displacement.py:346-353`
- **Description:** The same axis-alias → normal-direction mapping is duplicated across all three files. Changes to one (e.g., adding `up`/`down` aliases) must be made in three places.
- **Suggested fix:** Define once in `face_ref.py` (the canonical midend module) and import from there.

---

### BLOAT-ME-002: `compute_plane_normal` defined three times with subtly different semantics

- **Files:** `face_ref.py:176-195` (returns OUTWARD normal), `scatter.py:87-101` (returns INWARD normal; caller negates), `displacement.py:391-401` (inline; returns OUTWARD)
- **Description:** Three near-identical copies of the same geometric computation. The `face_ref.py` version negates; the `scatter.py` version does not. This inconsistency is the root cause of BUG-ME-003 and BUG-ME-008.
- **Suggested fix:** Move to a shared `geometry_utils.py` with one canonical version returning the geometric normal (no negation); let callers negate as needed.

---

### BLOAT-ME-003: `find_face` / `find_displacement_face` / `resolve_face_ref` axis-kind logic triplicated

- **Files:** `scatter.py:104-148`, `displacement.py:356-409`, `face_ref.py:229-250`
- **Description:** All three implement "find side of brush whose normal best matches target" with the same centroid-dot-product logic. Different tolerances (0.85, 0.5, 0.85), different return types, different brush-name lookup strategies.
- **Suggested fix:** Factor into a single `find_side_by_normal(brush, target_normal, tolerance=0.85)` in `face_ref.py` (or shared utils).

---

### BLOAT-ME-004: `compute_face_aabb` / `compute_face_aabb_2d` duplicated

- **Files:** `scatter.py:155-222` (returns `FaceAABB` dataclass), `displacement.py:64-97` (returns tuple), `face_ref.py:337-384` (inline in `compute_uv_placement`)
- **Description:** Three copies of "project face onto dominant plane, get min/max". The scatter version uses a dataclass; the displacement version returns a tuple; the face_ref version is inline.
- **Suggested fix:** Factor into one helper returning a structured result.

---

### BLOAT-ME-005: `_halfspaces_to_brush` and `hull_brushes` duplicate the "find 3 vertices on plane" loop

- **Files:** `brush_helpers.py:1042-1081` (`_halfspaces_to_brush`), `brush_helpers.py:1197-1225` (`hull_brushes`)
- **Description:** Both functions implement the same logic: for each unique plane equation, find 3 non-collinear vertices that lie on (or closest to) the plane. The code is ~40 lines duplicated.
- **Suggested fix:** Extract to `_find_plane_points(eq, hull_verts)` returning a 3-tuple of np.arrays.

---

### BLOAT-ME-006: `generate_dispinfo` is 130 lines — over the 80-line guideline

- **File:** `displacement.py:209-339`
- **Description:** One function builds 7 sub-blocks (normals, distances, offsets, offset_normals, alphas, triangle_tags, allowed_verts) inline. Each sub-block is ~10-15 lines.
- **Suggested fix:** Extract per-sub-block helpers: `_emit_normals_block(disp, grid_n, normal_vec)`, `_emit_distances_block(disp, grid_n, distances_grid)`, etc.

---

### BLOAT-ME-007: `wedge` function has 4 nearly-identical direction branches (~70 lines total)

- **File:** `brush_helpers.py:162-236`
- **Description:** Each of `direction="n"`, `"s"`, `"e"`, `"w"` builds 6 sides with similar structure. The 4 branches could share a parametric core (e.g., rotate a canonical "north" wedge by 0°/90°/180°/270° around Z).
- **Suggested fix:** Implement canonical wedge for `"n"` and rotate for other directions using `rotate_brush`.

---

### BLOAT-ME-008: `stairs` direction branches duplicate box construction

- **File:** `brush_helpers.py:314-352`
- **Description:** Each of `"n"`, `"s"`, `"e"`, `"w"` computes `x1, x2, y1, y2, z1, z2` with mirrored formulas. Could be unified by parameterising along an "axis" and "sign".
- **Suggested fix:** Compute in a canonical frame and rotate.

---

### BLOAT-ME-009: CSG `intersect_brushes` is 8 lines; `hull_brushes` is 80 lines; `subtract_brushes` is 35 lines — wildly different sizes for sibling functions

- **Files:** `brush_helpers.py:1122-1141`, `brush_helpers.py:1153-1230`, `brush_helpers.py:831-866`
- **Description:** `intersect` reuses `_halfspaces_to_brush` (concise). `hull` duplicates much of that logic. `subtract` calls `_split_brush_by_plane` which is 50+ lines.
- **Suggested fix:** Refactor `hull_brushes` to use `_halfspaces_to_brush` (or a shared `_hull_equations_to_sides` helper) to halve its size.

---

## Inconsistencies

### INCON-ME-001: CSG ops return inconsistent types (`Brush` vs `list[Brush]`)

- **File:** `brush_helpers.py` (see BUG-ME-028)
- **Description:** `intersect_brushes -> Brush`, `hull_brushes -> Brush`, but `subtract_brushes -> list[Brush]`, `union_brushes -> list[Brush]`.
- **Suggested fix:** Standardise on `list[Brush]`.

---

### INCON-ME-002: Normal-facing conventions differ across modules

- **Files:** `face_ref.py:195` (returns outward), `scatter.py:101` (returns inward), `displacement.py:401` (returns outward via inline negation)
- **Description:** `face_ref.compute_plane_normal` negates to give outward; `scatter.compute_plane_normal` does NOT negate (caller negates). Same name, different semantics.
- **Suggested fix:** Rename to `compute_inward_normal` / `compute_outward_normal` or unify.

---

### INCON-ME-003: Three different tolerance thresholds for face-normal matching

- **Files:** `scatter.py:106` (`0.15` → `0.85` dot threshold, ≈31°), `face_ref.py:243` (`0.85` dot, ≈31°), `displacement.py:407` (`0.5` dot, 60°)
- **Description:** Same conceptual operation (match face by normal) with three different tolerances.
- **Suggested fix:** Define `TOLERANCE_FACE_MATCH = 0.85` constant in a shared module.

---

### INCON-ME-004: Naming: `parse_face_ref` exists in both `scatter.py:67` and `face_ref.py:72` with different signatures

- **Files:** `scatter.py:67-84` (returns `(brush_name, target_normal)` tuple), `face_ref.py:72-169` (returns `FaceRef` AST node)
- **Description:** Two functions with the same name in different modules, doing similar things with different return types. `scatter.py` should use the `face_ref.py` version (per v3 audit G5).
- **Suggested fix:** Replace `scatter.parse_face_ref` with calls to `face_ref.parse_face_ref`.

---

### INCON-ME-005: Brush name lookup is single-brush in `find_brush_by_name`, multi-brush in `resolve_face_ref` alias branch

- **Files:** `face_ref.py:198-203` (returns first matching brush), `face_ref.py:311-314` (iterates ALL brushes for tagged sides)
- **Description:** `find_brush_by_name` returns the first brush with the matching name. The alias branch in `resolve_face_ref` ignores the brush name entirely. So `wall1.treads` and `wall2.treads` would return the same list of tagged sides.
- **Suggested fix:** Apply the same name-filtering strategy (see BUG-ME-006).

---

### INCON-ME-006: `Side._helper_alias` is dynamically added, not declared in the dataclass

- **Files:** `ast_nodes.py:27-37` (Side dataclass — no `_helper_alias` field), `brush_helpers.py:347-350` (sets `step_sides[0]._helper_alias = "treads"`), `face_ref.py:313` (checks `hasattr(side, '_helper_alias')`)
- **Description:** `Side` is a `@dataclass` without a `_helper_alias` field. The stairs helper dynamically adds the attribute via assignment. Python allows this, but it's fragile (typos in the attribute name silently don't match), breaks dataclass `__eq__`/`__repr__`, and confuses type checkers.
- **Suggested fix:** Add `helper_alias: Optional[str] = None` to the `Side` dataclass; use `side.helper_alias` directly.

---

### INCON-ME-007: `Side._displacement` is dynamically added, not declared

- **Files:** `ast_nodes.py:37` (Side has `dispinfo: Optional[dict] = None`), `emitter.py:363` (sets `target_side._displacement = disp`), `emitter.py:327` (checks `hasattr(side, '_displacement')`)
- **Description:** Similar to INCON-ME-006: the emitter uses `_displacement` (with underscore prefix) instead of the declared `dispinfo` field. Two parallel attributes for the same concept.
- **Suggested fix:** Use `side.dispinfo = disp` (the declared field); remove `_displacement` usage.

---

### INCON-ME-008: `expand_scatter` returns `([], warnings)` on error but `([entity1, ...], warnings)` on success — first element is sometimes empty list, sometimes list of entities

- **File:** `scatter.py:377-548`
- **Description:** Minor: the return type is always `(list[Entity], list[str])`, but early-return paths return `[], warnings` while the success path returns `entities, warnings`. Consistent enough; just noting the early-return pattern.
- **Suggested fix:** None needed (this is idiomatic Python).

---

## Spec/Implementation Mismatches

### MISMATCH-ME-001: MAPDSL_GUIDE.md §7 says `power = 3` default, code agrees — but guide says `9×9 grid` which is power=3, contradicting the task brief's "9×9 grid (power=2)"

- **Files:** `MAPDSL_GUIDE.md:281` ("power = 3 (default 3 = 9×9 grid)"), `displacement.py:39-41` (`grid_size(power) = 2^power + 1`, so power=3 → 9×9), task brief ("9×9 grid (power=2) or 17×17 (power=3)")
- **Description:** The task brief says power=2 gives 9×9 and power=3 gives 17×17, which is OFF BY ONE. The actual code (and Source convention, and the guide) correctly gives power=2 → 5×5, power=3 → 9×9, power=4 → 17×17.
- **Impact:** The task brief's "9×9 (power=2)" is wrong; the code is correct. No action needed on the code; flag for the task brief.
- **Suggested fix:** None (code is correct). Update the task brief.

---

### MISMATCH-ME-002: `MAPDSL_GUIDE.md` §8 claims all 6 face-ref forms work; only axis-alias works end-to-end (per v3 audit)

- **Files:** `MAPDSL_GUIDE.md:299-306` (table of 6 forms), `face_ref.py:72-169` (parses all 4 kinds), `scatter.py:67-84` (only supports axis-alias)
- **Description:** The guide's table lists axis-alias, signed, compass, index, normal, helper-alias as all supported. Per audit v3 (and confirmed in this audit), `scatter.py`'s local `parse_face_ref` only supports axis-alias. The general `face_ref.parse_face_ref` supports all 4 kinds, but `scatter` doesn't use it.
- **Suggested fix:** Either replace `scatter.parse_face_ref` with `face_ref.parse_face_ref` (per v3 G5), or document the limitation in §19 Known Limitations.

---

### MISMATCH-ME-003: `MAPDSL_GUIDE.md` §7 says displacement `face = top` is the only documented selector — but `displacement.py` supports 12 axis-aliases + numeric index

- **Files:** `MAPDSL_GUIDE.md:280` (`face = top`), `displacement.py:346-353` (12 axis-aliases), `displacement.py:370-376` (numeric index)
- **Description:** The guide only shows `face = top` in examples. The implementation supports `top`, `bottom`, `+x`, `-x`, `+y`, `-y`, `+z`, `-z`, `east`, `west`, `north`, `south`, AND numeric `"0"`, `"1"`, etc. But per BUG-ME-001 and BUG-ME-002, only `top` (and other `+Z` faces) actually work correctly — non-`+Z` faces produce wrong normals and wrong startposition.
- **Suggested fix:** Either fix BUG-ME-001/002 to make all selectors work, or document in §19 that only `top` is fully supported.

---

### MISMATCH-ME-004: `MAPDSL_GUIDE.md` §6 says stratified sampling subdivides into √N × √N grid; code doesn't (see BUG-ME-020)

- **Files:** `MAPDSL_GUIDE.md` (scatter §6 doesn't elaborate on stratified), `scatter.py:19-23` (module docstring), `scatter.py:478-484` (impl)
- **Description:** Module docstring claims √N × √N grid; impl uses `cells_a × cells_b` (same as uniform). Same as BUG-ME-020.
- **Suggested fix:** Implement true stratification or fix the docstring.

---

### MISMATCH-ME-005: `MAPDSL_GUIDE.md` §19 says "Poisson disk sampling: Not implemented"; module docstring says "not implemented in this MVP" — consistent, but `Scatter.min_distance` field exists unused

- **Files:** `MAPDSL_GUIDE.md:587`, `scatter.py:25-27`, `ast_nodes.py:335` (`min_distance: Optional[float] = None`)
- **Description:** `Scatter.min_distance` is declared in the AST and accepted by the parser (presumably), but `expand_scatter` never reads it. The docstrings correctly note poisson_disk is unimplemented. Just a dangling field.
- **Suggested fix:** Add a warning if `scatter.min_distance is not None and scatter.sampling != "poisson_disk"` (when poisson is implemented).

---

### MISMATCH-ME-006: `MAPDSL_GUIDE.md` §5 says "intersect(A, B) → 1 brush"; `intersect_brushes` returns `Brush` or `None` — but parser wraps in `[result]` for uniformity

- **Files:** `MAPDSL_GUIDE.md:230`, `brush_helpers.py:1122-1141`, `parser.py:769-777`
- **Description:** Guide says "1 brush". `intersect_brushes` returns `Brush | None`. Parser wraps single `Brush` in `[result]` (parser.py:775). So the parser-level contract is `list[Brush]` (with 0 or 1 element), but the helper-level contract is `Brush | None`. Inconsistent.
- **Suggested fix:** Make `intersect_brushes` return `list[Brush]` (empty list instead of None).

---

## Maintainability Issues

### MAINT-ME-001: Magic number `0.85` for face-match tolerance used in 2 places without explanation

- **Files:** `scatter.py:146` (via `1.0 - 0.15`), `face_ref.py:243`
- **Description:** `0.85` corresponds to `acos(0.85) ≈ 31.8°`. No comment explains why this value was chosen.
- **Suggested fix:** Define `TOLERANCE_FACE_MATCH = 0.85  # ~31° — allows slight axis misalignment` constant.

---

### MAINT-ME-002: Magic number `9` for `triangle_tags` block

- **File:** `displacement.py:327`
- **Code:**
  ```python
  row_str = " ".join("9" for _ in range(2 * (grid_n - 1)))
  ```
- **Description:** The value `9` is a Source displacement triangle_tag flag (walkable + flat, per Source SDK). No comment explains this.
- **Suggested fix:** `TRIANGLE_TAG_WALKABLE_FLAT = "9"  # Source: walkable + flat terrain`

---

### MAINT-ME-003: Magic number `47` for visgroup hue rotation

- **File:** `scatter.py:577`
- **Code:**
  ```python
  hue = (scatter.visgroup_id * 47) % 360
  ```
- **Description:** `47` is a prime, ensuring successive visgroups get distinct hues. No comment explains this.
- **Suggested fix:** `HUE_STEP = 47  # prime — ensures distinct hues for sequential visgroups`

---

### MAINT-ME-004: Magic number `0.03125` not found — but `1.0 - 0.15 = 0.85` and `0.1` (face-plane tolerance) are unexplained

- **File:** `face_ref.py:413` (`if abs(dist) > 0.1:`)
- **Description:** `0.1` HU tolerance for "point is off the face plane" — why 0.1 HU? No rationale.
- **Suggested fix:** Define `PLANE_TOLERANCE_HU = 0.1  # 0.1 HU — sub-grid snap tolerance`.

---

### MAINT-ME-005: `make_box_sides` winding pattern duplicated as comments in `stairs`

- **Files:** `brush_helpers.py:47-60` (the make_box_sides winding), `brush_helpers.py:309-310` (comment in stairs: "make_box_sides order: 0=TOP(+Z), 1=BOTTOM(-Z), 2=WEST(-X), 3=EAST(+X), 4=NORTH(+Y), 5=SOUTH(-Y)")
- **Description:** The face-index ordering of `make_box_sides` is encoded as a comment in `stairs`. If `make_box_sides` ever reorders, the stairs tagging breaks silently.
- **Suggested fix:** Define named constants `IDX_TOP = 0`, `IDX_BOTTOM = 1`, etc., in `brush_helpers.py` and use them in both `make_box_sides` and `stairs`.

---

### MAINT-ME-006: `SKYBOX_DEFAULT_MARGIN = 512` is a magic number in `brush_helpers.py`

- **File:** `brush_helpers.py:80`
- **Code:**
  ```python
  SKYBOX_DEFAULT_MARGIN = 512   # HU gap between map geometry and skybox walls
  ```
- **Description:** At least this one has a comment. But the value `512` should also be in the MAPDSL_GUIDE.md (it is: `skybox_margin = 384 # Gap (default 512)` — guide says default 512, code agrees).
- **Suggested fix:** None — already documented.

---

### MAINT-ME-007: `_brush_registry` is a parser-instance attribute, but `brush_helpers.py` helpers tag sides with `_helper_alias` for later lookup — tight coupling

- **Files:** `parser.py:34` (`self._brush_registry`), `brush_helpers.py:347-350` (sets `_helper_alias`), `face_ref.py:311-314` (reads `_helper_alias`)
- **Description:** The `stairs` helper (in `brush_helpers.py`) sets a private attribute (`_helper_alias`) on Side objects that's later read by `face_ref.resolve_face_ref`. This couples the geometry helper to the face-ref resolver via an undocumented attribute.
- **Suggested fix:** Document the contract in a comment, or move the tagging into the parser (which knows about helper-alias semantics).

---

### MAINT-ME-008: `compute_face_corners` parallelogram completion assumes specific point ordering

- **File:** `displacement.py:44-61`
- **Code:**
  ```python
  p4 = (p1[0] + p3[0] - p2[0],
        p1[1] + p3[1] - p2[1],
        p1[2] + p3[2] - p2[2])
  ```
- **Description:** The 4th corner is computed as `p1 + p3 - p2`. This is correct ONLY if `p2` is the diagonal opposite of `p4`. For box-based faces (which is all the MVP supports), this holds. For arbitrary 3-point plane definitions (e.g., from `polyhedron` or `hull_brushes`), the assumption may fail.
- **Suggested fix:** Document the assumption ("assumes p1, p2, p3 are 3 corners of an axis-aligned rectangle, with p2 being the diagonal opposite of the missing corner").

---

### MAINT-ME-009: `expand_scatter` is 175 lines — should be split into stages

- **File:** `scatter.py:377-548`
- **Description:** One function does: validate, resolve seed, resolve surface, compute AABB, slope-exclude, build grid, generate placements, convert to world, exclude per-point, pick item, sample rotations, apply offset, build entity. Each stage is 10-30 lines.
- **Suggested fix:** Extract `_resolve_surface`, `_generate_placements`, `_build_entity_for_placement` helpers.

---

## Appendix: Full file-by-file notes

### brush_helpers.py (1258 LOC)

**Strengths:**
- Clean separation between shape generators (return `list[Side]`), transforms (return `Brush`), and CSG ops (mixed — see INCON-ME-001).
- `make_side` / `make_box_sides` are well-named building blocks reused throughout.
- CSG implementation follows the csg_research.md plan (split-and-commit for subtract, half-space union for intersect, ConvexHull for hull).
- `_brush_to_halfspaces` correctly auto-orients normals via the centroid, masking winding inconsistencies in helpers.

**Weaknesses:**
- Stale top docstring (BUG-ME-025, BUG-ME-026, BUG-ME-027).
- Winding inconsistencies in `wedge` direction="n" (BUG-ME-008) and `cylinder` axis="x"/"y" caps (BUG-ME-003).
- Dead variables (`ax_a, ax_b, ax_c` in extrude, `centroid` in polyhedron).
- Duplicate "find 3 vertices on plane" logic between `_halfspaces_to_brush` and `hull_brushes`.
- `_split_brush_by_plane` has dead code (BUG-ME-009, DEAD-ME-004, DEAD-ME-005).
- `scale_brush` scales about world origin (BUG-ME-024) — counterintuitive.
- `union_brushes` docstring promises containment check that's unimplemented (BUG-ME-023).

### scatter.py (590 LOC)

**Strengths:**
- Clean dataclass-based design (`FaceAABB`, `ScatterItem`, etc.).
- Good warning system — returns `(entities, warnings)` tuple.
- Deterministic seed handling with fallback warning.
- Visgroup color assignment via HSV rotation.

**Weaknesses:**
- Local `parse_face_ref` only supports axis-alias (should use `face_ref.parse_face_ref` — MISMATCH-ME-002, INCON-ME-004).
- `find_face` tolerance `0.15` too loose and inconsistent with displacement (BUG-ME-010, INCON-ME-003).
- Stratified sampling docstring describes a different algorithm (BUG-ME-020).
- `angles_from_normal_yaw` mishandles `-Z` faces (BUG-ME-015).
- `is_excluded` recomputes AABB per placement (BUG-ME-019).
- Dead local `from ast_nodes import Brush` (DEAD-ME-008).
- `expand_scatter` is 175 lines (MAINT-ME-009).

### displacement.py (409 LOC)

**Strengths:**
- Clear grid generation (`grid_size`, `compute_face_corners`).
- Falloff modes (constant/linear/quadratic/smooth) well-implemented.
- User-provided rows override auto-generated grids (lines 225-235).
- Module docstring documents the 7 dispinfo sub-blocks.

**Weaknesses:**
- `generate_dispinfo` hard-codes `+fixed_axis` for normals — wrong for `bottom`/`west`/`south`/`-x`/`-y`/`-z` (BUG-ME-001, HIGH).
- `startposition` emitted in `(a, b, fixed)` order — wrong for non-`+Z` faces (BUG-ME-002, HIGH).
- `triangle_tags` emits one extra row (BUG-ME-013).
- `compute_alpha_grid` truncates instead of rounding (BUG-ME-012).
- `compute_distance_grid` is additive — surprising (BUG-ME-011).
- `find_displacement_face` tolerance `0.5` too loose (BUG-ME-021).
- Dead imports `Coord`, `DisplacementPaint`, `Plane` (DEAD-ME-006).
- Dead `normals_grid` variable (DEAD-ME-010).
- `generate_dispinfo` is 130 lines (BLOAT-ME-006).
- Duplicate axis-alias map (BLOAT-ME-001) and AABB computation (BLOAT-ME-004).

### face_ref.py (464 LOC)

**Strengths:**
- Clean `FaceRef` AST node with `kind`/`value`/`is_list`.
- All 4 face-ref forms parse correctly (axis, index, normal, alias).
- Tolerance for normal-form is strict (`cos(1°)` ≈ 1°).
- Three placement computations (uv/world/bary) are separate functions.
- Helper-alias resolution searches tagged sides (per worklog B9 fix).

**Weaknesses:**
- `normal_to_angles` returns `pitch=-90°` for `+Z` (BUG-ME-004, HIGH).
- `compute_bary_placement` doesn't validate `c1+c2+c3=1.0` (BUG-ME-005, HIGH).
- Helper-alias search ignores brush_name (BUG-ME-006, HIGH).
- `_HELPER_ALIASES` values are dead (BUG-ME-007, DEAD-ME-001).
- `compute_world_placement` prints to stderr instead of returning warnings (BUG-ME-022).
- Three duplicated maps/functions across scatter/face_ref/displacement (BLOAT-ME-001 to BLOAT-ME-004).
- Redundant `import math` (DEAD-ME-009).
- `compute_plane_normal` silently returns `+Z` for degenerate planes (BUG-ME-034).

---

## Recommended Fix Priority

1. **BUG-ME-001** + **BUG-ME-002** (displacement normals + startposition) — breaks all non-`+Z` displacements.
2. **BUG-ME-004** (`normal_to_angles` for `+Z`) — breaks `align to normal` on floors (most common use case).
3. **BUG-ME-005** (bary validation) — silent wrong placements.
4. **BUG-ME-006** (helper-alias scope leak) — `stairs1.treads` returns other stairs' treads.
5. **BUG-ME-003** + **BUG-ME-008** (cylinder/wedge winding) — latent, but breaks face_ref on those shapes.
6. **INCON-ME-006** + **INCON-ME-007** (`_helper_alias` / `_displacement` as dynamic attrs) — fragile, should be dataclass fields.
7. **BLOAT-ME-001** to **BLOAT-ME-004** (triplicated maps/functions) — refactor for maintainability.
8. **BUG-ME-020** (stratified sampling) — misleading docs.
9. **DEAD-ME-010** (`normals_grid` dead variable) — quick win.
10. **BUG-ME-007** (`_HELPER_ALIASES` dead values) — quick win.

---

**End of report.**
