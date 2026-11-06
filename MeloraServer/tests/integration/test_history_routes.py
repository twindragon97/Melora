"""`GET /api/v1/me/history` y `GET /api/v1/me/recently-played` (M8 S4/S5, T2) contra PostgreSQL real.

Las escuchas se siembran con el rol propietario para fijar `id` y `started_at`
(el desempate y la ventana dependen de ellos); el rol `app` no puede borrar
escuchas, asi que la limpieza tambien es del propietario.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING
from tests.integration.seed_playback import insertar_asset, enlazar, insertar_pista, motor_propietario

_PASSWORD = "correcaminos-azul-42"
_HISTORY = "/api/v1/me/history"
_RECENT = "/api/v1/me/recently-played"
_PREFIX = "history-t2-"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


class World:
    """Sembrado de una prueba: lo creado se borra al terminar."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.engine = motor_propietario(settings)
        self.user_ids: list[uuid.UUID] = []
        self.track_ids: list[uuid.UUID] = []
        self.album_ids: list[uuid.UUID] = []
        self.artist_ids: list[uuid.UUID] = []

    async def track(self) -> uuid.UUID:
        async with self.engine.begin() as connection:
            track = await insertar_pista(connection)
            artist = (
                await connection.execute(
                    text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": track}
                )
            ).scalar_one()
        self.track_ids.append(track)
        self.artist_ids.append(artist)
        return track

    async def album(self, *track_ids: uuid.UUID) -> uuid.UUID:
        album_id = uuid.uuid4()
        async with self.engine.begin() as connection:
            artist = (
                await connection.execute(
                    text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": track_ids[0]}
                )
            ).scalar_one()
            await connection.execute(
                text(
                    "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
                    "release_date, release_type, edition, total_tracks, normalizer_version, "
                    "created_at) VALUES (:id, 'Album', 'album', :a, NULL, 'album', 'standard', "
                    "NULL, 1, now())"
                ),
                {"id": album_id, "a": artist},
            )
            for number, track in enumerate(track_ids, start=1):
                await connection.execute(
                    text(
                        "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
                        "VALUES (:al, :t, 1, :n)"
                    ),
                    {"al": album_id, "t": track, "n": number},
                )
        self.album_ids.append(album_id)
        return album_id

    async def listen(
        self,
        user_id: uuid.UUID,
        track_id: uuid.UUID,
        started_at: datetime,
        *,
        listen_id: uuid.UUID | None = None,
        album_id: uuid.UUID | None = None,
        artist_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        listen_id = listen_id or uuid.uuid4()
        kind = "album" if album_id else "artist" if artist_id else "search"
        async with self.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO listen (id, user_id, client_listen_id, track_id, started_at, "
                    "played_ms, duration_ms, context_kind, context_album_id, "
                    "context_artist_id, context_genre) VALUES (:id, :u, :c, :t, :s, "
                    "200000, 200000, :k, :al, :ar, NULL)"
                ),
                {
                    "id": listen_id,
                    "u": user_id,
                    "c": uuid.uuid4(),
                    "t": track_id,
                    "s": started_at,
                    "k": kind,
                    "al": album_id,
                    "ar": artist_id,
                },
            )
        return listen_id

    async def job_downloading(self, track_id: uuid.UUID, user_id: uuid.UUID) -> None:
        async with self.engine.begin() as connection:
            variant_key = (
                await connection.execute(
                    text("SELECT variant_key FROM track WHERE id = :t"), {"t": track_id}
                )
            ).scalar_one()
            asset = await insertar_asset(connection, state="downloading")
            await enlazar(
                connection, track_id, asset, is_primary=True, bound_at=datetime.now(timezone.utc)
            )
            job_id = uuid.uuid4()
            await connection.execute(
                text(
                    "INSERT INTO acquisition_job (id, track_id, variant_key, state, created_at, "
                    "first_eligible_at, terminal_at, resulting_asset_id) "
                    "VALUES (:id, :t, :v, 'downloading', now(), now(), NULL, NULL)"
                ),
                {"id": job_id, "t": track_id, "v": variant_key},
            )
            await connection.execute(
                text(
                    "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
                    "VALUES (:id, :j, :u, 'explicit_download', 'active')"
                ),
                {"id": uuid.uuid4(), "j": job_id, "u": user_id},
            )

    async def like(self, user_id: uuid.UUID, track_id: uuid.UUID) -> None:
        async with self.engine.begin() as connection:
            await connection.execute(
                text("INSERT INTO track_like (user_id, track_id) VALUES (:u, :t)"),
                {"u": user_id, "t": track_id},
            )

    async def delete_album(self, album_id: uuid.UUID) -> None:
        async with self.engine.begin() as connection:
            await connection.execute(text("DELETE FROM album_track WHERE album_id = :a"), {"a": album_id})
            await connection.execute(text("DELETE FROM album WHERE id = :a"), {"a": album_id})

    async def cleanup(self) -> None:
        async with self.engine.begin() as connection:
            await _purge(connection, self)
        await self.engine.dispose()


