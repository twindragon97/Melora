"""`POST /api/v1/admin/catalog/artist/{id}/merge` contra `melora_ci` (M24d-2 S12-3bt, spec m24d-merge §2.3)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from tests.integration.seed_merged_artist import insertar_artista
from tests.integration.test_admin_catalog_duplicates import _audit  # noqa: F401
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures)
    _Env,
    _account,
    client,
    env,
)


class _Artists:
    """Siembra artistas con nombre unico (la consulta de candidatos mira todo el catalogo) y limpia lo suyo."""

    def __init__(self, env: _Env) -> None:
        self.env = env
        self.ids: list[uuid.UUID] = []

    async def artist(self, mbid: str | None = None) -> uuid.UUID:
        async with self.env.owner_engine.begin() as connection:
            artist_id = await insertar_artista(connection, f"merge-art-{uuid.uuid4().hex}")
            if mbid is not None:
                await connection.execute(
                    text(
                        "INSERT INTO artist_provider_ref (artist_id, provider, external_id, confidence) "
                        "VALUES (:a, 'musicbrainz', :m, 'musicbrainz_url')"
                    ),
                    {"a": artist_id, "m": mbid},
                )
        self.ids.append(artist_id)
        return artist_id

    async def cleanup(self) -> None:
        params = {"ids": self.ids}
        async with self.env.owner_engine.begin() as connection:
            merges = "(SELECT id FROM catalog_merge WHERE absorbed_id = ANY(:ids) OR survivor_id = ANY(:ids))"
            await connection.execute(text(f"DELETE FROM catalog_merge_moved_row WHERE merge_id IN {merges}"), params)
            await connection.execute(
                text("DELETE FROM catalog_merge WHERE absorbed_id = ANY(:ids) OR survivor_id = ANY(:ids)"), params
            )
            await connection.execute(text("DELETE FROM artist_provider_ref WHERE artist_id = ANY(:ids)"), params)
            await connection.execute(text("DELETE FROM artist WHERE id = ANY(:ids)"), params)


@pytest.fixture
async def artists(env: _Env) -> AsyncIterator[_Artists]:
    seeded = _Artists(env)
    try:
        yield seeded
    finally:
        await seeded.cleanup()


def _path(artist_id: uuid.UUID) -> str:
    return f"/api/v1/admin/catalog/artist/{artist_id}/merge"


async def _merged_into(env: _Env, artist_id: uuid.UUID) -> uuid.UUID | None:
    async with env.owner_engine.begin() as connection:
        return (
            await connection.execute(text("SELECT merged_into_id FROM artist WHERE id = :a"), {"a": artist_id})
        ).scalar_one()


async def _audit_for(env: _Env, resource_id: uuid.UUID) -> list[dict[str, Any]]:
    return [event for event in await _audit(env, "catalog.artist.merged") if event["resource_id"] == str(resource_id)]


async def test_merging_two_artists_redirects_the_absorbed_and_audits_with_resource_type_artist(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    absorbed, survivor = await artists.artist(), await artists.artist()

    response = await client.post(_path(absorbed), json={"into_id": str(survivor)}, headers=admin.headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["survivor_id"] == str(survivor)
    assert body["audio_outcome"] == "none"
    assert body["download_cancelled"] is False
    assert await _merged_into(env, absorbed) == survivor
    events = await _audit_for(env, absorbed)
    assert len(events) == 1
    assert events[0]["resource_type"] == "artist"


async def test_two_different_mbids_are_409_mbid_conflict_and_nothing_changes(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    absorbed = await artists.artist(mbid=str(uuid.uuid4()))
    survivor = await artists.artist(mbid=str(uuid.uuid4()))

    response = await client.post(_path(absorbed), json={"into_id": str(survivor)}, headers=admin.headers)

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "merge.mbid_conflict"
    assert await _merged_into(env, absorbed) is None
    assert await _merged_into(env, survivor) is None


async def test_errors_speak_of_artists_not_tracks(env: _Env, client: httpx.AsyncClient, artists: _Artists) -> None:
    admin = await _account(env, "owner")
    absorbed, survivor = await artists.artist(), await artists.artist()

    same = await client.post(_path(absorbed), json={"into_id": str(absorbed)}, headers=admin.headers)
    missing = await client.post(_path(absorbed), json={"into_id": str(uuid.uuid4())}, headers=admin.headers)
    missing_absorbed = await client.post(_path(uuid.uuid4()), json={"into_id": str(survivor)}, headers=admin.headers)

    assert same.status_code == 422, same.text
    assert same.json()["code"] == "validation_error"
    assert same.json()["errors"] == [{"field": "into_id", "code": "same_as_id"}]
    assert "artistas" in same.json()["detail"] and "pista" not in same.json()["detail"]
    for response in (missing, missing_absorbed):
        assert response.status_code == 404, response.text
        assert response.json()["code"] == "not_found"
        assert "artistas" in response.json()["detail"] and "pista" not in response.json()["detail"]


async def test_repeating_the_merge_is_409_stale(env: _Env, client: httpx.AsyncClient, artists: _Artists) -> None:
    admin = await _account(env, "owner")
    absorbed, survivor = await artists.artist(), await artists.artist()
    request = {"into_id": str(survivor)}

    first = await client.post(_path(absorbed), json=request, headers=admin.headers)
    second = await client.post(_path(absorbed), json=request, headers=admin.headers)

    assert first.status_code == 200, first.text
    assert second.status_code == 409, second.text
    assert second.json()["code"] == "merge.stale"
    assert "artistas" in second.json()["detail"]
    assert len(await _audit_for(env, absorbed)) == 1
