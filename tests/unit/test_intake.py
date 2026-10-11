"""Unit tests for ``core/intake.py`` — the bounded chat-mode interview.

Fully mocked, no network: the model client is a scripted fake whose
``run_stage`` serves canned Intake replies **in order** and records every call
(agent, prompt, tier, stage, max_turns) — it fails the test if the chat calls
the agent more often than scripted, so every call count below is exact. The
user is a scripted ``ask_user`` fake that records each prompt it is asked with
and likewise fails on an unscripted ask — and on a chat that never stops asking
(``MAX_SCRIPTED_ASKS``), so a broken bound is a red test, not a hang; ``show``
appends to a list. All three write to one shared event log, so ordering
(summary before the confirmation prompt, garbage never shown) is asserted too.
The async entrypoint is driven with ``asyncio.run`` — the pattern of the
controller tests.

Covered (feature 14 acceptance): a scripted chat that completes and is
confirmed returns the expected ``DocSpec``; the full transcript reaches the
agent each turn; a correction after the summary goes to the agent and the chat
continues; ``/quit`` returns ``None``; the turn cap returns ``None`` after
exactly ``max_intake_turns`` agent calls; an unparseable reply is retried (and,
when it stays unparseable, a notice is shown and the chat continues, still
within the cap); only the Intake agent ever runs, under one ``run_id``. The
``config`` fixture pins the chat tunables, so values exported in the shell
cannot change an outcome.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import unicodedata
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from config import (
    DEFAULT_INTAKE_TIER,
    DEFAULT_MAX_INTAKE_TURNS,
    AppConfig,
    load_config,
)
from thesis_agents.adapters.openrouter import (
    OpenRouterClient,
    StageResult,
    StageUsage,
)
from thesis_agents.agents import INTAKE_MAX_TURNS, AgentDefinition, load_prompt
from thesis_agents.core import intake
from thesis_agents.core.controller import DEFAULT_MAX_PARSE_RETRIES, RUN_AGENT_EVENT
from thesis_agents.core.intake import (
    ATTACHMENT_BEGIN,
    ATTACHMENT_END,
    CONFIRM_PROMPT,
    CONFIRM_WORDS,
    EMPTY_INPUT_NOTICE,
    LAST_TURN_NOTICE,
    OPENING_TEXT,
    QUIT_COMMANDS,
    STAGE_INTAKE,
    SUMMARY_FOOTER,
    TURN_CAP_NOTICE,
    UNREADABLE_REPLY_NOTICE,
    USER_PROMPT,
    format_attachment,
    format_spec_summary,
    run_intake,
)
from thesis_agents.schemas.models import DocSpec, IntakeTurn

CONTROLLER_LOGGER = "thesis_agents.core.controller"
INTAKE_LOGGER = "thesis_agents.core.intake"

#: Attempts the chat makes for one user message before giving up on the reply.
MAX_ATTEMPTS = 1 + DEFAULT_MAX_PARSE_RETRIES

GARBAGE = "Sorry, I cannot answer in that format."

#: Upper bound on the asks of one scripted chat — far above what any test needs
#: (the largest asks ``DEFAULT_MAX_INTAKE_TURNS`` times). Reaching it means the
#: chat loop no longer terminates; failing there turns such a regression into a
#: red test instead of a suite that hangs while its recorded lists grow.
MAX_SCRIPTED_ASKS = 10 * DEFAULT_MAX_INTAKE_TURNS

Event = tuple[str, str]


# --- Scripted fakes ----------------------------------------------------------


def _spec_payload(**overrides: object) -> dict[str, object]:
    """A complete chat-produced DocSpec (a Peruvian thesis chapter)."""
    payload: dict[str, object] = {
        "title": "Sistema de alerta temprana de deserción universitaria",
        "docType": "thesis-chapter",
        "format": "docx",
        "language": "es-PE",
        "chapter": {"number": 2, "title": "Marco teórico"},
        "audience": "Jurado de tesis",
        "targetWords": 4000,
        "citationStyle": "APA 7",
        "requirements": ["Definir la deserción universitaria"],
        "notes": "Formato a aplicar manualmente: Times New Roman 12",
        "structure": [
            {
                "heading": "2.1 Antecedentes",
                "guidance": "Internacionales y nacionales",
                "targetWords": 1200,
            },
            {"heading": "2.2 Bases teóricas", "guidance": "", "targetWords": None},
            {"heading": "Referencias", "guidance": "", "targetWords": None},
        ],
        "rules": [
            "Redacción en tercera persona",
            "Mínimo 20 referencias de los últimos cinco años",
        ],
        "context": "Tesis de Ingeniería de Sistemas, curso Seminario de Tesis I",
    }
    payload.update(overrides)
    return payload


def _question(message: str) -> str:
    """An unfinished Intake reply: one question, no spec."""
    return json.dumps({"message": message, "isComplete": False, "spec": None})


def _proposal(message: str = "Revisa el resumen.", **overrides: object) -> str:
    """A finished Intake reply carrying the full spec."""
    return json.dumps(
        {"message": message, "isComplete": True, "spec": _spec_payload(**overrides)}
    )


def _recorded(reply: str) -> str:
    """A valid reply as the transcript records it: the validated turn's JSON."""
    return IntakeTurn.model_validate_json(reply).model_dump_json()


def _stage_result(stage: str, tier: str, output: str) -> StageResult:
    return StageResult(
        stage=stage,
        tier=tier,
        model=f"vendor/{tier}-model",
        output=output,
        usage=StageUsage(
            requests=1,
            input_tokens=100,
            output_tokens=50,
            total_tokens=150,
            cost_usd=0.001,
        ),
        duration_ms=1.0,
    )


class _ScriptedClient:
    """Injected fake model client: scripted replies in order; records calls.

    ``replies`` is a list served call by call — an extra call fails the test —
    or a single string served on every call.
    """

    def __init__(self, replies: list[str] | str, events: list[Event]) -> None:
        self._replies = replies
        self._events = events
        self.calls: list[dict[str, object]] = []

    @property
    def prompts(self) -> list[str]:
        return [str(call["prompt"]) for call in self.calls]

    async def run_stage(self, agent, prompt, *, tier, stage, max_turns=None):  # noqa: ANN001
        index = len(self.calls)
        self.calls.append(
            {
                "agent": agent,
                "prompt": prompt,
                "tier": tier,
                "stage": stage,
                "max_turns": max_turns,
            }
        )
        self._events.append(("agent", prompt))
        if isinstance(self._replies, str):
            output = self._replies
        else:
            assert index < len(self._replies), (
                f"unexpected Intake agent call #{index + 1}"
            )
            output = self._replies[index]
        return _stage_result(stage, tier, output)


