"""Code-side verification of the Judge's rubric verdict (architecture §6.4, §7).

This is the *deterministic gate* that does not trust the model. Since create mode
runs unattended (no human final-draft checkpoint), this module plus the fixed
rubric are the primary defense against a false APPROVE. Every check below is
enforced in code, not by prompt or debate.

``verify_verdict_quotes(verdict, draft)`` voids a verdict — forcing
``approved = False`` and appending a human-readable reason — whenever any of:

1. **Criterion coverage** — every rubric criterion (``rubric.criterion_ids()``)
   must be scored exactly once, and no score may carry an unknown ``criterionId``.
   A missing criterion, an unknown/extra id, or a duplicate id voids the verdict.
2. **Quote minimum length** — each ``CriterionScore.quotedJustification`` must be
   at least :data:`MIN_QUOTE_CHARS` characters (after ``strip``). An empty or
   too-short quote voids the verdict.
3. **Verbatim quote presence** — each ``quotedJustification`` must occur verbatim
   in ``draft`` *after normalization* (see :func:`_normalize`). A quote absent
   from the normalized draft voids the verdict.

Independently, the approval is **recomputed in code** as
``all(score >= threshold)`` from ``perCriterionScores`` against the rubric
(``rubric.is_passing``); the model's own ``verdict.approved`` is never trusted.

A verdict counts as an approval **only if it passes BOTH** the recomputed
thresholds **AND** all of checks 1–3.

Purity (architecture §4): no env, no I/O, no network, no model calls. ``draft``
is passed in as a string by the caller (the future controller). The rubric's
criterion ids and thresholds are **imported**, never duplicated here.

``verify_required_structure(verdict, draft, spec)`` is the **required-structure
check** (architecture §6.4): when ``spec.structure`` is non-empty, every required
``SectionSpec.heading`` must appear as a Markdown heading (``#``, ``##`` or
``###``) in ``draft``, in the required order. Headings are compared after
:func:`normalize_heading` — the public, shared heading rule (whitespace, case,
accents/diacritics and a leading section number such as ``1.`` / ``2.3`` /
``2.3.`` / ``1.-``, or a Roman one followed by a delimiter such as ``IV.`` /
``IV)`` / ``IV:`` / ``IV -`` / ``IV.-``, are ignored); the controller imports
the same function.
Draft heading
text is first made plain (``plain_heading``: closing ``#`` run, wrapping
emphasis), the same rule the spec boundary applies. Extra draft
headings (subsections, additional sections) are allowed between and around the
required ones. A missing
or out-of-order heading voids the verdict the same way the quote check does: one
reason naming the heading is appended and ``approved`` is forced to ``False``.
This check only ever *removes* an approval — it never turns a rejected verdict
into an approved one — so it composes after :func:`verify_verdict_quotes`.

Return type: both functions return the **adjusted**
:class:`~thesis_agents.schemas.models.Verdict` — a new, Pydantic-validated
``Verdict`` copy whose ``approved`` is the code-computed value and whose
``reasons`` are the original reasons plus any appended voiding reasons. Returning
the validated schema model (rather than a bare bool/str) satisfies conventions §4
and lets the controller route on a trusted, typed object.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

from thesis_agents.core import rubric
from thesis_agents.schemas.models import DocSpec, Verdict, plain_heading

#: Minimum characters a ``quotedJustification`` must have (after ``strip``) to be
#: accepted as evidence. Guards against empty or trivially short "quotes" that
#: could not meaningfully anchor a score to the draft.
MIN_QUOTE_CHARS = 12

#: A Markdown heading line (checked on the ``strip``-ped line): one to three
#: ``#`` then whitespace then the heading text. This is deliberately the same rule
#: ``adapters/formats/prose.py`` uses to emit Word headings, so the gate checks
#: exactly what will render as a heading in the delivered ``.docx``; ``####``
#: and deeper are not headings for this check.
_HEADING_RE = re.compile(r"^#{1,3}\s+(.*)$")

#: A leading section number ("1.", "2.3", "2.3.") followed by a dot and/or
#: whitespace, applied to already-normalized heading text. The lookahead keeps a
#: bare number such as "1." intact, and requiring "." or whitespace after the
#: digits keeps words like "3d reconstruction" intact.
_SECTION_NUMBER_RE = re.compile(r"^\d+(?:\.\d+)*(?:\.\s*|\s+)(?=\S)")

#: A hyphen or en dash left at the very start, followed by whitespace and text.
#: It is what :data:`_SECTION_NUMBER_RE` leaves of the dot-dash numbering
#: "1.- Introducción" (also of "1. - x" and "1 - x"): "- introduccion". Applied
#: after the Arabic step, whether or not that step matched — a heading written
#: "- x" has that same key already (see :func:`normalize_heading`).
_LEADING_DASH_RE = re.compile(r"^[-–]\s+(?=\S)")

#: A leading ROMAN section number ("I.", "IV)", "VI:", "II -", "III –", "I.-"),
#: applied to already-normalized (case- and accent-folded) heading text. Three
#: parts, all required (see :func:`normalize_heading` for reasoning and limits):
#:
#: 1. a well-formed numeral from 1 to 39 — ``x{0,3}`` then ``ix`` / ``iv`` /
#:    ``v?i{0,3}``; the lookahead rejects the empty numeral. Only the letters
#:    I, V and X, so "C.", "D.", "L.", "MIX:", "CV:" are never numbers, and
#:    "IIII", "VX", "IC" do not match;
#: 2. a delimiter — a dot then a hyphen / en dash, with or without whitespace
#:    between them ("I.-", "I. -"; tried first, so the dash goes with the
#:    number); ``.``, ``)`` or ``:`` glued to the numeral; or whitespace then a
#:    hyphen / en dash;
#: 3. whitespace and at least one more character of heading text, so a bare
#:    "IV." stays intact and "I.A.", "i.e.", "X.509" or "I.-x" are not split.
_ROMAN_SECTION_NUMBER_RE = re.compile(
    r"^(?=[ivx])x{0,3}(?:ix|iv|v?i{0,3})(?:\.\s*[-–]|[.):]|\s+[-–])\s+(?=\S)"
)


def _normalize(text: str) -> str:
    """Normalize text for verbatim comparison.

    Rule (documented + tested): collapse every run of whitespace — spaces, tabs,
    newlines — to a single space, strip leading/trailing whitespace, and
    case-fold. This lets a quote that a model re-wrapped across lines (or with
    incidental double spaces or differing case) still match the draft, while
    keeping the comparison anchored to the draft's actual words in order.
    """
    return " ".join(text.split()).casefold()


def _adjusted_verdict(
    verdict: Verdict, *, approved: bool, reasons: list[str]
) -> Verdict:
    """Return a new validated :class:`Verdict` carrying ``verdict``'s scores.

    Shared by both checks so a voided/adjusted verdict is always a fresh,
    Pydantic-validated copy and the caller's ``verdict`` is never mutated.
    """
    return Verdict(
        approved=approved,
        perCriterionScores=list(verdict.perCriterionScores),
        reasons=reasons,
    )


def verify_verdict_quotes(verdict: Verdict, draft: str) -> Verdict:
    """Verify and, if needed, void a Judge :class:`Verdict` against ``draft``.

    Returns a new :class:`Verdict` whose ``approved`` is recomputed in code and
    whose ``reasons`` include any appended voiding reasons. The input ``verdict``
    is not mutated.
    """
    reasons = list(verdict.reasons)
    expected_ids = list(rubric.criterion_ids())
    scored_ids = [score.criterionId for score in verdict.perCriterionScores]

    coverage_ok = True

    # Check 1a — unknown / extra criterion ids.
    unknown = [cid for cid in scored_ids if cid not in expected_ids]
    if unknown:
        coverage_ok = False
        reasons.append(
            "Verdict voided: unknown criterionId(s) not in the rubric: "
            + ", ".join(sorted(set(unknown)))
        )

    # Check 1b — duplicate criterion ids (a criterion scored more than once).
    seen: set[str] = set()
    duplicates: list[str] = []
    for cid in scored_ids:
        if cid in seen and cid not in duplicates:
            duplicates.append(cid)
        seen.add(cid)
    if duplicates:
        coverage_ok = False
        reasons.append(
            "Verdict voided: duplicate criterionId(s) scored more than once: "
            + ", ".join(sorted(duplicates))
        )

    # Check 1c — missing rubric criteria.
    missing = [cid for cid in expected_ids if cid not in scored_ids]
    if missing:
        coverage_ok = False
        reasons.append(
            "Verdict voided: rubric criterion(s) not scored: " + ", ".join(missing)
        )

    # Checks 2 & 3 — per-score quote length and verbatim presence.
    normalized_draft = _normalize(draft)
    quotes_ok = True
    for score in verdict.perCriterionScores:
        quote = score.quotedJustification.strip()
        if len(quote) < MIN_QUOTE_CHARS:
            quotes_ok = False
            reasons.append(
                f"Verdict voided: quote for criterion '{score.criterionId}' is "
                f"too short (< {MIN_QUOTE_CHARS} chars)."
            )
            continue
        if _normalize(score.quotedJustification) not in normalized_draft:
            quotes_ok = False
            reasons.append(
                f"Verdict voided: quote for criterion '{score.criterionId}' does "
                "not occur verbatim in the draft."
            )

    # Check 4 — recompute approval from the per-criterion scores (never trust the
    # model's self-reported verdict.approved). Only well-formed scores feed the
    # threshold check; is_passing() fails safe when a criterion is missing.
    scores = {
        score.criterionId: score.score
        for score in verdict.perCriterionScores
        if score.criterionId in expected_ids
    }
    thresholds_ok = rubric.is_passing(scores)
    if not thresholds_ok:
        below = [
            cid
            for cid, threshold in rubric.criterion_thresholds().items()
            if scores.get(cid, rubric.MIN_SCORE) < threshold
        ]
        reasons.append(
            "Verdict not approved: recomputed thresholds failed for criterion(s): "
            + ", ".join(below)
        )

    approved = coverage_ok and quotes_ok and thresholds_ok

    return _adjusted_verdict(verdict, approved=approved, reasons=reasons)


def _fold_accents(text: str) -> str:
    """Drop every combining mark after NFKD decomposition (``"í"`` → ``"i"``).

    Folds all diacritics — including the tilde of ``ñ`` and the diaeresis of
    ``ü`` — and compatibility forms (``"ﬁ"`` → ``"fi"``). Used for heading
    comparison only, never for the verbatim quote check.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def normalize_heading(text: str) -> str:
    """Normalize a heading's text for comparison — THE shared heading rule.

    Applies :func:`_normalize` (collapse whitespace, strip, case-fold), folds
    accents/diacritics (:func:`_fold_accents`), and then drops one leading
    section number such as ``"1."``, ``"2.3"`` or ``"2.3."``. So
    ``"2. Metodología"``, ``"METODOLOGIA"`` and the required ``"Metodología"``
    all compare equal.

    **Dot-dash after an Arabic number.** ``"1.- Introducción"`` and
    ``"2.3.- Marco teórico"`` compare as their un-numbered headings too. The
    step above already reduces ``"1.- x"``, ``"1. - x"`` and ``"1 - x"`` to
    ``"- x"`` — the same key as a heading written ``"- x"``. So the dash is
    dropped as a step of its own, right after the Arabic one: a leading ``-``
    or ``–`` followed by whitespace and more text. Nothing narrower can accept
    ``"1.- x"`` without separating headings that compare equal today; the
    price is that ``"1 - x"`` and a bare ``"- x"`` compare as ``"x"`` as well.
    A dash glued to the text stays (``"1.-x"`` → ``"-x"``, as before).

    **Roman section numbers.** After that, one leading Roman section number is
    dropped too, so the Peruvian-style ``"I. INTRODUCCIÓN"``,
    ``"I.- INTRODUCCIÓN"``, ``"IV) Resultados"``, ``"VI: Referencias"`` and
    ``"II - Marco teórico"`` compare equal to their un-numbered headings. A
    token is a Roman section number only if ALL of these hold:

    - it is a well-formed numeral from 1 to 39 (``I`` … ``XXXIX``), in either
      case — ``"IIII"``, ``"VX"`` and ``"IC"`` are not numerals;
    - a delimiter follows: ``.``, ``)`` or ``:`` glued to the numeral;
      whitespace and then ``-`` or ``–``; or a dot and then ``-`` or ``–``,
      with or without whitespace between the two (``"I.- x"``, ``"I.– x"``,
      ``"I. - x"``);
    - whitespace and more heading text follow the delimiter.

    Without a delimiter nothing is dropped (``"I am"``, ``"Vida útil"``,
    ``"IV Resultados"``), unlike an Arabic number, which whitespace alone
    ends. Deliberate limits, all on the strict side (the heading is left as
    written, so at worst a numbered heading is still reported missing):

    - 40 and above (anything with L, C, D or M) is not a section number here.
      Those letters open far more headings as a letter enumerator, a genus or
      an abbreviation (``"C. Resultados"``, ``"D. Métodos"``,
      ``"L. plantarum"``, ``"MIX: diseño"``, ``"CV: ..."``, ``"CLI: ..."``)
      than as section 40+.
    - A delimiter glued to the text is not one (``"I.A. generativa"``,
      ``"i.e. ..."``, ``"X.509"``, ``"I.-x"``). A dash needs whitespace after
      it, and before it unless it follows the dot (``"V-model"``, ``"X-ray"``,
      ``"V- x"`` stay whole).
    - Not recognized at all: an em dash, a dash after ``)`` or ``:``
      (``"I)- x"``), a parenthesized ``"(IV)"``, a word before the numeral
      (``"Capítulo I: ..."``).

    The one loose side: a heading whose first *word* is I, V, X or another
    numeral up to 39 followed by a delimiter is read as numbered —
    ``"V. cholerae"`` compares as ``"cholerae"``, ``"X - Ray analysis"`` as
    ``"ray analysis"``. Text alone cannot tell these from section V or X.

    The dash step and the Roman step are each applied to the *result* of the
    step before, starting from the earlier rule's own result. Two headings
    that compared equal under the earlier rule therefore still compare equal:
    the additions can merge comparison keys, never split them. They cannot
    turn a passing structure check into a failing one, and the text after the
    number must still match, so a section that is absent stays absent.

    Accent folding is deliberate: Spanish headings are often written without
    their accents (notably in upper case — ``"INTRODUCCION"``), and a missing
    accent is not a missing section. Both the structure gate
    (:func:`verify_required_structure`) and the controller (outline ↔
    ``spec.structure`` matching and reference-section detection) use this one
    function, so they can never disagree. The quote check
    (:func:`verify_verdict_quotes`) does **not** fold accents: quotes must stay
    verbatim. Markdown markup (``#``, emphasis) is not stripped here — callers
    pass plain heading *text*: spec headings are made plain at the schema
    boundary, and draft headings are made plain by :func:`_draft_headings`
    with the same :func:`~thesis_agents.schemas.models.plain_heading` rule.
    """
    key = _SECTION_NUMBER_RE.sub("", _fold_accents(_normalize(text)), count=1)
    key = _LEADING_DASH_RE.sub("", key, count=1)
    return _ROMAN_SECTION_NUMBER_RE.sub("", key, count=1)


