"""Paso 5, fase B de la reconciliacion (ADR-0004 §8.4-§8.5, M25 P4-7): purga por identidad en modo reconciliacion.

Lo que importa: la purga usa la MISMA rutina que el borrado normal (`delete_user_account`, 0079) y NO vuelve a
escribir en el diario. La purga corre como `melora_app` con la reconciliacion reclamada, con commit real; la
fixture limpia lo sembrado y deja `restore_reconciliation` en `idle`.
"""

from __future__ import annotations

import asyncio
import logging
import uuid

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.tombstone import generate_pseudonym
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.backup.reconciliation_purge import purge_resurrected_identities
from melora.platform.security_journal.reconcile import JournalReconciliationError

pytestmark = pytest.mark.asyncio

_PREFIX = "purge-"
#: Los seudonimos que sembro cada prueba: es lo unico que `_cleanup` borra de `user_tombstone` y `audit_event`.
_SEEDED_PSEUDONYMS: list[str] = []

_INSERT_USER = text(
    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, created_at, "
    "updated_at, subject_digest, digest_key_version) VALUES (:id, :username, :username || '@x.test', 'P', "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', 'listener', 'active', now(), now(), "
    "sha256(convert_to(:seed, 'UTF8')), 1)"
)
_INSERT_TOMBSTONE = text(
    "INSERT INTO user_tombstone (id, subject_digest, digest_key_version, pseudonym, deleted_at) "
    "VALUES (gen_random_uuid(), (SELECT subject_digest FROM app_user WHERE id = :id), 1, :pseudonym, now())"
)
_INSERT_AUDIT = text(
    "INSERT INTO audit_event (id, action, outcome, actor_kind, actor_user_id, actor_session_id, target_user_id, "
    "change_summary) VALUES (gen_random_uuid(), 'users.delete', 'succeeded', 'user', :user_id, gen_random_uuid(), "
    ":user_id, '{}'::jsonb)"
)
_MIRROR_STATE = text(
    "SELECT (SELECT journal_generation FROM security_journal_state) AS generation, "
    "(SELECT count(*) FROM security_journal_entry) AS entries, "
    "(SELECT count(*) FROM security_journal_entry WHERE kind = 'user_deleted') AS deleted_entries"
)


@pytest.fixture
async def engines(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    # Con el rol con que la reconciliacion corre en produccion (ADR-0004 §8.4); el nombre es historico.
    app = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with owner.connect() as conn:
        assert (await conn.execute(text("SELECT current_database()"))).scalar_one() == test_db_env.db_name
    await _cleanup(owner)
    try:
        yield owner, app
    finally:
        await _cleanup(owner)
        await owner.dispose()
        await app.dispose()


async def _cleanup(owner: AsyncEngine) -> None:
    async with owner.begin() as conn:
        await conn.execute(text("UPDATE restore_reconciliation SET state = 'idle', claimed_by = NULL, lease_expires_at = NULL WHERE id = 1"))
        await conn.execute(text("UPDATE acquisition_scheduler SET admin_paused_at = NULL, admin_paused_by = NULL WHERE id = 1"))
        await conn.execute(text("DELETE FROM playlist WHERE name = 'purge'"))
        # `audit_event` es de solo anexar (la retencion impide el DELETE): solo se puede vaciar, como hace
        # `test_delete_user_account_function`. Hace falta antes de borrar usuarios (ON DELETE RESTRICT).
        await conn.execute(text("TRUNCATE audit_event"))
        await conn.execute(text("DELETE FROM app_user WHERE username LIKE :p"), {"p": _PREFIX + "%"})
        await conn.execute(text("DELETE FROM user_tombstone WHERE pseudonym = ANY(:p)"), {"p": _SEEDED_PSEUDONYMS})
        _SEEDED_PSEUDONYMS.clear()


async def _claim(owner: AsyncEngine) -> None:
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "UPDATE restore_reconciliation SET state = 'running', claimed_by = 'test', "
                "lease_expires_at = now() + interval '1 hour' WHERE id = 1"
            )
        )


async def _seed(owner: AsyncEngine, *, with_tombstone: bool = True) -> tuple[uuid.UUID, str]:
    """Un usuario resucitado: fila, estado privado, rastro de auditoria y el tombstone que restauro el paso 3."""
    user_id = uuid.uuid4()
    pseudonym = generate_pseudonym()
    _SEEDED_PSEUDONYMS.append(pseudonym)
    async with owner.begin() as conn:
        await conn.execute(
            _INSERT_USER, {"id": user_id, "username": _PREFIX + user_id.hex[:12], "seed": str(user_id)}
        )
        await conn.execute(
            text("INSERT INTO playlist (id, user_id, name) VALUES (:id, :u, 'purge')"),
            {"id": uuid.uuid4(), "u": user_id},
        )
        await conn.execute(_INSERT_AUDIT, {"user_id": user_id})
        if with_tombstone:
            await conn.execute(_INSERT_TOMBSTONE, {"id": user_id, "pseudonym": pseudonym})
    return user_id, pseudonym


