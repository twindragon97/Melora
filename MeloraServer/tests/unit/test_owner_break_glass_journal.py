"""M24a-1a S6: el break-glass escribe `credential_changed` en el diario (sin base, con dobles)."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from melora.audit.tombstone import compute_subject_digest
from melora.entrypoints import cli
from melora.identity import owner_break_glass as module
from melora.identity.owner_break_glass import NewOwnerPassword, OwnerAccount, reset_owner_password
from melora.platform.errors import KeyringUnavailableError
from tests.support.subject_digest import TEST_KEYRING

OWNER_ID = uuid.UUID(int=5)


class FakeConnection:
    def __init__(self, events: list) -> None:
        self._events = events

    def begin(self):
        events = self._events

        @asynccontextmanager
        async def transaction():
            events.append("begin")
            yield
            events.append("commit")

        return transaction()

    async def execute(self, statement, parameters=None):
        sql = str(statement)
        if "FOR UPDATE" in sql:
            return SimpleNamespace(
                one_or_none=lambda: SimpleNamespace(id=OWNER_ID, username="owner", display_name="Owner")
            )
        if "last_run" in sql:
            return SimpleNamespace(one=lambda: SimpleNamespace(consumed_at=None, database_now=None))
        if "subject_digest" in sql:
            self._events.append(("fill", parameters["id"], parameters["subject_digest"]))
        return SimpleNamespace(rowcount=2)


class FakeEngine:
    def __init__(self, events: list) -> None:
        self._events = events

    @asynccontextmanager
    async def connect(self):
        yield FakeConnection(self._events)

    async def dispose(self) -> None:
        self._events.append("dispose")


class FakeHasher:
    def __init__(self, _settings) -> None:
        pass

    async def hash(self, _value: str) -> str:
        return "hash"


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list:
    log: list = []

    async def fake_record(_connection, _entry) -> None:
        log.append("record")

    monkeypatch.setattr(module, "create_async_engine", lambda *_a, **_k: FakeEngine(log))
    monkeypatch.setattr(module, "Argon2PasswordHasher", FakeHasher)
    monkeypatch.setattr(module, "load_password_hashing_settings", lambda: None)
    monkeypatch.setattr(module, "validate_new_owner_password", lambda _p: None)
    monkeypatch.setattr(module, "record", fake_record)
    return log


def _settings() -> SimpleNamespace:
    return SimpleNamespace(owner_database_url="postgresql+asyncpg://fake")


async def _reset() -> None:
    await reset_owner_password(
        _settings(),
        OwnerAccount(user_id=OWNER_ID, username="owner"),
        NewOwnerPassword("x"),
        TEST_KEYRING,
    )


async def test_stage_va_dentro_de_la_transaccion_y_flush_despues_del_commit(
    events: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_stage(_connection, kind, payload, user_id=None, **_kw) -> int:
        events.append(("stage", kind, dict(payload), user_id))
        return 1

    async def fake_flush(_engine, _journal_file) -> int:
        events.append("flush")
        return 1

    monkeypatch.setattr(module, "stage", fake_stage)
    monkeypatch.setattr(module, "flush", fake_flush)

    await _reset()

    assert events == [
        "begin",
        "record",
        ("fill", OWNER_ID, compute_subject_digest(TEST_KEYRING, OWNER_ID)),
        ("stage", "credential_changed", {"via": "break_glass"}, OWNER_ID),
        "commit",
        "flush",
        "dispose",
    ]


async def test_un_owner_sin_digest_se_rellena_antes_de_escribir_en_el_diario(
    events: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Como el `stage` real: sin digest del sujeto lanza `JournalFormatError` (un ValueError).
    async def stage_that_needs_the_digest(_connection, kind, _payload, user_id=None, **_kw) -> int:
        if not any(isinstance(event, tuple) and event[0] == "fill" for event in events):
            raise ValueError("el sujeto no tiene digest")
        events.append(("stage", kind, user_id))
        return 1

    async def fake_flush(_engine, _journal_file) -> int:
        return 1

    monkeypatch.setattr(module, "stage", stage_that_needs_the_digest)
    monkeypatch.setattr(module, "flush", fake_flush)

    await _reset()  # no lanza

    assert ("stage", "credential_changed", OWNER_ID) in events
    assert "commit" in events


def test_sin_llavero_verificable_la_orden_se_niega_sin_tocar_nada(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[str] = []

    async def fake_find_owner(_settings) -> OwnerAccount:
        return OwnerAccount(user_id=OWNER_ID, username="owner")

    async def must_not_run(*_a, **_k) -> None:
        calls.append("reset")

    def keyring_unavailable(_settings):
        raise KeyringUnavailableError("falta la clave")

    monkeypatch.setattr(module, "find_resettable_owner", fake_find_owner)
    monkeypatch.setattr(module, "reset_owner_password", must_not_run)
    monkeypatch.setattr(cli, "_load_verified_keyring", keyring_unavailable)

    exit_code = cli._break_glass(_settings())

    assert exit_code == 2
    assert calls == []
    assert "llavero verificado" in capsys.readouterr().err


def test_un_fallo_de_base_al_verificar_el_llavero_da_2_sin_traceback_ni_secretos(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """I-1: solo el tipo de la excepcion; el texto de una OperationalError puede llevar la URL con clave."""
    from sqlalchemy.exc import OperationalError

    async def fake_find_owner(_settings) -> OwnerAccount:
        return OwnerAccount(user_id=OWNER_ID, username="owner")

    def database_down(_settings):
        raise OperationalError("SELECT 1", {}, Exception("postgresql://u:secreto-de-url@host/db"))

    monkeypatch.setattr(module, "find_resettable_owner", fake_find_owner)
    monkeypatch.setattr(cli, "_load_verified_keyring", database_down)

    exit_code = cli._break_glass(_settings())

    err = capsys.readouterr().err
    assert exit_code == 2
    assert "OperationalError" in err and "no se ha hecho nada" in err
    assert "secreto-de-url" not in err and "Traceback" not in err


async def test_un_fallo_de_flush_no_aborta_el_break_glass(
    events: list, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def fake_stage(*_a, **_k) -> int:
        return 1

    async def failing_flush(_engine, _journal_file) -> int:
        raise PermissionError("/data/instance/journal.jsonl: secreto-de-ruta")

    monkeypatch.setattr(module, "stage", fake_stage)
    monkeypatch.setattr(module, "flush", failing_flush)

    await _reset()  # no lanza: la contraseña ya cambio

    assert "commit" in events
    assert "PermissionError" in caplog.text
    assert "secreto-de-ruta" not in caplog.text


async def test_un_fallo_de_stage_deshace_el_break_glass(
    events: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing_stage(*_a, **_k) -> int:
        raise ValueError("kind desconocido")

    async def fake_flush(_engine, _journal_file) -> int:
        events.append("flush")
        return 0

    monkeypatch.setattr(module, "stage", failing_stage)
    monkeypatch.setattr(module, "flush", fake_flush)

    with pytest.raises(ValueError):
        await _reset()

    assert "commit" not in events
    assert "flush" not in events
