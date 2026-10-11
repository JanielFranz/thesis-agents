"""Chat-mode intake — a bounded interview that ends in a confirmed ``DocSpec``.

``chat`` mode (architecture.md §2.3) lets a student explain a university
deliverable — one thesis chapter — to the tool-less **Intake** agent instead of
hand-writing a ``DocSpec`` file. :func:`run_intake` is that conversation as a
deterministic loop, in code:

1. A fixed opening text is shown and the user is asked for a first message.
2. Every user message is appended to the transcript and the **whole transcript**
   is sent to the Intake agent through the controller's instrumented
   :func:`run_agent` (stage ``"intake"``; one ``run_id`` for the whole chat, so
   the chat is logged and traced like any pipeline stage).
3. The reply must be one :class:`IntakeTurn` JSON object. It is parsed and
   validated **in code** (architecture.md §6.3: prompted schema + code-side
   validation, never native tool-call JSON). An invalid reply is discarded and
   re-requested with the validation problem fed back, at most
   ``DEFAULT_MAX_PARSE_RETRIES`` extra times; if every attempt fails, a short
   notice is shown and the chat goes on — it never crashes on a bad reply.
4. When the agent answers ``isComplete = true``, the proposed spec is shown as
   a human-readable summary (:func:`format_spec_summary`) and the user is asked
   to confirm. ``yes`` / ``sí`` / ``si`` returns the :class:`DocSpec`; any other
   text is a **correction** that goes back to the agent, and the chat continues.
5. ``/quit`` (or ``/salir``) at any prompt aborts and returns ``None``.

**Nothing else runs here.** :func:`run_intake` only ever calls the Intake
agent: no Researcher, Writer, Reviewer or Judge, no rendering, no file I/O. It
returns the confirmed spec; saving it and starting ``create_mode`` is the CLI's
job (architecture.md §6.2: human interaction is pre-run only).

Bounds (architecture.md §6.1/§6.2)
----------------------------------
``config.max_intake_turns`` is a hard integer cap on the turns of one chat.
**Every Intake agent call consumes one turn** — re-requests after an invalid
reply included — and the Intake agent is tool-less with ``max_turns = 1``, so
the cap is also the maximum number of model requests the chat can make. An
empty user input is never sent to the agent, but it consumes a turn too, so the
loop terminates whatever the injected callables return. When the cap is reached
without a confirmation the chat ends and ``None`` is returned. A proposal that
arrives on the last turn can still be confirmed (confirming costs no agent
call); a correction at that point cannot be processed, so it ends the chat.

Contract for the caller (the CLI — feature ``cli_two_options``)
---------------------------------------------------------------
``ask_user(prompt: str) -> str`` and ``show(text: str) -> None`` are **injected**
synchronous callables; this module never touches stdin or stdout.

- ``show`` receives every text the user must see, already formatted: the
  opening, each agent message, the spec summary and the notices. It is called
  inline and should return promptly.
- ``ask_user`` is called once per user turn, with :data:`USER_PROMPT` or — when
  a proposal is waiting for confirmation — :data:`CONFIRM_PROMPT`. It may block
  for as long as the human takes: it runs in a worker thread
  (:func:`asyncio.to_thread`), so the event loop is never blocked
  (conventions.md §3). It must return a ``str``. To end the chat when the input
  stream closes, return ``"/quit"``. Because of that worker thread, an
  interrupt (Ctrl-C) that arrives while ``ask_user`` is blocked only takes
  effect once the call returns: :func:`asyncio.run` waits for the worker before
  it re-raises ``KeyboardInterrupt``. A caller that reads stdin should either
  accept "Ctrl-C, then Enter" or handle the signal itself; ``/quit`` is the
  supported way out.
- **Whatever** ``ask_user`` returns is the user's message, sent to the agent
  verbatim. Only three things are interpreted here, after trimming and
  case-folding the whole answer: :data:`QUIT_COMMANDS` (abort),
  :data:`CONFIRM_WORDS` (confirm — only at the confirmation prompt; anywhere
  else ``yes`` is an ordinary answer), and an empty answer (asked again).
- **Attaching a file needs no change here.** For a ``/file <path>`` line the
  caller's own ``ask_user`` reads and vets the file, then returns
  ``format_attachment(file_name, text)``. That labelled text is an ordinary
  user message to this module, and the Intake prompt treats a message with that
  label as the authoritative source for the structure and rules. A refused or
  unreadable file is handled inside the caller's ``ask_user`` (print its own
  message, read another line); this module is not involved. A labelled message
  can never be mistaken for a command, whatever the file contains.
- Exceptions are not swallowed: one raised by ``ask_user`` / ``show``, or by
  the model client (after :func:`run_agent` has logged its error line),
  propagates to the caller.

The fixed texts of this module (opening, summary labels, notices, prompts) are
bilingual, Spanish first then English: they are shown before any spec exists,
so the user's language is not known in code. The agent's own messages follow
the language the user writes in.

Layering (architecture.md §4): ``core`` may import ``agents``, ``adapters``,
``config``, ``core`` siblings and ``schemas`` — never ``entrypoints``. The model
client is injected, so everything here is unit-testable with no network.
"""

