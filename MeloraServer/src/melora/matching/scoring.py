"""Filtros duros, score por componentes y banda de confianza (§5, §6.3, §13).

El orden importa y es el del baseline: **primero los filtros, después el score**.
Un candidato que falla un filtro no resta puntos, desaparece -- y se guarda con su
motivo, porque §13.3.3 pide poder enseñarlo.

La diferencia de fondo con Downtify: allí el score es una distancia sin acotar
donde *menor gana*, mezcla segundos con puntos y no modela versión, explicit ni
tipo de vídeo (§6.1). Aquí es 0–100, *mayor gana*, por componentes y explicable.
Eso no es estética: sin acotar no se puede mapear a Alta/Media/Baja, y sin
componentes no se puede decir por qué.
"""

from __future__ import annotations

import re

from melora.matching.models import (
    Degradation,
    Band,
    DiscardReason,
    MatchTarget,
    ScoreBreakdown,
)
from melora.matching.settings import MatchingSettings
from melora.matching.text import (
    # La misma regla de §2.3, importada en vez de repetida (CR-18): había una
    # copia aquí y dos copias divergen.
    MIN_PREFIX_LENGTH as _MIN_PREFIX_LENGTH,
    SUBSTANTIVE_TAGS,
    ParsedTitle,
    artist_set,
    lax,
    names_equivalent,
    parse_title,
)
from melora.providers.catalog import CandidateTrack

#: §5.2. Términos que marcan un candidato como *otra cosa*, no otra versión.
#:
#: Melora los aplica **con frontera de palabra** y sobre el título normalizado,
#: a diferencia del baseline, que compara subcadenas sobre minúsculas sin
#: frontera. Esa diferencia tiene una consecuencia concreta y conocida: en el
#: baseline «Undercover» activa «cover» por error, y por eso allí la lista
#: contiene `"cover "` y `"cover)"` como parche incompleto. Con frontera, el
#: parche sobra y el falso positivo desaparece.
_NEGATIVE_KEYWORDS: tuple[str, ...] = (
    "karaoke",
    "instrumental",
    "cover",
    "tribute",
    "guitar lesson",
    "guitar tutorial",
    "sped up",
    "speed up",
    "slowed",
    "reverb",
    "nightcore",
    "8d audio",
    "1 hour",
    "bass boosted",
    "lyrics video",
)

#: `MUSIC_VIDEO_TYPE_ATV` es audio oficial; el resto son videoclips.
_OFFICIAL_AUDIO_TYPE = "MUSIC_VIDEO_TYPE_ATV"


def negative_keywords_in(title: str) -> frozenset[str]:
    text = lax(title)
    return frozenset(
        keyword
        for keyword in _NEGATIVE_KEYWORDS
        if re.search(rf"\b{re.escape(keyword)}\b", text)
    )


