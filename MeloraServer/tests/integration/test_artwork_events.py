"""M27 T3b: `artwork.changed` de punta a punta (spec m27 §1.10 y §2.5).

La escucha real (`LISTEN melora_artwork`), el hub, el registro de interés y el stream SSE real
(`GET /api/v1/events`) contra `melora_ci`. El único emisor es `notify_artwork_changed`, que es lo
que llama cada prueba tras cambiar la fila, igual que los pasos 1 y 2 del ingestor.

Lo que se fija es el **reparto**: sólo la sesión que anotó la carátula la recibe, con una URL
firmada para su usuario y su sesión; otro usuario, y otra sesión del mismo usuario, no.

Las cargas de fondo del ingestor (descargas, miniaturas, limpieza) se desactivan: tocarían filas
de la prueba y mandarían avisos que no son los que se están comprobando.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.data.migrate import apply_migrations
from melora.interfaces.http import app as app_module
from melora.interfaces.http.app import create_app
from melora.media.artwork_ingest import ArtworkFetcher, ArtworkThumbnailIngest
from melora.media.artwork_backfill import ArtworkBackfillStore, BackfillEntity
from melora.media.artwork_notify import ARTWORK_CHANNEL, notify_artwork_changed
from melora.media.artwork_virtual import VirtualArtworkKind, virtual_artwork_id
from melora.media.ticket import (
    ARTWORK_PROFILE,
    MediaResource,
    MediaTicketClaims,
    verify_media_ticket,
)
from melora.platform.config import Settings
from tests.integration.test_artwork_ingest import (  # noqa: F401  (fixtures y ayudas de T1)
    FakeImageServer,
    _artwork_row,
    _image_fetcher,
    _seed,
    app_engine,
    owner_engine,
    server,
)
from tests.integration.test_artwork_chain import _album, _album_items, _artist, _track
from tests.integration.test_catalog_own_download_state import (
    _TRUNCATE,
    _client,
    _owner_execute,
)
from tests.integration.test_events_stream import StreamingCall
from tests.integration.test_list_download_progress import _PREFIX, _account, _login
from tests.integration.test_media_audio_endpoint import _KEYRING, _TICKETS_PATH

pytestmark = pytest.mark.asyncio

TIMEOUT_SECONDS = 10.0
SILENCE_SECONDS = 1.5
_BLURHASH = "LEHV6nWB2yk8pyo0adR*.7kCMdnj"
_URL_PREFIX = "/api/v1/media/artwork/"


@pytest.fixture(autouse=True)
def _realtime_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sobrescribe la fixture del `conftest`: aquí la escucha real va activada."""
    monkeypatch.setenv("MELORA_REALTIME_ENABLED", "true")


@pytest.fixture(autouse=True)
async def _clean(owner_engine: AsyncEngine, test_db_env: Settings):  # noqa: F811
    async def clean() -> None:
        await _owner_execute(test_db_env, _TRUNCATE)
        await _owner_execute(test_db_env, "TRUNCATE audit_event")
        await _owner_execute(
            test_db_env, f"DELETE FROM app_user WHERE username LIKE '{_PREFIX}%'"
        )

    await apply_migrations()
    await clean()
    yield
    await clean()


@dataclass
class _Session:
    """Un login con su stream abierto. `session_id` sale de un ticket de su propia cabecera."""

    header: dict[str, str]
    user_id: uuid.UUID
    session_id: uuid.UUID
    call: StreamingCall


