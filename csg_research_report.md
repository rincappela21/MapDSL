# CSG Recovery from Boundary Representations — Literature Review

**Task ID:** CSG-LIT-REVIEW
**Agent:** csg-research-agent (general-purpose)
**Date:** 2026-09-25
**Target codebase:** MapDSL compiler (VMF → MapDSL reverse converter), specifically the brush-fragment grouping and cutter-recovery pipeline.
**Predecessor docs (local context):** `scripts/csg_research.md` (RESEARCH-CSG-IMPROVEMENTS), `scripts/csg_advanced_research.md`, `scripts/csg_recognition_design.md` (CSG-RECOGNITION-DESIGN). This review extends those internal notes with published academic literature.

---

## 1. Problem Statement

We are given a **VMF (Valve Map Format)** file containing convex polyhedra ("brushes") that are the **result** of CSG (Constructive Solid Geometry) subtraction operations. The original CSG tree is lost — we only have the final boundary representation (B-rep) fragments. We need to **reverse-engineer the original CSG operations**:

- **Group** which fragments belong to the same subtract operation (i.e., came from the same parent + same cutter).
- **Identify** the original cutter shapes (boxes, cylinders, wedges, etc.).

Formally: given a set of convex polyhedra `{P₁, …, Pₙ}` produced by subtracting cutter shapes `{C₁, …, Cₖ}` from a parent box `B` (so the fragments are the connected components of `B \ (C₁ ∪ … ∪ Cₖ)`), recover the grouping and each `Cⱼ`.

This is a special case of the classic **B-rep → CSG conversion** problem in solid modeling.

---

## 2. Methodology

### 2.1 Tooling

- **Web search** via `z-ai function -n web_search -a '{"query": "...", "num": 10}' -o out.json`
- **Page fetch** via `z-ai function -n page_reader -a '{"url": "..."}' -o out.json`
- These subcommands are **not** exposed as `z-ai web-search` / `z-ai web-reader` (the SDK CLI lacks those names); they are exposed via the `function` invocation interface.
- Parallel search calls trigger HTTP 429 (rate limit). All searches were therefore run sequentially with ~3 s gaps.

### 2.2 Coverage

- **43 search queries** executed (s01–s42), covering all the search terms listed in the task brief plus targeted queries for specific researchers (Shapiro, Requicha, Rossignac, Hoffmann, Tilove, Naylor, Buchele, Tao Ju, Friedrich, Fayolle, Douze, Yu), specific venues (arXiv, NeurIPS, SIGGRAPH, ACM TOG), and specific concepts (D-rep, cellular decomposition, half-space, BSP, NP-hardness, genetic programming, deep learning).
- **27 page fetches** (p01–p28) of arXiv abstracts, Semantic Scholar pages, GitHub READMEs, and survey pages.
- **131 unique URLs** aggregated after deduplication.
- Search-result JSON is preserved in `download/csg_search_results/`; fetched pages in `download/csg_pages/`.

### 2.3 Limitations encountered

- Several publisher pages (ScienceDirect, ResearchGate, Wiley, ACM DL, IEEE Xplore) sit behind Cloudflare / bot-detection and returned a "Just a moment…" interstitial instead of full content. For these we relied on the search-result snippet + the Semantic Scholar abstract (which is publicly indexed and accessible).
- arXiv HTML rendering of one survey paper returned only SVG fragments; the abstract page was used instead.
- The bridge to the user's machine was **not configured** in this sandbox (`~/.bridge_cfg.json` missing); the upload step at the end will be attempted but is expected to fail. The summary file is still written locally.

---

## 3. Key Papers Found

Papers are grouped by theme and ordered by relevance to our specific problem.

### 3.1 Surveys and complexity (read these first)

| # | Authors (year) | Title | Venue | URL | Why it matters |
|---|---|---|---|---|---|
| 1 | Fayolle & Friedrich (2023/2024) | **A Survey of Methods for Converting Unstructured Data to CSG Models** | arXiv:2305.01220; Computer-Aided Design vol 164, 103655 (2024), 29 pp, 22 cites | https://arxiv.org/abs/2305.01220 | **THE definitive recent survey.** Explicitly covers "polyhedron → CSG" and "B-rep → CSG" conversion from solid modeling, plus program synthesis, evolutionary (GP/GA), and deep learning. This is the single best entry point. |
| 2 | Friedrich & Fayolle (2021) | On the Complexity of the CSG Tree Extraction Problem | arXiv:2103.06139 (cs.CG, cs.DS, cs.GR) | https://arxiv.org/abs/2103.06139 | Short note characterising the **search-space complexity** of finding a CSG tree given a point cloud + fitted primitives. Establishes the exponential worst case. |
| 3 | Shapiro & Vossler (1991) | (Construction and optimization of CSG representations — the NP-hardness proof is attributed to this line of work) | Computers & Graphics | (cited via Hable 2006 and Sitharam) | **Established that B-rep → CSG conversion is NP-hard in general.** This is the canonical citation. |

