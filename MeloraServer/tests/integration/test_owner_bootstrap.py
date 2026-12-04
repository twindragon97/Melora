"""Bootstrap del Owner (M3 §4, §7 paso 4): los tres caminos, contra `melora_ci`.

1. No existe Owner y la configuración es válida -> se crea.
2. Ya existe un Owner activo -> las variables se ignoran y se registra.
3. No existe Owner y la configuración falta o es inválida -> el arranque falla.

Cada camino comprueba además que la contraseña del Owner no aparece en
ningún mensaje de log ni de excepción (M3, "tres cosas que es fácil que se
cuelen", punto 3).

**Aislado del `.env` real de la máquina** (fixture `_isolated_from_real_dotenv`,
autouse): los caminos 1 y 2 fijan sus propias `MELORA_OWNER_*` con
`monkeypatch.setenv` y no les afecta, pero el camino 3 depende de poder
afirmar "faltan estas variables", y `bootstrap_owner` -> `load_owner_bootstrap_config`
relee `.env` en cada llamada. Ver el docstring de
`tests/conftest.py:isolate_from_real_dotenv` para la historia completa: es
la misma fuga que rompió `tests/unit/test_owner_bootstrap_config.py` en
cuanto el owner añadió sus propias `MELORA_OWNER_*` a `MeloraServer/.env`.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.entrypoints import api_entrypoint
from melora.identity.bootstrap import (
    OWNER_ACCOUNT_EMAIL_ENV,
    OWNER_ACCOUNT_PASSWORD_ENV,
    OWNER_ACCOUNT_USERNAME_ENV,
    bootstrap_owner as _bootstrap_owner,
)
from melora.audit.tombstone import compute_subject_digest
from melora.identity.passwords import Argon2PasswordHasher, load_password_hashing_settings
from melora.platform.config import SERVER_NAME_ENV, Settings
from melora.platform.errors import ConfigurationError
from melora.platform.keyring import Keyring
from tests.conftest import isolate_from_real_dotenv

_OWNER_PASSWORD = "una-contraseña-de-owner-9"
_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})


async def bootstrap_owner(settings: Settings) -> None:
    """`bootstrap_owner` con un llavero fijo (M24a-1a: el INSERT lleva el digest)."""
    await _bootstrap_owner(settings, _KEYRING)

_OWNER_ENV_NAMES = (
    OWNER_ACCOUNT_USERNAME_ENV,
    f"{OWNER_ACCOUNT_USERNAME_ENV}_FILE",
    OWNER_ACCOUNT_EMAIL_ENV,
    f"{OWNER_ACCOUNT_EMAIL_ENV}_FILE",
    OWNER_ACCOUNT_PASSWORD_ENV,
    f"{OWNER_ACCOUNT_PASSWORD_ENV}_FILE",
)


@pytest.fixture(autouse=True)
def _isolated_from_real_dotenv(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, test_db_env: Settings
) -> None:
    """Corta la relectura de `.env` y limpia `MELORA_OWNER_*` antes de cada prueba.

    Depende de `test_db_env` a propósito: fuerza a que la resolución de
    `Settings` -- que sí necesita leer `.env` para host/puerto/usuarios de
    base de datos -- ya haya ocurrido antes de cortar el acceso al fichero
    real. Esos valores ya están en `os.environ` (los puso `test_db_env`, vía
    `load_settings()`) y no se tocan: solo se impide que `MELORA_OWNER_*`
    vuelva a leerse desde disco en cada llamada posterior a
    `bootstrap_owner`.
    """
    isolate_from_real_dotenv(monkeypatch, tmp_path)
    for name in _OWNER_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    # A6 valida la contraseña del Owner contra el nombre de instancia
    # configurado (`MELORA_SERVER_NAME`): sin este `delenv`, un valor real
    # ya presente en el proceso (por ejemplo, inyectado por una prueba
    # anterior desde el `.env` real antes de que esta fixture cortara su
    # relectura) contaminaría estas pruebas de forma no determinista.
    monkeypatch.delenv(SERVER_NAME_ENV, raising=False)


async def _truncate_identity_tables(settings: Settings) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                # `refresh_token` (M4 §2.2) referencia `session` con una FK sin
                # `ON DELETE CASCADE` hacia este `TRUNCATE`: Postgres exige que
                # toda tabla dependiente se trunque en la misma sentencia (o
                # `CASCADE`, que aquí truncaría más de lo que esta prueba
                # controla). Se lista explícitamente en vez de usar `CASCADE`
                # para que una tabla nueva con FK hacia `session` en el futuro
                # vuelva a romper esta prueba en vez de vaciarse en silencio.
                # `audit_event` (0007) referencia `app_user` con `ON DELETE
                # RESTRICT`: por la misma regla debe ir en la sentencia. El
                # propietario puede truncarla; `TRUNCATE` no dispara los
                # disparadores de fila.
                #
                # `match_resolution` (0011) se añadió aquí el 2026-10-03, y lo
                # hizo **rompiendo esta prueba**, que es justo lo que el párrafo
                # de arriba quería que pasara: referencia `app_user` por
                # `requested_by_user_id`, y con `CASCADE` se habría vaciado sin
                # que nadie se enterara.
                #
                # `recent_search` (0019, M7) volvió a romperla el 2026-10-14, y
                # por lo mismo: referencia `app_user` por `user_id`.
                await connection.execute(
                    text(
                        "TRUNCATE catalog_merge_moved_row, catalog_merge, catalog_duplicate_dismissal, lastfm_loved_item,lastfm_loved_sync, mix_item, mix, mix_generation_state, recommendation_item, recommendation_set, playlist_item, playlist_import, personalization_signal, lastfm_signal_sync, personalization_readiness, personalization_settings, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
                        "user_permission_grant, refresh_token, session, recent_search, user_scheduler_state, "
                        "audit_event, match_candidate, match_resolution, track_recording, user_download_version, user_avatar, invitation, credential_reset, app_user"
                    )
                )
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def _clean_identity_tables(test_db_env: Settings):
    await apply_migrations()
    await _truncate_identity_tables(test_db_env)
    yield
    await _truncate_identity_tables(test_db_env)


async def _fetch_owners(settings: Settings) -> list[dict[str, object]]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT id, username, email, password_hash, role, status, "
                    "subject_digest, digest_key_version "
                    "FROM app_user WHERE role = 'owner'"
                )
            )
            return [dict(row._mapping) for row in result]
    finally:
        await engine.dispose()


async def _insert_owner(
    settings: Settings, *, username: str, password_hash: str, status: str = "active"
) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    now = datetime.now(timezone.utc)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    text(
                        "INSERT INTO app_user (id, username, email, display_name, "
                        "password_hash, role, status, created_at, updated_at, "
                        "subject_digest, digest_key_version) "
                        "VALUES (:id, :username, :email, :display_name, :password_hash, "
                        "'owner', :status, :now, :now, :digest, 1)"
                    ),
                    {
                        "id": (user_id := uuid.uuid4()),
                        "digest": compute_subject_digest(_KEYRING, user_id),
                        "username": username,
                        "email": f"{username}@example.test",
                        "display_name": username,
                        "password_hash": password_hash,
                        "status": status,
                        "now": now,
                    },
                )
    finally:
        await engine.dispose()


async def _insert_active_owner(settings: Settings, *, username: str, password_hash: str) -> None:
    await _insert_owner(settings, username=username, password_hash=password_hash, status="active")


def _set_valid_owner_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(OWNER_ACCOUNT_USERNAME_ENV, "test_user")
    monkeypatch.setenv(OWNER_ACCOUNT_EMAIL_ENV, "owner@example.test")
    monkeypatch.setenv(OWNER_ACCOUNT_PASSWORD_ENV, _OWNER_PASSWORD)


async def test_camino_1_crea_el_owner_cuando_no_existe(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _set_valid_owner_env(monkeypatch)

    with caplog.at_level(logging.INFO):
        await bootstrap_owner(test_db_env)

    owners = await _fetch_owners(test_db_env)
    assert len(owners) == 1
    assert owners[0]["username"] == "test_user"
    assert owners[0]["status"] == "active"
    assert bytes(owners[0]["subject_digest"]) == compute_subject_digest(_KEYRING, owners[0]["id"])
    assert owners[0]["digest_key_version"] == _KEYRING.active_version

    hasher = Argon2PasswordHasher(load_password_hashing_settings())
    assert await hasher.verify(_OWNER_PASSWORD, owners[0]["password_hash"]) is True

    assert "users.bootstrap.owner_created" in caplog.text
    assert _OWNER_PASSWORD not in caplog.text


async def test_el_bootstrap_escribe_una_entrada_users_create_sin_valores_personales(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_valid_owner_env(monkeypatch)

    await bootstrap_owner(test_db_env)
    # Un segundo arranque con el Owner ya creado no escribe nada.
    await bootstrap_owner(test_db_env)

    owner_id = (await _fetch_owners(test_db_env))[0]["id"]
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            rows = (
                await connection.execute(
                    text("SELECT * FROM audit_event WHERE action = 'users.create'")
                )
            ).mappings().all()
            started = await connection.scalar(
                text("SELECT count(*) FROM audit_event WHERE action = 'audit.started'")
            )
    finally:
        await engine.dispose()

    assert len(rows) == 1
    row = rows[0]
    assert row["outcome"] == "succeeded"
    assert row["actor_kind"] == "system"
    assert row["actor_user_id"] is None
    assert row["target_user_id"] == owner_id
    assert row["target_role_at_time"] == "owner"
    assert row["change_summary"] == {"origin": "bootstrap"}
    assert started == 1
    assert "owner@example.test" not in str(dict(row))
    assert _OWNER_PASSWORD not in str(dict(row))


async def test_camino_2_ignora_las_variables_cuando_ya_hay_un_owner_activo(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    existing_password_hash = "$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo"
    await _insert_active_owner(
        test_db_env, username="existing_owner", password_hash=existing_password_hash
    )
    _set_valid_owner_env(monkeypatch)  # variables distintas del owner ya existente

    with caplog.at_level(logging.INFO):
        await bootstrap_owner(test_db_env)

    owners = await _fetch_owners(test_db_env)
    assert len(owners) == 1
    assert owners[0]["username"] == "existing_owner"
    assert owners[0]["password_hash"] == existing_password_hash

    assert "se ignoran" in caplog.text
    assert OWNER_ACCOUNT_USERNAME_ENV in caplog.text
    assert _OWNER_PASSWORD not in caplog.text


async def test_camino_2b_ignora_las_variables_cuando_ya_hay_un_owner_desactivado(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Revisión de código y auditoría de seguridad de M3, A2.

    Un Owner `disabled` sigue siendo "el" Owner: el bootstrap no debe crear
    un segundo. Antes de la corrección, `_active_owner_id` filtraba por
    `status = 'active'` y este camino creaba un segundo Owner activo (o, si
    el username coincidía, reventaba el arranque contra
    `ux_app_user_username`).
    """
    existing_password_hash = "$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo"
    await _insert_owner(
        test_db_env,
        username="disabled_owner",
        password_hash=existing_password_hash,
        status="disabled",
    )
    _set_valid_owner_env(monkeypatch)  # variables distintas del owner ya existente

    with caplog.at_level(logging.INFO):
        await bootstrap_owner(test_db_env)

    owners = await _fetch_owners(test_db_env)
    assert len(owners) == 1
    assert owners[0]["username"] == "disabled_owner"
    assert owners[0]["status"] == "disabled"
    assert owners[0]["password_hash"] == existing_password_hash

    assert "se ignoran" in caplog.text
    assert OWNER_ACCOUNT_USERNAME_ENV in caplog.text
    assert _OWNER_PASSWORD not in caplog.text


