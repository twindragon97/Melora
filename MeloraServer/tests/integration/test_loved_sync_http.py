"""M22b I4 (spec `m22b-loved-sync.md` §4.1 y §4.2): el bloque `loved_sync` y «Sync now» por HTTP real.

Arnés de `test_lastfm_t2`: `create_app` real, rol de la aplicación para el SQL de la API y el propietario
sólo para sembrar y leer. Los ítems y las filas de sincronización se siembran directamente.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from tests.integration.test_lastfm_t2 import BASE, Stack, _migrated, stack  # noqa: F401 - fixtures

LOVED_PATH = BASE + "/loved-sync"


async def _seed_sync_row(stack_: Stack, user_id: uuid.UUID, *, initial_done: bool = True) -> None:
    async with stack_.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO lastfm_loved_sync (user_id, initial_completed_at) "
                "VALUES (:u, CASE WHEN :done THEN now() - interval '2 hours' END)"
            ),
            {"u": user_id, "done": initial_done},
        )


async def _seed_signal(
    stack_: Stack, user_id: uuid.UUID, signal: str, *, outcome: str | None = "ok",
    due_in: timedelta = timedelta(days=1),
) -> None:
    async with stack_.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO lastfm_signal_sync (user_id, signal, next_due_at, last_success_at, last_outcome) "
                "VALUES (:u, :s, now() + :due, now() - interval '1 hour', :o)"
            ),
            {"u": user_id, "s": signal, "due": due_in, "o": outcome},
        )


async def _seed_item(
    stack_: Stack, user_id: uuid.UUID, title: str, state: str, *,
    track_id: uuid.UUID | None = None, like_outcome: str | None = None, removed: bool = False,
) -> None:
    async with stack_.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, "
                "normalizer_version, resolution_class, resolution_state, track_id, like_outcome, "
                "removed_locally_at) VALUES (:u, 'artista', :t, 'Artista', :t, 1, 'loved_bulk', :s, :tr, :o, "
                "CASE WHEN :rm THEN now() END)"
            ),
            {"u": user_id, "t": title, "s": state, "tr": track_id, "o": like_outcome, "rm": removed},
        )


async def _get_block(stack_: Stack, header) -> dict | None:
    response = await stack_.client.get(BASE, headers=header)
    assert response.status_code == 200, response.text
    return response.json()["loved_sync"]


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# --- 1. GET: recuentos ------------------------------------------------------------------------


async def test_get_cuenta_cada_estado_y_no_mezcla_usuarios(stack: Stack) -> None:
    user_id, header = await stack.login()
    other_id, _ = await stack.login()
    track_id = await stack.world.track()
    for who, name in ((user_id, "PrimeroLs"), (other_id, "SegundoLs")):
        await stack.seed_link(who, username=name)
        await _seed_sync_row(stack, who)
    await _seed_signal(stack, user_id, "loved_incremental")

    await _seed_item(stack, user_id, "pend", "pending_resolution")
    await _seed_item(stack, user_id, "pick", "needs_pick")
    await _seed_item(stack, user_id, "nomatch", "no_match")
    await _seed_item(stack, user_id, "fail", "failed")
    await _seed_item(stack, user_id, "added", "resolved", track_id=track_id, like_outcome="imported")
    await _seed_item(
        stack, user_id, "removed", "resolved", track_id=track_id, like_outcome="imported", removed=True
    )
    # Los ítems de otro usuario no pueden alterar los del primero.
    for title, state in (("o1", "pending_resolution"), ("o2", "failed"), ("o3", "no_match")):
        await _seed_item(stack, other_id, title, state)

    block = await _get_block(stack, header)

    assert block["total"] == 6
    assert block["added"] == 1
    assert block["pending"] == 1
    assert block["needs_pick"] == 1
    assert block["not_found"] == 1
    assert block["failed"] == 1
    expected = await stack.one(
        "SELECT last_success_at FROM lastfm_signal_sync WHERE user_id = :u AND signal = 'loved_incremental'",
        u=user_id,
    )
    assert abs(_parse(block["last_synced_at"]) - expected["last_success_at"]) < timedelta(seconds=1)


# --- 2. GET: casos sin datos ------------------------------------------------------------------


async def test_get_vinculado_sin_fila_de_sync_esta_importando_con_ceros(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.seed_link(user_id)

    block = await _get_block(stack, header)

    assert block["state"] == "importing"
    assert block["paused_reason"] is None
    assert [block[key] for key in ("total", "added", "pending", "needs_pick", "not_found", "failed")] == [0] * 6
    assert block["last_synced_at"] is None
    assert block["sync_now_available_at"] is None


async def test_get_sin_vinculo_devuelve_loved_sync_nulo(stack: Stack) -> None:
    _, header = await stack.login()

    assert await _get_block(stack, header) is None


async def test_get_con_vinculo_en_auth_error_esta_pausado(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.seed_link(user_id, status="auth_error")

    block = await _get_block(stack, header)

    assert block["state"] == "paused"
    assert block["paused_reason"] == "lastfm_unreachable"


# --- 3. POST «Sync now» -----------------------------------------------------------------------


async def _linked_with_signals(stack: Stack) -> tuple[uuid.UUID, dict[str, str]]:
    user_id, header = await stack.login()
    await stack.seed_link(user_id)
    await _seed_sync_row(stack, user_id)
    await _seed_signal(stack, user_id, "loved_incremental")
    await _seed_signal(stack, user_id, "loved_full", due_in=timedelta(days=7))
    return user_id, header


async def test_post_acepta_adelanta_la_incremental_y_deja_la_completa(stack: Stack) -> None:
    user_id, header = await _linked_with_signals(stack)
    full_before = await stack.one(
        "SELECT next_due_at FROM lastfm_signal_sync WHERE user_id = :u AND signal = 'loved_full'", u=user_id
    )

    response = await stack.client.post(LOVED_PATH, headers=header)

    assert response.status_code == 202, response.text
    block = response.json()["loved_sync"]
    assert block["state"] == "syncing"
    wait = _parse(block["sync_now_available_at"]) - datetime.now(timezone.utc)
    assert timedelta(minutes=4, seconds=30) < wait < timedelta(minutes=5, seconds=30)
    incremental = await stack.one(
        "SELECT now() - next_due_at AS age FROM lastfm_signal_sync "
        "WHERE user_id = :u AND signal = 'loved_incremental'",
        u=user_id,
    )
    assert timedelta(0) <= incremental["age"] < timedelta(seconds=60)
    full_after = await stack.one(
        "SELECT next_due_at FROM lastfm_signal_sync WHERE user_id = :u AND signal = 'loved_full'", u=user_id
    )
    assert full_after["next_due_at"] == full_before["next_due_at"]


async def test_segundo_post_inmediato_es_429_con_retry_after(stack: Stack) -> None:
    _, header = await _linked_with_signals(stack)
    assert (await stack.client.post(LOVED_PATH, headers=header)).status_code == 202

    response = await stack.client.post(LOVED_PATH, headers=header)

    assert response.status_code == 429, response.text
    assert 1 <= int(response.headers["Retry-After"]) <= 300


async def test_post_sin_vinculo_es_409_lastfm_not_linked(stack: Stack) -> None:
    _, header = await stack.login()

    response = await stack.client.post(LOVED_PATH, headers=header)

    assert response.status_code == 409
    assert response.json()["code"] == "lastfm_not_linked"


async def test_post_con_vinculo_en_auth_error_es_409_lastfm_auth_error(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.seed_link(user_id, status="auth_error")

    response = await stack.client.post(LOVED_PATH, headers=header)

    assert response.status_code == 409
    assert response.json()["code"] == "lastfm_auth_error"


async def test_post_con_la_tarjeta_pausada_y_vinculo_linked_se_acepta(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.seed_link(user_id)
    await _seed_sync_row(stack, user_id)
    await _seed_signal(stack, user_id, "loved_incremental", outcome="unreadable")
    assert (await _get_block(stack, header))["state"] == "paused"

    response = await stack.client.post(LOVED_PATH, headers=header)

    assert response.status_code == 202, response.text
