"""Pedir una identificación, leer el expediente, elegir. El servicio de M12.

M11 dejó el resolvedor y el expediente, y **nadie los llamaba**: no había ruta
ni trabajo de fondo. Esto es lo que los conecta, y las tres decisiones que
contiene son de D-110.

### La resolución ocurre dentro de la petición, y se dice

Identificar una pista cuesta entre dos y seis llamadas a YouTube Music, con 15 s
de *timeout* cada una. Esperarlas dentro de un `POST` puede dejar la petición
en varios segundos, y en el peor caso bastantes más.

Se acepta para M12 porque es lo que el prototipo dibuja -- se pulsa descargar y
la hoja aparece con los candidatos -- y porque la alternativa correcta a largo
plazo arrastra la cola de trabajos (M15) y el canal de eventos (M19) para que el
cliente se entere de que ya está. Medido, lo normal son unos segundos: la tasa
de preguntas se midió sobre 30 canciones reales y ninguna llamada agotó su
*timeout*.

Lo que **no** se acepta es que ese tiempo se pague con una transacción abierta.
Las tres fases van separadas a propósito:

1. una conexión corta para ver si esta pista ya tiene una pregunta abierta,
2. la resolución, **sin conexión a la base**, que es la parte lenta,
3. una transacción corta que escribe el expediente.

Mantener la transacción durante la fase 2 habría tenido una conexión y sus
bloqueos ocupados durante segundos por cada descarga pedida, y el *pool* de la
aplicación no es infinito. Es el mismo razonamiento que M11-3 con los hilos.

### Elegir confirma la identidad; no descarga

§13.3 punto 5 y D-110 punto 3: resolver identidad y descargar son dos pasos
distintos, y el segundo es M13. La elección escribe `track_recording` -- la
afirmación de que esta pista **es** esta grabación, sobre la pool global (D-03)
-- marca el expediente como resuelto a mano y deja rastro en la auditoría.

«Ninguna de éstas» marca `dismissed` y **no toca `track_recording`**: no afirma
nada sobre la identidad, que es justo lo que el usuario está diciendo.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from sqlalchemy import text

from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import (
    AuditAction,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    ChangeSummary,
    MatchChoice,
)
from melora.audit.store import record as record_audit
from melora.matching import store
from melora.matching.models import RequestKind, Resolution, ResolutionState
from melora.matching.resolver import resolve
from melora.matching.settings import MatchingSettings
from melora.matching.target_source import MatchTargetSource
from melora.platform.errors import DatabaseUnavailableError, MeloraError
from melora.providers.catalog import MusicCatalogProvider

logger = logging.getLogger(__name__)

#: Confianza que se escribe en `track_recording` cuando la elección la hace una
#: persona. `matched_auto` queda para la banda Alta sin intervención, y
#: `asserted` para lo que afirme un administrador (M24a).
_MANUAL_CONFIDENCE = "matched_manual"
_AUTO_CONFIDENCE = "matched_auto"

#: Condicionado al estado pendiente, no solo al identificador: dos dispositivos
#: con la misma hoja abierta pueden elegir a la vez, y el segundo `UPDATE` tiene
#: que no hacer nada en vez de pisar la decisión del primero. La lectura previa
#: ya comprueba el estado, pero entre esa lectura y esta escritura cabe la otra
#: petición; esto lo cierra en la base, que es donde se puede cerrar.
#:
#: `updated_at` se pone aquí y no por disparador porque `0012` dejó justo estas
#: tres columnas escribibles para la aplicación: `state`, `resolved_by_stage` y
#: `updated_at`.
_UPDATE_STATE_SQL = text(
    "UPDATE match_resolution SET state = :state, updated_at = now() "
    "WHERE id = :id AND state = :pending"
)


class ResolutionNotFoundError(MeloraError):
    """No existe, o no es de quien pregunta.

    Las dos cosas producen el mismo error, y es deliberado: ADR-0011 §2 prohíbe
    distinguir «no existe» de «no es tuya», porque la diferencia le diría a
    quien prueba identificadores que ha acertado con uno.
    """


class ResolutionNotPendingError(MeloraError):
    """Ya se resolvió, se descartó o caducó.

    Lleva el estado real porque el cliente lo necesita: dos dispositivos con la
    misma hoja abierta pueden elegir, y el segundo tiene que poder enseñar lo
    que de verdad pasó en vez de un error genérico.
    """

    def __init__(self, state: str) -> None:
        super().__init__(f"El expediente ya no está pendiente: {state}.")
        self.state = state


class CandidateNotInDossierError(MeloraError):
    """El vídeo elegido no está entre los candidatos de este expediente.

    Es la guarda que impide que una elección afirme una identidad arbitraria.
    Sin ella, `POST /choice` sería un primitivo para escribir cualquier
    `video_id` en la pool global -- y la pool es compartida, así que eso no
    estropea una biblioteca, estropea la de todos.
    """


class ChoiceOutcome(StrEnum):
    CONFIRMED = "confirmed"
    DISMISSED = "dismissed"


@dataclass(frozen=True, slots=True)
class RequestedResolution:
    """Lo que devuelve pedir una identificación."""

    resolution_id: uuid.UUID
    state: ResolutionState
    #: `True` cuando la pista ya tenía una pregunta abierta y no se volvió a
    #: buscar. La capa HTTP lo usa para responder `200` en vez de `201`, y la
    #: diferencia importa: un cliente que reintenta tiene que poder distinguir
    #: «he creado una» de «ya la había».
    already_open: bool


class ResolutionService:
    def __init__(
        self,
        *,
        engine: AsyncEngine,
        provider_factory: Callable[[], MusicCatalogProvider],
        target_source: MatchTargetSource,
        settings: MatchingSettings,
    ) -> None:
        self._engine = engine
        self._provider_factory = provider_factory
        self._provider: MusicCatalogProvider | None = None
        self._target_source = target_source
        self._settings = settings

    def _catalog_provider(self) -> MusicCatalogProvider:
        """El proveedor, construido la primera vez que se pide.

        Una fábrica y no una instancia porque `build_catalog_provider()` falla
        si `ytmusicapi` no está instalado -- y no lo está en el host donde corre
        la batería, solo en la imagen --, así que construirlo al crear la
        aplicación haría fallar al arrancar **toda** prueba que la levante.

        Y porque arrancar el proceso `api` no debe depender de un proveedor
        externo: ADR-0002 §2 lo llama «API interna frágil», y que un fallo suyo
        impidiera servir el *healthcheck* convertiría una degradación en una
        caída.

        Sin bloqueo: el bucle de eventos es de un solo hilo, así que entre el
        `if` y la asignación no hay `await` por donde se pueda colar otra
        corrutina. Dos peticiones simultáneas no pueden construir dos.
        """
        if self._provider is None:
            self._provider = self._provider_factory()
        return self._provider

    async def aclose(self) -> None:
        """Cierra el proveedor si se llegó a construir.

        Importa de verdad: el adaptador tiene un `ThreadPoolExecutor` propio
        (M11-3) y sus hilos son no-demonio, así que sin cerrarlo una llamada
        colgada retrasa la salida del proceso hasta agotar su *timeout*.
        """
        if self._provider is not None:
            await self._provider.aclose()
            self._provider = None

    async def request(
        self, *, track_id: uuid.UUID, user_id: uuid.UUID
    ) -> RequestedResolution:
        """Identifica la pista, guarda el expediente y dice en qué quedó."""
        # Fase 1: ¿ya hay una pregunta abierta? Conexión corta, sin transacción.
        try:
            async with self._engine.connect() as connection:
                existing = await store.find_pending_for_track(
                    connection, track_id=track_id, requested_by_user_id=user_id
                )
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer el expediente.") from exc

        if existing is not None:
            return RequestedResolution(
                resolution_id=existing,
                state=ResolutionState.NEEDS_CHOICE,
                already_open=True,
            )

        target = await self._target_source.target_for(track_id)

        # Fase 2: la parte lenta, **sin conexión a la base**.
        resolution = await resolve(target, self._catalog_provider(), self._settings)

        # Fase 3: la escritura, en una transacción corta.
        try:
            async with self._engine.begin() as connection:
                resolution_id = await store.save(
                    connection,
                    target,
                    resolution,
                    request_kind=RequestKind.USER_PLAY,
                    requested_by_user_id=user_id,
                    track_id=track_id,
                )
                if resolution.state is ResolutionState.RESOLVED_AUTO:
                    chosen = resolution.chosen
                    assert chosen is not None  # lo garantiza `Resolution`
                    await store.record_confirmed_match(
                        connection,
                        track_id=track_id,
                        video_id=chosen.candidate.video_id,
                        confidence=_AUTO_CONFIDENCE,
                        resolution_id=resolution_id,
                    )
        except IntegrityError:
            # El índice único parcial de `0014`: otra petición llegó primero.
            # No es un error del cliente -- pidió lo mismo dos veces --, así que
            # se devuelve la que ganó en vez de un conflicto.
            logger.info(
                "matching.request: carrera por la pista %s, se devuelve la existente",
                track_id,
            )
            try:
                async with self._engine.connect() as connection:
                    winner = await store.find_pending_for_track(
                        connection, track_id=track_id, requested_by_user_id=user_id
                    )
            except SQLAlchemyError as exc:
                raise DatabaseUnavailableError("No se pudo leer el expediente.") from exc
            if winner is None:
                # La otra petición no dejó un pendiente: resolvió sola o falló.
                # No hay nada que devolver y reintentar aquí sería buscar otra
                # vez; que el cliente lo pida de nuevo es más honesto que
                # inventarse un resultado.
                raise DatabaseUnavailableError(
                    "La identificación se cruzó con otra; vuelve a intentarlo."
                )
            return RequestedResolution(
                resolution_id=winner,
                state=ResolutionState.NEEDS_CHOICE,
                already_open=True,
            )
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo guardar el expediente.") from exc

        return RequestedResolution(
            resolution_id=resolution_id,
            state=resolution.state,
            already_open=False,
        )

    async def read(
        self, *, resolution_id: uuid.UUID, user_id: uuid.UUID
    ) -> dict[str, object]:
        """El expediente de **este** usuario, o `ResolutionNotFoundError`."""
        try:
            async with self._engine.connect() as connection:
                dossier = await store.read_dossier(
                    connection, resolution_id, requested_by_user_id=user_id
                )
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer el expediente.") from exc

        if dossier is None:
            raise ResolutionNotFoundError(f"No hay expediente {resolution_id}.")
        return dossier

    async def choose(
        self,
        *,
        resolution_id: uuid.UUID,
        user_id: uuid.UUID,
        video_id: str | None,
        session_id: uuid.UUID,
    ) -> ChoiceOutcome:
        """Confirma una identidad, o la descarta sin afirmar nada.

        Todo en una transacción: la comprobación del estado, la escritura de la
        identidad y la entrada de auditoría. Separarlas dejaría posible una
        identidad afirmada sin rastro, o un rastro de algo que no se escribió.

        **La auditoría no es *best effort* aquí**, al contrario que en
        `identity/sessions.py`, que envuelve la suya porque «cerrar una sesión no
        falla porque falle su rastro». Revocar es una acción de seguridad que
        tiene que ocurrir; esto es lo contrario: afirmar una identidad sobre la
        pool global (D-03) es una acción cuya **evidencia es el punto** (la
        invariante 4). Si el rastro no se puede escribir, la afirmación no debe
        quedar en pie.
        """
        try:
            async with self._engine.begin() as connection:
                dossier = await store.read_dossier(
                    connection, resolution_id, requested_by_user_id=user_id
                )
                if dossier is None:
                    raise ResolutionNotFoundError(f"No hay expediente {resolution_id}.")

                header = dossier["resolution"]
                assert isinstance(header, dict)
                state = str(header["state"])
                # **Esto es un atajo, no la invariante.** Quien impide que dos
                # elecciones se pisen es la condicion `state = :pending` del
                # UPDATE de abajo; esta comprobacion solo evita llegar hasta
                # ahi -- y evita escribir una identidad para deshacerla acto
                # seguido -- en el caso normal de una hoja caducada.
                #
                # Lo dice asi porque la verificacion por mutacion lo midio:
                # quitar estas dos lineas deja las once pruebas en verde,
                # porque el UPDATE las cubre. Quitar la condicion del UPDATE
                # rompe tres. Un lector que vea dos capas haciendo lo mismo
                # tiene que saber cual es la que aguanta.
                if not store.is_pending(state):
                    raise ResolutionNotPendingError(state)

                if video_id is None:
                    outcome = ChoiceOutcome.DISMISSED
                    new_state = ResolutionState.DISMISSED
                else:
                    candidates = dossier["candidates"]
                    assert isinstance(candidates, list)
                    offered = {
                        str(row["video_id"])
                        for row in candidates
                        if row.get("discard_reason") is None
                    }
                    if video_id not in offered:
                        raise CandidateNotInDossierError(
                            f"{video_id} no es un candidato de este expediente."
                        )
                    track_id = header["track_id"]
                    if track_id is None:
                        # Un expediente sin pista -- una importación todavía sin
                        # catalogar -- no tiene identidad a la que atribuir nada.
                        raise CandidateNotInDossierError(
                            "Este expediente no apunta a ninguna pista del catálogo."
                        )
                    await store.record_confirmed_match(
                        connection,
                        track_id=track_id,
                        video_id=video_id,
                        confidence=_MANUAL_CONFIDENCE,
                        resolution_id=resolution_id,
                    )
                    outcome = ChoiceOutcome.CONFIRMED
                    new_state = ResolutionState.RESOLVED_MANUAL

                updated = await connection.execute(
                    _UPDATE_STATE_SQL,
                    {
                        "id": resolution_id,
                        "state": new_state.value,
                        "pending": ResolutionState.NEEDS_CHOICE.value,
                    },
                )
                if updated.rowcount == 0:
                    # Otra petición eligió entre la lectura y esta escritura. Se
                    # deshace todo -- incluida la identidad que se acaba de
                    # afirmar -- y se responde con el estado real, porque dos
                    # elecciones que escriben la misma pista podrían afirmar
                    # grabaciones distintas.
                    raise _LostTheRace()

                await record_audit(
                    connection,
                    AuditEntry(
                        action=AuditAction.MATCHING_RESOLUTION_CHOSEN,
                        outcome=AuditOutcome.SUCCEEDED,
                        actor=await load_audit_actor(
                            connection, user_id=user_id, session_id=session_id
                        ),
                        resource=AuditResource(
                            type=AuditResourceType.MATCH_RESOLUTION,
                            id=str(resolution_id),
                        ),
                        change_summary=ChangeSummary.match_chosen(
                            MatchChoice.CONFIRMED
                            if outcome is ChoiceOutcome.CONFIRMED
                            else MatchChoice.DISMISSED
                        ),
                    ),
                )
        except _LostTheRace:
            # Se perdió la carrera y la transacción quedó deshecha. El estado
            # real se lee fuera, ya sin transacción, para contárselo al cliente:
            # su hoja está mirando algo que ya no es verdad.
            return await self._lost_the_race(resolution_id, user_id)
        except (
            ResolutionNotFoundError,
            ResolutionNotPendingError,
            CandidateNotInDossierError,
        ):
            raise
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo guardar la elección.") from exc

        return outcome

    async def _lost_the_race(
        self, resolution_id: uuid.UUID, user_id: uuid.UUID
    ) -> ChoiceOutcome:
        try:
            async with self._engine.connect() as connection:
                state = await store.read_state(
                    connection, resolution_id, requested_by_user_id=user_id
                )
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer el expediente.") from exc
        # Si el expediente desapareció entre medias no hay nada honesto que
        # decir salvo que ya no está pendiente.
        raise ResolutionNotPendingError(state or ResolutionState.EXPIRED.value)


class _LostTheRace(Exception):
    """Señal interna para deshacer la transacción, nunca sale de este módulo.

    Una excepción y no un `return` porque tiene que **abortar** el bloque
    `engine.begin()`: salir con un valor lo haría hacer `COMMIT`, y lo que hay
    que deshacer es la identidad que se acababa de afirmar.
    """
