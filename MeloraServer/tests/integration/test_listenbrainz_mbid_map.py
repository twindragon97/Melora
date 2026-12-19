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
from melora.listenbrainz.mbid_map import _reset_changed_rows, request_artist_rows, resolve_mbids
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

    async def request(self, names: dict[str, str]) -> int:
        async with self.worker.begin() as connection:
            return await request_artist_rows(connection, names)

    async def read_done(self, key: str) -> None:
        """Simula que el lector respondió: estados, plazos y una fila hija de cada tipo."""
        await self.run(
            "UPDATE graph_artist SET similar_status = 'ok', similar_next_due_at = now() + interval '1 day', "
            "tags_status = 'ok', tags_next_due_at = now() + interval '1 day', "
            "top_tracks_status = 'ok', top_tracks_next_due_at = now() + interval '1 day' "
            "WHERE provider = 'listenbrainz' AND artist_key = :k",
            k=key,
        )
        await self.run(
            "INSERT INTO graph_similar_artist (provider, artist_key, similar_key, similar_name, match, "
            "similar_external_id) VALUES ('listenbrainz', :k, :s, :s, 0.5, :m)",
            k=key,
            s=self.key("hijo"),
            m=new_mbid(),
        )
        await self.run(
            "INSERT INTO graph_artist_tag (provider, artist_key, tag_key, tag_name, weight) "
            "VALUES ('listenbrainz', :k, 'rock', 'rock', 3)",
            k=key,
        )
        await self.run(
            "INSERT INTO graph_artist_top_track (provider, artist_key, title_key, title, rank) "
            "VALUES ('listenbrainz', :k, 'cancion', 'cancion', 1)",
            k=key,
        )

    async def row(self, key: str) -> tuple[object, ...]:
        async with self.owner.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT external_id, similar_status, tags_status, top_tracks_status, similar_next_due_at "
                    "FROM graph_artist WHERE provider = 'listenbrainz' AND artist_key = :k"
                ),
                {"k": key},
            )
            return tuple(result.one())

    async def children(self, key: str) -> tuple[int, int, int]:
        counts = []
        async with self.owner.connect() as connection:
            for table in ("graph_similar_artist", "graph_artist_tag", "graph_artist_top_track"):
                result = await connection.execute(
                    text(f"SELECT count(*) FROM {table} WHERE provider = 'listenbrainz' AND artist_key = :k"),
                    {"k": key},
                )
                counts.append(result.scalar_one())
        return counts[0], counts[1], counts[2]

    async def durations(self, key: str) -> list[str]:
        async with self.owner.connect() as connection:
            result = await connection.execute(
                text("SELECT provider FROM graph_track_duration WHERE artist_key = :k ORDER BY provider"), {"k": key}
            )
            return [row[0] for row in result]

    async def clean(self) -> None:
        pattern = f"% {self.tag}"
        await self.run("DELETE FROM graph_track_duration WHERE artist_key LIKE :p", p=pattern)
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


async def test_lo_guardado_es_una_fuente_mas_y_un_choque_no_resuelve(h: Harness) -> None:
    key = h.key("propio")
    await h.own(key, new_mbid())
    await h.neighbour("padre", key, new_mbid())
    await h.catalog(f"propio {h.tag}", new_mbid())

    assert await h.resolve([key]) == {}


async def test_lo_guardado_sin_choque_sigue_resolviendo(h: Harness) -> None:
    mbid = new_mbid()
    key = h.key("guardado")
    await h.own(key, mbid)
    await h.neighbour("padre", key, mbid)

    assert await h.resolve([key]) == {key: mbid}


async def test_vecino_primero_y_catalogo_despues_retira_la_fila_y_sus_hijas(h: Harness) -> None:
    key = h.key("nirvana")
    await h.neighbour("padre", key, new_mbid())
    assert await h.request({key: key}) == 1
    await h.read_done(key)
    assert await h.children(key) == (1, 1, 1)

    await h.catalog(f"nirvana {h.tag}", new_mbid())

    assert await h.request({key: key}) == 0
    assert await h.row(key) == (None, None, None, None, None)
    assert await h.children(key) == (0, 0, 0)
    assert await h.request({key: key}) == 0
    assert await h.row(key) == (None, None, None, None, None)


