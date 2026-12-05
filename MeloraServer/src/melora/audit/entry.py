"""Una entrada de auditoría y las reglas de contenido de ADR-0006 §13.1.

Dominio puro: no sabe que existe una base de datos. Los cuatro grupos de la
tabla de §13.1 (Hecho, Actor, Objetivo usuario, Detalle) son los campos de
`AuditEntry`; `occurred_at` y `retention_days_at_insert` **no** están: los pone
la base de datos (migración `0007`, disparador de sello) y lo que enviara quien
escribe se ignoraría.

## Cómo se hacen cumplir las reglas de contenido

Las reglas de §13.1 existen para que seudonimizar nunca tenga que *interpretar*
contenido (§13.3): si un email llega a `change_summary`, `pseudonymize_audit`
no lo va a encontrar. Por eso no se piden por convención sino por tipo:

- **Reglas 1 y 2 (nada personal, solo hechos).** `ChangeSummary` no acepta
  cadenas, ni como clave ni como valor. Las claves son miembros de
  `SummaryKey`; los valores son `bool`, `int`, un `datetime` o un miembro de una
  enumeración **cerrada** (`_ALLOWED_ENUMS`). Un email, un nombre de usuario o un
  identificador de Last.fm son cadenas, así que no caben, ni se pueden
  *escribir* por descuido: el constructor lanza `TypeError`. Los valores que
  sí deben registrarse (roles, ajustes) entran como miembros de su enumeración.
  Un campo personal que cambió se registra con `personal_field_changed`, que
  solo acepta el *nombre* del campo (`PersonalField`) y fija `changed: true`.
- **Regla 3 (un usuario, o actor o objetivo, nunca escondido).** Ningún valor
  de `ChangeSummary` puede ser un identificador (no hay `UUID` ni `str`), y
  `AuditResourceType` no tiene un miembro «usuario»: el único sitio donde un
  usuario puede aparecer es `AuditActor` o `AuditTargetUser`. Una acción sobre
  varios usuarios usa `ChangeSummary.affected_users(n)`: cuántos, no quiénes.
- **Regla 4.** `reason` está acotado a `REASON_MAX_LENGTH` (el mismo número que
  la migración `0007`).
- **Regla 5** es un `CHECK` de la fila, no de este módulo.

## Lo que esto no puede impedir

- Un `int` que sea personal (un contador de reproducciones, un id numérico de
  un proveedor): el tipo comprueba la *forma* del valor, no su significado.
- Que alguien añada a `_ALLOWED_ENUMS` una enumeración cuyos valores sean
  personales. Es una línea en una revisión, no un descuido: no se hace sin
  querer.
- `reason`: es texto libre por diseño (§13.1 regla 4). Lo único que se puede
  hacer es acotarlo, y que el cliente advierta de que no debe llevar datos
  personales.
- Las columnas de identidad: nada impide pasar como actor a un usuario que no
  es el actor. `display_name` es la instantánea que §13.1 prevé para el actor y
  el objetivo, y es donde `pseudonymize_audit` la anula.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, StrEnum
from typing import Union
from uuid import UUID

from melora.identity.lastfm_models import LastFmPendingOutcome
from melora.identity.permissions import Role

# Mismo número que `_REASON_MAX_LENGTH` en la migración `0007`. La migración no
# importa de aquí (un esquema no debe cambiar porque cambie el código), así que
# una prueba mantiene los dos juntos.
REASON_MAX_LENGTH = 500


class AuditAction(StrEnum):
    """Los identificadores estables (`action`) que M5b escribe.

    Una errata en una acción de auditoría es una entrada que nadie volverá a
    encontrar, así que son miembros de una enumeración y no cadenas en cada
    sitio de llamada. Nombre estable: renombrar uno rompe la lectura de todo el
    rastro anterior.
    """

    AUDIT_STARTED = "audit.started"
    AUDIT_RETENTION_PURGED = "audit.retention.purged"
    AUTH_SESSION_REVOKED = "auth.session.revoked"
    OWNER_BREAK_GLASS = "owner.break_glass"
    SECURITY_REFRESH_REUSE_DETECTED = "security.refresh_reuse_detected"
    SETTINGS_AUDIT_RETENTION_CHANGED = "settings.audit_retention.changed"
    CATALOG_SEARCH_RESULT_CONFIRMED = "catalog.search_result.confirmed"
    CATALOG_SEARCH_RESULT_REUSED = "catalog.search_result.reused"
    CATALOG_MIX_CANDIDATE_CREATED = "catalog.mix_candidate.created"
    CATALOG_MIX_CANDIDATE_REUSED = "catalog.mix_candidate.reused"
    CATALOG_LOVED_SYNC_CREATED = "catalog.loved_sync.created"
    CATALOG_LOVED_SYNC_REUSED = "catalog.loved_sync.reused"
    CATALOG_ALBUM_IMPORT_CREATED = "catalog.album_import.created"
    CATALOG_ALBUM_IMPORT_REFRESHED = "catalog.album_import.refreshed"
    CATALOG_ALBUM_IMPORT_REFRESH_SKIPPED = "catalog.album_import.refresh_skipped"
    MATCHING_IDENTITY_ASSERTED = "matching.identity.asserted"
    MATCHING_RESOLUTION_CHOSEN = "matching.resolution.chosen"
    USERS_CREATE = "users.create"
    USERS_DELETE = "users.delete"
    #: Cambio de la propia contraseña (M24a §1.4). Sin valores: sólo `field=password, changed=true`.
    USERS_PASSWORD_CHANGED = "users.password.changed"
    #: Cambio o borrado del propio email (M24a-1b). Sin valores: sólo `field=email, changed=true`.
    USERS_EMAIL_CHANGED = "users.email.changed"
    #: Cambio del propio nombre para mostrar (M24a-1b S2). Sin valores: sólo `field=display_name, changed=true`.
    USERS_PROFILE_CHANGED = "users.profile.changed"
    #: Un Admin/Owner desactiva o reactiva una cuenta (M24a-2 S3). Sin valores: el objetivo va en `target_user`.
    USERS_DISABLE = "users.disable"
    USERS_ENABLE = "users.enable"
    #: Un Admin/Owner cambia el rol de otra cuenta o sus permisos retirados (M24a-2 S4). El objetivo va en `target_user`.
    USERS_ROLE_CHANGE = "users.role.change"
    USERS_PERMISSIONS_CHANGE = "users.permissions.change"
    #: El Owner traspasa el rol a un Admin activo (M24a-6). El nuevo Owner va en `target_user`.
    OWNER_TRANSFER = "owner.transfer"
    #: Invitaciones con código (M24a-3). Nunca llevan el código, su hash ni el enlace: el recurso es la invitación.
    #: Un Admin/Owner emite el reset de credencial de otra cuenta (M24a-4). Nunca lleva el código ni el enlace.
    USERS_CREDENTIAL_RESET_ISSUED = "users.credential_reset.issued"
    #: El objetivo canjea el reset (M24a-4 S2). Actor = el propio objetivo; nunca lleva código ni contraseña.
    USERS_CREDENTIAL_RESET_REDEEMED = "users.credential_reset.redeemed"
    #: Un reset sin canjear se retira (M24a-4 S3: tope de fallos, actor `system`). Nunca lleva código ni enlace.
    USERS_CREDENTIAL_RESET_REVOKED = "users.credential_reset.revoked"
    INVITATIONS_CREATE = "invitations.create"
    INVITATIONS_REVOKE = "invitations.revoke"
    INVITATIONS_REDEEM = "invitations.redeem"
    TOOLCHAIN_YTDLP_UPDATE = "toolchain.ytdlp.update"
    LASTFM_LINKED = "lastfm.linked"
    LASTFM_UNLINKED = "lastfm.unlinked"
    LASTFM_LINK_FAILED = "lastfm.link_failed"
    LASTFM_DATA_PURGED = "lastfm.data_purged"
    #: El operador retira desde la consola el aviso de purgado de Last.fm pendiente (D-399). Actor `system`, sin
    #: recurso, objetivo ni resumen: la consola no tiene sesion y el tipo de aviso ya queda en el fichero de retiradas.
    LASTFM_PURGE_NOTICE_DISMISSED = "lastfm.purge_notice.dismissed"
    #: Una radio `on_demand` nueva (D-325.1). Sin recurso ni resumen: la semilla es actividad privada y las
    #: filas `mix` desalojadas se borran, así que esta entrada es lo único que da el conteo del tope diario.
    PERSONALIZATION_RADIO_ON_DEMAND_CREATED = "personalization.radio_on_demand.created"
    #: Un admin pausa o reanuda la cola global de descargas (M24c-2 §2.6). Sólo las transiciones reales: el no-op no audita.
    DOWNLOADS_QUEUE_PAUSED = "downloads.queue.paused"
    DOWNLOADS_QUEUE_RESUMED = "downloads.queue.resumed"
    #: Un admin cambia cuántas descargas corren a la vez (M24c-3 §3.5). Sólo si el valor cambia: el mismo valor no audita.
    DOWNLOADS_MAX_PARALLEL_JOBS_CHANGED = "downloads.settings.max_parallel_jobs.changed"
    #: Un admin reintenta en bloque los jobs fallidos (M24c-6 §6.4). El resumen lleva sólo conteos.
    DOWNLOADS_FAILED_JOBS_RETRIED = "downloads.failed_jobs.retried"
    #: Un admin sube («Download next») o quita la prioridad de un job (M24c-7). Resumen vacío y SIN `target_user` a
    #: propósito, aunque el admin actúe desde la ficha de una cuenta: registrarlo diría «la cuenta X pidió esta pista»
    #: (D-343 P10). El job se identifica por el recurso `acquisition_job`.
    DOWNLOADS_JOB_PRIORITISED = "downloads.job.prioritised"
    DOWNLOADS_JOB_PRIORITY_REMOVED = "downloads.job.priority_removed"
    #: Un admin descarta o restaura un par de candidatos a duplicado (M24d S6b). Solo las transiciones reales. Sin
    #: resumen: nunca ids de usuario ni recuentos (D-363.4). El recurso es la pista `low_id:high_id`.
    CATALOG_DUPLICATE_DISMISSED = "catalog.duplicate.dismissed"
    CATALOG_DUPLICATE_UNDISMISSED = "catalog.duplicate.undismissed"
    #: Un admin fusiona dos pistas (M24d S7a). La escribe la ruta con el `merge_id` en el resumen y la exige
    #: `catalog_merge_tracks` (H2). El recurso es la pista absorbida; nunca ids de usuario ni recuentos (D-363.4).
    CATALOG_TRACK_MERGED = "catalog.track.merged"
    #: Un admin deshace un merge de pistas (M24d S7b). El recurso es el `catalog_merge` (`resource_id` = `merge_id`),
    #: porque `catalog_undo_merge` localiza la fila por ahi (0072). Mismo resumen que el merge.
    CATALOG_TRACK_MERGE_UNDONE = "catalog.track.merge_undone"
    #: Un admin fusiona dos artistas (M24d-2). La exige `catalog_merge_artists` (0074) en la misma transaccion: sin
    #: esta fila levanta `P0M20`. El recurso es el artista absorbido; nunca ids de usuario ni recuentos (D-363.4).
    CATALOG_ARTIST_MERGED = "catalog.artist.merged"
    #: Un admin deshace un merge de artistas. La exige `catalog_undo_merge`, y el recurso es el `catalog_merge`
    #: (`resource_id` = `merge_id`), porque la funcion localiza la fila por ahi. Mismo resumen que el merge.
    CATALOG_ARTIST_MERGE_UNDONE = "catalog.artist.merge_undone"
    #: Cierra la reconciliacion tras restaurar (M25 P4-9, ADR-0004 §8.4 paso 8). Actor `system`, sin recurso ni
    #: objetivo, y un resumen de solo recuentos.
    RESTORE_RECONCILED = "restore.reconciled"
    #: Un admin pulsa «Back up now» (M25 P7, D-397). Se escribe ANTES de arrancar la pasada y solo si la pulsacion se
    #: acepta: una negativa no audita. Sin recurso ni resumen: la ruta solo entrega actor y sesion, nunca rutas.
    BACKUP_MANUAL_REQUESTED = "backup.manual.requested"
    #: `melora restore-historical --ignore-tombstones` anula tombstones y deja disabled a las cuentas resucitadas
    #: (M25 P9 S2b, ADR-0004 §8.6). Actor `system`, sin recurso, y un resumen de solo recuentos: ni nombres ni digests.
    RESTORE_TOMBSTONES_OVERRIDDEN = "restore.tombstones_overridden"
    #: `melora journal rebuild-from-db` reconstruyo el diario de seguridad desde su espejo (M25 P9 S4, ADR-0004 §8.7).
    #: Actor `system`, sin recurso, y un resumen de solo recuentos y banderas: ni digests ni seudonimos.
    JOURNAL_REBUILT_FROM_MIRROR = "journal.rebuilt_from_mirror"
    #: `melora journal import-from-backup` importo una exportacion del diario aportada por el operador (M25 P9,
    #: ADR-0004 §8.7, D-403). Actor `system`, sin recurso, y un resumen de solo recuentos y banderas; lleva el
    #: reconocimiento de que los borrados posteriores a la exportacion son incognoscibles.
    JOURNAL_IMPORTED_FROM_BACKUP = "journal.imported_from_backup"
    JOURNAL_IMPORTED_NEW_INSTANCE = "journal.imported_new_instance"
    #: El Owner descarta el aviso de frescura no probada tras restaurar. Se escribe ANTES de retirar el fichero; sin
    #: recurso, y el resumen lleva solo instantes (`raised_at` y, si existe, `backup_mark`).
    BACKUP_RESTORE_NOTICE_DISMISSED = "backup.restore_notice.dismissed"


class AuditOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    DENIED = "denied"
    FAILED = "failed"


class ActorKind(StrEnum):
    USER = "user"
    SYSTEM = "system"


class AuditResourceType(StrEnum):
    """Qué recurso toca una acción, **sin** un miembro para usuarios.

    Un usuario afectado va en `AuditTargetUser`, que es lo que la
    seudonimización conoce. Un recurso «usuario» sería la forma de esconder un
    identificador de usuario en un campo que no seudonimiza (§13.1 regla 3).
    """

    MATCH_RESOLUTION = "match_resolution"
    SESSION = "session"
    SETTING = "setting"
    TRACK = "track"
    ALBUM = "album"
    #: El artista absorbido en `catalog.artist.merged`; `catalog_merge_artists` exige `resource_type = 'artist'`.
    ARTIST = "artist"
    INVITE = "invite"
    #: El id es el UUID del job de adquisición: un id operativo ya en la base, no un dato personal.
    ACQUISITION_JOB = "acquisition_job"
    #: El `merge_id` de un merge del catalogo (M24d S7b): el recurso de `catalog.track.merge_undone`.
    CATALOG_MERGE = "catalog_merge"


class PersonalField(StrEnum):
    """Nombre de un campo personal cuyo *cambio* se registra, nunca su valor."""

    EMAIL = "email"
    USERNAME = "username"
    DISPLAY_NAME = "display_name"
    PASSWORD = "password"
    AVATAR = "avatar"


class MatchChoice(StrEnum):
    """Cómo acabó una pregunta de «Needs your pick».

    Vive aquí y no en `matching/` por lo mismo que `SessionRevokeScope`: el
    módulo de auditoría es dueño de lo que puede entrar en un resumen, y así la
    dependencia va de matching a auditoría y nunca al revés.
    """

    #: El usuario eligió un candidato: se afirmó una identidad en la pool global.
    CONFIRMED = "confirmed"
    #: «Ninguna de éstas»: no se afirmó nada, que es lo que el usuario dijo.
    DISMISSED = "dismissed"
    #: Nadie eligió: el resolvedor llegó a banda Alta y lo asoció solo. Es el
    #: camino más frecuente -- 28 de cada 30 pistas -- y hasta el hallazgo F1
    #: escribía en la pool global **sin dejar ninguna entrada**.
    AUTOMATIC = "automatic"


class RefreshSkipReason(StrEnum):
    """Por qué un refresco de copia de álbum no tocó las posiciones."""

    POSITION_CAP = "position_cap"
    NOT_IMPORTABLE = "not_importable"


class ToolchainUpdateResult(StrEnum):
    """Cómo acabó una pasada del actualizador de yt-dlp que hizo algo o falló."""

    SWITCHED = "switched"
    RETIRED = "retired"
    RETIRED_YANKED = "retired_yanked"
    PYPI_UNREACHABLE = "pypi_unreachable"
    INSTALL_FAILED = "install_failed"
    SMOKE_FAILED = "smoke_failed"


class ImportedCheckpointState(StrEnum):
    """Estado del punto de control al importar el diario. Enum propio y no el de `platform.security_journal`: el
    resumen solo admite enums registrados aqui. Sin el, un N = 0 por punto de control AUSENTE no se distingue de
    «no hubo perdida»."""

    USABLE = "usable"
    ABSENT = "absent"
    UNVERIFIABLE = "unverifiable"


class SessionRevokeScope(StrEnum):
    ONE = "one"
    OTHERS = "others"
    ALL = "all"


class ProvisioningOrigin(StrEnum):
    BOOTSTRAP = "bootstrap"
    CONSOLE = "console"


class CatalogKind(StrEnum):
    """Qué se fusionó."""

    TRACK = "track"
    ARTIST = "artist"


class InvitationRevokeCause(StrEnum):
    """Por qué se revocó una invitación. `MANUAL` (revocación del admin), `ISSUER_LOST_AUTHORITY` (A4)
    y `FAILED_ATTEMPTS` (tope de fallos del código) se usan los tres."""

    MANUAL = "manual"
    ISSUER_LOST_AUTHORITY = "issuer_lost_authority"
    FAILED_ATTEMPTS = "failed_attempts"


class CredentialResetRevokeCause(StrEnum):
    """Por qué se revocó un reset de credencial: tope de fallos del código o cambio de acceso (A3: desactivar,
    cambiar rol o perder `users.manage` el objetivo o el emisor)."""

    FAILED_ATTEMPTS = "failed_attempts"
    ACCESS_CHANGED = "access_changed"


class SummaryKey(StrEnum):
    FIELD = "field"
    CHANGED = "changed"
    BREAK_GLASS = "break_glass"
    ORIGIN = "origin"
    SCOPE = "scope"
    REVOKED_COUNT = "revoked_count"
    AFFECTED_USER_COUNT = "affected_user_count"
    DELETED_COUNT = "deleted_count"
    OLDEST_OCCURRED_AT = "oldest_occurred_at"
    NEWEST_OCCURRED_AT = "newest_occurred_at"
    RETENTION_DAYS_BEFORE = "retention_days_before"
    RETENTION_DAYS_AFTER = "retention_days_after"
    CHOICE = "choice"
    VIDEO_ID = "video_id"
    FROM_VERSION = "from_version"
    TO_VERSION = "to_version"
    RESULT = "result"
    BROWSE_ID = "browse_id"
    TRACKS_CREATED = "tracks_created"
    TRACKS_REUSED = "tracks_reused"
    ADDED_COUNT = "added_count"
    MARKED_COUNT = "marked_count"
    UNMARKED_COUNT = "unmarked_count"
    KEPT_COUNT = "kept_count"
    DUPLICATES_SKIPPED_COUNT = "duplicates_skipped_count"
    REASON = "reason"
    SIGNAL_COUNT = "signal_count"
    SIGNAL_SYNC_COUNT = "signal_sync_count"
    READINESS_COUNT = "readiness_count"
    CACHE_ROW_COUNT = "cache_row_count"
    MIX_COUNT = "mix_count"
    MIX_GENERATION_STATE_COUNT = "mix_generation_state_count"
    RECOMMENDATION_SET_COUNT = "recommendation_set_count"
    LINK_COUNT = "link_count"
    LINK_PENDING_COUNT = "link_pending_count"
    SCROBBLE_OUTBOX_COUNT = "scrobble_outbox_count"
    LOVE_QUEUE_COUNT = "love_queue_count"
    LOVE_SENT_COUNT = "love_sent_count"
    LOVED_ITEM_COUNT = "loved_item_count"
    LOVED_SYNC_COUNT = "loved_sync_count"
    LOVED_CASE_COUNT = "loved_case_count"
    ROLE = "role"
    CAUSE = "cause"
    ROLE_BEFORE = "role_before"
    ROLE_AFTER = "role_after"
    PERMISSIONS_REVOKED_COUNT = "permissions_revoked_count"
    PERMISSIONS_RESTORED_COUNT = "permissions_restored_count"
    PAUSED_FOR_S = "paused_for_s"
    FROM = "from"
    TO = "to"
    JOBS = "jobs"
    REQUESTERS = "requesters"
    #: `merge_id` se llama así **a propósito**: `catalog_merge_tracks` lee `change_summary ->> 'merge_id'` (H2).
    MERGE_ID = "merge_id"
    KIND = "kind"
    ABSORBED_ID = "absorbed_id"
    SURVIVOR_ID = "survivor_id"
    GENERATIONS_REPLAYED = "generations_replayed"
    TOMBSTONES_RESTORED = "tombstones_restored"
    USERS_DISABLED_COUNT = "users_disabled_count"
    STATUSES_REAPPLIED_COUNT = "statuses_reapplied_count"
    ROLES_REAPPLIED_COUNT = "roles_reapplied_count"
    PERMISSION_DIFFS_REAPPLIED_COUNT = "permission_diffs_reapplied_count"
    REAPPLY_SKIPPED_COUNT = "reapply_skipped_count"
    REAPPLY_PROTECTED_OWNER_SKIPPED_COUNT = "reapply_protected_owner_skipped_count"
    EXTERNAL_ACCOUNTS_UNLINKED_COUNT = "external_accounts_unlinked_count"
    CREDENTIALS_MARKED_MUST_CHANGE_COUNT = "credentials_marked_must_change_count"
    ACCOUNTS_RESURRECTED_COUNT = "accounts_resurrected_count"
    OVERRIDE_LINES_COUNT = "override_lines_count"
    LINES_REBUILT_COUNT = "lines_rebuilt_count"
    LAST_GENERATION = "last_generation"
    CHECKPOINT_VERIFIED = "checkpoint_verified"
    CHECKPOINT_ABSENT = "checkpoint_absent"
    CHECKPOINT_GENERATION = "checkpoint_generation"
    LINES_IMPORTED_COUNT = "lines_imported_count"
    MIRROR_CROSS_CHECKED_THROUGH = "mirror_cross_checked_through"
    LINES_BEYOND_MIRROR_COUNT = "lines_beyond_mirror_count"
    FRESHNESS_LOSS_ACCEPTED = "freshness_loss_accepted"
    CHECKPOINT_SET_ASIDE = "checkpoint_set_aside"
    #: Generacion del punto de control SUPERADO (iba por delante de la exportacion). Clave distinta de
    #: `CHECKPOINT_GENERATION` a proposito: esa significa «hasta donde avala», y este ya no avala nada.
    SUPERSEDED_CHECKPOINT_GENERATION = "superseded_checkpoint_generation"
    #: Suelo de registros del diario, de cualquier clase (no cuentas de usuario), que faltan respecto al punto de
    #: control firmado. El punto de control puede ir legitimamente por detras del fichero.
    RECORDS_LOST_FLOOR_COUNT = "records_lost_floor_count"
    CHECKPOINT_RESEEDED = "checkpoint_reseeded"
    #: La resiembra fallo y quedo en disco un punto de control usable que contradice al diario: el arranque se niega.
    #: Distinto de `CHECKPOINT_RESEEDED=False`, que tambien cubre el punto de control ausente (no niega nada).
    CHECKPOINT_CONTRADICTS_JOURNAL = "checkpoint_contradicts_journal"
    #: Estado del punto de control al importar (`ImportedCheckpointState`): da contexto a `records_lost_floor_count`.
    CHECKPOINT_STATE_AT_IMPORT = "checkpoint_state_at_import"
    #: El operador declaro tecleando que la base SI se restauro (`rebuild-from-db --database-was-restored`): los
    #: borrados posteriores al volcado son incognoscibles. Solo existe, siempre `True`, en ese camino.
    DATABASE_DECLARED_RESTORED = "database_declared_restored"
    #: Identificador de la instancia que escribio la copia restaurada (`InstanceId`).
    COPY_INSTANCE_ID = "copy_instance_id"
    #: Instante declarado por el nombre de la copia; no autenticado (el MAC no lo cubre). La frescura la dice
    #: `FRESHNESS_PROVEN`.
    BACKUP_MARK = "backup_mark"
    #: `True` solo si el punto de control de la copia atesta que el diario no es anterior a lo ya firmado.
    FRESHNESS_PROVEN = "freshness_proven"
    #: Instante en que se levanto el aviso de frescura no probada que el Owner descarta.
    RAISED_AT = "raised_at"


_YTDLP_VERSION_PATTERN = re.compile(r"\d{4}\.\d{1,2}\.\d{1,2}")


@dataclass(frozen=True, slots=True)
class YtdlpVersion:
    """Versión de yt-dlp (`AAAA.M.D`): un dato público, no personal. Se valida
    al construirse, como `VideoId`, para no relajar la guarda de cadenas."""

    value: str

    def __post_init__(self) -> None:
        if not isinstance(self.value, str) or not _YTDLP_VERSION_PATTERN.fullmatch(self.value):
            raise ValueError("Una versión de yt-dlp de auditoría debe ser AAAA.M.D.")


_VIDEO_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{11}")


@dataclass(frozen=True, slots=True)
class VideoId:
    """Un identificador de vídeo del proveedor: el único texto que admite un resumen.

    No es un dato personal (es un identificador público del catálogo del
    proveedor) y ADR-0020 §5.2 exige que la entrada diga **qué** `video_id` se
    confirmó o reutilizó. Para no relajar la guarda de «ninguna cadena libre», el
    valor se valida al construirse con la misma forma que el cuerpo de la
    petición (11 caracteres `[A-Za-z0-9_-]`): un email o un nombre no caben.
    """

    value: str

    def __post_init__(self) -> None:
        if not isinstance(self.value, str) or not _VIDEO_ID_PATTERN.fullmatch(self.value):
            # Sin el valor rechazado: el mensaje acaba en los registros.
            raise ValueError("Un video_id de auditoría debe tener 11 caracteres [A-Za-z0-9_-].")


# Mismo patrón que `ALBUM_BROWSE_ID_PATTERN` de `providers/catalog.py`; se repite aquí
# porque auditoría no importa proveedores.
_ALBUM_BROWSE_ID_PATTERN = re.compile(r"MPREb_[A-Za-z0-9_-]{1,32}")


@dataclass(frozen=True, slots=True)
class AlbumBrowseId:
    """Identificador público de álbum de YouTube Music: el único texto, junto con `VideoId`,
    que admite un resumen. Se valida al construirse para no relajar la guarda de cadenas."""

    value: str

    def __post_init__(self) -> None:
        if not isinstance(self.value, str) or not _ALBUM_BROWSE_ID_PATTERN.fullmatch(self.value):
            raise ValueError("Un browse_id de álbum de auditoría debe ser MPREb_ más 1-32 [A-Za-z0-9_-].")


@dataclass(frozen=True, slots=True)
class CatalogRowId:
    """El id de una fila de catálogo (pista, artista) o de un merge: un id operativo, no personal.

    Es un tipo propio, como `VideoId`, para no relajar la guarda que impide colar un UUID cualquiera (por
    ejemplo el de un usuario) en un resumen: un `UUID` pelado sigue rechazado."""

    value: UUID

    def __post_init__(self) -> None:
        if not isinstance(self.value, UUID):
            raise TypeError("Un id de catálogo de auditoría debe ser un UUID.")


# Misma regla que `is_safe_instance_id` de `backup/database_dump.py` (un solo componente de ruta, sin `.` ni `..`);
# se repite porque auditoría no importa `backup`.
_INSTANCE_ID_PATTERN = re.compile(r"(?!\.{1,2}\Z)[A-Za-z0-9._-]+")


@dataclass(frozen=True, slots=True)
class InstanceId:
    """El identificador de una instancia de Melora: un id operativo, no personal.

    Es un tipo propio, como `VideoId`, para no relajar la guarda de cadenas: lo que no tenga la forma de un
    componente de ruta seguro no cabe en un resumen."""

    value: str

    def __post_init__(self) -> None:
        if not isinstance(self.value, str) or not _INSTANCE_ID_PATTERN.fullmatch(self.value):
            # Sin el valor rechazado: el mensaje acaba en los registros.
            raise ValueError("Un id de instancia de auditoría debe ser un componente seguro [A-Za-z0-9._-].")


# Las únicas enumeraciones cuyos miembros pueden ser valor de un resumen.
_ALLOWED_ENUMS: tuple[type[Enum], ...] = (
    Role,
    PersonalField,
    MatchChoice,
    SessionRevokeScope,
    ProvisioningOrigin,
    InvitationRevokeCause,
    CredentialResetRevokeCause,
    ToolchainUpdateResult,
    RefreshSkipReason,
    ImportedCheckpointState,
    LastFmPendingOutcome,
    CatalogKind,
)

SummaryValue = Union[bool, int, datetime, Enum, VideoId, AlbumBrowseId, YtdlpVersion, CatalogRowId, InstanceId]


def _check_summary_fact(key: object, value: object) -> None:
    if not isinstance(key, SummaryKey):
        raise TypeError(
            f"La clave de un resumen de auditoría debe ser un SummaryKey, no {type(key).__name__}."
        )
    if isinstance(value, (bool, int)):
        return
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise TypeError("Un instante de auditoría debe llevar zona horaria.")
        return
    if isinstance(value, (_ALLOWED_ENUMS, VideoId, AlbumBrowseId, YtdlpVersion, CatalogRowId, InstanceId)):
        return
    # Solo el tipo, nunca el valor: el mensaje acaba en los registros y el valor
    # rechazado puede ser justo lo que no debía estar ahí.
    raise TypeError(
        f"El valor de `{key.value}` en un resumen de auditoría no puede ser "
        f"{type(value).__name__}: solo bool, int, datetime o una enumeración "
        "cerrada. Los campos personales se registran con personal_field_changed()."
    )


def _json_value(value: SummaryValue) -> object:
    if isinstance(value, CatalogRowId):
        return str(value.value)
    if isinstance(value, (VideoId, AlbumBrowseId, YtdlpVersion, InstanceId)):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    return value


@dataclass(frozen=True, slots=True)
class ChangeSummary:
    """`change_summary` de §13.1: estructurado, solo hechos.

    Se construye con los métodos de clase. El constructor directo valida lo
    mismo, así que `ChangeSummary(facts=(("email", "a@b.c"),))` también falla;
    pero la forma prevista son los métodos, que además dicen qué se registra.
    """

    facts: tuple[tuple[SummaryKey, SummaryValue], ...]

    def __post_init__(self) -> None:
        for key, value in self.facts:
            _check_summary_fact(key, value)

    def as_json(self) -> dict[str, object]:
        return {key.value: _json_value(value) for key, value in self.facts}

    @classmethod
    def empty(cls) -> ChangeSummary:
        return cls(facts=())

    @classmethod
    def personal_field_changed(cls, field: PersonalField) -> ChangeSummary:
        """`{"field": "email", "changed": true}`: el hecho, nunca el valor."""
        return cls(facts=((SummaryKey.FIELD, field), (SummaryKey.CHANGED, True)))

    @classmethod
    def role_changed(cls, before: Role, after: Role) -> ChangeSummary:
        return cls(facts=((SummaryKey.ROLE_BEFORE, before), (SummaryKey.ROLE_AFTER, after)))

    @classmethod
    def invitation_role(cls, role: Role) -> ChangeSummary:
        """`{"role": "listener"}`: el rol que ofrece la invitación, nunca el código."""
        return cls(facts=((SummaryKey.ROLE, role),))

    @classmethod
    def invitation_revoked(cls, role: Role, cause: InvitationRevokeCause) -> ChangeSummary:
        """`{"role": "listener", "cause": "manual"}`: qué ofrecía y por qué se retiró."""
        return cls(facts=((SummaryKey.ROLE, role), (SummaryKey.CAUSE, cause)))

    @classmethod
    def credential_reset_revoked(cls, cause: CredentialResetRevokeCause) -> ChangeSummary:
        """`{"cause": "failed_attempts"}`: por qué se retiró el reset."""
        return cls(facts=((SummaryKey.CAUSE, cause),))

    @classmethod
    def permissions_changed(cls, revoked_count: int, restored_count: int) -> ChangeSummary:
        """Cuántos permisos se retiraron y cuántos se devolvieron; los nombres van al diario, no aquí."""
        return cls(
            facts=(
                (SummaryKey.PERMISSIONS_REVOKED_COUNT, revoked_count),
                (SummaryKey.PERMISSIONS_RESTORED_COUNT, restored_count),
            )
        )

    @classmethod
    def queue_resumed(cls, paused_for_s: int) -> ChangeSummary:
        """`{"paused_for_s": 312}`: cuánto estuvo en pausa la cola, en segundos enteros."""
        return cls(facts=((SummaryKey.PAUSED_FOR_S, paused_for_s),))

    @classmethod
    def max_parallel_jobs_changed(cls, before: int, after: int) -> ChangeSummary:
        """`{"from": 2, "to": 3}`: el tope de descargas simultáneas antes y después."""
        return cls(facts=((SummaryKey.FROM, before), (SummaryKey.TO, after)))

    @classmethod
    def failed_jobs_retried(cls, jobs: int, requesters: int) -> ChangeSummary:
        """`{"jobs": 4, "requesters": 2}`: cuántos jobs se reintentaron y cuántas solicitudes no canceladas se movieron (filas, §6.3.1 Decisión 5); sólo conteos."""
        return cls(facts=((SummaryKey.JOBS, jobs), (SummaryKey.REQUESTERS, requesters)))

    @classmethod
    def catalog_merged(cls, merge_id: UUID, kind: CatalogKind, absorbed_id: UUID, survivor_id: UUID) -> ChangeSummary:
        """`{"merge_id", "kind", "absorbed_id", "survivor_id"}`: solo esas cuatro claves (D-363.4). La clave
        `merge_id` es la que `catalog_merge_tracks` compara: renombrarla la convierte en un `P0M20`."""
        return cls(
            facts=(
                (SummaryKey.MERGE_ID, CatalogRowId(merge_id)),
                (SummaryKey.KIND, kind),
                (SummaryKey.ABSORBED_ID, CatalogRowId(absorbed_id)),
                (SummaryKey.SURVIVOR_ID, CatalogRowId(survivor_id)),
            )
        )

    @classmethod
    def restore_reconciled(
        cls,
        generations_replayed: int,
        tombstones_restored: int,
        users_disabled: int,
        statuses_reapplied: int,
        roles_reapplied: int,
        permission_diffs_reapplied: int,
        reapply_skipped: int,
        reapply_protected_owner_skipped: int,
        external_accounts_unlinked: int,
        credentials_marked_must_change: int,
    ) -> ChangeSummary:
        """Recuentos de la reconciliacion tras restaurar: cuantas generaciones, tombstones, identidades y cambios
        de estado, rol y permisos reaplicados (y omitidos), nunca cuales ni de quien.

        `reapply_skipped` cuenta omisiones porque el sujeto no esta en la base o fue resucitado;
        `reapply_protected_owner_skipped` cuenta las que se omitieron por DECISION (retencion del Owner contra el
        diario). Van separados porque la segunda es la unica huella persistente de esa retencion."""
        return cls(
            facts=(
                (SummaryKey.GENERATIONS_REPLAYED, generations_replayed),
                (SummaryKey.TOMBSTONES_RESTORED, tombstones_restored),
                (SummaryKey.USERS_DISABLED_COUNT, users_disabled),
                (SummaryKey.STATUSES_REAPPLIED_COUNT, statuses_reapplied),
                (SummaryKey.ROLES_REAPPLIED_COUNT, roles_reapplied),
                (SummaryKey.PERMISSION_DIFFS_REAPPLIED_COUNT, permission_diffs_reapplied),
                (SummaryKey.REAPPLY_SKIPPED_COUNT, reapply_skipped),
                (SummaryKey.REAPPLY_PROTECTED_OWNER_SKIPPED_COUNT, reapply_protected_owner_skipped),
                (SummaryKey.EXTERNAL_ACCOUNTS_UNLINKED_COUNT, external_accounts_unlinked),
                (SummaryKey.CREDENTIALS_MARKED_MUST_CHANGE_COUNT, credentials_marked_must_change),
            )
        )

    @classmethod
    def tombstones_overridden(cls, accounts_resurrected: int, override_lines: int) -> ChangeSummary:
        """Cuentas resucitadas y lineas `tombstones_overridden` anexadas al diario. Son numeros distintos: el diario
        lleva una linea por version de clave, no una por cuenta. Nunca cuales cuentas ni sus digests."""
        return cls(
            facts=(
                (SummaryKey.ACCOUNTS_RESURRECTED_COUNT, accounts_resurrected),
                (SummaryKey.OVERRIDE_LINES_COUNT, override_lines),
            )
        )

    @classmethod
    def journal_rebuilt(
        cls,
        lines_rebuilt: int,
        last_generation: int,
        checkpoint_verified: bool,
        checkpoint_absent: bool,
        checkpoint_generation: int | None = None,
        *,
        database_declared_restored: bool = False,
        records_lost: int = 0,
        checkpoint_set_aside: bool = False,
        checkpoint_reseeded: bool = True,
        checkpoint_state: ImportedCheckpointState | None = None,
        checkpoint_left_contradicting: bool = False,
    ) -> ChangeSummary:
        """Lineas y generacion reconstruidas, y que paso con el punto de control. Ausente e inverificable son cosas
        distintas: `verified=False, absent=True` es ausente; `verified=False, absent=False`, inverificable.
        `checkpoint_generation` es hasta donde avala el punto de control (un entero: el resumen no admite texto);
        si es menor que `last_generation`, lo posterior no esta atestiguado. Solo se registra cuando hubo contraste.

        `database_declared_restored` (la declaracion inversa, D-403) hace auditable que el operador declaro que la base
        se restauro: registra la declaracion, `records_lost_floor_count` (N, un SUELO de registros de cualquier clase;
        0 no prueba que no hubiera perdida) y `checkpoint_state_at_import` (el mismo hecho y la misma clave que su
        orden hermana `journal_imported`; obligatorio con la declaracion). Con `checkpoint_set_aside`,
        `checkpoint_generation` es la del punto de control SUPERADO y se registra bajo
        `superseded_checkpoint_generation`, nunca bajo `checkpoint_generation`: ya no avala nada y el apunte no puede
        leerse como «avalado hasta N». Sin la declaracion el apunte es el de siempre, y pasar cualquiera de estos
        hechos es un error de programacion."""
        if not database_declared_restored and (
            records_lost != 0
            or checkpoint_set_aside
            or not checkpoint_reseeded
            or checkpoint_state is not None
            or checkpoint_left_contradicting
        ):
            raise ValueError("los hechos de la declaracion inversa solo tienen sentido con database_declared_restored")
        if database_declared_restored:
            if checkpoint_state is None:
                raise ValueError("la declaracion inversa registra el estado del punto de control")
            if records_lost < 0 or (records_lost > 0) != checkpoint_set_aside:
                raise ValueError("la perdida y el apartado del punto de control no pueden discrepar")
            if not checkpoint_set_aside and not checkpoint_reseeded:
                raise ValueError("checkpoint_reseeded solo tiene sentido si se aparto el punto de control")
            if checkpoint_left_contradicting and checkpoint_reseeded:
                raise ValueError("un punto de control resembrado no puede contradecir al diario")
            if checkpoint_left_contradicting and checkpoint_absent:
                raise ValueError("un punto de control que contradice al diario esta presente: no puede constar como ausente")
            if checkpoint_set_aside and checkpoint_reseeded and checkpoint_absent:
                raise ValueError("un punto de control resembrado esta presente: no puede constar como ausente")
            if (checkpoint_state is ImportedCheckpointState.USABLE) != (checkpoint_generation is not None):
                raise ValueError("el punto de control es usable si y solo si hay generacion que registrar")
            if checkpoint_set_aside and checkpoint_verified:
                raise ValueError("un punto de control apartado no avala nada: no puede constar como verificado")
        facts: tuple[tuple[SummaryKey, int | bool | ImportedCheckpointState], ...] = (
            (SummaryKey.LINES_REBUILT_COUNT, lines_rebuilt),
            (SummaryKey.LAST_GENERATION, last_generation),
            (SummaryKey.CHECKPOINT_VERIFIED, checkpoint_verified),
            (SummaryKey.CHECKPOINT_ABSENT, checkpoint_absent),
        )
        if checkpoint_generation is not None:
            key = SummaryKey.SUPERSEDED_CHECKPOINT_GENERATION if checkpoint_set_aside else SummaryKey.CHECKPOINT_GENERATION
            facts += ((key, checkpoint_generation),)
        if database_declared_restored:
            assert checkpoint_state is not None  # la guarda de arriba ya rechazo el caso contrario
            facts += (
                (SummaryKey.DATABASE_DECLARED_RESTORED, True),
                (SummaryKey.RECORDS_LOST_FLOOR_COUNT, records_lost),
                (SummaryKey.CHECKPOINT_STATE_AT_IMPORT, checkpoint_state),
            )
            if checkpoint_set_aside:
                facts += (
                    (SummaryKey.CHECKPOINT_SET_ASIDE, True),
                    (SummaryKey.CHECKPOINT_RESEEDED, checkpoint_reseeded),
                    (SummaryKey.CHECKPOINT_CONTRADICTS_JOURNAL, checkpoint_left_contradicting),
                )
        return cls(facts=facts)

    @classmethod
    def journal_imported(
        cls,
        lines_imported: int,
        last_generation: int,
        mirror_cross_checked_through: int,
        lines_beyond_mirror: int,
        checkpoint_generation: int | None = None,
        checkpoint_set_aside: bool = False,
        records_lost: int = 0,
        checkpoint_reseeded: bool = True,
        checkpoint_state: ImportedCheckpointState | None = None,
        checkpoint_left_contradicting: bool = False,
    ) -> ChangeSummary:
        """Lineas y generacion importadas, hasta donde se cruzo con el espejo y cuantas lineas quedan por encima (sin
        fila del espejo con la que contrastarlas). `freshness_loss_accepted` es siempre `True`: la orden no importa sin
        la bandera, y dejarlo escrito es lo que hace auditable que el operador reconocio que la frescura no se prueba.

        Si `checkpoint_set_aside` es `True`, `checkpoint_generation` es la del punto de control SUPERADO y ya no avala
        nada: se registra bajo `superseded_checkpoint_generation` (nunca bajo `checkpoint_generation`, para que un
        apunte no pueda leerse como «avalado hasta N»), junto con `checkpoint_set_aside`, `records_lost_floor_count`
        (un SUELO, de registros de cualquier clase) y `checkpoint_reseeded`. Esos tres hechos solo existen en ese caso;
        fuera de el, pasar valores que lo contradigan es un error de programacion.

        `checkpoint_state`, si se pasa, se registra siempre (la orden lo pasa siempre): `records_lost_floor_count = 0`
        con el punto de control AUSENTE o INVERIFICABLE no prueba que no hubiera perdida. Opcional solo para no
        cambiar los apuntes de quien no lo pasa."""
        if not checkpoint_set_aside and (records_lost != 0 or not checkpoint_reseeded):
            raise ValueError("records_lost y checkpoint_reseeded solo tienen sentido si se aparto el punto de control")
        if checkpoint_left_contradicting and (not checkpoint_set_aside or checkpoint_reseeded):
            raise ValueError("un punto de control contradictorio exige apartado y resiembra fallida")
        if checkpoint_set_aside and checkpoint_generation is None:
            # Solo se aparta un punto de control USABLE, asi que su generacion existe siempre. Sin esto, el estado
            # incoherente se podria construir y el apunte diria «se aparto» sin decir QUE se aparto, en silencio.
            raise ValueError("un punto de control apartado tiene generacion: no se puede apartar lo que no era usable")
        facts: tuple[tuple[SummaryKey, int | bool | ImportedCheckpointState], ...] = (
            (SummaryKey.LINES_IMPORTED_COUNT, lines_imported),
            (SummaryKey.LAST_GENERATION, last_generation),
            (SummaryKey.MIRROR_CROSS_CHECKED_THROUGH, mirror_cross_checked_through),
            (SummaryKey.LINES_BEYOND_MIRROR_COUNT, lines_beyond_mirror),
            (SummaryKey.FRESHNESS_LOSS_ACCEPTED, True),
        )
        if checkpoint_set_aside:
            assert checkpoint_generation is not None  # la guarda de arriba ya rechazo el caso contrario
            facts += (
                (SummaryKey.SUPERSEDED_CHECKPOINT_GENERATION, checkpoint_generation),
                (SummaryKey.CHECKPOINT_SET_ASIDE, True),
                (SummaryKey.RECORDS_LOST_FLOOR_COUNT, records_lost),
                (SummaryKey.CHECKPOINT_RESEEDED, checkpoint_reseeded),
                (SummaryKey.CHECKPOINT_CONTRADICTS_JOURNAL, checkpoint_left_contradicting),
            )
        elif checkpoint_generation is not None:
            facts += ((SummaryKey.CHECKPOINT_GENERATION, checkpoint_generation),)
        if checkpoint_state is not None:
            facts += ((SummaryKey.CHECKPOINT_STATE_AT_IMPORT, checkpoint_state),)
        return cls(facts=facts)

    @classmethod
    def journal_imported_new_instance(
        cls,
        copy_instance_id: InstanceId,
        backup_mark: datetime | None,
        lines_imported: int,
        last_generation: int,
        checkpoint_state: ImportedCheckpointState,
        freshness_proven: bool,
    ) -> ChangeSummary:
        """Importacion automatica del diario de una copia en un destino nuevo (sin ceremonia ni bandera de perdida).

        `backup_mark` es `None` si el nombre de la copia no es una marca canonica: entonces el hecho se omite en vez de
        inventar una fecha. `freshness_proven` dice si el punto de control de la copia atesta la frescura; si es
        `False`, que no haya perdida medida no prueba que no la hubiera."""
        facts: tuple[tuple[SummaryKey, SummaryValue], ...] = (
            (SummaryKey.COPY_INSTANCE_ID, copy_instance_id),
            (SummaryKey.LINES_IMPORTED_COUNT, lines_imported),
            (SummaryKey.LAST_GENERATION, last_generation),
            (SummaryKey.CHECKPOINT_STATE_AT_IMPORT, checkpoint_state),
            (SummaryKey.FRESHNESS_PROVEN, freshness_proven),
        )
        if backup_mark is not None:
            facts += ((SummaryKey.BACKUP_MARK, backup_mark),)
        return cls(facts=facts)

    @classmethod
    def restore_notice_dismissed(cls, raised_at: datetime, backup_mark: datetime | None) -> ChangeSummary:
        """Descarte del aviso de frescura no probada: cuando se levanto y, si la copia lo declaraba, su marca."""
        facts: tuple[tuple[SummaryKey, SummaryValue], ...] = ((SummaryKey.RAISED_AT, raised_at),)
        if backup_mark is not None:
            facts += ((SummaryKey.BACKUP_MARK, backup_mark),)
        return cls(facts=facts)

    @classmethod
    def user_created(cls, origin: ProvisioningOrigin) -> ChangeSummary:
        return cls(facts=((SummaryKey.ORIGIN, origin),))

    @classmethod
    def sessions_revoked(cls, scope: SessionRevokeScope, revoked_count: int) -> ChangeSummary:
        return cls(
            facts=((SummaryKey.SCOPE, scope), (SummaryKey.REVOKED_COUNT, revoked_count))
        )

    @classmethod
    def match_chosen(cls, choice: MatchChoice) -> ChangeSummary:
        """`{"choice": "confirmed"}`, `"dismissed"` o `"automatic"`.

        **Sin el `video_id`**, y no es un olvido: `_check_summary_fact` no admite
        cadenas libres, que es la guarda que impide colar datos personales en un
        resumen. Relajarla para este caso la relaja para todos.

        El docstring anterior justificaba la omisión diciendo que «el expediente
        guarda el candidato elegido». **No lo guardaba** -- hallazgo F3 de la
        auditoría de M12 --: guardaba todos los candidatos, y en una elección
        manual nada decía cuál eligió la persona. Lo arregla la columna
        `match_resolution.chosen_video_id` de la migración `0015`, escrita en la
        misma transacción que la elección y actualizable solo en esa columna.
        Ahora la afirmación es cierta: la entrada apunta al expediente por
        `resource_id`, y el expediente dice cuál fue.
        """
        return cls(facts=((SummaryKey.CHOICE, choice),))

    @classmethod
    def search_result(cls, video_id: VideoId) -> ChangeSummary:
        """`{"video_id": "dQw4w9WgXcQ"}`: el vídeo del clic, para las dos acciones
        de ADR-0020 §5.2 (la diferencia entre ellas la lleva `action`)."""
        return cls(facts=((SummaryKey.VIDEO_ID, video_id),))

    @classmethod
    def album_import_created(
        cls, browse_id: AlbumBrowseId, tracks_created: int, tracks_reused: int
    ) -> ChangeSummary:
        """El `browse_id` importado y cuántas pistas se crearon o se reutilizaron."""
        return cls(
            facts=(
                (SummaryKey.BROWSE_ID, browse_id),
                (SummaryKey.TRACKS_CREATED, tracks_created),
                (SummaryKey.TRACKS_REUSED, tracks_reused),
            )
        )

    @classmethod
    def album_import_refreshed(
        cls,
        browse_id: AlbumBrowseId,
        *,
        added: int,
        marked: int,
        unmarked: int,
        kept: int,
        duplicates_skipped: int,
    ) -> ChangeSummary:
        """Qué hizo la mezcla de un refresco: contadores, nunca títulos."""
        return cls(
            facts=(
                (SummaryKey.BROWSE_ID, browse_id),
                (SummaryKey.ADDED_COUNT, added),
                (SummaryKey.MARKED_COUNT, marked),
                (SummaryKey.UNMARKED_COUNT, unmarked),
                (SummaryKey.KEPT_COUNT, kept),
                (SummaryKey.DUPLICATES_SKIPPED_COUNT, duplicates_skipped),
            )
        )

    @classmethod
    def album_import_refresh_skipped(
        cls, browse_id: AlbumBrowseId, reason: RefreshSkipReason
    ) -> ChangeSummary:
        return cls(facts=((SummaryKey.BROWSE_ID, browse_id), (SummaryKey.REASON, reason)))

    @classmethod
    def lastfm_link_failed(cls, outcome: LastFmPendingOutcome) -> ChangeSummary:
        """El motivo del fallo (enumeración cerrada), nunca el nombre de la cuenta de Last.fm."""
        return cls(facts=((SummaryKey.REASON, outcome),))

    @classmethod
    def lastfm_data_purged(
        cls,
        *,
        signals: int,
        signal_syncs: int,
        readiness: int,
        cache_rows: int,
        mixes: int,
        generation_states: int,
        recommendation_sets: int,
        links: int,
        link_pendings: int,
        scrobble_outbox: int,
        love_queue: int,
        love_sent: int,
        loved_items: int,
        loved_syncs: int,
        loved_cases: int,
        affected_users: int,
    ) -> ChangeSummary:
        """Recuentos de `melora lastfm purge-data`: cuántas filas, nunca de quién."""
        return cls(
            facts=(
                (SummaryKey.SIGNAL_COUNT, signals),
                (SummaryKey.SIGNAL_SYNC_COUNT, signal_syncs),
                (SummaryKey.READINESS_COUNT, readiness),
                (SummaryKey.CACHE_ROW_COUNT, cache_rows),
                (SummaryKey.MIX_COUNT, mixes),
                (SummaryKey.MIX_GENERATION_STATE_COUNT, generation_states),
                (SummaryKey.RECOMMENDATION_SET_COUNT, recommendation_sets),
                (SummaryKey.LINK_COUNT, links),
                (SummaryKey.LINK_PENDING_COUNT, link_pendings),
                (SummaryKey.SCROBBLE_OUTBOX_COUNT, scrobble_outbox),
                (SummaryKey.LOVE_QUEUE_COUNT, love_queue),
                (SummaryKey.LOVE_SENT_COUNT, love_sent),
                (SummaryKey.LOVED_ITEM_COUNT, loved_items),
                (SummaryKey.LOVED_SYNC_COUNT, loved_syncs),
                (SummaryKey.LOVED_CASE_COUNT, loved_cases),
                (SummaryKey.AFFECTED_USER_COUNT, affected_users),
            )
        )

    @classmethod
    def toolchain_update(
        cls,
        from_version: YtdlpVersion,
        to_version: YtdlpVersion | None,
        result: ToolchainUpdateResult,
    ) -> ChangeSummary:
        """Versión de partida, candidata (ausente si PyPI no respondió) y resultado."""
        facts: list[tuple[SummaryKey, SummaryValue]] = [(SummaryKey.FROM_VERSION, from_version)]
        if to_version is not None:
            facts.append((SummaryKey.TO_VERSION, to_version))
        facts.append((SummaryKey.RESULT, result))
        return cls(facts=tuple(facts))

    @classmethod
    def owner_break_glass(cls, revoked_count: int) -> ChangeSummary:
        """La marca `break_glass: true` es lo que distingue este cambio de contraseña
        de uno ordinario: sin ella, `field=password` + `changed=true` sería
        indistinguible de lo que un usuario hace con su propia cuenta.
        """
        return cls(
            facts=(
                (SummaryKey.FIELD, PersonalField.PASSWORD),
                (SummaryKey.CHANGED, True),
                (SummaryKey.BREAK_GLASS, True),
                (SummaryKey.REVOKED_COUNT, revoked_count),
            )
        )

    @classmethod
    def affected_users(cls, count: int) -> ChangeSummary:
        """§13.1 regla 3: una acción sobre varios usuarios dice cuántos, no quiénes."""
        return cls(facts=((SummaryKey.AFFECTED_USER_COUNT, count),))

    @classmethod
    def retention_days_changed(cls, before: int, after: int) -> ChangeSummary:
        """Un ajuste de instancia, no un dato personal: se registra el valor, no
        solo el hecho. Es lo que permite reconstruir quién acortó la retención y
        desde cuánto.
        """
        return cls(
            facts=(
                (SummaryKey.RETENTION_DAYS_BEFORE, before),
                (SummaryKey.RETENTION_DAYS_AFTER, after),
            )
        )

    @classmethod
    def purge(cls, deleted_count: int, oldest: datetime, newest: datetime) -> ChangeSummary:
        return cls(
            facts=(
                (SummaryKey.DELETED_COUNT, deleted_count),
                (SummaryKey.OLDEST_OCCURRED_AT, oldest),
                (SummaryKey.NEWEST_OCCURRED_AT, newest),
            )
        )


@dataclass(frozen=True, slots=True)
class AuditActor:
    """El grupo «Actor» de §13.1."""

    kind: ActorKind
    user_id: UUID | None = None
    display_name: str | None = None
    session_id: UUID | None = None
    role: Role | None = None

    def __post_init__(self) -> None:
        if self.kind is ActorKind.SYSTEM:
            if any((self.user_id, self.display_name, self.session_id, self.role)):
                raise ValueError("Un actor `system` no lleva identidad de usuario.")
        elif self.user_id is None:
            raise ValueError("Un actor `user` necesita `user_id`.")

    @classmethod
    def system(cls) -> AuditActor:
        return cls(kind=ActorKind.SYSTEM)

    @classmethod
    def user(
        cls, *, user_id: UUID, display_name: str, role: Role, session_id: UUID | None = None
    ) -> AuditActor:
        return cls(
            kind=ActorKind.USER,
            user_id=user_id,
            display_name=display_name,
            session_id=session_id,
            role=role,
        )


@dataclass(frozen=True, slots=True)
class AuditTargetUser:
    """El grupo «Objetivo usuario» de §13.1."""

    user_id: UUID
    display_name: str
    role: Role


@dataclass(frozen=True, slots=True)
class AuditResource:
    """`resource_type` y `resource_id` de §13.1. El id es opcional: una acción
    sobre un conjunto de recursos (todas las sesiones de alguien) no tiene uno.
    Una sesión se identifica por `UUID`; un ajuste de instancia, por su nombre
    estable (`audit.retention_days`), que no es un dato personal.
    """

    type: AuditResourceType
    id: UUID | str | None = None


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """Una entrada lista para escribir. Valida lo que puede validar sin base."""

    action: AuditAction
    outcome: AuditOutcome
    actor: AuditActor
    change_summary: ChangeSummary
    resource: AuditResource | None = None
    target_user: AuditTargetUser | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.reason is None:
            return
        if not self.reason.strip():
            raise ValueError("`reason` en blanco: pasa None si no hay motivo.")
        if len(self.reason) > REASON_MAX_LENGTH:
            raise ValueError(f"`reason` supera los {REASON_MAX_LENGTH} caracteres.")
