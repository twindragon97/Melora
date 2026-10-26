"""Registro de interés por sesión en carátulas (M27 S11b, spec §1.10).

Dice qué sesión espera el cambio de qué carátula, para que el *hub* mande `artwork.changed`
**sólo** a los streams que lo anotaron (D-46/D-47/D-83: el interés de una sesión nunca provoca
un evento a otra sesión ni a otro usuario, ni siquiera a otra sesión del mismo usuario).

Vive en la memoria de la instancia: hay un solo proceso (§0), no hace falta tabla. Tras un
reinicio se pierde y el cliente lo recupera al reabrir el stream (R-M4), porque la renovación
vuelve a anotar.

Cada anotación dura `INTEREST_TTL_SECONDS` y cada sesión guarda como mucho
`MAX_INTERESTS_PER_SESSION` ids (se descartan los más antiguos). Anotar de nuevo refresca y
mueve el id al final, así que el orden de inserción es también el de caducidad y basta podar
por el principio.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from uuid import UUID

# 1800: un `V` se sirve sin ticket, nada refresca su interés, y vaciar el carril del relleno tarda ~1000 s (D-252, H2).
INTEREST_TTL_SECONDS = 1800.0
MAX_INTERESTS_PER_SESSION = 2000


def needs_interest(state: str, blurhash: str | None) -> bool:
    """Si una carátula servida con ese estado merece anotarse: aún `pending` o sin BlurHash.

    `unavailable` es definitivo: no va a cambiar, no se anota.
    """
    if state == "unavailable":
        return False
    return state == "pending" or blurhash is None


class ArtworkInterest:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        ttl_seconds: float = INTEREST_TTL_SECONDS,
        max_per_session: int = MAX_INTERESTS_PER_SESSION,
    ) -> None:
        self._clock = clock
        self._ttl_seconds = ttl_seconds
        self._max_per_session = max_per_session
        #: `sesión -> {id de carátula -> instante de caducidad}`, en orden de anotación.
        self._by_session: dict[UUID, dict[UUID, float]] = {}

    def register(self, session_id: UUID, artwork_ids: Iterable[UUID]) -> None:
        interests = self._by_session.setdefault(session_id, {})
        expires_at = self._clock() + self._ttl_seconds
        for artwork_id in artwork_ids:
            interests.pop(artwork_id, None)
            interests[artwork_id] = expires_at
        while len(interests) > self._max_per_session:
            del interests[next(iter(interests))]
        self._prune(session_id, interests)

    def forget(self, session_id: UUID, artwork_ids: Iterable[UUID]) -> None:
        interests = self._by_session.get(session_id)
        if interests is None:
            return
        for artwork_id in artwork_ids:
            interests.pop(artwork_id, None)
        if not interests:
            del self._by_session[session_id]

    def sessions_matching(self, artwork_ids: Iterable[UUID]) -> dict[UUID, set[UUID]]:
        """`sesión -> ids de entre los pedidos que esa sesión tiene anotados` (sin caducar)."""
        wanted = set(artwork_ids)
        matches: dict[UUID, set[UUID]] = {}
        for session_id, interests in tuple(self._by_session.items()):
            self._prune(session_id, interests)
            matched = wanted.intersection(interests)
            if matched:
                matches[session_id] = matched
        return matches

    def count(self, session_id: UUID) -> int:
        interests = self._by_session.get(session_id)
        if interests is None:
            return 0
        self._prune(session_id, interests)
        return len(interests)

    def _prune(self, session_id: UUID, interests: dict[UUID, float]) -> None:
        now = self._clock()
        while interests:
            oldest = next(iter(interests))
            if interests[oldest] > now:
                break
            del interests[oldest]
        if not interests:
            self._by_session.pop(session_id, None)
