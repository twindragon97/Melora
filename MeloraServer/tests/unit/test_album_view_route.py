"""`GET /api/v1/albums/{ref}` (S-A1 de `unified-album-view.md`), sin base ni red.

Reutiliza los dobles de `test_external_album_route.py` (proveedor, motor, cruce con el catálogo,
mundo de copias): son los mismos que ya fijan la página externa, de la que esta ruta reutiliza
las lecturas.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import datetime

import httpx
import pytest
from fastapi import FastAPI

from melora.acquisition.service import OwnTrackAcquisitionStates
from melora.catalog.queries import AlbumDetail as CatalogAlbumDetail
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.external_search import ExternalSearchService, ExternalSearchSettings
from melora.interfaces.http.list_bulk import NO_BULK
from melora.providers.errors import UpstreamUnavailable
from melora.interfaces.http.routes import albums as albums_module
from melora.interfaces.http.routes import catalog as catalog_module
from melora.interfaces.http.routes.albums import build_albums_router, parse_album_ref
from melora.catalog.album_copy_read import CopyPosition
from tests.unit.test_external_album_route import (  # noqa: F401  (fixtures autouse)
    _BROWSE_ID,
    _COPY_ALBUM_ID,
    _SAVED_AT,
    _SESSION,
    _TRACK_1,
    _CopyWorld,
    _CountingEngine,
    _PermissionStore,
    _Provider,
    _album,
    _copy,
    _track,
    copy_world,
    crossing,
    engine,
    pages_module,
    saved,
)

_CANONICAL = f"ytm:{_BROWSE_ID}"
_CATALOG_VERSION = 77
_CATALOG_ALBUM_ID = uuid.uuid4()


@pytest.mark.parametrize(
    "ref",
    ["5f0c7c3e-1b2a-4c3d-8e9f-0a1b2c3d4e5f", "ytm:MPREb_abc123", "ytm:MPREb_" + "a" * 32, "ytm:MPREb_a-_"],
)
def test_ref_valida_se_parsea(ref: str) -> None:
    assert parse_album_ref(ref) is not None


@pytest.mark.parametrize(
    "ref",
    [
        "MPREb_abc123",
        "ytm:",
        "ytm:MPREb_",
        "ytm:MPREb_" + "a" * 33,
        "ytm:UCabc",
        "yt:MPREb_abc",
        "ytm:MPREb_a b",
        "ytm:MPREb_ab\n",
        "5f0c7c3e1b2a4c3d8e9f0a1b2c3d4e5f",
        "not-a-uuid",
        "5f0c7c3e-1b2a-4c3d-8e9f-0a1b2c3d4e5f\n",
    ],
)
def test_ref_invalida_no_se_parsea(ref: str) -> None:
    assert parse_album_ref(ref) is None


class _CatalogStore:
    def __init__(self) -> None:
        self.calls = 0

    async def get_album_with_tracks(self, album_id: uuid.UUID) -> CatalogAlbumDetail:
        self.calls += 1
        return CatalogAlbumDetail(
            id=album_id,
            title="Del servidor",
            primary_artist_id=uuid.uuid4(),
            primary_artist_name="Artista",
            release_date=None,
            release_type="album",
            edition="standard",
            total_tracks=0,
            tracks=(),
        )


class _Linked:
    """Qué `album_id` son copia de qué `browse_id` (doble de `browse_ids_by_album_id`)."""

    def __init__(self) -> None:
        self.by_album_id: dict[uuid.UUID, str] = {}
        self.lookups = 0
        self.connections: list[object] = []


@pytest.fixture
def linked(monkeypatch: pytest.MonkeyPatch) -> _Linked:
    world = _Linked()

    async def browse_ids(connection: object, album_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
        world.lookups += 1
        world.connections.append(connection)
        return {a: world.by_album_id[a] for a in album_ids if a in world.by_album_id}

    monkeypatch.setattr(albums_module, "browse_ids_by_album_id", browse_ids)
    return world


@pytest.fixture(autouse=True)
def copy_read_on_same_connection(
    monkeypatch: pytest.MonkeyPatch, copy_world: _CopyWorld, engine: _CountingEngine
) -> None:
    """`load_album_copy` (la lectura de la copia de un UUID) usa la conexión de `browse_ids`."""

    async def load(connection: object, browse_id: str):  # type: ignore[no-untyped-def]
        copy_world.reads.append(browse_id)
        copy_world.read_connections.append(connection)
        return copy_world.copy

    monkeypatch.setattr(albums_module, "load_album_copy", load)


@pytest.fixture(autouse=True)
def catalog_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Las lecturas de `serve_catalog_album`, sin base."""

    @asynccontextmanager
    async def versioned(engine_: object, *, user_id: uuid.UUID):  # type: ignore[no-untyped-def]
        yield object(), _CATALOG_VERSION

    async def none_saved(connection: object, user_id: uuid.UUID, album_id: uuid.UUID) -> None:
        return None

    async def no_states(connection: object, *, user_id: uuid.UUID, track_ids: list[uuid.UUID], progress_cache: object = None):  # type: ignore[no-untyped-def]
        return OwnTrackAcquisitionStates(active_job_states={}, previously_failed_track_ids=frozenset())

    async def no_picks(connection: object, *, user_id: uuid.UUID, track_ids: list[uuid.UUID]):  # type: ignore[no-untyped-def]
        return frozenset()

    async def no_items(connection: object, *, user_id: uuid.UUID, track_ids: list[uuid.UUID]):  # type: ignore[no-untyped-def]
        return {}

    async def not_paused(connection: object, *, user_id: uuid.UUID) -> bool:
        return False

    async def bulk(connection: object, *, user_id: uuid.UUID, source: object):  # type: ignore[no-untyped-def]
        return NO_BULK

    async def user_states(connection: object, user_id: uuid.UUID, track_ids: list[uuid.UUID]):  # type: ignore[no-untyped-def]
        return {}

    monkeypatch.setattr(catalog_module, "versioned_read", versioned)
    monkeypatch.setattr(catalog_module, "saved_at_of_album", none_saved)
    monkeypatch.setattr(catalog_module, "read_own_track_acquisition_states_on", no_states)
    monkeypatch.setattr(catalog_module, "find_pending_track_ids", no_picks)
    monkeypatch.setattr(catalog_module, "find_own_live_items_by_track", no_items)
    monkeypatch.setattr(catalog_module, "read_is_paused", not_paused)
    monkeypatch.setattr(catalog_module, "load_list_bulk_info", bulk)
    monkeypatch.setattr(catalog_module, "load_user_states", user_states)


