"""M24a-1a S2: el digest del sujeto al crear usuarios y el relleno de las cuentas anteriores.

Con dobles: la integración contra la base real vive en `tests/integration`.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest

from melora.audit.tombstone import compute_subject_digest
from melora.identity import bootstrap, subject_digest_backfill, user_provisioning
from melora.identity.permissions import Role
from melora.platform.keyring import Keyring

_KEYRING = Keyring(active_version=3, keys_by_version={3: bytes(range(32)), 1: bytes(32)})


class _RecordingConnection:
    """Registra cada sentencia y sus parámetros; `pending_ids` alimenta el SELECT del relleno."""

    def __init__(self, pending_ids: list[uuid.UUID] | None = None, rows_with_null: set[uuid.UUID] | None = None):
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._pending_ids = pending_ids or []
        # Filas que siguen a NULL cuando llega el UPDATE; otro `api` pudo rellenar el resto.
        self._rows_with_null = rows_with_null if rows_with_null is not None else set(self._pending_ids)

    async def execute(self, statement: Any, parameters: dict[str, Any] | None = None) -> Any:
        sql = str(statement)
        self.calls.append((sql, parameters or {}))
        if sql.startswith("SELECT"):
            return [(user_id,) for user_id in self._pending_ids]
        if parameters is not None and "WHERE id = :id AND subject_digest IS NULL" in sql:
            user_id = parameters["id"]
            touched = 1 if user_id in self._rows_with_null else 0
            self._rows_with_null.discard(user_id)
            return SimpleNamespace(rowcount=touched)
        return SimpleNamespace(rowcount=1)


async def test_el_bootstrap_inserta_el_digest_del_mismo_user_id() -> None:
    connection = _RecordingConnection()
    user_id = uuid.uuid4()
    config = bootstrap.OwnerBootstrapConfig(username="o", email="o@example.test", password="x")

    await bootstrap._insert_owner(connection, user_id, config, "hash", _KEYRING)  # type: ignore[arg-type]

    sql, parameters = connection.calls[0]
    assert "subject_digest" in sql and "digest_key_version" in sql
    assert parameters["subject_digest"] == compute_subject_digest(_KEYRING, user_id)
    assert parameters["digest_key_version"] == 3


async def test_create_user_inserta_el_digest_del_mismo_user_id(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _RecordingConnection()

    class _Engine:
        def connect(self) -> Any:
            return self

        async def __aenter__(self) -> _RecordingConnection:
            return connection

        async def __aexit__(self, *exc_info: object) -> None:
            return None

        def begin(self) -> Any:
            return self

        async def dispose(self) -> None:
            return None

    class _Transaction:
        async def __aenter__(self) -> None:
            return None

        async def __aexit__(self, *exc_info: object) -> None:
            return None

    class _Hasher:
        def __init__(self, _settings: object) -> None: ...

        async def hash(self, _password: str) -> str:
            return "hash"

    @asynccontextmanager
    async def _no_audit(_connection: object, _action: object):
        yield

    async def _no_record(_connection: object, _entry: object) -> None:
        return None

    connection.begin = lambda: _Transaction()  # type: ignore[attr-defined]
    monkeypatch.setattr(user_provisioning, "create_async_engine", lambda *a, **k: _Engine())
    monkeypatch.setattr(user_provisioning, "validate_new_user", lambda _new_user: None)
    monkeypatch.setattr(user_provisioning, "load_password_hashing_settings", lambda: None)
    monkeypatch.setattr(user_provisioning, "Argon2PasswordHasher", _Hasher)
    monkeypatch.setattr(user_provisioning, "best_effort_audit", _no_audit)
    monkeypatch.setattr(user_provisioning, "record", _no_record)
    settings = SimpleNamespace(owner_database_url="postgresql+asyncpg://unused")
    new_user = user_provisioning.NewUser(
        username="ana", email="ana@example.test", password="x", role=Role.LISTENER
    )

    user_id = await user_provisioning.create_user(settings, new_user, _KEYRING)  # type: ignore[arg-type]

    insert_calls = [call for call in connection.calls if "INSERT INTO app_user" in call[0]]
    assert len(insert_calls) == 1
    parameters = insert_calls[0][1]
    assert parameters["id"] == user_id
    assert parameters["subject_digest"] == compute_subject_digest(_KEYRING, user_id)
    assert parameters["digest_key_version"] == 3


async def test_el_relleno_actualiza_cada_fila_pendiente_con_su_propio_digest() -> None:
    first, second = uuid.uuid4(), uuid.uuid4()
    connection = _RecordingConnection(pending_ids=[first, second])

    filled = await subject_digest_backfill.fill_missing_subject_digests(connection, _KEYRING)  # type: ignore[arg-type]

    assert filled == 2
    updates = {params["id"]: params for sql, params in connection.calls if sql.startswith("UPDATE")}
    assert set(updates) == {first, second}
    for user_id, params in updates.items():
        assert params["subject_digest"] == compute_subject_digest(_KEYRING, user_id)
        assert params["digest_key_version"] == 3


async def test_el_relleno_solo_toca_filas_con_null_y_es_idempotente() -> None:
    # El SELECT lo ve pendiente pero otro `api` lo rellenó entre medias: el UPDATE no cambia nada.
    already_filled = uuid.uuid4()
    pending = uuid.uuid4()
    connection = _RecordingConnection(pending_ids=[already_filled, pending], rows_with_null={pending})

    assert await subject_digest_backfill.fill_missing_subject_digests(connection, _KEYRING) == 1  # type: ignore[arg-type]
    # Segunda pasada: nada pendiente, ni un UPDATE.
    empty = _RecordingConnection(pending_ids=[])
    assert await subject_digest_backfill.fill_missing_subject_digests(empty, _KEYRING) == 0  # type: ignore[arg-type]
    assert not [sql for sql, _ in empty.calls if sql.startswith("UPDATE")]
    # El filtro `IS NULL` viaja en toda sentencia de escritura.
    for sql, _ in connection.calls:
        if sql.startswith("UPDATE"):
            assert "subject_digest IS NULL" in sql
