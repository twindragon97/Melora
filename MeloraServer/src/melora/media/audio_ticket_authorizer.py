"""Autoriza una petición de bytes de audio presentada con un MediaTicket.

Junta las dos mitades que ADR-0006 §9 separa: la firma y el alcance
(`verify_media_ticket`, sin base de datos) y la sesión viva
(`MediaSessionLiveness`, con ella). Va **siempre en la aplicación** y antes de
resolver el rango (ADR-0006 §9.6, ADR-0008 §5.2): un proxy que cacheara por
URL serviría bytes a quien ya no puede oírlos.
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


class AudioTicketAuthorizer:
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
        self, ticket: str, *, asset_id: str, profile: str
    ) -> MediaTicketVerification:
        """Los `claims` si el ticket es de este asset y perfil y su sesión vive.

        `asset_id` es el de la ruta; se pasa a su forma canónica (`str(UUID)`
        en minúsculas) para compararlo con el `rid` firmado, que se emitió así:
        el mismo asset escrito en mayúsculas o sin guiones sigue siendo el mismo.
        """
        keyring = self._keyring_provider()
        verified = verify_media_ticket(
            keyring,
            ticket,
            expected_resource=MediaResource.AUDIO,
            expected_resource_id=_canonical_asset_id(asset_id),
            expected_profile=profile,
            now=self._now(),
        )
        if isinstance(verified, MediaTicketRejected):
            return verified
        return await self._liveness.require_alive(verified)


def _canonical_asset_id(asset_id: str) -> str:
    try:
        return str(UUID(asset_id))
    except ValueError:
        return asset_id