@dataclass
class _World:
    app: Any
    client: httpx.AsyncClient
    owner: AsyncEngine
    settings: Settings
    spare_id: uuid.UUID
    calls: list[StreamingCall] = field(default_factory=list)
    accounts: dict[uuid.UUID, Any] = field(default_factory=dict)

    async def login(self, label: str, *, same_user_as: _Session | None = None) -> _Session:
        """Entra (una sesión nueva por llamada) y abre su stream hasta la foto inicial."""
        if same_user_as is None:
            account, user_id = await _account(self.settings, label)
            self.accounts[user_id] = account
        else:
            user_id = same_user_as.user_id
            account = self.accounts[user_id]
        header = await _login(self.client, account)
        (element,) = await self.renew(header, self.spare_id)
        claims = _verified(element["url"], self.spare_id)
        call = StreamingCall(self.app, "/api/v1/events", header)
        self.calls.append(call)
        call.start()
        assert (await call.next_block())[0] == "hello"
        assert (await call.next_block())[0] == "downloads.snapshot"
        return _Session(header, user_id, claims.session_id, call)

    async def renew(self, header: dict[str, str], *artwork_ids: uuid.UUID) -> list[dict]:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            response = await self.client.post(
                _TICKETS_PATH,
                json={
                    "items": [{"kind": "artwork", "artwork_ids": [str(i) for i in artwork_ids]}]
                },
                headers=header,
            )
        assert response.status_code == 200, response.text
        return response.json()["artworks"]

    async def seed(self, name: str, **columns: Any) -> uuid.UUID:
        # `next_attempt_at` lejano: aunque algo reclame filas, estas no están a su alcance.
        return await _seed(
            self.owner,
            f"{name}-{uuid.uuid4().hex[:8]}",
            next_attempt_at=datetime(2999, 1, 1, tzinfo=timezone.utc),
            **columns,
        )

    async def change(
        self, artwork_id: uuid.UUID, *, notify: tuple[uuid.UUID, ...] = (), **columns: Any
    ) -> None:
        """Cambia la fila y avisa en la misma transacción, como hacen los pasos del ingestor."""
        assignments = ", ".join(f"{column} = :{column}" for column in columns)
        async with self.owner.begin() as connection:
            await connection.execute(
                text(f"UPDATE artwork SET {assignments} WHERE id = :id"),
                {"id": artwork_id, **columns},
            )
            await notify_artwork_changed(connection, [artwork_id, *notify])