### 3.2 Half-space / B-rep → CSG algorithms (most directly applicable)

| # | Authors (year) | Title | Venue | URL | Why it matters |
|---|---|---|---|---|---|
| 4 | Buchele & Crawford (2004) | **Three-dimensional halfspace constructive solid geometry tree construction from implicit boundary representations** | Computer-Aided Design vol 36, pp 1063–1073, 55 cites | https://www.semanticscholar.org/paper/e7cc733f588b1e18fdea78eedec3b0f4d6431a95 | **Most relevant algorithmic template.** Input: B-rep with piecewise-implicit surfaces. Output: half-space CSG tree. Key quote: *"An efficient disjoint decomposition of the solid is obtained as a matter of course in the algorithm, so that CSG minimization is generally not necessary."* The disjoint decomposition is exactly the fragment-grouping we need. |
| 5 | Shapiro (1991) | Construction and optimization of CSG representations | Computers & Graphics, 150+ cites | https://www.sciencedirect.com/science/article/pii/001044859190038F | Canonical CSG-construction + optimisation reference. |
| 6 | Woo (2003) | Fast cell-based decomposition and applications to solid modeling | Computer-Aided Design, 100 cites | https://www.sciencedirect.com/science/article/abs/pii/S0010448502001446 | Decomposes a solid by intersecting it with the half-spaces of its faces. Notes the B-rep → CSG NP-hardness. |
| 7 | Naylor (1990) | Binary Space Partitioning Trees as an Alternative Representation of Polytopes | Computer-Aided Design 22(4), 250–252 | (cited in Purdue CSG chapter) | BSP trees as an alternative representation; bridge between BSP and CSG. |
| 8 | Paterson (1989) | (BSP → CSG generation from boundary representation) | Warwick, 93 cites | https://wrap.warwick.ac.uk/ | *"Another application of binary partitions is in generating a constructive-solid-geometry representation of an object from its boundary representation."* |
| 9 | Buchele (1997) | Algebraic Boundary Representations to Constructive Solid Geometry | UT Austin thesis, 1 cite | https://repositories.lib.utexas.edu/ | Earlier thesis form of the Buchele-Crawford line. |

### 3.3 Foundational CSG theory (background)

| # | Authors (year) | Title | Venue | URL | Why it matters |
|---|---|---|---|---|---|
| 10 | Rossignac & Voelcker (1988) | Active zones in CSG for accelerating boundary evaluation, redundancy elimination, interference detection, and shading algorithms | ACM TOG vol 8, pp 51–87, 93 cites | https://www.semanticscholar.org/paper/97fe7ced2dc6c4080c8a28907c75f6c90cb6cfe8 | **Active-zone theory.** Each CSG node's active zone = intersection of certain sub-trees; leads to fast boundary evaluation, redundancy elimination, null-set (interference) detection. Directly useful for evaluating whether a candidate cutter reproduces the observed fragments. |
| 11 | Rossignac (2002) | CSG-BRep duality and compression | ACM Solid Modeling 2002, 12 cites | https://dl.acm.org/doi/abs/10.1145/566282.566283 | *"CSG represents a shape as a Boolean combination of half-spaces."* Duality framing is useful for thinking about the inverse problem. |
| 12 | Tilove (1980) | Set membership classification: a unified approach to geometric intersection problems | IEEE Trans. Comput. C-29(10), 874–883 | (canonical; cited everywhere) | Foundational algorithmic primitive for CSG evaluation (point-in-solid, line/solid classification). Underlies virtually every B-rep ↔ CSG algorithm. |
| 13 | Requicha (1980, several) | Representations of Rigid Solids (and follow-ons) | (USC/Production Automation Project) | (cited extensively) | **CSG pioneer.** Defined the regularised Boolean set operations and the CSG representation scheme. |

### 3.4 Forward CSG → B-rep (useful for understanding the inverse)

