"""Sondeo y purga de vinculaciones pendientes en el worker.

El SQL (`due_pending_users`, `expire_overdue`, `purge_finished_before`, los permisos de `melora_worker`)
no se ejerce aquí: lo cubre la integración contra `melora_ci`.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest

from melora.identity.lastfm_models import LastFmPendingOutcome
from melora.lastfm.link_service import (
    POLL_INTERVAL_SECONDS,
    LastFmLinkService,
)
from melora.lastfm.link_store import AttendStatus
from melora.lastfm.pacer import Priority
from melora.platform.config import LastFmCredentials
from melora.platform.field_encryption import FieldRef, encrypt_field
from melora.platform.keyring import Keyring, KeyPurpose
from melora.providers.lastfm_client import LastFmError, LastFmErrorKind, LastFmSession
from melora.worker import main as worker_main
from melora.worker.lastfm_link_poll import (
    FINISHED_RETENTION,
    MAX_PENDING_PER_TURN,
    LinkPoller,
    run_link_poll_loop,
)

_TOKEN = "PendingTokenDoNotLeak0123456789"
_SK = "SESSIONKEY-do-not-leak-0123456789"
_LASTFM_NAME = "SomeLastFmAccount"
_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes([9]) * 32})
_NOW = datetime(2026, 10, 29, 12, 0, tzinfo=UTC)


def _token_ciphertext(user_id: uuid.UUID) -> tuple[bytes, int]:
    ref = FieldRef("lastfm_link_pending", "token_ciphertext", str(user_id))
    return encrypt_field(_KEYRING, KeyPurpose.USER_SECRETS, ref, _TOKEN.encode())


class _Turn:
    def __init__(self, store: "_Store", user_id: uuid.UUID) -> None:
        self._store = store
        self._user_id = user_id
        ciphertext, version = _token_ciphertext(user_id)
        self.status = AttendStatus.LOCKED
        self.token_ciphertext = ciphertext
        self.token_key_version = version
        self.age_seconds = store.pending_age_seconds

    async def take_user_locks(self) -> bool:
        return self._store.locks_available

    async def complete(self, username, ciphertext, key_version) -> bool:
        self._store.completed.append(self._user_id)
        return True

    async def fail(self, outcome) -> None:
        self._store.failed.append((self._user_id, outcome))

    async def postpone(self, seconds) -> None:
        self._store.postponed.append((self._user_id, seconds))


class _Store:
    def __init__(self) -> None:
        self.pending_age_seconds = 0.0
        self.locks_available = True
        self.due: list[uuid.UUID] = []
        self.expired: list[uuid.UUID] = []
        self.completed: list[uuid.UUID] = []
        self.failed: list[tuple[uuid.UUID, LastFmPendingOutcome]] = []
        self.postponed: list[tuple[uuid.UUID, float]] = []
        self.due_limits: list[int] = []
        self.purge_cutoffs: list[datetime] = []
        self.purged_count = 0
        self.expire_error: Exception | None = None
        self.purge_error: Exception | None = None

    async def due_pending_users(self, limit: int) -> list[uuid.UUID]:
        self.due_limits.append(limit)
        return list(self.due)

    async def expire_overdue(self) -> list[uuid.UUID]:
        if self.expire_error is not None:
            raise self.expire_error
        return list(self.expired)

    async def purge_finished_before(self, cutoff: datetime) -> int:
        self.purge_cutoffs.append(cutoff)
        if self.purge_error is not None:
            raise self.purge_error
        return self.purged_count

    @asynccontextmanager
    async def attend_pending(self, user_id, session_id):
        yield _Turn(self, user_id)


class _Gateway:
    """`outcomes[user]`: una `LastFmError` o `Exception` para lanzar; ausente = sesión válida."""

    def __init__(self) -> None:
        self.error: Exception | None = None
        self.calls = 0

    def get_token(self) -> str:
        return _TOKEN

    def get_session(self, token: str) -> LastFmSession:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return LastFmSession(session_key=_SK, username=_LASTFM_NAME)

    def authorize_url(self, token: str) -> str:
        return "https://example.invalid/"


class _Grant:
    def __init__(self, granted: bool) -> None:
        self._granted = granted
        self.released = False

    def __bool__(self) -> bool:
        return self._granted

    def release_unused(self) -> None:
        self.released = True


class _Pacer:
    """Doble de `LastFmPacer`: concede o niega según `granted` y anota la clase pedida."""

    def __init__(self) -> None:
        self.granted = True
        self.grants: list[_Grant] = []
        self.priorities: list[Priority] = []
        self.failures: list[Exception] = []  # una por llamada a `permit`, en orden

    @asynccontextmanager
    async def permit(self, priority: Priority):  # noqa: ANN201
        self.priorities.append(priority)
        if self.failures:
            raise self.failures.pop(0)
        grant = _Grant(self.granted)
        self.grants.append(grant)
        yield grant


class _World:
    def __init__(self) -> None:
        self.store = _Store()
        self.gateway = _Gateway()
        self.pacer = _Pacer()
        self.changes: list[tuple[uuid.UUID, str]] = []

        async def on_changed(user_id, hint) -> None:
            self.changes.append((user_id, hint))

        service = LastFmLinkService(
            self.store,  # type: ignore[arg-type]
            lambda: _KEYRING,
            lambda: LastFmCredentials(api_key="K", shared_secret="S"),
            lambda: None,
            lambda credentials, public_url: self.gateway,
        )
        self.poller = LinkPoller(
            self.store,  # type: ignore[arg-type]
            service,
            self.gateway,
            self.pacer,
            on_changed=on_changed,
            clock=lambda: _NOW,
        )


async def test_un_14_con_pendiente_reciente_reprograma_a_cinco_segundos_y_no_avisa() -> None:
    world = _World()
    user = uuid.uuid4()
    world.store.due = [user]
    world.gateway.error = LastFmError(LastFmErrorKind.NOT_YET_AUTHORIZED, 14)

    await world.poller.run_turn()

    assert world.store.postponed == [(user, 5)]
    assert world.store.completed == []
    assert world.changes == []


async def test_un_14_con_pendiente_de_mas_de_cinco_minutos_reprograma_a_treinta_segundos() -> None:
    world = _World()
    user = uuid.uuid4()
    world.store.due = [user]
    world.store.pending_age_seconds = 5 * 60 + 1
    world.gateway.error = LastFmError(LastFmErrorKind.NOT_YET_AUTHORIZED, 14)

    await world.poller.run_turn()

    assert world.store.postponed == [(user, 30)]
    assert POLL_INTERVAL_SECONDS == 30
    assert world.store.completed == []
    assert world.changes == []


async def test_exito_vincula_y_avisa_linked() -> None:
    world = _World()
    user = uuid.uuid4()
    world.store.due = [user]

    await world.poller.run_turn()

    assert world.store.completed == [user]
    assert world.changes == [(user, "linked")]


async def test_sin_permiso_p0_no_se_llama_a_last_fm_y_el_pendiente_sigue_vencido() -> None:
    world = _World()
    user = uuid.uuid4()
    world.store.due = [user]
    world.pacer.granted = False

    await world.poller.run_turn()

    assert world.pacer.priorities == [Priority.P0]
    assert world.gateway.calls == 0
    assert world.store.completed == [] and world.store.postponed == [] and world.changes == []


async def test_un_fallo_del_permiso_no_deja_sin_turno_a_los_demas() -> None:
    world = _World()
    first, second = uuid.uuid4(), uuid.uuid4()
    world.store.due = [first, second]
    world.pacer.failures = [RuntimeError("read_rate roto")]

    await world.poller.run_turn()

    assert world.store.completed == [second]


async def test_un_cerrojo_ocupado_devuelve_el_permiso_y_se_registra_como_aviso(
    caplog: pytest.LogCaptureFixture,
) -> None:
    world = _World()
    user = uuid.uuid4()
    world.store.due = [user]
    world.store.locks_available = False

    with caplog.at_level(logging.WARNING):
        await world.poller.run_turn()

    assert world.gateway.calls == 0
    assert [grant.released for grant in world.pacer.grants] == [True]
    assert world.store.completed == [] and world.changes == []
    busy = [record for record in caplog.records if "lock_busy" in record.getMessage()]
    assert [record.levelno for record in busy] == [logging.WARNING]
    assert not any(record.levelno >= logging.ERROR for record in caplog.records)


async def test_el_turno_pide_como_mucho_diez_pendientes() -> None:
    world = _World()
    await world.poller.run_turn()
    assert world.store.due_limits == [MAX_PENDING_PER_TURN] == [10]


async def test_el_rechazo_de_la_instancia_es_terminal_y_avisa_failed() -> None:
    world = _World()
    user = uuid.uuid4()
    world.store.due = [user]
    world.gateway.error = LastFmError(LastFmErrorKind.INSTANCE_REJECTED, 10)

    await world.poller.run_turn()

    assert world.store.failed == [(user, LastFmPendingOutcome.PROVIDER_ERROR)]
    assert world.changes == [(user, "failed")]


async def test_lastfm_no_disponible_no_es_terminal_y_no_corta_a_los_demas() -> None:
    world = _World()
    first, second = uuid.uuid4(), uuid.uuid4()
    world.store.due = [first, second]
    errors = [LastFmError(LastFmErrorKind.UNAVAILABLE), None]

    def get_session(token: str) -> LastFmSession:
        error = errors.pop(0)
        if error is not None:
            raise error
        return LastFmSession(session_key=_SK, username=_LASTFM_NAME)

    world.gateway.get_session = get_session  # type: ignore[method-assign]

    await world.poller.run_turn()

    assert world.store.failed == []
    assert world.store.completed == [second]
    assert world.changes == [(second, "linked")]


async def test_los_caducados_se_anuncian_como_failed() -> None:
    world = _World()
    user = uuid.uuid4()
    world.store.expired = [user]

    await world.poller.run_turn()

    assert world.changes == [(user, "failed")]


async def test_la_purga_corta_exactamente_a_las_24_horas() -> None:
    world = _World()
    world.store.purged_count = 3

    await world.poller.run_turn()

    assert FINISHED_RETENTION == timedelta(hours=24)
    assert world.store.purge_cutoffs == [_NOW - timedelta(hours=24)]


async def test_un_paso_roto_no_impide_los_siguientes() -> None:
    world = _World()
    user = uuid.uuid4()
    world.store.due = [user]
    world.store.expire_error = RuntimeError("boom")

    await world.poller.run_turn()

    assert world.store.completed == [user]
    assert len(world.store.purge_cutoffs) == 1


async def test_un_fallo_de_un_usuario_no_deja_sin_turno_a_los_demas() -> None:
    world = _World()
    first, second = uuid.uuid4(), uuid.uuid4()
    world.store.due = [first, second]
    outcomes = [RuntimeError("kaput"), None]

    def get_session(token: str) -> LastFmSession:
        outcome = outcomes.pop(0)
        if outcome is not None:
            raise outcome
        return LastFmSession(session_key=_SK, username=_LASTFM_NAME)

    world.gateway.get_session = get_session  # type: ignore[method-assign]

    await world.poller.run_turn()

    assert world.store.completed == [second]


async def test_nada_sensible_llega_a_los_logs(caplog: pytest.LogCaptureFixture) -> None:
    world = _World()
    user = uuid.uuid4()
    world.store.due = [user]
    world.store.expire_error = RuntimeError(f"SQL [parameters: {_TOKEN} {_SK} {_LASTFM_NAME}]")
    world.store.purge_error = RuntimeError(f"SQL [parameters: {_TOKEN} {_SK} {_LASTFM_NAME}]")
    world.gateway.error = RuntimeError(f"{_TOKEN} {_SK} {_LASTFM_NAME}")

    with caplog.at_level(logging.DEBUG):
        await world.poller.run_turn()
        world.gateway.error = None
        await world.poller.run_turn()

    assert caplog.records, "la prueba no vería nada si no se registrara ningún fallo"
    for secret in (_TOKEN, _SK, _LASTFM_NAME):
        assert secret not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


async def test_el_bucle_sigue_tras_un_turno_roto_y_para_con_el_evento() -> None:
    stop = asyncio.Event()
    turns = 0
    pauses: list[float] = []

    async def run_turn() -> None:
        nonlocal turns
        turns += 1
        if turns == 1:
            raise RuntimeError("primer turno roto")

    async def pause(stop_event: asyncio.Event, seconds: float) -> None:
        pauses.append(seconds)
        if turns >= 3:
            stop_event.set()

    await asyncio.wait_for(run_link_poll_loop(stop, run_turn=run_turn, pause=pause), timeout=5)

    assert turns == 3
    assert pauses == [5.0, 5.0, 5.0]


async def test_el_bucle_no_arranca_turnos_si_ya_esta_parado() -> None:
    stop = asyncio.Event()
    stop.set()
    called = False

    async def run_turn() -> None:
        nonlocal called
        called = True

    await asyncio.wait_for(run_link_poll_loop(stop, run_turn=run_turn), timeout=5)

    assert called is False


def test_sin_credenciales_de_lastfm_el_worker_no_arranca_el_sondeo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker_main, "load_lastfm_credentials", lambda: None)

    loops = worker_main._lastfm_poll_loops(object(), asyncio.Event(), object())  # type: ignore[arg-type]

    assert loops == []


async def test_con_credenciales_el_worker_arranca_un_bucle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        worker_main, "load_lastfm_credentials", lambda: LastFmCredentials(api_key="K", shared_secret="S")
    )
    monkeypatch.setattr(worker_main, "load_public_url", lambda: None)
    stop = asyncio.Event()
    stop.set()

    loops = worker_main._lastfm_poll_loops(object(), stop, object())  # type: ignore[arg-type]
    # Sondeo y purga del outbox; la purga no necesita la puerta.
    assert len(loops) == 2
    for loop in loops:
        await loop

    # Con la puerta, además, el que envía scrobbles, el que lee señales y la contabilidad horaria.
    loops = worker_main._lastfm_poll_loops(object(), stop, object(), None, object())  # type: ignore[arg-type]
    assert len(loops) == 5
    for loop in loops:
        await loop