@pytest.fixture
async def world(
    test_db_env: Settings,
    owner_engine: AsyncEngine,  # noqa: F811
    tmp_path: Path,
    server: FakeImageServer,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[_World]:
    monkeypatch.setattr(ArtworkFetcher, "start", lambda self: None)
    monkeypatch.setattr(ArtworkThumbnailIngest, "start", lambda self: None)
    monkeypatch.setattr(app_module, "_start_artwork_backfill", lambda app: None)
    monkeypatch.setattr(app_module, "_start_artwork_janitor", lambda app: None)
    monkeypatch.setattr(app_module, "ImageFetcher", lambda: _image_fetcher(server))
    (tmp_path / "artwork").mkdir(parents=True, exist_ok=True)
    app = create_app(settings=test_db_env, keyring=_KEYRING, media_root=tmp_path,
                      artwork_root=tmp_path / "artwork")

    listener = app.state.realtime.listener
    opened: list[Any] = []
    real_connect = listener._connect

    async def recording_connect() -> Any:
        connection = await real_connect()
        opened.append(connection)
        return connection

    listener._connect = recording_connect

    async def wait_until_listening() -> None:
        wanted = {"melora_downloads", "melora_progress", ARTWORK_CHANNEL}
        while not (opened and wanted <= set(opened[0]._listeners)):
            await asyncio.sleep(0.05)

    async with app.router.lifespan_context(app), _client(app) as client:
        await asyncio.wait_for(wait_until_listening(), TIMEOUT_SECONDS)
        spare_id = await _seed(
            owner_engine, "spare", state="available", blurhash=_BLURHASH
        )
        stack = _World(app, client, owner_engine, test_db_env, spare_id)
        try:
            yield stack
        finally:
            for call in stack.calls:
                await call.disconnect()
        await app.state.login_service.aclose()


def _verified(url: str, artwork_id: uuid.UUID) -> MediaTicketClaims:
    """Comprueba la forma de la URL y la firma del ticket; devuelve a quién pertenece."""
    parts = urlsplit(url)
    assert parts.path == f"{_URL_PREFIX}{artwork_id}/{{profile}}", url
    (ticket,) = parse_qs(parts.query)["ticket"]
    claims = verify_media_ticket(
        _KEYRING,
        ticket,
        expected_resource=MediaResource.ARTWORK,
        expected_resource_id=str(artwork_id),
        expected_profile=ARTWORK_PROFILE,
        now=datetime.now(timezone.utc),
    )
    assert isinstance(claims, MediaTicketClaims), claims
    return claims


async def _artwork_event(session: _Session) -> dict[str, Any]:
    """El siguiente `artwork.changed` del stream; falla si no llega a tiempo."""
    async with asyncio.timeout(TIMEOUT_SECONDS):
        while True:
            event, data = await session.call.next_block()
            if event == "artwork.changed":
                return data


async def _expect_no_artwork_event(session: _Session) -> None:
    """Durante la ventana de silencio no puede llegar ningún `artwork.changed`."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + SILENCE_SECONDS
    while (remaining := deadline - loop.time()) > 0:
        try:
            event, data = await asyncio.wait_for(session.call.next_block(), remaining)
        except asyncio.TimeoutError:
            return
        assert event != "artwork.changed", f"llegó un artwork.changed que no era suyo: {data}"


def _interest_count(stack: _World, session: _Session) -> int:
    return stack.app.state.realtime.artwork_interest.count(session.session_id)


# --- 1. llega a la sesión interesada, con su firma -------------------------------------------


async def test_the_interested_session_receives_the_change_signed_for_its_user_and_session(
    world: _World,
) -> None:
    session_a = await world.login("a")
    pending = await world.seed("x", state="pending")
    (element,) = await world.renew(session_a.header, pending)
    assert element["state"] == "pending"
    assert _interest_count(world, session_a) == 1

    await world.change(pending, state="available", blurhash=_BLURHASH)
    data = await _artwork_event(session_a)

    assert set(data) == {"items"}
    (item,) = data["items"]
    assert set(item) == {"artwork_id", "state", "blurhash", "url", "expires_at"}
    assert item["artwork_id"] == str(pending)
    assert item["state"] == "available"
    assert item["blurhash"] == _BLURHASH
    assert item["expires_at"].endswith("Z")
    claims = _verified(item["url"], pending)
    assert (claims.user_id, claims.session_id) == (session_a.user_id, session_a.session_id)


# --- 2. otro usuario no la recibe -------------------------------------------------------------


async def test_another_user_interested_in_a_different_artwork_does_not_receive_it(
    world: _World,
) -> None:
    session_a = await world.login("a")
    session_v = await world.login("v")
    x = await world.seed("x", state="pending")
    y = await world.seed("y", state="pending")
    await world.renew(session_a.header, x)
    await world.renew(session_v.header, y)

    await world.change(x, state="available", blurhash=_BLURHASH)

    (item,) = (await _artwork_event(session_a))["items"]
    assert item["artwork_id"] == str(x)
    await _expect_no_artwork_event(session_v)
    assert _interest_count(world, session_v) == 1  # su interés en Y sigue en pie

    # El de V sigue vivo y le llega lo suyo, no lo de A.
    await world.change(y, state="available", blurhash=_BLURHASH)
    (item_v,) = (await _artwork_event(session_v))["items"]
    assert item_v["artwork_id"] == str(y)
    claims = _verified(item_v["url"], y)
    assert (claims.user_id, claims.session_id) == (session_v.user_id, session_v.session_id)


# --- 3. otra sesión del mismo usuario tampoco -------------------------------------------------


async def test_a_second_session_of_the_same_user_that_did_not_ask_does_not_receive_it(
    world: _World,
) -> None:
    session_a = await world.login("u")
    # Misma cuenta, segundo login: otra sesión, otro stream.
    session_b = await world.login("u", same_user_as=session_a)
    assert session_b.user_id == session_a.user_id
    assert session_b.session_id != session_a.session_id
    x = await world.seed("x", state="pending")
    await world.renew(session_a.header, x)

    await world.change(x, state="available", blurhash=_BLURHASH)

    (item,) = (await _artwork_event(session_a))["items"]
    assert item["artwork_id"] == str(x)
    await _expect_no_artwork_event(session_b)


# --- 4. la renovación anota el interés --------------------------------------------------------


async def test_a_renewal_of_a_pending_artwork_registers_interest_and_the_change_arrives(
    world: _World,
) -> None:
    session_c = await world.login("c")
    z = await world.seed("z", state="pending")
    assert _interest_count(world, session_c) == 0

    (element,) = await world.renew(session_c.header, z)
    assert element["state"] == "pending"
    assert _interest_count(world, session_c) == 1

    await world.change(z, state="available", blurhash=_BLURHASH)

    (item,) = (await _artwork_event(session_c))["items"]
    assert item["artwork_id"] == str(z)
    assert item["state"] == "available"
    _verified(item["url"], z)


# --- 5. un estado final borra el interés ------------------------------------------------------


async def test_after_a_final_state_the_interest_is_gone_and_a_later_change_does_not_arrive(
    world: _World,
) -> None:
    session_a = await world.login("a")
    x = await world.seed("x", state="pending")
    z = await world.seed("z", state="pending")
    await world.renew(session_a.header, x, z)
    assert _interest_count(world, session_a) == 2

    await world.change(x, state="available", blurhash=_BLURHASH)
    (first,) = (await _artwork_event(session_a))["items"]
    assert first["artwork_id"] == str(x)
    assert _interest_count(world, session_a) == 1  # sólo queda Z

    # Otro cambio de X no llega; el siguiente evento sólo puede ser el de Z.
    await world.change(x, blurhash="LKO2?U%2Tw=w]~RBVZRi};RPxuwH")
    await _expect_no_artwork_event(session_a)
    await world.change(z, state="available", blurhash=_BLURHASH)
    (second,) = (await _artwork_event(session_a))["items"]
    assert second["artwork_id"] == str(z)
    assert _interest_count(world, session_a) == 0


# --- 6. un alias llega con el id que el cliente tiene -----------------------------------------


async def test_a_change_of_the_survivor_reaches_the_session_that_registered_the_alias_id(
    world: _World,
) -> None:
    session_a = await world.login("a")
    survivor = await world.seed("s", state="pending")
    alias = await world.seed("w", state="pending")
    await world.renew(session_a.header, alias)
    assert _interest_count(world, session_a) == 1

    # El colapso: W se funde en S, y S pasa a servible. Avisan los dos, como el paso 2.
    async with world.owner.begin() as connection:
        await connection.execute(
            text("UPDATE artwork SET state = 'available', blurhash = :b WHERE id = :id"),
            {"b": _BLURHASH, "id": survivor},
        )
        await connection.execute(
            text("UPDATE artwork SET merged_into_id = :s WHERE id = :id"),
            {"s": survivor, "id": alias},
        )
        await notify_artwork_changed(connection, [survivor, alias])

    (item,) = (await _artwork_event(session_a))["items"]
    assert item["artwork_id"] == str(alias)  # el id que el cliente tiene, no el del superviviente
    assert item["state"] == "available"
    assert item["blurhash"] == _BLURHASH
    assert _verified(item["url"], alias).session_id == session_a.session_id
    assert (await _artwork_row(world.owner, alias))["merged_into_id"] == survivor
    assert _interest_count(world, session_a) == 0


# --- 7. D-252 de punta a punta: fila sin carátula -> V -> relleno -> R disponible --------------


async def _item_for(session: _Session, wanted: uuid.UUID) -> dict[str, Any]:
    """El elemento de `wanted` en el siguiente `artwork.changed` que lo traiga (otros se ignoran)."""
    async with asyncio.timeout(TIMEOUT_SECONDS):
        while True:
            for item in (await _artwork_event(session))["items"]:
                if item["artwork_id"] == str(wanted):
                    return item


async def test_a_bare_row_served_as_v_receives_v_pending_after_the_fill_and_v_available_with_url(
    world: _World,
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    session_a = await world.login("a")
    session_b = await world.login("b")

    # 1. Una pista sin carátula, servida por la API real: V pending, sin URL, con interés.
    artist = await _artist(world.owner)
    album = await _album(world.owner, artist)
    track = await _track(world.owner, artist, [album])
    virtual = virtual_artwork_id(_KEYRING, VirtualArtworkKind.TRACK, track)
    page = await _album_items(world.client, session_a.header, album)
    served = page["items"][0]["track"]["artwork"]
    assert served["artwork_id"] == str(virtual)
    assert uuid.UUID(served["artwork_id"]).version == 8
    assert (served["state"], served["url"]) == ("pending", None)
    assert _interest_count(world, session_a) >= 1
    assert _interest_count(world, session_b) == 0

    # 2. El relleno: R sigue pending. V pasa a ser alias de R y A recibe V pending sin URL.
    real = await world.seed("r", state="pending")
    await ArtworkBackfillStore(app_engine, lambda: _KEYRING).fill_if_null(
        BackfillEntity.TRACK, track, real
    )
    alias_row = await _artwork_row(world.owner, virtual)  # L4: el INSERT .. FOR SHARE valió
    assert alias_row["merged_into_id"] == real
    first = await _item_for(session_a, virtual)
    assert first["state"] == "pending"
    assert first["url"] is None

    # 3. El fetcher publica R, que avisa R: el listener lo amplía al alias V.
    await world.change(real, state="available", blurhash=_BLURHASH)
    second = await _item_for(session_a, virtual)
    assert second["state"] == "available"
    assert second["blurhash"] == _BLURHASH
    claims = _verified(second["url"], virtual)
    assert (claims.user_id, claims.session_id) == (session_a.user_id, session_a.session_id)

    # 4. B nunca fue servida con V: no recibe nada de V ni de R.
    await _expect_no_artwork_event(session_b)
