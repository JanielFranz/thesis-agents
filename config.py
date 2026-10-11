"""Central configuration for thesis-agents-python.

This is the **only** module that reads ``os.environ``. Every path, model slug,
timeout and loop cap the rest of the codebase needs is resolved here and handed
out as a typed :class:`AppConfig` via :func:`load_config`.

Import safety: importing this module never touches the environment beyond
defaults and never raises. The single required secret (``OPENROUTER_API_KEY``)
is read and validated lazily inside :func:`load_config`, so the unit suite can
import and exercise everything with the secret unset.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# --- Fixed defaults (env-overridable where noted) -------------------------

#: Repository root — the directory that contains this file.
ROOT_DIR = Path(__file__).resolve().parent

#: Model slugs. Authoritative values live in feature_list.json -> stack.models;
#: these mirror them and are overridable via env so nothing is inlined at call
#: sites.
DEFAULT_MODEL_PRO = "deepseek/deepseek-v4-pro"
DEFAULT_MODEL_FLASH = "deepseek/deepseek-v4-flash"
DEFAULT_MODEL_QWEN_PLUS = "qwen/qwen3.7-plus"

#: Per-tier pricing (USD per 1M tokens) used to derive per-stage cost from token
#: usage. Defaults are 0.0 because the deepseek-v4-* / qwen3.7-plus slugs are
#: unverified on OpenRouter at implementation time; override via env once the
#: slugs and their prices are confirmed. Cost derivation is still exercised by
#: the unit tests via explicit env overrides.
DEFAULT_PRICE_INPUT_PER_MTOK = 0.0
DEFAULT_PRICE_OUTPUT_PER_MTOK = 0.0

#: Tier names, mirroring feature_list.json -> stack.models keys.
TIER_PRO = "pro"
TIER_FLASH = "flash"
TIER_QWEN_PLUS = "qwen_plus"
#: Every configured tier name (the keys of ``AppConfig.models_by_tier()``).
KNOWN_TIERS: tuple[str, ...] = (TIER_PRO, TIER_FLASH, TIER_QWEN_PLUS)

#: OpenRouter's OpenAI-compatible gateway (stack.model_provider.base_url).
DEFAULT_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

#: Deterministic loop caps (architecture.md §6.1). Integer counters, not
#: instructions to the model.
DEFAULT_MAX_REVIEW_PASSES = 2
DEFAULT_MAX_JUDGE_RETRIES = 2

#: How many extra times the Writer's outline is re-requested when its section
#: headings do not equal ``DocSpec.structure`` (architecture.md §2.1). After the
#: cap the controller substitutes the required headings itself, in code.
DEFAULT_MAX_OUTLINE_RETRIES = 2

#: Headings the controller writes above the generated reference list when the
#: outline has no reference-list section of its own (architecture.md §2.1):
#: chosen from ``DocSpec.language`` — Spanish gets
#: ``DEFAULT_REFERENCES_HEADING_ES``, every other language
#: ``DEFAULT_REFERENCES_HEADING`` — unless ``REFERENCES_HEADING`` is explicitly
#: set in the environment, which always wins (``AppConfig.references_heading``
#: is ``None`` when it is not set).
DEFAULT_REFERENCES_HEADING = "References"
DEFAULT_REFERENCES_HEADING_ES = "Referencias"

#: How many extra times a Writer section draft or section revision whose body is
#: empty once cleaned is re-requested before it is accepted (architecture.md
#: §2.1). Bounded and independent of the review/judge loop caps.
DEFAULT_MAX_EMPTY_SECTION_RETRIES = 1

#: Chat mode (architecture.md §2.3, §5): the model tier of the tool-less Intake
#: interviewer. The cheap tier is the default because a human must explicitly
#: confirm the Intake agent's output before anything runs.
DEFAULT_INTAKE_TIER = TIER_FLASH

#: Chat mode: hard cap on the Intake conversation (architecture.md §6.2). It
#: counts every Intake agent call — one model request each, re-requests after
#: an unparseable reply included — so the chat always ends in bounded time and
#: cost. (An empty user input is never sent to the agent but uses up a turn
#: too, which keeps the loop bounded whatever the input source returns.)
#: Reaching the cap without a confirmation yields no DocSpec.
DEFAULT_MAX_INTAKE_TURNS = 30

#: Chat mode: the largest guidelines file ``/file <path>`` may attach, in bytes
#: (architecture.md §2.3). The whole transcript — every attachment included — is
#: sent again on each Intake call, up to ``MAX_INTAKE_TURNS`` times, so an
#: attachment's size is paid for on every turn and counts against the model's
#: context window. 100 kB is an estimated 25,000-35,000 tokens of Spanish or
#: English text (at 3-4 bytes per token): room for a long guidelines document.
#: The context windows of the configured model slugs are not confirmed, so the
#: default is deliberately modest; raise it once they are. A larger file is
#: refused by the CLI with a message, and the chat continues.
DEFAULT_MAX_ATTACHMENT_BYTES = 100_000

#: Per-stage turn cap default (architecture.md §6.7); the Judge stage overrides
#: this to 3 in its own definition.
DEFAULT_MAX_TURNS = 6

#: HTTP request timeout for model calls, in seconds.
DEFAULT_REQUEST_TIMEOUT_S = 120.0

#: Name of the required secret. Read with NO default; the app fails loudly if
#: it is missing.
OPENROUTER_API_KEY_ENV = "OPENROUTER_API_KEY"

#: Per-run JSONL trace of full prompts/outputs (architecture.md §6.7, §9). Local
#: only — written under ``data/output/`` which is gitignored; never uploaded to a
#: third-party service (no LangSmith/Langfuse). ``THESIS_TRACE_ENABLED`` toggles
#: it off entirely (``trace_dir`` becomes ``None``); ``THESIS_TRACE_DIR``
#: overrides the directory.
TRACE_DIR_ENV = "THESIS_TRACE_DIR"
TRACE_ENABLED_ENV = "THESIS_TRACE_ENABLED"

#: Explicit reference-heading override; unset/empty means "derive from the
#: DocSpec language" (see DEFAULT_REFERENCES_HEADING).
REFERENCES_HEADING_ENV = "REFERENCES_HEADING"

#: Chat-mode overrides: the Intake agent's model tier and the conversation cap.
INTAKE_TIER_ENV = "INTAKE_TIER"
MAX_INTAKE_TURNS_ENV = "MAX_INTAKE_TURNS"

#: Chat-mode overrides: the size cap of a ``/file`` attachment, and the folder
#: the CLI saves confirmed DocSpecs to (architecture.md §3.1, ``data/specs/``).
MAX_ATTACHMENT_BYTES_ENV = "MAX_ATTACHMENT_BYTES"
SPECS_DIR_ENV = "SPECS_DIR"

#: Every environment variable :func:`load_config` reads — documented one by one
#: in ``.env.example`` (a unit test keeps the two in sync, and another proves
#: this list is complete). The test suite clears all of them so a value exported
#: in the developer's shell can never change a test outcome.
CONFIG_ENV_VARS: tuple[str, ...] = (
    OPENROUTER_API_KEY_ENV,
    "OPENROUTER_BASE_URL",
    "OPENROUTER_MODEL_PRO",
    "OPENROUTER_MODEL_FLASH",
    "OPENROUTER_MODEL_QWEN_PLUS",
    "OPENROUTER_PRICE_PRO_INPUT",
    "OPENROUTER_PRICE_PRO_OUTPUT",
    "OPENROUTER_PRICE_FLASH_INPUT",
    "OPENROUTER_PRICE_FLASH_OUTPUT",
    "OPENROUTER_PRICE_QWEN_PLUS_INPUT",
    "OPENROUTER_PRICE_QWEN_PLUS_OUTPUT",
    "REQUEST_TIMEOUT_S",
    "MAX_TURNS",
    "MAX_REVIEW_PASSES",
    "MAX_JUDGE_RETRIES",
    "MAX_OUTLINE_RETRIES",
    "MAX_EMPTY_SECTION_RETRIES",
    MAX_INTAKE_TURNS_ENV,
    INTAKE_TIER_ENV,
    MAX_ATTACHMENT_BYTES_ENV,
    REFERENCES_HEADING_ENV,
    "ROOT_DIR",
    "DATA_DIR",
    "SOURCE_OF_TRUTH_DIR",
    "SOURCES_DIR",
    "INPUT_DIR",
    SPECS_DIR_ENV,
    "OUTPUT_DIR",
    "DRAFTS_DIR",
    TRACE_ENABLED_ENV,
    TRACE_DIR_ENV,
)


class ConfigError(RuntimeError):
    """Raised when required configuration (a secret) is missing or empty."""


@dataclass(frozen=True, slots=True)
class ModelPrice:
    """Per-tier token pricing in USD per 1M tokens, for cost accounting."""

    input_usd_per_mtok: float
    output_usd_per_mtok: float


@dataclass(frozen=True, slots=True)
class AppConfig:
    """Typed, immutable snapshot of the application's configuration."""

    root_dir: Path

    # data/ I/O contract (architecture.md §3.1)
    data_dir: Path
    source_of_truth_dir: Path
    sources_dir: Path
    input_dir: Path
    #: Where the CLI saves the DocSpecs confirmed in ``chat`` mode. Written by
    #: the CLI only; no agent reads or writes it.
    specs_dir: Path
    output_dir: Path
    drafts_dir: Path
    #: Per-run trace directory, or ``None`` when tracing is disabled.
    trace_dir: Path | None

    # model backend (architecture.md §5)
    openrouter_base_url: str
    openrouter_api_key: str
    model_pro: str
    model_flash: str
    model_qwen_plus: str
    model_prices: dict[str, ModelPrice]

    # timeouts / caps (architecture.md §6)
    request_timeout_s: float
    max_turns: int
    max_review_passes: int
    max_judge_retries: int
    max_outline_retries: int
    max_empty_section_retries: int

    # chat mode (architecture.md §2.3, §5)
    #: Model tier of the Intake agent — always one of the configured tiers.
    intake_tier: str
    #: Hard cap on Intake agent calls in one chat (see DEFAULT_MAX_INTAKE_TURNS).
    max_intake_turns: int
    #: Largest ``/file`` attachment the chat accepts, in bytes.
    max_attachment_bytes: int

    # document assembly (architecture.md §2.1)
    #: The explicit ``REFERENCES_HEADING`` override, or ``None`` when it is not
    #: set — then the controller derives the heading from ``DocSpec.language``.
    references_heading: str | None

    def models_by_tier(self) -> dict[str, str]:
        """Map each configured tier name to its model slug (never inline slugs)."""
        return {
            TIER_PRO: self.model_pro,
            TIER_FLASH: self.model_flash,
            TIER_QWEN_PLUS: self.model_qwen_plus,
        }

    def model_for_tier(self, tier: str) -> str:
        """Resolve a tier name to its configured model slug.

        Raises :class:`ConfigError` for an unknown tier so a typo never
        silently reaches the model backend.
        """
        try:
            return self.models_by_tier()[tier]
        except KeyError as exc:
            known = ", ".join(sorted(self.models_by_tier()))
            raise ConfigError(
                f"Unknown model tier {tier!r}; known tiers: {known}."
            ) from exc

    def price_for_tier(self, tier: str) -> ModelPrice:
        """Resolve a tier name to its :class:`ModelPrice` (0.0 if unpriced)."""
        # model_for_tier validates the tier name first.
        self.model_for_tier(tier)
        return self.model_prices.get(
            tier,
            ModelPrice(DEFAULT_PRICE_INPUT_PER_MTOK, DEFAULT_PRICE_OUTPUT_PER_MTOK),
        )


