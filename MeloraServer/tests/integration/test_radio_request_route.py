"""`POST /api/v1/me/radios` contra `melora_ci`, con el rol real del `api`.

El riesgo principal es de permisos de columna: el `UPDATE` de demanda lee `not_before` y 0052 sólo da
`SELECT (demand)`. Cualquier prueba con fila en `mix_generation_state` lo ejercita.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.personalization.mix_models import RadioEntryKind
from tests.integration.test_artwork_chain import _bounded
from tests.integration.test_artwork_ingest import app_engine, owner_engine, server  # noqa: F401
from tests.integration.test_artwork_route import _clean_catalog, make_client  # noqa: F401
from tests.integration.test_media_audio_endpoint import _cuenta_y_sesion
from tests.integration.test_mixes_routes import _MIXES, _get

_RADIOS = "/api/v1/me/radios"


async def _post(client, header, kind: str, entry_id: uuid.UUID):
    return await _bounded(client.post(_RADIOS, headers=header, json={"entry_kind": kind, "entry_id": str(entry_id)}))


async def _run(owner_engine: AsyncEngine, sql: str, **params):  # noqa: F811
    async with owner_engine.begin() as connection:
        result = await connection.execute(text(sql), params)
        return result.all() if result.returns_rows else []


async def _link(owner_engine: AsyncEngine, user_id: uuid.UUID) -> None:  # noqa: F811
    name = f"lfm{uuid.uuid4().hex[:10]}"
    await _run(
        owner_engine,
        "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, session_key_ciphertext, "
        "session_key_key_version, status) VALUES (:u, :n, :n, '\\x00', 1, 'linked')",
        u=user_id, n=name,
    )


async def _state(owner_engine: AsyncEngine, user_id: uuid.UUID, demand: str) -> None:  # noqa: F811
    await _run(
        owner_engine,
        "INSERT INTO mix_generation_state (user_id, demand, not_before) VALUES (:u, :d, now() - interval '1 hour')",
        u=user_id, d=demand,
    )


async def _demand(owner_engine: AsyncEngine, user_id: uuid.UUID):  # noqa: F811
    return (
        await _run(
            owner_engine, "SELECT demand, not_before FROM mix_generation_state WHERE user_id = :u", u=user_id
        )
    )[0]


async def _artist(owner_engine: AsyncEngine, name: str) -> uuid.UUID:  # noqa: F811
    artist_id = uuid.uuid4()
    await _run(
        owner_engine,
        "INSERT INTO artist (id, name, name_normalized, disambiguation, normalizer_version, created_at) "
        "VALUES (:id, :n, :k, NULL, 1, now())",
        id=artist_id, n=name, k=name.lower(),
    )
    return artist_id


async def _track(owner_engine: AsyncEngine, artist_id: uuid.UUID, title: str) -> uuid.UUID:  # noqa: F811
    track_id = uuid.uuid4()
    await _run(
        owner_engine,
        "INSERT INTO track (id, title, title_normalized, primary_artist_id, duration_ms_canonical, isrc, "
        "version_type, explicitness, version_label, remaster_year, is_official_audio, variant_key, "
        "normalizer_version, merged_into_id, created_at) VALUES (:id, :t, :t, :a, 200000, NULL, 'original', "
        "'unknown', '', NULL, true, :vk, 1, NULL, now())",
        id=track_id, t=title.lower(), a=artist_id, vk=uuid.uuid4().hex,
    )
    return track_id


async def _album(owner_engine: AsyncEngine, artist_id: uuid.UUID, title: str) -> uuid.UUID:  # noqa: F811
    album_id = uuid.uuid4()
    await _run(
        owner_engine,
        "INSERT INTO album (id, title, title_normalized, primary_artist_id, release_date, release_type, "
        "edition, total_tracks, normalizer_version, created_at) "
        "VALUES (:id, :t, :t, :a, NULL, 'album', 'standard', 1, 1, now())",
        id=album_id, t=title.lower(), a=artist_id,
    )
    return album_id


async def _radios_of(owner_engine: AsyncEngine, user_id: uuid.UUID):  # noqa: F811
    return await _run(
        owner_engine,
        "SELECT id, title, seed_key, origin, is_filling, last_requested_at, generated_at FROM mix "
        "WHERE user_id = :u AND kind = 'radio' AND origin = 'on_demand' ORDER BY last_requested_at",
        u=user_id,
    )


async def _linked_user(client, test_db_env, owner_engine, demand: str | None = "none"):  # noqa: F811
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    await _link(owner_engine, user)
    if demand is not None:
        await _state(owner_engine, user, demand)
    return header, user


async def test_riesgo1_el_rol_api_puede_escribir_la_demanda_con_el_sql_de_la_ruta(
    owner_engine, app_engine, test_db_env  # noqa: F811
) -> None:
    from melora.personalization import radio_request

    # Sin fila coincidente el UPDATE no escribe, pero Postgres comprueba los permisos de columna igualmente.
    async with app_engine.begin() as connection:
        await connection.execute(radio_request._LOCK_STATE, {"user_id": uuid.uuid4()})
        await connection.execute(
            radio_request._WRITE_DEMAND,
            {"user_id": uuid.uuid4(), "demand": "filling", "now": datetime.now(timezone.utc), "set_not_before": True},
        )


async def test_caso1_nueva_con_demanda_none_da_202_y_pasa_a_filling(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine)
    artist = await _artist(owner_engine, "Rose Tattoo")

    response = await _post(client, header, "artist", artist)

    assert response.status_code == 202, response.text
    mix = response.json()["mix"]
    assert mix["origin"] == "on_demand" and mix["is_filling"] is True and mix["item_count"] == 0
    assert mix["title"] == "Rose Tattoo Radio"
    demand, not_before = await _demand(owner_engine, user)
    assert demand == "filling"
    assert abs(not_before - datetime.now(timezone.utc)) < timedelta(minutes=2)


async def test_caso2_con_demanda_initial_no_se_rebaja_ni_toca_not_before(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine, demand="initial")
    before = await _demand(owner_engine, user)
    artist = await _artist(owner_engine, "Airbourne")

    response = await _post(client, header, "artist", artist)

    assert response.status_code == 202, response.text
    assert tuple(await _demand(owner_engine, user)) == tuple(before)


async def test_caso3_pista_y_album_titulan_con_el_artista_no_con_la_entidad(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, _ = await _linked_user(client, test_db_env, owner_engine)
    by_track = await _artist(owner_engine, "Avantasia")
    by_album = await _artist(owner_engine, "Led Zeppelin")
    track = await _track(owner_engine, by_track, "The Scarecrow")
    album = await _album(owner_engine, by_album, "Physical Graffiti")

    from_track = await _post(client, header, "track", track)
    from_album = await _post(client, header, "album", album)

    assert from_track.status_code == 202 and from_track.json()["mix"]["title"] == "Avantasia Radio"
    assert from_album.status_code == 202 and from_album.json()["mix"]["title"] == "Led Zeppelin Radio"


async def test_caso4_repetida_y_fresca_da_200_misma_fila_y_toca_last_requested_at(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine)
    artist = await _artist(owner_engine, "AC/DC")
    first = await _post(client, header, "artist", artist)
    await _run(owner_engine, "UPDATE mix SET last_requested_at = now() - interval '1 hour' WHERE user_id = :u", u=user)
    old = (await _radios_of(owner_engine, user))[0].last_requested_at

    second = await _post(client, header, "artist", artist)

    assert first.status_code == 202 and second.status_code == 200, second.text
    assert second.json()["mix"]["id"] == first.json()["mix"]["id"]
    rows = await _radios_of(owner_engine, user)
    assert len(rows) == 1 and rows[0].last_requested_at > old


async def test_caso5_vieja_da_202_y_demanda_regeneration(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine)
    artist = await _artist(owner_engine, "Airbourne")
    first = await _post(client, header, "artist", artist)
    await _run(
        owner_engine,
        "UPDATE mix SET generated_at = now() - interval '25 hours', next_due_at = now() - interval '1 minute' "
        "WHERE user_id = :u",
        u=user,
    )
    await _run(owner_engine, "UPDATE mix_generation_state SET demand = 'none' WHERE user_id = :u", u=user)

    second = await _post(client, header, "artist", artist)

    assert second.status_code == 202, second.text
    assert second.json()["mix"]["id"] == first.json()["mix"]["id"]
    assert (await _demand(owner_engine, user)).demand == "regeneration"


async def test_rsa1_la_vieja_es_la_que_el_worker_regeneraria_no_la_de_24_horas(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine)
    artist = await _artist(owner_engine, "Airbourne")
    await _post(client, header, "artist", artist)
    await _run(owner_engine, "UPDATE mix_generation_state SET demand = 'none' WHERE user_id = :u", u=user)
    # Regenerada hace 25 h pero con el jitter del publicador todavía no vencida.
    await _run(
        owner_engine,
        "UPDATE mix SET is_filling = false, generated_at = now() - interval '25 hours', "
        "next_due_at = now() + interval '1 hour' WHERE user_id = :u",
        u=user,
    )
    await _run(
        owner_engine,
        "INSERT INTO mix_item (mix_id, generation, position, track_id) "
        "SELECT m.id, m.current_generation, 0, :t FROM mix m WHERE m.user_id = :u",
        u=user, t=await _track(owner_engine, artist, "Item"),
    )

    fresh = await _post(client, header, "artist", artist)

    assert fresh.status_code == 200, fresh.text
    assert (await _demand(owner_engine, user)).demand == "none"

    await _run(owner_engine, "UPDATE mix SET next_due_at = now() - interval '1 minute' WHERE user_id = :u", u=user)

    due = await _post(client, header, "artist", artist)

    assert due.status_code == 202, due.text
    assert (await _demand(owner_engine, user)).demand == "regeneration"
    # R-sR1, contraprueba: la vieja CON pistas se regenera sin volver a «en llenado».
    assert due.json()["mix"]["is_filling"] is False
    assert (await _radios_of(owner_engine, user))[0].is_filling is False


async def test_rsa5_la_cerrada_sin_material_se_reintenta_al_pedirla_otra_vez(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine)
    artist = await _artist(owner_engine, "Rose Tattoo")
    first = await _post(client, header, "artist", artist)
    await _run(owner_engine, "UPDATE mix_generation_state SET demand = 'none' WHERE user_id = :u", u=user)
    # Cerrada sin pistas, reciente: «Not enough music».
    await _run(owner_engine, "UPDATE mix SET is_filling = false WHERE user_id = :u", u=user)

    second = await _post(client, header, "artist", artist)

    assert second.status_code == 202, second.text
    assert second.json()["mix"]["id"] == first.json()["mix"]["id"]
    assert (await _demand(owner_engine, user)).demand == "regeneration"


async def test_rsr1_la_cerrada_sin_material_vuelve_a_llenado_con_el_rol_api(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine)
    artist = await _artist(owner_engine, "Rose Tattoo")
    await _post(client, header, "artist", artist)
    await _run(owner_engine, "UPDATE mix_generation_state SET demand = 'none' WHERE user_id = :u", u=user)
    await _run(owner_engine, "UPDATE mix SET is_filling = false WHERE user_id = :u", u=user)
    assert (await _radios_of(owner_engine, user))[0].is_filling is False

    second = await _post(client, header, "artist", artist)

    assert second.status_code == 202, second.text
    assert second.json()["mix"]["is_filling"] is True
    assert (await _radios_of(owner_engine, user))[0].is_filling is True


async def test_caso6_dos_post_concurrentes_dejan_una_sola_fila(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine)
    artist = await _artist(owner_engine, "Rose Tattoo")

    one, two = await asyncio.gather(
        _post(client, header, "artist", artist), _post(client, header, "artist", artist)
    )

    assert {one.status_code, two.status_code} <= {200, 202}, (one.text, two.text)
    assert one.json()["mix"]["id"] == two.json()["mix"]["id"]
    assert len(await _radios_of(owner_engine, user)) == 1


async def _seed_radios(owner_engine: AsyncEngine, user: uuid.UUID, count: int) -> None:  # noqa: F811
    for index in range(count):
        await _run(
            owner_engine,
            "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, "
            "next_due_at, title, seed_kind, seed_key, seed_name, origin, display_order, entry_kind, "
            "last_requested_at) VALUES (:id, :u, 'radio', 0, 1, now(), false, now(), :t, 'artist', :k, :t, "
            "'on_demand', 0, 'artist', now() - make_interval(hours => :h))",
            id=uuid.uuid4(), u=user, t=f"Sembrada {index} Radio", k=f"sembrada {index}", h=index + 1,
        )


async def test_rsa3_dos_post_concurrentes_con_nueve_radios_dejan_diez_no_once(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine)
    await _seed_radios(owner_engine, user, 9)
    first = await _artist(owner_engine, "Primero")
    second = await _artist(owner_engine, "Segundo")

    one, two = await asyncio.gather(_post(client, header, "artist", first), _post(client, header, "artist", second))

    assert {one.status_code, two.status_code} == {202}, (one.text, two.text)
    assert len(await _radios_of(owner_engine, user)) == 10


async def test_as2_la_radio_espera_al_cerrojo_de_la_cuenta_y_no_la_lee_sin_el(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine)
    artist = await _artist(owner_engine, "Rose Tattoo")

    # Hace de borrado de la cuenta: toma `app_user FOR UPDATE`. La auditoría impide borrar la fila de verdad.
    async with owner_engine.connect() as deletion:
        transaction = await deletion.begin()
        await deletion.execute(text("SELECT 1 FROM app_user WHERE id = :u FOR UPDATE"), {"u": user})
        request = asyncio.create_task(_post(client, header, "artist", artist))
        await asyncio.sleep(0.7)
        assert not request.done(), "la radio debe esperar al cerrojo de la cuenta, no leerla sin él"
        assert await _radios_of(owner_engine, user) == []
        await transaction.commit()
    response = await _bounded(request)

    assert response.status_code == 202, response.text
    assert len(await _radios_of(owner_engine, user)) == 1


async def test_caso7_la_oncena_desaloja_la_mas_antigua_con_sus_items(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine)
    track = await _track(owner_engine, await _artist(owner_engine, "Relleno"), "x")
    ids = []
    for index in range(10):
        mix_id = uuid.uuid4()
        ids.append(mix_id)
        await _run(
            owner_engine,
            "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, "
            "next_due_at, title, seed_kind, seed_key, seed_name, origin, display_order, entry_kind, "
            "last_requested_at) VALUES (:id, :u, 'radio', 0, 1, now(), false, now(), :t, 'artist', :k, :t, "
            "'on_demand', 0, 'artist', now() - make_interval(hours => :h))",
            id=mix_id, u=user, t=f"Sembrada {index} Radio", k=f"sembrada {index}", h=index + 1,
        )
        await _run(
            owner_engine,
            "INSERT INTO mix_item (mix_id, generation, position, track_id) VALUES (:m, 1, 0, :t)",
            m=mix_id, t=track,
        )
    oldest = ids[9]
    artist = await _artist(owner_engine, "Nuevo Artista")

    response = await _post(client, header, "artist", artist)

    assert response.status_code == 202, response.text
    remaining = {row.id for row in await _radios_of(owner_engine, user)}
    assert len(remaining) == 10 and oldest not in remaining
    assert uuid.UUID(response.json()["mix"]["id"]) in remaining
    assert await _run(owner_engine, "SELECT 1 FROM mix_item WHERE mix_id = :m", m=oldest) == []


async def test_caso8_sin_lastfm_la_radio_se_crea_igual(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    await _state(owner_engine, user, "none")
    assert await _run(owner_engine, "SELECT 1 FROM lastfm_link WHERE user_id = :u", u=user) == []
    artist = await _artist(owner_engine, "Rose Tattoo")

    response = await _post(client, header, "artist", artist)

    assert response.status_code == 202, response.text
    assert len(await _radios_of(owner_engine, user)) == 1
    assert (await _demand(owner_engine, user)).demand == "filling"


async def test_caso9_entidad_inexistente_es_404(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine)

    for kind in ("artist", "track", "album"):
        assert (await _post(client, header, kind, uuid.uuid4())).status_code == 404
    assert await _radios_of(owner_engine, user) == []


async def test_caso10_aislamiento_entre_usuarios(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header_a, user_a = await _linked_user(client, test_db_env, owner_engine)
    header_b, user_b = await _linked_user(client, test_db_env, owner_engine)
    artist = await _artist(owner_engine, "Rose Tattoo")
    radio_a = (await _post(client, header_a, "artist", artist)).json()["mix"]["id"]
    row_a = (await _radios_of(owner_engine, user_a))[0]

    assert (await _get(client, header_b, f"{_MIXES}/{radio_a}")).status_code == 404
    response_b = await _post(client, header_b, "artist", artist)

    assert response_b.status_code == 202 and response_b.json()["mix"]["id"] != radio_a
    after_a = await _radios_of(owner_engine, user_a)
    assert len(after_a) == 1 and tuple(after_a[0]) == tuple(row_a)
    assert len(await _radios_of(owner_engine, user_b)) == 1


_DAILY_MAX_ENV = "MELORA_RADIO_ON_DEMAND_DAILY_MAX"


async def test_d3251_la_tercera_radio_nueva_del_dia_da_429_propio_y_no_crea_fila(
    make_client, test_db_env, owner_engine, monkeypatch  # noqa: F811
) -> None:
    monkeypatch.setenv(_DAILY_MAX_ENV, "2")
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine)
    first = await _artist(owner_engine, "Rose Tattoo")
    second = await _artist(owner_engine, "Airbourne")
    third = await _artist(owner_engine, "Krokus")
    assert (await _post(client, header, "artist", first)).status_code == 202
    assert (await _post(client, header, "artist", second)).status_code == 202

    response = await _post(client, header, "artist", third)

    assert response.status_code == 429, response.text
    assert response.json()["code"] == "rate_limit.radio_daily"
    assert "Retry-After" not in response.headers
    assert len(await _radios_of(owner_engine, user)) == 2


async def test_d3251_volver_a_pedir_una_existente_no_cuenta_ni_se_bloquea_en_el_tope(
    make_client, test_db_env, owner_engine, monkeypatch  # noqa: F811
) -> None:
    monkeypatch.setenv(_DAILY_MAX_ENV, "2")
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine)
    first = await _artist(owner_engine, "Rose Tattoo")
    second = await _artist(owner_engine, "Airbourne")
    created = (await _post(client, header, "artist", first)).json()["mix"]["id"]
    await _post(client, header, "artist", second)
    # Una de las dos, vieja: su reintento regenera sobre la misma fila (202) y tampoco cuenta.
    await _run(owner_engine, "UPDATE mix SET next_due_at = now() - interval '1 hour' WHERE id = :i", i=created)

    stale_again = await _post(client, header, "artist", first)
    fresh_again = await _post(client, header, "artist", second)

    assert stale_again.status_code == 202 and stale_again.json()["mix"]["id"] == created
    assert fresh_again.status_code in (200, 202), fresh_again.text
    assert len(await _radios_of(owner_engine, user)) == 2


async def test_d3251_el_tope_es_por_usuario(
    make_client, test_db_env, owner_engine, monkeypatch  # noqa: F811
) -> None:
    monkeypatch.setenv(_DAILY_MAX_ENV, "1")
    client = make_client()
    header_a, _ = await _linked_user(client, test_db_env, owner_engine)
    header_b, user_b = await _linked_user(client, test_db_env, owner_engine)
    first = await _artist(owner_engine, "Rose Tattoo")
    second = await _artist(owner_engine, "Airbourne")
    assert (await _post(client, header_a, "artist", first)).status_code == 202
    assert (await _post(client, header_a, "artist", second)).status_code == 429

    assert (await _post(client, header_b, "artist", second)).status_code == 202
    assert len(await _radios_of(owner_engine, user_b)) == 1


async def test_d3251_desalojar_no_devuelve_cupo(
    make_client, test_db_env, owner_engine, app_engine  # noqa: F811
) -> None:
    from melora.personalization.radio_request import RadioStatus, request_radio

    client = make_client()
    _, user = await _linked_user(client, test_db_env, owner_engine)
    ids = [await _artist(owner_engine, f"Banda {n}") for n in range(3)]
    statuses = []
    for artist in ids:
        # Tope de 1 radio guardada: cada creación desaloja la anterior, así que filas `mix` hay siempre una.
        async with app_engine.begin() as connection:
            outcome = await request_radio(
                connection, user, RadioEntryKind.ARTIST, artist, datetime.now(timezone.utc),
                session_id=None, max_per_user=1, daily_max=2,
            )
        statuses.append(outcome.status)

    assert statuses == [RadioStatus.CREATED, RadioStatus.CREATED, RadioStatus.DAILY_CAP_REACHED]
    assert len(await _radios_of(owner_engine, user)) == 1


async def test_caso11_vinculado_sin_fila_de_estado_da_202_sin_excepcion(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user = await _linked_user(client, test_db_env, owner_engine, demand=None)
    artist = await _artist(owner_engine, "Rose Tattoo")

    response = await _post(client, header, "artist", artist)

    assert response.status_code == 202, response.text
    assert len(await _radios_of(owner_engine, user)) == 1
    assert await _run(owner_engine, "SELECT 1 FROM mix_generation_state WHERE user_id = :u", u=user) == []
