"""Condiciones SQL de «no caducado» para las lecturas del grafo de ListenBrainz.

Las filas de Last.fm se leen como estén: sus columnas `*_next_due_at` sólo deciden cuándo refrescar. Las de
ListenBrainz se leen únicamente mientras el plazo de refresco de su capacidad, más una gracia, no haya pasado;
un plazo `NULL` cuenta como caducado. La gracia viaja como parámetro `:grace`, nunca interpolada, y el reloj es
el de la base.
"""

from __future__ import annotations

from datetime import timedelta

from melora.personalization.graph_provider_access import LISTENBRAINZ

LISTENBRAINZ_STALE_GRACE = timedelta(days=60)

SIMILAR_DUE = "similar_next_due_at"
TAGS_DUE = "tags_next_due_at"
TOP_TRACKS_DUE = "top_tracks_next_due_at"
TAG_DUE = "next_due_at"

#: Valor de `:grace` en las consultas que usan estas condiciones.
GRACE_PARAMS = {"grace": LISTENBRAINZ_STALE_GRACE}


def _not_stale(alias: str, column: str) -> str:
    return f"({alias}.{column} IS NOT NULL AND {alias}.{column} + CAST(:grace AS interval) > now())"


def own_row_fresh(alias: str, column: str) -> str:
    """Condición sobre una fila de `graph_artist` (o `graph_tag`) cuya propia columna de plazo decide."""
    return f"({alias}.provider <> '{LISTENBRAINZ}' OR {_not_stale(alias, column)})"


def child_row_fresh(alias: str, column: str, *, parent_table: str = "graph_artist", key: str = "artist_key") -> str:
    """Condición sobre una fila hija: la de ListenBrainz exige el padre del mismo proveedor y clave no caducado."""
    return (
        f"({alias}.provider <> '{LISTENBRAINZ}' OR EXISTS (SELECT 1 FROM {parent_table} parent "
        f"WHERE parent.provider = {alias}.provider AND parent.{key} = {alias}.{key} "
        f"AND {_not_stale('parent', column)}))"
    )
