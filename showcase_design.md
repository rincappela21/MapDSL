# Showcase Map Design Doc — "The Old Pumping Station"

## Theme (1 paragraph)

A half-ruined industrial pumping facility: a sunken concrete courtyard with
broken, foliage-overgrown terrain leads north into a vaulted pumping hall.
The hall has four cylindrical pillars (prefab-instantiated) around a central
pump cylinder. A short corridor branches east to a small raised control
room. A staircase climbs from the courtyard to an elevated walkway that
overlooks the hall. Light_environment casts warm afternoon sun across the
courtyard; warm light_spots illuminate the hall interior from ceiling
fixtures. The whole thing should feel like a HL2:DM medium-sized level.

## Layout (top-down ASCII)

```
            +1024 Y (north)
   ┌─────────────────────────────────────────┐
   │ ╔═══════CONTROL══════════╗              │
   │ ║  ROOM (raised Z=64)    ║              │
   │ ╚════════door════════════╝              │
   │       PUMPING HALL  (ceiling Z=256)      │
   │   ╔══════════════════════════════╗      │
   │   ║  pilar    pillar             ║      │
   │   ║       ╔═══════╗              ║      │
   │   ║       ║ pump  ║   <-cylinder  ║      │
   │   ║       ╚═══════╝              ║      │
   │   ║  pillar    pillar            ║      │
   │   ╚════════door══════════════════╝      │
   │                                          │
   │   COURTYARD (displacement terrain)       │
   │     o shrub   [] rock   / stairs          │
   │     o shrub   /                         │
   │     [] rock    (low hill SW)             │
   └─────────────────────────────────────────┘
   -1024 X (west)               +1024 X (east)
```

Coordinate plan (units in HU):
- Whole map footprint: X ∈ [-1024, +1024], Y ∈ [-1024, +1024]
- Courtyard (outdoor):  X ∈ [-1024, 0],    Y ∈ [-1024, +1024]  (no ceiling)
- Pumping hall (indoor): X ∈ [0, +1024],    Y ∈ [-768, +768]   (ceiling Z=256)
- Control room alcove:  X ∈ [+640, +1024], Y ∈ [+768, +1024]   (floor Z=64, ceiling Z=256)
- Doorway between courtyard and hall at X=0, Y ∈ [-128, +128], Z ∈ [0, 128]
- Doorway between hall and control room at X ∈ [+608, +768], Y=+768, Z ∈ [64, 192]
- Stairs in courtyard at X ∈ [-384, -256], Y ∈ [-64, +192], going up Z=0 → Z=64

Heights:
- Floor: Z=0 everywhere (courtyard displacement sits at Z=0; hall floor at Z=8)
- Walkway height: Z=64 (above hall floor)
- Hall ceiling: Z=256
- Outer walls: Z=0 to Z=320 (above ceiling to seal)

## Features Showcased (target: 12+)

1. **Multiple brush helpers**: box (walls), wedge (ramp), cylinder (pump + pillars), stairs (walkway access), hollow (control room shell), polyhedron (a broken concrete chunk in courtyard)
2. **CSG operations**: subtract (doorway between courtyard and hall; window slots in hall walls)
3. **Displacement terrain**: courtyard floor, with `paint at` for a low hill + a dip
4. **Scatter system**: rocks (weight 60) + shrubs (weight 40) on courtyard terrain, with `exclude slope > 50` and `exclude volume` near doorway; using a `preset` for "wild_foliage"
5. **Face references**: `cubemap` sides list referencing hall walls/floor/ceiling; `place on pillar.top` for ceiling-mounted lamp
6. **Place-on with `align to normal`**: lampshade004 placed on hall wall face, aligned to normal
7. **Entity shortcuts**: light_environment, light_spot, light, prop, ladder, trigger_multiple, cubemap
8. **Visgroups**: Architecture, Terrain, Props, Lighting, Details
9. **Prefab/Instance**: `pillar` prefab (cylinder body + cap), instantiated 4x in hall corners
10. **Variables & arithmetic**: `let wall_h = 320`, `let half = $wall_h / 2` etc. used in box dimensions
11. **Auto-skybox**: `skybox = auto` in header
12. **Player spawn validation**: 2 spawns (courtyard + hall), checked for brush-intersection
13. **Texture alignment**: `align = fit` on key wall faces
14. **Custom camera positions**: 3 cameras — overview, hall interior, courtyard angle