def _env_str(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value if value is not None and value != "" else default


def _env_optional_str(name: str) -> str | None:
    """The stripped value of ``name``, or ``None`` when unset or blank.

    Distinguishes "explicitly set" from "use the default", so a caller can
    derive its own default (e.g. from the document's language).
    """
    value = os.environ.get(name)
    if value is None or not value.strip():
        return None
    return value.strip()


def _env_path(name: str, default: Path) -> Path:
    value = os.environ.get(name)
    return Path(value).expanduser() if value else default


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {value!r}") from exc


def _env_float(name: str, default: float) -> float:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    try:
        return float(value)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {value!r}") from exc


def _env_tier(name: str, default: str) -> str:
    """A model tier name read from ``name`` (trimmed, case-insensitive).

    Raises :class:`ConfigError` for a value that is not a configured tier, so a
    typo fails loudly at startup instead of when the agent is first built.
    """
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    tier = value.strip().lower()
    if tier not in KNOWN_TIERS:
        known = ", ".join(KNOWN_TIERS)
        raise ConfigError(f"{name} must be one of: {known}; got {value!r}")
    return tier


def _env_price(prefix: str) -> ModelPrice:
    """Read ``<prefix>_INPUT`` / ``<prefix>_OUTPUT`` USD-per-1M-token prices."""
    return ModelPrice(
        input_usd_per_mtok=_env_float(f"{prefix}_INPUT", DEFAULT_PRICE_INPUT_PER_MTOK),
        output_usd_per_mtok=_env_float(
            f"{prefix}_OUTPUT", DEFAULT_PRICE_OUTPUT_PER_MTOK
        ),
    )


def _require_secret(name: str) -> str:
    value = os.environ.get(name)
    if value is None or value == "":
        raise ConfigError(
            f"Required secret {name} is not set. "
            f"Add it to your .env (see .env.example) — it has no default."
        )
    return value


def load_config() -> AppConfig:
    """Build the :class:`AppConfig` from the environment with safe defaults.

    Raises :class:`ConfigError` if the required ``OPENROUTER_API_KEY`` secret is
    missing or empty. All other values fall back to the documented defaults.
    """
    root_dir = _env_path("ROOT_DIR", ROOT_DIR)
    data_dir = _env_path("DATA_DIR", root_dir / "data")
    output_dir = _env_path("OUTPUT_DIR", data_dir / "output")

    trace_enabled = _env_bool(TRACE_ENABLED_ENV, True)
    trace_dir = (
        _env_path(TRACE_DIR_ENV, output_dir / "traces") if trace_enabled else None
    )

    model_prices = {
        TIER_PRO: _env_price("OPENROUTER_PRICE_PRO"),
        TIER_FLASH: _env_price("OPENROUTER_PRICE_FLASH"),
        TIER_QWEN_PLUS: _env_price("OPENROUTER_PRICE_QWEN_PLUS"),
    }

    return AppConfig(
        root_dir=root_dir,
        data_dir=data_dir,
        source_of_truth_dir=_env_path(
            "SOURCE_OF_TRUTH_DIR", data_dir / "source-of-truth"
        ),
        sources_dir=_env_path("SOURCES_DIR", data_dir / "sources"),
        input_dir=_env_path("INPUT_DIR", data_dir / "input"),
        specs_dir=_env_path(SPECS_DIR_ENV, data_dir / "specs"),
        output_dir=output_dir,
        drafts_dir=_env_path("DRAFTS_DIR", output_dir / "drafts"),
        trace_dir=trace_dir,
        openrouter_base_url=_env_str(
            "OPENROUTER_BASE_URL", DEFAULT_OPENROUTER_BASE_URL
        ),
        openrouter_api_key=_require_secret(OPENROUTER_API_KEY_ENV),
        model_pro=_env_str("OPENROUTER_MODEL_PRO", DEFAULT_MODEL_PRO),
        model_flash=_env_str("OPENROUTER_MODEL_FLASH", DEFAULT_MODEL_FLASH),
        model_qwen_plus=_env_str("OPENROUTER_MODEL_QWEN_PLUS", DEFAULT_MODEL_QWEN_PLUS),
        model_prices=model_prices,
        request_timeout_s=_env_float("REQUEST_TIMEOUT_S", DEFAULT_REQUEST_TIMEOUT_S),
        max_turns=_env_int("MAX_TURNS", DEFAULT_MAX_TURNS),
        max_review_passes=_env_int("MAX_REVIEW_PASSES", DEFAULT_MAX_REVIEW_PASSES),
        max_judge_retries=_env_int("MAX_JUDGE_RETRIES", DEFAULT_MAX_JUDGE_RETRIES),
        max_outline_retries=_env_int(
            "MAX_OUTLINE_RETRIES", DEFAULT_MAX_OUTLINE_RETRIES
        ),
        max_empty_section_retries=_env_int(
            "MAX_EMPTY_SECTION_RETRIES", DEFAULT_MAX_EMPTY_SECTION_RETRIES
        ),
        intake_tier=_env_tier(INTAKE_TIER_ENV, DEFAULT_INTAKE_TIER),
        max_intake_turns=_env_int(MAX_INTAKE_TURNS_ENV, DEFAULT_MAX_INTAKE_TURNS),
        max_attachment_bytes=_env_int(
            MAX_ATTACHMENT_BYTES_ENV, DEFAULT_MAX_ATTACHMENT_BYTES
        ),
        references_heading=_env_optional_str(REFERENCES_HEADING_ENV),
    )
