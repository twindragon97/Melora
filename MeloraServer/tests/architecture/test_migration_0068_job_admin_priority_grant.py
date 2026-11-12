"""M24c-7 S8a: la 0068 concede a `melora_app` UPDATE solo sobre `acquisition_job.admin_priority`."""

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
    / "0068_job_admin_priority_grant.py"
)


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0068", _MIGRATION)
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


def test_la_0068_cuelga_de_la_0067() -> None:
    module: Any = _load()
    assert module.revision == "0068_job_admin_priority_grant"
    assert module.down_revision == "0067_queue_admin_writes"


def test_el_grant_es_por_columna_y_solo_de_admin_priority() -> None:
    assert _statements("upgrade") == [
        "GRANT UPDATE (admin_priority) ON public.acquisition_job TO melora_app"
    ]


def test_el_downgrade_revoca_la_misma_columna() -> None:
    assert _statements("downgrade") == [
        "REVOKE UPDATE (admin_priority) ON public.acquisition_job FROM melora_app"
    ]
