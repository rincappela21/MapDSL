"""Render real-world VMF maps with smart camera placement.

For maps with skybox brushes enclosing the play area (dream0, mer_garden),
place the camera INSIDE the skybox looking at the play-area centroid.
For maps without skybox (yay2), just use the standard 3/4 view.
"""
import sys
from pathlib import Path

import numpy as np
import trimesh
from mapdsl.preview.vmf_mesh import parse_vmf, solid_to_mesh, parse_cameras, Camera as VmfCamera
from mapdsl.preview.lights import parse_lights, sun_direction, sun_to_matplotlib_azalt
from mapdsl.preview.software_render import Camera, render_scene
from mapdsl.preview.render import (
    _material_tint, _mesh_dominant_material, _compute_bounds,
    _draw_sun_arrow_2d, _draw_light_markers_2d, STUCK_BRUSH_TINT,
    find_lights_inside_brushes,
)
from PIL import Image, ImageDraw, ImageFont
from pathlib import Path
import io

_EXTRACT_UNBOUND = object()




def _render_vmf_smart_part1(verbose, vmf_path):
    sky_mins = _EXTRACT_UNBOUND
    sky_maxs = _EXTRACT_UNBOUND
    if verbose:
        print(f"smart_render: parsing {vmf_path}...", file=sys.stderr)
    solids = parse_vmf(vmf_path)

    meshes = []
    bad = 0
    for solid in solids:
        try:
            m = solid_to_mesh(solid)
            meshes.append(m)
        except Exception as e:
            bad += 1
    if verbose:
        print(f"smart_render: {len(meshes)}/{len(solids)} brushes meshed ({bad} failed)", file=sys.stderr)

    # Find skybox and real geometry.
    sky_meshes = []
    real_meshes = []
    for m in meshes:
        mats = m.metadata.get('materials', [])
        is_sky = any('skybox' in (mat or '').lower() for mat in mats)
        if is_sky:
            sky_meshes.append(m)
        else:
            real_meshes.append(m)
    if verbose and sky_meshes:
        print(f"smart_render: {len(sky_meshes)} skybox brushes detected", file=sys.stderr)

    # Compute play-area bounds (real meshes only).
    if not real_meshes:
        real_meshes = meshes   # fallback
    _mins, _maxs, real_center, real_extent = _compute_bounds(real_meshes)

    # Better: filter out tiny outlier brushes and recompute bounds.
    # A common pattern: maps have a few giant brushes (the floor, skybox
    # walls) and many small detail brushes (props, lights fixtures).
    # We want the camera centered on the "concentrated mass" of geometry.
    if real_meshes:
        centroids = np.array([(m.bounds[0] + m.bounds[1]) / 2 for m in real_meshes])
        median_centroid = np.median(centroids, axis=0)
        # Use 90th percentile of distance from median as the "effective extent"
        dists = np.linalg.norm(centroids - median_centroid, axis=1)
        eff_extent = float(np.percentile(dists, 90)) * 1.3
        real_center_eff = median_centroid
    else:
        eff_extent = real_extent
        real_center_eff = real_center

    # Compute skybox bounds.
    if sky_meshes:
        all_sky_v = np.concatenate([m.vertices for m in sky_meshes])
        sky_mins = all_sky_v.min(0)
        sky_maxs = all_sky_v.max(0)
        sky_center = (sky_mins + sky_maxs) / 2
        if verbose:
            print(f"smart_render: skybox bounds [{sky_mins.tolist()}, {sky_maxs.tolist()}]", file=sys.stderr)
            print(f"smart_render: play-area center {real_center.tolist()}, extent {real_extent:.0f}", file=sys.stderr)

    # Lights
    lights = parse_lights(vmf_path)
    light_env = next((l for l in lights if l.is_environment), None)
    if verbose:
        env_str = "yes" if light_env else "no"
        print(f"smart_render: {len(lights)} lights (env: {env_str})", file=sys.stderr)

    # Sun direction
    if light_env is not None:
        light_azdeg, light_altdeg = sun_to_matplotlib_azalt(light_env)
    else:
        light_azdeg, light_altdeg = 315.0, 45.0
    az_r = np.radians(light_azdeg)
    alt_r = np.radians(light_altdeg)
    return sky_meshes, real_meshes, real_center, real_extent, eff_extent, real_center_eff, sky_mins, sky_maxs, lights, light_env, az_r, alt_r


