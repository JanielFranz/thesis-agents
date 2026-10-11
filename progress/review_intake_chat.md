# Review — feature 14 intake_chat

**Verdict:** APPROVED

Reviewed 2026-10-10 on Python 3.15.0, uv 0.13.0, Linux. Dependencies 3 and 11 are `done`.

All seven acceptance items are met with executable evidence that I re-ran myself. I found no defect in the production code and no required change. `bash init.sh` is green with **386 passed**; `uv run ruff check .` and `uv run ruff format --check .` are clean.

Three things the leader should know before closing:

1. **One acceptance sentence is met in substance, not to the letter.** Item 4 says "any other text is treated as a correction"; the code also confirms on `sí` / `si` (and aborts on `/salir`). I rule this acceptable as is (ruling 1). It needs a wording sync in `architecture.md` §2.3, which is the leader's file.
2. **Ctrl-C at a blocked prompt does nothing until Enter is pressed, and a second Ctrl-C does not help either** (measured). No clean fix exists inside `core/intake.py`; a tested fix on the CLI side is given in ruling 2 and carried to feature 15.
3. **No model request carries a token limit, for any of the five agents** (measured at the wire). This predates feature 14 and sits outside its paths and outside feature 15's paths, so it needs its own backlog item (ruling 6).

Nothing in this review was verified against a real model: there is no integration test, and I made no network call. Whether the flash tier reliably returns valid `IntakeTurn` JSON from `prompts/intake.md` is still untested.

---

## Scope check

- Reviewed: `src/thesis_agents/core/intake.py` (new, 619 lines), `prompts/intake.md` (new), `tests/unit/test_intake.py` (new, 46 test functions / 87 cases), and the feature-14 additions in `src/thesis_agents/agents.py`, `config.py`, `.env.example`, `tests/conftest.py`, `tests/unit/test_agent_definitions.py`, `tests/unit/test_config.py`.
- Not reviewed: the uncommitted, already-approved work of features 11, 12, 13 and 16 in the same working tree.
- `src/thesis_agents/adapters/`, `src/thesis_agents/entrypoints/`, `pyproject.toml` and `uv.lock` have no uncommitted change. No dependency was added.
- I changed no repository file except this review. `git status --short` after my work equals the snapshot I took at the start plus this file, and the SHA-256 of the eleven files I hashed at the start is unchanged.

## Acceptance criteria

1. **"A fifth agent, 'intake', is defined in agents.py: model tier from config (INTAKE_TIER, default 'flash'), system prompt in prompts/intake.md, and NO tools. The existing four agents are unchanged."** → **met**
   - `agents.py:136-156` `build_intake`: prompt from file (`:147`), model from `config.intake_tier` (`:148`), `tools=[]` (`:149`), routing tier (`:153`), `max_turns=INTAKE_MAX_TURNS` = 1 (`:155`, constant at `:57`).
   - `config.py:77` default `flash`; `config.py:287-300` `_env_tier` validates against `KNOWN_TIERS` (`:44`); loaded at `:373`.
   - Wire-level evidence (my probe: real SDK `Runner`, real `OpenRouterClient`, real `build_intake`, HTTP faked in-process): every Intake request body has exactly the keys `messages` and `model`. There is no `tools`, no `tool_choice`, no `response_format`. The model slug follows the tier (`deepseek/deepseek-v4-flash` by default, `deepseek/deepseek-v4-pro` with tier `pro`).
   - "Four unchanged": comparing `agents.py` with `HEAD` by AST (docstrings removed), `build_researcher`, `build_writer`, `build_reviewer`, `build_judge`, `AgentDefinition` and `load_prompt` are identical; `build_intake` is new; `build_agents` gains the fifth entry.
   - Tests: `test_agent_definitions.py:177`, `:198`, `:210`, `:172`; `test_intake.py:1161`, `:1190`.

