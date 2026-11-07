"""Lectura de auditoría sin base de datos: cursor, filtro de actor y la forma
de las sentencias (M5b paso 8).
"""

from __future__ import annotations

import base64
import uuid
from datetime import datetime, timezone

import pytest

from melora.audit.reading import (
    AuditActorFilter,
    AuditFilters,
    InvalidAuditActorFilterError,
    InvalidAuditCursorError,
    _build_query,
    _decode_cursor,
    _encode_cursor,
    parse_actor_filter,
)
from melora.audit.tombstone import generate_pseudonym


def _raw_cursor(payload: str) -> str:
    return base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")


def test_el_cursor_viaja_y_vuelve_sin_perder_microsegundos() -> None:
    occurred_at = datetime(2026, 10, 2, 12, 30, 15, 123456, tzinfo=timezone.utc)
    event_id = uuid.uuid4()

    assert _decode_cursor(_encode_cursor(occurred_at, event_id)) == (occurred_at, event_id)


@pytest.mark.parametrize(
    "cursor",
    [
        "no-es-base64!!",
        "A" * 500,
        _raw_cursor("sin separador"),
        _raw_cursor("123\x1fno-es-un-uuid"),
        _raw_cursor(f"abc\x1f{uuid.uuid4()}"),
        _raw_cursor(f"123\x00\x1f{uuid.uuid4()}"),
        _raw_cursor(f"123\x1f{uuid.uuid4()}\x00"),
        _raw_cursor(f"{'9' * 18}\x1f{uuid.uuid4()}"),
        _raw_cursor(f"-5\x1f{uuid.uuid4()}"),
        "ñ",
    ],
)
def test_un_cursor_manipulado_es_un_error_de_dominio(cursor: str) -> None:
    with pytest.raises(InvalidAuditCursorError):
        _decode_cursor(cursor)


def test_el_filtro_de_actor_distingue_usuario_de_seudonimo() -> None:
    user_id = uuid.uuid4()
    pseudonym = generate_pseudonym()

    assert parse_actor_filter(str(user_id)) == AuditActorFilter(user_id=user_id)
    assert parse_actor_filter(pseudonym) == AuditActorFilter(pseudonym=pseudonym)


@pytest.mark.parametrize(
    "raw",
    [
        "deleted-user:",
        "deleted-user:ILOU" + "0" * 22,
        "deleted-user:" + "a" * 26,
        "deleted-user:" + "0" * 27,
        "deleted-user:" + "0" * 26 + "\n",
        "no-es-nada",
        "' OR 1=1 --",
    ],
)
def test_el_filtro_de_actor_rechaza_lo_que_no_es_ninguno_de_los_dos(raw: str) -> None:
    with pytest.raises(InvalidAuditActorFilterError):
        parse_actor_filter(raw)


def test_ninguna_sentencia_de_lectura_nombra_tombstones_ni_usuarios() -> None:
    """Propiedad 1: nada de lo que se ejecuta puede resolver un seudónimo.

    Con **todos** los filtros activos a la vez, que es la sentencia más grande
    que este módulo puede construir.
    """
    every_filter = AuditFilters(
        action="users.create",
        resource_type="session",
        resource_id="abc",
        occurred_from=datetime(2026, 1, 1, tzinfo=timezone.utc),
        occurred_to=datetime(2026, 12, 31, tzinfo=timezone.utc),
        actor=AuditActorFilter(pseudonym=generate_pseudonym()),
    )
    cursor = _encode_cursor(datetime(2026, 6, 1, tzinfo=timezone.utc), uuid.uuid4())

    for sql in (_build_query(AuditFilters(), None)[0], _build_query(every_filter, cursor)[0]):
        lowered = sql.lower()
        assert "from audit_event" in lowered
        for forbidden in ("user_tombstone", "app_user", "subject_digest", "join", "union", ";"):
            assert forbidden not in lowered, forbidden


def test_los_valores_del_cliente_viajan_como_parametros_no_en_el_sql() -> None:
    marker = "marcador-del-cliente"
    sql, parameters = _build_query(AuditFilters(resource_type="session", resource_id=marker), None)

    assert marker not in sql
    assert parameters["resource_id"] == marker


def test_la_familia_de_accion_filtra_por_el_primer_segmento_y_viaja_como_parametro() -> None:
    sql, parameters = _build_query(AuditFilters(action_family="users"), None)

    assert "split_part(action, '.', 1) = :action_family" in sql
    assert parameters["action_family"] == "users"
    assert "users" not in sql.replace("split_part", "").replace(":action_family", "")


def test_la_consulta_http_acepta_familia_y_rechaza_lo_que_no_es_una_familia() -> None:
    from pydantic import ValidationError

    from melora.interfaces.http.routes.admin_audit import AuditListQuery

    assert AuditListQuery(action_family="users").to_filters().action_family == "users"
    for bad in ("users.disable", "Users", "u%", "", "x" * 33):
        with pytest.raises(ValidationError):
            AuditListQuery(action_family=bad)
