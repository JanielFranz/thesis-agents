# Implementation report — Feature 13 `paper_pipeline`

Status: `in_progress`, awaiting the reviewer. The feature has not been flipped to `done`.
Dependencies 9 `controller`, 11 `spec_v2` and 12 `structure_verify` are all `done`.

## Files touched (all within the feature's `paths`)

| File | Change |
|---|---|
| `src/thesis_agents/core/controller.py` | `create_mode` refactored into the per-section pipeline. Added heading/body helpers, outline planning (structure check, retry, substitution, fallback), assembly in code, per-section revision, docType-driven prompts with an obligations block, and `_verified_verdict` (quotes + thresholds + structure) used by both modes. `CreateResult` gained `outline` and `draft`. `run_agent`, `_run_structured`, `new_run_id` and tracing are unchanged. |
| `config.py` | New tunables `max_outline_retries` (env `MAX_OUTLINE_RETRIES`, default `2`) and `references_heading` (env `REFERENCES_HEADING`, default `"References"`). `config.py` is still the only `os.environ` reader. |
| `prompts/writer.md` | Rewritten around the four call contracts: outline JSON, section body only, references entries only, and per-section revision. It covers plain `###` sub-headings, the rules/required-sections obligations, and paper vs. one chapter. |
| `prompts/reviewer.md` | Whole paper vs. one chapter. Checks every rule and the required sections in order. Each feedback item must name its section (because revision is per section). |
| `prompts/judge.md` | Whole paper vs. one chapter. Rules count against `scope` and required sections against `structure`. Comments must name the section. Notes that the controller re-checks the required headings in code. |
| `tests/unit/test_controller.py` | Rewritten scripted client that serves per-call outputs and records every `(stage, prompt)`. The 8 legacy tests were adapted with their intent kept, and 25 new tests were added (33 collected). |

No other file was edited. `verify.py`, `schemas/*`, `test_verify.py` and `test_schemas.py` show in `git diff` only because of the uncommitted features 11 and 12. I did not touch them. `pyproject.toml` and `uv.lock` are unchanged (`git diff --quiet` succeeded), so there are no new dependencies.

## The new `create_mode` call sequence

One `run_id` comes from `new_run_id()`, called once. It is threaded through every `run_agent()` call.

```
researcher                                   1 call
writer_outline   -> _run_structured(Outline) 1 call (+ parse retries; + structure retries, see below)
writer_section   x N                         one call per non-reference outline section, in outline order
writer_references                            1 call (assembled body + research notes)
-- controller assembles: "# <title>" + "## <heading>\n\n<body>"... + reference section --
reviewer  <-> per-section revision round     cap MAX_REVIEW_PASSES (unchanged integer counter)
judge     <-> per-section revision round     cap MAX_JUDGE_RETRIES (unchanged integer counter)
render_to_format(draft)                      always; unapproved verdict recorded (no stdin)
```

A **revision round** happens after a Reviewer rejection (when the cap is not reached) or a Judge rejection (when the cap is not reached). It runs N `writer_revision` calls, one per non-reference section and in order. Each call gets:
- the spec
- the obligations block
- the research notes
- the full outline
- the current document (with the sections already revised in this round)
- the FULL feedback
- the section brief and its current body

The round then makes one new `writer_references` call and re-assembles the document in code. There is never a whole-document Writer call.

Counts, as proven by the tests:
- `writer_section`: N.
- `writer_revision`: N × (`(review passes - 1 if all rejected) + (judge passes - 1 if all rejected)`).
- `writer_references`: 1 + rounds.

The worst case for outline calls is (1 + `max_outline_retries`) × (1 + `DEFAULT_MAX_PARSE_RETRIES`), which is 9 with the defaults. It is bounded.

## Design choices

1. **The controller writes every heading line (review-12 carry-forward).**
   - The `# <title>` line uses `spec.title` with whitespace collapsed.
   - Each section line is a plain `## <heading>` from the outline.
   - The reference heading is the outline's reference section heading or `config.references_heading`.
   - Outline headings are made plain at parse time (`_plain_heading`): leading `#`s, a closing `#` sequence, and emphasis wrapping the whole heading (`**X**`, `__X__`, `*X*`, `_X_`) are stripped, and whitespace/newlines are collapsed.
   - Required headings that the controller substitutes are kept **verbatim** (whitespace collapsed only), so what the gate compares is exactly what the spec says.
