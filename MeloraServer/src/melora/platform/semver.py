"""Comparación SemVer (D-77): usada por la puerta de versión de cliente.

Python puro, sin dependencia del framework web (ADR-0010 §1.4): esta lógica
la usa `interfaces/http/client_version_gate.py`, pero no le pertenece a esa
capa, así que vive aquí junto al resto de configuración/plataforma.

La comparación sigue semver.org al pie de la letra en dos puntos que una
comparación de cadenas rompe (D-77 exige "comparación SemVer, no
lexicográfica"):

1. Los números de versión se comparan numéricamente, no como texto: "0.9.0"
   es menor que "0.10.0" aunque "0.9.0" > "0.10.0" como cadena.
2. Una versión con prerelease tiene **menor** precedencia que la misma
   versión sin prerelease (`1.0.0-beta` < `1.0.0`), y dentro de un
   prerelease cada identificador se compara numéricamente si son solo
   dígitos, y léxicamente en otro caso, con los numéricos siempre por
   debajo de los alfanuméricos.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_SEMVER_PATTERN = re.compile(
    r"^(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<prerelease>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)


@dataclass(frozen=True, slots=True)
class ParsedVersion:
    major: int
    minor: int
    patch: int
    prerelease: str | None


def try_parse_semver(value: str | None) -> ParsedVersion | None:
    """`None` si `value` no tiene forma de SemVer válida (nunca levanta)."""
    if not value:
        return None
    match = _SEMVER_PATTERN.match(value.strip())
    if match is None:
        return None
    return ParsedVersion(
        major=int(match.group("major")),
        minor=int(match.group("minor")),
        patch=int(match.group("patch")),
        prerelease=match.group("prerelease"),
    )


def parse_semver(value: str) -> ParsedVersion:
    """Como `try_parse_semver`, pero levanta `ValueError` si no es válida.

    Pensada para valores de configuración (`minimum_client_version`), que
    deben fallar cerrado si están mal escritos, a diferencia de la versión
    de un cliente remoto, que se trata como desconocida (`try_parse_semver`).
    """
    parsed = try_parse_semver(value)
    if parsed is None:
        raise ValueError(
            f"'{value}' no es una versión SemVer válida (MAJOR.MINOR.PATCH[-prerelease])"
        )
    return parsed


def _prerelease_identifier_key(identifier: str) -> tuple[int, object]:
    # Los identificadores solo numéricos tienen precedencia menor que
    # cualquier alfanumérico (semver.org #11.4.3); `0` de marcador logra eso
    # porque `(0, ...) < (1, ...)` en la comparación de tuplas de Python.
    if identifier.isdigit():
        return (0, int(identifier))
    return (1, identifier)


def _precedence_key(version: ParsedVersion) -> tuple:
    core = (version.major, version.minor, version.patch)
    if version.prerelease is None:
        # Sin prerelease: precedencia máxima para ese núcleo (semver.org
        # #11.3). El `1` en esta posición vence al `0` de la rama con
        # prerelease de más abajo.
        return (*core, 1, ())
    prerelease_key = tuple(
        _prerelease_identifier_key(part) for part in version.prerelease.split(".")
    )
    return (*core, 0, prerelease_key)


def is_client_version_too_old(client_version: str, minimum_version: str) -> bool | None:
    """`True` si `client_version` es SemVer válida y estrictamente menor que
    `minimum_version`; `False` si es igual o mayor.

    `None` si `client_version` no tiene forma de SemVer interpretable:
    ADR-0011 §1 exige que un cliente ilegible se atienda sin concesión de
    compatibilidad, lo cual es distinto de rechazarlo por una versión que no
    se pudo leer. Quien llama debe tratar `None` como "no aplicar la
    puerta", no como "aplicarla".

    `minimum_version` se asume configuración válida del servidor: si no lo
    fuera, `parse_semver` levanta, que es preferible a comparar en silencio
    contra una versión mínima mal escrita.
    """
    client_parsed = try_parse_semver(client_version)
    if client_parsed is None:
        return None
    minimum_parsed = parse_semver(minimum_version)
    return _precedence_key(client_parsed) < _precedence_key(minimum_parsed)
