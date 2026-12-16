"""Pure-numpy software renderer with per-pixel Z-buffer.

Replaces matplotlib's `Poly3DCollection(shade=True, lightsource=...)` which
uses a per-triangle painter's algorithm (sort by centroid depth, paint
back-to-front). The painter's algorithm is fundamentally broken for:

  - Hollow rooms (back wall visible through front wall)
  - Concave geometry arrangements
  - Any scene where triangle centroids don't correctly order depth

This module implements a real pinhole-camera renderer with:
  - Per-pixel Z-buffer (front-most triangle wins at every pixel)
  - Back-face culling (CCW-outward winding convention)
  - Flat shading with a single directional light + ambient term
  - Frustum clipping (near plane, screen edges)
  - Configurable per-mesh tint (e.g. red for stuck-light brushes,
    magenta for tools/* materials)

The output is a numpy color array that the caller can either save
directly to PNG or paste into a multi-view composite.
"""
from __future__ import annotations

import dataclasses
from typing import Iterable

import numpy as np
import trimesh

_EXTRACT_UNBOUND = object()




# ---------------------------------------------------------------------------
# Camera
# ---------------------------------------------------------------------------

@dataclasses.dataclass
class Camera:
    """Pinhole camera in 3D world space.

    Source's coordinate system is right-handed:
      +X = East, +Y = North, +Z = up.

    Standard look-at convention: camera looks down -Z in camera space,
    +X is right, +Y is up. We build the view matrix accordingly.
    """
    pos: np.ndarray
    look_at: np.ndarray
    up: np.ndarray = dataclasses.field(
        default_factory=lambda: np.array([0.0, 0.0, 1.0]))
    fov_deg: float = 60.0       # vertical FOV
    near: float = 1.0           # near clip plane (Source maps are big)
    far: float = 1_000_000.0    # 1km — covers even huge Source maps

    def view_matrix(self) -> np.ndarray:
        """World → camera space (camera at origin, looking down -Z)."""
        forward = self.look_at - self.pos
        nl = float(np.linalg.norm(forward))
        if nl < 1e-9:
            forward = np.array([0.0, 0.0, -1.0])
        else:
            forward = forward / nl
        # right = forward × up
        right = np.cross(forward, self.up)
        rl = float(np.linalg.norm(right))
        if rl < 1e-9:
            # Camera looking straight up/down — pick an arbitrary 'right'
            right = np.array([1.0, 0.0, 0.0])
        else:
            right = right / rl
        # recompute up = right × forward
        up = np.cross(right, forward)

        # Camera-space basis: right=+X, up=+Y, forward=-Z
        # The view matrix transforms world point P to camera space as:
        #   [right·P - right·pos, up·P - up·pos, -forward·P + forward·pos, 1]
        R = np.array([
            [right[0], right[1], right[2], -np.dot(right, self.pos)],
            [up[0],    up[1],    up[2],    -np.dot(up, self.pos)],
            [-forward[0], -forward[1], -forward[2], np.dot(forward, self.pos)],
            [0.0, 0.0, 0.0, 1.0],
        ], dtype=np.float64)
        return R

    def projection_matrix(self, aspect: float) -> np.ndarray:
        """Camera space → clip space (perspective projection).

        Standard OpenGL convention:
          - Camera looks down -Z in camera space.
          - Visible vertices have z_camera < 0 (and z_camera ∈ [-far, -near]).
          - After projection: w_clip = -z_camera > 0 for visible vertices.
          - z_ndc = clip_z / clip_w maps:
              z_camera = -near → z_ndc = -1 (near plane)
              z_camera = -far  → z_ndc = +1 (far plane)
        """
        f = 1.0 / np.tan(np.radians(self.fov_deg) / 2.0)
        return np.array([
            [f / aspect, 0.0, 0.0, 0.0],
            [0.0, f, 0.0, 0.0],
            # P[2][2] is NEGATIVE so z_ndc maps -near → -1 and -far → +1.
            [0.0, 0.0, -(self.far + self.near) / (self.far - self.near),
                       -2.0 * self.far * self.near / (self.far - self.near)],
            # w_clip = -z_camera. Visible vertices (z_camera < 0) → w > 0.
            [0.0, 0.0, -1.0, 0.0],
        ], dtype=np.float64)

    def view_proj(self, aspect: float) -> np.ndarray:
        """Combined view × projection matrix."""
        return self.projection_matrix(aspect) @ self.view_matrix()


# ---------------------------------------------------------------------------
# Standard view presets
# ---------------------------------------------------------------------------

