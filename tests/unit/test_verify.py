"""Unit tests for the code-side verdict gate (features 7, 12, 16; architecture §6.4/§7).

Pure in-memory checks: no network, no filesystem, no env. Every test asserts the
concrete recomputed ``approved`` and, where relevant, that a human-readable
voiding reason was appended.
"""

from __future__ import annotations

import pytest

from thesis_agents.core import rubric
from thesis_agents.core.verify import (
    MIN_QUOTE_CHARS,
    _normalize_heading,
    normalize_heading,
    verify_required_structure,
    verify_verdict_quotes,
)
from thesis_agents.schemas.models import CriterionScore, DocSpec, SectionSpec, Verdict

# A draft long enough that each quote below appears verbatim within it.
DRAFT = (
    "This chapter grounds every claim in the provided sources without fabrication. "
    "The reference list follows APA 7th edition with full in-text parity. "
    "The scope stays faithful to the source-of-truth and the DocSpec requirements. "
    "The structure follows the approved outline with coherent headings. "
    "Each argument is developed with evidence rather than merely asserted. "
    "The style keeps a formal academic register with consistent citations."
)

_QUOTES = {
    "grounding": "grounds every claim in the provided sources without fabrication",
    "references": "reference list follows APA 7th edition with full in-text parity",
    "scope": "scope stays faithful to the source-of-truth and the DocSpec requirements",
    "structure": "structure follows the approved outline with coherent headings",
    "argument": "argument is developed with evidence rather than merely asserted",
    "style": "style keeps a formal academic register with consistent citations",
}


def _passing_scores() -> list[CriterionScore]:
    thresholds = rubric.criterion_thresholds()
    return [
        CriterionScore(
            criterionId=cid,
            score=thresholds[cid],
            quotedJustification=_QUOTES[cid],
            comment=f"ok: {cid}",
        )
        for cid in rubric.criterion_ids()
    ]


def _verdict(scores: list[CriterionScore], *, approved: bool = True) -> Verdict:
    return Verdict(approved=approved, perCriterionScores=scores, reasons=[])


def test_valid_verdict_stays_approved_with_no_added_reason() -> None:
    result = verify_verdict_quotes(_verdict(_passing_scores()), DRAFT)
    assert result.approved is True
    assert result.reasons == []


def test_fabricated_quote_voids_verdict() -> None:
    scores = _passing_scores()
    scores[0] = CriterionScore(
        criterionId="grounding",
        score=5,
        quotedJustification="this exact sentence never appears in the draft text",
        comment="fabricated",
    )
    result = verify_verdict_quotes(_verdict(scores), DRAFT)
    assert result.approved is False
    assert any("grounding" in r and "verbatim" in r for r in result.reasons)


def test_missing_criterion_voids_verdict() -> None:
    scores = [s for s in _passing_scores() if s.criterionId != "style"]
    result = verify_verdict_quotes(_verdict(scores), DRAFT)
    assert result.approved is False
    assert any("not scored" in r and "style" in r for r in result.reasons)


def test_unknown_criterion_voids_verdict() -> None:
    scores = _passing_scores()
    scores.append(
        CriterionScore(
            criterionId="creativity",
            score=5,
            quotedJustification="grounds every claim in the provided sources without",
            comment="not a rubric criterion",
        )
    )
    result = verify_verdict_quotes(_verdict(scores), DRAFT)
    assert result.approved is False
    assert any("unknown criterionId" in r and "creativity" in r for r in result.reasons)


def test_duplicate_criterion_voids_verdict() -> None:
    scores = _passing_scores()
    scores.append(scores[0])  # duplicate "grounding"
    result = verify_verdict_quotes(_verdict(scores), DRAFT)
    assert result.approved is False
    assert any("duplicate criterionId" in r for r in result.reasons)


def test_single_subthreshold_score_flips_approved_via_recompute() -> None:
    scores = _passing_scores()
    # grounding threshold is 4; score 3 must fail even though model said approved.
    scores[0] = CriterionScore(
        criterionId="grounding",
        score=3,
        quotedJustification=_QUOTES["grounding"],
        comment="below threshold",
    )
    # Model self-reports approved=True; the recompute must override it.
    result = verify_verdict_quotes(_verdict(scores, approved=True), DRAFT)
    assert result.approved is False
    assert any("thresholds failed" in r and "grounding" in r for r in result.reasons)


