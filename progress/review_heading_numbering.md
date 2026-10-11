# Review — feature 17 heading_numbering
**Verdict:** APPROVED

All seven acceptance items are met with executed evidence, nothing approved in
features 12/13/16 regressed, and I could not build a draft that lacks a required
heading yet passes the gate. No required changes. Four carry-forwards (one
pre-existing) and one doc sync for the leader are listed below.

## Acceptance criteria

1. **Public JSON extractor; no private cross-module import in `core/`** → met.
   - `extract_json_object` is public (`controller.py:404`), the private name is
     an alias (`:428`), `_run_structured` uses the public one (`:461`);
     `intake.py:114` imports it and `:380` calls it.
   - My own grep of `src/thesis_agents/core/*.py` finds no imported `_name`;
     `test_controller.py:1637` scans every `core/*.py` import with `ast`.
   - Behaviour unchanged: the `intake.py` diff is 7 lines (comment `:107-111`,
     import `:114`, call `:380`), no logic; `tests/unit/test_intake.py` is
     untouched, and the HEAD copy of it (87 tests) passes against the new source.
   - On "only the import": see ruling 6.
2. **Roman number + delimiter ignored; `.-` after Roman and Arabic; no
   delimiter never stripped** → met. `verify.py:91` (dash), `:107` (Roman),
   `:313-315` (the three steps). Tests `test_verify.py:535` (30 rows), `:593`
   (40 rows incl. `I am`, `Vida útil`, `Mix design`, `Civil works`, `DCL`),
   `:607`, `:650`; controller side `test_controller.py:1677`, `:1697`.
3. **Reference-alias equivalence at the reference slot** → met.
   `controller.py:730-755`, call `:1339`; re-heading `:817-838`. Tests
   `test_controller.py:1800`, `:1858`, `:1881`, `:1926`. My own run of
   outline `[Introducción, References]` vs required `[Introducción,
   Referencias]`: 1 outline call, 1 section call, 1 references call, draft
   headings `# Paper Title / ## Introducción / ## Referencias`, no
   `## References`, approved.
4. **Language-derived fallback heading; `Esp.` is Spanish** → met.
   `controller.py:184`, `:198`, `:508-519`, `:877-886`, `:897-899`. Tests
   `:1959`, `:1992`, `:2028`, `:2034`. Probed 29 language strings: `Esp.`,
   `esp.`, `ESP.`, `es.PE`, `Español.`, `spa.` → `Desarrollo` / `Referencias`;
   `Esperanto`, `Especial.`, `Eng.`, `Est.`, `E.S.`, `Sp.`, `vi`, `pt-BR` and
   the empty string → `Main text` / `References`. No language that was
   Spanish at HEAD stops being Spanish (the token before the first dot is the
   old token when the old token had no dot).
5. **No regression; a missing heading is still reported** → met.
   - `new = roman(dash(old))`, so two headings equal under the HEAD rule are
     equal now, by construction. Checked on 140 hand-picked headings (9,730
     pairs): 0 pairs split.
   - `git diff HEAD -- tests/`: 4 removed lines, all docstring or import
     lines; no assertion edited or removed.
   - HEAD copies of `test_verify.py`, `test_controller.py`, `test_schemas.py`,
     `test_intake.py`, unmodified, against the working-tree source: 284 passed.
   - Missing heading reported: `test_verify.py:662`, `:683`, `:739`;
     `test_controller.py:1697` (second half). Extra headings never void:
     `test_verify.py:706`, plus my 11-heading draft with 9 extras (approved,
     no reason added).
6. **Named unit tests** → met; each named scenario asserts exact headings,
   call counts or reasons (lines above). Run against the HEAD source, the new
   `test_verify.py` + `test_schemas.py` give 47 failed / 197 passed (41 + 6,
   as the report says), so the tests do fail without the feature.
7. **ruff + `init.sh`** → met. See Commands.

## Scrutiny points

