# Implementation report — feature 16 `pipeline_hardening`

Status: implemented, awaiting the reviewer. Not marked `done`.

The feature covers observations 1–6 and 8 from `progress/review_paper_pipeline.md`. It depends on 12 and 13, which are both `done`.

## Files touched (all are in the feature's `paths`)

| File | Change |
|---|---|
| `src/thesis_agents/schemas/models.py` | Adds a public `plain_heading()`, a validation-only normaliser. `PlainHeading` = `StringConstraints(min_length=1, pattern=\S)` + `AfterValidator`. It is applied to `SectionSpec.heading` and `OutlineSection.heading`. `NonBlankStr` is removed because it is now unused. |
| `src/thesis_agents/core/verify.py` | Adds a public `normalize_heading()`, which now also folds accents (`_fold_accents`: NFKD, combining marks dropped). `_normalize_heading` stays as an alias. Docstrings updated. |
| `src/thesis_agents/core/controller.py` | Multilingual reference detection, language- or env-derived appended heading, exact required headings, a single reference section, the empty-body guard and the paper fallback heading. It imports the public `normalize_heading` and `plain_heading`. Its private `_plain_heading` / `_plain_outline` duplicates are removed. |
| `config.py` | New `DEFAULT_REFERENCES_HEADING_ES`, `DEFAULT_MAX_EMPTY_SECTION_RETRIES`, `REFERENCES_HEADING_ENV` and `CONFIG_ENV_VARS`. New `_env_optional_str`. `AppConfig.references_heading: str \| None` (`None` = not explicitly set). New `AppConfig.max_empty_section_retries`. |
| `.env.example` | Documents every variable `config.py` reads (27 names). Each line is commented out and shows its default. The secret has no value. |
| `tests/conftest.py` | `_isolate_env` deletes every name in `CONFIG_ENV_VARS`, then injects the dummy key. |
| `tests/unit/test_config.py` | 7 → 18 tests. The config tunable tests moved here from `test_controller.py` (observation 9). Adds env-contract tests and the nested hermeticity test. |
| `tests/unit/test_controller.py` | 33 → 73 test items. The `config` fixture pins every tunable. One feature-13 test was updated on purpose (see D3). |
| `tests/unit/test_schemas.py` | +28 items for plain headings. |
| `tests/unit/test_verify.py` | 27 → 39 items for `normalize_heading` and accent folding. |

There are no new dependencies (`unicodedata` is stdlib). I did not change any prompt file, `architecture.md` or `feature_list.json`.

## Design decisions

**D1 — Accent folding lives in `normalize_heading` itself.** This is deliberate and documented in its docstring.
- The acceptance criterion asks for reference headings to be compared "case- and accent-insensitively via the shared heading normalization". So the shared rule folds accents, and there is one rule for the structure gate and the controller:
  - the outline ↔ `spec.structure` match;
  - reference detection;
  - `_required_outline`.
- **Why:** Spanish headings very often lose their accents, especially in upper case (`INTRODUCCION`). A missing accent is not a missing section, so before this change the gate wrongly voided such review-mode documents.
- **Scope of folding:** every combining mark is folded, including the tilde on ñ (`Diseño` → `diseno`). NFKD also folds compatibility forms (`ﬁ` → `fi`).
- **The quote check is still accent-sensitive.** `_normalize` is unchanged, quotes must stay verbatim, and a test proves it.
- **Follow-up for the leader:** `architecture.md` §6.4 says the check is "case/numbering-insensitive". It should now say case/accent/numbering. That file is outside my paths.

**D2 — Plain headings at the boundary.** `plain_heading` lives in `schemas/models.py` because schemas cannot import from core.
- **Why the controller reuses it:** the controller applies the same function to free-text Writer output (the leading-line repeat check, `_same_heading`, the env heading). That way the boundary and the controller can never strip differently. This is the same anti-drift reasoning used for `normalize_heading`.
- **What it does**, repeated until stable:
  - collapses whitespace runs, including newlines, to one line;
  - removes a CommonMark ATX opening run (`#…` followed by a space or the end);
  - removes a closing run (a space, then `#…` at the end);
  - removes one emphasis pair `**`/`__`/`*`/`_` that wraps the whole heading, but not when the marker also occurs inside (`**a** and **b**` is kept).
  - A heading made only of markup (`**`, `##`, `*`, `___`) becomes `""`, which raises a `ValidationError`.
