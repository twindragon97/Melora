"""U de M21 SF2: `PendingTurn.complete` ante `IntegrityError` (S-M1, S-M2), con una conexión de doble.

El SQL real no se ejerce aquí: lo cubre la integración contra `melora_ci`.
"""

from __future__ import annotations

import logging
import traceback
import uuid
from contextlib import asynccontextmanager

import pytest
from sqlalchemy.exc import IntegrityError

from melora.lastfm import link_store
from melora.lastfm.link_store import AttendStatus, LastFmLinkIntegrityError, PendingTurn

_USER = uuid.UUID("11111111-1111-1111-1111-111111111111")
_DETAIL = 'DETAIL:  Key (lastfm_username_key)=(secretaccount) already exists.'


class _AsyncpgViolation(Exception):
    """Como `asyncpg.UniqueViolationError`: lleva `constraint_name`."""

    def __init__(self, constraint_name: str) -> None:
        super().__init__(f"duplicate key value violates unique constraint {constraint_name}\n{_DETAIL}")
        self.constraint_name = constraint_name


def _integrity_error(constraint: str, *, mention_in_text: bool = True) -> IntegrityError:
    """Construida como la real: SQLAlchemy envuelve una `IntegrityError` del adaptador `raise ... from` asyncpg."""
    cause = _AsyncpgViolation(constraint)
    adapter_error = Exception(f"<class 'asyncpg...'>: {cause}" if mention_in_text else "violación")
    adapter_error.__cause__ = cause
    return IntegrityError("INSERT ...", {}, adapter_error)


class _NoRows:
    """Resultado del `SELECT ... FOR UPDATE` del vínculo cuando no hay fila previa."""

    def mappings(self) -> _NoRows:
        return self

    def first(self) -> None:
        return None


class _Connection:
    def __init__(self, error: IntegrityError | None) -> None:
        self._error = error
        self.executed: list[str] = []

    @asynccontextmanager
    async def begin_nested(self):
        yield

    async def execute(self, statement, params=None):
        sql = str(statement)
        self.executed.append(sql)
        if sql.startswith("INSERT INTO lastfm_link ") and self._error is not None:
            raise self._error
        return _NoRows()


@pytest.fixture(autouse=True)
def _no_audit(monkeypatch):
    async def actor(*args, **kwargs):
        return None

    async def record(*args, **kwargs):
        return None

    monkeypatch.setattr(link_store, "load_audit_actor", actor)
    monkeypatch.setattr(link_store.audit_store, "record", record)
    monkeypatch.setattr(link_store, "linked_entry", lambda actor: None)


def _turn(connection: _Connection) -> PendingTurn:
    return PendingTurn(connection, _USER, None, AttendStatus.LOCKED, b"ct", 1)  # type: ignore[arg-type]


async def test_cuenta_ya_de_otro_se_detecta_por_constraint_name_no_por_el_texto() -> None:
    connection = _Connection(_integrity_error("uq_lastfm_link_username_key", mention_in_text=False))
    assert await _turn(connection).complete("x", b"sk", 1) is False
    assert not any(sql.startswith("DELETE FROM lastfm_link_pending") for sql in connection.executed)


async def test_otra_integrity_error_se_relanza_sin_detail_ni_causa(caplog) -> None:
    connection = _Connection(_integrity_error("ck_lastfm_link_username_not_empty"))
    with caplog.at_level(logging.DEBUG), pytest.raises(LastFmLinkIntegrityError) as raised:
        await _turn(connection).complete("x", b"sk", 1)
    rendered = "".join(traceback.format_exception(raised.value)) + caplog.text
    assert "secretaccount" not in rendered and "DETAIL" not in rendered
    assert "ck_lastfm_link_username_not_empty" in str(raised.value)


async def test_carrera_start_confirm_pk_ya_vinculado_cierra_el_pendiente_sin_500() -> None:
    """El `NOT EXISTS` de `start` vio la instantánea anterior: el pendiente nuevo choca con un `linked` existente."""
    connection = _Connection(_integrity_error("lastfm_link_pkey"))
    assert await _turn(connection).complete("x", b"sk", 1) is True
    assert connection.executed[-1].startswith("DELETE FROM lastfm_link_pending")