2. **"prompts/intake.md instructs an interviewer … when it has enough, return isComplete=true with a full DocSpec (docType 'thesis-chapter', structure/rules/context filled). Every reply is IntakeTurn JSON (prompted schema + code-side validation, never native tool-call JSON)."** → **met**
   - Interviewer for one thesis chapter `prompts/intake.md:3-13`; one or two focused questions `:22-24`; the topics to establish (chapter, required sections, rules, audience, language, length, citation style) `:33-42`; finishing with `isComplete = true` and the full spec `:116-125`; `docType` always `"thesis-chapter"` `:148`, `format` always `"docx"` `:149`; one JSON object and nothing else `:134-135`.
   - Prompt and code agree. Both JSON examples in the prompt pass the chat's own validator `_parse_turn` (my probe, and `test_intake.py:1344`). The attachment label and both delimiters in `prompts/intake.md:64-67` are the constants at `core/intake.py:150-152` (`test_intake.py:1336`). Every `IntakeTurn`, `DocSpec`, `SectionSpec` and `Chapter` field is described (`test_agent_definitions.py:237`).
   - No native structured output: `output_type is None` (`test_agent_definitions.py:191`) and no `response_format` in the request body (my probe).

3. **"core/intake.py exposes run_intake(client, config, *, ask_user, show, agents=None) -> DocSpec | None … injected callables … full transcript via run_agent() (one run_id for the whole chat; logged/traced like other stages) … validates the reply as IntakeTurn with bounded retries."** → **met**
   - Signature `core/intake.py:503-510`. `ask_user` is called only at `:554`; `show` only receives text.
   - Full transcript every call: `_turn_prompt` `:345-355`. Single `run_agent` call site `:464-471` with `stage="intake"`, one `run_id` created at `:535`, `trace_dir=config.trace_dir` at `:536`.
   - Validation in code: `_parse_turn` `:371-407`. Retries: `next_turn` `:449-497`, at most `1 + DEFAULT_MAX_PARSE_RETRIES` attempts, with the problem fed back (`:358-368`, `:475`).
   - Layering (my AST scan of `core/intake.py`): imports are stdlib, `pydantic`, `config.AppConfig`, `adapters.openrouter`, `agents`, `core.controller` and `schemas.models`. Nothing from `entrypoints`. No `print`, `input`, `open`, `os`, `sys`, `environ`, `stdin` or `stdout`. Every function has type hints.
   - My SDK probe: 4 agent calls produce 4 HTTP requests (so `max_turns = 1` completes a tool-less call in one request), one trace file with 4 records under one `run_id`, and the retry carries `## Correction required`.
   - Tests: `test_intake.py:368`, `:411`, `:735`, `:913` (15 cases), `:1044`, `:1212`, `:1229`.

4. **"… shows a human-readable summary (title, chapter, sections in order, rules, target words, language, citation style) and asks for explicit confirmation: 'yes' returns the DocSpec; any other text is treated as a correction and the chat continues. '/quit' aborts (returns None)."** → **met, with one deviation from the letter (ruling 1)**
   - Summary rendered in code from the validated spec: `format_spec_summary` `core/intake.py:298-339`, with all seven named fields (`test_intake.py:1363`). It is shown before the confirmation prompt (`:585`; order asserted at `test_intake.py:442`).
   - Confirmation only while a proposal is on screen: `:560-563`. A correction withdraws the proposal (`:574`), is appended verbatim (`:575`) and goes to the agent (`:576`). `/quit` returns `None`: `:557-559`.
   - Deviation: `sí` / `si` also confirm and `/salir` also aborts (`core/intake.py:140-141`).
   - Tests: `test_intake.py:308`, `:501`, `:538` (7 near-miss answers such as `ok`, `yes please`, `yes.`), `:552`, `:571`, `:596`, `:629`, `:640`, `:654`.

