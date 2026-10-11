"""Unit tests for the five agent definitions, tool scoping, and the deny gate.

These tests never touch the network or a real model: the injected
``AsyncOpenAI`` client is built from the dummy API key the shared ``conftest``
fixture provides, and no run is ever executed — only agent *definitions* and the
pure guardrail logic are exercised.

The fifth agent is the chat-mode ``intake`` interviewer (feature 14): its tier
comes from config (``INTAKE_TIER``, default flash), it has zero tools, and its
prompt file pins the ``IntakeTurn`` / ``DocSpec`` reply shape — the prompt's own
JSON examples are validated against the schema here so the two cannot drift.
"""

from __future__ import annotations

import json
import re

import pytest
from agents import Agent
from agents.tool_context import ToolContext
from agents.tool_guardrails import ToolInputGuardrailData

from config import (
    TIER_FLASH,
    TIER_PRO,
    TIER_QWEN_PLUS,
    AppConfig,
    load_config,
)
from thesis_agents.adapters.openrouter import OpenRouterClient, build_openrouter_client
from thesis_agents.adapters.tools import deny_gate, evaluate_tool_call
from thesis_agents.agents import (
    INTAKE_MAX_TURNS,
    JUDGE_MAX_TURNS,
    build_agents,
    build_intake,
    load_prompt,
)
from thesis_agents.schemas.models import Chapter, DocSpec, IntakeTurn, SectionSpec

#: The four generation agents and the tool names each is scoped to (§5).
_PIPELINE_TOOLS = {
    "researcher": {"read_file", "grep", "glob", "web_search", "web_fetch"},
    "writer": {"read_file", "grep", "glob", "write_file", "edit_file"},
    "reviewer": {"read_file", "grep", "glob"},
    "judge": {"read_file", "grep", "glob"},
}
_PIPELINE_TIERS = {
    "researcher": TIER_PRO,
    "writer": TIER_QWEN_PLUS,
    "reviewer": TIER_FLASH,
    "judge": TIER_PRO,
}

#: A fenced ```json block of a prompt file.
_JSON_BLOCK_RE = re.compile(r"```json\n(.*?)\n```", re.DOTALL)

# --- fixtures --------------------------------------------------------------


@pytest.fixture
def config() -> AppConfig:
    return load_config()


@pytest.fixture
def client(config: AppConfig) -> OpenRouterClient:
    # build_openrouter_client only constructs the client; no network call.
    return OpenRouterClient(config, build_openrouter_client(config))


@pytest.fixture
def agents(config: AppConfig, client: OpenRouterClient):
    return build_agents(config, client)


def _tool_names(agent: Agent) -> set[str]:
    return {tool.name for tool in agent.tools}


# --- per-agent model tier --------------------------------------------------


def test_agents_resolve_expected_tiers(agents, config: AppConfig) -> None:
    assert agents["researcher"].tier == TIER_PRO
    assert agents["writer"].tier == TIER_QWEN_PLUS
    assert agents["reviewer"].tier == TIER_FLASH
    assert agents["judge"].tier == TIER_PRO


def test_agent_model_slugs_match_configured_tier(agents, config: AppConfig) -> None:
    pro = config.model_for_tier(TIER_PRO)
    flash = config.model_for_tier(TIER_FLASH)
    qwen = config.model_for_tier(TIER_QWEN_PLUS)

    assert agents["researcher"].agent.model.model == pro
    assert agents["judge"].agent.model.model == pro
    assert agents["writer"].agent.model.model == qwen
    assert agents["reviewer"].agent.model.model == flash
    # Slugs come from config, not inlined constants at the call site.
    assert pro != flash != qwen


# --- least-privilege tool scoping -----------------------------------------


def test_researcher_has_read_and_web_tools(agents) -> None:
    names = _tool_names(agents["researcher"].agent)
    assert {"read_file", "grep", "glob"} <= names
    assert {"web_search", "web_fetch"} <= names
    # Researcher does not write.
    assert "write_file" not in names and "edit_file" not in names


def test_writer_has_read_and_draft_write_but_no_web(agents) -> None:
    names = _tool_names(agents["writer"].agent)
    assert {"read_file", "grep", "glob"} <= names
    assert {"write_file", "edit_file"} <= names
    assert "web_search" not in names and "web_fetch" not in names


def test_reviewer_is_read_only(agents) -> None:
    names = _tool_names(agents["reviewer"].agent)
    assert names == {"read_file", "grep", "glob"}
    assert "write_file" not in names and "web_search" not in names


