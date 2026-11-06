"""`GET /api/v1/admin/audit` contra PostgreSQL real (M5b §6 paso 8, ADR-0006 §13.6).

Las cuentas se insertan con el rol `melora_owner` y se entra con un token
sembrado directamente en `session` (como `test_audit_writers.py`): así se
puede tener un Admin y un Owner sin pasar por `melora create-user`, que no
admite crear Owners. Las entradas de auditoría también las inserta el
propietario del esquema, que **no** pasa por el disparador de sello y por eso
puede fijar `occurred_at`; las filas seudonimizadas, en cambio, salen del
camino real (`delete_user`), no de un `UPDATE` a mano.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.reading import MAX_LIMIT
from melora.audit.tombstone import generate_pseudonym
from melora.data.migrate import apply_migrations
from melora.identity.login import generate_access_token, hash_access_token
from melora.identity.permissions import Role
from melora.identity.user_deletion import delete_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from melora.platform.keyring import Keyring

_PATH = "/api/v1/admin/audit"
_USERNAME_PREFIX = "auditread-"
_SESSION_DEVICE = "auditread-test"
_BASE_TIME = datetime(2026, 3, 1, 12, 0, 0, tzinfo=timezone.utc)

_INSERT_USER_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at, "
    "subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, :username, "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
    ":role, 'active', now(), now(), "
    "sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)"
)
_INSERT_SESSION_SQL = text(
    "INSERT INTO session "
    "(id, user_id, access_token_hash, access_token_expires_at, device_name, "
    "platform, remember_device, created_at, last_seen_at, expires_at, absolute_expires_at) "
    "VALUES (:id, :user_id, :access_token_hash, now() + interval '15 minutes', "
    f"'{_SESSION_DEVICE}', 'unknown', false, now(), now(), now() + interval '1 day', "
    "'2999-01-01T00:00:00Z')"
)
_INSERT_EVENT_SQL = text(
    "INSERT INTO audit_event ("
    "id, occurred_at, action, outcome, resource_type, resource_id, "
    "actor_kind, actor_user_id, actor_display_name, actor_role_at_time, "
    "target_user_id, target_display_name, target_role_at_time, "
    "change_summary, reason, retention_days_at_insert"
    ") VALUES ("
    ":id, :occurred_at, :action, 'succeeded', :resource_type, :resource_id, "
    ":actor_kind, :actor_user_id, :actor_display_name, :actor_role_at_time, "
    ":target_user_id, :target_display_name, :target_role_at_time, "
    "CAST(:change_summary AS jsonb), :reason, 730)"
)


async def _owner_run(
    settings: Settings, sql: Any, params: dict[str, Any] | None = None, *, fetch: bool = False
) -> list[dict[str, Any]]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                result = await connection.execute(
                    text(sql) if isinstance(sql, str) else sql, params or {}
                )
                return [dict(row) for row in result.mappings()] if fetch else []
    finally:
        await engine.dispose()


async def _clean(settings: Settings) -> None:
    await _owner_run(settings, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    await _owner_run(
        settings, "DELETE FROM session WHERE device_name = :device", {"device": _SESSION_DEVICE}
    )
    await _owner_run(
        settings,
        "DELETE FROM app_user WHERE username LIKE :prefix",
        {"prefix": f"{_USERNAME_PREFIX}%"},
    )


@pytest.fixture(autouse=True)
async def _clean_audit(test_db_env: Settings):
    await apply_migrations()
    await _clean(test_db_env)
    yield
    await _clean(test_db_env)


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


@dataclass(frozen=True)
class _Account:
    user_id: uuid.UUID
    username: str
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


async def _account(settings: Settings, role: Role, *, with_session: bool = True) -> _Account:
    """Una cuenta de `role`. El Owner es único: si la instancia ya tiene uno se
    le abre una sesión de prueba en vez de crear otro.
    """
    existing: list[dict[str, Any]] = []
    if role is Role.OWNER:
        existing = await _owner_run(
            settings, "SELECT id, username FROM app_user WHERE role = 'owner'", fetch=True
        )
    if existing:
        user_id, username = existing[0]["id"], existing[0]["username"]
    else:
        user_id = uuid.uuid4()
        username = f"{_USERNAME_PREFIX}{user_id.hex[:12]}"
        await _owner_run(
            settings,
            _INSERT_USER_SQL,
            {
                "id": user_id,
                "username": username,
                "email": f"{username}@example.test",
                "role": role.value,
            },
        )
    token = generate_access_token()
    if with_session:
        await _owner_run(
            settings,
            _INSERT_SESSION_SQL,
            {"id": uuid.uuid4(), "user_id": user_id, "access_token_hash": hash_access_token(token)},
        )
    return _Account(user_id=user_id, username=username, token=token)


async def _event(
    settings: Settings,
    *,
    at: datetime,
    action: str = "users.create",
    resource: tuple[str, str | None] | None = None,
    actor: _Account | None = None,
    actor_role: Role = Role.ADMIN,
    target: _Account | None = None,
    event_id: uuid.UUID | None = None,
    reason: str | None = None,
) -> uuid.UUID:
    event_id = event_id or uuid.uuid4()
    await _owner_run(
        settings,
        _INSERT_EVENT_SQL,
        {
            "id": event_id,
            "occurred_at": at,
            "action": action,
            "resource_type": resource[0] if resource else None,
            "resource_id": resource[1] if resource else None,
            "actor_kind": "user" if actor else "system",
            "actor_user_id": actor.user_id if actor else None,
            "actor_display_name": actor.username if actor else None,
            "actor_role_at_time": actor_role.value if actor else None,
            "target_user_id": target.user_id if target else None,
            "target_display_name": target.username if target else None,
            "target_role_at_time": Role.LISTENER.value if target else None,
            "change_summary": json.dumps({"changed": True}),
            "reason": reason,
        },
    )
    return event_id


async def _get(
    settings: Settings, account: _Account, params: dict[str, Any] | None = None
) -> httpx.Response:
    app = create_app(settings=settings)
    try:
        async with _client(app) as client:
            return await client.get(_PATH, params=params, headers=account.headers)
    finally:
        await app.state.login_service.aclose()


# --- Permiso: propiedad 3 ------------------------------------------------------


async def test_un_listener_es_rechazado_igual_que_con_cualquier_permiso_que_le_falte(
    test_db_env: Settings,
) -> None:
    listener = await _account(test_db_env, Role.LISTENER)
    await _event(test_db_env, at=_BASE_TIME)

    response = await _get(test_db_env, listener)

    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    # §2: la denegación no cuenta qué permiso falta ni qué hay detrás.
    assert "audit.read" not in response.text
    assert "items" not in response.json()


async def test_sin_token_es_401(test_db_env: Settings) -> None:
    app = create_app(settings=test_db_env)
    try:
        async with _client(app) as client:
            response = await client.get(_PATH)
    finally:
        await app.state.login_service.aclose()

    assert response.status_code == 401


@pytest.mark.parametrize("role", [Role.ADMIN, Role.OWNER])
async def test_admin_y_owner_pueden_leer(test_db_env: Settings, role: Role) -> None:
    account = await _account(test_db_env, role)
    await _event(test_db_env, at=_BASE_TIME)

    response = await _get(test_db_env, account)

    assert response.status_code == 200
    assert len(response.json()["items"]) == 1


async def test_se_leen_las_entradas_de_otros_admins_y_del_owner(test_db_env: Settings) -> None:
    """§13.6: no hay vista «solo las mías»."""
    reader = await _account(test_db_env, Role.ADMIN)
    other_admin = await _account(test_db_env, Role.ADMIN, with_session=False)
    owner = await _account(test_db_env, Role.OWNER, with_session=False)
    await _event(test_db_env, at=_BASE_TIME, actor=other_admin)
    await _event(
        test_db_env, at=_BASE_TIME + timedelta(seconds=1), actor=owner, actor_role=Role.OWNER
    )

    response = await _get(test_db_env, reader)

    actors = {item["actor"]["user_id"] for item in response.json()["items"]}
    assert actors == {str(other_admin.user_id), str(owner.user_id)}


# --- Paginación -----------------------------------------------------------------


async def test_un_recorrido_con_limit_2_visita_cada_entrada_una_vez_y_acaba_en_null(
    test_db_env: Settings,
) -> None:
    admin = await _account(test_db_env, Role.ADMIN)
    expected = [
        await _event(test_db_env, at=_BASE_TIME + timedelta(minutes=minute)) for minute in range(5)
    ]
    app = create_app(settings=test_db_env)
    seen: list[str] = []
    cursor: str | None = None
    try:
        async with _client(app) as client:
            for _ in range(10):
                params: dict[str, Any] = {"limit": 2}
                if cursor:
                    params["cursor"] = cursor
                body = (await client.get(_PATH, params=params, headers=admin.headers)).json()
                assert "total" not in body
                seen.extend(item["id"] for item in body["items"])
                cursor = body["next_cursor"]
                if cursor is None:
                    break
            else:
                pytest.fail("el recorrido no termina")
    finally:
        await app.state.login_service.aclose()

    assert seen == [str(event_id) for event_id in reversed(expected)]
    assert cursor is None


async def test_las_entradas_de_una_misma_transaccion_salen_en_orden_estable_con_cualquier_limit(
    test_db_env: Settings,
) -> None:
    """Misma `occurred_at`: el desempate por `id` decide, y no cambia entre lecturas."""
    admin = await _account(test_db_env, Role.ADMIN)
    ids = sorted([await _event(test_db_env, at=_BASE_TIME) for _ in range(5)], reverse=True)

    whole = [item["id"] for item in (await _get(test_db_env, admin)).json()["items"]]
    again = [item["id"] for item in (await _get(test_db_env, admin)).json()["items"]]
    paged: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        body = (await _get(test_db_env, admin, params)).json()
        paged.extend(item["id"] for item in body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert whole == again == paged == [str(event_id) for event_id in ids]


async def test_limit_por_encima_del_maximo_se_recorta_y_por_debajo_de_1_se_rechaza(
    test_db_env: Settings,
) -> None:
    admin = await _account(test_db_env, Role.ADMIN)
    for second in range(MAX_LIMIT + 3):
        await _event(test_db_env, at=_BASE_TIME + timedelta(seconds=second))

    capped = await _get(test_db_env, admin, {"limit": 100000})
    zero = await _get(test_db_env, admin, {"limit": 0})
    default = await _get(test_db_env, admin)

    assert len(capped.json()["items"]) == MAX_LIMIT
    assert capped.json()["next_cursor"] is not None
    assert zero.status_code == 422
    # 50 por defecto (ADR-0011 §3).
    assert len(default.json()["items"]) == 50


@pytest.mark.parametrize("cursor", ["no-es-base64!!", "A" * 500, "bm8gc2VwYXJhZG9y", "ñ"])
async def test_un_cursor_manipulado_es_400_nunca_500(test_db_env: Settings, cursor: str) -> None:
    admin = await _account(test_db_env, Role.ADMIN)
    await _event(test_db_env, at=_BASE_TIME)

    response = await _get(test_db_env, admin, {"cursor": cursor})

    assert response.status_code == 400
    assert response.json()["code"] == "validation.invalid_cursor"


# --- Filtros --------------------------------------------------------------------


async def test_el_filtro_por_accion_estrecha_y_una_accion_desconocida_se_rechaza(
    test_db_env: Settings,
) -> None:
    admin = await _account(test_db_env, Role.ADMIN)
    await _event(test_db_env, at=_BASE_TIME, action="users.create")
    await _event(test_db_env, at=_BASE_TIME + timedelta(seconds=1), action="users.delete")

    narrowed = await _get(test_db_env, admin, {"action": "users.delete"})
    unknown = await _get(test_db_env, admin, {"action": "users.explode"})

    assert [item["action"] for item in narrowed.json()["items"]] == ["users.delete"]
    assert unknown.status_code == 422


async def test_el_filtro_por_recurso_estrecha_y_exige_el_tipo(test_db_env: Settings) -> None:
    admin = await _account(test_db_env, Role.ADMIN)
    session_a, session_b = str(uuid.uuid4()), str(uuid.uuid4())
    await _event(test_db_env, at=_BASE_TIME, resource=("session", session_a))
    await _event(test_db_env, at=_BASE_TIME + timedelta(seconds=1), resource=("session", session_b))
    await _event(test_db_env, at=_BASE_TIME + timedelta(seconds=2))

    by_type = await _get(test_db_env, admin, {"resource_type": "session"})
    by_id = await _get(test_db_env, admin, {"resource_type": "session", "resource_id": session_a})
    id_alone = await _get(test_db_env, admin, {"resource_id": session_a})
    unknown_type = await _get(test_db_env, admin, {"resource_type": "universe"})

    assert len(by_type.json()["items"]) == 2
    assert [item["resource"]["id"] for item in by_id.json()["items"]] == [session_a]
    assert id_alone.status_code == 422
    assert unknown_type.status_code == 422


async def test_el_filtro_por_intervalo_es_semiabierto_y_exige_zona_horaria(
    test_db_env: Settings,
) -> None:
    admin = await _account(test_db_env, Role.ADMIN)
    times = [_BASE_TIME + timedelta(hours=hour) for hour in range(4)]
    for moment in times:
        await _event(test_db_env, at=moment)

    window = await _get(
        test_db_env,
        admin,
        {"occurred_from": times[1].isoformat(), "occurred_to": times[3].isoformat()},
    )
    naive = await _get(test_db_env, admin, {"occurred_from": "2026-03-01T12:00:00"})
    reversed_window = await _get(
        test_db_env,
        admin,
        {"occurred_from": times[3].isoformat(), "occurred_to": times[1].isoformat()},
    )
    garbage = await _get(test_db_env, admin, {"occurred_from": "ayer"})

    returned = [datetime.fromisoformat(item["occurred_at"]) for item in window.json()["items"]]
    assert returned == [times[2], times[1]]
    assert naive.status_code == 422
    assert reversed_window.status_code == 422
    assert garbage.status_code == 422


async def test_el_filtro_por_actor_acepta_un_usuario_existente(test_db_env: Settings) -> None:
    admin = await _account(test_db_env, Role.ADMIN)
    other = await _account(test_db_env, Role.ADMIN, with_session=False)
    await _event(test_db_env, at=_BASE_TIME, actor=admin)
    await _event(test_db_env, at=_BASE_TIME + timedelta(seconds=1), actor=other)

    response = await _get(test_db_env, admin, {"actor": str(other.user_id)})

    assert [item["actor"]["user_id"] for item in response.json()["items"]] == [str(other.user_id)]


@pytest.mark.parametrize("actor", ["no-es-nadie", "deleted-user:corto", "' OR 1=1 --", "a" * 100])
async def test_el_filtro_por_actor_rechaza_lo_que_no_es_usuario_ni_seudonimo(
    test_db_env: Settings, actor: str
) -> None:
    admin = await _account(test_db_env, Role.ADMIN)
    await _event(test_db_env, at=_BASE_TIME)

    response = await _get(test_db_env, admin, {"actor": actor})

    assert response.status_code == 422
    assert "items" not in response.json()


async def test_un_parametro_que_no_existe_se_rechaza_en_vez_de_ignorarse(
    test_db_env: Settings,
) -> None:
    """`?acton=` ignorado devolvería toda la auditoría a quien creía filtrar."""
    admin = await _account(test_db_env, Role.ADMIN)
    await _event(test_db_env, at=_BASE_TIME)

    response = await _get(test_db_env, admin, {"acton": "users.create"})

    assert response.status_code == 422


# --- Seudónimos: propiedades 1 y 4 -----------------------------------------------


@dataclass(frozen=True)
class _Pseudonymised:
    reader: _Account
    other_admin: _Account
    victim_id: uuid.UUID
    victim_username: str
    pseudonym: str


async def _scenario_with_a_deleted_user(settings: Settings) -> _Pseudonymised:
    """Un usuario que actuó y fue objetivo, eliminado por el camino real."""
    reader = await _account(settings, Role.ADMIN)
    other_admin = await _account(settings, Role.ADMIN, with_session=False)
    victim = await _account(settings, Role.LISTENER, with_session=False)
    await _event(
        settings, at=_BASE_TIME, action="users.create", actor=victim, actor_role=Role.LISTENER
    )
    await _event(
        settings,
        at=_BASE_TIME + timedelta(seconds=1),
        action="auth.session.revoked",
        actor=victim,
        actor_role=Role.LISTENER,
        resource=("session", str(uuid.uuid4())),
    )
    await _event(
        settings,
        at=_BASE_TIME + timedelta(seconds=2),
        action="users.create",
        actor=other_admin,
        target=victim,
        reason="texto libre sobre la persona",
    )
    deleted = await delete_user(
        settings, Keyring(active_version=1, keys_by_version={1: os.urandom(32)}), victim.username
    )
    return _Pseudonymised(
        reader=reader,
        other_admin=other_admin,
        victim_id=victim.user_id,
        victim_username=victim.username,
        pseudonym=deleted.pseudonym,
    )


async def test_filtrar_por_seudonimo_devuelve_sus_entradas_y_ningun_identificador_de_usuario(
    test_db_env: Settings,
) -> None:
    scenario = await _scenario_with_a_deleted_user(test_db_env)

    response = await _get(test_db_env, scenario.reader, {"actor": scenario.pseudonym})

    body = response.json()
    assert response.status_code == 200
    assert len(body["items"]) == 2
    for item in body["items"]:
        assert item["actor"]["pseudonym"] == scenario.pseudonym
        assert "user_id" not in item["actor"]
        assert "display_name" not in item["actor"]
    # Sobre el texto crudo, no sobre el JSON ya interpretado: una clave con otro
    # nombre o anidada donde nadie mira también contaría.
    assert "actor_user_id" not in response.text
    assert "user_id" not in response.text
    assert str(scenario.victim_id) not in response.text
    assert scenario.victim_username not in response.text


async def test_una_fila_seudonimizada_no_trae_identidad_ni_en_el_objetivo_ni_en_la_lista_completa(
    test_db_env: Settings,
) -> None:
    scenario = await _scenario_with_a_deleted_user(test_db_env)

    response = await _get(test_db_env, scenario.reader)

    items = response.json()["items"]
    targeted = [
        item
        for item in items
        if item["target_user"] and item["target_user"].get("pseudonym") == scenario.pseudonym
    ]
    # La que escribió el administrador sobre la víctima y la baja (`users.delete`).
    assert {item["action"] for item in targeted} == {"users.create", "users.delete"}
    for item in targeted:
        assert set(item["target_user"]) <= {"pseudonym", "role_at_time"}
        assert item["reason"] is None
    assert str(scenario.victim_id) not in response.text
    assert scenario.victim_username not in response.text
    assert "texto libre sobre la persona" not in response.text
    # Control positivo: el mismo texto sí trae al administrador vivo, así que la
    # ausencia anterior es de la víctima y no de que la respuesta no lleve ids.
    assert str(scenario.other_admin.user_id) in response.text


async def test_filtrar_por_el_user_id_de_un_usuario_eliminado_no_devuelve_nada(
    test_db_env: Settings,
) -> None:
    """El filtro no es un oráculo: el id ya no está en ninguna fila, y la
    respuesta es la misma que para un id que nunca existió.
    """
    scenario = await _scenario_with_a_deleted_user(test_db_env)

    deleted = await _get(test_db_env, scenario.reader, {"actor": str(scenario.victim_id)})
    never_existed = await _get(test_db_env, scenario.reader, {"actor": str(uuid.uuid4())})

    assert deleted.status_code == never_existed.status_code == 200
    assert deleted.json() == never_existed.json() == {"items": [], "next_cursor": None}
    # Control positivo: el diario NO esta vacio. Sin esto, la prueba pasaria
    # igual si el escenario no hubiera escrito ninguna entrada -- y entonces la
    # pagina vacia no demostraria nada sobre el filtro.
    sin_filtro = await _get(test_db_env, scenario.reader)
    assert sin_filtro.json()["items"], "el escenario no escribio nada que filtrar"
    assert scenario.pseudonym in sin_filtro.text


async def test_un_seudonimo_inexistente_es_una_pagina_vacia(test_db_env: Settings) -> None:
    scenario = await _scenario_with_a_deleted_user(test_db_env)

    response = await _get(test_db_env, scenario.reader, {"actor": generate_pseudonym()})

    assert response.status_code == 200
    assert response.json() == {"items": [], "next_cursor": None}
    # Control positivo, por el mismo motivo que arriba: que el seudonimo *real*
    # del escenario si devuelve filas. Asi la pagina vacia es del seudonimo que
    # no existe, y no de un diario vacio.
    real = await _get(test_db_env, scenario.reader, {"actor": scenario.pseudonym})
    assert real.json()["items"], "el escenario no dejo entradas con su seudonimo"


# --- Solo lectura: propiedad 2 ----------------------------------------------------


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
async def test_no_existe_ninguna_forma_de_escribir_ni_siquiera_para_el_owner(
    test_db_env: Settings, method: str
) -> None:
    owner = await _account(test_db_env, Role.OWNER)
    event_id = await _event(test_db_env, at=_BASE_TIME)
    app = create_app(settings=test_db_env)
    try:
        async with _client(app) as client:
            on_collection = await client.request(method, _PATH, json={}, headers=owner.headers)
            on_item = await client.request(
                method, f"{_PATH}/{event_id}", json={}, headers=owner.headers
            )
    finally:
        await app.state.login_service.aclose()

    assert on_collection.status_code in {404, 405}
    assert on_item.status_code in {404, 405}
    remaining = await _owner_run(
        test_db_env,
        "SELECT count(*) AS n FROM audit_event WHERE id = :id",
        {"id": event_id},
        fetch=True,
    )
    assert remaining[0]["n"] == 1
