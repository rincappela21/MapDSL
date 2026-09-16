"""Render a list of trimesh.Trimesh objects into a flat-shaded PNG preview.

Backend: matplotlib's mpl_toolkits.mplot3d.Poly3DCollection with
shade=True + LightSource(azdeg, altdeg). This is the only offscreen
3D rendering path that works in this sandbox (no OSMesa/EGL available;
pyrender and VTK both fail to import — see research/phase5_rendering_research.md §5).

Quality bar: good enough for a vision LLM to distinguish shapes and
spot obvious problems (missing walls, misaligned brushes, sun pointing
wrong way). NOT photorealistic.

Default output: 1024x512 PNG with two side-by-side panels:
    [top-down]   [3/4 perspective]
"""
from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import Iterable

import numpy as np
import trimesh

# matplotlib must be set to Agg BEFORE importing pyplot.
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LightSource, to_rgb
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

from .vmf_mesh import Camera, Solid, parse_vmf, parse_cameras, solid_to_mesh
from .lights import (
    LightInfo,
    draw_light_markers,
    draw_sun_marker,
    find_lights_inside_brushes,
    parse_lights,
    report_stuck_lights,
    sun_to_matplotlib_azalt,
    StuckLight,
)


# ---------------------------------------------------------------------------
# Material -> color mapping
# ---------------------------------------------------------------------------

# Source material naming convention is "category/materialnameNMa".
# We tint brushes by category so a vision LLM gets semantic info "for free."
MATERIAL_CATEGORIES = {
    "concrete": (0.74, 0.68, 0.62),     # tan
    "brick":    (0.72, 0.32, 0.20),     # red-brown
    "stone":    (0.58, 0.55, 0.50),     # gray
    "metal":    (0.55, 0.58, 0.62),     # blue-gray
    "wood":     (0.65, 0.45, 0.25),     # brown
    "glass":    (0.45, 0.65, 0.80),     # light blue
    "plaster":  (0.88, 0.84, 0.78),     # off-white
    "tile":     (0.80, 0.78, 0.72),     # cream
    "dirt":     (0.42, 0.32, 0.20),     # dark brown
    "grass":    (0.30, 0.55, 0.25),     # green
    "sand":     (0.85, 0.78, 0.55),     # tan-yellow
    "snow":     (0.92, 0.92, 0.95),     # near-white
    "rock":     (0.50, 0.45, 0.42),     # dark gray-brown
    "water":    (0.20, 0.40, 0.70),     # blue
    "caulk":    (0.70, 0.40, 0.70),     # magenta (tools)
}

# tools/* materials get special treatment — they should normally not be
# visible in a compiled map, so we tint them aggressively to flag them.
TOOLS_TINT = (0.95, 0.20, 0.95)         # bright magenta
NODRAW_TINT = (0.85, 0.15, 0.85)        # brighter magenta for tools/toolsnodraw

# Default tint if we can't categorize the material.
DEFAULT_TINT = (0.75, 0.73, 0.70)

# Tint applied to brushes that contain a stuck light.
STUCK_BRUSH_TINT = (0.95, 0.15, 0.15)   # bright red


def _material_tint(material: str) -> tuple[float, float, float]:
    """Pick a (r,g,b) tint for a material name.

    We look at the dominant side material of the mesh. If the material
    starts with "tools/", we use the tools tint. If it matches a known
    category prefix, we use that. Otherwise we fall back to default tan.
    """
    if not material:
        return DEFAULT_TINT
    mat_lower = material.lower()
    if mat_lower.startswith("tools/toolsnodraw"):
        return NODRAW_TINT
    if mat_lower.startswith("tools/"):
        return TOOLS_TINT
    # Try category prefix match. Source material names look like
    # "concrete/concretefloor023a" — split on '/' and check the first part.
    parts = mat_lower.split("/")
    if parts:
        cat = parts[0]
        if cat in MATERIAL_CATEGORIES:
            return MATERIAL_CATEGORIES[cat]
    return DEFAULT_TINT


def _mesh_dominant_material(mesh: trimesh.Trimesh) -> str:
    """Pick the most representative material name for a mesh.

    We just take the first non-empty material from the side list
    (stored in mesh.metadata['materials']).
    """
    mats = mesh.metadata.get("materials", [])
    for m in mats:
        if m and not m.lower().startswith("tools/"):
            return m
    # Fall back to the first material period.
    for m in mats:
        if m:
            return m
    return ""


