"""El cableado del runner de copia manual en `create_app` es el correcto.

Que `build_admin_backup_router` EXIJA sus colaboradores (lanza `ValueError` si faltan) protege del olvido,
no de pasar el valor malo. Y las pruebas de la ruta usan una pasada doblada, asi que quitar
`require_attempt_mark=True` de `app.py` dejaba la bateria entera verde mientras volvia el defecto que
cerro la negativa del camino manual: con el volumen de instancia de solo lectura, cada pulsacion de
«Back up now» se aceptaba y dejaba un `.partial` con un volcado dentro.

Lo que vigila esta prueba, leyendo `src/melora/interfaces/http/app.py` con `ast` (sin importar nada):

* `create_app` construye `ManualBackupRunner(<lambda>, ...)` y el cuerpo de esa lambda llama a
  `run_backup_pass(..., require_attempt_mark=True)` con el literal `True`;
* el runner que recibe `build_admin_backup_router` (2.o argumento posicional) es la MISMA variable a la
  que se asigno ese `ManualBackupRunner(...)`;
* la llamada a `build_admin_backup_router` pasa por palabra clave `read_last_good_backup_at`,
  `read_last_attempt_at` y `audit_request`, y ninguno es el literal `None`.

Puntos ciegos que esta prueba NO cubre (decirlo es parte de la guarda):
* un runner construido fuera de `create_app` o por una fabrica distinta de `ManualBackupRunner`;
* el primer argumento de `ManualBackupRunner` si no es una lambda con una llamada directa a
  `run_backup_pass` (una funcion con nombre, `functools.partial`, una variable intermedia): la guarda
  FALLA en vez de dejarlo pasar, porque no puede verificarlo;
* `require_attempt_mark` pasado por variable o `**kwargs`: solo vale el literal `True`;
* que el valor de cada colaborador sea el bueno: solo se comprueba que se pasa y no es `None`
  (un `lambda: None` o un colaborador equivocado no se ven);
* que `run_backup_pass` honre de verdad `require_attempt_mark` (eso lo prueban las pruebas del propio
  paso de copia).
"""

from __future__ import annotations

import ast
from pathlib import Path

APP_FILE = (
    Path(__file__).resolve().parents[2] / "src" / "melora" / "interfaces" / "http" / "app.py"
)
REQUIRED_COLLABORATORS = ("read_last_good_backup_at", "read_last_attempt_at", "audit_request")


def _create_app() -> ast.FunctionDef:
    tree = ast.parse(APP_FILE.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "create_app":
            return node
    raise AssertionError(f"No hay `create_app` en {APP_FILE}: la guarda del cableado manual no puede leerla.")


def _callee_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _calls_named(root: ast.AST, name: str) -> list[ast.Call]:
    return [n for n in ast.walk(root) if isinstance(n, ast.Call) and _callee_name(n) == name]


def _manual_runner_assignment() -> tuple[str, ast.Call]:
    """Devuelve (variable, llamada) de `variable = ManualBackupRunner(...)` dentro de `create_app`."""
    found: list[tuple[str, ast.Call]] = []
    for node in ast.walk(_create_app()):
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and _callee_name(node.value) == "ManualBackupRunner"
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            found.append((node.targets[0].id, node.value))
    assert len(found) == 1, (
        "`create_app` debe asignar exactamente un `x = ManualBackupRunner(...)` y se encontraron "
        f"{len(found)}. Si el runner manual se cablea de otra forma, esta guarda no puede verificarlo: "
        "actualizala en vez de borrarla, porque sin ella quitar `require_attempt_mark=True` deja la "
        "bateria verde."
    )
    return found[0]


def test_manual_runner_runs_the_pass_with_require_attempt_mark_true() -> None:
    _, runner_call = _manual_runner_assignment()
    assert runner_call.args, (
        "`ManualBackupRunner(...)` se llama sin argumento posicional: la guarda espera la lambda de la "
        "pasada como primer argumento."
    )
    pass_factory = runner_call.args[0]
    assert isinstance(pass_factory, ast.Lambda), (
        "El primer argumento de `ManualBackupRunner` ya no es una lambda; la guarda no puede ver que se "
        "pase `require_attempt_mark=True`. Adaptala (y documenta el nuevo punto ciego) antes de aceptar el cambio."
    )
    pass_calls = _calls_named(pass_factory.body, "run_backup_pass")
    assert len(pass_calls) == 1, (
        "La lambda del runner manual debe llamar a `run_backup_pass` exactamente una vez y se "
        f"encontraron {len(pass_calls)}."
    )
    marks = [k for k in pass_calls[0].keywords if k.arg == "require_attempt_mark"]
    assert len(marks) == 1 and isinstance(marks[0].value, ast.Constant) and marks[0].value.value is True, (
        "El runner manual de `create_app` debe llamar a `run_backup_pass(..., require_attempt_mark=True)`. "
        "Importa porque, sin ello, con el volumen de instancia de solo lectura cada pulsacion de «Back up "
        "now» se acepta y deja un `.partial` con un volcado dentro (la nocturna puede seguir sin marca; la "
        "manual se niega). Las pruebas de la ruta usan una pasada doblada y no lo detectan."
    )


def test_admin_backup_router_receives_the_manual_runner_and_all_collaborators() -> None:
    runner_name, _ = _manual_runner_assignment()
    router_calls = _calls_named(_create_app(), "build_admin_backup_router")
    assert len(router_calls) == 1, (
        f"`create_app` debe llamar a `build_admin_backup_router` una vez y se encontraron {len(router_calls)}."
    )
    router_call = router_calls[0]

    runner_arg = router_call.args[1] if len(router_call.args) > 1 else None
    assert isinstance(runner_arg, ast.Name) and runner_arg.id == runner_name, (
        f"El 2.o argumento de `build_admin_backup_router` debe ser la variable `{runner_name}` "
        "(el `ManualBackupRunner` con `require_attempt_mark=True`). Si se pasa otro runner, la ruta usa un "
        "cableado que esta guarda no vigila."
    )

    passed = {k.arg: k.value for k in router_call.keywords if k.arg}
    for collaborator in REQUIRED_COLLABORATORS:
        value = passed.get(collaborator)
        assert value is not None and not (isinstance(value, ast.Constant) and value.value is None), (
            f"`create_app` no pasa `{collaborator}=` (o pasa `None`) a `build_admin_backup_router`. El "
            "router lanza `ValueError` si falta, pero alguien podria quitar ese `ValueError` junto con el "
            "argumento: sin este colaborador la ruta manual no puede leer la ultima copia buena / el "
            "ultimo intento ni auditar la peticion."
        )