def camera_for_view(view: str, center: np.ndarray, extent: float,
                    vmf_camera: Camera | None = None) -> Camera:
    """Construct a Camera for one of the named view presets.

    Args:
        view: one of "perspective", "top", "north", "east", "iso",
              "camera" (uses vmf_camera).
        center: scene AABB center.
        extent: scene half-extent (used to place the camera outside the scene).
        vmf_camera: parsed VMF editor camera (required for "camera" view).
    """
    # Distance the camera should be from the scene center.
    # We want the scene to roughly fill the frame; pick distance based on
    # FOV. For fov=60deg with aspect=2:1, half-width at distance d = d*tan(30).
    # So d = extent / tan(30) = extent * sqrt(3).
    dist = extent * 2.4

    if view == "camera":
        if vmf_camera is not None:
            return vmf_camera
        view = "perspective"  # fallback

    if view == "top":
        # Top-down (orthographic feel — just put camera very high)
        return Camera(
            pos=center + np.array([0.0, 0.0, dist * 1.5]),
            look_at=center,
            up=np.array([0.0, 1.0, 0.0]),   # +Y as "up" when looking down
            fov_deg=45.0,
        )
    if view == "north":
        # Looking from +Y (north) toward scene
        return Camera(
            pos=center + np.array([0.0, dist, extent * 0.3]),
            look_at=center,
            fov_deg=50.0,
        )
    if view == "east":
        # Looking from +X (east)
        return Camera(
            pos=center + np.array([dist, 0.0, extent * 0.3]),
            look_at=center,
            fov_deg=50.0,
        )
    if view == "iso":
        # Standard isometric — high angle from one corner
        return Camera(
            pos=center + np.array([-0.7, -0.7, 0.7]) * dist,
            look_at=center,
            fov_deg=50.0,
        )
    # Default: perspective (3/4 view from south-west, slightly above)
    return Camera(
        pos=center + np.array([-0.7, -0.7, 0.45]) * dist,
        look_at=center + np.array([0.0, 0.0, -0.1]) * extent,
        fov_deg=55.0,
    )


# ---------------------------------------------------------------------------
# The renderer
# ---------------------------------------------------------------------------

def _render_scene_part1(
    camera,
    aspect,
    meshes,
    mesh_tints,
    height,
    width,
    bg_color,
    light_dir,
):
    tint = _EXTRACT_UNBOUND
    view_proj = camera.view_proj(aspect)

    # Collect all triangles + per-triangle colors into flat arrays.
    all_tris = []
    all_tints = []
    for mi, mesh in enumerate(meshes):
        if len(mesh.faces) == 0:
            continue
        tris = mesh.triangles  # (F, 3, 3) — assumes outward-facing winding
        all_tris.append(tris)
        tint = (mesh_tints[mi] if mesh_tints and mi < len(mesh_tints)
                else (0.74, 0.68, 0.62))
        all_tints.append(np.tile(np.array(tint), (len(tris), 1)))

    if not all_tris:
        # No triangles to render — return background.
        buf = np.zeros((height, width, 3), dtype=np.uint8)
        buf[:] = bg_color
        return (1, buf)

    all_tris_arr = np.concatenate(all_tris, axis=0)   # (N, 3, 3)
    all_tints_arr = np.concatenate(all_tints, axis=0)  # (N, 3)
    N = len(all_tris_arr)

    # Compute face normals (outward-facing) for back-face culling + shading.
    v0 = all_tris_arr[:, 0, :]
    v1 = all_tris_arr[:, 1, :]
    v2 = all_tris_arr[:, 2, :]
    edge1 = v1 - v0
    edge2 = v2 - v0
    normals = np.cross(edge1, edge2)
    nl = np.linalg.norm(normals, axis=1, keepdims=True)
    # Avoid divide-by-zero for degenerate triangles.
    safe_nl = np.where(nl < 1e-9, 1.0, nl)
    normals = normals / safe_nl

    # Transform vertices to clip space.
    ones = np.ones((N, 3, 1))
    verts_h = np.concatenate([all_tris_arr, ones], axis=2)  # (N, 3, 4)
    # Apply view_proj: (4, 4) @ (4,) → (4,). Batch: (N, 3, 4) @ (4, 4)
    clips = verts_h @ view_proj.T  # (N, 3, 4)

    # Perspective divide. w = clip[..., 3]
    w = clips[..., 3]  # (N, 3)
    # Skip triangles where any vertex has w <= 0 (behind camera).
    w_safe = np.where(np.abs(w) < 1e-9, 1e-9, w)
    ndc = clips[..., :3] / w_safe[..., None]   # (N, 3, 3) in [-1, 1]^3

    # Screen-space coords.
    # NDC x in [-1, 1] → pixel [0, width]
    # NDC y in [-1, 1] → pixel [height, 0] (Y flipped for image coords)
    # NDC z in [-1, 1] → depth, smaller = closer
    sx = (ndc[..., 0] * 0.5 + 0.5) * width
    sy = (1.0 - (ndc[..., 1] * 0.5 + 0.5)) * height
    sz = ndc[..., 2]   # depth: -1 = near, +1 = far

    # Cull triangles whose any vertex is behind the camera (w <= 0).
    # For simplicity, cull the whole triangle if any vertex fails.
    w_per_tri = w  # (N, 3)
    tri_visible = np.all(w_per_tri > 0, axis=1)
    # Also cull triangles entirely outside NDC x/y bounds.
    in_x = np.all((ndc[..., 0] >= -1.1) & (ndc[..., 0] <= 1.1), axis=1)
    in_y = np.all((ndc[..., 1] >= -1.1) & (ndc[..., 1] <= 1.1), axis=1)
    tri_visible &= (in_x & in_y)

    # Initialize buffers.
    color_buffer = np.zeros((height, width, 3), dtype=np.uint8)
    color_buffer[:] = bg_color
    z_buffer = np.full((height, width), np.inf, dtype=np.float64)

    # Light direction normalized.
    ld = np.asarray(light_dir, dtype=np.float64)
    return (0, None, tint, all_tints_arr, N, normals, sx, sy, sz, tri_visible, color_buffer, z_buffer, ld)