def test_too_short_quote_voids_verdict() -> None:
    scores = _passing_scores()
    scores[0] = CriterionScore(
        criterionId="grounding",
        score=5,
        quotedJustification="x" * (MIN_QUOTE_CHARS - 1),
        comment="too short",
    )
    result = verify_verdict_quotes(_verdict(scores), DRAFT)
    assert result.approved is False
    assert any("too short" in r and "grounding" in r for r in result.reasons)


def test_quote_with_line_break_still_matches_after_normalization() -> None:
    scores = _passing_scores()
    # Same words as the draft, but wrapped across lines with extra spaces.
    scores[0] = CriterionScore(
        criterionId="grounding",
        score=4,
        quotedJustification=(
            "grounds every claim\nin the   provided sources\nwithout fabrication"
        ),
        comment="reformatted whitespace",
    )
    result = verify_verdict_quotes(_verdict(scores), DRAFT)
    assert result.approved is True
    assert result.reasons == []


def test_original_reasons_are_preserved() -> None:
    verdict = Verdict(
        approved=False,
        perCriterionScores=_passing_scores(),
        reasons=["pre-existing note from the judge"],
    )
    result = verify_verdict_quotes(verdict, DRAFT)
    assert result.approved is True
    assert result.reasons == ["pre-existing note from the judge"]


def test_input_verdict_is_not_mutated() -> None:
    verdict = _verdict(_passing_scores())
    before = list(verdict.reasons)
    verify_verdict_quotes(verdict, "unrelated draft text with nothing matching")
    assert verdict.reasons == before
    assert verdict.approved is True


# --- verify_required_structure (feature 12) ---------------------------------

REQUIRED = ["Introduction", "Methodology", "Results", "Discussion"]


def _spec(*headings: str) -> DocSpec:
    return DocSpec(
        title="Structured paper",
        docType="paper",
        format="docx",
        language="en",
        audience="thesis examiners",
        targetWords=3000,
        citationStyle="APA 7",
        requirements=[],
        notes="",
        structure=[SectionSpec(heading=heading) for heading in headings],
    )


def _doc(*heading_lines: str) -> str:
    """A Markdown draft with each heading line followed by a body paragraph."""
    return "\n\n".join(
        f"{line}\n\nBody text for this section." for line in heading_lines
    )


def _missing(heading: str) -> str:
    return (
        f"Verdict voided: required section heading '{heading}' is missing "
        "from the draft (expected as a #, ## or ### Markdown heading)."
    )


def _out_of_order(heading: str, position: int, total: int) -> str:
    return (
        f"Verdict voided: required section heading '{heading}' is out of "
        f"order (required position {position} of {total})."
    )


def test_verify_required_structure_all_present_in_order_stays_approved() -> None:
    draft = _doc(
        "# Structured paper",
        "## Introduction",
        "### Background",  # extra subsection between required headings is fine
        "## Methodology",
        "## Results",
        "## Discussion",
        "## References",
    )
    verdict = _verdict(_passing_scores())
    result = verify_required_structure(verdict, draft, _spec(*REQUIRED))
    assert result.approved is True
    assert result.reasons == []
    assert result.perCriterionScores == verdict.perCriterionScores


def test_verify_required_structure_missing_heading_voids_with_heading_named() -> None:
    draft = _doc("## Introduction", "## Methodology", "## Discussion")
    result = verify_required_structure(
        _verdict(_passing_scores()), draft, _spec(*REQUIRED)
    )
    assert result.approved is False
    assert result.reasons == [_missing("Results")]


def test_verify_required_structure_each_missing_heading_gets_a_reason() -> None:
    draft = _doc("## Introduction", "## Discussion")
    result = verify_required_structure(
        _verdict(_passing_scores()), draft, _spec(*REQUIRED)
    )
    assert result.approved is False
    assert result.reasons == [_missing("Methodology"), _missing("Results")]


def test_verify_required_structure_out_of_order_voids() -> None:
    draft = _doc("## Introduction", "## Results", "## Methodology", "## Discussion")
    result = verify_required_structure(
        _verdict(_passing_scores()), draft, _spec(*REQUIRED)
    )
    assert result.approved is False
    assert result.reasons == [_out_of_order("Results", 3, 4)]


