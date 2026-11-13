"""`LovedItemStore` contra PostgreSQL real (M22b I-S3), ejecutado con el motor del rol `api` (`melora_app`).

Si a ese rol le faltara una concesion de columna (p. ej. sobre `personalization_signal`) fallaria aqui. El
propietario siembra usuarios, señales y estados; el store corre con el motor de la API.

No se cubre `resolved` (exige una fila `track` real por el CHECK) ni `needs_pick` con `match_resolution`
abierta/descartada (exige sembrar un caso de resolucion): queda anotado en el informe del encargo.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.lastfm.loved_item_store import LovedItemStore
from melora.personalization.ytm_budget_store import ResolutionClass
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM, TEST_DIGEST_VERSION

LOVED_AT = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)


class Harness:
    def __init__(self, owner, store: LovedItemStore) -> None:
        self.owner = owner
        self.store = store
        # Por prueba (el harness se crea por prueba): un NOW fijado al importar queda en el pasado si la
        # bateria tarda y los `NOW + timedelta(...)` dejan de ser futuro frente al now() de la base.
        self.now = datetime.now(timezone.utc)
        self.user_ids: list[uuid.UUID] = []

    async def user(self) -> uuid.UUID:
        user_id = uuid.uuid4()
        tag = user_id.hex[:10]
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
                    "created_at, updated_at, subject_digest, digest_key_version) "
                    "VALUES (:id, :n, :e, 'Loved', "
                    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                    f"'listener', 'active', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, "
                    f"{TEST_DIGEST_VERSION})"
                ),
                {"id": user_id, "n": f"lvi-{tag}", "e": f"lvi-{tag}@example.test"},
            )
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                    "session_key_ciphertext, session_key_key_version, status) "
                    "VALUES (:u, :n, :k, :c, 1, 'linked')"
                ),
                {"u": user_id, "n": f"Lvi{tag}", "k": f"lvi{tag}", "c": b"\x01sk"},
            )
        self.user_ids.append(user_id)
        return user_id

    async def loved_signals(self, user_id: uuid.UUID, *titles: str) -> None:
        async with self.owner.begin() as connection:
            for title in titles:
                await connection.execute(
                    text(
                        "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, "
                        "artist_name, title, event_at, seen_pass, normalizer_version) "
                        "VALUES (:u, 'loved', '', 'artist', :t, 'Artist Name', :title, :at, 0, 1)"
                    ),
                    {"u": user_id, "t": title, "title": title.title(), "at": LOVED_AT},
                )

    async def drop_signal(self, user_id: uuid.UUID, title: str) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text("DELETE FROM personalization_signal WHERE user_id = :u AND title_key = :t"),
                {"u": user_id, "t": title},
            )

    async def sync_row(self, user_id: uuid.UUID, **columns) -> None:
        names = ", ".join(columns)
        values = ", ".join(f":{name}" for name in columns)
        sets = ", ".join(f"{name} = EXCLUDED.{name}" for name in columns)
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    f"INSERT INTO lastfm_loved_sync (user_id, {names}) VALUES (:user_id, {values}) "
                    f"ON CONFLICT (user_id) DO UPDATE SET {sets}"
                ),
                {"user_id": user_id, **columns},
            )

    async def item(
        self,
        user_id: uuid.UUID,
        title: str,
        *,
        state: str = "pending_resolution",
        klass: str = "loved_bulk",
        not_before: datetime | None = None,
        updated_at: datetime | None = None,
        transient_failures: int = 0,
        first_seen_at: datetime | None = None,
    ) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, "
                    "normalizer_version, resolution_class, resolution_state, not_before, transient_failures, "
                    "updated_at, first_seen_at) VALUES (:u, 'artist', :t, 'Artist Name', :t, 1, :c, :s, :nb, "
                    ":tf, COALESCE(:ua, now()), COALESCE(:fs, now()))"
                ),
                {"u": user_id, "t": title, "c": klass, "s": state, "nb": not_before, "tf": transient_failures,
                 "ua": updated_at, "fs": first_seen_at},
            )

    async def item_rows(self, user_id: uuid.UUID) -> dict[str, dict]:
        async with self.owner.connect() as connection:
            result = await connection.execute(
                text("SELECT * FROM lastfm_loved_item WHERE user_id = :u"), {"u": user_id}
            )
            return {row["title_key"]: dict(row) for row in result.mappings()}

    async def full_read(self, user_id: uuid.UUID, at: datetime, outcome: str = "ok") -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_signal_sync (user_id, signal, next_due_at, last_success_at, last_outcome) "
                    "VALUES (:u, 'loved_full', :at, :at, :o)"
                ),
                {"u": user_id, "at": at, "o": outcome},
            )


@pytest.fixture
async def h(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    app = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    async with owner.begin() as connection:
        await connection.execute(text("TRUNCATE lastfm_loved_item, lastfm_loved_sync"))
    harness = Harness(owner, LovedItemStore(app))
    try:
        yield harness
    finally:
        async with owner.begin() as connection:
            await connection.execute(
                text("DELETE FROM app_user WHERE id = ANY(:ids)"), {"ids": harness.user_ids}
            )
        await owner.dispose()
        await app.dispose()


# 1. seed_user -------------------------------------------------------------------------------------


async def test_seed_crea_un_item_pendiente_por_loved_y_copia_los_datos(h: Harness) -> None:
    user = await h.user()
    await h.loved_signals(user, "one", "two")
    assert await h.store.seed_user(user) == 2
    rows = await h.item_rows(user)
    assert set(rows) == {"one", "two"}
    one = rows["one"]
    assert one["resolution_state"] == "pending_resolution"
    assert one["artist_name"] == "Artist Name"
    assert one["title"] == "One"
    assert one["loved_at"] == LOVED_AT
    assert one["normalizer_version"] == 1
    assert one["resolution_class"] == "loved_bulk"


async def test_seed_es_incremental_tras_la_carga_inicial(h: Harness) -> None:
    user = await h.user()
    await h.loved_signals(user, "one")
    await h.store.seed_user(user)
    await h.sync_row(user, initial_completed_at=h.now)
    await h.loved_signals(user, "two")
    assert await h.store.seed_user(user) == 1
    rows = await h.item_rows(user)
    assert rows["one"]["resolution_class"] == "loved_bulk"
    assert rows["two"]["resolution_class"] == "loved_incremental"


async def test_seed_es_idempotente(h: Harness) -> None:
    user = await h.user()
    await h.loved_signals(user, "one", "two")
    assert await h.store.seed_user(user) == 2
    assert await h.store.seed_user(user) == 0
    assert len(await h.item_rows(user)) == 2


async def test_seed_de_un_usuario_no_crea_items_del_otro(h: Harness) -> None:
    user_a = await h.user()
    user_b = await h.user()
    await h.loved_signals(user_a, "mine")
    await h.loved_signals(user_b, "theirs", "theirs2")
    assert await h.store.seed_user(user_a) == 1
    assert set(await h.item_rows(user_a)) == {"mine"}
    assert await h.item_rows(user_b) == {}


# 2. next_batch / has_reservable -------------------------------------------------------------------


async def test_next_batch_incremental_antes_que_bulk(h: Harness) -> None:
    user = await h.user()
    await h.item(user, "bulk", klass="loved_bulk")
    await h.item(user, "inc", klass="loved_incremental")
    batch = [i for i in await h.store.next_batch(10) if i.user_id == user]
    assert [i.title_key for i in batch] == ["inc", "bulk"]
    assert batch[0].resolution_class is ResolutionClass.LOVED_INCREMENTAL


async def test_next_batch_un_item_por_usuario_y_ronda(h: Harness) -> None:
    user_a = await h.user()
    user_b = await h.user()
    for index, title in enumerate(("t1", "t2", "t3")):
        await h.item(user_a, title, first_seen_at=h.now - timedelta(hours=10 - index))
    await h.item(user_b, "b1")
    # A lleva mas tiempo sin resolver que B: va primero en cada ronda.
    await h.sync_row(user_a, last_resolution_at=h.now - timedelta(days=30))
    await h.sync_row(user_b, last_resolution_at=h.now - timedelta(days=1))
    batch = await h.store.next_batch(10)
    assert [(i.user_id, i.title_key) for i in batch] == [
        (user_a, "t1"), (user_b, "b1"), (user_a, "t2"), (user_a, "t3"),
    ]


async def test_next_batch_el_usuario_mas_reciente_va_despues_en_la_ronda(h: Harness) -> None:
    user_a = await h.user()
    user_b = await h.user()
    await h.item(user_a, "a1")
    await h.item(user_b, "b1")
    await h.sync_row(user_a, last_resolution_at=h.now)
    await h.sync_row(user_b, last_resolution_at=h.now - timedelta(days=5))
    assert [i.user_id for i in await h.store.next_batch(10)] == [user_b, user_a]
    # Sin fila de sync (NULL) va el primero.
    user_c = await h.user()
    await h.item(user_c, "c1")
    assert (await h.store.next_batch(10))[0].user_id == user_c


async def test_next_batch_excluye_not_before_futuro_y_no_pendientes(h: Harness) -> None:
    user = await h.user()
    await h.item(user, "later", not_before=h.now + timedelta(hours=1))
    await h.item(user, "past", not_before=h.now - timedelta(hours=1))
    await h.item(user, "failed", state="failed")
    batch = await h.store.next_batch(10)
    assert [i.title_key for i in batch] == ["past"]


async def test_next_batch_respeta_limit(h: Harness) -> None:
    user = await h.user()
    for title in ("t1", "t2", "t3"):
        await h.item(user, title)
    assert len(await h.store.next_batch(2)) == 2


async def test_has_reservable_por_clase(h: Harness) -> None:
    user = await h.user()
    assert await h.store.has_reservable(ResolutionClass.LOVED_BULK) is False
    assert await h.store.has_reservable(ResolutionClass.LOVED_INCREMENTAL) is False
    await h.item(user, "bulk", klass="loved_bulk")
    assert await h.store.has_reservable(ResolutionClass.LOVED_BULK) is True
    assert await h.store.has_reservable(ResolutionClass.LOVED_INCREMENTAL) is False
    await h.item(user, "inc", klass="loved_incremental", not_before=h.now + timedelta(hours=1))
    assert await h.store.has_reservable(ResolutionClass.LOVED_INCREMENTAL) is False


# 3. remove_unloved_without_like -------------------------------------------------------------------


async def test_remove_borra_lo_que_salio_de_la_instantanea(h: Harness) -> None:
    user = await h.user()
    await h.loved_signals(user, "kept")
    for title, state in (("pend", "pending_resolution"), ("nomatch", "no_match"), ("fail", "failed"),
                         ("pick", "needs_pick"), ("kept", "pending_resolution")):
        await h.item(user, title, state=state)
    assert await h.store.remove_unloved_without_like(user) == 4
    assert set(await h.item_rows(user)) == {"kept"}


async def test_remove_conserva_lo_que_sigue_en_la_instantanea(h: Harness) -> None:
    user = await h.user()
    await h.loved_signals(user, "a", "b")
    await h.store.seed_user(user)
    await h.drop_signal(user, "b")
    assert await h.store.remove_unloved_without_like(user) == 1
    assert set(await h.item_rows(user)) == {"a"}


async def test_remove_no_toca_a_otro_usuario(h: Harness) -> None:
    user_a = await h.user()
    user_b = await h.user()
    await h.item(user_a, "gone")
    await h.item(user_b, "gone")
    assert await h.store.remove_unloved_without_like(user_a) == 1
    assert await h.item_rows(user_a) == {}
    assert set(await h.item_rows(user_b)) == {"gone"}


# 4. retry_failed_after_full_read ------------------------------------------------------------------


async def test_retry_reabre_solo_los_failed_anteriores_a_la_lectura_completa(h: Harness) -> None:
    user = await h.user()
    await h.item(user, "old", state="failed", updated_at=h.now - timedelta(hours=2), transient_failures=3,
                 not_before=h.now + timedelta(hours=1))
    await h.item(user, "new", state="failed", updated_at=h.now + timedelta(hours=1), transient_failures=3)
    await h.full_read(user, h.now)
    assert await h.store.retry_failed_after_full_read(user) == 1
    rows = await h.item_rows(user)
    assert rows["old"]["resolution_state"] == "pending_resolution"
    assert rows["old"]["transient_failures"] == 0
    assert rows["old"]["not_before"] is None
    assert rows["new"]["resolution_state"] == "failed"
    assert rows["new"]["transient_failures"] == 3


async def test_retry_sin_lectura_completa_no_hace_nada(h: Harness) -> None:
    user = await h.user()
    await h.item(user, "old", state="failed", updated_at=h.now - timedelta(hours=2))
    assert await h.store.retry_failed_after_full_read(user) == 0
    assert (await h.item_rows(user))["old"]["resolution_state"] == "failed"


async def test_retry_no_usa_la_lectura_de_otro_usuario(h: Harness) -> None:
    user_a = await h.user()
    user_b = await h.user()
    await h.item(user_a, "old", state="failed", updated_at=h.now - timedelta(hours=2))
    await h.full_read(user_b, h.now)
    assert await h.store.retry_failed_after_full_read(user_a) == 0


@pytest.mark.parametrize(("outcome", "reopened"), [("malformed", 0), ("empty", 1), ("ok", 1)])
async def test_retry_solo_tras_una_lectura_completa_buena(h: Harness, outcome: str, reopened: int) -> None:
    # R11: un barrido `malformed` tambien fija last_success_at, pero esta incompleto y no reabre nada.
    user = await h.user()
    await h.item(user, "old", state="failed", updated_at=h.now - timedelta(hours=2))
    await h.full_read(user, h.now, outcome=outcome)
    assert await h.store.retry_failed_after_full_read(user) == reopened
    expected = "pending_resolution" if reopened else "failed"
    assert (await h.item_rows(user))["old"]["resolution_state"] == expected


# 5. users_to_sync ---------------------------------------------------------------------------------


async def test_users_to_sync_incluye_a_quien_desmarco_todo(h: Harness) -> None:
    # R10: sin filas de señal pero con fila de sync e items pendientes, el runner debe poder limpiarlos.
    user = await h.user()
    await h.sync_row(user, initial_completed_at=h.now)
    await h.item(user, "pend")
    await h.item(user, "fail", state="failed")
    assert user in await h.store.users_to_sync()
    assert await h.store.remove_unloved_without_like(user) == 2
    assert await h.item_rows(user) == {}


async def test_users_to_sync_incluye_a_quien_solo_tiene_señales(h: Harness) -> None:
    user = await h.user()
    await h.loved_signals(user, "one")
    assert user in await h.store.users_to_sync()


async def test_users_to_sync_excluye_a_quien_no_tiene_ni_señales_ni_sync(h: Harness) -> None:
    user = await h.user()
    assert user not in await h.store.users_to_sync()
