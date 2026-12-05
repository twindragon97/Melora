"""`identity/permissions.py`: catálogo, paquetes y reglas de objetivo (M5 §3).

Dominio puro, sin base de datos: la resolución de permisos y las reglas de
`canActOn` no necesitan PostgreSQL para ser correctas, y probarlas aquí las
deja cubiertas antes de que exista ningún endpoint que las use.
"""

from __future__ import annotations

import uuid

import pytest

from melora.identity.permissions import (
    OWNER_ONLY_PERMISSIONS,
    ROLE_PACKAGES,
    ActOnDecision,
    Permission,
    PermissionGrant,
    Role,
    UserAction,
    UserRef,
    can_act_on,
    has_permission,
    resolve_permissions,
)

# El catálogo de ADR-0006 §1, escrito a mano y **no derivado del enum**: si se
# derivara, la prueba aprobaría cualquier cambio que alguien hiciera en el
# enum, que es exactamente lo que no debe poder pasar sin que nadie lo note.
# Estos 25 nombres viajan en `permissions[]` y renombrar uno cuesta /api/v2.
_CATALOGO_CONGELADO = {
    "library.read",
    "library.manage.own",
    "playlists.manage.own",
    "playback.use",
    "profile.manage.own",
    "downloads.request",
    "downloads.manage.own",
    "downloads.queue.read",
    "downloads.queue.manage",
    "downloads.settings.manage",
    "catalog.correct",
    "media.delete",
    "users.read",
    "users.manage",
    "users.delete",
    "users.roles.assign",
    "users.roles.assign.admin",
    "invitations.manage",
    "server.settings.read",
    "server.settings.manage",
    "server.status.read",
    "providers.credentials.manage",
    "server.maintenance.run",
    "audit.read",
    "owner.transfer",
    "server.restore.notice.dismiss",
}


def test_el_catalogo_es_exactamente_el_de_adr_0006() -> None:
    assert {p.value for p in Permission} == _CATALOGO_CONGELADO
    assert len(_CATALOGO_CONGELADO) == 26


def test_ningun_identificador_nombra_una_pantalla() -> None:
    """Criterio 3 de D-77: un permiso describe qué se hace con los datos.

    No es una prueba de estilo. El catálogo anterior a D-77 mezclaba
    separadores y nombres de interfaz, y el coste de arreglarlo después de
    publicarlo habría sido una mayor de API entera.
    """
    prohibidos = ("screen", "tab", "button", "view", "panel", "_")
    for permiso in Permission:
        for palabra in prohibidos:
            assert palabra not in permiso.value, permiso.value
        assert permiso.value.islower()


def test_los_paquetes_de_rol_son_los_de_adr_0006() -> None:
    assert len(ROLE_PACKAGES[Role.LISTENER]) == 7
    assert len(ROLE_PACKAGES[Role.ADMIN]) == 23
    assert ROLE_PACKAGES[Role.OWNER] == frozenset(Permission)
    assert Permission.SERVER_RESTORE_NOTICE_DISMISS not in ROLE_PACKAGES[Role.ADMIN]


def test_admin_contiene_a_listener_y_le_faltan_exactamente_los_del_owner() -> None:
    assert ROLE_PACKAGES[Role.LISTENER] < ROLE_PACKAGES[Role.ADMIN]
    assert (
        ROLE_PACKAGES[Role.OWNER] - ROLE_PACKAGES[Role.ADMIN]
    ) == OWNER_ONLY_PERMISSIONS


def test_un_listener_no_puede_administrar_nada() -> None:
    listener = ROLE_PACKAGES[Role.LISTENER]
    for permiso in (
        Permission.USERS_READ,
        Permission.USERS_MANAGE,
        Permission.USERS_DELETE,
        Permission.INVITATIONS_MANAGE,
        Permission.SERVER_SETTINGS_READ,
        Permission.DOWNLOADS_QUEUE_READ,
        Permission.AUDIT_READ,
    ):
        assert permiso not in listener


def test_resolver_sin_excepciones_devuelve_el_paquete_del_rol() -> None:
    assert resolve_permissions(Role.LISTENER) == ROLE_PACKAGES[Role.LISTENER]


