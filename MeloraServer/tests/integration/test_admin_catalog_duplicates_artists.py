"""`GET /api/v1/admin/catalog/duplicates?kind=artist` contra `melora_ci` (M24d-2, S12-1t, spec §5.1.17 y §5.3).

La consulta mira **todo** el catalogo, asi que cada artista sembrado lleva un nombre unico por prueba y se
borra al terminar: uno suelto con nombre repetido saldria como candidato en otras pruebas. Se afirma siempre
sobre las `pair_key` propias, porque la base puede tener pares de otras pruebas.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from tests.integration.seed_merged_artist import insertar_artista
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Env,
    _account,
    client,
    env,
)

_LIST = "/api/v1/admin/catalog/duplicates"


class _Artists:
    """Siembra artistas, referencias y lookups, y los borra al terminar."""

    def __init__(self, env: _Env) -> None:
        self.env = env
        self.tag = uuid.uuid4().hex[:12]
        self.artist_ids: list[uuid.UUID] = []
        self.channels: list[str] = []

    def name(self, label: str) -> str:
        return f"dupart-{self.tag}-{label}"

    async def artist(self, name: str) -> uuid.UUID:
        async with self.env.owner_engine.begin() as connection:
            artist_id = await insertar_artista(connection, name)
        self.artist_ids.append(artist_id)
        return artist_id

    async def musicbrainz_ref(self, artist_id: uuid.UUID, mbid: uuid.UUID) -> None:
        async with self.env.owner_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO artist_provider_ref (artist_id, provider, external_id, confidence) "
                    "VALUES (:a, 'musicbrainz', :m, 'musicbrainz_url')"
                ),
                {"a": artist_id, "m": str(mbid)},
            )

    async def resolved_channel(self, artist_id: uuid.UUID, mbid: uuid.UUID) -> None:
        channel = f"UC-{uuid.uuid4().hex}"
        async with self.env.owner_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO artist_provider_ref (artist_id, provider, external_id, confidence) "
                    "VALUES (:a, 'youtube_music', :c, 'provider_declared')"
                ),
                {"a": artist_id, "c": channel},
            )
            await connection.execute(
                text("INSERT INTO musicbrainz_lookup (channel_id, status, mbid) VALUES (:c, 'resolved', :m)"),
                {"c": channel, "m": mbid},
            )
        self.channels.append(channel)

    async def track(self, artist_id: uuid.UUID, *, merged_into: uuid.UUID | None = None) -> uuid.UUID:
        """Una pista del artista; con `merged_into`, una ya fusionada en otra."""
        track_id = uuid.uuid4()
        title = f"dupart-{self.tag}-{track_id.hex[:8]}"
        async with self.env.owner_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
                    "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
                    "remaster_year, is_official_audio, variant_key, normalizer_version, "
                    "merged_into_id, created_at) "
                    "VALUES (:id, :title, :title, :a, 200000, NULL, 'original', 'explicit', '', "
                    "NULL, true, :vk, 1, :merged, now())"
                ),
                {"id": track_id, "title": title, "a": artist_id, "vk": track_id.hex, "merged": merged_into},
            )
        return track_id

    async def same_mbid_pair(self, label: str) -> tuple[uuid.UUID, uuid.UUID]:
        """Nombres distintos: referencia `musicbrainz` en uno, canal resuelto al mismo MBID en el otro."""
        mbid = uuid.uuid4()
        with_ref = await self.artist(self.name(f"{label}-ref"))
        with_channel = await self.artist(self.name(f"{label}-chan"))
        await self.musicbrainz_ref(with_ref, mbid)
        await self.resolved_channel(with_channel, mbid)
        return with_ref, with_channel

    async def cleanup(self) -> None:
        params = {"artists": self.artist_ids, "channels": self.channels}
        async with self.env.owner_engine.begin() as connection:
            await connection.execute(
                text(
                    "DELETE FROM catalog_duplicate_dismissal "
                    "WHERE kind = 'artist' AND (low_id = ANY(:artists) OR high_id = ANY(:artists))"
                ),
                params,
            )
            await connection.execute(
                text("DELETE FROM track WHERE primary_artist_id = ANY(:artists) AND merged_into_id IS NOT NULL"),
                params,
            )
            await connection.execute(text("DELETE FROM track WHERE primary_artist_id = ANY(:artists)"), params)
            await connection.execute(text("DELETE FROM musicbrainz_lookup WHERE channel_id = ANY(:channels)"), params)
            await connection.execute(text("DELETE FROM artist_provider_ref WHERE artist_id = ANY(:artists)"), params)
            await connection.execute(text("DELETE FROM artist WHERE id = ANY(:artists)"), params)


@pytest.fixture
async def artists(env: _Env) -> AsyncIterator[_Artists]:
    seeded = _Artists(env)
    try:
        yield seeded
    finally:
        await seeded.cleanup()


def _key(first: uuid.UUID, second: uuid.UUID) -> str:
    low, high = sorted((first, second), key=lambda value: value.bytes)
    return f"{low}:{high}"


async def _page(client: httpx.AsyncClient, headers: dict[str, str], **params: Any) -> dict[str, Any]:
    response = await client.get(_LIST, params={"kind": "artist", "limit": 50, **params}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def _items(client: httpx.AsyncClient, headers: dict[str, str], **params: Any) -> dict[str, dict[str, Any]]:
    return {item["pair_key"]: item for item in (await _page(client, headers, **params))["items"]}


def _kinds(item: dict[str, Any]) -> list[str]:
    return [signal["kind"] for signal in item["signals"]]


async def test_pair_with_same_name_and_same_mbid_appears_once_with_both_signals(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    mbid = uuid.uuid4()
    name = artists.name("both")
    with_ref = await artists.artist(name)
    with_channel = await artists.artist(name)
    await artists.musicbrainz_ref(with_ref, mbid)
    await artists.resolved_channel(with_channel, mbid)

    body = await _page(client, admin.headers)

    mine = [item for item in body["items"] if item["pair_key"] == _key(with_ref, with_channel)]
    assert len(mine) == 1
    assert _kinds(mine[0]) == ["same_name", "same_mbid"]


async def test_pair_only_by_name_gives_same_name(env: _Env, client: httpx.AsyncClient, artists: _Artists) -> None:
    admin = await _account(env, "owner")
    name = artists.name("solo-name")
    first = await artists.artist(name)
    second = await artists.artist(name)

    items = await _items(client, admin.headers)

    assert _kinds(items[_key(first, second)]) == ["same_name"]


async def test_pair_only_by_mbid_gives_same_mbid(env: _Env, client: httpx.AsyncClient, artists: _Artists) -> None:
    admin = await _account(env, "owner")
    with_ref, with_channel = await artists.same_mbid_pair("solo-mbid")

    items = await _items(client, admin.headers)

    assert _kinds(items[_key(with_ref, with_channel)]) == ["same_mbid"]


async def test_same_name_with_different_musicbrainz_ids_does_not_appear(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    name = artists.name("conflict")
    first = await artists.artist(name)
    second = await artists.artist(name)
    await artists.musicbrainz_ref(first, uuid.uuid4())
    await artists.musicbrainz_ref(second, uuid.uuid4())
    # Control: sin los MBID distintos, el mismo nombre si seria candidato.
    control_name = artists.name("no-conflict")
    control_a = await artists.artist(control_name)
    control_b = await artists.artist(control_name)

    items = await _items(client, admin.headers)

    assert _key(first, second) not in items
    assert _key(control_a, control_b) in items


async def test_response_shape_is_closed_and_pairs_are_ordered(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    name = artists.name("shape")
    first = await artists.artist(name)
    second = await artists.artist(name)

    response = await client.get(_LIST, params={"kind": "artist", "limit": 50}, headers=admin.headers)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"items", "next_cursor", "total"}
    assert isinstance(body["total"], int) and body["total"] >= 1
    mine = [item for item in body["items"] if item["pair_key"] == _key(first, second)]
    assert len(mine) == 1
    pair = mine[0]
    assert set(pair) == {"pair_key", "a", "b", "signals"}
    side_keys = {"id", "name", "artwork", "track_count"}
    assert set(pair["a"]) == side_keys and set(pair["b"]) == side_keys
    assert pair["a"]["name"] == name
    for item in body["items"]:
        assert item["a"]["id"] < item["b"]["id"]
        assert item["pair_key"] == f"{item['a']['id']}:{item['b']['id']}"


async def test_each_side_carries_its_live_track_count_and_a_merged_track_is_not_counted(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    name = artists.name("count")
    busy = await artists.artist(name)
    empty = await artists.artist(name)
    survivor = await artists.track(busy)
    await artists.track(busy)
    await artists.track(busy, merged_into=survivor)

    items = await _items(client, admin.headers)

    pair = items[_key(busy, empty)]
    by_id = {pair["a"]["id"]: pair["a"], pair["b"]["id"]: pair["b"]}
    # Tres filas de pista, una ya fusionada: la definición es la de la vista previa (2), no 3.
    assert by_id[str(busy)]["track_count"] == 2
    assert by_id[str(empty)]["track_count"] == 0
    assert isinstance(by_id[str(empty)]["track_count"], int)


async def test_the_list_count_equals_the_merge_preview_count(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    name = artists.name("same-number")
    busy = await artists.artist(name)
    other = await artists.artist(name)
    survivor = await artists.track(busy)
    await artists.track(busy, merged_into=survivor)

    items = await _items(client, admin.headers)
    pair = items[_key(busy, other)]
    listed = {pair["a"]["id"]: pair["a"]["track_count"], pair["b"]["id"]: pair["b"]["track_count"]}

    from melora.catalog.merge_preview import MergePreviewReader

    preview = await MergePreviewReader(env.owner_engine).preview_artists(absorbed_id=busy, survivor_id=other)
    assert preview is not None
    assert preview.absorbed.track_count == listed[str(busy)] == 1
    assert preview.survivor.track_count == listed[str(other)] == 0


async def test_pagination_with_limit_one_neither_repeats_nor_skips(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    # Un par con las dos senales y dos con una sola, para que el cursor cruce pares de todas las formas.
    both_name = artists.name("pg-both")
    both_a = await artists.artist(both_name)
    both_b = await artists.artist(both_name)
    mbid = uuid.uuid4()
    await artists.musicbrainz_ref(both_a, mbid)
    await artists.resolved_channel(both_b, mbid)
    name_name = artists.name("pg-name")
    name_a = await artists.artist(name_name)
    name_b = await artists.artist(name_name)
    mbid_a, mbid_b = await artists.same_mbid_pair("pg-mbid")
    expected = {_key(both_a, both_b), _key(name_a, name_b), _key(mbid_a, mbid_b)}

    seen: list[str] = []
    cursor: str | None = None
    total: int | None = None
    for _ in range(1000):
        params: dict[str, Any] = {"limit": 1}
        if cursor is not None:
            params["cursor"] = cursor
        body = await _page(client, admin.headers, **params)
        total = body["total"] if total is None else total
        assert len(body["items"]) == 1
        seen.append(body["items"][0]["pair_key"])
        cursor = body["next_cursor"]
        if cursor is None:
            break
    else:
        pytest.fail("la paginacion no termino")

    assert len(seen) == len(set(seen))
    assert seen == sorted(seen)
    assert expected <= set(seen)
    assert len(seen) == total


async def test_dismissed_artist_pair_leaves_the_list_and_shows_with_dismissed_true(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    name = artists.name("dismissed")
    first = await artists.artist(name)
    second = await artists.artist(name)
    key = _key(first, second)
    assert key in await _items(client, admin.headers)

    # La fila se siembra a mano a proposito: esta prueba mide que la CONSULTA respeta el descarte, sin depender
    # de la ruta. El camino por la ruta lo cubre `test_admin_catalog_dismissal_artists.py` (S12-5t).
    low, high = sorted((first, second), key=lambda value: value.bytes)
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO catalog_duplicate_dismissal (kind, low_id, high_id, dismissed_by_user_id, dismissed_at) "
                "VALUES ('artist', :low, :high, :actor, now())"
            ),
            {"low": low, "high": high, "actor": admin.user_id},
        )

    assert key not in await _items(client, admin.headers)
    assert key in await _items(client, admin.headers, dismissed="true")
