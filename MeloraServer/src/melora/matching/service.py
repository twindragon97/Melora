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
cliente se entere de que ya está.

**Medido: 2,2 s** para una identificación completa por la ruta HTTP contra la
instancia de desarrollo (`m12-findings-pending.md`). Es el único número que hay
y es de una sola ejecución; aquí decía además que «ninguna llamada agotó su
*timeout*», y eso no se podía rastrear a ningún artefacto porque
`measure_ask_rate.py` cuenta salidas, no latencias (CR-8).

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
from typing import NoReturn

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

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
from melora.audit.search_result_audit import SearchResultDailyCapReachedError
from melora.audit.store import record as record_audit
from melora.acquisition import bulk_store, import_batch
from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role, has_permission
from melora.acquisition.service import AcquisitionService
from melora.acquisition.store import lock_active_request_quota, resolve_live_track_id
from melora.catalog.materialization import (
    IncompleteVideoDetailsError,
    MaterializationPlan,
    MissingDurationError,
    NotOfficialVideoError,
    VideoNotAudioError,
    plan_materialization,
)
from melora.catalog.search_result_materialization import (
    materialize_planned_for_loved,
    materialize_planned_on,
    prepare_materialization_plan,
)
from melora.media.artwork_store import ArtworkStore
from melora.data.versioned_read import versioned_read
from melora.library.playlist_import_notify import notify_imports_of_resolutions
from melora.matching import store
from melora.catalog.artist_identity import record_youtube_music_ref_if_absent
from melora.matching.models import (
    Band,
    DiscardReason,
    MatchTarget,
    RequestKind,
    Resolution,
    ResolutionState,
    ScoredCandidate,
)
from melora.matching.resolver import Ranking, decide, rank_candidates
from melora.matching.settings import MatchingSettings
from melora.matching.target_source import MatchTargetSource
from melora.platform.errors import DatabaseUnavailableError, MeloraError
from melora.providers.catalog import OFFICIAL_AUDIO_VIDEO_TYPE, MusicCatalogProvider
from melora.providers.errors import ProviderError, RateLimited
from melora.providers.youtube_music import is_artist_browse_id

logger = logging.getLogger(__name__)

_ACTIVE_ACCOUNT_STATUS = "active"

#: Confianza que se escribe en `track_recording` cuando la elección la hace una
#: persona. `matched_auto` queda para la banda Alta sin intervención, y
#: `asserted` para lo que afirme un administrador (M24a).
_MANUAL_CONFIDENCE = "matched_manual"
_AUTO_CONFIDENCE = "matched_auto"

#: El índice único parcial de `0014`, por nombre. Es el único conflicto de
#: integridad que esta capa sabe interpretar; los demás son errores.
_PENDING_INDEX = "uq_match_resolution_pending_per_track"

#: ADR-0020 §4.1.3: como mucho dos intentos de confirmación automática.
_MAX_AUTO_ATTEMPTS = 2

#: Confianzas con las que una coincidencia confirmada identifica al artista (§7.12).
_IDENTIFYING_CONFIDENCES = frozenset({"asserted", _MANUAL_CONFIDENCE, _AUTO_CONFIDENCE})


def channel_to_record(
    chosen: ScoredCandidate, *, asserted: bool, confidence: str
) -> str | None:
    """El canal de YouTube Music que una coincidencia confirmada permite apuntar (§7.12).

    Sólo si la afirmación quedó en pie, la confianza es de las que identifican,
    la banda es Alta y el candidato es audio oficial (`ATV`): en un videoclip el
    id de artista no es fiable (§1.3b). El id de artista no decide la
    coincidencia (ADR-0001): se mira después de decidida.
    """
    if not asserted or confidence not in _IDENTIFYING_CONFIDENCES:
        return None
    if chosen.band is not Band.HIGH:
        return None
    candidate = chosen.candidate
    if candidate.video_type != OFFICIAL_AUDIO_VIDEO_TYPE or not candidate.artists:
        return None
    channel_id = candidate.artists[0].provider_id
    if channel_id is None or not is_artist_browse_id(channel_id):
        return None
    return channel_id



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
    "UPDATE match_resolution SET state = :state, updated_at = now(), "
    "       chosen_video_id = :chosen_video_id "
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


class VersionTakenByOtherTrackError(MeloraError):
    """La version elegida ya es de otra pista (ADR-0020 §4.1.4).

    Distinta de `ResolutionNotPendingError` (el expediente sigue pendiente, o
    caducó por esto) y de `CandidateNotInDossierError` (el candidato sí está en
    el expediente). Lleva el estado real para que la hoja se recargue.
    """

    def __init__(self, state: str) -> None:
        super().__init__(f"Esa version ya es de otra pista; expediente: {state}.")
        self.state = state


class ChoiceOutcome(StrEnum):
    CONFIRMED = "confirmed"
    DISMISSED = "dismissed"