def test_una_concesion_individual_anade_un_permiso_que_el_rol_no_da() -> None:
    efectivos = resolve_permissions(
        Role.LISTENER,
        [PermissionGrant(Permission.DOWNLOADS_QUEUE_READ, granted=True)],
    )

    assert has_permission(efectivos, Permission.DOWNLOADS_QUEUE_READ)
    assert has_permission(efectivos, Permission.LIBRARY_READ)


def test_una_revocacion_individual_gana_al_paquete_del_rol() -> None:
    """D-35: `downloads.request` es concedible y **retirable** individualmente.

    Es la mitad que se olvida. Resolver al revés -- que el rol gane -- dejaría
    toda revocación sin efecto en cuanto el rol la contradijera, que es
    justamente el caso en el que se usa.
    """
    efectivos = resolve_permissions(
        Role.LISTENER,
        [PermissionGrant(Permission.DOWNLOADS_REQUEST, granted=False)],
    )

    assert Permission.DOWNLOADS_REQUEST in ROLE_PACKAGES[Role.LISTENER]
    assert not has_permission(efectivos, Permission.DOWNLOADS_REQUEST)


def test_revocar_algo_que_el_rol_no_daba_no_rompe_nada() -> None:
    efectivos = resolve_permissions(
        Role.LISTENER, [PermissionGrant(Permission.AUDIT_READ, granted=False)]
    )

    assert efectivos == ROLE_PACKAGES[Role.LISTENER]


def test_resolver_no_modifica_el_paquete_compartido() -> None:
    """El paquete es un `frozenset` global: si la resolución lo mutara, un
    usuario con una concesión se la regalaría a todos los demás de su rol
    durante el resto de la vida del proceso.
    """
    antes = set(ROLE_PACKAGES[Role.LISTENER])

    resolve_permissions(
        Role.LISTENER, [PermissionGrant(Permission.AUDIT_READ, granted=True)]
    )

    assert set(ROLE_PACKAGES[Role.LISTENER]) == antes


# ---------------------------------------------------------------------------
# Reglas de objetivo (ADR-0006 §2). Una prueba por fila de la tabla.
# ---------------------------------------------------------------------------


def _usuario(role: Role) -> UserRef:
    return UserRef(id=uuid.uuid4(), role=role)


def test_un_admin_no_actua_sobre_otro_admin() -> None:
    decision = can_act_on(_usuario(Role.ADMIN), _usuario(Role.ADMIN), UserAction.MANAGE)

    assert decision.allowed is False
    assert decision.reason == "users.target_is_peer_admin"


def test_un_admin_si_puede_ver_a_otro_admin() -> None:
    """Mirar no es actuar: `users.read` existe para que la lista de usuarios
    se pueda pintar, y una lista en la que faltan los Admin sería peor que
    inútil -- haría creer que no existen.
    """
    assert can_act_on(
        _usuario(Role.ADMIN), _usuario(Role.ADMIN), UserAction.VIEW
    ).allowed


def test_un_admin_no_actua_sobre_el_owner() -> None:
    decision = can_act_on(_usuario(Role.ADMIN), _usuario(Role.OWNER), UserAction.MANAGE)

    assert decision.allowed is False
    assert decision.reason == "users.target_is_owner"


def test_las_reglas_de_objetivo_no_son_lo_que_frena_a_un_listener() -> None:
    """A un Listener lo para el **permiso**, no la regla de objetivo.

    `canActOn` solo habla del rol del objetivo, así que un Listener actuando
    sobre otro Listener la pasa. Quien deniega es `users.manage`, que un
    Listener no tiene. Se fija aquí para que nadie lea esta función como si
    fuera toda la autorización: son dos puertas, y hacen falta las dos.
    """
    assert can_act_on(
        _usuario(Role.LISTENER), _usuario(Role.LISTENER), UserAction.MANAGE
    ).allowed
    assert not has_permission(
        resolve_permissions(Role.LISTENER), Permission.USERS_MANAGE
    )


def test_el_owner_no_puede_eliminarse_a_si_mismo() -> None:
    owner = _usuario(Role.OWNER)

    decision = can_act_on(owner, owner, UserAction.DELETE)

    assert decision.allowed is False
    assert decision.reason == "users.target_is_self"


