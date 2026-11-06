"""`LovedSyncRunner` entre usuarios y entre procesos contra PostgreSQL real con el rol app (M22b I2c).

El propietario siembra; stores, escritor de likes y runner corren con el motor de `melora_app`. Cubre el aislamiento
entre dos usuarios en un mismo turno, la clave 13 con dos runners a la vez (R13), la marca `initial_completed_at`
(R14, R55) y el usuario desvinculado (R19).
"""

from __future__ import annotations

import asyncio
import functools
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.lastfm.loved_item_store import LovedItem, LovedItemStore
from melora.lastfm.loved_like_writer import LovedLikeWriter
from melora.lastfm.loved_sync_runner import LovedSyncRunner, LovedSyncRunnerSettings, LovedTurnResult
from melora.lastfm.loved_sync_notify import LOVED_SYNC_CHANNEL, notify_loved_sync_changed
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM
from melora.realtime.listener import connect_with_app_role

LOVED_AT = datetime(2024, 3, 1, 12, 0, tzinfo=timezone.utc)
ARTIST_KEY = "artist"
WAIT_SECONDS = 20


class RecordingResolver:
    """Anota a quien se le pide resolver y falla: la red F1 asienta el ítem como transitorio."""

    def __init__(self) -> None:
        self.seen: list[LovedItem] = []

    async def resolve(self, item: LovedItem, *, now: datetime, jitter: float):
        self.seen.append(item)
        raise RuntimeError("fallo del resolvedor")


class Harness:
    def __init__(self, owner, app) -> None:
        self.owner = owner
        self.app = app
        self.notified: list[uuid.UUID] = []
        self.user_ids: list[uuid.UUID] = []
        self.artist_ids: list[uuid.UUID] = []

    async def _notify(self, user_id: uuid.UUID) -> None:
        self.notified.append(user_id)

    def runner(self, *, notify=None, resolver=None, per_turn: int = 0) -> LovedSyncRunner:
        async def no_sleep(seconds: float) -> None:
            return None

        return LovedSyncRunner(
            engine=self.app,
            item_store=LovedItemStore(self.app),
            like_writer=LovedLikeWriter(self.app),
            notify=notify or self._notify,
            settings=LovedSyncRunnerSettings(resolutions_per_turn=per_turn),
            resolver=resolver or RecordingResolver(),
            sleep=no_sleep,
        )

    async def phase_a(self, seeded_before: datetime | None = None) -> LovedTurnResult:
        if seeded_before is None:
            seeded_before = await self.db_now()
        result = LovedTurnResult()
        assert await self.runner().run_phase_a(seeded_before, result) is True
        assert result.errors == 0
        return result

    async def db_now(self) -> datetime:
        async with self.owner.connect() as connection:
            return await connection.scalar(text("SELECT now()"))

    async def user(self, *, linked: bool = True) -> uuid.UUID:
        user_id = uuid.uuid4()
        tag = user_id.hex[:10]
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
                    "created_at, updated_at, subject_digest, digest_key_version) VALUES (:id, :n, :e, 'Users', "
                    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                    f"'listener', 'active', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
                ),
                {"id": user_id, "n": f"lus-{tag}", "e": f"lus-{tag}@example.test"},
            )
            if linked:
                await connection.execute(
                    text(
                        "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                        "session_key_ciphertext, session_key_key_version, status) "
                        "VALUES (:u, :n, :k, :c, 1, 'linked')"
                    ),
                    {"u": user_id, "n": f"Lus{tag}", "k": f"lus{tag}", "c": b"\x01sk"},
                )
            await connection.execute(
                text("INSERT INTO lastfm_loved_sync (user_id) VALUES (:u)"), {"u": user_id}
            )
        self.user_ids.append(user_id)
        return user_id

    async def track(self) -> uuid.UUID:
        artist_id, track_id = uuid.uuid4(), uuid.uuid4()
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
                    "VALUES (:id, 'Artist', 'artist', 1, now())"
                ),
                {"id": artist_id},
            )
            await connection.execute(
                text(
                    "INSERT INTO track (id, title, title_normalized, primary_artist_id, duration_ms_canonical, "
                    "version_type, explicitness, version_label, is_official_audio, variant_key, "
                    "normalizer_version, created_at) VALUES (:id, 'T', 't', :a, 200000, 'original', "
                    "'explicit', '', true, :v, 1, now())"
                ),
                {"id": track_id, "a": artist_id, "v": f"v-{track_id.hex[:8]}"},
            )
        self.artist_ids.append(artist_id)
        return track_id

    async def signal(self, user_id: uuid.UUID, title: str) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, "
                    "artist_name, title, event_at, seen_pass, normalizer_version) "
                    "VALUES (:u, 'loved', '', :a, :t, 'Artist Name', :t, :at, 0, 1)"
                ),
                {"u": user_id, "a": ARTIST_KEY, "t": title, "at": LOVED_AT},
            )

    async def item(self, user_id: uuid.UUID, title: str, state: str = "pending_resolution", **columns) -> None:
        columns["resolution_state"] = state
        names = "".join(f", {name}" for name in columns)
        values = "".join(f", :{name}" for name in columns)
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, "
                    f"normalizer_version, resolution_class{names}) "
                    f"VALUES (:u, '{ARTIST_KEY}', :t, 'Artist Name', 'Title {title}', 1, 'loved_bulk'{values})"
                ),
                {"u": user_id, "t": title, **columns},
            )

    async def full_read(self, user_id: uuid.UUID, outcome: str, at: datetime) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_signal_sync (user_id, signal, next_due_at, last_success_at, last_outcome) "
                    "VALUES (:u, 'loved_full', :at, :at, :o)"
                ),
                {"u": user_id, "at": at, "o": outcome},
            )

    async def rows(self, sql: str, **params) -> list[dict]:
        async with self.owner.connect() as connection:
            result = await connection.execute(text(sql), params)
            return [dict(row) for row in result.mappings()]

    async def items(self, user_id: uuid.UUID) -> list[dict]:
        return await self.rows("SELECT * FROM lastfm_loved_item WHERE user_id = :u", u=user_id)

    async def likes(self, user_id: uuid.UUID) -> list[dict]:
        return await self.rows("SELECT * FROM track_like WHERE user_id = :u", u=user_id)

    async def initial_completed_at(self, user_id: uuid.UUID) -> datetime | None:
        found = await self.rows("SELECT initial_completed_at FROM lastfm_loved_sync WHERE user_id = :u", u=user_id)
        return found[0]["initial_completed_at"]


