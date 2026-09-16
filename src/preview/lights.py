"""Light entity analysis for VMF previews.

Two features:

  (1) `light_environment` visualization — converts the entity's
      `angles`/`pitch` keyvalues into a world-space sun direction vector,
      then draws a yellow arrow from the sun toward the map centroid so
      a viewer can immediately see "the sun comes from THIS way."

  (2) "Light stuck inside a brush" detection — a common mapping bug where
      a `light` or `light_spot` entity is placed inside a solid brush.
      vbsp accepts this; vrad silently produces zero light output for
      that entity because the photons are absorbed by the brush.

      We test each light's origin against every brush mesh using
      trimesh.Trimesh.contains(). Default: only test worldspawn brushes
      (brush-entity brushes can move during gameplay, so a closed-position
      test would be misleading).
"""
from __future__ import annotations

import dataclasses
import sys
import numpy as np
import trimesh


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

# Classnames we consider "lights" for the stuck-in-brush check.
# Excludes light_environment (which has no real position — it defines the
# sun direction) and light_dynamic (which is a runtime light, not baked).
LIGHT_CLASSNAMES = frozenset({
    "light",
    "light_spot",
    "light_dynamic",
    "point_spotlight",
})


@dataclasses.dataclass
class LightInfo:
    """A point-light entity extracted from a VMF."""
    classname: str
    origin: np.ndarray
    targetname: str = ""
    entity_id: int = 0
    # light_environment-specific
    is_environment: bool = False
    yaw: float = 0.0        # degrees, 0 = +X (East), 90 = +Y (North)
    pitch: float = 0.0      # degrees, 0 = horizon, +90 = straight up
    light_color: tuple[int, int, int] = (255, 255, 255)
    light_intensity: float = 0.0


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def _parse_origin(s: str) -> np.ndarray:
    """Parse 'x y z' into a (3,) numpy array. Returns origin on parse error."""
    try:
        return np.array([float(x) for x in s.split()], dtype=np.float64)
    except (ValueError, AttributeError):
        return np.zeros(3)


def _parse_color(s: str) -> tuple[int, int, int]:
    """Parse 'r g b [a]' VMF color string. Returns RGB ints, ignores alpha."""
    try:
        parts = [int(x) for x in s.split()]
        if len(parts) >= 3:
            return tuple(parts[:3])
    except (ValueError, AttributeError):
        pass
    return (255, 255, 255)


def parse_lights(path: str) -> list[LightInfo]:
    """Parse a VMF file and extract all light entities.

    Returns:
        list of LightInfo. Includes:
          - all `light`, `light_spot`, `light_dynamic`, `point_spotlight`
          - `light_environment` (only one expected per map; we take the first
            and flag is_environment=True)
    """
    # Reuse the same VMF tokenizer/parser as vmf_mesh.
    from .vmf_mesh import _parse_root

    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    root = _parse_root(text)

    lights: list[LightInfo] = []
    for ent_kv in root.get("entity", []):
        cls = ent_kv.get("classname", "")
        origin = _parse_origin(ent_kv.get("origin", "0 0 0"))
        targetname = ent_kv.get("targetname", "")
        try:
            eid = int(ent_kv.get("id", "0"))
        except ValueError:
            eid = 0

        if cls == "light_environment":
            # Source's "angles" keyvalue is "pitch yaw roll" (NOT yaw pitch roll).
            # See: developer.valvesoftware.com/wiki/Angles
            angles_str = ent_kv.get("angles", "0 0 0")
            try:
                a_parts = [float(x) for x in angles_str.split()]
                pitch = a_parts[0] if len(a_parts) > 0 else 0.0
                yaw = a_parts[1] if len(a_parts) > 1 else 0.0
            except (ValueError, IndexError):
                yaw, pitch = 0.0, 0.0
            # The standalone "pitch" keyvalue takes precedence over angles[0].
            # Many mappers set "angles" for yaw/roll and "pitch" separately
            # because Hammer's UI presents them as separate fields.
            if "pitch" in ent_kv:
                try:
                    pitch = float(ent_kv["pitch"])
                except ValueError:
                    pass
            light_color = _parse_color(ent_kv.get("_light", "255 255 255"))
            try:
                # _light format: "r g b a" or "r g b" — last number is intensity.
                # Source uses brightness 200 for default; we capture it.
                parts = ent_kv.get("_light", "255 255 255 200").split()
                if len(parts) == 4:
                    light_intensity = float(parts[3])
                else:
                    light_intensity = 200.0
            except (ValueError, IndexError):
                light_intensity = 200.0

            lights.append(LightInfo(
                classname=cls,
                origin=origin,
                targetname=targetname,
                entity_id=eid,
                is_environment=True,
                yaw=yaw,
                pitch=pitch,
                light_color=light_color,
                light_intensity=light_intensity,
            ))
        elif cls in LIGHT_CLASSNAMES:
            light_color = _parse_color(ent_kv.get("_light", "255 255 255"))
            lights.append(LightInfo(
                classname=cls,
                origin=origin,
                targetname=targetname,
                entity_id=eid,
                light_color=light_color,
            ))
    return lights


