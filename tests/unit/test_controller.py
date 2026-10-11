"""Unit tests for the ``create_mode`` / ``review_mode`` state machines.

Fully mocked: the ``OpenRouterClient`` is replaced by a scripted fake whose
``run_stage`` returns canned outputs per stage — a fixed string, a list served
call by call in order (cycling), or a callable of the prompt — and records every
``(stage, prompt)`` call. The four agents are lightweight
:class:`AgentDefinition` wrappers around stub SDK agents. No network, no real
model. The async entrypoints are driven with ``asyncio.run(...)`` — the same
pattern the feature-4 ``run_agent`` tests use, so no new test dependency is
introduced.

Tests assert concrete results: exact stage sequences and call counts (one
Writer call per section, one references call, per-section revision rounds bounded
by the loop caps), heading order in the assembled draft and the rendered
``.docx``, the outline structure retry/substitution, the code-side verify
overrides (quotes, thresholds, required structure), a shared ``run_id``,
unapproved completion, and that ``review_mode`` never invokes the Writer.
Feature 16 adds: multilingual (English/Spanish) reference-section recognition
with exactly one reference list, the language-derived / env-explicit appended
reference heading, plain required headings, the bounded empty-body re-request,
and the paper fallback heading. Feature 17 adds: the public JSON extractor,
Roman-numbered headings in the outline comparison, any reference-list name
accepted at the required reference section (no wasted outline call), and the
language-derived fallback heading. The ``config`` fixture pins every tunable the
tests assert on, so values exported in the shell cannot change an outcome.
"""

from __future__ import annotations

import ast
import asyncio
import json
import logging
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from docx import Document

from config import (
    DEFAULT_MAX_EMPTY_SECTION_RETRIES,
    DEFAULT_MAX_JUDGE_RETRIES,
    DEFAULT_MAX_OUTLINE_RETRIES,
    DEFAULT_MAX_REVIEW_PASSES,
    AppConfig,
    load_config,
)
from thesis_agents.adapters.openrouter import StageResult, StageUsage
from thesis_agents.agents import AgentDefinition
from thesis_agents.core import controller, intake, verify
from thesis_agents.core.controller import (
    DEFAULT_MAX_PARSE_RETRIES,
    FALLBACK_SECTION_HEADING,
    FALLBACK_SECTION_HEADING_ES,
    RUN_AGENT_EVENT,
    CreateResult,
    ReviewResult,
    _verified_verdict,
    create_mode,
    review_mode,
)
from thesis_agents.core.verify import verify_required_structure
from thesis_agents.schemas.models import DocSpec, Verdict

CONTROLLER_LOGGER = "thesis_agents.core.controller"

# A draft whose sentences the verdict quotes are copied from verbatim (review mode).
DRAFT = (
    "# Introduction\n\n"
    "Machine learning models require careful evaluation before deployment.\n\n"
    "The literature review synthesizes recent advances in the field.\n\n"
    "Empirical results demonstrate consistent improvements across benchmarks.\n\n"
    "The methodology follows established experimental protocols closely.\n\n"
    "Formal academic register is maintained throughout this chapter.\n\n"
    "References are formatted according to APA seventh edition guidelines.\n"
)

# id -> (passing score, a verbatim quote from DRAFT that is >= 12 chars).
_CRITERIA = {
    "grounding": (5, "require careful evaluation before deployment"),
    "references": (4, "APA seventh edition guidelines"),
    "scope": (4, "synthesizes recent advances in the field"),
    "structure": (4, "The methodology follows established experimental protocols"),
    "argument": (4, "demonstrate consistent improvements across benchmarks"),
    "style": (4, "Formal academic register is maintained"),
}

# The same sentences split across three section bodies + the reference list, so
# every verdict quote above also occurs verbatim in the assembled create draft.
SECTION_HEADINGS = ["Introduction", "Methodology", "Results"]
SECTION_BODIES = [
    "Machine learning models require careful evaluation before deployment.\n\n"
    "The literature review synthesizes recent advances in the field.",
    "The methodology follows established experimental protocols closely.",
    "Empirical results demonstrate consistent improvements across benchmarks.\n\n"
    "Formal academic register is maintained throughout this chapter.",
]
REFERENCES = (
    "Doe, J. (2024). References are formatted according to APA seventh edition "
    "guidelines. *Journal of Tests*, 1(1), 1-10."
)
RESEARCH_NOTES = "research notes: Doe (2024) covers model evaluation"

_SECTION_BRIEF_RE = re.compile(r"Heading: (.+?) \(section (\d+) of (\d+)\)")

Scripted = str | list[str] | Callable[[str], str]


def _verdict_json(
    *,
    approved: bool = True,
    score_overrides: dict[str, int] | None = None,
    quote_overrides: dict[str, str] | None = None,
) -> str:
    score_overrides = score_overrides or {}
    quote_overrides = quote_overrides or {}
    scores = []
    for cid, (score, quote) in _CRITERIA.items():
        scores.append(
            {
                "criterionId": cid,
                "score": score_overrides.get(cid, score),
                "quotedJustification": quote_overrides.get(cid, quote),
                "comment": f"{cid} looks fine",
            }
        )
    return json.dumps(
        {"approved": approved, "perCriterionScores": scores, "reasons": ["ok"]}
    )


def _review_json(*, approved: bool, feedback: str = "notes") -> str:
    return json.dumps({"approved": approved, "feedback": feedback})


def _outline_json(
    headings: list[str],
    *,
    words: int = 1000,
    points: dict[str, list[str]] | None = None,
) -> str:
    points = points or {}
    return json.dumps(
        {
            "sections": [
                {
                    "heading": heading,
                    "points": points.get(heading, [f"{heading} point"]),
                    "targetWords": words,
                }
                for heading in headings
            ]
        }
    )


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
    """Injected fake: scripted output per stage; records every (stage, prompt)."""

    def __init__(self, outputs: dict[str, Scripted]) -> None:
        self._outputs = outputs
        self._served: Counter[str] = Counter()
        self.calls: list[tuple[str, str]] = []

    @property
    def stages(self) -> list[str]:
        return [stage for stage, _ in self.calls]

    def prompts(self, stage: str) -> list[str]:
        return [prompt for called, prompt in self.calls if called == stage]

    async def run_stage(self, agent, prompt, *, tier, stage, max_turns=None):  # noqa: ANN001
        self.calls.append((stage, prompt))
        scripted = self._outputs[stage]
        if callable(scripted):
            output = scripted(prompt)
        elif isinstance(scripted, list):
            output = scripted[self._served[stage] % len(scripted)]
        else:
            output = scripted
        self._served[stage] += 1
        return _stage_result(stage, tier, output)


def _agent(name: str, tier: str, max_turns: int | None = None) -> AgentDefinition:
    return AgentDefinition(
        name=name, tier=tier, agent=MagicMock(name=name), max_turns=max_turns
    )


def _agents() -> dict[str, AgentDefinition]:
    return {
        "researcher": _agent("researcher", "pro"),
        "writer": _agent("writer", "qwen_plus"),
        "reviewer": _agent("reviewer", "flash"),
        "judge": _agent("judge", "pro", max_turns=3),
    }


def _spec() -> DocSpec:
    """The legacy thesis-chapter spec (no structure / rules / context)."""
    return DocSpec(
        title="Test Chapter",
        docType="thesis-chapter",
        format="docx",
        language="en",
        chapter={"number": 1, "title": "Introduction"},
        audience="thesis committee",
        targetWords=3000,
        citationStyle="APA",
        requirements=["ground every claim"],
        notes="none",
    )


def _paper_spec(**overrides: object) -> DocSpec:
    """A whole-paper spec (no chapter); ``overrides`` add structure/rules/..."""
    fields: dict[str, object] = {
        "title": "Paper Title",
        "docType": "paper",
        "format": "docx",
        "language": "en",
        "audience": "reviewers",
        "targetWords": 6000,
        "citationStyle": "APA",
        "requirements": ["ground every claim"],
        "notes": "none",
    }
    fields.update(overrides)
    return DocSpec.model_validate(fields)


def _structure(*headings: str) -> list[dict[str, object]]:
    return [{"heading": heading} for heading in headings]


def _outputs(
    *,
    reviewer: Scripted,
    judge: Scripted,
    outline: Scripted | None = None,
    sections: Scripted | None = None,
    revisions: Scripted | None = None,
    references: Scripted = REFERENCES,
) -> dict[str, Scripted]:
    """Scripted outputs for a full create run (3-section outline by default)."""
    bodies = sections if sections is not None else list(SECTION_BODIES)
    return {
        "researcher": RESEARCH_NOTES,
        "writer_outline": outline
        if outline is not None
        else _outline_json(SECTION_HEADINGS),
        "writer_section": bodies,
        "writer_references": references,
        "writer_revision": revisions if revisions is not None else bodies,
        "reviewer": reviewer,
        "judge": judge,
    }


