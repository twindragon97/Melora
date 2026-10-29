"""Enlace de canción de Spotify (M20 S8, spec §1.7 y §9).

Datos SINTÉTICOS (`tests/fixtures/spotify/synthetic/embed_track.html`; la forma del embed de pista es
supuesta, ver su README). Sin red ni base de datos: el servicio se prueba con sus accesos a base de
datos sustituidos; el SQL lo cubre la integración (T4).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http import spotify_track_link as module
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.spotify_imports import build_spotify_imports_router
from melora.interfaces.http.spotify_track_link import (
    LINK_ROW_ITEM_ID,
    SpotifyTrackLinkService,
    TrackLinkOutcome,
    TrackLinkResult,
)
from melora.matching.models import ResolutionState
from melora.matching.service import QueuedOutcome
from melora.providers.playlist_import import ImportedTrack, ImportErrorCode, PlaylistImportError
from melora.providers.spotify_import import SpotifyImportProvider

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "spotify" / "synthetic"
TRACK_ID = "0000000000000000000001"
SESSION = AuthenticatedSession(
    user_id=uuid.uuid4(), session_id=uuid.uuid4(), role="listener", remember_device=False
)


# --- proveedor ---------------------------------------------------------------------------


def provider_serving(body: str, status: int = 200) -> SpotifyImportProvider:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "open.spotify.com"
        assert request.url.path == f"/embed/track/{TRACK_ID}"
        return httpx.Response(status, text=body)

    return SpotifyImportProvider(transport=httpx.MockTransport(handler))


def embed_with(entity: dict) -> str:
    payload = json.dumps({"props": {"pageProps": {"state": {"data": {"entity": entity}}}}})
    return f'<html><script id="__NEXT_DATA__" type="application/json">{payload}</script></html>'


def good_entity(**changes: object) -> dict:
    entity = {
        "type": "track", "uri": f"spotify:track:{TRACK_ID}", "name": "Song",
        "artists": [{"name": "A"}], "duration": 1000,
    }
    return {**entity, **changes}


async def test_lee_la_pista_del_embed() -> None:
    body = (FIXTURES / "embed_track.html").read_text(encoding="utf-8")
    track = await provider_serving(body).read_track(TRACK_ID)
    assert track == ImportedTrack(
        position=0, title="Synthetic Song", artists=("Artist A", "Artist B"), album=None,
        duration_ms=215000, explicit=True, source_track_id=TRACK_ID,
        source_uri=f"spotify:track:{TRACK_ID}",
    )


async def test_sin_artists_los_artistas_salen_de_subtitle() -> None:
    entity = good_entity(subtitle="X, Y")
    del entity["artists"]
    track = await provider_serving(embed_with(entity)).read_track(TRACK_ID)
    assert track.artists == ("X", "Y")


_NO_ARTISTS = {k: v for k, v in good_entity().items() if k != "artists"}


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ("<html>nada</html>", 200, ImportErrorCode.EMBED_SHAPE_CHANGED),
        (embed_with(good_entity(type="album")), 200, ImportErrorCode.PROVIDER_CHANGED),
        (embed_with(good_entity(type=None)), 200, ImportErrorCode.PROVIDER_CHANGED),
        (embed_with(good_entity(name=5)), 200, ImportErrorCode.PROVIDER_CHANGED),
        (embed_with(good_entity(uri="spotify:track:0000000000000000000002")), 200, ImportErrorCode.PROVIDER_CHANGED),
        (embed_with(good_entity(uri="spotify:episode:x")), 200, ImportErrorCode.PROVIDER_CHANGED),
        (embed_with(_NO_ARTISTS), 200, ImportErrorCode.EMBED_SHAPE_CHANGED),
        ("", 404, ImportErrorCode.NOT_FOUND),
    ],
)
async def test_un_cambio_de_forma_falla_nunca_en_silencio(body: str, status: int, code: ImportErrorCode) -> None:
    with pytest.raises(PlaylistImportError) as caught:
        await provider_serving(body, status).read_track(TRACK_ID)
    assert caught.value.code is code


async def test_id_mal_formado_no_sale_a_la_red() -> None:
    provider = SpotifyImportProvider(transport=httpx.MockTransport(lambda r: pytest.fail("sin red")))
    with pytest.raises(PlaylistImportError) as caught:
        await provider.read_track("../../etc")
    assert caught.value.code is ImportErrorCode.URL_UNSUPPORTED


# --- servicio ----------------------------------------------------------------------------


class FakeProvider:
    def __init__(self) -> None:
        self.reads = 0

    async def read_track(self, source_id: str) -> ImportedTrack:
        self.reads += 1
        return ImportedTrack(0, "Song", ("A",), None, 1000, False, source_id, f"spotify:track:{source_id}")


class FakeResolution:
    def __init__(self, outcome: QueuedOutcome) -> None:
        self.outcome = outcome
        self.calls = 0

    async def resolve_queued(self, resolution_id, *, cap, artwork_store=None) -> QueuedOutcome:
        self.calls += 1
        return self.outcome


class Service(SpotifyTrackLinkService):
    """El servicio con sus accesos a base de datos sustituidos."""

    def __init__(
        self, resolution: FakeResolution, provider: FakeProvider, resolve_timeout_seconds: float = 60
    ) -> None:
        self.sleeps: list[float] = []

        async def fake_sleep(seconds: float) -> None:
            self.sleeps.append(seconds)

        super().__init__(  # type: ignore[arg-type]
            None, None, provider, resolution, None, search_result_daily_cap=5,
            resolve_timeout_seconds=resolve_timeout_seconds, sleep=fake_sleep,
        )
        self.state_script: list[str] = []  # lo que va viendo cada relectura tras la primera
        self.mapped: uuid.UUID | None = None
        self.mapped_after_search: uuid.UUID | None = None
        self.own_state: str | None = "queued"
        self.resolution_id = uuid.uuid4()
        self.opened: list[uuid.UUID] = []
        self.resolution_created = False

    async def _mapped_track(self, source_reference):
        assert source_reference == f"spotify:track:{TRACK_ID}"
        return self.mapped_after_search if self.resolution_created else self.mapped

    async def _open_resolution(self, user_id, track):
        self.resolution_created = True
        return self.resolution_id, None

    async def _state_of(self, resolution_id, user_id):
        if self.sleeps and self.state_script:
            return self.state_script.pop(0)
        return self.own_state

    async def _retry_after_s(self, user_id):
        return 777

    async def _open(self, session, track_id):
        self.opened.append(track_id)
        return TrackLinkResult(TrackLinkOutcome.OPEN, row={"track": str(track_id)})


async def allow() -> None:
    return None


async def deny() -> None:
    raise PermissionError


def build(outcome: QueuedOutcome | None = None) -> tuple[Service, FakeProvider, FakeResolution]:
    provider = FakeProvider()
    resolution = FakeResolution(outcome or QueuedOutcome(state=ResolutionState.NO_CANDIDATES))
    return Service(resolution, provider), provider, resolution


async def test_mapeo_ya_resuelto_abre_sin_llamar_al_proveedor_ni_buscar() -> None:
    service, provider, resolution = build()
    service.mapped = uuid.uuid4()
    result = await service.link(SESSION, TRACK_ID, deny)  # ni siquiera pide permiso de crear
    assert result.outcome is TrackLinkOutcome.OPEN
    assert service.opened == [service.mapped]
    assert (provider.reads, resolution.calls) == (0, 0)


async def test_confianza_alta_abre_la_pista_materializada() -> None:
    track_id = uuid.uuid4()
    service, provider, resolution = build(
        QueuedOutcome(state=ResolutionState.RESOLVED_AUTO, track_id=track_id)
    )
    result = await service.link(SESSION, TRACK_ID, allow)
    assert result.outcome is TrackLinkOutcome.OPEN
    assert service.opened == [track_id]
    assert (provider.reads, resolution.calls) == (1, 1)


async def test_confianza_dudosa_es_pick_y_no_abre_pista() -> None:
    service, _, _ = build(QueuedOutcome(state=ResolutionState.NEEDS_CHOICE))
    result = await service.link(SESSION, TRACK_ID, allow)
    assert (result.outcome, result.resolution_id) == (TrackLinkOutcome.PICK, service.resolution_id)
    assert service.opened == []


async def test_expediente_propio_ya_en_needs_choice_no_vuelve_a_buscar() -> None:
    service, _, resolution = build()
    service.own_state = ResolutionState.NEEDS_CHOICE.value
    result = await service.link(SESSION, TRACK_ID, allow)
    assert result.outcome is TrackLinkOutcome.PICK
    assert resolution.calls == 0


@pytest.mark.parametrize("state", [ResolutionState.NO_CANDIDATES, ResolutionState.INSUFFICIENT_METADATA])
async def test_sin_candidatas_es_not_found(state: ResolutionState) -> None:
    service, _, _ = build(QueuedOutcome(state=state))
    assert (await service.link(SESSION, TRACK_ID, allow)).outcome is TrackLinkOutcome.NOT_FOUND


async def test_tope_diario_lleva_retry_after() -> None:
    service, _, _ = build(QueuedOutcome(state=ResolutionState.QUEUED, daily_cap=True))
    result = await service.link(SESSION, TRACK_ID, allow)
    assert (result.outcome, result.retry_after_s) == (TrackLinkOutcome.DAILY_LIMIT, 777)


async def test_fallo_transitorio_distingue_limite_de_proveedor() -> None:
    limited, _, _ = build(QueuedOutcome(state=ResolutionState.TRANSIENT_FAILURE, rate_limited=True))
    assert (await limited.link(SESSION, TRACK_ID, allow)).outcome is TrackLinkOutcome.RATE_LIMITED
    down, _, _ = build(QueuedOutcome(state=ResolutionState.TRANSIENT_FAILURE))
    assert (await down.link(SESSION, TRACK_ID, allow)).outcome is TrackLinkOutcome.UNAVAILABLE


async def test_expediente_cerrado_por_otro_camino_abre_el_mapeo_que_aparecio() -> None:
    service, _, _ = build(QueuedOutcome(state=ResolutionState.QUEUED))
    service.mapped_after_search = uuid.uuid4()
    result = await service.link(SESSION, TRACK_ID, allow)
    assert result.outcome is TrackLinkOutcome.OPEN
    assert service.opened == [service.mapped_after_search]


async def test_perdedora_de_la_carrera_espera_y_responde_lo_que_la_ganadora() -> None:
    """La ganadora tiene el expediente en `queued`; al relerlo lo deja en `needs_choice`."""
    service, _, _ = build(QueuedOutcome(state=ResolutionState.QUEUED))
    service.state_script = ["queued", ResolutionState.NEEDS_CHOICE.value]
    result = await service.link(SESSION, TRACK_ID, allow)
    assert (result.outcome, result.resolution_id) == (TrackLinkOutcome.PICK, service.resolution_id)
    assert len(service.sleeps) == 2


async def test_perdedora_cuya_ganadora_no_halla_candidatas_es_not_found() -> None:
    service, _, _ = build(QueuedOutcome(state=ResolutionState.QUEUED))
    service.state_script = [ResolutionState.NO_CANDIDATES.value]
    assert (await service.link(SESSION, TRACK_ID, allow)).outcome is TrackLinkOutcome.NOT_FOUND


async def test_si_nunca_sale_de_queued_la_espera_es_acotada_y_da_503() -> None:
    service, _, _ = build(QueuedOutcome(state=ResolutionState.QUEUED))
    result = await service.link(SESSION, TRACK_ID, allow)
    assert result.outcome is TrackLinkOutcome.UNAVAILABLE
    assert result.retry_after_s == module.QUEUED_WAIT_RETRY_AFTER_S
    assert len(service.sleeps) == module.QUEUED_WAIT_POLLS
    assert sum(service.sleeps) <= 5


class HangingResolution:
    async def resolve_queued(self, resolution_id, *, cap, artwork_store=None) -> QueuedOutcome:
        await asyncio.sleep(3600)
        raise AssertionError("inalcanzable")


async def test_resolucion_que_vence_el_plazo_es_unavailable_con_retry_after() -> None:
    """El expediente no se toca al vencer: sigue en `queued` para el runner o el reintento."""
    service = Service(HangingResolution(), FakeProvider(), resolve_timeout_seconds=0.01)  # type: ignore[arg-type]
    result = await service.link(SESSION, TRACK_ID, allow)
    assert (result.outcome, result.retry_after_s) == (
        TrackLinkOutcome.UNAVAILABLE, module.QUEUED_WAIT_RETRY_AFTER_S,
    )
    assert service.own_state == "queued"


async def test_sin_permiso_para_crear_no_se_llama_al_proveedor() -> None:
    service, provider, _ = build()
    with pytest.raises(PermissionError):
        await service.link(SESSION, TRACK_ID, deny)
    assert provider.reads == 0


async def test_la_fila_open_lleva_item_id_texto_y_posicion_cero(monkeypatch: pytest.MonkeyPatch) -> None:
    """El cliente (`TrackListItemResponse.fromJson`) exige `item_id` texto y `position` entero."""
    seen: dict[str, object] = {}

    class Connection:
        async def scalar(self, *args, **kwargs):
            return "vid"

    class Engine:
        @asynccontextmanager
        async def connect(self):
            yield Connection()

    async def inputs(connection, session, track_ids, progress_cache=None):
        return object()

    async def permissions(store, session, catalog):
        return frozenset()

    def row(catalog, permissions, track_id, **kwargs):
        seen.update(kwargs)
        return {"track": {}}

    monkeypatch.setattr(module, "load_catalog_row_inputs", inputs)
    monkeypatch.setattr(module, "row_permissions", permissions)
    monkeypatch.setattr(module, "catalog_row", row)
    service = SpotifyTrackLinkService(Engine(), None, None, None, None, search_result_daily_cap=1, resolve_timeout_seconds=1)  # type: ignore[arg-type]
    result = await service._open(SESSION, uuid.uuid4())
    assert result.outcome is TrackLinkOutcome.OPEN
    assert seen["item_id"] == LINK_ROW_ITEM_ID and isinstance(seen["item_id"], str)
    assert seen["position"] == 0 and seen["video_id"] == "vid"


# --- ruta --------------------------------------------------------------------------------

URL = "/api/v1/me/spotify-imports/track"
PASTED = f"https://open.spotify.com/track/{TRACK_ID}?si=SECRETTRACKING"


class FakeLink:
    def __init__(self, result: TrackLinkResult) -> None:
        self.result = result

    async def link(self, session, source_id, ensure_can_resolve) -> TrackLinkResult:
        await ensure_can_resolve()
        return self.result


class FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id, role) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


def client(
    result: TrackLinkResult,
    permissions=frozenset({Permission.DOWNLOADS_REQUEST}),
    limiter: RefreshSessionRateLimiter | None = None,
) -> httpx.AsyncClient:
    app = FastAPI()
    store = FakePermissionStore(permissions)
    app.include_router(
        build_spotify_imports_router(
            None, store, limiter or RefreshSessionRateLimiter(limit_per_minute=100),  # type: ignore[arg-type]
            track_link=FakeLink(result),  # type: ignore[arg-type]
        )
    )
    app.state.permission_store = store
    app.dependency_overrides[require_session] = lambda: SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def test_ruta_open_pick_y_errores() -> None:
    rid = uuid.uuid4()
    async with client(TrackLinkResult(TrackLinkOutcome.OPEN, row={"item_id": "x"})) as c:
        response = await c.post(URL, json={"url": PASTED})
    assert response.json() == {"outcome": "open", "row": {"item_id": "x"}}
    assert "SECRETTRACKING" not in response.text
    async with client(TrackLinkResult(TrackLinkOutcome.PICK, resolution_id=rid)) as c:
        assert (await c.post(URL, json={"url": PASTED})).json() == {
            "outcome": "pick", "resolution_id": str(rid),
        }
    async with client(TrackLinkResult(TrackLinkOutcome.NOT_FOUND)) as c:
        response = await c.post(URL, json={"url": PASTED})
    assert (response.status_code, response.json()["code"]) == (404, "spotify_import.track_not_found")
    async with client(TrackLinkResult(TrackLinkOutcome.DAILY_LIMIT, retry_after_s=60)) as c:
        response = await c.post(URL, json={"url": PASTED})
    body = response.json()
    assert (response.status_code, body["code"], body["retry_after_s"]) == (429, "spotify_import.daily_limit", 60)
    assert response.headers["retry-after"] == "60"
    async with client(TrackLinkResult(TrackLinkOutcome.UNAVAILABLE)) as c:
        assert (await c.post(URL, json={"url": PASTED})).status_code == 503


class ForbiddenLink:
    async def link(self, session, source_id, ensure_can_resolve):
        pytest.fail("agotado el cupo no se debe leer a Spotify ni buscar")


async def test_ruta_agotado_el_cupo_es_429_sin_llamar_al_servicio_y_el_cupo_es_el_de_la_vista_previa() -> None:
    limiter = RefreshSessionRateLimiter(limit_per_minute=1)
    assert limiter.hit(str(SESSION.user_id))[0]  # la vista previa (o /album) gastó el único cupo
    app = FastAPI()
    store = FakePermissionStore(frozenset({Permission.DOWNLOADS_REQUEST}))
    app.include_router(
        build_spotify_imports_router(None, store, limiter, track_link=ForbiddenLink())  # type: ignore[arg-type]
    )
    app.state.permission_store = store
    app.dependency_overrides[require_session] = lambda: SESSION
    install_error_handlers(app)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        response = await c.post(URL, json={"url": PASTED})
    assert (response.status_code, response.json()["code"]) == (429, "spotify_import.too_many_requests")
    assert int(response.headers["Retry-After"]) >= 1


async def test_ruta_enlace_de_otro_tipo_es_wrong_kind_y_sin_permiso_403() -> None:
    result = TrackLinkResult(TrackLinkOutcome.OPEN, row={})
    async with client(result) as c:
        response = await c.post(URL, json={"url": "https://open.spotify.com/album/1A2B3C4D5E6F7G8H9I0J1K"})
    assert (response.status_code, response.json()["code"], response.json()["kind"]) == (
        422, "spotify_import.wrong_kind", "album",
    )
    async with client(result, frozenset()) as c:
        assert (await c.post(URL, json={"url": PASTED})).status_code == 403