def _render_vmf_smart_part2(
    cameras_to_render,
    size,
    verbose,
    sky_meshes,
    sky_mins,
    sky_maxs,
    real_meshes,
    mesh_tints,
    light_dir,
    light_env,
    real_center,
    real_extent,
    lights,
    stuck_lights,
    vmf_path,
):
    font = _EXTRACT_UNBOUND
    n_views = len(cameras_to_render)
    panel_w = max(400, size // n_views)
    panel_h = max(300, int(panel_w * 0.65))
    bg_rgb = (248, 248, 248)

    panels = []
    for view_name, cam in cameras_to_render:
        if verbose:
            print(f"smart_render: rendering view '{view_name}' from pos={cam.pos.tolist()}", file=sys.stderr)
        # Render real geometry first, then skybox.
        # If we're inside the skybox, we want to see the skybox from inside
        # (its inner faces). If we're outside, we want to see it as a box.
        # Use cutaway-ish logic: if camera is inside skybox, hide skybox
        # faces pointing AWAY from camera (back-face cull does this).
        # If outside, hide skybox entirely so it doesn't occlude.
        if sky_meshes:
            cam_inside_skybox = (
                np.all(cam.pos > sky_mins) and np.all(cam.pos < sky_maxs)
            )
            if cam_inside_skybox:
                # Render skybox with very faint tint so it shows in the bg
                # but doesn't obscure the play area.
                all_meshes = real_meshes + sky_meshes
                all_tints = mesh_tints + [(0.92, 0.94, 0.98)] * len(sky_meshes)
            else:
                # Skip skybox — render only real geometry
                all_meshes = real_meshes
                all_tints = mesh_tints
        else:
            all_meshes = real_meshes
            all_tints = mesh_tints

        panel = render_scene(
            all_meshes, cam, light_dir,
            width=panel_w, height=panel_h,
            bg_color=bg_rgb,
            mesh_tints=all_tints,
            ambient=0.32, diffuse=0.68,
        )

        img = Image.fromarray(panel, mode="RGB")
        draw = ImageDraw.Draw(img)

        # Draw sun arrow on perspective view
        if light_env is not None and view_name == "perspective":
            _draw_sun_arrow_2d(draw, light_env, cam, real_center, real_extent, panel_w, panel_h)

        # Draw light markers
        if view_name in ("perspective", "north", "east"):
            _draw_light_markers_2d(draw, lights, stuck_lights, cam, panel_w, panel_h)

        # Panel title
        try:
            font = ImageFont.load_default()
        except Exception:
            font = None
        draw.text((6, 4), view_name, fill=(0, 0, 0), font=font)

        panels.append(np.array(img))

    final = np.concatenate(panels, axis=1)

    # Title at top
    title = Path(vmf_path).name
    title_h = 22
    title_img = np.full((title_h, final.shape[1], 3), bg_rgb, dtype=np.uint8)
    title_pil = Image.fromarray(title_img, mode="RGB")
    td = ImageDraw.Draw(title_pil)
    try:
        font = ImageFont.load_default()
    except Exception:
        font = None
    return n_views, font, final, title, title_pil, td


def _render_vmf_smart_part3(
    view,
    eff_extent,
    real_center_eff,
    sky_meshes,
    sky_mins,
    sky_maxs,
    real_extent,
    real_center,
    cameras_to_render,
):
    if view == "top":
        # Always top-down at the play area
        dist = eff_extent * 2.0
        cam = Camera(
            pos=real_center_eff + np.array([0.0, 0.0, dist * 1.5]),
            look_at=real_center_eff,
            up=np.array([0.0, 1.0, 0.0]),
            fov_deg=45.0,
            far=2_000_000.0,
        )
    elif view == "perspective":
        if sky_meshes:
            # Camera inside the skybox, near the play-area centroid,
            # offset by a moderate distance (not too far — we want
            # the geometry to fill the frame).
            # Use the play-area's median extent, not the max — outlier
            # brushes (far-away skybox or distant decor) shouldn't
            # push the camera back too far.
            offset_dist = eff_extent * 1.5
            offset = np.array([
                -offset_dist * 0.7,
                -offset_dist * 0.7,
                offset_dist * 0.35,
            ])
            cam_pos = real_center_eff + offset
            # Clamp camera position to inside the skybox (with margin).
            if sky_meshes:
                cam_pos = np.maximum(cam_pos, sky_mins + 50.0)
                cam_pos = np.minimum(cam_pos, sky_maxs - 50.0)
            # Look at the play-area center.
            look_at = real_center_eff
            cam = Camera(
                pos=cam_pos,
                look_at=look_at,
                fov_deg=55.0,
                far=2_000_000.0,
            )
        else:
            # No skybox — standard 3/4 view from outside.
            dist = eff_extent * 1.8
            cam = Camera(
                pos=real_center_eff + np.array([-0.7, -0.7, 0.45]) * dist,
                look_at=real_center_eff,
                fov_deg=55.0,
                far=2_000_000.0,
            )
    elif view == "north":
        dist = real_extent * 2.4
        cam = Camera(
            pos=real_center + np.array([0.0, dist, real_extent * 0.3]),
            look_at=real_center,
            fov_deg=50.0,
            far=2_000_000.0,
        )
    elif view == "east":
        dist = real_extent * 2.4
        cam = Camera(
            pos=real_center + np.array([dist, 0.0, real_extent * 0.3]),
            look_at=real_center,
            fov_deg=50.0,
            far=2_000_000.0,
        )
    else:
        # Default to perspective
        dist = real_extent * 2.4
        cam = Camera(
            pos=real_center + np.array([-0.7, -0.7, 0.45]) * dist,
            look_at=real_center,
            fov_deg=55.0,
            far=2_000_000.0,
        )
    cameras_to_render.append((view, cam))


def render_vmf_smart(vmf_path: str, out_path: str, *,
                      views: tuple[str, ...] = ("perspective", "top"),
                      size: int = 1280,
                      verbose: bool = True) -> dict:
    """Render a VMF with smart camera placement.

    Strategy:
      1. If the VMF has a usable editor camera (pos != look), use it.
      2. If the VMF has skybox brushes, place a perspective camera INSIDE
         the skybox at the play-area centroid, looking at the centroid
         from a corner above.
      3. Otherwise, fall back to the standard 3/4 view from outside.
    
    Always renders the requested views. The "perspective" view uses the
    smart placement; "top" always looks straight down.
    """
    _extract_result = _render_vmf_smart_part1(verbose, vmf_path)
    sky_meshes = _extract_result[0]
    real_meshes = _extract_result[1]
    real_center = _extract_result[2]
    real_extent = _extract_result[3]
    eff_extent = _extract_result[4]
    real_center_eff = _extract_result[5]
    sky_mins = _extract_result[6]
    sky_maxs = _extract_result[7]
    lights = _extract_result[8]
    light_env = _extract_result[9]
    az_r = _extract_result[10]
    alt_r = _extract_result[11]
    light_dir = np.array([
        -np.cos(alt_r) * np.sin(az_r),
        -np.cos(alt_r) * np.cos(az_r),
        -np.sin(alt_r),
    ])
    
    # Per-mesh tints.
    stuck_mesh_ids = set()
    stuck_lights = find_lights_inside_brushes(lights, real_meshes)
    for sl in stuck_lights:
        stuck_mesh_ids.add(sl.mesh_idx)
    if stuck_lights and verbose:
        print(f"smart_render: {len(stuck_lights)} stuck lights detected", file=sys.stderr)
    
    mesh_tints = []
    for mi, mesh in enumerate(real_meshes):
        if mi in stuck_mesh_ids:
            mesh_tints.append(STUCK_BRUSH_TINT)
        else:
            mat = _mesh_dominant_material(mesh)
            mesh_tints.append(_material_tint(mat))
    
    # Tint skybox meshes semi-transparent (light blue, low opacity).
    sky_tints = [(0.78, 0.84, 0.92)] * len(sky_meshes)
    
    # Construct cameras.
    cameras_to_render = []
    for view in views:
        _render_vmf_smart_part3(view, eff_extent, real_center_eff, sky_meshes, sky_mins, sky_maxs, real_extent, real_center, cameras_to_render)
    
    # Render each panel.
    _extract_result2 = _render_vmf_smart_part2(cameras_to_render, size, verbose, sky_meshes, sky_mins, sky_maxs, real_meshes, mesh_tints, light_dir, light_env, real_center, real_extent, lights, stuck_lights, vmf_path)
    n_views = _extract_result2[0]
    font = _extract_result2[1]
    final = _extract_result2[2]
    title = _extract_result2[3]
    title_pil = _extract_result2[4]
    td = _extract_result2[5]
    td.text((6, 4), title, fill=(0, 0, 0), font=font)
    final = np.concatenate([np.array(title_pil), final], axis=0)
    
    out_path_obj = Path(out_path)
    out_path_obj.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(final, mode="RGB").save(str(out_path_obj))
    
    if verbose:
        print(f"smart_render: wrote {out_path} ({out_path_obj.stat().st_size} bytes)", file=sys.stderr)
    
    return {
        "brush_count": len(real_meshes),
        "view_count": n_views,
        "stuck_count": len(stuck_mesh_ids),
        "out_path": str(out_path_obj),
        "png_bytes": out_path_obj.stat().st_size,
    }


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("input", help="Input .vmf file")
    p.add_argument("-o", "--output", help="Output .png file")
    p.add_argument("--size", type=int, default=1280)
    p.add_argument("--views", default="perspective,top",
                    help="Comma-separated views: perspective, top, north, east")
    args = p.parse_args()
    
    out = args.output or args.input.replace(".vmf", "_preview.png")
    views = tuple(v.strip() for v in args.views.split(",") if v.strip())
    
    result = render_vmf_smart(args.input, out, views=views, size=args.size)
    print(f"Rendered {result['brush_count']} brushes ({result['view_count']} views, "
          f"{result['stuck_count']} stuck-light warnings) to {result['out_path']}")
