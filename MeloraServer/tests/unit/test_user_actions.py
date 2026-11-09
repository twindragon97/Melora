"""Reglas de objetivo ampliadas de M24a-2 S1 (ADR-0039 §8) y tabla `actions`.

Dominio puro. Una prueba negativa por regla, con su código estable exacto.
"""

from __future__ import annotations

import uuid

import pytest

from melora.identity.permissions import (
    REVOCABLE_PERMISSIONS,
    Permission,
    Role,
    UserAction,
    UserRef,
    can_act_on,
    check_permission_changes,
    compute_user_actions,
    resolve_permissions,
    revocable_permissions_for,
)


def _user(role: Role) -> UserRef:
    return UserRef(id=uuid.uuid4(), role=role)


def _denied(action: UserAction, actor: UserRef, target: UserRef, **kw):
    decision = can_act_on(actor, target, action, **kw)
    assert decision.allowed is False
    return decision.reason


@pytest.mark.parametrize(
    ("action", "extra"),
    [
        (UserAction.ASSIGN_ROLE, {"new_role": Role.LISTENER}),
        (UserAction.DISABLE, {}),
        (UserAction.ENABLE, {"target_disabled": True}),
        (UserAction.EDIT_PERMISSIONS, {}),
        (UserAction.RESET_PASSWORD, {}),
        (UserAction.DELETE, {}),
    ],
)
def test_nadie_actua_sobre_si_mismo(action: UserAction, extra: dict) -> None:
    admin = _user(Role.ADMIN)

    assert _denied(action, admin, admin, **extra) == "users.target_is_self"


def test_el_propio_owner_tampoco_se_desactiva_ni_toca_sus_permisos() -> None:
    owner = _user(Role.OWNER)

    assert _denied(UserAction.DISABLE, owner, owner) == "users.target_is_self"
    assert (
        _denied(UserAction.EDIT_PERMISSIONS, owner, owner) == "users.target_is_self"
    )


def test_el_rol_owner_no_se_asigna() -> None:
    reason = _denied(
        UserAction.ASSIGN_ROLE,
        _user(Role.OWNER),
        _user(Role.LISTENER),
        new_role=Role.OWNER,
    )

    assert reason == "users.role_not_assignable"


def test_el_rol_del_owner_no_se_cambia() -> None:
    """Desde `owner` tampoco: solo `owner.transfer` mueve la propiedad."""
    other_owner = _user(Role.OWNER)  # inalcanzable en vivo, pero la regla es de dominio

    reason = _denied(
        UserAction.ASSIGN_ROLE,
        _user(Role.OWNER),
        other_owner,
        new_role=Role.LISTENER,
    )

    assert reason == "users.role_not_assignable"


def test_un_admin_no_actua_sobre_otro_admin_en_ninguna_accion() -> None:
    for action in (UserAction.DISABLE, UserAction.EDIT_PERMISSIONS, UserAction.DELETE):
        reason = _denied(action, _user(Role.ADMIN), _user(Role.ADMIN))
        assert reason == "users.target_is_peer_admin"


def test_un_admin_no_actua_sobre_el_owner_en_ninguna_accion() -> None:
    for action in (UserAction.DISABLE, UserAction.EDIT_PERMISSIONS, UserAction.DELETE):
        reason = _denied(action, _user(Role.ADMIN), _user(Role.OWNER))
        assert reason == "users.target_is_owner"


@pytest.mark.parametrize("action", [UserAction.DISABLE, UserAction.DELETE])
def test_el_owner_no_se_desactiva_ni_se_elimina(action: UserAction) -> None:
    other_owner = _user(Role.OWNER)

    assert _denied(action, _user(Role.OWNER), other_owner) == "users.target_is_owner"


def test_solo_el_owner_concede_admin() -> None:
    reason = _denied(
        UserAction.ASSIGN_ROLE,
        _user(Role.ADMIN),
        _user(Role.LISTENER),
        new_role=Role.ADMIN,
    )

    assert reason == "auth.permission_denied"


@pytest.mark.parametrize(
    "action",
    [
        UserAction.DISABLE,
        UserAction.ASSIGN_ROLE,
        UserAction.EDIT_PERMISSIONS,
        UserAction.RESET_PASSWORD,
        UserAction.MAKE_OWNER,
    ],
)
def test_un_usuario_desactivado_no_admite_estas_acciones(action: UserAction) -> None:
    extra = {"new_role": Role.ADMIN} if action is UserAction.ASSIGN_ROLE else {}

    reason = _denied(
        action, _user(Role.OWNER), _user(Role.LISTENER), target_disabled=True, **extra
    )

    assert reason == "users.target_disabled"


def test_un_usuario_desactivado_si_se_reactiva_se_ve_y_se_elimina() -> None:
    owner, target = _user(Role.OWNER), _user(Role.LISTENER)

    for action in (UserAction.ENABLE, UserAction.DELETE, UserAction.VIEW):
        assert can_act_on(owner, target, action, target_disabled=True).allowed


def test_reactivar_a_un_usuario_activo_se_deniega() -> None:
    reason = _denied(UserAction.ENABLE, _user(Role.OWNER), _user(Role.LISTENER))

    assert reason == "users.target_not_disabled"


# ---------------------------------------------------------------------------
# Conjunto cerrado de concesiones
# ---------------------------------------------------------------------------


def test_el_conjunto_revocable_es_exactamente_downloads_request() -> None:
    """D-35: el único permiso retirable hoy. Escrito a mano, no derivado."""
    assert REVOCABLE_PERMISSIONS == frozenset({Permission.DOWNLOADS_REQUEST})


