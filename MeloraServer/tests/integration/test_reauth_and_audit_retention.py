"""`POST /api/v1/auth/reauth`, la frescura de 5 minutos y el ajuste de retención de
la auditoría (M5b §6 paso 7, ADR-0006 §8 y §13.5) contra PostgreSQL real.

Las cuentas y sus sesiones se insertan con el rol `melora_owner`, con contraseña
conocida y con el `reauth_at` que cada prueba necesite: así la frescura se fija
sin esperar cinco minutos. Las entradas de auditoría de partida también las
inserta el propietario, que está exento del sello de `occurred_at` y puede
fabricar entradas antiguas.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit import retention_setting
from melora.audit.entry import AuditEntry
from melora.audit.retention import purge_expired_entries
from melora.audit.store import record
from melora.data.migrate import apply_migrations
from melora.identity.login import generate_access_token, hash_access_token
from melora.identity.passwords import Argon2PasswordHasher, PasswordHashingSettings
from melora.identity.permissions import Role
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

_REAUTH_PATH = "/api/v1/auth/reauth"
_RETENTION_PATH = "/api/v1/admin/settings/audit-retention"
_AUDIT_PATH = "/api/v1/admin/audit"
_USERNAME_PREFIX = "reauth-"
_SESSION_DEVICE = "reauth-test"
_DEFAULT_RETENTION_DAYS = 730
_CHANGE_ACTION = "settings.audit_retention.changed"

_PASSWORD = "correct-horse-battery-9"
_WRONG_PASSWORD = "definitely-the-wrong-one-7"
_HASHER = Argon2PasswordHasher(
    PasswordHashingSettings(memory_kib=19456, time_cost=2, parallelism=1, max_concurrency=4)
)
_PASSWORD_HASH = _HASHER.hash_sync(_PASSWORD)

_INSERT_USER_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at, "
    "subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, :username, :password_hash, :role, 'active', now(), now(), "
    f"{SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
)
_INSERT_SESSION_SQL = text(
    "INSERT INTO session "
    "(id, user_id, access_token_hash, access_token_expires_at, device_name, "
    "platform, remember_device, created_at, last_seen_at, expires_at, absolute_expires_at, "
    "reauth_at) "
    "VALUES (:id, :user_id, :access_token_hash, now() + interval '15 minutes', "
    f"'{_SESSION_DEVICE}', 'unknown', false, now(), now(), now() + interval '1 day', "
    "'2999-01-01T00:00:00Z', :reauth_at)"
)
_INSERT_EVENT_SQL = text(
    "INSERT INTO audit_event (id, occurred_at, action, outcome, actor_kind, "
    "change_summary, retention_days_at_insert) "
    "VALUES (:id, :occurred_at, 'auth.session.revoked', 'succeeded', 'system', "
    "CAST('{}' AS jsonb), :retention_days)"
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
        settings,
        "UPDATE audit_retention_setting SET retention_days = :days",
        {"days": _DEFAULT_RETENTION_DAYS},
    )
    await _owner_run(
        settings, "DELETE FROM session WHERE device_name = :device", {"device": _SESSION_DEVICE}
    )
    await _owner_run(
        settings,
        "DELETE FROM app_user WHERE username LIKE :prefix",
        {"prefix": f"{_USERNAME_PREFIX}%"},
    )


@pytest.fixture(autouse=True)
async def _clean_state(test_db_env: Settings):
    await apply_migrations()
    await _clean(test_db_env)
    yield
    await _clean(test_db_env)


@pytest.fixture
async def app(test_db_env: Settings):
    application = create_app(settings=test_db_env)
    yield application
    await application.state.login_service.aclose()


def _client(application: object, *, client_address: tuple[str, int] = ("127.0.0.1", 50000)):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application, client=client_address),
        base_url="http://testserver",
    )


@pytest.fixture
async def client(app):
    async with _client(app) as http_client:
        yield http_client


@dataclass(frozen=True)
class _Account:
    user_id: uuid.UUID
    session_id: uuid.UUID
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


async def _account(
    settings: Settings, role: Role, *, reauth_ago: timedelta | None = None
) -> _Account:
    """Una cuenta de `role` con su sesión. `reauth_ago=None` = nunca reautenticada."""
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    username = f"{_USERNAME_PREFIX}{user_id.hex[:12]}"
    token = generate_access_token()
    await _owner_run(
        settings,
        _INSERT_USER_SQL,
        {
            "id": user_id,
            "username": username,
            "email": f"{username}@example.test",
            "password_hash": _PASSWORD_HASH,
            "role": role.value,
        },
    )
    await _owner_run(
        settings,
        _INSERT_SESSION_SQL,
        {
            "id": session_id,
            "user_id": user_id,
            "access_token_hash": hash_access_token(token),
            "reauth_at": None if reauth_ago is None else datetime.now(timezone.utc) - reauth_ago,
        },
    )
    return _Account(user_id=user_id, session_id=session_id, token=token)


async def _reauth_at(settings: Settings, account: _Account) -> datetime | None:
    rows = await _owner_run(
        settings,
        "SELECT reauth_at FROM session WHERE id = :id",
        {"id": account.session_id},
        fetch=True,
    )
    return rows[0]["reauth_at"]


async def _set_reauth_ago(settings: Settings, account: _Account, ago: timedelta) -> None:
    await _owner_run(
        settings,
        "UPDATE session SET reauth_at = :reauth_at WHERE id = :id",
        {"reauth_at": datetime.now(timezone.utc) - ago, "id": account.session_id},
    )


async def _stored_retention(settings: Settings) -> int:
    rows = await _owner_run(
        settings, "SELECT retention_days FROM audit_retention_setting", fetch=True
    )
    return rows[0]["retention_days"]


async def _change_entries(settings: Settings) -> list[dict[str, Any]]:
    return await _owner_run(
        settings,
        "SELECT * FROM audit_event WHERE action = :action ORDER BY occurred_at",
        {"action": _CHANGE_ACTION},
        fetch=True,
    )


async def _reauth(client: httpx.AsyncClient, account: _Account, password: str) -> httpx.Response:
    return await client.post(_REAUTH_PATH, json={"password": password}, headers=account.headers)


async def _put_retention(
    client: httpx.AsyncClient, account: _Account, value: Any
) -> httpx.Response:
    return await client.put(
        _RETENTION_PATH, json={"retention_days": value}, headers=account.headers
    )


# --- POST /auth/reauth -----------------------------------------------------------


async def test_reauth_con_la_contrasena_correcta_actualiza_reauth_at(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    account = await _account(test_db_env, Role.LISTENER)
    assert await _reauth_at(test_db_env, account) is None

    before = datetime.now(timezone.utc)
    response = await _reauth(client, account, _PASSWORD)

    assert response.status_code == 200
    assert response.json()["fresh_for_seconds"] == 300
    stored = await _reauth_at(test_db_env, account)
    assert stored is not None and before <= stored <= datetime.now(timezone.utc)
    assert response.json()["reauthenticated_at"] == stored.isoformat()


async def test_reauth_lleva_no_store_en_exito_y_en_fallo(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    account = await _account(test_db_env, Role.LISTENER)

    wrong = await _reauth(client, account, _WRONG_PASSWORD)
    right = await _reauth(client, account, _PASSWORD)

    assert wrong.headers["Cache-Control"] == "no-store"
    assert right.headers["Cache-Control"] == "no-store"


async def test_reauth_con_contrasena_incorrecta_no_toca_reauth_at_y_no_dice_mas(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    account = await _account(test_db_env, Role.LISTENER)

    response = await _reauth(client, account, _WRONG_PASSWORD)

    assert response.status_code == 403
    assert response.json()["code"] == "auth.invalid_current_password"
    assert await _reauth_at(test_db_env, account) is None
    # No revela nada más que "incorrecta": ni la contraseña enviada, ni el nombre
    # de la cuenta, ni nada de la sesión.
    assert _WRONG_PASSWORD not in response.text
    assert str(account.user_id) not in response.text


async def test_una_contrasena_incorrecta_no_prolonga_la_frescura(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    account = await _account(test_db_env, Role.LISTENER, reauth_ago=timedelta(minutes=4))
    before = await _reauth_at(test_db_env, account)

    response = await _reauth(client, account, _WRONG_PASSWORD)

    assert response.status_code == 403
    assert await _reauth_at(test_db_env, account) == before


async def test_reauth_sin_sesion_es_401(client: httpx.AsyncClient) -> None:
    response = await client.post(_REAUTH_PATH, json={"password": _PASSWORD})

    assert response.status_code == 401
    assert response.json()["code"] == "auth.token_missing"


async def test_reauth_con_un_token_desconocido_es_401(client: httpx.AsyncClient) -> None:
    response = await client.post(
        _REAUTH_PATH,
        json={"password": _PASSWORD},
        headers={"Authorization": f"Bearer {generate_access_token()}"},
    )

    assert response.status_code == 401
    assert response.json()["code"] == "auth.token_invalid"


async def test_reauth_esta_limitada_por_ip_como_el_login(client: httpx.AsyncClient) -> None:
    """5/min por IP, contando también las peticiones que fallan por falta de sesión."""
    for _ in range(5):
        assert (await client.post(_REAUTH_PATH, json={"password": _PASSWORD})).status_code == 401

    blocked = await client.post(_REAUTH_PATH, json={"password": _PASSWORD})

    assert blocked.status_code == 429
    assert blocked.json()["code"] == "rate_limited"
    assert "Retry-After" in blocked.headers


async def test_reauth_esta_limitada_por_usuario_aunque_cambie_la_ip(
    test_db_env: Settings, app: object
) -> None:
    """Quien tiene un token robado y rota de IP no puede probar contraseñas sin tope."""
    account = await _account(test_db_env, Role.LISTENER)
    statuses = []
    for attempt in range(6):
        async with _client(app, client_address=(f"10.0.0.{attempt + 1}", 50000)) as rotating:
            statuses.append((await _reauth(rotating, account, _WRONG_PASSWORD)).status_code)

    assert statuses == [403, 403, 403, 403, 403, 429]


async def test_ni_la_contrasena_ni_su_hash_llegan_al_log(
    test_db_env: Settings, client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    account = await _account(test_db_env, Role.LISTENER)

    with caplog.at_level(logging.DEBUG):
        await _reauth(client, account, _WRONG_PASSWORD)
        await _reauth(client, account, _PASSWORD)

    assert _WRONG_PASSWORD not in caplog.text
    assert _PASSWORD not in caplog.text
    assert "$argon2" not in caplog.text


# --- La escalera de la guarda: 401 -> 403 permiso -> 403 reautenticación -----------


async def test_una_operacion_critica_sin_reauth_pide_reautenticacion(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    admin = await _account(test_db_env, Role.ADMIN)

    response = await _put_retention(client, admin, 365)

    assert response.status_code == 403
    assert response.json()["code"] == "auth.reauth_required"
    assert await _stored_retention(test_db_env) == _DEFAULT_RETENTION_DAYS


async def test_los_tres_peldaños_de_la_escalera_tienen_codigos_distintos(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    admin_without_reauth = await _account(test_db_env, Role.ADMIN)
    listener_with_reauth = await _account(
        test_db_env, Role.LISTENER, reauth_ago=timedelta(seconds=5)
    )

    unauthenticated = await client.put(_RETENTION_PATH, json={"retention_days": 365})
    forbidden = await _put_retention(client, listener_with_reauth, 365)
    stale = await _put_retention(client, admin_without_reauth, 365)

    assert unauthenticated.status_code == 401
    assert forbidden.status_code == 403
    assert stale.status_code == 403
    codes = {
        unauthenticated.json()["code"],
        forbidden.json()["code"],
        stale.json()["code"],
    }
    assert codes == {"auth.token_missing", "auth.permission_denied", "auth.reauth_required"}


async def test_dentro_de_los_cinco_minutos_la_operacion_prospera(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    admin = await _account(test_db_env, Role.ADMIN, reauth_ago=timedelta(minutes=4, seconds=50))

    response = await _put_retention(client, admin, 365)

    assert response.status_code == 200
    assert response.json() == {"retention_days": 365, "previous_retention_days": 730}
    assert await _stored_retention(test_db_env) == 365


async def test_pasados_los_cinco_minutos_se_vuelve_a_exigir_reautenticacion(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    admin = await _account(test_db_env, Role.ADMIN, reauth_ago=timedelta(minutes=1))
    assert (await _put_retention(client, admin, 400)).status_code == 200

    await _set_reauth_ago(test_db_env, admin, timedelta(minutes=5, seconds=10))
    expired = await _put_retention(client, admin, 365)

    assert expired.status_code == 403
    assert expired.json()["code"] == "auth.reauth_required"
    assert await _stored_retention(test_db_env) == 400


async def test_la_frescura_se_comprueba_en_cada_peticion_no_una_vez_por_sesion(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    admin = await _account(test_db_env, Role.ADMIN)

    assert (await _put_retention(client, admin, 365)).status_code == 403
    assert (await _reauth(client, admin, _PASSWORD)).status_code == 200
    assert (await _put_retention(client, admin, 365)).status_code == 200
    await _set_reauth_ago(test_db_env, admin, timedelta(minutes=6))
    assert (await _put_retention(client, admin, 300)).status_code == 403


async def test_el_flujo_completo_reauth_y_cambio(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    admin = await _account(test_db_env, Role.ADMIN)

    assert (await _put_retention(client, admin, 365)).json()["code"] == "auth.reauth_required"
    assert (await _reauth(client, admin, _WRONG_PASSWORD)).status_code == 403
    assert (await _put_retention(client, admin, 365)).json()["code"] == "auth.reauth_required"
    assert (await _reauth(client, admin, _PASSWORD)).status_code == 200
    assert (await _put_retention(client, admin, 365)).status_code == 200


# --- Las dos guardas del cambio, por separado ----------------------------------------


async def test_sin_el_permiso_manage_se_rechaza_aunque_la_reautenticacion_sea_fresca(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    listener = await _account(test_db_env, Role.LISTENER)
    assert (await _reauth(client, listener, _PASSWORD)).status_code == 200

    response = await _put_retention(client, listener, 365)

    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"
    assert "server.settings.manage" not in response.text
    assert await _stored_retention(test_db_env) == _DEFAULT_RETENTION_DAYS
    assert await _change_entries(test_db_env) == []


async def test_sin_permiso_y_sin_reauth_la_respuesta_es_de_permiso_no_de_reautenticacion(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    """A quien no puede hacer la operación no se le invita a reautenticarse para ella."""
    listener = await _account(test_db_env, Role.LISTENER)

    response = await _put_retention(client, listener, 365)

    assert response.json()["code"] == "auth.permission_denied"


async def test_con_el_permiso_manage_se_rechaza_si_la_reautenticacion_no_es_fresca(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    admin = await _account(test_db_env, Role.ADMIN, reauth_ago=timedelta(minutes=30))

    response = await _put_retention(client, admin, 365)

    assert response.status_code == 403
    assert response.json()["code"] == "auth.reauth_required"
    assert await _stored_retention(test_db_env) == _DEFAULT_RETENTION_DAYS
    assert await _change_entries(test_db_env) == []


# --- GET -------------------------------------------------------------------------------


async def test_leer_la_retencion_exige_read_y_no_reautenticacion(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    admin = await _account(test_db_env, Role.ADMIN)
    listener = await _account(test_db_env, Role.LISTENER, reauth_ago=timedelta(seconds=1))

    allowed = await client.get(_RETENTION_PATH, headers=admin.headers)
    denied = await client.get(_RETENTION_PATH, headers=listener.headers)

    assert allowed.status_code == 200
    assert allowed.json() == {"retention_days": _DEFAULT_RETENTION_DAYS}
    assert denied.status_code == 403
    assert denied.json()["code"] == "auth.permission_denied"


# --- El mínimo lo decide la base de datos ----------------------------------------------


@pytest.mark.parametrize("value", [179, 1, 0, -30])
async def test_un_valor_por_debajo_del_minimo_es_un_422_limpio(
    test_db_env: Settings, client: httpx.AsyncClient, value: int
) -> None:
    admin = await _account(test_db_env, Role.ADMIN, reauth_ago=timedelta(seconds=1))

    response = await _put_retention(client, admin, value)

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "validation_error"
    assert body["errors"] == [{"field": "retention_days", "code": "below_minimum"}]
    # El rechazo no deja rastro: ni el valor cambió ni quedó una entrada a medias.
    assert await _stored_retention(test_db_env) == _DEFAULT_RETENTION_DAYS
    assert await _change_entries(test_db_env) == []


async def test_el_minimo_exacto_se_acepta(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    admin = await _account(test_db_env, Role.ADMIN, reauth_ago=timedelta(seconds=1))

    response = await _put_retention(client, admin, 180)

    assert response.status_code == 200
    assert await _stored_retention(test_db_env) == 180


@pytest.mark.parametrize("value", ["365", True, 365.5, None, 36_501])
async def test_un_valor_que_no_es_un_numero_de_dias_valido_es_422(
    test_db_env: Settings, client: httpx.AsyncClient, value: Any
) -> None:
    admin = await _account(test_db_env, Role.ADMIN, reauth_ago=timedelta(seconds=1))

    response = await _put_retention(client, admin, value)

    assert response.status_code == 422
    assert await _stored_retention(test_db_env) == _DEFAULT_RETENTION_DAYS


# --- Auditoría estricta ---------------------------------------------------------------------


async def test_el_cambio_queda_auditado_con_el_valor_anterior_y_el_nuevo(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    admin = await _account(test_db_env, Role.ADMIN, reauth_ago=timedelta(seconds=1))

    assert (await _put_retention(client, admin, 365)).status_code == 200

    entries = await _change_entries(test_db_env)
    assert len(entries) == 1
    (entry,) = entries
    assert entry["outcome"] == "succeeded"
    assert entry["change_summary"] == {
        "retention_days_before": _DEFAULT_RETENTION_DAYS,
        "retention_days_after": 365,
    }
    assert entry["resource_type"] == "setting"
    assert entry["resource_id"] == "audit.retention_days"
    assert entry["actor_user_id"] == admin.user_id
    assert entry["actor_session_id"] == admin.session_id
    assert entry["actor_role_at_time"] == "admin"
    assert entry["target_user_id"] is None


async def test_la_entrada_del_cambio_se_lee_por_la_api_de_auditoria(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    admin = await _account(test_db_env, Role.ADMIN, reauth_ago=timedelta(seconds=1))
    assert (await _put_retention(client, admin, 365)).status_code == 200

    response = await client.get(
        _AUDIT_PATH, params={"action": _CHANGE_ACTION}, headers=admin.headers
    )

    assert response.status_code == 200
    (item,) = response.json()["items"]
    assert item["change_summary"] == {
        "retention_days_before": _DEFAULT_RETENTION_DAYS,
        "retention_days_after": 365,
    }
    assert item["resource"] == {"type": "setting", "id": "audit.retention_days"}


async def test_la_entrada_del_cambio_se_sella_con_la_retencion_anterior(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    """Quien acorta la retención no deja el rastro de haberlo hecho con la vida más corta."""
    admin = await _account(test_db_env, Role.ADMIN, reauth_ago=timedelta(seconds=1))

    assert (await _put_retention(client, admin, 180)).status_code == 200

    (entry,) = await _change_entries(test_db_env)
    assert entry["retention_days_at_insert"] == _DEFAULT_RETENTION_DAYS


async def test_si_la_auditoria_no_se_puede_escribir_el_cambio_no_ocurre(
    test_db_env: Settings,
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Modo estricto (`record`, no `best_effort_audit`): sin rastro, no hay cambio.

    El sustituto escribe de verdad la entrada y **luego** falla, para que la prueba
    también demuestre que lo ya escrito en la transacción se deshace.
    """
    admin = await _account(test_db_env, Role.ADMIN, reauth_ago=timedelta(seconds=1))

    async def record_then_fail(connection: AsyncConnection, entry: AuditEntry) -> None:
        await record(connection, entry)
        await connection.execute(text("SELECT 1/0"))

    monkeypatch.setattr(retention_setting, "record", record_then_fail)

    response = await _put_retention(client, admin, 365)

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert await _stored_retention(test_db_env) == _DEFAULT_RETENTION_DAYS
    assert await _change_entries(test_db_env) == []


