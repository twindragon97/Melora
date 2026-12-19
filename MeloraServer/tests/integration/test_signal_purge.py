"""Borrado de señales de Last.fm contra PostgreSQL real.

`unlink` va con el rol `api`, la purga por gracia con el del `worker` y el propietario siembra y lee.
Los `NOTIFY` se reciben con un `LISTEN` real. Nada de esto se había ejecutado antes: las unitarias usan
una conexión de doble.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.engine import create_app_engine
from melora.data.migrate import apply_migrations
from melora.identity.user_deletion import delete_private_state
from melora.lastfm.link_store import AttendStatus, LastFmLinkStore
from melora.lastfm.personalization_notify import PERSONALIZATION_MIXES_CHANNEL
from melora.lastfm.readiness_store import PostgresReadinessEvaluator
from melora.lastfm.signal_policy import SignalRow
from melora.lastfm.signal_purge import RELINK_GRACE_PERIOD, PostgresSignalPurger
from melora.lastfm.signal_store import LinkGuard, PostgresSignalStore
from melora.platform.config import Settings
from tests.integration.test_readiness_evaluator import E
from tests.integration.test_signal_turns import NOW, _reset_instance_state

GRACE = RELINK_GRACE_PERIOD
CUTOFF = NOW - GRACE
PERSONAL_TABLES = ("personalization_signal", "lastfm_signal_sync", "personalization_readiness", "personalization_settings")
SIGNAL_ROWS = [
    ("top_artist", "overall", "k-top", "", 5),
    ("recent_artist", "", "k-top", "", 3),
    ("loved", "", "k-top", "titulo", None),
]
#: Tablas con `user_id` que se borran; `mix_item` y `recommendation_item` caen por `CASCADE`.
GENERATED_ROOT_TABLES = ("mix", "mix_generation_state", "recommendation_set")
INVALIDATED_ALL = {"scope": "all"}
PURGE_NOTE = {"state": "insufficient", "reason_code": "insufficient_signals"}
STEP_TIMEOUT = 30


class P(E):
    def __init__(self, owner, worker, api) -> None:
        super().__init__(owner, worker)
        self.api = api
        self.links = LastFmLinkStore(api)
        self.purger = PostgresSignalPurger(worker)

    async def fill(
        self,
        guard: LinkGuard,
        *,
        recent_outcome: str = "ok",
        failing_since=None,
    ) -> None:
        """Las cuatro tablas personales con algo; los ajustes con un valor distinto del por defecto."""
        await self.put_signals(guard, SIGNAL_ROWS)
        await self.x(
            "INSERT INTO lastfm_signal_sync (user_id, signal, next_due_at, last_outcome, failing_since) "
            "VALUES (:u, 'recent', :n, :o, :f), (:u, 'top_artists_overall', :n, 'ok', NULL)",
            u=guard.user_id,
            n=NOW + timedelta(days=1),
            o=recent_outcome,
            f=failing_since,
        )
        await self.x(
            "INSERT INTO personalization_readiness (user_id, engine_state, published_state, reason_code, "
            "dimensions, next_eval_at) VALUES (:u, 'warming', 'warming', 'warming', CAST('{}' AS jsonb), :n)",
            u=guard.user_id,
            n=NOW,
        )
        await self.x(
            "INSERT INTO personalization_settings (user_id, use_listening_history) VALUES (:u, false)",
            u=guard.user_id,
        )

    async def shape(self, guard: LinkGuard) -> tuple[int, int, int, int]:
        return tuple([await self.count(table, guard) for table in PERSONAL_TABLES])  # type: ignore[return-value]

    async def snapshot(self, guard: LinkGuard) -> dict:
        sync = await self.q(
            "SELECT signal, last_outcome, failing_since FROM lastfm_signal_sync WHERE user_id = :u ORDER BY signal",
            u=guard.user_id,
        )
        ready = await self.q(
            "SELECT published_state, reason_code FROM personalization_readiness WHERE user_id = :u", u=guard.user_id
        )
        settings = await self.q(
            "SELECT use_listening_history FROM personalization_settings WHERE user_id = :u", u=guard.user_id
        )
        return {
            "signals": await self.signal_rows(guard),
            "sync": [dict(r) for r in sync],
            "ready": [dict(r) for r in ready],
            "settings": [dict(r) for r in settings],
        }

    async def seed_generated(self, guard: LinkGuard) -> None:
        """Un mix con pista, el estado de generación y un conjunto de recomendaciones con pista."""
        mix_id = uuid.uuid4()
        track_id = await self.track(await self.artist(self.name("GenArtist")), self.name("GenTrack"))
        await self.x(
            "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at) "
            "VALUES (:m, :u, 'discovery', 0, 1, now(), false, now())",
            m=mix_id,
            u=guard.user_id,
        )
        await self.x(
            "INSERT INTO mix_item (mix_id, generation, position, track_id) VALUES (:m, 1, 0, :t)",
            m=mix_id,
            t=track_id,
        )
        await self.x("INSERT INTO mix_generation_state (user_id, demand) VALUES (:u, 'none')", u=guard.user_id)
        await self.x(
            "INSERT INTO recommendation_set (user_id, surface, generated_at) VALUES (:u, 'quick_picks', now())",
            u=guard.user_id,
        )
        await self.x(
            "INSERT INTO recommendation_item (user_id, surface, position, track_id) VALUES (:u, 'quick_picks', 0, :t)",
            u=guard.user_id,
            t=track_id,
        )

    async def generation_state(self, guard: LinkGuard) -> tuple[int, str] | None:
        """`(purge_epoch, demand)` del estado de generación, o `None` si no hay fila."""
        rows = await self.q(
            "SELECT purge_epoch, demand FROM mix_generation_state WHERE user_id = :u", u=guard.user_id
        )
        return (rows[0]["purge_epoch"], rows[0]["demand"]) if rows else None

    async def generated_shape(self, guard: LinkGuard) -> tuple[int, int, int, int, int]:
        """mix, mix_item, estado de generación sin purgar (época 0), recommendation_set, recommendation_item.

        Las purgas no borran la fila del estado de generación: suben su época. Se cuenta la que sigue en 0.
        """
        mix_items = await self.q(
            "SELECT count(*) AS n FROM mix_item i JOIN mix m ON m.id = i.mix_id WHERE m.user_id = :u", u=guard.user_id
        )
        return (
            await self.count("mix", guard),
            mix_items[0]["n"],
            len(
                await self.q(
                    "SELECT 1 FROM mix_generation_state WHERE user_id = :u AND purge_epoch = 0", u=guard.user_id
                )
            ),
            await self.count("recommendation_set", guard),
            await self.count("recommendation_item", guard),
        )

    async def seed_shared(self, key: str) -> None:
        await self.x(
            "INSERT INTO graph_track_duration (artist_key, title_key, normalizer_version, duration_s, source, "
            "checked_at, expires_at) VALUES (:k, 'titulo', 1, 200, 'track_get_info', now(), now() + interval '30 days')",
            k=key,
        )

    async def shared_intact(self, key: str) -> bool:
        durations = await self.q("SELECT 1 FROM graph_track_duration WHERE artist_key = :k", k=key)
        tracks = await self.q("SELECT 1 FROM track WHERE title LIKE :t", t=f"%GenTrack%{self.tag}%")
        return len(durations) == 1 and len(tracks) >= 1

    @asynccontextmanager
    async def mixes_listening(self):
        received: list[dict] = []
        async with self.owner.connect() as connection:
            driver = (await connection.get_raw_connection()).driver_connection

            def callback(_connection, _pid, _channel, payload) -> None:
                received.append(json.loads(payload))

            await driver.add_listener(PERSONALIZATION_MIXES_CHANNEL, callback)
            try:
                yield received
            finally:
                await driver.remove_listener(PERSONALIZATION_MIXES_CHANNEL, callback)

    async def cache_intact(self, key: str) -> bool:
        artist = await self.q("SELECT 1 FROM graph_artist WHERE artist_key = :k", k=key)
        similar = await self.q("SELECT 1 FROM graph_similar_artist WHERE artist_key = :k", k=key)
        tags = await self.q("SELECT 1 FROM graph_artist_tag WHERE artist_key = :k", k=key)
        return (len(artist), len(similar), len(tags)) == (1, 6, 4)

    async def pending(self, guard: LinkGuard) -> None:
        await self.x(
            "INSERT INTO lastfm_link_pending (user_id, token_hash, token_ciphertext, token_key_version, expires_at) "
            "VALUES (:u, :h, :c, 1, now() + interval '1 hour')",
            u=guard.user_id,
            h=hashlib.sha256(os.urandom(8)).digest(),
            c=b"\x01tok",
        )

    async def relink(self, store: LastFmLinkStore, guard: LinkGuard, username: str) -> bool:
        await self.pending(guard)
        async with store.attend_pending(guard.user_id, None) as turn:
            assert turn.status is AttendStatus.LOCKED
            assert await turn.take_user_locks()
            return await turn.complete(username, b"\x01sk-nueva", 1)

    async def claimed_users(self, attempts: int = 12) -> set[uuid.UUID]:
        users = set()
        for step in range(attempts):
            turn = await self.turns.claim_turn(NOW + timedelta(seconds=step))
            if turn is not None:
                users.add(turn.guard.user_id)
        return users


@pytest.fixture
async def p(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    worker = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    api = create_app_engine(test_db_env)
    harness = P(owner, worker, api)
    await _reset_instance_state(harness)
    try:
        yield harness
    finally:
        await _remove_users(harness)
        await harness.x("DELETE FROM track WHERE id = ANY(:ids)", ids=harness.track_ids)
        await harness.x("DELETE FROM artist WHERE id = ANY(:ids)", ids=harness.artist_ids)
        await harness.x("DELETE FROM graph_track_duration WHERE artist_key LIKE :p", p=f"%{harness.tag}%")
        await harness.x("DELETE FROM graph_artist WHERE artist_key = ANY(:ks)", ks=harness.cache_keys)
        await _reset_instance_state(harness)
        await owner.dispose()
        await worker.dispose()
        await api.dispose()


async def _remove_users(harness: P) -> None:
    """`unlink` y el vínculo auditan con el usuario como actor; `audit_event` es append-only y la FK, RESTRICT.

    Los usuarios con rastro no se pueden borrar: se les quita todo lo que `claim_turn` o la purga podrían
    recoger (vínculo y filas personales) para que no contaminen a otras pruebas, y el usuario se queda inerte.
    """
    ids = harness.user_ids
    for table in ("lastfm_link_pending", "lastfm_link", *PERSONAL_TABLES, *GENERATED_ROOT_TABLES):
        await harness.x(f"DELETE FROM {table} WHERE user_id = ANY(:ids)", ids=ids)
    for user_id in ids:
        try:
            await harness.x("DELETE FROM app_user WHERE id = :id", id=user_id)
        except IntegrityError:
            pass


# 1. unlink con el rol api ----------------------------------------------------------------------------


async def test_unlink_borra_senales_y_syncs_conserva_readiness_ajustes_y_cache_y_no_toca_a_otro(p: P) -> None:
    guard = await p.user()
    other = await p.user()
    await p.fill(guard)
    await p.fill(other)
    key = p.key("Cache")
    await p.graph(key)
    other_before = await p.snapshot(other)
    assert await p.shape(guard) == (3, 2, 1, 1)

    async with p.listening() as received:
        assert await asyncio.wait_for(p.links.unlink(guard.user_id, None), STEP_TIMEOUT) is True
        notes = await p.notes(received, guard)
        other_notes = await p.notes(received, other)

    # La readiness se queda: con historial propio el usuario sigue teniendo recomendaciones.
    assert await p.shape(guard) == (0, 0, 1, 1)
    assert (await p.snapshot(guard))["settings"] == [{"use_listening_history": False}]
    assert await p.link_row(guard) is None
    assert await p.cache_intact(key)
    assert notes == []
    assert other_notes == []
    # Lo del otro usuario, intacto.
    assert await p.snapshot(other) == other_before
    assert await p.shape(other) == (3, 2, 1, 1)

    # Nada reaparece: sin vínculo, ni siquiera el arranque del turno crea filas de Last.fm.
    assert guard.user_id not in await p.claimed_users()
    assert await p.shape(guard) == (0, 0, 1, 1)


async def test_unlink_sin_readiness_previo_no_crea_ni_avisa(p: P) -> None:
    guard = await p.user()
    async with p.listening() as received:
        assert await p.links.unlink(guard.user_id, None) is True
        notes = await p.notes(received, guard)
    assert notes == []
    assert await p.count("personalization_readiness", guard) == 0


# 2. Revincular desde auth_error ----------------------------------------------------------------------


@pytest.mark.parametrize("role", ["api", "worker"])
async def test_revincular_otra_cuenta_desde_auth_error_borra_y_avisa(p: P, role: str) -> None:
    store = LastFmLinkStore(p.api if role == "api" else p.worker)
    guard = await p.user(status="auth_error", key=f"orig{p.tag}")
    other = await p.user()
    await p.fill(guard)
    await p.fill(other)
    other_before = await p.snapshot(other)

    async with p.listening() as received:
        assert await p.relink(store, guard, f"Otra{p.tag}") is True
        notes = await p.notes(received, guard)

    assert await p.shape(guard) == (0, 0, 0, 1)
    link = await p.link_row(guard)
    assert link["lastfm_username"] == f"Otra{p.tag}" and link["status"] == "linked"
    assert [{k: v for k, v in n.items() if k != "user_id"} for n in notes] == [PURGE_NOTE]
    assert await p.snapshot(other) == other_before


@pytest.mark.parametrize("role", ["api", "worker"])
async def test_revincular_la_misma_cuenta_conserva_todo_y_no_avisa(p: P, role: str) -> None:
    store = LastFmLinkStore(p.api if role == "api" else p.worker)
    guard = await p.user(status="auth_error", key=f"orig{p.tag}")
    await p.fill(guard)
    before = await p.snapshot(guard)

    async with p.listening() as received:
        assert await p.relink(store, guard, f"Orig{p.tag}") is True
        notes = await p.notes(received, guard)

    assert await p.snapshot(guard) == before
    assert (await p.link_row(guard))["status"] == "linked"
    assert notes == []


# 3. Gracia con tiempos reales ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("age", "purged"),
    [(GRACE - timedelta(seconds=1), False), (GRACE, True), (GRACE + timedelta(days=1), True)],
)
async def test_auth_error_se_purga_a_los_siete_dias_de_status_changed_at(p: P, age: timedelta, purged: bool) -> None:
    guard = await p.user(status="auth_error")
    await p.fill(guard)
    await p.x("UPDATE lastfm_link SET status_changed_at = :t WHERE user_id = :u", u=guard.user_id, t=NOW - age)
    link_before = await p.link_row(guard)

    async with p.listening() as received:
        await asyncio.wait_for(p.purger.purge_expired(NOW), STEP_TIMEOUT)
        notes = await p.notes(received, guard)

    assert await p.shape(guard) == ((0, 0, 0, 1) if purged else (3, 2, 1, 1))
    assert await p.link_row(guard) == link_before, "la gracia nunca desvincula"
    expected = [PURGE_NOTE] if purged else []
    assert [{k: v for k, v in n.items() if k != "user_id"} for n in notes] == expected


@pytest.mark.parametrize(
    ("age", "purged"),
    [(GRACE - timedelta(seconds=1), False), (GRACE, True)],
)
async def test_unknown_user_se_purga_a_los_siete_dias_de_failing_since_y_el_vinculo_sigue(
    p: P, age: timedelta, purged: bool
) -> None:
    guard = await p.user()
    await p.fill(guard, recent_outcome="unknown_user", failing_since=NOW - age)
    link_before = await p.link_row(guard)

    await asyncio.wait_for(p.purger.purge_expired(NOW), STEP_TIMEOUT)

    assert await p.shape(guard) == ((0, 0, 0, 1) if purged else (3, 2, 1, 1))
    assert await p.link_row(guard) == link_before
    if purged:
        # El siguiente turno recrea las filas, vacías, y vuelve a intentarlo.
        for step in range(30):
            turn = await p.turns.claim_turn(NOW + timedelta(seconds=step))
            if turn is not None and turn.guard.user_id == guard.user_id:
                break
        else:
            pytest.fail("el usuario purgado no volvió a recibir turno")
        sync = await p.q("SELECT signal, last_outcome, failing_since FROM lastfm_signal_sync WHERE user_id = :u", u=guard.user_id)
        assert len(sync) == 7 and all(r["last_outcome"] is None and r["failing_since"] is None for r in sync)
        assert await p.count("personalization_signal", guard) == 0


async def test_unknown_user_antiguo_pero_con_la_ultima_lectura_ok_no_se_purga(p: P) -> None:
    guard = await p.user()
    await p.fill(guard, recent_outcome="ok", failing_since=NOW - GRACE - timedelta(days=3))
    await p.purger.purge_expired(NOW)
    assert await p.shape(guard) == (3, 2, 1, 1)


async def test_unknown_user_solo_en_recent_con_las_demas_leyendo_bien_no_purga(p: P) -> None:
    """El error 6 puede significar «parámetros inválidos» de un solo método."""
    guard = await p.user()
    await p.fill(guard, recent_outcome="unknown_user", failing_since=NOW - timedelta(days=8))
    await p.x(
        "UPDATE lastfm_signal_sync SET last_success_at = :t WHERE user_id = :u AND signal = 'top_artists_overall'",
        u=guard.user_id,
        t=NOW - timedelta(hours=2),
    )

    await asyncio.wait_for(p.purger.purge_expired(NOW), STEP_TIMEOUT)

    assert await p.shape(guard) == (3, 2, 1, 1)


async def test_unknown_user_en_todas_las_senales_purga(p: P) -> None:
    guard = await p.user()
    await p.fill(guard, recent_outcome="unknown_user", failing_since=NOW - timedelta(days=8))
    await p.x(
        "UPDATE lastfm_signal_sync SET last_outcome = 'unknown_user', failing_since = :f "
        "WHERE user_id = :u AND signal = 'top_artists_overall'",
        u=guard.user_id,
        f=NOW - timedelta(days=8),
    )

    await asyncio.wait_for(p.purger.purge_expired(NOW), STEP_TIMEOUT)

    assert await p.shape(guard) == (0, 0, 0, 1)


async def test_auth_error_vencido_avisa_en_la_primera_pasada_y_no_en_la_segunda(p: P) -> None:
    """Sin nada que borrar no hay `status_changed`; `None` equivale a `insufficient_signals`."""
    guard = await p.user(status="auth_error")
    await p.fill(guard)
    await p.x("UPDATE lastfm_link SET status_changed_at = :t WHERE user_id = :u", u=guard.user_id, t=NOW - GRACE)

    async with p.listening() as received:
        assert await asyncio.wait_for(p.purger.purge_expired(NOW), STEP_TIMEOUT) == 1
        first = await p.notes(received, guard)
    async with p.listening() as received:
        assert await asyncio.wait_for(p.purger.purge_expired(NOW), STEP_TIMEOUT) == 0
        second = await p.notes(received, guard)

    assert [{k: v for k, v in n.items() if k != "user_id"} for n in first] == [PURGE_NOTE]
    assert second == []


# 3b. Mixes y recomendaciones --------------------------------------------------------------

GENERATED_FULL = (1, 1, 1, 1, 1)
GENERATED_NONE = (0, 0, 0, 0, 0)


async def _scopes(p: P, received: list[dict], guard: LinkGuard) -> list[dict]:
    await asyncio.sleep(0.4)
    return [{k: v for k, v in n.items() if k != "user_id"} for n in received if n["user_id"] == str(guard.user_id)]


async def test_unlink_conserva_mixes_y_recomendaciones_y_no_avisa(p: P) -> None:
    guard = await p.user()
    other = await p.user()
    await p.seed_generated(guard)
    await p.seed_generated(other)
    key = p.key("Dur")
    await p.seed_shared(key)
    assert await p.generated_shape(guard) == GENERATED_FULL

    async with p.mixes_listening() as received:
        assert await asyncio.wait_for(p.links.unlink(guard.user_id, None), STEP_TIMEOUT) is True
        scopes = await _scopes(p, received, guard)
        other_scopes = await _scopes(p, received, other)

    assert await p.generated_shape(guard) == GENERATED_FULL
    assert await p.generated_shape(other) == GENERATED_FULL
    assert await p.shared_intact(key)
    assert scopes == []
    assert other_scopes == []


async def test_revincular_otra_cuenta_borra_mixes_y_recomendaciones_y_avisa(p: P) -> None:
    guard = await p.user(status="auth_error", key=f"orig{p.tag}")
    other = await p.user()
    await p.seed_generated(guard)
    await p.seed_generated(other)

    async with p.mixes_listening() as received:
        assert await p.relink(p.links, guard, f"Otra{p.tag}") is True
        scopes = await _scopes(p, received, guard)

    assert await p.generated_shape(guard) == GENERATED_NONE
    assert await p.generated_shape(other) == GENERATED_FULL
    # La fila no se borra: sube la época y la demanda vuelve a `none`.
    assert await p.generation_state(guard) == (1, "none")
    assert await p.generation_state(other) == (0, "none")
    assert scopes == [INVALIDATED_ALL]


async def test_revincular_la_misma_cuenta_conserva_mixes_y_no_avisa(p: P) -> None:
    guard = await p.user(status="auth_error", key=f"orig{p.tag}")
    await p.seed_generated(guard)

    async with p.mixes_listening() as received:
        assert await p.relink(p.links, guard, f"Orig{p.tag}") is True
        scopes = await _scopes(p, received, guard)

    assert await p.generated_shape(guard) == GENERATED_FULL
    assert scopes == []


@pytest.mark.parametrize(
    ("age", "purged"),
    [(GRACE - timedelta(seconds=1), False), (GRACE, True)],
)
async def test_auth_error_borra_mixes_solo_a_los_siete_dias(p: P, age: timedelta, purged: bool) -> None:
    guard = await p.user(status="auth_error")
    other = await p.user(status="auth_error")
    await p.fill(guard)
    await p.seed_generated(guard)
    await p.seed_generated(other)
    await p.x("UPDATE lastfm_link SET status_changed_at = :t WHERE user_id = :u", u=guard.user_id, t=NOW - age)
    await p.x("UPDATE lastfm_link SET status_changed_at = :t WHERE user_id = :u", u=other.user_id, t=NOW)

    async with p.mixes_listening() as received:
        await asyncio.wait_for(p.purger.purge_expired(NOW), STEP_TIMEOUT)
        scopes = await _scopes(p, received, guard)

    assert await p.generated_shape(guard) == (GENERATED_NONE if purged else GENERATED_FULL)
    assert await p.generated_shape(other) == GENERATED_FULL
    assert await p.generation_state(guard) == ((1 if purged else 0), "none")
    assert scopes == ([INVALIDATED_ALL] if purged else [])
    assert (await p.link_row(guard)) is not None


async def test_unknown_user_vencido_no_borra_mixes(p: P) -> None:
    guard = await p.user()
    await p.fill(guard, recent_outcome="unknown_user", failing_since=NOW - GRACE)
    await p.seed_generated(guard)

    async with p.mixes_listening() as received:
        await asyncio.wait_for(p.purger.purge_expired(NOW), STEP_TIMEOUT)
        scopes = await _scopes(p, received, guard)

    assert await p.shape(guard) == (0, 0, 0, 1)
    assert await p.generated_shape(guard) == GENERATED_FULL
    assert scopes == []


async def test_auth_error_vencido_solo_con_mixes_y_readiness_no_se_vuelve_a_purgar(p: P) -> None:
    """El barrido recrea readiness y mixes con el historial propio: no son «algo de Last.fm por borrar»."""
    guard = await p.user(status="auth_error")
    await p.fill(guard)
    await p.seed_generated(guard)
    await p.x("UPDATE lastfm_link SET status_changed_at = :t WHERE user_id = :u", u=guard.user_id, t=NOW - GRACE)

    assert await asyncio.wait_for(p.purger.purge_expired(NOW), STEP_TIMEOUT) == 1
    assert await p.generated_shape(guard) == GENERATED_NONE

    # Lo que hace el barrido después: readiness nueva y mixes nuevos, ya sin nada de Last.fm.
    await p.x(
        "INSERT INTO personalization_readiness (user_id, engine_state, published_state, reason_code, "
        "dimensions, next_eval_at) VALUES (:u, 'ready', 'ready', 'ready', CAST('{}' AS jsonb), :n)",
        u=guard.user_id,
        n=NOW,
    )
    await p.x(
        "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at) "
        "VALUES (:m, :u, 'discovery', 0, 1, now(), false, now())",
        m=uuid.uuid4(),
        u=guard.user_id,
    )

    assert await asyncio.wait_for(p.purger.purge_expired(NOW), STEP_TIMEOUT) == 0
    assert await p.count("mix", guard) == 1
    assert await p.count("personalization_readiness", guard) == 1


# 4. Concurrencia -------------------------------------------------------------------------------------


def _top_rows() -> list[SignalRow]:
    return [
        SignalRow("top_artist", "overall", f"art{i}", "", f"Art{i}", None, 10 - i, i + 1, None) for i in range(5)
    ]


async def _gather_or_fail(*awaitables) -> list:
    results = await asyncio.gather(*(asyncio.wait_for(a, STEP_TIMEOUT) for a in awaitables), return_exceptions=True)
    failures = [r for r in results if isinstance(r, BaseException)]
    assert not failures, f"bloqueo o error: {failures!r}"
    return results


@pytest.mark.parametrize("repetition", range(12))
async def test_unlink_a_la_vez_que_evaluador_y_replace_signal_no_deja_residuos_ni_deadlock(p: P, repetition: int) -> None:
    guard = await p.user()
    await p.fill(guard)
    evaluator = PostgresReadinessEvaluator(p.worker)
    signals = PostgresSignalStore(p.worker)

    await _gather_or_fail(
        p.links.unlink(guard.user_id, None),
        evaluator.evaluate(guard.user_id, NOW),
        signals.replace_signal(guard, "top_artists_overall", _top_rows(), now=NOW, next_due_at=NOW + timedelta(days=1)),
    )

    # La readiness sobrevive a desvincular, gane quien gane la carrera.
    assert await p.shape(guard) == (0, 0, 1, 1)
    assert await p.link_row(guard) is None


@pytest.mark.parametrize("repetition", range(12))
async def test_purga_por_gracia_a_la_vez_que_evaluador_y_replace_signal_no_deja_residuos_ni_deadlock(
    p: P, repetition: int
) -> None:
    guard = await p.user()
    await p.fill(guard, recent_outcome="unknown_user", failing_since=NOW - GRACE - timedelta(hours=1))
    evaluator = PostgresReadinessEvaluator(p.worker)
    signals = PostgresSignalStore(p.worker)

    await _gather_or_fail(
        p.purger.purge_expired(NOW),
        evaluator.evaluate(guard.user_id, NOW),
        signals.replace_signal(guard, "top_artists_overall", _top_rows(), now=NOW, next_due_at=NOW + timedelta(days=1)),
    )

    # El vínculo sigue `linked`: una lectura que gana la carrera deja datos legítimos y su fila de sync.
    # Residuo = señales sin la lectura que las explique.
    signal_rows = await p.q("SELECT kind FROM personalization_signal WHERE user_id = :u", u=guard.user_id)
    if signal_rows:
        sync = await p.sync(guard, "top_artists_overall")
        assert sync is not None and sync["last_outcome"] == "ok"
        # Si la lectura gana antes de la recomprobación, ya hay un éxito posterior y no se purga.
        kinds = {r["kind"] for r in signal_rows}
        assert kinds in ({"top_artist"}, {"top_artist", "recent_artist", "loved"}), f"residuo: {kinds}"
    assert (await p.link_row(guard)) is not None


@pytest.mark.parametrize("repetition", range(12))
async def test_unlink_y_purga_a_la_vez_no_se_cruzan(p: P, repetition: int) -> None:
    guard = await p.user(status="auth_error")
    await p.fill(guard)
    await p.x("UPDATE lastfm_link SET status_changed_at = :t WHERE user_id = :u", u=guard.user_id, t=NOW - GRACE)

    await _gather_or_fail(p.links.unlink(guard.user_id, None), p.purger.purge_expired(NOW))

    # La purga por gracia borra la readiness; si desvincular gana, la purga ya no encuentra vínculo y la deja.
    signals, syncs, readiness, settings = await p.shape(guard)
    assert (signals, syncs, settings) == (0, 0, 1)
    assert readiness in (0, 1)


# 5. Eliminar usuario ---------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["cascade", "registry"])
async def test_eliminar_usuario_se_lleva_lo_suyo_ajustes_incluidos_y_la_cache_sigue(p: P, path: str) -> None:
    guard = await p.user()
    other = await p.user()
    await p.fill(guard)
    await p.fill(other)
    key = p.key("CacheDel")
    await p.graph(key)
    other_before = await p.snapshot(other)

    async with p.owner.begin() as connection:
        if path == "registry":
            await delete_private_state(connection, guard.user_id)
        await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": guard.user_id})

    assert await p.shape(guard) == (0, 0, 0, 0)
    assert await p.cache_intact(key)
    assert await p.snapshot(other) == other_before


# 6. failing_since por fallo transitorio --------------------------------------------------------------


async def test_unknown_user_cuenta_los_siete_dias_desde_su_primer_unknown_user_no_desde_un_fallo_de_red(p: P) -> None:
    guard = await p.user()
    await p.put_signals(guard, SIGNAL_ROWS)
    signals = PostgresSignalStore(p.worker)
    await signals.record_failure(guard, "recent", "transient", now=NOW - timedelta(days=9), next_due_at=NOW)
    await signals.record_failure(
        guard, "recent", "unknown_user", now=NOW, next_due_at=NOW + timedelta(days=1), counts_as_failure=False
    )
    row = await p.sync(guard, "recent")
    assert row["last_outcome"] == "unknown_user"
    measured = row["failing_since"]

    await p.purger.purge_expired(NOW)

    assert await p.count("personalization_signal", guard) == 3, "se purgó en el primer unknown_user"
    assert measured == NOW, f"failing_since medido: {measured}"


async def test_cf12_una_vencida_y_otra_que_leyo_bien_despues_de_su_fallo_no_impide_la_purga(p: P) -> None:
    """X da 6 desde T0; Y lee bien hasta T0+10 d y luego da 6 también: la cuenta no existe y debe purgarse."""
    guard = await p.user()
    t0 = NOW - timedelta(days=20)
    await p.fill(guard, recent_outcome="unknown_user", failing_since=t0)
    await p.x(
        "UPDATE lastfm_signal_sync SET last_outcome = 'unknown_user', failing_since = :f, last_success_at = :s "
        "WHERE user_id = :u AND signal = 'top_artists_overall'",
        u=guard.user_id,
        f=NOW - timedelta(days=9),
        s=t0 + timedelta(days=10),
    )
    await asyncio.wait_for(p.purger.purge_expired(NOW), STEP_TIMEOUT)
    assert await p.shape(guard) == (0, 0, 0, 1)
