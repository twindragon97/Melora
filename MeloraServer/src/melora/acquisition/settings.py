"""La cuota de solicitudes activas por usuario (D-57), configuración y no constante.

ADR-0005 §5.7: *"Configurable a nivel de servidor. No hay ningún valor rígido en
código."* `max_active_requests_per_user` es `None` cuando el operador no lo ha
fijado, y `None` significa **sin cuota**, no "cero" ni un límite inventado por
este código. Inventar un número aquí convertiría una decisión de producto que
todavía no se ha tomado en un hecho silencioso.

Aparte de `platform/config.py` por el mismo motivo que `matching/settings.py`:
el dominio declara la forma del ajuste; `platform/config.py` sabe leer
variables de entorno.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class PreferredSourceFormat(StrEnum):
    """`acquisition.preferred_source_format` (ADR-0008 §4.4): **qué stream se
    pide a la fuente**, no una conversión posterior (D-69 la prohíbe).

    `AAC` significa AAC-LC en M4A (`mp4a.40.2`), no "cualquier M4A": YouTube
    ofrece también HE-AAC a 49 kbps (formato `139`), que es M4A pero no es lo
    que el owner quiere en la pool.
    """

    #: El mejor stream de audio nativo que ofrezca la fuente, sea cual sea.
    AUTO = "auto"
    OPUS = "opus"
    AAC = "aac"


@dataclass(frozen=True, slots=True)
class AcquisitionSettings:
    """Todo lo ajustable del pipeline de admisión, en un sitio."""

    #: `None` = sin cuota. Un entero fija el máximo de solicitudes **activas**
    #: (ADR-0005 §5.7, tabla de "Activas"): `job_requester.state = 'active'`
    #: sobre un job no terminal. Las diferidas, históricas y lo que ya está
    #: `available` nunca cuentan.
    max_active_requests_per_user: int | None = None
    #: Valor de fábrica `aac` desde el 2026-10-12 (ADR-0008 §4.4, cierre de
    #: D-70): el owner pidió un formato unificado por la variedad de
    #: dispositivos cliente. Sólo afecta a descargas futuras; no reescribe la
    #: pool.
    preferred_source_format: PreferredSourceFormat = PreferredSourceFormat.AAC


@dataclass(frozen=True, slots=True)
class WorkerBackoffSettings:
    """ADR-0005 §8: cómo se calcula la espera antes del siguiente intento.

    A diferencia de `max_active_requests_per_user`, el ADR sí da valores de
    arranque concretos para éstos ("30 s × 2^(n-1) ... techo 30 min ... suelo
    de 5 min para `rate_limited`"), así que no hay motivo para dejarlos sin
    valor por defecto como hace la cuota -- el ADR mismo los fija, y lo que
    queda abierto a nivel de operador es poder *cambiarlos*, no inventarlos.
    """

    #: Base del exponencial, en segundos. `base_seconds * 2**(attempt_no - 1)`.
    base_seconds: float = 30.0
    #: Techo del exponencial, antes del jitter y antes del suelo de
    #: `rate_limited`.
    cap_seconds: float = 1800.0
    #: Fracción de jitter simétrico sobre el valor ya topado (±20 % por
    #: defecto). Existe para que varios jobs que fallaron a la vez (p. ej. un
    #: corte de red) no reintenten todos en el mismo instante exacto.
    jitter_fraction: float = 0.2
    #: Suelo que sólo se aplica a `FailureClass.RATE_LIMITED` (ADR-0005 §8):
    #: el origen pidió explícitamente que se baje el ritmo, así que un backoff
    #: corto por haber fallado en el primer intento sería ignorar esa señal.
    rate_limited_floor_seconds: float = 300.0


@dataclass(frozen=True, slots=True)
class WorkerSettings:
    """Todo lo ajustable del bucle del worker (ADR-0005 §9), en un sitio.

    Mismo patrón que `AcquisitionSettings`: el dominio declara la forma,
    `platform/config.py` sabe leer el entorno.
    """

    #: Cuánto dura un lease antes de considerarse vencido. ADR-0005 §9: valor
    #: de arranque 120 s.
    lease_ttl_seconds: float = 120.0
    #: Cada cuánto el worker renueva su propio lease mientras descarga.
    #: ADR-0005 §9: valor de arranque 30 s (`lease_ttl / 4`).
    heartbeat_interval_seconds: float = 30.0
    #: Cuánto espera el worker antes de volver a mirar la cola cuando no
    #: encontró ningún job reclamable. No lo fija el ADR citado (que habla de
    #: reclamación y lease, no de la espera entre sondeos de un worker sin
    #: trabajo); 5 s es una decisión de este implementador, configurable como
    #: el resto, señalada aquí para que se revise si hace falta `NOTIFY/LISTEN`
    #: en vez de sondeo (service.py ya dejó esa puerta abierta sin resolver).
    job_poll_interval_seconds: float = 5.0
    #: Jobs que un proceso del worker descarga a la vez (ADR-0028 §7). Es el
    #: número de tareas del proceso; el tope de la instancia lo fija
    #: `max_parallel_jobs` en la base, no `slots × procesos`.
    worker_slots: int = 1
    #: Tope de intentos (ADR-0005 §8): valor de arranque 5.
    max_attempts: int = 5
    #: Tope de recuperaciones por lease vencido antes de `poison` (ADR-0005
    #: §8): valor de arranque 3.
    max_lease_recoveries: int = 3
    #: Progreso acotado (ADR-0005 §11, D-224): como mucho una escritura cada
    #: medio segundo...
    progress_min_interval_seconds: float = 0.5
    #: ...o cada punto porcentual, lo que ocurra antes.
    progress_min_percent_step: float = 1.0
    #: Plazo global **por intento** alrededor de `AudioSource.acquire()`
    #: (hallazgo de revisión de código, `m13-download.md` §4.6 corregido el
    #: 2026-10-12): `--socket-timeout 30` de `youtube_music_audio.py` es por
    #: socket, no global, así que un yt-dlp colgado (no un error, un proceso
    #: que simplemente no avanza) mantenía el job vivo indefinidamente -- el
    #: *heartbeat* renueva el lease mientras el proceso del worker viva, sin
    #: mirar si la descarga avanza. Y como `run_forever` procesa **un job a
    #: la vez**, eso detenía la cola entera de la instancia, no sólo ese job.
    #:
    #: 600 s (10 min) de arranque: una canción se baja en segundos, incluso
    #: contando los reintentos internos de yt-dlp (`--retries 10
    #: --socket-timeout 30` ya puede gastar varios minutos solo reconectando
    #: antes de bajar el primer byte), así que un plazo de minutos acota el
    #: caso peor sin estorbar al caso normal. Al agotarse se clasifica
    #: `TRANSIENT` (reintentable): un cuelgue puede ser pasajero, y si se
    #: repite, los reintentos se agotan y el job acaba terminal por el
    #: camino normal -- igual que el 403 anti-bot (m13-download.md §4.5.1).
    #:
    #: Refinamiento futuro, deliberadamente no resuelto aquí: detección de
    #: estancamiento (sin progreso durante N intervalos ⇒ abortar) es más
    #: precisa que un plazo fijo -- distingue «lento» de «colgado», cosa que
    #: un plazo global no hace -- pero añade estado que seguir entre
    #: heartbeats. Un plazo global ya acota el peor caso, que es lo urgente.
    acquire_timeout_seconds: float = 600.0
    backoff: WorkerBackoffSettings = field(default_factory=WorkerBackoffSettings)
