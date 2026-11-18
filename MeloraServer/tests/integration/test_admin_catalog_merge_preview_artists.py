"""`GET /api/v1/admin/catalog/artist/{id}/merge-preview` contra `melora_ci` (M24d-2, S12-4t, spec §2.2, §5.3).

La consulta de candidatos mira **todo** el catalogo, asi que cada artista sembrado lleva un nombre unico por
prueba y se borra al terminar. Los pares se afirman siempre por `pair_key` propia.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from tests.integration.seed_merged_artist import insertar_artista
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Account,
    _Env,
    _account,
    client,
    env,
)

_LIST = "/api/v1/admin/catalog/duplicates"
_ARTIST_DETAIL_KEYS = {
    "id", "name", "artwork", "youtube_channel_id", "mbid", "track_count", "album_count", "created_at",
}
_BODY_KEYS = {
    "absorbed", "survivor", "audio_outcome", "cancels_download", "warnings", "blocked", "suggested_survivor_id",
}


class _Artists:
    def __init__(self, env: _Env) -> None:
        self.env = env
        self.tag = uuid.uuid4().hex[:12]
        self.artist_ids: list[uuid.UUID] = []
        self.track_ids: list[uuid.UUID] = []
        self.album_ids: list[uuid.UUID] = []
        self.channels: list[str] = []

    def name(self, label: str) -> str:
        return f"prevart-{self.tag}-{label}"

    async def artist(self, name: str) -> uuid.UUID:
        async with self.env.owner_engine.begin() as connection:
            artist_id = await insertar_artista(connection, name)
        self.artist_ids.append(artist_id)
        return artist_id

    async def track(self, artist_id: uuid.UUID, *, merged_into: uuid.UUID | None = None) -> uuid.UUID:
        track_id = uuid.uuid4()
        async with self.env.owner_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO track (id, title, title_normalized, primary_artist_id, duration_ms_canonical, "
                    "isrc, version_type, explicitness, version_label, remaster_year, is_official_audio, "
                    "variant_key, normalizer_version, merged_into_id, created_at) "
                    "VALUES (:id, :t, :t, :a, 200000, NULL, 'original', 'explicit', '', NULL, true, :vk, 1, "
                    ":merged, now())"
                ),
                {"id": track_id, "t": f"prev-{track_id.hex}", "a": artist_id, "vk": uuid.uuid4().hex,
                 "merged": merged_into},
            )
        self.track_ids.append(track_id)
        return track_id

    async def feature(self, track_id: uuid.UUID, artist_id: uuid.UUID) -> None:
        async with self.env.owner_engine.begin() as connection:
            await connection.execute(
                text("INSERT INTO track_artist (track_id, artist_id, role, position) VALUES (:t, :a, 'featured', 1)"),
                {"t": track_id, "a": artist_id},
            )

    async def album(self, artist_id: uuid.UUID) -> None:
        album_id = uuid.uuid4()
        async with self.env.owner_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO album (id, title, title_normalized, primary_artist_id, release_date, release_type, "
                    "edition, total_tracks, normalizer_version, created_at) "
                    "VALUES (:id, :t, :t, :a, NULL, 'album', 'standard', NULL, 1, now())"
                ),
                {"id": album_id, "t": f"prev-{album_id.hex}", "a": artist_id},
            )
        self.album_ids.append(album_id)

    async def ref(self, artist_id: uuid.UUID, provider: str, external_id: str, confidence: str) -> None:
        async with self.env.owner_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO artist_provider_ref (artist_id, provider, external_id, confidence) "
                    "VALUES (:a, :p, :e, :c)"
                ),
                {"a": artist_id, "p": provider, "e": external_id, "c": confidence},
            )

    async def mbid(self, artist_id: uuid.UUID, mbid: uuid.UUID) -> None:
        await self.ref(artist_id, "musicbrainz", str(mbid), "musicbrainz_url")

    async def resolved_channel(self, artist_id: uuid.UUID, label: str, mbid: uuid.UUID) -> None:
        """Canal de YouTube Music del artista cuyo lookup resolvio a `mbid` (la fuente por canal del identificador)."""
        channel = f"UC-prev-{self.tag}-{label}"
        await self.ref(artist_id, "youtube_music", channel, "provider_declared")
        async with self.env.owner_engine.begin() as connection:
            await connection.execute(
                text("INSERT INTO musicbrainz_lookup (channel_id, status, mbid) VALUES (:c, 'resolved', :m)"),
                {"c": channel, "m": mbid},
            )
        self.channels.append(channel)

    async def merge_into(self, absorbed: uuid.UUID, survivor: uuid.UUID) -> None:
        async with self.env.owner_engine.begin() as connection:
            await connection.execute(
                text("UPDATE artist SET merged_into_id = :s WHERE id = :a"), {"a": absorbed, "s": survivor}
            )

    async def cleanup(self) -> None:
        params = {"artists": self.artist_ids, "tracks": self.track_ids, "albums": self.album_ids}
        async with self.env.owner_engine.begin() as connection:
            await connection.execute(text("DELETE FROM track_artist WHERE track_id = ANY(:tracks)"), params)
            await connection.execute(text("DELETE FROM track WHERE id = ANY(:tracks)"), params)
            await connection.execute(text("DELETE FROM album WHERE id = ANY(:albums)"), params)
            await connection.execute(text("DELETE FROM artist_provider_ref WHERE artist_id = ANY(:artists)"), params)
            await connection.execute(
                text("DELETE FROM musicbrainz_lookup WHERE channel_id = ANY(:channels)"), {"channels": self.channels}
            )
            await connection.execute(text("DELETE FROM artist WHERE id = ANY(:artists)"), params)


@pytest.fixture
async def artists(env: _Env) -> AsyncIterator[_Artists]:
    seeded = _Artists(env)
    try:
        yield seeded
    finally:
        await seeded.cleanup()


def _url(absorbed: uuid.UUID, into: uuid.UUID) -> str:
    return f"/api/v1/admin/catalog/artist/{absorbed}/merge-preview?into={into}"


def _key(first: uuid.UUID, second: uuid.UUID) -> str:
    low, high = sorted((first, second), key=lambda value: value.bytes)
    return f"{low}:{high}"


async def _get(client: httpx.AsyncClient, admin: _Account, absorbed: uuid.UUID, into: uuid.UUID) -> dict[str, Any]:
    response = await client.get(_url(absorbed, into), headers=admin.headers)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


async def _listed_pair_keys(client: httpx.AsyncClient, admin: _Account) -> set[str]:
    response = await client.get(_LIST, params={"kind": "artist", "limit": 50}, headers=admin.headers)
    assert response.status_code == 200, response.text
    return {item["pair_key"] for item in response.json()["items"]}


async def test_artist_detail_has_a_closed_shape_with_catalog_counts_only(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    rich = await artists.artist(artists.name("rich"))
    bare = await artists.artist(artists.name("bare"))
    mbid = uuid.uuid4()
    await artists.mbid(rich, mbid)
    await artists.ref(rich, "youtube_music", "UC-prev-" + artists.tag, "provider_declared")
    kept = await artists.track(rich)
    await artists.track(rich)
    # Una pista fusionada y una donde solo colabora no cuentan (deliberado).
    await artists.track(rich, merged_into=kept)
    other_artist_track = await artists.track(bare)
    await artists.feature(other_artist_track, rich)
    await artists.album(rich)

    body = await _get(client, admin, rich, bare)

    assert set(body) == _BODY_KEYS
    assert (body["audio_outcome"], body["cancels_download"], body["warnings"]) == ("none", False, [])
    assert set(body["absorbed"]) == _ARTIST_DETAIL_KEYS == set(body["survivor"])
    detail, empty = body["absorbed"], body["survivor"]
    assert detail["id"] == str(rich) and detail["name"] == artists.name("rich")
    assert detail["mbid"] == str(mbid)
    assert detail["youtube_channel_id"] == "UC-prev-" + artists.tag
    assert (detail["track_count"], detail["album_count"]) == (2, 1)
    assert empty["id"] == str(bare)
    assert (empty["mbid"], empty["youtube_channel_id"]) == (None, None)
    assert (empty["track_count"], empty["album_count"]) == (1, 0)


async def test_mbid_conflict_blocks_the_preview_and_hides_the_pair_from_the_list(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    same_name = artists.name("conflict")
    first = await artists.artist(same_name)
    second = await artists.artist(same_name)
    await artists.mbid(first, uuid.uuid4())
    await artists.mbid(second, uuid.uuid4())
    # Control: sin MBID el mismo nombre si es candidato y no bloquea; asi el rojo no puede ser vacuo.
    free_name = artists.name("free")
    free_first = await artists.artist(free_name)
    free_second = await artists.artist(free_name)

    blocked = await _get(client, admin, first, second)
    free = await _get(client, admin, free_first, free_second)
    listed = await _listed_pair_keys(client, admin)

    # Una sola aserción con las dos mitades: si la regla se duplica y diverge, el fallo muestra cuál cae.
    assert (blocked["blocked"], _key(first, second) in listed) == ("mbid_conflict", False)
    assert (free["blocked"], _key(free_first, free_second) in listed) == (None, True)


async def test_conflict_shows_both_effective_mbids_even_when_one_comes_from_the_channel(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    """D-376: el `mbid` de B (sin referencia, canal resuelto) no sale en blanco junto al bloqueo que causa."""
    admin = await _account(env, "owner")
    with_ref = await artists.artist(artists.name("withref"))
    via_channel = await artists.artist(artists.name("viachannel"))
    ref_mbid, channel_mbid = uuid.uuid4(), uuid.uuid4()
    await artists.mbid(with_ref, ref_mbid)
    await artists.resolved_channel(via_channel, "b", channel_mbid)

    body = await _get(client, admin, with_ref, via_channel)

    assert body["blocked"] == "mbid_conflict"
    assert (body["absorbed"]["mbid"], body["survivor"]["mbid"]) == (str(ref_mbid), str(channel_mbid))


async def test_reference_mbid_takes_precedence_over_the_channel_one(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    both = await artists.artist(artists.name("both"))
    bare = await artists.artist(artists.name("bare"))
    ref_mbid, channel_mbid = uuid.uuid4(), uuid.uuid4()
    await artists.mbid(both, ref_mbid)
    await artists.resolved_channel(both, "a", channel_mbid)

    body = await _get(client, admin, both, bare)

    assert body["absorbed"]["mbid"] == str(ref_mbid)


async def test_suggested_survivor_prefers_the_artist_with_links_over_the_one_with_more_tracks(
    env: _Env, client: httpx.AsyncClient, artists: _Artists
) -> None:
    admin = await _account(env, "owner")
    linked = await artists.artist(artists.name("linked"))
    unlinked = await artists.artist(artists.name("unlinked"))
    await artists.ref(linked, "youtube_music", "UC-prev-" + artists.tag, "provider_declared")
    await artists.track(unlinked)
    await artists.track(unlinked)

    for absorbed, survivor in ((linked, unlinked), (unlinked, linked)):
        assert (await _get(client, admin, absorbed, survivor))["suggested_survivor_id"] == str(linked)


async def test_errors_speak_about_artists(env: _Env, client: httpx.AsyncClient, artists: _Artists) -> None:
    admin = await _account(env, "owner")
    live = await artists.artist(artists.name("live"))
    gone = await artists.artist(artists.name("gone"))
    await artists.merge_into(gone, live)
    ghost = uuid.uuid4()

    responses = {
        "merged_absorbed": await client.get(_url(gone, live), headers=admin.headers),
        "merged_survivor": await client.get(_url(live, gone), headers=admin.headers),
        "ghost_survivor": await client.get(_url(live, ghost), headers=admin.headers),
        "ghost_absorbed": await client.get(_url(ghost, live), headers=admin.headers),
    }
    same = await client.get(_url(live, live), headers=admin.headers)

    for name, response in responses.items():
        assert response.status_code == 404, name
        assert response.json()["code"] == "not_found", name
        assert "artistas" in response.json()["detail"], name
    assert same.status_code == 422
    assert "artistas" in same.json()["detail"]
