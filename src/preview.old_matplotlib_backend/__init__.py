"""MapDSL preview renderer — converts VMF files to flat-shaded PNG previews.

Pipeline:
    VMF text  ->  vmf_mesh.parse_vmf()    ->  list[Solid]
    Solid     ->  vmf_mesh.solid_to_mesh()  ->  trimesh.Trimesh
    [Trimesh] ->  render.render_preview()   ->  PNG file

The preview is intended for vision-LLM consumption: it should be good enough
to spot misaligned brushes, missing walls, or a light_environment pointing
the wrong way. It is NOT a photorealistic render.

See research/phase5_rendering_research.md for the full design rationale.
"""
from .vmf_mesh import parse_vmf, solid_to_mesh, Solid, Side
from .render import render_preview, render_vmf_to_png
from .lights import (
    LightInfo,
    parse_lights,
    find_lights_inside_brushes,
    draw_sun_marker,
)

__all__ = [
    "parse_vmf", "solid_to_mesh", "Solid", "Side",
    "render_preview", "render_vmf_to_png",
    "LightInfo", "parse_lights", "find_lights_inside_brushes",
    "draw_sun_marker",
]
