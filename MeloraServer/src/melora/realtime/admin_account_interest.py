"""Registro de interés de admin en la ficha de una cuenta de la cola (M24c-4 S5b, spec m24c-downloads §4.2).

Hermano de `AdminQueueInterest`: dice qué sesiones de admin esperan los eventos de **una cuenta
concreta**. Lo anota `GET /admin/downloads/queue/accounts/{user_id}` (tras pasar el permiso) y lo
consumirá el hub de admin (S5c).

Una sesión mira una sola cuenta a la vez: anotar otra reemplaza la anterior. Vive en la memoria de la
instancia; cada anotación dura `ADMIN_ACCOUNT_INTEREST_TTL_SECONDS` y caduca sola.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from uuid import UUID

ADMIN_ACCOUNT_INTEREST_TTL_SECONDS = 90.0


class AdminAccountInterest:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        ttl_seconds: float = ADMIN_ACCOUNT_INTEREST_TTL_SECONDS,
    ) -> None:
        self._clock = clock
        self._ttl_seconds = ttl_seconds
        #: `sesión -> (admin que mira, cuenta mirada, instante de caducidad)`.
        self._by_session: dict[UUID, tuple[UUID, UUID, float]] = {}
        #: `sesión -> instante (reloj monotónico) de su última anotación`.
        self._noted_at: dict[UUID, float] = {}

    def now(self) -> float:
        """El instante según el reloj del registro; el hub lo usa para comparar con `noted_at`."""
        return self._clock()

    def noted_at(self, session_id: UUID) -> float | None:
        """Instante de la última anotación de la sesión, o `None` si no la hay."""
        if session_id not in self._by_session:
            return None
        return self._noted_at.get(session_id)

    def register(self, session_id: UUID, actor_user_id: UUID, account_id: UUID) -> None:
        now = self._clock()
        self._by_session[session_id] = (actor_user_id, account_id, now + self._ttl_seconds)
        self._noted_at[session_id] = now

    def sessions_for(self, account_id: UUID) -> dict[UUID, UUID]:
        """`sesión -> admin` de las anotaciones vivas sobre esa cuenta; poda las caducadas."""
        self._prune()
        return {
            session_id: actor
            for session_id, (actor, watched, _) in self._by_session.items()
            if watched == account_id
        }

    def watched_accounts(self) -> set[UUID]:
        """Las cuentas con alguna anotación viva; poda las caducadas."""
        self._prune()
        return {watched for _, watched, _ in self._by_session.values()}

    def forget_user(self, actor_user_id: UUID) -> None:
        """Olvida las sesiones del admin `actor_user_id` (no las de quien es mirado)."""
        owned = [session_id for session_id, (actor, _, _) in self._by_session.items() if actor == actor_user_id]
        for session_id in owned:
            del self._by_session[session_id]

    def forget_session(self, session_id: UUID) -> None:
        self._by_session.pop(session_id, None)

    def forget_session_if(self, session_id: UUID, account_id: UUID) -> None:
        """Olvida la sesión solo si sigue mirando `account_id`.

        Para el olvido de una petición que falla: si entretanto la misma sesión anotó otra cuenta (el
        admin toca joel y enseguida marta), esa anotación más nueva no es de la petición que falla.
        """
        entry = self._by_session.get(session_id)
        if entry is not None and entry[1] == account_id:
            del self._by_session[session_id]

    def clear(self) -> None:
        self._by_session.clear()

    def _prune(self) -> None:
        now = self._clock()
        expired = [session_id for session_id, (_, _, expires_at) in self._by_session.items() if expires_at <= now]
        for session_id in expired:
            del self._by_session[session_id]
        # Las instantáneas de sesiones olvidadas (forget_*) se barren aquí para no acumularse.
        for session_id in [key for key in self._noted_at if key not in self._by_session]:
            del self._noted_at[session_id]
