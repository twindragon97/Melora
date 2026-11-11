"""Cuerpo del evento `admin.downloads_account.changed` (M24c-4 S5c, spec m24c §4.3).

Es el cuerpo del `GET` de la ficha, leído sin sesión HTTP y con la carátula **sin firmar**: la firma
lleva sesión, nonce y caducidad, así que un cuerpo no serviría para varias sesiones. Vive aquí, y no en
`interfaces`, para que `realtime` lo reciba inyectado sin importar `interfaces`.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from melora.acquisition.admin_queue_account import AdminAccountQueueReader, admin_account_queue_body
from melora.media.artwork_refs import ArtworkRef, ArtworkRefs

if TYPE_CHECKING:
    from melora.realtime.progress_cache import ProgressCache


def _unsigned(ref: ArtworkRef | None) -> dict[str, object] | None:
    # Misma forma que `download_artwork.unsigned_artwork` (los eventos de descargas).
    if ref is None:
        return None
    return {
        "artwork_id": str(ref.artwork_id),
        "state": ref.state,
        "blurhash": ref.blurhash,
        "inherited": ref.inherited,
    }


class AdminAccountEventReader:
    def __init__(
        self, reader: AdminAccountQueueReader, refs: ArtworkRefs, progress_cache: ProgressCache | None
    ) -> None:
        self._reader = reader
        self._refs = refs
        self._progress_cache = progress_cache

    async def read(self, account_id: uuid.UUID) -> dict[str, object] | None:
        detail = await self._reader.read(account_id)
        if detail is None:
            return None
        track_ids = list(dict.fromkeys(job.track_id for job in detail.jobs))
        refs = await self._refs.resolve_for_tracks(track_ids) if track_ids else {}
        return admin_account_queue_body(
            detail,
            progress_cache=self._progress_cache,
            artwork_of=lambda track_id: _unsigned(refs[track_id].track) if track_id in refs else None,
        )
