"""`POST /me/now-playing` (M22 S10, spec m22 §2.4) sin base ni Last.fm: dobles de conexión, puerta y cliente."""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes import now_playing as module
from melora.lastfm.gate import GateState, StopReason
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.lastfm_client import LastFmError, LastFmErrorKind

_USER_ID = uuid.uuid4()
_TRACK_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_PATH = "/api/v1/me/now-playing"
_ARTIST = "Artista Secreto"
_TITLE = "Titulo Secreto"
_OPEN = GateState(stop_reason=None, rate_limited_until=None, consecutive_rate_limits=0)


class _Result:
    def __init__(self, row: dict | None) -> None:
        self._row = row

    def mappings(self) -> "_Result":
        return self

    def first(self) -> dict | None:
        return self._row


class _Connection:
    def __init__(self, engine: "_Engine") -> None:
        self._engine = engine

    async def execute(self, statement, params=None):  # type: ignore[no-untyped-def]
        sql = str(statement)
        self._engine.statements.append(sql)
        if self._engine.database_down:
            raise DatabaseUnavailableError("down")
        if sql == str(module._SELECT_LINK):
            return _Result(self._engine.link)
        return _Result(self._engine.names)


class _Engine:
    def __init__(self) -> None:
        self.statements: list[str] = []
        self.database_down = False
        self.link: dict | None = {
            "status": "linked",
            "session_key_ciphertext": b"cipher",
            "session_key_key_version": 1,
        }
        self.names: dict | None = {"title": _TITLE, "artist": _ARTIST, "album": None}

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        yield _Connection(self)


class _Gate:
    def __init__(self) -> None:
        self.state_value = _OPEN
        self.recorded: list[int | None] = []

    async def state(self) -> GateState:
        return self.state_value

    async def record_auth_failure(self, error: LastFmError) -> None:
        self.recorded.append(error.error_code)


class _Client:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.error: Exception | None = None
        self.release = threading.Event()
        self.release.set()

    def update_now_playing(self, session_key, artist, track, album=None):  # type: ignore[no-untyped-def]
        self.release.wait(5)
        self.calls.append((session_key, artist, track, album))
        if self.error is not None:
            raise self.error


@dataclass
class _Rig:
    service: module.NowPlayingService
    engine: _Engine
    gate: _Gate
    client: _Client
    now: list[float]
    credentials: list[object | None]

    async def drain(self) -> None:
        await asyncio.gather(*list(self.service._tasks))


def _rig(monkeypatch: pytest.MonkeyPatch, *, max_threads: int = 4) -> _Rig:
    visible = {"value": True}
    engine, gate, client = _Engine(), _Gate(), _Client()
    now = [100.0]
    credentials: list[object | None] = [object()]

    async def fake_visible(connection, user_id, track_id):  # type: ignore[no-untyped-def]
        return visible["value"]

    async def no_merge(connection, track_id):  # type: ignore[no-untyped-def]
        return track_id

    # La resolución del salto va contra la base: la cubre `test_merged_track_playback_routes.py`.
    monkeypatch.setattr(module, "resolve_live_track_id", no_merge)
    monkeypatch.setattr(module, "is_track_visible_to_user", fake_visible)
    monkeypatch.setattr(module, "decrypt_field", lambda *args: b"sk-secreta")
    service = module.NowPlayingService(
        engine,  # type: ignore[arg-type]
        lambda: object(),  # type: ignore[arg-type,return-value]
        lambda: credentials[0],  # type: ignore[arg-type,return-value]
        lambda _credentials: client,
        gate,  # type: ignore[arg-type]
        max_threads,
        clock=lambda: now[0],
    )
    rig = _Rig(service, engine, gate, client, now, credentials)
    rig.visible = visible  # type: ignore[attr-defined]
    return rig


def _client_http(service: module.NowPlayingService) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(module.build_now_playing_router(service))
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def _post(rig: _Rig, body: dict | None = None) -> httpx.Response:
    async with _client_http(rig.service) as http:
        response = await http.post(_PATH, json=body or {"track_id": str(_TRACK_ID)})
    await rig.drain()
    return response