from __future__ import annotations

import asyncio
import json
import logging
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from config import AppConfig
from thesis_agents.adapters.openrouter import OpenRouterClient
from thesis_agents.agents import AgentDefinition, build_intake

# Reused from the controller rather than re-implemented, so the chat goes
# through the same instrumented seam and the same tolerant JSON extraction as
# every pipeline stage. ``_extract_json_object`` is private there and imported
# on purpose: it is the controller's one rule for "the JSON object in an agent's
# text output". The controller's ``_run_structured`` loop is not called because
# it reports neither how many calls it made (each must count against the turn
# cap) nor why validation failed (the problem is fed back to the agent here).
from thesis_agents.core.controller import (
    DEFAULT_MAX_PARSE_RETRIES,
    _extract_json_object,
    new_run_id,
    run_agent,
)
from thesis_agents.schemas.models import DocSpec, IntakeTurn

logger = logging.getLogger(__name__)

#: Injected I/O callables (see the module docstring for the full contract).
AskUser = Callable[[str], str]
Show = Callable[[str], None]

#: Name of the Intake agent in an ``agents`` mapping, and its stage name — the
#: ``stage`` field of every log line and trace record of the chat.
INTAKE_AGENT = "intake"
STAGE_INTAKE = "intake"

#: A chat always defines one thesis chapter delivered as ``.docx``
#: (architecture.md §1); a completed spec with any other value is rejected in
#: code, so a model slip can never reach the pipeline (``pptx`` cannot even be
#: rendered).
INTAKE_DOC_TYPE = "thesis-chapter"
INTAKE_FORMAT = "docx"

#: Whole-answer commands, compared after NFC normalization, trimming and
#: case-folding. :data:`CONFIRM_WORDS` only confirm at the confirmation prompt.
QUIT_COMMANDS = frozenset({"/quit", "/salir"})
CONFIRM_WORDS = frozenset({"yes", "sí", "si"})

#: The two prompts ``ask_user`` is called with.
USER_PROMPT = "> "
CONFIRM_PROMPT = "¿Confirmar? / Confirm? (sí / yes) > "

#: Label and delimiters of an attached file inside a user message. The Intake
#: prompt (``prompts/intake.md``) names exactly these; a unit test keeps the
#: two in sync.
ATTACHMENT_LABEL = "Attached file"
ATTACHMENT_BEGIN = "--- BEGIN FILE CONTENT ---"
ATTACHMENT_END = "--- END FILE CONTENT ---"

