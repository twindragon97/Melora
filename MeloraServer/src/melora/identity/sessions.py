"""Sesiones y logout: los cuatro endpoints de M4 §7.3-§7.5 y
`revoke_sessions_for_user` (M4 §6, paso 5 de `docs/specifications/m4-sessions.md` §9).

Domain puro (ADR-0010 §1.4): nada de FastAPI/Starlette/Pydantic aquí. La capa
HTTP (`interfaces/http/routes/sessions.py`) traduce las peticiones y los
resultados de este módulo a JSON y a los códigos concretos del contrato.

## Cerrar sesión cierra de verdad (requisito explícito del encargo)

Revocar una sesión, sea por `/auth/logout`, `DELETE /me/sessions/{id}` o
`POST /me/sessions/revoke`, siempre hace dos escrituras en la misma
transacción: marca `session.revoked_at` y revoca **todo** su `refresh_token`
que no esté ya `revoked`. Sin la segunda parte, el access token muere (por
§3.2, vía `session.revoked_at`) pero el refresh token seguiría vivo y
produciría un access token nuevo en la siguiente llamada a `/auth/refresh`:
"cerrar sesión" sería un botón decorativo. `_revoke_session_and_family` es el
único sitio que hace las dos escrituras juntas; todo lo demás de este módulo
la usa, nunca repite las dos sentencias por separado (misma solución que
`identity/refresh.py:_revoke_family` para la reutilización de refresh -- no
se reutiliza esa función porque vive en otro módulo con otro ciclo de vida,
pero la SQL es deliberadamente la misma).

## `revoke_sessions_for_user`: sin llamador de producción para `account_disabled` (§6.4)

Esta función existe para que las tres operaciones de §6.2 (cerrar esta,
cerrar las demás, cerrar todas) compartan una sola implementación de "revocar
varias sesiones de un usuario a la vez", y para que M24a (desactivación de
cuentas) tenga dónde enganchar el motivo `account_disabled` sin reescribir
nada. **Hoy la llaman `SessionService.revoke_scope` para `others`/`all`**, no
un caso especulativo: la desactivación de cuentas es la única de las tres
operaciones de ADR-0006 §5 que M4 no puede escribir, porque no existe
todavía ninguna ruta que desactive una cuenta (§6.4, §10 punto 9). Cuando
M24a exista, llama a esta misma función con `reason="account_disabled"` y sin
`except_session_id`.

## `device_name`/`platform`: lo que dijo el cliente, no una identidad (§7.4)

`SessionSummary` los expone tal cual se guardaron en el login (M3):
diagnóstico para el usuario, nunca una comprobación del servidor -- dos
móviles del mismo modelo aparecen con el mismo nombre y eso es correcto. El
identificador real de una sesión es su `id`.
"""

from __future__ import annotations

from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Union
from uuid import UUID

from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    ChangeSummary,
    SessionRevokeScope,
)
from melora.audit.store import best_effort_audit, record
from melora.identity.permissions import Role
from melora.platform.errors import DatabaseUnavailableError

# Conjunto cerrado de `revoke_reason` (§6.3). Columna interna: no se expone
# en ninguna respuesta de la API en M4; sirve para diagnóstico del operador y
# para que M5b tenga qué auditar. `refresh_reuse` y `expired` son de
# `identity/refresh.py`, no de aquí.
_REASON_USER_LOGOUT = "user_logout"
_REASON_USER_REVOKED = "user_revoked"
_REASON_USER_REVOKED_OTHERS = "user_revoked_others"
_REASON_USER_REVOKED_ALL = "user_revoked_all"

# §6.2: `scope` de `POST /me/sessions/revoke` -> su `revoke_reason`. La capa
# HTTP ya restringe `scope` a este mismo conjunto cerrado (`Literal` de
# Pydantic, 422 en cualquier otro valor); este diccionario es la única
# traducción, no una segunda validación.
_SCOPE_REASONS: dict[str, str] = {
    "others": _REASON_USER_REVOKED_OTHERS,
    "all": _REASON_USER_REVOKED_ALL,
}

# La misma traducción, hacia el valor que se audita.
_SCOPE_AUDIT_SCOPES: dict[str, SessionRevokeScope] = {
    "others": SessionRevokeScope.OTHERS,
    "all": SessionRevokeScope.ALL,
}

__all__ = [
    "SessionSummary",
    "SessionRevoked",
    "SessionNotFound",
    "RevokeOneResult",
    "SessionService",
    "revoke_sessions_for_user",
]


@dataclass(frozen=True, slots=True)
class SessionSummary:
    """Una fila de `GET /me/sessions` (§7.4)."""

    id: UUID
    device_name: str
    platform: str
    created_at: datetime
    last_seen_at: datetime
    remember_device: bool
    is_current: bool


