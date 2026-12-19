"""Mixes, radio y recomendaciones no exigen Last.fm vinculado: la forma de las consultas y el turno sin clave."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from sqlalchemy.exc import IntegrityError

from melora.personalization.account_gone import is_account_gone, when_account_gone
from melora.personalization import (
    generation_report,
    generation_state_store,
    mix_publisher_store,
    radio_request,
    recommendation_store,
)
from melora.personalization.generation_state_store import ClaimedTurn, PostgresGenerationStateStore, TurnGuard


def _sql(statement: Any) -> str:
    return " ".join(str(statement).split())


def test_el_bootstrap_y_la_orden_de_generacion_no_unen_lastfm_link() -> None:
    assert "lastfm_link" not in _sql(generation_state_store._BOOTSTRAP_MISSING)
    assert "lastfm_link" not in _sql(generation_report._REQUEST_GENERATION)


def test_el_reclamo_une_lastfm_link_solo_de_forma_opcional() -> None:
    sql = _sql(generation_state_store._CLAIM_NEXT)
    assert "LEFT JOIN lastfm_link l ON l.user_id = s.user_id AND l.status = 'linked'" in sql


def test_la_guarda_del_worker_compara_la_epoca_sin_leer_app_user() -> None:
    assert _sql(generation_state_store._EPOCH_HOLDS) == (
        "SELECT 1 FROM mix_generation_state WHERE user_id = :user_id AND purge_epoch = :epoch"
    )
    assert not hasattr(mix_publisher_store, "_READ_USER")
    assert not hasattr(recommendation_store, "_READ_USER")


def _integrity_error(sqlstate: str, constraint_name: str) -> IntegrityError:
    driver_error = SimpleNamespace(sqlstate=sqlstate, constraint_name=constraint_name)
    return IntegrityError("INSERT", {}, driver_error)  # type: ignore[arg-type]


def test_la_clave_foranea_de_la_cuenta_es_cuenta_borrada() -> None:
    assert is_account_gone(_integrity_error("23503", "mix_user_id_fkey"))
    assert is_account_gone(_integrity_error("23503", "recommendation_set_user_id_fkey"))


@pytest.mark.parametrize(
    ("sqlstate", "constraint"),
    [("23503", "mix_item_track_id_fkey"), ("23505", "mix_user_id_fkey"), ("23503", "")],
)
def test_otra_violacion_no_es_cuenta_borrada(sqlstate: str, constraint: str) -> None:
    assert not is_account_gone(_integrity_error(sqlstate, constraint))


@pytest.mark.asyncio
async def test_el_decorador_devuelve_el_resultado_solo_si_la_cuenta_desaparecio() -> None:
    @when_account_gone("perdida")
    async def escribir(error: IntegrityError | None) -> str:
        if error is not None:
            raise error
        return "escrita"

    assert await escribir(None) == "escrita"
    assert await escribir(_integrity_error("23503", "mix_user_id_fkey")) == "perdida"
    with pytest.raises(IntegrityError):
        await escribir(_integrity_error("23503", "mix_item_track_id_fkey"))


def test_la_guarda_de_la_api_bloquea_la_cuenta() -> None:
    sql = _sql(radio_request._USER_EXISTS)
    assert "FROM app_user WHERE id = :user_id FOR SHARE" in sql
    assert "lastfm" not in sql


class _EngineFalso:
    def __init__(self, row: Any) -> None:
        self._row = row

    def begin(self) -> "_EngineFalso":
        return self

    async def __aenter__(self) -> "_EngineFalso":
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def execute(self, *_: Any, **__: Any) -> Any:
        return SimpleNamespace(first=lambda: self._row)


@pytest.mark.asyncio
async def test_un_turno_sin_vinculo_se_reclama_con_clave_none() -> None:
    user_id = uuid.uuid4()
    row = SimpleNamespace(user_id=user_id, lastfm_username_key=None, purge_epoch=3)
    store = PostgresGenerationStateStore(_EngineFalso(row))  # type: ignore[arg-type]
    claimed = await store.claim_next()
    assert claimed == ClaimedTurn(user_id=user_id, username_key=None, purge_epoch=3)
    assert claimed.guard == TurnGuard(user_id, 3)
