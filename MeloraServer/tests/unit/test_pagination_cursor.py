"""`platform/pagination.py` (M10 S2): el cursor no cambió de formato al mudarse.

Los valores esperados están **congelados**: salieron de `encode_cursor` tal como
estaba en `playback/history_store.py` (M8) antes de moverlo. Si alguien cambia el
formato, un cliente con un cursor ya entregado dejaría de poder paginar.
"""

from __future__ import annotations

import base64
import uuid
from datetime import UTC, datetime

import pytest

from melora.platform.pagination import InvalidCursorError, decode_cursor, encode_cursor

_CASES = [
    (
        datetime(2026, 10, 17, 12, 34, 56, 789012, tzinfo=UTC),
        uuid.UUID("0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b"),
        "MTc5MjI0MDQ5Njc4OTAxMnwwMTkwYTFiMi1jM2Q0LTdlNWYtOGE5Yi0wYzFkMmUzZjRhNWI=",
    ),
    (
        datetime(1970, 1, 1, tzinfo=UTC),
        uuid.UUID("00000000-0000-0000-0000-000000000000"),
        "MHwwMDAwMDAwMC0wMDAwLTAwMDAtMDAwMC0wMDAwMDAwMDAwMDA=",
    ),
    (
        datetime(2026, 1, 1, 0, 0, 0, 1, tzinfo=UTC),
        uuid.UUID("ffffffff-ffff-ffff-ffff-ffffffffffff"),
        "MTc2NzIyNTYwMDAwMDAwMXxmZmZmZmZmZi1mZmZmLWZmZmYtZmZmZi1mZmZmZmZmZmZmZmY=",
    ),
]


@pytest.mark.parametrize(("moment", "row_id", "frozen"), _CASES)
def test_el_cursor_sale_identico_byte_a_byte_al_de_m8(
    moment: datetime, row_id: uuid.UUID, frozen: str
) -> None:
    assert encode_cursor(moment, row_id) == frozen


@pytest.mark.parametrize(("moment", "row_id", "frozen"), _CASES)
def test_el_cursor_congelado_se_decodifica_a_lo_mismo(
    moment: datetime, row_id: uuid.UUID, frozen: str
) -> None:
    assert decode_cursor(frozen) == (moment, row_id)


def test_el_cursor_conserva_los_microsegundos() -> None:
    moment = datetime(2026, 10, 17, 0, 0, 0, 1, tzinfo=UTC)
    row_id = uuid.uuid4()

    assert decode_cursor(encode_cursor(moment, row_id)) == (moment, row_id)


@pytest.mark.parametrize(
    "cursor",
    [
        "no-es-base64url-!!",
        base64.urlsafe_b64encode(b"sin-separador").decode("ascii"),
        base64.urlsafe_b64encode(b"12|no-es-un-uuid").decode("ascii"),
        "a" * 129,
        "ñ",
    ],
)
def test_un_cursor_ilegible_se_rechaza(cursor: str) -> None:
    with pytest.raises(InvalidCursorError):
        decode_cursor(cursor)
