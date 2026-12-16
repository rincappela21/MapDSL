#!/usr/bin/env python3
"""MapDSL AST nodes — data structures for the parsed language."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Coord:
    x: float
    y: float
    z: float

    def __repr__(self):
        return f"({self.x} {self.y} {self.z})"


@dataclass
class Plane:
    """A face plane defined by 3 points (clockwise from outside)."""
    p1: Coord
    p2: Coord
    p3: Coord


@dataclass
class Side:
    """A face/side of a brush."""
    plane: Plane
    material: str = "tools/toolsnodraw"
    uaxis: Optional[tuple] = None  # (x, y, z, offset, scale)
    vaxis: Optional[tuple] = None
    rotation: float = 0.0
    lightmapscale: int = 16
    smoothing_groups: int = 0
    # Face attributes
    dispinfo: Optional[dict] = None  # displacement data


@dataclass
class Brush:
    """A solid (convex polyhedron) defined by sides."""
    name: Optional[str] = None  # named reference (e.g. "wall1")
    sides: list[Side] = field(default_factory=list)
    # Editor attributes
    func: Optional[str] = None  # "detail", "wall", etc.
    grid: Optional[str] = None  # grid name for multi-grid
    comment: Optional[str] = None
    # Editor organization (spec §11): `group "name" { ... }` and `hidden { ... }`
    group: Optional[str] = None
    hidden: bool = False
    # For brush helpers (box, cylinder, etc.)
    helper_params: dict = field(default_factory=dict)


@dataclass
class KeyValue:
    key: str
    value: str


@dataclass
class Connection:
    """Entity I/O connection: output -> target.input(param) after delay fire N"""
    output: str
    target: str
    input_name: str
    parameter: str = ""
    delay: float = 0.0
    times_to_fire: int = 1


@dataclass
class Entity:
    """A point or brush entity."""
    classname: str
    name: Optional[str] = None  # named reference
    keyvalues: list[KeyValue] = field(default_factory=list)
    connections: list[Connection] = field(default_factory=list)
    brushes: list[Brush] = field(default_factory=list)  # for brush entities
    spawnflags: int = 0
    # Editor attributes
    func: Optional[str] = None
    comment: Optional[str] = None
    # Editor organization (spec §11): `group "name" { ... }` and `hidden { ... }`
    group: Optional[str] = None
    hidden: bool = False
    # Phase 5: optional visgroup tagging (set by scatter emitter)
    visgroup_id: Optional[int] = None
    visgroup_color: Optional[str] = None  # "R G B" string
    # Phase 5 §15: optional `place on` statement (resolved at emit time)
    place_on: Optional['PlaceOnStatement'] = None


@dataclass
class Camera:
    pos: Coord
    look: Coord


@dataclass
class Cordon:
    mins: Coord
    maxs: Coord
    active: bool = True


@dataclass
class ReachPoint:
    """A named point the player should be able to reach from a spawn.

    Used by the reachability validator to verify path connectivity.
    """
    name: str
    pos: Coord
    line: int = 0


# ---------------------------------------------------------------------------
# Phase 5 §4.17 — Prefab/include system
# ---------------------------------------------------------------------------

@dataclass
class PrefabParam:
    """A parameter declaration in a prefab's `params { ... }` block."""
    name: str
    default_value: object   # could be float, str, or Coord


@dataclass
class Prefab:
    """A `prefab "name" { params { ... } brush ... }` block.

    Stores the prefab's name, parameter defaults, and a list of "body items"
    (brushes, entities, scatters, etc.) that get expanded when instantiated.

    At the MVP level, we store the raw source text of the prefab body and
    re-parse it with overridden variable values when an instance is created.
    This is simpler than walking the AST and cloning nodes.
    """
    name: str
    params: list = field(default_factory=list)   # list[PrefabParam]
    source_text: str = ""     # raw source text of the body (between { })
    # Tokens of the body, kept so an instance can re-parse it with its own
    # parameter values bound (that is what makes `$param` arithmetic work).
    body_tokens: list = field(default_factory=list)
    # Parsed body items (populated by the parser, using default params):
    brushes: list = field(default_factory=list)
    entities: list = field(default_factory=list)
    scatters: list = field(default_factory=list)
    displacements: list = field(default_factory=list)


