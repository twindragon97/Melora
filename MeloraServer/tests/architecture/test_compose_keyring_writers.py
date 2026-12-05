"""Solo `api` y `restore` montan el llavero con escritura en el compose de desarrollo.

El llavero guarda la clave que cifra los secretos de la instancia. Quien lo monta con
escritura puede generarla o sustituirla: `api` la genera al arrancar y `restore` instala la
aportada con `--key-file`. Cualquier otro servicio (el worker ejecuta yt-dlp) debe verlo en
solo lectura, o podría fabricar una segunda clave en un volumen vacío.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.architecture._source_tree import SRC_ROOT

_DEV_COMPOSE = SRC_ROOT.parents[1] / "docker-compose.yml"

_EXPECTED_WRITERS = {"api", "restore"}

_KEYRING_MOUNT = re.compile(r"^\s+- keyring:/keyring(:ro)?\s*$", re.M)


def _keyring_mounts(compose_path: Path) -> dict[str, bool]:
    """Devuelve `{servicio: con_escritura}` para cada servicio que monta `keyring`."""
    text = compose_path.read_text(encoding="utf-8")
    services = re.search(r"^services:\n(.*?)(?=^\S)", text, re.M | re.S)
    assert services, f"sin bloque `services:` en {compose_path.name}"
    mounts: dict[str, bool] = {}
    for block in re.finditer(r"^  (\w[\w-]*):\n(.*?)(?=^  \S|\Z)", services.group(1), re.M | re.S):
        mount = _KEYRING_MOUNT.search(block.group(2))
        if mount:
            mounts[block.group(1)] = mount.group(1) is None
    return mounts


def test_exactly_the_expected_services_mount_keyring_writable() -> None:
    mounts = _keyring_mounts(_DEV_COMPOSE)
    writers = {name for name, writable in mounts.items() if writable}
    assert writers == _EXPECTED_WRITERS, (
        f"escritores del llavero: {sorted(writers)}, esperados {sorted(_EXPECTED_WRITERS)}. "
        "Un escritor nuevo puede generar o sustituir la clave de cifrado de la instancia; "
        "si `restore` vuelve a `:ro`, `restore --key-file` no puede instalar la clave aportada."
    )


def test_restore_mounts_keyring_writable() -> None:
    mounts = _keyring_mounts(_DEV_COMPOSE)
    assert mounts.get("restore") is True, (
        "`restore` debe montar `keyring:/keyring` con escritura: `restore --key-file` instala "
        "ahí la clave aportada, apartando la anterior."
    )


def test_worker_mounts_keyring_read_only() -> None:
    mounts = _keyring_mounts(_DEV_COMPOSE)
    assert mounts.get("worker") is False, (
        "`worker` debe montar `keyring` en solo lectura: ejecuta yt-dlp y no debe poder "
        "fabricar una segunda clave en un volumen vacío."
    )
