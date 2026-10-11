# Feature 14 — `intake_chat` — implementer report

**Date:** 2026-10-10 (resumed session; the first implementer session was
interrupted after writing the code and before any self-verification).
**Status:** implemented and self-verified. Feature 14 stays `in_progress` in
`feature_list.json` — awaiting the reviewer. Nothing was marked `done`.

**Bottom line.** I audited the inherited implementation against every
acceptance item and found **no functional defect in the production code**. The
gaps were in the tests: two regressions that make the chat unbounded hung the
suite instead of failing it, and four behaviours were not pinned by any test.
All are fixed in `tests/unit/test_intake.py`. The only production edit is five
docstring lines in `core/intake.py`. Final state: `ruff check` clean,
`ruff format --check` clean, `bash init.sh` rc=0 — **386 passed** (381 before).

---

## 1. Read this first — decisions for the leader / reviewer

These are inherited design choices or measured facts that I deliberately did
**not** change, because each is a decision rather than a bug.

1. **Confirmation vocabulary is wider than the acceptance text.** Acceptance
   item 4 and architecture §2.3 say `'yes'` confirms and "any other text is a
   correction". The code also accepts `sí` and `si` (whole answer, trimmed,
   case-folded, NFC) — `core/intake.py:141`. The prompt shown to the user says
   `(sí / yes)`. It is reasonable for a Spanish-speaking student, but it departs
   from the letter of the criterion. If only `yes` is wanted, it is a one-line
   change (`CONFIRM_WORDS`) plus the test `test_confirmation_and_quit_vocabulary`.
   `/salir` is likewise accepted next to `/quit` (`core/intake.py:140`).
2. **Ctrl-C at the chat prompt needs a following Enter (measured) — carry-forward
   to feature 15.** `run_intake` calls `ask_user` through `asyncio.to_thread`
   (conventions §3: never block the event loop). A scratch probe ran the real
   `run_intake` with an `ask_user` blocked on `sys.stdin.readline()` and sent
   SIGINT: the process was **still running 5.0 s later** and exited (rc 130,
   `KeyboardInterrupt` reaching the caller) only after a line arrived on stdin,
   because `asyncio.run` waits for the worker thread. I documented this in the
   caller contract (`core/intake.py:56-60`) and changed no behaviour. The
   alternatives are a design choice, so it belongs to the leader: calling
   `ask_user` on the loop thread goes against conventions §3 as written, and a
   daemon thread is something I did not test (I expect it to be fragile at
   interpreter shutdown). `/quit` works as specified.
3. **`core/intake.py` imports a private controller helper**,
   `_extract_json_object` (`core/intake.py:112-117`), together with the public
   `DEFAULT_MAX_PARSE_RETRIES`, `new_run_id` and `run_agent`. Making the helper
   public means editing `core/controller.py`, which is outside this feature's
   boundary. See D1 below for why `_run_structured` is not reused.
4. **`build_agents()` now returns five definitions** (`agents.py:174`), so
   `create_mode` / `review_mode` also build the (unused there) Intake agent.
   The four generation builders are AST-identical to `HEAD` (section 7).
5. **An invalid `INTAKE_TIER` fails `load_config()` for every mode**, including
   `create` and `review`, which never use the Intake agent (`config.py:287-300`).
   This is the "fail loudly at startup" choice; a typo cannot reach the backend.
6. **Pre-existing, outside my paths:** in the offline smoke run (section 8) the
   HTTP request body of an Intake call carries only `messages` and `model` — no
   explicit token limit. I observed this for the Intake agent only; from reading
   the code, the other four go through the same `run_stage`, which sets no model
   settings, so I expect the same there. Conventions §4 asks for explicit token
   limits. That lives in `adapters/openrouter.py` (feature 2).
7. **Doc wording (leader-owned):** architecture §2.3 says the user types `yes`;
   the code also takes `sí`/`si` (item 1). §2.3 / §6.2 call the bound "turns";
   the implemented unit is one Intake agent call (see D3).

**Not verified by anything in this report:** how a real model behaves with
`prompts/intake.md`. No integration test exists and no network call was made, so
whether the flash tier reliably returns valid `IntakeTurn` JSON is untested.

---

## 2. Files

| File | State |
|---|---|
| `src/thesis_agents/core/intake.py` | inherited (614 lines); **+5 docstring lines** this session (Ctrl-C note in the caller contract) → 619 lines. No code change. |
| `tests/unit/test_intake.py` | inherited (44 test functions / 82 cases); **strengthened** this session → 46 functions / 87 cases. |
| `prompts/intake.md` | inherited, unchanged this session. |
| `src/thesis_agents/agents.py` | inherited, unchanged this session (`build_intake`, `INTAKE_MAX_TURNS`). |
| `config.py`, `.env.example`, `tests/conftest.py` | inherited, unchanged this session. |
| `tests/unit/test_agent_definitions.py`, `tests/unit/test_config.py` | inherited, unchanged this session. |
| `progress/current.md` | status lines added. |

Unchanged, verified by SHA-256 before/after this session: `core/controller.py`,
`core/verify.py`, `schemas/models.py`, `entrypoints/cli.py`,
`feature_list.json`, and every inherited file listed above as unchanged. File
modification times show that nothing outside feature 14's `paths` was touched
after feature 16 closed (15:44): `controller.py` 15:09, `verify.py` 15:09,
`models.py` 15:09, `cli.py` 12:38. No new dependency.

