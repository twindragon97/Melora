"""`AcquisitionService.withdraw_request` (D-35, ADR-0005 §7), sin base real.

Estas pruebas son de **orquestación**: sustituyen cada función de
`acquisition/store.py` por un doble que devuelve lo que el caso necesita, y
comprueban qué decide `service.py` -- qué rama toma, qué llama y qué no --
nunca si el SQL de verdad hace lo que dice. Esa segunda cosa (contra
PostgreSQL real, con filas sembradas) es trabajo de integración y queda para
el siguiente encargo, no de aquí.

El motor (`AsyncEngine`) también es un doble: `_FakeEngine.begin()` deja
entrar directamente a la sección `async with`, sin abrir ninguna conexión de
verdad. Lo único que le importa a `withdraw_request` de la conexión es
pasarla, sin tocarla, a cada función de `store`; como esas funciones están
sustituidas, un objeto centinela basta.
"""

from __future__ import annotations

import uuid
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from melora.acquisition import bulk_store, store
from melora.acquisition.models import TERMINAL_STATES, JobState
from melora.acquisition.service import (
    AcquisitionService,
    WithdrawOutcome,
    _UNCLAIMED_JOB_STATES,
)
from melora.acquisition.settings import AcquisitionSettings
from melora.platform.errors import DatabaseUnavailableError


class _FakeTransaction:
    """El `async with engine.begin()` de verdad abre una conexión; este doble
    solo necesita devolver algo que `store.*` (también sustituido) pueda
    recibir como primer argumento sin usarlo.
    """

    def __init__(self, connection: Any) -> None:
        self._connection = connection

    async def __aenter__(self) -> Any:
        return self._connection

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> bool:
        return False


class _FakeEngine:
    def __init__(self) -> None:
        self.connection = object()

    def begin(self) -> _FakeTransaction:
        return _FakeTransaction(self.connection)


def _service() -> AcquisitionService:
    return AcquisitionService(
        engine=_FakeEngine(), settings=AcquisitionSettings()
    )


@pytest.fixture(autouse=True)
def _no_database_side_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """La clave 5 y el cierre de items del lote (M14) corren siempre antes que
    la lógica que prueban estos casos; contra la conexión centinela no hacen nada.
    """
    monkeypatch.setattr(store, "lock_active_request_quota", AsyncMock())
    monkeypatch.setattr(bulk_store, "cancel_live_items_for_job", AsyncMock())


def _patch_store(monkeypatch: pytest.MonkeyPatch, **doubles: Any) -> None:
    """Sustituye en `acquisition.store` cada función nombrada por un `AsyncMock`.

    `service.py` llama a `store.nombre(...)`, nunca a una función importada
    por su nombre suelto, así que sustituir el atributo del módulo es
    suficiente -- no hace falta tocar `melora.acquisition.service`.
    """
    for name, return_value in doubles.items():
        monkeypatch.setattr(store, name, AsyncMock(return_value=return_value))


def _job_id() -> uuid.UUID:
    return uuid.uuid4()


def _user_id() -> uuid.UUID:
    return uuid.uuid4()


# --- D-83: enmascaramiento ---------------------------------------------------


