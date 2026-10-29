"""`library/playlist_import_service.py` (M20 S4) sin base: motor y store falsos.

Lo que importa aquí es el ORDEN: la lectura de Spotify va antes de abrir la transacción de
creación, de modo que una lectura fallida no puede dejar nada (D-283.5) ni mantener una
transacción abierta durante la red. El SQL real lo ejecuta el humo de integración.
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest

from melora.library import playlist_import_service as service_module
from melora.library.playlist_import_service import (
    AlreadyImportedError,
    DownloadForbiddenError,
    PlaylistImportService,
    PlaylistLimitError,
    TooManyActiveError,
    WrongKindError,
)
from melora.library.playlist_import_store import (
    ActiveCounts,
    AlreadyImported,
    PlaylistLimitReachedError,
    ReadingNoLongerPendingError,
)
from melora.providers.playlist_import import (
    Completeness,
    ImportErrorCode,
    PlaylistImportError,
    PlaylistImportResult,
    RetrievalPath,
)

_USER = uuid.uuid4()
_IMPORT = uuid.uuid4()
_ID = "37i9dQZF1DX4UtSsGT1Sbe"
_URL = f"spotify:playlist:{_ID}"


class _Engine:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    @asynccontextmanager
    async def begin(self):
        self.log.append("begin")
        yield object()

    @asynccontextmanager
    async def connect(self):
        self.log.append("connect")
        yield object()


class _Provider:
    def __init__(self, log: list[str], error: ImportErrorCode | None = None) -> None:
        self.log = log
        self.error = error

    async def read_playlist(self, source_id: str) -> PlaylistImportResult:
        self.log.append("read")
        if self.error is not None:
            raise PlaylistImportError(self.error)
        return PlaylistImportResult(
            source="spotify", source_id=source_id, name="n", name_truncated=False,
            description=None, description_truncated=False, owner_name=None, revision_id=None,
            declared_total=0, tracks=(), skipped_local=0, skipped_episode=0,
            is_personalized_mix=False, completeness=Completeness.COMPLETE,
            retrieval_path=RetrievalPath.GRAPHQL, pages_read=1, fetched_at=datetime.now(UTC),
        )


@pytest.fixture
def log() -> list[str]:
    return []


@pytest.fixture
def store_calls(monkeypatch: pytest.MonkeyPatch, log: list[str]) -> dict[str, object]:
    calls: dict[str, object] = {"failed": [], "active": ActiveCounts(0, 0), "existing": [],
                                "create_raises": None}
    store = service_module.store

    async def get_reading_import(connection, import_id):
        return (_USER, _ID)

    async def create_imported_playlist(connection, **kwargs):
        log.append("create")
        if calls["create_raises"]:
            raise calls["create_raises"]
        return uuid.uuid4()

    async def mark_import_failed(connection, import_id, failure_class):
        log.append("mark_failed")
        calls["failed"].append(failure_class)  # type: ignore[attr-defined]

    async def get_import(connection, user_id, import_id):
        return SimpleNamespace(state="resolving")

    async def count_active_imports(connection, user_id):
        return calls["active"]

    async def find_already_imported(connection, user_id, provider, external_id):
        return calls["existing"]

    async def insert_reading_import(connection, **kwargs):
        log.append("insert")
        return _IMPORT

    async def lock(connection, user_id):
        log.append("lock")

    async def live(connection, user_id):
        return calls.get("live", 0)

    monkeypatch.setattr(store, "get_reading_import", get_reading_import)
    monkeypatch.setattr(store, "create_imported_playlist", create_imported_playlist)
    monkeypatch.setattr(store, "mark_import_failed", mark_import_failed)
    monkeypatch.setattr(store, "get_import", get_import)
    monkeypatch.setattr(store, "count_active_imports", count_active_imports)
    monkeypatch.setattr(store, "find_already_imported", find_already_imported)
    monkeypatch.setattr(store, "insert_reading_import", insert_reading_import)
    monkeypatch.setattr(service_module, "lock_playlist_creation", lock)
    monkeypatch.setattr(service_module, "count_live_playlists", live)
    return calls


def _service(log: list[str], error: ImportErrorCode | None = None, **kwargs) -> PlaylistImportService:
    return PlaylistImportService(_Engine(log), _Provider(log, error), **kwargs)  # type: ignore[arg-type]


async def test_lectura_fallida_marca_failed_y_no_abre_la_transaccion_de_creacion(
    log: list[str], store_calls: dict[str, object]
) -> None:
    state = await _service(log, ImportErrorCode.INCOMPLETE_RESULT).run_reading(_IMPORT)
    assert state == "failed"
    assert store_calls["failed"] == ["incomplete"]
    assert "create" not in log
    # La única transacción abierta es la que marca el fallo, y va después de leer.
    assert log.count("begin") == 1 and log.index("read") < log.index("begin")


async def test_lectura_correcta_lee_antes_de_abrir_la_transaccion_que_crea(
    log: list[str], store_calls: dict[str, object]
) -> None:
    await _service(log).run_reading(_IMPORT)
    assert log.index("read") < log.index("begin") < log.index("create")


@pytest.mark.parametrize(
    ("code", "failure_class"),
    [(ImportErrorCode.NOT_FOUND, "not_found"), (ImportErrorCode.TOKEN_REJECTED, "unavailable"),
     (ImportErrorCode.PROVIDER_CHANGED, "provider_changed"), (ImportErrorCode.TOO_LARGE, "too_large"),
     (ImportErrorCode.RATE_LIMITED, "rate_limited"),
     (ImportErrorCode.UPSTREAM_UNAVAILABLE, "upstream_timeout")],
)
async def test_failure_class_sale_de_la_tabla(
    log: list[str], store_calls: dict[str, object], code: ImportErrorCode, failure_class: str
) -> None:
    await _service(log, code).run_reading(_IMPORT)
    assert store_calls["failed"] == [failure_class]


async def test_limite_de_playlists_al_crear_falla_como_interrupted(
    log: list[str], store_calls: dict[str, object]
) -> None:
    store_calls["create_raises"] = PlaylistLimitReachedError()
    assert await _service(log).run_reading(_IMPORT) == "failed"
    assert store_calls["failed"] == ["interrupted"]


async def test_importacion_que_ya_no_esta_en_reading_no_hace_nada(
    log: list[str], store_calls: dict[str, object]
) -> None:
    store_calls["create_raises"] = ReadingNoLongerPendingError()
    assert await _service(log).run_reading(_IMPORT) is None
    assert store_calls["failed"] == []


async def test_start_no_toca_la_red_y_da_de_alta_en_reading(
    log: list[str], store_calls: dict[str, object]
) -> None:
    await _service(log).start(_USER, _URL, download=False, allow_duplicate=False,
                              can_download=False)
    assert "read" not in log and "insert" in log


async def test_start_rechaza_en_orden_tipo_permiso_limite_tope_y_duplicada(
    log: list[str], store_calls: dict[str, object]
) -> None:
    kwargs = dict(download=False, allow_duplicate=False, can_download=True)
    with pytest.raises(WrongKindError):
        await _service(log).start(_USER, f"spotify:album:{_ID}", **kwargs)
    with pytest.raises(DownloadForbiddenError):
        await _service(log).start(_USER, _URL, download=True, allow_duplicate=False,
                                  can_download=False)
    store_calls["live"] = 5
    with pytest.raises(PlaylistLimitError):
        await _service(log, max_playlists=5).start(_USER, _URL, **kwargs)
    store_calls["live"] = 0
    store_calls["active"] = ActiveCounts(reading=1, unfinished=1)
    with pytest.raises(TooManyActiveError):
        await _service(log).start(_USER, _URL, **kwargs)
    store_calls["active"] = ActiveCounts(reading=0, unfinished=5)
    with pytest.raises(TooManyActiveError):
        await _service(log).start(_USER, _URL, **kwargs)
    store_calls["active"] = ActiveCounts(0, 0)
    store_calls["existing"] = [AlreadyImported(uuid.uuid4(), "x", datetime.now(UTC))]
    with pytest.raises(AlreadyImportedError):
        await _service(log).start(_USER, _URL, **kwargs)
    assert "insert" not in log


async def test_allow_duplicate_salta_la_comprobacion_de_ya_importada(
    log: list[str], store_calls: dict[str, object]
) -> None:
    store_calls["existing"] = [AlreadyImported(uuid.uuid4(), "x", datetime.now(UTC))]
    await _service(log).start(_USER, _URL, download=False, allow_duplicate=True,
                              can_download=False)
    assert "insert" in log


class _BrokenProvider(_Provider):
    def __init__(self, log: list[str], exception: BaseException | None) -> None:
        super().__init__(log)
        self.exception = exception

    async def read_playlist(self, source_id: str) -> PlaylistImportResult:
        if self.exception is None:
            await asyncio.sleep(10)  # no termina solo: sólo el plazo total lo corta
        raise self.exception


async def test_una_excepcion_inesperada_al_leer_no_deja_la_fila_en_reading(
    log: list[str], store_calls: dict[str, object]
) -> None:
    service = PlaylistImportService(_Engine(log), _BrokenProvider(log, ValueError("x")))  # type: ignore[arg-type]
    assert await service.run_reading(_IMPORT) == "failed"
    assert store_calls["failed"] == ["interrupted"]
    assert "create" not in log


async def test_la_lectura_que_vence_el_plazo_total_falla_como_upstream_timeout(
    log: list[str], store_calls: dict[str, object]
) -> None:
    service = PlaylistImportService(_Engine(log), _BrokenProvider(log, None))  # type: ignore[arg-type]
    assert await service.run_reading(_IMPORT, timeout_seconds=0.05) == "failed"
    assert store_calls["failed"] == ["upstream_timeout"]
    assert "create" not in log