---

## 3. Acceptance audit, item by item

### Item 1 — a fifth agent `intake`: tier from config, prompt file, NO tools; the four unchanged

- Code: `agents.py:136-156` (`build_intake`): `model_for_tier(config.intake_tier)`
  (148), `tools=[]` (149), `load_prompt("intake")` (147), `tier=config.intake_tier`
  (153), `max_turns=INTAKE_MAX_TURNS` = 1 (155, constant at 57). Registered in
  `build_agents` (174).
- Config: `config.py:77` `DEFAULT_INTAKE_TIER = TIER_FLASH`; `config.py:111`
  `INTAKE_TIER`; validated against `KNOWN_TIERS` (44) by `_env_tier` (287-300);
  loaded at 373.
- Tests (`tests/unit/test_agent_definitions.py`):
  - `test_intake_agent_has_configured_tier_and_zero_tools` (177) — tier `flash`,
    model slug of the flash tier, `tools == []`, `handoffs == []`,
    `mcp_servers == []`, `output_type is None`, `max_turns == 1`.
  - `test_intake_tier_follows_config[pro|qwen_plus|flash]` (198).
  - `test_intake_does_not_change_the_four_pipeline_agents` (210) — tool sets,
    tiers, slugs, prompts and turn caps of the four agents with
    `INTAKE_TIER=pro` exported.
  - `test_build_agents_defines_the_five_agents` (172),
    `test_prompts_are_loaded_from_files` (148).
  - End to end through the real `OpenRouterClient`:
    `test_run_intake_builds_only_the_tool_less_intake_agent_by_default`
    (`test_intake.py:1161`), `test_run_intake_uses_the_configured_intake_tier` (1190).

### Item 2 — `prompts/intake.md`

- Interviewer for one thesis chapter: lines 3-13. Focused follow-ups: 22-24.
  What to ask (chapter, required sections, rules, audience, language, length,
  citation style): table at 33-42. "Never invent": 49-60. Attached files: 62-80
  (says the agent has no tools, 78). Finishing with `isComplete = true` and the
  full spec, and how to apply a correction: 116-130. Output contract (one JSON
  object, every field described, `docType` always `"thesis-chapter"` at 148,
  two JSON examples): 132-211.
- No native structured output: the agent has `output_type is None` (test above);
  the reply is validated in code (item 3).
- Tests: `test_intake_prompt_embeds_the_exact_reply_fields` (237, every
  `IntakeTurn` / `DocSpec` / `SectionSpec` / `Chapter` field),
  `test_intake_prompt_examples_are_valid_intake_turns` (251),
  `test_intake_prompt_states_the_interview_rules` (275) in
  `test_agent_definitions.py`; `test_intake_prompt_examples_pass_the_chat_validation`
  (`test_intake.py:1344`) feeds the prompt's own examples through `run_intake`.

### Item 3 — `run_intake(client, config, *, ask_user, show, agents=None) -> DocSpec | None`

- Signature: `core/intake.py:503-510`. Injected I/O: `ask_user` is only called
  at 554, `show` only receives text; the module has no `print`, `input`, `sys`
  or `os` (section 7).
- Full transcript each turn through `run_agent`: `_turn_prompt` (345-355) renders
  every transcript entry; the single `run_agent` call site is 464-471 with
  `stage=STAGE_INTAKE` (129) and `run_id=self.run_id`; one `new_run_id()` per
  chat (535); `trace_dir=config.trace_dir`.
- Validation with bounded retries: `_parse_turn` (371-407) on
  `_extract_json_object`; `_Chat.next_turn` (449-497) makes at most
  `1 + DEFAULT_MAX_PARSE_RETRIES` attempts and feeds the problem back
  (`_correction_block`, 358).
- Tests (`test_intake.py`):
  - `test_run_intake_sends_the_full_transcript_every_turn` (368).
  - `test_run_intake_prompt_is_exactly_the_transcript_plus_the_turn_task` (411,
    **new**) — full-string equality of the first two prompts.
  - `test_run_intake_threads_one_run_id_and_traces_every_call` (1044) — one
    `run_agent` log line per call, one `run_id`, stage and agent `intake`, one
    trace file with one record per call.
  - `test_run_intake_unparseable_reply_is_retried` (735) and
    `test_run_intake_invalid_reply_is_rejected_in_code_and_retried` (913, 15 cases).
  - `test_run_intake_never_touches_stdin_or_stdout` (1212),
    `test_run_intake_runs_ask_user_off_the_event_loop_thread` (1229).

### Item 4 — summary, explicit confirmation, correction, `/quit`

- Summary: `format_spec_summary` (298-339), rendered in code from the validated
  spec — title, chapter, type and format, language, audience, target words,
  citation style, sections in order with guidance and word targets, rules,
  requirements, context, notes. Shown at 585, before the confirmation prompt.
- Confirmation: 560-563 (only while a proposal is on screen). Any other text:
  the proposal is withdrawn (574), the text is appended to the transcript (575)
  and sent to the agent. `/quit`: 557-559 returns `None`.
