# Implementation report — feature 17 `heading_numbering`

**Status:** implemented, awaiting reviewer. Feature 17 stays `in_progress`.
`bash init.sh` rc 0 — **679 passed** (baseline 506, +173), ruff check and format
clean. No approved assertion was changed; no new dependency; no model, no
network.

**Amendment (2026-10-10, dot-dash delimiter):** `.-` is accepted after a Roman
and after an Arabic number (`I.- INTRODUCCIÓN`, `1.- Introducción`), as the
amended acceptance item 2 asks. It brought one consequence you did not ask for:
**`1 - x` and a bare `- x` now compare as `x` too** (section 3 explains why that
cannot be avoided). `plain_heading` got the matching one-line change. The first
hand-back reported 630 passed; decisions 1–5 below are unchanged.

## 1. Decisions that need your eye

1. **Roman numerals count only from 1 to 39 (`I` … `XXXIX`).** Anything with L,
   C, D or M is not a section number. So `C. Resultados`, `D. Métodos`,
   `L. plantarum`, `MIX: ...`, `CV: ...` are left as written — and so is a real
   `XL. Anexos`. Reason: those letters open far more headings as a letter
   enumerator, a genus or an abbreviation (`CLI:`, `DL:`, `MC:`, `CD:`) than as
   section 40+. Widening it is a one-regex change if you prefer the full range.
2. **A one-word `I`, `V` or `X` before a delimiter is read as a number.**
   `V. cholerae` compares as `cholerae`, `X - Ray analysis` as `ray analysis`,
   `I: a memoir` as `a memoir`. Text alone cannot tell these from section 1, 5
   or 10, and the acceptance requires `V.` and `X.` to work. This is the one
   place the rule is loose.
3. **`core/intake.py` has three changed spots, not one:** the import line, the
   comment above it (it said the name was private), and the single call site
   `extract_json_object(output)` at `:380`, which has to use the new name.
   Nothing else. If you want the import line alone, an `import … as` alias
   would do it, at the cost of keeping a private-looking name in the module.
4. **Alias equivalence applies to the reference slot only** — the first
   required heading that names a reference list. A second reference-type
   required section (drafted as a body, feature 16 D5) still needs its own
   heading.
5. **Two consequences of keeping one shared rule**, both outside the two
   comparisons the acceptance names, both tested (`test_controller.py:1734`,
   `:1776`):
   - a Writer body that opens with `## I. INTRODUCCIÓN` under section
     `Introducción` is now dropped as a repeated heading (before: kept as a
     `###` sub-heading);
   - a required `VI: Referencias`, `VI - Referencias`, `VI.- Referencias` or
     `6.- REFERENCIAS BIBLIOGRÁFICAS` is now the reference slot (before:
     drafted as a body, and a second list appended).
6. **New with the amendment: a leading dash is dropped.** See section 3.

## 2. Acceptance evidence

| # | Item | Code | Test |
|---|---|---|---|
| 1 | Public JSON extractor; intake imports it | `controller.py:404` `extract_json_object`, alias `:428`, use `:461`; `intake.py:114`, `:380` | `test_controller.py:1608`, `:1623`, `:1630`; `:1637` scans every `core/*.py` import for a `_name` (none) |
| 2 | Roman number + delimiter ignored, `.-` after Roman and Arabic; no delimiter never stripped | `verify.py:91` dash, `:107` Roman regex, `:313-315` in `normalize_heading` | `test_verify.py:535` (30 rows), `:593` (40 rows), `:607` (3), `:650` (4); controller side `test_controller.py:1677` (3), `:1697` |
| 3 | Any reference alias matches the required reference slot | `controller.py:730` `_outline_follows_structure`, `:758` `_structure_mismatch`, call `:1339` | `test_controller.py:1800` (exactly one outline call, draft ends `## Referencias`), `:1858` (5 aliases), `:1881`, `:1926` (4 cases that must still mismatch) |
| 4 | Fallback heading by language; `Esp.` is Spanish | `controller.py:184` constant, `:877` `_fallback_section_heading`, `:889`; `:198` split regex | `test_controller.py:1959` (5 languages), `:1992`, `:2028` (12 rows), `:2034` |
| 5 | No regression; missing heading still reported | every new step runs on the result of the old rule (`verify.py:313-315`) | `test_verify.py:662` (3), `:683` (3), `:706`, `:739` (8), `:767` (12), `:794` (11); the 506 earlier tests pass unchanged |
| 6 | Named unit tests | — | all of the above; each named scenario has a test asserting the exact headings, call counts or reasons |
| 7 | ruff + `init.sh` | — | section 6 |

**Before / after, same probe run against commit `27d76ef` sources and the
working tree** (no model, no network):

