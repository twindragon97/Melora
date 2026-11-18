"""S11a-3 (M24d-2): los pasos de tablas compartidas de `catalog_merge_artists` (0074) contra `melora_ci`.

`track.primary_artist_id`, `album.primary_artist_id`, `track_artist` (PK `(track_id, artist_id, role)`) y
`artist_provider_ref`. Todas compartidas: sus filas de diario llevan `user_id` NULL.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.platform.config import Settings
from tests.integration.seed_merged_artist import insertar_artista, insertar_referencia, sembrar
from tests.integration.test_catalog_merge_tracks_skeleton import (  # noqa: F401  (actor es fixture)
    _owner,
    _owner_rows,
    actor,
)

_MARK = "m24d-s11a-3"

_INSERT_AUDIT_SQL = text(
    "INSERT INTO audit_event (id, action, outcome, resource_type, resource_id, actor_kind, actor_user_id, "
    "actor_session_id, change_summary) VALUES (:id, 'catalog.artist.merged', 'succeeded', 'artist', "
    ":resource_id, 'user', :user_id, :session_id, CAST(:summary AS jsonb))"
)
_CALL_SQL = text(
    "SELECT merge_id FROM public.catalog_merge_artists("
    "CAST(:merge_id AS uuid), CAST(:absorbed AS uuid), CAST(:survivor AS uuid), :reason)"
)


async def _insertar_pista(connection, artist_id: uuid.UUID) -> uuid.UUID:
    track_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO track (id, title, title_normalized, primary_artist_id, duration_ms_canonical, isrc, "
            "version_type, explicitness, version_label, remaster_year, is_official_audio, variant_key, "
            "normalizer_version, merged_into_id, created_at) VALUES (:id, :t, :t, :a, 200000, NULL, 'original', "
            "'explicit', '', NULL, true, :vk, 1, NULL, :now)"
        ),
        {"id": track_id, "t": _MARK, "a": artist_id, "vk": uuid.uuid4().hex, "now": datetime.now(timezone.utc)},
    )
    return track_id


async def _insertar_album(connection, artist_id: uuid.UUID) -> uuid.UUID:
    album_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO album (id, title, title_normalized, primary_artist_id, release_date, release_type, "
            "edition, total_tracks, normalizer_version, created_at) VALUES (:id, :t, :t, :a, NULL, 'album', "
            "'standard', NULL, 1, :now)"
        ),
        {"id": album_id, "t": _MARK, "a": artist_id, "now": datetime.now(timezone.utc)},
    )
    return album_id


async def _insertar_track_artist(connection, track_id, artist_id, role: str, position: int = 0) -> None:
    await connection.execute(
        text("INSERT INTO track_artist (track_id, artist_id, role, position) VALUES (:t, :a, :r, :p)"),
        {"t": track_id, "a": artist_id, "r": role, "p": position},
    )


@pytest.fixture
async def mundo(test_db_env: Settings, actor):  # noqa: F811
    """Dos artistas vivos (A, B); limpia lo sembrado (`actor` limpia merges y auditoria)."""
    datos: dict = {}

    async def fill(connection) -> None:
        datos["a"] = await insertar_artista(connection, _MARK)
        datos["b"] = await insertar_artista(connection, _MARK)

    await sembrar(test_db_env, fill)
    yield datos["a"], datos["b"]
    await _owner(test_db_env, "DELETE FROM catalog_merge", {})
    await _owner(test_db_env, f"DELETE FROM track WHERE title = '{_MARK}'", {})  # arrastra track_artist
    await _owner(test_db_env, f"DELETE FROM album WHERE title = '{_MARK}'", {})
    await _owner(test_db_env, f"DELETE FROM artist_provider_ref WHERE external_id LIKE '{_MARK}%'", {})
    await _owner(test_db_env, f"DELETE FROM artist WHERE name = '{_MARK}'", {})


async def _merge_artists(settings: Settings, actor_ids, absorbed: uuid.UUID, survivor: uuid.UUID) -> uuid.UUID:
    user_id, session_id = actor_ids
    merge_id = uuid.uuid4()
    engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                _INSERT_AUDIT_SQL,
                {
                    "id": uuid.uuid4(),
                    "resource_id": str(absorbed),
                    "user_id": user_id,
                    "session_id": session_id,
                    "summary": json.dumps({"merge_id": str(merge_id)}),
                },
            )
            await connection.execute(
                _CALL_SQL,
                {"merge_id": str(merge_id), "absorbed": str(absorbed), "survivor": str(survivor), "reason": None},
            )
    finally:
        await engine.dispose()
    return merge_id


async def _journal(settings: Settings, merge_id: uuid.UUID, table: str) -> list[tuple]:
    rows = await _owner_rows(
        settings,
        "SELECT user_id, row_key, before, action FROM catalog_merge_moved_row "
        "WHERE merge_id = :m AND table_name = :t ORDER BY seq",
        {"m": merge_id, "t": table},
    )
    return [tuple(row) for row in rows]


async def test_track_primary_artist_pasa_a_b(test_db_env: Settings, actor, mundo) -> None:
    a, b = mundo
    pista = await _sembrar(test_db_env, lambda c: _insertar_pista(c, a))

    merge_id = await _merge_artists(test_db_env, actor, a, b)

    rows = await _owner_rows(test_db_env, "SELECT primary_artist_id FROM track WHERE id = :i", {"i": pista})
    assert rows[0][0] == b
    assert await _journal(test_db_env, merge_id, "track") == [
        (None, {"id": str(pista)}, {"primary_artist_id": str(a)}, "updated")
    ]


async def test_album_primary_artist_pasa_a_b(test_db_env: Settings, actor, mundo) -> None:
    a, b = mundo
    album = await _sembrar(test_db_env, lambda c: _insertar_album(c, a))

    merge_id = await _merge_artists(test_db_env, actor, a, b)

    rows = await _owner_rows(test_db_env, "SELECT primary_artist_id FROM album WHERE id = :i", {"i": album})
    assert rows[0][0] == b
    assert await _journal(test_db_env, merge_id, "album") == [
        (None, {"id": str(album)}, {"primary_artist_id": str(a)}, "updated")
    ]


async def test_track_artist_sin_colision_se_mueve(test_db_env: Settings, actor, mundo) -> None:
    a, b = mundo

    async def fill(c):
        pista = await _insertar_pista(c, a)
        await _insertar_track_artist(c, pista, a, "primary")
        return pista

    pista = await _sembrar(test_db_env, fill)

    merge_id = await _merge_artists(test_db_env, actor, a, b)

    rows = await _owner_rows(test_db_env, "SELECT artist_id, role FROM track_artist WHERE track_id = :t", {"t": pista})
    assert [tuple(r) for r in rows] == [(b, "primary")]
    assert await _journal(test_db_env, merge_id, "track_artist") == [
        (None, {"track_id": str(pista), "artist_id": str(b), "role": "primary"}, {"artist_id": str(a)}, "updated")
    ]


async def test_track_artist_con_colision_borra_la_de_a_y_la_deja_en_el_diario(
    test_db_env: Settings, actor, mundo
) -> None:
    a, b = mundo

    async def fill(c):
        pista = await _insertar_pista(c, a)
        await _insertar_track_artist(c, pista, a, "primary", 0)
        await _insertar_track_artist(c, pista, b, "primary", 1)  # choca: (pista, B, primary)
        await _insertar_track_artist(c, pista, a, "featured", 2)  # no choca: se mueve
        return pista

    pista = await _sembrar(test_db_env, fill)

    merge_id = await _merge_artists(test_db_env, actor, a, b)

    rows = await _owner_rows(
        test_db_env, "SELECT artist_id, role, position FROM track_artist WHERE track_id = :t ORDER BY role", {"t": pista}
    )
    assert [tuple(r) for r in rows] == [(b, "featured", 2), (b, "primary", 1)]
    journal = await _journal(test_db_env, merge_id, "track_artist")
    assert [(row[0], row[1]["role"], row[3]) for row in journal] == [
        (None, "primary", "deleted"),
        (None, "featured", "updated"),
    ]
    assert journal[0][2] == {
        "track_id": str(pista),
        "artist_id": str(a),
        "role": "primary",
        "position": 0,
    }


async def test_artist_provider_ref_pasa_a_b(test_db_env: Settings, actor, mundo) -> None:
    a, b = mundo
    canal = f"{_MARK}-canal"

    async def fill(c):
        await insertar_referencia(c, a, canal)

    await _sembrar(test_db_env, fill)

    merge_id = await _merge_artists(test_db_env, actor, a, b)

    rows = await _owner_rows(
        test_db_env, "SELECT artist_id FROM artist_provider_ref WHERE external_id = :e", {"e": canal}
    )
    assert rows[0][0] == b
    assert await _journal(test_db_env, merge_id, "artist_provider_ref") == [
        (None, {"provider": "youtube_music", "external_id": canal}, {"artist_id": str(a)}, "updated")
    ]


async def _sembrar(settings: Settings, rellenar):
    """Como `sembrar`, pero devuelve lo que devuelve la funcion de relleno."""
    salida: dict = {}

    async def fill(connection) -> None:
        salida["v"] = await rellenar(connection)

    await sembrar(settings, fill)
    return salida["v"]