#: Fixed user-facing texts (Spanish, then English).
OPENING_TEXT = (
    "Vamos a definir tu entregable: un capítulo de tesis. Cuéntame qué debes "
    "entregar — el capítulo, las secciones que exige tu universidad, sus "
    "reglas, la extensión y el estilo de citas. Al final verás un resumen, y "
    "nada se genera hasta que lo confirmes. Escribe /salir para cancelar.\n"
    "\n"
    "Let's define your deliverable: a thesis chapter. Tell me what you have to "
    "hand in — the chapter, the sections your university requires, its rules, "
    "the length and the citation style. You will see a summary at the end, and "
    "nothing is generated until you confirm it. Type /quit to cancel."
)
EMPTY_INPUT_NOTICE = (
    "Escribe un mensaje, o /salir para cancelar. / Type a message, or /quit to cancel."
)
UNREADABLE_REPLY_NOTICE = (
    "No se pudo leer la respuesta del asistente. Tu mensaje quedó registrado: "
    "inténtalo de nuevo o añade más detalles. / "
    "The assistant's reply could not be read. Your message was kept: try again "
    "or add more detail."
)
LAST_TURN_NOTICE = (
    "Este es el último turno de la conversación: confirma ahora, o terminará "
    "sin generar nada. / "
    "This is the last turn of the chat: confirm now, or it ends and nothing is "
    "generated."
)
TURN_CAP_NOTICE = (
    "Se alcanzó el límite de {cap} turnos sin una confirmación; la conversación "
    "terminó. / "
    "The chat reached its limit of {cap} turns without a confirmation and has "
    "ended."
)
SUMMARY_FOOTER = (
    "Escribe 'sí' para confirmar y generar el capítulo, escribe una corrección "
    "para cambiar algo, o /salir para cancelar.\n"
    "Type 'yes' to confirm and generate the chapter, type a correction to change "
    "something, or /quit to cancel."
)

#: Why a chat ended — the ``outcome`` field of the ``intake_complete`` log line.
OUTCOME_CONFIRMED = "confirmed"
OUTCOME_ABORTED = "aborted"
OUTCOME_TURN_CAP = "turn_cap"

#: At most this many validation problems are fed back to the agent on a retry.
_MAX_REPORTED_PROBLEMS = 8

#: Text fields a *completed* spec may not leave blank: each is something the
#: interview must establish, and a blank one would silently degrade the run
#: (a blank language, for instance, defeats the language-derived headings).
_REQUIRED_TEXT_FIELDS = ("title", "language", "audience", "citationStyle")

_NONE = "(ninguno / none)"
_RULE = "=" * 64

_Role = Literal["user", "assistant"]

#: How each transcript entry is announced to the agent.
_ROLE_LABELS: dict[_Role, str] = {
    "user": "USER",
    "assistant": "ASSISTANT (your earlier reply)",
}

#: The instruction closing every per-turn prompt. The agent's role, the
#: interview rules and the exact reply format live in ``prompts/intake.md``.
_TURN_TASK = (
    "## Your task now\n\n"
    "Reply to the latest USER message above. Return ONLY one IntakeTurn JSON "
    "object, exactly as your instructions specify: `message` (in the user's "
    "language), `isComplete`, and `spec` — `null` while you still need "
    f'information, the complete specification (docType "{INTAKE_DOC_TYPE}", '
    f'format "{INTAKE_FORMAT}", `chapter` set) once you have everything.'
)


@dataclass(frozen=True, slots=True)
class _Message:
    """One transcript entry: who spoke and the exact text."""

    role: _Role
    text: str


def _one_line(text: str) -> str:
    """Collapse every whitespace run (newlines included) to one space; strip."""
    return " ".join(text.split())


def _command(answer: str) -> str:
    """``answer`` as a comparable command: NFC, trimmed, case-folded.

    NFC so that an accent typed as a combining mark (``si`` + U+0301) still
    equals ``sí``.
    """
    return unicodedata.normalize("NFC", answer).strip().casefold()


# --- Public helpers for the caller ------------------------------------------


def format_attachment(file_name: str, content: str) -> str:
    """Wrap an attached file's text as a labelled user message.

    The hook for the CLI's ``/file <path>`` (see the module docstring): the
    caller reads and vets the file, and its ``ask_user`` returns this text. The
    first line is ``[Attached file: <file_name>]`` and the content sits between
    :data:`ATTACHMENT_BEGIN` and :data:`ATTACHMENT_END`, exactly the shape
    ``prompts/intake.md`` tells the Intake agent to treat as the authoritative
    guidelines. Only the file *name* is used for the label (pass a name, not a
    path), with its whitespace collapsed.
    """
    name = _one_line(file_name) or "file"
    return (
        f"[{ATTACHMENT_LABEL}: {name}]\n"
        f"{ATTACHMENT_BEGIN}\n"
        f"{content.strip()}\n"
        f"{ATTACHMENT_END}"
    )


