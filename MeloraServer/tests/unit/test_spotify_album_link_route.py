"""`POST /me/spotify-imports/album` (M20 S7, spec §1.6): traducción HTTP con servicios falsos."""

from __future__ import annotations

import uuid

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
from melora.interfaces.http.external_album_saver import AlbumSaveError, AlbumSaveFailure
from melora.interfaces.http.spotify_album_link import AlbumLinkResult, LinkOutcome
from melora.library.playlist_import_service import WrongKindError
from melora.providers.catalog import AlbumRef
from melora.providers.playlist_import import AlbumHead, ImportErrorCode, PlaylistImportError
from melora.providers.spotify_import import SpotifyKind

_SESSION = AuthenticatedSession(
    user_id=uuid.uuid4(), session_id=uuid.uuid4(), role="listener", remember_device=False
)
_URL = "/api/v1/me/spotify-imports/album"
_PASTED = "https://open.spotify.com/album/1A2B3C4D5E6F7G8H9I0J1K?si=SECRETTRACKING"
_HEAD = AlbumHead("1A2B3C4D5E6F7G8H9I0J1K", "Dark Side", ("Pink Floyd",))


class _FakeService:
    def __init__(self) -> None:
        self.raises: Exception | None = None

    async def read_album_head(self, url: str) -> AlbumHead:
        if self.raises:
            raise self.raises
        return _HEAD


class _FakeLink:
    def __init__(self) -> None:
        self.result = AlbumLinkResult(LinkOutcome.SAVED, browse_id="MPREb_abc")
        self.save_raises: Exception | None = None
        self.saved: list[str] = []

    async def find(self, user_id, head) -> AlbumLinkResult:
        return self.result

    async def save(self, user_id, session_id, browse_id, ensure_can_create) -> uuid.UUID:
        await ensure_can_create()
        if self.save_raises:
            raise self.save_raises
        self.saved.append(browse_id)
        return uuid.uuid4()


class _FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id, role) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


def _client(
    service: _FakeService,
    link: _FakeLink,
    permissions: frozenset[Permission] = frozenset(
        {Permission.LIBRARY_MANAGE_OWN, Permission.DOWNLOADS_REQUEST}
    ),
    write_rate_limiter: RefreshSessionRateLimiter | None = None,
) -> httpx.AsyncClient:
    app = FastAPI()
    store = _FakePermissionStore(permissions)
    app.include_router(
        build_spotify_imports_router(
            service, store, RefreshSessionRateLimiter(limit_per_minute=100),  # type: ignore[arg-type]
            album_link=link,  # type: ignore[arg-type]
            album_write_rate_limiter=write_rate_limiter or RefreshSessionRateLimiter(limit_per_minute=100),
        )
    )
    app.state.permission_store = store
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def test_confianza_alta_guarda_y_devuelve_la_referencia() -> None:
    link = _FakeLink()
    async with _client(_FakeService(), link) as client:
        response = await client.post(_URL, json={"url": _PASTED})
    assert response.status_code == 200
    assert response.json() == {"outcome": "saved", "album_ref": "ytm:MPREb_abc"}
    assert link.saved == ["MPREb_abc"]
    assert "SECRETTRACKING" not in response.text


async def test_confianza_baja_ofrece_candidatas_con_la_forma_del_cliente_y_no_guarda() -> None:
    link = _FakeLink()
    link.result = AlbumLinkResult(
        LinkOutcome.CHOOSE,
        candidates=(AlbumRef(browse_id="MPREb_x", title="Dark Side", artists=("Pink Floyd",), year=1973),),
    )
    async with _client(_FakeService(), link) as client:
        response = await client.post(_URL, json={"url": _PASTED})
    assert response.status_code == 200
    assert response.json() == {
        "outcome": "choose",
        "candidates": [
            {"browse_id": "MPREb_x", "title": "Dark Side", "artists": ["Pink Floyd"], "year": 1973,
             "track_count": None, "artwork": None}
        ],
    }
    assert link.saved == []


async def test_sin_candidatas_es_404_album_not_found() -> None:
    link = _FakeLink()
    link.result = AlbumLinkResult(LinkOutcome.NOT_FOUND)
    async with _client(_FakeService(), link) as client:
        response = await client.post(_URL, json={"url": _PASTED})
    assert (response.status_code, response.json()["code"]) == (404, "spotify_import.album_not_found")


