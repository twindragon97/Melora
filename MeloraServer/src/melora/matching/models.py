"""El objetivo, la decisión y su desglose.

Lo que distingue este modelo del de Downtify es que aquí **una decisión se puede
explicar**. El baseline devuelve un `videoId` y nada más: ni por qué, ni qué
alternativas había, ni qué descartó. Eso hace imposibles las dos cosas que D-33
exige -- «Needs your pick» y la corrección administrativa posterior --, porque las
dos necesitan enseñar el razonamiento.

Invariante 4 del contrato (§14): *toda decisión automática debe ser reproducible
a partir del desglose guardado*. Por eso el desglose no es un log, es parte del
resultado.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from melora.providers.catalog import CandidateTrack


class Band(StrEnum):
    """Confianza, nunca un porcentaje (§13.2).

    La interfaz ve Alta/Media/Baja y jamás el score. Enseñar «87 %» invita a
    discutir el número; enseñar «dudoso» invita a mirar la canción, que es lo
    que se quiere.
    """

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ResolutionState(StrEnum):
    """Los cinco finales del resolvedor (§14), más en qué puede acabar la
    pregunta.

    `TRANSIENT_FAILURE` existe para que un fallo de proveedor **no** pueda
    confundirse con `NO_CANDIDATES` (invariante 3). Son estados distintos
    porque el producto hace cosas distintas: uno reintenta, el otro pregunta.
    """

    #: M20 (0042): el expediente de una fila de importación, creado antes de que el
    #: resolvedor lo procese. No es un resultado: `resolve()` nunca lo devuelve.
    QUEUED = "queued"

    #: Los cinco que devuelve `resolve()`.
    RESOLVED_AUTO = "resolved_auto"
    NEEDS_CHOICE = "needs_choice"
    NO_CANDIDATES = "no_candidates"
    TRANSIENT_FAILURE = "transient_failure"
    INSUFFICIENT_METADATA = "insufficient_metadata"

    #: Los tres a los que puede llegar un `NEEDS_CHOICE` después, y que
    #: `resolve()` nunca devuelve. El `CHECK` de la migración `0011` los admitía
    #: desde el principio, dejados preparados para M12; faltaban aquí, así que
    #: M12 habría tenido que escribir cadenas sueltas para los estados a los que
    #: él mismo lleva.
    #:
    #: AT-11 no podía verlo: comprueba que Python no produzca nada que el
    #: esquema rechace, no que el esquema no admita nada que Python ignore. Esa
    #: dirección es la correcta -- una migración tiene que poder ir por delante
    #: --, y la consecuencia es que lo de **este** lado hay que mirarlo a mano.
    RESOLVED_MANUAL = "resolved_manual"
    DISMISSED = "dismissed"
    EXPIRED = "expired"


class RequestKind(StrEnum):
    """Por qué se pidió resolver esta pista. `CHECK` en la migración `0011`.

    Era una cadena suelta (`request_kind: str = "user_play"`), y una errata ahí
    no la ve nadie hasta que PostgreSQL rechaza la fila -- que, como el
    expediente se guarda en la misma transacción que la operación que lo motivó,
    hace fallar la operación entera.
    """

    #: Alguien pulsó descargar o reproducir en la app. El de M12.
    USER_PLAY = "user_play"
    #: Una importación de playlist (M20). Puede no tener pista en el catálogo
    #: todavía, y entonces el expediente va sin `track_id`.
    IMPORT = "import"
    #: Sincronización de *loved tracks* de Last.fm (M22).
    LOVED_SYNC = "loved_sync"
    #: Una corrección administrativa (M24a).
    ADMIN = "admin"


class Stage(StrEnum):
    """Qué etapa resolvió. Se guarda porque explica la calidad del resultado.

    `ALBUM_RESCUE` es la etapa E: la que D-108 endurece, y la que conviene poder
    contar aparte en las métricas de §15.5.
    """

    SEARCH = "search"
    #: El estante de videos (etapa C). Se distingue del de canciones para
    #: poder contarlo aparte en 15.5: es la etapa que mas candidatos malos
    #: aporta, y saber cuantos resultados vienen de ahi dice si merece la pena.
    #:
    #: **No decide la degradacion de 13.2**, y suponer que si fue el hallazgo
    #: S1: la etapa A es la busqueda sin filtro y devuelve videos mezclados
    #: con canciones, asi que el estante no dice que es el candidato.
    #: `video_type` si lo dice, y es quien la decide (`scoring.band_of`).
    VIDEO_SEARCH = "video_search"
    ALBUM_RESCUE = "album_rescue"


class Degradation(StrEnum):
    """Por qué un candidato no llega a banda Alta (§13.2).

    **Códigos y no frases**, por tres motivos y el primero lo encontró el owner
    mirando la app: las frases estaban en español dentro de una interfaz en
    inglés, porque el servidor las redactaba y el cliente las pintaba tal cual.
    El servidor no decide el idioma de la interfaz.

    El segundo es coherencia: el motivo de una descartada (`DiscardReason`) ya
    viajaba como código y lo traducía el cliente. Dos vocabularios de la misma
    pantalla no pueden funcionar de forma distinta.

    Y el tercero es que es mejor evidencia. El expediente sostiene la invariante
    4 -- la decisión tiene que poder reconstruirse desde lo guardado --, y
    reescribir una frase no debe cambiar lo que significa una fila de hace seis
    meses.
    """

    #: Falta la duración en alguno de los dos lados: no se pudo comparar.
    DURATION_UNKNOWN = "duration_unknown"
    #: Dentro del filtro duro, pero fuera del margen de exactitud (§13.1).
    DURATION_NOT_EXACT = "duration_not_exact"
    #: Nadie ha comprobado que sea de quien dice ser (§5.4, hallazgo CR-1).
    ARTIST_UNVERIFIED = "artist_unverified"
    #: Es un vídeo, no la grabación de audio oficial (hallazgo S1).
    NOT_OFFICIAL_AUDIO = "not_official_audio"
    #: Uno dice explicit y el otro clean.
    EXPLICITNESS_CONFLICT = "explicitness_conflict"
    #: Directo contra estudio, remix contra original (§2.6).
    VERSION_TAGS_CONFLICT = "version_tags_conflict"
    #: Llegó por la ruta de álbum sin que se verificara el artista (D-108).
    ALBUM_RESCUE_UNVERIFIED = "album_rescue_unverified"


class DiscardReason(StrEnum):
    """Por qué se descartó un candidato.

    Se guarda **con el candidato**, no en un log: §13.3.3 pide que «Needs your
    pick» pueda enseñar los descartados con su motivo, y §5.2 pide expresamente
    que un candidato bloqueado por palabra negativa siga siendo elegible a mano.
    Descartar en silencio es lo que hace Downtify y lo que D-33 invierte.
    """

    NO_VIDEO_ID = "no_video_id"
    NEGATIVE_KEYWORD = "negative_keyword"
    TITLE_MISMATCH = "title_mismatch"
    ARTIST_MISMATCH = "artist_mismatch"
    DURATION_OUT_OF_RANGE = "duration_out_of_range"
    UNAVAILABLE = "unavailable"
    #: Superó los filtros y se puntuó, pero su vídeo ya estaba asociado a otra
    #: pista (ADR-0020 §4.1.2). Única razón que conserva la puntuación.
    TAKEN_BY_OTHER_TRACK = "taken_by_other_track"


@dataclass(frozen=True, slots=True)
class MatchTarget:
    """Lo que se busca: el modelo interno, sin rastro de su origen.

    Invariante 6: el resolvedor no sabe si esto viene de Spotify, de Last.fm o
    de una importación. `external_ids` se conserva para trazabilidad, **no** se
    usa para decidir: ADR-0001 deja verificado que en v1 no hay ningún
    identificador compartido entre fuentes.
    """

    title: str
    artists: tuple[str, ...] = ()
    album: str | None = None
    duration_s: int | None = None
    explicit: bool | None = None
    external_ids: tuple[tuple[str, str], ...] = ()

    @property
    def has_enough_metadata(self) -> bool:
        """§1.3: sin título no hay nada que buscar."""
        return bool(self.title.strip())


@dataclass(frozen=True, slots=True)
class ScoreBreakdown:
    """El score por componentes, que es lo que lo hace explicable (§6.3).

    Guardar el total sin las partes serviría para ordenar y para nada más. Con
    las partes, un administrador que corrige una asociación equivocada puede ver
    **qué señal** falló, que es lo que permite arreglar el algoritmo y no solo
    esa fila.
    """

    title_core: int = 0
    artists: int = 0
    duration: int = 0
    album: int = 0
    version_tags: int = 0
    explicitness: int = 0
    video_type: int = 0

    @property
    def total(self) -> int:
        """Recortado a 0–100 (§6.3). Acotado para poder mapearse a bandas."""
        raw = (
            self.title_core
            + self.artists
            + self.duration
            + self.album
            + self.version_tags
            + self.explicitness
            + self.video_type
        )
        return max(0, min(100, raw))

    def as_dict(self) -> dict[str, int]:
        """Para persistir el desglose junto a la decisión (invariante 4)."""
        return {
            "title_core": self.title_core,
            "artists": self.artists,
            "duration": self.duration,
            "album": self.album,
            "version_tags": self.version_tags,
            "explicitness": self.explicitness,
            "video_type": self.video_type,
            "total": self.total,
        }


@dataclass(frozen=True, slots=True)
class ScoredCandidate:
    """Un candidato que pasó los filtros, con su puntuación y su banda."""

    candidate: CandidateTrack
    breakdown: ScoreBreakdown
    band: Band
    stage: Stage
    #: Por qué no pudo ser Alta, aunque el score diera. Se guarda porque es la
    #: explicación que el usuario necesita cuando le preguntan (§13.2).
    degradations: tuple[str, ...] = ()
    #: Su posicion en la lista ordenada completa (`ranked`), ocupados incluidos,
    #: asi que con ocupados por encima el elegido ya no es el 0. Lo pone el
    #: resolvedor; `None` en uno construido a mano. No cuenta en la igualdad: es
    #: informacion de lugar, no de identidad.
    rank: int | None = field(default=None, compare=False)

    @property
    def score(self) -> int:
        return self.breakdown.total


@dataclass(frozen=True, slots=True)
class DiscardedCandidate:
    """Un candidato eliminado, **conservado** con su motivo.

    `scored` va si y solo si el motivo es `TAKEN_BY_OTHER_TRACK`: los descartados
    por un filtro nunca se puntuaron, y el que estaba ocupado conserva la
    puntuación para que la decisión sea reproducible (invariante 4).
    """

    candidate: CandidateTrack
    reason: DiscardReason
    stage: Stage
    detail: str | None = None
    scored: ScoredCandidate | None = None

    def __post_init__(self) -> None:
        keeps_score = self.reason is DiscardReason.TAKEN_BY_OTHER_TRACK
        if keeps_score and self.scored is None:
            raise ValueError("taken_by_other_track exige la puntuacion del candidato")
        if not keeps_score and self.scored is not None:
            raise ValueError(
                f"{self.reason.value} no lleva puntuacion: solo taken_by_other_track"
            )


@dataclass(frozen=True, slots=True)
class Resolution:
    """El expediente completo de una decisión (§14).

    Es lo que se persiste y lo que M12 enseña. `chosen` solo viene relleno
    cuando el estado es `RESOLVED_AUTO`: en `NEEDS_CHOICE` hay candidatos, pero
    **ninguno elegido**, porque elegir en banda distinta de Alta es exactamente
    lo que la invariante 2 prohíbe.
    """

    state: ResolutionState
    chosen: ScoredCandidate | None = None
    alternatives: tuple[ScoredCandidate, ...] = ()
    discarded: tuple[DiscardedCandidate, ...] = ()
    resolved_by_stage: Stage | None = None
    #: Solo en `TRANSIENT_FAILURE`: el tipo del fallo, nunca su mensaje. Un
    #: mensaje de proveedor puede arrastrar la consulta, y la consulta lleva lo
    #: que el usuario está buscando.
    failure_kind: str | None = None

    def __post_init__(self) -> None:
        # Las cuatro condiciones, y no dos (hallazgo CR-12). Seguían siendo
        # construibles un `resolved_auto` **sin** elegido -- que `store.save`
        # escribiría como un expediente resuelto sin ninguna fila de candidato,
        # dejando la invariante 4 sin nada que reproducir --, un `needs_choice`
        # sin alternativas que enseñar, y un `failure_kind` en un estado que no
        # es un fallo, que la base sí prohíbe (`0011`) y el modelo no.
        if self.chosen is not None and self.state is not ResolutionState.RESOLVED_AUTO:
            raise ValueError(
                "solo un resultado `resolved_auto` puede llevar candidato elegido: "
                f"llegó {self.state}"
            )
        if self.state is ResolutionState.RESOLVED_AUTO and self.chosen is None:
            raise ValueError(
                "un `resolved_auto` sin candidato elegido no significa nada: no hay "
                "decisión que reproducir (invariante 4)"
            )
        if self.chosen is not None and self.chosen.band is not Band.HIGH:
            raise ValueError(
                "invariante 2: no se asocia automáticamente fuera de banda Alta, "
                f"y este venía en {self.chosen.band}"
            )
        if self.state is ResolutionState.NEEDS_CHOICE and not self.alternatives:
            raise ValueError(
                "un `needs_choice` sin alternativas no da nada que elegir: si no "
                "hay candidatos, el estado es `no_candidates`"
            )
        if self.failure_kind is not None and self.state is not (
            ResolutionState.TRANSIENT_FAILURE
        ):
            raise ValueError(
                "`failure_kind` solo tiene sentido en un fallo transitorio: llegó "
                f"en {self.state}"
            )