- Tests:
  - `test_run_intake_confirmed_chat_returns_the_docspec` (308) — every `DocSpec`
    field, structure headings, rules, 3 agent calls, the prompts asked, and
    exactly what was shown.
  - `test_run_intake_shows_the_summary_before_asking_for_confirmation` (442) —
    event order `show, ask, agent, show, show, ask` and every listed field.
  - `test_run_intake_correction_after_summary_goes_to_agent_and_chat_continues`
    (501) — the correction is message 3 of the second prompt, after the proposal
    it corrects; the returned spec is the corrected one; both summaries shown.
  - `test_run_intake_any_other_answer_at_confirmation_is_a_correction` (538, 7
    cases incl. `ok`, `no`, `yes please`, `yes.`).
  - `test_run_intake_yes_outside_confirmation_is_an_ordinary_answer` (552),
    `test_run_intake_follow_up_question_withdraws_the_proposal` (571),
    `test_run_intake_draft_spec_on_an_unfinished_turn_is_not_a_proposal` (596, **new**).
  - `/quit`: `..._quit_at_first_prompt_returns_none` (629),
    `..._quit_mid_chat_returns_none` (640), `..._quit_at_confirmation_returns_none` (654).
  - `test_format_spec_summary_lists_every_field_in_order` (1363) and two more
    summary tests (1404, 1429).

### Item 5 — bounded by `config.max_intake_turns`; no pipeline stage

- Config: `config.py:85` default 30, env `MAX_INTAKE_TURNS` (112), loaded at 374,
  in `CONFIG_ENV_VARS` (136-137), documented in `.env.example:35-42`.
- Code: `is_exhausted` (445-447); checked at the top of each loop iteration
  (546), after the confirm check (564) and before every attempt (460). Every
  agent call and every empty input uses one turn. A negative cap is clamped to 0
  (537).
- No pipeline stage: one `run_agent` call site, always the Intake agent
  (section 7); the module references no `create_mode`, `review_mode`,
  `render_to_format` or `build_agents`.
- Tests:
  - `test_run_intake_turn_cap_returns_none_after_exactly_max_agent_calls[1|4|30]`
    (668) — `None`, exactly `cap` agent calls, exactly `cap` asks, cap notice last.
  - `..._proposal_on_the_last_turn_can_still_be_confirmed` (687),
    `..._correction_on_the_last_turn_ends_the_chat` (704),
    `..._non_positive_cap_makes_no_call_and_asks_nothing[0|-3]` (721),
    `..._parse_retries_count_against_the_turn_cap` (799),
    `..._endless_empty_input_terminates_without_a_call` (988),
    `..._endless_empty_input_at_confirmation_terminates` (1001).
  - `test_run_intake_runs_only_the_intake_agent` (1021),
    `test_intake_module_exposes_no_pipeline_workflow` (1039).
  - Config: `test_load_config_intake_tunables_defaults_and_overrides`
    (`test_config.py:173`), `test_load_config_rejects_non_integer_retry_caps[MAX_INTAKE_TURNS]` (161).

### Item 6 — the six named unit-test scenarios

| Scenario | Test | Proven to fail when broken by |
|---|---|---|
| confirmed chat → DocSpec with expected structure/rules | `test_run_intake_confirmed_chat_returns_the_docspec` | I01 |
| correction after the summary is sent to the agent, chat continues | `test_run_intake_correction_after_summary_goes_to_agent_and_chat_continues` | I03, I04, I32 |
| `/quit` → `None` | `test_run_intake_quit_at_first_prompt/mid_chat/at_confirmation_returns_none` | I10, I12 |
| cap → `None` after exactly `max_intake_turns` calls | `test_run_intake_turn_cap_returns_none_after_exactly_max_agent_calls` | I13, I14 |
| unparseable reply retried | `test_run_intake_unparseable_reply_is_retried` | I21, I23 |
| configured tier and zero tools | `test_intake_agent_has_configured_tier_and_zero_tools`, `test_intake_tier_follows_config` | A01, A02, A03 |

All fakes are in-process: scripted client, scripted `ask_user`, list-backed
`show`. No network (section 6, run E).

### Item 7 — `ruff check` clean, `bash init.sh` green

See section 9.

---

## 4. Defects and gaps found in the inherited work

Production code: none found. Evidence beyond the unit suite is in section 8
(3000 random chats against an independent model; the real SDK end to end).

Test gaps, all fixed in `tests/unit/test_intake.py`:

| # | Gap in the inherited tests | How it showed | Fix |
|---|---|---|---|
| G1 | A chat that never terminates did not fail a test — it **hung the suite**. With the cap disabled (mutation I14) the pytest process ran 420 s until my runner killed it, its recorded lists growing the whole time. Same for I50 (empty input not counted) and one test under I18. | mutation probe | `_FakeUser` now fails after `MAX_SCRIPTED_ASKS` (300) asks (lines 87, 218). I14, I18 and I50 now go red in about 2 s. |
| G2 | Nothing pinned that an unfinished turn (`isComplete = false`) carrying a valid draft spec is **not** offered for confirmation. | S03 survived | new `test_run_intake_draft_spec_on_an_unfinished_turn_is_not_a_proposal` (596) |
| G3 | Only a blank `title` was tested; blank `language`, `audience` and `citationStyle` in a completed spec were not. | S02 survived | 3 new cases in `test_run_intake_invalid_reply_is_rejected_in_code_and_retried` |
| G4 | "Messages are sent verbatim" (module contract) and the exact prompt text were only checked by substring. | S07 survived | new `test_run_intake_prompt_is_exactly_the_transcript_plus_the_turn_task` (411), full-string equality with an untrimmed, mixed-case message |
| G5 | The `intake_reply_unreadable` warning (conventions §5) was never asserted. | S01 survived | `test_run_intake_unparseable_after_retries_shows_notice_and_continues` (762) now asserts the warning sequence and its fields |