def _client(
    engine_: _CountingEngine, provider: _Provider, store: _CatalogStore | None = None
) -> httpx.AsyncClient:
    service = ExternalSearchService(
        provider,  # type: ignore[arg-type]
        ExternalSearchSettings(rate_limit_per_minute=1000),
    )
    app = FastAPI()
    app.include_router(
        build_albums_router(
            store or _CatalogStore(),  # type: ignore[arg-type]
            _PermissionStore(),  # type: ignore[arg-type]
            engine_,  # type: ignore[arg-type]
            service,
        )
    )
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def _get(engine_: _CountingEngine, provider: _Provider, ref: str, store: _CatalogStore | None = None):  # type: ignore[no-untyped-def]
    async with _client(engine_, provider, store) as client:
        return await client.get(f"/api/v1/albums/{ref}")


@pytest.mark.parametrize("ref", ["MPREb_abc123", "ytm:MPREb_", "ytm:UCabc", "no-es-uuid", "ytm:MPREb_" + "a" * 33])
async def test_ref_invalida_es_404_sin_base_ni_proveedor(
    engine: _CountingEngine, copy_world: _CopyWorld, linked: _Linked, ref: str
) -> None:
    provider = _Provider(engine, _album())
    store = _CatalogStore()

    response = await _get(engine, provider, ref, store)

    assert response.status_code == 404
    assert response.json()["code"] == "album.invalid_ref"
    assert provider.calls == []
    assert engine.opened == 0
    assert copy_world.reads == []
    assert linked.lookups == 0
    assert store.calls == 0