#: Backward-compatible private alias of :func:`normalize_heading`.
_normalize_heading = normalize_heading


def _draft_headings(draft: str) -> list[str]:
    """Return the draft's ``#``/``##``/``###`` heading texts, normalized, in order.

    Each heading's text is first made plain with the schema boundary's
    :func:`~thesis_agents.schemas.models.plain_heading` (closing ``#`` run,
    wrapping emphasis — also after an enumerator), so a human document's
    ``## **Introducción**`` or ``## Introducción ##`` (review mode) matches the
    required "Introducción" exactly as the controller's own comparison would.
    A heading with no text left (``## **``) is ignored.
    """
    headings: list[str] = []
    for line in draft.splitlines():
        match = _HEADING_RE.match(line.strip())
        if match is None:
            continue
        text = plain_heading(match.group(1))
        if text:
            headings.append(normalize_heading(text))
    return headings


def _in_order_matches(required: list[str], found: list[str]) -> list[tuple[int, int]]:
    """``(required_index, found_index)`` pairs of one longest common subsequence.

    The LCS of the required headings and the draft headings is the largest set
    of required headings already in the correct relative order; a required
    heading off the LCS is out of order if an unmatched draft heading carries
    its text, and missing otherwise. Using the LCS (rather than a greedy scan)
    names the *minimal* set of misplaced headings — one heading moved to the end
    flags only that heading, not every heading it jumped over. Ties prefer
    keeping the earlier required heading in order, so the result is
    deterministic.
    """
    rows, cols = len(required), len(found)
    # suffix[i][j] = LCS length of required[i:] and found[j:].
    suffix = [[0] * (cols + 1) for _ in range(rows + 1)]
    for i in range(rows - 1, -1, -1):
        for j in range(cols - 1, -1, -1):
            if required[i] == found[j]:
                suffix[i][j] = suffix[i + 1][j + 1] + 1
            else:
                suffix[i][j] = max(suffix[i + 1][j], suffix[i][j + 1])

    matches: list[tuple[int, int]] = []
    i = j = 0
    while i < rows and j < cols:
        if required[i] == found[j]:
            matches.append((i, j))
            i += 1
            j += 1
        elif suffix[i][j + 1] >= suffix[i + 1][j]:
            j += 1
        else:
            i += 1
    return matches


