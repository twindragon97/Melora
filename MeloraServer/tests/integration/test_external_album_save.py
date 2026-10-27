"""T2b (D-257): `external_album_save` contra `melora_ci`, ejecutado como `melora_app`.

Lo que los unitarios no cubren por necesitar PostgreSQL real: el tope diario contado
sobre `audit_event`, la fila de auditoria que de verdad se inserta, la carrera por el
bloqueo consultivo, la atomicidad y la reutilizacion de la copia ganadora.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.album_import import plan_album_import
from melora.library import external_album_save
from melora.library.external_album_save import (
    AlbumImportDailyCapReachedError,
    find_imported_album,
    import_and_save,
    save_existing,
)
from tests.integration.test_album_import import _album_detail, _atv, _count, _rows
from tests.integration.test_artwork_ingest import app_engine, owner_engine  # noqa: F401
from tests.integration.test_artwork_route import _clean_catalog  # noqa: F401  (autouse)

TIMEOUT_SECONDS = 30.0
_CREATED = "catalog.album_import.created"


async def _user(owner_engine: AsyncEngine) -> uuid.UUID:  # noqa: F811
    user_id = uuid.uuid4()
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO app_user (id, username, email, display_name, password_hash, role, "
                "status, created_at, updated_at) VALUES (:id, :u, :e, 'Usuario', "
                "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                "'listener', 'active', now(), now())"
            ),
            {"id": user_id, "u": f"t2b-{user_id.hex[:12]}", "e": f"{user_id.hex[:12]}@t2b.test"},
        )
    return user_id


def _plan(letter: str):
    browse_id = "MPREb_" + letter * 8
    album = _album_detail(browse_id, _atv("vid_" + letter * 8, "Cancion " + letter), title="Disco " + letter)
    return plan_album_import(album, audio_versions_resolved=True)


async def _save(engine: AsyncEngine, user_id: uuid.UUID, plan, cap: int = 20):
    async with asyncio.timeout(TIMEOUT_SECONDS):
        return await import_and_save(
            engine,
            user_id=user_id,
            session_id=None,
            plan=plan,
            artwork_id=None,
            daily_cap=cap,
            lock_timeout_ms=5000,
        )


async def _audit_count(owner_engine: AsyncEngine, user_id: uuid.UUID) -> int:  # noqa: F811
    rows = await _rows(
        owner_engine,
        "SELECT count(*) FROM audit_event WHERE actor_user_id = :u AND action = :a",
        u=user_id,
        a=_CREATED,
    )
    return rows[0][0]


async def _saved_count(owner_engine: AsyncEngine, user_id: uuid.UUID | None = None) -> int:  # noqa: F811
    if user_id is None:
        return await _count(owner_engine, "saved_album")
    rows = await _rows(owner_engine, "SELECT count(*) FROM saved_album WHERE user_id = :u", u=user_id)
    return rows[0][0]


async def test_cap_counts_on_real_db_and_writes_nothing_when_reached(
    app_engine: AsyncEngine, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    user = await _user(owner_engine)
    await _save(app_engine, user, _plan("a"), cap=2)
    await _save(app_engine, user, _plan("b"), cap=2)
    with pytest.raises(AlbumImportDailyCapReachedError) as excinfo:
        await _save(app_engine, user, _plan("c"), cap=2)
    assert excinfo.value.limit == 2
    assert excinfo.value.code == "catalog.album_import_daily_cap"
    assert await _count(owner_engine, "album") == 2
    assert await _saved_count(owner_engine, user) == 2
    assert await _audit_count(owner_engine, user) == 2
    async with app_engine.connect() as connection:
        assert await find_imported_album(connection, "MPREb_" + "c" * 8) is None
        assert await find_imported_album(connection, "MPREb_" + "a" * 8) is not None


async def test_audit_row_older_than_24h_does_not_count(
    app_engine: AsyncEngine, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    user = await _user(owner_engine)
    await _save(app_engine, user, _plan("d"), cap=1)
    # El disparador de sellado exime al propietario: se antedata la fila como `melora_owner`.
    async with owner_engine.begin() as connection:
        await connection.execute(text("CREATE TEMP TABLE old_audit AS SELECT * FROM audit_event"))
        await connection.execute(
            text(
                "UPDATE old_audit SET id = gen_random_uuid(), "
                "occurred_at = now() - interval '25 hours'"
            )
        )
        await connection.execute(text("TRUNCATE audit_event"))
        await connection.execute(text("INSERT INTO audit_event SELECT * FROM old_audit"))
    assert await _audit_count(owner_engine, user) == 1
    # Fuera de la ventana: con tope 1 el siguiente import debe pasar.
    await _save(app_engine, user, _plan("e"), cap=1)
    assert await _count(owner_engine, "album") == 2


async def test_other_users_imports_do_not_count(
    app_engine: AsyncEngine, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    user_a = await _user(owner_engine)
    user_b = await _user(owner_engine)
    await _save(app_engine, user_a, _plan("f"), cap=1)
    await _save(app_engine, user_b, _plan("g"), cap=1)
    assert await _count(owner_engine, "album") == 2


async def test_audit_row_is_inserted_with_album_resource_and_summary(
    app_engine: AsyncEngine, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    user = await _user(owner_engine)
    result = await _save(app_engine, user, _plan("h"))
    rows = await _rows(
        owner_engine,
        "SELECT resource_type, resource_id, outcome, change_summary FROM audit_event "
        "WHERE actor_user_id = :u AND action = :a",
        u=user,
        a=_CREATED,
    )
    assert len(rows) == 1
    resource_type, resource_id, outcome, summary = rows[0]
    assert resource_type == "album"
    assert str(resource_id) == str(result.album_id)
    assert outcome == "succeeded"
    assert summary["browse_id"] == "MPREb_" + "h" * 8
    assert summary["tracks_created"] == 1
    assert summary["tracks_reused"] == 0


async def test_concurrent_imports_respect_cap_via_lock(
    app_engine: AsyncEngine, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    user = await _user(owner_engine)
    outcomes: list[Any] = await asyncio.gather(
        _save(app_engine, user, _plan("i"), cap=1),
        _save(app_engine, user, _plan("j"), cap=1),
        return_exceptions=True,
    )
    failures = [o for o in outcomes if isinstance(o, BaseException)]
    assert len(failures) == 1, outcomes
    assert isinstance(failures[0], AlbumImportDailyCapReachedError)
    assert await _count(owner_engine, "album") == 1
    assert await _audit_count(owner_engine, user) == 1
    assert await _saved_count(owner_engine, user) == 1


async def test_failure_in_put_saved_album_rolls_everything_back(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await _user(owner_engine)

    async def _boom(*_args: Any, **_kwargs: Any):
        raise RuntimeError("fallo al guardar")

    monkeypatch.setattr(external_album_save, "put_saved_album", _boom)
    with pytest.raises(RuntimeError, match="fallo al guardar"):
        await _save(app_engine, user, _plan("k"))
    assert await _count(owner_engine, "album") == 0
    assert await _count(owner_engine, "album_provider_ref") == 0
    assert await _audit_count(owner_engine, user) == 0
    assert await _saved_count(owner_engine) == 0


async def test_lost_race_reuses_copy_without_audit_or_cap(
    app_engine: AsyncEngine, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    user_a = await _user(owner_engine)
    user_b = await _user(owner_engine)
    first = await _save(app_engine, user_a, _plan("l"), cap=1)
    second = await _save(app_engine, user_b, _plan("l"), cap=1)
    assert second.album_id == first.album_id
    assert await _count(owner_engine, "album") == 1
    assert await _audit_count(owner_engine, user_a) == 1
    assert await _audit_count(owner_engine, user_b) == 0
    assert await _saved_count(owner_engine, user_b) == 1
    # El tope de B sigue intacto: puede importar otro album con tope 1.
    await _save(app_engine, user_b, _plan("m"), cap=1)
    assert await _audit_count(owner_engine, user_b) == 1


async def test_existing_copy_saves_even_when_user_is_at_the_cap(
    app_engine: AsyncEngine, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    user_a = await _user(owner_engine)
    user_b = await _user(owner_engine)
    first = await _save(app_engine, user_a, _plan("o"))
    second = await _save(app_engine, user_b, _plan("o"), cap=0)
    assert second.album_id == first.album_id
    assert await _count(owner_engine, "album") == 1
    assert await _audit_count(owner_engine, user_b) == 0
    assert await _saved_count(owner_engine, user_b) == 1


async def test_save_existing_is_idempotent(
    app_engine: AsyncEngine, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    user_a = await _user(owner_engine)
    user_b = await _user(owner_engine)
    imported = await _save(app_engine, user_a, _plan("n"))
    first = await save_existing(
        app_engine, user_id=user_b, album_id=imported.album_id, browse_id=_plan("n").browse_id
    )
    second = await save_existing(
        app_engine, user_id=user_b, album_id=imported.album_id, browse_id=_plan("n").browse_id
    )
    assert first.saved_at == second.saved_at
    assert await _saved_count(owner_engine, user_b) == 1


_LEGACY_SAVED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


async def _seed_legacy(owner_engine: AsyncEngine, user_id: uuid.UUID, browse_id: str) -> None:  # noqa: F811
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO saved_external_album (id, user_id, provider, browse_id, title, "
                "saved_at) VALUES (gen_random_uuid(), :u, 'youtube_music', :b, 'Heredado', :s)"
            ),
            {"u": user_id, "b": browse_id, "s": _LEGACY_SAVED_AT},
        )


async def _assert_legacy_absorbed(
    owner_engine: AsyncEngine, user_id: uuid.UUID, album_id: uuid.UUID, saved_at: datetime  # noqa: F811
) -> None:
    legacy = await _rows(
        owner_engine, "SELECT count(*) FROM saved_external_album WHERE user_id = :u", u=user_id
    )
    assert legacy[0][0] == 0
    kept = await _rows(
        owner_engine,
        "SELECT saved_at FROM saved_album WHERE user_id = :u AND album_id = :a",
        u=user_id,
        a=album_id,
    )
    assert [row[0] for row in kept] == [_LEGACY_SAVED_AT]
    assert saved_at == _LEGACY_SAVED_AT


async def test_save_existing_absorbs_the_legacy_row_keeping_its_date(
    app_engine: AsyncEngine, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    user_a = await _user(owner_engine)
    user_b = await _user(owner_engine)
    plan = _plan("p")
    imported = await _save(app_engine, user_a, plan)
    await _seed_legacy(owner_engine, user_b, plan.browse_id)

    result = await save_existing(
        app_engine, user_id=user_b, album_id=imported.album_id, browse_id=plan.browse_id
    )

    await _assert_legacy_absorbed(owner_engine, user_b, imported.album_id, result.saved_at)


async def test_import_and_save_absorbs_the_legacy_row_keeping_its_date(
    app_engine: AsyncEngine, owner_engine: AsyncEngine  # noqa: F811
) -> None:
    user = await _user(owner_engine)
    plan = _plan("q")
    await _seed_legacy(owner_engine, user, plan.browse_id)

    result = await _save(app_engine, user, plan)

    await _assert_legacy_absorbed(owner_engine, user, result.album_id, result.saved_at)
