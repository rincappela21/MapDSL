#!/usr/bin/env python3
"""MapDSL VMF Emitter — converts the AST to raw VMF text.

Produces valid .vmf files that Hammer Editor can open.
Auto-corrects plane winding so points are always clockwise from outside.
"""
from __future__ import annotations
import math
from mapdsl.frontend.ast_nodes import *
from mapdsl.midend.brush_helpers import collapse_duplicate_planes

# Hammer's justify buttons (spec §6.3).
_JUSTIFY_MODES = frozenset({'L', 'R', 'T', 'B', 'C'})


class VMFEmitter:
    """VMF text emitter.

    Per spec §11.1, IDs are tracked with FOUR independent counters:
      - solid_id    — for `solid { "id" "N" }` blocks (world + brush entities)
      - side_id     — for `side { "id" "N" }` blocks inside solids
      - entity_id   — for `entity { "id" "N" }` blocks
    Plus visgroup_id for `visgroup { "visgroupid" "N" }` (managed by scatter).

    Per spec §14, face references (e.g. `wall1.top` in `env_cubemap.sides`)
    are resolved to integer side_id values. To do this, we maintain a
    `side_registry` that maps (brush_name, Side) → assigned side_id, populated
    as we emit solids.
    """
    def __init__(self, grids: dict | None = None, default_grid: float = 16.0):
        # ID counters (per spec §11.1)
        self.solid_id = 1
        self.side_id = 1
        self.entity_id = 1
        self.visgroup_id = 1   # 0 = "no visgroup"; first real ID is 1
        # Editor groups: group name -> numeric groupid (assigned per emit()).
        self._group_ids: dict[str, int] = {}
        # Grid config for coordinate snapping (per spec §13)
        self.grids = grids or {}
        self.default_grid = float(default_grid)
        # Face-ref registry: brush_name → list of (side_id, Side) tuples,
        # in emission order. Populated as solids are emitted.
        self.side_registry: dict[str, list[tuple[int, Side]]] = {}
        # The MapFile being emitted (set in emit() for use by resolve_* methods).
        self._map: 'MapFile' = None
        # Coplanar sides merged with disagreeing attributes (reported by emit()).
        self._plane_conflicts: list = []

    def alloc_solid_id(self) -> int:
        i = self.solid_id
        self.solid_id += 1
        return i

    def alloc_side_id(self) -> int:
        i = self.side_id
        self.side_id += 1
        return i

    def alloc_entity_id(self) -> int:
        i = self.entity_id
        self.entity_id += 1
        return i

    def alloc_visgroup_id(self) -> int:
        i = self.visgroup_id
        self.visgroup_id += 1
        return i

    # Emit-time grid snapping is float-noise cleanup only. It must never
    # move a plane by a distance a player could see: a 25%-of-grid rule
    # collapsed an 8-HU floor on grid=64 into a zero-thickness brush (all
    # six sides landed on z=0), which produced duplicate planes and
    # degenerate faces that VBSP rejects. Helper-generated coordinates are
    # already exact; the grid remains an authoring hint (and sets
    # viewsettings.nGridSpacing), not a quantizer applied to finished solids.
    SNAP_EPSILON = 1e-3

    def snap_value(self, val: float, grid: float | None = None) -> float:
        """Remove sub-thousandth float noise by snapping to the nearest grid.

        Per spec §13 the grid is the authoring quantization step, but it is
        applied when helpers *construct* geometry, not when the emitter
        writes finished planes. Here a coordinate is only snapped when it is
        already within ``SNAP_EPSILON`` HU of a grid multiple, so the snap
        can change a normal or a plane distance by at most rounding noise.
        A value that is genuinely off-grid is preserved exactly.
        """
        import math
        g = grid if grid is not None else self.default_grid
        if g is None or g <= 0:
            return float(val)
        nearest = math.floor(val / g + 0.5) * g
        if abs(val - nearest) <= self.SNAP_EPSILON:
            return float(nearest)
        return float(val)

    def snap_coord(self, c: Coord, grid: float | None = None) -> Coord:
        """Snap all three components of a Coord to the grid."""
        g = grid if grid is not None else self.default_grid
        if g is None or g <= 0:
            return c
        return Coord(
            self.snap_value(c.x, g),
            self.snap_value(c.y, g),
            self.snap_value(c.z, g),
        )

    def format_coord(self, c: Coord) -> str:
        # BUG-BE-019: avoid emitting "-0" for negative zero (e.g. 0.0 - 0.0
        # or CSG clipping producing -0.0). f"{-0.0:.6g}" yields "-0".
        # Normalise to +0.0 so downstream VMF parsers/diff tools don't see
        # spurious diffs.
        x = 0.0 if c.x == 0 else c.x
        y = 0.0 if c.y == 0 else c.y
        z = 0.0 if c.z == 0 else c.z
        return f"{x:.6g} {y:.6g} {z:.6g}"

    def format_plane(self, p: Plane) -> str:
        return f"({self.format_coord(p.p1)}) ({self.format_coord(p.p2)}) ({self.format_coord(p.p3)})"

    def format_axis(self, axis: tuple) -> str:
        if axis is None:
            return None
        x, y, z, offset, scale = axis
        # BUG-BE-019: same negative-zero normalisation as format_coord.
        x = 0.0 if x == 0 else x
        y = 0.0 if y == 0 else y
        z = 0.0 if z == 0 else z
        offset = 0.0 if offset == 0 else offset
        scale = 0.0 if scale == 0 else scale
        return f"[{x:.6g} {y:.6g} {z:.6g} {offset:.6g}] {scale:.6g}"

    @staticmethod
    def _vmf_escape(s: str) -> str:
        """Escape a string for inclusion in a VMF double-quoted KV value.

        BUG-BE-010: previously user-supplied strings (targetname, classname,
        material, comments, connection parameters) were emitted without any
        escaping. A single `"` or `\\` in the value would break VMF parsing
        — Hammer would fail to open the file or silently truncate the value.

        VMF uses C-style escaping: `\\"` for a literal quote, `\\\\` for a
        literal backslash.
        """
        if s is None:
            return ""
        if not isinstance(s, str):
            s = str(s)
        return s.replace("\\", "\\\\").replace("\"", "\\\"")

    def compute_normal(self, p: Plane) -> tuple:
        """Compute the outward normal of a plane defined by 3 points."""
        v1 = (p.p2.x - p.p1.x, p.p2.y - p.p1.y, p.p2.z - p.p1.z)
        v2 = (p.p3.x - p.p2.x, p.p3.y - p.p2.y, p.p3.z - p.p2.z)
        # Cross product v1 × v2
        nx = v1[1] * v2[2] - v1[2] * v2[1]
        ny = v1[2] * v2[0] - v1[0] * v2[2]
        nz = v1[0] * v2[1] - v1[1] * v2[0]
        l = math.sqrt(nx*nx + ny*ny + nz*nz)
        if l > 0:
            return (nx/l, ny/l, nz/l)
        return (0, 0, 0)

    def compute_brush_center(self, sides: list[Side]) -> Coord:
        """Approximate brush center by averaging all plane points."""
        sx = sy = sz = 0.0
        n = 0
        for s in sides:
            if s.plane:
                for p in [s.plane.p1, s.plane.p2, s.plane.p3]:
                    sx += p.x; sy += p.y; sz += p.z; n += 1
        if n == 0:
            return Coord(0, 0, 0)
        return Coord(sx/n, sy/n, sz/n)

    def fix_winding(self, side: Side, center: Coord) -> Side:
        """Ensure the geometric normal points INWARD (toward brush center).

        Source/MapDSL convention: plane points (p1, p2, p3) are wound so
        the cross product (p2-p1) × (p3-p1) points INTO the brush (inward).
        This is opposite to the usual "outward normal" convention.

        If the current winding gives an OUTWARD normal (away from center),
        swap p2 and p3 to flip it. Returns a new Side with corrected winding.
        """
        if not side.plane:
            return side

        normal = self.compute_normal(side.plane)
        # Vector from center to p1
        to_face = (side.plane.p1.x - center.x,
                   side.plane.p1.y - center.y,
                   side.plane.p1.z - center.z)
        # Dot product: positive = normal points away from center (OUTWARD = wrong)
        dot = normal[0]*to_face[0] + normal[1]*to_face[1] + normal[2]*to_face[2]

        if dot > 0:
            # Normal points OUTWARD — swap p2 and p3 to make it point INWARD
            # (VBSP/Source convention: normals point INTO the brush)
            corrected = Side(
                plane=Plane(side.plane.p1, side.plane.p3, side.plane.p2),
                material=side.material,
                uaxis=side.uaxis,
                vaxis=side.vaxis,
                rotation=side.rotation,
                lightmapscale=side.lightmapscale,
                smoothing_groups=side.smoothing_groups,
                dispinfo=side.dispinfo,
            )
            # Preserve the dynamic _displacement attribute that emit_side
            # looks for. Without this, displacements silently vanish when
            # fix_winding flips the plane (e.g. CSG outputs, manual Side
            # definitions, or instance-expanded brushes).
            if getattr(side, '_displacement', None) is not None:
                corrected._displacement = side._displacement
            return corrected
        return side

    def default_uaxis_for_normal(self, normal: tuple) -> tuple:
        """Compute a default uaxis based on the face normal (world-aligned)."""
        ax, ay, az = abs(normal[0]), abs(normal[1]), abs(normal[2])
        if az >= ax and az >= ay:
            return (1, 0, 0, 0, 0.25)
        elif ax >= ay:
            return (0, 1, 0, 0, 0.25)
        else:
            return (1, 0, 0, 0, 0.25)

    def default_vaxis_for_normal(self, normal: tuple) -> tuple:
        """Compute a default vaxis based on the face normal (world-aligned)."""
        ax, ay, az = abs(normal[0]), abs(normal[1]), abs(normal[2])
        if az >= ax and az >= ay:
            return (0, 1, 0, 0, 0.25)
        elif ax >= ay:
            return (0, 0, 1, 0, 0.25)
        else:
            return (0, 0, 1, 0, 0.25)

    def compute_face_axes(self, side: Side, normal: tuple) -> tuple:
        """UV axes for `align = face` (spec §6.3 / §11.3).

        Unlike `align = world` (which projects along world axes, so a wall and
        the floor it meets share one continuous texture grid), face alignment
        lays the axes IN the face plane and puts the origin at the face's
        lower-left corner.  Adjacent faces therefore do NOT share a grid —
        which is exactly what Hammer's Align: Face button does.

        u = normal x up (horizontal in the face), v = normal x u (up the face).
        `up` is world +Z unless the face is a floor/ceiling, where it falls back
        to +X so the cross products stay well-conditioned.
        """
        n = (float(normal[0]), float(normal[1]), float(normal[2]))
        ln = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2)
        if ln < 1e-9:
            return self.default_uaxis_for_normal(normal), \
                   self.default_vaxis_for_normal(normal)
        n = (n[0] / ln, n[1] / ln, n[2] / ln)
        up = (1.0, 0.0, 0.0) if abs(n[2]) > 0.999 else (0.0, 0.0, 1.0)

        def cross(a, b):
            return (a[1] * b[2] - a[2] * b[1],
                    a[2] * b[0] - a[0] * b[2],
                    a[0] * b[1] - a[1] * b[0])

        def norm(v):
            l = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)
            return (v[0] / l, v[1] / l, v[2] / l) if l > 1e-9 else (1.0, 0.0, 0.0)

        u = norm(cross(n, up))
        v = norm(cross(n, u))

        # Offset so the texture origin sits at the face's lower-left corner:
        # Hammer's uaxis offset is subtracted from the projected coordinate.
        pts = []
        if side.plane:
            for p in (side.plane.p1, side.plane.p2, side.plane.p3):
                pts.append((p.x, p.y, p.z))
        if pts:
            u_min = min(p[0] * u[0] + p[1] * u[1] + p[2] * u[2] for p in pts)
            v_min = min(p[0] * v[0] + p[1] * v[1] + p[2] * v[2] for p in pts)
        else:
            u_min = v_min = 0.0

        return ((u[0], u[1], u[2], -u_min, 0.25),
                (v[0], v[1], v[2], -v_min, 0.25))

    def compute_fit_axes(self, side: Side, normal: tuple,
                           texture_size: int = 512) -> tuple:
        """Compute UV axes for `align = fit` texture alignment.

        This is the equivalent of Hammer's "Fit" button — scales the texture
        so it covers the face exactly once.

        Args:
            side: the face Side.
            normal: outward face normal.
            texture_size: assumed texture pixel dimensions (default 512×512).

        Returns:
            (uaxis, vaxis) tuples of (x, y, z, offset, scale).
        """
        # Determine the face's 2D bounding box on its dominant plane.
        pts = [(side.plane.p1.x, side.plane.p1.y, side.plane.p1.z),
               (side.plane.p2.x, side.plane.p2.y, side.plane.p2.z),
               (side.plane.p3.x, side.plane.p3.y, side.plane.p3.z)]
        abs_n = (abs(normal[0]), abs(normal[1]), abs(normal[2]))

        if abs_n[2] >= abs_n[0] and abs_n[2] >= abs_n[1]:
            # Z face — U=X, V=Y
            u_axis, v_axis, fixed = 0, 1, 2
        elif abs_n[0] >= abs_n[1]:
            # X face — U=Y, V=Z
            u_axis, v_axis, fixed = 1, 2, 0
        else:
            # Y face — U=X, V=Z
            u_axis, v_axis, fixed = 0, 2, 1

        u_vals = [p[u_axis] for p in pts]
        v_vals = [p[v_axis] for p in pts]
        u_min, u_max = min(u_vals), max(u_vals)
        v_min, v_max = min(v_vals), max(v_vals)
        face_w = u_max - u_min
        face_h = v_max - v_min

        if face_w < 1e-6 or face_h < 1e-6:
            return self.default_uaxis_for_normal(normal), \
                   self.default_vaxis_for_normal(normal)

        # Scale: texture covers face exactly once.
        # scale = face_dimension / texture_pixels
        u_scale = face_w / texture_size
        v_scale = face_h / texture_size

        # Offset: align texture to face corner.
        # In VMF, the offset is in world units along the axis direction.
        u_offset = -u_min / u_scale if u_scale > 0 else 0
        v_offset = -v_min / v_scale if v_scale > 0 else 0

        # Build axis vectors.
        uaxis = [0, 0, 0, u_offset, u_scale]
        uaxis[u_axis] = 1
        vaxis = [0, 0, 0, v_offset, v_scale]
        vaxis[v_axis] = 1

        return tuple(uaxis), tuple(vaxis)

    def compute_justify_axes(self, side: Side, normal: tuple, justify: str,
                             tex_scale: float | None = None) -> tuple:
        """UV axes for Hammer's Justify buttons (spec §6.3).

        ``justify`` is one of ``L R T B C``: L/R shift the texture origin to the
        face's left/right edge, T/B to the top/bottom, C centres both.  The axis
        directions follow the world-aligned defaults; only the offsets change,
        so a justified face keeps a continuous grid with its neighbours.
        """
        uaxis = self.default_uaxis_for_normal(normal)
        vaxis = self.default_vaxis_for_normal(normal)
        scale = tex_scale if tex_scale and tex_scale > 0 else 0.25

        pts = []
        if side.plane:
            for p in (side.plane.p1, side.plane.p2, side.plane.p3):
                pts.append((p.x, p.y, p.z))
        if not pts:
            return uaxis, vaxis

        u = uaxis[:3]
        v = vaxis[:3]
        u_vals = [p[0] * u[0] + p[1] * u[1] + p[2] * u[2] for p in pts]
        v_vals = [p[0] * v[0] + p[1] * v[1] + p[2] * v[2] for p in pts]
        u_min, u_max = min(u_vals), max(u_vals)
        v_min, v_max = min(v_vals), max(v_vals)

        u_off, v_off = 0.0, 0.0
        if justify == 'L':
            u_off = -u_min
        elif justify == 'R':
            u_off = -u_max
        elif justify == 'T':
            v_off = -v_max
        elif justify == 'B':
            v_off = -v_min
        elif justify == 'C':
            u_off = -(u_min + u_max) / 2.0
            v_off = -(v_min + v_max) / 2.0

        return (uaxis[:3] + (u_off, scale),
                vaxis[:3] + (v_off, scale))

    def emit_side(self, side: Side, indent: str = "\t\t\t",
                  grid: float | None = None,
                  brush_name: str = None,
                  align_mode: str = None,
                  tex_scale: float = None,
                  rotate_texture: float = None) -> str:
        """Emit one side block.

        Args:
            side: the Side to emit.
            indent: leading whitespace for each line.
            grid: if not None, plane coordinates are snapped to this grid.
            brush_name: if set, the side is registered in `side_registry`.
            align_mode: "fit", "world" or "face" texture alignment
                (None behaves as "world", the historic default).
            tex_scale: texture scale for faces with no explicit uaxis/vaxis
                (`scale = N` in the brush/face block; default 0.25).
        """
        lines = [f"{indent}side"]
        lines.append(f"{indent}{{")
        side_id = self.alloc_side_id()
        lines.append(f'{indent}\t"id" "{side_id}"')

        # Register this side in the side_registry if a brush_name is provided.
        # This enables face-ref resolution for `env_cubemap.sides` etc.
        if brush_name is not None:
            self.side_registry.setdefault(brush_name, []).append((side_id, side))

        if side.plane:
            # Snap plane points to the brush's grid (per spec §13).
            p1 = self.snap_coord(side.plane.p1, grid) if grid else side.plane.p1
            p2 = self.snap_coord(side.plane.p2, grid) if grid else side.plane.p2
            p3 = self.snap_coord(side.plane.p3, grid) if grid else side.plane.p3
            snapped_plane = Plane(p1, p2, p3)
            lines.append(f'{indent}\t"plane" "{self.format_plane(snapped_plane)}"')
        else:
            lines.append(f'{indent}\t"plane" "(0 0 0) (0 0 0) (0 0 0)"')

        lines.append(f'{indent}\t"material" "{self._vmf_escape(side.material)}"')

        normal = self.compute_normal(side.plane) if side.plane else (0, 0, 1)
        # If side has explicit uaxis/vaxis, use them. Otherwise use defaults
        # or compute fit axes if align = fit was requested.
        if side.uaxis and side.vaxis:
            uaxis = side.uaxis
            vaxis = side.vaxis
        elif align_mode == "fit" and side.plane:
            uaxis, vaxis = self.compute_fit_axes(side, normal)
        elif align_mode == "face" and side.plane:
            uaxis, vaxis = self.compute_face_axes(side, normal)
        elif align_mode in _JUSTIFY_MODES and side.plane:
            uaxis, vaxis = self.compute_justify_axes(
                side, normal, align_mode, tex_scale=tex_scale)
        else:
            uaxis = side.uaxis or self.default_uaxis_for_normal(normal)
            vaxis = side.vaxis or self.default_vaxis_for_normal(normal)
        if tex_scale is not None and tex_scale > 0:
            uaxis = tuple(uaxis[:4]) + (tex_scale,)
            vaxis = tuple(vaxis[:4]) + (tex_scale,)

        # `rotate_texture = theta` rotates the projection basis in the face
        # plane (spec §11.3 step 4).  The VMF "rotation" key is only the
        # editor's record of that angle, so a raw side that already carries a
        # rotation must NOT have its axes rotated again.
        rotation_value = side.rotation
        if rotate_texture is not None:
            rotation_value = float(rotate_texture)
            theta = math.radians(rotation_value)
            cos_t, sin_t = math.cos(theta), math.sin(theta)
            u = uaxis[:3]
            v = vaxis[:3]
            u_rot = (u[0] * cos_t + v[0] * sin_t,
                     u[1] * cos_t + v[1] * sin_t,
                     u[2] * cos_t + v[2] * sin_t)
            v_rot = (-u[0] * sin_t + v[0] * cos_t,
                     -u[1] * sin_t + v[1] * cos_t,
                     -u[2] * sin_t + v[2] * cos_t)
            uaxis = u_rot + (uaxis[3], uaxis[4])
            vaxis = v_rot + (vaxis[3], vaxis[4])

        lines.append(f'{indent}\t"uaxis" "{self.format_axis(uaxis)}"')
        lines.append(f'{indent}\t"vaxis" "{self.format_axis(vaxis)}"')

        lines.append(f'{indent}\t"rotation" "{rotation_value:.6g}"')
        lines.append(f'{indent}\t"lightmapscale" "{side.lightmapscale}"')
        lines.append(f'{indent}\t"smoothing_groups" "{side.smoothing_groups}"')

        # Phase 5 §4.11: if this side has a displacement attached, emit
        # the dispinfo sub-block.
        if hasattr(side, '_displacement') and side._displacement is not None:
            import mapdsl.midend.displacement as _disp_mod
            try:
                dispinfo_text = _disp_mod.generate_dispinfo(
                    side._displacement, side,
                    getattr(side, '_disp_brush', None))
                lines.append(dispinfo_text)
            except Exception as e:
                import sys
                print(f"displacement: WARNING failed to generate dispinfo: {e}",
                      file=sys.stderr)

        lines.append(f"{indent}}}")
        return "\n".join(lines)

    def emit_solid(self, brush: Brush, indent: str = "\t\t") -> str:
        lines = [f"{indent}solid"]
        lines.append(f"{indent}{{")
        lines.append(f'{indent}\t"id" "{self.alloc_solid_id()}"')

        # Resolve this brush's grid (per spec §13).
        # Per spec §13.2: brushes declare grid via `grid = structure`.
        # Per spec §13.3: if no grid declared, use the file's default grid.
        brush_grid = None
        if brush.grid and brush.grid in self.grids:
            brush_grid = float(self.grids[brush.grid])
        else:
            brush_grid = self.default_grid

        # B1 FIX: If this brush has any non-axis-aligned sides (i.e., sides
        # whose normals are not ±X/±Y/±Z), it was likely generated by a
        # rotated helper (angled_wall, prism, bevel, cylinder, clip, etc.).
        # These helpers produce exact float coordinates (e.g., cos(30°)*128
        # = 110.851...). Grid snapping these to 1 HU introduces ~0.13 HU
        # drift per coordinate, which is amplified by cross-product normal
        # computation to ~0.22° normal drift — enough to break reverse
        # converter precision. Skip grid snapping for such brushes.
        if brush_grid and brush_grid > 0:
            has_rotated_sides = False
            for side in brush.sides:
                if not side.plane:
                    continue
                normal = self.compute_normal(side.plane)
                # Check if normal is axis-aligned (one component ≈ ±1, others ≈ 0)
                is_axis = False
                for i in range(3):
                    if abs(normal[i]) > 0.999:
                        is_axis = True
                        break
                if not is_axis:
                    has_rotated_sides = True
                    break
            if has_rotated_sides:
                brush_grid = None  # disable snapping for rotated brushes

        # Phase 5 §4.11: attach displacements to this brush's sides.
        # Displacements reference the base brush by name; we mark the
        # target side with a `_displacement` attribute so emit_side
        # emits the dispinfo block.
        if brush.name and hasattr(self, '_disp_by_brush'):
            for disp in self._disp_by_brush.get(brush.name, []):
                import mapdsl.midend.displacement as _disp_mod
                target_side = _disp_mod.find_displacement_face(brush, disp.face_selector)
                if target_side is not None:
                    target_side._displacement = disp
                    # The grid is generated in this face's own basis; the
                    # brush supplies the real corners for a slanted face.
                    target_side._disp_brush = brush
                    # A displacement face wider than 129 lightmap texels makes
                    # VBSP abort ("surface is too big to have a lightmap"),
                    # so let the declaration raise the texel size.
                    if disp.lightmapscale > 0:
                        target_side.lightmapscale = disp.lightmapscale
                else:
                    import sys
                    print(f"displacement: WARNING could not find face "
                          f"{disp.face_selector!r} on brush {brush.name!r}",
                          file=sys.stderr)

        # A VMF side is a plane, so the triangles a helper used to build one
        # flat face are duplicate planes to VBSP.  Merge them before the
        # centre is computed: the mean of all triangle points is biased by
        # triangulation, so deduping first also stabilises winding checks.
        sides, plane_conflicts = collapse_duplicate_planes(brush.sides)
        for conflict in plane_conflicts:
            self._plane_conflicts.append((brush.name, conflict))

        # Compute brush center for winding correction
        center = self.compute_brush_center(sides)

        # Brush-level texture settings (`align = ...`, `scale = ...`), recorded
        # by the parser in helper_params.
        align_mode = brush.helper_params.get('align')
        tex_scale = brush.helper_params.get('tex_scale')
        brush_rotation = brush.helper_params.get('rotate_texture')

        for side in sides:
            corrected = self.fix_winding(side, center)
            side_align = getattr(side, 'align_mode', None) or align_mode
            side_scale = getattr(side, 'tex_scale', None) or tex_scale
            side_rotation = getattr(side, '_rotate_texture', None)
            if side_rotation is None:
                side_rotation = brush_rotation
            lines.append(self.emit_side(corrected, indent + "\t", grid=brush_grid,
                                          brush_name=brush.name,
                                          align_mode=side_align,
                                          tex_scale=side_scale,
                                          rotate_texture=side_rotation))

        # Editor block for solids
        lines.append(f'{indent}\teditor')
        lines.append(f'{indent}\t{{')
        lines.append(f'{indent}\t\t"color" "0 160 249"')
        # Debug-mode visgroup tagging: if the brush has a `_debug_visgroup_id`
        # in helper_params (set by vmf_to_mapdsl.py --debug-visgroups), emit
        # it as the solid's visgroupid. This lets the user toggle visibility
        # of "Recovered" vs "Not Recovered" brushes directly in Hammer.
        debug_vg = brush.helper_params.get('_debug_visgroup_id')
        if debug_vg is not None:
            lines.append(f'{indent}\t\t"visgroupid" "{int(debug_vg)}"')
        group_id = self._group_ids.get(getattr(brush, "group", None))
        if group_id is not None:
            lines.append(f'{indent}\t\t"groupid" "{group_id}"')
        lines.append(f'{indent}\t\t"visgroupshown" "{"0" if getattr(brush, "hidden", False) else "1"}"')
        lines.append(f'{indent}\t\t"visgroupautoshown" "1"')
        lines.append(f'{indent}\t}}')

        lines.append(f"{indent}}}")
        return "\n".join(lines)

    def emit_entity(self, ent: Entity, indent: str = "\t") -> str:
        # Process `place on` statement if present — this may add/overwrite
        # origin and angles KVs.
        self._apply_place_on(ent)

        lines = [f"{indent}entity"]
        lines.append(f"{indent}{{")
        lines.append(f'{indent}\t"id" "{self.alloc_entity_id()}"')
        # BUG-BE-010: escape user-supplied strings (classname, targetname,
        # comments, KV values, connection parameters) to avoid breaking
        # VMF parsing on `"` or `\\` in the value.
        lines.append(f'{indent}\t"classname" "{self._vmf_escape(ent.classname)}"')

        if ent.name:
            lines.append(f'{indent}\t"targetname" "{self._vmf_escape(ent.name)}"')

        if ent.spawnflags:
            lines.append(f'{indent}\t"spawnflags" "{ent.spawnflags}"')

        for kv in ent.keyvalues:
            # Phase 5 §14: resolve __faceref_list__ KVs to integer side_id list.
            if kv.value.startswith("__faceref_list__"):
                resolved = self._resolve_faceref_list_kv(kv.value)
                lines.append(f'{indent}\t"{kv.key}" "{resolved}"')
            else:
                # BUG-BE-010: escape the value (handles quotes/backslashes).
                lines.append(f'{indent}\t"{kv.key}" "{self._vmf_escape(kv.value)}"')

        # Connections (entity I/O) — must be in a connections { } block
        # for Hammer to recognize them as outputs (not keyvalues)
        if ent.connections:
            lines.append(f'{indent}\tconnections')
            lines.append(f'{indent}\t{{')
            for conn in ent.connections:
                param = conn.parameter or ""
                # BUG-BE-010: escape each field of the connection string
                # (target, input_name, parameter) — a `"` in any of them
                # would break the VMF's outer quotes.
                # BUG-BE-018: also warn if param contains a comma (VMF
                # connections use comma-separation, so an unescaped comma
                # in the parameter would split it into the wrong fields).
                if ',' in param:
                    import sys
                    print(f"emitter: WARNING connection parameter "
                          f"{param!r} contains a comma — Hammer will "
                          f"interpret it as a field separator and the "
                          f"remaining fields (delay, times_to_fire) will "
                          f"be wrong.", file=sys.stderr)
                conn_str = (f"{self._vmf_escape(conn.target)},"
                            f"{self._vmf_escape(conn.input_name)},"
                            f"{self._vmf_escape(param)},"
                            f"{conn.delay:.6g},{conn.times_to_fire}")
                lines.append(f'{indent}\t\t"{conn.output}" "{conn_str}"')
            lines.append(f'{indent}\t}}')

        for brush in ent.brushes:
            lines.append(self.emit_solid(brush, indent + "\t"))

        # Editor block (Hammer requires this for proper entity display)
        # Phase 5: include visgroup_id and color if the entity was tagged
        # by the scatter emitter. Also honor comment = "..." (§11.7).
        lines.append(f'{indent}\teditor')
        lines.append(f'{indent}\t{{')
        color = ent.visgroup_color or "0 255 0"
        lines.append(f'{indent}\t\t"color" "{color}"')
        if ent.visgroup_id is not None:
            lines.append(f'{indent}\t\t"visgroupid" "{ent.visgroup_id}"')
        # §11.7: emit entity comments in the editor block so they survive
        # Hammer round-trips. Solid comments are dropped (Hammer strips them).
        if ent.comment:
            lines.append(f'{indent}\t\t"comments" "{self._vmf_escape(ent.comment)}"')
        group_id = self._group_ids.get(getattr(ent, "group", None))
        if group_id is not None:
            lines.append(f'{indent}\t\t"groupid" "{group_id}"')
        lines.append(f'{indent}\t\t"visgroupshown" "{"0" if getattr(ent, "hidden", False) else "1"}"')
        lines.append(f'{indent}\t\t"visgroupautoshown" "1"')
        lines.append(f'{indent}\t}}')

        lines.append(f"{indent}}}")
        return "\n".join(lines)

    # ─── Face-ref resolution helpers (Phase 5 §14) ────────────────

    def _resolve_faceref_list_kv(self, value: str) -> str:
        """Resolve a `__faceref_list__ref1,ref2,...` KV value to a
        space-separated list of integer side_ids.

        Per spec §14.6, the `sides` KV on env_cubemap/info_overlay is
        emitted as a space-separated string of integers.

        Args:
            value: a string starting with `__faceref_list__` followed by
                   comma-separated face-ref strings.

        Returns:
            Space-separated integer string, e.g. "3 7 12".
        """
        import sys
        # Strip the prefix.
        refs_str = value[len("__faceref_list__"):]
        ref_strs = [s.strip() for s in refs_str.split(",") if s.strip()]

        # Import here to avoid circular imports.
        from mapdsl.midend.face_ref import parse_face_ref, resolve_face_ref, compute_plane_normal
        from mapdsl.frontend.ast_nodes import Brush

        # Build a list of (name, Brush) tuples from side_registry so that
        # alias-kind face-refs can be resolved across multiple brushes
        # (BUG-ME-006 fix: alias refs like "stairs1.treads" need to scan
        # brushes prefixed "stairs1_step_0", "stairs1_step_1", etc.).
        # For axis/index/normal refs we still need the named brush only.
        all_brushes = []
        for brush_name, sides in self.side_registry.items():
            brush_sides = [s for (_id, s) in sides]
            all_brushes.append(Brush(name=brush_name, sides=brush_sides))

        # Also build a quick lookup by exact name for the common case.
        by_name = {b.name: b for b in all_brushes if b.name}

        resolved_ids: list[int] = []
        for ref_str in ref_strs:
            try:
                ref = parse_face_ref(ref_str)
            except ValueError as e:
                print(f"face_ref: {e}", file=sys.stderr)
                continue
            if ref.kind == "alias":
                # Alias refs may match multiple brushes — pass the full list.
                # resolve_face_ref's prefix-filter will narrow it down.
                single_face, list_faces, warnings = resolve_face_ref(
                    ref, all_brushes)
                # Look up each returned side in side_registry by identity.
                for ts in (list_faces if list_faces else
                           ([single_face] if single_face else [])):
                    # Find which brush this side belongs to so we can map
                    # back to the registry's (sid, side) tuples.
                    for (sid, registered_side) in self.side_registry.get(
                            ts._brush_name if hasattr(ts, '_brush_name') else '',
                            []):
                        if registered_side is ts:
                            resolved_ids.append(sid)
                            break
                    else:
                        # Fallback: scan all brush registries for this side.
                        for brush_name, sides in self.side_registry.items():
                            for (sid, registered_side) in sides:
                                if registered_side is ts:
                                    resolved_ids.append(sid)
                                    break
                            else:
                                continue
                            break
                for w in warnings:
                    print(f"face_ref: {w}", file=sys.stderr)
                continue
            # Non-alias ref: look up the named brush only.
            sides = self.side_registry.get(ref.brush_name, [])
            if not sides:
                print(f"face_ref: brush {ref.brush_name!r} not found in "
                      f"emitted solids (was it named?)", file=sys.stderr)
                continue
            brush_sides = [s for (_id, s) in sides]
            # Make a temporary Brush with these sides for resolve_face_ref.
            temp_brush = Brush(name=ref.brush_name, sides=brush_sides)
            single_face, list_faces, warnings = resolve_face_ref(
                ref, [temp_brush])
            for w in warnings:
                print(f"face_ref: {w}", file=sys.stderr)
            # Collect side_ids for the resolved faces.
            target_sides = list_faces if list_faces else ([single_face] if single_face else [])
            for ts in target_sides:
                # Find the side_id for this Side in the registry.
                for (sid, registered_side) in sides:
                    if registered_side is ts:
                        resolved_ids.append(sid)
                        break
        return " ".join(str(i) for i in resolved_ids)

    def _apply_place_on(self, ent: Entity) -> None:
        """Process an entity's `place on` statement (if any).

        Per spec §15, computes the entity's `origin` (and optionally
        `angles`) from the face-ref placement, then removes the
        `place_on` field so it doesn't get emitted as a KV.
        """
        import sys
        if ent.place_on is None:
            return
        stmt = ent.place_on

        # Import here to avoid circular imports.
        from mapdsl.midend.face_ref import (
            parse_face_ref, resolve_face_ref,
            compute_uv_placement, compute_world_placement,
            compute_bary_placement, normal_to_angles,
        )
        import math

        # Resolve the face_ref against the side_registry.
        sides = self.side_registry.get(stmt.face_ref.brush_name, [])
        if not sides:
            print(f"place_on: brush {stmt.face_ref.brush_name!r} not found "
                  f"in emitted solids (was it named?)", file=sys.stderr)
            return
        brush_sides = [s for (_id, s) in sides]
        from mapdsl.frontend.ast_nodes import Brush
        temp_brush = Brush(name=stmt.face_ref.brush_name, sides=brush_sides)
        single_face, list_faces, warnings = resolve_face_ref(
            stmt.face_ref, [temp_brush])
        for w in warnings:
            print(f"place_on: {w}", file=sys.stderr)
        if single_face is None:
            print(f"place_on: face ref {stmt.face_ref.source_text!r} did not "
                  f"resolve to a face", file=sys.stderr)
            return

        # Compute the world-space position.
        # Check if this face has a displacement — if so, use displacement
        # surface placement (bilinear interpolation of the height field).
        disp_data = self._find_displacement_for_face(stmt.face_ref.brush_name, single_face)
        
        if disp_data is not None and stmt.placement_kind == "world":
            # Displacement surface placement (§15.4):
            # Bilinearly interpolate the displacement grid at the requested world XY.
            # BUG-BE-006: also pass z so X/Y-face displacements can use the
            # b-axis (Z) coordinate for grid lookup.
            x, y, z = stmt.placement_value
            (world_pos, normal) = self._displacement_placement(disp_data, x, y, z)
        elif stmt.placement_kind == "uv":
            u, v, _ = stmt.placement_value
            (world_pos, normal) = compute_uv_placement(single_face, u, v)
        elif stmt.placement_kind == "world":
            x, y, z = stmt.placement_value
            (world_pos, normal) = compute_world_placement(single_face, x, y, z)
        elif stmt.placement_kind == "bary":
            c1, c2, c3 = stmt.placement_value
            (world_pos, normal) = compute_bary_placement(single_face, c1, c2, c3)
        else:
            print(f"place_on: unknown placement kind {stmt.placement_kind!r}",
                  file=sys.stderr)
            return

        # Apply offset.
        if stmt.offset_is_scalar:
            ox = world_pos[0] + normal[0] * stmt.offset
            oy = world_pos[1] + normal[1] * stmt.offset
            oz = world_pos[2] + normal[2] * stmt.offset
        else:
            # offset is an (x, y, z) triple stored as a tuple.
            ox = world_pos[0] + stmt.offset[0]
            oy = world_pos[1] + stmt.offset[1]
            oz = world_pos[2] + stmt.offset[2]
        origin_str = f"{ox:.6g} {oy:.6g} {oz:.6g}"

        # Set or replace the `origin` KV.
        origin_set = False
        for i, kv in enumerate(ent.keyvalues):
            if kv.key == "origin":
                ent.keyvalues[i] = KeyValue("origin", origin_str)
                origin_set = True
                break
        if not origin_set:
            ent.keyvalues.append(KeyValue("origin", origin_str))

        # If align_to_normal, set the `angles` KV.
        if stmt.align_to_normal:
            pitch, yaw, roll = normal_to_angles(normal)
            # Apply random tilt (if any). The tilt is per-axis ±N degrees.
            if stmt.tilt > 0:
                # Need a seed — use the entity_id for determinism if no
                # global seed is set.
                seed_val = (self.entity_id * 31) % (2**31)
                import random
                rng = random.Random(seed_val)
                pitch += rng.uniform(-stmt.tilt, stmt.tilt)
                roll += rng.uniform(-stmt.tilt, stmt.tilt)
            angles_str = f"{pitch:.6g} {yaw:.6g} {roll:.6g}"
            angles_set = False
            for i, kv in enumerate(ent.keyvalues):
                if kv.key == "angles":
                    ent.keyvalues[i] = KeyValue("angles", angles_str)
                    angles_set = True
                    break
            if not angles_set:
                ent.keyvalues.append(KeyValue("angles", angles_str))

        # Mark the place_on as consumed so it's not emitted as a KV.
        ent.place_on = None

    # ─── Auto-skybox generation ────────────────────────────────────

    def _generate_skybox(self, m: MapFile) -> None:
        """Generate 6 skybox wall brushes around the AABB of all existing
        brushes. Called when the header has `skybox = auto`.

        Uses brush_helpers.make_skybox_sides() to create the 6 wall brushes.
        """
        import sys
        from mapdsl.frontend.ast_nodes import Brush as _Brush
        import mapdsl.midend.brush_helpers as brush_helpers

        if not m.brushes:
            return

        # Compute AABB of all brush plane points.
        all_x, all_y, all_z = [], [], []
        for brush in m.brushes:
            for side in brush.sides:
                if not side.plane:
                    continue
                for p in [side.plane.p1, side.plane.p2, side.plane.p3]:
                    all_x.append(p.x)
                    all_y.append(p.y)
                    all_z.append(p.z)

        if not all_x:
            return

        mins = (min(all_x), min(all_y), min(all_z))
        maxs = (max(all_x), max(all_y), max(all_z))

        # Also include entity origins in the bounds (so spawn points aren't
        # outside the skybox).
        for ent in m.entities:
            for kv in ent.keyvalues:
                if kv.key == 'origin':
                    try:
                        parts = kv.value.split()
                        if len(parts) == 3:
                            x, y, z = float(parts[0]), float(parts[1]), float(parts[2])
                            all_x.append(x); all_y.append(y); all_z.append(z)
                            mins = (min(mins[0], x), min(mins[1], y), min(mins[2], z))
                            maxs = (max(maxs[0], x), max(maxs[1], y), max(maxs[2], z))
                    except (ValueError, IndexError):
                        pass

        # Get margin from header (default 512 HU).
        margin = 512.0
        if 'skybox_margin' in m.header:
            try:
                margin = float(m.header['skybox_margin'])
            except (ValueError, TypeError):
                pass

        wall_sides_list = brush_helpers.make_skybox_sides(mins, maxs, margin=margin)
        wall_names = ['_skybox_floor', '_skybox_ceiling',
                       '_skybox_north', '_skybox_south',
                       '_skybox_east', '_skybox_west']
        for i, sides in enumerate(wall_sides_list):
            m.brushes.append(_Brush(name=wall_names[i], sides=sides))

        print(f"skybox: generated 6 skybox walls around bounds "
              f"[{mins[0]:.0f} {mins[1]:.0f} {mins[2]:.0f}] to "
              f"[{maxs[0]:.0f} {maxs[1]:.0f} {maxs[2]:.0f}] "
              f"with {margin:.0f} HU margin",
              file=sys.stderr)

    # ─── Player spawn validation ───────────────────────────────────

    def _validate_brush_planes(self, vmf_text: str) -> list:
        """Reject duplicate planes inside one brush (VBSP's `duplicate plane`).

        collapse_duplicate_planes() is meant to make this impossible; this is
        the independent check that keeps a future helper from silently
        reintroducing the bug.  Severity is `error`, so `compile` refuses to
        write a VMF that VBSP would warn about.
        """
        from mapdsl.frontend.ast_nodes import CompileError
        from mapdsl.midend.map_utils import plane_key_from_points
        import re

        starts = [m.start() for m in re.finditer(r'(?m)^[ \t]*solid\s*$', vmf_text)]
        errors = []
        for index, start in enumerate(starts):
            end = starts[index + 1] if index + 1 < len(starts) else len(vmf_text)
            block = vmf_text[start:end]
            seen = {}
            for side_index, (p1s, p2s, p3s) in enumerate(re.findall(
                    r'"plane" "\(([^)]+)\) \(([^)]+)\) \(([^)]+)\)"', block)):
                try:
                    def pt(s):
                        parts = s.split()
                        return (float(parts[0]), float(parts[1]), float(parts[2]))
                    p1, p2, p3 = pt(p1s), pt(p2s), pt(p3s)
                except (ValueError, IndexError):
                    continue
                key = plane_key_from_points(p1, p2, p3)
                if key is None:
                    continue
                if key in seen:
                    errors.append(CompileError(
                        severity="error",
                        class_name="duplicate_plane",
                        message=(
                            f"solid {index + 1} side {side_index + 1} repeats the plane "
                            f"of side {seen[key] + 1} — VBSP reports 'duplicate plane' "
                            "and emits a redundant face. This is a bug in a brush "
                            "helper or in collapse_duplicate_planes()."
                        ),
                    ))
                    break          # one error per brush is enough to act on
                seen[key] = side_index
        return errors

    def _validate_named_lights(self, m: 'MapFile') -> list:
        """Warn about static lights that are named but never targeted.

        Naming a light makes it switchable: VRAD gives it its own lightmap
        style, and a face can hold only 4 styles.  Crownspire named all nine
        of its static lights and VRAD refused 869 faces.  A name is only free
        when some output actually switches the light.
        """
        from mapdsl.frontend.ast_nodes import CompileError

        targeted = set()
        for ent in m.entities:
            for conn in getattr(ent, 'connections', None) or []:
                if conn.target:
                    targeted.add(conn.target)

        offenders = [e for e in m.entities
                     if e.classname in ('light', 'light_spot')
                     and e.name and e.name not in targeted]
        if not offenders:
            return []

        warnings = []
        for ent in offenders[:3]:
            warnings.append(CompileError(
                severity="warning",
                class_name="named_static_light",
                message=(
                    f"{ent.classname} {ent.name!r} has a targetname but no entity "
                    "output targets it. A named light is switchable and gets its "
                    "own lightmap style; VRAD allows 4 styles per face. Remove "
                    "the name for a static light, or share one name with lights "
                    "that switch together."
                ),
            ))
        if len(offenders) > 3:
            warnings.append(CompileError(
                severity="warning",
                class_name="named_static_lights_summary",
                message=(
                    f"{len(offenders)} named lights are never targeted by an output "
                    f"(showing first 3) — every one of them costs a lightmap style "
                    "on the faces it touches."
                ),
            ))
        return warnings

    def _validate_vmf_faces(self, vmf_text: str) -> list:
        """Check the generated VMF for degenerate faces (zero-area or identical-point planes).

        CSG operations (especially with curved cutters like cylinders) can produce
        sliver triangles where the cutter's curved surface grazes a wall edge. These
        degenerate faces cause Hammer to report "out of range" errors.

        Returns a list of CompileError warnings.
        """
        from mapdsl.frontend.ast_nodes import CompileError
        import re, math

        warnings = []
        planes = re.findall(
            r'"plane" "\(([^)]+)\) \(([^)]+)\) \(([^)]+)\)"',
            vmf_text
        )

        degen_count = 0
        for i, (p1s, p2s, p3s) in enumerate(planes):
            issues = []

            # Check for identical points
            if p1s.strip() == p2s.strip() or p2s.strip() == p3s.strip() or p1s.strip() == p3s.strip():
                issues.append("identical points")

            # Check for zero-area (cross product magnitude ≈ 0)
            if not issues:
                try:
                    def pp(s):
                        parts = s.strip().split()
                        return (float(parts[0]), float(parts[1]), float(parts[2]))
                    a, b, c = pp(p1s), pp(p2s), pp(p3s)
                    v1 = (b[0]-a[0], b[1]-a[1], b[2]-a[2])
                    v2 = (c[0]-a[0], c[1]-a[1], c[2]-a[2])
                    cross = (
                        v1[1]*v2[2] - v1[2]*v2[1],
                        v1[2]*v2[0] - v1[0]*v2[2],
                        v1[0]*v2[1] - v1[1]*v2[0]
                    )
                    mag = math.sqrt(cross[0]**2 + cross[1]**2 + cross[2]**2)
                    if mag < 0.01:
                        issues.append(f"zero area (cross product magnitude={mag:.6f})")
                except (ValueError, IndexError):
                    issues.append("malformed plane data")

            if issues:
                degen_count += 1
                if degen_count <= 5:  # Only report first 5 to avoid spam
                    warnings.append(CompileError(
                        severity="warning",
                        class_name="degenerate_face",
                        message=(
                            f"degenerate face #{i} ({'; '.join(issues)}) "
                            f"in plane ({p1s.strip()}) ({p2s.strip()}) ({p3s.strip()}) — "
                            f"Hammer may report 'out of range'. This is usually caused by "
                            f"CSG operations where a cutter surface grazes a wall edge. "
                            f"Consider adjusting the cutter position or using a different shape."
                        ),
                    ))

        if degen_count > 5:
            warnings.append(CompileError(
                severity="warning",
                class_name="degenerate_faces_summary",
                message=(
                    f"{degen_count} degenerate faces detected in VMF output "
                    f"(showing first 5). These may cause Hammer 'out of range' errors. "
                    f"Common causes: cylinder cutters producing sliver triangles, "
                    f"CSG subtract on brushes that share edges, or very thin cutter "
                    f"brushes. The map will still compile but may have visual artifacts."
                ),
            ))

        return warnings

    def _validate_player_spawns(self, m: MapFile) -> list:
        """Check if any info_player_start entities are inside world brushes.

        Returns a list of CompileError objects for problematic spawns.
        """
        import math
        from mapdsl.frontend.ast_nodes import CompileError

        errors = []
        world_brushes = [b for b in m.brushes if b.func != 'detail']

        for ent in m.entities:
            if ent.classname != 'info_player_start':
                continue

            # Get the spawn's origin.
            origin = None
            for kv in ent.keyvalues:
                if kv.key == 'origin':
                    try:
                        parts = kv.value.split()
                        origin = (float(parts[0]), float(parts[1]), float(parts[2]))
                    except (ValueError, IndexError):
                        pass
                    break

            if origin is None:
                errors.append(CompileError(
                    severity='warning',
                    class_name='spawn_no_origin',
                    message=f'info_player_start has no origin keyvalue — '
                             f'cannot validate position.',
                    block_kind='entity',
                    block_name=ent.name or '',
                ))
                continue

            # Check if the spawn point is inside any world brush.
            for brush in world_brushes:
                if self._is_point_inside_brush(origin, brush):
                    errors.append(CompileError(
                        severity='warning',
                        class_name='spawn_inside_brush',
                        message=f'info_player_start at ({origin[0]:.0f} '
                                 f'{origin[1]:.0f} {origin[2]:.0f}) is inside '
                                 f'a world brush — player will be stuck. '
                                 f'Move the spawn to an open area.',
                        block_kind='entity',
                        block_name=ent.name or '',
                    ))
                    break

        return errors

    def _is_point_inside_brush(self, point: tuple, brush: Brush) -> bool:
        """Check if a point is inside a brush (all planes' inward half-spaces).

        Uses the same winding convention as the emitter: plane normals point
        INWARD (toward brush center). A point is inside if it's on the
        inward side of ALL planes.
        """
        import math
        center = self.compute_brush_center(brush.sides)
        px, py, pz = point

        for side in brush.sides:
            if not side.plane:
                continue
            corrected = self.fix_winding(side, center)
            normal = self.compute_normal(corrected.plane)
            p1 = corrected.plane.p1
            d = normal[0] * (px - p1.x) + normal[1] * (py - p1.y) + normal[2] * (pz - p1.z)
            if d < -0.1:
                return False
        return True

    # ─── Instance expansion (§4.17) ───────────────────────────────

    def _find_displacement_for_face(self, brush_name: str, side) -> 'Displacement | None':
        """Check if a brush has a displacement on the given face.
        
        Returns the Displacement object if found, None otherwise.
        """
        if not hasattr(self, '_map') or self._map is None:
            return None
        for disp in self._map.displacements:
            if disp.base_brush_name == brush_name or disp.name == brush_name:
                return disp
        return None

    def _displacement_placement(self, disp, x: float, y: float,
                                  z: float = 0.0) -> tuple:
        """Compute world position on a displacement surface at world (x, y, z).

        Bilinearly interpolates the displacement grid to find the height
        offset at the requested world coordinates.

        BUG-BE-006: previously the function took only (x, y) and dropped
        the b-axis (Z) coordinate for X/Y-face displacements. Now takes
        a z parameter and uses it for the b-axis on X/Y-face displacements.

        BUG-BE-007: previously the normal was hardcoded to (0, 0, 1).
        Now we compute the actual face normal from the target_side's plane.

        Returns (world_pos, normal).
        """
        import math
        import sys

        # Get the base brush to find the face's startposition.
        # The startposition is the bottom-left corner of the displacement grid.
        # For a box((-256 -256 0), (256 256 8)) with face=top, startposition
        # would be (-256, -256, 8) (the min corner of the top face).

        brush = None
        for b in self._map.brushes:
            if b.name == disp.base_brush_name or b.name == disp.name:
                brush = b
                break
        if brush is None:
            return ((x, y, z), (0, 0, 1))

        # Find the face with the displacement.
        import mapdsl.midend.displacement as _disp_mod
        target_side = _disp_mod.find_displacement_face(brush, disp.face_selector)
        if target_side is None:
            return ((x, y, z), (0, 0, 1))

        # Compute the face's AABB to find startposition and quad size.
        corners = _disp_mod.compute_face_corners(target_side)
        aabb = _disp_mod.compute_face_aabb_2d(corners)

        (min_a, min_b), (max_a, max_b), (a_axis, b_axis, fixed_axis) = aabb

        grid_n = _disp_mod.grid_size(disp.power)
        quad_a = (max_a - min_a) / (grid_n - 1)
        quad_b = (max_b - min_b) / (grid_n - 1)

        # Find which grid cell (gi, gj) the world (x, y, z) falls in.
        if a_axis == 0 and b_axis == 1:
            # Z face — a=X, b=Y
            world_a = x
            world_b = y
        elif a_axis == 1 and b_axis == 2:
            # X face — a=Y, b=Z
            # BUG-BE-006: previously `world_b = 0` which dropped the Z coord
            # entirely, collapsing all placements onto the b=0 row of the
            # displacement grid. Now we use z.
            world_a = y
            world_b = z
        else:
            # Y face — a=X, b=Z
            # BUG-BE-006: same fix — use z for the b axis.
            world_a = x
            world_b = z

        # Grid coords.
        gi = (world_a - min_a) / quad_a if quad_a > 0 else 0
        gj = (world_b - min_b) / quad_b if quad_b > 0 else 0

        # Clamp to grid bounds.
        gi = max(0, min(grid_n - 1, gi))
        gj = max(0, min(grid_n - 1, gj))

        # Find the containing quad.
        gi_floor = int(gi)
        gj_floor = int(gj)
        gi_floor = min(gi_floor, grid_n - 2)
        gj_floor = min(gj_floor, grid_n - 2)

        # Local (s, t) in [0, 1] inside the quad.
        s = gi - gi_floor
        t = gj - gj_floor

        # Compute the distance at (gi, gj) using the paint operations.
        # We use the same compute_distance_grid function from displacement.py.
        distances = _disp_mod.compute_distance_grid(disp, corners, aabb, grid_n)

        # Bilinearly interpolate the 4 corner distances.
        d00 = distances[gj_floor][gi_floor]
        d10 = distances[gj_floor][gi_floor + 1]
        d01 = distances[gj_floor + 1][gi_floor]
        d11 = distances[gj_floor + 1][gi_floor + 1]

        d = (d00 * (1 - s) * (1 - t) + d10 * s * (1 - t) +
             d01 * (1 - s) * t + d11 * s * t)

        # The world position is offset along the fixed axis by `d`.
        fixed_value = sum(c[fixed_axis] for c in corners) / 4
        if fixed_axis == 2:
            # Z face: Z = base + d, X/Y unchanged.
            world_pos = (x, y, fixed_value + d)
        elif fixed_axis == 0:
            # X face: X = base + d, Y/Z unchanged.
            world_pos = (fixed_value + d, y, z)
        else:
            # Y face: Y = base + d, X/Z unchanged.
            world_pos = (x, fixed_value + d, z)

        # BUG-BE-007: previously the normal was hardcoded to (0, 0, 1)
        # regardless of face direction. Now compute the actual face normal
        # from the target_side's plane (same approach as face_ref.py uses).
        from mapdsl.midend.face_ref import compute_plane_normal
        normal = compute_plane_normal(target_side)
        return (world_pos, normal)

    def _expand_instance(self, m: MapFile, inst) -> None:
        """Expand a prefab instance: clone brushes, apply offset + param overrides.

        Args:
            m: the MapFile (cloned brushes are appended to m.brushes).
            inst: the Instance AST node.

        Parameter overrides work by re-parsing the prefab body with the
        instance's parameters bound (§9.4.5). Because the body is parsed with
        `$param` arithmetic already supported (§4.16.1), an override changes
        the emitted geometry exactly where the body uses that parameter — not
        through a guessed height scale.
        """
        import sys
        from mapdsl.frontend.ast_nodes import Brush as _Brush, Side as _Side, Plane as _Plane, Coord as _Coord

        # Look up the prefab by name.
        prefab = None
        for pf in m.prefabs:
            if pf.name == inst.prefab_name:
                prefab = pf
                break

        if prefab is None:
            print(f"instance: WARNING prefab {inst.prefab_name!r} not found",
                  file=sys.stderr)
            return

        ox, oy, oz = inst.origin.x, inst.origin.y, inst.origin.z

        # Merge default params with overrides.
        merged_params = {}
        for p in prefab.params:
            merged_params[p.name] = p.default_value
        for k, v in inst.param_overrides.items():
            merged_params[k] = v

        # Re-parse the body with this instance's params bound. Falling back to
        # the default-param AST keeps older prefabs (parsed before body tokens
        # were retained) working.
        body_brushes = prefab.brushes
        body_entities = prefab.entities
        if getattr(prefab, 'body_tokens', None):
            from mapdsl.frontend.parser import Parser as _Parser
            sub = _Parser(list(prefab.body_tokens))
            sub.variables.update(merged_params)
            sub.fgd = getattr(self, 'fgd', None)
            sub_map = sub.parse()
            for e in sub_map.errors:
                if e.severity != 'info':
                    print(f"instance {inst.prefab_name!r}: {e.format()}",
                          file=sys.stderr)
            body_brushes = sub_map.brushes
            body_entities = sub_map.entities

        def offset_brush(brush, prefix: str):
            """Clone `brush` translated by the instance origin."""
            new_sides = []
            for side in brush.sides:
                if not side.plane:
                    new_sides.append(_Side(plane=None, material=side.material))
                    continue
                p1, p2, p3 = side.plane.p1, side.plane.p2, side.plane.p3
                new_sides.append(_Side(
                    plane=_Plane(_Coord(p1.x + ox, p1.y + oy, p1.z + oz),
                                 _Coord(p2.x + ox, p2.y + oy, p2.z + oz),
                                 _Coord(p3.x + ox, p3.y + oy, p3.z + oz)),
                    material=side.material,
                    uaxis=side.uaxis, vaxis=side.vaxis,
                    rotation=side.rotation, lightmapscale=side.lightmapscale,
                    smoothing_groups=side.smoothing_groups,
                ))
            return _Brush(
                name=f"{prefix}{brush.name}" if brush.name else None,
                sides=new_sides,
                func=brush.func, grid=brush.grid,
                helper_params=dict(brush.helper_params),
            )

        prefix = f"{prefab.name}_"
        for brush in body_brushes:
            m.brushes.append(offset_brush(brush, prefix))

        # Clone entities (point entities get offset too; brush entities carry
        # their solids along).
        for ent in body_entities:
            from mapdsl.frontend.ast_nodes import Entity as _Entity, KeyValue as _KV
            new_kvs = []
            for kv in ent.keyvalues:
                if kv.key == 'origin':
                    try:
                        parts = kv.value.split()
                        if len(parts) == 3:
                            new_kvs.append(_KV(
                                'origin',
                                f"{float(parts[0]) + ox:.6g} "
                                f"{float(parts[1]) + oy:.6g} "
                                f"{float(parts[2]) + oz:.6g}"))
                            continue
                    except (ValueError, IndexError):
                        pass
                new_kvs.append(_KV(kv.key, kv.value))
            new_ent = _Entity(
                classname=ent.classname,
                name=ent.name,
                keyvalues=new_kvs,
                spawnflags=ent.spawnflags,
                brushes=[offset_brush(b, prefix) for b in ent.brushes],
            )
            m.entities.append(new_ent)

        print(f"instance: expanded prefab {inst.prefab_name!r} at "
              f"({ox:.0f} {oy:.0f} {oz:.0f}) — "
              f"{len(body_brushes)} brushes, {len(body_entities)} entities",
              file=sys.stderr)

    def emit_world(self, brushes: list[Brush], header: dict) -> str:
        lines = ["\tworld"]
        lines.append("\t{")
        # World block uses an entity_id (per spec §11.1: world is entity 1).
        lines.append(f'\t\t"id" "{self.alloc_entity_id()}"')
        lines.append(f'\t\t"mapversion" "{header.get("mapversion", "0")}"')

        if 'skyname' in header:
            lines.append(f'\t\t"skyname" "{header["skyname"]}"')
        if 'maxpropscreenwidth' in header:
            lines.append(f'\t\t"maxpropscreenwidth" "{header["maxpropscreenwidth"]}"')
        if 'detailmaterial' in header:
            lines.append(f'\t\t"detailmaterial" "{header["detailmaterial"]}"')
        if 'detailvbsp' in header:
            lines.append(f'\t\t"detailvbsp" "{header["detailvbsp"]}"')

        lines.append('\t\t"classname" "worldspawn"')

        # Editor group metadata: the solids/entities in the group carry
        # "groupid" N in their editor blocks; Hammer needs the matching group
        # block here.
        for _gname, gid in self._group_ids.items():
            lines.append("\t\tgroup")
            lines.append("\t\t{")
            lines.append(f'\t\t\t"id" "{gid}"')
            lines.append("\t\t\teditor")
            lines.append("\t\t\t{")
            lines.append('\t\t\t\t"color" "0 160 249"')
            lines.append('\t\t\t\t"visgroupshown" "1"')
            lines.append('\t\t\t\t"visgroupautoshown" "1"')
            lines.append("\t\t\t}")
            lines.append("\t\t}")

        for brush in brushes:
            lines.append(self.emit_solid(brush, "\t\t"))

        lines.append("\t}")
        return "\n".join(lines)

    def emit_cameras(self, cameras: list[Camera]) -> str:
        if not cameras:
            return ""
        lines = ["\tcameras"]
        lines.append("\t{")
        lines.append('\t\t"activecamera" "0"')
        lines.append(f'\t\t"count" "{len(cameras)}"')
        for i, cam in enumerate(cameras):
            lines.append(f'\t\tcamera{i + 1}')
            lines.append('\t\t{')
            lines.append(f'\t\t\t"position" "[{self.format_coord(cam.pos)} 1]"')
            lines.append(f'\t\t\t"look" "[{self.format_coord(cam.look)} 1]"')
            lines.append('\t\t}')
        lines.append('\t}')
        return "\n".join(lines)

    def emit_cordons(self, cordons: list[Cordon]) -> str:
        if not cordons:
            return ""
        # Spec: modern VMF uses plural `cordons` block with multiple `cordon` children.
        lines = ["\tcordons"]
        lines.append("\t{")
        lines.append(f'\t\t"active" "1"')
        lines.append(f'\t\t"count" "{len(cordons)}"')
        for cordon in cordons:
            lines.append("\t\tcordon")
            lines.append("\t\t{")
            lines.append(f'\t\t\t"mins" "({self.format_coord(cordon.mins)})"')
            lines.append(f'\t\t\t"maxs" "({self.format_coord(cordon.maxs)})"')
            lines.append(f'\t\t\t"active" "{"1" if cordon.active else "0"}"')
            lines.append("\t\t}")
        lines.append("\t}")
        return "\n".join(lines)

    def emit_visgroups(self, scatters: list, user_visgroups: list = None) -> str:
        """Emit the visgroups block.

        Two sources: (1) scatter blocks auto-create one visgroup each.
        (2) User-defined `visgroup "name" { ... }` declarations (§4.12).
        """
        has_scatter = any(sc.visgroup_id is not None for sc in scatters)
        has_user = bool(user_visgroups)
        if not has_scatter and not has_user:
            return ""
        lines = ["visgroups"]
        lines.append("\t{")
        for sc in scatters:
            if sc.visgroup_id is None:
                continue
            from mapdsl.midend.scatter import hsv_to_rgb
            hue = (sc.visgroup_id * 47) % 360
            r, g, b = hsv_to_rgb(hue, 0.85, 0.95)
            lines.append("\t\tvisgroup")
            lines.append("\t\t{")
            lines.append(f'\t\t\t"name" "{sc.name}_scatter"')
            lines.append(f'\t\t\t"visgroupid" "{sc.visgroup_id}"')
            lines.append(f'\t\t\t"color" "{r} {g} {b}"')
            lines.append("\t\t}")
        if has_user:
            # Avoid ID collision with scatter-allocated visgroup IDs:
            # seed our counter past the highest scatter ID before allocating
            # user visgroup IDs. (Scatter IDs are 1..N for N scatters.)
            if scatters:
                max_scatter_id = max(
                    (sc.visgroup_id for sc in scatters if sc.visgroup_id is not None),
                    default=0,
                )
                if self.visgroup_id <= max_scatter_id:
                    self.visgroup_id = max_scatter_id + 1
            for vg in user_visgroups:
                # Respect an explicit 'visgroupid' if the caller set one
                # (used by vmf_to_mapdsl.py --debug-visgroups to force
                # IDs 1=Recovered and 2=Not Recovered so brushes can be
                # tagged with the matching visgroupid at parse time).
                explicit_vid = vg.get('visgroupid')
                if explicit_vid is not None:
                    vid = int(explicit_vid)
                    # Keep the emitter's counter in sync so a subsequent
                    # alloc_visgroup_id() won't collide with our explicit ID.
                    if self.visgroup_id <= vid:
                        self.visgroup_id = vid + 1
                else:
                    vid = self.alloc_visgroup_id()
                color = vg.get('color', '128 128 128')
                lines.append("\t\tvisgroup")
                lines.append("\t\t{")
                lines.append(f'\t\t\t"name" "{vg["name"]}"')
                lines.append(f'\t\t\t"visgroupid" "{vid}"')
                lines.append(f'\t\t\t"color" "{color}"')
                lines.append("\t\t}")
        lines.append("\t}")
        return "\n".join(lines)

    def emit(self, m: MapFile) -> str:
        parts = []
        self._plane_conflicts = []
        self._map = m  # Store for use by _find_displacement_for_face etc.
        # Assign editor group ids up front: solids/entities are emitted before
        # the world's group metadata, and both need the same numbers.
        self._group_ids = {}
        for _item in list(m.brushes) + list(m.entities):
            _gname = getattr(_item, "group", None)
            if _gname and _gname not in self._group_ids:
                self._group_ids[_gname] = len(self._group_ids) + 1

        # Apply the file's grid configuration. Spec §13: the `default` grid
        # is the file's active grid for snapping. Per-brush `grid = name`
        # attributes can override on a per-brush basis.
        # Set defaults from header / grids block before any emission.
        if m.grids and 'default' in m.grids:
            self.default_grid = float(m.grids['default'])
        elif 'grid' in m.header:
            try:
                self.default_grid = float(m.header['grid'])
            except (ValueError, TypeError):
                pass

        # Phase 5 §4.11: process displacements FIRST (before scatter expansion).
        # This ensures that inline base = box(...) displacement brushes are
        # materialized into m.brushes BEFORE scatter tries to find them.
        self._disp_by_brush: dict[str, list] = {}
        for disp in m.displacements:
            if disp.base_brush_name:
                self._disp_by_brush.setdefault(disp.base_brush_name, []).append(disp)
            elif disp.base_inline_sides:
                from mapdsl.frontend.ast_nodes import Brush as _Brush
                new_brush = _Brush(name=disp.name, sides=disp.base_inline_sides)
                if disp.mat:
                    # BUG-BE-008: previously this applied disp.mat to ALL
                    # sides of the inline base brush, including the 5 non-
                    # displacement faces. VBSP would then treat those faces
                    # as visible blend surfaces, causing unintended textured
                    # walls inside the brush (and possible leak warnings if
                    # the blend material is non-solid).
                    # Now: find the displacement face and apply disp.mat
                    # only to that face; set the other 5 to tools/toolsnodraw
                    # (Source convention for displacement base brushes).
                    # Sides explicitly marked by the user via face override
                    # (side._explicit_mat = True) keep their material.
                    import mapdsl.midend.displacement as _disp_mod
                    disp_face = _disp_mod.find_displacement_face(
                        new_brush, disp.face_selector)
                    for s in new_brush.sides:
                        if disp_face is not None and s is disp_face:
                            s.material = disp.mat
                            s._explicit_mat = True
                        elif not getattr(s, '_explicit_mat', False):
                            # Non-displacement face that the user didn't
                            # explicitly assign — set to nodraw.
                            s.material = "tools/toolsnodraw"
                m.brushes.append(new_brush)
                self._disp_by_brush.setdefault(disp.name, []).append(disp)
            else:
                import sys
                print(f"displacement: WARNING displacement {disp.name!r} has "
                      f"no base — skipped.", file=sys.stderr)

        # Phase 5: expand scatter blocks AFTER displacements are materialized.
        try:
            import mapdsl.midend.scatter as _scatter_mod
            warnings = _scatter_mod.expand_all_scatters(m)
            for w in warnings:
                import sys
                print(f"scatter: {w}", file=sys.stderr)
        except ImportError:
            pass

        # Phase 5 §4.17: expand instances (prefab instantiations) BEFORE
        # skybox generation and spawn validation — instance-added brushes
        # must be inside the skybox AABB, and instance-added spawns must
        # be validated too. Each instance clones the prefab's brushes,
        # applies parameter overrides, and offsets all plane points by
        # the instance's origin.
        for inst in m.instances:
            self._expand_instance(m, inst)

        # Auto-skybox: if the header has `skybox = auto`, generate 6 skybox
        # walls around the AABB of all existing brushes (now including any
        # instance-added brushes).
        if m.header.get('skybox') == 'auto' or m.header.get('auto_skybox'):
            self._generate_skybox(m)

        # Validate player spawn positions (check if inside world brushes).
        # Run AFTER instance expansion so instance-added spawns are checked too.
        spawn_errors = self._validate_player_spawns(m)
        m.errors.extend(spawn_errors)

        # Validate entity output connections (warn on dangling targets).
        try:
            from mapdsl.midend.reachability import validate_outputs
            output_errors = validate_outputs(m)
            m.errors.extend(output_errors)
        except ImportError:
            pass

        # Validate reachability: trace paths from info_player_start to each
        # reach_point. Warns if no plausible path exists (walls blocking,
        # ledges too high, gaps too wide, holes too small).
        if m.reach_points:
            try:
                from mapdsl.midend.reachability import validate_reachability
                reach_errors = validate_reachability(m, self)
                m.errors.extend(reach_errors)
            except Exception as e:
                import sys
                print(f"reachability: validation failed: {e}", file=sys.stderr)

        # Validate spawn facing: warn if a player_spawn faces a wall within 64 HU.
        try:
            from mapdsl.midend.reachability import validate_spawn_facing
            facing_errors = validate_spawn_facing(m)
            m.errors.extend(facing_errors)
        except Exception as e:
            import sys
            print(f"reachability: spawn-facing check failed: {e}", file=sys.stderr)


        # versioninfo
        parts.append("versioninfo")
        parts.append("{")
        parts.append('\t"editorversion" "400"')
        parts.append('\t"editorbuild" "9200"')
        parts.append('\t"mapversion" "' + str(m.header.get('mapversion', '1')) + '"')
        parts.append('\t"formatversion" "100"')
        parts.append('\t"prefab" "0"')
        parts.append("}")
        parts.append("")

        # visgroups (Phase 5: emit one per scatter block)
        visgroups_text = self.emit_visgroups(m.scatters, m.visgroups)
        parts.append(visgroups_text if visgroups_text else "visgroups\n{\n}")
        parts.append("")

        # viewsettings
        parts.append("viewsettings")
        parts.append("{")
        parts.append('\t"bSnapToGrid" "1"')
        parts.append('\t"bShowGrid" "1"')
        grid_size = m.grids.get('default', m.header.get('grid', '16'))
        parts.append(f'\t"nGridSpacing" "{int(grid_size)}"')
        parts.append('\t"bShow3DGrid" "0"')
        parts.append("}")
        parts.append("")

        # world
        # Filter out CSG-consumed brushes (input brushes that were subtracted/intersected/etc).
        # These are marked with _csg_consumed = True in helper_params by the parser.
        #
        # Debug-mode (--debug-visgroups): keep func_detail brushes in the
        # world block so each one can be individually tagged with its own
        # visgroupid. Otherwise they'd be re-wrapped into a single
        # func_detail entity and we'd lose per-brush visgroup control.
        if getattr(self, '_debug_no_func_detail_wrap', False):
            world_brushes = [b for b in m.brushes
                             if not b.helper_params.get('_csg_consumed', False)]
            detail_brushes = []
        else:
            world_brushes = [b for b in m.brushes
                             if b.func != 'detail'
                             and not b.helper_params.get('_csg_consumed', False)]
            detail_brushes = [b for b in m.brushes if b.func == 'detail']
        parts.append(self.emit_world(world_brushes, m.header))
        parts.append("")

        # entities
        for ent in m.entities:
            parts.append(self.emit_entity(ent))
            parts.append("")

        # func_detail
        if detail_brushes:
            detail_ent = Entity(classname='func_detail')
            detail_ent.brushes = detail_brushes
            parts.append(self.emit_entity(detail_ent))
            parts.append("")

        # cameras
        cam_text = self.emit_cameras(m.cameras)
        if cam_text:
            parts.append(cam_text)
            parts.append("")

        # cordons
        cordon_text = self.emit_cordons(m.cordons)
        if cordon_text:
            parts.append(cordon_text)
            parts.append("")

        # Validate VMF output for degenerate faces and duplicate planes
        vmf_text = "\n".join(parts)
        m.errors.extend(self._validate_vmf_faces(vmf_text))
        m.errors.extend(self._validate_brush_planes(vmf_text))
        m.errors.extend(self._validate_named_lights(m))
        for brush_name, conflict in self._plane_conflicts:
            label = f"brush {brush_name!r}" if brush_name else "an unnamed brush"
            m.errors.append(CompileError(
                severity="warning",
                class_name="duplicate_plane_merge_conflict",
                message=(
                    f"{label} has coplanar sides whose materials differ "
                    f"({conflict['kept_material']!r} vs "
                    f"{conflict['dropped_material']!r}); kept the first. "
                    "A VMF brush cannot give one plane two materials."
                ),
            ))

        return vmf_text


def emit_vmf(m: MapFile) -> str:
    """Convenience: emit a MapFile to VMF text.

    Constructs a VMFEmitter with the file's grid configuration and calls emit().
    """
    # Pull grid config from the MapFile.
    grids = dict(m.grids) if m.grids else {}
    default_grid = 16.0
    if grids and 'default' in grids:
        default_grid = float(grids['default'])
    elif 'grid' in m.header:
        try:
            default_grid = float(m.header['grid'])
        except (ValueError, TypeError):
            pass
    return VMFEmitter(grids=grids, default_grid=default_grid).emit(m)
