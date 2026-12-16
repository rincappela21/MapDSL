"""Render VMF-defined brushes to a flat-shaded PNG preview.

Backend: pure-numpy software renderer with per-pixel Z-buffer
(see `software_render.py`). Replaces the matplotlib `Poly3DCollection`
backend which used a per-triangle painter's algorithm that produced
severe see-through artifacts on hollow geometry.

Output: a single PNG with one or more view panels side-by-side.
Default views: ("camera", "perspective") if the VMF declares cameras,
                ("top", "perspective") otherwise.

Each panel is a rasterized 3D view with:
  - Proper hidden surface removal (per-pixel Z-buffer)
  - Back-face culling (CCW-outward winding convention)
  - Flat shading with a single directional light + ambient
  - Material-category tinting (concrete=tan, brick=red-brown, etc.)
  - Stuck-light brushes tinted bright red
  - Sun-direction arrow drawn in 2D screen space
  - Light-entity markers drawn as 2D circles
"""
from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import Iterable

import numpy as np
import trimesh
from PIL import Image, ImageDraw, ImageFont

from .vmf_mesh import (
    Camera as VmfCamera,
    Solid,
    parse_vmf,
    parse_cameras,
    solid_to_mesh,
)
from .lights import (
    LightInfo,
    find_lights_inside_brushes,
    parse_lights,
    report_stuck_lights,
    sun_direction,
    StuckLight,
)
from .software_render import (
    Camera,
    camera_for_view,
    render_multi_view,
    render_scene,
)

_EXTRACT_UNBOUND = object()




# ---------------------------------------------------------------------------
# Material → color mapping
# ---------------------------------------------------------------------------

MATERIAL_CATEGORIES = {
    "concrete": (0.74, 0.68, 0.62),
    "brick":    (0.72, 0.32, 0.20),
    "stone":    (0.58, 0.55, 0.50),
    "metal":    (0.55, 0.58, 0.62),
    "wood":     (0.65, 0.45, 0.25),
    "glass":    (0.45, 0.65, 0.80),
    "plaster":  (0.88, 0.84, 0.78),
    "tile":     (0.80, 0.78, 0.72),
    "dirt":     (0.42, 0.32, 0.20),
    "grass":    (0.30, 0.55, 0.25),
    "sand":     (0.85, 0.78, 0.55),
    "snow":     (0.92, 0.92, 0.95),
    "rock":     (0.50, 0.45, 0.42),
    "water":    (0.20, 0.40, 0.70),
    "caulk":    (0.70, 0.40, 0.70),
}

TOOLS_TINT = (0.95, 0.20, 0.95)
NODRAW_TINT = (0.85, 0.15, 0.85)
DEFAULT_TINT = (0.75, 0.73, 0.70)
STUCK_BRUSH_TINT = (0.95, 0.15, 0.15)


def _material_tint(material: str) -> tuple[float, float, float]:
    if not material:
        return DEFAULT_TINT
    mat_lower = material.lower()
    if mat_lower.startswith("tools/toolsnodraw"):
        return NODRAW_TINT
    if mat_lower.startswith("tools/"):
        return TOOLS_TINT
    parts = mat_lower.split("/")
    if parts:
        cat = parts[0]
        if cat in MATERIAL_CATEGORIES:
            return MATERIAL_CATEGORIES[cat]
    return DEFAULT_TINT


def _mesh_dominant_material(mesh: trimesh.Trimesh) -> str:
    mats = mesh.metadata.get("materials", [])
    for m in mats:
        if m and not m.lower().startswith("tools/"):
            return m
    for m in mats:
        if m:
            return m
    return ""


# ---------------------------------------------------------------------------
# Camera framing
# ---------------------------------------------------------------------------

def _compute_bounds(meshes: Iterable[trimesh.Trimesh]):
    all_v = np.concatenate([m.vertices for m in meshes if len(m.vertices) > 0])
    if len(all_v) == 0:
        return np.zeros(3), np.zeros(3), np.zeros(3), 100.0
    mins = all_v.min(axis=0)
    maxs = all_v.max(axis=0)
    center = (mins + maxs) / 2.0
    extent = float((maxs - mins).max()) / 2.0 * 1.15
    if extent < 1.0:
        extent = 100.0
    return mins, maxs, center, extent


# ---------------------------------------------------------------------------
# 2D overlay: project world point to screen pixels
# ---------------------------------------------------------------------------

