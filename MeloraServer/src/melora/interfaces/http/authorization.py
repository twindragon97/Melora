"""La comprobación de permiso por ruta (M5 §5, ADR-0006 §1 regla de evaluación).

El orden de ADR-0006 §1 es literal: validar el token, identificar al usuario y
su sesión, **cargar sus permisos efectivos persistidos en el servidor**,
comprobar el permiso requerido, y permitir o `403`. Este módulo es el tercer y
cuarto paso; los dos primeros los hace `authentication.require_session`.

Ninguna ruta de producción exige todavía un permiso del catálogo: los
endpoints que lo harán -- usuarios, invitaciones, cola global, ajustes de
servidor -- son M24a, M24b y M24c. Esto se escribe en M5 igualmente, porque el
cliente ya empieza a esconder y enseñar según los permisos, y ADR-0006 §1 dice
con todas las letras que **ocultar en la UI no es seguridad**: el día que
exista el primer endpoint administrativo, la comprobación tiene que estar
antes que él, no llegar con él.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import Depends, Request

from melora.identity.permission_store import PermissionStore, UnknownUserError
from melora.identity.permissions import Permission, Role, has_permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session

#: Guardas creadas por `require_permission`, indexadas por el objeto función.
#:
#: Es lo que AT-7 consulta para comprobar que una ruta que **declara** un
#: permiso lo **exige** de verdad. La búsqueda es por identidad del objeto, no
#: por un atributo con su nombre: la auditoría de M4 burló la exención de AT-4
#: escribiendo `__module__`, y cualquier comprobación basada en comparar una
#: cadena que el código puede asignar tiene ese mismo agujero. Aquí no se
#: puede entrar en este registro sin haber llamado a `require_permission`.
_GUARD_PERMISSIONS: dict[Callable[..., object], Permission] = {}


class PermissionDeniedError(Exception):
    """El sujeto está autenticado y no tiene el permiso requerido.

    Lleva el permiso para el log del operador. **No viaja al cliente**:
    ADR-0006 §2 exige que una denegación no revele de más, y decirle a quien
    no puede ver algo qué permiso exacto le falta es contarle el mapa de la
    instancia.
    """

    def __init__(self, permission: Permission) -> None:
        super().__init__(permission.value)
        self.permission = permission


def require_permission(
    permission: Permission,
) -> Callable[..., Awaitable[AuthenticatedSession]]:
    """Dependencia que exige `permission` sobre los permisos efectivos del sujeto.

    Devuelve la sesión para que el handler pueda usarla sin declarar dos
    dependencias.
    """

    async def guard(
        request: Request,
        session: AuthenticatedSession = Depends(require_session),
    ) -> AuthenticatedSession:
        store: PermissionStore = request.app.state.permission_store
        try:
            effective = await store.load(session.user_id, Role(session.role))
        except UnknownUserError as exc:
            # La cuenta desapareció entre validar la sesión y leer sus
            # permisos. No es una denegación de permiso: es que el sujeto ya
            # no existe, y tratarlo como "no tiene permisos" daría un `403`
            # que sugiere que la cuenta sigue ahí.
            raise PermissionDeniedError(permission) from exc

        if not has_permission(effective.permissions, permission):
            raise PermissionDeniedError(permission)
        return session

    _GUARD_PERMISSIONS[guard] = permission
    return guard


def declared_permission_of(dependency: object) -> Permission | None:
    """El permiso que exige `dependency`, si es una guarda de este módulo.

    Lo usa AT-7. Devuelve `None` para cualquier otro invocable, incluido uno
    que se haya puesto a sí mismo un atributo con nombre de permiso.
    """
    return _GUARD_PERMISSIONS.get(dependency)  # type: ignore[arg-type]