def _words(count: int) -> str:
    return f"{count} palabras / words"


def _numbered(items: list[str]) -> list[str]:
    if not items:
        return [f"  {_NONE}"]
    return [f"  {index}. {item}" for index, item in enumerate(items, 1)]


def _section_lines(spec: DocSpec) -> list[str]:
    lines: list[str] = []
    for section in spec.structure:
        line = _one_line(section.heading)
        guidance = _one_line(section.guidance)
        if guidance:
            line += f" — {guidance}"
        if section.targetWords is not None:
            line += f" (aprox. / approx. {_words(section.targetWords)})"
        lines.append(line)
    return _numbered(lines)


def format_spec_summary(spec: DocSpec) -> str:
    """The human-readable summary a user confirms (labels in Spanish / English).

    Rendered **in code from the validated spec** — never the agent's own
    paraphrase — so what the user confirms is exactly what the pipeline will
    run with. Every field is shown: title, chapter, type and format, language,
    audience, target length, citation style, the required sections in order
    (each with its guidance and word target when given), the rules, the content
    requirements, the context and the notes. Empty lists and texts are shown as
    "none" rather than hidden.
    """
    if spec.chapter is not None:
        chapter = f"{spec.chapter.number} — {_one_line(spec.chapter.title)}"
    else:
        chapter = _NONE
    lines = [
        _RULE,
        "Resumen de la especificación propuesta / Proposed specification",
        _RULE,
        f"Título / Title: {_one_line(spec.title)}",
        f"Capítulo / Chapter: {chapter}",
        f"Tipo y formato / Type and format: {spec.docType} (.{spec.format})",
        f"Idioma / Language: {_one_line(spec.language)}",
        f"Público / Audience: {_one_line(spec.audience)}",
        f"Extensión total / Target length: {_words(spec.targetWords)}",
        f"Estilo de citas / Citation style: {_one_line(spec.citationStyle)}",
        "",
        "Secciones requeridas, en orden / Required sections, in order:",
        *_section_lines(spec),
        "",
        "Reglas / Rules:",
        *_numbered([_one_line(rule) for rule in spec.rules]),
        "",
        "Requisitos de contenido / Content requirements:",
        *_numbered([_one_line(item) for item in spec.requirements]),
        "",
        f"Contexto / Context: {_one_line(spec.context) or _NONE}",
        f"Notas / Notes: {_one_line(spec.notes) or _NONE}",
        _RULE,
        SUMMARY_FOOTER,
    ]
    return "\n".join(lines)


# --- Prompt assembly and reply validation -----------------------------------


def _turn_prompt(transcript: list[_Message], *, correction: str | None) -> str:
    """The full transcript, the turn task and (on a retry) the correction."""
    blocks = ["## Conversation so far"]
    blocks.extend(
        f"===== {_ROLE_LABELS[message.role]} — message {number} =====\n{message.text}"
        for number, message in enumerate(transcript, 1)
    )
    blocks.append(_TURN_TASK)
    if correction is not None:
        blocks.append(correction)
    return "\n\n".join(blocks)


def _correction_block(problem: str) -> str:
    """Appended to the same transcript when the previous reply was invalid."""
    return (
        "## Correction required\n\n"
        "Your previous reply to this conversation was discarded because it is "
        "not a valid IntakeTurn:\n\n"
        f"{problem}\n\n"
        "Reply again to the latest USER message with ONLY one JSON object that "
        "fixes this. If you still need information, set `isComplete` to false, "
        "set `spec` to null and ask for it in `message`."
    )


