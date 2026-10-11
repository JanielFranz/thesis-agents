# Implementation report — feature 15 `cli_two_options`

Status: **implemented; the two changes required by review cycle 1 are applied (section 13); awaiting re-review.** Feature 15 is still `in_progress` in `feature_list.json`; I did not mark it `done`.

Written 2026-10-10. Everything below was run on Linux 7.2.5 (x86_64), Python 3.15.0, uv 0.13.0. All Python went through `uv run`. No real model was called and no request left the machine.

`bash init.sh` is green with **506 passed** (baseline 386; 497 at the first submission). `uv run ruff check .` and `uv run ruff format --check .` are clean.

## 1. Read this first

Five things the leader should know before sending this to review.

1. **Backend failure mid-chat (item 6d) — corrected after review cycle 1.** My first submission said here that the only uncaught failure was one with no type of its own. That was wrong. I had not probed an HTTP 200 with a JSON content type and an empty or invalid body; the review did, and it leaves `run_intake` as `json.JSONDecodeError`, which the CLI did not catch, so it ended in a traceback. `json.JSONDecodeError` is now in `BACKEND_ERRORS` (section 13, RC1). What is still not caught is the `AttributeError` family: an HTTP 200 whose body is not a chat-completion object — an HTML page such as a proxy login, or JSON that is a list or a string — leaves the SDK as a bare `AttributeError`. I do not catch that: it would also hide real defects. Measured on the real CLI: a traceback, exit code 1, `create_mode` not called, nothing saved. A typed error raised by the adapter around `runner.run` would close this gap and would let `create` / `review` report failures the same way. That needs a change outside this feature's paths; I did not edit `adapters/openrouter.py`.
2. **Ctrl-C ends the chat promptly on Linux only as far as I can show.** Measured: exit code 130 in 0.21–0.26 s, on a pipe and on a pseudo-terminal (section 5). Windows and macOS were not run. On Windows `select` does not accept stdin, so the CLI falls back to a blocking read there; I expect Ctrl-C to need a following Enter on Windows, exactly as before this feature. I simulated that fallback on Linux and it behaves that way.
3. **Chapters of one thesis overwrite each other's `.docx`.** This is outside my paths and predates this feature, but chat mode makes it the normal case. A chat spec's `title` is the title of the whole thesis, and `create_mode` names its output from the title alone (`core/controller.py:1525`, `adapters/formats/__init__.py:64`). Chapter 3 therefore replaces chapter 2's document. I kept the saved specs apart by putting the chapter number in the spec's file name (D6), so a lost document can at least be regenerated.
4. **Nothing here was tried with a real model.** Whether the flash tier holds a usable interview from `prompts/intake.md` is still untested. That smoke is the user's decision.
5. **`create` and `review` changed at three edges** (their happy paths did not). A missing `--spec` is now reported by the CLI on stdout instead of by argparse on stderr; the exit code is still 2. The mode prompt is now the numbered menu; it still accepts a mode name. End of input at that prompt is now a clean exit 2. The old behaviour in the first and third case I know from reading the old code (`required=True`, and an unguarded `input()`), not from running it.

## 2. Files touched

All inside feature 15's `paths`, plus `progress/`.

| File | Change |
|---|---|
| `src/thesis_agents/entrypoints/cli.py` | `--mode chat`, the menu, `ConsoleReader`, `/file`, saving the spec, the chat dispatch. 241 → 875 lines. |
| `config.py` | `specs_dir` (`SPECS_DIR`) and `max_attachment_bytes` (`MAX_ATTACHMENT_BYTES`), both in `CONFIG_ENV_VARS`. |
| `.env.example` | Documents both variables with their defaults. |
| `tests/conftest.py` | Docstring only. The fixture already clears every name in `CONFIG_ENV_VARS`. |
| `tests/unit/test_cli.py` | 10 → 118 test cases (67 functions). |
| `tests/unit/test_config.py` | 30 → 33 test cases; the nested hermetic run now also exports the two new variables. |

Not touched: `core/intake.py`, `core/controller.py`, `agents.py`, `adapters/`, `schemas/`, `prompts/`, `pyproject.toml`, `uv.lock`. No dependency was added. The files I changed are the six above plus `progress/current.md` and this report (checked with `find -newer feature_list.json`). One more file changed in the repository while I was working and is **not mine**: at 18:41 the untracked `state-of-the-art-sources.md` at the repository root disappeared and an untracked `estado-del-arte-50-fuentes.md` appeared. None of my commands referenced either file; I left it as I found it.

Of the ten feature-10 tests, eight are unchanged (compared by AST against `HEAD`). Two changed: `test_main_missing_mode_triggers_interactive_prompt` now feeds a real pipe instead of patching `builtins.input`, and `test_load_env_file_sets_new_vars_without_override` lost an inline `import os`.

## 3. What was built

- `--mode create | chat | review`. Without `--mode`, a numbered menu is shown once.
- `chat` runs `run_intake()` with `ask_user` / `show` bound to stdin / stdout, saves the confirmed spec to `config.specs_dir`, then runs `create_mode` unattended with it.
- One `ConsoleReader` does all stdin reading (menu and chat). It is closed when the chat ends, so nothing can read stdin once `create_mode` starts.
- `/file <path>` is handled inside the CLI's `ask_user`. A vetted file reaches the chat as `format_attachment(name, text)`; a refused one prints why and the user is asked again.
- Exit codes: 0 success, 1 chat ended without a document, 2 usage or configuration error, 130 Ctrl-C during the chat.

