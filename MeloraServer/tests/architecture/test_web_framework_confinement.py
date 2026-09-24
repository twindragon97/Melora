"""AT-1, AT-2 y AT-3 de ADR-0010 §1.5: confinamiento de FastAPI a `interfaces/http/`.

Análisis estático puro con `ast`, recorriendo los ficheros de
`src/melora` en disco: nunca se importa el código bajo prueba, porque
importar un módulo que ya rompiera el confinamiento ejecutaría el propio
`import fastapi` que la prueba debe poder detectar sin ambigüedad.
"""

from __future__ import annotations

import re
import subprocess
import sys

from tests.architecture._source_tree import (
    ENTRYPOINTS_ROOT,
    WORKER_ROOT,
    domain_python_files,
    imported_top_level_modules,
    iter_python_files,
    parse,
    referenced_identifiers,
)

# ADR-0010 §1.4.1: lo único que puede importar el framework web es
# `interfaces/http/`, con la única excepción explícita de `uvicorn` en
# `entrypoints/api_entrypoint.py` (es el punto de arranque, §2.1). La
# excepción es de ese fichero, no de todo el directorio `entrypoints/`: el
# resto de entrypoints (`cli.py`, `worker_entrypoint.py`) arrancan el worker,
# que no debe cargar Uvicorn (F4 de la revisión de M1).
FORBIDDEN_WEB_FRAMEWORK_MODULES = {"fastapi", "starlette", "pydantic", "uvicorn"}
API_ENTRYPOINT_FILE = ENTRYPOINTS_ROOT / "api_entrypoint.py"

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
    "Depends",
    "BackgroundTasks",
}

# `status` a secas no se puede prohibir como símbolo suelto: `job.status`,
# `download.status` y compañía son de dominio inevitable y darían falsos
# positivos constantes. Lo que ADR-0010 §1.4.1 quiere excluir es
# `fastapi.status.HTTP_xxx_*`; sus identificadores siguen todos este patrón,
# que ningún atributo de dominio reproduce por casualidad.
_FASTAPI_STATUS_CODE_PATTERN = re.compile(r"^HTTP_[0-9]{3}_")


def test_at1_web_framework_confined_to_http_interface() -> None:
    """AT-1: fastapi/starlette/pydantic/uvicorn no aparecen fuera de interfaces/http/."""
    violations: list[str] = []
    for path in domain_python_files():
        forbidden = imported_top_level_modules(parse(path)) & FORBIDDEN_WEB_FRAMEWORK_MODULES
        if path == API_ENTRYPOINT_FILE:
            forbidden -= {"uvicorn"}
        if forbidden:
            violations.append(f"{path}: {sorted(forbidden)}")

    assert not violations, (
        "Importaciones del framework web fuera de interfaces/http/ (única "
        "excepción: uvicorn en entrypoints/api_entrypoint.py):\n" + "\n".join(violations)
    )


def test_at2_worker_tree_has_no_web_framework_imports() -> None:
    """AT-2: el proceso worker no importa nada del framework web, sin excepción.

    No basta con recorrer `worker/`: el proceso `melora worker` arranca a
    través de `entrypoints/cli.py`, que a su vez llama a
    `entrypoints/worker_entrypoint.py`. Ninguno de los dos está bajo
    `worker/`, pero un import de nivel de módulo en cualquiera de ellos lo
    carga igual (F4 de la revisión de M1: `cli.py` importaba
    `api_entrypoint`, y ese importaba Uvicorn, en el mismo proceso que
    arranca el worker).
    """
    paths = [
        *iter_python_files(WORKER_ROOT),
        ENTRYPOINTS_ROOT / "worker_entrypoint.py",
        ENTRYPOINTS_ROOT / "cli.py",
    ]
    violations: list[str] = []
    for path in paths:
        forbidden = imported_top_level_modules(parse(path)) & FORBIDDEN_WEB_FRAMEWORK_MODULES
        if forbidden:
            violations.append(f"{path}: {sorted(forbidden)}")

    assert not violations, (
        "Importaciones del framework web en el árbol del proceso worker "
        "(worker/, cli.py, worker_entrypoint.py; el worker nunca sirve "
        "HTTP, ADR-0010 §2.3):\n" + "\n".join(violations)
    )


def test_at2b_worker_process_never_loads_uvicorn_or_fastapi() -> None:
    """AT-2b (de comportamiento): cierra el hueco que AT-2 (estático) no ve.

    AT-2 solo mira los imports que aparecen por su nombre en el propio
    fichero; no ve una importación transitiva a través de otro módulo
    (exactamente el caso de F4: ningún fichero de `worker/` ni
    `worker_entrypoint.py` menciona `uvicorn`, pero antes de F4 el proceso
    `melora worker` lo cargaba igual a través de `cli.py`). Se importa en un
    subproceso limpio el módulo que arranca ambos subcomandos y se comprueba
    `sys.modules` después de importarlo, sin invocar `main()` — el worker
    real se quedaría bloqueado en su bucle de latido.
    """
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; import melora.entrypoints.cli; "
            "loaded = sys.modules.keys(); "
            "assert 'uvicorn' not in loaded, 'uvicorn cargado en el proceso worker'; "
            "assert 'fastapi' not in loaded, 'fastapi cargado en el proceso worker'",
        ],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr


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


def test_at3b_no_fastapi_status_constants_outside_http_interface() -> None:
    """AT-3, desviación deliberada: `fastapi.status.HTTP_xxx_*` fuera de interfaces/http/.

    Ver el comentario de `_FASTAPI_STATUS_CODE_PATTERN`: se detecta por el
    patrón de nombre de las constantes reales del módulo, no por el símbolo
    `status` a secas.
    """
    violations: list[str] = []
    for path in domain_python_files():
        found = {
            identifier
            for identifier in referenced_identifiers(parse(path))
            if _FASTAPI_STATUS_CODE_PATTERN.match(identifier)
        }
        if found:
            violations.append(f"{path}: {sorted(found)}")

    assert not violations, (
        "Constantes de fastapi.status referenciadas fuera de "
        "interfaces/http/:\n" + "\n".join(violations)
    )