async def _mirror(owner: AsyncEngine):
    async with owner.connect() as conn:
        return (await conn.execute(_MIRROR_STATE)).one()


async def _count(owner: AsyncEngine, sql: str, **params) -> int:
    async with owner.connect() as conn:
        return (await conn.execute(text(sql), params)).scalar_one()


async def test_la_purga_no_sube_el_contador_ni_anade_entradas_al_espejo(engines) -> None:
    owner, app = engines
    user_id, pseudonym = await _seed(owner)
    await _claim(owner)
    before = await _mirror(owner)

    result = await purge_resurrected_identities(app, {user_id: pseudonym})

    after = await _mirror(owner)
    assert result.identities_purged == 1
    assert (after.generation, after.entries, after.deleted_entries) == (
        before.generation, before.entries, before.deleted_entries
    )


async def test_el_borrado_normal_sigue_subiendo_el_contador_y_apuntando_en_el_diario(engines, test_db_env) -> None:
    """La firma de dos argumentos pasa `false`: el camino normal no debe haberse roto. Una transaccion del dueno,
    con la entrada `users.delete` de actor `system` (N1), que se deshace: no deja nada en el espejo."""
    owner, _ = engines
    user_id, _pseudonym = await _seed(owner, with_tombstone=False)
    pseudonym = generate_pseudonym()
    before = await _mirror(owner)
    async with owner.connect() as conn:
        await conn.execute(
            text(
                "INSERT INTO audit_event (id, action, outcome, actor_kind, target_user_id, change_summary) "
                "VALUES (gen_random_uuid(), 'users.delete', 'succeeded', 'system', :u, '{}'::jsonb)"
            ),
            {"u": user_id},
        )
        row = (
            await conn.execute(
                text("SELECT * FROM public.delete_user_account(:u, :p)"), {"u": user_id, "p": pseudonym}
            )
        ).one()
        assert row.result_generation > before.generation
        inside = (await conn.execute(_MIRROR_STATE)).one()
        assert inside.generation == row.result_generation
        assert inside.deleted_entries == before.deleted_entries + 1
        await conn.rollback()
    assert (await _mirror(owner)).generation == before.generation


async def test_la_purga_borra_el_estado_privado_y_reseudonimiza_la_auditoria(engines) -> None:
    owner, app = engines
    user_id, pseudonym = await _seed(owner)
    await _claim(owner)

    result = await purge_resurrected_identities(app, {user_id: pseudonym})

    assert (result.audit_rows_as_actor, result.audit_rows_as_target) == (1, 1)
    assert await _count(owner, "SELECT count(*) FROM app_user WHERE id = :u", u=user_id) == 0
    assert await _count(owner, "SELECT count(*) FROM playlist WHERE user_id = :u", u=user_id) == 0
    assert (
        await _count(
            owner,
            "SELECT count(*) FROM audit_event WHERE actor_user_id = :u OR target_user_id = :u",
            u=user_id,
        )
        == 0
    )
    assert await _count(owner, "SELECT count(*) FROM audit_event WHERE actor_pseudonym = :p", p=pseudonym) == 1


async def test_marca_la_pausa_de_la_cola_y_avisa_al_planificador_como_el_borrado_normal(engines, test_db_env) -> None:
    owner, app = engines
    user_id, pseudonym = await _seed(owner)
    async with owner.begin() as conn:
        await conn.execute(
            text("UPDATE acquisition_scheduler SET admin_paused_at = now(), admin_paused_by = :u WHERE id = 1"),
            {"u": user_id},
        )
    await _claim(owner)
    notified = asyncio.Event()
    listener = await asyncpg.connect(test_db_env.owner_database_url.replace("+asyncpg", "", 1))
    try:
        await listener.add_listener("melora_scheduler", lambda *_: notified.set())
        await purge_resurrected_identities(app, {user_id: pseudonym})
        await asyncio.wait_for(notified.wait(), timeout=5)
    finally:
        await listener.close()
    assert await _count(
        owner, "SELECT count(*) FROM acquisition_scheduler WHERE id = 1 AND admin_paused_by = :m", m=uuid.UUID(int=0)
    ) == 1


async def test_es_idempotente(engines) -> None:
    owner, app = engines
    user_id, pseudonym = await _seed(owner)
    await _claim(owner)
    await purge_resurrected_identities(app, {user_id: pseudonym})
    mirror = await _mirror(owner)
    tombstones = await _count(owner, "SELECT count(*) FROM user_tombstone")

    again = await purge_resurrected_identities(app, {user_id: pseudonym})

    assert (again.identities_purged, again.already_absent) == (0, 1)
    assert tombstones == await _count(owner, "SELECT count(*) FROM user_tombstone")
    assert tuple(await _mirror(owner)) == tuple(mirror)