5. **"The chat is bounded by config.max_intake_turns (env-overridable, safe default); reaching the cap without confirmation returns None — never loops forever. No pipeline stage runs from inside run_intake."** → **met**
   - `config.py:85` default 30, env `MAX_INTAKE_TURNS` (`:112`, `:374`), listed in `CONFIG_ENV_VARS` (`:136`), documented in `.env.example:35-42`.
   - Cap checks at `core/intake.py:546` (top of each loop pass), `:564` (after the quit and confirm checks) and `:460` (before every attempt). A negative cap is clamped to 0 (`:537`).
   - Termination argument, from reading the loop: every pass either breaks or raises `turns_used` by at least one. An empty input adds one (`:570`). A non-empty message reaches `next_turn` only when the cap is not yet reached (`:564`), so its first attempt always runs and adds one (`:462`). Agent calls are counted with the same counter (`:462-463`), so they can never exceed the cap.
   - I tried to break it: 8,000 random chats (two seeds) against a reference model I wrote from the contract, mixing 14 kinds of reply and 21 kinds of answer, with caps from -2 to 12. Result: identical returned spec, agent-call count and ask count in all 8,000; agent calls never above `max(0, cap)`; asks never above `cap + 1`.
   - No pipeline stage: one `run_agent` call site, always the Intake agent; the module references none of `create_mode`, `review_mode`, `render_to_format`, `build_agents`, `_run_structured`.
   - Tests: `test_intake.py:668` (caps 1, 4, 30), `:687`, `:704`, `:721`, `:799`, `:988`, `:1001`, `:1021`, `:1039`.

6. **"Unit tests (model client mocked, ask_user/show fakes, no network) assert: [six scenarios]."** → **met**

   | Scenario | Test | Fails when I break the behaviour |
   |---|---|---|
   | confirmed chat returns the expected `DocSpec` | `test_intake.py:308` | 31 cases red when confirming returns `None` |
   | correction after the summary goes to the agent, chat continues | `:501` | red when the proposal is not withdrawn, and when the message is altered |
   | `/quit` returns `None` | `:629`, `:640`, `:654` | 9 red when `/quit` returns the pending proposal |
   | cap returns `None` after exactly `max_intake_turns` agent calls | `:668` | 11 red on an off-by-one cap |
   | unparseable reply is retried | `:735` | 14 red when a non-JSON reply is not caught; 16 red when the problem is not fed back |
   | configured tier and zero tools | `test_agent_definitions.py:177`, `:198` | 5 red when the agent gets read tools; 4 red when the tier is hard-coded |

   The tests assert concrete values (returned fields, exact prompts, call counts, event order), not "no exception".

7. **"uv run ruff check . clean; bash init.sh green."** → **met** — `All checks passed!`; `31 files already formatted`; `bash init.sh` rc 0, 386 passed, `[OK] Environment ready`.

## Rulings on the six open items

### 1. `sí` / `si` confirm and `/salir` aborts — acceptable as is; the leader syncs the doc

- The property the criterion protects holds: only an explicit affirmative, as the whole answer, at the confirmation prompt, confirms. Everything else is a correction. I checked that `yes please`, `yes.`, `sí, pero…`, `y`, `ok`, `confirmo`, dotless `sı`, full-width `ｙｅｓ`, `yes` with a zero-width space and `yes` with a leading byte-order mark do not confirm.
- What the user is told matches what the code accepts: the prompt reads `(sí / yes)` and the footer says "Escribe 'sí' para confirmar".
- The vocabulary is pinned by a test (`test_intake.py:493`); adding a fourth word turns 2 cases red.
- Narrowing to `yes` only would make a Spanish-speaking student's natural answer a "correction" that costs a turn.
- Action, leader-owned: `architecture.md:121` says the user types `yes`, and `:118` names only `/quit`. If the product owner wants the literal criterion instead, the change is `CONFIRM_WORDS` / `QUIT_COMMANDS` plus the two fixed texts and the vocabulary test. I do not recommend it.

### 2. `ask_user` through `asyncio.to_thread`, and Ctrl-C — design sound; no fix belongs in `core/intake.py`; carry-forward to feature 15

The design follows conventions §3 and is correct. The limitation is real, and slightly worse than reported: a second Ctrl-C does not help either. I measured each design by sending SIGINT to a process blocked at the prompt:

| Design | stdin and reader | After the first Ctrl-C | After a second Ctrl-C | After Enter |
|---|---|---|---|---|
| **Current**, real `run_intake` | pipe, `sys.stdin.readline()` | still running at 5.0 s | still running at 3.0 s | exits, rc 130 |
| **Current**, real `run_intake` | terminal (pty), `input()` | still running at 5.0 s | still running at 3.0 s | exits, rc 130 |
| Daemon thread instead of the executor | pipe or pty, `readline()` | exits in 0.01 s, rc 130 | — | — |
| Daemon thread instead of the executor | terminal (pty), `input()` | `KeyboardInterrupt` reaches the caller, then the process hangs in interpreter shutdown for 5.0 s | killed by the signal (rc -2) | — |
| Call `ask_user` on the loop thread | pipe or pty | swallowed, still running at 5.0 s | exits, rc 130 | — |

