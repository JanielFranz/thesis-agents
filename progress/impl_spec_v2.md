# Implementation report — feature 11 `spec_v2`

Status: implemented and verified. Left as `in_progress` until the reviewer approves.

## Files touched (only the feature's `paths`)

| File | Change |
|---|---|
| `src/thesis_agents/schemas/models.py` | Changed `DocType` to `Literal["paper", "thesis-chapter"]`. `DocSpec.chapter` is now `Chapter \| None = None`, with an after-mode `model_validator` that requires it for `thesis-chapter`. Added the optional fields `structure` / `rules` / `context` to `DocSpec`. Added the new models `SectionSpec`, `OutlineSection`, `Outline` and `IntakeTurn` (the last has an after-mode validator). Updated the module docstring. |
| `src/thesis_agents/schemas/__init__.py` | Re-exports `SectionSpec`, `Outline`, `OutlineSection` and `IntakeTurn`, added to the existing list and to `__all__`. |
| `tests/unit/test_schemas.py` | Added 28 test cases. All 14 existing cases are unchanged; the only edit to old lines is the imports and the module docstring. |

No other src or test module was edited. No dependency was added.

## Design decisions

- **Wire names**: camelCase names stay as written in §8 (`targetWords`, `isComplete`, `docType`). No aliases, matching the existing style in `models.py`.
- **Validation only (§4)**: both cross-field rules are `@model_validator(mode="after")` methods that only raise `ValueError`, so Pydantic turns them into `ValidationError`, or return `self`. They never transform data.
  - `DocSpec`: `docType == "thesis-chapter" and chapter is None` → `"chapter is required when docType is 'thesis-chapter'"`. A `paper` spec may include a `chapter` or leave it out. The criterion says "allowed to be absent", not "forbidden".
  - `IntakeTurn`: `isComplete and spec is None` → `"spec is required when isComplete is true"`. A turn with `isComplete=false` may carry a draft spec or none.
- **Backward compatibility**: `structure` and `rules` use `Field(default_factory=list)`, so instances never share a list (a test covers this). `context` defaults to `""`. Old DocSpec JSON (the cli, controller and formats test fixtures) validates without changes.
- **Non-empty headings**: `SectionSpec.heading` and `OutlineSection.heading` use `NonBlankStr = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]`. This rejects `""` and also whitespace-only headings without stripping or otherwise changing the value. A blank heading would make the later `verify_required_structure` check (feature 12) meaningless. The constraint shows up in the JSON schema as `minLength`/`pattern`.
- **Required vs default fields**: the criterion lists explicit defaults only for `SectionSpec.guidance = ''` and `SectionSpec.targetWords` (`int | None`, default `None`, `gt=0` when set). So `OutlineSection.points`, `OutlineSection.targetWords` (`gt=0`) and `Outline.sections` (`min_length=1`) are required, and so are `IntakeTurn.message` and `IntakeTurn.isComplete`. `IntakeTurn.spec` defaults to `None`.
- **Unknown/extra fields**: left at Pydantic's default (ignore), the same as the existing models.
- **Side effect worth knowing (no code change needed)**: `controller._spec_block` dumps `spec.model_dump_json()`. Prompts will therefore now also show `"structure": [], "rules": [], "context": ""`, and `"chapter": null` for paper specs. This does not change behavior and no test depends on it. Feature 13 can rely on it.
- **Typing note for later features**: `spec.chapter` is now `Optional`. No src module reads `spec.chapter.*` today (checked with grep); only `tests/unit/test_cli.py` does, on a thesis-chapter spec. Code added in features 13 to 15 must handle `None` for paper specs.

## Tests added (`tests/unit/test_schemas.py`)

How they map to the acceptance criteria:

- Legacy thesis-chapter spec still parses, new fields empty: `test_docspec_legacy_thesis_chapter_parses_with_empty_new_fields` (asserts chapter 3 / "Related Work", `structure == []`, `rules == []`, `context == ""`).
- Default lists are not shared between instances: `test_docspec_new_field_defaults_are_not_shared_between_instances`.
- Paper spec without `chapter` parses: `test_docspec_paper_without_chapter_parses` (`docType == "paper"`, `chapter is None`, title, targetWords).
- Paper spec with a chapter is allowed: `test_docspec_paper_with_chapter_parses`.
- Thesis-chapter spec without `chapter` raises: `test_docspec_thesis_chapter_without_chapter_raises` (also checks the message) and `test_docspec_thesis_chapter_with_null_chapter_raises`.
- structure/rules/context parse to the expected values: `test_docspec_parses_structure_rules_and_context` (two SectionSpecs, one using the defaults `guidance == ""` / `targetWords is None`).
- SectionSpec with `targetWords=0` raises: `test_section_spec_rejects_non_positive_target_words[0, -5]`, plus the nested case `test_docspec_rejects_structure_section_with_zero_target_words`.
- SectionSpec heading checks: `test_section_spec_rejects_blank_heading["", "   "]` and `test_section_spec_defaults`.
- Outline: `test_outline_parses_sections` (concrete values for headings, points and targetWords) and `test_outline_rejects_zero_sections`.
- OutlineSection: `test_outline_section_rejects_non_positive_target_words[0, -1]`, `test_outline_section_rejects_blank_heading["", "\t "]` and `test_outline_section_rejects_missing_target_words`.
- IntakeTurn with `isComplete=true, spec=None` raises: `test_intake_turn_complete_without_spec_raises` (also checks the message) and `test_intake_turn_complete_with_omitted_spec_raises`.
- IntakeTurn happy paths and nested validation: `test_intake_turn_incomplete_without_spec_parses`, `test_intake_turn_complete_with_spec_parses` and `test_intake_turn_rejects_invalid_nested_spec`. The nested DocSpec chapter rule applies inside IntakeTurn.
- Every model exposes `model_json_schema()`:
  - `test_docspec_json_schema_exposes_v2_fields`: docType enum is `{paper, thesis-chapter}`; chapter, structure, rules and context are not required; `SectionSpec` is in `$defs`.
  - `test_outline_json_schema_exposes_property_names`: `minItems == 1`; OutlineSection has heading, points and targetWords.
  - `test_intake_turn_json_schema_exposes_property_names`.

## Verification evidence

Baseline before the change: `uv run pytest tests -q -m "not integration"` → `101 passed`.

```
$ uv run pytest tests/unit/test_schemas.py -q
42 passed in 0.13s                     # 14 existing + 28 new

$ uv run ruff check .
All checks passed!

$ uv run ruff format --check .
29 files already formatted

$ bash init.sh
[OK]   feature_list.json valid (15 features, 10 done, 1 in progress)
129 passed in 1.72s                    # 101 baseline + 28 new; no existing test changed
[OK]   Unit tests passed (integration tests excluded; run them with: pytest -m integration)
[OK]   Environment ready. You can start working.
exit=0
```

Level 1 (unit) applies. This feature has no entrypoint or external service, so no smoke or integration test applies.
