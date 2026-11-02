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
from melora.library.rules import MOSAIC_SCAN_LIMIT
from melora.media.artwork_interest import ArtworkInterest, needs_interest
from melora.media.artwork_refs import ArtworkRef, ArtworkRefs, ArtworkSigner, TrackArtworkRefs
from melora.media.artwork_store import ArtworkStore, SourceRef, largest_image_source
from melora.media.artwork_virtual import VirtualArtworkKind
from melora.media.artwork_wait import ArtworkWait, apply_blurhashes
from melora.platform.errors import ConfigurationError, DatabaseUnavailableError
from melora.platform.keyring import Keyring
from melora.providers.artwork_url import ArtworkKind, canonical_source_url
from melora.providers.catalog import ImageRef

logger = logging.getLogger(__name__)


def external_source(images: Sequence[ImageRef], kind: ArtworkKind) -> SourceRef | None:
    """La imagen más grande que el proveedor ofrece; vive en `artwork_store` para la materialización."""
    return largest_image_source(images, kind)


@dataclass(frozen=True, slots=True)
class RequestArtwork:
    """Las carátulas ya resueltas de una respuesta y quién las firma."""

    signer: ArtworkSigner
    tracks: dict[UUID, TrackArtworkRefs] = field(default_factory=dict)
    albums: dict[UUID, ArtworkRef | None] = field(default_factory=dict)
    artists: dict[UUID, ArtworkRef | None] = field(default_factory=dict)
    #: Carátulas de lo externo (sin pista, álbum ni artista del catálogo), por `source_url_canonical`.
    external: dict[str, ArtworkRef] = field(default_factory=dict)
    #: Carátulas pedidas por su propio id (las promovidas de la biblioteca externa), por el id pedido.
    by_id: dict[UUID, ArtworkRef] = field(default_factory=dict)
    #: `V` de las filas externas sin `artwork_id`, por la clave primaria de la fila (D-252).
    virtual_rows: dict[UUID, ArtworkRef] = field(default_factory=dict)
    #: Teselas del mosaico de cada playlist pedida, por id de playlist (M28). Nunca se esperan.
    playlist_tiles: dict[UUID, list[ArtworkRef]] = field(default_factory=dict)
    #: Teselas del mosaico de cada mix pedido, por id de mix (M23b S14). Nunca se esperan.
    mix_tiles: dict[UUID, list[ArtworkRef]] = field(default_factory=dict)

    def playlist_tiles_of(self, playlist_id: UUID) -> list[dict[str, object]]:
        """Los objetos de carátula de las teselas de una playlist; desconocida ⇒ `[]`."""
        return self._tile_objects(self.playlist_tiles.get(playlist_id, ()))

    def mix_tiles_of(self, mix_id: UUID) -> list[dict[str, object]]:
        """Los objetos de carátula de las teselas de un mix; desconocido ⇒ `[]`."""
        return self._tile_objects(self.mix_tiles.get(mix_id, ()))

    def _tile_objects(self, refs: Sequence[ArtworkRef]) -> list[dict[str, object]]:
        # El filtro de `None` descartaría teselas en silencio y dejaría 2-3 («0, 1 o 4»); hoy no
        # puede pasar porque las candidatas siempre llevan id y estado válidos.
        tiles = (artwork_object(ref, self.signer) for ref in refs)
        return [tile for tile in tiles if tile is not None]

    def artwork_of_id(
        self, artwork_id: UUID | None, row_id: UUID | None = None
    ) -> dict[str, object] | None:
        """El objeto de una fila con `artwork_id` propio; sin id, el `V` de la fila (`row_id`) si lo hay."""
        if artwork_id is None:
            return artwork_object(self.virtual_rows.get(row_id), self.signer) if row_id else None
        return artwork_object(self.by_id.get(artwork_id), self.signer)

    def external_artwork(
        self, images: Sequence[ImageRef], kind: ArtworkKind
    ) -> dict[str, object] | None:
        """El objeto de una fila externa; `null` si el proveedor no dio imagen aceptable."""
        source = external_source(images, kind)
        if source is None:
            return None
        canonical = canonical_source_url(source.url, source.kind)
        if canonical is None:
            return None
        return artwork_object(self.external.get(canonical), self.signer)

    def track_artwork(self, track_id: UUID) -> dict[str, object] | None:
        refs = self.tracks.get(track_id)
        return None if refs is None else artwork_object(refs.track, self.signer)

    def album_artwork(self, album_id: UUID) -> dict[str, object] | None:
        return artwork_object(self.albums.get(album_id), self.signer)

    def artist_artwork(self, artist_id: UUID) -> dict[str, object] | None:
        return artwork_object(self.artists.get(artist_id), self.signer)

    def resolved_refs(self) -> list[ArtworkRef]:
        """Todas las referencias resueltas de la respuesta, con repeticiones."""
        refs: list[ArtworkRef | None] = [
            *self.albums.values(),
            *self.artists.values(),
            *self.external.values(),
            *self.by_id.values(),
            *self.virtual_rows.values(),
            *(ref for tiles in self.playlist_tiles.values() for ref in tiles),
            *(ref for tiles in self.mix_tiles.values() for ref in tiles),
        ]
        for track_refs in self.tracks.values():
            refs.extend((track_refs.track, track_refs.album))
        return [ref for ref in refs if ref is not None]

    def served_ids(self) -> list[UUID]:
        """Los ids de carátula de todo lo resuelto, sin repetir, para `touch`."""
        return list(dict.fromkeys(ref.artwork_id for ref in self.resolved_refs()))

    def unsettled_ids(self) -> list[UUID]:
        """Los ids servidos aún `pending` o sin BlurHash: los que esta sesión espera (S11b)."""
        return list(
            dict.fromkeys(
                ref.artwork_id
                for ref in self.resolved_refs()
                if needs_interest(ref.state, ref.blurhash)
            )
        )


