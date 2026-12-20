"""Evaluador de readiness contra PostgreSQL real.

`PostgresReadinessEvaluator` es el real y corre con el rol del worker; el propietario siembra y lee. Los nombres
de artista llevan una etiqueta propia por prueba porque `artist` y `graph_artist` son compartidas.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.normalization import normalize_name, normalize_title
from melora.data.migrate import apply_migrations
from melora.lastfm import readiness_publish
from melora.lastfm.personalization_notify import PERSONALIZATION_CHANNEL
from melora.lastfm.readiness_policy import ReadinessConfig
from melora.lastfm.readiness_publish import publish_state
from melora.lastfm.readiness_store import PostgresReadinessEvaluator
from melora.lastfm.signal_store import LinkGuard
from melora.listenbrainz.graph_writer import LISTENBRAINZ_DEMAND_WINDOW
from melora.platform.config import Settings
from melora.providers.lastfm_signal_parsers import parse_loved_tracks, parse_top_artists
from tests.integration.test_signal_turns import (
    NOW,
    Harness,
    _reset_instance_state,
    loved_body,
    top_artists_body,
)

OLD = datetime(2020, 1, 1, tzinfo=NOW.tzinfo)
FAR = NOW + timedelta(days=400)
WARM_ONLY = ReadinessConfig(ready_threshold=1000)  # la misma cuenta sana se queda en `warming`
FUTURE = "now() + interval '1 day'"
STALE = "now() - interval '90 days'"


def parsed_artist_key(name: str, playcount: int = 1) -> str:
    """La clave de artista tal como la deja el lector de Last.fm (el parser real)."""
    body = top_artists_body(name)
    body["topartists"]["artist"][0]["playcount"] = str(playcount)
    return parse_top_artists(body).rows[0].artist_key


@dataclass(frozen=True, slots=True)
class EGuard(LinkGuard):
    """La guarda de señales y, a la vez, la del turno de generación (`purge_epoch` es lo que pide `TurnGuard`)."""

    purge_epoch: int = 0


class E(Harness):
    async def user(self, *, status: str = "linked", key: str | None = None) -> EGuard:
        """Con `with_turn_state`, también su fila de estado de generación: sin ella, un turno no publica nada."""
        guard = await super().user(status=status, key=key)
        if self.with_turn_state:
            await self.x(
                "INSERT INTO mix_generation_state (user_id, demand) VALUES (:u, 'none')",
                u=guard.user_id,
            )
        return EGuard(guard.user_id, guard.username_key)

    def __init__(self, owner, worker) -> None:
        super().__init__(owner, worker)
        self.with_turn_state = False
        self.tag = uuid.uuid4().hex[:8]
        self.ev = PostgresReadinessEvaluator(worker, lastfm_key_configured=lambda: True)
        self.artist_ids: list[uuid.UUID] = []
        self.track_ids: list[uuid.UUID] = []
        self.cache_keys: list[str] = []

    def name(self, label: str) -> str:
        return f"{label} {self.tag}"

    def key(self, label: str) -> str:
        return normalize_name(self.name(label))

    # --- usuarios -----------------------------------------------------------------------------------
    async def rdy(
        self,
        *,
        status: str = "linked",
        engine: str = "insufficient",
        evaluated_at: datetime | None = None,
        below: int = 0,
        with_row: bool = True,
    ) -> LinkGuard:
        guard = await self.user(status=status)
        if with_row:
            await self.x(
                "INSERT INTO personalization_readiness (user_id, engine_state, published_state, reason_code, "
                "dimensions, below_threshold_evals, evaluated_at, next_eval_at) VALUES (:u, :e, 'insufficient', "
                "'insufficient_signals', CAST('{}' AS jsonb), :b, :ev, :n)",
                u=guard.user_id,
                e=engine,
                b=below,
                ev=evaluated_at,
                n=NOW,
            )
        return guard

    async def row(self, guard: LinkGuard) -> dict:
        rows = await self.q("SELECT * FROM personalization_readiness WHERE user_id = :u", u=guard.user_id)
        return dict(rows[0]) if rows else {}

    async def dims(self, guard: LinkGuard) -> dict:
        value = (await self.row(guard))["dimensions"]
        value = json.loads(value) if isinstance(value, str) else value
        return value

    async def observed(self, guard: LinkGuard, name: str) -> float:
        return (await self.dims(guard))["dimensions"][name]["observed"]

    # --- señales de Last.fm -------------------------------------------------------------------------
    async def put_signals(self, guard: LinkGuard, rows: list[tuple[str, str, str, str, int | None]]) -> None:
        """Filas `(kind, period, artist_key, title_key, playcount)`."""
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, artist_name, "
                    "playcount, seen_pass, normalizer_version) VALUES (:u, :kind, :period, :k, :t, :k, :p, 0, 1)"
                ),
                [{"u": guard.user_id, "kind": a, "period": b, "k": c, "t": d, "p": e} for a, b, c, d, e in rows],
            )

    async def top(self, guard: LinkGuard, key: str, playcount: int, period: str = "overall") -> None:
        await self.put_signals(guard, [("top_artist", period, key, "", playcount)])

    async def sync_row(self, guard: LinkGuard, signal: str, *, observed_total: int | None = None) -> None:
        await self.x(
            "INSERT INTO lastfm_signal_sync (user_id, signal, next_due_at, last_success_at, last_outcome, "
            "observed_total) VALUES (:u, :s, :n, :n, 'ok', :o)",
            u=guard.user_id,
            s=signal,
            n=FAR,
            o=observed_total,
        )

    async def graph(self, key: str, *, similars: int = 6, tags: int = 4, similar_status: str = "ok",
                    tags_status: str = "ok", last_used: datetime = OLD) -> None:
        self.cache_keys.append(key)
        await self.x(
            "INSERT INTO graph_artist (artist_key, artist_name, normalizer_version, similar_status, "
            "tags_status, last_used_at) VALUES (:k, :k, 1, :s, :t, :l)",
            k=key,
            s=similar_status,
            t=tags_status,
            l=last_used,
        )
        for index in range(similars):
            await self.x(
                "INSERT INTO graph_similar_artist (artist_key, similar_key, similar_name, match) "
                "VALUES (:k, :s, :s, 0.5)",
                k=key,
                s=f"{key}-s{index}",
            )
        for index in range(tags):
            await self.x(
                "INSERT INTO graph_artist_tag (artist_key, tag_key, tag_name, weight) VALUES (:k, :s, :s, 10)",
                k=key,
                s=f"{key}-t{index}",
            )

    async def last_used(self, key: str) -> datetime:
        return (await self.q("SELECT last_used_at FROM graph_artist WHERE artist_key = :k", k=key))[0][
            "last_used_at"
        ]

    # --- catálogo y datos locales del usuario -------------------------------------------------------
    async def artist(self, name: str) -> uuid.UUID:
        artist_id = uuid.uuid4()
        await self.x(
            "INSERT INTO artist (id, name, name_normalized, disambiguation, normalizer_version, created_at) "
            "VALUES (:id, :n, :nn, NULL, 1, now())",
            id=artist_id,
            n=name,
            nn=normalize_name(name),
        )
        self.artist_ids.append(artist_id)
        return artist_id

    async def track(self, artist_id: uuid.UUID, title: str) -> uuid.UUID:
        track_id = uuid.uuid4()
        await self.x(
            "INSERT INTO track (id, title, title_normalized, primary_artist_id, duration_ms_canonical, isrc, "
            "version_type, explicitness, version_label, remaster_year, is_official_audio, variant_key, "
            "normalizer_version, merged_into_id, created_at) VALUES (:id, :t, :tn, :a, 200000, NULL, 'original', "
            "'explicit', '', NULL, true, :v, 1, NULL, now())",
            id=track_id,
            t=title,
            tn=normalize_title(title),
            a=artist_id,
            v=uuid.uuid4().hex,
        )
        self.track_ids.append(track_id)
        return track_id

    async def like(self, guard: LinkGuard, track_id: uuid.UUID) -> None:
        await self.x("INSERT INTO track_like (user_id, track_id) VALUES (:u, :t)", u=guard.user_id, t=track_id)

    async def follow(self, guard: LinkGuard, artist_id: uuid.UUID) -> None:
        await self.x("INSERT INTO followed_artist (user_id, artist_id) VALUES (:u, :a)", u=guard.user_id, a=artist_id)

    async def follow_external(self, guard: LinkGuard, name: str) -> None:
        await self.x(
            "INSERT INTO followed_external_artist (id, user_id, provider, browse_id, name) "
            "VALUES (:id, :u, 'youtube_music', :b, :n)",
            id=uuid.uuid4(),
            u=guard.user_id,
            b=uuid.uuid4().hex[:20],
            n=name,
        )

    async def listens(self, guard: LinkGuard, track_id: uuid.UUID, count: int, *, days_ago: int = 1) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO listen (id, user_id, client_listen_id, track_id, started_at, played_ms, "
                    "duration_ms, context_kind) VALUES (:id, :u, :c, :t, :s, 200000, 200000, 'other')"
                ),
                [
                    {
                        "id": uuid.uuid4(),
                        "u": guard.user_id,
                        "c": uuid.uuid4(),
                        "t": track_id,
                        "s": NOW - timedelta(days=days_ago, minutes=index),
                    }
                    for index in range(count)
                ],
            )

    async def count(self, table: str, guard: LinkGuard) -> int:
        return (await self.q(f"SELECT count(*) AS n FROM {table} WHERE user_id = :u", u=guard.user_id))[0]["n"]

    # --- cuenta sana con historial ------------------------------------------------------------------
    async def full_account(self, guard: LinkGuard, *, artists: int = 21, recent: int = 487, loved: int = 61) -> None:
        keys = [self.key(f"Full{index:02}") for index in range(artists)]
        rows: list[tuple[str, str, str, str, int | None]] = []
        for index, key in enumerate(keys):
            rows.append(("top_artist", "overall", key, "", 500 - 10 * index))
            rows.append(("recent_artist", "", key, "", recent // artists + (1 if index < recent % artists else 0)))
        for index in range(loved):
            rows.append(("loved", "", keys[index % artists], f"titulo{index}", None))
        await self.put_signals(guard, rows)
        for signal in ("top_artists_1month", "top_artists_overall"):
            await self.sync_row(guard, signal)
        await self.sync_row(guard, "recent", observed_total=recent)
        for key in keys:
            await self.graph(key)

    @contextlib.asynccontextmanager
    async def listening(self):
        received: list[dict] = []
        async with self.owner.connect() as connection:
            driver = (await connection.get_raw_connection()).driver_connection

            def callback(_connection, _pid, _channel, payload) -> None:
                received.append(json.loads(payload))

            await driver.add_listener(PERSONALIZATION_CHANNEL, callback)
            try:
                yield received
            finally:
                await driver.remove_listener(PERSONALIZATION_CHANNEL, callback)

    @staticmethod
    async def notes(received: list[dict], guard: LinkGuard) -> list[dict]:
        await asyncio.sleep(0.4)
        return [note for note in received if note["user_id"] == str(guard.user_id)]


@pytest.fixture
async def e(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    worker = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    harness = E(owner, worker)
    await _reset_instance_state(harness)
    try:
        yield harness
    finally:
        await harness.x("DELETE FROM app_user WHERE id = ANY(:ids)", ids=harness.user_ids)
        await harness.x("DELETE FROM track WHERE id = ANY(:ids)", ids=harness.track_ids)
        await harness.x("DELETE FROM artist WHERE id = ANY(:ids)", ids=harness.artist_ids)
        await harness.x("DELETE FROM graph_artist WHERE artist_key = ANY(:ks)", ks=harness.cache_keys)
        await _reset_instance_state(harness)
        await owner.dispose()
        await worker.dispose()


# 1. Cada consulta ejecuta con el rol del worker -----------------------------------------------------


async def test_todas_las_consultas_ejecutan_y_las_semillas_cuentan_similares_y_etiquetas_por_separado(e: E) -> None:
    g = await e.rdy()
    names = [e.name(f"Seed{i}") for i in range(5)]
    keys = [normalize_name(n) for n in names]
    for key, playcount in zip(keys, (100, 90, 80, 70, 60)):
        await e.top(g, key, playcount)
    await e.top(g, keys[0], 5, "1month")
    await e.put_signals(g, [("recent_artist", "", keys[0], "", 3), ("loved", "", keys[0], normalize_title("Uno"), None)])
    await e.sync_row(g, "recent", observed_total=3)
    await e.graph(keys[0], similars=6, tags=4)
    await e.graph(keys[1], similars=5, tags=2)
    await e.graph(keys[2], similars=4, tags=3)
    await e.graph(keys[4], similars=6, tags=4, similar_status="empty")
    artist = await e.artist(names[0])
    uno = await e.track(artist, "Uno")
    dos = await e.track(artist, "Dos")
    await e.like(g, uno)
    await e.like(g, dos)
    await e.follow(g, await e.artist(e.name("Seguido")))
    await e.follow_external(g, e.name("Externo"))
    await e.listens(g, uno, 2)
    await e.x("INSERT INTO personalization_settings (user_id, use_listening_history) VALUES (:u, true)", u=g.user_id)

    result = await e.ev.evaluate(g.user_id, NOW)

    assert result is not None
    row = await e.row(g)
    assert row["evaluated_at"] == NOW and row["engine_state"] == result.engine_state
    # s0, s1 y s4: se cuenta por filas, sin mirar el estado (s4 conserva sus filas tras un vacío espurio).
    assert await e.observed(g, "expandability") == pytest.approx(0.3)
    assert await e.observed(g, "tag_coverage") == pytest.approx(0.3)  # s0, s2 y s4
    assert await e.observed(g, "explicit_preference") == 2  # loved Uno == like Uno, más Dos
    assert await e.observed(g, "temporal_recency") == 3
    assert (await e.dims(g))["failed_prerequisites"] == list(result.failed_prerequisites)


async def test_una_semilla_en_dos_proveedores_no_se_duplica_y_su_cobertura_no_suma_entre_ellos(e: E) -> None:
    g = await e.rdy()
    key = e.key("Dos proveedores")
    await e.top(g, key, 100)
    e.cache_keys.append(key)
    for provider in ("lastfm", "listenbrainz"):
        await e.x(
            "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, similar_status, "
            "tags_status, similar_next_due_at, tags_next_due_at) VALUES (:p, :k, :k, 1, 'ok', 'ok', "
            "now() + interval '1 day', now() + interval '1 day')",
            p=provider,
            k=key,
        )
        for index in range(3):  # 3 + 3 = 6 >= 5 sumando; 3 < 5 por proveedor
            await e.x(
                "INSERT INTO graph_similar_artist (provider, artist_key, similar_key, similar_name, match) "
                "VALUES (:p, :k, :s, :s, 0.5)",
                p=provider,
                k=key,
                s=f"{key}-s{index}",
            )
        for index in range(2):  # 2 + 2 = 4 >= 3 sumando; 2 < 3 por proveedor
            await e.x(
                "INSERT INTO graph_artist_tag (provider, artist_key, tag_key, tag_name, weight) "
                "VALUES (:p, :k, :s, :s, 10)",
                p=provider,
                k=key,
                s=f"{key}-t{index}",
            )

    assert await e.ev.seed_counts(g.user_id) == (1, 0, 0)

    await e.x(
        "INSERT INTO graph_similar_artist (provider, artist_key, similar_key, similar_name, match) "
        "SELECT 'listenbrainz', :k, :k || '-extra' || n, 'x', 0.5 FROM generate_series(1, 2) n",
        k=key,
    )
    assert await e.ev.seed_counts(g.user_id) == (1, 1, 0), "con 5 en un solo proveedor sí cuenta, y una sola vez"


# 2. Aislamiento ---------------------------------------------------------------------------------------


async def test_dos_usuarios_con_datos_distintos_no_se_mezclan(e: E) -> None:
    a = await e.rdy()
    b = await e.rdy()
    a1, a2, a3 = [await e.artist(e.name(f"A{i}")) for i in (1, 2, 3)]
    b1 = await e.artist(e.name("B1"))
    for artist in (a1, a2, a3):
        await e.like(a, await e.track(artist, "Cancion"))
    track_b = await e.track(b1, "Cancion")
    await e.like(b, track_b)
    await e.listens(a, await e.track(a1, "Otra"), 4)
    await e.listens(b, track_b, 2)
    await e.follow(a, a2)
    await e.follow_external(b, e.name("Ext"))
    await e.top(a, e.key("A1"), 10)
    await e.top(b, e.key("BTop1"), 7)
    await e.top(b, e.key("BTop2"), 8)

    await e.ev.evaluate(a.user_id, NOW)
    await e.ev.evaluate(b.user_id, NOW)

    assert [await e.observed(a, n) for n in ("explicit_preference", "temporal_recency", "artist_breadth")] == [3, 4, 3]
    assert [await e.observed(b, n) for n in ("explicit_preference", "temporal_recency", "artist_breadth")] == [1, 2, 4]


# 3. Sin doble cuenta y claves que coinciden ------------------------------------------------------------


async def test_loved_y_like_de_la_misma_pista_cuentan_una_vez_con_nombres_con_acentos(e: E) -> None:
    g = await e.rdy()
    name = f"Ñandú {e.tag}"
    lastfm_name = f"ÑANDÚ {e.tag.upper()}"
    artist = await e.artist(name)
    song = await e.track(artist, "Canción Ñoña")
    other = await e.track(artist, "Otra")
    await e.like(g, song)
    await e.like(g, other)
    loved = parse_loved_tracks(loved_body((lastfm_name, "CANCIÓN ÑOÑA"))).rows[0]
    await e.put_signals(g, [("loved", "", loved.artist_key, loved.title_key, None)])
    await e.top(g, parsed_artist_key(lastfm_name, 40), 40)
    await e.listens(g, song, 35)

    await e.ev.evaluate(g.user_id, NOW)

    assert await e.observed(g, "explicit_preference") == 2, "loved == like (misma clave) y +1 por la otra pista"
    assert await e.observed(g, "affinity_depth") == 2 + 40, "40 de Last.fm (max con 35 locales) + 2 explícitas"
    assert await e.observed(g, "artist_breadth") == 1, "las claves de Last.fm y del catálogo son el mismo artista"


async def test_top_playcount_y_escuchas_locales_no_se_suman_y_el_seguido_externo_casa_por_nombre(e: E) -> None:
    g = await e.rdy()
    artist = await e.artist(f"Ñandú {e.tag}")
    await e.top(g, parsed_artist_key(f"ÑANDÚ {e.tag.upper()}", 40), 40)
    await e.listens(g, await e.track(artist, "Uno"), 35)
    await e.ev.evaluate(g.user_id, NOW)
    assert await e.observed(g, "affinity_depth") == 40, "max(40, 35), no 75"

    await e.follow_external(g, f"ñandú {e.tag}")
    await e.ev.evaluate(g.user_id, NOW)
    assert await e.observed(g, "artist_breadth") == 1, "el seguido externo es el mismo artista"
    assert await e.observed(g, "affinity_depth") == 43


# 4. Interruptor apagado ---------------------------------------------------------------------------------


async def test_con_el_interruptor_apagado_las_escuchas_no_cuentan_pero_likes_y_seguidos_si_y_no_se_borra_nada(e: E) -> None:
    g = await e.rdy()
    await e.top(g, e.key("K"), 10)
    listened = await e.track(await e.artist(e.name("L")), "Uno")
    await e.listens(g, listened, 30)
    liked_artist = await e.artist(e.name("M"))
    await e.like(g, await e.track(liked_artist, "Uno"))
    await e.like(g, await e.track(liked_artist, "Dos"))
    await e.follow(g, await e.artist(e.name("N")))
    await e.x("INSERT INTO personalization_settings (user_id, use_listening_history) VALUES (:u, true)", u=g.user_id)

    await e.ev.evaluate(g.user_id, NOW)
    assert await e.observed(g, "temporal_recency") == 30
    assert await e.observed(g, "artist_breadth") == 4  # K, L (30 escuchas), M (likes), N (seguido)

    await e.x("UPDATE personalization_settings SET use_listening_history = false WHERE user_id = :u", u=g.user_id)
    await e.ev.evaluate(g.user_id, NOW)

    assert await e.observed(g, "temporal_recency") == 0
    assert await e.observed(g, "artist_breadth") == 3  # K, M, N
    assert await e.observed(g, "explicit_preference") == 2
    assert [await e.count(t, g) for t in ("listen", "personalization_signal", "track_like", "followed_artist")] == [
        30,
        1,
        2,
        1,
    ]


# 5. Sin señales de Last.fm ------------------------------------------------------------------------------


async def test_sin_senales_de_lastfm_los_likes_solos_no_bastan_pero_el_historial_propio_si(e: E) -> None:
    g = await e.rdy()
    artist = await e.artist(e.name("Solo"))
    tracks = [await e.track(artist, f"Cancion {i}") for i in range(20)]
    for track in tracks:
        await e.like(g, track)
    await e.x("INSERT INTO personalization_settings (user_id, use_listening_history) VALUES (:u, false)", u=g.user_id)
    await e.listens(g, tracks[0], 30)

    result = await e.ev.evaluate(g.user_id, NOW)
    assert result is not None and result.engine_state == "insufficient"
    assert "lastfm_signal" in (await e.dims(g))["failed_prerequisites"]
    assert await e.observed(g, "explicit_preference") == 20

    await e.x("UPDATE personalization_settings SET use_listening_history = true WHERE user_id = :u", u=g.user_id)
    await e.ev.evaluate(g.user_id, NOW)
    assert "lastfm_signal" not in (await e.dims(g))["failed_prerequisites"], "las escuchas propias son señal"

    other = await e.rdy()
    await e.put_signals(other, [("recent_artist", "", e.key("Solo"), "", 1)])
    await e.ev.evaluate(other.user_id, NOW)
    assert "lastfm_signal" not in (await e.dims(other))["failed_prerequisites"]


# 5b. Usuario sin vínculo con Last.fm ------------------------------------------------------------------------


async def rdy_unlinked(e: E, **kwargs) -> LinkGuard:
    """Un usuario sin fila de `lastfm_link` y con su fila de readiness."""
    guard = await e.rdy(with_row=False)
    await e.x("DELETE FROM lastfm_link WHERE user_id = :u", u=guard.user_id)
    await e.x(
        "INSERT INTO personalization_readiness (user_id, engine_state, published_state, reason_code, dimensions, "
        "below_threshold_evals, evaluated_at, next_eval_at) VALUES (:u, 'insufficient', 'insufficient', "
        "'insufficient_signals', CAST('{}' AS jsonb), 0, NULL, :n)",
        u=guard.user_id,
        n=NOW,
    )
    return guard


async def test_un_usuario_sin_vinculo_con_escuchas_se_evalua_y_crea_semillas_y_demanda(e: E) -> None:
    g = await rdy_unlinked(e)
    assert await e.count("lastfm_link", g) == 0
    name = e.name("Local")
    artist = await e.artist(name)
    mbid = str(uuid.uuid4())
    await e.x(
        "INSERT INTO artist_provider_ref (artist_id, provider, external_id, confidence) "
        "VALUES (:a, 'musicbrainz', :m, 'provider_declared')",
        a=artist,
        m=mbid,
    )
    await e.listens(g, await e.track(artist, "Uno"), 7)
    e.cache_keys.append(normalize_name(name))

    result = await e.ev.evaluate(g.user_id, NOW)

    assert result is not None
    assert result.reason_code != "not_linked", "sin vínculo ya no se publica not_linked: se usan los motivos del motor"
    assert result.reason_code == "insufficient_signals"
    assert "lastfm_signal" not in result.failed_prerequisites
    assert await e.ev.seed_counts(g.user_id) == (1, 0, 0), "el artista más escuchado es semilla"
    assert (await e.row(g))["evaluated_at"] == NOW
    demand = await e.q(
        "SELECT external_id FROM graph_artist WHERE provider = 'listenbrainz' AND artist_key = :k",
        k=normalize_name(name),
    )
    assert [row["external_id"] for row in demand] == [mbid], "la semilla local deja su fila pendiente para el lector"


async def test_con_el_historial_apagado_las_semillas_no_leen_listen(e: E) -> None:
    g = await rdy_unlinked(e)
    track = await e.track(await e.artist(e.name("Local")), "Uno")
    await e.listens(g, track, 7)
    await e.x("INSERT INTO personalization_settings (user_id, use_listening_history) VALUES (:u, false)", u=g.user_id)
    statements: list[str] = []

    def record(_connection, _cursor, statement, *_rest) -> None:
        statements.append(statement)

    event.listen(e.worker.sync_engine, "before_cursor_execute", record)
    try:
        await e.ev.evaluate(g.user_id, NOW)
        assert await e.ev.seed_counts(g.user_id) == (0, 0, 0)
    finally:
        event.remove(e.worker.sync_engine, "before_cursor_execute", record)
    assert not any("FROM listen " in statement and "CAST" not in statement for statement in statements), (
        "ninguna consulta lee `listen` sin la guarda del interruptor"
    )
    await e.x("UPDATE personalization_settings SET use_listening_history = true WHERE user_id = :u", u=g.user_id)
    assert await e.ev.seed_counts(g.user_id) == (1, 0, 0)


async def test_la_cobertura_no_cuenta_filas_de_lastfm_cuando_esta_en_pro_required(e: E) -> None:
    g = await rdy_unlinked(e)
    key = e.key("Viejo")
    await e.top(g, key, 100)
    await e.graph(key, similars=6, tags=4)  # filas de Last.fm (proveedor por defecto)
    assert await e.ev.seed_counts(g.user_id) == (1, 1, 1)

    await e.x("UPDATE lastfm_instance_state SET pro_required_since = now(), pro_probe_due_at = now() WHERE id = 1")
    try:
        assert await e.ev.seed_counts(g.user_id) == (1, 0, 0), "sin Pro, las filas viejas de Last.fm no cuentan"
        await e.x(
            "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, similar_status, "
            "tags_status, similar_next_due_at, tags_next_due_at) VALUES ('listenbrainz', :k, :k, 1, 'ok', 'ok', "
            "now() + interval '1 day', now() + interval '1 day')",
            k=key,
        )
        for index in range(5):
            await e.x(
                "INSERT INTO graph_similar_artist (provider, artist_key, similar_key, similar_name, match) "
                "VALUES ('listenbrainz', :k, :s, :s, 0.5)",
                k=key,
                s=f"{key}-lb{index}",
            )
        assert await e.ev.seed_counts(g.user_id) == (1, 1, 0), "ListenBrainz sí se lee"
    finally:
        await e.x(
            "UPDATE lastfm_instance_state SET pro_required_since = NULL, pro_probe_due_at = NULL WHERE id = 1"
        )
        await e.x("DELETE FROM graph_artist WHERE provider = 'listenbrainz' AND artist_key = :k", k=key)


async def _listenbrainz_seed(e: E, key: str, *, similar_due: str | None, tags_due: str | None) -> None:
    """Fila de ListenBrainz respondida, con 5 similares y 3 etiquetas; los plazos son expresiones SQL o NULL."""
    await e.x(
        "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, similar_status, "
        f"tags_status, similar_next_due_at, tags_next_due_at) VALUES ('listenbrainz', :k, :k, 1, 'ok', 'ok', "
        f"{similar_due or 'NULL'}, {tags_due or 'NULL'})",
        k=key,
    )
    for index in range(5):
        await e.x(
            "INSERT INTO graph_similar_artist (provider, artist_key, similar_key, similar_name, match) "
            "VALUES ('listenbrainz', :k, :s, :s, 0.5)",
            k=key,
            s=f"{key}-lb{index}",
        )
    for index in range(3):
        await e.x(
            "INSERT INTO graph_artist_tag (provider, artist_key, tag_key, tag_name, weight) "
            "VALUES ('listenbrainz', :k, :s, :s, 10)",
            k=key,
            s=f"{key}-lbt{index}",
        )


async def _cleanup_listenbrainz(e: E, key: str) -> None:
    await e.x("DELETE FROM graph_artist WHERE provider = 'listenbrainz' AND artist_key = :k", k=key)
    await e.x("UPDATE lastfm_instance_state SET pro_required_since = NULL, pro_probe_due_at = NULL WHERE id = 1")


async def _probed(e: E, user_id: uuid.UUID, key: str) -> bool:
    async with e.worker.connect() as connection:
        seeds = await e.ev._read_seeds(connection, user_id)
    assert seeds.keys == [key]
    return seeds.probed == 1


async def test_las_filas_de_listenbrainz_cuentan_vigentes_y_no_pasada_la_gracia_y_las_de_lastfm_viejas_si(e: E) -> None:
    g = await rdy_unlinked(e)
    key = e.key("Caduca")
    await e.top(g, key, 100)
    await e.x("UPDATE lastfm_instance_state SET pro_required_since = now(), pro_probe_due_at = now() WHERE id = 1")
    try:
        await _listenbrainz_seed(e, key, similar_due="now() + interval '1 day'", tags_due="now() + interval '1 day'")
        assert await e.ev.seed_counts(g.user_id) == (1, 1, 1), "vigentes: cuentan"
        assert await _probed(e, g.user_id, key)

        await e.x(
            "UPDATE graph_artist SET similar_next_due_at = now() - interval '59 days' WHERE provider = 'listenbrainz' "
            "AND artist_key = :k",
            k=key,
        )
        assert await e.ev.seed_counts(g.user_id) == (1, 1, 1), "dentro de la gracia siguen contando"

        await e.x(
            "UPDATE graph_artist SET similar_next_due_at = now() - interval '61 days' WHERE provider = 'listenbrainz' "
            "AND artist_key = :k",
            k=key,
        )
        assert await e.ev.seed_counts(g.user_id) == (1, 0, 1), "similares caducados no cuentan; las etiquetas siguen"
        assert not await _probed(e, g.user_id, key), "una fila con similares caducados no está sondeada"

        await e.x(
            "UPDATE graph_artist SET tags_next_due_at = now() - interval '61 days' WHERE provider = 'listenbrainz' "
            "AND artist_key = :k",
            k=key,
        )
        assert await e.ev.seed_counts(g.user_id) == (1, 0, 0), "etiquetas caducadas no cuentan"

        await e.x(
            "UPDATE graph_artist SET similar_next_due_at = NULL, tags_next_due_at = NULL WHERE provider = 'listenbrainz' "
            "AND artist_key = :k",
            k=key,
        )
        assert await e.ev.seed_counts(g.user_id) == (1, 0, 0), "un plazo NULL cuenta como caducado"
    finally:
        await _cleanup_listenbrainz(e, key)


async def test_las_filas_de_lastfm_con_plazo_viejo_siguen_contando_y_sondeando_si_lastfm_es_legible(e: E) -> None:
    g = await rdy_unlinked(e)
    key = e.key("LastfmViejo")
    await e.top(g, key, 100)
    await e.graph(key, similars=6, tags=4)
    await e.x(
        "UPDATE graph_artist SET similar_next_due_at = now() - interval '400 days', "
        "tags_next_due_at = now() - interval '400 days' WHERE provider = 'lastfm' AND artist_key = :k",
        k=key,
    )
    assert await e.ev.seed_counts(g.user_id) == (1, 1, 1)
    assert await _probed(e, g.user_id, key)


async def test_una_fila_sondeada_de_lastfm_no_cuenta_como_sondeada_si_lastfm_no_es_legible(e: E) -> None:
    g = await rdy_unlinked(e)
    key = e.key("SinPro")
    await e.top(g, key, 100)
    await e.graph(key, similars=6, tags=4)
    assert await _probed(e, g.user_id, key)
    await e.x("UPDATE lastfm_instance_state SET pro_required_since = now(), pro_probe_due_at = now() WHERE id = 1")
    try:
        assert not await _probed(e, g.user_id, key)
    finally:
        await e.x("UPDATE lastfm_instance_state SET pro_required_since = NULL, pro_probe_due_at = NULL WHERE id = 1")


# 6. `ready` sólo con un mix publicado -------------------------------------------------------------


async def _seed_mix(e: E, guard: LinkGuard, *, generation: int = 1, with_item: bool = True) -> uuid.UUID:
    mix_id = uuid.uuid4()
    await e.x(
        "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at) "
        "VALUES (:id, :u, 'discovery', 0, :g, now(), false, now())",
        id=mix_id,
        u=guard.user_id,
        g=generation,
    )
    if with_item:
        track_id = await e.track(await e.artist(e.name("MixArtist")), e.name("MixTrack"))
        await e.x(
            "INSERT INTO mix_item (mix_id, generation, position, track_id) VALUES (:m, :g, 0, :t)",
            m=mix_id,
            g=generation,
            t=track_id,
        )
    return mix_id


async def test_motor_ready_con_mix_publica_ready_avisa_y_al_borrar_el_mix_vuelve_a_warming(e: E) -> None:
    g = await e.rdy()
    await e.full_account(g)
    await e.ev.evaluate(g.user_id, NOW)
    row = await e.row(g)
    assert (row["published_state"], row["reason_code"]) == ("warming", "initial_generation_pending")

    await _seed_mix(e, g)
    async with e.listening() as received:
        await e.ev.evaluate(g.user_id, NOW)
        assert await e.notes(received, g) == [{"user_id": str(g.user_id), "state": "ready", "reason_code": "ready"}]
    row = await e.row(g)
    assert (row["engine_state"], row["published_state"], row["reason_code"]) == ("ready", "ready", "ready")

    await e.x("DELETE FROM mix WHERE user_id = :u", u=g.user_id)
    await e.ev.evaluate(g.user_id, NOW)
    row = await e.row(g)
    assert (row["published_state"], row["reason_code"]) == ("warming", "initial_generation_pending")


async def test_un_mix_sin_items_en_su_generacion_actual_no_cuenta_como_publicado(e: E) -> None:
    g = await e.rdy()
    await e.full_account(g)
    await _seed_mix(e, g, generation=0, with_item=False)
    await e.ev.evaluate(g.user_id, NOW)
    row = await e.row(g)
    assert (row["published_state"], row["reason_code"]) == ("warming", "initial_generation_pending")


async def test_publish_state_directo_solo_escribe_y_avisa_si_cambia(e: E) -> None:
    g = await e.rdy(engine="ready")
    await _seed_mix(e, g)
    async with e.listening() as received:
        async with e.worker.begin() as connection:
            assert await publish_state(connection, g.user_id) == ("ready", "ready")
        async with e.worker.begin() as connection:
            assert await publish_state(connection, g.user_id) is None
        assert await e.notes(received, g) == [{"user_id": str(g.user_id), "state": "ready", "reason_code": "ready"}]
    assert (await e.row(g))["published_state"] == "ready"


async def test_motor_ready_sin_mix_publica_warming_initial_generation_pending_y_nunca_ready(e: E) -> None:
    g = await e.rdy()
    await e.full_account(g)

    result = await e.ev.evaluate(g.user_id, NOW)

    row = await e.row(g)
    assert result is not None and result.engine_state == "ready"
    assert (row["engine_state"], row["published_state"], row["reason_code"]) == (
        "ready",
        "warming",
        "initial_generation_pending",
    )
    assert row["published_state"] != "ready", "sin mix publicado nunca es ready"
    check = await e.q(
        "SELECT pg_get_constraintdef(oid) AS definition FROM pg_constraint "
        "WHERE conname = 'ck_personalization_readiness_reason_code'"
    )
    assert "initial_generation_pending" in check[0]["definition"]


# 7. NOTIFY ------------------------------------------------------------------------------------------------


async def test_notify_llega_al_cambiar_lo_publicado_incluida_la_primera_evaluacion_y_no_si_no_cambia(e: E) -> None:
    g = await e.rdy()
    await e.full_account(g)
    warm = PostgresReadinessEvaluator(e.worker, WARM_ONLY, lastfm_key_configured=lambda: True)
    async with e.listening() as received:
        await warm.evaluate(g.user_id, NOW)
        first = await e.notes(received, g)
        assert first == [{"user_id": str(g.user_id), "state": "warming", "reason_code": "warming"}]

        await warm.evaluate(g.user_id, NOW)
        assert await e.notes(received, g) == first, "reevaluación igual: no avisa"

        await e.ev.evaluate(g.user_id, NOW)  # motor ready: se publica warming/initial_generation_pending
        after_ready = await e.notes(received, g)
        assert after_ready[1:] == [{"user_id": str(g.user_id), "state": "warming", "reason_code": "initial_generation_pending"}]

        await e.ev.evaluate(g.user_id, NOW)
        assert await e.notes(received, g) == after_ready


async def test_primera_evaluacion_igual_a_la_fila_sembrada_no_avisa(e: E) -> None:
    g = await e.rdy()
    await e.top(g, e.key("Unico"), 5)
    async with e.listening() as received:
        result = await e.ev.evaluate(g.user_id, NOW)
        assert result is not None and (result.published_state, result.reason_code) == (
            "insufficient",
            "insufficient_signals",
        )
        assert await e.notes(received, g) == []


async def test_dos_evaluaciones_simultaneas_se_serializan_y_solo_una_avisa(e: E) -> None:
    g = await e.rdy()
    await e.full_account(g)
    warm = PostgresReadinessEvaluator(e.worker, WARM_ONLY, lastfm_key_configured=lambda: True)
    async with e.listening() as received:
        await asyncio.gather(warm.evaluate(g.user_id, NOW), warm.evaluate(g.user_id, NOW))
        assert len(await e.notes(received, g)) == 1


async def test_el_notify_no_sale_si_la_transaccion_se_revierte(e: E, monkeypatch: pytest.MonkeyPatch) -> None:
    g = await e.rdy()
    await e.full_account(g)
    real = readiness_publish.notify_status_changed

    async def notify_then_fail(*args, **kwargs) -> None:
        await real(*args, **kwargs)
        raise RuntimeError("boom")

    monkeypatch.setattr(readiness_publish, "notify_status_changed", notify_then_fail)
    before = await e.row(g)
    async with e.listening() as received:
        with pytest.raises(RuntimeError):
            await e.ev.evaluate(g.user_id, NOW)
        assert await e.notes(received, g) == []
    assert await e.row(g) == before, "la escritura se deshizo con el aviso"


# 8. Plazos --------------------------------------------------------------------------------------------------


async def test_plazos_cada_turno_hasta_el_barrido_inicial_y_luego_seis_horas(e: E) -> None:
    g = await e.rdy()
    key = e.key("Semilla")
    await e.top(g, key, 20)

    await e.ev.evaluate(g.user_id, NOW)
    row = await e.row(g)
    assert row["initial_sweep_done_at"] is None, "sin top_artists leídos"

    await e.sync_row(g, "top_artists_1month")
    await e.sync_row(g, "top_artists_overall")
    await e.ev.evaluate(g.user_id, NOW)
    row = await e.row(g)
    assert row["initial_sweep_done_at"] is None, "la semilla aún no está sondeada"
    # Sin barrido hecho, sólo un turno con llamadas evalúa antes de `next_eval_at`.
    assert await e.ev.evaluate_if_due(g.user_id, NOW) is None
    assert await e.ev.evaluate_if_due(g.user_id, NOW, reads_made=True) is not None

    await e.graph(key)
    await e.ev.evaluate(g.user_id, NOW)
    row = await e.row(g)
    assert row["initial_sweep_done_at"] == NOW and row["next_eval_at"] == NOW + timedelta(hours=6)

    later = NOW + timedelta(hours=7)
    await e.ev.evaluate(g.user_id, later)
    row = await e.row(g)
    assert row["initial_sweep_done_at"] == NOW, "no se mueve"
    assert row["next_eval_at"] == later + timedelta(hours=6)

    assert await e.ev.evaluate_if_due(g.user_id, later + timedelta(hours=1)) is None
    assert (await e.row(g))["evaluated_at"] == later
    assert await e.ev.evaluate_if_due(g.user_id, later + timedelta(hours=6)) is not None


async def _insert_listenbrainz_pending_row(e: E, key: str) -> None:
    """Fila de ListenBrainz como la deja la demanda: con MBID y estados nulos, reclamable."""
    e.cache_keys.append(key)
    await e.x(
        "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, external_id, last_used_at) "
        "VALUES ('listenbrainz', :k, :k, 1, :m, now())",
        k=key,
        m=str(uuid.uuid4()),
    )


async def test_con_semillas_pendientes_el_plazo_es_de_quince_minutos_y_sondeadas_vuelve_a_seis_horas(e: E) -> None:
    g = await e.rdy()
    key = e.key("Pendiente")
    await e.top(g, key, 20)
    await _insert_listenbrainz_pending_row(e, key)

    await e.ev.evaluate(g.user_id, NOW)
    row = await e.row(g)
    assert row["engine_state"] != "ready"
    assert row["next_eval_at"] == NOW + timedelta(minutes=15), "semilla sin sondear: se reevalúa a los 15 min"

    await e.x(
        "UPDATE graph_artist SET similar_status = 'ok', tags_status = 'ok' "
        "WHERE provider = 'listenbrainz' AND artist_key = :k",
        k=key,
    )
    await e.ev.evaluate(g.user_id, NOW)
    row = await e.row(g)
    assert row["engine_state"] != "ready"
    assert row["next_eval_at"] == NOW + timedelta(hours=6), "sondeada: vuelve al plazo normal"


@pytest.mark.parametrize(
    ("has_mbid", "similar_claim", "tags_claim", "tags_status", "last_used", "expected"),
    [
        (True, "NULL", "NULL", "NULL", "now()", timedelta(minutes=15)),  # reclamable: el lector aún puede responder
        (False, "NULL", "NULL", "NULL", "now()", timedelta(hours=6)),  # fila retirada (MBID ambiguo): no se reclama
        (True, FUTURE, FUTURE, "NULL", "now()", timedelta(hours=6)),  # aplazada tras un fallo de fila
        (True, "NULL", "NULL", "NULL", STALE, timedelta(minutes=15)),  # la evaluación renueva la demanda
        # Sólo lo pendiente es `similar` y está aplazado; `tags` ya respondió. Cruzar columnas lo haría reclamable.
        (True, FUTURE, "NULL", "'ok'", "now()", timedelta(hours=6)),
        # En vuelo o limitada por un fallo del proveedor: el arrendamiento (1 h) aún cuenta como pendiente.
        (True, "now() + interval '50 minutes'", "now() + interval '50 minutes'", "NULL", "now()", timedelta(minutes=15)),
    ],
    ids=["reclamable", "sin_mbid", "aplazada", "demanda_vieja_renovada", "solo_similar_aplazada", "arrendada_una_hora"],
)
async def test_una_fila_pendiente_de_listenbrainz_solo_cuenta_si_el_lector_puede_reclamarla(
    e: E, has_mbid: bool, similar_claim: str, tags_claim: str, tags_status: str, last_used: str, expected: timedelta
) -> None:
    g = await e.rdy()
    key = e.key("PendienteLb")
    await e.top(g, key, 20)
    e.cache_keys.append(key)
    await e.x(
        "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, external_id, "
        "similar_claimed_until, tags_claimed_until, tags_status, last_used_at) VALUES "
        f"('listenbrainz', :k, :k, 1, :m, {similar_claim}, {tags_claim}, {tags_status}, {last_used})",
        k=key,
        m=str(uuid.uuid4()) if has_mbid else None,
    )

    await e.ev.evaluate(g.user_id, NOW)

    row = await e.row(g)
    assert row["engine_state"] == "insufficient"
    assert row["next_eval_at"] == NOW + expected
    if last_used == STALE:
        renewed = await e.q(
            "SELECT last_used_at FROM graph_artist WHERE provider = 'listenbrainz' AND artist_key = :k", k=key
        )
        assert NOW - LISTENBRAINZ_DEMAND_WINDOW <= renewed[0]["last_used_at"] <= NOW, "la demanda quedó vigente"


async def test_una_semilla_sin_fila_pedible_no_es_pendiente_y_el_plazo_es_de_seis_horas(e: E) -> None:
    no_row = await e.rdy()
    await e.top(no_row, e.key("SinFila"), 20)  # sin fila en graph_artist ni MBID: nada puede llegar

    unreadable = await e.rdy()
    key = e.key("NoPedible")
    await e.top(unreadable, key, 20)
    await e.graph(key, similars=0, tags=0, similar_status=None, tags_status=None)
    no_key = PostgresReadinessEvaluator(e.worker, lastfm_key_configured=lambda: False)  # Last.fm no se puede pedir

    await e.ev.evaluate(no_row.user_id, NOW)
    await no_key.evaluate(unreadable.user_id, NOW)
    for user in (no_row, unreadable):
        row = await e.row(user)
        assert row["engine_state"] == "insufficient"
        assert row["next_eval_at"] == NOW + timedelta(hours=6)


async def test_en_warming_con_una_semilla_pendiente_el_plazo_sigue_en_seis_horas(e: E) -> None:
    g = await e.rdy(engine="warming", evaluated_at=NOW - timedelta(hours=1))
    key = e.key("PendienteWarming")
    await e.top(g, key, 5)
    await _insert_listenbrainz_pending_row(e, key)

    await e.ev.evaluate(g.user_id, NOW)
    row = await e.row(g)
    assert row["engine_state"] == "warming", "la histéresis conserva warming en la primera evaluación baja"
    assert row["next_eval_at"] == NOW + timedelta(hours=6), "15 min acelerarían la bajada"


async def test_una_fila_de_lastfm_sin_responder_no_mantiene_la_cadencia_de_quince_minutos(e: E) -> None:
    g = await e.rdy()
    key = e.key("LastfmSinResponder")
    await e.top(g, key, 20)
    await e.graph(key, similars=0, tags=0, similar_status=None, tags_status=None)

    await e.ev.evaluate(g.user_id, NOW)
    assert (await e.row(g))["next_eval_at"] == NOW + timedelta(hours=6)

    await e.ev.evaluate(g.user_id, NOW, stalled_seeds=frozenset({key}))
    assert (await e.row(g))["next_eval_at"] == NOW + timedelta(hours=6)


# 9. Vínculo ----------------------------------------------------------------------------------------------------


async def test_con_auth_error_se_evalua_y_sin_fila_no_se_escribe_ni_recrea_la_fila(e: E) -> None:
    broken = await e.rdy(status="auth_error", engine="warming", evaluated_at=NOW - timedelta(hours=1))
    await e.top(broken, e.key("X"), 9)
    assert await e.ev.evaluate(broken.user_id, NOW) is not None
    assert (await e.row(broken))["evaluated_at"] == NOW

    unlinked = await e.rdy()
    await e.x("DELETE FROM personalization_readiness WHERE user_id = :u", u=unlinked.user_id)
    await e.x("DELETE FROM lastfm_link WHERE user_id = :u", u=unlinked.user_id)
    assert await e.ev.evaluate(unlinked.user_id, NOW) is None
    assert await e.row(unlinked) == {}

    no_row = await e.rdy(with_row=False)
    assert await e.ev.evaluate(no_row.user_id, NOW) is None
    assert await e.row(no_row) == {}


# 10. Histéresis -------------------------------------------------------------------------------------------------


async def test_bajar_de_estado_tarda_dos_evaluaciones_y_el_contador_se_persiste(e: E) -> None:
    g = await e.rdy(engine="warming", evaluated_at=NOW - timedelta(hours=1))
    await e.top(g, e.key("Poco"), 5)  # hay señal, pero faltan semillas con similares: insufficient en bruto

    await e.ev.evaluate(g.user_id, NOW)
    row = await e.row(g)
    assert (row["engine_state"], row["below_threshold_evals"]) == ("warming", 1)

    await e.ev.evaluate(g.user_id, NOW)
    row = await e.row(g)
    assert (row["engine_state"], row["below_threshold_evals"]) == ("insufficient", 0)
    assert (row["published_state"], row["reason_code"]) == ("insufficient", "insufficient_signals")


# 11. last_used_at ------------------------------------------------------------------------------------------------


async def test_solo_sube_last_used_at_de_las_diez_semillas_de_ese_usuario(e: E) -> None:
    a = await e.rdy()
    b = await e.rdy()
    a_keys = [e.key(f"A{i:02}") for i in range(12)]
    b_key = e.key("B")
    for index, key in enumerate(a_keys):
        await e.top(a, key, 100 - index)
        await e.graph(key)
    await e.top(b, b_key, 50)
    await e.graph(b_key)

    await e.ev.evaluate(a.user_id, NOW)

    # Truncado al día, para que ninguna igualdad con `evaluated_at` agrupe las semillas de un usuario.
    today = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    assert [await e.last_used(k) for k in a_keys[:10]] == [today] * 10
    assert [await e.last_used(k) for k in (*a_keys[10:], b_key)] == [OLD] * 3


# 12. De extremo a extremo --------------------------------------------------------------------------------------------


async def test_un_turno_del_lector_con_evaluador_real_deja_la_fila_evaluada(e: E) -> None:
    from urllib.parse import parse_qs

    import httpx

    from melora.providers.lastfm_client import LastFmClient
    from melora.worker.signal_reader import SignalReader
    from tests.integration.pacer_support import make_pacer
    from tests.integration.test_signal_turns import _CREDENTIALS, default_responder

    g = await e.rdy()

    def handler(request: httpx.Request) -> httpx.Response:
        return default_responder({k: v[0] for k, v in parse_qs(request.content.decode()).items()})

    reader = SignalReader(
        e.turns,
        e.signals,
        e.gate,
        make_pacer(e.worker, e.pacer_clock),
        LastFmClient(_CREDENTIALS, httpx.Client(transport=httpx.MockTransport(handler))),
        calls_per_turn=1,
        idle_seconds=0.0,
        clock=lambda: NOW,
        jitter=lambda: 0.0,
        readiness=e.ev,
    )
    for _ in range(3):
        await reader.run_turn()
        if (await e.row(g))["evaluated_at"] is not None:
            break

    row = await e.row(g)
    assert row["evaluated_at"] == NOW
    assert row["dimensions"] not in ({}, "{}"), "la evaluación escribió el desglose"


# 13. Cuenta con historial -------------------------------------------------------------------------------------------------


async def test_cuenta_tipo_owner_sin_forzar(e: E) -> None:
    g = await e.rdy()
    await e.full_account(g, artists=21, recent=487, loved=61)

    result = await e.ev.evaluate_if_due(g.user_id, NOW)

    row = await e.row(g)
    dims = await e.dims(g)
    print(
        "\nOWNER-LIKE",
        json.dumps(
            {
                "engine_state": row["engine_state"],
                "published_state": row["published_state"],
                "reason_code": row["reason_code"],
                "coverage": str(row["coverage"]),
                "initial_sweep_done_at": str(row["initial_sweep_done_at"]),
                "next_eval_at": str(row["next_eval_at"]),
                "dimensions": dims,
            },
            indent=1,
        ),
    )
    assert result is not None


async def test_cruzar_a_ready_deja_demanda_initial_una_sola_vez(e: E) -> None:
    g = await e.rdy()
    await e.full_account(g)
    await e.x("DELETE FROM mix_generation_state WHERE user_id = :u", u=g.user_id)

    await e.ev.evaluate(g.user_id, NOW)

    assert (await e.row(g))["engine_state"] == "ready"
    rows = await e.q("SELECT demand FROM mix_generation_state WHERE user_id = :u", u=g.user_id)
    assert [r["demand"] for r in rows] == ["initial"]

    await e.x("UPDATE mix_generation_state SET demand = 'none' WHERE user_id = :u", u=g.user_id)
    await e.ev.evaluate(g.user_id, NOW)  # ya era `ready`: no es un cruce
    rows = await e.q("SELECT demand FROM mix_generation_state WHERE user_id = :u", u=g.user_id)
    assert [r["demand"] for r in rows] == ["none"]


# 13. Demanda sin usuario de ListenBrainz -------------------------------------------------------------------------


async def _artist_with_mbid(e: E, name: str, mbid: str, disambiguation: str | None = None) -> None:
    artist_id = uuid.uuid4()
    await e.x(
        "INSERT INTO artist (id, name, name_normalized, disambiguation, normalizer_version, created_at) "
        "VALUES (:id, :n, :nn, :d, 1, now())",
        id=artist_id,
        n=name,
        nn=normalize_name(name),
        d=disambiguation,
    )
    e.artist_ids.append(artist_id)
    await e.x(
        "INSERT INTO artist_provider_ref (artist_id, provider, external_id, confidence) "
        "VALUES (:a, 'musicbrainz', :m, 'provider_declared')",
        a=artist_id,
        m=mbid,
    )


async def test_las_semillas_con_mbid_dejan_filas_pendientes_que_no_cuentan_como_grafo_conocido(e: E) -> None:
    from melora.personalization.generation_snapshot_store import _read_similar, _read_similar_known

    g = await e.rdy()
    with_graph = e.name("ConGrafo")
    without_graph = e.name("SinGrafo")
    homonym = e.name("Homonimo")
    unknown = e.name("SinMbid")
    keys = {n: normalize_name(n) for n in (with_graph, without_graph, homonym, unknown)}
    for playcount, name in zip((100, 90, 80, 70), keys):
        await e.top(g, keys[name], playcount)
    mbids = {name: str(uuid.uuid4()) for name in (with_graph, without_graph)}
    await _artist_with_mbid(e, with_graph, mbids[with_graph])
    await _artist_with_mbid(e, without_graph, mbids[without_graph])
    await _artist_with_mbid(e, homonym, str(uuid.uuid4()), "uno")
    await _artist_with_mbid(e, homonym, str(uuid.uuid4()), "otro")
    await e.graph(keys[with_graph], similars=6, tags=4)  # el único respondido (Last.fm)
    e.cache_keys.extend(keys.values())
    before = await e.ev.seed_counts(g.user_id)

    await e.ev.evaluate(g.user_id, NOW)

    rows = {
        r["artist_key"]: r
        for r in await e.q(
            "SELECT artist_key, artist_name, external_id, similar_status, tags_status, top_tracks_status, "
            "similar_next_due_at FROM graph_artist WHERE provider = 'listenbrainz' AND artist_key = ANY(:ks)",
            ks=list(keys.values()),
        )
    }
    assert set(rows) == {keys[with_graph], keys[without_graph]}, "sólo las semillas con un MBID sin ambigüedad"
    pending = rows[keys[without_graph]]
    assert pending["external_id"] == mbids[without_graph] and pending["artist_name"] == keys[without_graph]
    assert pending["similar_status"] is None and pending["tags_status"] is None
    assert pending["top_tracks_status"] is None and pending["similar_next_due_at"] is None
    assert await e.ev.seed_counts(g.user_id) == before == (4, 1, 1), "una fila pendiente no suma cobertura"
    async with e.owner.connect() as connection:
        both = ("lastfm", "listenbrainz")
        similar, contributing = await _read_similar(connection, list(keys.values()), both)
        assert contributing == ("lastfm",), "una fila pendiente sin hijas no aporta"
        known = await _read_similar_known(connection, list(keys.values()), both)
    assert known == {keys[with_graph]}

    await e.ev.evaluate(g.user_id, NOW)  # idempotente
    assert len(await e.q("SELECT 1 FROM graph_artist WHERE provider = 'listenbrainz' AND artist_key = ANY(:ks)",
                         ks=list(keys.values()))) == 2


async def test_la_demanda_no_pisa_una_fila_de_listenbrainz_ya_respondida_con_el_mismo_mbid(e: E) -> None:
    g = await e.rdy()
    name = e.name("Aprendido")
    key = normalize_name(name)
    await e.top(g, key, 100)
    learned = str(uuid.uuid4())
    await _artist_with_mbid(e, name, learned)  # el catálogo coincide con lo guardado
    e.cache_keys.append(key)
    await e.x(
        "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, external_id, "
        "similar_status) VALUES ('listenbrainz', :k, :k, 1, :m, 'ok')",
        k=key,
        m=learned,
    )

    await e.ev.evaluate(g.user_id, NOW)

    row = (await e.q("SELECT external_id, similar_status FROM graph_artist WHERE provider = 'listenbrainz' "
                     "AND artist_key = :k", k=key))[0]
    assert (row["external_id"], row["similar_status"]) == (learned, "ok")


async def test_la_demanda_retira_una_fila_cuyo_mbid_guardado_choca_con_el_catalogo(e: E) -> None:
    g = await e.rdy()
    name = e.name("Choque")
    key = normalize_name(name)
    await e.top(g, key, 100)
    await _artist_with_mbid(e, name, str(uuid.uuid4()))  # el catálogo dice otro MBID
    e.cache_keys.append(key)
    await e.x(
        "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, external_id, "
        "similar_status) VALUES ('listenbrainz', :k, :k, 1, :m, 'ok')",
        k=key,
        m=str(uuid.uuid4()),
    )

    await e.ev.evaluate(g.user_id, NOW)

    row = (await e.q("SELECT external_id, similar_status FROM graph_artist WHERE provider = 'listenbrainz' "
                     "AND artist_key = :k", k=key))[0]
    assert (row["external_id"], row["similar_status"]) == (None, None)


async def test_el_mapa_trata_lo_aprendido_como_una_fuente_mas_y_no_elige_entre_homonimos(e: E) -> None:
    from melora.listenbrainz.mbid_map import resolve_mbids

    learned_name, plain_name, homonym_name = e.name("Aprendido2"), e.name("Plano"), e.name("Homonimo2")
    learned_key, plain_key, homonym_key = (normalize_name(n) for n in (learned_name, plain_name, homonym_name))
    catalog_mbid, learned_mbid, plain_mbid = (str(uuid.uuid4()) for _ in range(3))
    await _artist_with_mbid(e, learned_name, catalog_mbid)
    await _artist_with_mbid(e, plain_name, plain_mbid)
    await _artist_with_mbid(e, homonym_name, str(uuid.uuid4()), "uno")
    await _artist_with_mbid(e, homonym_name, str(uuid.uuid4()), "otro")
    e.cache_keys.append(learned_key)
    await e.x(
        "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version, external_id) "
        "VALUES ('listenbrainz', :k, :k, 1, :m)",
        k=learned_key,
        m=learned_mbid,
    )

    async with e.worker.connect() as connection:
        resolved = await resolve_mbids(connection, [learned_key, plain_key, homonym_key, e.key("Nadie")])

    assert resolved == {plain_key: plain_mbid}, "lo guardado choca con el catálogo: homónimos, sin MBID"