async def test_retirar_una_fila_borra_las_duraciones_de_listenbrainz_de_la_clave_y_no_las_de_lastfm(
    h: Harness,
) -> None:
    key = h.key("duraciones")
    await h.neighbour("padre", key, new_mbid())
    await h.request({key: key})
    for provider, source in (("listenbrainz", "top_recordings"), ("lastfm", "track_get_info")):
        await h.run(
            "INSERT INTO graph_track_duration (provider, artist_key, title_key, normalizer_version, duration_s, "
            "source, checked_at, expires_at) VALUES (:p, :k, 'cancion', 1, 200, :s, now(), now() + interval '1 day')",
            p=provider,
            k=key,
            s=source,
        )

    await h.catalog(f"duraciones {h.tag}", new_mbid())
    await h.request({key: key})

    assert await h.durations(key) == ["lastfm"]


async def test_al_cambiar_el_mbid_sobreviven_las_duraciones_del_lector_de_etiquetas(h: Harness) -> None:
    key = h.key("etiquetas")
    await h.neighbour("padre", key, new_mbid())
    await h.request({key: key})
    for title, source in (
        ("de top", "top_recordings"),
        ("de metadatos", "recording_metadata"),
        ("de musicbrainz", "musicbrainz_recording"),
    ):
        await h.run(
            "INSERT INTO graph_track_duration (provider, artist_key, title_key, normalizer_version, duration_s, "
            "source, checked_at, expires_at) VALUES ('listenbrainz', :k, :t, 1, 200, :s, now(), "
            "now() + interval '1 day')",
            k=key,
            t=title,
            s=source,
        )

    await h.catalog(f"etiquetas {h.tag}", new_mbid())
    await h.request({key: key})

    async with h.owner.connect() as connection:
        remaining = (
            await connection.execute(
                text("SELECT source FROM graph_track_duration WHERE artist_key = :k ORDER BY source"), {"k": key}
            )
        ).scalars().all()
    assert remaining == ["musicbrainz_recording", "recording_metadata"]


async def test_dos_llamadas_que_deciden_el_mismo_reinicio_no_borran_lo_que_el_lector_escribio_entre_medias(
    h: Harness,
) -> None:
    key = h.key("carrera")
    await h.own(key, new_mbid())
    new = new_mbid()
    await h.neighbour("padre", key, new)
    await h.read_done(key)
    stale_decision = ({key: new}, {key: (await h.row(key))[0]})
    async with h.worker.begin() as connection:
        await _reset_changed_rows(connection, *stale_decision)
    await h.read_done(key)  # el lector responde con el MBID nuevo
    assert await h.children(key) == (1, 1, 1)

    async with h.worker.begin() as connection:
        await _reset_changed_rows(connection, *stale_decision)  # decide con la lectura vieja: A -> B otra vez

    assert (await h.row(key))[:4] == (new, "ok", "ok", "ok")
    assert await h.children(key) == (1, 1, 1)


async def test_un_cambio_de_mbid_converge_en_dos_pasos_retirar_y_rellenar(h: Harness) -> None:
    old, new = new_mbid(), new_mbid()
    key = h.key("dos pasos")
    await h.own(key, old)
    await h.neighbour("padre", key, new)
    await h.read_done(key)

    assert await h.request({key: key}) == 0  # el guardado y el vecino chocan: se retira
    assert (await h.row(key))[0] is None

    assert await h.request({key: key}) == 1  # con el vecino como única fuente, se rellena
    assert (await h.row(key))[0] == new
    assert await h.children(key) == (0, 0, 0)


async def test_una_fila_retirada_vuelve_a_pendiente_si_el_conflicto_desaparece(h: Harness) -> None:
    mbid = new_mbid()
    key = h.key("vuelve")
    await h.neighbour("padre", key, mbid)
    await h.request({key: key})
    await h.catalog(f"vuelve {h.tag}", new_mbid())
    await h.request({key: key})
    assert (await h.row(key))[0] is None
    await h.run("DELETE FROM artist_provider_ref WHERE artist_id = :a", a=h.artist_ids[0])

    assert await h.request({key: key}) == 1
    assert (await h.row(key))[0] == mbid


async def test_el_mismo_mbid_en_todas_las_fuentes_no_reescribe_nada(h: Harness) -> None:
    mbid = new_mbid()
    key = h.key("estable")
    await h.neighbour("padre", key, mbid)
    await h.catalog(f"estable {h.tag}", mbid)
    assert await h.request({key: key}) == 1
    await h.read_done(key)
    before = await h.row(key)

    assert await h.request({key: key}) == 1

    assert await h.row(key) == before
    assert before[0] == mbid
    assert before[1] == "ok"
    assert await h.children(key) == (1, 1, 1)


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