class _FakeUser:
    """Scripted ``ask_user``: answers in order; records every prompt asked.

    After the scripted ``answers`` it returns ``then`` on every further ask when
    given (up to ``MAX_SCRIPTED_ASKS`` asks in total — a chat that is still
    asking by then does not terminate, and the test fails); otherwise an extra
    ask fails the test.
    """

    def __init__(
        self, answers: list[str], events: list[Event], then: str | None = None
    ) -> None:
        self._answers = answers
        self._then = then
        self._events = events
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        index = len(self.prompts)
        assert index < MAX_SCRIPTED_ASKS, (
            f"run_intake is still asking after {MAX_SCRIPTED_ASKS} prompts: "
            "the chat loop does not terminate"
        )
        self.prompts.append(prompt)
        self._events.append(("ask", prompt))
        if index < len(self._answers):
            return self._answers[index]
        assert self._then is not None, f"unexpected ask_user call #{index + 1}"
        return self._then


@dataclass
class _Session:
    """One finished scripted chat: its result plus everything observed."""

    result: DocSpec | None
    client: _ScriptedClient
    user: _FakeUser
    events: list[Event]
    shown: list[str] = field(default_factory=list)


def _intake_agents() -> dict[str, AgentDefinition]:
    """Only the Intake agent — the chat must never need another one."""
    return {
        "intake": AgentDefinition(
            name="intake",
            tier="flash",
            agent=MagicMock(name="intake"),
            max_turns=INTAKE_MAX_TURNS,
        )
    }


def _chat(
    config: AppConfig,
    *,
    replies: list[str] | str,
    answers: list[str],
    then: str | None = None,
    agents: dict[str, AgentDefinition] | None = None,
) -> _Session:
    events: list[Event] = []
    client = _ScriptedClient(replies, events)
    user = _FakeUser(answers, events, then)
    shown: list[str] = []

    def show(text: str) -> None:
        shown.append(text)
        events.append(("show", text))

    result = asyncio.run(
        run_intake(
            client,
            config,
            ask_user=user,
            show=show,
            agents=agents if agents is not None else _intake_agents(),
        )
    )
    return _Session(result=result, client=client, user=user, events=events, shown=shown)


def _records(caplog: pytest.LogCaptureFixture, logger_name: str) -> list[dict]:
    return [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == logger_name
    ]


@pytest.fixture
def config() -> AppConfig:
    """Real AppConfig, tracing off, chat tunables pinned to their defaults.

    Pinned on top of the conftest env isolation, so ``MAX_INTAKE_TURNS`` /
    ``INTAKE_TIER`` exported in the shell can never change a test outcome.
    """
    return replace(
        load_config(),
        trace_dir=None,
        max_intake_turns=DEFAULT_MAX_INTAKE_TURNS,
        intake_tier=DEFAULT_INTAKE_TIER,
    )


# --- A chat that completes and is confirmed ----------------------------------


def test_run_intake_confirmed_chat_returns_the_docspec(config: AppConfig) -> None:
    session = _chat(
        config,
        replies=[
            _question("¿Qué capítulo debes entregar?"),
            _question("¿Qué secciones exige tu universidad?"),
            _proposal("Tengo todo. Revisa el resumen."),
        ],
        answers=[
            "Necesito el marco teórico de mi tesis",
            "Es el capítulo 2",
            "Antecedentes, bases teóricas y referencias; en tercera persona",
            "yes",
        ],
    )

    spec = session.result
    assert isinstance(spec, DocSpec)
    assert spec.title == "Sistema de alerta temprana de deserción universitaria"
    assert spec.docType == "thesis-chapter"
    assert spec.format == "docx"
    assert spec.language == "es-PE"
    assert spec.chapter is not None
    assert (spec.chapter.number, spec.chapter.title) == (2, "Marco teórico")
    assert spec.audience == "Jurado de tesis"
    assert spec.targetWords == 4000
    assert spec.citationStyle == "APA 7"
    assert [section.heading for section in spec.structure] == [
        "2.1 Antecedentes",
        "2.2 Bases teóricas",
        "Referencias",
    ]
    assert spec.structure[0].guidance == "Internacionales y nacionales"
    assert spec.structure[0].targetWords == 1200
    assert spec.structure[1].targetWords is None
    assert spec.rules == [
        "Redacción en tercera persona",
        "Mínimo 20 referencias de los últimos cinco años",
    ]
    assert spec.context == "Tesis de Ingeniería de Sistemas, curso Seminario de Tesis I"
    assert spec.requirements == ["Definir la deserción universitaria"]

    # Exactly one agent call per user message; the confirmation costs none.
    assert len(session.client.calls) == 3
    assert session.user.prompts == [
        USER_PROMPT,
        USER_PROMPT,
        USER_PROMPT,
        CONFIRM_PROMPT,
    ]
    # The user saw the opening, each agent message, and the code-rendered summary.
    assert session.shown == [
        OPENING_TEXT,
        "¿Qué capítulo debes entregar?",
        "¿Qué secciones exige tu universidad?",
        "Tengo todo. Revisa el resumen.",
        format_spec_summary(spec),
    ]


