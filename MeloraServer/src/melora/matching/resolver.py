"""El resolvedor: etapas, fusión de candidatos y la decisión final.

Invariante 6 (§14): **no conoce Spotify ni YouTube Music.** Recibe un objetivo y
un `MusicCatalogProvider`. Eso es lo que permite el banco de regresión sin red:
el proveedor de las pruebas es una lista en memoria.

**Dos diferencias de fondo con el baseline**, y las dos vienen de §4.3 y §7:

1. *Se fusionan las etapas en vez de cortocircuitar.* El baseline para en cuanto
   la etapa A produce algo aceptable, y **nunca mira B** -- así que puede ganar un
   candidato peor que uno que existía y no se llegó a ver (§3.2). Aquí A y B se
   lanzan **las dos siempre**, se deduplican por vídeo y se puntúan juntas.
   Cuesta una llamada más por resolución, y ése es el precio de no elegir a
   ciegas.

   Esto estuvo escrito aquí antes de ser verdad: la revisión de M11 (CR-3)
   encontró que `_gather` cortocircuitaba igual que el baseline y que las dos
   llamadas eran el mismo estante con distinto límite. Queda dicho porque un
   docstring que promete lo que el código no hace es el patrón más caro de este
   proyecto.
2. *Se conserva más de uno.* El baseline devuelve un `videoId` y tira el resto;
   «Needs your pick» necesita una lista que enseñar (§13.3).

**Lo que no cambia:** los estantes, su orden y sus límites son los del baseline
(D-60), incluida la etapa A **sin filtro** -- la única que incluye la tarjeta
*Top result*, que el baseline documenta como hallazgo empírico porque a veces
resuelve pistas que el estante de canciones omite por completo-- y la condición
de la etapa C: se consulta solo si el estante de canciones no devolvió **nada**,
no «nada que pasara los filtros». Lo que cambia es qué se hace con lo que
devuelven.
"""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Awaitable
from typing import TypeVar

from melora.matching.models import (
    Degradation,
    Band,
    DiscardedCandidate,
    DiscardReason,
    MatchTarget,
    Resolution,
    ResolutionState,
    ScoredCandidate,
    Stage,
)
from melora.matching.scoring import band_of, hard_filter, score
from melora.matching.settings import MatchingSettings
from melora.matching.text import artist_set, names_equivalent, parse_title, strict
from melora.providers.catalog import (
    AlbumRef,
    CandidateTrack,
    MusicCatalogProvider,
    SearchKind,
)
from melora.providers.errors import ProviderError, UpstreamChanged

logger = logging.getLogger(__name__)

_T = TypeVar("_T")


@dataclasses.dataclass(frozen=True, slots=True)
class Ranking:
    """Lo que el proveedor dio, ya puntuado y ordenado, listo para decidir.

    `ranked` son los supervivientes del filtro **y nada mas** (cada uno con su
    `rank`); `filtered` lo que un filtro duro descarto. Se separan porque la
    guarda del segundo candidato solo mira `ranked` (ADR-0020 §4.1.3), y porque
    decidir otra vez con otros ocupados no necesita volver al proveedor.
    """

    ranked: tuple[ScoredCandidate, ...]
    filtered: tuple[DiscardedCandidate, ...]


async def resolve(
    target: MatchTarget,
    provider: MusicCatalogProvider,
    settings: MatchingSettings | None = None,
    occupied: frozenset[str] = frozenset(),
) -> Resolution:
    """Resuelve un objetivo, o explica por qué no puede.

    `occupied` son los `video_id` que ya pertenecen a otra pista (ADR-0020
    §4.1.3). Vacio, el resultado es el de M11 sin cambios.
    """
    settings = settings or MatchingSettings()
    outcome = await rank_candidates(target, provider, settings)
    if isinstance(outcome, Resolution):
        return outcome
    return decide(outcome, settings, occupied)


