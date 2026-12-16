#!/usr/bin/env python3
"""MapDSL Face Reference system — Phase 5 §14.

Resolves face references like `wall1.top`, `wall1.face[2]`, `wall1.face(normal 0 0 1)`,
and `stairs1.treads` to integer `side.id` values that VMF entity KVs require.

Per spec §14.3, face-ref resolution happens in three stages:
  1. Parse-time: store the reference as a `(brush_name, face_spec)` token.
  2. Semantic analysis: walk the AST, look up the brush, resolve face_spec.
  3. Emit-time: substitute the resolved `side_id` integers into VMF KVs.

This module implements stages 2-3. Stage 1 is in parser.py.

Face reference forms (spec §14.2):
  - axis-alias:   `wall1.top`, `wall1.+x`, `wall1.north` (resolves to single face)
  - index:        `wall1.face[2]` (resolves to single face)
  - normal:       `wall1.face(normal 0 0 1)` (resolves to single face)
  - helper-alias: `stairs1.treads` (resolves to LIST of faces)
"""
from __future__ import annotations

import math
import re
from typing import Optional

from mapdsl.frontend.ast_nodes import Brush, FaceRef, Side


# ---------------------------------------------------------------------------
# Axis-alias → target-normal mapping (spec §14.2)
# ---------------------------------------------------------------------------

# Map face selector names to canonical axis directions.
# Source convention: normal points OUTWARD from the brush.
# Shared via map_utils.AXIS_ALIASES to avoid triplication.
from mapdsl.midend.map_utils import AXIS_ALIASES as _AXIS_ALIASES


# Helper-aliases (spec §14.5) — return LISTS of faces.
# These are the named aliases for multi-brush helpers. The VALUE is just
# a documentation string describing what the alias resolves to; it is not
# read at runtime (the lookup uses the KEY as the side tag).
# The keys match the `_helper_alias` strings set by brush_helpers.py.
_HELPER_ALIASES = {
    "treads": "stairs_tread",   # top faces of stair steps
    "risers": "stairs_riser",   # front faces of stair steps
    "sides":  "stairs_side",    # left/right caps of stair steps
    "cut":    "csg_cut",        # CSG subtract output
    "shell":  "csg_shell",     # CSG intersect/hull output
    "inner":  "hollow_inner",  # inner faces of hollow()
    "outer":  "hollow_outer",  # outer faces of hollow()
}


# ---------------------------------------------------------------------------
# FaceRef parsing — string → FaceRef AST node
# ---------------------------------------------------------------------------

def parse_face_ref(ref: str, line: int = 0) -> FaceRef:
    """Parse a face-reference string into a FaceRef AST node.

    Accepted forms (spec §14.2):
      - "wall1.top"          → axis-alias
      - "wall1.+x"           → axis-alias (signed form)
      - "wall1.north"        → axis-alias (compass form)
      - "wall1.face[2]"      → index
      - "wall1.face(normal 0 0 1)" → normal form

    For the MVP, helper-aliases ("stairs1.treads") are accepted syntactically
    but resolve to an empty list (no stairs/arch/hollow multi-brush helpers
    are integrated yet — they need to tag their emitted sides).

    Args:
        ref: the face-reference string.
        line: source line number (for error messages).

    Returns:
        FaceRef AST node.

    Raises:
        ValueError: if the syntax is malformed or unknown.
    """
    if "." not in ref:
        raise ValueError(
            f"face reference must be 'brush_name.face', got {ref!r}"
        )
    brush_name, _, face_spec = ref.rpartition(".")
    if not brush_name or not face_spec:
        raise ValueError(
            f"face reference must be 'brush_name.face', got {ref!r}"
        )
    face_spec_lower = face_spec.lower()

    # Form 4: helper-alias (treads/risers/cut/shell/inner/outer/sides)
    if face_spec_lower in _HELPER_ALIASES:
        return FaceRef(
            brush_name=brush_name,
            kind="alias",
            value=face_spec_lower,
            is_list=True,
            source_text=ref,
            line=line,
        )

    # Form 2: index — "face[N]"
    m = re.match(r'^face\[(\d+)\]$', face_spec, re.IGNORECASE)
    if m:
        idx = int(m.group(1))
        return FaceRef(
            brush_name=brush_name,
            kind="index",
            value=idx,
            is_list=False,
            source_text=ref,
            line=line,
        )

    # Form 3: normal — "normal 0 0 1" wrapped in parens, prefixed by "face"
    m = re.match(r'^face\s*\(\s*normal\s+([\-\d.\s]+)\)$', face_spec, re.IGNORECASE)
    if m:
        parts = m.group(1).split()
        if len(parts) != 3:
            raise ValueError(
                f"normal-form face ref must have 3 components, got {ref!r}"
            )
        try:
            normal = tuple(float(x) for x in parts)
        except ValueError:
            raise ValueError(
                f"normal-form face ref has non-numeric components: {ref!r}"
            )
        return FaceRef(
            brush_name=brush_name,
            kind="normal",
            value=normal,
            is_list=False,
            source_text=ref,
            line=line,
        )

    # Form 1: axis-alias
    if face_spec_lower in _AXIS_ALIASES:
        return FaceRef(
            brush_name=brush_name,
            kind="axis",
            value=_AXIS_ALIASES[face_spec_lower],
            is_list=False,
            source_text=ref,
            line=line,
        )

    raise ValueError(
        f"unknown face specifier {face_spec!r} in {ref!r}; "
        f"valid: axis-alias (top/+x/etc.), face[N], face(normal X Y Z), "
        f"helper-alias (treads/risers/etc.)"
    )