1. **Can the rule hide a missing section?** No counterexample found. 33
   hand-built drafts against the real `verify_required_structure`, all as
   expected. Still reported missing: a sibling section with every delimiter
   (`:`, ` -`, ` –`, `. -`, bare dash); `IV. Resultados y discusión` for
   required `Resultados` + `Discusión`; number-only headings; a bullet or bold
   line `- Metodología` / `**II. Metodología**` in body text; `####` headings;
   `I. II. Metodología`. Two required headings with one key need two draft
   headings (`[Resultados, V. Resultados]` vs one `## V. Resultados` → one
   reported missing). No heading normalizes to an empty key.
   - Inherited, not new: required `[I. Parte, II. Parte]` is satisfied by
     `## I. Parte` twice. `[1. Parte, 2. Parte]` behaved the same at HEAD —
     the number was never evidence.
2. **Regression of 12/13/16** → none (item 5).
3. **One shared rule** → holds. Every heading-to-heading comparison goes
   through `normalize_heading` on both sides: `verify.py:339`, `:399`;
   `controller.py:503`, `:750`, `:798`, `:802`. No other comparison in `src/`.
   Reference *detection* (`_reference_key`, `:547-548`) adds the feature-16
   enumerator/trailing-colon strip; it classifies, it does not compare a draft
   heading to a required one.
4. **Alias equivalence** → reference slot only (`index == slot`,
   `controller.py:752`), and the Writer's heading must itself be a
   reference-list name. 13 hand-picked outlines through `create_mode`: accepted
   on the first call only when every other position is equal; a reference name
   where a body is required, a second reference-type section, a swapped order,
   a length mismatch and a structure with no reference section all still retry
   (3 outline calls) and are substituted; every required body section was
   drafted in every run; one reference list each time.
5. **Fallback / language** → item 4.
6. **Extractor** → item 1.
7. **`plain_heading`** → validation-only (pure text function behind the
   `PlainHeading` validator, `models.py:73-75`, `:108-141`), idempotent on my
   28 rows, and nothing unwrapped at HEAD is unwrapped differently (a heading
   whose remainder starts with a dash was never emphasis-wrapped). Consistent
   with `normalize_heading` for `.`, `)` and the dot-dash; not extended to
   `:`, a spaced dash after a Roman number, or a bare dash (CF1).

## Rulings on the implementer's decisions

1. **Roman 1–39 only** — acceptable as is. Strict side: `XL. Anexos` stays
   reported missing against `Anexos`, and top-level thesis sections do not
   reach 40 in practice.
2. **Lone `I` / `V` / `X` read as a number** — acceptable as is. The
   acceptance requires `I.` to work, and the text after the number must still
   match, so it equates `V. cholerae` with `cholerae` but cannot stand in for a
   section whose text is absent. Documented and tested.
3. **`1 - x` and `- x` share the key of `1.- x`** — acceptable as is, no hole.
   Run on the HEAD source, `1.- x`, `1. - x`, `1 - x` and `- x` all had the
   key `- x`, so any narrower rule would split a pair that matched before.
   The remaining text must match exactly, and the gate reads only
   `#`/`##`/`###` lines, so a bullet in body text never counts.
4. **Body opening `## I. INTRODUCCIÓN` dropped; required `VI: Referencias` is
   the slot** — acceptable as is. Both follow from the one shared rule
   (§6.4). Run on the HEAD source, the first gave `## Introducción` followed
   by `### I. INTRODUCCIÓN`, and the second gave 3 section calls and both
   `## VI: Referencias` (drafted as a body) and an appended `## Referencias`;
   §2.1 wants one reference section. A sub-heading with other text
   (`## II. Antecedentes`, `## I. Introducción y contexto`) is still kept.
5. **Known limits (`(IV) Resultados`, `Capítulo I: Introducción`, em dash)** —
   carry-forward (CF2, CF3). All leave the heading reported missing, as at HEAD.
6. **Three changed spots in `core/intake.py`** — acceptable. The call site
   must follow the renamed import, and the comment would otherwise state
   something false. An `import … as _extract_json_object` would keep the
   private-looking name the carry-forward set out to remove.

