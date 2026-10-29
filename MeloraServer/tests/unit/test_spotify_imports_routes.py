"""`routes/spotify_imports.py` (M20 S4), sin base ni red: servicio falso.

Se comprueba la traducción HTTP: códigos de §1.8, campos propios en la raíz del problem+json,
permisos, limitador y que ninguna respuesta lleve URL pegada ni nada de Spotify salvo el enlace
canónico derivado.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.spotify_imports import build_spotify_imports_router
from melora.library.playlist_import_service import (
    ERROR_MAP,
    AlreadyImportedError,
    DownloadForbiddenError,
    PlaylistLimitError,
    PreviewResult,
    TooManyActiveError,
    WrongKindError,
)
from melora.library.playlist_import_store import AlreadyImported, ImportCounts, ImportRecord
from melora.providers.playlist_import import (
    ImportedTrack,
    ImportErrorCode,
    PlaylistHead,
    PlaylistImportError,
    RetrievalPath,
)
from melora.providers.spotify_import import SpotifyKind

_USER = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_SOURCE = "37i9dQZF1DX4UtSsGT1Sbe"
_NOW = datetime(2026, 10, 29, 10, 0, tzinfo=UTC)
_PASTED = "https://open.spotify.com/intl-es/playlist/" + _SOURCE + "?si=SECRETTRACKING"
_URL = "/api/v1/me/spotify-imports"


def _head(source_id: str = _SOURCE, mix: bool = False) -> PlaylistHead:
    return PlaylistHead(
        source_id=source_id, name="All Out 80s", name_truncated=True, description=None,
        description_truncated=False, owner_name="Spotify", declared_total=150, skipped_local=1,
        skipped_episode=0, is_personalized_mix=mix,
        sample=(
            ImportedTrack(0, "Song", ("A", "B"), "Album", 215_000, False, "t" * 22, "spotify:track:x"),
        ),
        retrieval_path=RetrievalPath.GRAPHQL,
    )


def _record(state: str = "reading", source_id: str = _SOURCE) -> ImportRecord:
    return ImportRecord(
        id=uuid.uuid4(), state=state, failure_class=None, origin_provider="spotify",
        origin_external_id=source_id, playlist_id=None, playlist_name=None,
        download_requested=True, bulk_id=None, source_total=150, skipped_local=0,
        skipped_episode=0, created_at=_NOW, finished_at=None,
        counts=ImportCounts(0, 0, 0, 0, 0, 0, 0),
    )


class _FakeService:
    def __init__(self) -> None:
        self.raises: Exception | None = None
        self.preview_result = PreviewResult(head=_head(), already_imported=[])
        self.record = _record()
        self.start_calls: list[dict[str, object]] = []
        self.listed: list[ImportRecord] = []
        self.list_active_only: bool | None = None

    async def preview(self, user_id, url):
        if self.raises:
            raise self.raises
        return self.preview_result

    async def start(self, user_id, url, **kwargs):
        self.start_calls.append({"user_id": user_id, "url": url, **kwargs})
        if self.raises:
            raise self.raises
        return self.record

    async def get(self, user_id, import_id):
        return self.record if import_id == self.record.id else None

    async def list_imports(self, user_id, *, active_only):
        self.list_active_only = active_only
        return self.listed


class _FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id, role) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


def _client(
    service: _FakeService,
    *,
    permissions: frozenset[Permission] = frozenset(
        {Permission.PLAYLISTS_MANAGE_OWN, Permission.DOWNLOADS_REQUEST}
    ),
    limiter: RefreshSessionRateLimiter | None = None,
) -> httpx.AsyncClient:
    app = FastAPI()
    store = _FakePermissionStore(permissions)
    app.include_router(
        build_spotify_imports_router(
            service, store, limiter or RefreshSessionRateLimiter(limit_per_minute=100)  # type: ignore[arg-type]
        )
    )
    app.state.permission_store = store
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def test_preview_200_con_el_contrato_y_sin_la_url_pegada() -> None:
    service = _FakeService()
    existing = AlreadyImported(uuid.uuid4(), "Mi copia", _NOW)
    service.preview_result = PreviewResult(head=_head(), already_imported=[existing])
    async with _client(service) as client:
        response = await client.post(_URL + "/preview", json={"url": _PASTED})
    body = response.json()
    assert response.status_code == 200
    assert body["kind"] == "playlist" and body["spotify_id"] == _SOURCE
    assert body["name_truncated"] is True and body["total"] == 150 and body["skipped_local"] == 1
    assert body["sample"] == [{"title": "Song", "artists": ["A", "B"], "duration_ms": 215_000}]
    assert body["already_imported"][0]["playlist_id"] == str(existing.playlist_id)
    assert body["can_download"] is True and body["is_personalized_mix"] is False
    assert "SECRETTRACKING" not in response.text


async def test_preview_avisa_de_los_mixes_y_can_download_sigue_al_permiso() -> None:
    service = _FakeService()
    service.preview_result = PreviewResult(head=_head("37i9dQZF1E" + "a" * 12, mix=True), already_imported=[])
    async with _client(service, permissions=frozenset({Permission.PLAYLISTS_MANAGE_OWN})) as client:
        body = (await client.post(_URL + "/preview", json={"url": _PASTED})).json()
    assert body["is_personalized_mix"] is True and body["can_download"] is False


@pytest.mark.parametrize("kind", [SpotifyKind.ALBUM, SpotifyKind.TRACK])
async def test_preview_de_album_o_cancion_es_wrong_kind_con_el_tipo_en_la_raiz(kind) -> None:
    service = _FakeService()
    service.raises = WrongKindError(kind)
    async with _client(service) as client:
        response = await client.post(_URL + "/preview", json={"url": _PASTED})
    assert response.status_code == 422
    assert response.json()["code"] == "spotify_import.wrong_kind"
    assert response.json()["kind"] == kind.value


@pytest.mark.parametrize("code", list(ImportErrorCode))
async def test_cada_error_del_proveedor_sale_con_su_estado_y_codigo_de_la_tabla(code) -> None:
    service = _FakeService()
    service.raises = PlaylistImportError(code)
    async with _client(service) as client:
        response = await client.post(_URL + "/preview", json={"url": _PASTED})
    mapping = ERROR_MAP[code]
    assert response.status_code == mapping.http_status
    assert response.json()["code"] == "spotify_import." + mapping.problem_code


def test_la_tabla_de_errores_cubre_todos_los_codigos_y_las_clases_validas() -> None:
    assert set(ERROR_MAP) == set(ImportErrorCode)
    valid = {"not_found", "unavailable", "provider_changed", "incomplete", "rate_limited",
             "upstream_timeout", "too_large", "interrupted"}
    assert {mapping.failure_class for mapping in ERROR_MAP.values()} <= valid


def test_los_estados_de_la_spec_1_8_estan_en_la_tabla() -> None:
    assert (ERROR_MAP[ImportErrorCode.NOT_FOUND].http_status,
            ERROR_MAP[ImportErrorCode.RATE_LIMITED].http_status,
            ERROR_MAP[ImportErrorCode.UPSTREAM_UNAVAILABLE].http_status,
            ERROR_MAP[ImportErrorCode.TOKEN_REJECTED].http_status,
            ERROR_MAP[ImportErrorCode.URL_UNSUPPORTED].http_status) == (404, 503, 504, 503, 422)


async def test_preview_limitado_429_too_many_requests_con_retry_after() -> None:
    limiter = RefreshSessionRateLimiter(limit_per_minute=1)
    async with _client(_FakeService(), limiter=limiter) as client:
        await client.post(_URL + "/preview", json={"url": _PASTED})
        response = await client.post(_URL + "/preview", json={"url": _PASTED})
    assert response.status_code == 429
    assert response.json()["code"] == "spotify_import.too_many_requests"
    assert int(response.headers["Retry-After"]) >= 1


async def test_sin_permiso_de_playlists_403_y_no_llega_al_servicio() -> None:
    service = _FakeService()
    async with _client(service, permissions=frozenset()) as client:
        response = await client.post(_URL, json={"url": _PASTED})
    assert response.status_code == 403 and service.start_calls == []


async def test_post_202_con_location_y_el_permiso_de_descarga_viaja_al_servicio() -> None:
    service = _FakeService()
    async with _client(service, permissions=frozenset({Permission.PLAYLISTS_MANAGE_OWN})) as client:
        response = await client.post(_URL, json={"url": _PASTED, "download": False})
    body = response.json()
    assert response.status_code == 202
    assert response.headers["Location"] == f"{_URL}/{service.record.id}"
    assert body["state"] == "reading" and body["counts"]["total"] is None
    assert body["spotify_url"] == f"https://open.spotify.com/playlist/{_SOURCE}"
    assert service.start_calls[0]["can_download"] is False
    assert service.start_calls[0]["download"] is False
    assert service.start_calls[0]["allow_duplicate"] is False
    assert "SECRETTRACKING" not in response.text


async def test_post_con_download_sin_permiso_403_download_forbidden() -> None:
    service = _FakeService()
    service.raises = DownloadForbiddenError()
    async with _client(service) as client:
        response = await client.post(_URL, json={"url": _PASTED})
    assert response.status_code == 403
    assert response.json()["code"] == "spotify_import.download_forbidden"


async def test_post_ya_importada_409_con_already_imported_en_la_raiz() -> None:
    service = _FakeService()
    existing = AlreadyImported(uuid.uuid4(), "Mi copia", _NOW)
    service.raises = AlreadyImportedError([existing])
    async with _client(service) as client:
        response = await client.post(_URL, json={"url": _PASTED})
    body = response.json()
    assert response.status_code == 409 and body["code"] == "spotify_import.already_imported"
    assert body["already_imported"] == [
        {"playlist_id": str(existing.playlist_id), "name": "Mi copia",
         "imported_at": "2026-10-29T10:00:00.000000Z"}
    ]


async def test_post_con_tope_activo_429_too_many_active_con_retry_after() -> None:
    service = _FakeService()
    service.raises = TooManyActiveError()
    async with _client(service) as client:
        response = await client.post(_URL, json={"url": _PASTED})
    assert response.status_code == 429
    assert response.json()["code"] == "spotify_import.too_many_active"
    assert int(response.headers["Retry-After"]) > 0


async def test_post_con_limite_de_playlists_409_playlist_limit_reached() -> None:
    service = _FakeService()
    service.raises = PlaylistLimitError()
    async with _client(service) as client:
        response = await client.post(_URL, json={"url": _PASTED})
    assert response.status_code == 409 and response.json()["code"] == "playlist.limit_reached"


async def test_post_url_no_admitida_422_y_cuerpo_extra_422() -> None:
    service = _FakeService()
    service.raises = PlaylistImportError(ImportErrorCode.URL_UNSUPPORTED)
    async with _client(service) as client:
        unsupported = await client.post(_URL, json={"url": "https://example.com/x"})
        extra = await client.post(_URL, json={"url": _PASTED, "foo": 1})
    assert unsupported.status_code == 422
    assert unsupported.json()["code"] == "spotify_import.url_unsupported"
    assert extra.status_code == 422


async def test_get_por_id_y_ajena_o_inexistente_404_uniforme() -> None:
    service = _FakeService()
    service.record = _record("finished")
    async with _client(service) as client:
        found = await client.get(f"{_URL}/{service.record.id}")
        other = await client.get(f"{_URL}/{uuid.uuid4()}")
    assert found.status_code == 200 and found.json()["state"] == "finished"
    assert set(found.json()["counts"]) == {
        "total", "skipped_local", "skipped_episode", "matched", "already_on_server",
        "downloaded", "pending", "needs_pick", "not_found", "download_failed",
    }
    assert other.status_code == 404 and other.json()["code"] == "spotify_import.not_found"


async def test_lista_con_items_en_la_raiz_y_filtro_active() -> None:
    service = _FakeService()
    service.listed = [_record("resolving")]
    async with _client(service) as client:
        active = await client.get(_URL + "?active=true")
        assert service.list_active_only is True
        everything = await client.get(_URL)
    assert active.status_code == 200 and active.json()["items"][0]["state"] == "resolving"
    assert service.list_active_only is False and everything.status_code == 200