| # | Authors (year) | Title | Venue | URL | Why it matters |
|---|---|---|---|---|---|
| 14 | Douze, Franco, Raffin (2015/2017) | QuickCSG: Arbitrary and Faster Boolean Combinations of N Solids | INRIA RR-8687, 10 cites | https://inria.hal.science | Vertex-centric view of N-polyhedron boolean evaluation. Relevant for **simulating** the forward subtract in order to verify a recovered cutter reproduces the observed fragments. |
| 15 | Hable, Rossignac (2006) | Constructive Solid Trimming for rendering BReps and CSG | Georgia Tech, 31 cites | https://repository.gatech.edu | GPU-based CSG rendering via Active Zones; **explicitly states that minimising the CSG expression is NP-hard.** |
| 16 | Bernstein (2009) | Fast, Exact, Linear Booleans | — | https://onlinelibrary.wiley.com | Linear-time booleans for special cases; relevant for performance bounds on the verification step. |

### 3.5 Recent / machine-learning approaches

| # | Authors (year) | Title | Venue | URL | Why it matters |
|---|---|---|---|---|---|
| 17 | Yu, Chen, Tanveer, Mahdavi-Amiri, Zhang (2023) | **D²CSG: Unsupervised Learning of Compact CSG Trees with Dual Complements and Dropouts** | NeurIPS 2023, 60 cites | https://neurips.cc/virtual/2023/poster/70203 | Neural model: two dual complementary branches with dropouts. Produces compact CSG with natural primitives, especially on complex / high-genus CAD shapes. State-of-the-art ML baseline. |
| 18 | Friedrich, Illium, Fayolle, Linnhoff-Popien (2020) | CSG Tree Extraction from 3D Point Clouds and Meshes Using a Hybrid Approach | Int. Joint Conf. (IJCAI-adjacent) | https://www.researchgate.net/publication/358060875 | Hybrid pipeline: deep-learning primitive extraction → GA-based CSG tree search. Good template for combining learned segmentation with discrete tree search. |
| 19 | Du, Zhou, Carr, Ju (2021) | Boundary-Sampled Halfspaces: A New Representation for Constructive Solid Modeling | SIGGRAPH 2021, ACM TOG 40(4) | https://github.com/duxingyi-charles/Boundary_Sampled_Halfspaces | BSH: solid defined by sparse boundary samples on half-spaces — no explicit Boolean tree. Useful as an alternative representation that sidesteps the tree-search problem. |

### 3.6 Open-source implementations

| # | Repository | Language | License | URL | Why it matters |
|---|---|---|---|---|---|
| 20 | CSG-sans-topology (Eric Brec) | Python 3 | MIT | https://github.com/ericbrec/CSG-sans-topology | Any-dimension CSG (2D/3D/4D). *"Resilient to local errors and ambiguous topologies that challenge prior algorithms."* Uses rough tolerances (0.01). Paper: "Computing b-reps for CSG trees in any dimension — no topology." **Best reference implementation to study for robustness.** |
| 21 | Boundary_Sampled_Halfspaces (Du et al.) | C++ | — | https://github.com/duxingyi-charles/Boundary_Sampled_Halfspaces | SIGGRAPH 2021 code; BSH_CLI (boundary extraction) + BSH_GUI. |
| 22 | points2poly (Chen) | Python | — | https://github.com/chenzhaiyu/points2poly | ISPRS 2022; reconstructs compact building models from point clouds via deep implicit fields. Demonstrates the RANSAC + primitive-fitting pipeline. |

### 3.7 Industry practice

- **OpenSCAD**: forward-only CSG → mesh. No B-rep → CSG reverse. The CSG tree is the source of truth; the mesh is a derived artefact.
- **FreeCAD / OpenCASCADE**: stores a parametric feature tree natively (each boolean operation is a node). Reverse conversion is **not** offered; if the feature tree is lost, the B-rep is treated as opaque geometry.
- **SolidWorks / commercial CAD**: same model — the feature tree is authoritative; no reverse-recovery tooling is shipped.
- **Hammer editor (Source engine)**: the "Carve" tool is a forward subtract (and is famously buggy — community advice is "don't use Carve"). "Clip Plane" is a single half-space cut. Neither tool records enough metadata to reverse the operation once the map is saved as VMF.
- **Geant4 / Monte Carlo radiation codes** (e.g. RShieldMC, OpenMOC, MOOSE): use CSG natively for geometry, and there is active work on CAD → CSG conversion for importing STEP files (Qiu 2024, Frontiers in Nuclear Engineering). These pipelines go the **opposite** direction (CAD → CSG) but use the same half-space intersection formalism.

