"""`melora break-glass` (D-101) contra PostgreSQL real.

Cada requisito del encargo tiene una prueba que fallaría sin su garantía. Lo que
se comprueba es el estado de la base (el hash, las sesiones, el rastro), no lo
que el comando dice de sí mismo.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.engine import create_app_engine
from melora.data.migrate import apply_migrations
from melora.entrypoints import cli
from melora.identity import owner_break_glass
from melora.identity.login import (
    LoginCredentials,
    LoginFailed,
    LoginResult,
    LoginService,
    LoginSuccess,
)
from melora.identity.owner_break_glass import (
    BreakGlassError,
    NewOwnerPassword,
    OwnerAccount,
    find_resettable_owner,
    reset_owner_password,
)
from melora.identity.passwords import Argon2PasswordHasher, load_password_hashing_settings
from melora.platform.config import RefreshTokenSettings, Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM, TEST_KEYRING

_OLD_PASSWORD = "contrasena-vieja-del-owner-1927"
_NEW_PASSWORD = "tendedero-azul-lluvia-4471"
_OWNER_USERNAME = "bgowner"

_INSERT_USER_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at, "
    "subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, :username, :password_hash, :role, :status, now(), now(), "
    f"{SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
)

_INSERT_SESSION_SQL = text(
    "INSERT INTO session "
    "(id, user_id, access_token_hash, access_token_expires_at, device_name, "
    "platform, remember_device, created_at, last_seen_at, expires_at, absolute_expires_at) "
    "VALUES (:id, :user_id, :access_token_hash, now() + interval '15 minutes', "
    "'Test device', 'unknown', false, now(), now(), now() + interval '1 day', "
    "'2999-01-01T00:00:00Z')"
)

_INSERT_REFRESH_TOKEN_SQL = text(
    "INSERT INTO refresh_token "
    "(id, session_id, token_hash, status, created_at, expires_at) "
    "VALUES (:id, :session_id, :token_hash, 'active', now(), now() + interval '90 days')"
)


async def _run(settings: Settings, sql: Any, params: dict[str, Any] | None = None) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(sql if not isinstance(sql, str) else text(sql), params or {})
    finally:
        await engine.dispose()


async def _fetch(settings: Settings, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return [dict(row) for row in (await connection.execute(text(sql), params or {})).mappings()]
    finally:
        await engine.dispose()


async def _clear(settings: Settings) -> None:
    # El índice de Owner único obliga a que la prueba sea dueña de *el* Owner.
    await _run(settings, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    await _run(settings, "DELETE FROM app_user WHERE role = 'owner' OR username LIKE 'bgother-%'")


@pytest.fixture(autouse=True)
def _interactive_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    # D-404: bajo pytest la entrada no es un terminal y la orden la rechazaria antes de preguntar.
    monkeypatch.setattr(cli, "_stdin_is_terminal", lambda: True)


@pytest.fixture(autouse=True)
async def _clean(test_db_env: Settings):
    await apply_migrations()
    await _clear(test_db_env)
    yield
    await _clear(test_db_env)


async def _insert_user(
    settings: Settings, *, role: str, username: str, status: str = "active"
) -> uuid.UUID:
    user_id = uuid.uuid4()
    await _run(
        settings,
        _INSERT_USER_SQL,
        {
            "id": user_id,
            "username": username,
            "email": f"{username}@example.test",
            "password_hash": Argon2PasswordHasher(load_password_hashing_settings()).hash_sync(
                _OLD_PASSWORD
            ),
            "role": role,
            "status": status,
        },
    )
    return user_id


async def _insert_session(settings: Settings, user_id: uuid.UUID) -> uuid.UUID:
    session_id = uuid.uuid4()
    await _run(
        settings,
        _INSERT_SESSION_SQL,
        {"id": session_id, "user_id": user_id, "access_token_hash": os.urandom(32)},
    )
    await _run(
        settings,
        _INSERT_REFRESH_TOKEN_SQL,
        {"id": uuid.uuid4(), "session_id": session_id, "token_hash": os.urandom(32)},
    )
    return session_id


async def _password_hash(settings: Settings, user_id: uuid.UUID) -> str:
    rows = await _fetch(settings, "SELECT password_hash FROM app_user WHERE id = :id", {"id": user_id})
    return rows[0]["password_hash"]


async def _break_glass_entries(settings: Settings) -> list[dict[str, Any]]:
    return await _fetch(
        settings, "SELECT * FROM audit_event WHERE action = 'owner.break_glass' ORDER BY occurred_at"
    )


async def _alive_session_count(settings: Settings, user_id: uuid.UUID) -> int:
    rows = await _fetch(
        settings,
        "SELECT count(*) AS n FROM session WHERE user_id = :id AND revoked_at IS NULL",
        {"id": user_id},
    )
    return rows[0]["n"]


async def _active_refresh_token_count(settings: Settings, user_id: uuid.UUID) -> int:
    rows = await _fetch(
        settings,
        "SELECT count(*) AS n FROM refresh_token r JOIN session s ON s.id = r.session_id "
        "WHERE s.user_id = :id AND r.status != 'revoked'",
        {"id": user_id},
    )
    return rows[0]["n"]


async def _verifies(password: str, phc_hash: str) -> bool:
    return await Argon2PasswordHasher(load_password_hashing_settings()).verify(password, phc_hash)


@pytest.fixture
def owner_id(test_db_env: Settings) -> uuid.UUID:
    return asyncio.run(_insert_user(test_db_env, role="owner", username=_OWNER_USERNAME))


def _answer(monkeypatch: pytest.MonkeyPatch, *, confirmation: str, passwords: list[str]) -> None:
    monkeypatch.setattr("builtins.input", lambda _prompt: confirmation)
    answers = iter(passwords)
    monkeypatch.setattr("getpass.getpass", lambda _prompt="": next(answers))


# -- Confirmación explícita ---------------------------------------------------


def test_nothing_changes_unless_the_account_name_is_typed_back(
    test_db_env: Settings, owner_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = asyncio.run(_password_hash(test_db_env, owner_id))
    # Si la confirmación no frenara, se llegaría a pedir la contraseña: el
    # iterador vacío haría fallar la prueba con `StopIteration`.
    _answer(monkeypatch, confirmation="otro-nombre", passwords=[])

    assert cli.main(["break-glass"]) == 2

    def end_of_input(_prompt: str) -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", end_of_input)
    assert cli.main(["break-glass"]) == 2

    assert asyncio.run(_password_hash(test_db_env, owner_id)) == before
    assert asyncio.run(_break_glass_entries(test_db_env)) == []


def test_the_command_resets_the_password_and_never_prints_it_or_a_hash(
    test_db_env: Settings,
    owner_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    old_hash = asyncio.run(_password_hash(test_db_env, owner_id))
    _answer(monkeypatch, confirmation=_OWNER_USERNAME, passwords=[_NEW_PASSWORD, _NEW_PASSWORD])

    assert cli.main(["break-glass"]) == 0

    new_hash = asyncio.run(_password_hash(test_db_env, owner_id))
    assert asyncio.run(_verifies(_NEW_PASSWORD, new_hash))
    assert not asyncio.run(_verifies(_OLD_PASSWORD, new_hash))
    output = capsys.readouterr()
    for secret in (_NEW_PASSWORD, _OLD_PASSWORD, old_hash, new_hash, "$argon2"):
        assert secret not in output.out + output.err
    # Ni el identificador de la cuenta.
    assert str(owner_id) not in output.out + output.err


def test_mismatched_passwords_change_nothing(
    test_db_env: Settings, owner_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = asyncio.run(_password_hash(test_db_env, owner_id))
    _answer(monkeypatch, confirmation=_OWNER_USERNAME, passwords=[_NEW_PASSWORD, "otra-distinta-9921"])

    assert cli.main(["break-glass"]) == 2

    assert asyncio.run(_password_hash(test_db_env, owner_id)) == before
    assert asyncio.run(_break_glass_entries(test_db_env)) == []


# -- Política de contraseñas --------------------------------------------------


@pytest.mark.parametrize(
    "weak_password",
    [
        "corta",  # menos de la longitud mínima
        "melora-nueva-clave-2026",  # contiene el nombre del producto
        "password123",  # en la lista de contraseñas triviales
    ],
)
def test_a_weak_password_is_refused_and_nothing_changes(
    test_db_env: Settings,
    owner_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    weak_password: str,
) -> None:
    asyncio.run(_insert_session(test_db_env, owner_id))
    before = asyncio.run(_password_hash(test_db_env, owner_id))
    _answer(monkeypatch, confirmation=_OWNER_USERNAME, passwords=[weak_password, weak_password])

    assert cli.main(["break-glass"]) == 2

    assert "política" in capsys.readouterr().err
    assert asyncio.run(_password_hash(test_db_env, owner_id)) == before
    assert asyncio.run(_alive_session_count(test_db_env, owner_id)) == 1
    assert asyncio.run(_break_glass_entries(test_db_env)) == []


# -- Sin Owner activo ---------------------------------------------------------


def test_it_refuses_cleanly_when_there_is_no_active_owner(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _answer(monkeypatch, confirmation="", passwords=[])

    assert cli.main(["break-glass"]) == 2

    error = capsys.readouterr().err
    assert "No hay ningún Owner activo" in error
    # Dice qué hacer en su lugar.
    assert "MELORA_OWNER_USERNAME" in error
    assert asyncio.run(_break_glass_entries(test_db_env)) == []


def test_a_disabled_owner_is_not_an_active_owner(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    asyncio.run(_insert_user(test_db_env, role="owner", username=_OWNER_USERNAME, status="disabled"))
    _answer(monkeypatch, confirmation="", passwords=[])

    assert cli.main(["break-glass"]) == 2

    assert "No hay ningún Owner activo" in capsys.readouterr().err


# -- Sesiones y refresh tokens ------------------------------------------------


def test_every_session_and_refresh_token_of_the_owner_is_revoked_and_nobody_elses(
    test_db_env: Settings, owner_id: uuid.UUID
) -> None:
    other_id = asyncio.run(
        _insert_user(test_db_env, role="listener", username=f"bgother-{uuid.uuid4().hex[:8]}")
    )
    asyncio.run(_insert_session(test_db_env, owner_id))
    asyncio.run(_insert_session(test_db_env, owner_id))
    asyncio.run(_insert_session(test_db_env, other_id))
    assert asyncio.run(_alive_session_count(test_db_env, owner_id)) == 2

    owner = asyncio.run(find_resettable_owner(test_db_env))
    result = asyncio.run(
        reset_owner_password(test_db_env, owner, NewOwnerPassword(_NEW_PASSWORD), TEST_KEYRING)
    )

    assert result.revoked_sessions == 2
    assert asyncio.run(_alive_session_count(test_db_env, owner_id)) == 0
    assert asyncio.run(_active_refresh_token_count(test_db_env, owner_id)) == 0
    # El aislamiento entre usuarios sigue en pie: la cuenta de otro no se toca.
    assert asyncio.run(_alive_session_count(test_db_env, other_id)) == 1
    assert asyncio.run(_active_refresh_token_count(test_db_env, other_id)) == 1


# -- Auditoría estricta -------------------------------------------------------


def test_the_audit_entry_is_system_actor_with_the_break_glass_mark(
    test_db_env: Settings, owner_id: uuid.UUID
) -> None:
    asyncio.run(_insert_session(test_db_env, owner_id))
    owner = asyncio.run(find_resettable_owner(test_db_env))

    asyncio.run(
        reset_owner_password(test_db_env, owner, NewOwnerPassword(_NEW_PASSWORD), TEST_KEYRING)
    )

    (entry,) = asyncio.run(_break_glass_entries(test_db_env))
    assert entry["outcome"] == "succeeded"
    assert entry["actor_kind"] == "system"
    assert entry["actor_user_id"] is None
    assert entry["target_user_id"] == owner_id
    assert entry["target_role_at_time"] == "owner"
    assert entry["change_summary"] == {
        "field": "password",
        "changed": True,
        "break_glass": True,
        "revoked_count": 1,
    }
    # Distinguible de un cambio de contraseña ordinario: el hecho `field` no basta.
    assert "break_glass" in entry["change_summary"]
    # El rastro nunca contiene la contraseña ni el hash.
    assert _NEW_PASSWORD not in str(entry)
    assert "$argon2" not in str(entry)


def test_without_an_audit_entry_nothing_happens(
    test_db_env: Settings, owner_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Modo estricto: si el rastro no se puede escribir, la acción se deshace entera."""
    asyncio.run(_insert_session(test_db_env, owner_id))
    before = asyncio.run(_password_hash(test_db_env, owner_id))
    owner = asyncio.run(find_resettable_owner(test_db_env))

    async def failing_record(*_args: object, **_kwargs: object) -> None:
        raise SQLAlchemyError("parametros: " + _NEW_PASSWORD)

    monkeypatch.setattr(owner_break_glass, "record", failing_record)

    with pytest.raises(BreakGlassError) as raised:
        asyncio.run(
            reset_owner_password(test_db_env, owner, NewOwnerPassword(_NEW_PASSWORD), TEST_KEYRING)
        )

    # Ni contraseña nueva ni cambios a medias: ni hash, ni sesiones revocadas.
    assert asyncio.run(_password_hash(test_db_env, owner_id)) == before
    assert asyncio.run(_alive_session_count(test_db_env, owner_id)) == 1
    assert asyncio.run(_active_refresh_token_count(test_db_env, owner_id)) == 1
    # El mensaje del error de la base de datos (que lleva los parámetros) no se propaga.
    assert _NEW_PASSWORD not in str(raised.value)
    assert "SQLAlchemyError" in str(raised.value)
    assert asyncio.run(_break_glass_entries(test_db_env)) == []


