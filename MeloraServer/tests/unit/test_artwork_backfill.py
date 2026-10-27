"""La resolución perezosa de carátulas de filas existentes (M27 S-bf2)."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI

from melora.interfaces.http.app import _close_services_on_shutdown
from melora.media.artwork_backfill import (
    CALL_INTERVAL_SECONDS,
    SWEEP_PAGE_SIZE,
    RATE_LIMIT_BRAKE_SECONDS,
    ArtworkBackfill,
    ArtworkBackfillQueue,
    MAX_CONSECUTIVE_DATABASE_FAILURES,
    ArtworkBackfillStore,
    BackfillEntity,
    _Lookup,
    _is_connection_error,
    _SETTLED_MEMORY,
)
from melora.media.artwork_models import ArtworkKind
from melora.platform.errors import DatabaseUnavailableError, KeyringUnavailableError
from melora.platform.keyring import Keyring
from melora.providers.catalog import ImageRef
from melora.providers.errors import RateLimited

_NOW = datetime(2026, 10, 26, 12, 0, tzinfo=UTC)
_IMAGE_URL = "https://lh3.googleusercontent.com/abc=w544-h544"


def _images(url: str = _IMAGE_URL) -> tuple[ImageRef, ...]:
    return (ImageRef(url=url, width=544, height=544),)


class _FakeProvider:
    def __init__(self, *, rate_limited: bool = False) -> None:
        self.rate_limited = rate_limited
        self.calls: list[tuple[str, str]] = []

    def _answer(self, name: str, provider_id: str) -> Any:
        self.calls.append((name, provider_id))
        if self.rate_limited:
            raise RateLimited("429")
        return SimpleNamespace(images=_images())

    async def get_song_details(self, video_id: str) -> Any:
        return self._answer("song", video_id)

    async def get_artist(self, browse_id: str) -> Any:
        return self._answer("artist", browse_id)

    async def get_album(self, browse_id: str) -> Any:
        return self._answer("album", browse_id)


class _FakeStore:
    """Sólo devuelve identificador del proveedor para lo que tenga; el resto, `None`."""

    def __init__(self, lookups: dict[tuple[BackfillEntity, UUID], _Lookup]) -> None:
        self.lookups = lookups
        self.filled: list[tuple[BackfillEntity, UUID, UUID]] = []
        self.album_pass_calls = 0
        self.album_pass_error: Exception | None = None
        self.sweep_rows: dict[BackfillEntity, list[UUID]] = {}
        self.sweep_calls: list[tuple[BackfillEntity, UUID, int]] = []
        self.sweep_error: Exception | None = None
        self.lookup_error: Exception | None = None
        self.fill_error: Exception | None = None
        self.keyring_error: Exception | None = None

    async def sweep_page(self, entity: BackfillEntity, after: UUID, limit: int) -> list[UUID]:
        self.sweep_calls.append((entity, after, limit))
        if self.sweep_error is not None:
            raise self.sweep_error
        rows = sorted(self.sweep_rows.get(entity, []))
        return [row for row in rows if row > after][:limit]

    async def fill_albums_from_tracks(self) -> int:
        self.album_pass_calls += 1
        if self.album_pass_error is not None:
            raise self.album_pass_error
        return 0

    async def lookup(self, entity: BackfillEntity, entity_id: UUID) -> _Lookup | None:
        if self.lookup_error is not None:
            raise self.lookup_error
        return self.lookups.get((entity, entity_id))

    def keyring(self) -> Keyring:
        if self.keyring_error is not None:
            raise self.keyring_error
        return _KEYRING

    async def fill_if_null(
        self,
        entity: BackfillEntity,
        entity_id: UUID,
        artwork_id: UUID,
        keyring: Keyring | None = None,
    ) -> None:
        if self.fill_error is not None:
            raise self.fill_error
        self.filled.append((entity, entity_id, artwork_id))


class _FakeArtworkStore:
    def __init__(self) -> None:
        self.registered: list[Any] = []
        self.artwork_id = uuid4()

    async def upsert_sources(self, refs: Any) -> dict[str, UUID]:
        self.registered.extend(refs)
        return {"canonical": self.artwork_id}


class _Clock:
    def __init__(self) -> None:
        self.now = _NOW

    def __call__(self) -> datetime:
        return self.now


def _backfill(
    queue: ArtworkBackfillQueue,
    store: _FakeStore,
    provider: _FakeProvider,
    artwork_store: _FakeArtworkStore | None = None,
    clock: _Clock | None = None,
) -> ArtworkBackfill:
    return ArtworkBackfill(
        queue,
        store,  # type: ignore[arg-type]
        artwork_store or _FakeArtworkStore(),  # type: ignore[arg-type]
        lambda: provider,  # type: ignore[arg-type,return-value]
        clock=clock or _Clock(),
    )


@pytest.mark.parametrize(
    ("entity", "kind", "call"),
    [
        (BackfillEntity.TRACK, ArtworkKind.COVER, "song"),
        (BackfillEntity.ARTIST, ArtworkKind.ARTIST, "artist"),
        (BackfillEntity.FOLLOWED_EXTERNAL_ARTIST, ArtworkKind.ARTIST, "artist"),
        (BackfillEntity.SAVED_EXTERNAL_ALBUM, ArtworkKind.COVER, "album"),
    ],
)
async def test_cada_tipo_se_resuelve_con_su_llamada_y_rellena_la_fila(
    entity: BackfillEntity, kind: ArtworkKind, call: str
) -> None:
    entity_id = uuid4()
    queue = ArtworkBackfillQueue()
    queue.enqueue(entity, entity_id)
    store = _FakeStore({(entity, entity_id): _Lookup("PROVIDER-ID", kind)})
    provider = _FakeProvider()
    artwork_store = _FakeArtworkStore()

    wait = await _backfill(queue, store, provider, artwork_store).run_once()

    assert provider.calls == [(call, "PROVIDER-ID")]
    assert [ref.kind for ref in artwork_store.registered] == [kind]
    assert store.filled == [(entity, entity_id, artwork_store.artwork_id)]
    assert len(queue) == 0
    assert wait == CALL_INTERVAL_SECONDS


async def test_una_entidad_que_ya_tiene_carátula_no_llama_al_proveedor() -> None:
    entity_id = uuid4()
    queue = ArtworkBackfillQueue()
    queue.enqueue(BackfillEntity.TRACK, entity_id)
    store = _FakeStore({})  # el almacén sólo devuelve filas con `artwork_id IS NULL`
    provider = _FakeProvider()

    await _backfill(queue, store, provider).run_once()

    assert provider.calls == []
    assert store.filled == []
    assert len(queue) == 0


async def test_un_artista_sin_referencia_se_salta_y_no_vuelve_a_encolarse() -> None:
    artist_id = uuid4()
    queue = ArtworkBackfillQueue()
    queue.enqueue(BackfillEntity.ARTIST, artist_id)
    provider = _FakeProvider()

    await _backfill(queue, _FakeStore({}), provider).run_once()
    queue.enqueue(BackfillEntity.ARTIST, artist_id)

    assert provider.calls == []
    assert len(queue) == 0


async def test_un_429_para_el_bucle_y_no_consume_la_entidad() -> None:
    entity_id = uuid4()
    queue = ArtworkBackfillQueue()
    queue.enqueue(BackfillEntity.TRACK, entity_id)
    store = _FakeStore({(BackfillEntity.TRACK, entity_id): _Lookup("V", ArtworkKind.COVER)})
    provider = _FakeProvider(rate_limited=True)
    clock = _Clock()
    backfill = _backfill(queue, store, provider, clock=clock)

    first_wait = await backfill.run_once()
    clock.now += timedelta(seconds=30)
    second_wait = await backfill.run_once()

    assert first_wait == RATE_LIMIT_BRAKE_SECONDS
    assert second_wait == RATE_LIMIT_BRAKE_SECONDS - 30
    assert len(provider.calls) == 1  # durante el freno no se vuelve a llamar
    assert len(queue) == 1
    assert store.filled == []

    clock.now += timedelta(seconds=RATE_LIMIT_BRAKE_SECONDS)
    provider.rate_limited = False
    await backfill.run_once()

    assert len(provider.calls) == 2
    assert len(store.filled) == 1
    assert len(queue) == 0


_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})


class _RecordingConnection:
    def __init__(self, track_rowcount: int) -> None:
        self.track_rowcount = track_rowcount
        self.statements: list[str] = []

    async def execute(self, statement: Any, params: Any) -> Any:
        sql = str(statement)
        self.statements.append(sql)
        return SimpleNamespace(
            rowcount=self.track_rowcount,
            first=lambda: SimpleNamespace(),
            scalars=lambda: SimpleNamespace(all=list),
            all=list,
        )


class _RecordingEngine:
    def __init__(self, track_rowcount: int) -> None:
        self.connection = _RecordingConnection(track_rowcount)

    @asynccontextmanager
    async def begin(self) -> Any:
        yield self.connection


@pytest.mark.parametrize(
    ("entity", "track_rowcount", "fills_album"),
    [
        (BackfillEntity.TRACK, 1, True),
        (BackfillEntity.TRACK, 0, False),  # la pista ya tenía carátula: no se toca el álbum
        (BackfillEntity.ARTIST, 1, False),
    ],
)
async def test_rellenar_una_pista_rellena_en_la_misma_transaccion_los_albumes_sin_carátula(
    entity: BackfillEntity, track_rowcount: int, fills_album: bool
) -> None:
    engine = _RecordingEngine(track_rowcount)

    await ArtworkBackfillStore(engine, lambda: _KEYRING).fill_if_null(  # type: ignore[arg-type]
        entity, uuid4(), uuid4()
    )

    alias_inserts = [s for s in engine.connection.statements if s.startswith("INSERT INTO artwork")]
    assert len(alias_inserts) == (1 if track_rowcount == 1 else 0)
    album_updates = [s for s in engine.connection.statements if s.startswith("UPDATE album")]
    assert bool(album_updates) is fills_album
    if fills_album:
        assert "artwork_id IS NULL" in album_updates[0]


def test_la_cola_descarta_la_mas_antigua_al_llenarse() -> None:
    queue = ArtworkBackfillQueue(capacity=3)
    ids = [uuid4() for _ in range(4)]

    for entity_id in ids:
        queue.enqueue(BackfillEntity.TRACK, entity_id)

    assert len(queue) == 3
    assert queue.peek() == (BackfillEntity.TRACK, ids[1])


def test_una_entidad_repetida_se_encola_una_sola_vez() -> None:
    queue = ArtworkBackfillQueue()
    entity_id = uuid4()

    queue.enqueue_many(BackfillEntity.TRACK, [entity_id, entity_id])
    queue.enqueue(BackfillEntity.TRACK, entity_id)
    queue.enqueue(BackfillEntity.ARTIST, entity_id)  # otro tipo con el mismo id es otra entidad

    assert len(queue) == 2


def test_lo_servido_se_atiende_antes_que_el_barrido() -> None:
    queue = ArtworkBackfillQueue()
    swept, served = uuid4(), uuid4()

    queue.enqueue_sweep(BackfillEntity.TRACK, swept)
    queue.enqueue(BackfillEntity.ARTIST, served)

    assert queue.peek() == (BackfillEntity.ARTIST, served)
    assert len(queue) == 2
    queue.settle((BackfillEntity.ARTIST, served))
    assert queue.peek() == (BackfillEntity.TRACK, swept)


def test_servir_una_clave_del_barrido_la_promueve_al_carril_servido() -> None:
    queue = ArtworkBackfillQueue()
    first, second = uuid4(), uuid4()
    queue.enqueue_sweep(BackfillEntity.TRACK, first)
    queue.enqueue_sweep(BackfillEntity.TRACK, second)

    queue.enqueue(BackfillEntity.TRACK, second)

    assert queue.peek() == (BackfillEntity.TRACK, second)
    assert len(queue) == 2  # movida, no duplicada


def test_el_barrido_no_repite_lo_que_ya_esta_en_cola_ni_asentado() -> None:
    queue = ArtworkBackfillQueue()
    queued, settled = uuid4(), uuid4()
    queue.enqueue(BackfillEntity.TRACK, queued)
    queue.enqueue(BackfillEntity.TRACK, settled)
    queue.settle((BackfillEntity.TRACK, settled))

    queue.enqueue_sweep(BackfillEntity.TRACK, queued)
    queue.enqueue_sweep(BackfillEntity.TRACK, settled)

    assert len(queue) == 1


def test_lo_asentado_por_el_barrido_no_se_encola_al_servirse() -> None:
    queue = ArtworkBackfillQueue()
    entity_id = uuid4()
    queue.enqueue_sweep(BackfillEntity.TRACK, entity_id)
    queue.settle((BackfillEntity.TRACK, entity_id))

    queue.enqueue(BackfillEntity.TRACK, entity_id)

    assert len(queue) == 0


def test_un_barrido_grande_no_expulsa_las_asentadas_del_servido() -> None:
    queue = ArtworkBackfillQueue()
    served_id = uuid4()
    queue.enqueue(BackfillEntity.TRACK, served_id)
    queue.settle((BackfillEntity.TRACK, served_id))

    for _ in range(_SETTLED_MEMORY + 10):
        key = (BackfillEntity.ARTIST, uuid4())
        queue.enqueue_sweep(*key)
        queue.settle(key)
    queue.enqueue(BackfillEntity.TRACK, served_id)

    assert len(queue) == 0  # sigue asentada: el barrido tiene su propia memoria


async def test_run_once_devuelve_cero_sin_llamada_y_dos_segundos_tras_una_llamada() -> None:
    no_lookup, no_image = uuid4(), uuid4()
    queue = ArtworkBackfillQueue()
    queue.enqueue(BackfillEntity.TRACK, no_lookup)
    queue.enqueue(BackfillEntity.TRACK, no_image)
    store = _FakeStore({(BackfillEntity.TRACK, no_image): _Lookup("V", ArtworkKind.COVER)})
    provider = _FakeProvider()
    provider._answer = lambda name, provider_id: (  # type: ignore[method-assign]
        provider.calls.append((name, provider_id)) or SimpleNamespace(images=())
    )
    backfill = _backfill(queue, store, provider)

    without_call = await backfill.run_once()
    after_call = await backfill.run_once()

    assert without_call == 0
    assert after_call == CALL_INTERVAL_SECONDS
    assert provider.calls == [("song", "V")]


async def test_una_cola_vacia_espera_dos_segundos_y_no_gira_en_vacio() -> None:
    backfill = _backfill(ArtworkBackfillQueue(), _FakeStore({}), _FakeProvider())

    assert await backfill.run_once() == CALL_INTERVAL_SECONDS


async def test_parar_el_lifespan_cancela_el_bucle_y_no_deja_tareas() -> None:
    app = FastAPI()
    started = asyncio.Event()

    class _Loop:
        async def run_forever(self) -> None:
            started.set()
            await asyncio.Event().wait()

    app.state.artwork_backfill = _Loop()
    before = asyncio.all_tasks()

    async with _close_services_on_shutdown(app):
        await started.wait()
        running = [t for t in asyncio.all_tasks() if t.get_name() == "artwork-backfill"]
        assert len(running) == 1

    assert asyncio.all_tasks() == before
    assert running[0].cancelled()



async def _run_loop_for_one_pass(backfill: ArtworkBackfill, store: _FakeStore) -> None:
    class _Stop(Exception):
        pass

    async def stop_after_first_wait(_seconds: float) -> None:
        raise _Stop

    backfill._sleep = stop_after_first_wait  # type: ignore[assignment]
    with pytest.raises(_Stop):
        await backfill.run_forever()


async def test_la_pasada_de_álbumes_corre_una_vez_antes_del_bucle() -> None:
    store = _FakeStore({})
    backfill = _backfill(ArtworkBackfillQueue(), store, _FakeProvider())

    await _run_loop_for_one_pass(backfill, store)

    assert store.album_pass_calls == 1


async def test_si_la_pasada_de_álbumes_falla_el_bucle_arranca_igual() -> None:
    store = _FakeStore({})
    store.album_pass_error = DatabaseUnavailableError("caída")
    backfill = _backfill(ArtworkBackfillQueue(), store, _FakeProvider())

    await _run_loop_for_one_pass(backfill, store)  # llegó a dormir: el bucle corre

    assert store.album_pass_calls == 1


# --- barrido de arranque (D-251, S-sw3) --------------------------------------------------


def _ids(count: int) -> list[UUID]:
    return sorted(uuid4() for _ in range(count))


async def test_el_barrido_recorre_los_tipos_en_orden_y_acaba_tras_el_ultimo() -> None:
    store = _FakeStore({})
    order = [
        BackfillEntity.TRACK,
        BackfillEntity.ARTIST,
        BackfillEntity.FOLLOWED_EXTERNAL_ARTIST,
        BackfillEntity.SAVED_EXTERNAL_ALBUM,
    ]
    store.sweep_rows = {entity: _ids(1) for entity in order}
    queue = ArtworkBackfillQueue()
    backfill = _backfill(queue, store, _FakeProvider())

    for entity in order:
        await backfill.run_once()
        assert store.sweep_calls[-1][0] is entity
    await backfill.run_once()
    calls_when_done = len(store.sweep_calls)
    await backfill.run_once()

    assert len(store.sweep_calls) == calls_when_done
    assert len(queue) == 0


async def test_el_cursor_avanza_por_paginas_y_pasa_al_siguiente_tipo_con_la_pagina_corta() -> None:
    store = _FakeStore({})
    tracks = _ids(SWEEP_PAGE_SIZE + 5)
    store.sweep_rows = {BackfillEntity.TRACK: tracks}
    queue = ArtworkBackfillQueue()
    backfill = _backfill(queue, store, _FakeProvider())

    while len(store.sweep_calls) < 3:
        await backfill.run_once()

    assert [(entity, after) for entity, after, _ in store.sweep_calls[:3]] == [
        (BackfillEntity.TRACK, UUID(int=0)),
        (BackfillEntity.TRACK, tracks[SWEEP_PAGE_SIZE - 1]),
        (BackfillEntity.ARTIST, UUID(int=0)),
    ]


async def test_la_pagina_siguiente_sólo_se_carga_con_el_carril_del_barrido_vacío() -> None:
    store = _FakeStore({})
    store.sweep_rows = {BackfillEntity.TRACK: _ids(SWEEP_PAGE_SIZE)}
    queue = ArtworkBackfillQueue()
    backfill = _backfill(queue, store, _FakeProvider())

    await backfill.run_once()  # carga la primera página y trata una fila
    assert len(store.sweep_calls) == 1
    assert len(queue) == SWEEP_PAGE_SIZE - 1
    for _ in range(SWEEP_PAGE_SIZE - 2):
        await backfill.run_once()
    assert len(store.sweep_calls) == 1
    assert len(queue) == 1

    await backfill.run_once()  # trata la última
    rows_last = store.sweep_rows[BackfillEntity.TRACK][-1]
    await backfill.run_once()  # carril vacío: pide la siguiente

    assert store.sweep_calls[1][:2] == (BackfillEntity.TRACK, rows_last)


async def test_un_fallo_de_base_al_leer_el_barrido_se_registra_y_se_reintenta() -> None:
    store = _FakeStore({})
    rows = _ids(1)
    store.sweep_rows = {BackfillEntity.TRACK: rows}
    store.sweep_error = DatabaseUnavailableError("caída")
    queue = ArtworkBackfillQueue()
    backfill = _backfill(queue, store, _FakeProvider())

    wait = await backfill.run_once()
    assert wait == CALL_INTERVAL_SECONDS
    assert len(queue) == 0

    store.sweep_error = None
    await backfill.run_once()

    assert [call[:2] for call in store.sweep_calls[:2]] == [
        (BackfillEntity.TRACK, UUID(int=0)),
        (BackfillEntity.TRACK, UUID(int=0)),
    ]
    assert (BackfillEntity.TRACK, rows[0]) in queue._sweep_settled


@pytest.mark.parametrize("lane", ["served", "sweep"])
async def test_un_fallo_de_base_al_tratar_una_clave_la_deja_en_la_cabeza_y_se_reintenta(
    lane: str, caplog: pytest.LogCaptureFixture
) -> None:
    key = (BackfillEntity.TRACK, uuid4())
    store = _FakeStore({key: _Lookup("vid", ArtworkKind.COVER)})
    store.lookup_error = DatabaseUnavailableError("caída")
    queue = ArtworkBackfillQueue()
    if lane == "served":
        queue.enqueue(*key)
    else:
        queue.enqueue_sweep(*key)
    backfill = _backfill(queue, store, _FakeProvider())

    with caplog.at_level("WARNING"):
        assert await backfill.run_once() == CALL_INTERVAL_SECONDS
        assert await backfill.run_once() == CALL_INTERVAL_SECONDS
    assert queue.peek() == key
    assert not queue._served_settled and not queue._sweep_settled
    assert len(caplog.records) == 1  # un aviso por caída, no uno cada 2 s

    store.lookup_error = None
    await backfill.run_once()

    assert queue.peek() is None
    assert [filled[:2] for filled in store.filled] == [key]


async def test_un_fallo_de_base_tras_la_llamada_al_proveedor_se_descarta_tras_el_tope() -> None:
    key = (BackfillEntity.TRACK, uuid4())
    store = _FakeStore({key: _Lookup("vid", ArtworkKind.COVER)})
    store.fill_error = DatabaseUnavailableError("fila rota")
    provider = _FakeProvider()
    queue = ArtworkBackfillQueue()
    queue.enqueue(*key)
    backfill = _backfill(queue, store, provider)

    for _ in range(MAX_CONSECUTIVE_DATABASE_FAILURES):
        assert queue.peek() == key
        await backfill.run_once()

    assert queue.peek() is None
    assert len(provider.calls) == MAX_CONSECUTIVE_DATABASE_FAILURES
    await backfill.run_once()
    assert len(provider.calls) == MAX_CONSECUTIVE_DATABASE_FAILURES


async def test_el_contador_de_fallos_se_reinicia_al_tratar_otra_clave() -> None:
    first = (BackfillEntity.TRACK, uuid4())
    second = (BackfillEntity.ARTIST, uuid4())
    store = _FakeStore({first: _Lookup("a", ArtworkKind.COVER)})
    store.fill_error = DatabaseUnavailableError("caída")
    queue = ArtworkBackfillQueue()
    queue.enqueue(*first)
    backfill = _backfill(queue, store, _FakeProvider())

    for _ in range(MAX_CONSECUTIVE_DATABASE_FAILURES - 1):
        await backfill.run_once()
    store.fill_error = None
    queue.enqueue(*second)  # sin carátula pendiente: se asienta sin llamada
    queue._served.move_to_end(first)
    await backfill.run_once()
    assert queue.peek() == first
    store.fill_error = DatabaseUnavailableError("caída")
    for _ in range(MAX_CONSECUTIVE_DATABASE_FAILURES - 1):
        await backfill.run_once()

    assert queue.peek() == first


async def test_el_aviso_de_caida_se_repite_tras_un_exito(
    caplog: pytest.LogCaptureFixture,
) -> None:
    first = (BackfillEntity.TRACK, uuid4())
    second = (BackfillEntity.TRACK, uuid4())
    store = _FakeStore({first: _Lookup("a", ArtworkKind.COVER), second: _Lookup("b", ArtworkKind.COVER)})
    queue = ArtworkBackfillQueue()
    queue.enqueue(*first)
    backfill = _backfill(queue, store, _FakeProvider())

    with caplog.at_level("WARNING"):
        store.lookup_error = DatabaseUnavailableError("caída")
        await backfill.run_once()
        await backfill.run_once()
        store.lookup_error = None
        await backfill.run_once()  # éxito
        queue.enqueue(*second)
        store.lookup_error = DatabaseUnavailableError("caída")
        await backfill.run_once()
        await backfill.run_once()

    assert len(caplog.records) == 2


async def test_una_pagina_llena_toda_ya_encolada_lee_la_siguiente_en_la_misma_vuelta() -> None:
    store = _FakeStore({})
    rows = _ids(SWEEP_PAGE_SIZE + 3)
    store.sweep_rows = {BackfillEntity.TRACK: rows}
    queue = ArtworkBackfillQueue()
    queue.enqueue_many(BackfillEntity.TRACK, rows[:SWEEP_PAGE_SIZE])
    backfill = _backfill(queue, store, _FakeProvider())

    await backfill._load_sweep_page()

    assert len(store.sweep_calls) == 2
    assert len(queue._sweep) == 3


def test_solo_la_caida_de_la_conexion_cuenta_como_base_no_disponible() -> None:
    from sqlalchemy.exc import DataError, IntegrityError, InterfaceError, OperationalError

    assert _is_connection_error(OperationalError("s", {}, Exception()))
    assert _is_connection_error(InterfaceError("s", {}, Exception()))
    assert _is_connection_error(OSError())
    assert not _is_connection_error(IntegrityError("s", {}, Exception()))
    assert not _is_connection_error(DataError("s", {}, Exception()))


def test_clasificacion_de_errores_de_conexion_del_pool_y_de_dbapi() -> None:
    from asyncpg.exceptions import CannotConnectNowError, TooManyConnectionsError
    from sqlalchemy.exc import DBAPIError
    from sqlalchemy.exc import TimeoutError as PoolTimeoutError

    assert _is_connection_error(DBAPIError("s", {}, Exception(), connection_invalidated=True))
    assert not _is_connection_error(DBAPIError("s", {}, Exception(), connection_invalidated=False))
    assert _is_connection_error(PoolTimeoutError("pool agotado"))
    assert _is_connection_error(CannotConnectNowError())
    assert _is_connection_error(TooManyConnectionsError())


class _FailingEngine:
    def __init__(self, error: Exception) -> None:
        self.error = error

    @asynccontextmanager
    async def connect(self) -> Any:
        raise self.error
        yield

    begin = connect


async def test_el_almacen_relanza_un_fallo_de_fila_sin_envolverlo() -> None:
    from sqlalchemy.exc import IntegrityError

    store = ArtworkBackfillStore(_FailingEngine(IntegrityError("s", {}, Exception())), lambda: _KEYRING)  # type: ignore[arg-type]

    with pytest.raises(IntegrityError):
        await store.lookup(BackfillEntity.TRACK, uuid4())
    with pytest.raises(IntegrityError):
        await store.fill_if_null(BackfillEntity.TRACK, uuid4(), uuid4())


async def test_el_almacen_envuelve_la_caida_de_conexion_y_el_error_de_asyncpg_al_conectar() -> None:
    from asyncpg.exceptions import TooManyConnectionsError
    from sqlalchemy.exc import TimeoutError as PoolTimeoutError

    for error in (PoolTimeoutError("pool agotado"), TooManyConnectionsError()):
        store = ArtworkBackfillStore(_FailingEngine(error), lambda: _KEYRING)  # type: ignore[arg-type]
        with pytest.raises(DatabaseUnavailableError):
            await store.lookup(BackfillEntity.TRACK, uuid4())


async def test_una_caida_antes_del_proveedor_nunca_descarta_la_clave() -> None:
    key = (BackfillEntity.TRACK, uuid4())
    store = _FakeStore({key: _Lookup("vid", ArtworkKind.COVER)})
    store.lookup_error = DatabaseUnavailableError("caída")
    provider = _FakeProvider()
    queue = ArtworkBackfillQueue()
    queue.enqueue(*key)
    backfill = _backfill(queue, store, provider)

    for _ in range(2 * MAX_CONSECUTIVE_DATABASE_FAILURES):
        assert await backfill.run_once() == CALL_INTERVAL_SECONDS

    assert queue.peek() == key
    assert not queue._served_settled
    assert provider.calls == []


async def test_un_llavero_roto_no_gasta_proveedor_ni_descarta_la_clave_y_avisa_una_vez(
    caplog: pytest.LogCaptureFixture,
) -> None:
    key = (BackfillEntity.TRACK, uuid4())
    store = _FakeStore({key: _Lookup("vid", ArtworkKind.COVER)})
    store.keyring_error = KeyringUnavailableError("sin llavero")
    queue = ArtworkBackfillQueue()
    queue.enqueue(*key)
    provider = _FakeProvider()
    backfill = _backfill(queue, store, provider)

    with caplog.at_level("WARNING"):
        for _ in range(MAX_CONSECUTIVE_DATABASE_FAILURES + 2):  # más que el tope por clave
            assert await backfill.run_once() == CALL_INTERVAL_SECONDS

    assert provider.calls == []
    assert queue.peek() == key
    assert not queue._served_settled
    assert len(caplog.records) == 1

    store.keyring_error = None
    await backfill.run_once()

    assert queue.peek() is None
    assert [filled[:2] for filled in store.filled] == [key]


class _UntouchableEngine:
    def begin(self) -> Any:
        raise AssertionError("no debe abrir transacción con el llavero roto")

    connect = begin


async def test_la_pasada_de_álbumes_con_llavero_roto_no_escribe_y_el_bucle_arranca() -> None:
    def broken() -> Keyring:
        raise KeyringUnavailableError("sin llavero")

    real_store = ArtworkBackfillStore(_UntouchableEngine(), broken)  # type: ignore[arg-type]
    with pytest.raises(KeyringUnavailableError):
        await real_store.fill_albums_from_tracks()

    store = _FakeStore({})
    store.album_pass_error = KeyringUnavailableError("sin llavero")
    backfill = _backfill(ArtworkBackfillQueue(), store, _FakeProvider())

    await _run_loop_for_one_pass(backfill, store)  # llegó a dormir: el bucle corre

    assert store.album_pass_calls == 1
