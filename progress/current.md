# Current Session

> This file is cleared when each session closes and its summary moves to
> `history.md`. While working, **keep it updated in real time**, not at
> the end.

## Feature in progress

**None — session stopped here at the user's direction** (work until 17 is
done, then stop). 17 of 19 features are `done`. Still `pending`, not started:
**18 `token_limits`** and **19 `output_naming`**.

17 `heading_numbering` closed `done` (2026-10-10 ~20:40): APPROVED on the
first review, no required changes (`progress/review_heading_numbering.md`);
679 tests green, ruff clean. Acceptance item 2 was amended by the leader
mid-feature to add the dot-dash delimiter (`I.- Introducción`,
`1.- Introducción`). `architecture.md` §2.1 / §6.4 synced. Carry-forwards from
that review, not scheduled:
- CF1 `plain_heading` does not unwrap emphasis after `:` / a spaced dash
  (`## IV: **Resultados**` still reported missing; review mode only).
- CF2 `Capítulo I: Introducción` does not match a required `Introducción` —
  common Peruvian style; whether "Capítulo N:" counts as numbering is the
  user's call.
- CF3 em dash, `(IV) x`, doubled numbers. Low priority.
- CF4 (pre-existing, feature 16) a draft heading with a trailing colon
  (`## I. INTRODUCCIÓN:`) is reported missing by the gate.

Commit `27d76ef` (features 11–16) is on local `master`. `git push origin
master` was REFUSED: HTTP 403, "Permission to JanielFranz/thesis-agents.git
denied to janiel-ns" — the only GitHub account logged in on this machine
(`gh auth status`) is `janiel-ns`, which has no write access to the repo; no
SSH key is registered either. Needs the user (log in as the owner, or add
`janiel-ns` as a collaborator). Not pushed.

15 `cli_two_options` closed `done` (2026-10-10 ~19:50): CHANGES_REQUESTED on
the first review (RC1, RC2), both fixed, APPROVED at the cycle-1 re-review
(`progress/review_cli_two_options.md`); 506 tests green, ruff clean.
14 closed `done`: APPROVED on first review, no required changes
(`progress/review_intake_chat.md`), 386 tests green.

User directives (2026-10-10 ~19:30):
- Work until feature 17 is `done`, then stop. Features 18 and 19 stay
  `pending` in the backlog — do not dispatch them.
- Commit and push the work (repo is single-branch `master`, pushed directly).
  Leader plan: one commit + push when 15 closes, one when 17 closes. The
  user's untracked root files `project.md` and `estado-del-arte-50-fuentes.md`
  are NOT committed (the GitHub repo is public; they are thesis inputs).
- No mutation testing in subagent briefs from here on (the user objected to
  the time it took); unit suite + ruff + reviewer only.

Feature 15 review cycle 1 (2026-10-10 ~19:25): CHANGES_REQUESTED
(`progress/review_cli_two_options.md`) — RC1 `json.JSONDecodeError` missing
from `BACKEND_ERRORS` (empty/invalid 200 body ends in a traceback); RC2 the
reader's blocking fallback loops forever on a truncated UTF-8 tail when the
stream decodes strictly (Windows path; not reachable via fd 0 on Linux).
Implementer resumed with the review as input. Leader actions from that review:
- `.gitignore`: `data/output/` added (architecture §9 said it was ignored; it
  was not).
- `architecture.md` §2.3: spec file name with chapter suffix, `/file` vetting
  rules, `--spec` + chat is an error, menu accepts a mode name, exit codes.
- Feature 18 extended: one typed backend error from the adapter (closes the
  bare-`AttributeError` case, removes the SDK imports from `cli.py`); now also
  depends on 15 and has `cli.py` / `test_cli.py` in its paths.
- New feature **19 `output_naming`** [8, 13, 15]: chapter number in the `.docx`
  name (chapters of one thesis currently overwrite each other), `slugify`
  keeps accented letters, safe stem length.
- Logged, not scheduled: multi-line paste = one message per line; tool gate
  denies paths containing `secret` (*secretaría*); unbounded stdin line
  length; move `ConsoleReader` / `load_attachment` out of `cli.py`.

Leader actions after the feature-14 review (2026-10-10):
- Feature 15 acceptance extended with the review's carry-forwards
  (`format_attachment` for `/file`, EOF = `/quit`, strict-UTF-8 + size-capped
  attachments, backend failure mid-chat, interruptible Ctrl-C, help text).
- Feature 17 extended: public name for the controller's JSON extractor
  (`core/intake.py` + `tests/unit/test_intake.py` added to its paths).
- New feature **18 `token_limits`** [2, 3, 14]: no model request carries a
  token limit for any of the five agents (conventions §4) — confirmed at the
  wire by the reviewer; pre-existing since feature 2.
- `architecture.md` synced: §2.3 confirmation/abort vocabulary (`yes`/`sí`/`si`,
  `/quit`/`/salir`), §4 "five agents", §6.2 what a turn counts.
