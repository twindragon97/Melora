"""El puerto `AudioSource`: lo que la adquisición necesita de una fuente de audio.

ADR-0002 §2.2 y `docs/specifications/m13-download.md` §4. Este módulo define
**qué ve Melora** de una fuente de audio; `youtube_music_audio.py` traduce.
Misma regla de frontera que `catalog.py` (AT-10, que vigila el confinamiento
de proveedores): **ningún tipo, campo crudo ni excepción de yt-dlp cruza esta
frontera**.

**Por qué `probe`/`acquire` reciben `video_id` y no `(track_id, variant_key)`
tal cual los cita ADR-0002 §2.2.** Ese seudocódigo describe qué tiene *quien
llama* -- la identidad de Melora --, no los parámetros exactos de cada
implementación concreta. Resolver `track_id`+`variant_key` a un identificador
del proveedor es trabajo de la resolución de identidad (ADR-0001 §5.1,
`track_recording`), que vive en la base de datos y a la que este adaptador
-- igual que `youtube_music.py` -- no tiene ni debe tener acceso. Quien
orquesta el job (fuera de este encargo) hace esa resolución antes de llamar
aquí. `MusicCatalogProvider` ya se permite esta misma libertad frente a su
ADR (p. ej. `getTrackCandidates(descriptor)` se volvió `search_tracks`), así
que no es un precedente nuevo.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from melora.acquisition.models import FailureClass, SchedulerOutcome
from melora.providers.errors import ProviderError


@dataclass(frozen=True, slots=True)
class AudioSourceCapabilities:
    """ADR-0002 §2.2: qué sabe hacer una `AudioSource` concreta.

    v1 solo tiene `YouTubeMusicAudioSource` (remota). `LocalLibrarySource`
    (D-16) queda fuera de v1; cuando exista, declarará `local_scan=True` y
    `remote_acquisition=False`.
    """

    remote_acquisition: bool
    local_scan: bool
    #: Si la fuente mide y devuelve metadatos técnicos reales (codec, bitrate,
    #: sample rate, canales). Hoy en `False`: la medición con `ffprobe` y la
    #: validación de "un solo stream de audio" (m13-download.md §4.2 y §5)
    #: son la publicación atómica, un encargo aparte de éste. Ver el
    #: docstring de `AcquiredAudio`.
    provides_technical_metadata: bool


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """Lo que `probe()` puede decir sin descargar un byte (m13-download.md §4.5).

    `available=False` es una respuesta legítima -- el vídeo no existe o el id
    está mal formado --, igual que `CandidateTrack.available` en `catalog.py`.
    Se distingue de un fallo porque un fallo **lanza** `AudioSourceError`:
    `probe` no puede determinar disponibilidad cuando el problema es de red o
    cuando yt-dlp dice algo que no se reconoce, y en esos dos casos mentir con
    `False` sería peor que no responder.
    """

    available: bool
    #: `None` cuando no se sabe (vídeo no disponible, o el propio yt-dlp no la
    #: da). No es lo mismo que cero: ver `catalog.CandidateTrack.duration_s`.
    duration_s: int | None = None


@dataclass(frozen=True, slots=True)
class AcquisitionProgress:
    """Un punto del progreso, medido por la fuente -- nunca inventado por quien
    llama (D-37). Cualquier campo es `None` cuando yt-dlp no lo sabe todavía
    (el literal `NA`); un `None` convertido a `0` sería una barra de progreso
    que miente.
    """

    downloaded_bytes: int | None
    #: `progress.total_bytes` si yt-dlp ya lo sabe con certeza, si no
    #: `progress.total_bytes_estimate`. Ningún consumidor necesita distinguir
    #: el valor exacto de la estimación todavía; si llega a necesitarlo, se
    #: separan los dos campos entonces.
    total_bytes: int | None
    speed_bps: float | None
    eta_s: int | None


#: Se invoca de forma síncrona, una vez por línea `PROG|...` que emite el
#: subproceso. Si algún día hace falta que el callback sea asíncrono (p. ej.
#: para persistir cada punto en base de datos sin bloquear el bucle), se
#: cambia este alias y la firma de `acquire`; hoy no hay ningún consumidor que
#: lo necesite.
OnProgress = Callable[[AcquisitionProgress], None]


@dataclass(frozen=True, slots=True)
class AcquisitionRequest:
    """Lo mínimo que `acquire()` necesita para traer un fichero.

    No es la fila de `acquisition_job` (ADR-0005 §1): esa fila tiene columnas
    de máquina de estados, reintentos y lease que no son asunto de la fuente
    de audio. `destination_dir` es un directorio de trabajo **temporal**; la
    ruta final del asset publicado la decide la publicación atómica, que es
    un encargo aparte de éste (m13-download.md §5: "rename antes que
    state=available").
    """

    video_id: str
    destination_dir: Path


@dataclass(frozen=True, slots=True)
class AcquiredAudio:
    """El resultado de una adquisición satisfactoria.

    Solo lleva `file_path` hoy. `AudioSourceCapabilities.provides_technical_metadata`
    es `False` precisamente porque este tipo **todavía no** lleva los
    metadatos medidos (codec, bitrate, sample_rate, canales) que ADR-0002
    §2.2 pide del puerto: esa medición es con `ffprobe`, sobre el fichero ya
    descargado, y es responsabilidad de la publicación atómica, deliberadamente
    fuera de este encargo. Afirmar aquí que el tipo ya los lleva sería mentir
    sobre lo que el código hace.
    """

    file_path: Path


class AudioSourceError(ProviderError):
    """Fallo de una `AudioSource`, ya clasificado con `FailureClass` (ADR-0005 §8).

    A diferencia de `providers/errors.py`, que modela la taxonomía con una
    jerarquía de tipos (`UpstreamUnavailable`, `RateLimited`, `UpstreamChanged`),
    aquí la clase va como **dato** (`failure_class`) y no como tipo: quien
    clasifica el fallo (`youtube_music_audio._classify_stderr`) ya calculó la
    respuesta correcta a partir de `stderr`, y no hay ningún consumidor hoy
    que necesite distinguir por `except` en vez de por este atributo. Si
    apareciera uno, se puede añadir una jerarquía entonces sin romper nada:
    `AudioSourceError` seguiría siendo la base.
    """

    def __init__(
        self,
        message: str,
        *,
        failure_class: FailureClass,
        scheduler_outcome: SchedulerOutcome = SchedulerOutcome.NEUTRAL,
    ) -> None:
        super().__init__(message)
        self.failure_class = failure_class
        #: Señal al freno de instancia (ADR-0028 §4.1). Va aparte de la clase
        #: porque `bot_check` y `rate_limited` no se distinguen por ella.
        self.scheduler_outcome = scheduler_outcome


class AudioSource(Protocol):
    """Lo que la adquisición necesita de una fuente de audio. Nada más.

    `Protocol`, igual que `MusicCatalogProvider`, para que un doble de pruebas
    no tenga que heredar de nada (`matching-baseline.md` §6 ya sentó ese
    precedente para el otro puerto).

    Todos los métodos pueden lanzar `AudioSourceError` o su base `ProviderError`.
    Ninguno devuelve un resultado vacío/falso para decir "falló": esa confusión
    es justo lo que la regla 4 de ADR-0002 §5 prohíbe.
    """

    @property
    def capabilities(self) -> AudioSourceCapabilities:
        """Qué sabe hacer esta fuente concreta."""
        ...

    async def probe(self, video_id: str) -> ProbeResult:
        """Disponibilidad y duración, sin descargar nada (m13-download.md §4.5)."""
        ...

    async def acquire(
        self, request: AcquisitionRequest, on_progress: OnProgress | None = None
    ) -> AcquiredAudio:
        """Descarga el audio y devuelve dónde quedó.

        `on_progress`, si se da, se llama una vez por cada punto de progreso
        que yt-dlp emite. Puede no darse: un `probe` o una reconciliación de
        arranque no necesitan reportar progreso a nadie.
        """
        ...
