"""M15 S3d: la 0038 revoca antes de conceder y comprueba por lista permitida.

Estática, sobre el texto de la migración. El comportamiento (`permission denied`
columna a columna, `MLR03` en vivo) lo ve la prueba de integración S3d-IT.
"""

from __future__ import annotations

import ast
from pathlib import Path

_MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "melora"
    / "migrations"
    / "versions"
    / "0038_download_scheduler_worker_grants.py"
)


def _source() -> str:
    return _MIGRATION.read_text(encoding="utf-8")


def _literal(name: str) -> tuple[str, ...]:
    for node in ast.parse(_source()).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} no está definida como tupla literal")


def test_la_migracion_encadena_con_la_0037() -> None:
    source = _source()
    assert 'down_revision: Union[str, None] = "0037_download_scheduler_claim"' in source
    revision = next(
        line.split('"')[1] for line in source.splitlines() if line.startswith("revision:")
    )
    assert len(revision) <= 32, "alembic_version.version_num es varchar(32)"


def test_los_revoke_de_tabla_van_antes_que_los_grant_de_columnas() -> None:
    source = _source()
    upgrade = source[source.index("def upgrade()") : source.index("def downgrade()")]
    last_revoke = max(upgrade.index("REVOKE INSERT, UPDATE ON public.job_attempt"),
                      upgrade.index("REVOKE UPDATE ON public.acquisition_job"))
    first_grant = min(upgrade.index("GRANT UPDATE ("), upgrade.index("GRANT UPDATE (", upgrade.index("GRANT UPDATE (") + 1))
    assert last_revoke < first_grant
    assert upgrade.index("_verify_privileges(worker_role)") > first_grant


def test_las_listas_concedidas_excluyen_las_ataduras_del_planificador() -> None:
    job = _literal("_WORKER_JOB_UPDATE_COLUMNS")
    attempt = _literal("_WORKER_ATTEMPT_UPDATE_COLUMNS")
    for forbidden in ("locked_by", "lease_expires_at", "first_eligible_at",
                      "admin_priority", "cancel_requested", "track_id", "variant_key", "id"):
        assert forbidden not in job
    for forbidden in ("scheduler_outcome", "started_at", "attempt_no", "job_id",
                      "worker_id", "id"):
        assert forbidden not in attempt


def test_la_comprobacion_lee_information_schema_y_usa_mlr07() -> None:
    source = _source()
    assert "information_schema.columns" in source
    assert "has_column_privilege" in source and "has_table_privilege" in source
    assert "ERRCODE = 'MLR07'" in source
    assert "ERRCODE = 'MLR03'" in source
    assert "WHEN (OLD.ended_at IS NOT NULL)" in source
