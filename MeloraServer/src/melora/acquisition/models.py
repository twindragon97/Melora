"""El vocabulario de la adquisición: estados, fases, procedencias y fallos.

ADR-0005 §2 y §8 los fijan. Aquí sólo se escriben como enums para que el resto
del módulo no use cadenas sueltas y para que **AT-11** pueda comprobar que la
migración los admite todos.

Está aparte del resto del módulo a propósito: la migración no puede importar
código que lea ajustes, y estas cuatro listas son lo único que la prueba de
arquitectura necesita comparar.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class JobState(StrEnum):
    """ADR-0005 §2. Es la máquina de estados **del job**, que es un objeto de
    instancia compartido entre usuarios.

    No es lo que ve una fila de una lista: esa proyección es otra cosa, con sus
    propias acciones, y el ADR advierte expresamente de que confundirlas es lo
    que llevaba a enseñar `awaiting_pick` y `failed` como si fueran el mismo
    tipo de problema.
    """

    REQUESTED = "requested"
    RESOLVING = "resolving"
    #: Pick de **fuente**, no de identidad (ADR-0005 §10). En M13 el estado
    #: existe y **ningún camino lo produce**: con una sola fuente y el criterio
    #: de D-70 siempre hay un stream que domina. Ver `m13-download.md` §2.1.
    AWAITING_PICK = "awaiting_pick"
    QUEUED = "queued"
    PAUSED = "paused"
    DOWNLOADING = "downloading"
    VALIDATING = "validating"
    AVAILABLE = "available"
    FAILED = "failed"
    CANCELLED = "cancelled"


#: Los tres estados terminales. Fuera de ellos un job ocupa el único parcial de
#: `(track_id, variant_key)`, que es la garantía de que dos usuarios no
#: descargan lo mismo dos veces (ADR-0005 §1).
TERMINAL_STATES = frozenset(
    {JobState.AVAILABLE, JobState.FAILED, JobState.CANCELLED}
)

#: Los que un worker puede reclamar. `awaiting_pick` y `paused` están
#: **aparcados**: no consumen slot ni bloquean la cola (D-33).
CLAIMABLE_STATES = frozenset({JobState.QUEUED})


class JobPhase(StrEnum):
    """Detalle dentro de `downloading`, para que la UI pueda decir algo más que
    «descargando» sin añadir estados a la máquina (ADR-0005 §2).
    """

    PROBING = "probing"
    FETCHING = "fetching"
    POSTPROCESSING = "postprocessing"
    INGESTING = "ingesting"


class RequesterOrigin(StrEnum):
    """De dónde salió la solicitud.

    Es una **etiqueta de procedencia**, nunca una rama de comportamiento
    (ADR-0003 frontera 12): ningún camino del código puede mirar esto para
    decidir qué hace.
    """

    PLAY_CONFIRM = "play_confirm"
    EXPLICIT_DOWNLOAD = "explicit_download"
    DOWNLOAD_ALL = "download_all"
    PLAYLIST_IMPORT = "playlist_import"
    ADMIN = "admin"


class RequesterState(StrEnum):
    """Estado de la relación entre un usuario y un job, no del job.

    `fulfilled` **no** es miembro de este enum, aunque el `CHECK` de la
    migración `0016` (`_REQUESTER_STATES`) sí lo admite -- AT-11 permite
    justo eso, un esquema más permisivo que lo que Python produce hoy (ver
    su docstring). Se retiró aquí (revisión de código, M13) porque ningún
    camino del pipeline lo escribía nunca: el worker deja el job en
    `available` (`worker.py::_MARK_AVAILABLE_SQL`) sin tocar `job_requester`,
    así que una fila `active` se quedaba `active` para siempre después de
    que su job terminara -- `list_own_downloads` lo listaba indefinidamente
    pese a decir lo contrario, y `mark_requester_cancelled` podía "cancelar"
    con éxito una descarga que ya estaba en la pool. Las dos consecuencias
    están cerradas por su lado desde fuera de este enum, sin que `fulfilled`
    exista todavía como estado explícito: `list_own_downloads` excluye el job
    cuyo estado ya es terminal, y `mark_requester_cancelled` se niega a marcar
    `cancelled` sobre un job `available` (su propio docstring, en
    `store.py`). Lo que ninguna de las dos arregla es la fila en sí: sigue
    `active` para siempre en vez de pasar a un estado cerrado explícito, así
    que un repaso que mirase solo `job_requester.state` -- sin unir contra
    `acquisition_job` como hacen ambas -- seguiría viendo "vivo" lo que no lo
    está. Añadir `fulfilled` de verdad exige repasar cada consulta que
    distingue `active`/`paused` de un estado cerrado (`count_active_requests`,
    `find_previous_failure`, `attach_requester`, `mark_requester_cancelled`,
    `list_own_downloads`, `find_own_active_jobs`) -- cambio de alcance
    mayor que esta corrección y fuera de ella.

    **Y el worker no puede hacerlo**, aunque la versión anterior de este
    párrafo decía que la salida era «que el worker escriba la transición al
    publicar». La auditoría de M13 lo corrigió: la migración `0016` no le
    concede **ningún** privilegio sobre `job_requester`, y lo dice con su
    motivo (*«la atribución es dato privado y el worker no necesita saber
    quién espera»*); ADR-0003 frontera 7 lo prohíbe por diseño. Implementar
    aquello al pie de la letra habría exigido un `GRANT` que rompe esa
    frontera. Si algún día se cierra, tiene que ser desde el lado de la API.
    Mientras tanto, documentarlo
    como si existiera era peor que no tenerlo.
    """

    ACTIVE = "active"
    PAUSED = "paused"
    CANCELLED = "cancelled"


#: Los que ocupan el único parcial de `(job_id, user_id)`: pedir dos veces no
#: duplica la atribución.
LIVE_REQUESTER_STATES = frozenset(
    {RequesterState.ACTIVE, RequesterState.PAUSED}
)

#: Estados del job que, con la solicitud propia en `paused`, se ven como
#: «Paused by you» (D-233): el usuario no distingue cuál es el real.
PAUSED_BY_YOU_JOB_STATES = frozenset(
    {JobState.QUEUED, JobState.DOWNLOADING, JobState.VALIDATING}
)


def is_paused_by_you(requester_state: RequesterState, job_state: JobState) -> bool:
    return requester_state is RequesterState.PAUSED and job_state in PAUSED_BY_YOU_JOB_STATES


class FailureClass(StrEnum):
    """Taxonomía de ADR-0005 §8, que a su vez descansa en ADR-0002 §5.3.

    La diferencia que importa no es el nombre: es **si se reintenta**. Ver
    `RETRYABLE_FAILURES`.
    """

    TRANSIENT = "transient"
    UNAVAILABLE = "unavailable"
    RATE_LIMITED = "rate_limited"
    UPSTREAM_CHANGED = "upstream_changed"
    NOT_FOUND = "not_found"
    FORBIDDEN = "forbidden"
    VALIDATION = "validation"
    #: Un job que mata al worker por expiración de lease más veces que
    #: `max_lease_recoveries`, sin dejar nunca un error registrado. Existe para
    #: cortar el bucle «job que reinicia workers eternamente» (ADR-0005 §8).
    POISON = "poison"


#: Cuáles vuelven a `queued` con backoff.
#:
#: `UPSTREAM_CHANGED` queda fuera a propósito aunque «parezca» transitorio:
#: significa que YouTube Music cambió y reintentar es inútil hasta que se
#: actualice yt-dlp. Reintentarlo sería gastar los intentos y esconder la
#: alarma de salud del proveedor.
#:
#: `VALIDATION` también queda fuera: el ADR deja abierto reintentar **con otro
#: candidato de fuente**, y en M13 no hay un segundo candidato que ofrecer, así
#: que reintentar con el mismo daría el mismo resultado.
RETRYABLE_FAILURES = frozenset(
    {FailureClass.TRANSIENT, FailureClass.UNAVAILABLE, FailureClass.RATE_LIMITED}
)


#: Mensaje persistido en `acquisition_job.failure_reason` / `job_attempt
#: .error_detail` / `job_event.detail` (hallazgo H-2, auditoría de seguridad
#: M13). **Uno fijo por clase, nunca el texto que vino de un proceso
#: externo**: el detalle crudo de yt-dlp (`_first_error_line` en
#: `providers/youtube_music_audio.py`) o de ffprobe (`_run_text` en
#: `acquisition/publication.py`) puede traer rutas internas del servidor,
#: este mismo `job_id` dentro de una ruta de fichero, o -- el día que D-29
#: traiga credenciales de instancia -- el nombre de un fichero de cookies o
#: un token. ADR-0005 §11 y el comentario de la migración `0016` piden "texto
#: legible, sin secretos": un catálogo fijo es la única forma de cumplir esa
#: promesa pase lo que pase en el proceso externo. `worker.py::_finish_failure`
#: es el único punto que sustituye; el detalle crudo se sigue viendo, pero
#: sólo en el log del worker (nivel `debug`), nunca en una columna que una
#: ruta HTTP pueda devolver (`routes/downloads.py`).
#:
#: Completo a propósito -- un miembro de `FailureClass` sin entrada aquí
#: lanzaría `KeyError` dentro del worker en producción -- y una prueba
#: (`test_acquisition_worker.py`) compara `set(FAILURE_CATALOG_MESSAGES)`
#: contra `set(FailureClass)` para que un valor nuevo del enum no pueda
#: colarse sin su mensaje.
FAILURE_CATALOG_MESSAGES: dict[FailureClass, str] = {
    FailureClass.TRANSIENT: (
        "No se pudo contactar con el proveedor de audio; se reintentará."
    ),
    FailureClass.UNAVAILABLE: (
        "El proveedor de audio no está disponible en este momento; se reintentará."
    ),
    FailureClass.RATE_LIMITED: (
        "El proveedor pidió bajar el ritmo de descargas; se reintentará más adelante."
    ),
    FailureClass.UPSTREAM_CHANGED: (
        "El proveedor de audio cambió de forma inesperada; hace falta revisar la integración."
    ),
    FailureClass.NOT_FOUND: "No se encontró la grabación en el proveedor de audio.",
    FailureClass.FORBIDDEN: (
        "El proveedor bloqueó la descarga; hace falta revisar las credenciales de la instancia."
    ),
    FailureClass.VALIDATION: (
        "El audio descargado no superó la validación de duración o formato."
    ),
    FailureClass.POISON: (
        "La descarga falló repetidamente sin completarse; requiere revisión manual."
    ),
}


class BrakeReason(StrEnum):
    """Por qué el planificador frenó la instancia (ADR-0028 §4, migración `0035`)."""

    RATE_LIMITED = "rate_limited"
    BOT_CHECK = "bot_check"
    UNAVAILABLE_STREAK = "unavailable_streak"


class SchedulerOutcome(StrEnum):
    """Lo que un intento informa al planificador al cerrarse (ADR-0028 §2.4)."""

    CLEAN = "clean"
    RATE_LIMITED = "rate_limited"
    BOT_CHECK = "bot_check"
    UNAVAILABLE = "unavailable"
    NEUTRAL = "neutral"


class BulkSourceKind(StrEnum):
    """De dónde sale un lote de «Download all» (migración `0032`, m14 §2)."""

    PLAYLIST = "playlist"
    ALBUM = "album"
    ARTIST = "artist"
    MIX = "mix"
    LIKED = "liked"
    SEARCH_RESULT = "search_result"
    MANUAL_SELECTION = "manual_selection"
    PLAYLIST_IMPORT = "playlist_import"
    EXTERNAL_ALBUM = "external_album"


class BulkState(StrEnum):
    ACTIVE = "active"
    FINISHED = "finished"
    CANCELLED = "cancelled"


class BulkItemState(StrEnum):
    DEFERRED = "deferred"
    ACTIVE = "active"
    NEEDS_PICK = "needs_pick"
    FAILED = "failed"
    FULFILLED = "fulfilled"
    CANCELLED = "cancelled"


class BulkDeferredReason(StrEnum):
    QUOTA = "quota"
    IDENTITY = "identity"
    MATERIALIZATION = "materialization"
    DAILY_CAP = "daily_cap"


#: Diferidos que el usuario ve como `matching` (esperan identidad o
#: materialización) y no como cola, aunque sí están en `Q` y rotan (D-243): sin
#: `#n`. Fuente única de la rotación (`queue_rotation`) y de la proyección de
#: filas (`track_row`).
MATCHING_DEFERRED_REASONS: frozenset[BulkDeferredReason] = frozenset(
    {BulkDeferredReason.IDENTITY, BulkDeferredReason.MATERIALIZATION}
)


class BulkFailureClass(StrEnum):
    PREVIOUS_FAILURE = "previous_failure"
    NO_MATCH = "no_match"
    PICK_DISMISSED = "pick_dismissed"
    MATERIALIZATION_REJECTED = "materialization_rejected"
    PROVIDER_EXHAUSTED = "provider_exhausted"
    #: m14 §13.1: el usuario perdió `downloads.request` mientras el item esperaba.
    PERMISSION_REVOKED = "permission_revoked"


@dataclass(frozen=True, slots=True)
class OwnJobProgress:
    """`bytes_done`/`bytes_total` del job propio de una pista (ADR-0005 §11).

    `bytes_total` es `None` mientras el proveedor no lo sabe (D-37).
    """

    bytes_done: int
    bytes_total: int | None
    #: Fase y estado del job (M19 S7a2): el cliente aplica su criterio de fase
    #: (sin ella pinta una barra llena y quieta en la validación). `None` en
    #: quien construye el progreso sin pasar por la lectura de la base.
    phase: str | None = None
    state: str | None = None
    #: M16: velocidad (bytes/s) y ETA (s) del aviso vigente; `None` sin aviso
    #: fresco, en pausa propia o fuera de `fetching`.
    speed_bps: int | None = None
    eta_s: int | None = None
