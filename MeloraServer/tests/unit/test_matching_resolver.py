"""El resolvedor: etapas, decisión y la etapa E endurecida.

Banco de regresión determinista (`matching-baseline.md` §15.2), sin red: el
proveedor es una lista en memoria. Eso lo permite la invariante 6 -- el
resolvedor no conoce YouTube Music --, y es la única forma honesta de fijar una
heurística sin corpus.
"""

from __future__ import annotations

import logging

import pytest

from melora.matching.models import (
    Band,
    DiscardReason,
    MatchTarget,
    Resolution,
    ResolutionState,
    Stage,
)
from melora.matching.resolver import resolve
from melora.matching.settings import MatchingSettings
from melora.providers.catalog import (
    AlbumDetail,
    AlbumRef,
    ArtistRef,
    CandidateTrack,
    SearchKind,
)
from melora.providers.errors import RateLimited, UpstreamUnavailable

pytestmark = pytest.mark.asyncio

_OFFICIAL = "MUSIC_VIDEO_TYPE_ATV"


class _FakeProvider:
    """Un catálogo en memoria. Cuenta llamadas, para poder afirmar sobre coste."""

    def __init__(
        self,
        *,
        tracks: tuple[CandidateTrack, ...] = (),
        by_kind: dict[SearchKind, tuple[CandidateTrack, ...]] | None = None,
        albums: tuple[AlbumRef, ...] = (),
        album_detail: AlbumDetail | None = None,
        raises: Exception | None = None,
        durations: dict[str, int | None] | None = None,
    ) -> None:
        self._tracks = tracks
        # Qué devuelve cada estante. Sin esto el doble no podía ejercitar la
        # fusión de etapas (§4.3), porque todo salía de la misma lista -- y por
        # eso la prueba que decía comprobarla no comprobaba nada (CR-8).
        self._by_kind = by_kind or {}
        self._albums = albums
        self._album_detail = album_detail
        self._raises = raises
        self.calls: list[str] = []
        #: D-112: lo que `duration_of` devuelve, por video, y a quien se le pidio.
        self.durations: dict[str, int | None] = dict(durations or {})
        self.duration_lookups: list[str] = []

    async def search_tracks(
        self,
        query: str,
        *,
        limit: int,
        kind: SearchKind = SearchKind.SONGS,
    ) -> tuple[CandidateTrack, ...]:
        self.calls.append(f"search_tracks[{kind.value}]")
        if self._raises:
            raise self._raises
        if self._by_kind:
            return self._by_kind.get(kind, ())[:limit]
        # Sin reparto por estante, el de canciones responde y los otros no: es
        # lo que hace un proveedor normal, y evita que una prueba cuente el
        # mismo candidato tres veces.
        return self._tracks[:limit] if kind is SearchKind.SONGS else ()

    async def duration_of(self, video_id: str) -> int | None:
        """D-112. Por defecto no la sabe, que es el caso del estante destacado.

        Se cuentan las llamadas porque lo que hay que poder afirmar de esto es
        el **coste**: una por candidato sin duracion, y solo despues de los
        filtros.
        """
        self.duration_lookups.append(video_id)
        return self.durations.get(video_id)

    async def search_albums(self, query: str, *, limit: int) -> tuple[AlbumRef, ...]:
        self.calls.append("search_albums")
        if self._raises:
            raise self._raises
        return self._albums[:limit]

    async def get_album(self, browse_id: str) -> AlbumDetail | None:
        self.calls.append("get_album")
        if self._raises:
            raise self._raises
        return self._album_detail


def _target(**overrides: object) -> MatchTarget:
    base: dict[str, object] = {
        "title": "Walk On Water",
        "artists": ("Eminem",),
        "album": "Revival",
        "duration_s": 303,
        "explicit": True,
    }
    base.update(overrides)
    return MatchTarget(**base)  # type: ignore[arg-type]


def _track(video_id: str = "aaaaaaaaaaa", **overrides: object) -> CandidateTrack:
    base: dict[str, object] = {
        "video_id": video_id,
        "title": "Walk On Water",
        "artists": (ArtistRef("Eminem"),),
        "album_title": "Revival",
        "duration_s": 303,
        "explicit": True,
        "video_type": _OFFICIAL,
    }
    base.update(overrides)
    return CandidateTrack(**base)  # type: ignore[arg-type]


# --- Los cinco finales -------------------------------------------------------


async def test_sin_titulo_no_hay_nada_que_buscar() -> None:
    resultado = await resolve(_target(title="   "), _FakeProvider())

    assert resultado.state is ResolutionState.INSUFFICIENT_METADATA


async def test_una_coincidencia_perfecta_se_resuelve_sola() -> None:
    resultado = await resolve(_target(), _FakeProvider(tracks=(_track(),)))

    assert resultado.state is ResolutionState.RESOLVED_AUTO
    assert resultado.chosen is not None
    assert resultado.chosen.band is Band.HIGH
    assert resultado.resolved_by_stage is Stage.SEARCH


async def test_sin_candidatos_que_pasen_no_hay_coincidencia() -> None:
    proveedor = _FakeProvider(tracks=(_track(title="Otra Cosa"),))

    resultado = await resolve(_target(album=None), proveedor)

    assert resultado.state is ResolutionState.NO_CANDIDATES


@pytest.mark.parametrize("fallo", [UpstreamUnavailable("caida"), RateLimited("429")])
async def test_un_fallo_del_proveedor_nunca_es_sin_candidatos(fallo: Exception) -> None:
    """**Invariante 3**, y la diferencia que Downtify no hace.

    Allí una caída de red y «esta canción no existe» acaban en el mismo estado
    de error. El producto hace cosas distintas con cada uno: uno se reintenta,
    el otro se pregunta. Confundirlos convierte una caída del proveedor en una
    biblioteca llena de canciones declaradas inexistentes.
    """
    resultado = await resolve(_target(), _FakeProvider(raises=fallo))

    assert resultado.state is ResolutionState.TRANSIENT_FAILURE
    assert resultado.state is not ResolutionState.NO_CANDIDATES
    assert resultado.failure_kind == type(fallo).__name__


