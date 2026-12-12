"""Combinación pura de listas de varios proveedores del grafo, sin sumar puntuaciones.

Las puntuaciones de proveedores distintos no son comparables entre sí, así que aquí sólo se combina por
posición: cada proveedor aporta su propia lista ya ordenada y se intercala por turnos, en el orden fijo de
`GRAPH_PROVIDERS`.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Mapping, Sequence

from melora.personalization.graph_provider_access import GRAPH_PROVIDERS


def provider_index(provider: str) -> int:
    try:
        return GRAPH_PROVIDERS.index(provider)
    except ValueError:
        raise ValueError(f"unknown graph provider: {provider!r}") from None


def merge_ranked[T](
    ranked: Sequence[Sequence[T]], *, key: Callable[[T], Hashable]
) -> tuple[T, ...]:
    """Turnos: el primero de cada lista en su orden, luego el segundo, etc.

    Un elemento repetido (misma `key`) cuenta sólo en su primera aparición.
    """
    merged: list[T] = []
    seen: set[Hashable] = set()
    longest = max((len(items) for items in ranked), default=0)
    for position in range(longest):
        for items in ranked:
            if position >= len(items):
                continue
            item = items[position]
            item_key = key(item)
            if item_key in seen:
                continue
            seen.add(item_key)
            merged.append(item)
    return tuple(merged)


def merge_by_rank[R](
    by_provider: Mapping[str, Sequence[R]],
    *,
    rank: Callable[[R], int],
    key: Callable[[R], Hashable],
) -> tuple[R, ...]:
    """Ordena por (rank, proveedor, posición original) y se queda con la primera aparición de cada `key`."""
    entries = [
        (rank(item), provider_index(provider), position, item)
        for provider, items in by_provider.items()
        for position, item in enumerate(items)
    ]
    entries.sort(key=lambda entry: entry[:3])
    merged: list[R] = []
    seen: set[Hashable] = set()
    for _, _, _, item in entries:
        item_key = key(item)
        if item_key in seen:
            continue
        seen.add(item_key)
        merged.append(item)
    return tuple(merged)
