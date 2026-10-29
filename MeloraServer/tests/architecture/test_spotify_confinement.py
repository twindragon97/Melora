"""A-P: lo específico de Spotify sólo vive en `providers/spotify_import*.py` (M20 spec §2.1).

Mismo método que AT-10 (`test_provider_confinement.py`): se lee el texto, no se importa.
"""

from __future__ import annotations

from pathlib import Path

from tests.architecture._source_tree import SRC_ROOT, iter_python_files

PROVIDERS_ROOT = SRC_ROOT / "providers"
#: Por nombre y de una en una (la exención por patrón fue por donde la auditoría de M4 burló AT-4).
_SPOTIFY_MARKERS = ("spotify.com", "pathfinder", "__NEXT_DATA__")
#: Excepción heredada de S2: construye el enlace público «Imported from Spotify» (D-283.3), que es
#: un enlace para el usuario y no una lectura del proveedor.
_ALLOWED_OUTSIDE = frozenset({"interfaces/http/routes/playlists.py"})


def _is_provider_module(path: Path) -> bool:
    return path.parent == PROVIDERS_ROOT and path.name.startswith("spotify_import") and path.suffix == ".py"


def _offenders() -> list[str]:
    found = []
    for path in iter_python_files(SRC_ROOT):
        relative = path.relative_to(SRC_ROOT).as_posix()
        if _is_provider_module(path) or relative in _ALLOWED_OUTSIDE:
            continue
        text = path.read_text(encoding="utf-8")
        if any(marker in text for marker in _SPOTIFY_MARKERS):
            found.append(relative)
    return sorted(found)


def test_nada_de_spotify_fuera_de_su_proveedor() -> None:
    assert _offenders() == [], (
        "hosts o claves de Spotify fuera de `providers/spotify_import*.py` (M20 spec §2.1)"
    )


def test_la_comprobacion_ve_el_proveedor_y_la_excepcion_sigue_haciendo_falta() -> None:
    """Sin esto la de arriba pasa igual recorriendo cero ficheros, o con una exención muerta."""
    provider = PROVIDERS_ROOT / "spotify_import.py"
    assert provider.is_file()
    assert all(marker in provider.read_text(encoding="utf-8") for marker in _SPOTIFY_MARKERS)
    assert len(iter_python_files(SRC_ROOT)) >= 40
    for relative in _ALLOWED_OUTSIDE:
        text = (SRC_ROOT / relative).read_text(encoding="utf-8")
        assert any(marker in text for marker in _SPOTIFY_MARKERS), f"exencion muerta: {relative}"


def test_el_puerto_generico_no_nombra_a_spotify_ni_sus_rutas() -> None:
    port = (PROVIDERS_ROOT / "playlist_import.py").read_text(encoding="utf-8")
    assert not any(marker in port for marker in _SPOTIFY_MARKERS)
