"""Solo `api` y `restore` montan el llavero con escritura, en el compose de desarrollo y en el publicado.

El llavero guarda la clave que cifra los secretos de la instancia. Quien lo monta con
escritura puede generarla o sustituirla: `api` la genera al arrancar y `restore` instala la
aportada con `--key-file`. Cualquier otro servicio (el worker ejecuta yt-dlp) debe verlo en
solo lectura, o podría fabricar una segunda clave en un volumen vacío.

Los composes se leen con `yaml.safe_load`, así que anclas y `<<:` ya vienen resueltos y la
sangría o el orden de las claves no importan. Se reconocen las dos formas de declarar un
montaje (corta `origen:destino[:opciones]` y larga con `type`/`source`/`target`/`read_only`)
y el volumen se identifica por su **nombre de origen** `keyring`, sea cual sea el destino.
Es escritura todo lo que no sea explícitamente de solo lectura.

`volumes_from` está prohibido en cualquier servicio: heredaría los montajes de otro con sus
permisos de escritura sin que aparezca ninguna línea con `keyring`, y esta prueba no podría
saber qué hereda.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.architecture._source_tree import SRC_ROOT

_COMPOSES = {
    "desarrollo": SRC_ROOT.parents[1] / "docker-compose.yml",
    "publicado": SRC_ROOT.parents[1] / "deploy" / "docker-compose.yml",
}

_EXPECTED_WRITERS = {"api", "restore"}

_KEYRING_VOLUME = "keyring"

_compose_params = pytest.mark.parametrize("compose_path", list(_COMPOSES.values()), ids=list(_COMPOSES))


def _services(compose_path: Path) -> dict[str, dict[str, Any]]:
    document = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    services = document.get("services")
    assert isinstance(services, dict) and services, f"sin bloque `services:` en {compose_path}"
    return services


def _is_writable_mount(mount: Any) -> bool | None:
    """`None` si el montaje no es del volumen `keyring`; si lo es, si permite escribir."""
    if isinstance(mount, str):
        parts = mount.strip().split(":")
        if parts[0].strip() != _KEYRING_VOLUME:
            return None
        options = parts[2].split(",") if len(parts) >= 3 else []
        return "ro" not in (option.strip() for option in options)
    if isinstance(mount, dict):
        if mount.get("source") != _KEYRING_VOLUME:
            return None
        return mount.get("read_only") is not True
    raise AssertionError(f"montaje con una forma inesperada: {mount!r}")


def _keyring_mounts(compose_path: Path) -> dict[str, bool]:
    """Devuelve `{servicio: con_escritura}` para cada servicio que monta el volumen `keyring`.

    Un servicio con varios montajes de `keyring` cuenta como escritor si alguno escribe.
    """
    mounts: dict[str, bool] = {}
    for name, service in _services(compose_path).items():
        for mount in service.get("volumes") or []:
            writable = _is_writable_mount(mount)
            if writable is not None:
                mounts[name] = mounts.get(name, False) or writable
    return mounts


@_compose_params
def test_no_service_inherits_mounts_with_volumes_from(compose_path: Path) -> None:
    offenders = sorted(name for name, service in _services(compose_path).items() if "volumes_from" in service)
    assert not offenders, (
        f"servicios con `volumes_from`: {offenders}. Heredar los montajes de `api` o `restore` "
        "daría acceso de escritura al llavero sin que el servicio mencione `keyring`, y esta "
        "comprobación no puede ver qué hereda; hay que declarar los volúmenes explícitamente."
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
        "`restore` debe montar el volumen `keyring` con escritura: `restore --key-file` instala "
        "ahí la clave aportada, apartando la anterior."
    )


@_compose_params
def test_worker_mounts_keyring_read_only(compose_path: Path) -> None:
    mounts = _keyring_mounts(compose_path)
    assert mounts.get("worker") is False, (
        "`worker` debe montar `keyring` en solo lectura: ejecuta yt-dlp y no debe poder "
        "fabricar una segunda clave en un volumen vacío."
    )
