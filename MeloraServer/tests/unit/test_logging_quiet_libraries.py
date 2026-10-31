"""CF9: en DEBUG, `httpx` y `httpcore` no registran URLs (la de Last.fm lleva `api_key` y `sk`)."""

from __future__ import annotations

import logging

import pytest

from melora.platform.logging import configure_logging


@pytest.fixture(autouse=True)
def _restore_logging():
    root = logging.getLogger()
    saved = (root.level, list(root.handlers))
    names = ("httpx", "httpcore")
    levels = {name: logging.getLogger(name).level for name in names}
    yield
    root.setLevel(saved[0])
    root.handlers[:] = saved[1]
    for name, level in levels.items():
        logging.getLogger(name).setLevel(level)


@pytest.mark.parametrize("name", ["httpx", "httpcore"])
def test_en_debug_httpx_y_httpcore_siguen_en_warning(name: str) -> None:
    configure_logging("DEBUG")
    assert logging.getLogger(name).getEffectiveLevel() == logging.WARNING
    assert not logging.getLogger(name).isEnabledFor(logging.INFO)