def test_verify_required_structure_out_of_order_names_only_moved_heading() -> None:
    # Introduction moved to the end: only it is misplaced, not the three
    # headings it jumped over (minimal attribution via the LCS).
    draft = _doc("## Methodology", "## Results", "## Discussion", "## Introduction")
    result = verify_required_structure(
        _verdict(_passing_scores()), draft, _spec(*REQUIRED)
    )
    assert result.approved is False
    assert result.reasons == [_out_of_order("Introduction", 1, 4)]


def test_verify_required_structure_numbering_and_case_differences_still_match() -> None:
    draft = _doc(
        "# 1 INTRODUCTION",
        "## 2. Methodology",
        "###   2.3.   results  ",
        "## Discussion",
    )
    spec = _spec("introduction", "methodology", "Results", "4. Discussion")
    result = verify_required_structure(_verdict(_passing_scores()), draft, spec)
    assert result.approved is True
    assert result.reasons == []


@pytest.mark.parametrize(
    "heading_line",
    [
        "## 2 Methodology",
        "## 2. Methodology",
        "## 2.3 Methodology",
        "## 2.3. Methodology",
    ],
)
def test_verify_required_structure_ignores_leading_section_numbers(
    heading_line: str,
) -> None:
    result = verify_required_structure(
        _verdict(_passing_scores()), _doc(heading_line), _spec("Methodology")
    )
    assert result.approved is True
    assert result.reasons == []


def test_verify_required_structure_number_glued_to_word_is_not_stripped() -> None:
    # "3D" is part of the heading text, not a section number.
    draft = _doc("## D Reconstruction")
    result = verify_required_structure(
        _verdict(_passing_scores()), draft, _spec("3D Reconstruction")
    )
    assert result.approved is False
    assert result.reasons == [_missing("3D Reconstruction")]


def test_verify_required_structure_empty_structure_is_noop() -> None:
    approved = _verdict(_passing_scores())
    approved_result = verify_required_structure(approved, "no headings at all", _spec())
    assert approved_result.approved is True
    assert approved_result.reasons == []

    rejected = Verdict(
        approved=False, perCriterionScores=_passing_scores(), reasons=["judge: weak"]
    )
    rejected_result = verify_required_structure(rejected, "no headings", _spec())
    assert rejected_result.approved is False
    assert rejected_result.reasons == ["judge: weak"]


def test_verify_required_structure_rejected_verdict_stays_rejected() -> None:
    complete = _doc(*(f"## {heading}" for heading in REQUIRED))
    rejected = Verdict(
        approved=False, perCriterionScores=_passing_scores(), reasons=["judge: weak"]
    )
    # Structure fully satisfied: still rejected, no reason added.
    result = verify_required_structure(rejected, complete, _spec(*REQUIRED))
    assert result.approved is False
    assert result.reasons == ["judge: weak"]

    # Structure broken too: still rejected, the structure reason is appended.
    partial = _doc("## Introduction", "## Methodology", "## Results")
    result = verify_required_structure(rejected, partial, _spec(*REQUIRED))
    assert result.approved is False
    assert result.reasons == ["judge: weak", _missing("Discussion")]


def test_verify_required_structure_non_heading_mentions_do_not_count() -> None:
    draft = (
        "## Introduction\n\nThe Methodology section follows.\n\n"
        "#### Methodology\n\n"  # level 4 is not a #/##/### heading
        "##Methodology\n\n"  # no space after the hashes: not a heading
        "- Methodology\n"
    )
    result = verify_required_structure(
        _verdict(_passing_scores()), draft, _spec("Introduction", "Methodology")
    )
    assert result.approved is False
    assert result.reasons == [_missing("Methodology")]


def test_verify_required_structure_repeated_heading_needs_each_occurrence() -> None:
    # "Summary" is required twice but appears once (after Methods): only the
    # first, unmatched occurrence is reported, and as missing.
    draft = _doc("## Methods", "## Summary")
    spec = _spec("Summary", "Methods", "Summary")
    result = verify_required_structure(_verdict(_passing_scores()), draft, spec)
    assert result.approved is False
    assert result.reasons == [_missing("Summary")]


