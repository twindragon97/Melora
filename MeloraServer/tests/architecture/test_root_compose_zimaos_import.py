"""Los dos composes de la raíz conservan la forma que ZimaOS importa sin tocarla.

ZimaOS no resuelve variables, no admite huecos con corchetes angulares y no conserva ciertas
construcciones al guardar. Estas pruebas impiden que vuelvan. Las reglas de red se evalúan sobre el par
fusionado, porque el compose de restauración usa una red que sólo declara el principal.

La carpeta con los dos ficheros se puede cambiar con `MELORA_ROOT_COMPOSE_DIR`; así una copia mutada en
otro sitio sirve para comprobar que cada regla se pone roja. Por defecto se leen los de la raíz.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import pytest
import yaml

from tests.architecture._source_tree import SRC_ROOT

_REPO_ROOT = SRC_ROOT.parents[2]
_MAIN_NAME = "docker-compose.yml"
_RESTORE_NAME = "docker-compose.restore.yml"

_NETWORK = "melora-net"
_IMAGE_PREFIX = "ghcr.io/twindragon97/melora-"
_DATABASE_IMAGE_PREFIX = _IMAGE_PREFIX + "postgres:"
_PROJECT_NAME = "melora"
_MIN_POSTGRES_START_PERIOD_SECONDS = 180
_EXPECTED_NAMED_VOLUMES = {
    "pgdata",
    "dbsecret-superuser",
    "dbsecret-owner",
    "dbsecret-app",
    "dbsecret-worker",
    "dbsecret-backup",
    "artwork",
    "cache",
    "instance",
    "keyring",
    "toolchain",
}
_FORBIDDEN_TOP_LEVEL_KEYS = {"configs", "secrets", "include"}
_FORBIDDEN_SERVICE_KEYS = {
    "configs",
    "secrets",
    "extends",
    "env_file",
    "build",
    "links",
    "network_mode",
}
_MEDIA_TARGET = "/data/media"
_BACKUPS_TARGET = "/backups"
_LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "0.0.0.0"}


@dataclass(frozen=True)
class RootCompose:
    main_text: str
    restore_text: str
    main: dict
    restore: dict

    @property
    def texts(self) -> dict[str, str]:
        return {_MAIN_NAME: self.main_text, _RESTORE_NAME: self.restore_text}

    @property
    def services(self) -> dict[str, dict]:
        """Servicios de los dos ficheros fusionados."""
        return {**self.main.get("services", {}), **self.restore.get("services", {})}


@pytest.fixture(scope="module")
def compose() -> RootCompose:
    folder = Path(os.environ.get("MELORA_ROOT_COMPOSE_DIR", _REPO_ROOT))
    main_text = (folder / _MAIN_NAME).read_text(encoding="utf-8")
    restore_text = (folder / _RESTORE_NAME).read_text(encoding="utf-8")
    return RootCompose(
        main_text=main_text,
        restore_text=restore_text,
        main=yaml.safe_load(main_text),
        restore=yaml.safe_load(restore_text),
    )


def _seconds(duration: str) -> int:
    match = re.fullmatch(r"(\d+)(s|m)", duration)
    assert match, f"duración no reconocida: {duration!r}"
    return int(match.group(1)) * (60 if match.group(2) == "m" else 1)


def _environment(service: dict) -> dict[str, str]:
    environment = service.get("environment") or {}
    assert isinstance(environment, dict), "environment debe ser un mapa"
    return {key: "" if value is None else str(value) for key, value in environment.items()}


def _melora_services(compose: RootCompose) -> dict[str, dict]:
    return {
        name: service
        for name, service in compose.services.items()
        if str(service.get("image", "")).startswith(_IMAGE_PREFIX)
    }


def _bind_or_volume_sources(service: dict, target: str) -> list[str]:
    sources = []
    for entry in service.get("volumes", []):
        parts = str(entry).split(":")
        if len(parts) >= 2 and parts[1] == target:
            sources.append(parts[0])
    return sources


# --- texto bruto -------------------------------------------------------------------------------------


@pytest.mark.parametrize("character", ["$", "<"])
def test_raw_text_has_no_variable_or_angle_bracket(compose: RootCompose, character: str) -> None:
    offenders = [
        f"{name}:{number}"
        for name, text in compose.texts.items()
        for number, line in enumerate(text.splitlines(), start=1)
        if character in line
    ]
    assert not offenders, f"{character!r} aparece en {offenders}"


# --- construcciones prohibidas -----------------------------------------------------------------------


def test_no_anchors_aliases_or_tags(compose: RootCompose) -> None:
    offenders = []
    for name, text in compose.texts.items():
        for event in yaml.parse(text):
            if getattr(event, "anchor", None) is not None:
                offenders.append(f"{name}: ancla o alias {event.anchor!r}")
            if isinstance(event, yaml.AliasEvent):
                offenders.append(f"{name}: alias {event.anchor!r}")
            if getattr(event, "tag", None) is not None:
                offenders.append(f"{name}: etiqueta {event.tag!r}")
    assert not offenders, offenders


def test_no_forbidden_top_level_or_service_keys(compose: RootCompose) -> None:
    offenders = []
    for name, document in (("main", compose.main), ("restore", compose.restore)):
        offenders += [f"{name}: {key}" for key in _FORBIDDEN_TOP_LEVEL_KEYS & document.keys()]
        for service_name, service in document.get("services", {}).items():
            offenders += [
                f"{name}.{service_name}: {key}" for key in _FORBIDDEN_SERVICE_KEYS & service.keys()
            ]
    assert not offenders, offenders


def test_profiles_are_forbidden_in_main_and_required_on_restore(compose: RootCompose) -> None:
    # ZimaOS importa el principal y no conserva perfiles; el de restauración no debe arrancar con un up.
    in_main = [name for name, service in compose.main.get("services", {}).items() if "profiles" in service]
    assert not in_main, f"profiles en {_MAIN_NAME}: {in_main}"
    restore_services = compose.restore.get("services", {})
    assert set(restore_services) == {"restore"}, sorted(restore_services)
    assert restore_services["restore"].get("profiles") == ["restore"]


# --- red propia --------------------------------------------------------------------------------------


def test_exactly_one_top_level_network_without_options_declared_only_in_main(
    compose: RootCompose,
) -> None:
    assert compose.main.get("networks") == {_NETWORK: None}
    assert "networks" not in compose.restore


def test_every_service_lists_only_the_project_network(compose: RootCompose) -> None:
    assert compose.services, "no hay servicios"
    wrong = {
        name: service.get("networks")
        for name, service in compose.services.items()
        if service.get("networks") != [_NETWORK]
    }
    assert not wrong, wrong


# --- conexiones --------------------------------------------------------------------------------------


def test_every_melora_service_points_to_an_existing_database_host(compose: RootCompose) -> None:
    # La propia base de datos no se conecta a sí misma por red.
    melora = {
        name: service
        for name, service in _melora_services(compose).items()
        if not str(service["image"]).startswith(_DATABASE_IMAGE_PREFIX)
    }
    assert melora, "no hay servicios con imagen de Melora"
    wrong = {
        name: _environment(service).get("MELORA_DB_HOST")
        for name, service in melora.items()
        if _environment(service).get("MELORA_DB_HOST") not in compose.services
    }
    assert not wrong, f"MELORA_DB_HOST ausente o que no es un servicio: {wrong}"


def test_no_environment_value_names_a_missing_service(compose: RootCompose) -> None:
    offenders = []
    for name, service in compose.services.items():
        for key, value in _environment(service).items():
            host = urlparse(value).hostname if "://" in value else None
            if key.endswith("_HOST"):
                host = value
            if host is not None and host not in _LOCAL_HOSTS and host not in compose.services:
                offenders.append(f"{name}.{key}={value}")
    assert not offenders, offenders


# --- imágenes ----------------------------------------------------------------------------------------


def test_images_have_a_fixed_tag_never_latest_and_melora_images_share_it(
    compose: RootCompose,
) -> None:
    tags = set()
    for name, service in compose.services.items():
        image = str(service.get("image", ""))
        assert image, f"{name} sin imagen"
        repository, separator, tag = image.rpartition(":")
        assert separator and "/" not in tag, f"{name}: imagen sin etiqueta ({image})"
        assert tag != "latest", f"{name}: etiqueta latest ({image})"
        if image.startswith(_IMAGE_PREFIX):
            tags.add(tag)
    assert len(tags) == 1, f"las imágenes de Melora no comparten etiqueta: {sorted(tags)}"


def test_variables_shared_by_api_and_worker_have_the_same_value(compose: RootCompose) -> None:
    api = _environment(compose.services["api"])
    worker = _environment(compose.services["worker"])
    differing = {key: (api[key], worker[key]) for key in api.keys() & worker.keys() if api[key] != worker[key]}
    assert not differing, differing


# --- salud -------------------------------------------------------------------------------------------


def test_healthy_dependencies_point_to_services_with_start_period(compose: RootCompose) -> None:
    offenders = []
    for name, service in compose.services.items():
        depends_on = service.get("depends_on") or {}
        assert isinstance(depends_on, dict), f"{name}: depends_on debe ser un mapa"
        for target, options in depends_on.items():
            if (options or {}).get("condition") != "service_healthy":
                continue
            healthcheck = compose.services.get(target, {}).get("healthcheck") or {}
            if "start_period" not in healthcheck:
                offenders.append(f"{name} espera a {target}, que no declara start_period")
    assert not offenders, offenders


def test_postgres_start_period_is_long_enough(compose: RootCompose) -> None:
    start_period = compose.main["services"]["postgres"]["healthcheck"].get("start_period")
    assert start_period is not None, "postgres sin start_period"
    assert _seconds(str(start_period)) >= _MIN_POSTGRES_START_PERIOD_SECONDS


# --- rutas y nombres ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("target", "services"),
    [(_MEDIA_TARGET, ["api", "worker", "restore"]), (_BACKUPS_TARGET, ["api", "restore"])],
)
def test_tracks_and_backups_use_the_same_host_folder(
    compose: RootCompose, target: str, services: list[str]
) -> None:
    sources = {}
    for name in services:
        found = _bind_or_volume_sources(compose.services[name], target)
        assert len(found) == 1, f"{name} monta {target} {len(found)} veces"
        sources[name] = found[0]
    assert len(set(sources.values())) == 1, sources
    assert next(iter(sources.values())).startswith("/DATA/"), sources


def test_project_name_and_named_volumes_are_exactly_the_expected(compose: RootCompose) -> None:
    assert compose.main.get("name") == _PROJECT_NAME
    assert set(compose.main.get("volumes", {})) == _EXPECTED_NAMED_VOLUMES