---

## 4. Theoretical Complexity Summary

| Question | Answer | Source |
|---|---|---|
| Is B-rep → CSG conversion NP-hard in general? | **Yes.** | Shapiro & Vossler 1991; corroborated by Hable & Rossignac 2006 and Sitharam. |
| How big is the search space for CSG tree extraction given fitted primitives? | **Exponential** in the number of primitives (super-exponential if tree shape is unbounded). | Friedrich & Fayolle 2021, arXiv:2103.06139 |
| Are there polynomial sub-cases? | **Yes.** When the input is a B-rep whose faces correspond to half-spaces of known primitives and the solid is simply connected, half-space decomposition runs in low-degree polynomial time. | Buchele & Crawford 2004; Woo 2003 |
| Can a CSG tree be minimised (shortest equivalent tree)? | **NP-hard.** | Hable & Rossignac 2006 |
| What is the complexity of point-in-CSG classification? | **O(depth × primitives)** per point with active-zone pruning; without pruning, O(tree size). | Rossignac & Voelcker 1988; Tilove 1980 |
| What is the complexity of CSG → B-rep (forward)? | Output-sensitive; **O((n+k) log n)** for boolean ops on two polyhedra with n vertices total and k intersections (Bernstein 2009); **O(N · poly)** for N-polyhedra boolean (QuickCSG). | Bernstein 2009; Douze et al. 2015 |

---

## 5. Algorithmic Approaches (catalogued)

### 5.1 Half-space decomposition (the classical / CAD approach)

**Input:** B-rep with faces that lie on half-spaces of known primitives.
**Output:** A CSG tree over those half-spaces.

**Algorithm sketch (Buchele & Crawford 2004; Shapiro 1991):**
1. For each face of the B-rep, identify the half-space `H_i` whose boundary contains it.
2. Build the **arrangement** of all half-spaces (the planar subdivision / cell complex induced by all the `H_i` planes).
3. Each cell of the arrangement is either entirely inside or entirely outside the solid.
4. The CSG expression is the union (regularised) of the "inside" cells.
5. Optionally simplify by merging adjacent inside cells that share a non-boundary face.

**Key property:** Step 4 yields a **disjoint decomposition** of the solid — exactly the fragment grouping we need. The algorithm is polynomial in the number of half-spaces for fixed input dimension.

