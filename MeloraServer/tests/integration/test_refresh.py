"""`POST /api/v1/auth/refresh` (M4 §4 y §7.2): rotación, gracia y reutilización.

Contra `melora_ci`, sobre la app ASGI real (`httpx.ASGITransport`), mismo
estilo que `test_login.py` y `test_session_validation.py`. Las filas de
`app_user`/`session`/`refresh_token` se insertan directamente con SQL (rol
`melora_owner`) para poder fijar con precisión el estado exacto que decide
cada rama de §4.2-§4.4, sin depender de un login real (M4 aún no modifica
`identity/login.py` -- eso es un encargo aparte).

Esta suite es "el corazón del encargo" (instrucciones de esta tarea): las
tres pruebas de falso positivo de §4.5 son las que demuestran que la
rotación no echa a nadie por error, y la de concurrencia real es la única
que de verdad demuestra que el `UPDATE` atómico (§4.2, último párrafo) hace
su trabajo -- una versión con una carrera de `SELECT` + `UPDATE` en Python
la habría hecho fallar, y así se comprobó a mano antes de dejar esta
implementación (ver el informe final de la tarea).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.login import hash_access_token
from melora.identity.refresh import build_refresh_token, generate_refresh_secret, hash_refresh_token
from melora.interfaces.http.app import create_app
from melora.interfaces.http.rate_limit import RETRY_AFTER_HEADER
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

_REFRESH_PATH = "/api/v1/auth/refresh"

_INSERT_APP_USER_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at, "
    "subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, :display_name, "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
    f"'listener', :status, :now, :now, {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
)

_INSERT_SESSION_SQL = text(
    "INSERT INTO session "
    "(id, user_id, access_token_hash, access_token_expires_at, device_name, "
    "platform, remember_device, created_at, last_seen_at, expires_at, "
    "absolute_expires_at, revoked_at, revoke_reason) "
    "VALUES (:id, :user_id, :access_token_hash, :access_token_expires_at, "
    "'Test device', 'unknown', :remember_device, :now, :now, :expires_at, "
    "'2999-01-01T00:00:00Z', :revoked_at, :revoke_reason)"
)

_INSERT_REFRESH_TOKEN_SQL = text(
    "INSERT INTO refresh_token "
    "(id, session_id, token_hash, status, created_at, expires_at, used_at, "
    "revoked_at, revoke_reason) "
    "VALUES (:id, :session_id, :token_hash, :status, :created_at, :expires_at, "
    ":used_at, :revoked_at, :revoke_reason)"
)


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings) -> None:
    await apply_migrations()


def _client(app: object) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def _insert_user_and_session(
    settings: Settings,
    *,
    account_status: str = "active",
    remember_device: bool = False,
    session_expires_in: timedelta = timedelta(hours=24),
    session_revoked_at: datetime | None = None,
    session_revoke_reason: str | None = None,
) -> tuple[uuid.UUID, uuid.UUID]:
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    username = f"user-{uuid.uuid4().hex[:12]}"
    now = datetime.now(timezone.utc)

    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    _INSERT_APP_USER_SQL,
                    {
                        "id": user_id,
                        "username": username,
                        "email": f"{username}@example.test",
                        "display_name": username,
                        "status": account_status,
                        "now": now,
                    },
                )
                await connection.execute(
                    _INSERT_SESSION_SQL,
                    {
                        "id": session_id,
                        "user_id": user_id,
                        "access_token_hash": uuid.uuid4().bytes + uuid.uuid4().bytes,
                        "access_token_expires_at": now + timedelta(seconds=900),
                        "remember_device": remember_device,
                        "now": now,
                        "expires_at": now + session_expires_in,
                        "revoked_at": session_revoked_at,
                        "revoke_reason": session_revoke_reason,
                    },
                )
    finally:
        await engine.dispose()
    return user_id, session_id


async def _insert_refresh_token(
    settings: Settings,
    session_id: uuid.UUID,
    *,
    status: str = "active",
    expires_in: timedelta = timedelta(days=90),
    used_at: datetime | None = None,
    revoked_at: datetime | None = None,
    revoke_reason: str | None = None,
    token: str | None = None,
) -> tuple[uuid.UUID, str]:
    """Inserta una fila de `refresh_token` con el estado exacto que decide una
    rama de §4.2-§4.4, y devuelve `(id, cadena_en_claro)`.
    """
    refresh_token_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    plain_token = token or build_refresh_token(session_id, generate_refresh_secret())

    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    _INSERT_REFRESH_TOKEN_SQL,
                    {
                        "id": refresh_token_id,
                        "session_id": session_id,
                        "token_hash": hash_refresh_token(plain_token),
                        "status": status,
                        "created_at": now,
                        "expires_at": now + expires_in,
                        "used_at": used_at,
                        "revoked_at": revoked_at,
                        "revoke_reason": revoke_reason,
                    },
                )
    finally:
        await engine.dispose()
    return refresh_token_id, plain_token


async def _set_replaced_by(
    settings: Settings, *, plain_token: str, new_id: uuid.UUID
) -> None:
    """Encadena `replaced_by` de un token ya insertado, como hace una rotación real."""
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    text("UPDATE refresh_token SET replaced_by = :new_id WHERE token_hash = :hash"),
                    {"new_id": new_id, "hash": hash_refresh_token(plain_token)},
                )
    finally:
        await engine.dispose()


async def _fetch_refresh_token_by_id(settings: Settings, refresh_token_id: uuid.UUID) -> dict:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT id, session_id, status, replaced_by, used_at, revoked_at, "
                        "revoke_reason, expires_at FROM refresh_token WHERE id = :id"
                    ),
                    {"id": refresh_token_id},
                )
            ).mappings().first()
    finally:
        await engine.dispose()
    assert row is not None
    return dict(row)


async def _fetch_refresh_token_by_plain(settings: Settings, plain_token: str) -> dict | None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT id, session_id, status, replaced_by, used_at, revoked_at, "
                        "revoke_reason, expires_at FROM refresh_token WHERE token_hash = :hash"
                    ),
                    {"hash": hash_refresh_token(plain_token)},
                )
            ).mappings().first()
    finally:
        await engine.dispose()
    return dict(row) if row is not None else None


async def _count_active_refresh_tokens(settings: Settings, session_id: uuid.UUID) -> int:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await connection.scalar(
                text(
                    "SELECT count(*) FROM refresh_token "
                    "WHERE session_id = :session_id AND status = 'active'"
                ),
                {"session_id": session_id},
            )
    finally:
        await engine.dispose()


async def _fetch_session(settings: Settings, session_id: uuid.UUID) -> dict:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT access_token_hash, access_token_expires_at, expires_at, "
                        "revoked_at, revoke_reason FROM session WHERE id = :id"
                    ),
                    {"id": session_id},
                )
            ).mappings().first()
    finally:
        await engine.dispose()
    assert row is not None
    return dict(row)


# ---------------------------------------------------------------------------
# Rotación normal (requisito explícito del encargo).
# ---------------------------------------------------------------------------


async def test_normal_rotation_marks_old_rotated_with_replaced_by_and_keeps_a_single_active(
    test_db_env: Settings,
) -> None:
    app = create_app(settings=test_db_env)
    _, session_id = await _insert_user_and_session(test_db_env)
    old_id, old_token = await _insert_refresh_token(test_db_env, session_id)

    async with _client(app) as client:
        response = await client.post(_REFRESH_PATH, json={"refresh_token": old_token})

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "Bearer"
    assert body["expires_in"] == 900
    assert body["session_id"] == str(session_id)
    assert body["refresh_token"] != old_token
    assert set(body.keys()) == {
        "access_token", "token_type", "expires_in", "refresh_token",
        "refresh_expires_in", "session_id",
    }
    assert response.headers["Cache-Control"] == "no-store"

    old_row = await _fetch_refresh_token_by_id(test_db_env, old_id)
    new_row = await _fetch_refresh_token_by_plain(test_db_env, body["refresh_token"])
    assert old_row["status"] == "rotated"
    assert old_row["used_at"] is not None
    assert new_row is not None
    assert old_row["replaced_by"] == new_row["id"]
    assert new_row["status"] == "active"
    assert await _count_active_refresh_tokens(test_db_env, session_id) == 1

    session_row = await _fetch_session(test_db_env, session_id)
    assert bytes(session_row["access_token_hash"]) == hash_access_token(body["access_token"])


# ---------------------------------------------------------------------------
# §4.5, falso positivo 3 (y la prueba de concurrencia real exigida aparte):
# dos rotaciones concurrentes del mismo token legítimo, contra PostgreSQL de
# verdad. Es también el falso positivo 1 ("dos peticiones del cliente
# refrescan a la vez"): desde el servidor, las dos situaciones son
# indistinguibles -- lo único que importa es que dos peticiones concurrentes
# presentan el mismo token, sea porque el cliente se duplicó o porque dos
# procesos de servidor compitieron.
# ---------------------------------------------------------------------------


async def test_concurrent_refreshes_of_the_same_token_do_not_revoke_the_session(
    test_db_env: Settings,
) -> None:
    """La ganadora rota por el camino directo (§4.2); la perdedora entra por
    la gracia (§4.3), no por la reutilización (§4.4). Las dos deben acabar
    con `200` y un par usable, y la sesión debe seguir viva.

    Dos clientes HTTP independientes (no una sola conexión secuencial) para
    que las peticiones viajen de verdad en paralelo por el `ASGITransport`,
    y `asyncio.gather` para que ambas corrutinas se ejecuten concurrentemente
    de principio a fin -- nada de dobles ni de simular la carrera llamando a
    la función dos veces en secuencia.
    """
    app = create_app(settings=test_db_env)
    _, session_id = await _insert_user_and_session(test_db_env)
    _, shared_token = await _insert_refresh_token(test_db_env, session_id)

    async def _attempt() -> httpx.Response:
        async with _client(app) as client:
            return await client.post(_REFRESH_PATH, json={"refresh_token": shared_token})

    first, second = await asyncio.gather(_attempt(), _attempt())

    assert first.status_code == 200
    assert second.status_code == 200
    first_body, second_body = first.json(), second.json()
    # Dos pares distintos (§4.3: la gracia devuelve un par nuevo, nunca el
    # mismo par emitido antes).
    assert first_body["refresh_token"] != second_body["refresh_token"]
    assert first_body["access_token"] != second_body["access_token"]

    session_row = await _fetch_session(test_db_env, session_id)
    assert session_row["revoked_at"] is None
    assert await _count_active_refresh_tokens(test_db_env, session_id) == 1

    # El par que sobrevive de verdad autentica: una tercera rotación con él
    # debe seguir funcionando, no encontrar la familia muerta.
    surviving_token = (
        second_body["refresh_token"]
        if (await _fetch_refresh_token_by_plain(test_db_env, second_body["refresh_token"]))[
            "status"
        ]
        == "active"
        else first_body["refresh_token"]
    )
    async with _client(app) as client:
        third = await client.post(_REFRESH_PATH, json={"refresh_token": surviving_token})
    assert third.status_code == 200


async def test_concurrent_refreshes_with_two_different_tokens_of_the_family_both_succeed(
    test_db_env: Settings,
) -> None:
    """Cuarto falso positivo, no enumerado en §4.5 y encontrado en la revisión de M4.

    La prueba de arriba lanza dos peticiones con el **mismo** token. Ésta usa
    dos **distintos** de la misma familia -- el `active` actual y el `rotated`
    inmediatamente anterior, dentro de la gracia --, que es lo que ocurre
    cuando dos ventanas de la app comparten almacén: una ya rotó y guardó el
    nuevo, la otra sigue con el viejo en memoria.

    Es un camino de código distinto: con el mismo token, la perdedora vuelve a
    consultar en sentencias nuevas y todo encaja. Con tokens distintos, la
    presentación del `rotated` entra en `_grace_rotate`, cuyo `UPDATE ... WHERE
    status='active'` se queda esperando el bloqueo del `active` viejo; al
    obtenerlo ese token ya es `rotated` y el sustituto **todavía no es visible
    en la instantánea de esa sentencia** (READ COMMITTED). Cero filas, y el
    servicio lo interpretaba como estado inexplicable: `401
    auth.session_revoked` a un cliente honesto, que por R-C5 borra su
    credencial y exige contraseña otra vez.

    Contra la implementación anterior esto fallaba **20 de 20** veces. No es
    una carrera improbable: es determinista.
    """
    app = create_app(settings=test_db_env)
    _, session_id = await _insert_user_and_session(test_db_env)
    now = datetime.now(timezone.utc)
    active_id, active_token = await _insert_refresh_token(test_db_env, session_id)
    _, rotated_token = await _insert_refresh_token(
        test_db_env, session_id, status="rotated", used_at=now
    )
    await _set_replaced_by(test_db_env, plain_token=rotated_token, new_id=active_id)

    async def _attempt(token: str) -> httpx.Response:
        async with _client(app) as client:
            return await client.post(_REFRESH_PATH, json={"refresh_token": token})

    with_active, with_rotated = await asyncio.gather(
        _attempt(active_token), _attempt(rotated_token)
    )

    assert with_active.status_code == 200
    assert with_rotated.status_code == 200, with_rotated.json().get("code")

    session_row = await _fetch_session(test_db_env, session_id)
    assert session_row["revoked_at"] is None
    assert await _count_active_refresh_tokens(test_db_env, session_id) == 1


# ---------------------------------------------------------------------------
# §4.5, falso positivo 2: corte de red tras rotar. El cliente nunca vio la
# respuesta y reintenta con el token **anterior** (ya rotado) dentro de la
# ventana de gracia.
# ---------------------------------------------------------------------------


async def test_retry_after_a_lost_response_within_grace_gets_a_new_pair_not_revocation(
    test_db_env: Settings,
) -> None:
    app = create_app(settings=test_db_env)
    _, session_id = await _insert_user_and_session(test_db_env)
    _, original_token = await _insert_refresh_token(test_db_env, session_id)

    async with _client(app) as client:
        first_response = await client.post(_REFRESH_PATH, json={"refresh_token": original_token})
        assert first_response.status_code == 200
        # El cliente "pierde" esa respuesta y reintenta con el token que ya
        # tenía -- el único que conoce, porque nunca vio el par nuevo.
        retry_response = await client.post(_REFRESH_PATH, json={"refresh_token": original_token})

    assert retry_response.status_code == 200
    retry_body = retry_response.json()
    assert retry_body["refresh_token"] != first_response.json()["refresh_token"]

    session_row = await _fetch_session(test_db_env, session_id)
    assert session_row["revoked_at"] is None
    assert await _count_active_refresh_tokens(test_db_env, session_id) == 1


async def test_grace_window_of_zero_disables_the_grace(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§4.3: `MELORA_REFRESH_REUSE_GRACE_SECONDS=0` es la forma documentada de
    desactivar la gracia por completo -- confirma que el valor por defecto
    (10 s) es el que de verdad absorbe los reintentos de las pruebas de
    arriba, y no una coincidencia de temporización.
    """
    monkeypatch.setenv("MELORA_REFRESH_REUSE_GRACE_SECONDS", "0")
    app = create_app(settings=test_db_env)
    _, session_id = await _insert_user_and_session(test_db_env)
    _, original_token = await _insert_refresh_token(test_db_env, session_id)

    async with _client(app) as client:
        first_response = await client.post(_REFRESH_PATH, json={"refresh_token": original_token})
        assert first_response.status_code == 200
        retry_response = await client.post(_REFRESH_PATH, json={"refresh_token": original_token})

    assert retry_response.status_code == 401
    assert retry_response.json()["code"] == "auth.session_revoked"
    session_row = await _fetch_session(test_db_env, session_id)
    assert session_row["revoked_at"] is not None
    assert session_row["revoke_reason"] == "refresh_reuse"