async def test_crear_la_copia_exige_downloads_request_pero_guardar_una_existente_no() -> None:
    link = _FakeLink()
    only_library = frozenset({Permission.LIBRARY_MANAGE_OWN})
    async with _client(_FakeService(), link, only_library) as client:
        response = await client.post(_URL, json={"url": _PASTED})
    assert response.status_code == 403
    assert link.saved == []


async def test_sin_library_manage_own_es_403() -> None:
    async with _client(_FakeService(), _FakeLink(), frozenset()) as client:
        response = await client.post(_URL, json={"url": _PASTED})
    assert response.status_code == 403


@pytest.mark.parametrize("kind", [SpotifyKind.PLAYLIST, SpotifyKind.TRACK])
async def test_otro_tipo_es_wrong_kind_con_el_tipo_en_la_raiz(kind) -> None:
    service = _FakeService()
    service.raises = WrongKindError(kind)
    async with _client(service, _FakeLink()) as client:
        response = await client.post(_URL, json={"url": _PASTED})
    assert response.status_code == 422
    assert response.json()["code"] == "spotify_import.wrong_kind"
    assert response.json()["kind"] == kind.value


async def test_fallo_de_spotify_usa_el_mapa_de_errores() -> None:
    service = _FakeService()
    service.raises = PlaylistImportError(ImportErrorCode.EMBED_SHAPE_CHANGED)
    async with _client(service, _FakeLink()) as client:
        response = await client.post(_URL, json={"url": _PASTED})
    assert (response.status_code, response.json()["code"]) == (503, "spotify_import.unavailable")


@pytest.mark.parametrize(
    ("failure", "status", "code"),
    [
        (AlbumSaveFailure.RATE_LIMITED, 429, "external.rate_limited"),
        (AlbumSaveFailure.UNAVAILABLE, 503, "provider_unavailable"),
        (AlbumSaveFailure.ALBUM_GONE, 404, "not_found"),
        (AlbumSaveFailure.NOT_IMPORTABLE, 422, "library.album_not_importable"),
        (AlbumSaveFailure.DAILY_CAP, 429, "catalog.album_import_daily_cap"),
    ],
)
async def test_fallos_del_guardado_con_los_codigos_del_put_existente(failure, status, code) -> None:
    link = _FakeLink()
    link.save_raises = AlbumSaveError(failure, limit=20)
    async with _client(_FakeService(), link) as client:
        response = await client.post(_URL, json={"url": _PASTED})
    assert (response.status_code, response.json()["code"]) == (status, code)


async def test_agotado_el_cupo_de_spotify_es_429_sin_leer_ni_buscar() -> None:
    class ForbiddenService:
        async def read_album_head(self, url):
            pytest.fail("agotado el cupo no se debe leer a Spotify")

    class ForbiddenLink(_FakeLink):
        async def find(self, user_id, head):
            pytest.fail("agotado el cupo no se debe buscar")

    limiter = RefreshSessionRateLimiter(limit_per_minute=1)
    assert limiter.hit(str(_SESSION.user_id))[0]  # la vista previa ya gastó el cupo compartido
    app = FastAPI()
    store = _FakePermissionStore(frozenset({Permission.LIBRARY_MANAGE_OWN}))
    app.include_router(
        build_spotify_imports_router(
            ForbiddenService(), store, limiter,  # type: ignore[arg-type]
            album_link=ForbiddenLink(),  # type: ignore[arg-type]
            album_write_rate_limiter=RefreshSessionRateLimiter(limit_per_minute=100),
        )
    )
    app.state.permission_store = store
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        response = await c.post(_URL, json={"url": _PASTED})
    assert (response.status_code, response.json()["code"]) == (429, "spotify_import.too_many_requests")
    assert int(response.headers["Retry-After"]) >= 1


async def test_guardar_comparte_el_cupo_de_escritura_y_responde_429_sin_guardar() -> None:
    link = _FakeLink()
    limiter = RefreshSessionRateLimiter(limit_per_minute=1)
    assert limiter.hit(str(_SESSION.user_id))[0]  # el PUT de álbumes ya gastó el único cupo
    async with _client(_FakeService(), link, write_rate_limiter=limiter) as client:
        response = await client.post(_URL, json={"url": _PASTED})
    assert response.status_code == 429
    assert response.json()["code"] == "rate_limited"
    assert int(response.headers["Retry-After"]) >= 1
    assert link.saved == []
