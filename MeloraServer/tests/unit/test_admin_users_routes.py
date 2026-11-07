"""M24a-2 S2: `GET /api/v1/admin/users` y `/{id}` a nivel de ruta (sin base)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import (
    REASON_TARGET_IS_PEER_ADMIN,
    REASON_TARGET_IS_SELF,
    ROLE_PACKAGES,
    Permission,
    Role,
)
from melora.identity.session_validation import AuthenticatedSession
from melora.identity.user_directory import DirectoryUser, DirectoryUserDetail
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes.admin_users import build_admin_users_router
from melora.platform.errors import DatabaseUnavailableError

NOW = datetime(2026, 11, 7, 9, 0, 0, tzinfo=timezone.utc)
OWNER_ID = uuid.UUID(int=1)
ADMIN_ID = uuid.UUID(int=2)
LISTENER_ID = uuid.UUID(int=3)
DISABLED_ID = uuid.UUID(int=4)
EMAIL = "marta@melora.io"


def _user(user_id: uuid.UUID, username: str, role: Role, *, disabled: bool = False) -> DirectoryUser:
    return DirectoryUser(
        id=user_id,
        username=username,
        display_name=username.title(),
        email=EMAIL if username == "marta" else f"{username}@melora.io",
        role=role,
        is_disabled=disabled,
        created_at=NOW - timedelta(days=30),
        last_seen_at=None if disabled else NOW,
        avatar_version="v1" if username == "joel" else None,
    )


USERS = [
    _user(OWNER_ID, "joel", Role.OWNER),
    _user(ADMIN_ID, "marta", Role.ADMIN),
    _user(LISTENER_ID, "ana", Role.LISTENER),
    _user(DISABLED_ID, "luis", Role.LISTENER, disabled=True),
]


class FakeDirectory:
    def __init__(self, revoked: dict[uuid.UUID, frozenset[Permission]] | None = None) -> None:
        self._revoked = revoked or {}
        self.unavailable = False

    async def list_users(self) -> list[DirectoryUser]:
        if self.unavailable:
            raise DatabaseUnavailableError("caída")
        return list(USERS)

    async def get_user(self, user_id: uuid.UUID) -> DirectoryUserDetail | None:
        for user in USERS:
            if user.id == user_id:
                return DirectoryUserDetail(user, self._revoked.get(user_id, frozenset()))
        return None


class FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: uuid.UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


def _app(actor_id: uuid.UUID, role: Role, directory: FakeDirectory | None = None) -> FastAPI:
    app = FastAPI()
    store = FakePermissionStore(ROLE_PACKAGES[role])
    app.include_router(build_admin_users_router(directory or FakeDirectory(), store))  # type: ignore[arg-type]
    app.state.permission_store = store
    session = AuthenticatedSession(
        user_id=actor_id,
        session_id=uuid.UUID(int=99),
        role=role.value,
        remember_device=False,
        access_token_expires_at=NOW + timedelta(hours=1),
    )
    app.dependency_overrides[require_session] = lambda: session
    install_error_handlers(app)
    return app


async def _get(app: FastAPI, path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.get(path)


async def test_la_lista_tiene_la_forma_y_el_orden_del_diseno() -> None:
    response = await _get(_app(ADMIN_ID, Role.ADMIN), "/api/v1/admin/users")

    assert response.status_code == 200
    users = response.json()["users"]
    assert [u["username"] for u in users] == ["joel", "marta", "ana", "luis"]
    assert set(users[0]) == {
        "user_id", "username", "display_name", "role", "status",
        "last_seen_at", "avatar_version", "is_self",
    }
    assert users[0]["avatar_version"] == "v1" and users[1]["avatar_version"] is None
    assert [u["status"] for u in users] == ["active", "active", "active", "disabled"]
    assert users[3]["last_seen_at"] is None


async def test_is_self_solo_en_la_cuenta_del_actor() -> None:
    users = (await _get(_app(ADMIN_ID, Role.ADMIN), "/api/v1/admin/users")).json()["users"]

    assert {u["username"] for u in users if u["is_self"]} == {"marta"}


async def test_la_lista_no_publica_el_correo_ni_nada_privado() -> None:
    response = await _get(_app(OWNER_ID, Role.OWNER), "/api/v1/admin/users")

    assert "email" not in response.text
    assert "@melora.io" not in response.text
    assert "password" not in response.text


async def test_las_dos_rutas_son_no_store() -> None:
    app = _app(OWNER_ID, Role.OWNER)

    for path in ("/api/v1/admin/users", f"/api/v1/admin/users/{LISTENER_ID}"):
        assert (await _get(app, path)).headers["cache-control"] == "no-store"


async def test_ficha_del_owner_sobre_un_oyente() -> None:
    revoked = {LISTENER_ID: frozenset({Permission.DOWNLOADS_REQUEST})}
    app = _app(OWNER_ID, Role.OWNER, FakeDirectory(revoked))

    response = await _get(app, f"/api/v1/admin/users/{LISTENER_ID}")

    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "ana@melora.io"
    assert body["created_at"].startswith("2026-10-08")
    assert body["is_self"] is False
    assert body["revoked_permissions"] == ["downloads.request"]
    assert set(body["actions"]) == {
        "disable", "enable", "change_role", "edit_permissions",
        "reset_password", "delete", "make_owner",
    }
    assert body["actions"]["disable"] == {"allowed": True, "reason": None}
    assert body["actions"]["enable"]["allowed"] is False
    assert body["actions"]["change_role"] == {"allowed": True, "reason": None}
    assert body["revocable_permissions"] == sorted(body["revocable_permissions"])
    assert body["revocable_permissions"]


async def test_ficha_de_un_admin_sobre_otro_admin_trae_los_motivos() -> None:
    other_admin = uuid.UUID(int=50)
    USERS.append(_user(other_admin, "pepe", Role.ADMIN))
    try:
        body = (await _get(_app(ADMIN_ID, Role.ADMIN), f"/api/v1/admin/users/{other_admin}")).json()
    finally:
        USERS.pop()

    for key in ("disable", "change_role", "edit_permissions"):
        assert body["actions"][key] == {"allowed": False, "reason": REASON_TARGET_IS_PEER_ADMIN}


async def test_ficha_propia_marca_target_is_self() -> None:
    body = (await _get(_app(ADMIN_ID, Role.ADMIN), f"/api/v1/admin/users/{ADMIN_ID}")).json()

    assert body["is_self"] is True
    assert body["actions"]["disable"] == {"allowed": False, "reason": REASON_TARGET_IS_SELF}


async def test_ficha_de_cuenta_desactivada_permite_reactivar() -> None:
    body = (await _get(_app(OWNER_ID, Role.OWNER), f"/api/v1/admin/users/{DISABLED_ID}")).json()

    assert body["status"] == "disabled"
    assert body["actions"]["enable"]["allowed"] is True
    assert body["actions"]["disable"]["allowed"] is False


async def test_id_desconocido_o_mal_formado_es_404() -> None:
    app = _app(OWNER_ID, Role.OWNER)

    for suffix in (str(uuid.UUID(int=12345)), "no-es-un-uuid"):
        response = await _get(app, f"/api/v1/admin/users/{suffix}")
        assert response.status_code == 404
        assert response.json()["code"] == "users.not_found"


async def test_sin_users_read_las_dos_rutas_dan_403() -> None:
    app = _app(LISTENER_ID, Role.LISTENER)

    for path in ("/api/v1/admin/users", f"/api/v1/admin/users/{OWNER_ID}"):
        assert (await _get(app, path)).status_code == 403


async def test_base_caida_es_503_con_retry_after() -> None:
    directory = FakeDirectory()
    directory.unavailable = True

    response = await _get(_app(OWNER_ID, Role.OWNER, directory), "/api/v1/admin/users")

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
