"""Unit tests for the code-side verdict gate (features 7, 12, 16, 17; §6.4/§7).

Pure in-memory checks: no network, no filesystem, no env. Every test asserts the
concrete recomputed ``approved`` and, where relevant, that a human-readable
voiding reason was appended. Feature 17 adds the Roman section-number rule and
the dot-dash delimiter (``I.-``, ``1.-``) of ``normalize_heading``: what it
drops, what it leaves intact, and that a missing required heading is still
reported.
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


# --- Roman section numbers and the dot-dash delimiter (feature 17) -----------


@pytest.mark.parametrize(
    ("heading", "key"),
    [
        # The acceptance examples, then every delimiter.
        ("I. INTRODUCCIÓN", "introduccion"),
        ("VI. Referencias bibliográficas", "referencias bibliograficas"),
        ("VI. REFERENCIAS BIBLIOGRÁFICAS", "referencias bibliograficas"),
        ("IV) Resultados", "resultados"),
        ("II: Marco teórico", "marco teorico"),
        ("III - Metodología", "metodologia"),
        ("V – Discusión", "discusion"),
        # The dot-dash delimiter, after a Roman or an Arabic number.
        ("I.- INTRODUCCIÓN", "introduccion"),
        ("VI.- Referencias bibliográficas", "referencias bibliograficas"),
        ("1.- Introducción", "introduccion"),
        ("2.3.- Marco teórico", "marco teorico"),
        # Its neighbours: an en dash; whitespace between the dot and the dash.
        ("I.– Alcance", "alcance"),
        ("I. - Alcance", "alcance"),
        ("1.– Alcance", "alcance"),
        ("1. - Alcance", "alcance"),
        # These two already shared the key of "1.- Alcance" ("- alcance")
        # before feature 17, so they have to follow it.
        ("1 - Alcance", "alcance"),
        ("- Alcance", "alcance"),
        # No whitespace after the dash: the Arabic number goes, as it always
        # did, and the dash stays.
        ("1.-Alcance", "-alcance"),
        # Both ends of the range, lower case, surrounding whitespace.
        ("X. Anexos", "anexos"),
        ("XXXIX. Glosario", "glosario"),
        ("xiv) conclusiones", "conclusiones"),
        ("  VII.   RECOMENDACIONES ", "recomendaciones"),
        # Applied to the result of the Arabic rule: both numbers go.
        ("2. IV. Resultados", "resultados"),
        ("2.- IV. Resultados", "resultados"),
        # Only ONE Roman number is dropped.
        ("I. II. Alcance", "ii. alcance"),
        ("V. I.- Alcance", "i.- alcance"),
        # Documented loose side: a one-word I / V / X before a delimiter cannot
        # be told from section 1 / 5 / 10, so it is read as a number.
        ("I: a memoir", "a memoir"),
        ("V. cholerae", "cholerae"),
        ("X - Ray analysis", "ray analysis"),
        ("VI - editor notes", "editor notes"),
    ],
)
def test_normalize_heading_drops_section_number_before_delimiter(
    heading: str, key: str
) -> None:
    assert normalize_heading(heading) == key


@pytest.mark.parametrize(
    ("heading", "key"),
    [
        # No delimiter: never a section number (the acceptance list).
        ("I am", "i am"),
        ("Vida útil", "vida util"),
        ("Mix design", "mix design"),
        ("Civil works", "civil works"),
        ("DCL", "dcl"),
        ("DCL en pavimentos", "dcl en pavimentos"),
        ("IV Resultados", "iv resultados"),
        ("V", "v"),
        # A delimiter with no heading text after it.
        ("IV.", "iv."),
        ("I:", "i:"),
        ("V -", "v -"),
        ("I.-", "i.-"),
        # Not well-formed numerals.
        ("IIII. Anexos", "iiii. anexos"),
        ("VX. Anexos", "vx. anexos"),
        ("IC. Anexos", "ic. anexos"),
        ("IIX) Anexos", "iix) anexos"),
        ("XXXX. Anexos", "xxxx. anexos"),
        # 40 and above (L, C, D, M): letter enumerators, genera, abbreviations.
        ("XL. Anexos", "xl. anexos"),
        ("C. Resultados", "c. resultados"),
        ("D. Métodos", "d. metodos"),
        ("L. plantarum", "l. plantarum"),
        ("MIX: diseño de mezcla", "mix: diseno de mezcla"),
        ("CV: resultados", "cv: resultados"),
        ("DCL. Ensayo", "dcl. ensayo"),
        ("XL.- Anexos", "xl.- anexos"),
        ("MIX.- diseño de mezcla", "mix.- diseno de mezcla"),
        # Delimiter glued to the text; a dash with no whitespace after it, or
        # none before it when it does not follow the dot.
        ("I.A. generativa", "i.a. generativa"),
        ("i.e. the method", "i.e. the method"),
        ("X.509 certificates", "x.509 certificates"),
        ("IV.Resultados", "iv.resultados"),
        ("I.-Alcance", "i.-alcance"),
        ("-Alcance", "-alcance"),
        ("V-model", "v-model"),
        ("X-ray diffraction", "x-ray diffraction"),
        ("V- Discusión", "v- discusion"),
        # Shapes the rule does not recognize (documented limits).
        ("I — Introducción", "i — introduccion"),
        ("I.— Introducción", "i.— introduccion"),
        ("I)- Introducción", "i)- introduccion"),
        ("(IV) Resultados", "(iv) resultados"),
        ("Capítulo I: Introducción", "capitulo i: introduccion"),
    ],
)
def test_normalize_heading_leaves_roman_looking_text_intact(
    heading: str, key: str
) -> None:
    assert normalize_heading(heading) == key


@pytest.mark.parametrize(
    ("introduction_line", "references_line"),
    [
        ("## I. INTRODUCCIÓN", "## VI. REFERENCIAS BIBLIOGRÁFICAS"),
        ("## I.- INTRODUCCIÓN", "## VI.- REFERENCIAS BIBLIOGRÁFICAS"),
        ("## 1.- Introducción", "## 6.- Referencias bibliográficas"),
    ],
)
def test_verify_required_structure_roman_numbered_headings_satisfy_required(
    introduction_line: str, references_line: str
) -> None:
    draft = _doc(
        "# Tesis",
        introduction_line,
        "## II. MARCO TEÓRICO",  # extra section between the required ones
        "### 2.1 Antecedentes",
        references_line,
    )
    spec = _spec("Introducción", "Referencias bibliográficas")

    result = verify_required_structure(_verdict(_passing_scores()), draft, spec)

    assert result.approved is True
    assert result.reasons == []


@pytest.mark.parametrize(
    ("required", "heading_lines"),
    [
        # Numbered spec, un-numbered draft.
        (
            ("I. Introducción", "II) Metodología", "III: Resultados"),
            ("## Introducción", "## Metodología", "## Resultados"),
        ),
        # Numbered differently on each side.
        (
            ("I. Introducción", "II. Metodología", "III. Resultados"),
            ("## 1. INTRODUCCION", "## II - Metodología", "### iii) resultados"),
        ),
        # Emphasis after the number is made plain first, as for Arabic numbers.
        (
            ("Introducción", "Metodología", "Resultados"),
            ("## I. **Introducción**", "## II) _Metodología_ ##", "## III. Resultados"),
        ),
        # The dot-dash numbering: on either side, Roman or Arabic, with emphasis.
        (
            ("I.- Introducción", "II.- Metodología", "3.- Resultados"),
            ("## Introducción", "## 2.- **Metodología**", "## III.- __RESULTADOS__"),
        ),
    ],
)
def test_verify_required_structure_roman_numbering_matches_on_either_side(
    required: tuple[str, ...], heading_lines: tuple[str, ...]
) -> None:
    result = verify_required_structure(
        _verdict(_passing_scores()), _doc(*heading_lines), _spec(*required)
    )

    assert result.approved is True
    assert result.reasons == []


@pytest.mark.parametrize("delimiter", [".", ")", ".-"])
def test_verify_required_structure_roman_rule_still_reports_missing_heading(
    delimiter: str,
) -> None:
    """Dropping the number never hides a section that is not there."""
    draft = _doc(
        "# Tesis",
        f"## I{delimiter} INTRODUCCIÓN",
        f"## II{delimiter} MARCO TEÓRICO",
        f"## III{delimiter} RESULTADOS",
    )
    spec = _spec("Introducción", "Metodología", "Resultados")

    result = verify_required_structure(_verdict(_passing_scores()), draft, spec)

    assert result.approved is False
    assert result.reasons == [_missing("Metodología")]


@pytest.mark.parametrize(
    ("first", "second"), [("I.", "II."), ("I.-", "II.-"), ("1.-", "2.-")]
)
def test_verify_required_structure_section_number_alone_never_matches(
    first: str, second: str
) -> None:
    """Same numeral, different section: the text after the number decides."""
    draft = _doc(f"## {first} Introducción", f"## {second} Marco teórico")
    spec = _spec(f"{first} Introducción", f"{second} Metodología")

    result = verify_required_structure(_verdict(_passing_scores()), draft, spec)

    assert result.approved is False
    assert result.reasons == [_missing(f"{second} Metodología")]


def test_verify_required_structure_roman_numbered_out_of_order_voids() -> None:
    draft = _doc("## II. Metodología", "## I. Introducción")
    spec = _spec("Introducción", "Metodología")

    result = verify_required_structure(_verdict(_passing_scores()), draft, spec)

    assert result.approved is False
    assert result.reasons == [_out_of_order("Metodología", 2, 2)]


def test_verify_required_structure_extra_roman_headings_never_void() -> None:
    """Extra headings — also ones that now share a key — cannot void a verdict."""
    draft = _doc(
        "# Tesis",
        "## Resumen",
        "## I. Introducción",
        "### I. Introducción",  # a sub-heading repeating the section's name
        "## II. Marco teórico",
        "## III. Metodología",
        "## Introducción",  # a second, later section with the same name
        "## IX. Anexos",
    )
    spec = _spec("Introducción", "Metodología")

    result = verify_required_structure(_verdict(_passing_scores()), draft, spec)

    assert result.approved is True
    assert result.reasons == []


@pytest.mark.parametrize(
    ("required", "heading_line"),
    [
        ("Resultados", "## C. Resultados"),  # a letter enumerator
        ("Diseño de mezcla", "## MIX: Diseño de mezcla"),  # an abbreviation
        ("Resultados", "## IV Resultados"),  # no delimiter
        ("Anexos", "## IIII. Anexos"),  # not a numeral
        ("Anexos", "## XL. Anexos"),  # above the range
        ("Anexos", "## XL.- Anexos"),  # above the range, dot-dash
        ("Alcance", "## I.-Alcance"),  # dot-dash glued to the text
        ("Alcance", "## 1.-Alcance"),
    ],
)
def test_verify_required_structure_other_prefixes_are_not_section_numbers(
    required: str, heading_line: str
) -> None:
    result = verify_required_structure(
        _verdict(_passing_scores()), _doc(heading_line), _spec(required)
    )

    assert result.approved is False
    assert result.reasons == [_missing(required)]


@pytest.mark.parametrize(
    "heading",
    [
        "I: Introducción",
        "V. cholerae",
        "X - Ray analysis",
        "C. Resultados",
        "MIX: diseño de mezcla",
        "I.A. generativa",
        "IV.",
        "XL. Anexos",
        "I.- Introducción",
        "1.- Introducción",
        "I.-Alcance",
        "- Alcance",
    ],
)
def test_verify_required_structure_heading_always_matches_itself(heading: str) -> None:
    """One rule for both sides: whatever it drops, it drops from both."""
    for line in (f"## {heading}", f"## {heading.upper()}"):
        result = verify_required_structure(
            _verdict(_passing_scores()), _doc(line), _spec(heading)
        )

        assert (result.approved, result.reasons) == (True, [])


@pytest.mark.parametrize(
    ("required", "heading_line"),
    [
        ("i. introducción", "## I. INTRODUCCION"),  # case and accents
        ("1. I. Alcance", "## I. Alcance"),  # an Arabic number before a Roman one
        ("2.3. IV) Resultados", "## iv) resultados"),
        ("2 V - Discusión", "## V - Discusión"),
        ("1. IV.", "## IV."),
        ("III", "## iii"),
        # The Arabic rule always left the same "- alcance" for all of these.
        ("1.- Alcance", "## - Alcance"),
        ("1.- Alcance", "## 1 - Alcance"),
        ("1.- Alcance", "## 1. - Alcance"),
        ("1.– Alcance", "## – Alcance"),
        ("1. I.- Alcance", "## I.- Alcance"),
    ],
)
def test_verify_required_structure_pairs_equal_before_feature_17_still_match(
    required: str, heading_line: str
) -> None:
    """Regression guard: these matched under the feature-12/16 rule already.

    The dash step and the Roman step run on the result of the earlier rule,
    whatever it dropped and in either case, so they can merge keys but never
    split them.
    """
    assert normalize_heading(required) == normalize_heading(heading_line[3:])

    result = verify_required_structure(
        _verdict(_passing_scores()), _doc(heading_line), _spec(required)
    )

    assert (result.approved, result.reasons) == (True, [])
