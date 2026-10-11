"""CLI driver — the pipeline's composition root (architecture.md §4).

This is the **thin** entrypoint. It parses ``--mode`` / ``--spec`` / ``--input``,
loads ``.env`` into the environment, and dispatches to one of three modes
(architecture.md §2):

- ``create`` — generate the **whole paper** from a ``DocSpec`` file
  (:func:`create_mode`);
- ``chat`` — interview the user (:func:`run_intake`), save the ``DocSpec`` they
  confirm to ``config.specs_dir``, then run the same :func:`create_mode` with it;
- ``review`` — grade an existing document (:func:`review_mode`).

It holds **no routing logic beyond mode selection**: the deterministic
controller in ``core`` owns every transition of a run, and ``core/intake.py``
owns the chat loop. ``--spec`` is required for ``create`` and ``review`` and is
validated at the boundary, before any model call; ``chat`` produces its own.

Human interaction is pre-run only (architecture.md §6.2)
--------------------------------------------------------
A human is asked something in exactly two places, both before any pipeline
stage starts: the mode menu (when ``--mode`` is omitted) and, in ``chat`` mode,
the intake conversation. Both read stdin through one :class:`ConsoleReader`,
which is closed for good when the chat ends — so once :func:`create_mode`
starts, nothing can read stdin.

The chat prompt (the contract of ``core/intake.py``)
----------------------------------------------------
:func:`run_intake` calls the injected ``ask_user`` in a worker thread. The one
built here (:func:`_build_ask_user`):

- returns ``/quit`` when the input ends, so a closed stdin aborts the chat;
- handles ``/file <path>`` itself: the file is vetted by
  :func:`load_attachment` and reaches the chat as
  :func:`~thesis_agents.core.intake.format_attachment` — a labelled message
  that can never be mistaken for a command, whatever the file contains. A
  refused file prints why and the user is asked again;
- never passes undecodable input through.

**Ctrl-C.** A blocked read cannot be cancelled from the event loop, and
``asyncio.run`` waits for the worker thread before it re-raises
``KeyboardInterrupt`` — with a plain blocking read, Ctrl-C would do nothing
until Enter is pressed. :class:`ConsoleReader` therefore never blocks in a read:
it waits for input with ``select`` in short slices and gives up as soon as it is
closed, which the chat coroutine does on its way out. Where stdin cannot be
polled (``select`` accepts only sockets on Windows; a stream without a file
descriptor), it falls back to a blocking read and Ctrl-C needs a following
Enter there.

Layering: as the composition root this module may import ``config``, ``schemas``,
``core`` and ``adapters`` to wire the concrete client into the controller.
Nothing lower imports it.

Environment/secrets (architecture.md §9): ``.env`` is loaded **here** (a tiny
stdlib parser, no new dependency) so ``config.py`` remains the only module that
*reads* ``os.environ`` for application logic. Loading writes ``os.environ`` but
never overrides a value already present, and the secret value is never read or
logged. ``OPENROUTER_API_KEY`` is still resolved (and fail-loud validated) inside
``config.load_config()``, not here.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import select
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from agents.exceptions import MaxTurnsExceeded, ModelBehaviorError, ModelRefusalError
from openai import OpenAIError
from pydantic import ValidationError

from config import ROOT_DIR, AppConfig, ConfigError, load_config
from thesis_agents.adapters.formats import slugify
from thesis_agents.adapters.openrouter import (
    OpenRouterClient,
    build_openrouter_client,
)
from thesis_agents.core.controller import (
    CreateResult,
    ReviewResult,
    create_mode,
    review_mode,
)
from thesis_agents.core.intake import format_attachment, run_intake
from thesis_agents.schemas.models import DocSpec

logger = logging.getLogger(__name__)

#: Process exit codes.
EXIT_OK = 0
#: Chat mode ended without a document: the chat was aborted or never confirmed,
#: the model backend failed during it, or the confirmed spec could not be saved.
EXIT_FAILURE = 1
#: Boundary failure: bad arguments, an invalid spec, missing configuration.
EXIT_USAGE = 2
#: Ctrl-C during the chat (the shell convention: 128 + SIGINT).
EXIT_INTERRUPTED = 130

#: Valid ``--mode`` values.
MODE_CREATE = "create"
MODE_CHAT = "chat"
MODE_REVIEW = "review"
VALID_MODES = (MODE_CREATE, MODE_CHAT, MODE_REVIEW)

#: The interactive menu shown when ``--mode`` is omitted: (answer, mode, label).
MENU_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("1", MODE_CREATE, "Generate the paper from a spec file (create)"),
    ("2", MODE_CHAT, "Chat to define a deliverable (chat)"),
    ("3", MODE_REVIEW, "Review an existing document (review)"),
)
MENU_HEADER = "Select a mode:"
MENU_PROMPT = "Enter 1, 2 or 3: "

#: The chat command that attaches a guidelines file, and the only file types it
#: accepts — what ``prompts/intake.md`` tells the user (a unit test keeps the
#: two in sync).
FILE_COMMAND = "/file"
ATTACHMENT_SUFFIXES: tuple[str, ...] = (".md", ".txt")
#: A file whose name contains this is never attached (architecture.md §6.5b).
SECRET_NAME_MARKER = ".env"

#: What ``ask_user`` answers when the input ends or the chat was cancelled: the
#: abort command of ``core/intake.py`` (a unit test checks it is one).
QUIT_ANSWER = "/quit"

#: How long a waiting chat prompt sleeps between checks that it was closed —
#: the upper bound on how late Ctrl-C takes effect at the prompt.
POLL_INTERVAL_S = 0.1
_READ_CHUNK_BYTES = 65536
#: At most this much of a backend error's own text is shown to the user.
_MAX_ERROR_CHARS = 300

#: What the model backend raises when a chat request fails (measured against
#: the real SDK with the HTTP layer faked): ``OpenAIError`` is the base of every
#: connection, timeout and HTTP-status error of the OpenAI client; the three
#: Agents SDK errors are its own "the run failed" set (an unusable or refused
#: reply, a provider error payload, the turn cap); ``json.JSONDecodeError`` is
#: what an HTTP 200 with an empty or invalid JSON body arrives as. That last
#: one can only come from the HTTP layer: the chat handles the errors of its
#: own reply parser itself. Deliberately not ``Exception``, nor
#: ``ValueError``: anything else is a defect and must surface as one. (Not
#: covered: a 200 whose body is not a chat-completion object at all leaves the
#: SDK as a bare ``AttributeError``, which has no type of its own to catch.)
BACKEND_ERRORS: tuple[type[Exception], ...] = (
    OpenAIError,
    MaxTurnsExceeded,
    ModelBehaviorError,
    ModelRefusalError,
    json.JSONDecodeError,
)

# --- User-facing chat texts (Spanish, then English — like core/intake.py: they
# --- are shown before any spec exists, so the user's language is not known). --

CHAT_BANNER = (
    "Para adjuntar un archivo con las pautas de tu universidad escribe: "
    f"{FILE_COMMAND} <ruta> (solo .md o .txt).\n"
    "To attach a file with your university's guidelines type: "
    f"{FILE_COMMAND} <path> (.md or .txt only).\n"
)
FILE_USAGE = (
    f"Uso: {FILE_COMMAND} <ruta> — adjunta un archivo .md o .txt. / "
    f"Usage: {FILE_COMMAND} <path> — attaches a .md or .txt file."
)
ATTACHED_NOTICE = (
    "Adjuntado: {name} ({chars} caracteres). / Attached: {name} ({chars} characters)."
)
_REFUSAL = "No se adjuntó '{name}': {es}. / '{name}' was not attached: {en}."
#: Refusal reasons of :func:`load_attachment`: code -> (Spanish, English).
_REFUSAL_REASONS: dict[str, tuple[str, str]] = {
    "secret": (
        "su nombre contiene '.env' (un archivo de secretos)",
        "its name contains '.env' (a secrets file)",
    ),
    "unsupported_type": (
        "solo se aceptan archivos .md o .txt",
        "only .md and .txt files are accepted",
    ),
    "generated_output": (
        "está en la carpeta de resultados generados ({detail}), que no es una fuente",
        "it is inside the generated output folder ({detail}), which is not a source",
    ),
    "not_found": (
        "no existe o no es un archivo",
        "it does not exist or is not a regular file",
    ),
    "unreadable": (
        "no se pudo leer ({detail})",
        "it could not be read ({detail})",
    ),
    "too_large": (
        "supera el límite de {detail} bytes",
        "it is larger than the limit of {detail} bytes",
    ),
    "not_utf8": (
        "no es texto UTF-8 válido",
        "it is not valid UTF-8 text",
    ),
    "empty": ("está vacío", "it is empty"),
}
UNDECODABLE_INPUT_NOTICE = (
    "No se pudo leer esa línea: no es texto válido. Escríbela de nuevo. / "
    "That line could not be read: it is not valid text. Please type it again."
)
NOTHING_GENERATED = (
    "La conversación terminó sin una especificación confirmada: no se generó "
    "nada. / The chat ended without a confirmed specification: nothing was "
    "generated."
)
CHAT_INTERRUPTED = (
    "Conversación cancelada (Ctrl-C): no se generó nada. / "
    "Chat cancelled (Ctrl-C): nothing was generated."
)
CHAT_BACKEND_FAILED = (
    "error: el servicio del modelo falló durante la conversación ({error}). "
    "No se generó nada; vuelve a intentarlo. / "
    "the model service failed during the chat ({error}). Nothing was generated; "
    "please try again."
)
GENERATING_NOTICE = (
    "Generando el documento, sin más preguntas; puede tardar varios minutos. / "
    "Generating the document, with no further questions; this can take several "
    "minutes."
)


def _default_env_path() -> Path:
    """Repository ``.env`` path (overridable via ``--env-file``)."""
    return ROOT_DIR / ".env"


def load_env_file(path: Path) -> int:
    """Load ``KEY=VALUE`` lines from ``path`` into ``os.environ``.

    A minimal, dependency-free ``.env`` reader: blank lines and ``#`` comments
    are skipped, a leading ``export`` is tolerated, and surrounding single/double
    quotes are stripped. Existing environment values are **never overridden**, so
    a variable exported in the shell (or injected by the test harness) wins over
    the file. A missing file is not an error (returns 0). The secret value is
    never logged. Returns the number of variables newly set.
    """
    if not path.is_file():
        logger.info(json.dumps({"event": "env_load", "path": str(path), "found": 0}))
        return 0

    loaded = 0
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if not key or key in os.environ:
            continue
        os.environ[key] = value
        loaded += 1

    logger.info(json.dumps({"event": "env_load", "path": str(path), "loaded": loaded}))
    return loaded


def build_client(config: AppConfig) -> OpenRouterClient:
    """Construct the real :class:`OpenRouterClient` (mocked out in unit tests)."""
    return OpenRouterClient(config, build_openrouter_client(config))


def _load_spec(spec_path: Path) -> DocSpec:
    """Read and validate the ``DocSpec`` JSON at the CLI boundary.

    Raises :class:`ValueError` (with a clear message) on a missing file,
    malformed JSON, or a schema validation failure, so the caller can fail fast
    **before** constructing any client or calling the model.
    """
    try:
        text = spec_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"Cannot read spec file {spec_path}: {exc}") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Spec file {spec_path} is not valid JSON: {exc}") from exc
    try:
        return DocSpec.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(
            f"Spec file {spec_path} is not a valid DocSpec:\n{exc}"
        ) from exc


# --- Reading stdin (pre-run only) --------------------------------------------


class ConsoleReader:
    """Reads the user's lines from stdin; a waiting read ends when it is closed.

    One instance serves the two places a human is asked something — the mode
    menu and the chat — and is the only thing in the CLI that reads stdin.
    :meth:`read_line` waits for input with ``select`` in slices of
    :data:`POLL_INTERVAL_S` instead of blocking in a read, and :meth:`close`
    (callable from another thread) makes a waiting and every later
    :meth:`read_line` return ``None``. That is what lets Ctrl-C end the chat
    while its prompt waits in a worker thread.

    The bytes are read from the file descriptor directly and split into lines
    here, never through the stream's own buffer: that buffer would swallow
    several lines written at once, and ``select`` would then wait for input that
    had already arrived. Each line is decoded strictly with the stream's
    encoding.

    Where the stream cannot be polled — no file descriptor, or a platform whose
    ``select`` takes only sockets — the reader falls back to one blocking read
    per line; a read that is already waiting is then not ended by
    :meth:`close`. There too the bytes are taken below the stream's text layer
    (from its ``buffer``) and decoded here, line by line.
    """

    def __init__(self, stream: TextIO | None) -> None:
        self._stream = stream
        self._encoding = getattr(stream, "encoding", None) or "utf-8"
        self._fd: int | None = None
        self._is_probed = False
        self._pending = b""
        self._is_at_eof = False
        self._closed = threading.Event()

    @property
    def is_pollable(self) -> bool:
        """Whether reads wait with ``select`` (and so can be ended by `close`)."""
        return self._poll_fd() is not None

    @property
    def is_closed(self) -> bool:
        """Whether :meth:`close` was called: no further line will be read."""
        return self._closed.is_set()

    def close(self) -> None:
        """Stop reading for good; a waiting :meth:`read_line` returns ``None``."""
        self._closed.set()

    def read_line(self, prompt: str) -> str | None:
        """Show ``prompt`` and return the next line, without its line ending.

        Returns ``None`` at the end of the input and once the reader is closed.
        Raises :class:`UnicodeError` for a line that is not valid text.

        Every call makes progress, on the polling path and in the blocking
        fallback alike: an undecodable line raises once and consumes exactly
        that line — the lines after it are intact — and at the end of the input
        the call returns ``None``, also when the input ends in a truncated
        character. So a caller may simply ask again after an error. The one
        stream this cannot be promised for is a text stream with neither a
        descriptor nor a binary ``buffer`` whose own decoding fails: what it
        consumed is unknown, so the error is raised once and the input is then
        treated as ended.
        """
        if self.is_closed:
            return None
        sys.stdout.write(prompt)
        sys.stdout.flush()
        fd = self._poll_fd()
        if fd is None:
            return self._read_blocking()
        raw = self._read_polling(fd)
        return None if raw is None else raw.decode(self._encoding)

    def _poll_fd(self) -> int | None:
        """The stream's file descriptor if ``select`` can wait on it (cached)."""
        if not self._is_probed:
            self._is_probed = True
            try:
                fd = self._stream.fileno() if self._stream is not None else None
                if fd is not None:
                    select.select([fd], [], [], 0)
            except OSError, ValueError:
                # No descriptor (io.UnsupportedOperation is both), or one that
                # select() rejects — WinError 10038 for anything but a socket.
                fd = None
            self._fd = fd
        return self._fd

    def _read_polling(self, fd: int) -> bytes | None:
        """The next raw line from ``fd``; ``None`` at end of input or on close."""
        while True:
            if self.is_closed:
                return None
            newline = self._pending.find(b"\n")
            if newline >= 0:
                line = self._pending[:newline]
                self._pending = self._pending[newline + 1 :]
                return line.removesuffix(b"\r")
            if self._is_at_eof:
                if not self._pending:
                    return None
                line, self._pending = self._pending, b""
                return line
            try:
                ready, _, _ = select.select([fd], [], [], POLL_INTERVAL_S)
                if not ready:
                    continue
                chunk = os.read(fd, _READ_CHUNK_BYTES)
            except OSError, ValueError:
                # The descriptor went away (EIO on a hung-up terminal, EBADF
                # once it is closed): that is the end of the input.
                chunk = b""
            if chunk:
                self._pending += chunk
            else:
                self._is_at_eof = True

    def _read_blocking(self) -> str | None:
        """Fallback for a stream that cannot be polled: one blocking line read.

        The line is read as bytes from the stream's binary ``buffer`` and
        decoded here, as on the polling path. The stream's own text layer is
        not used for that: when it decodes strictly, it raises again on every
        call once the input ends in a truncated character, and after an invalid
        byte it drops the valid lines it had read along with it. Only a stream
        without a ``buffer`` (text that is already decoded, such as
        ``io.StringIO``) is read through its text ``readline``.
        """
        if self._stream is None or self._is_at_eof:
            return None
        buffer = getattr(self._stream, "buffer", None)
        try:
            raw = self._stream.readline() if buffer is None else buffer.readline()
        except UnicodeError:
            # Only a text layer of the stream's own fails like this, and what
            # it consumed is unknown: report it once, then read no further.
            self._is_at_eof = True
            raise
        except OSError, ValueError:
            # A closed or broken stream: that is the end of the input.
            raw = ""
        if not raw:
            self._is_at_eof = True
            return None
        if isinstance(raw, bytes):
            line_bytes = raw.removesuffix(b"\n").removesuffix(b"\r")
            return line_bytes.decode(self._encoding)
        line = raw.removesuffix("\n").removesuffix("\r")
        # Text that is already decoded can still carry lone surrogates (a
        # surrogateescape stream); they would only fail later, at request
        # encoding.
        line.encode("utf-8")
        return line


