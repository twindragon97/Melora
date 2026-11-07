"""S4: `POST /api/v1/invitations/preview` y la regla A4 pura (M24a-3, ADR-0039 §2)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from melora.identity.invitation_authority import issuer_can_offer
from melora.identity.invitation_preview import InvitationPreviewService
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.interfaces.http.public_endpoints import PUBLIC_ENDPOINTS
from melora.interfaces.http.routes.invitations_public import PREVIEW_PATH, build_invitations_public_router

NOW = datetime(2026, 11, 7, 12, 0, tzinfo=timezone.utc)
CODE = "0123456789ABCDEFGHJKMNPQRS"  # 26 caracteres del alfabeto Crockford
ADMIN_PERMISSIONS = ROLE_PACKAGES[Role.ADMIN]
ADMIN_WITHOUT_INVITATIONS = ADMIN_PERMISSIONS - {Permission.INVITATIONS_MANAGE}


def _row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "offered_role": "listener",
        "expires_at": NOW + timedelta(days=1),
        "max_uses": 1,
        "uses": 0,
        "revoked_at": None,
        "issuer_id": uuid4(),
        "display_name": "joel",
        "issuer_role": "admin",
        "issuer_status": "active",
    }
    row.update(overrides)
    return row


class _Result:
    def __init__(self, row: dict[str, object] | None) -> None:
        self._row = row

    def mappings(self) -> "_Result":
        return self

    def first(self) -> dict[str, object] | None:
        return self._row


class _Engine:
    def __init__(self, row: dict[str, object] | None) -> None:
        self._row = row
        self.statements: list[str] = []

    @asynccontextmanager
    async def connect(self):
        engine = self

        class _Connection:
            async def execute(self, statement: object, params: object = None) -> _Result:
                engine.statements.append(str(statement))
                return _Result(engine._row)

        yield _Connection()


class _PermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: object, role: Role, *, connection: object = None) -> SimpleNamespace:
        return SimpleNamespace(permissions=self._permissions)


def _client(
    row: dict[str, object] | None,
    permissions: frozenset[Permission] = ADMIN_PERMISSIONS,
    server_name: str | None = "Casa",
) -> tuple[TestClient, _Engine]:
    engine = _Engine(row)
    service = InvitationPreviewService(
        engine=engine, permission_store=_PermissionStore(permissions), clock=lambda: NOW  # type: ignore[arg-type]
    )
    app = FastAPI()
    app.include_router(build_invitations_public_router(service, server_name))
    return TestClient(app), engine


def _post(client: TestClient, code: str = CODE):
    return client.post(PREVIEW_PATH, json={"code": code})


# --- A4 pura -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "role", "permissions", "offered", "expected"),
    [
        ("active", Role.ADMIN, ADMIN_PERMISSIONS, Role.LISTENER, True),
        ("active", Role.ADMIN, ADMIN_PERMISSIONS, Role.ADMIN, False),
        ("active", Role.OWNER, ROLE_PACKAGES[Role.OWNER], Role.ADMIN, True),
        ("active", Role.OWNER, ROLE_PACKAGES[Role.OWNER], Role.LISTENER, True),
        ("active", Role.OWNER, ROLE_PACKAGES[Role.OWNER], Role.OWNER, False),
        ("disabled", Role.OWNER, ROLE_PACKAGES[Role.OWNER], Role.LISTENER, False),
        ("active", Role.ADMIN, ADMIN_WITHOUT_INVITATIONS, Role.LISTENER, False),
        ("active", Role.LISTENER, ROLE_PACKAGES[Role.LISTENER], Role.LISTENER, False),
    ],
)
def test_issuer_can_offer(status, role, permissions, offered, expected) -> None:
    assert (
        issuer_can_offer(
            issuer_status=status,
            issuer_role=role,
            issuer_effective_permissions=permissions,
            offered_role=offered,
        )
        is expected
    )


# --- preview -----------------------------------------------------------------------------------------------


def test_codigo_inexistente_no_lleva_motivo() -> None:
    client, _ = _client(None)
    response = _post(client)
    assert response.status_code == 200
    assert response.json() == {"valid": False}
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("garbage", ["", "abc", "U" * 26, "0123-4567", "é" * 26, "A" * 600])
def test_formato_basura_responde_como_inexistente_sin_consultar(garbage: str) -> None:
    client, engine = _client(_row())
    response = _post(client, garbage)
    assert response.status_code == 200
    assert response.json() == {"valid": False}
    assert engine.statements == []


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"expires_at": NOW - timedelta(seconds=1)}, "expired"),
        ({"revoked_at": NOW - timedelta(hours=1)}, "revoked"),
        ({"uses": 1}, "used"),
        ({"revoked_at": NOW, "uses": 1, "expires_at": NOW - timedelta(days=1)}, "revoked"),
        ({"uses": 1, "expires_at": NOW - timedelta(days=1)}, "used"),
    ],
)
def test_codigo_que_no_vale_explica_el_motivo(overrides: dict[str, object], reason: str) -> None:
    client, _ = _client(_row(**overrides))
    assert _post(client).json() == {"valid": False, "reason": reason}


def test_valido_devuelve_forma_exacta_sin_id_ni_codigo() -> None:
    client, _ = _client(_row())
    response = _post(client)
    assert response.status_code == 200
    assert response.json() == {
        "valid": True,
        "server_name": "Casa",
        "offered_role": "listener",
        "inviter_display_name": "joel",
    }
    assert CODE not in response.text


def test_sin_nombre_de_servidor_se_omite_la_clave() -> None:
    client, _ = _client(_row(), server_name=None)
    assert "server_name" not in _post(client).json()


def test_codigo_con_guiones_y_minusculas_es_valido() -> None:
    client, _ = _client(_row())
    assert _post(client, "0123-4567-89ab-cdef-ghjk-mnpq-rs").json()["valid"] is True


def test_cuerpo_con_campos_de_mas_se_rechaza() -> None:
    client, _ = _client(_row())
    assert client.post(PREVIEW_PATH, json={"code": CODE, "x": 1}).status_code == 422


# --- N4: el emisor se revalida -----------------------------------------------------------------------------


def test_n4_emisor_desactivado() -> None:
    client, _ = _client(_row(issuer_status="disabled"))
    assert _post(client).json() == {"valid": False, "reason": "revoked"}


def test_n4_admin_al_que_se_retiro_invitations_manage() -> None:
    client, _ = _client(_row(), permissions=ADMIN_WITHOUT_INVITATIONS)
    assert _post(client).json() == {"valid": False, "reason": "revoked"}


def test_n4_invitacion_admin_cuyo_emisor_ya_no_es_owner() -> None:
    client, _ = _client(_row(offered_role="admin", issuer_role="admin"))
    assert _post(client).json() == {"valid": False, "reason": "revoked"}


def test_invitacion_admin_de_un_owner_es_valida() -> None:
    client, _ = _client(
        _row(offered_role="admin", issuer_role="owner"), permissions=ROLE_PACKAGES[Role.OWNER]
    )
    body = _post(client).json()
    assert body["valid"] is True
    assert body["offered_role"] == "admin"


# --- ruta pública -------------------------------------------------------------------------------------------


def test_la_ruta_es_publica_y_no_pide_sesion() -> None:
    assert ("POST", PREVIEW_PATH) in PUBLIC_ENDPOINTS
    client, _ = _client(None)
    assert _post(client).status_code == 200
