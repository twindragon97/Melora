"""S12b: una carátula desalojada no se re-descarga en segundo plano hasta que alguien la vuelve a ver.

Son pruebas del texto de las sentencias: que PostgreSQL las evalúe así es cosa de la integración.
"""

from __future__ import annotations

import re

from melora.media import artwork_fetch_store, artwork_refs

_EVICTED_EXCLUSION = (
    "AND NOT (evicted_at IS NOT NULL "
    "AND (last_accessed_at IS NULL OR last_accessed_at <= evicted_at))"
)


def _sql(statement: object) -> str:
    return re.sub(r"\s+", " ", str(statement))


def test_background_claim_skips_evicted_row_not_accessed_since() -> None:
    assert _EVICTED_EXCLUSION in _sql(artwork_fetch_store._CLAIM_SQL)


def test_background_claim_takes_row_once_accessed_after_eviction() -> None:
    # La exclusión es `last_accessed_at <= evicted_at`: con un acceso posterior deja de aplicar.
    sql = _sql(artwork_fetch_store._CLAIM_SQL)
    assert "last_accessed_at <= evicted_at" in sql
    assert "last_accessed_at < evicted_at" not in sql.replace("<=", "")


def test_background_claim_keeps_original_conditions_for_never_evicted_rows() -> None:
    sql = _sql(artwork_fetch_store._CLAIM_SQL)
    assert "state IN ('pending', 'failed')" in sql
    assert "merged_into_id IS NULL" in sql
    assert "next_attempt_at IS NULL OR next_attempt_at <= now()" in sql
    assert "fetch_claimed_until IS NULL OR fetch_claimed_until < now()" in sql
    # Sólo se excluye si `evicted_at` está puesto: una `pending` nunca desalojada sigue entrando.
    assert "NOT (evicted_at IS NOT NULL" in sql


def test_fetch_through_claim_allows_evicted_rows() -> None:
    sql = _sql(artwork_fetch_store._CLAIM_ONE_SQL)
    assert "evicted_at" not in sql
    assert "merged_into_id IS NULL" in sql
    assert "fetch_claimed_until IS NULL OR fetch_claimed_until < now()" in sql
    assert "next_attempt_at IS NULL OR next_attempt_at <= now()" in sql


def test_publish_clears_evicted_at() -> None:
    assert "evicted_at = NULL" in _sql(artwork_fetch_store._PUBLISH_SQL)


def test_touch_bumps_evicted_row_even_within_one_day() -> None:
    sql = _sql(artwork_refs._TOUCH_SQL)
    assert "evicted_at IS NOT NULL AND last_accessed_at <= evicted_at" in sql
    # La guardia de un día sigue para las no desalojadas.
    assert "last_accessed_at < now() - interval '1 day'" in sql