def _headings(markdown: str) -> list[str]:
    return [line for line in markdown.splitlines() if line.startswith("#")]


def _docx_headings(path: Path) -> list[str]:
    return [
        paragraph.text
        for paragraph in Document(str(path)).paragraphs
        if paragraph.style.name.startswith("Heading")
    ]


def _run_create(
    spec: DocSpec, client: _ScriptedClient, config: AppConfig
) -> CreateResult:
    return asyncio.run(create_mode(spec, client, config, agents=_agents()))


@pytest.fixture
def config(tmp_path: Path):
    """Real AppConfig with output under tmp_path and tracing off.

    Every tunable the tests assert on is pinned to its documented default here
    (on top of the conftest env isolation), so a value exported in the shell
    can never change a test outcome; ``references_heading=None`` means "not
    explicitly set" (the heading follows ``spec.language``).
    """
    return replace(
        load_config(),
        output_dir=tmp_path,
        trace_dir=None,
        max_review_passes=DEFAULT_MAX_REVIEW_PASSES,
        max_judge_retries=DEFAULT_MAX_JUDGE_RETRIES,
        max_outline_retries=DEFAULT_MAX_OUTLINE_RETRIES,
        max_empty_section_retries=DEFAULT_MAX_EMPTY_SECTION_RETRIES,
        references_heading=None,
    )


# --- Legacy behaviour (adapted to the per-section call sequence) -----------


def test_create_mode_legacy_thesis_chapter_flow(config) -> None:
    """A legacy thesis-chapter spec still runs end to end and is approved."""
    outputs = _outputs(
        reviewer=_review_json(approved=True), judge=_verdict_json(approved=True)
    )
    client = _ScriptedClient(outputs)

    result = _run_create(_spec(), client, config)

    assert client.stages == [
        "researcher",
        "writer_outline",
        "writer_section",
        "writer_section",
        "writer_section",
        "writer_references",
        "reviewer",
        "judge",
    ]
    assert result.approved is True
    assert _headings(result.draft) == [
        "# Test Chapter",
        "## Introduction",
        "## Methodology",
        "## Results",
        "## References",
    ]
    # Chapter-scoped wording, never "the complete paper", for a thesis chapter.
    for stage, prompt in client.calls:
        assert 'Chapter 1 "Introduction"' in prompt, stage
        assert "complete paper" not in prompt, stage
    assert result.output_path.exists()


def test_create_mode_honors_review_cap(config) -> None:
    """Reviewer always disapproves -> exactly MAX_REVIEW_PASSES reviewer passes."""
    outputs = _outputs(
        reviewer=_review_json(approved=False), judge=_verdict_json(approved=True)
    )
    client = _ScriptedClient(outputs)

    result = _run_create(_spec(), client, config)

    assert isinstance(result, CreateResult)
    assert result.review_passes == config.max_review_passes
    assert client.stages.count("reviewer") == config.max_review_passes
    # One per-section revision round between the two disapproving reviews, no
    # more: one Writer call per section, then regenerated references.
    rounds = config.max_review_passes - 1
    assert client.stages.count("writer_revision") == len(SECTION_HEADINGS) * rounds
    assert client.stages.count("writer_references") == 1 + rounds
    assert result.output_path.exists()


