APPROVED

# Review — feature 16 pipeline_hardening
**Verdict:** APPROVED (cycle 1 re-review — see "Re-review (cycle 1)" at the end).

> The sections below are the first review (cycle 0, verdict CHANGES_REQUESTED), kept as history. Its two required changes are resolved; the re-review section at the end is the current state.

Almost all of the work is solid and well tested. One gap blocks approval: acceptance item 2 (the reference heading follows `spec.language`, and an explicit `REFERENCES_HEADING` always wins) can be broken through the free-outline path. Spanish documents are the main purpose of this feature. The fix is small (see Required Changes).

## Scope check
- **Files changed after the feature-13 review (14:41):** the feature's `paths`, `progress/current.md` (the implementer's session notes) and `progress/impl_pipeline_hardening.md`. `feature_list.json` was last written at 14:42, before implementation started (≈14:49).
- **Untouched since feature 13:** `prompts/*` (14:32), `.claude/rules/architecture.md` (14:03) and `schemas/__init__.py` (14:05, feature 11).
- **Dependencies:** no change to `pyproject.toml` or `uv.lock`; `unicodedata` is stdlib.
- **Out-of-scope changes:** none.
- **Probes:** all my probes ran from the session scratchpad. `git status` shows the same 26 entries before and after.

## Acceptance criteria

1. **Multilingual reference section** → **met**. Probed with my own fake client against `create_mode`:
   - **`[Introducción, Metodología, Referencias]`, `es-PE`:**
     - The stage counts are 2 `writer_section` calls and 1 `writer_references` call, with section briefs for only Introducción and Metodología.
     - The draft headings are exactly `# Título…, ## Introducción, ## Metodología, ## Referencias`, and the `.docx` headings are the same.
     - The reference list appears once, with no `## References`. The Writer's own leading `## Referencias bibliográficas` is dropped.
     - `verify_required_structure` returns `(True, [])` and the run is approved.
   - **`Referencias bibliográficas` and `BIBLIOGRAFÍA`:** same routing; the exact heading is kept as the last section.
   - **Reference section not last** (`[Introducción, Referencias, Anexos]`): the list fills the middle slot and Anexos is drafted after it. The gate passes.
   - **Two reference-like headings in one structure** (`[Introducción, Referencias, Bibliografía]`; same in English):
     - The first is the slot. The second is drafted once as a body section, bounded by 1 call plus at most `max_empty_section_retries`.
     - The gate passes (it requires both headings), and the list appears once.
     - This is sane and bounded, and is documented as D5.
   - **The Writer drops accents** (`INTRODUCCION / 2. metodologia / REFERENCIAS`): the outline matches on the first call and the spec's exact accented headings are written.
   - **Tests:** `test_controller.py:1049-1186`.

2. **Appended heading from `spec.language`, explicit `REFERENCES_HEADING` always wins** → **not met (partially)**.
   - **What works:**
     - With no reference section anywhere, the 23 language strings I probed resolve as intended:
       - Spanish variants give Referencias: `es`, `es-PE`, `ES-pe`, `es_419`, `spa`, `Spanish`, `spanish (Peru)`, `español`, `ESPAÑOL`, `castellano`, `Español latinoamericano`.
       - Other languages give References: `en*`, `Estonian`, `et`, `pt-BR`, `Portuguese`, the empty string.
     - An explicit env value wins over the language (`Bibliografía consultada`, `Bib`). `## **Fuentes** ##` is made plain to `Fuentes`.
     - A blank or `**` value falls back to the language default.
     - `config.py` is still the only `os.environ` reader for application logic. The `cli.py` `.env` loader writes to it; that is feature 10 and unchanged.
   - **Counterexamples.** `spec.structure` is empty, so the criterion's condition holds, yet the heading is neither language- nor env-derived:
     - **5a:** `language="es-PE"`, no structure, Writer outline `[Introducción, Discusión, References]`. The draft ends with **`## References`**.
     - **5c:** `config.references_heading="Referencias"` (explicitly set), no structure, Writer outline `[…, Bibliography]`. The draft ends with **`## Bibliography`**. The explicit env value does **not** win.
     - **5d** (English spec, outline `[Introduction, Referencias, Discussion]`): `## Referencias` lands mid-document.
   - **Cause:** with no structure, `_plan_outline` → `_single_reference_section` (`controller.py:776-795`) keeps the Writer's first reference-type section *with the Writer's heading*. `_references_heading` (`:555-564`) then uses `outline.sections[slot].heading`, and `_appended_references_heading` is consulted only when there is no slot.
   - **Why it matters:** the outline prompt tells the Writer not to plan a reference section (`:963-964`), but nothing in code enforces the heading when it does. A Spanish paper ending in `## References` is exactly the defect this feature exists to remove.
   - **Coverage:** the only free-outline test (`test_create_mode_free_outline_keeps_a_single_reference_section`, `test_controller.py:1263`) uses the English `_paper_spec()`, so neither case is covered.