def _project_to_screen(world_pts: np.ndarray, camera: Camera,
                       width: int, height: int) -> np.ndarray:
    """Project an (N, 3) array of world-space points to (N, 2) screen pixels.

    Points behind the camera (w <= 0) get (-1, -1) as a sentinel.
    """
    aspect = width / height
    vp = camera.view_proj(aspect)

    n = world_pts.shape[0]
    ones = np.ones((n, 1))
    pts_h = np.concatenate([world_pts, ones], axis=1)  # (N, 4)
    clips = pts_h @ vp.T  # (N, 4)

    w = clips[:, 3]
    valid = w > 1e-6
    safe_w = np.where(valid, w, 1.0)
    ndc_x = clips[:, 0] / safe_w
    ndc_y = clips[:, 1] / safe_w

    sx = (ndc_x * 0.5 + 0.5) * width
    sy = (1.0 - (ndc_y * 0.5 + 0.5)) * height

    # Mark invalid points
    sx = np.where(valid, sx, -1.0)
    sy = np.where(valid, sy, -1.0)
    return np.stack([sx, sy], axis=1)


# ---------------------------------------------------------------------------
# Main entry: render_preview
# ---------------------------------------------------------------------------

def _render_preview_part1(
    views,
    cameras,
    center,
    extent,
    meshes,
    light_dir,
    panel_width,
    panel_height,
    bg_rgb,
    mesh_tints,
    light_environment,
    lights,
    stuck_lights,
    prop_entities,
    panels,
    panel_meta,
):
    font = _EXTRACT_UNBOUND
    for view in views:
        # Resolve the VMF camera if this is a "camera" view.
        vmf_cam = None
        if view == "camera":
            vmf_cam = cameras[0] if cameras else None
        elif view.startswith("camera:"):
            try:
                idx = int(view.split(":", 1)[1])
                vmf_cam = cameras[idx - 1] if cameras and 1 <= idx <= len(cameras) else None
            except (ValueError, IndexError):
                vmf_cam = None

        # Convert VmfCamera → software_render.Camera if provided.
        sr_camera = None
        if vmf_cam is not None:
            sr_camera = Camera(
                pos=vmf_cam.pos.copy(),
                look_at=vmf_cam.look.copy(),
                fov_deg=60.0,   # Hammer editor default-ish
            )
        else:
            sr_camera = camera_for_view(view, center, extent)

        # Render this panel.
        panel = render_scene(
            meshes, sr_camera, light_dir,
            width=panel_width, height=panel_height,
            bg_color=bg_rgb,
            mesh_tints=mesh_tints,
            ambient=0.32, diffuse=0.68,
        )

        # Convert to PIL Image for 2D overlay drawing.
        img = Image.fromarray(panel, mode="RGB")
        draw = ImageDraw.Draw(img)

        # Draw sun-direction arrow (in 2D screen space, projected from
        # world-space sun position).
        if light_environment is not None and view in ("perspective", "camera") \
                or view.startswith("camera:"):
            _draw_sun_arrow_2d(draw, light_environment, sr_camera,
                               center, extent, panel_width, panel_height)

        # Draw light-entity markers (project world origin → screen pixel).
        if lights and (view == "perspective" or view.startswith("camera")):
            _draw_light_markers_2d(draw, lights, stuck_lights or [],
                                     sr_camera, panel_width, panel_height)

        # Phase 5: draw prop_static markers (small colored squares).
        # These visualize scattered prop placements — the preview can't
        # render .mdl models, so we just show their world positions.
        if prop_entities and view in ("perspective", "top", "north", "east") \
                or (view == "camera" or view.startswith("camera:")):
            prop_origins = [p.origin for p in prop_entities]
            prop_colors = [p.visgroup_color for p in prop_entities]
            _draw_prop_markers_2d(draw, prop_origins, prop_colors,
                                    sr_camera, panel_width, panel_height,
                                    radius=3 if view != "top" else 2)

        # Panel title.
        title_text = view
        if vmf_cam is not None and (view == "camera" or view.startswith("camera:")):
            title_text = f"camera #{vmf_cam.index}"
        try:
            font = ImageFont.load_default()
        except Exception:
            font = None
        draw.text((6, 4), title_text, fill=(0, 0, 0), font=font)

        panels.append(np.array(img))
        panel_meta.append({"view": view, "camera": sr_camera, "vmf_camera": vmf_cam})
    return font