def _resolve_mode(mode: str | None, reader: ConsoleReader) -> str:
    """Return the run mode, showing the numbered menu once if it was not given.

    The menu accepts ``1`` / ``2`` / ``3`` or a mode name. Raises
    :class:`ValueError` on an unrecognized answer or when the input ends.
    """
    if mode is not None:
        return mode
    print(MENU_HEADER)
    for number, _, label in MENU_ITEMS:
        print(f"  {number}) {label}")
    try:
        answer = reader.read_line(MENU_PROMPT)
    except UnicodeError as exc:
        raise ValueError("The mode answer is not valid text.") from exc
    if answer is None:
        raise ValueError("No mode selected: the input ended.")
    choice = answer.strip().lower()
    for number, menu_mode, _ in MENU_ITEMS:
        if choice in (number, menu_mode):
            return menu_mode
    raise ValueError(
        f"Unknown mode {answer.strip()!r}; expected 1, 2 or 3 "
        f"(or one of: {', '.join(VALID_MODES)})."
    )


# --- Chat mode: '/file' attachments -------------------------------------------


@dataclass(frozen=True, slots=True)
class Attachment:
    """A vetted guidelines file: its name (never its path) and its text."""

    name: str
    text: str


class AttachmentRefused(ValueError):
    """``/file`` named a file the chat will not attach.

    ``reason`` is a stable code (a key of the refusal table, or ``"usage"``);
    ``str()`` is the message shown to the user.
    """

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