3. **Plain headings at the spec boundary** → **met**.
   - `SectionSpec('**Methods**')` → `Methods`; `'## Results ##'` → `Results`; `'__x__'`, `'_x_'`, `'*x*'` → `x`.
   - `'**'`, `'##'`, `'# #'`, `'___'`, `'* *'`, `'*'`, `'_'`, `'#'` → `ValidationError`.
   - `#MeToo`, `C#` and `**a** and **b**` are kept (CommonMark-correct).
   - `OutlineSection` behaves the same.
   - With required headings `**Methods** / ## Results / ### _Discussion_ ###`, there is 1 outline call and the draft and `.docx` headings are plain (`test_controller.py:1295`).
   - **Agreement between the controller and the gate.** Both use `verify.normalize_heading`, which folds accents.
     - `Metodología`/`Metodologia`, `METODOLOGÍA`/`metodologia`, `Diseño`/`Diseno` and `Introducción`/`2.1 INTRODUCCION` give gate pass = controller `_same_heading` = outline match = True.
     - `Método`/`Metodología` gives all three False.
     - In create mode the gate only ever sees controller-written plain `## <heading>` lines, so the two cannot disagree.
     - Review mode on a human document with accent-less, numbered headings (`## 1. INTRODUCCION`, `## REFERENCIAS BIBLIOGRAFICAS`) is approved. That is the intended outcome for Spanish documents (D1).
     - One residual difference is outside this criterion; see non-blocking observation 2.

4. **Public `normalize_heading`** → **met**.
   - `verify.normalize_heading` is public, and `_normalize_heading` remains as an alias (`verify.py:232`).
   - The controller imports the public name (`controller.py:100-104`).
   - A grep of `src/` and `config.py` finds no cross-module private import.
   - **Test:** `test_controller_uses_the_public_normalize_heading`.

5. **Empty-section guard** → **met**.
   - **Single re-request:** the probed shapes `""`, whitespace, `## METODOLOGIA`, `**Metodología:**`, `2. Metodología`, `Metodologia\n\n`, `# Metodología #` and `### Metodología` each cause exactly one re-request, with the reviewer and judge counts unchanged.
   - **Bounds:** with an always-empty Writer and caps review=2 / judge=2 / empty=3, I measured 8 section calls (2×4), 16 revision calls (2 rounds × 2 sections × 4), 3 references calls and reviewer/judge = 2/2. A cap of `-5` is treated as 0. With review=1 / judge=1 the counts stay 1/1.
   - **Revision refinement:** a revision that is still empty after the cap keeps its current body instead of erasing the section. This is a sensible, documented refinement of "accepted" (D7).
   - **Configuration:** the cap comes from `config.py` (env `MAX_EMPTY_SECTION_RETRIES`, default 1).

6. **Paper fallback heading** → **met**. A paper with or without a chapter gives `# <title>, ## Main text, ## <refs>`. A thesis chapter keeps its plain chapter title, and a blank chapter title gives `Main text`.

7. **Hermetic tests** → **met**.
   - I ran `REFERENCES_HEADING=Bib MAX_OUTLINE_RETRIES=7 uv run pytest tests -q -m "not integration"` → **263 passed**.
   - I then exported **all 27** config vars to odd values, with `OPENROUTER_API_KEY` unset, `MAX_REVIEW_PASSES=0`, `MAX_JUDGE_RETRIES=11`, `MAX_EMPTY_SECTION_RETRIES=9`, `MAX_TURNS=1`, `REQUEST_TIMEOUT_S=0.001`, a dead base URL, `/nonexistent` paths and tracing off → **263 passed**.
   - With malformed values (`MAX_REVIEW_PASSES=abc`, `REQUEST_TIMEOUT_S=nope`, `OPENROUTER_PRICE_PRO_INPUT=free`, `REFERENCES_HEADING=**`) → **263 passed**.
   - **How it is achieved:** the conftest clears every name in `CONFIG_ENV_VARS`, and the controller fixture pins every tunable.

