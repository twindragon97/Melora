"""`POST /api/v1/tracks/{track_id}/resolution`, `GET /api/v1/resolutions/{id}`,
`POST /api/v1/resolutions/{id}/choice` (M12, ADR-0011).

Las tres exigen **`downloads.request`** y no solo sesión. Pedir identificar una
pista es el primer paso de una descarga, y ese permiso es concedible y retirable
por usuario (ADR-0006 §1): un oyente al que se le ha retirado no puede meter
grabaciones en la pool compartida por la puerta de atrás de «solo estaba
mirando». Leer el expediente y elegir van con el mismo permiso porque son partes
de la misma solicitud; `downloads.manage.own` queda para cancelar y reintentar,
que es M13 y después.

**El aislamiento por usuario no se escribe aquí.** `store.read_dossier` y
`store.read_state` exigen `requested_by_user_id` en la firma y sin valor por
defecto (hallazgo M11-7), así que estas rutas no pueden olvidarlo: olvidarlo es
un error de tipos. Lo que sí es responsabilidad de aquí es no distinguir «no
existe» de «no es tuya» -- las dos salen `404` (ADR-0011 §2) --, porque la
diferencia le diría a quien prueba identificadores que ha acertado con uno.

**La confianza sale en banda, nunca como número** (D-33, D-110 punto 1). El
score y su desglose **sí** viajan, porque la invariante 4 pide que la decisión
sea explicable y M12 enseña las degradaciones; lo que el contrato no expone es
un porcentaje presentable. El cliente recibe `band` y `degradations`, y el
desglose va aparte para que una interfaz pueda enseñarlo sin convertirlo en un
«98 %».
"""

from __future__ import annotations

import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from melora.audit.search_result_audit import SearchResultDailyCapReachedError
from melora.catalog.materialization import (
    IncompleteVideoDetailsError,
    MissingDurationError,
    NotOfficialVideoError,
    VideoNotAudioError,
)
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import requires_permission
from melora.interfaces.http.problem_json import problem_response
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.interfaces.http.refresh_session_rate_limit import (
    RefreshSessionRateLimiter,
)
from melora.lastfm.loved_pick_follow_up import LovedPickFollowUp
from melora.matching.models import ResolutionState
from melora.matching.service import (
    CandidateNotInDossierError,
    ChoiceOutcome,
    ResolutionNotFoundError,
    ResolutionNotPendingError,
    ResolutionService,
    VersionTakenByOtherTrackError,
)
from melora.matching.target_source import UnknownTrackError
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.errors import ProviderError

logger = logging.getLogger(__name__)

_DATABASE_UNAVAILABLE_RETRY_AFTER_SECONDS = 5

#: El `video_id` de YouTube Music son once caracteres de un alfabeto conocido.
#: Se valida en el borde y no solo en el servicio porque una cadena larga aquí
#: es una consulta larga allí, y el servicio ya tiene que comprobar lo que de
#: verdad importa: que el vídeo esté **entre los candidatos de este expediente**.
_VIDEO_ID_PATTERN = r"^[A-Za-z0-9_-]{11}$"


class ChoiceBody(BaseModel):
    """La elección: un candidato, o nada.

    `video_id` ausente o `null` significa «ninguna de éstas» (§13.3 punto 4).
    Son el mismo caso a propósito: un cliente que manda `{}` y uno que manda
    `{"video_id": null}` quieren decir lo mismo, y tratarlos distinto sería una
    trampa sin ninguna ventaja.
    """

    model_config = {"extra": "forbid"}

    video_id: str | None = Field(default=None, pattern=_VIDEO_ID_PATTERN)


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
    """`429` con `Retry-After`, igual que `/auth/refresh` y `/me/sessions`."""
    response = problem_response(
        status_code=429,
        title="Demasiadas peticiones",
        code="rate_limited",
        detail=(
            "Se ha superado el límite de identificaciones por minuto. "
            "Inténtalo de nuevo en un momento."
        ),
        request_id=request_id,
        retry_after_s=retry_after_s,
    )
    response.headers[RETRY_AFTER_HEADER] = str(retry_after_s)
    return response