Documentation gap, fixed: the caller contract did not mention the Ctrl-C
behaviour of item 2 in section 1 (`core/intake.py:56-60`).

---

## 5. Design decisions worth a reviewer's attention

- **D1 — reuse of controller helpers.** The chat goes through the controller's
  `run_agent` (same log line, same trace file) and its `_extract_json_object`,
  and takes its retry count from `DEFAULT_MAX_PARSE_RETRIES`. It does not call
  `_run_structured`, because that loop reports neither how many calls it made
  (each must count against the turn cap) nor why validation failed (the problem
  is fed back to the agent on the retry).
- **D2 — validation beyond the schema, in code** (`_parse_turn`, 371-407): a
  completed spec must be `thesis-chapter` + `docx` with non-blank `title`,
  `language`, `audience`, `citationStyle` and chapter title; an unfinished turn
  must have a non-empty message. A model slip therefore cannot reach the
  pipeline (`pptx` cannot even be rendered).
- **D3 — what a "turn" is.** Every Intake agent call uses one turn, re-requests
  included, and the agent runs with `max_turns = 1` and no tools, so
  `max_intake_turns` is also the maximum number of model requests. An empty
  input is never sent but uses a turn too; that is what guarantees termination
  whatever `ask_user` returns.
- **D4 — the last turn.** A proposal that arrives on the last turn can still be
  confirmed (confirming costs no agent call); a correction at that point ends
  the chat with `None`.
- **D5 — unreadable reply.** After the bounded attempts the user sees a notice,
  the message stays in the transcript, the old proposal is withdrawn, and the
  chat continues.
- **D6 — the summary is rendered in code from the validated spec**, never the
  agent's paraphrase; fixed texts are bilingual (Spanish, then English) because
  the user's language is not known in code before a spec exists.
- **D7 — hook for feature 15.** `format_attachment(file_name, content)` (255)
  wraps a file's text in the label and delimiters that `prompts/intake.md`
  names; the CLI's own `ask_user` returns that text for a `/file` line. A test
  keeps prompt and code in sync, and another proves a file whose whole text is
  `yes` or `/quit` is never taken for a command.
- **D8 — `ask_user` runs in a worker thread** (conventions §3). Consequence:
  item 2 of section 1.

---

## 6. Hermeticity

| Run | Environment | Result |
|---|---|---|
| A | `OPENROUTER_API_KEY` unset | 386 passed, rc 0 |
| B | `INTAKE_TIER=pro MAX_INTAKE_TURNS=3` | 386 passed, rc 0 |
| C | key unset, `INTAKE_TIER=bogus-tier MAX_INTAKE_TURNS=not-a-number` (values that make `load_config()` raise if they leak) | 386 passed, rc 0 |
| D | key unset, `INTAKE_TIER=qwen_plus MAX_INTAKE_TURNS=0 REFERENCES_HEADING=Bib MAX_OUTLINE_RETRIES=7 MAX_EMPTY_SECTION_RETRIES=5 MAX_REVIEW_PASSES=9 MAX_JUDGE_RETRIES=0 MAX_TURNS=1 OPENROUTER_MODEL_FLASH=x/y THESIS_TRACE_ENABLED=false DATA_DIR=/nonexistent` | 386 passed, rc 0 |
| E | key unset, plus a scratch plugin that makes `socket.connect`, `connect_ex`, `create_connection` and `getaddrinfo` raise (also active in the nested run) | 386 passed, rc 0 |

All with `uv run pytest tests -q -m "not integration"`.

- `INTAKE_TIER` and `MAX_INTAKE_TURNS` are in `CONFIG_ENV_VARS`
  (`config.py:136-137`) — `test_config_env_vars_is_exactly_what_load_config_reads`.
- Both are documented in `.env.example:39,42`, commented out, with their
  defaults — `test_env_example_documents_every_config_env_var`,
  `test_env_example_is_commented_out_and_has_no_secret_value`.
- `tests/conftest.py:26` clears every name in `CONFIG_ENV_VARS` —
  `test_isolate_env_clears_every_config_env_var`, and
  `test_suite_passes_with_tunables_exported_in_the_shell` re-runs the suite with
  both exported.
- The repository has no `.env` file. `uv run pytest -m integration` collects
  nothing (386 deselected): no integration test exists yet.

---

## 7. Layering check

AST scan of `src/thesis_agents/core/intake.py`:

- Imports: `asyncio`, `json`, `logging`, `unicodedata`, `collections.abc`,
  `dataclasses`, `pathlib`, `typing`, `pydantic`, `config.AppConfig`,
  `adapters.openrouter.OpenRouterClient`, `agents.{AgentDefinition, build_intake}`,
  `core.controller.{DEFAULT_MAX_PARSE_RETRIES, _extract_json_object, new_run_id, run_agent}`,
  `schemas.models.{DocSpec, IntakeTurn}`. **No `entrypoints`, no `os`, no `sys`.**
