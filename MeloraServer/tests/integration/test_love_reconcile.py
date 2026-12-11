"""`LoveReconciler` contra `melora_ci`, con el motor del rol app como en producción."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.engine import create_app_engine
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.lastfm.love_reconcile import LoveReconciler
from melora.platform.config import Settings
from tests.integration.seed_playback import insertar_pista
from tests.support.subject_digest import TEST_KEYRING

_ARTIST = "Artista"
_TITLE = "Pista"


@dataclass
class _World:
    owner: AsyncEngine
    reconciler: LoveReconciler
    user_a: uuid.UUID
    user_b: uuid.UUID
    tracks: list[uuid.UUID] = field(default_factory=list)

    async def track(self) -> uuid.UUID:
        async with self.owner.begin() as connection:
            track_id = await insertar_pista(connection)
        self.tracks.append(track_id)
        return track_id

    async def link(self, user_id: uuid.UUID) -> None:
        await self.link_at(user_id, "now()")

    async def link_at(self, user_id: uuid.UUID, linked_at_sql: str) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                    "session_key_ciphertext, session_key_key_version, status, linked_at) "
                    f"VALUES (:u, :n, :k, :c, 1, 'linked', {linked_at_sql})"
                ),
                {"u": user_id, "n": f"Rec{user_id.hex[:8]}", "k": f"rec{user_id.hex[:8]}", "c": b"\x01sk"},
            )

    async def like(self, user_id: uuid.UUID, track_id: uuid.UUID, liked_at_sql: str = "now()") -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text(f"INSERT INTO track_like (user_id, track_id, liked_at) VALUES (:u, :t, {liked_at_sql})"),
                {"u": user_id, "t": track_id},
            )

    async def sent(self, user_id: uuid.UUID, track_id: uuid.UUID) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_love_sent (user_id, track_id, artist, track, sent_at) "
                    "VALUES (:u, :t, :a, :n, now())"
                ),
                {"u": user_id, "t": track_id, "a": _ARTIST, "n": _TITLE},
            )

    async def queue(self, user_id: uuid.UUID, track_id: uuid.UUID, action: str) -> None:
        names = ("'X'", "'Y'") if action == "love" else ("NULL", "NULL")
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_love_queue (user_id, track_id, action, artist, track) "
                    f"VALUES (:u, :t, :act, {names[0]}, {names[1]})"
                ),
                {"u": user_id, "t": track_id, "act": action},
            )

    async def queue_rows(self, *user_ids: uuid.UUID) -> dict[tuple[uuid.UUID, uuid.UUID], tuple]:
        async with self.owner.connect() as connection:
            rows = (
                await connection.execute(
                    text(
                        "SELECT user_id, track_id, action, artist, track FROM lastfm_love_queue "
                        "WHERE user_id = ANY(:users)"
                    ),
                    {"users": list(user_ids)},
                )
            ).all()
        return {(r.user_id, r.track_id): (r.action, r.artist, r.track) for r in rows}


async def _cleanup(world: _World) -> None:
    users = [world.user_a, world.user_b]
    async with world.owner.begin() as connection:
        for table in ("lastfm_love_queue", "lastfm_love_sent", "track_like", "lastfm_link"):
            await connection.execute(text(f"DELETE FROM {table} WHERE user_id = ANY(:u)"), {"u": users})
        await connection.execute(
            text("UPDATE track SET merged_into_id = NULL WHERE id = ANY(:t)"), {"t": world.tracks}
        )
        artists = (
            await connection.execute(
                text("SELECT primary_artist_id FROM track WHERE id = ANY(:t)"), {"t": world.tracks}
            )
        ).scalars().all()
        await connection.execute(text("DELETE FROM track WHERE id = ANY(:t)"), {"t": world.tracks})
        await connection.execute(text("DELETE FROM artist WHERE id = ANY(:a)"), {"a": list(artists)})


@pytest.fixture
async def world(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    app_engine = create_app_engine(test_db_env)
    users = []
    for _ in range(2):
        name = f"love-rec-{uuid.uuid4().hex[:10]}"
        users.append(
            await create_user(
                test_db_env,
                NewUser(username=name, email=f"{name}@example.test", password="correcaminos-azul-42", role=Role.LISTENER),
                TEST_KEYRING,
            )
        )
    state = _World(owner=owner, reconciler=LoveReconciler(app_engine), user_a=users[0], user_b=users[1])
    try:
        yield state
    finally:
        try:
            await _cleanup(state)
        finally:
            await app_engine.dispose()
            await owner.dispose()


@pytest.mark.asyncio
async def test_like_sin_enviar_encola_un_love_con_artista_y_titulo(world: _World) -> None:
    track = await world.track()
    await world.link(world.user_a)
    await world.like(world.user_a, track)
    counts = await world.reconciler.reconcile()
    assert counts.loves >= 1
    assert await world.queue_rows(world.user_a) == {(world.user_a, track): ("love", _ARTIST, _TITLE)}


@pytest.mark.asyncio
async def test_enviado_sin_like_encola_un_unlove(world: _World) -> None:
    track = await world.track()
    await world.link(world.user_a)
    await world.sent(world.user_a, track)
    counts = await world.reconciler.reconcile()
    assert counts.unloves >= 1
    assert await world.queue_rows(world.user_a) == {(world.user_a, track): ("unlove", None, None)}


@pytest.mark.asyncio
async def test_un_like_anterior_al_vinculo_si_se_encola(world: _World) -> None:
    track = await world.track()
    await world.link_at(world.user_a, "now()")
    await world.like(world.user_a, track, "now() - interval '30 days'")
    await world.reconciler.reconcile()
    assert (await world.queue_rows(world.user_a))[(world.user_a, track)][0] == "love"


@pytest.mark.asyncio
async def test_un_like_ya_enviado_no_encola_nada(world: _World) -> None:
    track = await world.track()
    await world.link(world.user_a)
    await world.like(world.user_a, track)
    await world.sent(world.user_a, track)
    await world.reconciler.reconcile()
    assert await world.queue_rows(world.user_a) == {}


@pytest.mark.asyncio
async def test_la_intencion_ya_encolada_gana_en_las_dos_direcciones(world: _World) -> None:
    liked_track = await world.track()
    unliked_track = await world.track()
    await world.link(world.user_a)
    await world.like(world.user_a, liked_track)
    await world.sent(world.user_a, liked_track)
    await world.queue(world.user_a, liked_track, "unlove")
    await world.sent(world.user_a, unliked_track)
    await world.queue(world.user_a, unliked_track, "love")
    # Un unlove encolado para un like que aún no se envió: sólo la cola, no `lastfm_love_sent`, lo protege.
    unsent_liked_track = await world.track()
    await world.like(world.user_a, unsent_liked_track)
    await world.queue(world.user_a, unsent_liked_track, "unlove")
    await world.reconciler.reconcile()
    rows = await world.queue_rows(world.user_a)
    assert rows[(world.user_a, liked_track)] == ("unlove", None, None)
    assert rows[(world.user_a, unliked_track)] == ("love", "X", "Y")
    assert rows[(world.user_a, unsent_liked_track)] == ("unlove", None, None)
    assert len(rows) == 3


@pytest.mark.asyncio
async def test_una_pista_fusionada_no_se_encola(world: _World) -> None:
    liked_merged = await world.track()
    sent_merged = await world.track()
    survivor = await world.track()
    await world.link(world.user_a)
    await world.like(world.user_a, liked_merged)
    await world.sent(world.user_a, sent_merged)
    async with world.owner.begin() as connection:
        await connection.execute(
            text("UPDATE track SET merged_into_id = :s WHERE id = ANY(:t)"),
            {"s": survivor, "t": [liked_merged, sent_merged]},
        )
    await world.reconciler.reconcile()
    assert await world.queue_rows(world.user_a) == {}


@pytest.mark.asyncio
async def test_un_usuario_sin_vinculo_no_encola_nada(world: _World) -> None:
    liked = await world.track()
    sent = await world.track()
    await world.like(world.user_a, liked)
    await world.sent(world.user_a, sent)
    await world.reconciler.reconcile()
    assert await world.queue_rows(world.user_a) == {}


@pytest.mark.asyncio
async def test_cada_usuario_recibe_solo_sus_filas(world: _World) -> None:
    track_a = await world.track()
    track_b = await world.track()
    await world.link(world.user_a)
    await world.link(world.user_b)
    await world.like(world.user_a, track_a)
    await world.sent(world.user_b, track_b)
    await world.reconciler.reconcile()
    assert await world.queue_rows(world.user_a) == {(world.user_a, track_a): ("love", _ARTIST, _TITLE)}
    assert await world.queue_rows(world.user_b) == {(world.user_b, track_b): ("unlove", None, None)}


@pytest.mark.asyncio
async def test_la_segunda_pasada_no_encola_nada_nuevo(world: _World) -> None:
    track_a = await world.track()
    track_b = await world.track()
    await world.link(world.user_a)
    await world.like(world.user_a, track_a)
    await world.sent(world.user_a, track_b)
    first = await world.reconciler.reconcile()
    assert first.loves >= 1 and first.unloves >= 1
    before = await world.queue_rows(world.user_a)
    second = await world.reconciler.reconcile()
    assert (second.loves, second.unloves, second.users) == (0, 0, 0)
    assert await world.queue_rows(world.user_a) == before