| Probe | Before | After |
|---|---|---|
| outline `[Introducción, References]` vs required `[Introducción, Referencias]` | mismatch → retry | match |
| outline `[I. INTRODUCCIÓN, VI. REFERENCIAS BIBLIOGRÁFICAS]` vs un-numbered required | mismatch → retry | match |
| fallback heading, `es-PE` | Main text | Desarrollo |
| fallback heading and Spanish detection, `Esp.` | Main text, not Spanish | Desarrollo, Spanish |
| fallback heading, `en` | Main text | Main text |
| key of `I.- INTRODUCCIÓN` | `i.- introduccion` | `introduccion` |
| key of `1.- Introducción`, `1 - Introducción`, `- Introducción` | `- introduccion` (all three) | `introduccion` (all three) |
| `VI.- Referencias` is a reference heading | no | yes |
| `I.- **Resultados**` made plain, then compared | `i.- **resultados**` | `resultados` |

Run against the `27d76ef` sources: `test_verify.py` 41 failed, 117 passed (the
41 are the new behaviour; the 117 are the 42 earlier tests plus 75 new cases
that hold on both sides); `test_schemas.py` 6 failed, 80 passed (the 6 are the
dot-dash unwrap rows).

## 3. The rule

`normalize_heading()` = the previous rule (whitespace, case, accents, one Arabic
number), then two more steps, each at most once, in this order
(`verify.py:313-315`):

**Step A — a leading dash.** A `-` or `–` at the very start, followed by
whitespace and more text, is dropped. Regex: `^[-–]\s+(?=\S)`.

**Step B — one Roman section number**, when all three hold:

1. a well-formed numeral 1–39, either case: `x{0,3}` then `ix` / `iv` /
   `v?i{0,3}`, not empty;
2. a delimiter: `.`, `)` or `:` glued to the numeral; whitespace then `-` or
   `–`; or a dot then `-` or `–`, with or without whitespace between them;
3. whitespace, then at least one more character of heading text.

Regex, applied to the already case- and accent-folded text:
`^(?=[ivx])x{0,3}(?:ix|iv|v?i{0,3})(?:\.\s*[-–]|[.):]|\s+[-–])\s+(?=\S)`

**Why step A exists, and why it is that wide.** The Arabic rule from feature 12
already turns `1.- x`, `1. - x` and `1 - x` into `- x` — which is also the key
of a heading written `- x`. Those four compare equal today. To make `1.- x`
compare as `x` without separating any of them, all four have to become `x`. So
the dash is dropped as its own step, whether or not a number came before it.
Changing the Arabic regex to swallow `.-` instead would have left `- x` behind
and broken that pair. The cost: `## 1 - Introducción` and `## - Introducción`
now satisfy a required `Introducción`. I judged both harmless — the first is a
numbering style, the second still names the section.

**Why none of this can break a comparison that worked.** Each new step is
applied to the output of the step before, starting from the old rule's own
output, unconditionally and case-insensitively. Two headings that were equal
at `27d76ef` are therefore still equal: the additions can merge comparison
keys, never split them. That is also why an Arabic number followed by a Roman
one loses both (`2. IV. Resultados` → `resultados`). This is an argument from
how the function is built, backed by eleven hand-picked pairs
(`test_verify.py:794`) and the unchanged earlier tests; it was not checked
exhaustively.

**Why it cannot hide a missing section.** Only the number and its delimiter are
dropped; the text after them must still match. `II.- Marco teórico` does not
satisfy a required `II.- Metodología` (`test_verify.py:683`).

**Both sides.** There is still one function. Every comparison passes both sides
through it: the gate, `_same_heading`, the outline comparison, the substitution
pool, reference detection. `test_verify.py:767` checks that twelve awkward
headings each satisfy themselves, as written and in upper case.

| Heading | Result | Decision |
|---|---|---|
| `I. INTRODUCCIÓN`, `IV) Resultados`, `II: Marco`, `III - Método`, `V – Discusión` | number dropped | the original acceptance cases, each delimiter |
| `I.- INTRODUCCIÓN`, `VI.- Referencias bibliográficas`, `1.- Introducción`, `2.3.- Marco teórico` | number dropped | the dot-dash, Roman and Arabic |
| `I.– x`, `1.– x` (dot + en dash) | dropped | an en dash is already a delimiter on its own; same here |
| `I. - x`, `1. - x` (dot, space, dash) | dropped | your default; for Arabic it already shared the key of `1.- x` |
| `1 - x`, `- x` | dropped | forced: they shared the key of `1.- x` before (step A) |
| `I.-x`, `1.-x` (no space after the dash) | `I.-x` intact; `1.-x` → `-x` as before | a delimiter glued to the text is not one, the rule used everywhere else (`IV.Resultados`, `X.509`) |
| `xiv) conclusiones`, `i. introducción` | dropped | case-insensitive, as the whole rule is; a case-sensitive rule would break pairs that match today |
| `I: ...`, `V. ...`, `X - ...`, `VI - ...` | dropped | cannot be told from a number (decision 2) |
| `I am`, `Vida útil`, `Mix design`, `Civil works`, `DCL`, `IV Resultados` | intact | no delimiter |
| `IV.`, `I:`, `V -`, `I.-` | intact | no heading text after the delimiter |
| `IIII.`, `VX.`, `IC.`, `IIX)`, `XXXX.` | intact | not well-formed |
| `C. Resultados`, `D. Métodos`, `L. plantarum`, `MIX: ...`, `CV: ...`, `XL. Anexos`, `XL.- Anexos`, `MIX.- ...` | intact | above 39 (decision 1) |
| `I.A. generativa`, `i.e. ...`, `X.509`, `IV.Resultados` | intact | delimiter glued to the text |
| `V-model`, `X-ray`, `V- Discusión`, `-Alcance` | intact | a dash needs whitespace after it, and before it unless it follows the dot |