class ArtworkServing:
    def __init__(
        self,
        refs: ArtworkRefs,
        keyring_provider: Callable[[], Keyring],
        clock: Callable[[], datetime] | None = None,
        store: ArtworkStore | None = None,
        wait: ArtworkWait | None = None,
        interest: ArtworkInterest | None = None,
    ) -> None:
        """`store`: sin él, las carátulas de lo externo salen a `null` (no hay dónde registrarlas).

        `interest`: donde se anota, por sesión, lo que sale `pending` o sin BlurHash (S11b).

        `wait`: la espera acotada de §1.9; sin ella las respuestas no esperan a ninguna miniatura.
        """
        self._store = store
        self._wait = wait
        self._interest = interest
        self._refs = refs
        self._keyring_provider = keyring_provider
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def signer_for(self, session: AuthenticatedSession) -> ArtworkSigner:
        """El firmante de esa sesión con la hora de ahora. Un stream largo pide uno por trama
        para que `expires_at` sea honesto.

        Sin llavero no se puede firmar: `DatabaseUnavailableError` (503 en las rutas). Nunca se
        registra la excepción: puede nombrar rutas de claves.
        """
        try:
            keyring = self._keyring_provider()
        except ConfigurationError as exc:
            logger.error("artwork: llavero no disponible")
            raise DatabaseUnavailableError("El servidor no puede firmar carátulas.") from exc
        return ArtworkSigner(
            user_id=session.user_id,
            session_id=session.session_id,
            keyring=keyring,
            now=self._clock(),
        )

    async def load(
        self,
        session: AuthenticatedSession,
        *,
        track_ids: Sequence[UUID] = (),
        album_ids: Sequence[UUID] = (),
        artist_ids: Sequence[UUID] = (),
        pinned_album_id: UUID | None = None,
        external_sources: Sequence[SourceRef | None] = (),
        artwork_ids: Sequence[UUID] = (),
        virtual_rows: Sequence[tuple[VirtualArtworkKind, UUID]] = (),
        playlist_ids: Sequence[UUID] = (),
        mix_ids: Sequence[UUID] = (),
        wait_for_thumbnails: bool = True,
    ) -> RequestArtwork:
        """Resuelve lo pedido (una consulta por tipo no vacío) y arma el firmante.

        `external_sources`: las imágenes de lo externo, una por fila (los `None` se saltan).
        Se registran con **un** `upsert_sources` en su propia transacción: llamar **fuera** de
        la transacción de lectura de la ruta. Registrar no descarga nada; la miniatura
        y el BlurHash los pide la espera acotada (S10) y la ingesta.

        `artwork_ids`: ids de carátula ya guardados en filas del servidor (biblioteca externa);
        una consulta, con el alias resuelto a la superviviente.

        `virtual_rows`: `(tipo, clave primaria)` de las filas externas sin `artwork_id`; cada una
        recibe su `V` (sólo si la instancia acuña) y queda anotado el interés como cualquier `pending`.

        Sin llavero no se puede firmar: se da por no disponible (503 en las rutas), no
        se responde con carátulas a `null` como si no hubiera. Nunca se registra la
        excepción: puede nombrar rutas de claves.
        """
        signer = self.signer_for(session)
        tracks = (
            await self._refs.resolve_for_tracks(track_ids, pinned_album_id=pinned_album_id)
            if track_ids
            else {}
        )
        albums = await self._refs.resolve_for_albums(album_ids) if album_ids else {}
        artists = await self._refs.resolve_for_artists(artist_ids) if artist_ids else {}
        external = await self._resolve_external(external_sources)
        by_id = await self._refs.resolve_for_artwork_ids(artwork_ids) if artwork_ids else {}
        minted = {row_id: self._refs.virtual_ref(kind, row_id) for kind, row_id in virtual_rows}
        playlist_tiles = (
            await self._refs.resolve_playlist_tiles(session.user_id, playlist_ids, MOSAIC_SCAN_LIMIT)
            if playlist_ids
            else {}
        )
        mix_tiles = (
            await self._refs.resolve_mix_tiles(session.user_id, mix_ids, MOSAIC_SCAN_LIMIT)
            if mix_ids
            else {}
        )
        artwork = RequestArtwork(
            playlist_tiles=playlist_tiles,
            mix_tiles=mix_tiles,
            signer=signer,
            tracks=tracks,
            albums=albums,
            artists=artists,
            external=external,
            by_id=by_id,
            virtual_rows={row_id: ref for row_id, ref in minted.items() if ref is not None},
        )
        if self._wait is not None and wait_for_thumbnails:
            artwork = await self._with_waited_blurhashes(session, artwork)
        # Después de la espera: lo que ya llegó con BlurHash no se anota.
        if self._interest is not None:
            self._interest.register(session.session_id, artwork.unsettled_ids())
        return artwork

    async def _with_waited_blurhashes(
        self, session: AuthenticatedSession, artwork: RequestArtwork
    ) -> RequestArtwork:
        """Espera acotada de [DA-2] (§1.9), ya fuera de la transacción de lectura de la ruta."""
        assert self._wait is not None
        refs: list[ArtworkRef | None] = []
        for track_refs in artwork.tracks.values():
            refs.extend((track_refs.track, track_refs.album))
        refs.extend(artwork.albums.values())
        refs.extend(artwork.artists.values())
        refs.extend(artwork.external.values())
        refs.extend(artwork.by_id.values())
        arrived = await self._wait.blurhashes_within_budget(str(session.session_id), refs)
        if not arrived:
            return artwork
        return RequestArtwork(
            signer=artwork.signer,
            tracks={
                track_id: TrackArtworkRefs(
                    track=apply_blurhashes(track_refs.track, arrived),
                    album=apply_blurhashes(track_refs.album, arrived),
                )
                for track_id, track_refs in artwork.tracks.items()
            },
            albums={key: apply_blurhashes(ref, arrived) for key, ref in artwork.albums.items()},
            artists={key: apply_blurhashes(ref, arrived) for key, ref in artwork.artists.items()},
            external={
                key: apply_blurhashes(ref, arrived) for key, ref in artwork.external.items()  # type: ignore[misc]
            },
            by_id={key: apply_blurhashes(ref, arrived) for key, ref in artwork.by_id.items()},  # type: ignore[misc]
            virtual_rows=artwork.virtual_rows,
            # [DM-4] Las teselas no entraron en la espera; se conservan tal cual, sin BlurHash
            # llegado, y siguen contando como `pending` para el interés.
            playlist_tiles=artwork.playlist_tiles,
            mix_tiles=artwork.mix_tiles,
        )

    async def register_source(
        self, images: Sequence[ImageRef], kind: ArtworkKind
    ) -> UUID | None:
        """Registra la mayor imagen del proveedor y devuelve su id; `None` si no hay imagen
        aceptable o no hay almacén. Para fijar `artwork_id` al seguir o guardar: el id sale
        siempre de las imágenes que el servidor leyó, nunca de lo que mande el cliente.
        Llamar **fuera** de una transacción de escritura de la ruta (abre la suya).
        """
        source = external_source(images, kind)
        if source is None or self._store is None:
            return None
        canonical = canonical_source_url(source.url, source.kind)
        if canonical is None:
            return None
        return (await self._store.upsert_sources([source])).get(canonical)

    async def _resolve_external(
        self, sources: Sequence[SourceRef | None]
    ) -> dict[str, ArtworkRef]:
        wanted = [source for source in sources if source is not None]
        if not wanted or self._store is None:
            return {}
        artwork_id_of = await self._store.upsert_sources(wanted)
        refs = await self._refs.resolve_for_artwork_ids(list(artwork_id_of.values()))
        return {
            canonical: refs[artwork_id]
            for canonical, artwork_id in artwork_id_of.items()
            if artwork_id in refs
        }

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
