"""Duraciones por proveedor de `PostgresCandidateMemoryStore.durations`, contra PostgreSQL real.

El propietario siembra; la lectura corre con el motor del rol app. Cada caso lleva una clave propia.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.data.migrate import apply_migrations
from melora.personalization.candidate_memory import NoDuration, Seconds, Unqueried
from melora.personalization.candidate_memory_store import PostgresCandidateMemoryStore
from melora.platform.config import Settings

LASTFM = "lastfm"
LISTENBRAINZ = "listenbrainz"
FUTURE = "now() + interval '30 days'"
PAST = "now() - interval '1 day'"


class Seed:
    def __init__(self, owner) -> None:
        self.owner = owner
        self.keys: list[tuple[str, str]] = []

    def new_key(self) -> tuple[str, str]:
        tag = uuid.uuid4().hex
        key = (f"pd-art-{tag}", f"pd-tit-{tag}")
        self.keys.append(key)
        return key

    async def duration(
        self, key: tuple[str, str], provider: str, duration_s: int | None, expires: str = FUTURE
    ) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO graph_track_duration (provider, artist_key, title_key, normalizer_version, "
                    "duration_s, source, checked_at, expires_at) "
                    f"VALUES (:p, :a, :t, :v, :d, 'track_get_info', now(), {expires})"
                ),
                {"p": provider, "a": key[0], "t": key[1], "v": NORMALIZER_VERSION, "d": duration_s},
            )


@pytest.fixture
async def seed(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    app = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    seeded = Seed(owner)
    seeded.store = PostgresCandidateMemoryStore(app)
    try:
        yield seeded
    finally:
        async with owner.begin() as connection:
            await connection.execute(
                text("DELETE FROM graph_track_duration WHERE artist_key = ANY(:k)"),
                {"k": [k[0] for k in seeded.keys]},
            )
        await owner.dispose()
        await app.dispose()


async def test_preferred_provider_wins_when_both_have_a_duration(seed) -> None:
    key = seed.new_key()
    await seed.duration(key, LASTFM, 200)
    await seed.duration(key, LISTENBRAINZ, 300)

    got = await seed.store.durations(
        [key], readable=(LASTFM, LISTENBRAINZ), preferred={key: LISTENBRAINZ}
    )

    assert got[key] == Seconds(300)


async def test_other_provider_backs_up_a_preferred_one_without_duration(seed) -> None:
    key = seed.new_key()
    await seed.duration(key, LISTENBRAINZ, None)
    await seed.duration(key, LASTFM, 215)

    got = await seed.store.durations(
        [key], readable=(LASTFM, LISTENBRAINZ), preferred={key: LISTENBRAINZ}
    )

    assert got[key] == Seconds(215)


async def test_unreadable_lastfm_row_is_never_returned(seed) -> None:
    key = seed.new_key()
    await seed.duration(key, LASTFM, 200)

    got = await seed.store.durations([key], readable=(LISTENBRAINZ,))

    assert got[key] == Unqueried()


async def test_unreadable_lastfm_no_duration_row_does_not_become_no_duration(seed) -> None:
    key = seed.new_key()
    await seed.duration(key, LASTFM, None)

    got = await seed.store.durations([key], readable=(LISTENBRAINZ,))

    assert got[key] == Unqueried()


async def test_listenbrainz_stored_row_is_read_regardless_of_its_health(seed) -> None:
    key = seed.new_key()
    await seed.duration(key, LISTENBRAINZ, 187)
    await seed.duration(key, LASTFM, 999)

    got = await seed.store.durations([key], readable=(LISTENBRAINZ,))

    assert got[key] == Seconds(187)


async def test_expired_row_is_unqueried(seed) -> None:
    key = seed.new_key()
    await seed.duration(key, LISTENBRAINZ, 187, expires=PAST)

    got = await seed.store.durations([key], readable=(LASTFM, LISTENBRAINZ))

    assert got[key] == Unqueried()


async def test_no_duration_row_that_is_current_is_no_duration(seed) -> None:
    key = seed.new_key()
    await seed.duration(key, LISTENBRAINZ, None)

    got = await seed.store.durations([key], readable=(LASTFM, LISTENBRAINZ))

    assert got[key] == NoDuration()