def hard_filter(
    target: MatchTarget,
    candidate: CandidateTrack,
    settings: MatchingSettings,
) -> tuple[DiscardReason, str | None] | None:
    """El motivo por el que se descarta, o `None` si pasa.

    En el orden de §5, que no es arbitrario: lo barato y definitivo primero.
    """
    if not candidate.video_id:
        return (DiscardReason.NO_VIDEO_ID, None)

    # D-108: solo un `False` explícito descarta. La ausencia del campo no.
    if candidate.available is False:
        return (DiscardReason.UNAVAILABLE, "el proveedor la marca como no disponible")

    # §5.2: **condicional y asimétrico**. Si el origen ya dice «Instrumental»,
    # los candidatos instrumentales son los legítimos. Perder esta
    # condicionalidad convertiría el filtro en un destructor de álbumes
    # instrumentales enteros.
    in_candidate = negative_keywords_in(candidate.title)
    in_target = negative_keywords_in(target.title)
    offending = in_candidate - in_target
    if offending:
        return (DiscardReason.NEGATIVE_KEYWORD, ", ".join(sorted(offending)))

    # §5.3. Si el título de origen está vacío no se aplica: pasa con metadatos
    # degradados, y bloquear ahí dejaría sin ninguna vía a esas pistas.
    if target.title.strip() and not names_equivalent(target.title, candidate.title):
        return (DiscardReason.TITLE_MISMATCH, None)

    # §5.4. Satisfecho por vacuidad si el origen no trae artistas: es
    # deliberado del baseline y se conserva.
    #
    # La consecuencia hay que compensarla **en la banda, no en el score**, y
    # creer lo contrario fue el hallazgo CR-1: este comentario decía que ese
    # candidato «difícilmente llega a banda Alta», y la aritmética dice que
    # llega exactamente. Sin artista, el máximo alcanzable es
    # `30 + 0 + 25 + 10 + 10 + 0 + 5 = 80`, que es justo `high_min`. Medido: un
    # objetivo sin artistas asociaba **solo**, en banda Alta y sin una sola
    # degradación, una grabación acreditada a «Karaoke Allstars Tribute Group».
    # Lo cierra `band_of`, que degrada cuando el componente de artista es 0.
    target_artists = artist_set(target.artists)
    if target_artists and not (target_artists & artist_set(_names(candidate))):
        return (DiscardReason.ARTIST_MISMATCH, None)

    if (reason := _duration_filter(target, candidate, settings)) is not None:
        return reason

    return None


def _duration_filter(
    target: MatchTarget,
    candidate: CandidateTrack,
    settings: MatchingSettings,
) -> tuple[DiscardReason, str | None] | None:
    """§13.1. El baseline no tiene esto: allí la duración solo puntúa."""
    if settings.baseline_mode:
        return None
    if target.duration_s is None or candidate.duration_s is None:
        # Desconocida no descarta; impide banda Alta, que se decide en `band_of`.
        return None

    delta = abs(target.duration_s - candidate.duration_s)
    limit = settings.duration.tolerated_s
    if _share_substantive_tag(target, candidate):
        # Si los dos lados dicen «extended» o «live», la diferencia está
        # justificada y el límite se relaja. Sigue sin poder ser Alta.
        limit = settings.duration.same_version_tag_s
    if delta > limit:
        return (
            DiscardReason.DURATION_OUT_OF_RANGE,
            f"{delta} s de diferencia, por encima de {limit} s",
        )
    return None


def score(
    target: MatchTarget,
    candidate: CandidateTrack,
    settings: MatchingSettings,
) -> ScoreBreakdown:
    """§6.3. Solo tiene sentido sobre candidatos que ya pasaron los filtros."""
    weights = settings.weights
    target_title = parse_title(target.title)
    candidate_title = parse_title(candidate.title)

    return ScoreBreakdown(
        title_core=_title_points(target_title, candidate_title, settings),
        artists=_artist_points(target, candidate, settings),
        duration=_duration_points(target, candidate, settings),
        album=_album_points(target, candidate, settings),
        version_tags=_version_points(target_title, candidate_title, settings),
        explicitness=(
            weights.explicitness_conflict if _explicit_conflict(target, candidate) else 0
        ),
        video_type=(
            weights.official_audio
            if candidate.video_type == _OFFICIAL_AUDIO_TYPE
            else 0
        ),
    )


