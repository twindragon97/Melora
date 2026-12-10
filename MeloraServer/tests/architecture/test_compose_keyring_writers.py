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

`volumes_from` y `extends` están prohibidos en cualquier servicio, e `include` en el nivel
superior: heredan montajes (o servicios enteros) de otro sitio con sus permisos de escritura
sin que aparezca ninguna línea con `keyring`, y `yaml.safe_load` no los resuelve, así que esta
prueba no podría saber qué heredan.

Para que el nombre `keyring` siga identificando el volumen real, el bloque `volumes:` del
nivel superior no puede apuntar a otro volumen físico: ningún volumen distinto de `keyring`
declara `external` ni `name`, ningún volumen declara `driver_opts` con `o` que contenga
`bind`, y el propio `keyring` no lleva `name`, `external` ni `driver_opts`. Un origen de
montaje con interpolación (cualquier `$` no escapado como `$$`) podría resolverse a `keyring` en tiempo de despliegue,
así que sólo se admiten los de la lista explícita `_ALLOWED_INTERPOLATED_SOURCES`.

Los composes de pruebas y de desarrollo auxiliares (`_AUXILIARY_COMPOSES`) sólo se someten a
las prohibiciones y a la regla de que nadie salvo `api` y `restore` escribe en `keyring`;
no se les exige montarlo.

Queda fuera de esta prueba un montaje de tipo bind a la ruta del volumen en el anfitrión
(por ejemplo `/var/lib/docker/volumes/<proyecto>_keyring/_data:/keyring`): desde el propio
compose no se puede saber a qué volumen corresponde esa ruta. Tampoco se ve una variable de
entorno que, al desplegar, resuelva una interpolación permitida a la ruta del llavero.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.architecture._source_tree import SRC_ROOT

_SERVER_ROOT = SRC_ROOT.parents[1]
_REPO_ROOT = _SERVER_ROOT.parent

# Cada compose es una tupla de ficheros que se leen fusionados: el publicado vive en la raíz del repositorio y
# su servicio `restore` en un segundo fichero que sólo se usa junto al primero.
_FULL_COMPOSES = {
    "desarrollo": (_SERVER_ROOT / "docker-compose.yml",),
    "publicado": (_REPO_ROOT / "docker-compose.yml", _REPO_ROOT / "docker-compose.restore.yml"),
}

_AUXILIARY_COMPOSES = {
    "desarrollo-auxiliar": (_SERVER_ROOT / "docker-compose.dev.yml",),
    "pruebas-e2e": (_SERVER_ROOT / "tests" / "e2e" / "compose.override.yml",),
}

_COMPOSES = {**_FULL_COMPOSES, **_AUXILIARY_COMPOSES}

_EXPECTED_WRITERS = {"api", "restore"}

_KEYRING_VOLUME = "keyring"

# Orígenes interpolados admitidos en el compose de desarrollo, con su motivo. Ruta de copias de seguridad en el
# anfitrión (valor por defecto: volumen `backups`); no es el llavero y `restore` la monta en solo lectura.
# El compose publicado no admite ninguna: sus rutas del anfitrión son literales.
_ALLOWED_INTERPOLATED_SOURCES = {
    "${MELORA_BACKUP_HOST_PATH:-backups}",
}

_compose_params = pytest.mark.parametrize("compose_files", list(_COMPOSES.values()), ids=list(_COMPOSES))
_full_compose_params = pytest.mark.parametrize(
    "compose_files", list(_FULL_COMPOSES.values()), ids=list(_FULL_COMPOSES)
)


def _document(compose_files: tuple[Path, ...]) -> dict[str, Any]:
    """Los ficheros fusionados: servicios y volúmenes se unen; `include` y demás claves se conservan."""
    merged: dict[str, Any] = {}
    for compose_path in compose_files:
        document = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
        assert isinstance(document, dict), f"{compose_path} no es un mapa YAML"
        for key, value in document.items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key] = {**merged[key], **value}
            else:
                merged[key] = value
    return merged


def _services(compose_files: tuple[Path, ...]) -> dict[str, dict[str, Any]]:
    services = _document(compose_files).get("services")
    assert isinstance(services, dict) and services, f"sin bloque `services:` en {compose_files}"
    return services


