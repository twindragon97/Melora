"""M24b S2a: la 0069 concede a `melora_app` SELECT solo sobre `lastfm_cache_usage.measured_at`."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

_MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "melora"
    / "migrations"
    / "versions"
    / "0069_instance_read_grants.py"
)


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0069", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _statements(function_name: str) -> list[str]:
    module = _load()
    emitted: list[str] = []

    class _Op:
        @staticmethod
        def execute(sql: str) -> None:
            emitted.append(sql)

    module.op = _Op()
    getattr(module, function_name)()
    return emitted


def test_la_0069_cuelga_de_la_0068() -> None:
    module: Any = _load()
    assert module.revision == "0069_instance_read_grants"
    assert module.down_revision == "0068_job_admin_priority_grant"


def test_el_grant_es_por_columna_y_solo_de_measured_at() -> None:
    assert _statements("upgrade") == [
        "GRANT SELECT (measured_at) ON public.lastfm_cache_usage TO melora_app"
    ]


def test_el_downgrade_revoca_solo_esa_columna() -> None:
    assert _statements("downgrade") == [
        "REVOKE SELECT (measured_at) ON public.lastfm_cache_usage FROM melora_app"
    ]
