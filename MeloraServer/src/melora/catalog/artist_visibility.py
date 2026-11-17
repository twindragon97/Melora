"""Predicado único de visibilidad de artistas (ADR-0020 §3.1.2, extensión de D-150).

Un artista es **visible** (sale en Catalogue y en la búsqueda local) solo si
**no está redirigido** (`merged_into_id IS NULL`, M24d-2 S10a-5) y además
cumple al menos una de dos condiciones estructurales:

(a) alguna pista suya (`track_artist`) tiene un `track_asset` cuyo
    `audio_asset.state = 'available'` -- la misma condición que
    `availability._PLAYABLE_ASSET_BY_TRACK_SQL`, no que exista la fila: un
    asset en `downloading`, `validating`, `missing` o `quarantined` no lo
    destapa;
(b) aparece en `track_artist` de alguna pista que tiene `album_track`. No se
    usa `album.primary_artist_id`: así un artista solo invitado en un álbum de
    otro sí sale (su página tiene "Appears On"), y un artista creado por una
    búsqueda (que no escribe `album_track`) queda oculto hasta tener audio.

Este es el **único** sitio donde vive la regla; la búsqueda local (S12) debe
importar `artist_visible_sql` en vez de reescribirla.

La condición de redirección es una **invariante**, no una comodidad: antes de
S10a-5 un artista absorbido ya quedaba invisible, pero sólo porque las dos
cláusulas de abajo cuelgan de `track_artist` y la fusión lo vacía. Era un
accidente que se rompía en el agujero de `docs/improvements.md` §52 (el rol del
worker puede insertar catálogo ya redirigido): una pista nueva sobre el absorbido
lo resucitaba como entrada de listado. No quitar la línea por parecer redundante
con los datos que hoy hay en la base. Los tres llamadores que son validaciones de
escritura no se ven afectados: su id se resuelve en el borde de la ruta (S10a-1..4,
`m24d-merge.md` §4.7.2).

Decisión de la página directa (ADR-0020 §3.1.2, "P6 decide y lo deja
escrito"): `GET /api/v1/artists/{id}` de un artista oculto responde **404**,
igual que uno inexistente. Así la respuesta no distingue "no existe" de "lo
creó una búsqueda y aún no tiene audio", que es justo lo que D-150 no debe
revelar. Coste conocido: un enlace al artista desde una pista propia aún sin
audio dará 404 hasta que la pista tenga audio.

Listados planos de pistas por artista: hoy la página del artista solo lista
álbumes (`get_artist_with_albums`), así que no hay ninguno que filtrar. Quien
añada uno ("Songs", "Top tracks") debe aplicar el filtro de D-150 de ADR-0020
§3.1.3 (pista `AVAILABLE`, o relación propia viva del usuario, o con
`album_track`).
"""

from __future__ import annotations


def track_on_album_page_sql(track_id_column: str) -> str:
    """Fragmento `EXISTS(...)`: la pista sale como fila en alguna página de álbum.

    `GET /albums/{id}` pinta todas las filas de `album_track` sin más filtro
    (`queries._SELECT_ALBUM_TRACKS_SQL`), así que "tiene `album_track`" es la
    condición de que una fila de catálogo exista aunque no tenga audio. Es la
    cláusula (b) de `artist_visible_sql` y la que usan las playlists para decidir
    qué pistas sin audio se pueden añadir. `track_id_column` es un identificador
    SQL fijo del llamador, nunca un valor de usuario.
    """
    return f"EXISTS (SELECT 1 FROM album_track vat WHERE vat.track_id = {track_id_column})"


def artist_visible_sql(artist_alias: str) -> str:
    """Predicado SQL ya parentizado para filtrar `artist_alias`.

    Devuelve `({alias}.merged_into_id IS NULL AND (EXISTS(...) OR EXISTS(...)))`: el
    llamador lo pone tal cual en su `WHERE`/`AND`, sin añadir paréntesis propios.

    `artist_alias` es un identificador SQL fijo escrito por el llamador,
    nunca un valor de usuario (se interpola en el texto de la consulta).
    """
    return (
        f"({artist_alias}.merged_into_id IS NULL AND ("
        "EXISTS ("
        "SELECT 1 FROM track_artist vta "
        "JOIN track_asset vtas ON vtas.track_id = vta.track_id "
        "JOIN audio_asset vaa ON vaa.id = vtas.asset_id "
        f"WHERE vta.artist_id = {artist_alias}.id AND vaa.state = 'available'"
        ") OR EXISTS ("
        "SELECT 1 FROM track_artist vtb "
        f"WHERE vtb.artist_id = {artist_alias}.id AND {track_on_album_page_sql('vtb.track_id')}"
        ")"
        "))"
    )