@dataclass
class Instance:
    """An `instance "prefab_name" at (x y z) { params { ... } }` statement.

    Expands a prefab at a world position with parameter overrides.
    """
    prefab_name: str
    origin: Coord
    param_overrides: dict = field(default_factory=dict)   # name → value


# ---------------------------------------------------------------------------
# Phase 5 §4.11 — Displacements
# ---------------------------------------------------------------------------

@dataclass
class DisplacementPaint:
    """A `paint at (x y z) radius R height H falloff F` sculpting operation.

    Modifies the displacement's distances grid based on a world-space
    brush operation: vertices within `radius` of the paint point get
    their height adjusted by `height` (along the face normal).
    """
    origin: Coord
    radius: float
    height: float
    falloff: str = "smooth"   # "smooth" | "linear" | "constant" | "quadratic"
    is_alpha: bool = False     # True for paint_alpha
    alpha_value: int = 0


@dataclass
class Displacement:
    """A `displacement "name" { ... }` block — generates a dispinfo sub-block.

    Attributes:
        name: displacement name (also used as the brush's name).
        base_brush_name: name of the base brush to attach the dispinfo to.
                         If None, the base is inlined via `base = ...`.
        base_inline_sides: if base is inlined, the list of Side objects.
        face_selector: which face of the base brush becomes the displacement
                       surface. One of: "top", "bottom", "+x", "-x", "+y", "-y",
                       "east", "west", "north", "south", or an int index,
                       or "normal (nx ny nz)".
        power: 2, 3, or 4 (default 3).
        elevation: world-space Z offset (default 0).
        subdiv: enable subdivision (default False).
        flags: bitfield (default 0).
        mat: material to set on the displacement face.
        blend_mat: optional blend material (metadata only).
        paints: list of DisplacementPaint operations.
        # Per-vertex data (optional — if None, auto-generated):
        normals_rows: list of strings (one per row).
        distances_rows: list of strings.
        offsets_rows: list of strings (3 floats per vertex).
        offset_normals_rows: list of strings (3 floats per vertex).
        alphas_rows: list of strings.
        triangle_tags_rows: list of strings.
        allowed_verts_rows: raw `"count" "flags..."` entries of an
            `allowed_verts` block, verbatim (count + 10 flags in Source).
        face_explicit: True if the user wrote `face = ...` (needed to tell
            an ambiguous default `+z` apart from a deliberate one).
        startposition: optional (x, y, z) override for the grid origin.  The
            compiler derives it from the base face; the override exists so a
            reverse-converted map can reproduce the source grid's vertex order
            exactly instead of trusting the derived one.
        normal: optional (x, y, z) override for the flat displacement normal
            (used only when `normals_rows` is empty).
    """
    name: str
    base_brush_name: Optional[str] = None
    base_inline_sides: list = field(default_factory=list)
    face_selector: str = "top"
    power: int = 3
    elevation: float = 0.0
    subdiv: bool = False
    flags: int = 0
    mat: str = ""
    blend_mat: str = ""
    # Lightmap texel size for the displacement face.  0 keeps the brush's
    # value.  A single face wider than 129*scale HU cannot have a lightmap and
    # VBSP aborts; large terrain brushes need 32 (or a split base).
    lightmapscale: int = 0
    paints: list = field(default_factory=list)
    normals_rows: list = field(default_factory=list)
    distances_rows: list = field(default_factory=list)
    offsets_rows: list = field(default_factory=list)
    offset_normals_rows: list = field(default_factory=list)
    alphas_rows: list = field(default_factory=list)
    triangle_tags_rows: list = field(default_factory=list)
    allowed_verts_rows: list = field(default_factory=list)
    face_explicit: bool = False
    startposition: Optional[tuple] = None
    normal: Optional[tuple] = None


# ---------------------------------------------------------------------------
# Phase 5 §14 — Face/surface referencing system
# ---------------------------------------------------------------------------