@dataclass(frozen=True, slots=True)
class SessionRevoked:
    """`DELETE /me/sessions/{id}` revocó la sesión (o ya estaba revocada: idempotente)."""


@dataclass(frozen=True, slots=True)
class SessionNotFound:
    """No existe una sesión con ese `id` que pertenezca al solicitante.

    ADR-0011 §2 prohíbe distinguir "no existe" de "no es tuya": las dos
    llegan aquí y las dos producen el mismo `404 not_found` en la capa HTTP.
    """


RevokeOneResult = Union[SessionRevoked, SessionNotFound]


_SELECT_ALIVE_SESSIONS_SQL = text(
    "SELECT id, device_name, platform, created_at, last_seen_at, remember_device "
    "FROM session WHERE user_id = :user_id AND revoked_at IS NULL AND expires_at > :now "
    "ORDER BY last_seen_at DESC"
)

_SELECT_SESSION_OWNERSHIP_SQL = text(
    "SELECT 1 FROM session WHERE id = :session_id AND user_id = :user_id"
)

# La instantánea del actor de §13.1 (`actor_display_name`, `actor_role_at_time`).
_SELECT_ACTOR_SNAPSHOT_SQL = text("SELECT display_name, role FROM app_user WHERE id = :user_id")

_REVOKE_SESSION_SQL = text(
    "UPDATE session SET revoked_at = :now, revoke_reason = :reason "
    "WHERE id = :session_id AND revoked_at IS NULL"
)

_REVOKE_FAMILY_TOKENS_SQL = text(
    "UPDATE refresh_token SET status = 'revoked', revoked_at = :now, revoke_reason = :reason "
    "WHERE session_id = :session_id AND status != 'revoked'"
)

# §6.2 (`others`/`all`) y §6.4 (`revoke_sessions_for_user`): revoca todas las
# sesiones vivas de un usuario salvo, opcionalmente, una. El `CAST` explícito
# a `uuid` fija el tipo del parámetro para asyncpg incluso cuando su valor es
# `NULL` (el caso `scope="all"`): sin él, un driver que no puede inferir el
# tipo de un `NULL` suelto fallaría precisamente en ese caso.
_REVOKE_ALIVE_SESSIONS_FOR_USER_SQL = text(
    "UPDATE session SET revoked_at = :now, revoke_reason = :reason "
    "WHERE user_id = :user_id AND revoked_at IS NULL "
    "AND (CAST(:except_session_id AS uuid) IS NULL OR id != CAST(:except_session_id AS uuid)) "
    "RETURNING id"
)

_REVOKE_REFRESH_TOKENS_FOR_SESSIONS_SQL = text(
    "UPDATE refresh_token SET status = 'revoked', revoked_at = :now, revoke_reason = :reason "
    "WHERE status != 'revoked' AND session_id IN :session_ids"
).bindparams(bindparam("session_ids", expanding=True))


async def _revoke_session_and_family(
    connection: object, *, session_id: UUID, reason: str, now: datetime
) -> bool:
    """Las dos escrituras de una revocación completa, siempre juntas.

    Idempotente: si la sesión ya estaba revocada, el primer `UPDATE` no
    afecta ninguna fila y el segundo no encuentra tokens que no estén ya
    `revoked`; ninguno de los dos es un error. Devuelve `True` si esta
    llamada fue la que revocó la sesión (para no auditar dos veces lo mismo).
    """
    revoked_session = await connection.execute(
        _REVOKE_SESSION_SQL, {"now": now, "reason": reason, "session_id": session_id}
    )
    await connection.execute(
        _REVOKE_FAMILY_TOKENS_SQL, {"now": now, "reason": reason, "session_id": session_id}
    )
    return revoked_session.rowcount > 0


async def _load_actor(
    connection: AsyncConnection, *, user_id: UUID, session_id: UUID
) -> AuditActor:
    snapshot = (
        await connection.execute(_SELECT_ACTOR_SNAPSHOT_SQL, {"user_id": user_id})
    ).mappings().one()
    return AuditActor.user(
        user_id=user_id,
        display_name=snapshot["display_name"],
        role=Role(snapshot["role"]),
        session_id=session_id,
    )


