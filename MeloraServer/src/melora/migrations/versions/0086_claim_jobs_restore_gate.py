"""`melora_claim_jobs` exige `restore_reconciliation.state = 'idle'` (M25 P4, ADR-0010 §3.3.2 punto 4).

Revision ID: 0086_claim_jobs_restore_gate
Revises: 0085_restore_state_notify

### Que falta

ADR-0010 §3.3.2 punto 4 dice que, como defensa en profundidad, la consulta de reclamacion de jobs exige
`restore_reconciliation.state = 'idle'`. La funcion instalada (0037) no mencionaba la tabla: la defensa estaba
escrita y no implementada.

### El arreglo

Tras tomar la clave 4 y antes de tocar el planificador, la funcion lee `restore_reconciliation`. Si no hay fila con
`state = 'idle'` (incluida la ausencia de fila: falla cerrado) devuelve la fila centinela con `retry_after_ms` nulo,
la misma forma que la pausa del admin: «no hay nada que reclamar», sin escribir nada (ni siquiera el olvido
perezoso de la escalada).

Sin `GRANT`: es `SECURITY DEFINER` y la ejecuta `melora_owner`, que lee la tabla sin necesitar el `SELECT` que la
0084 dio a `melora_worker`; `CREATE OR REPLACE` conserva propietario y permisos (EXECUTE solo para el worker).

### Herencia del cuerpo

Se parte del cuerpo de la 0037 (la unica que define la funcion; la 0038 solo toca permisos), con `CREATE FUNCTION`
convertido en `CREATE OR REPLACE FUNCTION` para que `upgrade` sea idempotente. `downgrade` reinstala el cuerpo de
la 0037 tal cual. El sha256 congela el cuerpo heredado para que editar la 0037 no cambie esto en silencio.
"""

from __future__ import annotations

import hashlib
import importlib
from typing import Sequence, Union

from alembic import op

revision: str = "0086_claim_jobs_restore_gate"
down_revision: Union[str, None] = "0085_restore_state_notify"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# sha256 (UTF-8) de `_CLAIM_JOBS_FUNCTION` de la 0037.
_EXPECTED_0037_BODY_SHA256 = "81330765b9e182ab06b764489438d12d2b4263bd4d5d86b0a93391992aac8262"

_GATE_ANCHOR = """    PERFORM pg_catalog.pg_advisory_xact_lock(4, 0);
    SELECT * INTO s FROM public.acquisition_scheduler AS scheduler"""
_GATE = """    PERFORM pg_catalog.pg_advisory_xact_lock(4, 0);

    -- 1b. Compuerta de restauracion (ADR-0010 §3.3.2 punto 4): sin fila `idle` no hay nada que
    -- reclamar. Falla cerrado si la fila no existe. No escribe nada.
    IF NOT EXISTS (
        SELECT 1 FROM public.restore_reconciliation AS gate WHERE gate.state = 'idle'
    ) THEN
        retry_after_ms := NULL;
        RETURN NEXT;
        RETURN;
    END IF;

    SELECT * INTO s FROM public.acquisition_scheduler AS scheduler"""


def _inherited_body() -> str:
    # El nombre del modulo empieza por un digito: no se puede escribir en un `import`.
    base = importlib.import_module("melora.migrations.versions.0037_download_scheduler_claim")
    body = base._CLAIM_JOBS_FUNCTION
    actual = hashlib.sha256(body.encode("utf-8")).hexdigest()
    if actual != _EXPECTED_0037_BODY_SHA256:
        raise RuntimeError(
            f"0086: el cuerpo heredado de la 0037 ha cambiado (sha256 {actual}, esperado {_EXPECTED_0037_BODY_SHA256}). "
            "Revisa el cambio en la 0037; si es intencionado, actualiza _EXPECTED_0037_BODY_SHA256 aqui."
        )
    if body.count("CREATE FUNCTION public.melora_claim_jobs(") != 1:
        raise RuntimeError("0086: la cabecera de la 0037 ya no es como se esperaba")
    return body.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def _function_sql(*, gated: bool) -> str:
    body = _inherited_body()
    if not gated:
        return body
    if body.count(_GATE_ANCHOR) != 1:
        raise RuntimeError("0086: el arranque de la 0037 ya no es como se esperaba; la compuerta no tiene donde ir")
    return body.replace(_GATE_ANCHOR, _GATE)


def upgrade() -> None:
    op.execute(_function_sql(gated=True))


def downgrade() -> None:
    op.execute(_function_sql(gated=False))
