"""VMF parser and brush-to-polyhedron converter.

Each VMF `solid` block contains multiple `side` blocks. Each `side` declares
a plane via three points:

    side {
        "plane" "(x1 y1 z1) (x2 y2 z2) (x3 y3 z3)"
        "material" "..."
        ...
    }

A brush is the intersection of the half-spaces defined by these planes.
We use scipy's HalfspaceIntersection + ConvexHull to convert a list of
planes into a watertight triangle mesh (trimesh.Trimesh).

Half-space convention:
    Each plane is converted to (A, B, C, D) where Ax + By + Cz + D <= 0
    is the INSIDE of the brush. The half-space normals point OUTWARD.

    Source VMF uses outward-facing normals (the order of the three plane
    points follows the right-hand rule, with the normal pointing away from
    the brush interior). We still re-orient everything against the brush
    centroid to be robust against author mistakes.
"""
from __future__ import annotations

import dataclasses
import re
from typing import Iterator

import numpy as np
import trimesh
from scipy.optimize import linprog
from scipy.spatial import ConvexHull, HalfspaceIntersection
from trimesh import repair


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclasses.dataclass
class Side:
    """One face of a brush, defined by 3 plane points and a material."""
    p1: np.ndarray
    p2: np.ndarray
    p3: np.ndarray
    material: str = ""
    side_id: int = 0
    # Optional displacement info (parsed from VMF dispinfo block)
    dispinfo: dict = None


@dataclasses.dataclass
class Solid:
    """A brush = list of sides + the entity that owns it."""
    sides: list[Side]
    solid_id: int = 0
    entity_classname: str = "worldspawn"
    entity_targetname: str = ""
    entity_origin: np.ndarray = dataclasses.field(
        default_factory=lambda: np.zeros(3))


@dataclasses.dataclass
class Camera:
    """A Hammer editor camera (position + look-at target).

    VMF stores these as:
        camera1 {
            "position" "[x y z 1]"
            "look"     "[x y z 1]"
        }
    The trailing '1' is a homogeneous-coordinate w; we drop it.
    """
    pos: np.ndarray
    look: np.ndarray
    index: int = 1   # Hammer numbers cameras 1..N


# ---------------------------------------------------------------------------
# Tiny recursive-descent VMF parser
# ---------------------------------------------------------------------------
#
# The VMF format is brace-delimited with `"key" "value"` pairs and named
# children. Regex-based parsing works for small files but breaks on nested
# blocks; this hand-rolled parser handles arbitrary nesting correctly.

class _Tokenizer:
    """Splits VMF text into a stream of tokens: '{', '}', quoted strings,
    or barewords (block names like `world`, `solid`, `entity`, `side`).

    VMF has three kinds of tokens:
      - Quoted strings:   "key" "value" "material"  etc.
      - Barewords:        world entity solid side editor cameras versioninfo
                          (block names, never inside quotes)
      - Braces:           { }
    Comments are not part of the VMF spec but we strip C++-style // and /* */
    to be safe.
    """

    # Match a quoted string, a brace, or a bareword (letters/digits/underscore).
    _TOKEN_RE = re.compile(
        r'"([^"]*)"'           # group 1: quoted string content
        r'|(\{|\})'             # group 2: brace
        r'|([A-Za-z_][A-Za-z0-9_]*)'  # group 3: bareword
    )

    def __init__(self, text: str):
        self._text = text
        self._tokens: list[str] = []
        for m in self._TOKEN_RE.finditer(text):
            if m.group(1) is not None:
                self._tokens.append(m.group(1))
            elif m.group(2) is not None:
                self._tokens.append(m.group(2))
            else:
                self._tokens.append(m.group(3))
        self._i = 0

    def peek(self) -> str | None:
        return self._tokens[self._i] if self._i < len(self._tokens) else None

    def next(self) -> str | None:
        tok = self.peek()
        self._i += 1
        return tok