def test_create_mode_judge_cap_completes_unapproved(
    config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Judge always rejected (sub-threshold) -> capped, still ships, not approved."""

    def _no_stdin(*_args: object) -> str:
        raise AssertionError("create_mode must never read stdin")

    monkeypatch.setattr("builtins.input", _no_stdin)
    outputs = _outputs(
        reviewer=_review_json(approved=True),
        # Model self-reports approved=True but grounding is below its threshold.
        judge=_verdict_json(approved=True, score_overrides={"grounding": 2}),
    )
    client = _ScriptedClient(outputs)

    result = _run_create(_spec(), client, config)

    assert result.judge_passes == config.max_judge_retries
    assert client.stages.count("judge") == config.max_judge_retries
    assert result.approved is False
    assert result.verdict.approved is False
    # The run still completed with a rendered artifact (no human prompt/loop).
    assert result.output_path.exists()
    assert result.output_path.suffix == ".docx"
    assert any("grounding" in r for r in result.verdict.reasons)


def test_create_mode_threads_one_shared_run_id(
    config, caplog: pytest.LogCaptureFixture
) -> None:
    outputs = _outputs(
        reviewer=[_review_json(approved=False), _review_json(approved=True)],
        judge=_verdict_json(approved=True),
    )
    client = _ScriptedClient(outputs)

    with caplog.at_level(logging.INFO, logger=CONTROLLER_LOGGER):
        result = _run_create(_paper_spec(), client, config)

    run_agent_lines = [
        json.loads(rec.getMessage())
        for rec in caplog.records
        if rec.name == CONTROLLER_LOGGER
        and json.loads(rec.getMessage()).get("event") == RUN_AGENT_EVENT
    ]
    # Every call — researcher, outline, each section, references, revisions,
    # reviewer, judge — logged exactly one run_agent line under the same run_id.
    assert len(run_agent_lines) == len(client.calls)
    assert {line["run_id"] for line in run_agent_lines} == {result.run_id}
    assert {line["stage"] for line in run_agent_lines} == {
        "researcher",
        "writer_outline",
        "writer_section",
        "writer_references",
        "writer_revision",
        "reviewer",
        "judge",
    }


def test_create_mode_verify_gate_overrides_model_self_report(config) -> None:
    """approved=True verdict with a fabricated quote is rejected by verify."""
    fabricated = "this exact sentence never appears anywhere in the draft"
    outputs = _outputs(
        reviewer=_review_json(approved=True),
        judge=_verdict_json(approved=True, quote_overrides={"grounding": fabricated}),
    )
    client = _ScriptedClient(outputs)

    result = _run_create(_spec(), client, config)

    # Model said approved; the code-side quote check must veto it.
    assert result.approved is False
    assert any("verbatim" in r.lower() for r in result.verdict.reasons)
    assert result.output_path.exists()


def test_create_mode_approves_on_clean_verdict(config) -> None:
    outputs = _outputs(
        reviewer=_review_json(approved=True), judge=_verdict_json(approved=True)
    )
    client = _ScriptedClient(outputs)

    result = _run_create(_spec(), client, config)

    assert result.approved is True
    assert result.judge_passes == 1
    assert client.stages.count("writer_revision") == 0
    assert result.output_path.exists()


def test_create_mode_reviewer_parse_failure_fails_safe(config) -> None:
    """Unparseable Reviewer output is treated as not-approved, not routed on."""
    outputs = _outputs(
        reviewer="sorry, I could not comply with the JSON format",
        judge=_verdict_json(approved=True),
    )
    client = _ScriptedClient(outputs)

    result = _run_create(_spec(), client, config)

    # Reviewer never approves -> the loop runs to the cap (proves no crash / no
    # routing on the raw text), and the run still completes.
    assert result.review_passes == config.max_review_passes
    assert result.review is not None and result.review.approved is False
    assert result.output_path.exists()


def test_review_mode_produces_report_without_writer(config) -> None:
    outputs = {
        "reviewer": _review_json(approved=True, feedback="solid draft"),
        "judge": _verdict_json(approved=True),
    }
    client = _ScriptedClient(outputs)

    result = asyncio.run(review_mode(DRAFT, _spec(), client, config, agents=_agents()))

    assert isinstance(result, ReviewResult)
    assert result.output_path.exists()
    assert result.output_path.name.startswith("review-report-")
    # No Writer (and no researcher) stage may run in review mode.
    assert not any(stage.startswith("writer") for stage in client.stages)
    assert "researcher" not in client.stages
    assert client.stages == ["reviewer", "judge"]
    assert result.approved is True


# --- Whole-paper generation: one Writer call per section -------------------


def test_create_mode_paper_drafts_one_call_per_section_then_references(
    config,
) -> None:
    """3-section paper outline -> 3 section calls + 1 references call, in order."""
    outputs = _outputs(
        reviewer=_review_json(approved=True), judge=_verdict_json(approved=True)
    )
    client = _ScriptedClient(outputs)

    result = _run_create(_paper_spec(), client, config)

    assert client.stages == [
        "researcher",
        "writer_outline",
        "writer_section",
        "writer_section",
        "writer_section",
        "writer_references",
        "reviewer",
        "judge",
    ]
    assert [s.heading for s in result.outline.sections] == SECTION_HEADINGS
    # The controller assembled '# title' + sections (in outline order) + refs.
    expected = [
        "# Paper Title",
        "## Introduction",
        "## Methodology",
        "## Results",
        "## References",
    ]
    assert _headings(result.draft) == expected
    for heading, body in zip(SECTION_HEADINGS, SECTION_BODIES, strict=True):
        assert f"## {heading}\n\n{body}" in result.draft
    assert result.draft.rstrip().endswith(f"## References\n\n{REFERENCES}")
    # The rendered .docx carries the same headings, in the same order.
    assert _docx_headings(result.output_path) == [h.lstrip("# ") for h in expected]
    assert result.approved is True


def test_create_mode_section_calls_get_outline_notes_and_written_sections(
    config,
) -> None:
    outputs = _outputs(
        reviewer=_review_json(approved=True), judge=_verdict_json(approved=True)
    )
    client = _ScriptedClient(outputs)

    _run_create(_paper_spec(), client, config)

    section_prompts = client.prompts("writer_section")
    assert len(section_prompts) == 3
    for index, prompt in enumerate(section_prompts):
        assert '"title": "Paper Title"' in prompt  # the spec JSON block
        assert RESEARCH_NOTES in prompt
        for number, heading in enumerate(SECTION_HEADINGS, 1):
            assert f"{number}. {heading} (about 1000 words)" in prompt  # full outline
        brief = _SECTION_BRIEF_RE.search(prompt)
        assert brief is not None
        assert brief.groups() == (SECTION_HEADINGS[index], str(index + 1), "3")
        # Already-written sections (and only those) are supplied.
        for written in range(3):
            assert (SECTION_BODIES[written] in prompt) is (written < index)
    # The references call sees the assembled body and the research notes.
    (references_prompt,) = client.prompts("writer_references")
    assert RESEARCH_NOTES in references_prompt
    assert all(body in references_prompt for body in SECTION_BODIES)
    assert "## Introduction" in references_prompt


def test_create_mode_controller_writes_plain_heading_lines(config) -> None:
    """Writer-supplied heading noise never reaches the section heading lines."""
    outputs = _outputs(
        reviewer=_review_json(approved=True),
        judge=_verdict_json(approved=True),
        outline=_outline_json(["## Introduction", "**Methodology**", "Results ##"]),
        sections=[
            # Repeats its own heading -> stripped, not duplicated.
            f"## Introduction\n\n{SECTION_BODIES[0]}",
            # Numbered/cased repeat + a stray top-level heading -> demoted to ###.
            f"### 2. METHODOLOGY\n\n{SECTION_BODIES[1]}\n\n## Stray Heading\n\nMore.",
            # A fence wrapping the whole body is removed; so is a bold repeat.
            f"```markdown\n**Results:**\n\n{SECTION_BODIES[2]}\n```",
        ],
        # A bare (non-#) "References" line repeating the heading is dropped.
        references=f"References\n\n{REFERENCES}",
    )
    client = _ScriptedClient(outputs)

    result = _run_create(_paper_spec(), client, config)

    assert [s.heading for s in result.outline.sections] == SECTION_HEADINGS
    assert _headings(result.draft) == [
        "# Paper Title",
        "## Introduction",
        "## Methodology",
        "### Stray Heading",
        "## Results",
        "## References",
    ]
    assert "```" not in result.draft
    # Each body starts right after its controller-written heading line.
    assert f"## Introduction\n\n{SECTION_BODIES[0]}" in result.draft
    assert f"## Methodology\n\n{SECTION_BODIES[1]}" in result.draft
    assert f"## Results\n\n{SECTION_BODIES[2]}" in result.draft
    assert "**Results" not in result.draft
    assert result.draft.rstrip().endswith(f"## References\n\n{REFERENCES}")
    assert result.approved is True


# --- Per-section revision -----------------------------------------------------


@pytest.mark.parametrize(("review_cap", "judge_cap"), [(2, 2), (3, 1), (1, 3)])
def test_create_mode_per_section_revision_respects_caps(
    config, review_cap: int, judge_cap: int
) -> None:
    """Each rejection = one Writer call per section; caps are never exceeded."""
    config = replace(config, max_review_passes=review_cap, max_judge_retries=judge_cap)
    outputs = _outputs(
        reviewer=_review_json(approved=False, feedback="Methodology: cite Doe."),
        judge=_verdict_json(approved=True, score_overrides={"grounding": 2}),
    )
    client = _ScriptedClient(outputs)

    result = _run_create(_paper_spec(), client, config)

    review_rounds = review_cap - 1
    judge_rounds = judge_cap - 1
    rounds = review_rounds + judge_rounds
    assert client.stages.count("reviewer") == review_cap
    assert client.stages.count("judge") == judge_cap
    # Drafted once; every later change is a per-section revision, never a
    # whole-document rewrite.
    assert client.stages.count("writer_section") == 3
    assert client.stages.count("writer_revision") == 3 * rounds
    assert client.stages.count("writer_references") == 1 + rounds
    assert "writer_draft" not in client.stages

    revision_prompts = client.prompts("writer_revision")
    revised = [_SECTION_BRIEF_RE.search(p).group(1) for p in revision_prompts]
    assert revised == SECTION_HEADINGS * rounds
    for index, prompt in enumerate(revision_prompts):
        # Each call carries the section's current body and the FULL feedback.
        current_body = prompt.split("Current body:\n\n", 1)[1]
        assert current_body.startswith(SECTION_BODIES[index % 3])
        if index < 3 * review_rounds:
            assert "Methodology: cite Doe." in prompt
        else:
            assert "Verdict not approved" in prompt
            assert "grounding: 2/5 (pass >= 4)" in prompt
    assert result.approved is False
    assert _headings(result.draft)[1:4] == [f"## {h}" for h in SECTION_HEADINGS]
    assert result.output_path.exists()


def test_create_mode_revision_reassembles_revised_sections_and_references(
    config,
) -> None:
    """Revised bodies + regenerated references are re-assembled in code."""

    def revise(prompt: str) -> str:
        heading = _SECTION_BRIEF_RE.search(prompt).group(1)
        return f"## {heading}\n\nRevised {heading} body."

    outputs = _outputs(
        reviewer=_review_json(approved=False, feedback="fix all"),
        judge=_verdict_json(approved=True),
        revisions=revise,
        references=["Old, A. (2020). First list.", "New, B. (2025). Second list."],
    )
    client = _ScriptedClient(outputs)
    # Two review passes -> exactly one revision round; one Judge pass, no more.
    config = replace(config, max_review_passes=2, max_judge_retries=1)

    result = _run_create(_paper_spec(), client, config)

    assert client.stages.count("writer_revision") == 3
    assert client.stages.count("writer_references") == 2
    assert _headings(result.draft) == [
        "# Paper Title",
        "## Introduction",
        "## Methodology",
        "## Results",
        "## References",
    ]
    for heading in SECTION_HEADINGS:
        assert f"## {heading}\n\nRevised {heading} body." in result.draft
    assert result.draft.rstrip().endswith(
        "## References\n\nNew, B. (2025). Second list."
    )
    assert "First list" not in result.draft
    # The Judge graded the re-assembled draft (whose quotes are now gone).
    assert result.approved is False
    assert client.prompts("judge")[0].count("Revised Results body.") == 1


# --- Required structure: outline retry, substitution, gate ------------------


@pytest.mark.parametrize("outline_retries", [0, 1, 2])
def test_create_mode_outline_ignoring_structure_is_retried_then_substituted(
    config, outline_retries: int
) -> None:
    spec = _paper_spec(
        structure=[
            {"heading": "Introduction", "guidance": "Motivate the study"},
            {"heading": "Methodology", "targetWords": 800},
            {"heading": "Conclusion", "guidance": "Summarise findings"},
        ]
    )
    config = replace(config, max_outline_retries=outline_retries)
    outputs = _outputs(
        reviewer=_review_json(approved=True),
        judge=_verdict_json(approved=True),
        outline=_outline_json(
            ["Introduction", "Background", "Results"],
            points={"Introduction": ["Writer intro point"]},
        ),
    )
    client = _ScriptedClient(outputs)

    result = _run_create(spec, client, config)

    outline_prompts = client.prompts("writer_outline")
    assert len(outline_prompts) == 1 + outline_retries
    assert "## Correction required" not in outline_prompts[0]
    for prompt in outline_prompts[1:]:
        # The mismatch is fed back, naming the required headings in order.
        assert "## Correction required" in prompt
        assert "1. Introduction\n2. Methodology\n3. Conclusion" in prompt
        assert "1. Introduction\n2. Background\n3. Results" in prompt
    # Still mismatched after the retries -> the controller substitutes.
    sections = result.outline.sections
    assert [s.heading for s in sections] == [
        "Introduction",
        "Methodology",
        "Conclusion",
    ]
    assert sections[0].points == ["Writer intro point"]  # Writer points kept
    assert sections[0].targetWords == 1000
    assert (sections[1].points, sections[1].targetWords) == ([], 800)
    assert (sections[2].points, sections[2].targetWords) == (
        ["Summarise findings"],
        6000 // 3,
    )
    assert _headings(result.draft) == [
        "# Paper Title",
        "## Introduction",
        "## Methodology",
        "## Conclusion",
        "## References",
    ]
    assert client.stages.count("writer_section") == 3
    intro_prompt = client.prompts("writer_section")[0]
    assert "Required guidance (from the spec): Motivate the study" in intro_prompt
    # The draft follows the mandated structure, so the structure gate passes.
    assert result.approved is True


def test_create_mode_outline_corrected_on_retry_is_used(config) -> None:
    spec = _paper_spec(structure=_structure("Introduction", "Methodology", "Results"))
    outputs = _outputs(
        reviewer=_review_json(approved=True),
        judge=_verdict_json(approved=True),
        outline=[
            _outline_json(["Introduction", "Results"]),
            _outline_json(
                ["1. Introduction", "2. METHODOLOGY", "3. Results"],
                points={"2. METHODOLOGY": ["Corrected methodology point"]},
            ),
        ],
    )
    client = _ScriptedClient(outputs)

    result = _run_create(spec, client, config)

    assert client.stages.count("writer_outline") == 2
    # Equal under the gate's normalization -> the corrected outline is used (its
    # points and word targets), headed with the spec's EXACT required headings
    # (feature 16: the normalization also ignores accents, so a Writer variant
    # must never replace the heading the spec mandates).
    sections = result.outline.sections
    assert [s.heading for s in sections] == ["Introduction", "Methodology", "Results"]
    assert sections[1].points == ["Corrected methodology point"]
    assert [s.targetWords for s in sections] == [1000, 1000, 1000]
    assert _headings(result.draft)[1:4] == [
        "## Introduction",
        "## Methodology",
        "## Results",
    ]
    assert result.approved is True


def test_create_mode_unparseable_outline_substitutes_required_structure(
    config,
) -> None:
    spec = _paper_spec(structure=_structure("Introduction", "Methodology", "Results"))
    outputs = _outputs(
        reviewer=_review_json(approved=True),
        judge=_verdict_json(approved=True),
        outline="Here is my outline: Introduction, then Methodology.",
    )
    client = _ScriptedClient(outputs)

    result = _run_create(spec, client, config)

    # Bounded parse retry only (no structure retries without a parsed outline).
    assert client.stages.count("writer_outline") == 1 + DEFAULT_MAX_PARSE_RETRIES
    assert [s.heading for s in result.outline.sections] == SECTION_HEADINGS
    assert [s.targetWords for s in result.outline.sections] == [2000, 2000, 2000]
    assert client.stages.count("writer_section") == 3
    assert result.approved is True


def test_create_mode_unparseable_outline_without_structure_falls_back(
    config,
) -> None:
    outputs = _outputs(
        reviewer=_review_json(approved=True),
        judge=_verdict_json(approved=True),
        outline="not json at all",
        sections=["\n\n".join(SECTION_BODIES)],
    )
    client = _ScriptedClient(outputs)

    result = _run_create(_spec(), client, config)

    assert client.stages.count("writer_outline") == 1 + DEFAULT_MAX_PARSE_RETRIES
    assert client.stages.count("writer_section") == 1
    # The chapter title becomes the single section; the run still completes.
    assert _headings(result.draft) == [
        "# Test Chapter",
        "## Introduction",
        "## References",
    ]
    assert result.approved is True
    assert result.output_path.exists()


@pytest.mark.parametrize("reference_heading", ["References", "Bibliography"])
def test_create_mode_required_reference_section_is_filled_by_references_call(
    config, reference_heading: str
) -> None:
    spec = _paper_spec(
        structure=_structure("Introduction", "Discussion", reference_heading)
    )
    outputs = _outputs(
        reviewer=_review_json(approved=True),
        judge=_verdict_json(approved=True),
        outline=_outline_json(["Introduction", "Discussion", reference_heading]),
        sections=[SECTION_BODIES[0], f"{SECTION_BODIES[1]}\n\n{SECTION_BODIES[2]}"],
    )
    client = _ScriptedClient(outputs)

    result = _run_create(spec, client, config)

    # The reference section is never drafted as a body section.
    assert client.stages.count("writer_section") == 2
    assert client.stages.count("writer_references") == 1
    assert _headings(result.draft) == [
        "# Paper Title",
        "## Introduction",
        "## Discussion",
        f"## {reference_heading}",
    ]
    assert result.draft.rstrip().endswith(f"## {reference_heading}\n\n{REFERENCES}")
    assert result.approved is True


def test_verified_verdict_voids_draft_missing_required_heading() -> None:
    """Quote-valid, above-threshold verdict + missing required heading -> void."""
    spec = _paper_spec(structure=_structure("Introduction", "Conclusion"))
    raw = Verdict.model_validate_json(_verdict_json(approved=True))

    voided = _verified_verdict(raw, DRAFT, spec)

    assert voided.approved is False
    assert voided.reasons[0] == "ok"
    assert len(voided.reasons) == 2
    assert "'Conclusion'" in voided.reasons[1] and "missing" in voided.reasons[1]
    # Same verdict, draft with every required heading -> both gates pass.
    complete = _verified_verdict(raw, DRAFT + "\n## Conclusion\n\nDone.\n", spec)
    assert complete.approved is True
    assert complete.reasons == ["ok"]


def test_verified_verdict_unparsed_judge_output_is_not_approved() -> None:
    verdict = _verified_verdict(None, DRAFT, _paper_spec())

    assert verdict.approved is False
    assert verdict.perCriterionScores == []
    assert "could not be parsed" in verdict.reasons[0]


def test_review_mode_voids_verdict_when_required_heading_missing(config) -> None:
    spec = _paper_spec(structure=_structure("Introduction", "Conclusion"))
    outputs = {
        "reviewer": _review_json(approved=True, feedback="solid draft"),
        "judge": _verdict_json(approved=True),
    }
    client = _ScriptedClient(outputs)

    result = asyncio.run(review_mode(DRAFT, spec, client, config, agents=_agents()))

    assert client.stages == ["reviewer", "judge"]
    assert result.approved is False
    assert any(
        "'Conclusion'" in reason and "missing" in reason
        for reason in result.verdict.reasons
    )
    # Both gates were told the required structure.
    for prompt in client.prompts("reviewer") + client.prompts("judge"):
        assert "1. Introduction\n2. Conclusion" in prompt
    assert result.output_path.exists()


# --- Prompts: rules / structure / context and docType wording ---------------


def test_create_mode_rules_structure_context_reach_writer_reviewer_judge(
    config,
) -> None:
    spec = _paper_spec(
        structure=_structure(*SECTION_HEADINGS),
        rules=["Use British spelling throughout", "Never write in first person"],
        context="The committee prefers concise prose.",
    )
    outputs = _outputs(
        reviewer=[_review_json(approved=False), _review_json(approved=True)],
        judge=_verdict_json(approved=True),
    )
    client = _ScriptedClient(outputs)

    _run_create(spec, client, config)

    checked = Counter()
    for stage, prompt in client.calls:
        if stage == "researcher":
            assert "Use British spelling throughout" in prompt  # spec JSON block
            continue
        checked[stage] += 1
        assert "MUST obey every rule below" in prompt, stage
        assert "1. Use British spelling throughout" in prompt, stage
        assert "2. Never write in first person" in prompt, stage
        assert "Required sections (exactly these headings, in this order)" in prompt
        assert "1. Introduction\n2. Methodology\n3. Results" in prompt, stage
        assert "The committee prefers concise prose." in prompt, stage
    assert set(checked) == {
        "writer_outline",
        "writer_section",
        "writer_references",
        "writer_revision",
        "reviewer",
        "judge",
    }


@pytest.mark.parametrize(
    ("spec", "expected", "forbidden"),
    [
        (
            _paper_spec(),
            'the complete paper "Paper Title" (the whole document',
            "thesis chapter",
        ),
        (
            _spec(),
            'one thesis chapter, Chapter 1 "Introduction" of "Test Chapter"',
            "complete paper",
        ),
    ],
)
def test_create_mode_prompt_wording_follows_doc_type(
    config, spec: DocSpec, expected: str, forbidden: str
) -> None:
    outputs = _outputs(
        reviewer=_review_json(approved=True), judge=_verdict_json(approved=True)
    )
    client = _ScriptedClient(outputs)

    _run_create(spec, client, config)

    for stage, prompt in client.calls:
        assert expected in prompt, stage
        assert forbidden not in prompt, stage


def test_create_mode_thesis_chapter_without_structure_has_no_obligations_block(
    config,
) -> None:
    outputs = _outputs(
        reviewer=_review_json(approved=True), judge=_verdict_json(approved=True)
    )
    client = _ScriptedClient(outputs)

    _run_create(_spec(), client, config)

    assert not any("## Rules and required structure" in p for _, p in client.calls)


# --- Configured references heading (config tunable tests: test_config.py) -----


def test_create_mode_uses_configured_references_heading(config) -> None:
    config = replace(config, references_heading="Referencias")
    outputs = _outputs(
        reviewer=_review_json(approved=True),
        judge=_verdict_json(approved=True),
        references=f"## Referencias\n\n{REFERENCES}",
    )
    client = _ScriptedClient(outputs)

    result = _run_create(_paper_spec(), client, config)

    assert _headings(result.draft)[-1] == "## Referencias"
    assert result.draft.count("Referencias") == 1
    assert result.draft.rstrip().endswith(f"## Referencias\n\n{REFERENCES}")


# --- Feature 16: multilingual reference section, exactly one list -----------

#: Two section bodies carrying every verdict quote (for 2-section documents).
TWO_BODIES = [SECTION_BODIES[0], f"{SECTION_BODIES[1]}\n\n{SECTION_BODIES[2]}"]
ES_STRUCTURE = ["Introducción", "Metodología", "Referencias"]
BODY_BY_HEADING = dict(zip(SECTION_HEADINGS, SECTION_BODIES, strict=True))


def _brief_heading(prompt: str) -> str:
    match = _SECTION_BRIEF_RE.search(prompt)
    assert match is not None
    return match.group(1)


def _briefs(client: _ScriptedClient, stage: str) -> list[str]:
    return [_brief_heading(prompt) for prompt in client.prompts(stage)]


def _approving(**overrides: Scripted) -> dict[str, Scripted]:
    return _outputs(
        reviewer=_review_json(approved=True),
        judge=_verdict_json(approved=True),
        **overrides,
    )


@pytest.mark.parametrize("doc_type", ["paper", "thesis-chapter"])
def test_create_mode_spanish_structure_referencias_filled_by_references_call(
    config, doc_type: str
) -> None:
    """[Introducción, Metodología, Referencias] -> 2 section calls + 1 references."""
    chapter = {"number": 2, "title": "Marco metodológico"}
    spec = _paper_spec(
        docType=doc_type,
        language="es-PE",
        structure=_structure(*ES_STRUCTURE),
        chapter=chapter if doc_type == "thesis-chapter" else None,
    )
    client = _ScriptedClient(
        _approving(
            outline=_outline_json(ES_STRUCTURE),
            sections=TWO_BODIES,
            # A Writer that opens with its own (Spanish) heading: dropped.
            references=f"## Referencias bibliográficas\n\n{REFERENCES}",
        )
    )

    result = _run_create(spec, client, config)

    assert client.stages == [
        "researcher",
        "writer_outline",
        "writer_section",
        "writer_section",
        "writer_references",
        "reviewer",
        "judge",
    ]
    # "Referencias" is never drafted as a body section.
    assert _briefs(client, "writer_section") == ["Introducción", "Metodología"]
    assert (
        'the controller adds the "Referencias" heading'
        in (client.prompts("writer_references")[0])
    )
    expected = ["Paper Title", *ES_STRUCTURE]
    assert _headings(result.draft) == [
        "# Paper Title",
        "## Introducción",
        "## Metodología",
        "## Referencias",
    ]
    # Exactly one reference list: under the required heading, at its position.
    assert result.draft.count(REFERENCES) == 1
    assert "## References" not in result.draft
    assert result.draft.rstrip().endswith(f"## Referencias\n\n{REFERENCES}")
    assert _docx_headings(result.output_path) == expected
    structure_only = verify_required_structure(
        Verdict(approved=True, perCriterionScores=[], reasons=[]), result.draft, spec
    )
    assert (structure_only.approved, structure_only.reasons) == (True, [])
    assert result.approved is True


@pytest.mark.parametrize(
    "reference_heading",
    [
        "Referencias bibliográficas",
        "BIBLIOGRAFÍA",
        "Bibliografia",
        "Obras citadas",
        "Works Cited",
        "Reference List",
        "Referências",
        "VI. Referencias bibliográficas",
        "5) REFERENCIAS:",
    ],
)
def test_create_mode_recognizes_multilingual_reference_section(
    config, reference_heading: str
) -> None:
    structure = ["Introducción", "Metodología", reference_heading]
    spec = _paper_spec(language="es", structure=_structure(*structure))
    client = _ScriptedClient(
        _approving(outline=_outline_json(structure), sections=TWO_BODIES)
    )

    result = _run_create(spec, client, config)

    assert client.stages.count("writer_section") == 2
    assert client.stages.count("writer_references") == 1
    assert _briefs(client, "writer_section") == ["Introducción", "Metodología"]
    assert _headings(result.draft) == [
        "# Paper Title",
        "## Introducción",
        "## Metodología",
        f"## {reference_heading}",
    ]
    assert result.draft.count(REFERENCES) == 1
    assert result.draft.rstrip().endswith(f"## {reference_heading}\n\n{REFERENCES}")
    assert result.approved is True


def test_create_mode_writer_heading_variants_get_the_exact_required_headings(
    config,
) -> None:
    """Case/accent/numbering variants match, but the spec's text is written."""
    structure = ["Introducción", "Metodología", "Referencias bibliográficas"]
    spec = _paper_spec(language="es-PE", structure=_structure(*structure))
    client = _ScriptedClient(
        _approving(
            outline=_outline_json(
                ["1. INTRODUCCION", "Metodologia", "referencias bibliograficas"],
                points={"Metodologia": ["Diseño cuasi-experimental"]},
            ),
            sections=TWO_BODIES,
        )
    )

    result = _run_create(spec, client, config)

    assert client.stages.count("writer_outline") == 1  # matched: no retry
    assert [s.heading for s in result.outline.sections] == structure
    assert result.outline.sections[1].points == ["Diseño cuasi-experimental"]
    assert client.stages.count("writer_section") == 2
    assert _headings(result.draft)[1:] == [f"## {h}" for h in structure]
    assert result.approved is True


def test_create_mode_substituted_spanish_structure_keeps_reference_slot(
    config,
) -> None:
    """Unparseable outline -> required headings substituted -> same routing."""
    spec = _paper_spec(language="es-PE", structure=_structure(*ES_STRUCTURE))
    client = _ScriptedClient(_approving(outline="no es JSON", sections=TWO_BODIES))

    result = _run_create(spec, client, config)

    assert client.stages.count("writer_outline") == 1 + DEFAULT_MAX_PARSE_RETRIES
    assert [s.heading for s in result.outline.sections] == ES_STRUCTURE
    assert _briefs(client, "writer_section") == ["Introducción", "Metodología"]
    assert client.stages.count("writer_references") == 1
    assert _headings(result.draft)[1:] == [f"## {h}" for h in ES_STRUCTURE]
    assert result.draft.count(REFERENCES) == 1
    assert result.approved is True


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("es", "Referencias"),
        ("es-PE", "Referencias"),
        ("ES_pe", "Referencias"),
        ("Spanish", "Referencias"),
        ("español", "Referencias"),
        ("esp", "Referencias"),
        ("ESP-pe", "Referencias"),
        ("Español (Perú)", "Referencias"),
        ("castellano", "Referencias"),
        ("en", "References"),
        ("en-GB", "References"),
        ("English", "References"),
        ("Estonian", "References"),
        ("pt-BR", "References"),
    ],
)
def test_create_mode_appended_reference_heading_follows_language(
    config, language: str, expected: str
) -> None:
    client = _ScriptedClient(_approving())

    result = _run_create(_paper_spec(language=language), client, config)

    assert _headings(result.draft) == [
        "# Paper Title",
        "## Introduction",
        "## Methodology",
        "## Results",
        f"## {expected}",
    ]
    assert result.draft.rstrip().endswith(f"## {expected}\n\n{REFERENCES}")
    assert (
        f'the controller adds the "{expected}" heading'
        in (client.prompts("writer_references")[0])
    )


