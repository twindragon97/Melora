"""El resolvedor: etapas, fusión de candidatos y la decisión final.

Invariante 6 (§14): **no conoce Spotify ni YouTube Music.** Recibe un objetivo y
un `MusicCatalogProvider`. Eso es lo que permite el banco de regresión sin red:
el proveedor de las pruebas es una lista en memoria.

**Dos diferencias de fondo con el baseline**, y las dos vienen de §4.3 y §7:

1. *Se fusionan las etapas en vez de cortocircuitar.* El baseline para en cuanto
   la etapa A produce algo aceptable, y **nunca mira B** -- así que puede ganar un
   candidato peor que uno que existía y no se llegó a ver (§3.2). Aquí se reúnen
   los candidatos de todas las etapas, deduplicados por vídeo, y se puntúan
   juntos.
2. *Se conserva más de uno.* El baseline devuelve un `videoId` y tira el resto;
   «Needs your pick» necesita una lista que enseñar (§13.3).

**Lo que no cambia:** el orden de las etapas y los límites son los del baseline
(D-60: no cambiar el comportamiento base sin datos). Lo que cambia es qué se
hace con lo que devuelven.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable
from typing import TypeVar

from melora.matching.models import (
    Band,
    DiscardedCandidate,
    MatchTarget,
    Resolution,
    ResolutionState,
    ScoredCandidate,
    Stage,
)
from melora.matching.scoring import band_of, hard_filter, score
from melora.matching.settings import MatchingSettings
from melora.matching.text import artist_set, names_equivalent, parse_title, strict
from melora.providers.catalog import AlbumRef, CandidateTrack, MusicCatalogProvider
from melora.providers.errors import ProviderError, UpstreamChanged

logger = logging.getLogger(__name__)

_T = TypeVar("_T")


async def resolve(
    target: MatchTarget,
    provider: MusicCatalogProvider,
    settings: MatchingSettings | None = None,
) -> Resolution:
    """Resuelve un objetivo, o explica por qué no puede."""
    settings = settings or MatchingSettings()

    if not target.has_enough_metadata:
        return Resolution(state=ResolutionState.INSUFFICIENT_METADATA)

    try:
        gathered, discarded = await _gather(target, provider, settings)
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

    ranked = _rank(gathered, target, settings)
    best = ranked[0]
    kept = tuple(ranked[: settings.keep_candidates])

    if best.band is Band.HIGH and _wins_clearly(ranked, settings):
        # Invariante 2: solo en banda Alta.
        return Resolution(
            state=ResolutionState.RESOLVED_AUTO,
            chosen=best,
            alternatives=kept[1:],
            discarded=tuple(discarded),
            resolved_by_stage=best.stage,
        )

    return Resolution(
        state=ResolutionState.NEEDS_CHOICE,
        alternatives=kept,
        discarded=tuple(discarded),
    )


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
) -> tuple[list[tuple[CandidateTrack, Stage]], list[DiscardedCandidate]]:
    """Las etapas, fusionadas y deduplicadas por vídeo."""
    query = _query(target)
    seen: dict[str, tuple[CandidateTrack, Stage]] = {}
    discarded: list[DiscardedCandidate] = []

    def _absorb(candidates: tuple[CandidateTrack, ...], stage: Stage) -> None:
        for candidate in candidates:
            if candidate.video_id in seen:
                continue
            verdict = hard_filter(target, candidate, settings)
            if verdict is None:
                seen[candidate.video_id] = (candidate, stage)
            else:
                reason, detail = verdict
                discarded.append(
                    DiscardedCandidate(
                        candidate=candidate, reason=reason, stage=stage, detail=detail
                    )
                )

    if query:
        _absorb(
            await _ask(
                provider.search_tracks(query, limit=settings.search_limit_primary),
                what="search_tracks",
            ),
            Stage.SEARCH,
        )
        if not seen:
            _absorb(
                await _ask(
                    provider.search_tracks(
                        query, limit=settings.search_limit_fallback
                    ),
                    what="search_tracks",
                ),
                Stage.SEARCH,
            )

    # Etapa E: solo si las anteriores no dieron nada, como en el baseline. Es un
    # **último recurso**, no una fuente más: cuesta dos llamadas y es la ruta
    # históricamente más permisiva.
    if not seen and target.album:
        album_candidates, album_discarded = await _album_rescue(target, provider, settings)
        _absorb(album_candidates, Stage.ALBUM_RESCUE)
        discarded.extend(album_discarded)

    return list(seen.values()), discarded


def _rank(
    gathered: list[tuple[CandidateTrack, Stage]],
    target: MatchTarget,
    settings: MatchingSettings,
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
        if stage is Stage.ALBUM_RESCUE and not settings.verify_album_rescue:
            # §13.2: la ruta de álbum **sin verificación** degrada siempre. Con
            # D-108 activo esa degradación ya no aplica, porque el candidato ha
            # pasado artista, duración y disponibilidad igual que cualquier otro.
            extra = ("encontrado por la ruta de álbum sin verificar",)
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

    return [
        item
        for _, item in sorted(scored, key=lambda pair: _sort_key(pair[1], pair[0], target))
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
    if best.score - runner_up.score > settings.runner_up_margin:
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
) -> tuple[tuple[CandidateTrack, ...], list[DiscardedCandidate]]:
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
        return ((), [])

    albums = await _ask(
        provider.search_albums(
            " ".join([*target.artists[:1], target.album]).strip(),
            limit=settings.search_limit_albums,
        ),
        what="search_albums",
    )
    chosen = _pick_album(target, albums, settings)
    if chosen is None:
        return ((), [])

    detail = await _ask(provider.get_album(chosen.browse_id), what="get_album")
    if detail is None:
        return ((), [])

    # Las pistas pasan por el filtro duro como cualquier otro candidato, en vez
    # de entrar por la puerta de atrás. El `_absorb` del llamador lo hará igual;
    # devolverlas sin más es lo correcto aquí.
    return (detail.tracks, [])


def _pick_album(
    target: MatchTarget,
    albums: tuple[AlbumRef, ...],
    settings: MatchingSettings,
) -> AlbumRef | None:
    """Salto 1: igualdad estricta de título **y** artista que solape (D-108).

    La igualdad estricta es del baseline y se conserva: «X (Deluxe)» cuando se
    buscaba «X» no se acepta. Lo que se añade es el artista, porque sin él un
    álbum homónimo de otro artista -- un tributo, una banda sonora, un disco de
    versiones -- entra entero y todas sus pistas pasan a ser candidatas.
    """
    wanted = strict(target.album or "")
    target_artists = artist_set(target.artists)

    for album in albums:
        if strict(album.title) != wanted:
            continue
        if settings.verify_album_rescue and target_artists:
            if album.artist is None:
                # Sin artista no se acepta por título solo: es justo el dato
                # que decide si este álbum es el del objetivo.
                continue
            if not (target_artists & artist_set(album.artist)):
                continue
        return album
    return None