def _render_preview_part2(
    meshes,
    cutaway,
    light_environment,
    light_azdeg,
    light_altdeg,
    stuck_lights,
    background,
    views,
    panel_width,
    size,
    panel_height,
):
    if not meshes:
        raise ValueError("render_preview: no meshes to render")

    # Apply cutaway: hide brushes whose TOP face is at the scene's max Z
    # (i.e. ceiling brushes). Useful for inspecting interiors from outside.
    if cutaway:
        meshes = _apply_cutaway(meshes)

    # Override scene light direction from light_environment if provided.
    if light_environment is not None:
        from .lights import sun_to_matplotlib_azalt
        light_azdeg, light_altdeg = sun_to_matplotlib_azalt(light_environment)

    # Convert (azdeg, altdeg) to a world-space light direction (direction
    # photons travel).
    az_r = np.radians(light_azdeg)
    alt_r = np.radians(light_altdeg)
    # matplotlib LightSource: azdeg=0 means light from +Y (north), azdeg=90
    # means light from +X (east). altdeg=90 is overhead.
    # Light direction = direction light TRAVELS.
    # If sun is in the north (azdeg=0) at altitude=45, photons travel south
    # and downward: (0, -cos(45), -sin(45)).
    # If sun is in the east (azdeg=90) at altitude=45, photons travel west
    # and downward: (-cos(45), 0, -sin(45)).
    light_dir = np.array([
        -np.cos(alt_r) * np.sin(az_r),    # X: -sin(az) for east→west travel
        -np.cos(alt_r) * np.cos(az_r),    # Y: -cos(az) for north→south travel
        -np.sin(alt_r),                    # Z: -sin(alt) (always downward)
    ])

    _mins, _maxs, center, extent = _compute_bounds(meshes)

    # Per-mesh tints.
    stuck_mesh_ids = {sl.mesh_idx for sl in (stuck_lights or [])}
    mesh_tints: list[tuple[float, float, float]] = []
    for mi, mesh in enumerate(meshes):
        if mi in stuck_mesh_ids:
            mesh_tints.append(STUCK_BRUSH_TINT)
        else:
            mat = _mesh_dominant_material(mesh)
            mesh_tints.append(_material_tint(mat))

    # Background as RGB tuple.
    bg_rgb = _parse_css_color(background)

    # Per-panel resolution.
    n_views = len(views)
    if panel_width is None:
        panel_width = max(256, size // n_views)
    if panel_height is None:
        panel_height = max(256, int(panel_width * 0.6))

    # Build one Camera per view, then render each panel separately so we can
    # draw 2D overlays (sun arrow, light markers) on the right panel.
    panels: list[np.ndarray] = []
    panel_meta: list[dict] = []
    return meshes, light_dir, center, extent, stuck_mesh_ids, mesh_tints, bg_rgb, n_views, panel_width, panel_height, panels, panel_meta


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
    cameras: list[VmfCamera] | None = None,
    background: str = "#f8f8f8",
    title: str | None = None,
    panel_width: int | None = None,
    panel_height: int | None = None,
    cutaway: bool = False,
    prop_entities: list | None = None,
) -> dict:
    """Render meshes to a multi-view PNG using the numpy software renderer.

    Args:
        meshes: brush meshes (output of solid_to_mesh).
        out_path: where to write the PNG.
        size: target image width in pixels (split across panels).
        views: which views to render. Supported: "top", "perspective",
               "north", "east", "iso", "camera" (first VMF camera),
               "camera:N" (Nth VMF camera, 1-indexed).
        light_azdeg: sun azimuth in degrees (matplotlib convention).
        light_altdeg: sun altitude in degrees above horizon.
        stuck_lights: result of find_lights_inside_brushes().
        light_environment: parsed light_environment entity (overrides light_*).
        lights: all parsed lights (for marker circles).
        cameras: parsed VMF editor cameras.
        background: CSS color string for background.
        title: optional figure title.
        cutaway: if True, hide brushes whose top face's Z is above the
                 scene's average ceiling — useful for inspecting interiors
                 (e.g. seeing stairs/wedges inside a room when the camera
                 is outside).

    Returns:
        dict with metadata.
    """
    meshes, light_dir, center, extent, stuck_mesh_ids, mesh_tints, bg_rgb, n_views, panel_width, panel_height, panels, panel_meta = _render_preview_part2(meshes, cutaway, light_environment, light_azdeg, light_altdeg, stuck_lights, background, views, panel_width, size, panel_height)

    _extract_result = _render_preview_part1(views, cameras, center, extent, meshes, light_dir, panel_width, panel_height, bg_rgb, mesh_tints, light_environment, lights, stuck_lights, prop_entities, panels, panel_meta)
    font = _extract_result[0]

    # Concatenate panels horizontally.
    final = np.concatenate(panels, axis=1)

    # Optional figure title at the top.
    if title:
        title_h = 22
        title_img = np.full((title_h, final.shape[1], 3), bg_rgb, dtype=np.uint8)
        title_pil = Image.fromarray(title_img, mode="RGB")
        td = ImageDraw.Draw(title_pil)
        try:
            font = ImageFont.load_default()
        except Exception:
            font = None
        td.text((6, 4), title, fill=(0, 0, 0), font=font)
        final = np.concatenate([np.array(title_pil), final], axis=0)

    # Save PNG.
    out_path_obj = Path(out_path)
    out_path_obj.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(final, mode="RGB").save(str(out_path_obj))

    return {
        "brush_count": len(meshes),
        "view_count": n_views,
        "stuck_count": len(stuck_mesh_ids),
        "out_path": str(out_path_obj),
        "png_bytes": out_path_obj.stat().st_size,
        "panel_size": [panel_width, panel_height],
    }


