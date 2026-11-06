"""`/api/v1/me/recent-searches` (M7 S19) por HTTP contra PostgreSQL real."""

from __future__ import annotations

import uuid

import httpx
import pytest

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING

_PASSWORD = "correcaminos-azul-42"
_PATH = "/api/v1/me/recent-searches"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


async def _login(settings: Settings, client: httpx.AsyncClient) -> dict[str, str]:
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    cuenta = NewUser(
        username=nombre,
        email=f"{nombre}@example.test",
        password=_PASSWORD,
        role=Role.LISTENER,
    )
    await create_user(settings, cuenta, TEST_KEYRING)
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": nombre, "password": _PASSWORD, "remember_device": False},
    )
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _texts(response: httpx.Response) -> list[str]:
    return [item["query"] for item in response.json()["items"]]


async def test_flujo_completo_con_dos_usuarios(test_db_env: Settings) -> None:
    app = create_app(catalog_provider_factory=lambda: None)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        a = await _login(test_db_env, client)
        b = await _login(test_db_env, client)

        for numero in range(11):
            response = await client.post(_PATH, json={"query": f"a{numero}"}, headers=a)
        assert response.status_code == 200
        assert _texts(response)[0] == "a10" and len(_texts(response)) == 10
        assert "a0" not in _texts(response)

        # Repetida con otra forma: sube, no duplica, conserva el texto nuevo.
        response = await client.post(_PATH, json={"query": " A5 "}, headers=a)
        assert _texts(response)[:2] == ["A5", "a10"] and len(_texts(response)) == 10

        de_b = (await client.post(_PATH, json={"query": "de b"}, headers=b)).json()["items"][0]
        assert _texts(await client.get(_PATH, headers=b)) == ["de b"]

        # A no puede borrar la de B: 204 igual, y sigue ahí.
        assert (await client.delete(f"{_PATH}/{de_b['id']}", headers=a)).status_code == 204
        assert _texts(await client.get(_PATH, headers=b)) == ["de b"]
        # Inexistente: 204 igual.
        assert (await client.delete(f"{_PATH}/{uuid.uuid4()}", headers=a)).status_code == 204

        # DELETE todas: solo las mías.
        assert (await client.delete(_PATH, headers=a)).status_code == 204
        assert _texts(await client.get(_PATH, headers=a)) == []
        assert _texts(await client.get(_PATH, headers=b)) == ["de b"]

        # B borra la suya.
        assert (await client.delete(f"{_PATH}/{de_b['id']}", headers=b)).status_code == 204
        assert _texts(await client.get(_PATH, headers=b)) == []


async def test_sin_sesion_es_401_y_fuera_de_rango_es_422(test_db_env: Settings) -> None:
    app = create_app(catalog_provider_factory=lambda: None)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        assert (await client.get(_PATH)).status_code == 401
        headers = await _login(test_db_env, client)
        for query in ("", "  ", "x" * 201):
            response = await client.post(_PATH, json={"query": query}, headers=headers)
            assert response.status_code == 422


@pytest.mark.parametrize("query", ["a\x00b", "a\x1bb", "a\nb", "ﷺ" * 200])
async def test_control_o_clave_que_crece_con_nfkc_es_422_y_no_llega_a_la_base(
    test_db_env: Settings, query: str
) -> None:
    app = create_app(catalog_provider_factory=lambda: None)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        headers = await _login(test_db_env, client)
        response = await client.post(_PATH, json={"query": query}, headers=headers)
        assert response.status_code == 422
        assert (await client.get(_PATH, headers=headers)).json() == {"items": []}