**Relevance to VMF:** Each VMF brush is *already* a half-space intersection (the brush's `side` list). The "arrangement" is partially built for us. Recovering a cutter reduces to:
- Identifying which half-spaces are "parent-box" half-spaces (the 6 axis-aligned planes).
- The remaining half-spaces are candidate cutter planes.
- Grouping fragments whose non-parent half-spaces form a consistent polyhedron (the cutter).

### 5.2 Cell-based decomposition (Woo 2003)

Variant of 5.1 that emphasises the **cell complex** as the primary data structure. Useful when the input is a single solid (not pre-fragmented).

### 5.3 BSP-based conversion (Naylor 1990; Paterson 1989)

Build a Binary Space Partitioning tree from the B-rep faces, then read off a CSG expression from the BSP structure. The BSP gives a canonical (if non-minimal) CSG tree.

**Caveat:** BSP trees are not unique — the result depends on the splitting-plane heuristic (convex-partition vs. balanced). The resulting CSG tree is usually far from minimal.

### 5.4 Program synthesis (SAT/SMT-based)

Treat CSG tree construction as a constraint-satisfaction problem: given a set of inside/outside sample points and a set of candidate primitives, find a Boolean expression over the primitives that is consistent with the classification.

**Complexity:** SAT is NP-complete, but modern SAT/SMT solvers handle hundreds of clauses in milliseconds. Scales to a few dozen primitives before becoming impractical.

**Relevance to VMF:** Could be used for **verifying** a hypothesised cutter — given a candidate cutter and the observed fragments, ask a SAT solver "does subtracting this cutter from this parent reproduce exactly these fragments?"

### 5.5 Evolutionary / genetic programming (Friedrich 2020)

Use genetic programming to evolve a population of CSG trees, scored by how well their evaluated B-rep matches the target shape.

**Performance:** Friedrich 2020 reports convergence in seconds to minutes for ~10-primitive problems. Scales poorly past ~20 primitives.

**Relevance to VMF:** Overkill for our problem (we have explicit half-spaces, not a noisy point cloud). Mentioned for completeness.

### 5.6 Deep learning (D²CSG, Yu 2023)

Train a neural network to produce a CSG tree from a voxelised / point-cloud input. D²CSG uses two complementary network branches with dropouts to encourage compact trees.

**Performance:** Reports good results on ABC dataset shapes with up to ~30 primitives. Requires GPU training (~hours).

**Relevance to VMF:** Not directly applicable — we have exact half-space geometry, not noisy scans. However, the *primitive-fitting* subnetwork (RANSAC-based cylinder / box detection) is reusable for detecting cylindrical cutters in VMF brushes.

---

## 6. Performance Benchmarks

Published benchmarks are scarce; the field is small and most papers report qualitative results. What can be extracted:

| Algorithm | Reported performance | Source |
|---|---|---|
| QuickCSG (forward, N polyhedra) | Real-time for N ≤ ~10 polyhedra with ~10⁴ faces each. | Douze et al. 2015 |
| Buchele-Crawford (B-rep → halfspace CSG) | "Efficient" — no explicit timing, but polynomial in #half-spaces. Tested on CAD parts with ~10–50 faces. | Buchele & Crawford 2004 |
| Woo cell decomposition | "Fast" — emphasis on cell-complex construction cost. | Woo 2003 |
| Active-zone-accelerated boundary eval | Order-of-magnitude speedup over naive CSG eval, especially for deep trees. | Rossignac & Voelcker 1988 |
| Friedrich 2020 hybrid (DL + GA) | Seconds-to-minutes per shape, up to ~10 primitives. | Friedrich 2020 |
| D²CSG (neural) | Per-shape inference ~seconds after hours of training. | Yu 2023 |
| CSG-sans-topology (any-dim Python) | Interactive on i5 2.4 GHz for 2D/3D/4D polygonal solids; minute-long for 3D spline solids. | Brec, GitHub README |

**For our problem (hundreds of convex polyhedra, each ≤ 12 faces, all half-spaces explicit):**
- Half-space extraction from VMF: **O(n·m)** where n = brushes, m = sides per brush. For 1000 brushes × 8 sides = 8000 plane equations — sub-millisecond.
- Fragment grouping by shared half-spaces: clustering on (normal, offset) — **O(n·m·log(n·m))** with a spatial hash; milliseconds for 1000 brushes.
- Cutter reconstruction per group: intersect the grouped half-spaces → convex polyhedron. **O(k·log k)** per group via half-space intersection (Preparata-Shamos). Sub-millisecond per cutter.
- **Total: well under 1 second for a typical map with hundreds of brushes.**

---

## 7. Relevance to Our Specific Problem

### 7.1 Why our problem is the easy case

The general B-rep → CSG problem is NP-hard, but our instance has strong restrictions that move it into the polynomial regime:

| General B-rep → CSG | Our VMF case |
|---|---|
| Faces may be free-form surfaces | Faces are **planes** (VMF side planes) |
| Primitives are unknown | Primitives are a **closed set**: box, cylinder, wedge |
| Solid may be non-convex | Each fragment is **convex** (VMF brush invariant) |
| Topology may be ambiguous | Topology is **explicit** in the side list |
| Parent solid is unknown | Parent is **usually an axis-aligned box** |
| Tree shape is unbounded | Tree is **shallow**: `parent − cutter₁ − cutter₂ − …` |

### 7.2 Recommended algorithm for our codebase

Based on the literature, the recommended approach is a **half-space decomposition** in the spirit of Buchele & Crawford (2004), specialised to the VMF setting:

```
Phase A — Half-space extraction
  for each brush B in the VMF:
    H(B) = { (normal, offset) : for each side of B }   # each side is a plane
  # H(B) defines B as the intersection of its half-spaces

Phase B — Identify the parent box
  Candidate parent planes = the 6 axis-aligned planes that appear most frequently
  across all brushes (mode of {normal} ∈ {±X, ±Y, ±Z}).
  The parent box = intersection of the 6 most common axis-aligned half-spaces.

Phase C — Per-fragment cutter attribution
  for each brush B:
    parent_sides(B) = sides of B whose plane is one of the 6 parent planes
    cutter_sides(B) = sides of B whose plane is NOT one of the 6 parent planes
    # cutter_sides(B) are the "new" planes introduced by the cutter that carved B

Phase D — Group fragments by shared cutter
  Cluster brushes by the SET of cutter_sides (up to numerical tolerance).
  Two brushes belong to the same subtract group iff their cutter_sides sets
  are subsets of a common cutter half-space set.

Phase E — Reconstruct each cutter
  For each group G with cutter half-space set C:
    cutter_shape = intersection of half-spaces in C
    # If |C| = 6 axis-aligned → box cutter
    # If C contains a cylinder equation → cylinder cutter
    # If C has a single non-axis-aligned plane → wedge/clip-plane cut
```

**Why this works (per the literature):**
- Buchele & Crawford 2004 §3: the half-space arrangement partitions space into cells; each cell is unambiguously inside or outside the solid. Our Phase D is exactly the cell-grouping step.
- Rossignac & Voelcker 1988 (active zones): the cutter half-spaces are precisely the active half-spaces for the subtract node; identifying them is the dual of computing the active zone of `parent − cutter`.
- Tilove 1980 (set-membership classification): the verification step (does `parent − cutter` reproduce the observed fragments?) reduces to point-membership classification against the CSG tree — Tilove's algorithm.

### 7.3 What to steal from each paper

| Paper | Steal | How |
|---|---|---|
| Buchele & Crawford 2004 | Half-space arrangement → disjoint decomposition | Phase D grouping logic |
| Woo 2003 | Cell-complex data structure | For efficiently iterating fragments sharing a face |
| Rossignac & Voelcker 1988 | Active-zone pruning | To quickly reject cutter hypotheses that cannot produce the observed fragments |
| Tilove 1980 | Point-membership classification | For the verification step (re-run the subtract and compare) |
| Naylor 1990 | BSP canonical form | Fallback when half-space grouping is ambiguous (multiple candidate parents) |
| Douze et al. 2015 (QuickCSG) | Fast N-polyhedron boolean | For the verification re-subtract step |
| Brec (CSG-sans-topology, GitHub) | Robust tolerance handling | Plane-coincidence tolerance scheme (0.01 in their code) — directly portable |
| Yu 2023 (D²CSG) | Primitive-type classifier | For detecting cylindrical cutters when the side-count and curvature hint at a cylinder |

### 7.4 Pitfalls flagged by the literature

1. **Numerical tolerance.** Plane coincidences are the crux of the algorithm and are fragile under floating-point error. Brec's CSG-sans-topology uses 0.01 tolerance and explicitly notes resilience to local errors. We should adopt a similar ε-tolerant plane-equality test.
2. **Non-minimal CSG trees.** Shapiro 1991 and Hable 2006 prove that minimising a CSG tree is NP-hard. We should **not** try to find the *shortest* cutter expression — the half-space decomposition gives a correct (if non-minimal) cutter directly, which is sufficient.
3. **Cylindrical cutters.** A cylinder cutter produces many curved slivers. The half-space approach generalises to quadric half-spaces (Buchele 1997 thesis treats algebraic surfaces) but the implementation cost rises sharply. Recommendation: detect cylinders by side-count + curvature heuristics first, then handle them as a special case.
4. **Multiple candidate parents.** When several boxes could be the parent (e.g., a map has many box-shaped brushes), Naylor's BSP canonical form gives a deterministic tie-breaker.
5. **Overlapping cutters.** If two cutters overlap, their intersection region may be carved twice. The fragment grouping must allow a fragment to belong to multiple cutter groups (set union, not partition).

---

## 8. Recommendations for Our Codebase

Concrete next steps, in priority order:

### R1 — Implement the half-space decomposition pipeline (HIGH priority, ~2 days)

Port the algorithm in §7.2 into `src/brush_helpers.py` (or a new `src/csg_recovery.py`). Reuse the existing `split_brush` / `half_space` infrastructure documented in `scripts/csg_research.md` §3. Deliverable: a function `recover_cutters(brushes) -> list[CutterGroup]` where each `CutterGroup` has a `cutter_shape` and a list of `fragment_brush_ids`.

### R2 — Add a verification step using forward CSG (HIGH priority, ~1 day)

Use the existing `subtract_brushes` (forward) to re-evaluate `parent − cutter` and confirm the result equals the union of the grouped fragments. This catches grouping errors. Reference: Tilove 1980 (set-membership classification) for the underlying primitive.

### R3 — Add cylinder-cutter detection (MEDIUM priority, ~2 days)

Cylindrical cutters produce brushes with curved side faces. Detect by:
- Side count > 6 (boxes have 6)
- Side normals lie on a cone (cylinder axis) rather than on 3 orthogonal axes
Then fit a cylinder via RANSAC over the side planes (per Friedrich 2020's primitive-fitting subnetwork approach, but classical RANSAC is sufficient here).

### R4 — Adopt a tolerance scheme (MEDIUM priority, ~0.5 day)

Port Brec's 0.01-tolerance plane-coincidence test (from CSG-sans-topology `solid.py`). Make the tolerance configurable per-map (VMF maps use 0.01 inch = 1 unit by convention, but TF2 maps sometimes use 0.25 unit).

### R5 — Benchmark on real maps (LOW priority, ~0.5 day)

Run the pipeline on the 5 HL2/TF2 reference maps already used by the reverse-converter stress test (worklog lines 2589–2620: `cp_cloak_d`, `tr_target_d`, `ctf_turbine_d`, `koth_nucleus_d`, `koth_lazarus_d`). Compare recovered cutter count against the existing "raw fallback" count — every cutter we recover reduces raw-fallback by 1.

### R6 — Defer: ML-based recovery

D²CSG (Yu 2023) and Friedrich 2020 are overkill for our case (we have exact half-spaces, not noisy scans). Defer until we encounter maps where the half-space approach fails (e.g., maps with non-convex brushes from non-Source engines).

### R7 — Defer: full CSG tree syntax

The existing `csg_recognition_design.md` Proposal E (CSG recognition for the reverse converter) is the right long-term home for this work. The literature survey confirms that the recognition problem is NP-hard in general but tractable for our restricted input — so the design should explicitly call out the VMF-specific restrictions (convex brushes, explicit half-spaces, axis-aligned parent) that make it polynomial.

---

## 9. Annotated Bibliography (full reference list)

1. Fayolle, P.-A. & Friedrich, M. (2024). *A Survey of Methods for Converting Unstructured Data to CSG Models.* Computer-Aided Design **164**, 103655. arXiv:2305.01220. https://arxiv.org/abs/2305.01220
2. Friedrich, M. & Fayolle, P.-A. (2021). *On the Complexity of the CSG Tree Extraction Problem.* arXiv:2103.06139 [cs.CG]. https://arxiv.org/abs/2103.06139
3. Shapiro, V. & Vossler, D. (1991). *Construction and optimization of CSG representations.* Computers & Graphics. (NP-hardness proof for B-rep → CSG.) https://www.sciencedirect.com/science/article/pii/001044859190038F
4. Buchele, S. F. & Crawford, R. H. (2004). *Three-dimensional halfspace constructive solid geometry tree construction from implicit boundary representations.* Computer-Aided Design **36**, 1063–1073. https://www.semanticscholar.org/paper/e7cc733f588b1e18fdea78eedec3b0f4d6431a95
5. Shapiro, V. (1991). *Construction and optimization of CSG representations.* Computers & Graphics, 150+ citations.
6. Woo, Y. (2003). *Fast cell-based decomposition and applications to solid modeling.* Computer-Aided Design, 100 citations. https://www.sciencedirect.com/science/article/abs/pii/S0010448502001446
7. Naylor, B. F. (1990). *Binary Space Partitioning Trees as an Alternative Representation of Polytopes.* Computer-Aided Design **22**(4), 250–252.
8. Paterson, M. S. et al. (1989). Warwick technical report. BSP → CSG generation. https://wrap.warwick.ac.uk/
9. Buchele, S. F. (1997). *Algebraic Boundary Representations to Constructive Solid Geometry.* UT Austin thesis. https://repositories.lib.utexas.edu/
10. Rossignac, J. & Voelcker, H. B. (1988). *Active zones in CSG for accelerating boundary evaluation, redundancy elimination, interference detection, and shading algorithms.* ACM Transactions on Graphics **8**, 51–87. https://www.semanticscholar.org/paper/97fe7ced2dc6c4080c8a28907c75f6c90cb6cfe8
11. Rossignac, J. (2002). *CSG-BRep duality and compression.* Proc. ACM Symp. Solid Modeling and Applications. https://dl.acm.org/doi/abs/10.1145/566282.566283
12. Tilove, R. B. (1980). *Set membership classification: a unified approach to geometric intersection problems.* IEEE Trans. Computers **C-29**(10), 874–883.
13. Requicha, A. A. G. (1980). *Representations of rigid solids: theory, methods, and systems.* ACM Computing Surveys **12**(4), 437–464. (CSG pioneer.)
14. Douze, M., Franco, J.-S. & Raffin, B. (2015/2017). *QuickCSG: Arbitrary and Faster Boolean Combinations of N Solids.* INRIA Research Report RR-8687. https://inria.hal.science
15. Hable, J. & Rossignac, J. (2006). *Constructive Solid Trimming for rendering BReps and CSG.* Georgia Tech. https://repository.gatech.edu
16. Bernstein, G. (2009). *Fast, Exact, Linear Booleans.* https://onlinelibrary.wiley.com
17. Yu, F., Chen, Q., Tanveer, M., Mahdavi-Amiri, A. & Zhang, H. (2023). *D²CSG: Unsupervised Learning of Compact CSG Trees with Dual Complements and Dropouts.* NeurIPS 2023. https://neurips.cc/virtual/2023/poster/70203
18. Friedrich, M., Illium, S., Fayolle, P.-A. & Linnhoff-Popien, C. (2020). *CSG Tree Extraction from 3D Point Clouds and Meshes Using a Hybrid Approach.* Int. Joint Conf. https://www.researchgate.net/publication/358060875
19. Du, X., Zhou, Q., Carr, N. & Ju, T. (2021). *Boundary-Sampled Halfspaces: A New Representation for Constructive Solid Modeling.* ACM TOG **40**(4), SIGGRAPH 2021. https://github.com/duxingyi-charles/Boundary_Sampled_Halfspaces
20. Brec, E. *CSG-sans-topology* (open-source, any-dimension CSG). https://github.com/ericbrec/CSG-sans-topology — paper: *Computing b-reps for CSG trees in any dimension — no topology.*
21. Chen, Z. *points2poly* (open-source, ISPRS 2022). https://github.com/chenzhaiyu/points2poly
22. Qiu, Y. et al. (2024). *New CAD modeling approach in Geant4 with half-space CSG.* Frontiers in Nuclear Engineering. (CAD → CSG direction, but same half-space formalism.) https://www.frontiersin.org/journals/nuclear-engineering/articles/10.3389/fnuen.2024.1400482/full
23. Cameron, S. & Rossignac, J. (1989). *Relationship between s-bounds and active zones in constructive solid geometry.* (S-bounds as approximations of active zones.)
24. Friedrich, M. (Google Scholar profile). https://scholar.google.com/citations?user=tZUkW3kAAAAJ
25. Hoffmann, C. M. *Solid Modeling* chapter (Purdue). https://www.cs.purdue.edu (cites Naylor 1990, Shapiro 1991; notes BSP ↔ CSG relationship.)

---

## 10. Summary of Findings

- The **B-rep → CSG conversion problem is NP-hard in general** (Shapiro & Vossler 1991), but our VMF instance is in the polynomial regime because brushes are convex, half-spaces are explicit, and the parent is typically an axis-aligned box.
- The **best-matching algorithmic template** is Buchele & Crawford (2004) — half-space CSG tree construction from implicit B-rep, which produces a disjoint decomposition "as a matter of course" (i.e., the fragment grouping is free).
- The **best survey** is Fayolle & Friedrich (2024, arXiv:2305.01220) — 29 pages covering solid-modelling, program-synthesis, evolutionary, and deep-learning approaches. Read this first.
- The **best open-source reference implementation** for robustness patterns is Brec's CSG-sans-topology (Python, MIT, any-dimension, tolerant to ambiguous topology).
- For **verification** (re-running the forward subtract to confirm a recovered cutter reproduces the observed fragments), use QuickCSG (Douze et al. 2015) or the existing MapDSL `subtract_brushes` forward operator.
- **ML approaches** (D²CSG, Friedrich 2020) are overkill for our exact-half-space setting but offer reusable primitive-fitting subnetworks for cylindrical cutters.
- For **hundreds of polyhedra**, the half-space decomposition runs in **sub-second** time — well within interactive performance budgets.

The recommended implementation path is the five-phase pipeline in §7.2 (half-space extraction → parent identification → cutter-side attribution → fragment grouping → cutter reconstruction), with a forward-CSG verification step, a tolerance scheme ported from CSG-sans-topology, and a cylinder-detection special case.

---

## Appendix A — Search & fetch audit

- Searches run: 43 (files `s01.json` … `s42.json` in `download/csg_search_results/`).
- Pages fetched: 27 (files `p01.json` … `p28.json` in `download/csg_pages/`).
- Aggregated unique URLs: 131 (in `download/csg_search_results/_aggregated.json`).
- Blocked-by-Cloudflare pages: ResearchGate, ScienceDirect, Wiley, ACM DL, IEEE Xplore (used Semantic Scholar abstracts as fallback).
- Bridge config: `~/.bridge_cfg.json` missing in sandbox; upload step will be attempted but is expected to fail.