8. **`.env.example` documents every env var** → **met**.
   - **Independent diff** (AST of `config.py` plus my own recording-`os.environ` run of `load_config`): 27 names are read at runtime, the same 27 are in `CONFIG_ENV_VARS` and the same 27 are documented. Every set difference is empty.
   - There are no active assignments, and the secret line is `# OPENROUTER_API_KEY=` with no value.
   - The documented defaults match the code (base URL, slugs, `MAX_*`, timeout, prices).

9. **Unit tests** → **met** for every listed scenario, but the suite misses the free-outline Spanish/env case from item 2.
   - Assertions are concrete: exact stage lists, call counts, briefs, headings in the draft and the `.docx`, reasons and approvals.
   - **Earlier features:** the feature 11–13 tests are all still present. The 2 feature-13 config tests moved to `test_config.py` (observation 9) under broader names.
   - **Changed test:** the one feature-13 test whose expectation changed (`test_create_mode_outline_corrected_on_retry_is_used`, D3) is a justified tightening: exact spec headings instead of Writer variants, and the points are still asserted.

10. **ruff / init.sh** → **met**.
    - `uv run ruff check .` → `All checks passed!`
    - `uv run ruff format --check .` → `29 files already formatted`
    - `bash init.sh` → rc 0, `263 passed`, `[OK] Environment ready`

## Checkpoints
- **C1: [x]** All harness files and the 3 rules exist, and `bash init.sh` exits with 0.
- **C2: [x]**
  - Only feature 16 is `in_progress`, and its dependencies 12 and 13 are `done`.
  - The done features' tests pass.
  - `progress/current.md` describes the active session. It still carries older 2026-07-13 sections, which are leader cleanup at close.
- **C3: [x]**
  - **Layering:** core imports config, adapters, agents, core siblings and schemas; schemas import only pydantic and stdlib. No arrows point upward.
  - **Placement of `plain_heading`:** it is a validation normaliser in schemas that core reuses (a downward arrow). Acceptance 3 requires it at the boundary.
  - **Config, not hard-coding:** typed models and dataclasses throughout. New tunables live in `config.py`, and there are no hard-coded paths, slugs or secrets.
  - **Hygiene:** no `print(`. The TODO grep hits are only "METODOLOGIA". New log events are structured JSON with ids and counts.
- **C4: [x]**
  - Tests mirror the modules: config 18, controller 73, schemas 70, verify 39.
  - The model client is mocked, files go to `tmp_path`, and there is no network. The nested-pytest test is a local subprocess with no network.
  - 263 tests are green.
- **C5: [x]** (feature scope)
  - No stray artifacts.
  - The feature is correctly still `in_progress`.
  - **Leader at session close:** add a `progress/history.md` entry (the last one is dated 2026-07-13).

## Required Changes
1. **`src/thesis_agents/core/controller.py` — the free-outline reference heading must follow `REFERENCES_HEADING` > `spec.language`.**
   - **Where:** when `spec.structure` is empty and the Writer's outline contains a reference-type section, re-head the kept slot with `_appended_references_heading(spec, config)`. Keep its points and `targetWords`.
   - **How:** extend `_single_reference_section` (`:776-795`), or the no-structure branch of `_plan_outline` (`:1245-1248`).
   - **Expected results:**
     - A Spanish spec gets `## Referencias`, never the Writer's `References`/`Bibliography`.
     - An explicitly set `REFERENCES_HEADING` always wins.
   - **What it should not change:**
     - With a required structure, the spec's exact heading must still win (`test_create_mode_required_reference_section_beats_env_heading` must stay green).
     - Detection still works after re-heading, because `_is_reference_heading` also matches the appended heading.
   - **Optional, recommended in the same change:** move that free-outline slot to the end (APA lists go last), so case 5d no longer puts the list mid-document.
