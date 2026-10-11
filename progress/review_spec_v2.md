APPROVED

# Review — feature 11 spec_v2
**Verdict:** APPROVED

Verified independently from the real diff (`git diff`, `git status`), not only from
`progress/impl_spec_v2.md`. Every command below was run by the reviewer through `uv run` or `bash init.sh`.

## Scope / diff check
- Source/test changes are limited to the feature's `paths`: `git diff --stat -- src/ tests/` lists
  only `src/thesis_agents/schemas/models.py`, `src/thesis_agents/schemas/__init__.py`, and
  `tests/unit/test_schemas.py`. The other modified files are the leader's doc edits
  (`feature_list.json`, `.claude/rules/architecture.md`, `progress/current.md`) and
  `progress/impl_spec_v2.md`.
- `pyproject.toml` / `uv.lock` are unchanged (`git diff --quiet` succeeded), so no new dependency was added.
- Existing DocSpec-constructing tests and modules are unchanged and still pass:
  `tests/unit/test_controller.py:132`, `tests/unit/test_formats.py:20`, and `test_cli.py` have no
  diff. In `test_schemas.py`, the only edits to pre-existing lines are the import block and the module docstring. All 14
  pre-existing collected items are still present and green.
- `feature_list.json`: feature 11 is `in_progress` and its only dependency, feature 5, is `done`. The implementer did not mark it `done`.
  Features 12–15 were added as `pending`. No other status changed.

## Acceptance criteria
- "DocSpec.docType accepts 'paper' and 'thesis-chapter'; `chapter` optional, required for
  thesis-chapter via a Pydantic model validator (validation only)" → **met**.
  `models.py:36` `DocType = Literal["paper", "thesis-chapter"]`; `models.py:82`
  `chapter: Chapter | None = None`; `models.py:92-97` `@model_validator(mode="after")` only raises
  `ValueError` or returns `self`, with no transformation. Probe: a thesis-chapter spec without `chapter` →
  `ValidationError` loc `()` `value_error` "chapter is required when docType is 'thesis-chapter'";
  a paper spec without chapter → `chapter is None`. JSON round-trip (`model_dump_json` →
  `model_validate_json`) is equal.
- "DocSpec gains optional structure/rules/context with empty defaults; SectionSpec = {heading
  non-empty, guidance='', targetWords int|None >0 when set}" → **met**. `models.py:88-90`
  (`default_factory=list` for both lists, `context=""`); `models.py:57-65` (`heading: NonBlankStr`,
  `guidance: str = ""`, `targetWords: int | None = Field(default=None, gt=0)`). Probe: the DocSpec
  JSON schema `required` list no longer contains chapter/structure/rules/context. `SectionSpec(targetWords=0)`
  → loc `('targetWords',)` `greater_than`. `heading="\n"` → `string_pattern_mismatch`. `"  Intro "` is
  kept verbatim (no normalization). The nested `structure[0].targetWords=0` → loc
  `('structure', 0, 'targetWords')`.
- "Outline = {sections: list[OutlineSection]} (≥1), OutlineSection = {heading non-empty, points:
  list[str], targetWords int>0}; exposes model_json_schema()" → **met**. `models.py:100-111`.
  Probe: `{"sections": []}` → loc `('sections',)` `too_short`. The Outline schema has `minItems: 1`. The OutlineSection
  schema has `required: ['heading','points','targetWords']`. All five new models' schemas pass
  `json.dumps`.
- "IntakeTurn = {message, isComplete, spec: DocSpec|None}; isComplete=true requires spec (model
  validator)" → **met**. `models.py:114-130`. Probe: `IntakeTurn(isComplete=True, spec=None)` → loc
  `()` "spec is required when isComplete is true". An invalid nested spec → loc `('spec',)` with the
  chapter rule. `isComplete=False` with a draft spec is accepted.
- "Unit tests assert concrete field values for <six listed cases>" → **met**. All of these are in `tests/unit/test_schemas.py`:
  legacy spec (`:216`, which asserts chapter 3 / "Related Work", `structure == []`, `rules == []`,
  `context == ""`); paper without chapter (`:238`, which asserts docType, `chapter is None`, title,
  targetWords); thesis-chapter without chapter raises (`:260`, which also checks the message, and `:270`);
  structure/rules/context values (`:278`, which checks every field of both SectionSpecs, including defaults);
  Outline with zero sections (`:348`); SectionSpec with targetWords=0 (`:315`, parametrized 0/-5, and nested `:306`);
  IntakeTurn(isComplete=true, spec=None) (`:370`, which checks the message, and `:377`). Additional coverage includes the
  happy-path Outline/IntakeTurn values, non-shared default lists, and the JSON schema shape. 28 new
  collected items (42 total in the file).
- "uv run ruff check . clean; bash init.sh green" → **met**. Reviewer run results:
  `uv run ruff check .` → "All checks passed!" (exit 0). `uv run ruff format --check .` → "29 files
  already formatted" (exit 0). `bash init.sh` → "129 passed in 1.69s", "[OK] Environment ready", exit 0
  (101 baseline + 28 new).

## Checkpoints
- C1: [x]  All harness files and the 3 rules exist. `bash init.sh` exit 0.
- C2: [x]  Exactly one `in_progress` feature (11). Its dependency (5) is `done`. No pending feature is in a bad state.
  Every `done` feature's tests pass (full suite green). `progress/current.md` describes the active
  session.
- C3: [x]  The schemas import only `typing` and `pydantic` and stay in the lowest layer (§4). The validators are
  validation-only (§4/§8). Typed models only. There are no paths, hosts, model names, or secrets. There are no new deps (exact pins
  intact). `grep` finds no `print(`, `TODO`, or `FIXME` in `src/thesis_agents/schemas/`. `architecture.md` §3/§8
  already describe the new models, and the `models.py` docstring matches them.
- C4: [x]  `tests/unit/test_schemas.py` mirrors the module. Tests assert concrete values. The error-path
  tests use fixtures that sibling happy-path tests prove valid, so each rejection is attributable.
  The reviewer's probe confirmed every rejection fails on the intended field/loc. There is no network, filesystem, or env.
  `uv run pytest -m "not integration"` → 129 passed.
- C5: [x]  The new models are documented (architecture §8 and the models.py docstring). Feature 11 is correctly still
  `in_progress`, and the implementer flips it to `done` after this approval. Untracked files: `progress/impl_spec_v2.md`
  (expected). `project.md` and `state-of-the-art-sources.md` predate this feature's work (mtime
  12:48 vs. 14:03+ for the feature edits, and both already appear in the session-start git status). They are user
  content outside this feature's scope, not stray artifacts (not `*.tmp` or `__pycache__`). Reminder to the
  leader: add a `progress/history.md` entry at session close (the last entry is 2026-07-13).

## Non-blocking observations (no change required for this feature)
1. Most new error-path tests assert only `pytest.raises(ValidationError)`, without the error `loc`/`type`.
   Only `:260` and `:370` check the message. This is acceptable because the fixtures are otherwise valid, but asserting
   `exc.errors()[0]["loc"]` would make regressions harder to mask.
2. `spec.chapter` is now `Optional`. No `src/` module dereferences it (grep). Features 13–15 must handle
   `None` for paper specs, and `controller._spec_block` will now emit `"structure": [], "rules": [],
   "context": ""` (and `"chapter": null` for paper specs) in prompts. The implementer flagged this correctly.
3. The CLI help text (`entrypoints/cli.py:139`) and the controller prompt strings (`controller.py:332-353`)
   still say "thesis chapter". That belongs to features 13/15 and is out of scope here.

## Required Changes
None.
