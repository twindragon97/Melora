"""El vocabulario de la adquisición: estados, fases, procedencias y fallos.

ADR-0005 §2 y §8 los fijan. Aquí sólo se escriben como enums para que el resto
del módulo no use cadenas sueltas y para que **AT-11** pueda comprobar que la
migración los admite todos.

Está aparte del resto del módulo a propósito: la migración no puede importar
código que lea ajustes, y estas cuatro listas son lo único que la prueba de
arquitectura necesita comparar.
"""

from __future__ import annotations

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
    """Estado de la relación entre un usuario y un job, no del job."""

    ACTIVE = "active"
    PAUSED = "paused"
    CANCELLED = "cancelled"
    FULFILLED = "fulfilled"


#: Los que ocupan el único parcial de `(job_id, user_id)`: pedir dos veces no
#: duplica la atribución.
LIVE_REQUESTER_STATES = frozenset(
    {RequesterState.ACTIVE, RequesterState.PAUSED}
)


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