# ---------------------------------------------------------------------------
# Face finding — given a brush + FaceRef, find the matching Side(s)
# ---------------------------------------------------------------------------

def compute_plane_normal(side: Side) -> tuple[float, float, float]:
    """Compute the (normalized) outward normal of a Side's plane.

    Source/MapDSL convention: plane points are wound such that the
    computed normal points INWARD (toward brush center). So the OUTWARD
    normal is the negation.
    """
    if not side.plane:
        return (0.0, 0.0, 1.0)
    from mapdsl.midend.map_utils import compute_plane_normal as _cpn
    nx, ny, nz = _cpn(side.plane.p1, side.plane.p2, side.plane.p3)
    L = math.sqrt(nx * nx + ny * ny + nz * nz)
    if L < 1e-9:
        # BUG-ME-014: previously silently returned (0, 0, 1.0) which
        # masked degenerate geometry (3 collinear points, which should
        # never happen for valid brushes). Now log a warning to stderr
        # so the user knows a face is degenerate. The +Z fallback is
        # kept for backward-compat (callers expect a unit-length normal).
        import sys
        print(f"face_ref: WARNING degenerate plane on side "
              f"(p1={side.plane.p1}, p2={side.plane.p2}, p3={side.plane.p3}) "
              f"— cross product magnitude {L:.2e} < 1e-9, returning +Z fallback.",
              file=sys.stderr)
        return (0.0, 0.0, 1.0)
    # Negate to make it outward-facing (MapDSL convention is inward).
    return (-nx / L, -ny / L, -nz / L)


def find_brush_by_name(brushes: list[Brush], name: str) -> Optional[Brush]:
    """Find the first brush with the given name (or None)."""
    for b in brushes:
        if b.name == name:
            return b
    return None