- Calls to `print` / `input` / `open`: none. Attributes `environ`, `getenv`,
  `stdin`, `stdout`, `stderr`: none. File writes in the module: none (trace
  records are written by `run_agent`).
- `run_agent` call sites: exactly one, with `agent=self.agent` and
  `stage=STAGE_INTAKE`. Names `create_mode`, `review_mode`, `render_to_format`,
  `build_agents`, `_run_structured`, `build_researcher/writer/reviewer/judge`:
  not referenced.
- `os.environ` is read only in `config.py` (the CLI's `.env` loader writes it;
  that is feature 10).
- `agents.py` against `HEAD`: `AgentDefinition`, `load_prompt`,
  `build_researcher`, `build_writer`, `build_reviewer`, `build_judge` have
  **identical ASTs**. New: `build_intake`. Changed: `build_agents` (adds the
  fifth entry). Every removed line is a docstring or comment line.

---

## 8. Probes beyond the unit suite (scratch scripts, outside the repo)

- **Real SDK, end to end, offline.** Real `Runner`, real
  `OpenAIChatCompletionsModel`, real `OpenRouterClient`, real `build_intake`
  (no `agents` injected) and real `run_intake`; only the wire is faked with
  `httpx.MockTransport`, so no socket is opened. Script: garbage reply →
  question → proposal → correction → corrected proposal → `sí`. Result for both
  `flash` and `pro`: confirmed spec with `targetWords == 2500`, **4 HTTP
  requests for 4 agent calls** (so `max_turns = 1` finishes a tool-less call in
  one request, no `MaxTurnsExceeded`), model slug of the configured tier, no
  `tools` and no `response_format` in the body, messages = system (the prompt
  file) + user (the transcript), the retry carrying `## Correction required`,
  and one trace file with 4 records under one `run_id`.
- **Randomized state-machine check.** 3000 random chats (replies: garbage,
  question, unfinished turn with a draft spec, proposal, invalid proposal;
  answers: text, empty, confirm words, quit, corrections; cap from -1 to 7)
  compared with an independent model written from the documented contract:
  identical returned spec, agent-call count and ask count in all 3000 (428 ended
  confirmed, 2572 without a spec). Also held in every chat: never more agent
  calls than the cap, no garbage shown or sent, no command or empty message sent.
- **Ctrl-C probe** — see section 1, item 2.

---

## 9. Mutation probe

**Method** (same as features 13 and 16: no repository file is modified). A
scratch pytest plugin applies one mutation in memory per run. For Python
modules, a meta-path finder swaps the loader for one that reads the real source,
applies an exact-string edit (each must match exactly once) and compiles it in
memory; for `prompts/intake.md` and `.env.example`, `Path.read_text` returns the
edited text. Each run records that the mutated code was really loaded (true for
all 102). Each run executes `test_intake.py`, `test_agent_definitions.py` and
`test_config.py`; the mutations marked "nested" also run the whole suite
including the nested shell-export test.

**Controls** (plugin loaded, no mutation): 143 passed on the three files, 386
passed on the whole suite.

**Result on the final tests: 102 mutations, 101 caught, 1 equivalent, 0
survivors.** No run took longer than 2.3 s, so nothing is "caught" by a hang.

**Result on the inherited tests** (before my changes): 4 survivors (S01, S02,
S03, S07), 2 detected only because my probe's alarm stopped a non-terminating
test (I14, I50), 1 partly so (I18), 1 equivalent (S09). These are gaps G1-G5.

**Equivalent mutant.** S09 passes `include_input=True` to pydantic's `errors()`;
`_problem_text` only reads `loc` and `msg`, so the output cannot change.

"Red" is the number of failing test cases in the run.

