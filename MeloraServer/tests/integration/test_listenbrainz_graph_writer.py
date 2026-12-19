"""Escritor y reclamo del grafo de ListenBrainz contra PostgreSQL real, con el rol del worker.

El propietario siembra y lee; el worker ejecuta todo lo que prueba el escritor, así que los permisos de las
tablas quedan probados. Las tablas del grafo son compartidas: cada prueba parte de una base sin filas de
ListenBrainz y comprueba al terminar que las filas de Last.fm no cambiaron.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.normalization import normalize_name, normalize_title
from melora.data.migrate import apply_migrations
from melora.listenbrainz.graph_writer import (
    _CLAIM_SQL,
    LISTENBRAINZ_DEMAND_WINDOW,
    SIMILAR,
    SOURCE_MUSICBRAINZ_RECORDING,
    SOURCE_RECORDING_METADATA,
    SOURCE_TOP_RECORDINGS,
    TAGS,
    TOP_TRACKS,
    PostgresListenBrainzGraphStore,
    duration_row,
)
from melora.listenbrainz.state_store import PostgresListenBrainzStateStore
from melora.personalization.graph_provider_access import (
    ARTIST_TAGS,
    ARTIST_TOP_TRACKS,
    LISTENBRAINZ,
    SIMILAR_ARTISTS,
    GraphProviderAccess,
)
from melora.platform.config import Settings
from melora.platform.service_pacer import ServicePacer
from melora.providers.listenbrainz import (
    ArtistTag,
    ArtistTagsResult,
    ListenBrainzAdapter,
    ListenBrainzStatus,
    RecordingMetadata,
    SimilarArtist,
    SimilarArtistsResult,
    TopRecording,
    TopRecordingsResult,
)
from melora.worker.listenbrainz_reader import ListenBrainzArtistReader

LEASE = timedelta(hours=1)

_LISTENBRAINZ_TABLES_CHILDREN_FIRST = (
    "graph_similar_artist",
    "graph_artist_tag",
    "graph_artist_top_track",
    "graph_tag_track",
    "graph_track_duration",
    "graph_tag",
    "graph_artist",
)


def new_mbid() -> str:
    return str(uuid.uuid4())


class Harness:
    def __init__(self, owner, worker) -> None:
        self.owner = owner
        self.worker = worker
        self.store = PostgresListenBrainzGraphStore(worker)
        self.tag = uuid.uuid4().hex[:8]
        self.next_due = datetime.now(UTC) + timedelta(days=30)
        self.retry_due = datetime.now(UTC) + timedelta(days=1)

    async def run(self, sql: str, **params: object) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(text(sql), params)

    async def rows(self, sql: str, **params: object) -> list[tuple]:
        async with self.owner.connect() as connection:
            return [tuple(row) for row in (await connection.execute(text(sql), params)).all()]

    def key(self, label: str) -> str:
        return normalize_name(f"{label} {self.tag}")

    async def seed_artist(self, label: str, *, provider: str = "listenbrainz", mbid: str | None = "") -> tuple[str, str | None]:
        """Una fila pendiente. `mbid=""` genera uno; `None` la deja sin `external_id`."""
        external_id = new_mbid() if mbid == "" else mbid
        key = self.key(label)
        await self.run(
            "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, external_id) "
            "VALUES (:p, :k, :k, 1, :e)",
            p=provider,
            k=key,
            e=external_id,
        )
        return key, external_id

    async def artist_row(self, key: str) -> tuple:
        (row,) = await self.rows(
            "SELECT similar_status, similar_next_due_at, tags_status, tags_next_due_at, "
            "top_tracks_status, top_tracks_next_due_at FROM graph_artist "
            "WHERE provider = 'listenbrainz' AND artist_key = :k",
            k=key,
        )
        return row

    async def artist_leases(self, key: str) -> tuple:
        (row,) = await self.rows(
            "SELECT similar_claimed_until, tags_claimed_until, top_tracks_claimed_until FROM graph_artist "
            "WHERE provider = 'listenbrainz' AND artist_key = :k",
            k=key,
        )
        return row

    async def lastfm_fingerprint(self) -> list[str]:
        return [
            (
                await self.rows(
                    f"SELECT count(*), md5(coalesce(string_agg(t::text, '|' ORDER BY t::text), '')) "  # noqa: S608
                    f"FROM {table} t WHERE t.provider = 'lastfm'"
                )
            )[0]
            for table in _LISTENBRAINZ_TABLES_CHILDREN_FIRST
        ]

    async def wipe_listenbrainz(self) -> None:
        for table in _LISTENBRAINZ_TABLES_CHILDREN_FIRST:
            await self.run(f"DELETE FROM {table} WHERE provider = 'listenbrainz'")  # noqa: S608
        await self.run("DELETE FROM listenbrainz_instance_state")


@pytest.fixture
async def h(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    worker = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    harness = Harness(owner, worker)
    await harness.wipe_listenbrainz()
    # Una fila de Last.fm pendiente y con `external_id` que sortea antes que cualquier fila de la prueba:
    # si algún reclamo o escritura no filtrara por proveedor, la tocaría.
    lastfm_key = f"000lastfm {harness.tag}"
    await harness.run("DELETE FROM graph_artist WHERE provider = 'lastfm' AND artist_key = :k", k=lastfm_key)
    await harness.run(
        "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, external_id) "
        "VALUES ('lastfm', :k, :k, 1, :e)",
        k=lastfm_key,
        e=new_mbid(),
    )
    before = await harness.lastfm_fingerprint()
    try:
        yield harness
        assert await harness.lastfm_fingerprint() == before, "una fila de Last.fm cambió"
    finally:
        await harness.run("DELETE FROM graph_artist WHERE provider = 'lastfm' AND artist_key = :k", k=lastfm_key)
        await harness.wipe_listenbrainz()
        await owner.dispose()
        await worker.dispose()


# 1. Reclamo -----------------------------------------------------------------------------------------


async def test_el_reclamo_entrega_la_fila_una_vez_y_no_toma_filas_sin_external_id_ni_de_lastfm(h: Harness) -> None:
    key, mbid = await h.seed_artist("pendiente")
    await h.seed_artist("sin mbid", mbid=None)

    claim = await h.store.claim(SIMILAR, lease=LEASE)

    assert claim is not None
    assert (claim.artist_key, claim.mbid) == (key, mbid)
    assert await h.store.claim(SIMILAR, lease=LEASE) is None
    # El reclamo escribe el arrendamiento y deja intacto el plazo de refresco.
    assert (await h.artist_row(key))[1] is None
    similar_lease, tags_lease, top_lease = await h.artist_leases(key)
    assert similar_lease > datetime.now(UTC) + LEASE - timedelta(minutes=5)
    assert tags_lease is None and top_lease is None
    # Cada tipo lleva su propio arrendamiento: el de `similar` no consume `tags`.
    other = await h.store.claim(TAGS, lease=LEASE)
    assert other is not None
    assert other.artist_key == key
    assert (await h.artist_leases(key))[1] is not None
    assert (await h.artist_row(key))[3] is None


async def test_reclamar_una_fila_caducada_no_la_vuelve_legible(h: Harness) -> None:
    key, _ = await h.seed_artist("caducada")
    for column in ("similar", "tags", "top_tracks"):
        await h.run(
            f"UPDATE graph_artist SET {column}_next_due_at = now() - interval '70 days' "  # noqa: S608
            "WHERE provider = 'listenbrainz' AND artist_key = :k",
            k=key,
        )
    before = await h.artist_row(key)

    for kind in (SIMILAR, TAGS, TOP_TRACKS):
        assert await h.store.claim(kind, lease=LEASE) is not None

    assert await h.artist_row(key) == before
    (still_stale,) = await h.rows(
        "SELECT similar_next_due_at + interval '60 days' <= now() AND tags_next_due_at + interval '60 days' <= now() "
        "AND top_tracks_next_due_at + interval '60 days' <= now() FROM graph_artist "
        "WHERE provider = 'listenbrainz' AND artist_key = :k",
        k=key,
    )
    assert still_stale == (True,)


async def test_una_fila_reclamada_no_se_reclama_hasta_vencer_el_arrendamiento_y_guardar_lo_limpia(
    h: Harness,
) -> None:
    key, mbid = await h.seed_artist("arriendo")
    assert await h.store.claim(SIMILAR, lease=LEASE) is not None
    assert await h.store.claim(SIMILAR, lease=LEASE) is None

    await h.run(
        "UPDATE graph_artist SET similar_claimed_until = now() - interval '1 minute' "
        "WHERE provider = 'listenbrainz' AND artist_key = :k",
        k=key,
    )
    again = await h.store.claim(SIMILAR, lease=LEASE)
    assert again is not None and again.artist_key == key

    assert await h.store.record_similar(key, "ok", [], mbid=mbid, next_due_at=h.next_due, retry_due_at=h.retry_due)
    assert (await h.artist_leases(key))[0] is None
    assert (await h.artist_row(key))[1] == h.next_due


async def test_el_reclamo_no_toma_filas_sin_demanda_reciente(h: Harness) -> None:
    stale_key, _ = await h.seed_artist("olvidada")
    await h.run(
        "UPDATE graph_artist SET last_used_at = now() - interval '46 days' "
        "WHERE provider = 'listenbrainz' AND artist_key = :k",
        k=stale_key,
    )
    for kind in (SIMILAR, TAGS, TOP_TRACKS):
        assert await h.store.claim(kind, lease=LEASE) is None

    await h.run(
        "UPDATE graph_artist SET last_used_at = now() - interval '44 days' "
        "WHERE provider = 'listenbrainz' AND artist_key = :k",
        k=stale_key,
    )
    claim = await h.store.claim(SIMILAR, lease=LEASE)
    assert claim is not None and claim.artist_key == stale_key


async def test_el_reclamo_ordena_por_plazo_y_a_igualdad_por_uso_reciente(h: Harness) -> None:
    pending_old, _ = await h.seed_artist("a pendiente poco usada")
    pending_new, _ = await h.seed_artist("z pendiente muy usada")
    due_key, _ = await h.seed_artist("m vencida")
    await h.run(
        "UPDATE graph_artist SET last_used_at = now() - interval '20 days' "
        "WHERE provider = 'listenbrainz' AND artist_key = :k",
        k=pending_old,
    )
    await h.run(
        "UPDATE graph_artist SET similar_next_due_at = now() - interval '1 day', last_used_at = now() "
        "WHERE provider = 'listenbrainz' AND artist_key = :k",
        k=due_key,
    )

    order = [(await h.store.claim(SIMILAR, lease=LEASE)).artist_key for _ in range(3)]  # type: ignore[union-attr]

    # Las pendientes (sin plazo) van antes que la vencida; entre ellas, la usada más recientemente.
    assert order == [pending_new, pending_old, due_key]


async def test_el_reclamo_ignora_las_filas_de_lastfm(h: Harness) -> None:
    # La fila de Last.fm sembrada por el fixture está pendiente, con `external_id` y sortea la primera.
    for kind in (SIMILAR, TAGS, TOP_TRACKS):
        assert await h.store.claim(kind, lease=LEASE) is None


async def test_un_reclamo_no_espera_ni_repite_la_fila_que_otro_tiene_bloqueada(h: Harness) -> None:
    first_key, _ = await h.seed_artist("aaa")
    second_key, _ = await h.seed_artist("bbb")
    # Mismo uso: decide la clave.
    await h.run("UPDATE graph_artist SET last_used_at = now() WHERE provider = 'listenbrainz'")

    async with h.worker.connect() as holder:
        held = (
            await holder.execute(
                _CLAIM_SQL[SIMILAR],
                {"lease_seconds": 3600.0, "demand_seconds": LISTENBRAINZ_DEMAND_WINDOW.total_seconds()},
            )
        ).first()
        assert held is not None
        assert held[0] == first_key
        # Con la primera fila bloqueada y sin confirmar, el segundo reclamo salta a la siguiente.
        second = await asyncio.wait_for(h.store.claim(SIMILAR, lease=LEASE), timeout=5)
        await holder.rollback()

    assert second is not None
    assert second.artist_key == second_key


# 2. Escritor por artista ------------------------------------------------------------------------------


async def test_record_similar_escribe_hijas_sin_filas_de_vecinos_y_el_segundo_las_sustituye(h: Harness) -> None:
    key, mbid = await h.seed_artist("origen")
    first = [SimilarArtist(new_mbid(), f"Vecino uno {h.tag}", 1.0), SimilarArtist(new_mbid(), f"Vecino dos {h.tag}", 0.5)]
    neighbour_mbid = first[0].mbid

    assert await h.store.record_similar(key, "ok", first, mbid=mbid, next_due_at=h.next_due, retry_due_at=h.retry_due)

    children = await h.rows(
        "SELECT similar_key, similar_external_id FROM graph_similar_artist "
        "WHERE provider = 'listenbrainz' AND artist_key = :k ORDER BY similar_key",
        k=key,
    )
    assert children == sorted([(h.key("Vecino uno"), neighbour_mbid), (h.key("Vecino dos"), first[1].mbid)])
    # Los vecinos no se convierten en filas del grafo: sólo su MBID queda en la hija.
    assert await h.rows("SELECT artist_key FROM graph_artist WHERE provider = 'listenbrainz'") == [(key,)]
    row = await h.artist_row(key)
    assert row[0] == "ok"
    assert row[1] == h.next_due

    second = [SimilarArtist(new_mbid(), f"Vecino tres {h.tag}", 1.0)]
    assert await h.store.record_similar(key, "ok", second, mbid=mbid, next_due_at=h.next_due, retry_due_at=h.retry_due)
    after = await h.rows(
        "SELECT similar_key FROM graph_similar_artist WHERE provider = 'listenbrainz' AND artist_key = :k", k=key
    )
    assert after == [(h.key("Vecino tres"),)]


async def test_un_vacio_tras_ok_conserva_las_hijas_y_el_segundo_vacio_las_borra(h: Harness) -> None:
    key, mbid = await h.seed_artist("origen")
    artists = [SimilarArtist(new_mbid(), f"Vecino {h.tag}", 1.0)]
    await h.store.record_similar(key, "ok", artists, mbid=mbid, next_due_at=h.next_due, retry_due_at=h.retry_due)
    count_sql = "SELECT count(*) FROM graph_similar_artist WHERE provider = 'listenbrainz' AND artist_key = :k"

    await h.store.record_similar(key, "empty", [], mbid=mbid, next_due_at=h.next_due, retry_due_at=h.retry_due)
    assert (await h.rows(count_sql, k=key)) == [(1,)]
    conserved = await h.artist_row(key)
    assert conserved[0] == "empty"
    assert conserved[1] == h.retry_due

    await h.store.record_similar(key, "empty", [], mbid=mbid, next_due_at=h.next_due, retry_due_at=h.retry_due)
    assert (await h.rows(count_sql, k=key)) == [(0,)]
    assert (await h.artist_row(key))[1] == h.next_due


async def test_record_sobre_una_fila_inexistente_devuelve_false(h: Harness) -> None:
    missing = h.key("no existe")
    due = {"mbid": new_mbid(), "next_due_at": h.next_due, "retry_due_at": h.retry_due}
    assert not await h.store.record_similar(missing, "ok", [], **due)
    assert not await h.store.record_tags(missing, "ok", [], **due)
    assert not await h.store.record_top_tracks(missing, "ok", [], **due)


async def _pending_reset_row(h: Harness, label: str) -> tuple[str, str]:
    """Una fila reclamada para los tres tipos cuyo MBID cambia después, como haría la resolución de MBID."""
    key, old_mbid = await h.seed_artist(label)
    for kind in (SIMILAR, TAGS, TOP_TRACKS):
        assert await h.store.claim(kind, lease=LEASE) is not None
    await h.store.record_similar(
        key, "ok", [SimilarArtist(new_mbid(), f"Vecino {h.tag}", 1.0)],
        mbid=old_mbid, next_due_at=h.next_due, retry_due_at=h.retry_due,
    )
    await h.run(
        "UPDATE graph_artist SET external_id = :e, similar_status = NULL, similar_next_due_at = NULL, "
        "similar_claimed_until = NULL, tags_claimed_until = now() + interval '1 hour', "
        "top_tracks_claimed_until = now() + interval '1 hour' "
        "WHERE provider = 'listenbrainz' AND artist_key = :k",
        e=new_mbid(),
        k=key,
    )
    return key, old_mbid


async def test_record_con_el_mbid_viejo_tras_un_reinicio_no_escribe_nada(h: Harness) -> None:
    key, old_mbid = await _pending_reset_row(h, "reiniciada")
    before_leases = await h.artist_leases(key)
    before_row = await h.artist_row(key)
    due = {"mbid": old_mbid, "next_due_at": h.next_due, "retry_due_at": h.retry_due}
    children = (
        "SELECT (SELECT count(*) FROM graph_similar_artist WHERE artist_key = :k), "
        "(SELECT count(*) FROM graph_artist_tag WHERE artist_key = :k), "
        "(SELECT count(*) FROM graph_artist_top_track WHERE artist_key = :k)"
    )
    children_before = await h.rows(children, k=key)

    assert not await h.store.record_similar(
        key, "ok", [SimilarArtist(new_mbid(), f"Intruso {h.tag}", 1.0)], **due
    )
    assert not await h.store.record_tags(key, "ok", [ArtistTag(f"intruso {h.tag}", 9)], **due)
    assert not await h.store.record_top_tracks(
        key, "ok", [TopRecording(new_mbid(), f"Intruso {h.tag}", 1000, 1)], **due
    )
    await h.store.defer(TAGS, key, mbid=old_mbid, lease=timedelta(days=3))

    assert await h.artist_row(key) == before_row
    assert await h.artist_leases(key) == before_leases
    assert await h.rows(children, k=key) == children_before
    assert await h.rows("SELECT count(*) FROM graph_tag WHERE provider = 'listenbrainz'") == [(0,)]
    assert await h.rows("SELECT count(*) FROM graph_track_duration WHERE provider = 'listenbrainz'") == [(0,)]


async def test_record_con_el_mbid_vigente_escribe_y_con_fila_sin_mbid_no(h: Harness) -> None:
    key, mbid = await h.seed_artist("vigente")
    assert await h.store.record_tags(
        key, "ok", [ArtistTag(f"etiqueta {h.tag}", 3)], mbid=mbid, next_due_at=h.next_due, retry_due_at=h.retry_due
    )
    assert (await h.artist_row(key))[2] == "ok"

    await h.run(
        "UPDATE graph_artist SET external_id = NULL WHERE provider = 'listenbrainz' AND artist_key = :k", k=key
    )
    assert not await h.store.record_tags(
        key, "empty", [], mbid=mbid, next_due_at=h.next_due, retry_due_at=h.retry_due
    )
    assert (await h.artist_row(key))[2] == "ok"


async def test_record_top_tracks_guarda_la_duracion_con_su_origen(h: Harness) -> None:
    key, mbid = await h.seed_artist("origen")
    recordings = [
        TopRecording(new_mbid(), f"Con duracion {h.tag}", 215_000, 1),
        TopRecording(new_mbid(), f"Sin duracion {h.tag}", None, 2),
    ]

    assert await h.store.record_top_tracks(key, "ok", recordings, mbid=mbid, next_due_at=h.next_due, retry_due_at=h.retry_due)

    tracks = await h.rows(
        "SELECT title_key, rank, external_id FROM graph_artist_top_track "
        "WHERE provider = 'listenbrainz' AND artist_key = :k ORDER BY rank",
        k=key,
    )
    assert tracks == [
        (normalize_title(recordings[0].title), 1, recordings[0].recording_mbid),
        (normalize_title(recordings[1].title), 2, recordings[1].recording_mbid),
    ]
    durations = await h.rows(
        "SELECT title_key, duration_s, source, expires_at FROM graph_track_duration "
        "WHERE provider = 'listenbrainz' AND artist_key = :k",
        k=key,
    )
    assert len(durations) == 1
    assert durations[0][:3] == (normalize_title(recordings[0].title), 215, SOURCE_TOP_RECORDINGS)
    assert durations[0][3] > datetime.now(UTC) + timedelta(days=29)
    assert (await h.artist_row(key))[4] == "ok"


async def test_record_tags_guarda_las_etiquetas_y_deja_cinco_pendientes(h: Harness) -> None:
    key, mbid = await h.seed_artist("origen")
    tags = [ArtistTag(f"etiqueta {letter} {h.tag}", count) for letter, count in zip("abcdefg", (10, 70, 30, 60, 20, 50, 40))]

    assert await h.store.record_tags(key, "ok", tags, mbid=mbid, next_due_at=h.next_due, retry_due_at=h.retry_due)

    stored = await h.rows(
        "SELECT tag_key, weight FROM graph_artist_tag WHERE provider = 'listenbrainz' AND artist_key = :k", k=key
    )
    assert len(stored) == 7
    pending = await h.rows("SELECT tag_key FROM graph_tag WHERE provider = 'listenbrainz' ORDER BY tag_key")
    heaviest = sorted(stored, key=lambda row: -row[1])[:5]
    assert pending == sorted((row[0],) for row in heaviest)
    assert (await h.artist_row(key))[2] == "ok"


# 3. Etiquetas -----------------------------------------------------------------------------------------


async def test_claim_tag_y_record_tag_tracks_guardan_pistas_y_duraciones(h: Harness) -> None:
    key, mbid = await h.seed_artist("origen")
    tags = [ArtistTag(f"etiqueta {letter} {h.tag}", 10) for letter in "ab"]
    await h.store.record_tags(key, "ok", tags, mbid=mbid, next_due_at=h.next_due, retry_due_at=h.retry_due)

    claim = await h.store.claim_tag(lease=LEASE)
    assert claim is not None
    assert claim.tag_key == normalize_name(tags[0].name)
    assert claim.tag_name == tags[0].name
    other = await h.store.claim_tag(lease=LEASE)
    assert other is not None
    assert other.tag_key == normalize_name(tags[1].name)
    assert await h.store.claim_tag(lease=LEASE) is None
    # El reclamo de etiqueta tampoco toca el plazo de refresco: sólo el arrendamiento.
    claimed = await h.rows(
        "SELECT next_due_at, claimed_until FROM graph_tag WHERE provider = 'listenbrainz' AND tag_key = :t",
        t=claim.tag_key,
    )
    assert claimed[0][0] is None
    assert claimed[0][1] > datetime.now(UTC) + LEASE - timedelta(minutes=5)

    recordings = [
        RecordingMetadata(new_mbid(), "Pista A", f"Artista uno {h.tag}", 180_000),
        RecordingMetadata(new_mbid(), "Pista B", f"Artista dos {h.tag}", None),
    ]
    extra = [duration_row(h.key("Artista dos"), normalize_title("Pista B"), 242_000, SOURCE_MUSICBRAINZ_RECORDING)]
    assert await h.store.record_tag_tracks(
        claim.tag_key, "ok", recordings, extra, next_due_at=h.next_due, retry_due_at=h.retry_due
    )

    tracks = await h.rows(
        "SELECT artist_key, title_key, rank, external_id FROM graph_tag_track "
        "WHERE provider = 'listenbrainz' AND tag_key = :t ORDER BY rank",
        t=claim.tag_key,
    )
    assert tracks == [
        (h.key("Artista uno"), normalize_title("Pista A"), 1, recordings[0].recording_mbid),
        (h.key("Artista dos"), normalize_title("Pista B"), 2, recordings[1].recording_mbid),
    ]
    durations = await h.rows(
        "SELECT artist_key, duration_s, source FROM graph_track_duration "
        "WHERE provider = 'listenbrainz' ORDER BY artist_key"
    )
    assert sorted(durations) == sorted(
        [
            (h.key("Artista uno"), 180, SOURCE_RECORDING_METADATA),
            (h.key("Artista dos"), 242, SOURCE_MUSICBRAINZ_RECORDING),
        ]
    )
    status = await h.rows(
        "SELECT status, next_due_at, claimed_until FROM graph_tag WHERE provider = 'listenbrainz' AND tag_key = :t",
        t=claim.tag_key,
    )
    assert status == [("ok", h.next_due, None)]
    assert not await h.store.record_tag_tracks(
        h.key("no existe"), "ok", [], [], next_due_at=h.next_due, retry_due_at=h.retry_due
    )


async def test_claim_tag_de_una_etiqueta_caducada_no_la_vuelve_legible_ni_se_repite_hasta_vencer(
    h: Harness,
) -> None:
    key, mbid = await h.seed_artist("origen caducada")
    tag = ArtistTag(f"etiqueta vieja {h.tag}", 10)
    await h.store.record_tags(key, "ok", [tag], mbid=mbid, next_due_at=h.next_due, retry_due_at=h.retry_due)
    tag_key = normalize_name(tag.name)
    await h.run(
        "UPDATE graph_tag SET next_due_at = now() - interval '70 days' "
        "WHERE provider = 'listenbrainz' AND tag_key = :t",
        t=tag_key,
    )
    (before,) = await h.rows(
        "SELECT next_due_at FROM graph_tag WHERE provider = 'listenbrainz' AND tag_key = :t", t=tag_key
    )

    assert await h.store.claim_tag(lease=LEASE) is not None
    assert await h.store.claim_tag(lease=LEASE) is None

    (after,) = await h.rows(
        "SELECT next_due_at, next_due_at + interval '60 days' <= now() FROM graph_tag "
        "WHERE provider = 'listenbrainz' AND tag_key = :t",
        t=tag_key,
    )
    assert after == (*before, True)
    await h.run(
        "UPDATE graph_tag SET claimed_until = now() - interval '1 minute' "
        "WHERE provider = 'listenbrainz' AND tag_key = :t",
        t=tag_key,
    )
    assert await h.store.claim_tag(lease=LEASE) is not None


# 4. Un turno completo ---------------------------------------------------------------------------------


class _FakeProvider:
    """Devuelve vecinos sólo para el MBID del artista de origen: los vecinos recién creados no encadenan."""

    def __init__(self, origin_mbid: str, neighbours: list[SimilarArtist]) -> None:
        self._origin_mbid = origin_mbid
        self._neighbours = neighbours

    async def similar_artists(self, artist_mbid: str) -> SimilarArtistsResult:
        artists = tuple(self._neighbours) if artist_mbid == self._origin_mbid else ()
        return SimilarArtistsResult(ListenBrainzStatus.OK, artists)

    async def top_recordings(self, artist_mbid: str, *, token: str | None, limit: int) -> TopRecordingsResult:
        return TopRecordingsResult(ListenBrainzStatus.OK, (TopRecording(new_mbid(), "Exito", 200_000, 1),))

    async def artist_tags(self, artist_mbid: str) -> ArtistTagsResult:
        return ArtistTagsResult(ListenBrainzStatus.OK, (ArtistTag("rock", 10),))


async def test_un_turno_escribe_la_fila_y_anota_la_salud_por_capacidad(h: Harness) -> None:
    key, mbid = await h.seed_artist("aaa origen")
    neighbours = [SimilarArtist(new_mbid(), f"zzz Vecino {h.tag}", 1.0)]
    reader = ListenBrainzArtistReader(
        provider=_FakeProvider(mbid, neighbours),
        store=h.store,
        health=PostgresListenBrainzStateStore(h.worker),
    )
    access = GraphProviderAccess(
        fetchable={
            SIMILAR_ARTISTS: (LISTENBRAINZ,),
            ARTIST_TAGS: (LISTENBRAINZ,),
            ARTIST_TOP_TRACKS: (LISTENBRAINZ,),
        },
        readable={},
        has_readable_rows={},
    )

    turn = await reader.run_turn(access, token="token-de-prueba", max_rows=3)

    assert turn.rows_written == 3
    row = await h.artist_row(key)
    assert (row[0], row[2], row[4]) == ("ok", "ok", "ok")
    assert all(due is not None and due > datetime.now(UTC) + timedelta(days=29) for due in (row[1], row[3], row[5]))
    assert await h.rows(
        "SELECT similar_key FROM graph_similar_artist WHERE provider = 'listenbrainz' AND artist_key = :k", k=key
    ) == [(h.key("zzz Vecino"),)]
    health = await PostgresListenBrainzStateStore(h.worker).read()
    assert set(health) == {SIMILAR_ARTISTS, ARTIST_TAGS, ARTIST_TOP_TRACKS}
    for capability_health in health.values():
        assert capability_health.consecutive_failures == 0
        assert capability_health.last_success_at is not None


async def test_apartar_una_etiqueta_alarga_su_arrendamiento_sin_tocar_su_estado(h: Harness) -> None:
    tag_key = normalize_name(f"rock {h.tag}")
    await h.run(
        "INSERT INTO graph_tag (provider, tag_key, tag_name, normalizer_version) "
        "VALUES ('listenbrainz', :t, :t, 1)",
        t=tag_key,
    )
    claimed = await h.store.claim_tag(lease=LEASE)
    assert claimed is not None

    await h.store.defer_tag(claimed.tag_key, lease=timedelta(hours=24))

    ((remaining, status, next_due),) = await h.rows(
        "SELECT claimed_until - now(), status, next_due_at FROM graph_tag "
        "WHERE provider = 'listenbrainz' AND tag_key = :t",
        t=tag_key,
    )
    assert remaining > timedelta(hours=23)
    assert (status, next_due) == (None, None)
    assert await h.store.claim_tag(lease=LEASE) is None


class _MalformedForOneProvider:
    def __init__(self, malformed_mbid: str) -> None:
        self.malformed_mbid = malformed_mbid
        self.asked: list[str] = []

    async def similar_artists(self, artist_mbid: str) -> SimilarArtistsResult:
        self.asked.append(artist_mbid)
        if artist_mbid == self.malformed_mbid:
            return SimilarArtistsResult(ListenBrainzStatus.MALFORMED)
        return SimilarArtistsResult(ListenBrainzStatus.OK, (SimilarArtist(new_mbid(), f"zzz Vecino {artist_mbid}", 1.0),))

    async def top_recordings(self, artist_mbid: str, *, token: str | None, limit: int) -> TopRecordingsResult:
        raise AssertionError("no se piden grabaciones")

    async def artist_tags(self, artist_mbid: str) -> ArtistTagsResult:
        raise AssertionError("no se piden etiquetas")


async def test_una_fila_malformada_se_aparta_un_dia_y_otra_pendiente_se_lee_en_el_turno_siguiente(
    h: Harness,
) -> None:
    bad_key, bad_mbid = await h.seed_artist("aaa malformada")
    good_key, good_mbid = await h.seed_artist("bbb buena")
    # La malformada se reclama primero: es la más recientemente pedida.
    await h.run(
        "UPDATE graph_artist SET last_used_at = now() WHERE provider = 'listenbrainz' AND artist_key = :k", k=bad_key
    )
    await h.run(
        "UPDATE graph_artist SET last_used_at = now() - interval '1 hour' "
        "WHERE provider = 'listenbrainz' AND artist_key = :k",
        k=good_key,
    )
    provider = _MalformedForOneProvider(str(bad_mbid))
    reader = ListenBrainzArtistReader(
        provider=provider, store=h.store, health=PostgresListenBrainzStateStore(h.worker)
    )
    access = GraphProviderAccess(
        fetchable={SIMILAR_ARTISTS: (LISTENBRAINZ,)}, readable={}, has_readable_rows={}
    )

    first = await reader.run_turn(access, token=None, max_rows=1)
    second = await reader.run_turn(access, token=None, max_rows=1)

    assert (first.rows_written, second.rows_written) == (0, 1)
    assert provider.asked == [bad_mbid, good_mbid]
    (bad_lease,) = await h.rows(
        "SELECT similar_claimed_until - now(), similar_status, similar_next_due_at FROM graph_artist "
        "WHERE provider = 'listenbrainz' AND artist_key = :k",
        k=bad_key,
    )
    assert bad_lease[0] > timedelta(hours=23)
    assert (bad_lease[1], bad_lease[2]) == (None, None)
    assert (await h.artist_row(good_key))[0] == "ok"
    health = await PostgresListenBrainzStateStore(h.worker).read()
    assert health[SIMILAR_ARTISTS].last_success_at is not None


def _top_only_access() -> GraphProviderAccess:
    return GraphProviderAccess(
        fetchable={ARTIST_TOP_TRACKS: (LISTENBRAINZ,)}, readable={}, has_readable_rows={}
    )


async def test_una_respuesta_con_nul_en_el_titulo_se_escribe_saneada_y_la_fila_termina_bien(h: Harness) -> None:
    key, mbid = await h.seed_artist("aaa con nul")
    body = [
        {"recording_mbid": new_mbid(), "recording_name": "Can\u0000cion\u0007 Uno", "length": 10**15},
    ]
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=json.dumps(body).encode()))
    adapter = ListenBrainzAdapter(
        client=httpx.AsyncClient(transport=transport), pacer=ServicePacer(), version="test"
    )
    reader = ListenBrainzArtistReader(
        provider=adapter, store=h.store, health=PostgresListenBrainzStateStore(h.worker)
    )

    turn = await reader.run_turn(_top_only_access(), token="token-de-prueba", max_rows=1)

    assert turn.rows_written == 1
    assert (await h.artist_row(key))[4] == "ok"
    assert await h.rows(
        "SELECT title FROM graph_artist_top_track WHERE provider = 'listenbrainz' AND artist_key = :k", k=key
    ) == [("Cancion Uno",)]
    # Una duración absurda se descarta, no se guarda acotada.
    assert await h.rows(
        "SELECT count(*) FROM graph_track_duration WHERE provider = 'listenbrainz' AND artist_key = :k", k=key
    ) == [(0,)]


class _RawNulProvider:
    """Salta el saneo de los parsers: simula un valor que la base rechaza igualmente."""

    async def similar_artists(self, artist_mbid: str) -> SimilarArtistsResult:
        raise AssertionError("no se piden similares")

    async def top_recordings(self, artist_mbid: str, *, token: str | None, limit: int) -> TopRecordingsResult:
        return TopRecordingsResult(ListenBrainzStatus.OK, (TopRecording(new_mbid(), "Mala\u0000", None, 1),))

    async def artist_tags(self, artist_mbid: str) -> ArtistTagsResult:
        raise AssertionError("no se piden etiquetas")


async def test_un_data_error_de_la_escritura_aparta_la_fila_y_el_turno_sigue(h: Harness) -> None:
    bad_key, _ = await h.seed_artist("aaa rechazada")
    await h.run(
        "UPDATE graph_artist SET last_used_at = now() WHERE provider = 'listenbrainz' AND artist_key = :k", k=bad_key
    )
    reader = ListenBrainzArtistReader(
        provider=_RawNulProvider(), store=h.store, health=PostgresListenBrainzStateStore(h.worker)
    )

    turn = await reader.run_turn(_top_only_access(), token="token-de-prueba", max_rows=2)

    assert turn.rows_written == 0
    ((lease, status, next_due),) = await h.rows(
        "SELECT top_tracks_claimed_until - now(), top_tracks_status, top_tracks_next_due_at FROM graph_artist "
        "WHERE provider = 'listenbrainz' AND artist_key = :k",
        k=bad_key,
    )
    assert lease > timedelta(hours=23)
    assert (status, next_due) == (None, None)
    health = await PostgresListenBrainzStateStore(h.worker).read()
    assert health[ARTIST_TOP_TRACKS].consecutive_failures >= 1
