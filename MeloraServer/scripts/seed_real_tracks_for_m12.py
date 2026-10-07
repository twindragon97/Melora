"""Añade unas pocas pistas **reales** al catálogo de desarrollo, para poder
probar M12 a mano.

El problema que resuelve: la semilla de demo (M6 §5) es deliberadamente
ficticia -- «Nebula Choir», «Midnight Ferris» --, así que ninguna de sus 45
pistas existe en YouTube Music y **todas** acaban en `no_candidates`. Con ese
catálogo la hoja de «Needs your pick» no se abre nunca, y M12 no se puede
verificar a mano.

**No toca la semilla canónica**, y es a propósito: `catalog/demo_seed.py` tiene
pruebas de determinismo e idempotencia, y su contenido ficticio probablemente lo
es por algo más que casualidad. Esto es un script aparte, de desarrollo, que se
ejecuta cuando hace falta y se deshace con el reset que ya existe.

Las filas se marcan en `demo_catalog_row` como el resto del lote de demo. Dos
motivos: la guarda `NonDemoCatalogRowsExistError` rechaza sembrar si hay
catálogo **sin marcar**, así que dejarlas sin marca rompería la semilla; y así
el reset de demo se las lleva, en vez de quedarse en la base para siempre.

    MELORA_DB_NAME=melora .venv/Scripts/python.exe scripts/seed_real_tracks_for_m12.py

**Las pistas están elegidas por lo que hacen, no por gusto.** Se midió cuál es
el resultado de cada una contra YouTube Music real
(`scripts/measure_ask_rate.py`, y `m11-matching.md` §14):

- `Bohemian Rhapsody` resuelve **sola**, en banda Alta, 100 de 100. Es el camino
  normal: 28 de 30 canciones acaban así.
- `Thunderstruck` **pregunta siempre**, porque su duracion va **10 segundos
  desviada a proposito** (302 frente a los 292 reales): pasa el filtro duro,
  cuyo limite son 15 s, y degrada por «la duracion no coincide con exactitud»,
  asi que nunca alcanza banda Alta.

  El caso anterior era `Clandestino`, elegido porque era la unica de las 30 que
  preguntaba. Dejo de hacerlo en cuanto YouTube Music reordeno sus resultados
  --y de hecho su grabacion de estudio ya no aparece ni entre las 30 primeras
  filas--, asi que la ventana ya no se abria. **Un caso de prueba que depende
  del orden de relevancia de un tercero no se puede repetir.** Este depende
  solo de un numero nuestro.
- `Esta Canción No Existe...` no se encuentra, para ver el caso en que Melora
  dice que no en vez de inventarse algo.

`Bohemian Rhapsody` si puede dejar de resolverse sola si YouTube Music reordena
sus resultados. No es un fallo del script: es la razon por la que estos
resultados nunca se afirman en una prueba automatica, y por la que el caso que
**tiene** que preguntar no depende de ellos.
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from dataclasses import dataclass

sys.path.insert(0, "src")

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from melora.catalog.normalization import normalize_v1  # noqa: E402
from melora.platform.config import load_settings  # noqa: E402


@dataclass(frozen=True, slots=True)
class RealTrack:
    """Una pista real, con lo que el resolvedor necesita y por qué está aquí."""

    artist: str
    album: str
    title: str
    duration_s: int
    porque: str


_TRACKS: tuple[RealTrack, ...] = (
    RealTrack(
        artist="Queen",
        album="A Night at the Opera",
        title="Bohemian Rhapsody",
        duration_s=354,
        porque="resuelve sola, banda Alta: el camino normal",
    ),
    RealTrack(
        artist="AC/DC",
        album="The Razors Edge",
        title="Thunderstruck",
        # **Diez segundos desviados a proposito.** La grabacion real dura 292;
        # con 302 pasa el filtro duro -- el limite son 15 s -- pero degrada por
        # «la duracion no coincide con exactitud», asi que nunca llega a banda
        # Alta y **siempre** pregunta.
        #
        # La desviacion esta en **nuestros** datos y no en el orden de YouTube
        # Music, que es justo el punto: el caso anterior era `Clandestino`, y
        # dejo de abrir la ventana en cuanto YouTube Music reordeno sus
        # resultados. Un caso de prueba que depende de un tercero no se puede
        # repetir, y uno que no se puede repetir no sirve para verificar nada.
        duration_s=302,
        porque="PREGUNTA siempre: 10 s desviados a proposito (real 292)",
    ),
    RealTrack(
        artist="Artista Que No Existe 98765",
        album="Album Que No Existe",
        title="Esta Cancion No Existe En Ninguna Parte 12345",
        duration_s=200,
        porque="no se encuentra: Melora dice que no en vez de inventarse algo",
    ),
)

#: El lote, para que el reset de demo pueda deshacerlo entero. `batch_id` es
#: texto en el esquema, no un UUID, asi que se usa un nombre legible: quien lo
#: vea en la base sabra de donde salieron estas filas.
_BATCH_ID = "m12-real-tracks"


async def main() -> int:
    settings = load_settings()
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    insertadas = 0
    try:
        async with engine.begin() as connection:
            for pista in _TRACKS:
                creada = await _insert_track(connection, pista)
                insertadas += 1 if creada else 0
                estado = "insertada" if creada else "ya estaba"
                print(f"  {estado:10} {pista.title!r} — {pista.artist}")
                print(f"             ({pista.porque})")
    finally:
        await engine.dispose()

    print(f"\n{insertadas} pista(s) nueva(s). Se deshacen con el reset de la semilla de demo.")
    return 0


async def _insert_track(connection, pista: RealTrack) -> bool:
    """Inserta artista, álbum y pista si no estaban. Idempotente por título.

    Idempotente porque un script de desarrollo se ejecuta dos veces por
    accidente, y dejar duplicados en el catálogo convertiría una comodidad en un
    problema de datos.
    """
    existente = await connection.scalar(
        text("SELECT id FROM track WHERE title_normalized = :norm"),
        {"norm": normalize_v1(pista.title)},
    )
    if existente is not None:
        return False

    artist_id = await _get_or_create_artist(connection, pista.artist)
    album_id = await _get_or_create_album(connection, pista.album, artist_id)
    track_id = uuid.uuid4()

    await connection.execute(
        text(
            "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
            "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
            "remaster_year, is_official_audio, variant_key, normalizer_version, "
            "merged_into_id, created_at) "
            "VALUES (:id, :title, :norm, :artist_id, :ms, NULL, 'original', 'unknown', "
            "'', NULL, true, :variant, 1, NULL, now())"
        ),
        {
            "id": track_id,
            "title": pista.title,
            "norm": normalize_v1(pista.title),
            "artist_id": artist_id,
            "ms": pista.duration_s * 1000,
            "variant": f"{normalize_v1(pista.title)}|{normalize_v1(pista.artist)}",
        },
    )
    await connection.execute(
        text(
            "INSERT INTO track_artist (track_id, artist_id, role, position) "
            "VALUES (:track_id, :artist_id, 'primary', 0)"
        ),
        {"track_id": track_id, "artist_id": artist_id},
    )
    await connection.execute(
        text(
            "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
            "VALUES (:album_id, :track_id, 1, 1)"
        ),
        {"album_id": album_id, "track_id": track_id},
    )
    await _mark_as_demo(connection, "track", track_id)
    return True


async def _get_or_create_artist(connection, name: str) -> uuid.UUID:
    existente = await connection.scalar(
        text("SELECT id FROM artist WHERE name_normalized = :norm"),
        {"norm": normalize_v1(name)},
    )
    if existente is not None:
        return existente
    artist_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO artist (id, name, name_normalized, disambiguation, "
            "normalizer_version, created_at) "
            "VALUES (:id, :name, :norm, NULL, 1, now())"
        ),
        {"id": artist_id, "name": name, "norm": normalize_v1(name)},
    )
    await _mark_as_demo(connection, "artist", artist_id)
    return artist_id


async def _get_or_create_album(connection, title: str, artist_id: uuid.UUID) -> uuid.UUID:
    existente = await connection.scalar(
        text(
            "SELECT id FROM album WHERE title_normalized = :norm "
            "AND primary_artist_id = :artist_id"
        ),
        {"norm": normalize_v1(title), "artist_id": artist_id},
    )
    if existente is not None:
        return existente
    album_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
            "release_date, release_type, edition, total_tracks, normalizer_version, "
            "created_at) "
            "VALUES (:id, :title, :norm, :artist_id, NULL, 'album', 'standard', NULL, "
            "1, now())"
        ),
        {
            "id": album_id,
            "title": title,
            "norm": normalize_v1(title),
            "artist_id": artist_id,
        },
    )
    await _mark_as_demo(connection, "album", album_id)
    return album_id


async def _mark_as_demo(connection, entity_type: str, entity_id: uuid.UUID) -> None:
    """La marca que la guarda de la semilla exige y que el reset usa para
    deshacer."""
    await connection.execute(
        text(
            "INSERT INTO demo_catalog_row (entity_type, entity_id, batch_id, created_at) "
            "VALUES (:entity_type, :entity_id, :batch_id, now()) "
            "ON CONFLICT DO NOTHING"
        ),
        {"entity_type": entity_type, "entity_id": entity_id, "batch_id": _BATCH_ID},
    )


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
