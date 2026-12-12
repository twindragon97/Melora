"""Selección pura de «Because you played X». Diseño propio.

Sin base, sin red y sin reloj. X es la semilla con más escuchas en 30 días entre las que tienen grafo (similares en
caché); no se repite la de la generación anterior si hay otra. Las tarjetas son álbumes del catálogo de X y de sus
similares por encima del suelo de `match`. Si no hay `BECAUSE_ALBUMS` álbumes de al menos `BECAUSE_MIN_ARTISTS`
artistas, no hay sección (devuelve vacío).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from melora.personalization.profile import Seed
from melora.personalization.scoring import MATCH_FLOORS, SimilarInput, provider_similar, ranked_neighbours

BECAUSE_ALBUMS = 3
BECAUSE_MIN_ARTISTS = 2
#: Días que la insignia «New» sigue puesta desde que cambió X.
BECAUSE_NEW_DAYS = 7
#: Ventana de las escuchas que eligen a X.
BECAUSE_WINDOW_DAYS = 30

# Qué álbum de un artista va primero: el de estudio antes que el sencillo o el recopilatorio.
_RELEASE_TYPE_ORDER = {"album": 0, "ep": 1, "single": 2, "compilation": 3}


@dataclass(frozen=True, slots=True)
class CatalogAlbum:
    album_id: uuid.UUID
    artist_key: str
    release_type: str


def choose_seed(
    seeds: Sequence[Seed],
    similar: SimilarInput,
    plays_30d: Mapping[str, int],
    previous_seed_key: str | None = None,
) -> Seed | None:
    """La semilla con grafo (en cualquier proveedor) y más escuchas en 30 días; a igualdad, la de clave menor.

    `previous_seed_key` sólo se descarta si queda otro candidato.
    """
    providers = provider_similar(similar)
    candidates = [
        seed for seed in seeds if providers.neighbours(seed.artist_key) and plays_30d.get(seed.artist_key, 0) > 0
    ]
    if len(candidates) > 1:
        candidates = [seed for seed in candidates if seed.artist_key != previous_seed_key]
    if not candidates:
        return None
    return min(candidates, key=lambda seed: (-plays_30d[seed.artist_key], seed.artist_key))


def candidate_artist_keys(
    seed_key: str, similar: SimilarInput, *, match_floors: Mapping[str, float] = MATCH_FLOORS
) -> tuple[str, ...]:
    """X primero y luego sus similares por encima del suelo de cada proveedor, intercalados.

    Cada proveedor ordena por su `match`; las escalas no se comparan.
    """
    neighbours = ranked_neighbours(similar, seed_key, match_floors=match_floors)
    return (seed_key, *(key for key in neighbours if key != seed_key))


def select_albums(
    seed_key: str,
    similar: SimilarInput,
    albums: Sequence[CatalogAlbum],
    *,
    match_floors: Mapping[str, float] = MATCH_FLOORS,
) -> tuple[uuid.UUID, ...]:
    """Hasta `BECAUSE_ALBUMS` álbumes: uno por artista en orden (X primero) y, si faltan, más de los mismos.

    Vacío si no llega al número o a los artistas distintos mínimos.
    """
    artist_keys = candidate_artist_keys(seed_key, similar, match_floors=match_floors)
    by_artist: dict[str, list[CatalogAlbum]] = {key: [] for key in artist_keys}
    for album in albums:
        if album.artist_key in by_artist:
            by_artist[album.artist_key].append(album)
    for artist_albums in by_artist.values():
        artist_albums.sort(key=lambda album: (_RELEASE_TYPE_ORDER.get(album.release_type, 9), str(album.album_id)))

    chosen: list[CatalogAlbum] = []
    depth = 0
    while len(chosen) < BECAUSE_ALBUMS:
        added = False
        for key in artist_keys:
            if depth < len(by_artist[key]) and len(chosen) < BECAUSE_ALBUMS:
                chosen.append(by_artist[key][depth])
                added = True
        if not added:
            break
        depth += 1
    if len(chosen) < BECAUSE_ALBUMS or len({album.artist_key for album in chosen}) < BECAUSE_MIN_ARTISTS:
        return ()
    return tuple(album.album_id for album in chosen)
