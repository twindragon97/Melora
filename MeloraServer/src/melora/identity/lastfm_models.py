"""Estados del vínculo con Last.fm (M21, ADR-0033 punto 4).

Cada enum tiene su tupla literal gemela en la migración `0044`
(`_LASTFM_LINK_STATUSES`, `_LASTFM_PENDING_OUTCOMES`), que fija el `CHECK`;
`tests/architecture/test_enums_match_check_constraints.py` comprueba que Python no
produce ningún valor que el esquema rechace.
"""

from __future__ import annotations

from enum import StrEnum


class LastFmLinkStatus(StrEnum):
    """Estado de un vínculo vigente. «No vinculado» es la ausencia de fila."""

    LINKED = "linked"
    AUTH_ERROR = "auth_error"


class LastFmPendingOutcome(StrEnum):
    """Desenlace terminal de una vinculación en curso (DM-3); `NULL` en la base = viva."""

    EXPIRED = "expired"
    ALREADY_LINKED_ELSEWHERE = "already_linked_elsewhere"
    REJECTED = "rejected"
    PROVIDER_ERROR = "provider_error"