def band_of(
    target: MatchTarget,
    candidate: CandidateTrack,
    breakdown: ScoreBreakdown,
    settings: MatchingSettings,
    *,
    extra_degradations: tuple[str, ...] = (),
) -> tuple[Band, tuple[str, ...]]:
    """La banda y **por qué no es más alta** (§13.2).

    Las degradaciones se devuelven con la banda y no se tiran: son la
    explicación que el usuario necesita cuando se le pregunta, y la que un
    administrador lee al corregir una asociación equivocada.
    """
    if settings.baseline_mode:
        # El baseline no tiene bandas: lo que pasa los filtros se descarga.
        return (Band.HIGH, ())

    degradations: list[str] = list(extra_degradations)

    if target.duration_s is None or candidate.duration_s is None:
        degradations.append(Degradation.DURATION_UNKNOWN.value)
    elif abs(target.duration_s - candidate.duration_s) > settings.duration.exact_s:
        degradations.append(Degradation.DURATION_NOT_EXACT.value)

    # §13.2 exige degradar los casos **sin verificación de artista**, y el
    # componente a 0 es exactamente eso: o el objetivo no trajo artistas -- y
    # entonces el filtro duro se satisfizo por vacuidad (§5.4) --, o no hubo
    # solape. En los dos casos nadie ha comprobado que esto sea de quien dice
    # ser, y la pool de audio es global: asociarlo solo contamina a todos.
    if breakdown.artists == 0:
        degradations.append(Degradation.ARTIST_UNVERIFIED.value)

    # §13.2 degrada los candidatos que vienen de la búsqueda de vídeos. La
    # condición mira **el candidato**, no el estante que lo trajo, y la
    # diferencia era el hallazgo S1: la etapa A es la búsqueda *sin filtro*, que
    # devuelve vídeos mezclados con canciones -- es justo lo que la hace valiosa,
    # porque incluye la tarjeta *Top result*, que para cualquier tema con
    # videoclip **es** el videoclip. Un vídeo que llegaba por ahí se absorbía
    # como `Stage.SEARCH` y no se degradaba nunca.
    #
    # Medido: la misma subida no oficial se degradaba por el estante de vídeos y
    # se asociaba **sola**, en banda Alta, por el estante sin filtro. Sin
    # configurar nada y sin comprometer nada: basta con que YouTube Music lo
    # ponga arriba.
    #
    # `video_type` es el dato que de verdad dice qué es, y no depende de
    # adivinar qué significó un estante de una API reconstruida.
    if (
        candidate.video_type is not None
        and candidate.video_type != _OFFICIAL_AUDIO_TYPE
    ):
        degradations.append(Degradation.NOT_OFFICIAL_AUDIO.value)

    if _explicit_conflict(target, candidate):
        degradations.append(Degradation.EXPLICITNESS_CONFLICT.value)

    if _substantive_tags_differ(target, candidate):
        degradations.append(Degradation.VERSION_TAGS_CONFLICT.value)

    # **El álbum ordena, no bloquea** (D-111), y aquí había una degradación
    # obligatoria. §13.2 la listaba, y medirla la tumbó: de 30 canciones
    # reales, 7 preguntaban y **4 eran solo por el álbum**, las cuatro con
    # 95 de 100 -- título exacto, artista exacto, duración exacta. Lo que
    # pasa es que YouTube Music sirve el tema desde otra edición: un
    # remaster, un grandes éxitos, una deluxe. No es otra grabación, es la
    # misma en otro disco.
    #
    # Downtify usa el álbum para **ordenar**: premia 25 si coincide, castiga
    # 15 si no, y nada si el candidato no lo trae -- pero siempre descarga al
    # ganador. Melora había convertido esa preferencia en una duda que
    # bloquea, y eso no estaba en el baseline ni se había medido.
    #
    # El álbum sigue puntuando (`album_match` 10, `album_absent` 5, discrepa
    # 0), así que el candidato del disco correcto sigue ganando cuando
    # existe. Lo que ya no hace es impedir la banda Alta por sí solo.
    #
    # Lo que a Downtify le preocupaba -- separar el estudio del directo, del
    # recopilatorio y de la regrabación, que comparten título, artista y
    # duración casi idéntica -- en Melora lo paran **antes** dos cosas que
    # Downtify no tiene: el filtro duro de título (§5.3) y el parser de
    # etiquetas de versión (§2.6), que rechazan el directo, el remix y el
    # karaoke antes de puntuar. La red del álbum estaba puesta detrás de una
    # mejor.

    total = breakdown.total
    if degradations or total < settings.bands.high_min:
        if total >= settings.bands.medium_min:
            return (Band.MEDIUM, tuple(degradations))
        return (Band.LOW, tuple(degradations))
    return (Band.HIGH, ())


