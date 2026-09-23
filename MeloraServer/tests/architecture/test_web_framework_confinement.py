"""AT-1, AT-2 y AT-3 de ADR-0010 §1.5: confinamiento de FastAPI a `interfaces/http/`.

Análisis estático puro con `ast`, recorriendo los ficheros de
`src/melora` en disco: nunca se importa el código bajo prueba, porque
importar un módulo que ya rompiera el confinamiento ejecutaría el propio
`import fastapi` que la prueba debe poder detectar sin ambigüedad.
"""

from __future__ import annotations

from tests.architecture._source_tree import (
    ENTRYPOINTS_ROOT,
    WORKER_ROOT,
    domain_python_files,
    imported_top_level_modules,
    is_under,
    iter_python_files,
    parse,
    referenced_identifiers,
)

# ADR-0010 §1.4.1: lo único que puede importar el framework web es
# `interfaces/http/`, con la única excepción explícita de `uvicorn` en
# `entrypoints/` (es el punto de arranque, §2.1).
FORBIDDEN_WEB_FRAMEWORK_MODULES = {"fastapi", "starlette", "pydantic", "uvicorn"}

# ADR-0010 §1.5, AT-3: "HTTPException y los tipos de petición/respuesta del
# framework". Se buscan por nombre de símbolo, no por origen del import,
# para no depender de que AT-1 ya haya atrapado la importación.
FORBIDDEN_TRANSPORT_SYMBOLS = {
    "HTTPException",
    "Request",
    "Response",
    "JSONResponse",
    "PlainTextResponse",
    "RedirectResponse",
    "StreamingResponse",
    "FileResponse",
    "UploadFile",
}


def test_at1_web_framework_confined_to_http_interface() -> None:
    """AT-1: fastapi/starlette/pydantic/uvicorn no aparecen fuera de interfaces/http/."""
    violations: list[str] = []
    for path in domain_python_files():
        forbidden = imported_top_level_modules(parse(path)) & FORBIDDEN_WEB_FRAMEWORK_MODULES
        if is_under(path, ENTRYPOINTS_ROOT):
            forbidden -= {"uvicorn"}
        if forbidden:
            violations.append(f"{path}: {sorted(forbidden)}")

    assert not violations, (
        "Importaciones del framework web fuera de interfaces/http/ "
        "(única excepción: uvicorn en entrypoints/):\n" + "\n".join(violations)
    )


def test_at2_worker_tree_has_no_web_framework_imports() -> None:
    """AT-2: el árbol de worker/ no importa nada del framework web, sin excepción."""
    violations: list[str] = []
    for path in iter_python_files(WORKER_ROOT):
        forbidden = imported_top_level_modules(parse(path)) & FORBIDDEN_WEB_FRAMEWORK_MODULES
        if forbidden:
            violations.append(f"{path}: {sorted(forbidden)}")

    assert not violations, (
        "Importaciones del framework web dentro de worker/ (el worker "
        "nunca sirve HTTP, ADR-0010 §2.3):\n" + "\n".join(violations)
    )


def test_at3_no_framework_request_response_types_outside_http_interface() -> None:
    """AT-3: HTTPException y los tipos de petición/respuesta no se usan fuera de interfaces/http/."""
    violations: list[str] = []
    for path in domain_python_files():
        found = referenced_identifiers(parse(path)) & FORBIDDEN_TRANSPORT_SYMBOLS
        if found:
            violations.append(f"{path}: {sorted(found)}")

    assert not violations, (
        "Símbolos de petición/respuesta del framework referenciados fuera "
        "de interfaces/http/:\n" + "\n".join(violations)
    )
