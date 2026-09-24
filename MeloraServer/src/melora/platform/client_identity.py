"""Parseo tolerante de `X-Melora-Client` (ADR-0011 §1).

Forma esperada: `melora-flutter/<semver> (<plataforma>)`. La cabecera es
**obligatoria** desde el punto de vista del cliente, pero **tolerante**
desde el servidor: si falta o no encaja en esta forma, la petición se sirve
igual, se registra como cliente desconocido y **no obtiene ninguna
concesión de compatibilidad** — en particular, nunca se le exime de una
puerta de versión que sí aplicaría a un cliente identificado.

Python puro (ADR-0010 §1.4): ningún import del framework web.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

CLIENT_HEADER_NAME = "X-Melora-Client"

_CLIENT_HEADER_PATTERN = re.compile(r"^melora-flutter/(?P<version>\S+) \((?P<platform>[^)]*)\)$")


@dataclass(frozen=True, slots=True)
class ClientIdentity:
    version: str
    platform: str


def parse_client_header(value: str | None) -> ClientIdentity | None:
    """`None` si la cabecera falta o no encaja en la forma esperada.

    Deliberadamente no valida que `version` sea SemVer aquí: eso es
    responsabilidad de quien compara versiones (`platform/semver.py`), para
    que una versión con forma extraña siga distinguiéndose de una cabecera
    ausente en el registro, aunque ambas terminen sin concesión de
    compatibilidad.
    """
    if not value:
        return None
    match = _CLIENT_HEADER_PATTERN.match(value.strip())
    if match is None:
        return None
    return ClientIdentity(version=match.group("version"), platform=match.group("platform"))
