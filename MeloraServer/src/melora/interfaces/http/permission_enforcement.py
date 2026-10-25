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

from melora.identity.permissions import CATALOGUE_VALUES, Permission
from melora.interfaces.http._route_registry import (
    DUPLICATE_PATH_REASON,
    AuditedRoute,
    find_duplicate_routes,
    walk_routes,
)
from melora.interfaces.http.authorization import declared_permission_of
from melora.interfaces.http.capability import (
    ARTWORK_TICKET,
    CAPABILITY_MARKER,
    MEDIA_TICKET,
    SESSION_ONLY,
)

@dataclass(frozen=True, slots=True)
class UnenforcedPermission:
    path: str
    declared: str
    reason: str
    enforced: str | None = None


def _enforced_permissions(route: Any) -> set[Permission]:
    """**Todos** los permisos que la ruta comprueba, no el primero que aparezca.

    Antes devolvía el primero que encontrara recorriendo el árbol con una
    pila, y el orden de esa pila no es estable ni evidente. Una ruta con dos
    guardas -- caso legítimo el día que un router aporte una y la ruta otra --
    podía reportarse como "comprueba otro distinto del declarado" o pasar,
    según qué rama se visitara antes. Señalado en la revisión de M5: hoy no
    ocurre porque ninguna ruta tiene dos, y AT-7 nace precisamente para el
    día que sí.
    """
    dependant = getattr(route, "dependant", None)
    if dependant is None:
        return set()

    found: set[Permission] = set()
    pendientes = [dependant]
    while pendientes:
        actual = pendientes.pop()
        permiso = declared_permission_of(getattr(actual, "call", None))
        if permiso is not None:
            found.add(permiso)
        pendientes.extend(getattr(actual, "dependencies", ()) or ())
    return found


def find_routes_declaring_unenforced_permissions(
    app: Any,
) -> list[UnenforcedPermission]:
    """Rutas cuya declaración y cuya comprobación no dicen lo mismo."""
    # Un camino servido por dos rutas rompe a las tres auditorías a la vez:
    # responde la primera registrada y la auditada nunca se ejecuta. Se
    # reporta antes que nada porque, mientras exista, lo que digan las
    # declaraciones de esas rutas no significa nada.
    violations: list[UnenforcedPermission] = [
        UnenforcedPermission(
            path=path, declared=method, reason=DUPLICATE_PATH_REASON
        )
        for method, path in find_duplicate_routes(app.routes)
    ]
    for walked in walk_routes(app.routes, prefix=""):
        if not isinstance(walked, AuditedRoute):
            # Un montaje opaco ya es violación para AT-4 y AT-6; repetirlo
            # aquí solo duplicaría el ruido del informe.
            continue

        declared = (getattr(walked.route, "openapi_extra", None) or {}).get(
            CAPABILITY_MARKER
        )
        if declared is None or declared in (SESSION_ONLY, MEDIA_TICKET, ARTWORK_TICKET):
            # Sin declaración lo caza AT-4. `session-only` es una declaración
            # legítima que no nombra ningún permiso: gestionar lo tuyo no es
            # ninguno de los 25 del catálogo, y no debe serlo. `media-ticket` tampoco
            # nombra un permiso: AT-6 comprueba que la guarda de ticket esté.
            continue

        if declared not in CATALOGUE_VALUES:
            violations.append(
                UnenforcedPermission(
                    path=walked.path,
                    declared=declared,
                    reason="identificador_fuera_del_catalogo",
                )
            )
            continue

        enforced_set = _enforced_permissions(walked.route)
        enforced = next(iter(sorted(enforced_set, key=lambda p: p.value)), None)
        if not enforced_set:
            violations.append(
                UnenforcedPermission(
                    path=walked.path,
                    declared=declared,
                    reason="permiso_declarado_sin_comprobar",
                )
            )
        elif declared not in {p.value for p in enforced_set}:
            violations.append(
                UnenforcedPermission(
                    path=walked.path,
                    declared=declared,
                    enforced=", ".join(
                        sorted(p.value for p in enforced_set)
                    ),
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