@pytest.mark.parametrize("language", ["es-PE", "en"])
def test_create_mode_explicit_references_heading_env_wins(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, language: str
) -> None:
    monkeypatch.setenv("REFERENCES_HEADING", "Bibliografía consultada")
    config = replace(load_config(), output_dir=tmp_path, trace_dir=None)
    assert config.references_heading == "Bibliografía consultada"
    client = _ScriptedClient(_approving())

    result = _run_create(_paper_spec(language=language), client, config)

    assert _headings(result.draft)[-1] == "## Bibliografía consultada"
    assert "## Referencias" not in result.draft
    assert "## References" not in result.draft
    assert result.draft.count(REFERENCES) == 1


def test_create_mode_required_reference_section_beats_env_heading(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The env heading applies to an APPENDED list, not a required section."""
    monkeypatch.setenv("REFERENCES_HEADING", "Bib")
    config = replace(load_config(), output_dir=tmp_path, trace_dir=None)
    spec = _paper_spec(language="es", structure=_structure(*ES_STRUCTURE))
    client = _ScriptedClient(
        _approving(outline=_outline_json(ES_STRUCTURE), sections=TWO_BODIES)
    )

    result = _run_create(spec, client, config)

    assert client.stages.count("writer_section") == 2
    assert _headings(result.draft)[-1] == "## Referencias"
    assert "## Bib" not in result.draft
    assert result.approved is True


def test_create_mode_free_outline_keeps_a_single_reference_section(config) -> None:
    """No structure: a Writer outline listing two reference sections keeps one."""
    client = _ScriptedClient(
        _approving(
            outline=_outline_json(
                ["Introduction", "Discussion", "References", "Bibliografía"]
            ),
            sections=TWO_BODIES,
        )
    )

    result = _run_create(_paper_spec(), client, config)

    assert [s.heading for s in result.outline.sections] == [
        "Introduction",
        "Discussion",
        "References",
    ]
    assert client.stages.count("writer_section") == 2
    assert client.stages.count("writer_references") == 1
    assert _headings(result.draft) == [
        "# Paper Title",
        "## Introduction",
        "## Discussion",
        "## References",
    ]
    assert result.draft.count(REFERENCES) == 1


def test_create_mode_free_outline_reference_section_follows_spanish_language(
    config,
) -> None:
    """Required change 1(a): the Writer's 'References' becomes 'Referencias'."""
    client = _ScriptedClient(
        _approving(
            outline=_outline_json(
                ["Introducción", "Discusión", "References"],
                points={"References": ["APA 7 list of cited works"]},
            ),
            sections=TWO_BODIES,
        )
    )

    result = _run_create(_paper_spec(language="es-PE"), client, config)

    assert client.stages.count("writer_section") == 2
    assert client.stages.count("writer_references") == 1
    assert _briefs(client, "writer_section") == ["Introducción", "Discusión"]
    assert _headings(result.draft) == [
        "# Paper Title",
        "## Introducción",
        "## Discusión",
        "## Referencias",
    ]
    assert "## References" not in result.draft
    assert result.draft.count(REFERENCES) == 1
    assert result.draft.rstrip().endswith(f"## Referencias\n\n{REFERENCES}")
    # Re-headed, not re-planned: the Writer's points and word target are kept.
    reference = result.outline.sections[-1]
    assert (reference.heading, reference.points, reference.targetWords) == (
        "Referencias",
        ["APA 7 list of cited works"],
        1000,
    )
    assert (
        'the controller adds the "Referencias" heading'
        in (client.prompts("writer_references")[0])
    )


def test_create_mode_free_outline_reference_section_takes_explicit_env_heading(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Required change 1(b): an explicit REFERENCES_HEADING beats the Writer's."""
    monkeypatch.setenv("REFERENCES_HEADING", "Bib")
    config = replace(load_config(), output_dir=tmp_path, trace_dir=None)
    client = _ScriptedClient(
        _approving(
            outline=_outline_json(["Introduction", "Discussion", "Bibliography"]),
            sections=TWO_BODIES,
        )
    )

    result = _run_create(_paper_spec(language="es-PE"), client, config)

    assert client.stages.count("writer_section") == 2
    assert client.stages.count("writer_references") == 1
    assert _headings(result.draft)[-1] == "## Bib"
    assert "## Bibliography" not in result.draft
    assert "## Referencias" not in result.draft
    assert result.draft.count(REFERENCES) == 1
    assert result.draft.rstrip().endswith(f"## Bib\n\n{REFERENCES}")


def test_create_mode_free_outline_reference_section_moves_to_the_end(
    config,
) -> None:
    """A Writer-planned mid-document reference section is re-headed and moved last."""
    client = _ScriptedClient(
        _approving(
            outline=_outline_json(["Introduction", "Referencias", "Discussion"]),
            sections=TWO_BODIES,
        )
    )

    result = _run_create(_paper_spec(language="en"), client, config)

    assert [s.heading for s in result.outline.sections] == [
        "Introduction",
        "Discussion",
        "References",
    ]
    assert _briefs(client, "writer_section") == ["Introduction", "Discussion"]
    assert _headings(result.draft) == [
        "# Paper Title",
        "## Introduction",
        "## Discussion",
        "## References",
    ]
    assert "## Referencias" not in result.draft
    assert result.draft.rstrip().endswith(f"## References\n\n{REFERENCES}")


# --- Feature 16: plain required headings --------------------------------------


def test_create_mode_required_headings_with_markdown_noise_are_written_plain(
    config,
) -> None:
    spec = _paper_spec(
        structure=_structure("**Methods**", "## Results", "### _Discussion_ ###")
    )
    assert [s.heading for s in spec.structure] == ["Methods", "Results", "Discussion"]
    client = _ScriptedClient(
        _approving(outline=_outline_json(["Methods", "Results", "Discussion"]))
    )

    result = _run_create(spec, client, config)

    # Plain on both sides: the first outline matches, no wasted retries.
    assert client.stages.count("writer_outline") == 1
    assert _headings(result.draft) == [
        "# Paper Title",
        "## Methods",
        "## Results",
        "## Discussion",
        "## References",
    ]
    assert "## **" not in result.draft
    assert "## ##" not in result.draft
    assert _docx_headings(result.output_path) == [
        "Paper Title",
        "Methods",
        "Results",
        "Discussion",
        "References",
    ]
    assert result.approved is True


# --- Feature 16: empty section bodies are re-requested (bounded) -------------


@pytest.mark.parametrize(
    "empty", ["", "   \n\t", "## Methodology", "**Methodology:**\n\n"]
)
def test_create_mode_empty_section_body_is_re_requested_once(
    config, empty: str
) -> None:
    def section(prompt: str) -> str:
        heading = _brief_heading(prompt)
        if heading == "Methodology" and "contained no body text" not in prompt:
            return empty
        return BODY_BY_HEADING[heading]

    client = _ScriptedClient(_approving(sections=section))

    result = _run_create(_paper_spec(), client, config)

    prompts = client.prompts("writer_section")
    assert _briefs(client, "writer_section") == [
        "Introduction",
        "Methodology",
        "Methodology",
        "Results",
    ]
    # Exactly one re-request: the same prompt plus a correction.
    assert "## Correction required" not in prompts[1]
    assert prompts[2].startswith(prompts[1])
    assert "contained no body text" in prompts[2]
    assert f"## Methodology\n\n{SECTION_BODIES[1]}" in result.draft
    # The review/judge loops are unaffected.
    assert client.stages.count("reviewer") == 1
    assert client.stages.count("judge") == 1
    assert client.stages.count("writer_revision") == 0
    assert result.approved is True


@pytest.mark.parametrize("cap", [0, 1, 2])
def test_create_mode_empty_section_retries_are_bounded(config, cap: int) -> None:
    config = replace(
        config, max_empty_section_retries=cap, max_review_passes=1, max_judge_retries=1
    )

    def section(prompt: str) -> str:
        heading = _brief_heading(prompt)
        return "" if heading == "Methodology" else BODY_BY_HEADING[heading]

    client = _ScriptedClient(_approving(sections=section))

    result = _run_create(_paper_spec(), client, config)

    assert _briefs(client, "writer_section") == [
        "Introduction",
        *["Methodology"] * (1 + cap),
        "Results",
    ]
    # Still empty after the cap: accepted as a bare section; the run completes.
    assert "## Methodology\n\n## Results" in result.draft
    assert client.stages.count("reviewer") == 1
    assert client.stages.count("judge") == 1
    assert client.stages.count("writer_revision") == 0
    assert result.approved is False  # the gates judge the bare section
    assert result.output_path.exists()


def test_create_mode_empty_revision_is_re_requested_once(config) -> None:
    config = replace(config, max_review_passes=2, max_judge_retries=1)

    def revise(prompt: str) -> str:
        heading = _brief_heading(prompt)
        if heading == "Results" and "contained no body text" not in prompt:
            return "  "
        return f"{BODY_BY_HEADING[heading]}\n\nRevised {heading}."

    client = _ScriptedClient(
        _outputs(
            reviewer=[_review_json(approved=False), _review_json(approved=True)],
            judge=_verdict_json(approved=True),
            revisions=revise,
        )
    )

    result = _run_create(_paper_spec(), client, config)

    assert _briefs(client, "writer_revision") == [
        "Introduction",
        "Methodology",
        "Results",
        "Results",
    ]
    assert "contained no body text" in client.prompts("writer_revision")[3]
    for heading in SECTION_HEADINGS:
        assert f"Revised {heading}." in result.draft
    assert client.stages.count("reviewer") == 2
    assert client.stages.count("judge") == 1
    assert client.stages.count("writer_references") == 2
    assert result.approved is True


def test_create_mode_persistently_empty_revision_keeps_current_body(config) -> None:
    config = replace(config, max_review_passes=2, max_judge_retries=1)

    def revise(prompt: str) -> str:
        heading = _brief_heading(prompt)
        if heading == "Results":
            return ""
        return f"{BODY_BY_HEADING[heading]}\n\nRevised {heading}."

    client = _ScriptedClient(
        _outputs(
            reviewer=[_review_json(approved=False), _review_json(approved=True)],
            judge=_verdict_json(approved=True),
            revisions=revise,
        )
    )

    result = _run_create(_paper_spec(), client, config)

    assert _briefs(client, "writer_revision") == [
        "Introduction",
        "Methodology",
        "Results",
        "Results",
    ]
    # An empty answer never erases a section: the current body is kept.
    assert f"## Results\n\n{SECTION_BODIES[2]}" in result.draft
    assert "Revised Introduction." in result.draft
    assert "Revised Results." not in result.draft
    assert result.approved is True


# --- Feature 16: paper fallback heading, public normalize_heading -------------


@pytest.mark.parametrize("chapter", [None, {"number": 0, "title": "Whole Paper"}])
def test_create_mode_paper_fallback_section_heading_is_not_the_title(
    config, chapter: dict[str, object] | None
) -> None:
    client = _ScriptedClient(
        _approving(outline="not json at all", sections=["\n\n".join(SECTION_BODIES)])
    )

    result = _run_create(_paper_spec(chapter=chapter), client, config)

    assert client.stages.count("writer_outline") == 1 + DEFAULT_MAX_PARSE_RETRIES
    assert client.stages.count("writer_section") == 1
    assert FALLBACK_SECTION_HEADING == "Main text"
    assert [s.heading for s in result.outline.sections] == [FALLBACK_SECTION_HEADING]
    assert _headings(result.draft) == [
        "# Paper Title",
        "## Main text",
        "## References",
    ]
    assert "## Paper Title" not in result.draft
    assert result.approved is True


def test_controller_uses_the_public_normalize_heading() -> None:
    assert controller.normalize_heading is verify.normalize_heading
    assert not hasattr(controller, "_normalize_heading")
    # The private name survives in verify only as an alias of the public one.
    assert verify._normalize_heading is verify.normalize_heading


# --- Feature 17: public JSON extractor ----------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"approved": true, "feedback": "ok"}', {"approved": True, "feedback": "ok"}),
        (
            'Here it is:\n```json\n{"sections": [{"heading": "Intro"}]}\n```\nDone.',
            {"sections": [{"heading": "Intro"}]},
        ),
    ],
)
def test_extract_json_object_returns_the_object_in_agent_text(
    text: str, expected: dict[str, object]
) -> None:
    assert controller.extract_json_object(text) == expected


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("no json here", ValueError),
        ("[1, 2, 3]", ValueError),
        ("} {", ValueError),
        ("{not json}", json.JSONDecodeError),
    ],
)
def test_extract_json_object_rejects_text_without_a_json_object(
    text: str, error: type[Exception]
) -> None:
    with pytest.raises(error):
        controller.extract_json_object(text)


