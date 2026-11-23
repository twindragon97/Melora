"""Migración `0007_audit` contra PostgreSQL real (M5b paso 2).

Es un control de seguridad, así que se prueba atacándolo, no leyéndolo: cada
prueba intenta una modificación concreta y comprueba que la base de datos la
rechaza con el código de error que corresponde (disparador `23000`, `CHECK`
`23514`, clave foránea `23503`, privilegio `42501`). Lo que un motor falso no
puede fingir: los disparadores, los `GRANT` por columna y el propietario de
las tablas. Mismo estilo que `test_catalog_schema.py`.

`melora_owner` no está exento de los disparadores (solo puede desactivarlos),
así que los ataques al contenido de un `UPDATE` se lanzan como `melora_owner`
cuando `melora_app` ni siquiera tiene privilegio de columna para intentarlos.
"""

from __future__ import annotations

import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

import importlib

from melora.data.migrate import apply_migrations

#: `0007_audit` no es un identificador valido de Python (empieza por digito),
#: asi que se carga por nombre. Merece la pena: es la fuente de los valores de
#: retencion, y duplicarlos es lo que dejo ciega una prueba.
_audit_migration = importlib.import_module(
    "melora.migrations.versions.0007_audit"
)
from melora.platform.config import Settings

_INSUFFICIENT_PRIVILEGE = "42501"
_CHECK_VIOLATION = "23514"
_UNIQUE_VIOLATION = "23505"
_FOREIGN_KEY_VIOLATION = "23503"
# `integrity_constraint_violation`: el código con el que los disparadores
# rechazan.
_TRIGGER_REJECTION = "23000"

# Se importan **de la migracion**, que es quien los fija, en vez de repetir el
# numero aqui. Repetirlo fue lo que dejo ciega
# `test_retencion_inicial_es_730_dias`: el fixture escribia la copia de la
# prueba y la prueba la leia de vuelta, sin que la migracion entrara nunca.
_MIGRATION_SEEDED_RETENTION_DAYS = _audit_migration._DEFAULT_RETENTION_DAYS
_DEFAULT_RETENTION_DAYS = _MIGRATION_SEEDED_RETENTION_DAYS
_MINIMUM_RETENTION_DAYS = _audit_migration._MINIMUM_RETENTION_DAYS

_CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

_INSERT_USER_SQL = (
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at, "
    "subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, 'Audit Test', "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
    "'listener', 'active', now(), now(), "
    "sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)"
)

_INSERT_EVENT_SQL = (
    "INSERT INTO audit_event ("
    "id, occurred_at, action, outcome, resource_type, resource_id, "
    "actor_kind, actor_user_id, actor_display_name, actor_session_id, "
    "actor_role_at_time, actor_pseudonym, "
    "target_user_id, target_display_name, target_role_at_time, target_pseudonym, "
    "change_summary, reason, reason_redacted, retention_days_at_insert"
    ") VALUES ("
    ":id, :occurred_at, :action, :outcome, :resource_type, :resource_id, "
    ":actor_kind, :actor_user_id, :actor_display_name, :actor_session_id, "
    ":actor_role_at_time, :actor_pseudonym, "
    ":target_user_id, :target_display_name, :target_role_at_time, :target_pseudonym, "
    "CAST(:change_summary AS jsonb), :reason, :reason_redacted, :retention_days_at_insert"
    ")"
)

_INSERT_TOMBSTONE_SQL = (
    "INSERT INTO user_tombstone (id, subject_digest, digest_key_version, pseudonym, deleted_at) "
    "VALUES (:id, :subject_digest, 1, :pseudonym, now())"
)


def _new_pseudonym() -> str:
    suffix = "".join(secrets.choice(_CROCKFORD_ALPHABET) for _ in range(26))
    return f"deleted-user:{suffix}"


