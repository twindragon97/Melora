"""El puerto `MusicCatalogProvider` y el modelo interno que cruza su frontera.

ADR-0002 §2.1. Este módulo define **qué ve Melora** de un proveedor de catálogo;
`youtube_music.py` traduce. La regla que da sentido a la separación: *ningún
tipo, campo crudo ni excepción del proveedor cruza esta frontera*.

Para M11 el puerto solo necesita tres capacidades, las que usan las etapas de
`matching-baseline.md` §3. Las demás de ADR-0002 §2.1 (`get_artist`,
discografía completa, referencias de artwork) llegan con M7 y M13: declararlas
ahora sería inventar un contrato sin consumidor, que es justo lo que ADR-0002 §1
pide no hacer.

**Artwork, cuando llegue:** solo referencias (URL y dimensiones), nunca bytes, y
el fetch lo hace el servidor desde la URL que devuelve el proveedor, jamás desde
una que mande el cliente (D-41). Downtify tiene ahí un SSRF documentado que
Melora no reproduce.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

#: Lista de permitidos de `videoType` (D-153): audio oficial y videoclip oficial.
#: Una sola, para la búsqueda y para la materialización (ADR-0020 §1.1).
ALLOWED_VIDEO_TYPES = frozenset({"MUSIC_VIDEO_TYPE_ATV", "MUSIC_VIDEO_TYPE_OMV"})
OFFICIAL_AUDIO_VIDEO_TYPE = "MUSIC_VIDEO_TYPE_ATV"
MUSIC_VIDEO_TYPE = "MUSIC_VIDEO_TYPE_OMV"

#: Idiomas en que se pide la página del artista (m10-v2-design §C.2). Sólo `en`
#: hoy: el parseo del adaptador sólo está medido en inglés. Añadir uno exige antes
#: la prueba de contrato del adaptador en ese idioma.
DEFAULT_LANGUAGE = "en"
SUPPORTED_LANGUAGES = frozenset({DEFAULT_LANGUAGE})


def resolve_language(requested: str | None) -> str:
    """El idioma pedido si está permitido; si no, el de por defecto."""
    return requested if requested in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE


class SearchKind(StrEnum):
    """Qué estante del proveedor se consulta (`matching-baseline.md` §3.2).

    No son tres búsquedas distintas: es la misma consulta contra estanterías
    distintas, y devuelven cosas distintas.

    - `TOP`: sin filtro. Es la **única** que incluye la tarjeta *Top result*, y
      el baseline la documenta como hallazgo empírico que merece conservarse:
      a veces resuelve pistas que el estante de canciones **omite por
      completo**.
    - `SONGS`: el estante de canciones. El caso normal.
    - `VIDEOS`: vídeos. Último recurso antes de la ruta de álbum, y sus
      candidatos degradan la banda (§13.2).
    """

    TOP = "top"
    SONGS = "songs"
    VIDEOS = "videos"


class GenreKey(StrEnum):
    """Los géneros cuya página se lee (D-151). Cerrado a propósito: el
    identificador que el proveedor espera para cada uno vive en el adaptador."""

    ROCK = "rock"
    METAL = "metal"
    CLASSICAL = "classical"


@dataclass(frozen=True, slots=True)
class ArtistRef:
    """Un artista tal y como lo nombra el proveedor. Sin identidad de Melora."""

    name: str
    #: El id del proveedor, cuando lo da. No es una identidad de Melora y no se
    #: usa para decidir nada en el matching: ADR-0001 fija que en v1 no hay
    #: identificador compartido entre fuentes y que todo es texto + duración.
    provider_id: str | None = None


@dataclass(frozen=True, slots=True)
class CandidateTrack:
    """Una grabación concreta que el proveedor ofrece como posible coincidencia.

    Es un **candidato**, no una identidad (D-84): nada de lo que hay aquí afirma
    todavía que esto *sea* la canción buscada.

    `duration_s` es `None` cuando el proveedor no la da, y eso **no es lo mismo
    que cero**. El baseline trata el 0 como un valor y lo puntúa
    (`matching-baseline.md` §6.1); §13.1 lo corrige: duración desconocida
    contribuye 0 y **nunca permite banda Alta**. Por eso el tipo distingue
    ausencia de valor.

    `available` sigue el mismo criterio: `None` significa que el proveedor no se
    pronunció, y solo un `False` explícito descarta.
    """

    video_id: str
    title: str
    artists: tuple[ArtistRef, ...] = ()
    album_title: str | None = None
    duration_s: int | None = None
    explicit: bool | None = None
    available: bool | None = None
    #: `MUSIC_VIDEO_TYPE_ATV` (audio oficial) frente a un videoclip. El baseline
    #: solo lo mira dentro de la ruta de álbum; §13.4 lo sube a componente del
    #: score en el camino principal.
    video_type: str | None = None
    track_number: int | None = None
    images: tuple["ImageRef", ...] = ()


@dataclass(frozen=True, slots=True)
class ImageRef:
    """Una imagen que el proveedor ofrece: URL y dimensiones, nunca bytes.

    Sólo se construye con URLs que el normalizador acepta (host permitido,
    https). `width`/`height` son `None` si el proveedor no los da.
    """

    url: str
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True, slots=True)
class AlbumRef:
    """Un álbum en los resultados de búsqueda, antes de pedir su contenido.

    `artists` es justo el dato que la etapa E del baseline **nunca mira**
    (D-108): acepta el álbum comparando solo el título, de modo que un homónimo
    de otro artista -- un tributo, una banda sonora, un disco de versiones --
    entra entero.

    Es una lista, igual que en las pistas, porque es lo que manda el proveedor.
    Antes era `artist`, una cadena, y el campo venía **siempre vacío**: la
    búsqueda de álbumes no devuelve ningún `artist` singular. Se guardan solo
    los nombres y no `ArtistRef` porque el id de proveedor de un artista de
    álbum no tiene ningún consumidor, y ADR-0001 fija que en el matching no
    decide nada.
    """

    browse_id: str
    title: str
    artists: tuple[str, ...] = ()
    year: int | None = None
    images: tuple[ImageRef, ...] = ()


@dataclass(frozen=True, slots=True)
class ExternalArtistRef:
    """Un artista en los resultados de búsqueda del proveedor (m7-search §3.1).

    Distinto de `ArtistRef`: aquel es un crédito dentro de una pista y su id no
    decide nada; este es un resultado de primera clase que el cliente abre por
    su `browse_id`, así que el identificador es obligatorio y validado.
    """

    browse_id: str
    name: str
    images: tuple[ImageRef, ...] = ()


@dataclass(frozen=True, slots=True)
class AlbumDetail:
    """Un álbum con su lista de pistas."""

    browse_id: str
    title: str
    artists: tuple[ArtistRef, ...] = ()
    year: int | None = None
    tracks: tuple[CandidateTrack, ...] = field(default=())
    # Lista "OLAK5uy_..." con las grabaciones de audio (ATV) del álbum
    # (ADR-0021 §1). `None` si el proveedor no la da o no tiene la forma.
    audio_playlist_id: str | None = None
    images: tuple[ImageRef, ...] = ()


@dataclass(frozen=True, slots=True)
class ArtistPage:
    """La página de un artista del proveedor (m7-search §3.1.1), sin artwork (Q8).

    `monthly_listeners` es texto del proveedor (`"36.7M"`), no un número: no se
    interpreta, solo se muestra (D-52). `None` cuando el proveedor no lo da.

    `description` es texto plano de terceros ya normalizado por el adaptador
    (m10-v2-design §C.1); `None` si no hay. No se escribe en los logs.
    """

    browse_id: str
    name: str
    monthly_listeners: str | None = None
    description: str | None = None
    top_tracks: tuple[CandidateTrack, ...] = ()
    albums: tuple[AlbumRef, ...] = ()
    singles: tuple[AlbumRef, ...] = ()
    related: tuple[ExternalArtistRef, ...] = ()
    images: tuple[ImageRef, ...] = ()


@dataclass(frozen=True, slots=True)
class SongDetails:
    """Lo que `get_song` dice de un vídeo (m7-search §3.2, S6).

    Es una traducción sin juicio: aquí no se decide si el vídeo se puede dar de
    alta (D-153), solo se dice qué es. Todo campo que el proveedor no da, o da
    con una forma que no se entiende, es `None`. `author` es una sola cadena,
    como la entrega el proveedor, no una lista de artistas. `channel_id` es el
    `videoDetails.channelId` solo si tiene forma de id de artista; que sea el
    artista seguido depende de `video_type` (solo ATV, ADR-0025) y lo juzga quien
    lo usa, no esta traduccion.
    """

    video_id: str
    title: str | None = None
    author: str | None = None
    duration_s: int | None = None
    video_type: str | None = None
    playability_status: str | None = None
    channel_id: str | None = None
    images: tuple["ImageRef", ...] = ()


class MusicCatalogProvider(Protocol):
    """Lo que el resolvedor necesita de un catálogo externo. Nada más.

    `Protocol` y no una clase base: el resolvedor depende de la forma, no de una
    jerarquía, y así una implementación falsa para pruebas no hereda de nada --
    lo que permite el banco de regresión sin red de `m11-matching.md` §6.

    **Todos los métodos pueden lanzar** `ProviderError` o sus subclases. Ninguno
    devuelve una lista vacía para decir «falló»: esa confusión es exactamente lo
    que la invariante 3 prohíbe.
    """

    async def search_tracks(
        self,
        query: str,
        *,
        limit: int,
        kind: SearchKind = SearchKind.SONGS,
    ) -> tuple[CandidateTrack, ...]:
        """Candidatos para una consulta de texto libre, de un estante concreto."""
        ...

    async def search_albums(self, query: str, *, limit: int) -> tuple[AlbumRef, ...]:
        """Álbumes para una consulta de texto libre."""
        ...

    async def search_artists(
        self, query: str, *, limit: int
    ) -> tuple[ExternalArtistRef, ...]:
        """Artistas para una consulta de texto libre."""
        ...

    async def duration_of(self, video_id: str) -> int | None:
        """La duración en segundos de una grabación, o `None` si no se sabe.

        **D-112.** El estante del *Top result* no devuelve duración **nunca**
        -- medido: 11 de 11 filas en tres consultas distintas --, mientras que
        los de canciones y vídeos la dan siempre. Un candidato que aparece solo
        ahí llega sin ella, y eso no es un detalle estético: «duración
        desconocida» es una degradación obligatoria de §13.2, así que ese
        candidato **nunca puede llegar a banda Alta** y pregunta siempre, aunque
        sea la grabación correcta. Y el filtro duro de duración tampoco puede
        rechazarlo, de modo que sobrevive a una comprobación que quizá debería
        tumbarlo.

        `None` es una respuesta legítima -- el proveedor no lo sabe --, y se
        distingue de un fallo porque un fallo **lanza**. Quien llama tiene que
        dejar el candidato como estaba en los dos casos: inventar una duración
        sería peor que no tenerla.
        """
        ...

    async def get_song_details(self, video_id: str) -> SongDetails:
        """Título, autor, duración, tipo y estado de reproducción de un vídeo.

        Una sola llamada al proveedor. Nunca devuelve `None`: un `video_id`
        mal formado, una respuesta sin `videoDetails` o un fallo **lanzan**
        `ProviderError`.
        """
        ...

    async def get_first_artist_credit(self, video_id: str) -> ArtistRef | None:
        """El primer artista acreditado de un vídeo, con su id de canal, o `None`.

        `get_song_details.author` junta a todos los colaboradores con « & »
        mientras que `channelId` es el del artista principal; este crédito es el
        único nombre que corresponde a ese canal. `None` si el proveedor no da
        un crédito con id de artista válido de ese mismo vídeo. Un fallo lanza.
        """
        ...

    async def get_album(self, browse_id: str) -> AlbumDetail | None:
        """El álbum y sus pistas, o `None` si el proveedor no lo conoce.

        `None` aquí sí es una respuesta legítima -- el álbum no existe --, y se
        distingue de un fallo porque un fallo **lanza**.
        """
        ...

    async def get_album_audio_tracks(
        self,
        playlist_id: str,
        *,
        expected_count: int,
        fallback_artists: tuple[ArtistRef, ...],
    ) -> tuple[CandidateTrack, ...]:
        """Las grabaciones de audio de un álbum, en orden (ADR-0021 §1).

        `playlist_id` es `AlbumDetail.audio_playlist_id`. Un fallo **lanza**.
        """
        ...

    async def get_genre_tracks(self, genre: GenreKey) -> tuple[CandidateTrack, ...]:
        """Las canciones (no las listas ni los vídeos) de la página de un género (D-151).

        Una página que no tiene la forma esperada lanza `UpstreamChanged`.
        """
        ...

    async def get_artist(
        self, browse_id: str, *, language: str = DEFAULT_LANGUAGE
    ) -> ArtistPage:
        """La página de un artista. Lanza `UpstreamChanged` si el id no es de artista.

        `language` es uno de `SUPPORTED_LANGUAGES` (ya resuelto con
        `resolve_language`); sólo esta llamada lo usa, el resto va en el idioma
        por defecto.

        Nunca devuelve `None`: un artista inexistente **lanza** (ytmusicapi
        1.12.3 lanza `KeyError`, que el adaptador reclasifica como
        `UpstreamUnavailable`; ver `YouTubeMusicCatalogProvider.get_artist`).
        """
        ...


#: Identificador de álbum de YouTube Music: lo comparten el adaptador, la frontera
#: HTTP y la validación de contextos de escucha (el dominio no importa el adaptador).
#: `0031_listen_external_album` repite este patrón en un CHECK: cambiarlos a la vez.
#: Medido con ytmusicapi 1.12.3 (cinco búsquedas de álbumes): `MPREb_` más 11
#: caracteres; el tope de 32 deja holgura sin admitir una cadena de megabytes.
ALBUM_BROWSE_ID_PATTERN = re.compile(r"^MPREb_[A-Za-z0-9_-]{1,32}$")


def is_album_browse_id(value: str) -> bool:
    return ALBUM_BROWSE_ID_PATTERN.fullmatch(value) is not None
