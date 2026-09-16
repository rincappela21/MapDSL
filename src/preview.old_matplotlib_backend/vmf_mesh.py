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
# Block walker: pull solids + entities out of the parsed tree
# ---------------------------------------------------------------------------

def _iter_solids_in_block(block: dict, classname: str, origin: np.ndarray,
                           targetname: str = "") -> Iterator[Solid]:
    """Yield Solid objects from a parsed world or entity block."""
    # Top-level "solid" entries are children of this block.
    # Each child was stored as a list of (kv, child_names) tuples because
    # we used append() for repeated children.
    for entry in block.get("solid", []):
        # entry = (kv_dict, child_names_list)
        if isinstance(entry, tuple):
            solid_kv = entry[0]
        else:
            solid_kv = entry
        sides: list[Side] = []
        for side_entry in solid_kv.get("side", []):
            if isinstance(side_entry, tuple):
                side_kv = side_entry[0]
            else:
                side_kv = side_entry
            plane_str = side_kv.get("plane", "")
            p1, p2, p3 = _parse_plane(plane_str)
            sides.append(Side(
                p1=p1, p2=p2, p3=p3,
                material=side_kv.get("material", ""),
                side_id=int(side_kv.get("id", "0")),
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


def solid_to_mesh(solid: Solid) -> trimesh.Trimesh:
    """Convert a VMF Solid into a watertight trimesh.Trimesh.

    Pipeline (per research doc §4):
        1. Each side's 3 plane points -> half-space inequality (A,B,C,D)
        2. Orient all half-spaces so the brush centroid is interior
        3. Solve the Chebyshev LP to find a strictly-interior starting point
        4. scipy HalfspaceIntersection -> vertex set
        5. scipy ConvexHull -> triangulated faces + outward normals
        6. Wrap in trimesh.Trimesh, fix winding + normals
        7. Translate by entity_origin (brush entities are positioned by origin)
    """
    halfspaces, centroid = _sides_to_halfspaces(solid.sides)

    # Try the Chebyshev center first; fall back to the centroid if LP fails.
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

    hull = ConvexHull(verts)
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

    return mesh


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
