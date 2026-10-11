# Review — feature 15 cli_two_options

**Verdict:** APPROVED

> Approved at the re-review of cycle 1 — see the last section, "Re-review (cycle 1)". Everything between this note and that section is the first review, kept as written; it returned CHANGES_REQUESTED with RC1 and RC2, and both are now fixed.

Reviewed 2026-10-10 on Linux 7.2.5 (x86_64), Python 3.15.0, uv 0.13.0. Dependencies 10, 13 and 14 are `done`. `bash init.sh` is green with **497 passed**; `uv run ruff check .` and `uv run ruff format --check .` are clean.

The feature is close. Six of the eight acceptance items are met in full, with evidence I re-ran myself. Two changes are required, both small and both inside the feature's paths:

- **RC1 (item 6d).** One backend failure that has an exception type of its own still ends in a traceback. An HTTP 200 whose JSON body is empty or invalid raises `json.JSONDecodeError`, and `BACKEND_ERRORS` does not list it. The report says the only uncaught kind is one with no type of its own; I measured otherwise.
- **RC2 (item 6b, architecture §6.2).** In the reader's blocking fallback — the path used where `select` refuses stdin, which is Windows — input that ends in a truncated UTF-8 sequence makes the chat loop forever. An undecodable line there also discards the valid lines that arrived with it. On Linux with a normal stdin this path is not used, and there the reader held up against everything I tried.

Everything else the leader asked me to attack held: a refused file never reached the chat, a file that says `yes` confirmed nothing, nothing read stdin once `create_mode` had started, and Ctrl-C ended the process in about 0.3 s on a pipe and on a terminal.

Nothing was run against a real model, and no request left the machine.

---

## Scope check

- Reviewed: `src/thesis_agents/entrypoints/cli.py` (all 875 lines), `tests/unit/test_cli.py`, and the feature-15 additions in `config.py`, `.env.example`, `tests/conftest.py` and `tests/unit/test_config.py`.
- Not reviewed: the already-approved uncommitted work of features 11–14 and 16. The untracked `project.md` and `estado-del-arte-50-fuentes.md` were ignored and not touched.
- `pyproject.toml` and `uv.lock` have no uncommitted change. No dependency was added.
- I changed no repository file except this review. After my work, `git status --short` equals the snapshot I took at the start plus this file, and the SHA-256 of the 37 modified or untracked files is unchanged.

## Acceptance criteria

Line numbers are for `src/thesis_agents/entrypoints/cli.py` and `tests/unit/test_cli.py` unless a file is named. "Measured" means my own probe: the real `cli.main` in a child process, on a pipe and on a pseudo-terminal, with the model faked in-process.

1. **"--mode accepts create | chat | review. If omitted, an interactive menu is shown … create and review behave exactly as before … --spec is required for create and review, NOT for chat."** → **met**
   - Code: modes `:111`, `:737`; menu text `:114-120`, printed `:434-436`; answers mapped `:444-446`; `--spec` optional at the parser `:745-753` and required in code for create and review `:815-817`; chat takes none `:794`, `:808`.
   - Measured: `--mode create` and `--mode review` without `--spec` exit 2 with `error: --spec <DocSpec.json> is required for --mode <mode>.` Menu answers `1` and `create` with a valid spec end in `create complete: APPROVED`, exit 0. Menu answer `9` exits 2; end of input at the menu exits 2.
   - "Exactly as before": 8 of the 10 feature-10 tests are identical to `HEAD` by AST and pass. The two that changed are the mode-prompt test (now a real pipe) and one removed inline import. The three edge changes are ruled on under "Scrutiny point 4".
   - Tests: `:493`, `:504`, `:537`, `:608`, `:649` (8 cases), `:682` (6), `:708`, `:731`. Mutation "menu 2 dispatches review": 4 red.

2. **"chat mode runs run_intake() with ask_user/show bound to stdin/stdout. A user line '/file <path>' attaches a guidelines file: only .md / .txt … '.env' … data/output/ … labelled with the file name; unreadable/unsupported files print a clear message and the chat continues."** → **met**
   - Code: `:628-642`, `:572-617`, `:623`; command `:560-569`; types `:126`, `:532-534`; `.env` `:128`, `:529-531`; generated output `:520-523`, `:535-537`; labelled message `:615`; refusal printed and the user asked again `:588-601`.
   - Measured against `load_attachment` with 60 paths — see "Scrutiny point 2". No refused file got through.
   - Measured through the CLI at the confirmation prompt: `/file .env`, `/file pautas.pdf`, `/file <a directory>` and a bare `/file` each printed their reason, the `.env` content never appeared in the output, the model received nothing (one Intake call in total), and a typed `yes` then confirmed.
   - Tests: `:1047` (8), `:1238` (21), `:1264`, `:1309`, `:1325` (4). Mutations: `.env` rule on the typed name only, 1 red; output rule on the unresolved path, 2 red; `.pdf` accepted, 3 red; a refused line sent to the chat, 22 red.