def _source_text(mount: Any) -> str:
    """Origen del montaje tal como está escrito, sin partirlo por los `:` de una interpolación."""
    if isinstance(mount, dict):
        return str(mount.get("source") or "")
    text = str(mount).strip()
    depth = 0
    for index, char in enumerate(text):
        if text.startswith("${", index):
            depth += 1
        elif char == "}" and depth:
            depth -= 1
        elif char == ":" and depth == 0:
            return text[:index].strip()
    return text


def _is_interpolated(source: str) -> bool:
    """Compose interpola cualquier `$` (con o sin llaves); `$$` es un `$` literal escapado."""
    return "$" in source.replace("$$", "")


def _interpolated_source_offenders(
    services: dict[str, dict[str, Any]], allowed: set[str] = frozenset(_ALLOWED_INTERPOLATED_SOURCES)
) -> list[str]:
    """`servicio: origen` de cada montaje con origen interpolado que no coincide exactamente con uno admitido."""
    return sorted(
        f"{name}: {source}"
        for name, service in services.items()
        for mount in service.get("volumes") or []
        if _is_interpolated(source := _source_text(mount)) and source not in allowed
    )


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


def _keyring_mounts(compose_files: tuple[Path, ...]) -> dict[str, bool]:
    """Devuelve `{servicio: con_escritura}` para cada servicio que monta el volumen `keyring`.

    Un servicio con varios montajes de `keyring` cuenta como escritor si alguno escribe.
    """
    mounts: dict[str, bool] = {}
    for name, service in _services(compose_files).items():
        for mount in service.get("volumes") or []:
            writable = _is_writable_mount(mount)
            if writable is not None:
                mounts[name] = mounts.get(name, False) or writable
    return mounts


@_compose_params
def test_no_service_inherits_mounts_with_volumes_from(compose_files: tuple[Path, ...]) -> None:
    offenders = sorted(name for name, service in _services(compose_files).items() if "volumes_from" in service)
    assert not offenders, (
        f"servicios con `volumes_from`: {offenders}. Heredar los montajes de `api` o `restore` "
        "daría acceso de escritura al llavero sin que el servicio mencione `keyring`, y esta "
        "comprobación no puede ver qué hereda; hay que declarar los volúmenes explícitamente."
    )


@_compose_params
def test_no_service_uses_extends(compose_files: tuple[Path, ...]) -> None:
    offenders = sorted(name for name, service in _services(compose_files).items() if "extends" in service)
    assert not offenders, (
        f"servicios con `extends`: {offenders}. `yaml.safe_load` no lo resuelve: un servicio que "
        "extienda a `api` heredaría su escritura sobre `keyring` sin mencionarlo, y esta "
        "comprobación no puede ver qué hereda; hay que declarar los montajes explícitamente."
    )


@_compose_params
def test_compose_has_no_top_level_include(compose_files: tuple[Path, ...]) -> None:
    assert "include" not in _document(compose_files), (
        "`include` trae servicios y volúmenes de otros ficheros que esta prueba no lee: podrían "
        "montar `keyring` con escritura sin aparecer aquí."
    )


@_compose_params
def test_top_level_volumes_cannot_alias_another_physical_volume(compose_files: tuple[Path, ...]) -> None:
    volumes = _document(compose_files).get("volumes") or {}
    problems: list[str] = []
    for name, spec in volumes.items():
        spec = spec or {}
        driver_opts = spec.get("driver_opts") or {}
        if "bind" in str(driver_opts.get("o", "")):
            problems.append(f"`{name}` declara `driver_opts` con `o: bind`")
        if name == _KEYRING_VOLUME:
            for key in ("name", "external", "driver_opts"):
                if key in spec:
                    problems.append(f"`keyring` declara `{key}`")
        else:
            for key in ("name", "external"):
                if key in spec:
                    problems.append(f"`{name}` declara `{key}` y podría apuntar al mismo volumen físico que `keyring`")
    assert not problems, (
        f"volúmenes que pueden hacer que el nombre `keyring` deje de identificar el volumen real: {problems}."
    )


