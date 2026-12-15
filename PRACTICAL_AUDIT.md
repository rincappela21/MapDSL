# Practical Compile Audit — Crownspire, 2026-11-25

What two real `vbsp/vvis/vrad` runs and the warnings they printed taught us
about MapDSL output. Every entry lists the symptom, the measured evidence,
the cause, and whether it is fixed here. Numbers are from the SDK 2013
Multiplayer `plusplus` tools, not estimates.

The headline: the authored Crownspire used to emit **4642 brush sides for
2428 unique planes**, named all nine static lights, and made every brush a
world brush. After these changes it emits **2428 sides, 0 duplicate planes,
0 light styles, 187 portalclusters and 664 portals**, and vvis finishes in
about one second instead of 47.

---

## P-01 — Helper faces were emitted as triangles, so VBSP saw duplicate planes

**Fixed.**

Symptom (CompilePalX / VBSP):

```
Brush 6, Side 1: duplicate plane
Brush 6, Side 3: duplicate plane
... hundreds of brushes ...
Brush 340, Side 1: duplicate plane
```

Measured before: `crownspire.vmdsl` emitted 4642 sides for 2428 unique
planes — 2214 redundant sides (47.7%), across 367 of 394 solids. The 366
revolve ring segments had 12 sides for 6 real faces (each quad and cap was
two triangles); the polyhedron crown plug had 18 sides for 10 planes.

Cause: a VMF brush side is a *plane*. `revolve()`, `polyhedron()`,
`extrude()` and the rotated `cylinder()` build flat faces from triangle
fans, and every second triangle was written as another side.

Fix: `brush_helpers.collapse_duplicate_planes()` keeps one side per plane,
carries a displacement onto the survivor, and reports attribute conflicts.
`emit_solid()` runs it before the brush centre is computed (the old centre
was biased by triangle counts too). A new `duplicate_plane` validation step
is an **error**, so a helper regression cannot write a VMF.

Measured after: 2428 sides, 0 duplicate planes, 0 VBSP duplicate warnings;
3930 brushsides vs 3980 before. Pinned by checks for a revolve ring (12→6),
a polyhedron cap, and a hand-built duplicate plane.

---

## P-02 — Naming a static light creates a light style; 869 faces overflowed

**Fixed.**

Symptom:

```
11 lights, 10 styled
Too many light styles on a face at (7.90198, 542.217, 72)
... 869 lines ...
```

Cause: every `light`/`light_spot` in the map had a `targetname`. Source
treats a named light as switchable and gives it its own lightmap style; a
face holds at most four styles (MAXLIGHTMAPS). Nothing in the map switched
those lights.

Fix: the map now uses the already-supported unnamed form
(`light at (...)`, `light_spot at (...)`). The compiler warns when a named
`light`/`light_spot` is not the target of any entity output
(`named_static_light`), with the fix in the message.

Measured after: `11 lights, 0 styled`, **0** `Too many light styles` lines.

---

## P-03 — No `func_detail`: every brush carved visleaves

**Fixed; measured both variants.**

Before: 654 portalclusters, 2564 numportals, 47 s vvis, average 506 visible
clusters. All 388 brushes were world brushes.

Cause: terraces, spires, glass, the halo and the catwalk were structural to
VBSP; each one split the open arena into more leaves and portals. There was
also no way to tag a multi-brush helper (`revolve`, `stairs`, `arch`) as
detail — see P-06.

Fix: Crownspire now marks 339 of 394 brushes `func = detail` (terraces,
spires, halo, glass, roof, plug, columns, catwalk); only the stage, basin,
drum, ramp, platform, skybridge and skybox stay structural.

Measured variants (same 2428 sides):

| Variant | world / detail | clusters | portals | vvis | avg visible |
|---|---:|---:|---:|---:|---:|
| terraces structural | 311 / 83 | 274 | 854 | 1 s | 203 |
| terraces detail (shipped) | 55 / 339 | **187** | **664** | **1 s** | **134** |
| original compile | 394 / 0 | 654 | 2564 | 47 s | 506 |

The shipped variant also cuts total visible clusters from 55,649 to 25,107;
the extra second is noise at this scale.

---

## P-04 — The VMF/log on disk were not reproducible from the source

**Fixed as a process rule; compiler now reports what it emitted.**

The `crownspire.vmf` in the tree had 394 solids / 2436 sides and six-sided
ring brushes. Current `crownspire.vmdsl` produces 394 solids / 2428 sides
and 12→6 ring faces. Those cannot both be the same build, and the old log
(only brush 340) therefore did not describe the authored map.

Rule: **always regenerate the VMF from `.vmdsl` before compiling.** The
`compile` line now ends with `N brushes (W world, D detail), S brush sides,
M duplicate planes merged`, so a stale or regressed build is visible.

---

## P-05 — A 3216 HU displacement face aborts VBSP

**Fixed.**

Symptom (new, found while rebuilding the authored map):

```
Bad surface extents - surface is too big to have a lightmap
    material nature/blendrockgrass004a ... (dimension: 0, 202>129)
```

VBSP exits before writing a BSP. `3216 / 16 = 201` texels, over Source's
129-texel lightmap limit.

Fix: `displacement` blocks accept `lightmapscale = N`; the emitter applies
it to the displacement face before writing. Crownspire uses `32` (101
texels). The reverse converter now carries the value back, so a round-trip
does not silently drop to 16 and re-break the map.

---

## P-06 — Multi-brush helpers could not become `func_detail`

**Fixed.**

`func = detail` only existed inside a `brush { ... }` block. `revolve`,
`stairs`, `arch`, `array` and the CSG helpers return brushes at top level,
so the largest vis optimisation in Source was unreachable for exactly the
geometry that needs it most.

