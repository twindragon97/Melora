"""M24d I4: las rutas de administracion del catalogo de extremo a extremo, por HTTP (spec m24d-merge §5.1, fila I4).

Cada ruta tiene sus pruebas; aqui se recorre el camino completo del admin para ver que las cuatro hablan el mismo
idioma (`pair_key`, ids, veredictos). Reutiliza fixtures y sembrador de las pruebas por pieza.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from tests.integration.test_admin_catalog_duplicates import (  # noqa: F401  (fixtures)
    _DISMISS,
    _UNDISMISS,
    _SUMMARY_KEYS,
    _Catalog,
    _items,
    _key,
)
from tests.integration.test_admin_catalog_merge import _job, _job_row
from tests.integration.test_admin_catalog_merges import (  # noqa: F401  (fixtures)
    _MERGES,
    _registry,
    _rows,
    _undo,
    catalog,
)
from tests.integration.test_me_password_end_to_end import _Env, _account, client, env  # noqa: F401

_PREVIEW = "/api/v1/admin/catalog/track/{absorbed}/merge-preview"
_MERGE = "/api/v1/admin/catalog/track/{absorbed}/merge"
_STABLE_SUMMARY_FIELDS = ("id", "title", "artist_name", "duration_ms", "version_type", "artwork")


async def _preview(client: httpx.AsyncClient, admin: Any, absorbed: uuid.UUID, survivor: uuid.UUID) -> dict[str, Any]:
    response = await client.get(
        _PREVIEW.format(absorbed=absorbed), params={"into": str(survivor)}, headers=admin.headers
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _post_merge(client: httpx.AsyncClient, admin: Any, absorbed: uuid.UUID, survivor: uuid.UUID) -> dict[str, Any]:
    response = await client.post(
        _MERGE.format(absorbed=absorbed), json={"into_id": str(survivor)}, headers=admin.headers
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _all_pages(client: httpx.AsyncClient, admin: Any, url: str, limit: int) -> list[list[dict[str, Any]]]:
    pages: list[list[dict[str, Any]]] = []
    cursor: str | None = None
    for _ in range(300):
        params: dict[str, Any] = {"kind": "track", "limit": limit}
        if cursor is not None:
            params["cursor"] = cursor
        response = await client.get(url, params=params, headers=admin.headers)
        assert response.status_code == 200, response.text
        body = response.json()
        pages.append(body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            return pages
    raise AssertionError("el cursor no termina")


async def test_full_path_duplicates_preview_merge_registry_undo(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    artist_id = await catalog.artist()
    absorbed = await catalog.track(artist_id, primary_audio=True)
    survivor = await catalog.track(artist_id, secondary_audio=True)
    key = _key(absorbed, survivor)

    listed = await _items(client, admin.headers)
    assert key in listed
    pair = listed[key]
    assert {pair["a"]["id"], pair["b"]["id"]} == {str(absorbed), str(survivor)}

    preview = await _preview(client, admin, absorbed, survivor)
    assert preview["absorbed"]["id"] == str(absorbed) and preview["survivor"]["id"] == str(survivor)
    assert preview["blocked"] is None

    merged = await _post_merge(client, admin, absorbed, survivor)
    merge_id = merged["merge_id"]
    assert key not in await _items(client, admin.headers)

    registry = await _registry(client, admin)
    entry = registry[merge_id]
    assert entry["can_undo"] is True and entry["undone_at"] is None and entry["undo_blocked_by"] is None
    assert entry["absorbed"]["id"] == str(absorbed) and entry["survivor"]["id"] == str(survivor)

    undone = await _undo(client, admin, merge_id)
    assert undone.status_code == 200, undone.text
    after = (await _registry(client, admin))[merge_id]
    assert after["undone_at"] is not None and after["can_undo"] is False
    assert key in await _items(client, admin.headers)


async def test_preview_verdict_matches_the_post_merge_response_and_the_journal(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    artist_id = await catalog.artist()
    absorbed = await catalog.track(artist_id, primary_audio=True)
    survivor = await catalog.track(artist_id, secondary_audio=True)
    await _job(env, absorbed, "downloading")

    preview = await _preview(client, admin, absorbed, survivor)
    merged = await _post_merge(client, admin, absorbed, survivor)

    row = (
        await _rows(
            env, "SELECT audio_outcome, download_cancelled FROM catalog_merge WHERE id = :m", m=merged["merge_id"]
        )
    )[0]
    assert preview["audio_outcome"] == row[0] == "take_absorbed"
    assert preview["cancels_download"] is row[1] is True
    assert merged["download_cancelled"] is preview["cancels_download"]


async def test_dismiss_removes_the_pair_and_undismiss_returns_it_by_the_list_route(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    first, second = await catalog.pair()
    key = _key(first, second)
    body = {"kind": "track", "a_id": str(first), "b_id": str(second)}
    assert key in await _items(client, admin.headers)

    assert (await client.post(_DISMISS, json=body, headers=admin.headers)).status_code == 204
    assert key not in await _items(client, admin.headers)
    assert key in await _items(client, admin.headers, dismissed="true")

    assert (await client.post(_UNDISMISS, json=body, headers=admin.headers)).status_code == 204
    assert key in await _items(client, admin.headers)
    assert key not in await _items(client, admin.headers, dismissed="true")


async def test_downloading_job_flows_from_preview_to_cancel_requested(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    artist_id = await catalog.artist()
    absorbed = await catalog.track(artist_id)
    survivor = await catalog.track(artist_id)
    job_id = await _job(env, absorbed, "downloading")

    assert (await _preview(client, admin, absorbed, survivor))["cancels_download"] is True
    assert (await _post_merge(client, admin, absorbed, survivor))["download_cancelled"] is True

    assert await _job_row(env, job_id) == ("downloading", True)


async def test_validating_job_is_not_cancelled_and_not_touched(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    artist_id = await catalog.artist()
    absorbed = await catalog.track(artist_id)
    survivor = await catalog.track(artist_id)
    job_id = await _job(env, absorbed, "validating")

    assert (await _preview(client, admin, absorbed, survivor))["cancels_download"] is False
    assert (await _post_merge(client, admin, absorbed, survivor))["download_cancelled"] is False

    assert await _job_row(env, job_id) == ("validating", False)


async def test_a_listener_cannot_use_any_of_the_routes(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    owner = await _account(env, "owner")
    listener = await _account(env, "listener")
    absorbed, survivor = await catalog.pair()
    merge_id = (await _post_merge(client, owner, absorbed, survivor))["merge_id"]
    other_a, other_b = await catalog.pair()
    h = listener.headers

    responses = [
        await client.get("/api/v1/admin/catalog/duplicates", params={"kind": "track"}, headers=h),
        await client.get(_PREVIEW.format(absorbed=other_a), params={"into": str(other_b)}, headers=h),
        await client.post(_MERGE.format(absorbed=other_a), json={"into_id": str(other_b)}, headers=h),
        await client.get(_MERGES, params={"kind": "track"}, headers=h),
        await client.post(f"{_MERGES}/{merge_id}/undo", headers=h),
        await client.post(_DISMISS, json={"kind": "track", "a_id": str(other_a), "b_id": str(other_b)}, headers=h),
        await client.post(_UNDISMISS, json={"kind": "track", "a_id": str(other_a), "b_id": str(other_b)}, headers=h),
    ]

    assert [r.status_code for r in responses] == [403] * 7, [r.text for r in responses]
    assert (await _rows(env, "SELECT merged_into_id FROM track WHERE id = :t", t=other_a))[0][0] is None
    assert (await _registry(client, owner))[merge_id]["undone_at"] is None


async def test_duplicates_cursor_walks_pages_without_repeating_or_losing_pairs(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    mine = {_key(*await catalog.pair()) for _ in range(5)}

    pages = await _all_pages(client, admin, "/api/v1/admin/catalog/duplicates", limit=2)

    keys = [item["pair_key"] for page in pages for item in page]
    assert len(pages) >= 3 and all(len(page) <= 2 for page in pages)
    assert len(keys) == len(set(keys))
    assert mine <= set(keys)


async def test_merges_cursor_walks_pages_without_repeating_or_losing_merges(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    merged = [(await _post_merge(client, admin, *await catalog.pair()))["merge_id"] for _ in range(5)]

    pages = await _all_pages(client, admin, _MERGES, limit=2)

    ids = [item["merge_id"] for page in pages for item in page]
    assert len(pages) >= 3 and all(len(page) <= 2 for page in pages)
    assert len(ids) == len(set(ids))
    assert [m for m in ids if m in merged] == list(reversed(merged))


async def test_summary_shape_is_the_same_in_duplicates_and_registry_and_stable_across_the_merge(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    absorbed, survivor = await catalog.pair()
    pair = (await _items(client, admin.headers))[_key(absorbed, survivor)]
    before = {pair["a"]["id"]: pair["a"], pair["b"]["id"]: pair["b"]}

    merge_id = (await _post_merge(client, admin, absorbed, survivor))["merge_id"]
    entry = (await _registry(client, admin))[merge_id]

    for summary in (pair["a"], pair["b"], entry["absorbed"], entry["survivor"]):
        assert set(summary) == _SUMMARY_KEYS
    for summary in (entry["absorbed"], entry["survivor"]):
        for field in _STABLE_SUMMARY_FIELDS:
            assert summary[field] == before[summary["id"]][field], field


async def test_registry_can_undo_agrees_with_http_undo_for_a_blocked_and_a_free_merge(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    artist_id = await catalog.artist()
    a, b, c = [await catalog.track(artist_id) for _ in range(3)]
    first = (await _post_merge(client, admin, a, b))["merge_id"]
    second = (await _post_merge(client, admin, c, b))["merge_id"]

    registry = await _registry(client, admin)
    assert (registry[first]["can_undo"], registry[first]["undo_blocked_by"]) == (False, "later_merge")
    assert (registry[second]["can_undo"], registry[second]["undo_blocked_by"]) == (True, None)

    blocked = await _undo(client, admin, first)
    assert blocked.status_code == 409 and blocked.json()["reason"] == "later_merge"
    assert (await _undo(client, admin, second)).status_code == 200
    assert (await _registry(client, admin))[first]["can_undo"] is True
    assert (await _undo(client, admin, first)).status_code == 200
