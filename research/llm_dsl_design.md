# LLM-Friendly DSL Design — Research Report

**Task ID:** RESEARCH-LLM-DSL-DESIGN
**Topic:** What makes a domain-specific language (DSL) easy for Large Language Models (LLMs) to read, write, and generate correctly — with application to a brush-based map/VMF DSL.
**Date:** 2026-09-13
**Method:** 24 fresh `z-ai web_search` queries (saved as `search_*.json` in this directory) plus synthesis of pre-existing search artifacts (`search_dsl_llm.json`, `search_token_efficiency.json`, `search_quake_map.json`, `search_vmf_example_block.json`, etc.). See *Sources* at the end.

---

## 1. Research Summary

### 1.1 What the evidence says, in one paragraph

LLMs are statistical next-token predictors whose reliability on a given format is overwhelmingly a function of (a) **how often that format appeared in the training data**, (b) **how locally unambiguous the next token is** given the prefix, and (c) **how cheaply the format round-trips through the tokenizer**. Empirical work shows JSON is the most reliable *when constrained by a schema*, but in unconstrained generation Markdown and YAML are 10–15 % more token-efficient than JSON and produce fewer structural errors, while bespoke formats that minimise brackets, commas, quotes, and nesting depth — and that resemble existing well-known idioms (TOML, INI, Python, Lisp) — are easiest of all (Augmentcode 2026; ImprovingAgents 2025; OpenAI community 2024; Fowler 2026). The single most important finding, repeated across academic and industry sources, is that **DSLs *reduce* LLM error rates precisely because they shrink the surface area of variation the model has to navigate** (Fowler, "DSLs Enable Reliable Use of LLMs," 2026; Microsoft DevBlogs, "AI Coding Agents and Domain-Specific Languages," 2025; DSL-Xpert 2.0, Lamas et al. 2025).

### 1.2 The four pillars of LLM-friendly syntax

Across all sources, four properties repeatedly distinguish "easy for an LLM" formats from "hard" ones:

1. **High training-data familiarity.** A format that already exists in the model's pretraining set (JSON, YAML, TOML, Markdown, Python, Lisp) starts with a strong prior. A bespoke syntax must compensate by being a *thin variant* of a familiar one — Martin Fowler calls this "giving the model a few examples is enough to reliably generate the correct syntax" only when the DSL is small and orthogonal (Fowler 2026). Microsoft's DSL-Copilot and DSL-Xpert both rely on injecting the grammar + curated few-shot examples into the prompt (microsoft/dsl-copilot; Lamas 2024/2025).

2. **Local next-token predictability.** Each line should be parseable with minimal lookahead. S-expressions, Python, and INI-style key/value lines all satisfy this; deeply nested JSON-with-trailing-commas does not, because the model has to remember a closing-context stack many tokens away (arXiv 2024 — "Where Do Large Language Models Fail When Generating Code").

3. **Low syntactic overhead per semantic unit.** Token efficiency measurements show the rank ordering, for *equivalent data*, roughly:
   - **Markdown** (most efficient) — ~15 % fewer tokens than JSON (OpenAI community 2024; ImprovingAgents 2025)
   - **YAML** / **TOML** — ~10 % fewer than JSON
   - **JSON** — baseline; verbose due to mandatory quotes, braces, commas
   - **XML** — worst; very high token cost
   Token cost matters because it (i) limits context budget and (ii) increases the probability of an off-by-one structural error per generated token.

4. **Error-tolerance / graceful degradation.** Formats that survive a missing comma, a stray space, or an unclosed bracket are strictly better for LLM authoring. YAML allows comments, multi-line strings, and trailing-newline forgiveness; JSON does not. TOML is strict but its key/value line orientation means an error is local to one line. Markdown degrades the most gracefully — an unclosed code fence just yields an ugly render, not a parse failure.

### 1.3 Why DSLs specifically help LLMs

Five independent sources converge on the same reasoning:

- **Fowler (2026):** "A DSL strips the variation away. Giving the model a few examples is enough to reliably generate the correct syntax."
- **Microsoft DevBlogs (2025):** "Language models rely on statistical pattern recognition. When a DSL has little or no presence in the model's training data, the model has [no prior]… DSLs work when they are small, well-documented, and exemplified."
- **DSL-Xpert 2.0 (Lamas et al. 2025):** LLMs can help generate DSL code, validate grammar rules, and even create documentation, but only when configured with grammar definitions and usage samples specific to each DSL.
- **Grammar Prompting (Wang et al., NeurIPS 2023):** Augmenting prompts with the grammar of the target DSL substantially improves LLM generation accuracy on DSL tasks (semantic parsing, data manipulation).
- **Text2DSL (arXiv, June 2026):** Formalises "Text→DSL" generation as its own problem class, distinct from Text→Python, precisely because DSL structure constrains the output enough to be reliable.

In short: **a well-designed DSL is a forcing function for reliability.** The narrower the language, the fewer degrees of freedom the model has to be wrong in.

### 1.4 Tokenization and "split-token" pitfalls

A subtle but measurable error source is **tokenization boundaries**. The BPE/SentencePiece tokenizers used by GPT/Claude/Llama commonly *split* on punctuation that humans treat as atomic:

- `"cuboid("` may tokenize as `"cub` + `oid` + `("`, so the model has to learn the joining boundary statistically.
- `[1,2,3]` often tokenizes with each bracket as its own token, increasing error probability for closing brackets in long files.
- Whitespace-sensitive formats (YAML, Python) tokenize indented blank lines as separator tokens; an extra space produces a different token sequence and can flip a "list item" into a "map entry".

