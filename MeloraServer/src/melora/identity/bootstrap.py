"""Bootstrap del Owner (ADR-0006 §7), fase de preparación de `melora api`.

Se ejecuta con el rol **`melora_app`** (ADR-0004 §7.1 lo asigna
explícitamente), bajo `pg_advisory_xact_lock(2, 0)` (clave 2 del registro
canónico, "exclusión de procesos `api`"), para que N procesos `api`
arrancando a la vez no compitan.

Algoritmo (`docs/specifications/m3-login.md` §4.2), dentro de la transacción
con el lock tomado:

1. `SELECT` de un usuario con `role = 'owner' AND status = 'active'`.
2. Si existe: no se toca nada. Se registra una línea de log si hay alguna
   variable `MELORA_OWNER_*` presente, diciendo que se han ignorado. El
   valor de la contraseña **nunca** aparece en ese log.
3. Si no existe: se leen y validan las variables. Si falta alguna o alguna es
   inválida, el proceso falla al arrancar con `ConfigurationError` (código de
   salida distinto de cero, el puerto no se abre). Si son válidas, se crea el
   Owner y se registra `users.bootstrap.owner_created`.

Además de la línea de log, escribe la entrada de auditoría `users.create`
(ADR-0006 §13.1) en la misma transacción. La línea de log no es auditoría: no
es *append-only*, no tiene retención propia y no sobrevive a la rotación de
ficheros (§4.4 de la especificación).
"""

from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    AuditTargetUser,
    ChangeSummary,
    ProvisioningOrigin,
)
from melora.audit.store import best_effort_audit, record
from melora.audit.tombstone import compute_subject_digest
from melora.data.advisory_lock import acquire_owner_bootstrap_lock
from melora.data.engine import create_app_engine
from melora.identity.account_rules import (
    InvalidAccountFieldError,
    validate_email,
    validate_username,
)
from melora.identity.passwords import (
    Argon2PasswordHasher,
    load_password_hashing_settings,
    validate_password_policy,
)
from melora.identity.permissions import Role
from melora.platform.config import (
    SECRET_KEY_ENV,
    Settings,
    load_dotenv_into_environ,
    load_handshake_settings,
    reject_unedited_placeholder,
)
from melora.platform.errors import ConfigurationError, WeakPasswordError
from melora.platform.keyring import Keyring

logger = logging.getLogger(__name__)

# Nombres exportados por el mismo motivo que los de `platform/config.py`: un
# literal duplicado en una prueba sobrevive silenciosamente a un cambio de
# nombre. Deliberadamente distintos de `platform.config.OWNER_PASSWORD_ENV`
# (la contraseña del *rol de base de datos* `melora_owner`, un concepto
# completamente distinto de la contraseña de la *cuenta* Owner del producto).
OWNER_ACCOUNT_USERNAME_ENV = "MELORA_OWNER_USERNAME"
OWNER_ACCOUNT_EMAIL_ENV = "MELORA_OWNER_EMAIL"
OWNER_ACCOUNT_PASSWORD_ENV = "MELORA_OWNER_PASSWORD"


_OWNER_ROLE = "owner"
_ACTIVE_STATUS = "active"


@dataclass(frozen=True, slots=True)
class OwnerBootstrapConfig:
    """Las tres variables de arranque del Owner, ya leídas y validadas.

    `password` lleva `repr=False` por el mismo motivo que
    `DatabaseRoleCredentials.password` (`platform/config.py`, S5): un volcado
    de locals o un `repr()` de depuración no debe entregar la credencial.
    """

    username: str
    email: str
    password: str = field(repr=False)


def _read_secret(variable_name: str) -> str | None:
    """Lee `variable_name`, admitiendo la variante `..._FILE` (ADR-0006 §7).

    Definir la variable y su `_FILE` a la vez es un error de configuración
    explícito, no una precedencia silenciosa: quien lo hace probablemente no
    sabe cuál de las dos gana, y adivinarlo esconde el error.
    """
    file_variable_name = f"{variable_name}_FILE"
    direct_value = os.environ.get(variable_name)
    file_path_value = os.environ.get(file_variable_name)
    if direct_value and file_path_value:
        raise ConfigurationError(
            f"{variable_name} y {file_variable_name} están definidas a la "
            "vez. Usa solo una de las dos vías para este valor."
        )
    if file_path_value:
        return Path(file_path_value).read_text(encoding="utf-8").rstrip("\n")
    return direct_value or None


_PLACEHOLDER_CHECKED_ENVS = (
    OWNER_ACCOUNT_USERNAME_ENV,
    OWNER_ACCOUNT_EMAIL_ENV,
    SECRET_KEY_ENV,
)


