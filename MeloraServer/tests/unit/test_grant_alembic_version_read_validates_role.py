"""`grant_alembic_version_read` rechaza un nombre de rol de PostgreSQL no válido.

Se ejecuta como `melora_owner`, el único rol que puede alterar tablas y
disparadores: un nombre de rol con comillas o punto y coma que llegara sin
validar hasta el `GRANT ... TO "<rol>"` ejecutaría SQL arbitrario con ese
rol. Unitaria, sin base de datos: una conexión doble basta para probar que
la validación corta antes de emitir la sentencia para el rol inválido.
"""

from __future__ import annotations

import pytest

from melora.data.migrate import grant_alembic_version_read
from melora.platform.config import DatabaseRoleCredentials, Settings
from melora.platform.errors import ConfigurationError


class _RecordingConnection:
    """Conexión doble que solo registra las sentencias que le llegan."""

    def __init__(self) -> None:
        self.executed_statements: list[str] = []

    async def execute(self, statement: object, *args: object, **kwargs: object) -> None:
        self.executed_statements.append(str(statement))


def _settings_with_worker_role(role: str) -> Settings:
    return Settings(
        db_host="postgres",
        db_port=5432,
        db_name="melora",
        db_owner=DatabaseRoleCredentials(user="melora_owner", password="x"),
        db_app=DatabaseRoleCredentials(user="melora_app", password="y"),
        db_worker=DatabaseRoleCredentials(user=role, password=None),
        api_host="127.0.0.1",
        api_port=8000,
        log_level="INFO",
        migration_lock_timeout_ms=5000,
        worker_heartbeat_interval_seconds=15,
    )


async def test_grant_alembic_version_read_rechaza_un_nombre_de_rol_invalido() -> None:
    invalid_role = 'melora_worker"; DROP TABLE users; --'
    settings = _settings_with_worker_role(invalid_role)
    connection = _RecordingConnection()

    with pytest.raises(ConfigurationError, match="rol de PostgreSQL"):
        await grant_alembic_version_read(connection, settings)

    # El rol válido (`melora_app`, primero en la iteración) sí llega a
    # ejecutarse: la validación es por rol, no atómica sobre toda la
    # función. Lo que importa es que el rol inválido nunca se interpola en
    # una sentencia SQL.
    assert connection.executed_statements == ['GRANT SELECT ON alembic_version TO "melora_app"']
    assert all(invalid_role not in statement for statement in connection.executed_statements)
