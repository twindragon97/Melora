"""Proyección de fila de `TrackList` por usuario (ADR-0011 §10.1-§10.2, §10.5-§10.6).

Vive en `interfaces/http/`, no en `catalog/`, a propósito: ADR-0003 asigna
esta composición al **read model de `melora-api`, por petición y por
usuario** (frontera 3), no al módulo Catalog. Catalog solo sabe de metadatos
y de disponibilidad compartida (`catalog/availability.py`, derivada
únicamente de `audio_asset`/`track_asset`); no debe aprender nunca nada de
adquisición en vuelo, picks o intentos fallidos -- eso es Acquisition
(ADR-0005), y mezclarlo aquí sería exactamente la fuga que la frontera 3
existe para impedir. Este módulo es el punto donde ambas piezas se combinan
para un solicitante concreto, y por eso es HTTP/API, no Catalog.

Sin ningún import de FastAPI ni de SQL: es dominio puro sobre los valores que
el llamador ya resolvió, para que se pueda probar entero sin base de datos
ni framework web (ADR-0010 §1.4).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timezone
from enum import StrEnum
from uuid import UUID

from melora.acquisition.models import (
    MATCHING_DEFERRED_REASONS,
    BulkDeferredReason,
    JobState,
    OwnJobProgress,
)
from melora.catalog.availability import PlayableAsset, TrackAvailability
from melora.identity.permissions import Permission
from melora.library.models import TrackUserState
from melora.media.artwork_refs import ArtworkRef, ArtworkSigner, TrackArtworkRefs, artwork_url
from melora.media.artwork_virtual import is_unserved_virtual
from melora.platform.timestamps import format_contract_timestamp


class RowAvailability(StrEnum):
    """Los siete valores de `track_list_item.availability` (ADR-0011 §10.2).

    Proyección **por usuario**, derivada y nunca editable -- distinta de
    `TrackAvailability` (`catalog/availability.py`), que es la compartida e
    idéntica para todos. `metadata_only`/`available`/`unavailable` no
    aparecen aquí: son el vocabulario del `track` compartido, no el de la
    fila.
    """

    NOT_AVAILABLE = "not_available"
    MATCHING = "matching"
    NEEDS_PICK = "needs_pick"
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    AVAILABLE = "available"
    FAILED = "failed"


class OwnJobPhase(StrEnum):
    """La fase de un job de adquisición sobre el que el solicitante tiene una
    solicitud propia **activa** (ADR-0011 §10.2, columna "Se deriva de").

    Los valores coinciden a propósito con los tres `RowAvailability` que
    representan: quien construye `RowAvailabilityInputs` ya ha proyectado el
    estado interno de ADR-0005 (`requested`/`resolving` -> `matching`,
    `queued`/`paused` -> `queued`, `downloading`/`validating` -> `downloading`,
    revisión de ADR-0011 citada en su cabecera) antes de llegar aquí. Este
    módulo no interpreta la máquina de estados del job -- eso es Acquisition
    -- solo aplica la precedencia una vez que ya le llega resuelta.
    """

    MATCHING = "matching"
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    #: `awaiting_pick`: pick de fuente de un job propio vivo (m14 §19.2).
    NEEDS_PICK = "needs_pick"


# Paso 3 de la escalera (ADR-0011 §10.2): a qué `OwnJobPhase` se proyecta cada
# `JobState` **no terminal** de un job con solicitante propio vivo. Los
# valores coinciden a propósito con los de `OwnJobPhase` -- ver su docstring
# en `track_row.py` sobre por qué `requested`/`resolving` son `matching`,
# `queued`/`paused` son `queued` y `downloading`/`validating` son
# `downloading`. `awaiting_pick` es `needs_pick`: el job sigue vivo (y se puede
# cancelar), pero lo que pide al usuario es elegir (la lista y Downloads lo
# dicen igual, F5 R1c-H2).
_OWN_JOB_PHASE_BY_STATE: dict[JobState, OwnJobPhase] = {
    JobState.REQUESTED: OwnJobPhase.MATCHING,
    JobState.RESOLVING: OwnJobPhase.MATCHING,
    JobState.QUEUED: OwnJobPhase.QUEUED,
    JobState.PAUSED: OwnJobPhase.QUEUED,
    JobState.DOWNLOADING: OwnJobPhase.DOWNLOADING,
    JobState.VALIDATING: OwnJobPhase.DOWNLOADING,
    JobState.AWAITING_PICK: OwnJobPhase.NEEDS_PICK,
}


def own_job_phase(state: JobState | None) -> OwnJobPhase | None:
    """`None` si no hay job activo propio, o si su estado no se traduce (ver
    `_OWN_JOB_PHASE_BY_STATE`) -- los dos casos son "ninguna fase" para la
    escalera de `track_row.py`.
    """
    if state is None:
        return None
    return _OWN_JOB_PHASE_BY_STATE.get(state)


class OwnBatchItemPhase(StrEnum):
    """Qué cuenta, para la fila, el ítem **propio y vivo** de un lote (M14 §3.5).

    Es la proyección de `bulk_download_item.state` (+ `deferred_reason`) a lo
    que la escalera entiende. `fulfilled` y `cancelled` no tienen fase: no
    aportan nada a la fila. `active` tampoco: ya tiene job, y el paso del job
    lo cubre.
    """

    QUEUED = "queued"
    MATCHING = "matching"
    NEEDS_PICK = "needs_pick"
    FAILED = "failed"


# Un ítem deferred espera por identificar/materializar (`matching`, sin `#n`
# aunque esté en `Q`, D-243) o, si no, por cupo (cola).
_BATCH_PHASE_BY_DEFERRED_REASON: dict[str, OwnBatchItemPhase] = {
    reason.value: (
        OwnBatchItemPhase.MATCHING
        if reason in MATCHING_DEFERRED_REASONS
        else OwnBatchItemPhase.QUEUED
    )
    for reason in BulkDeferredReason
}


class RowRung(StrEnum):
    """Un peldaño de la precedencia de fila, en el orden en que se declaran.

    **Única definición de la precedencia** (m14 §19.2): la usan la escalera de
    las listas (`derive_row_availability`) y la fusión de `GET /me/downloads`
    (`download_rows.merge_download_rows`). Distingue la *fuente* además del
    estado -- un job `queued` pesa más que un item diferido `queued` --, que es
    lo que `RowAvailability` solo no puede expresar.
    """

    NEEDS_PICK = "needs_pick"
    JOB_DOWNLOADING = "job_downloading"
    JOB_QUEUED = "job_queued"
    JOB_MATCHING = "job_matching"
    DEFERRED_MATCHING = "deferred_matching"
    DEFERRED_QUEUED = "deferred_queued"
    FAILED = "failed"


#: Mayor prioridad primero. Es el orden de declaración de `RowRung`.
ROW_PRECEDENCE: tuple[RowRung, ...] = tuple(RowRung)

_AVAILABILITY_BY_RUNG: dict[RowRung, RowAvailability] = {
    RowRung.NEEDS_PICK: RowAvailability.NEEDS_PICK,
    RowRung.JOB_DOWNLOADING: RowAvailability.DOWNLOADING,
    RowRung.JOB_QUEUED: RowAvailability.QUEUED,
    RowRung.JOB_MATCHING: RowAvailability.MATCHING,
    RowRung.DEFERRED_MATCHING: RowAvailability.MATCHING,
    RowRung.DEFERRED_QUEUED: RowAvailability.QUEUED,
    RowRung.FAILED: RowAvailability.FAILED,
}

_RUNG_BY_JOB_PHASE: dict[OwnJobPhase, RowRung] = {
    OwnJobPhase.NEEDS_PICK: RowRung.NEEDS_PICK,
    OwnJobPhase.DOWNLOADING: RowRung.JOB_DOWNLOADING,
    OwnJobPhase.QUEUED: RowRung.JOB_QUEUED,
    OwnJobPhase.MATCHING: RowRung.JOB_MATCHING,
}

_RUNG_BY_BATCH_PHASE: dict[OwnBatchItemPhase, RowRung] = {
    OwnBatchItemPhase.NEEDS_PICK: RowRung.NEEDS_PICK,
    OwnBatchItemPhase.MATCHING: RowRung.DEFERRED_MATCHING,
    OwnBatchItemPhase.QUEUED: RowRung.DEFERRED_QUEUED,
    OwnBatchItemPhase.FAILED: RowRung.FAILED,
}


def rung_of_job_phase(phase: OwnJobPhase) -> RowRung:
    return _RUNG_BY_JOB_PHASE[phase]


def rung_of_batch_phase(phase: OwnBatchItemPhase) -> RowRung:
    return _RUNG_BY_BATCH_PHASE[phase]


def rung_availability(rung: RowRung) -> RowAvailability:
    return _AVAILABILITY_BY_RUNG[rung]


def rung_rank(rung: RowRung) -> int:
    """Menor número = gana."""
    return ROW_PRECEDENCE.index(rung)


def own_batch_item_phase(state: str, deferred_reason: str | None) -> OwnBatchItemPhase | None:
    """`None` para `active`/`fulfilled`/`cancelled` o un `deferred` desconocido."""
    if state == "deferred":
        return _BATCH_PHASE_BY_DEFERRED_REASON.get(deferred_reason or "")
    if state == "needs_pick":
        return OwnBatchItemPhase.NEEDS_PICK
    if state == "failed":
        return OwnBatchItemPhase.FAILED
    return None


def strongest_batch_item_phase(
    phases: Sequence[OwnBatchItemPhase],
) -> OwnBatchItemPhase | None:
    """Si una pista tiene ítems vivos en varios lotes propios, gana el de la
    fila más alta de `ROW_PRECEDENCE`: elegir > esperando > fallo."""
    return min(phases, key=lambda phase: rung_rank(rung_of_batch_phase(phase)), default=None)


@dataclass(frozen=True, slots=True)
class RowAvailabilityInputs:
    """Todo lo que exige la escalera de cinco pasos de ADR-0011 §10.2.

    Un registro explícito y no argumentos sueltos: cada campo corresponde a
    un peldaño distinto de la precedencia, y una prueba tiene que poder
    rellenar cada uno a mano sin ambigüedad sobre qué representa. En M6 las
    tres últimas entradas llegan siempre en su valor "ninguna"
    (`has_own_pending_pick=False`, `own_active_job_phase=None`,
    `own_last_attempt_failed=False`): no existen todavía el matching (M11)
    ni la descarga (M13), pero son parámetros reales del contrato, no un
    hueco que se omite.
    """

    #: Paso 1: disponibilidad compartida (ADR-0001 §7 / ADR-0011 §8). Nunca
    #: se deriva de jobs -- eso ya lo garantiza `catalog/availability.py`.
    shared_availability: TrackAvailability

    #: Paso 2: pick pendiente **del propio solicitante**, de identidad o de
    #: fuente (ADR-0005 §10, D-33). Nunca el pick de otro usuario.
    has_own_pending_pick: bool

    #: Paso 3: solicitud propia activa y, si la hay, en qué fase está su job.
    #: `None` cuando no hay solicitud propia activa -- lo que incluye el
    #: caso en que exista un job global activo cuyos únicos solicitantes son
    #: otros usuarios (D-83): esa situación no se representa aquí más que
    #: por la ausencia de solicitud propia.
    own_active_job_phase: OwnJobPhase | None

    #: Paso 4: el último intento propio terminó en error, sin asset y sin
    #: solicitud propia activa (ADR-0011 §10.2, fila `failed`).
    own_last_attempt_failed: bool

    #: Ítem **propio** y vivo de un lote de descarga sobre esta pista (M14
    #: §3.5). Nunca el de otro usuario: quien lo carga filtra por `user_id`.
    own_batch_item_phase: OwnBatchItemPhase | None = None


def derive_row_availability(inputs: RowAvailabilityInputs) -> RowAvailability:
    """La precedencia de cinco pasos de ADR-0011 §10.2, en orden y sin excepciones.

    Es una regla de privacidad, no una conveniencia (D-83): el paso 5 --sin
    solicitud propia y sin audio, `not_available` sea cual sea el estado
    global del job-- es lo que impide que un usuario deduzca que otro está
    descargando algo. Por eso se escribe la escalera entera, evaluada en
    este orden exacto, y no un atajo que solo produzca el resultado final.
    """
    if inputs.shared_availability is TrackAvailability.AVAILABLE:
        return RowAvailability.AVAILABLE
    rungs: list[RowRung] = []
    if inputs.has_own_pending_pick:
        rungs.append(RowRung.NEEDS_PICK)
    if inputs.own_active_job_phase is not None:
        rungs.append(rung_of_job_phase(inputs.own_active_job_phase))
    if inputs.own_batch_item_phase is not None:
        rungs.append(rung_of_batch_phase(inputs.own_batch_item_phase))
    if inputs.own_last_attempt_failed:
        rungs.append(RowRung.FAILED)
    if not rungs:
        return RowAvailability.NOT_AVAILABLE
    return rung_availability(min(rungs, key=rung_rank))


#: Acciones que **este servidor puede servir de verdad hoy**. La tabla de
#: ADR-0011 §10.6 (`_ACTIONS_BY_AVAILABILITY`, abajo) es el contrato completo;
#: este conjunto es el recorte real a lo que ya tiene un `POST` detrás --
#: emitir una acción sin endpoint sería mentir en el contrato (m6-catalog.md
#: §4, §6.3) y el cliente dibujaría un botón habilitado sobre nada.
#:
#: M13 sirve `"download"` (`POST /me/downloads`, `routes/downloads.py`) y
#: `"cancel_own_request"` (`POST /me/downloads/{job_id}/cancel`, misma ruta):
#: ambos endpoints ya existen y están probados de punta a punta. M17 añade
#: `"play"`: `GET /api/v1/media/audio/{asset_id}` (`routes/media_audio.py`) y la
#: emisión de tickets (`routes/media_tickets.py`) ya existen. M9 S6 añade
#: `"add_to_playlist"` (`POST /me/playlists/{id}/items`, `routes/playlists.py`).
#: M10 S7 añade `"like"` (`PUT`/`DELETE /me/library/tracks`,
#: `routes/library.py`): una sola acción para los dos sentidos, el
#: cliente elige Like/Unlike con `user_state.is_liked`. No se añade
#: `"reprioritize_own"` -- no tiene endpoint, es de M14 (bulk) -- ni
#: `"try_again"`: se pide con el campo `on_failed` del propio `POST
#: /me/downloads` (ver el docstring de ese módulo, punto 2), un mecanismo que
#: ese mismo módulo marca como deuda contra ADR-0011 §92, no un endpoint
#: dedicado con contrato cerrado -- anunciarlo ahora arriesgaría el mismo
#: síntoma que esta línea corrige para `download`: un botón que parece activo
#: y en la práctica no hace lo que promete si el cliente no manda
#: `on_failed=retry`. M14 añade las acciones de bulk.
#:
#: M15 S7b1 añade `"reprioritize_own"` (rotación, `queue_rotation`): sólo se
#: emite si `available_actions` recibe `can_reprioritize_own=True`.
SERVED_ACTIONS: frozenset[str] = frozenset(
    {"download", "cancel_own_request", "play", "add_to_playlist", "like", "reprioritize_own"}
)

# La tabla íntegra de ADR-0011 §10.6, con una excepción decidida hoy por el
# owner y todavía no escrita en el ADR: `matching` no tiene fila allí, pero sí
# tiene job -- en fase `requested`/`resolving` (`OwnJobPhase.MATCHING`), que
# cae en `_UNCLAIMED_JOB_STATES` (`acquisition/service.py`) -- y
# `withdraw_request` lo cancela de inmediato igual que `queued`. Antes esta
# fila no anunciaba `cancel_own_request` mientras el job sí lo aceptaba: el
# cliente ofrecía Cancel por D-35 y el servidor se lo quitaba en el siguiente
# sondeo sin que nada hubiera cambiado. Server es quien debe anunciar lo que
# de verdad puede servir, no el cliente quien deba ocultarlo.
_ACTIONS_BY_AVAILABILITY: Mapping[RowAvailability, tuple[str, ...]] = {
    RowAvailability.NOT_AVAILABLE: ("download", "like", "add_to_playlist"),
    RowAvailability.MATCHING: ("cancel_own_request", "like", "add_to_playlist"),
    RowAvailability.NEEDS_PICK: ("choose_version", "like", "add_to_playlist"),
    RowAvailability.QUEUED: ("cancel_own_request", "reprioritize_own", "like", "add_to_playlist"),
    RowAvailability.DOWNLOADING: ("cancel_own_request", "like", "add_to_playlist"),
    RowAvailability.FAILED: ("try_again", "like", "add_to_playlist"),
    RowAvailability.AVAILABLE: ("play", "add_to_queue", "like", "add_to_playlist"),
}

#: Decisión explícita de que una acción **no** exige permiso adicional.
#:
#: Existe como valor propio, y no como `None`, por un motivo que la auditoría
#: de M6 dejó claro: con `None`, una acción **ausente** del mapa se comportaba
#: igual que una marcada deliberadamente como libre, porque `.get()` devuelve
#: `None` para lo que no está. Olvidarse de decidir y decidir eran
#: indistinguibles, **y los dos emitían la acción**. Ahora una ausencia no
#: emite nada: falla cerrado.
NO_PERMISSION_REQUIRED = "sin-permiso-adicional"

# El permiso que exige cada acción de `_ACTIONS_BY_AVAILABILITY`.
#
# ADR-0011 §10.6 solo ata explícitamente cuatro: `download` a
# `downloads.request`, y `cancel_own_request` / `reprioritize_own` /
# `try_again` a `downloads.manage.own`. Las otras cinco **no** están atadas en
# el ADR, y antes valían `None` -- lo que las hacía fallar **abiertas** en
# cuanto entraran en `SERVED_ACTIONS`: cualquier sesión habría visto `play` o
# `like` anunciadas, incluida una a la que se le hubiera retirado
# `playback.use` o `library.manage.own`.
#
# No se inventa una taxonomía nueva (ADR-0006 §1 lo prohíbe, y el catálogo de
# 25 está congelado): se usan los permisos del propio catálogo cuyo nombre
# nombra exactamente esa capacidad. `choose_version` es el único juicio -- §10.6
# lo agrupa con la gestión de descargas propias, así que va a
# `downloads.manage.own` --, y M11/M13 deberían confirmarlo cuando lo sirvan de
# verdad.
_ACTION_REQUIRED_PERMISSION: Mapping[str, Permission | str] = {
    "download": Permission.DOWNLOADS_REQUEST,
    "cancel_own_request": Permission.DOWNLOADS_MANAGE_OWN,
    "reprioritize_own": Permission.DOWNLOADS_MANAGE_OWN,
    "try_again": Permission.DOWNLOADS_MANAGE_OWN,
    "choose_version": Permission.DOWNLOADS_MANAGE_OWN,
    "play": Permission.PLAYBACK_USE,
    "add_to_queue": Permission.PLAYBACK_USE,
    "like": Permission.LIBRARY_MANAGE_OWN,
    "add_to_playlist": Permission.PLAYLISTS_MANAGE_OWN,
}


_CANCEL_OWN_REQUEST = "cancel_own_request"
_REPRIORITIZE_OWN = "reprioritize_own"


def can_reprioritize_own(
    availability: RowAvailability,
    *,
    own_active_job_phase: OwnJobPhase | None,
    own_job_is_rotatable: bool,
    own_batch_item_phase: OwnBatchItemPhase | None,
    user_is_paused: bool = False,
) -> bool:
    """¿Rota algo tocar esta fila? (ADR-0028 §6, spec m15 §1.8).

    Un item diferido de un usuario con `paused_at` es «Paused by you»: `Q` lo
    excluye y rotarlo da 409, así que tampoco anuncia la acción.

    Sólo una fila que se ve `queued`: o su job propio está en cola y su
    solicitud es rotable (activa, con lote, no suelta; la «Paused by you» ya
    llega aquí como `queued` pero con `own_job_is_rotatable=False`), o no hay
    job propio y la fila es un item diferido en cola, que por construcción
    pertenece a un lote y se rota por `bulk_id` + `track_id`.
    """
    if availability is not RowAvailability.QUEUED:
        return False
    if own_active_job_phase is OwnJobPhase.QUEUED:
        return own_job_is_rotatable
    return (
        own_active_job_phase is None
        and own_batch_item_phase is OwnBatchItemPhase.QUEUED
        and not user_is_paused
    )


def available_actions(
    availability: RowAvailability,
    *,
    permissions: frozenset[Permission],
    served_actions: frozenset[str] = SERVED_ACTIONS,
    has_own_active_job: bool = True,
    can_reprioritize_own: bool = False,
) -> tuple[str, ...]:
    """`available_actions[]` de ADR-0011 §10.6: estado + permisos + lo servible.

    Tres filtros en cascada, ninguno opcional: (1) la tabla de estado decide
    qué acciones *significan* algo para esta fila; (2) `served_actions` --
    `SERVED_ACTIONS` en producción -- recorta a lo que este servidor puede
    ejecutar de verdad hoy; (3) `permissions` aplica la regla dura de D-05
    ("sin `downloads.request` no aparece `download`"). Quitar cualquiera de
    los tres cambia el contrato: sin (2), M6 mentiría sobre `download`; sin
    (3), un Listener sin `downloads.request` vería un botón que el `POST`
    rechazaría con `403`.

    **Una acción sin entrada en `_ACTION_REQUIRED_PERMISSION` no se emite.**
    Es el cambio que la auditoría de M6 pidió: el valor por defecto de "nadie
    ha decidido qué permiso exige esto" tiene que ser no anunciarla, no
    anunciarla a todo el mundo.

    `has_own_active_job=False` marca una fila cuyo estado viene **sólo** de un
    item de lote (diferido o `needs_pick`), sin `job_requester` propio vivo: no
    anuncia `cancel_own_request`, porque no hay job que retirar y la descarga se
    cancela con «Cancel download» de la lista (m14 §19.1, como Spotify).

    `reprioritize_own` falla cerrado: sólo sale con `can_reprioritize_own=True`
    (ver `can_reprioritize_own`), porque la tabla la pone en toda fila `queued`.
    """
    candidates = _ACTIONS_BY_AVAILABILITY.get(availability, ())
    if not can_reprioritize_own:
        candidates = tuple(action for action in candidates if action != _REPRIORITIZE_OWN)
    if not has_own_active_job:
        candidates = tuple(action for action in candidates if action != _CANCEL_OWN_REQUEST)
    return tuple(
        action
        for action in candidates
        if action in served_actions and _is_permitted(action, permissions)
    )


def _is_permitted(action: str, permissions: frozenset[Permission]) -> bool:
    """`True` solo si alguien decidió explícitamente qué exige `action`.

    Sin entrada en el mapa -> `False`. Con `NO_PERMISSION_REQUIRED` -> `True`.
    Con un `Permission` -> solo si el solicitante lo tiene.
    """
    required = _ACTION_REQUIRED_PERMISSION.get(action)
    if required is None:
        return False
    if required is NO_PERMISSION_REQUIRED:
        return True
    return required in permissions


def audio_reference(playable_asset: PlayableAsset | None) -> dict[str, object] | None:
    """`audio` de la fila (ADR-0011 §7.1): `{"asset_id": ..., "duration_ms": ...}` o `None`.

    Lleva el identificador y la duración **medida** del fichero (D-126), y
    **nunca el ticket**: un ticket de audio dura 6 h y firmar uno por fila en
    una lista larga sería firmar cientos que nadie usará; se pide al ir a
    reproducir, por `POST /api/v1/media/tickets`. La duración sí viaja aquí,
    y no solo en la cabecera `X-Melora-Duration-Ms` del endpoint de bytes,
    porque el cliente la necesita **antes** de reproducir, para dibujar la
    barra de progreso con el dato real en vez del prometido por el catálogo
    (D-37).

    Tampoco puede llevar nada que diga quién pidió o descargó el asset: apunta
    a la pool compartida (frontera 3 de ADR-0003, D-45, D-47). `playable_asset`
    es un `PlayableAsset` (objeto extensible, no un `UUID`), así que esa
    garantía ya no viene de la firma de la función; viene de otras tres cosas,
    verificadas por revisión y auditoría de seguridad (ambas con veredicto
    PASS):

    1. `PlayableAsset` tiene un único constructor (`catalog/availability.py`),
       alimentado por un SQL que solo toca `track_asset` y `audio_asset`: ni
       una columna por usuario entra ahí.
    2. La serialización de abajo es lista blanca de dos claves literales, no
       `asdict()`: añadir un campo al dataclass no lo filtra a la respuesta
       por sí solo.
    3. Hay una prueba de contrato con igualdad exacta de dict que se rompe si
       aparece una tercera clave.

    Quien añada un campo a `PlayableAsset` creyéndolo seguro "porque la
    función solo recibe el id" se equivoca: tiene que tocar también el
    literal de abajo para que se filtre.
    """
    if playable_asset is None:
        return None
    return {
        "asset_id": str(playable_asset.asset_id),
        "duration_ms": playable_asset.duration_ms_measured,
    }


def artwork_object(ref: ArtworkRef | None, signer: ArtworkSigner) -> dict[str, object] | None:
    """El objeto `artwork` de spec M27 §2.1, o `None` si la cadena no dio nada.

    Lista blanca de seis claves: ni `persistence`, `last_accessed_at` ni `fetched_at`
    (L3), ni `track`/`video_id`/`browse_id`, que son discriminadores del cliente.
    Se firma también en `pending`; en `unavailable` no hay URL ni caducidad.
    """
    if ref is None:
        return None
    url, expires_at = artwork_url_fields(ref.artwork_id, ref.state, signer)
    return {
        "artwork_id": str(ref.artwork_id),
        "state": ref.state,
        "blurhash": ref.blurhash,
        "inherited": ref.inherited,
        "url": url,
        "expires_at": expires_at,
    }


def artwork_url_fields(
    artwork_id: UUID, state: str, signer: ArtworkSigner
) -> tuple[str | None, str | None]:
    """`(url, expires_at)` firmados para la sesión del `signer`.

    `(None, None)` en `unavailable` y, para un id virtual (v8), en todo estado que no sea
    `available` (spec m27-backfill-live §2.2, H1 + C2): sin URL el cliente no hace la
    petición de respaldo.
    """
    if state == "unavailable" or is_unserved_virtual(artwork_id, state):
        return None, None
    ticket, expiry = signer.sign(artwork_id)
    # Mismo formato que la renovación (`routes/media_tickets.py`): el ticket va en segundos.
    return (
        artwork_url(artwork_id, ticket),
        expiry.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
    )


def _album_object(
    album_id: object | None,
    album_title: str | None,
    artwork: dict[str, object] | None,
) -> dict[str, object] | None:
    """`null` si la pista no tiene `album_track` (ADR-0020 §1.1): la que se da de
    alta desde la búsqueda nunca lo tiene y aun así debe salir en «On your server».
    """
    if album_id is None:
        return None
    return {"album_id": str(album_id), "title": album_title, "artwork": artwork}


def track_object_body(
    *,
    track_id: object,
    title: str,
    artists: Sequence[Mapping[str, object]],
    album_id: object | None,
    album_title: str | None,
    duration_ms: int,
    variant: Mapping[str, object],
    variant_key: str,
    shared_availability: TrackAvailability,
    artwork_refs: TrackArtworkRefs | None = None,
    signer: ArtworkSigner | None = None,
) -> dict[str, object]:
    """El recurso `track` de ADR-0011 §8.

    Lo comparten el catálogo (`routes/catalog.py`) y la búsqueda
    (`routes/search.py`): dos rutas que construyeran el literal por su cuenta
    acabarían devolviendo dos formas de la misma pista.

    **Con carátula, el cuerpo depende del solicitante** (R-M6, A1): la URL lleva un
    ticket de su usuario y su sesión, así que este cuerpo no se reutiliza entre sesiones
    ni se guarda en una caché compartida. `signer` es explícito y obligatorio en cuanto
    hay `artwork_refs`: falla en vez de emitir URLs sin firmar o con un firmante ajeno.
    Sin `artwork_refs` salen las dos carátulas a `null` (el cuerpo vuelve a ser común).
    """
    track_artwork: dict[str, object] | None = None
    album_artwork: dict[str, object] | None = None
    if artwork_refs is not None:
        if signer is None:
            raise ValueError("track_object_body: artwork_refs exige un firmante explícito")
        track_artwork = artwork_object(artwork_refs.track, signer)
        album_artwork = artwork_object(artwork_refs.album, signer)
    return {
        "id": str(track_id),
        "title": title,
        "artists": [dict(artist) for artist in artists],
        "album": _album_object(album_id, album_title, album_artwork),
        "duration_ms": duration_ms,
        # ADR-0001 §5 R1: siempre `NULL` en v1, ningún productor todavía.
        "isrc": None,
        "variant": dict(variant),
        "variant_key": variant_key,
        "availability": shared_availability.value,
        "artwork": track_artwork,
    }


def user_state_body(state: TrackUserState) -> dict[str, object]:
    return {
        "is_liked": state.is_liked,
        "in_library": state.in_library,
        "added_at": (
            format_contract_timestamp(state.added_at) if state.added_at is not None else None
        ),
    }


def download_progress_body(
    row_availability: RowAvailability, progress: OwnJobProgress | None
) -> dict[str, object] | None:
    """`download_progress` de ADR-0011 §10.7, o `None`.

    Sólo con la fila en `downloading` y con bytes de un job **propio** (D-83:
    quien llama sólo pasa los del usuario). `progress_percent` va de 0 a 100,
    como el ejemplo del ADR y el `percent` de `/me/downloads`, y es `None` sin
    `total_bytes` (D-37). Velocidad y ETA (M16) vienen ya proyectadas en
    `progress`, o `None` sin aviso fresco. `phase` y `state` son los del job (M19 S7a2); el cliente
    instalado lee por clave, así que las claves nuevas no le estorban.
    """
    if row_availability is not RowAvailability.DOWNLOADING or progress is None:
        return None
    percent = (
        min(100.0, max(0.0, round(progress.bytes_done / progress.bytes_total * 100, 2)))
        if progress.bytes_total
        else None
    )
    return {
        "progress_percent": percent,
        "downloaded_bytes": progress.bytes_done,
        "total_bytes": progress.bytes_total,
        "speed_bytes_per_second": progress.speed_bps,
        "eta_seconds": progress.eta_s,
        "phase": progress.phase,
        "state": progress.state,
    }


_IN_FLIGHT_AVAILABILITIES = frozenset(
    {
        RowAvailability.MATCHING,
        RowAvailability.QUEUED,
        RowAvailability.DOWNLOADING,
        RowAvailability.NEEDS_PICK,
    }
)


def track_list_item_body(
    *,
    item_id: str,
    position: int,
    track: dict[str, object],
    row_availability: RowAvailability,
    playable_asset: PlayableAsset | None,
    actions: Sequence[str],
    user_state: TrackUserState,
    download_progress: OwnJobProgress | None = None,
    has_own_active_job: bool = False,
) -> dict[str, object]:
    """La fila `TrackListItem` (ADR-0011 §10.1), común a todas las listas.

    `user_state` es obligatorio a propósito (m10-saves §2.2.4): una lista nueva
    que se olvide de componerlo falla al construirse en vez de emitir `false`.

    `acquisition_job` (M14 QF3, aditivo) dice si el estado en vuelo de la fila
    viene de un job **propio** vivo y no de un item de lote diferido: el
    cliente sondea rápido el primero (un worker lo va a tomar) y despacio el
    segundo (espera cupo). Sólo puede ser `true` con la fila en vuelo.
    """
    is_in_flight = row_availability in _IN_FLIGHT_AVAILABILITIES
    return {
        "item_id": item_id,
        "position": position,
        "track": track,
        "user_state": user_state_body(user_state),
        "availability": row_availability.value,
        "audio": audio_reference(playable_asset),
        "playback_state": "idle",
        "download_progress": download_progress_body(row_availability, download_progress),
        "acquisition_job": has_own_active_job and is_in_flight,
        "pick_ref": None,
        "failure": None,
        "available_actions": list(actions),
    }


def download_summary(rows: Sequence[RowAvailability], *, cancelled: int = 0) -> dict[str, int]:
    """`TrackListDownloadSummary` de ADR-0011 §10.5, sobre la lista entera.

    Se calcula **sobre la proyección ya enmascarada del usuario** (los
    `RowAvailability` de cada fila tal como ese usuario los ve), nunca sobre
    el estado global de los jobs: es la misma regla que hace que D-83 se
    cumpla en un único punto -- si la fila es correcta, el resumen no puede
    filtrar, porque no tiene otra fuente (rationale de ADR-0011).

    `matching` no tiene contador propio (§10.5, m14 §14 Q1): lo que se está
    identificando cuenta en `queued`. `not_available` solo suma en `total`.

    `cancelled` lo calcula quien compone la lista (`ListBulkInfo.count_cancelled`,
    M14 S7b) y cuenta sólo filas `not_available`: nunca se solapa con otro
    contador, así que `cancelled` más el resto no supera `total`.
    """
    counts = Counter(rows)
    return {
        "total": len(rows),
        "available": counts[RowAvailability.AVAILABLE],
        "downloading": counts[RowAvailability.DOWNLOADING],
        "queued": counts[RowAvailability.QUEUED] + counts[RowAvailability.MATCHING],
        "needs_pick": counts[RowAvailability.NEEDS_PICK],
        "failed": counts[RowAvailability.FAILED],
        "cancelled": cancelled,
    }
