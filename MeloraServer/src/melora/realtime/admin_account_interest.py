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
        #: Contador monotónico de anotaciones. No es el reloj: dos anotaciones pueden compartir instante
        #: (el reloj de Windows es grueso) y un empate haría perder a una sesión su primera foto.
        self._generation = 0
        #: `sesión -> testigo de su anotación viva`.
        self._witness_of: dict[UUID, int] = {}

    def generation(self) -> int:
        """Testigo de la última anotación hecha; el hub lo toma al empezar una lectura."""
        return self._generation

    def noted_generation(self, session_id: UUID) -> int | None:
        """Testigo de la anotación viva de la sesión, o `None` si no la hay."""
        if session_id not in self._by_session:
            return None
        return self._witness_of.get(session_id)

    def register(self, session_id: UUID, actor_user_id: UUID, account_id: UUID) -> int:
        """Anota el interés y devuelve el testigo de **esta** anotación (para `forget_session_if`)."""
        self._by_session[session_id] = (actor_user_id, account_id, self._clock() + self._ttl_seconds)
        self._generation += 1
        self._witness_of[session_id] = self._generation
        return self._generation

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

    def forget_session_if(self, session_id: UUID, witness: int) -> None:
        """Olvida la sesión solo si su anotación viva es la que devolvió `register` con ese testigo.

        Para el olvido de una petición que falla: si entretanto la misma sesión anotó otra cosa (otra
        cuenta, o la misma cuenta de nuevo), esa anotación más nueva no es de la petición que falla.
        """
        if session_id in self._by_session and self._witness_of.get(session_id) == witness:
            del self._by_session[session_id]

    def clear(self) -> None:
        self._by_session.clear()
        self._witness_of.clear()

    def _prune(self) -> None:
        now = self._clock()
        expired = [session_id for session_id, (_, _, expires_at) in self._by_session.items() if expires_at <= now]
        for session_id in expired:
            del self._by_session[session_id]
        # Los testigos de sesiones olvidadas (forget_*) se barren aquí para no acumularse.
        for session_id in [key for key in self._witness_of if key not in self._by_session]:
            del self._witness_of[session_id]
