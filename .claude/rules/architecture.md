# Architecture — thesis-agents-python

Architecture reference for this project. This is the condensed, rules-level
reference the implementer and reviewer consult before touching code. Keep it
in sync with the code and with `feature_list.json` (its `stack` block is the
single source of truth for the model provider, SDK, and per-agent tiers — this
file summarizes and does not re-decide them).

> This project is a Python port of the TypeScript prototype at
> `../thesis-agents` (built on the Claude Agent SDK). It keeps that project's
> architecture — a **deterministic external controller** that owns all routing,
> document workflows (create / review, plus a pre-run `chat` intake), and
> guardrails enforced in code —
> but runs on **DeepSeek via OpenRouter through the OpenAI Agents SDK** instead
> of Claude. The layering discipline in §4 and the guardrails in §6 are the
> load-bearing invariants; keep them even if concrete modules move.

---

## 1. Scope

The pipeline turns a **document spec** (a `DocSpec`) plus a folder of project
material into a finished document, and can separately **grade an existing
document**. Four agents do the generation reasoning — **Researcher, Writer,
Reviewer, Judge** — and a hand-written state machine (the *controller*) decides
every transition between them. A fifth, tool-less **Intake** agent only runs
*before* a pipeline run, in `chat` mode, to turn a conversation into a
`DocSpec`; it never takes part in generation.

**In scope (this build) — the CLI's options:**
1. `create` mode (option 1): generate the **whole paper** (every section,
   `docType: "paper"`) from a `DocSpec` file and the source folders, render to
   `.docx`. Nothing else — no chat, no extra input.
2. `chat` mode (option 2): an Intake conversation in which the user explains a
   university deliverable (a thesis chapter) — context, required structure,
   rules, optionally from a `.md`/`.txt` guidelines file. It ends in an explicit
   confirmation that yields a `DocSpec` (saved to `data/specs/`), and then the
   same unattended `create` pipeline runs with it.
3. `review` mode: assess an existing document against the rubric, render a
   review report.

**Explicitly out of scope (do not build):**
- Autonomous agent-to-agent delegation / a router the model can talk past.
  Routing is the controller's job, in code — agents never spawn other agents.
- Output formats beyond `.docx` (a `.pptx` renderer is a documented stub).
- Any Claude / Anthropic SDK dependency.

## 2. The deterministic workflows

The controller runs the LLM **inside** each stage; it decides all routing
itself. Loop bounds are integer counters checked in code, not instructions the
model could ignore.

### 2.1 `create` mode — generate the document (whole paper or one chapter)

```
Researcher ──► Writer(outline → structured Outline JSON, validated in code)
    │   if spec.structure is set: outline headings must equal the required
    │   headings in order — retried (bounded), then substituted by the controller
    ▼
Writer(section i)   one call per outline section, in order
    ▼
Writer(references)  APA list from the assembled body + research notes
    ▼
controller assembles  # title + sections + references   (in code)
    ▼
Reviewer ↔ Writer   loop, capped at MAX_REVIEW_PASSES = 2
    │   (Reviewer returns {approved, feedback}; if not approved, the Writer
    │    revises EACH SECTION in its own call, references are regenerated,
    │    and the controller re-assembles)
    ▼
Judge ↔ Writer      loop, capped at MAX_JUDGE_RETRIES = 2
    │   (Judge returns a rubric verdict; controller machine-verifies its quotes
    │    and the required structure; if rejected, per-section revision as above
    │    and the Judge re-scores)
    │   └─ cap exhausted without approval ──► run completes anyway; the
    │      controller records the unapproved verdict alongside the output
    │      instead of pausing for a human decision
    ▼
render_to_format(draft) ──► data/output/<slug>.docx
```

Sections are drafted and revised **one per call**, never as a whole-document
rewrite, so a long paper cannot exceed a single call's output budget or
silently shrink during revision. A section whose body comes back empty is
re-requested once (bounded, `config.py`).