@dataclass
class FaceRef:
    """A reference to a face (or list of faces) of a named brush.

    Per spec §14.2, four reference forms are supported:
      1. Axis-alias:       `wall1.top`, `wall1.+x`, `wall1.north`
      2. Index:            `wall1.face[2]`
      3. Normal:           `wall1.face(normal 0 0 1)`
      4. Helper-alias:    `stairs1.treads`, `carved_room.cut`

    Forms 1-3 resolve to a single face (or None). Form 4 returns a LIST
    of faces.

    Attributes:
        brush_name: the named brush to look up (e.g. "wall1").
        kind: one of {"axis", "index", "normal", "alias"}.
        value:
          - axis:   (x, y, z) target normal tuple, e.g. (0, 0, 1) for "top"
          - index:  int face index
          - normal: (x, y, z) target normal tuple (any direction, not just axis)
          - alias:  string helper-alias name, e.g. "treads" / "risers" / "cut"
        is_list: True if the resolved value is a list of faces
                  (helper-aliases), False for single-face refs.
        source_text: the original source text (for error messages).
        line: source line number (for error messages).
    """
    brush_name: str
    kind: str                 # "axis" | "index" | "normal" | "alias"
    value: object             # tuple | int | str
    is_list: bool = False     # True for helper-aliases (treads/risers/cut/etc.)
    source_text: str = ""
    line: int = 0


# ---------------------------------------------------------------------------
# Phase 5 §15 — Place-on statement
# ---------------------------------------------------------------------------

@dataclass
class PlaceOnStatement:
    """A `place on <face_ref> at <placement>` statement inside an entity block.

    Per spec §15.1. Placement forms:
      - uv(u v)        — parametric UV coords on the face (spec §15.2)
      - world(x y z)   — explicit world coords on the face plane (spec §15.3)
      - bary(c1 c2 c3) — barycentric coords on a triangle face (spec §15.7)

    Attributes:
        face_ref: the FaceRef to resolve.
        placement_kind: "uv" | "world" | "bary"
        placement_value: tuple of floats.
        align_to_normal: if True, rotate entity +Z to match face normal.
        tilt: max random tilt in degrees (0 = no random tilt).
        offset: world-space offset along face normal (scalar) or (x,y,z) triple.
        offset_is_scalar: True if offset is a scalar (along normal);
                          False if it's an (x, y, z) triple.
        line: source line number.
    """
    face_ref: FaceRef
    placement_kind: str = "uv"               # "uv" | "world" | "bary"
    placement_value: tuple = (0.0, 0.0, 0.0)
    align_to_normal: bool = False
    tilt: float = 0.0
    offset: float = 0.0
    offset_is_scalar: bool = True
    line: int = 0


# ---------------------------------------------------------------------------
# Phase 5 §16 — Scatter system (§16)
# ---------------------------------------------------------------------------

@dataclass
class ScatterItem:
    """One item kind that can be placed by a scatter block.

    Attributes:
        model: Source model path, e.g. "models/props/forest/tree_pine_01.mdl".
        weight: relative probability weight (default 1).
        scale: tuple (min, max) for random uniformscale, or single float.
        yaw:   tuple (min, max) for random yaw rotation, or single float.
        pitch: tuple (min, max) for random pitch, or single float.
        roll:  tuple (min, max) for random roll, or single float.
        keyvalues: extra keyvalues to add to the emitted entity
                   (e.g. {"rendercolor": "255 255 255"}).
    """
    model: str
    weight: int = 1
    scale: tuple[float, float] | float = 1.0
    yaw:   tuple[float, float] | float = 0.0
    pitch: tuple[float, float] | float = 0.0
    roll:  tuple[float, float] | float = 0.0
    keyvalues: dict = field(default_factory=dict)


@dataclass
class ScatterExclude:
    """One exclusion rule for a scatter block.

    kind is one of:
      "slope"   — exclude if face slope (degrees from vertical) is > or < threshold.
      "height"  — exclude if the cell's world Z is > or < threshold.
      "volume"  — exclude if the cell is inside a named brush's AABB.
    """
    kind: str               # "slope" | "height" | "volume"
    op: str = ""            # ">" or "<" (empty for volume)
    threshold: float = 0.0
    volume_name: str = ""   # brush name for volume excludes