def _refused(reason: str, name: str, detail: object = "") -> AttachmentRefused:
    spanish, english = _REFUSAL_REASONS[reason]
    return AttachmentRefused(
        reason,
        _REFUSAL.format(
            name=name,
            es=spanish.format(detail=detail),
            en=english.format(detail=detail),
        ),
    )


def _unquote(text: str) -> str:
    """``text`` without one pair of surrounding quotes (a pasted, quoted path)."""
    stripped = text.strip()
    if len(stripped) >= 2 and stripped[0] == stripped[-1] and stripped[0] in "\"'":
        return stripped[1:-1].strip()
    return stripped


def load_attachment(path_text: str, config: AppConfig) -> Attachment:
    """Read and vet the guidelines file a ``/file <path>`` line names.

    The file is checked **before** anything is read, on the path as typed and
    on what it resolves to (symlinks followed, so a link cannot smuggle another
    file in):

    - its name must not contain ``.env`` (no secrets file is ever sent);
    - it must be a ``.md`` or ``.txt`` file;
    - it must not lie under ``config.output_dir`` or ``config.drafts_dir`` —
      generated output is not a source (architecture.md §3.1);
    - it must be an existing regular file.

    It is then read up to ``config.max_attachment_bytes`` — one byte more is
    enough to refuse a larger file without loading it — and decoded as strict
    UTF-8 (a leading byte-order mark is dropped; text with NUL bytes, i.e. a
    binary or UTF-16 file, is refused). Raises :class:`AttachmentRefused` with
    a user-facing message on any refusal; never returns partial content.
    """
    typed_text = _unquote(path_text)
    if not typed_text:
        raise AttachmentRefused("usage", FILE_USAGE)
    try:
        typed = Path(typed_text).expanduser()
        resolved = typed.resolve()
        generated_roots = [
            root.resolve() for root in (config.output_dir, config.drafts_dir)
        ]
    except (OSError, ValueError, RuntimeError) as exc:
        # An unresolvable path: a NUL byte, an unknown "~user", a broken mount.
        raise _refused("unreadable", typed_text, type(exc).__name__) from exc
    name = typed.name or typed_text

    names = (typed.name.lower(), resolved.name.lower())
    if any(SECRET_NAME_MARKER in candidate for candidate in names):
        raise _refused("secret", name)
    suffixes = (typed.suffix.lower(), resolved.suffix.lower())
    if any(suffix not in ATTACHMENT_SUFFIXES for suffix in suffixes):
        raise _refused("unsupported_type", name)
    for root in generated_roots:
        if resolved.is_relative_to(root):
            raise _refused("generated_output", name, root)
    if not resolved.is_file():
        raise _refused("not_found", name)

    limit = max(0, config.max_attachment_bytes)
    try:
        with resolved.open("rb") as handle:
            data = handle.read(limit + 1)
    except OSError as exc:
        raise _refused("unreadable", name, exc.strerror or type(exc).__name__) from exc
    if len(data) > limit:
        raise _refused("too_large", name, limit)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise _refused("not_utf8", name) from exc
    if "\x00" in text:
        raise _refused("not_utf8", name)
    if not text.strip():
        raise _refused("empty", name)
    return Attachment(name=name, text=text)