2. **`tests/unit/test_controller.py` — add tests for the two counterexamples, asserting concrete results:**
   - **(a)** `language="es-PE"`, no structure, Writer outline `["Introducción", "Discusión", "References"]`. Assert:
     - 2 `writer_section` calls and 1 `writer_references` call;
     - the headings are exactly `[# Paper Title, ## Introducción, ## Discusión, ## Referencias]`;
     - the list appears once;
     - there is no `## References`.
   - **(b)** `REFERENCES_HEADING` set via `monkeypatch.setenv` + `load_config()` (for example `Bib`), any language, no structure, Writer outline ending in `"Bibliography"`. Assert:
     - the last heading is `## Bib`;
     - there is no `## Bibliography`;
     - the list appears once.

## Non-blocking observations (follow-ups)
1. **`architecture.md` is stale (leader).**
   - §6.4 says the structure check is "case/numbering-insensitive"; it is now case/**accent**/numbering-insensitive.
   - §2.1 could mention the multilingual reference slot, the language-derived heading and the bounded empty-body re-request. The implementer flagged this too.
2. **The review-mode gate does not plain-ify draft headings.**
   - **What happens:** `_draft_headings` (`verify.py:235-242`) normalises the raw heading text. A *human* document with `## **Introducción**` or `## Introducción ##` is therefore reported "missing", although the controller's `_same_heading` would match it.
   - **Impact:** this never happens in create mode, because the controller writes plain headings. Word→Markdown conversions in review mode can hit it.
   - **Suggestion:** apply `plain_heading` inside `_draft_headings` when `verify.py` is next in scope. This is feature-12 behaviour and outside this criterion's wording.
3. **Emphasis that does not wrap the whole heading survives.**
   - `SectionSpec("1. **Introducción**")` → `1. **Introducción**`.
   - `prose.py:70` passes heading text to `add_heading` literally, so Word would show `**`. The same applies to a free-outline heading.
   - Consider stripping emphasis after a leading enumerator.
4. **`FALLBACK_SECTION_HEADING` is English.** A Spanish paper's fallback section reads "Main text". Consider a language-derived value (e.g. "Desarrollo").
5. **A heading equal to the title.** A thesis-chapter fallback whose chapter title equals `spec.title` still gives `# Marco` / `## Marco`. The acceptance item covers papers only.
6. **`esp`** (a common abbreviation) is not recognised as Spanish.
7. **Wasted outline calls.** A Writer outline that writes `References` against a required `Referencias` costs 2 extra outline calls before substitution. This is bounded. Treating any reference alias as matching a required reference slot would save them.
8. **Two required reference-type sections.** The second is drafted as a body section under "Do not write a reference list". It is bounded and the gate passes, but its content is unpredictable. Consider flagging it at intake, or giving it a dedicated instruction.
9. **`.env.example` shows `# REFERENCES_HEADING=References`.** This is an example value, not the default (the default is language-derived; the comment explains). Uncommenting it would force English headings on Spanish documents. Consider a placeholder such as `<derived from DocSpec.language>`.
10. **The nested hermeticity test re-runs the whole suite** (`test_config.py:245`). That roughly doubles unit-suite time. It is acceptable now, but keep an eye on it as the suite grows.

---

## Re-review (cycle 1)
**Verdict:** APPROVED

Both required changes are fixed in the code and covered by tests that fail when the fix is removed. The four extra items the leader asked for are in, and none of them can cause a false PASS. Nothing previously approved regressed.

### Scope check
- **Changed since my first review (15:08):**
  - feature-16 paths: `controller.py`, `verify.py`, `schemas/models.py`, `.env.example` and the four unit-test files;
  - the leader's `.claude/rules/architecture.md` and `progress/`.
- **Unchanged:** `config.py`, `tests/conftest.py`, `prompts/*`, `feature_list.json`, `pyproject.toml`, `uv.lock`.
- **Out-of-scope changes:** none. My probes and the mutation plugin ran from the scratchpad; no probe file is in the repo.

### 1. Required Change 1 — free-outline reference heading → **fixed**
`_single_reference_section` is replaced by `_free_reference_section` (`controller.py:777-810`), called only on the no-structure branch of `_plan_outline` (`:1262-1264`). Re-running my probes against `create_mode`:

| Case | Setup (no `structure`) | Result |
|---|---|---|
| 5a | `es-PE`, outline `[Introducción, Discusión, References]` | `## Referencias`, last; 2 section calls + 1 references call; list once |
| 5c | `references_heading="Referencias"`, outline `[…, Bibliography]` | `## Referencias`, last |
| 5c′ | `en`, `references_heading="Bib"`, outline `[…, Bibliography]` | `## Bib`, last |
| 5d | `en`, outline `[Introduction, Referencias, Discussion]` | outline becomes `[Introduction, Discussion, References]`; list ends the draft |
| 6a | `es`, two reference sections (`Bibliografía` mid, `References` last) | one `## Referencias`, last; first one's points kept |
| 6b | `es`, reference section first | moved last |
| 6d | `Works Cited` with points `[APA 7, solo citadas]`, 123 words | re-headed `Referencias`, same points, `targetWords` 123 |
| 6f | body section `Revisión de la bibliografía` | still drafted as a body section (3 section calls); list appended |

**With a required structure, the spec's exact heading and position still win:**
- `[Introducción, Metodología, Referencias]` → unchanged; gate `(True, [])`; approved.
- `Referencias bibliográficas` with `references_heading="Bib"` → `## Referencias bibliográficas` (the env value does not override a required section).
- `[Introducción, Referencias, Anexos]` and `[Introducción, BIBLIOGRAFÍA, Anexos]` with an env heading → the slot stays in the middle under the spec's heading.
- A structure with no reference section → appended `## Referencias`, or `## Bib` with the env value set.
- A mismatching outline → 3 outline calls, then substitution, same routing.

### 2. Required Change 2 — tests → **present and concrete**
- **(a)** `test_create_mode_free_outline_reference_section_follows_spanish_language` (`test_controller.py:1294`) asserts:
  - 2 `writer_section` calls and 1 `writer_references` call, with briefs `[Introducción, Discusión]`;
  - headings exactly `[# Paper Title, ## Introducción, ## Discusión, ## Referencias]`;
  - the list once, at the end, and no `## References`;
  - the re-headed section's points and `targetWords`.
- **(b)** `test_create_mode_free_outline_reference_section_takes_explicit_env_heading` (`:1335`) uses `monkeypatch.setenv` + `load_config()` and asserts:
  - the last heading is `## Bib`;
  - no `## Bibliography` and no `## Referencias`;
  - the list once, at the end.
- **Case 5d** has its own test, `…_moves_to_the_end` (`:1359`).
- **Mutation check** (scratch plugin patching the modules in memory):

| Mutation | Tests that fail |
|---|---|
| cycle-0 behaviour restored | 3 (a, b, 5d) |
| re-headed but not moved | 1 |
| raw draft headings in the gate | 2 |
| no unwrap after an enumerator | 6 |
| `esp` removed | 2 |

### 3. Extra items
- **Obs 2 — draft headings made plain in the gate** (`verify.py:238-256`) → **sound; no false PASS found**.
  - **Still rejected:**
    - markup-only headings (`## **`, `## ##`, `### __ __`);
    - a bold paragraph without `#`;
    - a `####` heading;
    - `## ~~Introducción~~`;
    - partial emphasis (`**Intro**ducción general`);
    - a different word (`Metodología` for a required `Método`);
    - a superset heading (`Resultados y discusión`);
    - wrong order with markup;
    - a heading required twice but present once;
    - `C #` for a required `C#`;
    - an empty draft.
  - **Now accepted, as intended:** `## **Introducción**`, `## Introducción ##`, `## 1. **INTRODUCCION**`.
  - **Create mode unchanged:**
    - Every controller-written heading I tried is a fixed point of `plain_heading`, so the gate key equals the required key (including `C#`, `#MeToo`, `Results#`, `5) REFERENCIAS:`).
    - A Writer body carrying `### **Metodología**` and a demoted `### __Referencias__` still passes the gate and is approved.
  - **Layering:** `verify` → `schemas` is a downward import.
  - **Mutation note:** the `if text:` filter survives a mutation because it is equivalent — an empty key can never equal a validated required heading.