- NOT done, needs the user: a real-model smoke of the intake chat on the flash
  tier (first contact of `prompts/intake.md` with a real model; needs
  `OPENROUTER_API_KEY` and confirmed slugs; costs real tokens).

Leader (2026-10-10 ~18:55): feature 15 implementer handed back
(`progress/impl_cli_two_options.md`). Re-ran after the hand-back: `bash init.sh`
rc=0 — 497 passed; ruff check/format clean. Reviewer dispatched →
`progress/review_cli_two_options.md`. Two orphaned pytest processes from the
implementer's first mutation pass (timeout killed `uv run` but not its child;
one at 100% CPU for 34 min) were found and killed by the leader; mutation
probing is now capped in subagent briefs (~15 targeted, one pass, process-group
kill on timeout).

Open items raised by the feature-15 implementer, outside its paths — for the
user / backlog, not yet scheduled:
- Chapters of one thesis overwrite each other's `.docx`: `create_mode` names
  the output from the title alone, and a chat spec's title is the thesis title
  (`core/controller.py`, `adapters/formats/__init__.py`). Saved specs are kept
  apart by a chapter suffix, the documents are not.
- `slugify` drops accented letters (*deserción* → `deserci-n`).
- A multi-line paste in the chat is one message (and one agent call) per line,
  counted against `MAX_INTAKE_TURNS`; `/file` is the workaround.
- The agents' tool gate denies any path containing `secret`, which matches
  Spanish *secretaría* (feature 3's `_SECRET_MARKERS`).
- HTTP 200 with a non-JSON body escapes the SDK as a bare `AttributeError`;
  a typed adapter error would be needed to report it cleanly.

Earlier in this session: 16 closed `done` after 1 review cycle
(CHANGES_REQUESTED → fixed → APPROVED), 278 tests green. Leader added follow-up
**17 `heading_numbering`** [16] (Roman section numbers, reference-alias
equivalence in outline comparison, Spanish fallback heading) from the re-review
observations. Paths of 14/15 extended with `.env.example`, `tests/conftest.py`,
`tests/unit/test_config.py` (new env vars must be documented + hermetic).

### Feature 17 notes (implementer)

Feature in progress: 17 — heading_numbering (Roman section numbers in the
shared heading rule, reference-alias equivalence in the outline comparison,
language-derived fallback heading, public JSON extractor)

Plan:
- `core/controller.py`: `extract_json_object` public (private name kept as an
  alias); `core/intake.py` imports the public name — nothing else changes there.
- `core/verify.py`: `normalize_heading()` additionally drops ONE leading
  well-formed Roman numeral followed by a delimiter (`.`, `)`, `:`, ` -`, ` –`)
  and whitespace. Applied to the result of the existing rule, so every pair of
  headings that compared equal before still compares equal (the rule can only
  merge, never split). One shared function for the gate and the controller.
- `core/controller.py`: in the outline comparison the required reference slot
  accepts any recognized reference alias; the matched outline is still written
  with the spec's exact headings. Fallback section heading: Spanish →
  `Desarrollo`, same `_is_spanish()` as the reference heading; `Esp.` → Spanish.
- Tests per acceptance item 6 in `test_verify.py` / `test_controller.py`
  (small hand-picked tables, no mutation runs, no randomized campaign).

Status (2026-10-10): baseline re-confirmed before coding — `uv run pytest tests
-q -m "not integration"` 506 passed. Implementing.

Status (2026-10-10, implemented — awaiting reviewer): feature stays
`in_progress`. `uv run ruff check .` clean, `uv run ruff format --check .` clean
(31 files), `bash init.sh` rc=0 — **630 passed** (506 baseline; `test_verify.py`
42 → 121 cases, `test_controller.py` 78 → 123). No approved assertion changed,
no new dependency, no model, no network. Files changed: `core/verify.py`,
`core/controller.py`, `core/intake.py`, `tests/unit/test_verify.py`,
`tests/unit/test_controller.py`. Report: `progress/impl_heading_numbering.md`.

Decisions for the leader / reviewer (detail in the report, section 1):
- Roman section numbers count from 1 to 39 only (letters I, V, X). `C.`, `D.`,
  `L.`, `MIX:`, `CV:` are never numbers; neither is a real `XL.`.
- A one-word `I` / `V` / `X` before a delimiter is read as a number
  (`V. cholerae` compares as `cholerae`) — the one loose side of the rule.
- The Roman step runs on the result of the old rule, so a pair of headings that
  matched before still matches (argued from the construction, six pairs tested,
  not exhaustive).
- `core/intake.py`: import line, its comment, and the one call site that names
  the helper (`:380`).
- Alias equivalence covers the reference slot only (first required
  reference-type section).
- Same shared rule, two further effects: a Writer body opening with
  `## I. INTRODUCCIÓN` is dropped as a repeated heading; a required
  `VI: Referencias` is now the reference slot.

Still reported missing, as before (not in the acceptance list): an em dash,
`(IV) ...`, `Capítulo I: ...`, emphasis after `IV:`. (`I.- Introducción` was on
this list at the first hand-back; see the amendment below.)
Not verified: no real model run; the new `test_controller.py` tests were not
shown failing on the old sources (the file imports the new names) — a
before/after probe of the same behaviours is in the report. Linux, Python
3.15.0 only. Leader doc follow-up: `architecture.md` §6.4 / §2.1 wording.

Amendment (2026-10-10, leader request — dot-dash delimiter): `.-` is accepted
after a Roman and an Arabic number (`I.- INTRODUCCIÓN`, `1.- Introducción`,
`2.3.- Marco teórico`), also with an en dash or a space between dot and dash
(`I.– x`, `I. - x`); glued to the text it is not (`I.-x`). Consequence that was
not asked for but cannot be avoided: `1 - x` and a bare `- x` compare as `x`
too — the Arabic rule already gave all of them the key of `1.- x`, and keeping
those equal means dropping the leading dash for every one. `plain_heading` got
the matching one-line change (`I.- **Resultados**` → `I.- Resultados`).
`controller.py` needed no change; `VI.- Referencias` is now the reference slot
through the shared rule. `uv run ruff check .` clean, `uv run ruff format
--check .` clean (31 files), `bash init.sh` rc=0 — **679 passed** (630 at the
first hand-back; `test_verify.py` 158 cases, `test_controller.py` 126,
`test_schemas.py` 77 → 86). Feature stays `in_progress`.

Closed (2026-10-10): reviewer APPROVED on the first review with no required
changes (`progress/review_heading_numbering.md`); feature 17 set to `done` in
`feature_list.json`. 679 tests.

### Feature 15 notes (implementer)

Feature in progress: 15 — cli_two_options (`--mode create|chat|review`, numbered
menu, `/file`, spec saved to `data/specs/`, interruptible chat prompt)

Plan:
- `config.py`: `specs_dir` (env `SPECS_DIR`, default `<DATA_DIR>/specs`) and
  `max_attachment_bytes` (env `MAX_ATTACHMENT_BYTES`); both in
  `CONFIG_ENV_VARS` + `.env.example`; `config.py` stays the only env reader.
- `entrypoints/cli.py`: `--mode chat`, `--spec` optional at the parser and
  required in code for create/review; numbered menu (1/2/3, names still
  accepted); chat = `run_intake()` with `ask_user`/`show` bound to
  stdin/stdout → spec saved as JSON in `specs_dir` → `create_mode` unattended.
- `/file <path>` inside the CLI's `ask_user`: vetted (`.md`/`.txt` only, no
  `.env` name, not under `output_dir`, symlinks resolved first, strict UTF-8,
  size cap) and returned as `format_attachment(name, text)`; every refusal
  prints a message and reads another line.