async def _purge(connection: AsyncConnection, world: World) -> None:
    params = {"u": world.user_ids, "t": world.track_ids, "al": world.album_ids, "ar": world.artist_ids}
    assets = [
        row[0]
        for row in await connection.execute(
            text("SELECT asset_id FROM track_asset WHERE track_id = ANY(:t)"), params
        )
    ]
    statements = [
        "DELETE FROM listen WHERE user_id = ANY(:u) OR track_id = ANY(:t)",
        "DELETE FROM track_like WHERE track_id = ANY(:t)",
        "DELETE FROM job_requester WHERE job_id IN "
        "(SELECT id FROM acquisition_job WHERE track_id = ANY(:t))",
        "DELETE FROM acquisition_job WHERE track_id = ANY(:t)",
        "DELETE FROM track_asset WHERE track_id = ANY(:t)",
        "DELETE FROM album_track WHERE album_id = ANY(:al) OR track_id = ANY(:t)",
        "DELETE FROM album WHERE id = ANY(:al)",
        "DELETE FROM track WHERE id = ANY(:t)",
        "DELETE FROM artist WHERE id = ANY(:ar)",
    ]
    for statement in statements:
        await connection.execute(text(statement), params)
    await connection.execute(text("DELETE FROM audio_asset WHERE id = ANY(:a)"), {"a": assets})


@pytest.fixture
async def world(test_db_env: Settings):
    seeded = World(test_db_env)
    yield seeded
    await seeded.cleanup()


def _client() -> httpx.AsyncClient:
    app = create_app(catalog_provider_factory=lambda: None)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def _login(world: World, client: httpx.AsyncClient):
    nombre = f"{_PREFIX}{uuid.uuid4().hex[:10]}"
    user_id = await create_user(
        world.settings,
        NewUser(
            username=nombre, email=f"{nombre}@example.test", password=_PASSWORD, role=Role.LISTENER
        ),
        TEST_KEYRING,
    )
    world.user_ids.append(user_id)
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": nombre, "password": _PASSWORD, "remember_device": False},
    )
    assert response.status_code == 200
    return user_id, {"Authorization": f"Bearer {response.json()['access_token']}"}


