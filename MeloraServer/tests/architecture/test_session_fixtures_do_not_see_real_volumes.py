"""Una fixture de ambito mayor que funcion no puede ver los volumenes reales del owner.

pytest construye las fixtures de ambito mayor ANTES que las autouse de funcion de
`tests/conftest.py` que redirigen `/backups` y `/data/instance`. Una fixture de sesion, modulo,
paquete o clase que toque esos volumenes los ve REALES durante todo su ambito (puede ser el disco
externo del owner); ya ocurrio dos veces que una prueba escribiera ahi.

Lo que vigila esta prueba, leyendo el arbol con `ast` (sin importar nada):

* Ambito: es "mayor que funcion" todo lo que NO sea el literal `function`. Un `scope` calculado, pasado
  por variable no resoluble, por `**kwargs` o por un callable cuenta como mayor: ante la duda, se
  vigila. Una constante de modulo con un literal se resuelve, y tambien un alias de modulo
  `session_fixture = pytest.fixture(scope="session")` usado como decorador.
* Tres puntos de contacto con el volumen real:
  - configuracion: `load_settings()` o `Settings(...)` sin `backup_dir=` en la misma funcion;
  - volumen de instancia: `security_journal_directory`, `_INSTANCE_ROOT` o un literal `/data/instance...`;
  - volumen de copias: `backup_volume_directory` o un literal `/backups...`. La constante
    `BACKUP_DIR` NO cuenta: `concurrency_settings` la usa legitimamente para comprobar que la
    redireccion no es la real.
* Indireccion: se sigue por NOMBRE, de forma transitiva, a traves de las funciones definidas en
  `tests/` y en `src/` (llamadas `f()` o `obj.f()`). Un nombre con alguna definicion en `tests/` se
  sobreaproxima (basta una que llegue al volumen); uno definido solo en `src/` exige que TODAS sus
  definiciones lleguen, porque nombres como `close`, `run` u `open` colisionan y dispararian la
  guarda sin motivo.

Puntos ciegos que esta prueba NO cubre (decirlo es parte de la guarda):
* llamadas `modulo.funcion()` o `objeto.metodo()` hacia `src/`: solo se siguen las llamadas por
  nombre simple (`funcion()`) hacia `src/`, y las de atributo solo hacia ayudantes definidos en
  `tests/` y no en `src/`. Sin tipos no se sabe a que clase llama `x.run()`, y seguirlas todas
  convertia la guarda en ruido (medido: la bateria actual salia roja por cadenas `close -> ... ->
  create_app`);
* indireccion que no sea una llamada por nombre: una funcion pasada como valor (`map(f, ...)`,
  `callbacks=[f]`), `getattr`, `importlib`, despacho por diccionario o herencia/metodos resueltos
  dinamicamente;
* un nombre de `src/` ambiguo (varias definiciones, no todas llegan al volumen): la llamada no se
  sigue, aunque la implementacion elegida en ejecucion si llegue;
* abrir `BACKUP_DIR` directamente (`Path(BACKUP_DIR).mkdir()`): la constante no es un punto de
  contacto vigilado;
* rutas construidas sin literal completo (`Path("/data") / "instance"`, concatenaciones, variables
  de entorno);
* fixtures que no son un decorador reconocible (`pytest.fixture(func, scope=...)` en forma de
  llamada), `pytest_plugins` y hooks de coleccion (`pytest_sessionstart`, `setup_module`, ...),
  que tambien corren antes de las autouse de funcion;
* una funcion de `src/` que reciba el directorio por parametro tambien cuenta como contacto si en
  algun camino cae al volumen real por defecto: se avisa aunque el llamador lo inyecte (falso
  positivo conservador, se resuelve con un ayudante propio en `tests/` que pase `backup_dir=`).
"""

from __future__ import annotations

import ast
from pathlib import Path

TESTS_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = TESTS_ROOT.parent / "src"

