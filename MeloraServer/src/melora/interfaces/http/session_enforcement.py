"""AT-6 (M4 §3.1, ADR-0011 §6): toda ruta no pública depende de `require_session`.

`require_session` (`authentication.py`) es el único sitio del servidor que
lee `Authorization`. "El router deniega por defecto" deja de ser una frase
de documento en cuanto esta comprobación recorre `app.routes` **ya
construido** y verifica, en el árbol de dependencias real que FastAPI
resolvió (`route.dependant`), que `require_session` aparece en él -- de
forma directa o a través de otra dependencia que a su vez dependa de ella.

Esto es deliberadamente distinto de AT-4 (`capability_audit.py`), que solo
comprueba que exista una *declaración* (una entrada en `openapi_extra`, un
texto). Un texto se puede olvidar de borrar sin que nada dependa de él; el
objeto de la función `require_session` solo aparece en `route.dependant` si
la ruta de verdad la usa como dependencia -- no hay forma de que una ruta
"declare" que valida sesión sin ejecutarla, porque no hay ninguna
declaración: solo hay uso real o ausencia de uso. Es la comprobación que la
especificación de M4 pide "que vigile el invariante, no una cadena de
texto".

El recorrido del árbol de rutas es el mismo que usa AT-4
(`_route_registry.py`): ver ese módulo para por qué está compartido.

Lo que AT-6 **no** garantiza, dicho aquí para que nadie lo dé por supuesto
(revisión de M4):

- Comprueba que `require_session` está en el árbol de dependencias de la ruta,
  no que el handler **use** el `AuthenticatedSession` que recibe. Una ruta
  futura podría declararla y después leer un `user_id` del cuerpo. En M4 las
  cuatro rutas autenticadas derivan todo de `session.user_id`/`session.id`,
  pero eso lo sostiene la revisión humana, no esta comprobación.
- Exime por pertenencia a `PUBLIC_ENDPOINTS`, que es copia del conjunto cerrado
  de ADR-0011 §6 e incluye tres caminos que todavía no existen
  (`/auth/register`, `/invitations/preview`, el callback de Last.fm). El día
  que alguien registre una ruta en uno de ellos, quedará exenta sin que nadie
  tenga que decidirlo. No es una violación del ADR: es que "deniega por
  defecto" es más débil de lo que suena mientras la lista se adelante a la
  implementación.
- No ve rutas añadidas a `app.routes` **después** de que `create_app` retorne,
  ni middleware que responda directamente. Documentado en `app.py` como fuera
  de alcance por diseño.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Callable

from fastapi import FastAPI

from melora.interfaces.http._route_registry import (
    DUPLICATE_PATH_REASON,
    find_duplicate_routes,
    OPAQUE_MOUNT_METHOD,
    OpaqueMount,
    walk_routes,
)
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.capability import ARTWORK_TICKET, CAPABILITY_MARKER, MEDIA_TICKET
from melora.interfaces.http.media_authorization import (
    authorize_artwork_request,
    authorize_audio_request,
)
from melora.interfaces.http.public_endpoints import PUBLIC_ENDPOINTS

_TICKET_GUARD_BY_DECLARATION: dict[object, Callable[..., Any]] = {
    MEDIA_TICKET: authorize_audio_request,
    ARTWORK_TICKET: authorize_artwork_request,
}


@dataclass(frozen=True, slots=True)
class UnprotectedRoute:
    """Una ruta registrada que ni depende de `require_session` ni es pública.

    `reason` distingue los mismos tres motivos que AT-4 (ver
    `capability_audit.UndeclaredRoute`), con el mismo significado:

    - `sin_sesion`: ruta HTTP normal cuyo árbol de dependencias no incluye
      `require_session` y no está en `PUBLIC_ENDPOINTS`.
    - `sin_canal_de_declaracion`: WebSocket. `APIWebSocketRoute` sí tiene
      `.dependant` (a diferencia de `openapi_extra`, que AT-4 necesita y un
      WebSocket no tiene), pero mientras no exista una decisión de producto
      sobre sesión en WebSockets, se trata como violación incondicional --
      fallar cerrado, igual que AT-4 -- en vez de dejarlo pasar sin más
      porque "técnicamente sí se podría comprobar".
    - `montaje_no_auditable`: un `Mount`/`Host` cuya app no expone rutas: no
      se puede descender para ver si lo que hay detrás depende de
      `require_session`.
    """

    method: str
    path: str
    reason: str


def _dependant_call_chain(dependant: Any) -> Iterator[Callable[..., Any]]:
    """Todas las llamadas de dependencia alcanzables desde `dependant`, recursivamente.

    Cubre tanto `session: AuthenticatedSession = Depends(require_session)`
    (una dependencia de un parámetro de la función) como
    `dependencies=[Depends(require_session)]` en el decorador de ruta: las
    dos acaban como entradas de `dependant.dependencies` una vez que FastAPI
    construye el `Dependant` de la ruta, y también cubre el caso en que
    `require_session` llega a través de una dependencia intermedia que a su
    vez depende de ella.
    """
    for sub_dependant in getattr(dependant, "dependencies", None) or ():
        yield sub_dependant.call
        yield from _dependant_call_chain(sub_dependant)


def _depends_on_require_session(route: Any) -> bool:
    dependant = getattr(route, "dependant", None)
    if dependant is None:
        # Una ruta sin `.dependant` no es una `APIRoute` construida por
        # FastAPI (por ejemplo, una `starlette.routing.Route` colada a
        # mano): no hay árbol de dependencias que inspeccionar, así que no
        # puede depender de nada.
        return False
    calls = list(_dependant_call_chain(dependant))
    if require_session in calls:
        return True
    # La ruta de bytes de audio acepta un MediaTicket en la URL en vez de la
    # cabecera (ADR-0006 §9.7). Su guarda sustituye a `require_session` solo si
    # la ruta lo declara; una ruta cualquiera que la use sin declararlo no pasa.
    declared = (getattr(route, "openapi_extra", None) or {}).get(CAPABILITY_MARKER)
    # Conjunto de guardas, cada una emparejada con **su** declaración (M27 §1.8).
    guard = _TICKET_GUARD_BY_DECLARATION.get(declared)
    return guard is not None and guard in calls


def find_routes_without_session_guard(app: FastAPI) -> list[UnprotectedRoute]:
    """Recorre el registro de rutas y devuelve las que incumplen "deniega por defecto".

    Misma forma que `capability_audit.find_routes_without_capability`, con
    el criterio de aceptación cambiado: en vez de una declaración en
    `openapi_extra`, se exige `require_session` en el árbol de dependencias
    real de la ruta.
    """
    violations: list[UnprotectedRoute] = [
        UnprotectedRoute(method=method, path=path, reason=DUPLICATE_PATH_REASON)
        for method, path in find_duplicate_routes(app.routes)
    ]
    for walked in walk_routes(app.routes, prefix=""):
        if isinstance(walked, OpaqueMount):
            violations.append(
                UnprotectedRoute(
                    method=OPAQUE_MOUNT_METHOD,
                    path=walked.path,
                    reason="montaje_no_auditable",
                )
            )
            continue

        route = walked.route
        path = walked.path
        methods = sorted(getattr(route, "methods", None) or ())
        reason = "sin_sesion"
        if not methods:
            methods = ["WEBSOCKET"]
            reason = "sin_canal_de_declaracion"

        for method in methods:
            if (method, path) in PUBLIC_ENDPOINTS:
                continue
            if reason == "sin_sesion" and _depends_on_require_session(route):
                continue
            violations.append(UnprotectedRoute(method=method, path=path, reason=reason))
    return violations


def assert_all_routes_require_session(app: FastAPI) -> None:
    """Levanta si `find_routes_without_session_guard` encuentra algo.

    Pensado para llamarse desde `create_app()`, junto a
    `assert_all_routes_declare_capability`: una ruta nueva que olvide
    `require_session` rompe el arranque, no solo la prueba de arquitectura.
    """
    violations = find_routes_without_session_guard(app)
    if not violations:
        return
    details = ", ".join(f"{v.method} {v.path} ({v.reason})" for v in violations)
    raise RuntimeError(
        "Rutas sin `require_session` y fuera de la lista pública cerrada de "
        f"ADR-0011 §6: {details}"
    )
