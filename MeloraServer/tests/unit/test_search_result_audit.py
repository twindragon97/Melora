"""S16: el ajuste del tope diario, el error y las dos acciones (sin base de datos)."""

from __future__ import annotations

import pytest

from melora.audit.entry import AuditAction, ChangeSummary, SummaryKey, VideoId
from melora.audit.search_result_audit import (
    DEFAULT_SEARCH_RESULT_DAILY_CAP,
    SEARCH_RESULT_DAILY_CAP_ERROR_CODE,
    SearchResultDailyCapReachedError,
)
from melora.platform.config import (
    SEARCH_RESULT_DAILY_CAP_ENV,
    ConfigurationError,
    load_search_result_daily_cap,
)

_VIDEO_ID = "dQw4w9WgXcQ"


def test_el_tope_diario_por_defecto_es_100(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(SEARCH_RESULT_DAILY_CAP_ENV, raising=False)
    assert DEFAULT_SEARCH_RESULT_DAILY_CAP == 100
    assert load_search_result_daily_cap() == 100


def test_el_tope_diario_vacio_cuenta_como_ausente(monkeypatch: pytest.MonkeyPatch) -> None:
    # `docker-compose.yml` pasa `${VAR:-}`: sin configurar llega como "".
    monkeypatch.setenv(SEARCH_RESULT_DAILY_CAP_ENV, "")
    assert load_search_result_daily_cap() == 100


def test_el_tope_diario_se_lee_del_entorno_y_el_minimo_es_1(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(SEARCH_RESULT_DAILY_CAP_ENV, "1")
    assert load_search_result_daily_cap() == 1
    monkeypatch.setenv(SEARCH_RESULT_DAILY_CAP_ENV, "250")
    assert load_search_result_daily_cap() == 250


@pytest.mark.parametrize("raw", ["0", "-5", "abc", "1.5"])
def test_el_tope_diario_invalido_no_arranca(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv(SEARCH_RESULT_DAILY_CAP_ENV, raw)
    with pytest.raises(ConfigurationError):
        load_search_result_daily_cap()


def test_el_error_del_tope_tiene_codigo_estable_y_429() -> None:
    error = SearchResultDailyCapReachedError(limit=100)
    assert error.code == SEARCH_RESULT_DAILY_CAP_ERROR_CODE == "search_result_daily_cap_reached"
    assert error.http_status == 429
    assert error.limit == 100


def test_las_dos_acciones_tienen_identificador_estable() -> None:
    assert AuditAction.CATALOG_SEARCH_RESULT_CONFIRMED.value == "catalog.search_result.confirmed"
    assert AuditAction.CATALOG_SEARCH_RESULT_REUSED.value == "catalog.search_result.reused"


def test_el_resumen_lleva_el_video_id() -> None:
    summary = ChangeSummary.search_result(VideoId(_VIDEO_ID))
    assert summary.as_json() == {"video_id": _VIDEO_ID}


@pytest.mark.parametrize("bad", ["", "corto", "muy-largo-para-ser-un-id", "con espacios!", "a@b.c"])
def test_video_id_solo_admite_la_forma_de_un_id_de_video(bad: str) -> None:
    with pytest.raises(ValueError) as raised:
        VideoId(bad)
    assert bad not in str(raised.value) or bad == ""


def test_una_cadena_libre_sigue_sin_caber_en_el_resumen() -> None:
    with pytest.raises(TypeError):
        ChangeSummary(facts=((SummaryKey.VIDEO_ID, _VIDEO_ID),))  # type: ignore[arg-type]