**Reference list slot.** The APA list is always produced by the dedicated
references call, never drafted as a body section, and the final document has
exactly one. A required `structure` section whose heading is a reference-list
heading (English or Spanish, e.g. *References*, *Bibliography*, *Referencias*,
*Referencias bibliográficas*, *Bibliografía*) is that slot — the list goes
under the spec's exact heading at its required position. Without such a
section, the list is placed last under `REFERENCES_HEADING` if explicitly set,
otherwise a heading derived from `DocSpec.language` (Spanish → *Referencias*,
else *References*).

**Outline comparison.** Required headings are matched with
`normalize_heading()` (§6.4), so a Writer outline numbered `I. INTRODUCCIÓN`
satisfies a required *Introducción*. For the reference slot only, any
recognized reference-list name counts as a match (the Writer's *References*
satisfies a required *Referencias*), so no outline retry is spent on it; the
document still carries the spec's exact heading. If no outline can be parsed
at all, the document gets a single fallback section: a thesis chapter uses its
chapter title; a paper uses a language-derived heading (Spanish →
*Desarrollo*, otherwise *Main text*).

Create mode runs **unattended, start to finish**, once launched — there is no
mid-run pause for approval anywhere in this diagram.

### 2.2 `review` mode — grade an existing document

```
document from data/input/  ──►  Reviewer (structured critique)
                           ──►  Judge (structured rubric verdict, quotes machine-verified)
                           ──►  controller assembles a review report (Markdown)
                           ──►  render_to_format(report) ──► data/output/review-report-<name>.docx
```

`review` mode has **no revision loop and no Writer** — the human owns the
document; the pipeline only assesses it and reports.

### 2.3 `chat` mode — define a deliverable, then create it

```
user ⇄ Intake agent   (core/intake.py run_intake; transcript-based turns,
    │                  each reply validated as IntakeTurn JSON; '/file <path>'
    │                  attaches a .md/.txt guidelines file; '/quit' or '/salir'
    │                  aborts; bounded by MAX_INTAKE_TURNS)
    ▼
proposed DocSpec summary ──► user types 'yes', 'sí' or 'si' as the whole answer
    │                         (anything else = a correction, the chat continues)
    ▼
DocSpec saved to data/specs/<title-slug>-chapter-<n>.json ──► create_mode (§2.1), unattended
```

The saved spec's file name carries the chapter number so the chapters of one
thesis do not overwrite each other's spec; a second chat for the same chapter
replaces the earlier file. If the spec cannot be saved, nothing is generated.

A `/file` attachment is vetted by the CLI before it reaches the chat: `.md` /
`.txt` only, no file whose name contains `.env`, nothing resolving (symlinks
followed) under `data/output/` or the drafts folder, strict UTF-8, and at most
`MAX_ATTACHMENT_BYTES` (`config.py`). A refused file prints why and the chat
continues. An accepted one is wrapped by `core.intake.format_attachment()`, so
file content can never be taken for a user command.

All modes are entered from the CLI: `--mode create|chat|review`, plus
`--spec <DocSpec.json>` for create/review and `--input <file>` for review.
`--spec` together with `--mode chat` is an error. Mode is asked interactively
if omitted — a numbered menu that accepts `1`/`2`/`3` or a mode name. **Human
interaction is pre-run only** — mode selection and, in `chat` mode, the intake
conversation — see the guardrail in §6.2. After that, the run proceeds
unattended to a rendered output.

CLI exit codes: `0` success · `1` the chat ended without a document (aborted,
turn cap, backend failure, spec not saved) · `2` usage or configuration error ·
`130` Ctrl-C during the chat.

## 3. Target Layout