## 4. Acceptance evidence

Line numbers are for `src/thesis_agents/entrypoints/cli.py` and `tests/unit/test_cli.py` unless a file is named. In sections 4 to 9 they are the line numbers of the first submission, the ones the review cites; both files have grown since. Section 13 gives current line numbers for what changed in review cycle 1.

### Item 1 — modes, menu, `--spec`

| Requirement | Code | Test |
|---|---|---|
| `--mode` accepts create, chat, review | `:111`, `:737` | `:537`, `:1586` |
| Menu shows the three items, in order | `:114-120`, `:434-436` | `:608` |
| Menu maps 1 / 2 / 3 (and names) to create / chat / review | `:444-446` | `:649` (8 cases) |
| Unknown answer, or end of input, is exit 2 | `:441-450` | `:682` (6 cases), `:708` |
| `--spec` required for create and review | `:815-817` | `:493`, `:504`, `:731` |
| `--spec` not required for chat | `:794`, `:808` | `:752` |
| create and review dispatch as before | `:839-853` | `:342`, `:368`, `:398`, `:420`, `:450` (unchanged tests) |

### Item 2 — chat and `/file`

| Requirement | Code | Test |
|---|---|---|
| `run_intake` with `ask_user` / `show` on stdin / stdout | `:628-642`, `:572-617`, `:623` | `:1364` (real `run_intake`) |
| `/file <path>` recognised | `:560-569` | `:1047` (8 cases), `:1325` (4 non-commands) |
| Only `.md` / `.txt` | `:126`, `:532-534` | `:1238` cases `pdf`, `no-suffix`, `docx`, `link-to-a-pdf` |
| A name containing `.env` is refused | `:128`, `:529-531` | `:1238` cases `dot-env`, `dot-env-that-does-not-exist`, `env-with-a-text-suffix`, `env-upper-case`, `link-to-dot-env` |
| Anything resolving under `data/output/` is refused | `:520-523`, `:535-537` | `:1238` cases `inside-output`, `inside-drafts`, `link-into-output`, `dot-dot-into-output`; `:1309` |
| Text sent labelled with the file name | `:615` | `:1047` |
| Unreadable or unsupported: clear message, chat continues | `:590-601` | `:1238` (21 cases), `:1264` |

### Item 3 — saved spec, then create

| Requirement | Code | Test |
|---|---|---|
| Confirmed spec written as JSON to `config.specs_dir` | `:659-670`, `:703`; `config.py:375` | `:752`, `:885`, `:1364` |
| File is `<slug>.json` | `:645-656` | `:953` |
| Re-runnable with `--mode create --spec` | `:668` | `:899` |
| `create_mode` runs with that spec; output path and verdict printed | `:718-719`, `:679-682` | `:752`, `:789` |
| `run_intake` returns `None`: message, non-zero, no `create_mode` | `:698-700` | `:806` |

### Item 4 — human interaction is pre-run only

| Requirement | Code | Test |
|---|---|---|
| The reader is closed when the chat ends | `:636-640` | `:978` |
| A closed reader reads nothing | `:351-352`, `:379-380` | `:978`, `:1873` |
| create / review with `--mode` never touch stdin | `:840` | `:550` |
| No routing beyond mode selection | `:836-853` | by reading: `main` picks a mode and calls one function |

`:978` leaves a line waiting on stdin, then checks inside the fake `create_mode` that the reader is closed, that a deliberate late read returns `None`, and that the number of reads did not grow.

### Item 5 — the named unit tests

| Scenario | Test |
|---|---|
| `--mode chat` → `run_intake` → `create_mode(confirmed spec)`; spec JSON in `specs_dir` round-trips | `:752` |
| chat returning `None`: no `create_mode`, non-zero | `:806` |
| `/file` with a `.md` file sends its text | `:1047` |
| `/file` with a `.pdf` or a `.env` path is refused | `:1238` |
| `--mode create` without `--spec` is rejected | `:493`, `:504` |
| the menu maps 1 / 2 / 3 | `:649` |

No test reads the repository `.env`: every `main()` call passes `--env-file` pointing at a missing temporary path. An autouse fixture (`:156`) moves `DATA_DIR` under `tmp_path`, so `specs_dir`, `output_dir` and the traces are all temporary.

### Item 6 — carry-forwards from the feature-14 review

| | Requirement | Code | Test |
|---|---|---|---|
| a | Attachment reaches the chat as `format_attachment`, never bare | `:615` | `:1393`, control `:1425` |
| b | End of input aborts like `/quit` | `:582-584` | `:1437`, `:1461`, `:1480` |
| c | Strict UTF-8 | `:549-554` | `:1238` cases `not-utf8`, `utf16`, `nul-bytes` |
| c | Size cap from config | `:541-548`; `config.py:96`, `:127`, `:154`, `:222`, `:399`; `.env.example:46` | `:1238` case `one-byte-over-the-cap`, `:1276`, `:1288`; `test_config.py:259` |
| d | Backend failure caught by specific types | `:147-152`, `:693-696` | `:1534` (7 kinds), `:1564` (3 defects not swallowed) |
| e | `/file` matches `prompts/intake.md` | `:125-126` | `:1335` |
| e | Help and menu do not say "thesis chapter" for create | `:729-733`, `:114-118` | `:537`, `:608` |