@pytest.mark.parametrize(
    "compose_files",
    [files for name, files in _COMPOSES.items() if name != "publicado"],
    ids=[name for name in _COMPOSES if name != "publicado"],
)
def test_interpolated_mount_sources_are_allow_listed(compose_files: tuple[Path, ...]) -> None:
    offenders = _interpolated_source_offenders(_services(compose_files))
    assert not offenders, (
        f"montajes con origen interpolado fuera de la lista de excepciones: {offenders}. Una "
        "variable puede resolverse a `keyring` al desplegar y dar escritura sin que esta prueba "
        "lo vea; si es legítimo, añadirlo a `_ALLOWED_INTERPOLATED_SOURCES` con su motivo."
    )


def test_published_compose_mount_sources_are_never_interpolated() -> None:
    offenders = _interpolated_source_offenders(_services(_FULL_COMPOSES["publicado"]), allowed=set())
    assert not offenders, (
        f"montajes con origen interpolado en el compose publicado: {offenders}. Ese compose se importa "
        "tal cual en plataformas que no resuelven variables y sus rutas del anfitrión son literales."
    )


def _synthetic_services(*mounts: Any) -> dict[str, dict[str, Any]]:
    return {"evil": {"image": "x", "volumes": list(mounts)}}


@pytest.mark.parametrize(
    "mount",
    [
        "$KR:/keyring",
        "${MELORA_BACKUP_HOST_PATH:-backups}${KR2}:/k2",
        "${MELORA_BACKUP_HOST_PATH:-backups}x:/k",
        "x${MELORA_BACKUP_HOST_PATH:-backups}:/k",
        "${MELORA_MEDIA_HOST_PATH:-media}:/data/media",
        {"type": "volume", "source": "$KR", "target": "/keyring"},
    ],
)
def test_interpolated_source_check_rejects_unlisted_sources(mount: Any) -> None:
    assert _interpolated_source_offenders(_synthetic_services(mount))


@pytest.mark.parametrize(
    "mount",
    [
        "${MELORA_BACKUP_HOST_PATH:-backups}:/backups:ro",
        {"type": "volume", "source": "${MELORA_BACKUP_HOST_PATH:-backups}", "target": "/backups"},
        "$$literal:/x",
        "keyring:/keyring",
    ],
)
def test_interpolated_source_check_accepts_allowed_and_escaped_sources(mount: Any) -> None:
    assert _interpolated_source_offenders(_synthetic_services(mount)) == []


@_compose_params
def test_no_unexpected_service_mounts_keyring_writable(compose_files: tuple[Path, ...]) -> None:
    writers = {name for name, writable in _keyring_mounts(compose_files).items() if writable}
    assert writers <= _EXPECTED_WRITERS, (
        f"escritores del llavero: {sorted(writers)}, sólo se admiten {sorted(_EXPECTED_WRITERS)}."
    )


@_full_compose_params
def test_exactly_the_expected_services_mount_keyring_writable(compose_files: tuple[Path, ...]) -> None:
    mounts = _keyring_mounts(compose_files)
    writers = {name for name, writable in mounts.items() if writable}
    assert writers == _EXPECTED_WRITERS, (
        f"escritores del llavero: {sorted(writers)}, esperados {sorted(_EXPECTED_WRITERS)}. "
        "Un escritor nuevo puede generar o sustituir la clave de cifrado de la instancia; "
        "si `restore` vuelve a `:ro`, `restore --key-file` no puede instalar la clave aportada."
    )


@_full_compose_params
def test_restore_mounts_keyring_writable(compose_files: tuple[Path, ...]) -> None:
    mounts = _keyring_mounts(compose_files)
    assert mounts.get("restore") is True, (
        "`restore` debe montar el volumen `keyring` con escritura: `restore --key-file` instala "
        "ahí la clave aportada, apartando la anterior."
    )


@_full_compose_params
def test_worker_mounts_keyring_read_only(compose_files: tuple[Path, ...]) -> None:
    mounts = _keyring_mounts(compose_files)
    assert mounts.get("worker") is False, (
        "`worker` debe montar `keyring` en solo lectura: ejecuta yt-dlp y no debe poder "
        "fabricar una segunda clave en un volumen vacío."
    )