def _file_argument(line: str) -> str | None:
    """The path of a ``/file <path>`` line, or ``None`` for any other line.

    The command is the first word of the line, case-insensitive; the path is
    the rest (it may contain spaces, and is ``""`` when missing).
    """
    words = line.split(maxsplit=1)
    if not words or words[0].casefold() != FILE_COMMAND:
        return None
    return words[1] if len(words) > 1 else ""


def _build_ask_user(reader: ConsoleReader, config: AppConfig) -> Callable[[str], str]:
    """The chat's ``ask_user`` bound to ``reader`` (see the module docstring)."""

    def ask_user(prompt: str) -> str:
        while True:
            try:
                line = reader.read_line(prompt)
            except UnicodeError:
                print(UNDECODABLE_INPUT_NOTICE)
                continue
            if line is None:
                # End of input, or the chat was cancelled: abort like '/quit'.
                return QUIT_ANSWER
            path_text = _file_argument(line)
            if path_text is None:
                return line
            try:
                attachment = load_attachment(path_text, config)
            except AttachmentRefused as exc:
                logger.info(
                    json.dumps(
                        {
                            "event": "chat_attachment",
                            "outcome": "refused",
                            "reason": exc.reason,
                        }
                    )
                )
                print(exc)
                continue
            logger.info(
                json.dumps(
                    {
                        "event": "chat_attachment",
                        "outcome": "attached",
                        "name": attachment.name,
                        "chars": len(attachment.text),
                    }
                )
            )
            print(
                ATTACHED_NOTICE.format(name=attachment.name, chars=len(attachment.text))
            )
            return format_attachment(attachment.name, attachment.text)

    return ask_user