async def test_dos_cambios_dejan_dos_entradas_encadenadas(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    admin = await _account(test_db_env, Role.ADMIN, reauth_ago=timedelta(seconds=1))

    assert (await _put_retention(client, admin, 365)).status_code == 200
    assert (await _put_retention(client, admin, 200)).status_code == 200

    summaries = [entry["change_summary"] for entry in await _change_entries(test_db_env)]
    assert summaries == [
        {"retention_days_before": 730, "retention_days_after": 365},
        {"retention_days_before": 365, "retention_days_after": 200},
    ]


# --- Acortar la retención no acorta la vida de lo ya escrito --------------------------------


async def test_acortar_la_retencion_por_la_api_no_hace_borrable_una_entrada_ya_escrita(
    test_db_env: Settings, client: httpx.AsyncClient
) -> None:
    """De extremo a extremo y por la ruta que usaría quien quisiera borrar su rastro.

    Una entrada de 200 días, escrita cuando la retención era de 730, caducaría con una
    retención de 180. La de control, escrita con 180, es exactamente igual salvo en el
    sello: si la purga borra la de control y no la otra, el único responsable de la
    diferencia es `retention_days_at_insert`.
    """
    admin = await _account(test_db_env, Role.ADMIN, reauth_ago=timedelta(seconds=1))
    protected_id, control_id = uuid.uuid4(), uuid.uuid4()
    two_hundred_days_ago = datetime.now(timezone.utc) - timedelta(days=200)
    for event_id, stamp in ((protected_id, 730), (control_id, 180)):
        await _owner_run(
            test_db_env,
            _INSERT_EVENT_SQL,
            {"id": event_id, "occurred_at": two_hundred_days_ago, "retention_days": stamp},
        )

    assert (await _put_retention(client, admin, 180)).status_code == 200
    assert await _stored_retention(test_db_env) == 180

    app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    worker_engine = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    try:
        # Directamente por la cuenta de la aplicación, que es la que ejecuta la API.
        with pytest.raises(DBAPIError):
            async with app_engine.connect() as connection:
                async with connection.begin():
                    await connection.execute(
                        text("DELETE FROM audit_event WHERE id = :id"), {"id": protected_id}
                    )
        purge = await purge_expired_entries(worker_engine)
    finally:
        await app_engine.dispose()
        await worker_engine.dispose()

    remaining = {
        row["id"]
        for row in await _owner_run(test_db_env, "SELECT id FROM audit_event", fetch=True)
    }
    assert purge.deleted_count == 1
    assert protected_id in remaining
    assert control_id not in remaining
