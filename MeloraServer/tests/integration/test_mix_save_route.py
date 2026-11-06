"""M23c I-S9: `POST /api/v1/me/mixes/{id}/save` contra `melora_ci`, con el rol real del `api` (spec §6)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.test_artwork_chain import _bounded
from tests.integration.test_artwork_ingest import app_engine, owner_engine, server  # noqa: F401
from tests.integration.test_artwork_route import _clean_catalog, make_client  # noqa: F401
from tests.integration.test_media_audio_endpoint import _cuenta_y_sesion
from tests.integration.test_mixes_routes import _MIXES, _PLAYLISTS, _get, _plain_track
from tests.integration.test_mixes_routes_m23c import _seed_mix
from tests.integration.test_playlist_unresolved_readers import _seed_playlist

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_TITLE = "Mi Daily de prueba"


def _today() -> date:
    return datetime.now(timezone.utc).date()


async def _post(client, header, mix_id, *, key=None, generation: int = 1, local_date: date | None = None):
    headers = dict(header)
    if key is not None:
        headers["Idempotency-Key"] = str(key)
    body = {"generation": generation, "local_date": (local_date or _today()).isoformat()}
    return await _bounded(client.post(f"{_MIXES}/{mix_id}/save", headers=headers, json=body))


async def _items(owner_engine: AsyncEngine, mix_id: uuid.UUID, generation: int, tracks: list) -> None:  # noqa: F811
    async with owner_engine.begin() as connection:
        for position, track_id in enumerate(tracks):
            await connection.execute(
                text("INSERT INTO mix_item (mix_id, generation, position, track_id) VALUES (:m, :g, :p, :t)"),
                {"m": mix_id, "g": generation, "p": position, "t": track_id},
            )


async def _mix_with_tracks(owner_engine, user, count: int = 12, generation: int = 1):  # noqa: F811
    tracks = [await _plain_track(owner_engine) for _ in range(count)]
    mix_id = await _seed_mix(
        owner_engine, user, "daily", seed_kind=None, seed_name=None, title=_TITLE, generation=generation
    )
    await _items(owner_engine, mix_id, generation, tracks)
    return mix_id, tracks


async def _saved_rows(owner_engine: AsyncEngine, user: uuid.UUID):  # noqa: F811
    async with owner_engine.connect() as connection:
        return (
            await connection.execute(
                text("SELECT id FROM playlist WHERE user_id = :u AND save_request_key IS NOT NULL"), {"u": user}
            )
        ).all()


async def _track_ids(client, header, playlist_id: str) -> list[str]:
    detail = await _get(client, header, f"{_PLAYLISTS}/{playlist_id}")
    assert detail.status_code == 200, detail.text
    return [item["row"]["track"]["id"] for item in detail.json()["items"]]


async def test_caso1_guarda_doce_pistas_en_orden_con_nombre_y_saved_from_mix(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    mix_id, tracks = await _mix_with_tracks(owner_engine, user)
    day = _today() - timedelta(days=1)

    response = await _post(client, header, mix_id, key=uuid.uuid4(), local_date=day)

    assert response.status_code == 201, response.text
    playlist = response.json()["playlist"]
    assert playlist["name"] == f"{_TITLE} · {_MONTHS[day.month - 1]} {day.day}"
    assert playlist["saved_from_mix"] == {"kind": "daily", "title": _TITLE}
    assert await _track_ids(client, header, playlist["id"]) == [str(t) for t in tracks]
    listed = await _get(client, header, _PLAYLISTS)
    entry = {item["id"]: item for item in listed.json()["items"]}[playlist["id"]]
    assert entry["saved_from_mix"] == {"kind": "daily", "title": _TITLE}
    detail = await _get(client, header, f"{_PLAYLISTS}/{playlist['id']}")
    assert detail.json()["playlist"]["saved_from_mix"] == {"kind": "daily", "title": _TITLE}


async def test_caso2_reintento_con_la_misma_clave_da_200_y_la_misma_playlist(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    mix_id, _ = await _mix_with_tracks(owner_engine, user)
    key = uuid.uuid4()

    first = await _post(client, header, mix_id, key=key)
    second = await _post(client, header, mix_id, key=key)

    assert (first.status_code, second.status_code) == (201, 200), second.text
    assert second.json()["playlist"]["id"] == first.json()["playlist"]["id"]
    assert len(await _saved_rows(owner_engine, user)) == 1


async def test_caso3_dos_reintentos_concurrentes_dejan_una_sola_playlist(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    mix_id, tracks = await _mix_with_tracks(owner_engine, user)
    key = uuid.uuid4()

    one, two = await asyncio.gather(
        _post(client, header, mix_id, key=key), _post(client, header, mix_id, key=key)
    )

    assert sorted([one.status_code, two.status_code]) == [200, 201], (one.text, two.text)
    assert one.json()["playlist"]["id"] == two.json()["playlist"]["id"]
    assert len(await _saved_rows(owner_engine, user)) == 1
    assert await _track_ids(client, header, one.json()["playlist"]["id"]) == [str(t) for t in tracks]


async def test_caso4_dos_claves_distintas_hacen_dos_copias(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    mix_id, _ = await _mix_with_tracks(owner_engine, user)

    first = await _post(client, header, mix_id, key=uuid.uuid4())
    second = await _post(client, header, mix_id, key=uuid.uuid4())

    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json()["playlist"]["id"] != second.json()["playlist"]["id"]
    assert len(await _saved_rows(owner_engine, user)) == 2


async def test_caso5_la_misma_clave_con_otra_generacion_es_409(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    mix_id, _ = await _mix_with_tracks(owner_engine, user, generation=2)
    await _items(owner_engine, mix_id, 1, [await _plain_track(owner_engine)])
    key = uuid.uuid4()
    assert (await _post(client, header, mix_id, key=key, generation=2)).status_code == 201

    response = await _post(client, header, mix_id, key=key, generation=1)

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "conflict.idempotency_key_reused"
    assert len(await _saved_rows(owner_engine, user)) == 1


async def test_caso6_generacion_purgada_o_futura_es_409_mix_generation_gone(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    mix_id, _ = await _mix_with_tracks(owner_engine, user, generation=3)

    purged = await _post(client, header, mix_id, key=uuid.uuid4(), generation=1)
    future = await _post(client, header, mix_id, key=uuid.uuid4(), generation=9)

    for response in (purged, future):
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "conflict.mix_generation_gone"
    assert await _saved_rows(owner_engine, user) == []


async def test_caso7_mix_ajeno_es_404_identico_al_inexistente(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    _, other, _ = await _cuenta_y_sesion(client, test_db_env)
    foreign_mix, _ = await _mix_with_tracks(owner_engine, other)

    foreign = await _post(client, header, foreign_mix, key=uuid.uuid4())
    missing = await _post(client, header, uuid.uuid4(), key=uuid.uuid4())

    assert foreign.status_code == missing.status_code == 404
    first, second = foreign.json(), missing.json()
    assert first["code"] == second["code"] == "mix.not_found"
    assert {k: v for k, v in first.items() if k != "request_id"} == {
        k: v for k, v in second.items() if k != "request_id"
    }
    assert await _saved_rows(owner_engine, other) == []


async def _delete_mix(owner_engine: AsyncEngine, mix_id: uuid.UUID) -> None:  # noqa: F811
    async with owner_engine.begin() as connection:
        await connection.execute(text("DELETE FROM mix WHERE id = :m"), {"m": mix_id})


async def test_sa2_reintento_con_el_mix_ya_desaparecido_da_200_y_la_misma_playlist(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    mix_id, _ = await _mix_with_tracks(owner_engine, user)
    key = uuid.uuid4()
    first = await _post(client, header, mix_id, key=key)
    assert first.status_code == 201, first.text
    await _delete_mix(owner_engine, mix_id)

    retry = await _post(client, header, mix_id, key=key)

    assert retry.status_code == 200, retry.text
    assert retry.json()["playlist"]["id"] == first.json()["playlist"]["id"]
    assert len(await _saved_rows(owner_engine, user)) == 1


async def test_sa2_con_el_mix_desaparecido_otra_generacion_sigue_siendo_409_y_borrada_404(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    mix_id, _ = await _mix_with_tracks(owner_engine, user)
    key = uuid.uuid4()
    first = await _post(client, header, mix_id, key=key)
    assert first.status_code == 201, first.text
    await _delete_mix(owner_engine, mix_id)

    other_content = await _post(client, header, mix_id, key=key, generation=2)
    assert other_content.status_code == 409, other_content.text
    assert other_content.json()["code"] == "conflict.idempotency_key_reused"

    removed = await _bounded(
        client.delete(f"{_PLAYLISTS}/{first.json()['playlist']['id']}", headers=header)
    )
    assert removed.status_code in (200, 204), removed.text
    after_delete = await _post(client, header, mix_id, key=key)
    assert after_delete.status_code == 404, after_delete.text


async def test_sa2_una_clave_ajena_no_sondea_nada_con_el_mix_inexistente(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    other_header, other, _ = await _cuenta_y_sesion(client, test_db_env)
    mix_id, _ = await _mix_with_tracks(owner_engine, other)
    key = uuid.uuid4()
    assert (await _post(client, other_header, mix_id, key=key)).status_code == 201
    await _delete_mix(owner_engine, mix_id)

    probe = await _post(client, header, mix_id, key=key)

    assert probe.status_code == 404
    assert probe.json()["code"] == "mix.not_found"


async def test_as3_generation_por_encima_de_int4_es_422(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    mix_id, _ = await _mix_with_tracks(owner_engine, user)

    response = await _post(client, header, mix_id, key=uuid.uuid4(), generation=2**31)

    assert response.status_code == 422, response.text


async def test_caso8_la_copia_es_independiente_y_las_pistas_sin_audio_entran(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    mix_id, tracks = await _mix_with_tracks(owner_engine, user, count=3)
    saved = (await _post(client, header, mix_id, key=uuid.uuid4())).json()["playlist"]["id"]

    async with owner_engine.begin() as connection:
        await connection.execute(text("DELETE FROM mix_item WHERE mix_id = :m"), {"m": mix_id})
        await connection.execute(text("UPDATE mix SET current_generation = 2 WHERE id = :m"), {"m": mix_id})
    await _items(owner_engine, mix_id, 2, [await _plain_track(owner_engine)])

    # `_plain_track` no crea audio alguno: las pistas sin audio entran igualmente.
    assert await _track_ids(client, header, saved) == [str(t) for t in tracks]


async def test_caso9_sin_cabecera_o_con_cabecera_no_uuid_es_400_y_local_date_a_3_dias_es_422(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    mix_id, _ = await _mix_with_tracks(owner_engine, user)

    missing = await _post(client, header, mix_id)
    garbage = await _bounded(
        client.post(
            f"{_MIXES}/{mix_id}/save",
            headers={**header, "Idempotency-Key": "no-es-uuid"},
            json={"generation": 1, "local_date": _today().isoformat()},
        )
    )
    far = await _post(client, header, mix_id, key=uuid.uuid4(), local_date=_today() + timedelta(days=3))

    for response in (missing, garbage):
        assert response.status_code == 400, response.text
        assert response.json()["code"] == "validation.invalid_idempotency_key"
    assert far.status_code == 422, far.text
    assert await _saved_rows(owner_engine, user) == []


async def test_caso10_una_playlist_importada_sigue_con_saved_from_mix_null_y_su_origin(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    imported = await _seed_playlist(owner_engine, user, [], imported=True)

    detail = (await _get(client, header, f"{_PLAYLISTS}/{imported}")).json()["playlist"]
    listed = {i["id"]: i for i in (await _get(client, header, _PLAYLISTS)).json()["items"]}[str(imported)]

    for body in (detail, listed):
        assert body["saved_from_mix"] is None
        assert body["origin"]["provider"] == "spotify"
