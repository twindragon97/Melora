"""M22 S12a (spec `m22-scrobbling.md` §2.1, §2.3; filas C-1 y C-3): recuentos y reintento por HTTP real.

Rol de la aplicación, SQL real contra `melora_ci`. Las filas se siembran con el propietario y
desaparecen con el usuario (FK `ON DELETE CASCADE`), que limpia el `stack`.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from tests.integration.test_lastfm_t2 import BASE, Stack, _migrated, stack  # noqa: F401

RETRY = BASE + "/scrobbles/retry"
_DAYS_IN_WINDOW = "1 hour"
_DAYS_OUT_OF_WINDOW = "40 days"


async def _seed(
    stack: Stack,
    user_id: uuid.UUID,
    state: str,
    *,
    age: str = _DAYS_IN_WINDOW,
    drop_reason: str | None = None,
    resolved_ago: str = "1 hour",
    next_attempt_in: str | None = None,
) -> uuid.UUID:
    """Una fila con la forma que exigen los CHECK de la tabla."""
    live = state in ("pending", "sending", "unconfirmed")
    names = "'Artista', 'Pista', 'Disco', 200" if live else "NULL, NULL, NULL, NULL"
    claimed = "now()" if state == "sending" else "NULL"
    resolved = "NULL" if live else f"now() - interval '{resolved_ago}'"
    code = "2" if state == "ignored" else "NULL"
    next_attempt = "now()" if next_attempt_in is None else f"now() + interval '{next_attempt_in}'"
    row_id = uuid.uuid4()
    async with stack.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO scrobble_outbox (id, user_id, listen_id, artist, track, album, duration_s, "
                "timestamp_utc, state, claimed_at, resolved_at, ignored_code, drop_reason, next_attempt_at, "
                "attempts) "
                f"VALUES (:id, :u, :l, {names}, now() - interval '{age}', :state, {claimed}, {resolved}, "
                f"{code}, :reason, {next_attempt}, 3)"
            ),
            {"id": row_id, "u": user_id, "l": uuid.uuid4(), "state": state, "reason": drop_reason},
        )
    return row_id


async def _row(stack: Stack, row_id: uuid.UUID):
    return await stack.one("SELECT * FROM scrobble_outbox WHERE id = :i", i=row_id)


async def _get(stack: Stack, header):
    return await stack.client.get(BASE, headers=header)


async def _linked_with_everything(stack: Stack) -> tuple[uuid.UUID, dict[str, str]]:
    """2 unconfirmed, 1 pending, 1 sending, 1 ignored, 1 accepted y las lápidas de cada motivo."""
    user_id, header = await stack.login()
    await stack.seed_link(user_id, f"Cuenta{uuid.uuid4().hex[:8]}", "linked")
    for state in ("unconfirmed", "unconfirmed", "pending", "sending", "ignored", "accepted"):
        await _seed(stack, user_id, state)
    await _seed(stack, user_id, "dropped", drop_reason="expired")  # cuenta
    await _seed(stack, user_id, "dropped", drop_reason="account_changed")  # no cuenta (DM-9)
    await _seed(stack, user_id, "dropped", drop_reason="expired", resolved_ago="40 days")  # fuera de retención
    return user_id, header


# --- C-1: recuentos en el estado ------------------------------------------------------------


async def test_linked_cuenta_unconfirmed_discarded_y_undelivered_sin_ignored(stack: Stack) -> None:
    _, header = await _linked_with_everything(stack)

    body = (await _get(stack, header)).json()

    assert body["state"] == "linked"
    assert body["scrobbling"] == {"unconfirmed": 2, "discarded": 1, "undelivered": 4}


async def test_auth_error_tambien_lleva_recuentos(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.seed_link(user_id, f"Cuenta{uuid.uuid4().hex[:8]}", "auth_error")
    await _seed(stack, user_id, "unconfirmed")

    body = (await _get(stack, header)).json()

    assert body["state"] == "auth_error"
    assert body["scrobbling"] == {"unconfirmed": 1, "discarded": 0, "undelivered": 1}


async def test_un_unconfirmed_fuera_de_ventana_se_cuenta_hasta_que_la_purga_pase(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.seed_link(user_id, f"Cuenta{uuid.uuid4().hex[:8]}", "linked")
    await _seed(stack, user_id, "unconfirmed", age=_DAYS_OUT_OF_WINDOW)

    body = (await _get(stack, header)).json()

    assert body["scrobbling"] == {"unconfirmed": 1, "discarded": 0, "undelivered": 1}


async def test_not_linked_pending_y_not_configured_llevan_scrobbling_null_pero_presente(stack: Stack) -> None:
    user_id, header = await stack.login()
    not_linked = (await _get(stack, header)).json()
    assert "scrobbling" in not_linked and not_linked["scrobbling"] is None
    # Aunque queden filas sembradas, sin vínculo no hay recuentos.
    await _seed(stack, user_id, "unconfirmed")
    assert (await _get(stack, header)).json()["scrobbling"] is None

    started = await stack.start(header)
    assert started.status_code == 201
    assert started.json()["state"] == "pending" and started.json()["scrobbling"] is None


async def test_los_recuentos_son_del_usuario_que_mira(stack: Stack) -> None:
    _, header = await _linked_with_everything(stack)
    other_id, other_header = await stack.login()
    await stack.seed_link(other_id, f"Cuenta{uuid.uuid4().hex[:8]}", "linked")
    await _seed(stack, other_id, "pending")

    assert (await _get(stack, other_header)).json()["scrobbling"] == {
        "unconfirmed": 0,
        "discarded": 0,
        "undelivered": 1,
    }
    assert (await _get(stack, header)).json()["scrobbling"]["undelivered"] == 4


async def test_confirm_devuelve_scrobbling_con_la_misma_forma(stack: Stack) -> None:
    user_id, header = await stack.login()
    assert (await stack.start(header)).status_code == 201

    response = await stack.confirm(header)

    assert response.status_code == 200
    assert response.json()["state"] == "linked"
    assert response.json()["scrobbling"] == {"unconfirmed": 0, "discarded": 0, "undelivered": 0}


# --- C-3: reintento -------------------------------------------------------------------------


async def test_reintentar_devuelve_a_pending_lo_que_esta_en_ventana(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.seed_link(user_id, f"Cuenta{uuid.uuid4().hex[:8]}", "linked")
    row_id = await _seed(stack, user_id, "unconfirmed")

    response = await stack.client.post(RETRY, headers=header)

    assert response.status_code == 200
    assert response.json()["scrobbling"] == {"unconfirmed": 0, "discarded": 0, "undelivered": 1}
    row = await _row(stack, row_id)
    assert row["state"] == "pending" and row["attempts"] == 0 and row["claimed_at"] is None
    assert row["artist"] == "Artista" and row["drop_reason"] is None


async def test_reintentar_fuera_de_ventana_la_descarta_sin_nombres(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.seed_link(user_id, f"Cuenta{uuid.uuid4().hex[:8]}", "linked")
    in_window = await _seed(stack, user_id, "unconfirmed")
    expired = await _seed(stack, user_id, "unconfirmed", age=_DAYS_OUT_OF_WINDOW)

    response = await stack.client.post(RETRY, headers=header)

    assert response.status_code == 200
    assert response.json()["scrobbling"] == {"unconfirmed": 0, "discarded": 1, "undelivered": 1}
    assert (await _row(stack, in_window))["state"] == "pending"
    row = await _row(stack, expired)
    assert row["state"] == "dropped" and row["drop_reason"] == "unconfirmed_expired"
    assert row["resolved_at"] is not None
    assert row["artist"] is None and row["track"] is None and row["album"] is None


async def test_reintentar_hereda_la_pausa_vigente(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.seed_link(user_id, f"Cuenta{uuid.uuid4().hex[:8]}", "linked")
    await _seed(stack, user_id, "pending", next_attempt_in="2 hours")
    retried = await _seed(stack, user_id, "unconfirmed")

    assert (await stack.client.post(RETRY, headers=header)).status_code == 200

    inherited = await stack.count(
        "SELECT count(*) FROM scrobble_outbox WHERE id = :i AND next_attempt_at > now() + interval '90 minutes'",
        i=retried,
    )
    assert inherited == 1


async def test_reintentar_sin_pausa_queda_disponible_ya(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.seed_link(user_id, f"Cuenta{uuid.uuid4().hex[:8]}", "linked")
    retried = await _seed(stack, user_id, "unconfirmed", next_attempt_in="-3 hours")

    assert (await stack.client.post(RETRY, headers=header)).status_code == 200

    due = await stack.count(
        "SELECT count(*) FROM scrobble_outbox WHERE id = :i AND next_attempt_at <= now()", i=retried
    )
    assert due == 1


async def test_reintentar_con_cero_filas_es_200_y_solo_toca_lo_del_usuario(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.seed_link(user_id, f"Cuenta{uuid.uuid4().hex[:8]}", "linked")
    other_id, _ = await stack.login()
    await stack.seed_link(other_id, f"Cuenta{uuid.uuid4().hex[:8]}", "linked")
    others = await _seed(stack, other_id, "unconfirmed")

    response = await stack.client.post(RETRY, headers=header)

    assert response.status_code == 200
    assert response.json()["scrobbling"] == {"unconfirmed": 0, "discarded": 0, "undelivered": 0}
    assert (await _row(stack, others))["state"] == "unconfirmed"


async def test_reintentar_con_auth_error_es_409_y_no_toca_nada(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.seed_link(user_id, f"Cuenta{uuid.uuid4().hex[:8]}", "auth_error")
    row_id = await _seed(stack, user_id, "unconfirmed")

    response = await stack.client.post(RETRY, headers=header)

    assert response.status_code == 409
    assert response.json()["code"] == "lastfm_auth_error"
    assert (await _row(stack, row_id))["state"] == "unconfirmed"


async def test_reintentar_sin_vinculo_es_409(stack: Stack) -> None:
    _, header = await stack.login()

    response = await stack.client.post(RETRY, headers=header)

    assert response.status_code == 409
    assert response.json()["code"] == "lastfm_not_linked"


async def test_reintentar_pasa_del_limite_de_6_por_minuto_a_429_con_retry_after(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.seed_link(user_id, f"Cuenta{uuid.uuid4().hex[:8]}", "linked")
    for _ in range(6):
        assert (await stack.client.post(RETRY, headers=header)).status_code == 200

    response = await stack.client.post(RETRY, headers=header)

    assert response.status_code == 429
    assert response.json()["code"] == "rate_limited"
    assert int(response.headers["Retry-After"]) >= 1