async def rank_candidates(
    target: MatchTarget,
    provider: MusicCatalogProvider,
    settings: MatchingSettings,
) -> Ranking | Resolution:
    """Llama al proveedor y puntua. Un `Resolution` es un final sin decision que tomar.

    Es lo unico del resolvedor que toca la red; `decide` es pura.
    """

    if not target.has_enough_metadata:
        return Resolution(state=ResolutionState.INSUFFICIENT_METADATA)

    try:
        gathered, discarded, album_was_verified = await _gather(target, provider, settings)
    except ProviderError as exc:
        # Invariante 3: esto **no** puede acabar en `NO_CANDIDATES`. El tipo del
        # fallo se guarda; su mensaje no, porque arrastraría la consulta y la
        # consulta lleva lo que el usuario está buscando.
        logger.info("matching: fallo transitorio del proveedor (%s)", type(exc).__name__)
        return Resolution(
            state=ResolutionState.TRANSIENT_FAILURE,
            failure_kind=type(exc).__name__,
        )

    if not gathered:
        return Resolution(
            state=ResolutionState.NO_CANDIDATES,
            discarded=tuple(discarded),
        )

    ranked = _rank(gathered, target, settings, album_was_verified=album_was_verified)
    return Ranking(ranked=tuple(ranked), filtered=tuple(discarded))


def decide(
    ranking: Ranking,
    settings: MatchingSettings,
    occupied: frozenset[str] = frozenset(),
    *,
    allow_auto: bool = True,
) -> Resolution:
    """La decision sobre candidatos ya puntuados. **Pura**: sin proveedor ni red.

    Es tambien el recalculo de S4 cuando un ocupado aparece a mitad de camino:
    se llama otra vez con `occupied | {video_id}` sobre el mismo `Ranking`.

    `allow_auto=False` es la salida del segundo choque (ADR-0020 §4.1.3 punto
    5): aunque quede un elegible en Alta que pase la guarda, el estado es
    `NEEDS_CHOICE`. Con el valor por defecto nada cambia.

    Los ocupados se puntuan y ordenan con todos los demas, pero no pueden ser
    elegidos: el mejor *elegible* es el primero que no lo esta, y la guarda del
    segundo candidato lo compara con sus vecinos de los dos lados.
    """
    ranked = ranking.ranked
    taken = tuple(scored for scored in ranked if scored.candidate.video_id in occupied)
    eligible = tuple(
        scored for scored in ranked if scored.candidate.video_id not in occupied
    )
    discarded = ranking.filtered + tuple(
        DiscardedCandidate(
            candidate=scored.candidate,
            reason=DiscardReason.TAKEN_BY_OTHER_TRACK,
            stage=scored.stage,
            scored=scored,
        )
        for scored in taken
    )

    if not eligible:
        return Resolution(state=ResolutionState.NO_CANDIDATES, discarded=discarded)

    best = eligible[0]
    kept = eligible[: settings.keep_candidates]

    if allow_auto and best.band is Band.HIGH and _passes_guard(ranked, best, settings):
        # Invariante 2: solo en banda Alta.
        return Resolution(
            state=ResolutionState.RESOLVED_AUTO,
            chosen=best,
            alternatives=kept[1:],
            discarded=discarded,
            resolved_by_stage=best.stage,
        )

    return Resolution(
        state=ResolutionState.NEEDS_CHOICE,
        alternatives=kept,
        discarded=discarded,
    )


def _passes_guard(
    ranked: tuple[ScoredCandidate, ...],
    best: ScoredCandidate,
    settings: MatchingSettings,
) -> bool:
    """La guarda del segundo candidato contra los vecinos de `best` en `ranked`.

    Por encima, **todos** (por definicion son ocupados); por debajo, el
    inmediato, ocupado o no. Un solo par con duda basta. Sin ocupados `best`
    es el primero y queda el par con el segundo, que es la guarda de M11.
    """
    if settings.baseline_mode or len(ranked) < 2:
        return True
    position = ranked.index(best)
    neighbours = [*ranked[:position], *ranked[position + 1 : position + 2]]
    return all(_wins_clearly([best, other], settings) for other in neighbours)


