"""Cola acotada de un stream `GET /events` (M19 S9a, spec m19 §1.6).

Es el `Subscriber` que el stream da al hub. `deliver` es síncrono y no puede
bloquear ni lanzar (lo llama la tarea del hub para todos sus suscriptores), así
que un cliente lento no frena a los demás: lo que no cabe se descarta con una
regla que el cliente sabe recuperar.

- `download.progress` se **fusiona por `job_id`**: gana el último y pasa al final
  de la cola (R12-B3). Perder un progreso intermedio es inocuo (el siguiente lo
  sustituye); por eso, con la cola llena, un progreso de un job nuevo se
  descarta sin más.
- Un `downloads.changed` que no cabe **no se puede perder** (el cliente
  quedaría con filas viejas): se vacía la cola y se pide una foto nueva
  (`snapshot_wanted`). Mientras la foto no llega se descarta todo lo que
  entra, porque es anterior a ella.
- Una `downloads.snapshot` sustituye todo lo que hubiera en la cola.

La foto la pide el bucle del stream al hub (`UserHub.resend_snapshot`): aquí no
hay E/S.
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass

from melora.realtime.hub import (
    ARTWORK_CHANGED,
    DOWNLOAD_PROGRESS,
    DOWNLOADS_SNAPSHOT,
    LASTFM_LOVED_SYNC_CHANGED,
    LASTFM_SCROBBLING_CHANGED,
    PERSONALIZATION_INVALIDATED,
    PERSONALIZATION_STATUS_CHANGED,
    PLAYLIST_IMPORT_CHANGED,
    HubEvent,
)

STREAM_QUEUE_CAPACITY = 100


@dataclass(slots=True, eq=False)
class _Slot:
    event: HubEvent


class StreamQueue:
    # Sin `eq` por valor: `UserHub.remove_subscriber` usa `list.remove`.
    def __init__(self, capacity: int = STREAM_QUEUE_CAPACITY) -> None:
        self._capacity = capacity
        self._slots: deque[_Slot] = deque()
        self._progress_slots: dict[str, _Slot] = {}
        self._snapshot_wanted = False
        self._wakeup = asyncio.Event()

    def __len__(self) -> int:
        return len(self._slots)

    @property
    def snapshot_wanted(self) -> bool:
        """El `changed` que no cupo dejó al cliente sin base: falta una foto."""
        return self._snapshot_wanted

    def deliver(self, event: HubEvent) -> None:
        if event.type == DOWNLOADS_SNAPSHOT:
            self._slots.clear()
            self._progress_slots.clear()
            self._snapshot_wanted = False
            self._append(event)
        elif self._snapshot_wanted:
            return
        elif event.type in (
            ARTWORK_CHANGED,
            PLAYLIST_IMPORT_CHANGED,
            LASTFM_SCROBBLING_CHANGED,
            LASTFM_LOVED_SYNC_CHANGED,
            PERSONALIZATION_STATUS_CHANGED,
            PERSONALIZATION_INVALIDATED,
        ):
            # Efímeros y sin repetición: con la cola llena se descartan, nunca piden una foto de
            # descargas (el cliente recurre a la renovación, al fetch-through o, en las
            # importaciones, a releer las activas al reconectar).
            if len(self._slots) >= self._capacity:
                return
            self._append(event)
        elif event.type == DOWNLOAD_PROGRESS:
            self._deliver_progress(event)
        elif len(self._slots) >= self._capacity:
            self._overflow()
        else:
            self._append(event)
        self._wakeup.set()

    def pop(self) -> HubEvent | None:
        if not self._slots:
            return None
        slot = self._slots.popleft()
        if slot.event.type == DOWNLOAD_PROGRESS:
            self._progress_slots.pop(str(slot.event.data.get("job_id")), None)
        return slot.event

    async def wait_for_activity(self) -> None:
        """Vuelve cuando hay algo que sacar o una foto que pedir."""
        while not self._slots and not self._snapshot_wanted:
            self._wakeup.clear()
            await self._wakeup.wait()

    def _append(self, event: HubEvent) -> None:
        slot = _Slot(event)
        self._slots.append(slot)
        if event.type == DOWNLOAD_PROGRESS:
            self._progress_slots[str(event.data.get("job_id"))] = slot

    def _deliver_progress(self, event: HubEvent) -> None:
        existing = self._progress_slots.get(str(event.data.get("job_id")))
        if existing is not None:
            # Al final de la cola, no en el hueco del primero: ahí podría adelantar
            # al `downloads.changed` que introduce su intento (R12-B3).
            self._slots.remove(existing)
            self._append(event)
        elif len(self._slots) < self._capacity:
            self._append(event)

    def _overflow(self) -> None:
        # Sólo llega aquí un evento que no es ni foto ni progreso (`downloads.changed`).
        self._slots.clear()
        self._progress_slots.clear()
        self._snapshot_wanted = True

