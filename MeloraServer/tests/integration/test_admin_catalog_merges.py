"""Registro de merges y undo contra `melora_ci` (M24d S7b + S8, spec m24d-merge §2.4, §2.7, §3.2).

La prueba central es la **coincidencia**: lo que el registro dice de un merge (`can_undo`, `undo_blocked_by`) es
lo que pasa al pulsar undo. Reutiliza el sembrador y los fixtures de `test_admin_catalog_duplicates`.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

from tests.integration.test_admin_catalog_duplicates import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _audit,
    _items,
    _key,
    _Catalog,
    _SUMMARY_KEYS,
)
from tests.integration.test_me_password_end_to_end import (  # noqa: F401
    _Env,
    _account,
    client,
    env,
)

_MERGES = "/api/v1/admin/catalog/merges"
_TRIGGER_FUNCTION = "m24d_s7b_fail_undo"
_TRIGGER = "m24d_s7b_fail_undo_trg"
_ITEM_KEYS = {
    "merge_id",
    "kind",
    "absorbed",
    "survivor",
    "actor_display_name",
    "merged_at",
    "reason",
    "undone_at",
    "can_undo",
    "undo_blocked_by",
}


@pytest.fixture
async def catalog(env: _Env) -> AsyncIterator[_Catalog]:
    seeded = _Catalog(env)
    try:
        yield seeded
    finally:
        async with env.owner_engine.begin() as connection:
            params = {"tracks": seeded.track_ids}
            await connection.execute(text(f"DROP TRIGGER IF EXISTS {_TRIGGER} ON catalog_merge"))
            await connection.execute(text(f"DROP FUNCTION IF EXISTS {_TRIGGER_FUNCTION}()"))
            await connection.execute(
                text("DELETE FROM catalog_merge WHERE absorbed_id = ANY(:tracks) OR survivor_id = ANY(:tracks)"),
                params,
            )
            await connection.execute(text("DELETE FROM track_like WHERE track_id = ANY(:tracks)"), params)
            await connection.execute(
                text(
                    "DELETE FROM job_event WHERE job_id IN "
                    "(SELECT id FROM acquisition_job WHERE track_id = ANY(:tracks))"
                ),
                params,
            )
        await seeded.cleanup()


async def _rows(env: _Env, sql: str, **params: Any) -> list[Any]:
    async with env.owner_engine.begin() as connection:
        return list((await connection.execute(text(sql), params)).all())


async def _tracks(catalog: _Catalog, count: int, **kwargs: Any) -> list[uuid.UUID]:
    artist_id = await catalog.artist()
    return [await catalog.track(artist_id, **kwargs) for _ in range(count)]


async def _merge(client: httpx.AsyncClient, admin: Any, absorbed: uuid.UUID, survivor: uuid.UUID) -> str:
    response = await client.post(
        f"/api/v1/admin/catalog/track/{absorbed}/merge", json={"into_id": str(survivor)}, headers=admin.headers
    )
    assert response.status_code == 200, response.text
    return response.json()["merge_id"]


async def _registry(client: httpx.AsyncClient, admin: Any, **params: Any) -> dict[str, dict[str, Any]]:
    response = await client.get(_MERGES, params={"kind": "track", "limit": 50, **params}, headers=admin.headers)
    assert response.status_code == 200, response.text
    return {item["merge_id"]: item for item in response.json()["items"]}


async def _undo(client: httpx.AsyncClient, admin: Any, merge_id: str) -> httpx.Response:
    return await client.post(f"{_MERGES}/{merge_id}/undo", headers=admin.headers)


async def _assert_registry_matches_undo(
    client: httpx.AsyncClient, admin: Any, merge_id: str, expected_reason: str | None
) -> httpx.Response:
    """El registro dice X y al pulsar undo pasa X. Devuelve la respuesta del undo."""
    item = (await _registry(client, admin))[merge_id]
    assert item["undo_blocked_by"] == expected_reason, item
    assert item["can_undo"] is (expected_reason is None), item
    response = await _undo(client, admin, merge_id)
    if expected_reason is None:
        assert response.status_code == 200, response.text
    else:
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "merge.undo_blocked"
        assert response.json()["reason"] == expected_reason
    return response


async def _swap_audio_on(env: _Env, catalog: _Catalog, survivor: uuid.UUID) -> None:
    """Deja en la superviviente **otro** asset, **el mismo numero** de ellos: una definicion de `audio_changed`
    que solo contara filas no lo vería."""
    donor = (await _tracks(catalog, 1, primary_audio=True))[0]
    async with env.owner_engine.begin() as connection:
        await connection.execute(text("DELETE FROM track_asset WHERE track_id = :t"), {"t": survivor})
        await connection.execute(
            text("UPDATE track_asset SET track_id = :t WHERE track_id = :d"), {"t": survivor, "d": donor}
        )


async def test_clean_merge_can_undo_and_the_undo_returns_the_pair_to_the_candidates(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    absorbed, survivor = await catalog.pair()
    merge_id = await _merge(client, admin, absorbed, survivor)
    assert _key(absorbed, survivor) not in await _items(client, admin.headers)

    response = await _assert_registry_matches_undo(client, admin, merge_id, None)

    body = response.json()
    assert set(body) == {"merge_id", "undone_at"}
    assert body["merge_id"] == merge_id
    stored = await _rows(env, "SELECT undone_at, undone_by_user_id FROM catalog_merge WHERE id = :m", m=merge_id)
    assert stored[0][0] is not None and stored[0][1] == admin.user_id
    assert datetime.fromisoformat(body["undone_at"]) == stored[0][0]
    assert (await _rows(env, "SELECT merged_into_id FROM track WHERE id = :t", t=absorbed))[0][0] is None
    assert _key(absorbed, survivor) in await _items(client, admin.headers)
    audit = [row for row in await _audit(env, "catalog.track.merge_undone") if row["resource_id"] == merge_id]
    assert len(audit) == 1
    assert audit[0]["resource_type"] == "catalog_merge"
    assert audit[0]["change_summary"]["merge_id"] == merge_id
    assert audit[0]["actor_user_id"] == admin.user_id
    # Y el registro ya lo cuenta como deshecho, con el motivo que la funcion daria.
    after = (await _registry(client, admin))[merge_id]
    assert (after["can_undo"], after["undo_blocked_by"]) == (False, "already_undone")
    assert after["undone_at"] is not None
    second = await _undo(client, admin, merge_id)
    assert second.status_code == 409
    assert second.json()["reason"] == "already_undone" and second.json()["blocking_merge_id"] is None


async def test_later_merge_branch_1_same_survivor(env: _Env, client: httpx.AsyncClient, catalog: _Catalog) -> None:
    admin = await _account(env, "owner")
    a, c, b = await _tracks(catalog, 3)
    first = await _merge(client, admin, a, b)
    second = await _merge(client, admin, c, b)

    registry = await _registry(client, admin)
    assert registry[second]["can_undo"] is True

    blocked = await _assert_registry_matches_undo(client, admin, first, "later_merge")
    assert blocked.json()["blocking_merge_id"] == second
    # LIFO: deshacer el ultimo libera el primero.
    assert (await _undo(client, admin, second)).status_code == 200
    await _assert_registry_matches_undo(client, admin, first, None)


async def test_later_merge_branch_2_the_survivor_was_absorbed_afterwards(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    """A->B y luego B->C: **sin** otro merge con el mismo superviviente. Solo la rama 2 lo ve."""
    admin = await _account(env, "owner")
    a, b, c = await _tracks(catalog, 3)
    first = await _merge(client, admin, a, b)
    second = await _merge(client, admin, b, c)

    blocked = await _assert_registry_matches_undo(client, admin, first, "later_merge")

    assert blocked.json()["blocking_merge_id"] == second
    assert (await _registry(client, admin))[second]["can_undo"] is True


async def test_audio_changed_is_a_swapped_asset_not_a_different_count(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    absorbed = (await _tracks(catalog, 1, primary_audio=True))[0]
    survivor = (await _tracks(catalog, 1))[0]
    merge_id = await _merge(client, admin, absorbed, survivor)
    stored = await _rows(env, "SELECT audio_outcome, audio_asset_ids FROM catalog_merge WHERE id = :m", m=merge_id)
    assert stored[0][0] == "take_absorbed" and len(stored[0][1]) == 1
    # Sin tocar nada, el audio sigue ahi: no bloquea.
    assert (await _registry(client, admin))[merge_id]["undo_blocked_by"] is None
    await _swap_audio_on(env, catalog, survivor)

    blocked = await _assert_registry_matches_undo(client, admin, merge_id, "audio_changed")

    assert blocked.json()["blocking_merge_id"] is None


async def test_precedence_is_the_functions_order_later_merge_before_audio_changed(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    absorbed = (await _tracks(catalog, 1, primary_audio=True))[0]
    survivor, other = await _tracks(catalog, 2)
    first = await _merge(client, admin, absorbed, survivor)
    await _merge(client, admin, other, survivor)
    await _swap_audio_on(env, catalog, survivor)

    await _assert_registry_matches_undo(client, admin, first, "later_merge")


@pytest.mark.parametrize(
    ("sqlstate", "status", "code", "extra"),
    [
        ("P0M01", 409, "merge.undo_blocked", {"reason": "later_merge", "blocking_merge_id": None}),
        ("P0M02", 409, "merge.undo_blocked", {"reason": "audio_changed", "blocking_merge_id": None}),
        ("P0M03", 409, "merge.undo_blocked", {"reason": "already_undone", "blocking_merge_id": None}),
        ("P0M10", 409, "merge.stale", {}),
        ("P0M21", 400, "merge.invalid_request", {}),
        ("P0M23", 409, "merge.conflict", {}),
        ("P0M20", 500, "internal_error", {}),
        ("55P03", 409, "merge.busy", {}),
        ("40P01", 409, "merge.busy", {}),
        # Sin mapear no es un 500 sino «base de datos no disponible»: aqui se ve que los de arriba si lo estan.
        ("57014", 503, "unavailable", {}),
    ],
)
async def test_every_sqlstate_of_the_undo_function_is_translated_without_leaking_detail(
    env: _Env,
    client: httpx.AsyncClient,
    catalog: _Catalog,
    caplog: pytest.LogCaptureFixture,
    sqlstate: str,
    status: int,
    code: str,
    extra: dict[str, object],
) -> None:
    """La traduccion de §3.2. El error lo inyecta un disparador sobre el `UPDATE catalog_merge` del paso 8 de la
    funcion: es un `SQLSTATE` real para el driver, y llega por el mismo camino que el de la funcion."""
    admin = await _account(env, "owner")
    absorbed, survivor = await catalog.pair()
    merge_id = await _merge(client, admin, absorbed, survivor)
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                f"CREATE FUNCTION {_TRIGGER_FUNCTION}() RETURNS trigger LANGUAGE plpgsql AS $body$ BEGIN "
                f"RAISE EXCEPTION 'secret-message' USING ERRCODE = '{sqlstate}', DETAIL = 'Key (secret)=(detail)'; "
                "END $body$"
            )
        )
        await connection.execute(
            text(
                f"CREATE TRIGGER {_TRIGGER} BEFORE UPDATE ON catalog_merge FOR EACH ROW "
                f"EXECUTE FUNCTION {_TRIGGER_FUNCTION}()"
            )
        )

    with caplog.at_level(logging.DEBUG):
        response = await _undo(client, admin, merge_id)

    assert response.status_code == status, response.text
    assert response.json()["code"] == code
    for key, value in extra.items():
        assert response.json()[key] == value
    assert "secret" not in response.text and "secret" not in caplog.text
    # Todo o nada: ni el merge se deshizo, ni quedo auditoria de un undo que no ocurrio.
    assert (await _rows(env, "SELECT undone_at FROM catalog_merge WHERE id = :m", m=merge_id))[0][0] is None
    audit = [row for row in await _audit(env, "catalog.track.merge_undone") if row["resource_id"] == merge_id]
    assert audit == []


async def test_registry_resolves_the_actor_name_and_says_deleted_user_when_it_is_gone(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    absorbed, survivor = await catalog.pair()
    merge_id = await _merge(client, admin, absorbed, survivor)
    name = (await _rows(env, "SELECT display_name FROM app_user WHERE id = :u", u=admin.user_id))[0][0]
    assert (await _registry(client, admin))[merge_id]["actor_display_name"] == name

    # El estado que deja `ON DELETE SET NULL` al borrar la cuenta, sin borrar la del propio administrador.
    async with env.owner_engine.begin() as connection:
        await connection.execute(text("UPDATE catalog_merge SET actor_user_id = NULL WHERE id = :m"), {"m": merge_id})

    assert (await _registry(client, admin))[merge_id]["actor_display_name"] == "deleted user"


async def test_responses_have_a_closed_shape_and_the_newest_merge_comes_first(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    first_pair = await catalog.pair()
    second_pair = await catalog.pair()
    first = await _merge(client, admin, *first_pair)
    second = await _merge(client, admin, *second_pair)

    response = await client.get(_MERGES, params={"kind": "track", "limit": 50}, headers=admin.headers)

    body = response.json()
    assert set(body) == {"items", "next_cursor"}
    ids = [item["merge_id"] for item in body["items"]]
    assert ids.index(second) < ids.index(first)
    item = body["items"][ids.index(first)]
    assert set(item) == _ITEM_KEYS
    assert set(item["absorbed"]) == _SUMMARY_KEYS and set(item["survivor"]) == _SUMMARY_KEYS
    assert (item["kind"], item["reason"], item["undone_at"]) == ("track", None, None)
    assert item["absorbed"]["id"] == str(first_pair[0]) and item["survivor"]["id"] == str(first_pair[1])
    assert datetime.fromisoformat(item["merged_at"]).tzinfo is not None


async def test_pagination_follows_the_cursor_without_repeating(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    merged = [await _merge(client, admin, *await catalog.pair()) for _ in range(3)]

    seen: list[str] = []
    cursor: str | None = None
    for _ in range(200):
        params: dict[str, Any] = {"kind": "track", "limit": 2}
        if cursor is not None:
            params["cursor"] = cursor
        body = (await client.get(_MERGES, params=params, headers=admin.headers)).json()
        seen += [item["merge_id"] for item in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert len(seen) == len(set(seen))
    assert [m for m in seen if m in merged] == list(reversed(merged))
    bad = await client.get(_MERGES, params={"kind": "track", "cursor": "no"}, headers=admin.headers)
    assert bad.status_code == 422


async def test_neither_route_reads_the_journal_table(env: _Env, client: httpx.AsyncClient, catalog: _Catalog) -> None:
    """`melora_app` no tiene privilegio sobre `catalog_merge_moved_row`. Se comprueba de dos maneras: el rol
    **de verdad** no puede leerla (asi que un 200 con filas en el diario prueba que no se toca), y ninguna sentencia
    de las dos peticiones la nombra. (La funcion del undo si la lee, pero es `SECURITY DEFINER` y no se ve aqui.)"""
    admin = await _account(env, "owner")
    absorbed, survivor = await catalog.pair()
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO track_like (user_id, track_id, liked_at) VALUES (:u, :t, now())"),
            {"u": admin.user_id, "t": absorbed},
        )
    merge_id = await _merge(client, admin, absorbed, survivor)
    # Que haya filas en el diario: un merge sin ellas no demostraria nada.
    assert (await _rows(env, "SELECT count(*) FROM catalog_merge_moved_row WHERE merge_id = :m", m=merge_id))[0][0] > 0
    async with env.app_engine.connect() as connection:
        with pytest.raises(Exception, match="permission denied"):
            await connection.execute(text("SELECT 1 FROM catalog_merge_moved_row LIMIT 1"))

    statements: list[str] = []

    def capture(conn, cursor, statement, parameters, context, executemany):  # type: ignore[no-untyped-def]
        statements.append(statement)

    event.listen(Engine, "before_cursor_execute", capture)
    try:
        listing = await client.get(_MERGES, params={"kind": "track", "limit": 50}, headers=admin.headers)
        undo = await _undo(client, admin, merge_id)
    finally:
        event.remove(Engine, "before_cursor_execute", capture)

    assert listing.status_code == 200 and undo.status_code == 200, (listing.text, undo.text)
    assert any("catalog_merge" in statement for statement in statements)
    assert not [s for s in statements if "moved_row" in s]


async def test_permission_404_and_artist_kind(env: _Env, client: httpx.AsyncClient, catalog: _Catalog) -> None:
    admin = await _account(env, "owner")
    listener = await _account(env, "listener")
    absorbed, survivor = await catalog.pair()
    merge_id = await _merge(client, admin, absorbed, survivor)

    listing = await client.get(_MERGES, params={"kind": "track"}, headers=listener.headers)
    undo = await _undo(client, listener, merge_id)
    missing = await _undo(client, admin, str(uuid.uuid4()))
    artist = await client.get(_MERGES, params={"kind": "artist"}, headers=admin.headers)
    no_kind = await client.get(_MERGES, headers=admin.headers)

    assert listing.status_code == 403 and undo.status_code == 403
    assert (await _rows(env, "SELECT undone_at FROM catalog_merge WHERE id = :m", m=merge_id))[0][0] is None
    assert missing.status_code == 404 and missing.json()["code"] == "not_found"
    assert artist.status_code == 404 and artist.json()["code"] == "catalog.duplicates_kind_unavailable"
    assert no_kind.status_code == 422