def reject_unedited_owner_placeholders() -> None:
    """Falla si el usuario o el correo del Owner, o la clave maestra, conservan el marcador `<...>`.

    Se ejecuta antes de migrar y sin tocar la base. El usuario y el correo sólo se
    leen más tarde (y sólo si hace falta crear el Owner), así que un marcador sin
    editar acabaría rechazado después de migrar, con un mensaje engañoso. La clave
    maestra se comprueba porque una clave generada nunca tiene esa forma. La
    contraseña del Owner no se comprueba: `<frase larga>` es una contraseña válida
    según la política y rechazarla impediría arrancar con un Owner ya creado. Una variable
    ausente o vacía no se juzga aquí: su obligatoriedad no cambia. Un único error
    nombra todas las variables afectadas; nunca se incluye ningún valor.
    """
    load_dotenv_into_environ()
    messages: list[str] = []
    for name in _PLACEHOLDER_CHECKED_ENVS:
        value = os.environ.get(name)
        if not value:
            continue
        try:
            reject_unedited_placeholder(name, value)
        except ConfigurationError as exc:
            messages.append(str(exc))
    if messages:
        raise ConfigurationError(" ".join(messages))


def _validate_owner_username(username: str) -> None:
    # Las reglas viven en `account_rules` porque el comando de creación de
    # usuarios (M5) crea cuentas por otro camino y tiene que aplicar
    # exactamente las mismas. Aquí solo se les antepone de dónde vino el dato.
    try:
        validate_username(username)
    except InvalidAccountFieldError as exc:
        raise ConfigurationError(f"{OWNER_ACCOUNT_USERNAME_ENV} {exc}") from exc


def _validate_owner_email(email: str) -> None:
    try:
        validate_email(email)
    except InvalidAccountFieldError as exc:
        raise ConfigurationError(f"{OWNER_ACCOUNT_EMAIL_ENV} {exc}") from exc


def _validate_owner_password(password: str) -> None:
    # Auditoría de seguridad de M3, A6: el nombre de esta instancia
    # (`MELORA_SERVER_NAME`, el mismo que se anuncia en el handshake) entra
    # en el rechazo por subcadena de `validate_password_policy` -- no solo
    # "melora" a secas.
    instance_name = load_handshake_settings().server_name
    try:
        validate_password_policy(password, instance_name=instance_name)
    except WeakPasswordError as exc:
        # Traducida a `ConfigurationError`: para el bootstrap, una contraseña
        # que no cumple la política es la misma clase de fallo que una
        # variable ausente, y `run()` ya sabe tratar ese error como arranque
        # fallido. `str(exc)` nunca contiene la contraseña (WeakPasswordError
        # no la incluye en su mensaje).
        raise ConfigurationError(
            f"{OWNER_ACCOUNT_PASSWORD_ENV} no cumple la política mínima: {exc}"
        ) from exc


def load_owner_bootstrap_config() -> OwnerBootstrapConfig:
    """Lee y valida `MELORA_OWNER_*` (o su variante `_FILE`).

    Lanza `ConfigurationError` si falta alguna variable o si alguna es
    inválida: nunca con la contraseña en el mensaje.
    """
    load_dotenv_into_environ()

    username = _read_secret(OWNER_ACCOUNT_USERNAME_ENV)
    email = _read_secret(OWNER_ACCOUNT_EMAIL_ENV)
    password = _read_secret(OWNER_ACCOUNT_PASSWORD_ENV)

    missing = [
        name
        for name, value in (
            (OWNER_ACCOUNT_USERNAME_ENV, username),
            (OWNER_ACCOUNT_EMAIL_ENV, email),
            (OWNER_ACCOUNT_PASSWORD_ENV, password),
        )
        if not value
    ]
    if missing:
        raise ConfigurationError(
            "No existe ningún Owner activo y faltan variables de arranque "
            f"obligatorias: {', '.join(missing)} (o su variante `_FILE`). "
            "ADR-0006 §7 no permite servir tráfico sin Owner."
        )

    assert username is not None and email is not None and password is not None  # para mypy/lectores
    username = username.strip()
    email = email.strip()
    # `password` nunca se recorta ni se normaliza (misma regla que el login,
    # M3 §3.1): un espacio final forma parte de la contraseña.

    _validate_owner_username(username)
    _validate_owner_email(email)
    _validate_owner_password(password)

    return OwnerBootstrapConfig(username=username, email=email, password=password)


