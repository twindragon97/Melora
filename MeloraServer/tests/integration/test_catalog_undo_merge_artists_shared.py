"""S11b-3t (M24d-2): los siete manejadores compartidos del undo de artistas (0074) con la funcion REAL.

Cada manejador tiene su ida y vuelta (merge real, undo real, el estado vuelve al de antes). Pero una ida y vuelta
se queda verde aunque la rama pierda su guarda, porque entre el merge y el undo nadie cambia nada (medido en
S11b-2t). Por eso, para #2 (caratula), #3 (pista), #4 (album), #6 (credito movido) y #7 (referencia) hay ademas el
caso con un cambio posterior al merge, que es el que ve ponerse rojo la guarda. El #5 tiene la prueba de la pista
borrada, que ve la guarda `EXISTS` del reinsertado.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from melora.platform.config import Settings
from tests.integration.seed_merged_artist import insertar_artista, insertar_referencia, sembrar
from tests.integration.test_catalog_merge_artists_lock import (  # noqa: F401  (par_vivo es fixture)
    _MARK as _MARCA_ARTISTAS,
    par_vivo,
)
from tests.integration.test_catalog_merge_artists_shared import (
    _MARK as _MARCA_FILAS,
    _insertar_album,
    _insertar_pista,
    _insertar_track_artist,
)
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401  (actor es fixture)
    _owner,
    _owner_rows,
    actor,
)
from tests.integration.test_catalog_undo_merge_artists_gate import _deshacer, _fusionar, _undone_at

_PREFIJO_CANAL = "m24d-s11b-3t"


async def _sembrado(settings: Settings, rellenar):
    """Como `sembrar`, pero devuelve lo que devuelve la funcion de relleno."""
    salida: dict = {}

    async def fill(connection) -> None:
        salida["v"] = await rellenar(connection)

    await sembrar(settings, fill)
    return salida["v"]


async def _artista_extra(settings: Settings, merged_into: uuid.UUID | None = None) -> uuid.UUID:
    """Un artista mas con el nombre que `par_vivo` ya limpia al terminar."""

    async def fill(connection) -> uuid.UUID:
        artist_id = await insertar_artista(connection, _MARCA_ARTISTAS)
        if merged_into is not None:
            await connection.execute(
                text("UPDATE artist SET merged_into_id = :m WHERE id = :i"), {"m": merged_into, "i": artist_id}
            )
        return artist_id

    return await _sembrado(settings, fill)


async def _caratula(settings: Settings) -> uuid.UUID:
    async def fill(connection) -> uuid.UUID:
        artwork_id = uuid.uuid4()
        await connection.execute(
            text("INSERT INTO artwork (id, kind, state, content_hash) VALUES (:id, 'cover', 'available', :h)"),
            {"id": artwork_id, "h": uuid.uuid4().hex * 2},
        )
        return artwork_id

    return await _sembrado(settings, fill)


async def _valor(settings: Settings, sql: str, params: dict):
    rows = await _owner_rows(settings, sql, params)
    return rows[0][0] if rows else None


@pytest.fixture
async def limpieza(test_db_env: Settings, par_vivo):  # noqa: F811
    """Borra lo que siembran estas pruebas ANTES de que `par_vivo` borre los artistas."""
    caratulas: list[uuid.UUID] = []
    yield caratulas
    await _owner(test_db_env, f"DELETE FROM track WHERE title = '{_MARCA_FILAS}'", {})  # arrastra track_artist
    await _owner(test_db_env, f"DELETE FROM album WHERE title = '{_MARCA_FILAS}'", {})
    await _owner(
        test_db_env, f"DELETE FROM artist_provider_ref WHERE external_id LIKE '{_PREFIJO_CANAL}%'", {}
    )
    await _owner(test_db_env, "UPDATE artist SET artwork_id = NULL WHERE artwork_id = ANY(:ids)", {"ids": caratulas})
    await _owner(test_db_env, "DELETE FROM artwork WHERE id = ANY(:ids)", {"ids": caratulas})


# --- #1 artist.merged_into_id (cadena) ---------------------------------------------------------------------------


async def test_cadena_vuelve_a_apuntar_al_absorbido(test_db_env: Settings, actor, par_vivo, limpieza) -> None:
    a, b = par_vivo
    c = await _artista_extra(test_db_env, merged_into=a)

    merge_id = await _fusionar(test_db_env, actor, a, b)
    assert await _valor(test_db_env, "SELECT merged_into_id FROM artist WHERE id = :i", {"i": c}) == b

    await _deshacer(test_db_env, actor, merge_id)

    assert await _valor(test_db_env, "SELECT merged_into_id FROM artist WHERE id = :i", {"i": c}) == a
    assert await _valor(test_db_env, "SELECT merged_into_id FROM artist WHERE id = :i", {"i": a}) is None


# --- #2 artist.artwork_id ----------------------------------------------------------------------------------------


async def test_caratula_ida_y_vuelta(test_db_env: Settings, actor, par_vivo, limpieza) -> None:
    a, b = par_vivo
    x = await _caratula(test_db_env)
    limpieza.append(x)
    await _owner(test_db_env, "UPDATE artist SET artwork_id = :w WHERE id = :a", {"w": x, "a": a})

    merge_id = await _fusionar(test_db_env, actor, a, b)
    assert await _valor(test_db_env, "SELECT artwork_id FROM artist WHERE id = :i", {"i": b}) == x

    await _deshacer(test_db_env, actor, merge_id)

    assert await _valor(test_db_env, "SELECT artwork_id FROM artist WHERE id = :i", {"i": b}) is None
    assert await _valor(test_db_env, "SELECT artwork_id FROM artist WHERE id = :i", {"i": a}) == x


async def test_caratula_ganada_despues_del_merge_no_se_toca(
    test_db_env: Settings, actor, par_vivo, limpieza
) -> None:
    a, b = par_vivo
    x = await _caratula(test_db_env)
    propia = await _caratula(test_db_env)
    limpieza.extend([x, propia])
    await _owner(test_db_env, "UPDATE artist SET artwork_id = :w WHERE id = :a", {"w": x, "a": a})
    merge_id = await _fusionar(test_db_env, actor, a, b)
    await _owner(test_db_env, "UPDATE artist SET artwork_id = :w WHERE id = :b", {"w": propia, "b": b})

    await _deshacer(test_db_env, actor, merge_id)

    assert await _valor(test_db_env, "SELECT artwork_id FROM artist WHERE id = :i", {"i": b}) == propia
    assert await _undone_at(test_db_env, merge_id) is not None


async def test_caratula_del_absorbido_cambiada_despues_del_merge_B_vuelve_a_null(
    test_db_env: Settings, actor, par_vivo, limpieza
) -> None:
    """D-375: la guarda compara contra la caratula que el paso 9 copio (el diario), no contra la viva de A."""
    a, b = par_vivo
    x = await _caratula(test_db_env)
    y = await _caratula(test_db_env)
    limpieza.extend([x, y])
    await _owner(test_db_env, "UPDATE artist SET artwork_id = :w WHERE id = :a", {"w": x, "a": a})
    merge_id = await _fusionar(test_db_env, actor, a, b)
    assert await _valor(test_db_env, "SELECT artwork_id FROM artist WHERE id = :i", {"i": b}) == x
    await _owner(test_db_env, "UPDATE artist SET artwork_id = :w WHERE id = :a", {"w": y, "a": a})

    await _deshacer(test_db_env, actor, merge_id)

    assert await _valor(test_db_env, "SELECT artwork_id FROM artist WHERE id = :i", {"i": b}) is None
    assert await _valor(test_db_env, "SELECT artwork_id FROM artist WHERE id = :i", {"i": a}) == y


async def test_caratula_desalojada_por_el_conserje_no_hace_fallar_el_undo(
    test_db_env: Settings, actor, par_vivo, limpieza
) -> None:
    """D-374: el conserje no borra la fila de `artwork` ni toca `artist`; solo la deja `pending` sin hash.

    El peor caso real es que la caratula se vuelva a descargar sola, no que se pierda.
    """
    a, b = par_vivo
    x = await _caratula(test_db_env)
    propia = await _caratula(test_db_env)
    limpieza.extend([x, propia])
    await _owner(test_db_env, "UPDATE artist SET artwork_id = :w WHERE id = :a", {"w": x, "a": a})
    await _owner(test_db_env, "UPDATE artist SET artwork_id = :w WHERE id = :b", {"w": propia, "b": b})
    merge_id = await _fusionar(test_db_env, actor, a, b)
    await _owner(
        test_db_env,
        "UPDATE artwork SET state = 'pending', content_hash = NULL, evicted_at = now() WHERE id = :x",
        {"x": x},
    )

    await _deshacer(test_db_env, actor, merge_id)

    assert await _undone_at(test_db_env, merge_id) is not None
    assert await _valor(test_db_env, "SELECT artwork_id FROM artist WHERE id = :i", {"i": a}) == x
    assert await _valor(test_db_env, "SELECT count(*) FROM artwork WHERE id = :x", {"x": x}) == 1


async def test_forma_vieja_de_la_caratula_falla_en_voz_alta(
    test_db_env: Settings, actor, par_vivo, limpieza
) -> None:
    """Revision A: la rama `artist` exige `artwork_id` Y `copied_artwork_id`.

    El paso 9 escribe siempre las dos, asi que la forma anterior a D-375 (solo `artwork_id`) es inalcanzable por
    el camino normal y la fila se fabrica a mano. Si alguien relaja la condicion, el undo volveria a pasar en
    silencio: no repondria nada y ademas borraria el diario.
    """
    a, b = par_vivo
    merge_id = await _fusionar(test_db_env, actor, a, b)
    await _owner(
        test_db_env,
        "INSERT INTO catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action) "
        "SELECT :m, coalesce(max(seq), 0) + 1, 'artist', NULL, "
        "       jsonb_build_object('id', cast(:b AS text)), jsonb_build_object('artwork_id', NULL), 'updated' "
        "FROM catalog_merge_moved_row WHERE merge_id = :m",
        {"m": merge_id, "b": str(b)},
    )

    with pytest.raises(DBAPIError, match="forma de before desconocida para artist"):
        await _deshacer(test_db_env, actor, merge_id)

    assert await _undone_at(test_db_env, merge_id) is None


# --- #3 track.primary_artist_id ----------------------------------------------------------------------------------


async def test_pista_ida_y_vuelta(test_db_env: Settings, actor, par_vivo, limpieza) -> None:
    a, b = par_vivo
    pista = await _sembrado(test_db_env, lambda c: _insertar_pista(c, a))

    merge_id = await _fusionar(test_db_env, actor, a, b)
    assert await _valor(test_db_env, "SELECT primary_artist_id FROM track WHERE id = :i", {"i": pista}) == b

    await _deshacer(test_db_env, actor, merge_id)

    assert await _valor(test_db_env, "SELECT primary_artist_id FROM track WHERE id = :i", {"i": pista}) == a


async def test_pista_cambiada_despues_del_merge_se_queda(test_db_env: Settings, actor, par_vivo, limpieza) -> None:
    a, b = par_vivo
    tercero = await _artista_extra(test_db_env)
    pista = await _sembrado(test_db_env, lambda c: _insertar_pista(c, a))
    merge_id = await _fusionar(test_db_env, actor, a, b)
    await _owner(test_db_env, "UPDATE track SET primary_artist_id = :t WHERE id = :i", {"t": tercero, "i": pista})

    await _deshacer(test_db_env, actor, merge_id)

    assert await _valor(test_db_env, "SELECT primary_artist_id FROM track WHERE id = :i", {"i": pista}) == tercero


# --- #4 album.primary_artist_id ----------------------------------------------------------------------------------


async def test_album_ida_y_vuelta(test_db_env: Settings, actor, par_vivo, limpieza) -> None:
    a, b = par_vivo
    album = await _sembrado(test_db_env, lambda c: _insertar_album(c, a))

    merge_id = await _fusionar(test_db_env, actor, a, b)
    assert await _valor(test_db_env, "SELECT primary_artist_id FROM album WHERE id = :i", {"i": album}) == b

    await _deshacer(test_db_env, actor, merge_id)

    assert await _valor(test_db_env, "SELECT primary_artist_id FROM album WHERE id = :i", {"i": album}) == a


async def test_album_cambiado_despues_del_merge_se_queda(test_db_env: Settings, actor, par_vivo, limpieza) -> None:
    a, b = par_vivo
    tercero = await _artista_extra(test_db_env)
    album = await _sembrado(test_db_env, lambda c: _insertar_album(c, a))
    merge_id = await _fusionar(test_db_env, actor, a, b)
    await _owner(test_db_env, "UPDATE album SET primary_artist_id = :t WHERE id = :i", {"t": tercero, "i": album})

    await _deshacer(test_db_env, actor, merge_id)

    assert await _valor(test_db_env, "SELECT primary_artist_id FROM album WHERE id = :i", {"i": album}) == tercero


# --- #5 track_artist deleted (choque) ----------------------------------------------------------------------------


async def _pista_con_choque(settings: Settings, a: uuid.UUID, b: uuid.UUID) -> uuid.UUID:
    async def fill(connection) -> uuid.UUID:
        pista = await _insertar_pista(connection, a)
        await _insertar_track_artist(connection, pista, a, "primary", 0)
        await _insertar_track_artist(connection, pista, b, "primary", 1)  # choca con (pista, A, primary)
        return pista

    return await _sembrado(settings, fill)


async def _creditos(settings: Settings, pista: uuid.UUID) -> list[tuple]:
    rows = await _owner_rows(
        settings,
        "SELECT artist_id, role, position FROM track_artist WHERE track_id = :t ORDER BY position",
        {"t": pista},
    )
    return [tuple(r) for r in rows]


async def test_credito_borrado_por_choque_se_repone(test_db_env: Settings, actor, par_vivo, limpieza) -> None:
    a, b = par_vivo
    pista = await _pista_con_choque(test_db_env, a, b)
    antes = await _creditos(test_db_env, pista)
    assert antes == [(a, "primary", 0), (b, "primary", 1)]

    merge_id = await _fusionar(test_db_env, actor, a, b)
    assert await _creditos(test_db_env, pista) == [(b, "primary", 1)]

    await _deshacer(test_db_env, actor, merge_id)

    assert await _creditos(test_db_env, pista) == antes


async def test_pista_borrada_despues_del_merge_no_hace_fallar_el_undo(
    test_db_env: Settings, actor, par_vivo, limpieza
) -> None:
    a, b = par_vivo
    pista = await _pista_con_choque(test_db_env, a, b)
    merge_id = await _fusionar(test_db_env, actor, a, b)
    await _owner(test_db_env, "DELETE FROM track WHERE id = :i", {"i": pista})

    await _deshacer(test_db_env, actor, merge_id)  # sin el EXISTS, el FK abortaria aqui

    assert await _undone_at(test_db_env, merge_id) is not None
    assert await _creditos(test_db_env, pista) == []


# --- #6 track_artist updated -------------------------------------------------------------------------------------


async def _pista_con_credito_del_absorbido(settings: Settings, a: uuid.UUID) -> uuid.UUID:
    async def fill(connection) -> uuid.UUID:
        pista = await _insertar_pista(connection, a)
        await _insertar_track_artist(connection, pista, a, "featured", 0)
        return pista

    return await _sembrado(settings, fill)


async def test_credito_movido_ida_y_vuelta(test_db_env: Settings, actor, par_vivo, limpieza) -> None:
    a, b = par_vivo
    pista = await _pista_con_credito_del_absorbido(test_db_env, a)

    merge_id = await _fusionar(test_db_env, actor, a, b)
    assert await _creditos(test_db_env, pista) == [(b, "featured", 0)]

    await _deshacer(test_db_env, actor, merge_id)

    assert await _creditos(test_db_env, pista) == [(a, "featured", 0)]


async def test_credito_cambiado_despues_del_merge_se_queda(test_db_env: Settings, actor, par_vivo, limpieza) -> None:
    a, b = par_vivo
    tercero = await _artista_extra(test_db_env)
    pista = await _pista_con_credito_del_absorbido(test_db_env, a)
    merge_id = await _fusionar(test_db_env, actor, a, b)
    await _owner(
        test_db_env,
        "UPDATE track_artist SET artist_id = :t WHERE track_id = :i AND role = 'featured'",
        {"t": tercero, "i": pista},
    )

    await _deshacer(test_db_env, actor, merge_id)

    assert await _creditos(test_db_env, pista) == [(tercero, "featured", 0)]


# --- #7 artist_provider_ref (la ida y vuelta esta en test_catalog_undo_merge_artists_gate.py) ---------------------


async def test_referencia_reasignada_despues_del_merge_se_queda(
    test_db_env: Settings, actor, par_vivo, limpieza
) -> None:
    a, b = par_vivo
    tercero = await _artista_extra(test_db_env)
    canal = f"{_PREFIJO_CANAL}-{uuid.uuid4().hex[:12]}"

    async def referenciar(connection) -> None:
        await insertar_referencia(connection, a, canal)

    await sembrar(test_db_env, referenciar)
    merge_id = await _fusionar(test_db_env, actor, a, b)
    await _owner(
        test_db_env, "UPDATE artist_provider_ref SET artist_id = :t WHERE external_id = :e", {"t": tercero, "e": canal}
    )

    await _deshacer(test_db_env, actor, merge_id)

    dueno = await _valor(test_db_env, "SELECT artist_id FROM artist_provider_ref WHERE external_id = :e", {"e": canal})
    assert dueno == tercero