def _not_found_response(request_id: str | None) -> JSONResponse:
    """Una sola respuesta para «no existe» y «no es tuya» (ADR-0011 §2)."""
    return problem_response(
        status_code=404,
        title="No encontrado",
        code="not_found",
        detail="No hay ninguna identificación con ese identificador.",
        request_id=request_id,
    )


def _candidate_body(row: dict[str, object]) -> dict[str, object]:
    """Un candidato tal y como se decidió.

    `score` y `breakdown` viajan porque la invariante 4 pide que la decisión sea
    reproducible desde lo guardado y porque las degradaciones solo se entienden
    con ellos. Lo que no viaja es un porcentaje: `band` es lo que la interfaz
    debe enseñar (D-33).
    """
    # Tres estados, no un booleano (hallazgo CR-3). `video_type` es
    # `str | None` en el contrato del proveedor, y colapsarlo con `==` hacía
    # que «el proveedor no lo dijo» llegara al cliente como «no es audio
    # oficial». El cliente promete omitir ese dato cuando no se sabe, y con un
    # booleano **no puede**: pintaba «Video» para una grabación de tipo
    # desconocido.
    #
    # Es el patrón de S5 otra vez: la capa de arriba prometiendo algo que la de
    # abajo ya había destruido.
    video_type = row["video_type"]
    return {
        "video_id": row["video_id"],
        "title": row["title"],
        "artists": row["artists"],
        "album_title": row["album_title"],
        "duration_s": row["duration_s"],
        "explicit": row["explicit"],
        "is_official_audio": (
            None if video_type is None else video_type == "MUSIC_VIDEO_TYPE_ATV"
        ),
        "score": row["score"],
        "breakdown": row["breakdown"],
        "band": row["band"],
        "found_by": row["stage"],
        "degradations": row["degradations"],
        "discard_reason": row["discard_reason"],
        "discard_detail": row["discard_detail"],
    }


def _dossier_body(dossier: dict[str, object]) -> dict[str, object]:
    """Cuerpo del expediente, repartido por «elegible al leer» (ADR-0020 §4.1.4).

    `candidates` es lo elegible; lo ocupado va a `discarded`. El
    `discard_reason` de cada fila es **el motivo al leer**: el guardado, o
    `taken_by_other_track` si el `video_id` se ocupó después de guardarse (lo
    marca `ResolutionService.read` sobre una copia, sin escribir). Un
    `NEEDS_CHOICE` con `candidates` vacío por esta regla no es una hoja vacía
    que enseñar: quien proyecta la fila lo trata como sin elegibles.
    """
    header = dossier["resolution"]
    assert isinstance(header, dict)
    candidates = dossier["candidates"]
    assert isinstance(candidates, list)

    offered = [row for row in candidates if row.get("discard_reason") is None]
    discarded = [row for row in candidates if row.get("discard_reason") is not None]

    return {
        "id": str(header["id"]),
        "track_id": str(header["track_id"]) if header["track_id"] else None,
        "state": header["state"],
        "target": {
            "title": header["target_title"],
            "artists": header["target_artists"],
            "album": header["target_album"],
            "duration_s": header["target_duration_s"],
            "explicit": header["target_explicit"],
        },
        # Separados en la respuesta y no por una bandera en cada fila: la
        # pantalla los enseña en sitios distintos -- los candidatos arriba, las
        # descartadas tras un desplegable (D-110 punto 4) -- y mezclarlos
        # obligaría al cliente a filtrar para pintar.
        "candidates": [_candidate_body(row) for row in offered],
        "discarded": [_candidate_body(row) for row in discarded],
        "created_at": header["created_at"].isoformat(),
        "updated_at": header["updated_at"].isoformat(),
    }