def _render_scene_part2(
    tri_visible,
    i,
    sx,
    sy,
    sz,
    width,
    height,
    z_buffer,
    normals,
    ld,
    ambient,
    diffuse,
    all_tints_arr,
    color_buffer,
):
    z_interp = _EXTRACT_UNBOUND
    sub_z = _EXTRACT_UNBOUND
    write_mask = _EXTRACT_UNBOUND
    if not tri_visible[i]:
        return (3, None, z_interp, sub_z, write_mask)

    # Triangle vertices in screen space.
    x0, y0, z0 = sx[i, 0], sy[i, 0], sz[i, 0]
    x1, y1, z1 = sx[i, 1], sy[i, 1], sz[i, 1]
    x2, y2, z2 = sx[i, 2], sy[i, 2], sz[i, 2]

    # Back-face cull: compute screen-space signed area.
    # Trimesh winding: CCW when viewed from outside (where normal points).
    # After our Y-flip (sy = 1 - ndc_y), CCW becomes CW in pixel space.
    # So front-facing (normal toward camera) triangles have NEGATIVE
    # signed area in screen space.
    area2 = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
    if area2 >= 0:
        return (3, None, z_interp, sub_z, write_mask)  # back-facing (after Y flip) → cull

    # Bounding box.
    min_x = max(int(np.floor(min(x0, x1, x2))), 0)
    max_x = min(int(np.ceil(max(x0, x1, x2))), width - 1)
    min_y = max(int(np.floor(min(y0, y1, y2))), 0)
    max_y = min(int(np.ceil(max(y0, y1, y2))), height - 1)
    if max_x < min_x or max_y < min_y:
        return (3, None, z_interp, sub_z, write_mask)

    # Per-pixel barycentric coords (vectorized over the bbox).
    px, py = np.meshgrid(
        np.arange(min_x, max_x + 1),
        np.arange(min_y, max_y + 1),
    )  # (H_box, W_box)

    # Edge functions for barycentric.
    # Using the convention where v0 → v1 → v2 is the triangle winding.
    denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
    if abs(denom) < 1e-9:
        return (3, None, z_interp, sub_z, write_mask)

    a = ((y1 - y2) * (px - x2) + (x2 - x1) * (py - y2)) / denom
    b = ((y2 - y0) * (px - x2) + (x0 - x2) * (py - y2)) / denom
    c = 1.0 - a - b

    inside = (a >= 0) & (b >= 0) & (c >= 0)
    if not inside.any():
        return (3, None, z_interp, sub_z, write_mask)

    # Interpolated depth (linear in NDC z — not strictly correct for
    # perspective, but close enough for z-test ordering).
    z_interp = a * z0 + b * z1 + c * z2

    # Z-test: only write pixels closer than the current z-buffer.
    sub_z = z_buffer[min_y:max_y + 1, min_x:max_x + 1]
    write_mask = inside & (z_interp < sub_z)
    if not write_mask.any():
        return (3, None, z_interp, sub_z, write_mask)

    # Flat shading: dot(face_normal, -light_dir).
    # light_dir points FROM sun TO scene, so -light_dir points FROM scene TO sun.
    # Faces with normals pointing toward the sun get full intensity.
    normal = normals[i]
    intensity = float(np.dot(normal, -ld))
    intensity = max(0.0, intensity)
    shade = ambient + diffuse * intensity

    tint = all_tints_arr[i] * shade
    tint = np.clip(tint, 0.0, 1.0)
    tint_u8 = (tint * 255).astype(np.uint8)

    # Write color AND update z-buffer for the masked pixels.
    # Both `sub_color` and `sub_z` are numpy views into the underlying
    # buffers, so writing through them updates the buffers in place.
    sub_color = color_buffer[min_y:max_y + 1, min_x:max_x + 1]
    sub_color[write_mask] = tint_u8
    return (0, None, z_interp, sub_z, write_mask)


