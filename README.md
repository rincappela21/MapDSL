# MapDSL

An LLM and Human friendly DSL for Source engine maps. Write a compact `.vmdsl` file, compile it to a
Valve Map Format (`.vmf`) file, and open it in Hammer or run it through VBSP/VVIS/VRAD.

MapDSL is a write-side authoring format: it compiles 1:1 onto the VMF KeyValues tree, so
anything Hammer can open can be produced. It also ships a reverse converter (`vmf-to-mapdsl`)
that turns an existing VMF into readable MapDSL, recognizing common brush shapes instead of
dumping six plane points per face.

## Why

VMF is verbose, full of globally unique integer IDs, hand-built `uaxis`/`vaxis` texture
vectors, and comma-encoded entity I/O. That is hostile to both humans and language models.
MapDSL replaces it with:

- **Brush primitives** -- `box`, `wedge`, `cylinder`, `prism`, `stairs`, `arch`, `revolve`, ...
- **Named references** -- `ref("wall")`, `wall.top`, `door1.Open()` instead of numeric IDs.
- **First-class entity I/O** -- `output OnPressed -> door1.Open() after 0.1s`.
- **QOL helpers** -- `hollow`, `subtract`, `intersect`, `union`, `mirror`, `array`, `shear`,
  texture alignment, scatter, displacements, prefabs/includes.
- **Defaults everywhere** -- no ID bookkeeping, no required fields, comments preserved.

## Install

Python 3.10+ is required.

```bash
# No install: just run the launcher (creates/uses .venv)
python run.py setup

# Or install as a package
pip install -e .
```

Dependencies: `numpy`, `scipy`, `Pillow`, `trimesh`.

## Quick start

```bash
# Compile a map
python run.py compile examples/simple_room.vmdsl -o room.vmf

# Render a preview PNG
python run.py preview room.vmf -o room.png

# Validate without writing anything
python run.py check examples/simple_room.vmdsl

# Convert an existing Hammer map back to MapDSL
python run.py vmf_to_mapdsl de_dust2.vmf -o dust2.vmdsl
```

A minimal map:

```
grid = 16
sky = sky_day01_01
skybox = auto

brush "floor" {
    box((-256 -256 0), (256 256 8))
    mat = "concrete/concretefloor023a"
}

player_spawn at (0 0 16) angles (0 90 0)
light at (0 0 256) color #FFFFFF brightness 800
light_environment "sun" at (0 0 512) angles (0 135 0) pitch -45
```

See [docs/MAPDSL_GUIDE.md](docs/MAPDSL_GUIDE.md) for the full language reference.

## Features

| Area | What is supported |
|---|---|
| Geometry | `box`, `cube`, `wedge`, `cylinder`, `prism`, `frustum`, `polyhedron`, `extrude`, `chamfer`, `shear`, `clip` |
| Multi-brush | `stairs`, `hollow`, `arch`, `revolve`, `array`, `mirror`, `translate`, `rotate`, `scale` |
| CSG | `subtract`, `intersect`, `union`, `hull` |
| Entities | Full VMF entities, keyvalues, outputs, brush entities, `func_detail`, spawnflags, FGD-driven validation |
| Surfaces | Per-face materials, `align = world/face/fit/L/R/T/B/C`, `rotate_texture`, texture scale/lock, face references, place-on |
| Extras | Displacements with real vertex grids, scatter, prefabs/includes, presets, visgroups, groups/hidden, camera, cordon |
| Validation | Auto-skybox, spawn-inside-brush checks, reachability, VBSP-style leak check (`check --leak`), vis/detail analysis (`check --vis`), duplicate-plane and degenerate-face checks, asset DB |
| Tooling | Preview renderer, reverse converter (VMF -> MapDSL), seeded round-trip fuzzer, round-trip oracle |

More screenshots: [courtyard](docs/images/courtyard.png),
[brush helpers](docs/images/brush_helpers_cutaway.png),
[a larger map](docs/images/crownspire.png).

## Status

MapDSL is **alpha** software. The compiler is usable; the reverse converter falls back to
exact raw brush data when recognition is not confident, so a conversion is always valid
geometry even when it is not pretty MapDSL.

- Round-trip harness: **91/91 fixtures** compile -> reverse -> recompile with matching geometry.
- Seeded fuzzer: **200/200** iterations clean in CI (1000+ locally).
- Regression checks: **162** in `tests/verify_fixes.py`.
- Reverse conversion on real maps: **94.8%** helper coverage on decompiled
  Counter-Strike Source maps and **96.9%** on TF2 maps (raw fallback is lossless).

Known gaps are tracked in [docs/LIMITATIONS.md](docs/LIMITATIONS.md).

## Repository layout

| Path | Contents |
|---|---|
| `mapdsl/` | Package: `frontend/` (lexer, parser, AST), `midend/` (geometry, CSG, displacements), `backend/` (VMF emitter, FGD), `reverse/` (VMF -> MapDSL + recognizers), `preview/` |
| `tests/` | Round-trip fixtures, fuzzer, coverage scripts, test drivers |
| `examples/` | Small maps covering the language features |
| `docs/` | Language guide, spec, limitations, roadmap, audits, cleanup plan |
| `research/` | Design notes and background research |
| `tools/` | Migration and maintenance scripts |

Architecture in one line: `lexer -> parser -> AST -> emitter` is the frontend/midend/backend
compiler; `vmf_to_mapdsl` runs the same pipeline backwards with shape recognizers and a
self-validating guard that falls back to `raw` when a recognized shape does not reproduce the
original solid exactly.

## Tests

```bash
python run.py test --quick   # compileall + pytest + examples
python run.py test          # adds the 91-fixture round-trip matrix and the fuzzer
python tests/run_tests.py --filter cylinder
```

The pytest layer holds the unit tests plus a wrapper around the legacy
regression script (`tests/verify_fixes.py`, 162 checks). Coverage is 38% and
climbing as the script is ported:

```bash
pip install -e ".[dev]"
python -m pytest -q
python -m pytest -q --cov
ruff check mapdsl tests
```

CI runs the suite on Linux, Windows and macOS across Python 3.10-3.13, plus a
lint job.

## Documentation

- [Language guide](docs/MAPDSL_GUIDE.md) -- syntax, helpers, CLI
- [Design specification](docs/design_document.md) -- the full language design
- [Limitations](docs/LIMITATIONS.md) -- what does not work yet
- [Known issues](docs/KNOWN_ISSUES.md) -- living index of open problems
- [Roadmap](docs/ROADMAP.md) -- remediation phases
- [Maintenance plan](docs/PLAN.md) -- cleanup phases and the post-1.0 list
- [Reverse converter design](docs/vmf_to_mapdsl_design.md)
- Historical audits: [docs/history/](docs/history/)

## Credits

See [CREDITS.md](CREDITS.md) for the models that worked on MapDSL.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Bug reports and small maps that fail to round-trip
are especially useful.

## License

MPL-2.0 -- see [LICENSE](LICENSE). You can build and ship maps, or combine MapDSL with
other code freely; modifications to MapDSL's own files must stay under the MPL.

Not affiliated with Valve. Source, Hammer and VMF are Valve's; you need your own Source SDK
and game content to compile maps.