`:1393` uses the real `run_intake` over a scripted model. The agent proposes a spec; at the confirmation prompt the user attaches a file whose whole content is `yes`. The test asserts exit code 1, no `create_mode` call, no file in `specs_dir`, and a second agent call whose prompt contains the labelled attachment. `:1425` types `yes` at the same prompt and is confirmed, so only the attachment made the difference.

`:1437` also asserts that the prompt was shown exactly once. Without that, answering end of input with an empty line would pass: the chat would loop to the turn cap and still exit 1.

Undecodable stdin is not passed through either (`:579-581`, `:359`, `:422`; tests `:1494`, `:1889`, `:1933`).

### Item 7 — Ctrl-C

Code: `:298-423` (the reader), `:636-640` (released when the chat ends), `:690-692` (exit 130). Tests: `:1701` (pipe) and `:1729` (pseudo-terminal) start the real CLI as a subprocess, wait for the prompt, send SIGINT and require exit code 130 within 5 s with stdin left open. Measurements are in section 5.

### Item 8

Section 12.

## 5. Ctrl-C measurements

**Variant chosen: the cancel-aware reader** (the first option of ruling 2), not the SIGINT handler that calls `os._exit`. The reader waits for input with `select` in 0.1 s slices instead of blocking in a read. When the chat coroutine ends for any reason, it closes the reader; the worker thread then returns within one slice, and `asyncio.run` can re-raise `KeyboardInterrupt`.

Why this one:

- The process shuts down normally. `finally` blocks run, the exit code is set in one place, and a trace record being written is not cut in half.
- It installs no process-wide signal handler.
- It can be tested in-process and in a subprocess.

What it costs: it works only where `select` accepts stdin. Elsewhere the CLI falls back to a blocking read.

Method: the real CLI in chat mode as a subprocess, blocked at its first prompt for 1.0 s, then the signal. No model call is made at that point; the key was a dummy and the base URL a closed loopback port. Time is from the signal to process exit. Three rounds.

| stdin | Launched as | Signal | Exit code | Seconds (3 rounds) |
|---|---|---|---|---|
| pipe, left open | `python -m thesis_agents` | SIGINT to the process | 130 | 0.24, 0.24, 0.24 |
| pipe, left open | `python -m thesis_agents` | SIGINT to the process group | 130 | 0.24, 0.24, 0.25 |
| pty | `python -m thesis_agents` | SIGINT to the process | 130 | 0.26, 0.24, 0.24 |
| pty | `python -m thesis_agents` | Ctrl-C keystroke (0x03 on the terminal) | 130 | 0.24, 0.24, 0.24 |
| pty | `python -m thesis_agents` | Ctrl-C keystroke after a half-typed line | 130 | 0.24, 0.24, 0.24 |
| pipe, left open | `uv run python -m thesis_agents` | SIGINT to the process group | 130 | 0.21, 0.21, 0.21 |
| pty | `uv run python -m thesis_agents` | Ctrl-C keystroke | 130 | 0.26, 0.25, 0.24 |

In every row the last line printed was `Chat cancelled (Ctrl-C): nothing was generated.` and there was no traceback.

Control — the same CLI with `select` made to refuse stdin, which is what Windows does:

| stdin | After Ctrl-C | After a following Enter |
|---|---|---|
| pipe | still running at 6.0 s (3 of 3) | exit 130 in 0.25 s |
| pty | still running at 6.0 s (3 of 3) | exit 130 in 0.25 s |

The control shows two things: the harness tells "ends" from "does not end", and the fallback behaves as it did before this feature.

Two further measurements, one round each:

| Situation | Result |
|---|---|
| Ctrl-C while a chat model request is in flight (loopback server that never answers) | exit 130 in 0.32 s, same message |
| Ctrl-C at the mode menu | ends in 0.25 s with a `KeyboardInterrupt` traceback, killed by the signal. Unchanged from feature 10; not part of item 7. |

