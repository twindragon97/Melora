"""Reclamación de la reconciliación (ADR-0004 §8.4, paso 0) contra `melora_ci`.

`melora_ci` es compartida: cada prueba restaura la fila única a lo que tenía, en un `finally`.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.backup.reconciliation_claim import (
    ReconciliationClaimLost,
    assert_claim_held,
    claim_reconciliation,
    heartbeat,
    mark_failed,
    mark_reconciled,
    new_claimant_id,
)
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings

pytestmark = pytest.mark.asyncio

_COLUMNS = "state, claimed_by, lease_expires_at, heartbeat_at, last_reconciled_at, failed_step, error_code"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def engines(test_db_env: Settings):
    """(reconciliation, owner): el reclamo corre como `melora_owner` (ADR-0004 §8.4); el segundo motor siembra y restaura.

    Los dos son de propietario pero van separados a proposito: el primero es el que recibe el codigo de
    produccion, y las pruebas lo llaman `app` por historia.
    """
    app = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with owner.connect() as connection:
        assert (await connection.execute(text("SELECT current_database()"))).scalar_one() == "melora_ci"
        saved = (
            await connection.execute(text(f"SELECT {_COLUMNS} FROM restore_reconciliation WHERE id = 1"))
        ).mappings().one()
    saved = dict(saved)
    try:
        # Cada prueba parte de `idle` limpio.
        await _restore(owner, {**saved, "state": "idle", "claimed_by": None, "lease_expires_at": None,
                               "heartbeat_at": None, "failed_step": None, "error_code": None})
        yield app, owner
    finally:
        await _restore(owner, saved)
        await app.dispose()
        await owner.dispose()


async def _restore(owner: AsyncEngine, values: dict) -> None:
    async with owner.begin() as connection:
        await connection.execute(
            text(
                "UPDATE restore_reconciliation SET state = 'idle', claimed_by = NULL, "
                "lease_expires_at = NULL, failed_step = NULL, error_code = NULL WHERE id = 1"
            )
        )
        await connection.execute(
            text(
                "UPDATE restore_reconciliation SET last_reconciled_at = :last, heartbeat_at = :beat, "
                "failed_step = :step, error_code = :code, claimed_by = :claimed, "
                "lease_expires_at = :lease, state = :state WHERE id = 1"
            ),
            {
                "last": values["last_reconciled_at"], "beat": values["heartbeat_at"],
                "step": values["failed_step"], "code": values["error_code"],
                "claimed": values["claimed_by"], "lease": values["lease_expires_at"],
                "state": values["state"],
            },
        )


async def _row(owner: AsyncEngine) -> dict:
    async with owner.connect() as connection:
        result = await connection.execute(text(f"SELECT {_COLUMNS} FROM restore_reconciliation WHERE id = 1"))
        return dict(result.mappings().one())


async def test_reclamar_desde_idle_deja_running_con_claimed_by(engines):
    app, owner = engines
    result = await claim_reconciliation(app, claimant="a")
    row = await _row(owner)
    assert result.claimed is True
    assert (row["state"], row["claimed_by"]) == ("running", "a")
    assert row["lease_expires_at"] is not None and row["heartbeat_at"] is not None


async def test_con_el_lease_vivo_otro_no_la_consigue(engines):
    app, owner = engines
    await claim_reconciliation(app, claimant="a", lease_seconds=60)
    result = await claim_reconciliation(app, claimant="b")
    assert (result.claimed, result.held_by) == (False, "a")
    assert (await _row(owner))["claimed_by"] == "a"


async def test_con_el_lease_caducado_otro_la_retoma(engines):
    app, owner = engines
    await claim_reconciliation(app, claimant="a", lease_seconds=-1)
    result = await claim_reconciliation(app, claimant="b")
    assert result.claimed is True
    assert (await _row(owner))["claimed_by"] == "b"


async def test_la_ficha_pasa_con_la_mia_y_falla_con_otra(engines):
    app, _ = engines
    await claim_reconciliation(app, claimant="a")
    async with app.begin() as connection:
        await assert_claim_held(connection, claimant="a")
    async with app.begin() as connection:
        with pytest.raises(ReconciliationClaimLost):
            await assert_claim_held(connection, claimant="b")


async def test_un_latido_del_caducado_no_revive_su_reclamacion(engines):
    app, owner = engines
    await claim_reconciliation(app, claimant="a", lease_seconds=-1)
    await claim_reconciliation(app, claimant="b")
    with pytest.raises(ReconciliationClaimLost):
        await heartbeat(app, claimant="a")
    assert (await _row(owner))["claimed_by"] == "b"
    await heartbeat(app, claimant="b")  # y el vigente sí renueva


async def test_cerrar_deja_idle_con_last_reconciled_y_sin_reclamacion(engines):
    app, owner = engines
    await claim_reconciliation(app, claimant="a")
    await mark_reconciled(app, claimant="a")
    row = await _row(owner)
    assert row["state"] == "idle" and row["last_reconciled_at"] is not None
    assert row["claimed_by"] is None and row["lease_expires_at"] is None


async def test_un_caducado_no_puede_cerrar_ni_marcar_fallo(engines):
    app, owner = engines
    await claim_reconciliation(app, claimant="a", lease_seconds=-1)
    await claim_reconciliation(app, claimant="b")
    with pytest.raises(ReconciliationClaimLost):
        await mark_reconciled(app, claimant="a")
    with pytest.raises(ReconciliationClaimLost):
        await mark_failed(app, claimant="a", step=3, error_code="media_missing")
    assert (await _row(owner))["state"] == "running"


async def test_marcar_fallo_deja_failed_con_paso_y_codigo(engines):
    app, owner = engines
    await claim_reconciliation(app, claimant="a")
    await mark_failed(app, claimant="a", step=5, error_code="media_missing")
    row = await _row(owner)
    assert (row["state"], row["failed_step"], row["error_code"]) == ("failed", 5, "media_missing")
    assert row["claimed_by"] is None
    # `failed` es reclamable de nuevo, y reclamar limpia el fallo.
    assert (await claim_reconciliation(app, claimant="b")).claimed is True
    assert (await _row(owner))["error_code"] is None


@pytest.mark.parametrize(
    "code", ["could not purge ana@example.com", "has space", "Mayus", "", "1abc", "x" * 65]
)
async def test_un_codigo_mal_formado_falla_en_el_codigo_antes_de_la_base(engines, code):
    app, owner = engines
    await claim_reconciliation(app, claimant="a")
    with pytest.raises(ValueError, match="error_code"):
        await mark_failed(app, claimant="a", step=5, error_code=code)
    assert (await _row(owner))["state"] == "running"


async def test_reclamos_simultaneos_los_gana_uno_solo(engines):
    app, owner = engines
    for _ in range(10):
        results = await asyncio.gather(
            *(claim_reconciliation(app, claimant=f"c{i}") for i in range(6))
        )
        assert sum(r.claimed for r in results) == 1
        await _restore(owner, {"state": "idle", "claimed_by": None, "lease_expires_at": None,
                               "heartbeat_at": None, "last_reconciled_at": None,
                               "failed_step": None, "error_code": None})


async def test_la_ficha_bloquea_a_quien_quiere_retomar(engines):
    """Mientras A escribe con la ficha, B no puede retomar aunque el lease de A haya caducado."""
    app, owner = engines
    await claim_reconciliation(app, claimant="a", lease_seconds=-1)
    async with app.connect() as connection:
        await assert_claim_held(connection, claimant="a")  # transaccion abierta con el bloqueo
        retake = asyncio.create_task(claim_reconciliation(app, claimant="b"))
        await asyncio.sleep(0.5)
        assert not retake.done()
        await connection.commit()
    assert (await asyncio.wait_for(retake, 5)).claimed is True
    assert (await _row(owner))["claimed_by"] == "b"


async def test_el_identificador_de_reclamante_no_repite_y_no_lleva_datos():
    first, second = new_claimant_id(), new_claimant_id()
    assert first != second
    assert first.startswith("api-")
