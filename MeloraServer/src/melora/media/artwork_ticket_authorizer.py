"""Autoriza una petición de bytes de carátula presentada con un MediaTicket.

Gemelo de `audio_ticket_authorizer.py` (M27 §1.8): firma y alcance sin base de
datos (`verify_media_ticket` con `MediaResource.ARTWORK`) y después la sesión
viva, **en cada petición** (Aud-C7). A diferencia del audio no exige
`playback.use`: ver una portada no es reproducir.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from uuid import UUID

from melora.media.session_liveness import MediaSessionLiveness
from melora.media.ticket import (
    MediaResource,
    MediaTicketRejected,
    MediaTicketVerification,
    verify_media_ticket,
)
from melora.platform.keyring import Keyring


class ArtworkTicketAuthorizer:
    def __init__(
        self,
        *,
        keyring_provider: Callable[[], Keyring],
        liveness: MediaSessionLiveness,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._keyring_provider = keyring_provider
        self._liveness = liveness
        self._now = clock or (lambda: datetime.now(timezone.utc))

    async def authorize(
        self, ticket: str, *, artwork_id: str, profile: str
    ) -> MediaTicketVerification:
        """Los `claims` si el ticket es de esta carátula y su sesión vive.

        `profile` es el de la ruta; el ticket de carátula vale para todos, así
        que `verify_media_ticket` no lo compara.
        """
        verified = verify_media_ticket(
            self._keyring_provider(),
            ticket,
            expected_resource=MediaResource.ARTWORK,
            expected_resource_id=_canonical_artwork_id(artwork_id),
            expected_profile=profile,
            now=self._now(),
        )
        if isinstance(verified, MediaTicketRejected):
            return verified
        return await self._liveness.require_session_alive(verified)


def _canonical_artwork_id(artwork_id: str) -> str:
    try:
        return str(UUID(artwork_id))
    except ValueError:
        return artwork_id