def _days_ago(days: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


def _event_params(**overrides: Any) -> dict[str, Any]:
    params: dict[str, Any] = {
        "id": uuid.uuid4(),
        "occurred_at": datetime.now(timezone.utc),
        "action": "users.delete",
        "outcome": "succeeded",
        "resource_type": None,
        "resource_id": None,
        "actor_kind": "user",
        "actor_user_id": None,
        "actor_display_name": None,
        "actor_session_id": None,
        "actor_role_at_time": "admin",
        "actor_pseudonym": None,
        "target_user_id": None,
        "target_display_name": None,
        "target_role_at_time": None,
        "target_pseudonym": None,
        "change_summary": json.dumps({"field": "role", "from": "listener", "to": "admin"}),
        "reason": None,
        "reason_redacted": False,
        "retention_days_at_insert": _DEFAULT_RETENTION_DAYS,
    }
    params.update(overrides)
    return params


# Quien ejecuta la transicion de 13.3 en produccion es **el propietario**
# (`identity/user_deletion.py`), no la aplicacion. La migracion `0009` le
# quito a `melora_app` el `UPDATE` sobre `audit_event` y el `INSERT` sobre
# `user_tombstone`, porque con ellos una aplicacion comprometida podia
# fabricarse un tombstone y aplicar su seudonimo a las filas de un usuario
# **vivo**, borrandole la atribucion. Se confirmo ejecutando, no leyendo
# (`scripts/attack_audit_triggers.py`).
#
# Las pruebas que afirman que la aplicacion **no puede** algo siguen usando
# su rol: eso es justo lo que afirman.
def _pseudonymizer(settings: Settings) -> str:
    """El rol que puede anonimizar: el propietario del esquema."""
    return settings.owner_database_url


async def _execute(url: str, sql: str, params: dict[str, Any] | None = None) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(text(sql), params or {})
    finally:
        await engine.dispose()


async def _fetch_one(url: str, sql: str, params: dict[str, Any] | None = None):
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                return (await connection.execute(text(sql), params or {})).mappings().one()
    finally:
        await engine.dispose()


async def _scalar(url: str, sql: str, params: dict[str, Any] | None = None) -> Any:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                return await connection.scalar(text(sql), params or {})
    finally:
        await engine.dispose()


async def _sqlstate(url: str, sql: str, params: dict[str, Any] | None = None) -> str:
    """Ejecuta una sentencia que se espera rechazada y devuelve su SQLSTATE.

    Falla si la sentencia **prospera**: un ataque que funciona es el hallazgo
    que estas pruebas existen para impedir.
    """
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            with pytest.raises(DBAPIError) as excinfo:
                async with connection.begin():
                    await connection.execute(text(sql), params or {})
        return excinfo.value.orig.sqlstate
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
async def _clean_audit_state(test_db_env: Settings):
    await apply_migrations()
    await _reset(test_db_env)
    yield
    await _reset(test_db_env)


async def _reset(settings: Settings) -> None:
    # `TRUNCATE` no dispara disparadores de fila: es como el propietario vacía
    # la tabla entre pruebas. Los usuarios de estas pruebas se borran después,
    # cuando ya ninguna fila de auditoría los referencia.
    await _execute(settings.owner_database_url, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    await _execute(settings.owner_database_url, "DELETE FROM app_user WHERE username LIKE 'audit-test-%'")
    await _execute(
        settings.owner_database_url,
        "UPDATE audit_retention_setting SET retention_days = :days",
        {"days": _DEFAULT_RETENTION_DAYS},
    )


async def _create_user(settings: Settings) -> uuid.UUID:
    user_id = uuid.uuid4()
    await _execute(
        settings.owner_database_url,
        _INSERT_USER_SQL,
        {"id": user_id, "username": f"audit-test-{user_id.hex}", "email": f"{user_id.hex}@test.invalid"},
    )
    return user_id


# Una entrada **vieja** solo la puede crear el propietario del esquema.
#
# El disparador `trg_audit_event_stamp_on_insert` pone `occurred_at` y
# `retention_days_at_insert` desde el servidor e ignora lo que mande quien
# escribe: sin eso, un escritor comprometido antedataba una entrada con la
# retencion minima y la borraba despues legitimamente. El propietario queda
# exento porque ADR-0006 13.6 lo deja fuera del modelo de amenaza -- ya puede
# desactivar el disparador --, y es quien prepara las filas de estas pruebas.
async def _create_event(url: str, **overrides: Any) -> uuid.UUID:
    params = _event_params(**overrides)
    await _execute(url, _INSERT_EVENT_SQL, params)
    return params["id"]


async def _create_tombstone(settings: Settings) -> str:
    pseudonym = _new_pseudonym()
    await _execute(
        _pseudonymizer(settings),
        _INSERT_TOMBSTONE_SQL,
        {"id": uuid.uuid4(), "subject_digest": secrets.token_bytes(32), "pseudonym": pseudonym},
    )
    return pseudonym


async def _event_row(settings: Settings, event_id: uuid.UUID):
    return await _fetch_one(
        settings.owner_database_url, "SELECT * FROM audit_event WHERE id = :id", {"id": event_id}
    )


async def _create_full_event(settings: Settings) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Una fila con actor y objetivo reales, y `reason`. Devuelve (evento, actor, objetivo)."""
    actor_id = await _create_user(settings)
    target_id = await _create_user(settings)
    event_id = await _create_event(
        settings.app_database_url,
        actor_user_id=actor_id,
        actor_display_name="Admin",
        actor_session_id=uuid.uuid4(),
        target_user_id=target_id,
        target_display_name="Victima",
        target_role_at_time="listener",
        reason="motivo con datos personales",
    )
    return event_id, actor_id, target_id


# --- Esquema -----------------------------------------------------------------


async def test_user_tombstone_tiene_exactamente_los_cinco_campos_de_13_2(
    test_db_env: Settings,
) -> None:
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'user_tombstone'"
                )
            )
            columns = {row[0] for row in result}
    finally:
        await engine.dispose()

    assert columns == {"id", "subject_digest", "digest_key_version", "pseudonym", "deleted_at"}


async def test_el_diario_de_tombstones_no_existe_y_credential_state_llega_con_la_0087(
    test_db_env: Settings,
) -> None:
    """D-104: M5b dejo fuera ambos por no tener escritor. Las tablas siguen sin existir; la columna la anade la
    0087 (M25 P6), con valor por omision `ok` para no forzar a nadie."""
    url = test_db_env.owner_database_url
    for table in ("tombstone_journal_entry", "deletion_generation"):
        assert await _scalar(url, "SELECT to_regclass(:name) IS NULL", {"name": f"public.{table}"})
    default = await _scalar(
        url,
        "SELECT column_default FROM information_schema.columns "
        "WHERE table_name = 'app_user' AND column_name = 'credential_state'",
    )
    assert default == "'ok'::text"


async def test_retencion_inicial_es_730_dias(test_db_env: Settings) -> None:
    """D-103: una instancia nueva empieza en 730 dias.

    **Esta prueba estaba ciega**, y su propio docstring lo decia sin darse
    cuenta: "`_reset` la deja en el valor inicial, que es el que fija la
    migracion" da por supuesto justo lo que habia que comprobar. El fixture
    `_reset` escribe `_DEFAULT_RETENTION_DAYS` antes de cada prueba, y esta leia
    ese valor y lo comparaba con la misma constante: `730 == 730` despues de
    haber escrito 730. Con una migracion que sembrara 365 pasaba igual.

    Ahora el valor sembrado se lee **de la migracion**, que es quien lo fija, y
    se compara con el numero que dice D-103 escrito aqui a mano. Si alguien
    cambia la migracion, esto falla; si cambia el fixture, tambien, porque toma
    su constante de la misma fuente.
    """
    assert _MIGRATION_SEEDED_RETENTION_DAYS == 730, (
        "D-103 fija 730 dias para una instancia nueva; la migracion `0007` siembra "
        f"{_MIGRATION_SEEDED_RETENTION_DAYS}"
    )
    # Y que la tabla tenga exactamente una fila: el ajuste es global (una fila
    # con `CHECK (id = 1)`), no uno por cualquier cosa.
    assert (
        await _scalar(test_db_env.owner_database_url, "SELECT count(*) FROM audit_retention_setting")
        == 1
    )


# --- Restricciones de fila ---------------------------------------------------


@pytest.mark.parametrize("side", ["actor", "target"])
async def test_check_rechaza_identidad_y_seudonimo_a_la_vez(
    test_db_env: Settings, side: str
) -> None:
    """§13.1 regla 5."""
    user_id = await _create_user(test_db_env)
    sqlstate = await _sqlstate(
        test_db_env.owner_database_url,
        _INSERT_EVENT_SQL,
        _event_params(**{f"{side}_user_id": user_id, f"{side}_pseudonym": _new_pseudonym()}),
    )
    assert sqlstate == _CHECK_VIOLATION


@pytest.mark.parametrize(
    "overrides",
    [
        {"outcome": "maybe"},
        {"actor_kind": "robot"},
        {"actor_role_at_time": "superuser"},
        {"target_role_at_time": "superuser"},
        {"reason": "x" * 501},
        {"reason": "algo", "reason_redacted": True},
        {"retention_days_at_insert": _MINIMUM_RETENTION_DAYS - 1},
        {"change_summary": json.dumps(["no", "un", "objeto"])},
        {"resource_id": "abc", "resource_type": None},
    ],
)
async def test_check_rechaza_valores_fuera_de_las_reglas_de_contenido(
    test_db_env: Settings, overrides: dict[str, Any]
) -> None:
    sqlstate = await _sqlstate(
        test_db_env.owner_database_url, _INSERT_EVENT_SQL, _event_params(**overrides)
    )
    assert sqlstate == _CHECK_VIOLATION


async def test_la_retencion_no_puede_bajar_del_minimo_duro(test_db_env: Settings) -> None:
    """D-103: 180 días, aplicado por la base de datos y no solo por el servidor."""
    sqlstate = await _sqlstate(
        test_db_env.app_database_url,
        "UPDATE audit_retention_setting SET retention_days = :days",
        {"days": _MINIMUM_RETENTION_DAYS - 1},
    )
    assert sqlstate == _CHECK_VIOLATION


async def test_tombstone_rechaza_digest_y_seudonimo_repetidos_o_mal_formados(
    test_db_env: Settings,
) -> None:
    digest = secrets.token_bytes(32)
    pseudonym = _new_pseudonym()
    await _execute(
        _pseudonymizer(test_db_env),
        _INSERT_TOMBSTONE_SQL,
        {"id": uuid.uuid4(), "subject_digest": digest, "pseudonym": pseudonym},
    )

    same_digest = await _sqlstate(
        _pseudonymizer(test_db_env),
        _INSERT_TOMBSTONE_SQL,
        {"id": uuid.uuid4(), "subject_digest": digest, "pseudonym": _new_pseudonym()},
    )
    same_pseudonym = await _sqlstate(
        _pseudonymizer(test_db_env),
        _INSERT_TOMBSTONE_SQL,
        {"id": uuid.uuid4(), "subject_digest": secrets.token_bytes(32), "pseudonym": pseudonym},
    )
    malformed_pseudonym = await _sqlstate(
        _pseudonymizer(test_db_env),
        _INSERT_TOMBSTONE_SQL,
        {
            "id": uuid.uuid4(),
            "subject_digest": secrets.token_bytes(32),
            "pseudonym": "deleted-user:" + str(uuid.uuid4()),
        },
    )
    short_digest = await _sqlstate(
        _pseudonymizer(test_db_env),
        _INSERT_TOMBSTONE_SQL,
        {"id": uuid.uuid4(), "subject_digest": b"corto", "pseudonym": _new_pseudonym()},
    )

    assert same_digest == _UNIQUE_VIOLATION
    assert same_pseudonym == _UNIQUE_VIOLATION
    assert malformed_pseudonym == _CHECK_VIOLATION
    assert short_digest == _CHECK_VIOLATION


# --- ON DELETE RESTRICT ------------------------------------------------------


@pytest.mark.parametrize("side", ["actor", "target"])
async def test_borrar_un_usuario_con_auditoria_sin_seudonimizar_falla(
    test_db_env: Settings, side: str
) -> None:
    """§13.3: si `pseudonymize_audit` no ha corrido, el borrado falla."""
    user_id = await _create_user(test_db_env)
    event_id = await _create_event(test_db_env.app_database_url, **{f"{side}_user_id": user_id}
    )

    sqlstate = await _sqlstate(
        test_db_env.app_database_url, "DELETE FROM app_user WHERE id = :id", {"id": user_id}
    )

    assert sqlstate == _FOREIGN_KEY_VIOLATION
    still_there = await _scalar(
        test_db_env.owner_database_url,
        "SELECT (SELECT count(*) FROM app_user WHERE id = :user_id) "
        "+ (SELECT count(*) FROM audit_event WHERE id = :event_id)",
        {"user_id": user_id, "event_id": event_id},
    )
    assert still_there == 2


async def test_borrar_el_usuario_tras_seudonimizar_funciona_y_conserva_la_fila(
    test_db_env: Settings,
) -> None:
    event_id, actor_id, target_id = await _create_full_event(test_db_env)
    pseudonym = await _create_tombstone(test_db_env)
    await _execute(
        _pseudonymizer(test_db_env),
        "UPDATE audit_event SET actor_user_id = NULL, actor_display_name = NULL, "
        "actor_session_id = NULL, actor_pseudonym = :p, target_user_id = NULL, "
        "target_display_name = NULL, target_pseudonym = :p, reason = NULL, "
        "reason_redacted = true WHERE id = :id",
        {"p": pseudonym, "id": event_id},
    )

    for user_id in (actor_id, target_id):
        await _execute(
            test_db_env.app_database_url, "DELETE FROM app_user WHERE id = :id", {"id": user_id}
        )

    row = await _event_row(test_db_env, event_id)
    assert row["actor_pseudonym"] == pseudonym


# --- UPDATE: solo la transición de §13.3 -------------------------------------


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("id", uuid.uuid4()),
        ("occurred_at", datetime(2000, 1, 1, tzinfo=timezone.utc)),
        ("action", "users.create"),
        ("outcome", "failed"),
        ("resource_type", "job"),
        ("resource_id", "1234"),
        ("actor_kind", "system"),
        ("actor_role_at_time", "owner"),
        ("target_role_at_time", "admin"),
        ("retention_days_at_insert", _MINIMUM_RETENTION_DAYS),
    ],
)
async def test_un_update_de_un_campo_inmutable_lo_rechaza_el_disparador(
    test_db_env: Settings, column: str, value: Any
) -> None:
    """Como `melora_owner`: el propietario no está exento de los disparadores, y
    `melora_app` ni siquiera tiene privilegio de columna sobre estos campos.
    """
    event_id = await _create_event(test_db_env.app_database_url, target_role_at_time="listener")

    sqlstate = await _sqlstate(
        test_db_env.owner_database_url,
        f"UPDATE audit_event SET {column} = :value WHERE id = :id",
        {"value": value, "id": event_id},
    )

    assert sqlstate == _TRIGGER_REJECTION


async def test_un_update_de_change_summary_lo_rechaza_el_disparador(test_db_env: Settings) -> None:
    event_id = await _create_event(test_db_env.app_database_url)

    sqlstate = await _sqlstate(
        test_db_env.owner_database_url,
        "UPDATE audit_event SET change_summary = CAST(:summary AS jsonb) WHERE id = :id",
        {"summary": json.dumps({"field": "nada"}), "id": event_id},
    )

    assert sqlstate == _TRIGGER_REJECTION


@pytest.mark.parametrize(
    "column", ["action", "outcome", "occurred_at", "change_summary", "retention_days_at_insert"]
)
async def test_melora_app_no_tiene_privilegio_para_actualizar_campos_inmutables(
    test_db_env: Settings, column: str
) -> None:
    """Primera línea: el privilegio de columna. El disparador es la segunda."""
    event_id = await _create_event(test_db_env.app_database_url)
    values = {
        "action": "'users.create'",
        "outcome": "'failed'",
        "occurred_at": "now()",
        "change_summary": "'{}'::jsonb",
        "retention_days_at_insert": "180",
    }

    sqlstate = await _sqlstate(
        test_db_env.app_database_url,
        f"UPDATE audit_event SET {column} = {values[column]} WHERE id = :id",
        {"id": event_id},
    )

    assert sqlstate == _INSUFFICIENT_PRIVILEGE


async def test_la_transicion_de_13_3_se_acepta(test_db_env: Settings) -> None:
    event_id, _, _ = await _create_full_event(test_db_env)
    pseudonym = await _create_tombstone(test_db_env)
    before = await _event_row(test_db_env, event_id)

    await _execute(
        _pseudonymizer(test_db_env),
        "UPDATE audit_event SET actor_user_id = NULL, actor_display_name = NULL, "
        "actor_session_id = NULL, actor_pseudonym = :p, target_user_id = NULL, "
        "target_display_name = NULL, target_pseudonym = :p, reason = NULL, "
        "reason_redacted = true WHERE id = :id",
        {"p": pseudonym, "id": event_id},
    )

    after = await _event_row(test_db_env, event_id)
    assert after["actor_user_id"] is None
    assert after["actor_display_name"] is None
    assert after["actor_session_id"] is None
    assert after["actor_pseudonym"] == pseudonym
    assert after["target_user_id"] is None
    assert after["target_display_name"] is None
    assert after["target_pseudonym"] == pseudonym
    assert after["reason"] is None
    assert after["reason_redacted"] is True
    for kept in (
        "id", "occurred_at", "action", "outcome", "resource_type", "resource_id",
        "actor_role_at_time", "target_role_at_time", "change_summary",
        "retention_days_at_insert",
    ):
        assert after[kept] == before[kept], kept


async def test_seudonimizar_solo_al_actor_conserva_reason(test_db_env: Settings) -> None:
    """§13.3 paso 2: `reason` de una acción administrativa se conserva."""
    actor_id = await _create_user(test_db_env)
    event_id = await _create_event(test_db_env.app_database_url,
        actor_user_id=actor_id,
        actor_display_name="Admin",
        reason="justificacion administrativa",
    )
    pseudonym = await _create_tombstone(test_db_env)

    await _execute(
        _pseudonymizer(test_db_env),
        "UPDATE audit_event SET actor_user_id = NULL, actor_display_name = NULL, "
        "actor_session_id = NULL, actor_pseudonym = :p WHERE id = :id",
        {"p": pseudonym, "id": event_id},
    )

    after = await _event_row(test_db_env, event_id)
    assert after["reason"] == "justificacion administrativa"
    assert after["reason_redacted"] is False


async def test_reaplicar_la_transicion_sobre_una_fila_ya_seudonimizada_no_cambia_nada(
    test_db_env: Settings,
) -> None:
    """§13.3, idempotencia: la segunda aplicación no encuentra filas por
    `user_id`; si alguien fuerza igualmente el `UPDATE` con los mismos valores
    no hay cambio que rechazar.
    """
    event_id, _, _ = await _create_full_event(test_db_env)
    pseudonym = await _create_tombstone(test_db_env)
    statement = (
        "UPDATE audit_event SET actor_user_id = NULL, actor_display_name = NULL, "
        "actor_session_id = NULL, actor_pseudonym = :p, target_user_id = NULL, "
        "target_display_name = NULL, target_pseudonym = :p, reason = NULL, "
        "reason_redacted = true WHERE id = :id"
    )
    await _execute(_pseudonymizer(test_db_env), statement, {"p": pseudonym, "id": event_id})
    first = await _event_row(test_db_env, event_id)

    await _execute(_pseudonymizer(test_db_env), statement, {"p": pseudonym, "id": event_id})

    assert dict(await _event_row(test_db_env, event_id)) == dict(first)


@pytest.mark.parametrize("side", ["actor", "target"])
async def test_la_inversa_poner_identidad_en_una_fila_seudonimizada_se_rechaza(
    test_db_env: Settings, side: str
) -> None:
    event_id, actor_id, target_id = await _create_full_event(test_db_env)
    pseudonym = await _create_tombstone(test_db_env)
    await _execute(
        _pseudonymizer(test_db_env),
        "UPDATE audit_event SET actor_user_id = NULL, actor_display_name = NULL, "
        "actor_session_id = NULL, actor_pseudonym = :p, target_user_id = NULL, "
        "target_display_name = NULL, target_pseudonym = :p, reason = NULL, "
        "reason_redacted = true WHERE id = :id",
        {"p": pseudonym, "id": event_id},
    )
    user_id = actor_id if side == "actor" else target_id

    # Con el seudónimo conservado la fila violaría el CHECK; el atacante lo
    # quita a la vez, que es el caso que solo el disparador puede parar.
    sqlstate = await _sqlstate(
        _pseudonymizer(test_db_env),
        f"UPDATE audit_event SET {side}_user_id = :user_id, {side}_pseudonym = NULL "
        "WHERE id = :id",
        {"user_id": user_id, "id": event_id},
    )

    assert sqlstate == _TRIGGER_REJECTION
    row = await _event_row(test_db_env, event_id)
    assert row[f"{side}_user_id"] is None
    assert row[f"{side}_pseudonym"] == pseudonym


async def test_no_se_puede_cambiar_un_seudonimo_por_otro(test_db_env: Settings) -> None:
    event_id, _, _ = await _create_full_event(test_db_env)
    first_pseudonym = await _create_tombstone(test_db_env)
    other_pseudonym = await _create_tombstone(test_db_env)
    await _execute(
        _pseudonymizer(test_db_env),
        "UPDATE audit_event SET actor_user_id = NULL, actor_display_name = NULL, "
        "actor_session_id = NULL, actor_pseudonym = :p WHERE id = :id",
        {"p": first_pseudonym, "id": event_id},
    )

    sqlstate = await _sqlstate(
        _pseudonymizer(test_db_env),
        "UPDATE audit_event SET actor_pseudonym = :p WHERE id = :id",
        {"p": other_pseudonym, "id": event_id},
    )

    assert sqlstate == _TRIGGER_REJECTION


async def test_no_se_puede_seudonimizar_con_un_seudonimo_que_no_es_de_ningun_tombstone(
    test_db_env: Settings,
) -> None:
    """Sin esto, la transición serviría para borrar la atribución de un Admin
    activo escribiendo un seudónimo inventado.
    """
    event_id, _, _ = await _create_full_event(test_db_env)

    sqlstate = await _sqlstate(
        _pseudonymizer(test_db_env),
        "UPDATE audit_event SET actor_user_id = NULL, actor_display_name = NULL, "
        "actor_session_id = NULL, actor_pseudonym = :p WHERE id = :id",
        {"p": _new_pseudonym(), "id": event_id},
    )

    assert sqlstate == _TRIGGER_REJECTION


@pytest.mark.parametrize(
    "assignment",
    [
        # Identidad que sigue viva mientras se pone el seudónimo (viola el CHECK
        # de fila, no llega al disparador; se incluye para fijar que sigue
        # siendo un rechazo).
        "actor_display_name = 'Admin', actor_user_id = NULL, actor_session_id = NULL",
        # Seudónimo sin anular `actor_display_name`.
        "actor_user_id = NULL, actor_session_id = NULL",
        # Seudónimo sin anular `actor_session_id`.
        "actor_user_id = NULL, actor_display_name = NULL",
    ],
)
async def test_la_seudonimizacion_incompleta_del_actor_se_rechaza(
    test_db_env: Settings, assignment: str
) -> None:
    event_id, _, _ = await _create_full_event(test_db_env)
    pseudonym = await _create_tombstone(test_db_env)

    sqlstate = await _sqlstate(
        _pseudonymizer(test_db_env),
        f"UPDATE audit_event SET {assignment}, actor_pseudonym = :p WHERE id = :id",
        {"p": pseudonym, "id": event_id},
    )

    assert sqlstate == _TRIGGER_REJECTION


async def test_seudonimizar_al_objetivo_sin_redactar_reason_se_rechaza(
    test_db_env: Settings,
) -> None:
    event_id, _, _ = await _create_full_event(test_db_env)
    pseudonym = await _create_tombstone(test_db_env)

    sqlstate = await _sqlstate(
        _pseudonymizer(test_db_env),
        "UPDATE audit_event SET target_user_id = NULL, target_display_name = NULL, "
        "target_pseudonym = :p WHERE id = :id",
        {"p": pseudonym, "id": event_id},
    )

    assert sqlstate == _TRIGGER_REJECTION


@pytest.mark.parametrize(
    "assignment",
    [
        "reason = 'reescrito'",
        "reason = NULL, reason_redacted = true",
        "reason_redacted = true",
    ],
)
async def test_reason_no_cambia_fuera_de_la_seudonimizacion_del_objetivo(
    test_db_env: Settings, assignment: str
) -> None:
    """Redactar `reason` a mano borraría justificación de una acción
    administrativa que D-85 protege.
    """
    event_id, _, _ = await _create_full_event(test_db_env)

    sqlstate = await _sqlstate(
        _pseudonymizer(test_db_env),
        f"UPDATE audit_event SET {assignment} WHERE id = :id",
        {"id": event_id},
    )

    assert sqlstate in (_TRIGGER_REJECTION, _CHECK_VIOLATION)
    row = await _event_row(test_db_env, event_id)
    assert row["reason"] == "motivo con datos personales"
    assert row["reason_redacted"] is False


async def test_no_se_puede_anular_el_actor_sin_seudonimo(test_db_env: Settings) -> None:
    """La identidad a `null` sin seudónimo perdería de quién es el rastro."""
    event_id, _, _ = await _create_full_event(test_db_env)

    sqlstate = await _sqlstate(
        _pseudonymizer(test_db_env),
        "UPDATE audit_event SET actor_user_id = NULL, actor_display_name = NULL, "
        "actor_session_id = NULL WHERE id = :id",
        {"id": event_id},
    )

    assert sqlstate == _TRIGGER_REJECTION


@pytest.mark.parametrize(
    ("rol", "sqlstate_esperado"),
    [
        # La aplicacion no llega al disparador: desde `0009` no tiene `UPDATE`
        # sobre `audit_event` en absoluto, asi que el rechazo le llega una capa
        # antes. Es la guarda mas fuerte de las dos: un disparador se puede
        # desactivar teniendo privilegios; un privilegio que no se tiene no.
        ("app", _INSUFFICIENT_PRIVILEGE),
        # El propietario si tiene el privilegio, asi que es el que demuestra lo
        # que dice el nombre: `ON CONFLICT ... DO UPDATE` es un `UPDATE` y el
        # disparador lo ve como tal.
        ("owner", _TRIGGER_REJECTION),
    ],
)
async def test_un_insert_on_conflict_do_update_tampoco_esquiva_las_guardas(
    test_db_env: Settings, rol: str, sqlstate_esperado: str
) -> None:
    event_id = await _create_event(test_db_env.app_database_url)
    url = (
        test_db_env.app_database_url
        if rol == "app"
        else _pseudonymizer(test_db_env)
    )

    sqlstate = await _sqlstate(
        url,
        _INSERT_EVENT_SQL + " ON CONFLICT (id) DO UPDATE SET reason = 'esquivado'",
        _event_params(id=event_id),
    )

    assert sqlstate == sqlstate_esperado
    assert (await _event_row(test_db_env, event_id))["reason"] != "esquivado"


# --- DELETE: solo entradas caducadas (§13.5) ---------------------------------


@pytest.mark.parametrize("role", ["owner", "app", "worker"])
async def test_delete_de_una_entrada_no_caducada_se_rechaza(
    test_db_env: Settings, role: str
) -> None:
    url = getattr(test_db_env, f"{role}_database_url")
    event_id = await _create_event(test_db_env.app_database_url)

    sqlstate = await _sqlstate(url, "DELETE FROM audit_event")

    assert sqlstate == _TRIGGER_REJECTION
    assert await _scalar(
        test_db_env.owner_database_url,
        "SELECT count(*) FROM audit_event WHERE id = :id",
        {"id": event_id},
    ) == 1


@pytest.mark.parametrize("role", ["app", "worker"])
async def test_delete_de_una_entrada_caducada_se_permite(
    test_db_env: Settings, role: str
) -> None:
    url = getattr(test_db_env, f"{role}_database_url")
    expired_id = await _create_event(
        test_db_env.owner_database_url, occurred_at=_days_ago(_DEFAULT_RETENTION_DAYS + 1)
    )

    await _execute(url, "DELETE FROM audit_event")

    assert await _scalar(
        test_db_env.owner_database_url,
        "SELECT count(*) FROM audit_event WHERE id = :id",
        {"id": expired_id},
    ) == 0


async def test_delete_masivo_con_una_fila_caducada_y_otra_no_se_rechaza_entero(
    test_db_env: Settings,
) -> None:
    """El disparador es por fila, pero la sentencia es atómica: una sola fila
    protegida aborta el lote, y no se borra ninguna."""
    expired_id = await _create_event(
        test_db_env.owner_database_url, occurred_at=_days_ago(_DEFAULT_RETENTION_DAYS + 1)
    )
    protected_id = await _create_event(test_db_env.app_database_url)

    sqlstate = await _sqlstate(test_db_env.worker_database_url, "DELETE FROM audit_event")

    assert sqlstate == _TRIGGER_REJECTION
    remaining = await _scalar(
        test_db_env.owner_database_url,
        "SELECT count(*) FROM audit_event WHERE id IN (:a, :b)",
        {"a": expired_id, "b": protected_id},
    )
    assert remaining == 2


async def test_una_entrada_justo_dentro_de_la_retencion_no_caduca(test_db_env: Settings) -> None:
    await _create_event(
        test_db_env.owner_database_url,
        occurred_at=_days_ago(_DEFAULT_RETENTION_DAYS - 1),
    )

    assert await _sqlstate(test_db_env.worker_database_url, "DELETE FROM audit_event") == _TRIGGER_REJECTION


async def test_acortar_la_retencion_no_hace_borrable_una_entrada_ya_escrita(
    test_db_env: Settings,
) -> None:
    """La prueba que más importa (§13.5).

    Retención larga, se escribe la fila con esa retención, se acorta el ajuste
    al mínimo y la fila sigue protegida: un administrador no puede usar el
    ajuste para borrar su propio rastro reciente.
    """
    await _execute(
        test_db_env.app_database_url,
        "UPDATE audit_retention_setting SET retention_days = 1000",
    )
    # 900 días: vencida bajo cualquier retención <= 899, protegida bajo 1000.
    event_id = await _create_event(
        test_db_env.owner_database_url,
        occurred_at=_days_ago(900),
        retention_days_at_insert=1000,
    )
    assert (
        await _sqlstate(test_db_env.worker_database_url, "DELETE FROM audit_event")
        == _TRIGGER_REJECTION
    )

    await _execute(
        test_db_env.app_database_url,
        "UPDATE audit_retention_setting SET retention_days = :days",
        {"days": _MINIMUM_RETENTION_DAYS},
    )

    for role in ("app", "worker", "owner"):
        sqlstate = await _sqlstate(
            getattr(test_db_env, f"{role}_database_url"), "DELETE FROM audit_event"
        )
        assert sqlstate == _TRIGGER_REJECTION, role
    assert await _scalar(
        test_db_env.owner_database_url,
        "SELECT count(*) FROM audit_event WHERE id = :id",
        {"id": event_id},
    ) == 1


async def test_alargar_la_retencion_si_alarga_la_vida_de_las_entradas_ya_escritas(
    test_db_env: Settings,
) -> None:
    """La otra mitad de §13.5: `max(retention_days_at_insert, audit.retention_days)`."""
    await _execute(
        test_db_env.app_database_url,
        "UPDATE audit_retention_setting SET retention_days = :days",
        {"days": _MINIMUM_RETENTION_DAYS},
    )
    # Escrita con 180 y de hace 400 días: caducada bajo el ajuste actual.
    event_id = await _create_event(
        test_db_env.owner_database_url,
        occurred_at=_days_ago(400),
        retention_days_at_insert=_MINIMUM_RETENTION_DAYS,
    )

    await _execute(
        test_db_env.app_database_url,
        "UPDATE audit_retention_setting SET retention_days = 730",
    )
    assert (
        await _sqlstate(test_db_env.worker_database_url, "DELETE FROM audit_event")
        == _TRIGGER_REJECTION
    )

    await _execute(
        test_db_env.app_database_url,
        "UPDATE audit_retention_setting SET retention_days = :days",
        {"days": _MINIMUM_RETENTION_DAYS},
    )
    await _execute(test_db_env.worker_database_url, "DELETE FROM audit_event")
    assert await _scalar(
        test_db_env.owner_database_url,
        "SELECT count(*) FROM audit_event WHERE id = :id",
        {"id": event_id},
    ) == 0


# --- Privilegios (ADR-0004 §7.1) ---------------------------------------------


@pytest.mark.parametrize("role", ["app", "worker"])
@pytest.mark.parametrize("privilege", ["TRUNCATE", "TRIGGER", "REFERENCES"])
@pytest.mark.parametrize("table", ["audit_event", "user_tombstone", "audit_retention_setting"])
async def test_los_roles_de_servicio_no_tienen_truncate_trigger_ni_references(
    test_db_env: Settings, role: str, privilege: str, table: str
) -> None:
    role_name = getattr(test_db_env, f"db_{role}").user
    has_privilege = await _scalar(
        test_db_env.owner_database_url,
        "SELECT has_table_privilege(:role, :table, :privilege)",
        {"role": role_name, "table": table, "privilege": privilege},
    )
    assert has_privilege is False


@pytest.mark.parametrize("role", ["app", "worker"])
async def test_melora_app_y_worker_no_pueden_truncar_audit_event(
    test_db_env: Settings, role: str
) -> None:
    """`TRUNCATE` no dispara disparadores de fila: la garantía es el privilegio."""
    await _create_event(test_db_env.app_database_url)

    sqlstate = await _sqlstate(
        getattr(test_db_env, f"{role}_database_url"), "TRUNCATE audit_event"
    )

    assert sqlstate == _INSUFFICIENT_PRIVILEGE
    assert await _scalar(test_db_env.owner_database_url, "SELECT count(*) FROM audit_event") == 1


@pytest.mark.parametrize("role", ["app", "worker"])
@pytest.mark.parametrize(
    "statement",
    [
        "ALTER TABLE audit_event ADD COLUMN sneaky text",
        "ALTER TABLE audit_event DISABLE TRIGGER audit_event_guard_update",
        "ALTER TABLE audit_event DISABLE TRIGGER audit_event_guard_delete",
        "ALTER TABLE audit_event DISABLE TRIGGER USER",
        "ALTER TABLE audit_event DISABLE TRIGGER ALL",
        "DROP TRIGGER audit_event_guard_update ON audit_event",
        "DROP TRIGGER audit_event_guard_delete ON audit_event",
        "DROP TABLE audit_event",
        "ALTER TABLE audit_event OWNER TO CURRENT_USER",
        "ALTER FUNCTION audit_event_guard_delete() SECURITY DEFINER",
        "DROP FUNCTION audit_event_guard_delete()",
        "CREATE OR REPLACE FUNCTION audit_event_guard_delete() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN RETURN OLD; END $$",
        "ALTER TABLE audit_retention_setting DROP CONSTRAINT ck_audit_retention_setting_minimum",
    ],
)
async def test_melora_app_y_worker_no_pueden_alterar_ni_desactivar_los_disparadores(
    test_db_env: Settings, role: str, statement: str
) -> None:
    sqlstate = await _sqlstate(getattr(test_db_env, f"{role}_database_url"), statement)

    assert sqlstate == _INSUFFICIENT_PRIVILEGE


@pytest.mark.parametrize("role", ["app", "worker"])
async def test_ningun_rol_de_servicio_puede_saltarse_los_disparadores_con_session_replication_role(
    test_db_env: Settings, role: str
) -> None:
    """Requiere superusuario: ADR-0004 §7.1."""
    sqlstate = await _sqlstate(
        getattr(test_db_env, f"{role}_database_url"), "SET session_replication_role = replica"
    )

    assert sqlstate == _INSUFFICIENT_PRIVILEGE


async def test_ningun_rol_de_servicio_es_superusuario_ni_propietario_de_las_tablas(
    test_db_env: Settings,
) -> None:
    url = test_db_env.owner_database_url
    for role in (test_db_env.db_app.user, test_db_env.db_worker.user):
        assert (
            await _scalar(url, "SELECT rolsuper FROM pg_roles WHERE rolname = :r", {"r": role})
            is False
        )
    owners = await _scalar(
        url,
        "SELECT array_agg(DISTINCT tableowner) FROM pg_tables "
        "WHERE tablename IN ('audit_event', 'user_tombstone', 'audit_retention_setting')",
    )
    assert owners == [test_db_env.db_owner.user]


async def test_solo_melora_owner_puede_desactivar_los_disparadores(test_db_env: Settings) -> None:
    """El contrapunto de los ataques anteriores: existe un rol que sí puede, y es
    el de migraciones. Se hace dentro de una transacción que se revierte para no
    dejar la base sin protección.
    """
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            await connection.execute(text("ALTER TABLE audit_event DISABLE TRIGGER USER"))
            await transaction.rollback()
    finally:
        await engine.dispose()

    assert await _scalar(
        test_db_env.owner_database_url,
        "SELECT bool_and(tgenabled = 'O') FROM pg_trigger "
        "WHERE tgrelid = 'audit_event'::regclass AND NOT tgisinternal",
    )


async def test_melora_worker_puede_insertar_pero_no_actualizar_ni_leer_audit_event(
    test_db_env: Settings,
) -> None:
    worker_url = test_db_env.worker_database_url
    event_id = await _create_event(worker_url)

    update_state = await _sqlstate(
        worker_url, "UPDATE audit_event SET reason = 'x' WHERE id = :id", {"id": event_id}
    )
    update_without_where = await _sqlstate(worker_url, "UPDATE audit_event SET reason = NULL")
    select_state = await _sqlstate(worker_url, "SELECT count(*) FROM audit_event")

    assert update_state == _INSUFFICIENT_PRIVILEGE
    assert update_without_where == _INSUFFICIENT_PRIVILEGE
    assert select_state == _INSUFFICIENT_PRIVILEGE
    assert await _scalar(
        test_db_env.owner_database_url,
        "SELECT count(*) FROM audit_event WHERE id = :id",
        {"id": event_id},
    ) == 1


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT 1 FROM user_tombstone",
        "INSERT INTO user_tombstone (id, subject_digest, digest_key_version, pseudonym, deleted_at) "
        "VALUES (gen_random_uuid(), '\\x00'::bytea, 1, 'x', now())",
        "SELECT 1 FROM audit_retention_setting",
        "UPDATE audit_retention_setting SET retention_days = 1000",
    ],
)
async def test_melora_worker_no_tiene_acceso_a_tombstone_ni_al_ajuste(
    test_db_env: Settings, statement: str
) -> None:
    sqlstate = await _sqlstate(test_db_env.worker_database_url, statement)

    assert sqlstate == _INSUFFICIENT_PRIVILEGE


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE user_tombstone SET pseudonym = 'deleted-user:00000000000000000000000000'",
        "DELETE FROM user_tombstone",
        "INSERT INTO audit_retention_setting (singleton, retention_days) VALUES (false, 200)",
        "DELETE FROM audit_retention_setting",
    ],
)
async def test_melora_app_no_puede_modificar_tombstones_ni_crear_o_borrar_el_ajuste(
    test_db_env: Settings, statement: str
) -> None:
    sqlstate = await _sqlstate(test_db_env.app_database_url, statement)

    assert sqlstate == _INSUFFICIENT_PRIVILEGE


async def test_la_aplicacion_no_puede_antedatar_ni_acortar_su_propia_entrada(
    test_db_env: Settings,
) -> None:
    """El agujero que cerró `trg_audit_event_stamp_on_insert`.

    Lo encontró la propia implementación de la migración: `occurred_at` y
    `retention_days_at_insert` llegaban en el `INSERT`, así que un escritor
    comprometido podía escribir una entrada **antedatada** con la retención
    mínima y borrarla acto seguido de forma legítima -- el disparador de
    borrado la habría visto caducada y la habría dejado pasar.

    Solo podría hacerlo con entradas que él mismo escribió, y ése es
    exactamente el rastro que importa cuando el atacante es la aplicación: la
    garantía de §13.6 es que la aplicación no puede borrar el suyo.

    Ahora los dos valores los pone el servidor y lo que mande el llamador se
    ignora. Se ignora, no se rechaza: rechazar obligaría a cada escritor a
    conocer el ajuste vigente para poder escribir, y un escritor que falla es
    una acción que se queda sin auditar.
    """
    event_id = await _create_event(
        test_db_env.app_database_url,
        occurred_at=_days_ago(900),
        retention_days_at_insert=_MINIMUM_RETENTION_DAYS,
    )

    fila = await _fetch_one(
        test_db_env.owner_database_url,
        "SELECT occurred_at, retention_days_at_insert FROM audit_event WHERE id = :id",
        {"id": event_id},
    )

    edad_en_dias = (datetime.now(timezone.utc) - fila["occurred_at"]).days
    assert edad_en_dias == 0, (
        "la entrada tiene que quedar fechada ahora, no hace 900 días: "
        f"quedó con {edad_en_dias} días"
    )
    assert fila["retention_days_at_insert"] == _DEFAULT_RETENTION_DAYS, (
        "la retención la fija el servidor desde el ajuste vigente, no el escritor"
    )

    # Y la consecuencia que de verdad importa: no la puede borrar.
    sqlstate = await _sqlstate(
        test_db_env.app_database_url,
        "DELETE FROM audit_event WHERE id = :id",
        {"id": event_id},
    )
    assert sqlstate == _TRIGGER_REJECTION