# -- Un solo uso: se consume al tener éxito, no al intentarlo -------------------


async def _login(
    settings: Settings,
    username: str,
    password: str,
    *,
    clock: Callable[[], datetime] | None = None,
) -> LoginResult:
    """Un login real contra la base: es lo que consume un break-glass.

    `clock` desplaza el reloj **del proceso api**, no el de la base. Sirve para
    comprobar que la derivación del consumo no depende de que los dos
    coincidan.
    """
    service = LoginService(
        engine=create_app_engine(settings),
        clock=clock,
        hasher=Argon2PasswordHasher(load_password_hashing_settings()),
        access_token_ttl_seconds=900,
        refresh_token_settings=RefreshTokenSettings(
            grace_seconds=10, remembered_ttl_days=90, session_ttl_hours=24
        ),
        session_absolute_max_days_remembered=180,
    )
    try:
        return await service.attempt_login(
            LoginCredentials(
                username=username,
                password=password,
                remember_device=False,
                device_name="Test device",
                platform="unknown",
            )
        )
    finally:
        await service.aclose()


def _break_glass_through_the_cli(
    monkeypatch: pytest.MonkeyPatch, password: str = _NEW_PASSWORD
) -> int:
    _answer(monkeypatch, confirmation=_OWNER_USERNAME, passwords=[password, password])
    return cli.main(["break-glass"])