async def _ask(call: Awaitable[_T], *, what: str) -> _T:
    """Una llamada al proveedor, con su contrato impuesto en vez de supuesto.

    `MusicCatalogProvider` documenta que sus métodos lanzan `ProviderError`. El
    resolvedor se fiaba de eso y capturaba solo esa clase, así que una
    implementación que lanzara otra cosa producía una excepción sin manejar: sin
    estado, sin expediente y sin reintento -- la invariante 3 rota por el
    proveedor y no por la red.

    El adaptador de YouTube Music ya no puede hacerlo (tiene su propia red de
    traducción). Lo que no tenía defensa era esto, y va a haber más proveedores:
    ADR-0002 §2.2 contempla un `LocalLibrarySource`, y cada doble de prueba es
    uno también.

    Envuelve **solo la llamada**, no la fase entera: un fallo en el filtrado o
    la puntuación de Melora tiene que seguir saliendo como error, porque
    convertirlo en `TRANSIENT_FAILURE` lo escondería detrás de un reintento
    eterno.
    """
    try:
        return await call
    except ProviderError:
        raise
    except Exception as exc:  # noqa: BLE001 -- se reclasifica, no se traga
        logger.warning(
            "el proveedor incumplió su contrato en %s: %s", what, type(exc).__name__
        )
        raise UpstreamChanged(
            f"El proveedor lanzó {type(exc).__name__} en {what}, que no es un "
            "`ProviderError`."
        ) from exc