def test_json_extractor_is_public_and_intake_imports_the_public_name() -> None:
    # The private name survives in the controller only as an alias.
    assert controller._extract_json_object is controller.extract_json_object
    assert intake.extract_json_object is controller.extract_json_object
    assert not hasattr(intake, "_extract_json_object")


def test_core_modules_import_no_private_name_from_another_module() -> None:
    core_dir = Path(controller.__file__).parent
    modules = sorted(core_dir.glob("*.py"))
    assert {"controller.py", "intake.py", "verify.py"} <= {m.name for m in modules}
    private = [
        f"{module.name}: {node.module}.{alias.name}"
        for module in modules
        for node in ast.walk(ast.parse(module.read_text(encoding="utf-8")))
        if isinstance(node, ast.ImportFrom) and node.module != "__future__"
        for alias in node.names
        if alias.name.startswith("_")
    ]
    assert private == []


# --- Feature 17: Roman-numbered headings in the outline comparison ------------

ONE_BODY = ["\n\n".join(SECTION_BODIES)]


@pytest.mark.parametrize(
    ("required", "writer"),
    [
        # Un-numbered spec, a Writer that numbers Peruvian-style.
        (
            ["Introducción", "Metodología", "Referencias bibliográficas"],
            ["I. INTRODUCCIÓN", "II. METODOLOGÍA", "VI. REFERENCIAS BIBLIOGRÁFICAS"],
        ),
        # Roman-numbered spec, a Writer that leaves the numbers out.
        (
            ["I. Introducción", "II. Metodología", "III. Referencias bibliográficas"],
            ["Introducción", "Metodología", "Referencias bibliográficas"],
        ),
        # The dot-dash numbering, Roman and Arabic.
        (
            ["Introducción", "Metodología", "Referencias bibliográficas"],
            ["I.- INTRODUCCIÓN", "2.- Metodología", "VI.- REFERENCIAS BIBLIOGRÁFICAS"],
        ),
    ],
)
def test_create_mode_roman_numbered_outline_matches_required_structure(
    config, required: list[str], writer: list[str]
) -> None:
    spec = _paper_spec(language="es-PE", structure=_structure(*required))
    client = _ScriptedClient(
        _approving(outline=_outline_json(writer), sections=TWO_BODIES)
    )

    result = _run_create(spec, client, config)

    assert client.stages.count("writer_outline") == 1  # matched: no retry
    assert [s.heading for s in result.outline.sections] == required
    assert client.stages.count("writer_section") == 2
    assert client.stages.count("writer_references") == 1
    # The spec's exact headings are written, numbered or not.
    assert _headings(result.draft) == ["# Paper Title", *(f"## {h}" for h in required)]
    assert result.draft.count(REFERENCES) == 1
    assert result.approved is True