def test_judge_is_read_only_with_turn_cap(agents) -> None:
    names = _tool_names(agents["judge"].agent)
    assert names == {"read_file", "grep", "glob"}
    assert "write_file" not in names and "web_search" not in names
    assert agents["judge"].max_turns == JUDGE_MAX_TURNS == 3


def test_every_tool_carries_the_deny_gate(agents) -> None:
    for definition in agents.values():
        for tool in definition.agent.tools:
            guardrails = tool.tool_input_guardrails or []
            assert deny_gate in guardrails, (
                f"{definition.name}/{tool.name} is missing the deny gate"
            )


# --- prompts loaded from files --------------------------------------------


def test_prompts_are_loaded_from_files(agents) -> None:
    for name in ("researcher", "writer", "reviewer", "judge", "intake"):
        instructions = agents[name].agent.instructions
        assert isinstance(instructions, str) and instructions.strip()
        assert instructions == load_prompt(name)


def test_judge_prompt_embeds_rubric_and_verdict_shape() -> None:
    judge = load_prompt("judge")
    for criterion in ("grounding", "references", "scope", "structure", "argument"):
        assert criterion in judge
    assert "quotedJustification" in judge
    assert "perCriterionScores" in judge


def test_reviewer_prompt_embeds_review_shape() -> None:
    reviewer = load_prompt("reviewer")
    assert '"approved"' in reviewer
    assert '"feedback"' in reviewer


# --- the fifth agent: intake (chat mode, pre-run) ---------------------------


def test_build_agents_defines_the_five_agents(agents) -> None:
    assert set(agents) == {"researcher", "writer", "reviewer", "judge", "intake"}
    assert all(name == definition.name for name, definition in agents.items())


def test_intake_agent_has_configured_tier_and_zero_tools(
    agents, config: AppConfig
) -> None:
    intake = agents["intake"]

    # Default tier: flash (the human confirms its output before anything runs).
    assert config.intake_tier == TIER_FLASH
    assert intake.tier == TIER_FLASH
    assert intake.agent.model.model == config.model_for_tier(TIER_FLASH)
    # Least privilege: no tool, no handoff, nothing it could call.
    assert intake.agent.tools == []
    assert intake.agent.handoffs == []
    assert intake.agent.mcp_servers == []
    # Structured output is prompted + validated in code, never a native schema.
    assert intake.agent.output_type is None
    # Tool-less, so one model request per call.
    assert intake.max_turns == INTAKE_MAX_TURNS == 1
    assert intake.agent.name == "intake"


@pytest.mark.parametrize("tier", [TIER_PRO, TIER_QWEN_PLUS, TIER_FLASH])
def test_intake_tier_follows_config(monkeypatch: pytest.MonkeyPatch, tier: str) -> None:
    monkeypatch.setenv("INTAKE_TIER", tier)
    config = load_config()
    client = OpenRouterClient(config, build_openrouter_client(config))

    intake = build_intake(config, client)

    assert intake.tier == tier
    assert intake.agent.model.model == config.model_for_tier(tier)
    assert intake.agent.tools == []