def _names(candidate: CandidateTrack) -> tuple[str, ...]:
    return tuple(artist.name for artist in candidate.artists)


def _title_points(
    target: ParsedTitle, candidate: ParsedTitle, settings: MatchingSettings
) -> int:
    if not target.core or not candidate.core:
        return 0
    if target.core == candidate.core:
        return settings.weights.title_core_exact
    shorter, longer = sorted((target.core, candidate.core), key=len)
    if len(shorter) >= _MIN_PREFIX_LENGTH and longer.startswith(shorter):
        return settings.weights.title_core_prefix
    return 0


def _artist_points(
    target: MatchTarget, candidate: CandidateTrack, settings: MatchingSettings
) -> int:
    weights = settings.weights
    target_artists = artist_set(target.artists)
    candidate_artists = artist_set(_names(candidate))
    if not target_artists or not candidate_artists:
        return 0
    if target_artists == candidate_artists:
        return weights.artists_full
    if not target_artists & candidate_artists:
        return 0
    # El principal es el primero del objetivo. Acertarlo vale más que acertar
    # solo a un invitado: una colaboración acreditada al revés es sospechosa.
    primary = artist_set(target.artists[:1])
    if primary & candidate_artists:
        return weights.artists_primary
    return weights.artists_secondary


def _duration_points(
    target: MatchTarget, candidate: CandidateTrack, settings: MatchingSettings
) -> int:
    if target.duration_s is None or candidate.duration_s is None:
        # §13.1 corrige aquí al baseline, que da 5 puntos cuando falta
        # (§6.1): desconocida contribuye **0**, no una puntuación intermedia.
        return 0
    delta = abs(target.duration_s - candidate.duration_s)
    weights = settings.weights
    for limit, points in (
        (2, weights.duration_within_2s),
        (5, weights.duration_within_5s),
        (10, weights.duration_within_10s),
        (15, weights.duration_within_15s),
    ):
        if delta <= limit:
            return points
    return 0


def _album_points(
    target: MatchTarget, candidate: CandidateTrack, settings: MatchingSettings
) -> int:
    if not target.album:
        return 0
    if not candidate.album_title:
        # §6.2 señala que en el baseline esto da ventaja estructural a los
        # vídeos sueltos frente a ediciones legítimas con otro nombre de álbum.
        # Se conserva la asimetría pero muy reducida: 5 sobre 10, no 0 frente
        # a +15 sobre una señal que allí dominaba.
        return settings.weights.album_absent
    if names_equivalent(target.album, candidate.album_title):
        return settings.weights.album_match
    return 0


def _version_points(
    target: ParsedTitle, candidate: ParsedTitle, settings: MatchingSettings
) -> int:
    weights = settings.weights
    if target.substantive != candidate.substantive:
        return weights.version_tags_conflict
    if target.tags == candidate.tags:
        return weights.version_tags_match
    # El candidato añade solo etiquetas cosméticas: ni premio ni castigo, que
    # es como las trata el baseline (§10.3, §10.5, §10.6).
    return 0


def _substantive_tags_differ(target: MatchTarget, candidate: CandidateTrack) -> bool:
    return parse_title(target.title).substantive != parse_title(candidate.title).substantive


def _share_substantive_tag(target: MatchTarget, candidate: CandidateTrack) -> bool:
    shared = parse_title(target.title).substantive & parse_title(candidate.title).substantive
    return bool(shared & SUBSTANTIVE_TAGS)


def _explicit_conflict(target: MatchTarget, candidate: CandidateTrack) -> bool:
    """§6.3 y §10.4: solo cuenta cuando **el dato existe en los dos lados**.

    Falta a menudo, y tratar su ausencia como desacuerdo castigaría a casi
    todos los candidatos por un dato que nadie dio. Por eso penaliza y degrada,
    pero nunca descarta.
    """
    if target.explicit is None or candidate.explicit is None:
        return False
    return target.explicit != candidate.explicit