def resolve_face_ref(ref: FaceRef, brushes: list[Brush]
                      ) -> tuple[Optional[Side], list[Side], list[str]]:
    """Resolve a FaceRef to either a single Side or a list of Sides.

    Args:
        ref: the FaceRef to resolve.
        brushes: list of all brushes (for name lookup).

    Returns:
        (single_face, list_faces, warnings):
          - single_face: the resolved Side (or None if list-returning or not found)
          - list_faces: list of resolved Sides (for helper-aliases)
          - warnings: list of human-readable warning strings
    """
    warnings: list[str] = []
    # BUG-ME-006: alias-kind face-refs (like "stairs1.treads") should NOT
    # require a brush named exactly "stairs1" to exist — the actual brushes
    # are named with a group prefix (e.g. "stairs1_step_0"). Defer to the
    # alias branch below which uses the prefix filter.
    if ref.kind != "alias":
        brush = find_brush_by_name(brushes, ref.brush_name)
        if brush is None:
            warnings.append(
                f"face reference {ref.source_text!r} at line {ref.line}: "
                f"brush {ref.brush_name!r} is not defined."
            )
            return None, [], warnings

    if ref.kind == "axis":
        # Find the side whose outward normal best matches the target.
        target = ref.value
        best_side = None
        best_dot = -2.0
        for side in brush.sides:
            if not side.plane:
                continue
            n_out = compute_plane_normal(side)
            d = (n_out[0] * target[0] + n_out[1] * target[1]
                 + n_out[2] * target[2])
            if d > best_dot:
                best_dot = d
                best_side = side
        if best_side is None or best_dot < 0.85:  # ~31° tolerance
            warnings.append(
                f"face reference {ref.source_text!r} at line {ref.line}: "
                f"no face of brush {ref.brush_name!r} has a normal close to "
                f"{target}."
            )
            return None, [], warnings
        return best_side, [best_side], warnings

    if ref.kind == "normal":
        # Same as axis but with arbitrary direction.
        target = ref.value
        # Normalize target.
        L = math.sqrt(sum(c * c for c in target))
        if L < 1e-9:
            warnings.append(
                f"face reference {ref.source_text!r} at line {ref.line}: "
                f"zero-length target normal."
            )
            return None, [], warnings
        target = tuple(c / L for c in target)
        best_side = None
        best_dot = -2.0
        for side in brush.sides:
            if not side.plane:
                continue
            n_out = compute_plane_normal(side)
            d = (n_out[0] * target[0] + n_out[1] * target[1]
                 + n_out[2] * target[2])
            if d > best_dot:
                best_dot = d
                best_side = side
        # Spec §14.2: 1° tolerance for normal-form refs.
        if best_side is None or best_dot < math.cos(math.radians(1.0)):
            warnings.append(
                f"face reference {ref.source_text!r} at line {ref.line}: "
                f"no face of brush {ref.brush_name!r} has a normal within "
                f"1° of {target}."
            )
            return None, [], warnings
        return best_side, [best_side], warnings

    if ref.kind == "index":
        idx = ref.value
        if idx < 0 or idx >= len(brush.sides):
            warnings.append(
                f"face reference {ref.source_text!r} at line {ref.line}: "
                f"brush {ref.brush_name!r} has {len(brush.sides)} faces; "
                f"index {idx} is out of range [0..{len(brush.sides) - 1}]."
            )
            return None, [], warnings
        side = brush.sides[idx]
        return side, [side], warnings

    if ref.kind == "alias":
        # Helper-aliases (treads/risers/cut/shell/inner/outer/sides) resolve
        # by finding sides tagged with _helper_alias matching the alias name.
        # Multi-brush helpers (stairs, hollow, arch) tag their sides during
        # generation. The tagged sides are stored on the brush objects in
        # the brushes list.
        alias_name = ref.value
        tagged_sides = []
        # BUG-ME-006: previously this loop iterated ALL brushes and
        # collected every side tagged with the alias name, ignoring
        # `ref.brush_name`. So `stairs1.treads` returned treads from
        # `stairs2`, `stairs3`, etc. Now we filter by name prefix —
        # only brushes whose name starts with `ref.brush_name + "_"`
        # (or exactly matches it) are considered.
        # e.g. `stairs1.treads` matches brushes named "stairs1_step_0",
        # "stairs1_step_1", etc. (created via `stairs() as stairs1`).
        prefix = ref.brush_name + "_" if ref.brush_name else ""
        for b in brushes:
            if not b.name:
                continue
            # Exact match (single-brush helper) or prefix match.
            if b.name != ref.brush_name and not b.name.startswith(prefix):
                continue
            for side in b.sides:
                if getattr(side, '_helper_alias', None) == alias_name:
                    tagged_sides.append(side)
        if tagged_sides:
            return tagged_sides[0], tagged_sides, warnings
        warnings.append(
            f"face reference {ref.source_text!r} at line {ref.line}: "
            f"helper-alias {alias_name!r} found no tagged sides "
            f"on brushes named {ref.brush_name!r} (or prefixed "
            f"{prefix!r}). Ensure the referenced brush was created by "
            f"a helper that tags sides (stairs, hollow, arch) AND was "
            f"given a name via `as <name>` syntax."
        )
        return None, [], warnings

    # Should not reach here.
    warnings.append(
        f"face reference {ref.source_text!r} at line {ref.line}: "
        f"unknown kind {ref.kind!r}."
    )
    return None, [], warnings