3. **"On confirmation, the confirmed DocSpec is written as JSON to config.specs_dir … as <slug>.json … then create_mode runs UNATTENDED with that spec and the output path + verdict are printed. If run_intake returns None, the CLI prints that nothing was generated and exits non-zero without calling create_mode."** → **met**
   - Code: `:659-670` called at `:703`; name `:645-656`; `config.py:375` (`SPECS_DIR`, default `<DATA_DIR>/specs`); create `:718-719`; printed `:679-682`, `:711-712`; `None` `:698-700`.
   - Measured: a confirmed chat writes one JSON file to `specs_dir` (readable UTF-8, validates as the confirmed `DocSpec`) and exits 0. `/quit`, end of input, a reached turn cap and a half-typed `ye` all exit 1 with `nothing was generated`, no spec file and no `create_mode` call.
   - Measured with the **real** `create_mode` and a model fake that stops at the first pipeline stage: after `yes` the spec file exists, then the Researcher stage is reached with the second, fresh client and the confirmed title in its prompt. `--mode create --spec <the saved file>` reaches the same stage. I did not run the pipeline past that stage.
   - Tests: `:752`, `:789`, `:806`, `:885`, `:899`, `:929`, `:953`, `:1364`. Mutations: `None` exits 0, 43 red; create runs although the spec was not saved, 1 red.

4. **"Human interaction remains pre-run only … Once create_mode starts, no stdin is read. The entrypoint still holds no routing logic beyond mode selection."** → **met**
   - Code: the reader is closed when the chat ends `:636-640`; a closed reader reads nothing `:351-352`, `:379-380`; create and review close it before the first stage `:840`. `main` picks a mode and calls one function `:836-852`.
   - Measured, on a pipe and on a terminal, with stdin left open and two more lines sent while `create_mode` was running: 0 reads of descriptor 0 and 0 `read_line` calls after `create_mode` started, and the two lines were still unread in the kernel buffer when it ended.
   - No other code reads stdin: a search of `src/` and `config.py` for `input(` and `stdin` finds only `cli.py`.
   - Tests: `:978`, `:550`. Mutation "reader left open when the chat ends": 3 red.

5. **"Unit tests (controller, intake and model mocked, no network, real .env not consulted, tmp_path for specs_dir) assert: [five scenarios]."** → **met**

   | Scenario | Test |
   |---|---|
   | `--mode chat` → `run_intake` → `create_mode(confirmed spec)`; spec JSON in `specs_dir` | `:752` |
   | chat returning `None`: no `create_mode`, non-zero | `:806` |
   | `/file` with a `.md` file sends its text | `:1047` |
   | `/file` with a `.pdf` or a `.env` path is refused | `:1238` |
   | `--mode create` without `--spec` is rejected | `:493`, `:504` |
   | the menu maps 1 / 2 / 3 | `:649` |

   Every `main()` call passes `--env-file` with a missing temporary path; an autouse fixture (`:156`) puts `DATA_DIR` under `tmp_path`. The whole suite passes (497) with `OPENROUTER_API_KEY` unset, hostile values exported for six config variables, and every socket connect and DNS lookup made to raise.

6. **"Carry-forwards from progress/review_intake_chat.md …"** → **not met: (b) in one path and (d)**; (a), (c) and (e) are met.
   - **(a) met.** `:615`. Test `:1393` with its control `:1425`. Measured on a pipe and on a terminal: `/file yes.md` at the confirmation prompt, then `/quit` → exit 1, two Intake calls (the file went to the agent as a correction), no spec file, no `create_mode`. A file whose whole content is `yes`, `sí`, `si`, `/quit`, `/salir`, `YES` or padded `yes` never becomes a command. Mutation "bare file text": 9 red.
   - **(b) not met in the blocking fallback — RC2.** Met on the path Linux uses: `:582-584`; tests `:1437`, `:1461`, `:1480`. Measured: stdin closed at once, Ctrl-D at the first prompt and Ctrl-D at the confirmation prompt each exit 1 with `nothing was generated` and no traceback. Mutation "end of input answered with an empty line": 1 red.
   - **(c) met.** Strict UTF-8 `:549-554`; cap `:541-548`; `config.py:96`, `:127`, `:154`, `:222`, `:399-401`; `.env.example:46`. Tests `:1238` (4 cases), `:1276`, `:1288`; `tests/unit/test_config.py:259`, `:300`, `:317`. Measured with a 64-byte cap: 65 bytes refused, 64 attached; Latin-1, UTF-16 with and without a byte-order mark, a truncated UTF-8 tail, encoded surrogates and a NUL byte all refused. Mutations: oversized file cut instead of refused, 2 red; invalid bytes replaced, 1 red.
   - **(d) not met — RC1.** Code `:147-152`, `:693-696`; tests `:1534` (7 kinds), `:1564` (3 defects not swallowed). Mutations: bare `Exception`, 3 red; `OpenAIError` removed, 4 red. The measured table is under RC1.
   - **(e) met.** `prompts/intake.md:78-80` names `/file <path>`, `.md` and `.txt`; the CLI uses the same (`:125-126`, test `:1335`) and announces it before the chat (`:157-162`, `:687`). `--help` describes create as "the whole paper" and contains no "thesis chapter"; the menu labels are at `:114-118`.