def _parse_turn(output: str) -> IntakeTurn:
    """Validate one agent reply as an :class:`IntakeTurn` usable by the chat.

    Beyond the schema, three intake rules are enforced in code: an unfinished
    turn must say something (an empty question would stall the chat silently);
    a completed spec must be a ``thesis-chapter`` rendered as ``docx``; and its
    required text fields must not be blank. Raises :class:`ValueError` (which
    covers :class:`json.JSONDecodeError` and pydantic's ``ValidationError``).
    """
    turn = IntakeTurn.model_validate(_extract_json_object(output))
    if not turn.isComplete:
        if not turn.message.strip():
            raise ValueError("message must not be empty while isComplete is false")
        return turn
    spec = turn.spec
    if spec is None:  # Unreachable: IntakeTurn's own validator requires it.
        raise ValueError("spec is required when isComplete is true")
    if spec.docType != INTAKE_DOC_TYPE:
        raise ValueError(
            f'spec.docType must be "{INTAKE_DOC_TYPE}": this chat defines one '
            "thesis chapter"
        )
    if spec.format != INTAKE_FORMAT:
        raise ValueError(
            f'spec.format must be "{INTAKE_FORMAT}": the chapter is delivered '
            "as a Word document"
        )
    blank = [name for name in _REQUIRED_TEXT_FIELDS if not getattr(spec, name).strip()]
    if spec.chapter is not None and not spec.chapter.title.strip():
        blank.append("chapter.title")
    if blank:
        raise ValueError(
            "these spec fields are empty: "
            + ", ".join(f"spec.{name}" for name in blank)
            + ". Ask the user for them instead of finishing"
        )
    return turn


def _problem_text(exc: ValueError) -> str:
    """One bullet per validation problem, without echoing the reply itself."""
    if isinstance(exc, ValidationError):
        errors = exc.errors(include_url=False, include_input=False)
        lines = [
            f"- {'.'.join(str(part) for part in error['loc']) or 'reply'}: "
            f"{error['msg']}"
            for error in errors[:_MAX_REPORTED_PROBLEMS]
        ]
        hidden = len(errors) - len(lines)
        if hidden > 0:
            lines.append(f"- (and {hidden} more)")
        return "\n".join(lines)
    return f"- {exc}"


# --- The chat state ----------------------------------------------------------


@dataclass(slots=True)
class _Chat:
    """What one :func:`run_intake` chat threads through its turns."""

    client: OpenRouterClient
    agent: AgentDefinition
    run_id: str
    trace_dir: Path | None
    #: ``config.max_intake_turns``, never negative.
    max_turns: int
    #: Agent calls made plus empty inputs skipped; never exceeds ``max_turns``.
    turns_used: int = 0
    agent_calls: int = 0
    transcript: list[_Message] = field(default_factory=list)

    @property
    def is_exhausted(self) -> bool:
        """Whether the turn cap is reached: no further agent call may be made."""
        return self.turns_used >= self.max_turns

    async def next_turn(self) -> IntakeTurn | None:
        """Ask the agent for its reply to the transcript; validate it in code.

        One :func:`run_agent` call per attempt, each consuming one turn of the
        cap. An invalid reply is discarded and re-requested with the problem
        fed back, at most ``DEFAULT_MAX_PARSE_RETRIES`` extra times and never
        beyond the cap. Returns ``None`` when no attempt produced a valid turn.
        """
        max_attempts = 1 + DEFAULT_MAX_PARSE_RETRIES
        correction: str | None = None
        for attempt in range(1, max_attempts + 1):
            if self.is_exhausted:
                break
            self.turns_used += 1
            self.agent_calls += 1
            run_result = await run_agent(
                self.client,
                agent=self.agent,
                stage=STAGE_INTAKE,
                run_id=self.run_id,
                prompt=_turn_prompt(self.transcript, correction=correction),
                trace_dir=self.trace_dir,
            )
            try:
                return _parse_turn(run_result.result.output)
            except (ValueError, ValidationError) as exc:
                correction = _correction_block(_problem_text(exc))
                logger.warning(
                    json.dumps(
                        {
                            "event": "intake_reply_invalid",
                            "run_id": self.run_id,
                            "attempt": attempt,
                            "max_attempts": max_attempts,
                            "error": type(exc).__name__,
                        }
                    )
                )
        logger.warning(
            json.dumps(
                {
                    "event": "intake_reply_unreadable",
                    "run_id": self.run_id,
                    "turns_used": self.turns_used,
                    "max_intake_turns": self.max_turns,
                }
            )
        )
        return None