async def _audit_user_revocation(
    connection: AsyncConnection,
    *,
    user_id: UUID,
    requester_session_id: UUID,
    resource: AuditResource,
    summary: ChangeSummary,
) -> None:
    """`auth.session.revoked`: el propio usuario es el actor y no hay objetivo
    usuario (§13.1 regla 3: aparece una sola vez). Tolerante, ver
    `audit/store.py`: cerrar una sesión no falla porque falle su rastro.
    """
    async with best_effort_audit(connection, AuditAction.AUTH_SESSION_REVOKED):
        actor = await _load_actor(
            connection, user_id=user_id, session_id=requester_session_id
        )
        await record(
            connection,
            AuditEntry(
                action=AuditAction.AUTH_SESSION_REVOKED,
                outcome=AuditOutcome.SUCCEEDED,
                actor=actor,
                resource=resource,
                change_summary=summary,
            ),
        )


async def _revoke_sessions_for_user(
    engine: AsyncEngine,
    user_id: UUID,
    reason: str,
    except_session_id: UUID | None,
    now: datetime,
    on_revoked: Callable[[AsyncConnection, int], Awaitable[None]] | None,
) -> int:
    async with engine.connect() as connection:
        async with connection.begin():
            revoked_ids = [
                row["id"]
                for row in (
                    await connection.execute(
                        _REVOKE_ALIVE_SESSIONS_FOR_USER_SQL,
                        {
                            "now": now,
                            "reason": reason,
                            "user_id": user_id,
                            "except_session_id": except_session_id,
                        },
                    )
                ).mappings()
            ]
            if revoked_ids:
                await connection.execute(
                    _REVOKE_REFRESH_TOKENS_FOR_SESSIONS_SQL,
                    {"now": now, "reason": reason, "session_ids": revoked_ids},
                )
                if on_revoked is not None:
                    await on_revoked(connection, len(revoked_ids))
    return len(revoked_ids)


async def revoke_sessions_for_user(
    engine: AsyncEngine,
    user_id: UUID,
    reason: str,
    *,
    except_session_id: UUID | None = None,
    now: datetime | None = None,
    on_revoked: Callable[[AsyncConnection, int], Awaitable[None]] | None = None,
) -> int:
    """Revoca todas las sesiones vivas de `user_id`, salvo `except_session_id`
    si se da, y con ellas todo su `refresh_token` no revocado (§6.4).

    Devuelve cuántas sesiones estaban vivas y se revocaron -- lo mismo que
    `revoked_count` de `POST /me/sessions/revoke` (§7.5): repetir la llamada
    con el mismo `user_id` devuelve `0`, la operación es idempotente sin
    cabecera de idempotencia.

    Punto de entrada único, igual que `RefreshService.rotate` y
    `SessionValidator.validate`: nunca decide sin haber consultado la base, y
    un fallo de conexión se traduce a `DatabaseUnavailableError`, nunca a un
    un veredicto silencioso de "cero sesiones revocadas".

    `on_revoked(connection, revoked_count)` se ejecuta **en la misma
    transacción**, solo si se revocó alguna sesión: es dónde quien llama escribe
    su entrada de auditoría con su propio actor (un usuario sobre sí mismo hoy,
    un Admin en M24a). Esta función no audita por su cuenta porque no sabe
    quién la llama.
    """
    moment = now or datetime.now(timezone.utc)
    try:
        return await _revoke_sessions_for_user(
            engine, user_id, reason, except_session_id, moment, on_revoked
        )
    except (OSError, SQLAlchemyError) as exc:
        raise DatabaseUnavailableError(
            "No se pudieron revocar las sesiones del usuario: la base de datos no respondió."
        ) from exc