def test_intake_does_not_change_the_four_pipeline_agents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tiers and tool scopes of the generation agents ignore the intake config."""
    monkeypatch.setenv("INTAKE_TIER", TIER_PRO)
    config = load_config()
    client = OpenRouterClient(config, build_openrouter_client(config))
    agents = build_agents(config, client)

    assert agents["intake"].tier == TIER_PRO
    for name, tools in _PIPELINE_TOOLS.items():
        assert _tool_names(agents[name].agent) == tools, name
        assert agents[name].tier == _PIPELINE_TIERS[name], name
        assert agents[name].agent.model.model == config.model_for_tier(
            _PIPELINE_TIERS[name]
        )
        assert agents[name].agent.instructions == load_prompt(name)
    assert agents["judge"].max_turns == JUDGE_MAX_TURNS
    for name in ("researcher", "writer", "reviewer"):
        assert agents[name].max_turns is None, name


def _intake_prompt_examples() -> list[dict[str, object]]:
    blocks = _JSON_BLOCK_RE.findall(load_prompt("intake"))
    return [json.loads(block) for block in blocks]


def test_intake_prompt_embeds_the_exact_reply_fields() -> None:
    """Every IntakeTurn / DocSpec / SectionSpec / Chapter field is described."""
    prompt = load_prompt("intake")

    for model in (IntakeTurn, DocSpec, SectionSpec):
        for name in model.model_fields:
            assert f"| `{name}` |" in prompt, f"{model.__name__}.{name}"
    for name in Chapter.model_fields:
        assert f'"{name}"' in prompt, f"Chapter.{name}"
    # The chat's fixed values are stated, not left to the model.
    assert '| `docType` | string | Always `"thesis-chapter"`. |' in prompt
    assert '| `format` | string | Always `"docx"`. |' in prompt


def test_intake_prompt_examples_are_valid_intake_turns() -> None:
    """The JSON examples the model imitates validate against the schema."""
    unfinished, finished = (
        IntakeTurn.model_validate(example) for example in _intake_prompt_examples()
    )

    assert unfinished.isComplete is False
    assert unfinished.spec is None
    assert unfinished.message

    assert finished.isComplete is True
    spec = finished.spec
    assert spec is not None
    assert spec.docType == "thesis-chapter"
    assert spec.format == "docx"
    assert spec.chapter is not None and spec.chapter.number == 1
    assert len(spec.structure) == 2
    assert spec.structure[1].targetWords is None
    assert spec.rules and spec.context and spec.requirements
    # The example shows every DocSpec field, so none is learned as optional.
    (_, finished_raw) = _intake_prompt_examples()
    assert set(finished_raw["spec"]) == set(DocSpec.model_fields)


def test_intake_prompt_states_the_interview_rules() -> None:
    prompt = load_prompt("intake")

    for expected in (
        "one thesis chapter",
        "Write in the language the user writes in.",
        "one or two focused questions per turn",
        "Never invent",
        "authoritative source",
        "At most one reference-list section",
        "no `#`, `*`, or `_` markup",
        "You have **no tools**",
        "one JSON object and nothing else",
    ):
        assert expected in prompt, expected
    # What must be asked about (acceptance: chapter, structure, rules, audience,
    # language, length, citation style).
    for topic in (
        "| The chapter |",
        "| Required sections |",
        "| Rules |",
        "| Audience |",
        "| Language |",
        "| Length |",
        "| Citation style |",
    ):
        assert topic in prompt, topic


# --- the pre-tool-call deny gate (pure logic) ------------------------------


def test_evaluate_allows_ordinary_read() -> None:
    decision = evaluate_tool_call("read_file", {"path": "data/sources/paper.md"})
    assert decision.allowed is True


def test_evaluate_denies_env_read() -> None:
    decision = evaluate_tool_call("read_file", {"path": "../.env"})
    assert decision.allowed is False
    assert ".env" in decision.reason.lower() or "secret" in decision.reason.lower()


def test_evaluate_denies_secret_in_json_string_args() -> None:
    decision = evaluate_tool_call("read_file", '{"path": "config/credentials.yaml"}')
    assert decision.allowed is False


def test_evaluate_denies_nested_agent_spawn() -> None:
    decision = evaluate_tool_call("spawn_agent", {"task": "do something"})
    assert decision.allowed is False
    assert "spawn" in decision.reason.lower() or "agent" in decision.reason.lower()


def test_evaluate_denies_task_delegation_tool() -> None:
    assert evaluate_tool_call("run_task", {}).allowed is False
    assert evaluate_tool_call("delegate_to_subagent", {}).allowed is False


# --- the deny gate as the SDK guardrail (synthetic inputs) -----------------


def _guardrail_data(
    agents, tool_name: str, tool_arguments: str
) -> ToolInputGuardrailData:
    ctx: ToolContext = ToolContext(
        context=None,
        tool_name=tool_name,
        tool_call_id="call-test",
        tool_arguments=tool_arguments,
    )
    return ToolInputGuardrailData(context=ctx, agent=agents["reviewer"].agent)


def test_deny_gate_raises_on_env_read(agents) -> None:
    data = _guardrail_data(agents, "read_file", '{"path": "/repo/.env"}')
    output = deny_gate.guardrail_function(data)
    assert output.behavior["type"] == "raise_exception"


def test_deny_gate_raises_on_nested_spawn(agents) -> None:
    data = _guardrail_data(agents, "spawn_subagent", "{}")
    output = deny_gate.guardrail_function(data)
    assert output.behavior["type"] == "raise_exception"


def test_deny_gate_allows_ordinary_call(agents) -> None:
    data = _guardrail_data(agents, "read_file", '{"path": "data/sources/paper.md"}')
    output = deny_gate.guardrail_function(data)
    assert output.behavior["type"] == "allow"