- **What it keeps:** `#MeToo` and `C#`, because those are not ATX markers in CommonMark.

**D3 — A matching outline is re-headed with the spec's exact headings** (`_with_required_headings`).
- Because the shared rule now ignores accents, a Writer variant such as `Metodologia` would otherwise replace the mandated `Metodología`.
- Acceptance 1 also requires the reference list under "THAT section's exact heading".
- The Writer's points and word targets are kept.
- **Behaviour change to an approved feature-13 test:** in `test_create_mode_outline_corrected_on_retry_is_used`, the draft now shows `## Introduction` / `## Methodology` / `## Results` instead of the Writer's `1. Introduction` / `2. METHODOLOGY`. The test now also asserts that the corrected outline's points are used.

**D4 — Reference detection.**
- The detection key is `normalize_heading(plain_heading(h))`, minus a leading enumerator that normalisation leaves behind (`5)`, Roman `VI.` / `VI)`) and minus trailing `:` / `.`.
- `REFERENCE_SECTION_NAMES` covers the acceptance list plus a few safe variants:
  - English: References, Reference List, List of References, Bibliography, Works Cited, Literature Cited.
  - Spanish: Referencias, Referencias bibliográficas, Lista de referencias, Bibliografía, Bibliografía consultada, Obras citadas, Fuentes bibliográficas.
  - Portuguese "Referências" also matches, thanks to accent folding.
- **Exact matching only, never containment.** A literature review titled "Revisión de la bibliografía" must not be taken for the reference list.
- An explicit `REFERENCES_HEADING` is also recognised as a reference section. That is the escape hatch for unusual names such as "Fuentes de información".
- **Edge case not handled:** Roman numerals without a dot (`VI Referencias`).

**D5 — Exactly one reference list.**
- **With a required structure:** the first reference-type section is the slot. It is never drafted, and the list fills it under its exact heading and at its position.
- **Without a structure:** reference-type sections after the first are dropped from the Writer's outline (`_single_reference_section`). This covers the review's "References + Bibliography" probe.
- `_clean_references` drops a leading reference heading in any listed language. It demotes any other `#`/`##` line to `###`.
- **Edge case left open:** a structure that *requires* two reference-type sections keeps the second one (the gate requires it), and it is drafted as a body section.

**D6 — Appended heading.**
- `config.references_heading` is `None` unless `REFERENCES_HEADING` is set to a non-blank value. `_env_optional_str` is what lets config tell "explicitly set" apart from "default", and `config.py` is still the only `os.environ` reader.
- An explicit value always wins (it is made plain).
- Otherwise `spec.language` decides. The first token is taken after case/accent folding and a split on `- _ ( ) , ; /` and whitespace. If it is in {es, spa, spanish, espanol, castellano, castilian}, the heading is "Referencias"; anything else gets "References".
- So `es`, `es-PE`, `ES_pe`, `Spanish`, `español` and `Español (Perú)` give "Referencias", while `Estonian` and `pt-BR` give "References".

**D7 — Empty-section guard** (`_CreateRun.write_section_body`).
- A body that is empty after cleaning (empty, whitespace only, or just a repeat of the heading) is re-sent as the same prompt plus a short `## Correction required` note.
- **Cap:** `config.max_empty_section_retries` (env `MAX_EMPTY_SECTION_RETRIES`, default 1, negative counts as 0).
- **Section drafts:** still empty after the cap → accepted as a bare section, and the gates judge it.
- **Revisions:** still empty after the cap → the section keeps its current body instead of being erased. This is a deliberate refinement of "accepted": the revision prompt already asks for the unchanged body when no feedback applies, and an empty answer must never wipe a section.
- The review and judge caps are unaffected (tests assert the reviewer and judge counts).

**D8 — Fallback outline.** A paper always uses `FALLBACK_SECTION_HEADING` ("Main text"), even when the paper spec carries a chapter. A thesis chapter keeps its plain chapter title, as covered by the existing test.

**D9 — Hermetic tests.**
- `config.CONFIG_ENV_VARS` lists every env name `load_config` reads.
  - A recording-environ test proves the list is exactly what `load_config` reads.
  - A second test proves `.env.example` documents all of them.
