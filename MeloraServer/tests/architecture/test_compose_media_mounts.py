"""El audio es de solo lectura para `api`; las carátulas tienen su propio volumen.

`api` escribe las carátulas en `/data/artwork`, un volumen `artwork` aparte. Montar
las pistas en lectura y escritura en `api` rompería la separación entre audio y carátulas; anidar el volumen
bajo `/data/media` (con `subpath` o como volumen) falla en Docker con
`mkdirat ...: read-only file system` (medido en Engine 29.8.0).

Las mismas garantías se exigen al compose publicado (`docker-compose.yml` en la raíz del repositorio, con
`restore` en `docker-compose.restore.yml`), que usa imágenes publicadas en vez de construirlas. La diferencia
está en el origen de pistas y copias: el de desarrollo usa los volúmenes `media` y `backups` (esta última con
una ruta opcional del anfitrión); el publicado, rutas literales del anfitrión, porque se importa en
plataformas que no resuelven variables.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

from tests.architecture._source_tree import SRC_ROOT

_SERVER_ROOT = SRC_ROOT.parents[1]
_REPO_ROOT = _SERVER_ROOT.parent


@dataclass(frozen=True)
class ComposeUnderTest:
    """Los ficheros de un compose y el origen que usa cada uno de los montajes de pistas y copias."""

    files: tuple[Path, ...]
    media_source: str
    backups_source: str


_DEV_COMPOSE = ComposeUnderTest(
    files=(_SERVER_ROOT / "docker-compose.yml",),
    media_source="media",
    backups_source="${MELORA_BACKUP_HOST_PATH:-backups}",
)
_PUBLISHED_COMPOSE = ComposeUnderTest(
    files=(_REPO_ROOT / "docker-compose.yml", _REPO_ROOT / "docker-compose.restore.yml"),
    media_source="/DATA/AppData/melora/media",
    backups_source="/DATA/AppData/melora/backups",
)

both_composes = pytest.mark.parametrize("compose", [_DEV_COMPOSE, _PUBLISHED_COMPOSE], ids=["dev", "published"])


def _text(compose: ComposeUnderTest) -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in compose.files)


def _service_block(compose: ComposeUnderTest, name: str) -> str:
    match = re.search(rf"^  {name}:\n(.*?)(?=^  \S|^\S|\Z)", _text(compose), re.M | re.S)
    assert match, f"servicio {name} no encontrado en {[path.name for path in compose.files]}"
    return match.group(1)


def _without_comments(block: str) -> str:
    return "\n".join(line for line in block.splitlines() if not line.lstrip().startswith("#"))


def _mounts_line(source: str, target: str, options: str = "") -> str:
    return f"- {source}:{target}{options}"


@both_composes
def test_api_mounts_media_read_only(compose: ComposeUnderTest) -> None:
    lines = [line.strip() for line in _service_block(compose, "api").splitlines()]
    assert _mounts_line(compose.media_source, "/data/media", ":ro") in lines


@both_composes
def test_api_mounts_artwork_read_write_outside_media(compose: ComposeUnderTest) -> None:
    block = _service_block(compose, "api")
    assert re.search(r"^\s+- artwork:/data/artwork\s*$", block, re.M)
    assert "read_only" not in block


@both_composes
def test_worker_does_not_mount_backups_nor_receive_backup_password(compose: ComposeUnderTest) -> None:
    """El worker ejecuta yt-dlp: no debe ver las copias ni la credencial de lectura de la base."""
    worker = _without_comments(_service_block(compose, "worker"))
    assert not re.search(r":/backups\b", worker)
    assert not re.search(r"^\s+- \S*backups\S*:", worker, re.M)
    assert "MELORA_DB_BACKUP_PASSWORD" not in worker


@both_composes
def test_worker_gets_no_owner_nor_app_password(compose: ComposeUnderTest) -> None:
    worker = _without_comments(_service_block(compose, "worker"))
    assert "MELORA_DB_OWNER_PASSWORD" not in worker
    assert "MELORA_DB_APP_PASSWORD" not in worker


@both_composes
def test_worker_mounts_keyring_and_instance_read_only(compose: ComposeUnderTest) -> None:
    worker = _service_block(compose, "worker")
    assert "- keyring:/keyring:ro" in worker
    assert "- instance:/data/instance:ro" in worker


@both_composes
def test_restore_reads_backups_read_only(compose: ComposeUnderTest) -> None:
    restore = _service_block(compose, "restore")
    assert _mounts_line(compose.backups_source, "/backups", ":ro") in restore


def test_dev_restore_is_profile_gated() -> None:
    assert 'profiles: ["restore"]' in _service_block(_DEV_COMPOSE, "restore")


def test_published_restore_lives_in_its_own_file_and_is_not_started_by_up() -> None:
    """El servicio `restore` sólo existe en el fichero propio, que no se usa solo: así `up` no lo arranca."""
    main_file, restore_file = _PUBLISHED_COMPOSE.files
    main_services = yaml.safe_load(main_file.read_text(encoding="utf-8"))["services"]
    restore_services = yaml.safe_load(restore_file.read_text(encoding="utf-8"))["services"]
    assert "restore" not in main_services
    assert set(restore_services) == {"restore"}


@both_composes
def test_api_mounts_backups_read_write(compose: ComposeUnderTest) -> None:
    api = _service_block(compose, "api")
    lines = [line.strip() for line in api.splitlines()]
    assert _mounts_line(compose.backups_source, "/backups") in lines


@both_composes
def test_there_is_no_media_init_service(compose: ComposeUnderTest) -> None:
    text = _text(compose)
    assert not re.search(r"^  media-init:", text, re.M)
    assert "media-init" not in text


@both_composes
def test_no_mount_nests_under_media_or_uses_subpath(compose: ComposeUnderTest) -> None:
    text = _text(compose)
    assert "subpath" not in text
    assert not re.search(r"target:\s*/data/media/", text)
    assert not re.search(r"\w+:/data/media/", text)


def test_published_compose_has_no_named_volumes_for_tracks_or_backups() -> None:
    """Pistas y copias son carpetas del anfitrión: no existen los volúmenes `media` ni `backups`."""
    text = _without_comments(_text(_PUBLISHED_COMPOSE))
    declared = re.search(r"^volumes:\n((?:  .*\n|\n)*)", text, re.M)
    assert declared, "el compose publicado no declara volúmenes con nombre"
    names = set(re.findall(r"^  ([\w-]+):", declared.group(1), re.M))
    assert not names & {"media", "backups"}
    assert not re.search(r"^\s+- (media|backups):", text, re.M)


def test_published_compose_media_and_backups_paths_are_the_same_in_every_service() -> None:
    for service, mounts in {
        "api": ("/data/media", "/backups"),
        "worker": ("/data/media",),
        "restore": ("/data/media", "/backups"),
    }.items():
        block = _service_block(_PUBLISHED_COMPOSE, service)
        for target in mounts:
            source = _PUBLISHED_COMPOSE.media_source if target == "/data/media" else _PUBLISHED_COMPOSE.backups_source
            assert re.search(rf"^\s+- {re.escape(source)}:{re.escape(target)}(:ro)?\s*$", block, re.M), (
                f"{service} no monta {source} en {target}"
            )


def test_published_compose_uses_published_images_and_never_builds() -> None:
    text = _without_comments(_text(_PUBLISHED_COMPOSE))
    assert not re.search(r"^\s+build:", text, re.M)
    assert re.search(
        r"image: ghcr\.io/twindragon97/melora-api:\S+", _service_block(_PUBLISHED_COMPOSE, "api")
    )
    assert re.search(
        r"image: ghcr\.io/twindragon97/melora-worker:\S+", _service_block(_PUBLISHED_COMPOSE, "worker")
    )
