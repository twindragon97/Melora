"""El adaptador de YouTube Music: la traducción y, sobre todo, sus fallos.

Sin red. El cliente es un doble que devuelve respuestas grabadas con la forma
que documenta `ytmusicapi`, porque lo que se prueba aquí es **la traducción**,
no que YouTube Music conteste.

La prueba que más importa de este fichero es
`test_un_fallo_del_proveedor_no_parece_una_lista_vacia`: es la invariante 3 del
contrato de matching, y es el fallo que Downtify tiene de serie.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from melora.providers.catalog import ArtistRef
from melora.providers.errors import (
    ProviderError,
    RateLimited,
    UpstreamChanged,
    UpstreamUnavailable,
)
from melora.providers.youtube_music import YouTubeMusicCatalogProvider

pytestmark = pytest.mark.asyncio

_VIDEO = "iKLU7z_xdYQ"


class _FakeClient:
    """Un `ytmusicapi` de mentira: devuelve lo que se le dé, o lanza lo que se le dé."""

    def __init__(
        self,
        *,
        search_result: Any = None,
        album_result: Any = None,
        raises: Exception | None = None,
    ) -> None:
        self._search_result = search_result
        self._album_result = album_result
        self._raises = raises
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.thread_names: list[str] = []

    def search(self, query: str, *, filter: str, limit: int) -> Any:  # noqa: A002
        self.calls.append(("search", (query, filter, limit)))
        self.thread_names.append(threading.current_thread().name)
        if self._raises is not None:
            raise self._raises
        return self._search_result

    def get_album(self, browse_id: str) -> Any:
        self.calls.append(("get_album", (browse_id,)))
        self.thread_names.append(threading.current_thread().name)
        if self._raises is not None:
            raise self._raises
        return self._album_result


def _song_row(**overrides: Any) -> dict[str, Any]:
    """Una fila de canción con la forma que documenta `ytmusicapi`."""
    row: dict[str, Any] = {
        "videoId": _VIDEO,
        "title": "Walk On Water",
        "artists": [{"name": "Eminem", "id": "UCedvOgsKFzcK3hA5taf3KoQ"}],
        "album": {"name": "Revival", "id": "MPREb_x"},
        "duration": "5:03",
        "duration_seconds": 303,
        "isExplicit": True,
        "isAvailable": True,
        "videoType": "MUSIC_VIDEO_TYPE_ATV",
    }
    row.update(overrides)
    return row


# --- La traducción -----------------------------------------------------------


async def test_una_fila_normal_se_traduce_entera() -> None:
    provider = YouTubeMusicCatalogProvider(_FakeClient(search_result=[_song_row()]))

    (candidate,) = await provider.search_tracks("eminem walk on water", limit=5)

    assert candidate.video_id == _VIDEO
    assert candidate.title == "Walk On Water"
    assert candidate.artists == (ArtistRef(name="Eminem", provider_id="UCedvOgsKFzcK3hA5taf3KoQ"),)
    assert candidate.album_title == "Revival"
    assert candidate.duration_s == 303
    assert candidate.explicit is True
    assert candidate.available is True
    assert candidate.video_type == "MUSIC_VIDEO_TYPE_ATV"


@pytest.mark.parametrize(
    ("overrides", "motivo"),
    [
        ({"videoId": None}, "sin videoId"),
        ({"videoId": "corto"}, "videoId demasiado corto para ser de YouTube"),
        ({"title": ""}, "sin título"),
        ({"title": "   "}, "título de solo espacios"),
    ],
)
async def test_una_fila_inservible_se_salta_sin_romper_las_demas(
    overrides: dict[str, Any], motivo: str
) -> None:
    """Ruido del proveedor, no rotura del contrato: se salta y se sigue."""
    client = _FakeClient(search_result=[_song_row(**overrides), _song_row()])
    provider = YouTubeMusicCatalogProvider(client)

    candidates = await provider.search_tracks("x", limit=5)

    assert len(candidates) == 1, f"deberia haberse saltado la fila {motivo}"


async def test_la_duracion_sale_del_entero_y_si_no_del_texto() -> None:
    client = _FakeClient(
        search_result=[
            _song_row(duration_seconds=303, duration="9:99"),
            _song_row(duration_seconds=None, duration="3:45"),
            _song_row(duration_seconds=None, duration="1:02:03"),
        ]
    )
    provider = YouTubeMusicCatalogProvider(client)

    first, second, third = await provider.search_tracks("x", limit=5)

    assert first.duration_s == 303, "el entero gana al texto"
    assert second.duration_s == 225
    assert third.duration_s == 3723, "tambien lee horas"


@pytest.mark.parametrize("raw", [0, "0:00", None, "", "no es una duracion"])
async def test_una_duracion_de_cero_o_ilegible_es_desconocida_y_no_cero(raw: Any) -> None:
    """§13.1: desconocida y cero no son lo mismo.

    El baseline puntúa el 0 como si fuera una duración (`matching-baseline.md`
    §6.1). Si aquí se tradujera a `0`, una pista sin duración competiría como si
    midiera cero segundos, y además podría alcanzar banda Alta, que es
    justamente lo que §13.1 prohíbe.
    """
    client = _FakeClient(search_result=[_song_row(duration_seconds=raw, duration=raw)])
    provider = YouTubeMusicCatalogProvider(client)

    (candidate,) = await provider.search_tracks("x", limit=5)

    assert candidate.duration_s is None


async def test_solo_un_false_explicito_marca_no_disponible() -> None:
    """D-108 descarta por `isAvailable is False`, no por ausencia del campo.

    Si la ausencia contara como no disponible, el día que el proveedor dejara de
    mandar el campo la etapa E se quedaría sin candidatos en silencio.
    """
    client = _FakeClient(
        search_result=[
            _song_row(isAvailable=False),
            _song_row(),
            {k: v for k, v in _song_row().items() if k != "isAvailable"},
        ]
    )
    provider = YouTubeMusicCatalogProvider(client)

    no_disponible, disponible, sin_decir = await provider.search_tracks("x", limit=5)

    assert no_disponible.available is False
    assert disponible.available is True
    assert sin_decir.available is None


# --- El álbum ----------------------------------------------------------------


async def test_las_pistas_heredan_el_artista_del_album_cuando_no_lo_traen() -> None:
    """Sin este relevo, verificar el artista en la etapa E rechazaría discos enteros.

    En un álbum de un solo artista las pistas no repiten el crédito: viene una
    vez, en el álbum. El dato existe, solo que un nivel más arriba.
    """
    client = _FakeClient(
        album_result={
            "title": "Revival",
            "artists": [{"name": "Eminem"}],
            "year": "2017",
            "tracks": [
                _song_row(artists=[]),
                _song_row(artists=[{"name": "Beyoncé"}]),
            ],
        }
    )
    provider = YouTubeMusicCatalogProvider(client)

    album = await provider.get_album("MPREb_x")

    assert album is not None
    assert album.year == 2017
    assert album.tracks[0].artists == (ArtistRef(name="Eminem"),), "hereda del album"
    assert album.tracks[1].artists == (ArtistRef(name="Beyoncé"),), "el suyo manda"


async def test_un_album_que_el_proveedor_no_conoce_es_none_y_no_un_fallo() -> None:
    provider = YouTubeMusicCatalogProvider(_FakeClient(album_result=None))

    assert await provider.get_album("MPREb_x") is None


async def test_la_busqueda_de_albumes_conserva_el_artista_que_la_etapa_E_ignoraba() -> None:
    """Ese `artist` es el dato que D-108 empieza a mirar."""
    client = _FakeClient(
        search_result=[
            {
                "browseId": "MPREb_IInSY5QXXrW",
                "title": "(What's The Story) Morning Glory?",
                "artist": "Oasis",
                "year": "1995",
            }
        ]
    )
    provider = YouTubeMusicCatalogProvider(client)

    (album,) = await provider.search_albums("oasis morning glory", limit=20)

    assert album.browse_id == "MPREb_IInSY5QXXrW"
    assert album.artist == "Oasis"
    assert album.year == 1995


# --- Los fallos: la parte que de verdad importa ------------------------------


async def test_un_fallo_del_proveedor_no_parece_una_lista_vacia() -> None:
    """**Invariante 3**, y el fallo que Downtify tiene de serie.

    Una caída de red y «esta canción no existe» son cosas distintas. Si el
    adaptador devolviera `()` ante un fallo, una caída de YouTube Music se
    parecería a una biblioteca entera de canciones inexistentes, y el resolvedor
    no tendría forma de notar la diferencia.
    """
    provider = YouTubeMusicCatalogProvider(_FakeClient(raises=OSError("conexión perdida")))

    with pytest.raises(UpstreamUnavailable):
        await provider.search_tracks("x", limit=5)
    with pytest.raises(UpstreamUnavailable):
        await provider.search_albums("x", limit=5)
    with pytest.raises(UpstreamUnavailable):
        await provider.get_album("MPREb_x")


@pytest.mark.parametrize(
    "mensaje",
    ["HTTP 429 Too Many Requests", "too many requests", "rate limit exceeded"],
)
async def test_el_limite_de_ritmo_se_distingue_de_una_caida(mensaje: str) -> None:
    """Reintentar deprisa un 429 empeora el problema; reintentar una caída, no."""
    provider = YouTubeMusicCatalogProvider(_FakeClient(raises=RuntimeError(mensaje)))

    with pytest.raises(RateLimited) as excinfo:
        await provider.search_tracks("x", limit=5)

    assert isinstance(excinfo.value, ProviderError)


@pytest.mark.parametrize("respuesta", [{"no": "es una lista"}, "texto", 42])
async def test_una_respuesta_con_otra_forma_es_una_rotura_no_un_reintento(
    respuesta: Any,
) -> None:
    """`UpstreamChanged` y no `UpstreamUnavailable`: reintentar no lo arregla.

    `ytmusicapi` reconstruye una API interna por ingeniería inversa, así que
    esto ocurrirá. Confundirlo con un fallo transitorio esconde una rotura real
    detrás de un reintento eterno.
    """
    provider = YouTubeMusicCatalogProvider(_FakeClient(search_result=respuesta))

    with pytest.raises(UpstreamChanged):
        await provider.search_tracks("x", limit=5)


async def test_una_lista_con_basura_dentro_se_tolera() -> None:
    """La forma de la respuesta es correcta; sus elementos, no todos. Se saltan."""
    client = _FakeClient(search_result=[None, "texto", 42, _song_row()])
    provider = YouTubeMusicCatalogProvider(client)

    assert len(await provider.search_tracks("x", limit=5)) == 1


# --- Y que no bloquee el servidor -------------------------------------------


async def test_la_llamada_bloqueante_no_corre_en_el_bucle_de_eventos() -> None:
    """`ytmusicapi` es síncrona y hace HTTP bloqueante.

    Llamarla desde la corrutina congelaría el bucle del proceso `api` entero
    mientras dura la petición: no solo esta búsqueda, sino todas, incluido el
    `healthcheck`. Esto comprueba que de verdad va a otro hilo, porque es el
    tipo de cosa que funciona igual de bien en una prueba y fatal en producción.
    """
    client = _FakeClient(search_result=[])
    provider = YouTubeMusicCatalogProvider(client)
    hilo_del_bucle = threading.current_thread().name

    await provider.search_tracks("x", limit=5)

    assert client.thread_names, "la llamada no llego a ejecutarse"
    assert client.thread_names[0] != hilo_del_bucle, (
        "la llamada bloqueante corrio en el hilo del bucle de eventos"
    )


async def test_el_bucle_sigue_atendiendo_mientras_el_proveedor_tarda() -> None:
    """La consecuencia observable de lo anterior, no su mecanismo."""

    class _SlowClient(_FakeClient):
        def search(self, query: str, *, filter: str, limit: int) -> Any:  # noqa: A002
            threading.Event().wait(0.25)
            return []

    provider = YouTubeMusicCatalogProvider(_SlowClient())
    latidos = 0

    async def _latir() -> None:
        nonlocal latidos
        while True:
            await asyncio.sleep(0.01)
            latidos += 1

    tarea = asyncio.create_task(_latir())
    try:
        await provider.search_tracks("x", limit=5)
    finally:
        tarea.cancel()

    assert latidos > 5, (
        f"el bucle solo latio {latidos} veces mientras el proveedor tardaba 250 ms: "
        "se quedo bloqueado"
    )