7. **"Ctrl-C at the chat prompt ends the process promptly, without needing a further Enter … Evidence is a measured run on the current platform … say explicitly which platforms were NOT run."** → **met, on Linux**
   - Variant: the cancel-aware reader (`:298-423`), released when the chat coroutine ends (`:636-640`), exit 130 (`:690-692`). `progress/current.md:79-100` records the variant, the measurements and the platforms not run.
   - My re-measurement, real CLI (`python -m thesis_agents --mode chat`) blocked at its first prompt for 1.0 s, time from the signal to process exit, three rounds:

     | stdin | Signal | Exit code | Seconds |
     |---|---|---|---|
     | pipe, left open | SIGINT to the process | 130, 130, 130 | 0.33, 0.34, 0.33 |
     | terminal (pty) | Ctrl-C keystroke | 130, 130, 130 | 0.32, 0.31, 0.33 |
     | terminal (pty) | Ctrl-C keystroke after a half-typed line | 130, 130, 130 | 0.35, 0.31, 0.33 |

     Every round printed `Chat cancelled (Ctrl-C): nothing was generated.`, with no traceback and no spec file. Control: with no signal the process was still waiting after 3 s. My times include up to 0.02 s of my own polling.
   - Not run by anyone: Windows, macOS, Python 3.14. On Windows the reader falls back to a blocking read, so Ctrl-C is expected to still need Enter there.
   - Tests `:1598`, `:1701`, `:1729`. Mutation "poll slice of 60 s": 3 red.

8. **"uv run ruff check . clean; bash init.sh green."** → **met** — `All checks passed!`; `31 files already formatted`; `bash init.sh` rc 0, **497 passed**, `[OK] Environment ready`.

## Required Changes

### RC1 — catch the backend failure that has a type: `json.JSONDecodeError` (item 6d)

What I measured, with the real SDK and the real `OpenRouterClient` over an in-process `httpx.MockTransport` (no socket opened), one user message, then end of input:

| Backend answers | Leaves `run_intake` as | Result |
|---|---|---|
| connection error; read timeout | `APIConnectionError`; `APITimeoutError` | clear message, exit 1 |
| HTTP 401, 402, 429, 500; 502 with an HTML body | subclasses of `APIStatusError` | clear message, exit 1 |
| 200 with an error payload; 200 with empty `choices` | `ModelBehaviorError` | clear message, exit 1 |
| 200 with `content: null` | nothing; treated as an unreadable reply | chat goes on |
| **200, JSON content type, empty body** | **`json.JSONDecodeError`** (`openai/_response.py:268`) | **traceback**, exit 1 |
| **200, JSON content type, invalid JSON** | **`json.JSONDecodeError`** | **traceback**, exit 1 |
| 200 with an HTML body; 200 with JSON that is a list or a string | bare `AttributeError` (`agents/models/openai_chatcompletions.py:225`) | traceback, exit 1 |

In every row `create_mode` was not called and nothing was saved, so the safe half of 6d holds everywhere. The "clear message" half fails in the last three rows.

- The two `JSONDecodeError` rows are the required change. The type is specific, and an empty 200 body is a plausible gateway failure. The report (section 1 point 1, and the table in D3) states that the only uncaught kind has no type of its own; these two were not probed.
- It is safe to catch. The only JSON parsing under `run_intake` is the reply parser, and its errors are handled inside the chat (`core/intake.py:472-474`). A `JSONDecodeError` that leaves `run_intake` can only come from the HTTP layer.
- Required: add `json.JSONDecodeError` to `BACKEND_ERRORS` (`cli.py:147-152`; `json` is already imported) and update the comment at `:141-146`. Add the case to `_backend_failures()` (`tests/unit/test_cli.py:1518-1530`) so that `:1534` covers it. Keep `:1564` as it is: `AttributeError` must stay uncaught. Correct the report's two statements.
- I tried exactly that one-line change in a scratch copy: both bodies end in `error: … the model service failed during the chat (JSONDecodeError: Expecting value: line 1 column 1 (char 0)) …`, exit 1, and the 118 CLI tests still pass.
- The `AttributeError` row is **not** part of RC1. See "Scrutiny point 6".

### RC2 — the blocking fallback must always make progress (item 6b, architecture §6.2)

`ConsoleReader._read_blocking` (`cli.py:405-423`) calls the text stream's own `readline()` (`:410`) and re-raises its `UnicodeError` (`:411-412`). `ask_user` answers every `UnicodeError` with a notice and another read (`:577-581`), with no bound. That is only safe if a failed read consumes the bad line and nothing else. On a stream that decodes strictly, it does neither:

- Once the input ends in an incomplete UTF-8 sequence, `readline()` raises again on every call (measured: 100,000 times in a row).
- After an invalid byte, the stream throws away the rest of the chunk it had read.