async def test_uuid_de_copia_es_canonica_ytm_sin_llamar_al_proveedor(
    engine: _CountingEngine, copy_world: _CopyWorld, linked: _Linked
) -> None:
    linked.by_album_id[_COPY_ALBUM_ID] = _BROWSE_ID
    copy_world.copy = _copy(CopyPosition(_TRACK_1, "aaaaaaaaaaa", False))
    provider = _Provider(engine, _album(_track("ccccccccccc")))
    store = _CatalogStore()

    response = await _get(engine, provider, str(_COPY_ALBUM_ID), store)

    body = response.json()
    assert response.status_code == 200
    assert provider.calls == []
    assert store.calls == 0
    assert body["source"] == "copy"
    assert body["album"]["canonical_ref"] == _CANONICAL
    assert body["album"]["album_id"] == str(_COPY_ALBUM_ID)
    assert body["album"]["browse_id"] == _BROWSE_ID
    assert body["track_list"]["kind"] == "external_album"
    assert body["track_list"]["id"] == _BROWSE_ID
    assert body["track_list"]["supports_bulk_download"] is True
    assert "revision" in body["track_list"]
    assert [row["track_id"] for row in body["items"]] == [str(_TRACK_1)]


async def test_ytm_con_copia_sirve_la_copia_sin_proveedor(
    engine: _CountingEngine, copy_world: _CopyWorld, linked: _Linked
) -> None:
    copy_world.copy = _copy(CopyPosition(_TRACK_1, "aaaaaaaaaaa", False))
    provider = _Provider(engine, _album(_track("ccccccccccc")))

    response = await _get(engine, provider, _CANONICAL)

    body = response.json()
    assert response.status_code == 200
    assert provider.calls == []
    assert body["source"] == "copy"
    assert body["album"]["canonical_ref"] == _CANONICAL
    assert body["external"] == {"status": "ok"}
    assert linked.lookups == 0


async def test_ytm_sin_copia_es_vivo_y_no_escribe_en_el_catalogo(
    engine: _CountingEngine, copy_world: _CopyWorld, linked: _Linked
) -> None:
    provider = _Provider(engine, _album(_track("bbbbbbbbbbb")))

    response = await _get(engine, provider, _CANONICAL)

    body = response.json()
    assert response.status_code == 200
    assert provider.calls == [_BROWSE_ID]
    assert body["source"] == "youtube_music"
    assert body["album"]["album_id"] is None
    assert body["album"]["browse_id"] == _BROWSE_ID
    assert body["album"]["canonical_ref"] == _CANONICAL
    assert body["track_list"]["kind"] == "external_album"
    assert body["track_list"]["id"] == _BROWSE_ID
    assert body["track_list"]["supports_bulk_download"] is True
    assert "revision" in body["track_list"]
    # El doble de conexión es un `object()`: cualquier `execute` (lectura o escritura) habría fallado.


def test_pagina_viva_fallida_conserva_la_forma_de_track_list_sin_descarga_masiva() -> None:
    page = albums_module.AlbumPage(
        source="youtube_music",
        album_id=None,
        content={
            "album": None,
            "external": {"status": "unavailable"},
            "user_state": {"is_saved": False, "saved_at": None},
            "available_actions": [],
        },
        background=None,
    )

    body = albums_module.external_album_view(page, _BROWSE_ID)

    assert body["track_list"] == {
        "kind": "external_album",
        "id": _BROWSE_ID,
        "supports_bulk_download": False,
        "revision": None,
    }


async def test_vivo_fallido_con_fila_heredada_se_ve_guardado(
    engine: _CountingEngine, copy_world: _CopyWorld, linked: _Linked, saved: dict[str, datetime | None]
) -> None:
    saved["saved_at"] = _SAVED_AT
    provider = _Provider(engine)
    provider.error = UpstreamUnavailable("x")

    body = (await _get(engine, provider, _CANONICAL)).json()

    assert body["album"] is None
    assert body["external"] == {"status": "unavailable"}
    assert body["user_state"]["is_saved"] is True
    assert body["user_state"]["saved_at"].endswith("Z")
    assert body["available_actions"] == ["save_album"]
    assert "version" not in body
    assert "download_summary" not in body