def test_un_permiso_fuera_del_conjunto_cerrado_no_es_revocable() -> None:
    owner_perms = resolve_permissions(Role.OWNER)

    decision = check_permission_changes(owner_perms, [Permission.AUDIT_READ])

    assert decision.allowed is False
    assert decision.reason == "users.permission_not_revocable"


def test_no_se_retira_un_permiso_que_el_actor_no_tiene() -> None:
    actor_sin_descargas = resolve_permissions(Role.ADMIN) - {
        Permission.DOWNLOADS_REQUEST
    }

    decision = check_permission_changes(
        actor_sin_descargas, [Permission.DOWNLOADS_REQUEST]
    )

    assert decision.allowed is False
    assert decision.reason == "users.permission_not_held"


def test_retirar_un_permiso_revocable_que_el_actor_tiene_se_permite() -> None:
    admin = resolve_permissions(Role.ADMIN)

    assert check_permission_changes(admin, [Permission.DOWNLOADS_REQUEST]).allowed
    assert check_permission_changes(admin, []).allowed


def test_los_revocables_del_actor_son_el_cerrado_interseccion_lo_que_tiene() -> None:
    admin = resolve_permissions(Role.ADMIN)

    assert revocable_permissions_for(admin) == {Permission.DOWNLOADS_REQUEST}
    assert revocable_permissions_for(admin - {Permission.DOWNLOADS_REQUEST}) == set()


# ---------------------------------------------------------------------------
# Tabla `actions`
# ---------------------------------------------------------------------------

_KEYS = {
    "disable",
    "enable",
    "change_role",
    "edit_permissions",
    "reset_password",
    "delete",
    "make_owner",
}


def _table(actor: UserRef, target: UserRef, *, disabled: bool = False):
    return compute_user_actions(
        actor, resolve_permissions(actor.role), target, target_disabled=disabled
    )


def _summary(table) -> dict[str, tuple[bool, str | None]]:
    return {key: (d.allowed, d.reason) for key, d in table.items()}


def test_owner_sobre_listener_activo() -> None:
    table = _table(_user(Role.OWNER), _user(Role.LISTENER))

    assert set(table) == _KEYS
    assert _summary(table) == {
        "disable": (True, None),
        "enable": (False, "users.target_not_disabled"),
        "change_role": (True, None),
        "edit_permissions": (True, None),
        "reset_password": (True, None),
        "delete": (True, None),
        "make_owner": (False, "users.target_not_active_admin"),
    }


def test_owner_sobre_listener_desactivado() -> None:
    table = _summary(_table(_user(Role.OWNER), _user(Role.LISTENER), disabled=True))

    assert table["enable"] == (True, None)
    assert table["disable"] == (False, "users.target_disabled")
    assert table["change_role"] == (False, "users.target_disabled")
    assert table["edit_permissions"] == (False, "users.target_disabled")
    # El desactivado gana a «no es Admin».
    assert table["make_owner"] == (False, "users.target_disabled")
    assert table["delete"] == (True, None)


def test_owner_sobre_admin() -> None:
    table = _summary(_table(_user(Role.OWNER), _user(Role.ADMIN)))

    assert table["make_owner"] == (True, None)
    assert table["disable"] == (True, None)
    assert table["change_role"] == (True, None)
    assert table["edit_permissions"] == (True, None)


def test_make_owner_motivos_por_caso() -> None:
    owner = _user(Role.OWNER)

    assert _summary(_table(owner, _user(Role.ADMIN)))["make_owner"] == (True, None)
    assert _summary(_table(owner, _user(Role.LISTENER)))["make_owner"] == (False, "users.target_not_active_admin")
    assert _summary(_table(owner, owner))["make_owner"] == (False, "users.target_is_self")
    assert _summary(_table(_user(Role.ADMIN), _user(Role.ADMIN)))["make_owner"] == (
        False,
        "users.target_is_peer_admin",
    )


def test_admin_sobre_listener_no_puede_hacer_admin() -> None:
    table = _summary(_table(_user(Role.ADMIN), _user(Role.LISTENER)))

    assert table["disable"] == (True, None)
    assert table["edit_permissions"] == (True, None)
    assert table["change_role"] == (False, "auth.permission_denied")
    assert table["make_owner"] == (False, "auth.permission_denied")


def test_admin_sobre_admin() -> None:
    table = _summary(_table(_user(Role.ADMIN), _user(Role.ADMIN)))

    for key in _KEYS:
        assert table[key] == (False, "users.target_is_peer_admin"), key


def test_admin_sobre_owner() -> None:
    table = _summary(_table(_user(Role.ADMIN), _user(Role.OWNER)))

    for key in _KEYS:
        assert table[key] == (False, "users.target_is_owner"), key


def test_cualquiera_sobre_si_mismo() -> None:
    owner = _user(Role.OWNER)

    for key, value in _summary(_table(owner, owner)).items():
        assert value == (False, "users.target_is_self"), key


def test_sin_users_manage_el_motivo_es_permiso_ausente() -> None:
    """Un Admin al que se le han quitado permisos de gestión: sin sorpresa."""
    actor = _user(Role.ADMIN)
    effective = resolve_permissions(actor.role) - {Permission.USERS_MANAGE}

    table = compute_user_actions(
        actor, effective, _user(Role.LISTENER), target_disabled=False
    )

    assert table["disable"].reason == "auth.permission_denied"
    assert table["edit_permissions"].reason == "auth.permission_denied"
