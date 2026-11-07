"""Refresh rotatorio: rotación atómica, ventana de gracia y detección de
reutilización (M4 §4, paso 4 de `docs/specifications/m4-sessions.md` §9).

Domain puro (ADR-0010 §1.4): nada de FastAPI/Starlette/Pydantic aquí. La capa
HTTP (`interfaces/http/routes/refresh.py`) traduce el cuerpo de la petición a
la cadena presentada y el `RefreshResult` de `RefreshService.rotate` a
`problem+json`; este módulo no conoce el transporte.

Es la parte de M4 con más consecuencia: hacerla mal revoca la sesión de un
usuario que no hizo nada (§4, primer párrafo). El diseño entero gira
alrededor de una idea: **la atomicidad la da la base de datos, no Python**
(§4.2, último párrafo) -- el mismo principio que ya usa el índice único
parcial de un solo Owner (m3-login §5.1) y el de un solo `active` por sesión
(§2.2).

## Cómo se cumple la atomicidad de la rotación

El "camino correcto" (§4.2) no hace un `SELECT` seguido de un `UPDATE`
condicionado en Python (una carrera clásica: dos transacciones podrían leer
el mismo estado antes de que ninguna escriba). En vez de eso, hace un único
`UPDATE ... WHERE token_hash = :h AND status = 'active'` -- una operación
atómica de PostgreSQL que además adquiere el bloqueo de fila de la única
posible coincidencia. De dos transacciones concurrentes presentando el
**mismo** token:

- La primera en llegar bloquea la fila, la marca `rotated` y termina su
  rotación (nuevo par, `replaced_by` puesto) antes de que la segunda pueda
  continuar.
- La segunda espera el bloqueo, y cuando lo obtiene, la condición
  `status = 'active'` ya no se cumple (la primera ya la puso `rotated`): su
  `UPDATE` afecta 0 filas. No es un error: cae exactamente en la ventana de
  gracia (§4.3), porque `used_at` es recientísimo y la familia sigue viva.
  Es la prueba de falso positivo 3 de §4.5, verificada contra PostgreSQL de
  verdad en `tests/integration/test_refresh.py`, no simulada con dobles.

La misma técnica (un `UPDATE` condicional con `RETURNING`, nunca un
`SELECT` + decisión en Python + `UPDATE` separado) se repite para rotar el
`active` **actual** de una sesión durante la gracia
(`_ROTATE_ACTIVE_BY_SESSION_SQL`): dos presentaciones concurrentes del mismo
token ya rotado, dentro de la gracia, no pueden rotar dos veces el mismo
`active` ni violar `ux_refresh_token_one_active`.

## La ventana de gracia devuelve un par nuevo, no el mismo par (§4.3)

Desviación consciente y documentada de ADR-0006 §6, ver la especificación:
guardar el par anterior en claro para poder devolverlo tal cual rompería
"solo se guarda el hash" y no funcionaría con más de un proceso `melora-api`.
El requisito de seguridad ("un reintento tras un corte de red no revoca la
familia") se cumple igual; lo único que cambia es que el cliente se queda
con el último par que reciba, que ya es su comportamiento normal.

## Por qué la respuesta de reutilización es idéntica a la de sesión revocada

`auth.session_revoked` cubre familia revocada, sesión caducada y reutilización
detectada (§4.4, última fila de la tabla; §7.2). Un `code` propio para la
reutilización le diría a quien la provocó que ha saltado el detector; el
cliente legítimo hace lo mismo con las dos (re-autenticar), así que
distinguirlas no le sirve de nada. La cuenta no activa tiene
`auth.account_disabled` (M24a-2), y solo se devuelve si el refresh token
existe y pertenece a esa sesión.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Union
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.audit.entry import (
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    AuditTargetUser,
    ChangeSummary,
)
from melora.audit.store import best_effort_audit, record
from melora.identity.login import generate_access_token, hash_access_token
from melora.identity.permissions import Role
from melora.identity.session_validation import ACCOUNT_DISABLED, SESSION_REVOKED
from melora.identity.tokens import (
    build_refresh_token,
    generate_refresh_secret,
    hash_refresh_token,
    refresh_token_session_prefix,
)
from melora.platform.config import RefreshTokenSettings
from melora.platform.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)

REFRESH_TOKEN_INVALID = "auth.refresh_token_invalid"
REFRESH_TOKEN_EXPIRED = "auth.refresh_token_expired"
# `SESSION_REVOKED` se reexporta desde `session_validation` (mismo `code` que
# la validación del Bearer usa para "esto se acabó"): un solo sitio decide el
# literal, para que las dos partes del servidor nunca puedan divergir.
__all__ = [
    "REFRESH_TOKEN_INVALID",
    "REFRESH_TOKEN_EXPIRED",
    "SESSION_REVOKED",
    "ACCOUNT_DISABLED",
    "IssuedRefresh",
    "RefreshSuccess",
    "RefreshRejected",
    "RefreshResult",
    "RefreshService",
    "build_refresh_token",
    "generate_refresh_secret",
    "hash_refresh_token",
    "refresh_token_session_prefix",
]

_REVOKE_REASON_REFRESH_REUSE = "refresh_reuse"
_REVOKE_REASON_EXPIRED = "expired"


@dataclass(frozen=True, slots=True)
class IssuedRefresh:
    """El par nuevo emitido por una rotación exitosa (§7.2)."""

    session_id: UUID
    access_token: str = field(repr=False)
    access_token_expires_in: int
    refresh_token: str = field(repr=False)
    refresh_expires_in: int


@dataclass(frozen=True, slots=True)
class RefreshSuccess:
    issued: IssuedRefresh


@dataclass(frozen=True, slots=True)
class RefreshRejected:
    """Un intento de refresh que no produce un par nuevo. `code` es uno de
    `auth.refresh_token_invalid`, `auth.refresh_token_expired` o
    `auth.session_revoked` (§7.2).
    """

    code: str


RefreshResult = Union[RefreshSuccess, RefreshRejected]


# Reintentos de `_grace_rotate` sobre `_ROTATE_ACTIVE_BY_SESSION_SQL`. Acotado
# a propósito: cada intento cuesta una sentencia y el caso que arregla se
# resuelve en el segundo (una instantánea nueva ya ve al sustituto). Un bucle
# sin tope convertiría una familia en rotación continua en una espera sin fin.
_GRACE_ROTATE_ATTEMPTS = 3


class _RotationAborted(Exception):
    """Fuerza el `rollback` de la transacción en curso (nada que confirmar).

    Se usa cuando el `UPDATE` atómico ya encontró y marcó una fila, pero una
    comprobación posterior (familia no viva, cuenta no activa) descubre que
    no hay nada que autorizar: mejor deshacer la escritura tentativa que
    dejar un `rotated` huérfano sin `replaced_by` (§4.2 paso 2).
    """

    def __init__(self, result: RefreshRejected) -> None:
        self.result = result


_ROTATE_ACTIVE_BY_HASH_SQL = text(
    "UPDATE refresh_token SET status = 'rotated', used_at = :now "
    "WHERE token_hash = :token_hash AND status = 'active' "
    "RETURNING id, session_id, expires_at"
)

_ROTATE_ACTIVE_BY_SESSION_SQL = text(
    "UPDATE refresh_token SET status = 'rotated', used_at = :now "
    "WHERE session_id = :session_id AND status = 'active' "
    "RETURNING id, expires_at"
)

_SELECT_REFRESH_TOKEN_BY_HASH_SQL = text(
    "SELECT id, session_id, status, used_at, expires_at, revoke_reason "
    "FROM refresh_token WHERE token_hash = :token_hash"
)

# Misma condición de "sesión viva" que `identity/session_validation.py`
# (M4 §2.1): revocación, caducidad de la sesión entera y estado de la
# cuenta. Un refresh no puede resucitar ninguna de las tres.
_SELECT_SESSION_FOR_REFRESH_SQL = text(
    "SELECT s.user_id, s.revoked_at, s.expires_at AS session_expires_at, "
    "s.absolute_expires_at, s.remember_device, u.status AS account_status, "
    "u.role AS account_role, u.display_name AS account_display_name "
    "FROM session s JOIN app_user u ON u.id = s.user_id WHERE s.id = :session_id"
)

_MARK_REFRESH_TOKEN_EXPIRED_SQL = text(
    "UPDATE refresh_token SET status = 'revoked', revoked_at = :now, "
    "revoke_reason = :reason WHERE id = :id"
)

_INSERT_REFRESH_TOKEN_SQL = text(
    "INSERT INTO refresh_token (id, session_id, token_hash, status, created_at, expires_at) "
    "VALUES (:id, :session_id, :token_hash, 'active', :now, :expires_at)"
)

_SET_REPLACED_BY_SQL = text("UPDATE refresh_token SET replaced_by = :new_id WHERE id = :old_id")

_UPDATE_SESSION_AFTER_ROTATION_SQL = text(
    "UPDATE session SET access_token_hash = :access_token_hash, "
    "access_token_expires_at = :access_token_expires_at, expires_at = :session_expires_at, "
    "last_seen_at = :now WHERE id = :session_id"
)

_REVOKE_SESSION_SQL = text(
    "UPDATE session SET revoked_at = :now, revoke_reason = :reason "
    "WHERE id = :session_id AND revoked_at IS NULL"
)

_REVOKE_FAMILY_TOKENS_SQL = text(
    "UPDATE refresh_token SET status = 'revoked', revoked_at = :now, revoke_reason = :reason "
    "WHERE session_id = :session_id AND status != 'revoked'"
)


def _is_session_alive(session_row: RowMapping | None, now: datetime) -> bool:
    """Misma condición de "viva" que §2.1: una sola vez, en un solo sitio de
    dominio (los otros dos usos, `session_validation.py` y esta función,
    consultan tablas por separado porque cada uno resuelve un caso de uso
    distinto, pero la condición en sí no se repite con matices distintos).
    """
    return (
        session_row is not None
        and session_row["revoked_at"] is None
        and now < session_row["session_expires_at"]
        and session_row["account_status"] == "active"
    )


def _rejection_for_dead_session(session_row: RowMapping | None) -> RefreshRejected:
    """`account_disabled` gana a `session_revoked` (desactivar revoca también las
    sesiones y el mensaje útil es el de la cuenta). Solo se llama con un refresh
    token que existe en la base y pertenece a esa sesión: un token desconocido
    sale antes como `REFRESH_TOKEN_INVALID`, sin revelar nada de la cuenta.
    """
    if session_row is not None and session_row["account_status"] != "active":
        return RefreshRejected(ACCOUNT_DISABLED)
    return RefreshRejected(SESSION_REVOKED)


class RefreshService:
    """Orquesta un intento de refresh: rotación, gracia y reutilización (§4).

    Una instancia por proceso `api`, como `LoginService` y `SessionValidator`:
    no guarda estado mutable entre peticiones (a diferencia de esos dos, no
    hay contador ni caché en memoria que compartir), pero sigue el mismo
    patrón de construcción para que `create_app()` los trate de forma
    uniforme.
    """

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        access_token_ttl_seconds: int,
        refresh_token_settings: RefreshTokenSettings,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._engine = engine
        self._access_token_ttl_seconds = access_token_ttl_seconds
        self._settings = refresh_token_settings
        self._now = clock or (lambda: datetime.now(timezone.utc))

    async def aclose(self) -> None:
        """Libera el motor de base de datos. Uso: apagado del proceso y pruebas."""
        await self._engine.dispose()

    async def rotate(self, presented_token: str) -> RefreshResult:
        """Punto de entrada único. Nunca decide sin haber consultado la base."""
        try:
            return await self._rotate(presented_token)
        except (OSError, SQLAlchemyError) as exc:
            raise DatabaseUnavailableError(
                "No se pudo completar el refresh: la base de datos no respondió."
            ) from exc

    async def _rotate(self, presented_token: str) -> RefreshResult:
        token_hash = hash_refresh_token(presented_token)
        now = self._now()

        async with self._engine.connect() as connection:
            try:
                async with connection.begin():
                    primary_row = (
                        await connection.execute(
                            _ROTATE_ACTIVE_BY_HASH_SQL, {"token_hash": token_hash, "now": now}
                        )
                    ).mappings().first()

                    if primary_row is not None:
                        return await self._finish_after_primary_hit(connection, primary_row, now)
                    return await self._handle_non_active_presentation(
                        connection, token_hash, now
                    )
            except _RotationAborted as aborted:
                return aborted.result

    # -- El camino correcto (§4.2): el `UPDATE` atómico encontró un `active`. --

    async def _finish_after_primary_hit(
        self, connection: object, row: RowMapping, now: datetime
    ) -> RefreshResult:
        if row["expires_at"] <= now:
            # §4.4, última fila de la tabla ("`active` pero `expires_at`
            # pasado"): el `UPDATE` de arriba no filtra por caducidad (solo
            # por `status`), así que un token nunca usado pero ya caducado
            # también llega aquí. No es reutilización: se cierra como
            # caducado y no se toca el resto de la familia.
            await connection.execute(
                _MARK_REFRESH_TOKEN_EXPIRED_SQL,
                {"id": row["id"], "now": now, "reason": _REVOKE_REASON_EXPIRED},
            )
            return RefreshRejected(REFRESH_TOKEN_EXPIRED)

        session_row = (
            await connection.execute(
                _SELECT_SESSION_FOR_REFRESH_SQL, {"session_id": row["session_id"]}
            )
        ).mappings().first()
        if not _is_session_alive(session_row, now):
            # §4.2 paso 2: "un refresh no puede resucitar la sesión de una
            # cuenta desactivada". Se deshace el `rotated` tentativo -- nada
            # que confirmar, la familia ya está muerta por otra vía.
            raise _RotationAborted(_rejection_for_dead_session(session_row))

        new_id, issued = await self._issue_new_pair(
            connection,
            session_id=row["session_id"],
            remember_device=session_row["remember_device"],
            absolute_expires_at=session_row["absolute_expires_at"],
            now=now,
        )
        await connection.execute(_SET_REPLACED_BY_SQL, {"new_id": new_id, "old_id": row["id"]})
        return RefreshSuccess(issued)

    # -- §4.4: el `UPDATE` atómico no encontró ningún `active` con ese hash. --

    async def _handle_non_active_presentation(
        self, connection: object, token_hash: bytes, now: datetime
    ) -> RefreshResult:
        row = (
            await connection.execute(
                _SELECT_REFRESH_TOKEN_BY_HASH_SQL, {"token_hash": token_hash}
            )
        ).mappings().first()
        if row is None:
            return RefreshRejected(REFRESH_TOKEN_INVALID)

        session_row = (
            await connection.execute(
                _SELECT_SESSION_FOR_REFRESH_SQL, {"session_id": row["session_id"]}
            )
        ).mappings().first()
        family_alive = _is_session_alive(session_row, now)

        if not family_alive:
            # Última fila de la tabla de §4.4: la familia ya está muerta por
            # otra vía (revocación previa, caducidad, cuenta desactivada).
            # "Nada que revocar": no se repite la escritura ni se registra
            # otro evento de seguridad por una presentación tardía.
            return _rejection_for_dead_session(session_row)

        if (
            row["status"] == "rotated"
            and row["used_at"] is not None
            and (now - row["used_at"]) <= timedelta(seconds=self._settings.grace_seconds)
        ):
            # Falsos positivos 1 y 2 de §4.5 (reintento del cliente, corte de
            # red tras rotar) y el 3 (la perdedora de una rotación
            # concurrente, que llega aquí precisamente por el `UPDATE`
            # atómico de arriba): los tres se resuelven igual, rotando el
            # `active` actual de la familia y devolviendo un par nuevo.
            return await self._grace_rotate(
                connection, session_id=row["session_id"], session_row=session_row, now=now
            )

        if row["status"] == "revoked" and row["revoke_reason"] == _REVOKE_REASON_EXPIRED:
            # §4.4 lo dice con todas las letras de este caso: "**no** es
            # reutilización". Un token que este mismo servicio cerró por
            # caducado y que su dueño vuelve a presentar es un cliente con una
            # credencial vieja, no un ladrón, y matarle la familia sería
            # echarlo por algo que hizo el reloj.
            #
            # Hoy este camino es inalcanzable, porque `login` y `refresh` fijan
            # `session.expires_at == refresh_token.expires_at` y el filtro de
            # familia viva corta antes. Pero esa invariante no está escrita en
            # ningún sitio ni la comprueba nada: basta un escritor futuro que
            # las desacople para convertir un reintento benigno en una
            # revocación de familia. Encontrado en la revisión de M4.
            return RefreshRejected(REFRESH_TOKEN_EXPIRED)

        # Reutilización real (§4.4): `rotated` fuera de la ventana de gracia,
        # o `revoked` por cualquier otro motivo con la familia todavía viva (no
        # debería ocurrir con la propia escritura de este servicio, que siempre
        # revoca sesión y tokens juntos -- pero si ocurriera por cualquier otra
        # vía, se trata exactamente igual: la familia entera muere).
        family_was_revoked_now = await self._revoke_family(
            connection,
            session_id=row["session_id"],
            now=now,
            reason=_REVOKE_REASON_REFRESH_REUSE,
        )
        if family_was_revoked_now:
            # Solo quien revoca la familia la audita: dos presentaciones
            # simultáneas del mismo token reutilizado pasan las dos el filtro
            # de "familia viva" de arriba, pero la segunda `UPDATE` no afecta
            # ninguna fila y no debe dejar una segunda entrada.
            await self._audit_refresh_reuse(connection, row["session_id"], session_row)
        # §4.4 punto 5: log estructurado, `user_id` y `session_id` y nada
        # más -- ni el token, ni su hash. Además de la entrada de auditoría
        # (ADR-0006 §13.5): el log es para quien opera, el rastro para quien
        # audita.
        logger.warning(
            "security.refresh_reuse_detected user_id=%s session_id=%s",
            session_row["user_id"],
            row["session_id"],
        )
        return RefreshRejected(SESSION_REVOKED)

    async def _grace_rotate(
        self,
        connection: object,
        *,
        session_id: UUID,
        session_row: RowMapping,
        now: datetime,
    ) -> RefreshResult:
        """Rota el `active` **actual** de la familia (§4.3): no el token que
        se presentó (ya `rotated`), sino el que lo sustituyó. Mismo
        `UPDATE` condicional que `_rotate`, para la misma garantía de
        atomicidad frente a dos gracias concurrentes de la misma familia.
        """
        active_row = None
        for _ in range(_GRACE_ROTATE_ATTEMPTS):
            active_row = (
                await connection.execute(
                    _ROTATE_ACTIVE_BY_SESSION_SQL, {"session_id": session_id, "now": now}
                )
            ).mappings().first()
            if active_row is not None:
                break
            # Cero filas no significa que la familia no tenga `active`:
            # significa que no lo tenía **en la instantánea de esta
            # sentencia**. Bajo READ COMMITTED cada sentencia toma la suya al
            # empezar, así que una rotación concurrente de la misma familia
            # con un token distinto deja esta sentencia esperando el bloqueo
            # del `active` viejo, y al obtenerlo ese token ya es `rotated`
            # mientras el nuevo todavía no es visible: no casa ninguno.
            # Repetir la sentencia toma una instantánea nueva, que ya ve al
            # sustituto. Reproducido 20 de 20 veces en la revisión de M4, y
            # el síntoma era el peor posible: un reintento honesto recibía
            # `session_revoked` y el cliente borraba su credencial (§4.5).
        if active_row is None:
            # Agotados los intentos. Ahora sí es un estado que no se sabe
            # explicar -- la invariante de esquema garantiza como mucho un
            # `active` por sesión y la sesión ya se comprobó viva. Defensivo:
            # no autenticar sin entender el estado, nunca fallar abierto.
            raise _RotationAborted(RefreshRejected(SESSION_REVOKED))

        if active_row["expires_at"] <= now:
            await connection.execute(
                _MARK_REFRESH_TOKEN_EXPIRED_SQL,
                {"id": active_row["id"], "now": now, "reason": _REVOKE_REASON_EXPIRED},
            )
            return RefreshRejected(REFRESH_TOKEN_EXPIRED)

        new_id, issued = await self._issue_new_pair(
            connection,
            session_id=session_id,
            remember_device=session_row["remember_device"],
            absolute_expires_at=session_row["absolute_expires_at"],
            now=now,
        )
        await connection.execute(
            _SET_REPLACED_BY_SQL, {"new_id": new_id, "old_id": active_row["id"]}
        )
        return RefreshSuccess(issued)

    async def _revoke_family(
        self, connection: object, *, session_id: UUID, now: datetime, reason: str
    ) -> bool:
        """§4.4 punto 1-4: revoca la sesión entera y todo su `refresh_token`
        que no esté ya `revoked`. Nunca toca otras sesiones del usuario: la
        familia es la sesión, no la cuenta.

        Devuelve `True` si esta llamada fue la que revocó la sesión.
        """
        revoked_session = await connection.execute(
            _REVOKE_SESSION_SQL, {"now": now, "reason": reason, "session_id": session_id}
        )
        await connection.execute(
            _REVOKE_FAMILY_TOKENS_SQL, {"now": now, "reason": reason, "session_id": session_id}
        )
        return revoked_session.rowcount > 0

    async def _audit_refresh_reuse(
        self, connection: object, session_id: UUID, session_row: RowMapping
    ) -> None:
        """ADR-0006 §13.5: actor `system`, el usuario afectado como objetivo.

        Tolerante (ver `audit/store.py`): la revocación es la respuesta a un
        posible robo de token y no se deshace porque falle su rastro.
        """
        async with best_effort_audit(connection, AuditAction.SECURITY_REFRESH_REUSE_DETECTED):
            await record(
                connection,
                AuditEntry(
                    action=AuditAction.SECURITY_REFRESH_REUSE_DETECTED,
                    outcome=AuditOutcome.SUCCEEDED,
                    actor=AuditActor.system(),
                    target_user=AuditTargetUser(
                        user_id=session_row["user_id"],
                        display_name=session_row["account_display_name"],
                        role=Role(session_row["account_role"]),
                    ),
                    resource=AuditResource(AuditResourceType.SESSION, session_id),
                    change_summary=ChangeSummary.empty(),
                ),
            )

    def _refresh_ttl(self, remember_device: bool) -> timedelta:
        if remember_device:
            return timedelta(days=self._settings.remembered_ttl_days)
        return timedelta(hours=self._settings.session_ttl_hours)

    async def _issue_new_pair(
        self,
        connection: object,
        *,
        session_id: UUID,
        remember_device: bool,
        absolute_expires_at: datetime,
        now: datetime,
    ) -> tuple[UUID, IssuedRefresh]:
        """Inserta el `refresh_token` nuevo, sustituye el access token de la
        sesión y recalcula `session.expires_at` (§4.2 pasos 3-5). Devuelve el
        `id` del nuevo `refresh_token` (para que quien llama fije
        `replaced_by` en el viejo) y el par en claro para la respuesta.
        """
        new_id = uuid.uuid4()
        secret = generate_refresh_secret()
        refresh_token_plain = build_refresh_token(session_id, secret)
        # §2.1 y §4.2 paso 5: la sesión entera muere en el mismo instante que
        # su refresh token vigente -- una sola fórmula, no dos criterios de
        # "cuándo muere" que puedan divergir.
        new_expires_at = min(now + self._refresh_ttl(remember_device), absolute_expires_at)

        access_token_plain = generate_access_token()
        access_token_expires_at = now + timedelta(seconds=self._access_token_ttl_seconds)

        await connection.execute(
            _INSERT_REFRESH_TOKEN_SQL,
            {
                "id": new_id,
                "session_id": session_id,
                "token_hash": hash_refresh_token(refresh_token_plain),
                "now": now,
                "expires_at": new_expires_at,
            },
        )
        await connection.execute(
            _UPDATE_SESSION_AFTER_ROTATION_SQL,
            {
                "access_token_hash": hash_access_token(access_token_plain),
                "access_token_expires_at": access_token_expires_at,
                "session_expires_at": new_expires_at,
                "now": now,
                "session_id": session_id,
            },
        )

        issued = IssuedRefresh(
            session_id=session_id,
            access_token=access_token_plain,
            access_token_expires_in=self._access_token_ttl_seconds,
            refresh_token=refresh_token_plain,
            refresh_expires_in=int((new_expires_at - now).total_seconds()),
        )
        return new_id, issued