@dataclass(frozen=True, slots=True)
class RequestedResolution:
    """Lo que devuelve pedir una identificación."""

    #: `None` cuando la pista ya tenía identidad y no se abrió expediente
    #: nuevo (F1): no hay nada que leer, porque no se decidió nada hoy.
    resolution_id: uuid.UUID | None
    state: ResolutionState
    #: `True` cuando la pista ya tenía una pregunta abierta y no se volvió a
    #: buscar. La capa HTTP lo usa para responder `200` en vez de `201`, y la
    #: diferencia importa: un cliente que reintenta tiene que poder distinguir
    #: «he creado una» de «ya la había».
    already_open: bool
    #: `True` cuando el estado es `TRANSIENT_FAILURE` porque el proveedor
    #: respondió `RateLimited`. El drenador de lotes lo necesita para frenar al
    #: proveedor sin contar un intento; la capa HTTP no lo lee. Sale de
    #: `Resolution.failure_kind`, que ya guarda el tipo del fallo.
    rate_limited: bool = False


#: Vídeos que `plan_materialization` rechaza (D-153): no se pueden dar de alta, así que
#: la fila pasa a preguntar en vez de resolverse sola.
_MATERIALIZATION_REJECTIONS = (
    NotOfficialVideoError,
    VideoNotAudioError,
    MissingDurationError,
    IncompleteVideoDetailsError,
)


@dataclass(frozen=True, slots=True)
class QueuedOutcome:
    """En qué quedó `resolve_queued`.

    `state` es el estado final del expediente (`QUEUED` si no se escribió nada: ya no
    estaba abierto, o el tope diario lo dejó esperando). `reused` marca que no hizo falta
    buscar porque otro expediente ya tenía el mapeo. `daily_cap` pide al llamante saltar
    al usuario hasta que haya hueco.
    """

    state: ResolutionState
    reused: bool = False
    rate_limited: bool = False
    daily_cap: bool = False
    #: La pista a la que quedó resuelto el expediente (`resolved_auto`, mapeo reutilizado o
    #: materializada); `None` en cualquier otro final.
    track_id: uuid.UUID | None = None


