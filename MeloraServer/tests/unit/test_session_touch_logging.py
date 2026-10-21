"""M19 S9d (A-S9-1): el aviso de `touch_last_seen` no lleva el `session_id`."""

from __future__ import annotations

import logging
import uuid
from typing import Any

import pytest

from melora.identity.session_validation import SessionValidator


class _UnreachableEngine:
    def connect(self) -> Any:
        raise OSError("base inalcanzable")


async def test_un_fallo_al_tocar_last_seen_se_registra_sin_el_session_id(
    caplog: pytest.LogCaptureFixture,
) -> None:
    session_id = uuid.uuid4()
    validator = SessionValidator(engine=_UnreachableEngine(), last_seen_throttle_seconds=60)  # type: ignore[arg-type]

    with caplog.at_level(logging.WARNING):
        await validator.touch_last_seen(session_id)

    assert caplog.records, "el fallo debe dejar un aviso"
    assert str(session_id) not in caplog.text
    assert "OSError" in caplog.text