- Interruptible prompt (review ruling 2): cancel-aware reader that polls stdin,
  released when the chat coroutine ends; end of input = `/quit`. Backend
  failures caught by specific SDK exception types only.
- Tests in `tests/unit/test_cli.py` + `tests/unit/test_config.py`; mutation
  probe; offline end-to-end smoke; Ctrl-C measured on a pipe and a pty.

Status (2026-10-10): baseline `bash init.sh` rc=0 — 386 passed; `ruff check`
and `ruff format --check` clean. Probe before coding (real SDK, HTTP faked
in-process, no network) of what a failing backend raises out of `run_intake`:
connection error / timeout / HTTP 401, 402, 404, 429, 500 → subclasses of
`openai.OpenAIError`; HTTP 200 with an error payload or no choices, and a reply
with a tool call → `agents.exceptions.ModelBehaviorError`; HTTP 200 with a
non-JSON body → a bare `AttributeError` (no specific type exists for it).
Implementing.

Status (2026-10-10, implemented — awaiting reviewer): feature stays
`in_progress`. `uv run ruff check .` clean, `uv run ruff format --check .` clean
(31 files), `bash init.sh` rc=0 — **497 passed** (386 baseline; `test_cli.py`
10 → 118 cases, `test_config.py` 30 → 33). Same 497 green with
`OPENROUTER_API_KEY` unset; with `SPECS_DIR` / `MAX_ATTACHMENT_BYTES` exported
(valid and invalid values); with sockets and DNS blocked; and in a scratch copy
with a poisoned root `.env`. No new dependency. Files changed: `cli.py`,
`config.py`, `.env.example`, `tests/conftest.py` (docstring),
`tests/unit/test_cli.py`, `tests/unit/test_config.py` — nothing outside the
feature's paths. Report: `progress/impl_cli_two_options.md`.

Ctrl-C at the chat prompt (acceptance 7) — measured on Linux 7.2.5 x86_64,
Python 3.15.0, real CLI as a subprocess blocked at its first prompt for 1.0 s,
no model call made, time from the signal to process exit, 3 rounds:
- Variant chosen: **cancel-aware reader** (ruling 2, first option). The CLI's
  `ConsoleReader` waits for stdin with `select` in 0.1 s slices and is closed
  when the chat coroutine ends, so the worker thread returns and `asyncio.run`
  re-raises `KeyboardInterrupt`. Not the `os._exit` SIGINT handler: normal
  shutdown, no process-wide handler, testable in-process.
