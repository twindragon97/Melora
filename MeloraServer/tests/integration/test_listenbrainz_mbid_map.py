"""Del nombre al MBID con las tres fuentes en base real y con el rol del worker.

Las filas de cada prueba llevan una etiqueta propia y se retiran al terminar: las tablas del grafo y el catálogo
son compartidos.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.normalization import normalize_name
from melora.data.migrate import apply_migrations
from melora.listenbrainz.mbid_map import resolve_mbids
from melora.platform.config import Settings


def new_mbid() -> str:
    return str(uuid.uuid4())


class Harness:
    def __init__(self, owner, worker) -> None:
        self.owner = owner
        self.worker = worker
        self.tag = uuid.uuid4().hex[:8]
        self.artist_ids: list[uuid.UUID] = []

    def key(self, label: str) -> str:
        return normalize_name(f"{label} {self.tag}")

    async def run(self, sql: str, **params: object) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(text(sql), params)

    async def own(self, key: str, mbid: str) -> None:
        await self.run(
            "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, external_id) "
            "VALUES ('listenbrainz', :k, :k, 1, :e)",
            k=key,
            e=mbid,
        )

    async def neighbour(self, parent_label: str, similar_key: str, mbid: str | None) -> None:
        parent = self.key(parent_label)
        await self.run(
            "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version) "
            "VALUES ('listenbrainz', :p, :p, 1) ON CONFLICT (provider, artist_key) DO NOTHING",
            p=parent,
        )
        await self.run(
            "INSERT INTO graph_similar_artist (provider, artist_key, similar_key, similar_name, match, "
            "similar_external_id) VALUES ('listenbrainz', :p, :s, :s, 0.5, :m)",
            p=parent,
            s=similar_key,
            m=mbid,
        )

    async def catalog(self, name: str, mbid: str) -> None:
        artist_id = uuid.uuid4()
        await self.run(
            "INSERT INTO artist (id, name, name_normalized, disambiguation, normalizer_version, created_at) "
            "VALUES (:id, :n, :nn, NULL, 1, now())",
            id=artist_id,
            n=name,
            nn=normalize_name(name),
        )
        self.artist_ids.append(artist_id)
        await self.run(
            "INSERT INTO artist_provider_ref (artist_id, provider, external_id, confidence) "
            "VALUES (:a, 'musicbrainz', :m, 'provider_declared')",
            a=artist_id,
            m=mbid,
        )

    async def resolve(self, keys: list[str]) -> dict[str, str]:
        async with self.worker.connect() as connection:
            return await resolve_mbids(connection, keys)

    async def clean(self) -> None:
        pattern = f"% {self.tag}"
        await self.run(
            "DELETE FROM graph_similar_artist WHERE provider = 'listenbrainz' AND artist_key LIKE :p", p=pattern
        )
        await self.run("DELETE FROM graph_artist WHERE provider = 'listenbrainz' AND artist_key LIKE :p", p=pattern)
        for artist_id in self.artist_ids:
            await self.run("DELETE FROM artist_provider_ref WHERE artist_id = :a", a=artist_id)
            await self.run("DELETE FROM artist WHERE id = :a", a=artist_id)


@pytest.fixture
async def h(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    worker = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    harness = Harness(owner, worker)
    try:
        yield harness
    finally:
        await harness.clean()
        await owner.dispose()
        await worker.dispose()


async def test_la_fuente_propia_gana_a_vecinos_y_catalogo(h: Harness) -> None:
    own, other = new_mbid(), new_mbid()
    key = h.key("propio")
    await h.own(key, own)
    await h.neighbour("padre", key, other)
    await h.catalog(f"propio {h.tag}", new_mbid())

    assert await h.resolve([key]) == {key: own}


async def test_un_vecino_aporta_el_mbid_de_una_clave_sin_otra_fuente(h: Harness) -> None:
    mbid = new_mbid()
    key = h.key("vecino")
    await h.neighbour("padre", key, mbid)
    await h.neighbour("otro padre", key, mbid)

    assert await h.resolve([key]) == {key: mbid}


async def test_vecino_y_catalogo_con_el_mismo_mbid_valen(h: Harness) -> None:
    mbid = new_mbid()
    key = h.key("coincide")
    await h.neighbour("padre", key, mbid)
    await h.catalog(f"coincide {h.tag}", mbid)

    assert await h.resolve([key]) == {key: mbid}


async def test_un_vecino_distinto_del_catalogo_es_un_homonimo_y_no_resuelve(h: Harness) -> None:
    key = h.key("homonimo")
    await h.neighbour("padre", key, new_mbid())
    await h.catalog(f"homonimo {h.tag}", new_mbid())

    assert await h.resolve([key]) == {}


async def test_dos_vecinos_con_mbid_distintos_no_resuelven(h: Harness) -> None:
    key = h.key("dos vecinos")
    await h.neighbour("padre uno", key, new_mbid())
    await h.neighbour("padre dos", key, new_mbid())

    assert await h.resolve([key]) == {}


async def test_solo_catalogo_y_sin_nada_en_un_mismo_lote(h: Harness) -> None:
    mbid = new_mbid()
    only_catalog = h.key("solo catalogo")
    nothing = h.key("nada")
    null_neighbour = h.key("vecino sin mbid")
    await h.catalog(f"solo catalogo {h.tag}", mbid)
    await h.neighbour("padre", null_neighbour, None)

    assert await h.resolve([only_catalog, nothing, null_neighbour]) == {only_catalog: mbid}