# ---------------------------------------------------------------------------
# Sun direction math
# ---------------------------------------------------------------------------

def sun_direction(light_env: LightInfo) -> np.ndarray:
    """Convert a light_environment's yaw/pitch into a world-space unit vector.

    Source's convention (developer.valvesoftware.com/wiki/Angles):
      yaw:   degrees, 0 = +X (East), 90 = +Y (North), 180 = -X (West)
      pitch: degrees, 0 = horizon, -90 = sun straight overhead (zenith),
                       +90 = sun straight down (nadir, below ground)

    A light_environment with yaw=135, pitch=-45 means the sun is in the
    north-west, 45° above the horizon. Photons travel FROM the sun TO
    the scene, so the light direction (the vector the photons travel
    along) is the negation of the sun's position direction.

    Returns:
        The DIRECTION LIGHT TRAVELS (i.e. from sun toward the scene),
        as a unit (3,) numpy vector. For yaw=135, pitch=-45 this returns
        approximately (+0.5, -0.5, -0.707) — east, south, downward.
    """
    yaw_r = np.radians(light_env.yaw)
    # Source pitch: -90 = sun overhead, so for sun position we use -pitch
    # in the z-component (sin(-pitch_r) gives +0.707 for pitch=-45).
    pitch_r = np.radians(light_env.pitch)

    # Direction FROM the sun (i.e. where the sun is located, looking from origin).
    # Source's pitch is "where the sun is looking", so we negate it for
    # the sun's position above the horizon.
    sun_pos = np.array([
        np.cos(pitch_r) * np.cos(yaw_r),   # East component
        np.cos(pitch_r) * np.sin(yaw_r),   # North component
        -np.sin(pitch_r),                    # up (negate: pitch=-45 → +0.707 above horizon)
    ])
    # Light travels from sun toward scene:
    return -sun_pos


def sun_to_matplotlib_azalt(light_env: LightInfo) -> tuple[float, float]:
    """Convert Source's yaw/pitch to matplotlib LightSource azdeg/altdeg.

    matplotlib's LightSource(azdeg, altdeg):
      azdeg:  degrees CCW from +Y (North). 0 = light from North, 90 = West.
      altdeg: degrees above horizon. 0 = horizon, 90 = straight overhead.

    Source's yaw is degrees CW from +X (East).

    Conversion:
      mpl_azdeg = (90 - source_yaw) % 360
      mpl_altdeg = max(0, source_pitch)   # source uses -90=down, mpl uses +90=overhead
    """
    mpl_azdeg = (90.0 - light_env.yaw) % 360.0
    # Source pitch: 0=horizon, -90=straight down (sun overhead), +90=straight up.
    # mpl altdeg:   0=horizon, 90=overhead.
    # So if source pitch = -45 (sun 45° above horizon), mpl altdeg should be 45.
    mpl_altdeg = max(0.0, -light_env.pitch)
    return mpl_azdeg, mpl_altdeg


# ---------------------------------------------------------------------------
# Failure detection
# ---------------------------------------------------------------------------

@dataclasses.dataclass
class StuckLight:
    """A light entity found inside a brush mesh."""
    light_idx: int
    mesh_idx: int
    light: LightInfo
    mesh: trimesh.Trimesh


def find_lights_inside_brushes(
    lights: list[LightInfo],
    meshes: list[trimesh.Trimesh],
    *,
    only_classnames: frozenset[str] = LIGHT_CLASSNAMES,
    skip_brush_entities: bool = True,
) -> list[StuckLight]:
    """Find light entities whose origin is inside a brush mesh.

    Args:
        lights: parsed light entities (parse_lights output).
        meshes: brush meshes (solid_to_mesh output).
        only_classnames: which light classnames to check. By default
            excludes light_environment (which has no real position).
        skip_brush_entities: if True, only test against worldspawn
            brushes. Brush-entity brushes move during gameplay; a
            closed-position test would be misleading.

    Returns:
        list of StuckLight records, one per (light, brush) collision.

    Note:
        `trimesh.Trimesh.contains()` requires the optional `rtree` package.
        If `rtree` is missing, we fall back to a ray-cast test that works
        for any watertight triangle mesh (odd number of crossings = inside).
    """
    stuck: list[StuckLight] = []
    use_rtree = _has_rtree()
    if not use_rtree:
        import sys
        print("preview: rtree not installed; using ray-cast fallback "
              "for inside-test (slower for big maps)",
              file=sys.stderr)

    for li, light in enumerate(lights):
        if light.classname not in only_classnames:
            continue
        point = light.origin.reshape(1, 3)
        for mi, mesh in enumerate(meshes):
            cls = mesh.metadata.get("entity_classname", "worldspawn")
            if skip_brush_entities and cls != "worldspawn":
                continue
            if use_rtree:
                try:
                    inside = bool(mesh.contains(point)[0])
                except Exception:
                    inside = _ray_cast_inside(mesh, light.origin)
            else:
                inside = _ray_cast_inside(mesh, light.origin)
            if inside:
                stuck.append(StuckLight(
                    light_idx=li, mesh_idx=mi,
                    light=light, mesh=mesh,
                ))
    return stuck


