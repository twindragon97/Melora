"""El motor del worker llega a la base con los límites de tiempo puestos (M15 S-ops)."""

from __future__ import annotations

from melora.data.engine import create_worker_engine
from melora.platform.config import Settings
from sqlalchemy import text


async def test_show_en_una_conexion_del_motor_del_worker(test_db_env: Settings) -> None:
    engine = create_worker_engine(test_db_env)
    try:
        async with engine.connect() as connection:
            statement_timeout = (await connection.execute(text("SHOW statement_timeout"))).scalar_one()
            idle_timeout = (
                await connection.execute(text("SHOW idle_in_transaction_session_timeout"))
            ).scalar_one()
    finally:
        await engine.dispose()

    print(f"SHOW statement_timeout = {statement_timeout}")
    print(f"SHOW idle_in_transaction_session_timeout = {idle_timeout}")
    assert statement_timeout == "30s"
    assert idle_timeout == "10s"