def _parse_block(tok: _Tokenizer) -> tuple[dict, list[str]]:
    """Parse a `{ ... }` block. Returns (keyvalues, child_block_names).

    A block can contain:
      "key" "value"          -> stored in keyvalues dict
      name { ... }           -> child block; we recurse and store its
                                 contents under keyvalues[name]
    The block we already opened ('{') has been consumed by the caller.
    """
    keyvalues: dict[str, object] = {}
    children: list[tuple[str, dict | list]] = []

    while True:
        tok1 = tok.next()
        if tok1 is None:
            raise ValueError("unexpected EOF inside block")
        if tok1 == "}":
            break
        # tok1 is a string — either a key (followed by value) or a child name
        tok2 = tok.next()
        if tok2 is None:
            raise ValueError("unexpected EOF after key/child name")
        if tok2 == "{":
            # Child block
            child_kv, child_names = _parse_block(tok)
            keyvalues.setdefault(tok1, []).append((child_kv, child_names))
        else:
            # Key-value pair
            keyvalues[tok1] = tok2

    # Compute the list of distinct child block names for caller convenience
    child_names = sorted({k for k, v in keyvalues.items()
                          if isinstance(v, list)})
    return keyvalues, child_names


def _parse_root(text: str) -> dict[str, list]:
    """Parse a full VMF file. Returns {block_name: [list of parsed blocks]}."""
    tok = _Tokenizer(text)
    root: dict[str, list] = {}
    while True:
        name = tok.next()
        if name is None:
            break
        if name in ("{", "}"):
            raise ValueError(f"unexpected '{name}' at top level")
        brace = tok.next()
        if brace != "{":
            raise ValueError(f"expected '{{' after '{name}', got {brace!r}")
        kv, _child_names = _parse_block(tok)
        root.setdefault(name, []).append(kv)
    return root


# ---------------------------------------------------------------------------
# Vector / plane helpers
# ---------------------------------------------------------------------------

def _vec(s: str) -> np.ndarray:
    """Parse 'x y z' into a float32 numpy array."""
    return np.array([float(x) for x in s.split()], dtype=np.float64)


_PLANE_RE = re.compile(
    r'\(\s*([^)]+)\s*\)\s*\(\s*([^)]+)\s*\)\s*\(\s*([^)]+)\s*\)'
)


