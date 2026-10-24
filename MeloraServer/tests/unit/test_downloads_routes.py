"""`routes/downloads.py` (M13), sin base real.

Mismo patrón que `test_acquisition_withdraw.py`: lo que se sustituye aquí es
`AcquisitionService` entero -- un doble que devuelve lo que cada caso
necesita --, nunca PostgreSQL. Lo que estas pruebas comprueban es la
**traducción HTTP**: qué código y qué cuerpo produce cada combinación de
`outcome`/`created`, que los cuatro errores de dominio caen en el `problem+json`
que les toca, y las dos garantías de aislamiento que no pueden depender de que
quien llame se acuerde (D-83: el enmascaramiento de `cancel`; la ausencia de
permiso nunca crea nada).

La integración -- la misma ruta contra PostgreSQL real, con `AcquisitionService`
de verdad -- es un encargo aparte.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from dataclasses import dataclass, field
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

from melora.acquisition.models import (
    BulkDeferredReason,
    RequesterState,
    BulkItemState,
    JobPhase,
    JobState,
    RequesterOrigin,
)
from melora.acquisition.service import (
    ActiveRequestQuotaExceededError,
    AcquisitionService,
    EnsuredAvailability,
    EnsureOutcome,
    OnFailedPolicy,
    OwnDownloadList,
    OwnDownloadSources,
    TrackIdentityNotConfirmedError,
    TrackNotFoundError,
    VariantKeyMismatchError,
    VersionedOwnDownload,
    WithdrawOutcome,
)
from melora.acquisition.bulk_store import BulkItemSnapshot
from melora.acquisition.store import FailedJob, OwnDownloadSnapshot
from melora.catalog.availability import TrackAvailability
from melora.interfaces.http.local_track_metadata import LocalTrackMetadata
from melora.matching.store import OpenPick
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.downloads import build_downloads_router
from melora.platform.errors import DatabaseUnavailableError

_USER_ID = uuid.uuid4()
_TRACK_ID = uuid.uuid4()
_JOB_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID,
    session_id=uuid.uuid4(),
    role="listener",
    remember_device=False,
)


class _FakePermissionStore:
    """Concede exactamente lo que la prueba le diga, sin tocar la base."""

    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


@dataclass
class _FakeAcquisitionService:
    """Sustituye `AcquisitionService` entero. Cada método devuelve lo que la
    prueba haya puesto en su atributo correspondiente, o lanza la excepción
    puesta ahí; y cuenta llamadas para las pruebas que afirman "nunca se
    llamó" (el caso del permiso que falta, sobre todo).
    """

    ensure_playable_result: EnsuredAvailability | Exception | None = None
    read_own_download_result: OwnDownloadSnapshot | None = None
    list_own_downloads_result: list[OwnDownloadSnapshot] = field(default_factory=list)
    download_version: int = 0
    download_version_error: Exception | None = None
    batch_items: list[BulkItemSnapshot] = field(default_factory=list)
    paused_by_you: bool = False
    open_picks: list[OpenPick] = field(default_factory=list)
    failed_jobs: list[FailedJob] = field(default_factory=list)
    withdraw_request_result: WithdrawOutcome = WithdrawOutcome.WITHDRAWN
    ensure_playable_calls: list[dict[str, object]] = field(default_factory=list)
    withdraw_request_calls: list[dict[str, object]] = field(default_factory=list)

    async def ensure_playable(self, **kwargs: object) -> EnsuredAvailability:
        self.ensure_playable_calls.append(kwargs)
        if isinstance(self.ensure_playable_result, Exception):
            raise self.ensure_playable_result
        assert self.ensure_playable_result is not None
        return self.ensure_playable_result

    async def read_own_download(
        self, *, job_id: UUID, user_id: UUID
    ) -> OwnDownloadSnapshot | None:
        return self.read_own_download_result

    async def read_own_download_versioned(
        self, *, job_id: UUID, user_id: UUID
    ) -> VersionedOwnDownload:
        return VersionedOwnDownload(
            version=self.download_version, snapshot=self.read_own_download_result
        )

    async def read_download_version(self, *, user_id: UUID) -> int:
        if self.download_version_error is not None:
            raise self.download_version_error
        return self.download_version

    async def list_own_downloads(self, *, user_id: UUID) -> OwnDownloadList:
        return OwnDownloadList(
            version=self.download_version, jobs=self.list_own_downloads_result
        )

    async def read_own_download_sources(
        self, *, user_id: UUID, progress_cache: object = None
    ) -> OwnDownloadSources:
        return OwnDownloadSources(
            version=self.download_version,
            live_jobs=self.list_own_downloads_result,
            batch_items=self.batch_items,
            open_picks=self.open_picks,
            failed_jobs=self.failed_jobs,
            paused_by_you=self.paused_by_you,
        )

    async def withdraw_request(
        self, *, job_id: UUID, user_id: UUID
    ) -> WithdrawOutcome:
        self.withdraw_request_calls.append({"job_id": job_id, "user_id": user_id})
        if isinstance(self.withdraw_request_result, Exception):
            raise self.withdraw_request_result
        return self.withdraw_request_result


_METADATA: dict[UUID, LocalTrackMetadata] = {}


async def _load_metadata(track_ids):
    return {track_id: _METADATA[track_id] for track_id in track_ids if track_id in _METADATA}


def _app(
    service: AcquisitionService,
    *,
    permissions: frozenset[Permission] = frozenset({Permission.DOWNLOADS_REQUEST}),
    rate_limiter: RefreshSessionRateLimiter | None = None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(
        build_downloads_router(
            service, rate_limiter or RefreshSessionRateLimiter(), _load_metadata
        )
    )
    app.state.permission_store = _FakePermissionStore(permissions)
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )


def _snapshot(
    *,
    job_id: UUID = _JOB_ID,
    track_id: UUID = _TRACK_ID,
    variant_key: str = "studio",
    state: JobState = JobState.QUEUED,
    phase: JobPhase | None = None,
    bytes_done: int = 0,
    bytes_total: int | None = None,
    failure_reason: str | None = None,
) -> OwnDownloadSnapshot:
    return OwnDownloadSnapshot(
        job_id=job_id,
        track_id=track_id,
        variant_key=variant_key,
        state=state,
        phase=phase,
        bytes_done=bytes_done,
        bytes_total=bytes_total,
        failure_reason=failure_reason,
        requester_state=RequesterState.ACTIVE,
    )


_BODY = {
    "track_id": str(_TRACK_ID),
    "variant_key": "studio",
    "origin": RequesterOrigin.EXPLICIT_DOWNLOAD.value,
}


# --- POST /me/downloads: las cuatro filas de la tabla ----------------------


async def test_already_in_pool_no_crea_job_y_responde_200() -> None:
    service = _FakeAcquisitionService(
        ensure_playable_result=EnsuredAvailability(
            outcome=EnsureOutcome.ALREADY_IN_POOL,
            track_id=_TRACK_ID,
            job_id=None,
            job_state=None,
            created=False,
        ),
        download_version=41,
    )
    async with _client(_app(service)) as client:
        response = await client.post("/api/v1/me/downloads", json=_BODY)

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "already_in_pool"
    assert body["version"] == 41
    assert body["track"] == {"id": str(_TRACK_ID), "availability": "available"}
    assert "download" not in body


async def test_job_creado_responde_201() -> None:
    service = _FakeAcquisitionService(
        ensure_playable_result=EnsuredAvailability(
            outcome=EnsureOutcome.ACCEPTED,
            track_id=_TRACK_ID,
            job_id=_JOB_ID,
            job_state=JobState.REQUESTED,
            created=True,
        ),
        read_own_download_result=_snapshot(state=JobState.REQUESTED),
        download_version=42,
    )
    async with _client(_app(service)) as client:
        response = await client.post("/api/v1/me/downloads", json=_BODY)

    assert response.status_code == 201
    body = response.json()
    assert body["result"] == "created"
    assert body["version"] == 42
    assert body["download"]["job_id"] == str(_JOB_ID)
    assert body["download"]["state"] == "requested"


async def test_job_activo_existente_propio_o_ajeno_responde_200_joined() -> None:
    """Mismo `job_id`, sin revelar que hay otros solicitantes (D-34) -- el
    cuerpo no lleva ningún campo de atribución porque `OwnDownloadSnapshot`
    ya no lo trae (ver su docstring en `acquisition/store.py`).
    """
    service = _FakeAcquisitionService(
        ensure_playable_result=EnsuredAvailability(
            outcome=EnsureOutcome.ACCEPTED,
            track_id=_TRACK_ID,
            job_id=_JOB_ID,
            job_state=JobState.DOWNLOADING,
            created=False,
        ),
        read_own_download_result=_snapshot(
            state=JobState.DOWNLOADING, bytes_done=512, bytes_total=2048
        ),
        download_version=43,
    )
    async with _client(_app(service)) as client:
        response = await client.post("/api/v1/me/downloads", json=_BODY)

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "joined"
    assert body["version"] == 43
    assert body["download"]["job_id"] == str(_JOB_ID)
    assert body["download"]["percent"] == 25.0
    assert set(body["download"]) == {
        "job_id",
        "track_id",
        "variant_key",
        "state",
        "phase",
        "bytes_done",
        "bytes_total",
        "percent",
        "speed_bps",
        "eta_s",
        "failure_reason",
    }


async def test_failed_propio_con_skip_no_crea_ni_se_une_responde_200() -> None:
    """m13-download.md §6.1: ni `created` ni `joined` -- la pista sigue
    fallida a propósito, en espera de un `on_failed=retry` explícito.
    """
    service = _FakeAcquisitionService(
        ensure_playable_result=EnsuredAvailability(
            outcome=EnsureOutcome.PREVIOUS_FAILURE_SKIPPED,
            track_id=_TRACK_ID,
            job_id=_JOB_ID,
            job_state=JobState.FAILED,
            created=False,
        ),
        read_own_download_result=_snapshot(
            state=JobState.FAILED, failure_reason="not_found"
        ),
        download_version=44,
    )
    async with _client(_app(service)) as client:
        response = await client.post("/api/v1/me/downloads", json=_BODY)

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "previous_failure_skipped"
    assert body["version"] == 44
    assert body["download"]["state"] == "failed"
    assert body["download"]["failure_reason"] == "not_found"


async def test_on_failed_retry_viaja_al_servicio() -> None:
    """El campo que esta pieza añadió al cuerpo (ver el docstring del módulo,
    punto 2): tiene que llegar a `ensure_playable` tal cual, y por defecto
    ser `skip` cuando el cliente no lo manda.
    """
    service = _FakeAcquisitionService(
        ensure_playable_result=EnsuredAvailability(
            outcome=EnsureOutcome.ACCEPTED,
            track_id=_TRACK_ID,
            job_id=_JOB_ID,
            job_state=JobState.QUEUED,
            created=True,
        ),
        read_own_download_result=_snapshot(),
    )
    async with _client(_app(service)) as client:
        await client.post("/api/v1/me/downloads", json={**_BODY, "on_failed": "retry"})
        await client.post("/api/v1/me/downloads", json=_BODY)

    assert service.ensure_playable_calls[0]["on_failed"] is OnFailedPolicy.RETRY
    assert service.ensure_playable_calls[1]["on_failed"] is OnFailedPolicy.SKIP


async def test_fila_del_job_no_encontrada_tras_admitir_usa_la_reserva() -> None:
    """Carrera teórica: `read_own_download` no encuentra la fila justo
    después de admitir. La respuesta sigue siendo honesta sobre lo que la
    admisión ya hizo, con lo que `EnsuredAvailability` sabe.
    """
    service = _FakeAcquisitionService(
        ensure_playable_result=EnsuredAvailability(
            outcome=EnsureOutcome.ACCEPTED,
            track_id=_TRACK_ID,
            job_id=_JOB_ID,
            job_state=JobState.REQUESTED,
            created=True,
        ),
        read_own_download_result=None,
    )
    async with _client(_app(service)) as client:
        response = await client.post("/api/v1/me/downloads", json=_BODY)

    assert response.status_code == 201
    body = response.json()
    assert body["download"]["job_id"] == str(_JOB_ID)
    assert body["download"]["state"] == "requested"
    assert body["download"]["bytes_total"] is None
    assert body["download"]["percent"] is None


# --- El permiso: nunca un job silencioso ------------------------------------


async def test_sin_permiso_403_y_jamas_llama_al_servicio() -> None:
    service = _FakeAcquisitionService(
        ensure_playable_result=EnsuredAvailability(
            outcome=EnsureOutcome.ACCEPTED,
            track_id=_TRACK_ID,
            job_id=_JOB_ID,
            job_state=JobState.REQUESTED,
            created=True,
        )
    )
    async with _client(_app(service, permissions=frozenset())) as client:
        response = await client.post("/api/v1/me/downloads", json=_BODY)

    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    # La garantía dura del encargo: sin el permiso, el servicio de dominio no
    # se llega a invocar -- no hay ninguna rama en la que "casi" se cree un job.
    assert service.ensure_playable_calls == []


# --- Los cuatro errores de dominio, cada uno con su código ------------------


async def test_pista_inexistente_404() -> None:
    service = _FakeAcquisitionService(
        ensure_playable_result=TrackNotFoundError("no existe")
    )
    async with _client(_app(service)) as client:
        response = await client.post("/api/v1/me/downloads", json=_BODY)

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


async def test_variant_key_no_coincide_422() -> None:
    service = _FakeAcquisitionService(
        ensure_playable_result=VariantKeyMismatchError("no coincide")
    )
    async with _client(_app(service)) as client:
        response = await client.post("/api/v1/me/downloads", json=_BODY)

    assert response.status_code == 422
    assert response.json()["code"] == "variant_key_mismatch"


async def test_identidad_no_confirmada_409() -> None:
    service = _FakeAcquisitionService(
        ensure_playable_result=TrackIdentityNotConfirmedError("sin identidad")
    )
    async with _client(_app(service)) as client:
        response = await client.post("/api/v1/me/downloads", json=_BODY)

    assert response.status_code == 409
    assert response.json()["code"] == "identity_not_confirmed"


async def test_cuota_superada_429_con_limite_y_recuento() -> None:
    service = _FakeAcquisitionService(
        ensure_playable_result=ActiveRequestQuotaExceededError(limit=5, active=5)
    )
    async with _client(_app(service)) as client:
        response = await client.post("/api/v1/me/downloads", json=_BODY)

    assert response.status_code == 429
    body = response.json()
    assert body["code"] == "too_many_active_requests"
    assert body["limit"] == 5
    assert body["active"] == 5


async def test_base_de_datos_no_disponible_503_con_retry_after() -> None:
    service = _FakeAcquisitionService(
        ensure_playable_result=DatabaseUnavailableError("caída")
    )
    async with _client(_app(service)) as client:
        response = await client.post("/api/v1/me/downloads", json=_BODY)

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"


async def test_base_cae_al_leer_la_version_tras_admitir_503_no_500() -> None:
    # La admisión ya hizo COMMIT; la caída llega en la lectura de la versión
    # de `already_in_pool`. Debe salir 503 como el resto, no el 500 genérico.
    service = _FakeAcquisitionService(
        ensure_playable_result=EnsuredAvailability(
            outcome=EnsureOutcome.ALREADY_IN_POOL,
            track_id=_TRACK_ID,
            job_id=None,
            job_state=None,
            created=False,
        ),
        download_version_error=DatabaseUnavailableError("caída"),
    )
    async with _client(_app(service)) as client:
        response = await client.post("/api/v1/me/downloads", json=_BODY)

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"


# --- El límite por usuario de esta ruta -------------------------------------


async def test_limite_por_minuto_429_y_no_llega_al_servicio() -> None:
    rate_limiter = RefreshSessionRateLimiter(limit_per_minute=1)
    service = _FakeAcquisitionService(
        ensure_playable_result=EnsuredAvailability(
            outcome=EnsureOutcome.ALREADY_IN_POOL,
            track_id=_TRACK_ID,
            job_id=None,
            job_state=None,
            created=False,
        )
    )
    async with _client(_app(service, rate_limiter=rate_limiter)) as client:
        first = await client.post("/api/v1/me/downloads", json=_BODY)
        second = await client.post("/api/v1/me/downloads", json=_BODY)

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.json()["code"] == "rate_limited"
    assert len(service.ensure_playable_calls) == 1


# --- GET /me/downloads: sólo lo propio, con el progreso de §11 -------------


async def test_lista_las_propias_con_percent_null_sin_bytes_total() -> None:
    service = _FakeAcquisitionService(
        list_own_downloads_result=[
            _snapshot(bytes_done=100, bytes_total=None),
            _snapshot(job_id=uuid.uuid4(), bytes_done=0, bytes_total=0),
        ]
    )
    async with _client(_app(service)) as client:
        response = await client.get("/api/v1/me/downloads")

    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 2
    # D-37: sin `bytes_total` (o con uno degenerado a cero), `percent` es
    # `null`, nunca un número inventado.
    assert items[0]["percent"] is None
    assert items[1]["percent"] is None
    assert items[0]["speed_bps"] is None
    assert items[0]["eta_s"] is None


async def test_filas_internas_llevan_display_snapshot_del_catalogo_sin_track() -> None:
    other_track = uuid.uuid4()
    _METADATA[_TRACK_ID] = LocalTrackMetadata(
        track_id=_TRACK_ID, title="Titulo", duration_ms=180000, variant={}, variant_key="studio",
        album_id=None, album_title=None,
        artists=({"name": "A", "position": 0}, {"name": "B", "position": 1}),
        shared_availability=TrackAvailability.METADATA_ONLY,
    )
    service = _FakeAcquisitionService(
        list_own_downloads_result=[
            _snapshot(),
            _snapshot(job_id=uuid.UUID(int=_JOB_ID.int + 1), track_id=other_track),
        ]
    )
    try:
        async with _client(_app(service)) as client:
            response = await client.get("/api/v1/me/downloads?view=rows")
    finally:
        _METADATA.clear()

    first, second = response.json()["items"]
    assert first["display_snapshot"] == {
        "title": "Titulo", "artists": ["A", "B"], "duration": 180000, "thumbnail": None,
    }
    assert second["display_snapshot"] is None
    assert "track" not in first and "track" not in second


_LEGACY_KEYS = {
    "job_id", "track_id", "variant_key", "state", "phase", "bytes_done",
    "bytes_total", "percent", "speed_bps", "eta_s", "failure_reason",
}


def _multi_source_service() -> _FakeAcquisitionService:
    """Un job vivo, un item externo diferido, un pick abierto y un job fallido
    de pistas distintas: cuatro filas en `view=rows`, una sola en la vista por defecto.
    """
    now = datetime.now(UTC)
    external = BulkItemSnapshot(
        id=uuid.uuid4(), bulk_id=uuid.uuid4(), position=0, track_id=None, variant_key=None,
        external_video_id="vid1", display_snapshot={"title": "X"}, job_id=None,
        resolution_id=None, state=BulkItemState.DEFERRED,
        deferred_reason=BulkDeferredReason.QUOTA, failure_class=None, attempts=0,
        next_attempt_at=None, created_at=now, resolved_at=None,
    )
    return _FakeAcquisitionService(
        download_version=42,
        list_own_downloads_result=[_snapshot(state=JobState.DOWNLOADING)],
        batch_items=[external],
        open_picks=[
            OpenPick(track_id=uuid.uuid4(), variant_key="studio", resolution_id=uuid.uuid4())
        ],
        failed_jobs=[
            FailedJob(
                snapshot=_snapshot(
                    job_id=uuid.uuid4(), track_id=uuid.uuid4(), state=JobState.FAILED
                ),
                failure_class="no_match",
            )
        ],
    )


async def test_vista_por_defecto_solo_jobs_vivos_con_las_once_claves() -> None:
    async with _client(_app(_multi_source_service())) as client:
        response = await client.get("/api/v1/me/downloads")

    assert response.status_code == 200
    items = response.json()["items"]
    assert response.json()["version"] == 42
    assert len(items) == 1
    assert set(items[0]) == _LEGACY_KEYS
    assert all(isinstance(item["job_id"], str) and isinstance(item["track_id"], str) for item in items)


async def test_view_rows_trae_las_cuatro_fuentes_con_claves_nuevas() -> None:
    async with _client(_app(_multi_source_service())) as client:
        response = await client.get("/api/v1/me/downloads?view=rows")

    assert response.status_code == 200
    assert response.json()["version"] == 42
    items = response.json()["items"]
    assert len(items) == 4
    assert all(_LEGACY_KEYS < set(item) for item in items)
    assert any(item["job_id"] is None for item in items)
    assert any(item["track_id"] is None for item in items)


async def test_view_rows_trae_tambien_el_resumen_de_las_mismas_filas() -> None:
    async with _client(_app(_multi_source_service())) as client:
        rows = await client.get("/api/v1/me/downloads?view=rows")
        summary = await client.get("/api/v1/me/downloads?view=summary")

    expected = {key: value for key, value in summary.json().items() if key != "version"}
    assert rows.json()["summary"] == expected
    assert sum(expected.values()) == len(rows.json()["items"])


async def test_view_summary_cuenta_las_filas_deduplicadas() -> None:
    async with _client(_app(_multi_source_service())) as client:
        response = await client.get("/api/v1/me/downloads?view=summary")

    assert response.status_code == 200
    assert response.json() == {
        "version": 42,
        "downloading": 1, "queued": 1, "matching": 0, "needs_pick": 1, "failed": 1,
    }


async def test_view_desconocida_da_422() -> None:
    async with _client(_app(_multi_source_service())) as client:
        response = await client.get("/api/v1/me/downloads?view=nope")

    assert response.status_code == 422


async def test_lista_vacia_responde_200() -> None:
    service = _FakeAcquisitionService(list_own_downloads_result=[])
    async with _client(_app(service)) as client:
        response = await client.get("/api/v1/me/downloads")

    assert response.status_code == 200
    assert response.json() == {"version": 0, "items": []}


# --- GET /me/downloads/{job_id}: seguir un job propio, terminales incluidos --


async def test_leer_propio_no_terminal_200() -> None:
    service = _FakeAcquisitionService(
        read_own_download_result=_snapshot(
            state=JobState.DOWNLOADING, bytes_done=50, bytes_total=200
        )
    )
    async with _client(_app(service)) as client:
        response = await client.get(f"/api/v1/me/downloads/{_JOB_ID}")

    assert response.status_code == 200
    body = response.json()
    assert body["job_id"] == str(_JOB_ID)
    assert body["state"] == JobState.DOWNLOADING.value
    assert body["percent"] == 25.0


async def test_leer_propio_terminal_available_200() -> None:
    service = _FakeAcquisitionService(
        read_own_download_result=_snapshot(state=JobState.AVAILABLE)
    )
    async with _client(_app(service)) as client:
        response = await client.get(f"/api/v1/me/downloads/{_JOB_ID}")

    assert response.status_code == 200
    assert response.json()["state"] == JobState.AVAILABLE.value


async def test_leer_ajeno_e_inexistente_dan_el_mismo_404() -> None:
    """Sin oráculo (D-83): el servicio devuelve `None` para ambos y la ruta no
    puede distinguirlos; el cuerpo y el código tienen que ser idénticos
    (salvo el `request_id`, que es por petición).
    """
    foreign = _FakeAcquisitionService(read_own_download_result=None)
    missing = _FakeAcquisitionService(read_own_download_result=None)
    async with _client(_app(foreign)) as client:
        foreign_response = await client.get(f"/api/v1/me/downloads/{_JOB_ID}")
    async with _client(_app(missing)) as client:
        missing_response = await client.get(f"/api/v1/me/downloads/{uuid.uuid4()}")

    assert foreign_response.status_code == missing_response.status_code == 404
    foreign_body = foreign_response.json()
    missing_body = missing_response.json()
    assert foreign_body["code"] == "not_found"
    for body in (foreign_body, missing_body):
        body.pop("request_id", None)
    assert foreign_body == missing_body


async def test_leer_job_id_malformado_422() -> None:
    service = _FakeAcquisitionService(read_own_download_result=_snapshot())
    async with _client(_app(service)) as client:
        response = await client.get("/api/v1/me/downloads/no-es-un-uuid")

    assert response.status_code == 422


async def test_leer_sin_permiso_403() -> None:
    service = _FakeAcquisitionService(read_own_download_result=_snapshot())
    async with _client(_app(service, permissions=frozenset())) as client:
        response = await client.get(f"/api/v1/me/downloads/{_JOB_ID}")

    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"


# --- POST /me/downloads/{job_id}/cancel: el enmascaramiento de D-83 --------


async def test_cancelar_responde_igual_haya_o_no_algo_que_retirar() -> None:
    """La garantía central de D-83 para esta ruta: `withdrawn` y
    `nothing_to_withdraw` -- que a su vez colapsan "no existe", "no es mío" y
    "ya lo había retirado" -- tienen que producir **la misma** respuesta
    observable. Si un día alguien bifurca aquí sobre el resultado del
    servicio, esta prueba es la que lo nota.
    """
    withdrawn_service = _FakeAcquisitionService(
        withdraw_request_result=WithdrawOutcome.WITHDRAWN
    )
    nothing_service = _FakeAcquisitionService(
        withdraw_request_result=WithdrawOutcome.NOTHING_TO_WITHDRAW
    )
    permissions = frozenset({Permission.DOWNLOADS_MANAGE_OWN})

    async with _client(_app(withdrawn_service, permissions=permissions)) as client:
        withdrawn_response = await client.post(f"/api/v1/me/downloads/{_JOB_ID}/cancel")
    async with _client(_app(nothing_service, permissions=permissions)) as client:
        nothing_response = await client.post(f"/api/v1/me/downloads/{_JOB_ID}/cancel")

    assert withdrawn_response.status_code == nothing_response.status_code == 200
    assert withdrawn_response.json() == nothing_response.json() == {
        "result": "cancelled",
        "version": 0,
    }


async def test_cancelar_lleva_la_version_del_propio_usuario_en_los_tres_casos() -> None:
    """La versión es lo único que cambia con el estado de la base; ninguna
    otra clave ni valor distingue «retirado», «nada que retirar» (no existe,
    no es mío, ya retirado)."""
    permissions = frozenset({Permission.DOWNLOADS_MANAGE_OWN})
    bodies = []
    for outcome in (WithdrawOutcome.WITHDRAWN, WithdrawOutcome.NOTHING_TO_WITHDRAW):
        service = _FakeAcquisitionService(withdraw_request_result=outcome, download_version=9)
        async with _client(_app(service, permissions=permissions)) as client:
            response = await client.post(f"/api/v1/me/downloads/{_JOB_ID}/cancel")
        bodies.append(response.json())
    assert bodies == [{"result": "cancelled", "version": 9}] * 2


async def test_cancelar_job_ajeno_nunca_403() -> None:
    """ADR-0011 §55: un `403` ya confirmaría que el job existe. Con el
    permiso concedido (la ruta exige `downloads.manage.own`, no "es el
    dueño"), la única guarda de pertenencia es `withdraw_request`, y su
    resultado no debe traducirse nunca a un `403`/`404`.
    """
    service = _FakeAcquisitionService(
        withdraw_request_result=WithdrawOutcome.NOTHING_TO_WITHDRAW
    )
    permissions = frozenset({Permission.DOWNLOADS_MANAGE_OWN})
    async with _client(_app(service, permissions=permissions)) as client:
        response = await client.post(f"/api/v1/me/downloads/{_JOB_ID}/cancel")

    assert response.status_code not in (403, 404)
    assert response.status_code == 200


async def test_cancelar_pasa_job_id_y_user_id_correctos() -> None:
    service = _FakeAcquisitionService()
    permissions = frozenset({Permission.DOWNLOADS_MANAGE_OWN})
    async with _client(_app(service, permissions=permissions)) as client:
        await client.post(f"/api/v1/me/downloads/{_JOB_ID}/cancel")

    assert service.withdraw_request_calls == [{"job_id": _JOB_ID, "user_id": _USER_ID}]


async def test_cancelar_base_de_datos_no_disponible_503() -> None:
    service = _FakeAcquisitionService(
        withdraw_request_result=DatabaseUnavailableError("caída")
    )
    permissions = frozenset({Permission.DOWNLOADS_MANAGE_OWN})
    async with _client(_app(service, permissions=permissions)) as client:
        response = await client.post(f"/api/v1/me/downloads/{_JOB_ID}/cancel")

    assert response.status_code == 503


async def test_cancelar_exige_downloads_manage_own_no_downloads_request() -> None:
    """El hallazgo de la auditoría: la ruta anunciaba `cancel_own_request`
    atado a `downloads.manage.own` (`track_row.py`, ADR-0011 §10.6) pero
    la exigía con `downloads.request`, el permiso de `download`. Tener
    `downloads.request` sin `downloads.manage.own` -- hoy inalcanzable, los
    tres paquetes de rol conceden ambos juntos, pero no en cuanto exista
    concesión por usuario -- tiene que seguir rechazando con `403`, nunca
    colarse por el permiso equivocado.
    """
    service = _FakeAcquisitionService()
    permissions = frozenset({Permission.DOWNLOADS_REQUEST})
    async with _client(_app(service, permissions=permissions)) as client:
        response = await client.post(f"/api/v1/me/downloads/{_JOB_ID}/cancel")

    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    assert service.withdraw_request_calls == []


# --- El cuerpo: `extra=forbid` y validación básica de pydantic -------------


async def test_cuerpo_con_campo_desconocido_422() -> None:
    service = _FakeAcquisitionService()
    async with _client(_app(service)) as client:
        response = await client.post(
            "/api/v1/me/downloads", json={**_BODY, "sorpresa": True}
        )

    assert response.status_code == 422
    assert service.ensure_playable_calls == []


@pytest.mark.parametrize("paused", [True, False])
async def test_view_rows_lleva_paused_by_you_en_la_raiz(paused: bool) -> None:
    service = _multi_source_service()
    service.paused_by_you = paused
    async with _client(_app(service)) as client:
        response = await client.get("/api/v1/me/downloads?view=rows")

    assert response.status_code == 200
    assert response.json()["paused_by_you"] is paused