**Platforms not run:** Windows, macOS, any other POSIX system, and Python 3.14 (the project's minimum; only 3.15.0 was run). I also did not try a real terminal emulator by hand; the terminal rows above are a pseudo-terminal driven by a script.

## 6. Design decisions for the reviewer

**D1. The reader reads the file descriptor itself, not through `sys.stdin`.** The sketch in the review polls the descriptor and then calls `sys.stdin.readline()`. That hangs when several lines arrive at once on a pipe that stays open: the stream's buffer swallows them all, the first line is returned, and `select` then waits for input that has already arrived. `ConsoleReader` keeps its own byte buffer and splits lines itself (`:376-403`). Test `:1815` covers exactly this case. A consequence: the menu must use the same reader, so `input()` is gone from the CLI. As far as I can tell nothing is lost by that: Python's `input()` only gets line editing once the `readline` module is loaded, and it is not loaded in the CLI process (checked: absent from `sys.modules`). I did not compare the two by typing.

**D2. Lines are decoded strictly**, with the stream's encoding. An undecodable line raises `UnicodeError`, the user is told, and is asked again. That line is consumed, so the next one is read normally. *Corrected after review cycle 1:* at the first submission this was true only on the polling path; in the blocking fallback a strictly decoding stream could raise for ever or drop valid lines. It holds on both paths now (section 13, RC2).

**D3. Backend errors.** `BACKEND_ERRORS = (OpenAIError, MaxTurnsExceeded, ModelBehaviorError, ModelRefusalError, json.JSONDecodeError)` (now `:152-158`; the last entry was added in review cycle 1). `OpenAIError` is the base of every connection, timeout and HTTP-status error of the OpenAI client. The next three are the Agents SDK's own "the run failed" set. `json.JSONDecodeError` is what an HTTP 200 with an empty or invalid JSON body arrives as. I left out the SDK's base `AgentsException` on purpose: it also covers `UserError`, which is a defect in our code. What was measured, with the real SDK and the HTTP layer faked in-process (the two `JSONDecodeError` rows by the reviewer first, then by me):

| Failure | Raised | Caught |
|---|---|---|
| connection refused / unreachable | `openai.APIConnectionError` | yes |
| read timeout | `openai.APITimeoutError` | yes |
| HTTP 401, 402, 404, 429, 500 | subclasses of `openai.APIStatusError` | yes |
| HTTP 200 with an error payload and no choices | `agents.exceptions.ModelBehaviorError` | yes |
| HTTP 200 with an empty `choices` list | `agents.exceptions.ModelBehaviorError` | yes |
| reply containing a tool call | `agents.exceptions.ModelBehaviorError` | yes |
| HTTP 200, JSON content type, empty body | `json.JSONDecodeError` | yes, since review cycle 1. **Not caught at the first submission, and not probed by me then.** |
| HTTP 200, JSON content type, invalid JSON | `json.JSONDecodeError` | yes, since review cycle 1. Same. |
| HTTP 200 with an HTML body, or with JSON that is a list or a string | bare `AttributeError` | **no** — see section 1, point 1 |
| HTTP 200 with `content: null` | nothing raised; the chat treats it as an unreadable reply | — |

The entrypoint now imports `openai` and `agents.exceptions`. `openai` is not declared in `pyproject.toml`; it arrives with `openai-agents`, and `adapters/openrouter.py` already imports it.

**D4. `.env` rule: the file's name, as typed and as resolved.** The acceptance says "name". I did not extend it to every directory in the path: a project that lives under a folder such as `.envs/` would have every attachment refused, with no way round it. I also did not reuse the agents' tool gate (`evaluate_tool_call`): it denies any path containing `secret`, which matches the Spanish word *secretaría* (measured — see section 11).

**D5. `config.drafts_dir` counts as generated output too**, even when `DRAFTS_DIR` points outside `output_dir`. The drafts are `.md` files a user could attach by mistake, and architecture §3.1 puts them in the same row as `data/output/`.

**D6. Spec file name: the title's slug plus the chapter number**, for example `…-chapter-2.json` (`:645-656`). The acceptance says `<slug>.json` without saying of what. With the title alone, every chapter of a thesis would overwrite the previous chapter's spec. A second chat for the *same* chapter replaces the earlier file.

**D7. If the spec cannot be saved, nothing is generated.** The CLI prints the error and the spec itself, so the conversation is not lost, and exits 1 (`:704-710`). A run that costs tokens should not start in a data folder that cannot be written.

**D8. `--spec` together with chat is an error** (exit 2), not silently ignored: a user could otherwise believe the chat starts from that file. `--input` is ignored by chat, as it already was by create.

**D9. A fresh client for the pipeline.** Chat and `create_mode` run in two `asyncio.run` calls, and a client's connections belong to the event loop that opened them. I measured the alternative against a loopback server with keep-alive: with one shared client the run still succeeded, but the server received **two** Researcher requests for one call — the first went out on the dead loop's connection and the SDK retried it. With a fresh client it received one. Against a real provider that is a duplicated, billed request.

**D10. Chat-phase messages are bilingual, Spanish first**, like the fixed texts of `core/intake.py`. The result lines (`spec saved:`, `create complete:`, `output:`) stay in English as before.

**D11. A banner announces `/file` before the chat.** The opening text in `core/intake.py` does not mention it, and I may not edit that file. Without the banner a user would learn of `/file` only if the model happened to say so.

**D12. Size cap: 100,000 bytes by default.** That is an estimated 25,000–35,000 tokens, resent on every turn. The context windows of the configured slugs are not confirmed, so I kept it modest. The file is read up to the cap plus one byte, so a huge file is refused without being loaded (test `:1288`: a 64 MB sparse file, peak allocation under 400 kB).

**D13. Tests.** stdin is a real pipe, not a mock, so the reader's real `select` / `os.read` path runs. Every scripted test hangs up after typing, and an autouse watchdog (`:164`) closes any reader still open after 10 s, so a reader that stops terminating is a red test and not a hung suite. The two subprocess Ctrl-C tests take about 1.7 s each. The whole suite went from about 8 s to about 17.5 s, mostly because the nested hermetic run executes them a second time.

**D14. `cli.py` is no longer small** (875 lines). `ConsoleReader` and `load_attachment` are terminal and file I/O and could live in an adapter module. Feature 15's paths did not allow a new module, so they are in the entrypoint.

## 7. Level 2 — end-to-end smoke, offline

**In-process fake (the required run).** A driver replaced only `cli.build_client`: it returned the real `OpenRouterClient` over the real `AsyncOpenAI` client with an `httpx.MockTransport`, then ran the real `thesis_agents.__main__` through `runpy`. The fake routes on each agent's system prompt, so the real SDK, adapter, agents, intake loop and controller all ran. stdin was a script of five lines: a request, `/file …/pautas.md`, `/file …/notas.pdf`, a correction, `sí`. `DATA_DIR` was a temporary directory.

Result: exit code 0, nothing on stderr.

- The `.md` file was attached (`Attached: pautas.md (217 characters)`), and the agent proposed a spec from it.
- The `.pdf` was refused at the confirmation prompt with `only .md and .txt files are accepted`, and the prompt was shown again.
- The correction produced a second summary (4000 → 1500 words). `sí` confirmed it.
- Spec saved: `specs/sistema-de-alerta-temprana-de-deserci-n-universitaria-chapter-2.json`, 823 bytes; it validates as a `DocSpec` with `targetWords` 1500 and the three required sections.
- `create complete: APPROVED`. Output: a 36,941-byte `.docx` with Heading 1 for the title, Heading 2 for `2.1 Antecedentes`, `2.2 Bases teóricas` and `Referencias`, and Heading 3 inside the sections.
- Model requests: intake 3, researcher 1, writer 7, reviewer 2, judge 1. Two trace files: one run id for the chat (3 records), one for the pipeline (11 records).

**The unmodified command against a loopback fake.** I also ran the literal `uv run python -m thesis_agents …`, with `OPENROUTER_BASE_URL` pointing at a fake chat-completions server on `127.0.0.1`.

| Command | stdin | Exit | Result |
|---|---|---|---|
| `--mode chat` | request, `/file`, `sí` | 0 | spec saved, `create complete: APPROVED`, `.docx` written |
| no `--mode` | `2`, a request, `/quit` | 1 | menu shown, chat ran, `nothing was generated` |
| no `--mode`, no `--spec` | `1` | 2 | `error: --spec <DocSpec.json> is required for --mode create.` |
| `--mode create`, no `--spec` | — | 2 | same error |
| `--mode create --spec <the saved file>` | — | 0 | `create complete: APPROVED` |
| `--mode chat --spec <file>` | — | 2 | `error: --spec is not used with --mode chat …` |
| `--mode chat` | closed at once | 1 | `nothing was generated`, no traceback |
| `--help` | — | 0 | three modes; create described as "the whole paper" |

**A real failure, offline.** With the base URL on a closed loopback port, the chat ended after the SDK's retries with `the model service failed during the chat (APIConnectionError: Connection error.)`, exit code 1, nothing saved.

None of these runs left a file in the repository; there is no `data/` folder in it.

## 8. Hermeticity

Each line is the whole unit suite, `uv run pytest tests -q -m "not integration"`.

| Condition | Result |
|---|---|
| `OPENROUTER_API_KEY` unset | 497 passed |
| key unset, `SPECS_DIR=/nonexistent/shell-specs MAX_ATTACHMENT_BYTES=3` exported | 497 passed |
| key unset, `MAX_ATTACHMENT_BYTES=not-a-number SPECS_DIR=/dev/null/specs INTAKE_TIER=bogus MAX_INTAKE_TURNS=1` and two nonexistent data folders exported | 497 passed |
| key unset, every socket connect and DNS lookup made to raise (also in the nested run) | 497 passed |
| in a scratch copy of the repo with a poisoned `.env` at its root | 497 passed |

Positive control for the socket blocker: under it, the real client fails with `APIConnectionError`, and the blocker's own error is at the root of the cause chain.

The unit test `test_suite_passes_with_tunables_exported_in_the_shell` now also exports `MAX_ATTACHMENT_BYTES=7` and `SPECS_DIR`.

## 9. Mutation results

I ran the mutations on a **scratch copy** of the repository with its own uv environment, not in place, so the working tree was never in a mutated state. Each mutation is one text replacement; the two feature test files were then run (the nested whole-suite test deselected). The copy's files were restored after each mutation and their hashes checked at the end.

**Final run, against the final test files: 96 of 96 caught. None survived, none hung** (slowest 62.8 s; a control mutation, K00, showed that the copy was the code under test).

The first run found three weaknesses in my tests, which I fixed:

- A mutation that read the whole file before refusing it survived. I added the 64 MB test (`:1288`).
- Two reader mutations hung the suite instead of failing it. One test had left its pipe open; it now hangs up. I added the watchdog (`:164`).
- A removed `KeyboardInterrupt` handler was "caught" only because the escaping interrupt aborted the pytest session. The test now fails on its own (`:1598`).

"Red" is the number of failing test cases.

| Id | Behaviour broken | Red |
|---|---|---|
| K00 | control: `EXIT_OK` changed | 3 |
| A01 | menu: 2 dispatches create | 4 |
| A02 | menu: 3 dispatches chat | 2 |
| A03 | menu: item 1 text changed | 1 |
| A04 | menu: unknown answer falls back to create | 6 |
| A05 | create / review without `--spec` not rejected cleanly | 4 |
| A06 | chat accepts `--spec` silently | 1 |
| A07 | menu: end of input crashes | 1 |
| A08 | help says "thesis chapter" for create | 1 |
| A09 | menu: mode names no longer accepted | 5 |
| A10 | menu: answer not trimmed or lower-cased | 2 |
| F01 | `/file` sends the bare file text | 9 |
| F02 | no `.env` check at all | 5 |
| F03 | `.env` check only on the typed name (a link smuggles `.env`) | 1 |
| F04 | `.env` check is case-sensitive | 1 |
| F05 | type check only on the typed name (a link smuggles a pdf) | 1 |
| F06 | type check is case-sensitive | 1 |
| F07 | no file-type check | 4 |
| F08 | `.pdf` accepted | 3 |
| F09 | no output-folder check | 5 |
| F10 | output check on the unresolved path (link or `..` escape) | 2 |
| F11 | `drafts_dir` not treated as generated output | 1 |
| F12 | size cap not enforced (file silently cut at the cap) | 2 |
| F13 | size cap off by one (a file of exactly the cap refused) | 1 |
| F14 | whole file read before the cap is checked | 1 |
| F15 | cap ignores config | 1 |
| F16 | non-UTF-8 bytes replaced instead of refused | 1 |
| F17 | byte-order mark kept | 1 |
| F18 | NUL bytes accepted | 1 |
| F19 | empty file attached | 2 |
| F20 | label carries the full path | 11 |
| F21 | a refused `/file` line is sent to the chat | 22 |
| F22 | a refusal prints nothing | 22 |
| F23 | `/file` is case-sensitive | 1 |
| F24 | `/filex` is taken for `/file` | 2 |
| F25 | no existence check | 2 |
| F26 | quoted paths not unquoted | 2 |
| F27 | `~` not expanded | 1 |
| F28 | `/file` without a path: no usage message | 1 |
| F29 | no "attached" confirmation | 9 |
| F30 | command renamed away from the prompt's | 32 |
| S01 | no confirmation exits 0 | 43 |
| S02 | no "nothing was generated" message | 3 |
| S03 | spec not written | 5 |
| S04 | spec written outside `specs_dir` | 5 |
| S05 | file name ignores the chapter | 6 |
| S06 | spec written with `\u` escapes | 1 |
| S07 | saved spec loses its structure | 3 |
| S08 | create runs although the spec could not be saved | 1 |
| S09 | unsaved spec not printed | 1 |
| S10 | `create_mode` not run after the chat | 6 |
| S11 | verdict always printed as approved | 1 |
| S12 | output path not printed | 1 |
| S13 | saved path not printed | 1 |
| S14 | the chat's client reused for the pipeline | 1 |
| S15 | banner (the `/file` hint) not shown | 1 |
| P01 | reader closed only on cancellation (still open during create) | 3 |
| P02 | a closed reader still shows a prompt | 1 |
| E01 | end of input answered with an empty line (loops to the turn cap) | 1 |
| E02 | end of input raises `EOFError` | 3 |
| E03 | the quit answer is not a chat command | 4 |
| E04 | last line without a newline dropped | 1 |
| E05 | fallback reader raises at end of input | 3 |
| U01 | undecodable stdin passed through as surrogates | 2 |
| U02 | an undecodable line aborts the chat | 1 |
| U03 | an undecodable line gives no message | 1 |
| U04 | fallback passes lone surrogates through | 1 |
| B01 | bare `except Exception` around the chat | 3 |
| B02 | OpenAI client errors not caught | 4 |
| B03 | `ModelBehaviorError` not caught | 1 |
| B04 | `ModelRefusalError` not caught | 1 |
| B05 | `MaxTurnsExceeded` not caught | 1 |
| B06 | backend failure exits 0 | 7 |
| B07 | backend failure prints nothing | 7 |
| B08 | error type not named in the message | 7 |
| C01 | reader never released when the chat ends | 3 |
| C02 | always the blocking read (no polling) | 5 |
| C03 | a waiting read ignores `close()` | 3 |
| C04 | `KeyboardInterrupt` not handled (traceback) | 3 |
| C05 | Ctrl-C exits 1, not 130 | 3 |
| C06 | poll slice of 30 s (Ctrl-C not prompt) | 3 |
| R01 | rest of a burst dropped | 39 |
| R02 | CR of a CRLF line kept | 1 |
| R03 | prompt not shown | 9 |
| R04 | no fallback when stdin cannot be polled | 4 |
| R05 | end of input never detected (the loop spins) | 6 |
| R06 | fallback: guard for a missing stream and sticky end of input removed | 1 |
| R07 | fallback keeps the CR | 1 |
| G01 | `specs_dir` default changed | 4 |
| G02 | `SPECS_DIR` not read | 4 |
| G03 | `MAX_ATTACHMENT_BYTES` missing from `CONFIG_ENV_VARS` | 2 |
| G04 | `SPECS_DIR` missing from `CONFIG_ENV_VARS` | 2 |
| G05 | default cap raised | 2 |
| G06 | `MAX_ATTACHMENT_BYTES` not read | 4 |
| G07 | `SPECS_DIR` not documented in `.env.example` | 2 |
| G08 | documented default wrong | 1 |

C01, C02, C03 and C06 are caught by the subprocess tests timing out after their 5 s budget, which is how those tests are meant to fail. R03 and R05 take about a minute for the same kind of reason (a 30 s start-up timeout, the 10 s watchdog).

## 10. Not verified

- Any behaviour with a real model.
- Windows, macOS, Python 3.14 (section 5).
- A typed or pasted line longer than the terminal's line limit (4095 bytes on Linux in canonical mode). I expect the terminal to stop accepting input there; `/file` is the way round it. Not tried.
- A stdin line of unbounded length from a pipe. Only attachments are capped; a typed or piped line is not.
- `uv run python -m thesis_agents` from a directory other than the repository root. `config.py` is found through the working directory, as noted in the feature-10 review.

## 11. Observations outside this feature's paths

For the leader. None of them blocks this feature.

1. **Output file collision between chapters** — section 1, point 3. A fix would be a `name_hint` that includes the chapter, in `core/controller.py`.
2. **`slugify` drops accented letters**: *deserción* becomes `deserci-n` in both the `.docx` and the spec file name (`adapters/formats/__init__.py:27`).
3. **A multi-line paste is one message per line.** `prompts/intake.md:79-80` tells the user to paste the relevant part. Each pasted line becomes its own user message and its own agent call, against the 30-turn cap. This follows from the line-based `ask_user` contract and was true of `input()` as well. The reader could join lines that arrive together on a terminal; I did not build that, it is a product decision.
4. **The agents' tool gate denies Spanish paths containing "secret"**, for example `data/sources/reglamento_secretaria_general.md` (measured with `evaluate_tool_call`). The Researcher could not read such a source. Feature 3's `_SECRET_MARKERS`, already listed under carried-forward risks.
5. **Documentation to sync in `architecture.md`** (leader-owned): the two new variables (`SPECS_DIR`, `MAX_ATTACHMENT_BYTES`); the exit codes 0 / 1 / 2 / 130; that the menu also accepts a mode name; that the spec file name carries the chapter number.
6. **Ctrl-C at the mode menu ends in a traceback**, as it did with `input()`.
7. **Ctrl-C during `create_mode` after a chat** behaves as in create mode (a traceback). The spec is already saved by then, so the run can be repeated with `--mode create --spec`.

## 12. Final command outputs

These are the outputs of the first submission. The current ones, after review cycle 1, are in section 13. At the time: run after the last edit; the six changed source and test files had the same SHA-256 as the copy the final mutation run used.

| Command | Result |
|---|---|
| `uv run ruff check .` | `All checks passed!`, rc 0 |
| `uv run ruff format --check .` | `31 files already formatted`, rc 0 |
| `bash init.sh` | rc 0; `feature_list.json valid (18 features, 15 done, 1 in progress)`; **497 passed in 17.55s**; `[OK] Environment ready. You can start working.` |
| `uv run pytest tests -q -m integration` | 497 deselected (no integration test exists) |

Test cases per file: `test_cli.py` 118, `test_config.py` 33, `test_intake.py` 87, `test_controller.py` 78, `test_schemas.py` 77, `test_verify.py` 42, `test_agent_definitions.py` 27, `test_formats.py` 13, `test_rubric.py` 8, `test_agent_result_logging.py` 7, `test_openrouter_client.py` 7 — 497 in total.

The probe scripts, the scratch copy and the smoke output lived in the session scratchpad outside the repository and were deleted afterwards. A folder `f14/` left in that scratchpad by an earlier agent (dated before this dispatch) is not mine and I left it untouched.

## 13. Review cycle 1 fixes

Written 2026-10-10. The review (`progress/review_cli_two_options.md`) returned CHANGES_REQUESTED with two required changes, RC1 and RC2. I fixed those two and nothing else. Files changed in this cycle: `src/thesis_agents/entrypoints/cli.py` (875 → 908 lines), `tests/unit/test_cli.py` (118 → 127 test cases), `progress/current.md` and this report. No other file, no dependency.

`bash init.sh` is green with **506 passed** (497 before). `uv run ruff check .` and `uv run ruff format --check .` are clean.

Line numbers in this section are current.

### RC1 — `json.JSONDecodeError` is now a backend failure

**Change.** `json.JSONDecodeError` added to `BACKEND_ERRORS` (`cli.py:152-158`); the comment above it (`:141-151`) says why it is safe and what is still not covered.

**Measured**, before and after, through the real `cli.main` with the real SDK and the real `OpenRouterClient` over an in-process `httpx.MockTransport` (no socket), one user message and then end of input:

| Backend answers | Before | After |
|---|---|---|
| 200, JSON content type, empty body | `JSONDecodeError` escapes `main` (a traceback) | exit 1, `the model service failed during the chat (JSONDecodeError: Expecting value: …)` |
| 200, JSON content type, invalid JSON | `JSONDecodeError` escapes `main` | exit 1, same message |
| 200, HTML body | `AttributeError` escapes `main` | unchanged: `AttributeError` escapes `main` |
| 200, JSON that is a list | `AttributeError` escapes `main` | unchanged |

In all eight runs `create_mode` was not called and no spec was saved.

**Tests.**

- The case `empty-or-invalid-json-body` is in `_backend_failures()` (`test_cli.py:1610`), so the existing parametrized test (`:1615`) covers it: exit 1, clear message naming the type, no `create_mode`, nothing saved.
- `test_an_unexpected_error_during_the_chat_is_not_swallowed` (`:1645`) is unchanged. `AttributeError` still escapes.
- New: `test_a_plain_value_error_during_the_chat_is_not_swallowed` (`:1663`). `JSONDecodeError` is a subclass of `ValueError`; this pins that only the subclass is caught.

**Report corrected.** Section 1 point 1 and the table in D3 said the only uncaught failure had no type of its own. That was wrong: I had not probed a 200 with an empty or invalid JSON body. Both passages now say so.

### RC2 — the blocking fallback always makes progress

**Change** (`cli.py:421-456`). When the stream has a binary `buffer`, the fallback reads one line of bytes from it and decodes that line strictly, as the polling path does. The stream's own text layer is no longer used for such streams. A stream without a `buffer` (text that is already decoded, such as `io.StringIO`) is still read through its text `readline()`.

One addition beyond the review's sketch (`:437-441`): if a buffer-less stream's own `readline()` raises `UnicodeError`, the reader raises it once and then treats the input as ended. What such a stream consumed cannot be known, and asking it again may fail for ever; a strict text layer stuck on a truncated character does exactly that (the new test shows it raising three more times in a row). Without this, "every call makes progress" would still have had one hole.

The `read_line` docstring (`:352-366`) now states the guarantee for both paths, and names that one case. The class docstring was brought in line.

**Measured**, before and after, through the real `cli.main` in a child process, with `select` made to refuse every descriptor and `PYTHONIOENCODING=utf-8` (stdin then decodes strictly; the child confirmed `sys.stdin.errors == "strict"`). A scripted model client counted the Intake calls. Each child ran in its own session and was killed as a process group at 6 s if still running.

| stdin | Path | Before | After |
|---|---|---|---|
| `Define el cap\n`, `mal \xc3`, end of input | blocking fallback | still running at 6 s: 1,190,951 notices, 175 MB of output; killed | exit 1, 1 notice, 1 Intake call |
| same | polling | exit 1, 1 notice, 1 Intake call | same |
| `mal \xff\n`, `Define el cap\n`, `/quit\n` | blocking fallback | exit 1, 1 notice, **0** Intake calls (the valid lines were lost) | exit 1, 1 notice, 1 Intake call |
| same | polling | exit 1, 1 notice, 1 Intake call | same |

The "before" column reproduces the review's table. The size of the runaway differs — the review saw 442,814 notices and 65 MB in the same 6 s — and I did not look into why. After the fix the two paths behave alike. I ran the "after" column a second time with stdin opened as `utf-8:surrogateescape`; the four results were the same.

**Tests.**

| Review asks for | Test |
|---|---|
| (i) a bad line, then good lines: one `UnicodeError`, then the good lines | `test_console_reader_bad_line_raises_once_then_the_next_lines_are_intact` (`:2030`), run on the polling path and on the blocking fallback |
| (ii) a truncated tail: one `UnicodeError`, then `None` | `test_console_reader_truncated_tail_raises_once_then_the_input_has_ended` (`:2052`), run on both paths |
| (iii) through `main`: exit 1, no `create_mode` | `test_undecodable_input_in_the_blocking_fallback_ends_the_chat_without_create` (`:1553`), two inputs: the truncated tail, and a bad line before valid lines |
| — (the addition above) | `test_console_reader_text_layer_that_keeps_failing_raises_once_then_ends` (`:2088`) |

All of them use a pipe whose stream decodes strict UTF-8, with `select` refusing the descriptor for the fallback cases (`_refuse_select`, `:1511`). Test (iii) also asserts one notice, one Intake call whose prompt holds the valid line and not the bad one, and exactly three reads. It counts reads through `_count_reads` (`:1523`), which closes the reader after 50: against the old code the test now fails in a fraction of a second instead of printing notices until the 10 s watchdog.

### Mutations — already run before I was told to skip them

The coordinator's later message said to skip the mutation step. By then I had already run it, so I report it and ran nothing further:

- Two passes on a scratch copy with its own uv environment, never in the working tree. The first: a control and 6 mutations. The second, after I added `_count_reads` to test (iii): the control and 7, the seventh being the whole pre-fix fallback.
- All caught in both passes; none survived, none hung; about 6 s per run.
- The seven: `JSONDecodeError` not caught (2 red); every `ValueError` caught instead (1); fallback reads through the text layer again (2); fallback replaces undecodable bytes (4); a text layer that keeps failing is asked again (1); those two together, i.e. the old fallback (5); fallback keeps the CR of a CRLF line (1).

### Processes

In the first cycle I left two pytest processes running, one of them spinning; the coordinator found and killed them. The cause was mine. I did not see the leaked processes myself, so this is a reconstruction: two mutations hung the suite in my first pass, and the runner used `subprocess.run(..., timeout=…)` without a session of its own, which on timeout kills only its direct child (`uv`) and not the pytest below it. That my end-of-run check missed them is certain: it searched for my helper scripts by name and not for pytest.

In this cycle every subprocess I started with a timeout ran in its own session (`start_new_session=True`) and was ended with `os.killpg`. After each harness and after the final test run I listed running processes matching `pytest`, `thesis_agents` and my script names: none. I checked once more after deleting this cycle's scratch folder and after the closing `bash init.sh`: none.

### Final commands (after the last edit)

| Command | Result |
|---|---|
| `uv run ruff check .` | `All checks passed!`, rc 0 |
| `uv run ruff format --check .` | `31 files already formatted`, rc 0 |
| `bash init.sh` | rc 0; `feature_list.json valid (19 features, 15 done, 1 in progress)`; **506 passed in 16.89s** (the closing run, after the scratch files were deleted; an earlier run right after the last code edit gave 506 in 17.35s); `[OK] Environment ready. You can start working.` |
| `env -u OPENROUTER_API_KEY uv run pytest tests -q -m "not integration"` | 506 passed |

`test_cli.py` has 127 test cases; the other test files are unchanged.

### Not verified, and not changed

- Windows was still not run. The fallback is exercised only by making `select` refuse the descriptor on Linux.
- I did not act on the review's non-blocking observations or carry-forwards, as instructed.
- The hermeticity runs of section 8, other than the one with the key unset, were not repeated in this cycle.
