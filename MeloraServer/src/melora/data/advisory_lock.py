"""Advisory locks de la fase de preparación de `melora api`.

Ver `docs/specifications/advisory-lock-keys.md`: forma de dos enteros
(`pg_advisory_xact_lock(classid, objid)`), siempre transaccional,
`lock_timeout` obligatorio. Dos claves viven aquí:

- **Clave 1** (migraciones): solo `data/migrate.py`, a través de
  `migrations/env.py`.
- **Clave 2** (exclusión de procesos `api`, ADR-0006 §7): solo
  `identity/bootstrap.py`, para que N procesos `api` no compitan al decidir
  si crean el Owner.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.platform.errors import MeloraError, MigrationLockTimeoutError, OwnerBootstrapLockTimeoutError

MIGRATIONS_LOCK_CLASSID = 1
MIGRATIONS_LOCK_OBJID = 0

OWNER_BOOTSTRAP_LOCK_CLASSID = 2
OWNER_BOOTSTRAP_LOCK_OBJID = 0

# `55P03 lock_not_available`: lo que PostgreSQL devuelve cuando vence
# `lock_timeout` esperando un lock.
_LOCK_NOT_AVAILABLE = "55P03"

# Techo por sentencia mientras se migra. Generoso para un `ALTER TABLE` real,
# pero finito: una espera infinita no es un modo de fallo aceptable.
MIGRATION_STATEMENT_LOCK_TIMEOUT_MS = 5 * 60 * 1000


async def _acquire_advisory_xact_lock(
    connection: AsyncConnection,
    *,
    classid: int,
    objid: int,
    lock_timeout_ms: int,
    timeout_error_type: type[MeloraError],
    timeout_message: str,
) -> None:
    """Toma un advisory lock transaccional o falla con un error de dominio.

    Debe llamarse dentro de una transacción ya abierta en `connection`
    (`async with connection.begin():`). El lock se libera automáticamente al
    hacer commit, al hacer rollback o si el proceso muere (regla 2 del
    registro central de claves).
    """
    await connection.execute(text(f"SET LOCAL lock_timeout = '{int(lock_timeout_ms)}ms'"))
    try:
        await connection.execute(
            text("SELECT pg_advisory_xact_lock(:classid, :objid)"),
            {"classid": classid, "objid": objid},
        )
    except DBAPIError as exc:
        # Solo el timeout del lock se traduce; cualquier otro fallo (conexión
        # caída, permisos) se deja pasar tal cual, porque disfrazarlo de
        # "timeout" manda a quien diagnostica un incidente al sitio
        # equivocado.
        if getattr(getattr(exc.orig, "sqlstate", None), "upper", lambda: "")() != _LOCK_NOT_AVAILABLE:
            raise
        raise timeout_error_type(timeout_message) from exc


async def acquire_migrations_lock(connection: AsyncConnection, lock_timeout_ms: int) -> None:
    """Toma el advisory lock de migraciones (clave 1) dentro de la transacción actual."""
    await _acquire_advisory_xact_lock(
        connection,
        classid=MIGRATIONS_LOCK_CLASSID,
        objid=MIGRATIONS_LOCK_OBJID,
        lock_timeout_ms=lock_timeout_ms,
        timeout_error_type=MigrationLockTimeoutError,
        timeout_message=(
            "No se pudo obtener el advisory lock de migraciones (classid=1) "
            f"dentro de {lock_timeout_ms} ms. Puede que otro proceso `api` "
            "esté migrando a la vez."
        ),
    )
    # Ya con el lock: las migraciones pueden tardar, pero **no** se quita el
    # límite. Con `lock_timeout = 0`, una migración bloqueada por una sesión
    # ociosa en transacción dejaba `melora api` colgado para siempre, sin
    # socket y sin un mensaje que explicara nada.
    await connection.execute(
        text(f"SET LOCAL lock_timeout = '{MIGRATION_STATEMENT_LOCK_TIMEOUT_MS}ms'")
    )


async def acquire_owner_bootstrap_lock(connection: AsyncConnection, lock_timeout_ms: int) -> None:
    """Toma el advisory lock de exclusión de procesos `api` (clave 2).

    Reutiliza el mismo `lock_timeout_ms` que las migraciones (el registro
    central solo fija una recomendación genérica de 5 s para todo advisory
    lock, regla 4): M3 no introduce una variable de configuración propia
    para esta clave.
    """
    await _acquire_advisory_xact_lock(
        connection,
        classid=OWNER_BOOTSTRAP_LOCK_CLASSID,
        objid=OWNER_BOOTSTRAP_LOCK_OBJID,
        lock_timeout_ms=lock_timeout_ms,
        timeout_error_type=OwnerBootstrapLockTimeoutError,
        timeout_message=(
            "No se pudo obtener el advisory lock de bootstrap del Owner "
            f"(classid=2) dentro de {lock_timeout_ms} ms. Puede que otro "
            "proceso `api` esté arrancando a la vez."
        ),
    )
