"""Disparadores del contador de versión de descargas (M19 S1b, ADR-0027 §2).

Revision ID: 0034_download_version_triggers
Revises: 0033_user_download_version
Create Date: 2026-10-20

`docs/specifications/m19-realtime.md` §1.1. Completa lo que S1a (`0033`) dejó
con `job_requester`: los disparadores de `acquisition_job`, `bulk_download_request`,
`bulk_download_item` y `match_resolution`, todos sobre el ayudante
`public.melora_bump_download_version(uuid)` de `0033`, que no se edita.

- Las funciones son `SECURITY DEFINER`, de `melora_owner`, con `search_path`
  fijo, tablas cualificadas con `public.` y `REVOKE ALL ... FROM PUBLIC`
  (igual que `0033`). Es lo que permite que un `UPDATE` confirmado por
  `melora_worker` (que no tiene ningún privilegio sobre `job_requester` ni
  `user_download_version`) suba el contador de los solicitantes: sin `DEFINER`
  el worker caería en bucle al confirmar.
- Todos son *constraint triggers* `DEFERRABLE INITIALLY DEFERRED FOR EACH ROW`:
  corren al confirmar y el memo por transacción del ayudante evita subir dos
  veces al mismo usuario.
- `acquisition_job` sólo dispara por `state`, `phase`, `attempts`,
  `failure_class` o `failure_reason`; no por el latido del lease ni por el
  progreso (`bytes_done`, `bytes_total`, `progress_updated_at`). Toca a los
  solicitantes `active` y, si el estado nuevo es terminal, también a los
  `paused`; nunca a `cancelled` ni `fulfilled`. Recorre por orden de `user_id`
  para que dos transacciones no se crucen al pedir el cerrojo de fila.
- `bulk_download_item` no tiene `user_id`: lo saca de su solicitud. Si la
  solicitud ya no existe (borrado en cascada) no hace nada: el disparador de la
  propia solicitud ya subió al usuario.
- `match_resolution.requested_by_user_id` nulo no hace nada.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0034_download_version_triggers"
down_revision: Union[str, None] = "0033_user_download_version"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_JOB_FUNCTION = """
CREATE FUNCTION public.melora_dv_acquisition_job_changed() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
DECLARE
    requester_user uuid;
    is_terminal boolean := NEW.state IN ('available', 'failed', 'cancelled');
BEGIN
    FOR requester_user IN
        SELECT requester.user_id
        FROM public.job_requester AS requester
        WHERE requester.job_id = NEW.id
          AND (requester.state = 'active' OR (is_terminal AND requester.state = 'paused'))
        ORDER BY requester.user_id
    LOOP
        PERFORM public.melora_bump_download_version(requester_user);
    END LOOP;
    RETURN NULL;
END;
$body$
"""

_BULK_REQUEST_FUNCTION = """
CREATE FUNCTION public.melora_dv_bulk_request_changed() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
BEGIN
    IF TG_OP = 'DELETE' THEN
        PERFORM public.melora_bump_download_version(OLD.user_id);
    ELSE
        PERFORM public.melora_bump_download_version(NEW.user_id);
    END IF;
    RETURN NULL;
END;
$body$
"""

_BULK_ITEM_FUNCTION = """
CREATE FUNCTION public.melora_dv_bulk_item_changed() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
DECLARE
    owner_id uuid;
    request_id uuid;
BEGIN
    IF TG_OP = 'DELETE' THEN
        request_id := OLD.bulk_id;
    ELSE
        request_id := NEW.bulk_id;
    END IF;
    SELECT request.user_id INTO owner_id
    FROM public.bulk_download_request AS request
    WHERE request.id = request_id;
    IF owner_id IS NOT NULL THEN
        PERFORM public.melora_bump_download_version(owner_id);
    END IF;
    RETURN NULL;
END;
$body$
"""

_MATCH_RESOLUTION_FUNCTION = """
CREATE FUNCTION public.melora_dv_match_resolution_changed() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
DECLARE
    owner_id uuid;
BEGIN
    IF TG_OP = 'DELETE' THEN
        owner_id := OLD.requested_by_user_id;
    ELSE
        owner_id := NEW.requested_by_user_id;
    END IF;
    IF owner_id IS NOT NULL THEN
        PERFORM public.melora_bump_download_version(owner_id);
    END IF;
    RETURN NULL;
END;
$body$
"""

_FUNCTION_SIGNATURES = (
    "public.melora_dv_acquisition_job_changed()",
    "public.melora_dv_bulk_request_changed()",
    "public.melora_dv_bulk_item_changed()",
    "public.melora_dv_match_resolution_changed()",
)

_TRIGGERS = (
    (
        "trg_acquisition_job_insert_download_version",
        "AFTER INSERT ON public.acquisition_job",
        "",
        "public.melora_dv_acquisition_job_changed()",
    ),
    (
        "trg_acquisition_job_update_download_version",
        "AFTER UPDATE ON public.acquisition_job",
        "WHEN ((OLD.state, OLD.phase, OLD.attempts, OLD.failure_class, OLD.failure_reason) "
        "IS DISTINCT FROM (NEW.state, NEW.phase, NEW.attempts, NEW.failure_class, "
        "NEW.failure_reason)) ",
        "public.melora_dv_acquisition_job_changed()",
    ),
    (
        "trg_bulk_request_download_version",
        "AFTER INSERT OR UPDATE OR DELETE ON public.bulk_download_request",
        "",
        "public.melora_dv_bulk_request_changed()",
    ),
    (
        "trg_bulk_item_download_version",
        "AFTER INSERT OR UPDATE OR DELETE ON public.bulk_download_item",
        "",
        "public.melora_dv_bulk_item_changed()",
    ),
    (
        "trg_match_resolution_download_version",
        "AFTER INSERT OR UPDATE OR DELETE ON public.match_resolution",
        "",
        "public.melora_dv_match_resolution_changed()",
    ),
)

_TRIGGER_TABLES = {
    "trg_acquisition_job_insert_download_version": "acquisition_job",
    "trg_acquisition_job_update_download_version": "acquisition_job",
    "trg_bulk_request_download_version": "bulk_download_request",
    "trg_bulk_item_download_version": "bulk_download_item",
    "trg_match_resolution_download_version": "match_resolution",
}


def upgrade() -> None:
    for function_sql in (
        _JOB_FUNCTION,
        _BULK_REQUEST_FUNCTION,
        _BULK_ITEM_FUNCTION,
        _MATCH_RESOLUTION_FUNCTION,
    ):
        op.execute(function_sql)
    for signature in _FUNCTION_SIGNATURES:
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
    for name, event, when, function in _TRIGGERS:
        op.execute(
            f"CREATE CONSTRAINT TRIGGER {name} {event} "
            f"DEFERRABLE INITIALLY DEFERRED FOR EACH ROW {when}"
            f"EXECUTE FUNCTION {function}"
        )


def downgrade() -> None:
    for name, table in _TRIGGER_TABLES.items():
        op.execute(f"DROP TRIGGER {name} ON public.{table}")
    for signature in reversed(_FUNCTION_SIGNATURES):
        op.execute(f"DROP FUNCTION {signature}")
