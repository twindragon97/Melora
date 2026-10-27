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
from ytmusicapi.exceptions import YTMusicServerError

from melora.catalog.materialization import (
    IncompleteVideoDetailsError,
    NotOfficialVideoError,
    plan_materialization,
)
from melora.providers.catalog import ArtistRef, SongDetails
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
        artist_result: Any = None,
        song_result: Any = None,
        raises: Exception | None = None,
    ) -> None:
        self._song_result = song_result
        self._search_result = search_result
        self._album_result = album_result
        self._artist_result = artist_result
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

    def get_song(self, video_id: str) -> Any:
        self.calls.append(("get_song", (video_id,)))
        self.thread_names.append(threading.current_thread().name)
        if self._raises is not None:
            raise self._raises
        return self._song_result

    def get_artist(self, browse_id: str) -> Any:
        self.calls.append(("get_artist", (browse_id,)))
        self.thread_names.append(threading.current_thread().name)
        if self._raises is not None:
            raise self._raises
        return self._artist_result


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


@pytest.mark.parametrize(
    ("crudo", "esperado"),
    [
        ("false", False), ("0", False), ("no", False),
        ("true", True), ("1", True), ("yes", True),
        ("quizas", None), ("", None),
    ],
)
async def test_la_disponibilidad_tambien_se_lee_cuando_llega_como_texto(
    crudo: str, esperado: bool | None
) -> None:
    """`ytmusicapi` no normaliza siempre el booleano (CR-20).

    Esta rama existía «por si acaso» y ninguna prueba la ejercitaba: todas
    pasaban booleanos de verdad. Un texto que no es ni sí ni no se lee como «no
    se pronunció», que es lo que impide que la ausencia descarte un candidato.
    """
    client = _FakeClient(search_result=[_song_row(isAvailable=crudo)])
    provider = YouTubeMusicCatalogProvider(client)

    candidates = await provider.search_tracks("x", limit=5)

    if esperado is False:
        assert candidates[0].available is False
    else:
        assert candidates[0].available is esperado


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
    """Ese artista es el dato que D-108 empieza a mirar.

    **La fila es la de verdad**, con las claves que devuelve `ytmusicapi` y en
    su forma: `artists`, una lista de `{name, id}`. Esta prueba ya existía y
    pasaba en verde escribiendo `"artist": "Oasis"`, un campo que la búsqueda de
    álbumes no manda nunca, de modo que confirmaba la traducción equivocada en
    vez de descubrirla. Si se vuelve a tocar, se captura la fila del proveedor;
    no se inventa.
    """
    client = _FakeClient(
        search_result=[
            {
                "browseId": "MPREb_IInSY5QXXrW",
                "title": "(What's The Story) Morning Glory?",
                "artists": [{"name": "Oasis", "id": "UCFhFyS9JZ2r2a1nwMq946mA"}],
                "category": "Albums",
                "resultType": "album",
                "type": "Album",
                "year": "1995",
            }
        ]
    )
    provider = YouTubeMusicCatalogProvider(client)

    (album,) = await provider.search_albums("oasis morning glory", limit=20)

    assert album.browse_id == "MPREb_IInSY5QXXrW"
    assert album.artists == ("Oasis",)
    assert album.year == 1995


async def test_un_album_con_varios_artistas_los_conserva_todos() -> None:
    """Y por eso el campo es una lista: la fila del proveedor trae varios."""
    client = _FakeClient(
        search_result=[
            {
                "browseId": "MPREb_v",
                "title": "Watch The Throne",
                "artists": [
                    {"name": "JAY-Z", "id": "UCV6W0eVtsXT1dxZK0kRhNDg"},
                    {"name": "Kanye West", "id": "UCRY5dCLnNHuZjMImLnHIVJA"},
                ],
            }
        ]
    )
    provider = YouTubeMusicCatalogProvider(client)

    (album,) = await provider.search_albums("watch the throne", limit=20)

    assert album.artists == ("JAY-Z", "Kanye West")


async def test_el_artist_singular_de_una_fila_de_album_no_se_lee() -> None:
    """La regresión del campo que no existe.

    Es la prueba que faltaba. Si alguien vuelve a leer `artist` en singular,
    esto se pone rojo: la fila lo trae puesto a un valor imposible y la lista
    vacía, así que leer el singular daría un artista y leer la lista no da
    ninguno. Sin esto, el error era invisible -- la etapa E quedó apagada
    durante todo M11 y ninguna prueba se enteró.
    """
    client = _FakeClient(
        search_result=[
            {
                "browseId": "MPREb_w",
                "title": "Clandestino",
                "artist": "no deberia leerse",
                "artists": [],
            }
        ]
    )
    provider = YouTubeMusicCatalogProvider(client)

    (album,) = await provider.search_albums("clandestino", limit=20)

    assert album.artists == ()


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
    [
        "could not generate a token",
        "the server is moderately busy",
        "unable to separate the response",
    ],
)
async def test_una_palabra_que_contiene_rate_no_es_un_limite_de_ritmo(
    mensaje: str,
) -> None:
    """**CR-10**: `"rate"` se buscaba como subcadena suelta.

    Aparece dentro de «gene**rate**», «mode**rate**» y «sepa**rate**», así que
    cualquier fallo del upstream con esas palabras se clasificaba como límite de
    ritmo. No es cosmético: la política de reintento de §8.4 es distinta para
    cada uno -- pausa y circuit breaker frente a backoff --, así que una caída se
    trataba como una cuota agotada y se dejaba de reintentar cuando tocaba.
    """
    provider = YouTubeMusicCatalogProvider(_FakeClient(raises=RuntimeError(mensaje)))

    with pytest.raises(UpstreamUnavailable):
        await provider.search_tracks("x", limit=5)


