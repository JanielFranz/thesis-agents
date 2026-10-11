"""Unit tests for the root config module (features 1, 13, 14, 15 and 16).

Besides the defaults/overrides of :func:`config.load_config`, these tests pin
the env-var contract: ``config.CONFIG_ENV_VARS`` is exactly the set of names
``load_config`` reads, ``.env.example`` documents every one of them (commented
out, no secret value), and the suite is hermetic — exporting tunables such as
``REFERENCES_HEADING`` / ``MAX_OUTLINE_RETRIES`` / ``MAX_INTAKE_TURNS`` /
``INTAKE_TIER`` / ``MAX_ATTACHMENT_BYTES`` / ``SPECS_DIR`` in the shell cannot
change a test outcome (proved by re-running the suite in a subprocess with them
set).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import config
from config import (
    CONFIG_ENV_VARS,
    DEFAULT_INTAKE_TIER,
    DEFAULT_MAX_ATTACHMENT_BYTES,
    DEFAULT_MAX_EMPTY_SECTION_RETRIES,
    DEFAULT_MAX_INTAKE_TURNS,
    DEFAULT_MAX_JUDGE_RETRIES,
    DEFAULT_MAX_OUTLINE_RETRIES,
    DEFAULT_MAX_REVIEW_PASSES,
    DEFAULT_MODEL_FLASH,
    DEFAULT_MODEL_PRO,
    DEFAULT_OPENROUTER_BASE_URL,
    KNOWN_TIERS,
    OPENROUTER_API_KEY_ENV,
    ROOT_DIR,
    TIER_FLASH,
    TIER_PRO,
    TIER_QWEN_PLUS,
    AppConfig,
    ConfigError,
    load_config,
)

#: ``# NAME=value`` lines of .env.example (commented-out documentation).
_DOCUMENTED_VAR_RE = re.compile(r"^#\s*([A-Z][A-Z0-9_]*)=(.*)$")
#: An active (uncommented) ``NAME=value`` assignment.
_ACTIVE_VAR_RE = re.compile(r"^\s*([A-Z][A-Z0-9_]*)\s*=")


def test_load_config_returns_documented_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sentinel-key")
    cfg = load_config()

    assert isinstance(cfg, AppConfig)
    assert cfg.model_pro == DEFAULT_MODEL_PRO
    assert cfg.model_flash == DEFAULT_MODEL_FLASH
    assert cfg.openrouter_base_url == DEFAULT_OPENROUTER_BASE_URL
    assert cfg.openrouter_api_key == "sentinel-key"


def test_load_config_uses_fixed_loop_caps() -> None:
    cfg = load_config()

    assert cfg.max_review_passes == DEFAULT_MAX_REVIEW_PASSES == 2
    assert cfg.max_judge_retries == DEFAULT_MAX_JUDGE_RETRIES == 2


def test_load_config_data_paths_are_under_root() -> None:
    cfg = load_config()

    assert cfg.data_dir == cfg.root_dir / "data"
    assert cfg.source_of_truth_dir == cfg.data_dir / "source-of-truth"
    assert cfg.sources_dir == cfg.data_dir / "sources"
    assert cfg.input_dir == cfg.data_dir / "input"
    assert cfg.output_dir == cfg.data_dir / "output"
    assert cfg.drafts_dir == cfg.output_dir / "drafts"
    assert all(isinstance(p, Path) for p in (cfg.data_dir, cfg.drafts_dir))


def test_load_config_missing_secret_raises_config_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    with pytest.raises(ConfigError, match="OPENROUTER_API_KEY"):
        load_config()


def test_load_config_empty_secret_raises_config_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "")

    with pytest.raises(ConfigError):
        load_config()


def test_load_config_env_overrides_model_and_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("OPENROUTER_MODEL_PRO", "vendor/custom-pro")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "custom-data"))
    monkeypatch.setenv("MAX_REVIEW_PASSES", "5")

    cfg = load_config()

    assert cfg.model_pro == "vendor/custom-pro"
    assert cfg.data_dir == tmp_path / "custom-data"
    assert cfg.max_review_passes == 5


def test_importing_config_does_not_read_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Import-safety: module-level constants exist without any secret present.
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    assert config.DEFAULT_MODEL_PRO == DEFAULT_MODEL_PRO
    assert config.ROOT_DIR.is_dir()


# --- Feature 13/16 tunables -------------------------------------------------


def test_load_config_outline_empty_section_and_references_tunables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    defaults = load_config()
    assert defaults.max_outline_retries == DEFAULT_MAX_OUTLINE_RETRIES == 2
    assert defaults.max_empty_section_retries == DEFAULT_MAX_EMPTY_SECTION_RETRIES
    assert defaults.max_empty_section_retries == 1
    # Not explicitly set -> None: the controller derives it from the language.
    assert defaults.references_heading is None

    monkeypatch.setenv("MAX_OUTLINE_RETRIES", "5")
    monkeypatch.setenv("MAX_EMPTY_SECTION_RETRIES", "3")
    monkeypatch.setenv("REFERENCES_HEADING", "  Referencias bibliográficas ")
    overridden = load_config()

    assert overridden.max_outline_retries == 5
    assert overridden.max_empty_section_retries == 3
    assert overridden.references_heading == "Referencias bibliográficas"


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
def test_load_config_blank_references_heading_is_not_explicit(
    monkeypatch: pytest.MonkeyPatch, blank: str
) -> None:
    monkeypatch.setenv("REFERENCES_HEADING", blank)

    assert load_config().references_heading is None


@pytest.mark.parametrize(
    "name",
    [
        "MAX_OUTLINE_RETRIES",
        "MAX_EMPTY_SECTION_RETRIES",
        "MAX_INTAKE_TURNS",
        "MAX_ATTACHMENT_BYTES",
    ],
)
def test_load_config_rejects_non_integer_retry_caps(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setenv(name, "many")

    with pytest.raises(ConfigError, match=name):
        load_config()


# --- Feature 14 tunables (chat mode) ----------------------------------------


def test_load_config_intake_tunables_defaults_and_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    defaults = load_config()
    # Safe defaults: the cheap tier (a human confirms the intake's output) and
    # a bounded conversation.
    assert defaults.intake_tier == DEFAULT_INTAKE_TIER == TIER_FLASH == "flash"
    assert defaults.max_intake_turns == DEFAULT_MAX_INTAKE_TURNS == 30
    assert defaults.model_for_tier(defaults.intake_tier) == DEFAULT_MODEL_FLASH

    monkeypatch.setenv("INTAKE_TIER", "pro")
    monkeypatch.setenv("MAX_INTAKE_TURNS", "12")
    overridden = load_config()

    assert overridden.intake_tier == TIER_PRO
    assert overridden.max_intake_turns == 12
    assert overridden.model_for_tier(overridden.intake_tier) == DEFAULT_MODEL_PRO


@pytest.mark.parametrize(
    ("raw", "tier"),
    [("  PRO ", TIER_PRO), ("Qwen_Plus", TIER_QWEN_PLUS), ("FLASH\n", TIER_FLASH)],
)
def test_load_config_intake_tier_is_trimmed_and_case_insensitive(
    monkeypatch: pytest.MonkeyPatch, raw: str, tier: str
) -> None:
    monkeypatch.setenv("INTAKE_TIER", raw)

    assert load_config().intake_tier == tier


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
def test_load_config_blank_intake_tier_uses_the_default(
    monkeypatch: pytest.MonkeyPatch, blank: str
) -> None:
    monkeypatch.setenv("INTAKE_TIER", blank)

    assert load_config().intake_tier == DEFAULT_INTAKE_TIER


@pytest.mark.parametrize(
    "unknown", ["turbo", "deepseek/deepseek-v4-flash", "pro flash"]
)
def test_load_config_unknown_intake_tier_fails_loudly(
    monkeypatch: pytest.MonkeyPatch, unknown: str
) -> None:
    """A typo is rejected at startup, not when the agent is first built."""
    monkeypatch.setenv("INTAKE_TIER", unknown)

    with pytest.raises(ConfigError, match="INTAKE_TIER") as excinfo:
        load_config()

    # The message lists the valid tier names.
    for tier in KNOWN_TIERS:
        assert tier in str(excinfo.value)


# --- Feature 15 tunables (chat mode in the CLI) -----------------------------


def test_load_config_specs_dir_default_and_overrides(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    defaults = load_config()
    # architecture.md §3.1: data/specs/, next to the other data folders.
    assert defaults.specs_dir == defaults.data_dir / "specs"
    assert defaults.specs_dir == ROOT_DIR / "data" / "specs"

    monkeypatch.setenv("DATA_DIR", str(tmp_path / "custom-data"))
    assert load_config().specs_dir == tmp_path / "custom-data" / "specs"

    # SPECS_DIR wins over the DATA_DIR-derived default.
    monkeypatch.setenv("SPECS_DIR", str(tmp_path / "my-specs"))
    overridden = load_config()
    assert overridden.specs_dir == tmp_path / "my-specs"
    assert overridden.input_dir == tmp_path / "custom-data" / "input"


def test_load_config_max_attachment_bytes_default_and_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    defaults = load_config()
    assert defaults.max_attachment_bytes == DEFAULT_MAX_ATTACHMENT_BYTES == 100_000

    monkeypatch.setenv("MAX_ATTACHMENT_BYTES", "2048")

    assert load_config().max_attachment_bytes == 2048


def test_known_tiers_are_exactly_the_configured_model_tiers() -> None:
    cfg = load_config()

    assert set(KNOWN_TIERS) == set(cfg.models_by_tier())
    assert len(KNOWN_TIERS) == len(set(KNOWN_TIERS)) == 3


# --- The env-var contract: CONFIG_ENV_VARS, .env.example, hermetic tests ---


class _RecordingEnviron(dict[str, str]):
    """A dict standing in for ``os.environ`` that records every name read."""

    def __init__(self, values: dict[str, str]) -> None:
        super().__init__(values)
        self.read: list[str] = []

    def get(self, key: str, default: str | None = None) -> str | None:
        self.read.append(key)
        return super().get(key, default)

    def __getitem__(self, key: str) -> str:
        self.read.append(key)
        return super().__getitem__(key)

    def __contains__(self, key: object) -> bool:
        self.read.append(str(key))
        return super().__contains__(key)


def test_config_env_vars_is_exactly_what_load_config_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = _RecordingEnviron({OPENROUTER_API_KEY_ENV: "sentinel-key"})
    monkeypatch.setattr(config, "os", SimpleNamespace(environ=recorder))

    cfg = load_config()

    assert cfg.openrouter_api_key == "sentinel-key"
    assert set(recorder.read) == set(CONFIG_ENV_VARS)
    assert len(CONFIG_ENV_VARS) == len(set(CONFIG_ENV_VARS))


def _env_example_lines() -> list[str]:
    return (ROOT_DIR / ".env.example").read_text(encoding="utf-8").splitlines()


def test_env_example_documents_every_config_env_var() -> None:
    documented = {
        match.group(1)
        for line in _env_example_lines()
        if (match := _DOCUMENTED_VAR_RE.match(line.strip())) is not None
    }

    assert set(CONFIG_ENV_VARS) <= documented
    # Includes the variables added by features 13 and 16.
    for name in ("MAX_OUTLINE_RETRIES", "MAX_EMPTY_SECTION_RETRIES"):
        assert name in documented
    assert "REFERENCES_HEADING" in documented
    # ... and the chat-mode variables added by features 14 and 15.
    for name in (
        "MAX_INTAKE_TURNS",
        "INTAKE_TIER",
        "MAX_ATTACHMENT_BYTES",
        "SPECS_DIR",
    ):
        assert name in CONFIG_ENV_VARS
        assert name in documented


def test_env_example_is_commented_out_and_has_no_secret_value() -> None:
    lines = _env_example_lines()

    assert [line for line in lines if _ACTIVE_VAR_RE.match(line)] == []
    secret_lines = [
        line.strip()
        for line in lines
        if line.strip().startswith(f"# {OPENROUTER_API_KEY_ENV}=")
    ]
    assert secret_lines == [f"# {OPENROUTER_API_KEY_ENV}="]
    documented = {
        match.group(1): match.group(2).strip()
        for line in lines
        if (match := _DOCUMENTED_VAR_RE.match(line.strip())) is not None
    }
    # Defaults are documented next to the names.
    assert documented["MAX_OUTLINE_RETRIES"] == str(DEFAULT_MAX_OUTLINE_RETRIES)
    assert documented["MAX_EMPTY_SECTION_RETRIES"] == str(
        DEFAULT_MAX_EMPTY_SECTION_RETRIES
    )
    assert documented["MAX_REVIEW_PASSES"] == str(DEFAULT_MAX_REVIEW_PASSES)
    assert documented["MAX_INTAKE_TURNS"] == str(DEFAULT_MAX_INTAKE_TURNS)
    assert documented["INTAKE_TIER"] == DEFAULT_INTAKE_TIER
    assert documented["MAX_ATTACHMENT_BYTES"] == str(DEFAULT_MAX_ATTACHMENT_BYTES)
    assert documented["SPECS_DIR"] == "<DATA_DIR>/specs"
    # REFERENCES_HEADING has no fixed default: uncommenting it must not look
    # like "the default" and silently force English headings.
    assert documented["REFERENCES_HEADING"] == "<derived from DocSpec.language>"


def test_isolate_env_clears_every_config_env_var() -> None:
    """The autouse conftest fixture leaves only the dummy key of CONFIG_ENV_VARS."""
    present = [name for name in CONFIG_ENV_VARS if name in os.environ]

    assert present == [OPENROUTER_API_KEY_ENV]


def test_suite_passes_with_tunables_exported_in_the_shell(tmp_path: Path) -> None:
    """Re-run the unit suite with non-default tunables exported: still green.

    Before feature 16, ``REFERENCES_HEADING=Bib`` failed 9 tests and
    ``MAX_OUTLINE_RETRIES=7`` failed 1. The chat-mode tunables of feature 14
    (``MAX_INTAKE_TURNS`` / ``INTAKE_TIER``) and of feature 15
    (``MAX_ATTACHMENT_BYTES`` / ``SPECS_DIR``) are exported too. The nested run
    excludes this test (no recursion) and uses its own ``--basetemp``;
    ``sys.executable`` is the uv environment's interpreter, so nothing is
    installed or fetched.
    """
    this_test = "tests/unit/test_config.py::" + (
        "test_suite_passes_with_tunables_exported_in_the_shell"
    )
    env = {
        **os.environ,
        "REFERENCES_HEADING": "Bib",
        "MAX_OUTLINE_RETRIES": "7",
        "MAX_EMPTY_SECTION_RETRIES": "4",
        "MAX_REVIEW_PASSES": "9",
        "MAX_JUDGE_RETRIES": "9",
        "MAX_INTAKE_TURNS": "3",
        "INTAKE_TIER": "pro",
        "MAX_ATTACHMENT_BYTES": "7",
        "SPECS_DIR": str(tmp_path / "shell-specs"),
        "OPENROUTER_MODEL_PRO": "vendor/shell-pro",
        "OUTPUT_DIR": str(tmp_path / "shell-output"),
        "THESIS_TRACE_ENABLED": "false",
    }

    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests",
            "-q",
            "-m",
            "not integration",
            "-p",
            "no:cacheprovider",
            f"--basetemp={tmp_path / 'nested'}",
            "--deselect",
            this_test,
        ],
        cwd=ROOT_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )

    summary = completed.stdout.strip().splitlines()[-1]
    assert completed.returncode == 0, completed.stdout[-4000:]
    assert re.search(r"\b\d+ passed\b", summary), summary
    assert "failed" not in summary and "error" not in summary, summary