@dataclass
class Scatter:
    """A scatter block — expands to N prop_static entities at emit time.

    Attributes:
        name: scatter block name (also used as visgroup name).
        surface: face reference string, e.g. "terrain1.top" or "floor.+z".
                 Resolved against MapFile.brushes at emit time.
        density: per-cell probability in [0, 1].
        cell: grid cell size in HU (default 16).
        seed: RNG seed (None → non-deterministic; emitter warns).
        sampling: "uniform" or "stratified" (default "uniform").
        min_distance: required for poisson_disk (not implemented in MVP).
        offset: distance to offset along surface normal (default 0).
        align_to_normal: if True, rotate entity to match surface normal.
        tilt: max random tilt angle (degrees) when align_to_normal is True.
        items: list of ScatterItem.
        excludes: list of ScatterExclude.
        visgroup_id: assigned by emitter for visgroup tagging.
    """
    name: str
    surface: str = ""
    density: float = 0.5
    cell: float = 16.0
    seed: Optional[int] = None
    sampling: str = "uniform"
    min_distance: Optional[float] = None
    offset: float = 0.0
    align_to_normal: bool = False
    tilt: float = 0.0
    items: list[ScatterItem] = field(default_factory=list)
    excludes: list[ScatterExclude] = field(default_factory=list)
    visgroup_id: Optional[int] = None


@dataclass
class Preset:
    """A reusable scatter configuration (§16.8).
    
    Defines a named scatter config that can be applied to multiple surfaces
    via `scatter "name" using "preset_name" on brush.face { }`.
    """
    name: str
    density: float = 0.5
    cell: float = 16.0
    seed: Optional[int] = None
    sampling: str = "uniform"
    min_distance: Optional[float] = None
    offset: float = 0.0
    align_to_normal: bool = False
    tilt: float = 0.0
    items: list[ScatterItem] = field(default_factory=list)
    excludes: list[ScatterExclude] = field(default_factory=list)


@dataclass
class MapFile:
    """The root AST node for a .vmdsl file."""
    # Header key-values
    header: dict = field(default_factory=dict)
    # World geometry
    brushes: list[Brush] = field(default_factory=list)
    # Entities
    entities: list[Entity] = field(default_factory=list)
    # Scatter blocks (Phase 5 §16) — expanded to entities at emit time
    scatters: list[Scatter] = field(default_factory=list)
    # Preset definitions (§16.8) — reusable scatter configs
    presets: list = field(default_factory=list)
    # Displacement blocks (Phase 5 §4.11) — attached to brushes at emit time
    displacements: list[Displacement] = field(default_factory=list)
    # Prefab definitions (Phase 5 §4.17) — templates, not emitted directly
    prefabs: list = field(default_factory=list)
    # Instance statements (Phase 5 §4.17) — expanded at emit time
    instances: list = field(default_factory=list)
    # Editor data
    cameras: list[Camera] = field(default_factory=list)
    cordons: list[Cordon] = field(default_factory=list)
    # Phase 5 §4.12: user-defined visgroup declarations
    visgroups: list = field(default_factory=list)
    # Reachability test points (player should be able to reach these from spawns)
    reach_points: list = field(default_factory=list)
    # Phase 5 §18: compile-time preview config block
    preview_config: dict = field(default_factory=dict)
    # Variables (let bindings)
    variables: dict = field(default_factory=dict)
    # Grids (multi-grid system)
    grids: dict = field(default_factory=dict)
    # Comments
    comments: list[tuple[int, str]] = field(default_factory=list)  # (line, text)
    # Phase 5 §9.8: collected errors/warnings/infos (populated by parser)
    errors: list = field(default_factory=list)


@dataclass
class CompileError:
    """A compiler message (error, warning, or info) per spec §9.8.

    Attributes:
        severity: "error", "warning", or "info".
        class_name: the error class from §9.8.2 (e.g. "brush_not_convex",
                    "spawnflag_name_unknown").
        message: human-readable message.
        line: 1-indexed source line (0 if unknown).
        col: 1-indexed source column (0 if unknown).
        block_kind: "brush", "entity", "displacement", etc. (or "").
        block_name: the name of the block (or "").
    """
    severity: str       # "error" | "warning" | "info"
    class_name: str     # e.g. "brush_not_convex"
    message: str
    line: int = 0
    col: int = 0
    block_kind: str = ""
    block_name: str = ""

    def format(self) -> str:
        """Format the error per spec §9.8.3: <Severity>: <block_kind> "<name>" at line <N>: <msg>"""
        sev = self.severity.capitalize()
        prefix = ""
        if self.block_kind and self.block_name:
            prefix = f'{self.block_kind} "{self.block_name}" '
        elif self.line:
            prefix = ""
        loc = f"at line {self.line}:" if self.line else ""
        if prefix and loc:
            return f"{sev}: {prefix}{loc} {self.message}"
        elif loc:
            return f"{sev}: {loc} {self.message}"
        else:
            return f"{sev}: {self.message}"
