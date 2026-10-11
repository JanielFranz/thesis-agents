"""Unit tests for the Pydantic contracts (features 5, 11 and 16, architecture §8).

These assert concrete parsed field values and that invalid input raises
``pydantic.ValidationError`` — never merely "does not throw". No network, no
filesystem, no env: pure validation.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from thesis_agents.schemas import (
    CriterionScore,
    DocSpec,
    IntakeTurn,
    Outline,
    OutlineSection,
    Review,
    SectionSpec,
    Verdict,
)
from thesis_agents.schemas.models import plain_heading


def _valid_docspec_dict() -> dict:
    return {
        "title": "Foundations of Multi-Agent Systems",
        "docType": "thesis-chapter",
        "format": "docx",
        "language": "en",
        "chapter": {"number": 3, "title": "Related Work"},
        "audience": "thesis committee",
        "targetWords": 4500,
        "citationStyle": "APA 7th",
        "requirements": ["cite at least 10 sources", "include a summary table"],
        "notes": "Focus on grounding.",
    }


def _valid_verdict_dict() -> dict:
    return {
        "approved": True,
        "perCriterionScores": [
            {
                "criterionId": "grounding",
                "score": 5,
                "quotedJustification": "every claim maps to a source",
                "comment": "well grounded",
            },
            {
                "criterionId": "style",
                "score": 4,
                "quotedJustification": "formal academic register throughout",
                "comment": "consistent",
            },
        ],
        "reasons": ["all criteria meet threshold"],
    }


def test_docspec_parses_expected_field_values() -> None:
    spec = DocSpec.model_validate(_valid_docspec_dict())

    assert spec.title == "Foundations of Multi-Agent Systems"
    assert spec.docType == "thesis-chapter"
    assert spec.format == "docx"
    assert spec.language == "en"
    assert spec.chapter.number == 3
    assert spec.chapter.title == "Related Work"
    assert spec.audience == "thesis committee"
    assert spec.targetWords == 4500
    assert spec.citationStyle == "APA 7th"
    assert spec.requirements == ["cite at least 10 sources", "include a summary table"]
    assert spec.notes == "Focus on grounding."


def test_verdict_parses_nested_scores_and_lists() -> None:
    verdict = Verdict.model_validate(_valid_verdict_dict())

    assert verdict.approved is True
    assert verdict.reasons == ["all criteria meet threshold"]
    assert len(verdict.perCriterionScores) == 2
    first = verdict.perCriterionScores[0]
    assert isinstance(first, CriterionScore)
    assert first.criterionId == "grounding"
    assert first.score == 5
    assert first.quotedJustification == "every claim maps to a source"
    assert first.comment == "well grounded"
    assert verdict.perCriterionScores[1].score == 4


def test_review_parses_expected_field_values() -> None:
    review = Review.model_validate({"approved": False, "feedback": "add citations"})

    assert review.approved is False
    assert review.feedback == "add citations"


def test_docspec_rejects_bad_format_enum() -> None:
    bad = _valid_docspec_dict()
    bad["format"] = "pdf"

    with pytest.raises(ValidationError):
        DocSpec.model_validate(bad)


def test_docspec_rejects_bad_doctype_enum() -> None:
    bad = _valid_docspec_dict()
    bad["docType"] = "book"

    with pytest.raises(ValidationError):
        DocSpec.model_validate(bad)


def test_docspec_rejects_missing_title() -> None:
    bad = _valid_docspec_dict()
    del bad["title"]

    with pytest.raises(ValidationError):
        DocSpec.model_validate(bad)


def test_docspec_rejects_non_positive_target_words() -> None:
    bad = _valid_docspec_dict()
    bad["targetWords"] = 0

    with pytest.raises(ValidationError):
        DocSpec.model_validate(bad)


def test_chapter_rejects_negative_number() -> None:
    bad = _valid_docspec_dict()
    bad["chapter"] = {"number": -1, "title": "Intro"}

    with pytest.raises(ValidationError):
        DocSpec.model_validate(bad)


@pytest.mark.parametrize("bad_score", [7, -1, 6])
def test_criterion_score_rejects_out_of_range(bad_score: int) -> None:
    with pytest.raises(ValidationError):
        CriterionScore.model_validate(
            {
                "criterionId": "grounding",
                "score": bad_score,
                "quotedJustification": "q",
                "comment": "c",
            }
        )


def test_docspec_json_schema_exposes_property_names() -> None:
    schema = DocSpec.model_json_schema()

    assert isinstance(schema, dict)
    props = schema["properties"]
    for name in (
        "title",
        "docType",
        "format",
        "language",
        "chapter",
        "audience",
        "targetWords",
        "citationStyle",
        "requirements",
        "notes",
    ):
        assert name in props


def test_verdict_json_schema_exposes_property_names() -> None:
    schema = Verdict.model_json_schema()

    assert isinstance(schema, dict)
    for name in ("approved", "perCriterionScores", "reasons"):
        assert name in schema["properties"]


def test_criterion_score_json_schema_exposes_property_names() -> None:
    schema = CriterionScore.model_json_schema()

    for name in ("criterionId", "score", "quotedJustification", "comment"):
        assert name in schema["properties"]


# --- Feature 11 (spec_v2): paper docType, structure/rules/context, Outline,
# --- IntakeTurn.


def _paper_docspec_dict() -> dict:
    paper = _valid_docspec_dict()
    paper["docType"] = "paper"
    paper["title"] = "Grounded Multi-Agent Writing"
    del paper["chapter"]
    return paper


def _valid_outline_dict() -> dict:
    return {
        "sections": [
            {
                "heading": "Introduction",
                "points": ["motivation", "research question"],
                "targetWords": 600,
            },
            {
                "heading": "Methodology",
                "points": [],
                "targetWords": 1200,
            },
        ]
    }


def test_docspec_legacy_thesis_chapter_parses_with_empty_new_fields() -> None:
    spec = DocSpec.model_validate(_valid_docspec_dict())

    assert spec.docType == "thesis-chapter"
    assert spec.chapter is not None
    assert spec.chapter.number == 3
    assert spec.chapter.title == "Related Work"
    assert spec.structure == []
    assert spec.rules == []
    assert spec.context == ""


def test_docspec_new_field_defaults_are_not_shared_between_instances() -> None:
    first = DocSpec.model_validate(_valid_docspec_dict())
    second = DocSpec.model_validate(_valid_docspec_dict())

    first.rules.append("mutated")

    assert second.rules == []
    assert first.structure is not second.structure


def test_docspec_paper_without_chapter_parses() -> None:
    spec = DocSpec.model_validate(_paper_docspec_dict())

    assert spec.docType == "paper"
    assert spec.chapter is None
    assert spec.title == "Grounded Multi-Agent Writing"
    assert spec.targetWords == 4500
    assert spec.structure == []


def test_docspec_paper_with_chapter_parses() -> None:
    paper = _paper_docspec_dict()
    paper["chapter"] = {"number": 0, "title": "Whole Paper"}

    spec = DocSpec.model_validate(paper)

    assert spec.docType == "paper"
    assert spec.chapter is not None
    assert spec.chapter.number == 0
    assert spec.chapter.title == "Whole Paper"


def test_docspec_thesis_chapter_without_chapter_raises() -> None:
    bad = _valid_docspec_dict()
    del bad["chapter"]

    with pytest.raises(ValidationError) as excinfo:
        DocSpec.model_validate(bad)

    assert "chapter is required when docType is 'thesis-chapter'" in str(excinfo.value)


def test_docspec_thesis_chapter_with_null_chapter_raises() -> None:
    bad = _valid_docspec_dict()
    bad["chapter"] = None

    with pytest.raises(ValidationError):
        DocSpec.model_validate(bad)


def test_docspec_parses_structure_rules_and_context() -> None:
    payload = _valid_docspec_dict()
    payload["structure"] = [
        {
            "heading": "1.1 Background",
            "guidance": "Situate the problem in prior work.",
            "targetWords": 800,
        },
        {"heading": "1.2 Objectives"},
    ]
    payload["rules"] = ["max 15 pages", "use the university template headings"]
    payload["context"] = "Master's thesis in computer science, 2026."

    spec = DocSpec.model_validate(payload)

    assert len(spec.structure) == 2
    first, second = spec.structure
    assert isinstance(first, SectionSpec)
    assert first.heading == "1.1 Background"
    assert first.guidance == "Situate the problem in prior work."
    assert first.targetWords == 800
    assert second.heading == "1.2 Objectives"
    assert second.guidance == ""
    assert second.targetWords is None
    assert spec.rules == ["max 15 pages", "use the university template headings"]
    assert spec.context == "Master's thesis in computer science, 2026."


def test_docspec_rejects_structure_section_with_zero_target_words() -> None:
    bad = _valid_docspec_dict()
    bad["structure"] = [{"heading": "Intro", "targetWords": 0}]

    with pytest.raises(ValidationError):
        DocSpec.model_validate(bad)


@pytest.mark.parametrize("bad_words", [0, -5])
def test_section_spec_rejects_non_positive_target_words(bad_words: int) -> None:
    with pytest.raises(ValidationError):
        SectionSpec(heading="Introduction", targetWords=bad_words)


@pytest.mark.parametrize("bad_heading", ["", "   "])
def test_section_spec_rejects_blank_heading(bad_heading: str) -> None:
    with pytest.raises(ValidationError):
        SectionSpec(heading=bad_heading)


def test_section_spec_defaults() -> None:
    section = SectionSpec(heading="Conclusion")

    assert section.heading == "Conclusion"
    assert section.guidance == ""
    assert section.targetWords is None


def test_outline_parses_sections() -> None:
    outline = Outline.model_validate(_valid_outline_dict())

    assert len(outline.sections) == 2
    first, second = outline.sections
    assert isinstance(first, OutlineSection)
    assert first.heading == "Introduction"
    assert first.points == ["motivation", "research question"]
    assert first.targetWords == 600
    assert second.heading == "Methodology"
    assert second.points == []
    assert second.targetWords == 1200


def test_outline_rejects_zero_sections() -> None:
    with pytest.raises(ValidationError):
        Outline.model_validate({"sections": []})


@pytest.mark.parametrize("bad_words", [0, -1])
def test_outline_section_rejects_non_positive_target_words(bad_words: int) -> None:
    with pytest.raises(ValidationError):
        OutlineSection(heading="Intro", points=["a"], targetWords=bad_words)


@pytest.mark.parametrize("bad_heading", ["", "\t "])
def test_outline_section_rejects_blank_heading(bad_heading: str) -> None:
    with pytest.raises(ValidationError):
        OutlineSection(heading=bad_heading, points=["a"], targetWords=100)


def test_outline_section_rejects_missing_target_words() -> None:
    with pytest.raises(ValidationError):
        OutlineSection.model_validate({"heading": "Intro", "points": ["a"]})


def test_intake_turn_complete_without_spec_raises() -> None:
    with pytest.raises(ValidationError) as excinfo:
        IntakeTurn(message="Here is your spec.", isComplete=True, spec=None)

    assert "spec is required when isComplete is true" in str(excinfo.value)


def test_intake_turn_complete_with_omitted_spec_raises() -> None:
    with pytest.raises(ValidationError):
        IntakeTurn.model_validate({"message": "done", "isComplete": True})


def test_intake_turn_incomplete_without_spec_parses() -> None:
    turn = IntakeTurn.model_validate(
        {"message": "Which chapter are you writing?", "isComplete": False}
    )

    assert turn.message == "Which chapter are you writing?"
    assert turn.isComplete is False
    assert turn.spec is None


def test_intake_turn_complete_with_spec_parses() -> None:
    turn = IntakeTurn.model_validate(
        {
            "message": "Please confirm this specification.",
            "isComplete": True,
            "spec": _valid_docspec_dict(),
        }
    )

    assert turn.message == "Please confirm this specification."
    assert turn.isComplete is True
    assert isinstance(turn.spec, DocSpec)
    assert turn.spec.docType == "thesis-chapter"
    assert turn.spec.chapter is not None
    assert turn.spec.chapter.title == "Related Work"


def test_intake_turn_rejects_invalid_nested_spec() -> None:
    bad_spec = _valid_docspec_dict()
    del bad_spec["chapter"]

    with pytest.raises(ValidationError):
        IntakeTurn.model_validate(
            {"message": "confirm", "isComplete": True, "spec": bad_spec}
        )


def test_docspec_json_schema_exposes_v2_fields() -> None:
    schema = DocSpec.model_json_schema()
    props = schema["properties"]

    for name in ("structure", "rules", "context"):
        assert name in props
    assert set(props["docType"]["enum"]) == {"paper", "thesis-chapter"}
    for optional in ("chapter", "structure", "rules", "context"):
        assert optional not in schema["required"]
    assert "SectionSpec" in schema["$defs"]


def test_outline_json_schema_exposes_property_names() -> None:
    schema = Outline.model_json_schema()

    assert schema["properties"]["sections"]["minItems"] == 1
    section_props = schema["$defs"]["OutlineSection"]["properties"]
    for name in ("heading", "points", "targetWords"):
        assert name in section_props


def test_intake_turn_json_schema_exposes_property_names() -> None:
    schema = IntakeTurn.model_json_schema()

    for name in ("message", "isComplete", "spec"):
        assert name in schema["properties"]
    assert "DocSpec" in schema["$defs"]


# --- Feature 16: headings are plain at the spec boundary ---------------------


@pytest.mark.parametrize(
    ("raw", "plain"),
    [
        ("**Methods**", "Methods"),
        ("## Results ##", "Results"),
        ("## Results", "Results"),
        ("*Discussion*", "Discussion"),
        ("__Scope__", "Scope"),
        ("_Aims_", "Aims"),
        ("***Both***", "Both"),
        ("  ### **2. Marco teórico** ###  ", "2. Marco teórico"),
        ("**## Referencias bibliográficas**", "Referencias bibliográficas"),
        ("Marco\n   teórico", "Marco teórico"),
        # Not markup: kept verbatim.
        ("C# in Practice", "C# in Practice"),
        ("#MeToo and Activism", "#MeToo and Activism"),
        ("**a** and **b**", "**a** and **b**"),
        ("Introducción", "Introducción"),
        # Emphasis after a leading enumerator (the enumerator is kept).
        ("1. **Introducción**", "1. Introducción"),
        ("## 2.3 *Métodos* ##", "2.3 Métodos"),
        ("IV. __Resultados__", "IV. Resultados"),
        ("1) _Aims_", "1) Aims"),
        ("**1. _Scope_**", "1. Scope"),
        ("1. **a** and **b**", "1. **a** and **b**"),
        ("I **really** mean it", "I **really** mean it"),
    ],
)
def test_section_spec_heading_is_made_plain(raw: str, plain: str) -> None:
    assert SectionSpec(heading=raw).heading == plain
    assert plain_heading(raw) == plain


@pytest.mark.parametrize(
    ("raw", "plain"),
    [
        # Feature 17: the dot-dash numbering is an enumerator too (it stays).
        ("I.- **Resultados**", "I.- Resultados"),
        ("1.- **Introducción**", "1.- Introducción"),
        ("## 2.3.- _Marco teórico_ ##", "2.3.- Marco teórico"),
        ("VI.– __Referencias__", "VI.– Referencias"),
        ("I. - *Alcance*", "I. - Alcance"),
        ("1 - *Alcance*", "1 - Alcance"),
        # Not an enumerator followed by a dash and a space: kept as written.
        ("I.-**Alcance**", "I.-**Alcance**"),
        ("1.- **a** and **b**", "1.- **a** and **b**"),
        ("Co - **diseño**", "Co - **diseño**"),
    ],
)
def test_plain_heading_unwraps_emphasis_after_a_dot_dash_enumerator(
    raw: str, plain: str
) -> None:
    assert plain_heading(raw) == plain
    assert SectionSpec(heading=raw).heading == plain
    assert plain_heading(plain) == plain  # already plain: unchanged


@pytest.mark.parametrize("markup_only", ["**", "##", "# ", "## ** ##", "___", "*"])
def test_section_spec_rejects_heading_empty_after_stripping(markup_only: str) -> None:
    assert plain_heading(markup_only) == ""

    with pytest.raises(ValidationError) as excinfo:
        SectionSpec(heading=markup_only)

    assert "heading is empty once Markdown" in str(excinfo.value)


@pytest.mark.parametrize(
    ("raw", "plain"),
    [
        ("**Methods**", "Methods"),
        ("## ## Results", "Results"),
        ("Results ##", "Results"),
    ],
)
def test_outline_section_heading_is_made_plain(raw: str, plain: str) -> None:
    section = OutlineSection(heading=raw, points=["p"], targetWords=100)

    assert section.heading == plain


@pytest.mark.parametrize("markup_only", ["**", "## ##"])
def test_outline_section_rejects_heading_empty_after_stripping(
    markup_only: str,
) -> None:
    with pytest.raises(ValidationError):
        OutlineSection(heading=markup_only, points=["p"], targetWords=100)


def test_docspec_and_outline_json_make_structure_headings_plain() -> None:
    payload = _paper_docspec_dict()
    payload["structure"] = [
        {"heading": "**Introducción**"},
        {"heading": "## Metodología ##", "guidance": "Diseño"},
    ]
    spec = DocSpec.model_validate(payload)
    outline = Outline.model_validate(
        {
            "sections": [
                {"heading": "## **Introducción**", "points": [], "targetWords": 500},
                {"heading": "Metodología ##", "points": ["x"], "targetWords": 700},
            ]
        }
    )

    assert [s.heading for s in spec.structure] == ["Introducción", "Metodología"]
    assert spec.structure[1].guidance == "Diseño"
    assert [s.heading for s in outline.sections] == ["Introducción", "Metodología"]


def test_docspec_rejects_structure_heading_that_is_only_markup() -> None:
    payload = _paper_docspec_dict()
    payload["structure"] = [{"heading": "Introduction"}, {"heading": "**"}]

    with pytest.raises(ValidationError):
        DocSpec.model_validate(payload)


def test_plain_heading_schema_keeps_non_blank_constraints() -> None:
    heading = SectionSpec.model_json_schema()["properties"]["heading"]

    assert heading["minLength"] == 1
    assert heading["pattern"] == r"\S"
