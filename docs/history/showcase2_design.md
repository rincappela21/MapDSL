# Showcase Map v2 — "The Skybridge Relay"

**Theme**: Vertical exploration. A multi-tier industrial relay station built on a rocky outcrop. Three connected platforms at different heights, plus a central tower with a teleporter "express route" from base to top.

**Source engine inspiration**: HL2's vertical spaces (Nova Prospekt watchtowers, Citadel core). TF2 koth maps for sight lines + cover props.

---

## Goal

Build a polished, **PLAYABLE** MapDSL map that:
- Tests the new reachability features: `func_ladder`, `trigger_teleport`, crouch-jump gaps.
- Demonstrates **≥10 MapDSL features**.
- Achieves **0 reachability warnings** (the pass/fail criterion).
- Surprises the user with non-trivial 3D vertical gameplay flow.

---

## Player flow (the playability spine)

```
[SPAWN]  rocky base, Z=0  ───────────────────┐
                                              │
                                              │ walk NE
                                              ▼
         stairs (Z=0 → Z=128)  ──►  MID platform (east), Z=128
                                              │
                                              │ ladder up
                                              ▼
                                      HIGH platform (west), Z=256
                                              │
                                              │ stairs up the tower
                                              ▼
                                      TOWER TOP (center), Z=384
                                              ▲
                                              │ teleporter
                                              │
[TELEPORT PAD at base, Z=0]  ────────────────┘
```

So the player has TWO routes to the top:
1. **Scenic route**: walk → stairs → ladder → stairs.
2. **Express route**: walk to teleporter pad at base → trigger_teleport → tower top.

Both routes end at the same `reach_point "tower_top"`.

---

## Layout (top-down)

Map bounds: X = -1024..1024, Y = -1024..1024, Z = 0..512.

- **South-west quadrant (Z=0)** — rocky ground floor with displacement terrain. Spawn point here.
- **South-east quadrant** — stairs rising from Z=0 to Z=128, leading to MID platform.
- **East half (Z=128)** — MID platform (metal grating).
- **West half (Z=256)** — HIGH platform (concrete).
- **Center (X=-128..128, Y=-128..128)** — central TOWER: cylinder base (Z=0..256), hollow room at Z=256..384 with window openings (CSG subtract), open roof with railing.
- **Ladder** — on the south face of the tower, from MID (Z=128) up to HIGH (Z=256).
- **Tower stairs** — spiral-ish (actually a tight switchback of two straight flights) inside tower, from HIGH (Z=256) up to TOWER TOP (Z=384).
- **Teleporter pad** — at base near spawn (X=-640, Y=640, Z=0). Player walks in → trigger_teleport sends them to tower top (info_target at X=0, Y=0, Z=392).
- **Bridges** — two skybridges connecting MID to tower entrance and HIGH to tower entrance (so the player has options).
- **Cover props** — scattered rocks on terrain (scatter system) + a few crates on platforms (placed props).

---

## Features showcased (target ≥10)

| # | Feature | Where |
|---|---------|-------|
| 1 | box() helper | floors, walls, platforms (everywhere) |
| 2 | cylinder() helper | central tower |
| 3 | stairs() | base-to-mid flight, tower switchback flights |
| 4 | hollow() | tower top room |
| 5 | wedge() | ramps on the terrain, rubble |
| 6 | arch() | bridge support / decorative arches at tower base |
| 7 | CSG subtract | doorway through tower wall, window openings |
| 8 | displacement terrain | rocky base |
| 9 | scatter system | rocks + foliage on terrain |
| 10 | entity shortcuts | light, light_spot, prop, cubemap, trigger_multiple, ladder, trigger_teleport |
| 11 | func_ladder (NEW!) | tower south face |
| 12 | trigger_teleport (NEW!) | teleporter pad → tower top |
| 13 | reach_point (NEW!) | 6+ reach_points across all levels |
| 14 | face refs + place-on | wall sconces mounted on tower inner walls |
| 15 | visgroups | Architecture, Terrain, Props, Lighting, Details |
| 16 | prefab + instance | pillar prefab ×4 on MID platform |
| 17 | variables + arithmetic | `let wall_h = 320`, etc. |
| 18 | auto-skybox | wraps all geometry |
| 19 | texture alignment | `align = fit` on outer walls |
| 20 | custom cameras | top, perspective, interior |

---

## Reach points (playability check)

```
reach_point "base_spawn"            at (-640 -640 16)     // spawn area
reach_point "base_teleport_pad"     at (-640  640 16)    // teleport pad
reach_point "mid_platform_center"   at ( 640 -256 144)   // mid platform Z=128
reach_point "high_platform_center"  at (-640  256 272)   // high platform Z=256
reach_point "tower_ladder_top"      at (   0 -160 272)   // ladder top
reach_point "tower_interior"        at (   0    0 272)    // tower top interior
reach_point "tower_top_roof"        at (   0    0 400)   // tower roof (highest)
```

All 7 must be reachable from the spawn.

---

## Lighting

- **light_environment** — warm sun #FFE0C0 brightness 700, ambient #6C7A88 brightness 250, pitch -35°, angles (0 200 0). Outdoor feel.
- **light_spot** — interior tower top (warm orange #FFAA66, cone 60°). Mounted under the roof.
- **light** — small fill lights on mid + high platforms (cool #C0D0FF brightness 60).
- **light_spot** — two dramatic spots beaming down from the tower windows (cool moonlight #8090FF).
- **prop_static lamp models** — at the teleporter pad (visual cue).

---

## Materials palette

- Tower walls: `stone/stonewall051a`
- Tower cap/roof: `stone/stonewall051a`
- Mid platform: `metal/metalgrate001a`
- High platform: `concrete/concretefloor023a`
- Stairs: `wood/woodstair002b` (warm)
- Outer walls/edge: `brick/brickwall053a`
- Terrain base: `nature/dirtfloor001a`
- Skybox: `sky_day01_01`

---

## Implementation order (10 steps)

1. **Shell + spawn + skybox** — outer bounds, base floor, light_environment, player_spawn, 1 reach_point, 3 cameras.
2. **Terrain** — displacement on base floor (rocky undulation).
3. **Tower** — cylinder base + hollow top + cap.
4. **Mid platform + stairs** — east platform + stairs from base.
5. **High platform + ladder** — west platform + func_ladder on tower south face.
6. **Tower interior stairs** — switchback flight from HIGH to TOWER TOP.
7. **Teleporter** — trigger_teleport at base + info_target at tower top.
8. **CSG details** — doorway through tower wall (HIGH entry), window openings.
9. **Scatter + props + prefab pillars** — rocks on terrain, crates on platforms, lamps at teleporter.
10. **Lighting pass + cubemap + visgroups + reach_points** — final polish + validation.

Each step ends with: compile → preview → VLM verify → **sync to user machine**.

---

## Pass / Fail criteria

- **0 reachability warnings** (every reach_point reachable from spawn).
- **0 dangling output warnings** (trigger output targets a real entity).
- **0 spawn-facing-wall warnings**.
- VLM confirms architectural features visible in 3+ views.
- No floating brushes, missing geometry, or inverted terrain.