def test_verify_required_structure_input_verdict_is_not_mutated() -> None:
    verdict = _verdict(_passing_scores())
    result = verify_required_structure(verdict, "no headings", _spec(*REQUIRED))
    assert result.approved is False
    assert verdict.approved is True
    assert verdict.reasons == []


def test_verify_required_structure_composes_after_quote_check() -> None:
    # Quotes and thresholds pass, so verify_verdict_quotes approves; the
    # structure gate then voids it because "Discussion" is missing.
    draft = "## Introduction\n\n## Methodology\n\n## Results\n\n" + DRAFT
    quoted = verify_verdict_quotes(_verdict(_passing_scores()), draft)
    assert quoted.approved is True
    result = verify_required_structure(quoted, draft, _spec(*REQUIRED))
    assert result.approved is False
    assert result.reasons == [_missing("Discussion")]


# --- normalize_heading: the public, shared heading rule (feature 16) --------


@pytest.mark.parametrize(
    ("heading", "key"),
    [
        ("Metodología", "metodologia"),
        ("  2.3.  METODOLOGÍA  ", "metodologia"),
        ("INTRODUCCION", "introduccion"),
        ("Referencias   bibliográficas", "referencias bibliograficas"),
        ("Diseño del estudio", "diseno del estudio"),
        ("Referências", "referencias"),
        ("ﬁnal remarks", "final remarks"),
        ("3D Reconstruction", "3d reconstruction"),
    ],
)
def test_normalize_heading_folds_case_accents_whitespace_and_numbering(
    heading: str, key: str
) -> None:
    assert normalize_heading(heading) == key


def test_normalize_heading_private_name_is_an_alias() -> None:
    assert _normalize_heading is normalize_heading


def test_verify_required_structure_is_accent_insensitive() -> None:
    draft = _doc(
        "# Tesis",
        "## INTRODUCCION",
        "## 2. Metodologia",
        "## Referencias Bibliograficas",
    )
    spec = _spec("Introducción", "Metodología", "Referencias bibliográficas")

    result = verify_required_structure(_verdict(_passing_scores()), draft, spec)

    assert result.approved is True
    assert result.reasons == []


def test_verify_required_structure_accent_folding_does_not_hide_missing() -> None:
    draft = _doc("## Introducción", "## Método", "## Referencias")
    spec = _spec("Introducción", "Metodología", "Referencias")

    result = verify_required_structure(_verdict(_passing_scores()), draft, spec)

    assert result.approved is False
    assert result.reasons == [_missing("Metodología")]


def test_quote_check_stays_accent_sensitive() -> None:
    """Accent folding is for headings only: quotes must remain verbatim."""
    draft = DRAFT + " La metodología es rigurosa y está bien fundamentada."
    scores = _passing_scores()
    scores[0] = CriterionScore(
        criterionId="grounding",
        score=5,
        quotedJustification="La metodologia es rigurosa y esta bien fundamentada",
        comment="accents dropped by the model",
    )

    result = verify_verdict_quotes(_verdict(scores), draft)

    assert result.approved is False
    assert any("grounding" in r and "verbatim" in r for r in result.reasons)


@pytest.mark.parametrize(
    "heading_lines",
    [
        ("## **Introducción**", "## Metodología ##", "## __Referencias__"),
        ("## 1. **Introducción**", "### 2. *Metodología* ###", "## REFERENCIAS ##"),
    ],
)
def test_verify_required_structure_makes_draft_headings_plain(
    heading_lines: tuple[str, ...],
) -> None:
    """Review mode: a human document's emphasis/closing hashes are not 'missing'."""
    spec = _spec("Introducción", "Metodología", "Referencias")

    result = verify_required_structure(
        _verdict(_passing_scores()), _doc(*heading_lines), spec
    )

    assert result.approved is True
    assert result.reasons == []


def test_verify_required_structure_ignores_markup_only_draft_headings() -> None:
    draft = _doc("## **", "## Introducción", "### ## ##")
    spec = _spec("Introducción", "Conclusiones")

    result = verify_required_structure(_verdict(_passing_scores()), draft, spec)

    assert result.approved is False
    assert result.reasons == [_missing("Conclusiones")]
