"""El *break-glass* del Owner (D-101, ADR-0006 "Recuperación de acceso sin email").

Restablece la contraseña del Owner activo desde la consola del servidor. Existe
porque los otros dos flujos de recuperación de D-88 se apoyan en alguien con
más autoridad que el afectado, y sobre el Owner no hay nadie.

## Qué lo hace un *break-glass* y no un endpoint

- Lo ejecuta el operador **en el host**, con acceso al servidor y a la base:
  usa el rol `melora_owner`, igual que `create_user` y `delete_user`. No
  depende de una sesión ni de que la API esté en marcha.
- **No hay ninguna ruta HTTP** para él, ni siquiera deshabilitada (ADR-0011
  §413): una prueba de arquitectura lo vigila.
- No contradice D-06: el `.env` sigue sin poder resetear al Owner. Esto es una
  acción de operador separada, explícita y con rastro.

## Qué significa "de un solo uso"

No puede significar "una vez en la vida de la instancia": el Owner puede perder
el acceso dos veces. Tampoco puede ser un reset libre y repetible, ni uno cuya
segunda ejecución sea un no-op silencioso.

El derecho se consume **al tener éxito, no al intentarlo**: un break-glass está
*sin consumir* hasta que el Owner inicia sesión con la contraseña que fijó. Es
lo que dice la práctica establecida de acceso de emergencia: es temporal, y la
credencial se da por comprometida en cuanto se usa. Las reglas:

- Mientras no esté consumido, ejecutar break-glass otra vez **se permite y
  funciona al instante**. Es el caso del operador que teclea mal la contraseña
  nueva igual en los dos avisos: no debe dejar al Owner fuera un día entero en
  la herramienta cuyo único fin es volver a entrar.
- Cuando el Owner inicia sesión, ese break-glass queda **consumido** y otro
  queda sujeto a `BREAK_GLASS_COOLDOWN` (24 h) **contadas desde ese inicio de
  sesión**. Dentro de la ventana, la ejecución se **niega con un error (código
  2) que dice cuándo vuelve a estar disponible**; pasada, funciona de nuevo.
- Resultado: reintentos ilimitados mientras el Owner está fuera, y como mucho
  un reset *efectivo* cada 24 h. Cada ejecución, consumida o no, deja su
  entrada de auditoría.

**Cómo se observa "el Owner inició sesión", y por qué esa fuente.** Se deriva de
hechos que ya se registran, sin tabla ni columna nuevas que puedan
desincronizarse (el mismo espíritu del testigo de auditoría anterior):

- *Cuándo se ejecutó*: la última entrada `owner.break_glass` cuyo objetivo es el
  Owner actual (`audit_event`).
- *Si se consumió y cuándo*: la primera fila de `session` del Owner con
  `created_at` posterior. `LoginService._issue_session` es el **único** lugar
  que inserta en `session`, y solo se llega tras verificar la contraseña de un
  usuario activo; un intento fallido no crea fila. Como este comando revoca
  todas las sesiones del Owner, cualquier sesión posterior solo puede venir de
  un login con la contraseña nueva. Una sesión de otro usuario no cuenta: el
  filtro es el `user_id` del Owner. Si algún día otro camino crea sesiones sin
  contraseña (SSO, invitaciones), esta derivación hay que revisarla.
- **Los dos instantes salen del mismo reloj, el de la base**, y eso es una
  condición de la derivación, no un detalle: el ancla la sella el disparador de
  `audit_event` y `created_at` lo sella el `INSERT` de `login.py` con `now()`.
  Mientras `created_at` lo escribía el proceso api, un desfase de relojes
  ordinario rompía esto por los dos lados -- api atrasado: el consumo no se veía
  nunca y el tope de 24 h no se activaba; api adelantado: una sesión **anterior**
  al reset (revocada pero no borrada, ver `_REVOKE_SESSIONS_SQL`) podía contar
  como consumo y dejar al Owner fuera un día entero, justo lo que el párrafo de
  abajo promete no hacer. Lo encontraron los dos gates de M5b. Si alguien mueve
  `created_at` de vuelta al reloj de Python, esto vuelve a romperse.
- Se descartó una entrada de auditoría de login (no existe: auditar cada login
  es otra decisión, y escribirla exigiría tocar el camino caliente del login) y
  un contador en `app_user` (estado nuevo que `melora_app` tendría que
  escribir: ensancharía privilegios).
- Sobrevive a un reinicio (todo está en la base). Dos ejecuciones simultáneas
  siguen serializándose con el `FOR UPDATE` sobre la fila del Owner; un login en
  curso inserta una `session` con FK a esa fila, así que espera al candado o lo
  precede, sin que nadie vea estados a medias.
- Quien no tiene acceso al host no puede reabrir la ventana: eso exigiría
  borrar auditoría (la base lo impide) o sesiones, y a ese atacante ya le basta
  la base para hacer cualquier cosa.
- **Retención de auditoría**: la entrada `owner.break_glass` es el ancla. Si se
  purgara antes de que acabe la ventana, el último break-glass "desaparecería" y
  el tope de 24 h se perdería (se permitiría otro). No puede ocurrir: la
  retención mínima es de 180 días (`ck_audit_retention_setting_minimum`, D-103),
  muy por encima de 24 h. Las filas de `session` no se purgan.

**Re-sellado: ahora hay estado, pero sólo informa.** La práctica pide además que
la credencial se trate como comprometida tras usarse: el reset deja la cuenta en
`credential_state = 'must_change'` (D-105) y el login lo devuelve en
`user.credential_state`. El servidor **no restringe ninguna operación** por ello
(decisión del owner: el cliente aún no tiene la pantalla de cambio forzoso, y
restringir lo dejaría fuera de su instancia). Cambiar la contraseña por cualquier
camino devuelve la cuenta a `'ok'`. El comando sigue avisando al operador.

Lo que **no** protege: a un atacante con acceso a la base de datos, que ya
puede hacer cualquier cosa sin pasar por aquí. La ventana limita el uso
legítimo y lo hace visible; no es una barrera de seguridad frente al operador.

## Auditoría estricta

Usa `record`, no `best_effort_audit`: un reset del Owner sin rastro es justo lo
que esto no debe poder ser (`audit/store.py`). Si la entrada no se puede
escribir, la transacción entera se deshace y la contraseña no cambia.

## Qué no hace

- No lee ni imprime el hash antiguo, ni devuelve la contraseña nueva.
- Un error de SQLAlchemy lleva los parámetros de la sentencia (el hash nuevo,
  en el `UPDATE`), así que nunca se propaga tal cual: se traduce a un
  `BreakGlassError` que solo dice la clase del fallo.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import Row, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    AuditTargetUser,
    ChangeSummary,
)
from melora.audit.store import record
from melora.identity.passwords import (
    Argon2PasswordHasher,
    load_password_hashing_settings,
    validate_password_policy,
)
from melora.identity.permissions import Role
from melora.identity.subject_digest_backfill import fill_subject_digest
from melora.platform.config import Settings, load_handshake_settings, security_journal_directory
from melora.platform.keyring import Keyring
from melora.platform.errors import WeakPasswordError
from melora.platform.security_journal.writer import flush, journal_path, stage

logger = logging.getLogger(__name__)

BREAK_GLASS_COOLDOWN = timedelta(hours=24)

_REVOKE_REASON = "break_glass"
_SECONDS_PER_HOUR = 3600


class BreakGlassError(Exception):
    """Un break-glass que no se puede hacer, con un motivo para una persona.

    Nunca lleva la contraseña ni un hash en el mensaje: acaba en el terminal.
    """


@dataclass(frozen=True, slots=True)
class OwnerAccount:
    """El Owner activo, lo bastante para que el operador sepa a quién va a tocar."""

    user_id: uuid.UUID
    username: str


@dataclass(frozen=True, slots=True)
class BreakGlassResult:
    """El resultado de un reset. Nunca lleva la contraseña ni el hash."""

    revoked_sessions: int


@dataclass(frozen=True, slots=True)
class NewOwnerPassword:
    """La contraseña nueva, con `repr=False` por el mismo motivo que `NewUser`."""

    value: str = field(repr=False)


# `FOR UPDATE`: dos break-glass simultáneos se serializan aquí, de modo que el
# segundo ve el rastro del primero cuando comprueba si está consumido.
_SELECT_ACTIVE_OWNER_SQL = text(
    "SELECT id, username, display_name FROM app_user "
    "WHERE role = 'owner' AND status = 'active' FOR UPDATE"
)

# `consumed_at` es NULL mientras el Owner no haya iniciado sesión desde el último
# break-glass; si nunca hubo uno (`last_at` NULL) tampoco hay nada consumido.
_SELECT_BREAK_GLASS_CONSUMPTION_SQL = text(
    "WITH last_run AS ("
    "SELECT max(occurred_at) AS last_at FROM audit_event "
    "WHERE action = :action AND outcome = 'succeeded' AND target_user_id = :owner_id"
    ") "
    "SELECT last_run.last_at AS last_at, "
    "(SELECT min(created_at) FROM session "
    "WHERE user_id = :owner_id AND created_at > last_run.last_at) AS consumed_at, "
    "now() AS database_now FROM last_run"
)

_UPDATE_PASSWORD_SQL = text(
    "UPDATE app_user SET password_hash = :password_hash, credential_state = 'must_change', "
    "updated_at = :now WHERE id = :user_id"
)

_REVOKE_SESSIONS_SQL = text(
    "UPDATE session SET revoked_at = :now, revoke_reason = :reason "
    "WHERE user_id = :user_id AND revoked_at IS NULL"
)

# Todos los refresh tokens del usuario, no solo los de las sesiones recién
# revocadas: una familia viva cuya sesión ya constaba revocada seguiría siendo
# una credencial válida para quien la robó.
_REVOKE_REFRESH_TOKENS_SQL = text(
    "UPDATE refresh_token SET status = 'revoked', revoked_at = :now, revoke_reason = :reason "
    "WHERE status != 'revoked' "
    "AND session_id IN (SELECT id FROM session WHERE user_id = :user_id)"
)


async def _lock_active_owner(connection: AsyncConnection) -> Row:
    row = (await connection.execute(_SELECT_ACTIVE_OWNER_SQL)).one_or_none()
    if row is None:
        raise BreakGlassError(
            "No hay ningún Owner activo, así que no hay credencial que restablecer. "
            "Si la cuenta existe pero está desactivada, vuelva a activarla: "
            "esto no es un problema de contraseña y arrancar con las variables "
            "MELORA_OWNER_* tampoco lo resuelve, porque el arranque encuentra la "
            "fila y no crea nada. Solo si la instancia se ha quedado **sin ninguna** "
            "cuenta Owner, arranque el servidor con MELORA_OWNER_USERNAME, "
            "MELORA_OWNER_EMAIL y MELORA_OWNER_PASSWORD definidas (o sus variantes "
            "`_FILE`): ese arranque sí la crea (ADR-0006 §7)."
        )
    return row


async def _refuse_while_consumed_inside_window(
    connection: AsyncConnection, owner_id: uuid.UUID, cooldown: timedelta
) -> None:
    """Niega solo si el último break-glass ya se consumió hace menos de `cooldown`.

    Uno sin consumir no se niega nunca: ver el docstring del módulo.
    """
    state = (
        await connection.execute(
            _SELECT_BREAK_GLASS_CONSUMPTION_SQL,
            {"action": AuditAction.OWNER_BREAK_GLASS.value, "owner_id": owner_id},
        )
    ).one()
    if state.consumed_at is None or state.database_now - state.consumed_at >= cooldown:
        return
    available_at = (state.consumed_at + cooldown).astimezone(timezone.utc)
    hours = int(cooldown.total_seconds() // _SECONDS_PER_HOUR)
    raise BreakGlassError(
        "El último break-glass ya se usó: el Owner inició sesión con esa contraseña hace "
        f"menos de {hours} h, y con ello ese acceso de emergencia queda consumido. "
        f"Volverá a estar disponible a partir de {available_at:%Y-%m-%d %H:%M} UTC."
    )


def _database_failure(exc: Exception, *, changed_nothing: bool) -> BreakGlassError:
    """Traduce un fallo de base de datos sin su mensaje.

    El mensaje de SQLAlchemy incluye los parámetros de la sentencia, y en el
    `UPDATE` uno de ellos es el hash de la contraseña nueva. Solo la clase
    sobrevive, al log y al terminal.
    """
    logger.error("owner.break_glass.failed error=%s", type(exc).__name__)
    consequence = " No se ha cambiado nada." if changed_nothing else ""
    return BreakGlassError(
        f"No se pudo completar el break-glass ({type(exc).__name__}).{consequence}"
    )


async def _flush_journal_after_commit(engine: AsyncEngine) -> None:
    """Anexa la linea al diario tras el commit; un fallo NO aborta el break-glass.

    `credential_changed` es restrictiva (ADR-0039 §6, B1): la contraseña ya cambio y el Owner tiene que poder
    entrar. La linea queda pendiente y la recoge el vaciado periodico de `api` (y la alarma de salud la
    muestra). Solo la clase del error al log: el mensaje puede llevar rutas.
    """
    try:
        await flush(engine, journal_path(security_journal_directory()))
    except Exception as exc:  # noqa: BLE001 - ver docstring
        logger.error("owner.break_glass.journal_flush_failed error=%s", type(exc).__name__)


async def find_resettable_owner(
    settings: Settings, *, cooldown: timedelta = BREAK_GLASS_COOLDOWN
) -> OwnerAccount:
    """Identifica al Owner que se va a tocar, o explica por qué no se puede.

    Existe para que el operador confirme **a quién** y para negarse antes de
    pedirle una contraseña que no se va a usar. No decide nada: la comprobación
    que cuenta se repite dentro de la transacción de `reset_owner_password`.
    """
    # `hide_parameters`: ver `_database_failure`. Con el motor configurado, la
    # garantia no depende de que cada captura se acuerde de traducir.
    engine = create_async_engine(
        settings.owner_database_url, poolclass=NullPool, hide_parameters=True
    )
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                row = await _lock_active_owner(connection)
                await _refuse_while_consumed_inside_window(connection, row.id, cooldown)
    except (SQLAlchemyError, OSError) as exc:
        raise _database_failure(exc, changed_nothing=False) from None
    finally:
        await engine.dispose()
    return OwnerAccount(user_id=row.id, username=row.username)


def validate_new_owner_password(new_password: NewOwnerPassword) -> None:
    """La política de contraseñas de siempre, **antes** de tocar la base.

    Un break-glass no es excusa para una credencial débil: la del Owner es la de
    mayor privilegio de la instancia (ADR-0006 §4).
    """
    try:
        validate_password_policy(
            new_password.value, instance_name=load_handshake_settings().server_name
        )
    except WeakPasswordError as exc:
        raise BreakGlassError(f"La contraseña no cumple la política: {exc}") from exc


async def reset_owner_password(
    settings: Settings,
    expected_owner: OwnerAccount,
    new_password: NewOwnerPassword,
    keyring: Keyring,
    *,
    cooldown: timedelta = BREAK_GLASS_COOLDOWN,
) -> BreakGlassResult:
    """Restablece la contraseña de `expected_owner`, revoca todas sus sesiones y
    lo registra, todo en **una** transacción.

    `keyring` es el llavero **verificado** (`cli._load_verified_keyring`): con él se rellena
    el digest del Owner si le falta. Sin llavero no se llega aquí: la orden se niega
    (ADR-0039 B1: sin `k_tombstone` el diario no puede registrar el cambio, y `api` tampoco
    arranca, así que seguir sin diario no devolvería el acceso a nadie).

    `expected_owner` es a quien confirmó el operador; si el Owner activo es otro
    cuando se llega aquí (una transferencia entre medias), no se toca a nadie.
    """
    validate_new_owner_password(new_password)
    password_hash = await Argon2PasswordHasher(load_password_hashing_settings()).hash(
        new_password.value
    )
    now = datetime.now(timezone.utc)

    # `hide_parameters`: ver `_database_failure`. Con el motor configurado, la
    # garantia no depende de que cada captura se acuerde de traducir.
    engine = create_async_engine(
        settings.owner_database_url, poolclass=NullPool, hide_parameters=True
    )
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                owner = await _lock_active_owner(connection)
                if owner.id != expected_owner.user_id:
                    raise BreakGlassError(
                        "El Owner activo ha cambiado desde que se confirmó; no se ha hecho nada."
                    )
                await _refuse_while_consumed_inside_window(connection, owner.id, cooldown)

                await connection.execute(
                    _UPDATE_PASSWORD_SQL,
                    {"password_hash": password_hash, "now": now, "user_id": owner.id},
                )
                revoked = await connection.execute(
                    _REVOKE_SESSIONS_SQL,
                    {"now": now, "reason": _REVOKE_REASON, "user_id": owner.id},
                )
                await connection.execute(
                    _REVOKE_REFRESH_TOKENS_SQL,
                    {"now": now, "reason": _REVOKE_REASON, "user_id": owner.id},
                )
                revoked_sessions = revoked.rowcount
                # Actor `system`: la consola no tiene sesión. `record` y no
                # `best_effort_audit`: ver el docstring del módulo.
                await record(
                    connection,
                    AuditEntry(
                        action=AuditAction.OWNER_BREAK_GLASS,
                        outcome=AuditOutcome.SUCCEEDED,
                        actor=AuditActor.system(),
                        target_user=AuditTargetUser(
                            user_id=owner.id, display_name=owner.display_name, role=Role.OWNER
                        ),
                        change_summary=ChangeSummary.owner_break_glass(revoked_sessions),
                    ),
                )
                # El diario necesita el digest de la cuenta. Si `api` se paro antes de
                # rellenarlo (0055 aplicada, llavero ausente), sin esto `stage` lanzaria
                # `JournalFormatError` justo cuando mas hace falta el break-glass.
                await fill_subject_digest(connection, keyring, owner.id)
                # Ultimo bloqueo de la transaccion (N5). Si falla, se deshace todo.
                await stage(
                    connection, "credential_changed", {"via": "break_glass"}, user_id=owner.id
                )
        await _flush_journal_after_commit(engine)
    except (SQLAlchemyError, OSError) as exc:
        raise _database_failure(exc, changed_nothing=True) from None
    finally:
        await engine.dispose()

    return BreakGlassResult(revoked_sessions=revoked_sessions)