async def test_copia_sin_lista_servida_en_vivo_lleva_su_album_id(
    engine: _CountingEngine, copy_world: _CopyWorld, linked: _Linked
) -> None:
    copy_world.copy = _copy(fetched_at=None)
    provider = _Provider(engine, _album(_track("bbbbbbbbbbb")))

    body = (await _get(engine, provider, _CANONICAL)).json()

    assert body["source"] == "youtube_music"
    assert body["album"]["album_id"] == str(_COPY_ALBUM_ID)


async def test_get_de_uuid_de_copia_abre_una_sola_conexion(
    engine: _CountingEngine, copy_world: _CopyWorld, linked: _Linked
) -> None:
    linked.by_album_id[_COPY_ALBUM_ID] = _BROWSE_ID
    copy_world.copy = _copy(CopyPosition(_TRACK_1, "aaaaaaaaaaa", False))

    await _get(engine, _Provider(engine, _album()), str(_COPY_ALBUM_ID))

    assert copy_world.reads == [_BROWSE_ID]
    assert linked.lookups == 1
    assert len(linked.connections) == 1
    assert linked.connections == copy_world.read_connections


async def test_uuid_sin_enlace_es_del_servidor(
    engine: _CountingEngine, copy_world: _CopyWorld, linked: _Linked
) -> None:
    provider = _Provider(engine, _album())

    response = await _get(engine, provider, str(_CATALOG_ALBUM_ID))

    body = response.json()
    assert response.status_code == 200
    assert provider.calls == []
    assert copy_world.reads == []
    assert body["source"] == "catalog"
    assert body["album"]["canonical_ref"] == str(_CATALOG_ALBUM_ID)
    assert body["album"]["album_id"] == str(_CATALOG_ALBUM_ID)
    assert body["album"]["browse_id"] is None
    assert body["track_list"]["kind"] == "album"
    assert body["track_list"]["id"] == str(_CATALOG_ALBUM_ID)
    assert "browse_id" not in body
    assert "id" not in body
    assert body["external"] == {"status": "ok"}


async def test_version_es_la_de_descargas_en_cada_fuente(
    engine: _CountingEngine, copy_world: _CopyWorld, linked: _Linked
) -> None:
    provider = _Provider(engine, _album(_track("bbbbbbbbbbb")))
    live = (await _get(engine, provider, _CANONICAL)).json()
    copy_world.copy = _copy(CopyPosition(_TRACK_1, "aaaaaaaaaaa", False))
    copied = (await _get(engine, provider, _CANONICAL)).json()
    server = (await _get(engine, provider, str(_CATALOG_ALBUM_ID))).json()

    # 44 es la versión del doble de la página externa; 77, la del catálogo.
    assert live["version"] == 44
    assert copied["version"] == 44
    assert server["version"] == _CATALOG_VERSION


async def test_is_saved_cuenta_la_fila_heredada_aunque_haya_copia(
    engine: _CountingEngine, copy_world: _CopyWorld, linked: _Linked, saved: dict[str, datetime | None]
) -> None:
    copy_world.copy = _copy(CopyPosition(_TRACK_1, "aaaaaaaaaaa", False))
    provider = _Provider(engine, _album())

    unsaved = (await _get(engine, provider, _CANONICAL)).json()
    saved["saved_at"] = _SAVED_AT
    legacy = (await _get(engine, provider, _CANONICAL)).json()

    assert unsaved["user_state"]["is_saved"] is False
    assert legacy["user_state"]["is_saved"] is True
    assert legacy["user_state"]["saved_at"].endswith("Z")


async def test_filas_del_proveedor_no_llevan_track_y_las_del_catalogo_si(
    engine: _CountingEngine, copy_world: _CopyWorld, linked: _Linked
) -> None:
    provider = _Provider(engine, _album(_track("bbbbbbbbbbb"), _track("aaaaaaaaaaa")))

    body = (await _get(engine, provider, _CANONICAL)).json()

    external_row, catalog_row = body["items"]
    assert "track" not in external_row
    assert "track" in catalog_row
    assert external_row["video_id"] == "bbbbbbbbbbb"