async def test_el_fallo_no_arrastra_el_mensaje_del_proveedor() -> None:
    """Un mensaje de proveedor lleva la consulta, y la consulta lleva lo que el
    usuario está buscando. Se guarda el tipo, no el texto.
    """
    secreto = "eminem walk on water"
    resultado = await resolve(_target(), _FakeProvider(raises=UpstreamUnavailable(secreto)))

    assert resultado.failure_kind == "UpstreamUnavailable"
    assert secreto not in repr(resultado)


# --- La invariante 2 ---------------------------------------------------------


async def test_una_duda_razonable_se_pregunta_en_vez_de_decidirse() -> None:
    """Duración desconocida: score alto, pero nunca Alta (§13.1)."""
    proveedor = _FakeProvider(tracks=(_track(duration_s=None),))

    resultado = await resolve(_target(), proveedor)

    assert resultado.state is ResolutionState.NEEDS_CHOICE
    assert resultado.chosen is None, "invariante 2: no se elige fuera de banda Alta"
    assert resultado.alternatives, "pero hay que enseñar lo que se encontró"
    assert resultado.alternatives[0].degradations, "y decir por qué se pregunta"


async def test_el_modelo_impide_construir_una_eleccion_fuera_de_banda_alta() -> None:
    """La invariante no depende de que el resolvedor se porte bien.

    Si algún día otro camino construyera un resultado a mano, el tipo lo
    rechaza. Una invariante que solo vive en el código que la respeta no es una
    invariante.
    """
    from melora.matching.models import ScoreBreakdown, ScoredCandidate

    flojo = ScoredCandidate(
        candidate=_track(), breakdown=ScoreBreakdown(), band=Band.MEDIUM, stage=Stage.SEARCH
    )

    with pytest.raises(ValueError, match="banda Alta"):
        Resolution(state=ResolutionState.RESOLVED_AUTO, chosen=flojo)


async def test_un_directo_no_llega_a_competir_porque_el_filtro_de_titulo_lo_para() -> None:
    """El estudio y el directo nunca llegan a empatar: el directo cae antes.

    Esta prueba se llamaba «dos candidatos pegados se preguntan» y afirmaba lo
    contrario, explicándolo en el cuerpo. El nombre prometía una cosa y
    comprobaba otra.
    """
    proveedor = _FakeProvider(
        tracks=(
            _track("aaaaaaaaaaa"),
            _track("bbbbbbbbbbb", title="Walk On Water (Live)", duration_s=305),
        )
    )

    resultado = await resolve(_target(), proveedor)

    assert resultado.state is ResolutionState.RESOLVED_AUTO
    motivos = {d.reason for d in resultado.discarded}
    assert DiscardReason.TITLE_MISMATCH in motivos, "el directo cae por titulo"


async def test_la_guarda_del_segundo_candidato_es_una_segunda_linea_de_defensa() -> None:
    """Y conviene saberlo, porque de lejos parece código muerto.

    §13.2 pide no dar por buena una elección si hay un segundo candidato a menos
    de cinco puntos **con etiqueta sustantiva distinta**. Esa situación no se da
    hoy: el filtro duro de título (§5.3) ya rechaza cualquier candidato cuyas
    etiquetas sustantivas no coincidan con las del objetivo, así que todos los
    supervivientes llegan con las mismas.

    La guarda se queda igualmente: si algún día el filtro de título se relajara
    -- y §5.3 ya contempla no aplicarlo con metadatos degradados --, sería lo
    único que impediría elegir en silencio entre un estudio y un directo.

    Esto lo fija por si alguien «limpia» la guarda viéndola inalcanzable.
    """
    from melora.matching.scoring import hard_filter
    from melora.matching.text import parse_title

    objetivo = _target()
    for titulo in ["Walk On Water (Live)", "Walk On Water (Remix)", "Walk On Water (Demo)"]:
        candidato = _track(title=titulo)
        etiquetas_distintas = (
            parse_title(objetivo.title).substantive != parse_title(titulo).substantive
        )
        assert etiquetas_distintas, f"{titulo} deberia traer otra etiqueta"
        assert hard_filter(objetivo, candidato, MatchingSettings()) is not None, (
            f"{titulo} deberia caer antes de llegar a competir"
        )


# --- Lo que un log no puede llevar (M11-4) ----------------------------------