2. **Writer body cleaning (`_clean_writer_body`).**
   - (a) A code fence that wraps the whole output is removed.
   - (b) A heading-like first line that repeats the controller's heading is dropped. This covers an ATX heading at any level, or a standalone first line such as `Introduction`, `**Results:**` or `References`. The comparison uses the gate's normalization, so `### 2. METHODOLOGY` repeating `Methodology` is dropped.
   - (c) Any remaining `#` or `##` line in a body is demoted to `###`. The title and section levels belong to the controller, so the structure gate sees exactly the controller-written section headings at those levels.
   - The smoke run found that a bare `References` line survived step (b) before standalone lines were handled. That is now covered and tested.
3. **Required structure (routing in code).**
   - The outline headings must **equal** the required headings in order, compared as `_normalize_heading(outline) == _normalize_heading(required)`. Extra or missing sections are a mismatch.
   - On a mismatch, a `## Correction required` block is fed back. It lists the required headings and the previous outline's headings in order. Up to `config.max_outline_retries` extra outline attempts are made.
   - If the outline still does not match, `_required_outline` substitutes one section per `SectionSpec`, in order:
     - When a Writer section matches a heading, its points are kept.
     - Otherwise the points are `[guidance]`, or empty if there is no guidance.
     - `targetWords` is `SectionSpec.targetWords` if set, then the Writer's figure, then `spec.targetWords // len(structure)`.
   - `SectionSpec.guidance` is also passed into the matching section's drafting brief.
   - If the outline cannot be parsed at all (after `_run_structured`'s bounded parse retry), the controller substitutes the required structure. With no structure, it falls back to a single section headed by `chapter.title` (thesis-chapter) or `spec.title` (paper), so the run still completes.
4. **Normalization is reused, not duplicated.** `controller.py` imports `_normalize_heading` from `core/verify.py`, with a comment explaining why. `verify.py` is outside this feature's `paths`, so I did not add a public alias. That makes this a cross-module import of a private name inside the same `core` package. See carry-forward 1.
5. **Reference section.**
   - An outline section whose normalized heading equals `config.references_heading` is never drafted by a section call. The same applies to one of `REFERENCE_SECTION_ALIASES` (`references`, `reference list`, `bibliography`, `works cited`).
   - That slot is filled by the references call at its position. Without such a section, the reference list is appended under `config.references_heading`.
   - This stops a required "References" or "Bibliography" section (common in university structures) from being written twice.
6. **Gate composition.**
   - `_verified_verdict(raw, draft, spec)` returns `verify_required_structure(verify_verdict_quotes(raw, draft), draft, spec)`, or the fail-safe unparsed verdict when `raw` is `None`.
   - `create_mode` and `review_mode` both route only on this result. `review_mode` therefore applies the structure check whenever the spec has a structure (it is a no-op otherwise) and still makes only the reviewer and judge calls.
7. **Prompts.**
   - `_document_description(spec)` drives all wording from `spec.docType`:
     - paper: `the complete paper "<title>" (the whole document: every section, not a single chapter)`
     - thesis chapter: `one thesis chapter, Chapter <n> "<chapter title>" of "<title>" (this chapter only, not the whole thesis)`, which falls back gracefully when `chapter is None`
   - No controller prompt still hard-codes "thesis chapter" for a paper. A test proves this.
   - `_obligations_block` adds `## Rules and required structure` plus an explicit "MUST obey every rule below … every required section … in this order" instruction (Writer wording vs. gate wording). It lists the numbered rules, the required sections with guidance and target words, and the context.
   - The block goes into every outline, section, references and revision Writer prompt, and into every Reviewer and Judge prompt. The spec JSON block is still included everywhere.
   - The system prompts stay in `prompts/`. There are no inline system prompts.
   - The outline prompt embeds `Outline.model_json_schema()`, so the contract is generated from code.
8. **Judge feedback for revision** (`_judge_feedback`) lists all verdict reasons (including the code-side voiding reasons) plus every criterion's `score/5 (pass >= t) — comment`.
9. **`CreateResult` additions.**
   - `outline: Outline` is the outline the document was drafted from, after any substitution.
   - `draft: str` is the final Markdown that was rendered.
   - The CLI only reads `approved` and `output_path` (`cli.py:229-231`), so it is unaffected.
10. **Logging.** New structured events: `outline_structure_mismatch`, `outline_structure_substituted`, `outline_fallback`, and `document_assembled` (lengths and counts only, no content). Every model call still emits exactly one `run_agent` line.

## Acceptance criteria → evidence

1. **Full document for `paper`; still works for `thesis-chapter`.**
   - Flow: Researcher → Outline JSON (validated, bounded retry) → one call per section (spec, outline, notes, written sections) → references call → assembly in code.
   - Evidence:
     - `test_create_mode_paper_drafts_one_call_per_section_then_references` checks the exact stage list, the heading order in the draft and in the rendered `.docx`, and that the references are at the end.
     - `test_create_mode_section_calls_get_outline_notes_and_written_sections` checks that every section prompt has the spec JSON, the notes and the full outline, plus exactly the already-written bodies; the references prompt has every body and the notes.
     - `test_create_mode_legacy_thesis_chapter_flow`.
2. **Structure mismatch.** It is fed back, retried within the bound, then substituted while keeping the Writer's points.
   - `test_create_mode_outline_ignoring_structure_is_retried_then_substituted[0|1|2]` checks the outline call count is 1 + cap, the correction text, the substituted headings, kept points, guidance, `targetWords` and the draft headings.
   - `test_create_mode_outline_corrected_on_retry_is_used`.
   - `test_create_mode_unparseable_outline_substitutes_required_structure`.
3. **Per-section revision.** Caps are unchanged. A final rejection still renders, records the verdict, and never reads stdin.
   - `test_create_mode_per_section_revision_respects_caps[2-2|3-1|1-3]` checks:
     - section calls == 3
     - revision calls == 3 × rounds
     - references calls == 1 + rounds
     - no `writer_draft`
     - revision order equals the outline order each round
     - each call carries its section's current body and the full Reviewer or Judge feedback
   - `test_create_mode_revision_reassembles_revised_sections_and_references`.
   - `test_create_mode_judge_cap_completes_unapproved` patches `builtins.input` to raise.
4. **Rules, structure and context reach the Writer, Reviewer and Judge with an explicit instruction; prompt files updated.**
   - `test_create_mode_rules_structure_context_reach_writer_reviewer_judge` asserts the text in every stage.
   - `test_create_mode_prompt_wording_follows_doc_type[paper|chapter]`.
   - `test_create_mode_thesis_chapter_without_structure_has_no_obligations_block`.
5. **Every Judge verdict passes quotes, thresholds and structure; `review_mode` applies the structure check.**
   - `test_verified_verdict_voids_draft_missing_required_heading`.
   - `test_review_mode_voids_verdict_when_required_heading_missing`.
   - `test_create_mode_verify_gate_overrides_model_self_report`.
   - `test_create_mode_judge_cap_completes_unapproved` (thresholds).
   - `test_verified_verdict_unparsed_judge_output_is_not_approved`.
6. **One `run_id`; new tunables in `config.py` with env overrides.**
   - `test_create_mode_threads_one_shared_run_id`: one `run_agent` line per client call (including revisions), all with the same `run_id`.
   - `test_load_config_outline_and_references_tunables`.
   - `test_load_config_rejects_non_integer_outline_retries`.
   - `test_create_mode_uses_configured_references_heading`.
7. **Unit tests, all mocked.**
   - 3 sections → 3 section calls + 1 references call, with headings in order.
   - Per-section revision bounded by the caps.
   - Structure retry and replacement.
   - Missing heading not approved.
   - Legacy flow, shared `run_id`, unapproved-after-cap, and fabricated quote.
   - `review_mode` has no Writer: `test_review_mode_produces_report_without_writer` and `test_review_mode_voids_verdict_when_required_heading_missing` both assert `stages == ["reviewer","judge"]`.
8. **Ruff and `init.sh` green.** See below.

## Tests (`tests/unit/test_controller.py`, 33 collected)

Legacy, adapted to the new call sequence with the same intent:
- `test_create_mode_legacy_thesis_chapter_flow` (new explicit legacy check)
- `test_create_mode_honors_review_cap`: `writer_revision` is now 3 × (cap − 1), plus references + 1
- `test_create_mode_judge_cap_completes_unapproved`
- `test_create_mode_threads_one_shared_run_id`
- `test_create_mode_verify_gate_overrides_model_self_report`
- `test_create_mode_approves_on_clean_verdict`
- `test_create_mode_reviewer_parse_failure_fails_safe`
- `test_review_mode_produces_report_without_writer`

New:
- `test_create_mode_paper_drafts_one_call_per_section_then_references`
- `test_create_mode_section_calls_get_outline_notes_and_written_sections`
- `test_create_mode_controller_writes_plain_heading_lines`
- `test_create_mode_per_section_revision_respects_caps[2-2]`, `[3-1]`, `[1-3]`
- `test_create_mode_revision_reassembles_revised_sections_and_references`
- `test_create_mode_outline_ignoring_structure_is_retried_then_substituted[0]`, `[1]`, `[2]`
- `test_create_mode_outline_corrected_on_retry_is_used`
- `test_create_mode_unparseable_outline_substitutes_required_structure`
- `test_create_mode_unparseable_outline_without_structure_falls_back`
- `test_create_mode_required_reference_section_is_filled_by_references_call[References]`, `[Bibliography]`
- `test_verified_verdict_voids_draft_missing_required_heading`
- `test_verified_verdict_unparsed_judge_output_is_not_approved`
- `test_review_mode_voids_verdict_when_required_heading_missing`
- `test_create_mode_rules_structure_context_reach_writer_reviewer_judge`
- `test_create_mode_prompt_wording_follows_doc_type[paper]`, `[chapter]`
- `test_create_mode_thesis_chapter_without_structure_has_no_obligations_block`
- `test_load_config_outline_and_references_tunables`
- `test_load_config_rejects_non_integer_outline_retries`
- `test_create_mode_uses_configured_references_heading`

## Verification evidence (all through `uv`)

```
$ uv run ruff check .
All checks passed!
$ uv run ruff format --check .
29 files already formatted
$ bash init.sh
[OK]   feature_list.json valid (15 features, 12 done, 1 in progress)
172 passed in 2.23s
[OK]   Unit tests passed (integration tests excluded; ...)
[OK]   Environment ready. You can start working.        (rc=0)
$ env -u OPENROUTER_API_KEY uv run pytest tests -q -m "not integration"
172 passed in 2.32s
```

The test count went from a baseline of 146 to 172: the 7 old controller tests were replaced by 33.

**Mutation sanity check.** I ran a scratch script that injects one bug at a time into `controller.py`, runs `test_controller.py`, and then restores the file. `diff` confirmed the restore. All 13 mutations were caught:
- no repeated-heading strip (×2 variants)
- no standalone-line strip
- no `#`/`##` demotion
- no structure gate in `_verified_verdict`
- no outline correction feedback
- no substitution
- revise only the first section
- references not regenerated
- no obligations block for the Reviewer
- Writer points dropped on substitution
- no already-written sections in prompts
- outline headings not made plain

**Offline smoke** (a scripted client driving the real `create_mode`, `render_to_format` and `python-docx`; no network). The input was a paper with 4 required sections and 1 rule, where the first outline was mismatched:

```
{"event": "outline_structure_mismatch", ..., "attempt": 1, "max_attempts": 3}
stage counts: {'researcher': 1, 'writer_outline': 2, 'writer_section': 4, 'writer_references': 2,
               'reviewer': 2, 'writer_revision': 4, 'judge': 1}
approved: True | review_passes: 2 | judge_passes: 1
outline: ['1. Introduction', '2. Methods', '3. Results', '4. Conclusion']
docx headings: [('Heading 1','Smoke Paper'), ('Heading 2','1. Introduction'), ('Heading 3','Detail'),
  ('Heading 2','2. Methods'), ('Heading 3','Detail'), ('Heading 2','3. Results'), ('Heading 3','Detail'),
  ('Heading 2','4. Conclusion'), ('Heading 3','Detail'), ('Heading 2','References')]
last paragraphs: [('Heading 2','References'), ('Normal','Doe, J. (2024). Evaluation per APA seventh edition')]
```

No real-model integration test was run. The acceptance criteria do not require one, and the model slugs are still unverified.

## Carry-forwards and known limitations (non-blocking)

1. **Private import.** `_normalize_heading` is imported from `core/verify.py` to avoid duplicating it. A later feature that owns `verify.py` could expose a public `normalize_heading` alias and switch this import.
2. **`.env.example` is outside these paths.** It should document `MAX_OUTLINE_RETRIES=2` and `REFERENCES_HEADING=References`. The file says "Document every variable here". This is a leader-editable docs/config file.
3. **CLI help text** (`entrypoints/cli.py:139`) still says "Generate a thesis chapter". That belongs to feature 15.
4. **Reference-section detection** uses the configured heading plus a small set of English aliases. A required "Bibliografía" is only detected if `REFERENCES_HEADING` is set to it. Otherwise it is drafted as a normal section and a second reference section is appended.
5. **Revision cost.** Each revision call includes the full current document as context. Input tokens per round grow with N sections × document length. Output per call stays bounded to one section, which is the point of this feature.
6. **Fail-safe feedback triggers revision.** As in the legacy behavior, an unparseable Reviewer or Judge output still triggers a revision round using the fail-safe text as feedback.
7. **Code fences.** The review-12 caveat about headings inside fences still holds for `###` lines inside fenced code. `#`/`##` lines inside bodies are now demoted, so they can no longer pose as section headings.
8. **Title source.** `# <title>` uses `spec.title` for both doc types, as specified. A thesis chapter's H1 is the spec title, not "Chapter N".