| # | File | Mutation | Red | A test that catches it |
|---|---|---|---|---|
| I01 | core/intake.py | confirming returns None instead of the proposed DocSpec | 31 | `test_run_intake_confirmed_chat_returns_the_docspec` |
| I02 | core/intake.py | a confirm word confirms even when no proposal is on screen | 4 | `test_run_intake_yes_outside_confirmation_is_an_ordinary_answer` |
| I03 | core/intake.py | ANY answer at the confirmation prompt confirms (not only yes) | 18 | `test_run_intake_correction_after_summary_goes_to_agent_and_chat_continues` |
| I04 | core/intake.py | a correction after the summary is dropped, never sent to the agent | 15 | `test_run_intake_correction_after_summary_goes_to_agent_and_chat_continues` |
| I05 | core/intake.py | the proposal is not withdrawn when the user sends a correction | 2 | `test_run_intake_follow_up_question_withdraws_the_proposal` |
| I06 | core/intake.py | commands compared without case-folding | 7 | `test_run_intake_accepts_confirmation_words` |
| I07 | core/intake.py | commands compared without NFC normalization | 1 | `test_run_intake_accepts_confirmation_words` |
| I08 | core/intake.py | commands compared without trimming whitespace | 6 | `test_run_intake_accepts_confirmation_words` |
| I09 | core/intake.py | `yes` is no longer a confirm word (only sí/si) | 20 | `test_confirmation_and_quit_vocabulary` |
| I10 | core/intake.py | `/quit` is not interpreted (sent to the agent like any message) | 37 | `test_run_intake_quit_mid_chat_returns_none` |
| I11 | core/intake.py | `/salir` is not a quit command | 5 | `test_confirmation_and_quit_vocabulary` |
| I12 | core/intake.py | `/quit` returns the pending proposal instead of None | 9 | `test_run_intake_quit_at_confirmation_returns_none` |
| I13 | core/intake.py | turn cap off by one (cap + 1 agent calls) | 11 | `test_run_intake_turn_cap_returns_none_after_exactly_max_agent_calls` |
| I14 | core/intake.py | turn cap never reached (chat is unbounded) | 11 | `test_run_intake_turn_cap_returns_none_after_exactly_max_agent_calls` |
| I15 | core/intake.py | re-requests after an invalid reply do not count against the cap | 2 | `test_run_intake_parse_retries_count_against_the_turn_cap` |
| I16 | core/intake.py | the retry loop may exceed the cap (no cap check per attempt) | 1 | `test_run_intake_parse_retries_count_against_the_turn_cap` |
| I17 | core/intake.py | a proposal that arrives on the last turn is discarded | 3 | `test_run_intake_proposal_on_the_last_turn_can_still_be_confirmed` |
| I18 | core/intake.py | a correction on the last turn is not ended by the cap check | 2 | `test_run_intake_correction_on_the_last_turn_ends_the_chat` |
| I19 | core/intake.py | the cap returns the last proposal instead of None | 2 | `test_run_intake_correction_on_the_last_turn_ends_the_chat` |
| I20 | core/intake.py | a negative `max_intake_turns` is not clamped to 0 | 1 | `test_run_intake_non_positive_cap_makes_no_call_and_asks_nothing` |
| I21 | core/intake.py | an unparseable reply is NOT retried | 20 | `test_run_intake_unparseable_reply_is_retried` |
| I22 | core/intake.py | one more retry than `DEFAULT_MAX_PARSE_RETRIES` allows | 4 | `test_run_intake_parse_retries_count_against_the_turn_cap` |
| I23 | core/intake.py | the retry does not feed the validation problem back | 16 | `test_run_intake_unparseable_reply_is_retried` |
| I24 | core/intake.py | a discarded (invalid) reply leaks into the transcript | 2 | `test_run_intake_unparseable_reply_is_retried` |
| I25 | core/intake.py | an unreadable reply (after retries) crashes the chat | 3 | `test_run_intake_parse_retries_count_against_the_turn_cap` |
| I26 | core/intake.py | a completed spec with docType `paper` is accepted | 1 | `test_run_intake_invalid_reply_is_rejected_in_code_and_retried` |
| I27 | core/intake.py | a completed spec with format `pptx` is accepted | 1 | `test_run_intake_invalid_reply_is_rejected_in_code_and_retried` |
| I28 | core/intake.py | blank required text fields are accepted in a completed spec | 5 | `test_run_intake_invalid_reply_is_rejected_in_code_and_retried` |
| I29 | core/intake.py | an unfinished turn with an empty message is accepted | 1 | `test_run_intake_invalid_reply_is_rejected_in_code_and_retried` |
| I30 | core/intake.py | only the latest message is sent (not the full transcript) | 14 | `test_run_intake_sends_the_full_transcript_every_turn` |
| I31 | core/intake.py | the agent's own replies are not recorded in the transcript | 12 | `test_run_intake_sends_the_full_transcript_every_turn` |
| I32 | core/intake.py | the user's message is altered (case-folded) before it is sent | 8 | `test_run_intake_correction_after_summary_goes_to_agent_and_chat_continues` |
| I33 | core/intake.py | a fresh run_id per agent call instead of one per chat | 1 | `test_run_intake_threads_one_run_id_and_traces_every_call` |
| I34 | core/intake.py | the stage is not named `intake` | 2 | `test_run_intake_runs_only_the_intake_agent` |
| I35 | core/intake.py | the chat is not traced (`trace_dir` not passed to `run_agent`) | 1 | `test_run_intake_threads_one_run_id_and_traces_every_call` |
| I36 | core/intake.py | a second, non-intake stage runs from inside `run_intake` | 31 | `test_run_intake_runs_only_the_intake_agent` |
| I37 | core/intake.py | the completion log line carries message text | 1 | `test_run_intake_threads_one_run_id_and_traces_every_call` |
| I38 | core/intake.py | the summary is not shown before the confirmation prompt | 4 | `test_run_intake_shows_the_summary_before_asking_for_confirmation` |
| I39 | core/intake.py | the summary omits the rules | 2 | `test_format_spec_summary_lists_every_field_in_order` |
| I40 | core/intake.py | the summary omits the required sections | 2 | `test_format_spec_summary_lists_every_field_in_order` |
| I41 | core/intake.py | the summary lists the sections in reverse order | 2 | `test_format_spec_summary_lists_every_field_in_order` |
| I42 | core/intake.py | the summary omits the title | 3 | `test_format_spec_summary_marks_empty_parts_as_none` |
| I43 | core/intake.py | the summary omits the chapter | 3 | `test_format_spec_summary_handles_a_spec_without_chapter` |
| I44 | core/intake.py | the summary omits the language | 2 | `test_format_spec_summary_lists_every_field_in_order` |
| I45 | core/intake.py | the summary omits the target words | 4 | `test_format_spec_summary_lists_every_field_in_order` |
| I46 | core/intake.py | the summary omits the citation style | 2 | `test_format_spec_summary_lists_every_field_in_order` |
| I47 | core/intake.py | `ask_user` is called on the event-loop thread | 1 | `test_run_intake_runs_ask_user_off_the_event_loop_thread` |
| I48 | core/intake.py | `run_intake` prints to stdout itself | 1 | `test_run_intake_never_touches_stdin_or_stdout` |
| I49 | core/intake.py | an empty input is sent to the agent | 3 | `test_run_intake_empty_input_is_not_sent_to_the_agent` |
| I50 | core/intake.py | an empty input does not use up a turn (endless empty input never ends) | 2 | `test_run_intake_endless_empty_input_terminates_without_a_call` |
| I51 | core/intake.py | the attachment label differs from the one the prompt names | 2 | `test_format_attachment_labels_the_file_text` |
| I52 | core/intake.py | an injected `agents` mapping is ignored (always builds its own) | 78 | `test_run_intake_runs_only_the_intake_agent` |
| A01 | agents.py | the intake agent gets the read tools | 5 | `test_intake_agent_has_configured_tier_and_zero_tools` |
| A02 | agents.py | intake tier hard-coded to flash (`INTAKE_TIER` ignored) | 4 | `test_intake_tier_follows_config` |
| A03 | agents.py | intake tier hard-coded to pro (default is no longer flash) | 4 | `test_intake_agent_has_configured_tier_and_zero_tools` |
| A04 | agents.py | `AgentDefinition.tier` (what `run_stage` routes on) ignores `INTAKE_TIER` | 4 | `test_run_intake_uses_the_configured_intake_tier` |
| A05 | agents.py | the Agent's own model ignores `INTAKE_TIER` | 2 | `test_intake_tier_follows_config` |
| A06 | agents.py | the intake agent has no `max_turns = 1` cap | 2 | `test_intake_agent_has_configured_tier_and_zero_tools` |
| A07 | agents.py | the intake agent loads another agent's prompt file | 2 | `test_prompts_are_loaded_from_files` |
| A08 | agents.py | `build_agents` does not define the intake agent | 4 | `test_build_agents_defines_the_five_agents` |
| A09 | agents.py | the intake agent gets a native `output_type` | 1 | `test_intake_agent_has_configured_tier_and_zero_tools` |
| A10 | agents.py | an existing agent changed: the Reviewer gains the write tools | 2 | `test_intake_does_not_change_the_four_pipeline_agents` |
| A11 | agents.py | an existing agent changed: the Writer's tier follows `INTAKE_TIER` | 2 | `test_intake_does_not_change_the_four_pipeline_agents` |
| A12 | agents.py | an existing agent changed: the Judge loses its `max_turns = 3` cap | 2 | `test_intake_does_not_change_the_four_pipeline_agents` |
| C01 | config.py | the default turn cap changes (30 → 31) | 2 | `test_load_config_intake_tunables_defaults_and_overrides` |
| C02 | config.py | the default intake tier is pro, not flash | 4 | `test_intake_agent_has_configured_tier_and_zero_tools` |
| C03 | config.py | an unknown `INTAKE_TIER` is not rejected at load | 3 | `test_load_config_unknown_intake_tier_fails_loudly` |
| C04 | config.py | the intake env names are missing from `CONFIG_ENV_VARS` (so not cleared) | 2 · 3 incl. nested | `test_config_env_vars_is_exactly_what_load_config_reads` |
| C05 | config.py | `MAX_INTAKE_TURNS` in the environment is ignored | 3 | `test_load_config_intake_tunables_defaults_and_overrides` |
| C06 | config.py | `INTAKE_TIER` in the environment is ignored | 10 | `test_load_config_intake_tunables_defaults_and_overrides` |
| C07 | config.py | `INTAKE_TIER` is not trimmed / lower-cased | 3 | `test_load_config_intake_tier_is_trimmed_and_case_insensitive` |
| C08 | config.py | a non-integer `MAX_INTAKE_TURNS` silently falls back to the default | 1 | `test_load_config_rejects_non_integer_retry_caps` |
| K01 | tests/conftest.py | the conftest stops clearing the intake env vars | 0 plain · 1 nested · 3 with the vars exported | `test_suite_passes_with_tunables_exported_in_the_shell`, `test_isolate_env_clears_every_config_env_var` |
| P01 | prompts/intake.md | the prompt no longer describes the `rules` field | 1 | `test_intake_prompt_embeds_the_exact_reply_fields` |
| P02 | prompts/intake.md | the prompt's final example proposes docType `paper` | 2 | `test_intake_prompt_examples_are_valid_intake_turns` |
| P03 | prompts/intake.md | the prompt names a different attachment label than the code emits | 1 | `test_intake_prompt_names_the_attachment_label_and_delimiters` |
| P04 | prompts/intake.md | the prompt's first example is not valid JSON | 2 | `test_intake_prompt_examples_are_valid_intake_turns` |
| P05 | prompts/intake.md | the prompt no longer says the agent has no tools | 1 | `test_intake_prompt_states_the_interview_rules` |
| P06 | prompts/intake.md | the prompt no longer asks about the citation style | 1 | `test_intake_prompt_states_the_interview_rules` |
| P07 | prompts/intake.md | the prompt no longer fixes docType to `thesis-chapter` | 1 | `test_intake_prompt_embeds_the_exact_reply_fields` |
| P08 | prompts/intake.md | the prompt's final example leaves a DocSpec field out (`context`) | 1 | `test_intake_prompt_examples_are_valid_intake_turns` |
| E01 | .env.example | `INTAKE_TIER` is not documented | 2 | `test_env_example_documents_every_config_env_var` |
| E02 | .env.example | a wrong `MAX_INTAKE_TURNS` default is documented | 1 | `test_env_example_is_commented_out_and_has_no_secret_value` |
| E03 | .env.example | an active (uncommented) `INTAKE_TIER` line | 2 | `test_env_example_is_commented_out_and_has_no_secret_value` |
| S01 | core/intake.py | no warning is logged when every attempt at a reply failed | 1 | `test_run_intake_unparseable_after_retries_shows_notice_and_continues` |
| S02 | core/intake.py | blank language / audience / citationStyle accepted in a completed spec | 3 | `test_run_intake_invalid_reply_is_rejected_in_code_and_retried` |
| S03 | core/intake.py | an unfinished turn that carries a draft spec is offered for confirmation | 1 | `test_run_intake_draft_spec_on_an_unfinished_turn_is_not_a_proposal` |
| S04 | core/intake.py | the confirmation and ordinary prompts are swapped | 43 | `test_run_intake_confirmed_chat_returns_the_docspec` |
| S05 | core/intake.py | only schema errors are retried (a reply with no JSON crashes the chat) | 14 | `test_run_intake_unparseable_reply_is_retried` |
| S06 | core/intake.py | the per-turn task instruction is missing from the prompt | 2 | `test_run_intake_prompt_is_exactly_the_transcript_plus_the_turn_task` |
| S07 | core/intake.py | the user's message is trimmed before it is sent (not verbatim) | 1 | `test_run_intake_prompt_is_exactly_the_transcript_plus_the_turn_task` |
| S08 | core/intake.py | the agent's message is not shown to the user | 18 | `test_run_intake_confirmed_chat_returns_the_docspec` |
| S09 | core/intake.py | the retry feedback asks pydantic to include the rejected input | 0 | — equivalent (see above) |
| S10 | core/intake.py | the transcript labels do not tell the user from the assistant | 2 | `test_run_intake_sends_the_full_transcript_every_turn` |
| S11 | core/intake.py | the opening text is not shown | 9 | `test_run_intake_confirmed_chat_returns_the_docspec` |
| S12 | core/intake.py | the invalid-reply warning is not logged | 2 | `test_run_intake_threads_one_run_id_and_traces_every_call` |
| S13 | agents.py | the intake agent can hand off to another agent | 2 | `test_intake_agent_has_configured_tier_and_zero_tools` |
| S14 | config.py | `KNOWN_TIERS` no longer lists qwen_plus | 3 | `test_known_tiers_are_exactly_the_configured_model_tiers` |
| S15 | core/intake.py | a chapter with a blank title is accepted in a completed spec | 1 | `test_run_intake_invalid_reply_is_rejected_in_code_and_retried` |
| S16 | core/intake.py | the summary omits the audience | 2 | `test_format_spec_summary_lists_every_field_in_order` |
| S17 | core/intake.py | the summary omits the content requirements | 1 | `test_format_spec_summary_lists_every_field_in_order` |
| S18 | core/intake.py | the summary omits per-section guidance and word targets | 2 | `test_format_spec_summary_lists_every_field_in_order` |