# ---------------------------------------------------------------------------
# Placement computation — `place on <face_ref> at uv()/world()/bary()`
# ---------------------------------------------------------------------------

def compute_uv_placement(side: Side, u: float, v: float
                          ) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Compute world position + normal for UV placement on a face.

    Per spec §15.2, UV placement interpolates the face's 4 corners in UV space.
    For a 3-point plane, we use the plane's bounding box of the 3 vertices.

    Args:
        side: the face Side to place on.
        u: U coord in [0, 1].
        v: V coord in [0, 1].

    Returns:
        (world_pos, normal):
          - world_pos: (x, y, z) world-space position.
          - normal: (x, y, z) outward unit normal of the face.
    """
    pts = [(side.plane.p1.x, side.plane.p1.y, side.plane.p1.z),
           (side.plane.p2.x, side.plane.p2.y, side.plane.p2.z),
           (side.plane.p3.x, side.plane.p3.y, side.plane.p3.z)]
    # Find dominant axis of normal — that's the "fixed" axis.
    normal = compute_plane_normal(side)
    abs_n = (abs(normal[0]), abs(normal[1]), abs(normal[2]))
    if abs_n[0] >= abs_n[1] and abs_n[0] >= abs_n[2]:
        fixed_axis = 0
        axis_a, axis_b = 1, 2
    elif abs_n[1] >= abs_n[2]:
        fixed_axis = 1
        axis_a, axis_b = 0, 2
    else:
        fixed_axis = 2
        axis_a, axis_b = 0, 1

    a_vals = [p[axis_a] for p in pts]
    b_vals = [p[axis_b] for p in pts]
    fixed_vals = [p[fixed_axis] for p in pts]
    min_a, max_a = min(a_vals), max(a_vals)
    min_b, max_b = min(b_vals), max(b_vals)
    fixed_value = sum(fixed_vals) / len(fixed_vals)

    # Interpolate.
    a = min_a + u * (max_a - min_a)
    b = min_b + v * (max_b - min_b)
    coords = [0.0, 0.0, 0.0]
    coords[axis_a] = a
    coords[axis_b] = b
    coords[fixed_axis] = fixed_value
    return (coords[0], coords[1], coords[2]), normal


def compute_world_placement(side: Side, x: float, y: float, z: float,
                            warnings: Optional[list[str]] = None,
                            ) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Compute world position + normal for explicit world-coord placement.

    Per spec §15.3, the face reference constrains the placement to lie on the
    face's plane. We project the point onto the plane (clamp).

    Args:
        side: the face Side to place on.
        x, y, z: requested world coords.
        warnings: optional list to append warning messages to (BUG-ME-022).
            If None, warnings are printed to stderr (backward-compat).

    Returns:
        (world_pos, normal):
          - world_pos: (x, y, z) projected onto the face plane.
          - normal: (x, y, z) outward unit normal of the face.
    """
    normal = compute_plane_normal(side)
    # Compute the plane equation: normal · p + d = 0
    # where d = -(normal · p1) for any point p1 on the plane.
    p1 = side.plane.p1
    d = -(normal[0] * p1.x + normal[1] * p1.y + normal[2] * p1.z)
    # Signed distance from point to plane.
    dist = normal[0] * x + normal[1] * y + normal[2] * z + d
    # If the point is off the plane, project it onto the plane.
    if abs(dist) > 0.1:
        # BUG-ME-022: previously unconditionally printed to stderr, which
        # the caller couldn't capture. Now route via the optional warnings
        # list (if provided) so it appears in the compiler's structured
        # error list and --strict can promote it.
        msg = (f"place_on: point ({x:.0f} {y:.0f} {z:.0f}) is "
               f"{dist:.1f} HU off the face plane; clamping.")
        if warnings is not None:
            warnings.append(msg)
        else:
            import sys
            print(f"face_ref: WARNING {msg}", file=sys.stderr)
        # Project: subtract the normal component of the offset.
        x -= normal[0] * dist
        y -= normal[1] * dist
        z -= normal[2] * dist
    return (x, y, z), normal