## Checkpoints
- C1: [x] harness files and the 3 rules exist; `bash init.sh` rc 0.
- C2: [x] only feature 17 is `in_progress`; its dependency 16 is `done`.
- C3: [x] no upward import; `schemas/models.py` imports only stdlib and
  pydantic; `pyproject.toml`, `uv.lock`, `config.py` untouched; no `print(`,
  no TODO.
- C4: [x] 679 tests, concrete assertions, scripted client, `tmp_path` output,
  no network.
- C5: [x] (feature scope) no stray artifacts from this feature; feature 17
  correctly still `in_progress`. Leader at close: `progress/history.md` entry
  (last one is 2026-07-13).

## Required Changes
None.

## Non-blocking observations
1. **`architecture.md` (leader).** §2.1 still says outline headings "must
   equal" the required ones; any reference-list name now fills the required
   reference slot, and the Spanish fallback section is `Desarrollo`. §6.4
   could name what "leading numbering" covers: Arabic; Roman 1–39 before
   `.` `)` `:` ` -` ` –`; `.-` after either; a leading dash.
2. Ragged comment/docstring wraps left by the edits: `verify.py:40-41`,
   `controller.py:101`, `:1316`. Cosmetic.
3. When the outline never matches and the controller substitutes
   (`controller.py:796-803`), the pool is keyed by `normalize_heading` only, so
   a Writer's `References` points are not carried to a required `Referencias`.
   Harmless: the slot is filled by the references call.

## Carry-forwards
- **CF1** — `plain_heading` does not unwrap emphasis after `:`, after a Roman
  number with a spaced dash, or after a bare dash. `## IV: **Resultados**`,
  `## IV - **Resultados**` and `## - **Resultados**` are still reported
  missing (review mode on a human document only). One regex,
  `models.py:73-75`.
- **CF2** — `Capítulo I: Introducción` does not match a required
  `Introducción`. This is a common Peruvian chapter style; whether
  "Capítulo N:" counts as numbering is the user's call.
- **CF3** — em dash (`I — x`), `(IV) x`, a dash after `)` or `:` (`I) - x`),
  doubled numbers (`I. II. x`). Low priority.
- **CF4** (pre-existing, feature 16) — a draft heading with a trailing colon
  (`## I. INTRODUCCIÓN:`) is reported missing by the gate, while reference
  detection strips the colon.

## Not verified
- No real model, no integration tests, no network.
- How often a real Writer uses Roman numbers, `.-`, or another reference name.
- The other seven HEAD test files were not re-run separately; they are
  unchanged and are part of the 679.
- No mutation run and no randomized campaign, as instructed. The "cannot
  split" property is proven by construction and checked on a hand-picked list,
  not exhaustively.
- Linux only.

## Commands
| Command | Result |
|---|---|
| `bash init.sh` | rc 0, `679 passed`, `[OK] Environment ready` |
| `uv run ruff check .` | `All checks passed!` |
| `uv run ruff format --check .` | `31 files already formatted` |
| `git diff HEAD -U0 -- tests/` (removed lines) | 4, all docstring/import |
| HEAD `test_verify` / `test_controller` / `test_schemas` / `test_intake` vs working-tree source | 284 passed |
| new `test_verify` + `test_schemas` vs HEAD source | 47 failed, 197 passed |
| `uv run pytest … --collect-only` per file | verify 158, controller 126, schemas 86, intake 87 |
| key probe, 140 headings, HEAD rule vs new | 0 split pairs, 0 empty keys |
| two `create_mode` runs on the HEAD source (ruling 4 before-states) | as described in ruling 4 |
| gate probe, 33 drafts | 0 unexpected outcomes |
| `create_mode` probe, 14 outlines; reference detection 16; languages 29; body cleaning 9 | all as expected |
| `plain_heading` probe, 28 rows | idempotent, as expected |

Probes ran from the session scratchpad with the suite's scripted client and
are deleted; `git status` is unchanged apart from this file.
