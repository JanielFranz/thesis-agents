"""Shared pytest fixtures for the thesis-agents-python suite.

Test isolation: unit tests must never read the real ``.env``, reach a real
service, or depend on the developer's shell. The autouse ``_isolate_env``
fixture removes EVERY environment variable ``config.py`` reads
(``config.CONFIG_ENV_VARS`` — tunables such as ``REFERENCES_HEADING`` /
``MAX_OUTLINE_RETRIES`` / ``MAX_INTAKE_TURNS`` / ``INTAKE_TIER`` /
``MAX_ATTACHMENT_BYTES``, paths such as ``SPECS_DIR``, model slugs — a name
added to that tuple is isolated automatically) and then injects a dummy
``OPENROUTER_API_KEY``, so ``load_config()`` returns the documented defaults
deterministically, whatever is exported in the shell. Tests that need a value
set (or the secret unset) change it via ``monkeypatch`` themselves.
"""

from __future__ import annotations

import pytest

from config import CONFIG_ENV_VARS, OPENROUTER_API_KEY_ENV

DUMMY_API_KEY = "test-openrouter-key-not-a-real-secret"


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear every config env var, then inject a dummy API key."""
    for name in CONFIG_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(OPENROUTER_API_KEY_ENV, DUMMY_API_KEY)