- pipe (left open), SIGINT to the process: rc 130 in 0.24 / 0.24 / 0.24 s.
- pipe (left open), SIGINT to the process group: rc 130 in 0.24 / 0.24 / 0.25 s.
- pty, SIGINT to the process: rc 130 in 0.26 / 0.24 / 0.24 s.
- pty, Ctrl-C keystroke (0x03): rc 130 in 0.24 / 0.24 / 0.24 s; the same after a
  half-typed line.
- launched as `uv run python -m thesis_agents`: pipe rc 130 in 0.21 s (×3); pty
  keystroke rc 130 in 0.26 / 0.25 / 0.24 s.
- Control, `select` made to refuse stdin (what Windows does): still running at
  6.0 s on pipe and pty; rc 130 0.25 s after a following Enter — the behaviour
  before this feature.
- **Platforms NOT run: Windows, macOS, any other POSIX system; Python 3.14.**
  On Windows the CLI falls back to a blocking read, so Ctrl-C is expected to
  still need a following Enter there (simulated on Linux only, never run on
  Windows).

Other measured numbers: 96 of 96 mutations caught on a scratch copy (none
survived, none hung). Offline end-to-end smoke of `--mode chat` (model faked
in-process, then the unmodified CLI against a loopback fake): intake → `/file`
→ refused `.pdf` → correction → `sí` → spec saved → `create_mode` → `.docx`,
exit 0.

Open for the leader (details in the report, section 1 and 11):
- Item 6d is met for every backend failure that has its own exception type;
  HTTP 200 with a non-JSON body surfaces as a bare `AttributeError` and still
  ends in a traceback (exit 1, no `create_mode`). Closing it needs a typed error
  from `adapters/openrouter.py` — adapter NOT edited.
- Chapters of one thesis overwrite each other's `.docx` (output named from the
  title alone, `core/controller.py:1525`) — outside this feature's paths.
- Real-model smoke of the chat still pending (user decision).

Review cycle 1 (2026-10-10): CHANGES_REQUESTED
(`progress/review_cli_two_options.md`), two required changes, both in
`entrypoints/cli.py` + its tests. RC1: `json.JSONDecodeError` (HTTP 200 with an
empty or invalid JSON body) is not in `BACKEND_ERRORS`. RC2: the reader's
blocking fallback does not always make progress on a strictly decoding stream
(a truncated UTF-8 tail loops forever; a bad line drops the valid lines read
with it). Fixing exactly those; reproducing both RC2 inputs before the fix.

Status (2026-10-10, review cycle 1 fixes applied — awaiting re-review): feature
stays `in_progress`. Only `entrypoints/cli.py` and `tests/unit/test_cli.py`
changed in this cycle.
- RC1: `json.JSONDecodeError` added to `BACKEND_ERRORS`. Before: a 200 with an
  empty or invalid JSON body escaped `main` as `JSONDecodeError`; after: exit 1
  with the clear message. `AttributeError` still escapes, its test unchanged.
- RC2: the blocking fallback reads bytes from the stream's `buffer` and decodes
  per line; a buffer-less stream whose own decoding fails raises once and is
  then treated as ended. Both review inputs reproduced through the real
  `cli.main` (select refusing, strict stdin). Before: truncated tail still
  running at 6 s with 1,190,951 notices / 175 MB (killed); bad line first lost
  the valid lines (0 Intake calls). After: both exit 1, 1 notice, 1 Intake
  call, same as the polling path.
