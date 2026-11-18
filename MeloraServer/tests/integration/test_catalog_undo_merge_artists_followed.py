"""S11b-2t (M24d-2): la rama `followed_artist` del undo de artistas (0074), con merge y undo REALES.

Una ida y vuelta sola se queda verde aunque la rama pierda su guarda (`AND followed_at = (subconsulta)`), porque
entre el merge y el deshacer nadie cambia nada. Por eso hay dos familias:

1. ida y vuelta de las tres formas (`inserted`, `updated`, `deleted`) y del empate de `followed_at` (improvements §57);
2. cambio del usuario ENTRE el merge y el undo (deja de seguir a B y lo vuelve a seguir con otra fecha), que es lo
   que de verdad ejercita la guarda.

Lo que ya cubre el lado del merge (`test_catalog_merge_artists_private.py`) no se repite aqui.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.platform.config import Settings
from tests.integration.test_catalog_merge_artists_private import (  # noqa: F401  (mundo es fixture)
    _BASE,
    _NUEVO,
    _VIEJO,
    _follow,
    _follows,
    mundo,
)
from tests.integration.test_catalog_merge_tracks_skeleton import _owner, actor  # noqa: F401  (actor es fixture)
from tests.integration.test_catalog_undo_merge_artists_gate import _deshacer, _fusionar

_OTRO = _BASE + timedelta(days=60)  # la fecha con la que el usuario "vuelve a seguir" despues del merge


async def _refollow(settings: Settings, user_id: uuid.UUID, artist_id: uuid.UUID, followed_at: datetime) -> None:
    """El usuario deja de seguir al artista y lo vuelve a seguir con otra fecha."""
    await _owner(
        settings, "DELETE FROM followed_artist WHERE user_id = :u AND artist_id = :a", {"u": user_id, "a": artist_id}
    )
    await _follow(settings, user_id, artist_id, followed_at)


async def _estado(settings: Settings, user_id: uuid.UUID) -> list[tuple]:
    return sorted(await _follows(settings, user_id))


async def _acciones_del_diario(settings: Settings, merge_id: uuid.UUID) -> list[str]:
    """Las `action` de las filas de `followed_artist` del diario, en orden de `seq`."""
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return list(
                await connection.scalars(
                    text(
                        "SELECT action FROM catalog_merge_moved_row WHERE merge_id = :m "
                        "AND table_name = 'followed_artist' ORDER BY seq"
                    ),
                    {"m": merge_id},
                )
            )
    finally:
        await engine.dispose()


# ---------- 1. Ida y vuelta de las tres formas ----------


async def test_ida_y_vuelta_inserted(test_db_env: Settings, actor, mundo) -> None:
    a, b, u1, _ = mundo
    await _follow(test_db_env, u1, a, _VIEJO)  # sigue a A y no a B
    antes = await _estado(test_db_env, u1)

    merge_id = await _fusionar(test_db_env, actor, a, b)
    assert await _estado(test_db_env, u1) == [(b, _VIEJO)]
    await _deshacer(test_db_env, actor, merge_id)

    assert await _estado(test_db_env, u1) == antes == [(a, _VIEJO)]


async def test_ida_y_vuelta_updated(test_db_env: Settings, actor, mundo) -> None:
    a, b, u1, _ = mundo
    await _follow(test_db_env, u1, a, _VIEJO)  # A mas antiguo: el merge mueve la fecha de B a la de A
    await _follow(test_db_env, u1, b, _NUEVO)
    antes = await _estado(test_db_env, u1)

    merge_id = await _fusionar(test_db_env, actor, a, b)
    assert await _estado(test_db_env, u1) == [(b, _VIEJO)]
    await _deshacer(test_db_env, actor, merge_id)

    assert await _estado(test_db_env, u1) == antes == sorted([(a, _VIEJO), (b, _NUEVO)])


async def test_ida_y_vuelta_deleted(test_db_env: Settings, actor, mundo) -> None:
    a, b, u1, _ = mundo
    await _follow(test_db_env, u1, a, _NUEVO)  # B mas antiguo: el merge no toca B, solo borra la fila de A
    await _follow(test_db_env, u1, b, _VIEJO)
    antes = await _estado(test_db_env, u1)

    merge_id = await _fusionar(test_db_env, actor, a, b)
    assert await _estado(test_db_env, u1) == [(b, _VIEJO)]
    await _deshacer(test_db_env, actor, merge_id)

    assert await _estado(test_db_env, u1) == antes == sorted([(a, _NUEVO), (b, _VIEJO)])


# ---------- 2. Cambio posterior al merge: lo que compra la guarda ----------


async def test_updated_con_refollow_de_b_conserva_la_fecha_nueva_y_no_repone_a(
    test_db_env: Settings, actor, mundo
) -> None:
    a, b, u1, _ = mundo
    await _follow(test_db_env, u1, a, _VIEJO)
    await _follow(test_db_env, u1, b, _NUEVO)
    merge_id = await _fusionar(test_db_env, actor, a, b)

    await _refollow(test_db_env, u1, b, _OTRO)
    await _deshacer(test_db_env, actor, merge_id)

    # B conserva la fecha del usuario (no se pisa con _NUEVO) y A no vuelve.
    assert await _estado(test_db_env, u1) == [(b, _OTRO)]


async def test_inserted_con_refollow_de_b_no_borra_b_ni_repone_a(test_db_env: Settings, actor, mundo) -> None:
    a, b, u1, _ = mundo
    await _follow(test_db_env, u1, a, _VIEJO)
    merge_id = await _fusionar(test_db_env, actor, a, b)

    await _refollow(test_db_env, u1, b, _OTRO)
    await _deshacer(test_db_env, actor, merge_id)

    # La guarda protege la fila de B (no se borra) y A no se repone.
    assert await _estado(test_db_env, u1) == [(b, _OTRO)]


# ---------- 3. Dos usuarios no se mezclan ----------


async def test_dos_usuarios_ida_y_vuelta(test_db_env: Settings, actor, mundo) -> None:
    a, b, u1, u2 = mundo
    await _follow(test_db_env, u1, a, _NUEVO)  # u1: solo A (inserted)
    await _follow(test_db_env, u2, a, _VIEJO)  # u2: los dos, A mas antiguo (updated)
    await _follow(test_db_env, u2, b, _NUEVO)

    merge_id = await _fusionar(test_db_env, actor, a, b)
    await _deshacer(test_db_env, actor, merge_id)

    assert await _estado(test_db_env, u1) == [(a, _NUEVO)]
    assert await _estado(test_db_env, u2) == sorted([(a, _VIEJO), (b, _NUEVO)])


async def test_dos_usuarios_el_cambio_de_uno_no_afecta_al_otro(test_db_env: Settings, actor, mundo) -> None:
    a, b, u1, u2 = mundo
    await _follow(test_db_env, u1, a, _VIEJO)  # u1: updated, y rehara el follow de B
    await _follow(test_db_env, u1, b, _NUEVO)
    await _follow(test_db_env, u2, a, _VIEJO)  # u2: misma forma, sin cambios despues
    await _follow(test_db_env, u2, b, _NUEVO)

    merge_id = await _fusionar(test_db_env, actor, a, b)
    await _refollow(test_db_env, u1, b, _OTRO)
    await _deshacer(test_db_env, actor, merge_id)

    assert await _estado(test_db_env, u1) == [(b, _OTRO)]
    assert await _estado(test_db_env, u2) == sorted([(a, _VIEJO), (b, _NUEVO)])


# ---------- 4. Empate de followed_at (improvements §57) ----------


async def test_empate_de_followed_at_ida_y_vuelta(test_db_env: Settings, actor, mundo) -> None:
    a, b, u1, _ = mundo
    await _follow(test_db_env, u1, a, _VIEJO)  # misma fecha exacta: el LEAST no cambia nada, no hay fila `updated`
    await _follow(test_db_env, u1, b, _VIEJO)
    antes = await _estado(test_db_env, u1)

    merge_id = await _fusionar(test_db_env, actor, a, b)
    assert await _estado(test_db_env, u1) == [(b, _VIEJO)]
    # El mecanismo, no solo el resultado: con las fechas iguales el LEAST no cambia el valor de B, asi que el paso
    # 10 del merge **no** emite fila `updated`. Si un cambio futuro en el merge la emitiera, esto sale rojo aqui.
    assert await _acciones_del_diario(test_db_env, merge_id) == ["deleted"]
    await _deshacer(test_db_env, actor, merge_id)

    # La rama `deleted` cae en la comprobacion de sola existencia: A vuelve y B conserva su fecha.
    assert await _estado(test_db_env, u1) == antes == sorted([(a, _VIEJO), (b, _VIEJO)])