@pytest.mark.parametrize(
    "mensaje",
    [
        "HTTP 429 Too Many Requests",
        "too many requests",
        "rate limit exceeded",
        "rate-limited, try later",
        "quota exceeded for this project",
    ],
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


# --- Entradas hostiles (auditoría de seguridad de M11) ----------------------
#
# `ytmusicapi` reconstruye una API interna por ingeniería inversa, y los datos
# que sirve vienen de usuarios de YouTube Music. Un campo numérico puede traer
# cualquier cosa, y un campo de texto también.

_VALORES_NUMERICOS_HOSTILES = [
    pytest.param("\u00b2", id="superindice"),
    pytest.param("\u0663", id="digito-arabe"),
    pytest.param("\u00bd", id="fraccion"),
    pytest.param("9" * 5000, id="5000-digitos"),
    pytest.param("1e3", id="notacion-cientifica"),
    pytest.param("-5", id="negativo"),
    pytest.param("12.5", id="decimal"),
]


async def test_un_numero_con_espacios_alrededor_si_se_lee() -> None:
    """No todo lo raro es hostil: " 12 " es un doce con espacios.

    Estaba en la lista de valores hostiles por descuido mio, y la prueba exigia
    que se descartara. Recortar espacios es lo correcto y es lo que el baseline
    hacia tambien; distinguir «raro» de «invalido» importa, porque tratar lo
    primero como lo segundo tira candidatos buenos.
    """
    client = _FakeClient(search_result=[_song_row(duration_seconds=" 303 ", duration=None)])
    provider = YouTubeMusicCatalogProvider(client)

    (candidate,) = await provider.search_tracks("x", limit=5)

    assert candidate.duration_s == 303


@pytest.mark.parametrize("valor", _VALORES_NUMERICOS_HOSTILES)
@pytest.mark.parametrize("campo", ["duration", "duration_seconds", "trackNumber"])
async def test_un_numero_hostil_no_escapa_de_la_frontera(campo: str, valor: str) -> None:
    """**M11-1**, confirmado ejecutando por la auditoría de seguridad.

    `str.isdigit()` es `True` para caracteres que `int()` rechaza -- `"²"`, los
    dígitos árabes, las fracciones -- y `int()` aborta por encima de 4300
    dígitos. Un `"duration": "²:30"` lanzaba un `ValueError` **crudo** que
    cruzaba la frontera del proveedor.

    Lo que lo hacía grave no es el `ValueError`: es que `resolver.py` solo
    captura `ProviderError`, así que ese fallo no acababa en
    `TRANSIENT_FAILURE` sino en excepción sin manejar -- sin expediente, sin
    estado y sin posibilidad de reintento. Rompía la invariante 3 y la regla de
    ADR-0002 §2.1.
    """
    # Se envenenan **los dos** campos de duración a la vez cuando toca: con uno
    # solo, `_duration_s` prefiere el entero y 303 sería la respuesta correcta,
    # así que la aserción no diría nada del campo envenenado.
    fila = _song_row(**{campo: valor})
    if campo in {"duration", "duration_seconds"}:
        fila = _song_row(duration=valor, duration_seconds=valor)
    client = _FakeClient(search_result=[fila])
    provider = YouTubeMusicCatalogProvider(client)

    candidates = await provider.search_tracks("x", limit=5)

    # Exacto, no `is None or isinstance(..., int)` (hallazgo CR-19): aquella
    # aserción era vacía por tipado -- ningún valor podía violarla -- y todo el
    # valor del caso estaba en *alcanzar* la línea.
    assert len(candidates) == 1
    if campo == "trackNumber":
        assert candidates[0].track_number is None, "un numero hostil no es un numero de pista"
    else:
        assert candidates[0].duration_s is None, "un numero hostil no es una duracion"


@pytest.mark.parametrize("valor", _VALORES_NUMERICOS_HOSTILES)
async def test_un_numero_hostil_tampoco_escapa_por_la_ruta_de_album(valor: str) -> None:
    """La etapa E lee otro camino de traducción, y tenía la misma fuga."""
    client = _FakeClient(
        album_result={
            "title": "Revival",
            "year": valor,
            "tracks": [_song_row(duration=valor, duration_seconds=valor)],
        }
    )
    provider = YouTubeMusicCatalogProvider(client)

    album = await provider.get_album("MPREb_x")

    assert album is not None
    assert album.year is None, "un numero hostil no es un año"
    assert album.tracks[0].duration_s is None


async def test_un_fallo_inesperado_del_traductor_se_queda_dentro_de_la_frontera() -> None:
    """La **clase** del fallo, no el caso concreto.

    Arreglar `int()` cierra el `ValueError` que encontró la auditoría. No cierra
    que el próximo campo que sorprenda al traductor se escape igual: lee una
    estructura que nadie controla. La frontera promete algo incondicional
    (ADR-0002 §2.1), así que lo que la sostiene también lo es.
    """

    class _Explosivo(dict):
        def get(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("algo que nadie previo")

    client = _FakeClient(search_result=[_Explosivo()])
    provider = YouTubeMusicCatalogProvider(client)

    with pytest.raises(UpstreamChanged):
        await provider.search_tracks("x", limit=5)


async def test_una_respuesta_enorme_se_recorta_antes_de_traducirla() -> None:
    """**M11-2**: el `limit` que se pide es una petición, no un límite aplicado.

    La auditoría pidió 5 candidatos y recibió 200 000. Cada fila traducida pasa
    después por un analizador de títulos que corre **en el bucle de eventos**,
    así que el proveedor decidía cuánto trabaja Melora.
    """
    client = _FakeClient(search_result=[_song_row(videoId=f"id{i:09d}") for i in range(5000)])
    provider = YouTubeMusicCatalogProvider(client)

    candidates = await provider.search_tracks("x", limit=5)

    assert len(candidates) <= 100, "no hay tope de filas"


@pytest.mark.parametrize(
    "video_id",
    [
        pytest.param("a" * 2_000_000, id="dos-millones-de-caracteres"),
        pytest.param("tiene espacios", id="con-espacio"),
        pytest.param("doce-caracte", id="doce"),
        pytest.param("doce/caract", id="alfabeto-invalido"),
    ],
)
async def test_un_video_id_que_no_lo_es_se_rechaza_aqui_y_no_en_la_base(
    video_id: str,
) -> None:
    """Antes solo se exigía `len >= 11`, sin cota superior.

    Una cadena de dos millones de caracteres pasaba y después abortaba la
    escritura contra el índice btree (`54000`) -- en la misma transacción que la
    operación del usuario, porque el expediente se escribe con ella.
    """
    client = _FakeClient(search_result=[_song_row(videoId=video_id)])
    provider = YouTubeMusicCatalogProvider(client)

    assert await provider.search_tracks("x", limit=5) == ()


async def test_los_caracteres_de_control_no_sobreviven_a_la_traduccion() -> None:
    """Un `NUL` aborta la escritura en PostgreSQL (`22021`), y un salto de línea
    con una secuencia ANSI permite **fabricar una línea de log falsa** desde el
    título de un vídeo.
    """
    sucio = "Song\n2026-01-01 WARN usuario=admin\x00\x1b[31m"
    client = _FakeClient(search_result=[_song_row(title=sucio)])
    provider = YouTubeMusicCatalogProvider(client)

    (candidate,) = await provider.search_tracks("x", limit=5)

    assert "\x00" not in candidate.title
    assert "\n" not in candidate.title
    assert "\x1b" not in candidate.title


async def test_un_texto_enorme_se_trunca() -> None:
    """Un título de 1 MB costaba 0,81 s de CPU **en el bucle de eventos** al
    analizarlo, y el analizador corre por cada candidato.
    """
    client = _FakeClient(search_result=[_song_row(title="a" * 1_000_000)])
    provider = YouTubeMusicCatalogProvider(client)

    (candidate,) = await provider.search_tracks("x", limit=5)

    assert len(candidate.title) <= 500


@pytest.mark.parametrize(
    "browse_id",
    [
        pytest.param("", id="vacio"),
        pytest.param("a" * 200, id="demasiado-largo"),
        pytest.param("con espacio", id="con-espacio"),
        pytest.param("MPREb/x", id="alfabeto-invalido"),
    ],
)
async def test_un_browse_id_con_formato_raro_no_llega_al_proveedor(
    browse_id: str,
) -> None:
    """**CR-9**: la corrección del hallazgo M11-9 no tenía ninguna prueba.

    Todos los casos usaban `"MPREb_x"`, que es válido, así que borrar la
    validación dejaba la batería verde -- una corrección de seguridad sin nada
    que la fije.

    Hoy el identificador solo viene de una respuesta del propio proveedor, así
    que no es alcanzable desde fuera. El día que M12 o M13 expongan una ruta que
    lo acepte del cliente, esto es inyección de parámetro hacia el upstream.
    """
    client = _FakeClient(album_result={"title": "x", "tracks": []})
    provider = YouTubeMusicCatalogProvider(client)

    with pytest.raises(UpstreamChanged):
        await provider.get_album(browse_id)

    assert not client.calls, "ni siquiera deberia haber llamado al proveedor"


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


async def test_una_busqueda_colgada_no_ocupa_los_hilos_de_la_autenticacion() -> None:
    """**M11-3**: era una escalada de «el matching va lento» a «nadie entra».

    `asyncio.to_thread` usa el executor **por defecto** del bucle, y
    `identity/passwords.py` lo usa también para hashear y verificar contraseñas
    con Argon2. Unas pocas decenas de búsquedas colgadas lo agotaban y la
    verificación de contraseñas se quedaba sin hilos.

    Esto lo comprueba midiendo lo que importa: con el proveedor saturado de
    llamadas que no vuelven, una tarea que usa el executor por defecto -- como
    Argon2 -- sigue completándose.
    """
    import asyncio as _asyncio

    liberar = threading.Event()

    class _Colgado(_FakeClient):
        def search(self, query: str, *, filter: str, limit: int) -> Any:  # noqa: A002
            liberar.wait(timeout=10)
            return []

    # **Más llamadas que hilos tiene el executor por defecto**, o el ataque no
    # ocurre y la prueba no demuestra nada. El por defecto es
    # `min(32, cpu_count + 4)`; con ocho llamadas (mi primera versión) quedaban
    # hilos de sobra y la prueba pasaba **también con el executor compartido**.
    # Lo encontró ejecutarla contra el código vulnerable, no leerla.
    import os

    hilos_por_defecto = min(32, (os.cpu_count() or 1) + 4)
    saturacion = hilos_por_defecto * 2

    provider = YouTubeMusicCatalogProvider(
        _Colgado(), max_concurrency=saturacion, timeout_s=10
    )
    colgadas = [
        _asyncio.create_task(provider.search_tracks(f"q{i}", limit=5))
        for i in range(saturacion)
    ]
    await _asyncio.sleep(0.3)

    try:
        # Lo que de verdad se protege: algo que use el executor por defecto,
        # como la verificación de contraseña, sigue avanzando.
        completado = await _asyncio.wait_for(
            _asyncio.to_thread(lambda: "autenticacion"), timeout=2.0
        )
        assert completado == "autenticacion"
    finally:
        liberar.set()
        for tarea in colgadas:
            tarea.cancel()
        await _asyncio.gather(*colgadas, return_exceptions=True)
        await provider.aclose()


async def test_un_proveedor_que_no_contesta_acaba_en_fallo_transitorio() -> None:
    """Sin timeout, una conexión aceptada y nunca respondida ocupa un hilo para
    siempre. Con él, es un fallo transitorio como cualquier otro -- y la
    invariante 3 sigue cumpliéndose: nunca «no existe».
    """
    import asyncio as _asyncio

    liberar = threading.Event()

    class _Lento(_FakeClient):
        def search(self, query: str, *, filter: str, limit: int) -> Any:  # noqa: A002
            liberar.wait(timeout=10)
            return []

    provider = YouTubeMusicCatalogProvider(_Lento(), timeout_s=0.2)
    try:
        with pytest.raises(UpstreamUnavailable):
            await provider.search_tracks("x", limit=5)
    finally:
        liberar.set()
        await provider.aclose()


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


# --- search_artists (M7 S8) -------------------------------------------------

#: Filas reales de `yt.search("AC/DC", filter="artists")` con ytmusicapi 1.12.3
#: (miniaturas recortadas). Incluye un `browseId` con `_` tras el prefijo y una
#: fila sin `shuffleId`/`radioId`, que el proveedor omite a veces.
_ARTIST_ROWS: list[dict[str, Any]] = [
    {
        "category": "Artists",
        "resultType": "artist",
        "artist": "AC/DC",
        "shuffleId": "RDAODs8vWIQKMflBG8QUQQaUrw",
        "radioId": "RDEMDs8vWIQKMflBG8QUQQaUrw",
        "browseId": "UCVm4YdI3hobkwsHTTOMVJKg",
        "thumbnails": [{"url": "https://lh3.googleusercontent.com/x", "width": 60, "height": 60}],
    },
    {
        "category": "Artists",
        "resultType": "artist",
        "artist": "ZZ Top",
        "shuffleId": "RDAOMMZUoWkd7ELYUXXPeLGHyg",
        "radioId": "RDEMMMZUoWkd7ELYUXXPeLGHyg",
        "browseId": "UC_Us2Zqt4ovGtdXKmws60mw",
        "thumbnails": [],
    },
    {
        "category": "Artists",
        "resultType": "artist",
        "artist": "Various Artists - AC/DC Tribute",
        "browseId": "UCZFIrMVWc-ViutUVQLqfMWA",
        "thumbnails": [],
    },
]


async def test_la_busqueda_de_artistas_traduce_la_respuesta_real() -> None:
    client = _FakeClient(search_result=_ARTIST_ROWS)
    provider = YouTubeMusicCatalogProvider(client)

    artists = await provider.search_artists("AC/DC", limit=3)

    assert [(a.browse_id, a.name) for a in artists] == [
        ("UCVm4YdI3hobkwsHTTOMVJKg", "AC/DC"),
        ("UC_Us2Zqt4ovGtdXKmws60mw", "ZZ Top"),
        ("UCZFIrMVWc-ViutUVQLqfMWA", "Various Artists - AC/DC Tribute"),
    ]
    assert client.calls == [("search", ("AC/DC", "artists", 3))]


@pytest.mark.parametrize(
    "browse_id",
    [
        None,
        "",
        42,
        "MPREb_9nqEki4ZDpp",  # prefijo de álbum
        "MPVm4YdI3hobkwsHTTOMVJKg",  # otro prefijo, longitud correcta
        "UC",
        "UCVm4YdI3hobkwsHTTOMVJK",  # 23: corto
        "UCVm4YdI3hobkwsHTTOMVJKgX",  # 25: largo
        "UCVm4YdI3hobkwsHTTOMVJK/",  # carácter fuera del alfabeto
        "UCVm4YdI3hobkwsHTTOMV\nKg",
        "ucVm4YdI3hobkwsHTTOMVJKg",  # prefijo en minúsculas
        pytest.param("UC" + "A" * 1_000_000, id="enorme"),
    ],
)
async def test_un_artista_sin_browse_id_valido_se_descarta(browse_id: Any) -> None:
    malo = {**_ARTIST_ROWS[0], "browseId": browse_id}
    provider = YouTubeMusicCatalogProvider(
        _FakeClient(search_result=[malo, _ARTIST_ROWS[1]])
    )

    artists = await provider.search_artists("x", limit=5)

    assert [a.name for a in artists] == ["ZZ Top"]


@pytest.mark.parametrize("name", [None, "", "   ", "\x00\x1b", 7, ["AC/DC"]])
async def test_un_artista_sin_nombre_se_descarta(name: Any) -> None:
    malo = {**_ARTIST_ROWS[0], "artist": name}
    provider = YouTubeMusicCatalogProvider(
        _FakeClient(search_result=[malo, _ARTIST_ROWS[1]])
    )

    artists = await provider.search_artists("x", limit=5)

    assert [a.name for a in artists] == ["ZZ Top"]


async def test_el_nombre_de_un_artista_se_limpia_y_se_acota() -> None:
    fila = {**_ARTIST_ROWS[0], "artist": "  AC\x1b[31m/DC\n" + "x" * 5_000}
    provider = YouTubeMusicCatalogProvider(_FakeClient(search_result=[fila]))

    (artist,) = await provider.search_artists("x", limit=5)

    assert len(artist.name) <= 500
    assert artist.name.startswith("AC[31m/DCxxx")
    assert "\x1b" not in artist.name and "\n" not in artist.name


async def test_la_busqueda_de_artistas_recorta_una_respuesta_enorme() -> None:
    filas = [dict(_ARTIST_ROWS[0]) for _ in range(5_000)]
    provider = YouTubeMusicCatalogProvider(_FakeClient(search_result=filas))

    artists = await provider.search_artists("x", limit=5)

    assert len(artists) == 100


async def test_la_busqueda_de_artistas_tolera_basura_dentro_de_la_lista() -> None:
    provider = YouTubeMusicCatalogProvider(
        _FakeClient(search_result=[None, "texto", 3, _ARTIST_ROWS[0]])
    )

    artists = await provider.search_artists("x", limit=5)

    assert [a.name for a in artists] == ["AC/DC"]


@pytest.mark.parametrize("respuesta", [{"no": "es una lista"}, "texto", 42])
async def test_la_busqueda_de_artistas_con_otra_forma_es_una_rotura(
    respuesta: Any,
) -> None:
    provider = YouTubeMusicCatalogProvider(_FakeClient(search_result=respuesta))

    with pytest.raises(UpstreamChanged):
        await provider.search_artists("x", limit=5)


async def test_la_busqueda_de_artistas_sin_respuesta_es_vacia() -> None:
    provider = YouTubeMusicCatalogProvider(_FakeClient(search_result=None))

    assert await provider.search_artists("x", limit=5) == ()


async def test_un_fallo_del_proveedor_en_artistas_no_parece_una_lista_vacia() -> None:
    provider = YouTubeMusicCatalogProvider(_FakeClient(raises=RuntimeError("boom")))

    with pytest.raises(UpstreamUnavailable):
        await provider.search_artists("x", limit=5)


# --- get_artist (M7 S20) ----------------------------------------------------

_AC_DC = "UCVm4YdI3hobkwsHTTOMVJKg"

#: `yt.get_artist(AC/DC)` con ytmusicapi 1.12.3, recortado (sin miniaturas, 2
#: canciones, 2 álbumes, 2 singles, 2 relacionados). Las filas de álbum llegan
#: con `artists` vacío y los singles sin el campo; `year` llega como texto.
_ARTIST_PAGE: dict[str, Any] = {
    "name": "AC/DC",
    "monthlyListeners": "36.7M",
    "songs": {
        "results": [
            {
                "videoId": "lhg9bYNLvOg",
                "title": "Thunderstruck",
                "artists": [{"name": "AC/DC", "id": _AC_DC}],
                "album": {"name": "The Razors Edge", "id": "MPREb_Dlj3PZaTijk"},
                "isAvailable": True,
                "isExplicit": False,
                "videoType": "MUSIC_VIDEO_TYPE_ATV",
            },
            {
                "videoId": "9vWNauaZAgg",
                "title": "Back In Black",
                "artists": [{"name": "AC/DC", "id": _AC_DC}],
                "album": {"name": "Back In Black", "id": "MPREb_epDHrawzNu7"},
                "isAvailable": True,
                "isExplicit": False,
                "videoType": "MUSIC_VIDEO_TYPE_ATV",
            },
        ]
    },
    "albums": {
        "results": [
            {"title": "Power Up", "artists": [], "browseId": "MPREb_ayypnd2M0Yv", "year": "2020"},
            {"title": "Rock or Bust", "artists": [{"name": "AC/DC", "id": _AC_DC}],
             "browseId": "MPREb_rockorbust1", "year": "x"},
        ]
    },
    "singles": {
        "results": [
            {"title": "Realize", "browseId": "MPREb_dIdasNmkwkk", "type": "Single", "year": "2020"},
            {"title": "'74 Jailbreak", "browseId": "MPREb_xAk0RBYDwsh", "type": "EP", "year": "1984"},
        ]
    },
    "related": {
        "results": [
            {"title": "Led Zeppelin", "browseId": "UCYtap7ujIPaxTS2iCDoMi3g", "subscribers": "45.3M"},
            {"title": "Twisted Sister", "browseId": "UC8-GQfF2Xod92t8kiUe2ajA", "subscribers": "3.05M"},
        ]
    },
}


async def test_get_artist_traduce_la_respuesta_real() -> None:
    client = _FakeClient(artist_result=_ARTIST_PAGE)
    page = await YouTubeMusicCatalogProvider(client).get_artist(_AC_DC)

    assert client.calls == [("get_artist", (_AC_DC,))]
    assert (page.browse_id, page.name, page.monthly_listeners) == (_AC_DC, "AC/DC", "36.7M")
    assert [(t.video_id, t.title, t.video_type) for t in page.top_tracks] == [
        ("lhg9bYNLvOg", "Thunderstruck", "MUSIC_VIDEO_TYPE_ATV"),
        ("9vWNauaZAgg", "Back In Black", "MUSIC_VIDEO_TYPE_ATV"),
    ]
    assert [(a.browse_id, a.title, a.artists, a.year) for a in page.albums] == [
        ("MPREb_ayypnd2M0Yv", "Power Up", ("AC/DC",), 2020),
        ("MPREb_rockorbust1", "Rock or Bust", ("AC/DC",), None),
    ]
    assert [(a.title, a.year) for a in page.singles] == [("Realize", 2020), ("'74 Jailbreak", 1984)]
    assert [(r.browse_id, r.name) for r in page.related] == [
        ("UCYtap7ujIPaxTS2iCDoMi3g", "Led Zeppelin"),
        ("UC8-GQfF2Xod92t8kiUe2ajA", "Twisted Sister"),
    ]


@pytest.mark.parametrize(
    "browse_id",
    [
        None,
        "",
        42,
        "MPREb_ayypnd2M0Yv",  # prefijo de álbum
        "UCVm4YdI3hobkwsHTTOMVJK",  # corto
        "UCVm4YdI3hobkwsHTTOMVJKgX",  # largo
        "UCVm4YdI3hobkwsHTTOMVJK/",
        "UCVm4YdI3hobkwsHTTOMVJKg\n",
        "ucVm4YdI3hobkwsHTTOMVJKg",
        pytest.param("UC" + "A" * 1_000_000, id="enorme"),
    ],
)
async def test_get_artist_con_browse_id_invalido_no_llega_al_proveedor(browse_id: Any) -> None:
    client = _FakeClient(artist_result=_ARTIST_PAGE)

    with pytest.raises(UpstreamChanged):
        await YouTubeMusicCatalogProvider(client).get_artist(browse_id)

    assert not client.calls


@pytest.mark.parametrize(
    "browse_id",
    [
        None,
        42,
        "UCVm4YdI3hobkwsHTTOMVJKg",  # prefijo de artista
        "MPREb_",  # sin cuerpo
        "MPREb_" + "A" * 33,  # sobre el tope
        "MPREb_x/y",
        "mpreb_x",
        "MPREb_x\n",
    ],
)
async def test_get_album_exige_el_prefijo_y_el_tope(browse_id: Any) -> None:
    client = _FakeClient(album_result={"title": "x", "tracks": []})

    with pytest.raises(UpstreamChanged):
        await YouTubeMusicCatalogProvider(client).get_album(browse_id)

    assert not client.calls


async def test_get_artist_descarta_filas_rotas_y_tolera_estantes_ausentes() -> None:
    pagina = {
        "name": "AC/DC",
        "monthlyListeners": 12,  # no es texto
        "songs": {"results": [{"title": "sin videoId"}, "no es objeto", _ARTIST_PAGE["songs"]["results"][0]]},
        "albums": {"results": [
            {"title": "sin id", "year": "2020"},
            {"title": "id de artista", "browseId": _AC_DC},
            {"title": "", "browseId": "MPREb_ayypnd2M0Yv"},
        ]},
        "singles": "roto",
        "related": {"results": [
            {"title": "id de álbum", "browseId": "MPREb_ayypnd2M0Yv"},
            {"title": "", "browseId": "UCYtap7ujIPaxTS2iCDoMi3g"},
        ]},
    }

    page = await YouTubeMusicCatalogProvider(_FakeClient(artist_result=pagina)).get_artist(_AC_DC)

    assert page.monthly_listeners is None
    assert [t.title for t in page.top_tracks] == ["Thunderstruck"]
    assert page.albums == () and page.singles == () and page.related == ()


@pytest.mark.parametrize("raw", [None, [], "texto", {}, {"name": "  "}, {"name": 7}])
async def test_get_artist_con_forma_rota_es_upstream_changed(raw: Any) -> None:
    with pytest.raises(UpstreamChanged):
        await YouTubeMusicCatalogProvider(_FakeClient(artist_result=raw)).get_artist(_AC_DC)


async def test_get_artist_acota_filas_y_texto() -> None:
    fila = dict(_ARTIST_PAGE["albums"]["results"][0])
    pagina = {
        "name": "A" * 5_000,
        "monthlyListeners": "9" * 5_000,
        "albums": {"results": [dict(fila) for _ in range(5_000)]},
    }

    page = await YouTubeMusicCatalogProvider(_FakeClient(artist_result=pagina)).get_artist(_AC_DC)

    assert len(page.albums) == 100
    assert len(page.name) <= 500 and len(page.monthly_listeners or "") <= 500


async def test_un_artista_inexistente_es_upstream_unavailable() -> None:
    """Medido con red real: ytmusicapi 1.12.3 lanza `KeyError` para un id válido inexistente."""
    cliente = _FakeClient(raises=KeyError("Unable to find 'contents' using path [...]"))

    with pytest.raises(UpstreamUnavailable):
        await YouTubeMusicCatalogProvider(cliente).get_artist(_AC_DC)


# --- El identificador no admite un salto de línea final ----------------------
# `^...$` con `re.match` acepta «id\n» porque `$` casa antes de un `\n` final;
# S20 ya lo corrigió para los browse_id con `fullmatch`.

_VIDEO_ID_CON_RESTO = [
    pytest.param(f"{_VIDEO}\n", id="salto-de-linea"),
    pytest.param(f"{_VIDEO}\r\n", id="crlf"),
    pytest.param(f"{_VIDEO} ", id="espacio"),
]


@pytest.mark.parametrize("video_id", _VIDEO_ID_CON_RESTO)
async def test_duration_of_rechaza_un_video_id_con_resto_final(video_id: str) -> None:
    client = _FakeClient()
    provider = YouTubeMusicCatalogProvider(client)

    assert await provider.duration_of(video_id) is None
    assert client.calls == [], "se mandó al proveedor un identificador mal formado"


@pytest.mark.parametrize("video_id", _VIDEO_ID_CON_RESTO)
async def test_el_traductor_nunca_deja_pasar_un_video_id_con_resto_final(
    video_id: str,
) -> None:
    client = _FakeClient(search_result=[_song_row(videoId=video_id), _song_row()])
    provider = YouTubeMusicCatalogProvider(client)

    candidates = await provider.search_tracks("x", limit=5)

    # `_text` quita los caracteres de control y el espacio de los bordes antes
    # de validar, así que aquí el resto final se normaliza y no llega a la regex:
    # lo que importa es que nunca salga un identificador con resto.
    assert [c.video_id for c in candidates if c.video_id.strip() != c.video_id] == []
    assert _VIDEO in [c.video_id for c in candidates]


# --- get_song_details (M7 S6) ------------------------------------------------


def _song_payload(**details: Any) -> dict[str, Any]:
    """La forma medida el 2026-10-14 con ytmusicapi 1.12.3 (Back in Black, audio oficial)."""
    video_details: dict[str, Any] = {
        "videoId": _VIDEO,
        "title": "Back In Black",
        "author": "AC/DC",
        "lengthSeconds": "255",
        "musicVideoType": "MUSIC_VIDEO_TYPE_ATV",
    }
    video_details.update(details)
    return {"videoDetails": video_details, "playabilityStatus": {"status": "OK"}}


async def test_get_song_details_traduce_la_respuesta_con_una_sola_llamada() -> None:
    client = _FakeClient(song_result=_song_payload())

    result = await YouTubeMusicCatalogProvider(client).get_song_details(_VIDEO)

    assert result.video_id == _VIDEO
    assert result.title == "Back In Black"
    assert result.author == "AC/DC"
    assert result.duration_s == 255
    assert result.video_type == "MUSIC_VIDEO_TYPE_ATV"
    assert result.playability_status == "OK"
    assert client.calls == [("get_song", (_VIDEO,))]
    assert all(name.startswith("melora-provider") for name in client.thread_names)


@pytest.mark.parametrize(
    ("length", "expected"),
    [("255", 255), ("abc", None), ("²", None), ("", None), (None, None), ("0", None)],
)
async def test_get_song_details_lengthseconds_texto_a_entero(
    length: Any, expected: int | None
) -> None:
    client = _FakeClient(song_result=_song_payload(lengthSeconds=length))

    result = await YouTubeMusicCatalogProvider(client).get_song_details(_VIDEO)

    assert result.duration_s == expected


_ARTIST_CHANNEL = "UC" + "a" * 22


async def test_get_song_details_atv_traduce_channel_id() -> None:
    client = _FakeClient(song_result=_song_payload(channelId=_ARTIST_CHANNEL))

    result = await YouTubeMusicCatalogProvider(client).get_song_details(_VIDEO)

    assert result.channel_id == _ARTIST_CHANNEL
    assert result.video_type == "MUSIC_VIDEO_TYPE_ATV"


async def test_get_song_details_sin_channel_id_es_none() -> None:
    client = _FakeClient(song_result=_song_payload())

    result = await YouTubeMusicCatalogProvider(client).get_song_details(_VIDEO)

    assert result.channel_id is None


@pytest.mark.parametrize(
    "channel_id",
    [
        pytest.param("", id="vacio"),
        pytest.param(42, id="no-texto"),
        pytest.param("UC" + "a" * 21, id="corto"),
        pytest.param("UC" + "a" * 23, id="largo"),
        pytest.param("XX" + "a" * 22, id="prefijo"),
        pytest.param("UC" + "a" * 21 + "/", id="caracter-invalido"),
    ],
)
async def test_get_song_details_channel_id_mal_formado_es_none(channel_id: Any) -> None:
    client = _FakeClient(song_result=_song_payload(channelId=channel_id))

    result = await YouTubeMusicCatalogProvider(client).get_song_details(_VIDEO)

    assert result.channel_id is None


async def test_get_song_details_omv_traduce_sin_filtrar_y_expone_el_tipo() -> None:
    # En OMV el canal es otro (ADR-0025): el adaptador no juzga, expone
    # `video_type` para que quien lo use aplique el filtro ATV.
    client = _FakeClient(
        song_result=_song_payload(
            channelId=_ARTIST_CHANNEL, musicVideoType="MUSIC_VIDEO_TYPE_OMV"
        )
    )

    result = await YouTubeMusicCatalogProvider(client).get_song_details(_VIDEO)

    assert result.video_type == "MUSIC_VIDEO_TYPE_OMV"
    assert result.channel_id == _ARTIST_CHANNEL


async def test_get_song_details_con_video_id_distinto_deja_channel_id_en_none() -> None:
    client = _FakeClient(
        song_result=_song_payload(videoId="bbbbbbbbbbb", channelId=_ARTIST_CHANNEL)
    )

    result = await YouTubeMusicCatalogProvider(client).get_song_details(_VIDEO)

    assert result.channel_id is None


async def test_get_song_details_campos_ausentes_son_none() -> None:
    client = _FakeClient(song_result={"videoDetails": {}})

    result = await YouTubeMusicCatalogProvider(client).get_song_details(_VIDEO)

    assert (result.title, result.author, result.duration_s) == (None, None, None)
    assert (result.video_type, result.playability_status) == (None, None)


@pytest.mark.parametrize(
    "video_id",
    [
        pytest.param(f"{_VIDEO}\n", id="salto-de-linea-final"),
        pytest.param(_VIDEO[:10], id="10-caracteres"),
        pytest.param(_VIDEO + "x", id="12-caracteres"),
        pytest.param("iKLU7z/xdYQ", id="barra"),
        pytest.param("", id="vacio"),
    ],
)
async def test_get_song_details_video_id_invalido_lanza_sin_llamar_al_cliente(
    video_id: str,
) -> None:
    client = _FakeClient(song_result=_song_payload())

    with pytest.raises(UpstreamChanged):
        await YouTubeMusicCatalogProvider(client).get_song_details(video_id)

    assert client.calls == []


async def test_get_song_details_video_desconocido_devuelve_el_estado_sin_datos() -> None:
    # Forma medida el 2026-10-15 con red real para ids inexistentes.
    client = _FakeClient(
        song_result={
            "playabilityStatus": {"status": "ERROR", "reason": "Video unavailable"}
        }
    )

    result = await YouTubeMusicCatalogProvider(client).get_song_details(_VIDEO)

    assert result.video_id == _VIDEO
    assert result.playability_status == "ERROR"
    assert (result.title, result.author, result.duration_s, result.video_type) == (
        None,
        None,
        None,
        None,
    )


def test_video_desconocido_se_rechaza_como_no_oficial_antes_que_por_datos_ausentes() -> None:
    details = SongDetails(
        video_id=_VIDEO,
        title=None,
        author=None,
        duration_s=None,
        video_type=None,
        playability_status="ERROR",
    )

    with pytest.raises(NotOfficialVideoError) as raised:
        plan_materialization(details)

    assert raised.value.code == "video_not_official"
    assert raised.value.http_status == 422


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        "x",
        {},
        {"videoDetails": None},
        {"videoDetails": "x"},
        {"videoDetails": []},
        {"playabilityStatus": {}},
        {"playabilityStatus": "ERROR"},
        {"videoDetails": "x", "playabilityStatus": {"status": "ERROR"}},
    ],
)
async def test_get_song_details_forma_rota_es_upstream_changed(payload: Any) -> None:
    client = _FakeClient(song_result=payload)

    with pytest.raises(UpstreamChanged):
        await YouTubeMusicCatalogProvider(client).get_song_details(_VIDEO)


