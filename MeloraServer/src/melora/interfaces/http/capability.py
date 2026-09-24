"""Declaración obligatoria de capacidad por ruta (D-05, ADR-0010 §1.5 AT-4).

FastAPI resuelve la comprobación de capacidad con `Depends`, y eso es solo
una convención: nada impide escribir una ruta y olvidar la dependencia
(ADR-0010 §1.2). Este módulo da a cada ruta un sitio único y obligatorio
para declarar qué capacidad exige, de forma que `capability_audit.py` (AT-4)
pueda recorrer el registro de rutas ya construido y detectar la que falte.

La declaración vive en `openapi_extra` porque es el único punto de
extensión de FastAPI que sobrevive intacto hasta el objeto `APIRoute` en
`app.routes`, que es lo que AT-4 recorre en tiempo de ejecución.

No cubre WebSockets: `APIWebSocketRoute` no tiene `openapi_extra` y
`@router.websocket(...)` no acepta ese kwarg (verificado sobre FastAPI
0.141.1). Mientras no exista ese canal, `capability_audit.py` trata todo
WebSocket como violación incondicional de AT-4 —fallar cerrado— en vez de
dejarlo pasar sin declaración posible.
"""

from __future__ import annotations

CAPABILITY_MARKER = "x-melora-capability"


def requires_capability(capability: str) -> dict[str, object]:
    """Kwargs para pasar al decorador de ruta de FastAPI.

    Uso: `@router.get("/algo", **requires_capability("algo.read"))`.

    No sustituye a la comprobación real de autorización (que seguirá
    resolviéndose con `Depends` contra la sesión y las capacidades del
    sujeto): esto solo declara, de forma que AT-4 pueda verificar que nadie
    lo olvidó.
    """
    if not capability:
        raise ValueError("La capacidad declarada no puede estar vacía")
    return {"openapi_extra": {CAPABILITY_MARKER: capability}}