def test_verified_verdict_accepts_roman_numbered_draft_headings() -> None:
    """Review mode: a human document numbered I., VI. is not 'missing' sections."""
    draft = (
        "## I. INTRODUCCIÓN\n\n"
        + DRAFT
        + "\n## VI. REFERENCIAS BIBLIOGRÁFICAS\n\nDoe, J. (2024). A source.\n"
    )
    raw = Verdict.model_validate_json(_verdict_json(approved=True))

    passed = _verified_verdict(
        raw,
        draft,
        _paper_spec(structure=_structure("Introducción", "Referencias bibliográficas")),
    )

    assert passed.approved is True
    assert passed.reasons == ["ok"]

    # A required section the document does not have is still reported.
    voided = _verified_verdict(
        raw,
        draft,
        _paper_spec(
            structure=_structure(
                "Introducción", "Metodología", "Referencias bibliográficas"
            )
        ),
    )

    assert voided.approved is False
    assert voided.reasons == [
        "ok",
        "Verdict voided: required section heading 'Metodología' is missing "
        "from the draft (expected as a #, ## or ### Markdown heading).",
    ]


def test_create_mode_roman_numbered_heading_repeated_in_a_body_is_dropped(
    config,
) -> None:
    """The shared rule also decides what repeats a section's own heading."""
    spec = _paper_spec(
        language="es", structure=_structure("Introducción", "Metodología")
    )
    client = _ScriptedClient(
        _approving(
            outline=_outline_json(["Introducción", "Metodología"]),
            sections=[
                f"## I. INTRODUCCIÓN\n\n{TWO_BODIES[0]}",
                f"II) Metodología\n\n{TWO_BODIES[1]}",
            ],
        )
    )

    result = _run_create(spec, client, config)

    assert client.stages.count("writer_section") == 2  # bodies not empty
    assert _headings(result.draft) == [
        "# Paper Title",
        "## Introducción",
        "## Metodología",
        "## Referencias",
    ]
    assert "INTRODUCCIÓN" not in result.draft
    assert "II) Metodología" not in result.draft
    assert result.draft.count(TWO_BODIES[0]) == 1
    assert result.draft.count(TWO_BODIES[1]) == 1
    assert result.approved is True