# ---------------------------------------------------------------------------
# 2D overlay drawing
# ---------------------------------------------------------------------------

def _draw_sun_arrow_2d(draw: ImageDraw.Image,
                       light_env: LightInfo,
                       camera: Camera,
                       center: np.ndarray, extent: float,
                       width: int, height: int) -> None:
    """Draw a yellow arrow from the sun toward the scene center.

    Projects two world-space points (sun position + target) to screen
    pixels and draws an arrow between them. Falls back to nothing if the
    sun is behind the camera.
    """
    sun_dir = sun_direction(light_env)  # direction photons travel
    arrow_length = extent * 1.2
    # Sun position is "behind" the scene, opposite to photon travel:
    sun_pos = center - sun_dir * arrow_length * 1.5
    target = center

    pts = _project_to_screen(np.array([sun_pos, target]), camera, width, height)
    (sx0, sy0), (sx1, sy1) = pts
    if sx0 < 0 or sx1 < 0:
        return  # off-screen / behind camera

    # Yellow line.
    draw.line([(int(sx0), int(sy0)), (int(sx1), int(sy1))],
              fill=(255, 204, 0), width=3)
    # Arrowhead (small triangle at the target end).
    dx = sx1 - sx0
    dy = sy1 - sy0
    L = (dx * dx + dy * dy) ** 0.5
    if L < 1.0:
        return
    ux = dx / L
    uy = dy / L
    head_len = 14.0
    head_w = 5.0
    tip = (sx1, sy1)
    base_x = sx1 - ux * head_len
    base_y = sy1 - uy * head_len
    # Perpendicular for arrowhead width
    px = -uy
    py = ux
    p1 = (base_x + px * head_w, base_y + py * head_w)
    p2 = (base_x - px * head_w, base_y - py * head_w)
    draw.polygon([tip, p1, p2], fill=(255, 204, 0))


def _draw_light_markers_2d(draw: ImageDraw.Image,
                            lights: list[LightInfo],
                            stuck_lights: list[StuckLight],
                            camera: Camera,
                            width: int, height: int) -> None:
    """Draw small circles at each non-environment light's projected origin.

    Stuck lights are drawn in red; others in their _light color.
    """
    stuck_ids = {sl.light_idx for sl in stuck_lights}

    points = []
    colors = []
    radii = []
    for li, light in enumerate(lights):
        if light.is_environment:
            continue
        points.append(light.origin)
        if li in stuck_ids:
            colors.append((255, 30, 30))
            radii.append(7)
        else:
            c = light.light_color
            colors.append((c[0], c[1], c[2]))
            radii.append(5)

    if not points:
        return

    pts = _project_to_screen(np.array(points), camera, width, height)
    for (sx, sy), color, r in zip(pts, colors, radii):
        if sx < 0:
            continue
        # Outer dark outline + colored fill.
        draw.ellipse([sx - r - 1, sy - r - 1, sx + r + 1, sy + r + 1],
                     fill=(0, 0, 0))
        draw.ellipse([sx - r, sy - r, sx + r, sy + r], fill=tuple(color))


def _draw_prop_markers_2d(draw: ImageDraw.Image,
                          prop_origins: list[np.ndarray],
                          prop_colors: list[tuple[int, int, int]],
                          camera: Camera,
                          width: int, height: int,
                          radius: int = 3) -> None:
    """Draw small filled squares at each prop_static origin.

    Used to visualize scattered prop placements in the preview (since
    the preview only renders brush geometry, not prop models).
    Each prop is colored by its visgroup color so you can see which
    scatter block it belongs to.
    """
    if not prop_origins:
        return
    pts = _project_to_screen(np.array(prop_origins), camera, width, height)
    for (sx, sy), color in zip(pts, prop_colors):
        if sx < 0:
            continue
        # Small dark outline + colored square.
        draw.rectangle([sx - radius - 1, sy - radius - 1,
                         sx + radius + 1, sy + radius + 1],
                        fill=(0, 0, 0))
        draw.rectangle([sx - radius, sy - radius,
                         sx + radius, sy + radius],
                        fill=tuple(color))


