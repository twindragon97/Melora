"""Enganche de la copia nocturna al `lifespan` de `api` (M25 P7): sin base, solo `tmp_path` y dobles."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from melora.interfaces.http import app as app_module
from melora.interfaces.http.app import (
    NIGHTLY_BACKUP_ENABLED_ENV,
    _start_nightly_backup,
    _stop_task,
    build_last_good_backup_at,
    nightly_backup_enabled,
)
from tests.unit.test_backup_retention import _make_backup, _stamp

_WAIT_SECONDS = 5


def _fake_mirror(instance_id: str):
    async def read_mirror_state(engine: object) -> SimpleNamespace:
        return SimpleNamespace(instance_id=instance_id)

    return read_mirror_state


def test_la_puerta_esta_cerrada_por_omision_y_con_valores_ajenos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(NIGHTLY_BACKUP_ENABLED_ENV, raising=False)
    assert nightly_backup_enabled() is False
    for value in ("", "0", "false", "no", "off", "talvez"):
        monkeypatch.setenv(NIGHTLY_BACKUP_ENABLED_ENV, value)
        assert nightly_backup_enabled() is False, value


def test_la_puerta_se_abre_con_un_valor_afirmativo(monkeypatch: pytest.MonkeyPatch) -> None:
    for value in ("1", "true", "TRUE", " yes ", "on"):
        monkeypatch.setenv(NIGHTLY_BACKUP_ENABLED_ENV, value)
        assert nightly_backup_enabled() is True, value


async def test_con_la_puerta_cerrada_no_se_arranca_ninguna_tarea() -> None:
    app = SimpleNamespace(state=SimpleNamespace(nightly_backup_loop=None))
    assert _start_nightly_backup(app) is None  # type: ignore[arg-type]
    assert not [t for t in asyncio.all_tasks() if t.get_name() == "nightly-backup"]


async def test_con_la_puerta_abierta_se_arranca_y_se_cancela_al_apagar() -> None:
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def fake_loop() -> None:
        started.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    app = SimpleNamespace(state=SimpleNamespace(nightly_backup_loop=fake_loop))
    task = _start_nightly_backup(app)  # type: ignore[arg-type]
    assert task is not None
    assert task.get_name() == "nightly-backup"
    await asyncio.wait_for(started.wait(), timeout=_WAIT_SECONDS)
    await asyncio.wait_for(_stop_task(task), timeout=_WAIT_SECONDS)
    assert cancelled.is_set()
    assert task.done()


async def test_last_good_backup_at_da_el_instante_utc_de_la_copia_buena_mas_reciente(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_module, "read_mirror_state", _fake_mirror("inst-1"))
    instance_dir = tmp_path / "inst-1"
    instance_dir.mkdir()
    _make_backup(instance_dir, _stamp(3))
    _make_backup(instance_dir, _stamp(5))
    _make_backup(instance_dir, _stamp(9), valid=False)

    last_good = build_last_good_backup_at(object(), str(tmp_path))  # type: ignore[arg-type]
    result = await asyncio.wait_for(last_good(), timeout=_WAIT_SECONDS)

    assert result == datetime(2026, 11, 5, 3, 0, 0, tzinfo=UTC)


async def test_last_good_backup_at_da_none_sin_copias_o_sin_directorio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_module, "read_mirror_state", _fake_mirror("inst-1"))
    last_good = build_last_good_backup_at(object(), str(tmp_path))  # type: ignore[arg-type]
    assert await asyncio.wait_for(last_good(), timeout=_WAIT_SECONDS) is None  # el directorio no existe

    (tmp_path / "inst-1").mkdir()
    assert await asyncio.wait_for(last_good(), timeout=_WAIT_SECONDS) is None  # existe y esta vacio


async def test_last_good_backup_at_resuelve_el_instance_id_en_cada_llamada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, day in (("inst-a", 3), ("inst-b", 7)):
        (tmp_path / name).mkdir()
        _make_backup(tmp_path / name, _stamp(day))
    current = {"id": "inst-a"}

    async def read_mirror_state(engine: object) -> SimpleNamespace:
        return SimpleNamespace(instance_id=current["id"])

    monkeypatch.setattr(app_module, "read_mirror_state", read_mirror_state)
    last_good = build_last_good_backup_at(object(), str(tmp_path))  # type: ignore[arg-type]

    assert await asyncio.wait_for(last_good(), timeout=_WAIT_SECONDS) == datetime(2026, 11, 3, 3, tzinfo=UTC)
    current["id"] = "inst-b"  # una restauracion cambio el espejo
    assert await asyncio.wait_for(last_good(), timeout=_WAIT_SECONDS) == datetime(2026, 11, 7, 3, tzinfo=UTC)


async def test_un_fallo_al_resolver_el_instance_id_se_propaga_al_bucle_y_no_al_arranque(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`last_good_backup_at` lanza; quien lo llama es `run_nightly_backup_loop`, que lo trata como «no se sabe»."""
    from melora.backup.nightly import run_nightly_backup_loop

    async def failing_mirror(engine: object) -> SimpleNamespace:
        raise OSError("base caida")

    monkeypatch.setattr(app_module, "read_mirror_state", failing_mirror)
    passes: list[int] = []

    async def fake_pass(*args: object, **kwargs: object) -> SimpleNamespace:
        passes.append(1)
        return SimpleNamespace(status=None, retention_error=None)

    async def stop_sleeping(seconds: float) -> None:
        raise asyncio.CancelledError

    last_good = build_last_good_backup_at(object(), str(tmp_path))  # type: ignore[arg-type]
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(
            run_nightly_backup_loop(
                object(),  # type: ignore[arg-type]
                object(),  # type: ignore[arg-type]
                lambda: object(),  # type: ignore[arg-type,return-value]
                last_good_backup_at=last_good,
                run_pass=fake_pass,  # type: ignore[arg-type]
                sleep=stop_sleeping,
            ),
            timeout=_WAIT_SECONDS,
        )
    assert passes == [1]
