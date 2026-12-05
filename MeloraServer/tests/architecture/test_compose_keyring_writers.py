"""Solo `api` y `restore` montan el llavero con escritura, en el compose de desarrollo y en el publicado.

El llavero guarda la clave que cifra los secretos de la instancia. Quien lo monta con
escritura puede generarla o sustituirla: `api` la genera al arrancar y `restore` instala la
aportada con `--key-file`. Cualquier otro servicio (el worker ejecuta yt-dlp) debe verlo en
solo lectura, o podría fabricar una segunda clave en un volumen vacío.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.architecture._source_tree import SRC_ROOT

_COMPOSES = {
    "desarrollo": SRC_ROOT.parents[1] / "docker-compose.yml",
    "publicado": SRC_ROOT.parents[1] / "deploy" / "docker-compose.yml",
}

_EXPECTED_WRITERS = {"api", "restore"}

_KEYRING_MOUNT = re.compile(r"^\s+- keyring:/keyring(:ro)?\s*$", re.M)

# Cualquier mención del montaje, con la forma que tenga: la usa la comprobación de
# exhaustividad para que una variante inesperada (`:rw`, espacios, comillas) falle en vez de
# hacer desaparecer el servicio de la tabla.
_KEYRING_MENTION = "keyring:/keyring"

_compose_params = pytest.mark.parametrize("compose_path", list(_COMPOSES.values()), ids=list(_COMPOSES))


def _service_blocks(compose_path: Path) -> dict[str, str]:
    text = compose_path.read_text(encoding="utf-8")
    services = re.search(r"^services:\n(.*?)(?=^\S)", text, re.M | re.S)
    assert services, f"sin bloque `services:` en {compose_path}"
    return {
        block.group(1): block.group(2)
        for block in re.finditer(r"^  (\w[\w-]*):\n(.*?)(?=^  \S|\Z)", services.group(1), re.M | re.S)
    }


def _keyring_mounts(compose_path: Path) -> dict[str, bool]:
    """Devuelve `{servicio: con_escritura}` para cada servicio que monta `keyring`."""
    mounts: dict[str, bool] = {}
    for name, body in _service_blocks(compose_path).items():
        mount = _KEYRING_MOUNT.search(body)
        if mount:
            mounts[name] = mount.group(1) is None
    return mounts


@_compose_params
def test_every_service_naming_the_keyring_mount_is_in_the_table(compose_path: Path) -> None:
    naming = {name for name, body in _service_blocks(compose_path).items() if _KEYRING_MENTION in body}
    mounts = _keyring_mounts(compose_path)
    assert naming == set(mounts), (
        f"servicios que mencionan `{_KEYRING_MENTION}` sin reconocerse como `:ro` o con escritura: "
        f"{sorted(naming - set(mounts))}. Una forma de montaje inesperada (`:rw`, espacios) "
        "los dejaría fuera de las demás comprobaciones."
    )


@_compose_params
def test_exactly_the_expected_services_mount_keyring_writable(compose_path: Path) -> None:
    mounts = _keyring_mounts(compose_path)
    writers = {name for name, writable in mounts.items() if writable}
    assert writers == _EXPECTED_WRITERS, (
        f"escritores del llavero: {sorted(writers)}, esperados {sorted(_EXPECTED_WRITERS)}. "
        "Un escritor nuevo puede generar o sustituir la clave de cifrado de la instancia; "
        "si `restore` vuelve a `:ro`, `restore --key-file` no puede instalar la clave aportada."
    )


@_compose_params
def test_restore_mounts_keyring_writable(compose_path: Path) -> None:
    mounts = _keyring_mounts(compose_path)
    assert mounts.get("restore") is True, (
        "`restore` debe montar `keyring:/keyring` con escritura: `restore --key-file` instala "
        "ahí la clave aportada, apartando la anterior."
    )


@_compose_params
def test_worker_mounts_keyring_read_only(compose_path: Path) -> None:
    mounts = _keyring_mounts(compose_path)
    assert mounts.get("worker") is False, (
        "`worker` debe montar `keyring` en solo lectura: ejecuta yt-dlp y no debe poder "
        "fabricar una segunda clave en un volumen vacío."
    )