def test_run_intake_sends_the_full_transcript_every_turn(config: AppConfig) -> None:
    first_reply = _question("¿Qué capítulo debes entregar?")
    second_reply = _question("¿Qué secciones exige tu universidad?")
    session = _chat(
        config,
        replies=[first_reply, second_reply, _proposal()],
        answers=["mensaje uno", "mensaje dos", "mensaje tres", "sí"],
    )

    first, second, third = session.client.prompts
    assert "mensaje uno" in first
    assert "mensaje dos" not in first and "ASSISTANT" not in first
    assert "===== USER — message 1 =====\nmensaje uno" in first

    # Turn 3 carries every earlier message — the user's text verbatim and the
    # agent's earlier replies as the JSON it returned — in conversation order.
    pieces = [
        "mensaje uno",
        _recorded(first_reply),
        "mensaje dos",
        _recorded(second_reply),
        "mensaje tres",
    ]
    positions = [third.index(piece) for piece in pieces]
    assert positions == sorted(positions)
    assert (
        "===== ASSISTANT (your earlier reply) — message 2 =====\n"
        + _recorded(first_reply)
        in third
    )
    assert "¿Qué capítulo debes entregar?" in third
    assert "===== USER — message 5 =====\nmensaje tres" in third
    # Exactly the five messages so far: the confirmation word is never sent.
    assert third.count("===== USER") == 3
    assert third.count("===== ASSISTANT") == 2
    assert second.count("=====") == 2 * 3
    # Each prompt ends with the turn task; a first attempt carries no correction.
    for prompt in session.client.prompts:
        assert "## Your task now" in prompt
        assert "Correction required" not in prompt
        assert prompt.startswith("## Conversation so far")


def test_run_intake_prompt_is_exactly_the_transcript_plus_the_turn_task(
    config: AppConfig,
) -> None:
    """Nothing is added, cut, reordered or trimmed: messages go out verbatim."""
    first_reply = _question("¿Qué capítulo debes entregar?")
    first_message = "  Necesito el  Marco Teórico\tde mi tesis \n"
    session = _chat(
        config,
        replies=[first_reply, _question("¿Algo más?")],
        answers=[first_message, "Capítulo 2", "/quit"],
    )

    task = intake._TURN_TASK
    assert task.startswith("## Your task now\n\n")
    assert '"thesis-chapter"' in task and '"docx"' in task
    first, second = session.client.prompts
    assert first == (
        "## Conversation so far\n\n"
        f"===== USER — message 1 =====\n{first_message}\n\n"
        f"{task}"
    )
    assert second == (
        "## Conversation so far\n\n"
        f"===== USER — message 1 =====\n{first_message}\n\n"
        "===== ASSISTANT (your earlier reply) — message 2 =====\n"
        f"{_recorded(first_reply)}\n\n"
        "===== USER — message 3 =====\nCapítulo 2\n\n"
        f"{task}"
    )


def test_run_intake_shows_the_summary_before_asking_for_confirmation(
    config: AppConfig,
) -> None:
    session = _chat(config, replies=[_proposal("Listo.")], answers=["todo", "yes"])

    assert session.result is not None
    kinds = [kind for kind, _ in session.events]
    assert kinds == ["show", "ask", "agent", "show", "show", "ask"]
    summary = session.events[4][1]
    assert summary == format_spec_summary(session.result)
    assert session.events[3] == ("show", "Listo.")
    assert session.events[5] == ("ask", CONFIRM_PROMPT)
    # The summary is what the user confirms: it names every part of the spec.
    for expected in (
        "Sistema de alerta temprana de deserción universitaria",
        "2 — Marco teórico",
        "es-PE",
        "Jurado de tesis",
        "4000",
        "APA 7",
        "1. 2.1 Antecedentes — Internacionales y nacionales",
        "2. 2.2 Bases teóricas",
        "3. Referencias",
        "1. Redacción en tercera persona",
        "2. Mínimo 20 referencias de los últimos cinco años",
    ):
        assert expected in summary


@pytest.mark.parametrize(
    "answer",
    [
        "yes",
        "YES",
        "  Yes  ",
        "sí",
        "SÍ",
        "Sí\n",
        "si",
        " Si ",
        unicodedata.normalize("NFD", "sí"),
    ],
)
def test_run_intake_accepts_confirmation_words(config: AppConfig, answer: str) -> None:
    session = _chat(config, replies=[_proposal()], answers=["todo listo", answer])

    assert session.result == DocSpec.model_validate(_spec_payload())
    assert len(session.client.calls) == 1
    assert session.user.prompts == [USER_PROMPT, CONFIRM_PROMPT]


def test_confirmation_and_quit_vocabulary() -> None:
    assert CONFIRM_WORDS == {"yes", "sí", "si"}
    assert QUIT_COMMANDS == {"/quit", "/salir"}


# --- Corrections -------------------------------------------------------------


def test_run_intake_correction_after_summary_goes_to_agent_and_chat_continues(
    config: AppConfig,
) -> None:
    first_proposal = _proposal("Revisa el resumen.")
    correction = "Cambia la extensión a 2500 palabras"
    session = _chat(
        config,
        replies=[first_proposal, _proposal("Actualizado.", targetWords=2500)],
        answers=["Capítulo 2, marco teórico", correction, "sí"],
    )

    # The corrected spec is the one returned, not the first proposal.
    assert session.result is not None
    assert session.result.targetWords == 2500
    assert session.result.chapter is not None
    assert session.result.chapter.title == "Marco teórico"
    assert len(session.client.calls) == 2
    assert session.user.prompts == [USER_PROMPT, CONFIRM_PROMPT, CONFIRM_PROMPT]

    # The correction reached the agent, after the proposal it corrects.
    second = session.client.prompts[1]
    assert f"===== USER — message 3 =====\n{correction}" in second
    assert second.index(_recorded(first_proposal)) < second.index(correction)
    assert '"targetWords":4000' in second

    # Both summaries were shown: first 4000 words, then 2500.
    summaries = [text for text in session.shown if SUMMARY_FOOTER in text]
    assert len(summaries) == 2
    assert "4000 palabras / words" in summaries[0]
    assert "2500 palabras / words" in summaries[1]
    assert "4000" not in summaries[1]


@pytest.mark.parametrize(
    "answer",
    ["ok", "no", "y", "yes please", "sí, pero cambia el título", "confirmo", "yes."],
)
def test_run_intake_any_other_answer_at_confirmation_is_a_correction(
    config: AppConfig, answer: str
) -> None:
    session = _chat(
        config,
        replies=[_proposal(), _proposal("De acuerdo.")],
        answers=["todo listo", answer, "/quit"],
    )

    assert session.result is None  # never confirmed
    assert len(session.client.calls) == 2
    assert f"===== USER — message 3 =====\n{answer}" in session.client.prompts[1]


