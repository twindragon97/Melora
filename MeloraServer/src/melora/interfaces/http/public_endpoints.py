"""Lista cerrada de endpoints públicos (ADR-0011 §6, heredada de ADR-0006 §11).

Esta lista es una copia fiel de la tabla de ADR-0011 §6, no solo de lo que
M1 implementa: el contrato ya la cierra, y ampliarla exige una revisión de
ese ADR, no un cambio de código suelto. AT-4 (`capability_audit.py`) la usa
para eximir de la declaración de capacidad exactamente a estas rutas y a
ninguna otra.
"""

from __future__ import annotations

PUBLIC_ENDPOINTS: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/api/v1/server"),
        ("POST", "/api/v1/auth/login"),
        ("POST", "/api/v1/auth/refresh"),
        ("POST", "/api/v1/auth/register"),
        ("POST", "/api/v1/invitations/preview"),
        ("GET", "/api/v1/integrations/lastfm/callback"),
        ("GET", "/healthz"),
    }
)