Measured through the real `cli.main` in a child process, with `select` made to refuse descriptor 0 (the same simulation as the repository's own test at `tests/unit/test_cli.py:1912`) and `PYTHONIOENCODING=utf-8`, which makes stdin decode strictly:

| stdin | Blocking fallback | Polling path (what Linux uses) |
|---|---|---|
| `Define el cap\n`, `mal \xc3`, end of input | **still running at 6 s: 442,814 notices, 65 MB of output; killed** | 1 notice, exit 1 |
| `mal \xff\n`, `Define el cap\n`, `/quit\n` | 1 notice, then the two valid lines are lost: 0 Intake calls, exit 1 | 1 notice, the valid line reaches the chat, exit 1 |

With Python 3.15's default stdin (`surrogateescape`) the fallback handles both inputs correctly, through the check at `:420-422`.

- Reach: only where stdin cannot be polled (always on Windows; on POSIX only for a stream without a usable descriptor) **and** its text layer decodes strictly (for example `PYTHONIOENCODING=utf-8`; not the 3.15 default). It cannot be reached through descriptor 0 on Linux.
- Why it is required all the same: it is an unbounded loop below `run_intake`'s turn counter, so it defeats the bounded chat of architecture §6.2 and the "end of input aborts" of item 6b. The fallback exists for a platform nobody has run, so a simulated run is the only evidence there is for it. The claim "that line is consumed, so the caller can simply ask again" (`read_line` docstring `:348-349`, report D2) is true only on the polling path.
- Required behaviour: on both paths, every `read_line` call makes progress. An undecodable line raises once and consumes exactly that line; at end of input the call returns `None`.
- One way that worked in a scratch copy (the two inputs above then behave like the polling path, and the 118 CLI tests still pass): when the stream has a `buffer`, read bytes with `self._stream.buffer.readline()` and decode each line strictly, as the polling path does; keep the text `readline()` only for streams without a `buffer`.
- Required tests, on a select-refusing pipe whose stream decodes strict UTF-8: (i) a bad line followed by good lines gives one `UnicodeError`, then the good lines; (ii) a truncated tail gives one `UnicodeError`, then `None`; (iii) through `main`, such a chat ends with exit 1 and no `create_mode` call.

## Scrutiny points (the leader's list)

### 1. `ConsoleReader` — holds on the polling path; RC2 on the fallback

| Tried | Result |
|---|---|
| 2,000 lines in one write, pipe left open | all returned, in order |
| then no input for 3 s | still waiting; 0.8 ms of CPU, so no busy-spin |
| `close()` while a read waits (pipe; terminal) | released in 0.007 s; 0.004 s |
| last line without a newline, then end of input | returned; then `None`, `None` |
| half a line, writer still open, end of input later | waits; the half line is returned at end of input |
| undecodable lines (mid-input, a lone lead byte, an unterminated last line) | one `UnicodeError` each; the lines after them intact |
| a multi-byte character split across two writes | read correctly once complete |
| CRLF, empty lines, blank lines | endings stripped; nothing dropped |
| one 64 MB line | returned whole, in 6.2 s of CPU (observation 1) |
| terminal: an edited line, Ctrl-D mid-line then again, Ctrl-D on an empty line | the edited text; the half line at the second Ctrl-D; end of input stays end of input |
| terminal hang-up while a read waits | `None` at once; no spin afterwards |
| stdin is `/dev/null`, a regular file, a directory, a closed stream; descriptor closed under a waiting read | `None` or the lines; never a hang |
| descriptor above `FD_SETSIZE`; a non-blocking descriptor | falls back and reads; waits and reads |
| CLI in a child: menu answer and chat lines in one burst (pipe; terminal) | exit 0, nothing lost between menu and chat |
| a 2 MB line at the chat prompt | accepted and sent as one message (observation 1) |

### 2. `/file` vetting — nothing refused got through

| Tried | Result |
|---|---|
| `.env`, `.env.local`, `x.env.md`, `.ENV`, `.Env.TXT`, `prod.env`, a quoted `.env`, `docs/../.env` | refused: secret |
| link `notes.md` → `.env`; a chain of two links; a relative link; an innocent target behind a link named `.env.md` | refused: secret |
| link `env.txt` → `/proc/self/environ` | refused: unsupported type |
| `data/output/final.md`, `…/drafts/s.md`, `…/traces/x.txt` | refused: generated output |
| a file link into output; a directory link to output; `docs/../data/output/…`; a relative path with the working directory inside output | refused: generated output |
| `OUTPUT_DIR` itself a link, file named through either path; `DRAFTS_DIR` outside output | refused: generated output |
| a sibling folder `data/output-old/`; `data/sources/paper.md` | attached (correct) |
| a file inside a folder named `.env/` or `proj.env/` | attached (decision D4) |
| a directory; a FIFO; a link to a FIFO; links to `/dev/zero`, `/dev/tty`, `/dev/stdin` | refused at once; nothing blocked |
| a symlink loop; a dangling link; a NUL in the path; `~unknownuser`; a 300-character name; a 6,000-character path; a file without read permission | refused, no exception escaped |
| cap + 1 byte; invalid UTF-8 of six kinds; empty; a byte-order mark only | refused |

Two limits of a rule that goes by name, neither a defect against the acceptance text:
- A hard link to `.env` with an innocent name is attached. Both names are the same file and nothing in the name tells them apart.
- `pautas.envio.md` is refused as "a secrets file", because *envío* contains `.env` after a dot.

### 3. Pre-run only — confirmed

See items 3 and 4. Also measured: with `SPECS_DIR` below a regular file, and below `/proc`, the CLI printed `error: cannot save the spec …`, printed the spec itself, exited 1 and did not call `create_mode`.

### 4. `create` and `review` — happy paths unchanged; the three edge changes are acceptable

I ran the pre-feature CLI (`git show HEAD:…/cli.py`, in a scratch copy) to get the old behaviour instead of reading it.

| Edge | Before (measured) | Now (measured) | Ruling |
|---|---|---|---|
| `--mode create` without `--spec` | argparse on stderr, `the following arguments are required: --spec`, exit 2 | CLI on stdout, `error: --spec <DocSpec.json> is required for --mode create.`, exit 2 | Acceptable. The parser can no longer require `--spec`, because chat takes none. Same exit code. Stdout is where this CLI has printed every boundary error since feature 10. |
| the mode prompt | `Select mode ('create', 'review'): ` | the numbered menu; a mode name is still accepted | Acceptable. Item 1 asks for the menu; old answers still work. |
| end of input at the mode prompt | `EOFError` traceback, exit 1 | `error: No mode selected: the input ended.`, exit 2 | Acceptable; an improvement. |

One consequence of the first row: without `--mode` and without `--spec`, the menu is now shown before the missing spec is reported.

### 5. Ctrl-C — confirmed on Linux

See item 7.

### 6. Backend errors and layering

- **Is item 6d met?** Not yet: RC1. With RC1 done it is met for every backend failure that has a type of its own, which is what the report set out to claim.
- **The `AttributeError` family** (a 200 whose body is not a chat-completion object) cannot be closed inside this feature. Catching `AttributeError` in the entrypoint would hide real defects, and the implementer's test `:1564` rightly pins that it is not swallowed. The fix is a typed error raised by `adapters/openrouter.py` around `runner.run`. Carry-forward 1.
- **Is importing `openai` and `agents.exceptions` in the entrypoint a layering problem?** Not a violation of §4 as written. The arrow points downward, the entrypoint is the composition root and already imports `adapters`, and importing exception types does not touch the outside world. It is a coupling that should go: once the adapter raises a typed error, `cli.py` should import that one type from `adapters.openrouter` and drop lines `:76-77`. Carry-forward 1.

## Rulings on the implementer's decisions

| Decision | Ruling | Why |
|---|---|---|
| D4 — the `.env` rule goes by the file's name, typed and resolved | **Acceptable as is** | The acceptance says "name". Links are followed first, and no link variant got through. Extending the rule to directory names would refuse every file of a project kept under a folder such as `.envs/`. |
| D5 — `drafts_dir` is refused too | **Acceptable as is** | Stricter than the acceptance, in the direction of architecture §3.1, which puts the drafts in the `data/output/` row. Works when `DRAFTS_DIR` is elsewhere (measured). |
| D6 — spec saved as `<title-slug>-chapter-<n>.json` | **Acceptable as is** | The name is still `<slug>.json`; the acceptance does not say of what. Without the chapter number the chapters of one thesis would overwrite each other's spec. Leader: sync `architecture.md:124`. |
| D8 — `--spec` with `--mode chat` is an error | **Acceptable as is** | Failing loudly beats silently ignoring a file the user may believe is in use. Exit 2, clear message, test `:829`. |
| D9 — a fresh client for `create_mode` | **Acceptable as is** | The chat and the pipeline run in two event loops; a client's connections belong to the loop that opened them. Pinned by `:863`. I confirmed that the pipeline receives the second client. I did not re-measure the duplicated request the report describes. |
| D14 — `cli.py` is 875 lines, with terminal and file I/O | **Carry-forward, not a violation to fix now** | "Thin" in §4 is about routing, and there is none beyond mode selection (`:836-852`). The architecture itself gives this I/O to the CLI: guidelines files are "read by the CLI" (§5) and `data/specs/` is "written by the CLI only" (§3.1). The feature's paths allowed no new module. Carry-forward 2. |

## Checkpoints

- C1: [x] — all harness files and the three rules exist; `bash init.sh` exits 0.
- C2: [x] — only feature 15 is `in_progress`; its dependencies 10, 13 and 14 are `done`; the tests of the `done` features pass. `progress/current.md` describes the active session and still carries sections of features closed in it, which is leader cleanup at close.
- C3: [x] — arrows point downward; `Attachment` and `DocSpec` are typed; every path and the size cap come from `config.py`; no secret is read or logged in the CLI; no dependency change. `openai` (`cli.py:77`) and `httpx` (`tests/unit/test_cli.py:48`) are imported directly but pinned only through `openai-agents` in `uv.lock`, as `adapters/openrouter.py:26` already was. `print()` is the CLI's user interface, as in feature 10.
- C4: [x] — `tests/unit/test_cli.py` mirrors the module; concrete assertions; client, intake and controller injected and faked; files under `tmp_path`; 497 green with sockets blocked. The fallback's missing error-path tests are part of RC2.
- C5: [x] (feature scope) — no stray artifact from this feature; feature 15 is correctly still `in_progress`; both new variables are documented in `.env.example`. The `progress/history.md` entry is the leader's at session close.

The verdict rests on acceptance items 6b and 6d, not on a checkpoint.

## Non-blocking observations

1. **A line read from stdin has no size limit, and buffering a long one is quadratic.** A 64 MB line took 6.2 s of CPU: `_read_polling` rescans and copies the whole buffer for every chunk (`:381`, `:401`). A 2 MB piped line was sent to the model as one message, which bypasses the attachment cap. A terminal limits a typed line to 4,095 bytes, so this needs piped input. Capping a line at `max_attachment_bytes` and searching only the new chunk would close both.
2. **Spec file names.** Titles that differ only in non-ASCII characters collide: `¿¡ñ!?` and `..` both give `chapter-2.json`. A title whose slug exceeds about 240 characters cannot be saved (`File name too long`); this is handled — nothing is generated and the spec is printed — but the same slug names the `.docx`. A second chat for the same chapter replaces the earlier spec without a warning.
3. **The nested suite run can outlive its parent.** `tests/unit/test_config.py:407-428` uses `subprocess.run(..., timeout=300)` without a new session. If the outer pytest is killed, the nested pytest keeps running until it finishes; with this feature it also starts the two CLI subprocess tests. `start_new_session=True` plus a process-group kill on timeout would make that robust.
4. **Every CLI error goes to stdout**, including the new ones. This is the convention since feature 10; a script cannot separate errors from results by stream.
5. **Ctrl-C at the mode menu, and during `create_mode` after a chat, ends in a traceback**, as in create mode today. After a chat the spec is already saved, so the run can be repeated.

## Carry-forwards

For the backlog (leader):

1. **A typed backend error from the adapter.** `adapters/openrouter.py` should wrap what `runner.run` raises into one typed error. That closes the `AttributeError` family, lets `cli.py` drop its two SDK imports, and gives `create` and `review` the same clean failure the chat has. Feature 18 (`token_limits`) already has the adapter in its paths.
2. **Move `ConsoleReader` and `load_attachment` out of `cli.py`** when a feature's paths allow a new module (D14).
3. **Chapters of one thesis overwrite each other's `.docx`.** I confirm the report's finding by reading: `core/controller.py:1525` names the output from the title alone. Chat mode makes this the normal case.
4. **`data/output/` is not git-ignored**, although architecture §9 says it is (`git check-ignore` finds no rule). Chat mode now also writes `data/specs/` inside the repository.
5. **A multi-line paste is one message per line** (report section 11, point 3). A product decision.
6. **Real-model smoke of the chat on the flash tier.** Still pending; the user's decision.
7. **Windows.** Ctrl-C still needs Enter there by design of the fallback, and RC2 concerns that same path. Neither was run on Windows.

Documentation sync, leader-owned (`.claude/rules/architecture.md`): the spec file name at `:124`; the two new variables; the exit codes 0 / 1 / 2 / 130; that the menu also accepts a mode name; that `--spec` with `--mode chat` is an error.

## Not verified

- Any behaviour with a real model.
- Windows, macOS, Python 3.14.
- The pipeline after a chat beyond its first stage. I stopped the real `create_mode` at the Researcher call.
- The report's loopback smoke (section 7) and its duplicated-request measurement (D9). I used in-process fakes only and opened no socket.
- The implementer's 96 mutations. I ran 15 of my own plus a control.
- The two CLI subprocess tests under the socket blocker: they replace `PYTHONPATH`, so the blocker did not reach those child processes. They make no model call before the first prompt.
- A real terminal emulator driven by hand. The terminal rows are a pseudo-terminal driven by a script.

## Commands run

All Python went through `uv run`. Probe scripts, a scratch copy of the repository (run with `uv run --no-sync --project <repo>`, so no second environment was created) and all temporary data lived in the session scratchpad outside the repository and were deleted afterwards. Every child started by my harness ran in its own session, and its process group was killed when its scenario ended; every other command ran in the foreground under `timeout -k` and finished on its own. No `pytest` or `thesis_agents` process was left running, and the repository has no `data/` folder.

| Command | Result |
|---|---|
| `uv run ruff check .` | `All checks passed!`, rc 0 |
| `uv run ruff format --check .` | `31 files already formatted`, rc 0 |
| `bash init.sh` | rc 0; `feature_list.json valid (18 features, 15 done, 1 in progress)`; **497 passed in 16.86s**; `[OK] Environment ready` |
| `uv run pytest tests -q -m integration` | 497 deselected (no integration test exists) |
| collect-only | `test_cli.py` 118 cases (67 functions), `test_config.py` 33 |
| whole unit suite, key unset, six config variables exported with hostile values, sockets and DNS blocked (also in the nested run) | 497 passed; positive control: a connect under the blocker raises the blocker's error |
| reader probe (26 in-process cases on real pipes and terminals) | table under scrutiny point 1 |
| attachment probe (60 paths) | table under scrutiny point 2 |
| CLI in a child, 18 chat scenarios on pipe and terminal | items 2, 3, 4 and 6 |
| CLI in a child, 11 create / review / menu edges; pre-feature CLI at 3 edges | item 1 and scrutiny point 4 |
| backend probe, 15 failure kinds through the real SDK over `httpx.MockTransport` | table under RC1 |
| fallback probe, 5 cases through `cli.main` in a child | table under RC2 |
| Ctrl-C, 3 rows × 3 rounds, plus a no-signal control | item 7 |
| real `create_mode` after a chat, stopped at the first stage; re-run of the saved spec | item 3 |
| AST comparison of the feature-10 tests with `HEAD` | 8 identical, 2 changed, 0 removed |
| `git status --short` and SHA-256 of 37 files, before and after | identical, plus this review file |

Mutation pass on the scratch copy (one text replacement each; `tests/unit/test_cli.py` only; baseline 118 passed; "red" is the number of failing cases). All 16 were caught, none hung, and the slowest run took 21 s.

| Behaviour broken | Red |
|---|---|
| control: `EXIT_OK` is 3 | 3 |
| item 6a: `/file` returns the bare file text | 9 |
| item 2: `.env` rule on the typed name only | 1 |
| item 2: output rule on the unresolved path | 2 |
| item 2: `.pdf` accepted | 3 |
| item 2: a refused `/file` line is sent to the chat | 22 |
| item 3: `run_intake` returning `None` exits 0 | 43 |
| item 3: create runs although the spec was not saved | 1 |
| item 4: reader left open when the chat ends | 3 |
| item 6b: end of input answered with an empty line | 1 |
| item 6c: oversized file cut instead of refused | 2 |
| item 6c: invalid UTF-8 replaced instead of refused | 1 |
| item 6d: bare `Exception` in `BACKEND_ERRORS` | 3 |
| item 6d: OpenAI client errors not caught | 4 |
| item 1: menu answer 2 dispatches review | 4 |
| item 7: poll slice of 60 s | 3 |

---

## Re-review (cycle 1)

**Verdict: APPROVED.**

Both required changes are fixed. I confirmed each by re-running my own measurements, not from the fix notes. All eight acceptance items are now met. `bash init.sh` is green with **506 passed**; `uv run ruff check .` and `uv run ruff format --check .` are clean.

Re-reviewed 2026-10-10 on the same machine (Linux 7.2.5, Python 3.15.0, uv 0.13.0). Scope: RC1, RC2 and a regression check of the two changed files. No mutation probes were run, as instructed. No real model was called and no socket was opened.

One backend failure still ends in a traceback, as ruled in the first review: an HTTP 200 whose body is not a chat-completion object leaves the SDK as a bare `AttributeError`. It cannot be closed inside this feature and stays carry-forward 1.

### RC1 — fixed

- Code: `json.JSONDecodeError` is the fifth entry of `BACKEND_ERRORS` (`cli.py:152-158`). The comment above it (`:141-151`) says why it is safe to catch and names the `AttributeError` case that is still not covered.
- Measured, through the real `cli.main` in a child process, with the real SDK and the real `OpenRouterClient` over an in-process `httpx.MockTransport`, one user message and then end of input:

  | Backend answers | First review | Now |
  |---|---|---|
  | 200, JSON content type, empty body | `JSONDecodeError` traceback, exit 1 | `the model service failed during the chat (JSONDecodeError: Expecting value: line 1 column 1 (char 0))`, exit 1, no traceback |
  | 200, JSON content type, invalid JSON | `JSONDecodeError` traceback, exit 1 | same clear message, exit 1, no traceback |
  | 200 with an HTML body; 200 with a JSON list | `AttributeError` traceback, exit 1 | unchanged, as intended |
  | a plain `ValueError` raised by the model client | — | escapes `main`, as intended |
  | HTTP 500; 200 with empty `choices` | clear message, exit 1 | unchanged |

  In all seven runs `create_mode` was not called and no spec was saved.
- Tests: the case `empty-or-invalid-json-body` is in `_backend_failures()` (`tests/unit/test_cli.py:1610`), so `:1615` covers it. `:1645` is unchanged, so `AttributeError` must still escape. New `:1663` pins that a plain `ValueError` escapes and that `ValueError` is not in `BACKEND_ERRORS`.
- Report: section 1 point 1 and the D3 table now state that the two `JSONDecodeError` bodies were not probed at the first submission. I read both passages.

### RC2 — fixed

- Code: `_read_blocking` (`cli.py:421-456`). When the stream has a binary `buffer`, the fallback reads one line of bytes from it and decodes that line strictly, as the polling path does. The stream's text layer is used only for a stream without a `buffer`. The polling path (`:392-419`) is untouched.
- Measured, through the real `cli.main` in a child process, with `select` made to refuse descriptor 0 and `PYTHONIOENCODING=utf-8` (the child reported `sys.stdin.errors == "strict"`), a scripted model client counting the Intake calls:

  | stdin | Path | First review | Now |
  |---|---|---|---|
  | `Define el cap\n`, `mal \xc3`, end of input | blocking fallback | still running at 6 s, 442,814 notices | exit 1, 1 notice, 1 Intake call, 3 reads |
  | same | polling | exit 1, 1 notice | exit 1, 1 notice, 1 Intake call, 3 reads |
  | `mal \xff\n`, `Define el cap\n`, `/quit\n` | blocking fallback | exit 1, the valid lines lost (0 Intake calls) | exit 1, 1 notice, 1 Intake call, 3 reads |
  | same | polling | exit 1, 1 notice, 1 Intake call | exit 1, 1 notice, 1 Intake call, 3 reads |

  In every "now" row the Intake prompt held the valid line and not the bad one, `nothing was generated` was printed, and there was no traceback. The four rows gave the same results with stdin opened as `utf-8:surrogateescape`. The fallback now matches the polling path.
- Further fallback inputs, all ending by themselves: three bad lines then end of input (3 notices, exit 1); 200 bad lines then `/quit` (200 notices, 201 reads, exit 1); a CRLF line then `/quit`; empty input.
- In-process, on a select-refusing pipe that decodes strict UTF-8: a bad unterminated last line and a lone truncated byte each raise once, then `None`; three lines written at once to a pipe that stays open are all returned, and the fourth read waits; a Latin-1 stream reads `sí`; a closed stream and a detached stream give `None`.
- The three tests I asked for exist and assert what I specified:

  | Asked for | Test | What it asserts |
  |---|---|---|
  | (i) a bad line, then good lines | `:2030`, on both paths | strict stream; one `UnicodeError`; then `buena ñ` and `otra`; then `None` |
  | (ii) a truncated tail | `:2052`, on both paths | strict stream; `buena`; one `UnicodeError`; then `None` twice |
  | (iii) through `main` | `:1553`, two inputs | select refused, `sys.stdin.errors == "strict"`; exit 1; no `create_mode`; no spec folder; exactly 3 reads; one Intake call whose prompt holds the valid line and not the bad one; exactly one notice |

  Test (iii) counts reads through `_count_reads` (`:1523`), which closes the reader after 50. A reader that stops making progress therefore fails the test at once instead of printing until the 10 s watchdog.
- Docstrings: `read_line` (`:351-366`) and the class (`:321-325`) now state the guarantee for both paths. Report D2 is corrected.

### Ruling on the addition beyond my sketch — acceptable as is

A stream with neither a descriptor nor a `buffer`, whose own `readline()` raises `UnicodeError`, raises once and is then treated as ended (`cli.py:437-441`; test `:2088`).

- It closes the last hole in "every call makes progress". Such a text layer can fail for ever: the test shows it raising three more times, and my first review measured 100,000.
- What that layer consumed cannot be known, so ending the input is the only choice that is certain to terminate. It fails closed: the chat aborts and nothing is generated.
- The cost, measured: on such a stream, valid lines after a bad line are not read (`mal \xff\n`, `buena\n`, `otra\n` gives one error, then `None`). The `read_line` docstring names this case.
- Reach is negligible. The real `sys.stdin` always has a `buffer`; a replacement without one, such as `io.StringIO`, holds text that is already decoded and does not raise. Lone surrogates in such text are still rejected line by line (`:451-455`, test `:2106`).
- One cosmetic wart, non-blocking: in that case the user reads "Please type it again" and the chat then ends.

### Regression check

- `cli.py` (875 → 908 lines): I read the whole file against the version I reviewed. Two regions differ: the `BACKEND_ERRORS` block (`:141-158`) and, in `ConsoleReader`, the two docstrings and `_read_blocking` (`:321-325`, `:351-366`, `:421-456`). Everything from `_resolve_mode` (`:459`) to the end is the reviewed text moved down 33 lines. The four helpers above the reader are identical to `HEAD` by AST, as before.
- `tests/unit/test_cli.py`: 67 → 72 test functions, 118 → 127 cases. New are five test functions, one parametrized case, two helpers (`_refuse_select` `:1511`, `_count_reads` `:1523`) and `_TextOnlyStream` (`:2074`). Every earlier test is still there: those before `:1510` sit on the same lines, the later ones are shifted by a constant offset, and 17 distinctive assertions I relied on in the first review are present. No skip or xfail was added.
- Limit of this check: the working tree is uncommitted and I had deleted my scratch copy, so I had no saved copy of the reviewed files to diff byte for byte. The comparison is by reading and by the checks above.
- Files that also changed since my first review, none of them in this re-review's scope: `.gitignore` (now ignores `data/output/`), `feature_list.json` (19 features; a new 19 `output_naming`), `progress/current.md` and the implementer's report.

### Acceptance status

| Item | Status |
|---|---|
| 1, 2, 3, 4, 5, 7 | met (first review; unchanged code) |
| 6a, 6c, 6e | met (first review; unchanged code) |
| 6b | **met** — RC2 fixed |
| 6d | **met** for every backend failure that has a type of its own — RC1 fixed; the `AttributeError` family is carry-forward 1 |
| 8 | met — 506 passed, ruff clean |

### Checkpoints

- C1: [x] — `bash init.sh` exits 0.
- C2: [x] — only feature 15 is `in_progress`; dependencies 10, 13 and 14 are `done`.
- C3: [x] — no new import, no dependency change, layering unchanged.
- C4: [x] — the fallback's error paths now have tests; 506 green, also with `OPENROUTER_API_KEY` unset.
- C5: [x] (feature scope) — feature 15 is correctly still `in_progress`; I did not mark it `done`.

### Still open, none blocking

- Carry-forwards 1 to 7 and observations 1 to 5 of the first review stand. Two have since been taken up by the leader: `.gitignore` now ignores `data/output/` (carry-forward 4), and feature 19 `output_naming` exists (carry-forward 3).
- New, cosmetic: the "type it again" notice before the abort on a buffer-less stream whose text layer fails.
- Windows was still not run. The fallback is exercised only by making `select` refuse the descriptor on Linux.

### Commands run (cycle 1)

All Python went through `uv run`. The probe scripts lived in the session scratchpad and were deleted afterwards. Each child process ran in its own session and its process group was killed when its run ended. Nothing was left running, the repository has no `data/` folder, and the only repository file I changed is this review.

| Command | Result |
|---|---|
| `uv run ruff check .` | `All checks passed!`, rc 0 |
| `uv run ruff format --check .` | `31 files already formatted`, rc 0 |
| `bash init.sh` | rc 0; `feature_list.json valid (19 features, 15 done, 1 in progress)`; **506 passed in 17.11s**; `[OK] Environment ready` |
| `env -u OPENROUTER_API_KEY uv run pytest tests -q -m "not integration"` | 506 passed |
| collect-only, `tests/unit/test_cli.py` | 127 cases, 72 functions |
| RC1 probe: 7 backend answers through `cli.main` in a child | table under RC1 |
| RC2 probe: 2 inputs × 2 paths × 2 stdin error handlers, plus 4 further fallback inputs, through `cli.main` in a child | table under RC2 |
| fallback probe in-process, 15 cases | under RC2 and the ruling |
| AST comparison of four helpers with `HEAD`; presence of 17 earlier assertions | regression check |
| `git status --short` and SHA-256 of the other 38 modified or untracked files, before and after | identical |