def test_run_intake_yes_outside_confirmation_is_an_ordinary_answer(
    config: AppConfig,
) -> None:
    session = _chat(
        config,
        replies=[
            _question("¿El capítulo debe incluir una sección de referencias?"),
            _proposal(),
        ],
        answers=["Capítulo 2", "sí", "yes"],
    )

    # The first "sí" answered a question (no summary yet): it went to the agent.
    assert len(session.client.calls) == 2
    assert "===== USER — message 3 =====\nsí" in session.client.prompts[1]
    assert session.user.prompts == [USER_PROMPT, USER_PROMPT, CONFIRM_PROMPT]
    assert session.result is not None


def test_run_intake_follow_up_question_withdraws_the_proposal(
    config: AppConfig,
) -> None:
    """After a correction that the agent answers with a question, yes ≠ confirm."""
    session = _chat(
        config,
        replies=[
            _proposal(),
            _question("¿Cuántas palabras debe tener entonces?"),
            _proposal("Actualizado.", targetWords=3000),
        ],
        answers=["todo", "es más corto", "yes", "yes"],
    )

    # The first "yes" came after a question, so it was sent to the agent.
    assert len(session.client.calls) == 3
    assert session.user.prompts == [
        USER_PROMPT,
        CONFIRM_PROMPT,
        USER_PROMPT,
        CONFIRM_PROMPT,
    ]
    assert session.result is not None and session.result.targetWords == 3000


def test_run_intake_draft_spec_on_an_unfinished_turn_is_not_a_proposal(
    config: AppConfig,
) -> None:
    """Only ``isComplete = true`` opens the confirmation; a draft spec does not."""
    draft = json.dumps(
        {
            "message": "¿Cuántas palabras debe tener?",
            "isComplete": False,
            "spec": _spec_payload(),
        }
    )
    session = _chat(
        config,
        replies=[draft, _proposal("Listo.", targetWords=3000)],
        answers=["capítulo 2", "yes", "yes"],
    )

    # After the draft: no summary and the ordinary prompt, so the first "yes"
    # is an answer that goes to the agent — it does not confirm the draft.
    assert session.user.prompts == [USER_PROMPT, USER_PROMPT, CONFIRM_PROMPT]
    assert len(session.client.calls) == 2
    assert "===== USER — message 3 =====\nyes" in session.client.prompts[1]
    assert session.shown[1] == "¿Cuántas palabras debe tener?"
    summaries = [text for text in session.shown if SUMMARY_FOOTER in text]
    assert len(summaries) == 1
    assert "3000 palabras / words" in summaries[0]
    assert session.result is not None and session.result.targetWords == 3000


# --- Abort -------------------------------------------------------------------


@pytest.mark.parametrize("command", ["/quit", "/salir", "  /QUIT ", "/Salir\n"])
def test_run_intake_quit_at_first_prompt_returns_none(
    config: AppConfig, command: str
) -> None:
    session = _chat(config, replies=[], answers=[command])

    assert session.result is None
    assert session.client.calls == []
    assert session.shown == [OPENING_TEXT]


@pytest.mark.parametrize("command", ["/quit", "/salir"])
def test_run_intake_quit_mid_chat_returns_none(config: AppConfig, command: str) -> None:
    session = _chat(
        config,
        replies=[_question("¿Qué capítulo?")],
        answers=["hola", command],
    )

    assert session.result is None
    assert len(session.client.calls) == 1
    # The quit command is never sent to the agent.
    assert command not in session.client.prompts[0]


@pytest.mark.parametrize("command", ["/quit", "/salir"])
def test_run_intake_quit_at_confirmation_returns_none(
    config: AppConfig, command: str
) -> None:
    session = _chat(config, replies=[_proposal()], answers=["todo", command])

    assert session.result is None
    assert len(session.client.calls) == 1
    assert session.user.prompts == [USER_PROMPT, CONFIRM_PROMPT]


# --- The turn cap ------------------------------------------------------------


@pytest.mark.parametrize("cap", [1, 4, DEFAULT_MAX_INTAKE_TURNS])
def test_run_intake_turn_cap_returns_none_after_exactly_max_agent_calls(
    config: AppConfig, cap: int
) -> None:
    capped = replace(config, max_intake_turns=cap)
    session = _chat(
        capped,
        replies=_question("¿Algo más?"),  # the agent never finishes
        answers=[],
        then="otra respuesta",  # the user never stops answering
    )

    assert session.result is None
    assert len(session.client.calls) == cap
    # One ask per agent call — the user is not asked again once the cap is hit.
    assert session.user.prompts == [USER_PROMPT] * cap
    assert session.shown[-1] == TURN_CAP_NOTICE.format(cap=cap)
    assert str(cap) in session.shown[-1]


def test_run_intake_proposal_on_the_last_turn_can_still_be_confirmed(
    config: AppConfig,
) -> None:
    capped = replace(config, max_intake_turns=2)
    session = _chat(
        capped,
        replies=[_question("¿Qué capítulo?"), _proposal()],
        answers=["hola", "capítulo 2", "sí"],
    )

    # Confirming costs no agent call, so the cap does not discard the proposal.
    assert session.result is not None
    assert len(session.client.calls) == 2
    assert session.shown[-1] == LAST_TURN_NOTICE
    assert TURN_CAP_NOTICE.format(cap=2) not in session.shown


def test_run_intake_correction_on_the_last_turn_ends_the_chat(
    config: AppConfig,
) -> None:
    capped = replace(config, max_intake_turns=1)
    session = _chat(
        capped,
        replies=[_proposal()],
        answers=["todo", "cambia el título"],
    )

    # No call is left to apply the correction: None, and no further agent call.
    assert session.result is None
    assert len(session.client.calls) == 1
    assert session.shown[-2:] == [LAST_TURN_NOTICE, TURN_CAP_NOTICE.format(cap=1)]


@pytest.mark.parametrize("cap", [0, -3])
def test_run_intake_non_positive_cap_makes_no_call_and_asks_nothing(
    config: AppConfig, cap: int
) -> None:
    session = _chat(replace(config, max_intake_turns=cap), replies=[], answers=[])

    assert session.result is None
    assert session.client.calls == []
    assert session.user.prompts == []
    assert session.shown == [OPENING_TEXT, TURN_CAP_NOTICE.format(cap=0)]


# --- Unparseable / invalid replies -------------------------------------------


