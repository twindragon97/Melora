"""El Dockerfile de la imagen de PostgreSQL de Melora copia los dos scripts a su sitio y fija el punto de entrada.

Con un servicio `build:` o una imagen publicada ya no hay `configs:` que monten los scripts, así que
lo que el Dockerfile copia y dónde es lo único que los pone en el contenedor.
"""

from __future__ import annotations

import re

from tests.architecture._source_tree import SRC_ROOT

_DOCKER_DIR = SRC_ROOT.parents[1] / "docker"
_DOCKERFILE = _DOCKER_DIR / "postgres" / "Dockerfile"

_EXPECTED_COPIES = {
    "postgres/melora-postgres-entrypoint.sh": "/usr/local/bin/melora-postgres-entrypoint.sh",
    "postgres-init/01-init-roles.sh": "/docker-entrypoint-initdb.d/01-init-roles.sh",
}


def _instructions() -> list[str]:
    """Instrucciones del Dockerfile sin comentarios, con las continuaciones de línea unidas."""
    text = _DOCKERFILE.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\\\n", " ")
    return [
        line.strip()
        for line in text.split("\n")
        if line.strip() and not line.strip().startswith("#")
    ]


def test_dockerfile_starts_from_the_official_alpine_image() -> None:
    assert _instructions()[0] == "FROM postgres:16-alpine"


def test_dockerfile_copies_exactly_the_two_scripts_to_their_paths() -> None:
    copies: dict[str, str] = {}
    for instruction in _instructions():
        if not instruction.startswith("COPY "):
            continue
        arguments = [part for part in instruction.split()[1:] if not part.startswith("--")]
        assert len(arguments) == 2, f"COPY con forma inesperada: {instruction}"
        copies[arguments[0]] = arguments[1]
    assert copies == _EXPECTED_COPIES


def test_copied_scripts_are_readable_and_executable_only() -> None:
    for instruction in _instructions():
        if instruction.startswith("COPY "):
            assert re.search(r"--chmod=0?555\b", instruction), instruction


def test_copied_source_files_exist_in_the_build_context() -> None:
    for source in _EXPECTED_COPIES:
        assert (_DOCKER_DIR / source).is_file(), source


def test_dockerfile_sets_the_entrypoint_and_default_command() -> None:
    instructions = _instructions()
    assert (
        'ENTRYPOINT ["bash", "/usr/local/bin/melora-postgres-entrypoint.sh"]' in instructions
    )
    assert 'CMD ["postgres"]' in instructions
