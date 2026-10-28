"""M28 T1: las teselas del mosaico de playlists en las consultas y rutas reales (`melora_ci`).

Aislamiento por usuario y borrado, ventana de `MOSAIC_SCAN_LIMIT`, alias, 4 / 1-3 teselas,
`PATCH`, `POST`, `recently-played`, la espera acotada que no las incluye y que el número
de sentencias no depende del número de playlists.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.interfaces.http.artwork_serving import ArtworkServing
from melora.library.rules import MOSAIC_SCAN_LIMIT
from melora.media.artwork_refs import ArtworkRefs
from melora.media.artwork_store import ArtworkStore
from tests.integration.seed_playback import enlazar, insertar_asset
from tests.integration.test_artwork_chain import (  # noqa: F401  (ayudas de T5 de M27)
    _album,
    _artist,
    _artwork,
    _bounded,
    _BLURHASH,
    _StatementCounter,
    _track,
)
from tests.integration.test_artwork_ingest import app_engine, owner_engine, server  # noqa: F401
from tests.integration.test_artwork_route import _clean_catalog, make_client  # noqa: F401
from tests.integration.test_media_audio_endpoint import _KEYRING, _cuenta_y_sesion

_PLAYLISTS = "/api/v1/me/playlists"
_RECENT = "/api/v1/me/recently-played"
_LISTENS = "/api/v1/me/listens"


# --- sembrado ----------------------------------------------------------------------------


async def _valid_artwork(owner_engine: AsyncEngine, **columns) -> uuid.UUID:  # noqa: F811
    """Una carátula que vale como tesela: `pending` con BlurHash."""
    return await _artwork(owner_engine, state="pending", blurhash=_BLURHASH, **columns)


async def _art_track(owner_engine: AsyncEngine, artist: uuid.UUID, artwork_id: uuid.UUID | None) -> uuid.UUID:  # noqa: F811
    """Una pista sin álbum cuya cadena es sólo su propia carátula (o ninguna)."""
    return await _track(owner_engine, artist, [], artwork_id)


async def _playlist(
    owner_engine: AsyncEngine,  # noqa: F811
    user_id: uuid.UUID,
    track_ids: list[uuid.UUID],
    *,
    deleted: bool = False,
) -> uuid.UUID:
    playlist_id = uuid.uuid4()
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO playlist (id, user_id, name, description) VALUES (:id, :u, 'Lista', NULL)"),
            {"id": playlist_id, "u": user_id},
        )
        if track_ids:
            await connection.execute(
                text(
                    "INSERT INTO playlist_item (id, playlist_id, track_id, position) "
                    "VALUES (:id, :playlist_id, :track_id, :position)"
                ),
                [
                    {"id": uuid.uuid4(), "playlist_id": playlist_id, "track_id": track, "position": position}
                    for position, track in enumerate(track_ids)
                ],
            )
        if deleted:
            await connection.execute(
                text("UPDATE playlist SET deleted_at = now() WHERE id = :id"), {"id": playlist_id}
            )
    return playlist_id


async def _four_tracks(owner_engine: AsyncEngine) -> tuple[list[uuid.UUID], list[uuid.UUID]]:  # noqa: F811
    """Cuatro pistas con carátula propia distinta: `(pistas, carátulas)` en orden."""
    artist = await _artist(owner_engine)
    arts = [await _valid_artwork(owner_engine) for _ in range(4)]
    return [await _art_track(owner_engine, artist, art) for art in arts], arts


def _refs(app_engine: AsyncEngine) -> ArtworkRefs:  # noqa: F811
    return ArtworkRefs(app_engine)


def _ids(tiles) -> list[uuid.UUID]:
    return [tile.artwork_id for tile in tiles]


def _element_ids(elements: list[dict]) -> list[str]:
    return [element["artwork_id"] for element in elements]


async def _list(client, header) -> dict[str, dict]:
    response = await _bounded(client.get(_PLAYLISTS, headers=header))
    assert response.status_code == 200, response.text
    return {item["id"]: item for item in response.json()["items"]}


# --- 1. aislamiento y borrado -------------------------------------------------------------


async def test_another_users_or_deleted_playlist_gives_no_tiles_by_query_and_by_route(
    make_client, test_db_env, owner_engine, app_engine  # noqa: F811
) -> None:
    client = make_client()
    header_a, user_a, _ = await _cuenta_y_sesion(client, test_db_env)
    header_b, user_b, _ = await _cuenta_y_sesion(client, test_db_env)
    tracks, arts = await _four_tracks(owner_engine)
    mine = await _playlist(owner_engine, user_a, tracks)
    deleted = await _playlist(owner_engine, user_a, tracks, deleted=True)
    refs = _refs(app_engine)

    right = await refs.resolve_playlist_tiles(user_a, [mine, deleted], MOSAIC_SCAN_LIMIT)
    wrong = await refs.resolve_playlist_tiles(user_b, [mine, deleted], MOSAIC_SCAN_LIMIT)

    assert _ids(right[mine]) == arts
    assert right[deleted] == []
    assert wrong == {mine: [], deleted: []}

    own_b = await client.post(_PLAYLISTS, json={"name": "De B"}, headers=header_b)
    assert own_b.status_code == 201, own_b.text
    listed_b = await _list(client, header_b)
    assert set(listed_b) == {own_b.json()["id"]}
    assert listed_b[own_b.json()["id"]]["artwork_tiles"] == []
    assert str(mine) not in listed_b
    listed_a = await _list(client, header_a)
    assert set(listed_a) == {str(mine)}  # la borrada no sale
    assert _element_ids(listed_a[str(mine)]["artwork_tiles"]) == [str(art) for art in arts]


# --- 2. ventana de MOSAIC_SCAN_LIMIT -------------------------------------------------------


async def test_position_49_is_scanned_and_position_50_is_not(
    test_db_env, owner_engine, app_engine, make_client  # noqa: F811
) -> None:
    client = make_client()
    _, user, _ = await _cuenta_y_sesion(client, test_db_env)
    artist = await _artist(owner_engine)
    arts = [await _valid_artwork(owner_engine) for _ in range(4)]
    x, y, z, w = [await _art_track(owner_engine, artist, art) for art in arts]
    assert MOSAIC_SCAN_LIMIT == 50
    # La cuarta distinta en 49 entra; en 50 ya no.
    inside = await _playlist(owner_engine, user, [x] * 47 + [y, z, w])
    outside = await _playlist(owner_engine, user, [x] * 48 + [y, z, w])

    tiles = await _refs(app_engine).resolve_playlist_tiles(user, [inside, outside], MOSAIC_SCAN_LIMIT)

    assert _ids(tiles[inside]) == arts
    assert _ids(tiles[outside]) == [arts[0]]


# --- 3. alias --------------------------------------------------------------------------------


async def test_aliases_resolve_to_the_survivor_and_count_once(
    test_db_env, owner_engine, app_engine, make_client  # noqa: F811
) -> None:
    client = make_client()
    _, user, _ = await _cuenta_y_sesion(client, test_db_env)
    artist = await _artist(owner_engine)
    survivor = await _valid_artwork(owner_engine)
    alias_one = await _artwork(owner_engine, merged_into_id=survivor)
    alias_two = await _artwork(owner_engine, merged_into_id=survivor)
    others = [await _valid_artwork(owner_engine) for _ in range(3)]
    t_one = await _art_track(owner_engine, artist, alias_one)
    t_two = await _art_track(owner_engine, artist, alias_two)
    rest = [await _art_track(owner_engine, artist, art) for art in others]
    only_aliases = await _playlist(owner_engine, user, [t_one, t_two])
    with_others = await _playlist(owner_engine, user, [t_one, t_two, *rest])

    tiles = await _refs(app_engine).resolve_playlist_tiles(user, [only_aliases, with_others], MOSAIC_SCAN_LIMIT)

    assert _ids(tiles[only_aliases]) == [survivor]
    assert _ids(tiles[with_others]) == [survivor, *others]


# --- 4. 4 álbumes / 1-3 --------------------------------------------------------------------


async def test_four_distinct_albums_give_four_tiles_in_order_and_two_or_three_give_one(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    artist = await _artist(owner_engine)
    arts = [await _valid_artwork(owner_engine) for _ in range(4)]
    albums = [await _album(owner_engine, artist, art) for art in arts]
    tracks = [await _track(owner_engine, artist, [album]) for album in albums]
    four = await _playlist(owner_engine, user, tracks)
    three = await _playlist(owner_engine, user, tracks[:3])
    two = await _playlist(owner_engine, user, tracks[:2])
    none = await _playlist(owner_engine, user, [await _art_track(owner_engine, artist, None)])

    listed = await _list(client, header)
    detail = await _bounded(client.get(f"{_PLAYLISTS}/{four}", headers=header))

    assert _element_ids(listed[str(four)]["artwork_tiles"]) == [str(art) for art in arts]
    assert _element_ids(listed[str(three)]["artwork_tiles"]) == [str(arts[0])]
    assert _element_ids(listed[str(two)]["artwork_tiles"]) == [str(arts[0])]
    assert listed[str(none)]["artwork_tiles"] == []
    assert detail.status_code == 200, detail.text
    assert _element_ids(detail.json()["playlist"]["artwork_tiles"]) == [str(art) for art in arts]


# --- 5. PATCH, POST, recently-played ---------------------------------------------------------


async def test_patch_brings_the_tiles_and_post_gives_an_empty_list(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    tracks, arts = await _four_tracks(owner_engine)
    playlist = await _playlist(owner_engine, user, tracks)

    created = await client.post(_PLAYLISTS, json={"name": "Nueva"}, headers=header)
    assert created.status_code == 201, created.text
    assert created.json()["artwork_tiles"] == []

    revision = (await _bounded(client.get(f"{_PLAYLISTS}/{playlist}", headers=header))).json()["playlist"][
        "revision"
    ]
    renamed = await _bounded(
        client.patch(
            f"{_PLAYLISTS}/{playlist}",
            json={"name": "Otro nombre"},
            headers={**header, "If-Match": f'"{revision}"'},
        )
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Otro nombre"
    assert _element_ids(renamed.json()["artwork_tiles"]) == [str(art) for art in arts]


async def test_recently_played_with_playlist_context_brings_the_tiles(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    tracks, arts = await _four_tracks(owner_engine)
    async with owner_engine.begin() as connection:
        asset = await insertar_asset(connection, state="available")
        await enlazar(connection, tracks[0], asset, is_primary=True, bound_at=datetime.now(timezone.utc))
    playlist = await _playlist(owner_engine, user, tracks)
    item = {
        "client_listen_id": str(uuid.uuid4()),
        "track_id": str(tracks[0]),
        "started_at": (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(),
        "played_ms": 200000,
        "duration_ms": 200000,
        "context": {"kind": "playlist", "id": str(playlist)},
    }
    posted = await client.post(_LISTENS, json={"items": [item]}, headers=header)
    assert posted.status_code == 200, posted.text

    response = await _bounded(client.get(_RECENT, headers=header))

    assert response.status_code == 200, response.text
    cards = [card for card in response.json()["items"] if card["kind"] == "playlist"]
    assert [card["playlist"]["id"] for card in cards] == [str(playlist)]
    assert _element_ids(cards[0]["playlist"]["artwork_tiles"]) == [str(art) for art in arts]


# --- 6. la espera acotada no incluye las teselas -----------------------------------------------


class _SpyWait:
    def __init__(self) -> None:
        self.waited_on: list = []

    async def blurhashes_within_budget(self, _session_id, refs) -> dict:
        self.waited_on.extend(ref.artwork_id for ref in refs if ref is not None)
        return {}


async def test_loading_playlist_tiles_does_not_feed_them_to_the_bounded_wait(
    test_db_env, owner_engine, app_engine, make_client  # noqa: F811
) -> None:
    client = make_client()
    _, user, session_id = await _cuenta_y_sesion(client, test_db_env)
    tracks, arts = await _four_tracks(owner_engine)  # `pending` con BlurHash
    playlist = await _playlist(owner_engine, user, tracks)
    spy = _SpyWait()
    serving = ArtworkServing(
        ArtworkRefs(app_engine), lambda: _KEYRING, store=ArtworkStore(app_engine), wait=spy  # type: ignore[arg-type]
    )

    loaded = await _bounded(
        serving.load(SimpleNamespace(user_id=user, session_id=session_id), playlist_ids=[playlist])
    )

    assert _ids(loaded.playlist_tiles[playlist]) == arts
    assert not set(spy.waited_on) & set(arts)
    assert len(loaded.playlist_tiles_of(playlist)) == 4


# --- 7. el número de sentencias no depende del número de playlists -----------------------------


async def test_statement_count_is_the_same_for_one_and_for_thirty_playlists(
    test_db_env, owner_engine, app_engine, make_client  # noqa: F811
) -> None:
    client = make_client()
    _, user, _ = await _cuenta_y_sesion(client, test_db_env)
    tracks, _ = await _four_tracks(owner_engine)
    playlists = [await _playlist(owner_engine, user, tracks) for _ in range(30)]
    refs = _refs(app_engine)

    with _StatementCounter(app_engine) as one:
        await refs.resolve_playlist_tiles(user, playlists[:1], MOSAIC_SCAN_LIMIT)
    with _StatementCounter(app_engine) as thirty:
        result = await refs.resolve_playlist_tiles(user, playlists, MOSAIC_SCAN_LIMIT)

    assert len(result) == 30 and all(len(tiles) == 4 for tiles in result.values())
    assert len(one.statements) == len(thirty.statements) >= 1


# --- 8. medición 200 x 50 -----------------------------------------------------------------------


async def test_resolving_200_playlists_of_50_items_stays_within_a_generous_ceiling(
    test_db_env, owner_engine, app_engine, make_client, capsys  # noqa: F811
) -> None:
    client = make_client()
    _, user, _ = await _cuenta_y_sesion(client, test_db_env)
    artist = await _artist(owner_engine)
    tracks = [
        await _art_track(owner_engine, artist, await _valid_artwork(owner_engine)) for _ in range(50)
    ]
    playlists = [await _playlist(owner_engine, user, tracks) for _ in range(200)]
    refs = _refs(app_engine)

    started = time.perf_counter()
    result = await _bounded(refs.resolve_playlist_tiles(user, playlists, MOSAIC_SCAN_LIMIT))
    elapsed = time.perf_counter() - started

    with capsys.disabled():
        print(f"\n[M28 T1] resolve_playlist_tiles 200x50: {elapsed * 1000:.0f} ms")
    assert len(result) == 200 and all(len(tiles) == 4 for tiles in result.values())
    assert elapsed < 10.0