def test_run_intake_unparseable_reply_is_retried(config: AppConfig) -> None:
    session = _chat(
        config,
        replies=[GARBAGE, _question("¿Qué capítulo debes entregar?"), _proposal()],
        answers=["hola", "capítulo 2", "yes"],
    )

    assert session.result is not None
    # Two calls for the first user message (garbage, then a valid retry).
    assert len(session.client.calls) == 3
    assert session.user.prompts == [USER_PROMPT, USER_PROMPT, CONFIRM_PROMPT]

    first, retry, third = session.client.prompts
    # The retry is the same transcript plus a correction naming the problem.
    assert retry.startswith(first)
    correction = retry[len(first) :]
    assert "## Correction required" in correction
    assert "No JSON object found" in correction
    assert "===== USER" not in correction
    # The garbage was never shown, never entered the transcript, and the next
    # turn carries no stale correction.
    assert GARBAGE not in "".join(session.shown)
    assert all(GARBAGE not in prompt for prompt in session.client.prompts)
    assert "Correction required" not in third
    assert UNREADABLE_REPLY_NOTICE not in session.shown


def test_run_intake_unparseable_after_retries_shows_notice_and_continues(
    config: AppConfig, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger=INTAKE_LOGGER):
        session = _chat(
            config,
            replies=[*[GARBAGE] * MAX_ATTEMPTS, _proposal()],
            answers=["primer mensaje", "segundo mensaje", "sí"],
        )

    # The chat did not crash: after the bounded attempts the user was told and
    # asked again, and the conversation went on to a confirmed spec.
    assert session.result is not None
    assert len(session.client.calls) == MAX_ATTEMPTS + 1
    assert session.shown.count(UNREADABLE_REPLY_NOTICE) == 1
    notice_at = session.events.index(("show", UNREADABLE_REPLY_NOTICE))
    assert session.events[notice_at + 1] == ("ask", USER_PROMPT)
    # The unanswered message was kept, so the next turn still carries it.
    last = session.client.prompts[-1]
    assert "===== USER — message 1 =====\nprimer mensaje" in last
    assert "===== USER — message 2 =====\nsegundo mensaje" in last
    assert "ASSISTANT" not in last
    # The recoverable failure is logged as warnings (ids and counts only): one
    # per discarded reply, then one for giving up on that user message.
    warnings = _records(caplog, INTAKE_LOGGER)
    assert [line["event"] for line in warnings] == [
        *["intake_reply_invalid"] * MAX_ATTEMPTS,
        "intake_reply_unreadable",
    ]
    assert [line["attempt"] for line in warnings[:-1]] == list(
        range(1, MAX_ATTEMPTS + 1)
    )
    assert warnings[-1]["turns_used"] == MAX_ATTEMPTS
    assert warnings[-1]["max_intake_turns"] == DEFAULT_MAX_INTAKE_TURNS
    assert GARBAGE not in json.dumps(warnings)


def test_run_intake_parse_retries_count_against_the_turn_cap(
    config: AppConfig,
) -> None:
    cap = 2 * MAX_ATTEMPTS + 1  # two full failed turns, then one last call
    session = _chat(
        replace(config, max_intake_turns=cap),
        replies=GARBAGE,  # the agent never returns valid JSON
        answers=[],
        then="otra vez",
    )

    # Never more agent calls than the cap, whatever the model returns.
    assert session.result is None
    assert len(session.client.calls) == cap
    assert session.user.prompts == [USER_PROMPT] * 3
    assert session.shown.count(UNREADABLE_REPLY_NOTICE) == 3
    assert session.shown[-1] == TURN_CAP_NOTICE.format(cap=cap)


def test_run_intake_stale_proposal_is_not_confirmable_after_unreadable_reply(
    config: AppConfig,
) -> None:
    """A correction whose reply is unreadable must not leave the old spec live."""
    session = _chat(
        config,
        replies=[_proposal(), *[GARBAGE] * MAX_ATTEMPTS, _proposal(targetWords=2500)],
        answers=["todo", "que sean 2500 palabras", "yes", "yes"],
    )

    # The first "yes" follows the notice, not a summary: it is sent to the
    # agent instead of confirming the 4000-word spec the user asked to change.
    assert session.user.prompts == [
        USER_PROMPT,
        CONFIRM_PROMPT,
        USER_PROMPT,
        CONFIRM_PROMPT,
    ]
    assert session.result is not None and session.result.targetWords == 2500
    assert len(session.client.calls) == 1 + MAX_ATTEMPTS + 1


def _invalid_reply(case: str) -> tuple[str, str]:
    """An invalid Intake reply and a fragment its correction must contain."""
    incomplete_spec = _spec_payload()
    del incomplete_spec["audience"]
    replies = {
        "complete without a spec": (
            json.dumps({"message": "Listo", "isComplete": True, "spec": None}),
            "spec is required when isComplete is true",
        ),
        "missing required field": (
            json.dumps({"message": "x", "isComplete": True, "spec": incomplete_spec}),
            "spec.audience: Field required",
        ),
        "chapter number not an integer": (
            _proposal(chapter={"number": "II", "title": "Marco teórico"}),
            "spec.chapter.number",
        ),
        "paper instead of thesis-chapter": (
            _proposal(docType="paper"),
            'spec.docType must be "thesis-chapter"',
        ),
        "thesis-chapter without chapter": (
            _proposal(chapter=None),
            "chapter is required",
        ),
        "pptx format": (_proposal(format="pptx"), 'spec.format must be "docx"'),
        "blank title": (_proposal(title="  "), "spec.title"),
        "blank language": (_proposal(language=" "), "spec.language"),
        "blank audience": (_proposal(audience=""), "spec.audience"),
        "blank citation style": (
            _proposal(citationStyle="\n"),
            "spec.citationStyle",
        ),
        "blank chapter title": (
            _proposal(chapter={"number": 2, "title": ""}),
            "spec.chapter.title",
        ),
        "markup-only heading": (
            _proposal(structure=[{"heading": "**"}]),
            "spec.structure.0.heading",
        ),
        "partial spec while unfinished": (
            json.dumps(
                {"message": "¿Y el público?", "isComplete": False, "spec": {"title": 1}}
            ),
            "spec.title",
        ),
        "empty question": (_question("   "), "message must not be empty"),
        "not an object": ('["a", "b"]', "No JSON object found"),
    }
    return replies[case]


