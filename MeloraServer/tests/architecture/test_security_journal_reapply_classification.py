"""M25 P4 BAJA-2: todo tipo del catalogo del diario esta clasificado a proposito en el plan de reaplicacion.

Sin esta prueba, un tipo nuevo en `JOURNAL_KINDS` que nadie contemple en `reapply_plan.py` haria que una
restauracion dejara ese cambio sin reaplicar, en silencio. La lista de aqui es independiente del plan a proposito:
obliga a decidir la categoria dos veces, una en cada sitio.
"""

from __future__ import annotations

from melora.identity.permissions import REVOCABLE_PERMISSIONS, Permission, Role
from melora.platform.security_journal import reapply_plan
from melora.platform.security_journal.format import JOURNAL_KINDS

REAPPLIED = "reaplicado"
REJECTED = "rechazado"
IGNORED = "ignorado"

#: Categoria de cada tipo del catalogo. Un tipo nuevo se anade aqui Y se trata en `plan_security_reapply`.
KIND_CLASSIFICATION = {
    "journal_initialized": IGNORED,
    "user_deleted": IGNORED,  # lo reaplican los pasos 3 a 5, no el planificador de seguridad
    "user_disabled": REAPPLIED,
    "user_enabled": REAPPLIED,
    "role_changed": REAPPLIED,
    "permissions_changed": REAPPLIED,
    "owner_transferred": REAPPLIED,
    "credential_changed": REAPPLIED,  # D-88 impide restaurar el hash: se marca al sujeto `must_change`
    "tombstones_overridden": IGNORED,
    "external_account_unlinked": REAPPLIED,  # fail safe (ADR-0012): se vuelve a eliminar la credencial restaurada
}


def test_todo_tipo_del_catalogo_esta_clasificado_y_no_sobra_ninguno() -> None:
    catalog = set(JOURNAL_KINDS)
    classified = set(KIND_CLASSIFICATION)
    unclassified = sorted(catalog - classified)
    stale = sorted(classified - catalog)
    assert not unclassified, (
        f"Tipos del catalogo sin clasificar: {unclassified}. Decide si se reaplican, se rechazan o se ignoran: "
        "tratalos en `plan_security_reapply` (reapply_plan.py) y anadelos a KIND_CLASSIFICATION en esta prueba."
    )
    assert not stale, f"KIND_CLASSIFICATION nombra tipos que ya no estan en el catalogo: {stale}"


def test_la_clasificacion_coincide_con_el_plan() -> None:
    reapplied = {
        reapply_plan.USER_DISABLED_KIND,
        reapply_plan.USER_ENABLED_KIND,
        reapply_plan.ROLE_CHANGED_KIND,
        reapply_plan.PERMISSIONS_CHANGED_KIND,
        reapply_plan.OWNER_TRANSFERRED_KIND,
        reapply_plan.EXTERNAL_ACCOUNT_UNLINKED_KIND,
        reapply_plan.CREDENTIAL_CHANGED_KIND,
    }
    assert reapplied == {kind for kind, category in KIND_CLASSIFICATION.items() if category == REAPPLIED}
    assert set(reapply_plan._NOT_THIS_PIECE_KINDS) == {
        kind for kind, category in KIND_CLASSIFICATION.items() if category == IGNORED
    }
    # Hoy ninguno se rechaza por tipo: el plan rechaza con JournalReconciliationError todo lo que no reconoce.
    assert not [kind for kind, category in KIND_CLASSIFICATION.items() if category == REJECTED]


def test_los_roles_duplicados_en_el_plan_coinciden_con_el_enum_role() -> None:
    # `platform` no importa de `identity`, asi que el plan repite los valores; una prueba si puede importar de ambos.
    assert reapply_plan._VALID_ROLES == {str(role) for role in Role}


def test_los_permisos_nombrables_duplicados_en_el_plan_coinciden_con_el_enum_permission() -> None:
    assert reapply_plan._CATALOGUED_PERMISSION_NAMES == {str(permission) for permission in Permission}


def test_los_permisos_revocables_duplicados_en_el_plan_coinciden_con_el_original() -> None:
    assert reapply_plan._REVOCABLE_PERMISSION_NAMES == {str(permission) for permission in REVOCABLE_PERMISSIONS}