# ---------------------------------------------------------------------------
# Reutilización de verdad, fuera de la ventana de gracia (requisito explícito).
# ---------------------------------------------------------------------------


async def test_reuse_outside_the_grace_window_revokes_the_whole_family(
    test_db_env: Settings,
) -> None:
    app = create_app(settings=test_db_env)
    _, session_id = await _insert_user_and_session(test_db_env)
    # Simula un token ya rotado hace mucho (fuera de cualquier gracia
    # razonable) presentado de nuevo -- el caso de un token robado que se usa
    # tarde. El `active` actual de la familia también debe existir para que
    # el escenario sea realista.
    stolen_id, stolen_token = await _insert_refresh_token(
        test_db_env, session_id, status="rotated", used_at=datetime.now(timezone.utc) - timedelta(hours=1)
    )
    current_active_id, current_active_token = await _insert_refresh_token(
        test_db_env, session_id, status="active"
    )
    await _mark_replaced_by(test_db_env, stolen_id, current_active_id)

    async with _client(app) as client:
        response = await client.post(_REFRESH_PATH, json={"refresh_token": stolen_token})

    assert response.status_code == 401
    assert response.json()["code"] == "auth.session_revoked"

    session_row = await _fetch_session(test_db_env, session_id)
    assert session_row["revoked_at"] is not None
    assert session_row["revoke_reason"] == "refresh_reuse"

    current_active_row = await _fetch_refresh_token_by_id(test_db_env, current_active_id)
    assert current_active_row["status"] == "revoked"
    assert current_active_row["revoke_reason"] == "refresh_reuse"

    # El token que estaba vigente en el momento de la reutilización tampoco
    # sirve ya para nada: la familia entera murió (§4.4, punto 1-3).
    async with _client(app) as client:
        follow_up = await client.post(_REFRESH_PATH, json={"refresh_token": current_active_token})
    assert follow_up.status_code == 401
    assert follow_up.json()["code"] == "auth.session_revoked"