class SessionService:
    """Orquesta las operaciones de sesión del propio solicitante (M4 §6-7).

    Una instancia por proceso `api`, mismo patrón que `LoginService`,
    `SessionValidator` y `RefreshService`: sin estado mutable entre
    peticiones, comparte el motor de base de datos del proceso.
    """

    def __init__(self, *, engine: AsyncEngine, clock: Callable[[], datetime] | None = None) -> None:
        self._engine = engine
        self._now = clock or (lambda: datetime.now(timezone.utc))

    async def aclose(self) -> None:
        """Libera el motor de base de datos. Uso: apagado del proceso y pruebas."""
        await self._engine.dispose()

    async def list_sessions(
        self, user_id: UUID, current_session_id: UUID
    ) -> list[SessionSummary]:
        """`GET /me/sessions` (§7.4): solo las vivas (§2.1) del solicitante,
        `last_seen_at` descendente. Nunca lee sesiones de otro usuario: el
        `WHERE user_id = :user_id` es la frontera entera.
        """
        try:
            return await self._list_sessions(user_id, current_session_id)
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo listar las sesiones: la base de datos no respondió."
            ) from exc

    async def _list_sessions(
        self, user_id: UUID, current_session_id: UUID
    ) -> list[SessionSummary]:
        now = self._now()
        async with self._engine.connect() as connection:
            rows = (
                await connection.execute(
                    _SELECT_ALIVE_SESSIONS_SQL, {"user_id": user_id, "now": now}
                )
            ).mappings().all()
        return [
            SessionSummary(
                id=row["id"],
                device_name=row["device_name"],
                platform=row["platform"],
                created_at=row["created_at"],
                last_seen_at=row["last_seen_at"],
                remember_device=row["remember_device"],
                is_current=row["id"] == current_session_id,
            )
            for row in rows
        ]

    async def logout(self, session_id: UUID) -> None:
        """`POST /api/v1/auth/logout` (§6.1, §7.3): cierra **esta** sesión.

        `session_id` viene de `AuthenticatedSession`, ya autenticado por
        `require_session` -- no hace falta comprobar propiedad, es la sesión
        del propio portador. Idempotente: si ya estaba revocada, no cambia
        nada y no es un error (la regla "un 401 al hacer logout es éxito" es
        del cliente, para cuando el token ya no vale en absoluto; esto cubre
        el caso en que el token sí vale pero la sesión ya se cerró por otra
        vía, por ejemplo un `revoke` desde otro dispositivo un instante antes).
        """
        try:
            await self._revoke_single(session_id, _REASON_USER_LOGOUT)
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo cerrar la sesión: la base de datos no respondió."
            ) from exc

    async def _revoke_single(self, session_id: UUID, reason: str) -> None:
        now = self._now()
        async with self._engine.connect() as connection:
            async with connection.begin():
                await _revoke_session_and_family(
                    connection, session_id=session_id, reason=reason, now=now
                )

    async def revoke_one(
        self, *, user_id: UUID, session_id: UUID, requester_session_id: UUID
    ) -> RevokeOneResult:
        """`DELETE /me/sessions/{session_id}` (§7.5): revoca **una** sesión
        concreta, comprobando en la misma transacción que pertenece a
        `user_id` -- nunca se revoca una sesión ajena, y "no existe" y "no es
        tuya" producen el mismo `SessionNotFound` (ADR-0011 §2).

        `requester_session_id` es la sesión desde la que se pide, que puede ser
        otra distinta de `session_id`; solo se usa para atribuir la auditoría.
        """
        try:
            return await self._revoke_one(
                user_id=user_id, session_id=session_id, requester_session_id=requester_session_id
            )
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo revocar la sesión: la base de datos no respondió."
            ) from exc

    async def _revoke_one(
        self, *, user_id: UUID, session_id: UUID, requester_session_id: UUID
    ) -> RevokeOneResult:
        now = self._now()
        async with self._engine.connect() as connection:
            async with connection.begin():
                owned = (
                    await connection.execute(
                        _SELECT_SESSION_OWNERSHIP_SQL,
                        {"session_id": session_id, "user_id": user_id},
                    )
                ).first()
                if owned is None:
                    return SessionNotFound()
                revoked_now = await _revoke_session_and_family(
                    connection, session_id=session_id, reason=_REASON_USER_REVOKED, now=now
                )
                if revoked_now:
                    await _audit_user_revocation(
                        connection,
                        user_id=user_id,
                        requester_session_id=requester_session_id,
                        resource=AuditResource(AuditResourceType.SESSION, session_id),
                        summary=ChangeSummary.sessions_revoked(SessionRevokeScope.ONE, 1),
                    )
        return SessionRevoked()

    async def revoke_scope(
        self, *, user_id: UUID, requester_session_id: UUID, scope: str
    ) -> int:
        """`POST /me/sessions/revoke` (§6.2, §7.5): `scope="others"` deja viva
        la sesión del solicitante; `scope="all"` la incluye -- tras eso, el
        propio portador queda fuera en la siguiente petición.

        Delegado entero en `revoke_sessions_for_user`: no repite la lógica de
        revocación en bloque, solo traduce `scope` a `reason`/`except_session_id`.
        """
        if scope not in _SCOPE_REASONS:
            raise ValueError(f"scope desconocido: {scope!r}")
        reason = _SCOPE_REASONS[scope]
        except_session_id = requester_session_id if scope == "others" else None

        async def audit_revocation(connection: AsyncConnection, revoked_count: int) -> None:
            await _audit_user_revocation(
                connection,
                user_id=user_id,
                requester_session_id=requester_session_id,
                resource=AuditResource(AuditResourceType.SESSION),
                summary=ChangeSummary.sessions_revoked(_SCOPE_AUDIT_SCOPES[scope], revoked_count),
            )

        return await revoke_sessions_for_user(
            self._engine,
            user_id,
            reason,
            except_session_id=except_session_id,
            now=self._now(),
            on_revoked=audit_revocation,
        )