---

## 10. Final commands (all through `uv` / `init.sh`)

| Command | Result |
|---|---|
| Baseline on resume: `bash init.sh` | rc 0 — 381 passed |
| `uv run ruff check .` | `All checks passed!` (rc 0) |
| `uv run ruff format --check .` | `31 files already formatted` (rc 0) |
| `bash init.sh` (re-run after the last edit of any file) | rc 0 — `feature_list.json valid (17 features, 14 done, 1 in progress)`, **386 passed**, `[OK] Environment ready` |
| Hermeticity runs A-E (section 6) | 386 passed each, rc 0 |
| `uv run pytest tests -q -m integration` | 386 deselected (no integration test exists) |

Test count 381 → 386 (+5, all in `test_intake.py`: 2 new tests, 3 new invalid-reply
cases). Per file now: `test_intake.py` 87, `test_agent_definitions.py` 27,
`test_config.py` 30, `test_controller.py` 78, `test_schemas.py` 77,
`test_verify.py` 42, `test_formats.py` 13, `test_cli.py` 10, `test_rubric.py` 8,
`test_agent_result_logging.py` 7, `test_openrouter_client.py` 7.

Environment: Python 3.15.0, uv 0.13.0, pytest 9.1.1, openai-agents 0.18.2.

Scratch material (plugin, mutation table, probes, result files) is outside the
repository, in the session scratchpad under `.../scratchpad/f14/`; it is
session-scoped and may not survive. No stray file was left in the repository:
`git status --short` shows the same 32 entries as at the start plus this report.
