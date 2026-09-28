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
    {Permission.USERS_ROLES_ASSIGN_ADMIN, Permission.OWNER_TRANSFER}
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
    MANAGE = "manage"
    DELETE = "delete"
    ASSIGN_ROLE = "assign_role"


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
) -> ActOnDecision:
    """Las reglas de objetivo de ADR-0006 §2, aplicadas antes de mirar permisos.

    **Sin llamador de producción en M5**, a propósito: no existe todavía
    ninguna operación que actúe sobre otro usuario (eso es M24a). Se escribe
    ahora, junto a sus pruebas, por el mismo motivo por el que M4 escribió
    `revoke_sessions_for_user` antes de tener quien la llamara: reconstruir una
    regla de autorización dentro del milestone que además dibuja pantallas sale
    mucho más caro que escribirla mientras el modelo está delante.
    """
    if action is UserAction.ASSIGN_ROLE and new_role is None:
        raise ValueError("assign_role exige el rol de destino")

    # El Owner no se puede eliminar a sí mismo (§2). Va primero porque es la
    # única regla en la que actor y objetivo son la misma persona, y las de
    # abajo la dejarían pasar: un Owner sí puede actuar sobre un Owner.
    if action is UserAction.DELETE and actor.id == target.id:
        return ActOnDecision(False, "no_puede_eliminarse_a_si_mismo")

    if target.role is Role.OWNER and actor.role is not Role.OWNER:
        return ActOnDecision(False, "solo_el_owner_actua_sobre_el_owner")

    if target.role is Role.ADMIN and actor.role is not Role.OWNER:
        # Cubre modificar, degradar, desactivar y eliminar a otro Admin. Ver
        # `VIEW` justo debajo: mirar no es actuar.
        if action is not UserAction.VIEW:
            return ActOnDecision(False, "un_admin_no_actua_sobre_otro_admin")

    if action is UserAction.ASSIGN_ROLE and new_role is Role.ADMIN:
        if actor.role is not Role.OWNER:
            return ActOnDecision(False, "solo_el_owner_concede_admin")

    if action is UserAction.ASSIGN_ROLE and new_role is Role.OWNER:
        # Promover a Owner no es una asignación de rol: es la transferencia de
        # propiedad de §2, que es una transacción propia, exige
        # reautenticación reciente y revoca sesiones. Dejarla entrar por aquí
        # sería saltarse las tres cosas.
        return ActOnDecision(False, "el_owner_se_transfiere_no_se_asigna")

    return _ALLOWED
