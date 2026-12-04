"""Actualización de una instalación cuyos volúmenes internos son de otro UID que el defecto del compose."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from tests.e2e.conftest import ComposeStack

pytestmark = pytest.mark.e2e

OLD_ID = "999"
DEFAULT_ID = "1000"


def test_volumes_of_old_uid_are_reassigned_to_default(compose_stack_factory: Callable[..., ComposeStack]) -> None:
    stack = compose_stack_factory(extra_env={"PUID": OLD_ID, "PGID": OLD_ID})
    stack.compose("exec", "-T", "-u", f"{OLD_ID}:{OLD_ID}", "api", "sh", "-c",
                  "mkdir -p /data/artwork/sub && echo x > /data/artwork/sub/marca.jpg")
    before = stack.compose("exec", "-T", "api", "stat", "-c", "%u:%g", "/data/artwork",
                           "/data/artwork/sub/marca.jpg").stdout.split()
    assert before == [f"{OLD_ID}:{OLD_ID}"] * 2

    stack.rewrite_env(PUID=None, PGID=None)
    stack.up()

    after = stack.compose("exec", "-T", "api", "stat", "-c", "%u:%g", "/data/artwork",
                          "/data/artwork/sub", "/data/artwork/sub/marca.jpg").stdout.split()
    assert after == [f"{DEFAULT_ID}:{DEFAULT_ID}"] * 3
    log = stack.compose("logs", "--no-color", "api").stdout
    assert "melora-entrypoint: propietario de /data/artwork ajustado" in log