- Tests: `test_cli.py` 118 -> 127 cases (review's i, ii, iii plus the RC1 case).
- `uv run ruff check .` clean, `uv run ruff format --check .` clean (31 files),
  `bash init.sh` rc=0 — **506 passed** (497 before).
- Mutations: the leader's later message said to skip them; I had already run
  two short passes on a scratch copy before it arrived (control + 7, all
  caught, none hung) and ran none after.
- Processes: every subprocess with a timeout ran in its own session and was
  ended with `os.killpg`. Checked after the closing run: nothing of mine is
  running. The two pytest processes leaked in the first cycle were my fault
  (reconstructed: the runner's timeout killed `uv` but not the pytest under
  it; and my end-of-run check did not look for pytest).
- Report: section 13 of `progress/impl_cli_two_options.md`; section 1 point 1
  and the D3 table corrected.

Closed (2026-10-10): reviewer APPROVED at the cycle-1 re-review
(`progress/review_cli_two_options.md`, "Re-review (cycle 1)"); feature 15 set to
`done` in `feature_list.json`. 506 tests.

### Feature 14 — leader resume note (2026-10-10 16:20)

The first implementer session was interrupted after writing the code but
before self-verification/report: no `progress/impl_intake_chat.md` exists and
no reviewer ran. State found on resume: `core/intake.py` (614 lines),
`prompts/intake.md`, `build_intake()` in `agents.py`, `INTAKE_TIER` /
`MAX_INTAKE_TURNS` in `config.py` + `.env.example`, 44 tests in
`tests/unit/test_intake.py`; `bash init.sh` rc=0 — 381 passed; `ruff check` and
`ruff format --check` clean. Leader re-dispatched an implementer to audit the
existing work against the acceptance list, close gaps, and write the report.

### Feature 14 notes (implementer)

Feature in progress: 14 — intake_chat (fifth agent `intake` + `core/intake.py`
`run_intake()` bounded chat loop; CLI wiring is feature 15, not built here)

Plan:
- `config.py`: `intake_tier` (env `INTAKE_TIER`, default flash, validated
  against the known tiers at load) and `max_intake_turns` (env
  `MAX_INTAKE_TURNS`, default 30); both in `CONFIG_ENV_VARS` + `.env.example`.
- `agents.py`: `build_intake()` — tier from config, prompt `prompts/intake.md`,
  ZERO tools, `max_turns = 1`; added to `build_agents()` (the four existing
  agents untouched). `prompts/intake.md`: interviewer + exact IntakeTurn/DocSpec
  field description and two JSON examples (kept valid by a test).
- `core/intake.py`: async `run_intake(client, config, *, ask_user, show,
  agents=None) -> DocSpec | None`. One `run_id`; every turn = `run_agent()`
  stage "intake" with the full transcript; reply validated as IntakeTurn with
  bounded retries (controller's `_extract_json_object` + `DEFAULT_MAX_PARSE_RETRIES`);
  summary + explicit confirmation (`yes`/`sí`/`si`), anything else = correction,
  `/quit`/`/salir` aborts; hard cap = `config.max_intake_turns` agent calls.
  Public `format_attachment()` hook for feature 15's `/file`.
- Tests: `tests/unit/test_intake.py` (every acceptance scenario, scripted
  client + fake ask_user/show), additions to `test_agent_definitions.py` and
  `test_config.py` (new env vars documented + hermetic).

Status (2026-10-10): baseline `bash init.sh` green — 278 passed. Probe (scratch,
real SDK `Runner` + fake `Model`, no network): a tool-less agent finishes in
exactly one model request under `max_turns=1`. Implementing.

Status (2026-10-10, resumed session): second implementer picked up the
interrupted work. Baseline re-confirmed — `bash init.sh` rc=0, 381 passed;
`ruff check` / `ruff format --check` clean. Auditing the inherited code against
each acceptance item, then mutation probe + hermeticity runs + report.

Status (2026-10-10, audit finished): no functional defect found in the
production code; the only production edit is 5 docstring lines in
`core/intake.py`. Test gaps closed in `tests/unit/test_intake.py` (an unbounded
chat now fails instead of hanging the suite; +2 tests, +3 invalid-reply cases).
`uv run ruff check .` clean, `uv run ruff format --check .` clean (31 files),
`bash init.sh` rc=0 — 386 passed (381 before). Same 386 green with
`OPENROUTER_API_KEY` unset, with `INTAKE_TIER=pro MAX_INTAKE_TURNS=3` exported,
and with sockets denied. 102 in-memory mutations: 101 caught, 1 equivalent.
Offline smoke on the real SDK (HTTP faked in-process): one model request per
Intake call under `max_turns=1`. Open for the leader: `sí`/`si` also confirm
(acceptance says `yes`); Ctrl-C at the chat prompt needs a following Enter
(carry-forward to 15). Feature stays `in_progress` — awaiting reviewer.
Report: `progress/impl_intake_chat.md`.

Closed (2026-10-10): reviewer APPROVED with no required changes
(`progress/review_intake_chat.md`); feature 14 set to `done` in
`feature_list.json`. `bash init.sh` rc=0 — 386 passed.

Leader (2026-10-10 16:57): re-ran `bash init.sh` after the hand-back — rc=0,
386 passed; ruff check/format clean. Reviewer dispatched, with a ruling
requested on the six open items in the report's §1 (confirmation vocabulary,
Ctrl-C/`to_thread`, private controller import, five-agent `build_agents()`,
`INTAKE_TIER` validated for every mode, missing explicit token limit in
`adapters/openrouter.py`). Review goes to `progress/review_intake_chat.md`.

### Feature 16 (closed) — leader notes

Added by the leader from `progress/review_paper_pipeline.md` observations
1–6 + 8 — chiefly: Spanish reference headings ("Referencias", "Referencias
bibliográficas") were not recognized, producing a duplicate English
"References" list; Markdown noise in required headings. Remaining order:
16 → 14 → 15. (13 closed `done`, 172 tests green.)

### Feature 16 notes (implementer)

Feature in progress: 16 — pipeline_hardening (multilingual reference section,
plain spec headings, public normalize_heading, empty-section guard, paper
fallback heading, hermetic tests, complete .env.example)

Plan:
- `schemas/models.py`: public validation-only `plain_heading()` (ATX open/close
  marks, wrapping emphasis, whitespace) applied by an `AfterValidator` to
  `SectionSpec.heading` and `OutlineSection.heading`; empty → ValidationError.
- `core/verify.py`: public `normalize_heading()` (alias `_normalize_heading`
  kept) that ALSO folds accents (NFKD, combining marks dropped) — deliberate:
  one rule for the structure gate and the controller; quote check unchanged.
- `core/controller.py`: import public names; multilingual (en+es) reference
  aliases compared via the shared normalization; a matched outline is written
  with the spec's EXACT required headings (so accent-folded matches never leak
  a Writer variant); extra Writer-invented reference sections dropped; the
  appended heading = explicit `REFERENCES_HEADING` or language default
  (Spanish → "Referencias"); bounded empty-body re-request for section drafts
  and revisions; paper fallback heading = `FALLBACK_SECTION_HEADING`.
- `config.py`: `references_heading: str | None` (None = not explicitly set),
  `max_empty_section_retries` (env `MAX_EMPTY_SECTION_RETRIES`, default 1),
  `CONFIG_ENV_VARS` tuple of every env name read; `.env.example` lists all.
- Tests: conftest clears every `CONFIG_ENV_VARS` name; controller fixture pins
  tunables; new tests per acceptance item + a nested-pytest hermeticity test.

Status (2026-10-10): baseline `bash init.sh` green — 172 passed. Baseline with
`REFERENCES_HEADING=Bib MAX_OUTLINE_RETRIES=7` exported: 9 failed / 163 passed
(confirms observation 8). Implementing.

Status (2026-10-10): implemented. `uv run ruff check .` clean, `uv run ruff
format --check .` clean (29 files), `bash init.sh` rc=0 — 263 passed (+91).
Same 263 green with `REFERENCES_HEADING=Bib MAX_OUTLINE_RETRIES=7` exported and
with `OPENROUTER_API_KEY` unset; a nested-pytest unit test also proves it.
12 in-memory mutations all caught. No new deps, no prompt changes. One approved
feature-13 assertion changed deliberately (matched outline now written with
the spec's exact headings — see D3 in the report). Leader doc follow-up:
architecture.md §6.4 should say "case/accent/numbering-insensitive". Awaiting
reviewer. Report: `progress/impl_pipeline_hardening.md`.

Review cycle 1 (2026-10-10): CHANGES_REQUESTED
(`progress/review_pipeline_hardening.md`). Fixed RC1 (free-outline reference
section re-headed REFERENCES_HEADING > spec.language, moved last) + RC2 tests;
also obs 2 (gate makes draft headings plain), 3 (emphasis after enumerator),
6 (`esp`), 9 (.env.example placeholder). ruff clean, `bash init.sh` rc=0 —
278 passed (also with REFERENCES_HEADING=Bib MAX_OUTLINE_RETRIES=7 exported).
6 new mutations caught. Awaiting re-review. Report section "Review cycle 1
fixes" in `progress/impl_pipeline_hardening.md`.

### Feature 13 notes (implementer) — APPROVED + closed `done`

Build order adjusted to 13 → 14 → 15 (13 and 14 are independent; 13 first so
feature-12 carry-forwards land while fresh).

Carry-forwards into 13 (from reviews 11/12): controller writes section heading
lines itself (plain `## Heading`, no closing hashes/emphasis); headings inside
code fences are not skipped by verify; `spec.chapter` may be `None`; prompt
strings still say "thesis chapter".

### Feature 13 notes (implementer)

Feature in progress: 13 — paper_pipeline (create_mode → outline JSON →
per-section draft → references → per-section revision)

Plan:
- `config.py`: add `max_outline_retries` (env `MAX_OUTLINE_RETRIES`, default 2)
  and `references_heading` (env `REFERENCES_HEADING`, default "References").
- `core/controller.py`: outline via `_run_structured(..., Outline)`; if
  `spec.structure` set, compare normalized headings (verify's
  `_normalize_heading`, imported, not duplicated) → feed mismatch back, bounded
  retry, then substitute required headings (keep Writer points on matches,
  SectionSpec guidance/targetWords otherwise). One Writer call per section, one
  references call, assembly in code (controller writes `# title` / `## heading`
  lines; a repeated leading heading in a body is stripped). Per-section revision
  on Reviewer/Judge rejection + regenerated references. Judge verdict =
  `verify_required_structure(verify_verdict_quotes(...))`; same in review_mode.
- Prompt strings driven by `spec.docType` (paper vs. one chapter; chapter may be
  None) + an obligations block (rules / required sections / context) in Writer,
  Reviewer and Judge messages; update `prompts/writer.md`, `reviewer.md`,
  `judge.md`.
- `tests/unit/test_controller.py`: scripted client with per-call outputs;
  every acceptance scenario + adapted legacy tests.

Status (2026-10-10): baseline `bash init.sh` green — 146 passed. Implementing.

Status (2026-10-10): implemented. `uv run ruff check .` clean, `uv run ruff
format --check .` clean (29 files), `bash init.sh` rc=0 — 172 passed (146
baseline − 7 old controller tests + 33 new/adapted in `test_controller.py`; also
green with `OPENROUTER_API_KEY` unset). 13 injected mutations all caught by the
new tests. Offline scripted smoke of `create_mode` (paper, 4 required sections,
outline mismatch → retry, 1 review revision round) rendered a .docx with
Heading 1 title, Heading 2 per section, Heading 3 sub-headings. No new deps.
Awaiting reviewer. Report: `progress/impl_paper_pipeline.md`.
Leader carry-forward (outside this feature's paths): `.env.example` should list
the new `MAX_OUTLINE_RETRIES` / `REFERENCES_HEADING` overrides; CLI help text
still says "thesis chapter" (feature 15).

### Feature 12 notes (implementer) — APPROVED + closed `done`

Feature in progress: 12 — structure_verify (verify_required_structure)

Plan:
- `core/verify.py`: add `verify_required_structure(verdict, draft, spec)`;
  draft headings = lines that, once stripped, match `^#{1,3}\s+` (the SAME
  rule `adapters/formats/prose.py` uses to emit Word headings, so the gate
  checks what actually renders as a heading).
- Normalize both sides with the existing `_normalize` (whitespace + casefold)
  plus a leading-section-number strip (`1.`, `2.3`, `2.3.`).
- Missing = required heading not present (count-aware for repeats); order =
  required headings outside one longest common subsequence of
  required-vs-draft headings (minimal set named; extra draft headings allowed).
- Void like the quote check: `approved = verdict.approved and structure_ok`
  (never flips rejected → approved), one reason per offending heading; share a
  small `_adjusted_verdict()` helper with `verify_verdict_quotes` (behavior
  unchanged). Empty `spec.structure` → unchanged copy.
- Tests `test_verify_required_structure_<scenario>` in `tests/unit/test_verify.py`.

Status: baseline `uv run pytest -m "not integration"` = 129 passed. Implementing.

Status (2026-10-10): implemented; `ruff check` clean, `ruff format --check`
clean (29 files), `bash init.sh` green — 146 passed (129 baseline + 17 new;
the 10 existing `verify_verdict_quotes` tests unchanged). Controller wiring
deliberately left to feature 13. Awaiting reviewer. Report:
`progress/impl_structure_verify.md`.

### Done this session
- 16 closed done — `pipeline_hardening` APPROVED on cycle-1 re-review (`progress/review_pipeline_hardening.md`); 278 tests green.
- 13 closed done — `paper_pipeline` APPROVED (`progress/review_paper_pipeline.md`); 172 tests green.
- 12 closed done — `structure_verify` APPROVED (`progress/review_structure_verify.md`); 146 tests green.
- 11 `spec_v2` — APPROVED (`progress/review_spec_v2.md`), closed `done`;
  129 tests green. Reviewer carry-forwards for 13–15: `spec.chapter` may be
  `None` for paper specs; `_spec_block` now emits structure/rules/context;
  CLI help + controller prompt strings still say "thesis chapter".

### Feature 11 notes (implementer)

Plan:
- `schemas/models.py`: widen `DocType` to `"paper" | "thesis-chapter"`; make
  `chapter: Chapter | None = None` with a `model_validator(mode="after")` that
  requires it for `thesis-chapter` (validation only).
- Add `SectionSpec` (`heading` non-empty, `guidance=""`, `targetWords: int|None`
  >0 when set) and optional DocSpec fields `structure=[]`, `rules=[]`,
  `context=""` (default_factory for lists) — legacy JSON unchanged.
- Add `OutlineSection` / `Outline` (min 1 section) and `IntakeTurn`
  (`isComplete=True` requires `spec`, model validator). camelCase wire names.
- Re-export the new models from `schemas/__init__.py`.
- Extend `tests/unit/test_schemas.py` with concrete-value tests + every listed
  ValidationError case; baseline 101 tests must stay green.

Status (2026-10-10): implemented; `ruff check` clean, `ruff format --check`
clean, `bash init.sh` green — 129 passed (101 baseline + 28 new). Awaiting
reviewer. Report: `progress/impl_spec_v2.md`.

## Refactor: two options (2026-10-10)

User request: the CLI offers two generation options —
1. **create** (existing, unchanged in spirit): generate the **whole paper**
   (not one chapter) from a DocSpec file. Nothing else.
2. **chat** (new): an LLM interviewer gathers context, required structure and
   university rules (typed, or a `.md`/`.txt` guidelines file via `/file`),
   shows the proposed DocSpec, user confirms with `yes`, spec saved to
   `data/specs/`, then the same unattended create pipeline runs.
`review` stays as is.

User decisions (AskUserQuestion): LLM interviewer · human interaction before
the run only (pipeline stays unattended) · chat deliverable = thesis chapter ·
rules from chat + .md/.txt files (no PDF parsing, no new secret).

Leader design decisions: whole-paper generation drafts and revises ONE SECTION
PER CALL from a structured Outline (avoids output-limit truncation and
long-document shrinkage on rewrite); required structure checked in code
(`verify_required_structure`, voids the verdict like the quote check); Intake
agent = 5th agent, flash tier, zero tools, pre-run only.

Backlog added (architecture.md §1, §2.1, §2.3, §3, §5, §6.2, §6.4, §8 updated):
- 11 `spec_v2`          [5]          — docType paper|thesis-chapter, structure/rules/context, Outline, IntakeTurn
- 12 `structure_verify` [7,11]       — verify_required_structure()
- 13 `paper_pipeline`   [9,11,12]    — outline JSON → per-section draft → references → per-section revision
- 14 `intake_chat`      [3,11]       — intake agent + core/intake.py run_intake()
- 15 `cli_two_options`  [10,13,14]   — --mode create|chat|review, menu, /file, save spec

Build order: 11 → 12 → 14 → 13 → 15 (one at a time; implementer → reviewer).

## Previous status

BACKLOG features 1–10 `done`. 101 tests passing. Full detail in
`progress/history.md` (2026-07-13 entries).

## Pipeline status

Assembled and runnable end-to-end (unit-tested with mocked models):
`uv run python -m thesis_agents --spec <DocSpec.json> --mode create|review
[--input <file>]`. A REAL run additionally needs: the OpenRouter model slugs
verified, an `OPENROUTER_API_KEY` in `.env`, populated `data/` inputs, and the
integration path exercised (`uv run pytest -m integration` — none written yet).

  Plan:
  - `entrypoints/cli.py`: `main(argv) -> int`; argparse `--spec` (required),
    `--mode {create,review}` (prompt if omitted), `--input` (review),
    `--env-file` (overridable so tests never read the real repo `.env`).
  - `.env` loaded via a tiny stdlib parser (no new dep); writes `os.environ`
    without overriding existing vars; config.py stays the only env *reader*.
  - DocSpec validated at the boundary (read spec JSON → `DocSpec.model_validate`)
    BEFORE building any client/controller call; invalid → clear error, rc!=0.
  - Build `OpenRouterClient` via module-level `build_client(config)` (mockable);
    `asyncio.run(create_mode/review_mode)`; print output path + approved.
  - `__main__.py`: `raise SystemExit(main())` for `python -m thesis_agents`.
  - `test_cli.py`: create dispatch, review dispatch (+doc text), invalid-spec
    boundary (no controller call), interactive mode prompt (stdin mocked).

## Backlog expanded — features 5–10 added (2026-07-13)

Added the six features that make the pipeline runnable end-to-end. `init.sh`:
10 features, 4 done, 0 in progress, deps valid (each dep strictly earlier + no
unknowns). Eligible now: **5 `schemas`** and **6 `rubric`** (both deps=[1] done).

Dependency chain (→ = depends on):
- 5 `schemas`   [1]              — DocSpec/Review/Verdict/CriterionScore + JSON schemas (adds pydantic)
- 6 `rubric`    [1]              — fixed 6-criterion rubric + rubric_to_text()
- 7 `verify`    [5,6]            — verify_verdict_quotes() + recomputed all(score>=threshold)
- 8 `formats`   [5]              — render_to_format switch; prose.py docx (adds python-docx); slides.py stub
- 9 `controller`[3,4,5,6,7,8]    — create_mode/review_mode state machines; unattended; loop caps
- 10 `cli`      [5,9]            — --spec/--mode/--input, .env load, `python -m thesis_agents`

Suggested build order: 5 → 6 → 7 → 8 → 9 → 10 (5 & 6 could run first in either
order). Awaiting user go-ahead to start dispatching, or to sanity-check the
acceptance criteria first.

## Carried-forward risks / housekeeping (non-blocking)

- Model slug existence (`qwen/qwen3.7-plus`, `deepseek-v4-*`) NOT independently
  confirmed on OpenRouter — re-verify before any integration run (config-driven;
  one-line env override fixes a wrong slug).
- Dev deps `pytest`/`ruff` use `>=`, not exact pins — future tidy.
- Stray root `main.py` (PyCharm sample) ruff-excluded rather than deleted.
- `_SECRET_MARKERS` guardrail hardening idea (feature-3 reviewer note).
- `verify.py` min-length guard measures RAW quote length, not normalized —
  a future pass could use `len(_normalize(quote))` (feature-7 reviewer note;
  does NOT admit fabricated text).

## Log

- 2026-07-13: features 1, 2, 3, 4 all completed + approved (implementer →
  independent reviewer → done). writer→qwen_plus drift reconciled. Create-mode
  human checkpoints removed from architecture. Backlog complete; paused for
  user decision on next features.
- 2026-10-10: feature 11 `spec_v2` approved by the reviewer
  (`progress/review_spec_v2.md`) and marked `done`. `bash init.sh` is green:
  129 passed, 11 of 15 features done, 0 in progress.
