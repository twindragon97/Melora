"""Las degradaciones obligatorias de §13.2, una por una.

Nacen de un hueco encontrado al medir: de las cinco que §13.2 lista, **solo dos
tenían prueba** -- «no se ha verificado el artista» y «no es el audio oficial»
--, y las dos existen porque una auditoría obligó a escribirlas (CR-1 y S1). Las
otras tres se podían borrar del código y la batería seguía verde.

Se descubrió retirando la del álbum a propósito (D-111): no falló ni una prueba.

La forma importa. Cada caso deja **todo lo demás en coincidencia exacta** y
estropea una sola señal, porque una degradación que se comprueba con un
candidato malo en varias cosas no demuestra cuál de ellas la produjo -- es el
mismo error que dejó ciega la contraprueba de los cinco `CHECK` de
`match_candidate` (`m11-matching.md` §13.3).
"""

from __future__ import annotations

import pytest

from melora.matching.models import Band, MatchTarget
from melora.matching.scoring import band_of, score
from melora.matching.settings import MatchingSettings
from melora.providers.catalog import ArtistRef, CandidateTrack

_OFFICIAL = "MUSIC_VIDEO_TYPE_ATV"


def _target(**overrides: object) -> MatchTarget:
    base: dict[str, object] = {
        "title": "Hotel California",
        "artists": ("Eagles",),
        "album": "Hotel California",
        "duration_s": 391,
        "explicit": False,
    }
    base.update(overrides)
    return MatchTarget(**base)  # type: ignore[arg-type]


def _candidate(**overrides: object) -> CandidateTrack:
    base: dict[str, object] = {
        "video_id": "aaaaaaaaaaa",
        "title": "Hotel California",
        "artists": (ArtistRef("Eagles"),),
        "album_title": "Hotel California",
        "duration_s": 391,
        "explicit": False,
        "video_type": _OFFICIAL,
    }
    base.update(overrides)
    return CandidateTrack(**base)  # type: ignore[arg-type]


def _band(target: MatchTarget, candidate: CandidateTrack) -> tuple[Band, tuple[str, ...]]:
    settings = MatchingSettings()
    return band_of(target, candidate, score(target, candidate, settings), settings)


def test_todo_exacto_es_banda_alta_y_sin_una_sola_degradacion() -> None:
    """El control positivo, y va primero a propósito.

    Sin él, cualquiera de las pruebas de abajo podría estar aprobando porque el
    caso base ya degradaba por otro motivo, y entonces no demostrarían nada
    sobre la señal que dicen estropear.
    """
    banda, degradaciones = _band(_target(), _candidate())

    assert banda is Band.HIGH
    assert degradaciones == ()


@pytest.mark.parametrize(
    ("caso", "cambios_candidato", "cambios_objetivo", "esperado"),
    [
        (
            "la duración del candidato no se sabe",
            {"duration_s": None},
            {},
            "duración desconocida en algún lado",
        ),
        (
            "la duración se pasa del margen exacto",
            {"duration_s": 391 + 10},
            {},
            "la duración no coincide con exactitud",
        ),
        (
            "el artista no se ha verificado",
            {},
            {"artists": ()},
            "no se ha verificado el artista",
        ),
        (
            "no es el audio oficial, es un vídeo",
            {"video_type": "MUSIC_VIDEO_TYPE_OMV"},
            {},
            "no es el audio oficial, es un vídeo",
        ),
        (
            "uno dice explicit y el otro no",
            {"explicit": True},
            {"explicit": False},
            "desacuerdo explicit/clean",
        ),
        (
            "las etiquetas de versión no son compatibles",
            {"title": "Hotel California (Live)"},
            {"title": "Hotel California"},
            "etiquetas de versión incompatibles",
        ),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_cada_degradacion_obligatoria_baja_de_banda_alta(
    caso: str,
    cambios_candidato: dict[str, object],
    cambios_objetivo: dict[str, object],
    esperado: str,
) -> None:
    """§13.2: bajan de Alta **sea cual sea el score**.

    Cada caso estropea **una sola** señal y deja el resto exacto, así que la
    degradación que aparece solo puede venir de ésa.
    """
    target = _target(**cambios_objetivo)
    candidate = _candidate(**cambios_candidato)

    banda, degradaciones = _band(target, candidate)

    assert esperado in degradaciones, f"{caso}: salieron {degradaciones}"
    assert banda is not Band.HIGH, (
        f"{caso}: degradó con «{esperado}» y aun así quedó en banda Alta, "
        "que es justo lo que §13.2 prohíbe"
    )


def test_un_album_distinto_ya_no_degrada_por_si_solo() -> None:
    """**D-111**, y es la decisión que esta prueba fija.

    Medido sobre 30 canciones reales: 7 preguntaban y **4 eran solo por el
    álbum**, las cuatro con 95 de 100 -- título exacto, artista exacto, duración
    exacta. YouTube Music sirve el tema desde otra edición (un remaster, un
    grandes éxitos, una deluxe) y eso no es otra grabación.

    Downtify usa el álbum para **ordenar** -- premia 25 si coincide, castiga 15
    si no -- y siempre descarga al ganador. Melora había convertido esa
    preferencia en una duda que bloquea.

    El álbum sigue puntuando, así que el candidato del disco correcto sigue
    ganando cuando existe; lo que ya no hace es impedir la banda Alta por sí
    solo.
    """
    candidate = _candidate(album_title="The Very Best Of Eagles")

    banda, degradaciones = _band(_target(), candidate)

    assert degradaciones == (), f"el álbum volvió a degradar: {degradaciones}"
    assert banda is Band.HIGH


def test_el_album_sigue_puntuando_aunque_no_degrade() -> None:
    """La otra mitad de D-111, y sin esto la decisión quedaría a medias.

    Si quitar la degradación hubiera venido con quitar el componente del score,
    el candidato del disco correcto dejaría de ganar al del recopilatorio, y lo
    que se pedía era **ordenar**, no ignorar.
    """
    settings = MatchingSettings()
    target = _target()

    del_disco = score(target, _candidate(), settings)
    de_otro = score(target, _candidate(album_title="The Very Best Of Eagles"), settings)

    assert del_disco.album > de_otro.album
    assert del_disco.total > de_otro.total