# --- Chat mode: the conversation, the saved spec, the run ---------------------


def _show(text: str) -> None:
    """The chat's ``show``: one text of the conversation, then a blank line."""
    print(f"{text}\n")


def _run_chat(config: AppConfig, reader: ConsoleReader) -> DocSpec | None:
    """Run the intake conversation; ``None`` when no spec was confirmed."""
    client = build_client(config)
    ask_user = _build_ask_user(reader, config)

    async def chat() -> DocSpec | None:
        try:
            return await run_intake(client, config, ask_user=ask_user, show=_show)
        finally:
            # However the chat ends — confirmed, aborted, failed or cancelled
            # by Ctrl-C — release a prompt still waiting in the worker thread
            # (asyncio.run would otherwise wait for it), and read no more.
            reader.close()

    return asyncio.run(chat())


def spec_file_name(spec: DocSpec) -> str:
    """The file name a confirmed spec is saved under: ``<slug>.json``.

    The slug is the title's — the same :func:`slugify` that names the rendered
    document — followed by the chapter number when the spec has a chapter: a
    chat spec's title is the title of the whole thesis, so the chapters of one
    thesis would otherwise overwrite each other's spec.
    """
    base = spec.title
    if spec.chapter is not None:
        base = f"{base} chapter {spec.chapter.number}"
    return f"{slugify(base)}.json"


