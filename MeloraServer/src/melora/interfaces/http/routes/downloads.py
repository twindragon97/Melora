"""`POST /me/downloads`, `GET /me/downloads`, `POST /me/downloads/{job_id}/cancel`
(M13, ADR-0005 y ADR-0011 §4a/§55/§92; decisiones de alcance en
`docs/specifications/m13-download.md` §6).

Traduce HTTP puro sobre `AcquisitionService`, que ya hace todo el trabajo de
dominio (admisión E1-E3, retirada, lecturas propias). Esta capa no abre
transacciones ni toca `acquisition/store.py` directamente.

### El hueco del paso 8 (`NOTIFY`)

ADR-0005 §3 numera un paso 8: avisar por `NOTIFY` a un worker ocioso tras
admitir un job. **No se emite en M13**, aquí ni en el servicio: no existe
todavía ningún worker que haga `LISTEN`, así que inventar el nombre de canal
ahora sería una convención que la tarea del worker tendría que adivinar o
descartar. El efecto observable es que una petición que responde `201
created` no despierta a nadie -- el job sólo avanza cuando algo (hoy, nada)
lo reclama por *polling* de la cola. Se señala aquí y no sólo en el
docstring de `AcquisitionService.ensure_playable` porque es en esta capa
donde se ve el contrato roto: "aceptado" no implica "en marcha".

### Dos decisiones de esta pieza, no citas de ADR

1. **Mapeo de errores de dominio a HTTP** (`ensure_playable_error_response`):
   razonado caso por caso más abajo, junto a cada rama.
2. **`on_failed` en el cuerpo de `POST /me/downloads`.** ADR-0011 §92 fija el
   cuerpo como `{track_id, variant_key, origin}` -- es anterior a la política
   `on_failed` de D-82 (m13-download.md §6.1) y no dice cómo un cliente pide
   explícitamente "Try again" sobre un `failed` propio. Sin un campo para
   eso, el servidor no tiene manera de distinguir una repetición pasiva
   (debe quedarse en `previous_failure_skipped`) de un reintento explícito
   (debe reencolar). Se añade `on_failed` como campo **opcional** del cuerpo,
   con el mismo valor por defecto que el servicio (`skip`), en vez de
   inventar un segundo endpoint o una cabecera: es el mismo recurso y la
   misma clave de convergencia, sólo cambia la política ante un fallo
   propio. Queda como deuda contra ADR-0011 §92, igual que marca m13-download.md.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from melora.acquisition.models import JobPhase, JobState, RequesterOrigin, is_paused_by_you
from melora.acquisition.progress_projection import (
    JobProgress,
    discard_settled_notice,
    percent_of,
    project_job_progress,
)
from melora.acquisition.service import (
    ActiveRequestQuotaExceededError,
    AcquisitionService,
    EnsuredAvailability,
    EnsureOutcome,
    OnFailedPolicy,
    TrackIdentityNotConfirmedError,
    TrackNotFoundError,
    VariantKeyMismatchError,
)
from melora.acquisition.store import JobAttempts, OwnDownloadSnapshot
from melora.identity.permissions import Permission
from melora.interfaces.http.download_rows import (
    DownloadRow,
    DownloadRowState,
    merge_download_rows,
)
from melora.interfaces.http.artwork_serving import ArtworkServing, touch_task_of
from melora.interfaces.http.download_artwork import sign_row_bodies, unsigned_artwork
from melora.interfaces.http.local_track_metadata import LocalTrackMetadata
from melora.media.artwork_refs import ArtworkRef
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import (
    RefreshSessionRateLimiter,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.realtime.listener import ProgressNotice
from melora.realtime.progress_cache import ProgressCache

logger = logging.getLogger(__name__)

_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5


class RequestDownloadBody(BaseModel):
    """`{track_id, variant_key, origin}` de ADR-0011 §92, más `on_failed`
    (ver el docstring del módulo, punto 2).
    """

    model_config = {"extra": "forbid"}

    track_id: UUID
    variant_key: str = Field(min_length=1)
    origin: RequesterOrigin
    on_failed: OnFailedPolicy = OnFailedPolicy.SKIP


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _database_unavailable_response(request_id: str | None) -> JSONResponse:
    response = problem_response(
        status_code=503,
        title="Servicio no disponible",
        code="unavailable",
        detail="No se pudo completar la operación: la base de datos no está disponible.",
        request_id=request_id,
        retry_after_s=_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS,
    )
    response.headers[RETRY_AFTER_HEADER] = str(_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS)
    return response


def _rate_limited_response(request_id: str | None, retry_after_s: int) -> JSONResponse:
    response = problem_response(
        status_code=429,
        title="Demasiadas peticiones",
        code="rate_limited",
        detail=(
            "Se ha superado el límite de solicitudes de descarga por minuto. "
            "Inténtalo de nuevo en un momento."
        ),
        request_id=request_id,
        retry_after_s=retry_after_s,
    )
    response.headers[RETRY_AFTER_HEADER] = str(retry_after_s)
    return response


def _download_body(snapshot: OwnDownloadSnapshot) -> dict[str, object]:
    """El objeto `download` del contrato, con el progreso de ADR-0005 §11.

    `speed_bps` y `eta_s` son `null` aquí: la velocidad no se persiste, viaja
    en el aviso en memoria, y los de una fila viva los pone
    `_download_list_row_body` desde la proyección (M16).
    """
    if is_paused_by_you(snapshot.requester_state, snapshot.state):
        # D-233: «Paused by you» se ve igual sea cual sea el job real (D-34); el
        # cuerpo es el de un job en cola recién admitido, con bytes en 0 como
        # `_fresh_admission_body` para no romper al cliente que los lee como int.
        return {
            "job_id": str(snapshot.job_id),
            "track_id": str(snapshot.track_id),
            "variant_key": snapshot.variant_key,
            "state": JobState.QUEUED.value,
            "phase": None,
            "bytes_done": 0,
            "bytes_total": None,
            "percent": None,
            "speed_bps": None,
            "eta_s": None,
            "failure_reason": None,
        }
    return {
        "job_id": str(snapshot.job_id),
        "track_id": str(snapshot.track_id),
        "variant_key": snapshot.variant_key,
        "state": snapshot.state.value,
        "phase": snapshot.phase.value if isinstance(snapshot.phase, JobPhase) else None,
        "bytes_done": snapshot.bytes_done,
        "bytes_total": snapshot.bytes_total,
        "percent": percent_of(snapshot.bytes_done, snapshot.bytes_total),
        "speed_bps": None,
        "eta_s": None,
        "failure_reason": snapshot.failure_reason,
    }


def project_row_progress(
    row: DownloadRow,
    *,
    current_attempt: int | None,
    notice: ProgressNotice | None,
    notice_age_s: float | None = None,
) -> JobProgress | None:
    """Progreso de una fila: `None` si no está `downloading` (los campos de
    progreso `attempt` y `progress_seq` van a `null` y el resto sigue el cuerpo
    del job).

    Las reglas SA-1 (aviso sólo con job `downloading` e intento igual al de la
    base, recorte, nunca por debajo de lo persistido) viven en
    `acquisition.progress_projection`, compartidas con las filas de las listas.
    """
    job = row.job
    if row.row_state is not DownloadRowState.DOWNLOADING or job is None:
        return None
    return project_job_progress(
        state=job.state,
        bytes_done=job.bytes_done,
        bytes_total=job.bytes_total,
        phase=job.phase,
        current_attempt=current_attempt,
        notice=notice,
        notice_age_s=notice_age_s,
        is_paused_by_me=row.is_paused_by_you,
    )


def _internal_display_snapshot(metadata: LocalTrackMetadata) -> dict[str, object]:
    """Misma forma que el `display_snapshot` de las filas externas. `thumbnail`
    es siempre `null`: el catálogo no tiene carátula todavía (`track_row.py`
    emite `artwork: None` en pistas y álbumes).
    """
    return {
        "title": metadata.title,
        "artists": [artist["name"] for artist in metadata.artists],
        "duration": metadata.duration_ms,
        "thumbnail": None,
    }


def _download_list_row_body(
    row: DownloadRow,
    track_metadata: Mapping[UUID, LocalTrackMetadata],
    progress: JobProgress | None = None,
    artwork_refs: Mapping[UUID, ArtworkRef] | None = None,
) -> dict[str, object]:
    """Una fila de `GET /me/downloads` (M14 S8). Aditiva sobre `_download_body`.

    Las filas externas llevan `display_snapshot.artwork` **sin firmar** (M27 S9c): quien
    sirve la fila a una sesión la firma después (`download_artwork.sign_row_bodies`).

    Las once claves heredadas conservan su nombre y significado: `state` sigue
    siendo el `JobState` crudo (en filas sin job, el más parecido, para no
    mandar `null` a un parser que espera cadena). La proyección de cinco
    valores va en `row_state`. Todas las filas llevan `display_snapshot`
    (el del lote en las externas; el del catálogo en las internas, `null` si la
    pista no se encuentra) y **nunca** `track`. `failure_reason` conserva su
    significado (el mensaje del job); la clase máquina va en `failure_class`.
    """
    if row.job is not None:
        body = _download_body(row.job)
    else:
        body = {
            "job_id": None,
            "track_id": None if row.track_id is None else str(row.track_id),
            "variant_key": row.variant_key,
            "state": row.legacy_state,
            "phase": None,
            "bytes_done": 0,
            "bytes_total": None,
            "percent": None,
            "speed_bps": None,
            "eta_s": None,
            "failure_reason": None,
        }
    body["attempt"] = None
    body["progress_seq"] = None
    if progress is not None:
        body["bytes_done"] = progress.bytes_done
        body["bytes_total"] = progress.bytes_total
        body["percent"] = progress.percent
        body["phase"] = progress.phase
        body["attempt"] = progress.attempt
        body["progress_seq"] = progress.progress_seq
        body["speed_bps"] = progress.speed_bps
        body["eta_s"] = progress.eta_s
    body["row_state"] = row.row_state.value
    body["resolution_id"] = None if row.resolution_id is None else str(row.resolution_id)
    body["failure_reason"] = row.failure_reason
    body["external_video_id"] = row.external_video_id
    body["failure_class"] = row.failure_class
    body["queue_position"] = row.queue_position
    body["reprioritizable"] = row.is_reprioritizable
    body["bulk_id"] = None if row.bulk_id is None else str(row.bulk_id)
    body["queue_wait"] = None if row.queue_wait is None else row.queue_wait.value
    if row.display_snapshot is not None:
        ref = None
        if row.artwork_id is not None and artwork_refs is not None:
            ref = artwork_refs.get(row.artwork_id)
        body["display_snapshot"] = {**row.display_snapshot, "artwork": unsigned_artwork(ref)}
    else:
        metadata = None if row.track_id is None else track_metadata.get(row.track_id)
        body["display_snapshot"] = (
            None if metadata is None else _internal_display_snapshot(metadata)
        )
    return body


def download_row_bodies(
    rows: Sequence[DownloadRow],
    *,
    track_metadata: Mapping[UUID, LocalTrackMetadata],
    job_attempts: Mapping[UUID, JobAttempts],
    progress_cache: ProgressCache | None,
    artwork_refs: Mapping[UUID, ArtworkRef] | None = None,
) -> list[dict[str, object]]:
    """Las filas de `view=rows` con el progreso de memoria proyectado (S7a).

    `artwork_refs`: carátulas resueltas por el id pedido (`RequestArtwork.by_id`).

    Las comparten `GET /me/downloads` y la relectura del hub de tiempo real
    (`downloads_feed_reader`), para que ambos canales digan lo mismo de una fila.
    """
    bodies = []
    for row in rows:
        progress = None
        if row.job is not None:
            attempts = job_attempts.get(row.job.job_id)
            progress = project_row_progress(
                row,
                current_attempt=None if attempts is None else attempts.open,
                notice=None if progress_cache is None else progress_cache.get(row.job.job_id),
                notice_age_s=None if progress_cache is None else progress_cache.age_of(row.job.job_id),
            )
            discard_settled_notice(
                progress_cache, job_id=row.job.job_id, state=row.job.state, attempts=attempts
            )
        bodies.append(_download_list_row_body(row, track_metadata, progress, artwork_refs))
    return bodies


def download_summary_body(rows: Sequence[DownloadRow]) -> dict[str, int]:
    """Conteos por `row_state` de las mismas filas deduplicadas de `view=rows`."""
    counts = {state: 0 for state in DownloadRowState}
    for row in rows:
        counts[row.row_state] += 1
    return {state.value: counts[state] for state in DownloadRowState}


def _download_body_from_ensured(result: EnsuredAvailability) -> dict[str, object]:
    """Reserva si `read_own_download` no encontró la fila justo después de
    admitir (una retirada concurrente del mismo usuario desde otro
    dispositivo, en la ventana entre admitir y leer). No debería verse en la
    práctica -- se registra con `logger.warning` donde se usa --, y aun así
    se responde con lo que sí se sabe en vez de un error, porque la admisión
    ya ocurrió de verdad.
    """
    assert result.job_id is not None
    assert result.job_state is not None
    return {
        "job_id": str(result.job_id),
        "track_id": str(result.track_id),
        "variant_key": None,
        "state": result.job_state.value,
        "phase": None,
        "bytes_done": 0,
        "bytes_total": None,
        "percent": None,
        "speed_bps": None,
        "eta_s": None,
        "failure_reason": None,
    }


def _fresh_admission_body(result: EnsuredAvailability, variant_key: str) -> dict[str, object]:
    """El `download` de una admisión recién creada, sea cual sea el estado real
    del job: solo los identificadores son propios (ADR-0020 §3.3).
    """
    assert result.job_id is not None
    return {
        "job_id": str(result.job_id),
        "track_id": str(result.track_id),
        "variant_key": variant_key,
        "state": JobState.QUEUED.value,
        "phase": None,
        "bytes_done": 0,
        "bytes_total": None,
        "percent": None,
        "speed_bps": None,
        "eta_s": None,
        "failure_reason": None,
    }


async def _own_download_body(
    service: AcquisitionService, result: EnsuredAvailability, *, user_id: UUID
) -> tuple[int, dict[str, object]]:
    """`(version, download)` leídos juntos, en una transacción nueva tras el
    `COMMIT` de la admisión (ADR-0027 §4)."""
    assert result.job_id is not None
    versioned = await service.read_own_download_versioned(job_id=result.job_id, user_id=user_id)
    snapshot = versioned.snapshot
    if snapshot is None:
        logger.warning(
            "downloads.request: la fila del job %s desapareció entre admitir "
            "y leer su progreso (user_id=%s); se responde con lo que ya se sabe.",
            result.job_id,
            user_id,
        )
        return versioned.version, _download_body_from_ensured(result)
    return versioned.version, _download_body(snapshot)


def ensure_playable_error_response(
    exc: Exception, request_id: str | None
) -> JSONResponse | None:
    """Los cuatro errores de dominio de `ensure_playable`, cada uno con su
    motivo. `None` si `exc` no es ninguno de los cuatro (quien llama entonces
    deja que se propague).

    - **`TrackNotFoundError` -> `404 not_found`.** Mismo trato que
      `matching.py` da a `UnknownTrackError`: no hay nada que ocultar sobre
      la existencia de una pista del catálogo compartido (D-83 protege jobs
      y solicitantes, no el catálogo).
    - **`VariantKeyMismatchError` -> `422 variant_key_mismatch`.** No es un
      conflicto de estado (eso sería `409`): es que los propios argumentos de
      la llamada no concuerdan entre sí, el mismo defecto que
      `CandidateNotInDossierError` resuelve con `422` en `matching.py` -- un
      identificador que no corresponde a lo que debería.
    - **`TrackIdentityNotConfirmedError` -> `409 identity_not_confirmed`.**
      La pista existe, pero no está todavía en el estado que esta acción
      exige (identidad confirmada, E1 de ADR-0005 §3): mismo patrón que
      `ResolutionNotPendingError` en `matching.py`, un conflicto entre la
      acción pedida y el estado actual del recurso, no un dato inválido.
    - **`ActiveRequestQuotaExceededError` -> `429`.** ADR-0005 §5.7 deja esto
      como residuo abierto ("error de dominio o `429`"); se elige `429`
      porque la cuota es, en los términos en los que el propio ADR la nombra,
      un límite de *cuántas* solicitudes puede tener abiertas este usuario a
      la vez -- la misma familia de "demasiadas peticiones" que ya usa esta
      capa para los límites por minuto, aunque aquí no haya una ventana fija:
      el hueco se libera cancelando una solicitud propia (`POST
      .../cancel`), no esperando un tiempo. Por eso no lleva `Retry-After`:
      ponerlo sugeriría una espera que no es la acción correcta.
    """
    if isinstance(exc, TrackNotFoundError):
        return problem_response(
            status_code=404,
            title="No encontrado",
            code="not_found",
            detail="No hay ninguna pista con ese identificador.",
            request_id=request_id,
        )
    if isinstance(exc, VariantKeyMismatchError):
        return problem_response(
            status_code=422,
            title="Variante no válida",
            code="variant_key_mismatch",
            detail="El variant_key indicado no es el de esta pista.",
            request_id=request_id,
        )
    if isinstance(exc, TrackIdentityNotConfirmedError):
        return problem_response(
            status_code=409,
            title="Identidad no confirmada",
            code="identity_not_confirmed",
            detail=(
                "Esta pista todavía no tiene una identidad confirmada; no se "
                "puede admitir su descarga."
            ),
            request_id=request_id,
        )
    if isinstance(exc, ActiveRequestQuotaExceededError):
        return problem_response(
            status_code=429,
            title="Demasiadas solicitudes activas",
            code="too_many_active_requests",
            detail=(
                "Has alcanzado el límite de descargas activas a la vez. "
                "Cancela alguna para poder pedir otra."
            ),
            request_id=request_id,
            extra={"limit": exc.limit, "active": exc.active},
        )
    return None


async def ensured_availability_response(
    service: AcquisitionService,
    result: EnsuredAvailability,
    *,
    user_id: UUID,
    uniform_admission_variant_key: str | None = None,
) -> JSONResponse:
    """La respuesta de `POST /me/downloads`, compartida con `.../search-result`:
    misma forma sea cual sea el camino que llevó hasta `ensure_playable`.

    `uniform_admission_variant_key` (solo `.../search-result`, ADR-0020 §3.3): si
    viene, `created` y `joined` se responden igual -- `202 accepted` con el cuerpo
    de una admisión nueva, sin leer el snapshot del job compartido --; ni el
    código ni el progreso de un job ajeno delatan que otro pidió la pista antes.
    """
    if result.outcome is EnsureOutcome.ALREADY_IN_POOL:
        # Sin job que leer: `track_id` ya es el vigente (E1), y es lo
        # único que el cliente necesita para refrescar la fila que tenía
        # pintada como no disponible.
        return JSONResponse(
            status_code=200,
            content={
                "result": "already_in_pool",
                "version": await service.read_download_version(user_id=user_id),
                "track": {"id": str(result.track_id), "availability": "available"},
            },
        )

    if uniform_admission_variant_key is not None and result.outcome is EnsureOutcome.ACCEPTED:
        return JSONResponse(
            status_code=202,
            content={
                "result": "accepted",
                "version": await service.read_download_version(user_id=user_id),
                "download": _fresh_admission_body(result, uniform_admission_variant_key),
            },
        )

    version, download_body = await _own_download_body(service, result, user_id=user_id)

    if result.outcome is EnsureOutcome.PREVIOUS_FAILURE_SKIPPED:
        # m13-download.md §6.1: no se creó ni se unió a nada -- la pista
        # sigue fallida a propósito, en espera de un "Try again" ("on_failed
        # = retry") explícito del usuario.
        return JSONResponse(
            status_code=200,
            content={
                "result": "previous_failure_skipped",
                "version": version,
                "download": download_body,
            },
        )

    # `EnsureOutcome.ACCEPTED`: `created` es lo único que distingue "se
    # creó/reencoló de verdad" (`201`) de "nos adjuntamos a algo que ya
    # existía, propio o ajeno" (`200 joined`) -- ver el docstring de
    # `EnsuredAvailability.created`, que es justo para esto.
    if result.created:
        return JSONResponse(
            status_code=201,
            content={"result": "created", "version": version, "download": download_body},
        )
    return JSONResponse(
        status_code=200,
        content={"result": "joined", "version": version, "download": download_body},
    )


#: Metadatos de catálogo por id, sin filtro de visibilidad (como las listas de
#: biblioteca: son pistas que el usuario pidió él mismo).
TrackMetadataLoader = Callable[[Sequence[UUID]], Awaitable[dict[UUID, LocalTrackMetadata]]]


def build_downloads_router(
    service: AcquisitionService,
    rate_limiter: RefreshSessionRateLimiter,
    load_track_metadata: TrackMetadataLoader,
    progress_cache: ProgressCache | None = None,
    artwork: ArtworkServing | None = None,
) -> APIRouter:
    """Las tres rutas de descarga de M13.

    `rate_limiter` sólo protege `POST /me/downloads` (F2, mismo patrón que
    `matching.py`): el número de la ventana se fija en `app.py`, donde vive
    el resto de límites por minuto de este proceso, no aquí.
    """
    router = APIRouter()

    @router.post(
        "/api/v1/me/downloads",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_REQUEST),
    )
    async def request_download(
        request: Request,
        body: RequestDownloadBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        allowed, retry_after_s = rate_limiter.hit(str(session.user_id))
        if not allowed:
            return _rate_limited_response(request_id, retry_after_s)

        try:
            result = await service.ensure_playable(
                track_id=body.track_id,
                variant_key=body.variant_key,
                user_id=session.user_id,
                origin=body.origin,
                on_failed=body.on_failed,
            )
            # Dentro del `try`: la respuesta lee la versión tras el COMMIT y
            # una caída ahí debe ser 503, no el 500 del manejador genérico.
            return await ensured_availability_response(
                service, result, user_id=session.user_id
            )
        except DatabaseUnavailableError:
            logger.error(
                "downloads.request: base de datos no disponible (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)
        except (
            TrackNotFoundError,
            VariantKeyMismatchError,
            TrackIdentityNotConfirmedError,
            ActiveRequestQuotaExceededError,
        ) as exc:
            error_response = ensure_playable_error_response(exc, request_id)
            assert error_response is not None  # las cuatro clases están cubiertas arriba
            return error_response

    @router.get(
        "/api/v1/me/downloads",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_REQUEST),
    )
    async def list_downloads(
        request: Request,
        view: Annotated[Literal["rows", "summary"] | None, Query()] = None,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        """Tres vistas (M14 fix F0, review R1c-B1). Sin `view`, el cuerpo de
        siempre: sólo los jobs vivos propios con las once claves heredadas,
        que es lo único que el cliente ya instalado sabe parsear (`job_id` y
        `track_id` son cadenas obligatorias). `view=rows` es la lista de M14
        (cuatro fuentes, filas sin job o sin pista incluidas) y `view=summary`
        sus conteos, sin cargar metadatos de catálogo. Un `view` desconocido
        da 422 por validación.
        """
        request_id = _request_id(request)
        try:
            if view is None:
                own_list = await service.list_own_downloads(user_id=session.user_id)
                return JSONResponse(
                    status_code=200,
                    content={
                        "version": own_list.version,
                        "items": [_download_body(snapshot) for snapshot in own_list.jobs],
                    },
                )
            sources = await service.read_own_download_sources(
                user_id=session.user_id, progress_cache=progress_cache
            )
            rows = merge_download_rows(
                live_jobs=sources.live_jobs,
                batch_items=sources.batch_items,
                open_picks=sources.open_picks,
                failed_jobs=sources.failed_jobs,
                wait_state=sources.wait_state,
                video_ids_by_track=sources.video_ids_by_track,
            )
            if view == "summary":
                return JSONResponse(
                    status_code=200,
                    content={"version": sources.version, **download_summary_body(rows)},
                )
            track_metadata = await load_track_metadata(
                sorted({row.track_id for row in rows if row.track_id is not None}, key=str)
            )
            artwork_ids = list(
                dict.fromkeys(row.artwork_id for row in rows if row.artwork_id is not None)
            )
            # Sin ids no hace falta firmante: la petición no depende del llavero.
            request_artwork = (
                await artwork.load(session, artwork_ids=artwork_ids, wait_for_thumbnails=False)
                if artwork is not None and artwork_ids
                else None
            )
        except DatabaseUnavailableError:
            logger.error(
                "downloads.list: base de datos no disponible (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)

        items = download_row_bodies(
            rows,
            track_metadata=track_metadata,
            job_attempts=sources.attempts,
            progress_cache=progress_cache,
            artwork_refs={} if request_artwork is None else request_artwork.by_id,
        )
        if request_artwork is not None:
            items = sign_row_bodies(items, request_artwork.signer)
        return JSONResponse(
            status_code=200,
            content={
                "version": sources.version,
                "paused_by_you": sources.paused_by_you,
                "items": items,
                "summary": download_summary_body(rows),
            },
            background=touch_task_of(artwork, request_artwork),
        )

    @router.get(
        "/api/v1/me/downloads/{job_id}",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_REQUEST),
    )
    async def read_download(
        request: Request,
        job_id: Annotated[UUID, Path()],
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        """Un job propio por id, terminales incluidos (D-161): el listado sólo
        trae los no terminales, así que sin esta ruta el cliente no sabría en
        qué acabó un job que desaparece de él. "No existe" y "no es mío" dan
        el mismo `404` (D-83): sin oráculo de existencia de jobs ajenos.
        """
        request_id = _request_id(request)
        try:
            snapshot = await service.read_own_download(
                job_id=job_id, user_id=session.user_id
            )
        except DatabaseUnavailableError:
            logger.error(
                "downloads.read: base de datos no disponible (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)

        if snapshot is None:
            return problem_response(
                status_code=404,
                title="No encontrado",
                code="not_found",
                detail="No hay ninguna descarga tuya con ese identificador.",
                request_id=request_id,
            )
        return JSONResponse(status_code=200, content=_download_body(snapshot))

    @router.post(
        "/api/v1/me/downloads/{job_id}/cancel",
        include_in_schema=False,
        # ADR-0011 §10.6 ata `cancel_own_request` a `downloads.manage.own`, y
        # `track_row.py` (`_ACTION_REQUIRED_PERMISSION`) ya anuncia la fila
        # con ese permiso -- esta ruta llevaba `downloads.request`, que es el
        # de `download`, no el de cancelar. No era alcanzable mientras los
        # tres paquetes de rol concedan ambos juntos, pero en cuanto exista
        # concesión por usuario, revocar solo `downloads.manage.own` no
        # habría quitado la capacidad de cancelar: un bypass del permiso que
        # el contrato declara, no una exigencia de más.
        **requires_permission(Permission.DOWNLOADS_MANAGE_OWN),
    )
    async def cancel_download(
        request: Request,
        job_id: Annotated[UUID, Path()],
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        try:
            # El resultado de `withdraw_request` no se mira más allá de
            # capturar el error de base de datos: D-83 exige que "no existe",
            # "no es mío" y "ya lo había retirado" den la misma respuesta
            # observable, y `WithdrawOutcome` ya las colapsa en
            # `nothing_to_withdraw` a propósito -- bifurcar aquí sobre su
            # valor sería deshacer esa garantía en la única capa que sí la
            # puede filtrar (un `403`/`404` confirmaría que el job existe).
            await service.withdraw_request(job_id=job_id, user_id=session.user_id)
            # Tras el COMMIT de la retirada, transacción nueva (ADR-0027 §4):
            # la versión es del propio usuario y existe siempre, así que no
            # distingue «no existe» / «no es mío» / «ya retirado».
            version = await service.read_download_version(user_id=session.user_id)
        except DatabaseUnavailableError:
            logger.error(
                "downloads.cancel: base de datos no disponible (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)

        return JSONResponse(
            status_code=200, content={"result": "cancelled", "version": version}
        )

    return router
