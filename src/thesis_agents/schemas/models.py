"""Pydantic models crossing layer boundaries (architecture.md §8).

These are the input/output contracts shared by the CLI, controller and agents:

- :class:`DocSpec` — the input contract validated at the CLI boundary (or at
  ``chat`` confirmation). ``docType`` is ``"paper"`` (the whole paper, option 1)
  or ``"thesis-chapter"`` (one chapter, option 2); the optional ``structure`` /
  ``rules`` / ``context`` fields are filled mainly by ``chat`` mode.
- :class:`SectionSpec` — one required section of a :class:`DocSpec` structure.
- :class:`Outline` / :class:`OutlineSection` — the Writer's structured outline,
  which drives one drafting call per section.
- :class:`IntakeTurn` — the Intake agent's structured reply in ``chat`` mode.
- :class:`Review` — the Reviewer's structured verdict.
- :class:`Verdict` / :class:`CriterionScore` — the Judge's structured rubric
  verdict, whose quotes are machine-verified downstream.

Per architecture §4 these models carry **no behavior beyond validation**: they
declare fields, enforce enums/types/constraints (including the cross-field
rules expressed as Pydantic model validators), and expose their JSON schema via
Pydantic's built-in :meth:`~pydantic.BaseModel.model_json_schema`. They read no
environment and do no I/O. Field names are kept **verbatim** from §8 (the
camelCase names ``docType``, ``targetWords``, ``perCriterionScores``,
``quotedJustification``, ``criterionId``, ``isComplete`` are the wire contract
downstream features and the agent prompts agree on), so no aliasing is used.

Section headings are **plain at the boundary**: ``SectionSpec.heading`` and
``OutlineSection.heading`` are normalized by :func:`plain_heading` (a
validation-only normalizer) so no Markdown heading/emphasis markup can reach
the controller's ``## <heading>`` lines or the required-structure gate.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    StringConstraints,
    model_validator,
)

#: Document types (architecture §8): ``paper`` is the whole paper (option 1,
#: ``create`` from a DocSpec file); ``thesis-chapter`` is one chapter
#: (option 2, produced via ``chat``).
DocType = Literal["paper", "thesis-chapter"]

#: Output formats: ``docx`` is implemented; ``pptx`` is a documented stub.
DocFormat = Literal["docx", "pptx"]

#: Rubric score bounds (architecture §7: each criterion scored 0..5).
MIN_SCORE = 0
MAX_SCORE = 5

#: An ATX opening sequence: a run of ``#`` followed by whitespace or the end
#: (CommonMark: ``#Tag`` is text, not a heading marker, so it is kept).
_ATX_OPEN_RE = re.compile(r"^#+(?:\s+|$)")
#: An ATX closing sequence: whitespace then a run of ``#`` at the end
#: (CommonMark: ``C#`` keeps its ``#`` because no space precedes it).
_ATX_CLOSE_RE = re.compile(r"\s+#+$")
#: Emphasis markers removed when they wrap the whole heading, longest first.
_EMPHASIS_WRAPPERS = ("**", "__", "*", "_")
#: Characters that carry no heading text on their own (pure markup).
_MARKUP_ONLY_CHARS = "#*_"
#: A leading section enumerator and the text after it: Arabic ``1`` / ``1.`` /
#: ``2.3`` / ``2.3.`` / ``1)`` or Roman ``IV.`` / ``IV)`` (Roman needs the
#: ``.``/``)`` so a word such as "I" or "Mix" is never taken for a number).
#: A hyphen / en dash may follow the enumerator — the dot-dash numbering
#: ``1.-`` / ``IV.-`` (also ``1 -``, ``IV. -``), which the heading comparison
#: reads as part of the number.
_ENUMERATED_RE = re.compile(
    r"^((?:\d+(?:\.\d+)*[.)]?|[IVXLCDMivxlcdm]+[.)])(?:\s*[-–])?\s+)(.+)$"
)


def _unwrap_emphasis(text: str) -> str:
    """Remove one emphasis pair wrapping the whole of ``text``, if any.

    Not when the marker also occurs inside (``**a** and **b**`` is kept).
    """
    for marker in _EMPHASIS_WRAPPERS:
        size = len(marker)
        inner = text[size:-size]
        if (
            len(text) >= 2 * size
            and text.startswith(marker)
            and text.endswith(marker)
            and marker not in inner
        ):
            return inner.strip()
    return text


def _unwrap_enumerated_emphasis(text: str) -> str:
    """``1. **Introducción**`` → ``1. Introducción`` (the enumerator is kept)."""
    match = _ENUMERATED_RE.match(text)
    if match is None:
        return text
    prefix, rest = match.groups()
    unwrapped = _unwrap_emphasis(rest)
    if unwrapped == rest or not unwrapped:
        return text
    return prefix + unwrapped


def plain_heading(text: str) -> str:
    """Return ``text`` as a plain one-line heading; ``""`` if nothing remains.

    The validation normalizer behind :data:`PlainHeading` (architecture §4: a
    validator, no other behavior). Rule, repeated until stable:

    1. every whitespace run (newlines included) collapses to one space, and
       surrounding whitespace is stripped;
    2. a leading ATX marker run (``#``…, followed by whitespace) is removed;
    3. a closing ATX run (whitespace, then ``#``… at the end) is removed;
    4. one emphasis pair wrapping the *whole* heading — ``**x**``, ``__x__``,
       ``*x*``, ``_x_`` — is removed (not when the marker also occurs inside,
       so ``**a** and **b**`` is left intact);
    5. likewise one emphasis pair wrapping everything after a leading section
       enumerator (``1. **Introducción**`` → ``1. Introducción``,
       ``IV. _Resultados_`` → ``IV. Resultados``, and with the dot-dash
       numbering ``I.- **Resultados**`` → ``I.- Resultados``); the enumerator
       stays.

    A heading made only of markup characters (``**``, ``##``, ``_``) yields
    ``""``. The controller and the structure gate apply this same function to
    free-text headings (Writer output, review-mode drafts), so the boundary,
    the controller and the gate can never strip differently.
    """
    plain = " ".join(text.split())
    previous = None
    while plain != previous:
        previous = plain
        plain = _ATX_OPEN_RE.sub("", plain)
        plain = _ATX_CLOSE_RE.sub("", plain).strip()
        plain = _unwrap_enumerated_emphasis(_unwrap_emphasis(plain))
    if not plain.strip(_MARKUP_ONLY_CHARS + " "):
        return ""
    return plain


def _require_plain_heading(text: str) -> str:
    """Validation only: make ``text`` plain; reject a markup-only heading."""
    plain = plain_heading(text)
    if not plain:
        raise ValueError(
            "heading is empty once Markdown heading/emphasis markers are removed"
        )
    return plain


#: A plain, non-empty, one-line heading (see :func:`plain_heading`). The raw
#: input must still contain a non-whitespace character (kept in the JSON schema).
PlainHeading = Annotated[
    str,
    StringConstraints(min_length=1, pattern=r"\S"),
    AfterValidator(_require_plain_heading),
]


class Chapter(BaseModel):
    """The chapter a :class:`DocSpec` targets (architecture §8: ``chapter``)."""

    number: int = Field(ge=0)
    title: str


class SectionSpec(BaseModel):
    """One required section of a :class:`DocSpec` ``structure`` (§8).

    ``heading`` is made plain (:func:`plain_heading`): ``"**Methods**"`` →
    ``"Methods"``, ``"## Results ##"`` → ``"Results"``; a heading with no text
    left (``"**"``) is a validation error. ``targetWords`` is optional; when set
    it must be positive.
    """

    heading: PlainHeading
    guidance: str = ""
    targetWords: int | None = Field(default=None, gt=0)


class DocSpec(BaseModel):
    """The pipeline's input contract (architecture §8).

    Validated at the CLI boundary (or at ``chat`` confirmation) before any
    pipeline model call (conventions §6). ``chapter`` is required when
    ``docType == "thesis-chapter"`` and may be absent for ``"paper"``. The
    ``structure`` / ``rules`` / ``context`` fields default to empty, so every
    pre-existing DocSpec JSON validates unchanged.
    """

    title: str
    docType: DocType
    format: DocFormat
    language: str
    chapter: Chapter | None = None
    audience: str
    targetWords: int = Field(gt=0)
    citationStyle: str
    requirements: list[str]
    notes: str
    structure: list[SectionSpec] = Field(default_factory=list)
    rules: list[str] = Field(default_factory=list)
    context: str = ""

    @model_validator(mode="after")
    def _require_chapter_for_thesis_chapter(self) -> Self:
        """Validation only: a ``thesis-chapter`` spec must name its chapter."""
        if self.docType == "thesis-chapter" and self.chapter is None:
            raise ValueError("chapter is required when docType is 'thesis-chapter'")
        return self


class OutlineSection(BaseModel):
    """One section of the Writer's structured :class:`Outline` (§8).

    ``heading`` is made plain exactly like :attr:`SectionSpec.heading`.
    """

    heading: PlainHeading
    points: list[str]
    targetWords: int = Field(gt=0)


class Outline(BaseModel):
    """The Writer's structured outline (§8); at least one section."""

    sections: list[OutlineSection] = Field(min_length=1)


class IntakeTurn(BaseModel):
    """One structured Intake reply in ``chat`` mode (§8).

    ``isComplete = true`` requires a ``spec``; an incomplete turn may carry a
    draft spec or none at all.
    """

    message: str
    isComplete: bool
    spec: DocSpec | None = None

    @model_validator(mode="after")
    def _require_spec_when_complete(self) -> Self:
        """Validation only: a completed intake must deliver its DocSpec."""
        if self.isComplete and self.spec is None:
            raise ValueError("spec is required when isComplete is true")
        return self


class CriterionScore(BaseModel):
    """One rubric criterion's score plus its verbatim justifying quote."""

    criterionId: str
    score: int = Field(ge=MIN_SCORE, le=MAX_SCORE)
    quotedJustification: str
    comment: str


class Review(BaseModel):
    """The Reviewer's structured output (architecture §8)."""

    approved: bool
    feedback: str


class Verdict(BaseModel):
    """The Judge's structured rubric verdict (architecture §8)."""

    approved: bool
    perCriterionScores: list[CriterionScore]
    reasons: list[str]
