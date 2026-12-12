"""Plegado puro de las filas del grafo (similares, mejores pistas, etiquetas) a las estructuras del perfil.

Sin SQL ni acceso a la base: lo usan tanto la lectura de la tanda como la caché de etiquetas.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

from melora.personalization.deep_cuts import TopTrack
from melora.personalization.graph_provider_access import ARTIST_TOP_TRACKS, GRAPH_PROVIDERS, SIMILAR_ARTISTS
from melora.personalization.profile import TrackKey
from melora.personalization.provider_merge import merge_by_rank, provider_index
from melora.personalization.scoring import ProviderSimilar
from melora.personalization.tag_fill import ArtistTag, TagTrack


def contributing_of(providers_with_rows: Iterable[str]) -> tuple[str, ...]:
    """Los proveedores que aportaron al menos una fila, en el orden fijo."""
    present = set(providers_with_rows)
    return tuple(provider for provider in GRAPH_PROVIDERS if provider in present)


def known_radio_graph(rows: Iterable[Mapping[str, Any]], fetchable: Mapping[str, tuple[str, ...]]) -> frozenset[str]:
    """Artistas de radio cuyo grafo se da por leído.

    Una mitad (similares o pistas) cuenta como leída si algún proveedor legible ya respondió o si no hay a quién
    pedírsela: sin esto, con un solo proveedor sin acceso la radio `on_demand` no cerraría nunca.
    """
    similar_unfetchable = not fetchable[SIMILAR_ARTISTS]
    top_tracks_unfetchable = not fetchable[ARTIST_TOP_TRACKS]
    return frozenset(
        row["artist_key"]
        for row in rows
        if (row["similar_known"] or similar_unfetchable) and (row["top_tracks_known"] or top_tracks_unfetchable)
    )


def fold_similar(rows: Iterable[Mapping[str, Any]]) -> ProviderSimilar:
    """Un grafo por proveedor: la misma pareja en dos proveedores no se pisa."""
    graphs: dict[str, dict[str, dict[str, float]]] = {}
    for row in rows:
        graphs.setdefault(row["provider"], {}).setdefault(row["artist_key"], {})[row["similar_key"]] = float(
            row["match"]
        )
    return ProviderSimilar(by_provider=graphs)


def fold_top_tracks(rows: Iterable[Mapping[str, Any]]) -> dict[str, tuple[TopTrack, ...]]:
    """Por artista, las pistas de todos los proveedores por rondas de `rank`, sin renumerar y sin repetir título."""
    grouped: dict[str, dict[str, list[TopTrack]]] = {}
    for row in rows:
        track = TopTrack(row["title"], row["title_key"], row["rank"], row["provider"])
        grouped.setdefault(row["artist_key"], {}).setdefault(row["provider"], []).append(track)
    return {
        artist: merge_by_rank(by_provider, rank=lambda track: track.rank, key=lambda track: track.title_key)
        for artist, by_provider in grouped.items()
    }


def fold_artist_tags(rows: Iterable[Mapping[str, Any]]) -> dict[str, tuple[ArtistTag, ...]]:
    """Las filas llegan ya ordenadas por (artista, proveedor fijo, peso, etiqueta): se agrupan por artista."""
    grouped: dict[str, list[ArtistTag]] = defaultdict(list)
    for row in rows:
        grouped[row["artist_key"]].append(ArtistTag(row["tag_key"], row["weight"], row["tag_name"], row["provider"]))
    return {artist: tuple(tags) for artist, tags in grouped.items()}


def fold_tag_tracks(
    rows: Iterable[Mapping[str, Any]],
) -> tuple[dict[str, tuple[TagTrack, ...]], dict[TrackKey, tuple[str, str]]]:
    """Por etiqueta, las pistas de todos los proveedores por rondas de `rank`; el nombre es del primero en orden fijo."""
    ordered = sorted(rows, key=lambda row: provider_index(row["provider"]))
    grouped: dict[str, dict[str, list[TagTrack]]] = {}
    names: dict[TrackKey, tuple[str, str]] = {}
    for row in ordered:
        track = TagTrack(row["artist_key"], row["title_key"], row["rank"], row["provider"])
        grouped.setdefault(row["tag_key"], {}).setdefault(row["provider"], []).append(track)
        names.setdefault((row["artist_key"], row["title_key"]), (row["artist_name"], row["title"]))
    tracks = {
        tag: merge_by_rank(
            by_provider, rank=lambda track: track.rank, key=lambda track: (track.artist_key, track.title_key)
        )
        for tag, by_provider in grouped.items()
    }
    return tracks, names
