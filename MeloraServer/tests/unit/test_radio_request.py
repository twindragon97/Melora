"""«Go to radio»: las reglas puras de `radio_request` (semilla, desalojo, demanda)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from types import SimpleNamespace
from typing import Any

from melora.personalization import radio_request
from melora.personalization.mix_models import RadioEntryKind
from melora.platform.errors import DatabaseUnavailableError, PersonalizationLockTimeoutError
from melora.personalization.radio_request import (
    RADIO_ON_DEMAND_MAX_PER_USER,
    RadioStatus,
    demand_for_request,
    radio_is_stale,
    radios_to_evict,
    request_radio,
    seed_from_artist_name,
)

_T0 = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)


class _ConexionFalsa:
    """Responde al `SELECT` de la cuenta y de la radio existente y anota las sentencias de escritura."""

    def __init__(self, existing: Any, *, user_exists: bool = True) -> None:
        self._existing = existing
        self._user_exists = user_exists
        self.sentencias: list[str] = []
        self.escrituras: list[tuple[str, dict[str, Any]]] = []
        #: Los cerrojos de personalización y la lectura de `app_user`, en el orden en que se piden.
        self.cerrojos: list[str] = []

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> Any:
        sql = str(statement)
        self.sentencias.append(sql)
        if "FROM app_user" in sql:
            self.cerrojos.append("app_user")
            return SimpleNamespace(first=lambda: (1,) if self._user_exists else None)
        if "FOR UPDATE" in sql and "FROM mix WHERE" in sql:
            return SimpleNamespace(first=lambda: self._existing)
        self.escrituras.append((sql, params or {}))
        return SimpleNamespace()


async def _pedir_radio_existente(
    monkeypatch: pytest.MonkeyPatch,
    *,
    item_count: int,
    is_filling: bool,
    due_in: timedelta,
    user_exists: bool = True,
    vence_el_16: bool = False,
) -> tuple[Any, _ConexionFalsa]:
    mix_id = uuid.uuid4()
    existing = SimpleNamespace(
        id=mix_id, next_due_at=_T0 + due_in, is_filling=is_filling, item_count=item_count
    )
    connection = _ConexionFalsa(existing, user_exists=user_exists)

    async def semilla(*_: Any) -> Any:
        return seed_from_artist_name("AC/DC")

    async def sin_cerrojo(conexion: _ConexionFalsa, **__: Any) -> None:
        conexion.cerrojos.append("14")

    async def puerta_de_instancia(conexion: _ConexionFalsa, *, exclusive: bool) -> None:
        conexion.cerrojos.append("17 exclusiva" if exclusive else "17 compartida")

    async def cerrojo_de_usuario(conexion: _ConexionFalsa, user_id: uuid.UUID) -> None:
        if vence_el_16:
            raise PersonalizationLockTimeoutError("vencida")
        conexion.cerrojos.append("16")

    async def sin_demanda(*_: Any, **__: Any) -> None:
        return None

    async def resumen(*_: Any) -> str:
        return "resumen"

    monkeypatch.setattr(radio_request, "_seed_of", semilla)
    monkeypatch.setattr(radio_request, "acquire_radio_request_lock", sin_cerrojo)
    monkeypatch.setattr(radio_request, "acquire_personalization_instance_gate", puerta_de_instancia)
    monkeypatch.setattr(radio_request, "acquire_personalization_user_lock", cerrojo_de_usuario)
    monkeypatch.setattr(radio_request, "_mark_demand", sin_demanda)
    monkeypatch.setattr(radio_request, "_summary", resumen)
    outcome = await request_radio(
        connection, uuid.uuid4(), RadioEntryKind.ARTIST, uuid.uuid4(), _T0, session_id=None  # type: ignore[arg-type]
    )
    return outcome, connection


def _reabre_en_llenado(connection: _ConexionFalsa) -> list[dict[str, Any]]:
    return [params for sql, params in connection.escrituras if "SET is_filling = true" in sql]


@pytest.mark.asyncio
async def test_pedir_de_nuevo_una_radio_vacia_y_cerrada_la_devuelve_a_llenado(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome, connection = await _pedir_radio_existente(
        monkeypatch, item_count=0, is_filling=False, due_in=timedelta(hours=1)
    )
    assert outcome.status is RadioStatus.REGENERATING
    assert len(_reabre_en_llenado(connection)) == 1


@pytest.mark.asyncio
async def test_pedir_de_nuevo_una_radio_vieja_con_pistas_no_toca_is_filling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome, connection = await _pedir_radio_existente(
        monkeypatch, item_count=7, is_filling=False, due_in=timedelta(minutes=-1)
    )
    assert outcome.status is RadioStatus.REGENERATING
    assert _reabre_en_llenado(connection) == []


@pytest.mark.asyncio
async def test_la_guarda_es_la_cuenta_y_no_el_vinculo_de_lastfm(monkeypatch: pytest.MonkeyPatch) -> None:
    outcome, connection = await _pedir_radio_existente(
        monkeypatch, item_count=7, is_filling=False, due_in=timedelta(hours=1)
    )
    assert outcome.status is RadioStatus.FRESH
    assert not any("lastfm_link" in sql for sql in connection.sentencias)
    assert any("FROM app_user" in sql and "FOR SHARE" in sql for sql in connection.sentencias)


@pytest.mark.asyncio
async def test_los_cerrojos_van_en_orden_14_17_compartida_16_y_despues_la_cuenta(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, connection = await _pedir_radio_existente(
        monkeypatch, item_count=7, is_filling=False, due_in=timedelta(hours=1)
    )
    assert connection.cerrojos == ["14", "17 compartida", "16", "app_user"]


@pytest.mark.asyncio
async def test_si_vence_un_cerrojo_de_personalizacion_sale_como_base_no_disponible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(DatabaseUnavailableError):
        await _pedir_radio_existente(
            monkeypatch, item_count=7, is_filling=False, due_in=timedelta(hours=1), vence_el_16=True
        )


@pytest.mark.asyncio
async def test_sin_cuenta_no_se_toca_nada(monkeypatch: pytest.MonkeyPatch) -> None:
    outcome, connection = await _pedir_radio_existente(
        monkeypatch, item_count=7, is_filling=False, due_in=timedelta(minutes=-1), user_exists=False
    )
    assert outcome.status is RadioStatus.LINK_MISSING
    assert connection.escrituras == []


def test_el_titulo_es_siempre_artista_radio_y_la_clave_es_la_normalizada() -> None:
    seed = seed_from_artist_name("  AC/DC ")
    assert seed is not None
    assert seed.title == "AC/DC Radio"
    assert seed.name == "AC/DC"
    lower = seed_from_artist_name("ac/dc")
    assert lower is not None and seed.key == lower.key


@pytest.mark.parametrize("name", [None, "", "   "])
def test_un_artista_sin_nombre_no_da_semilla(name: str | None) -> None:
    assert seed_from_artist_name(name) is None


def test_un_nombre_larguisimo_no_rompe_el_tope_de_200_del_titulo() -> None:
    seed = seed_from_artist_name("x" * 500)
    assert seed is not None
    assert len(seed.title) == 200 and seed.title.endswith(" Radio")
    assert len(seed.name) == 200


def test_se_desaloja_la_mas_antigua_al_pasar_del_tope() -> None:
    rows = [(uuid.UUID(int=i), _T0 + timedelta(minutes=i)) for i in range(RADIO_ON_DEMAND_MAX_PER_USER + 2)]
    assert radios_to_evict(rows) == [uuid.UUID(int=1), uuid.UUID(int=0)]


def test_no_se_desaloja_nada_con_el_tope_justo() -> None:
    rows = [(uuid.UUID(int=i), _T0 + timedelta(minutes=i)) for i in range(RADIO_ON_DEMAND_MAX_PER_USER)]
    assert radios_to_evict(rows) == []


def test_el_desalojo_no_depende_del_orden_de_las_filas() -> None:
    rows = [(uuid.UUID(int=i), _T0 + timedelta(minutes=i)) for i in range(4)]
    assert radios_to_evict(list(reversed(rows)), max_per_user=3) == [uuid.UUID(int=0)]


@pytest.mark.parametrize(
    ("current", "is_new", "expected"),
    [
        ("none", True, "filling"),
        ("none", False, "regeneration"),
        ("filling", True, None),
        ("filling", False, "regeneration"),
        ("initial", True, None),
        ("initial", False, None),
        ("regeneration", True, None),
        ("regeneration", False, None),
    ],
)
def test_la_demanda_nunca_baja_initial_ni_regeneration(current: str, is_new: bool, expected: str | None) -> None:
    assert demand_for_request(current, is_new=is_new) == expected


@pytest.mark.parametrize(
    ("due_in", "item_count", "is_filling", "expected"),
    [
        (timedelta(hours=1), 5, False, False),
        (timedelta(hours=1), 0, True, False),
        (timedelta(0), 5, False, True),
        (timedelta(minutes=-1), 5, False, True),
        (timedelta(hours=1), 0, False, True),
    ],
)
def test_vieja_es_vencida_o_cerrada_sin_material(
    due_in: timedelta, item_count: int, is_filling: bool, expected: bool
) -> None:
    assert radio_is_stale(_T0 + due_in, item_count=item_count, is_filling=is_filling, now=_T0) is expected
