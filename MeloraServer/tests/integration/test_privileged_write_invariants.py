"""Guardas permanentes sobre las escrituras privilegiadas, contra `melora_ci`.

Recorren **todas** las funciones `SECURITY DEFINER` del esquema `public`, no una lista, de modo que
las funciones nuevas (como las del merge de duplicados) quedan cubiertas automaticamente: una funcion mal
escrita (propietario distinto de `melora_owner`, `search_path` sin `pg_temp` al final o con `public`) falla sola.

Tambien dejan dicha la dependencia del grant de 0039 (`track.artwork_id` para `melora_app`), que es lo unico
que permite a `melora_app` bloquear filas de `track`, y fijan el conjunto exacto de privilegios `UPDATE` de
columna sobre el catalogo.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

_NOW = datetime.now(timezone.utc)
_MARKER = "m24d-guards"
_MIN_DEFINER_FUNCTIONS = 18

_EXPECTED_CATALOG_COLUMN_UPDATE_GRANTS = {
    ("album", "artwork_id", "melora_app"),
    ("album", "primary_artist_id", "melora_app"),
    ("album", "release_year", "melora_app"),
    ("album", "title", "melora_app"),
    ("album", "title_normalized", "melora_app"),
    ("album", "total_tracks", "melora_app"),
    ("artist", "artwork_id", "melora_app"),
    # 0073: el worker no escribe caratulas de artista; PostgreSQL exige UPDATE sobre alguna columna para poder
    # bloquear la fila (FOR KEY SHARE) al resolver el artista vivo bajo bloqueo.
    ("artist", "artwork_id", "melora_worker"),
    ("track", "artwork_id", "melora_app"),
    ("track", "artwork_id", "melora_worker"),
}


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    yield
    await _owner_run(test_db_env, "DELETE FROM track WHERE title = :m", {"m": _MARKER})
    await _owner_run(test_db_env, "DELETE FROM artist WHERE name = :m", {"m": _MARKER})


async def _owner_run(settings: Settings, sql: str, params: dict) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params)
    finally:
        await engine.dispose()


async def _owner_rows(settings: Settings, sql: str) -> list:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return list((await connection.execute(text(sql))).all())
    finally:
        await engine.dispose()


async def _insert_track(settings: Settings) -> uuid.UUID:
    artist_id, track_id = uuid.uuid4(), uuid.uuid4()
    await _owner_run(
        settings,
        "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
        "VALUES (:id, :m, :m, 1, :now)",
        {"id": artist_id, "m": _MARKER, "now": _NOW},
    )
    await _owner_run(
        settings,
        "INSERT INTO track (id, title, title_normalized, primary_artist_id, duration_ms_canonical, "
        "version_type, explicitness, version_label, is_official_audio, variant_key, normalizer_version, "
        "created_at) VALUES (:id, :m, :m, :artist_id, 200000, 'original', 'explicit', "
        "'', true, 'v1', 1, :now)",
        {"id": track_id, "artist_id": artist_id, "m": _MARKER, "now": _NOW},
    )
    return track_id


async def test_every_security_definer_function_is_owned_by_owner_with_a_safe_search_path(
    test_db_env: Settings,
) -> None:
    rows = await _owner_rows(
        test_db_env,
        "SELECT p.proname, pg_get_userbyid(p.proowner), p.proconfig "
        "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE p.prosecdef AND n.nspname = 'public' ORDER BY p.proname",
    )
    assert len(rows) >= _MIN_DEFINER_FUNCTIONS, f"solo {len(rows)} funciones definer: la consulta esta rota"

    problems: list[str] = []
    for name, owner, config in rows:
        if owner != "melora_owner":
            problems.append(f"{name}: propietario {owner!r}, debe ser 'melora_owner'")
        search_paths = [entry for entry in (config or []) if entry.startswith("search_path=")]
        if len(search_paths) != 1:
            problems.append(f"{name}: sin search_path fijado en proconfig ({config})")
            continue
        entries = [part.strip() for part in search_paths[0].removeprefix("search_path=").split(",")]
        if entries[-1] != "pg_temp":
            problems.append(f"{name}: search_path no termina en pg_temp ({search_paths[0]})")
        if "public" in entries:
            problems.append(f"{name}: search_path incluye public ({search_paths[0]})")
    assert not problems, "funciones SECURITY DEFINER inseguras:\n" + "\n".join(problems)


async def test_app_role_can_lock_track_rows_for_update(test_db_env: Settings) -> None:
    track_id = await _insert_track(test_db_env)

    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            locked = await connection.scalar(
                text("SELECT id FROM track WHERE id = :id FOR UPDATE"), {"id": track_id}
            )
    finally:
        await engine.dispose()

    assert locked == track_id, (
        "melora_app no puede hacer SELECT ... FOR UPDATE sobre track: el grant track.artwork_id (0039) "
        "es lo que lo habilita y el merge de duplicados lo necesita"
    )


async def test_column_update_grants_on_catalog_tables_are_exactly_the_known_set(
    test_db_env: Settings,
) -> None:
    rows = await _owner_rows(
        test_db_env,
        "SELECT table_name, column_name, grantee FROM information_schema.column_privileges "
        "WHERE table_schema = 'public' AND table_name IN ('track', 'artist', 'album') "
        "AND privilege_type = 'UPDATE' AND grantee <> 'melora_owner'",
    )
    actual = {tuple(row) for row in rows}

    assert actual == _EXPECTED_CATALOG_COLUMN_UPDATE_GRANTS, (
        "cambio en los UPDATE de columna sobre track/artist/album. Ojo: track.artwork_id para melora_app "
        "(0039) es lo que habilita el bloqueo de filas (FOR UPDATE / FOR KEY SHARE) del merge; retirarlo "
        "rompe el merge de duplicados en tiempo de ejecucion. "
        f"Faltan: {sorted(_EXPECTED_CATALOG_COLUMN_UPDATE_GRANTS - actual)}; "
        f"sobran: {sorted(actual - _EXPECTED_CATALOG_COLUMN_UPDATE_GRANTS)}"
    )


async def test_worker_role_can_update_only_artwork_id_on_artist(test_db_env: Settings) -> None:
    # Solo `artwork_id` (0073, para poder bloquear filas); nunca `merged_into_id`, que redirige artistas.
    rows = await _owner_rows(
        test_db_env,
        "SELECT column_name FROM information_schema.column_privileges "
        "WHERE table_schema = 'public' AND table_name = 'artist' AND privilege_type = 'UPDATE' "
        "AND grantee = 'melora_worker'",
    )

    assert [row[0] for row in rows] == ["artwork_id"], (
        f"melora_worker debe tener UPDATE solo sobre artist.artwork_id: {rows}"
    )