async def test_get_song_details_fallo_del_cliente_es_upstream_unavailable() -> None:
    client = _FakeClient(raises=RuntimeError("boom"))

    with pytest.raises(UpstreamUnavailable):
        await YouTubeMusicCatalogProvider(client).get_song_details(_VIDEO)


async def test_get_song_details_acota_el_texto_a_500() -> None:
    huge = "a" * 1_000_000
    client = _FakeClient(
        song_result=_song_payload(title=huge, author=huge, musicVideoType=huge)
    )

    result = await YouTubeMusicCatalogProvider(client).get_song_details(_VIDEO)

    assert result.title is not None and len(result.title) == 500
    assert result.author is not None and len(result.author) == 500
    assert result.video_type is not None and len(result.video_type) == 500


async def test_get_song_details_quita_caracteres_de_control() -> None:
    client = _FakeClient(song_result=_song_payload(title="Back\n\x1b[31mInBlack\x00"))

    result = await YouTubeMusicCatalogProvider(client).get_song_details(_VIDEO)

    assert result.title == "Back[31mInBlack"


async def test_get_song_details_con_video_id_distinto_deja_titulo_y_autor_en_none() -> None:
    # El alta lo rechaza entonces con `video_details_incomplete`: los datos de
    # otro vídeo no se dan de alta bajo el id pedido.
    client = _FakeClient(song_result=_song_payload(videoId="bbbbbbbbbbb"))

    result = await YouTubeMusicCatalogProvider(client).get_song_details(_VIDEO)

    assert result.video_id == _VIDEO
    assert (result.title, result.author) == (None, None)
    with pytest.raises(IncompleteVideoDetailsError):
        plan_materialization(result)