# --- The chat loop (architecture.md §2.3) ------------------------------------


async def run_intake(
    client: OpenRouterClient,
    config: AppConfig,
    *,
    ask_user: AskUser,
    show: Show,
    agents: dict[str, AgentDefinition] | None = None,
) -> DocSpec | None:
    """Interview the user and return the ``DocSpec`` they confirmed, or ``None``.

    Runs the bounded chat described in the module docstring: every user message
    goes to the Intake agent with the full transcript (one :func:`run_agent`
    call per attempt, stage ``"intake"``, one ``run_id`` for the whole chat),
    each reply is validated in code as an :class:`IntakeTurn`, a completed
    proposal is shown as a summary, and only an explicit ``yes`` / ``sí`` /
    ``si`` at the confirmation prompt returns it.

    Returns ``None`` when the user aborts (``/quit``, ``/salir``) or the chat
    reaches ``config.max_intake_turns`` without a confirmation. A returned spec
    is always a ``thesis-chapter`` in ``docx`` format with its chapter set.

    ``ask_user`` and ``show`` are the injected I/O callables; ``agents`` may
    carry a prebuilt ``"intake"`` definition (tests inject one), otherwise only
    the Intake agent is built — this function never holds, builds or runs a
    pipeline agent.
    """
    intake = (
        agents[INTAKE_AGENT] if agents is not None else build_intake(config, client)
    )
    chat = _Chat(
        client=client,
        agent=intake,
        run_id=new_run_id(),
        trace_dir=config.trace_dir,
        max_turns=max(0, config.max_intake_turns),
    )
    confirmed: DocSpec | None = None
    # The proposal on screen right now. Only while it is set does a confirm
    # word confirm, and it is withdrawn as soon as the user sends a correction.
    proposal: DocSpec | None = None

    show(OPENING_TEXT)
    while True:
        if chat.is_exhausted:
            if proposal is None:
                show(TURN_CAP_NOTICE.format(cap=chat.max_turns))
                outcome = OUTCOME_TURN_CAP
                break
            show(LAST_TURN_NOTICE)

        prompt = CONFIRM_PROMPT if proposal is not None else USER_PROMPT
        answer = await asyncio.to_thread(ask_user, prompt)
        command = _command(answer)

        if command in QUIT_COMMANDS:
            outcome = OUTCOME_ABORTED
            break
        if proposal is not None and command in CONFIRM_WORDS:
            confirmed = proposal
            outcome = OUTCOME_CONFIRMED
            break
        if chat.is_exhausted:
            # A correction on the last turn: no agent call is left to apply it.
            show(TURN_CAP_NOTICE.format(cap=chat.max_turns))
            outcome = OUTCOME_TURN_CAP
            break
        if not command:
            chat.turns_used += 1
            show(EMPTY_INPUT_NOTICE)
            continue

        proposal = None
        chat.transcript.append(_Message("user", answer))
        turn = await chat.next_turn()
        if turn is None:
            show(UNREADABLE_REPLY_NOTICE)
            continue
        chat.transcript.append(_Message("assistant", turn.model_dump_json()))
        if turn.message.strip():
            show(turn.message.strip())
        if turn.isComplete and turn.spec is not None:
            proposal = turn.spec
            show(format_spec_summary(proposal))

    logger.info(
        json.dumps(
            {
                "event": "intake_complete",
                "run_id": chat.run_id,
                "outcome": outcome,
                "agent_calls": chat.agent_calls,
                "user_messages": sum(
                    1 for message in chat.transcript if message.role == "user"
                ),
                "max_intake_turns": chat.max_turns,
            }
        )
    )
    return confirmed


__all__ = [
    "ATTACHMENT_BEGIN",
    "ATTACHMENT_END",
    "ATTACHMENT_LABEL",
    "CONFIRM_PROMPT",
    "CONFIRM_WORDS",
    "INTAKE_AGENT",
    "QUIT_COMMANDS",
    "STAGE_INTAKE",
    "USER_PROMPT",
    "AskUser",
    "Show",
    "format_attachment",
    "format_spec_summary",
    "run_intake",
]