async def _gather(
    target: MatchTarget,
    provider: MusicCatalogProvider,
    settings: MatchingSettings,
) -> tuple[list[tuple[CandidateTrack, Stage]], list[DiscardedCandidate], bool]:
    """Los candidatos, lo descartado, y si la ruta de álbum verificó el artista.

    Ese tercer valor no es un detalle de implementación que se escape: es lo que
    `_rank` necesita para degradar la etapa E cuando **no** se verificó, y
    deducirlo de la bandera de configuración fue el hallazgo CR-2.
    """
    query = _query(target)
    # Una fila por vídeo, **la mejor conocida**, y la etapa que lo trajo primero.
    #
    # Indexado por vídeo y no una lista (hallazgo CR-13): las mismas filas
    # vuelven en varias etapas, y antes se añadían otra vez. Medido: 7
    # candidatos malos producían 12 entradas descartadas. `store.save`
    # deduplicaba al escribir, así que la base quedaba bien, pero el expediente
    # que M12 va a enseñar llevaba repetidos y los contadores de §15.5
    # contarían doble.
    rows: dict[str, CandidateTrack] = {}
    stages: dict[str, Stage] = {}
    songs_returned_rows = False

    def _absorb(candidates: tuple[CandidateTrack, ...], stage: Stage) -> None:
        for candidate in candidates:
            known = rows.get(candidate.video_id)
            if known is None:
                rows[candidate.video_id] = candidate
                stages[candidate.video_id] = stage
                continue
            # **Fusionar, no quedarse con la primera** (hallazgo S5). El estante
            # `top` devuelve los mismos vídeos sin duración y sin álbum, y como
            # la etapa A corre primero, el candidato canónico era el
            # empobrecido: la duración puntuaba 0 y degradaba la banda. Medido
            # contra YouTube Music real, «Bohemian Rhapsody» dejó de resolver
            # sola por esto.
            rows[candidate.video_id] = _enrich(known, candidate)

    def _judge() -> tuple[list[tuple[CandidateTrack, Stage]], list[DiscardedCandidate]]:
        """Los filtros duros, una vez por vídeo y sobre la fila ya fusionada.

        Se juzga aquí y no al absorber porque la fila puede mejorar después: un
        candidato que pasaba el filtro de duración por vacuidad tiene que poder
        fallarlo cuando otro estante trae la duración, y al revés.
        """
        passing: list[tuple[CandidateTrack, Stage]] = []
        rejected: list[DiscardedCandidate] = []
        for video_id, row in rows.items():
            stage = stages[video_id]
            verdict = hard_filter(target, row, settings)
            if verdict is None:
                passing.append((row, stage))
            else:
                reason, detail = verdict
                rejected.append(
                    DiscardedCandidate(
                        candidate=row, reason=reason, stage=stage, detail=detail
                    )
                )
        return passing, rejected

    if query:
        # Etapas A y B, **las dos siempre**, y se fusionan (§4.3). El baseline
        # para en A y nunca mira B, con la consecuencia que él mismo documenta
        # (§3.2): puede ganar un candidato peor que uno que existía y no se
        # llegó a ver. Son dos llamadas en vez de una, y ése es el precio
        # consciente de no elegir a ciegas.
        _absorb(
            await _ask(
                provider.search_tracks(
                    query,
                    limit=settings.search_limit_primary,
                    kind=SearchKind.TOP,
                ),
                what="search_tracks[top]",
            ),
            Stage.SEARCH,
        )
        songs = await _ask(
            provider.search_tracks(
                query,
                limit=settings.search_limit_fallback,
                kind=SearchKind.SONGS,
            ),
            what="search_tracks[songs]",
        )
        songs_returned_rows = bool(songs)
        _absorb(songs, Stage.SEARCH)
        # Etapa C: solo si el estante de canciones no devolvió **nada**, que es
        # la condición del baseline -- no «nada que pasara los filtros».
        if not songs_returned_rows:
            _absorb(
                await _ask(
                    provider.search_tracks(
                        query,
                        limit=settings.search_limit_fallback,
                        kind=SearchKind.VIDEOS,
                    ),
                    what="search_tracks[videos]",
                ),
                Stage.VIDEO_SEARCH,
            )

    passing, rejected = _judge()

    # D-112: completar la duración de los que sobrevivieron, y **volver a
    # juzgarlos** con ella.
    #
    # Las dos mitades importan. Sin completar, un candidato del estante
    # destacado nunca llega a banda Alta -- «duración desconocida» degrada
    # siempre -- y pregunta aunque sea la grabación correcta. Sin volver a
    # juzgar, el que resulta estar a treinta segundos se queda como candidato
    # degradado en vez de rechazado, que es cambiar un fallo de precisión por un
    # agujero.
    #
    # Es el mismo error que S5 y la misma corrección, escrita en esta misma
    # sesión: completar un dato obliga a reevaluar lo que dependía de no
    # tenerlo. Allí lo encontró una prueba; aquí, volver a medir.
    if await _fill_missing_durations(rows, passing, provider, settings):
        passing, rejected = _judge()

    # Etapa E: solo si las anteriores no dieron nada, como en el baseline. Es un
    # **último recurso**, no una fuente más: cuesta dos llamadas y es la ruta
    # históricamente más permisiva.
    album_was_verified = True
    if not passing and target.album:  # noqa: SIM102 -- se lee mejor así
        album_candidates, album_was_verified = await _album_rescue(
            target, provider, settings
        )
        _absorb(album_candidates, Stage.ALBUM_RESCUE)
        passing, rejected = _judge()

    return passing, rejected, album_was_verified


#: Los campos de `CandidateTrack` que el proveedor puede no dar, y que por tanto
#: un estante puede rellenar para otro.
_OPTIONAL_FIELDS = (
    "album_title",
    "duration_s",
    "explicit",
    "available",
    "video_type",
    "track_number",
)


