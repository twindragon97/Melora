"""Fase A del `LovedSyncRunner` contra PostgreSQL real con el rol app (M22b I2a).

El propietario siembra; los stores, el escritor de likes y el runner corren con el motor de `melora_app`,
de modo que una concesion de columna que falte en cualquier paso 1-5 fallaria aqui. Cada escenario es un
turno de fase A (`run_phase_a`).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.lastfm.loved_item_store import LovedItemStore
from melora.lastfm.loved_like_writer import LovedLikeWriter
from melora.lastfm.loved_sync_runner import LovedSyncRunner, LovedSyncRunnerSettings, LovedTurnResult
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

LOVED_AT = datetime(2024, 3, 1, 12, 0, tzinfo=timezone.utc)
OTHER_AT = datetime(2020, 1, 1, 0, 0, tzinfo=timezone.utc)
ARTIST_KEY = "artist"


class Harness:
    def __init__(self, owner, app) -> None:
        self.owner = owner
        self.notified: list[uuid.UUID] = []
        self.runner = LovedSyncRunner(
            item_store=LovedItemStore(app),
            like_writer=LovedLikeWriter(app),
            notify=self._notify,
            settings=LovedSyncRunnerSettings(),
        )
        self.user_ids: list[uuid.UUID] = []
        self.artist_ids: list[uuid.UUID] = []

    async def _notify(self, user_id: uuid.UUID) -> None:
        self.notified.append(user_id)

    async def turn(self) -> LovedTurnResult:
        async with self.owner.connect() as connection:
            seeded_before = await connection.scalar(text("SELECT now()"))
        result = LovedTurnResult()
        assert await self.runner.run_phase_a(seeded_before, result) is True
        assert result.errors == 0
        return result

    async def user(self) -> uuid.UUID:
        user_id = uuid.uuid4()
        tag = user_id.hex[:10]
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
                    "created_at, updated_at, subject_digest, digest_key_version) VALUES (:id, :n, :e, 'PhaseA', "
                    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                    f"'listener', 'active', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
                ),
                {"id": user_id, "n": f"lpa-{tag}", "e": f"lpa-{tag}@example.test"},
            )
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                    "session_key_ciphertext, session_key_key_version, status) "
                    "VALUES (:u, :n, :k, :c, 1, 'linked')"
                ),
                {"u": user_id, "n": f"Lpa{tag}", "k": f"lpa{tag}", "c": b"\x01sk"},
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

    async def case(self, requested_by: uuid.UUID, state: str, track_id: uuid.UUID | None) -> uuid.UUID:
        case_id = uuid.uuid4()
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO match_resolution (id, target_title, target_artists, source_reference, "
                    "request_kind, requested_by_user_id, state, track_id) "
                    "VALUES (:id, 'song', '[]'::jsonb, :s, 'import', :u, :state, :t)"
                ),
                {"id": case_id, "s": f"test:phasea:{case_id}", "u": requested_by, "state": state, "t": track_id},
            )
        return case_id

    async def like(self, user_id: uuid.UUID, track_id: uuid.UUID, at: datetime | None = None) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text("INSERT INTO track_like (user_id, track_id, liked_at) VALUES (:u, :t, COALESCE(:at, now()))"),
                {"u": user_id, "t": track_id, "at": at},
            )

    async def unlike(self, user_id: uuid.UUID, track_id: uuid.UUID) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text("DELETE FROM track_like WHERE user_id = :u AND track_id = :t"),
                {"u": user_id, "t": track_id},
            )

    async def rows(self, sql: str, **params) -> list[dict]:
        async with self.owner.connect() as connection:
            result = await connection.execute(text(sql), params)
            return [dict(row) for row in result.mappings()]

    async def item_row(self, user_id: uuid.UUID, title: str) -> dict | None:
        found = await self.rows(
            "SELECT * FROM lastfm_loved_item WHERE user_id = :u AND title_key = :t", u=user_id, t=title
        )
        return found[0] if found else None

    async def likes(self, user_id: uuid.UUID) -> list[dict]:
        return await self.rows("SELECT * FROM track_like WHERE user_id = :u", u=user_id)

    async def sent(self, user_id: uuid.UUID) -> list[dict]:
        return await self.rows("SELECT * FROM lastfm_love_sent WHERE user_id = :u", u=user_id)

    async def queue(self, user_id: uuid.UUID) -> list[dict]:
        return await self.rows("SELECT * FROM lastfm_love_queue WHERE user_id = :u", u=user_id)


@pytest.fixture
async def h(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    app = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    async with owner.begin() as connection:
        await connection.execute(text("TRUNCATE lastfm_loved_item, lastfm_loved_sync"))
        # La fase A atiende a todos los usuarios: sin esto, señales loved ajenas rompen los contadores exactos.
        await connection.execute(text("DELETE FROM personalization_signal WHERE kind = 'loved'"))
    harness = Harness(owner, app)
    try:
        yield harness
    finally:
        async with owner.begin() as connection:
            await connection.execute(
                text("DELETE FROM match_resolution WHERE requested_by_user_id = ANY(:ids)"),
                {"ids": harness.user_ids},
            )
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


# 1. Paso 1: siembra -----------------------------------------------------------------------------------


async def test_senal_nueva_siembra_el_item_pendiente_y_avisa(h: Harness) -> None:
    user = await h.user()
    await h.signal(user, "song")

    result = await h.turn()

    row = await h.item_row(user, "song")
    assert row is not None
    assert row["resolution_state"] == "pending_resolution"
    assert row["like_outcome"] is None
    assert result.seeded == 1
    assert h.notified.count(user) == 1


# 2. Paso 3c: resuelto sin like ------------------------------------------------------------------------


async def test_item_resuelto_sin_like_recibe_like_con_la_fecha_del_love_sin_encolar(h: Harness) -> None:
    user = await h.user()
    track_id = await h.track()
    await h.signal(user, "song")
    await h.item(user, "song", "resolved", track_id=track_id, loved_at=LOVED_AT)

    result = await h.turn()

    assert [(r["track_id"], r["liked_at"]) for r in await h.likes(user)] == [(track_id, LOVED_AT)]
    assert [r["track_id"] for r in await h.sent(user)] == [track_id]
    assert await h.queue(user) == []
    assert (await h.item_row(user, "song"))["like_outcome"] == "imported"
    assert result.likes_imported == 1
    assert h.notified.count(user) == 1


# 3. Like previo ---------------------------------------------------------------------------------------


async def test_like_previo_da_already_liked_y_conserva_la_fecha(h: Harness) -> None:
    user = await h.user()
    track_id = await h.track()
    await h.signal(user, "song")
    await h.item(user, "song", "resolved", track_id=track_id, loved_at=LOVED_AT)
    await h.like(user, track_id, OTHER_AT)

    result = await h.turn()

    assert [r["liked_at"] for r in await h.likes(user)] == [OTHER_AT]
    assert (await h.item_row(user, "song"))["like_outcome"] == "already_liked"
    assert result.likes_already == 1
    assert await h.queue(user) == []


# 4. Unlike en Melora ----------------------------------------------------------------------------------


async def test_unlike_marca_removed_locally_y_volver_a_dar_like_lo_limpia(h: Harness) -> None:
    user = await h.user()
    track_id = await h.track()
    await h.signal(user, "song")
    await h.item(user, "song", "resolved", track_id=track_id, loved_at=LOVED_AT, like_outcome="imported")
    await h.like(user, track_id)
    await h.unlike(user, track_id)

    first = await h.turn()
    assert (await h.item_row(user, "song"))["removed_locally_at"] is not None
    assert first.marked_removed == 1
    assert await h.likes(user) == []

    await h.like(user, track_id)
    second = await h.turn()
    assert (await h.item_row(user, "song"))["removed_locally_at"] is None
    assert second.unmarked_removed == 1


# 5. Paso 4: la clave desaparece de las señales --------------------------------------------------------


async def test_clave_desaparecida_borra_el_item_sin_like_y_conserva_el_que_tiene_like(h: Harness) -> None:
    user = await h.user()
    track_id = await h.track()
    await h.item(user, "sin-like")
    await h.item(user, "con-like", "resolved", track_id=track_id, like_outcome="imported")
    await h.like(user, track_id)

    result = await h.turn()

    assert await h.item_row(user, "sin-like") is None
    assert await h.item_row(user, "con-like") is not None
    assert result.removed == 1


# 6. R25: pista fusionada ------------------------------------------------------------------------------


async def test_pista_fusionada_da_el_like_a_la_viva(h: Harness) -> None:
    user = await h.user()
    old_id, live_id = await h.track(), await h.track()
    await h.signal(user, "song")
    await h.item(user, "song", "resolved", track_id=old_id, loved_at=LOVED_AT)
    async with h.owner.begin() as connection:
        await connection.execute(
            text("UPDATE track SET merged_into_id = :live WHERE id = :old"), {"live": live_id, "old": old_id}
        )

    await h.turn()

    assert [r["track_id"] for r in await h.likes(user)] == [live_id]
    assert (await h.item_row(user, "song"))["track_id"] == live_id


# 7. A24: expediente ajeno -----------------------------------------------------------------------------


async def test_expediente_ajeno_acaba_no_match_y_se_borra_si_su_clave_no_esta(h: Harness) -> None:
    user, other = await h.user(), await h.user()
    foreign_case = await h.case(other, "needs_choice", None)
    await h.signal(user, "con-senal")
    await h.item(user, "con-senal", "needs_pick", resolution_id=foreign_case)
    await h.item(user, "sin-senal", "needs_pick", resolution_id=foreign_case)

    result = await h.turn()

    kept = await h.item_row(user, "con-senal")
    assert kept is not None and kept["resolution_state"] == "no_match"
    assert await h.item_row(user, "sin-senal") is None
    assert result.picks_closed == 2
    assert result.removed == 1


# 8. Pick elegido --------------------------------------------------------------------------------------


async def test_pick_elegido_se_resuelve_y_recibe_like_en_el_mismo_turno(h: Harness) -> None:
    user = await h.user()
    track_id = await h.track()
    case_id = await h.case(user, "resolved_manual", track_id)
    await h.signal(user, "song")
    await h.item(user, "song", "needs_pick", resolution_id=case_id, loved_at=LOVED_AT)

    result = await h.turn()

    row = await h.item_row(user, "song")
    assert row["resolution_state"] == "resolved"
    assert row["like_outcome"] == "imported"
    assert row["track_id"] == track_id
    assert [r["track_id"] for r in await h.likes(user)] == [track_id]
    assert result.picks_settled == 1
    assert result.likes_imported == 1