async def test_get_song_details_sin_video_id_en_la_respuesta_se_acepta() -> None:
    payload = _song_payload()
    del payload["videoDetails"]["videoId"]
    client = _FakeClient(song_result=payload)

    result = await YouTubeMusicCatalogProvider(client).get_song_details(_VIDEO)

    assert result.title == "Back In Black"


@pytest.mark.parametrize(
    "payload",
    [
        {"playabilityStatus": {"status": "OK"}},
        {"videoDetails": None, "playabilityStatus": {"status": "OK"}},
    ],
)
async def test_get_song_details_ok_sin_video_details_es_upstream_changed(payload: Any) -> None:
    # Si el proveedor moviera `videoDetails` y siguiera diciendo OK, es una
    # rotura de integracion y no un video que rechazar.
    client = _FakeClient(song_result=payload)

    with pytest.raises(UpstreamChanged):
        await YouTubeMusicCatalogProvider(client).get_song_details(_VIDEO)


async def test_search_albums_descarta_las_filas_con_browse_id_que_no_pasa_el_patron() -> None:
    def row(browse_id: str) -> dict[str, Any]:
        return {"browseId": browse_id, "title": "Disco", "artists": [{"name": "Oasis"}]}

    client = _FakeClient(
        search_result=[row("MPREb_ok1"), row("../raro"), row("MPREb_"), row("OLAK5uy_x")]
    )

    albums = await YouTubeMusicCatalogProvider(client).search_albums("x", limit=20)

    assert [album.browse_id for album in albums] == ["MPREb_ok1"]


