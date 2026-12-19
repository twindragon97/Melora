"""Revincular decide qué pasa con lo pendiente según sea la misma cuenta o otra.

Los dos caminos que vinculan (`api` con el rol `melora_app`, `worker` con `melora_worker`) pasan por
`LastFmLinkStore.attend_pending` + `PendingTurn.complete`; aquí se ejercitan los dos con sus permisos reales.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text

from melora.data.advisory_lock import personalization_user_lock_objid
from melora.data.engine import create_app_engine, create_worker_engine
from melora.lastfm.link_service import LastFmLinkService
from melora.lastfm.link_store import AttendStatus, LastFmLinkStore
from melora.lastfm.scrobble_outbox_store import ScrobbleOutboxStore
from melora.lastfm.scrobble_outcome import BatchPlan, OutboxState, RowPlan
from melora.platform.config import LastFmCredentials
from melora.platform.errors import DatabaseUnavailableError
from tests.integration.seed_playback import insertar_pista
from tests.integration.test_lastfm_t2 import Stack, _migrated, stack  # noqa: F401

CIPHER = b"\x01sk-nueva"


@pytest.fixture
async def track_id(stack: Stack):
    async with stack.engine.begin() as connection:
        track = await insertar_pista(connection)
    yield track
    async with stack.engine.begin() as connection:
        artist = (
            await connection.execute(text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": track})
        ).scalar_one()
        await connection.execute(text("DELETE FROM track WHERE id = :t"), {"t": track})
        await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist})


@pytest.fixture(params=["api", "worker"])
async def store(request, stack: Stack):
    engine = create_app_engine(stack.settings) if request.param == "api" else create_worker_engine(stack.settings)
    yield LastFmLinkStore(engine)
    await engine.dispose()


async def _seed_outbox(stack: Stack, user_id: uuid.UUID) -> dict[str, uuid.UUID]:
    """Una fila por estado, con la forma que exigen los CHECK de la tabla."""
    shapes = {
        "pending": "NULL, NULL, NULL",
        "sending": "now(), NULL, NULL",
        "unconfirmed": "NULL, NULL, NULL",
        "accepted": "NULL, now(), NULL",
        "ignored": "NULL, now(), 2",
    }
    ids: dict[str, uuid.UUID] = {}
    async with stack.engine.begin() as connection:
        for state, (claimed, resolved, code) in ((s, v.split(", ")) for s, v in shapes.items()):
            names = "NULL, NULL, NULL, NULL" if state in ("accepted", "ignored") else "'Artista', 'Pista', 'Disco', 200"
            ids[state] = uuid.uuid4()
            await connection.execute(
                text(
                    "INSERT INTO scrobble_outbox (id, user_id, listen_id, artist, track, album, duration_s, "
                    "timestamp_utc, state, claimed_at, resolved_at, ignored_code) "
                    f"VALUES (:id, :u, :l, {names}, now() - interval '1 hour', :state, {claimed}, {resolved}, {code})"
                ),
                {"id": ids[state], "u": user_id, "l": uuid.uuid4(), "state": state},
            )
    return ids


async def _seed_love(stack: Stack, user_id: uuid.UUID, track_id: uuid.UUID) -> None:
    async with stack.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO lastfm_love_queue (user_id, track_id, action, artist, track) "
                "VALUES (:u, :t, 'love', 'Artista', 'Pista')"
            ),
            {"u": user_id, "t": track_id},
        )
        await connection.execute(
            text(
                "INSERT INTO lastfm_love_sent (user_id, track_id, artist, track, sent_at) "
                "VALUES (:u, :t, 'Artista', 'Pista', now())"
            ),
            {"u": user_id, "t": track_id},
        )


async def _relink(stack: Stack, store: LastFmLinkStore, user_id: uuid.UUID, username: str) -> bool:
    await stack.seed_pending(user_id, token=f"tokRelink{uuid.uuid4().hex[:8]}")
    async with store.attend_pending(user_id, None) as turn:
        assert turn.status is AttendStatus.LOCKED
        assert await turn.take_user_locks()
        return await turn.complete(username, CIPHER, 1)


async def _states(stack: Stack, user_id: uuid.UUID) -> dict[uuid.UUID, dict]:
    async with stack.engine.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT id, state, drop_reason, artist, track, album, duration_s, resolved_at, claimed_at "
                "FROM scrobble_outbox WHERE user_id = :u"
            ),
            {"u": user_id},
        )
        return {row["id"]: dict(row) for row in rows.mappings()}


async def test_otra_cuenta_descarta_lo_no_entregado_borra_lo_entregado_y_vacia_los_loves(
    stack: Stack, store: LastFmLinkStore, track_id: uuid.UUID
) -> None:
    user_id, _ = await stack.login()
    await stack.seed_link(user_id, "Orig", "auth_error")
    ids = await _seed_outbox(stack, user_id)
    await _seed_love(stack, user_id, track_id)

    assert await _relink(stack, store, user_id, "OtraCuenta") is True

    rows = await _states(stack, user_id)
    assert set(rows) == {ids["pending"], ids["sending"], ids["unconfirmed"]}  # accepted e ignored, borradas
    for row in rows.values():
        assert row["state"] == "dropped" and row["drop_reason"] == "account_changed"
        assert (row["artist"], row["track"], row["album"], row["duration_s"]) == (None, None, None, None)
        assert row["resolved_at"] is not None and row["claimed_at"] is None
    assert await stack.count("SELECT count(*) FROM lastfm_love_queue WHERE user_id = :u", u=user_id) == 0
    assert await stack.count("SELECT count(*) FROM lastfm_love_sent WHERE user_id = :u", u=user_id) == 0
    link = await stack.one("SELECT lastfm_username, status FROM lastfm_link WHERE user_id = :u", u=user_id)
    assert link is not None and link["lastfm_username"] == "OtraCuenta" and link["status"] == "linked"


async def test_misma_cuenta_con_otra_capitalizacion_no_toca_nada(
    stack: Stack, store: LastFmLinkStore, track_id: uuid.UUID
) -> None:
    user_id, _ = await stack.login()
    await stack.seed_link(user_id, "Orig", "auth_error")
    ids = await _seed_outbox(stack, user_id)
    await _seed_love(stack, user_id, track_id)

    assert await _relink(stack, store, user_id, "oRIG") is True

    rows = await _states(stack, user_id)
    assert {row_id: row["state"] for row_id, row in rows.items()} == {ids[state]: state for state in ids}
    assert rows[ids["pending"]]["artist"] == "Artista"
    assert rows[ids["unconfirmed"]]["track"] == "Pista"
    assert await stack.count("SELECT count(*) FROM lastfm_love_queue WHERE user_id = :u", u=user_id) == 1
    assert await stack.count("SELECT count(*) FROM lastfm_love_sent WHERE user_id = :u", u=user_id) == 1


async def test_sin_vinculo_previo_no_se_toca_nada(stack: Stack, store: LastFmLinkStore) -> None:
    user_id, _ = await stack.login()
    ids = await _seed_outbox(stack, user_id)

    assert await _relink(stack, store, user_id, "Nueva") is True

    rows = await _states(stack, user_id)
    assert {row_id: row["state"] for row_id, row in rows.items()} == {ids[state]: state for state in ids}


async def test_vincular_adelanta_la_evaluacion_de_la_disponibilidad_existente(
    stack: Stack, store: LastFmLinkStore
) -> None:
    user_id, _ = await stack.login()
    async with stack.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO personalization_readiness (user_id, engine_state, published_state, reason_code, "
                "dimensions, next_eval_at) VALUES (:u, 'insufficient', 'insufficient', 'insufficient_signals', "
                "CAST('{}' AS jsonb), now() + interval '6 hours')"
            ),
            {"u": user_id},
        )

    assert await _relink(stack, store, user_id, "Nueva") is True

    row = await stack.one(
        "SELECT next_eval_at <= now() AS due FROM personalization_readiness WHERE user_id = :u", u=user_id
    )
    assert row is not None and row["due"] is True


async def test_vincular_sin_fila_de_disponibilidad_no_falla_ni_la_crea(
    stack: Stack, store: LastFmLinkStore
) -> None:
    user_id, _ = await stack.login()

    assert await _relink(stack, store, user_id, "Nueva") is True

    assert await stack.count("SELECT count(*) FROM personalization_readiness WHERE user_id = :u", u=user_id) == 0


async def test_un_lote_en_vuelo_aplica_cero_filas_tras_cambiar_de_cuenta(stack: Stack) -> None:
    user_id, _ = await stack.login()
    await stack.seed_link(user_id, "Orig", "linked")
    await _seed_pending_only(stack, user_id)

    worker_engine = create_worker_engine(stack.settings)
    try:
        outbox = ScrobbleOutboxStore(worker_engine)
        batch = await outbox.claim_batch(user_id, window=timedelta(days=14))
        assert batch is not None and len(batch.rows) == 1
        async with stack.engine.begin() as connection:
            await connection.execute(
                text("UPDATE lastfm_link SET status = 'auth_error' WHERE user_id = :u"), {"u": user_id}
            )
        assert await _relink(stack, LastFmLinkStore(worker_engine), user_id, "OtraCuenta") is True

        plan = BatchPlan(
            rows=tuple(RowPlan(row.row_id, OutboxState.ACCEPTED, row.attempts + 1) for row in batch.rows)
        )
        assert await outbox.apply_plan(user_id, batch.claim, plan) == 0
    finally:
        await worker_engine.dispose()
    (row,) = (await _states(stack, user_id)).values()
    assert row["state"] == "dropped" and row["drop_reason"] == "account_changed"


async def _seed_pending_only(stack: Stack, user_id: uuid.UUID) -> None:
    async with stack.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO scrobble_outbox (id, user_id, listen_id, artist, track, album, duration_s, "
                "timestamp_utc, state) VALUES (:id, :u, :l, 'Artista', 'Pista', 'Disco', 200, "
                "now() - interval '1 hour', 'pending')"
            ),
            {"id": uuid.uuid4(), "u": user_id, "l": uuid.uuid4()},
        )


async def test_revincular_espera_al_for_share_de_encolar_antes_de_descartar(stack: Stack) -> None:
    user_id, _ = await stack.login()
    await stack.seed_link(user_id, "Orig", "auth_error")
    await _seed_pending_only(stack, user_id)
    engine = create_app_engine(stack.settings)
    holder = await engine.connect()
    transaction = await holder.begin()
    relinker: asyncio.Task | None = None
    try:
        # Lo que hace el encolado: `FOR SHARE` del vínculo hasta el COMMIT.
        await holder.execute(text("SELECT 1 FROM lastfm_link WHERE user_id = :u FOR SHARE"), {"u": user_id})
        await stack.seed_pending(user_id, token="tokRelinkConc")
        relinker = asyncio.create_task(_attend_and_complete(LastFmLinkStore(engine), user_id, "OtraCuenta"))
        done, _ = await asyncio.wait({relinker}, timeout=1.5)
        assert not done, "revincular no esperó al COMMIT del encolado"
        (row,) = (await _states(stack, user_id)).values()
        assert row["state"] == "pending", "se descartó antes de tomar el bloqueo del vínculo"
        await transaction.commit()
        assert await asyncio.wait_for(relinker, timeout=10) is True
    finally:
        if transaction.is_active:
            await transaction.rollback()
        await holder.close()
        if relinker is not None and not relinker.done():
            relinker.cancel()
            await asyncio.gather(relinker, return_exceptions=True)
        await engine.dispose()
    (row,) = (await _states(stack, user_id)).values()
    assert row["state"] == "dropped"


async def test_confirmar_con_la_clave_16_ajena_no_se_interbloquea_con_el_borrado_del_pendiente(
    stack: Stack, store: LastFmLinkStore
) -> None:
    """El borrado de cuenta toma la 16 y luego espera la fila del pendiente que `attend_pending` ya tiene.

    El turno no puede esperar a la 16 con esa fila tomada: sale como no disponible y suelta la fila, y
    sobre todo no canjea el token en Last.fm (se gastaría y el reintento ya no podría).
    """
    user_id, _ = await stack.login()
    await stack.seed_pending(user_id, token="tokDeadlock1")
    service = LastFmLinkService(
        store,
        lambda: stack.keyring,
        lambda: LastFmCredentials("clave-test", "secreto-test"),
        lambda: "https://melora.test",
        lambda credentials, public_url: stack.gateway,
    )
    deleter = await stack.engine.connect()
    deletion = await deleter.begin()
    try:
        await deleter.execute(
            text("SELECT pg_advisory_xact_lock(16, :objid)"),
            {"objid": personalization_user_lock_objid(user_id)},
        )
        confirmer = asyncio.create_task(service.confirm_pending(user_id, None, stack.gateway))
        await asyncio.sleep(0.5)  # el confirmador ya tiene la fila del pendiente y no consigue la 16

        async def delete_pending() -> None:
            await deleter.execute(text("DELETE FROM lastfm_link_pending WHERE user_id = :u"), {"u": user_id})

        outcomes = await asyncio.wait_for(
            asyncio.gather(confirmer, delete_pending(), return_exceptions=True), timeout=30
        )
    finally:
        if deletion.is_active:
            await deletion.rollback()
        await deleter.close()
    confirm_outcome, delete_outcome = outcomes
    assert delete_outcome is None, f"el borrado fracasó: {delete_outcome!r}"
    assert isinstance(confirm_outcome, DatabaseUnavailableError), repr(confirm_outcome)
    assert stack.gateway.session_calls == []
    assert await stack.count("SELECT count(*) FROM lastfm_link WHERE user_id = :u", u=user_id) == 0


async def _attend_and_complete(store: LastFmLinkStore, user_id: uuid.UUID, username: str) -> bool:
    async with store.attend_pending(user_id, None) as turn:
        assert await turn.take_user_locks()
        return await turn.complete(username, CIPHER, 1)
