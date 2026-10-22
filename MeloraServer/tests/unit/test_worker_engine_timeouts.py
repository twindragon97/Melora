"""El motor del worker fija los límites de tiempo del rol (M15 S-ops, ADR-0028 §2.7)."""

from __future__ import annotations

from typing import Any

import pytest

from melora.data import engine as engine_module
from melora.platform.config import DatabaseRoleCredentials, Settings


def _worker_settings() -> Settings:
    return Settings(
        db_host="postgres",
        db_port=5432,
        db_name="melora",
        db_owner=DatabaseRoleCredentials(user="melora_owner", password=None),
        db_app=DatabaseRoleCredentials(user="melora_app", password=None),
        db_worker=DatabaseRoleCredentials(user="melora_worker", password="x"),
        api_host="127.0.0.1",
        api_port=8000,
        log_level="INFO",
        migration_lock_timeout_ms=5000,
        worker_heartbeat_interval_seconds=15,
    )


def _captured_server_settings(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    captured: dict[str, Any] = {}

    def fake_create_async_engine(url: str, **kwargs: Any) -> object:
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(engine_module, "create_async_engine", fake_create_async_engine)
    engine_module.create_worker_engine(_worker_settings())
    return captured["connect_args"]["server_settings"]


def test_el_motor_del_worker_fija_statement_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _captured_server_settings(monkeypatch)["statement_timeout"] == "30000"


def test_el_motor_del_worker_fija_idle_in_transaction_session_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server_settings = _captured_server_settings(monkeypatch)
    assert server_settings["idle_in_transaction_session_timeout"] == "10000"