def _enrich(known: CandidateTrack, extra: CandidateTrack) -> CandidateTrack:
    """La misma grabación vista por dos estantes, con los huecos rellenados.

    Solo rellena **ausencias**. Lo que la primera aparición ya dijo no se
    reescribe: un estante posterior puede traer más datos, no corregir los que
    ya había, y dejar que los sobrescriba haría que el resultado dependiera del
    orden de las etapas, que es exactamente lo que §7.2 señala como el problema
    del baseline.

    `available` entra en la misma regla, y conviene verlo: un `False` explícito
    de un estante posterior **sí** se adopta, porque el valor anterior era
    «el proveedor no se pronunció». Eso solo puede descartar candidatos, nunca
    colar uno.
    """
    missing: dict[str, object] = {}
    for field in _OPTIONAL_FIELDS:
        if getattr(known, field) is None and getattr(extra, field) is not None:
            missing[field] = getattr(extra, field)
    if not known.artists and extra.artists:
        missing["artists"] = extra.artists
    if not missing:
        return known
    return dataclasses.replace(known, **missing)


async def _fill_missing_durations(
    rows: dict[str, CandidateTrack],
    passing: list[tuple[CandidateTrack, Stage]],
    provider: MusicCatalogProvider,
    settings: MatchingSettings,
) -> bool:
    """Pide la duración de los candidatos que llegaron sin ella (D-112).

    **Por qué hace falta.** El estante del *Top result* no devuelve duración
    nunca -- medido: 11 de 11 filas en tres consultas --, y los de canciones y
    vídeos la dan siempre. La fusión de S5 ya rellena la de un vídeo que aparece
    en varios estantes; lo que queda sin duración es lo que apareció **solo** en
    el destacado.

    Y eso no es cosmético: «duración desconocida» es una degradación obligatoria
    de §13.2, así que ese candidato **nunca puede llegar a banda Alta** y
    pregunta siempre aunque sea la grabación correcta. Además el filtro duro de
    duración no puede juzgarlo, de modo que sobrevive a una comprobación que
    quizá debería tumbarlo. `Clandestino` -- la única de las 30 medidas que
    seguía preguntando -- era exactamente eso.

    **Por qué aquí y no antes.** Cuesta una llamada por candidato, así que se
    pide después de los filtros duros, cuando lo que queda son los pocos que de
    verdad compiten. Pedirla al juntar serían treinta llamadas para tirar
    veinticinco.

    **Y por qué un fallo no rompe nada.** Si la llamada falla o el proveedor no
    lo sabe, el candidato se queda como estaba -- sin duración y degradado --,
    que es el lado seguro. Un fallo del proveedor no puede convertirse en una
    duración inventada, y tampoco puede tumbar una resolución que sin esto
    habría salido adelante: por eso se traga el `ProviderError` aquí en vez de
    dejarlo subir.
    """
    faltan = [
        candidate.video_id
        for candidate, _ in passing
        if candidate.duration_s is None
    ]
    if not faltan:
        return False

    # Acotado al mismo número que se conserva para enseñar: más allá de eso, la
    # duración de un candidato que nadie va a ver no cambia ninguna decisión.
    cambiado = False
    for video_id in faltan[: settings.keep_candidates]:
        try:
            duration_s = await provider.duration_of(video_id)
        except ProviderError as exc:
            logger.info(
                "matching: no se pudo completar la duración de %s (%s)",
                video_id,
                type(exc).__name__,
            )
            continue
        if duration_s is not None:
            rows[video_id] = dataclasses.replace(
                rows[video_id], duration_s=duration_s
            )
            cambiado = True
    return cambiado


