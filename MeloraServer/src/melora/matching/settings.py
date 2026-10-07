"""Umbrales y pesos del resolvedor: configuración, no constantes.

**Invariante 5** del contrato (§14), y no es una formalidad. Los valores de §6.3
y §13.1 son *hipótesis de partida sin datos*: se eligieron razonando sobre fades,
silencios finales y radio edits, no midiendo. El corpus que los calibraría está
aplazado por decisión del owner (D-60). Compilarlos como constantes convertiría
una hipótesis en una verdad que nadie podría revisar sin tocar código.

**El modo baseline, y hasta dónde llega de verdad.** ADR-0001 y §13 piden que
todo añadido de Melora se pueda apagar para comparar con el baseline.
`baseline_mode` apaga **la capa de decisión**: el umbral de duración, las
degradaciones, las bandas (todo pasa a Alta) y la guarda del segundo candidato.

**No apaga la capa de texto**, y conviene saberlo antes de interpretar una
medición: siguen activos la normalización laxa (NFKC, acentos, apóstrofes), el
parser de etiquetas de versión, la partición de artistas invitados y el léxico
negativo extendido y con frontera de palabra. Son los añadidos de §2.6 y §5.2
[MEL], están entretejidos en `text.py` y revertirlos sería otro resolvedor, no
una bandera.

Así que con `baseline_mode` activo la comparación es **«Melora con decisiones de
Downtify» frente a «Melora»**, no «Downtify» frente a «Melora». Lo señaló la
revisión de M11 (CR-5) porque el docstring anterior prometía lo segundo. Para
una calibración de umbrales (§15.4) sirve, que es para lo que existe; para medir
el efecto de la normalización, no.

Lo que **no** es configurable: la forma. Score acotado 0–100, por componentes,
explicable y registrable (§6.3). Eso es contrato, no ajuste.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class DurationThresholds:
    """§13.1. Δ en segundos entre la duración del objetivo y la del candidato.

    El baseline **no tiene umbral**: la duración solo puntúa, así que una versión
    de nueve minutos puede ganar frente a un objetivo de tres si es la única que
    pasa título y artista (§5.5). Esto es el añadido que lo corrige.
    """

    #: Hasta aquí, sin efecto: cabe un fade o un silencio final.
    exact_s: int = 3
    #: Hasta aquí se permite, pero ya no puede ser banda Alta.
    tolerated_s: int = 15
    #: Más allá, descarte duro... salvo la excepción de abajo.
    #:
    #: Los 15 s son una hipótesis elegida para cubrir masterizados distintos y
    #: para **detectar radio edits**, que suelen recortar 30 s o más.
    #: Alternativa a evaluar cuando haya corpus: un umbral relativo
    #: `max(5 s, 4 % de la duración)`, que trata mejor las pistas largas.

    #: Cuando ambos lados declaran la misma etiqueta sustantiva que justifica la
    #: diferencia -- una versión extendida, un directo --, el descarte sube hasta
    #: aquí. El resultado sigue sin poder ser Alta.
    same_version_tag_s: int = 60


@dataclass(frozen=True, slots=True)
class ScoreWeights:
    """§6.3. Máximos por componente; el total se recorta a 0–100.

    La ponderación es hipótesis. Lo que sí está razonado es el **orden**: título
    y artista pesan más que duración y álbum, porque son las dos señales que un
    humano usaría primero, y el desacuerdo de versión pesa en negativo mucho más
    que cualquier acierto en positivo, porque un directo no es la misma
    grabación por muy bien que case todo lo demás.
    """

    title_core_exact: int = 30
    title_core_prefix: int = 20

    artists_full: int = 25
    artists_primary: int = 18
    artists_secondary: int = 10

    duration_within_2s: int = 25
    duration_within_5s: int = 20
    duration_within_10s: int = 12
    duration_within_15s: int = 5

    album_match: int = 10
    album_absent: int = 5

    version_tags_match: int = 10
    #: Negativo y grande: un desacuerdo sustantivo debe poder tumbar un
    #: candidato que gane en todo lo demás.
    version_tags_conflict: int = -40

    explicitness_conflict: int = -15
    official_audio: int = 5


@dataclass(frozen=True, slots=True)
class BandThresholds:
    """§13.2. Cortes del score para Alta y Media.

    El corte exacto «se fija en arquitectura y pruebas y podrá ajustarse
    después» (D-33). Aquí está, ajustable.
    """

    high_min: int = 80
    medium_min: int = 55


@dataclass(frozen=True, slots=True)
class MatchingSettings:
    """Todo lo ajustable del resolvedor, en un sitio."""

    duration: DurationThresholds = field(default_factory=DurationThresholds)
    weights: ScoreWeights = field(default_factory=ScoreWeights)
    bands: BandThresholds = field(default_factory=BandThresholds)

    #: Cuántos candidatos se conservan para enseñar. §13.3.3 pide «los 3–5
    #: mejores»; se guardan 5 y M12 decide cuántos enseña.
    keep_candidates: int = 5

    #: Límites de las etapas de búsqueda (§3.2). El baseline usa 5 en la
    #: primera consulta, 10 en las siguientes y 20 al buscar álbumes; los dos
    #: primeros están **subidos a propósito** [MEL].
    #:
    #: **La justificación original era falsa, y conviene dejarlo escrito.** Dije
    #: que la grabación correcta de `Clandestino` había dejado de salir entre
    #: las diez primeras filas. No era eso: la puse en 185 s y dura 150 -- los
    #: 185 son los de una versión de otro artista --, así que la fila correcta
    #: sí estaba ahí y se rechazaba por duración. Subir el límite no arregló
    #: nada, y medirlo después confirmó que **no cambió la tasa**. El dato que
    #: lo sostiene, entonces, es sólo este: el orden de relevancia de YouTube
    #: Music cambia sin avisar, de un día para otro, y un corte en diez filas
    #: deja menos margen para ese movimiento que un corte en veinte.
    #:
    #: Se quedan subidos porque es la decisión del owner (D-113) y porque el
    #: coste es nulo, no porque se haya medido una mejora.
    #:
    #: **Subirlos no cuesta una petición más**: el límite es un parámetro de la
    #: misma llamada. Lo que cuesta es puntuar más filas, que es trabajo local.
    #: El adaptador además recorta a 100 (`_MAX_ROWS`), así que un valor
    #: desmedido no puede convertirse en una respuesta desmedida.
    #:
    #: Son configurables por la invariante 5, igual que los demás umbrales
    #: elegidos sin corpus. No lo eran, que es el mismo hueco que la revisión de
    #: M11 encontró con los pesos (CR-4).
    search_limit_primary: int = 10
    search_limit_fallback: int = 20
    search_limit_albums: int = 20

    #: §13.2: sin segundo candidato a menos de esto con etiqueta sustantiva
    #: distinta. Evita dar por buena una elección cuando hay un empate real
    #: entre un estudio y un directo.
    runner_up_margin: int = 5

    #: Vuelve al comportamiento de Downtify para poder comparar (D-60, §13).
    #: Apaga el umbral de duración y las degradaciones, y todo lo que pase los
    #: filtros se considera banda Alta.
    baseline_mode: bool = False

    #: D-108. Apagarlo devuelve la etapa E a su forma original: álbum aceptado
    #: solo por título, primera pista cuyo título encaje, sin mirar artista,
    #: duración ni disponibilidad. Existe por el mismo motivo que
    #: `baseline_mode`: para poder medir qué cambia.
    verify_album_rescue: bool = True