def test_a_second_run_without_an_owner_login_succeeds_at_once(
    test_db_env: Settings,
    owner_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El operador que teclea mal la contraseña (igual en los dos avisos) reintenta ya."""
    mistyped_password = "tendedero-azul-lluvia-0000"
    assert _break_glass_through_the_cli(monkeypatch, mistyped_password) == 0

    assert _break_glass_through_the_cli(monkeypatch, _NEW_PASSWORD) == 0

    final_hash = asyncio.run(_password_hash(test_db_env, owner_id))
    assert asyncio.run(_verifies(_NEW_PASSWORD, final_hash))
    assert not asyncio.run(_verifies(mistyped_password, final_hash))
    # Cada ejecución deja su rastro, consumida o no.
    assert len(asyncio.run(_break_glass_entries(test_db_env))) == 2


def test_after_the_owner_logs_in_a_further_run_is_refused_loudly_and_says_when(
    test_db_env: Settings,
    owner_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _break_glass_through_the_cli(monkeypatch) == 0
    assert isinstance(
        asyncio.run(_login(test_db_env, _OWNER_USERNAME, _NEW_PASSWORD)), LoginSuccess
    )
    hash_after_first = asyncio.run(_password_hash(test_db_env, owner_id))
    capsys.readouterr()

    # La segunda ejecución ni siquiera llega a pedir una contraseña.
    _answer(monkeypatch, confirmation=_OWNER_USERNAME, passwords=[])
    assert cli.main(["break-glass"]) == 2

    error = capsys.readouterr().err
    # No es un no-op silencioso: dice por qué y cuándo vuelve a estar disponible,
    # contado desde el inicio de sesión (no desde la ejecución del comando).
    (login_row,) = asyncio.run(
        _fetch(test_db_env, "SELECT created_at FROM session WHERE user_id = :id", {"id": owner_id})
    )
    available_at = (login_row["created_at"] + owner_break_glass.BREAK_GLASS_COOLDOWN).astimezone(
        timezone.utc
    )
    assert "ya se usó" in error
    assert f"{available_at:%Y-%m-%d %H:%M} UTC" in error
    assert asyncio.run(_password_hash(test_db_env, owner_id)) == hash_after_first
    assert len(asyncio.run(_break_glass_entries(test_db_env))) == 1


def test_the_refusal_also_holds_inside_the_transaction_not_only_at_the_prompt(
    test_db_env: Settings, owner_id: uuid.UUID
) -> None:
    """`find_resettable_owner` es cortesía; la guarda que cuenta es la de dentro."""
    owner = asyncio.run(find_resettable_owner(test_db_env))
    asyncio.run(
        reset_owner_password(test_db_env, owner, NewOwnerPassword(_NEW_PASSWORD), TEST_KEYRING)
    )
    asyncio.run(_login(test_db_env, _OWNER_USERNAME, _NEW_PASSWORD))
    hash_after_first = asyncio.run(_password_hash(test_db_env, owner_id))

    with pytest.raises(BreakGlassError, match="ya se usó"):
        asyncio.run(
            reset_owner_password(
                test_db_env, owner, NewOwnerPassword("otra-clave-distinta-5518"), TEST_KEYRING
            )
        )

    assert asyncio.run(_password_hash(test_db_env, owner_id)) == hash_after_first
    assert len(asyncio.run(_break_glass_entries(test_db_env))) == 1


def test_it_is_available_again_once_the_window_since_the_login_has_passed(
    test_db_env: Settings, owner_id: uuid.UUID
) -> None:
    """No es "una vez en la vida": el Owner puede perder el acceso dos veces.

    La ventana de 24 h se acorta a cero en lugar de envejecer filas: la auditoría
    es de solo anexado y la sesión debe seguir siendo posterior al break-glass.
    """
    owner = asyncio.run(find_resettable_owner(test_db_env))
    asyncio.run(
        reset_owner_password(test_db_env, owner, NewOwnerPassword(_NEW_PASSWORD), TEST_KEYRING)
    )
    asyncio.run(_login(test_db_env, _OWNER_USERNAME, _NEW_PASSWORD))

    second_password = "otra-clave-distinta-5518"
    asyncio.run(
        reset_owner_password(
            test_db_env,
            owner,
            NewOwnerPassword(second_password),
            TEST_KEYRING,
            cooldown=timedelta(0),
        )
    )

    assert asyncio.run(_verifies(second_password, asyncio.run(_password_hash(test_db_env, owner_id))))
    assert len(asyncio.run(_break_glass_entries(test_db_env))) == 2


def test_a_new_break_glass_is_unconsumed_even_though_an_older_login_exists(
    test_db_env: Settings, owner_id: uuid.UUID
) -> None:
    """El inicio de sesión que consumió el anterior no consume el nuevo."""
    owner = asyncio.run(find_resettable_owner(test_db_env))
    asyncio.run(
        reset_owner_password(test_db_env, owner, NewOwnerPassword(_NEW_PASSWORD), TEST_KEYRING)
    )
    asyncio.run(_login(test_db_env, _OWNER_USERNAME, _NEW_PASSWORD))
    asyncio.run(
        reset_owner_password(
            test_db_env,
            owner,
            NewOwnerPassword("otra-clave-distinta-5518"),
            TEST_KEYRING,
            cooldown=timedelta(0),
        )
    )

    third_password = "tercera-clave-distinta-7730"
    asyncio.run(
        reset_owner_password(test_db_env, owner, NewOwnerPassword(third_password), TEST_KEYRING)
    )

    assert asyncio.run(_verifies(third_password, asyncio.run(_password_hash(test_db_env, owner_id))))
    assert len(asyncio.run(_break_glass_entries(test_db_env))) == 3


# Los dos instantes que deciden el consumo los sella la base: el ancla, el
# disparador de `audit_event`; el testigo, el `INSERT` de `login.py` con
# `now()`. Mientras `created_at` lo escribia el reloj del proceso api, el
# predicado comparaba dos relojes y un desfase ordinario (NTP, un contenedor
# pausado) rompia la garantia por los dos lados. Lo encontraron los dos gates
# de M5b leyendo; ninguno lo ejecuto. Estas dos lo ejecutan, una por lado, y se
# comprobo que cada una falla al devolver `created_at` al reloj de Python.


def _api_clock_offset_by(skew: timedelta) -> Callable[[], datetime]:
    """El reloj del proceso api, desplazado. El de la base no se toca."""
    return lambda: datetime.now(timezone.utc) + skew


def test_entering_consumes_it_even_if_the_api_clock_runs_behind_the_database(
    test_db_env: Settings,
    owner_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """El lado peligroso: con el api atrasado, el tope de 24 h no se activaba.

    El login escribia un `created_at` anterior al ancla, `min(created_at ...)`
    devolvia NULL, y la ventana no se cerraba **nunca**: se podia resetear la
    contrasena del Owner en bucle sin que el tope llegara a existir.
    """
    assert _break_glass_through_the_cli(monkeypatch) == 0
    capsys.readouterr()

    assert isinstance(
        asyncio.run(
            _login(
                test_db_env,
                _OWNER_USERNAME,
                _NEW_PASSWORD,
                clock=_api_clock_offset_by(timedelta(hours=-1)),
            )
        ),
        LoginSuccess,
    )

    _answer(monkeypatch, confirmation=_OWNER_USERNAME, passwords=[])
    assert cli.main(["break-glass"]) == 2, (
        "con el api atrasado, entrar no conto como consumo y la ventana quedo abierta"
    )
    assert "ya se usó" in capsys.readouterr().err


def test_a_login_before_the_reset_does_not_consume_it_even_with_a_fast_api_clock(
    test_db_env: Settings,
    owner_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """El otro lado: con el api adelantado, el Owner quedaba fuera 24 h.

    La sesion la crea `LoginService` **antes** del reset, que es la unica forma
    de que su `created_at` lo escribiera el reloj adelantado del api y cayera
    despues del ancla. El comando revoca las sesiones pero no borra las filas
    (`_REVOKE_SESSIONS_SQL`), asi que la fila sigue ahi para ser contada. Se
    contaba como consumo y dejaba al Owner fuera un dia entero justo en la
    herramienta cuyo unico fin es volver a entrar.

    Ojo: no vale `_insert_session` para esto. Su `created_at` es `now()` de la
    base, asi que ningun reloj del api lo mueve -- la primera version de esta
    prueba lo usaba y pasaba igual con el fallo puesto.
    """
    assert isinstance(
        asyncio.run(
            _login(
                test_db_env,
                _OWNER_USERNAME,
                _OLD_PASSWORD,
                clock=_api_clock_offset_by(timedelta(hours=1)),
            )
        ),
        LoginSuccess,
    )

    assert _break_glass_through_the_cli(monkeypatch) == 0
    capsys.readouterr()

    # Nadie ha entrado con la contrasena nueva, asi que sigue sin consumir.
    _answer(monkeypatch, confirmation=_OWNER_USERNAME, passwords=[_NEW_PASSWORD] * 2)
    assert cli.main(["break-glass"]) == 0, (
        "una sesion anterior al reset se conto como consumo y cerro la ventana"
    )

def test_a_failed_owner_login_does_not_consume_it(
    test_db_env: Settings, owner_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _break_glass_through_the_cli(monkeypatch) == 0

    assert isinstance(
        asyncio.run(_login(test_db_env, _OWNER_USERNAME, "contrasena-equivocada-3318")),
        LoginFailed,
    )
    # La contraseña vieja ya no vale, y tampoco consume.
    assert isinstance(asyncio.run(_login(test_db_env, _OWNER_USERNAME, _OLD_PASSWORD)), LoginFailed)

    assert _break_glass_through_the_cli(monkeypatch, "otra-clave-distinta-5518") == 0
    assert len(asyncio.run(_break_glass_entries(test_db_env))) == 2


def test_a_login_by_a_different_user_does_not_consume_it(
    test_db_env: Settings, owner_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    other_username = f"bgother-{uuid.uuid4().hex[:8]}"
    asyncio.run(_insert_user(test_db_env, role="listener", username=other_username))
    assert _break_glass_through_the_cli(monkeypatch) == 0

    assert isinstance(asyncio.run(_login(test_db_env, other_username, _OLD_PASSWORD)), LoginSuccess)

    assert _break_glass_through_the_cli(monkeypatch, "otra-clave-distinta-5518") == 0
    assert len(asyncio.run(_break_glass_entries(test_db_env))) == 2


def test_the_final_message_advises_changing_the_password_without_echoing_it(
    test_db_env: Settings,
    owner_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _break_glass_through_the_cli(monkeypatch) == 0

    output = capsys.readouterr()
    assert "Cambie esta contraseña en cuanto el Owner haya vuelto a entrar" in output.out
    # Sin M25 es un consejo, y el mensaje no finge lo contrario.
    assert "no obliga" in output.out
    assert _NEW_PASSWORD not in output.out + output.err


def test_a_reset_for_an_owner_that_is_no_longer_the_active_one_touches_nobody(
    test_db_env: Settings, owner_id: uuid.UUID
) -> None:
    before = asyncio.run(_password_hash(test_db_env, owner_id))
    stale_owner = OwnerAccount(user_id=uuid.uuid4(), username=_OWNER_USERNAME)

    with pytest.raises(BreakGlassError, match="ha cambiado"):
        asyncio.run(
            reset_owner_password(
                test_db_env, stale_owner, NewOwnerPassword(_NEW_PASSWORD), TEST_KEYRING
            )
        )

    assert asyncio.run(_password_hash(test_db_env, owner_id)) == before
    assert asyncio.run(_break_glass_entries(test_db_env)) == []
