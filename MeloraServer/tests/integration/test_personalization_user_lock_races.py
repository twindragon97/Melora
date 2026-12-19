"""Carreras del cerrojo por usuario de personalización y de la época de purga, contra PostgreSQL real.

Dos familias:

- **El borrado de la cuenta frente al escritor del worker.** El worker toma las claves consultivas 17 y 16 y luego
  bloquea filas de personalización; el borrado, si no tomara la 16 antes de `app_user FOR UPDATE`, haría el recorrido
  inverso y abriría un ciclo (40P01). La coreografía lo fija sin `sleep`: una sesión con el orden del worker retiene una
  fila, el borrado real arranca y se espera a que esté bloqueado en la base antes de que el worker siga.
- **La época frente al turno que ya estaba en vuelo.** Una purga sube `purge_epoch`; todo lo que un turno reclamado antes
  de ella escriba después se descarta.

En el caso verde nada termina con 40P01 ni 55P03: cualquier sqlstate recogido, de cualquiera de las dos partes, es un fallo.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from melora.data.advisory_lock import acquire_personalization_instance_gate, acquire_personalization_user_lock
from melora.identity.user_deletion import delete_user
from melora.lastfm.instance_purge import purge_instance_lastfm_data
from melora.personalization.batch_plan import DISCOVERY
from melora.personalization.generation_state_store import ClaimedTurn, PostgresGenerationStateStore, TurnGuard
from melora.personalization.mix_publisher_store import PostgresMixPublisherStore
from melora.personalization.radio_request import RadioEntryKind, RadioStatus, request_radio
from melora.personalization.recommendation_store import PostgresRecommendationStore
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from tests.integration.test_lastfm_purge_data import instance_directory  # noqa: F401  (fixture autouse)
from tests.integration.test_mix_publisher_store import tracks
from tests.integration.test_signal_purge import GRACE, P, p  # noqa: F401  (`p` es una fixture)
from tests.integration.test_signal_turns import NOW

STEP_TIMEOUT = 30
WAIT_BLOCKED_SECONDS = 10.0
KEYRING = Keyring(active_version=1, keys_by_version={1: os.urandom(32)})
SURFACE = "quick_picks"
USER_LOCK_CLASSID = 16
INSTANCE_GATE_CLASSID = 17


@pytest.fixture(autouse=True)
def with_turn_state(p: P) -> None:
    """Cada usuario nace con su fila de `mix_generation_state`, que es lo que compara la época."""
    p.with_turn_state = True


def sqlstates_in(error: BaseException | None) -> list[str]:
    """Todos los sqlstate de la cadena de una excepción (`delete_user` oculta la causa con `from None`)."""
    found: list[str] = []
    pending = [error]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if not isinstance(current, BaseException) or id(current) in seen:
            continue
        seen.add(id(current))
        state = getattr(getattr(current, "orig", None), "sqlstate", None) or getattr(current, "sqlstate", None)
        if state:
            found.append(state)
        pending += [current.__cause__, current.__context__]
    return found


async def wait_until_blocked(p: P, classid: int, expected: int = 1) -> None:
    """Espera a que haya `expected` sesiones de esta base esperando el cerrojo consultivo `classid`.

    Sólo cuenta la base actual y esa clave: `pg_locks` es del clúster entero y otras bases de pruebas, o otra espera
    del mismo test, darían por bloqueada a una sesión que todavía no ha llegado.
    """
    deadline = asyncio.get_running_loop().time() + WAIT_BLOCKED_SECONDS
    while True:
        # `pg_locks` es visible para cualquier rol; `pg_stat_activity` oculta las sesiones de otros roles.
        waiting = await p.q(
            "SELECT count(*) AS n FROM pg_locks WHERE NOT granted AND locktype = 'advisory' AND classid = :classid "
            "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())",
            classid=classid,
        )
        if waiting[0]["n"] >= expected:
            return
        assert asyncio.get_running_loop().time() < deadline, f"no llegaron a bloquearse {expected} sesión(es) en {classid}"
        await asyncio.sleep(0.02)


async def delete_account(p: P, settings: Settings, user_id: uuid.UUID) -> object:
    username = (await p.q("SELECT username FROM app_user WHERE id = :u", u=user_id))[0]["username"]
    return await delete_user(settings, KEYRING, username)


async def user_exists(p: P, user_id: uuid.UUID) -> bool:
    return bool(await p.q("SELECT 1 FROM app_user WHERE id = :u", u=user_id))


async def worker_then_delete(
    p: P,
    settings: Settings,
    user_id: uuid.UUID,
    *,
    hold: tuple[str, dict],
    then_write: list[tuple[str, dict]],
) -> list[str]:
    """El worker retiene `hold` con 17 y 16 tomadas; el borrado real arranca y espera; el worker escribe `then_write`.

    Devuelve los sqlstate que aparecieron, del worker o del borrado: en el orden bueno, ninguno.
    """
    states: list[str] = []
    deleting: asyncio.Task | None = None
    async with p.worker.connect() as worker:
        try:
            await acquire_personalization_instance_gate(worker, exclusive=False)
            await acquire_personalization_user_lock(worker, user_id)
            await worker.execute(text(hold[0]), hold[1])
            deleting = asyncio.create_task(delete_account(p, settings, user_id))
            await wait_until_blocked(p, USER_LOCK_CLASSID)
            assert not deleting.done()
            for statement, params in then_write:
                await worker.execute(text(statement), params)
            await worker.commit()
        except DBAPIError as error:
            states += sqlstates_in(error)
            await worker.rollback()
    assert deleting is not None
    outcome = (await asyncio.wait_for(asyncio.gather(deleting, return_exceptions=True), STEP_TIMEOUT))[0]
    if isinstance(outcome, BaseException):
        states += sqlstates_in(outcome)
    return states


# 1. Borrado frente a `publish_regeneration` ----------------------------------------------------------


async def test_borrado_con_el_worker_reteniendo_el_mix_no_se_cruza_con_su_lectura_de_readiness(
    p: P, test_db_env: Settings
) -> None:
    guard = await p.user()
    first = await PostgresMixPublisherStore(p.worker).publish_initial(
        guard, (DISCOVERY, 0), await tracks(p, 12), jitter_fraction=0.0
    )
    assert first.published and first.mix_id is not None

    states = await worker_then_delete(
        p,
        test_db_env,
        guard.user_id,
        hold=("SELECT 1 FROM mix WHERE id = :m FOR UPDATE", {"m": first.mix_id}),
        # Insertar en readiness toma la FK sobre `app_user`: es lo que choca con un borrado que ya la bloqueó.
        then_write=[
            (
                "INSERT INTO personalization_readiness (user_id, engine_state, published_state, reason_code, "
                "dimensions, next_eval_at) VALUES (:u, 'warming', 'warming', 'warming', CAST('{}' AS jsonb), now())",
                {"u": guard.user_id},
            )
        ],
    )

    assert states == []
    assert not await user_exists(p, guard.user_id)
    assert await p.count("mix", guard) == 0
    assert await p.count("personalization_readiness", guard) == 0


@pytest.mark.parametrize("repetition", range(8))
async def test_borrado_a_la_vez_que_publish_regeneration_real_no_deja_ciclo_ni_mix(
    p: P, test_db_env: Settings, repetition: int
) -> None:
    guard = await p.user()
    store = PostgresMixPublisherStore(p.worker)
    pool = await tracks(p, 12)
    first = await store.publish_initial(guard, (DISCOVERY, 0), pool, jitter_fraction=0.0)
    assert first.published

    results = await asyncio.wait_for(
        asyncio.gather(
            store.publish_regeneration(TurnGuard(guard.user_id, 0), (DISCOVERY, 0), pool, jitter_fraction=0.0),
            delete_account(p, test_db_env, guard.user_id),
            return_exceptions=True,
        ),
        STEP_TIMEOUT,
    )

    assert [state for result in results for state in sqlstates_in(result) if isinstance(result, BaseException)] == []
    assert not any(isinstance(result, BaseException) for result in results), results
    assert not await user_exists(p, guard.user_id)
    assert await p.count("mix", guard) == 0


# 2. Borrado frente a `save_quick_picks` --------------------------------------------------------------


async def test_borrado_con_el_worker_reemplazando_quick_picks_no_se_cruza(p: P, test_db_env: Settings) -> None:
    guard = await p.user()
    pool = await tracks(p, 12)
    assert await PostgresRecommendationStore(p.worker).save_quick_picks(TurnGuard(guard.user_id, 0), pool[:10])

    states = await worker_then_delete(
        p,
        test_db_env,
        guard.user_id,
        # Lo primero que hace `save_quick_picks`: borrar el conjunto previo. Después inserta uno nuevo, que toma la FK.
        hold=("DELETE FROM recommendation_set WHERE user_id = :u AND surface = :s", {"u": guard.user_id, "s": SURFACE}),
        then_write=[
            (
                "INSERT INTO recommendation_set (user_id, surface, generated_at) VALUES (:u, :s, now())",
                {"u": guard.user_id, "s": SURFACE},
            ),
            (
                "INSERT INTO recommendation_item (user_id, surface, position, track_id) VALUES (:u, :s, 0, :t)",
                {"u": guard.user_id, "s": SURFACE, "t": pool[0]},
            ),
        ],
    )

    assert states == []
    assert not await user_exists(p, guard.user_id)
    assert await p.count("recommendation_set", guard) == 0
    assert await p.count("recommendation_item", guard) == 0


@pytest.mark.parametrize("repetition", range(8))
async def test_borrado_a_la_vez_que_save_quick_picks_real_no_deja_ciclo_ni_conjunto(
    p: P, test_db_env: Settings, repetition: int
) -> None:
    guard = await p.user()
    store = PostgresRecommendationStore(p.worker)
    pool = await tracks(p, 12)
    assert await store.save_quick_picks(TurnGuard(guard.user_id, 0), pool[:10])

    results = await asyncio.wait_for(
        asyncio.gather(
            store.save_quick_picks(TurnGuard(guard.user_id, 0), pool[2:12]),
            delete_account(p, test_db_env, guard.user_id),
            return_exceptions=True,
        ),
        STEP_TIMEOUT,
    )

    assert [state for result in results for state in sqlstates_in(result) if isinstance(result, BaseException)] == []
    assert not any(isinstance(result, BaseException) for result in results), results
    assert not await user_exists(p, guard.user_id)
    assert await p.count("recommendation_set", guard) == 0
    assert await p.count("recommendation_item", guard) == 0


# 3. a 5. La época frente al turno ya reclamado -------------------------------------------------------


async def claim_turn_of(p: P, guard) -> ClaimedTurn:  # noqa: ANN001
    """Pide la generación inicial del usuario y reclama su turno (puede salir antes el de otro usuario sobrante)."""
    await p.x(
        "UPDATE mix_generation_state SET demand = 'initial', not_before = now() - interval '1 minute' "
        "WHERE user_id = :u",
        u=guard.user_id,
    )
    states = PostgresGenerationStateStore(p.worker)
    for _ in range(20):
        turn = await states.claim_next()
        assert turn is not None, "nadie reclamable"
        if turn.user_id == guard.user_id:
            return turn
    raise AssertionError("el turno del usuario no salió reclamado")


async def publish_previous_account_data(p: P, guard, pool: list[uuid.UUID]) -> None:  # noqa: ANN001
    """Un mix y unas recomendaciones de la cuenta de antes de la purga."""
    old = TurnGuard(guard.user_id, 0)
    assert (await PostgresMixPublisherStore(p.worker).publish_initial(old, (DISCOVERY, 0), pool, jitter_fraction=0.0)).published
    assert await PostgresRecommendationStore(p.worker).save_quick_picks(old, pool[:10])


async def write_as_stale_turn(p: P, stale: TurnGuard, pool: list[uuid.UUID]) -> None:
    """Todo lo que cierra un turno: publicaciones, recomendaciones y `record_turn`; ninguna debe quedar escrita."""
    mixes = PostgresMixPublisherStore(p.worker)
    initial = await mixes.publish_initial(stale, (DISCOVERY, 0), pool, jitter_fraction=0.0)
    assert initial.published is False and initial.link_lost is True, "publish_initial con la época vieja"
    regeneration = await mixes.publish_regeneration(stale, (DISCOVERY, 0), pool, jitter_fraction=0.0)
    # El mix ya no existe tras la purga: sólo la guarda de época devuelve `link_lost`, un mix ausente daría `False` a secas.
    assert regeneration.published is False and regeneration.link_lost is True, "publish_regeneration con la época vieja"
    assert await PostgresRecommendationStore(p.worker).save_quick_picks(stale, pool[:10]) is False
    await PostgresGenerationStateStore(p.worker).record_turn(
        stale,
        "published",
        counts_toward_cycle=True,
        next_not_before=datetime.now(UTC) + timedelta(hours=1),
        demand_after="regeneration",
        needs_tag_fill=True,
    )


async def assert_nothing_came_back(p: P, guard, demand: str) -> None:  # noqa: ANN001
    assert await p.count("mix", guard) == 0, "un mix reapareció"
    assert await p.count("recommendation_set", guard) == 0, "un conjunto de recomendaciones reapareció"
    assert await p.count("recommendation_item", guard) == 0, "unas pistas recomendadas reaparecieron"
    row = (
        await p.q(
            "SELECT purge_epoch, demand, cycle_turns, needs_tag_fill FROM mix_generation_state WHERE user_id = :u",
            u=guard.user_id,
        )
    )[0]
    assert (row["purge_epoch"], row["demand"]) == (1, demand), "el turno viejo tocó el estado de generación"
    assert (row["cycle_turns"], row["needs_tag_fill"]) == (0, False), "el turno viejo tocó el ciclo"


async def test_revincular_a_mitad_de_turno_no_resucita_mixes_ni_recomendaciones_y_la_demanda_queda_en_none(p: P) -> None:
    guard = await p.user(status="auth_error", key=f"orig{p.tag}")
    pool = await tracks(p, 12)
    await publish_previous_account_data(p, guard, pool)
    turn = await claim_turn_of(p, guard)
    assert turn.purge_epoch == 0

    assert await p.relink(p.links, guard, f"Otra{p.tag}") is True

    await write_as_stale_turn(p, turn.guard, pool)
    await assert_nothing_came_back(p, guard, "none")


async def test_el_turno_viejo_no_pisa_la_demanda_que_pidio_el_cruce_a_ready_despues_de_la_purga(p: P) -> None:
    guard = await p.user(status="auth_error", key=f"orig{p.tag}")
    pool = await tracks(p, 12)
    await publish_previous_account_data(p, guard, pool)
    turn = await claim_turn_of(p, guard)

    assert await p.relink(p.links, guard, f"Otra{p.tag}") is True
    # La cuenta nueva cruza a `ready`: la fila ya existe (con la época nueva) y sólo cambia la demanda.
    await PostgresGenerationStateStore(p.worker).request_initial(guard.user_id)
    assert (await p.generation_state(guard)) == (1, "initial")

    await write_as_stale_turn(p, turn.guard, pool)
    await assert_nothing_came_back(p, guard, "initial")


async def test_la_gracia_de_auth_error_a_mitad_de_turno_no_resucita_nada(p: P) -> None:
    guard = await p.user(status="auth_error", key=f"orig{p.tag}")
    pool = await tracks(p, 12)
    await publish_previous_account_data(p, guard, pool)
    # La purga de gracia sólo actúa si queda algo leído de Last.fm.
    await p.x(
        "INSERT INTO lastfm_signal_sync (user_id, signal, next_due_at) VALUES (:u, 'recent', :n)",
        u=guard.user_id,
        n=NOW,
    )
    turn = await claim_turn_of(p, guard)
    await p.x("UPDATE lastfm_link SET status_changed_at = :t WHERE user_id = :u", u=guard.user_id, t=NOW - GRACE)

    assert await p.purger.purge_expired(NOW) >= 1
    assert await p.generation_state(guard) == (1, "none")

    await write_as_stale_turn(p, turn.guard, pool)
    await assert_nothing_came_back(p, guard, "none")


# 6. Purga de instancia frente a una publicación ------------------------------------------------------


async def test_la_purga_de_instancia_espera_a_la_publicacion_en_vuelo_y_la_borra(p: P) -> None:
    await purge_instance_lastfm_data(p.owner)
    guard = await p.user()
    states = PostgresGenerationStateStore(p.worker)
    stale = (await claim_turn_of(p, guard)).guard

    async with p.worker.connect() as worker:
        # Una publicación del worker: 17 compartida, 16 y la escritura de recomendaciones.
        await acquire_personalization_instance_gate(worker, exclusive=False)
        await acquire_personalization_user_lock(worker, guard.user_id)
        purging = asyncio.create_task(purge_instance_lastfm_data(p.owner))
        finished, _ = await asyncio.wait({purging}, timeout=1.0)
        assert not finished, "la purga no esperó a la publicación en vuelo"
        await wait_until_blocked(p, INSTANCE_GATE_CLASSID)
        await worker.execute(
            text("INSERT INTO recommendation_set (user_id, surface, generated_at) VALUES (:u, :s, now())"),
            {"u": guard.user_id, "s": SURFACE},
        )
        await worker.commit()
    await asyncio.wait_for(purging, STEP_TIMEOUT)

    assert await p.count("recommendation_set", guard) == 0, "la purga dejó lo que la publicación escribió"
    assert await p.generation_state(guard) == (1, "none")
    assert await states.read_state(guard.user_id) is not None
    # El turno que seguía en vuelo ya no escribe: la época cambió.
    assert await PostgresRecommendationStore(p.worker).save_quick_picks(stale, await tracks(p, 12)) is False


# 7. Radio frente al borrado --------------------------------------------------------------------------


async def test_la_radio_y_el_borrado_esperan_los_dos_al_cerrojo_del_usuario_y_salen_sin_ciclo(
    p: P, test_db_env: Settings
) -> None:
    guard = await p.user()
    artist = await p.artist(p.name("Radio"))

    async def ask_radio() -> RadioStatus:
        async with p.api.begin() as connection:
            outcome = await request_radio(
                connection, guard.user_id, RadioEntryKind.ARTIST, artist, datetime.now(UTC), session_id=None
            )
        return outcome.status

    async with p.worker.connect() as holder:
        await acquire_personalization_instance_gate(holder, exclusive=False)
        await acquire_personalization_user_lock(holder, guard.user_id)
        requests = asyncio.gather(ask_radio(), delete_account(p, test_db_env, guard.user_id), return_exceptions=True)
        # Las dos partes tienen que quedar esperando la 16: si la radio no la tomara, no llegaría a bloquearse aquí.
        await wait_until_blocked(p, USER_LOCK_CLASSID, expected=2)
        assert not requests.done()
        await holder.commit()
    results = await asyncio.wait_for(requests, STEP_TIMEOUT)

    assert [state for result in results for state in sqlstates_in(result) if isinstance(result, BaseException)] == []
    assert not any(isinstance(result, BaseException) for result in results), results
    assert not await user_exists(p, guard.user_id)
    assert await p.count("mix", guard) == 0
    assert results[0] in (RadioStatus.CREATED, RadioStatus.LINK_MISSING)


@pytest.mark.parametrize("repetition", range(8))
async def test_radio_a_la_vez_que_el_borrado_no_deja_ciclo_ni_radio_de_una_cuenta_que_ya_no_existe(
    p: P, test_db_env: Settings, repetition: int
) -> None:
    guard = await p.user()
    artist = await p.artist(p.name("Radio"))

    async def ask_radio() -> RadioStatus:
        async with p.api.begin() as connection:
            outcome = await request_radio(
                connection, guard.user_id, RadioEntryKind.ARTIST, artist, datetime.now(UTC), session_id=None
            )
        return outcome.status

    results = await asyncio.wait_for(
        asyncio.gather(ask_radio(), delete_account(p, test_db_env, guard.user_id), return_exceptions=True),
        STEP_TIMEOUT,
    )

    assert [state for result in results for state in sqlstates_in(result) if isinstance(result, BaseException)] == []
    assert not any(isinstance(result, BaseException) for result in results), results
    assert not await user_exists(p, guard.user_id)
    assert await p.count("mix", guard) == 0
    assert results[0] in (RadioStatus.CREATED, RadioStatus.LINK_MISSING)
