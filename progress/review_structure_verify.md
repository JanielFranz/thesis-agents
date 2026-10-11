APPROVED

# Review — feature 12 structure_verify
**Verdict:** APPROVED

Scope reviewed: `git diff -- src/thesis_agents/core/verify.py tests/unit/test_verify.py`,
`progress/impl_structure_verify.md`, and `progress/current.md`. Feature 11's schema changes are
already approved and were not re-judged. Dependencies 7 (`verify`) and 11 (`spec_v2`) are both
`done`.

## Checks run by the reviewer (uv only)
- `uv run ruff check .` → `All checks passed!` (rc 0)
- `uv run ruff format --check .` → `29 files already formatted` (rc 0)
- `bash init.sh` → rc 0. Output: `feature_list.json valid (15 features, 11 done, 1 in progress)`,
  `146 passed`, `[OK] Environment ready`.
- `uv run pytest tests/unit/test_verify.py -q -k "not required_structure"` → `10 passed` (the original quote-check tests).
- Edge-case probe (`uv run python` scratch script). The results are under criterion 1 below.
- Randomized property check: 20,000 random required/draft heading lists over a 5-letter alphabet,
  each run with an approved and a rejected input verdict. For every case:
  - `_in_order_matches` returns pairs that are strictly increasing in both indices, with length
    equal to a brute-force LCS.
  - `result.approved == input.approved and is_subsequence(required, draft_headings)`.
  - The original reasons are preserved first, followed by exactly one appended reason per
    offending heading.
  - A rejected input never comes back approved.
  
  All 20,000 cases passed.

## Acceptance criteria
1. "verify_required_structure(verdict, draft, spec) … every spec.structure heading appears as a
   Markdown heading (#, ##, ###) in the draft, in the required order (case, surrounding whitespace,
   leading numbering '1.' / '2.3' ignored). Empty structure always passes." → **met**
   - `core/verify.py` defines `verify_required_structure`. `_HEADING_RE = ^#{1,3}\s+(.*)$` runs
     on each stripped line, the same rule as `adapters/formats/prose.py:27/63-67`.
     `_normalize_heading` = `_normalize` (collapse whitespace, strip, casefold) plus one
     leading `^\d+(?:\.\d+)*(?:\.\s*|\s+)(?=\S)`.
   - Probe results: `1. Intro`, `2.3 Intro`, `2.3. Intro`, `  2.3.1   Intro ` → `intro`;
     `3D Recon` → `3d recon` (not stripped); `2.Methods` → `methods`; numbering on the required
     side (`2.3. Methods`) matches `## Methods`. CRLF, tab separator, indented `   ## Intro`,
     internal multiple spaces, and Unicode casefold (`STRASSE` vs `straße`) all match.
   - Prefix cases are compared strictly: required `Results` vs `## Results and Discussion`
     (and the reverse) → missing. Duplicate draft headings → still approved. `####` → not a
     heading (missing). Setext headings → not a heading. Each of these is consistent with what the
     renderer emits as a Word heading.
   - Empty `structure` → unchanged copy (test `..._empty_structure_is_noop`, and the probe).
2. "Any missing or out-of-order required heading VOIDS the verdict exactly like the quote check:
   approved forced false, a reason naming each heading appended; returns typed Verdict; never flips
   rejected → approved." → **met**
   - `approved=verdict.approved and structure_ok`. The function returns a new `Verdict` through
     the shared `_adjusted_verdict`.
   - Reasons use the original `SectionSpec.heading` text, with one reason per heading
     (missing / out of order with its required position).
   - The property check above proves the voiding condition and that a rejected input is never
     approved. Probes: swap A/B → only `A` is flagged out of order; full reversal of 4 headings
     → 3 are flagged (minimal); missing + misplaced → both are named.
3. "Existing verify_verdict_quotes() behavior and tests are unchanged." → **met**
   - The only change inside `verify_verdict_quotes` is that its final `Verdict(...)`
     construction moved verbatim into `_adjusted_verdict()`, with identical fields.
   - The removed test lines are only the module docstring's first line and the two import lines.
     All 10 original test functions are byte-identical and pass.
