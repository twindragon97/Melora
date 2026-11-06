"""`GET /api/v1/media/artwork/{id}/{profile}` y la renovación de tickets de carátula (M27 T2).

De extremo a extremo contra `melora_ci`: cuenta y login reales, renovación por
`POST /api/v1/media/tickets` (`kind: "artwork"`), filas reales de `artwork`, un
CDN de imágenes falso inyectado por el constructor del cliente anti-SSRF
(`httpx.MockTransport`, nunca red de verdad) y una raíz de medios temporal.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from tests.support.subject_digest import TEST_KEYRING
from melora.interfaces.http import app as app_module
from melora.interfaces.http.app import create_app
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.media.ticket import (
    PROFILE_MISMATCH,
    RESOURCE_ID_MISMATCH,
    RESOURCE_KIND_MISMATCH,
    SESSION_NOT_ALIVE,
    MediaResource,
    _mint,
    mint_artwork_ticket,
)
from melora.platform.config import Settings
from tests.integration.seed_playback import vaciar_catalogo
from tests.integration.test_artwork_ingest import (  # noqa: F401  (fixtures y ayudas de T1)
    FakeImageServer,
    _artwork_row,
    _bounded,
    _cover_fetcher,
    _image_fetcher,
    _jpeg,
    _seed,
    app_engine,
    owner_engine,
    server,
)
from tests.integration.test_media_audio_endpoint import (
    _KEYRING,
    _LOGIN_PATH,
    _LOGOUT_PATH,
    _PASSWORD,
    _TICKETS_PATH,
    _cuenta_y_sesion,
    _sembrar_audio,
)

TIMEOUT_SECONDS = 20.0
_PROFILE = "p3"


class SlowImageServer(FakeImageServer):
    """Contesta con retraso: más que la espera del fetch-through (3 s)."""

    def __init__(self, delay_seconds: float) -> None:
        super().__init__()
        self._delay_seconds = delay_seconds

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._slow)

    async def _slow(self, request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(self._delay_seconds)
        return self._handle(request)


@pytest.fixture(autouse=True)
async def _clean_catalog(owner_engine: AsyncEngine, test_db_env: Settings):  # noqa: F811
    await vaciar_catalogo(test_db_env)
    yield
    await vaciar_catalogo(test_db_env)


@pytest.fixture
async def make_client(
    test_db_env: Settings,
    tmp_path: Path,
    server: FakeImageServer,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Callable[..., httpx.AsyncClient]]:
    """Construye la app con el CDN falso y, si se piden, limitadores pequeños."""
    apps = []
    clients: list[httpx.AsyncClient] = []
    # Lo que haría `ArtworkFetcher.start()`, que el `lifespan` no ejecuta con ASGITransport.
    (tmp_path / "artwork").mkdir(parents=True, exist_ok=True)

    def build(
        *,
        image_server: FakeImageServer | None = None,
        session_limit: int | None = None,
        user_limit: int | None = None,
    ) -> httpx.AsyncClient:
        chosen = image_server or server
        monkeypatch.setattr(app_module, "ImageFetcher", lambda: _image_fetcher(chosen))
        real_router = app_module.build_media_artwork_router

        def router_with_limits(*args, **kwargs):
            if session_limit is not None:
                kwargs["session_limiter"] = RefreshSessionRateLimiter(
                    limit_per_minute=session_limit
                )
            if user_limit is not None:
                kwargs["user_limiter"] = RefreshSessionRateLimiter(limit_per_minute=user_limit)
            return real_router(*args, **kwargs)

        monkeypatch.setattr(app_module, "build_media_artwork_router", router_with_limits)
        app = create_app(settings=test_db_env, keyring=_KEYRING, media_root=tmp_path,
                         artwork_root=tmp_path / "artwork")
        apps.append(app)
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        )
        clients.append(client)
        return client

    yield build
    for client in clients:
        await client.aclose()
    for app in apps:
        await app.state.artwork_fetcher.aclose()
        await app.state.image_fetcher.aclose()
        await app.state.login_service.aclose()


async def _renew(
    client: httpx.AsyncClient, header: dict[str, str], *artwork_ids: uuid.UUID
) -> list[dict]:
    response = await _bounded_http(
        client.post(
            _TICKETS_PATH,
            json={"items": [{"kind": "artwork", "artwork_ids": [str(i) for i in artwork_ids]}]},
            headers=header,
        )
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()["artworks"]


async def _bounded_http(awaitable) -> httpx.Response:
    async with asyncio.timeout(TIMEOUT_SECONDS):
        return await awaitable


def _bytes_url(element: dict, profile: str = _PROFILE) -> str:
    assert "{profile}" in element["url"]
    return element["url"].replace("{profile}", profile)


async def _get(client: httpx.AsyncClient, url: str, **kwargs) -> httpx.Response:
    return await _bounded_http(client.get(url, **kwargs))


async def _publish_available(
    app_engine: AsyncEngine,  # noqa: F811
    owner_engine: AsyncEngine,  # noqa: F811
    server: FakeImageServer,  # noqa: F811
    tmp_path: Path,
    name: str,
    color: tuple[int, int, int],
    **columns,
) -> uuid.UUID:
    """Una fila `available` con su fichero, por el camino real del paso 2."""
    server.serve(name, _jpeg(color, 256))
    artwork_id = await _seed(owner_engine, name, **columns)
    fetcher = _cover_fetcher(app_engine, server, tmp_path)
    assert await _bounded(fetcher.process_next()) is True
    assert (await _artwork_row(owner_engine, artwork_id))["state"] == "available"
    return artwork_id


async def _login(client: httpx.AsyncClient, username: str) -> dict[str, str]:
    response = await client.post(
        _LOGIN_PATH, json={"username": username, "password": _PASSWORD, "remember_device": False}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _new_username(settings: Settings) -> str:
    name = f"user-{uuid.uuid4().hex[:12]}"
    await create_user(
        settings,
        NewUser(
            username=name, email=f"{name}@example.test", password=_PASSWORD, role=Role.LISTENER
        ),
        TEST_KEYRING,
    )
    return name


def _problem_shape(response: httpx.Response) -> tuple:
    body = response.json()
    return (
        response.status_code,
        body["code"],
        body["title"],
        body.get("detail"),
        response.headers["retry-after"],
    )


# --- 1. renovación, 200 y 304 ----------------------------------------------------------


async def test_a_renewed_ticket_serves_a_webp_and_a_second_request_gets_304(
    make_client, test_db_env, app_engine, owner_engine, server, tmp_path  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    artwork_id = await _publish_available(
        app_engine, owner_engine, server, tmp_path, "uno", (10, 120, 200)
    )

    (element,) = await _renew(client, header, artwork_id)
    assert element["state"] == "available"
    assert element["artwork_id"] == str(artwork_id)
    assert element["expires_at"].endswith("Z")
    url = _bytes_url(element)

    first = await _get(client, url)

    assert first.status_code == 200
    assert first.headers["content-type"] == "image/webp"
    assert first.content[:4] == b"RIFF" and first.content[8:12] == b"WEBP"
    etag = first.headers["etag"]
    assert etag.endswith(f'-{_PROFILE}"')
    cache_control = first.headers["cache-control"]
    assert cache_control.startswith("private, max-age=")
    max_age = int(cache_control.split("max-age=")[1].split(",")[0])
    assert 0 < max_age <= 24 * 3600  # nunca más de lo que le queda al ticket

    second = await _get(client, url, headers={"If-None-Match": etag})

    assert second.status_code == 304
    assert second.content == b""
    assert second.headers["etag"] == etag
    assert second.headers["cache-control"].startswith("private, max-age=")


# --- 2. Aud-C7: el ticket no sobrevive al logout ---------------------------------------


async def test_a_still_valid_ticket_stops_working_after_logout(
    make_client, test_db_env, app_engine, owner_engine, server, tmp_path  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    artwork_id = await _publish_available(
        app_engine, owner_engine, server, tmp_path, "uno", (10, 120, 200)
    )
    (element,) = await _renew(client, header, artwork_id)
    url = _bytes_url(element)
    assert (await _get(client, url)).status_code == 200

    assert (await client.post(_LOGOUT_PATH, headers=header)).status_code == 204
    after = await _get(client, url)

    assert after.status_code == 401
    assert after.json()["code"] == SESSION_NOT_ALIVE
    assert after.headers.get("content-type", "").startswith("application/problem")


async def test_a_request_without_ticket_or_bearer_is_401(
    make_client, test_db_env, app_engine, owner_engine, server, tmp_path  # noqa: F811
) -> None:
    client = make_client()
    artwork_id = await _publish_available(
        app_engine, owner_engine, server, tmp_path, "uno", (10, 120, 200)
    )

    response = await _get(client, f"/api/v1/media/artwork/{artwork_id}/{_PROFILE}")

    assert response.status_code == 401


# --- 3. pending y fetch-through --------------------------------------------------------


async def test_a_slow_host_gives_404_pending_after_3s_and_the_download_still_finishes(
    make_client, test_db_env, app_engine, owner_engine, tmp_path  # noqa: F811
) -> None:
    slow = SlowImageServer(delay_seconds=4.5)
    slow.serve("lenta", _jpeg((200, 80, 40), 256))
    client = make_client(image_server=slow)
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    artwork_id = await _seed(owner_engine, "lenta")
    (element,) = await _renew(client, header, artwork_id)
    assert element["state"] == "pending"

    started = time.monotonic()
    response = await _get(client, _bytes_url(element))
    elapsed = time.monotonic() - started

    assert response.status_code == 404
    assert response.json()["code"] == "artwork.pending"
    assert response.headers["retry-after"] == "5"
    assert 2.5 <= elapsed < 4.4  # esperó los 3 s y se rindió antes de que llegara el CDN
    assert (await _artwork_row(owner_engine, artwork_id))["state"] == "pending"

    async with asyncio.timeout(TIMEOUT_SECONDS):
        while (await _artwork_row(owner_engine, artwork_id))["state"] != "available":
            await asyncio.sleep(0.2)
    retry = await _get(client, _bytes_url(element))
    assert retry.status_code == 200
    assert retry.headers["content-type"] == "image/webp"


async def test_a_fast_host_is_served_in_the_same_request(
    make_client, test_db_env, owner_engine, server  # noqa: F811
) -> None:
    server.serve("rapida", _jpeg((20, 200, 40), 256))
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    artwork_id = await _seed(owner_engine, "rapida")
    (element,) = await _renew(client, header, artwork_id)

    response = await _get(client, _bytes_url(element))

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/webp"
    assert len(server.requested_paths) == 1


@pytest.mark.parametrize("column", ["fetch_claimed_until", "next_attempt_at"])
async def test_a_row_that_is_not_claimable_downloads_nothing(
    column: str, make_client, test_db_env, owner_engine, server  # noqa: F811
) -> None:
    """Lease vivo o calendario de reintentos sin vencer: el fetch-through no adelanta nada."""
    server.serve("ocupada", _jpeg((20, 20, 200), 256))
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    artwork_id = await _seed(
        owner_engine, "ocupada", **{column: datetime.now(timezone.utc) + timedelta(minutes=5)}
    )
    (element,) = await _renew(client, header, artwork_id)

    started = time.monotonic()
    response = await _get(client, _bytes_url(element))

    assert time.monotonic() - started < 2.5
    assert response.status_code == 404
    assert response.json()["code"] == "artwork.pending"
    assert response.headers["retry-after"] == "5"
    assert server.requested_paths == []
    assert (await _artwork_row(owner_engine, artwork_id))["state"] == "pending"


# --- 4. id desconocido = pending -------------------------------------------------------


async def test_an_unknown_id_is_answered_like_a_pending_row_in_renewal_and_in_get(
    make_client, test_db_env, owner_engine, server  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    known_id = await _seed(
        owner_engine, "conocida", fetch_claimed_until=datetime.now(timezone.utc) + timedelta(hours=1)
    )
    unknown_id = uuid.uuid4()

    known, unknown = await _renew(client, header, known_id, unknown_id)

    assert set(known) == set(unknown) == {"artwork_id", "state", "blurhash", "url", "expires_at"}
    assert (known["state"], known["blurhash"]) == (unknown["state"], unknown["blurhash"])
    assert unknown["state"] == "pending" and unknown["blurhash"] is None
    assert unknown["url"].startswith(f"/api/v1/media/artwork/{unknown_id}/{{profile}}?ticket=")
    assert unknown["expires_at"] is not None

    known_get = await _get(client, _bytes_url(known))
    unknown_get = await _get(client, _bytes_url(unknown))

    assert _problem_shape(unknown_get) == _problem_shape(known_get)
    assert unknown_get.status_code == 404
    assert unknown_get.json()["code"] == "artwork.pending"
    assert unknown_get.headers["retry-after"] == "5"
    assert server.requested_paths == []


# --- 5. límites ------------------------------------------------------------------------


async def test_the_per_session_limit_gives_429_with_retry_after(
    make_client, test_db_env, app_engine, owner_engine, server, tmp_path  # noqa: F811
) -> None:
    client = make_client(session_limit=2)
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    artwork_id = await _publish_available(
        app_engine, owner_engine, server, tmp_path, "uno", (10, 120, 200)
    )
    (element,) = await _renew(client, header, artwork_id)
    url = _bytes_url(element)

    statuses = [(await _get(client, url)).status_code for _ in range(2)]
    limited = await _get(client, url)

    assert statuses == [200, 200]
    assert limited.status_code == 429
    assert limited.json()["code"] == "rate_limited"
    assert int(limited.headers["retry-after"]) >= 1


async def test_the_per_user_limit_adds_up_across_two_sessions(
    make_client, test_db_env, app_engine, owner_engine, server, tmp_path  # noqa: F811
) -> None:
    client = make_client(user_limit=3)
    username = await _new_username(test_db_env)
    header_a = await _login(client, username)
    header_b = await _login(client, username)
    artwork_id = await _publish_available(
        app_engine, owner_engine, server, tmp_path, "uno", (10, 120, 200)
    )
    (element_a,) = await _renew(client, header_a, artwork_id)
    (element_b,) = await _renew(client, header_b, artwork_id)

    statuses = [
        (await _get(client, _bytes_url(element_a))).status_code,
        (await _get(client, _bytes_url(element_b))).status_code,
        (await _get(client, _bytes_url(element_a))).status_code,
    ]
    limited = await _get(client, _bytes_url(element_b))  # la sesión B sola va por 1 de su límite

    assert statuses == [200, 200, 200]
    assert limited.status_code == 429
    assert limited.json()["code"] == "rate_limited"
    assert int(limited.headers["retry-after"]) >= 1


# --- 6. alias --------------------------------------------------------------------------


async def test_an_alias_serves_the_survivors_bytes_and_a_survivor_ticket_does_not_open_it(
    make_client, test_db_env, app_engine, owner_engine, server, tmp_path  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    content = _jpeg((90, 200, 90), 256)
    server.serve("original", content)
    server.serve("copia", content)
    now = datetime.now(timezone.utc)
    survivor_id = await _seed(owner_engine, "original", last_accessed_at=now - timedelta(hours=1))
    alias_id = await _seed(owner_engine, "copia", last_accessed_at=now - timedelta(hours=2))
    fetcher = _cover_fetcher(app_engine, server, tmp_path)
    assert await _bounded(fetcher.process_next()) is True
    assert await _bounded(fetcher.process_next()) is True
    assert (await _artwork_row(owner_engine, alias_id))["merged_into_id"] == survivor_id

    survivor_element, alias_element = await _renew(client, header, survivor_id, alias_id)
    assert alias_element["state"] == "available"

    from_survivor = await _get(client, _bytes_url(survivor_element))
    from_alias = await _get(client, _bytes_url(alias_element))
    assert from_survivor.status_code == from_alias.status_code == 200
    assert from_alias.content == from_survivor.content
    assert from_alias.headers["etag"] == from_survivor.headers["etag"]

    survivor_ticket = survivor_element["url"].split("ticket=")[1]
    crossed = await _get(
        client, f"/api/v1/media/artwork/{alias_id}/{_PROFILE}", params={"ticket": survivor_ticket}
    )
    assert crossed.status_code == 401
    assert crossed.json()["code"] == RESOURCE_ID_MISMATCH


# --- 7. permanently_unavailable --------------------------------------------------------


async def test_a_permanently_unavailable_row_is_404_unavailable_and_has_no_url_in_renewal(
    make_client, test_db_env, owner_engine, server  # noqa: F811
) -> None:
    client = make_client()
    header, user_id, session_id = await _cuenta_y_sesion(client, test_db_env)
    artwork_id = await _seed(owner_engine, "perdida", state="permanently_unavailable")

    (element,) = await _renew(client, header, artwork_id)

    assert element["state"] == "unavailable"
    assert element["url"] is None and element["expires_at"] is None
    ticket, _ = mint_artwork_ticket(
        _KEYRING,
        user_id=user_id,
        session_id=session_id,
        artwork_id=str(artwork_id),
        now=datetime.now(timezone.utc),
    )
    response = await _get(
        client, f"/api/v1/media/artwork/{artwork_id}/{_PROFILE}", params={"ticket": ticket}
    )

    assert response.status_code == 404
    assert response.json()["code"] == "artwork.unavailable"
    assert "retry-after" not in response.headers
    assert server.requested_paths == []


# --- 8. el ticket de carátula no abre el audio -----------------------------------------


async def test_the_audio_route_rejects_artwork_tickets_and_star_profile_audio_tickets(
    make_client, test_db_env, tmp_path  # noqa: F811
) -> None:
    client = make_client()
    _, user_id, session_id = await _cuenta_y_sesion(client, test_db_env)
    asset_id = await _sembrar_audio(test_db_env, tmp_path)
    now = datetime.now(timezone.utc)
    audio_path = f"/api/v1/media/audio/{asset_id}"

    artwork_ticket, _ = mint_artwork_ticket(
        _KEYRING,
        user_id=user_id,
        session_id=session_id,
        artwork_id=str(asset_id),  # incluso con el mismo id que el asset
        now=now,
    )
    wrong_kind = await _get(client, audio_path, params={"prf": "original", "ticket": artwork_ticket})
    assert wrong_kind.status_code == 401
    assert wrong_kind.json()["code"] == RESOURCE_KIND_MISMATCH

    # `mint_audio_ticket` se niega a emitirlo; se firma a mano con la clave buena.
    star_audio_ticket, _ = _mint(
        _KEYRING,
        user_id=user_id,
        session_id=session_id,
        resource=MediaResource.AUDIO,
        resource_id=str(asset_id),
        profile="*",
        ttl=timedelta(hours=1),
        now=now,
    )
    for requested_profile in ("original", "*"):
        response = await _get(
            client, audio_path, params={"prf": requested_profile, "ticket": star_audio_ticket}
        )
        assert response.status_code not in (200, 206), requested_profile
    on_real_profile = await _get(
        client, audio_path, params={"prf": "original", "ticket": star_audio_ticket}
    )
    assert on_real_profile.status_code == 401
    assert on_real_profile.json()["code"] == PROFILE_MISMATCH
