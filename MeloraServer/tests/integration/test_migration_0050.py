"""Migración 0050 (M22b S8-1): `lastfm_loved_purge_user` y `SELECT (user_id)` del worker.

La función es `SECURITY DEFINER`: se invoca con los motores reales de los roles worker y app, que no
tienen `DELETE` directo ni permisos sobre `match_resolution`. Todas las pruebas dejan la base en `head`.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations, downgrade_to
from melora.data.schema_version import code_head_revision
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM
from tests.integration.test_migrations import _alembic_version

PREVIOUS = "0049_loved_duration_grants"
_PURGE = "SELECT * FROM lastfm_loved_purge_user(:u)"


class Seed:
    def __init__(self, owner) -> None:
        self.owner = owner
        self.user_ids: list[uuid.UUID] = []
        self.case_ids: list[uuid.UUID] = []
        self.track_ids: list[uuid.UUID] = []
        self.artist_ids: list[uuid.UUID] = []

    async def user(self, with_sync: bool = True) -> uuid.UUID:
        user_id = uuid.uuid4()
        tag = user_id.hex[:10]
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
                    "created_at, updated_at, subject_digest, digest_key_version) VALUES (:id, :n, :e, 'Purge', "
                    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                    f"'listener', 'active', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
                ),
                {"id": user_id, "n": f"prg-{tag}", "e": f"prg-{tag}@example.test"},
            )
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                    "session_key_ciphertext, session_key_key_version, status) "
                    "VALUES (:u, :n, :k, :c, 1, 'linked')"
                ),
                {"u": user_id, "n": f"Prg{tag}", "k": f"prg{tag}", "c": b"\x01sk"},
            )
            if with_sync:
                await connection.execute(
                    text("INSERT INTO lastfm_loved_sync (user_id) VALUES (:u)"), {"u": user_id}
                )
        self.user_ids.append(user_id)
        return user_id

    async def track(self) -> uuid.UUID:
        artist_id, track_id = uuid.uuid4(), uuid.uuid4()
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
                    "VALUES (:id, 'Artist', 'artist', 1, now())"
                ),
                {"id": artist_id},
            )
            await connection.execute(
                text(
                    "INSERT INTO track (id, title, title_normalized, primary_artist_id, duration_ms_canonical, "
                    "version_type, explicitness, version_label, is_official_audio, variant_key, "
                    "normalizer_version, created_at) VALUES (:id, 'T', 't', :a, 200000, 'original', "
                    "'explicit', '', true, :v, 1, now())"
                ),
                {"id": track_id, "a": artist_id, "v": f"v-{track_id.hex[:8]}"},
            )
        self.artist_ids.append(artist_id)
        self.track_ids.append(track_id)
        return track_id

    async def item(self, user_id: uuid.UUID, title: str, track_id=None, like_outcome=None) -> None:
        resolved = track_id is not None
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, "
                    "normalizer_version, resolution_class, resolution_state, track_id, like_outcome) "
                    "VALUES (:u, 'artist', :t, 'Artist Name', :t, 1, 'loved_bulk', :s, :tr, :lo)"
                ),
                {
                    "u": user_id,
                    "t": title,
                    "s": "resolved" if resolved else "pending_resolution",
                    "tr": track_id,
                    "lo": like_outcome,
                },
            )

    async def case(
        self,
        user_id: uuid.UUID,
        state: str = "queued",
        kind: str = "loved_sync",
        track_id=None,
        failure_kind: str | None = None,
    ) -> uuid.UUID:
        case_id = uuid.uuid4()
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO match_resolution (id, target_title, target_artists, source_reference, "
                    "request_kind, requested_by_user_id, state, track_id, failure_kind) "
                    "VALUES (:id, 'song', '[]'::jsonb, :s, :k, :u, :st, :t, :f)"
                ),
                {
                    "id": case_id,
                    "s": f"prg:{case_id}",
                    "k": kind,
                    "u": user_id,
                    "st": state,
                    "t": track_id,
                    "f": failure_kind,
                },
            )
        self.case_ids.append(case_id)
        return case_id

    async def case_state(self, case_id: uuid.UUID) -> tuple[str, str | None]:
        async with self.owner.connect() as connection:
            row = (
                await connection.execute(
                    text("SELECT state, failure_kind FROM match_resolution WHERE id = :i"),
                    {"i": case_id},
                )
            ).one()
            return row[0], row[1]

    async def count(self, table: str, user_id: uuid.UUID) -> int:
        async with self.owner.connect() as connection:
            return (
                await connection.execute(
                    text(f"SELECT count(*) FROM {table} WHERE user_id = :u"), {"u": user_id}
                )
            ).scalar_one()

    async def cleanup(self) -> None:
        async with self.owner.begin() as connection:
            for case_id in self.case_ids:
                await connection.execute(text("DELETE FROM match_resolution WHERE id = :i"), {"i": case_id})
            for user_id in self.user_ids:
                await connection.execute(text("DELETE FROM lastfm_loved_item WHERE user_id = :u"), {"u": user_id})
                await connection.execute(text("DELETE FROM lastfm_loved_sync WHERE user_id = :u"), {"u": user_id})
                await connection.execute(text("DELETE FROM lastfm_link WHERE user_id = :u"), {"u": user_id})
                await connection.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": user_id})
            for track_id in self.track_ids:
                await connection.execute(text("DELETE FROM track WHERE id = :i"), {"i": track_id})
            for artist_id in self.artist_ids:
                await connection.execute(text("DELETE FROM artist WHERE id = :i"), {"i": artist_id})


@pytest.fixture
async def seed(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    harness = Seed(owner)
    try:
        yield harness
    finally:
        await harness.cleanup()
        await owner.dispose()


async def _purge(url: str, user_id):
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            return (await connection.execute(text(_PURGE), {"u": user_id})).one()
    finally:
        await engine.dispose()


async def _scenario(seed: Seed) -> dict:
    """Usuario objetivo con todo lo que la función toca y lo que no; otro usuario con lo mismo."""
    target, other = await seed.user(), await seed.user()
    track = await seed.track()
    await seed.item(target, "a")
    await seed.item(target, "b", track_id=track, like_outcome="imported")
    await seed.item(other, "a")
    other_open = await seed.case(other)
    return {
        "target": target,
        "other": other,
        "other_open": other_open,
        "queued": await seed.case(target, "queued"),
        "needs_choice": await seed.case(target, "needs_choice"),
        "transient": await seed.case(target, "transient_failure", failure_kind="network"),
        "with_track": await seed.case(target, "resolved_auto", track_id=track),
        "closed": await seed.case(target, "expired"),
        "other_kind": await seed.case(target, "queued", kind="import"),
    }


@pytest.mark.parametrize("role", ["worker", "app"])
async def test_0050_purga_con_el_rol_real(seed: Seed, test_db_env: Settings, role: str) -> None:
    s = await _scenario(seed)
    url = test_db_env.worker_database_url if role == "worker" else test_db_env.app_database_url

    result = await _purge(url, s["target"])

    assert (result.items, result.syncs, result.cases) == (2, 1, 3)
    assert await seed.count("lastfm_loved_item", s["target"]) == 0
    assert await seed.count("lastfm_loved_sync", s["target"]) == 0
    for key in ("queued", "needs_choice", "transient"):
        assert await seed.case_state(s[key]) == ("expired", None), key


async def test_0050_no_toca_lo_ajeno_ni_lo_que_no_es_suyo(seed: Seed, test_db_env: Settings) -> None:
    s = await _scenario(seed)

    await _purge(test_db_env.worker_database_url, s["target"])

    # Otro usuario intacto.
    assert await seed.count("lastfm_loved_item", s["other"]) == 1
    assert await seed.count("lastfm_loved_sync", s["other"]) == 1
    assert await seed.case_state(s["other_open"]) == ("queued", None)
    # Del propio usuario: con pista, ya cerrado y de otro request_kind no se tocan.
    assert await seed.case_state(s["with_track"]) == ("resolved_auto", None)
    assert await seed.case_state(s["closed"]) == ("expired", None)
    assert await seed.case_state(s["other_kind"]) == ("queued", None)


async def test_0050_sin_datos_devuelve_ceros_y_null_lanza(seed: Seed, test_db_env: Settings) -> None:
    lonely = await seed.user(with_sync=False)
    result = await _purge(test_db_env.worker_database_url, lonely)
    assert (result.items, result.syncs, result.cases) == (0, 0, 0)

    with pytest.raises(DBAPIError, match="must not be null"):
        await _purge(test_db_env.worker_database_url, None)


async def test_0050_permisos(seed: Seed, test_db_env: Settings) -> None:
    worker, app = test_db_env.db_worker.user, test_db_env.db_app.user
    async with seed.owner.connect() as connection:

        async def scalar(sql: str, **params):
            return (await connection.execute(text(sql), params)).scalar_one()

        fn = "public.lastfm_loved_purge_user(uuid)"
        assert await scalar("SELECT has_function_privilege(:r, :f, 'EXECUTE')", r=worker, f=fn)
        assert await scalar("SELECT has_function_privilege(:r, :f, 'EXECUTE')", r=app, f=fn)
        assert not await scalar("SELECT has_function_privilege('public', :f, 'EXECUTE')", f=fn)

        # El worker sigue sin DELETE directo y sin nada sobre match_resolution.
        for table in ("lastfm_loved_item", "lastfm_loved_sync"):
            assert not await scalar("SELECT has_table_privilege(:r, :t, 'DELETE')", r=worker, t=table)
        for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
            assert not await scalar(
                "SELECT has_table_privilege(:r, 'match_resolution', :p)", r=worker, p=privilege
            ), privilege
            if privilege == "DELETE":
                continue  # no existe a nivel de columna
            assert not await scalar(
                "SELECT bool_or(has_column_privilege(:r, 'public.match_resolution', column_name, :p)) "
                "FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'match_resolution'",
                r=worker,
                p=privilege,
            ), privilege

        # Sobre lastfm_loved_sync, el worker sólo ve user_id.
        rows = await connection.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'lastfm_loved_sync' "
                "AND has_column_privilege(:r, 'public.lastfm_loved_sync', column_name, :p)"
            ),
            {"r": worker, "p": "SELECT"},
        )
        assert set(rows.scalars().all()) == {"user_id"}
        for privilege in ("INSERT", "UPDATE"):
            rows = await connection.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'lastfm_loved_sync' "
                    "AND has_column_privilege(:r, 'public.lastfm_loved_sync', column_name, :p)"
                ),
                {"r": worker, "p": privilege},
            )
            assert set(rows.scalars().all()) == set(), privilege


async def test_0050_search_path_fijado_sin_temporales(seed: Seed) -> None:
    async with seed.owner.connect() as connection:
        config = (
            await connection.execute(
                text(
                    "SELECT proconfig FROM pg_proc WHERE proname = 'lastfm_loved_purge_user' "
                    "AND prosecdef"
                )
            )
        ).scalar_one()
    assert config == ["search_path=pg_catalog, pg_temp"]


async def _function_exists(owner_url: str) -> bool:
    engine = create_async_engine(owner_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return bool(
                (
                    await connection.execute(
                        text("SELECT count(*) FROM pg_proc WHERE proname = 'lastfm_loved_purge_user'")
                    )
                ).scalar_one()
            )
    finally:
        await engine.dispose()


async def test_0050_downgrade_suelta_la_funcion_y_se_reaplica(test_db_env: Settings) -> None:
    await apply_migrations()
    try:
        await downgrade_to(PREVIOUS)
        assert await _alembic_version(test_db_env) == PREVIOUS
        assert not await _function_exists(test_db_env.owner_database_url)
    finally:
        await apply_migrations()
    assert await _alembic_version(test_db_env) == code_head_revision()
    assert await _function_exists(test_db_env.owner_database_url)