- The conftest clears all of them.
- The controller `config` fixture also pins `max_review_passes`, `max_judge_retries`, `max_outline_retries`, `max_empty_section_retries` and `references_heading=None`.
- `test_suite_passes_with_tunables_exported_in_the_shell` re-runs the unit suite as `sys.executable -m pytest` with non-default tunables exported. It deselects itself, uses its own `--basetemp` and `-p no:cacheprovider`, and makes no network call.
- **Probe:** with `--noconftest` and the tunables exported, only the 2 config-default tests fail; the controller tests hold thanks to the fixture pins.

## Tests (concrete assertions, model client mocked, no network)

### `test_controller.py`

**Acceptance scenario** — `test_create_mode_spanish_structure_referencias_filled_by_references_call[paper|thesis-chapter]`:
- Structure `[Introducción, Metodología, Referencias]`, language `es-PE`.
- The stage list is exactly researcher, outline, section ×2, references, reviewer, judge.
- The section briefs are only Introducción and Metodología.
- Draft headings are exactly `[# Paper Title, ## Introducción, ## Metodología, ## Referencias]`, and the `.docx` headings match.
- The APA list appears once, with no `## References`.
- The Writer's own leading "## Referencias bibliográficas" is dropped.
- `verify_required_structure` adds no reason, and the result is approved.

**Reference recognition and appended heading:**
- `..._recognizes_multilingual_reference_section[9 headings]`: Referencias bibliográficas, BIBLIOGRAFÍA, Bibliografia, Obras citadas, Works Cited, Reference List, Referências, `VI. Referencias bibliográficas`, `5) REFERENCIAS:`. Each gives 2 section calls, 1 references call, the exact heading last and one list.
- `..._writer_heading_variants_get_the_exact_required_headings`: `1. INTRODUCCION`, `Metodologia` and `referencias bibliograficas` match on the first attempt, and the spec's exact headings are written.
- `..._substituted_spanish_structure_keeps_reference_slot`.
- `..._appended_reference_heading_follows_language[12 languages]`.
- `..._explicit_references_heading_env_wins[es-PE|en]`: `monkeypatch.setenv` + `load_config()` → `## Bibliografía consultada`.
- `..._required_reference_section_beats_env_heading`.
- `..._free_outline_keeps_a_single_reference_section`.

**Plain headings:**
- `..._required_headings_with_markdown_noise_are_written_plain`: `**Methods**`, `## Results` and `### _Discussion_ ###` give 1 outline call and `## Methods` / `## Results` / `## Discussion` in the draft and the `.docx`.

**Empty-section guard:**
- `..._empty_section_body_is_re_requested_once[4 empty shapes]`: exactly one re-request (the same prompt plus the correction); reviewer, judge and revision counts unchanged.
- `..._empty_section_retries_are_bounded[cap 0|1|2]`: 1+cap calls, then a bare section; the run completes.
- `..._empty_revision_is_re_requested_once`.
- `..._persistently_empty_revision_keeps_current_body`.

**Fallback and imports:**
- `..._paper_fallback_section_heading_is_not_the_title[no chapter|chapter]`: `[# Paper Title, ## Main text, ## References]`.
- `test_controller_uses_the_public_normalize_heading`: `controller.normalize_heading is verify.normalize_heading`, and the controller has no `_normalize_heading`.

### `test_schemas.py`
- `test_section_spec_heading_is_made_plain[14]`: includes `**Methods**`→`Methods` and `## Results ##`→`Results`.
- `..._rejects_heading_empty_after_stripping[6]`: includes `**` → `ValidationError`.
- Outline-section equivalents.
- Plain headings through `DocSpec` / `Outline` JSON.
- A markup-only structure heading is rejected.
- The JSON schema keeps `minLength` / `pattern`.

### `test_verify.py`
- `normalize_heading` examples: Metodología, `2.3. METODOLOGÍA`, Diseño, Referências, the ﬁ ligature, 3D.
- The alias identity.
- The gate is accent-insensitive.
- Accent folding does not hide a really missing heading (`Método` ≠ `Metodología`).
- The quote check stays accent-sensitive.

### `test_config.py`
- Defaults and overrides for the 3 tunables: `references_heading` is `None` by default, and an explicit value is stripped.
- A blank `REFERENCES_HEADING` counts as not set.
- Non-integer retry caps raise `ConfigError`.
- `CONFIG_ENV_VARS` is exactly the set `load_config` reads.
- `.env.example` documents all of them, is fully commented out and has no secret value.
- The conftest clears them.
- The nested exported-env run.

## Verification evidence (all run through uv / init.sh)

