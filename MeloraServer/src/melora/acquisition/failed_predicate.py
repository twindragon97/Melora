"""Predicado SQL unico de «job fallido que cuenta» (M24c-6 §6.3.1, Decision 2).

Lo comparten las cifras de la cola admin (`_STATS_SQL`) y el futuro reintento masivo, para que el
`expected` del POST case siempre con el numero que ve el admin.

Se usa sobre una fila por job que expone estas columnas: `state`, `failure_class`,
`has_non_cancelled_requester` (`bool_or(jr.state <> 'cancelled')`) y `track_unavailable`
(`TRACK_UNAVAILABLE_SQL`, evaluado con el alias `j` de `acquisition_job`).

Un fallido deja de contar cuando su pista ya se puede reproducir: misma regla que
`catalog/availability.py` y que `_LIST_OWN_FAILED_JOBS_SQL`.
"""

from __future__ import annotations

from melora.acquisition.models import RETRYABLE_FAILURES

RETRYABLE_FAILURES_SQL = "(" + ", ".join(f"'{failure.value}'" for failure in sorted(RETRYABLE_FAILURES)) + ")"

TRACK_UNAVAILABLE_SQL = (
    "NOT EXISTS (SELECT 1 FROM track_asset ta JOIN audio_asset a ON a.id = ta.asset_id "
    "WHERE ta.track_id = j.track_id AND a.state = 'available')"
)

COUNTED_FAILED_SQL = "state = 'failed' AND has_non_cancelled_requester AND track_unavailable"

COUNTED_RETRYABLE_FAILED_SQL = f"{COUNTED_FAILED_SQL} AND failure_class IN {RETRYABLE_FAILURES_SQL}"