Neither alternative inside `core/intake.py` is clean:

- The daemon thread hangs at exit in exactly the case the CLI will use, `input()` on a real terminal.
- The inline call needs two Ctrl-C presses and breaks conventions §3 as written.

The cause is that a blocked read cannot be cancelled from the event loop. Only the code that owns the read, the CLI's `ask_user`, can make it interruptible. I tested two ways to do that against the unchanged `run_intake`:

| Fix on the CLI side | After the first Ctrl-C (pipe and pty) |
|---|---|
| Cancel-aware `ask_user` that polls stdin (below) | clean `KeyboardInterrupt` out of `asyncio.run`, rc 130, in 0.24 s |
| CLI installs its own SIGINT handler before `asyncio.run` and calls `os._exit(130)` | rc 130 in 0.01 s; a hard exit, but it also works where `select` on stdin does not (Windows) |

The first one, as tested (POSIX only; it gives up `input()` line editing):

```python
cancelled = threading.Event()

def ask_user(prompt: str) -> str:
    sys.stdout.write(prompt); sys.stdout.flush()
    while not cancelled.is_set():
        ready, _, _ = select.select([sys.stdin], [], [], 0.1)
        if ready:
            line = sys.stdin.readline()
            return line.rstrip("\n") if line else "/quit"   # EOF aborts
    return "/quit"

async def _chat() -> DocSpec | None:
    try:
        return await run_intake(client, config, ask_user=ask_user, show=print)
    except asyncio.CancelledError:
        cancelled.set()   # releases the worker thread so asyncio.run can finish
        raise
```

The caller contract at `core/intake.py:55-60` describes the current behaviour accurately. If the leader later prefers a thread-free CLI, the in-core change would be to also accept an `async` `ask_user`; that is a contract extension, not needed for feature 15.

### 3. Private import of `_extract_json_object` — acceptable for now; carry-forward to feature 17

- It is an import between two modules of the same layer, so layering is not affected, and ruff is clean. A rename in the controller would fail the suite at collection.
- The reason given for not reusing `_run_structured` is valid: that loop reports neither how many calls it made nor why validation failed.
- Fixing it means editing `core/controller.py`, which is outside feature 14's paths. Feature 17 (`heading_numbering`) has `core/controller.py` in its paths: rename the helper to a public name there and update `core/intake.py:112-117`.

### 4. `build_agents()` returns five definitions — acceptable as is

- The controller looks up only the four names it routes to (`controller.py:1437`, `:1445`, `:1479`, `:1499`, `:1574`, `:1586`), so it can never run the Intake agent.
- Building the fifth costs one cached prompt-file read and one model wrapper object, with no network.
- `run_intake` itself builds only the Intake agent (`core/intake.py:529-531`, `test_intake.py:1161`).
- It matches `architecture.md:164` ("the 5 agent definitions"). Side effect to be aware of: `create` and `review` now also fail if `prompts/intake.md` is missing or empty.

### 5. An invalid `INTAKE_TIER` fails `load_config()` for every mode — acceptable as is

- This is the same policy as every integer tunable: `MAX_INTAKE_TURNS=abc` also fails `create`, and `MAX_JUDGE_RETRIES=abc` would fail `chat`.
- Measured through the real CLI in `create` mode: `error: INTAKE_TIER must be one of: pro, flash, qwen_plus; got 'turbo'`, exit code 2, before any client is built.
- Validating lazily would let a typo surface only after the user has chosen `chat`.

### 6. No explicit token limit on model requests — true, pre-existing, outside this feature

