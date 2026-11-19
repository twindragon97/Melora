"""AT: invariantes del `Dockerfile` que nada mas fija (ADR-0010 §3.1, ADR-0044 §1 y §3).

Lee el fichero como texto, por etapas, sin construir nada. Los comentarios se
descartan antes de comprobar: explican por que `/backups` o el metapaquete NO van
en cierto sitio y los nombran, asi que no pueden contar como instruccion.
"""

from __future__ import annotations

import re

from tests.architecture._source_tree import SRC_ROOT

_DOCKERFILE = SRC_ROOT.parents[1] / "Dockerfile"
_STAGE_START = re.compile(r"^FROM\s+\S+\s+AS\s+(?P<name>\S+)\s*$", re.IGNORECASE)
_CLIENTE_SIN_MAJOR = re.compile(r"postgresql-client(?![\w-])")
_CLIENTE_CON_MAJOR = re.compile(r"postgresql-client-\d+(?![\w-])")


def _stages() -> dict[str, str]:
    """Texto de cada etapa, sin comentarios y con las continuaciones `\\` unidas."""
    stages: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in _DOCKERFILE.read_text(encoding="utf-8").splitlines():
        match = _STAGE_START.match(line.strip())
        if match:
            current = stages.setdefault(match.group("name"), [])
        elif current is not None and not line.lstrip().startswith("#"):
            current.append(line)
    return {name: "\n".join(lines).replace("\\\n", " ") for name, lines in stages.items()}


def test_la_lectura_ve_las_etapas_que_se_vigilan() -> None:
    assert {"runtime-base", "melora-api", "melora-worker"} <= _stages().keys()


def test_el_usuario_del_contenedor_tiene_uid_y_gid_fijos() -> None:
    base = _stages()["runtime-base"]

    assert re.search(r"groupadd\b[^\n]*--gid 999\b", base), "groupadd sin --gid 999"
    assert re.search(r"useradd\b[^\n]*--uid 999\b", base), "useradd sin --uid 999"


def test_el_cliente_de_postgresql_se_instala_con_major_explicito() -> None:
    api = _stages()["melora-api"]

    assert _CLIENTE_CON_MAJOR.search(api), "melora-api no instala postgresql-client-<major>"
    assert not _CLIENTE_SIN_MAJOR.search(api), "melora-api usa el metapaquete postgresql-client"


def test_el_cliente_de_postgresql_solo_esta_en_melora_api() -> None:
    stages = _stages()

    for name in ("runtime-base", "melora-worker"):
        assert "postgresql-client" not in stages[name], f"{name} instala el cliente de PostgreSQL"


def test_backups_no_existe_en_runtime_base_ni_en_el_worker() -> None:
    stages = _stages()

    for name in ("runtime-base", "melora-worker"):
        assert "/backups" not in stages[name], f"{name} crea o toca /backups"