@pytest.mark.parametrize(
    "case",
    [
        "complete without a spec",
        "missing required field",
        "chapter number not an integer",
        "paper instead of thesis-chapter",
        "thesis-chapter without chapter",
        "pptx format",
        "blank title",
        "blank language",
        "blank audience",
        "blank citation style",
        "blank chapter title",
        "markup-only heading",
        "partial spec while unfinished",
        "empty question",
        "not an object",
    ],
)
def test_run_intake_invalid_reply_is_rejected_in_code_and_retried(
    config: AppConfig, case: str
) -> None:
    invalid, problem = _invalid_reply(case)
    session = _chat(
        config,
        replies=[invalid, _question("¿Quién evaluará el capítulo?")],
        answers=["capítulo 2", "/quit"],
    )

    # The invalid reply was discarded: no summary, no confirmation prompt, and
    # the agent was asked again with the specific problem.
    assert len(session.client.calls) == 2
    assert session.user.prompts == [USER_PROMPT, USER_PROMPT]
    assert all(SUMMARY_FOOTER not in text for text in session.shown)
    retry = session.client.prompts[1]
    assert "## Correction required" in retry
    assert problem in retry
    assert session.shown[-1] == "¿Quién evaluará el capítulo?"


def test_run_intake_tolerates_prose_and_fences_around_the_json(
    config: AppConfig,
) -> None:
    wrapped = "Claro, aquí está:\n```json\n" + _proposal() + "\n```\nGracias."
    session = _chat(config, replies=[wrapped], answers=["todo", "sí"])

    assert session.result == DocSpec.model_validate(_spec_payload())
    assert len(session.client.calls) == 1


def test_run_intake_plain_headings_are_enforced_by_the_schema(
    config: AppConfig,
) -> None:
    session = _chat(
        config,
        replies=[
            _proposal(
                structure=[{"heading": "## **Antecedentes**"}, {"heading": "Bases ##"}]
            )
        ],
        answers=["todo", "yes"],
    )

    assert session.result is not None
    assert [section.heading for section in session.result.structure] == [
        "Antecedentes",
        "Bases",
    ]


# --- Empty input -------------------------------------------------------------


def test_run_intake_empty_input_is_not_sent_to_the_agent(config: AppConfig) -> None:
    session = _chat(
        config,
        replies=[_proposal()],
        answers=["", "   ", "capítulo 2", "\n", "yes"],
    )

    assert session.result is not None
    assert len(session.client.calls) == 1
    assert session.client.prompts[0].count("===== USER") == 1
    assert session.shown.count(EMPTY_INPUT_NOTICE) == 3
    # An empty answer at the confirmation prompt re-asks the confirmation.
    assert session.user.prompts == [
        USER_PROMPT,
        USER_PROMPT,
        USER_PROMPT,
        CONFIRM_PROMPT,
        CONFIRM_PROMPT,
    ]


def test_run_intake_endless_empty_input_terminates_without_a_call(
    config: AppConfig,
) -> None:
    session = _chat(
        replace(config, max_intake_turns=3), replies=[], answers=[], then=""
    )

    assert session.result is None
    assert session.client.calls == []
    assert session.user.prompts == [USER_PROMPT] * 3
    assert session.shown[-1] == TURN_CAP_NOTICE.format(cap=3)


def test_run_intake_endless_empty_input_at_confirmation_terminates(
    config: AppConfig,
) -> None:
    session = _chat(
        replace(config, max_intake_turns=3),
        replies=[_proposal()],
        answers=["todo"],
        then="",
    )

    assert session.result is None
    assert len(session.client.calls) == 1
    # 1 message + 2 empty answers use the 3 turns; one last ask, then the end.
    assert session.user.prompts == [USER_PROMPT, *[CONFIRM_PROMPT] * 3]
    assert session.shown[-2:] == [LAST_TURN_NOTICE, TURN_CAP_NOTICE.format(cap=3)]


# --- Only the Intake agent, one run_id, logged and traced --------------------


def test_run_intake_runs_only_the_intake_agent(config: AppConfig) -> None:
    agents = _intake_agents()  # no researcher / writer / reviewer / judge at all
    session = _chat(
        config,
        replies=[_question("¿Qué capítulo?"), _proposal()],
        answers=["hola", "capítulo 2", "yes"],
        agents=agents,
    )

    assert session.result is not None
    assert {call["stage"] for call in session.client.calls} == {STAGE_INTAKE}
    assert STAGE_INTAKE == "intake"
    for call in session.client.calls:
        assert call["agent"] is agents["intake"].agent
        assert call["tier"] == "flash"
        assert call["max_turns"] == INTAKE_MAX_TURNS == 1


def test_intake_module_exposes_no_pipeline_workflow() -> None:
    for name in ("create_mode", "review_mode", "render_to_format", "build_agents"):
        assert not hasattr(intake, name), name


