"""Carátulas en las filas de descarga (M27 S9c, spec §2.3, R-L5 y R-M5).

El `artwork_id` vive en el jsonb `display_snapshot` de los items de lote externos y **no se
reenvía**: la fila lleva el objeto `display_snapshot.artwork`. Ese objeto se construye en dos
tiempos porque hay dos consumidores:

1. `unsigned_artwork`: `artwork_id`, `state`, `blurhash` e `inherited`, sin URL. Es lo que
   retiene el *hub* como base del delta, de modo que la renovación de un ticket nunca parece un
   cambio (R-M5). No depende de la sesión.
2. `sign_artwork`: añade `url` y `expires_at` para **una** sesión. Lo aplica la ruta
   `GET /me/downloads` con la sesión de la petición y cada stream de `GET /events` con la suya,
   siempre sobre copias: los cuerpos del *hub* se comparten entre streams.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from uuid import UUID

from melora.interfaces.http.track_row import artwork_url_fields
from melora.media.artwork_refs import ArtworkRef, ArtworkSigner

#: Claves del evento del *hub* que llevan filas de descarga.
_EVENT_ROW_KEYS = ("rows", "upserts")


def parse_snapshot_artwork_id(snapshot: Mapping[str, object]) -> UUID | None:
    """El `artwork_id` guardado en el jsonb; `None` si falta o no es un UUID."""
    raw = snapshot.get("artwork_id")
    if not isinstance(raw, str):
        return None
    try:
        return UUID(raw)
    except ValueError:
        return None


def unsigned_artwork(ref: ArtworkRef | None) -> dict[str, object] | None:
    if ref is None:
        return None
    return {
        "artwork_id": str(ref.artwork_id),
        "state": ref.state,
        "blurhash": ref.blurhash,
        "inherited": ref.inherited,
    }


def sign_artwork(artwork: Mapping[str, object], signer: ArtworkSigner) -> dict[str, object]:
    url, expires_at = artwork_url_fields(
        UUID(str(artwork["artwork_id"])), str(artwork["state"]), signer
    )
    return {**artwork, "url": url, "expires_at": expires_at}


def sign_row_bodies(
    bodies: Sequence[Mapping[str, object]], signer: ArtworkSigner
) -> list[dict[str, object]]:
    """Copia de las filas con la URL de `display_snapshot.artwork` firmada para `signer`."""
    return [_signed_row(body, signer) for body in bodies]


def sign_downloads_event(data: Mapping[str, object], signer: ArtworkSigner) -> dict[str, object]:
    """Copia de `downloads.snapshot` / `downloads.changed` con las carátulas firmadas para un stream."""
    signed = dict(data)
    for key in _EVENT_ROW_KEYS:
        rows = data.get(key)
        if isinstance(rows, list):
            signed[key] = sign_row_bodies(rows, signer)
    return signed


def sign_artwork_changed(data: Mapping[str, object], signer: ArtworkSigner) -> dict[str, object]:
    """Copia de `artwork.changed` con la URL de cada elemento firmada para un stream (S11b).

    El elemento que sale del *hub* no lleva URL; cada stream firma la suya con su usuario y su
    sesión. Un elemento sin `artwork_id` válido se descarta en vez de firmarse.
    """
    items = data.get("items")
    if not isinstance(items, list):
        return dict(data)
    signed: list[dict[str, object]] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        try:
            artwork_id = UUID(str(item["artwork_id"]))
        except (KeyError, ValueError):
            continue
        url, expires_at = artwork_url_fields(artwork_id, str(item["state"]), signer)
        signed.append({**item, "url": url, "expires_at": expires_at})
    return {**data, "items": signed}


def _signed_row(body: Mapping[str, object], signer: ArtworkSigner) -> dict[str, object]:
    snapshot = body.get("display_snapshot")
    if not isinstance(snapshot, Mapping):
        return dict(body)
    artwork = snapshot.get("artwork")
    if not isinstance(artwork, Mapping):
        return dict(body)
    return {**body, "display_snapshot": {**snapshot, "artwork": sign_artwork(artwork, signer)}}