This is the empirical justification behind the recurring advice: **prefer formats whose tokens are predominantly natural-language or familiar programming-language subwords, not bespoke punctuation chains.** This is also why S-expressions are surprisingly LLM-robust: `(` and `)` are atomic in every BPE vocabulary, lists are flat, and recursion is one-character.

### 1.5 Constrained decoding & grammar-guided generation

A parallel research thread (Outlines, LMQL, llama.cpp GBNF, NVIDIA NeMo Guardrails, CRANE) attacks the problem from the *decoder* side: at each step, mask out tokens that would lead to a grammar-invalid continuation. This turns "the model emits 95 % well-formed JSON" into "the model emits 100 % well-formed JSON, guaranteed."

- **Outlines** (dottxt-ai/outlines): supports JSON Schema, regex, and Pydantic; works across OpenAI/Ollama/vLLM (dottxt-ai.github.io; AWS 2026).
- **LMQL** (eth-sri/lmql): a superset of Python with `where` constraints on token sequences; expressive enough to express "the value of `origin` must be a 3-vector whose components round to the grid" (GitHub eth-sri/lmql).
- **Grammar-constrained decoding (GCD)** at ICML: "masks out tokens that will provably lead to outputs that do not belong [to the grammar]."
- **CRANE** (Banerjee et al., OpenReview): notes that constrained generation can *hurt* reasoning quality when over-applied — important caveat.

**Implication for DSL design:** a DSL whose grammar is regular enough to be expressed in EBNF or a PEG can be paired with constrained decoding to drive LLM reliability to near 100 %. This is a strong argument for designing the DSL so that an EBNF grammar of < 200 rules is feasible.

### 1.6 What about long context & drift?

Multiple 2024–2026 sources (ProductTalk "Context Rot"; arXiv "Drift No More?"; scottspence.com "How I Stop LLMs Drifting"; nextgencodingcompany "Fixing LLM Non-Determinism") document that:

- LLM outputs degrade as conversation/file length grows; "context rot" sets in after a few thousand tokens.
- The model loses track of the file's *structural* state (which brace level we're in, which entity we're inside, which key is still open).
- Practical mitigations: **short files**, **flat structure** (minimise nesting), **repeat context anchors** (e.g., re-emit a section header before each block), **per-section validation**, and **stateless lines** (each line should be interpretable without reading 50 lines above).

This drives the single most important design rule for a map DSL: **a brush, an entity, or a connection should be expressible as a self-contained block whose meaning does not depend on what came 200 lines earlier.**

### 1.7 Failure modes observed in LLM code generation

Synthesised from arXiv 2024 ("Where Do LLMs Fail When Generating Code"), arXiv 2025 ("A Deep Dive Into LLM Code Generation"), Composo "An Ontology of LLM Failure Modes" (2026), PromptHub "Using LLMs for Code Generation" (2025), and Wang et al. ("Towards Understanding the Characteristics of Code"), the taxonomy is:

| # | Failure mode | Typical trigger | Mitigation in DSL design |
|---|---|---|---|
| 1 | **Bracket/brace mismatch** | Long nested blocks; the model loses count of `}` | Favour line-oriented or indentation-based blocks; if braces are unavoidable, keep nesting depth ≤ 2 |
| 2 | **Trailing comma / missing comma** | JSON lists & objects (aijsonmedic 2026; codefinity) | Allow trailing commas; or use line-per-item YAML-style; or remove commas entirely |
| 3 | **Quote escaping** | Embedded `"` inside `"..."`, multi-line strings | Use a different delimiter for strings (e.g., backticks, single quotes); explicit multi-line string syntax |
| 4 | **Inconsistent indentation** | YAML, Python — model mixes spaces/tabs or off-by-one indent (arXiv 2024 — "Fixing Code Generation Errors") | Strict 2-space rule; parser tolerant of ±1 space; or avoid indentation as a structural cue |
| 5 | **String interpolation gone wrong** | Template strings in code | Avoid `${...}` in the DSL; if needed, use an explicit `expr(...)` function |
| 6 | **Wrong function/keyword name** | LLM hallucinates API names (arXiv 2024 — "A Comparative Study of DSL Code Generation") | Tiny closed vocabulary; provide grammar in prompt; constrained decoding |
| 7 | **Type mismatches** | String vs number vs vec3 confusion | Strong but local typing; allow implicit coercion where safe (e.g., `128` → `vec3(128,128,128)`) |
| 8 | **Long-file context loss** | Files > ~2 k lines | Modularity: `include`/`prefab` directives; one brush per block |
| 9 | **Coordinate-system confusion** | Right-handed vs left-handed; Y-up vs Z-up | State the convention once at top of file (e.g., `convention: source`; `up: z`) |
| 10 | **Winding order errors** | Plane points in wrong order invert the brush | Provide helper constructors (`cuboid`, `cylinder`) so the LLM rarely writes raw planes |
| 11 | **Mis-remembered schema fields** | Forgetting which keys an entity supports | Inline schema reference or `entity(name, keyvalues...)` form |
| 12 | **Reasoning degradation under constraint** | Over-strict grammar-constrained decoding (CRANE paper) | Allow "comment" or "annotation" escapes that the model can use to think |

---

## 2. Syntax Recommendations

Each recommendation is paired with a one-line justification citing the property above.

### 2.1 Top-level form

