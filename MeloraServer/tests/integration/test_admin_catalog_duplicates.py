"""`GET /api/v1/admin/catalog/duplicates` y `POST .../dismiss|undismiss` contra `melora_ci` (M24d S6a/S6b, spec §2.1, §2.5, §5.3).

`insertar_pista` crea un artista por pista, así que no sirve para fabricar pares: aquí se siembra
con un artista compartido. La base puede tener otros pares de otras pruebas; se afirma siempre sobre
las `pair_key` propias.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Env,
    _account,
    client,
    env,
)

_LIST = "/api/v1/admin/catalog/duplicates"
_DISMISS = f"{_LIST}/dismiss"
_UNDISMISS = f"{_LIST}/undismiss"
_SUMMARY_KEYS = {"id", "title", "artist_name", "duration_ms", "version_type", "artwork", "has_audio", "is_downloading"}


class _Catalog:
    """Siembra pistas con un artista propio y limpia lo suyo al terminar."""

    def __init__(self, env: _Env) -> None:
        self.env = env
        self.title = f"dup-{uuid.uuid4().hex[:12]}"
        self.artist_ids: list[uuid.UUID] = []
        self.track_ids: list[uuid.UUID] = []
        self.asset_ids: list[uuid.UUID] = []

    async def artist(self) -> uuid.UUID:
        artist_id = uuid.uuid4()
        async with self.env.owner_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO artist (id, name, name_normalized, disambiguation, normalizer_version, created_at) "
                    "VALUES (:id, 'Artista', :n, NULL, 1, now())"
                ),
                {"id": artist_id, "n": f"a-{artist_id.hex}"},
            )
        self.artist_ids.append(artist_id)
        return artist_id

    async def track(
        self,
        artist_id: uuid.UUID,
        *,
        duration_ms: int = 200000,
        version_type: str = "original",
        title: str | None = None,
        primary_audio: bool = False,
        secondary_audio: bool = False,
        running_job: bool = False,
        variant_key: str | None = None,
    ) -> uuid.UUID:
        track_id = uuid.uuid4()
        now = datetime.now(timezone.utc)
        async with self.env.owner_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO track (id, title, title_normalized, primary_artist_id, duration_ms_canonical, "
                    "isrc, version_type, explicitness, version_label, remaster_year, is_official_audio, "
                    "variant_key, normalizer_version, merged_into_id, created_at) "
                    "VALUES (:id, 'Pista', :title, :artist, :duration, NULL, :version, 'explicit', '', NULL, "
                    "true, :vk, 1, NULL, :now)"
                ),
                {
                    "id": track_id,
                    "title": title or self.title,
                    "artist": artist_id,
                    "duration": duration_ms,
                    "version": version_type,
                    "vk": variant_key or uuid.uuid4().hex,
                    "now": now,
                },
            )
            for is_primary, wanted in ((True, primary_audio), (False, secondary_audio)):
                if not wanted:
                    continue
                asset_id = uuid.uuid4()
                await connection.execute(
                    text(
                        "INSERT INTO audio_asset (id, content_sha256, storage_ref, byte_size, container, codec, "
                        "bitrate_bps, sample_rate_hz, channels, duration_ms_measured, source_kind, source_ref, "
                        "acquired_at, acquired_by_source_id, state) "
                        "VALUES (:id, :sha, 'ref', 1000, 'm4a', 'aac', 128000, 44100, 2, 200000, "
                        "'youtube_music', 'video-id', :now, NULL, 'available')"
                    ),
                    {"id": asset_id, "sha": uuid.uuid4().hex, "now": now},
                )
                await connection.execute(
                    text(
                        "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
                        "VALUES (:t, :a, :p, 'auto', :now)"
                    ),
                    {"t": track_id, "a": asset_id, "p": is_primary, "now": now},
                )
                self.asset_ids.append(asset_id)
            if running_job:
                await connection.execute(
                    text(
                        "INSERT INTO acquisition_job (id, track_id, variant_key, state, failure_class, "
                        "terminal_at, created_at, first_eligible_at) "
                        "VALUES (:id, :t, :vk, 'downloading', NULL, NULL, :now, :now)"
                    ),
                    {"id": uuid.uuid4(), "t": track_id, "vk": uuid.uuid4().hex, "now": now},
                )
        self.track_ids.append(track_id)
        return track_id

    async def pair(self, delta_ms: int = 0, **kwargs: Any) -> tuple[uuid.UUID, uuid.UUID]:
        artist_id = await self.artist()
        first = await self.track(artist_id, **kwargs)
        second = await self.track(artist_id, duration_ms=200000 + delta_ms, **kwargs)
        return first, second

    async def cleanup(self) -> None:
        params = {"tracks": self.track_ids, "assets": self.asset_ids, "artists": self.artist_ids}
        async with self.env.owner_engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM catalog_duplicate_dismissal WHERE low_id = ANY(:tracks) OR high_id = ANY(:tracks)"),
                params,
            )
            await connection.execute(text("DELETE FROM acquisition_job WHERE track_id = ANY(:tracks)"), params)
            await connection.execute(text("DELETE FROM track_asset WHERE track_id = ANY(:tracks)"), params)
            await connection.execute(text("DELETE FROM audio_asset WHERE id = ANY(:assets)"), params)
            await connection.execute(text("DELETE FROM track WHERE id = ANY(:tracks)"), params)
            await connection.execute(text("DELETE FROM artist WHERE id = ANY(:artists)"), params)


@pytest.fixture
async def catalog(env: _Env) -> AsyncIterator[_Catalog]:
    seeded = _Catalog(env)
    try:
        yield seeded
    finally:
        await seeded.cleanup()


def _key(first: uuid.UUID, second: uuid.UUID) -> str:
    low, high = sorted((first, second), key=lambda value: value.bytes)
    return f"{low}:{high}"


async def _items(client: httpx.AsyncClient, headers: dict[str, str], **params: Any) -> dict[str, dict[str, Any]]:
    response = await client.get(_LIST, params={"kind": "track", "limit": 50, **params}, headers=headers)
    assert response.status_code == 200, response.text
    return {item["pair_key"]: item for item in response.json()["items"]}


async def _audit(env: _Env, action: str) -> list[dict[str, Any]]:
    async with env.owner_engine.begin() as connection:
        rows = (await connection.execute(text("SELECT * FROM audit_event WHERE action = :a"), {"a": action})).mappings()
        return [dict(row) for row in rows]


async def test_cut_is_15_seconds_inclusive_and_16_does_not_appear(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    at_cut = await catalog.pair(15000)
    over_cut = await catalog.pair(16000)

    items = await _items(client, admin.headers)

    assert _key(*at_cut) in items
    assert items[_key(*at_cut)]["signals"] == [{"kind": "same_title_artist", "duration_delta_ms": 15000}]
    assert _key(*over_cut) not in items


async def test_different_version_type_does_not_appear(env: _Env, client: httpx.AsyncClient, catalog: _Catalog) -> None:
    admin = await _account(env, "owner")
    artist_id = await catalog.artist()
    studio = await catalog.track(artist_id, version_type="original")
    live = await catalog.track(artist_id, version_type="live")

    assert _key(studio, live) not in await _items(client, admin.headers)


async def test_response_has_a_closed_shape_and_ordered_pairs(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    first, second = await catalog.pair(1000)

    response = await client.get(_LIST, params={"kind": "track", "limit": 50}, headers=admin.headers)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {"items", "next_cursor", "total"}
    mine = [item for item in body["items"] if item["pair_key"] == _key(first, second)]
    assert len(mine) == 1
    pair = mine[0]
    assert set(pair) == {"pair_key", "a", "b", "signals"}
    assert set(pair["a"]) == _SUMMARY_KEYS and set(pair["b"]) == _SUMMARY_KEYS
    assert set(pair["signals"][0]) == {"kind", "duration_delta_ms"}
    for item in body["items"]:
        assert item["a"]["id"] < item["b"]["id"]
        assert item["pair_key"] == f"{item['a']['id']}:{item['b']['id']}"


async def test_has_audio_is_the_primary_available_asset_and_is_downloading_is_a_running_job(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    artist_id = await catalog.artist()
    with_audio = await catalog.track(artist_id, primary_audio=True)
    non_primary = await catalog.track(artist_id, secondary_audio=True, running_job=True)

    pair = (await _items(client, admin.headers))[_key(with_audio, non_primary)]
    by_id = {pair["a"]["id"]: pair["a"], pair["b"]["id"]: pair["b"]}

    assert (by_id[str(with_audio)]["has_audio"], by_id[str(with_audio)]["is_downloading"]) == (True, False)
    assert (by_id[str(non_primary)]["has_audio"], by_id[str(non_primary)]["is_downloading"]) == (False, True)


async def test_dismissed_pair_leaves_the_list_and_undismiss_brings_it_back(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    first, second = await catalog.pair(0)
    key = _key(first, second)

    # El cliente no ordena: se manda al revés a propósito.
    response = await client.post(
        _DISMISS, json={"kind": "track", "a_id": str(max(first, second, key=lambda v: v.bytes)),
                        "b_id": str(min(first, second, key=lambda v: v.bytes))}, headers=admin.headers
    )
    assert response.status_code == 204, response.text
    assert key not in await _items(client, admin.headers)
    assert key in await _items(client, admin.headers, dismissed="true")

    response = await client.post(
        _UNDISMISS, json={"kind": "track", "a_id": str(first), "b_id": str(second)}, headers=admin.headers
    )
    assert response.status_code == 204
    assert key in await _items(client, admin.headers)
    assert key not in await _items(client, admin.headers, dismissed="true")


async def test_dismiss_and_undismiss_are_idempotent_and_audit_only_real_changes(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    first, second = await catalog.pair(0)
    body = {"kind": "track", "a_id": str(first), "b_id": str(second)}

    assert (await client.post(_UNDISMISS, json=body, headers=admin.headers)).status_code == 204
    assert await _audit(env, "catalog.duplicate.undismissed") == []
    assert (await client.post(_DISMISS, json=body, headers=admin.headers)).status_code == 204
    assert (await client.post(_DISMISS, json=body, headers=admin.headers)).status_code == 204
    events = await _audit(env, "catalog.duplicate.dismissed")
    assert len(events) == 1
    assert events[0]["resource_id"] == _key(first, second)
    assert not events[0]["change_summary"]
    assert events[0]["target_user_id"] is None
    assert (await client.post(_UNDISMISS, json=body, headers=admin.headers)).status_code == 204
    assert (await client.post(_UNDISMISS, json=body, headers=admin.headers)).status_code == 204
    assert len(await _audit(env, "catalog.duplicate.undismissed")) == 1


async def test_listener_without_catalog_correct_gets_403_on_all_three(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    listener = await _account(env, "listener")
    first, second = await catalog.pair(0)
    body = {"kind": "track", "a_id": str(first), "b_id": str(second)}

    assert (await client.get(_LIST, params={"kind": "track"}, headers=listener.headers)).status_code == 403
    assert (await client.post(_DISMISS, json=body, headers=listener.headers)).status_code == 403
    assert (await client.post(_UNDISMISS, json=body, headers=listener.headers)).status_code == 403


async def test_missing_track_is_404_and_same_track_is_422(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    first, _second = await catalog.pair(0)
    ghost = uuid.uuid4()

    for path in (_DISMISS, _UNDISMISS):
        missing = await client.post(
            path, json={"kind": "track", "a_id": str(first), "b_id": str(ghost)}, headers=admin.headers
        )
        assert missing.status_code == 404, missing.text
        same = await client.post(
            path, json={"kind": "track", "a_id": str(first), "b_id": str(first)}, headers=admin.headers
        )
        assert same.status_code == 422, same.text


async def test_artist_kind_is_a_clear_404_and_bad_parameters_are_422(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")

    # Listar artistas ya existe (S12-1); descartar un par de artistas sigue sin estar hasta su pieza.
    artist = await client.post(
        _DISMISS,
        json={"kind": "artist", "a_id": str(uuid.uuid4()), "b_id": str(uuid.uuid4())},
        headers=admin.headers,
    )
    assert artist.status_code == 404
    assert artist.json()["code"] == "catalog.duplicates_kind_unavailable"
    for params in ({"kind": "album"}, {"kind": "track", "limit": 51}, {"kind": "track", "cursor": "nope"}):
        assert (await client.get(_LIST, params=params, headers=admin.headers)).status_code == 422


async def test_pagination_follows_the_cursor_without_repeating_pairs(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    mine = {_key(*await catalog.pair(0)) for _ in range(3)}
    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"kind": "track", "limit": 2}
        if cursor:
            params["cursor"] = cursor
        body = (await client.get(_LIST, params=params, headers=admin.headers)).json()
        seen += [item["pair_key"] for item in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert len(seen) == len(set(seen)) == body["total"]
    assert mine <= set(seen)
    assert seen == sorted(seen)


async def test_statement_count_does_not_grow_with_the_number_of_pairs(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog
) -> None:
    admin = await _account(env, "owner")
    await catalog.pair(0)

    async def statements_for_one_request() -> int:
        statements: list[str] = []

        def count(conn, cursor, statement, parameters, context, executemany):  # type: ignore[no-untyped-def]
            statements.append(statement)

        event.listen(Engine, "before_cursor_execute", count)
        try:
            response = await client.get(_LIST, params={"kind": "track", "limit": 50}, headers=admin.headers)
        finally:
            event.remove(Engine, "before_cursor_execute", count)
        assert response.status_code == 200
        return len(statements)

    await statements_for_one_request()  # calentamiento: sesión, permisos y llavero
    few = await statements_for_one_request()
    for _ in range(10):
        await catalog.pair(0)
    many = await statements_for_one_request()

    assert many == few


@pytest.mark.parametrize("sqlstate", ["55P03", "40P01"])
async def test_a_busy_database_gives_409_merge_busy_and_not_503(
    env: _Env, client: httpx.AsyncClient, catalog: _Catalog, sqlstate: str
) -> None:
    """Mismo mapeo que el merge: `lock_timeout` e interbloqueo son «ocupado, reintenta». El error lo inyecta un
    disparador con ese `SQLSTATE`; no se prueba un bloqueo real."""
    admin = await _account(env, "owner")
    first, second = await catalog.pair(0)
    body = {"kind": "track", "a_id": str(first), "b_id": str(second)}
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "CREATE FUNCTION m24d_fix_busy_dismissal() RETURNS trigger LANGUAGE plpgsql AS $body$ BEGIN "
                f"RAISE EXCEPTION 'secret-message' USING ERRCODE = '{sqlstate}'; END $body$"
            )
        )
        await connection.execute(
            text(
                "CREATE TRIGGER m24d_fix_busy_dismissal_trg BEFORE INSERT ON catalog_duplicate_dismissal "
                "FOR EACH ROW EXECUTE FUNCTION m24d_fix_busy_dismissal()"
            )
        )
    try:
        response = await client.post(_DISMISS, json=body, headers=admin.headers)
    finally:
        async with env.owner_engine.begin() as connection:
            await connection.execute(text("DROP TRIGGER m24d_fix_busy_dismissal_trg ON catalog_duplicate_dismissal"))
            await connection.execute(text("DROP FUNCTION m24d_fix_busy_dismissal()"))

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "merge.busy"
    assert "secret" not in response.text