async def _mark_replaced_by(settings: Settings, old_id: uuid.UUID, new_id: uuid.UUID) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    text("UPDATE refresh_token SET replaced_by = :new_id WHERE id = :old_id"),
                    {"new_id": new_id, "old_id": old_id},
                )
    finally:
        await engine.dispose()


async def test_no_secret_leaks_into_the_security_log_on_reuse_detection(
    test_db_env: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """§4.4 punto 5: `user_id`, `session_id` e instante, y nada más."""
    app = create_app(settings=test_db_env)
    user_id, session_id = await _insert_user_and_session(test_db_env)
    _, stolen_token = await _insert_refresh_token(
        test_db_env, session_id, status="rotated", used_at=datetime.now(timezone.utc) - timedelta(hours=1)
    )
    await _insert_refresh_token(test_db_env, session_id, status="active")

    with caplog.at_level(logging.WARNING):
        async with _client(app) as client:
            response = await client.post(_REFRESH_PATH, json={"refresh_token": stolen_token})

    assert response.status_code == 401
    assert "security.refresh_reuse_detected" in caplog.text
    assert str(user_id) in caplog.text
    assert str(session_id) in caplog.text
    assert stolen_token not in caplog.text


# ---------------------------------------------------------------------------
# Los demás rechazos de §7.2.
# ---------------------------------------------------------------------------


async def test_unknown_refresh_token_is_rejected(test_db_env: Settings) -> None:
    app = create_app(settings=test_db_env)
    unknown_token = build_refresh_token(uuid.uuid4(), generate_refresh_secret())

    async with _client(app) as client:
        response = await client.post(_REFRESH_PATH, json={"refresh_token": unknown_token})

    assert response.status_code == 401
    assert response.json()["code"] == "auth.refresh_token_invalid"


async def test_expired_refresh_token_is_rejected_and_marked_revoked(
    test_db_env: Settings,
) -> None:
    app = create_app(settings=test_db_env)
    _, session_id = await _insert_user_and_session(test_db_env)
    token_id, expired_token = await _insert_refresh_token(
        test_db_env, session_id, expires_in=timedelta(seconds=-1)
    )

    async with _client(app) as client:
        response = await client.post(_REFRESH_PATH, json={"refresh_token": expired_token})

    assert response.status_code == 401
    assert response.json()["code"] == "auth.refresh_token_expired"

    row = await _fetch_refresh_token_by_id(test_db_env, token_id)
    assert row["status"] == "revoked"
    assert row["revoke_reason"] == "expired"


async def test_disabled_account_cannot_resurrect_its_session_via_refresh(
    test_db_env: Settings,
) -> None:
    """El camino directo (§4.2 paso 2): ni siquiera un `active` legítimo
    puede refrescar la sesión de una cuenta desactivada. La rotación
    tentativa se deshace por completo -- el token original queda `active`,
    listo para que una reactivación futura de la cuenta lo pueda usar.
    """
    app = create_app(settings=test_db_env)
    _, session_id = await _insert_user_and_session(test_db_env, account_status="disabled")
    token_id, token = await _insert_refresh_token(test_db_env, session_id)

    async with _client(app) as client:
        response = await client.post(_REFRESH_PATH, json={"refresh_token": token})

    assert response.status_code == 401
    assert response.json()["code"] == "auth.account_disabled"

    row = await _fetch_refresh_token_by_id(test_db_env, token_id)
    assert row["status"] == "active"
    assert row["replaced_by"] is None


async def test_presenting_a_rotated_token_of_an_already_revoked_session_has_nothing_to_revoke(
    test_db_env: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """Última fila de la tabla de §4.4: la familia ya está muerta por otra
    vía (aquí, un logout ya escrito a mano). No debe volver a registrarse un
    evento de reutilización por una presentación tardía sobre una sesión que
    ya no está viva.
    """
    app = create_app(settings=test_db_env)
    _, session_id = await _insert_user_and_session(
        test_db_env,
        session_revoked_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        session_revoke_reason="user_logout",
    )
    _, old_token = await _insert_refresh_token(
        test_db_env,
        session_id,
        status="rotated",
        used_at=datetime.now(timezone.utc) - timedelta(minutes=5),
    )

    with caplog.at_level(logging.WARNING):
        async with _client(app) as client:
            response = await client.post(_REFRESH_PATH, json={"refresh_token": old_token})

    assert response.status_code == 401
    assert response.json()["code"] == "auth.session_revoked"
    assert "security.refresh_reuse_detected" not in caplog.text

    session_row = await _fetch_session(test_db_env, session_id)
    # No se ha reescrito el motivo original de revocación.
    assert session_row["revoke_reason"] == "user_logout"


async def test_non_ascii_refresh_token_is_rejected_not_a_server_error(
    test_db_env: Settings,
) -> None:
    """Regresión del 500 no autenticado (revisión de M4, reproducido en vivo).

    §7.2 exige `401 auth.refresh_token_invalid` para un token desconocido **o
    mal formado**. El hash con `encode("ascii")` levantaba `UnicodeEncodeError`
    antes de llegar a la base, y `rotate` solo captura `(OSError,
    SQLAlchemyError)`: cualquiera podía provocar un `500` y una traza completa
    en el log con una petición de veinte bytes y sin credencial ninguna.
    """
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        response = await client.post(_REFRESH_PATH, json={"refresh_token": "ñ.abcdef"})

    assert response.status_code == 401
    assert response.json()["code"] == "auth.refresh_token_invalid"


async def test_presenting_a_token_already_closed_as_expired_does_not_revoke_the_family(
    test_db_env: Settings,
) -> None:
    """§4.4 sobre este caso concreto: "**no** es reutilización".

    Un token que este servicio ya cerró por caducado queda `revoked` con
    motivo `expired`. Si su dueño lo vuelve a presentar y la familia sigue
    viva, la rama de `revoked` lo trataba como robo y mataba la sesión entera.

    Hoy el camino es inalcanzable porque `login` y `refresh` fijan la
    caducidad de la sesión igual que la del token, así que el filtro de
    familia viva corta antes. Esta prueba construye el estado a mano, que es
    lo único que separa "hoy no pasa" de "no puede pasar": sin ella, el día
    que alguien desacople esas dos caducidades, un reintento benigno echaría
    al usuario y nada se pondría rojo.
    """
    app = create_app(settings=test_db_env)
    _, session_id = await _insert_user_and_session(test_db_env)
    now = datetime.now(timezone.utc)
    # La familia sigue viva: hay un `active` sano además del caducado.
    await _insert_refresh_token(test_db_env, session_id)
    _, expired_token = await _insert_refresh_token(
        test_db_env,
        session_id,
        status="revoked",
        expires_in=-timedelta(minutes=5),
        revoked_at=now,
        revoke_reason="expired",
    )

    async with _client(app) as client:
        response = await client.post(_REFRESH_PATH, json={"refresh_token": expired_token})

    assert response.status_code == 401
    assert response.json()["code"] == "auth.refresh_token_expired"
    session_row = await _fetch_session(test_db_env, session_id)
    assert session_row["revoked_at"] is None, "la familia no debe morir por un token caducado"
    assert await _count_active_refresh_tokens(test_db_env, session_id) == 1


async def test_malformed_body_is_a_validation_error(test_db_env: Settings) -> None:
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        response = await client.post(_REFRESH_PATH, json={})

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


# ---------------------------------------------------------------------------
# Límite de peticiones (§7.2): 60/min. Se prueba el contador por sesión, que
# es el que fija ADR-0011 §6; el de por IP lo cubre `RateLimitMiddleware`,
# ya probado en `tests/unit/test_rate_limit.py` y `test_login.py`.
# ---------------------------------------------------------------------------


async def test_session_rate_limit_blocks_the_request_past_the_limit(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """61 presentaciones del mismo prefijo de sesión en el mismo minuto: la
    61 debe bloquearse con `429`, sin necesidad de que el token sea válido
    -- el límite se aplica antes de tocar la base de datos (§7.2).
    """
    from melora.interfaces.http import refresh_session_rate_limit as limiter_module

    monkeypatch.setattr(limiter_module.time, "monotonic", lambda: 1_000.0)
    app = create_app(settings=test_db_env)
    session_id = uuid.uuid4()
    malformed_token = build_refresh_token(session_id, "not-a-real-secret")

    async with _client(app) as client:
        responses = [
            await client.post(_REFRESH_PATH, json={"refresh_token": malformed_token})
            for _ in range(61)
        ]

    assert [r.status_code for r in responses[:60]] == [401] * 60
    blocked = responses[60]
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "rate_limited"
    assert RETRY_AFTER_HEADER in blocked.headers


# ---------------------------------------------------------------------------
# Base de datos no disponible (§7.2): `503`, nunca un veredicto de credencial.
# ---------------------------------------------------------------------------


async def test_database_unavailable_returns_503_and_never_a_credential_verdict() -> None:
    from fastapi import FastAPI

    from melora.identity.refresh import RefreshService
    from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
    from melora.interfaces.http.routes.refresh import build_refresh_router
    from melora.platform.config import RefreshTokenSettings

    unreachable_engine = create_async_engine(
        "postgresql+asyncpg://baduser:badpass@127.0.0.1:1/nodb"
    )
    refresh_service = RefreshService(
        engine=unreachable_engine,
        access_token_ttl_seconds=900,
        refresh_token_settings=RefreshTokenSettings(
            grace_seconds=10, remembered_ttl_days=90, session_ttl_hours=24
        ),
    )
    app = FastAPI()
    app.include_router(build_refresh_router(refresh_service, RefreshSessionRateLimiter()))

    async with _client(app) as client:
        response = await client.post(
            _REFRESH_PATH,
            json={"refresh_token": build_refresh_token(uuid.uuid4(), generate_refresh_secret())},
        )
    await refresh_service.aclose()

    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"
    assert RETRY_AFTER_HEADER in response.headers
    assert response.headers["Cache-Control"] == "no-store"
