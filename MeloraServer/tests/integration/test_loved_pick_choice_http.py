"""M22b I-S7c (D-319): elegir un pick de loved por HTTP da el like al instante, sin turno del runner.

`create_app` real con la ruta `POST /api/v1/resolutions/{id}/choice`. Sólo se sustituyen los bordes de red
(la materialización de la pista) con los dobles de `test_playlist_import_choice_smoke`. Los ítems, señales
y expedientes se siembran directamente con el propietario.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import text

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.lastfm.loved_sync_notify import LOVED_SYNC_CHANNEL
from melora.platform.config import Settings
from melora.realtime.listener import connect_with_app_role
from tests.integration.test_history_routes import World
from tests.integration.test_playlist_import_choice_smoke import _Doubles, doubles  # noqa: F401 - fixture
from tests.integration.test_playlist_import_runner_smoke import _SongProvider
from tests.support.subject_digest import TEST_KEYRING

PASSWORD = "correcaminos-azul-42"
VIDEO_ID = "elegidoAAAA"
ARTIST_KEY = "artista"
LOVED_AT = datetime(2024, 3, 5, 12, 0, tzinfo=timezone.utc)
TIMEOUT = 5.0


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


class Harness:
    def __init__(self, client: httpx.AsyncClient, settings: Settings, world: World) -> None:
        self.client = client
        self.settings = settings
        self.world = world

    async def login(self, *, linked: bool = True) -> tuple[uuid.UUID, dict[str, str]]:
        name = f"pc-{uuid.uuid4().hex[:10]}"
        user_id = await create_user(
            self.settings,
            NewUser(username=name, email=f"{name}@example.test", password=PASSWORD, role=Role.LISTENER),
            TEST_KEYRING,
        )
        self.world.user_ids.append(user_id)
        response = await self.client.post(
            "/api/v1/auth/login", json={"username": name, "password": PASSWORD, "remember_device": False}
        )
        assert response.status_code == 200, response.text
        if linked:
            await self.execute(
                "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                "session_key_ciphertext, session_key_key_version, status) "
                "VALUES (:u, :n, :k, :c, 1, 'linked')",
                u=user_id, n=f"Pc{name}", k=f"pc{name}", c=b"\x01sk",
            )
            await self.execute("INSERT INTO lastfm_loved_sync (user_id) VALUES (:u)", u=user_id)
        return user_id, {"Authorization": f"Bearer {response.json()['access_token']}"}

    async def execute(self, sql: str, **params) -> None:
        async with self.world.engine.begin() as connection:
            await connection.execute(text(sql), params)

    async def rows(self, sql: str, **params) -> list[dict]:
        async with self.world.engine.connect() as connection:
            return [dict(row) for row in (await connection.execute(text(sql), params)).mappings()]

    async def case(self, user_id: uuid.UUID, kind: str) -> uuid.UUID:
        """Un expediente sin pista en `needs_choice`, con un único candidato (`VIDEO_ID`)."""
        case_id = uuid.uuid4()
        await self.execute(
            "INSERT INTO match_resolution (id, target_title, target_artists, source_reference, request_kind, "
            "requested_by_user_id, state, track_id) "
            "VALUES (:id, 'song', '[]'::jsonb, :s, :k, :u, 'needs_choice', NULL)",
            id=case_id, s=f"test:pickchoice:{case_id}", k=kind, u=user_id,
        )
        await self.execute(
            "INSERT INTO match_candidate (id, resolution_id, video_id, title, artists, stage, score) "
            "VALUES (:id, :r, :v, 't', '[]'::jsonb, 'search', 90)",
            id=uuid.uuid4(), r=case_id, v=VIDEO_ID,
        )
        return case_id

    async def pick_item(self, user_id: uuid.UUID, title: str, case_id: uuid.UUID) -> None:
        await self.execute(
            "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, artist_name, "
            "title, event_at, seen_pass, normalizer_version) "
            "VALUES (:u, 'loved', '', :a, :t, 'Artista', :t, :at, 0, 1)",
            u=user_id, a=ARTIST_KEY, t=title, at=LOVED_AT,
        )
        await self.execute(
            "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, "
            "normalizer_version, resolution_class, resolution_state, resolution_id, loved_at) "
            "VALUES (:u, :a, :t, 'Artista', :t, 1, 'loved_bulk', 'needs_pick', :r, :at)",
            u=user_id, a=ARTIST_KEY, t=title, r=case_id, at=LOVED_AT,
        )

    async def item(self, user_id: uuid.UUID, title: str) -> dict:
        return (
            await self.rows(
                "SELECT * FROM lastfm_loved_item WHERE user_id = :u AND title_key = :t", u=user_id, t=title
            )
        )[0]

    def choose(self, header, case_id, video_id: str | None):
        return self.client.post(
            f"/api/v1/resolutions/{case_id}/choice", json={"video_id": video_id}, headers=header
        )


@pytest.fixture
async def h(test_db_env: Settings, doubles: _Doubles):  # noqa: F811
    app = create_app(catalog_provider_factory=lambda: _SongProvider())
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
    world = World(test_db_env)
    harness = Harness(client, test_db_env, world)
    yield harness
    await client.aclose()
    users = {"u": world.user_ids}
    async with world.engine.begin() as connection:
        for sql in (
            "DELETE FROM lastfm_loved_item WHERE user_id = ANY(:u)",
            "DELETE FROM personalization_signal WHERE user_id = ANY(:u)",
            "DELETE FROM lastfm_love_sent WHERE user_id = ANY(:u)",
            "DELETE FROM lastfm_love_queue WHERE user_id = ANY(:u)",
            "DELETE FROM track_like WHERE user_id = ANY(:u)",
            "DELETE FROM lastfm_loved_sync WHERE user_id = ANY(:u)",
            "DELETE FROM lastfm_link WHERE user_id = ANY(:u)",
            "DELETE FROM match_candidate WHERE resolution_id IN "
            "(SELECT id FROM match_resolution WHERE source_reference LIKE 'test:pickchoice:%')",
            "DELETE FROM match_resolution WHERE source_reference LIKE 'test:pickchoice:%'",
        ):
            await connection.execute(text(sql), users)
    await world.cleanup()


# 1. Elegir -------------------------------------------------------------------------------------------


async def test_elegir_un_pick_de_loved_da_el_like_al_instante_sin_turno_del_runner(
    h: Harness, doubles: _Doubles  # noqa: F811
) -> None:
    user, header = await h.login()
    doubles.track_id = await h.world.track()
    case_id = await h.case(user, "loved_sync")
    await h.pick_item(user, "song", case_id)

    response = await h.choose(header, case_id, VIDEO_ID)

    assert response.status_code == 200, response.text
    row = await h.item(user, "song")
    assert row["resolution_state"] == "resolved"
    assert row["like_outcome"] == "imported"
    assert row["track_id"] == doubles.track_id
    likes = await h.rows("SELECT track_id, liked_at FROM track_like WHERE user_id = :u", u=user)
    assert [like["track_id"] for like in likes] == [doubles.track_id]
    assert likes[0]["liked_at"] == LOVED_AT
    sent = await h.rows("SELECT track_id FROM lastfm_love_sent WHERE user_id = :u", u=user)
    assert [s["track_id"] for s in sent] == [doubles.track_id]
    assert await h.rows("SELECT 1 FROM lastfm_love_queue WHERE user_id = :u", u=user) == []


# 2. Descartar ----------------------------------------------------------------------------------------


async def test_descartar_un_pick_de_loved_lo_deja_no_match_al_instante(h: Harness) -> None:
    user, header = await h.login()
    case_id = await h.case(user, "loved_sync")
    await h.pick_item(user, "song", case_id)

    response = await h.choose(header, case_id, None)

    assert response.status_code == 200, response.text
    row = await h.item(user, "song")
    assert row["resolution_state"] == "no_match"
    assert row["like_outcome"] is None
    assert await h.rows("SELECT 1 FROM track_like WHERE user_id = :u", u=user) == []


# 3. Expediente que no es de loved --------------------------------------------------------------------


async def test_elegir_en_un_expediente_de_importacion_no_toca_ningun_item_de_loved(
    h: Harness, doubles: _Doubles  # noqa: F811
) -> None:
    user, header = await h.login()
    doubles.track_id = await h.world.track()
    loved_case = await h.case(user, "loved_sync")
    await h.pick_item(user, "song", loved_case)
    import_case = await h.case(user, "import")

    response = await h.choose(header, import_case, VIDEO_ID)

    assert response.status_code == 200, response.text
    state = await h.rows("SELECT state FROM match_resolution WHERE id = :i", i=import_case)
    assert state == [{"state": "resolved_manual"}]
    row = await h.item(user, "song")
    assert row["resolution_state"] == "needs_pick"
    assert row["like_outcome"] is None
    assert await h.rows("SELECT 1 FROM track_like WHERE user_id = :u", u=user) == []


# 3b. Aislamiento entre usuarios (A50) ----------------------------------------------------------------


@pytest.mark.parametrize("video_id", [VIDEO_ID, None], ids=["elegir", "descartar"])
async def test_otro_usuario_no_puede_elegir_ni_descartar_el_pick_de_loved_de_a(
    h: Harness, doubles: _Doubles, test_db_env: Settings, video_id: str | None  # noqa: F811
) -> None:
    user_a, _ = await h.login()
    _, header_b = await h.login()
    doubles.track_id = await h.world.track()
    case_id = await h.case(user_a, "loved_sync")
    await h.pick_item(user_a, "song", case_id)
    item_before = await h.item(user_a, "song")
    payloads: list[str] = []
    listener = await connect_with_app_role(test_db_env)
    try:
        await listener.add_listener(LOVED_SYNC_CHANNEL, lambda _c, _pid, _ch, payload: payloads.append(payload))

        response = await h.choose(header_b, case_id, video_id)

        # Margen para que un aviso emitido por error llegara antes de afirmar que no hay ninguno.
        await asyncio.sleep(0.5)
    finally:
        await listener.close()

    assert response.status_code == 404, response.text
    assert await h.item(user_a, "song") == item_before
    assert item_before["resolution_state"] == "needs_pick"
    state = await h.rows("SELECT state, track_id FROM match_resolution WHERE id = :i", i=case_id)
    assert state == [{"state": "needs_choice", "track_id": None}]
    assert await h.rows("SELECT 1 FROM track_like WHERE user_id = :u", u=user_a) == []
    assert payloads == []


# 4. Aviso --------------------------------------------------------------------------------------------


async def test_elegir_un_pick_de_loved_avisa_por_melora_loved_sync(
    h: Harness, doubles: _Doubles, test_db_env: Settings  # noqa: F811
) -> None:
    user, header = await h.login()
    doubles.track_id = await h.world.track()
    case_id = await h.case(user, "loved_sync")
    await h.pick_item(user, "song", case_id)
    payloads: list[str] = []
    listener = await connect_with_app_role(test_db_env)
    try:
        await listener.add_listener(LOVED_SYNC_CHANNEL, lambda _c, _pid, _ch, payload: payloads.append(payload))

        assert (await h.choose(header, case_id, VIDEO_ID)).status_code == 200

        async with asyncio.timeout(TIMEOUT):
            while not payloads:
                await asyncio.sleep(0.02)
    finally:
        await listener.close()
    assert {json.loads(payload)["user_id"] for payload in payloads} == {str(user)}
