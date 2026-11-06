"""Demanda de duraciones de los loved contra PostgreSQL real (M22b I-S4b-1), con el rol del worker.

El propietario siembra; `LovedDurationDemandStore` y `SignalTurnStore` corren con `melora_worker`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.lastfm.loved_duration_demand import LOVED_DURATION_BATCH, LovedDurationDemandStore
from melora.lastfm.signal_turn_store import SignalTurnStore
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

NOW = datetime(2026, 10, 31, 12, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(days=30)


class Harness:
    def __init__(self, owner, worker) -> None:
        self.owner = owner
        self.worker = worker
        self.demand = LovedDurationDemandStore(worker)
        self.turns = SignalTurnStore(worker, duration_demand=True)
        self.turns_without_demand = SignalTurnStore(worker, duration_demand=False)
        self.user_ids: list[uuid.UUID] = []
        self.artist_keys: list[str] = []

    def artist_key(self) -> str:
        key = f"ldd-{uuid.uuid4().hex[:10]}"
        self.artist_keys.append(key)
        return key

    async def x(self, sql: str, **params) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(text(sql), params)

    async def user(self) -> uuid.UUID:
        user_id = uuid.uuid4()
        tag = user_id.hex[:10]
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
                    "created_at, updated_at, subject_digest, digest_key_version) VALUES (:id, :n, :e, 'Loved', "
                    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                    f"'listener', 'active', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
                ),
                {"id": user_id, "n": f"ldd-{tag}", "e": f"ldd-{tag}@example.test"},
            )
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                    "session_key_ciphertext, session_key_key_version, status) "
                    "VALUES (:u, :n, :k, :c, 1, 'linked')"
                ),
                {"u": user_id, "n": f"Ldd{tag}", "k": f"ldd{tag}", "c": b"\x01sk"},
            )
            await connection.execute(text("INSERT INTO lastfm_loved_sync (user_id) VALUES (:u)"), {"u": user_id})
        self.user_ids.append(user_id)
        return user_id

    async def item(
        self,
        user_id: uuid.UUID,
        artist_key: str,
        title: str,
        *,
        awaiting: bool = True,
        state: str = "pending_resolution",
        version: int = 1,
        resolution_class: str = "loved_bulk",
        first_seen_at: datetime = NOW,
    ) -> None:
        await self.x(
            "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, normalizer_version, "
            "resolution_class, resolution_state, first_seen_at, awaiting_duration_since) "
            "VALUES (:u, :a, :t, 'Artist Name', :t, :v, :c, :s, :f, :w)",
            u=user_id,
            a=artist_key,
            t=title,
            v=version,
            c=resolution_class,
            s=state,
            f=first_seen_at,
            w=NOW if awaiting else None,
        )

    async def duration(self, artist_key: str, title: str, *, expired: bool = False, version: int = 1) -> None:
        await self.x(
            "INSERT INTO lastfm_track_duration (artist_key, title_key, normalizer_version, duration_s, source, "
            "checked_at, expires_at) VALUES (:a, :t, :v, 200, 'track_get_info', now(), "
            + ("now() - interval '1 day'" if expired else "now() + interval '30 days'")
            + ")",
            a=artist_key,
            t=title,
            v=version,
        )

    async def quiet_user(self) -> uuid.UUID:
        """Vinculado, sin señales, evaluación ni grafo vencidos: sólo lo que se le siembre cuenta como trabajo."""
        user_id = await self.user()
        await self.turns_without_demand.claim_turn(NOW)  # crea las filas de arranque (vencidas)
        await self.x("UPDATE lastfm_signal_sync SET next_due_at = :later WHERE user_id = :u", u=user_id, later=LATER)
        await self.x(
            "UPDATE personalization_readiness SET next_eval_at = :later WHERE user_id = :u", u=user_id, later=LATER
        )
        return user_id

    async def wanted_titles(self, user_id: uuid.UUID) -> list[str]:
        return [request.title for request in await self.demand.wanted(user_id)]


@pytest.fixture
async def h(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    worker = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    harness = Harness(owner, worker)
    try:
        yield harness
    finally:
        await harness.x("DELETE FROM app_user WHERE id = ANY(:ids)", ids=harness.user_ids)
        await harness.x("DELETE FROM lastfm_track_duration WHERE artist_key = ANY(:keys)", keys=harness.artist_keys)
        await owner.dispose()
        await worker.dispose()


# 1. wanted ----------------------------------------------------------------------------------------


async def test_wanted_devuelve_solo_los_items_que_esperan_duracion(h: Harness) -> None:
    user_id, other_id = await h.user(), await h.user()
    key = h.artist_key()
    await h.item(user_id, key, "espera")
    await h.item(user_id, key, "sin-marca", awaiting=False)
    await h.item(user_id, key, "en-cache")
    await h.duration(key, "en-cache")
    await h.item(user_id, key, "otro-estado", state="needs_pick")
    await h.item(user_id, key, "otra-version", version=2)
    await h.item(other_id, key, "de-otro-usuario")
    await h.item(user_id, key, "cache-otra-version")
    await h.duration(key, "cache-otra-version", version=2)

    # Empatan en clase y first_seen_at: desempata title_key.
    assert await h.wanted_titles(user_id) == ["cache-otra-version", "espera"]
    assert await h.wanted_titles(other_id) == ["de-otro-usuario"]


async def test_una_duracion_caducada_no_excluye_al_item(h: Harness) -> None:
    user_id = await h.user()
    key = h.artist_key()
    await h.item(user_id, key, "caducada")
    await h.duration(key, "caducada", expired=True)
    await h.item(user_id, key, "vigente")
    await h.duration(key, "vigente")

    assert await h.wanted_titles(user_id) == ["caducada"]


# 2. orden -----------------------------------------------------------------------------------------


async def test_incremental_antes_que_bulk_y_dentro_por_first_seen_at(h: Harness) -> None:
    user_id = await h.user()
    key = h.artist_key()
    await h.item(user_id, key, "bulk-viejo", first_seen_at=NOW - timedelta(days=3))
    await h.item(user_id, key, "bulk-nuevo", first_seen_at=NOW - timedelta(days=1))
    await h.item(user_id, key, "inc-nuevo", resolution_class="loved_incremental", first_seen_at=NOW - timedelta(hours=1))
    await h.item(user_id, key, "inc-viejo", resolution_class="loved_incremental", first_seen_at=NOW - timedelta(days=2))

    assert await h.wanted_titles(user_id) == ["inc-viejo", "inc-nuevo", "bulk-viejo", "bulk-nuevo"]


# 3. claim -----------------------------------------------------------------------------------------


async def test_claim_da_turno_al_usuario_cuyo_unico_trabajo_es_un_loved_esperando(h: Harness) -> None:
    user_id = await h.quiet_user()
    key = h.artist_key()
    later = NOW + timedelta(seconds=1)
    assert await h.turns.claim_turn(later) is None  # sin loved no hay turno

    await h.item(user_id, key, "espera")
    assert await h.turns_without_demand.claim_turn(later) is None
    assert await h.turns.claim_turn(later, idle_users={user_id}) is None
    claimed = await h.turns.claim_turn(later)
    assert claimed is not None and claimed.guard.user_id == user_id


async def test_claim_no_da_turno_si_la_duracion_ya_esta_en_cache(h: Harness) -> None:
    user_id = await h.quiet_user()
    key = h.artist_key()
    await h.item(user_id, key, "cacheada")
    await h.duration(key, "cacheada")

    assert await h.turns.claim_turn(NOW + timedelta(seconds=1)) is None


# 4. LIMIT -----------------------------------------------------------------------------------------


async def test_wanted_se_limita_al_lote(h: Harness) -> None:
    user_id = await h.user()
    key = h.artist_key()
    async with h.owner.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, "
                "normalizer_version, resolution_class, resolution_state, first_seen_at, awaiting_duration_since) "
                "SELECT :u, :a, 't' || n, 'Artist Name', 't' || n, 1, 'loved_bulk', 'pending_resolution', now(), now() "
                "FROM generate_series(1, :count) AS n"
            ),
            {"u": user_id, "a": key, "count": LOVED_DURATION_BATCH + 5},
        )

    assert len(await h.demand.wanted(user_id)) == LOVED_DURATION_BATCH
