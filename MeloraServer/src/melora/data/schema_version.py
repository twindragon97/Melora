"""Comprueba si la versión de esquema de la base coincide con la del código.

Consumidor único: `melora worker` (ADR-0010 §3.3.2). Es una comprobación de
**solo lectura** con el rol `melora_worker`: el worker nunca migra.
"""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.data.engine import create_worker_engine
from melora.platform.config import Settings

_MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


def code_head_revision() -> str:
    """Revisión de cabeza según los ficheros de migración del código instalado."""
    config = Config()
    config.set_main_option("script_location", str(_MIGRATIONS_DIR))
    script = ScriptDirectory.from_config(config)
    head = script.get_current_head()
    if head is None:
        raise RuntimeError("No hay ninguna revisión de Alembic en el código instalado")
    return head


async def read_schema_version_on(connection: AsyncConnection) -> str | None:
    """Versión de `alembic_version` leída con la conexión dada (misma transacción que quien llama).

    Devuelve `None` si la tabla todavía no existe (base de datos sin migrar).
    """
    table_exists = await connection.scalar(text("SELECT to_regclass('public.alembic_version') IS NOT NULL"))
    if not table_exists:
        return None
    return await connection.scalar(text("SELECT version_num FROM alembic_version"))


async def database_schema_version(settings: Settings) -> str | None:
    """Versión aplicada según `alembic_version`, leída con el rol `melora_worker`.

    Devuelve `None` si la tabla todavía no existe (base de datos sin migrar).
    """
    engine = create_worker_engine(settings)
    try:
        async with engine.connect() as connection:
            return await read_schema_version_on(connection)
    finally:
        await engine.dispose()
