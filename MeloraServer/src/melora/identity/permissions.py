"""Catálogo de permisos, paquetes de rol y reglas de objetivo (M5 §3).

Todo lo de este módulo está **congelado por el contrato de API**: los
identificadores de `Permission` viajan literalmente en `permissions[]` de
`GET /api/v1/me/bootstrap`, y ADR-0011 §5 prohíbe renombrar un campo publicado
dentro de una mayor. Cambiar una cadena de aquí es un cambio incompatible que
cuesta `/api/v2`, no un refactor.

La fuente es `docs/decisions/0006-auth-sessions-permissions.md` §1 (catálogo y
paquetes, tal y como los dejó D-77) y §2 (las reglas duras de D-24). Este
módulo es dominio puro: no sabe de HTTP ni de base de datos, y por eso se puede
probar entero sin ninguna de las dos.

**Un permiso describe qué se puede hacer con los datos, nunca dónde se dibuja**
(criterio 3 de D-77). No existe ni existirá aquí nada parecido a
`admin_tab.show`: la noción de "es administrador" es una decisión de
presentación del cliente, y el servidor la desconoce a propósito.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class Role(StrEnum):
    """Los tres roles de ADR-0006 §1. El valor es el que persiste `app_user.role`.

    Un rol **solo elige un paquete de permisos**. Ninguna comprobación de
    autorización compara nunca un nombre de rol (ADR-0006 §1, regla de
    evaluación 1); las únicas excepciones son las reglas de objetivo del §2,
    que hablan del rol del *objetivo* y no del permiso del actor.
    """

    OWNER = "owner"
    ADMIN = "admin"
    LISTENER = "listener"


class Permission(StrEnum):
    """Los 25 identificadores del catálogo congelado (ADR-0006 §1).

    Enumeración y no cadenas sueltas para que una errata sea un error de
    importación y no un permiso que nadie tiene: un `"users.raed"` mal escrito
    en una comprobación deniega siempre, y eso se descubre tarde y en
    producción.
    """

    # Biblioteca y reproducción
    LIBRARY_READ = "library.read"
    LIBRARY_MANAGE_OWN = "library.manage.own"
    PLAYLISTS_MANAGE_OWN = "playlists.manage.own"
    PLAYBACK_USE = "playback.use"
    PROFILE_MANAGE_OWN = "profile.manage.own"

    # Descargas (ADR-0005 §12)
    DOWNLOADS_REQUEST = "downloads.request"
    DOWNLOADS_MANAGE_OWN = "downloads.manage.own"
    DOWNLOADS_QUEUE_READ = "downloads.queue.read"
    DOWNLOADS_QUEUE_MANAGE = "downloads.queue.manage"
    DOWNLOADS_SETTINGS_MANAGE = "downloads.settings.manage"

    # Catálogo y medios
    CATALOG_CORRECT = "catalog.correct"
    MEDIA_DELETE = "media.delete"

    # Usuarios
    USERS_READ = "users.read"
    USERS_MANAGE = "users.manage"
    USERS_DELETE = "users.delete"
    USERS_ROLES_ASSIGN = "users.roles.assign"
    USERS_ROLES_ASSIGN_ADMIN = "users.roles.assign.admin"

    # Invitaciones
    INVITATIONS_MANAGE = "invitations.manage"

    # Servidor
    SERVER_SETTINGS_READ = "server.settings.read"
    SERVER_SETTINGS_MANAGE = "server.settings.manage"
    SERVER_STATUS_READ = "server.status.read"
    PROVIDERS_CREDENTIALS_MANAGE = "providers.credentials.manage"
    SERVER_MAINTENANCE_RUN = "server.maintenance.run"
    AUDIT_READ = "audit.read"

    # Propietario
    OWNER_TRANSFER = "owner.transfer"
    #: Descartar el aviso de frescura no probada tras restaurar. Sin guion bajo: el catalogo no los admite.
    SERVER_RESTORE_NOTICE_DISMISS = "server.restore.notice.dismiss"


_LISTENER_PACKAGE: frozenset[Permission] = frozenset(
    {
        Permission.LIBRARY_READ,
        Permission.LIBRARY_MANAGE_OWN,
        Permission.PLAYLISTS_MANAGE_OWN,
        Permission.PLAYBACK_USE,
        Permission.PROFILE_MANAGE_OWN,
        Permission.DOWNLOADS_REQUEST,
        Permission.DOWNLOADS_MANAGE_OWN,
    }
)

_ADMIN_PACKAGE: frozenset[Permission] = _LISTENER_PACKAGE | frozenset(
    {
        Permission.USERS_READ,
        Permission.USERS_MANAGE,
        Permission.USERS_DELETE,
        Permission.USERS_ROLES_ASSIGN,
        Permission.INVITATIONS_MANAGE,
        Permission.DOWNLOADS_QUEUE_READ,
        Permission.DOWNLOADS_QUEUE_MANAGE,
        Permission.DOWNLOADS_SETTINGS_MANAGE,
        Permission.SERVER_SETTINGS_READ,
        Permission.SERVER_SETTINGS_MANAGE,
        Permission.SERVER_STATUS_READ,
        Permission.PROVIDERS_CREDENTIALS_MANAGE,
        Permission.SERVER_MAINTENANCE_RUN,
        Permission.AUDIT_READ,
        Permission.CATALOG_CORRECT,
        Permission.MEDIA_DELETE,
    }
)

_OWNER_PACKAGE: frozenset[Permission] = frozenset(Permission)

#: Los paquetes viven aquí y **no en la base de datos**, a propósito (M5 §3
#: regla 2): un paquete editable en producción es una forma de conceder
#: privilegios sin pasar por revisión ni dejar rastro en el historial.
ROLE_PACKAGES: Mapping[Role, frozenset[Permission]] = {
    Role.LISTENER: _LISTENER_PACKAGE,
    Role.ADMIN: _ADMIN_PACKAGE,
    Role.OWNER: _OWNER_PACKAGE,
}

#: Los roles que `melora create-user` puede crear (M5 §11, P1). El Owner
#: queda fuera: nace en el arranque (ADR-0006 §7) y hay como mucho uno,
#: garantizado por un índice único parcial.
#:
#: Vive aquí y no junto al comando porque este módulo solo importa de la
#: librería estándar, y la CLI la necesita para construir su ayuda. Tenerla en
#: `user_provisioning` obligaba a importar SQLAlchemy y el hasheo de
#: contraseñas en cada arranque de `melora worker`, que no usa ninguna de las
#: dos cosas (la misma clase de fuga que corrigió AT-2b en M1).
CREATABLE_ROLES: tuple["Role", ...] = (Role.LISTENER, Role.ADMIN)

#: Exclusivos del Owner por ADR-0006 §1 y §2. Se nombran aparte porque la
#: regla "un Admin no se concede permisos superiores" necesita saber cuáles
#: son, no solo que el Owner los tenga.
OWNER_ONLY_PERMISSIONS: frozenset[Permission] = frozenset(
    {Permission.USERS_ROLES_ASSIGN_ADMIN, Permission.OWNER_TRANSFER, Permission.SERVER_RESTORE_NOTICE_DISMISS}
)

#: Los identificadores del catálogo, como cadenas. Vive aquí y no repetido en
#: cada consumidor: había dos copias, y dos copias de "qué nombres son
#: válidos" es cómo empiezan los desajustes que nadie ve.
CATALOGUE_VALUES: frozenset[str] = frozenset(p.value for p in Permission)


@dataclass(frozen=True, slots=True)
class PermissionGrant:
    """Una excepción individual sobre el paquete del rol (ADR-0006 §1, regla 2).

    `granted=False` **retira** algo que el rol sí concede. D-35 nombra el único
    caso real hoy: `downloads.request` es concedible y retirable por usuario.
    """

    permission: Permission
    granted: bool


def resolve_permissions(
    role: Role, grants: Iterable[PermissionGrant] = ()
) -> frozenset[Permission]:
    """Permisos efectivos = paquete del rol, más concesiones, menos revocaciones.

    El orden importa y no es cosmético: **una revocación individual gana
    siempre al paquete**. Si un permiso lo da el rol y se ha retirado a este
    usuario, queda retirado. Resolverlo al revés convertiría cada revocación en
    papel mojado en cuanto el rol la contradijera, que es el caso normal.

    No se persiste el resultado (M5 §2.2): un conjunto de permisos efectivos
    guardado hay que reescribirlo en cada usuario al cambiar un paquete, y un
    duplicado que se mantiene a mano se desincroniza en silencio -- dando
    acceso de más o de menos sin producir ningún error.

    Dos precisiones que la auditoría de M5 pidió dejar escritas:

    - "La revocación gana" es cierto **frente al paquete del rol**, no entre
      filas. Con dos filas del mismo permiso ganaría la última, y la consulta
      no lleva `ORDER BY`. Hoy es inalcanzable: la clave primaria
      `(user_id, permission)` impide que existan dos.
    - **Una concesión nunca otorga un permiso exclusivo del Owner** a quien
      no lo es. Es la única lista blanca que hay aquí, y hace falta.
    """
    effective = set(ROLE_PACKAGES[role])
    for grant in grants:
        if not grant.granted:
            effective.discard(grant.permission)
            continue
        if role is not Role.OWNER and grant.permission in OWNER_ONLY_PERMISSIONS:
            # Una concesión **no puede** dar lo que solo el Owner tiene
            # (ADR-0006 §1 y §2). Sin esto, una sola fila en
            # `user_permission_grant` convertía a un Listener en dueño del
            # servidor: `owner.transfer` y `users.roles.assign.admin` son
            # exactamente las dos llaves que el ADR reserva.
            #
            # `OWNER_ONLY_PERMISSIONS` existía desde el principio y **nadie
            # la consultaba**. Lo encontró la auditoría de M5, ejecutándolo.
            # Hoy hace falta acceso de escritura a la base para llegar aquí
            # -- `melora_app` solo tiene SELECT y no hay escritor -- pero la
            # palanca estaba puesta esperando al primer `INSERT` de M24a.
            continue
        effective.add(grant.permission)
    return frozenset(effective)


def has_permission(
    effective: frozenset[Permission], required: Permission
) -> bool:
    """Pertenencia, y nada más. Existe para que el sitio donde se decide tenga nombre."""
    return required in effective


# ---------------------------------------------------------------------------
# §2 de ADR-0006: las reglas duras de D-24, que el permiso por sí solo no
# expresa. Se comprueban **antes** que el permiso.
# ---------------------------------------------------------------------------


class UserAction(StrEnum):
    """Lo que un actor puede intentar hacerle a *otro usuario*."""

    VIEW = "view"
    #: Genérica y heredada de M5: modificar al objetivo sin precisar cómo.
    MANAGE = "manage"
    DISABLE = "disable"
    ENABLE = "enable"
    ASSIGN_ROLE = "assign_role"
    EDIT_PERMISSIONS = "edit_permissions"
    RESET_PASSWORD = "reset_password"
    DELETE = "delete"
    MAKE_OWNER = "make_owner"


# Motivos estables de denegación (ADR-0039 §8, spec m24a-users §3.3). Estilo
# del repositorio: minúsculas con puntos. Viajan en `actions[*].reason` de la
# ficha, así que son contrato: renombrar uno cuesta lo mismo que un permiso.
REASON_TARGET_IS_SELF = "users.target_is_self"
REASON_TARGET_IS_OWNER = "users.target_is_owner"
REASON_TARGET_IS_PEER_ADMIN = "users.target_is_peer_admin"
REASON_ROLE_NOT_ASSIGNABLE = "users.role_not_assignable"
REASON_PERMISSION_NOT_REVOCABLE = "users.permission_not_revocable"
REASON_PERMISSION_NOT_HELD = "users.permission_not_held"
REASON_TARGET_DISABLED = "users.target_disabled"
#: No está en la lista de la spec: la ficha necesita un motivo para «Enable»
#: sobre un usuario activo y `TARGET_DISABLED` diría lo contrario.
REASON_TARGET_NOT_DISABLED = "users.target_not_disabled"
#: Mismo código que ya emiten las rutas (`capability.py`) para el permiso
#: ausente; no se inventa uno nuevo.
REASON_MISSING_PERMISSION = "auth.permission_denied"
#: El traspaso de Owner sólo admite como destino a un Admin (activo: lo desactivado lo frena `TARGET_DISABLED`).
REASON_TARGET_NOT_ACTIVE_ADMIN = "users.target_not_active_admin"

#: Los roles a los que se puede asignar (ADR-0039 §8): nunca desde ni hacia
#: `owner`, que solo cambia con `owner.transfer`.
ASSIGNABLE_ROLES: frozenset[Role] = frozenset({Role.LISTENER, Role.ADMIN})

#: Conjunto **cerrado** de permisos que se pueden retirar por usuario (D-35).
#: Declarado en código y no en base de datos: ampliarlo es una decisión de
#: producto que pasa por revisión, no una fila.
REVOCABLE_PERMISSIONS: frozenset[Permission] = frozenset(
    {Permission.DOWNLOADS_REQUEST}
)

# Acciones que no tienen sentido sobre un usuario ya desactivado.
_BLOCKED_ON_DISABLED_TARGET: frozenset[UserAction] = frozenset(
    {
        UserAction.DISABLE,
        UserAction.ASSIGN_ROLE,
        UserAction.EDIT_PERMISSIONS,
        UserAction.RESET_PASSWORD,
        UserAction.MAKE_OWNER,
    }
)

_REQUIRED_PERMISSION: Mapping[UserAction, Permission] = {
    UserAction.VIEW: Permission.USERS_READ,
    UserAction.MANAGE: Permission.USERS_MANAGE,
    UserAction.DISABLE: Permission.USERS_MANAGE,
    UserAction.ENABLE: Permission.USERS_MANAGE,
    UserAction.EDIT_PERMISSIONS: Permission.USERS_MANAGE,
    UserAction.RESET_PASSWORD: Permission.USERS_MANAGE,
    UserAction.ASSIGN_ROLE: Permission.USERS_ROLES_ASSIGN,
    UserAction.DELETE: Permission.USERS_DELETE,
    UserAction.MAKE_OWNER: Permission.OWNER_TRANSFER,
}


@dataclass(frozen=True, slots=True)
class UserRef:
    """Lo mínimo que hace falta de un usuario para decidir una regla de objetivo."""

    id: UUID
    role: Role


@dataclass(frozen=True, slots=True)
class ActOnDecision:
    """Permitido, o denegado con un motivo estable.

    El motivo es para el log y para la auditoría de M5b, **no** para el cuerpo
    de la respuesta: ADR-0006 §2 exige que una denegación no revele si el
    objetivo existe cuando el actor no podría verlo.
    """

    allowed: bool
    reason: str | None = None


_ALLOWED = ActOnDecision(allowed=True)


def can_act_on(
    actor: UserRef,
    target: UserRef,
    action: UserAction,
    *,
    new_role: Role | None = None,
    target_disabled: bool = False,
) -> ActOnDecision:
    """Las reglas de objetivo de ADR-0006 §2 y ADR-0039 §8, antes de mirar permisos.

    Los motivos son códigos estables para la ficha y el log. Quien los exponga
    debe recordar que ADR-0006 §2 exige que una denegación no revele si el
    objetivo existe cuando el actor no podría verlo: el motivo solo se muestra
    tras comprobar `users.read`.

    `VIEW` siempre se permite aquí: mirar no es actuar (la lista debe mostrar a
    otros Admin y al Owner); lo frena `users.read`, no una regla de objetivo.
    """
    if action is UserAction.ASSIGN_ROLE and new_role is None:
        raise ValueError("assign_role exige el rol de destino")

    if action is UserAction.VIEW:
        return _ALLOWED

    # Nadie es objetivo de una acción administrativa sobre sí mismo (B3): lo
    # propio va por `/me/*`.
    if actor.id == target.id:
        return ActOnDecision(False, REASON_TARGET_IS_SELF)

    if target.role is Role.OWNER and actor.role is not Role.OWNER:
        return ActOnDecision(False, REASON_TARGET_IS_OWNER)

    if target.role is Role.ADMIN and actor.role is not Role.OWNER:
        return ActOnDecision(False, REASON_TARGET_IS_PEER_ADMIN)

    # El Owner no se desactiva ni se elimina (D-328.4), ni siquiera por otro
    # Owner: cambia de manos solo con `owner.transfer`.
    if target.role is Role.OWNER and action in (UserAction.DISABLE, UserAction.DELETE):
        return ActOnDecision(False, REASON_TARGET_IS_OWNER)

    if action is UserAction.ASSIGN_ROLE:
        # Los cambios de rol son solo listener <-> admin. Promover a Owner es
        # la transferencia de propiedad, una transacción propia con
        # reautenticación y revocación de sesiones; y al Owner no se le
        # degrada por aquí.
        if new_role not in ASSIGNABLE_ROLES or target.role is Role.OWNER:
            return ActOnDecision(False, REASON_ROLE_NOT_ASSIGNABLE)
        if new_role is Role.ADMIN and actor.role is not Role.OWNER:
            return ActOnDecision(False, REASON_MISSING_PERMISSION)

    if action is UserAction.ENABLE and not target_disabled:
        return ActOnDecision(False, REASON_TARGET_NOT_DISABLED)

    if target_disabled and action in _BLOCKED_ON_DISABLED_TARGET:
        return ActOnDecision(False, REASON_TARGET_DISABLED)

    return _ALLOWED


def revocable_permissions_for(
    actor_effective: frozenset[Permission],
) -> frozenset[Permission]:
    """Lo que este actor puede retirar o devolver: el conjunto cerrado que además posee."""
    return REVOCABLE_PERMISSIONS & actor_effective


def check_permission_changes(
    actor_effective: frozenset[Permission], changed: Iterable[Permission]
) -> ActOnDecision:
    """Valida los permisos que una edición retira o devuelve (los que *cambian*).

    Primero la pertenencia al conjunto cerrado (400 en la ruta) y después la
    posesión por el actor (403): nadie toca un permiso que no tiene.
    """
    changed_set = frozenset(changed)
    if not changed_set <= REVOCABLE_PERMISSIONS:
        return ActOnDecision(False, REASON_PERMISSION_NOT_REVOCABLE)
    if not changed_set <= actor_effective:
        return ActOnDecision(False, REASON_PERMISSION_NOT_HELD)
    return _ALLOWED


def _decide_with_permission(
    actor: UserRef,
    actor_effective: frozenset[Permission],
    target: UserRef,
    action: UserAction,
    *,
    new_role: Role | None = None,
    target_disabled: bool,
) -> ActOnDecision:
    # Precedencia: regla de objetivo > permiso ausente > «aún no disponible».
    # Una regla de objetivo es una verdad sobre el usuario y no cambia con la
    # pieza que se entregue; «aún no disponible» es lo menos informativo.
    decision = can_act_on(
        actor, target, action, new_role=new_role, target_disabled=target_disabled
    )
    if not decision.allowed:
        return decision
    if _REQUIRED_PERMISSION[action] not in actor_effective:
        return ActOnDecision(False, REASON_MISSING_PERMISSION)
    # Sólo un Admin recibe el rol de Owner (ADR-0039 §8); `OwnerTransferService` lo revalida con la fila bloqueada.
    # Va tras el permiso: quien no puede traspasar no debe ver un motivo sobre el destino.
    if action is UserAction.MAKE_OWNER and target.role is not Role.ADMIN:
        return ActOnDecision(False, REASON_TARGET_NOT_ACTIVE_ADMIN)
    return decision


def compute_user_actions(
    actor: UserRef,
    actor_effective: frozenset[Permission],
    target: UserRef,
    *,
    target_disabled: bool,
) -> dict[str, ActOnDecision]:
    """La tabla `actions` de la ficha de usuario (spec m24a-users §3.3).

    El servidor vuelve a aplicar las reglas al ejecutar; esto solo evita que el
    cliente las duplique para pintar «deshabilitado con motivo».
    """
    # `change_role` ofrece el cambio al rol contrario; si el objetivo es el
    # Owner, `can_act_on` lo rechaza por su rol.
    opposite_role = Role.LISTENER if target.role is Role.ADMIN else Role.ADMIN

    def decide(action: UserAction, new_role: Role | None = None) -> ActOnDecision:
        return _decide_with_permission(
            actor,
            actor_effective,
            target,
            action,
            new_role=new_role,
            target_disabled=target_disabled,
        )

    return {
        "disable": decide(UserAction.DISABLE),
        "enable": decide(UserAction.ENABLE),
        "change_role": decide(UserAction.ASSIGN_ROLE, opposite_role),
        "edit_permissions": decide(UserAction.EDIT_PERMISSIONS),
        "reset_password": decide(UserAction.RESET_PASSWORD),
        "delete": decide(UserAction.DELETE),
        "make_owner": decide(UserAction.MAKE_OWNER),
    }