Fix: a trailing attribute block on any multi-brush statement:

```
revolve([(288 0 -64) (352 0 -64) (352 0 16) (288 0 16)], "z", 32)
    { func = detail }

stairs(128, 128, 8, "n") as steps { func = detail }
```

`func` and `grid` are applied to every returned brush; unknown attributes
are reported. Pinned by a check that `revolve(...) { func = detail }` emits
one `func_detail` entity with all eight solids.

---

## P-07 — Asset validation cannot know game-context detail sprites

**Open (documented caveat).**

`check --assets` accepts `nature/blendrockgrass004a`, but the HL2MP compile
prints:

```
Material NATURE/BLENDROCKGRASS004A uses unknown detail object type
coastline_redgrass01!
```

The material exists; its `detail.vbsp` sprite type does not in this game.
The asset DB has no per-game detail-sprite table, so this is not detectable
today. It is a game/asset context issue, not a broken path.

---

## P-08 — Twelve round-trip faces keep a different UV axis

**Open.**

`vmf → vmdsl → vmf` matches solids (394), AABBs, volume
(2,504,797,815.7 HU³), 17 entities, keyvalues and the displacement. Twelve
faces come back with `uaxis` swapped from `1 0 0` to `0 1 0` (metalgrate
and stonewall). Geometry is identical; only the texture projection axis
differs. This is the same family as the old 24-grate-face diff, reduced —
worth a dedicated fix, not a blocker.

---

## P-09 — Preview draws `tools/toolsskybox` as opaque plates

**Open, workaround documented.**

The preview renderer has no skybox special case, so an auto-skybox encloses
the map in opaque plates. Render from a copy with the `skybox = auto` line
commented out (this is how `previews/crownspire_*.png` are produced). Fixing
the renderer to skip that material is a separate, small change.

---

## P-10 — `--cutaway` hides real brushes

**Open; not used for verification.**

On Crownspire `--cutaway` hid 57 real brushes, not just ceilings, so its
images were misleading and were deleted. Do not treat cutaway renders as
geometry evidence until the heuristic is fixed.

---

## P-11 — Reachability grid coarsens on large maps

**Open; one real map bug found by it.**

For 4144×4144×2048 bounds the voxel grid grows from 32 to 41.8 HU and warns
that thin brushes/gaps can be missed. It also exposed a genuinely floating
`ramp_top` reach point at (-762 -100 352) — no ramp step exists there. The
point was moved onto the last ramp sector. Treat the coarse-grid warning as
a limit on negative results, not as proof of unreachability.

---

## P-12 — Second map: The Lowwater Cistern (regression pass)

**Clean, with one known round-trip limitation.**

A second, independently authored map exercised the fixes on new geometry:
revolve rings, `arch(origin=)` coping/cornice rings, cylinders, prism ramp
wedges, frustum and polyhedron pump parts, multi-brush `func = detail`, and
unnamed lights. 221 brushes (104 world / 117 detail), 1426 brush sides.

| Check | Crownspire | Lowwater Cistern |
|---|---|---|
| VBSP duplicate-plane warnings | 0 | 0 |
| VBSP brushsides | 3930 | 2325 |
| VVIS clusters / portals | 187 / 664 | 92 / 248 |
| VVIS time | 1 s | 0 s |
| VRAD lights / styled | 11 / 0 | 7 / 0 |
| `Too many light styles` | 0 | 0 |
| Overlap probe | 0 pairs | 0 pairs |
| Reach points | all reachable | all 5 reachable |
| Round-trip UV-axis face diffs | 12 | 7 |

`cylinder()` emits its two end caps with the same winding as the project's
boxes (inward normals, matching the Hammer reference). The software preview
meshes only a side's three defining points, so a large cylinder cap (the
cistern ceiling) shows the auto-skybox through it in a preview; VBSP clips the
cap against the side planes correctly. Do not “fix” the cap winding from a
preview image — `verify_fixes.py` pins the inward convention. The 7 round-trip
diffs are the same UV-axis-only class as Crownspire (`uaxis 1 0 0` vs
`0 1 0`); geometry, volume, entities, keyvalues and displacements match.

---

## Commands used

```
python tests/out/make_crownspire.py
python src/mapdsl.py compile crownspire.vmdsl -o crownspire.vmf
vbspplusplus -game <hl2mp> crownspire.vmf
vvisplusplus -game <hl2mp> crownspire
vradplusplus -game <hl2mp> crownspire
python src/verify_fixes.py
python tests/out/probe_overlaps.py crownspire.vmdsl 0.5
python src/vmf_to_mapdsl.py crownspire.vmf -o tests/out/crownspire_rt.vmdsl
python src/mapdsl.py compile tests/out/crownspire_rt.vmdsl -o tests/out/crownspire_rt.vmf
python src/vmf_roundtrip_check.py crownspire.vmf tests/out/crownspire_rt.vmf

python tests/out/make_cistern.py
python src/mapdsl.py compile lowwater_cistern.vmdsl -o lowwater_cistern.vmf
vbspplusplus -game <hl2mp> lowwater_cistern.vmf
vvisplusplus -game <hl2mp> lowwater_cistern
vradplusplus -game <hl2mp> lowwater_cistern
python tests/out/probe_overlaps.py lowwater_cistern.vmdsl 0.5
python src/vmf_to_mapdsl.py lowwater_cistern.vmf -o tests/out/lowwater_cistern_rt.vmdsl
python src/mapdsl.py compile tests/out/lowwater_cistern_rt.vmdsl -o tests/out/lowwater_cistern_rt.vmf
python src/vmf_roundtrip_check.py lowwater_cistern.vmf tests/out/lowwater_cistern_rt.vmf
```