async def test_el_seudonimo_es_el_del_tombstone_restaurado_y_no_se_crea_otro(engines) -> None:
    owner, app = engines
    user_id, pseudonym = await _seed(owner)
    await _claim(owner)
    tombstones_before = await _count(owner, "SELECT count(*) FROM user_tombstone")

    await purge_resurrected_identities(app, {user_id: pseudonym})

    assert await _count(owner, "SELECT count(*) FROM user_tombstone") == tombstones_before
    assert await _count(owner, "SELECT count(*) FROM user_tombstone WHERE pseudonym = :p", p=pseudonym) == 1
    assert await _count(owner, "SELECT count(*) FROM audit_event WHERE target_pseudonym = :p", p=pseudonym) == 1


async def test_la_purga_usa_el_seudonimo_recibido_y_no_lo_busca_por_el_digest_guardado(engines) -> None:
    """Regresion de M1 y cierre de M1-c (0083): el tombstone del diario lleva un digest DISTINTO del guardado en
    `app_user` (el relleno deja la version activa de hoy; el tombstone lleva la de entonces). Antes de la 0083 el
    `INSERT` del paso 5 chocaba con el UNIQUE del seudonimo (23505); ahora la funcion no inserta y conserva el del
    diario intacto (id, digest y fecha)."""
    owner, app = engines
    user_id, pseudonym = await _seed(owner, with_tombstone=False)
    async with owner.begin() as conn:
        journal_row = (
            await conn.execute(
                text(
                    "INSERT INTO user_tombstone (id, subject_digest, digest_key_version, pseudonym, deleted_at) "
                    "VALUES (gen_random_uuid(), sha256(convert_to(:other, 'UTF8')), 2, :pseudonym, "
                    "now() - interval '3 days') RETURNING id, subject_digest, deleted_at"
                ),
                {"other": "otra-version-" + str(user_id), "pseudonym": pseudonym},
            )
        ).one()
        stored_digest = (
            await conn.execute(text("SELECT subject_digest FROM app_user WHERE id = :u"), {"u": user_id})
        ).scalar_one()
    assert stored_digest != journal_row.subject_digest
    await _claim(owner)

    result = await purge_resurrected_identities(app, {user_id: pseudonym})

    assert (result.identities_purged, result.already_absent) == (1, 0)
    assert await _count(owner, "SELECT count(*) FROM app_user WHERE id = :u", u=user_id) == 0
    assert await _count(owner, "SELECT count(*) FROM audit_event WHERE actor_pseudonym = :p", p=pseudonym) == 1
    async with owner.connect() as conn:
        rows = (
            await conn.execute(
                text("SELECT id, subject_digest, deleted_at FROM user_tombstone WHERE pseudonym = :p"),
                {"p": pseudonym},
            )
        ).all()
    assert len(rows) == 1
    assert (rows[0].id, rows[0].subject_digest, rows[0].deleted_at) == (
        journal_row.id, journal_row.subject_digest, journal_row.deleted_at
    )


async def test_en_reconciliacion_sin_tombstone_del_diario_falla_cerrado_y_no_borra_nada(engines) -> None:
    """M1 retiro del lado Python la comprobacion «no hay tombstone restaurado» porque el `INSERT` de la funcion la
    hacia inutil; la 0083 la recupera en SQL (ME022): la funcion ya no fabrica tombstones."""
    owner, app = engines
    user_id, pseudonym = await _seed(owner, with_tombstone=False)
    await _claim(owner)

    with pytest.raises(JournalReconciliationError) as excinfo:
        await purge_resurrected_identities(app, {user_id: pseudonym})

    assert "ME022" in str(excinfo.value)
    assert await _count(owner, "SELECT count(*) FROM app_user WHERE id = :u", u=user_id) == 1
    assert await _count(owner, "SELECT count(*) FROM user_tombstone WHERE pseudonym = :p", p=pseudonym) == 0


async def test_el_modo_reconciliacion_exige_la_reconciliacion_reclamada(engines) -> None:
    owner, app = engines
    user_id, pseudonym = await _seed(owner)  # restore_reconciliation sigue en `idle`
    with pytest.raises(JournalReconciliationError) as excinfo:
        await purge_resurrected_identities(app, {user_id: pseudonym})
    assert "ME019" in str(excinfo.value)
    assert await _count(owner, "SELECT count(*) FROM app_user WHERE id = :u", u=user_id) == 1


async def test_ni_los_mensajes_ni_los_logs_llevan_user_id_ni_seudonimo(engines, caplog) -> None:
    owner, app = engines
    user_id, pseudonym = await _seed(owner)  # sin reclamar: falla
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(JournalReconciliationError) as excinfo:
            await purge_resurrected_identities(app, {user_id: pseudonym})
    visible = caplog.text + str(excinfo.value)
    assert str(user_id) not in visible and user_id.hex not in visible and pseudonym not in visible
    assert excinfo.value.__cause__ is None and excinfo.value.__suppress_context__