**`plain_heading` (`schemas/models.py:73`).** One-line change: the enumerator
it recognizes may be followed by `-` or `–`. So `I.- **Resultados**`,
`1.- **Introducción**`, `I. - *x*` and `1 - *x*` lose their emphasis marks and
then compare like the plain heading. Every heading it unwrapped before is
unwrapped the same way (the 77 earlier schema tests pass unchanged). Test:
`test_schemas.py:501` (9 rows).

**Known limits — headings still reported missing, as before this feature:**
- `I — Introducción` and `I.— Introducción` (em dash). Not in the acceptance.
- A dash after `)` or `:` — `I)- Introducción` stays whole.
- `(IV) Resultados` and `Capítulo I: Introducción`.
- Emphasis after the other delimiters: `IV: **Resultados**`,
  `IV - **Resultados**`, and a bare `- **Resultados**`. `plain_heading` does
  not treat `:` or a Roman numeral plus a spaced dash as an enumerator. You
  asked about `.-` only, so I left these.
- Doubly numbered headings are only partly reduced: `V. I.- Alcance` compares
  as `i.- alcance` (one Roman number per heading).

## 4. Other decisions

- `FALLBACK_SECTION_HEADING_ES = "Desarrollo"` sits next to
  `FALLBACK_SECTION_HEADING` in `controller.py`; `config.py` is out of bounds. A
  Spanish thesis chapter keeps its chapter title and falls back to `Desarrollo`
  only when that title has no text.
- `Esp.`: the dot was added to the language separator set, so `Esp.`,
  `ESP. (Perú)`, `Español.` and `es.` read as Spanish. `Esperanto`, `Especial.`
  and `Eng.` do not.
- "Recognized alias" is `_is_reference_heading`: the 13 names in
  `REFERENCE_SECTION_NAMES` plus the effective `REFERENCES_HEADING`.
- The amendment needed no change in `controller.py`: reference detection picks
  up `VI.- Referencias` through the shared rule.
- Not edited: `tests/unit/test_intake.py` (it never imported the helper).

## 5. Not verified

- No real model was run. How often a real Writer numbers its outline with Roman
  numerals or `.-`, or uses a different reference name, is not measured.
- `test_controller.py` cannot be collected against the `27d76ef` sources (it
  imports the new names), so its new tests were not shown failing there; the
  before/after probe in section 2 covers the same behaviours.
- No mutation run and no randomized campaign, as instructed.
- Run on Linux, Python 3.15.0 only.

**For you (outside my paths):** `architecture.md` §6.4 could say the numbering
ignored is "Arabic, or Roman 1–39 followed by a delimiter; `.-` after either; a
leading dash"; §2.1 could mention that any reference-list name fills the
required reference slot and that the Spanish fallback section is `Desarrollo`.

## 6. Files and final commands

Changed: `src/thesis_agents/core/verify.py`, `core/controller.py`,
`core/intake.py`, `schemas/models.py`, `tests/unit/test_verify.py` (42 → 158
cases), `tests/unit/test_controller.py` (78 → 126), `tests/unit/test_schemas.py`
(77 → 86), `progress/current.md`, this report. `project.md` and
`estado-del-arte-50-fuentes.md` untouched.

```
$ uv run ruff check .
All checks passed!
$ uv run ruff format --check .
31 files already formatted
$ bash init.sh
[OK]   feature_list.json valid (19 features, 16 done, 1 in progress)
679 passed in 19.59s
[OK]   Unit tests passed (integration tests excluded; run them with: pytest -m integration)
[OK]   Environment ready. You can start working.
```

Every command with a timeout ran in its own session with a process-group kill
on timeout; none timed out. Checked at the end: no pytest, uv, ruff or python
process of this user is running. My scratch files (outside the repo) are
deleted; an `f14` entry already in the session scratchpad is not mine and was
left alone.