def build_matching_router(
    service: ResolutionService,
    rate_limiter: RefreshSessionRateLimiter,
    loved_pick_follow_up: LovedPickFollowUp | None = None,
) -> APIRouter:
    """Las tres rutas, con el límite **por usuario** de la cara.

    **F2** de la auditoría de seguridad: `POST /resolution` es la ruta más cara
    del servidor -- entre dos y seis llamadas a YouTube Music, 15 s de espera
    máxima cada una -- y no tenía ningún límite. Un usuario autenticado en bucle
    podía:

    - **agotar la frontera externa para todos**: el proveedor es uno por proceso,
      con cuatro hilos y un semáforo sin tiempo de espera, así que las
      peticiones se encolan sin tope y la descarga de cualquier otro usuario
      espera detrás;
    - provocar que YouTube Music limite o bloquee la IP de la instancia, que es
      un daño compartido y no reparable desde dentro;
    - **llenar el disco sin camino de purga**: la fase 3 escribe expediente
      siempre, también cuando falla, y `0012` le quitó `DELETE` a la aplicación
      a propósito sin que exista todavía una función de purga.

    El límite va **aquí dentro y por usuario**, no en `RateLimitMiddleware`,
    porque ése empareja la ruta exacta (`rate_limit.py`) y ésta lleva un
    parámetro en el camino: no es un olvido de una línea, es un mecanismo que no
    sirve para esta forma de ruta. Mismo patrón que usan `/auth/refresh` y
    `/me/sessions`.
    """
    router = APIRouter()

    @router.post(
        "/api/v1/tracks/{track_id}/resolution",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_REQUEST),
    )
    async def request_resolution(
        request: Request,
        track_id: Annotated[UUID, Path()],
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        # Por usuario y no por IP: detrás de un NAT doméstico están todos los
        # dispositivos de la casa, y limitarlos juntos castigaría al inocente.
        permitido, retry_after_s = rate_limiter.hit(str(session.user_id))
        if not permitido:
            return _rate_limited_response(request_id, retry_after_s)
        try:
            live_track_id = await service.read_live_track_id(track_id=track_id)
            outcome = await service.request(
                track_id=live_track_id,
                user_id=session.user_id,
                session_id=session.session_id,
            )
            # Tras el COMMIT de la acción, transacción nueva (ADR-0027 §4).
            version = await service.read_download_version(user_id=session.user_id)
        except UnknownTrackError:
            return problem_response(
                status_code=404,
                title="No encontrado",
                code="not_found",
                detail="No hay ninguna pista con ese identificador.",
                request_id=request_id,
            )
        except DatabaseUnavailableError:
            logger.error(
                "matching.request: base de datos no disponible (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)

        # `200` cuando ya había una pregunta abierta y `201` cuando se ha creado.
        # Un cliente que reintenta tras un corte de red necesita distinguirlo:
        # si no, no puede saber si su primera petición llegó.
        return JSONResponse(
            status_code=200 if outcome.already_open else 201,
            content={
                "version": version,
                # `null` cuando la pista ya tenía identidad y no se abrió
                # expediente (F1): no hay nada que leer, porque hoy no se
                # decidió nada. El cliente solo necesita el identificador
                # cuando hay que preguntar.
                "id": str(outcome.resolution_id) if outcome.resolution_id else None,
                "state": outcome.state.value,
                "needs_your_pick": outcome.state is ResolutionState.NEEDS_CHOICE,
            },
        )

    @router.get(
        "/api/v1/resolutions/{resolution_id}",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_REQUEST),
    )
    async def read_resolution(
        request: Request,
        resolution_id: Annotated[UUID, Path()],
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        try:
            dossier = await service.read(
                resolution_id=resolution_id, user_id=session.user_id
            )
        except ResolutionNotFoundError:
            return _not_found_response(request_id)
        except DatabaseUnavailableError:
            logger.error(
                "matching.read: base de datos no disponible (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)

        return JSONResponse(status_code=200, content=_dossier_body(dossier))

    @router.post(
        "/api/v1/resolutions/{resolution_id}/choice",
        include_in_schema=False,
        **requires_permission(Permission.DOWNLOADS_REQUEST),
    )
    async def choose(
        request: Request,
        resolution_id: Annotated[UUID, Path()],
        body: ChoiceBody,
        session: AuthenticatedSession = Depends(require_session),
    ) -> JSONResponse:
        request_id = _request_id(request)
        try:
            outcome = await service.choose(
                resolution_id=resolution_id,
                user_id=session.user_id,
                video_id=body.video_id,
                session_id=session.session_id,
            )
            # Antes de leer la versión: si esa lectura falla, la elección ya está hecha y el ítem de
            # loved debe reflejarla igualmente. `after_choice` nunca lanza.
            if loved_pick_follow_up is not None:
                await loved_pick_follow_up.after_choice(session.user_id, resolution_id, outcome)
            version = await service.read_download_version(user_id=session.user_id)
        except ResolutionNotFoundError:
            return _not_found_response(request_id)
        except ResolutionNotPendingError as exc:
            # `409` y con el estado real dentro: dos dispositivos con la misma
            # hoja abierta pueden elegir, y el segundo tiene que poder enseñar
            # lo que de verdad pasó en vez de un error genérico.
            return problem_response(
                status_code=409,
                title="Ya no está pendiente",
                code="not_pending",
                detail="Esta identificación ya se había resuelto o descartado.",
                request_id=request_id,
                extra={"state": exc.state},
            )
        except VersionTakenByOtherTrackError as exc:
            # El codigo es estable: el cliente mapea por codigo, no por estado.
            return problem_response(
                status_code=409,
                title="Version ya asignada",
                code="version_taken_by_other_track",
                detail="Esa version ya es de otra pista; elige otra.",
                request_id=request_id,
                extra={"state": exc.state},
            )
        except CandidateNotInDossierError:
            return problem_response(
                status_code=422,
                title="Candidato no válido",
                code="candidate_not_offered",
                detail="Ese vídeo no es uno de los candidatos de esta identificación.",
                request_id=request_id,
            )
        except SearchResultDailyCapReachedError as exc:
            # Mismo cuerpo que el clic en un resultado de búsqueda: el tope diario es uno solo.
            return problem_response(
                status_code=exc.http_status,
                title="Tope diario alcanzado",
                code=exc.code,
                detail="Has alcanzado el límite diario de altas desde la búsqueda.",
                request_id=request_id,
                extra={"limit": exc.limit},
            )
        except (
            NotOfficialVideoError,
            VideoNotAudioError,
            MissingDurationError,
            IncompleteVideoDetailsError,
        ) as exc:
            return problem_response(
                status_code=exc.http_status,
                title="Vídeo no válido",
                code=exc.code,
                detail="Este resultado no se puede dar de alta.",
                request_id=request_id,
            )
        except ProviderError:
            logger.warning("matching.choice: proveedor no disponible (request_id=%s)", request_id)
            return problem_response(
                status_code=503,
                title="Proveedor no disponible",
                code="provider_unavailable",
                detail="No se pudo consultar el proveedor de música. Inténtalo de nuevo en un momento.",
                request_id=request_id,
            )
        except DatabaseUnavailableError:
            logger.error(
                "matching.choice: base de datos no disponible (request_id=%s)",
                request_id,
            )
            return _database_unavailable_response(request_id)

        return JSONResponse(
            status_code=200,
            content={
                "version": version,
                "id": str(resolution_id),
                "state": (
                    ResolutionState.RESOLVED_MANUAL.value
                    if outcome is ChoiceOutcome.CONFIRMED
                    else ResolutionState.DISMISSED.value
                ),
                # Lo que M13 va a necesitar saber, dicho ya: una identidad
                # confirmada es descargable; un descarte no afirma nada.
                "identity_confirmed": outcome is ChoiceOutcome.CONFIRMED,
            },
        )

    return router
