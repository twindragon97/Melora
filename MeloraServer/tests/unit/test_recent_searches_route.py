"""`routes/recent_searches.py` (M7 S19) sin base: composición HTTP."""

from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes import recent_searches as module
from melora.search.recent_store import RecentSearch

_USER_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_PATH = "/api/v1/me/recent-searches"
_SECRET = "texto-privado-que-no-debe-salir-en-logs"


class _Engine:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    @asynccontextmanager
    async def _open(self):  # type: ignore[no-untyped-def]
        if self.fail:
            raise OperationalError("x", {}, Exception("down"))
        yield object()

    connect = begin = _open


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple]:
    recorded: list[tuple] = []
    items = [RecentSearch(id=uuid.uuid4(), query="uno")]

    async def fake_list(connection, user_id):  # type: ignore[no-untyped-def]
        recorded.append(("list", user_id))
        return items

    async def fake_record(connection, user_id, query):  # type: ignore[no-untyped-def]
        recorded.append(("record", user_id, query))
        if query == "...":
            raise ValueError("vacía")
        return items

    async def fake_remove(connection, user_id, search_id):  # type: ignore[no-untyped-def]
        recorded.append(("remove", user_id, search_id))

    async def fake_clear(connection, user_id):  # type: ignore[no-untyped-def]
        recorded.append(("clear", user_id))

    monkeypatch.setattr(module, "list_recent", fake_list)
    monkeypatch.setattr(module, "record_recent", fake_record)
    monkeypatch.setattr(module, "remove_recent", fake_remove)
    monkeypatch.setattr(module, "clear_recent", fake_clear)
    return recorded


def _client(engine: _Engine | None = None, *, authenticated: bool = True) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(module.build_recent_searches_router(engine or _Engine()))  # type: ignore[arg-type]
    if authenticated:
        app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_get_devuelve_la_forma(calls: list[tuple]) -> None:
    async with _client() as client:
        response = await client.get(_PATH)
    assert response.status_code == 200
    assert list(response.json()) == ["items"]
    assert list(response.json()["items"][0]) == ["id", "query"]
    assert calls == [("list", _USER_ID)]


async def test_post_recorta_y_usa_el_usuario_de_la_sesion(calls: list[tuple]) -> None:
    async with _client() as client:
        response = await client.post(_PATH, json={"query": "  hola "})
    assert response.status_code == 200
    assert calls == [("record", _USER_ID, "hola")]


@pytest.mark.parametrize(
    "body", [{"query": ""}, {"query": "   "}, {"query": "x" * 201}, {"query": "..."}]
)
async def test_post_fuera_de_rango_es_422_sin_citar_el_texto(
    calls: list[tuple], body: dict
) -> None:
    async with _client() as client:
        response = await client.post(_PATH, json=body)
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert "xxx" not in response.text


async def test_post_sin_query_o_con_campo_extra_es_422(calls: list[tuple]) -> None:
    async with _client() as client:
        assert (await client.post(_PATH, json={})).status_code == 422
        extra = await client.post(_PATH, json={"query": "a", "user_id": str(uuid.uuid4())})
    assert extra.status_code == 422
    assert calls == []


async def test_delete_de_un_id_usa_el_usuario_de_la_sesion_y_da_204(
    calls: list[tuple],
) -> None:
    ajeno = uuid.uuid4()
    async with _client() as client:
        response = await client.delete(f"{_PATH}/{ajeno}")
    assert response.status_code == 204 and response.content == b""
    assert calls == [("remove", _USER_ID, ajeno)]


async def test_delete_con_id_no_uuid_es_422_y_no_toca_nada(calls: list[tuple]) -> None:
    async with _client() as client:
        response = await client.delete(f"{_PATH}/no-es-uuid")
    assert response.status_code == 422
    assert calls == []


async def test_delete_todas_da_204(calls: list[tuple]) -> None:
    async with _client() as client:
        response = await client.delete(_PATH)
    assert response.status_code == 204
    assert calls == [("clear", _USER_ID)]


async def test_sin_sesion_es_401_y_no_toca_nada(calls: list[tuple]) -> None:
    async with _client(authenticated=False) as client:
        for response in (
            await client.get(_PATH),
            await client.post(_PATH, json={"query": "a"}),
            await client.delete(f"{_PATH}/{uuid.uuid4()}"),
            await client.delete(_PATH),
        ):
            assert response.status_code == 401
    assert calls == []


async def test_error_de_base_es_503(calls: list[tuple]) -> None:
    async with _client(_Engine(fail=True)) as client:
        responses = [
            await client.get(_PATH),
            await client.post(_PATH, json={"query": "a"}),
            await client.delete(f"{_PATH}/{uuid.uuid4()}"),
            await client.delete(_PATH),
        ]
    assert [r.status_code for r in responses] == [503] * 4


async def test_ningun_registro_lleva_la_consulta(
    calls: list[tuple], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    async with _client() as client:
        await client.post(_PATH, json={"query": _SECRET})
        await client.post(_PATH, json={"query": "x" * 201})
    async with _client(_Engine(fail=True)) as client:
        await client.post(_PATH, json={"query": _SECRET})
    assert _SECRET not in caplog.text


@pytest.mark.parametrize("texto", ["a\x00b", "a\x1bb", "a\nb", "ﷺ" * 200])
async def test_post_con_control_o_clave_demasiado_larga_es_422_y_no_graba(
    calls: list[tuple], texto: str
) -> None:
    async with _client() as client:
        response = await client.post(_PATH, json={"query": texto})
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert texto not in response.text
    assert calls == []


async def test_post_con_tildes_pasa(calls: list[tuple]) -> None:
    async with _client() as client:
        response = await client.post(_PATH, json={"query": "Canción de Ñandú"})
    assert response.status_code == 200
    assert calls[0][0] == "record"