FUNCTION_SCOPE = "function"
INSTANCE_NAMES = {"security_journal_directory", "_INSTANCE_ROOT"}
BACKUP_NAMES = {"backup_volume_directory"}
SETTINGS_FACTORIES = {"load_settings", "Settings"}
INSTANCE_PREFIX = "/data/instance"
BACKUP_PREFIX = "/backups"
# `load_settings` se juzga por su regla propia (backup_dir=), no por lo que hace por dentro.
NOT_PROPAGATED = {"load_settings"}

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _simple_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _module_constants(tree: ast.Module) -> dict[str, str]:
    constants: dict[str, str] = {}
    for statement in tree.body:
        if (
            isinstance(statement, ast.Assign)
            and isinstance(statement.value, ast.Constant)
            and isinstance(statement.value.value, str)
        ):
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    constants[target.id] = statement.value.value
    return constants


def _module_fixture_aliases(tree: ast.Module) -> dict[str, ast.Call]:
    """`session_fixture = pytest.fixture(scope="session")` -> {"session_fixture": <Call>}."""
    aliases: dict[str, ast.Call] = {}
    for statement in tree.body:
        if (
            isinstance(statement, ast.Assign)
            and isinstance(statement.value, ast.Call)
            and _simple_name(statement.value.func) == "fixture"
        ):
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    aliases[target.id] = statement.value
    return aliases


def _scope_of_call(call: ast.Call, constants: dict[str, str]) -> str:
    """Ambito declarado en una llamada `fixture(...)`; "?" si no se puede saber."""
    if call.args:
        return "?"
    scope = FUNCTION_SCOPE
    for keyword in call.keywords:
        if keyword.arg is None:
            return "?"
        if keyword.arg != "scope":
            continue
        value = keyword.value
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            scope = value.value
        elif isinstance(value, ast.Name) and value.id in constants:
            scope = constants[value.id]
        else:
            return "?"
    return scope


def _fixture_scope(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    constants: dict[str, str],
    aliases: dict[str, ast.Call],
) -> str | None:
    """Ambito de una fixture; None si la funcion no es fixture."""
    for decorator in function.decorator_list:
        if isinstance(decorator, ast.Call) and _simple_name(decorator.func) == "fixture":
            return _scope_of_call(decorator, constants)
        if isinstance(decorator, ast.Name) and decorator.id in aliases:
            return _scope_of_call(aliases[decorator.id], constants)
        if _simple_name(decorator) == "fixture":
            return FUNCTION_SCOPE
    return None


def _passes_backup_dir(function: ast.AST) -> bool:
    return any(
        isinstance(node, ast.Call) and any(keyword.arg == "backup_dir" for keyword in node.keywords)
        for node in ast.walk(function)
    )


def _direct_findings(function: ast.AST) -> dict[str, str]:
    """Contactos directos con un volumen real: {tipo: evidencia}."""
    findings: dict[str, str] = {}
    redirects_backup_dir = _passes_backup_dir(function)
    for node in ast.walk(function):
        name = _simple_name(node)
        if isinstance(node, ast.Call):
            callee = _simple_name(node.func)
            if callee in SETTINGS_FACTORIES and not redirects_backup_dir:
                findings["settings"] = f"{callee}() sin backup_dir="
        if name in INSTANCE_NAMES:
            findings["instance"] = name or ""
        elif name in BACKUP_NAMES:
            findings["backup"] = name or ""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value.startswith(INSTANCE_PREFIX):
                findings["instance"] = repr(node.value)
            elif node.value.startswith(BACKUP_PREFIX):
                findings["backup"] = repr(node.value)
    return findings


def _called_names(function: ast.AST) -> tuple[set[str], set[str]]:
    """(llamadas `f()`, llamadas `obj.f()`) hechas dentro de la funcion."""
    plain: set[str] = set()
    attribute: set[str] = set()
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                plain.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                attribute.add(node.func.attr)
    return plain, attribute


class _Reach:
    """Tipos de volumen alcanzables por nombre de funcion, segun como se llame."""

    def __init__(self, by_plain_call: dict[str, dict[str, str]], by_method_call: dict[str, dict[str, str]]):
        self._by_plain_call = by_plain_call
        self._by_method_call = by_method_call

    def of_call(self, function: ast.AST) -> dict[str, str]:
        plain, attribute = _called_names(function)
        found: dict[str, str] = {}
        for callee in plain:
            for kind, evidence in self._by_plain_call.get(callee, {}).items():
                found.setdefault(kind, f"{callee}() -> {evidence}")
        for callee in attribute:
            for kind, evidence in self._by_method_call.get(callee, {}).items():
                found.setdefault(kind, f".{callee}() -> {evidence}")
        return found