```
thesis-agents-python/
├── config.py                       ← all paths, model slugs, timeouts, loop caps; the ONLY os.environ reader
├── pyproject.toml                  ← project metadata + exact-pinned deps (uv)
├── uv.lock                         ← committed lockfile (uv sync)
├── feature_list.json               ← backlog + the `stack` block: authoritative provider/SDK/per-agent tiers (§5)
├── plan.md                         ← exploratory design notes / research findings (superseded where §5 differs)
├── prompts/                        ← the 5 agent system prompts, one file each (never inline strings)
│   ├── researcher.md
│   ├── writer.md
│   ├── reviewer.md
│   ├── judge.md
│   └── intake.md                   ← chat-mode interviewer (pre-run only)
├── data/                           ← the pipeline's I/O contract — see §3.1
│   ├── source-of-truth/            ← what the thesis is about (scope authority)
│   ├── sources/                    ← reference papers (.md) + a state-of-the-art index of citation metadata
│   ├── input/                      ← documents submitted for grading (review mode)
│   ├── specs/                      ← DocSpecs confirmed in chat mode (re-runnable with --spec)
│   └── output/                     ← generated .docx / review reports (gitignored)
│       └── drafts/                 ← Writer's optional working copies
├── src/thesis_agents/
│   ├── entrypoints/
│   │   └── cli.py                  ← arg parsing (--spec/--mode/--input), interactive prompts, dispatch, .env load
│   ├── core/
│   │   ├── controller.py           ← the state machine: create_mode(), review_mode(), run_agent(); loop caps
│   │   ├── intake.py               ← run_intake(): bounded chat → confirmed DocSpec (I/O callables injected)
│   │   ├── rubric.py               ← the FIXED rubric (compiled-in) + rubric_to_text()
│   │   └── verify.py               ← verify_verdict_quotes() + verify_required_structure(): machine checks on the verdict
│   ├── agents.py                   ← the 5 agent definitions: per-agent model tier, tool scope, guardrail
│   ├── adapters/
│   │   ├── openrouter.py           ← OpenAI Agents SDK ↔ OpenRouter base_url; tier selection; usage/cost accounting
│   │   ├── tools.py                ← file/web function tools + the pre-tool-call deny guardrail
│   │   └── formats/
│   │       ├── __init__.py         ← render_to_format() switch + slugify()
│   │       ├── prose.py            ← Markdown → .docx (python-docx)
│   │       └── slides.py           ← .pptx renderer — stub, raises NotImplementedError
│   └── schemas/
│       └── models.py               ← DocSpec, SectionSpec, Outline, IntakeTurn, Review, Verdict, CriterionScore (Pydantic)
└── tests/
    ├── conftest.py                 ← app fixtures, mocked model client, tmp data dirs
    ├── unit/                       ← fast, no network / no real model
    └── integration/                ← @pytest.mark.integration (real OpenRouter call)
```

### 3.1 Data folders — the I/O contract

Every path comes from `config.py`; agents address these folders by their
documented roles, never by hard-coded absolute paths.

| Folder | Role | Access rule |
|---|---|---|
| `data/source-of-truth/` | The document(s) defining what the thesis is about — the single authority on scope, goals, and terminology. | Read by Researcher/Writer/Reviewer/Judge. Read-only. |
| `data/sources/` | Reference papers as Markdown (`.md`), one per source, plus a state-of-the-art index file listing each source's citation metadata (title, authors, year, DOI/URL, category). Source PDFs are parsed to `.md` out of band before a run. | Read-only. The **only** place new citations may come from — agents must not invent sources. |
| `data/input/` | Pre-existing documents submitted for grading. | Read in `review` mode only. Read-only. |
| `data/specs/` | `DocSpec` JSON files confirmed at the end of a `chat` session. | Written by the CLI only; no agent reads or writes it. Re-run one with `--mode create --spec`. |
| `data/output/` | Generated artifacts (`.docx`, review reports) and the Writer's `drafts/` working copies. | The Writer may write under `output/drafts/`. **No agent may read `data/output/` as evidence** — it is generated, not ground truth. Gitignored. |

## 4. Layering (binding)

Dependency arrows may only point **downward**. A module that needs something
from a higher layer is a design error — stop and report.

