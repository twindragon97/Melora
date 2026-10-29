"""M20 T3 (spec `m20-spotify-import.md` §5): los lectores con filas de playlist sin pista.

Una fila sin pista (`track_id IS NULL`, con `resolution_id`) no puede romper ni contar en
ningún lector de playlists: el detalle las separa en `unresolved_items`, y el mosaico,
«Descargar todo», `download_summary`, recientes y el estado del usuario las ignoran.
Todo contra las rutas reales y `melora_ci`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.seed_playback import enlazar, insertar_asset
from tests.integration.test_artwork_chain import _album, _artist, _bounded, _track  # noqa: F401
from tests.integration.test_artwork_ingest import app_engine, owner_engine, server  # noqa: F401
from tests.integration.test_artwork_route import _clean_catalog, make_client  # noqa: F401
from tests.integration.test_media_audio_endpoint import _cuenta_y_sesion
from tests.integration.test_playlist_mosaic_tiles import _art_track, _element_ids, _valid_artwork

_PLAYLISTS = "/api/v1/me/playlists"
_BULKS = "/api/v1/me/bulk-downloads"
_RECENT = "/api/v1/me/recently-played"
_LISTENS = "/api/v1/me/listens"
_SPOTIFY_ID = "37i9dQZF1DXcBWIGoYBM5M"

# Estado de `match_resolution` -> estado del contrato (spec §1.5 / ADR-0032 §2).
_EXPECTED_STATUS = {
    "queued": "pending",
    "transient_failure": "pending",
    "needs_choice": "needs_pick",
    "no_candidates": "not_found",
    "insufficient_metadata": "not_found",
    "dismissed": "not_found",
}


async def _seed_playlist(
    owner_engine: AsyncEngine,  # noqa: F811
    user_id: uuid.UUID,
    layout: list,
    *,
    imported: bool = False,
) -> uuid.UUID:
    """`layout`: por posición, un UUID de pista o un estado de `match_resolution`.

    El título del expediente es el propio estado, para identificar la fila en las respuestas."""
    playlist_id = uuid.uuid4()
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO playlist (id, user_id, name, origin_provider, origin_external_id, "
                "imported_at) VALUES (:id, :u, 'Mezcla', :provider, :external, :imported_at)"
            ),
            {
                "id": playlist_id,
                "u": user_id,
                "provider": "spotify" if imported else None,
                "external": _SPOTIFY_ID if imported else None,
                "imported_at": datetime.now(timezone.utc) if imported else None,
            },
        )
        for position, entry in enumerate(layout):
            resolution_id = None
            track_id = None
            if isinstance(entry, uuid.UUID):
                track_id = entry
            else:
                resolution_id = uuid.uuid4()
                await connection.execute(
                    text(
                        "INSERT INTO match_resolution (id, target_title, target_artists, "
                        "target_album, target_duration_s, source_reference, request_kind, "
                        "requested_by_user_id, state) VALUES (:id, :title, "
                        "CAST('[\"Ana\", \"Beto\"]' AS jsonb), 'Disco', 200, :source, 'import', "
                        ":u, :state)"
                    ),
                    {
                        "id": resolution_id,
                        "title": entry,
                        "source": f"spotify:track:{uuid.uuid4().hex}",
                        "u": user_id,
                        "state": entry,
                    },
                )
            await connection.execute(
                text(
                    "INSERT INTO playlist_item (id, playlist_id, track_id, resolution_id, position) "
                    "VALUES (:id, :p, :t, :r, :pos)"
                ),
                {"id": uuid.uuid4(), "p": playlist_id, "t": track_id, "r": resolution_id, "pos": position},
            )
    return playlist_id


async def _three_tracks(owner_engine: AsyncEngine) -> list[uuid.UUID]:  # noqa: F811
    artist = await _artist(owner_engine)
    return [await _art_track(owner_engine, artist, None) for _ in range(3)]


def _layout(tracks: list[uuid.UUID]) -> list:
    # posiciones reales 0..7; las no resueltas, intercaladas entre las resueltas
    return [
        tracks[0], "queued", tracks[1], "needs_choice", "no_candidates", tracks[2],
        "dismissed", "transient_failure",
    ]


def _unresolved_by_title(body: dict) -> dict[str, dict]:
    return {item["title"]: item for item in body["unresolved_items"]}


async def _detail(client, header, playlist_id) -> dict:
    response = await _bounded(client.get(f"{_PLAYLISTS}/{playlist_id}", headers=header))
    assert response.status_code == 200, response.text
    return response.json()


# --- 1. detalle por HTTP --------------------------------------------------------------------


async def test_detail_splits_rows_and_maps_states_and_one_based_positions(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    other_header, _other, _ = await _cuenta_y_sesion(client, test_db_env)
    tracks = await _three_tracks(owner_engine)
    playlist = await _seed_playlist(owner_engine, user, _layout(tracks), imported=True)

    body = await _detail(client, header, playlist)
    foreign = await _bounded(client.get(f"{_PLAYLISTS}/{playlist}", headers=other_header))

    assert [item["row"]["track"]["id"] for item in body["items"]] == [str(t) for t in tracks]
    assert [item["row"]["position"] for item in body["items"]] == [1, 3, 6]
    unresolved = _unresolved_by_title(body)
    assert {title: item["position"] for title, item in unresolved.items()} == {
        "queued": 2, "needs_choice": 4, "no_candidates": 5, "dismissed": 7, "transient_failure": 8,
    }
    assert [item["position"] for item in body["unresolved_items"]] == [2, 4, 5, 7, 8]
    for title, item in unresolved.items():
        assert item["status"] == _EXPECTED_STATUS[title], title
    assert unresolved["needs_choice"]["artists"] == ["Ana", "Beto"]
    assert unresolved["needs_choice"]["album"] == "Disco"
    assert unresolved["needs_choice"]["duration_ms"] == 200000
    playlist_body = body["playlist"]
    assert playlist_body["track_count"] == 3
    assert playlist_body["unresolved_count"] == 5
    assert playlist_body["origin"]["provider"] == "spotify"
    assert playlist_body["origin"]["url"] == f"https://open.spotify.com/playlist/{_SPOTIFY_ID}"
    assert body["active_import"] is None
    assert foreign.status_code == 404


async def test_playlist_without_origin_has_null_origin_and_list_counts(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    tracks = await _three_tracks(owner_engine)
    playlist = await _seed_playlist(owner_engine, user, _layout(tracks))

    body = await _detail(client, header, playlist)
    listed = await _bounded(client.get(_PLAYLISTS, headers=header))

    assert body["playlist"]["origin"] is None
    entry = {item["id"]: item for item in listed.json()["items"]}[str(playlist)]
    assert (entry["track_count"], entry["unresolved_count"], entry["origin"]) == (3, 5, None)


# --- 2. move y borrado ----------------------------------------------------------------------


async def test_move_and_delete_work_over_all_rows_including_unresolved(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    tracks = await _three_tracks(owner_engine)
    playlist = await _seed_playlist(owner_engine, user, _layout(tracks))
    before = await _detail(client, header, playlist)
    third = before["items"][2]["item_id"]
    revision = before["playlist"]["revision"]

    # `to_index` es 0-based sobre las 8 filas, no sobre las 3 resueltas.
    moved = await _bounded(
        client.post(
            f"{_PLAYLISTS}/{playlist}/items/{third}/move",
            json={"to_index": 0},
            headers={**header, "If-Match": f'"{revision}"'},
        )
    )
    after_move = await _detail(client, header, playlist)
    too_far = await _bounded(
        client.post(
            f"{_PLAYLISTS}/{playlist}/items/{third}/move",
            json={"to_index": 8},
            headers={**header, "If-Match": f'"{moved.json()["revision"]}"'},
        )
    )

    assert moved.status_code == 200, moved.text
    assert moved.json()["revision"] > revision
    assert [item["row"]["track"]["id"] for item in after_move["items"]] == [
        str(tracks[2]), str(tracks[0]), str(tracks[1])
    ]
    assert [item["row"]["position"] for item in after_move["items"]] == [1, 2, 4]
    assert {t: i["position"] for t, i in _unresolved_by_title(after_move).items()} == {
        "queued": 3, "needs_choice": 5, "no_candidates": 6, "dismissed": 7, "transient_failure": 8,
    }
    assert too_far.status_code == 422 and too_far.json()["code"] == "playlist.index_out_of_range"

    # Borrar una fila no resuelta cierra el hueco y sube la revisión.
    victim = _unresolved_by_title(after_move)["needs_choice"]["item_id"]
    moved_revision = after_move["playlist"]["revision"]
    deleted = await _bounded(
        client.delete(
            f"{_PLAYLISTS}/{playlist}/items/{victim}",
            headers={**header, "If-Match": f'"{moved_revision}"'},
        )
    )
    final = await _detail(client, header, playlist)

    assert deleted.status_code == 204, deleted.text
    assert final["playlist"]["revision"] > moved_revision
    assert final["playlist"]["unresolved_count"] == 4
    assert [item["row"]["position"] for item in final["items"]] == [1, 2, 4]
    assert {t: i["position"] for t, i in _unresolved_by_title(final).items()} == {
        "queued": 3, "no_candidates": 5, "dismissed": 6, "transient_failure": 7,
    }


# --- 3. mosaico -----------------------------------------------------------------------------


async def test_unresolved_rows_neither_count_nor_break_the_mosaic(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    artist = await _artist(owner_engine)
    arts = [await _valid_artwork(owner_engine) for _ in range(4)]
    albums = [await _album(owner_engine, artist, art) for art in arts]
    tracks = [await _track(owner_engine, artist, [album]) for album in albums]
    layout = ["queued", "no_candidates", tracks[0], "needs_choice", tracks[1], tracks[2], tracks[3]]
    playlist = await _seed_playlist(owner_engine, user, layout)
    only_unresolved = await _seed_playlist(owner_engine, user, ["queued", "needs_choice"])

    body = await _detail(client, header, playlist)
    listed = await _bounded(client.get(_PLAYLISTS, headers=header))
    by_id = {item["id"]: item for item in listed.json()["items"]}

    expected = [str(art) for art in arts]
    assert _element_ids(body["playlist"]["artwork_tiles"]) == expected
    assert _element_ids(by_id[str(playlist)]["artwork_tiles"]) == expected
    assert by_id[str(only_unresolved)]["artwork_tiles"] == []


# --- 4. «Descargar todo» y download_summary -------------------------------------------------


async def test_download_all_enqueues_only_resolved_rows_and_summary_ignores_the_rest(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    tracks = await _three_tracks(owner_engine)
    playlist = await _seed_playlist(owner_engine, user, _layout(tracks))

    detail = await _detail(client, header, playlist)
    created = await _bounded(
        client.post(
            _BULKS,
            json={
                "source": {"kind": "playlist", "id": str(playlist)},
                "scope": "missing",
                "item_order": None,
                "acknowledge_deferral": False,
            },
            headers=header,
        )
    )

    assert detail["download_summary"]["total"] == 3
    assert created.status_code == 201, created.text
    assert created.json()["bulk"]["item_count"] == 3
    assert created.json()["bulk"]["download_summary"]["total"] == 3
    async with owner_engine.connect() as connection:
        enqueued = (
            await connection.execute(text("SELECT count(*) FROM bulk_download_item"))
        ).scalar_one()
    assert enqueued == 3


# --- 5. recientes y estado del usuario ------------------------------------------------------


async def test_recently_played_with_playlist_context_ignores_unresolved_rows(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    tracks = await _three_tracks(owner_engine)
    async with owner_engine.begin() as connection:
        asset = await insertar_asset(connection, state="available")
        await enlazar(connection, tracks[0], asset, is_primary=True, bound_at=datetime.now(timezone.utc))
    playlist = await _seed_playlist(owner_engine, user, _layout(tracks), imported=True)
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
    assert cards[0]["playlist"]["track_count"] == 3
    assert cards[0]["playlist"]["unresolved_count"] == 5


async def test_user_state_of_rows_is_computed_with_unresolved_rows_present(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    """`in_library` (like_store `_SELECT_USER_STATE`) une `playlist_item` por `track_id`: las
    filas sin pista no pueden coincidir con nada ni romper el detalle."""
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    tracks = await _three_tracks(owner_engine)
    playlist = await _seed_playlist(owner_engine, user, _layout(tracks))

    body = await _detail(client, header, playlist)

    states = [item["row"]["user_state"] for item in body["items"]]
    assert len(states) == 3
    assert all(state["in_library"] is True and state["is_liked"] is False for state in states)