4. "Unit tests assert: in-order keeps approved; missing voids with heading named; out-of-order
   voids; '## 2. Methodology' vs 'methodology' matches; empty structure no-op; rejected stays
   rejected." → **met**
   - Each case has its own test: `test_verify_required_structure_all_present_in_order_stays_approved`,
     `..._missing_heading_voids_with_heading_named`, `..._out_of_order_voids`,
     `..._numbering_and_case_differences_still_match` (contains exactly `## 2. Methodology` vs
     `methodology`), `..._empty_structure_is_noop`, and `..._rejected_verdict_stays_rejected`.
   - Every new test asserts the exact `approved` value and the exact `reasons` list, not just
     "no exception". There are 14 new functions, one of which is parametrized ×4, for 17 test
     cases in total.
5. "uv run ruff check . clean; bash init.sh green." → **met** (see checks above; 146 passed).

## Checkpoints
- C1: [x] All base harness files and the 3 rules exist. `bash init.sh` exit 0.
- C2: [x] Exactly one feature is `in_progress` (12). Its `depends_on` [7, 11] are both `done`.
  All `done` features' tests pass (146 green). `progress/current.md` describes the active session.
  It also still carries stale 2026-07-13 sections ("Pipeline status" plan block, "Backlog
  expanded — features 5–10"); the leader should prune these at session close (non-blocking,
  leader-owned file).
- C3: [x] Layering holds: `core/verify.py` imports only `re`, `collections`, `core.rubric` and
  `schemas.models`. There is no adapter, entrypoint, env, I/O, network or logging, so `core/`
  stays pure. The heading regex is deliberately redefined rather than importing the renderer's
  private name. Typed `Verdict` in/out. No paths, hosts, model names or secrets. No new
  dependencies (`pyproject.toml`/`uv.lock` untouched). The dev deps `pytest>=`/`ruff>=` predate
  this feature and are already tracked in current.md. No `print(` or `TODO` in either file.
- C4: [x] `tests/unit/test_verify.py` mirrors the module. Tests assert concrete
  `approved`/`reasons`/`perCriterionScores`. The new tests use no network, filesystem or env.
  `uv run pytest -m "not integration"` → 146 passed.
- C5: [x] No stray artifacts. Untracked files are `progress/impl_*.md` / `review_spec_v2.md`
  (expected) and the user-content `project.md` / `state-of-the-art-sources.md`. Those two
  predate this work, as the prior review also noted. Feature 12 is correctly still `in_progress`
  pending this review. The new public function is documented in architecture §3/§6.4 and the
  module docstring. Reminder to the leader: add a `progress/history.md` entry at session close
  (the last entry is 2026-07-13).

## Required Changes
None.

## Non-blocking observations (carry forward to feature 13 `paper_pipeline`)
1. **Fenced code blocks are not skipped.** A `# ...` / `## ...` line inside a code fence counts
   as a draft heading. This matches `prose.py`, which also has no fence handling and would render
   it as a Word heading. Extra headings can never cause a false void (proven by the property
   check). The only risk is a negligible false pass when a code comment's text equals a missing
   required heading.
2. **Closing-hash and emphasised headings are voided as missing.** Both `## Intro ##` (a valid
   CommonMark ATX closing sequence) and `## **Intro**` are treated as missing. This is the
   fail-safe direction and consistent with the renderer, which would print `##` / `**` literally
   in the `.docx` heading. Feature 13's Writer prompt should require plain `## Heading` lines, or
   a later pass should strip closing hashes in both the renderer and this check.
3. **`_HEADING_RE` is duplicated.** The same regex lives in `core/verify.py` and
   `adapters/formats/prose.py`, so the two can drift. Consider adding a parity test, or moving
   the pattern to a shared lower-layer constant later.
4. **Number-stripping edge cases outside the acceptance scope:**
   - `1) Intro`, Roman numerals and `Chapter 2:` are not stripped.
   - `## 3.5 Million Users` normalizes to `million users`. This is applied to both sides, so it
     is harmless.
   - `2.3Methods` → `3methods` (degenerate).
5. **Wiring.** As the implementer notes, wiring belongs to feature 13: create mode should run
   `verify_required_structure(verify_verdict_quotes(raw, draft), draft, spec)`.
