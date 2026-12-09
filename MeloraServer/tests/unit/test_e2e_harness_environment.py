"""El arnés e2e no pasa a docker compose variables del shell que gobiernan la configuración."""

from __future__ import annotations

import pytest

from tests.e2e.conftest import compose_subprocess_environment


@pytest.mark.parametrize(
    "name",
    ["MELORA_SECRET_KEY", "MELORA_SECRET_KEY_FILE", "MELORA_OWNER_PASSWORD", "COMPOSE_PROFILES", "PUID", "PGID"],
)
def test_shell_configuration_variables_are_not_inherited(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setenv(name, "valor-del-shell")

    assert name not in compose_subprocess_environment()


def test_unrelated_variables_are_kept_and_path_conversion_is_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOCKER_HOST", "tcp://example.test:2375")
    monkeypatch.setenv("PATH", "/ruta/propia")

    environment = compose_subprocess_environment()

    assert environment["DOCKER_HOST"] == "tcp://example.test:2375"
    assert environment["PATH"] == "/ruta/propia"
    assert environment["MSYS_NO_PATHCONV"] == "1"
