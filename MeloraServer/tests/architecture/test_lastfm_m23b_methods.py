"""AT M23b (generation §10): métodos de Last.fm y rutas prohibidas.

3. `track.getSimilar` y `/player/station` no aparecen en `src/`, ni como texto
   ni en comentarios.
4. `track.getInfo` sólo puede aparecer en una lista blanca de rutas: el cliente,
   el parser de señales, el bucle de señales y `lastfm/`.

Es búsqueda de texto sobre el fichero entero (no `ast`) a propósito: los
comentarios también cuentan.
"""

from __future__ import annotations

from tests.architecture._source_tree import SRC_ROOT, iter_python_files

_NEVER = ("track.getSimilar", "/player/station")
_GET_INFO = "track.getInfo"
_GET_INFO_ALLOWED_FILES = {
    "providers/lastfm_client.py",
    "providers/lastfm_signal_parsers.py",
    "worker/signal_reader.py",
}
_GET_INFO_ALLOWED_DIRS = ("lastfm/",)


def _files_containing(needle: str) -> list[str]:
    return sorted(
        rel
        for path in iter_python_files(SRC_ROOT)
        if needle in path.read_text(encoding="utf-8")
        for rel in [path.relative_to(SRC_ROOT).as_posix()]
    )


def _get_info_allowed(rel: str) -> bool:
    return rel in _GET_INFO_ALLOWED_FILES or rel.startswith(_GET_INFO_ALLOWED_DIRS)


def test_get_similar_y_player_station_no_aparecen_en_src() -> None:
    for needle in _NEVER:
        assert not _files_containing(needle), (
            f"`{needle}` no puede aparecer en `src/` (M23b §10), ni en comentarios: "
            f"{_files_containing(needle)}"
        )


def test_track_get_info_solo_en_la_lista_blanca() -> None:
    offenders = [rel for rel in _files_containing(_GET_INFO) if not _get_info_allowed(rel)]
    assert not offenders, (
        "`track.getInfo` sólo puede aparecer en providers/lastfm_client.py, "
        "providers/lastfm_signal_parsers.py, worker/signal_reader.py y lastfm/ "
        f"(M23b §10). Aparece en: {offenders}"
    )


def test_read_methods_es_exactamente_el_conjunto_esperado() -> None:
    """Concatenar el nombre eludiría la búsqueda de texto; el conjunto cerrado no."""
    from melora.providers.lastfm_client import READ_METHODS

    m23a = {
        "user.getTopArtists",
        "user.getTopTracks",
        "user.getRecentTracks",
        "user.getLovedTracks",
        "artist.getSimilar",
        "artist.getTopTags",
    }
    assert READ_METHODS == frozenset(m23a | {"track.getInfo", "artist.getTopTracks", "tag.getTopTracks"})
    assert "track.getSimilar" not in READ_METHODS


def test_la_comprobacion_ve_de_verdad_el_cliente() -> None:
    """Sin esto, la lista blanca aprueba igual si el recorrido no ve nada."""
    assert "providers/lastfm_client.py" in _files_containing(_GET_INFO)