# --- get_first_artist_credit (M10 R1) ---------------------------------------


class _WatchClient:
    def __init__(self, payload: Any = None, raises: Exception | None = None) -> None:
        self._payload = payload
        self._raises = raises
        self.calls: list[dict[str, Any]] = []

    def get_watch_playlist(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self._raises is not None:
            raise self._raises
        return self._payload


_GAGA = "UC" + "g" * 22


def _watch_payload(**track: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "videoId": _VIDEO,
        "artists": [{"name": "Lady Gaga", "id": _GAGA}, {"name": "Bradley Cooper", "id": "UC" + "b" * 22}],
    }
    row.update(track)
    return {"tracks": [row]}


async def test_credito_devuelve_el_primer_artista_con_una_llamada() -> None:
    client = _WatchClient(_watch_payload())

    result = await YouTubeMusicCatalogProvider(client).get_first_artist_credit(_VIDEO)

    assert result == ArtistRef("Lady Gaga", _GAGA)
    assert client.calls == [{"videoId": _VIDEO, "limit": 1}]


@pytest.mark.parametrize(
    "payload",
    [
        {"tracks": []},
        {},
        _watch_payload(videoId="otroVideo01"),
        _watch_payload(artists=[]),
        _watch_payload(artists=[{"name": "Sin id", "id": None}]),
        _watch_payload(artists=[{"name": "Mal id", "id": "no-es-un-canal"}]),
    ],
)
async def test_credito_ausente_o_dudoso_es_none(payload: Any) -> None:
    result = await YouTubeMusicCatalogProvider(_WatchClient(payload)).get_first_artist_credit(
        _VIDEO
    )

    assert result is None


async def test_credito_forma_rota_es_upstream_changed() -> None:
    with pytest.raises(UpstreamChanged):
        await YouTubeMusicCatalogProvider(_WatchClient(["no", "un", "objeto"])).get_first_artist_credit(
            _VIDEO
        )


async def test_credito_fallo_del_cliente_es_provider_error_y_id_invalido_no_llama() -> None:
    with pytest.raises(UpstreamUnavailable):
        await YouTubeMusicCatalogProvider(
            _WatchClient(raises=RuntimeError("boom"))
        ).get_first_artist_credit(_VIDEO)
    client = _WatchClient(_watch_payload())
    with pytest.raises(UpstreamChanged):
        await YouTubeMusicCatalogProvider(client).get_first_artist_credit("corto")
    assert client.calls == []


# --- descripción del artista (M10 v2 S5) -------------------------------------


async def _description_of(raw: Any) -> str | None:
    pagina = {**_ARTIST_PAGE, "description": raw}
    page = await YouTubeMusicCatalogProvider(_FakeClient(artist_result=pagina)).get_artist(_AC_DC)
    return page.description


async def test_get_artist_lee_la_descripcion() -> None:
    assert await _description_of("Australian rock band.") == "Australian rock band."


async def test_get_artist_sin_descripcion_es_none() -> None:
    pagina = {k: v for k, v in _ARTIST_PAGE.items() if k != "description"}
    page = await YouTubeMusicCatalogProvider(_FakeClient(artist_result=pagina)).get_artist(_AC_DC)
    assert page.description is None


@pytest.mark.parametrize("raw", [7, ["a"], {"a": 1}, None, True])
async def test_la_descripcion_que_no_es_texto_es_none(raw: Any) -> None:
    assert await _description_of(raw) is None


@pytest.mark.parametrize("raw", ["", "   ", "\n\t \n", "\x00\x07"])
async def test_la_descripcion_en_blanco_es_none(raw: str) -> None:
    assert await _description_of(raw) is None


async def test_la_descripcion_colapsa_espacios_conserva_parrafos_y_quita_control() -> None:
    raw = "  Hola \t  mundo\x00 \r\n  \n\n\n\n Segundo   parrafo\x1b[31m.  "
    assert await _description_of(raw) == "Hola mundo\n\nSegundo parrafo[31m."


async def test_la_descripcion_no_interpreta_html_ni_markdown() -> None:
    raw = "<b>negrita</b> [enlace](http://x) **m**"
    assert await _description_of(raw) == raw


async def test_la_descripcion_larga_se_corta_en_palabra_con_elipsis() -> None:
    result = await _description_of("a " + "palabra " * 600)
    assert result is not None
    assert len(result) <= 2_000
    assert result.endswith("palabra…")


async def test_la_descripcion_sin_espacios_se_corta_duro_con_elipsis() -> None:
    result = await _description_of("x" * 5_000)
    assert result == "x" * 1_999 + "…"


async def test_la_descripcion_justo_en_el_tope_no_se_toca() -> None:
    assert await _description_of("x" * 2_000) == "x" * 2_000


# --- idioma de la página del artista (M10 v2 S6) -----------------------------


def _provider_with_language_clients(
    asked: list[str],
) -> tuple[YouTubeMusicCatalogProvider, _FakeClient, _FakeClient]:
    default = _FakeClient(artist_result=_ARTIST_PAGE, search_result=[])
    localized = _FakeClient(artist_result=_ARTIST_PAGE)

    def client_for_language(language: str) -> Any:
        asked.append(language)
        return localized

    provider = YouTubeMusicCatalogProvider(default, client_for_language=client_for_language)
    return provider, default, localized


async def test_get_artist_pide_el_cliente_del_idioma_y_el_resto_usa_el_de_siempre() -> None:
    asked: list[str] = []
    provider, default, localized = _provider_with_language_clients(asked)

    await provider.get_artist(_AC_DC, language="en")
    await provider.search_artists("ac dc", limit=3)

    assert asked == ["en"]
    assert [name for name, _ in localized.calls] == ["get_artist"]
    assert [name for name, _ in default.calls] == ["search"]


async def test_get_artist_sin_idioma_o_con_uno_no_permitido_pide_el_ingles() -> None:
    asked: list[str] = []
    provider, _, _ = _provider_with_language_clients(asked)

    await provider.get_artist(_AC_DC)
    await provider.get_artist(_AC_DC, language="es")

    assert asked == ["en", "en"]


async def test_la_factoria_crea_un_cliente_por_idioma_y_lo_reutiliza(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ytmusicapi

    from melora.providers import catalog as catalog_module
    from melora.providers.factory import build_catalog_provider

    built: list[str | None] = []

    class _Created:
        def __init__(self, *, language: str | None = None) -> None:
            built.append(language)

    monkeypatch.setattr(ytmusicapi, "YTMusic", _Created)
    monkeypatch.setattr(catalog_module, "SUPPORTED_LANGUAGES", frozenset({"en", "es"}))
    provider = build_catalog_provider()
    client_for_language = provider._client_for_language  # noqa: SLF001
    assert client_for_language is not None

    first = client_for_language("es")
    assert client_for_language("es") is first
    assert client_for_language("en") is provider._client  # noqa: SLF001
    assert client_for_language("fr") is provider._client  # noqa: SLF001
    assert built == [None, "es"]


@pytest.mark.parametrize(
    ("error", "is_not_found"),
    [
        (YTMusicServerError("Server returned HTTP 404: Not Found.\nnope"), True),
        (YTMusicServerError("Server returned HTTP 400: Bad Request.\nbad"), False),
        (YTMusicServerError("Server returned HTTP 500: Internal.\nboom"), False),
        (KeyError("Unable to find 'contents' using path"), False),
        (OSError("conexión perdida"), False),
    ],
    ids=["404", "400", "500", "keyerror", "red"],
)
async def test_solo_un_404_explicito_es_album_inexistente(
    error: Exception, is_not_found: bool
) -> None:
    provider = YouTubeMusicCatalogProvider(_FakeClient(raises=error))

    if is_not_found:
        assert await provider.get_album("MPREb_x") is None
    else:
        with pytest.raises(UpstreamUnavailable):
            await provider.get_album("MPREb_x")