# ---------------------------------------------------------------------------
# Camera framing
# ---------------------------------------------------------------------------

def _compute_bounds(meshes: Iterable[trimesh.Trimesh]) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """Compute scene AABB, center, and half-extent (with 15% padding)."""
    all_v = np.concatenate([m.vertices for m in meshes if len(m.vertices) > 0])
    if len(all_v) == 0:
        return (
            np.zeros(3), np.zeros(3), np.zeros(3), 100.0
        )
    mins = all_v.min(axis=0)
    maxs = all_v.max(axis=0)
    center = (mins + maxs) / 2.0
    extent = float((maxs - mins).max()) / 2.0 * 1.15  # 15% padding
    if extent < 1.0:
        extent = 100.0  # sane default for tiny maps
    return mins, maxs, center, extent


def _set_camera(ax, view, center: np.ndarray, extent: float,
                camera: Camera | None = None) -> None:
    """Position the 3D camera for a known view type.

    Args:
        view: one of "perspective", "top", "north", "east", "iso", or
              "camera" / "camera:N" (uses a parsed VMF camera).
        center: scene AABB center (3,).
        extent: scene half-extent (after 15% padding).
        camera: parsed Camera object (required for "camera" view).
    """
    c = center
    e = extent

    # All views use the same axis bounds; only the eye position changes.
    # This means the entire scene is always visible regardless of view.
    # For the "camera" view we *also* push the axis bounds out so the
    # camera's perspective lines up — but the framing is still based
    # on the scene AABB so nothing gets cropped.
    ax.set_xlim(c[0] - e, c[0] + e)
    ax.set_ylim(c[1] - e, c[1] + e)
    ax.set_zlim(c[2] - e, c[2] + e)
    ax.set_box_aspect((1, 1, 1))
    ax.set_axis_off()

    if view == "perspective":
        ax.view_init(elev=25, azim=-55)
    elif view == "top":
        ax.view_init(elev=90, azim=-90)
    elif view == "north":
        ax.view_init(elev=0, azim=0)
    elif view == "east":
        ax.view_init(elev=0, azim=-90)
    elif view == "iso":
        ax.view_init(elev=35, azim=-45)
    elif view == "camera" or (view and view.startswith("camera:")):
        if camera is None:
            # No camera provided — fall back to perspective.
            ax.view_init(elev=25, azim=-55)
            return
        elev, azim = _elev_azim_from_camera(camera, center)
        ax.view_init(elev=elev, azim=azim)
    else:
        ax.view_init(elev=25, azim=-55)


def _elev_azim_from_camera(camera: Camera, fallback_center: np.ndarray
                            ) -> tuple[float, float]:
    """Convert a Hammer camera (pos + look) to matplotlib elev/azim.

    matplotlib's 3D view is parameterized by:
        elev: angle above the XY plane (degrees). 0=horizon, 90=overhead.
        azim: azimuth around the Z axis (degrees). 0=+Y (north),
              90=+X (east), 180=-Y (south), 270=-X (west).
              (i.e. azim increases CW when viewed from above.)

    The camera looks from `pos` toward `look`. We compute the direction
    vector `d = look - pos`, then convert it to (elev, azim).

    Note: matplotlib's `view_init` rotates the SCENE, not the camera.
    A camera looking south-east and slightly down corresponds to
    matplotlib looking at the scene from the north-west and slightly
    above. We therefore invert the direction.

    Returns:
        (elev, azim) in degrees. elev is clamped to [-90, 90].
    """
    d = camera.look - camera.pos
    if np.linalg.norm(d) < 1e-9:
        return 25.0, -55.0  # fallback

    # Normalize.
    d = d / np.linalg.norm(d)

    # matplotlib azim: 0=+Y, 90=+X, 180=-Y, 270=-X.
    # Our direction d is in (x=east, y=north, z=up).
    # The horizontal direction (ignoring Z):
    horiz = np.array([d[0], d[1], 0.0])
    horiz_norm = np.linalg.norm(horiz)
    if horiz_norm < 1e-9:
        # Camera looks straight up or down — pick azim from fallback.
        azim = -55.0
    else:
        # atan2(x, y) gives angle from +Y axis (CCW), but matplotlib
        # wants CW. Negate.
        azim = np.degrees(np.arctan2(d[0], d[1]))
        # The camera is at `pos` looking toward `look`. matplotlib's
        # azim is "azimuth of the viewer", so we need to look FROM the
        # OPPOSITE side. Add 180 to flip.
        azim = (azim + 180.0) % 360.0

    # Elevation: how much above (or below) the horizon.
    # d[2] = sin(elev). For a camera looking down (d[2] < 0), elev < 0.
    # matplotlib accepts elev in [-90, 90]; clamp.
    elev = np.degrees(np.arcsin(np.clip(d[2], -1.0, 1.0)))
    # Same flip as azim: if the camera looks down, the viewer is up.
    elev = -elev
    elev = max(-90.0, min(90.0, elev))

    return float(elev), float(azim)


