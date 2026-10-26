"""El audio es de solo lectura para `api`; solo `artwork` es escribible (ADR-0010 §3).

`api` escribe las carátulas bajo `/data/media/artwork` (M27). Montar todo
`media` en lectura y escritura rompería la separación de ADR-0010; dejarlo en
solo lectura rompe la ingesta de carátulas (observado al levantar las
imágenes: `Read-only file system: '/data/media/artwork'`).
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


def test_api_artwork_is_a_writable_subpath_of_media() -> None:
    block = _service_block("api")
    assert re.search(
        r"type: volume\s+source: media\s+target: /data/media/artwork\s+"
        r"volume:\s+subpath: artwork\b",
        block,
    )
    assert "read_only" not in block


def test_api_waits_for_the_artwork_directory_to_exist() -> None:
    assert "media-init:" in _service_block("api")
    assert "mkdir" in _service_block("media-init")
    assert "/data/media/artwork" in _service_block("media-init")