```
entrypoints/  ──►  core/        ──►  agents.py  ──►  adapters/  ──►  (OpenRouter / DeepSeek, files, web)
   (cli.py)      (controller,      (definitions)   (openrouter,
                  rubric, verify)                   tools, formats)
```

- **entrypoints/** — thin CLI driver: parse args, validate the `DocSpec`, load
  `.env`, dispatch to `create_mode`/`review_mode`, print results. No routing
  logic beyond mode selection.
- **core/** — the deterministic controller and its helpers. Owns every
  transition, the loop caps, the rubric, and the quote-verification. This is
  the part that makes the system *deterministic*; it is pure Python and
  unit-testable with the model client mocked. Never imports from
  `entrypoints/`.
- **agents.py** — declares the five agents (system prompt file, model tier,
  scoped tools, guardrail). The four generation agents are consumed by the
  controller via `run_agent()`; the Intake agent only by `core/intake.py`.
- **adapters/** — the only layer that touches the outside world: the model
  (OpenRouter through the OpenAI Agents SDK), the filesystem/web tools, and the
  format renderers. Externals are **injected** so tests mock them.
- **schemas/** — Pydantic models crossing layer boundaries (`DocSpec`,
  `Review`, `Verdict`). No behavior beyond validation.
- **config.py** — single source for every path, model slug, timeout, and loop
  cap. The only module that reads `os.environ`.

## 5. Model backend and per-agent tiers

All model access goes through **OpenRouter** (OpenAI-compatible gateway),
driven by the **OpenAI Agents SDK** pointed at OpenRouter's `base_url`. Two
DeepSeek tiers (`pro` / `flash`) plus a Qwen tier (`qwen_plus`, used only by the
Writer) are configured; the authoritative slugs and per-agent assignment live
in `feature_list.json` → `stack` (re-verify the `deepseek-v4-*` and
`qwen3.7-plus` slugs on OpenRouter at implementation time). This OpenRouter + OpenAI Agents SDK choice
is the locked decision in `feature_list.json`; it supersedes the
DeepSeek-direct / hand-rolled-loop option explored in `plan.md` (and resolves
that document's open question about using an aggregator).

| Agent | Tier | Tools (least privilege) | Why this tier |
|---|---|---|---|
| Researcher | **pro** (`deepseek/deepseek-v4-pro`) | read + web (read_file, grep, glob, web_search, web_fetch) | Only heavy multi-turn tool user; cheap-tier tool-calling is least reliable here, and a fabricated citation is a hard-to-reverse leak into the thesis. |
| Writer | **qwen_plus** (`qwen/qwen3.7-plus`) | read + write/edit drafts (read_file, grep, glob, write_file, edit_file) | Produces the deliverable and is the only agent that repairs its own work across many revision turns; gates detect but never fix. A different model family from the Pro Judge, so the terminal verifier no longer shares the generator's blind spots. |
| Reviewer | **flash** (`deepseek/deepseek-v4-flash`) | read-only (read_file, grep, glob) | Non-terminal, 2-pass soft gate backstopped by the Pro Judge — the one bounded place to spend the cheap tier. |
| Judge | **pro** (`deepseek/deepseek-v4-pro`) | read-only (read_file, grep, glob), `max_turns = 3` | Terminal gate with no downstream check; the reasoning itself must be strongest. |
| Intake (chat mode, pre-run) | **flash** by default (`INTAKE_TIER` in `config.py`) | **none** — guidelines files are read by the CLI and passed as message text | Its output is shown to the human, who must explicitly confirm it before anything runs — the human is the backstop, so the cheap tier is enough. |

Web tools are granted to the **Researcher only**, and only to resolve citation
metadata (DOI/URL → APA) for sources already present in `data/sources/` — never
to introduce a new source or claim. The Writer's `write_file`/`edit_file`
mirror the reference's `Write`+`Edit` and only write optional working copies
under `data/output/drafts/`; the Writer's returned text is the artifact of
record.

## 6. Guardrails enforced in code (not by prompt)

These are the invariants that make routing deterministic and the gate
trustworthy. They live in `core/` and `adapters/`, and are enforced regardless
of what any agent outputs:

1. **Loop caps** — `MAX_REVIEW_PASSES` and `MAX_JUDGE_RETRIES` are integer
   counters in the controller. A final Judge rejection after the cap does
   **not** escalate to a human: the run still completes and still renders its
   output; the controller records the unapproved verdict alongside it. Every
   run terminates in bounded time without a stdin pause.
2. **Human touchpoints are pre-run only** — a human decides things only
   before any pipeline stage starts: choosing `--mode create|chat|review` at
   CLI invocation (asked interactively if omitted, see §2), and, in `chat`
   mode, the intake conversation, which is bounded by `MAX_INTAKE_TURNS` and
   ends only with an explicit confirmation (or abort). The counted unit is one
   Intake agent call — re-requests after an invalid reply included — plus one
   per empty user input, so the cap is also the maximum number of model
   requests in a chat. Once `create_mode` or
   `review_mode` starts, it runs unattended to a rendered output — no stdin
   gate, no mid-run approval, no edit-and-loop, no escalation.
3. **Structured output is validated in code** — Reviewer returns
   `{approved, feedback}`; Judge returns `{approved, perCriterionScores[],
   reasons[]}`. The controller **never routes on unvalidated free text**:
   responses are parsed and validated against their Pydantic schema, retried on
   failure. Because DeepSeek's native function-calling is unreliable (see
   `plan.md` / the BFCL finding), structured output is obtained by
   **prompting the schema + code-side validation**, not by trusting native
   tool-call JSON.
4. **Judge quote verification (anti-hallucinated-gating)** — every criterion
   score must carry a **verbatim span copied from the draft**.
   `verify_verdict_quotes()` normalizes and checks that (a) every rubric
   criterion is scored — a missing or unknown criterion id voids the verdict —
   (b) each quote meets a minimum length, and (c) each quote occurs verbatim in
   the draft. Any failure **voids the verdict** (forces `approved = false` with
   the reason appended) — in code, not by debate.
   **Required-structure check:** when the `DocSpec` carries a `structure`,
   `verify_required_structure()` checks that every required heading appears as
   a Markdown heading in the draft, in order. Headings are compared with the
   shared public `normalize_heading()` (case-, accent-, whitespace- and
   leading-numbering-insensitive, Markdown emphasis/closing `#`s stripped) —
   the controller uses the same rule, so the gate and the controller cannot
   disagree. A missing or out-of-order heading voids the verdict the same way.
   "Leading numbering" means: an Arabic section number (`2.`, `2.3`); a Roman
   numeral from 1 to 39 followed by `.`, `)`, `:`, ` -` or ` –` (`IV.`,
   `IV)`); the dot-dash after either (`1.-`, `IV.-`); or a leading dash. A
   Roman-looking word with no delimiter is never stripped (`Vida útil`, `Mix
   design`), and numerals above 39 are left alone (`C. Resultados`). Only the
   number is ignored — the heading text after it must still match, so the
   rule can excuse numbering but never a missing section. Not recognized:
   `Capítulo I: …`, `(IV) …`, an em dash.
5. **Pre-tool-call deny gate** — a guardrail (the OpenAI Agents SDK's
   `tool_input_guardrail`, or an equivalent wrapper around the tool
   dispatcher) runs **before** any tool executes and denies: (a) nested
   agent/task spawning (routing belongs to the controller) and (b) any tool
   touching `.env` or other secrets. This is the direct port of the reference's
   `blockNestedAgents` / `blockSensitiveFiles` hooks.
6. **Per-agent least privilege** — each agent gets only the tools and model
   tier in §5. The Reviewer and Judge cannot write; only the Researcher has web
   access; the Intake agent has no tools at all.
7. **Turn cap + usage accounting** — the Judge stage runs under an explicit
   `max_turns = 3` cap (as in the reference); the other stages are bounded by
   the loop caps in (1) rather than a per-stage turn cap (a per-stage
   `max_turns` stays configurable in `config.py`). Per-call token usage (and
   derived cost) is captured per stage for accounting.

## 7. The fixed rubric and the gate

The Judge scores against a **fixed, compiled-in rubric** (`core/rubric.py`) so
verdicts are comparable across runs. Six criteria, each scored 0–5 with a
passing threshold; **`approved` is true iff every criterion meets its
threshold**:

| id | Criterion | Pass ≥ |
|---|---|---|
| `grounding` | Grounding in sources (no fabricated/contradicted claims) | 4 / 5 |
| `references` | Complete, real APA 7th reference list; in-text ↔ entry parity | 4 / 5 |
| `scope` | Scope fidelity to the source-of-truth + all `DocSpec` requirements | 3 / 5 |
| `structure` | Follows the approved outline; coherent headings and transitions | 3 / 5 |
| `argument` | Claims developed with evidence, not merely asserted | 3 / 5 |
| `style` | Formal academic register, consistent citations | 3 / 5 |

**Hardening over the reference:** the reference gates on the Judge's own
top-level `approved` field (the Judge is prompt- and schema-bound to set it
true iff every criterion meets its threshold), with the quote check in §6.4 as
the only code-side override. This port additionally **recomputes** `approved`
in code as `all(score ≥ threshold)` from the per-criterion scores, so routing
never rests on the model's self-reported pass/fail — the same
distrust-the-model principle that motivates the quote verification. A verdict
must pass **both** the recomputed thresholds **and** the quote check to count as
an approval.

## 8. Structured output, the DocSpec, and formats

- **`DocSpec`** (`schemas/models.py`, Pydantic) is the input contract: `title`,
  `docType` (`"paper"` — the whole paper, option 1 | `"thesis-chapter"` — one
  chapter, option 2), `format` (`"docx"` | `"pptx"`), `language`,
  `chapter{number, title}` (required for `thesis-chapter`, optional for
  `paper`), `audience`, `targetWords`, `citationStyle`, `requirements[]`,
  `notes`, plus three optional fields filled mainly by `chat` mode:
  `structure: SectionSpec[]` (required sections in order; `SectionSpec =
  {heading, guidance, targetWords?}`), `rules: str[]` (deliverable rules the
  document must obey), `context: str` (free-text background). Validated at the
  CLI boundary (or at chat confirmation) before any pipeline model call.
- **`Outline`** = `{sections: OutlineSection[]}` with `OutlineSection =
  {heading, points[], targetWords}` — the Writer's structured outline, which
  drives one drafting call per section.
- **`IntakeTurn`** = `{message, isComplete, spec?: DocSpec}` — each Intake
  reply in `chat` mode; `isComplete = true` requires a `spec`.
- **`Review`** = `{approved: bool, feedback: str}`; **`Verdict`** =
  `{approved: bool, perCriterionScores: CriterionScore[], reasons: str[]}` where
  `CriterionScore = {criterionId, score, quotedJustification, comment}`.
- **Formats** (`adapters/formats/`): `render_to_format(markdown, spec,
  output_dir, name_hint?)` slugifies a filename and routes to a renderer.
  `prose.py` renders the Writer's Markdown subset (`#`/`##`/`###` headings,
  paragraphs, `-`/`*` bullets, `1.` numbered items, `**bold**`/`*italic*`) to
  `.docx` via `python-docx`. `slides.py` (`.pptx`) is a stub that raises until
  implemented (`python-pptx` later). Adding a format = new renderer module + a
  case in the switch.

## 9. Configuration and secrets

- Every path, model slug, timeout, and loop cap comes from `config.py`, read
  from env vars with safe defaults. Nothing else reads `os.environ`.
- The **only** secret is `OPENROUTER_API_KEY`, read in `config.py` with **no**
  default; the app fails loudly at startup if it is missing. Never log it, never
  commit it. `.env` is gitignored; `.env.example` documents variable names only.
- `data/output/` is gitignored (generated artifacts); the `data/` inputs a user
  supplies are theirs to manage.
