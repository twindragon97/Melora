"""`LovedCaseStore` y `LovedItemStore.settle` contra PostgreSQL real (M22b I-S4a), con el motor del rol `api`.

Cubre lo que `test_lastfm_loved_item_store.py` dejo fuera: `resolved` (exige una fila `track` real) y
`needs_pick` con un `match_resolution` real. El propietario siembra; los stores corren con `melora_app`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.lastfm.loved_case_store import LovedCaseStore
from melora.lastfm.loved_free_stages import FreeHit, loved_source_reference
from melora.lastfm.loved_item_store import LovedItem, LovedItemStore
from melora.lastfm.loved_outcome import LovedOutcome, LovedOutcomeKind
from melora.personalization.ytm_budget_store import ResolutionClass
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM, TEST_DIGEST_VERSION

JITTER = 0.5


class Harness:
    def __init__(self, owner, items: LovedItemStore, cases: LovedCaseStore) -> None:
        self.owner = owner
        self.items = items
        self.cases = cases
        # Por prueba (el harness se crea por prueba): un NOW fijado al importar queda en el pasado si la
        # bateria tarda y los desplazamientos al futuro dejan de serlo.
        self.now = datetime.now(timezone.utc)
        self.user_ids: list[uuid.UUID] = []
        self.artist_ids: list[uuid.UUID] = []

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
                {"id": user_id, "n": f"lvc-{tag}", "e": f"lvc-{tag}@example.test"},
            )
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                    "session_key_ciphertext, session_key_key_version, status) "
                    "VALUES (:u, :n, :k, :c, 1, 'linked')"
                ),
                {"u": user_id, "n": f"Lvc{tag}", "k": f"lvc{tag}", "c": b"\x01sk"},
            )
            await connection.execute(
                text("INSERT INTO lastfm_loved_sync (user_id) VALUES (:u)"), {"u": user_id}
            )
        self.user_ids.append(user_id)
        return user_id

    async def item(self, user_id: uuid.UUID, title: str = "song", **columns) -> LovedItem:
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

    async def row(self, item: LovedItem) -> dict:
        async with self.owner.connect() as connection:
            result = await connection.execute(
                text("SELECT * FROM lastfm_loved_item WHERE user_id = :u AND title_key = :t"),
                {"u": item.user_id, "t": item.title_key},
            )
            return dict(result.mappings().one())

    async def last_resolution_at(self, user_id: uuid.UUID) -> datetime | None:
        async with self.owner.connect() as connection:
            return (
                await connection.execute(
                    text("SELECT last_resolution_at FROM lastfm_loved_sync WHERE user_id = :u"), {"u": user_id}
                )
            ).scalar()

    async def case_rows(self, source_reference: str) -> list[dict]:
        async with self.owner.connect() as connection:
            result = await connection.execute(
                text("SELECT * FROM match_resolution WHERE source_reference = :s"), {"s": source_reference}
            )
            return [dict(row) for row in result.mappings()]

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

    async def resolved_case(self, user_id: uuid.UUID, source_reference: str, track_id: uuid.UUID) -> uuid.UUID:
        case_id = uuid.uuid4()
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO match_resolution (id, target_title, target_artists, source_reference, "
                    "request_kind, requested_by_user_id, state, track_id) "
                    "VALUES (:id, 'song', '[]'::jsonb, :s, 'import', :u, 'resolved_auto', :t)"
                ),
                {"id": case_id, "s": source_reference, "u": user_id, "t": track_id},
            )
        return case_id


@pytest.fixture
async def h(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    app = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    async with owner.begin() as connection:
        await connection.execute(text("TRUNCATE lastfm_loved_item, lastfm_loved_sync"))
        # La referencia no lleva usuario: restos de una corrida anterior abortada la ocuparian.
        await connection.execute(
            text("DELETE FROM match_resolution WHERE source_reference LIKE 'lastfm:loved:v1:artist:%'")
        )
    harness = Harness(owner, LovedItemStore(app), LovedCaseStore(app))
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


# 1. LovedCaseStore: open_case / find_open_case -----------------------------------------------------


async def test_open_case_crea_el_expediente_y_apunta_el_item(h: Harness) -> None:
    user = await h.user()
    item = await h.item(user)
    opened = await h.cases.open_case(item, duration_s=215)
    assert opened is not None
    assert opened.created is True
    assert opened.state == "queued"
    rows = await h.case_rows(loved_source_reference(item))
    assert len(rows) == 1
    case = rows[0]
    assert case["id"] == opened.case_id
    assert case["request_kind"] == "loved_sync"
    assert case["requested_by_user_id"] == user
    assert case["state"] == "queued"
    assert case["target_duration_s"] == 215
    assert case["target_title"] == "song"
    assert case["target_artists"] == ["Artist Name"]
    assert (await h.row(item))["resolution_id"] == opened.case_id


async def test_open_case_dos_veces_reutiliza_el_mismo_expediente(h: Harness) -> None:
    user = await h.user()
    item = await h.item(user)
    first = await h.cases.open_case(item)
    second = await h.cases.open_case(item)
    assert first is not None and second is not None
    assert second.case_id == first.case_id
    assert second.created is False
    assert len(await h.case_rows(loved_source_reference(item))) == 1


async def test_open_case_con_item_no_pendiente_devuelve_none_y_no_crea_nada(h: Harness) -> None:
    user = await h.user()
    item = await h.item(user)
    async with h.owner.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_loved_item SET resolution_state = 'no_match' WHERE user_id = :u"), {"u": user}
        )
    assert await h.cases.open_case(item) is None
    assert await h.case_rows(loved_source_reference(item)) == []
    assert (await h.row(item))["resolution_id"] is None


async def test_find_open_case_lo_encuentra_y_no_ve_el_de_otro_usuario(h: Harness) -> None:
    user_a = await h.user()
    user_b = await h.user()
    item_a = await h.item(user_a)
    item_b = await h.item(user_b)
    assert await h.cases.find_open_case(item_a) is None
    opened = await h.cases.open_case(item_a)
    assert opened is not None
    found = await h.cases.find_open_case(item_a)
    assert found is not None and found.case_id == opened.case_id and found.created is False
    # Misma clave, otro usuario: el expediente de A no es de B.
    assert loved_source_reference(item_a) == loved_source_reference(item_b)
    assert await h.cases.find_open_case(item_b) is None
    opened_b = await h.cases.open_case(item_b)
    assert opened_b is not None
    assert opened_b.created is True
    assert opened_b.case_id != opened.case_id


# 2. LovedItemStore.settle --------------------------------------------------------------------------


async def test_wait_con_duracion_fija_la_marca_una_sola_vez(h: Harness) -> None:
    user = await h.user()
    item = await h.item(user)
    until = h.now + timedelta(hours=1)
    wait = LovedOutcome(LovedOutcomeKind.WAIT, until=until, awaiting_duration=True)
    assert await h.items.settle(item, wait, now=h.now, jitter=JITTER) is True
    first = await h.row(item)
    assert first["awaiting_duration_since"] is not None
    assert first["not_before"] == until
    assert first["resolution_state"] == "pending_resolution"
    assert await h.items.settle(item, wait, now=h.now, jitter=JITTER) is True
    assert (await h.row(item))["awaiting_duration_since"] == first["awaiting_duration_since"]


async def test_needs_pick_con_caso_real_limpia_la_espera_y_estampa_el_intento(h: Harness) -> None:
    user = await h.user()
    item = await h.item(
        user,
        awaiting_duration_since=h.now - timedelta(hours=2),
        not_before=h.now + timedelta(hours=1),
        transient_failures=3,
    )
    opened = await h.cases.open_case(item)
    assert opened is not None
    assert await h.last_resolution_at(user) is None
    outcome = LovedOutcome(LovedOutcomeKind.NEEDS_PICK, resolution_id=opened.case_id)
    assert await h.items.settle(item, outcome, now=h.now, jitter=JITTER) is True
    row = await h.row(item)
    assert row["resolution_state"] == "needs_pick"
    assert row["resolution_id"] == opened.case_id
    assert row["awaiting_duration_since"] is None
    assert row["not_before"] is None
    assert row["transient_failures"] == 0
    assert await h.last_resolution_at(user) is not None


async def test_transient_cinco_veces_acaba_en_failed(h: Harness) -> None:
    user = await h.user()
    item = await h.item(user)
    transient = LovedOutcome(LovedOutcomeKind.TRANSIENT)
    for expected in (1, 2, 3, 4):
        assert await h.items.settle(item, transient, now=h.now, jitter=JITTER) is True
        row = await h.row(item)
        assert row["resolution_state"] == "pending_resolution"
        assert row["transient_failures"] == expected
        assert row["not_before"] is not None
    assert await h.items.settle(item, transient, now=h.now, jitter=JITTER) is True
    row = await h.row(item)
    assert row["resolution_state"] == "failed"
    assert row["not_before"] is None
    assert row["transient_failures"] == 0
    # Ya no esta pendiente: otro settle no pisa nada.
    assert await h.items.settle(item, transient, now=h.now, jitter=JITTER) is False


async def test_resolved_con_pista_real(h: Harness) -> None:
    user = await h.user()
    track_id = await h.track()
    item = await h.item(user, awaiting_duration_since=h.now - timedelta(hours=1))
    opened = await h.cases.open_case(item)
    assert opened is not None
    outcome = LovedOutcome(LovedOutcomeKind.RESOLVED, track_id=track_id, resolution_id=opened.case_id, own_case=True)
    assert await h.items.settle(item, outcome, now=h.now, jitter=JITTER) is True
    row = await h.row(item)
    assert row["resolution_state"] == "resolved"
    assert row["track_id"] == track_id
    assert row["resolution_id"] == opened.case_id
    assert row["awaiting_duration_since"] is None
    assert await h.last_resolution_at(user) is not None


async def test_resolved_sin_caso_propio_deja_resolution_id_nulo(h: Harness) -> None:
    user = await h.user()
    track_id = await h.track()
    item = await h.item(user)
    outcome = LovedOutcome(LovedOutcomeKind.RESOLVED, track_id=track_id, resolution_id=uuid.uuid4(), own_case=False)
    assert await h.items.settle(item, outcome, now=h.now, jitter=JITTER) is True
    row = await h.row(item)
    assert row["resolution_state"] == "resolved"
    assert row["track_id"] == track_id
    assert row["resolution_id"] is None


async def test_no_budget_no_cambia_nada(h: Harness) -> None:
    user = await h.user()
    item = await h.item(user, transient_failures=2)
    before = await h.row(item)
    assert await h.items.settle(item, LovedOutcome(LovedOutcomeKind.NO_BUDGET), now=h.now, jitter=JITTER) is False
    assert await h.row(item) == before
    assert await h.last_resolution_at(user) is None


# 3. expire_with_mapping ----------------------------------------------------------------------------


async def test_expire_with_mapping_caduca_el_propio_y_la_segunda_vez_devuelve_false(h: Harness) -> None:
    user = await h.user()
    other = await h.user()
    item = await h.item(user)
    source_reference = loved_source_reference(item)
    track_id = await h.track()
    mapped_id = await h.resolved_case(other, source_reference, track_id)
    own = await h.cases.open_case(item)
    assert own is not None
    hit = FreeHit(track_id, "mapping", mapped_resolution_id=mapped_id)
    assert await h.cases.expire_with_mapping(item, own.case_id, hit) is True
    states = {row["id"]: row["state"] for row in await h.case_rows(source_reference)}
    assert states[own.case_id] == "expired"
    assert states[mapped_id] == "resolved_auto"
    assert await h.cases.find_open_case(item) is None
    assert await h.cases.expire_with_mapping(item, own.case_id, hit) is False


# 4. expire_own_case y caducidad con fallo transitorio (R29/R30/R31) --------------------------------


async def _poner_en_fallo_transitorio(h: Harness, case_id: uuid.UUID) -> None:
    async with h.owner.begin() as connection:
        await connection.execute(
            text("UPDATE match_resolution SET state = 'transient_failure', failure_kind = 'TimeoutError' WHERE id = :id"),
            {"id": case_id},
        )


async def _fila_del_caso(h: Harness, source_reference: str, case_id: uuid.UUID) -> dict:
    return {row["id"]: row for row in await h.case_rows(source_reference)}[case_id]


async def test_expire_own_case_caduca_un_caso_en_fallo_transitorio_y_limpia_failure_kind(h: Harness) -> None:
    user = await h.user()
    item = await h.item(user)
    opened = await h.cases.open_case(item)
    assert opened is not None
    await _poner_en_fallo_transitorio(h, opened.case_id)
    assert await h.cases.expire_own_case(item, opened.case_id) is True
    row = await _fila_del_caso(h, loved_source_reference(item), opened.case_id)
    assert row["state"] == "expired"
    assert row["failure_kind"] is None


async def test_expire_with_mapping_caduca_un_propio_en_fallo_transitorio_y_deja_intacto_el_mapeado(h: Harness) -> None:
    user = await h.user()
    other = await h.user()
    item = await h.item(user)
    source_reference = loved_source_reference(item)
    track_id = await h.track()
    mapped_id = await h.resolved_case(other, source_reference, track_id)
    own = await h.cases.open_case(item)
    assert own is not None
    await _poner_en_fallo_transitorio(h, own.case_id)
    hit = FreeHit(track_id, "mapping", mapped_resolution_id=mapped_id)
    assert await h.cases.expire_with_mapping(item, own.case_id, hit) is True
    own_row = await _fila_del_caso(h, source_reference, own.case_id)
    assert own_row["state"] == "expired"
    assert own_row["failure_kind"] is None
    mapped_row = await _fila_del_caso(h, source_reference, mapped_id)
    assert mapped_row["state"] == "resolved_auto"
    assert mapped_row["track_id"] == track_id


async def test_expire_own_case_caduca_un_caso_en_cola(h: Harness) -> None:
    user = await h.user()
    item = await h.item(user)
    opened = await h.cases.open_case(item)
    assert opened is not None
    row = await _fila_del_caso(h, loved_source_reference(item), opened.case_id)
    assert row["state"] == "queued"
    assert await h.cases.expire_own_case(item, opened.case_id) is True
    assert (await _fila_del_caso(h, loved_source_reference(item), opened.case_id))["state"] == "expired"
    assert await h.cases.expire_own_case(item, opened.case_id) is False


async def test_caducar_con_el_case_id_de_otro_usuario_devuelve_false_y_no_lo_toca(h: Harness) -> None:
    user = await h.user()
    other = await h.user()
    item = await h.item(user)
    other_item = await h.item(other)
    source_reference = loved_source_reference(item)
    assert source_reference == loved_source_reference(other_item)
    other_case = await h.cases.open_case(other_item)
    assert other_case is not None
    track_id = await h.track()
    mapped_id = await h.resolved_case(other, "lastfm:loved:v1:artist:otro", track_id)
    hit = FreeHit(track_id, "mapping", mapped_resolution_id=mapped_id)
    assert await h.cases.expire_own_case(item, other_case.case_id) is False
    assert await h.cases.expire_with_mapping(item, other_case.case_id, hit) is False
    assert (await _fila_del_caso(h, source_reference, other_case.case_id))["state"] == "queued"


# 5. R34: caso propio en needs_choice ----------------------------------------------------------------


async def _poner_en_needs_choice(h: Harness, case_id: uuid.UUID) -> None:
    async with h.owner.begin() as connection:
        await connection.execute(
            text("UPDATE match_resolution SET state = 'needs_choice', failure_kind = NULL WHERE id = :id"),
            {"id": case_id},
        )


async def test_expire_with_mapping_caduca_un_propio_en_needs_choice_y_deja_intacto_el_mapeado(h: Harness) -> None:
    user = await h.user()
    other = await h.user()
    item = await h.item(user)
    source_reference = loved_source_reference(item)
    track_id = await h.track()
    mapped_id = await h.resolved_case(other, source_reference, track_id)
    own = await h.cases.open_case(item)
    assert own is not None
    await _poner_en_needs_choice(h, own.case_id)
    hit = FreeHit(track_id, "mapping", mapped_resolution_id=mapped_id)
    assert await h.cases.expire_with_mapping(item, own.case_id, hit) is True
    own_row = await _fila_del_caso(h, source_reference, own.case_id)
    assert own_row["state"] == "expired"
    assert own_row["failure_kind"] is None
    mapped_row = await _fila_del_caso(h, source_reference, mapped_id)
    assert mapped_row["state"] == "resolved_auto"
    assert mapped_row["track_id"] == track_id
    assert await h.cases.find_open_case(item) is None


async def test_expire_with_mapping_no_toca_un_needs_choice_de_otro_usuario(h: Harness) -> None:
    user = await h.user()
    other = await h.user()
    item = await h.item(user)
    other_item = await h.item(other)
    source_reference = loved_source_reference(item)
    other_case = await h.cases.open_case(other_item)
    assert other_case is not None
    await _poner_en_needs_choice(h, other_case.case_id)
    track_id = await h.track()
    mapped_id = await h.resolved_case(other, "lastfm:loved:v1:artist:otro", track_id)
    hit = FreeHit(track_id, "mapping", mapped_resolution_id=mapped_id)
    assert await h.cases.expire_with_mapping(item, other_case.case_id, hit) is False
    assert (await _fila_del_caso(h, source_reference, other_case.case_id))["state"] == "needs_choice"
