"""AT: los defectos de contenedor viven en el `Dockerfile`, no en el compose.

El compose publicado fija unos pocos valores que difieren del defecto del codigo.
Para poder retirarlos del compose sin cambiar el comportamiento en contenedor, la
imagen tiene que traerlos como `ENV` en la etapa que corresponde. Lee el fichero
como texto, sin Docker; los comentarios se descartan antes de comprobar.
"""

from __future__ import annotations

import re

import pytest
import yaml

from tests.architecture._source_tree import SRC_ROOT

_DOCKERFILE = SRC_ROOT.parents[1] / "Dockerfile"
_STAGE_START = re.compile(r"^FROM\s+\S+\s+AS\s+(?P<name>\S+)\s*$", re.IGNORECASE)
_ENV_PAIR = re.compile(r"(?P<name>[A-Z][A-Z0-9_]*)=(?P<value>\"[^\"]*\"|\S+)")

# (etapa, variable, valor): lo que el compose fija y el codigo no trae por defecto.
_CONTAINER_DEFAULTS = [
    ("runtime-base", "PUID", "1000"),
    ("runtime-base", "PGID", "1000"),
    ("melora-api", "MELORA_API_HOST", "0.0.0.0"),
    ("melora-api", "MELORA_NIGHTLY_BACKUP_ENABLED", "true"),
    ("melora-worker", "MELORA_WORKER_SLOTS", "4"),
]


def _env_by_stage() -> dict[str, dict[str, str]]:
    """Los `ENV` que declara cada etapa en su propio texto, sin herencia."""
    stages: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in _DOCKERFILE.read_text(encoding="utf-8").splitlines():
        match = _STAGE_START.match(line.strip())
        if match:
            current = stages.setdefault(match.group("name"), [])
        elif current is not None and not line.lstrip().startswith("#"):
            current.append(line)
    result: dict[str, dict[str, str]] = {}
    for name, lines in stages.items():
        text = "\n".join(lines).replace("\\\n", " ")
        values: dict[str, str] = {}
        for instruction in text.splitlines():
            if instruction.startswith("ENV "):
                for pair in _ENV_PAIR.finditer(instruction[4:]):
                    values[pair.group("name")] = pair.group("value").strip('"')
        result[name] = values
    return result


@pytest.mark.parametrize(("stage", "name", "value"), _CONTAINER_DEFAULTS)
def test_el_dockerfile_trae_el_defecto_de_contenedor(stage: str, name: str, value: str) -> None:
    declared = _env_by_stage()[stage]

    assert declared.get(name) == value, f"{stage} no declara ENV {name}={value} (tiene {declared.get(name)!r})"


_DEVELOPMENT_COMPOSE = SRC_ROOT.parents[1] / "docker-compose.yml"


@pytest.mark.parametrize("service", ["api", "worker", "restore"])
@pytest.mark.parametrize(("name", "expected"), [("PUID", "${PUID:-999}"), ("PGID", "${PGID:-999}")])
def test_el_compose_de_desarrollo_conserva_999_para_puid_y_pgid(service: str, name: str, expected: str) -> None:
    """La imagen trae 1000 por defecto; el desarrollo debe seguir en 999 para no cambiar de dueno sus volumenes."""
    compose = yaml.safe_load(_DEVELOPMENT_COMPOSE.read_text(encoding="utf-8"))

    environment = compose["services"][service]["environment"]

    assert environment.get(name) == expected, f"{service} no fija {name}={expected} (tiene {environment.get(name)!r})"