| Command | Result |
|---|---|
| Baseline before changes: `bash init.sh` | 172 passed |
| Baseline before changes: `REFERENCES_HEADING=Bib MAX_OUTLINE_RETRIES=7 uv run pytest tests -q -m "not integration"` | **9 failed**, 163 passed (confirms observation 8) |
| `uv run ruff check .` | `All checks passed!` (rc 0) |
| `uv run ruff format --check .` | `29 files already formatted` (rc 0) |
| `bash init.sh` | rc 0 — `feature_list.json valid (16 features, 13 done, 1 in progress)`, **263 passed**, `[OK] Environment ready` |
| `REFERENCES_HEADING=Bib MAX_OUTLINE_RETRIES=7 uv run pytest tests -q -m "not integration"` | **263 passed** (rc 0) |
| A wider export (`REFERENCES_HEADING=Bib MAX_OUTLINE_RETRIES=7 MAX_EMPTY_SECTION_RETRIES=5 MAX_REVIEW_PASSES=9 MAX_JUDGE_RETRIES=0 MAX_TURNS=1 OPENROUTER_MODEL_PRO=x/y THESIS_TRACE_ENABLED=false DATA_DIR=/nonexistent`, with `OPENROUTER_API_KEY` unset) | 262 passed (run before the last test was added) |
| `env -u OPENROUTER_API_KEY uv run pytest tests -q -m "not integration"` | 263 passed |

Test count: 172 → 263 (+91). By file: config +11, controller +40 (−2 moved to test_config), schemas +28, verify +12.

**Mutation probe.** A scratch pytest plugin monkeypatches the modules in memory, so no repository file is touched. All 12 mutations are caught (failing tests in brackets):
- English-only aliases [10]
- no accent folding [16]
- language ignored [7]
- env does not win [3]
- no exact required headings [2]
- duplicate reference sections kept [1]
- no empty re-request [8]
- fallback = title [2]
- no plain validator [25]
- no Roman/enumerator strip [2]
- revision accepts empty [1]
- references keep their leading heading [4]

## Notes for the leader / reviewer
- **`architecture.md` is stale:** §6.4 "case/numbering-insensitive" should become "case/accent/numbering-insensitive". §2.1 could mention the multilingual reference slot, the language-derived heading and the empty-body re-request. These are doc edits outside my paths.
- **Possible follow-ups, not done because they are out of scope:**
  - `FALLBACK_SECTION_HEADING` is English-only ("Main text") even for Spanish papers.
  - Roman numerals without a dot are not stripped.
  - An empty *references* output has no re-request (the acceptance only covers sections and revisions).
- **`.env.example` path defaults** are written as placeholders (`<ROOT_DIR>/data`, …) because the real defaults are absolute paths derived from the repository root.

---

## Review cycle 1 fixes

Source: `progress/review_pipeline_hardening.md`, verdict CHANGES_REQUESTED (cycle 1 of 2). All edits stay inside feature 16's `paths`. No new dependencies, no prompt changes.

### Required Change 1 — free-outline reference heading