def verify_required_structure(verdict: Verdict, draft: str, spec: DocSpec) -> Verdict:
    """Void ``verdict`` if ``draft`` lacks ``spec.structure``'s headings in order.

    Every ``spec.structure[i].heading`` must appear as a ``#``/``##``/``###``
    Markdown heading in ``draft`` (compared via :func:`normalize_heading`), and
    the required headings must occur in the required order (other headings may
    be interleaved). For each missing or out-of-order required heading a reason
    naming it is appended and ``approved`` is forced to ``False``. A heading
    required ``n`` times must appear at least ``n`` times.

    An empty ``spec.structure`` is a no-op. The result's ``approved`` is
    ``verdict.approved and structure_ok``: this check can void an approval but
    never grants one. Returns a new :class:`Verdict`; ``verdict`` is not mutated.
    """
    reasons = list(verdict.reasons)
    required = [section.heading for section in spec.structure]
    if not required:
        return _adjusted_verdict(verdict, approved=verdict.approved, reasons=reasons)

    found = _draft_headings(draft)
    required_keys = [normalize_heading(heading) for heading in required]
    matches = _in_order_matches(required_keys, found)
    in_order = {req_index for req_index, _ in matches}
    used = {found_index for _, found_index in matches}
    # Draft headings not consumed by the in-order match: a required heading off
    # the LCS whose text is still available here is present but misplaced.
    misplaced = Counter(key for pos, key in enumerate(found) if pos not in used)

    structure_ok = True
    for index, (heading, key) in enumerate(zip(required, required_keys, strict=True)):
        if index in in_order:
            continue
        structure_ok = False
        if misplaced[key] > 0:
            misplaced[key] -= 1
            reasons.append(
                f"Verdict voided: required section heading '{heading}' is out of "
                f"order (required position {index + 1} of {len(required)})."
            )
        else:
            reasons.append(
                f"Verdict voided: required section heading '{heading}' is missing "
                "from the draft (expected as a #, ## or ### Markdown heading)."
            )

    return _adjusted_verdict(
        verdict, approved=verdict.approved and structure_ok, reasons=reasons
    )