@pytest.mark.parametrize(
    "reference_heading",
    [
        "VI: Referencias",
        "VI - REFERENCIAS BIBLIOGRÁFICAS",
        "VI.- Referencias",
        "6.- REFERENCIAS BIBLIOGRÁFICAS",
    ],
)
def test_create_mode_roman_numbered_reference_section_is_the_reference_slot(
    config, reference_heading: str
) -> None:
    """A required reference section numbered with ':', a dash or '.-' is one list."""
    structure = ["Introducción", "Metodología", reference_heading]
    spec = _paper_spec(language="es", structure=_structure(*structure))
    client = _ScriptedClient(
        _approving(outline=_outline_json(structure), sections=TWO_BODIES)
    )

    result = _run_create(spec, client, config)

    assert client.stages.count("writer_outline") == 1
    assert client.stages.count("writer_section") == 2  # never drafted as a body
    assert client.stages.count("writer_references") == 1
    assert _headings(result.draft) == ["# Paper Title", *(f"## {h}" for h in structure)]
    assert result.draft.count(REFERENCES) == 1
    assert result.draft.rstrip().endswith(f"## {reference_heading}\n\n{REFERENCES}")
    assert result.approved is True


# --- Feature 17: reference-list names are equivalent at the reference slot ----


def test_create_mode_reference_alias_in_outline_matches_required_reference_slot(
    config,
) -> None:
    """Outline [Introducción, References] vs required [Introducción, Referencias]."""
    structure = ["Introducción", "Referencias"]
    spec = _paper_spec(language="es-PE", structure=_structure(*structure))
    client = _ScriptedClient(
        _approving(
            outline=_outline_json(
                ["Introducción", "References"],
                points={"References": ["APA 7 list of cited works"]},
            ),
            sections=ONE_BODY,
        )
    )

    result = _run_create(spec, client, config)

    # Accepted on the FIRST outline call: exactly one, and no correction sent.
    assert client.stages == [
        "researcher",
        "writer_outline",
        "writer_section",
        "writer_references",
        "reviewer",
        "judge",
    ]
    assert "## Correction required" not in client.prompts("writer_outline")[0]
    # Re-headed with the spec's exact heading; the Writer's points are kept.
    assert [s.heading for s in result.outline.sections] == structure
    assert result.outline.sections[1].points == ["APA 7 list of cited works"]
    assert _briefs(client, "writer_section") == ["Introducción"]
    assert (
        'the controller adds the "Referencias" heading'
        in (client.prompts("writer_references")[0])
    )
    assert _headings(result.draft) == [
        "# Paper Title",
        "## Introducción",
        "## Referencias",
    ]
    assert "## References" not in result.draft
    assert result.draft.count(REFERENCES) == 1
    assert result.draft.rstrip().endswith(f"## Referencias\n\n{REFERENCES}")
    assert _docx_headings(result.output_path) == ["Paper Title", *structure]
    assert result.approved is True


