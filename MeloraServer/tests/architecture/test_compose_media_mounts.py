"""El audio es de solo lectura para `api`; las carátulas tienen su propio volumen (D-253).

`api` escribe las carátulas en `/data/artwork`, un volumen `artwork` aparte. Montar
`media` en lectura y escritura rompería la separación de ADR-0010; anidar el volumen
bajo `/data/media` (con `subpath` o como volumen) falla en Docker con
`mkdirat ...: read-only file system` (medido en Engine 29.8.0).

Las mismas garantías se exigen al compose de despliegue (`deploy/docker-compose.yml`,
ADR-0046 §4), que usa imágenes publicadas en vez de construirlas.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.architecture._source_tree import SRC_ROOT

_SERVER_ROOT = SRC_ROOT.parents[1]
_DEV_COMPOSE = _SERVER_ROOT / "docker-compose.yml"
_DEPLOY_COMPOSE = _SERVER_ROOT / "deploy" / "docker-compose.yml"

both_composes = pytest.mark.parametrize(
    "compose_path", [_DEV_COMPOSE, _DEPLOY_COMPOSE], ids=["dev", "deploy"]
)


def _text(compose_path: Path) -> str:
    return compose_path.read_text(encoding="utf-8")


def _service_block(compose_path: Path, name: str) -> str:
    match = re.search(rf"^  {name}:\n(.*?)(?=^  \S|^\S)", _text(compose_path), re.M | re.S)
    assert match, f"servicio {name} no encontrado en {compose_path.name}"
    return match.group(1)


def _without_comments(block: str) -> str:
    return "\n".join(line for line in block.splitlines() if not line.lstrip().startswith("#"))


@both_composes
def test_api_mounts_media_read_only(compose_path: Path) -> None:
    # El compose de despliegue admite una ruta del anfitrión para las pistas; el de desarrollo, no.
    assert re.search(
        r"^\s+- (media|\$\{MELORA_MEDIA_HOST_PATH:-media\}):/data/media:ro\s*$",
        _service_block(compose_path, "api"),
        re.M,
    )


@both_composes
def test_api_mounts_artwork_read_write_outside_media(compose_path: Path) -> None:
    block = _service_block(compose_path, "api")
    assert re.search(r"^\s+- artwork:/data/artwork\s*$", block, re.M)
    assert "read_only" not in block


@both_composes
def test_worker_does_not_mount_backups_nor_receive_backup_password(compose_path: Path) -> None:
    """El worker ejecuta yt-dlp: no debe ver las copias ni la credencial de lectura de la base."""
    worker = _without_comments(_service_block(compose_path, "worker"))
    assert not re.search(r":/backups\b", worker)
    assert not re.search(r"^\s+- \S*backups\S*:", worker, re.M)
    assert "MELORA_DB_BACKUP_PASSWORD" not in worker


@both_composes
def test_worker_gets_no_owner_nor_app_password(compose_path: Path) -> None:
    worker = _without_comments(_service_block(compose_path, "worker"))
    assert "MELORA_DB_OWNER_PASSWORD" not in worker
    assert "MELORA_DB_APP_PASSWORD" not in worker


@both_composes
def test_worker_mounts_keyring_and_instance_read_only(compose_path: Path) -> None:
    worker = _service_block(compose_path, "worker")
    assert "- keyring:/keyring:ro" in worker
    assert "- instance:/data/instance:ro" in worker


@both_composes
def test_restore_is_profile_gated_and_reads_backups_read_only(compose_path: Path) -> None:
    restore = _service_block(compose_path, "restore")
    assert 'profiles: ["restore"]' in restore
    assert ":/backups:ro" in restore


@both_composes
def test_api_mounts_backups_with_optional_host_path(compose_path: Path) -> None:
    api = _service_block(compose_path, "api")
    assert "- ${MELORA_BACKUP_HOST_PATH:-backups}:/backups" in api


@both_composes
def test_there_is_no_media_init_service(compose_path: Path) -> None:
    text = _text(compose_path)
    assert not re.search(r"^  media-init:", text, re.M)
    assert "media-init" not in text


@both_composes
def test_no_mount_nests_under_media_or_uses_subpath(compose_path: Path) -> None:
    text = _text(compose_path)
    assert "subpath" not in text
    assert not re.search(r"target:\s*/data/media/", text)
    assert not re.search(r"\w+:/data/media/", text)


def test_deploy_compose_uses_published_images_and_never_builds() -> None:
    text = _without_comments(_text(_DEPLOY_COMPOSE))
    assert not re.search(r"^\s+build:", text, re.M)
    assert "image: ghcr.io/twindragon97/melora-api:${MELORA_VERSION:-latest}" in _service_block(
        _DEPLOY_COMPOSE, "api"
    )
    assert "image: ghcr.io/twindragon97/melora-worker:${MELORA_VERSION:-latest}" in _service_block(
        _DEPLOY_COMPOSE, "worker"
    )
