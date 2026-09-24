"""Comparación SemVer (D-77): precedencia real, no orden de cadena.

`is_client_version_too_old` es lo que la puerta de versión de M2 usa en
producción; se prueba aquí de forma aislada (sin app, sin HTTP) y de nuevo
en `tests/integration/test_client_version_gate.py` a través de la puerta
real.
"""

from __future__ import annotations

import pytest

from melora.platform.semver import is_client_version_too_old, parse_semver, try_parse_semver


def test_equal_to_minimum_is_not_too_old() -> None:
    assert is_client_version_too_old("0.1.0", "0.1.0") is False


def test_strictly_below_minimum_is_too_old() -> None:
    assert is_client_version_too_old("0.0.9", "0.1.0") is True


def test_strictly_above_minimum_is_not_too_old() -> None:
    assert is_client_version_too_old("0.2.0", "0.1.0") is False


def test_two_digit_components_compare_numerically_not_lexically() -> None:
    """"0.9.0" vs "0.10.0": como cadena "0.9.0" > "0.10.0" (el carácter '9'
    es mayor que '1'), pero en SemVer 10 es mayor que 9 numéricamente.
    """
    assert is_client_version_too_old("0.9.0", "0.10.0") is True
    assert is_client_version_too_old("0.10.0", "0.9.0") is False


def test_prerelease_has_lower_precedence_than_the_same_release() -> None:
    assert is_client_version_too_old("0.1.0-beta", "0.1.0") is True


def test_release_satisfies_a_minimum_expressed_as_prerelease() -> None:
    assert is_client_version_too_old("0.1.0", "0.1.0-rc.1") is False


def test_numeric_prerelease_identifiers_compare_numerically() -> None:
    """"alpha.2" vs "alpha.10": léxicamente "10" < "2", numéricamente 2 < 10."""
    assert is_client_version_too_old("0.1.0-alpha.2", "0.1.0-alpha.10") is True
    assert is_client_version_too_old("0.1.0-alpha.10", "0.1.0-alpha.2") is False


def test_unparseable_client_version_returns_none_and_is_not_gated() -> None:
    assert is_client_version_too_old("not-a-version", "0.1.0") is None
    assert is_client_version_too_old("", "0.1.0") is None
    assert is_client_version_too_old("1.2", "0.1.0") is None


def test_try_parse_semver_rejects_two_part_versions() -> None:
    assert try_parse_semver("1.2") is None


def test_parse_semver_raises_on_invalid_configuration_value() -> None:
    with pytest.raises(ValueError):
        parse_semver("1.2")


# Revisión de seguridad de M2, A1: `try_parse_semver` levantaba `ValueError`
# ("Exceeds the limit (4300 digits) for integer string conversion") con un
# número de miles de dígitos en major/minor/patch o en un identificador
# numérico de prerelease, pese a que su docstring promete "nunca levanta".
# La puerta de versión corre antes del enrutado, así que esto era un vector
# de inundación de log accesible desde cualquier ruta sin límite de
# peticiones. Cada caso se prueba también a través de
# `is_client_version_too_old`, que es el camino real que ejercita
# `client_version_gate.py`.
_HUGE_DIGIT_STRING = "9" * 5000


def test_try_parse_semver_does_not_raise_on_huge_major() -> None:
    assert try_parse_semver(f"{_HUGE_DIGIT_STRING}.0.0") is None


def test_try_parse_semver_does_not_raise_on_huge_minor() -> None:
    assert try_parse_semver(f"0.{_HUGE_DIGIT_STRING}.0") is None


def test_try_parse_semver_does_not_raise_on_huge_patch() -> None:
    assert try_parse_semver(f"0.0.{_HUGE_DIGIT_STRING}") is None


def test_try_parse_semver_does_not_raise_on_huge_numeric_prerelease_identifier() -> None:
    assert try_parse_semver(f"0.1.0-{_HUGE_DIGIT_STRING}") is None


def test_try_parse_semver_does_not_raise_on_huge_numeric_prerelease_identifier_among_others() -> (
    None
):
    assert try_parse_semver(f"0.1.0-alpha.{_HUGE_DIGIT_STRING}") is None


def test_is_client_version_too_old_does_not_raise_on_huge_major() -> None:
    assert is_client_version_too_old(f"{_HUGE_DIGIT_STRING}.0.0", "0.1.0") is None


def test_is_client_version_too_old_does_not_raise_on_huge_numeric_prerelease_identifier() -> None:
    assert is_client_version_too_old(f"0.1.0-{_HUGE_DIGIT_STRING}", "0.1.0") is None


def test_a_realistic_semver_with_prerelease_and_build_still_parses() -> None:
    """Guarda contra un acotado de longitud demasiado agresivo."""
    parsed = try_parse_semver("1.2.3-beta.1+build.5")
    assert parsed is not None
    assert (parsed.major, parsed.minor, parsed.patch, parsed.prerelease) == (1, 2, 3, "beta.1")
