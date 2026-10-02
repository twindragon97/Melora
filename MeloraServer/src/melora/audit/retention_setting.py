"""Leer y cambiar `audit.retention_days` (ADR-0006 §13.5).

El valor vive en `audit_retention_setting`, una tabla de una sola fila
(migración `0007`). **La base de datos es quien decide el mínimo**: su `CHECK`
(`ck_audit_retention_setting_minimum`, D-103) rechaza cualquier valor por debajo
de 180. Este módulo no repite el número: una copia en Python sería una segunda
fuente de verdad que tarde o temprano discrepa de la restricción, y la que cuenta
es la de la tabla. Lo que sí hace es traducir ese rechazo a
`RetentionBelowMinimumError`, para que la capa HTTP responda `422` y no `500`.

El cambio se audita con `record` (**estricto**), no con `best_effort_audit`:
cambiar la retención de la propia auditoría es exactamente la acción que
`audit/store.py` dice que no debe heredar la tolerancia por defecto. Si el rastro
no se puede escribir, la transacción entera se deshace y el valor no cambia.

Acortar la retención **no acorta la vida de entradas ya escritas**: cada fila
lleva `retention_days_at_insert` y el disparador usa el máximo (§13.5). Nada de
este módulo interviene en eso; la prueba de integración lo demuestra de extremo
a extremo por esta misma ruta.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import (
    AuditAction,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    ChangeSummary,
)
from melora.audit.store import record
from melora.platform.errors import DatabaseUnavailableError

#: Nombre estable del ajuste, tal como aparece en `resource_id` de la entrada.
RETENTION_SETTING_RESOURCE_ID = "audit.retention_days"

_MINIMUM_CONSTRAINT_NAME = "ck_audit_retention_setting_minimum"

_SELECT_RETENTION_SQL = text("SELECT retention_days FROM audit_retention_setting")
# `FOR UPDATE` serializa dos cambios simultáneos: sin él, ambos leerían el mismo
# valor anterior y la auditoría registraría una transición que no ocurrió.
# `melora_app` solo tiene `UPDATE (retention_days)`, que basta para `FOR UPDATE`.
_SELECT_RETENTION_FOR_UPDATE_SQL = text(
    "SELECT retention_days FROM audit_retention_setting FOR UPDATE"
)
_UPDATE_RETENTION_SQL = text("UPDATE audit_retention_setting SET retention_days = :retention_days")


class RetentionBelowMinimumError(Exception):
    """El valor pedido incumple el mínimo duro que fija la base de datos."""


@dataclass(frozen=True, slots=True)
class RetentionChange:
    previous_days: int
    new_days: int


class AuditRetentionSetting:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def read(self) -> int:
        try:
            async with self._engine.connect() as connection:
                return (await connection.execute(_SELECT_RETENTION_SQL)).scalar_one()
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo leer la retención: la base de datos no respondió."
            ) from exc

    async def change(
        self, *, actor_user_id: UUID, actor_session_id: UUID, new_days: int
    ) -> RetentionChange:
        """Cambia el valor y escribe su entrada en **la misma transacción**.

        Propaga `RetentionBelowMinimumError` si la base rechaza el valor, y
        `DatabaseUnavailableError` ante cualquier otro fallo, **incluido el de la
        escritura de auditoría**: sin rastro no hay cambio.
        """
        try:
            return await self._change(
                actor_user_id=actor_user_id, actor_session_id=actor_session_id, new_days=new_days
            )
        except IntegrityError as exc:
            # Se busca el nombre de la restricción en el mensaje del driver, no
            # en `str(exc)`, que incluye los parámetros de la sentencia.
            if _MINIMUM_CONSTRAINT_NAME in str(exc.orig):
                raise RetentionBelowMinimumError from exc
            raise DatabaseUnavailableError(
                "No se pudo cambiar la retención: la base de datos la rechazó."
            ) from exc
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo cambiar la retención: la base de datos no respondió."
            ) from exc

    async def _change(
        self, *, actor_user_id: UUID, actor_session_id: UUID, new_days: int
    ) -> RetentionChange:
        async with self._engine.connect() as connection:
            async with connection.begin():
                previous_days = (
                    await connection.execute(_SELECT_RETENTION_FOR_UPDATE_SQL)
                ).scalar_one()
                actor = await load_audit_actor(
                    connection, user_id=actor_user_id, session_id=actor_session_id
                )
                # Antes del `UPDATE`, y no después: el disparador de sello fija
                # `retention_days_at_insert` con el valor vigente **en ese
                # instante**. Escribir la entrada tras el cambio la sellaría con
                # el valor nuevo, de modo que quien acorta la retención dejaría
                # el rastro de haberlo hecho con la vida más corta de todas.
                #
                # En el caso simétrico (alargar) el efecto se invierte: la prueba
                # de que alguien alargó la retención queda sellada con la vida
                # corta. Se deja así a propósito, porque el riesgo no es
                # simétrico -- borrar el rastro de un recorte oculta una acción
                # que reduce evidencia; el de una ampliación, no -- y porque
                # elegir el orden según la dirección del cambio haría que el
                # instante de la entrada dependiera de su propio contenido
                # (CR-F5 de M5b).
                await record(
                    connection,
                    AuditEntry(
                        action=AuditAction.SETTINGS_AUDIT_RETENTION_CHANGED,
                        outcome=AuditOutcome.SUCCEEDED,
                        actor=actor,
                        resource=AuditResource(
                            AuditResourceType.SETTING, RETENTION_SETTING_RESOURCE_ID
                        ),
                        change_summary=ChangeSummary.retention_days_changed(
                            before=previous_days, after=new_days
                        ),
                    ),
                )
                await connection.execute(_UPDATE_RETENTION_SQL, {"retention_days": new_days})
        return RetentionChange(previous_days=previous_days, new_days=new_days)