# ---------------------------------------------------------------------------
# Main render entry point
# ---------------------------------------------------------------------------

def render_preview(
    meshes: list[trimesh.Trimesh],
    out_path: str,
    *,
    size: int = 1024,
    views: tuple[str, ...] = ("top", "perspective"),
    light_azdeg: float = 315.0,
    light_altdeg: float = 45.0,
    stuck_lights: list[StuckLight] | None = None,
    light_environment: LightInfo | None = None,
    lights: list[LightInfo] | None = None,
    cameras: list[Camera] | None = None,
    background: str = "#f8f8f8",
    title: str | None = None,
) -> dict:
    """Render a list of trimesh objects to a PNG file.

    Args:
        meshes: brush meshes (output of solid_to_mesh).
        out_path: where to write the PNG.
        size: image width in pixels (height = size / len(views) approx).
        views: which views to render side-by-side. Supported:
               "top", "perspective", "north", "east", "iso",
               "camera" (uses first VMF camera),
               "camera:N" (uses the Nth VMF camera, 1-indexed).
        light_azdeg: matplotlib LightSource azimuth (deg CCW from North).
        light_altdeg: matplotlib LightSource altitude (deg above horizon).
        stuck_lights: result of find_lights_inside_brushes().
        light_environment: parsed light_environment entity (for sun arrow).
        lights: all parsed lights (for marker spheres).
        cameras: parsed VMF cameras (for "camera" view mode).
        background: axis background color.
        title: optional figure title.

    Returns:
        dict with metadata: {brush_count, view_count, stuck_count,
                              out_path, png_bytes}.
    """
    if not meshes:
        raise ValueError("render_preview: no meshes to render")

    # If a light_environment was provided, override the scene light direction
    # from the entity's yaw/pitch so the preview's shading matches the
    # actual map lighting.
    if light_environment is not None:
        light_azdeg, light_altdeg = sun_to_matplotlib_azalt(light_environment)

    light_source = LightSource(azdeg=light_azdeg, altdeg=light_altdeg)

    # Compute global bounds so all views frame the same scene.
    _mins, _maxs, center, extent = _compute_bounds(meshes)

    # Index stuck-brush mesh IDs for fast lookup.
    stuck_mesh_ids = {sl.mesh_idx for sl in (stuck_lights or [])}

    n_views = len(views)
    fig = plt.figure(figsize=(n_views * 5, 5), dpi=size // 5)
    if title:
        fig.suptitle(title, fontsize=11)

    for i, view in enumerate(views, start=1):
        ax = fig.add_subplot(1, n_views, i, projection="3d")
        ax.set_facecolor(background)

        for mi, mesh in enumerate(meshes):
            if len(mesh.faces) == 0:
                continue
            tris = mesh.triangles   # (F, 3, 3)

            # Pick base tint.
            if mi in stuck_mesh_ids:
                base = STUCK_BRUSH_TINT
            else:
                mat = _mesh_dominant_material(mesh)
                base = _material_tint(mat)

            # Per-triangle color: tile the base color across all triangles.
            colors = np.tile(np.array(base), (len(tris), 1))

            poly = Poly3DCollection(
                tris,
                facecolors=colors,
                edgecolors="#202020",
                linewidths=0.15,
                shade=True,
                lightsource=light_source,
            )
            ax.add_collection3d(poly)

        # Draw light markers (small spheres) on the perspective view only —
        # they clutter the top-down view.
        if lights and view in ("perspective", "camera") or view.startswith("camera:"):
            draw_light_markers(ax, lights, scale=extent * 0.05)

        # Draw the sun direction arrow on perspective/camera views.
        if light_environment is not None and (view == "perspective" or view.startswith("camera")):
            draw_sun_marker(ax, light_environment, center, extent)

        # Resolve the camera for "camera" / "camera:N" view modes.
        camera = None
        if view == "camera":
            camera = cameras[0] if cameras else None
        elif view.startswith("camera:"):
            try:
                idx = int(view.split(":", 1)[1])
                # cameras is sorted by index, so idx 1 = cameras[0]
                camera = cameras[idx - 1] if 1 <= idx <= len(cameras) else None
            except (ValueError, IndexError):
                camera = None

        _set_camera(ax, view, center, extent, camera=camera)
        # Show a descriptive title for camera views.
        if camera is not None and (view == "camera" or view.startswith("camera:")):
            ax.set_title(f"camera #{camera.index}", fontsize=10)
        else:
            ax.set_title(view, fontsize=10)

    plt.tight_layout()

    buf = io.BytesIO()
    plt.savefig(buf, format="png", bbox_inches="tight", pad_inches=0.1,
                facecolor=background)
    plt.close(fig)
    png_bytes = buf.getvalue()

    out_path_obj = Path(out_path)
    out_path_obj.parent.mkdir(parents=True, exist_ok=True)
    out_path_obj.write_bytes(png_bytes)

    return {
        "brush_count": len(meshes),
        "view_count": n_views,
        "stuck_count": len(stuck_mesh_ids),
        "out_path": str(out_path_obj),
        "png_bytes": len(png_bytes),
    }


# ---------------------------------------------------------------------------
# Convenience: render directly from a VMF file
# ---------------------------------------------------------------------------

def render_vmf_to_png(
    vmf_path: str,
    out_path: str,
    *,
    size: int = 1024,
    views: tuple[str, ...] | None = None,
    check_stuck_lights: bool = True,
    verbose: bool = True,
) -> dict:
    """Parse a VMF file, convert to meshes, render to PNG.

    This is the convenience entry point for CLI users. It does the full
    pipeline: parse_vmf → solid_to_mesh → (optional light analysis) →
    render_preview.

    Args:
        vmf_path: input .vmf file.
        out_path: output .png file.
        size: PNG width in pixels.
        views: which views to render. If None, defaults to:
               - ("camera", "perspective") if the VMF declares any cameras,
               - ("top", "perspective") otherwise.
        check_stuck_lights: if True, run the light-stuck-in-brush test
            and tint offending brushes red.
        verbose: print progress to stderr.

    Returns:
        dict from render_preview + extra diagnostics.
    """
    if verbose:
        print(f"preview: parsing {vmf_path} ...", file=sys.stderr)
    solids = parse_vmf(vmf_path)

    meshes: list[trimesh.Trimesh] = []
    for solid in solids:
        try:
            m = solid_to_mesh(solid)
            meshes.append(m)
        except Exception as e:
            print(f"preview: WARNING skipping solid id={solid.solid_id}: {e}",
                  file=sys.stderr)
    if verbose:
        print(f"preview: {len(meshes)}/{len(solids)} brushes meshed",
              file=sys.stderr)

    # Parse lights for visualization + stuck-brush detection.
    lights = parse_lights(vmf_path)
    light_env = next((l for l in lights if l.is_environment), None)

    stuck_lights = None
    if check_stuck_lights:
        stuck_lights = find_lights_inside_brushes(lights, meshes)
        if stuck_lights:
            report_stuck_lights(stuck_lights)

    # Parse cameras (Hammer's editor cameras, declared in the .vmdsl
    # `cameras { camera { at (...) look (...) } }` block).
    cameras = parse_cameras(vmf_path)
    if verbose:
        n_cams = len(cameras)
        if n_cams:
            print(f"preview: {n_cams} editor camera(s) parsed", file=sys.stderr)

    # Default views: prefer the editor camera if the map declares one,
    # otherwise fall back to top + perspective.
    if views is None:
        if cameras:
            views = ("camera", "perspective")
        else:
            views = ("top", "perspective")

    if verbose:
        light_count = len(lights)
        env_str = "yes" if light_env else "no"
        stuck_str = f", {len(stuck_lights)} stuck" if stuck_lights else ""
        print(f"preview: {light_count} lights (env: {env_str}{stuck_str})",
              file=sys.stderr)
        print(f"preview: views = {list(views)}", file=sys.stderr)

    result = render_preview(
        meshes,
        out_path,
        size=size,
        views=views,
        stuck_lights=stuck_lights,
        light_environment=light_env,
        lights=lights,
        cameras=cameras,
        title=Path(vmf_path).name,
    )
    if verbose:
        print(f"preview: wrote {out_path} ({result['png_bytes']} bytes)",
              file=sys.stderr)
    return result