async def test_camino_3_el_arranque_falla_si_no_hay_owner_y_faltan_variables(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (OWNER_ACCOUNT_USERNAME_ENV, OWNER_ACCOUNT_EMAIL_ENV, OWNER_ACCOUNT_PASSWORD_ENV):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(ConfigurationError) as excinfo:
        await bootstrap_owner(test_db_env)

    assert OWNER_ACCOUNT_USERNAME_ENV in str(excinfo.value)
    owners = await _fetch_owners(test_db_env)
    assert owners == []


async def test_camino_3_el_arranque_falla_si_la_contraseña_configurada_es_debil(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_valid_owner_env(monkeypatch)
    monkeypatch.setenv(OWNER_ACCOUNT_PASSWORD_ENV, "corta")

    with pytest.raises(ConfigurationError) as excinfo:
        await bootstrap_owner(test_db_env)

    assert "corta" not in str(excinfo.value)
    owners = await _fetch_owners(test_db_env)
    assert owners == []


def test_run_no_abre_el_puerto_si_el_bootstrap_falla(
    test_db_env: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Prueba de cableado: `run()` trata la configuración inválida del bootstrap
    igual que una base de datos inalcanzable, sin llegar a lanzar Uvicorn.

    Síncrona a propósito: `run()` llama a `asyncio.run(...)` internamente, que
    no admite invocarse desde dentro de un bucle de eventos ya activo (el que
    `pytest-asyncio` abriría para una prueba `async def`).
    """
    # La comprobación de almacenamiento no debe ser lo que haga fallar a `run`.
    monkeypatch.setattr(api_entrypoint, "DEFAULT_MEDIA_ROOT", tmp_path)
    # El estado del diario de la base compartida haría fallar la preparación antes del bootstrap
    # del Owner, que es lo que esta prueba quiere alcanzar.
    for journal_step in ("verify_security_journal", "_require_open_restore_gate", "initialize_security_journal"):
        monkeypatch.setattr(api_entrypoint, journal_step, AsyncMock())
    for name in (OWNER_ACCOUNT_USERNAME_ENV, OWNER_ACCOUNT_EMAIL_ENV, OWNER_ACCOUNT_PASSWORD_ENV):
        monkeypatch.delenv(name, raising=False)

    def _uvicorn_run_must_not_be_called(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Uvicorn no debe arrancar si el bootstrap del Owner falló")

    monkeypatch.setattr(
        api_entrypoint.ShutdownAwareServer, "run", _uvicorn_run_must_not_be_called
    )

    with caplog.at_level(logging.ERROR, logger=api_entrypoint.logger.name):
        exit_code = api_entrypoint.run(test_db_env)

    assert exit_code != 0
    assert "No se pudo completar el arranque" in caplog.text
    # El prefijo lo comparte cualquier `ConfigurationError` de `run()`: lo que prueba que
    # falló el bootstrap del Owner es que el mensaje nombra la variable que falta.
    assert OWNER_ACCOUNT_USERNAME_ENV in caplog.text
    owners = asyncio.run(_fetch_owners(test_db_env))
    assert owners == []
