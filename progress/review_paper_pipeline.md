APPROVED

# Review — feature 13 paper_pipeline
**Verdict:** APPROVED

I checked this against the real diff (`git diff` on the feature's paths) and the code, not only against
`progress/impl_paper_pipeline.md`. I ran every command below myself through `uv run` / `bash init.sh`.
Dependencies 9 `controller`, 11 `spec_v2` and 12 `structure_verify` are all `done`. Feature 13 is the only
`in_progress` feature.

## Checks run (uv only)
- `uv run ruff check .` → `All checks passed!` (rc 0)
- `uv run ruff format --check .` → `29 files already formatted` (rc 0)
- `bash init.sh` → rc 0: `15 features, 12 done, 1 in progress`, `172 passed`, `[OK] Environment ready`.
  The shell had no `OPENROUTER_API_KEY`, so the suite is green without the secret.
- **Runtime mutation probe.** A pytest plugin in the scratch dir monkeypatches `controller` in memory, so no
  repository file is touched. All 10 mutations were caught by `tests/unit/test_controller.py`. The unmutated
  baseline is 33/33.

  | Mutation | Tests failed |
  |---|---|
  | structure gate removed from `_verified_verdict` | 2 |
  | only the first section revised | 5 |
  | `_structure_mismatch` always `None` | 4 |
  | gate obligations block dropped | 2 |
  | no body cleaning | 3 |
  | no already-written sections | 1 |
  | Writer points dropped on substitution | 3 |
  | stale (non-regenerated) references | 1 |
  | single whole-document revision call | 6 |
  | outline headings not made plain | 1 |

- **Robustness probe.** A scratch script (`probe.py`) drove the real `create_mode`/`review_mode` with a scripted client and the real `.docx`
  renderer. The results are under "Probes" below.

## Scope / diff check
- **Feature 13 edits.** Files modified after the feature-12 review are:
  - `src/thesis_agents/core/controller.py`, `config.py`
  - `prompts/{writer,reviewer,judge}.md`, `tests/unit/test_controller.py`
  - `progress/current.md`, `progress/impl_paper_pipeline.md`
  - `feature_list.json` (leader status flips only: 12 → done, 13 → in_progress)

  All are in the feature's `paths`.
- **Files that only show in the diff.** `verify.py` (mtime 14:12, before review 12 at 14:16), `schemas/*`,
  `test_verify.py` and `test_schemas.py` appear in `git diff` only because the approved features 11/12 are not
  committed yet. `agents.py`, `entrypoints/`, `adapters/`, `tests/conftest.py` and `test_config.py` have no diff.
- **Dependencies.** `pyproject.toml`/`uv.lock` are unchanged (`git diff --quiet` rc 0).

## Acceptance criteria
1. "create_mode generates the FULL document for 'paper' … and still works for 'thesis-chapter'. Flow: Researcher → Writer(outline as structured Outline JSON … bounded retry) → ONE SECTION PER CALL … → references as a separate call → assembly IN CODE" → **met**.
   - **Trace in code:**
     - `create_mode` (`controller.py:1199-1340`) runs the researcher (`:1229`).
     - `_plan_outline` (`:1051-1105`) uses `_run_structured(schema=Outline)`, with a bounded parse retry (`DEFAULT_MAX_PARSE_RETRIES`).
     - `_draft_sections` (`:1117-1131`) makes one `writer_section` call per non-reference section, in order. Each prompt carries the spec JSON, the obligations, the notes, the full outline and the already-written sections (`_section_prompt` `:847-862`).
     - `_write_references` (`:1134-1148`) makes one call from `_assemble_body` + notes.
     - `_assemble_document` (`:570-592`) writes `# <title>` and each `## <heading>` in code.
   - **Tests assert concrete call counts:**
     - `test_create_mode_paper_drafts_one_call_per_section_then_references` (`test_controller.py:480`) checks the exact 8-stage list, the `## ` heading order in the draft AND the rendered `.docx`, and references last.
     - `..._section_calls_get_outline_notes_and_written_sections` (`:519`) checks that exactly the earlier bodies are present.
     - `..._legacy_thesis_chapter_flow` (`:295`).
   - **Probe:** a paper spec with `chapter=None` (both a normal run and an unparseable-outline fallback) completes. No prompt contains "thesis chapter", and the spec block emits `"chapter": null`.
2. "If spec.structure is non-empty, outline headings must equal the required headings in order (same normalization as verify_required_structure); mismatch fed back, retried (bounded), then substituted keeping the Writer's points" → **met**.
   - `_structure_mismatch` (`:616-640`) compares `_normalize_heading` lists for equality. That is the gate's own function, imported at `:86-90`, not re-implemented.
   - A `## Correction required` block lists the required headings and the previous headings.
   - The loop is bounded by `1 + max(0, config.max_outline_retries)` (`:1064`). A probe with `-3` gave exactly 1 outline call.
   - `_required_outline` (`:643-672`) substitutes one section per `SectionSpec`, pops matched Writer sections (duplicate-safe), and keeps their points.
   - **Consistency with the gate:** outline headings are made plain before comparison, and the controller writes exactly `## <that plain heading>`. So `normalize(outline) == normalize(required)` implies `verify_required_structure` finds the heading.
   - **Tests:**
     - `..._outline_ignoring_structure_is_retried_then_substituted[0|1|2]` (`:680`) checks the call count `1+cap`, the correction text, the substituted headings, kept points, guidance, `targetWords` and draft headings.
     - `..._outline_corrected_on_retry_is_used` (`:739`).
     - `..._unparseable_outline_substitutes_required_structure` (`:768`).
   - **Probe:** an outline `[Introduction, Introduction, Results]` vs a required `[Introduction, Results]` gives 3 outline calls, then the substituted `[Introduction, Results]` with the first match's points kept.
3. "Revision is per section, never a whole-document rewrite … references regenerated … caps unchanged; final Judge rejection still completes, renders, records the unapproved verdict — unattended, no stdin" → **met**.
   - **Per-section revision:**
     - `_revise_sections` (`:1151-1179`) makes one `writer_revision` call per non-reference section. Each call gets the full feedback, the current document and the section's current body.
     - The `revise` closure (`:1254-1264`) regenerates references and re-assembles.
     - There is no `writer_draft` stage and no whole-document Writer path anywhere.
   - **Caps:** the integer-counter loops `:1266-1284` / `:1286-1304` are structurally unchanged.
   - **Unapproved completion:** `render_to_format` always runs (`:1319`), and the unapproved verdict is returned in `CreateResult`.
   - **No stdin:** `grep` for `input(`/`sys.stdin` in `core/` finds nothing.
   - **Tests:**
     - `..._per_section_revision_respects_caps[2-2|3-1|1-3]` (`:593`) checks: section calls == 3; revision == 3×rounds; references == 1+rounds; revision order == outline order each round; each call's current body; Reviewer vs Judge feedback.
     - `..._revision_reassembles_revised_sections_and_references` (`:635`).
     - `..._judge_cap_completes_unapproved` (`:349`) patches `builtins.input` to raise.
   - **Probe:** garbage Reviewer + Judge output stays bounded (reviewer 6 = 2 passes × 3 parse attempts, judge 6, revision 6), and the run renders.
4. "spec.rules, spec.structure and spec.context reach the Writer, Reviewer and Judge prompts (spec JSON + explicit instruction); prompts/ updated — no inline system prompts" → **met**.
   - `_obligations_block` (`:735-759`) is added with `_WRITER_OBLIGATION` to every outline, section, references and revision prompt, and with `_GATE_OBLIGATION` to the Reviewer and Judge prompts. The spec JSON block is kept everywhere.
   - `_document_description` (`:709-723`) is driven by docType and tolerates `chapter=None`.
   - The system prompts remain in `prompts/` and their diffs are coherent with the code. The controller only adds per-call user-message text.
   - **Tests:** `..._rules_structure_context_reach_writer_reviewer_judge` (`:894`), which covers all 6 Writer/gate stages; `..._prompt_wording_follows_doc_type[paper|chapter]` (`:947`); `..._thesis_chapter_without_structure_has_no_obligations_block` (`:962`).
5. "Every Judge verdict passes BOTH verify_verdict_quotes() AND verify_required_structure() (plus recomputed thresholds); review_mode also applies verify_required_structure()" → **met**.
   - `_verified_verdict` (`:1009-1020`) is the only verdict both modes route on (`:1301`, `:1387`). An unparseable verdict fails safe.
   - **Tests:**
     - `test_verified_verdict_voids_draft_missing_required_heading` (`:844`) checks the exact reasons, and that a complete draft passes.
     - `test_review_mode_voids_verdict_when_required_heading_missing` (`:869`) checks `stages == ["reviewer","judge"]`.
     - `..._verify_gate_overrides_model_self_report` (`:410`).
     - `..._judge_cap_completes_unapproved` (thresholds).
   - **Probe:** `review_mode` with `### 1. Introduction` / `## 2. Conclusion` satisfies the structure gate.
6. "One run_id per run threaded through every run_agent() call; new tunables in config.py with env overrides and safe defaults" → **met**.
   - `new_run_id()` is called once (`:1226`) and carried in `_CreateRun.run_id`.
   - `test_create_mode_threads_one_shared_run_id` (`:377`) asserts one `run_agent` log line per client call, including revisions, all with the same id.
   - `config.py:55,60,123,126,261-264` add `max_outline_retries` (default 2, `_env_int`, rejects non-integers) and `references_heading` (default "References", `_env_str`, empty falls back to the default).
   - `config.py` is still the only `os.environ` reader: `grep` finds no reader in `src/`, only `cli.py`'s pre-existing `.env` *writer*.
   - **Tests:** `test_load_config_outline_and_references_tunables` (`:978`), `..._rejects_non_integer_outline_retries` (`:993`), `..._uses_configured_references_heading` (`:1002`).
7. "Unit tests (all mocked) assert: 3-section paper → exactly 3 section calls + 1 references call, headings in order; per-section revision one call per section per rejection, caps not exceeded; ignored structure retried then replaced; missing-heading verdict not approved; legacy flow, shared run_id, unapproved-after-cap, fabricated quote; review_mode never calls the Writer" → **met**.
   - Each item maps to the tests cited in 1–6. The 7 legacy tests are all kept, with the same names and the same intent (compared with `git show HEAD:tests/unit/test_controller.py`).
   - `honors_review_cap` was adapted to `writer_revision == 3 × (cap-1)` and `references == 1 + rounds`.
   - `judge_cap_completes_unapproved` and `threads_one_shared_run_id` were strengthened.
   - The client is a scripted fake with no network.
8. "uv run ruff check . clean; bash init.sh green" → **met** (see "Checks run" above).

## Carry-forwards from reviews 11/12
- **Controller writes plain `## <heading>` lines:** done. `_plain_heading` (`:421-444`) strips ATX marks, closing hashes and wrapping emphasis from *outline* headings.
- **Writer body repeating its heading is stripped:** done. `_clean_writer_body` (`:514-534`) handles a fence-wrapped output, ATX or standalone repeats, and demotes `#`/`##` to `###`.
  - **Probe:** bodies starting `## Introduction`, `# Methodology` and `### Results ###` each lose the repeat, and the draft contains the heading once.
  - **Probe:** revision outputs that repeat the heading are also stripped.
- **`spec.chapter` may be None:** handled in `_document_description` and `_fallback_outline`.
- **"thesis chapter" wording for papers:** removed from the paper path, and a test proves it. CLI help text remains (feature 15).

## Probes (scratch script, real create_mode + renderer, scripted client)
- **Duplicate outline headings, no structure.** 3 section calls, and both `## Introduction` sections are kept. With structure, substitution handles it (above).
- **Body begins with `## <same heading>`.** Stripped (above).
- **Empty / whitespace-only / heading-only section bodies and an empty reference list.** The draft is `## Introduction\n\n## Methodology…` with empty sections. The run does not crash, the gates reject, a revision round runs, and the output renders. There is no code-side re-request of an empty body (observation 4).
- **Paper with `chapter=None`.** Works. On a total outline-parse failure, the fallback section heading is `spec.title`, so the draft has `# Paper Title` followed by `## Paper Title` (observation 5).

## Checkpoints
- **C1: [x]** All harness files and the 3 rules exist. `bash init.sh` rc 0.
- **C2: [x]**
  - Exactly one `in_progress` feature (13), and its `depends_on` [9, 11, 12] are all `done`.
  - All `done` features' tests pass (172 green).
  - `progress/current.md` describes the active session, but still carries stale 2026-07-13 sections (leader cleanup at close, non-blocking).
- **C3: [x]**
  - **Layering:** `controller.py` imports `config`, `adapters`, `agents`, `core.rubric`/`core.verify` and `schemas`, with no `entrypoints`.
  - **Typed data:** typed models across boundaries (`Outline`, `Verdict`, `Review`, `CreateResult` gained typed `outline`/`draft`).
  - **No hard-coded config:** no paths, hosts, model names or secrets. The new tunables come from config.
  - **Dependencies:** no new deps.
  - **Hygiene:** no `print(`/TODO in the changed files. Structured JSON log events carry lengths/counts only.
  - One cross-module private import (`_normalize_heading`, observation 1) is a deliberate anti-drift choice and does not break layering.
- **C4: [x]**
  - `tests/unit/test_controller.py` mirrors the module, with 33 items asserting exact stage lists, call counts, prompt contents, headings (draft + `.docx`) and verdict reasons.
  - Externals are mocked, and files go to `tmp_path`.
  - The mutation probe confirms the assertions bite.
- **C5: [x]**
  - **Untracked files:** only `progress/impl_*.md`/`review_*.md` and the pre-existing user content `project.md` / `state-of-the-art-sources.md`. Caches are gitignored.
  - **Feature status:** feature 13 is correctly still `in_progress` pending this review.
  - **Session-close items for the leader:** add the `progress/history.md` entry (the last one is 2026-07-13), and document the new env vars (observation 2).

## Required Changes
None.

## Non-blocking observations (recommended follow-ups)
1. **Private import** of `verify._normalize_heading` (`controller.py:86-90`). Expose a public `normalize_heading` in `verify.py` in a later feature that owns that file.
2. **`.env.example`** does not list `MAX_OUTLINE_RETRIES` / `REFERENCES_HEADING` (outside this feature's paths; leader-editable).
3. **Non-English reference sections are not detected.**
   - **Probe:** required structure `[Introducción, Referencias]` with the default config.
   - **Result:** a section call drafts the "Referencias" body (while being told "do not write a reference list"), and a second `## References` list is appended. The draft headings are `[…, ## Referencias, ## References]`.
   - Only `REFERENCES_HEADING` or the English `REFERENCE_SECTION_ALIASES` (`:123-125`) are recognized. `Referencias bibliográficas` would also miss.
   - This is likely for chat-mode specs built from (e.g. Peruvian) university rules.
   - **Suggested fix (feature 14/15 or a follow-up):** use multilingual aliases, an explicit reference-section marker on `SectionSpec`, or derive the heading from `spec.language`.
   - A related case (probe): an outline with both `References` and `Bibliography` drafts the second one as a normal section.
4. **No code-side guard for an empty section body.** A Writer that returns nothing leaves a bare `## Heading`. The gates catch it, but a cheap bounded re-request would save a whole revision round.
5. **Fallback heading duplicates the title.** On a total outline-parse failure with no structure, a paper's single fallback section is headed with `spec.title`, so `# T` is followed by `## T`. `FALLBACK_SECTION_HEADING` would read better for papers.
6. **Required headings that carry Markdown noise are kept verbatim.**
   - **Probe:** spec headings `**Methods**` and `## Results`.
   - **Effects:** every outline attempt mismatches (bounded, wasted calls), and the controller then writes `## **Methods**` and `## ## Results`. The rendered Word headings show the literal `**` / `##`.
   - The gate still passes, because both sides are unplain, so this is consistent with the approved verify.
   - **Fix:** plain-ify `SectionSpec.heading` at the spec boundary (intake/CLI), or in both the controller and `verify`, together.
7. **Demotion also hits `#` lines inside fenced code blocks.** `_clean_writer_body` turns `# comment` into `### comment` and drops the indentation. This is moot today because `prose.py` has no fence support and the Writer subset excludes fences. Revisit if code blocks are ever rendered.
8. **Env-sensitive tests.** The `config` fixture (`test_controller.py:286-289`) inherits the shell env. With `REFERENCES_HEADING=Bib` exported, 9 tests fail, and with `MAX_OUTLINE_RETRIES=7`, 1 test fails. The suite is green in the defined environment, and the pre-existing `test_config.py` default tests have the same weakness. Pinning `references_heading` / `max_outline_retries` in the fixture (and `monkeypatch.delenv` in the defaults test) would make it hermetic.
9. **Config tests location.** The config tunable tests live in `test_controller.py` rather than `test_config.py`, because of the feature's `paths`. Consider moving them when `test_config.py` is next in scope.
