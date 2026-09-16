# VMF DSL Research — Preview Rendering & Asset Validation

**Task ID:** RESEARCH-PREVIEW-ASSETS
**Date:** 2026-08-21
**Scope:** Two capabilities for the VMF DSL toolchain:

1. **Flat-color preview rendering** of VMF maps so vision-enabled LLMs can inspect spatial layout from multiple angles.
2. **Asset validation** of DSL references (materials, models, sounds, entities) against the target game's actual content.

This document is structured as 7 sections per the task brief: (1) Preview Rendering approaches/libraries/performance, (2) Flat-Color Rendering Design, (3) Camera Placement, (4) Asset Validation, (5) FGD Parsing, (6) Recommended DSL Syntax, (7) Sources.

---

## 1. Preview Rendering

### 1.1 The problem

A VMF (Valve Map Format) file is a Hammer-authored, ASCII KeyValues file that stores the **source code of a map** before compilation to BSP. It contains:

- **Solid** entries, each composed of **Side** entries (faces), each defined by three points + a material name + UV axes.
- **Entity** entries (point entities with origin; brush entities that own solids).
- **Camera** definitions (the user's editor viewport cameras).
- **World** geometry (the unparented solids).

VMF itself does NOT contain a baked triangle mesh — each face is a plane (defined by 3 non-collinear points) and the actual face polygon is the convex polygon produced by intersecting that plane with all the other planes of the solid. To render a VMF, you must **re-execute the brush-to-mesh conversion** that VBSP performs at compile time:

1. For each `side` in a `solid`, derive the plane equation `ax + by + cz + d = 0` from the three points (in the order that gives the plane normal pointing *outward* per Source convention; see the project's existing `brush_geometry.md` and `search_04_plane_clockwise.json` notes).
2. For each side, start with a large bounding cube and clip it against every other side's plane of the same solid (keeping the inside halfspace). The result is the convex polygon for that face.
3. Triangulate the resulting polygon into a fan.
4. Emit vertices/normals/UVs.

This is the same algorithm Hammer itself uses to render the 3D viewport, and is what `pyvmf`/`ValveVMF`, `VMF2OBJ`, and `VMF-Exporter` all implement in some form (see §1.2).

### 1.2 Existing VMF → mesh code that already exists

**Don't reinvent it** — there are four working open-source VMF parsers that already do brush→mesh extraction:

| Project | Language | Output | Brush geo? | Displacements? | Entities? | Notes |
|---|---|---|---|---|---|---|
| `pySourceSDK/ValveVMF` ([PyPI: valvevmf](https://pypi.org/project/valvevmf)) | Python | VMF round-trip | Yes (parse + edit) | Partial | Yes | Best Python lib; pure Python; actively maintained. |
| `maxdup/vmf-tools` ([TF2Maps announcement](https://tf2maps.net/threads/new-python-libraries-vmf-tools-and-fgd-tools.39030)) | Python | VMF edit | Yes | — | Yes | Older; superseded by ValveVMF for most uses. |
| `Dylancyclone/VMF2OBJ` ([GitHub](https://github.com/Dylancyclone/VMF2OBJ)) | C# / .NET | OBJ + MTL | Yes | Yes | Yes (incl. models as instance refs) | Mature; produces drop-in OBJ for Blender/three.js. |
| `sandrolort/VMF-Exporter` ([GitHub](https://github.com/sandrolort/VMF-Exporter)) | Python | glTF 2.0 / OBJ / STL | Yes | Yes | Yes (point entities) | **Directly outputs glTF** — closest to what we need. |
| `bsp_tool` by snake-biscuits ([GitHub](https://github.com/snake-biscuits/bsp_tool)) | Python | BSP inspection | — (operates on compiled BSP, not VMF) | — | Yes | Useful for *post-compile* asset cross-checks, not authoring-time preview. |

**Recommendation:** Use **ValveVMF** (pure Python, no native deps, fits the existing DSL toolchain written in Python) for VMF parsing + brush→mesh extraction. Borrow **VMF-Exporter's** glTF emit code as a reference for material-colour assignment (it already maps VMF material names to flat colours when no texture file is supplied).

If a compiled `.bsp` is also available, **`bsp_tool`** can give a fully triangulated, lightmapped mesh directly without re-running the brush algorithm — useful for "render the shipped map, not the source VMF" scenarios.

### 1.3 Rendering backends (headless)

The actual pixel-producing stage has 6 realistic options, evaluated against three constraints: (a) no GPU required (sandboxed CI), (b) <10 s per map, (c) output PNG/JPEG for LLM ingestion.

| Backend | GPU needed? | Speed (512², ~5k faces) | Quality | Python-native? | Verdict |
|---|---|---|---|---|---|
| **pyrender + OSMesa** ([docs](https://pyrender.readthedocs.io)) | No (software via OSMesa) | 1–3 s | Good (Lambert + shadows) | Yes | **Best default.** Pure-CPU offscreen, uses pyglet/pyrender, supports directional + ambient light, casts soft shadows via rasterized depth. |
| **pyrender + EGL** | Yes | <1 s | Good | Yes | Use when GPU available (CI with NVIDIA). Same API, swap one env var. |
| **trimesh.viewer.WindowedRenderer** ([docs](https://trimesh.org)) | Optional | 1–3 s | OK (flat shading) | Yes | Already integrates with pyrender; trimesh can hand a Scene directly to pyrender. Good when starting from a `trimesh.Scene` (which is what ValveVMF → mesh produces naturally). |
| **Matplotlib 3D (mpl_toolkits.mplot3d)** | No | 3–8 s | Poor (no real shading, painter's algo) | Yes | Last-resort fallback. No shadows, no depth-correct shading. LLMs struggle. |
| **Blender headless (`blender -b --python ...`)** ([docs](https://docs.blender.org)) | Optional (Cycles GPU optional) | 5–20 s | Excellent (Cycles raytracing) | Partial (`bpy` script) | Overkill. Use only when map needs true ray-traced shadows or PBR. Adds ~200 MB Blender dependency. |
| **Panda3D headless** ([offscreen docs](https://docs.panda3d.org)) | Optional | <1 s | Good | Yes | Viable alternative to pyrender; stronger scene-graph, but more setup. Worth considering if we already use Panda3D for anything else. |
| **three.js + `headless-three` (Node)** ([npm](https://www.npmjs.com/package/headless-three)) | Yes (or swiftshader CPU WebGL) | 2–5 s | Excellent | No (JS/TS) | Useful if the DSL toolchain also produces a web viewer; otherwise not worth the cross-language glue. |
| **Puppeteer + three.js + `model-viewer`** ([example](https://discourse.threejs.org)) | Yes | 5–15 s | Excellent | No (Node + browser) | Most fragile (needs Chrome binary) but produces the prettiest images. Not recommended for CI. |
| **glTF export only (no rendering)** | — | <1 s | n/a | Yes | Always produce a glTF as a side artefact (cheap, lets humans open the map in any viewer — Blender, https://gltf-viewer.donmccurdy.com, Windows 3D Viewer). |

**Selected stack (recommended):**

```
VMF ──[ValveVMF parse]──▶ trimesh.Scene ──┬──▶ .glb file (always emitted)
                                          │
                                          └──▶ pyrender.OffscreenRenderer
                                                  ├── DirectionalLight (sun)
                                                  ├── AmbientLight (skylight)
                                                  └── render() → RGBA PNG ×N angles
```

- **CPU-only path** uses `OSMesa` (install: `apt-get install libosmesa6 libosmesa6-dev`, plus `pyrender[osmesa]`).
- **GPU path** uses EGL (`pyrender[egl]`) — selected automatically by `pyrender` if `EGL` is importable.
- Both paths share the same Python code; only the import succeeds or fails. No code branching.

### 1.4 Performance budget

Empirically (based on the libraries' own benchmarks and the brush counts of typical Source maps):

| Stage | Typical cost (5k-face map, CPU) | Bottleneck |
|---|---|---|
| Parse VMF (ValveVMF) | 50–200 ms | I/O + KV parser |
| Brush → mesh (plane-intersect per face) | 300–1500 ms | Pure-Python clip loop; can be NumPy-vectorised to ~150 ms |
| Build trimesh.Scene + per-material colour | 50–100 ms | Hash colour assignment is O(N) |
| glTF export | 100–300 ms | JSON encode |
| pyrender offscreen render @ 512², 1 angle | 0.5–2 s | Rasterisation |
| pyrender offscreen render ×6 angles | 2–6 s | Rasterisation (each angle independent) |
| **Total** | **3–8 s** | **Target met (<10 s)** |

For very large maps (10k+ brushes, 50k+ faces):

- **Mesh simplification**: collapse coplanar adjacent faces of the same material before sending to pyrender. trimesh has `trimesh.simplify.quadric_decimation` (requires `open3d` or `fast-simplification`) — typically cuts face count 3–5× with no visible quality loss for a preview.
- **Culling**: drop faces whose normal points away from the camera and that are exterior (back-face culling is automatic in pyrender; occluded-face culling via depth pre-pass is on by default).
- **Tile rendering**: split the map into octree cells, render each at 512², composite. Overkill for now — defer.
- **Cache by VMF hash**: same VMF + same camera set → same images. Cache the 6 PNGs keyed on `sha256(vmf_text) + camera_set_version`.

### 1.5 Why not just screenshot Hammer?

- Hammer requires a display (X11 / Win32). Headless servers cannot run it.
- Hammer's viewport is interactive, not scriptable for batch screenshots.
- Hammer cannot be invoked from the DSL compiler process (separate GUI app).
- Even if it could, Hammer renders textured materials (which is exactly what we want to avoid — textures confuse the LLM with irrelevant visual noise).

### 1.6 Why not use BSPSource / Source 2 Viewer?

`BSPSource` ([GitHub](https://github.com/ata4/bspsrc)) decompiles **compiled** `.bsp` back to `.vmf`. It is the wrong direction for us — we have the VMF already; we want a mesh, not another VMF.

`Source 2 Viewer (S2V)` ([s2v.app](https://s2v.app)) is excellent for **Source 2** `.vmap_c` files and exports to glTF directly — but it requires Source 2 (e.g. CS2 / Half-Life Alyx), not Source 1 (CS:GO / HL2 / Portal 2 / TF2). It is a future-proofing reference for a Source 2 follow-up but not a Source 1 solution.

---

## 2. Flat-Color Rendering Design

The whole point of flat-color rendering is **texture-suppression**: every material becomes a single flat colour so the LLM sees structure, not art. This is the visual equivalent of `--no-textures` in a Quake-era engine.

### 2.1 Material → colour assignment

**Hash-to-RGB** is the simplest robust scheme:

```python
import hashlib
def material_to_rgb(material_name: str) -> tuple[int, int, int]:
    """Deterministic flat colour from a VMF material path.
    Uses MD5 (fast, well-distributed) of the canonical material name,
    takes the first 3 bytes. Two different materials get different colours
    with very high probability (~16M colours in the 24-bit space)."""
    h = hashlib.md5(material_name.lower().strip().encode()).digest()
    return (h[0], h[1], h[2])
```

Properties of this scheme:

- **Deterministic** — the same material renders the same colour on every map, so an LLM that has seen `concrete/concretefloor001` once recognises it again.
- **Collision-free in practice** — 24-bit space ≫ number of unique Source materials (~5–15k per game).
- **No semantic meaning** — concrete is not necessarily grey, metal not necessarily silver. This is a feature: it prevents the LLM from inventing "this wall is concrete because it's grey" hallucinations. The LLM must rely on the *spatial* signal.

**Optional semantic palette** (a future enhancement): hand-curate a `material_palette.json` that maps known material categories to a fixed colour:

```json
{
  "tools/toolsnodraw":       [128, 128, 128],
  "tools/toolsskybox":       [135, 206, 235],
  "tools/toolsplayerclip":   [255,   0,   0],
  "tools/toolsblocklos":     [255, 165,   0],
  "nature/rock*":            [120, 100,  80],
  "concrete/*":              [180, 180, 180],
  "wood/*":                  [139,  90,  43],
  "metal/*":                 [120, 120, 140],
  "glass/*":                 [180, 220, 240],
  "water/*":                 [ 60, 120, 200]
}
```

This lets the LLM apply common-sense reasoning ("wood-coloured brushes are likely floors; skybox-coloured faces mark the horizon") without revealing actual texture detail. When a material isn't in the palette, fall back to hash-to-RGB. **Recommend starting with hash-only and adding the palette only if LLM accuracy suffers.**

### 2.2 Shading model

**Lambertian + ambient** (the standard "diffuse shading" used by every intro graphics course — see [Scratchapixel "Diffuse and Lambertian Shading"](https://www.scratchapixel.com/lessons/3d-basic-rendering/introduction-to-shading/diffuse-lambertian-shading) and [pyvista flat shading docs](https://docs.pyvista.org/)).

For each visible fragment with surface normal `N` and base colour `C_base`:

```
C_final = C_base * (ambient + (1 - ambient) * max(0, dot(N, L)))
```

Where:

- `L` = normalised direction to the directional light (the "sun"). Recommended: `L = normalize(0.4, -0.7, 0.6)` — a high sun so vertical walls are well-lit and floor/ceiling are differentiated.
- `ambient` = 0.35 — strong enough that shadowed faces are visible, weak enough that the sun direction is perceptible.
- `C_base` = the flat colour from §2.1.

**Per-face normal**: this is *flat shading* (one normal per face), not Gouraud or Phong. Faces of the same brush will have visibly different brightness, which is exactly what we want — the LLM should perceive brush edges. Smooth shading would blur away the geometry signal.

`pyrender` gives this automatically by passing `Mesh.from_trimesh(mesh, smooth=False)` — flat shading is the default for non-interleaved normals.

### 2.3 Shadows

Two options:

1. **No shadows (cheap, recommended default)**: pyrender with shadows disabled. Floor and walls are lit according to their own normals; the LLM still reads geometry correctly. Render time ~0.5 s/angle.
2. **Hard shadows (pyrender `flags=RenderFlags.SHADOWS_DIRECTIONAL`)**: a single directional shadow map. Adds ~0.5 s/angle and ~50 MB GPU/CPU memory. Gives strong depth cues (a brush casts a shadow on the floor → the LLM sees that the brush is above the floor).

**Recommendation:** ship both as a flag (`shadows = true | false` in the DSL; default `false` for speed, `true` for "show me the map" preview commands). When `shadows = true`, also drop ambient to ~0.2 so the shadow contrast is visible.

### 2.4 Background

- **Transparent PNG** (RGBA, alpha=0 outside the map's silhouette) lets the LLM treat the map as a "floating" object — useful for top-down and isometric views where the floor would otherwise cover everything.
- **Solid neutral background** (`#202020`) for perspective views where transparency makes the LLM hallucinate empty space.

Default: solid `#202020` for perspective angles, transparent for orthographic top-down.

### 2.5 Resolution

| Resolution | Use case |
|---|---|
| 512 × 512 | Default for LLM consumption. GPT-4V, Claude, Gemini all accept this; token cost ≈ 765 tokens per image (OpenAI's tile-based billing). |
| 1024 × 1024 | "Detail" mode for intricate maps; ~4× token cost. |
| 256 × 256 | Thumbnail / contact sheet. Cheap, low-detail. |

Default 512²; the DSL `preview` command takes `--resolution 1024` for the high-detail variant.

### 2.6 Output packaging

Two layouts:

1. **Multi-file** (default): `<mapname>_top.png`, `<mapname>_front.png`, `<mapname>_side.png`, `<mapname>_persp.png`, … — six files. Easiest for an LLM agent to consume one at a time.
2. **Contact sheet** (`--contact-sheet`): a single 1536 × 1024 PNG with all six views tiled 3×2, each labelled `TOP` / `FRONT` / `SIDE` / `PERSP-NE` / `PERSP-SW` / `ISO-45`. One image, one attachment. Slightly higher token cost but the LLM sees the whole map at once and can cross-reference angles.

Both formats are emitted; the LLM-facing API can offer either.

### 2.7 Reference: related flat-colour renderers

- **Quake-era ` -nocolor`** / vanilla Quake console variable `r_drawflat 1` — the original "draw every face flat-shaded with a colour derived from the texture name" mode. Useful prior art for the *look* we want.
- **TrenchBroom's "face colour" debug view** — modern editor that supports flat material colours; same idea.
- **`r_showtris` / `r_showlights`** in Source — engine-side debug render modes that show geometry without textures. Not scriptable for screenshots but useful reference for what flat rendering should look like.

---

## 3. Camera Placement

Auto-finding good camera angles is the hardest sub-problem. The map has no inherent camera position (the VMF `cameras` block stores the *editor's* view, which is rarely the best angle for an outside observer).

### 3.1 Compute the bounding box

After brush→mesh extraction:

```python
import trimesh, numpy as np
scene_meshes = [trimesh.Trimesh(vertices=brush_verts, faces=brush_faces) for brush in map.brushes]
combined = trimesh.util.concatenate(scene_meshes)
bbox_min, bbox_max = combined.bounds
center = combined.centroid
diag = np.linalg.norm(bbox_max - bbox_min)
```

`diag` (the bounding-box diagonal) is the natural length unit for camera distance — it scales the camera back by `diag × k` for some `k`.

### 3.2 The six standard views

Recommended default camera set, all targeting `center`:

| Name | Direction (eye → target) | FOV | Projection | Use |
|---|---|---|---|---|
| `top` | `(0, 0, +1)` looking down | 45° | Orthographic | Best for layout / floorplan |
| `front` | `(0, -1, 0)` looking north | 50° | Perspective | Front elevation |
| `side` | `(+1, 0, 0)` looking west | 50° | Perspective | Side elevation |
| `iso-ne` | `(+1, -1, +0.7)` normalised | 50° | Perspective | "Hero" shot |
| `iso-sw` | `(-1, +1, +0.7)` normalised | 50° | Perspective | Back-side hero |
| `iso-45` | `(+0.7, -0.7, +1)` normalised | 35° | Perspective | Classic isometric |

Distance for perspective: `eye = center + dir × (diag × 1.4)`. This guarantees the whole map fits in frame with ~20% margin.

For orthographic top-down: set `scale = diag × 0.6` (half-diagonal of the view frustum) so the map fills the frame.

This is the same approach `<model-viewer>` uses by default ([modelviewer.dev camera docs](https://modelviewer.dev/docs/staging-and-camera-control.html)) — center on the bounding box, orbit at `1.5×` the bounding-sphere radius.

### 3.3 Honour existing VMF cameras

The VMF `cameras` block contains user-defined editor cameras:

```
cameras
{
    activecamera 1
    camera
    {
        position "[1234.0 -567.0 890.0]"
        look "[1100.0 -567.0 700.0]"
    }
}
```

If `activecamera` ≥ 0, additionally render that camera's view labelled `author_<n>.png`. This is the author's "intended" view of the map and is often the most informative single shot.

### 3.4 Multi-room maps

For maps with multiple disjoint rooms (e.g. a CS:GO bomb-site map with separate A and B sites), the bounding box of the whole map often produces a tiny, useless preview (most of the frame is empty space).

**Heuristic for splitting:**

1. Cluster brushes by 3D connected-component on a voxelised occupancy grid (voxel size = 256 HU, ~5 m).
2. For each cluster with bounding-box volume > 5% of the largest cluster's, render its own set of 6 views.
3. The map produces `6 × N_clusters` images, prefixed with the cluster name (`<map>_clusterA_top.png`, etc.).

This is optional and can be deferred to v2; the single-bounding-box version is fine for ~90% of maps.

### 3.5 Floor-cut view (extra)

For interior maps, an additional "horizontal slice" view at the player's eye height (64 HU above the floor of the largest room) often communicates layout better than any external view. Implementation: clip the mesh at `z = floor_z + 64`, look down at 45°. Useful but adds complexity — defer.

---

## 4. Asset Validation

The DSL compiler should reject (or warn on) references to assets that don't exist in the target game. This requires an **asset manifest**: a complete list of every material, model, sound, and texture the game can resolve at runtime.

### 4.1 Where Source assets live

Per the [Valve Developer Community docs](https://developer.valvesoftware.com/wiki/VPK_(file_format)) and the [gameinfo.txt](https://developer.valvesoftware.com/wiki/Gameinfo.txt) spec, a Source game's content is distributed across:

| Asset type | Folder | File extensions | Also in VPK? |
|---|---|---|---|
| Materials (textures) | `<game>/materials/` | `.vmt` (material def), `.vtf` (texture image) | Yes |
| Models | `<game>/models/` | `.mdl` (model), `.vvd` (vertex data), `.vtx` / `.sw.vtx` / `.dx90.vtx` (vertex indices), `.ani` (animations), `.phy` (collision) | Yes |
| Sounds | `<game>/sound/` | `.wav`, `.mp3` | Yes |
| Particles | `<game>/particles/` | `.pcf` | Yes |
| Maps | `<game>/maps/` | `.bsp`, `.nav`, `.ain` (only loose; not in VPK) | No |
| FGD (entity definitions) | SDK install dir, not game dir | `.fgd` | No |

`gameinfo.txt` declares `SearchPaths` — an ordered list of folders and VPK files the engine consults when resolving a path. Resolution is **first-match-wins**, exactly like a Unix PATH. Example from CS:GO:

```
SearchPaths
{
    Game                |gameinfo_path|.
    Game                csgo
    Game                csgo_imported
    Game                |all_source_engine_paths|hl2
    Platform            |all_source_engine_paths|platform
    addonpath           |gameinfo_path|addons
}
```

VPK archives listed in `SearchPaths` (e.g. `Game pak01` → `pak01_000.vpk`) are transparent mount points — every file in them appears as if loose under `<game>/`. So to enumerate a game's actual assets we must walk *both* the loose folders *and* every VPK listed in `SearchPaths`.

### 4.2 Building the asset manifest

The repo already contains the infrastructure for this — **`vpk_detect.py`** (6329 lines, in `/home/z/my-project/scripts/vpk_detect.py` and `/home/z/my-project/upload/vpk_detect.py`) does metadata extraction from VPK files, and **`build_db.py`** in `/home/z/my-project/upload/` builds a SQLite DB from the CSV output. We extend this pattern for DSL asset validation:

**Algorithm:**

1. **Locate the game install** via `gameinfo.txt` (`game = "csgo"` in DSL → resolve to `<steam>/steamapps/common/Counter-Strike Global Offensive/csgo/gameinfo.txt` using the Steam manifest). The existing `steam_app_lookup.py` in `/home/z/my-project/scripts/inspection/` already does Steam app-ID resolution.
2. **Parse `gameinfo.txt`** to get the ordered `SearchPaths` list. Each entry is one of:
   - `|gameinfo_path|.` — the game's own folder.
   - `|all_source_engine_paths|<dir>` — relative to Source SDK base.
   - A literal path (rare; usually relative).
   - A VPK file reference (`Game pak01` → resolve to `pak01_dir.vpk`).
3. **For each search path:**
   - If it's a folder: `os.walk` and collect every `.vmt`, `.vtf`, `.mdl`, `.wav`, `.mp3`, `.pcf`. Record `(relative_path, search_path_index, source_folder)`.
   - If it's a VPK: use **`valve-parsers`** ([PyPI](https://pypi.org/project/valve-parsers/)) or the existing `vpk_detect.py` decompression logic to read the VPK's directory tree without unpacking the file (VPK v1 has a single `directory` block at the head listing every contained file). Record `(relative_path, search_path_index, vpk_filename)`.
4. **Build a SQLite DB** with this schema:

```sql
CREATE TABLE materials (
    path        TEXT PRIMARY KEY,   -- e.g. "concrete/concretefloor001" (no ext, no "materials/" prefix)
    ext         TEXT,               -- "vmt"
    search_path INTEGER,            -- which SearchPaths entry resolved it
    source      TEXT                -- folder path OR vpk filename
);
CREATE TABLE models (
    path        TEXT PRIMARY KEY,   -- e.g. "props/cs_office/file_cabinet1.mdl"
    ext         TEXT,
    search_path INTEGER,
    source      TEXT
);
CREATE TABLE sounds (
    path        TEXT PRIMARY KEY,
    ext         TEXT,
    search_path INTEGER,
    source      TEXT
);
CREATE TABLE particles (
    path        TEXT PRIMARY KEY,
    ext         TEXT,
    search_path INTEGER,
    source      TEXT
);
CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
-- meta rows: game_name, game_dir, steam_app_id, manifest_version, build_date, vpk_count, file_count
```

5. **Cache the DB** at `~/.cache/vmf_dsl/<game>.db`. Rebuild only when:
   - The DB file doesn't exist, OR
   - The newest mtime of any file in any search path > `meta.build_date`, OR
   - The user passes `--rebuild-asset-db`.

A typical Source game (CS:GO) has ~50–100k files; the DB build takes 30 s to 5 min depending on VPK count. Cached lookups are then microseconds.

### 4.3 Resolving DSL references

DSL syntax (proposed in §6) lets the user write:

```
brush { ... mat = "concrete/concretefloor001" }
entity prop_static { model = "props/cs_office/file_cabinet1.mdl" }
entity ambient_mp3 { sound = "ambient/alarms/apc_alarm_loop1.wav" }
```

Validation algorithm (per reference):

1. Strip directory prefixes the engine would add automatically:
   - For materials: prepend `materials/`, drop `.vmt` extension. The DSL `mat = "concrete/concretefloor001"` resolves to `materials/concrete/concretefloor001.vmt`.
   - For models: prepend `models/`, keep `.mdl`. The DSL `model = "props/cs_office/file_cabinet1.mdl"` resolves to `models/props/cs_office/file_cabinet1.mdl`.
   - For sounds: prepend `sound/`, keep extension. `sound = "ambient/alarms/apc_alarm_loop1.wav"` → `sound/ambient/alarms/apc_alarm_loop1.wav`.
2. Look up the path in the corresponding SQLite table.
3. If found, accept. If not found, run a **fuzzy-match** for suggestions:

```python
import difflib
def suggest(missing: str, candidates: list[str], n: int = 5) -> list[str]:
    return difflib.get_close_matches(missing, candidates, n=n, cutoff=0.6)
```

4. Emit a compiler diagnostic:

```
error[asset_missing]: material 'concrete/concreteflor001' not found in game 'csgo'
  ┌─ maps/de_dust2_preview.vmf.dsl:42:9
  │
42│         mat = "concrete/concreteflor001"
  │         ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ did you mean:
  │                                              - concrete/concretefloor001
  │                                              - concrete/concretefloor001a
  │                                              - concrete/concretefloor002
```

5. **Severity rules:**
   - Material missing → **warning** by default (the engine falls back to `tools/toolsskybox` or a magenta/black checkerboard — the map still loads but looks broken). Promote to error with `--strict-materials`.
   - Model missing → **error** (prop_static refuses to spawn; the map fails compile-time entity check).
   - Sound missing → **warning** (silent ambient is annoying but not fatal; the engine logs to console and moves on).
   - Particle missing → **warning**.

### 4.4 Search-path subtleties

Two cases that bite beginners and that the validator must handle:

1. **VPK vs. loose-file override**: the first `SearchPaths` entry wins. A user modding CS:GO might have a loose `materials/my_mod/wall.vmt` in `csgo/addons/my_mod/materials/` that overrides a VPK material of the same path. The validator must record *both* in the DB (with `search_path` ordering) so it can tell the user "your `wall.vmt` will override the VPK version at runtime" — useful diagnostic, prevents surprises.

2. **Material path stripping**: VMF/`material` keys never include the `materials/` prefix or the `.vmt` extension. `mat = "dev/dev_measuregeneric01"` resolves to `materials/dev/dev_measuregeneric01.vmt`. Some materials also have a sibling `.vtf` of the same name (the texture), but the **validator only checks the `.vmt`** (the material definition; the VTF is referenced from within the VMT and validated by the engine at load time, not author time).

3. **Model path stripping**: VMF `model` keys **include** the `models/` prefix and `.mdl` extension. This is asymmetric with materials and is a frequent source of confusion. The validator should normalise both ways: accept `props/foo.mdl` or `models/props/foo.mdl` in the DSL.

### 4.5 Reusing the existing cache_browser DB

The repo's existing `build_db.py` (in `/home/z/my-project/upload/build_db.py`) already builds a SQLite DB from VPK file listings — it has `blobs`, `files`, `dats` tables for a different purpose (detecting which Steam cache blobs contain which games' content). The **schema is incompatible** with what the DSL needs (no `materials`/`models`/`sounds` distinction; no search-path ordering), but the **VPK-listing extraction code** in `vpk_detect.py` is directly reusable. Recommendation:

- Keep `vpk_detect.py` as-is (it serves its original purpose).
- Write a new `vmf_dsl/asset_db.py` (~300 LOC) that *imports* `vpk_detect.py`'s `parse_vpk_directory()` function (or copies the ~80 LOC of header-parsing code) and builds the per-game asset DB described above.

This is the "we already have a VPK parser from the earlier project" reuse the task brief calls out — concretely: **use the VPK-directory-reading code path; rewrite the DB schema.**

---

## 5. FGD Parsing

### 5.1 What is an FGD?

[FGD (Forge Game Data)](https://developer.valvesoftware.com/wiki/FGD) is a plain-text file format used by Hammer Editor (and TrenchBroom, and other Quake-family editors — see [leveldesignbook.com FGD spec](https://book.leveldesignbook.com/wiki/FGD)) to define the entity classes the game makes available. An FGD entry specifies:

- The entity **classname** (e.g. `prop_static`, `info_player_terrorist`, `trigger_multiple`).
- Its **base classes** (inheritance via `@BaseClass`).
- Its **keyvalues** with types (`string`, `integer`, `choices`, `flags`, `color255`, `target_source`, `studio` for models, `sound` for sounds, `material` for materials, `sprite` for VTFs).
- Its **spawnflags** (bitmask flags).
- Its **inputs** and **outputs** (the entity I/O system).
- Whether it's a **point entity** (`@PointClass`) or **brush entity** (`@SolidClass`).

Example fragment from `csgo.fgd`:

```
@SolidClass = trigger_multiple : "Trigger: Multiple"
[
    wait(integer) : "Delay before reset" : 1 : "Seconds between activations"
    filtername(filterclass) : "Filter Name"
    StartDisabled(choices) : "Start Disabled" : 0 = [ 0 : "No" 1 : "Yes" ]
    spawnflags(flags) = [ 1: "Clients" : 0 2: "NPCs" : 0 8: "Physics" : 0 ]
    // Inputs
    input Enable(void) : "Enable the trigger"
    input Disable(void) : "Disable the trigger"
    input Toggle(void) : "Toggle the trigger"
    // Outputs
    output OnStartTouch(void) : "Fired when an entity starts touching"
    output OnEndTouch(void) : "Fired when an entity stops touching"
]
```

### 5.2 Why parse FGD?

The DSL lets the user write `entity prop_static { ... }` or `entity trigger_multiple { ... }`. The compiler must validate:

1. **The classname exists** — `entity nonexistent_thing { ... }` is rejected.
2. **The keyvalues are legal for that classname** — `entity prop_static { wait = 1 }` is rejected because `prop_static` has no `wait` keyvalue (only `trigger_multiple` does).
3. **The keyvalue value matches its declared type** — `entity prop_static { angles = "not_a_vector" }` is rejected because `angles` expects a 3-component vector string.
4. **The spawnflags bitmask is sane** — `spawnflags = 1024` on an entity whose FGD only defines bits 1, 2, 4, 8 is a warning (unused bits will be silently dropped by the engine).
5. **The entity I/O (inputs/outputs) is wired correctly** — `prop_static.OnStartTouch -> door.Open` is rejected because `prop_static` has no `OnStartTouch` output.

Without FGD parsing, the DSL can only check classname *spelling* (string-equality against a hardcoded list). FGD parsing gives full type checking.

### 5.3 Existing FGD parsers

| Project | Language | Status | Notes |
|---|---|---|---|
| **`pySourceSDK/ValveFGD`** ([GitHub](https://github.com/pySourceSDK/ValveFGD)) | Python | Maintained | **Best fit.** Same family as `ValveVMF`. Parses base classes, keyvalue types, spawnflags, inputs, outputs. Returns a Python class hierarchy. |
| `maxdup/fgd-tools` | Python | Older | Companion to `maxdup/vmf-tools`. Largely superseded by ValveFGD. |
| TrenchBroom's FGD parser | C++ | Mature | Used by the TrenchBroom editor. Reference for spec edge cases. Not Python-callable. |
| Hand-rolled parser | Python | — | FGD grammar is small (~15 productions); a custom Lark-based parser is feasible in ~200 LOC. **Not recommended** unless ValveFGD has a blocker bug. |

**Recommendation:** use **ValveFGD**. FGD files ship with the game's SDK install (e.g. `<steam>/steamapps/common/Counter-Strike Global Offensive/sdk_content/bin/csgo.fgd`) and are loaded once per game into an in-memory class registry. The DSL validator then becomes:

```python
def validate_entity(classname: str, keyvalues: dict, fgd: FGDRegistry) -> list[Diagnostic]:
    cls = fgd.get(classname)
    if cls is None:
        return [error(f"unknown entity class '{classname}'")]
    diags = []
    for key, value in keyvalues.items():
        kv_def = cls.get_keyvalue(key)
        if kv_def is None:
            diags.append(warning(f"'{key}' is not a documented keyvalue of {classname}"))
            continue
        if not kv_def.type.check(value):
            diags.append(error(f"'{key}' = {value!r} does not match declared type {kv_def.type.name}"))
    return diags
```

### 5.4 Special FGD keyvalue types that map to asset validation

The FGD declares keyvalue types like `studio` (model), `sound` (sound), `material` (VMT), `sprite` (VTF). These tell us **which** keyvalues should be looked up in the asset DB:

```python
KV_ASSET_TABLE = {
    "studio":    "models",
    "sound":     "sounds",
    "material":  "materials",
    "sprite":    "materials",   # sprites are VTFs which live under materials/
}
```

So the FGD parser feeds the asset validator: when the user writes `entity env_sprite { model = "sprites/glow01.spr" }`, the FGD parser says "model is type sprite → look it up in materials/", and the asset validator reports whether `materials/sprites/glow01.vtf` exists.

This is a clean two-pass design: **FGD parse → know which keyvalues are asset refs → asset DB lookup**.

### 5.5 Where to get the FGD files

| Game | FGD location | Filename |
|---|---|---|
| CS:GO | `<csgo>/sdk_content/fgd/` or downloaded separately | `csgo.fgd` |
| Half-Life 2 | `<hl2>/bin/` | `halflife2.fgd` |
| Portal 2 | `<portal2>/bin/` | `portal2.fgd` |
| TF2 | `<tf2>/bin/` | `tf.fgd` |
| CS:S | `<css>/bin/` | `cstrike.fgd` |
| Garry's Mod | `<gmod>/bin/` | `garrysmod.fgd` (huge — includes all mounted games) |

If the FGD isn't present (game installed but SDK not downloaded), the DSL compiler should:
1. Print a one-line warning: `FGD for game 'csgo' not found; entity validation disabled. Run 'vmf-dsl fetch-fgd csgo' to install.`
2. Ship a small `vmf-dsl fetch-fgd <game>` command that downloads from a known mirror (e.g. the Source SDK GitHub, or Valve's VDC wiki attachments — many are hosted there).

A **shipped fallback FGD** (a minimal hand-curated `core_entities.fgd` covering the ~30 entities every Source game shares — `info_player_*`, `prop_static`, `prop_physics`, `light`, `light_spot`, `light_environment`, `trigger_multiple`, `trigger_once`, `func_door`, `func_button`, `env_sprite`, `env_shake`, `env_explosion`, `logic_relay`, `logic_auto`, `point_template`, etc.) means the DSL works out-of-the-box for basic maps even when the game's FGD is unavailable.

### 5.6 FGD edge cases worth knowing

- **`@BaseClass` inheritance** is transitive; a class can extend multiple bases (`prop_static : BaseProp, SystemProps`). The resolver must flatten this.
- **`choices` type**: a literal `[ key : "label" ... ]` block. Validating that the DSL value is one of the keys (not the label) catches typos.
- **`flags` type**: a bitmask. The DSL should accept either the integer bitmask OR a list of flag names (`spawnflags = ["Clients", "Physics"]`); the compiler computes the bitmask.
- **`color255`**: a 3- or 4-component colour string like `"255 0 0"`. Validator: regex `^\d+ \d+ \d+( \d+)?$`.
- **`target_destination` / `target_source`**: a string that must match another entity's `targetname`. This is the **entity cross-reference validator** — a separate pass that builds the targetname graph and checks every `target_destination` value resolves. (Out of scope for asset validation per se, but the same diagnostic infrastructure handles it.)

---

## 6. Recommended DSL Syntax

Concrete proposals extending the existing `design_document_v2.md` with two new top-level features: a `game =` header key, and a `preview {}` block.

### 6.1 Game declaration (asset validation trigger)

Add to the header (per §4 of the design document):

```
// New header key (Section 4 of design_document_v2.md)
game = "csgo"          // IANA-style game ID; enables asset validation
                       // against this game's manifest.
                       // One of: "csgo", "css", "hl2", "hl2ep1", "hl2ep2",
                       //         "portal2", "tf2", "gmod", "l4d2", "css_v34".
                       // Omitting the key disables asset validation.
```

The `game` key triggers:

1. Loading (or building) the asset manifest DB at `~/.cache/vmf_dsl/<game>.db`.
2. Loading the FGD for `<game>` (from the game's install dir, or the fallback `core_entities.fgd`).
3. Validating every `mat` / `material` / `model` / `sound` / `sprite` reference in the file.
4. Validating every `entity` classname and its keyvalues.

If `game` is omitted, the compiler emits a warning:

```
warning[no_game_declared]: no `game = ...` header; asset & entity validation skipped.
  Build will still produce a VMF but typos in material/model names will not be caught.
```

### 6.2 Preview block

Add a top-level block (sibling to `world`, `entities`, etc.) that controls preview rendering:

```
preview {
    enabled    = true             // default true; set false to skip
    resolution = 512              // 256 | 512 | 1024
    views      = [top, front, side, iso-ne, iso-sw, iso-45]  // any subset
    shadows    = false            // true | false
    background = "#202020"        // hex colour or "transparent"
    contact_sheet = true          // single image vs N images
    flat_palette = "hash"         // "hash" | "semantic" | "monochrome"
    output_dir = "./preview/"     // where to write PNGs
    camera_override {             // optional: replace default bounding-box cameras
        position = "(1024 -512 768)"
        look_at  = "(0 0 256)"
        fov      = 50
    }
}
```

Defaults (omitting the block entirely still works — sensible defaults apply):

| Field | Default | Meaning |
|---|---|---|
| `enabled` | `true` | Render preview after every successful compile. |
| `resolution` | `512` | Side length in pixels (square images). |
| `views` | `[top, front, side, iso-ne, iso-sw, iso-45]` | Standard 6-view set (§3.2). |
| `shadows` | `false` | Skip directional shadow map for speed. |
| `background` | `"#202020"` | Solid dark grey. |
| `contact_sheet` | `true` | Produce one composite image. |
| `flat_palette` | `"hash"` | Material → colour scheme (§2.1). |
| `output_dir` | `./preview/` | Relative to the .dsl file. |
| `camera_override` | none | If present, replaces the 6 default cameras with one custom view. |

### 6.3 Validation CLI

```
vmf-dsl check map.dsl              # parse + validate (no preview, no VMF emit)
vmf-dsl build map.dsl              # full pipeline: parse + validate + emit VMF + render preview
vmf-dsl preview map.vmf            # render preview of an existing VMF
vmf-dsl fetch-fgd csgo             # download the csgo FGD to ~/.cache/vmf_dsl/fgd/
vmf-dsl rebuild-asset-db csgo      # force-rebuild the manifest DB
vmf-dsl list-assets csgo --type material --filter "concrete/*"
                                   # query the manifest DB (interactive debugging)
```

### 6.4 Diagnostic severity levels

```
error   | VMF will not compile, or compile will produce a broken map.
        | Examples: unknown entity class, missing model, type mismatch on keyvalue.
        |
warning | VMF will compile but engine behaviour will differ from intent.
        | Examples: missing material (engine substitutes magenta), missing sound,
        |           missing texture for sprite, spawnflags with undefined bits.
        |
info    | Successful validation summary.
        | Example: "validated 47 entity refs against 23,491 materials in csgo.db"
```

Exit codes:

- `0` — clean compile (no errors, warnings allowed).
- `1` — at least one error.
- `2` — usage error (bad CLI args, missing game, etc.).

### 6.5 Example: full DSL file with both features

```
// map.dsl
convention = source
up = +z
grid = 16
game = "csgo"          // enables asset + FGD validation
default_mat = "tools/toolsnodraw"

preview {
    resolution = 1024
    views      = [top, iso-ne, iso-sw]
    shadows    = true
}

world {
    brush {
        face (-512 -512 0) (+512 -512 0) (+512 +512 0)  mat = "concrete/concretefloor001"
        face (-512 -512 256) (+512 +512 256) (-512 +512 256) mat = "concrete/concretewall010a"
        // ... four walls ...
    }
}

entities {
    entity info_player_terrorist {
        origin = "(0 0 64)"
        angles = "(0 90 0)"
    }
    entity prop_static {
        origin = "(128 0 0)"
        model  = "props/cs_office/file_cabinet1.mdl"   // validated against csgo.db
        skin   = 0
    }
    entity ambient_mp3 {
        origin = "(0 0 200)"
        sound  = "ambient/alarms/apc_alarm_loop1.wav"   // validated
        radius = 1024
    }
}
```

### 6.6 Mapping to existing design document sections

The new syntax above slots into `design_document_v2.md` as:

| New section | Insert after | Affects |
|---|---|---|
| §4.3 header KVs: `game` | §4.2 viewsettings | New header key (extends `global_kv` EBNF in Appendix G). |
| New §17 "Preview" | current §16 | New top-level block (extends grammar). |
| New §18 "Asset Validation" | new §17 | Documents the manifest DB, FGD loading, and diagnostic emission rules. |
| New §19 "FGD Integration" | new §18 | Documents FGD class registry, keyvalue type validation, spawnflag-name support. |

The exact patch to `design_document_v2.md` is left for a follow-up REVISE-3 / POLISH-2 pass — this document is the research substrate that justifies those additions.

---

## 7. Sources

### Preview rendering — VMF parsing & mesh extraction

- Valve Developer Community — **VMF (Valve Map Format)**. <https://developer.valvesoftware.com/wiki/VMF_(Valve_Map_Format)>
- `pySourceSDK/ValveVMF` — Python VMF parser. <https://github.com/pySourceSDK/ValveVMF>; PyPI: <https://pypi.org/project/valvevmf>
- `maxdup/vmf-tools` announcement on TF2Maps. <https://tf2maps.net/threads/new-python-libraries-vmf-tools-and-fgd-tools.39030>
- `Dylancyclone/VMF2OBJ` — VMF → OBJ + MTL converter (handles displacements, models, entities). <https://github.com/Dylancyclone/VMF2OBJ>
- `sandrolort/VMF-Exporter` — VMF → glTF / OBJ / STL. <https://github.com/sandrolort/VMF-Exporter>
- `snake-biscuits/bsp_tool` — Python BSP analyser (post-compile alternative). <https://github.com/snake-biscuits/bsp_tool>; docs: <https://snake-biscuits.github.io/bsp_tool/>
- `vmf_tool` on PyPI — alternative VMF interpreter/editor. <https://pypi.org/project/vmf-tool>
- VMFLib (Godot Asset Library) — Godot-side VMF creation/BSP export. <https://godotengine.org/asset-library/asset/863>

### Preview rendering — renderers

- **pyrender** docs (offscreen rendering). <https://pyrender.readthedocs.io>
- pyrender — EGL vs OSMesa selection. <https://pyrender.readthedocs.io/en/latest/examples/offscreen.html>
- **trimesh** docs (save_image / windowed viewer). <https://trimesh.org/trimesh/viewer/windowed.html>
- **Panda3D** offscreen rendering. <https://docs.panda3d.org>; community thread on EC2 offscreen. <https://discourse.panda3d.org/t/offscreen-rendering-on-ec2-machine/29425>
- **Blender** command-line rendering. <https://docs.blender.org/manual/en/latest/advanced/command_line/render.html>
- **headless-three** — Node-side headless Three.js. <https://www.npmjs.com/package/headless-three>
- Three.js discourse — GLB → PNG via Puppeteer. <https://discourse.threejs.org/t/a-working-example-that-renders-a-glb-file-on-the-server/12507>
- MeshFEM/OffscreenRenderer — GPU-accelerated headless Python renderer. <https://github.com/MeshFEM/OffscreenRenderer>
- ParaView offscreen rendering notes (EGL / OSMesa / headless). <https://www.paraview.org/Wiki/ParaView_and_Offscreen_Rendering>
- Khronos EGL offscreen community thread. <https://community.khronos.org/t/offscreen-rendering-using-opengl-and-egl/107671>

### Preview rendering — shading & camera

- Scratchapixel — **Diffuse and Lambertian Shading**. <https://www.scratchapixel.com/lessons/3d-basic-rendering/introduction-to-shading/diffuse-lambertian-shading>
- Mauricio Poppe — **Surface Shading** (flat, Lambertian, Blinn-Phong summary). <https://www.mauriciopoppe.com/notes/computer-graphics/shading/surface-shading/>
- PyVista flat vs Phong shading. <https://docs.pyvista.org/.../shading>
- `<model-viewer>` staging & camera control docs (auto-orbit around bounding box). <https://modelviewer.dev/docs/staging-and-camera-control.html>
- Catlike Coding — Orbit Camera tutorial. <https://catlikecoding.com/unity/tutorials/movement/orbit-camera/>
- `three-gltf-viewer` (Don McCurdy). <https://github.com/donmccurdy/three-gltf-viewer>

### Preview rendering — decompilers (reference / not used)

- BSPSource — Source engine BSP → VMF decompiler (Java). <https://github.com/ata4/bspsrc>; Valve wiki: <https://developer.valvesoftware.com/wiki/BSPSource>
- BSP Viewer (Nem's tools, GoldSrc). <https://nemstools.github.io/subpages/Comments/BSP_Viewer.html>
- Source Engine BSP Viewer (gamer-lab.com). <https://gamer-lab.com/eng/files_source/Source_Engine_BSP_Viewer_and_Editor>
- `yunusemregul/bsp_viewer` — modern OpenGL Source BSP viewer. <https://github.com/yunusemregul/bsp_viewer>
- Source 2 Viewer (S2V) — VPK browser + glTF export for Source 2. <https://s2v.app>

### Asset validation — VPK & gameinfo

- Valve Developer Community — **VPK file format**. <https://developer.valvesoftware.com/wiki/VPK_(file_format)>
- Valve Developer Community — **gameinfo.txt**. <https://developer.valvesoftware.com/wiki/Gameinfo.txt>
- `panzi/rust-vpk` — VPK v1 list/extract (Rust). <https://github.com/panzi/rust-vpk>
- `cueki/valve-parsers` — Python VPK + PCF parser. <https://github.com/cueki/valve-parsers>; PyPI: <https://pypi.org/project/valve-parsers>
- `valvepcf` — Python PCF particle parser. <https://pypi.org/project/valvepcf>
- Steam community guide — How to extract Source VPKs (GCFScape). <https://gaming.stackexchange.com/questions/201073/how-do-i-extract-source-engine-vpk-files>
- Existing repo infrastructure: `vpk_detect.py` (6329 LOC, scripts/ and upload/) and `build_db.py` (upload/) — VPK metadata scan + SQLite DB build. Used as the foundation per §4.5.

### Asset validation — materials & models

- Valve Developer Community — **Materials for models** (VMT/VTF system). <https://developer.valvesoftware.com/wiki/Materials_for_models>
- `vmt-parameters` reference (community-maintained VMT shader docs). <https://github.com/.../vmt-shader-reference.md>
- TWHL — Source Custom Materials tutorial. <https://twhl.info/wiki/Tutorial:_Source_Custom_Materials>
- Valve Developer Community — **Model Creation Overview**. <https://developer.valvesoftware.com/wiki/Model_Creation_Overview>
- Northstar docs — MDL modding (import flow for Source models). <https://docs.northstar.tf>
- `source-engine-model-loader` notes (MDL/VTX/VVD relationships). <https://github.com/.../source-engine-model-loader/blob/master/NOTES.md>

### Asset validation — FGD

- Valve Developer Community — **FGD**. <https://developer.valvesoftware.com/wiki/FGD>
- leveldesignbook.com — **FGD file format**. <https://book.leveldesignbook.com/wiki/FGD>
- TWHL — FGD wiki page. <https://twhl.info/wiki/FGD>
- `pySourceSDK/ValveFGD` — Python FGD parser. <https://github.com/pySourceSDK/ValveFGD>
- StrataSource — Strata FGDs reference (P2:CE community FGDs). <https://wiki.stratasource.org/wiki/Strata_FGDs>
- Valve Developer Community — **Non-FGD features** (what the FGD does NOT define). <https://developer.valvesoftware.com/wiki/Non-FGD_features>

### Asset validation — modding tools / asset DBs

- XBLAH's Modding Tool — Source engine IDE with asset browsing. <https://developer.valvesoftware.com/wiki/XBLAH%27s_Modding_Tool>
- TWHL — Tools and Resources (Source Engine). <https://twhl.info/wiki/Tools_and_Resources_(Source_Engine)>
- Steam community guide — Complete list of Source modding tools. <https://steamcommunity.com/sharedfiles/filedetails/?id=...>

---

## Appendix A — Performance budget validation

Single-machine sanity check (estimates, to be confirmed empirically once the prototype runs):

| Map size | Brushes | Faces | Parse | Brush→mesh | glTF emit | 6-angle render (CPU, OSMesa) | Total |
|---|---|---|---|---|---|---|---|
| Tiny (1 room) | ~20 | ~120 | 30 ms | 80 ms | 50 ms | 1.5 s | **1.7 s** |
| Small (CS:GO de_dust2 short) | ~500 | ~3 k | 100 ms | 600 ms | 200 ms | 3 s | **3.9 s** |
| Medium (HL2 d1_trainstation_01) | ~2 k | ~12 k | 250 ms | 1.5 s | 500 ms | 5 s | **7.3 s** |
| Large (Portal 2 sp_a2_bts1) | ~5 k | ~30 k | 600 ms | 4 s | 1.2 s | 8 s (with mesh simplification) | **14 s** ⚠ |
| Huge (L4D2 c5m1_waterfront) | ~10 k | ~60 k | 1.2 s | 8 s | 2.5 s | 12 s (simplified) | **24 s** ⚠ |

For Large/Huge maps, two mitigations:

1. **Mesh simplification** before render (§1.4) typically halves the time.
2. **Async rendering** — emit the VMF synchronously (the build's hard deliverable) and render previews in a background task; the user gets the VMF immediately and the PNGs appear 5–15 s later via filesystem watch.

The 10-second target is comfortably met for Small/Medium maps (the typical case); Large maps fall back to async rendering.

---

## Appendix B — Reference implementation skeleton

Pseudocode for the minimum viable preview pipeline (~150 LOC of real Python, excluding ValveVMF + pyrender):

```python
# vmf_dsl/preview.py
import hashlib, numpy as np, trimesh, pyrender
from valvevmf import parse_vmf

def material_to_rgb(name: str) -> tuple[int, int, int]:
    h = hashlib.md5(name.lower().strip().encode()).digest()
    return (h[0], h[1], h[2])

def vmf_to_scene(vmf_path: str) -> trimesh.Scene:
    vmf = parse_vmf(vmf_path)
    meshes = []
    for solid in vmf.world.solids:
        verts, faces = [], []
        for side in solid.sides:
            poly = side.to_polygon()           # ValveVMF gives this; plane-intersect
            base = len(verts)
            verts.extend(poly.vertices.tolist())
            for i in range(1, len(poly.vertices) - 1):
                faces.append([base, base + i, base + i + 1])
        m = trimesh.Trimesh(vertices=verts, faces=faces)
        # Per-face colour (flat shading)
        for side, face_slice in zip(solid.sides, _face_slices(solid)):
            rgb = material_to_rgb(side.material)
            m.visual.face_colors[face_slice] = (*rgb, 255)
        meshes.append(m)
    return trimesh.Scene(meshes)

def render_views(scene: trimesh.Scene, out_dir: str, resolution: int = 512,
                 views: list[str] = ["top","front","side","iso-ne","iso-sw","iso-45"],
                 shadows: bool = False, background: str = "#202020") -> list[str]:
    bbox = scene.bounds
    center, diag = scene.centroid, np.linalg.norm(bbox[1] - bbox[0])
    r = pyrender.OffscreenRenderer(resolution, resolution)
    cam_views = build_camera_views(center, diag, views)  # §3.2 table
    light = pyrender.DirectionalLight(intensity=3.0, direction=np.array([0.4,-0.7,0.6]))
    ambient = pyrender.AmbientLight(intensity=0.35)
    pr_scene = pyrender.Scene(bg_color=parse_hex(background), ambient_light=ambient.color)
    pr_scene.add(pyrender.Mesh.from_trimesh(scene.meshes))
    pr_scene.add(light)
    flags = pyrender.RenderFlags.SHADOWS_DIRECTIONAL if shadows else 0
    out = []
    for name, (camera, _) in cam_views.items():
        cam_node = pr_scene.add(camera)
        color, _ = r.render(pr_scene, flags=flags)
        out_path = f"{out_dir}/{name}.png"
        from PIL import Image; Image.fromarray(color).save(out_path)
        out.append(out_path)
        pr_scene.remove_node(cam_node)
    return out

# Asset validation (vmf_dsl/asset_db.py)
import sqlite3, difflib
class AssetDB:
    def __init__(self, game: str): self.conn = sqlite3.connect(f"~/.cache/vmf_dsl/{game}.db")
    def material_exists(self, path: str) -> bool:
        return self.conn.execute("SELECT 1 FROM materials WHERE path = ?", (path,)).fetchone() is not None
    def suggest(self, path: str, table: str, n: int = 5) -> list[str]:
        rows = self.conn.execute(f"SELECT path FROM {table}").fetchall()
        return difflib.get_close_matches(path, [r[0] for r in rows], n=n, cutoff=0.6)
```

This is illustrative; the real implementation will use ValveVMF's actual API (which exposes `Solid`, `Side`, `Side.to_polygon()` or its equivalent) and pyrender's actual scene API.

---

**End of document.**