@pytest.mark.asyncio
async def test_job_inexistente_no_hace_nada_mas_y_devuelve_nothing_to_withdraw(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_store(monkeypatch, lock_job=None)
    mark_requester_cancelled = AsyncMock()
    monkeypatch.setattr(store, "mark_requester_cancelled", mark_requester_cancelled)

    outcome = await _service().withdraw_request(job_id=_job_id(), user_id=_user_id())

    assert outcome is WithdrawOutcome.NOTHING_TO_WITHDRAW
    mark_requester_cancelled.assert_not_awaited()


@pytest.mark.asyncio
async def test_job_ajeno_o_ya_retirado_devuelve_el_mismo_resultado_que_inexistente(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D-83 en el punto exacto que importa: la rama de "esto no era mío ni
    ya lo había retirado" (job existe, `mark_requester_cancelled` no marcó
    nada) tiene que dar **el mismo** `WithdrawOutcome` que un job que no
    existe -- comprobado arriba --, no uno parecido.
    """
    locked = store.LockedJob(id=_job_id(), state=JobState.QUEUED)
    _patch_store(monkeypatch, lock_job=locked, mark_requester_cancelled=False)
    has_live_requesters = AsyncMock()
    monkeypatch.setattr(store, "has_live_requesters", has_live_requesters)

    outcome = await _service().withdraw_request(job_id=locked.id, user_id=_user_id())

    assert outcome is WithdrawOutcome.NOTHING_TO_WITHDRAW
    has_live_requesters.assert_not_awaited()


# --- Regla 1 y 2: cancela lo propio; si queda alguien, el job sigue ---------


@pytest.mark.asyncio
async def test_si_quedan_solicitantes_vivos_el_job_no_se_toca(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    locked = store.LockedJob(id=_job_id(), state=JobState.DOWNLOADING)
    _patch_store(
        monkeypatch,
        lock_job=locked,
        mark_requester_cancelled=True,
        has_live_requesters=True,
    )
    cancel_unclaimed_job = AsyncMock()
    request_job_cancellation = AsyncMock()
    record_job_event = AsyncMock()
    monkeypatch.setattr(store, "cancel_unclaimed_job", cancel_unclaimed_job)
    monkeypatch.setattr(store, "request_job_cancellation", request_job_cancellation)
    monkeypatch.setattr(store, "record_job_event", record_job_event)

    outcome = await _service().withdraw_request(job_id=locked.id, user_id=_user_id())

    assert outcome is WithdrawOutcome.WITHDRAWN
    cancel_unclaimed_job.assert_not_awaited()
    request_job_cancellation.assert_not_awaited()
    record_job_event.assert_not_awaited()


# --- Regla 3: ninguno queda, las tres ramas según el estado -----------------


@pytest.mark.asyncio
@pytest.mark.parametrize("unclaimed_state", sorted(_UNCLAIMED_JOB_STATES))
async def test_sin_nadie_y_no_reclamado_cancela_el_job_de_inmediato(
    monkeypatch: pytest.MonkeyPatch, unclaimed_state: JobState
) -> None:
    locked = store.LockedJob(id=_job_id(), state=unclaimed_state)
    _patch_store(
        monkeypatch,
        lock_job=locked,
        mark_requester_cancelled=True,
        has_live_requesters=False,
    )
    cancel_unclaimed_job = AsyncMock()
    request_job_cancellation = AsyncMock()
    record_job_event = AsyncMock()
    monkeypatch.setattr(store, "cancel_unclaimed_job", cancel_unclaimed_job)
    monkeypatch.setattr(store, "request_job_cancellation", request_job_cancellation)
    monkeypatch.setattr(store, "record_job_event", record_job_event)

    outcome = await _service().withdraw_request(job_id=locked.id, user_id=_user_id())

    assert outcome is WithdrawOutcome.WITHDRAWN
    cancel_unclaimed_job.assert_awaited_once()
    assert cancel_unclaimed_job.call_args.kwargs["job_id"] == locked.id
    request_job_cancellation.assert_not_awaited()
    record_job_event.assert_awaited_once()
    assert record_job_event.call_args.kwargs["to_state"] is JobState.CANCELLED


@pytest.mark.asyncio
async def test_sin_nadie_y_downloading_solo_levanta_la_bandera_cooperativa(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    locked = store.LockedJob(id=_job_id(), state=JobState.DOWNLOADING)
    _patch_store(
        monkeypatch,
        lock_job=locked,
        mark_requester_cancelled=True,
        has_live_requesters=False,
    )
    cancel_unclaimed_job = AsyncMock()
    request_job_cancellation = AsyncMock()
    record_job_event = AsyncMock()
    monkeypatch.setattr(store, "cancel_unclaimed_job", cancel_unclaimed_job)
    monkeypatch.setattr(store, "request_job_cancellation", request_job_cancellation)
    monkeypatch.setattr(store, "record_job_event", record_job_event)

    outcome = await _service().withdraw_request(job_id=locked.id, user_id=_user_id())

    assert outcome is WithdrawOutcome.WITHDRAWN
    cancel_unclaimed_job.assert_not_awaited()
    request_job_cancellation.assert_awaited_once()
    record_job_event.assert_awaited_once()


@pytest.mark.asyncio
async def test_sin_nadie_y_validating_no_toca_el_job_deliberadamente(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La regla 3 es explícita: `validating` no se aborta. Los bytes ya están
    y el asset beneficia a toda la pool (D-03); el job termina en
    `available` por su cuenta, sin que este método intervenga.
    """
    locked = store.LockedJob(id=_job_id(), state=JobState.VALIDATING)
    _patch_store(
        monkeypatch,
        lock_job=locked,
        mark_requester_cancelled=True,
        has_live_requesters=False,
    )
    cancel_unclaimed_job = AsyncMock()
    request_job_cancellation = AsyncMock()
    record_job_event = AsyncMock()
    monkeypatch.setattr(store, "cancel_unclaimed_job", cancel_unclaimed_job)
    monkeypatch.setattr(store, "request_job_cancellation", request_job_cancellation)
    monkeypatch.setattr(store, "record_job_event", record_job_event)

    outcome = await _service().withdraw_request(job_id=locked.id, user_id=_user_id())

    assert outcome is WithdrawOutcome.WITHDRAWN
    cancel_unclaimed_job.assert_not_awaited()
    request_job_cancellation.assert_not_awaited()
    record_job_event.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("terminal_state", sorted(TERMINAL_STATES))
async def test_sin_nadie_y_ya_terminal_no_hace_nada_mas(
    monkeypatch: pytest.MonkeyPatch, terminal_state: JobState
) -> None:
    """Un job ya terminal (p. ej. `available` alcanzado entre el `mark_requester_
    cancelled` y la comprobación de vivos) no es ninguna de las dos ramas que
    la regla 3 numera -- no hay nada más que escribir, se queda como está.
    """
    locked = store.LockedJob(id=_job_id(), state=terminal_state)
    _patch_store(
        monkeypatch,
        lock_job=locked,
        mark_requester_cancelled=True,
        has_live_requesters=False,
    )
    cancel_unclaimed_job = AsyncMock()
    request_job_cancellation = AsyncMock()
    record_job_event = AsyncMock()
    monkeypatch.setattr(store, "cancel_unclaimed_job", cancel_unclaimed_job)
    monkeypatch.setattr(store, "request_job_cancellation", request_job_cancellation)
    monkeypatch.setattr(store, "record_job_event", record_job_event)

    outcome = await _service().withdraw_request(job_id=locked.id, user_id=_user_id())

    assert outcome is WithdrawOutcome.WITHDRAWN
    cancel_unclaimed_job.assert_not_awaited()
    request_job_cancellation.assert_not_awaited()
    record_job_event.assert_not_awaited()


# --- Regla 4: idempotencia ----------------------------------------------


@pytest.mark.asyncio
async def test_retirar_dos_veces_la_segunda_no_hace_nada(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    locked = store.LockedJob(id=_job_id(), state=JobState.QUEUED)
    user_id = _user_id()

    # Primera retirada: había algo que marcar.
    _patch_store(
        monkeypatch,
        lock_job=locked,
        mark_requester_cancelled=True,
        has_live_requesters=False,
    )
    monkeypatch.setattr(store, "cancel_unclaimed_job", AsyncMock())
    monkeypatch.setattr(store, "request_job_cancellation", AsyncMock())
    monkeypatch.setattr(store, "record_job_event", AsyncMock())

    first = await _service().withdraw_request(job_id=locked.id, user_id=user_id)
    assert first is WithdrawOutcome.WITHDRAWN

    # Segunda retirada del mismo (job, user): ya no hay relación viva que
    # marcar (el store real, sobre la fila ya `cancelled`, devolvería esto).
    monkeypatch.setattr(store, "mark_requester_cancelled", AsyncMock(return_value=False))

    second = await _service().withdraw_request(job_id=locked.id, user_id=user_id)
    assert second is WithdrawOutcome.NOTHING_TO_WITHDRAW


# --- Errores de base de datos ------------------------------------------------


@pytest.mark.asyncio
async def test_un_error_de_sqlalchemy_se_traduce_a_database_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        store, "lock_job", AsyncMock(side_effect=SQLAlchemyError("boom"))
    )

    with pytest.raises(DatabaseUnavailableError):
        await _service().withdraw_request(job_id=_job_id(), user_id=_user_id())


# --- M14 3.3: la retirada suelta cierra tambien los items del lote ---


@pytest.mark.asyncio
async def test_retirar_un_job_cierra_los_items_vivos_del_usuario_sobre_el(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    locked = store.LockedJob(id=_job_id(), state=JobState.QUEUED)
    user_id = _user_id()
    _patch_store(
        monkeypatch, lock_job=locked, mark_requester_cancelled=True, has_live_requesters=True
    )
    cancel_items = AsyncMock(return_value=1)
    monkeypatch.setattr(bulk_store, "cancel_live_items_for_job", cancel_items)

    await _service().withdraw_request(job_id=locked.id, user_id=user_id)

    cancel_items.assert_awaited_once()
    assert cancel_items.await_args.kwargs == {"user_id": user_id, "job_id": locked.id}