def _reachable_kinds(test_sources: dict[str, str], extra_sources: dict[str, str]) -> _Reach:
    """Por nombre de funcion: tipos de volumen que alcanza, directa o transitivamente.

    Una llamada por nombre es ambigua cuando hay varias definiciones (`close`, `run`, `open` en
    `src/`): seguirlas todas llenaria la guarda de falsos positivos. Reglas:
    * `f()` con alguna definicion en `tests/` (ayudantes de pruebas, donde se quiere sobreaproximar):
      basta con que UNA definicion de `tests/` llegue al volumen. Si `f` solo se define en `src/`
      hacen falta TODAS sus definiciones.
    * `obj.f()` solo se sigue si `f` se define en `tests/` y NO en `src/`: sin tipos no se sabe a que
      clase llama, y `read`, `run` o `close` existen por docenas en `src/`.
    """
    definitions: list[tuple[str, bool, ast.AST]] = []
    for is_test, sources in ((True, test_sources), (False, extra_sources)):
        for source in sources.values():
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, _FUNCTIONS) and node.name not in NOT_PROPAGATED:
                    definitions.append((node.name, is_test, node))

    calls = [_called_names(node) for _, _, node in definitions]
    per_definition: list[dict[str, str]] = [dict(_direct_findings(node)) for _, _, node in definitions]
    names = {name for name, _, _ in definitions}
    defined_in_tests = {name for name, is_test, _ in definitions if is_test}

    indexes_by_name: dict[str, list[int]] = {}
    for index, (name, _, _) in enumerate(definitions):
        indexes_by_name.setdefault(name, []).append(index)

    def exposed(name: str) -> dict[str, str]:
        found = [per_definition[i] for i in indexes_by_name[name]]
        if name in defined_in_tests:
            found = [per_definition[i] for i in indexes_by_name[name] if definitions[i][1]]
            merged: dict[str, str] = {}
            for kinds in found:
                for kind, evidence in kinds.items():
                    merged.setdefault(kind, evidence)
            return merged
        common = set.intersection(*(set(kinds) for kinds in found))
        return {kind: found[0][kind] for kind in common}

    defined_in_source = {name for name, is_test, _ in definitions if not is_test}
    method_followable = defined_in_tests - defined_in_source

    changed = True
    while changed:
        changed = False
        for index, (plain, attribute) in enumerate(calls):
            followed = (plain & names) | (attribute & method_followable)
            for callee in followed:
                for kind, evidence in exposed(callee).items():
                    if kind not in per_definition[index]:
                        per_definition[index][kind] = f"{callee}() -> {evidence}"
                        changed = True
    by_plain_call = {name: exposed(name) for name in names}
    return _Reach(by_plain_call, {name: by_plain_call[name] for name in method_followable})


def _offending_fixtures(
    test_sources: dict[str, str], extra_sources: dict[str, str] | None = None
) -> dict[str, list[str]]:
    """{fichero: ["fixture: motivo", ...]} para las fixtures de ambito mayor que tocan un volumen real."""
    reached = _reachable_kinds(test_sources, extra_sources or {})
    offenders: dict[str, list[str]] = {}
    for path, source in test_sources.items():
        tree = ast.parse(source)
        constants = _module_constants(tree)
        aliases = _module_fixture_aliases(tree)
        for node in ast.walk(tree):
            if not isinstance(node, _FUNCTIONS):
                continue
            scope = _fixture_scope(node, constants, aliases)
            if scope is None or scope == FUNCTION_SCOPE:
                continue
            kinds = {**reached.of_call(node), **_direct_findings(node)}
            for kind, evidence in sorted(kinds.items()):
                offenders.setdefault(path, []).append(f"{node.name} [scope={scope}] {kind}: {evidence}")
    return offenders


def _read_tree(root: Path, base: Path) -> dict[str, str]:
    return {
        path.relative_to(base).as_posix(): path.read_text(encoding="utf-8")
        for path in root.rglob("*.py")
    }


def test_ninguna_fixture_de_ambito_mayor_ve_un_volumen_real() -> None:
    offenders = _offending_fixtures(
        _read_tree(TESTS_ROOT, TESTS_ROOT), _read_tree(SOURCE_ROOT, SOURCE_ROOT.parent)
    )

    assert offenders == {}, (
        "fixtures de ambito mayor que funcion (o de ambito no determinable) tocan el volumen real de "
        "copias o de instancia antes de que actue la guarda de funcion: " + repr(offenders)
    )


