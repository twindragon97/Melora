"""Grafo compartido por artista contra PostgreSQL real.

`PostgresArtistGraphStore`, `SignalTurnStore`, `LastFmGate` y el pacer son los reales con el rol del worker;
el propietario siembra y lee. Sólo el transporte HTTP de Last.fm es un doble (`httpx.MockTransport`) y el reloj
del lector es el de la prueba (`g.now`). Cada prueba usa claves de artista con un prefijo propio y las borra al
terminar: las tablas del grafo son compartidas y no cuelgan de ningún usuario.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.normalization import normalize_name
from melora.data.migrate import apply_migrations
from melora.lastfm.artist_graph import GRAPH_KINDS, GraphSeed, GraphWork, pick_graph_work
from melora.lastfm.artist_graph_store import PostgresArtistGraphStore
from melora.lastfm.signal_store import LinkGuard
from melora.lastfm.signal_turn_store import SignalTurnStore
from melora.platform.config import Settings
from melora.providers.lastfm_client import LastFmClient
from melora.providers.lastfm_signal_parsers import ArtistTopTrackRow, SimilarArtistRow, TagRow
from melora.worker.signal_reader import SignalReader
from tests.integration.pacer_support import PacerClock, make_pacer
from tests.integration.test_signal_turns import (
    _CREDENTIALS,
    NOW,
    Harness,
    _reset_instance_state,
    default_responder,
    error_responder,
)

GRAPH_TABLES = ("graph_artist", "graph_similar_artist", "graph_artist_tag")
FAR = NOW + timedelta(days=400)


def similar_body(rows: list[tuple[str, str]], artist: str | None = None) -> dict:
    attr = {"artist": artist} if artist else {}
    return {
        "similarartists": {
            "artist": [{"name": name, "match": match, "url": "u"} for name, match in rows],
            "@attr": attr,
        }
    }


def tags_body(rows: list[tuple[str, int]], artist: str | None = None) -> dict:
    attr = {"artist": artist} if artist else {}
    return {"toptags": {"tag": [{"name": name, "count": count, "url": "u"} for name, count in rows], "@attr": attr}}


def top_tracks_body(rows: list[tuple[str, int]], artist: str | None = None, row_artist: str | None = None) -> dict:
    attr = {"artist": artist} if artist else {}
    extra = {"artist": {"name": row_artist}} if row_artist else {}
    return {
        "toptracks": {
            "track": [{"name": title, "@attr": {"rank": str(rank)}, **extra} for title, rank in rows],
            "@attr": attr,
        }
    }


class GraphHarness(Harness):
    def __init__(self, owner, worker, settings: Settings) -> None:
        super().__init__(owner, worker)
        self.settings = settings
        self.now = NOW
        self.prefix = f"gr{uuid.uuid4().hex[:8]}"
        self.graph = PostgresArtistGraphStore(worker)
        self.similar_rows: list[tuple[str, str]] = [("Near One", "0.9"), ("Near Two", "0.5")]
        self.tag_rows: list[tuple[str, int]] = [("rock", 100), ("metal", 40)]
        self.top_track_rows: list[tuple[str, int]] = [("Song One", 1), ("Song Two", 2)]
        self.corrected: str | None = None
        self.row_artist: str | None = None
        self.override: Callable[[dict[str, str]], httpx.Response | None] = lambda params: None
        self.responder = self.graph_responder

    def key(self, n: int | str) -> str:
        return f"{self.prefix}-{n}"

    def graph_responder(self, params: dict[str, str]) -> httpx.Response:
        forced = self.override(params)
        if forced is not None:
            return forced
        if params["method"] == "artist.getSimilar":
            return httpx.Response(200, json=similar_body(self.similar_rows, self.corrected))
        if params["method"] == "artist.getTopTags":
            return httpx.Response(200, json=tags_body(self.tag_rows, self.corrected))
        if params["method"] == "artist.getTopTracks":
            return httpx.Response(200, json=top_tracks_body(self.top_track_rows, self.corrected, self.row_artist))
        return default_responder(params)

    def reader(self, *, calls_per_turn: int = 10) -> SignalReader:  # type: ignore[override]
        def handler(request: httpx.Request) -> httpx.Response:
            params = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
            self.requests.append(params)
            return self.responder(params)

        client = LastFmClient(_CREDENTIALS, httpx.Client(transport=httpx.MockTransport(handler)))
        return SignalReader(
            self.turns,
            self.signals,
            self.gate,
            make_pacer(self.worker, self.pacer_clock),
            client,
            calls_per_turn=calls_per_turn,
            idle_seconds=0.0,
            clock=lambda: self.now,
            jitter=lambda: 0.0,
            graph=self.graph,
        )

    def artist_calls(self) -> list[dict[str, str]]:
        return [p for p in self.requests if p["method"].startswith("artist.")]

    async def seed_user(self, keys: list[str], *, state: str = "insufficient", link_key: str | None = None) -> LinkGuard:
        """Un usuario con esas semillas (por `playcount` descendente) y todas sus señales de usuario lejanas."""
        guard = await self.user(key=link_key)
        await self.turns.claim_turn(NOW)  # crea las filas de arranque de todos los vinculados
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, artist_name, "
                    "playcount, seen_pass, normalizer_version) "
                    "VALUES (:u, 'top_artist', 'overall', :k, '', :k, :p, 0, 1)"
                ),
                [{"u": guard.user_id, "k": key, "p": 1000 - rank} for rank, key in enumerate(keys)],
            )
        await self.x("UPDATE lastfm_signal_sync SET next_due_at = :d WHERE user_id = :u", u=guard.user_id, d=FAR)
        await self.x(
            "UPDATE personalization_readiness SET engine_state = :s, next_eval_at = :d WHERE user_id = :u",
            u=guard.user_id,
            s=state,
            d=FAR,  # Una evaluación vencida también reclama turno; aquí sólo se mide el trabajo del grafo
        )
        return guard

    async def put_cache(
        self, key: str, *, similar_due: datetime | None = FAR, tags_due: datetime | None = FAR,
        top_tracks_due: datetime | None = FAR,
    ) -> None:
        await self.x(
            "INSERT INTO graph_artist (artist_key, artist_name, normalizer_version, similar_status, "
            "tags_status, similar_next_due_at, tags_next_due_at, top_tracks_status, top_tracks_next_due_at) "
            "VALUES (:k, :k, 1, "
            "CASE WHEN CAST(:s AS timestamptz) IS NULL THEN NULL ELSE 'ok' END, "
            "CASE WHEN CAST(:t AS timestamptz) IS NULL THEN NULL ELSE 'ok' END, :s, :t, "
            "CASE WHEN CAST(:tt AS timestamptz) IS NULL THEN NULL ELSE 'ok' END, :tt) "
            "ON CONFLICT (provider, artist_key) DO UPDATE SET similar_status = EXCLUDED.similar_status, "
            "tags_status = EXCLUDED.tags_status, similar_next_due_at = EXCLUDED.similar_next_due_at, "
            "tags_next_due_at = EXCLUDED.tags_next_due_at, top_tracks_status = EXCLUDED.top_tracks_status, "
            "top_tracks_next_due_at = EXCLUDED.top_tracks_next_due_at",
            k=key,
            tt=top_tracks_due,
            s=similar_due,
            t=tags_due,
        )

    async def cache(self, key: str):
        rows = await self.q("SELECT * FROM graph_artist WHERE artist_key = :k", k=key)
        return dict(rows[0]) if rows else None

    async def similar(self, key: str) -> dict[str, float]:
        rows = await self.q("SELECT similar_key, match FROM graph_similar_artist WHERE artist_key = :k", k=key)
        return {r["similar_key"]: r["match"] for r in rows}

    async def tags(self, key: str) -> dict[str, int]:
        rows = await self.q("SELECT tag_key, weight FROM graph_artist_tag WHERE artist_key = :k", k=key)
        return {r["tag_key"]: r["weight"] for r in rows}

    async def children(self, kind: str, key: str) -> dict:
        return await (self.similar(key) if kind == "similar" else self.tags(key))


@pytest.fixture
async def g(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    worker = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    harness = GraphHarness(owner, worker, test_db_env)
    harness.pacer_clock = PacerClock()
    await _reset_instance_state(harness)
    try:
        yield harness
    finally:
        await harness.x("DELETE FROM app_user WHERE id = ANY(:ids)", ids=harness.user_ids)
        await harness.x("DELETE FROM graph_artist WHERE artist_key LIKE :p", p=f"{harness.prefix}-%")
        await _reset_instance_state(harness)
        await owner.dispose()
        await worker.dispose()


# 1. Privacidad: el invariante ---------------------------------------------------------------------


async def test_dos_usuarios_con_la_misma_semilla_dejan_una_fila_una_peticion_y_nada_que_los_identifique(
    g: GraphHarness,
) -> None:
    shared = g.key("compartida")
    a = await g.seed_user([shared], link_key="alicia")
    b = await g.seed_user([shared], link_key="berta")

    reader = g.reader()
    assert await reader.run_turn() is True
    assert await reader.run_turn() is False, "el segundo usuario no tiene nada pendiente: la fila ya es de todos"

    assert [p["method"] for p in g.artist_calls()] == [
        "artist.getSimilar", "artist.getTopTags", "artist.getTopTracks",
    ]
    assert len(g.requests) == len(GRAPH_KINDS)
    assert all("user" not in p and "sk" not in p for p in g.requests), "las peticiones del grafo no llevan usuario"
    assert len(await g.q("SELECT 1 FROM graph_artist WHERE artist_key = :k", k=shared)) == 1
    assert await g.similar(shared) and await g.tags(shared)

    columns = await g.q(
        "SELECT table_name, column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = ANY(:t) "
        "AND (column_name ILIKE '%user%' OR column_name ILIKE '%link%' OR data_type = 'uuid')",
        t=list(GRAPH_TABLES),
    )
    assert columns == [], "ninguna tabla del grafo puede llevar usuario ni uuid"

    dumped = ""
    for table in GRAPH_TABLES:
        for row in await g.q(f"SELECT row_to_json(t)::text AS body FROM {table} t WHERE artist_key = :k", k=shared):
            dumped += row["body"]
    for private in (str(a.user_id), str(b.user_id), "alicia", "berta"):
        assert private not in dumped.lower()


@pytest.mark.parametrize("table", GRAPH_TABLES)
async def test_api_no_tiene_permisos_en_el_grafo_y_el_worker_puede_escribir(g: GraphHarness, table: str) -> None:
    async def has(role: str, privilege: str) -> bool:
        rows = await g.q("SELECT has_table_privilege(:r, :t, :p) AS ok", r=role, t=table, p=privilege)
        return rows[0]["ok"]

    for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
        assert not await has(g.settings.db_app.user, privilege), f"api tiene {privilege} en {table}"
        assert await has(g.settings.db_worker.user, privilege), f"el worker no tiene {privilege} en {table}"


# 2. Regla del vacío -------------------------------------------------------------------------------


def rows_for(kind: str, key: str, *pairs: tuple[str, float]) -> list:
    if kind == "similar":
        return [SimilarArtistRow(name.title(), name, match) for name, match in pairs]
    return [TagRow(name.title(), name, int(match)) for name, match in pairs]


async def record(
    g: GraphHarness,
    guard: LinkGuard,
    key: str,
    kind: str,
    status: str,
    rows: list,
    *,
    queried_name: str | None = None,
    days: int | None = None,
) -> bool:
    due_days = days if days is not None else (30 if status == "ok" else 7)
    return await g.graph.record(
        guard,
        GraphWork(GraphSeed(key, key), kind),
        status,
        rows,
        queried_name=queried_name,
        next_due_at=NOW + timedelta(days=due_days),
        retry_due_at=NOW + timedelta(hours=24),
    )


@pytest.mark.parametrize("kind", ["similar", "tags"])
@pytest.mark.parametrize("vacio", ["empty", "unknown"])
async def test_un_vacio_sobre_ok_conserva_el_segundo_borra_y_un_ok_reemplaza(
    g: GraphHarness, kind: str, vacio: str
) -> None:
    guard = await g.user()
    key = g.key("vacio")
    original = rows_for(kind, key, ("uno", 0.9), ("dos", 0.4))
    assert await record(g, guard, key, kind, "ok", original)
    before = await g.children(kind, key)
    assert set(before) == {"uno", "dos"}

    assert await record(g, guard, key, kind, vacio, [])
    row = await g.cache(key)
    assert await g.children(kind, key) == before, "el primer vacío no puede borrar el grafo de todos"
    assert row[f"{kind}_status"] == vacio and row[f"{kind}_next_due_at"] == NOW + timedelta(hours=24)

    assert await record(g, guard, key, kind, vacio, [])
    assert await g.children(kind, key) == {}, "el segundo vacío consecutivo sí las borra"
    assert (await g.cache(key))[f"{kind}_next_due_at"] == NOW + timedelta(days=7)
    assert (await g.cache(key))[f"{kind}_status"] == vacio

    assert await record(g, guard, key, kind, "ok", rows_for(kind, key, ("tres", 0.7)))
    assert set(await g.children(kind, key)) == {"tres"}, "un ok reemplaza siempre"
    assert (await g.cache(key))[f"{kind}_status"] == "ok"


@pytest.mark.parametrize("kind", ["similar", "tags"])
async def test_ok_luego_empty_luego_unknown_borra_porque_el_previo_ya_no_es_ok(g: GraphHarness, kind: str) -> None:
    guard = await g.user()
    key = g.key("mezcla")
    await record(g, guard, key, kind, "ok", rows_for(kind, key, ("uno", 0.9)))
    await record(g, guard, key, kind, "empty", [])
    assert set(await g.children(kind, key)) == {"uno"}
    await record(g, guard, key, kind, "unknown", [])
    assert await g.children(kind, key) == {}
    assert (await g.cache(key))[f"{kind}_status"] == "unknown"


@pytest.mark.parametrize("kind", ["similar", "tags"])
@pytest.mark.parametrize("vacio", ["empty", "unknown"])
async def test_un_vacio_sin_fila_de_cache_solo_crea_la_fila_sin_hijos(g: GraphHarness, kind: str, vacio: str) -> None:
    guard = await g.user()
    key = g.key("nueva")
    assert await g.cache(key) is None
    assert await record(g, guard, key, kind, vacio, [])
    assert await g.similar(key) == {} and await g.tags(key) == {}
    row = await g.cache(key)
    assert row[f"{kind}_status"] == vacio
    other = "tags" if kind == "similar" else "similar"
    assert row[f"{other}_status"] is None and row[f"{other}_next_due_at"] is None


async def test_similar_y_tags_son_dimensiones_independientes(g: GraphHarness) -> None:
    guard = await g.user()
    key = g.key("dims")
    await record(g, guard, key, "similar", "ok", rows_for("similar", key, ("uno", 0.9)))
    await record(g, guard, key, "tags", "ok", rows_for("tags", key, ("rock", 50)), days=30)
    tags_row = await g.cache(key)
    await record(g, guard, key, "similar", "empty", [])
    await record(g, guard, key, "similar", "empty", [])

    assert await g.similar(key) == {}
    assert await g.tags(key) == {"rock": 50}, "vaciar similar no toca tags"
    after = await g.cache(key)
    assert after["tags_status"] == "ok" and after["tags_next_due_at"] == tags_row["tags_next_due_at"]
    assert after["similar_status"] == "empty"

    await record(g, guard, key, "tags", "empty", [])
    assert await g.tags(key) == {"rock": 50}
    assert (await g.cache(key))["similar_status"] == "empty"


# 3. record ----------------------------------------------------------------------------------------


async def test_autocorrect_guarda_el_nombre_corregido_y_la_clave_de_la_semilla(g: GraphHarness) -> None:
    # El nombre corregido sólo se adopta si normaliza a la clave pedida (otra grafía del mismo artista).
    seed = normalize_name(g.key("sincorregir"))
    await g.seed_user([seed])
    g.corrected = seed.upper()
    assert g.corrected != seed and normalize_name(g.corrected) == seed

    assert await g.reader().run_turn() is True

    calls = g.artist_calls()
    assert all(p["autocorrect"] == "1" for p in calls)
    # La primera petición va con el nombre del perfil; las siguientes, con el canónico ya guardado.
    assert [p["artist"] for p in calls] == [seed] + [g.corrected] * (len(GRAPH_KINDS) - 1)
    row = await g.cache(seed)
    assert row["artist_key"] == seed and row["artist_name"] == g.corrected


@pytest.mark.parametrize("vacio", ["empty", "unknown"])
async def test_cf10_una_variante_unknown_no_envenena_y_la_victima_pide_con_su_nombre_y_cura(
    g: GraphHarness, vacio: str
) -> None:
    key = g.key("beyonce")
    variant = key.replace("beyonce", "ｂｅｙｏｎｃｅ")  # ancho completo: normaliza a la misma clave
    guard = await g.user()
    for kind in ("similar", "tags"):
        work = GraphWork(GraphSeed(key, variant), kind)
        assert await g.graph.record(
            guard, work, vacio, [], queried_name=None, next_due_at=NOW + timedelta(days=7),
            retry_due_at=NOW + timedelta(hours=24),
        )
    assert (await g.cache(key))["artist_name"] == variant
    # Sin vínculo no compite por el turno: si no, `run_turn` podía elegirlo a él y no a la víctima.
    await g.x("DELETE FROM lastfm_link WHERE user_id = :u", u=guard.user_id)

    await g.seed_user([key], link_key="victima")
    g.now = NOW + timedelta(days=8)  # vencida la fila vacía
    assert await g.reader().run_turn() is True

    assert g.artist_calls(), "la víctima debía pedir"
    assert [p["artist"] for p in g.artist_calls()] == [key] * len(g.artist_calls())  # con su nombre, no la variante
    row = await g.cache(key)
    assert row["similar_status"] == "ok" and row["tags_status"] == "ok" and row["artist_name"] == key


async def test_cf10_un_vacio_no_consolida_el_nombre_de_una_fila_ok(g: GraphHarness) -> None:
    guard = await g.user()
    key = g.key("conserva")
    await record(g, guard, key, "similar", "ok", rows_for("similar", key, ("uno", 0.9)), queried_name="Bueno")
    work = GraphWork(GraphSeed(key, "Variante"), "tags")
    assert await g.graph.record(
        guard, work, "unknown", [], queried_name=None, next_due_at=NOW + timedelta(days=7),
        retry_due_at=NOW + timedelta(hours=24),
    )
    assert (await g.cache(key))["artist_name"] == "Bueno"
    # Sin fila ok se guarda el de la semilla.
    other = g.key("sinok")
    await record(g, guard, other, "similar", "unknown", [])
    assert (await g.cache(other))["artist_name"] == other


@pytest.mark.parametrize("cambio", ["otra_clave", "desvinculado", "auth_error"])
async def test_vinculo_cambiado_devuelve_false_y_no_escribe(g: GraphHarness, cambio: str) -> None:
    guard = await g.user(key="original")
    key = g.key("guard")
    if cambio == "otra_clave":
        guard = LinkGuard(guard.user_id, "otra")
    elif cambio == "desvinculado":
        await g.x("DELETE FROM lastfm_link WHERE user_id = :u", u=guard.user_id)
    else:
        await g.x("UPDATE lastfm_link SET status = 'auth_error' WHERE user_id = :u", u=guard.user_id)

    for kind in ("similar", "tags"):
        assert await record(g, guard, key, kind, "ok", rows_for(kind, key, ("uno", 0.9))) is False

    assert await g.cache(key) is None
    assert await g.similar(key) == {} and await g.tags(key) == {}


async def test_vinculo_cambiado_no_estropea_lo_ya_guardado(g: GraphHarness) -> None:
    guard = await g.user(key="original")
    key = g.key("intacto")
    await record(g, guard, key, "similar", "ok", rows_for("similar", key, ("uno", 0.9)))
    stale = LinkGuard(guard.user_id, "otra")
    assert await record(g, stale, key, "similar", "ok", rows_for("similar", key, ("dos", 0.1))) is False
    assert set(await g.similar(key)) == {"uno"}


@pytest.mark.parametrize("orden", ["mayor_primero", "mayor_despues"])
async def test_dos_nombres_con_la_misma_clave_no_rompen_la_pk_y_gana_el_mayor(g: GraphHarness, orden: str) -> None:
    guard = await g.user()
    key = g.key("dup")
    similar = [SimilarArtistRow("Rock", "rock", 0.2), SimilarArtistRow("ROCK", "rock", 0.8)]
    tags = [TagRow("Rock", "rock", 10), TagRow("ROCK", "rock", 90)]
    if orden == "mayor_primero":
        similar.reverse()
        tags.reverse()
    assert await record(g, guard, key, "similar", "ok", similar)
    assert await record(g, guard, key, "tags", "ok", tags)
    assert await g.similar(key) == {"rock": pytest.approx(0.8)}
    assert await g.tags(key) == {"rock": 90}
    names = await g.q("SELECT similar_name FROM graph_similar_artist WHERE artist_key = :k", k=key)
    assert [r["similar_name"] for r in names] == ["ROCK"]


async def test_nombres_que_normalizan_igual_leidos_de_last_fm_no_rompen_el_turno(g: GraphHarness) -> None:
    assert normalize_name("Foo") == normalize_name("FOO")
    seed = g.key("normaliza")
    await g.seed_user([seed])
    g.similar_rows = [("Foo", "0.3"), ("FOO", "0.7")]
    g.tag_rows = [("Doom", 5), ("DOOM", 80)]

    assert await g.reader().run_turn() is True

    assert await g.similar(seed) == {normalize_name("Foo"): pytest.approx(0.7)}
    assert await g.tags(seed) == {normalize_name("Doom"): 80}
    assert (await g.cache(seed))["similar_status"] == "ok"


# 4. No repetir antes del plazo --------------------------------------------------------------------


@pytest.mark.parametrize(("estado", "dias"), [("empty", 7), ("unknown", 7), ("ok", 30)])
async def test_no_se_repite_antes_de_su_plazo_y_si_despues(g: GraphHarness, estado: str, dias: int) -> None:
    seed = g.key("plazo")
    await g.seed_user([seed])
    if estado == "empty":
        g.similar_rows, g.tag_rows, g.top_track_rows = [], [], []
    elif estado == "unknown":
        g.override = error_responder_for_artists(6)
    reader = g.reader()

    assert await reader.run_turn() is True
    assert len(g.artist_calls()) == len(GRAPH_KINDS)
    row = await g.cache(seed)
    assert (row["similar_status"], row["tags_status"]) == (estado, estado)
    assert row["similar_next_due_at"] == NOW + timedelta(days=dias)

    assert await reader.run_turn() is False, "dos turnos seguidos no repiten la llamada"
    g.now = NOW + timedelta(days=dias) - timedelta(seconds=1)
    assert await reader.run_turn() is False
    assert len(g.artist_calls()) == len(GRAPH_KINDS)

    g.now = NOW + timedelta(days=dias)
    assert await reader.run_turn() is True
    assert len(g.artist_calls()) == 2 * len(GRAPH_KINDS)


async def test_un_vacio_espurio_conserva_reintenta_a_24_horas_y_el_segundo_borra_a_7_dias(g: GraphHarness) -> None:
    seed = g.key("espurio")
    await g.seed_user([seed])
    reader = g.reader()
    assert await reader.run_turn() is True
    assert set(await g.similar(seed)) and set(await g.tags(seed))

    g.similar_rows, g.tag_rows = [], []
    g.now = NOW + timedelta(days=30)
    assert await reader.run_turn() is True
    row = await g.cache(seed)
    assert set(await g.similar(seed)) and set(await g.tags(seed)), "el primer vacío conserva"
    assert row["similar_next_due_at"] == g.now + timedelta(hours=24), "CF6: reintento a 24 h, no a 7 d"
    assert row["tags_next_due_at"] == g.now + timedelta(hours=24)

    g.now += timedelta(hours=24)
    assert await reader.run_turn() is True
    row = await g.cache(seed)
    assert await g.similar(seed) == {} and await g.tags(seed) == {}, "el segundo vacío borra"
    assert row["similar_next_due_at"] == g.now + timedelta(days=7)


async def test_una_variante_del_nombre_no_degrada_una_clave_con_filas_ok(g: GraphHarness) -> None:
    seed = normalize_name(g.key("variante"))
    await g.seed_user([seed])
    g.corrected = seed.upper()
    reader = g.reader()
    assert await reader.run_turn() is True
    assert (await g.cache(seed))["artist_name"] == g.corrected

    g.override = error_responder_for_artists(6)
    g.now = NOW + timedelta(days=30)
    assert await reader.run_turn() is True
    assert {p["artist"] for p in g.artist_calls()[len(GRAPH_KINDS):]} == {g.corrected}, "se pide con el nombre de la caché"
    row = await g.cache(seed)
    assert row["artist_name"] == g.corrected
    assert set(await g.similar(seed)), "un desconocido de otra variante no borra el grafo"


def error_responder_for_artists(code: int) -> Callable[[dict[str, str]], httpx.Response | None]:
    respond = error_responder(code)
    return lambda params: respond(params) if params["method"].startswith("artist.") else None


# 5. GRAPH_WORK_PENDING_SQL coincide con pick_graph_work -------------------------------------------


async def claim_agrees(g: GraphHarness, guard: LinkGuard, now: datetime = NOW) -> bool:
    """¿El reclamo ve trabajo? Y coincide con lo que `pick_graph_work` elegiría con los mismos datos."""
    seeds = await g.graph.seeds(guard.user_id)
    cached = await g.graph.cached([seed.artist_key for seed in seeds])
    due_signals = await g.turns.due_signals(guard.user_id, now)
    expected = bool(due_signals) or pick_graph_work(seeds, cached, {}, now) is not None
    turn = await g.turns.claim_turn(now)
    assert turn is None or turn.guard == guard, "otro usuario en la base de pruebas"
    claimed = turn is not None
    assert claimed == expected, f"SQL dice {claimed}, pick_graph_work dice {expected}"
    return claimed


async def test_el_reclamo_ve_trabajo_de_grafo_exactamente_cuando_lo_ve_pick_graph_work(g: GraphHarness) -> None:
    keys = [g.key(n) for n in range(3)]
    guard = await g.seed_user(keys)
    for key in keys:
        await g.put_cache(key)
    assert await claim_agrees(g, guard) is False, "todo vigente y sin señales vencidas: no se reclama"

    await g.x("DELETE FROM graph_artist WHERE artist_key = :k", k=keys[1])
    assert await claim_agrees(g, guard) is True, "una semilla sin fila de caché"

    await g.put_cache(keys[1])
    assert await claim_agrees(g, guard) is False

    await g.put_cache(keys[2], similar_due=NOW - timedelta(seconds=1))
    assert await claim_agrees(g, guard) is True, "similar vencido"

    await g.put_cache(keys[2], tags_due=None)
    assert await claim_agrees(g, guard) is True, "tags sin pedir nunca"

    await g.put_cache(keys[2], similar_due=NOW, tags_due=FAR)
    assert await claim_agrees(g, guard) is True, "vence justo ahora"

    await g.put_cache(keys[2])
    assert await claim_agrees(g, guard) is False
    await g.x(
        "UPDATE lastfm_signal_sync SET next_due_at = :d WHERE user_id = :u AND signal = 'recent'",
        u=guard.user_id,
        d=NOW,
    )
    assert await claim_agrees(g, guard) is True, "con una señal de usuario vencida se reclama aunque el grafo esté vigente"


async def test_una_fila_de_listenbrainz_ni_se_da_por_leida_ni_quita_trabajo_de_lastfm(g: GraphHarness) -> None:
    key = g.key("lb")
    guard = await g.seed_user([key])
    await g.x(
        "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, similar_status, "
        "tags_status, similar_next_due_at, tags_next_due_at, top_tracks_status, top_tracks_next_due_at) "
        "VALUES ('listenbrainz', :k, :k, 1, 'ok', 'ok', :d, :d, 'ok', :d)",
        k=key,
        d=FAR,
    )

    assert await g.graph.cached([key]) == {}, "Last.fm no da por leído un artista que sólo leyó ListenBrainz"
    assert await claim_agrees(g, guard) is True, "la fila de ListenBrainz no quita el trabajo pendiente de Last.fm"

    await g.put_cache(key)
    assert set(await g.graph.cached([key])) == {key}
    assert await claim_agrees(g, guard) is False, "con su propia fila vigente, Last.fm ya no tiene trabajo"


async def test_corte_de_diez_semillas_en_insufficient(g: GraphHarness) -> None:
    keys = [g.key(f"{n:02d}") for n in range(12)]
    guard = await g.seed_user(keys, state="insufficient")
    assert [s.artist_key for s in await g.graph.seeds(guard.user_id)] == keys[:10]
    for key in keys[:10]:
        await g.put_cache(key)

    assert await claim_agrees(g, guard) is False, "las semillas 11 y 12 quedan fuera del corte"
    await g.x("DELETE FROM graph_artist WHERE artist_key = :k", k=keys[9])
    assert await claim_agrees(g, guard) is True, "la décima sí cuenta"


@pytest.mark.parametrize("state", ["warming", "ready"])
async def test_corte_de_veinticinco_semillas_en_warming_y_ready(g: GraphHarness, state: str) -> None:
    keys = [g.key(f"{n:02d}") for n in range(30)]
    guard = await g.seed_user(keys, state=state)
    assert [s.artist_key for s in await g.graph.seeds(guard.user_id)] == keys[:25]
    for key in keys[:25]:
        await g.put_cache(key)

    assert await claim_agrees(g, guard) is False
    await g.x("DELETE FROM graph_artist WHERE artist_key = :k", k=keys[24])
    assert await claim_agrees(g, guard) is True


# 6. Aplazamiento en memoria: ¿un usuario acapara turnos? -----------------------------------------


@pytest.mark.parametrize("aplazados", [1, 3])
async def test_un_usuario_con_peticiones_aplazadas_no_deja_sin_turnos_a_otro(
    g: GraphHarness, aplazados: int
) -> None:
    broken_keys = []
    for n in range(aplazados):
        broken = g.key(f"rota{n}")
        broken_keys.append(broken)
        await g.seed_user([broken])
    healthy_keys = [g.key(f"sana{n:02d}") for n in range(10)]
    healthy = await g.seed_user(healthy_keys)

    def fail_broken(params: dict[str, str]) -> httpx.Response | None:
        if params["artist"] in broken_keys:
            return error_responder(16)(params)  # 16: error temporal, no se guarda en la caché
        return None

    g.override = fail_broken
    claims: list[uuid.UUID] = []
    original_claim = g.turns.claim_turn

    async def spy(now: datetime, **kwargs):  # noqa: ANN003
        turn = await original_claim(now, **kwargs)
        claims.append(turn.guard.user_id if turn else None)  # type: ignore[arg-type]
        return turn

    g.turns.claim_turn = spy  # type: ignore[method-assign]
    reader = g.reader(calls_per_turn=2)
    window = 4 * (aplazados + 1)
    results = []
    for step in range(window):
        # El reloj avanza un segundo por turno: con `last_turn_at` empatado manda `user_id` y no habría alternancia.
        g.now = NOW + timedelta(seconds=step + 1)
        results.append(await reader.run_turn())

    healthy_turns = claims.count(healthy.user_id)
    wasted = results.count(False)
    healthy_requests = [p for p in g.artist_calls() if p["artist"] in healthy_keys]
    print(
        f"\nMEDIDA aplazados={aplazados} ventana={window}: turnos_sanos={healthy_turns} "
        f"turnos_reclamados_sin_llamada={wasted} peticiones_sanas={len(healthy_requests)} "
        f"peticiones_rotas={len(g.artist_calls()) - len(healthy_requests)}"
    )
    assert healthy_turns >= window // (aplazados + 1), "el usuario sano recibe al menos su parte justa"
    assert len(healthy_requests) == 2 * healthy_turns
    # Cada usuario roto gasta sólo su primer turno en llamar (una petición por tipo, todas aplazadas) y de ahí en adelante
    # se reclama sin llamar: es el coste medido, no un fallo de reparto.
    assert len(g.artist_calls()) - len(healthy_requests) == len(GRAPH_KINDS) * aplazados


# 7. Presupuesto del turno y orden -----------------------------------------------------------------


async def test_el_turno_respeta_el_presupuesto_total_y_las_senales_del_usuario_van_primero(g: GraphHarness) -> None:
    keys = [g.key(n) for n in range(5)]
    guard = await g.seed_user(keys)
    await g.x(
        "UPDATE lastfm_signal_sync SET next_due_at = :d WHERE user_id = :u AND signal IN ('recent', 'loved_incremental')",
        u=guard.user_id,
        d=NOW,
    )

    assert await g.reader(calls_per_turn=3).run_turn() is True

    methods = g.methods()
    assert len(methods) == 3, "el presupuesto es del turno entero, no de cada parte"
    assert all(m.startswith("user.") for m in methods[:2])
    assert methods[2] == "artist.getSimilar"
    assert g.requests[2]["artist"] == keys[0]


# 6. Canciones más escuchadas por artista y la guarda del nombre corregido --------------------------------


def top_rows(*pairs: tuple[str, str, int]) -> list[ArtistTopTrackRow]:
    return [ArtistTopTrackRow(title, title_key, rank) for title, title_key, rank in pairs]


async def top_tracks_of(g: GraphHarness, key: str) -> dict[str, tuple[str, int]]:
    rows = await g.q("SELECT title_key, title, rank FROM graph_artist_top_track WHERE artist_key = :k", k=key)
    return {r["title_key"]: (r["title"], r["rank"]) for r in rows}


async def test_dm31_movido_a_otra_clave_guarda_unknown_sin_filas_ni_nombre_ajeno(g: GraphHarness) -> None:
    seed = normalize_name(g.key("led zepelin"))
    await g.seed_user([seed])
    g.corrected = "Led Zeppelin Otro"
    assert normalize_name(g.corrected) != seed

    assert await g.reader().run_turn() is True

    assert len(g.artist_calls()) == len(GRAPH_KINDS), "se piden los tres tipos"
    row = await g.cache(seed)
    for kind in GRAPH_KINDS:
        assert row[f"{kind}_status"] == "unknown", kind
        assert row[f"{kind}_next_due_at"] == NOW + timedelta(days=7), kind
    assert row["artist_name"] != g.corrected and row["artist_name"] == seed
    assert await g.similar(seed) == {} and await g.tags(seed) == {} and await top_tracks_of(g, seed) == {}


async def test_dm31_sin_attr_artist_las_filas_de_otro_artista_guardan_unknown(g: GraphHarness) -> None:
    seed = normalize_name(g.key("led zepelin"))
    await g.seed_user([seed])
    g.row_artist = "Led Zeppelin Otro"  # sin `@attr.artist`: sólo las filas dicen de quién son
    assert g.corrected is None and normalize_name(g.row_artist) != seed
    g.top_track_rows = [("Titulo ajeno", 1)]

    assert await g.reader().run_turn() is True

    row = await g.cache(seed)
    assert row["top_tracks_status"] == "unknown"
    assert row["top_tracks_next_due_at"] == NOW + timedelta(days=7)
    assert await top_tracks_of(g, seed) == {}


async def test_top_tracks_ok_escribe_filas_y_deduplica_por_title_key_con_el_menor_rank(g: GraphHarness) -> None:
    guard = await g.user()
    key = g.key("tt-ok")
    rows = top_rows(("Song", "song", 5), ("SONG", "song", 2), ("Other", "other", 3), ("Song!", "song", 9))
    assert await record(g, guard, key, "top_tracks", "ok", rows, queried_name="Bueno")

    assert await top_tracks_of(g, key) == {"song": ("SONG", 2), "other": ("Other", 3)}
    row = await g.cache(key)
    assert row["top_tracks_status"] == "ok" and row["top_tracks_next_due_at"] == NOW + timedelta(days=30)
    assert row["similar_status"] is None and row["tags_status"] is None


@pytest.mark.parametrize("vacio", ["empty", "unknown"])
async def test_top_tracks_un_vacio_sobre_ok_conserva_a_24h_y_el_segundo_borra(g: GraphHarness, vacio: str) -> None:
    guard = await g.user()
    key = g.key("tt-vacio")
    await record(g, guard, key, "top_tracks", "ok", top_rows(("A", "a", 1), ("B", "b", 2)))

    await record(g, guard, key, "top_tracks", vacio, [])
    assert set(await top_tracks_of(g, key)) == {"a", "b"}, "el primer vacío conserva"
    row = await g.cache(key)
    assert row["top_tracks_next_due_at"] == NOW + timedelta(hours=24)

    await record(g, guard, key, "top_tracks", vacio, [])
    assert await top_tracks_of(g, key) == {}, "el segundo vacío borra"
    assert (await g.cache(key))["top_tracks_next_due_at"] == NOW + timedelta(days=7)


async def test_cf10_con_solo_top_tracks_ok_un_vacio_de_otro_tipo_no_pisa_el_nombre(g: GraphHarness) -> None:
    guard = await g.user()
    key = g.key("tt-cf10")
    await record(g, guard, key, "top_tracks", "ok", top_rows(("A", "a", 1)), queried_name="Bueno")
    work = GraphWork(GraphSeed(key, "Variante"), "similar")
    assert await g.graph.record(
        guard, work, "unknown", [], queried_name=None, next_due_at=NOW + timedelta(days=7),
        retry_due_at=NOW + timedelta(hours=24),
    )
    row = await g.cache(key)
    assert row["artist_name"] == "Bueno"
    assert row["similar_status"] == "unknown" and row["top_tracks_status"] == "ok"


@pytest.mark.parametrize("top_tracks_due", [None, NOW - timedelta(seconds=1)])
async def test_con_similar_y_tags_vigentes_top_tracks_pendiente_reclama_turno_y_pide_solo_eso(
    g: GraphHarness, top_tracks_due: datetime | None
) -> None:
    seed = g.key("tt-turno")
    guard = await g.seed_user([seed])
    await g.put_cache(seed, top_tracks_due=FAR)
    assert await claim_agrees(g, guard) is False

    await g.put_cache(seed, top_tracks_due=top_tracks_due)
    assert await g.reader().run_turn() is True
    assert [p["method"] for p in g.artist_calls()] == ["artist.getTopTracks"]
    assert set(await top_tracks_of(g, seed)) == {"song one", "song two"}


async def test_borrar_la_fila_de_cache_borra_sus_top_tracks_en_cascada(g: GraphHarness) -> None:
    guard = await g.user()
    key = g.key("tt-cascada")
    await record(g, guard, key, "top_tracks", "ok", top_rows(("A", "a", 1), ("B", "b", 2)))
    assert len(await top_tracks_of(g, key)) == 2

    await g.x("DELETE FROM graph_artist WHERE artist_key = :k", k=key)
    assert await top_tracks_of(g, key) == {}


# top_tracks del pool de Discovery -----------------------------------------------------------


async def test_s3d_los_top_tracks_del_pool_quedan_guardados_y_los_vigentes_no_se_piden(g: GraphHarness) -> None:
    seed, fresh, missing = g.key("semilla"), g.key("vigente"), g.key("pool")
    guard = await g.seed_user([seed])
    for key in (seed, fresh):
        await g.put_cache(key)  # todo vigente: el único trabajo es el del pool
    await g.x(
        "INSERT INTO mix_generation_state (user_id, demand, not_before) VALUES (:u, 'initial', :n)",
        u=guard.user_id,
        n=NOW,
    )

    async def pool_demand(user_id):  # noqa: ANN001, ANN202
        return ((fresh, fresh), (missing, missing))

    turns = SignalTurnStore(g.worker, duration_demand=True)
    client = LastFmClient(
        _CREDENTIALS,
        httpx.Client(
            transport=httpx.MockTransport(
                lambda request: (
                    g.requests.append({k: v[0] for k, v in parse_qs(request.content.decode()).items()}),
                    g.responder(g.requests[-1]),
                )[1]
            )
        ),
    )
    reader = SignalReader(
        turns, g.signals, g.gate, make_pacer(g.worker, g.pacer_clock), client,
        calls_per_turn=5, idle_seconds=0.0, clock=lambda: g.now, jitter=lambda: 0.0,
        graph=g.graph, pool_demand=pool_demand,
    )
    assert await reader.run_turn() is True
    assert [(p["method"], p["artist"]) for p in g.artist_calls()] == [("artist.getTopTracks", missing)]
    assert set(await top_tracks_of(g, missing)) == {"song one", "song two"}
    assert await top_tracks_of(g, fresh) == {}
