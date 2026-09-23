"""ADR-0010 §3.3.2: el worker no arranca si el esquema no coincide con el código.

Migra `melora_ci` de verdad a la cabeza del código y después finge que el
código espera una cabeza distinta, para comprobar que `check_schema_or_raise`
lo detecta y levanta `SchemaMismatchError` en vez de dejar operar al worker
contra un esquema desconocido.
"""

from __future__ import annotations

import pytest

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.errors import SchemaMismatchError
from melora.worker import main as worker_main


async def test_worker_refuses_to_start_when_schema_head_mismatches(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    await apply_migrations()  # deja melora_ci en la cabeza real del código

    monkeypatch.setattr(
        worker_main, "code_head_revision", lambda: "0000_head_that_does_not_exist"
    )

    with pytest.raises(SchemaMismatchError):
        await worker_main.check_schema_or_raise(test_db_env)