def test_run_intake_threads_one_run_id_and_traces_every_call(
    config: AppConfig, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    traced = replace(config, trace_dir=tmp_path / "traces")

    with caplog.at_level(logging.INFO):
        session = _chat(
            traced,
            replies=[GARBAGE, _question("¿Qué capítulo?"), _proposal()],
            answers=["hola", "capítulo 2", "yes"],
        )

    assert session.result is not None
    run_agent_lines = [
        line
        for line in _records(caplog, CONTROLLER_LOGGER)
        if line.get("event") == RUN_AGENT_EVENT
    ]
    # One run_agent log line per call (the discarded reply included), all under
    # one run_id, all the intake stage.
    assert len(run_agent_lines) == len(session.client.calls) == 3
    run_ids = {line["run_id"] for line in run_agent_lines}
    assert len(run_ids) == 1
    assert {line["stage"] for line in run_agent_lines} == {"intake"}
    assert {line["agent"] for line in run_agent_lines} == {"intake"}

    # One local trace file for the whole chat, one full record per call.
    (trace_file,) = list((tmp_path / "traces").iterdir())
    assert trace_file.name == f"{run_ids.pop()}.jsonl"
    records = [
        json.loads(line) for line in trace_file.read_text(encoding="utf-8").splitlines()
    ]
    assert [record["prompt"] for record in records] == session.client.prompts
    assert records[0]["output"] == GARBAGE
    assert json.loads(records[2]["output"])["isComplete"] is True

    # The chat's own log lines carry ids and counts, never message text.
    intake_lines = _records(caplog, INTAKE_LOGGER)
    assert [line["event"] for line in intake_lines] == [
        "intake_reply_invalid",
        "intake_complete",
    ]
    assert intake_lines[0]["attempt"] == 1
    assert intake_lines[0]["max_attempts"] == MAX_ATTEMPTS
    complete = intake_lines[-1]
    assert complete["outcome"] == "confirmed"
    assert complete["agent_calls"] == 3
    assert complete["user_messages"] == 2
    assert complete["max_intake_turns"] == DEFAULT_MAX_INTAKE_TURNS
    assert complete["run_id"] == run_agent_lines[0]["run_id"]
    assert "hola" not in json.dumps(intake_lines)


def test_run_intake_writes_no_trace_when_tracing_is_disabled(
    config: AppConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    session = _chat(config, replies=[_proposal()], answers=["todo", "yes"])

    assert session.result is not None
    assert list(tmp_path.rglob("*")) == []


@pytest.mark.parametrize(
    ("answers", "replies", "cap", "outcome"),
    [
        (["/quit"], [], 5, "aborted"),
        (["hola"], [_question("¿Qué capítulo?")], 1, "turn_cap"),
    ],
)
def test_run_intake_logs_the_outcome(
    config: AppConfig,
    caplog: pytest.LogCaptureFixture,
    answers: list[str],
    replies: list[str],
    cap: int,
    outcome: str,
) -> None:
    with caplog.at_level(logging.INFO, logger=INTAKE_LOGGER):
        session = _chat(
            replace(config, max_intake_turns=cap), replies=replies, answers=answers
        )

    assert session.result is None
    (line,) = _records(caplog, INTAKE_LOGGER)
    assert line["event"] == "intake_complete"
    assert line["outcome"] == outcome
    assert line["agent_calls"] == len(replies)
    assert line["max_intake_turns"] == cap


class _FakeRunner:
    """Stand-in for the SDK ``Runner``: records the agent it is asked to run."""

    def __init__(self, outputs: list[str]) -> None:
        self._outputs = outputs
        self.calls: list[dict[str, object]] = []

    async def run(self, starting_agent, input, *, max_turns, run_config):  # noqa: A002, ANN001
        output = self._outputs[len(self.calls)]
        self.calls.append(
            {
                "agent": starting_agent,
                "input": input,
                "max_turns": max_turns,
                "model": run_config.model.model,
            }
        )
        usage = SimpleNamespace(
            requests=1, input_tokens=10, output_tokens=5, total_tokens=15
        )
        return SimpleNamespace(
            final_output=output, context_wrapper=SimpleNamespace(usage=usage)
        )


def test_run_intake_builds_only_the_tool_less_intake_agent_by_default(
    config: AppConfig,
) -> None:
    """With no ``agents`` injected, the real Intake definition is built and run."""
    runner = _FakeRunner([_question("¿Qué capítulo?"), _proposal()])
    client = OpenRouterClient(config, client=MagicMock(), runner=runner)
    answers = iter(["hola", "capítulo 2", "sí"])
    shown: list[str] = []

    result = asyncio.run(
        run_intake(
            client, config, ask_user=lambda _prompt: next(answers), show=shown.append
        )
    )

    assert result == DocSpec.model_validate(_spec_payload())
    assert len(runner.calls) == 2
    for call in runner.calls:
        agent = call["agent"]
        assert agent.name == "intake"
        assert agent.tools == []
        assert agent.handoffs == []
        assert agent.instructions == load_prompt("intake")
        # One model request per call, on the configured (default flash) tier.
        assert call["max_turns"] == 1
        assert call["model"] == config.model_flash
    assert "===== USER — message 1 =====\nhola" in runner.calls[0]["input"]


def test_run_intake_uses_the_configured_intake_tier(config: AppConfig) -> None:
    runner = _FakeRunner([_proposal()])
    pro_config = replace(config, intake_tier="pro")
    client = OpenRouterClient(pro_config, client=MagicMock(), runner=runner)
    answers = iter(["todo", "yes"])

    result = asyncio.run(
        run_intake(
            client,
            pro_config,
            ask_user=lambda _prompt: next(answers),
            show=lambda _text: None,
        )
    )

    assert result is not None
    assert runner.calls[0]["model"] == pro_config.model_pro


# --- Injected I/O ------------------------------------------------------------


def test_run_intake_never_touches_stdin_or_stdout(
    config: AppConfig,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def _no_stdin(*_args: object) -> str:
        raise AssertionError("run_intake must never read stdin")

    monkeypatch.setattr("builtins.input", _no_stdin)

    session = _chat(config, replies=[_proposal()], answers=["todo", "yes"])

    assert session.result is not None
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


def test_run_intake_runs_ask_user_off_the_event_loop_thread(
    config: AppConfig,
) -> None:
    """A blocking ``ask_user`` must not block the loop (conventions.md §3)."""
    threads: dict[str, list[int]] = {"ask": [], "show": [], "agent": []}

    class _Client:
        async def run_stage(self, agent, prompt, *, tier, stage, max_turns=None):  # noqa: ANN001
            threads["agent"].append(threading.get_ident())
            return _stage_result(stage, tier, _proposal())

    answers = iter(["todo", "yes"])

    def ask_user(_prompt: str) -> str:
        threads["ask"].append(threading.get_ident())
        return next(answers)

    def show(_text: str) -> None:
        threads["show"].append(threading.get_ident())

    result = asyncio.run(
        run_intake(
            _Client(), config, ask_user=ask_user, show=show, agents=_intake_agents()
        )
    )

    assert result is not None
    loop_thread = threading.get_ident()
    assert set(threads["agent"]) == {loop_thread}
    assert set(threads["show"]) == {loop_thread}
    assert len(threads["ask"]) == 2
    assert loop_thread not in threads["ask"]


def test_run_intake_propagates_a_model_client_error(config: AppConfig) -> None:
    class _RaisingClient:
        async def run_stage(self, *args: object, **kwargs: object) -> StageResult:
            raise RuntimeError("model backend exploded")

    with pytest.raises(RuntimeError, match="model backend exploded"):
        asyncio.run(
            run_intake(
                _RaisingClient(),
                config,
                ask_user=lambda _prompt: "hola",
                show=lambda _text: None,
                agents=_intake_agents(),
            )
        )


# --- The attachment hook (feature 15's /file) --------------------------------


def test_format_attachment_labels_the_file_text() -> None:
    text = format_attachment(
        "lineamientos  tesis.md", "\n# Estructura\n1. Antecedentes\n"
    )

    assert text == (
        "[Attached file: lineamientos tesis.md]\n"
        f"{ATTACHMENT_BEGIN}\n"
        "# Estructura\n1. Antecedentes\n"
        f"{ATTACHMENT_END}"
    )
    assert format_attachment("  ", "x").startswith("[Attached file: file]\n")


def test_run_intake_attached_file_reaches_the_agent_as_a_labelled_message(
    config: AppConfig,
) -> None:
    guidelines = "# Lineamientos\n\nEl capítulo II incluye: 2.1 Antecedentes."
    attachment = format_attachment("lineamientos.md", guidelines)
    session = _chat(
        config,
        replies=[_question("Gracias. ¿Cuál es el título de la tesis?"), _proposal()],
        answers=[attachment, "Sistema de alerta temprana", "sí"],
    )

    # ask_user returned the labelled text and core sent it on verbatim.
    assert session.result is not None
    first = session.client.prompts[0]
    assert f"===== USER — message 1 =====\n{attachment}" in first
    assert "[Attached file: lineamientos.md]" in first
    assert guidelines in first
    # It stays in the transcript for the later turns too.
    assert attachment in session.client.prompts[1]


@pytest.mark.parametrize("content", ["yes", "sí", "/quit", "/salir", ""])
def test_run_intake_attachment_is_never_mistaken_for_a_command(
    config: AppConfig, content: str
) -> None:
    attachment = format_attachment("notas.txt", content)
    session = _chat(
        config,
        replies=[_proposal(), _question("¿Qué deseas cambiar?")],
        answers=["todo", attachment, "/quit"],
    )

    # At the confirmation prompt a file whose whole text is "yes" or "/quit"
    # neither confirms nor aborts: it is a message for the agent.
    assert session.result is None
    assert len(session.client.calls) == 2
    assert attachment in session.client.prompts[1]


def test_intake_prompt_names_the_attachment_label_and_delimiters() -> None:
    prompt = load_prompt("intake")

    assert "[Attached file: <name>]" in prompt
    assert ATTACHMENT_BEGIN in prompt
    assert ATTACHMENT_END in prompt


def test_intake_prompt_examples_pass_the_chat_validation(config: AppConfig) -> None:
    """A reply shaped exactly like the prompt's own examples is accepted."""
    unfinished, finished = re.findall(
        r"```json\n(.*?)\n```", load_prompt("intake"), re.DOTALL
    )

    session = _chat(config, replies=[unfinished, finished], answers=["a", "b", "yes"])

    # No retry was needed for either example, and the final one is confirmable.
    assert len(session.client.calls) == 2
    assert session.result is not None
    assert session.result.docType == "thesis-chapter"
    assert session.result.format == "docx"
    assert session.user.prompts == [USER_PROMPT, USER_PROMPT, CONFIRM_PROMPT]


# --- The summary -------------------------------------------------------------


def test_format_spec_summary_lists_every_field_in_order() -> None:
    spec = DocSpec.model_validate(_spec_payload())

    summary = format_spec_summary(spec)
    lines = summary.splitlines()

    assert (
        "Título / Title: Sistema de alerta temprana de deserción universitaria" in lines
    )
    assert "Capítulo / Chapter: 2 — Marco teórico" in lines
    assert "Tipo y formato / Type and format: thesis-chapter (.docx)" in lines
    assert "Idioma / Language: es-PE" in lines
    assert "Público / Audience: Jurado de tesis" in lines
    assert "Extensión total / Target length: 4000 palabras / words" in lines
    assert "Estilo de citas / Citation style: APA 7" in lines
    sections_at = lines.index(
        "Secciones requeridas, en orden / Required sections, in order:"
    )
    assert lines[sections_at + 1 : sections_at + 4] == [
        "  1. 2.1 Antecedentes — Internacionales y nacionales "
        "(aprox. / approx. 1200 palabras / words)",
        "  2. 2.2 Bases teóricas",
        "  3. Referencias",
    ]
    rules_at = lines.index("Reglas / Rules:")
    assert lines[rules_at + 1 : rules_at + 3] == [
        "  1. Redacción en tercera persona",
        "  2. Mínimo 20 referencias de los últimos cinco años",
    ]
    requirements_at = lines.index("Requisitos de contenido / Content requirements:")
    assert lines[requirements_at + 1] == "  1. Definir la deserción universitaria"
    assert (
        "Contexto / Context: Tesis de Ingeniería de Sistemas, curso Seminario de "
        "Tesis I" in lines
    )
    assert "Notas / Notes: Formato a aplicar manualmente: Times New Roman 12" in lines
    assert summary.endswith(SUMMARY_FOOTER)
    assert "'sí'" in SUMMARY_FOOTER and "'yes'" in SUMMARY_FOOTER
    assert "/salir" in SUMMARY_FOOTER and "/quit" in SUMMARY_FOOTER


def test_format_spec_summary_marks_empty_parts_as_none() -> None:
    spec = DocSpec.model_validate(
        _spec_payload(
            structure=[],
            rules=[],
            requirements=[],
            context="",
            notes="",
            title="Línea uno\n  línea dos",
        )
    )

    lines = format_spec_summary(spec).splitlines()

    assert "Título / Title: Línea uno línea dos" in lines
    for label in (
        "Secciones requeridas, en orden / Required sections, in order:",
        "Reglas / Rules:",
        "Requisitos de contenido / Content requirements:",
    ):
        assert lines[lines.index(label) + 1] == "  (ninguno / none)"
    assert "Contexto / Context: (ninguno / none)" in lines
    assert "Notas / Notes: (ninguno / none)" in lines


def test_format_spec_summary_handles_a_spec_without_chapter() -> None:
    spec = DocSpec.model_validate(_spec_payload(docType="paper", chapter=None))

    lines = format_spec_summary(spec).splitlines()

    assert "Capítulo / Chapter: (ninguno / none)" in lines
    assert "Tipo y formato / Type and format: paper (.docx)" in lines
