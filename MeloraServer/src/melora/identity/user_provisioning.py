"""Alta de un usuario desde la consola del servidor (M5 §11, P1).

**Por qué existe.** M5 es autorización, y con una sola cuenta —el Owner, con
todos los permisos— no hay forma de comprobar que funciona: un Listener que ve
menos es la única prueba real. Crear usuarios desde la aplicación es M24a
(invitaciones, pantallas, roles), y adelantarlo entero habría metido medio
M24a dentro de M5. El owner eligió esta opción el 2026-09-28.

**Alcance deliberadamente mínimo.** Crea una cuenta y nada más: no lista, no
modifica, no desactiva y no borra. Todo eso es M24a, y cada verbo que se
añadiera aquí sería una interfaz de administración paralela a la que hay que
construir de verdad — con sus propias reglas de objetivo, sus permisos y su
auditoría, ninguno de los cuales tiene sentido en una consola.

**Por qué un comando y no un `INSERT` a mano.** Insertar la fila directamente
no prueba nada: se salta el hasheo Argon2id y la política de contraseñas, así
que el usuario resultante no podría iniciar sesión y la prueba sería falsa.
Este camino es el mismo que usará el producto.

No crea Owners: el Owner nace en el arranque (ADR-0006 §7) y hay como mucho
uno, garantizado por un índice único parcial. Pedirlo aquí es un error de uso,
y se dice como tal en vez de dejar que reviente contra el índice.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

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
from melora.identity.permissions import CREATABLE_ROLES, Role
from melora.platform.config import Settings, load_handshake_settings
from melora.platform.errors import WeakPasswordError
from melora.platform.keyring import Keyring

_ACTIVE_STATUS = "active"

class UserProvisioningError(Exception):
    """Un alta que no se puede completar, con un motivo para una persona.

    Nunca lleva la contraseña en el mensaje, ni siquiera cuando el motivo es
    la contraseña: quien ejecuta el comando la acaba de escribir y el mensaje
    acaba en el historial del terminal y en los registros.
    """


@dataclass(frozen=True, slots=True)
class NewUser:
    """Lo que hace falta para dar de alta una cuenta."""

    username: str
    email: str
    password: str = field(repr=False)
    role: Role


def validate_new_user(new_user: NewUser) -> None:
    """Todas las reglas de forma, **antes** de tocar la base de datos.

    Validar primero y escribir después no es solo orden: hashear con Argon2id
    cuesta 64 MiB y bastantes milisegundos, y no tiene sentido pagarlos para
    descubrir después que el nombre de usuario tenía un espacio.
    """
    if new_user.role not in CREATABLE_ROLES:
        raise UserProvisioningError(
            f"No se puede crear un usuario con rol `{new_user.role}`. "
            f"Roles admitidos: {', '.join(r.value for r in CREATABLE_ROLES)}. "
            "El Owner se crea al arrancar el servidor y solo puede haber uno."
        )
    try:
        validate_username(new_user.username)
    except InvalidAccountFieldError as exc:
        raise UserProvisioningError(f"El nombre de usuario {exc}") from exc
    try:
        validate_email(new_user.email)
    except InvalidAccountFieldError as exc:
        raise UserProvisioningError(f"El correo {exc}") from exc
    try:
        validate_password_policy(
            new_user.password, instance_name=load_handshake_settings().server_name
        )
    except WeakPasswordError as exc:
        raise UserProvisioningError(f"La contraseña no cumple la política: {exc}") from exc


_INSERT_USER_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, "
    "created_at, updated_at, subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, :display_name, :password_hash, "
    ":role, :status, :now, :now, :subject_digest, :digest_key_version)"
)


async def create_user(settings: Settings, new_user: NewUser, keyring: Keyring) -> uuid.UUID:
    """Da de alta la cuenta y devuelve su identificador.

    Usa el rol `melora_owner` de PostgreSQL, no el de la aplicación: dar de
    alta usuarios es una operación de operador, y `melora_app` no tiene por
    qué poder hacerlo (ADR-0004 §7.1).
    """
    validate_new_user(new_user)

    hasher = Argon2PasswordHasher(load_password_hashing_settings())
    password_hash = await hasher.hash(new_user.password)
    user_id = uuid.uuid4()
    display_name = new_user.username

    # Los parametros de estas sentencias son datos personales (`user_id`,
    # `display_name`, correo, hash de contrasena) y SQLAlchemy los pega al
    # `str()` de cualquier fallo, que acaba en una traza o en un log
    # (hallazgo CR-F1 de M5b). `exc.orig` no se toca.
    engine = create_async_engine(
        settings.owner_database_url, poolclass=NullPool, hide_parameters=True
    )
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                try:
                    await connection.execute(
                        _INSERT_USER_SQL,
                        {
                            "id": user_id,
                            "subject_digest": compute_subject_digest(keyring, user_id),
                            "digest_key_version": keyring.active_version,
                            "username": new_user.username,
                            "email": new_user.email,
                            "display_name": display_name,
                            "password_hash": password_hash,
                            "role": new_user.role.value,
                            "status": _ACTIVE_STATUS,
                            "now": datetime.now(timezone.utc),
                        },
                    )
                except IntegrityError as exc:
                    # `ux_app_user_username` y `ux_app_user_email` son sobre
                    # `lower(...)`, así que "Joel" y "joel" chocan. Decirlo
                    # así evita el desconcierto de ver rechazado un nombre
                    # que en pantalla parece distinto.
                    raise UserProvisioningError(
                        "Ya existe una cuenta con ese nombre de usuario o ese "
                        "correo (se comparan sin distinguir mayúsculas)."
                    ) from exc
                # Actor `system`: la consola no tiene sesión. Tolerante (ver
                # `audit/store.py`): la cuenta ya existe y no se deshace
                # porque falle su rastro.
                async with best_effort_audit(connection, AuditAction.USERS_CREATE):
                    await record(
                        connection,
                        AuditEntry(
                            action=AuditAction.USERS_CREATE,
                            outcome=AuditOutcome.SUCCEEDED,
                            actor=AuditActor.system(),
                            target_user=AuditTargetUser(
                                user_id=user_id, display_name=display_name, role=new_user.role
                            ),
                            change_summary=ChangeSummary.user_created(ProvisioningOrigin.CONSOLE),
                        ),
                    )
    except SQLAlchemyError as exc:
        # Solo la clase: los parametros del `INSERT INTO app_user` incluyen el
        # hash de la contrasena, el correo y el nombre de usuario. Ver CR-F1.
        raise UserProvisioningError(
            "La base de datos rechazó el alta "
            f"({type(exc).__name__}); no se ha creado la cuenta. Revise el log "
            "del servidor."
        ) from None
    finally:
        await engine.dispose()

    return user_id
