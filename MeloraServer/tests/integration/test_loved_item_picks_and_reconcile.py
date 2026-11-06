"""`settle_resolved_picks`, `close_abandoned_picks` y `reconcile_removed_locally` contra PostgreSQL real (M22b I-S6).

El propietario siembra; los metodos corren con el motor del rol `api` (`melora_app`).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.lastfm.loved_item_store import LovedItem, LovedItemStore
from melora.personalization.ytm_budget_store import ResolutionClass
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM


class Harness:
    def __init__(self, owner, items: LovedItemStore) -> None:
        self.owner = owner
        self.items = items
        self.user_ids: list[uuid.UUID] = []
        self.artist_ids: list[uuid.UUID] = []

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
                {"id": user_id, "n": f"lvp-{tag}", "e": f"lvp-{tag}@example.test"},
            )
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                    "session_key_ciphertext, session_key_key_version, status) "
                    "VALUES (:u, :n, :k, :c, 1, 'linked')"
                ),
                {"u": user_id, "n": f"Lvp{tag}", "k": f"lvp{tag}", "c": b"\x01sk"},
            )
            await connection.execute(
                text("INSERT INTO lastfm_loved_sync (user_id) VALUES (:u)"), {"u": user_id}
            )
        self.user_ids.append(user_id)
        return user_id

    async def item(self, user_id: uuid.UUID, title: str, **columns) -> LovedItem:
        names = "".join(f", {name}" for name in columns)
        values = "".join(f", :{name}" for name in columns)
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, "
                    f"normalizer_version, resolution_class, resolution_state{names}) "
                    f"VALUES (:u, 'artist', :t, 'Artist Name', :t, 1, 'loved_bulk', 'pending_resolution'{values})"
                ),
                {"u": user_id, "t": title, **columns},
            )
        return LovedItem(user_id, "artist", title, "Artist Name", title, None, 1, ResolutionClass.LOVED_BULK)

    async def pick_item(self, user_id: uuid.UUID, title: str, case_id: uuid.UUID | None) -> LovedItem:
        """Item en `needs_pick`; el estado y el expediente se fijan juntos, como los deja el resolvedor."""
        item = await self.item(user_id, title)
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE lastfm_loved_item SET resolution_state = 'needs_pick', resolution_id = :c "
                    "WHERE user_id = :u AND title_key = :t"
                ),
                {"c": case_id, "u": user_id, "t": title},
            )
        return item

    async def liked_item(self, user_id: uuid.UUID, title: str, track_id: uuid.UUID) -> LovedItem:
        """Item con el like ya aplicado (`resolved` + `like_outcome`)."""
        item = await self.item(user_id, title)
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE lastfm_loved_item SET resolution_state = 'resolved', track_id = :tr, "
                    "like_outcome = 'imported' WHERE user_id = :u AND title_key = :t"
                ),
                {"tr": track_id, "u": user_id, "t": title},
            )
        return item

    async def row(self, item: LovedItem) -> dict:
        async with self.owner.connect() as connection:
            result = await connection.execute(
                text("SELECT * FROM lastfm_loved_item WHERE user_id = :u AND title_key = :t"),
                {"u": item.user_id, "t": item.title_key},
            )
            return dict(result.mappings().one())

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

    async def case(self, requested_by: uuid.UUID, state: str, track_id: uuid.UUID | None) -> uuid.UUID:
        case_id = uuid.uuid4()
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO match_resolution (id, target_title, target_artists, source_reference, "
                    "request_kind, requested_by_user_id, state, track_id) "
                    "VALUES (:id, 'song', '[]'::jsonb, :s, 'import', :u, :state, :t)"
                ),
                {"id": case_id, "s": f"test:picks:{case_id}", "u": requested_by, "state": state, "t": track_id},
            )
        return case_id

    async def like(self, user_id: uuid.UUID, track_id: uuid.UUID) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text("INSERT INTO track_like (user_id, track_id, liked_at) VALUES (:u, :t, now())"),
                {"u": user_id, "t": track_id},
            )

    async def unlike(self, user_id: uuid.UUID, track_id: uuid.UUID) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text("DELETE FROM track_like WHERE user_id = :u AND track_id = :t"),
                {"u": user_id, "t": track_id},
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


# 1. settle_resolved_picks ---------------------------------------------------------------------------


async def test_settle_recoge_la_pista_de_un_expediente_propio_resuelto(h: Harness) -> None:
    user = await h.user()
    track_id = await h.track()
    case_id = await h.case(user, "resolved_manual", track_id)
    item = await h.pick_item(user, "uno", case_id)
    assert await h.items.settle_resolved_picks(user) == 1
    row = await h.row(item)
    assert row["resolution_state"] == "resolved"
    assert row["track_id"] == track_id
    assert row["resolution_id"] == case_id
    assert row["like_outcome"] is None
    assert await h.items.settle_resolved_picks(user) == 0


async def test_settle_no_toca_un_expediente_abierto(h: Harness) -> None:
    user = await h.user()
    case_id = await h.case(user, "needs_choice", None)
    item = await h.pick_item(user, "uno", case_id)
    assert await h.items.settle_resolved_picks(user) == 0
    row = await h.row(item)
    assert row["resolution_state"] == "needs_pick"
    assert row["track_id"] is None


async def test_settle_no_recoge_la_pista_de_un_expediente_ajeno(h: Harness) -> None:
    user = await h.user()
    other = await h.user()
    track_id = await h.track()
    foreign_case = await h.case(other, "resolved_manual", track_id)
    item = await h.pick_item(user, "uno", foreign_case)
    assert await h.items.settle_resolved_picks(user) == 0
    row = await h.row(item)
    assert row["resolution_state"] == "needs_pick"
    assert row["track_id"] is None


async def test_settle_de_un_usuario_no_toca_los_items_de_otro(h: Harness) -> None:
    user = await h.user()
    other = await h.user()
    track_id = await h.track()
    other_case = await h.case(other, "resolved_manual", track_id)
    other_item = await h.pick_item(other, "uno", other_case)
    assert await h.items.settle_resolved_picks(user) == 0
    assert (await h.row(other_item))["resolution_state"] == "needs_pick"
    assert await h.items.settle_resolved_picks(other) == 1


# 2. close_abandoned_picks ---------------------------------------------------------------------------


@pytest.mark.parametrize("state", ["dismissed", "expired"])
async def test_close_cierra_un_pick_con_expediente_muerto_sin_pista(h: Harness, state: str) -> None:
    user = await h.user()
    case_id = await h.case(user, state, None)
    item = await h.pick_item(user, "uno", case_id)
    assert await h.items.close_abandoned_picks(user) == 1
    assert (await h.row(item))["resolution_state"] == "no_match"
    assert await h.items.close_abandoned_picks(user) == 0


async def test_close_cierra_un_pick_sin_expediente(h: Harness) -> None:
    user = await h.user()
    item = await h.pick_item(user, "uno", None)
    assert await h.items.close_abandoned_picks(user) == 1
    assert (await h.row(item))["resolution_state"] == "no_match"


async def test_close_no_toca_un_expediente_abierto_ni_los_items_de_otro_usuario(h: Harness) -> None:
    user = await h.user()
    other = await h.user()
    open_case = await h.case(user, "needs_choice", None)
    open_item = await h.pick_item(user, "uno", open_case)
    other_item = await h.pick_item(other, "uno", None)
    assert await h.items.close_abandoned_picks(user) == 0
    assert (await h.row(open_item))["resolution_state"] == "needs_pick"
    assert (await h.row(other_item))["resolution_state"] == "needs_pick"


# 3. reconcile_removed_locally -----------------------------------------------------------------------


async def test_reconcile_marca_el_like_quitado_una_sola_vez_y_lo_desmarca_al_volver(h: Harness) -> None:
    user = await h.user()
    track_id = await h.track()
    item = await h.liked_item(user, "uno", track_id)
    assert await h.items.reconcile_removed_locally(user) == (1, 0)
    marked = (await h.row(item))["removed_locally_at"]
    assert marked is not None
    assert await h.items.reconcile_removed_locally(user) == (0, 0)
    assert (await h.row(item))["removed_locally_at"] == marked
    await h.like(user, track_id)
    assert await h.items.reconcile_removed_locally(user) == (0, 1)
    assert (await h.row(item))["removed_locally_at"] is None
    assert await h.items.reconcile_removed_locally(user) == (0, 0)


async def test_reconcile_con_el_like_presente_no_marca_y_sin_like_outcome_no_toca(h: Harness) -> None:
    user = await h.user()
    liked_track = await h.track()
    await h.like(user, liked_track)
    liked = await h.liked_item(user, "con-like", liked_track)
    pending = await h.item(user, "pendiente")
    assert await h.items.reconcile_removed_locally(user) == (0, 0)
    assert (await h.row(liked))["removed_locally_at"] is None
    assert (await h.row(pending))["removed_locally_at"] is None


async def test_reconcile_el_like_de_otro_usuario_no_impide_marcar_el_propio(h: Harness) -> None:
    user = await h.user()
    other = await h.user()
    track_id = await h.track()
    await h.like(other, track_id)
    item = await h.liked_item(user, "uno", track_id)
    assert await h.items.reconcile_removed_locally(user) == (1, 0)
    assert (await h.row(item))["removed_locally_at"] is not None


async def test_reconcile_no_toca_los_items_de_otro_usuario(h: Harness) -> None:
    user = await h.user()
    other = await h.user()
    other_item = await h.liked_item(other, "uno", await h.track())
    assert await h.items.reconcile_removed_locally(user) == (0, 0)
    assert (await h.row(other_item))["removed_locally_at"] is None


# 4. Los CHECK de 0048 no saltan a lo largo del ciclo completo ----------------------------------------


async def test_ciclo_pick_resuelto_like_quitado_y_vuelto_no_viola_los_checks(h: Harness) -> None:
    user = await h.user()
    track_id = await h.track()
    case_id = await h.case(user, "resolved_manual", track_id)
    item = await h.pick_item(user, "uno", case_id)
    assert await h.items.settle_resolved_picks(user) == 1
    async with h.owner.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_loved_item SET like_outcome = 'already_liked' WHERE user_id = :u"), {"u": user}
        )
    assert await h.items.reconcile_removed_locally(user) == (1, 0)
    await h.like(user, track_id)
    assert await h.items.reconcile_removed_locally(user) == (0, 1)
    await h.unlike(user, track_id)
    assert await h.items.reconcile_removed_locally(user) == (1, 0)
    row = await h.row(item)
    assert row["resolution_state"] == "resolved"
    assert row["removed_locally_at"] is not None


# 4. Orden settle -> close como lo ejecuta el runner (R46, R48, A22) ----------------------------------


async def _settle_then_close(h: Harness, user: uuid.UUID) -> None:
    await h.items.settle_resolved_picks(user)
    await h.items.close_abandoned_picks(user)


async def test_r46_expediente_propio_descartado_con_pista_acaba_en_no_match(h: Harness) -> None:
    user = await h.user()
    track_id = await h.track()
    case_id = await h.case(user, "dismissed", track_id)
    item = await h.pick_item(user, "uno", case_id)
    await _settle_then_close(h, user)
    row = await h.row(item)
    assert row["resolution_state"] == "no_match"
    assert row["track_id"] is None


async def test_r46_expediente_propio_abierto_con_pista_sigue_en_needs_pick(h: Harness) -> None:
    user = await h.user()
    track_id = await h.track()
    case_id = await h.case(user, "needs_choice", track_id)
    item = await h.pick_item(user, "uno", case_id)
    await _settle_then_close(h, user)
    row = await h.row(item)
    assert row["resolution_state"] == "needs_pick"
    assert row["track_id"] is None


async def test_r48_expediente_propio_caducado_con_pista_acaba_en_no_match(h: Harness) -> None:
    user = await h.user()
    track_id = await h.track()
    case_id = await h.case(user, "expired", track_id)
    item = await h.pick_item(user, "uno", case_id)
    await _settle_then_close(h, user)
    assert (await h.row(item))["resolution_state"] == "no_match"


async def test_a22_expediente_ajeno_abierto_cuenta_como_abandonado(h: Harness) -> None:
    user = await h.user()
    other = await h.user()
    foreign_case = await h.case(other, "needs_choice", None)
    item = await h.pick_item(user, "uno", foreign_case)
    assert await h.items.close_abandoned_picks(user) == 1
    assert (await h.row(item))["resolution_state"] == "no_match"


async def test_control_expediente_propio_resuelto_con_pista_sigue_resolviendose(h: Harness) -> None:
    user = await h.user()
    track_id = await h.track()
    case_id = await h.case(user, "resolved_manual", track_id)
    item = await h.pick_item(user, "uno", case_id)
    await _settle_then_close(h, user)
    row = await h.row(item)
    assert row["resolution_state"] == "resolved"
    assert row["track_id"] == track_id
