"""MapDSL preview renderer — converts VMF files to flat-shaded PNG previews.

Pipeline:
    VMF text  ->  vmf_mesh.parse_vmf()    ->  list[Solid]
    Solid     ->  vmf_mesh.solid_to_mesh()  ->  trimesh.Trimesh
    [Trimesh] ->  render.render_preview()   ->  PNG file

Backend: pure-numpy software renderer with per-pixel Z-buffer
(`software_render.py`). Replaces the previous matplotlib Poly3DCollection
backend which produced see-through artifacts on hollow geometry.

The preview is intended for vision-LLM consumption: it should be good
enough to spot misaligned brushes, missing walls, or a light_environment
pointing the wrong way. It is NOT a photorealistic render.
"""
from .vmf_mesh import parse_vmf, parse_cameras, solid_to_mesh, Solid, Side, Camera
from .render import render_preview, render_vmf_to_png
from .lights import (
    LightInfo,
    parse_lights,
    find_lights_inside_brushes,
    sun_direction,
)
from .software_render import Camera as RenderCamera, render_scene, render_multi_view

__all__ = [
    "parse_vmf", "parse_cameras", "solid_to_mesh", "Solid", "Side", "Camera",
    "render_preview", "render_vmf_to_png",
    "LightInfo", "parse_lights", "find_lights_inside_brushes",
    "sun_direction",
    "RenderCamera", "render_scene", "render_multi_view",
]