def _ago(**kwargs: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(**kwargs)


async def test_aislamiento_entre_usuarios(world: World) -> None:
    track = await world.track()
    album = await world.album(track)
    async with _client() as client:
        a_id, a = await _login(world, client)
        b_id, b = await _login(world, client)
        a_listen = await world.listen(a_id, track, _ago(minutes=5), album_id=album)
        history_b = await client.get(_HISTORY, headers=b)
        recent_b = await client.get(_RECENT, headers=b)
        history_a = await client.get(_HISTORY, headers=a)
        recent_a = await client.get(_RECENT, headers=a)
    assert history_b.status_code == 200 and history_b.json() == {
        "version": 0,
        "items": [],
        "next_cursor": None,
    }
    assert recent_b.json() == {"items": []}
    assert [i["listen_id"] for i in history_a.json()["items"]] == [str(a_listen)]
    assert [i["album"]["id"] for i in recent_a.json()["items"]] == [str(album)]


async def test_ventana_de_30_dias(world: World) -> None:
    track = await world.track()
    async with _client() as client:
        user_id, headers = await _login(world, client)
        fuera = await world.listen(user_id, track, _ago(days=30, minutes=1))
        dentro = await world.listen(user_id, track, _ago(days=29, hours=23))
        response = await client.get(_HISTORY, headers=headers)
    ids = [i["listen_id"] for i in response.json()["items"]]
    assert ids == [str(dentro)]
    assert str(fuera) not in ids


async def test_paginacion_sin_solapes_ni_huecos_con_inserciones_entre_paginas(world: World) -> None:
    track = await world.track()
    async with _client() as client:
        user_id, headers = await _login(world, client)
        sembradas = [
            await world.listen(user_id, track, _ago(hours=10, minutes=n)) for n in range(7)
        ]  # la 0 es la mas reciente
        first = (await client.get(_HISTORY, params={"limit": 3}, headers=headers)).json()
        nueva = await world.listen(user_id, track, _ago(minutes=1))  # mas reciente que el cursor
        vieja = await world.listen(user_id, track, _ago(hours=11))  # mas antigua que todo
        second = (
            await client.get(
                _HISTORY, params={"limit": 3, "cursor": first["next_cursor"]}, headers=headers
            )
        ).json()
        third = (
            await client.get(
                _HISTORY, params={"limit": 3, "cursor": second["next_cursor"]}, headers=headers
            )
        ).json()
    pages = [[i["listen_id"] for i in p["items"]] for p in (first, second, third)]
    assert pages[0] == [str(x) for x in sembradas[:3]]
    assert pages[1] == [str(x) for x in sembradas[3:6]]
    assert pages[2] == [str(sembradas[6]), str(vieja)]
    assert str(nueva) not in sum(pages, [])
    assert third["next_cursor"] is None
    flat = sum(pages, [])
    assert len(flat) == len(set(flat))


async def test_mismo_started_at_se_desempata_por_id_de_forma_estable(world: World) -> None:
    track = await world.track()
    same = _ago(hours=1)
    ids = [uuid.UUID(int=n) for n in (1, 2, 3)]
    async with _client() as client:
        user_id, headers = await _login(world, client)
        for listen_id in ids:
            await world.listen(user_id, track, same, listen_id=listen_id)
        paginas = []
        cursor = None
        while True:
            params = {"limit": 1} | ({"cursor": cursor} if cursor else {})
            body = (await client.get(_HISTORY, params=params, headers=headers)).json()
            paginas.extend(i["listen_id"] for i in body["items"])
            cursor = body["next_cursor"]
            if cursor is None:
                break
    assert paginas == [str(x) for x in reversed(ids)]


async def test_la_fila_trae_la_disponibilidad_del_propio_usuario(world: World) -> None:
    track = await world.track()
    async with _client() as client:
        a_id, a = await _login(world, client)
        b_id, b = await _login(world, client)
        await world.job_downloading(track, b_id)
        await world.listen(a_id, track, _ago(minutes=3))
        await world.listen(b_id, track, _ago(minutes=3))
        row_a = (await client.get(_HISTORY, headers=a)).json()["items"][0]["row"]
        row_b = (await client.get(_HISTORY, headers=b)).json()["items"][0]["row"]
    assert row_b["availability"] == "downloading"
    assert row_a["availability"] == "not_available"


async def test_la_fila_trae_el_like_del_solicitante_y_no_el_de_otro(world: World) -> None:
    liked = await world.track()
    other = await world.track()
    async with _client() as client:
        a_id, a = await _login(world, client)
        b_id, b = await _login(world, client)
        await world.like(a_id, liked)
        for user_id in (a_id, b_id):
            await world.listen(user_id, liked, _ago(minutes=3))
            await world.listen(user_id, other, _ago(minutes=4))
        rows_a = [i["row"] for i in (await client.get(_HISTORY, headers=a)).json()["items"]]
        rows_b = [i["row"] for i in (await client.get(_HISTORY, headers=b)).json()["items"]]
    states_a = {r["track"]["id"]: r["user_state"] for r in rows_a}
    states_b = {r["track"]["id"]: r["user_state"] for r in rows_b}
    assert states_a[str(liked)]["is_liked"] is True
    assert states_a[str(liked)]["in_library"] is True
    assert states_a[str(liked)]["added_at"].endswith("Z")
    assert states_a[str(other)] == {"is_liked": False, "in_library": False, "added_at": None}
    assert all(state["is_liked"] is False for state in states_b.values())


async def test_recently_played_search_cae_al_album_y_dedupe(world: World) -> None:
    track = await world.track()
    album = await world.album(track)
    async with _client() as client:
        user_id, headers = await _login(world, client)
        await world.listen(user_id, track, _ago(minutes=30))  # search -> album de la pista
        await world.listen(user_id, track, _ago(minutes=10), album_id=album)
        response = await client.get(_RECENT, headers=headers)
    items = response.json()["items"]
    assert [(i["kind"], i["album"]["id"]) for i in items] == [("album", str(album))]


async def test_recently_played_salta_un_album_borrado_entre_escuchas(world: World) -> None:
    kept_track = await world.track()
    gone_track = await world.track()
    kept = await world.album(kept_track)
    gone = await world.album(gone_track)
    async with _client() as client:
        user_id, headers = await _login(world, client)
        await world.listen(user_id, kept_track, _ago(minutes=20), album_id=kept)
        await world.listen(user_id, gone_track, _ago(minutes=10), album_id=gone)
        await world.delete_album(gone)
        recent = await client.get(_RECENT, headers=headers)
        history = await client.get(_HISTORY, headers=headers)
    assert recent.status_code == 200
    assert [i["album"]["id"] for i in recent.json()["items"]] == [str(kept)]
    assert history.status_code == 200
    assert len(history.json()["items"]) == 2