- **Obs 3 — emphasis after an enumerator** (`models.py:67-134`) → **works; odd inputs are safe**.
  - **Unwrapped:** `1. **x**`, `2.3. __x__`, `1) *x*`, `IV. __Resultados__`, `1.1.1. **Capítulo**`, `1. ***x***`, `1. **_x_**`, `**1. Intro**`.
  - **Left alone:** `I. Introducción`, `IV`, `IV.`, `1.`, `1`, `1)`, `I **really** mean it`, `1. **a** and **b**`, `1. *E. coli* y *Salmonella*`, `snake_case_name`.
  - **Unbalanced emphasis** (`**x*`, `1. *x**`, `1. **x`) is kept as written, with no crash.
  - **Stability:** a 20,000-input fuzz over markup characters found no non-idempotent, multi-line or unstripped result, and every call terminated.
  - Residual shapes are listed in the observations below.
- **Obs 6 — `esp`** → done.
  - `esp`, `ESP` and `esp-PE` → Referencias.
  - `Esperanto` and `especial` are not matched.
- **Obs 9 — `.env.example`** → done.
  - The line reads `# REFERENCES_HEADING=<derived from DocSpec.language>`, the comment explains it, and `test_config.py:238` asserts it.
  - My independent name diff is unchanged: 27 read = 27 in `CONFIG_ENV_VARS` = 27 documented; no active assignment; the secret has no value.

### 4. Regressions
- No test collected in cycle 0 is missing now.
- Counts: controller 78, schemas 77, verify 42, config 18; 278 in total.
- No private cross-module import and no `print(` in the changed modules.
- The leader's `architecture.md` text (§2.1 reference slot, §6.4 structure check) matches what the code does.

### 5. Commands I ran
| Command | Result |
|---|---|
| `uv run ruff check .` | `All checks passed!` |
| `uv run ruff format --check .` | `29 files already formatted` |
| `bash init.sh` | rc 0, **278 passed**, `[OK] Environment ready` |
| `REFERENCES_HEADING=Bib MAX_OUTLINE_RETRIES=7 uv run pytest tests -q -m "not integration"` | **278 passed** |
| all 27 config vars exported to odd or malformed values, `OPENROUTER_API_KEY` unset | **278 passed** |

### Acceptance criteria (final)
1. Multilingual reference section → met.
2. Language-derived heading; explicit `REFERENCES_HEADING` always wins → **met** (was not met).
3. Plain headings at the spec boundary → met.
4. Public `normalize_heading` → met.
5. Empty-section guard → met.
6. Paper fallback heading → met.
7. Hermetic tests → met.
8. `.env.example` complete → met.
9. Unit tests → met.
10. ruff / `init.sh` → met.

### Checkpoints
- C1: [x]
- C2: [x]
- C3: [x]
- C4: [x]
- C5: [x] (feature scope; the `progress/history.md` entry is the leader's at session close)

### Required Changes
None.

### Non-blocking observations
1. **Roman section numbers are not ignored by `normalize_heading`** (Arabic only, the feature-12 rule).
   - In review mode, a human `## I. INTRODUCCIÓN` or `## VI. REFERENCIAS BIBLIOGRÁFICAS` is reported missing against a required `Introducción` / `Referencias bibliográficas`.
   - In create mode, a required `I. Introducción` against a Writer outline `Introducción` costs the outline retries before substitution (bounded).
   - It can only cause a false FAIL, never a false PASS. Peruvian thesis formats often number chapters with Roman numerals, so this is worth a follow-up.
2. **Emphasis shapes that still survive `plain_heading`:**
   - `1.**x**` (no space after the enumerator);
   - `**1.** Intro`;
   - letter or parenthesised enumerators (`a) **x**`, `A. **x**`, `(1) **x**`).
3. **Odd headings that still validate or change:**
   - `1. **` (an enumerator plus markup only) validates as a heading;
   - `2 * 3 = 6 *` becomes `2 3 = 6`.
   - Both are contrived.
4. **`Esp.`** with a trailing dot is not recognised as Spanish.
5. **Still open from the first review, as agreed:**
   - observation 4: the fallback heading "Main text" is English;
   - observation 5: a chapter title equal to the document title;
   - observation 7: wasted outline calls when the Writer uses another reference alias;
   - observation 8: two required reference-type sections;
   - observation 10: the nested suite run.
6. **Leader at session close:** add the `progress/history.md` entry and clear the older sections of `progress/current.md`.
