"""B4 (M24a-2 I2): `/events` se cierra en segundos, no en 30 s, al cambiar la cuenta, con dos procesos `api`.

"Dos procesos `api`" = dos apps (`create_app`) en el mismo proceso de prueba, cada una con su propio
`lifespan` (su propia escucha `LISTEN melora_account_events`, su `HubRegistry` y su `StreamRegistry`; no hay
estado global compartido: el sumidero de avisos se cuelga de cada `RealtimeListener`) contra la misma base
`melora_ci`. Un cambio hecho por la app A llega a la app B sólo por `NOTIFY`, como entre dos procesos.

Toda espera está acotada a `CLOSE_BUDGET_SECONDS` (5 s): un stream que sólo se cerrara por la revalidación
periódica de 30 s hace fallar la prueba, que es el punto de B4.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any, AsyncIterator

import httpx
import pytest
from sqlalchemy import text

from melora.identity.account_events_notify import ACCOUNT_EVENTS_CHANNEL
from melora.interfaces.http.app import create_app
from tests.integration.test_events_stream import StreamingCall
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _NEW_PASSWORD,
    _OLD_PASSWORD,
    _Account,
    _Env,
    _account,
    _insert_session,
    env,
)
from tests.support.subject_digest import TEST_KEYRING

pytestmark = pytest.mark.asyncio

CLOSE_BUDGET_SECONDS = 5.0
STARTUP_SECONDS = 15.0
QUIET_SECONDS = 1.5
_EVENTS_PATH = "/api/v1/events"
_USERS_PATH = "/api/v1/admin/users"
_SESSIONS_PATH = "/api/v1/me/sessions"
_TERMINAL_FRAME = "reauthorize_required"
_CLOSING_FRAMES = {_TERMINAL_FRAME, "stream_closing"}
_DOWNLOADS_REQUEST = "downloads.request"


@pytest.fixture(autouse=True)
def _realtime_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """La escucha real va activada (el `conftest` la desactiva por defecto)."""
    monkeypatch.setenv("MELORA_REALTIME_ENABLED", "true")


@dataclass
class _Pair:
    app_a: Any
    app_b: Any


def _realtime_tasks() -> list[asyncio.Task[Any]]:
    return [t for t in asyncio.all_tasks() if t.get_name().startswith("realtime-")]


@asynccontextmanager
async def _running_app(env: _Env) -> AsyncIterator[Any]:
    """Una app con su `lifespan` real y su escucha ya conectada al canal de cuenta."""
    app = create_app(settings=env.settings, keyring=TEST_KEYRING)
    listener = app.state.realtime.listener
    opened: list[Any] = []
    real_connect = listener._connect

    async def recording_connect() -> Any:
        connection = await real_connect()
        opened.append(connection)
        return connection

    listener._connect = recording_connect

    async def wait_listening() -> None:
        while not (opened and ACCOUNT_EVENTS_CHANNEL in set(opened[0]._listeners)):
            await asyncio.sleep(0.05)

    try:
        async with app.router.lifespan_context(app):
            await asyncio.wait_for(wait_listening(), STARTUP_SECONDS)
            yield app
    finally:
        await app.state.login_service.aclose()


@asynccontextmanager
async def _two_apps(env: _Env) -> AsyncIterator[_Pair]:
    async with AsyncExitStack() as stack:
        app_a = await stack.enter_async_context(_running_app(env))
        app_b = await stack.enter_async_context(_running_app(env))
        assert app_a.state.stream_registry is not app_b.state.stream_registry
        assert app_a.state.realtime.listener is not app_b.state.realtime.listener
        yield _Pair(app_a, app_b)
    assert not _realtime_tasks(), "quedan tareas `realtime-*` tras parar los dos lifespans"


def _http(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)), base_url="http://testserver"
    )


class _Stream:
    """Un `GET /events` abierto sobre una app. Registra los eventos que llegan hasta el cierre."""

    def __init__(self, app: Any, who: _Account, label: str) -> None:
        self.label = label
        self.who = who
        self.call = StreamingCall(app, _EVENTS_PATH, who.headers)
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.closing_frame: tuple[str, dict[str, Any]] | None = None

    async def open(self) -> None:
        self.call.start()
        try:
            hello, _ = await asyncio.wait_for(self.call.next_block(), CLOSE_BUDGET_SECONDS)
        except asyncio.TimeoutError:
            pytest.fail(f"[{self.label}] sin `hello` en {CLOSE_BUDGET_SECONDS} s (status HTTP: {self.call.status})")
        assert hello == "hello", self.label
        self.events.clear()

    async def wait_closed(self, started: float) -> float:
        """Segundos desde `started` hasta que llegó la trama final y la respuesta terminó."""

        async def read() -> None:
            while self.closing_frame is None:
                name, data = await self.call.next_block()
                if name in _CLOSING_FRAMES:
                    self.closing_frame = (name, data)
                else:
                    self.events.append((name, data))
            assert self.call._task is not None
            await self.call._task

        remaining = CLOSE_BUDGET_SECONDS - (time.monotonic() - started)
        try:
            await asyncio.wait_for(read(), max(remaining, 0.01))
        except asyncio.TimeoutError:
            pytest.fail(
                f"[{self.label}] el stream no se cerro en {CLOSE_BUDGET_SECONDS} s "
                f"(eventos vistos: {[name for name, _ in self.events]})"
            )
        return time.monotonic() - started

    async def assert_still_open(self, seconds: float = QUIET_SECONDS) -> None:
        """Ni trama final ni fin de respuesta durante `seconds`; los eventos de datos se anotan."""

        async def read() -> None:
            while True:
                name, data = await self.call.next_block()
                assert name not in _CLOSING_FRAMES, f"[{self.label}] se cerro: {name} {data}"
                self.events.append((name, data))

        try:
            await asyncio.wait_for(read(), seconds)
        except asyncio.TimeoutError:
            pass
        assert self.call._task is not None and not self.call._task.done(), f"[{self.label}] termino"

    async def next_event(self, name: str) -> dict[str, Any]:
        """El siguiente evento llamado `name` (los de antes ya vistos cuentan)."""

        async def read() -> dict[str, Any]:
            for seen_name, data in self.events:
                if seen_name == name:
                    return data
            while True:
                seen_name, data = await self.call.next_block()
                self.events.append((seen_name, data))
                if seen_name == name:
                    return data

        return await asyncio.wait_for(read(), CLOSE_BUDGET_SECONDS)

    async def close(self) -> None:
        """Idempotente: corta el cliente y espera a que la respuesta acabe."""
        self.call._disconnected.set()
        task = self.call._task
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(task, CLOSE_BUDGET_SECONDS)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                task.cancel()


@asynccontextmanager
async def _streams(*streams: _Stream) -> AsyncIterator[None]:
    try:
        for stream in streams:
            await stream.open()
        yield
    finally:
        for stream in streams:
            await stream.close()


async def _all_closed(started: float, *streams: _Stream) -> list[float]:
    return list(await asyncio.gather(*(s.wait_closed(started) for s in streams)))


def _report(case: str, streams: tuple[_Stream, ...], times: list[float]) -> None:
    detail = ", ".join(f"{s.label}={t * 1000:.0f} ms" for s, t in zip(streams, times))
    print(f"\nB4 {case}: {detail}")


def _assert_terminal(stream: _Stream) -> None:
    assert stream.closing_frame == (_TERMINAL_FRAME, {"reason": "session_invalid"}), (
        stream.label,
        stream.closing_frame,
    )


async def _cast(env: _Env) -> tuple[_Account, _Account, _Account]:
    return await _account(env, "owner"), await _account(env, "listener"), await _account(env, "listener")


async def _owner_sql(env: _Env, sql: str, params: dict[str, Any]) -> None:
    async with env.owner_engine.begin() as connection:
        await connection.execute(text(sql), params)


# ---------------------------------------------------------------------------
# 1. Desactivar cierra los streams del objetivo en las DOS apps.
# ---------------------------------------------------------------------------
async def test_disable_closes_the_targets_streams_on_both_apps_and_no_one_elses(env: _Env) -> None:
    owner, target, bystander = await _cast(env)
    async with _two_apps(env) as apps, _http(apps.app_a) as client:
        on_a = _Stream(apps.app_a, target, "target@A")
        on_b = _Stream(apps.app_b, target, "target@B")
        other_a = _Stream(apps.app_a, bystander, "bystander@A")
        other_b = _Stream(apps.app_b, bystander, "bystander@B")
        async with _streams(on_a, on_b, other_a, other_b):
            started = time.monotonic()
            response = await client.post(f"{_USERS_PATH}/{target.user_id}/disable", headers=owner.headers)
            assert response.status_code in (200, 204), response.text
            times = await _all_closed(started, on_a, on_b)
            _report("disable", (on_a, on_b), times)
            assert max(times) < CLOSE_BUDGET_SECONDS
            _assert_terminal(on_a)
            _assert_terminal(on_b)
            await other_a.assert_still_open()
            await other_b.assert_still_open()


# ---------------------------------------------------------------------------
# 2. Cambio de permisos: cierra, y la sesion sigue valida.
# ---------------------------------------------------------------------------
async def test_permissions_change_closes_streams_and_the_same_token_reconnects(env: _Env) -> None:
    owner, target, bystander = await _cast(env)
    async with _two_apps(env) as apps, _http(apps.app_a) as client:
        on_a = _Stream(apps.app_a, target, "target@A")
        on_b = _Stream(apps.app_b, target, "target@B")
        other_b = _Stream(apps.app_b, bystander, "bystander@B")
        async with _streams(on_a, on_b, other_b):
            started = time.monotonic()
            response = await client.put(
                f"{_USERS_PATH}/{target.user_id}/permissions",
                headers=owner.headers,
                json={"revoked": [_DOWNLOADS_REQUEST]},
            )
            assert response.status_code == 204, response.text
            times = await _all_closed(started, on_a, on_b)
            _report("permissions", (on_a, on_b), times)
            assert max(times) < CLOSE_BUDGET_SECONDS
            _assert_terminal(on_a)
            _assert_terminal(on_b)
            await other_b.assert_still_open()

        # `/events` exige `downloads.request` y es el unico permiso revocable: al reconectar decide la base,
        # no el aviso. La sesion sigue valida (bootstrap 200) y, devuelto el permiso, el mismo token reconecta.
        denied = _Stream(apps.app_b, target, "target@B-denied")
        denied.call.start()
        await asyncio.wait_for(denied.call._task, CLOSE_BUDGET_SECONDS)  # type: ignore[arg-type]
        assert denied.call.status == 403
        assert (await client.get("/api/v1/me/bootstrap", headers=target.headers)).status_code == 200
        regrant = await client.put(
            f"{_USERS_PATH}/{target.user_id}/permissions", headers=owner.headers, json={"revoked": []}
        )
        assert regrant.status_code == 204, regrant.text
        again = _Stream(apps.app_b, target, "target@B-reconnect")
        async with _streams(again):  # `open` exige `hello`
            await again.assert_still_open(0.5)


# ---------------------------------------------------------------------------
# 3. Revocar UNA sesion cierra sólo el stream de esa sesion; la otra recibe el evento.
# ---------------------------------------------------------------------------
async def _two_sessions(env: _Env, target: _Account) -> _Account:
    session_id, token, _ = await _insert_session(env, target.user_id, with_refresh=True)
    return _Account(target.user_id, target.username, session_id, token)


async def test_revoking_one_session_closes_only_that_sessions_streams(env: _Env) -> None:
    _, target, bystander = await _cast(env)
    second = await _two_sessions(env, target)
    async with _two_apps(env) as apps, _http(apps.app_a) as client:
        first_a = _Stream(apps.app_a, target, "session1@A")
        second_a = _Stream(apps.app_a, second, "session2@A")
        second_b = _Stream(apps.app_b, second, "session2@B")
        other_b = _Stream(apps.app_b, bystander, "bystander@B")
        async with _streams(first_a, second_a, second_b, other_b):
            started = time.monotonic()
            response = await client.delete(f"{_SESSIONS_PATH}/{second.session_id}", headers=target.headers)
            assert response.status_code == 204, response.text
            times = await _all_closed(started, second_a, second_b)
            _report("revoke-one", (second_a, second_b), times)
            assert max(times) < CLOSE_BUDGET_SECONDS
            _assert_terminal(second_a)
            _assert_terminal(second_b)
            event = await first_a.next_event("session.revoked")
            assert event["session_id"] == str(second.session_id)
            await first_a.assert_still_open()
            await other_b.assert_still_open()
            assert not [n for n, _ in other_b.events if n == "session.revoked"]


async def test_password_change_closes_the_other_sessions_stream_and_keeps_the_current_one(env: _Env) -> None:
    _, target, bystander = await _cast(env)
    second = await _two_sessions(env, target)
    async with _two_apps(env) as apps, _http(apps.app_a) as client:
        current_b = _Stream(apps.app_b, target, "session1@B")
        second_a = _Stream(apps.app_a, second, "session2@A")
        other_a = _Stream(apps.app_a, bystander, "bystander@A")
        async with _streams(current_b, second_a, other_a):
            started = time.monotonic()
            response = await client.post(
                "/api/v1/me/password",
                headers=target.headers,
                json={"current_password": _OLD_PASSWORD, "new_password": _NEW_PASSWORD},
            )
            assert response.status_code == 204, response.text
            times = await _all_closed(started, second_a)
            _report("password", (second_a,), times)
            assert max(times) < CLOSE_BUDGET_SECONDS
            _assert_terminal(second_a)
            event = await current_b.next_event("session.revoked")
            assert event["reason_code"] == "password_changed"
            await current_b.assert_still_open()
            await other_a.assert_still_open()


# ---------------------------------------------------------------------------
# 5. NOTIFY falsificado: nada se cierra; y un aviso real despues demuestra que la escucha no estaba sorda.
# ---------------------------------------------------------------------------
def _event_payload(user_id: uuid.UUID, session_id: uuid.UUID) -> str:
    return json.dumps(
        {
            "user_id": str(user_id),
            "type": "session.revoked",
            "session_id": str(session_id),
            "reason_code": "user_revoked",
        },
        separators=(",", ":"),
    )


async def test_forged_notifications_close_nothing(env: _Env) -> None:
    owner, target, bystander = await _cast(env)
    valid_disabled = json.dumps(
        {"user_id": str(target.user_id), "type": "account.status_changed", "status": "disabled"},
        separators=(",", ":"),
    )
    forged = {
        # El user_id del objetivo con la sesion de otro usuario: `close_session_streams` exige las dos.
        "session de otro usuario": _event_payload(target.user_id, bystander.session_id),
        # El user_id del otro con la sesion del objetivo.
        "usuario de otro": _event_payload(bystander.user_id, target.session_id),
        # Valido salvo por el tamano (> 400 bytes): se ignora entero.
        "demasiado grande": valid_disabled + " " * 500,
        "no es json": "{no es json",
        "tipo desconocido": json.dumps({"user_id": str(target.user_id), "type": "account.deleted"}),
        "campo sobrante": json.dumps(
            {"user_id": str(target.user_id), "type": "account.status_changed", "status": "disabled", "x": 1}
        ),
    }
    async with _two_apps(env) as apps, _http(apps.app_a) as client:
        on_a = _Stream(apps.app_a, target, "target@A")
        on_b = _Stream(apps.app_b, target, "target@B")
        other_a = _Stream(apps.app_a, bystander, "bystander@A")
        async with _streams(on_a, on_b, other_a):
            for label, payload in forged.items():
                assert len(payload.encode()) < 8000, label
                await _owner_sql(
                    env, "SELECT pg_notify(:channel, :payload)", {"channel": ACCOUNT_EVENTS_CHANNEL, "payload": payload}
                )
            for stream in (on_a, on_b, other_a):
                await stream.assert_still_open()
            # Control: un cambio real despues sigue cerrando (la escucha vive y los avisos de arriba no la rompieron).
            started = time.monotonic()
            response = await client.post(f"{_USERS_PATH}/{target.user_id}/disable", headers=owner.headers)
            assert response.status_code in (200, 204), response.text
            times = await _all_closed(started, on_a, on_b)
            _report("forged-then-real-disable", (on_a, on_b), times)
            await other_a.assert_still_open()


async def test_a_well_formed_status_notice_alone_closes_every_stream_of_that_user(env: _Env) -> None:
    """Desactivar tambien revoca sesiones (`session.revoked`), asi que el caso 1 no aisla la via de usuario
    (`close_user_streams`). Un aviso bien formado sin cambio en la base la ejercita sola: cierra (el cliente
    reabre y decide la base) y no toca a otro usuario."""
    _, target, bystander = await _cast(env)
    payload = json.dumps(
        {"user_id": str(target.user_id), "type": "account.status_changed", "status": "disabled"},
        separators=(",", ":"),
    )
    async with _two_apps(env) as apps:
        on_a = _Stream(apps.app_a, target, "target@A")
        on_b = _Stream(apps.app_b, target, "target@B")
        other_a = _Stream(apps.app_a, bystander, "bystander@A")
        async with _streams(on_a, on_b, other_a):
            started = time.monotonic()
            await _owner_sql(
                env, "SELECT pg_notify(:channel, :payload)", {"channel": ACCOUNT_EVENTS_CHANNEL, "payload": payload}
            )
            times = await _all_closed(started, on_a, on_b)
            _report("status-notice-only", (on_a, on_b), times)
            _assert_terminal(on_a)
            _assert_terminal(on_b)
            await other_a.assert_still_open()


# ---------------------------------------------------------------------------
# 6. Cerrar sesion en todas partes.
# ---------------------------------------------------------------------------
async def test_sign_out_everywhere_closes_every_sessions_stream(env: _Env) -> None:
    _, target, bystander = await _cast(env)
    second = await _two_sessions(env, target)
    async with _two_apps(env) as apps, _http(apps.app_a) as client:
        first_a = _Stream(apps.app_a, target, "session1@A")
        second_b = _Stream(apps.app_b, second, "session2@B")
        other_b = _Stream(apps.app_b, bystander, "bystander@B")
        async with _streams(first_a, second_b, other_b):
            started = time.monotonic()
            response = await client.post(
                f"{_SESSIONS_PATH}/revoke", headers=target.headers, json={"scope": "all"}
            )
            assert response.status_code == 200, response.text
            times = await _all_closed(started, first_a, second_b)
            _report("sign-out-everywhere", (first_a, second_b), times)
            assert max(times) < CLOSE_BUDGET_SECONDS
            _assert_terminal(first_a)
            _assert_terminal(second_b)
            await other_b.assert_still_open()