def save_spec(spec: DocSpec, specs_dir: Path) -> Path:
    """Write ``spec`` as JSON under ``specs_dir`` and return the file's path.

    The file round-trips through :class:`DocSpec` and is what
    ``--mode create --spec <path>`` reads. A spec saved earlier under the same
    name is replaced. Raises :class:`OSError` when it cannot be written.
    """
    specs_dir.mkdir(parents=True, exist_ok=True)
    path = specs_dir / spec_file_name(spec)
    path.write_text(spec.model_dump_json(indent=2) + "\n", encoding="utf-8")
    logger.info(json.dumps({"event": "spec_saved", "path": str(path)}))
    return path


def _error_text(exc: Exception) -> str:
    """One line naming a backend error: its type and the start of its text."""
    detail = " ".join(str(exc).split())[:_MAX_ERROR_CHARS]
    return f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__


def _print_result(mode: str, result: CreateResult | ReviewResult) -> None:
    verdict = "APPROVED" if result.approved else "NOT APPROVED"
    print(f"{mode} complete: {verdict}")
    print(f"output: {result.output_path}")


def _chat_mode(config: AppConfig, reader: ConsoleReader) -> int:
    """``chat``: intake conversation → saved spec → the unattended create run."""
    print(CHAT_BANNER, flush=True)
    try:
        spec = _run_chat(config, reader)
    except KeyboardInterrupt:
        print(f"\n{CHAT_INTERRUPTED}")
        return EXIT_INTERRUPTED
    except BACKEND_ERRORS as exc:
        logger.error(json.dumps({"event": "chat_failed", "error": type(exc).__name__}))
        print(CHAT_BACKEND_FAILED.format(error=_error_text(exc)))
        return EXIT_FAILURE

    if spec is None:
        print(NOTHING_GENERATED)
        return EXIT_FAILURE

    try:
        spec_path = save_spec(spec, config.specs_dir)
    except OSError as exc:
        # Nothing is generated from a spec that could not be kept; print it so
        # the conversation is not lost.
        print(f"error: cannot save the spec under {config.specs_dir}: {exc}")
        print("The confirmed spec (save it to a file, then use --mode create):")
        print(spec.model_dump_json(indent=2))
        return EXIT_FAILURE
    print(f"spec saved: {spec_path}")
    print(f"re-run it later with: --mode {MODE_CREATE} --spec {spec_path}")
    print(GENERATING_NOTICE, flush=True)

    # The chat is over and the reader is closed: from here on nothing reads
    # stdin (architecture.md §6.2). A fresh client, because the chat's one is
    # tied to the event loop that asyncio.run() has just closed.
    result = asyncio.run(create_mode(spec, build_client(config), config))
    _print_result(MODE_CREATE, result)
    return EXIT_OK