@pytest.mark.parametrize(
    ("required", "writer"),
    [
        ("Referencias bibliográficas", "Bibliography"),
        ("Referencias", "Bibliografía"),
        ("References", "Referencias"),
        ("Bibliografía", "5) REFERENCIAS:"),
        ("VI. Referencias bibliográficas", "Works Cited"),
    ],
)
def test_create_mode_any_reference_alias_matches_the_required_reference_slot(
    config, required: str, writer: str
) -> None:
    structure = ["Introducción", "Metodología", required]
    spec = _paper_spec(language="es", structure=_structure(*structure))
    client = _ScriptedClient(
        _approving(
            outline=_outline_json(["Introducción", "Metodología", writer]),
            sections=TWO_BODIES,
        )
    )

    result = _run_create(spec, client, config)

    assert client.stages.count("writer_outline") == 1
    assert client.stages.count("writer_section") == 2
    assert client.stages.count("writer_references") == 1
    assert _headings(result.draft) == ["# Paper Title", *(f"## {h}" for h in structure)]
    assert result.draft.rstrip().endswith(f"## {required}\n\n{REFERENCES}")
    assert result.draft.count(REFERENCES) == 1
    assert result.approved is True


def test_create_mode_explicit_references_heading_counts_as_a_reference_alias(
    config,
) -> None:
    """The effective REFERENCES_HEADING is a recognized name at the slot too."""
    config = replace(config, references_heading="Fuentes")
    structure = ["Introducción", "Referencias"]
    spec = _paper_spec(language="es", structure=_structure(*structure))
    client = _ScriptedClient(
        _approving(
            outline=_outline_json(["Introducción", "Fuentes"]), sections=ONE_BODY
        )
    )

    result = _run_create(spec, client, config)

    assert client.stages.count("writer_outline") == 1
    # A required section keeps the spec's heading; the env value does not win.
    assert _headings(result.draft) == [
        "# Paper Title",
        "## Introducción",
        "## Referencias",
    ]
    assert "## Fuentes" not in result.draft
    assert result.approved is True


@pytest.mark.parametrize(
    ("required", "writer"),
    [
        # Not a reference-list name at the reference slot.
        (["Introducción", "Referencias"], ["Introducción", "Conclusiones"]),
        # A reference-list name where a body section is required.
        (
            ["Introducción", "Metodología", "Referencias"],
            ["Introducción", "Bibliografía", "Referencias"],
        ),
        # Only the FIRST required reference-type section is the slot.
        (
            ["Introducción", "Referencias", "Bibliografía"],
            ["Introducción", "References", "Works Cited"],
        ),
        # An extra section next to a matching reference alias.
        (["Introducción", "Referencias"], ["Introducción", "Discusión", "References"]),
    ],
)
def test_create_mode_reference_alias_does_not_excuse_other_outline_mismatches(
    config, required: list[str], writer: list[str]
) -> None:
    spec = _paper_spec(language="es", structure=_structure(*required))
    client = _ScriptedClient(
        _approving(outline=_outline_json(writer), sections=TWO_BODIES)
    )

    result = _run_create(spec, client, config)

    # Still a mismatch: fed back on every retry, then substituted in code.
    outline_prompts = client.prompts("writer_outline")
    assert len(outline_prompts) == 1 + DEFAULT_MAX_OUTLINE_RETRIES
    assert "## Correction required" not in outline_prompts[0]
    assert all("## Correction required" in prompt for prompt in outline_prompts[1:])
    assert [s.heading for s in result.outline.sections] == required
    assert _headings(result.draft) == ["# Paper Title", *(f"## {h}" for h in required)]
    assert result.draft.count(REFERENCES) == 1


# --- Feature 17: language-derived fallback heading, "Esp." is Spanish ---------


@pytest.mark.parametrize(
    ("language", "section_heading", "references_heading"),
    [
        ("es-PE", "Desarrollo", "Referencias"),
        ("Español (Perú)", "Desarrollo", "Referencias"),
        ("Esp.", "Desarrollo", "Referencias"),
        ("en", "Main text", "References"),
        ("Estonian", "Main text", "References"),
    ],
)
def test_create_mode_fallback_section_heading_follows_language(
    config, language: str, section_heading: str, references_heading: str
) -> None:
    """Same Spanish detection for the fallback section and the reference list."""
    client = _ScriptedClient(_approving(outline="no es JSON", sections=ONE_BODY))

    result = _run_create(_paper_spec(language=language), client, config)

    assert client.stages.count("writer_outline") == 1 + DEFAULT_MAX_PARSE_RETRIES
    assert client.stages.count("writer_section") == 1
    assert (FALLBACK_SECTION_HEADING, FALLBACK_SECTION_HEADING_ES) == (
        "Main text",
        "Desarrollo",
    )
    assert [s.heading for s in result.outline.sections] == [section_heading]
    assert _briefs(client, "writer_section") == [section_heading]
    assert _headings(result.draft) == [
        "# Paper Title",
        f"## {section_heading}",
        f"## {references_heading}",
    ]
    assert _docx_headings(result.output_path) == [
        "Paper Title",
        section_heading,
        references_heading,
    ]
    assert result.approved is True


@pytest.mark.parametrize(
    ("chapter_title", "section_heading"),
    [("Marco teórico", "Marco teórico"), ("**", "Desarrollo")],
)
def test_create_mode_spanish_chapter_fallback_prefers_its_chapter_title(
    config, chapter_title: str, section_heading: str
) -> None:
    spec = _paper_spec(
        docType="thesis-chapter",
        language="es",
        chapter={"number": 2, "title": chapter_title},
    )
    client = _ScriptedClient(_approving(outline="no es JSON", sections=ONE_BODY))

    result = _run_create(spec, client, config)

    assert _headings(result.draft) == [
        "# Paper Title",
        f"## {section_heading}",
        "## Referencias",
    ]


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("Esp.", True),
        ("esp.", True),
        ("ESP. (Perú)", True),
        ("Español.", True),
        ("es.", True),
        ("Esp", True),
        ("Esperanto", False),
        ("Especial.", False),
        ("Estonian", False),
        ("Eng.", False),
        ("en", False),
        ("", False),
    ],
)
def test_is_spanish_recognizes_esp_with_a_trailing_dot(
    language: str, expected: bool
) -> None:
    assert controller._is_spanish(language) is expected


def test_create_mode_esp_with_trailing_dot_gets_the_spanish_reference_heading(
    config,
) -> None:
    client = _ScriptedClient(_approving())

    result = _run_create(_paper_spec(language="Esp."), client, config)

    assert _headings(result.draft)[-1] == "## Referencias"
    assert "## References" not in result.draft
    assert result.draft.rstrip().endswith(f"## Referencias\n\n{REFERENCES}")
