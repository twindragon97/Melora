"""AT-4 (ADR-0010 §1.5): recorrido del registro de rutas en arranque.

Falla si alguna ruta no declara la capacidad que exige (`capability.py`) y
no está en la lista cerrada de endpoints públicos de ADR-0011 §6
(`public_endpoints.py`). Es la comprobación que sustituye a los `guards`
por capa de Litestar (ADR-0010 §1.3, punto 1): sin ella, D-05 depende de
que nadie olvide un `Depends` en una ruta nueva.

El recorrido del árbol de rutas (`_route_registry.py`) es compartido con
`session_enforcement.py` (AT-6, M4 §3.1): las dos hacen la misma pregunta de
fondo -- "¿qué rutas hay de verdad, con qué método y qué camino efectivo?" --
sobre las mismas categorías raras (`Mount` opaco, WebSocket, sub-app con
prefijo), y solo difieren en qué exigen de cada una.

Decisión deliberada sobre WebSockets (verificado sobre FastAPI 0.141.1):
`APIWebSocketRoute` no tiene `openapi_extra` y `@router.websocket(...)` no
acepta ese kwarg, así que `requires_capability(...)` no se puede aplicar a
un WebSocket — hoy no existe canal de declaración para ellos. En vez de
inventar uno ahora (abstracción especulativa sin un segundo caso que la
justifique), un WebSocket se trata como violación incondicional de AT-4: el
primer WebSocket real (el canal de eventos de ADR-0009) debe romper esta
prueba y obligar a diseñar ese canal, no colarse en silencio.

AT-4 solo comprueba que exista una declaración, no que su valor sea una
capacidad reconocida en un catálogo cerrado ni que algo la aplique en
tiempo de petición: no hay todavía autorización real (D-05 la introduce
después). Cuando llegue, el valor deberá cruzarse contra ese catálogo y
una prueba deberá verificar que la dependencia que lo hace cumplir existe.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import FastAPI

from melora.interfaces.http._route_registry import (
    DUPLICATE_PATH_REASON,
    find_duplicate_routes,
    OPAQUE_MOUNT_METHOD,
    OpaqueMount,
    walk_routes,
)
from melora.interfaces.http.capability import CAPABILITY_MARKER
from melora.interfaces.http.public_endpoints import PUBLIC_ENDPOINTS


@dataclass(frozen=True, slots=True)
class UndeclaredRoute:
    """Una ruta registrada que ni declara capacidad ni es pública.

    `reason` distingue los tres motivos por los que AT-4 puede rechazar un
    objeto del árbol de rutas, porque un mensaje único ("WEBSOCKET /files")
    para un `Mount` legítimo era incomprensible y empujaba a relajar la
    comprobación en vez de extenderla (re-auditoría de seguridad, S3):

    - `sin_capacidad`: ruta HTTP normal que no declaró capacidad ni es pública.
    - `sin_canal_de_declaracion`: WebSocket (no existe canal de declaración).
    - `montaje_no_auditable`: un `Mount`/`Host` cuya app no expone rutas, así
      que no se puede descender para auditar lo que hay detrás (S1).
    """

    method: str
    path: str
    reason: str


def find_routes_without_capability(app: FastAPI) -> list[UndeclaredRoute]:
    """Recorre el registro de rutas y devuelve las que incumplen D-05.

    La regla es: cualquier objeto recorrido que tenga un `path` no vacío es
    una ruta que debe justificarse (declarar capacidad o estar en
    `PUBLIC_ENDPOINTS`), y un `Mount`/`Host` del que no se puede descender es
    una violación por sí mismo (ver `walk_routes`). No hay lista blanca de
    tipos —un `starlette.routing.Route` añadido a mano a `app.router.routes`
    también cuenta—, porque una lista blanca es justo lo que dejaba colar una
    ruta así.

    **No hay ninguna excepción.** Hubo una, para las cuatro rutas de
    documentación de FastAPI, eximidas comparando `endpoint.__module__` con
    `"fastapi.applications"`. La auditoría de M4 la burló en un intento:
    `__module__` es un atributo de cadena y se puede escribir, así que era una
    exención por nombre disfrazada de exención por procedencia. Y no eximía
    nada, porque `create_app` desactiva `docs_url`, `redoc_url` y
    `openapi_url`: era superficie de evasión a coste cero de beneficio. Si
    algún día se reactiva la documentación, estas comprobaciones la marcarán
    como violación y **eso es lo correcto**: obliga a decidirlo a mano en vez
    de heredar una exención que nadie recuerda.
    """
    violations: list[UndeclaredRoute] = [
        UndeclaredRoute(method=method, path=path, reason=DUPLICATE_PATH_REASON)
        for method, path in find_duplicate_routes(app.routes)
    ]
    for walked in walk_routes(app.routes, prefix=""):
        if isinstance(walked, OpaqueMount):
            violations.append(
                UndeclaredRoute(
                    method=OPAQUE_MOUNT_METHOD,
                    path=walked.path,
                    reason="montaje_no_auditable",
                )
            )
            continue

        route = walked.route
        path = walked.path
        capability = (getattr(route, "openapi_extra", None) or {}).get(CAPABILITY_MARKER)
        if capability:
            continue

        methods = sorted(getattr(route, "methods", None) or ())
        # Un WebSocket no tiene métodos HTTP: se le exige capacidad siempre
        # (ver docstring del módulo), porque la lista pública cerrada de
        # ADR-0011 §6 solo contiene rutas HTTP.
        reason = "sin_capacidad"
        if not methods:
            methods = ["WEBSOCKET"]
            reason = "sin_canal_de_declaracion"
        for method in methods:
            if (method, path) in PUBLIC_ENDPOINTS:
                continue
            violations.append(UndeclaredRoute(method=method, path=path, reason=reason))
    return violations


def assert_all_routes_declare_capability(app: FastAPI) -> None:
    """Levanta si `find_routes_without_capability` encuentra algo.

    Pensado para llamarse desde `create_app()`, de modo que una ruta sin
    capacidad declarada rompa el arranque de la aplicación, no solo la
    prueba de arquitectura. Esta comprobación es puntual, no un invariante
    permanente: una ruta añadida a `app.routes` después de que `create_app()`
    devuelva no pasa por aquí, y un middleware que responda directamente no
    es una ruta y queda fuera por diseño.
    """
    violations = find_routes_without_capability(app)
    if not violations:
        return
    details = ", ".join(f"{v.method} {v.path} ({v.reason})" for v in violations)
    raise RuntimeError(
        "Rutas sin capacidad declarada y fuera de la lista pública cerrada "
        f"de ADR-0011 §6: {details}"
    )
