"""Carátulas de una respuesta: resolver, firmar y anotar el acceso (M27 spec §1.6, S8b).

`ArtworkServing` vive una vez por proceso. Por petición produce un `RequestArtwork`,
que lleva el **firmante de esa sesión** (R-M6): el cuerpo que sale de ahí depende del
usuario y de la sesión, así que no se guarda en ninguna caché compartida.

Una consulta por tipo de entidad (pistas, álbumes, artistas) y por respuesta; nunca una
por fila. `last_accessed_at` se escribe después de responder (`BackgroundTask`).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import UUID

from starlette.background import BackgroundTask

from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.track_row import artwork_object
from melora.media.artwork_refs import ArtworkRef, ArtworkRefs, ArtworkSigner, TrackArtworkRefs
from melora.platform.errors import ConfigurationError, DatabaseUnavailableError
from melora.platform.keyring import Keyring

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RequestArtwork:
    """Las carátulas ya resueltas de una respuesta y quién las firma."""

    signer: ArtworkSigner
    tracks: dict[UUID, TrackArtworkRefs] = field(default_factory=dict)
    albums: dict[UUID, ArtworkRef | None] = field(default_factory=dict)
    artists: dict[UUID, ArtworkRef | None] = field(default_factory=dict)

    def album_artwork(self, album_id: UUID) -> dict[str, object] | None:
        return artwork_object(self.albums.get(album_id), self.signer)

    def artist_artwork(self, artist_id: UUID) -> dict[str, object] | None:
        return artwork_object(self.artists.get(artist_id), self.signer)

    def served_ids(self) -> list[UUID]:
        """Los ids de carátula de todo lo resuelto, sin repetir, para `touch`."""
        ids: dict[UUID, None] = {}
        refs: list[ArtworkRef | None] = [*self.albums.values(), *self.artists.values()]
        for track_refs in self.tracks.values():
            refs.extend((track_refs.track, track_refs.album))
        for ref in refs:
            if ref is not None:
                ids[ref.artwork_id] = None
        return list(ids)


class ArtworkServing:
    def __init__(
        self,
        refs: ArtworkRefs,
        keyring_provider: Callable[[], Keyring],
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._refs = refs
        self._keyring_provider = keyring_provider
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    async def load(
        self,
        session: AuthenticatedSession,
        *,
        track_ids: Sequence[UUID] = (),
        album_ids: Sequence[UUID] = (),
        artist_ids: Sequence[UUID] = (),
        pinned_album_id: UUID | None = None,
    ) -> RequestArtwork:
        """Resuelve lo pedido (una consulta por tipo no vacío) y arma el firmante.

        Sin llavero no se puede firmar: se da por no disponible (503 en las rutas), no
        se responde con carátulas a `null` como si no hubiera. Nunca se registra la
        excepción: puede nombrar rutas de claves.
        """
        try:
            keyring = self._keyring_provider()
        except ConfigurationError as exc:
            logger.error("artwork: llavero no disponible")
            raise DatabaseUnavailableError("El servidor no puede firmar carátulas.") from exc
        signer = ArtworkSigner(
            user_id=session.user_id,
            session_id=session.session_id,
            keyring=keyring,
            now=self._clock(),
        )
        tracks = (
            await self._refs.resolve_for_tracks(track_ids, pinned_album_id=pinned_album_id)
            if track_ids
            else {}
        )
        albums = await self._refs.resolve_for_albums(album_ids) if album_ids else {}
        artists = await self._refs.resolve_for_artists(artist_ids) if artist_ids else {}
        return RequestArtwork(signer=signer, tracks=tracks, albums=albums, artists=artists)

    def touch_task(self, artwork: RequestArtwork) -> BackgroundTask | None:
        """La escritura de `last_accessed_at`, para lanzar tras responder; `None` si no hay nada."""
        served = artwork.served_ids()
        if not served:
            return None
        return BackgroundTask(self._refs.touch, served)


def touch_task_of(
    serving: ArtworkServing | None, artwork: RequestArtwork | None
) -> BackgroundTask | None:
    return None if serving is None or artwork is None else serving.touch_task(artwork)