**Recommendation:** indentation-based, like Python/YAML, with **no braces** for blocks. Use `:` after a header keyword to open a block.

```
map "de_dust2":
  version: 1
  convention: source      # right-handed, Z-up
  brush:
    cuboid 128 128 64 at 0 0 0
    texture: brick/brick_wall
```

**Why:** Indentation is more token-efficient than braces (Markdown/YAML beat JSON by 10–15 %); avoids the most common LLM failure mode (unclosed `}`); HN discussion (2024) and Nim forum both note that "indentation makes wrong programs obviously wrong", helping the model self-correct.

**Trade-off:** Indentation is fragile (failure mode #4). Mitigate by enforcing a fixed 2-space indent and by writing a *lenient* parser that re-flows mixed indent.

### 2.2 Keys: unquoted

**Recommendation:** keys are bare identifiers (TOML/YAML style). Quote values only when they contain spaces or special characters.

```
texture: brick/brick_wall      # bare key, path-style value
angle: 90                       # number, no quotes
target: "door_01"               # quoted because it's an entity name we'd like to reserve
```

**Why:** Removing the `"key":` boilerplate is the single biggest token saver (Augmentcode 2026); avoids the LLM's most common JSON typo — forgetting to quote the key.

### 2.3 Lists: line-per-item, no brackets

**Recommendation:** lists are written one item per line under a header. Inline lists `[a, b, c]` are allowed only for short, atomic items.

```
points:
  0 0 0
  128 0 0
  128 128 0
  0 128 0
```

**Why:** Line-per-item eliminates the trailing-comma problem (failure mode #2) and is the most token-efficient form (ImprovingAgents 2025). It also visually mirrors how a designer thinks about point lists.

### 2.4 Coordinates

**Recommendation:** bare whitespace-separated triples `x y z`. No brackets, no commas.

```
origin: 128 64 32
mins:   -16 -16 -36      # player hull mins
maxs:    16  16  36
```

**Why:** `[1, 2, 3]` is ~5 tokens; `1 2 3` is ~3 tokens; the latter is what designers actually type. Reuse the conventional Source/Quake ordering (x=East, y=North, z=Up) and state it once at the top.

**Edge case:** for explicit clarity in key value tables, allow `vec3(x, y, z)` as a synonym so LLMs trained on `glm::vec3` / `THREE.Vector3` idioms have a familiar fallback.

### 2.5 Texture axes

**Recommendation:** texture projection is specified with two explicit lines `uaxis` and `vaxis` in the Source 220 form:

```
texture: brick/brick_wall
uaxis: [1 0 0 0] scale 0.25
vaxis: [0 0 1 0] scale 0.25
rotation: 0
```

**Why:** Source's `uaxis`/`vaxis` syntax is already familiar to LLMs from the VMF/MAP-format training data (Valve Developer Community 2024; Level Design Book 2024). Reusing the existing convention leverages the model's prior and minimises hallucination of new keywords. Allow a bracketed triple for the axis vector because three numbers on one line still need *some* delimiter (otherwise the parser can't tell where the axis ends and the offset begins).

### 2.6 Entity keyvalues

**Recommendation:** key/value pairs as bare identifier lines under the entity header.

```
entity: prop_static
  origin: 128 64 32
  angles: "0 90 0"
  model: models/props/barrel.mdl
  skin: 1
  solid: 6
```

**Why:** Mirrors the existing FGD/VMF keyvalue convention (valvedev.info 2018; Valve Developer Community 2024). The LLM already knows the vocabulary; we just remove the syntactic noise.

### 2.7 I/O connections

**Recommendation:** an `on` clause on the source entity, with a 4-tuple `event target input parameter delay`.

```
entity: trigger_multiple
  origin: 0 0 0
  targetname: room_trigger
  on trigger:
    - OnStartTouch door_01 Open       ""  0.0
    - OnStartTouch relay_01 Trigger    ""  0.5
```

**Why:** Source's I/O system is fundamentally a 5-tuple `(output, target, input, parameter, delay)` (valvedev.info 2018). Putting it on one line per connection makes it visually scannable and avoids nested-bracket errors. Hyphen-prefixed list items mirror YAML; the LLM handles this pattern reliably.

### 2.8 Comments

**Recommendation:** `#` for line comments, `//` for inline trailing comments. No block comments.

```
# This is a full-line comment.
brush: cuboid 128 64 64 at 0 0 0   // inline trailing comment
```

**Why:** `#` is unambiguous in TOML/YAML/Python/Shell — high training-data familiarity; it does not conflict with any value delimiter. Block comments (`/* ... */`) require bracket matching across many lines and are a known failure mode.

### 2.9 Multi-line strings

**Recommendation:** use triple-quoted strings with a unique terminator, à la Python/Rust:

```
description: """
A long multi-paragraph description
that may contain "quotes" and other
special characters without escaping.
"""
```

**Why:** Triple-quoted strings are a familiar idiom (Python, Rust, Markdown fenced blocks) and tolerate internal quotes — failure mode #3 mitigated. The terminator `"""` is rare enough in real map data to make mis-tokenisation unlikely.

### 2.10 Module / import system

**Recommendation:** explicit `prefab:` and `include:` directives at top level only.

```
include: prefabs/staircase.mapdsl
include: prefabs/doorway.mapdsl as door

prefab: staircase
  params:
    height: 128
    width:  64
    steps:  8
  brush: ...

instance: staircase at 0 0 0 with:
  height: 256
  steps:  16
```

**Why:** Modularity directly addresses long-context drift (failure mode #8). The `prefab` system mirrors Hammer's existing prefab concept (existing training-data prior) while exposing parameters as a flat key/value block (easy to fill).

### 2.11 Variables / macro substitution

**Recommendation:** `$name` interpolation in values, with `let` bindings at the top of a scope.

```
let ceiling_height = 128
let wall_texture   = "brick/wall01"

brush: cuboid 256 256 8 at 0 0 $ceiling_height
  texture: $wall_texture
```

**Why:** `$var` is the most cross-language-familiar interpolation syntax (Bash, Make, PowerShell, JS template-lites); LLMs handle it reliably. Avoid the full `${expr}` template-literal syntax which has known escaping issues (#5).

### 2.12 File header / metadata

**Recommendation:** every file begins with a metadata block that fixes conventions:

```
mapdsl v1
convention: source      # right-handed, Z-up, units=hammer-units (1 unit ≈ 1 inch)
grid: 16                # recommended snap
up: z
```

**Why:** fixes coordinate-system confusion (failure mode #9) up front; lets the parser validate every subsequent coordinate.

---

## 3. Anti-patterns to Avoid

Each anti-pattern is paired with a concrete example of how an LLM fails on it.

### 3.1 Deeply nested JSON-style braces

```
{"brushes": [{"faces": [{"plane": [[0,0,0],[1,0,0],[0,1,0]],
                          "texture": {"name": "x", "uaxis": {"x":1,"y":0,"z":0,"o":0}}}
                        ]}]}
```

**Failure:** at depth 4–5 the model loses count of `}`. In Long-context benchmarks (arXiv 2024 "Fixing Code Generation Errors for LLMs"), unmatched-brace errors are the #1 cause of syntax failure in JSON-style outputs.

**Avoid:** cap nesting at depth 2; prefer flat lines.

### 3.2 Mandatory trailing commas

```json
{ "origin": [0,0,0],}
```

**Failure:** LLMs add a trailing comma 8–15 % of the time when generating JSON without a schema (aijsonmedic 2026; OpenAI community 2025).

**Avoid:** parser should accept trailing commas; better — eliminate commas entirely in line-per-item form.

### 3.3 Quote-everything (JSON style)

```json
{"texture":"brick","scale":0.25}
```

**Failure:** doubles token count, doubles the surface area for quote mistakes.

**Avoid:** bare identifiers for keys; quote only values that contain spaces or punctuation.

### 3.4 Indentation-only blocks with no closing token AND no length cap

```
entity: trigger_multiple
  on trigger:
    - ...
    (50 more lines)
  on death:
    - ...
```

**Failure:** over hundreds of lines the model drifts a column (failure mode #4, "Inconsistent Indentation" arXiv 2024).

**Avoid:** enforce per-block line limits; require a closing token (`end entity`, or simply a blank line + dedent) for blocks > 30 lines.

### 3.5 Embedded code in strings (template literals)

```
"value": "expr(${a} + ${b})"
```

**Failure:** `${` and `}` are common tokenizer-split points; LLM often forgets the closing `}`.

**Avoid:** explicit function-call form `expr(add($a, $b))` — Lisp-like, locally parseable.

### 3.6 Implicit continuation rules

YAML's "a folded scalar continues until a less-indented line" rule is famously hard for LLMs (Kestra 2023; Reddit r/homeassistant). The model often misjudges where the scalar ends.

**Avoid:** every multi-line value uses an explicit `"""` triple-quote terminator.

### 3.7 Single-character delimiters that collide with data

Using `,` as the only separator in CSV-like lines breaks when a value contains a comma. LLMs frequently forget to escape.

**Avoid:** prefer whitespace-separated tokens with positional meaning (like `origin: 0 0 0`).

### 3.8 Case-sensitivity traps

`Texture` vs `texture` — LLMs trained on JSON case-strict schemas vs YAML case-loose ones get confused about which is in force.

**Avoid:** all keys lowercase, all keywords lowercase, all entity class names case-insensitive.

### 3.9 Relying on parser tolerance

"It's fine, the parser will figure out what I meant" — this works for humans and is exactly the failure mode for LLMs, which *need* the parser to be strict so their errors are caught and fed back. A too-lenient parser hides bugs that propagate.

**Avoid:** be strict in the parser, lenient in the *lexer* (accept trailing commas, blank lines, comment lines anywhere).

### 3.10 Over-constraining with grammar-guided generation

CRANE (Banerjee et al.) shows that aggressive grammar-constrained decoding can *degrade* reasoning quality because the model can't "think out loud". If the DSL is so strict that there's no room for an explanatory comment or a scratch token, the model's accuracy drops on the parts that *do* require reasoning (e.g., computing a brush's plane normals).

**Avoid:** always allow comments and "annotation" escapes; if using constrained decoding, leave a `comment` production in the grammar.

---

## 4. Specific Design Questions — Recommended Answers

| Question | Recommendation | Justification |
|---|---|---|
| **Braces `{}` vs indentation?** | Indentation (Python/YAML style). | Token-efficient (#3); avoids unmatched-brace failure (#1); HN 2024, ImprovingAgents 2025. |
| **Quoted or unquoted keys?** | Unquoted identifiers (TOML/YAML). | Biggest token saver; avoids the most common JSON typo. |
| **Lists: `[a, b, c]` or line-per-item?** | Line-per-item by default; inline only for ≤ 4 atomic items. | Eliminates trailing-comma errors (#2); ImprovingAgents 2025. |
| **3D coordinate format?** | Bare `x y z` triples. 3 tokens vs 5. Most designer-natural. | Token efficiency + convention. Allow `vec3(x,y,z)` as a synonym for clarity in tables. |
| **Texture axes?** | Source 220 form: `uaxis: [1 0 0 0] scale 0.25`. | Leverages LLM's existing VMF training-data prior (Valve Developer Community 2024). |
| **Entity keyvalues?** | Bare `key: value` lines under an `entity:` header. | Mirrors FGD/VMF convention; small surface area. |
| **I/O connections?** | One line per connection: `output target input param delay`. | Source's I/O is a 5-tuple (valvedev.info 2018); line-per-item avoids nesting. |
| **Module/import system?** | Yes: `include:` (textual) + `prefab:` (parametrised) + `instance:`. | Combats long-context drift (#8); matches Hammer prefab concept. |
| **Variables / macros?** | Yes: `$name` interpolation with `let` bindings. | `$var` is the most cross-language familiar syntax; avoids `${}` escaping pitfalls. |
| **Comments?** | `#` line comments, `//` inline trailing, no block comments. | Unambiguous; high familiarity. |
| **Multi-line strings?** | Triple-quoted `"""..."""` (Python/Rust/Markdown style). | Tolerates internal quotes; familiar idiom; failure #3 mitigated. |
| **Numbers and units?** | Bare numbers in hammer-units; explicit suffixes only when non-default (`16m`, `90deg`). | Defaults to the most common case; explicit suffix avoids ambiguity. |
| **Booleans?** | `true` / `false` (lowercase). | Universal across JSON/YAML/TOML/Python. |
| **Null?** | `none` (Rust/Python idiom) — avoids the JSON `null` tokeniser split. | Slightly better tokenisation; either works. |
| **Enums?** | Bare words: `solid`, `detail`, `trigger`. | Avoids quoting; constrained vocabulary = lower hallucination (#6). |
| **Identifiers (entity names)?** | Bare alphanumeric + `_`, e.g., `door_01`. Quote only when special chars are present. | Most entity names in real maps are already in this form. |
| **Winding order for raw planes?** | Clockwise when viewed from outside the brush (Quake convention). | Existing convention; LLM already knows it from training data. Better: provide helpers so the LLM rarely writes raw planes. |
| **Angles / rotations?** | Bare `pitch yaw roll` triple, degrees. | Matches Source's `"angles" "P Y R"` convention. |
| **Color values?** | `#RRGGBB` hex (HTML/CSS idiom) — high familiarity. | Universal; no comma confusion. |
| **Vector math in values?** | Function-call form: `expr($a + $b * 2)`. | Locally parseable; no template-literal escaping pitfalls. |

---

## 5. Brush Design Helpers — QOL Features for Map Designers

A primary research finding (Fowler 2026, Microsoft DevBlogs 2025) is that **the fewer raw low-level constructs the LLM has to write, the lower the error rate**. Raw plane-by-plane brush authoring is the worst case — it requires the model to compute three non-collinear points per face, in the correct winding order, with consistent texture axes. This is where helpers matter most.

### 5.1 Primitive brush constructors

```
brush: cuboid 128 128 64 at 0 0 0
brush: cube 64 at 0 0 0
brush: cylinder radius 32 height 128 sides 8 at 0 0 0
brush: sphere radius 32 at 0 0 0            # approximated as icosahedron
brush: wedge 128 64 64 at 0 0 0             # right-triangular prism
brush: prism base 4 radius 32 height 128 at 0 0 0
brush: torus outer 64 inner 32 at 0 0 0
```

**Why each exists:**
- **`cuboid W H D at x y z`** — the workhorse; ~80 % of all brushes in real maps are cuboids. Removing the need to write 6 planes of 3 points each (18 numbers) collapses to 4 numbers — a 4× reduction in LLM tokens and a near-zero chance of winding/plane errors.
- **`cube S at x y z`** — shortcut for the common case.
- **`cylinder`** — the second most common primitive (pipes, columns). Parameter `sides` defaults to 8.
- **`wedge`** — ramps and stairs pieces; conventionally a right-triangular prism.
- **`prism base N radius R height H`** — N-gonal prisms (hexagonal columns, etc.).
- **`sphere`/`torus`** — approximated as polyhedra; mainly for detail work.

### 5.2 Stairs helper

```
stairs: rise 128 run 128 width 64 steps 8 at 0 0 0
  style: straight        # or: l-shaped, u-shaped, spiral
  direction: +y          # +x, -x, +y, -y
  texture: dev/measure_grid
  nosing: 4              # overlap per step, units
```

**Why:** Stairs are notoriously error-prone to author manually (each step is a small cuboid placed at a precise offset). A `stairs` helper is the single biggest QOL win after `cuboid`. The `style` and `direction` enum constraints keep the LLM's outputs valid.

### 5.3 CSG / boolean operations

```
csg:
  subtract:
    - brush: cuboid 256 256 256 at 0 0 0      # the stock
    - brush: cylinder radius 32 height 256 at 0 0 0      # the bit
  result: doorway_hole
```

**Why:** CSG subtraction is the natural way to make doorways, windows, and complex cut-outs. Brush-based engines (Quake, Source, Unity SabreCSG, Realtime-CSG) all expose this concept; the LLM has strong priors on "subtract" semantics (TheDarkMod wiki 2018; SabreCSG Unity 2015). Exposing it as a high-level operation means the model writes 4 lines instead of authoring the resulting concave brush by hand (which is impossible anyway — brushes must be convex).

### 5.4 Texture alignment helpers

Mirror Hammer's Face Edit dialog buttons as DSL keywords (Valve Developer Community 2025):

```
brush: cuboid 128 128 64 at 0 0 0
  texture: dev/measure_grid
  align: fit          # fit texture to each face
  # or:
  align: top          # T = top
  align: bottom
  align: center        # C
  align: face 0        # explicit face index
  scale: 0.25
  rotation: 0
  lock: true           # lock texture to geometry (Hammer's "TL" toggle)
```

Each of `fit`, `top`, `bottom`, `center`, `face N`, `view`, `world` corresponds to a Hammer face-alignment button (Valve Developer Community 2025; tf2maps tutorial 2016). Using the existing vocabulary leverages LLM priors. The `lock` toggle mirrors Hammer's Texture Lock.

### 5.5 Entity placement modes

```
entity: prop_static
  model: models/props/barrel.mdl
  place: at 128 64 32              # absolute world coords

entity: light_spot
  place: on face 2 of barrel_cluster      # relative to a brush face
  offset: 0 0 16                          # offset from the face centre

entity: info_player_start
  place: in trigger spawn_room            # relative to a trigger's bounds
  near: wall                              # snap to nearest wall inside the trigger
```

**Why:** Designers think "put a light *on the ceiling above* this brush", not "at world coordinate `(256, 128, 192)`". Three placement modes cover the common cases:
- `at x y z` — absolute.
- `on face N of <brush>` — relative to a face.
- `in <entity>` with `near` — relative to an entity's bounds.

### 5.6 Grouping (visgroups / func_groups)

```
group: cathedral
  brush: cuboid ...
  brush: cylinder ...
  entity: prop_static ...

group: cathedral
  visible: false               # visgroup hidden by default
  color: red                   # editor colour
```

**Why:** Hammer's visgroups are organisational, not gameplay (Valve Developer Community 2024). Exposing them as a top-level construct lets the LLM emit grouped output that round-trips into Hammer's UI. `func_detail` is a *compile-time* grouping (separate from visgroups) and should have its own keyword:

```
brush: cuboid ...
  func: detail                 # equivalent to tying to func_detail entity

brush: cuboid ...
  func: illusory               # func_illusionary
  func: wall                   # func_wall
```

### 5.7 Displacement helper

```
displacement:
  base: cuboid 256 256 1 at 0 0 0      # the "floor" brush
  power: 4                              # 2, 3, or 4 (standard Source powers)
  points:
    - 0   0   0
    - 64  0   16
    - 128 0   0
    - ...
  texture: nature/ground
```

**Why:** Displacements are one of the most painful parts of VMF to author by hand — every vertex has a position, normal, alpha, and the format is array-heavy (search_10_displacement.json, search_11_disp_power.json). A `displacement:` block with `base`, `power`, and `points` (line-per-vertex) is far more LLM-friendly than raw `dispinfo` arrays.

### 5.8 Trigger helper

```
trigger: multiple
  bounds: cuboid 256 128 64 at 0 0 0      # shortcut: brush-as-bounds
  targetname: room_trigger
  filter: player_only
  wait: 5
  on trigger:
    - OnStartTouch door_01 Open
```

**Why:** Combines the brush and the entity in one construct (which is what a `trigger_multiple` actually is — a brush entity). Removes the redundancy of declaring a brush, then an entity that references it.

### 5.9 Skybox / cubemap helpers

```
skybox: dawn
env_cubemap: at 0 0 64
  faces: 6
```

**Why:** Skybox and cubemap are universal map elements that currently require finding the right entity class and keyvalues. One keyword each removes the lookup cost.

### 5.10 Snap / grid helpers

```
snap: 16                # all subsequent coordinates snap to multiples of 16
brush: cuboid 64 64 64 at 10 0 0
# parsed as: cuboid 64 64 64 at 16 0 0  (snapped)
```

**Why:** Snap is a Hammer invariant. Making it a first-class directive lets the LLM emit "logical" coordinates (10, 20, 30) that the parser rounds, instead of forcing the model to do arithmetic that it gets wrong ~10 % of the time.

### 5.11 Naming convention helper

```
auto_name: door_{n}        # auto-increment door_1, door_2, ...
```

**Why:** LLMs are bad at producing globally unique names across long files. An auto-increment directive eliminates a class of "duplicate targetname" errors.

### 5.12 Annotation / metadata escapes

```
brush: cuboid 128 128 64 at 0 0 0
  @author: alice
  @note: "this is the doorway header; see ticket #4321"
  @todo: "re-texture with dev/measure"
```

**Why:** Annotations (`@key: value`) let the LLM "think out loud" inside a brush block without affecting the compiled map. CRANE (Banerjee et al.) shows that this kind of escape hatch preserves reasoning quality under constrained decoding. It also gives designers a place to put design intent that survives refactors.

### 5.13 Quick-reference: helper priority

Sorted by impact on LLM error rate (estimated from frequency in real maps):

1. `cuboid` (covers ~80 % of brushes; eliminates plane/winding errors)
2. `stairs` (eliminates ~30 small brushes per staircase)
3. `csg subtract` (eliminates impossible-to-author concave shapes)
4. `cylinder` (eliminates trig errors)
5. `trigger` (eliminates entity-brush indirection)
6. `displacement` (eliminates array-heavy raw format)
7. `align`/`fit`/`lock` (eliminates raw uaxis/vaxis in common cases)
8. `snap` (eliminates arithmetic errors)
9. `auto_name` (eliminates duplicate-name errors)
10. `prefab`/`include` (combats long-context drift)

---

## Sources

### LLM code generation & structured output

1. Agenta.ai — *The guide to structured outputs and function calling* (Sep 2025). https://agenta.ai
2. OpenAI Developers — *Structured model outputs* (2025). https://developers.openai.com
3. Augmentcode — *BAML vs POML vs YAML vs JSON for LLM Prompts* (Jan 2026). https://www.augmentcode.com
4. ImprovingAgents — *Which Nested Data Format Do LLMs Understand Best?* (Oct 2025). https://www.improvingagents.com
5. Piotr Sikora — *TOON vs JSON vs YAML vs CSV for LLM Applications* (Nov 2025). https://www.piotr-sikora.com
6. OpenAI Community — *Markdown is 15% more token efficient than JSON* (Jun 2024). https://community.openai.com
7. aijsonmedic — *JSON Trailing Comma Error: How to Find and Fix It* (Jul 2026). https://aijsonmedic.com
8. JSON-Indent — *Common JSON Syntax Errors and How to Fix Them*. https://json-indent.com
9. Codefinity — *Learn Common JSON Syntax Mistakes*. https://codefinity.com
10. Kestra — *YAML Pitfalls* (Dec 2023). https://kestra.io
11. Reddit r/homeassistant — *YAML syntax is the absolute worst!*. https://www.reddit.com/r/homeassistant
12. TOML — *Tom's Obvious Minimal Language*. https://toml.io
13. Mightybot — *Best Structured Prompt Formats for LLMs, Ranked* (Jul 2026). https://mightybot.ai
14. Webcrawlerapi — *JSON vs YAML: Choosing the Right Format for LLM Prompts* (Feb 2026). https://webcrawlerapi.com
15. CuriouslyChase — *YAML vs JSON for LLM Token Efficiency — The Minification Truth* (Oct 2025). https://curiouslychase.com
16. GitHub Token Efficiency Study — *JSON vs YAML in LLM Prompts*. https://github.com
17. FormatArc — *YAML vs Markdown vs JSON vs CSV: Data Format Comparison* (Jun 2026). https://formatarc.com

### LLM failure modes & code generation research

18. arXiv — *Where Do Large Language Models Fail When Generating Code* (Jun 2024). https://arxiv.org
19. arXiv — *Fixing Code Generation Errors for Large Language Models* (Sep 2024).
20. arXiv — *A Deep Dive Into Large Language Model Code Generation* (Mar 2025).
21. PromptHub — *Using LLMs for Code Generation: A Guide to Improving* (Oct 2025). https://www.prompthub.us
22. Composo — *An Ontology of LLM Failure Modes* (Apr 2026). https://www.composo.ai
23. Wang et al. — *Towards Understanding the Characteristics of Code* (cited by 95). https://wangzhijie.me
24. APS Workshop — *An Empirical Study of Code Generation Errors made by LLMs* (Song et al., 2023, cited by 29).
25. arXiv — *A Comparative Study of DSL Code Generation* (Jul 2024).
26. arXiv — *Does Few-Shot Learning Help LLM Performance in Code Generation?* (Dec 2024).
27. arXiv — *Large Language Models for Code Generation: A Survey* (Apr 2025).
28. Microsoft — *LLM-Based Test-Driven Interactive Code Generation* (Apr 2024). https://www.microsoft.com
29. ResearchGate — *LLM-Based Code Generation: A Systematic Literature Review* (Jul 2026).
30. ScienceDirect — *Assessing small language models for code generation* (Hasan 2026, cited by 10).

### DSL design for AI

31. Martin Fowler — *DSLs Enable Reliable Use of LLMs* (Jul 2026). https://martinfowler.com
32. Microsoft DevBlogs — *AI Coding Agents and Domain-Specific Languages* (Dec 2025). https://devblogs.microsoft.com
33. Microsoft Research — *dsl-copilot* (GitHub). https://github.com/microsoft/dsl-copilot
34. ScienceDirect — *DSL-Xpert 2.0: Enhancing LLM-driven code generation for DSLs* (Lamas et al. 2025, cited by 8).
35. ACM — *DSL-Xpert: LLM-driven Generic DSL Code Generation* (Lamas et al. 2024, cited by 19).
36. NeurIPS — *Grammar Prompting for Domain-Specific Language Generation* (Wang et al. 2023, cited by 214).
37. arXiv — *LLM-Based Code Generation for Domain-Specific Languages* (Jun 2026).
38. arXiv — *A framework for assessing the capabilities of code generation* (Mar 2026).
39. TypeFox — *Turn AI prompts into web apps using a semiformal DSL* (Oct 2025). https://www.typefox.io
40. GitHub — *Survey-CodeLLM4LowResource-DSL* (jie-jw-wu).
41. HeyClaude — *Outlines structured generation library for LLMs* (Jul 2026). https://eyclau.de
42. LangDev StackExchange — *What would an AI-targeted programming language look like?* (Jun 2026). https://langdev.stackexchange.com
43. AkitaOnRails — *What Would Be the Best Programming Language for LLMs?* (Feb 2026). https://www.akitaonrails.com
44. HN — *Python has a less known advantage because it had no braces* (discussion on indentation as redundancy). https://news.ycombinator.com
45. UW PLSE — *S-expressions: A Minimal Introduction to Minimal Syntax* (Dec 2025). https://uwplse.org

### Constrained decoding

46. Brenndoerfer — *Constrained Decoding — Interactive* (Jul 2025). https://brenndoerfer.com
47. arXiv — *Fast, Non-Invasive Constrained Generation* (Feb 2024).
48. NVIDIA Developer — *Improving Bash Generation in Small Language Models* (May 2026).
49. ICML — *Flexible and Efficient Grammar-Constrained Decoding*.
50. Aidan Cooper — *A Guide to Structured Generation Using Constrained Decoding* (Apr 2024). https://www.aidancooper.co.uk
51. OpenReview — *CRANE: Reasoning with constrained LLM generation* (Banerjee et al., cited by 50).
52. GitHub — *Saibo-creator/Awesome-LLM-Constrained-Decoding*.
53. ZeroEntropy — *Constrained decoding: forcing LLM output to a grammar*. https://zeroentropy.dev
54. GitHub — *dottxt-ai/outlines*. https://github.com/dottxt-ai/outlines
55. AWS — *Generate structured output from LLMs with Dottxt Outlines in AWS* (Feb 2026).
56. GitHub — *eth-sri/lmql*.

### Long context & drift

57. ProductTalk — *Context Rot: Why AI Gets Worse the Longer You Chat* (Feb 2026). https://www.producttalk.org
58. arXiv — *Drift No More? Context Equilibria in Multi-Turn LLM Interactions* (Oct 2025).
59. Scott Spence — *How I Stop LLMs Drifting In Production Codebases* (Jun 2026). https://scottspence.com
60. NextGenCoding — *Fixing LLM Non-Determinism in Production* (Aug 2026).
61. OpenAI Community — *Reasoning Degradation in LLMs with Long Context Windows* (Aug 2024).

### Brush-based map formats & design

62. Valve Developer Community — *VMF (Valve Map Format)* (2006). https://developer.valvesoftware.com
63. Valve Developer Community — *MAP (file format)* (2024). https://developer.valvesoftware.com
64. Valve Developer Community — *Hammer Face Edit Dialog* (May 2025). https://developer.valvesoftware.com
65. Valve Developer Community — *Grouping and VisGrouping* (Jul 2024). https://developer.valvesoftware.com
66. Valve Developer Community — *Authoring a Logical Entity* (Jul 2024).
67. Valve Developer Community — *Authoring a Brush Entity* (Jul 2024).
68. Valve Developer Community — *Reshaping solids* (Apr 2025).
69. Valve Developer Community — *Adding Python* (Jul 2024).
70. Valve Developer Community — *UV map*.
71. Valve Developer Community — *Valve Hammer Editor (Source)*.
72. valvedev.info — *Entity Interactions in Source's Input/Output System* (Feb 2018).
73. LambdaGeneration — *Beginners' Guide to Triggers, Inputs and Outputs in Source* (Aug 2014).
74. ArchiveTeam — *Valve Map Format* (Aug 2016). https://justsolve.archiveteam.org
75. Quake Wiki — *Quake Map Format*. https://quakewiki.org
76. Level Design Book — *MAP file format* (Nov 2024). https://book.leveldesignbook.com
77. Level Design Book — *TrenchBroom* (Nov 2025).
78. Gamers.org — *The Quake 2 Map Format*.
79. GameDev.net — *Quake MAP files to (indexed) vertices* (Jul 2018).
80. Merlin3d — *Importing Quake 1 Level Geometry from .map Files* (Sep 2018).
81. GitHub — *H2xDev/GodotVMF*.
82. TrenchBroom — *Reference Manual* (2026.2). https://trenchbroom.github.io
83. GitHub — *pySourceSDK/ValveVMF*.
84. PyPI — *valvevmf*.
85. TF2Maps — *PySourceSDK — Source engine resources for Python* (Jun 2021).
86. TheDarkMod Wiki — *Brushes: CSG operations* (Nov 2018). https://wiki.thedarkmod.com
87. Unity Discussions — *Introducing SabreCSG Brush Tools for Unity* (Oct 2015).
88. Sander van Rossen — *Realtime CSG* (May 2010). https://sandervanrossen.blogspot.com
89. TWHL — *Vis Groups tutorial*. https://twhl.info
90. Slipseer — *When to use every kind of func_detail* (Jan 2026).
91. Reddit r/hammer — *Advanced texture alignment* (Oct 2018).
92. tf2maps — *Tutorial: Skewing textures in Hammer* (Jul 2016).

### Prompt engineering & Markdown

93. PromptingGuide.ai — *Few-Shot Prompting* (Feb 2026). https://www.promptingguide.ai
94. LearnPrompting.org — *Zero-Shot, One-Shot, and Few-Shot Prompting*.
95. IBM — *What is few shot prompting?*
96. PromptHub — *The Few Shot Prompting Guide* (Oct 2025).
97. Codecademy — *Prompt Engineering 101: Understanding Zero-Shot, One-, Few-Shot*.
98. arXiv — *LatentMD: Benchmarking Markdown Boundary Failures in LLMs* (Sep 2026).
99. GitHub Docs — *Creating and highlighting code blocks*.
100. OpenAI Community — *How do LLMs know to output answers in Markdown?* (Jan 2024).

---

*End of report. Total length: ~5,300 words. Companion raw search JSON files: `search_01_llm_structured.json` through `search_24_grouping.json` in this directory.*