class ResolutionService:
    def __init__(
        self,
        *,
        engine: AsyncEngine,
        provider_factory: Callable[[], MusicCatalogProvider],
        target_source: MatchTargetSource,
        settings: MatchingSettings,
        acquisition: AcquisitionService | None = None,
        search_result_daily_cap: int | None = None,
    ) -> None:
        self._engine = engine
        self._provider_factory = provider_factory
        self._provider: MusicCatalogProvider | None = None
        self._target_source = target_source
        self._settings = settings
        #: Sólo lo necesitan las rutas que resuelven un expediente de importación: el lote
        #: perezoso (M20 [DM-8]) y el tope diario de la elección manual sin pista. Sin ellos, esas
        #: rutas no piden descargas ni materializan.
        self._acquisition = acquisition
        self._search_result_daily_cap = search_result_daily_cap

    async def _request_import_downloads(
        self,
        connection: AsyncConnection,
        targets: list[import_batch.DownloadTarget],
        *,
        track_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> None:
        if self._acquisition is None or not targets:
            return
        # El permiso se pidió al importar, pero un `/track` que reutiliza el expediente llega aquí
        # más tarde: quien lo perdió entretanto rellena las filas y no descarga (M20 SF6, H2).
        if not await self._may_request_downloads(connection, user_id):
            return
        await import_batch.request_resolved_downloads(
            self._acquisition, connection, targets=targets, track_id=track_id, user_id=user_id
        )

    async def _may_request_downloads(self, connection: AsyncConnection, user_id: uuid.UUID) -> bool:
        """Cuenta activa que conserva `downloads.request` (mismo criterio que el drenador de M14)."""
        standing = await bulk_store.read_user_standing(connection, user_id=user_id)
        if standing is None:
            return False
        role, status = standing
        if status != _ACTIVE_ACCOUNT_STATUS:
            return False
        try:
            effective = await PermissionStore(self._engine).load(user_id, Role(role))
        except UnknownUserError:
            return False
        return has_permission(effective.permissions, Permission.DOWNLOADS_REQUEST)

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
        self, *, track_id: uuid.UUID, user_id: uuid.UUID, session_id: uuid.UUID | None
    ) -> RequestedResolution:
        """Identifica la pista, guarda el expediente y dice en qué quedó.

        `session_id` se pide porque la afirmación automática también se audita
        (F1), y una entrada de auditoría sin sesión no permitiría saber desde
        qué dispositivo se escribió en la pool compartida. Solo es `None` para
        el drenador de lotes (M14), cuyo lote puede haberse creado sin sesión
        (`audit_event.actor_session_id` admite NULL).
        """
        # Fase 1: ¿ya hay una pregunta abierta? Conexión corta, sin transacción.
        try:
            async with self._engine.connect() as connection:
                existing = await store.find_pending_for_track(
                    connection, track_id=track_id, requested_by_user_id=user_id
                )
                # ADR-0020 §4.1.3: global, porque los candidatos no se conocen
                # antes de llamar al proveedor. Misma lectura corta, sin
                # transacción.
                occupied = await store.occupied_video_ids(
                    connection, track_id=track_id
                )
                still_choosable = existing is not None and (
                    await store.has_eligible_candidate(
                        connection, existing, track_id=track_id, occupied=occupied
                    )
                )
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer el expediente.") from exc

        if existing is not None and still_choosable:
            return RequestedResolution(
                resolution_id=existing,
                state=ResolutionState.NEEDS_CHOICE,
                already_open=True,
            )

        if existing is not None:
            # Se guardó válido, pero RS ocupó sus candidatos desde entonces.
            # `expired` y no `no_candidates`: sí tuvo candidatos. Devolverlo
            # sería ofrecer una hoja cuya elección chocaría con el índice único.
            try:
                async with self._engine.begin() as connection:
                    await store.expire_pending(connection, existing)
            except SQLAlchemyError as exc:
                raise DatabaseUnavailableError(
                    "No se pudo caducar el expediente."
                ) from exc

        # Si la pista ya tiene identidad afirmada, no se vuelve a buscar
        # (hallazgo F1). Antes sí, y eso costaba seis llamadas al proveedor para
        # llegar al mismo sitio -- y en el peor caso **cambiaba** la identidad,
        # degradando a `matched_auto` lo que una persona había elegido a mano.
        #
        # Re-identificar a propósito es otra operación: una corrección
        # administrativa, y es M24a (§13.3 punto 6). No puede ser el efecto
        # secundario de pulsar descargar dos veces.
        try:
            async with self._engine.connect() as connection:
                already = await store.confirmed_identity_of(connection, track_id)
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer la identidad.") from exc

        if already is not None:
            return RequestedResolution(
                resolution_id=None,
                state=ResolutionState.RESOLVED_AUTO,
                already_open=True,
            )

        target = await self._target_source.target_for(track_id)

        # Fase 2: la parte lenta, **sin conexión a la base**.
        # `rank_candidates` y `decide` por separado y no `resolve`: si la fase 3
        # choca con un ocupado nuevo, se recalcula sobre este mismo `Ranking`
        # sin volver al proveedor.
        outcome = await rank_candidates(
            target, self._catalog_provider(), self._settings
        )
        ranking = outcome if isinstance(outcome, Ranking) else None
        resolution = (
            decide(outcome, self._settings, occupied)
            if isinstance(outcome, Ranking)
            else outcome
        )

        # Fase 3: la escritura, en una transacción corta.
        try:
            async with self._engine.begin() as connection:
                resolution, resolution_id, asserted = await self._write_dossier(
                    connection,
                    target=target,
                    resolution=resolution,
                    ranking=ranking,
                    occupied=occupied,
                    user_id=user_id,
                    track_id=track_id,
                )
                if resolution.state is ResolutionState.RESOLVED_AUTO:
                    if asserted:
                        # F1: este camino escribía en la pool global **sin
                        # dejar ninguna entrada de auditoría**, y es el más
                        # frecuente -- 28 de cada 30 pistas. El razonamiento de
                        # `choose` («la evidencia es el punto») valía igual aquí
                        # y no se había aplicado.
                        #
                        # Solo si la afirmación quedó en pie: una rechazada por
                        # precedencia no afirmó nada, y decir que sí sería un
                        # rastro de algo que no pasó.
                        await record_audit(
                            connection,
                            AuditEntry(
                                action=AuditAction.MATCHING_IDENTITY_ASSERTED,
                                outcome=AuditOutcome.SUCCEEDED,
                                actor=await load_audit_actor(
                                    connection,
                                    user_id=user_id,
                                    session_id=session_id,
                                ),
                                resource=AuditResource(
                                    type=AuditResourceType.MATCH_RESOLUTION,
                                    id=str(resolution_id),
                                ),
                                change_summary=ChangeSummary.match_chosen(
                                    MatchChoice.AUTOMATIC
                                ),
                            ),
                        )
        except IntegrityError as exc:
            # **Solo** la carrera del índice parcial de `0014` (hallazgo CR-10).
            # Antes se trataba cualquier violación de integridad como esa
            # carrera, y en ese bloque también escriben `store.save` (los CHECK
            # de `0011`, la FK de `track_id`) y `record_confirmed_match`. Un
            # fallo real de esos acababa saliendo como un `503 «la base de datos
            # no está disponible»` con un `logger.info` que decía «carrera»:
            # el tipo de error que se diagnostica durante horas en el sitio
            # equivocado.
            if store.violated_constraint(exc) != _PENDING_INDEX:
                logger.exception(
                    "matching.request: violación de integridad inesperada para la "
                    "pista %s",
                    track_id,
                )
                raise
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
            rate_limited=resolution.failure_kind == RateLimited.__name__,
        )

    async def _write_dossier(
        self,
        connection: AsyncConnection,
        *,
        target: MatchTarget,
        resolution: Resolution,
        ranking: Ranking | None,
        occupied: frozenset[str],
        user_id: uuid.UUID,
        track_id: uuid.UUID,
    ) -> tuple[Resolution, uuid.UUID, bool]:
        """Escribe el expediente; devuelve lo que quedó escrito (ADR-0020 §4.1.3).

        Una decisión automática se intenta, como mucho dos veces, cada una en su
        propio *savepoint*: `record_confirmed_match` deja la transacción
        abortada si el `video_id` resulta ser de otra pista, y sin savepoint un
        segundo choque abortaría la transacción exterior. Tras cada choque se
        recalcula con `decide` sobre el mismo `Ranking`, sin proveedor.

        Si chocan los dos, se escribe en la transacción exterior la decisión
        final **forzada a no automática**: esa escritura no toca
        `track_recording` y no puede chocar. Lo que se devuelve es lo escrito,
        y `asserted` solo es verdadero si una afirmación quedó en pie.
        """
        taken = occupied
        for attempt in range(_MAX_AUTO_ATTEMPTS):
            if resolution.state is not ResolutionState.RESOLVED_AUTO:
                return await self._save_only(
                    connection, target, resolution, user_id, track_id
                )
            try:
                async with connection.begin_nested():
                    resolution_id, asserted = await self._write_auto(
                        connection, target, resolution, user_id, track_id
                    )
                return resolution, resolution_id, asserted
            except store.VideoIdTakenByOtherTrackError as exc:
                assert ranking is not None  # una decisión automática sale de uno
                logger.info(
                    "matching.request: el video_id elegido para la pista %s es de "
                    "otra pista, se recalcula",
                    track_id,
                )
                taken = taken | {exc.video_id}
                if attempt < _MAX_AUTO_ATTEMPTS - 1:
                    resolution = decide(ranking, self._settings, taken)

        # Dos choques seguidos. Si el último recálculo tampoco es automático,
        # `allow_auto=False` no cambia nada; si lo es, se fuerza la pregunta.
        assert ranking is not None
        forced = decide(ranking, self._settings, taken, allow_auto=False)
        return await self._save_only(connection, target, forced, user_id, track_id)

    async def _save_only(
        self,
        connection: AsyncConnection,
        target: MatchTarget,
        resolution: Resolution,
        user_id: uuid.UUID,
        track_id: uuid.UUID,
    ) -> tuple[Resolution, uuid.UUID, bool]:
        resolution_id = await store.save(
            connection,
            target,
            resolution,
            request_kind=RequestKind.USER_PLAY,
            requested_by_user_id=user_id,
            track_id=track_id,
        )
        return resolution, resolution_id, False

    async def _write_auto(
        self,
        connection: AsyncConnection,
        target: MatchTarget,
        resolution: Resolution,
        user_id: uuid.UUID,
        track_id: uuid.UUID,
    ) -> tuple[uuid.UUID, bool]:
        """`save`, la afirmación y el `UPDATE` de estado; van juntos en un savepoint."""
        resolution_id = await store.save(
            connection,
            target,
            resolution,
            request_kind=RequestKind.USER_PLAY,
            requested_by_user_id=user_id,
            track_id=track_id,
        )
        chosen = resolution.chosen
        assert chosen is not None  # lo garantiza `Resolution`
        asserted = await store.record_confirmed_match(
            connection,
            track_id=track_id,
            video_id=chosen.candidate.video_id,
            confidence=_AUTO_CONFIDENCE,
            resolution_id=resolution_id,
        )
        channel_id = channel_to_record(chosen, asserted=asserted, confidence=_AUTO_CONFIDENCE)
        if channel_id is not None:
            await record_youtube_music_ref_if_absent(
                connection,
                track_id=track_id,
                channel_id=channel_id,
                credited_name=chosen.candidate.artists[0].name,
            )
        await connection.execute(
            _UPDATE_STATE_SQL,
            {
                "id": resolution_id,
                "state": ResolutionState.RESOLVED_AUTO.value,
                "pending": ResolutionState.RESOLVED_AUTO.value,
                "chosen_video_id": chosen.candidate.video_id,
            },
        )
        return resolution_id, asserted

    async def resolve_queued(
        self,
        resolution_id: uuid.UUID,
        *,
        cap: int,
        artwork_store: ArtworkStore | None = None,
        system_actor: bool = False,
    ) -> QueuedOutcome:
        """Resuelve un expediente de importación sin pista (M20 §2.4).

        Con `system_actor` el alta la firma el sistema y no pasa por el tope diario
        (loved de Last.fm, D-316 Q2); `cap` no se usa en ese modo.

        Busca con `target_*` (la identidad sale del candidato de YouTube Music, nunca de
        los nombres de Spotify: D-206). Confianza alta => materializa desde el `video_id`
        y rellena las filas en la **misma transacción**; si no, deja `needs_choice` /
        `no_candidates` / `transient_failure`. Sin red dentro de la transacción.
        """
        try:
            async with self._engine.connect() as connection:
                opened = await store.read_open_import_target(connection, resolution_id)
                if opened is None:
                    return QueuedOutcome(state=ResolutionState.QUEUED)
                mapped = await store.find_resolved_mapping(connection, opened.source_reference)
            if mapped is not None:
                mapped_resolution_id, track_id = mapped
                async with self._engine.begin() as connection:
                    await lock_active_request_quota(connection, user_id=opened.user_id)
                    targets = await import_batch.list_download_targets(
                        connection, resolution_id=resolution_id, user_id=opened.user_id
                    )
                    adopted = await store.adopt_resolved_mapping(
                        connection,
                        resolution_id=resolution_id,
                        mapped_resolution_id=mapped_resolution_id,
                        track_id=track_id,
                    )
                    if adopted < 0:
                        raise _Superseded
                    await notify_imports_of_resolutions(connection, [resolution_id])
                    await self._request_import_downloads(
                        connection, targets, track_id=track_id, user_id=opened.user_id
                    )
                return QueuedOutcome(state=ResolutionState.RESOLVED_AUTO, reused=True, track_id=track_id)

            outcome = await rank_candidates(opened.target, self._catalog_provider(), self._settings)
            ranking = outcome if isinstance(outcome, Ranking) else None
            # Sin `occupied`: aún no hay pista, y un `video_id` que ya tenga grabación no
            # está «ocupado por otra», es la respuesta (la materialización lo reutiliza).
            resolution = decide(outcome, self._settings) if ranking is not None else outcome

            track_id = None
            plan = None
            if resolution.state is ResolutionState.RESOLVED_AUTO:
                assert ranking is not None and resolution.chosen is not None
                try:
                    details = await self._catalog_provider().get_song_details(
                        resolution.chosen.candidate.video_id
                    )
                    plan_materialization(details)
                    plan = await prepare_materialization_plan(
                        self._engine, self._catalog_provider(), details, artwork_store=artwork_store
                    )
                except _MATERIALIZATION_REJECTIONS:
                    resolution = decide(ranking, self._settings, allow_auto=False)
                except ProviderError as exc:
                    # Igual que en `rank_candidates`: el tipo del fallo, nunca su mensaje.
                    resolution = Resolution(
                        state=ResolutionState.TRANSIENT_FAILURE, failure_kind=type(exc).__name__
                    )

            async with self._engine.begin() as connection:
                if plan is not None:
                    await lock_active_request_quota(connection, user_id=opened.user_id)
                    if system_actor:
                        materialized = await materialize_planned_for_loved(connection, plan)
                    else:
                        materialized = await materialize_planned_on(
                            connection, plan, user_id=opened.user_id, session_id=None, cap=cap
                        )
                    track_id = materialized.track_id
                targets = (
                    await import_batch.list_download_targets(
                        connection, resolution_id=resolution_id, user_id=opened.user_id
                    )
                    if track_id is not None
                    else []
                )
                written = await store.settle_queued(
                    connection, resolution_id, resolution, track_id=track_id
                )
                if written < 0:
                    # Otro camino lo resolvió mientras se buscaba: nada de lo hecho vale.
                    raise _Superseded
                if resolution.state is not ResolutionState.TRANSIENT_FAILURE:
                    # Un fallo transitorio no cambia nada que se vea en la importación.
                    await notify_imports_of_resolutions(connection, [resolution_id])
                if track_id is not None:
                    # La clave 5 ya está tomada: `plan` sólo existe si `track_id` se materializó.
                    await self._request_import_downloads(
                        connection, targets, track_id=track_id, user_id=opened.user_id
                    )
        except SearchResultDailyCapReachedError:
            # Fuera del `begin()`: salir con un valor desde dentro confirmaría la transacción.
            return QueuedOutcome(state=ResolutionState.QUEUED, daily_cap=True)
        except _Superseded:
            return QueuedOutcome(state=ResolutionState.QUEUED)
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo resolver el expediente de importación.") from exc
        return QueuedOutcome(
            state=resolution.state,
            rate_limited=resolution.failure_kind == RateLimited.__name__,
            track_id=track_id,
        )

    async def read_live_track_id(self, *, track_id: uuid.UUID) -> uuid.UUID:
        """El id vigente de `track_id` (M24d §2.6.1): una pista fusionada se pide por su superviviente.

        Va aparte de `request` y no dentro porque el filtro `merged_into_id IS NULL` de `target_source`
        protege a las lecturas; la ruta resuelve en su borde y la consulta recibe ya el id vivo.
        """
        try:
            async with self._engine.connect() as connection:
                return await resolve_live_track_id(connection, track_id)
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo resolver la pista.") from exc

    async def read_download_version(self, *, user_id: uuid.UUID) -> int:
        """La versión de «mis descargas», en una transacción nueva.

        Para las respuestas de acción (`request`, `choose`): un expediente con
        `requested_by_user_id` mueve el contador del usuario, y leída tras el
        `COMMIT` de la acción la versión es >= la que dejó ella (ADR-0027 §4).
        """
        try:
            async with versioned_read(self._engine, user_id=user_id) as (_, version):
                return version
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer la versión de las descargas.") from exc

    async def read(
        self, *, resolution_id: uuid.UUID, user_id: uuid.UUID
    ) -> dict[str, object]:
        """El expediente de **este** usuario, o `ResolutionNotFoundError`.

        Es una lectura para la pantalla: reparte por «elegible al leer»
        (ADR-0020 §4.1.4) y no escribe. `choose` lee el expediente crudo.
        """
        try:
            async with self._engine.connect() as connection:
                dossier = await store.read_dossier(
                    connection, resolution_id, requested_by_user_id=user_id
                )
                if dossier is not None:
                    header = dossier["resolution"]
                    assert isinstance(header, dict)
                    track_id = header["track_id"]
                    candidates = dossier["candidates"]
                    assert isinstance(candidates, list)
                    occupied = (
                        await store.occupied_video_ids(
                            connection,
                            track_id=track_id,
                            among=frozenset(str(row["video_id"]) for row in candidates),
                        )
                        if track_id is not None
                        else frozenset()
                    )
                    dossier = store.mark_occupied_at_read(dossier, occupied)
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

        **Un expediente sin pista** (importación de Spotify, ADR-0032 §3.1) se confirma
        materializando la pista desde el `video_id` elegido: el plan (red) se prepara antes de
        abrir la transacción, y ésta bloquea al usuario, materializa, cierra el expediente,
        rellena sus filas de playlist y pide las descargas, todo junto. Lanza además
        `SearchResultDailyCapReachedError`, `ProviderError` y los rechazos de materialización.
        """
        plan = (
            await self._plan_trackless_choice(resolution_id, user_id, video_id)
            if video_id is not None
            else None
        )
        try:
            async with self._engine.begin() as connection:
                if plan is not None:
                    # Primera sentencia: el tope diario y la admisión de descargas la exigen.
                    await lock_active_request_quota(connection, user_id=user_id)
                dossier = await store.read_dossier(
                    connection, resolution_id, requested_by_user_id=user_id
                )
                if dossier is None:
                    raise ResolutionNotFoundError(f"No hay expediente {resolution_id}.")

                header = dossier["resolution"]
                assert isinstance(header, dict)
                state = str(header["state"])
                # **Esto es un atajo, no la invariante.** Quien impide que
                # dos elecciones se pisen es la condicion `state = :pending` del
                # UPDATE de abajo; esta comprobacion solo evita llegar hasta
                # ahi -- y evita escribir una identidad para deshacerla acto
                # seguido -- en el caso normal de una hoja caducada.
                #
                # Quitar estas dos lineas no rompe ninguna prueba, porque el
                # UPDATE las cubre. Lo que cubre al UPDATE es
                # `test_dos_elecciones_a_la_vez_solo_dejan_una`, que fuerza la
                # carrera cambiando el estado por fuera entre la lectura y la
                # escritura.
                #
                # Aqui habia una cifra -- «quitar la condicion del UPDATE rompe
                # tres» -- que no sostenia lo que afirmaba (CR-6): aquella
                # mutacion cambiaba el WHERE por uno siempre cierto, asi que el
                # UPDATE tocaba **todas** las filas de la tabla y lo que rompia
                # era ese efecto colateral, no la guarda. Tercera vez en esta
                # sesion que el arnes de mutacion engaña, y la tercera por un
                # motivo distinto.
                if not store.is_pending(state):
                    raise ResolutionNotPendingError(state)

                if video_id is None:
                    outcome = ChoiceOutcome.DISMISSED
                    new_state = ResolutionState.DISMISSED
                else:
                    candidates = dossier["candidates"]
                    assert isinstance(candidates, list)
                    # **Todas las del expediente, también las descartadas**
                    # (hallazgo CR-2). §5.2 lo exige expresamente: «un candidato
                    # bloqueado por palabra negativa sigue siendo elegible a
                    # mano», y D-110 punto 4 lo repite. Filtrar por
                    # `discard_reason is None` hacía que la pantalla pudiera
                    # ofrecer una descartada y el servidor la rechazara con un
                    # 422 -- y peor, dejaba sin salida el caso para el que el
                    # desplegable existe: que el filtro se haya equivocado.
                    #
                    # La seguridad no se pierde: lo que la guarda protege es que
                    # nadie afirme un `video_id` **ajeno a su propio
                    # expediente**, y eso sigue igual. Lo que el filtro duro
                    # decidió es una recomendación; la persona que mira las dos
                    # grabaciones sabe más que él.
                    offered = {str(row["video_id"]) for row in candidates}
                    if video_id not in offered:
                        raise CandidateNotInDossierError(
                            f"{video_id} no es un candidato de este expediente."
                        )
                    track_id = header["track_id"]
                    if track_id is None:
                        if plan is None or self._search_result_daily_cap is None:
                            # El expediente cambió entre el plan y esta lectura (o el servicio
                            # no está montado para importaciones): la hoja mira algo que ya
                            # no es verdad.
                            raise _LostTheRace()
                        await self._confirm_trackless(
                            connection,
                            plan=plan,
                            resolution_id=resolution_id,
                            user_id=user_id,
                            session_id=session_id,
                            video_id=video_id,
                        )
                        await self._audit_choice(
                            connection, resolution_id, user_id, session_id, ChoiceOutcome.CONFIRMED
                        )
                        return ChoiceOutcome.CONFIRMED
                    chosen_row = next(
                        row for row in candidates if str(row["video_id"]) == video_id
                    )
                    occupied = await store.occupied_video_ids(
                        connection, track_id=track_id, among=frozenset(offered)
                    )
                    if (
                        chosen_row["discard_reason"]
                        == DiscardReason.TAKEN_BY_OTHER_TRACK.value
                        or video_id in occupied
                    ):
                        raise _VersionTaken(track_id)
                    try:
                        await store.record_confirmed_match(
                            connection,
                            track_id=track_id,
                            video_id=video_id,
                            confidence=_MANUAL_CONFIDENCE,
                            resolution_id=resolution_id,
                        )
                    except store.VideoIdTakenByOtherTrackError:
                        # La carrera: la fila ajena apareció tras la lectura.
                        # La identidad es lo primero que se escribe, así que
                        # deshacer la transaccion entera basta.
                        raise _VersionTaken(track_id) from None
                    outcome = ChoiceOutcome.CONFIRMED
                    new_state = ResolutionState.RESOLVED_MANUAL

                updated = await connection.execute(
                    _UPDATE_STATE_SQL,
                    {
                        "id": resolution_id,
                        "state": new_state.value,
                        "pending": ResolutionState.NEEDS_CHOICE.value,
                        # F3: **qué** eligió la persona, en la misma transacción
                        # y en una columna que `0015` dejó escribible aparte.
                        # Antes solo vivía en `track_recording.video_id`, que es
                        # mutable, así que una sobreescritura posterior borraba
                        # la única prueba de cuál de los tres candidatos se
                        # eligió. Con un descarte queda `NULL`, que es correcto:
                        # no se eligió ninguno.
                        "chosen_video_id": video_id,
                    },
                )
                if updated.rowcount == 0:
                    # Otra petición eligió entre la lectura y esta escritura. Se
                    # deshace todo -- incluida la identidad que se acaba de
                    # afirmar -- y se responde con el estado real, porque dos
                    # elecciones que escriben la misma pista podrían afirmar
                    # grabaciones distintas.
                    raise _LostTheRace()

                if video_id is None and header["track_id"] is None:
                    # Descartar un pick de importación cambia `needs_pick`/`not_found`.
                    await notify_imports_of_resolutions(
                        connection, [resolution_id], only_resolving=False
                    )
                await self._audit_choice(connection, resolution_id, user_id, session_id, outcome)
        except _LostTheRace:
            # Se perdió la carrera y la transacción quedó deshecha. El estado
            # real se lee fuera, ya sin transacción, para contárselo al cliente:
            # su hoja está mirando algo que ya no es verdad.
            await self._raise_real_state(resolution_id, user_id)
        except _VersionTaken as taken:
            await self._raise_version_taken(resolution_id, user_id, taken.track_id)
        except (
            ResolutionNotFoundError,
            ResolutionNotPendingError,
            CandidateNotInDossierError,
        ):
            raise
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo guardar la elección.") from exc

        return outcome

    async def _plan_trackless_choice(
        self, resolution_id: uuid.UUID, user_id: uuid.UUID, video_id: str
    ) -> MaterializationPlan | None:
        """El plan de alta de la pista, si `video_id` confirmaría un expediente sin pista.

        `None` cuando no aplica (no es del usuario, ya tiene pista, ya no está pendiente o el
        vídeo no es candidato): entonces `choose` da el error de siempre desde su transacción, que
        es la que manda. La carátula no se registra aquí: la resolución perezosa la rellena.
        """
        try:
            async with self._engine.connect() as connection:
                dossier = await store.read_dossier(
                    connection, resolution_id, requested_by_user_id=user_id
                )
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer el expediente.") from exc
        if dossier is None:
            return None
        header = dossier["resolution"]
        candidates = dossier["candidates"]
        assert isinstance(header, dict) and isinstance(candidates, list)
        offered = {str(row["video_id"]) for row in candidates}
        if (
            header["track_id"] is not None
            or not store.is_pending(str(header["state"]))
            or video_id not in offered
        ):
            return None
        provider = self._catalog_provider()
        details = await provider.get_song_details(video_id)
        plan_materialization(details)
        return await prepare_materialization_plan(self._engine, provider, details)

    async def _confirm_trackless(
        self,
        connection: AsyncConnection,
        *,
        plan: MaterializationPlan,
        resolution_id: uuid.UUID,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        video_id: str,
    ) -> None:
        assert self._search_result_daily_cap is not None
        materialized = await materialize_planned_on(
            connection,
            plan,
            user_id=user_id,
            session_id=session_id,
            cap=self._search_result_daily_cap,
        )
        targets = await import_batch.list_download_targets(
            connection, resolution_id=resolution_id, user_id=user_id
        )
        written = await store.settle_chosen_trackless(
            connection, resolution_id, video_id=video_id, track_id=materialized.track_id
        )
        if written < 0:
            raise _LostTheRace()
        # Una importación ya terminada también cambia de cifras (`needs_pick` baja).
        await notify_imports_of_resolutions(connection, [resolution_id], only_resolving=False)
        await self._request_import_downloads(
            connection, targets, track_id=materialized.track_id, user_id=user_id
        )

    async def _audit_choice(
        self,
        connection: AsyncConnection,
        resolution_id: uuid.UUID,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        outcome: ChoiceOutcome,
    ) -> None:
        await record_audit(
            connection,
            AuditEntry(
                action=AuditAction.MATCHING_RESOLUTION_CHOSEN,
                outcome=AuditOutcome.SUCCEEDED,
                actor=await load_audit_actor(connection, user_id=user_id, session_id=session_id),
                resource=AuditResource(
                    type=AuditResourceType.MATCH_RESOLUTION, id=str(resolution_id)
                ),
                change_summary=ChangeSummary.match_chosen(
                    MatchChoice.CONFIRMED
                    if outcome is ChoiceOutcome.CONFIRMED
                    else MatchChoice.DISMISSED
                ),
            ),
        )

    async def _raise_real_state(
        self, resolution_id: uuid.UUID, user_id: uuid.UUID
    ) -> NoReturn:
        """Lee el estado de verdad y lo lanza. **Nunca retorna.**

        Tipado `NoReturn` porque antes decía `-> ChoiceOutcome` y no retornaba
        nunca (hallazgo CR-11): quien llamaba escribía `return await ...` y eso
        se leía como un camino de retorno que no existe. Y se llamaba
        `_lost_the_race`, a una letra de la excepción `_LostTheRace`, que son
        cosas distintas.
        """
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


    async def _raise_version_taken(
        self, resolution_id: uuid.UUID, user_id: uuid.UUID, track_id: uuid.UUID
    ) -> NoReturn:
        """Tras deshacer la eleccion: caduca si era el ultimo elegible y lanza.

        Transaccion corta aparte (ADR-0020 §4.1.4): el `UPDATE` guardado por
        `state = 'needs_choice'` no pisa un expediente que otra peticion ya
        resolvio, y el estado que se dice es el leido despues, el real.
        """
        try:
            async with self._engine.begin() as connection:
                if not await store.has_eligible_candidate(
                    connection, resolution_id, track_id=track_id
                ):
                    await store.expire_pending(connection, resolution_id)
                state = await store.read_state(
                    connection, resolution_id, requested_by_user_id=user_id
                )
        except SQLAlchemyError as exc:
            raise DatabaseUnavailableError("No se pudo leer el expediente.") from exc
        raise VersionTakenByOtherTrackError(
            state or ResolutionState.EXPIRED.value
        )


class _Superseded(Exception):
    """Señal interna de `resolve_queued`: deshace la transacción sin escribir nada."""


class _VersionTaken(Exception):
    """Señal interna: la version elegida ya es de otra pista; aborta la transaccion."""

    def __init__(self, track_id: uuid.UUID) -> None:
        super().__init__()
        self.track_id = track_id


class _LostTheRace(Exception):
    """Señal interna para deshacer la transacción, nunca sale de este módulo.

    Una excepción y no un `return` porque tiene que **abortar** el bloque
    `engine.begin()`: salir con un valor lo haría hacer `COMMIT`, y lo que hay
    que deshacer es la identidad que se acababa de afirmar.
    """
