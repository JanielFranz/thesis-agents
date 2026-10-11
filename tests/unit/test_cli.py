"""Unit tests for the CLI composition root (features 10 and 15).

Fully offline: the async controller entrypoints (``create_mode`` /
``review_mode``) and the client builder are monkeypatched, so no network, no
real model, and no real client is constructed. ``.env`` loading is pointed at a
nonexistent tmp path so the real repository ``.env`` is never consulted. The
dummy ``OPENROUTER_API_KEY`` comes from the autouse conftest fixture, so
``load_config()`` succeeds without the real secret. An autouse fixture moves
``DATA_DIR`` under ``tmp_path``, so every path of a run — ``specs_dir``,
``output_dir``, the traces — is a temporary one.

**stdin is a real pipe, not a mock.** The ``keyboard`` fixture replaces
``sys.stdin`` with the read end of an ``os.pipe()`` and hands the test the write
end, so the CLI's reader runs its real ``select`` / ``os.read`` path. A test
"types" its script and then hangs up (end of input), so a chat that asks more
than scripted aborts and the test fails instead of blocking. An autouse
watchdog closes any reader that is still waiting after ``WATCHDOG_S``, so even a
reader that no longer notices the end of its input is a red test, not a hang.

Chat mode is tested at two depths: with ``run_intake`` replaced by a small fake
(dispatch, ``/file``, exit codes), and with the **real** ``run_intake`` driven
by a scripted model client (confirmation, corrections, end of input, backend
failures). Ctrl-C is tested on the real CLI in a subprocess blocked at the chat
prompt — on a pipe and on a pseudo-terminal — with no model call made.

Tests assert concrete results: exit codes, which callables were and were not
called and with what, the JSON written to ``specs_dir``, the exact text that
reaches the chat.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import select
import signal
import subprocess
import sys
import threading
import time
import tracemalloc
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import openai
import pytest
from agents.exceptions import MaxTurnsExceeded, ModelBehaviorError, ModelRefusalError

from config import ROOT_DIR, load_config
from thesis_agents.adapters.openrouter import StageResult, StageUsage
from thesis_agents.agents import load_prompt
from thesis_agents.core import intake
from thesis_agents.core.intake import (
    CONFIRM_PROMPT,
    OPENING_TEXT,
    USER_PROMPT,
    format_attachment,
)
from thesis_agents.entrypoints import cli
from thesis_agents.schemas.models import DocSpec

VALID_SPEC = {
    "title": "Chapter One",
    "docType": "thesis-chapter",
    "format": "docx",
    "language": "en",
    "chapter": {"number": 1, "title": "Introduction"},
    "audience": "thesis committee",
    "targetWords": 3000,
    "citationStyle": "APA",
    "requirements": ["cover the research question"],
    "notes": "first chapter",
}

#: A spec as the chat produces it: a thesis chapter with structure and rules.
CHAT_SPEC = {
    "title": "Sistema de alerta temprana de deserción universitaria",
    "docType": "thesis-chapter",
    "format": "docx",
    "language": "es-PE",
    "chapter": {"number": 2, "title": "Marco teórico"},
    "audience": "Jurado de tesis",
    "targetWords": 4000,
    "citationStyle": "APA 7",
    "requirements": ["Definir la deserción universitaria"],
    "notes": "",
    "structure": [
        {"heading": "2.1 Antecedentes", "guidance": "Nacionales", "targetWords": 1200},
        {"heading": "2.2 Bases teóricas", "guidance": "", "targetWords": None},
    ],
    "rules": ["Redacción en tercera persona"],
    "context": "Tesis de Ingeniería de Sistemas",
}
CHAT_SPEC_FILE = "sistema-de-alerta-temprana-de-deserci-n-universitaria-chapter-2.json"

#: Seconds a subprocess may take to reach the chat prompt (interpreter start
#: plus the SDK import), and to end after SIGINT. Both are generous: what the
#: tests discriminate is "ends" against "never ends" (measured: about 0.25 s).
STARTUP_TIMEOUT_S = 30.0
INTERRUPT_BUDGET_S = 5.0

#: No in-process test waits on stdin for more than a fraction of a second. A
#: reader still waiting after this long means the code under test no longer
#: terminates; the watchdog then closes it and fails the test.
WATCHDOG_S = 10.0

posix_only = pytest.mark.skipif(
    sys.platform == "win32", reason="signals and pseudo-terminals are POSIX-only"
)


@dataclass
class _FakeResult:
    """Stand-in for CreateResult / ReviewResult (only what the CLI prints)."""

    approved: bool
    output_path: Path


def _write_spec(tmp_path: Path, payload: dict[str, object]) -> Path:
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(payload), encoding="utf-8")
    return spec_path


def _missing_env(tmp_path: Path) -> Path:
    """A .env path that does not exist, so the real repo .env is never read."""
    return tmp_path / "does-not-exist.env"


def _chat_argv(tmp_path: Path) -> list[str]:
    return ["--mode", "chat", "--env-file", str(_missing_env(tmp_path))]


class _Recorder:
    """Records the last call to an async controller stub."""

    def __init__(self, approved: bool = True) -> None:
        self.called = False
        self.args: tuple[object, ...] = ()
        self.kwargs: dict[str, object] = {}
        self._approved = approved

    async def __call__(self, *args: object, **kwargs: object) -> _FakeResult:
        self.called = True
        self.args = args
        self.kwargs = kwargs
        return _FakeResult(approved=self._approved, output_path=Path("out/doc.docx"))


@pytest.fixture(autouse=True)
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every data path of a CLI run lives under ``tmp_path`` (never the repo)."""
    root = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(root))
    return root


