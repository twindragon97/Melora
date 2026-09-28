"""AT-7 (M5 §5.3): lo declarado y lo comprobado tienen que coincidir.

AT-4 exige que toda ruta **declare** algo. AT-6 exige que toda ruta no pública
dependa de `require_session`. Ninguna mira si el permiso que una ruta dice
exigir es el que de verdad comprueba, y esa grieta es la peligrosa: una ruta
que declara `users.read` y comprueba `library.read` deja pasar a cualquier
Listener mientras su declaración sigue diciendo lo contrario a quien la
audite.

Recorre el mismo árbol que AT-4 y AT-6 (`_route_registry.walk_routes`): tener
tres recorridos distintos sería la forma más rápida de que uno de ellos se
quedara ciego sin que nadie lo notara.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from melora.identity.permissions import Permission
from melora.interfaces.http._route_registry import AuditedRoute, walk_routes
from melora.interfaces.http.authorization import declared_permission_of
from melora.interfaces.http.capability import CAPABILITY_MARKER, SESSION_ONLY

_CATALOGUE_VALUES: frozenset[str] = frozenset(p.value for p in Permission)


@dataclass(frozen=True, slots=True)
class UnenforcedPermission:
    path: str
    declared: str
    reason: str
    enforced: str | None = None


def _enforced_permission(route: Any) -> Permission | None:
    """El permiso que la ruta comprueba de verdad, si comprueba alguno.

    Busca en el árbol de dependencias ya resuelto por FastAPI la guarda
    concreta que devolvió `authorization.require_permission`, **por
    identidad del objeto**. Comparar un atributo con nombre de permiso sería
    repetir el fallo que la auditoría de M4 encontró en AT-4: `__module__` es
    una cadena y se puede escribir.
    """
    dependant = getattr(route, "dependant", None)
    if dependant is None:
        return None

    pendientes = [dependant]
    while pendientes:
        actual = pendientes.pop()
        permiso = declared_permission_of(getattr(actual, "call", None))
        if permiso is not None:
            return permiso
        pendientes.extend(getattr(actual, "dependencies", ()) or ())
    return None


def find_routes_declaring_unenforced_permissions(
    app: Any,
) -> list[UnenforcedPermission]:
    """Rutas cuya declaración y cuya comprobación no dicen lo mismo."""
    violations: list[UnenforcedPermission] = []
    for walked in walk_routes(app.routes, prefix=""):
        if not isinstance(walked, AuditedRoute):
            # Un montaje opaco ya es violación para AT-4 y AT-6; repetirlo
            # aquí solo duplicaría el ruido del informe.
            continue

        declared = (getattr(walked.route, "openapi_extra", None) or {}).get(
            CAPABILITY_MARKER
        )
        if declared is None or declared == SESSION_ONLY:
            # Sin declaración lo caza AT-4. `session-only` es una declaración
            # legítima que no nombra ningún permiso: gestionar lo tuyo no es
            # ninguno de los 25 del catálogo, y no debe serlo.
            continue

        if declared not in _CATALOGUE_VALUES:
            violations.append(
                UnenforcedPermission(
                    path=walked.path,
                    declared=declared,
                    reason="identificador_fuera_del_catalogo",
                )
            )
            continue

        enforced = _enforced_permission(walked.route)
        if enforced is None:
            violations.append(
                UnenforcedPermission(
                    path=walked.path,
                    declared=declared,
                    reason="permiso_declarado_sin_comprobar",
                )
            )
        elif enforced.value != declared:
            violations.append(
                UnenforcedPermission(
                    path=walked.path,
                    declared=declared,
                    enforced=enforced.value,
                    reason="permiso_comprobado_distinto_del_declarado",
                )
            )
    return violations


def assert_all_declared_permissions_are_enforced(app: Any) -> None:
    """Versión para arranque: revienta si alguna ruta miente sobre lo que exige."""
    violations = find_routes_declaring_unenforced_permissions(app)
    if violations:
        detalle = ", ".join(
            f"{v.path} declara {v.declared} ({v.reason})" for v in violations
        )
        raise AssertionError(f"Rutas con permiso declarado sin exigir: {detalle}")