def _parse_plane(plane_str: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Parse '(x1 y1 z1) (x2 y2 z2) (x3 y3 z3)' into three numpy vectors."""
    m = _PLANE_RE.search(plane_str)
    if not m:
        raise ValueError(f"bad plane string: {plane_str!r}")
    return _vec(m.group(1)), _vec(m.group(2)), _vec(m.group(3))


# ---------------------------------------------------------------------------
# Displacement parsing + tessellation
# ---------------------------------------------------------------------------

def _disp_row_block(disp_kv: dict, name: str) -> tuple[dict, list[str]]:
    """Return (kv dict, row strings) for a `name { "row0" "..." }` sub-block.

    Rows are returned verbatim, in `row0..rowN` order, because the reverse
    converter writes them straight back into MapDSL (round-trip fidelity needs
    the original text, not a re-formatted grid).
    """
    entries = disp_kv.get(name)
    if not entries:
        return {}, []
    block = entries[0][0] if isinstance(entries[0], tuple) else entries[0]
    if not isinstance(block, dict):
        return {}, []
    rows = []
    while f"row{len(rows)}" in block:
        rows.append(block[f"row{len(rows)}"])
    return block, rows


def _parse_dispinfo(disp_kv: dict) -> dict:
    """Parse a `dispinfo { ... }` block from a VMF side.

    Everything Source stores is kept: the grid rows verbatim (so the reverse
    converter can write them back untouched) plus the decoded grids the
    preview tessellator uses.

    Returns a dict with:
      - power, grid_n
      - startposition: np.ndarray (3,)
      - normals: list of lists of [nx, ny, nz] (grid_n × grid_n)
      - distances: list of lists of float (grid_n × grid_n)
      - alphas: list of lists of int (grid_n × grid_n)
      - *_rows: the raw row strings (normals, distances, alphas,
                triangle_tags, offsets, offset_normals)
      - allowed_verts: raw quoted entries, in document order
      - elevation, subdiv, flags
    """
    import re

    power = int(float(disp_kv.get("power", "3")))
    grid_n = (1 << power) + 1  # 2^power + 1

    # Parse startposition: "[-256 -256 8 1]"
    startpos_str = disp_kv.get("startposition", "[0 0 0 1]")
    nums = re.findall(r'-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?', startpos_str)
    if len(nums) >= 3:
        startpos = np.array([float(x) for x in nums[:3]], dtype=np.float64)
    else:
        startpos = np.zeros(3)

    def _grid(rows, per_vertex, cast, default):
        grid = []
        for i in range(grid_n):
            row_str = rows[i] if i < len(rows) else ""
            try:
                vals = [cast(x) for x in row_str.split()]
            except ValueError:
                vals = []
            row = []
            for j in range(grid_n):
                idx = j * per_vertex
                if idx + per_vertex <= len(vals):
                    chunk = vals[idx:idx + per_vertex]
                    row.append(chunk[0] if per_vertex == 1 else chunk)
                else:
                    row.append(default() if callable(default) else default)
            grid.append(row)
        return grid

    _nk, normals_rows = _disp_row_block(disp_kv, "normals")
    _dk, distances_rows = _disp_row_block(disp_kv, "distances")
    _ak, alphas_rows = _disp_row_block(disp_kv, "alphas")
    __, triangle_tags_rows = _disp_row_block(disp_kv, "triangle_tags")
    _ok, offsets_rows = _disp_row_block(disp_kv, "offsets")
    _onk, offset_normals_rows = _disp_row_block(disp_kv, "offset_normals")

    normals = _grid(normals_rows, 3, float, lambda: [0.0, 0.0, 1.0])
    distances = _grid(distances_rows, 1, float, 0.0)
    alphas = _grid(alphas_rows, 1, lambda x: int(float(x)), 0)

    allowed_verts = []
    av_entries = disp_kv.get("allowed_verts")
    if av_entries:
        av_block = av_entries[0][0] if isinstance(av_entries[0], tuple) else av_entries[0]
        if isinstance(av_block, dict):
            for k, v in av_block.items():
                allowed_verts.append(k)
                if v != "":
                    allowed_verts.append(v)

    return {
        "power": power,
        "grid_n": grid_n,
        "startposition": startpos,
        "normals": normals,
        "distances": distances,
        "alphas": alphas,
        "normals_rows": normals_rows,
        "distances_rows": distances_rows,
        "alphas_rows": alphas_rows,
        "triangle_tags_rows": triangle_tags_rows,
        "offsets_rows": offsets_rows,
        "offset_normals_rows": offset_normals_rows,
        "allowed_verts": allowed_verts,
        "elevation": float(disp_kv.get("elevation", "0") or 0),
        "subdiv": str(disp_kv.get("subdiv", "0")).strip() not in ("", "0"),
        "flags": int(float(disp_kv.get("flags", "0") or 0)),
    }


def tessellate_displacement(side: Side) -> trimesh.Trimesh:
    """Tessellate a displacement face into a height-mapped mesh.

    Takes a Side that has `dispinfo` set, and generates a trimesh.Trimesh
    where each grid vertex is displaced along its normal by its distance.

    The displacement grid is (2^power + 1) × (2^power + 1) vertices.
    Quad size = face_width / (2^power).

    For each vertex (i, j):
      base_pos = startposition + i * quad_u + j * quad_v
      world_pos = base_pos + normal[i][j] * distance[i][j]

    Returns a Trimesh with the tessellated surface (2 triangles per quad).
    """
    disp = side.dispinfo
    if disp is None:
        return None

    grid_n = disp["grid_n"]
    startpos = disp["startposition"]
    normals = disp["normals"]
    distances = disp["distances"]

    if not normals or not distances:
        return None

    # Compute the face's U and V directions from the plane points.
    # The startposition tells us where the grid origin is.
    # We need two orthogonal directions in the face plane.
    p1, p2, p3 = side.p1, side.p2, side.p3
    # Face normal (outward).
    v1 = p2 - p1
    v2 = p3 - p2
    face_normal = np.cross(v1, v2)
    fn_len = np.linalg.norm(face_normal)
    if fn_len < 1e-9:
        return None
    face_normal = face_normal / fn_len

    # Determine the dominant axis to find U and V.
    abs_n = np.abs(face_normal)
    if abs_n[2] >= abs_n[0] and abs_n[2] >= abs_n[1]:
        # Z face — U=X, V=Y
        u_axis = np.array([1.0, 0.0, 0.0])
        v_axis = np.array([0.0, 1.0, 0.0])
    elif abs_n[0] >= abs_n[1]:
        # X face — U=Y, V=Z
        u_axis = np.array([0.0, 1.0, 0.0])
        v_axis = np.array([0.0, 0.0, 1.0])
    else:
        # Y face — U=X, V=Z
        u_axis = np.array([1.0, 0.0, 0.0])
        v_axis = np.array([0.0, 0.0, 1.0])

    # Compute quad size from the face AABB.
    pts = [p1, p2, p3]
    if abs_n[2] >= abs_n[0] and abs_n[2] >= abs_n[1]:
        u_vals = [p[0] for p in pts]
        v_vals = [p[1] for p in pts]
    elif abs_n[0] >= abs_n[1]:
        u_vals = [p[1] for p in pts]
        v_vals = [p[2] for p in pts]
    else:
        u_vals = [p[0] for p in pts]
        v_vals = [p[2] for p in pts]
    face_u = max(u_vals) - min(u_vals)
    face_v = max(v_vals) - min(v_vals)
    quad_u = face_u / (grid_n - 1)
    quad_v = face_v / (grid_n - 1)

    # Generate vertices.
    verts = []
    for i in range(grid_n):
        for j in range(grid_n):
            # Base position on the face grid.
            base = startpos + u_axis * (j * quad_u) + v_axis * (i * quad_v)

            # Apply displacement: move along the normal by the distance.
            if i < len(normals) and j < len(normals[i]):
                n = np.array(normals[i][j])
                d = distances[i][j] if i < len(distances) and j < len(distances[i]) else 0.0
                world_pos = base + n * d
            else:
                world_pos = base

            verts.append(world_pos)

    # Generate triangle faces (2 per quad).
    faces = []
    for i in range(grid_n - 1):
        for j in range(grid_n - 1):
            # Vertex indices for this quad:
            #   v00 = i * grid_n + j
            #   v01 = i * grid_n + (j + 1)
            #   v10 = (i + 1) * grid_n + j
            #   v11 = (i + 1) * grid_n + (j + 1)
            v00 = i * grid_n + j
            v01 = i * grid_n + (j + 1)
            v10 = (i + 1) * grid_n + j
            v11 = (i + 1) * grid_n + (j + 1)
            # Two triangles per quad. Winding: CCW when viewed from above
            # (from +Z looking down) so normals point up.
            faces.append([v00, v01, v11])
            faces.append([v00, v11, v10])

    verts = np.array(verts, dtype=np.float64)
    faces = np.array(faces, dtype=np.int64)

    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
    from trimesh import repair
    repair.fix_winding(mesh)
    repair.fix_normals(mesh)
    return mesh


# ---------------------------------------------------------------------------
# Block walker: pull solids + entities out of the parsed tree
# ---------------------------------------------------------------------------

def _iter_solids_in_block(block: dict, classname: str, origin: np.ndarray,
                           targetname: str = "") -> Iterator[Solid]:
    """Yield Solid objects from a parsed world or entity block.

    Handles three cases for the "solid" key:
      1. List of (kv, child_names) tuples — inline brush blocks
         (`solid { side {...} side {...} }`). This is what func_door and
         other brush entities have.
      2. A string value — point entities like prop_static have
         `"solid" "6"` as a keyvalue referencing a collision model index
         defined elsewhere. We skip these — they're not world geometry.
      3. Missing — no solids in this block (typical for point entities).
    """
    raw_solids = block.get("solid", [])
    # If it's a string (case 2), skip — no inline solids to iterate.
    if isinstance(raw_solids, str):
        return
    # Otherwise it's a list of (kv, child_names) tuples.
    for entry in raw_solids:
        if isinstance(entry, tuple):
            solid_kv = entry[0]
        elif isinstance(entry, dict):
            solid_kv = entry
        else:
            continue   # skip any other unexpected types
        sides: list[Side] = []
        raw_sides = solid_kv.get("side", [])
        if isinstance(raw_sides, str):
            continue   # malformed: no actual side blocks
        for side_entry in raw_sides:
            if isinstance(side_entry, tuple):
                side_kv = side_entry[0]
            else:
                side_kv = side_entry
            plane_str = side_kv.get("plane", "")
            p1, p2, p3 = _parse_plane(plane_str)
            
            # Parse displacement info if present.
            disp = None
            disp_entries = side_kv.get("dispinfo", [])
            if disp_entries:
                # dispinfo is stored as a list of (kv_dict, child_names) tuples.
                if isinstance(disp_entries, list) and disp_entries:
                    disp_kv = disp_entries[0][0] if isinstance(disp_entries[0], tuple) else disp_entries[0]
                    if isinstance(disp_kv, dict):
                        disp = _parse_dispinfo(disp_kv)
            
            sides.append(Side(
                p1=p1, p2=p2, p3=p3,
                material=side_kv.get("material", ""),
                side_id=int(side_kv.get("id", "0")),
                dispinfo=disp,
            ))
        yield Solid(
            sides=sides,
            solid_id=int(solid_kv.get("id", "0")),
            entity_classname=classname,
            entity_targetname=targetname,
            entity_origin=origin.copy(),
        )


def parse_vmf(path_or_text: str, is_path: bool = True) -> list[Solid]:
    """Parse a VMF file and return all solids (world + entities).

    Args:
        path_or_text: file path if is_path else VMF text directly.
        is_path: whether the first arg is a path.

    Returns:
        list of Solid objects. Each solid carries its entity_origin so
        brush-entity geometry is positioned correctly.
    """
    if is_path:
        with open(path_or_text, "r", encoding="utf-8") as f:
            text = f.read()
    else:
        text = path_or_text

    root = _parse_root(text)
    solids: list[Solid] = []

    # World solids
    for world_kv in root.get("world", []):
        # World block has no entity_origin offset.
        solids.extend(_iter_solids_in_block(
            world_kv, classname=world_kv.get("classname", "worldspawn"),
            origin=np.zeros(3),
            targetname=world_kv.get("targetname", ""),
        ))

    # Entity solids (func_door, func_brush, etc.)
    for ent_kv in root.get("entity", []):
        classname = ent_kv.get("classname", "")
        origin_str = ent_kv.get("origin", "0 0 0")
        try:
            origin = _vec(origin_str)
        except (ValueError, AttributeError):
            origin = np.zeros(3)
        targetname = ent_kv.get("targetname", "")
        solids.extend(_iter_solids_in_block(
            ent_kv, classname=classname, origin=origin,
            targetname=targetname,
        ))

    return solids


# ---------------------------------------------------------------------------
# Point-entity (prop_static) parsing — for visualizing scatter placements
# ---------------------------------------------------------------------------

@dataclasses.dataclass
class PropEntity:
    """A point entity (typically prop_static) with a world-space origin.

    The preview renderer can't load .mdl models, so we just draw a small
    colored square at each prop's origin to indicate where it was placed.
    Color comes from the entity's editor.visgroupid (assigned by the
    scatter emitter to match the source scatter block).
    """
    classname: str
    origin: np.ndarray
    model: str = ""
    visgroup_id: int = 0
    visgroup_color: tuple = (0, 255, 0)


def parse_prop_entities(path: str) -> list[PropEntity]:
    """Parse a VMF file and return all point entities (no brushes).

    Returns only entities that have an `origin` keyvalue and no inline
    `solid` blocks. Skips brush entities (func_door, func_brush, etc.)
    which are already covered by parse_vmf() as world geometry.
    """
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    root = _parse_root(text)

    props: list[PropEntity] = []
    for ent_kv in root.get("entity", []):
        # Skip brush entities (they have inline solids).
        if ent_kv.get("solid") and not isinstance(ent_kv.get("solid"), str):
            # Has inline solid blocks — this is a brush entity.
            continue
        # Skip if there's no origin (some entities don't have one).
        origin_str = ent_kv.get("origin", "")
        if not origin_str:
            continue
        try:
            origin = _vec(origin_str)
        except (ValueError, AttributeError):
            continue

        # Look for editor.visgroupid
        visgroup_id = 0
        visgroup_color = (0, 255, 0)
        editor_kv = ent_kv.get("editor", [])
        # editor is stored as a list of (kv_dict, child_names) tuples.
        if editor_kv and isinstance(editor_kv, list) and editor_kv[0]:
            ed = editor_kv[0][0] if isinstance(editor_kv[0], tuple) else editor_kv[0]
            if isinstance(ed, dict):
                vg = ed.get("visgroupid", "0")
                try:
                    visgroup_id = int(vg)
                except (ValueError, TypeError):
                    visgroup_id = 0
                color_str = ed.get("color", "0 255 0")
                try:
                    parts = [int(x) for x in color_str.split()]
                    if len(parts) >= 3:
                        visgroup_color = (parts[0], parts[1], parts[2])
                except (ValueError, AttributeError):
                    pass

        props.append(PropEntity(
            classname=ent_kv.get("classname", ""),
            origin=origin,
            model=ent_kv.get("model", ""),
            visgroup_id=visgroup_id,
            visgroup_color=visgroup_color,
        ))
    return props


# ---------------------------------------------------------------------------
# Brush -> polyhedron conversion
# ---------------------------------------------------------------------------

class BrushGeometryError(ValueError):
    """Raised when a brush cannot be converted to a valid polyhedron.

    Causes include:
      - <3 non-degenerate planes (degenerate brush)
      - non-convex brush (HalfspaceIntersection silently drops planes)
      - zero-volume hull (floating-point noise around a sliver brush)
    """


def _sides_to_halfspaces(sides: list[Side]) -> tuple[np.ndarray, np.ndarray]:
    """Convert VMF sides to inward-facing half-space inequalities.

    Returns (halfspaces, centroid):
        halfspaces: (N, 4) array. Each row is (A, B, C, D) where
                    A*x + B*y + C*z + D <= 0 means INSIDE the brush.
        centroid:   (3,) point — the mean of all plane triangle centroids.
                    Used as a robust interior reference for orienting normals.
    """
    halfspaces_list: list[list[float]] = []
    point_accum = np.zeros(3)
    n_points = 0

    for s in sides:
        normal = np.cross(s.p2 - s.p1, s.p3 - s.p1)
        nl = float(np.linalg.norm(normal))
        if nl < 1e-9:
            # Collinear plane points — skip; this side is degenerate.
            continue
        normal = normal / nl
        d = -float(np.dot(normal, s.p1))
        halfspaces_list.append([normal[0], normal[1], normal[2], d])
        point_accum = point_accum + (s.p1 + s.p2 + s.p3) / 3.0
        n_points += 1

    if not halfspaces_list:
        raise BrushGeometryError("brush has no valid planes")

    halfspaces = np.array(halfspaces_list, dtype=np.float64)
    centroid = point_accum / max(n_points, 1)

    # Re-orient so the centroid is strictly INSIDE each half-space.
    # halfspaces[i] @ [x,y,z,1] should be < 0 for x,y,z == centroid.
    signs = np.sign(halfspaces[:, :3] @ centroid + halfspaces[:, 3])
    flip_mask = signs >= 0  # +1 or 0 means outward; flip to make inward
    halfspaces[flip_mask] = halfspaces[flip_mask] * -1

    return halfspaces, centroid


def _chebyshev_center(halfspaces: np.ndarray) -> np.ndarray:
    """Find a strictly-interior point by solving the Chebyshev LP.

    Maximizes t such that halfspaces[i] @ [x, y, z, 1] + t <= 0 for all i.
    This is the largest sphere centered at (x,y,z) that fits inside all
    half-spaces; the center is guaranteed strictly interior.
    """
    n_h = len(halfspaces)
    # Variables: x, y, z, t.  Constraint: A*x + B*y + C*z + D + t <= 0.
    A_ub = np.hstack([halfspaces[:, :3], np.ones((n_h, 1))])
    b_ub = -halfspaces[:, 3]
    c = np.zeros(4)
    c[3] = -1.0  # maximize t
    res = linprog(c, A_ub=A_ub, b_ub=b_ub,
                  bounds=[(None, None)] * 3 + [(0, None)],
                  method="highs")
    if res.success:
        return res.x[:3]
    return None  # caller falls back to centroid


def _solid_to_mesh_part1(halfspaces, centroid, solid, hs, hull):
    interior = _chebyshev_center(halfspaces)
    if interior is None:
        # The centroid may be ON a plane; nudge it inward by averaging with
        # the half-space offsets.
        interior = centroid.copy()

    # Verify all half-spaces are satisfied; if not, the brush is non-convex
    # or otherwise degenerate.
    slacks = halfspaces[:, :3] @ interior + halfspaces[:, 3]
    if np.any(slacks >= 0):
        # Some half-space is violated by our interior point. The brush is
        # likely non-convex (Hammer/Qhull will silently drop the offender).
        # We still proceed but flag this as a partial conversion.
        # Caller can detect via mesh.is_watertight == False or volume == 0.
        pass

    try:
        hs = HalfspaceIntersection(halfspaces, interior)
    except Exception as e:
        raise BrushGeometryError(
            f"HalfspaceIntersection failed for solid id={solid.solid_id}: {e}"
        ) from e

    verts = hs.intersections
    if len(verts) < 4:
        raise BrushGeometryError(
            f"solid id={solid.solid_id} produced only {len(verts)} vertices"
        )

    # Qhull can return NaN verts for degenerate brushes (coplanar planes,
    # near-zero-volume slivers). Skip those.
    if not np.all(np.isfinite(verts)):
        raise BrushGeometryError(
            f"solid id={solid.solid_id} produced NaN vertices "
            f"(likely degenerate / non-convex brush)"
        )

    try:
        hull = ConvexHull(verts)
    except Exception as e:
        raise BrushGeometryError(
            f"ConvexHull failed for solid id={solid.solid_id}: {e}"
        ) from e
    faces = hull.simplices

    mesh = trimesh.Trimesh(
        vertices=verts,
        faces=faces,
        process=False,  # we'll repair manually
    )
    repair.fix_winding(mesh)
    repair.fix_normals(mesh)

    if mesh.volume <= 0:
        raise BrushGeometryError(
            f"solid id={solid.solid_id} has zero/negative volume "
            f"({mesh.volume:.4f}); non-convex or degenerate"
        )

    # Brush entities (func_door, func_brush, etc.) carry their own origin.
    if np.any(solid.entity_origin != 0):
        mesh.apply_translation(solid.entity_origin)

    # Stash metadata on the mesh for downstream use.
    mesh.metadata.update({
        "solid_id": solid.solid_id,
        "entity_classname": solid.entity_classname,
        "entity_targetname": solid.entity_targetname,
        "materials": [s.material for s in solid.sides],
    })

    return (1, mesh)
    return (0, None)


def solid_to_mesh(solid: Solid) -> trimesh.Trimesh:
    """Convert a VMF Solid into a watertight trimesh.Trimesh.

    If any side has displacement info, the displacement surface is
    tessellated into a height-mapped mesh and replaces that face.

    Pipeline:
        1. Check for displacement sides — tessellate them.
        2. For non-displacement sides: half-space intersection → ConvexHull
        3. If displacement exists, replace the flat face with the tessellated mesh.
    """
    # Check if any side has displacement info.
    disp_sides = [s for s in solid.sides if s.dispinfo is not None]

    if disp_sides:
        # Build the base brush mesh (flat), then replace displacement faces.
        halfspaces, centroid = _sides_to_halfspaces(solid.sides)
        interior = _chebyshev_center(halfspaces)
        if interior is None:
            interior = centroid.copy()

        try:
            hs = HalfspaceIntersection(halfspaces, interior)
            verts = hs.intersections
            if len(verts) < 4 or not np.all(np.isfinite(verts)):
                raise BrushGeometryError("degenerate base brush for displacement")
            hull = ConvexHull(verts)
        except Exception as e:
            raise BrushGeometryError(
                f"solid id={solid.solid_id} displacement base failed: {e}"
            ) from e

        # Start with the flat brush mesh.
        mesh = trimesh.Trimesh(vertices=verts, faces=hull.simplices, process=False)
        repair.fix_winding(mesh)
        repair.fix_normals(mesh)

        # For each displacement side, tessellate it and append the triangles.
        for side in disp_sides:
            disp_mesh = tessellate_displacement(side)
            if disp_mesh is not None:
                # Append the displacement mesh's vertices and faces.
                # The displacement surface replaces the flat face — we just
                # add the tessellated geometry. The renderer's Z-buffer will
                # handle visibility (flat face is behind the displaced surface).
                mesh = trimesh.util.concatenate([mesh, disp_mesh])

        # Apply entity origin offset.
        if np.any(solid.entity_origin != 0):
            mesh.apply_translation(solid.entity_origin)

        mesh.metadata.update({
            "solid_id": solid.solid_id,
            "entity_classname": solid.entity_classname,
            "entity_targetname": solid.entity_targetname,
            "materials": [s.material for s in solid.sides],
        })
        return mesh

    # Standard (non-displacement) brush conversion.
    halfspaces, centroid = _sides_to_halfspaces(solid.sides)

    # Try the Chebyshev center first; fall back to the centroid if LP fails.
    _extract_result = _solid_to_mesh_part1(halfspaces, centroid, solid, hs, hull)
    if _extract_result[0] == 1:
        return _extract_result[1]


def parse_vmf_to_meshes(path: str) -> list[trimesh.Trimesh]:
    """Convenience: parse a VMF and convert every solid to a Trimesh.

    Solids that fail conversion (non-convex, degenerate) are skipped with
    a stderr warning rather than raising.
    """
    import sys
    solids = parse_vmf(path)
    meshes: list[trimesh.Trimesh] = []
    for solid in solids:
        try:
            m = solid_to_mesh(solid)
            meshes.append(m)
        except BrushGeometryError as e:
            print(f"WARNING: skipping solid id={solid.solid_id}: {e}",
                  file=sys.stderr)
    return meshes


# ---------------------------------------------------------------------------
# Camera parsing
# ---------------------------------------------------------------------------

# Hammer writes camera coords as "[x y z 1]" — bracket-delimited homogeneous.
_BRACKET_VEC_RE = re.compile(
    r'\[\s*(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(?:[\d.]+)\s*\]'
)


def _parse_bracket_vec(s: str) -> np.ndarray:
    """Parse '[x y z w]' (Hammer camera format) into a (3,) numpy array.

    The trailing w (usually 1) is dropped. Falls back to plain 'x y z' parsing
    if there are no brackets.
    """
    m = _BRACKET_VEC_RE.search(s)
    if m:
        return np.array([float(m.group(1)), float(m.group(2)),
                          float(m.group(3))], dtype=np.float64)
    # Fallback: plain "x y z"
    try:
        parts = s.split()
        return np.array([float(parts[0]), float(parts[1]), float(parts[2])],
                        dtype=np.float64)
    except (ValueError, IndexError):
        return np.zeros(3)


def parse_cameras(path: str) -> list[Camera]:
    """Parse the top-level `cameras` block of a VMF file.

    Returns:
        list of Camera objects. Empty if the VMF has no cameras block.

    The format Hammer writes is:
        cameras {
            "activecamera" "0"
            "count" "2"
            camera1 { "position" "[x y z 1]"  "look" "[x y z 1]" }
            camera2 { ... }
        }
    The camera children are named camera1, camera2, etc. — we sort by index
    to make sure we return them in declared order even if the file reorders.
    """
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    root = _parse_root(text)

    cameras: list[Camera] = []
    for cam_block_kv in root.get("cameras", []):
        # Each camera is a child block named "camera<N>".
        # In our parsed tree, those become keys in cam_block_kv.
        for key, value in cam_block_kv.items():
            if not key.startswith("camera"):
                continue
            # Try to extract the numeric index from "camera1" -> 1.
            try:
                idx = int(key[len("camera"):])
            except ValueError:
                idx = len(cameras) + 1

            # The value is a list of (kv_dict, child_names) tuples because
            # our parser appends repeated children to a list. A camera block
            # appears once per name, so we take the first entry.
            if isinstance(value, list) and value and isinstance(value[0], tuple):
                cam_kv = value[0][0]
            elif isinstance(value, dict):
                cam_kv = value
            else:
                continue

            pos_str = cam_kv.get("position", "[0 0 0 1]")
            look_str = cam_kv.get("look", "[0 0 0 1]")
            cameras.append(Camera(
                pos=_parse_bracket_vec(pos_str),
                look=_parse_bracket_vec(look_str),
                index=idx,
            ))

    # Sort by Hammer's camera index so the list is in declared order.
    cameras.sort(key=lambda c: c.index)
    return cameras