def test_el_owner_si_puede_eliminar_a_un_admin() -> None:
    assert can_act_on(
        _usuario(Role.OWNER), _usuario(Role.ADMIN), UserAction.DELETE
    ).allowed


def test_solo_el_owner_concede_admin() -> None:
    decision = can_act_on(
        _usuario(Role.ADMIN),
        _usuario(Role.LISTENER),
        UserAction.ASSIGN_ROLE,
        new_role=Role.ADMIN,
    )

    assert decision.allowed is False
    assert decision.reason == "auth.permission_denied"


def test_un_admin_si_concede_listener() -> None:
    assert can_act_on(
        _usuario(Role.ADMIN),
        _usuario(Role.LISTENER),
        UserAction.ASSIGN_ROLE,
        new_role=Role.LISTENER,
    ).allowed


def test_el_rol_owner_no_se_asigna_ni_siquiera_por_el_owner() -> None:
    """Promover a Owner es la transferencia de propiedad de §2: transacción
    propia, reautenticación reciente y revocación de sesiones. Colarla por la
    asignación de rol se saltaría las tres.
    """
    decision = can_act_on(
        _usuario(Role.OWNER),
        _usuario(Role.LISTENER),
        UserAction.ASSIGN_ROLE,
        new_role=Role.OWNER,
    )

    assert decision.allowed is False
    assert decision.reason == "users.role_not_assignable"


def test_asignar_rol_sin_decir_cual_es_un_error_de_programacion() -> None:
    with pytest.raises(ValueError):
        can_act_on(
            _usuario(Role.OWNER), _usuario(Role.LISTENER), UserAction.ASSIGN_ROLE
        )


def test_una_denegacion_trae_motivo_y_una_autorizacion_no() -> None:
    """El motivo es para el log y para la auditoría de M5b, nunca para el
    cuerpo de la respuesta: ADR-0006 §2 exige que una denegación no revele si
    el objetivo existe cuando el actor no podría verlo.
    """
    permitido: ActOnDecision = can_act_on(
        _usuario(Role.OWNER), _usuario(Role.LISTENER), UserAction.MANAGE
    )

    assert permitido.allowed is True
    assert permitido.reason is None


def test_una_concesion_no_puede_dar_un_permiso_exclusivo_del_owner() -> None:
    """El hallazgo de la auditoría de M5, reproducido y cerrado.

    Una sola fila en `user_permission_grant` convertía a un Listener en dueño
    del servidor: `owner.transfer` y `users.roles.assign.admin` son
    exactamente las dos llaves que ADR-0006 §1 y §2 reservan al Owner.
    `OWNER_ONLY_PERMISSIONS` existía desde el principio y **nadie la
    consultaba**.

    Hacía falta ya acceso de escritura a la base para llegar ahí -- en M5 no
    hay ningún escritor y `melora_app` solo tiene `SELECT` --, pero la
    palanca estaba puesta esperando al primer `INSERT` de M24a.
    """
    efectivos = resolve_permissions(
        Role.LISTENER,
        [
            PermissionGrant(Permission.OWNER_TRANSFER, granted=True),
            PermissionGrant(Permission.USERS_ROLES_ASSIGN_ADMIN, granted=True),
        ],
    )

    assert not (efectivos & OWNER_ONLY_PERMISSIONS)


def test_un_admin_tampoco_puede_recibirlos_por_concesion() -> None:
    """"Solo el Owner concede Admin" no vale de nada si un Admin puede
    concedérselo a sí mismo por la puerta de al lado."""
    efectivos = resolve_permissions(
        Role.ADMIN,
        [PermissionGrant(Permission.USERS_ROLES_ASSIGN_ADMIN, granted=True)],
    )

    assert Permission.USERS_ROLES_ASSIGN_ADMIN not in efectivos


def test_una_concesion_normal_sigue_funcionando() -> None:
    """La lista blanca no puede convertirse en "ninguna concesión sirve"."""
    efectivos = resolve_permissions(
        Role.LISTENER,
        [PermissionGrant(Permission.DOWNLOADS_QUEUE_READ, granted=True)],
    )

    assert Permission.DOWNLOADS_QUEUE_READ in efectivos


def test_al_owner_no_se_le_quita_nada() -> None:
    assert resolve_permissions(Role.OWNER) == frozenset(Permission)
