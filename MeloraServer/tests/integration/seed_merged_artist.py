"""Sembrado compartido de artistas fusionados (M24d-2, S10a-S10b).

AVISO: esta siembra es una suposicion sobre una funcion que todavia no existe
(el merge de artistas, 0074). La prueba de que coincide con la realidad la dara
I6, reproduciendo estas rutas contra la salida real de 0074. Hasta entonces,
cualquier prueba que dependa de estas formas prueba la ruta, no el merge.

Las piezas S10a-2..5 y S10b importan de aqui, asi que la interfaz es pequena:

- `insertar_artista`, `insertar_pista_de`, `insertar_referencia`: ladrillos.
- `sembrar_forma_post_merge`: A fusionado en B con las cuatro columnas que
  §4.4 reescribira ya reescritas (A se queda sin ninguna fila de `track_artist`).
- `sembrar_forma_52`: A fusionado en B pero **conservando** una fila de
  `track_artist` (el agujero de `docs/improvements.md` §52: el worker puede
  insertar filas de catalogo ya redirigidas). La usara el filtro de visibilidad.
- `sembrar`: abre el motor del propietario y ejecuta una funcion de relleno.

Todo va con el motor del propietario (`melora_app` no escribe catalogo) y se
aborta si la base no es `melora_ci`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.platform.config import Settings
from tests.integration.seed_playback import enlazar, insertar_asset, motor_propietario


@dataclass(frozen=True)
class ArtistasFusionados:
    absorbido: uuid.UUID  # A: lleva `merged_into_id = superviviente`
    superviviente: uuid.UUID  # B
    pista: uuid.UUID  # pista que era de A; en la forma post-merge ya es de B


async def exigir_base_de_pruebas(connection: AsyncConnection) -> None:
    nombre = await connection.scalar(text("SELECT current_database()"))
    if nombre != "melora_ci":
        raise RuntimeError(f"El sembrador solo escribe en melora_ci, no en {nombre!r}.")


async def insertar_artista(connection: AsyncConnection, nombre: str) -> uuid.UUID:
    artist_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, disambiguation, "
            "normalizer_version, created_at) VALUES (:id, :name, :n, NULL, 1, :now)"
        ),
        {"id": artist_id, "name": nombre, "n": nombre.lower(), "now": datetime.now(timezone.utc)},
    )
    return artist_id


async def insertar_pista_de(
    connection: AsyncConnection, artist_id: uuid.UUID, titulo: str
) -> uuid.UUID:
    """Una pista con `primary_artist_id` y una fila `track_artist` primaria del artista dado.

    Lleva un audio `available`: sin el, `artist_visible_sql` (D-150) oculta al
    artista y la ruta daria 404 aunque el resolver funcione.
    """
    track_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
            "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
            "remaster_year, is_official_audio, variant_key, normalizer_version, "
            "merged_into_id, created_at) "
            "VALUES (:id, :title, :n, :a, 200000, NULL, 'original', 'explicit', '', "
            "NULL, true, :vk, 1, NULL, :now)"
        ),
        {
            "id": track_id,
            "title": titulo,
            "n": titulo.lower(),
            "a": artist_id,
            "vk": uuid.uuid4().hex,
            "now": datetime.now(timezone.utc),
        },
    )
    await connection.execute(
        text(
            "INSERT INTO track_artist (track_id, artist_id, role, position) "
            "VALUES (:t, :a, 'primary', 0)"
        ),
        {"t": track_id, "a": artist_id},
    )
    asset_id = await insertar_asset(connection)
    await enlazar(
        connection, track_id, asset_id, is_primary=True, bound_at=datetime.now(timezone.utc)
    )
    return track_id


async def insertar_referencia(
    connection: AsyncConnection, artist_id: uuid.UUID, canal: str
) -> None:
    """Un canal de YouTube Music propio del artista (`youtube_music_browse_id`)."""
    await connection.execute(
        text(
            "INSERT INTO artist_provider_ref (artist_id, provider, external_id, confidence) "
            "VALUES (:a, 'youtube_music', :c, 'provider_declared')"
        ),
        {"a": artist_id, "c": canal},
    )


async def _marcar_fusionado(
    connection: AsyncConnection, absorbido: uuid.UUID, superviviente: uuid.UUID
) -> None:
    await connection.execute(
        text("UPDATE artist SET merged_into_id = :b WHERE id = :a"),
        {"a": absorbido, "b": superviviente},
    )


async def sembrar_forma_post_merge(
    connection: AsyncConnection,
    *,
    canal: str | None = None,
    seguido_por: uuid.UUID | None = None,
) -> ArtistasFusionados:
    """A fusionado en B con las cuatro columnas de §4.4 ya apuntando a B.

    `track.primary_artist_id`, `track_artist.artist_id`,
    `artist_provider_ref.artist_id` (si hay `canal`) y
    `followed_artist.artist_id` (si hay `seguido_por`) son de B; A no conserva
    ninguna fila de `track_artist`.
    """
    await exigir_base_de_pruebas(connection)
    absorbido = await insertar_artista(connection, "Artista A")
    superviviente = await insertar_artista(connection, "Artista B")
    pista = await insertar_pista_de(connection, superviviente, "Pista de A reescrita")
    if canal is not None:
        await insertar_referencia(connection, superviviente, canal)
    if seguido_por is not None:
        await connection.execute(
            text(
                "INSERT INTO followed_artist (user_id, artist_id, followed_at) "
                "VALUES (:u, :a, now())"
            ),
            {"u": seguido_por, "a": superviviente},
        )
    await _marcar_fusionado(connection, absorbido, superviviente)
    return ArtistasFusionados(absorbido, superviviente, pista)


async def sembrar_forma_52(connection: AsyncConnection) -> ArtistasFusionados:
    """A fusionado en B **pero con dos columnas de §4.4 sin reescribir** (§52).

    Es lo que dejaria el worker insertando catalogo ya redirigido: A es un
    artista fusionado que sigue apareciendo como artista de una pista. Al pasar
    por `insertar_pista_de`, la pista deja sin reescribir **dos** columnas:
    `track_artist.artist_id = A` y `track.primary_artist_id = A`.

    B tiene **pista propia** a proposito (medido: sin ella B era invisible bajo
    `artist_visible_sql`, porque la visibilidad cuelga de `track_artist`). Asi la
    forma varia una sola cosa, que A este redirigido y conserve una pista, y la
    prueba del filtro de visibilidad (S10a-5) no pasa ni falla porque B no se vea.
    No la quites por parecer sobrante. `pista` sigue siendo la de A.
    """
    await exigir_base_de_pruebas(connection)
    absorbido = await insertar_artista(connection, "Artista A")
    superviviente = await insertar_artista(connection, "Artista B")
    pista = await insertar_pista_de(connection, absorbido, "Pista colgada de A")
    await insertar_pista_de(connection, superviviente, "Pista propia de B")
    await _marcar_fusionado(connection, absorbido, superviviente)
    return ArtistasFusionados(absorbido, superviviente, pista)


async def sembrar(settings: Settings, rellenar) -> None:
    """Abre el motor del propietario y ejecuta `rellenar(connection)` en una transaccion."""
    engine = motor_propietario(settings)
    try:
        async with engine.begin() as connection:
            await exigir_base_de_pruebas(connection)
            await rellenar(connection)
    finally:
        await engine.dispose()