def render_scene(
    meshes: list[trimesh.Trimesh],
    camera: Camera,
    light_dir: np.ndarray,
    *,
    width: int = 1024,
    height: int = 512,
    bg_color: tuple[int, int, int] = (248, 248, 248),
    mesh_tints: list[tuple[float, float, float]] | None = None,
    ambient: float = 0.35,
    diffuse: float = 0.65,
) -> np.ndarray:
    """Render the meshes from the given camera to a numpy color buffer.

    Args:
        meshes: list of trimesh.Trimesh. Each mesh's face normals must
                point outward (use trimesh.repair.fix_normals).
        camera: pinhole camera (pos + look_at + up).
        light_dir: (3,) unit vector pointing FROM the sun TOWARD the scene.
                   (i.e. the direction photons travel)
        width, height: output image dimensions.
        bg_color: RGB tuple for empty pixels.
        mesh_tints: optional per-mesh (R, G, B) tint in [0, 1]. If None,
                    a neutral tan is used for all meshes.
        ambient: ambient lighting contribution (0..1).
        diffuse: directional lighting contribution (0..1).

    Returns:
        (height, width, 3) uint8 color buffer.
    """
    aspect = width / height
    _extract_result = _render_scene_part1(camera, aspect, meshes, mesh_tints, height, width, bg_color, light_dir)
    if _extract_result[0] == 1:
        return _extract_result[1]
    all_tints_arr = _extract_result[3]
    N = _extract_result[4]
    normals = _extract_result[5]
    sx = _extract_result[6]
    sy = _extract_result[7]
    sz = _extract_result[8]
    tri_visible = _extract_result[9]
    color_buffer = _extract_result[10]
    z_buffer = _extract_result[11]
    ld = _extract_result[12]
    ld = ld / max(float(np.linalg.norm(ld)), 1e-9)

    # Iterate over triangles (vectorized over pixels within each triangle).
    for i in range(N):
        _extract_result2 = _render_scene_part2(tri_visible, i, sx, sy, sz, width, height, z_buffer, normals, ld, ambient, diffuse, all_tints_arr, color_buffer)
        z_interp = _extract_result2[2]
        sub_z = _extract_result2[3]
        write_mask = _extract_result2[4]
        if _extract_result2[0] == 3:
            continue
        sub_z[write_mask] = z_interp[write_mask]

    return color_buffer


# ---------------------------------------------------------------------------
# Composite: multiple views side-by-side
# ---------------------------------------------------------------------------

def render_multi_view(
    meshes: list[trimesh.Trimesh],
    cameras: list[Camera],
    light_dir: np.ndarray,
    *,
    width: int = 1024,
    height: int = 512,
    bg_color: tuple[int, int, int] = (248, 248, 248),
    mesh_tints: list[tuple[float, float, float]] | None = None,
    ambient: float = 0.35,
    diffuse: float = 0.65,
) -> np.ndarray:
    """Render the meshes from multiple cameras, concatenate horizontally.

    Each camera gets a (width, height) panel. The output is
    (height, width * len(cameras), 3).
    """
    panels = []
    for cam in cameras:
        buf = render_scene(
            meshes, cam, light_dir,
            width=width, height=height,
            bg_color=bg_color, mesh_tints=mesh_tints,
            ambient=ambient, diffuse=diffuse,
        )
        panels.append(buf)
    return np.concatenate(panels, axis=1)