@pytest.mark.parametrize(
    "fallo",
    [
        UpstreamUnavailable("HTTPConnectionPool(host='music.youtube.com'): timeout"),
        RateLimited("429 Too Many Requests"),
        RuntimeError("algo raro con query=Eminem+Walk+On+Water dentro"),
    ],
)
async def test_lo_que_busca_el_usuario_no_llega_a_ningun_log(
    fallo: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    """**M11-4**: lo que alguien busca dice qué música le interesa.

    Es un dato personal, y acaba en una consulta que viaja a un tercero. La
    auditoría de seguridad lo dejó como hipótesis: el `raise ... from exc` de la
    frontera conserva el mensaje del proveedor en `__cause__`, y el manejador
    global de la app usa `logger.exception`, que registra la cadena entera.

    Comprobado después contra `ytmusicapi` instalado: la consulta viaja en el
    **cuerpo** de la petición, no en la URL, y un error de red de `requests`
    solo lleva host y ruta. Así que el vector concreto no se materializa.

    Esta prueba cierra la **clase**, no ese caso: afirma que ni el título, ni
    los artistas, ni la consulta construida aparecen en ningún registro de la
    ruta de matching, pase lo que pase aguas arriba. Si algún día alguien añade
    un `logger.info("buscando %s", query)` por comodidad, esto se entera.
    """
    objetivo = _target(title="Walk On Water", artists=("Eminem",))

    with caplog.at_level(logging.DEBUG):
        resultado = await resolve(objetivo, _FakeProvider(raises=fallo))

    registrado = caplog.text
    for secreto in ("Walk On Water", "Eminem", "walk+on+water"):
        assert secreto not in registrado, (
            f"{secreto!r} llego a un log de la ruta de matching"
        )
    # Y sigue habiendo rastro util: el tipo del fallo.
    assert resultado.failure_kind is not None


async def test_el_expediente_guarda_el_tipo_del_fallo_y_no_su_mensaje() -> None:
    """Lo mismo, en la base de datos: `failure_kind` es un nombre de clase.

    Un mensaje de proveedor arrastra la consulta; un nombre de clase no dice
    nada de nadie.
    """
    mensaje = "query=algo+muy+personal"
    resultado = await resolve(
        _target(), _FakeProvider(raises=UpstreamUnavailable(mensaje))
    )

    assert resultado.failure_kind == "UpstreamUnavailable"
    assert mensaje not in repr(resultado)


# --- Fusión de etapas (§4.3) -------------------------------------------------


async def test_gana_el_mejor_de_la_lista_y_no_el_primero() -> None:
    """Se llamaba «se fusionan los candidatos» y no fusionaba nada (CR-8).

    Los dos candidatos llegaban en **una sola** respuesta, así que nunca había
    dos etapas: lo que comprobaba es que el mejor de una lista gana, que es algo
    que el propio Downtify hace. La fusión de §4.3 está en §9.4 del plan como
    divergencia declarada, no implementada.
    """
    peor = _track("aaaaaaaaaaa", duration_s=290, video_type=None)
    mejor = _track("bbbbbbbbbbb", duration_s=303, video_type=_OFFICIAL)
    proveedor = _FakeProvider(tracks=(peor, mejor))

    resultado = await resolve(_target(), proveedor)

    assert resultado.chosen is not None
    assert resultado.chosen.candidate.video_id == "bbbbbbbbbbb", (
        "gano el primero de la lista en vez del mejor"
    )


async def test_el_desempate_es_determinista_y_no_el_orden_del_buscador() -> None:
    """§7.2: el baseline desempata por relevancia de YouTube Music, que es opaca
    y cambia. Su propio documento dice que por eso no es determinista entre
    ejecuciones.
    """
    video = _track("aaaaaaaaaaa", video_type="MUSIC_VIDEO_TYPE_OMV")
    audio = _track("bbbbbbbbbbb", video_type=_OFFICIAL)

    primero = await resolve(_target(), _FakeProvider(tracks=(video, audio)))
    segundo = await resolve(_target(), _FakeProvider(tracks=(audio, video)))

    assert primero.chosen is not None and segundo.chosen is not None
    assert primero.chosen.candidate.video_id == segundo.chosen.candidate.video_id


# --- Los descartados se conservan (§13.3.3, §5.2) ----------------------------


async def test_lo_descartado_se_guarda_con_su_motivo_y_no_se_tira() -> None:
    """§5.2 lo pide expresamente para las palabras negativas: un candidato
    bloqueado debe seguir disponible como opción manual, marcado con el motivo.
    Descartar en silencio es lo que hace Downtify y lo que D-33 invierte.
    """
    proveedor = _FakeProvider(
        tracks=(
            _track("aaaaaaaaaaa", title="Walk On Water (Karaoke)"),
            _track("bbbbbbbbbbb"),
        )
    )

    resultado = await resolve(_target(), proveedor)

    motivos = {d.reason for d in resultado.discarded}
    assert DiscardReason.NEGATIVE_KEYWORD in motivos
    assert any(d.detail == "karaoke" for d in resultado.discarded), "con su motivo"


async def test_el_lexico_negativo_es_condicional_y_no_destroza_un_instrumental() -> None:
    """§5.2: solo descarta si el término está en el candidato **y no** en el
    origen. Sin esa condicionalidad, pedir un álbum instrumental no devolvería
    nada.
    """
    proveedor = _FakeProvider(tracks=(_track(title="Walk On Water (Instrumental)"),))

    resultado = await resolve(_target(title="Walk On Water (Instrumental)"), proveedor)

    assert resultado.state is ResolutionState.RESOLVED_AUTO


# --- La etapa E, endurecida (D-108) ------------------------------------------


async def test_la_etapa_E_rechaza_un_album_homonimo_de_otro_artista() -> None:
    """**El agujero que D-108 cierra.**

    El baseline acepta el álbum comparando solo el título; el artista va en la
    consulta pero nunca se comprueba en el resultado. Un disco de versiones o un
    tributo con el mismo nombre entra entero, y **todas** sus pistas pasan a ser
    candidatas.
    """
    tributo = AlbumRef(browse_id="MPREb_t", title="Revival", artists=("Tribute Band",))
    proveedor = _FakeProvider(
        tracks=(),
        albums=(tributo,),
        album_detail=AlbumDetail(
            browse_id="MPREb_t",
            title="Revival",
            tracks=(_track(artists=(ArtistRef("Tribute Band"),)),),
        ),
    )

    resultado = await resolve(_target(), proveedor)

    assert resultado.state is ResolutionState.NO_CANDIDATES
    assert "get_album" not in proveedor.calls, (
        "ni siquiera deberia haber pedido el album del artista equivocado"
    )


async def test_la_etapa_E_acepta_el_album_del_artista_correcto() -> None:
    """La contraprueba: sin ella, lo de arriba se cumpliría rechazándolo todo."""
    bueno = AlbumRef(browse_id="MPREb_r", title="Revival", artists=("Eminem",))
    proveedor = _FakeProvider(
        tracks=(),
        albums=(bueno,),
        album_detail=AlbumDetail(browse_id="MPREb_r", title="Revival", tracks=(_track(),)),
    )

    resultado = await resolve(_target(), proveedor)

    assert resultado.state is ResolutionState.RESOLVED_AUTO
    assert resultado.resolved_by_stage is Stage.ALBUM_RESCUE


async def test_la_etapa_E_aplica_duracion_y_disponibilidad_a_sus_pistas() -> None:
    """Salto 2 de D-108: el baseline devuelve la primera cuyo título encaje."""
    bueno = AlbumRef(browse_id="MPREb_r", title="Revival", artists=("Eminem",))
    proveedor = _FakeProvider(
        tracks=(),
        albums=(bueno,),
        album_detail=AlbumDetail(
            browse_id="MPREb_r",
            title="Revival",
            tracks=(
                _track("aaaaaaaaaaa", duration_s=540),
                _track("bbbbbbbbbbb", available=False),
                _track("ccccccccccc"),
            ),
        ),
    )

    resultado = await resolve(_target(), proveedor)

    assert resultado.chosen is not None
    assert resultado.chosen.candidate.video_id == "ccccccccccc"
    motivos = {d.reason for d in resultado.discarded}
    assert DiscardReason.DURATION_OUT_OF_RANGE in motivos
    assert DiscardReason.UNAVAILABLE in motivos


async def test_la_etapa_E_es_el_ultimo_recurso_y_no_se_paga_si_no_hace_falta() -> None:
    """Cuesta dos llamadas más. Si la búsqueda normal resolvió, no se toca."""
    proveedor = _FakeProvider(tracks=(_track(),), albums=(AlbumRef("x", "Revival", ("Eminem",)),))

    await resolve(_target(), proveedor)

    assert "search_albums" not in proveedor.calls


async def test_el_modo_sin_verificacion_vuelve_al_comportamiento_del_baseline() -> None:
    """D-60: todo añadido debe poder apagarse para comparar.

    Con la verificación apagada, el álbum del tributo entra -- como en el
    baseline -- pero el candidato queda **degradado** por §13.2, así que se
    pregunta en vez de asociarse solo.
    """
    tributo = AlbumRef(browse_id="MPREb_t", title="Revival", artists=("Tribute Band",))
    proveedor = _FakeProvider(
        tracks=(),
        albums=(tributo,),
        album_detail=AlbumDetail(
            browse_id="MPREb_t", title="Revival", tracks=(_track(),)
        ),
    )

    resultado = await resolve(
        _target(), proveedor, MatchingSettings(verify_album_rescue=False)
    )

    assert resultado.state is ResolutionState.NEEDS_CHOICE
    assert resultado.alternatives[0].degradations


async def test_la_etapa_E_rechaza_un_album_del_que_no_sabe_el_artista() -> None:
    """La rama que se tragaba la etapa entera, ahora fijada a propósito.

    Rechazar es lo correcto -- sin artista no se puede distinguir el álbum del
    objetivo de un homónimo --, pero durante todo M11 **todos** los álbumes
    llegaban aquí: el adaptador leía un campo que el proveedor no manda, así que
    la lista venía siempre vacía y la etapa E no aceptaba ninguno. Ninguna
    prueba lo vio porque todas construyen `AlbumRef` con el artista ya puesto, y
    la de la traducción pasaba en verde con una fila inventada.

    Lo encontró el owner preguntando si las búsquedas estaban bien hechas.
    """
    sin_artista = AlbumRef(browse_id="MPREb_s", title="Revival")
    proveedor = _FakeProvider(
        tracks=(),
        albums=(sin_artista,),
        album_detail=AlbumDetail(
            browse_id="MPREb_s", title="Revival", tracks=(_track(),)
        ),
    )

    resultado = await resolve(_target(), proveedor)

    assert resultado.state is ResolutionState.NO_CANDIDATES
    assert "get_album" not in proveedor.calls


# --- El modo baseline (§13) --------------------------------------------------


async def test_el_modo_baseline_apaga_los_anadidos_para_poder_comparar() -> None:
    """Sin esta marcha atrás, el día que haya corpus no habría con qué comparar,
    y la regla de D-60 -- no cambiar el comportamiento base sin datos -- se
    quedaría sin forma de comprobarse.
    """
    nueve_minutos = _track(duration_s=540)
    objetivo = _target()

    con_melora = await resolve(objetivo, _FakeProvider(tracks=(nueve_minutos,)))
    con_baseline = await resolve(
        objetivo, _FakeProvider(tracks=(nueve_minutos,)), MatchingSettings(baseline_mode=True)
    )

    assert con_melora.state is ResolutionState.NO_CANDIDATES, "Melora descarta por duración"
    assert con_baseline.state is ResolutionState.RESOLVED_AUTO, (
        "el baseline no tiene umbral de duracion: lo acepta"
    )


async def test_una_duracion_desconocida_contribuye_cero_y_no_una_puntuacion_media() -> None:
    """§13.1 corrige aquí al baseline, que da 5 puntos cuando el dato falta (§6.1).

    Parece un matiz y no lo es: con 5 puntos, un candidato sin duración compite
    casi igual que uno que la tiene y encaja. La degradación de banda lo salva
    hoy, pero esa es **otra** defensa; si mañana alguien ajustara los cortes de
    banda, esta puntuación decidiría sola. Por eso se fija aquí y no solo a
    través de la banda resultante -- que fue como se me quedó sin cubrir, y lo
    encontró la prueba de mutación.
    """
    from melora.matching.scoring import score

    desglose = score(_target(), _track(duration_s=None), MatchingSettings())

    assert desglose.duration == 0


# --- Estados que no significan nada (CR-12) ---------------------------------


def test_un_resuelto_sin_elegido_no_se_puede_construir() -> None:
    """El peligroso de los cuatro.

    `store.save` lo escribiría como un expediente `resolved_auto` **sin ninguna
    fila de candidato**, y la invariante 4 -- «reproducible a partir de lo
    guardado» -- se quedaría sin nada que reproducir.
    """
    with pytest.raises(ValueError, match="sin candidato elegido"):
        Resolution(state=ResolutionState.RESOLVED_AUTO)


def test_un_needs_choice_sin_alternativas_no_se_puede_construir() -> None:
    """Si no hay nada que enseñar, el estado es `no_candidates`, no «elige»."""
    with pytest.raises(ValueError, match="nada que elegir"):
        Resolution(state=ResolutionState.NEEDS_CHOICE)


def test_un_tipo_de_fallo_fuera_de_un_fallo_no_se_puede_construir() -> None:
    """La base lo prohíbe desde `0011`; el modelo no lo hacía.

    Que las dos capas digan lo mismo importa: la base solo se entera al
    escribir, y para entonces la transacción ya lleva trabajo hecho.
    """
    with pytest.raises(ValueError, match="fallo transitorio"):
        Resolution(
            state=ResolutionState.NO_CANDIDATES, failure_kind="UpstreamUnavailable"
        )


# --- Las etapas de búsqueda (§3.2, §4.3) ------------------------------------


async def test_se_consultan_las_dos_estanterias_y_se_fusionan() -> None:
    """**CR-3**: esto estaba escrito en el docstring antes de ser verdad.

    El baseline para en la etapa A y **nunca mira B**, con la consecuencia que él
    mismo documenta (§3.2): puede ganar un candidato peor que uno que existía y
    no se llegó a ver. `_gather` hacía exactamente eso -- `if not seen` -- y sus
    dos llamadas eran el mismo estante con distinto límite.

    Aquí el mejor candidato está **solo** en el estante de canciones, y el peor
    en el *Top result*. Si se cortocircuitara en A, ganaría el peor.
    """
    peor = _track("aaaaaaaaaaa", duration_s=295, video_type=None)
    mejor = _track("bbbbbbbbbbb", duration_s=303, video_type=_OFFICIAL)
    proveedor = _FakeProvider(
        by_kind={SearchKind.TOP: (peor,), SearchKind.SONGS: (mejor,)}
    )

    resultado = await resolve(_target(), proveedor)

    assert "search_tracks[top]" in proveedor.calls
    assert "search_tracks[songs]" in proveedor.calls, "nunca se miro el estante de canciones"
    assert resultado.chosen is not None
    assert resultado.chosen.candidate.video_id == "bbbbbbbbbbb"


async def test_la_etapa_A_es_sin_filtro_porque_es_la_unica_con_top_result() -> None:
    """§3.2: el baseline lo documenta como hallazgo empírico.

    La búsqueda sin filtro es la única que incluye la tarjeta *Top result*, y a
    veces resuelve pistas que el estante de canciones **omite por completo**.
    Aquí solo responde ese estante.
    """
    proveedor = _FakeProvider(by_kind={SearchKind.TOP: (_track(),)})

    resultado = await resolve(_target(album=None), proveedor)

    assert resultado.state is ResolutionState.RESOLVED_AUTO


async def test_el_estante_de_videos_solo_se_consulta_si_el_de_canciones_vino_vacio() -> None:
    """§3.2: la condición es «no devolvió nada», no «nada que pasara los filtros».

    La diferencia importa: un estante que devuelve diez candidatos y los diez
    fallan los filtros **no** dispara la etapa C en el baseline.
    """
    rechazable = _track("ccccccccccc", title="Otra Cosa Distinta")
    con_canciones = _FakeProvider(by_kind={SearchKind.SONGS: (rechazable,)})
    sin_canciones = _FakeProvider(by_kind={SearchKind.VIDEOS: (_track(),)})

    await resolve(_target(album=None), con_canciones)
    resultado = await resolve(_target(album=None), sin_canciones)

    assert "search_tracks[videos]" not in con_canciones.calls, (
        "el estante de canciones devolvio filas: la etapa C no toca"
    )
    assert "search_tracks[videos]" in sin_canciones.calls
    assert resultado.chosen is not None
    assert resultado.chosen.stage is Stage.VIDEO_SEARCH


async def test_un_video_no_se_asocia_solo_por_mucho_que_encaje() -> None:
    """§13.2, degradación obligatoria.

    El candidato encaja en **todo** -- título, artista, álbum, duración,
    explicit -- y aun así se pregunta, porque no es el audio oficial. Es el
    único caso en que la degradación no viene de un desacuerdo: viene de qué es
    la grabación.
    """
    proveedor = _FakeProvider(
        by_kind={SearchKind.VIDEOS: (_track(video_type="MUSIC_VIDEO_TYPE_UGC"),)}
    )

    resultado = await resolve(_target(album=None), proveedor)

    assert resultado.state is ResolutionState.NEEDS_CHOICE
    assert any(
        "not_official_audio" in d for d in resultado.alternatives[0].degradations
    )


async def test_el_mismo_video_degrada_igual_por_cualquier_estante() -> None:
    """**Hallazgo S1**, y lo abrió mi propia corrección de CR-3.

    Añadir el estante sin filtro fue lo correcto -- es el único con la tarjeta
    *Top result* --, pero ese estante devuelve vídeos mezclados con canciones, y
    la degradación de §13.2 miraba **el estante que trajo el candidato** en vez
    de **qué era el candidato**. Así que la misma subida no oficial se degradaba
    por el estante de vídeos y se asociaba **sola, en banda Alta**, por el
    estante sin filtro.

    Sin configurar nada y sin comprometer nada: bastaba con que YouTube Music lo
    pusiera arriba, que es lo normal para cualquier tema con videoclip. Y la
    pool de audio es compartida (D-03).

    Medido antes de la corrección:

        el MISMO video por el estante videos -> needs_choice  banda medium
        el MISMO video por el estante top    -> resolved_auto  banda high
    """
    subida = _track(video_type="MUSIC_VIDEO_TYPE_UGC")

    por_videos = await resolve(
        _target(album=None), _FakeProvider(by_kind={SearchKind.VIDEOS: (subida,)})
    )
    por_top = await resolve(
        _target(album=None), _FakeProvider(by_kind={SearchKind.TOP: (subida,)})
    )

    assert por_top.state is por_videos.state is ResolutionState.NEEDS_CHOICE
    assert por_top.alternatives[0].band is por_videos.alternatives[0].band
    assert por_top.alternatives[0].band is not Band.HIGH
    assert (
        por_top.alternatives[0].degradations == por_videos.alternatives[0].degradations
    ), "la etapa no puede cambiar la explicación: el candidato es el mismo"


async def test_un_videoclip_oficial_tampoco_es_el_audio_oficial() -> None:
    """No solo las subidas de terceros: el videoclip del propio artista es otra
    grabación -- suele llevar intro, outro o diálogo -- y la pool guarda **una**
    por identidad canónica (ADR-0001). Si se asocia solo, todos los usuarios del
    servidor se quedan con la versión del vídeo.
    """
    proveedor = _FakeProvider(
        by_kind={SearchKind.TOP: (_track(video_type="MUSIC_VIDEO_TYPE_OMV"),)}
    )

    resultado = await resolve(_target(album=None), proveedor)

    assert resultado.state is ResolutionState.NEEDS_CHOICE


async def test_un_candidato_sin_tipo_declarado_no_se_degrada_por_eso() -> None:
    """Control negativo. `video_type` es opcional en el contrato del proveedor
    (`catalog.py`), y un `None` no es «es un vídeo»: es «no lo dijo». Degradarlo
    ahí convertiría la degradación en universal y dejaría de significar nada.
    """
    proveedor = _FakeProvider(by_kind={SearchKind.SONGS: (_track(video_type=None),)})

    resultado = await resolve(_target(), proveedor)

    assert resultado.chosen is not None
    assert not any(
        "audio oficial" in d for d in resultado.chosen.degradations
    ), resultado.chosen.degradations


async def test_la_fila_pobre_de_un_estante_se_completa_con_la_rica_del_otro() -> None:
    """**Hallazgo S5**, medido contra YouTube Music real.

    El estante `top` devuelve los mismos `video_id` **sin duración y sin
    álbum**:

        top:   BSTsnWoslP4  dur=None  album=None
        songs: BSTsnWoslP4  dur=355   album='A Night At The Opera'

    La etapa A corre primero y la deduplicación se quedaba con la primera
    aparición, así que el candidato canónico era el empobrecido: la duración
    puntuaba 0 y degradaba la banda. Medido: «Bohemian Rhapsody» dejó de
    resolver sola y pasó a preguntar con 75, por una regresión que introduje
    arreglando CR-3.

    La batería no podía verlo porque este doble devolvía filas completas en
    todos los estantes. Ahora imita al proveedor de verdad.
    """
    pobre = _track(duration_s=None, album_title=None, explicit=None)
    rica = _track()
    proveedor = _FakeProvider(
        by_kind={SearchKind.TOP: (pobre,), SearchKind.SONGS: (rica,)}
    )

    resultado = await resolve(_target(), proveedor)

    assert resultado.state is ResolutionState.RESOLVED_AUTO, resultado.state
    elegido = resultado.chosen
    assert elegido is not None
    assert elegido.band is Band.HIGH
    assert elegido.candidate.duration_s == 303, "no se completó la duración"
    assert elegido.candidate.album_title == "Revival", "no se completó el álbum"
    assert not elegido.degradations, elegido.degradations


async def test_la_fusion_vuelve_a_pasar_los_filtros_duros() -> None:
    """Completar sin re-filtrar sería cambiar un fallo de precisión por un
    agujero.

    La fila del estante `top` no trae duración, así que pasa el filtro de §13.1
    **por vacuidad**. Cuando el estante de canciones trae los 600 s reales, el
    candidato tiene que caer: es otra grabación, y la pool de audio es
    compartida (D-03).
    """
    pobre = _track(duration_s=None)
    larga = _track(duration_s=600)
    proveedor = _FakeProvider(
        by_kind={SearchKind.TOP: (pobre,), SearchKind.SONGS: (larga,)}
    )

    resultado = await resolve(_target(), proveedor)

    assert resultado.state is ResolutionState.NO_CANDIDATES
    assert [d.reason for d in resultado.discarded] == [
        DiscardReason.DURATION_OUT_OF_RANGE
    ]


async def test_un_descartado_que_mejora_en_otro_estante_deja_de_estar_descartado() -> None:
    """La misma regla por el otro lado, y en el orden contrario.

    La etapa A trae la grabación con una duración que la descarta; la B trae la
    misma con la buena. El veredicto se decide **sobre la fila final**, no sobre
    la aparición que llegó antes, así que el candidato se recupera. Con el
    veredicto congelado en la primera absorción, el orden de los estantes
    decidía el resultado.
    """
    proveedor = _FakeProvider(
        by_kind={
            SearchKind.TOP: (_track(duration_s=600),),
            SearchKind.SONGS: (_track(duration_s=600),),
        }
    )
    descartado = await resolve(_target(), proveedor)
    assert descartado.state is ResolutionState.NO_CANDIDATES, "preparacion del caso"

    # Y ahora la fila pobre primero, que es el orden real del proveedor.
    recuperado = await resolve(
        _target(),
        _FakeProvider(
            by_kind={
                SearchKind.TOP: (_track(duration_s=None, album_title=None),),
                SearchKind.SONGS: (_track(),),
            }
        ),
    )

    assert recuperado.state is ResolutionState.RESOLVED_AUTO
    assert not recuperado.discarded, "quedo un descarte de una fila superada"


async def test_la_fusion_no_reescribe_lo_que_la_primera_aparicion_ya_dijo() -> None:
    """Rellena ausencias, no corrige valores.

    Si un estante posterior pudiera sobrescribir, el resultado dependería del
    orden de las etapas -- que es exactamente lo que §7.2 señala como el
    problema del baseline, y lo que `_sort_key` existe para quitar.
    """
    proveedor = _FakeProvider(
        by_kind={
            SearchKind.TOP: (_track(duration_s=303, album_title="Revival"),),
            SearchKind.SONGS: (_track(duration_s=305, album_title="Otro Disco"),),
        }
    )

    resultado = await resolve(_target(), proveedor)

    assert resultado.chosen is not None
    assert resultado.chosen.candidate.duration_s == 303
    assert resultado.chosen.candidate.album_title == "Revival"


async def test_un_no_disponible_declarado_despues_si_cuenta() -> None:
    """La excepción de la regla anterior, y es segura en un solo sentido.

    `available=None` significa «el proveedor no se pronunció» (D-108), así que un
    `False` explícito de otro estante no está corrigiendo un valor: está
    rellenando una ausencia. Y solo puede descartar candidatos, nunca colar uno.
    """
    proveedor = _FakeProvider(
        by_kind={
            SearchKind.TOP: (_track(available=None),),
            SearchKind.SONGS: (_track(available=False),),
        }
    )

    resultado = await resolve(_target(), proveedor)

    assert resultado.state is ResolutionState.NO_CANDIDATES
    assert [d.reason for d in resultado.discarded] == [DiscardReason.UNAVAILABLE]


def test_la_fusion_cubre_todos_los_campos_opcionales_del_candidato() -> None:
    """Que añadir un campo al contrato del proveedor no lo deje sin fusionar.

    `_OPTIONAL_FIELDS` es una lista escrita a mano, y lo es a propósito: es
    explícita y se lee. El precio es que un campo nuevo en `CandidateTrack`
    no entraría solo, y el síntoma sería el de S5 otra vez -- la copia pobre
    gana en ese campo -- sin nada que lo delate. Esto es lo que lo delata.
    """
    import dataclasses

    from melora.matching.resolver import _OPTIONAL_FIELDS

    opcionales = {
        campo.name
        for campo in dataclasses.fields(CandidateTrack)
        if campo.default is None
    }

    assert opcionales == set(_OPTIONAL_FIELDS), (
        "hay campos que el proveedor puede omitir y la fusion no rellena: "
        f"{sorted(opcionales - set(_OPTIONAL_FIELDS))}"
    )


async def test_los_descartados_no_se_repiten_entre_etapas() -> None:
    """**CR-13**: las mismas filas volvían en varias etapas y se añadían otra vez.

    Medido: 7 candidatos malos producían 12 entradas descartadas. `store.save`
    deduplicaba al escribir, así que la base quedaba bien -- pero el expediente
    que M12 va a enseñar llevaba repetidos, y los contadores de §15.5 contarían
    doble.
    """
    malos = tuple(
        _track(f"id{i:09d}", title="Nada Que Ver") for i in range(4)
    )
    proveedor = _FakeProvider(
        by_kind={SearchKind.TOP: malos, SearchKind.SONGS: malos}
    )

    resultado = await resolve(_target(album=None), proveedor)

    videos = [d.candidate.video_id for d in resultado.discarded]
    assert len(videos) == len(set(videos)), f"descartados repetidos: {videos}"
    assert len(videos) == 4


# --- La invariante 1: nunca sin título Y artista ----------------------------


async def test_sin_artistas_en_el_objetivo_no_se_asocia_solo() -> None:
    """**CR-1**, confirmado ejecutando por la revisión.

    El filtro duro de artista se satisface por vacuidad cuando el objetivo no
    trae artistas (§5.4, del baseline, y se conserva). Lo que faltaba era la otra
    mitad: §13.2 exige degradar precisamente los casos **sin verificación de
    artista**, y nada lo hacía.

    Medido antes del arreglo: un objetivo sin artistas asociaba **solo**, en
    banda Alta, score 80 y cero degradaciones, una grabación acreditada a
    «Karaoke Allstars Tribute Group». Y 80 es exactamente `high_min`: la
    aritmética caía justo en el umbral, no cerca.
    """
    karaoke = _track(artists=(ArtistRef("Karaoke Allstars Tribute Group"),))
    objetivo = _target(artists=())

    resultado = await resolve(objetivo, _FakeProvider(tracks=(karaoke,)))

    assert resultado.state is ResolutionState.NEEDS_CHOICE
    assert resultado.chosen is None
    assert "artist_unverified" in resultado.alternatives[0].degradations


async def test_un_candidato_sin_solape_de_artista_cae_en_el_filtro_duro() -> None:
    """**CR-6**: la mitad «artista» de la invariante 1 no tenía prueba directa.

    `grep` sobre las pruebas no encontraba ni una aparición de
    `ARTIST_MISMATCH`: estaba cubierta de refilón por las de `artist_set`, que
    no ejercitan `hard_filter`. Si alguien borrara las dos líneas del filtro, la
    batería seguía verde.
    """
    otro = _track(artists=(ArtistRef("Otro Artista Distinto"),))

    resultado = await resolve(_target(album=None), _FakeProvider(tracks=(otro,)))

    assert resultado.state is ResolutionState.NO_CANDIDATES
    assert {d.reason for d in resultado.discarded} == {DiscardReason.ARTIST_MISMATCH}


async def test_un_candidato_sin_video_se_descarta() -> None:
    """**CR-6**, la otra mitad: `NO_VIDEO_ID` tampoco aparecía en ninguna prueba."""
    sin_video = _track(video_id="")

    resultado = await resolve(_target(album=None), _FakeProvider(tracks=(sin_video,)))

    assert resultado.state is ResolutionState.NO_CANDIDATES
    assert {d.reason for d in resultado.discarded} == {DiscardReason.NO_VIDEO_ID}


async def test_la_etapa_E_sin_artistas_que_comparar_no_resuelve_sola() -> None:
    """**CR-2**: D-108 se desactivaba solo, y sin dejar rastro.

    `_pick_album` verificaba el artista solo `if verify_album_rescue and
    target_artists`. Con un objetivo sin artistas no hay contra qué comparar, así
    que el álbum se aceptaba **por título solo** -- el agujero exacto que D-108
    cierra -- y la degradación no se añadía, porque miraba la *bandera* en vez de
    si la verificación había ocurrido.

    Medido: un álbum de tributo homónimo resolvía solo, en banda Alta, por la vía
    que D-108 declaraba endurecida.
    """
    tributo = AlbumRef(browse_id="MPREb_t", title="Revival", artists=("Tribute Band",))
    proveedor = _FakeProvider(
        tracks=(),
        albums=(tributo,),
        album_detail=AlbumDetail(
            browse_id="MPREb_t",
            title="Revival",
            tracks=(_track(artists=(ArtistRef("Tribute Band"),)),),
        ),
    )

    resultado = await resolve(_target(artists=()), proveedor)

    assert resultado.state is ResolutionState.NEEDS_CHOICE
    assert resultado.chosen is None
    degradaciones = resultado.alternatives[0].degradations
    assert "album_rescue_unverified" in degradaciones


# --- CR-7: la prueba de la invariante 4 no comprobaba el total --------------


# --- Explicabilidad (invariante 4) -------------------------------------------


async def test_la_decision_lleva_su_desglose_y_se_puede_reproducir() -> None:
    """Invariante 4: toda decisión automática debe ser reproducible a partir de
    lo guardado. Sin el desglose, «Needs your pick» y la corrección
    administrativa son inútiles: no se puede decir *por qué*.
    """
    resultado = await resolve(_target(), _FakeProvider(tracks=(_track(),)))

    assert resultado.chosen is not None
    desglose = resultado.chosen.breakdown.as_dict()

    # Componente a componente, no «la suma es mayor o igual que el total»
    # (hallazgo CR-7). Aquella desigualdad se cumplía con el cálculo del total
    # completamente roto: la suma real es 105 y el recorte la deja en 100, así
    # que cualquier total ≤ 105 la satisfacía. Y comparar `desglose["total"]`
    # con `chosen.score` era una tautología: son la misma propiedad.
    assert desglose == {
        "title_core": 30,
        "artists": 25,
        "duration": 25,
        "album": 10,
        "version_tags": 10,
        "explicitness": 0,
        "video_type": 5,
        "total": 100,
    }
    partes = sum(
        desglose[k]
        for k in ("title_core", "artists", "duration", "album", "version_tags",
                  "explicitness", "video_type")
    )
    assert desglose["total"] == min(100, partes), "el total sale de las partes"


# --- D-112: la duracion que el estante destacado nunca da -------------------


async def test_una_duracion_que_falta_se_pide_y_cambia_la_decision() -> None:
    """**D-112**, y lo que esta en juego no es el dato: es la banda.

    El estante del *Top result* no devuelve duracion nunca -- medido, 11 de 11
    filas en tres consultas --, y sin ella «duracion desconocida» degrada
    siempre: ese candidato **jamas** llega a banda Alta y pregunta aunque sea la
    grabacion correcta. `Clandestino`, la unica de las 30 medidas que seguia
    preguntando, era exactamente eso.

    Aqui el candidato llega sin duracion desde el estante destacado, el
    proveedor la da cuando se le pregunta, y con ella resuelve solo.
    """
    sin_duracion = _track(duration_s=None)
    proveedor = _FakeProvider(
        by_kind={SearchKind.TOP: (sin_duracion,)},
        durations={"aaaaaaaaaaa": 303},
    )

    resultado = await resolve(_target(), proveedor)

    assert proveedor.duration_lookups == ["aaaaaaaaaaa"]
    assert resultado.state is ResolutionState.RESOLVED_AUTO, (
        "con la duracion completada tendria que resolver sola"
    )
    assert resultado.chosen is not None
    assert resultado.chosen.candidate.duration_s == 303
    assert not resultado.chosen.degradations


async def test_no_se_pide_la_duracion_de_quien_ya_la_trae() -> None:
    """El coste, que es la mitad de la decision.

    Cada una cuesta una llamada al proveedor. Pedirla para quien ya la tiene
    seria pagar por un dato que ya esta.
    """
    proveedor = _FakeProvider(tracks=(_track(),))

    await resolve(_target(), proveedor)

    assert proveedor.duration_lookups == []


async def test_no_se_pide_la_duracion_de_los_descartados() -> None:
    """Y la otra mitad: **despues** de los filtros, nunca antes.

    D-112 lo deja escrito: pedirla para los treinta candidatos crudos serian
    treinta llamadas para tirar veinticinco. Aqui hay cuatro que el filtro de
    titulo rechaza y uno que sobrevive; solo se pregunta por ese.
    """
    malos = tuple(
        _track(f"id{i:09d}", title="Nada Que Ver", duration_s=None) for i in range(4)
    )
    bueno = _track("bbbbbbbbbbb", duration_s=None)
    proveedor = _FakeProvider(
        by_kind={SearchKind.TOP: malos + (bueno,)},
        durations={"bbbbbbbbbbb": 303},
    )

    await resolve(_target(), proveedor)

    assert proveedor.duration_lookups == ["bbbbbbbbbbb"]


async def test_si_el_proveedor_no_la_sabe_el_candidato_se_queda_igual() -> None:
    """`None` es una respuesta legitima, no un fallo.

    El candidato se queda sin duracion y degradado, que es el lado seguro:
    inventarse una seria peor que no tenerla.
    """
    proveedor = _FakeProvider(by_kind={SearchKind.TOP: (_track(duration_s=None),)})

    resultado = await resolve(_target(), proveedor)

    assert proveedor.duration_lookups == ["aaaaaaaaaaa"]
    assert resultado.state is ResolutionState.NEEDS_CHOICE
    assert "duration_unknown" in resultado.alternatives[0].degradations


async def test_un_fallo_al_pedirla_no_tumba_la_resolucion() -> None:
    """Un fallo del proveedor **aqui** no puede costar la resolucion entera.

    Es una mejora opcional sobre un candidato que ya habia pasado los filtros:
    si la llamada falla, lo peor que debe pasar es quedarse como se estaba, que
    es exactamente como se estaba sin D-112. Dejar subir el `ProviderError`
    convertiria una mejora en un modo de fallo nuevo.
    """

    class _FallaAlPedirDuracion(_FakeProvider):
        async def duration_of(self, video_id: str) -> int | None:
            raise UpstreamUnavailable("el proveedor no responde")

    proveedor = _FallaAlPedirDuracion(
        by_kind={SearchKind.TOP: (_track(duration_s=None),)}
    )

    resultado = await resolve(_target(), proveedor)

    assert resultado.state is ResolutionState.NEEDS_CHOICE, (
        "un fallo pidiendo la duracion tumbo la resolucion entera"
    )
    assert "duration_unknown" in resultado.alternatives[0].degradations


async def test_la_duracion_completada_vuelve_a_pasar_el_filtro_duro() -> None:
    """La otra mitad de D-112, y la que faltaba.

    Medido contra YouTube Music real: `Clandestino` llegaba del estante
    destacado sin duracion, se completaba en 149 s contra los 185 pedidos --36
    de diferencia, muy fuera del limite de 15-- y **seguia siendo candidato**,
    solo que con otra degradacion. Tenia que quedar rechazado.

    Es el mismo error que S5 y la misma correccion, escrita en esta misma
    sesion: completar un dato obliga a reevaluar lo que dependia de no tenerlo.
    Alli lo encontro una prueba; aqui, volver a medir.

    Sin esto, D-112 cambiaba un fallo de precision --preguntar de mas-- por un
    agujero: un candidato que el filtro habria tumbado sobreviviendo porque
    nadie volvio a mirarlo.
    """
    proveedor = _FakeProvider(
        by_kind={SearchKind.TOP: (_track(duration_s=None),)},
        durations={"aaaaaaaaaaa": 149},
    )

    resultado = await resolve(_target(), proveedor)

    assert proveedor.duration_lookups == ["aaaaaaaaaaa"]
    assert resultado.state is ResolutionState.NO_CANDIDATES, (
        "sobrevivio un candidato que la duracion recien sabida tumba"
    )
    assert [d.reason for d in resultado.discarded] == [
        DiscardReason.DURATION_OUT_OF_RANGE
    ]
