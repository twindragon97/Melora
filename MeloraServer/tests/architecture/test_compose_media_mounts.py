"""El audio es de solo lectura para `api`; las carátulas tienen su propio volumen (D-253).

`api` escribe las carátulas en `/data/artwork`, un volumen `artwork` aparte. Montar
`media` en lectura y escritura rompería la separación de ADR-0010; anidar el volumen
bajo `/data/media` (con `subpath` o como volumen) falla en Docker con
`mkdirat ...: read-only file system` (medido en Engine 29.8.0).
"""

from __future__ import annotations

import re

from tests.architecture._source_tree import SRC_ROOT

_COMPOSE = (SRC_ROOT.parents[1] / "docker-compose.yml").read_text(encoding="utf-8")


def _service_block(name: str) -> str:
    match = re.search(rf"^  {name}:\n(.*?)(?=^  \S|^\S)", _COMPOSE, re.M | re.S)
    assert match, f"servicio {name} no encontrado"
    return match.group(1)


def test_api_mounts_media_read_only() -> None:
    assert "- media:/data/media:ro" in _service_block("api")


def test_api_mounts_artwork_read_write_outside_media() -> None:
    block = _service_block("api")
    assert re.search(r"^\s+- artwork:/data/artwork\s*$", block, re.M)
    assert "read_only" not in block


def test_there_is_no_media_init_service() -> None:
    assert not re.search(r"^  media-init:", _COMPOSE, re.M)
    assert "media-init" not in _COMPOSE


def test_no_mount_nests_under_media_or_uses_subpath() -> None:
    assert "subpath" not in _COMPOSE
    assert not re.search(r"target:\s*/data/media/", _COMPOSE)
    assert not re.search(r"\w+:/data/media/", _COMPOSE)
