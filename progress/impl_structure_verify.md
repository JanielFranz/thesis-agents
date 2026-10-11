# Implementer report — feature 12 `structure_verify`

Status: implemented and verified; **awaiting reviewer** (NOT marked `done`).

## Files touched (only the feature's `paths`)

- `src/thesis_agents/core/verify.py`
- `tests/unit/test_verify.py`

(Plus the harness file `progress/current.md` and this report.)

## What changed

### `core/verify.py`

- **New public function** `verify_required_structure(verdict: Verdict, draft: str, spec: DocSpec) -> Verdict`.
  - `spec.structure` empty → no-op (returns an unchanged validated copy: same
    `approved`, same `reasons`).
  - Draft headings = lines that, after `.strip()`, match `^#{1,3}\s+(.*)$`.
  - Each required `SectionSpec.heading` and each draft heading are compared via
    `_normalize_heading()` = existing `_normalize()` (collapse whitespace, strip,
    casefold) + removal of ONE leading section number (`1.`, `2`, `2.3`, `2.3.`).
  - Order: required headings must appear as a subsequence of the draft headings
    (extra draft headings such as subsections or a References section are
    allowed in between/around).
  - For each offending required heading ONE reason is appended, naming it:
    - `Verdict voided: required section heading '<heading>' is missing from the draft (expected as a #, ## or ### Markdown heading).`
    - `Verdict voided: required section heading '<heading>' is out of order (required position <i> of <n>).`
  - `approved = verdict.approved and structure_ok`, so it can only void an
    approval, never grant one. Input verdict is not mutated; scores are copied.
- **New private helpers**: `_normalize_heading`, `_draft_headings`,
  `_in_order_matches` (LCS), `_adjusted_verdict`, plus the module constants
  `_HEADING_RE` and `_SECTION_NUMBER_RE`.
- **Shared helper (reuse, no behavior change)**: the `Verdict(approved=…,
  perCriterionScores=list(…), reasons=…)` construction at the end of
  `verify_verdict_quotes` was moved into `_adjusted_verdict()`, which both
  checks now use. `verify_verdict_quotes` logic and its 10 tests are unchanged
  (the only removed test lines are the module docstring's first line and the
  import lines, which were widened).
- Module docstring extended to document the required-structure check (§6.4).

## Design decisions

1. **What counts as a heading = what the renderer renders as a heading.** The
   heading regex matches the rule `adapters/formats/prose.py` uses to emit Word
   headings (`^(#{1,3})\s+(.*)$` on the stripped line). So the gate checks
   exactly the headings the delivered `.docx` will show. Consequences, by
   design: `####`+ and `##Heading` (no space) do not count; a heading mention in
   body text or a bullet does not count. The regex is redefined in `core/`
   instead of importing the renderer's private `_HEADING_RE`, to avoid
   coupling core to an adapter's private name.
2. **Numbering normalization** `^\d+(?:\.\d+)*(?:\.\s*|\s+)(?=\S)` on the
   already-normalized text: the digits must be followed by a `.` and/or
   whitespace (so `3D Reconstruction` is NOT stripped to `d reconstruction`),
   and something must follow (so a bare `1.` stays `1.`). It is applied
   symmetrically to required and draft headings, so a required `4. Discussion`
   also matches `## Discussion`.
3. **Minimal out-of-order attribution via LCS.** The longest common subsequence
   of required vs. draft headings is the largest set already in order. A
   required heading off the LCS is *out of order* if an unconsumed draft
   heading has its text, otherwise *missing*. A greedy scan would, for a
   heading moved to the end, flag every heading it jumped over; the LCS flags
   only the moved one (tested). Ties prefer keeping the earlier required heading
   in order, so results are deterministic. Repeated required headings are
   count-aware (a heading required twice must appear twice; tested).
4. **One reason per heading** (leader instruction), using the original
   `SectionSpec.heading` text (not the normalized key) so the Writer sees the
   exact required wording.
5. **Composition, not recomputation.** The function does not re-run thresholds
   or quote checks; it is meant to run after `verify_verdict_quotes` (tested
   composition). Wiring it into the controller belongs to feature 13
   (`paper_pipeline`) and was NOT done here.
6. No new dependency (stdlib `re`, `collections.Counter`); `core/` stays pure
   (no env, I/O, network or logging — same as the existing quote check).

## Acceptance → tests

All new tests are named `test_verify_required_structure_<scenario>` and assert
exact `approved` and exact `reasons` lists.

| Acceptance item | Test(s) |
|---|---|
| all present in order keeps approved | `..._all_present_in_order_stays_approved` (with extra `#`/`###` headings interleaved; scores preserved) |
| missing heading voids, named in reasons | `..._missing_heading_voids_with_heading_named`, `..._each_missing_heading_gets_a_reason` |
| out-of-order voids | `..._out_of_order_voids`, `..._out_of_order_names_only_moved_heading` |
| numbering/case differences still match | `..._numbering_and_case_differences_still_match` (`## 2. Methodology` vs `methodology`, `# 1 INTRODUCTION`, `###   2.3.   results  `, required `4. Discussion`), `..._ignores_leading_section_numbers[4 params]`, `..._number_glued_to_word_is_not_stripped` |
| empty structure is a no-op | `..._empty_structure_is_noop` (approved and rejected verdicts, reasons unchanged) |
| already-rejected stays rejected | `..._rejected_verdict_stays_rejected` (structure OK → still rejected, no reason added; structure broken → still rejected, reason appended) |
| typed Verdict, input not mutated | `..._input_verdict_is_not_mutated` |
| heading must be a #/##/### heading | `..._non_heading_mentions_do_not_count` (body mention, `####`, `##NoSpace`, bullet) |
| repeated required heading | `..._repeated_heading_needs_each_occurrence` |
| composes with quote check | `..._composes_after_quote_check` |
| existing `verify_verdict_quotes` unchanged | the 10 pre-existing tests pass unmodified |

## Verification evidence

```
$ uv run ruff check .
All checks passed!

$ uv run ruff format --check .
29 files already formatted

$ uv run pytest tests/unit/test_verify.py -q -k "not required_structure"
10 passed, 17 deselected in 0.08s

$ uv run pytest tests/unit/test_verify.py -q -k "required_structure"
17 passed, 10 deselected in 0.11s

$ bash init.sh
[OK]   feature_list.json valid (15 features, 11 done, 1 in progress)
146 passed in 1.78s
[OK]   Unit tests passed (integration tests excluded; run them with: pytest -m integration)
[OK]   Environment ready. You can start working.
```

Test count: 129 (baseline) → 146 (+17: 14 new test functions, one
parametrized ×4). No network, filesystem or env touched by the new tests.

## Notes for downstream features

- Feature 13 (`paper_pipeline`) should call
  `verify_required_structure(verify_verdict_quotes(raw, draft), draft, spec)`
  in create mode. Whether review mode should apply it is a feature-13/15
  decision (review mode's spec may carry no `structure`, in which case it is a
  no-op anyway).
- Headings decorated with Markdown emphasis (`## **Methods**`) or a closing
  hash sequence (`## Methods ##`) do NOT match — consistent with the renderer,
  which would print those characters literally in the Word heading.