async def _owner_id(connection: AsyncConnection) -> uuid.UUID | None:
    """El `id` de la fila `role = 'owner'`, si existe, **activa o no**.

    Antes filtraba también por `status = 'active'` (nombre original:
    `_active_owner_id`), lo que dejaba pasar el bootstrap si el único Owner
    estaba `disabled` -- creando un segundo Owner activo, exactamente lo que
    `ux_app_user_single_owner` (migración `0003`) ya no permite en la base
    de datos. Revisión de código y auditoría de seguridad de M3, A2: la
    invariante es "como máximo un Owner", no "como máximo un Owner activo".
    """
    result = await connection.execute(
        text("SELECT id FROM app_user WHERE role = :role LIMIT 1"),
        {"role": _OWNER_ROLE},
    )
    row = result.first()
    return row[0] if row is not None else None


def _warn_if_owner_env_variables_are_set() -> None:
    """ADR-0006 §7 punto 1: cambiar el `.env` y reiniciar no altera al Owner.

    Solo se registran **nombres** de variable, nunca valores: ni siquiera
    truncados.
    """
    variable_names = (
        OWNER_ACCOUNT_USERNAME_ENV,
        f"{OWNER_ACCOUNT_USERNAME_ENV}_FILE",
        OWNER_ACCOUNT_EMAIL_ENV,
        f"{OWNER_ACCOUNT_EMAIL_ENV}_FILE",
        OWNER_ACCOUNT_PASSWORD_ENV,
        f"{OWNER_ACCOUNT_PASSWORD_ENV}_FILE",
    )
    present = [name for name in variable_names if os.environ.get(name)]
    if present:
        logger.info(
            # "Owner" sin "activo": `_owner_id` consulta por rol sin filtrar
            # `status`, asi que este camino tambien se toma con un Owner
            # desactivado. Decir "activo" mandaba a buscar algo que no existe
            # (CR-F4 de M5b).
            "Ya existe un Owner: se ignoran las variables %s. El "
            "`.env` no cambia al Owner ni restablece su contraseña "
            "(ADR-0006 §7, punto 1).",
            ", ".join(present),
        )


async def _insert_owner(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    config: OwnerBootstrapConfig,
    password_hash: str,
    keyring: Keyring,
) -> None:
    now = datetime.now(timezone.utc)
    await connection.execute(
        text(
            "INSERT INTO app_user "
            "(id, username, email, display_name, password_hash, role, status, "
            "created_at, updated_at, subject_digest, digest_key_version) "
            "VALUES (:id, :username, :email, :display_name, :password_hash, "
            ":role, :status, :now, :now, :subject_digest, :digest_key_version)"
        ),
        {
            "subject_digest": compute_subject_digest(keyring, user_id),
            "digest_key_version": keyring.active_version,
            "id": user_id,
            "username": config.username,
            "email": config.email,
            "display_name": config.username,
            "password_hash": password_hash,
            "role": _OWNER_ROLE,
            "status": _ACTIVE_STATUS,
            "now": now,
        },
    )


async def bootstrap_owner(settings: Settings, keyring: Keyring) -> None:
    """Punto de entrada de la fase de preparación (ADR-0010 §3.3.1, paso 2).

    Abre su propia conexión como `melora_app` (nunca `melora_owner`: el
    bootstrap no necesita alterar el esquema, solo `SELECT`/`INSERT`) y hace
    todo el trabajo dentro de una única transacción con el advisory lock de
    la clave 2 tomado.
    """
    hashing_settings = load_password_hashing_settings()
    hasher = Argon2PasswordHasher(hashing_settings)

    engine = create_app_engine(settings)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await acquire_owner_bootstrap_lock(
                    connection, settings.migration_lock_timeout_ms
                )
                if await _owner_id(connection) is not None:
                    _warn_if_owner_env_variables_are_set()
                    return

                config = load_owner_bootstrap_config()
                user_id = uuid.uuid4()
                password_hash = await hasher.hash(config.password)
                await _insert_owner(connection, user_id, config, password_hash, keyring)
                # Actor `system`: todavía no existe ninguna cuenta que pueda
                # actuar. Tolerante (ver `audit/store.py`): un fallo de
                # auditoría no puede impedir que el servidor arranque con su
                # Owner.
                async with best_effort_audit(connection, AuditAction.USERS_CREATE):
                    await record(
                        connection,
                        AuditEntry(
                            action=AuditAction.USERS_CREATE,
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=AuditActor.system(),
                            target_user=AuditTargetUser(
                                user_id=user_id, display_name=config.username, role=Role.OWNER
                            ),
                            change_summary=ChangeSummary.user_created(ProvisioningOrigin.BOOTSTRAP),
                        ),
                    )

                logger.info(
                    "users.bootstrap.owner_created user_id=%s at=%s",
                    user_id,
                    datetime.now(timezone.utc).isoformat(),
                )
    finally:
        await engine.dispose()
