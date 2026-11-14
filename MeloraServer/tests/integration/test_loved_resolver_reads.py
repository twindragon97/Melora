"""Lecturas del resolvedor de loved con el rol `melora_app` (M22b I-S4b-2).

Cubre `PostgresCandidateMemoryStore.durations` y `LovedFreeStages.find` contra PostgreSQL real. El
propietario siembra; las lecturas corren con el motor del rol app, que es lo que prueba los GRANT de la 0049.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.data.migrate import apply_migrations
from melora.lastfm.loved_free_stages import LovedFreeStages, loved_source_reference
from melora.lastfm.loved_item_store import LovedItem
from melora.personalization.candidate_memory import NoDuration, Seconds, Unqueried
from melora.personalization.candidate_memory_store import PostgresCandidateMemoryStore
from melora.personalization.ytm_budget_store import ResolutionClass
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM


class Seed:
    def __init__(self, owner) -> None:
        self.owner = owner
        self.user_ids: list[uuid.UUID] = []
        self.artist_ids: list[uuid.UUID] = []
        self.keys: list[tuple[str, str]] = []

    def new_key(self) -> tuple[str, str]:
        tag = uuid.uuid4().hex
        key = (f"art-{tag}", f"tit-{tag}")
        self.keys.append(key)
        return key

    def item(self, key: tuple[str, str], user_id: uuid.UUID | None = None) -> LovedItem:
        return LovedItem(
            user_id or uuid.uuid4(), key[0], key[1], "Artist Name", "Title", None,
            NORMALIZER_VERSION, ResolutionClass.LOVED_BULK,
        )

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
                {"id": user_id, "n": f"lvr-{tag}", "e": f"lvr-{tag}@example.test"},
            )
        self.user_ids.append(user_id)
        return user_id

    async def track(self, key: tuple[str, str] | None = None, merged_into: uuid.UUID | None = None) -> uuid.UUID:
        """Con `key`, la pista casa por R2 (artista y título normalizados = la clave)."""
        artist_name, title = key if key else (f"x-{uuid.uuid4().hex}", f"x-{uuid.uuid4().hex}")
        artist_id, track_id = uuid.uuid4(), uuid.uuid4()
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
                    "VALUES (:id, 'Artist', :n, 1, now())"
                ),
                {"id": artist_id, "n": artist_name},
            )
            await connection.execute(
                text(
                    "INSERT INTO track (id, title, title_normalized, primary_artist_id, duration_ms_canonical, "
                    "version_type, explicitness, version_label, is_official_audio, variant_key, "
                    "normalizer_version, created_at) VALUES (:id, 'T', :t, :a, 200000, 'original', "
                    "'explicit', '', true, :v, 1, now())"
                ),
                {"id": track_id, "a": artist_id, "t": title, "v": f"v-{track_id.hex[:8]}"},
            )
            if merged_into is not None:
                await connection.execute(
                    text("UPDATE track SET merged_into_id = :m WHERE id = :id"),
                    {"m": merged_into, "id": track_id},
                )
        self.artist_ids.append(artist_id)
        return track_id

    async def memory(self, key: tuple[str, str], track_id: uuid.UUID) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO mix_candidate_resolution (artist_key, title_key, normalizer_version, outcome, "
                    "track_id, checked_at, expires_at) VALUES (:a, :t, :v, 'resolved', :track, now(), NULL)"
                ),
                {"a": key[0], "t": key[1], "v": NORMALIZER_VERSION, "track": track_id},
            )

    async def duration(
        self, key: tuple[str, str], duration_s: int | None, *, version: int = NORMALIZER_VERSION,
        expires: str = "now() + interval '30 days'",
    ) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_track_duration (artist_key, title_key, normalizer_version, duration_s, "
                    f"source, checked_at, expires_at) VALUES (:a, :t, :v, :d, 'track_get_info', now(), {expires})"
                ),
                {"a": key[0], "t": key[1], "v": version, "d": duration_s},
            )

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
async def seed(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    app = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    seeded = Seed(owner)
    seeded.app = app
    try:
        yield seeded
    finally:
        artist_keys = [k[0] for k in seeded.keys]
        async with owner.begin() as connection:
            await connection.execute(
                text("DELETE FROM lastfm_track_duration WHERE artist_key = ANY(:k)"), {"k": artist_keys}
            )
            await connection.execute(
                text("DELETE FROM mix_candidate_resolution WHERE artist_key = ANY(:k)"), {"k": artist_keys}
            )
            await connection.execute(
                text("DELETE FROM match_resolution WHERE requested_by_user_id = ANY(:ids)"),
                {"ids": seeded.user_ids},
            )
            await connection.execute(text("DELETE FROM app_user WHERE id = ANY(:ids)"), {"ids": seeded.user_ids})
            await connection.execute(
                text("DELETE FROM track WHERE primary_artist_id = ANY(:ids)"), {"ids": seeded.artist_ids}
            )
            await connection.execute(text("DELETE FROM artist WHERE id = ANY(:ids)"), {"ids": seeded.artist_ids})
        await owner.dispose()
        await app.dispose()


def stages(seed: Seed) -> LovedFreeStages:
    return LovedFreeStages(seed.app, PostgresCandidateMemoryStore(seed.app))


# 1. durations ---------------------------------------------------------------------------------------


async def test_durations_clasifica_las_cuatro_clases_en_una_llamada(seed: Seed) -> None:
    missing, valued, null, expired, other_version = (seed.new_key() for _ in range(5))
    await seed.duration(valued, 215)
    await seed.duration(null, None)
    await seed.duration(expired, 180, expires="now() - interval '1 day'")
    await seed.duration(other_version, 190, version=NORMALIZER_VERSION + 1)
    keys = [missing, valued, null, expired, other_version]

    result = await PostgresCandidateMemoryStore(seed.app).durations(keys)

    assert result == {
        missing: Unqueried(),
        valued: Seconds(215),
        null: NoDuration(),
        expired: Unqueried(),
        other_version: Unqueried(),
    }


# 2. find ---------------------------------------------------------------------------------------------


async def test_find_acierta_por_r0(seed: Seed) -> None:
    key = seed.new_key()
    track_id = await seed.track()
    await seed.memory(key, track_id)

    hit = await stages(seed).find(seed.item(key))

    assert hit is not None
    assert (hit.track_id, hit.via, hit.mapped_resolution_id) == (track_id, "r0", None)


async def test_find_acierta_por_r2_sin_memoria(seed: Seed) -> None:
    key = seed.new_key()
    track_id = await seed.track(key)

    hit = await stages(seed).find(seed.item(key))

    assert hit is not None
    assert (hit.track_id, hit.via) == (track_id, "r2")


async def test_find_acierta_por_mapeo_de_otro_usuario(seed: Seed) -> None:
    key = seed.new_key()
    other_user = await seed.user()
    track_id = await seed.track()
    item = seed.item(key)
    case_id = await seed.resolved_case(other_user, loved_source_reference(item), track_id)

    hit = await stages(seed).find(item)

    assert hit is not None
    assert (hit.track_id, hit.via, hit.mapped_resolution_id) == (track_id, "mapping", case_id)


async def test_find_sin_nada_devuelve_none(seed: Seed) -> None:
    assert await stages(seed).find(seed.item(seed.new_key())) is None


# 3. prioridad ----------------------------------------------------------------------------------------


async def test_r0_gana_a_r2(seed: Seed) -> None:
    key = seed.new_key()
    r2_track = await seed.track(key)
    r0_track = await seed.track()
    await seed.memory(key, r0_track)

    hit = await stages(seed).find(seed.item(key))

    assert hit is not None
    assert (hit.track_id, hit.via) == (r0_track, "r0")
    assert r0_track != r2_track


async def test_r0_hacia_pista_fusionada_acierta_por_r0_con_la_superviviente(seed: Seed) -> None:
    """M24d S4b-2: antes devolvia `None` (el filtro `IS NULL` la descartaba). Ahora A cuenta como B."""
    key = seed.new_key()
    survivor = await seed.track()
    merged = await seed.track(merged_into=survivor)
    await seed.memory(key, merged)

    hit = await stages(seed).find(seed.item(key))

    assert hit is not None
    assert (hit.track_id, hit.via) == (survivor, "r0")