**File:** `controller.py`. `_single_reference_section` is replaced by `_free_reference_section`, which is called only when `spec.structure` is empty. When the Writer's own outline contains reference-type sections:
- only the first one is kept, with its points and `targetWords`;
- it is re-headed with `_appended_references_heading(spec, config)`, so an explicit `REFERENCES_HEADING` wins, and otherwise the heading comes from `spec.language`;
- it is moved to the **end** of the outline (this also fixes the reviewer's case 5d);
- every other reference-type section is dropped.

**After re-heading:** detection still finds the slot, because `_is_reference_heading` also matches the effective appended heading.

**With a required structure:** nothing changes. `_with_required_headings` / `_required_outline` keep the spec's exact heading and position, and `test_create_mode_required_reference_section_beats_env_heading` stays green.

### Required Change 2 — tests (`test_controller.py`)

- **(a)** `test_create_mode_free_outline_reference_section_follows_spanish_language`:
  - setup: `es-PE`, no structure, Writer outline `[Introducción, Discusión, References]`;
  - 2 `writer_section` calls (briefs: Introducción, Discusión) and 1 `writer_references` call;
  - headings exactly `[# Paper Title, ## Introducción, ## Discusión, ## Referencias]`;
  - one list, no `## References`, and the list ends the draft;
  - the re-headed outline section keeps the Writer's points and `targetWords`;
  - the references prompt names "Referencias".
- **(b)** `test_create_mode_free_outline_reference_section_takes_explicit_env_heading`:
  - setup: `monkeypatch.setenv("REFERENCES_HEADING", "Bib")` + `load_config()`, an `es-PE` spec, outline `[Introduction, Discussion, Bibliography]`;
  - 2 section calls + 1 references call;
  - the last heading is `## Bib`, with no `## Bibliography` and no `## Referencias`;
  - one list, at the end.
- **Additional (case 5d)** `test_create_mode_free_outline_reference_section_moves_to_the_end`:
  - setup: an English spec and outline `[Introduction, Referencias, Discussion]`;
  - the outline becomes `[Introduction, Discussion, References]` and the headings follow it;
  - the list is at the end, with no `## Referencias`.

### Non-blocking items requested by the leader

- **Obs 2** (`verify.py`): `_draft_headings` now makes each draft heading plain with the schema's `plain_heading` before `normalize_heading`, and ignores headings with no text left.
  - In review mode, a human document with `## **Introducción**`, `## Metodología ##`, `## __Referencias__` or `### 2. *Metodología* ###` therefore satisfies the required structure.
  - Tests: `test_verify_required_structure_makes_draft_headings_plain[2]` and `test_verify_required_structure_ignores_markup_only_draft_headings` (`## **` / `### ## ##` are ignored, and a really missing heading is still reported).
  - Docstrings for the module, `normalize_heading` and `_draft_headings` are updated.
- **Obs 3** (`models.py`): `plain_heading` now also removes one emphasis pair that wraps everything after a leading section enumerator. The enumerator is kept.
  - Arabic enumerators: `1`, `1.`, `2.3`, `2.3.`, `1)`.
  - Roman enumerators: `IV.` / `IV)`. A dot or parenthesis is required, so words like "I" are never taken for a number.
  - The logic is factored into `_unwrap_emphasis` / `_unwrap_enumerated_emphasis`.
  - New cases in `test_section_spec_heading_is_made_plain`:
    - `1. **Introducción**`→`1. Introducción`
    - `## 2.3 *Métodos* ##`→`2.3 Métodos`
    - `IV. __Resultados__`→`IV. Resultados`
    - `1) _Aims_`→`1) Aims`
    - `**1. _Scope_**`→`1. Scope`
    - kept as written: `1. **a** and **b**`, `I **really** mean it`
  - Once plain, `1. Introducción` normalises like any other numbered heading (see the verify test above).
- **Obs 6** (`controller.py`): `esp` is added to `SPANISH_LANGUAGE_TAGS`. The language test now includes `esp` and `ESP-pe` → "Referencias".
- **Obs 9** (`.env.example`): the example now reads `# REFERENCES_HEADING=<derived from DocSpec.language>`. The comment says the default is not a fixed string (Spanish → "Referencias", otherwise "References") and that setting the variable forces one heading for every document. `test_env_example_is_commented_out_and_has_no_secret_value` asserts that placeholder.

Observations 1, 4, 5, 7, 8 and 10 were not done, as instructed (leader-owned or deferred).

### Verification (cycle 1)

| Command | Result |
|---|---|
| `uv run ruff check .` | `All checks passed!` (rc 0) |
| `uv run ruff format --check .` | `29 files already formatted` (rc 0) |
| `bash init.sh` | rc 0 — `16 features, 13 done, 1 in progress`, **278 passed**, `[OK] Environment ready` |
| `REFERENCES_HEADING=Bib MAX_OUTLINE_RETRIES=7 uv run pytest tests -q -m "not integration"` | **278 passed** (rc 0) |
| `env -u OPENROUTER_API_KEY uv run pytest tests -q -m "not integration"` | 278 passed |

**Test count:** 263 → 278 (+15).

| File | Tests |
|---|---|
| `test_controller.py` | 78 (+5: 3 tests + 2 language cases) |
| `test_schemas.py` | 77 (+7) |
| `test_verify.py` | 42 (+3) |
| `test_config.py` | 18 (one assertion added) |

**Mutation probe (cycle 1).** A scratch plugin patches the modules in memory, so no repository file changes. All 6 mutations are caught:

| Mutation | Tests failed |
|---|---|
| old keep-the-Writer-heading behaviour | 3 |
| re-headed but not moved to the end | 1 |
| raw (non-plain) draft headings in the gate | 2 |
| no unwrap after the enumerator | 6 |
| `esp` removed | 2 |
| reference points dropped on re-heading | 1 |
