"""M24d S4b-2: lo que cuenta como dato del usuario sobre una pista **fusionada** (A) cuenta como su superviviente (B).

`listen` y `mix_candidate_resolution` no se reescriben al fusionar. Cuatro lectores los perdian o los duplicaban:
R2 y R0 filtraban `merged_into_id IS NULL`; el recuento de escuchas de un album y el del perfil agrupaban por la
pista de la escuela vieja. Las pruebas siembran escuchas de A **y** de B y exigen el **total**: resolver sin sumar
seria peor que no resolver.

Todas las pistas sembradas comparten clave (`artista`, `pista`); aqui A y B llevan claves propias, porque con la
misma clave el perfil ya sumaba y la prueba seria vacua.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.lastfm.loved_free_stages import LovedFreeStages
from melora.lastfm.loved_item_store import LovedItem
from melora.personalization.candidate_memory_store import PostgresCandidateMemoryStore
from melora.personalization.generation_snapshot_store import _SELECT_ALBUM_LISTENS, _read_album_entry_track
from melora.personalization.profile_store import _SELECT_LISTEN_TRACKS
from melora.personalization.ytm_budget_store import ResolutionClass
from tests.integration.test_lastfm_t2 import Stack, _migrated, stack  # noqa: F401
from tests.integration.test_merged_track_playback_routes import _Pair, pair  # noqa: F401

Key = tuple[str, str]


def _ago(**kwargs: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(**kwargs)


async def _own_keys(stack: Stack, track_id: uuid.UUID, tag: str) -> Key:
    """Da a la pista una clave propia (artista y titulo normalizados) y la devuelve."""
    suffix = uuid.uuid4().hex[:10]
    key = (f"art-{tag}-{suffix}", f"tit-{tag}-{suffix}")
    async with stack.engine.begin() as connection:
        await connection.execute(
            text("UPDATE track SET title_normalized = :t WHERE id = :id"), {"t": key[1], "id": track_id}
        )
        await connection.execute(
            text(
                "UPDATE artist SET name_normalized = :a "
                "WHERE id = (SELECT primary_artist_id FROM track WHERE id = :id)"
            ),
            {"a": key[0], "id": track_id},
        )
    return key


async def _listen_n(pair: _Pair, user_id: uuid.UUID, track_id: uuid.UUID, count: int) -> None:
    for number in range(count):
        await pair.stack.world.listen(user_id, track_id, _ago(minutes=60 - number))


def _loved(key: Key) -> LovedItem:
    return LovedItem(
        user_id=uuid.uuid4(),
        artist_key=key[0],
        title_key=key[1],
        artist_name="x",
        title="x",
        loved_at=None,
        normalizer_version=NORMALIZER_VERSION,
        resolution_class=ResolutionClass.LOVED_INCREMENTAL,
    )


# --- 1. R2: la clave que casaba con A devuelve B ---------------------------------------------------


async def test_r2_la_clave_de_la_absorbida_casa_con_la_superviviente(pair: _Pair) -> None:
    key_a = await _own_keys(pair.stack, pair.absorbed, "a")
    key_b = await _own_keys(pair.stack, pair.survivor, "b")
    assert key_a != key_b  # si no, la prueba no distingue
    store = PostgresCandidateMemoryStore(pair.stack.engine)

    matches = await store.exact_catalog_matches([key_a, key_b])

    assert matches == {key_a: pair.survivor, key_b: pair.survivor}


# --- 2. R0: un loved ya resuelto a A se resuelve directo a B ---------------------------------------


async def test_r0_el_loved_recordado_sobre_la_absorbida_se_resuelve_a_la_superviviente(pair: _Pair) -> None:
    key = (f"art-r0-{uuid.uuid4().hex[:10]}", f"tit-r0-{uuid.uuid4().hex[:10]}")
    async with pair.stack.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO mix_candidate_resolution "
                "(artist_key, title_key, normalizer_version, outcome, track_id, checked_at, expires_at) "
                "VALUES (:a, :t, :v, 'resolved', :track, now(), NULL)"
            ),
            {"a": key[0], "t": key[1], "v": NORMALIZER_VERSION, "track": pair.absorbed},
        )
    try:
        stages = LovedFreeStages(pair.stack.engine, PostgresCandidateMemoryStore(pair.stack.engine))
        hit = await stages.find(_loved(key))
    finally:
        async with pair.stack.engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM mix_candidate_resolution WHERE artist_key = :a AND title_key = :t"),
                {"a": key[0], "t": key[1]},
            )

    assert hit is not None
    assert (hit.track_id, hit.via) == (pair.survivor, "r0")


# --- 3. escuchas de un album: las de A se suman a las de B -----------------------------------------


async def test_escuchas_del_album_suman_las_de_la_absorbida_aunque_el_album_solo_liste_a_la_superviviente(
    pair: _Pair,
) -> None:
    user_id, _ = await pair.stack.login()
    await _listen_n(pair, user_id, pair.absorbed, 2)
    await _listen_n(pair, user_id, pair.survivor, 1)

    async with pair.stack.engine.connect() as connection:
        rows = (
            await connection.execute(_SELECT_ALBUM_LISTENS, {"user_id": user_id, "track_ids": [pair.survivor]})
        ).all()

    assert [(row.track_id, row.listens) for row in rows] == [(pair.survivor, 3)]


async def test_la_pista_de_entrada_del_album_cuenta_las_escuchas_sumadas(pair: _Pair) -> None:
    """`plain` tiene 2 escuchas y B solo 1 propia: B gana unicamente si se le suman las 2 de A (total 3)."""
    user_id, _ = await pair.stack.login()
    album_id = await pair.stack.world.album(pair.plain, pair.survivor)
    await _listen_n(pair, user_id, pair.plain, 2)
    await _listen_n(pair, user_id, pair.absorbed, 2)
    await _listen_n(pair, user_id, pair.survivor, 1)

    async with pair.stack.engine.connect() as connection:
        entry = await _read_album_entry_track(connection, user_id, album_id, use_listening_history=True)

    assert entry == pair.survivor


async def test_album_que_lista_a_y_b_devuelve_la_viva_una_sola_vez(pair: _Pair) -> None:
    user_id, _ = await pair.stack.login()
    album_id = await pair.stack.world.album(pair.absorbed, pair.survivor)
    # Sin escuchas todas valen 0 y gana la primera por posicion: sin resolver seria A.

    async with pair.stack.engine.connect() as connection:
        entry = await _read_album_entry_track(connection, user_id, album_id, use_listening_history=True)

    assert entry == pair.survivor  # y nunca la absorbida, que no es una pista viva


# --- 4. perfil: A y B con claves distintas salen como una fila con el total ------------------------


async def test_perfil_suma_las_escuchas_de_la_absorbida_bajo_la_clave_de_la_superviviente(pair: _Pair) -> None:
    key_a = await _own_keys(pair.stack, pair.absorbed, "pa")
    key_b = await _own_keys(pair.stack, pair.survivor, "pb")
    assert key_a != key_b
    user_id, _ = await pair.stack.login()
    await _listen_n(pair, user_id, pair.absorbed, 2)
    await _listen_n(pair, user_id, pair.survivor, 1)

    async with pair.stack.engine.connect() as connection:
        rows = (await connection.execute(_SELECT_LISTEN_TRACKS, {"user_id": user_id})).mappings().all()

    assert [(row["artist_key"], row["title_key"], row["listens"]) for row in rows] == [(*key_b, 3)]


# --- 5. readiness: el recuento por artista sale bajo el artista de B, como el del perfil -----------


async def test_readiness_cuenta_las_escuchas_de_la_absorbida_bajo_el_artista_de_la_superviviente(
    pair: _Pair,
) -> None:
    from melora.lastfm.readiness_store import _SELECT_LOCAL_LISTENS

    artist_a, _ = await _own_keys(pair.stack, pair.absorbed, "ra")
    artist_b, _ = await _own_keys(pair.stack, pair.survivor, "rb")
    assert artist_a != artist_b  # artistas propios: con el mismo artista la prueba seria vacua
    user_id, _ = await pair.stack.login()
    await _listen_n(pair, user_id, pair.absorbed, 2)
    await _listen_n(pair, user_id, pair.survivor, 1)

    async with pair.stack.engine.connect() as connection:
        rows = (await connection.execute(_SELECT_LOCAL_LISTENS, {"user_id": user_id})).mappings().all()

    assert [(row["artist_key"], row["listens"]) for row in rows] == [(artist_b, 3)]


# --- 6. y 7. las dos ventanas «desde» (radio sugerida y recomendaciones): mismo criterio -----------


async def _since_rows(pair: _Pair, statement, tag: str) -> tuple[str, str, list]:  # type: ignore[no-untyped-def]
    artist_a, _ = await _own_keys(pair.stack, pair.absorbed, f"{tag}a")
    artist_b, _ = await _own_keys(pair.stack, pair.survivor, f"{tag}b")
    assert artist_a != artist_b  # artistas propios: con el mismo artista la prueba seria vacua
    user_id, _ = await pair.stack.login()
    await _listen_n(pair, user_id, pair.absorbed, 2)
    await _listen_n(pair, user_id, pair.survivor, 1)
    since = datetime.now(timezone.utc) - timedelta(days=1)
    async with pair.stack.engine.connect() as connection:
        rows = (await connection.execute(statement, {"user_id": user_id, "since": since})).all()
    return artist_a, artist_b, [(row[0], row[1]) for row in rows]


async def test_radio_sugerida_cuenta_las_escuchas_de_la_absorbida_bajo_el_artista_de_la_superviviente(
    pair: _Pair,
) -> None:
    from melora.personalization.generation_snapshot_store import _SELECT_LISTENS_SINCE

    _, artist_b, rows = await _since_rows(pair, _SELECT_LISTENS_SINCE, "sr")
    assert rows == [(artist_b, 3)]


async def test_recomendaciones_cuentan_las_escuchas_de_la_absorbida_bajo_el_artista_de_la_superviviente(
    pair: _Pair,
) -> None:
    from melora.personalization.recommendation_store import _LISTENS_SINCE

    _, artist_b, rows = await _since_rows(pair, _LISTENS_SINCE, "rc")
    assert rows == [(artist_b, 3)]