async def test_envio_normal_es_204_y_usa_los_nombres_de_la_base(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _rig(monkeypatch)
    response = await _post(rig)
    assert response.status_code == 204 and response.content == b""
    assert rig.client.calls == [("sk-secreta", _ARTIST, _TITLE, None)]
    rig.service.shutdown()


@pytest.mark.parametrize("case", ["sin_vinculo", "auth_error", "pista_oculta", "puerta_parada",
                                  "disyuntor_abierto", "sin_credenciales"])
async def test_cada_descarte_es_204_sin_llamar_a_lastfm(
    monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    rig = _rig(monkeypatch)
    if case == "sin_vinculo":
        rig.engine.link = None
    elif case == "auth_error":
        rig.engine.link["status"] = "auth_error"  # type: ignore[index]
    elif case == "pista_oculta":
        rig.visible["value"] = False  # type: ignore[attr-defined]
    elif case == "puerta_parada":
        rig.gate.state_value = GateState(StopReason.SUSPENDED, None, 0)
    elif case == "disyuntor_abierto":
        from datetime import datetime, timezone

        rig.gate.state_value = GateState(None, datetime.now(timezone.utc), 1)
    else:
        rig.credentials[0] = None
    response = await _post(rig)
    assert response.status_code == 204 and response.content == b""
    assert rig.client.calls == []
    assert all(sql.lstrip().upper().startswith("SELECT") for sql in rig.engine.statements)
    rig.service.shutdown()


async def test_salto_rapido_dentro_de_2_segundos_se_descarta(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _rig(monkeypatch)
    assert (await _post(rig)).status_code == 204
    rig.now[0] += 1.9
    assert (await _post(rig)).status_code == 204
    assert len(rig.client.calls) == 1
    rig.now[0] += 0.2
    assert (await _post(rig)).status_code == 204
    assert len(rig.client.calls) == 2
    rig.service.shutdown()


async def test_hilos_llenos_descartan_sin_esperar(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _rig(monkeypatch, max_threads=2)
    rig.client.release.clear()
    for _ in range(3):
        await rig.service.submit(uuid.uuid4(), _TRACK_ID)
    assert len(rig.service._tasks) == 2
    rig.client.release.set()
    await rig.drain()
    assert len(rig.client.calls) == 2
    # Liberadas las plazas, un usuario nuevo vuelve a enviar.
    await rig.service.submit(uuid.uuid4(), _TRACK_ID)
    await rig.drain()
    assert len(rig.client.calls) == 3
    rig.service.shutdown()


async def test_un_fallo_de_lastfm_no_reintenta_ni_rompe(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _rig(monkeypatch)
    rig.client.error = LastFmError(LastFmErrorKind.UNAVAILABLE)
    assert (await _post(rig)).status_code == 204
    assert len(rig.client.calls) == 1
    assert rig.gate.recorded == []
    rig.service.shutdown()


@pytest.mark.parametrize(("code", "touches_gate"), [(26, True), (29, True), (10, False), (13, False)])
async def test_solo_26_y_29_tocan_la_puerta(
    monkeypatch: pytest.MonkeyPatch, code: int, touches_gate: bool
) -> None:
    rig = _rig(monkeypatch)
    rig.client.error = LastFmError(LastFmErrorKind.PERMANENT, code)
    assert (await _post(rig)).status_code == 204
    assert rig.gate.recorded == ([code] if touches_gate else [])
    rig.service.shutdown()


async def test_no_registra_ids_ni_nombres_ni_sk(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    rig = _rig(monkeypatch)
    rig.client.error = RuntimeError(f"{_TITLE} {_ARTIST} sk-secreta {_TRACK_ID}")
    with caplog.at_level(logging.DEBUG):
        await _post(rig)
    assert rig.client.calls
    logged = "\n".join(record.getMessage() for record in caplog.records)
    for secret in (_TITLE, _ARTIST, "sk-secreta", str(_TRACK_ID)):
        assert secret not in logged
    rig.service.shutdown()


async def test_fallo_del_llavero_o_de_la_fabrica_se_registra_sin_traceback_y_libera_la_plaza(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    rig = _rig(monkeypatch)

    def broken_keyring(*_args: object) -> bytes:
        raise RuntimeError("llavero host=db user=secreto")

    monkeypatch.setattr(module, "decrypt_field", broken_keyring)
    with caplog.at_level(logging.DEBUG):
        assert (await _post(rig)).status_code == 204
    assert rig.service._in_flight == 0
    assert all(record.exc_info is None for record in caplog.records)
    assert "secreto" not in "\n".join(record.getMessage() for record in caplog.records)
    assert rig.client.calls == []
    rig.service.shutdown()


async def test_fallo_de_la_fabrica_de_cliente_libera_la_plaza(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    rig = _rig(monkeypatch)

    def broken_factory(_credentials: object) -> object:
        raise RuntimeError("fabrica rota")

    rig.service._client_factory = broken_factory  # type: ignore[assignment]
    with caplog.at_level(logging.DEBUG):
        assert (await _post(rig)).status_code == 204
    assert rig.service._in_flight == 0
    assert "client_failed (RuntimeError)" in caplog.text
    rig.service.shutdown()


async def test_base_caida_es_503(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _rig(monkeypatch)
    rig.engine.database_down = True
    assert (await _post(rig)).status_code == 503
    assert rig.client.calls == []
    rig.service.shutdown()


async def test_cuerpo_con_campo_extra_o_sin_pista_es_422(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _rig(monkeypatch)
    assert (await _post(rig, {"track_id": str(_TRACK_ID), "extra": 1})).status_code == 422
    assert (await _post(rig, {"track_id": "no-uuid"})).status_code == 422
    rig.service.shutdown()