- By reading: `adapters/openrouter.py:107-112` builds `OpenAIChatCompletionsModel(model=…, openai_client=…)` and `:137` builds `RunConfig(model=model, tracing_disabled=True)`. Neither sets model settings, and no `Agent(...)` in `agents.py` does. A search of `src/` and `config.py` for `ModelSettings`, `model_settings`, `max_tokens`, `max_output_tokens` and `max_completion_tokens` finds nothing.
- By measurement: the request body is `messages` + `model` for the Intake agent and `messages` + `model` + `tools` for the Researcher, Writer, Reviewer and Judge. None carries a token-limit key. The report only expected this for the other four; it is now confirmed.
- Pre-existing: `adapters/openrouter.py` has no uncommitted change and belongs to feature 2. `build_intake` inherits the gap exactly as the four approved builders do.
- What bounds an Intake call today: `max_turns = 1` per call, `MAX_INTAKE_TURNS` calls per chat, `REQUEST_TIMEOUT_S` per request. The output length of one reply is left to the provider default, which conventions §4 asks not to rely on.
- Not fixable in feature 15 either (`adapters/openrouter.py` and `agents.py` are not in its paths). It needs its own backlog item: a `config.py` value passed as model settings in `run_stage`, with a unit test that asserts the request carries it.

## Other independent checks

- **Only validated data reaches the caller.** The returned object is the `DocSpec` of the validated `IntakeTurn`. In all 8,000 random chats the returned spec equals the last summary shown, is `thesis-chapter` + `docx` with its chapter set, and the last prompt asked was the confirmation prompt.
- **An `isComplete = false` turn never produces a proposal** (`core/intake.py:583`), including one that carries a full draft spec, and one whose draft is `paper` / `pptx`.
- **A spec the pipeline cannot run cannot be confirmed.** `paper`, `pptx`, a missing chapter, `targetWords` of 0, NaN or 4000.5, `"Thesis-Chapter"`, `"DOCX"`, blank `title` / `language` / `audience` / `citationStyle` / chapter title, and a markup-only heading are all rejected and re-requested.
- **An attachment is never a command for the code.** For 25 combinations of file name and content (content `yes`, `sí`, `/quit`, empty, and one that fakes the end delimiter followed by a fake user message saying `yes`; names including `yes`, `/quit` and one containing a newline), the text returned by `format_attachment` is neither a confirm word, a quit command, nor empty.
- **Hermeticity.** 386 passed in each of: `OPENROUTER_API_KEY` unset; `INTAKE_TIER=pro MAX_INTAKE_TURNS=3` exported; key unset with `INTAKE_TIER=bogus-tier MAX_INTAKE_TURNS=not-a-number`; key unset with every socket connect and DNS lookup made to raise (also in the nested run); and, in a scratch copy of the repo, with a poisoned `.env` at its root. A positive control shows the socket blocker works: a real client under it fails with `APIConnectionError` caused by the blocker.
- **Test strength.** I applied 37 mutations of my own to a scratch copy of the repo and ran the three feature-14 test files against each. All 37 were caught, none survived, and no run took longer than 3.3 s, so nothing was "caught" by a hang. A control mutation proved the copy was the code under test. The list is in "Commands run".

## Checkpoints

- C1: [x] — all harness files and the three rules exist; `bash init.sh` exits 0.
- C2: [x] — only feature 14 is `in_progress`; its dependencies 3 and 11 are `done`; the tests of the `done` features pass. `progress/current.md` describes the active session and still carries sections of features closed in this session, which is leader cleanup at close.
- C3: [x] — layering holds (see item 3). Results are typed (`DocSpec | None`, `IntakeTurn | None`, `AgentDefinition`). No hard-coded path, host, model name or secret; the tier and the cap come from `config.py`. No dependency change. No `print()` outside `entrypoints/cli.py`.
- C4: [x] — `tests/unit/test_intake.py` mirrors `core/intake.py`; concrete assertions; client and I/O injected and faked; files go to `tmp_path`; 386 green without network.
- C5: [x] (feature scope) — no stray artifact; feature 14 is correctly still `in_progress`; the new variables are documented in `.env.example`. The `progress/history.md` entry is the leader's at session close (the last one is dated 2026-07-13).

## Required Changes

None.

## Non-blocking observations