def _rank(
    gathered: list[tuple[CandidateTrack, Stage]],
    target: MatchTarget,
    settings: MatchingSettings,
    *,
    album_was_verified: bool = True,
) -> list[ScoredCandidate]:
    """§7.3: por score descendente, con desempate **determinista**.

    El baseline desempata por «el orden en que lo devolvió el buscador», es
    decir, por la relevancia de YouTube Music, que es opaca y cambia con el
    tiempo. Su propia consecuencia documentada (§7.2): *el algoritmo no es
    determinista entre ejecuciones*. Aquí el orden del proveedor sigue estando,
    pero como **último** criterio: primero audio oficial, luego menor diferencia
    de duración, luego álbum coincidente.
    """
    scored: list[tuple[int, ScoredCandidate]] = []
    for position, (candidate, stage) in enumerate(gathered):
        breakdown = score(target, candidate, settings)
        extra: tuple[str, ...] = ()
        # La degradación por vídeo **ya no vive aquí**: la decide `band_of`
        # mirando `video_type` del candidato. Mientras dependía del estante, el
        # mismo vídeo se degradaba por uno y se asociaba solo por otro (S1). La
        # etapa se sigue guardando, porque es información útil para las métricas
        # de §15.5, pero no decide nada.
        if stage is Stage.ALBUM_RESCUE and not album_was_verified:
            # §13.2: la ruta de álbum **sin verificación** degrada siempre.
            #
            # La condición mira si la verificación **ocurrió**, no si la bandera
            # está puesta, y la diferencia era el hallazgo CR-2: con la bandera
            # activa pero un objetivo sin artistas, `_pick_album` no tenía nada
            # contra qué comparar, aceptaba el álbum por título solo -- el
            # agujero exacto que D-108 cierra -- y esto no degradaba nada. Un
            # álbum de tributo homónimo se resolvía **solo**, en banda Alta, por
            # la vía que D-108 declaraba endurecida.
            extra = (Degradation.ALBUM_RESCUE_UNVERIFIED.value,)
        band, degradations = band_of(
            target, candidate, breakdown, settings, extra_degradations=extra
        )
        scored.append(
            (
                position,
                ScoredCandidate(
                    candidate=candidate,
                    breakdown=breakdown,
                    band=band,
                    stage=stage,
                    degradations=degradations,
                ),
            )
        )

    ordered = sorted(scored, key=lambda pair: _sort_key(pair[1], pair[0], target))
    return [
        dataclasses.replace(item, rank=rank) for rank, (_, item) in enumerate(ordered)
    ]


def _sort_key(
    scored: ScoredCandidate, position: int, target: MatchTarget
) -> tuple[int, int, int, int, int]:
    candidate = scored.candidate
    delta = (
        abs(target.duration_s - candidate.duration_s)
        if target.duration_s is not None and candidate.duration_s is not None
        else 10**6
    )
    album_matches = bool(
        target.album
        and candidate.album_title
        and names_equivalent(target.album, candidate.album_title)
    )
    return (
        -scored.score,
        0 if candidate.video_type == "MUSIC_VIDEO_TYPE_ATV" else 1,
        delta,
        0 if album_matches else 1,
        position,
    )


def _wins_clearly(ranked: list[ScoredCandidate], settings: MatchingSettings) -> bool:
    """§13.2: sin un segundo candidato pegado y con otra etiqueta sustantiva.

    El caso que esto evita es concreto: un estudio y un directo que puntúan casi
    igual. Elegir uno de los dos en silencio es apostar; preguntar cuesta una
    pregunta. D-33 dice que ante una duda razonable Melora prefiere preguntar,
    y dos candidatos a menos de cinco puntos que **no son la misma grabación**
    son exactamente una duda razonable.

    **Hoy es una segunda línea de defensa, no un camino que se recorra.** El
    filtro duro de título (§5.3) ya rechaza cualquier candidato cuyas etiquetas
    sustantivas no coincidan con las del objetivo, así que todos los
    supervivientes llegan con las mismas y esta comparación nunca dispara. Se
    queda porque §5.3 contempla **no aplicar** el filtro de título con metadatos
    degradados, y en ese camino esto sería lo único que impediría elegir en
    silencio entre un estudio y un directo.
    `test_la_guarda_del_segundo_candidato_es_una_segunda_linea_de_defensa` fija
    la relación, por si alguien la ve inalcanzable y la «limpia».
    """
    if settings.baseline_mode or len(ranked) < 2:
        return True
    best, runner_up = ranked[0], ranked[1]
    # En valor absoluto: contra un ocupado de encima la diferencia es negativa.
    if abs(best.score - runner_up.score) > settings.runner_up_margin:
        return True
    return (
        parse_title(best.candidate.title).substantive
        == parse_title(runner_up.candidate.title).substantive
    )


