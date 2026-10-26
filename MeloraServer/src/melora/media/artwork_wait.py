"""Espera acotada a las miniaturas de una respuesta (m27-artwork §1.9, S10, [DA-2]).

Se llama **después** de resolver las carátulas y **antes** de serializar, fuera de
cualquier transacción: la única lectura (las fuentes de las miniaturas) devuelve su
conexión antes de empezar a esperar (R-M1).

Las peticiones **no se cancelan** al agotarse el presupuesto: se espera con
`asyncio.wait(timeout=...)`, nunca con `wait_for`, que cancelaría el futuro del
paso 1 y con él el trabajo que el escritor de BlurHash guardará después.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Protocol
from uuid import UUID

import httpx

from melora.media.artwork_ingest import thumbnail_url
from melora.media.artwork_models import ArtworkKind
from melora.media.artwork_refs import ArtworkRef
from melora.media.artwork_store import ThumbnailSource
from melora.media.artwork_virtual import is_virtual_artwork_id
from melora.media.image_host_limiter import ImageHostLimiter, ImageSlotClass
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

WAIT_BUDGET_SECONDS: Final = 0.4
MAX_WAIT_ROWS: Final = 24
MAX_PARALLEL_THUMBNAILS: Final = 8


class ThumbnailSources(Protocol):
    async def thumbnail_sources(
        self, artwork_ids: Sequence[UUID]
    ) -> dict[UUID, ThumbnailSource]: ...


class ThumbnailRequests(Protocol):
    def request_thumbnail(
        self,
        *,
        session_id: str,
        artwork_id: UUID,
        source_url_canonical: str,
        kind: ArtworkKind,
    ) -> asyncio.Future[str | None]: ...

    def has_failed_recently(self, artwork_id: UUID) -> bool: ...


@dataclass(frozen=True, slots=True)
class _Row:
    artwork_id: UUID
    source: ThumbnailSource


class ArtworkWait:
    def __init__(
        self,
        *,
        sources: ThumbnailSources,
        ingest: ThumbnailRequests,
        limiter: ImageHostLimiter,
        budget_seconds: float = WAIT_BUDGET_SECONDS,
        max_rows: int = MAX_WAIT_ROWS,
        max_parallel: int = MAX_PARALLEL_THUMBNAILS,
    ) -> None:
        self._sources = sources
        self._ingest = ingest
        self._limiter = limiter
        self._budget_seconds = budget_seconds
        self._max_rows = max_rows
        self._max_parallel = max_parallel

    async def blurhashes_within_budget(
        self, session_id: str, refs: Sequence[ArtworkRef | None]
    ) -> dict[UUID, str]:
        """Los BlurHash que llegan a tiempo, por `artwork_id`. Las demás filas siguen en
        segundo plano y su aviso llega por `artwork.changed`.

        El tope por sesión (M5) lo aplica `request_thumbnail`: pasado el tope devuelve un
        futuro ya resuelto a `None`, y aquí esa fila simplemente no aporta BlurHash.
        """
        candidates = self._candidates(refs)
        if not candidates:
            return {}
        try:
            sources = await self._sources.thumbnail_sources(candidates)
        except DatabaseUnavailableError:
            logger.warning("artwork: sin fuentes de miniatura, la respuesta no espera")
            return {}
        rows = deque(_Row(artwork_id, sources[artwork_id]) for artwork_id in candidates if artwork_id in sources)
        return await self._run(session_id, rows)

    def _candidates(self, refs: Sequence[ArtworkRef | None]) -> list[UUID]:
        """Las `pending` sin BlurHash y sin fallo reciente, sin repetir; las primeras N.

        Un `V` (D-252) no tiene fuente que pedir: se descarta antes del tope para que no
        ocupe un hueco de las filas reales."""
        wanted: dict[UUID, None] = {}
        for ref in refs:
            if ref is None or ref.state != "pending" or ref.blurhash is not None:
                continue
            if is_virtual_artwork_id(ref.artwork_id):
                continue
            if ref.artwork_id in wanted or self._ingest.has_failed_recently(ref.artwork_id):
                continue
            wanted[ref.artwork_id] = None
        return list(wanted)[: self._max_rows]

    async def _run(self, session_id: str, rows: deque[_Row]) -> dict[UUID, str]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._budget_seconds
        in_flight: dict[asyncio.Future[str | None], UUID] = {}
        arrived: dict[UUID, str] = {}
        while True:
            while rows and len(in_flight) < self._max_parallel:
                row = rows.popleft()
                has_slot = self._has_thumbnail_slot(row.source)
                future = self._request(session_id, row)
                # Sin hueco ahora la miniatura sigue en la cola, pero esta respuesta no la espera.
                if has_slot:
                    in_flight[future] = row.artwork_id
            remaining = deadline - loop.time()
            if not in_flight or remaining <= 0:
                break
            done, _ = await asyncio.wait(
                in_flight, timeout=remaining, return_when=asyncio.FIRST_COMPLETED
            )
            for future in done:
                blurhash = future.result()
                artwork_id = in_flight.pop(future)
                if blurhash is not None:
                    arrived[artwork_id] = blurhash
        # Lo que no cupo en el presupuesto se encola igualmente, sin esperarlo.
        for row in rows:
            self._request(session_id, row)
        return arrived

    def _request(self, session_id: str, row: _Row) -> asyncio.Future[str | None]:
        return self._ingest.request_thumbnail(
            session_id=session_id,
            artwork_id=row.artwork_id,
            source_url_canonical=row.source.source_url_canonical,
            kind=row.source.kind,
        )

    def _has_thumbnail_slot(self, source: ThumbnailSource) -> bool:
        url = thumbnail_url(source.source_url_canonical, source.kind)
        return self._limiter.has_slot_now(ImageSlotClass.THUMBNAIL, httpx.URL(url).host)


def apply_blurhashes(ref: ArtworkRef | None, blurhashes: Mapping[UUID, str]) -> ArtworkRef | None:
    """La misma referencia con el BlurHash que llegó a tiempo; el estado sigue `pending`."""
    if ref is None or ref.artwork_id not in blurhashes:
        return ref
    return ArtworkRef(ref.artwork_id, ref.state, blurhashes[ref.artwork_id], ref.inherited)
