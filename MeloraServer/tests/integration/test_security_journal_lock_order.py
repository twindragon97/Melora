"""Orden de bloqueo N5 del diario de seguridad, ejercitado con codigo de produccion (M24a-1a).

ADR-0039 §6 / spec `docs/specifications/m24a-users.md` §1.7: `stage` toma `FOR UPDATE` sobre la unica fila de
`security_journal_state`, asi que debe ser el ULTIMO candado de cualquier transaccion de seguridad. Si una
operacion tomara el contador antes que la fila de usuario, otra que ya tuviera esa fila y esperase el contador
formaria un ciclo (SQLSTATE 40P01) o un cuelgue.

Estas pruebas no escriben ningun orden de bloqueo propio: conducen `/me/password` y `reset_owner_password` reales.
La segunda fuerza el entrelazado que importa (ambas operaciones sobre la MISMA fila de usuario, la del Owner):
el break-glass se detiene justo antes de su `stage` hasta que la otra operacion esta esperando un candado. Con
el orden correcto la otra espera la fila de usuario y todo termina; con el contador primero hay interbloqueo.

Las fixtures `env` y `client` son las de `test_me_password_end_to_end.py`.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity import owner_break_glass
from melora.identity.owner_break_glass import NewOwnerPassword, find_resettable_owner, reset_owner_password
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures)
    _NEW_PASSWORD,
    _OLD_PASSWORD,
    _PASSWORD_PATH,
    _Account,
    _Env,
    _account,
    _fetch,
    _mirror_rows,
    client,
    env,
)
from tests.support.subject_digest import TEST_KEYRING

WAIT_SECONDS = 20.0
LOCK_WAIT_POLL_SECONDS = 0.1
LOCK_WAIT_LIMIT_SECONDS = 10.0
_BREAK_GLASS_PASSWORD = "tendedero-azul-lluvia-4471"
# `pg_locks` es visible para cualquier rol; `pg_stat_activity` oculta las sesiones de otros roles (api vs dueno).
# Solo cuenta a quien espera POR el backend del break-glass: un `NOT granted` a secas veria esperas de todo el cluster.
_LOCK_WAITERS_SQL = text(
    "SELECT count(*) FROM (SELECT DISTINCT pid FROM pg_locks WHERE NOT granted AND pid <> pg_backend_pid()) waiter "
    "WHERE :break_glass_pid = ANY(pg_blocking_pids(waiter.pid))"
)


async def _change_password(client: httpx.AsyncClient, account: _Account) -> httpx.Response:
    return await client.post(
        _PASSWORD_PATH,
        headers=account.headers,
        json={"current_password": _OLD_PASSWORD, "new_password": _NEW_PASSWORD},
    )


async def _wait_for_lock_waiter(engine: AsyncEngine, break_glass_pid: int) -> bool:
    """Espera (acotado) a que alguna conexion este bloqueada por el backend dado; devuelve si la vio."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + LOCK_WAIT_LIMIT_SECONDS
    while loop.time() < deadline:
        async with engine.connect() as connection:
            waiters = (
                await connection.execute(_LOCK_WAITERS_SQL, {"break_glass_pid": break_glass_pid})
            ).scalar_one()
            await connection.rollback()
        if waiters:
            return True
        await asyncio.sleep(LOCK_WAIT_POLL_SECONDS)
    return False


async def test_n5_dos_cambios_de_contrasena_de_usuarios_distintos_a_la_vez_terminan(env: _Env, client) -> None:
    first = await _account(env, "listener")
    second = await _account(env, "listener")

    responses = await asyncio.wait_for(
        asyncio.gather(_change_password(client, first), _change_password(client, second)), WAIT_SECONDS
    )

    assert [response.status_code for response in responses] == [204, 204], [r.text for r in responses]
    generations: list[int] = []
    for account in (first, second):
        rows = await _mirror_rows(env, account.user_id)
        assert len(rows) == 1
        generations.append(rows[0]["generation"])
    assert sorted(generations) == [env.base + 1, env.base + 2]


async def test_n5_break_glass_y_cambio_propio_sobre_el_mismo_owner_no_se_interbloquean(
    env: _Env, client, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await _account(env, "owner")
    monkeypatch.setattr(owner_break_glass, "security_journal_directory", lambda: env.journal_directory)

    real_stage = owner_break_glass.stage
    break_glass_at_stage = asyncio.Event()
    other_operation_waited: list[bool] = []

    async def stage_after_the_other_operation_waits(connection: Any, *args: Any, **kwargs: Any) -> int:
        # El break-glass ya tiene la fila del Owner (`_lock_active_owner`) y aun no ha tocado el contador.
        break_glass_pid = (await connection.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        break_glass_at_stage.set()
        other_operation_waited.append(await _wait_for_lock_waiter(env.owner_engine, break_glass_pid))
        return await real_stage(connection, *args, **kwargs)

    monkeypatch.setattr(owner_break_glass, "stage", stage_after_the_other_operation_waits)

    async def break_glass() -> None:
        found = await find_resettable_owner(env.settings)
        await reset_owner_password(env.settings, found, NewOwnerPassword(_BREAK_GLASS_PASSWORD), TEST_KEYRING)

    break_glass_task = asyncio.create_task(break_glass())
    own_change_task: asyncio.Task[httpx.Response] | None = None
    try:
        await asyncio.wait_for(break_glass_at_stage.wait(), WAIT_SECONDS)
        own_change_task = asyncio.create_task(_change_password(client, owner))
        outcomes = await asyncio.wait_for(
            asyncio.gather(break_glass_task, own_change_task, return_exceptions=True), WAIT_SECONDS
        )
    finally:
        for task in (break_glass_task, own_change_task):
            if task is not None and not task.done():
                task.cancel()
        await asyncio.gather(
            *(task for task in (break_glass_task, own_change_task) if task is not None),
            return_exceptions=True,
        )

    break_glass_outcome, own_change_outcome = outcomes
    assert not isinstance(break_glass_outcome, BaseException), repr(break_glass_outcome)
    assert not isinstance(own_change_outcome, BaseException), repr(own_change_outcome)
    assert other_operation_waited == [True], "el cambio propio no llego a esperar un candado: entrelazado no forzado"
    # 403: el break-glass cambio el hash primero y la contrasena verificada dejo de ser la actual. 204: gano el cambio.
    assert own_change_outcome.status_code in (204, 403), own_change_outcome.text

    rows = await _mirror_rows(env, owner.user_id)
    expected = 2 if own_change_outcome.status_code == 204 else 1
    assert [row["generation"] for row in rows] == list(range(env.base + 1, env.base + 1 + expected))
    assert await _fetch(env, "SELECT 1 AS ok FROM app_user WHERE id = :id", {"id": owner.user_id})