def _query(target: MatchTarget) -> str:
    """§3.1: artistas unidos por espacios, después el título.

    Se conserva la forma del baseline, incluido su defecto conocido -- los
    sufijos del título viajan dentro y degradan la relevancia --, porque cambiar
    la consulta cambia qué devuelve el buscador, y eso es comportamiento base
    que D-60 no deja tocar sin datos.
    """
    return " ".join([*target.artists, target.title]).strip()


async def _album_rescue(
    target: MatchTarget,
    provider: MusicCatalogProvider,
    settings: MatchingSettings,
) -> tuple[tuple[CandidateTrack, ...], bool]:
    """Etapa E, endurecida en sus **dos** saltos (D-108).

    El baseline acepta el álbum comparando solo el título -- el artista va en la
    consulta pero nunca se comprueba en el resultado -- y después devuelve la
    primera pista cuyo título encaje, sin mirar artista, duración ni
    disponibilidad. Dos saltos sin verificar, y es la ruta más permisiva del
    algoritmo.

    Aquí los dos se verifican. El coste en red es cero: los datos ya vienen en
    las mismas dos respuestas.
    """
    if not target.album:
        return ((), True)

    albums = await _ask(
        provider.search_albums(
            " ".join([*target.artists[:1], target.album]).strip(),
            limit=settings.search_limit_albums,
        ),
        what="search_albums",
    )
    chosen, verified = _pick_album(target, albums, settings)
    if chosen is None:
        return ((), verified)

    detail = await _ask(provider.get_album(chosen.browse_id), what="get_album")
    if detail is None:
        return ((), verified)

    # Las pistas pasan por el filtro duro como cualquier otro candidato, en vez
    # de entrar por la puerta de atrás. El `_absorb` del llamador lo hará igual;
    # devolverlas sin más es lo correcto aquí.
    return (detail.tracks, verified)


def _pick_album(
    target: MatchTarget,
    albums: tuple[AlbumRef, ...],
    settings: MatchingSettings,
) -> tuple[AlbumRef | None, bool]:
    """Salto 1: igualdad estricta de título **y** artista que solape (D-108).

    Devuelve también **si de verdad se verificó el artista**. No es lo mismo que
    tener la bandera puesta: con un objetivo sin artistas no hay contra qué
    comparar, y entonces el álbum se acepta por título solo. Quien llama necesita
    saberlo para degradar la banda (CR-2).

    La igualdad estricta es del baseline y se conserva: «X (Deluxe)» cuando se
    buscaba «X» no se acepta. Lo que se añade es el artista, porque sin él un
    álbum homónimo de otro artista -- un tributo, una banda sonora, un disco de
    versiones -- entra entero y todas sus pistas pasan a ser candidatas.
    """
    wanted = strict(target.album or "")
    target_artists = artist_set(target.artists)
    can_verify = settings.verify_album_rescue and bool(target_artists)

    for album in albums:
        if strict(album.title) != wanted:
            continue
        if can_verify:
            if not album.artists:
                # Sin artista no se acepta por título solo: es justo el dato
                # que decide si este álbum es el del objetivo.
                #
                # Esta rama se tragaba **todos** los álbumes, porque el
                # adaptador leía un campo que el proveedor no manda y la lista
                # llegaba siempre vacía. Nada lo vio: la prueba de traducción
                # existía y pasaba en verde con una fila escrita a mano.
                continue
            if not (target_artists & artist_set(album.artists)):
                continue
        return (album, can_verify)
    return (None, can_verify)
