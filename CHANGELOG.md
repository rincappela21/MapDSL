# Changelog

All notable changes to MapDSL. The format follows [Keep a Changelog](https://keepachangelog.com/).

## [Unreleased]

### Added
- `pyproject.toml` with `mapdsl` and `vmf-to-mapdsl` console scripts.
- README, LICENSE (MPL-2.0), CONTRIBUTING, a consolidated `docs/` tree and a cleanup plan.
- Regression check for destructive grid snapping.
- `arch(..., origin=...)`; `func`/`grid` attributes on multi-brush helpers.

### Changed
- Emit-time grid snapping no longer quantizes finished geometry: it only removes
  sub-thousandth float noise, so thin brushes can no longer collapse.
- Static lights in the examples are unnamed (a `targetname` costs a VRAD lightmap style).
- Coplanar sides are merged before a solid is emitted; surviving duplicate planes are an error.

### Fixed
- Duplicate planes and degenerate faces caused by grid snapping.
- Named static lights that nothing targets are reported.
- Displacement `lightmapscale` survives the VMF round-trip.
- `union()` no longer consumes its own result.
- Displacements survive winding correction.

### Removed
- Dead `mapdsl.py.bak.*`, the old matplotlib preview backend and generated fixtures in `src/`.

## [0.1.0] - unreleased

First public snapshot of the compiler, reverse converter and preview renderer.
