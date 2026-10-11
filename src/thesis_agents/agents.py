"""The five agent definitions: per-agent model tier, tool scope, guardrail.

This module declares the pipeline's four generation agents — **Researcher,
Writer, Reviewer, Judge** — and the pre-run **Intake** interviewer of ``chat``
mode, following architecture.md §5. Each agent is built with:

- its **per-agent model tier** resolved through :mod:`config` (never an inlined
  slug) and the feature-2 ``OpenRouterClient.model_for_tier`` wiring, so tier →
  ``OpenAIChatCompletionsModel`` is reused, not re-invented;
- its **least-privilege tool subset** from the §5 table (only the Researcher
  gets web tools; Reviewer and Judge are read-only; the Writer adds draft
  writes; the Intake agent has **no tools at all**); every tool carries the
  code-side pre-tool-call deny gate;
- its **system prompt loaded from a file** under ``prompts/`` (never an inline
  string, conventions.md §9);
- the Judge's ``max_turns = 3`` cap (architecture.md §6.7 / §7) and the Intake
  agent's ``max_turns = 1`` (tool-less: one model request per call).

The Intake agent only ever runs *before* a pipeline run, from
``core/intake.py`` (architecture.md §2.3); the controller's workflows never
look it up, so it takes no part in generation. Its tier is the one agent tier
that is configurable (``INTAKE_TIER``, default ``flash``).

Layering (architecture.md §4): this module imports only from ``adapters/`` and
``config`` — never from ``core/`` or ``entrypoints/``. Structured output for the
Reviewer, the Judge and the Intake agent is obtained by **prompting the schema**
(embedded in their prompt files) plus code-side validation in ``core/`` — never
a native ``output_type`` that would force unreliable tool-call JSON
(architecture.md §6.3).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path

from agents import Agent

from config import TIER_FLASH, TIER_PRO, TIER_QWEN_PLUS, AppConfig
from thesis_agents.adapters.openrouter import OpenRouterClient
from thesis_agents.adapters.tools import (
    build_read_tools,
    build_web_tools,
    build_write_tools,
)

#: Directory holding the five agent system prompts (architecture.md §3).
PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"

#: The Judge runs under an explicit turn cap (architecture.md §6.7 / §7).
JUDGE_MAX_TURNS = 3

#: The Intake agent has no tools, so every call is exactly one model request;
#: the cap makes that explicit, and ``config.max_intake_turns`` (which counts
#: Intake agent calls) therefore bounds the chat's model requests exactly.
INTAKE_MAX_TURNS = 1


@dataclass(frozen=True, slots=True)
class AgentDefinition:
    """A built agent plus the routing metadata the controller needs.

    The SDK ``Agent`` has no per-agent turn cap field (``max_turns`` is a run
    argument), so it is carried here: the Judge's cap is ``3`` and the others
    inherit the per-stage default from ``config`` (``None`` = use default).
    """

    name: str
    tier: str
    agent: Agent
    max_turns: int | None = None


@cache
def load_prompt(name: str) -> str:
    """Read an agent system prompt from ``prompts/<name>.md``.

    Prompts are files, never inline strings (conventions.md §9). Cached because
    the prompt text is immutable for a process.
    """
    text = (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"Prompt file for {name!r} is empty.")
    return text


def build_researcher(config: AppConfig, client: OpenRouterClient) -> AgentDefinition:
    """Researcher (pro): read + web tools, to gather grounded material."""
    tools = build_read_tools(config) + build_web_tools(config)
    agent = Agent(
        name="researcher",
        instructions=load_prompt("researcher"),
        model=client.model_for_tier(TIER_PRO),
        tools=tools,
    )
    return AgentDefinition(name="researcher", tier=TIER_PRO, agent=agent)


def build_writer(config: AppConfig, client: OpenRouterClient) -> AgentDefinition:
    """Writer (qwen_plus): read + draft-write tools, produces the deliverable."""
    tools = build_read_tools(config) + build_write_tools(config)
    agent = Agent(
        name="writer",
        instructions=load_prompt("writer"),
        model=client.model_for_tier(TIER_QWEN_PLUS),
        tools=tools,
    )
    return AgentDefinition(name="writer", tier=TIER_QWEN_PLUS, agent=agent)


def build_reviewer(config: AppConfig, client: OpenRouterClient) -> AgentDefinition:
    """Reviewer (flash): read-only soft gate, {approved, feedback} via prompt."""
    agent = Agent(
        name="reviewer",
        instructions=load_prompt("reviewer"),
        model=client.model_for_tier(TIER_FLASH),
        tools=build_read_tools(config),
    )
    return AgentDefinition(name="reviewer", tier=TIER_FLASH, agent=agent)


def build_judge(config: AppConfig, client: OpenRouterClient) -> AgentDefinition:
    """Judge (pro): read-only terminal gate, max_turns=3, Verdict via prompt."""
    agent = Agent(
        name="judge",
        instructions=load_prompt("judge"),
        model=client.model_for_tier(TIER_PRO),
        tools=build_read_tools(config),
    )
    return AgentDefinition(
        name="judge", tier=TIER_PRO, agent=agent, max_turns=JUDGE_MAX_TURNS
    )


def build_intake(config: AppConfig, client: OpenRouterClient) -> AgentDefinition:
    """Intake (``config.intake_tier``, default flash): NO tools, max_turns=1.

    The ``chat``-mode interviewer (architecture.md §2.3, §5). It gets no tool at
    all — a guidelines file is read by the CLI and supplied as message text,
    never opened by the agent — and replies with ``IntakeTurn`` JSON via its
    prompt, validated in ``core/intake.py``. A human must confirm its output
    before anything runs, which is why the cheap tier is the default.
    """
    agent = Agent(
        name="intake",
        instructions=load_prompt("intake"),
        model=client.model_for_tier(config.intake_tier),
        tools=[],
    )
    return AgentDefinition(
        name="intake",
        tier=config.intake_tier,
        agent=agent,
        max_turns=INTAKE_MAX_TURNS,
    )


def build_agents(
    config: AppConfig, client: OpenRouterClient
) -> dict[str, AgentDefinition]:
    """Build all five agent definitions keyed by name (injected client).

    The four generation agents plus ``intake``. The controller's workflows use
    only the names they route to; ``intake`` is used by ``core/intake.py``.
    """
    return {
        definition.name: definition
        for definition in (
            build_researcher(config, client),
            build_writer(config, client),
            build_reviewer(config, client),
            build_judge(config, client),
            build_intake(config, client),
        )
    }


__all__ = [
    "INTAKE_MAX_TURNS",
    "JUDGE_MAX_TURNS",
    "PROMPTS_DIR",
    "AgentDefinition",
    "build_agents",
    "build_intake",
    "build_judge",
    "build_researcher",
    "build_reviewer",
    "build_writer",
    "load_prompt",
]
