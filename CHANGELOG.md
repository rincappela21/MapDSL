# Changelog

All notable changes to MapDSL. The format follows [Keep a Changelog](https://keepachangelog.com/).

## [Unreleased]

### Added
- `pyproject.toml` with `mapdsl` and `vmf-to-mapdsl` console scripts.
- pytest scaffolding (`tests/unit/`, `tests/conftest.py`) with unit tests for the
  lexer, parser, brush helpers and emitter, plus a wrapper around the legacy
  regression script; coverage configuration.
- `ruff` configuration (correctness rules first) and a CI lint job.
- `requirements-dev.txt`.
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
- Malformed brush-helper arguments (wrong arity, impossible shape) are compile
  errors instead of Python tracebacks.

### Removed
- Dead `mapdsl.py.bak.*`, the old matplotlib preview backend and generated fixtures in `src/`.

## [0.1.0] - unreleased

First public snapshot of the compiler, reverse converter and preview renderer.