@pytest.fixture
async def h(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    app = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    async with owner.begin() as connection:
        await connection.execute(text("TRUNCATE lastfm_loved_item, lastfm_loved_sync"))
    harness = Harness(owner, app)
    try:
        yield harness
    finally:
        async with owner.begin() as connection:
            await connection.execute(
                text("DELETE FROM app_user WHERE id = ANY(:ids)"), {"ids": harness.user_ids}
            )
            await connection.execute(
                text("DELETE FROM track WHERE primary_artist_id = ANY(:ids)"), {"ids": harness.artist_ids}
            )
            await connection.execute(
                text("DELETE FROM artist WHERE id = ANY(:ids)"), {"ids": harness.artist_ids}
            )
        await owner.dispose()
        await app.dispose()


# 1. Dos usuarios en un turno --------------------------------------------------------------------------


async def test_un_turno_atiende_a_dos_usuarios_y_cada_uno_solo_ve_lo_suyo(h: Harness) -> None:
    user_a, user_b = await h.user(), await h.user()
    track_a, track_b = await h.track(), await h.track()
    for user, track, resolved_title, fresh_title in (
        (user_a, track_a, "a-resolved", "a-fresh"),
        (user_b, track_b, "b-resolved", "b-fresh"),
    ):
        await h.signal(user, resolved_title)
        await h.signal(user, fresh_title)
        await h.item(user, resolved_title, "resolved", track_id=track, loved_at=LOVED_AT)

    result = await h.runner().run_turn()

    assert result.lock_skipped is False
    assert result.errors == 0
    assert result.users >= 2
    # Exacto sólo si ningún otro usuario deja señales loved sin sembrar en la base de pruebas.
    assert result.seeded == 2
    assert result.likes_imported == 2
    assert {row["title_key"] for row in await h.items(user_a)} == {"a-resolved", "a-fresh"}
    assert {row["title_key"] for row in await h.items(user_b)} == {"b-resolved", "b-fresh"}
    assert [row["track_id"] for row in await h.likes(user_a)] == [track_a]
    assert [row["track_id"] for row in await h.likes(user_b)] == [track_b]
    assert h.notified.count(user_a) == 1
    assert h.notified.count(user_b) == 1


# 1b. Runner -> NOTIFY real (R118) ---------------------------------------------------------------------


async def test_el_runner_avisa_por_notify_real_solo_cuando_algo_cambia(
    h: Harness, test_db_env: Settings
) -> None:
    user = await h.user()
    await h.signal(user, "nueva")
    payloads: list[str] = []
    raw_listener = await connect_with_app_role(test_db_env)
    try:
        await raw_listener.add_listener(LOVED_SYNC_CHANNEL, lambda _c, _pid, _ch, payload: payloads.append(payload))
        await asyncio.sleep(1.0)  # el LISTEN ya está puesto (no hay señal pública de «escuchando»)
        runner = h.runner(notify=functools.partial(notify_loved_sync_changed, h.app))

        def mine() -> list[str]:
            return [p for p in payloads if json.loads(p).get("user_id") == str(user)]

        first = await runner.run_turn()
        assert first.errors == 0
        assert first.seeded == 1
        await asyncio.wait_for(_until(lambda: mine()), WAIT_SECONDS)
        assert [json.loads(p) for p in mine()] == [{"user_id": str(user)}]

        # Con per_turn=0 nada se resuelve: la siembra del primer turno lo asienta todo y el segundo no tiene
        # nada que sembrar, importar ni marcar.
        second = await runner.run_turn()
        assert second.errors == 0
        assert second.seeded == 0
        await asyncio.sleep(0.5)  # margen para que llegara un aviso de más
        assert len(mine()) == 1
    finally:
        await raw_listener.close()


async def _until(predicate) -> None:
    while not predicate():
        await asyncio.sleep(0.02)


# 2. R13: la clave 13 ----------------------------------------------------------------------------------


async def test_dos_runners_a_la_vez_solo_corre_uno_y_el_otro_se_salta_el_turno(h: Harness) -> None:
    user = await h.user()
    await h.signal(user, "song")
    entered = asyncio.Event()
    release = asyncio.Event()

    async def blocking_notify(user_id: uuid.UUID) -> None:
        entered.set()
        await release.wait()

    first = asyncio.create_task(h.runner(notify=blocking_notify).run_turn())
    try:
        await asyncio.wait_for(entered.wait(), WAIT_SECONDS)

        skipped = await asyncio.wait_for(h.runner().run_turn(), WAIT_SECONDS)
        assert skipped.lock_skipped is True
        assert skipped.users == 0

        release.set()
        finished = await asyncio.wait_for(first, WAIT_SECONDS)
        assert finished.lock_skipped is False
        assert finished.seeded == 1

        # Soltada la clave, el siguiente turno vuelve a poder correr.
        again = await asyncio.wait_for(h.runner().run_turn(), WAIT_SECONDS)
        assert again.lock_skipped is False
    finally:
        release.set()
        if not first.done():
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)


