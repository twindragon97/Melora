"""A-L: los hosts de Last.fm y el cálculo de `api_sig` sólo viven en `providers/lastfm_client.py` (M21 §2.4).

Mismo método que A-P (`test_spotify_confinement.py`): se lee el texto, no se importa.
"""

from __future__ import annotations

from tests.architecture._source_tree import SRC_ROOT, iter_python_files

PROVIDER = SRC_ROOT / "providers" / "lastfm_client.py"
#: Hosts y firma, uno a uno. La palabra «Last.fm» en comentarios y nombres de tabla no cuenta: no es un host.
_LASTFM_MARKERS = ("audioscrobbler", "www.last.fm", "api_sig")


def _offenders() -> list[str]:
    found = []
    for path in iter_python_files(SRC_ROOT):
        if path == PROVIDER:
            continue
        text = path.read_text(encoding="utf-8")
        if any(marker in text for marker in _LASTFM_MARKERS):
            found.append(path.relative_to(SRC_ROOT).as_posix())
    return sorted(found)


def test_nada_de_hosts_ni_firma_de_lastfm_fuera_de_su_proveedor() -> None:
    assert _offenders() == [], "hosts o `api_sig` de Last.fm fuera de `providers/lastfm_client.py` (M21 §2.4)"


def test_la_comprobacion_ve_el_proveedor() -> None:
    """Sin esto la de arriba pasa igual con el proveedor movido o los marcadores obsoletos."""
    assert PROVIDER.is_file()
    text = PROVIDER.read_text(encoding="utf-8")
    assert all(marker in text for marker in _LASTFM_MARKERS)
    assert len(iter_python_files(SRC_ROOT)) >= 40
