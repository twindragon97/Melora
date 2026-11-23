"""`LastFmLinkStore.unlink` anexa `external_account_unlinked` al diario de seguridad (M25 P6).

Sin motor real: se sustituyen las llamadas que `unlink` hace dentro de su transaccion y se anota el orden.
La atomicidad (rollback) la da `engine.begin()`; aqui se comprueba que un fallo de `stage` no se traga.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from melora.lastfm import link_store
from melora.lastfm.link_store import LastFmLinkStore

_USER = uuid.UUID("11111111-1111-1111-1111-111111111111")


class _Result:
    def __init__(self, row=None, rowcount: int = 0) -> None:
        self._row = row
        self.rowcount = rowcount

    def first(self):
        return self._row

    def scalar_one(self):
        return 0


class _Connection:
    def __init__(self, has_link: bool, events: list[str]) -> None:
        self._has_link = has_link
        self._events = events

    async def execute(self, statement, params=None):
        sql = str(statement)
        if "FOR UPDATE" in sql:
            return _Result(("x", "linked") if self._has_link else None)
        if sql.startswith("DELETE FROM lastfm_link ") and "RETURNING" in sql:
            self._events.append("delete_link")
            return _Result((_USER,) if self._has_link else None)
        return _Result()


class _Engine:
    def __init__(self, connection: _Connection) -> None:
        self._connection = connection

    @asynccontextmanager
    async def begin(self):
        yield self._connection


def _build(monkeypatch: pytest.MonkeyPatch, has_link: bool, stage_error: Exception | None = None):
    events: list[str] = []
    staged: list[tuple] = []

    async def _purge(*args, **kwargs):
        return SimpleNamespace(signals=0, syncs=0)

    async def _noop(*args, **kwargs):
        return None

    async def _actor(*args, **kwargs):
        return object()

    async def _record(*args, **kwargs):
        events.append("audit")

    async def _stage(connection, kind, payload, user_id=None, **kwargs):
        events.append("stage")
        staged.append((kind, dict(payload), user_id))
        if stage_error is not None:
            raise stage_error
        return 1

    monkeypatch.setattr(link_store, "purge_and_publish", _purge)
    monkeypatch.setattr(link_store, "delete_generated_data", _noop)
    monkeypatch.setattr(link_store, "purge_loved_data", _noop)
    monkeypatch.setattr(link_store, "load_audit_actor", _actor)
    monkeypatch.setattr(link_store.audit_store, "record", _record)
    monkeypatch.setattr(link_store, "unlinked_entry", lambda actor: object())
    monkeypatch.setattr(link_store, "stage", _stage)
    store = LastFmLinkStore(_Engine(_Connection(has_link, events)))  # type: ignore[arg-type]
    return store, events, staged


async def test_desvincular_registra_la_linea_con_el_payload_y_el_sujeto(monkeypatch) -> None:
    store, _, staged = _build(monkeypatch, has_link=True)
    assert await store.unlink(_USER, None) is True
    assert staged == [("external_account_unlinked", {"provider": "lastfm"}, _USER)]


async def test_la_linea_va_despues_del_borrado_y_de_la_auditoria(monkeypatch) -> None:
    store, events, _ = _build(monkeypatch, has_link=True)
    await store.unlink(_USER, None)
    assert events == ["delete_link", "audit", "stage"]


async def test_desvincular_sin_vinculo_no_registra_nada(monkeypatch) -> None:
    store, events, staged = _build(monkeypatch, has_link=False)
    assert await store.unlink(_USER, None) is False
    assert staged == [] and "stage" not in events


async def test_si_el_diario_falla_el_error_sale_para_que_la_transaccion_se_deshaga(monkeypatch) -> None:
    store, _, _ = _build(monkeypatch, has_link=True, stage_error=RuntimeError("diario"))
    with pytest.raises(RuntimeError, match="diario"):
        await store.unlink(_USER, None)