def compute_bary_placement(side: Side, c1: float, c2: float, c3: float
                            ) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Compute world position + normal for barycentric placement.

    Per spec §15.7, barycentric coords (c1, c2, c3) with c1+c2+c3=1 interpolate
    the triangle's 3 vertices: pos = c1*V1 + c2*V2 + c3*V3.

    Args:
        side: the face Side (3 plane points become V1, V2, V3).
        c1, c2, c3: barycentric weights (must sum to ~1.0).

    Returns:
        (world_pos, normal)
    """
    # BUG-ME-005: validate that c1+c2+c3 ≈ 1.0. If not, normalise the
    # weights so the placement lands on the intended spot (instead of
    # silently scaling toward the centroid). The previous code would
    # happily accept (0.3 0.3 0.3) summing to 0.9, placing the entity
    # at 90% of the intended position toward (0,0,0).
    import sys
    total = c1 + c2 + c3
    if abs(total - 1.0) > 1e-3:
        # Avoid divide-by-zero for the (0 0 0) case.
        if abs(total) < 1e-9:
            print(f"face_ref: WARNING barycentric weights ({c1} {c2} {c3}) "
                  f"sum to 0 — cannot normalize, falling back to centroid.",
                  file=sys.stderr)
            c1 = c2 = c3 = 1.0 / 3.0
        else:
            print(f"face_ref: WARNING barycentric weights ({c1} {c2} {c3}) "
                  f"sum to {total:.4f} (should be 1.0) — normalizing.",
                  file=sys.stderr)
            c1, c2, c3 = c1 / total, c2 / total, c3 / total
    p1, p2, p3 = side.plane.p1, side.plane.p2, side.plane.p3
    x = c1 * p1.x + c2 * p2.x + c3 * p3.x
    y = c1 * p1.y + c2 * p2.y + c3 * p3.y
    z = c1 * p1.z + c2 * p2.z + c3 * p3.z
    normal = compute_plane_normal(side)
    return (x, y, z), normal


def normal_to_angles(normal: tuple[float, float, float]
                     ) -> tuple[float, float, float]:
    """Convert an outward face normal to Source (pitch, yaw, roll) angles.

    Per spec §15.5, the entity's +Z axis should match the face normal.
    Source's angle convention: pitch around Y, yaw around Z, roll around X.

    For the standard "stand prop up, with +Z aligned to face normal" semantics:
      * Floor (+Z): no rotation needed → (0, yaw, 0)
      * East wall (+X): prop lies flat against the wall, +Z points east → (90, 0, 0)
      * Ceiling (-Z): prop upside-down → (180, yaw, 0)

    The previous formula `atan2(-nz, sqrt(nx²+ny²))` returned pitch=-90° for
    a +Z normal, which rotated floor-mounted props 90° around Y, lying them
    on their side. The corrected formula returns pitch=0° for +Z.

    Args:
        normal: (x, y, z) outward unit normal.

    Returns:
        (pitch, yaw, roll) in degrees.
    """
    nx, ny, nz = normal
    # Yaw = atan2(n.y, n.x) — direction of the normal's projection onto XY plane.
    # For a vertical (+Z / -Z) normal, yaw is irrelevant (any value works
    # for a symmetric prop); we return 0 for determinism.
    # Pitch = atan2(horizontal_magnitude, n.z) — 0 for +Z, 90 for horizontal, 180 for -Z.
    yaw = math.degrees(math.atan2(ny, nx))
    pitch = math.degrees(math.atan2(math.sqrt(nx * nx + ny * ny), nz))
    roll = 0.0
    return (pitch, yaw, roll)
