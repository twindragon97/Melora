"""Escritura en `audit_event` (ADR-0006 §13.1) dentro de la transacción de quien
audita.

## Qué pasa si la escritura de auditoría falla

Hay dos respuestas defendibles y las dos son malas de formas distintas: una
acción que **tiene éxito sin rastro**, o una acción que **falla porque falló su
rastro**. Este módulo ofrece las dos y cada llamador elige con los ojos
abiertos:

- `record` es *estricto*: si falla, propaga, y la transacción de quien llama se
  deshace con la acción dentro. Lo usa la purga de retención, cuya única
  función es borrar con rastro: sin rastro, no se borra.
- `best_effort_audit` es *tolerante*: el cuerpo (construir la entrada y
  escribirla) se ejecuta dentro de un `SAVEPOINT` de la misma transacción. Si todo va bien, la
  acción y su rastro se confirman **juntos** (nunca hay un rastro de una
  acción que se deshizo); si la escritura falla, se deshace solo el
  `SAVEPOINT`, la acción se confirma, y el fallo se registra en el log con
  nivel `ERROR`. Lo usan los escritores de M5b: la revocación de una familia de
  sesiones por reutilización de un refresh, la revocación de sesiones por el
  propio usuario y el alta de usuarios.

M5b elige la tolerancia porque ninguna de sus tres acciones es una decisión
administrativa que alguien pueda querer ocultar: son consecuencias de algo que
ya ocurrió y que el servidor debe completar. La que más pesa es la primera:
revocar una familia por reutilización es la **respuesta** a un robo de token;
si el rastro roto la deshiciera, un fallo de auditoría dejaría viva la sesión
del ladrón. Un fallo de auditoría no puede ser nunca un modo de mantener una
sesión robada.

**Esto no sirve tal cual para M24a.** Las acciones de un Owner o un Admin
(desactivar, cambiar roles, transferir el Owner) son justo lo que la auditoría
debe poder atribuir, y que una de ellas se confirme sin rastro es lo que un
atacante con acceso de Admin buscaría provocar. Quien las conecte debe usar
`record` (o decidirlo de nuevo por escrito); no hereda esta tolerancia por
defecto.

El fallo tolerado **no es silencioso**: queda en el log (`audit.write_failed`,
con la acción y la clase de la excepción; nunca el mensaje, que en un error de
SQLAlchemy lleva los parámetros, y por tanto el nombre del usuario).
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.audit.entry import AuditAction, AuditEntry

logger = logging.getLogger(__name__)

# `audit_ensure_started()` es `SECURITY DEFINER` (migración 0008): el worker,
# que también audita, no puede hacer el `SELECT` que haría falta sin ella.
_ENSURE_STARTED_SQL = text("SELECT audit_ensure_started()")

# No lleva `occurred_at`, `retention_days_at_insert` ni columnas de seudónimo:
# las dos primeras las sella la base de datos y las demás solo las escribe la
# seudonimización. Tampoco `RETURNING`: `melora_worker` no tiene `SELECT`.
_INSERT_ENTRY_SQL = text(
    "INSERT INTO audit_event ("
    "id, action, outcome, resource_type, resource_id, "
    "actor_kind, actor_user_id, actor_display_name, actor_session_id, actor_role_at_time, "
    "target_user_id, target_display_name, target_role_at_time, "
    "change_summary, reason"
    ") VALUES ("
    ":id, :action, :outcome, :resource_type, :resource_id, "
    ":actor_kind, :actor_user_id, :actor_display_name, :actor_session_id, :actor_role_at_time, "
    ":target_user_id, :target_display_name, :target_role_at_time, "
    "CAST(:change_summary AS jsonb), :reason"
    ")"
)


def _insert_parameters(entry: AuditEntry) -> dict[str, object]:
    resource = entry.resource
    target = entry.target_user
    actor = entry.actor
    return {
        "id": uuid.uuid4(),
        "action": entry.action.value,
        "outcome": entry.outcome.value,
        "resource_type": resource.type.value if resource else None,
        "resource_id": str(resource.id) if resource and resource.id else None,
        "actor_kind": actor.kind.value,
        "actor_user_id": actor.user_id,
        "actor_display_name": actor.display_name,
        "actor_session_id": actor.session_id,
        "actor_role_at_time": actor.role.value if actor.role else None,
        "target_user_id": target.user_id if target else None,
        "target_display_name": target.display_name if target else None,
        "target_role_at_time": target.role.value if target else None,
        "change_summary": json.dumps(entry.change_summary.as_json()),
        "reason": entry.reason,
    }


async def ensure_started(connection: AsyncConnection) -> None:
    """Escribe `audit.started` si es la primera vez que se usa la auditoría.

    Sin ella, un diario que empieza en blanco es indistinguible de uno al que
    le han borrado el principio (m5b §3). Lo exactamente-una-vez lo da la base
    de datos, no esta función: un índice único parcial (migración 0008) hace
    que dos arranques simultáneos no puedan escribir dos; el segundo espera al
    primero y no hace nada.
    """
    await connection.execute(_ENSURE_STARTED_SQL)


async def record(connection: AsyncConnection, entry: AuditEntry) -> None:
    """Escribe `entry` en la transacción de `connection`, y propaga si falla.

    Antes de la primera entrada de una instancia escribe `audit.started`, en la
    misma transacción: así ninguna entrada puede quedar escrita sin que su
    principio lo esté.
    """
    await ensure_started(connection)
    await connection.execute(_INSERT_ENTRY_SQL, _insert_parameters(entry))


@asynccontextmanager
async def best_effort_audit(
    connection: AsyncConnection, action: AuditAction
) -> AsyncIterator[None]:
    """Ejecuta el cuerpo en un `SAVEPOINT` y, si falla, lo registra y sigue.

    El cuerpo debe incluir la **construcción** de la entrada, no solo su
    escritura: una entrada mal formada (o una lectura previa para su
    instantánea de actor) es un fallo de auditoría igual que un `INSERT`
    rechazado, y tampoco debe romper la acción. Ver el docstring del módulo.
    """
    try:
        async with connection.begin_nested():
            yield
    except Exception as exc:  # noqa: BLE001 -- la política es justo no propagar.
        logger.error(
            "audit.write_failed action=%s error=%s: la acción se confirma sin entrada de auditoría",
            action.value,
            type(exc).__name__,
        )