1. **A model-client error ends the chat and the interview is lost.** This is documented (`core/intake.py:74-76`) and tested (`test_intake.py:1263`), and it is the same policy as the pipeline, which has no handler either. I measured one concrete case: a reply that contains a tool call, although no tool is declared, raises `ModelBehaviorError` after one request. In an interactive chat the cost is the user's time. Isolating it in `core` would need a typed adapter error, so that `core` does not import SDK exception types.
2. **`format_attachment` does not neutralise its own delimiters** (`core/intake.py:267-272`). A file containing `--- END FILE CONTENT ---` or a `===== USER — message N =====` line can imitate transcript structure for the model. The code's command detection is not affected, and the user confirms a summary rendered in code, so the backstop holds. Escaping such lines would be a cheap hardening.
3. **Blank entries in `rules` and `requirements` are accepted** in a completed spec and appear as empty numbered lines in the summary.
4. **More than one reference-list heading in `structure` is accepted.** The prompt forbids it (`prompts/intake.md:90-95`); the code does not check it. The pipeline runs, and drafts the second one as a body section.
5. **At the last-turn confirmation, an accidental empty Enter ends the chat** and discards the proposal. This follows from the termination guarantee and the user has just seen the last-turn notice. There is no earlier warning that the cap is close.
6. **A pathologically nested reply raises `RecursionError`,** which is not a `ValueError`, so it would propagate (seen with 200,000 nested brackets). The controller's structured loop shares this. Negligible in practice.
7. **The per-turn task and the correction block are inline strings** (`core/intake.py:220-227`, `:358-368`). This matches the controller's precedent for per-stage task text; the system prompt itself is in a file.

## Carry-forwards

For feature 15 (`cli_two_options`):

1. **Ctrl-C:** make the CLI's `ask_user` interruptible (ruling 2), and say in `progress/current.md` which variant was chosen and on which platform it was run.
2. **`/file` must return `format_attachment(name, text)`, never the bare file text.** With bare text, a file whose content is `yes` confirms the proposal. Add a CLI test that attaches such a file at the confirmation prompt and asserts that nothing is confirmed.
3. **End of input:** return `"/quit"` from `ask_user` when stdin closes (`core/intake.py:54-55`); otherwise `EOFError` leaves `run_intake`.
4. **Text hygiene:** user input containing an unpaired surrogate fails at request encoding with `UnicodeEncodeError` (measured, no request sent). Read attached files as strict UTF-8 with a clear message, and do not pass undecodable stdin through.
5. **Attachment size:** the whole transcript is resent on every call, up to `MAX_INTAKE_TURNS` times. Cap the size of an attached file.
6. **Backend failure mid-chat** (observation 1): catch it in the CLI, print a clear message, exit non-zero.
7. **Real-model smoke:** run one chat on the flash tier and record the result. This is the first point where `prompts/intake.md` meets a real model.
8. **Keep prompt and CLI in sync:** `prompts/intake.md:80` tells the user about `/file <path>` and `.md` / `.txt`.

For the backlog (leader):

- A new feature for explicit token limits on all five agents (ruling 6).
- In feature 17: a public name for the controller's JSON extractor (ruling 3).

Documentation sync, leader-owned (`.claude/rules/architecture.md`):

- `:121` and `:118` — the confirmation and abort vocabulary (ruling 1).
- `:212` says `agents.py` "declares the four agents"; `:164` already says five.
- §2.3 / §6.2 call the bound "turns". The implemented unit is one Intake agent call, re-requests included, plus one per empty input (`config.py:79-85`).

## Not verified

- Behaviour with a real model (see the top of this review).
- The implementer's own 102 mutations and 3,000 random chats. I did not rerun those; I ran an independent sample of each instead (37 mutations, 8,000 chats).
- Ctrl-C behaviour on Windows. All signal measurements are on Linux.

## Commands run

All Python went through `uv run`. Probe scripts and a scratch copy of the repo lived in the session scratchpad outside the repository and were deleted afterwards.