def _parse_css_color(s: str) -> tuple[int, int, int]:
    """Parse a CSS-style color string (#RRGGBB or 'rgb(r, g, b)')."""
    s = s.strip()
    if s.startswith("#"):
        hex_str = s[1:]
        if len(hex_str) == 6:
            r = int(hex_str[0:2], 16)
            g = int(hex_str[2:4], 16)
            b = int(hex_str[4:6], 16)
            return (r, g, b)
        if len(hex_str) == 3:
            r = int(hex_str[0] * 2, 16)
            g = int(hex_str[1] * 2, 16)
            b = int(hex_str[2] * 2, 16)
            return (r, g, b)
    # Fall back to white.
    return (248, 248, 248)


def _apply_cutaway(meshes: list[trimesh.Trimesh]) -> list[trimesh.Trimesh]:
    """Filter out ceiling brushes for inspecting interiors.

    A "ceiling brush" is a thin horizontal slab in the top half of the scene.
    Specifically:
      - It's flat: z_extent < 0.2 * min(x_extent, y_extent)
      - It's high: z_min > scene_max_z / 2

    This keeps tall pillars, walls, and floor slabs, while hiding ceilings
    so the interior of a room becomes visible from outside.
    """
    if not meshes:
        return meshes
    valid = [m for m in meshes if len(m.vertices) > 0]
    if not valid:
        return meshes
    all_max_z = max(m.bounds[1, 2] for m in valid)
    height_threshold = all_max_z / 2.0   # top half of scene

    kept: list[trimesh.Trimesh] = []
    skipped = 0
    for m in valid:
        z_max = m.bounds[1, 2]
        z_min = m.bounds[0, 2]
        x_extent = m.bounds[1, 0] - m.bounds[0, 0]
        y_extent = m.bounds[1, 1] - m.bounds[0, 1]
        z_extent = z_max - z_min
        # Slab test: z is much smaller than x and y.
        is_slab = (z_extent < 0.2 * min(x_extent, y_extent))
        # Ceiling test: slab AND in the top half of the scene.
        is_ceiling = is_slab and (z_min > height_threshold)
        if is_ceiling:
            skipped += 1
        else:
            kept.append(m)
    if skipped:
        import sys
        print(f"preview: cutaway skipped {skipped} ceiling brush(es)",
              file=sys.stderr)
    return kept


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
    cutaway: bool = False,
) -> dict:
    """Parse a VMF file, convert to meshes, render to PNG.

    Args:
        vmf_path: input .vmf file.
        out_path: output .png file.
        size: target total image width in pixels.
        views: which views to render. None → auto-detect.
        check_stuck_lights: if True, run the stuck-light test.
        verbose: print progress to stderr.
        cutaway: if True, hide ceiling brushes for interior inspection.

    Returns:
        dict from render_preview.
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

    lights = parse_lights(vmf_path)
    light_env = next((l for l in lights if l.is_environment), None)

    stuck_lights = None
    if check_stuck_lights:
        stuck_lights = find_lights_inside_brushes(lights, meshes)
        if stuck_lights:
            report_stuck_lights(stuck_lights)

    cameras = parse_cameras(vmf_path)
    if verbose:
        n_cams = len(cameras)
        if n_cams:
            print(f"preview: {n_cams} editor camera(s) parsed", file=sys.stderr)

    # Phase 5: parse prop_static point entities for scatter visualization.
    from .vmf_mesh import parse_prop_entities
    prop_entities = parse_prop_entities(vmf_path)
    if verbose and prop_entities:
        # Count by visgroup
        from collections import Counter
        vg_counts = Counter(p.visgroup_id for p in prop_entities)
        n_scatter = sum(1 for v in vg_counts if v > 0)
        n_other = vg_counts.get(0, 0)
        print(f"preview: {len(prop_entities)} point entities "
              f"({n_scatter} scatter visgroup(s), {n_other} ungrouped)",
              file=sys.stderr)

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
        cutaway=cutaway,
        prop_entities=prop_entities,
    )
    if verbose:
        print(f"preview: wrote {out_path} ({result['png_bytes']} bytes)",
              file=sys.stderr)
    return result
