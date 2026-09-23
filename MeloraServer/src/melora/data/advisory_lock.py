"""Advisory lock de migraciones (clave 1 del registro central).

Ver `docs/specifications/advisory-lock-keys.md`: forma de dos enteros
(`pg_advisory_xact_lock(classid, objid)`), siempre transaccional,
`lock_timeout` obligatorio. Solo `data/migrate.py` (a través de
`migrations/env.py`) usa esta clave.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.platform.errors import MigrationLockTimeoutError

MIGRATIONS_LOCK_CLASSID = 1
MIGRATIONS_LOCK_OBJID = 0

# `55P03 lock_not_available`: lo que PostgreSQL devuelve cuando vence
# `lock_timeout` esperando un lock.
_LOCK_NOT_AVAILABLE = "55P03"

# Techo por sentencia mientras se migra. Generoso para un `ALTER TABLE` real,
# pero finito: una espera infinita no es un modo de fallo aceptable.
MIGRATION_STATEMENT_LOCK_TIMEOUT_MS = 5 * 60 * 1000


async def acquire_migrations_lock(connection: AsyncConnection, lock_timeout_ms: int) -> None:
    """Toma el advisory lock de migraciones dentro de la transacción actual.

    Debe llamarse dentro de una transacción ya abierta en `connection`
    (`async with connection.begin():`). El lock se libera automáticamente al
    hacer commit, al hacer rollback o si el proceso muere (regla 2 del
    registro central de claves).
    """
    await connection.execute(text(f"SET LOCAL lock_timeout = '{int(lock_timeout_ms)}ms'"))
    try:
        await connection.execute(
            text("SELECT pg_advisory_xact_lock(:classid, :objid)"),
            {"classid": MIGRATIONS_LOCK_CLASSID, "objid": MIGRATIONS_LOCK_OBJID},
        )
    except DBAPIError as exc:
        # Solo el timeout del lock se traduce; cualquier otro fallo (conexión
        # caída, permisos) se deja pasar tal cual, porque disfrazarlo de
        # "timeout" manda a quien diagnostica un incidente al sitio
        # equivocado.
        if getattr(getattr(exc.orig, "sqlstate", None), "upper", lambda: "")() != _LOCK_NOT_AVAILABLE:
            raise
        raise MigrationLockTimeoutError(
            "No se pudo obtener el advisory lock de migraciones (classid=1) "
            f"dentro de {lock_timeout_ms} ms. Puede que otro proceso `api` "
            "esté migrando a la vez."
        ) from exc
    # Ya con el lock: las migraciones pueden tardar, pero **no** se quita el
    # límite. Con `lock_timeout = 0`, una migración bloqueada por una sesión
    # ociosa en transacción dejaba `melora api` colgado para siempre, sin
    # socket y sin un mensaje que explicara nada.
    await connection.execute(
        text(f"SET LOCAL lock_timeout = '{MIGRATION_STATEMENT_LOCK_TIMEOUT_MS}ms'")
    )