# --- Argument parsing and dispatch --------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="thesis_agents",
        description=(
            "Generate the whole paper from a DocSpec file (create), define a "
            "university deliverable in a chat and generate it (chat), or grade "
            "an existing document (review)."
        ),
    )
    parser.add_argument(
        "--mode",
        choices=VALID_MODES,
        default=None,
        help=(
            "create: the whole paper from --spec. chat: a conversation that "
            "ends in a confirmed spec, saved and then generated. review: grade "
            "--input against --spec. Asked interactively if omitted."
        ),
    )
    parser.add_argument(
        "--spec",
        type=Path,
        default=None,
        help=(
            "Path to the DocSpec JSON file (validated before any model call). "
            "Required for create and review; not used by chat."
        ),
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=None,
        help="Path to the document to grade (required for --mode review).",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Path to the .env file to load (default: repository .env).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Parse args, select the mode, and dispatch to the controller.

    Returns ``0`` on success. ``2`` on any boundary failure (bad args, missing
    or invalid ``--spec`` for create/review, missing ``--input`` for review,
    ``--spec`` given to chat, missing secret): an invalid :class:`DocSpec`
    fails fast here — no client is built and the controller is never called.
    In ``chat`` mode, ``1`` when the conversation ends without a confirmed spec
    or the model backend fails during it, and ``130`` on Ctrl-C; in each of
    those cases :func:`create_mode` is not called.
    """
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse already printed the usage/error or help
        # --help exits 0; a bad argument exits 2. Preserve argparse's own code
        # (0 is falsy, so it must not be collapsed to EXIT_USAGE).
        return int(exc.code) if exc.code is not None else EXIT_USAGE

    env_path = args.env_file if args.env_file is not None else _default_env_path()
    load_env_file(env_path)

    # Boundary validation FIRST — before the menu, any client construction or
    # model call. (An explicit chat takes no spec; that is reported below.)
    spec: DocSpec | None = None
    if args.spec is not None and args.mode != MODE_CHAT:
        try:
            spec = _load_spec(args.spec)
        except ValueError as exc:
            print(f"error: {exc}")
            return EXIT_USAGE

    reader = ConsoleReader(sys.stdin)
    try:
        mode = _resolve_mode(args.mode, reader)
    except ValueError as exc:
        print(f"error: {exc}")
        return EXIT_USAGE

    if mode == MODE_CHAT:
        if args.spec is not None:
            print(
                "error: --spec is not used with --mode chat (the chat produces "
                f"the spec). To generate from a spec file use --mode {MODE_CREATE}."
            )
            return EXIT_USAGE
    elif spec is None:
        print(f"error: --spec <DocSpec.json> is required for --mode {mode}.")
        return EXIT_USAGE

    document: str | None = None
    if mode == MODE_REVIEW:
        if args.input is None:
            print("error: --input <file> is required for --mode review.")
            return EXIT_USAGE
        try:
            document = args.input.read_text(encoding="utf-8")
        except OSError as exc:
            print(f"error: cannot read input document {args.input}: {exc}")
            return EXIT_USAGE

    try:
        config = load_config()
    except ConfigError as exc:
        print(f"error: {exc}")
        return EXIT_USAGE

    if mode == MODE_CHAT:
        return _chat_mode(config, reader)

    # create and review are unattended from the first stage: no stdin.
    reader.close()
    assert spec is not None
    client = build_client(config)
    result: CreateResult | ReviewResult
    if mode == MODE_CREATE:
        result = asyncio.run(create_mode(spec, client, config))
    else:
        assert document is not None
        result = asyncio.run(
            review_mode(document, spec, client, config, document_name=args.input.stem)
        )
    _print_result(mode, result)
    return EXIT_OK


__all__ = [
    "ATTACHMENT_SUFFIXES",
    "BACKEND_ERRORS",
    "EXIT_FAILURE",
    "EXIT_INTERRUPTED",
    "EXIT_OK",
    "EXIT_USAGE",
    "FILE_COMMAND",
    "MENU_ITEMS",
    "QUIT_ANSWER",
    "VALID_MODES",
    "Attachment",
    "AttachmentRefused",
    "ConsoleReader",
    "build_client",
    "load_attachment",
    "load_env_file",
    "main",
    "save_spec",
    "spec_file_name",
]