@pytest.fixture(autouse=True)
def _reader_watchdog(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Turn a reader that never stops waiting into a failure instead of a hang."""
    readers: list[cli.ConsoleReader] = []
    released: list[cli.ConsoleReader] = []
    real_init = cli.ConsoleReader.__init__

    def tracking_init(self: cli.ConsoleReader, stream: object) -> None:
        real_init(self, stream)
        readers.append(self)

    def release() -> None:
        for reader in readers:
            if not reader.is_closed:
                released.append(reader)
                reader.close()

    monkeypatch.setattr(cli.ConsoleReader, "__init__", tracking_init)
    timer = threading.Timer(WATCHDOG_S, release)
    timer.daemon = True
    timer.start()
    yield
    timer.cancel()
    assert not released, (
        f"a ConsoleReader was still open {WATCHDOG_S}s into the test: the read "
        "loop does not terminate"
    )


@pytest.fixture
def stub_controllers(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[_Recorder, _Recorder]:
    """Replace create_mode/review_mode and the client builder (no network)."""
    create = _Recorder(approved=True)
    review = _Recorder(approved=False)
    monkeypatch.setattr(cli, "create_mode", create)
    monkeypatch.setattr(cli, "review_mode", review)
    monkeypatch.setattr(cli, "build_client", lambda config: object())
    return create, review


class _Keyboard:
    """The write end of the pipe that stands in for the user's keyboard."""

    def __init__(self, write_fd: int) -> None:
        self._write_fd: int | None = write_fd

    def type(self, text: str | bytes) -> None:
        """Send ``text`` exactly as given (include the newlines)."""
        assert self._write_fd is not None, "the keyboard already hung up"
        os.write(self._write_fd, text.encode() if isinstance(text, str) else text)

    def hang_up(self) -> None:
        """Close the pipe: the CLI sees the end of its input."""
        if self._write_fd is not None:
            os.close(self._write_fd)
            self._write_fd = None

    def script(self, *lines: str) -> None:
        """Type ``lines`` (one Enter each), then hang up."""
        self.type("".join(f"{line}\n" for line in lines))
        self.hang_up()


@pytest.fixture
def keyboard(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Keyboard]:
    """Make ``sys.stdin`` the read end of a real pipe; yield its write end."""
    read_fd, write_fd = os.pipe()
    stream = os.fdopen(read_fd, "r", encoding="utf-8", newline="")
    monkeypatch.setattr(sys, "stdin", stream)
    device = _Keyboard(write_fd)
    yield device
    device.hang_up()
    stream.close()


class _FakeIntake:
    """Stand-in for ``run_intake``: asks ``asks`` times, then returns ``result``.

    ``ask_user`` is called through ``asyncio.to_thread``, as the real chat does,
    and every answer it returns is recorded.
    """

    def __init__(self, result: DocSpec | None, asks: int = 0) -> None:
        self._result = result
        self._asks = asks
        self.called = False
        self.client: object = None
        self.answers: list[str] = []

    async def __call__(self, client, config, *, ask_user, show, agents=None):  # noqa: ANN001, ANN204
        self.called = True
        self.client = client
        show("fake opening")
        for _ in range(self._asks):
            self.answers.append(await asyncio.to_thread(ask_user, USER_PROMPT))
        return self._result


def _install_intake(
    monkeypatch: pytest.MonkeyPatch, result: DocSpec | None, asks: int = 0
) -> _FakeIntake:
    fake = _FakeIntake(result, asks)
    monkeypatch.setattr(cli, "run_intake", fake)
    return fake


def _chat_spec(**overrides: object) -> DocSpec:
    return DocSpec.model_validate({**CHAT_SPEC, **overrides})


def _question(message: str) -> str:
    """An unfinished Intake reply: one question, no spec."""
    return json.dumps({"message": message, "isComplete": False, "spec": None})


def _proposal(**overrides: object) -> str:
    """A finished Intake reply carrying the full chat spec."""
    return json.dumps(
        {
            "message": "Revisa el resumen.",
            "isComplete": True,
            "spec": {**CHAT_SPEC, **overrides},
        }
    )


class _ScriptedBackend:
    """Fake model client for the REAL ``run_intake``: replies served in order.

    A reply that is an exception is raised instead — a failing backend. An
    unscripted call fails the test.
    """

    def __init__(self, replies: list[str | Exception]) -> None:
        self._replies = replies
        self.prompts: list[str] = []

    def model_for_tier(self, tier: str) -> str:
        return f"fake/{tier}"

    async def run_stage(self, agent, prompt, *, tier, stage, max_turns=None):  # noqa: ANN001, ANN201
        index = len(self.prompts)
        self.prompts.append(prompt)
        assert index < len(self._replies), f"unexpected Intake call #{index + 1}"
        reply = self._replies[index]
        if isinstance(reply, Exception):
            raise reply
        return StageResult(
            stage=stage,
            tier=tier,
            model=f"fake/{tier}",
            output=reply,
            usage=StageUsage(
                requests=1,
                input_tokens=10,
                output_tokens=5,
                total_tokens=15,
                cost_usd=0.0,
            ),
            duration_ms=1.0,
        )


def _install_backend(
    monkeypatch: pytest.MonkeyPatch, replies: list[str | Exception]
) -> tuple[_ScriptedBackend, _Recorder]:
    """The real ``run_intake`` over a scripted model; ``create_mode`` recorded."""
    backend = _ScriptedBackend(replies)
    create = _Recorder(approved=True)
    monkeypatch.setattr(cli, "build_client", lambda config: backend)
    monkeypatch.setattr(cli, "create_mode", create)
    return backend, create


# --- create / review (feature 10; behaviour unchanged) -----------------------


def test_main_create_dispatches_create_mode_with_parsed_spec(
    tmp_path: Path, stub_controllers: tuple[_Recorder, _Recorder]
) -> None:
    create, review = stub_controllers
    spec_path = _write_spec(tmp_path, VALID_SPEC)

    rc = cli.main(
        [
            "--spec",
            str(spec_path),
            "--mode",
            "create",
            "--env-file",
            str(_missing_env(tmp_path)),
        ]
    )

    assert rc == cli.EXIT_OK
    assert create.called is True
    assert review.called is False
    spec_arg = create.args[0]
    assert isinstance(spec_arg, DocSpec)
    assert spec_arg.title == "Chapter One"
    assert spec_arg.chapter.number == 1


def test_main_review_dispatches_review_mode_with_document_text(
    tmp_path: Path, stub_controllers: tuple[_Recorder, _Recorder]
) -> None:
    create, review = stub_controllers
    spec_path = _write_spec(tmp_path, VALID_SPEC)
    doc_path = tmp_path / "submission.md"
    doc_path.write_text("# Submitted draft\n\nBody text.", encoding="utf-8")

    rc = cli.main(
        [
            "--spec",
            str(spec_path),
            "--mode",
            "review",
            "--input",
            str(doc_path),
            "--env-file",
            str(_missing_env(tmp_path)),
        ]
    )

    assert rc == cli.EXIT_OK
    assert review.called is True
    assert create.called is False
    # review_mode(document, spec, client, config, *, document_name=...)
    assert review.args[0] == "# Submitted draft\n\nBody text."
    assert isinstance(review.args[1], DocSpec)
    assert review.kwargs["document_name"] == "submission"


def test_main_review_without_input_errors_before_dispatch(
    tmp_path: Path, stub_controllers: tuple[_Recorder, _Recorder]
) -> None:
    create, review = stub_controllers
    spec_path = _write_spec(tmp_path, VALID_SPEC)

    rc = cli.main(
        [
            "--spec",
            str(spec_path),
            "--mode",
            "review",
            "--env-file",
            str(_missing_env(tmp_path)),
        ]
    )

    assert rc == cli.EXIT_USAGE
    assert review.called is False
    assert create.called is False


def test_main_invalid_spec_rejected_at_boundary_no_model_call(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    create, review = stub_controllers
    bad = dict(VALID_SPEC)
    bad["format"] = "pdf"  # not a valid DocFormat enum value
    spec_path = _write_spec(tmp_path, bad)

    rc = cli.main(
        [
            "--spec",
            str(spec_path),
            "--mode",
            "create",
            "--env-file",
            str(_missing_env(tmp_path)),
        ]
    )

    assert rc == cli.EXIT_USAGE
    # Boundary validation happens BEFORE any model call.
    assert create.called is False
    assert review.called is False
    out = capsys.readouterr().out
    assert "error" in out.lower()
    assert "DocSpec" in out


def test_main_missing_required_field_rejected_at_boundary(
    tmp_path: Path, stub_controllers: tuple[_Recorder, _Recorder]
) -> None:
    create, review = stub_controllers
    bad = dict(VALID_SPEC)
    del bad["title"]
    spec_path = _write_spec(tmp_path, bad)

    rc = cli.main(
        [
            "--spec",
            str(spec_path),
            "--mode",
            "create",
            "--env-file",
            str(_missing_env(tmp_path)),
        ]
    )

    assert rc == cli.EXIT_USAGE
    assert create.called is False
    assert review.called is False


def test_main_missing_mode_triggers_interactive_prompt(
    tmp_path: Path,
    keyboard: _Keyboard,
    capsys: pytest.CaptureFixture[str],
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    """No --mode: the menu is shown once and a mode NAME is still accepted."""
    create, review = stub_controllers
    spec_path = _write_spec(tmp_path, VALID_SPEC)
    keyboard.script("create")

    rc = cli.main(["--spec", str(spec_path), "--env-file", str(_missing_env(tmp_path))])

    assert rc == cli.EXIT_OK
    assert cli.MENU_PROMPT in capsys.readouterr().out, "the menu was not shown"
    assert create.called is True
    assert review.called is False


def test_main_missing_spec_argument_returns_usage_code(
    tmp_path: Path, stub_controllers: tuple[_Recorder, _Recorder]
) -> None:
    create, review = stub_controllers
    rc = cli.main(["--mode", "create", "--env-file", str(_missing_env(tmp_path))])
    assert rc == cli.EXIT_USAGE
    assert create.called is False
    assert review.called is False


@pytest.mark.parametrize("mode", ["create", "review"])
def test_main_create_and_review_require_spec(
    tmp_path: Path,
    mode: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    """--spec is required for create and review: rejected, nothing dispatched."""
    create, review = stub_controllers
    chat = _install_intake(monkeypatch, _chat_spec())

    rc = cli.main(["--mode", mode, "--env-file", str(_missing_env(tmp_path))])

    assert rc == cli.EXIT_USAGE
    assert create.called is False
    assert review.called is False
    assert chat.called is False
    out = capsys.readouterr().out
    assert f"--spec <DocSpec.json> is required for --mode {mode}" in out


def test_main_help_returns_zero(
    capsys: pytest.CaptureFixture[str],
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    create, review = stub_controllers
    rc = cli.main(["--help"])
    assert rc == cli.EXIT_OK
    assert create.called is False
    assert review.called is False
    assert "usage" in capsys.readouterr().out.lower()


def test_main_help_describes_three_modes_and_create_as_the_whole_paper(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Carry-forward (e): create = the whole paper, never "thesis chapter"."""
    assert cli.main(["--help"]) == cli.EXIT_OK

    text = " ".join(capsys.readouterr().out.split())
    assert "{create,chat,review}" in text
    assert "whole paper" in text
    assert "thesis chapter" not in text.lower()
    assert "Required for create and review; not used by chat" in text


def test_main_with_mode_given_never_touches_stdin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    """create with --mode is unattended from the start: stdin is not even probed."""

    class _ExplodingStdin:
        encoding = "utf-8"

        def __getattr__(self, name: str) -> object:
            raise AssertionError(f"stdin.{name} was used in an unattended run")

    create, _ = stub_controllers
    monkeypatch.setattr(sys, "stdin", _ExplodingStdin())
    spec_path = _write_spec(tmp_path, VALID_SPEC)

    rc = cli.main(
        [
            "--spec",
            str(spec_path),
            "--mode",
            "create",
            "--env-file",
            str(_missing_env(tmp_path)),
        ]
    )

    assert rc == cli.EXIT_OK
    assert create.called is True


def test_load_env_file_sets_new_vars_without_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text(
        "# comment\nNEW_ONLY_VAR=fresh\nexport ALREADY_SET=fromfile\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("NEW_ONLY_VAR", raising=False)
    monkeypatch.setenv("ALREADY_SET", "fromshell")

    loaded = cli.load_env_file(env_path)

    assert os.environ["NEW_ONLY_VAR"] == "fresh"
    # Existing shell value is never overridden.
    assert os.environ["ALREADY_SET"] == "fromshell"
    assert loaded == 1


def test_load_env_file_missing_file_is_noop(tmp_path: Path) -> None:
    assert cli.load_env_file(tmp_path / "nope.env") == 0


# --- The interactive menu (feature 15, acceptance 1) --------------------------


def test_menu_lists_the_three_options_in_order(
    tmp_path: Path,
    keyboard: _Keyboard,
    capsys: pytest.CaptureFixture[str],
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    keyboard.script("1")

    cli.main(
        [
            "--spec",
            str(_write_spec(tmp_path, VALID_SPEC)),
            "--env-file",
            str(_missing_env(tmp_path)),
        ]
    )

    out = capsys.readouterr().out
    items = [
        "1) Generate the paper from a spec file (create)",
        "2) Chat to define a deliverable (chat)",
        "3) Review an existing document (review)",
    ]
    positions = [out.index(item) for item in items]
    assert positions == sorted(positions)
    assert out.index(items[-1]) < out.index(cli.MENU_PROMPT)


@pytest.mark.parametrize(
    ("answer", "mode"),
    [
        ("1", "create"),
        ("2", "chat"),
        ("3", "review"),
        ("create", "create"),
        ("chat", "chat"),
        ("review", "review"),
        ("  2  ", "chat"),
        ("CHAT", "chat"),
    ],
)
def test_menu_maps_answer_to_mode(
    tmp_path: Path,
    answer: str,
    mode: str,
    keyboard: _Keyboard,
    monkeypatch: pytest.MonkeyPatch,
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    """1/2/3 (or a mode name) dispatch to create/chat/review — and only to it."""
    create, review = stub_controllers
    chat = _install_intake(monkeypatch, None)
    doc_path = tmp_path / "submission.md"
    doc_path.write_text("# Draft", encoding="utf-8")
    argv = ["--env-file", str(_missing_env(tmp_path))]
    if mode != "chat":  # chat takes no spec; create and review need one
        argv += ["--spec", str(_write_spec(tmp_path, VALID_SPEC))]
    if mode == "review":
        argv += ["--input", str(doc_path)]
    keyboard.script(answer)

    rc = cli.main(argv)

    dispatched = {
        "create": create.called,
        "chat": chat.called,
        "review": review.called,
    }
    assert dispatched == {name: name == mode for name in dispatched}
    # The fake chat confirms nothing, so option 2 ends non-zero.
    assert rc == (cli.EXIT_FAILURE if mode == "chat" else cli.EXIT_OK)


@pytest.mark.parametrize("answer", ["4", "0", "", "generate", "1 2", "12"])
def test_menu_rejects_an_unknown_answer(
    tmp_path: Path,
    answer: str,
    keyboard: _Keyboard,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    create, review = stub_controllers
    chat = _install_intake(monkeypatch, _chat_spec())
    keyboard.script(answer)

    rc = cli.main(
        [
            "--spec",
            str(_write_spec(tmp_path, VALID_SPEC)),
            "--env-file",
            str(_missing_env(tmp_path)),
        ]
    )

    assert rc == cli.EXIT_USAGE
    assert (create.called, review.called, chat.called) == (False, False, False)
    assert "Unknown mode" in capsys.readouterr().out


def test_menu_end_of_input_is_a_usage_error_not_a_crash(
    tmp_path: Path,
    keyboard: _Keyboard,
    capsys: pytest.CaptureFixture[str],
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    create, review = stub_controllers
    keyboard.hang_up()

    rc = cli.main(
        [
            "--spec",
            str(_write_spec(tmp_path, VALID_SPEC)),
            "--env-file",
            str(_missing_env(tmp_path)),
        ]
    )

    assert rc == cli.EXIT_USAGE
    assert (create.called, review.called) == (False, False)
    assert "No mode selected" in capsys.readouterr().out


def test_menu_option_one_without_spec_is_rejected(
    tmp_path: Path,
    keyboard: _Keyboard,
    capsys: pytest.CaptureFixture[str],
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    create, review = stub_controllers
    keyboard.script("1")

    rc = cli.main(["--env-file", str(_missing_env(tmp_path))])

    assert rc == cli.EXIT_USAGE
    assert (create.called, review.called) == (False, False)
    assert "--spec <DocSpec.json> is required for --mode create" in (
        capsys.readouterr().out
    )


# --- chat mode: dispatch, the saved spec, exit codes (acceptance 2-5) --------


def test_main_chat_runs_intake_saves_spec_then_create_mode(
    tmp_path: Path,
    data_dir: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    """--mode chat: run_intake → spec JSON in specs_dir → create_mode(spec)."""
    create, review = stub_controllers
    confirmed = _chat_spec()
    chat = _install_intake(monkeypatch, confirmed)

    rc = cli.main(_chat_argv(tmp_path))

    assert rc == cli.EXIT_OK
    assert chat.called is True
    assert create.called is True
    assert review.called is False
    # create_mode(spec, client, config) got exactly the confirmed spec.
    assert create.args[0] == confirmed
    assert create.kwargs == {}
    # The spec file round-trips to the confirmed DocSpec.
    saved = data_dir / "specs" / CHAT_SPEC_FILE
    assert [path.name for path in (data_dir / "specs").iterdir()] == [CHAT_SPEC_FILE]
    text = saved.read_text(encoding="utf-8")
    assert DocSpec.model_validate_json(text) == confirmed
    assert json.loads(text)["structure"][0]["heading"] == "2.1 Antecedentes"
    assert "Marco teórico" in text  # readable UTF-8, not \u escapes
    # The saved path, the output path and the verdict are printed.
    out = capsys.readouterr().out
    assert f"spec saved: {saved}" in out
    assert f"--mode create --spec {saved}" in out
    assert "create complete: APPROVED" in out
    assert f"output: {Path('out/doc.docx')}" in out
    assert out.index("spec saved") < out.index("create complete")


def test_main_chat_reports_an_unapproved_verdict(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unapproved run still completes: exit 0, verdict printed as it is."""
    create = _Recorder(approved=False)
    monkeypatch.setattr(cli, "create_mode", create)
    monkeypatch.setattr(cli, "build_client", lambda config: object())
    _install_intake(monkeypatch, _chat_spec())

    rc = cli.main(_chat_argv(tmp_path))

    assert rc == cli.EXIT_OK
    assert "create complete: NOT APPROVED" in capsys.readouterr().out


def test_main_chat_without_confirmation_generates_nothing(
    tmp_path: Path,
    data_dir: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    """run_intake -> None: no create_mode, non-zero exit, nothing saved."""
    create, review = stub_controllers
    chat = _install_intake(monkeypatch, None)

    rc = cli.main(_chat_argv(tmp_path))

    assert rc == cli.EXIT_FAILURE
    assert rc != 0
    assert chat.called is True
    assert (create.called, review.called) == (False, False)
    assert not (data_dir / "specs").exists()
    out = capsys.readouterr().out
    assert "nothing was generated" in out
    assert "spec saved" not in out


def test_main_chat_rejects_spec_argument(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    """chat produces the spec: one passed on the command line is an error."""
    create, _ = stub_controllers
    chat = _install_intake(monkeypatch, _chat_spec())

    rc = cli.main([*_chat_argv(tmp_path), "--spec", str(tmp_path / "any.json")])

    assert rc == cli.EXIT_USAGE
    assert (chat.called, create.called) == (False, False)
    assert "--spec is not used with --mode chat" in capsys.readouterr().out


def test_main_chat_missing_secret_fails_before_the_chat_starts(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    create, _ = stub_controllers
    chat = _install_intake(monkeypatch, _chat_spec())
    monkeypatch.delenv("OPENROUTER_API_KEY")

    rc = cli.main(_chat_argv(tmp_path))

    assert rc == cli.EXIT_USAGE
    assert (chat.called, create.called) == (False, False)
    assert "OPENROUTER_API_KEY" in capsys.readouterr().out


def test_main_chat_builds_a_fresh_client_for_the_pipeline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat's client belongs to a closed event loop; create gets a new one."""
    built: list[object] = []

    def build(config: object) -> object:
        built.append(object())
        return built[-1]

    create = _Recorder()
    monkeypatch.setattr(cli, "build_client", build)
    monkeypatch.setattr(cli, "create_mode", create)
    chat = _install_intake(monkeypatch, _chat_spec())

    assert cli.main(_chat_argv(tmp_path)) == cli.EXIT_OK

    assert len(built) == 2
    assert chat.client is built[0]
    assert create.args[1] is built[1]


def test_main_chat_saves_spec_under_specs_dir_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    custom = tmp_path / "elsewhere" / "my-specs"
    monkeypatch.setenv("SPECS_DIR", str(custom))
    _install_intake(monkeypatch, _chat_spec())

    assert cli.main(_chat_argv(tmp_path)) == cli.EXIT_OK

    assert [path.name for path in custom.iterdir()] == [CHAT_SPEC_FILE]


def test_saved_chat_spec_can_be_rerun_with_mode_create(
    tmp_path: Path,
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    """The promise printed after a chat: --mode create --spec <saved file>."""
    create, _ = stub_controllers
    confirmed = _chat_spec()
    _install_intake(monkeypatch, confirmed)
    assert cli.main(_chat_argv(tmp_path)) == cli.EXIT_OK
    saved = data_dir / "specs" / CHAT_SPEC_FILE
    create.called = False

    rc = cli.main(
        [
            "--mode",
            "create",
            "--spec",
            str(saved),
            "--env-file",
            str(_missing_env(tmp_path)),
        ]
    )

    assert rc == cli.EXIT_OK
    assert create.called is True
    assert create.args[0] == confirmed


def test_main_chat_unwritable_specs_dir_generates_nothing_but_prints_the_spec(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    create, _ = stub_controllers
    blocker = tmp_path / "a-file"
    blocker.write_text("not a directory", encoding="utf-8")
    monkeypatch.setenv("SPECS_DIR", str(blocker / "specs"))
    confirmed = _chat_spec()
    _install_intake(monkeypatch, confirmed)

    rc = cli.main(_chat_argv(tmp_path))

    assert rc == cli.EXIT_FAILURE
    assert create.called is False
    out = capsys.readouterr().out
    assert "error: cannot save the spec" in out
    # The conversation is not lost: the spec itself is printed.
    printed = out[out.index("{") : out.rindex("}") + 1]
    assert DocSpec.model_validate_json(printed) == confirmed


def test_spec_file_name_uses_title_slug_and_chapter_number() -> None:
    chapter_two = _chat_spec()
    chapter_three = _chat_spec(chapter={"number": 3, "title": "Metodología"})
    paper = DocSpec.model_validate(
        {**VALID_SPEC, "docType": "paper", "chapter": None, "title": "A Paper!"}
    )

    assert cli.spec_file_name(chapter_two) == CHAT_SPEC_FILE
    # Chapters of one thesis share its title: their specs must not collide.
    assert cli.spec_file_name(chapter_three) != cli.spec_file_name(chapter_two)
    assert cli.spec_file_name(chapter_three).endswith("-chapter-3.json")
    assert cli.spec_file_name(paper) == "a-paper.json"


def test_save_spec_replaces_an_earlier_spec_of_the_same_chapter(
    tmp_path: Path,
) -> None:
    first = cli.save_spec(_chat_spec(targetWords=1000), tmp_path / "specs")
    second = cli.save_spec(_chat_spec(targetWords=2500), tmp_path / "specs")

    assert first == second == tmp_path / "specs" / CHAT_SPEC_FILE
    saved = DocSpec.model_validate_json(second.read_text(encoding="utf-8"))
    assert saved.targetWords == 2500


def test_chat_reads_no_stdin_once_create_mode_starts(
    tmp_path: Path, keyboard: _Keyboard, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Human interaction is pre-run only (§6.2): the reader is closed for good."""
    readers: list[cli.ConsoleReader] = []
    prompts: list[str] = []
    real_read_line = cli.ConsoleReader.read_line

    def counting(self: cli.ConsoleReader, prompt: str) -> str | None:
        readers.append(self)
        prompts.append(prompt)
        return real_read_line(self, prompt)

    seen_at_create: dict[str, object] = {}

    async def create(spec: DocSpec, client: object, config: object) -> _FakeResult:
        reader = readers[0]
        seen_at_create["reads"] = len(prompts)
        seen_at_create["closed"] = reader.is_closed
        # Input IS waiting on stdin — a closed reader must not hand it out.
        seen_at_create["late read"] = real_read_line(reader, "late> ")
        return _FakeResult(approved=True, output_path=Path("out/doc.docx"))

    monkeypatch.setattr(cli.ConsoleReader, "read_line", counting)
    monkeypatch.setattr(cli, "create_mode", create)
    monkeypatch.setattr(cli, "build_client", lambda config: object())
    chat = _install_intake(monkeypatch, _chat_spec(), asks=2)
    keyboard.script("first answer", "second answer", "LEFT OVER FOR NOBODY")

    assert cli.main(_chat_argv(tmp_path)) == cli.EXIT_OK

    assert chat.answers == ["first answer", "second answer"]
    assert seen_at_create == {"reads": 2, "closed": True, "late read": None}
    assert len(prompts) == 2, "stdin was read after create_mode started"
    assert len({id(reader) for reader in readers}) == 1


# --- chat mode: '/file' attachments (acceptance 2, 6a, 6c, 6e) ---------------


def _attach(
    tmp_path: Path,
    keyboard: _Keyboard,
    monkeypatch: pytest.MonkeyPatch,
    line: str,
    then: str = "siguiente mensaje",
) -> str:
    """One chat question answered with ``line`` then ``then``; the text sent."""
    monkeypatch.setattr(cli, "build_client", lambda config: object())
    chat = _install_intake(monkeypatch, None, asks=1)
    keyboard.script(line, then)
    assert cli.main(_chat_argv(tmp_path)) == cli.EXIT_FAILURE
    assert len(chat.answers) == 1
    return chat.answers[0]


@pytest.mark.parametrize(
    ("file_name", "command"),
    [
        ("pautas.md", "/file {path}"),
        ("pautas.txt", "/file {path}"),
        ("PAUTAS.MD", "/file {path}"),
        ("pautas de la facultad.md", "/file {path}"),
        ("pautas.md", '/file "{path}"'),
        ("pautas.md", "/file '{path}'"),
        ("pautas.md", "  /FILE   {path}  "),
        ("pautas.md", "/file\t{path}"),
    ],
)
def test_file_command_sends_the_file_text_labelled_with_its_name(
    tmp_path: Path,
    file_name: str,
    command: str,
    keyboard: _Keyboard,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = "# Pautas\n\n1. Introducción\n2. Metodología\n"
    path = tmp_path / "docs" / file_name
    path.parent.mkdir()
    path.write_text(content, encoding="utf-8")

    sent = _attach(tmp_path, keyboard, monkeypatch, command.format(path=path))

    # Exactly core.intake's labelled message: the name (not the path) + text.
    assert sent == format_attachment(file_name, content)
    assert sent.startswith(f"[Attached file: {file_name}]\n")
    assert str(path.parent) not in sent
    out = capsys.readouterr().out
    assert f"Attached: {file_name} ({len(content)} characters)" in out


def test_file_command_resolves_a_relative_path_and_the_home_shortcut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    (home / "docs").mkdir(parents=True)
    (home / "docs" / "guia.md").write_text("Reglas", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(home)
    config = load_config()

    relative = cli.load_attachment("docs/guia.md", config)
    from_home = cli.load_attachment("~/docs/guia.md", config)

    assert relative == cli.Attachment(name="guia.md", text="Reglas")
    assert from_home == relative


def test_file_command_drops_a_byte_order_mark(tmp_path: Path) -> None:
    path = tmp_path / "bom.txt"
    path.write_bytes(b"\xef\xbb\xbfReglas de la facultad")

    attachment = cli.load_attachment(str(path), load_config())

    assert attachment.text == "Reglas de la facultad"


def test_file_command_follows_a_link_to_another_text_file(tmp_path: Path) -> None:
    target = tmp_path / "real.txt"
    target.write_text("Reglas", encoding="utf-8")
    link = tmp_path / "atajo.md"
    link.symlink_to(target)

    attachment = cli.load_attachment(str(link), load_config())

    assert attachment == cli.Attachment(name="atajo.md", text="Reglas")


#: The cap the refusal cases run under (MAX_ATTACHMENT_BYTES).
SMALL_CAP = 64


def _plain(tmp_path: Path, name: str, data: bytes = b"Reglas") -> str:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return str(path)


def _link(tmp_path: Path, name: str, target: str, data: bytes = b"Reglas") -> str:
    """A link ``name`` -> a file ``target`` (both under tmp_path)."""
    _plain(tmp_path, target, data)
    link = tmp_path / name
    link.symlink_to(tmp_path / target)
    return str(link)


def _directory(tmp_path: Path, name: str) -> str:
    (tmp_path / name).mkdir()
    return str(tmp_path / name)


#: id -> (builder of the typed path, refusal code, text the user is shown).
REFUSALS: dict[str, tuple[Callable[[Path], str], str, str]] = {
    "pdf": (
        lambda tmp: _plain(tmp, "pautas.pdf"),
        "unsupported_type",
        "only .md and .txt files are accepted",
    ),
    "no-suffix": (
        lambda tmp: _plain(tmp, "pautas"),
        "unsupported_type",
        "only .md and .txt files are accepted",
    ),
    "docx": (
        lambda tmp: _plain(tmp, "pautas.md.docx"),
        "unsupported_type",
        "only .md and .txt files are accepted",
    ),
    "dot-env": (
        lambda tmp: _plain(tmp, ".env", b"OPENROUTER_API_KEY=x"),
        "secret",
        "its name contains '.env'",
    ),
    "dot-env-that-does-not-exist": (
        lambda tmp: str(tmp / ".env"),
        "secret",
        "its name contains '.env'",
    ),
    "env-with-a-text-suffix": (
        lambda tmp: _plain(tmp, "prod.env.md", b"KEY=x"),
        "secret",
        "its name contains '.env'",
    ),
    "env-upper-case": (
        lambda tmp: _plain(tmp, ".ENV.txt", b"KEY=x"),
        "secret",
        "its name contains '.env'",
    ),
    "link-to-dot-env": (
        lambda tmp: _link(tmp, "pautas.md", ".env", b"KEY=x"),
        "secret",
        "its name contains '.env'",
    ),
    "link-to-a-pdf": (
        lambda tmp: _link(tmp, "pautas.md", "paper.pdf"),
        "unsupported_type",
        "only .md and .txt files are accepted",
    ),
    "inside-output": (
        lambda tmp: _plain(tmp, "data/output/final.md"),
        "generated_output",
        "it is inside the generated output folder",
    ),
    "inside-drafts": (
        lambda tmp: _plain(tmp, "data/output/drafts/seccion.md"),
        "generated_output",
        "it is inside the generated output folder",
    ),
    "link-into-output": (
        lambda tmp: _link(tmp, "pautas.md", "data/output/final.md"),
        "generated_output",
        "it is inside the generated output folder",
    ),
    "dot-dot-into-output": (
        lambda tmp: str(
            Path(_directory(tmp, "docs")).joinpath(
                "..", Path(_plain(tmp, "data/output/final.md")).relative_to(tmp)
            )
        ),
        "generated_output",
        "it is inside the generated output folder",
    ),
    "missing": (
        lambda tmp: str(tmp / "no-existe.md"),
        "not_found",
        "it does not exist or is not a regular file",
    ),
    "a-directory": (
        lambda tmp: _directory(tmp, "carpeta.md"),
        "not_found",
        "it does not exist or is not a regular file",
    ),
    "one-byte-over-the-cap": (
        lambda tmp: _plain(tmp, "grande.md", b"x" * (SMALL_CAP + 1)),
        "too_large",
        f"it is larger than the limit of {SMALL_CAP} bytes",
    ),
    "not-utf8": (
        lambda tmp: _plain(tmp, "latin1.txt", "Metodología".encode("latin-1")),
        "not_utf8",
        "it is not valid UTF-8 text",
    ),
    "utf16": (
        lambda tmp: _plain(tmp, "utf16.txt", "Reglas".encode("utf-16")),
        "not_utf8",
        "it is not valid UTF-8 text",
    ),
    "nul-bytes": (
        lambda tmp: _plain(tmp, "binario.md", b"Re\x00glas"),
        "not_utf8",
        "it is not valid UTF-8 text",
    ),
    "empty": (lambda tmp: _plain(tmp, "vacio.md", b""), "empty", "it is empty"),
    "blank": (lambda tmp: _plain(tmp, "blanco.md", b" \n\t\n"), "empty", "it is empty"),
}


@pytest.mark.parametrize("case", sorted(REFUSALS))
def test_file_command_refusal_prints_why_and_the_chat_continues(
    tmp_path: Path,
    case: str,
    keyboard: _Keyboard,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A refused file sends NOTHING: the user is told why and asked again."""
    build_path, reason, shown = REFUSALS[case]
    monkeypatch.setenv("MAX_ATTACHMENT_BYTES", str(SMALL_CAP))
    typed = build_path(tmp_path)

    with pytest.raises(cli.AttachmentRefused) as refusal:
        cli.load_attachment(typed, load_config())
    assert refusal.value.reason == reason

    sent = _attach(tmp_path, keyboard, monkeypatch, f"/file {typed}")

    # The refused line never reached the chat; the next line did.
    assert sent == "siguiente mensaje"
    out = capsys.readouterr().out
    assert shown in out
    assert "was not attached" in out
    assert "Attached:" not in out


def test_file_command_without_a_path_prints_usage_and_continues(
    tmp_path: Path,
    keyboard: _Keyboard,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _attach(tmp_path, keyboard, monkeypatch, "/file")

    assert sent == "siguiente mensaje"
    assert "Usage: /file <path>" in capsys.readouterr().out


def test_file_command_accepts_a_file_of_exactly_the_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAX_ATTACHMENT_BYTES", str(SMALL_CAP))
    path = tmp_path / "justo.md"
    path.write_bytes(b"x" * SMALL_CAP)

    attachment = cli.load_attachment(str(path), load_config())

    assert attachment.text == "x" * SMALL_CAP


def test_file_command_refuses_a_huge_file_without_loading_it(tmp_path: Path) -> None:
    """The cap bounds memory too: one byte past it is all that is ever read."""
    huge_bytes = 64 * 1024 * 1024
    path = tmp_path / "enorme.md"
    with path.open("wb") as handle:
        handle.truncate(huge_bytes)  # sparse: the size without the data
    config = load_config()

    tracemalloc.start()
    try:
        with pytest.raises(cli.AttachmentRefused) as refusal:
            cli.load_attachment(str(path), config)
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert refusal.value.reason == "too_large"
    assert path.stat().st_size == huge_bytes
    assert peak_bytes < 4 * config.max_attachment_bytes < huge_bytes


def test_file_command_refuses_a_draft_when_drafts_dir_is_elsewhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    drafts = tmp_path / "writer-drafts"
    monkeypatch.setenv("DRAFTS_DIR", str(drafts))
    typed = _plain(drafts, "seccion.md")

    with pytest.raises(cli.AttachmentRefused) as refusal:
        cli.load_attachment(typed, load_config())

    assert refusal.value.reason == "generated_output"


@pytest.mark.parametrize(
    "line", ["/filex notes.md", "/files notes.md", "file notes.md", "ver /file a.md"]
)
def test_only_the_file_command_itself_is_intercepted(
    tmp_path: Path,
    line: str,
    keyboard: _Keyboard,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Anything that is not '/file ...' is an ordinary message, sent verbatim."""
    assert _attach(tmp_path, keyboard, monkeypatch, line) == line


def test_file_command_matches_what_the_intake_prompt_tells_the_user() -> None:
    """Carry-forward (e): prompts/intake.md and the CLI name the same command."""
    prompt = load_prompt("intake")

    assert f"`{cli.FILE_COMMAND} <path>`" in prompt
    assert cli.ATTACHMENT_SUFFIXES == (".md", ".txt")
    for suffix in cli.ATTACHMENT_SUFFIXES:
        assert f"`{suffix}`" in prompt
    # ... and the user is told about it before the chat starts.
    assert f"{cli.FILE_COMMAND} <path>" in cli.CHAT_BANNER


def test_chat_banner_is_shown_before_the_conversation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    _install_intake(monkeypatch, None)

    cli.main(_chat_argv(tmp_path))

    out = capsys.readouterr().out
    assert out.index(cli.CHAT_BANNER) < out.index("fake opening")


# --- chat mode with the REAL run_intake (acceptance 6a, 6b, 6d) --------------


def test_real_chat_confirmed_with_yes_saves_the_spec_and_runs_create(
    tmp_path: Path,
    data_dir: Path,
    keyboard: _Keyboard,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend, create = _install_backend(
        monkeypatch, [_question("¿Cuál es el título?"), _proposal()]
    )
    keyboard.script("Quiero definir el capítulo 2", "El título es ...", "yes")

    rc = cli.main(_chat_argv(tmp_path))

    assert rc == cli.EXIT_OK
    assert len(backend.prompts) == 2
    assert create.called is True
    assert create.args[0] == _chat_spec()
    saved = data_dir / "specs" / CHAT_SPEC_FILE
    assert DocSpec.model_validate_json(saved.read_text(encoding="utf-8")) == (
        _chat_spec()
    )
    out = capsys.readouterr().out
    # The conversation went through stdout, in order.
    assert out.index(OPENING_TEXT) < out.index("¿Cuál es el título?")
    assert out.index("¿Cuál es el título?") < out.index(CONFIRM_PROMPT)
    assert out.index(CONFIRM_PROMPT) < out.index("create complete: APPROVED")


def test_attaching_a_file_that_says_yes_at_the_confirmation_confirms_nothing(
    tmp_path: Path,
    data_dir: Path,
    keyboard: _Keyboard,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Carry-forward (a): an attachment is a labelled message, never a command."""
    yes_file = tmp_path / "yes.md"
    yes_file.write_text("yes", encoding="utf-8")
    backend, create = _install_backend(
        monkeypatch, [_proposal(), _question("¿Qué deseas cambiar?")]
    )
    # 1st line: the request -> the agent proposes -> the confirmation prompt.
    # 2nd line: answered with the file whose whole content is "yes".
    keyboard.script("Define el capítulo 2", f"/file {yes_file}", "/quit")

    rc = cli.main(_chat_argv(tmp_path))

    assert rc == cli.EXIT_FAILURE
    assert create.called is False
    assert not (data_dir / "specs").exists()
    # The file went to the agent as a correction — a second Intake call ...
    assert len(backend.prompts) == 2
    assert format_attachment("yes.md", "yes") in backend.prompts[1]
    out = capsys.readouterr().out
    # ... and it was typed at the confirmation prompt.
    assert out.index(CONFIRM_PROMPT) < out.index("Attached: yes.md")
    assert "nothing was generated" in out
    assert "spec saved" not in out


def test_typing_yes_at_the_same_confirmation_does_confirm(
    tmp_path: Path, keyboard: _Keyboard, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control for the test above: only the attachment made the difference."""
    backend, create = _install_backend(monkeypatch, [_proposal()])
    keyboard.script("Define el capítulo 2", "yes")

    assert cli.main(_chat_argv(tmp_path)) == cli.EXIT_OK
    assert create.called is True
    assert len(backend.prompts) == 1


def test_end_of_input_at_the_chat_prompt_aborts_like_quit(
    tmp_path: Path,
    data_dir: Path,
    keyboard: _Keyboard,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Carry-forward (b): stdin closed -> no EOFError, no create, non-zero."""
    backend, create = _install_backend(monkeypatch, [])
    keyboard.hang_up()

    rc = cli.main(_chat_argv(tmp_path))

    assert rc == cli.EXIT_FAILURE
    assert backend.prompts == []
    assert create.called is False
    assert not (data_dir / "specs").exists()
    out = capsys.readouterr().out
    assert "nothing was generated" in out
    # Aborted at once, like '/quit' — not asked again until the turn cap.
    assert out.count(f"\n{USER_PROMPT}") == 1
    assert intake.EMPTY_INPUT_NOTICE not in out


def test_end_of_input_at_the_confirmation_prompt_confirms_nothing(
    tmp_path: Path,
    data_dir: Path,
    keyboard: _Keyboard,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend, create = _install_backend(monkeypatch, [_proposal()])
    keyboard.script("Define el capítulo 2")  # ... and the input ends there

    rc = cli.main(_chat_argv(tmp_path))

    assert rc == cli.EXIT_FAILURE
    assert len(backend.prompts) == 1
    assert create.called is False
    assert not (data_dir / "specs").exists()
    assert CONFIRM_PROMPT in capsys.readouterr().out


def test_end_of_input_aborts_on_a_stream_that_cannot_be_polled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The blocking fallback (no file descriptor) ends the chat the same way."""
    backend, create = _install_backend(monkeypatch, [_question("¿Título?")])
    monkeypatch.setattr(sys, "stdin", io.StringIO("Define el capítulo 2\n"))

    rc = cli.main(_chat_argv(tmp_path))

    assert rc == cli.EXIT_FAILURE
    assert len(backend.prompts) == 1
    assert create.called is False


def test_undecodable_input_is_not_passed_to_the_chat(
    tmp_path: Path,
    keyboard: _Keyboard,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cli, "build_client", lambda config: object())
    chat = _install_intake(monkeypatch, None, asks=1)
    keyboard.type(b"mal \xff\xfe texto\n" + "texto válido\n".encode())
    keyboard.hang_up()

    cli.main(_chat_argv(tmp_path))

    assert chat.answers == ["texto válido"]
    assert "it is not valid text" in capsys.readouterr().out


def _refuse_select(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``select`` refuse every descriptor, as it does with stdin on Windows.

    The reader then takes its blocking fallback (simulated; not run on Windows).
    """

    def refuse(*args: object) -> None:
        raise OSError(10038, "An operation was attempted on something not a socket")

    monkeypatch.setattr(cli.select, "select", refuse)


def _count_reads(monkeypatch: pytest.MonkeyPatch, limit: int) -> list[str]:
    """Record every ``read_line`` call; close the reader after ``limit`` of them.

    A chat that needs a handful of reads never reaches the limit. One that asks
    again without ever making progress does — and then ends at once, as a red
    test, instead of printing notices until the watchdog fires.
    """
    prompts: list[str] = []
    real_read_line = cli.ConsoleReader.read_line

    def counted(self: cli.ConsoleReader, prompt: str) -> str | None:
        prompts.append(prompt)
        if len(prompts) > limit:
            self.close()
        return real_read_line(self, prompt)

    monkeypatch.setattr(cli.ConsoleReader, "read_line", counted)
    return prompts


@pytest.mark.parametrize(
    "typed",
    [
        # A valid line, then the input ends inside a two-byte character.
        "Define el capítulo 2\n".encode() + b"mal \xc3",
        # An undecodable line first, then a valid line and '/quit'.
        b"mal \xff\n" + "Define el capítulo 2\n/quit\n".encode(),
    ],
    ids=["truncated-tail-then-end-of-input", "bad-line-then-valid-lines"],
)
def test_undecodable_input_in_the_blocking_fallback_ends_the_chat_without_create(
    tmp_path: Path,
    typed: bytes,
    data_dir: Path,
    keyboard: _Keyboard,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Where stdin cannot be polled and decodes strictly, the chat still ends.

    Review cycle 1, RC2: the text layer of such a stream raises again on every
    read once the input ends inside a character, and drops the valid lines read
    along with a bad one. Each undecodable line must cost exactly one notice.
    """
    _refuse_select(monkeypatch)
    reads = _count_reads(monkeypatch, limit=50)
    backend, create = _install_backend(monkeypatch, [_question("¿Título?")])
    assert sys.stdin.errors == "strict"
    keyboard.type(typed)
    keyboard.hang_up()

    rc = cli.main(_chat_argv(tmp_path))

    assert rc == cli.EXIT_FAILURE
    assert create.called is False
    assert not (data_dir / "specs").exists()
    # Three reads in either script: every one of them made progress.
    assert len(reads) == 3
    # The valid line reached the chat; the undecodable one never did.
    assert len(backend.prompts) == 1
    assert "Define el capítulo 2" in backend.prompts[0]
    assert "mal" not in backend.prompts[0]
    out = capsys.readouterr().out
    assert out.count("it is not valid text") == 1
    assert "nothing was generated" in out


def _api_status_error(status: int) -> openai.APIStatusError:
    request = httpx.Request("POST", "http://backend.invalid/v1/chat/completions")
    response = httpx.Response(status, request=request)
    cls = {401: openai.AuthenticationError, 429: openai.RateLimitError}[status]
    return cls(f"Error code: {status}", response=response, body=None)


def _backend_failures() -> dict[str, Exception]:
    request = httpx.Request("POST", "http://backend.invalid/v1/chat/completions")
    return {
        "connection": openai.APIConnectionError(request=request),
        "timeout": openai.APITimeoutError(request=request),
        "http-401": _api_status_error(401),
        "http-429": _api_status_error(429),
        "provider-error-payload": ModelBehaviorError(
            "ChatCompletion response has no choices"
        ),
        "refusal": ModelRefusalError("the model refused"),
        "turn-cap": MaxTurnsExceeded("Max turns (1) exceeded"),
        # HTTP 200 with an empty or invalid JSON body (review cycle 1, RC1).
        "empty-or-invalid-json-body": json.JSONDecodeError("Expecting value", "", 0),
    }


@pytest.mark.parametrize("failure", sorted(_backend_failures()))
def test_backend_failure_during_the_chat_exits_nonzero_without_create(
    tmp_path: Path,
    failure: str,
    data_dir: Path,
    keyboard: _Keyboard,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Carry-forward (d): a failing backend ends the chat with a clear message."""
    error = _backend_failures()[failure]
    # The first turn works; the backend fails on the second (mid-chat).
    backend, create = _install_backend(monkeypatch, [_question("¿Título?"), error])
    keyboard.script("Define el capítulo 2", "El título es ...", "yes")

    rc = cli.main(_chat_argv(tmp_path))

    assert rc == cli.EXIT_FAILURE
    assert len(backend.prompts) == 2
    assert create.called is False
    assert not (data_dir / "specs").exists()
    out = capsys.readouterr().out
    assert "the model service failed during the chat" in out
    assert type(error).__name__ in out
    assert "Nothing was generated" in out
    assert "Traceback" not in out


@pytest.mark.parametrize(
    "defect", [AttributeError("no attribute"), RuntimeError("bug"), KeyError("k")]
)
def test_an_unexpected_error_during_the_chat_is_not_swallowed(
    tmp_path: Path,
    defect: Exception,
    keyboard: _Keyboard,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the backend's own error types are caught — never ``Exception``."""
    _, create = _install_backend(monkeypatch, [defect])
    keyboard.script("Define el capítulo 2")

    with pytest.raises(type(defect)):
        cli.main(_chat_argv(tmp_path))

    assert create.called is False
    assert Exception not in cli.BACKEND_ERRORS
    assert BaseException not in cli.BACKEND_ERRORS


def test_a_plain_value_error_during_the_chat_is_not_swallowed(
    tmp_path: Path, keyboard: _Keyboard, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``json.JSONDecodeError`` is caught as itself — not through ``ValueError``."""
    _, create = _install_backend(monkeypatch, [ValueError("a defect, not a backend")])
    keyboard.script("Define el capítulo 2")

    with pytest.raises(ValueError, match="a defect, not a backend"):
        cli.main(_chat_argv(tmp_path))

    assert create.called is False
    assert json.JSONDecodeError in cli.BACKEND_ERRORS
    assert ValueError not in cli.BACKEND_ERRORS


def test_quit_answer_is_an_abort_command_of_the_chat() -> None:
    assert cli.QUIT_ANSWER in intake.QUIT_COMMANDS


def test_exit_codes_are_the_documented_numbers() -> None:
    """The tests above compare against these names; this pins their values."""
    assert cli.EXIT_OK == 0
    assert cli.EXIT_FAILURE == 1
    assert cli.EXIT_USAGE == 2
    assert cli.EXIT_INTERRUPTED == 130  # 128 + SIGINT
    assert cli.VALID_MODES == ("create", "chat", "review")


# --- Ctrl-C at the chat prompt (acceptance 7) ---------------------------------


def test_keyboard_interrupt_during_the_chat_exits_130_without_create(
    tmp_path: Path,
    data_dir: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    stub_controllers: tuple[_Recorder, _Recorder],
) -> None:
    create, _ = stub_controllers

    async def interrupted(client, config, *, ask_user, show, agents=None):  # noqa: ANN001, ANN202
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "run_intake", interrupted)

    try:
        rc = cli.main(_chat_argv(tmp_path))
    except KeyboardInterrupt:
        # Fail THIS test; an escaping KeyboardInterrupt would abort the session.
        pytest.fail("KeyboardInterrupt escaped cli.main: Ctrl-C ends in a traceback")

    assert rc == cli.EXIT_INTERRUPTED == 130
    assert create.called is False
    assert not (data_dir / "specs").exists()
    assert "Chat cancelled (Ctrl-C): nothing was generated" in capsys.readouterr().out


def _read_until(fd: int, marker: bytes, timeout: float) -> bytes:
    """Read ``fd`` until ``marker`` shows up; fail the test if it never does."""
    data = b""
    deadline = time.monotonic() + timeout
    while marker not in data:
        remaining = deadline - time.monotonic()
        assert remaining > 0, f"{marker!r} never appeared; got {data[-400:]!r}"
        ready, _, _ = select.select([fd], [], [], remaining)
        if ready:
            chunk = os.read(fd, 65536)
            assert chunk, f"the process ended early; got {data[-400:]!r}"
            data += chunk
    return data


def _read_rest(fd: int) -> bytes:
    """Whatever a finished process still left on ``fd``."""
    data = b""
    while select.select([fd], [], [], 0.5)[0]:
        try:
            chunk = os.read(fd, 65536)
        except OSError:  # EIO: the terminal's other end is gone
            break
        if not chunk:
            break
        data += chunk
    return data


def _spawn_chat(tmp_path: Path, **streams: int) -> subprocess.Popen[bytes]:
    """The real CLI in chat mode, as its own process (no model call is made).

    It only ever reaches the first prompt. The key is a dummy and the base URL a
    closed loopback port, so nothing could leave the machine even if it did
    more. ``PYTHONPATH`` pins the code under test to this checkout.
    """
    env = {
        **os.environ,
        "OPENROUTER_BASE_URL": "http://127.0.0.1:9/v1",
        "DATA_DIR": str(tmp_path / "data"),
        "PYTHONPATH": os.pathsep.join([str(ROOT_DIR / "src"), str(ROOT_DIR)]),
        "PYTHONUNBUFFERED": "1",
    }
    return subprocess.Popen(
        [sys.executable, "-m", "thesis_agents", *_chat_argv(tmp_path)],
        cwd=ROOT_DIR,
        env=env,
        start_new_session=True,
        **streams,
    )


def _interrupt_at_prompt(
    process: subprocess.Popen[bytes], output_fd: int, prompt: bytes
) -> tuple[int, float]:
    """SIGINT a chat blocked at its prompt; return (exit code, seconds taken)."""
    try:
        _read_until(output_fd, prompt, STARTUP_TIMEOUT_S)
        time.sleep(0.3)  # let it settle into the wait for input
        assert process.poll() is None
        started = time.monotonic()
        process.send_signal(signal.SIGINT)
        try:
            returncode = process.wait(timeout=INTERRUPT_BUDGET_S)
        except subprocess.TimeoutExpired:
            pytest.fail(
                f"still running {INTERRUPT_BUDGET_S}s after Ctrl-C with no Enter: "
                "the chat prompt is not interruptible"
            )
        return returncode, time.monotonic() - started
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


@posix_only
def test_ctrl_c_at_the_chat_prompt_ends_the_process_on_a_pipe(
    tmp_path: Path,
) -> None:
    """Acceptance 7: no further Enter is needed (stdin stays open throughout)."""
    process = _spawn_chat(
        tmp_path,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    assert process.stdin is not None and process.stdout is not None
    try:
        returncode, elapsed = _interrupt_at_prompt(
            process, process.stdout.fileno(), f"\n{USER_PROMPT}".encode()
        )
        rest = _read_rest(process.stdout.fileno()).decode()
    finally:
        process.stdin.close()
        process.stdout.close()

    assert returncode == cli.EXIT_INTERRUPTED
    assert elapsed < INTERRUPT_BUDGET_S
    assert "Chat cancelled (Ctrl-C): nothing was generated" in rest
    assert "Traceback" not in rest
    assert not (tmp_path / "data" / "specs").exists()


@posix_only
def test_ctrl_c_at_the_chat_prompt_ends_the_process_on_a_terminal(
    tmp_path: Path,
) -> None:
    """The same on a pseudo-terminal — what an interactive user has."""
    import pty

    master, slave = pty.openpty()
    try:
        process = _spawn_chat(tmp_path, stdin=slave, stdout=slave, stderr=slave)
        os.close(slave)
        slave = -1
        returncode, elapsed = _interrupt_at_prompt(
            process, master, f"\r\n{USER_PROMPT}".encode()
        )
        rest = _read_rest(master).decode()
    finally:
        if slave >= 0:
            os.close(slave)
        os.close(master)

    assert returncode == cli.EXIT_INTERRUPTED
    assert elapsed < INTERRUPT_BUDGET_S
    assert "Chat cancelled (Ctrl-C): nothing was generated" in rest
    assert "Traceback" not in rest


# --- ConsoleReader ------------------------------------------------------------


def _reader_on_pipe() -> tuple[cli.ConsoleReader, io.TextIOWrapper, int]:
    read_fd, write_fd = os.pipe()
    stream = os.fdopen(read_fd, "r", encoding="utf-8", newline="")
    return cli.ConsoleReader(stream), stream, write_fd


def _read_in_thread(
    reader: cli.ConsoleReader, prompt: str = ""
) -> tuple[threading.Thread, list[str | None]]:
    result: list[str | None] = []
    thread = threading.Thread(
        target=lambda: result.append(reader.read_line(prompt)), daemon=True
    )
    thread.start()
    return thread, result


def test_console_reader_shows_the_prompt_and_strips_the_line_ending(
    capsys: pytest.CaptureFixture[str],
) -> None:
    reader, stream, write_fd = _reader_on_pipe()
    try:
        os.write(write_fd, "primera línea\r\nsegunda\n".encode())

        assert reader.is_pollable is True
        assert reader.read_line("uno> ") == "primera línea"
        assert reader.read_line("dos> ") == "segunda"
    finally:
        os.close(write_fd)
        stream.close()

    assert capsys.readouterr().out == "uno> dos> "


@posix_only
def test_console_reader_on_a_terminal_reads_edited_lines_and_ctrl_d() -> None:
    """On a (pseudo-)terminal: the line as edited, queued lines, Ctrl-D = end."""
    import pty

    master, slave = pty.openpty()
    stream = os.fdopen(slave, "r", encoding="utf-8", newline="")
    reader = cli.ConsoleReader(stream)
    try:
        os.write(master, b"holx\x7fa\n")  # a typo, Backspace, the fix, Enter
        os.write(master, "segunda línea\n".encode())

        assert reader.is_pollable is True
        assert reader.read_line("") == "hola"
        assert reader.read_line("") == "segunda línea"
        os.write(master, b"\x04")  # Ctrl-D on an empty line
        assert reader.read_line("") is None
        assert reader.read_line("") is None
    finally:
        stream.close()
        os.close(master)


def test_console_reader_returns_every_line_of_a_burst_on_an_open_pipe() -> None:
    """Lines written at once, writer still connected: none may get stuck.

    A reader that polled the descriptor but read through the stream's buffer
    would return the first line and then wait forever for the other two.
    """
    reader, stream, write_fd = _reader_on_pipe()
    try:
        os.write(write_fd, b"uno\ndos\ntres\n")  # ... and the pipe stays open
        lines: list[str | None] = []
        for _ in range(3):
            thread, result = _read_in_thread(reader)
            thread.join(timeout=5)
            assert not thread.is_alive(), f"stuck after {lines}"
            lines.extend(result)
    finally:
        reader.close()
        os.close(write_fd)
        stream.close()

    assert lines == ["uno", "dos", "tres"]


def test_console_reader_end_of_input_is_none_and_stays_none() -> None:
    reader, stream, write_fd = _reader_on_pipe()
    try:
        os.write(write_fd, b"completa\nsin salto final")
        os.close(write_fd)

        assert reader.read_line("") == "completa"
        assert reader.read_line("") == "sin salto final"
        assert reader.read_line("") is None
        assert reader.read_line("") is None
    finally:
        stream.close()


def test_console_reader_close_releases_a_waiting_read() -> None:
    """What makes Ctrl-C work: a read waiting in another thread gives up."""
    reader, stream, write_fd = _reader_on_pipe()
    try:
        thread, result = _read_in_thread(reader)
        time.sleep(0.4)
        assert thread.is_alive(), "the read should be waiting for input"
        started = time.monotonic()
        reader.close()
        thread.join(timeout=5)
        elapsed = time.monotonic() - started
    finally:
        os.close(write_fd)
        stream.close()

    assert not thread.is_alive()
    assert result == [None]
    assert elapsed < 10 * cli.POLL_INTERVAL_S
    assert reader.is_closed is True


def test_console_reader_closed_reads_nothing_and_shows_no_prompt(
    capsys: pytest.CaptureFixture[str],
) -> None:
    reader, stream, write_fd = _reader_on_pipe()
    try:
        os.write(write_fd, b"esperando\n")
        reader.close()

        assert reader.read_line("nunca> ") is None
    finally:
        os.close(write_fd)
        stream.close()

    assert capsys.readouterr().out == ""


def test_console_reader_rejects_an_undecodable_line_then_reads_the_next() -> None:
    reader, stream, write_fd = _reader_on_pipe()
    try:
        os.write(write_fd, b"mal \xff\xfe\n" + "buena ñ\n".encode())
        os.close(write_fd)

        with pytest.raises(UnicodeError):
            reader.read_line("")
        assert reader.read_line("") == "buena ñ"
    finally:
        stream.close()


def test_console_reader_falls_back_to_readline_without_a_descriptor() -> None:
    reader = cli.ConsoleReader(io.StringIO("uno\r\ndos"))

    assert reader.is_pollable is False
    assert reader.read_line("") == "uno"
    assert reader.read_line("") == "dos"
    assert reader.read_line("") is None
    assert reader.read_line("") is None


def test_console_reader_falls_back_where_select_refuses_the_descriptor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What select() does with stdin on Windows (simulated; not run there)."""

    def refuse(*args: object) -> None:
        raise OSError(10038, "An operation was attempted on something not a socket")

    monkeypatch.setattr(cli.select, "select", refuse)
    reader, stream, write_fd = _reader_on_pipe()
    try:
        os.write(write_fd, b"uno\ndos\n")
        os.close(write_fd)

        assert reader.is_pollable is False
        assert [reader.read_line(""), reader.read_line("")] == ["uno", "dos"]
        assert reader.read_line("") is None
    finally:
        stream.close()


@pytest.mark.parametrize("path", ["polling", "blocking fallback"])
def test_console_reader_bad_line_raises_once_then_the_next_lines_are_intact(
    path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An undecodable line costs exactly that line — on both paths (RC2 i)."""
    if path == "blocking fallback":
        _refuse_select(monkeypatch)
    reader, stream, write_fd = _reader_on_pipe()
    try:
        os.write(write_fd, b"mal \xff\n" + "buena ñ\r\n".encode() + b"otra\n")
        os.close(write_fd)

        assert reader.is_pollable is (path == "polling")
        assert stream.errors == "strict"
        with pytest.raises(UnicodeError):
            reader.read_line("")
        assert [reader.read_line(""), reader.read_line("")] == ["buena ñ", "otra"]
        assert reader.read_line("") is None
    finally:
        stream.close()


@pytest.mark.parametrize("path", ["polling", "blocking fallback"])
def test_console_reader_truncated_tail_raises_once_then_the_input_has_ended(
    path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Input ending inside a character: one error, then ``None`` (RC2 ii)."""
    if path == "blocking fallback":
        _refuse_select(monkeypatch)
    reader, stream, write_fd = _reader_on_pipe()
    try:
        os.write(write_fd, b"buena\nmal \xc3")  # half of a two-byte character
        os.close(write_fd)

        assert reader.is_pollable is (path == "polling")
        assert stream.errors == "strict"
        assert reader.read_line("") == "buena"
        with pytest.raises(UnicodeError):
            reader.read_line("")
        assert reader.read_line("") is None
        assert reader.read_line("") is None
    finally:
        stream.close()


class _TextOnlyStream:
    """A text stream with neither a descriptor nor a binary ``buffer``."""

    def __init__(self, stream: io.TextIOWrapper) -> None:
        self._stream = stream
        self.encoding = stream.encoding

    def fileno(self) -> int:
        raise io.UnsupportedOperation("no descriptor")

    def readline(self) -> str:
        return self._stream.readline()


def test_console_reader_text_layer_that_keeps_failing_raises_once_then_ends() -> None:
    """A stream whose own decoding fails for good must not loop the caller."""
    stuck = io.TextIOWrapper(io.BytesIO(b"buena\nmal \xc3"), encoding="utf-8")
    reader = cli.ConsoleReader(_TextOnlyStream(stuck))

    assert reader.is_pollable is False
    assert reader.read_line("") == "buena"
    with pytest.raises(UnicodeError):
        reader.read_line("")
    assert reader.read_line("") is None
    assert reader.read_line("") is None
    # The stream itself never recovers — it raises on every further read — so
    # only the reader stopping makes "ask again after an error" terminate.
    for _ in range(3):
        with pytest.raises(UnicodeError):
            stuck.readline()


def test_console_reader_fallback_rejects_lone_surrogates() -> None:
    """A surrogateescape stream must not smuggle undecodable bytes through."""
    reader = cli.ConsoleReader(io.StringIO("mal \udcff\nbuena\n"))

    with pytest.raises(UnicodeError):
        reader.read_line("")
    assert reader.read_line("") == "buena"


def test_console_reader_without_a_stream_is_at_end_of_input() -> None:
    reader = cli.ConsoleReader(None)

    assert reader.is_pollable is False
    assert reader.read_line("") is None
