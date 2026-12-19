"""Servicio y rutas de vinculación con Last.fm, con dobles del cliente y del almacén.

El SQL (bloqueo `FOR UPDATE SKIP LOCKED`, el UNIQUE de la cuenta, el `INSERT ... WHERE NOT EXISTS`)
no se ejerce aquí: lo cubre la integración T-b contra `melora_ci`. Aquí se comprueba la lógica del
servicio, la traducción HTTP y que nada de Last.fm llegue a una respuesta ni a un log.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI

from melora.audit.entry import AuditAction, AuditActor, ChangeSummary, SummaryKey
from melora.audit.lastfm_audit import link_failed_entry, linked_entry, unlinked_entry
from melora.identity.lastfm_models import LastFmLinkStatus, LastFmPendingOutcome
from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission, Role
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.lastfm_link import build_lastfm_link_router
from melora.lastfm import link_service
from melora.lastfm.link_service import (
    LastFmLinkService,
    lastfm_server_features,
)
from melora.lastfm.link_store import (
    AttendStatus,
    LastFmLinkStore,
    LinkRow,
    LinkSnapshot,
    PendingRow,
    PublishedReadiness,
    SyncNowRefusal,
    SyncNowResult,
)
from melora.lastfm.loved_sync_status import LOVED_SYNC_NOT_STARTED, LovedSyncStatus, sync_now_wait_seconds
from melora.platform.config import LastFmCredentials
from melora.platform.field_encryption import FieldRef, decrypt_field
from melora.platform.keyring import Keyring, KeyPurpose
from melora.providers.lastfm_client import LastFmError, LastFmErrorKind, LastFmSession

_BASE = "/api/v1/me/integrations/lastfm"
_TOKEN = "TOKENtokenTOKEN1234567890abcdef"
_SK = "SESSIONKEY-do-not-leak-0123456789"
_LASTFM_NAME = "Some_LastFm_Person"
_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes([5]) * 32})
_CREDENTIALS = LastFmCredentials(api_key="APIKEY", shared_secret="SHAREDSECRET")
_PUBLIC_URL = "http://192.168.1.10:8000"
_NOW = datetime(2026, 10, 29, 12, 0, tzinfo=UTC)
_USER = uuid.uuid4()
_OTHER = uuid.uuid4()


class _FakeGateway:
    def __init__(self) -> None:
        self.token_error: LastFmError | None = None
        self.session_error: LastFmError | None = None
        self.session_calls = 0
        self.username = _LASTFM_NAME

    def get_token(self) -> str:
        if self.token_error:
            raise self.token_error
        return _TOKEN

    def get_session(self, token: str) -> LastFmSession:
        self.session_calls += 1
        if self.session_error:
            raise self.session_error
        return LastFmSession(session_key=_SK, username=self.username)

    def authorize_url(self, token: str) -> str:
        return f"https://www.last.fm/api/auth/?api_key=APIKEY&token={token}"


class _FakeTurn:
    def __init__(self, store: "_FakeStore", user_id, status, ct=None, ver=None, age=None) -> None:
        self._store = store
        self.age_seconds = age
        self._user = user_id
        self.status = status
        self.token_ciphertext = ct
        self.token_key_version = ver

    async def take_user_locks(self) -> bool:
        self._store.lock_attempts += 1
        return self._store.locks_available

    async def complete(self, username, ciphertext, key_version) -> bool:
        self._store.complete_attempts.append(ciphertext)
        for user, link in self._store.links.items():
            if user != self._user and link["username"].lower() == username.lower():
                return False
        self._store.links[self._user] = {
            "username": username, "ciphertext": ciphertext, "version": key_version,
            "status": LastFmLinkStatus.LINKED,
        }
        self._store.pending.pop(self._user, None)
        self._store.audit.append(("lastfm.linked", self._user))
        return True

    async def fail(self, outcome) -> None:
        self._store.pending[self._user] = {"outcome": outcome, "live": False, "ct": None, "ver": None}
        self._store.audit.append(("lastfm.link_failed", self._user, outcome))

    async def postpone(self, seconds) -> None:
        self._store.postponed.append(seconds)


class _FakeStore:
    def __init__(self) -> None:
        self.links: dict[uuid.UUID, dict] = {}
        self.pending: dict[uuid.UUID, dict] = {}
        self.audit: list[tuple] = []
        self.busy: set[uuid.UUID] = set()
        self.postponed: list[float] = []
        self.complete_attempts: list[bytes] = []
        self.lock_attempts = 0
        self.locks_available = True
        self.token_hashes: dict[uuid.UUID, bytes] = {}
        self.rolled_back = False
        self.readiness: dict[uuid.UUID, PublishedReadiness] = {}
        self.loved_sync: dict[uuid.UUID, LovedSyncStatus] = {}
        self.sync_now_calls: list[uuid.UUID] = []
        self.sync_now_results: dict[uuid.UUID, SyncNowResult] = {}

    async def load_snapshot(self, user_id, *, pro_required: bool = False) -> LinkSnapshot:
        link = self.links.get(user_id)
        pending = self.pending.get(user_id)
        # Como el almacén real: sin vínculo `None`; vinculado sin fila de sync, «aún no ha empezado».
        loved_sync = None if link is None else self.loved_sync.get(user_id, LOVED_SYNC_NOT_STARTED)
        return LinkSnapshot(
            loved_sync=loved_sync,
            readiness=self.readiness.get(user_id),
            link=None if link is None else LinkRow(link["username"], _NOW, link["status"]),
            pending=None
            if pending is None
            else PendingRow(
                outcome=pending.get("outcome"),
                expires_at=_NOW + timedelta(minutes=60),
                is_live=pending["live"],
                token_ciphertext=pending["ct"],
                token_key_version=pending["ver"],
            ),
        )

    async def retry_unconfirmed(self, user_id) -> None:
        return None

    async def request_loved_sync_now(self, user_id) -> SyncNowResult:
        self.sync_now_calls.append(user_id)
        if user_id not in self.links:
            return SyncNowResult(SyncNowRefusal.NOT_LINKED)
        if self.links[user_id]["status"] is not LastFmLinkStatus.LINKED:
            return SyncNowResult(SyncNowRefusal.AUTH_ERROR)
        result = self.sync_now_results.get(user_id, SyncNowResult(None))
        if result.refusal is None:
            self.loved_sync[user_id] = LovedSyncStatus("syncing", None, 3, 3, 0, 0, 0, 0, None, _NOW + timedelta(minutes=5))
        return result

    async def replace_pending(self, user_id, token_hash, ciphertext, key_version) -> bool:
        link = self.links.get(user_id)
        if link and link["status"] is LastFmLinkStatus.LINKED:
            return False
        self.token_hashes[user_id] = token_hash
        self.pending[user_id] = {"outcome": None, "live": True, "ct": ciphertext, "ver": key_version}
        return True

    async def delete_pending(self, user_id) -> bool:
        return self.pending.pop(user_id, None) is not None

    async def unlink(self, user_id, session_id) -> bool:
        had_link = self.links.pop(user_id, None) is not None
        had_pending = self.pending.pop(user_id, None) is not None
        if had_link:
            self.audit.append(("lastfm.unlinked", user_id))
        return had_link or had_pending

    @asynccontextmanager
    async def attend_pending(self, user_id, session_id):
        pending = self.pending.get(user_id)
        try:
            if pending is None or not pending["live"]:
                yield _FakeTurn(self, user_id, AttendStatus.NO_PENDING)
            elif user_id in self.busy:
                yield _FakeTurn(self, user_id, AttendStatus.BUSY)
            else:
                yield _FakeTurn(
                    self, user_id, AttendStatus.LOCKED, pending["ct"], pending["ver"],
                    pending.get("age", 0.0),
                )
        except BaseException:
            # Una excepción que sale del turno deshace la transacción real: lo aplazado se pierde.
            self.rolled_back = True
            raise


class _FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id, role) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


class _World:
    def __init__(self, *, configured: bool = True, public_url: str | None = _PUBLIC_URL) -> None:
        self.store = _FakeStore()
        self.gateway = _FakeGateway()
        self.changes: list[tuple[uuid.UUID, str]] = []
        self.configured = configured
        self.public_url = public_url
        self.limiters = (
            RefreshSessionRateLimiter(limit_per_minute=100),
            RefreshSessionRateLimiter(limit_per_minute=100),
        )
        self.permissions: frozenset[Permission] = frozenset()
        self.user = _USER
        self.loved_sync_notifications: list[uuid.UUID] = []
        self.loved_sync_notify_fails = False

    @property
    def service(self) -> LastFmLinkService:
        async def on_changed(user_id, hint) -> None:
            self.changes.append((user_id, hint))

        async def on_loved_sync_changed(user_id) -> None:
            if self.loved_sync_notify_fails:
                raise OSError("pg_notify down")
            self.loved_sync_notifications.append(user_id)

        return LastFmLinkService(
            self.store,  # type: ignore[arg-type]
            lambda: _KEYRING,
            lambda: _CREDENTIALS if self.configured else None,
            lambda: self.public_url,
            lambda credentials, public_url: self.gateway,
            on_changed=on_changed,
            on_loved_sync_changed=on_loved_sync_changed,
        )

    def client(self) -> httpx.AsyncClient:
        app = FastAPI()
        app.include_router(
            build_lastfm_link_router(
                self.service,
                _FakePermissionStore(self.permissions),  # type: ignore[arg-type]
                *self.limiters,
            )
        )
        session = AuthenticatedSession(
            user_id=self.user, session_id=uuid.uuid4(), role="listener", remember_device=False
        )
        app.dependency_overrides[require_session] = lambda: session
        install_error_handlers(app)
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        )


_ALL_KEYS = {"state", "username", "linked_at", "pending", "last_failure", "instance", "manage_apps_url", "scrobbling", "personalization", "loved_sync"}
_LOVED_SYNC_KEYS = {
    "state", "paused_reason", "total", "added", "pending", "needs_pick", "not_found", "failed",
    "last_synced_at", "sync_now_available_at",
}


async def _start(world: _World) -> httpx.Response:
    async with world.client() as client:
        return await client.post(_BASE + "/link")


async def _confirm(world: _World) -> httpx.Response:
    async with world.client() as client:
        return await client.post(_BASE + "/link/confirm")


async def _get(world: _World) -> httpx.Response:
    async with world.client() as client:
        return await client.get(_BASE)


def _store_pending_live(world: _World, user=_USER, age_seconds: float = 0.0) -> None:
    from melora.platform.field_encryption import encrypt_field

    ct, ver = encrypt_field(
        _KEYRING, KeyPurpose.USER_SECRETS,
        FieldRef("lastfm_link_pending", "token_ciphertext", str(user)), _TOKEN.encode(),
    )
    world.store.pending[user] = {
        "outcome": None, "live": True, "ct": ct, "ver": ver, "age": age_seconds,
    }


def _store_link(world: _World, user, name: str, status=LastFmLinkStatus.LINKED) -> None:
    world.store.links[user] = {"username": name, "ciphertext": b"x", "version": 1, "status": status}


# --- Estado -----------------------------------------------------------------------------


async def test_estado_sin_credenciales_es_not_configured_con_todas_las_claves() -> None:
    world = _World(configured=False)
    response = await _get(world)
    body = response.json()
    assert response.status_code == 200
    assert set(body) == _ALL_KEYS
    assert body["state"] == "not_configured"
    assert body["username"] is None and body["linked_at"] is None and body["pending"] is None
    assert body["last_failure"] is None
    assert body["instance"] == {"state": "not_configured", "missing_settings": None, "pro_required": False}
    assert body["manage_apps_url"] == "https://www.last.fm/settings/applications"


_NOT_LINKED_PERSONALIZATION = {"state": "insufficient", "reason_code": "not_linked", "evaluated_at": None}


async def test_personalization_sin_vinculo_es_insufficient_not_linked_aunque_haya_fila() -> None:
    world = _World()
    world.store.readiness[_USER] = PublishedReadiness("warming", "warming", _NOW)
    assert (await _get(world)).json()["personalization"] == _NOT_LINKED_PERSONALIZATION
    assert (await _get(_World(configured=False))).json()["personalization"] == _NOT_LINKED_PERSONALIZATION


async def test_personalization_con_vinculo_y_sin_fila_es_insufficient_signals() -> None:
    world = _World()
    _store_link(world, _USER, _LASTFM_NAME)
    body = (await _get(world)).json()
    assert body["personalization"] == {
        "state": "insufficient", "reason_code": "insufficient_signals", "evaluated_at": None,
    }
    _store_link(world, _USER, _LASTFM_NAME, LastFmLinkStatus.AUTH_ERROR)
    assert (await _get(world)).json()["personalization"]["reason_code"] == "insufficient_signals"


async def test_personalization_con_fila_publica_exactamente_tres_claves_y_nada_mas() -> None:
    world = _World()
    _store_link(world, _USER, _LASTFM_NAME)
    world.store.readiness[_USER] = PublishedReadiness("warming", "warming", _NOW)
    personalization = (await _get(world)).json()["personalization"]
    assert personalization == {
        "state": "warming", "reason_code": "warming", "evaluated_at": "2026-10-29T12:00:00.000000Z",
    }


async def test_personalization_sirve_ready_tal_cual() -> None:
    """`ready` sólo lo publica `publish_state` con un mix; la lectura no lo rehace."""
    world = _World()
    _store_link(world, _USER, _LASTFM_NAME)
    world.store.readiness[_USER] = PublishedReadiness("ready", "ready", _NOW)
    personalization = (await _get(world)).json()["personalization"]
    assert personalization["state"] == "ready"
    assert personalization["reason_code"] == "ready"


async def test_personalization_es_del_usuario_de_la_sesion() -> None:
    world = _World()
    _store_link(world, _USER, _LASTFM_NAME)
    world.store.readiness[_OTHER] = PublishedReadiness("warming", "warming", _NOW)
    assert (await _get(world)).json()["personalization"]["state"] == "insufficient"


async def test_loved_sync_sin_vinculo_es_null() -> None:
    world = _World()
    world.store.loved_sync[_USER] = LOVED_SYNC_NOT_STARTED
    assert (await _get(world)).json()["loved_sync"] is None
    assert (await _get(_World(configured=False))).json()["loved_sync"] is None


async def test_loved_sync_vinculado_sin_fila_de_sync_es_importing_con_ceros_y_todas_las_claves() -> None:
    world = _World()
    _store_link(world, _USER, _LASTFM_NAME)
    assert (await _get(world)).json()["loved_sync"] == {
        "state": "importing", "paused_reason": None, "total": 0, "added": 0, "pending": 0,
        "needs_pick": 0, "not_found": 0, "failed": 0, "last_synced_at": None, "sync_now_available_at": None,
    }


async def test_loved_sync_vinculado_publica_todas_las_claves_con_fechas_de_contrato() -> None:
    world = _World()
    _store_link(world, _USER, _LASTFM_NAME)
    world.store.loved_sync[_USER] = LovedSyncStatus(
        state="paused", paused_reason="lastfm_unreachable", total=61, added=50, pending=4, needs_pick=3,
        not_found=2, failed=2, last_synced_at=_NOW, sync_now_available_at=_NOW + timedelta(minutes=5),
    )
    loved_sync = (await _get(world)).json()["loved_sync"]
    assert set(loved_sync) == _LOVED_SYNC_KEYS
    assert loved_sync["last_synced_at"] == "2026-10-29T12:00:00.000000Z"
    assert loved_sync["sync_now_available_at"] == "2026-10-29T12:05:00.000000Z"
    assert (loved_sync["state"], loved_sync["paused_reason"], loved_sync["total"], loved_sync["failed"]) == (
        "paused", "lastfm_unreachable", 61, 2,
    )


async def test_loved_sync_es_del_usuario_de_la_sesion() -> None:
    world = _World()
    _store_link(world, _USER, _LASTFM_NAME)
    world.store.loved_sync[_OTHER] = LovedSyncStatus("up_to_date", None, 9, 9, 0, 0, 0, 0, _NOW, None)
    assert (await _get(world)).json()["loved_sync"]["total"] == 0


async def test_las_cuatro_rutas_que_devuelven_estado_llevan_personalization() -> None:
    world = _World()
    started = await _start(world)
    assert started.json()["personalization"] == _NOT_LINKED_PERSONALIZATION
    confirmed = await _confirm(world)
    assert confirmed.json()["personalization"]["reason_code"] == "insufficient_signals"
    async with world.client() as client:
        retried = await client.post(_BASE + "/scrobbles/retry")
    assert retried.status_code == 200
    assert set(retried.json()) == _ALL_KEYS


async def _sync_now(world: _World) -> httpx.Response:
    async with world.client() as client:
        return await client.post(_BASE + "/loved-sync")


async def test_sync_now_acepta_con_202_y_el_bloque_ya_en_syncing() -> None:
    world = _World()
    world.store.links[_USER] = {"username": _LASTFM_NAME, "status": LastFmLinkStatus.LINKED}
    response = await _sync_now(world)
    assert response.status_code == 202
    assert set(response.json()) == _ALL_KEYS
    assert response.json()["loved_sync"]["state"] == "syncing"
    assert response.json()["loved_sync"]["sync_now_available_at"] == "2026-10-29T12:05:00.000000Z"
    assert world.store.sync_now_calls == [_USER]


async def test_sync_now_sin_vinculo_es_409_lastfm_not_linked() -> None:
    world = _World()
    response = await _sync_now(world)
    assert response.status_code == 409
    assert response.json()["code"] == "lastfm_not_linked"


async def test_sync_now_con_auth_error_es_409_lastfm_auth_error() -> None:
    world = _World()
    world.store.links[_USER] = {"username": _LASTFM_NAME, "status": LastFmLinkStatus.AUTH_ERROR}
    response = await _sync_now(world)
    assert response.status_code == 409
    assert response.json()["code"] == "lastfm_auth_error"
    assert world.loved_sync_notifications == []


async def test_sync_now_con_paused_se_acepta_y_el_cuerpo_sigue_diciendo_paused() -> None:
    world = _World()
    world.store.links[_USER] = {"username": _LASTFM_NAME, "status": LastFmLinkStatus.LINKED}
    world.store.loved_sync[_USER] = LovedSyncStatus("paused", "lastfm_unreachable", 3, 3, 0, 0, 0, 0, None, None)
    # El fake sólo pasa a `syncing` si no hay estado previo `paused`: aquí el almacén real lo deja en paused.
    original = world.store.request_loved_sync_now

    async def keeps_paused(user_id) -> SyncNowResult:
        result = await original(user_id)
        world.store.loved_sync[user_id] = LovedSyncStatus(
            "paused", "lastfm_unreachable", 3, 3, 0, 0, 0, 0, None, None
        )
        return result

    world.store.request_loved_sync_now = keeps_paused  # type: ignore[method-assign]
    response = await _sync_now(world)
    assert response.status_code == 202
    assert response.json()["loved_sync"]["state"] == "paused"


async def test_sync_now_aceptada_avisa_a_las_otras_sesiones() -> None:
    world = _World()
    world.store.links[_USER] = {"username": _LASTFM_NAME, "status": LastFmLinkStatus.LINKED}
    assert (await _sync_now(world)).status_code == 202
    assert world.loved_sync_notifications == [_USER]


async def test_sync_now_limitada_no_avisa() -> None:
    world = _World()
    world.store.links[_USER] = {"username": _LASTFM_NAME, "status": LastFmLinkStatus.LINKED}
    world.store.sync_now_results[_USER] = SyncNowResult(SyncNowRefusal.LIMITED, 10)
    assert (await _sync_now(world)).status_code == 429
    assert world.loved_sync_notifications == []


async def test_sync_now_si_el_aviso_falla_sigue_siendo_202() -> None:
    world = _World()
    world.store.links[_USER] = {"username": _LASTFM_NAME, "status": LastFmLinkStatus.LINKED}
    world.loved_sync_notify_fails = True
    response = await _sync_now(world)
    assert response.status_code == 202
    assert response.json()["loved_sync"]["state"] == "syncing"


async def test_sync_now_limitada_es_429_con_retry_after() -> None:
    world = _World()
    world.store.links[_USER] = {"username": _LASTFM_NAME, "status": LastFmLinkStatus.LINKED}
    world.store.sync_now_results[_USER] = SyncNowResult(SyncNowRefusal.LIMITED, 137)
    response = await _sync_now(world)
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "137"
    assert response.json()["code"] == "rate_limited"


async def test_sync_now_sin_base_es_503() -> None:
    world = _World()
    world.store.links[_USER] = {"username": _LASTFM_NAME, "status": LastFmLinkStatus.LINKED}

    async def broken(user_id) -> SyncNowResult:
        raise OSError("db down")

    world.store.request_loved_sync_now = broken  # type: ignore[method-assign]
    assert (await _sync_now(world)).status_code == 503


def test_sync_now_wait_seconds_cuenta_los_cinco_minutos() -> None:
    assert sync_now_wait_seconds(None, _NOW) == 0
    assert sync_now_wait_seconds(_NOW - timedelta(minutes=1), _NOW) == 240
    assert sync_now_wait_seconds(_NOW - timedelta(minutes=4, seconds=59, milliseconds=500), _NOW) == 1
    assert sync_now_wait_seconds(_NOW - timedelta(minutes=5), _NOW) == 0
    assert sync_now_wait_seconds(_NOW - timedelta(hours=2), _NOW) == 0


class _ScriptedResult:
    def __init__(self, row) -> None:
        self._row = row

    def scalar_one_or_none(self):
        return self._row[0] if self._row else None

    def first(self):
        return self._row


class _ScriptedConnection:
    """Responde por el SQL; anota qué sentencias se ejecutaron y con qué parámetros."""

    def __init__(self, link_status, sync_state) -> None:
        self._link_status = link_status
        self._sync_state = sync_state
        self.executed: list[tuple[str, dict]] = []

    async def execute(self, statement, params=None):
        sql = str(statement)
        self.executed.append((sql, params or {}))
        if "FROM lastfm_link " in sql:
            return _ScriptedResult(None if self._link_status is None else (self._link_status,))
        if "FROM lastfm_loved_sync" in sql:
            return _ScriptedResult(self._sync_state)
        return _ScriptedResult(None)


class _ScriptedEngine:
    def __init__(self, connection: _ScriptedConnection) -> None:
        self._connection = connection

    @asynccontextmanager
    async def begin(self):
        yield self._connection


def _store_with(link_status, sync_state) -> tuple[LastFmLinkStore, _ScriptedConnection]:
    connection = _ScriptedConnection(link_status, sync_state)
    return LastFmLinkStore(_ScriptedEngine(connection)), connection  # type: ignore[arg-type]


def _writes(connection: _ScriptedConnection) -> list[str]:
    return [sql for sql, _ in connection.executed if sql.lstrip().startswith(("INSERT", "UPDATE"))]


async def test_store_sync_now_limitada_dentro_de_cinco_minutos_no_escribe() -> None:
    store, connection = _store_with("linked", (_NOW - timedelta(minutes=2), _NOW))
    result = await store.request_loved_sync_now(_USER)
    assert result == SyncNowResult(SyncNowRefusal.LIMITED, 180)
    # Sólo asegura la fila (inocuo); no sella ni adelanta nada.
    assert len(_writes(connection)) == 1 and "ON CONFLICT DO NOTHING" in _writes(connection)[0]


async def test_store_sync_now_aceptada_sella_y_adelanta_solo_loved_incremental_del_usuario() -> None:
    store, connection = _store_with("linked", (_NOW - timedelta(minutes=6), _NOW))
    assert await store.request_loved_sync_now(_USER) == SyncNowResult(None)
    writes = _writes(connection)
    assert len(writes) == 3
    assert "ON CONFLICT DO NOTHING" in writes[0]
    assert "lastfm_loved_sync" in writes[1] and "sync_now_at = now()" in writes[1]
    assert "lastfm_signal_sync" in writes[2] and "'loved_incremental'" in writes[2]
    assert "loved_full" not in writes[2]
    assert all(params == {"user_id": _USER} for sql, params in connection.executed if sql in writes)


async def test_store_sync_now_sin_fila_de_sync_se_acepta() -> None:
    # La fila se asegura antes de leerla, así que el estado leído nunca es `None`: nunca sincronizó.
    store, connection = _store_with("linked", (None, None))
    assert await store.request_loved_sync_now(_USER) == SyncNowResult(None)
    assert len(_writes(connection)) == 3


async def test_store_sync_now_sin_vinculo_es_no_vinculado() -> None:
    store, connection = _store_with(None, (None, _NOW))
    assert await store.request_loved_sync_now(_USER) == SyncNowResult(SyncNowRefusal.NOT_LINKED)
    assert _writes(connection) == []


async def test_store_sync_now_con_auth_error_es_auth_error_y_no_escribe() -> None:
    store, connection = _store_with("auth_error", (None, _NOW))
    assert await store.request_loved_sync_now(_USER) == SyncNowResult(SyncNowRefusal.AUTH_ERROR)
    assert _writes(connection) == []


async def test_store_sync_now_asegura_la_fila_de_sync_antes_de_bloquearla() -> None:
    store, connection = _store_with("linked", (None, None))
    await store.request_loved_sync_now(_USER)
    statements = [sql for sql, _ in connection.executed]
    ensure = next(i for i, sql in enumerate(statements) if "ON CONFLICT DO NOTHING" in sql and "lastfm_loved_sync" in sql)
    lock = next(i for i, sql in enumerate(statements) if "FOR UPDATE" in sql and "lastfm_loved_sync" in sql)
    assert ensure < lock


async def test_missing_settings_solo_para_quien_administra_y_solo_nombres() -> None:
    world = _World(configured=False, public_url=None)
    world.permissions = frozenset({Permission.SERVER_SETTINGS_MANAGE})
    body = (await _get(world)).json()
    assert body["instance"]["missing_settings"] == [
        "MELORA_LASTFM_API_KEY", "MELORA_LASTFM_SHARED_SECRET", "MELORA_PUBLIC_URL",
    ]
    assert "APIKEY" not in str(body) and "SHAREDSECRET" not in str(body)


async def test_con_credenciales_pero_sin_url_publica_solo_falta_la_url() -> None:
    world = _World(public_url=None)
    world.permissions = frozenset({Permission.SERVER_SETTINGS_MANAGE})
    body = (await _get(world)).json()
    assert body["instance"] == {
        "state": "configured", "missing_settings": ["MELORA_PUBLIC_URL"], "pro_required": False,
    }


async def test_estado_configurado_sin_vinculo_es_not_linked() -> None:
    body = (await _get(_World())).json()
    assert set(body) == _ALL_KEYS and body["state"] == "not_linked"
    assert body["last_failure"] is None and body["instance"]["state"] == "configured"


async def test_un_vinculo_existente_se_muestra_aunque_se_quiten_las_variables() -> None:
    world = _World(configured=False)
    _store_link(world, _USER, _LASTFM_NAME)
    body = (await _get(world)).json()
    assert body["state"] == "linked" and body["username"] == _LASTFM_NAME
    assert body["linked_at"] is not None and body["pending"] is None


async def test_auth_error_se_muestra_con_el_nombre() -> None:
    world = _World()
    _store_link(world, _USER, _LASTFM_NAME, LastFmLinkStatus.AUTH_ERROR)
    body = (await _get(world)).json()
    assert body["state"] == "auth_error" and body["username"] == _LASTFM_NAME


async def test_pendiente_vivo_lleva_la_url_de_autorizacion_y_callback_disponible() -> None:
    world = _World()
    _store_pending_live(world)
    body = (await _get(world)).json()
    assert body["state"] == "pending" and body["username"] is None
    assert body["pending"]["authorize_url"].endswith("token=" + _TOKEN)
    assert body["pending"]["callback_available"] is True
    assert body["pending"]["expires_at"].endswith("Z")


async def test_sin_url_publica_el_callback_no_esta_disponible() -> None:
    world = _World(public_url=None)
    _store_pending_live(world)
    assert (await _get(world)).json()["pending"]["callback_available"] is False


async def test_pendiente_caducado_se_lee_como_not_linked_expired() -> None:
    world = _World()
    world.store.pending[_USER] = {"outcome": None, "live": False, "ct": b"x", "ver": 1}
    body = (await _get(world)).json()
    assert body["state"] == "not_linked" and body["last_failure"] == "expired"
    assert body["pending"] is None


@pytest.mark.parametrize("outcome", list(LastFmPendingOutcome))
async def test_un_fallo_terminal_sobrevive_a_la_relectura(outcome) -> None:
    world = _World()
    world.store.pending[_USER] = {"outcome": outcome, "live": False, "ct": None, "ver": None}
    body = (await _get(world)).json()
    assert body["state"] == "not_linked" and body["last_failure"] == outcome.value


# --- Iniciar ----------------------------------------------------------------------------


async def test_iniciar_responde_201_con_estado_pending_y_guarda_el_token_cifrado() -> None:
    world = _World()
    response = await _start(world)
    body = response.json()
    assert response.status_code == 201
    assert set(body) == _ALL_KEYS and body["state"] == "pending"
    assert body["pending"]["authorize_url"].endswith("token=" + _TOKEN)
    stored = world.store.pending[_USER]
    assert _TOKEN.encode() not in stored["ct"]
    plain = decrypt_field(
        _KEYRING, KeyPurpose.USER_SECRETS,
        FieldRef("lastfm_link_pending", "token_ciphertext", str(_USER)), stored["ct"], stored["ver"],
    )
    assert plain == _TOKEN.encode()
    assert world.store.token_hashes[_USER] == hashlib.sha256(_TOKEN.encode()).digest()
    assert world.changes == [(_USER, "pending")]


async def test_iniciar_sin_credenciales_es_409_not_configured() -> None:
    response = await _start(_World(configured=False))
    assert response.status_code == 409 and response.json()["code"] == "lastfm_not_configured"


async def test_iniciar_estando_linked_es_409_already_linked() -> None:
    world = _World()
    _store_link(world, _USER, _LASTFM_NAME)
    response = await _start(world)
    assert response.status_code == 409 and response.json()["code"] == "lastfm_already_linked"
    assert world.store.pending == {}


async def test_dm9_desde_auth_error_se_puede_volver_a_iniciar_sin_desvincular() -> None:
    world = _World()
    _store_link(world, _USER, _LASTFM_NAME, LastFmLinkStatus.AUTH_ERROR)
    response = await _start(world)
    assert response.status_code == 201
    assert _USER in world.store.links  # el vínculo antiguo sigue hasta que el nuevo tenga éxito


async def test_iniciar_sustituye_un_fallo_anterior() -> None:
    world = _World()
    world.store.pending[_USER] = {
        "outcome": LastFmPendingOutcome.REJECTED, "live": False, "ct": None, "ver": None,
    }
    assert (await _start(world)).json()["state"] == "pending"


@pytest.mark.parametrize(
    ("kind", "code"),
    [
        (LastFmErrorKind.UNAVAILABLE, "lastfm_unavailable"),
        (LastFmErrorKind.INSTANCE_REJECTED, "lastfm_instance_rejected"),
    ],
)
async def test_iniciar_con_last_fm_caido_o_clave_rechazada_es_502(kind, code) -> None:
    world = _World()
    world.gateway.token_error = LastFmError(kind)
    response = await _start(world)
    assert response.status_code == 502 and response.json()["code"] == code
    assert world.store.pending == {}


async def test_iniciar_respeta_el_tope_por_usuario() -> None:
    world = _World()
    world.limiters = (RefreshSessionRateLimiter(limit_per_minute=1), world.limiters[1])
    assert (await _start(world)).status_code == 201
    second = await _start(world)
    assert second.status_code == 429 and second.json()["code"] == "rate_limited"
    assert int(second.headers["Retry-After"]) >= 1


# --- Confirmar --------------------------------------------------------------------


async def test_confirmar_sin_pendiente_es_404() -> None:
    world = _World()
    response = await _confirm(world)
    assert response.status_code == 404 and response.json()["code"] == "lastfm_no_pending"
    assert world.gateway.session_calls == 0


async def test_confirmar_con_exito_vincula_y_guarda_la_sk_solo_cifrada() -> None:
    world = _World()
    _store_pending_live(world)
    response = await _confirm(world)
    body = response.json()
    assert response.status_code == 200
    assert body["state"] == "linked" and body["username"] == _LASTFM_NAME
    link = world.store.links[_USER]
    assert _SK.encode() not in link["ciphertext"]
    plain = decrypt_field(
        _KEYRING, KeyPurpose.USER_SECRETS,
        FieldRef("lastfm_link", "session_key_ciphertext", str(_USER)),
        link["ciphertext"], link["version"],
    )
    assert plain == _SK.encode()
    assert _SK not in response.text and _TOKEN not in response.text
    assert world.store.audit == [("lastfm.linked", _USER)]
    assert world.changes == [(_USER, "linked")]


async def test_confirmar_dm2_si_lo_atiende_otro_responde_pending_sin_llamar_a_last_fm() -> None:
    world = _World()
    _store_pending_live(world)
    world.store.busy.add(_USER)
    response = await _confirm(world)
    assert response.status_code == 200 and response.json()["state"] == "pending"
    assert world.gateway.session_calls == 0
    assert world.changes == []


async def test_confirmar_antes_de_autorizar_con_pendiente_reciente_sondea_cada_5_s() -> None:
    world = _World()
    _store_pending_live(world)
    world.gateway.session_error = LastFmError(LastFmErrorKind.NOT_YET_AUTHORIZED, 14)
    response = await _confirm(world)
    assert response.status_code == 200 and response.json()["state"] == "pending"
    assert world.store.postponed == [5]
    assert _USER not in world.store.links


async def test_confirmar_antes_de_autorizar_con_pendiente_de_mas_de_5_min_sondea_cada_30_s() -> None:
    world = _World()
    _store_pending_live(world, age_seconds=5 * 60 + 1)
    world.gateway.session_error = LastFmError(LastFmErrorKind.NOT_YET_AUTHORIZED, 14)
    response = await _confirm(world)
    assert response.status_code == 200 and response.json()["state"] == "pending"
    assert world.store.postponed == [30]


@pytest.mark.parametrize(
    ("kind", "outcome"),
    [
        (LastFmErrorKind.TOKEN_INVALID, "rejected"),
        (LastFmErrorKind.INSTANCE_REJECTED, "provider_error"),
    ],
)
async def test_confirmar_con_fallo_terminal_deja_not_linked_con_el_motivo(kind, outcome) -> None:
    world = _World()
    _store_pending_live(world)
    world.gateway.session_error = LastFmError(kind, 4)
    body = (await _confirm(world)).json()
    assert body["state"] == "not_linked" and body["last_failure"] == outcome
    assert world.store.audit == [("lastfm.link_failed", _USER, LastFmPendingOutcome(outcome))]
    assert world.changes == [(_USER, "failed")]


@pytest.mark.parametrize("code", [2, 3, 5, 6, 7, 27])
async def test_error_permanente_cierra_el_pendiente_sin_aplazar_y_registra_el_codigo(
    code, caplog
) -> None:
    world = _World()
    _store_pending_live(world)
    world.gateway.session_error = LastFmError(LastFmErrorKind.PERMANENT, code)
    with caplog.at_level("WARNING"):
        body = (await _confirm(world)).json()
    assert body["state"] == "not_linked" and body["last_failure"] == "provider_error"
    assert world.store.postponed == []
    assert f"code={code}" in caplog.text


async def test_confirmar_con_last_fm_caido_es_502_y_conserva_el_pendiente() -> None:
    world = _World()
    _store_pending_live(world)
    world.gateway.session_error = LastFmError(LastFmErrorKind.UNAVAILABLE)
    response = await _confirm(world)
    assert response.status_code == 502 and response.json()["code"] == "lastfm_unavailable"
    assert world.store.pending[_USER]["live"] is True and world.store.pending[_USER]["ct"] is not None
    assert world.store.audit == [] and world.changes == []


async def test_caida_aplaza_el_pendiente_y_lo_confirma_antes_de_propagar() -> None:
    world = _World()
    _store_pending_live(world)
    world.gateway.session_error = LastFmError(LastFmErrorKind.UNAVAILABLE)
    response = await _confirm(world)
    assert response.status_code == 502
    assert world.store.postponed == [link_service.UNAVAILABLE_BACKOFF_SECONDS]
    assert link_service.UNAVAILABLE_BACKOFF_SECONDS >= 30
    assert world.store.rolled_back is False  # la excepción sale después de cerrar el turno
    assert world.store.pending[_USER]["live"] is True


async def test_sin_las_claves_no_se_canjea_el_token_y_el_pendiente_queda_intacto() -> None:
    world = _World()
    _store_pending_live(world)
    world.store.locks_available = False
    response = await _confirm(world)
    assert response.status_code == 503
    assert world.store.lock_attempts == 1
    assert world.gateway.session_calls == 0
    assert world.store.complete_attempts == [] and world.store.postponed == []
    assert world.store.pending[_USER]["live"] is True and world.store.pending[_USER]["ct"] is not None
    assert world.store.audit == []


async def test_con_las_claves_se_canjea_una_vez_y_se_vincula() -> None:
    world = _World()
    _store_pending_live(world)
    response = await _confirm(world)
    assert response.status_code == 200
    assert world.store.lock_attempts == 1 and world.gateway.session_calls == 1
    assert _USER in world.store.links


async def test_plazo_total_vencido_es_unavailable_y_no_pierde_el_pendiente(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World()
    _store_pending_live(world)
    monkeypatch.setattr(link_service, "CALL_DEADLINE_SECONDS", 0.05)
    world.gateway.get_session = lambda token: time.sleep(0.5)  # type: ignore[method-assign]
    response = await _confirm(world)
    assert response.status_code == 502 and response.json()["code"] == "lastfm_unavailable"
    assert world.store.pending[_USER]["live"] is True and world.store.pending[_USER]["ct"] is not None
    assert world.store.links == {} and world.store.audit == []
    assert world.store.postponed == [link_service.UNAVAILABLE_BACKOFF_SECONDS]


async def test_la_plaza_sigue_ocupada_tras_vencer_el_plazo_hasta_que_el_hilo_acaba(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(link_service, "MAX_CONCURRENT_LASTFM_CALLS", 1)
    monkeypatch.setattr(link_service, "CALL_DEADLINE_SECONDS", 0.05)
    monkeypatch.setattr(link_service, "SLOT_WAIT_SECONDS", 0.05)
    service = _World().service
    release = threading.Event()
    calls: list[str] = []

    def hung() -> str:
        calls.append("hung")
        release.wait(5)
        return _TOKEN

    def quick() -> str:
        calls.append("quick")
        return _TOKEN

    try:
        with pytest.raises(link_service.LastFmUnavailableError):
            await service._call(hung)  # vence el plazo; el hilo sigue vivo
        with pytest.raises(link_service.LastFmUnavailableError):
            await service._call(quick)  # la plaza sigue ocupada
        assert calls == ["hung"]
    finally:
        release.set()
    for _ in range(100):  # el callback del futuro libera la plaza al acabar el hilo
        await asyncio.sleep(0.01)
        if not service._lastfm_slots.locked():
            break
    assert await service._call(quick) == _TOKEN
    assert calls == ["hung", "quick"]


async def test_espera_de_plaza_vencida_es_unavailable_sin_llamar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(link_service, "SLOT_WAIT_SECONDS", 0.05)
    service = _World().service
    await service._lastfm_slots.acquire()  # todas las plazas ocupadas
    for _ in range(link_service.MAX_CONCURRENT_LASTFM_CALLS - 1):
        await service._lastfm_slots.acquire()
    called = False

    def never() -> str:
        nonlocal called
        called = True
        return _TOKEN

    with pytest.raises(link_service.LastFmUnavailableError):
        await service._call(never)
    assert called is False


async def test_llamada_tras_shutdown_es_unavailable_y_deja_la_plaza_libre() -> None:
    service = _World().service
    service.shutdown()
    called = False

    def never() -> str:
        nonlocal called
        called = True
        return _TOKEN

    with pytest.raises(link_service.LastFmUnavailableError):
        await service._call(never)
    assert called is False
    for _ in range(link_service.MAX_CONCURRENT_LASTFM_CALLS):
        assert not service._lastfm_slots.locked()
        await service._lastfm_slots.acquire()
    assert service._lastfm_slots.locked()  # exactamente MAX plazas: ninguna se perdió


async def test_el_semaforo_limita_las_llamadas_simultaneas_a_last_fm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(link_service, "MAX_CONCURRENT_LASTFM_CALLS", 2)
    lock = threading.Lock()
    running = 0
    peak = 0

    def slow_get_token() -> str:
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        with lock:
            running -= 1
        return _TOKEN

    service = _World().service
    results = await asyncio.gather(*(service._call(slow_get_token) for _ in range(6)))
    assert results == [_TOKEN] * 6
    assert peak == 2


async def test_d2886_cuenta_ya_vinculada_a_otro_usuario_no_guarda_ni_revela() -> None:
    world = _World()
    _store_link(world, _OTHER, _LASTFM_NAME.upper())  # misma cuenta, otra capitalización
    _store_pending_live(world)
    response = await _confirm(world)
    body = response.json()
    assert response.status_code == 200
    assert body["state"] == "not_linked" and body["last_failure"] == "already_linked_elsewhere"
    assert _USER not in world.store.links  # la sk no se guardó
    assert world.store.links[_OTHER]["ciphertext"] == b"x"  # y el otro vínculo no se tocó
    assert str(_OTHER) not in response.text and _LASTFM_NAME.upper() not in response.text
    assert body["username"] is None
    assert world.store.audit == [
        ("lastfm.link_failed", _USER, LastFmPendingOutcome.ALREADY_LINKED_ELSEWHERE)
    ]
    assert world.changes == [(_USER, "failed")]


async def test_confirmar_sin_credenciales_es_409() -> None:
    world = _World(configured=False)
    _store_pending_live(world)
    assert (await _confirm(world)).status_code == 409


async def test_confirmar_respeta_el_tope_por_usuario() -> None:
    world = _World()
    world.limiters = (world.limiters[0], RefreshSessionRateLimiter(limit_per_minute=1))
    await _confirm(world)
    assert (await _confirm(world)).status_code == 429


# --- Cancelar y desvincular -------------------------------------------------------


async def test_cancelar_borra_el_pendiente_y_es_idempotente() -> None:
    world = _World()
    _store_pending_live(world)
    async with world.client() as client:
        first = await client.delete(_BASE + "/link/pending")
        second = await client.delete(_BASE + "/link/pending")
    assert first.status_code == 204 and second.status_code == 204
    assert world.store.pending == {}
    assert world.changes == [(_USER, "unlinked")]  # la segunda vez no había nada que borrar


async def test_desvincular_borra_vinculo_y_pendiente_y_audita_sin_identidad_de_last_fm() -> None:
    world = _World()
    _store_link(world, _USER, _LASTFM_NAME)
    _store_pending_live(world)
    async with world.client() as client:
        response = await client.delete(_BASE + "/link")
    assert response.status_code == 204
    assert world.store.links == {} and world.store.pending == {}
    assert world.store.audit == [("lastfm.unlinked", _USER)]
    assert _LASTFM_NAME not in str(world.store.audit)


async def test_desvincular_sin_vinculo_es_204_y_no_audita() -> None:
    world = _World()
    async with world.client() as client:
        response = await client.delete(_BASE + "/link")
    assert response.status_code == 204 and world.store.audit == []


async def test_el_estado_de_un_usuario_no_ve_el_de_otro() -> None:
    world = _World()
    _store_link(world, _OTHER, _LASTFM_NAME)
    body = (await _get(world)).json()
    assert body["state"] == "not_linked" and body["username"] is None


# --- Nada de Last.fm en logs -------------------------------------------------------------------


async def test_ningun_registro_lleva_token_sk_secreto_ni_nombre(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    world = _World()
    await _start(world)
    await _confirm(world)  # éxito
    world.store.links.clear()
    _store_pending_live(world)
    world.gateway.session_error = LastFmError(LastFmErrorKind.UNAVAILABLE)
    await _confirm(world)  # fallo
    for secret in (_TOKEN, _SK, "SHAREDSECRET", "APIKEY", _LASTFM_NAME):
        assert secret not in caplog.text


# --- Capacidades y auditoría ------------------------------------------------------------


def test_capacidades_del_handshake() -> None:
    assert lastfm_server_features(None, _PUBLIC_URL) == ()
    assert lastfm_server_features(_CREDENTIALS, None) == ("lastfm.link",)
    assert lastfm_server_features(_CREDENTIALS, _PUBLIC_URL) == ("lastfm.link", "lastfm.callback")


def test_las_entradas_de_auditoria_no_llevan_cadenas_libres() -> None:
    actor = AuditActor.user(user_id=_USER, display_name="Ana", role=Role.LISTENER)
    entries = [
        linked_entry(actor),
        unlinked_entry(actor),
        link_failed_entry(actor, LastFmPendingOutcome.ALREADY_LINKED_ELSEWHERE),
    ]
    assert [e.action for e in entries] == [
        AuditAction.LASTFM_LINKED, AuditAction.LASTFM_UNLINKED, AuditAction.LASTFM_LINK_FAILED,
    ]
    assert entries[2].change_summary.as_json() == {"reason": "already_linked_elsewhere"}
    assert entries[0].change_summary == ChangeSummary.empty()
    with pytest.raises(TypeError):
        ChangeSummary(facts=((SummaryKey.REASON, _LASTFM_NAME),))


async def test_desvincular_sin_nada_no_anuncia() -> None:
    world = _World()
    async with world.client() as client:
        response = await client.delete(_BASE + "/link")
    assert response.status_code == 204
    assert world.changes == []


async def test_confirmar_con_pendiente_indescifrable_lo_cierra_como_provider_error(caplog) -> None:
    world = _World()
    world.store.pending[_USER] = {"outcome": None, "live": True, "ct": b"basura-no-cifrada", "ver": 1}
    with caplog.at_level(logging.ERROR):
        hint = await world.service.confirm_pending(_USER, None, world.gateway)
    assert hint == "failed"
    assert world.store.audit == [("lastfm.link_failed", _USER, LastFmPendingOutcome.PROVIDER_ERROR)]
    assert world.store.pending[_USER]["live"] is False
    assert world.store.rolled_back is False
    assert world.gateway.session_calls == 0
    assert "decrypt_failed" in caplog.text and "basura" not in caplog.text


async def test_fila_pendiente_indescifrable_se_lee_como_not_linked_con_last_failure(caplog) -> None:
    world = _World()
    world.store.pending[_USER] = {"outcome": None, "live": True, "ct": b"basura-no-cifrada", "ver": 1}
    with caplog.at_level(logging.ERROR):
        response = await _get(world)
    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "not_linked" and body["last_failure"] == "provider_error"
    assert "decrypt_failed" in caplog.text and str(_USER) in caplog.text
    assert "basura" not in caplog.text


async def test_la_llamada_a_last_fm_corre_en_el_ejecutor_propio_y_shutdown_lo_apaga() -> None:
    world = _World()
    service = world.service
    seen: list[str] = []

    def probe() -> str:
        seen.append(threading.current_thread().name)
        return "ok"

    try:
        assert await service._call_lastfm(probe) == "ok"
    finally:
        service.shutdown()
    assert seen and seen[0].startswith("lastfm")
    with pytest.raises(RuntimeError):
        service._executor.submit(probe)
