"""`deploy/PARAMETERS.md` nombra toda variable `MELORA_*` que el código del servidor lee.

Criterio de extracción, sin importar el código (como el resto de `tests/architecture`):

1. Todo literal de cadena `"MELORA_NOMBRE"` completo en `src/melora` (sin migraciones). Los prefijos que acaban en `_`
   (`MELORA_OWNER_`, `MELORA_PASSWORD_`, `MELORA_DB_`) no son variables y quedan fuera.
2. Los nombres que `config.py` y `identity/passwords.py` construyen como `f"{_ENV_PREFIX}NOMBRE"`.
3. Los del ritmo de Last.fm, que `config.py` construye como `MELORA_LASTFM_` + sufijo (`number("RATE_MAX", ...)`).
4. Las variantes `_FILE` de las contraseñas de rol y de las tres del Owner, que se derivan en el código con un
   f-string y no aparecen enteras en ningún literal.

Quedan fuera a propósito, porque no las lee el código Python: las del script de roles de `postgres`
(`MELORA_ROLES_ALIGN`, `MELORA_DB_SECRETS_DIR`...) y `MELORA_TEST_DB_NAME`, que son de desarrollo.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from tests.architecture._source_tree import SRC_ROOT, iter_python_files

PARAMETERS_DOC = Path(__file__).resolve().parents[2] / "deploy" / "PARAMETERS.md"
_REPO_ROOT = Path(__file__).resolve().parents[3]
PUBLISHED_COMPOSES = (_REPO_ROOT / "docker-compose.yml", _REPO_ROOT / "docker-compose.restore.yml")

_FULL_NAME = re.compile(r'"(MELORA_[A-Z0-9_]*[A-Z0-9])"')
_PREFIXED_NAME = re.compile(r'f"\{_ENV_PREFIX\}([A-Z0-9_]*[A-Z0-9])"')
_PACER_SUFFIX = re.compile(r'number\("([A-Z0-9_]+)",')
_DERIVED_FILE_NAMES = {
    f"MELORA_DB_{role}_PASSWORD_FILE" for role in ("OWNER", "APP", "WORKER", "BACKUP")
} | {f"MELORA_OWNER_{field}_FILE" for field in ("USERNAME", "EMAIL", "PASSWORD")}
_MINIMUM_EXPECTED_NAMES = 100


def _read_variables() -> set[str]:
    names = set(_DERIVED_FILE_NAMES)
    for path in iter_python_files(SRC_ROOT):
        if "migrations" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        names.update(_FULL_NAME.findall(text))
        if path.name == "config.py":
            names.update(f"MELORA_{suffix}" for suffix in _PREFIXED_NAME.findall(text))
            names.update(f"MELORA_LASTFM_{suffix}" for suffix in _PACER_SUFFIX.findall(text))
        if path.name == "passwords.py":
            names.update(f"MELORA_PASSWORD_{suffix}" for suffix in _PREFIXED_NAME.findall(text))
    return names


def test_la_extraccion_encuentra_las_variables_conocidas() -> None:
    names = _read_variables()

    assert len(names) >= _MINIMUM_EXPECTED_NAMES, len(names)
    assert {
        "MELORA_TRUSTED_PROXIES",
        "MELORA_LASTFM_RATE_MAX",
        "MELORA_PASSWORD_ARGON2_MEMORY_KIB",
        "MELORA_YTDLP_AUTO_UPDATE",
        "MELORA_LOG_LEVEL",
        "MELORA_WORKER_SLOTS",
    } <= names


def test_parameters_md_nombra_toda_variable_que_el_codigo_lee() -> None:
    documented = PARAMETERS_DOC.read_text(encoding="utf-8")

    # Con límites de palabra: `MELORA_SECRET_KEY` no se da por documentada por aparecer dentro de `..._KEY_FILE`.
    missing = sorted(
        name
        for name in _read_variables()
        if re.search(rf"(?<![A-Z0-9_]){name}(?![A-Z0-9_])", documented) is None
    )

    assert missing == [], f"faltan en deploy/PARAMETERS.md: {missing}"


def _published_compose_variables() -> set[str]:
    """Variables `MELORA_*` que el compose publicado fija en el entorno de algún servicio."""
    variables: set[str] = set()
    for compose_path in PUBLISHED_COMPOSES:
        services = yaml.safe_load(compose_path.read_text(encoding="utf-8"))["services"]
        for service in services.values():
            variables.update(name for name in service.get("environment") or {} if name.startswith("MELORA_"))
    return variables


def test_las_variables_del_compose_publicado_las_lee_el_codigo_y_las_documenta_parameters_md() -> None:
    declared = _published_compose_variables()
    assert len(declared) >= 10, declared

    unread = sorted(declared - _read_variables())
    assert unread == [], f"el compose publicado fija variables que el código no lee: {unread}"

    documented = PARAMETERS_DOC.read_text(encoding="utf-8")
    undocumented = sorted(
        name for name in declared if re.search(rf"(?<![A-Z0-9_]){name}(?![A-Z0-9_])", documented) is None
    )
    assert undocumented == [], f"faltan en deploy/PARAMETERS.md: {undocumented}"