def _kinds(source: str, extra: dict[str, str] | None = None) -> set[str]:
    found = _offending_fixtures({"t.py": source}, extra)
    return {entry.split(" ")[2].rstrip(":") for entry in found.get("t.py", [])}


def test_el_detector_ve_la_configuracion_sin_redireccion() -> None:
    bad = "import pytest\n@pytest.fixture(scope='session')\ndef s():\n    return load_settings()\n"
    good = (
        "import pytest\n@pytest.fixture(scope='session')\ndef s():\n"
        "    return dataclasses.replace(load_settings(), backup_dir='x')\n"
    )
    per_function = "@pytest.fixture\ndef s():\n    return load_settings()\n"
    explicit_function = "@pytest.fixture(scope='function')\ndef s():\n    return load_settings()\n"

    assert _kinds(bad) == {"settings"}
    assert _kinds(good) == set()
    assert _kinds(per_function) == set()
    assert _kinds(explicit_function) == set()
    assert _kinds("@pytest.fixture(scope='module')\ndef s():\n    return Settings(db='x')\n") == {"settings"}


def test_el_detector_ve_el_volumen_de_instancia_y_el_de_copias() -> None:
    template = "import pytest\n@pytest.fixture(scope='session')\ndef s():\n    {body}\n"

    assert _kinds(template.format(body="return security_journal_directory()")) == {"instance"}
    assert _kinds(template.format(body="return config._INSTANCE_ROOT")) == {"instance"}
    assert _kinds(template.format(body="return Path('/data/instance/x.jsonl')")) == {"instance"}
    assert _kinds(template.format(body="return backup_volume_directory()")) == {"backup"}
    assert _kinds(template.format(body="return Path('/backups')")) == {"backup"}
    assert _kinds(template.format(body="return tmp_path_factory.mktemp('x')")) == set()


def test_el_detector_sigue_ayudantes_indirectos_en_tests_y_en_src() -> None:
    chained = (
        "import pytest\n"
        "def leaf():\n    return security_journal_directory()\n"
        "def middle():\n    return leaf()\n"
        "@pytest.fixture(scope='session')\n"
        "def s():\n    return helper.middle()\n"
    )
    in_source = {"src/m.py": "def run_pass():\n    return backup_volume_directory()\n"}
    caller = "@pytest.fixture(scope='package')\ndef s():\n    return run_pass()\n"
    harmless = "def leaf():\n    return 1\n@pytest.fixture(scope='session')\ndef s():\n    return leaf()\n"

    assert _kinds(chained) == {"instance"}
    assert _kinds(caller, in_source) == {"backup"}
    assert _kinds(harmless) == set()


def test_el_detector_trata_un_ambito_no_literal_como_mayor_que_funcion() -> None:
    leak = "    return security_journal_directory()\n"
    cases = {
        "variable": "SCOPE = pick()\n@pytest.fixture(scope=SCOPE)\ndef s():\n" + leak,
        "llamada": "@pytest.fixture(scope=pick())\ndef s():\n" + leak,
        "callable": "@pytest.fixture(scope=lambda name, config: 'session')\ndef s():\n" + leak,
        "kwargs": "@pytest.fixture(**OPTIONS)\ndef s():\n" + leak,
        "constante": "SCOPE = 'session'\n@pytest.fixture(scope=SCOPE)\ndef s():\n" + leak,
        "alias": "wide = pytest.fixture(scope='session')\n@wide\ndef s():\n" + leak,
        "pytest_asyncio": "@pytest_asyncio.fixture(scope='session', autouse=True)\nasync def s():\n" + leak,
    }
    safe = {
        "constante de funcion": "SCOPE = 'function'\n@pytest.fixture(scope=SCOPE)\ndef s():\n" + leak,
        "alias de funcion": "narrow = pytest.fixture(scope='function')\n@narrow\ndef s():\n" + leak,
    }

    for label, source in cases.items():
        assert _kinds(source) == {"instance"}, label
    for label, source in safe.items():
        assert _kinds(source) == set(), label