## Brush helpers used and their purpose

| Helper | Where | Why |
|--------|-------|-----|
| `box` | outer walls, floor slabs, walkway | basic geometry |
| `wedge` | a broken concrete ramp chunk in courtyard | show wedge + show ruined feel |
| `cylinder` | central pump body (radius 64, height 200, axis z) | architectural centerpiece |
| `stairs` | walkway access stairs (256 wide, 64 tall, 8 steps, "north") | vertical traversal |
| `hollow` | control room shell (open inside) | showcases multi-brush helper |
| `polyhedron` | a broken concrete chunk near courtyard corner | show convex-hull helper |

## Lighting plan

- `light_environment "sun"` at (0 0 512), angles (0 200 0), pitch -35, color #FFD9A0 (warm), brightness 600, ambient_color #6F7D85 (cool blue-gray), ambient_brightness 200
- `light_spot "hall_spot_1"` etc. — 2 spots in hall ceiling, pointing down at 30°, warm color #FFCC88, brightness 150
- `light "control_glow"` in control room — cool white #C0E0FF brightness 80 (fluorescent feel)
- `light "courtyard_pool"` — soft fill near courtyard center for visibility
- Sun direction arrow in preview should point from SE into courtyard

## Scatter plan

- `preset "wild_foliage"`: density 0.18, cell 64, seed 1337, offset 4
  - `item "models/props_wasteland/rockgranite03c.mdl"` weight 50, scale 0.7 to 1.3, yaw 0 to 360
  - `item "models/props_foliage/shrub_01a.mdl"` weight 50, scale 0.5 to 1.1, yaw 0 to 360
- `scatter "courtyard_props" using "wild_foliage" on courtyard_terrain.top { }`
  - exclude slope > 50
  - exclude volume "pump_cylinder" (don't scatter inside pump)
  - align to normal tilt 8 (slight tilt for shrubs on bumpy terrain)
- Manual `prop "barrel1"` and `prop "barrel2"` placed via `place on` for guaranteed-visible props in preview

## Displacement plan

- `displacement "courtyard_terrain"`:
  - base = box((-1024 -1024 -8), (0 1024 0))
  - face = top (Z=0)
  - power = 3 (9x9 grid)
  - mat = "nature/grassfloor001a"
  - paint at (-768 -768 0) radius 192 height 48 falloff smooth   (SW hill)
  - paint at (-256 512 0) radius 128 height -24 falloff linear  (a dip near doorway)

## Prefab plan

- `prefab "pillar"`:
  - params { height = 192, radius = 24 }
  - brush "body" { cylinder((0 0 0), $radius, $height, 12, "z", "stone/stonewall051a") }
  - brush "cap" { box((-32 -32 $height), (32 32 $height + 8)) mat = "stone/stonewall051a" }
- 4 instances in hall corners, e.g. (128 -512 0), (128 384 0), (768 -512 0), (768 384 0)

## Success criteria

The map is "done" when:
1. `python3 mapdsl.py check showcase.vmdsl` returns 0 errors
2. `compile` produces a .vmf
3. Preview renders with no obvious floating brushes, missing geometry, or inverted terrain
4. VLM (vision model) can identify the courtyard, the pumping hall, the pillars, the pump cylinder, and the stairs when shown the top + perspective views
5. VLM does not flag any "broken" or "missing" or "floating" issues
6. The final preview image looks like a coherent level, not a tech demo grid

## Iteration plan

- Round 1: shell (outer walls + courtyard floor + hall floor + hall ceiling)
- Round 2: + architectural features (pillars prefab instances + pump cylinder + stairs + control room hollow)
- Round 3: + CSG (doorway between courtyard and hall, window slots in hall walls)
- Round 4: + displacement terrain
- Round 5: + scatter + manual props
- Round 6: + lighting + entity shortcuts (cubemap, ladder, trigger, spawns, cameras)
- Round 7: polish pass — fix any VLM-flagged issues

Each round: compile → preview (top + perspective) → VLM verify.
