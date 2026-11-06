"""Resolucion de canales con MusicBrainz (M10 S27) contra PostgreSQL real (`melora_ci`).

Todo corre con el motor del rol `melora_worker` (`create_worker_engine`), de modo que
los permisos de `musicbrainz_lookup` y `artist_provider_ref` se prueban de verdad.
El adaptador de MusicBrainz es un doble: no hay red.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from melora.data.advisory_lock import try_acquire_musicbrainz_consumer_lock
from melora.data.engine import create_worker_engine
from melora.data.migrate import apply_migrations
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from melora.providers.musicbrainz import MbidResult, MbidStatus, MusicBrainzAdapter
from melora.worker.musicbrainz_resolution import (
    LinkOutcome,
    TurnKind,
    resolve_next_lookup,
    run_musicbrainz_loop,
)
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from tests.integration.test_external_artists_t4 import (
    _EXTERNAL,
    _TRUNCATE,
    _Provider,
    _call,
    _channel,
    _owner,
    _ref,
    _seed_artist,
    _session,
)

_MBID = "11111111-2222-3333-4444-555555555555"
_OTHER_MBID = "99999999-8888-7777-6666-555555555555"


class _FakeMusicBrainz:
    def __init__(self, result: MbidResult) -> None:
        self._result = result
        self.calls: list[str] = []

    async def artist_for_channel(self, channel_id: str) -> MbidResult:
        self.calls.append(channel_id)
        return self._result


def _resolved(mbid: str = _MBID) -> _FakeMusicBrainz:
    return _FakeMusicBrainz(MbidResult(MbidStatus.RESOLVED, mbid=mbid))


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner(test_db_env, _TRUNCATE)
    await _owner(test_db_env, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    yield
    await _owner(test_db_env, _TRUNCATE)


@pytest.fixture
async def engine(test_db_env: Settings):
    worker_engine = create_worker_engine(test_db_env)
    yield worker_engine
    await worker_engine.dispose()


async def _lookup(
    settings: Settings,
    channel_id: str,
    *,
    status: str = "pending",
    attempts: int = 0,
    due: bool = True,
    mbid: str | None = None,
) -> None:
    await _owner(
        settings,
        "INSERT INTO musicbrainz_lookup (channel_id, status, mbid, attempts, next_attempt_at) "
        "VALUES (:c, :s, CAST(:m AS uuid), :a, now() + CAST(:delta AS interval))",
        {
            "c": channel_id,
            "s": status,
            "m": mbid,
            "a": attempts,
            "delta": timedelta(minutes=-1) if due else timedelta(days=1),
        },
    )


async def _row(settings: Settings, channel_id: str):
    rows = await _owner(
        settings,
        "SELECT status, CAST(mbid AS text), attempts, next_attempt_at, checked_at "
        "FROM musicbrainz_lookup WHERE channel_id = :c",
        {"c": channel_id},
    )
    return rows[0]


async def _mbid_refs(settings: Settings):
    return await _owner(
        settings,
        "SELECT artist_id, external_id, confidence FROM artist_provider_ref "
        "WHERE provider = 'musicbrainz' ORDER BY external_id",
    )


# --- 1. Resuelto: la fila y la referencia ------------------------------------


async def test_resuelto_guarda_el_mbid_en_minusculas_y_lo_enlaza_al_artista_del_canal(
    test_db_env: Settings, engine
) -> None:
    artist = await _seed_artist(test_db_env)
    await _ref(test_db_env, artist, "youtube_music", _channel("c"))
    await _lookup(test_db_env, _channel("c"))

    turn = await resolve_next_lookup(engine, _resolved(_MBID.upper()))

    assert turn.kind is TurnKind.PROCESSED
    assert turn.link is LinkOutcome.LINKED
    status, mbid, attempts, next_attempt, checked_at = await _row(test_db_env, _channel("c"))
    assert (status, mbid, attempts) == ("resolved", _MBID, 0)
    assert next_attempt > datetime.now(UTC) + timedelta(days=3650)
    assert checked_at is not None
    assert await _mbid_refs(test_db_env) == [(artist, _MBID, "musicbrainz_url")]


async def test_un_mbid_mal_formado_cuenta_como_fallo_y_no_enlaza(
    test_db_env: Settings, engine
) -> None:
    artist = await _seed_artist(test_db_env)
    await _ref(test_db_env, artist, "youtube_music", _channel("c"))
    await _lookup(test_db_env, _channel("c"))

    turn = await resolve_next_lookup(engine, _resolved("no-es-un-uuid"))

    assert turn.link is None
    status, mbid, attempts, *_ = await _row(test_db_env, _channel("c"))
    assert (status, mbid, attempts) == ("failed", None, 1)
    assert await _mbid_refs(test_db_env) == []


# --- 2. El indice unico parcial: nunca se mueve ni se fusiona ----------------


async def test_artista_con_otro_mbid_da_conflicto_sin_segunda_referencia(
    test_db_env: Settings, engine
) -> None:
    artist = await _seed_artist(test_db_env)
    await _ref(test_db_env, artist, "youtube_music", _channel("c"))
    await _ref(test_db_env, artist, "musicbrainz", _OTHER_MBID)
    await _lookup(test_db_env, _channel("c"))

    turn = await resolve_next_lookup(engine, _resolved())

    assert turn.link is LinkOutcome.CONFLICT
    assert [ref[1] for ref in await _mbid_refs(test_db_env)] == [_OTHER_MBID]
    assert (await _row(test_db_env, _channel("c")))[0] == "resolved"


async def test_mbid_de_otro_artista_da_conflicto_y_no_lo_mueve(
    test_db_env: Settings, engine
) -> None:
    artist = await _seed_artist(test_db_env, "Uno")
    other = await _seed_artist(test_db_env, "Otro")
    await _ref(test_db_env, artist, "youtube_music", _channel("c"))
    await _ref(test_db_env, other, "musicbrainz", _MBID)
    await _lookup(test_db_env, _channel("c"))

    turn = await resolve_next_lookup(engine, _resolved())

    assert turn.link is LinkOutcome.CONFLICT
    assert [ref[0] for ref in await _mbid_refs(test_db_env)] == [other]
    assert (await _row(test_db_env, _channel("c")))[0] == "resolved"


async def test_mismo_mbid_en_el_mismo_artista_es_ya_enlazado(
    test_db_env: Settings, engine
) -> None:
    artist = await _seed_artist(test_db_env)
    await _ref(test_db_env, artist, "youtube_music", _channel("c"))
    await _ref(test_db_env, artist, "musicbrainz", _MBID)
    await _lookup(test_db_env, _channel("c"))

    turn = await resolve_next_lookup(engine, _resolved())

    assert turn.link is LinkOutcome.ALREADY_LINKED
    assert len(await _mbid_refs(test_db_env)) == 1


async def test_canal_sin_artista_del_catalogo_no_escribe_referencias(
    test_db_env: Settings, engine
) -> None:
    await _lookup(test_db_env, _channel("c"))

    turn = await resolve_next_lookup(engine, _resolved())

    assert turn.link is LinkOutcome.NO_CATALOG_ARTIST
    assert await _mbid_refs(test_db_env) == []
    status, mbid, *_ = await _row(test_db_env, _channel("c"))
    assert (status, mbid) == ("resolved", _MBID)


# --- 3. Negativos y fallos ---------------------------------------------------


@pytest.mark.parametrize("status", [MbidStatus.NOT_FOUND, MbidStatus.AMBIGUOUS])
async def test_no_encontrado_o_ambiguo_es_none_con_cache_de_30_dias(
    test_db_env: Settings, engine, status: MbidStatus
) -> None:
    await _lookup(test_db_env, _channel("c"), attempts=3)

    turn = await resolve_next_lookup(engine, _FakeMusicBrainz(MbidResult(status)))

    assert turn.kind is TurnKind.PROCESSED
    assert turn.link is None
    state, mbid, attempts, next_attempt, _ = await _row(test_db_env, _channel("c"))
    assert (state, mbid, attempts) == ("none", None, 0)
    delta = next_attempt - datetime.now(UTC)
    assert timedelta(days=29) < delta < timedelta(days=31)


@pytest.mark.parametrize("status", [MbidStatus.UNAVAILABLE, MbidStatus.RATE_LIMITED])
async def test_fallo_transitorio_no_gasta_intentos_y_solo_retrasa_la_fila(
    test_db_env: Settings, engine, status: MbidStatus
) -> None:
    await _lookup(test_db_env, _channel("c"), attempts=2)

    await resolve_next_lookup(engine, _FakeMusicBrainz(MbidResult(status)))

    state, mbid, attempts, next_attempt, checked_at = await _row(test_db_env, _channel("c"))
    assert (state, mbid, attempts) == ("pending", None, 2)
    assert checked_at is None
    delta = next_attempt - datetime.now(UTC)
    assert timedelta(seconds=50) < delta < timedelta(seconds=70)


async def test_retry_after_mayor_que_el_minimo_manda_y_no_gasta_intentos(
    test_db_env: Settings, engine
) -> None:
    await _lookup(test_db_env, _channel("c"))

    turn = await resolve_next_lookup(
        engine, _FakeMusicBrainz(MbidResult(MbidStatus.RATE_LIMITED, retry_after_seconds=1200.0))
    )

    assert turn.retry_after_seconds == 1200.0
    _, _, attempts, next_attempt, _ = await _row(test_db_env, _channel("c"))
    assert attempts == 0
    assert next_attempt - datetime.now(UTC) > timedelta(seconds=1190)


async def test_rate_limited_retrasa_toda_la_cola_vencida_y_unavailable_solo_la_fila(
    test_db_env: Settings, engine
) -> None:
    await _lookup(test_db_env, _channel("a"))
    await _lookup(test_db_env, _channel("b"))
    await _lookup(test_db_env, _channel("later"), due=False)

    await resolve_next_lookup(engine, _FakeMusicBrainz(MbidResult(MbidStatus.UNAVAILABLE)))
    untouched = [c for c in ("a", "b") if (await _row(test_db_env, _channel(c)))[3] < datetime.now(UTC)]
    assert len(untouched) == 1

    await resolve_next_lookup(
        engine, _FakeMusicBrainz(MbidResult(MbidStatus.RATE_LIMITED, retry_after_seconds=600.0))
    )
    for name in ("a", "b"):
        next_attempt = (await _row(test_db_env, _channel(name)))[3]
        assert next_attempt - datetime.now(UTC) > timedelta(seconds=50)
    pending = await _owner(
        test_db_env,
        "SELECT count(*) FROM musicbrainz_lookup WHERE next_attempt_at <= now()",
    )
    assert pending[0][0] == 0
    # La fila ya futura (un dia) no se acerca.
    assert (await _row(test_db_env, _channel("later")))[3] - datetime.now(UTC) > timedelta(hours=23)


async def test_un_fallo_transitorio_nunca_da_el_canal_por_none(test_db_env: Settings, engine) -> None:
    await _lookup(test_db_env, _channel("c"), status="failed", attempts=7)

    await resolve_next_lookup(engine, _FakeMusicBrainz(MbidResult(MbidStatus.UNAVAILABLE)))

    state, _, attempts, *_ = await _row(test_db_env, _channel("c"))
    assert (state, attempts) == ("failed", 7)


async def test_el_octavo_mbid_mal_formado_seguido_da_el_canal_por_none(
    test_db_env: Settings, engine
) -> None:
    await _lookup(test_db_env, _channel("c"), status="failed", attempts=7)

    await resolve_next_lookup(engine, _resolved("no-es-un-uuid"))

    state, _, attempts, next_attempt, _ = await _row(test_db_env, _channel("c"))
    assert (state, attempts) == ("none", 0)
    assert next_attempt - datetime.now(UTC) > timedelta(days=29)


async def test_el_septimo_mbid_mal_formado_todavia_es_failed(test_db_env: Settings, engine) -> None:
    await _lookup(test_db_env, _channel("c"), status="failed", attempts=6)

    await resolve_next_lookup(engine, _resolved("no-es-un-uuid"))

    state, _, attempts, *_ = await _row(test_db_env, _channel("c"))
    assert (state, attempts) == ("failed", 7)


# --- 4. Lock, ocioso, apagado, seleccion -------------------------------------


async def test_con_el_lock_en_otra_conexion_se_salta_el_turno_sin_escribir(
    test_db_env: Settings, engine
) -> None:
    await _lookup(test_db_env, _channel("c"))
    provider = _resolved()
    holder = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with holder.begin() as connection:
            assert await try_acquire_musicbrainz_consumer_lock(connection)
            turn = await resolve_next_lookup(engine, provider)
    finally:
        await holder.dispose()

    assert turn.kind is TurnKind.SKIPPED
    assert provider.calls == []
    state, _, _, _, checked_at = await _row(test_db_env, _channel("c"))
    assert (state, checked_at) == ("pending", None)


async def test_sin_filas_vencidas_el_turno_es_ocioso_y_no_consulta(
    test_db_env: Settings, engine
) -> None:
    await _lookup(test_db_env, _channel("a"), due=False)
    await _lookup(test_db_env, _channel("b"), status="resolved", mbid=_MBID)
    provider = _resolved()

    turn = await resolve_next_lookup(engine, provider)

    assert turn.kind is TurnKind.IDLE
    assert provider.calls == []


@pytest.mark.parametrize("status", ["failed", "none"])
async def test_las_filas_failed_y_none_vencidas_tambien_se_consultan(
    test_db_env: Settings, engine, status: str
) -> None:
    await _lookup(test_db_env, _channel("a"), status=status)
    provider = _FakeMusicBrainz(MbidResult(MbidStatus.NOT_FOUND))

    turn = await resolve_next_lookup(engine, provider)

    assert turn.kind is TurnKind.PROCESSED
    assert provider.calls == [_channel("a")]


async def test_un_turno_procesa_una_sola_fila(test_db_env: Settings, engine) -> None:
    await _lookup(test_db_env, _channel("a"))
    await _lookup(test_db_env, _channel("b"))
    provider = _FakeMusicBrainz(MbidResult(MbidStatus.NOT_FOUND))

    await resolve_next_lookup(engine, provider)

    assert len(provider.calls) == 1


async def test_el_turno_toma_primero_la_fila_que_lleva_mas_tiempo_vencida(
    test_db_env: Settings, engine
) -> None:
    await _lookup(test_db_env, _channel("a"))
    await _lookup(test_db_env, _channel("b"))
    await _owner(
        test_db_env,
        "UPDATE musicbrainz_lookup SET next_attempt_at = now() - interval '1 day' "
        "WHERE channel_id = :c",
        {"c": _channel("b")},
    )
    provider = _FakeMusicBrainz(MbidResult(MbidStatus.NOT_FOUND))

    await resolve_next_lookup(engine, provider)

    assert provider.calls == [_channel("b")]


async def test_con_la_capa_apagada_no_se_escribe_nada(test_db_env: Settings, engine) -> None:
    await _lookup(test_db_env, _channel("c"))
    async with httpx.AsyncClient() as client:
        adapter = MusicBrainzAdapter(client=client, contact=None, version="test")

        turn = await resolve_next_lookup(engine, adapter)

    assert turn.kind is TurnKind.IDLE
    state, mbid, attempts, _, checked_at = await _row(test_db_env, _channel("c"))
    assert (state, mbid, attempts, checked_at) == ("pending", None, 0, None)


async def test_el_bucle_apagado_sale_sin_pedir_turnos() -> None:
    calls = 0

    async def run_turn():
        nonlocal calls
        calls += 1

    await asyncio.wait_for(
        run_musicbrainz_loop(asyncio.Event(), is_enabled=False, run_turn=run_turn), timeout=5
    )

    assert calls == 0


# --- 5. De punta a punta con S25 ---------------------------------------------


async def test_tras_resolver_el_canal_la_lista_de_seguidos_trae_el_artista_del_catalogo(
    test_db_env: Settings, engine
) -> None:
    app = create_app(catalog_provider_factory=lambda: _Provider())
    _, headers = await _session(test_db_env, app)
    artist = await _seed_artist(test_db_env)
    await _ref(test_db_env, artist, "youtube_music", _channel("c"))
    await _ref(test_db_env, artist, "musicbrainz", _MBID)
    await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("d")})
    await _lookup(test_db_env, _channel("d"))
    before = (await _call(app, "GET", _EXTERNAL, headers)).json()["items"][0]["artist"]

    turn = await resolve_next_lookup(engine, _resolved())

    after = (await _call(app, "GET", _EXTERNAL, headers)).json()["items"][0]["artist"]
    assert before["catalog_artist_id"] is None
    assert turn.kind is TurnKind.PROCESSED
    assert turn.link is LinkOutcome.NO_CATALOG_ARTIST
    assert after["catalog_artist_id"] == str(artist)
    assert after["browse_id"] == _channel("d")