# 3. R14 / R55: initial_completed_at -------------------------------------------------------------------


async def test_lectura_completa_anterior_a_seeded_before_sin_pendientes_marca_la_importacion(h: Harness) -> None:
    user = await h.user()
    now = await h.db_now()
    await h.full_read(user, "ok", now - timedelta(hours=1))

    result = await h.phase_a(now)

    assert result.initial_completed == 1
    assert await h.initial_completed_at(user) is not None
    assert h.notified.count(user) == 1


async def test_lectura_completa_posterior_a_seeded_before_no_marca(h: Harness) -> None:
    user = await h.user()
    now = await h.db_now()
    await h.full_read(user, "ok", now + timedelta(hours=1))

    result = await h.phase_a(now)

    assert result.initial_completed == 0
    assert await h.initial_completed_at(user) is None


async def test_senal_sin_item_se_siembra_pendiente_y_no_marca_aunque_la_lectura_sea_anterior(h: Harness) -> None:
    user = await h.user()
    now = await h.db_now()
    await h.full_read(user, "ok", now - timedelta(hours=1))
    await h.signal(user, "song")

    result = await h.phase_a(now)

    assert result.seeded == 1
    assert result.initial_completed == 0
    assert await h.initial_completed_at(user) is None


async def test_lectura_malformed_tambien_marca_la_importacion(h: Harness) -> None:
    user = await h.user()
    now = await h.db_now()
    await h.full_read(user, "malformed", now - timedelta(hours=1))

    result = await h.phase_a(now)

    assert result.initial_completed == 1
    assert await h.initial_completed_at(user) is not None


# 4. R19: usuario desvinculado -------------------------------------------------------------------------


async def test_usuario_desvinculado_pierde_sus_items_sin_like_y_la_fase_b_no_los_elige(h: Harness) -> None:
    unlinked = await h.user(linked=False)
    linked = await h.user()
    await h.item(unlinked, "gone-1")
    await h.item(unlinked, "gone-2", "no_match")
    await h.signal(linked, "kept")
    resolver = RecordingResolver()

    result = await h.runner(resolver=resolver, per_turn=20).run_turn()

    assert await h.items(unlinked) == []
    assert result.removed == 2
    assert {item.user_id for item in resolver.seen} == {linked}
    assert [item.title_key for item in resolver.seen] == ["kept"]
