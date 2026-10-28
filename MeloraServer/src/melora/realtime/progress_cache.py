"""Caché en memoria del último punto de progreso de cada descarga (M19 S6b, spec §1.4).

El progreso en vuelo llega por `NOTIFY melora_progress` y no se persiste en cada
tick; las lecturas lo sirven desde aquí. Es un dato **de presentación**: nada
de lo que hay en la caché decide autorización ni visibilidad, y quien lo sirva
debe haber releído antes el job (y comprobado su dueño) en la base.

`NOTIFY` no está autenticado, así que quien tenga `CONNECT` puede inventar
avisos con `job_id` arbitrarios. La caché está acotada por tamaño para que eso
no haga crecer la memoria sin límite.
"""

from __future__ import annotations

import time
import uuid
from collections import OrderedDict
from collections.abc import Callable

from melora.realtime.listener import ProgressNotice

# Un worker descarga pocas pistas a la vez; mil entradas cubren de sobra los
# jobs `downloading` reales y limitan el daño de un flujo de avisos falsos.
MAX_CACHED_JOBS = 1024

# El worker numera sus avisos de uno en uno; un salto mayor dentro del mismo
# intento es un aviso inventado que, de guardarse, haría rechazar todos los
# avisos reales de ese intento por tener un `seq` menor (A8-H1).
MAX_SEQ_JUMP = 10_000


class ProgressCache:
    """`job_id -> último punto`; gana el mayor `(attempt_no, seq)`.

    Una entrada ausente equivale a un nulo, que es menor que cualquier punto.
    Cuando la caché está llena se expulsa la entrada que lleva más tiempo sin
    actualizarse.
    """

    def __init__(
        self, *, max_entries: int = MAX_CACHED_JOBS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        if max_entries < 1:
            raise ValueError("max_entries debe ser al menos 1")
        self._max_entries = max_entries
        self._clock = clock
        self._points: OrderedDict[uuid.UUID, ProgressNotice] = OrderedDict()
        self._arrivals: dict[uuid.UUID, float] = {}

    def __len__(self) -> int:
        return len(self._points)

    def update(self, notice: ProgressNotice) -> bool:
        """Guarda el punto si es estrictamente más nuevo que el que hay.

        Devuelve si se guardó. Un aviso repetido o atrasado (otro intento
        anterior, o un `seq` menor) no pisa nada, y tampoco uno del mismo
        intento cuyo `seq` salta más de `MAX_SEQ_JUMP` sobre el guardado.
        """
        current = self._points.get(notice.job_id)
        if current is not None:
            if (notice.attempt_no, notice.seq) <= (current.attempt_no, current.seq):
                return False
            if (
                notice.attempt_no == current.attempt_no
                and notice.seq - current.seq > MAX_SEQ_JUMP
            ):
                return False
        self._points[notice.job_id] = notice
        self._points.move_to_end(notice.job_id)
        self._arrivals[notice.job_id] = self._clock()
        while len(self._points) > self._max_entries:
            expelled, _ = self._points.popitem(last=False)
            self._arrivals.pop(expelled, None)
        return True

    def get(self, job_id: uuid.UUID) -> ProgressNotice | None:
        return self._points.get(job_id)

    def age_of(self, job_id: uuid.UUID) -> float | None:
        """Segundos desde que llegó el aviso guardado; `None` si no hay (M16 §1.2)."""
        arrived = self._arrivals.get(job_id)
        return None if arrived is None else self._clock() - arrived

    def discard(self, job_id: uuid.UUID) -> None:
        """Borra la entrada. Lo llama quien lee el job y lo ve fuera de
        `downloading`: a partir de ahí el valor definitivo está en la base."""
        self._points.pop(job_id, None)
        self._arrivals.pop(job_id, None)
