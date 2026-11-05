"""Cable de los mixes de M23c (S7, `m23c-mixes.md` §5). NO ejecutada por el agente: la pasa el orquestador."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.test_artwork_ingest import app_engine, owner_engine, server  # noqa: F401
from tests.integration.test_artwork_route import _clean_catalog, make_client  # noqa: F401
from tests.integration.test_media_audio_endpoint import _cuenta_y_sesion
from tests.integration.test_mixes_routes import _by_id, _get, _MIXES, _mix, _plain_track


async def _seed_mix(
    owner_engine: AsyncEngine,  # noqa: F811
    user_id: uuid.UUID,
    kind: str,
    *,
    seed_kind: str | None,
    seed_name: str | None,
    title: str | None,
    origin: str = "system",
    display_order: int = 0,
    generation: int = 1,
    is_filling: bool = False,
) -> uuid.UUID:
    mix_id = uuid.uuid4()
    on_demand = origin == "on_demand"
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, "
                "next_due_at, title, seed_kind, seed_key, seed_name, origin, display_order, "
                "entry_kind, last_requested_at) "
                # El Daily exige un slot 1..6 (ck_mix_slot_matches_kind); el resto, 0.
                "VALUES (:id, :u, :k, CASE WHEN :k = 'daily' THEN 1 ELSE 0 END, :g, now(), :f, now(), :title, :sk, :key, :sn, :o, :d, "
                ":ek, CASE WHEN :od THEN now() END)"
            ),
            {
                "id": mix_id, "u": user_id, "k": kind, "g": generation, "f": is_filling,
                "title": title, "sk": seed_kind, "key": None if seed_name is None else seed_name.lower(),
                "sn": seed_name, "o": origin, "d": display_order,
                "ek": "artist" if on_demand else None, "od": on_demand,
            },
        )
    return mix_id


async def test_forma_de_cada_tipo_orden_por_familia_y_display_order(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    radio = await _seed_mix(owner_engine, user, "radio", seed_kind="artist", seed_name="Rose Tattoo", title="Rose Tattoo Radio")
    genre = await _seed_mix(owner_engine, user, "genre", seed_kind="tag", seed_name="Power Metal", title="Power Metal Mix")
    artist_b = await _seed_mix(owner_engine, user, "artist", seed_kind="artist", seed_name="Airbourne", title="Airbourne Mix", display_order=1)
    artist_a = await _seed_mix(owner_engine, user, "artist", seed_kind="artist", seed_name="AC/DC", title="AC/DC Mix", display_order=0, is_filling=True)
    daily = await _seed_mix(owner_engine, user, "daily", seed_kind=None, seed_name=None, title=None)

    mixes = (await _get(client, header, _MIXES)).json()["mixes"]

    assert [m["id"] for m in mixes] == [str(i) for i in (daily, artist_a, artist_b, genre, radio)]
    by_id = {m["id"]: m for m in mixes}
    assert by_id[str(artist_a)]["seed"] == {"kind": "artist", "name": "AC/DC"}
    assert by_id[str(artist_a)]["title"] == "AC/DC Mix"
    assert by_id[str(artist_a)]["is_filling"] is True
    assert by_id[str(genre)]["seed"] == {"kind": "tag", "name": "Power Metal"}
    assert by_id[str(daily)]["title"] is None and by_id[str(daily)]["seed"] is None
    assert all(m["origin"] == "system" for m in mixes)


async def test_una_radio_on_demand_no_sale_en_la_lista_pero_si_en_el_detalle_con_generation(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    track = await _plain_track(owner_engine)
    on_demand = await _seed_mix(
        owner_engine, user, "radio", seed_kind="artist", seed_name="Rose Tattoo",
        title="Rose Tattoo Radio", origin="on_demand", generation=4,
    )
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO mix_item (mix_id, generation, position, track_id) VALUES (:m, 4, 0, :t)"),
            {"m": on_demand, "t": track},
        )

    assert str(on_demand) not in await _by_id(client, header)
    detail = await _get(client, header, f"{_MIXES}/{on_demand}")

    assert detail.status_code == 200
    body = detail.json()
    assert body["origin"] == "on_demand"
    assert body["generation"] == 4
    assert body["title"] == "Rose Tattoo Radio"
    assert body["seed"] == {"kind": "artist", "name": "Rose Tattoo"}


async def test_el_detalle_de_un_mix_antiguo_trae_generation_y_title_nulo(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, user, _ = await _cuenta_y_sesion(client, test_db_env)
    track = await _plain_track(owner_engine)
    mix = await _mix(owner_engine, user, "discovery", 0, {2: [track]}, 2)

    body = (await _get(client, header, f"{_MIXES}/{mix}")).json()

    assert body["generation"] == 2
    assert body["title"] is None and body["seed"] is None and body["origin"] == "system"