| Command | Result |
|---|---|
| `uv run ruff check .` | `All checks passed!`, rc 0 |
| `uv run ruff format --check .` | `31 files already formatted`, rc 0 |
| `bash init.sh` | rc 0; `feature_list.json valid (17 features, 14 done, 1 in progress)`; **386 passed**; `[OK] Environment ready` |
| `env -u OPENROUTER_API_KEY uv run pytest tests -q -m "not integration"` | 386 passed |
| `INTAKE_TIER=pro MAX_INTAKE_TURNS=3 uv run pytest tests -q -m "not integration"` | 386 passed |
| same, key unset, `INTAKE_TIER=bogus-tier MAX_INTAKE_TURNS=not-a-number` | 386 passed |
| same, key unset, sockets and DNS blocked by a scratch plugin (also in the nested run) | 386 passed |
| whole unit suite in a scratch copy with a poisoned `.env` at its root, key unset | 386 passed |
| `uv run pytest tests -q -m integration` | 386 deselected, rc 5 (no integration test exists) |
| collect-only, per file | intake 87, schemas 77, controller 78, verify 42, config 30, agent_definitions 27, formats 13, cli 10, rubric 8, agent_result_logging 7, openrouter_client 7 = 386 |
| random-chat probe, 4,000 chats × 2 seeds | all equal to the reference model; 1,391 confirmed, 478 aborted, 6,131 ended at the cap; agent calls never above the cap |
| validation probe (`_parse_turn`, command matching, attachments) | results as listed under "Other independent checks" |
| SDK probe (real `Runner`, HTTP faked in-process), tiers `flash` and `pro` | 4 requests for 4 calls; body keys `messages`, `model`; one trace file, 4 records, one `run_id` |
| same probe, one call per pipeline agent | body keys `messages`, `model`, `tools` (5, 5, 3, 3 tools); no token-limit key |
| Ctrl-C probes (9 design cases, 4 CLI-side cases) | tables in ruling 2 |
| `INTAKE_TIER=turbo uv run python -m thesis_agents --mode create --spec <valid spec>` | `error: INTAKE_TIER must be one of: pro, flash, qwen_plus; got 'turbo'`, rc 2 |
| `MAX_INTAKE_TURNS=abc`, same command | `error: MAX_INTAKE_TURNS must be an integer, got 'abc'`, rc 2 |
| AST scan of `core/intake.py`; AST comparison of `agents.py` with `HEAD` | results under items 1 and 3 |
| `git status --short` and SHA-256 of 11 files, before and after | identical, plus this review file |

Mutation sample (scratch copy; baseline 143 passed on the three feature-14 test files with the nested re-run test deselected; "red" is the number of failing cases):

| Behaviour broken | Red |
|---|---|
| retry loop ignores the cap | 1 |
| cap off by one | 11 |
| a confirm word acts with no proposal on screen | 4 |
| an `isComplete = false` draft spec is offered for confirmation | 1 |
| the proposal is not withdrawn on a correction | 2 |
| `docType` `paper` is confirmable | 1 |
| `format` `pptx` is confirmable | 1 |
| an empty input costs no turn | 2 |
| a non-JSON reply is not caught | 14 |
| the user message is trimmed before sending | 1 |
| `ask_user` runs on the loop thread | 1 |
| the Intake agent gets the read tools | 5 |
| the routing tier ignores `INTAKE_TIER` | 4 |
| an unknown `INTAKE_TIER` is accepted | 3 |
| `/quit` at the confirmation returns the proposal | 9 |
| a last-turn correction is not cut off by the cap | 2 |
| a negative cap is not clamped | 1 |
| commands are not trimmed | 6 |
| a fourth confirm word (`ok`) | 2 |
| an empty input is sent to the agent | 3 |
| an unreadable reply ends the chat | 3 |
| the assistant's replies are missing from the transcript | 12 |
| a new `run_id` per call | 1 |
| the chat is not traced | 1 |
| the validation problem is not fed back | 16 |
| the summary is not shown before the confirmation | 4 |
| confirming returns `None` | 31 |
| re-requests do not count against the cap | 2 |
| one retry more than allowed | 4 |
| the prompt names another attachment label | 1 |
| the prompt's final example proposes `pptx` | 2 |
| blank required text fields are accepted | 4 |
| the Intake agent loses `max_turns = 1` | 2 |
| the confirmation prompt is never used | 22 |
| a proposal on the last turn is discarded | 3 |
| the default Intake tier is `pro` | 4 |
| `format_attachment` returns the bare file text | 7 |
