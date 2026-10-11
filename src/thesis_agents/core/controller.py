"""The deterministic controller — instrumented ``run_agent()`` + state machines.

This module owns **all** routing in code (architecture.md §2). It is built in
two layers:

- The observability seam every stage routes through: a ``run_id`` factory and an
  instrumented :func:`run_agent` that wraps the feature-2
  :meth:`OpenRouterClient.run_stage` for a single agent/stage, emitting exactly
  one structured log line per call and, when a trace directory is provided,
  appending one full JSON record (untruncated prompt and output) to a per-run
  JSONL transcript.
- The two deterministic workflows :func:`create_mode` and :func:`review_mode`
  (Reviewer → Judge → assemble report → render). Both call :func:`new_run_id`
  **once** and thread the resulting ``run_id`` through every :func:`run_agent`
  call so their log lines and their shared ``<trace_dir>/<run_id>.jsonl``
  transcript correlate.

:func:`create_mode` (architecture.md §2.1) produces the whole document — every
section of a paper (``docType "paper"``) or of one thesis chapter — drafting and
revising **one section per Writer call**, so a long document can neither exceed
one call's output budget nor silently shrink during a whole-document rewrite:

1. Researcher → research notes.
2. Writer outline → a structured :class:`Outline`, parsed and validated in code
   (prompt-the-schema + bounded parse retry, §6.3). When ``spec.structure`` is
   set, the outline's headings must equal the required headings in order (the
   same normalization as :func:`verify_required_structure`); a mismatch is fed
   back and retried up to ``config.max_outline_retries`` times, after which the
   controller substitutes the required headings itself. At the required
   reference-list section any recognized reference-list name is accepted
   ("References" for a required "Referencias"), so no retry is spent on it.
   A matching outline is written with the spec's *exact* required headings.
3. One Writer call per outline section, in order (each sees the spec, the full
   outline, the research notes and the already-written sections) → its body.
   A body that is empty once cleaned is re-requested, at most
   ``config.max_empty_section_retries`` extra times (likewise for revisions).
4. One Writer call for the reference list (from the assembled body + notes).
   A reference-list section of the outline (English or Spanish name, e.g.
   "References", "Referencias bibliográficas", "Bibliografía" — compared via
   the shared :func:`normalize_heading`) is never drafted as a body section:
   the list fills it, under its exact heading and at its position. Without
   one, the list is appended under ``REFERENCES_HEADING`` when explicitly set,
   else under a heading derived from ``spec.language`` ("Referencias" for
   Spanish, "References" otherwise); a reference section the Writer planned in
   a free outline (no required structure) gets that same heading and goes last.
5. Assembly **in code**: ``# <title>``, a plain ``## <heading>`` line per
   section written by the controller (never by the model), each body, and the
   reference list — exactly one reference-list section.
6. Reviewer↔Writer and Judge↔Writer loops; a rejection revises each section in
   its own Writer call given the full feedback, then the references are
   regenerated and the document re-assembled.

Both workflows run **unattended** — there are no human checkpoints
(architecture.md §6.2). Loop bounds are integer counters checked here in code
(§6.1); a final Judge rejection after the cap neither loops forever nor prompts
a human — the run completes and records the unapproved verdict alongside the
rendered output. The controller **never routes on unvalidated free text** (§6.3):
Reviewer/Judge/outline output is parsed into its JSON object and validated
against its Pydantic schema (retried on failure), and a Judge verdict is only an
approval if it passes :func:`verify_verdict_quotes`, the recomputed
all-thresholds gate and :func:`verify_required_structure` (§6.4/§7) — the
model's own ``approved`` field is never trusted.

Layering (architecture.md §4): ``core`` may import ``agents``, ``adapters``,
``config``, ``core`` siblings and ``schemas`` only — never ``entrypoints``.
Externals (the model client) are **injected**, so this module is unit-testable
with no network.

Observability policy (architecture.md §6.7, §9; conventions.md §5): logging is
stdlib :mod:`logging` writing JSON lines, plus optional local JSONL files. No
LangChain, no LangSmith/Langfuse, no third-party telemetry — full draft/source
content stays local and no second secret is introduced. The INFO log line
carries only ids/lengths/usage; the untruncated prompt and output go **only**
to the local trace file.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ValidationError

from config import (
    DEFAULT_REFERENCES_HEADING,
    DEFAULT_REFERENCES_HEADING_ES,
    AppConfig,
)
from thesis_agents.adapters.formats import render_to_format
from thesis_agents.adapters.openrouter import OpenRouterClient, StageResult
from thesis_agents.agents import AgentDefinition, build_agents
from thesis_agents.core import rubric

# ``normalize_heading`` is the structure gate's own, public heading-comparison
# rule (whitespace, case, accents and a leading section number — Arabic, or
# Roman followed by a delimiter — ignored). It is
# imported, not re-implemented, so the outline check and reference detection
# here and the verdict check in ``verify_required_structure`` never drift apart.
from thesis_agents.core.verify import (
    normalize_heading,
    verify_required_structure,
    verify_verdict_quotes,
)

# ``plain_heading`` is the schema boundary's heading normalizer; applying the
# same function to free-text Writer output keeps both stripping rules identical.
from thesis_agents.schemas.models import (
    DocSpec,
    Outline,
    OutlineSection,
    Review,
    SectionSpec,
    Verdict,
    plain_heading,
)

logger = logging.getLogger(__name__)

#: Log/trace event name for a single instrumented agent stage.
RUN_AGENT_EVENT = "run_agent"

#: How many extra times a structured (Reviewer/Judge/outline) stage is re-run
#: when its output cannot be parsed/validated, before the controller fails safe
#: (architecture.md §6.3). Total attempts = ``DEFAULT_MAX_PARSE_RETRIES + 1``.
DEFAULT_MAX_PARSE_RETRIES = 2

#: Stage names — the ``stage`` field of every log line and trace record.
STAGE_RESEARCHER = "researcher"
STAGE_OUTLINE = "writer_outline"
STAGE_SECTION = "writer_section"
STAGE_REFERENCES = "writer_references"
STAGE_REVISION = "writer_revision"
STAGE_REVIEWER = "reviewer"
STAGE_JUDGE = "judge"

#: Reference-list section names (English and Spanish), as written. A section
#: whose heading matches one of them — or the effective appended heading (see
#: :func:`_appended_references_heading`) — is filled by the dedicated references
#: call instead of a section-drafting call, so the list is never written twice.
#: Matching uses the shared :func:`normalize_heading` (case, accents, a leading
#: section number ignored), so "BIBLIOGRAFÍA", "Bibliografia" and Portuguese
#: "Referências" match too.
REFERENCE_SECTION_NAMES = (
    "References",
    "Reference List",
    "List of References",
    "Bibliography",
    "Works Cited",
    "Literature Cited",
    "Referencias",
    "Referencias bibliográficas",
    "Lista de referencias",
    "Bibliografía",
    "Bibliografía consultada",
    "Obras citadas",
    "Fuentes bibliográficas",
)
#: :data:`REFERENCE_SECTION_NAMES` under the shared heading normalization.
REFERENCE_SECTION_ALIASES = frozenset(
    normalize_heading(name) for name in REFERENCE_SECTION_NAMES
)

#: ``spec.language`` values (first token, case/accent-folded) that select the
#: Spanish headings (reference list, fallback section): ISO 639-1/-2 codes
#: ("es", "es-PE", "spa"), the common abbreviation "esp" / "Esp." and names
#: ("Spanish", "español", "castellano").
SPANISH_LANGUAGE_TAGS = frozenset(
    {"es", "esp", "spa", "spanish", "espanol", "castellano", "castilian"}
)

#: Heading of the single-section outline used when the Writer's outline cannot
#: be parsed at all and ``spec.structure`` is empty. A paper always uses it
#: (never ``spec.title``, which is already the ``#`` title line); a thesis
#: chapter uses its chapter title when that has text. This is the value for
#: every language but Spanish (see :func:`_fallback_section_heading`).
FALLBACK_SECTION_HEADING = "Main text"
#: The same heading for a Spanish document (``spec.language``, detected by
#: :func:`_is_spanish` exactly as for the reference heading).
FALLBACK_SECTION_HEADING_ES = "Desarrollo"

#: An ATX heading line (checked on the stripped line): 1-6 ``#``, space, text.
_ATX_HEADING_RE = re.compile(r"^#{1,6}\s+(.*)$")
#: A ``#`` / ``##`` heading inside a Writer body. Those levels are reserved for
#: the controller's own title and section lines, so they are demoted to ``###``.
_TOP_LEVEL_HEADING_RE = re.compile(r"^#{1,2}(?=\s)")
#: A leading enumerator :func:`normalize_heading` leaves in place — an Arabic
#: number closed by ")" ("5)"), or a Roman-looking run it does not take for a
#: section number (glued "vi.referencias", 40 and above "xl.") — ignored when
#: deciding whether a heading names a reference list.
_ENUMERATOR_RE = re.compile(r"^(?:\d+|[ivxlcdm]+)[.)]\s*(?=\S)")
#: Separators between the first token of ``spec.language`` and the rest; the
#: dot makes the abbreviation "Esp." read as "esp".
_LANGUAGE_SPLIT_RE = re.compile(r"[\s\-_(),;/.]+")
#: A Markdown code-fence line.
_FENCE_RE = re.compile(r"^(```|~~~)")

#: Appended to a section/revision prompt when the Writer's previous answer for
#: that section was empty once cleaned (bounded by
#: ``config.max_empty_section_retries``).
_EMPTY_BODY_CORRECTION = (
    "## Correction required\n\n"
    "Your previous answer for this section contained no body text once its "
    "heading was removed (it was empty or only repeated the heading). Return "
    "the full body of this section now."
)

#: Obligations instruction for the Writer (rules + required sections).
_WRITER_OBLIGATION = (
    "You MUST obey every rule below, and the document MUST contain every "
    "required section — with exactly these headings, in this order."
)
#: Obligations instruction for the gates (Reviewer, Judge).
_GATE_OBLIGATION = (
    "The document MUST obey every rule below and contain every required section "
    "heading, in this order. Treat every violated rule and every missing or "
    "out-of-order required section as a defect."
)


@dataclass(frozen=True, slots=True)
class AgentRunResult:
    """Typed result of one instrumented agent stage — never a raw string blob.

    Carries the injected ``run_id`` that correlates every stage of one pipeline
    invocation alongside the feature-2 :class:`StageResult` (tier, model slug,
    usage/cost, duration, and the agent's output).
    """

    run_id: str
    agent: str
    result: StageResult


def new_run_id() -> str:
    """Generate a fresh, collision-resistant run id (stdlib only).

    The future controller calls this **once** per ``create_mode`` /
    ``review_mode`` invocation and threads the value through every
    :func:`run_agent` call so all stages of one run share it. A random UUID
    (not a wall-clock timestamp) avoids collisions between runs started in the
    same instant.
    """
    return uuid.uuid4().hex


def _summary_fields(
    *,
    agent: str,
    stage: str,
    run_id: str,
    result: StageResult,
) -> dict[str, object]:
    """Build the flat, JSON-serializable field set logged and traced per call."""
    return {
        "event": RUN_AGENT_EVENT,
        "agent": agent,
        "stage": stage,
        "run_id": run_id,
        "tier": result.tier,
        "model": result.model,
        "duration_ms": round(result.duration_ms, 3),
        "input_tokens": result.usage.input_tokens,
        "output_tokens": result.usage.output_tokens,
        "total_tokens": result.usage.total_tokens,
        "cost_usd": result.usage.cost_usd,
        "outcome": "ok",
    }


def _append_trace(
    trace_dir: Path,
    run_id: str,
    summary: dict[str, object],
    *,
    prompt: str,
    output: str,
) -> Path:
    """Append one full JSON record to ``<trace_dir>/<run_id>.jsonl``.

    The record is the logged summary plus the **untruncated** prompt and output,
    so the file is a complete, replayable, local-only transcript across every
    stage that shares ``run_id``. The directory is created with :mod:`pathlib`
    if missing.
    """
    trace_dir.mkdir(parents=True, exist_ok=True)
    record = {**summary, "prompt": prompt, "output": output}
    path = trace_dir / f"{run_id}.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")
    return path


async def run_agent(
    client: OpenRouterClient,
    *,
    agent: AgentDefinition,
    stage: str,
    run_id: str,
    prompt: str,
    trace_dir: Path | None = None,
) -> AgentRunResult:
    """Run one agent stage with full instrumentation.

    Invokes the **injected** ``client``'s :meth:`OpenRouterClient.run_stage` for
    ``agent`` at ``stage`` under the agent's own turn cap, then:

    1. emits **exactly one** structured log line (``logger.info(json.dumps(...))``
       on success, ``logger.error(...)`` with ``outcome="error"`` on failure)
       carrying agent name, stage, tier, model slug, ``run_id``, ``duration_ms``,
       prompt/completion token usage, derived cost, and outcome — never the raw
       prompt/output text (conventions.md §5);
    2. when ``trace_dir`` is not ``None``, appends **one** full JSON record
       (the same metadata plus the untruncated ``prompt`` and output) to
       ``<trace_dir>/<run_id>.jsonl``.

    ``run_id`` is injected by the caller (the future controller generates it once
    via :func:`new_run_id`), so all stages of one run correlate. Returns a typed
    :class:`AgentRunResult`; on a client failure the exception propagates after
    the error line is logged (no trace record is written for a failed call).
    """
    try:
        result = await client.run_stage(
            agent.agent,
            prompt,
            tier=agent.tier,
            stage=stage,
            max_turns=agent.max_turns,
        )
    except Exception:
        logger.error(
            json.dumps(
                {
                    "event": RUN_AGENT_EVENT,
                    "agent": agent.name,
                    "stage": stage,
                    "run_id": run_id,
                    "tier": agent.tier,
                    "outcome": "error",
                }
            )
        )
        raise

    summary = _summary_fields(
        agent=agent.name,
        stage=stage,
        run_id=run_id,
        result=result,
    )
    logger.info(json.dumps(summary))

    if trace_dir is not None:
        _append_trace(trace_dir, run_id, summary, prompt=prompt, output=result.output)

    return AgentRunResult(run_id=run_id, agent=agent.name, result=result)


# --- Typed workflow results (conventions.md §4) ---------------------------


@dataclass(frozen=True, slots=True)
class CreateResult:
    """Typed result of a :func:`create_mode` run — never a raw path/dict.

    ``approved`` is the code-recomputed, quote- and structure-verified verdict
    result (never the model's self-report); when it is ``False`` the run still
    completed and shipped the draft (architecture.md §6.2), and ``verdict``
    records why. ``review_passes`` / ``judge_passes`` expose the loop-cap
    counters for audit; ``outline`` is the outline the sections were drafted
    from (after any required-structure substitution) and ``draft`` the final
    Markdown the controller assembled and rendered.
    """

    run_id: str
    output_path: Path
    approved: bool
    verdict: Verdict
    review: Review | None
    review_passes: int
    judge_passes: int
    outline: Outline
    draft: str


@dataclass(frozen=True, slots=True)
class ReviewResult:
    """Typed result of a :func:`review_mode` run — the report path + verdict."""

    run_id: str
    output_path: Path
    approved: bool
    review: Review
    verdict: Verdict


# --- Structured-output parsing (architecture.md §6.3) ---------------------


def extract_json_object(text: str) -> dict[str, object]:
    """Extract the first ``{...}`` JSON object from an agent's text output.

    Agents are prompted to return a single JSON object (optionally fenced in a
    ```json block); this slices from the first ``{`` to the last ``}`` so
    incidental prose or code fences around the object are tolerated. Raises
    :class:`ValueError` (which includes :class:`json.JSONDecodeError`) when no
    parseable object is present.

    Public: it is the one rule for "the JSON object in an agent's text output",
    shared by every structured stage here and by the intake chat
    (``core/intake.py``).
    """
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("No JSON object found in agent output.")
    parsed = json.loads(text[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Agent output JSON is not an object.")
    return parsed


#: Backward-compatible private alias of :func:`extract_json_object`.
_extract_json_object = extract_json_object


async def _run_structured[StructuredT: BaseModel](
    client: OpenRouterClient,
    *,
    agent: AgentDefinition,
    stage: str,
    run_id: str,
    prompt: str,
    schema: type[StructuredT],
    trace_dir: Path | None,
    max_parse_retries: int = DEFAULT_MAX_PARSE_RETRIES,
) -> StructuredT | None:
    """Run a structured stage and validate its output against ``schema``.

    The controller never routes on unvalidated free text (architecture.md §6.3):
    the agent's output is parsed into its JSON object and validated against the
    Pydantic ``schema``. On a parse/validation failure the stage is re-run up to
    ``max_parse_retries`` extra times; if every attempt fails the function
    returns ``None`` so the caller can fail safe (treat as not-approved), rather
    than acting on garbage.
    """
    for attempt in range(1, max_parse_retries + 2):
        run_result = await run_agent(
            client,
            agent=agent,
            stage=stage,
            run_id=run_id,
            prompt=prompt,
            trace_dir=trace_dir,
        )
        try:
            payload = extract_json_object(run_result.result.output)
            return schema.model_validate(payload)
        except (ValueError, ValidationError) as exc:
            logger.warning(
                json.dumps(
                    {
                        "event": "structured_parse_retry",
                        "stage": stage,
                        "run_id": run_id,
                        "schema": schema.__name__,
                        "attempt": attempt,
                        "error": type(exc).__name__,
                    }
                )
            )
    logger.warning(
        json.dumps(
            {
                "event": "structured_parse_failed",
                "stage": stage,
                "run_id": run_id,
                "schema": schema.__name__,
            }
        )
    )
    return None


# --- Headings and Writer bodies (the controller owns every heading line) ----


def _one_line(text: str) -> str:
    """Collapse every whitespace run (newlines included) to one space; strip."""
    return " ".join(text.split())


def _same_heading(left: str, right: str) -> bool:
    """Whether two headings are equal under the structure gate's normalization.

    Both sides are made plain first (:func:`plain_heading`, the schema
    boundary's rule), so Writer-side markup never defeats the comparison.
    """
    return normalize_heading(plain_heading(left)) == normalize_heading(
        plain_heading(right)
    )


def _is_spanish(language: str) -> bool:
    """Whether ``spec.language`` names Spanish (``es``, ``es-PE``, ``español``…).

    Only the first token counts (``"es-PE"`` → ``"es"``, ``"Spanish (Peru)"`` →
    ``"spanish"``, ``"Esp."`` → ``"esp"``), case- and accent-folded with the
    shared normalization, so ``"Estonian"`` is not mistaken for ``"es"``. The
    one detection for every language-derived heading (reference list and
    fallback section).
    """
    folded = normalize_heading(language)
    first = _LANGUAGE_SPLIT_RE.split(folded, maxsplit=1)[0]
    return first in SPANISH_LANGUAGE_TAGS


def _appended_references_heading(spec: DocSpec, config: AppConfig) -> str:
    """Heading of a reference list the controller appends (no reference slot).

    An explicitly set ``REFERENCES_HEADING`` (``config.references_heading`` is
    not ``None``) always wins; otherwise the heading follows ``spec.language``:
    Spanish → ``DEFAULT_REFERENCES_HEADING_ES``, else
    ``DEFAULT_REFERENCES_HEADING``.
    """
    if config.references_heading is not None:
        explicit = plain_heading(config.references_heading)
        if explicit:
            return explicit
    if _is_spanish(spec.language):
        return DEFAULT_REFERENCES_HEADING_ES
    return DEFAULT_REFERENCES_HEADING


def _reference_key(heading: str) -> str:
    """Comparison key for reference-list detection.

    The shared :func:`normalize_heading` of the plain heading (which already
    drops "1." and a delimited Roman "VI." / "VI)"), minus a leading enumerator
    it leaves ("5)") and trailing ``:`` / ``.``, so "5) REFERENCIAS:" and
    "VI. REFERENCIAS BIBLIOGRÁFICAS:" are recognised.
    """
    key = normalize_heading(plain_heading(heading))
    return _ENUMERATOR_RE.sub("", key, count=1).rstrip(" :.")


def _is_reference_heading(heading: str, spec: DocSpec, config: AppConfig) -> bool:
    """Whether ``heading`` names a reference-list section.

    True for any :data:`REFERENCE_SECTION_NAMES` entry and for the effective
    appended heading (an explicit ``REFERENCES_HEADING`` included), compared
    case-, accent- and numbering-insensitively.
    """
    key = _reference_key(heading)
    if not key:
        return False
    return key in REFERENCE_SECTION_ALIASES or key == _reference_key(
        _appended_references_heading(spec, config)
    )


def _reference_index(
    headings: list[str], spec: DocSpec, config: AppConfig
) -> int | None:
    """Index of the first reference-list heading in ``headings``, or ``None``."""
    for index, heading in enumerate(headings):
        if _is_reference_heading(heading, spec, config):
            return index
    return None


def _reference_slot(outline: Outline, spec: DocSpec, config: AppConfig) -> int | None:
    """Index of the outline's first reference-list section, or ``None``.

    That section is filled by the references call, never drafted by a section
    call; without one, the controller appends a reference section at the end.
    """
    return _reference_index(
        [section.heading for section in outline.sections], spec, config
    )


def _references_heading(outline: Outline, spec: DocSpec, config: AppConfig) -> str:
    """The heading the reference list is assembled under.

    The outline's reference section's own heading (with a required structure,
    the spec's exact heading) or, without one, the appended heading.
    """
    slot = _reference_slot(outline, spec, config)
    if slot is not None:
        return outline.sections[slot].heading
    return _appended_references_heading(spec, config)


def _unwrap_fence(text: str) -> str:
    """Remove a code fence wrapping the *whole* output (```markdown ... ```)."""
    lines = text.strip().splitlines()
    if (
        len(lines) >= 2
        and _FENCE_RE.match(lines[0].strip())
        and lines[-1].strip() in {"```", "~~~"}
        and not any(_FENCE_RE.match(line.strip()) for line in lines[1:-1])
    ):
        return "\n".join(lines[1:-1])
    return text


def _leading_heading_text(lines: list[str]) -> str | None:
    """Plain text of a heading-like first line, or ``None``.

    Heading-like = an ATX heading (``## Intro``) or a standalone first line
    followed by a blank line (``Intro``, ``**Intro**``, ``References:``) — the
    shapes a model uses when it repeats a heading it was told not to write.
    """
    first = lines[0].strip()
    atx = _ATX_HEADING_RE.match(first)
    if atx is not None:
        text = atx.group(1)
    elif len(lines) == 1 or not lines[1].strip():
        text = first
    else:
        return None
    return plain_heading(text).rstrip(":").strip()


def _clean_writer_body(output: str, repeats_heading: Callable[[str], bool]) -> str:
    """Normalize a Writer body so the controller's heading lines stay the only ones.

    1. A code fence wrapping the whole output is removed.
    2. A heading-like first line that repeats the heading the controller writes
       (``repeats_heading(text)``) is dropped, so it is not duplicated.
    3. Any remaining ``#`` / ``##`` heading is demoted to ``###``: the title and
       section levels belong to the controller, so the required-structure gate
       sees exactly the controller-written section headings at those levels.
    """
    lines = _unwrap_fence(output).strip().splitlines()
    if lines:
        leading = _leading_heading_text(lines)
        if leading is not None and repeats_heading(leading):
            lines = lines[1:]
    cleaned: list[str] = []
    for line in lines:
        stripped = line.strip()
        top_level = _TOP_LEVEL_HEADING_RE.match(stripped)
        cleaned.append("###" + stripped[top_level.end() :] if top_level else line)
    return "\n".join(cleaned).strip()


def _clean_section_body(output: str, heading: str) -> str:
    """Clean a section body; drop a leading repeat of the section's heading."""
    return _clean_writer_body(output, lambda text: _same_heading(text, heading))


def _clean_references(output: str, spec: DocSpec, config: AppConfig) -> str:
    """Clean the reference list; drop a leading reference-list heading.

    Any reference-list name (English or Spanish) counts, so a Writer that opens
    with "## Referencias bibliográficas" does not produce a second heading; any
    other ``#``/``##`` line is demoted, so the draft keeps exactly one
    reference-list section.
    """
    return _clean_writer_body(
        output, lambda text: _is_reference_heading(text, spec, config)
    )


def _section_block(heading: str, body: str) -> str:
    """One controller-written section: a plain ``## <heading>`` line + body."""
    return f"## {heading}\n\n{body}" if body else f"## {heading}"


def _assemble_body(
    spec: DocSpec, outline: Outline, bodies: list[str], config: AppConfig
) -> str:
    """``# <title>`` + every written non-reference section, in outline order.

    ``bodies`` is aligned with ``outline.sections`` and may be shorter while the
    sections are still being drafted. The reference list is not included.
    """
    slot = _reference_slot(outline, spec, config)
    parts = [f"# {_one_line(spec.title)}"]
    for index, (section, body) in enumerate(
        zip(outline.sections, bodies, strict=False)
    ):
        if index != slot:
            parts.append(_section_block(section.heading, body))
    return "\n\n".join(parts) + "\n"


def _assemble_document(
    spec: DocSpec,
    outline: Outline,
    bodies: list[str],
    references: str,
    config: AppConfig,
) -> str:
    """Assemble the full document **in code** (architecture.md §2.1).

    ``# <title>``, then one plain ``## <heading>`` line per outline section (in
    outline order) followed by its body, with the reference list placed in the
    outline's reference-list section (under its exact heading, at its position)
    or, if it has none, appended under :func:`_appended_references_heading`.
    """
    slot = _reference_slot(outline, spec, config)
    parts = [f"# {_one_line(spec.title)}"]
    for index, (section, body) in enumerate(zip(outline.sections, bodies, strict=True)):
        parts.append(
            _section_block(section.heading, references if index == slot else body)
        )
    if slot is None:
        parts.append(
            _section_block(_references_heading(outline, spec, config), references)
        )
    return "\n\n".join(parts) + "\n"


# --- Outline: structured, structure-checked, substituted in code ------------
# Outline headings are already plain: ``OutlineSection.heading`` is normalized
# by ``plain_heading`` when the Writer's JSON is validated.


def _numbered(items: list[str]) -> str:
    return "\n".join(f"{index}. {item}" for index, item in enumerate(items, 1))


def _outline_follows_structure(
    required: list[str], found: list[str], spec: DocSpec, config: AppConfig
) -> bool:
    """Whether the outline headings ``found`` are the ``required`` ones, in order.

    Same number of sections, and at every position the two headings are equal
    under the shared :func:`normalize_heading`. One position is wider: the
    required reference-list section (the first required heading that names a
    reference list — the slot the references call fills) is also matched by
    any recognized reference-list name, so a Writer that plans "References" or
    "Bibliografía" for a required "Referencias" is not sent back. Every other
    position, a second reference-type required section included, needs the
    equal heading.
    """
    if len(found) != len(required):
        return False
    slot = _reference_index(required, spec, config)
    for index, (writer_heading, required_heading) in enumerate(
        zip(found, required, strict=True)
    ):
        if normalize_heading(writer_heading) == normalize_heading(required_heading):
            continue
        if index == slot and _is_reference_heading(writer_heading, spec, config):
            continue
        return False
    return True


def _structure_mismatch(
    spec: DocSpec, outline: Outline, config: AppConfig
) -> str | None:
    """Correction text when the outline's headings differ from ``spec.structure``.

    The headings must be *equal* to the required ones, in order, under the
    structure gate's normalization (case, whitespace, accents and leading
    numbering ignored); the required reference-list section also accepts any
    recognized reference-list name (:func:`_outline_follows_structure`).
    Returns ``None`` when they match or no structure is required.
    """
    if not spec.structure:
        return None
    required = [section.heading for section in spec.structure]
    found = [section.heading for section in outline.sections]
    if _outline_follows_structure(required, found, spec, config):
        return None
    return (
        "Your previous outline's sections did not match the required structure.\n\n"
        "Required sections (exactly these headings, in this order):\n"
        f"{_numbered(required)}\n\n"
        "Your previous outline had:\n"
        f"{_numbered(found)}\n\n"
        "Return a corrected outline whose sections are exactly the required "
        "headings, in this order — no section added, merged, split, renamed or "
        "reordered."
    )


def _required_outline(spec: DocSpec, writer_outline: Outline | None) -> Outline:
    """Substitute the required headings for the Writer's outline, in code.

    One outline section per ``spec.structure`` entry, in order. Where the
    Writer's outline has a section with the same (normalized) heading, its
    points are kept; otherwise the points come from ``SectionSpec.guidance``.
    ``SectionSpec.targetWords`` wins when set, then the Writer's figure, then an
    even share of ``spec.targetWords``.
    """
    pool: dict[str, list[OutlineSection]] = {}
    for section in writer_outline.sections if writer_outline is not None else []:
        pool.setdefault(normalize_heading(section.heading), []).append(section)
    even_share = max(1, spec.targetWords // len(spec.structure))
    sections: list[OutlineSection] = []
    for required in spec.structure:
        candidates = pool.get(normalize_heading(required.heading), [])
        match = candidates.pop(0) if candidates else None
        if match is not None:
            points = list(match.points)
            words = required.targetWords or match.targetWords
        else:
            guidance = _one_line(required.guidance)
            points = [guidance] if guidance else []
            words = required.targetWords or even_share
        sections.append(
            OutlineSection(heading=required.heading, points=points, targetWords=words)
        )
    return Outline(sections=sections)


def _with_required_headings(spec: DocSpec, outline: Outline) -> Outline:
    """A structure-matching outline, re-headed with the spec's exact headings.

    Called only when :func:`_structure_mismatch` found the outline equal to
    ``spec.structure`` under :func:`normalize_heading` — which ignores case,
    accents and numbering — so the Writer's variant ("METODOLOGIA",
    "1. Introduction") is replaced by the required heading as written
    ("Metodología", "Introduction"); the Writer's points and word targets are
    kept. The reference section therefore carries its exact required heading,
    also when the Writer named it differently ("References" for a required
    "Referencias").
    """
    return Outline(
        sections=[
            OutlineSection(
                heading=required.heading,
                points=list(section.points),
                targetWords=section.targetWords,
            )
            for section, required in zip(outline.sections, spec.structure, strict=True)
        ]
    )


def _free_reference_section(
    spec: DocSpec, outline: Outline, config: AppConfig
) -> Outline:
    """Normalize the reference-list section of a free (Writer) outline.

    Only used without a required structure, where the reference heading is the
    controller's to choose — never the Writer's. If the Writer planned one or
    more reference-type sections ("References", "Bibliography", …):

    - only the first is kept (its points and word target too), so the draft has
      exactly one reference-list section;
    - it is re-headed with :func:`_appended_references_heading` — an explicit
      ``REFERENCES_HEADING`` or the ``spec.language`` default — so a Spanish
      document never ends in the Writer's ``## References``;
    - it is moved to the end of the outline (an APA list closes the document).

    With a required structure this is never called: the spec's exact heading
    and position win (:func:`_with_required_headings`).
    """
    slot = _reference_slot(outline, spec, config)
    if slot is None:
        return outline
    reference = outline.sections[slot]
    body_sections = [
        section
        for section in outline.sections
        if not _is_reference_heading(section.heading, spec, config)
    ]
    reheaded = OutlineSection(
        heading=_appended_references_heading(spec, config),
        points=list(reference.points),
        targetWords=reference.targetWords,
    )
    return Outline(sections=[*body_sections, reheaded])


def _fallback_section_heading(spec: DocSpec) -> str:
    """The language-derived heading of the single fallback section.

    Spanish (:func:`_is_spanish`, the detection the reference heading uses) →
    :data:`FALLBACK_SECTION_HEADING_ES`; any other language →
    :data:`FALLBACK_SECTION_HEADING`.
    """
    if _is_spanish(spec.language):
        return FALLBACK_SECTION_HEADING_ES
    return FALLBACK_SECTION_HEADING


def _fallback_outline(spec: DocSpec) -> Outline:
    """Single-section outline used when no outline could be parsed at all.

    A paper's single section is headed by :func:`_fallback_section_heading`
    ("Desarrollo" for a Spanish document, "Main text" otherwise) — never
    ``spec.title``, which already heads the document. A thesis chapter uses its
    chapter title (falling back to the same heading if it has no text).
    """
    heading = _fallback_section_heading(spec)
    if spec.docType == "thesis-chapter" and spec.chapter is not None:
        heading = plain_heading(spec.chapter.title) or heading
    return Outline(
        sections=[
            OutlineSection(
                heading=heading,
                points=[_one_line(item) for item in spec.requirements],
                targetWords=spec.targetWords,
            )
        ]
    )


def _required_section(spec: DocSpec, heading: str) -> SectionSpec | None:
    """The ``spec.structure`` entry for ``heading`` (normalized), if any."""
    for required in spec.structure:
        if _same_heading(required.heading, heading):
            return required
    return None


# --- Prompt assembly (agent role lives in prompts/; context is supplied here)


def _join(*blocks: str) -> str:
    """Join non-empty prompt blocks with a blank line."""
    return "\n\n".join(block for block in blocks if block)


def _spec_block(spec: DocSpec) -> str:
    return "## Document specification\n\n" + spec.model_dump_json(indent=2)


def _document_description(spec: DocSpec) -> str:
    """What is being produced/judged, driven by ``spec.docType``."""
    title = _one_line(spec.title)
    if spec.docType == "paper":
        return (
            f'the complete paper "{title}" (the whole document: every section, '
            "not a single chapter)"
        )
    if spec.chapter is not None:
        return (
            f"one thesis chapter, Chapter {spec.chapter.number} "
            f'"{_one_line(spec.chapter.title)}" of "{title}" (this chapter only, '
            "not the whole thesis)"
        )
    return f'one thesis chapter of "{title}" (this chapter only, not the whole thesis)'


def _required_section_line(index: int, section: SectionSpec) -> str:
    line = f"{index}. {_one_line(section.heading)}"
    if section.guidance.strip():
        line += f" — {_one_line(section.guidance)}"
    if section.targetWords is not None:
        line += f" (about {section.targetWords} words)"
    return line


def _obligations_block(spec: DocSpec, instruction: str) -> str:
    """The spec's rules / required sections / context, with an explicit order.

    Empty when the spec carries none of them (the spec JSON block still lists
    them, as empty values).
    """
    parts: list[str] = []
    if spec.rules:
        parts.append(
            "### Rules (obey every one)\n\n"
            + _numbered([_one_line(rule) for rule in spec.rules])
        )
    if spec.structure:
        parts.append(
            "### Required sections (exactly these headings, in this order)\n\n"
            + "\n".join(
                _required_section_line(index, section)
                for index, section in enumerate(spec.structure, 1)
            )
        )
    if spec.context.strip():
        parts.append("### Context\n\n" + spec.context.strip())
    if not parts:
        return ""
    return _join("## Rules and required structure", instruction, *parts)


def _outline_text(outline: Outline) -> str:
    lines: list[str] = []
    for index, section in enumerate(outline.sections, 1):
        lines.append(f"{index}. {section.heading} (about {section.targetWords} words)")
        lines.extend(f"   - {_one_line(point)}" for point in section.points)
    return "\n".join(lines)


def _section_brief(spec: DocSpec, outline: Outline, index: int) -> str:
    section = outline.sections[index]
    lines = [
        f"Heading: {section.heading} (section {index + 1} of {len(outline.sections)})",
        f"Target length: about {section.targetWords} words",
    ]
    if section.points:
        lines.append("Points to cover:")
        lines.extend(f"- {_one_line(point)}" for point in section.points)
    required = _required_section(spec, section.heading)
    if required is not None and required.guidance.strip():
        lines.append(
            f"Required guidance (from the spec): {_one_line(required.guidance)}"
        )
    return "\n".join(lines)


def _body_contract(spec: DocSpec, heading: str) -> str:
    return (
        f'Return ONLY the body of the section "{heading}", in Markdown. Do not '
        "write its heading line — the controller adds it. Use plain `###` lines "
        "for any sub-headings (never `#` or `##`, no closing `#`, no emphasis in "
        f"a heading). Cite sources in-text in {spec.citationStyle} style, using "
        "only the research notes and data/sources/ — never invent a source. Do "
        "not write a reference list; it is produced separately."
    )


def _research_prompt(spec: DocSpec) -> str:
    return _join(
        _spec_block(spec),
        f"Gather grounded material for {_document_description(spec)} from the "
        "source-of-truth and the sources folder, covering every section the "
        "document needs (including every required section in `structure`, if "
        "any) and respecting its `rules`. Return organized research notes with "
        "the exact citation metadata for every source you will rely on. Do not "
        "invent sources.",
    )


def _outline_prompt(
    spec: DocSpec, research_notes: str, *, correction: str | None
) -> str:
    if spec.structure:
        sections_rule = (
            "The outline's sections MUST be exactly the required sections listed "
            "above: the same headings, in the same order, with no section added, "
            "merged, split, renamed or reordered."
        )
    elif spec.docType == "paper":
        sections_rule = (
            "List every top-level section of the whole paper, in reading order."
        )
    else:
        sections_rule = (
            "List the top-level sections of this one chapter, in reading order."
        )
    task = (
        f"## Task\n\nProduce the outline for {_document_description(spec)}. "
        f"{sections_rule} Each section has a plain-text `heading` (no `#` marks, "
        "no emphasis, not the document title), the `points` it will develop "
        "(grounded in the research notes) and its `targetWords` — its share of "
        f"the document's {spec.targetWords}-word target. Do not plan a "
        "reference-list section unless the required structure lists one; the "
        "reference list is written separately.\n\n"
        "Return ONLY a JSON object (no prose, no Markdown fence) that is valid "
        "against this JSON schema:\n\n" + json.dumps(Outline.model_json_schema())
    )
    return _join(
        _spec_block(spec),
        _obligations_block(spec, _WRITER_OBLIGATION),
        "## Research notes\n\n" + research_notes,
        task,
        f"## Correction required\n\n{correction}" if correction else "",
    )


def _section_prompt(
    spec: DocSpec, outline: Outline, research_notes: str, written: str, index: int
) -> str:
    section = outline.sections[index]
    return _join(
        _spec_block(spec),
        _obligations_block(spec, _WRITER_OBLIGATION),
        "## Research notes\n\n" + research_notes,
        "## Full outline\n\n" + _outline_text(outline),
        "## Already-written sections\n\n" + written,
        "## Section to write now\n\n" + _section_brief(spec, outline, index),
        f"## Task\n\nWrite section {index + 1} of {len(outline.sections)} of "
        f"{_document_description(spec)}. Stay consistent with the already-written "
        "sections and do not repeat their content. "
        + _body_contract(spec, section.heading),
    )


def _references_prompt(
    spec: DocSpec, research_notes: str, body: str, heading: str
) -> str:
    return _join(
        _spec_block(spec),
        _obligations_block(spec, _WRITER_OBLIGATION),
        "## Research notes\n\n" + research_notes,
        "## Document body\n\n" + body,
        "## Task\n\nWrite ONLY the reference list for the document body above "
        f"({_document_description(spec)}), in {spec.citationStyle} (APA 7th "
        "edition) format: exactly one entry for every source cited in the body "
        "and no entry for a source it does not cite. Take citation metadata "
        "only from the research notes and "
        "data/sources/ — never invent a source. Return the entries alone, one "
        "entry per paragraph, alphabetical by first author, with no heading "
        f'(the controller adds the "{heading}" heading) and no commentary.',
    )


def _revision_prompt(
    spec: DocSpec,
    outline: Outline,
    research_notes: str,
    document: str,
    index: int,
    body: str,
    feedback: str,
) -> str:
    section = outline.sections[index]
    return _join(
        _spec_block(spec),
        _obligations_block(spec, _WRITER_OBLIGATION),
        "## Research notes\n\n" + research_notes,
        "## Full outline\n\n" + _outline_text(outline),
        "## Current document\n\n" + document,
        "## Feedback to address\n\n" + feedback,
        "## Section to revise now\n\n"
        + _section_brief(spec, outline, index)
        + "\n\nCurrent body:\n\n"
        + body,
        f"## Task\n\nRevise section {index + 1} of {len(outline.sections)} of "
        f"{_document_description(spec)}: fix every defect in the feedback that "
        "concerns this section, including any violated rule. Keep everything "
        "that is already correct and keep the section's full length — never "
        "shorten or summarise it. If no feedback item concerns this section, "
        "return its current body unchanged. The reference list is regenerated "
        "from the revised document afterwards. "
        + _body_contract(spec, section.heading),
    )


def _review_prompt(spec: DocSpec, draft: str) -> str:
    return _join(
        _spec_block(spec),
        _obligations_block(spec, _GATE_OBLIGATION),
        "## Draft to review\n\n" + draft,
        f"This draft is {_document_description(spec)}. Review it and return your "
        "structured {approved, feedback} JSON. Name the section each feedback "
        "item concerns.",
    )


def _judge_prompt(spec: DocSpec, draft: str) -> str:
    return _join(
        _spec_block(spec),
        _obligations_block(spec, _GATE_OBLIGATION),
        "## Rubric\n\n" + rubric.rubric_to_text(),
        "## Draft to grade\n\n" + draft,
        f"This draft is {_document_description(spec)}. Score every rubric "
        "criterion and return your structured Verdict JSON. A violated rule "
        "counts against `scope`; a missing or out-of-order required section "
        "counts against `structure`. Each quotedJustification must be copied "
        "verbatim from the draft above.",
    )


def _judge_feedback(verdict: Verdict) -> str:
    """The full Judge feedback handed to every per-section revision call."""
    thresholds = rubric.criterion_thresholds()
    lines = [
        "The Judge did not approve the draft. Fix every defect below.",
        "",
        "Reasons:",
    ]
    lines.extend(f"- {_one_line(reason)}" for reason in verdict.reasons)
    if not verdict.reasons:
        lines.append("- (none given)")
    if verdict.perCriterionScores:
        lines += ["", "Per-criterion scores:"]
        for score in verdict.perCriterionScores:
            threshold = thresholds.get(score.criterionId)
            bar = f" (pass >= {threshold})" if threshold is not None else ""
            lines.append(
                f"- {score.criterionId}: {score.score}/{rubric.MAX_SCORE}{bar}"
                f" — {_one_line(score.comment)}"
            )
    return "\n".join(lines)


def _review_report(spec: DocSpec, review: Review, verdict: Verdict) -> str:
    """Assemble the Markdown review report from the Review + verified Verdict."""
    lines = [
        f"# Review report: {spec.title}",
        "",
        f"**Overall verdict:** {'APPROVED' if verdict.approved else 'NOT APPROVED'}",
        "",
        "## Reviewer feedback",
        "",
        review.feedback or "(no feedback provided)",
        "",
        "## Rubric scores",
        "",
    ]
    if verdict.perCriterionScores:
        for score in verdict.perCriterionScores:
            lines.append(
                f"- **{score.criterionId}**: {score.score}/{rubric.MAX_SCORE}"
                f" — {score.comment}"
            )
    else:
        lines.append("- (no per-criterion scores recorded)")
    lines += ["", "## Reasons", ""]
    for reason in verdict.reasons or ["(none)"]:
        lines.append(f"- {reason}")
    return "\n".join(lines)


def _unparsed_review() -> Review:
    """Fail-safe Review when the Reviewer output could not be validated."""
    return Review(
        approved=False,
        feedback="Reviewer output could not be parsed; treating as not approved.",
    )


def _unparsed_verdict() -> Verdict:
    """Fail-safe Verdict when the Judge output could not be validated."""
    return Verdict(
        approved=False,
        perCriterionScores=[],
        reasons=["Judge output could not be parsed; treating as not approved."],
    )


def _verified_verdict(raw: Verdict | None, draft: str, spec: DocSpec) -> Verdict:
    """The only verdict the controller routes on (architecture.md §6.4/§7).

    The Judge's parsed verdict must pass :func:`verify_verdict_quotes` (criterion
    coverage, verbatim quotes, recomputed thresholds) **and**
    :func:`verify_required_structure` (every ``spec.structure`` heading present,
    in order — a no-op when the spec has no structure). An unparseable verdict
    fails safe to not-approved.
    """
    if raw is None:
        return _unparsed_verdict()
    return verify_required_structure(verify_verdict_quotes(raw, draft), draft, spec)


# --- create_mode stages (one Writer call per section) -----------------------


@dataclass(frozen=True, slots=True)
class _CreateRun:
    """What one :func:`create_mode` run threads through its Writer stages."""

    client: OpenRouterClient
    writer: AgentDefinition
    spec: DocSpec
    config: AppConfig
    run_id: str
    trace_dir: Path | None
    research_notes: str

    async def call_writer(self, stage: str, prompt: str) -> str:
        """One instrumented Writer call under this run's shared ``run_id``."""
        run_result = await run_agent(
            self.client,
            agent=self.writer,
            stage=stage,
            run_id=self.run_id,
            prompt=prompt,
            trace_dir=self.trace_dir,
        )
        return run_result.result.output

    async def write_section_body(
        self, stage: str, prompt: str, heading: str, *, index: int
    ) -> str:
        """A cleaned section body, re-requested while it comes back empty.

        One Writer call; if the body is empty/whitespace once cleaned (e.g. the
        Writer returned nothing, or only repeated the heading), the same prompt
        plus a short correction is re-sent, at most
        ``config.max_empty_section_retries`` extra times (negative → 0). Returns
        ``""`` if every attempt was empty; the caller decides what to keep. The
        review/judge loop caps are untouched — this is a bounded inner retry.
        """
        max_attempts = 1 + max(0, self.config.max_empty_section_retries)
        for attempt in range(1, max_attempts + 1):
            request = prompt if attempt == 1 else _join(prompt, _EMPTY_BODY_CORRECTION)
            body = _clean_section_body(await self.call_writer(stage, request), heading)
            if body:
                return body
            logger.warning(
                json.dumps(
                    {
                        "event": "empty_section_body",
                        "run_id": self.run_id,
                        "stage": stage,
                        "section": index + 1,
                        "attempt": attempt,
                        "max_attempts": max_attempts,
                    }
                )
            )
        return ""


async def _plan_outline(run: _CreateRun) -> Outline:
    """Get a validated outline that follows ``spec.structure`` (routing in code).

    The Writer's outline is parsed and validated as :class:`Outline` (with the
    bounded parse retry of :func:`_run_structured`). If ``spec.structure`` is
    set and the outline's headings are not exactly the required ones in order,
    the mismatch is fed back and the outline re-requested, at most
    ``config.max_outline_retries`` extra times; after that — or if no outline
    parses at all — the controller substitutes the required headings itself.
    A matching outline is re-headed with the spec's exact headings (the
    required reference-list section is matched by any reference-list name, so
    it never costs a retry). Without a
    required structure, a Writer-planned reference section is reduced to one,
    re-headed (``REFERENCES_HEADING`` > ``spec.language``) and moved last
    (:func:`_free_reference_section`), and an unparseable outline falls back
    to a single-section outline so the run still completes.
    """
    spec = run.spec
    max_attempts = 1 + max(0, run.config.max_outline_retries)
    correction: str | None = None
    last: Outline | None = None
    for attempt in range(1, max_attempts + 1):
        parsed = await _run_structured(
            run.client,
            agent=run.writer,
            stage=STAGE_OUTLINE,
            run_id=run.run_id,
            prompt=_outline_prompt(spec, run.research_notes, correction=correction),
            schema=Outline,
            trace_dir=run.trace_dir,
        )
        if parsed is None:
            break
        last = parsed
        correction = _structure_mismatch(spec, last, run.config)
        if correction is None:
            if spec.structure:
                return _with_required_headings(spec, last)
            return _free_reference_section(spec, last, run.config)
        logger.warning(
            json.dumps(
                {
                    "event": "outline_structure_mismatch",
                    "run_id": run.run_id,
                    "attempt": attempt,
                    "max_attempts": max_attempts,
                }
            )
        )
    if spec.structure:
        logger.warning(
            json.dumps(
                {
                    "event": "outline_structure_substituted",
                    "run_id": run.run_id,
                    "had_writer_outline": last is not None,
                }
            )
        )
        return _required_outline(spec, last)
    logger.warning(json.dumps({"event": "outline_fallback", "run_id": run.run_id}))
    return _fallback_outline(spec)


def _written_sections(
    spec: DocSpec, outline: Outline, bodies: list[str], config: AppConfig
) -> str:
    slot = _reference_slot(outline, spec, config)
    if all(index == slot for index in range(len(bodies))):
        return "(none yet — this is the first section)"
    return _assemble_body(spec, outline, bodies, config)


async def _draft_sections(run: _CreateRun, outline: Outline) -> list[str]:
    """Draft every non-reference section, one Writer call each, in order.

    An empty body is re-requested (bounded, see
    :meth:`_CreateRun.write_section_body`); if it is still empty after the cap
    it is accepted as is, and the gates judge the bare section.
    """
    slot = _reference_slot(outline, run.spec, run.config)
    bodies: list[str] = []
    for index, section in enumerate(outline.sections):
        if index == slot:
            bodies.append("")
            continue
        written = _written_sections(run.spec, outline, bodies, run.config)
        bodies.append(
            await run.write_section_body(
                STAGE_SECTION,
                _section_prompt(run.spec, outline, run.research_notes, written, index),
                section.heading,
                index=index,
            )
        )
    return bodies


async def _write_references(
    run: _CreateRun, outline: Outline, bodies: list[str]
) -> str:
    """One Writer call for the reference list, from the assembled body + notes."""
    body = _assemble_body(run.spec, outline, bodies, run.config)
    output = await run.call_writer(
        STAGE_REFERENCES,
        _references_prompt(
            run.spec,
            run.research_notes,
            body,
            _references_heading(outline, run.spec, run.config),
        ),
    )
    return _clean_references(output, run.spec, run.config)


async def _revise_sections(
    run: _CreateRun, outline: Outline, bodies: list[str], feedback: str
) -> list[str]:
    """Revise every non-reference section in its own Writer call (never whole).

    Each call gets the full feedback and the current document (with the
    sections already revised in this round), and returns only that section's
    body, so the document cannot silently shrink through a whole rewrite. An
    empty revision is re-requested (bounded); if it is still empty after the
    cap, the section keeps its current body — an empty answer never erases a
    section (the prompt asks for the unchanged body when nothing applies).
    """
    slot = _reference_slot(outline, run.spec, run.config)
    revised = list(bodies)
    for index, section in enumerate(outline.sections):
        if index == slot:
            continue
        document = _assemble_body(run.spec, outline, revised, run.config)
        body = await run.write_section_body(
            STAGE_REVISION,
            _revision_prompt(
                run.spec,
                outline,
                run.research_notes,
                document,
                index,
                revised[index],
                feedback,
            ),
            section.heading,
            index=index,
        )
        if body:
            revised[index] = body
        else:
            logger.warning(
                json.dumps(
                    {
                        "event": "empty_revision_kept_current_body",
                        "run_id": run.run_id,
                        "section": index + 1,
                    }
                )
            )
    return revised


def _log_assembled(run: _CreateRun, outline: Outline, draft: str, rounds: int) -> None:
    logger.info(
        json.dumps(
            {
                "event": "document_assembled",
                "run_id": run.run_id,
                "revision_rounds": rounds,
                "sections": len(outline.sections),
                "draft_chars": len(draft),
            }
        )
    )


# --- The two deterministic workflows (architecture.md §2) -----------------


async def create_mode(
    spec: DocSpec,
    client: OpenRouterClient,
    config: AppConfig,
    *,
    agents: dict[str, AgentDefinition] | None = None,
) -> CreateResult:
    """Generate the whole document end-to-end, unattended (architecture.md §2.1).

    Produces every section of ``spec`` — the full paper for ``docType "paper"``,
    or one thesis chapter — as Researcher → structured Outline (checked against
    ``spec.structure``) → one Writer call per section → one references call →
    assembly in code (see the module docstring). Routing is entirely in code.
    One ``run_id`` (via :func:`new_run_id`) is threaded through every
    :func:`run_agent` call. The Reviewer↔Writer and Judge↔Writer loops are
    bounded by the integer counters ``config.max_review_passes`` /
    ``config.max_judge_retries`` (§6.1), and every rejection is handled by a
    per-section revision round (one Writer call per section, then regenerated
    references and re-assembly) — never a whole-document rewrite. A Judge
    rejection after the cap does not loop or prompt a human — the run renders
    the draft and returns a :class:`CreateResult` recording the unapproved
    verdict (§6.2). The Judge verdict is only an approval after
    :func:`verify_verdict_quotes`, the recomputed thresholds and
    :func:`verify_required_structure` (§6.4/§7).
    """
    if agents is None:
        agents = build_agents(config, client)
    run_id = new_run_id()
    trace_dir = config.trace_dir

    research = await run_agent(
        client,
        agent=agents["researcher"],
        stage=STAGE_RESEARCHER,
        run_id=run_id,
        prompt=_research_prompt(spec),
        trace_dir=trace_dir,
    )
    run = _CreateRun(
        client=client,
        writer=agents["writer"],
        spec=spec,
        config=config,
        run_id=run_id,
        trace_dir=trace_dir,
        research_notes=research.result.output,
    )

    outline = await _plan_outline(run)
    bodies = await _draft_sections(run, outline)
    references = await _write_references(run, outline, bodies)
    draft = _assemble_document(spec, outline, bodies, references, config)
    revision_rounds = 0
    _log_assembled(run, outline, draft, revision_rounds)

    async def revise(feedback: str) -> str:
        """One per-section revision round → regenerated references → re-assembly."""
        nonlocal bodies, revision_rounds
        bodies = await _revise_sections(run, outline, bodies, feedback)
        revised_references = await _write_references(run, outline, bodies)
        revision_rounds += 1
        revised_draft = _assemble_document(
            spec, outline, bodies, revised_references, config
        )
        _log_assembled(run, outline, revised_draft, revision_rounds)
        return revised_draft

    # Reviewer <-> Writer loop, capped at MAX_REVIEW_PASSES (integer counter).
    review: Review | None = None
    review_passes = 0
    while review_passes < config.max_review_passes:
        review_passes += 1
        review = await _run_structured(
            client,
            agent=agents["reviewer"],
            stage=STAGE_REVIEWER,
            run_id=run_id,
            prompt=_review_prompt(spec, draft),
            schema=Review,
            trace_dir=trace_dir,
        )
        if review is None:
            review = _unparsed_review()
        if review.approved or review_passes >= config.max_review_passes:
            break
        draft = await revise(review.feedback)

    # Judge <-> Writer loop, capped at MAX_JUDGE_RETRIES (integer counter).
    verdict = _unparsed_verdict()
    judge_passes = 0
    while judge_passes < config.max_judge_retries:
        judge_passes += 1
        raw_verdict = await _run_structured(
            client,
            agent=agents["judge"],
            stage=STAGE_JUDGE,
            run_id=run_id,
            prompt=_judge_prompt(spec, draft),
            schema=Verdict,
            trace_dir=trace_dir,
        )
        # Route on the code-verified verdict, never the model's self-report.
        verdict = _verified_verdict(raw_verdict, draft, spec)
        if verdict.approved or judge_passes >= config.max_judge_retries:
            break
        draft = await revise(_judge_feedback(verdict))

    if not verdict.approved:
        logger.warning(
            json.dumps(
                {
                    "event": "create_shipped_unapproved",
                    "run_id": run_id,
                    "review_passes": review_passes,
                    "judge_passes": judge_passes,
                    "reasons": verdict.reasons,
                }
            )
        )

    output_path = render_to_format(draft, spec, config.output_dir)
    logger.info(
        json.dumps(
            {
                "event": "create_complete",
                "run_id": run_id,
                "approved": verdict.approved,
                "output_path": str(output_path),
            }
        )
    )
    return CreateResult(
        run_id=run_id,
        output_path=output_path,
        approved=verdict.approved,
        verdict=verdict,
        review=review,
        review_passes=review_passes,
        judge_passes=judge_passes,
        outline=outline,
        draft=draft,
    )


async def review_mode(
    document: str,
    spec: DocSpec,
    client: OpenRouterClient,
    config: AppConfig,
    *,
    document_name: str | None = None,
    agents: dict[str, AgentDefinition] | None = None,
) -> ReviewResult:
    """Grade an existing document and render a review report (architecture §2.2).

    Reviewer (structured critique) → Judge (verdict, quotes verified against
    ``document`` and, when the spec has a ``structure``, its required headings
    checked by :func:`verify_required_structure`) → assemble a Markdown report →
    render. There is **no Writer and no revision loop** — the human owns the
    document; the pipeline only assesses it. One ``run_id`` is threaded through
    both stages.
    """
    if agents is None:
        agents = build_agents(config, client)
    run_id = new_run_id()
    trace_dir = config.trace_dir

    review = await _run_structured(
        client,
        agent=agents["reviewer"],
        stage=STAGE_REVIEWER,
        run_id=run_id,
        prompt=_review_prompt(spec, document),
        schema=Review,
        trace_dir=trace_dir,
    )
    if review is None:
        review = _unparsed_review()

    raw_verdict = await _run_structured(
        client,
        agent=agents["judge"],
        stage=STAGE_JUDGE,
        run_id=run_id,
        prompt=_judge_prompt(spec, document),
        schema=Verdict,
        trace_dir=trace_dir,
    )
    verdict = _verified_verdict(raw_verdict, document, spec)

    report = _review_report(spec, review, verdict)
    name = document_name if document_name is not None else spec.title
    output_path = render_to_format(
        report, spec, config.output_dir, name_hint=f"review-report-{name}"
    )
    logger.info(
        json.dumps(
            {
                "event": "review_complete",
                "run_id": run_id,
                "approved": verdict.approved,
                "output_path": str(output_path),
            }
        )
    )
    return ReviewResult(
        run_id=run_id,
        output_path=output_path,
        approved=verdict.approved,
        review=review,
        verdict=verdict,
    )


__all__ = [
    "DEFAULT_MAX_PARSE_RETRIES",
    "RUN_AGENT_EVENT",
    "AgentRunResult",
    "CreateResult",
    "ReviewResult",
    "create_mode",
    "new_run_id",
    "review_mode",
    "run_agent",
]