def _has_rtree() -> bool:
    """Check whether the optional `rtree` dependency is importable."""
    try:
        import rtree  # noqa: F401
        return True
    except ImportError:
        return False


def _ray_cast_inside(mesh: trimesh.Trimesh, point: np.ndarray,
                     eps: float = 1e-6) -> bool:
    """Fallback inside-test via ray casting (for non-watertight meshes).

    Casts a ray in +X from the point and counts intersections.
    Odd = inside, even = outside. Robust for most brush shapes.
    """
    if len(mesh.faces) == 0:
        return False
    ray_origins = point.reshape(1, 3)
    ray_directions = np.array([[1.0, 0.0, 0.0]])
    try:
        locations, _, _ = mesh.ray.intersects_location(
            ray_origins, ray_directions)
    except Exception:
        return False
    # Count intersections strictly to the +X side of the point.
    delta = locations[:, 0] - point[0]
    crossings = int(np.sum(delta > eps))
    return (crossings % 2) == 1


# ---------------------------------------------------------------------------
# Visualization
# ---------------------------------------------------------------------------

def draw_sun_marker(ax, light_env: LightInfo,
                    centroid: np.ndarray, scale: float,
                    color: str = "#ffcc00") -> None:
    """Draw a yellow arrow from the sun toward the scene centroid.

    The arrow visually represents the light_environment's sun direction.
    It starts at `centroid - sun_dir * scale * 1.5` and ends at `centroid`,
    so the arrow head lands at the scene center.

    Args:
        ax: matplotlib 3D axis.
        light_env: the parsed light_environment entity.
        centroid: scene centroid (3,) — typically the AABB center.
        scale: scene half-extent; arrow length = scale * 1.5.
        color: arrow color (default yellow).
    """
    sun_dir = sun_direction(light_env)  # direction light travels
    arrow_length = scale * 1.5
    # Start above/outside the scene, pointing toward the centroid.
    start = centroid - sun_dir * arrow_length
    direction = sun_dir * arrow_length

    ax.quiver(
        start[0], start[1], start[2],
        direction[0], direction[1], direction[2],
        color=color, linewidth=3, arrow_length_ratio=0.15,
    )


def draw_light_markers(ax, lights: list[LightInfo], scale: float) -> None:
    """Draw small spheres at each non-environment light's origin.

    Color matches the light's _light color (clipped to [0,255]).
    Lights flagged as "stuck inside a brush" should be tinted red by the
    caller — we just draw them all here in their natural color.
    """
    for light in lights:
        if light.is_environment:
            continue
        # matplotlib 3D has no native sphere primitive; use scatter with
        # large marker size as a stand-in.
        c = light.light_color
        color = (c[0] / 255.0, c[1] / 255.0, c[2] / 255.0)
        ax.scatter(
            [light.origin[0]], [light.origin[1]], [light.origin[2]],
            c=[color], s=max(40, scale * 0.8), edgecolors="black",
            linewidths=0.5, marker="o", depthshade=False,
        )


def report_stuck_lights(stuck_lights: list[StuckLight],
                        file=sys.stderr) -> None:
    """Print human-readable warnings for lights stuck inside brushes."""
    if not stuck_lights:
        return
    print(f"\nWARNING: {len(stuck_lights)} light(s) stuck inside brushes:",
          file=file)
    for s in stuck_lights:
        light = s.light
        mesh = s.mesh
        origin = light.origin
        mat = mesh.metadata.get("materials", ["?"])
        # Show first non-empty material.
        mat_str = next((m for m in mat if m), "?")
        print(
            f"  - light {light.classname} \"{light.targetname}\" "
            f"(id {light.entity_id}, origin "
            f"{origin[0]:.0f} {origin[1]:.0f} {origin[2]:.0f}) is inside "
            f"solid id {mesh.metadata.get('solid_id', '?')} "
            f"(material {mat_str})",
            file=file,
        )
    print("         Preview rendered with offending brushes tinted red.",
          file=file)
