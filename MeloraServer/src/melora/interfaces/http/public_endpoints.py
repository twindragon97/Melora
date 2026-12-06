"""Lista cerrada de endpoints públicos.

Ampliarla exige una decisión explícita sobre el contrato, no un cambio de
código suelto. AT-4 (`capability_audit.py`) la usa para eximir de la
declaración de capacidad exactamente a estas rutas y a ninguna otra.
"""

from __future__ import annotations

PUBLIC_ENDPOINTS: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/api/v1/server"),
        ("POST", "/api/v1/auth/login"),
        ("POST", "/api/v1/auth/refresh"),
        ("GET", "/healthz"),
        # Callback de Last.fm (`routes/lastfm_callback.py`).
        ("GET", "/api/v1/integrations/lastfm/callback"),
        # Vista previa de una invitación (`routes/invitations_public.py`).
        ("POST", "/api/v1/invitations/preview"),
        # Registro con invitación (`routes/auth_register.py`).
        ("POST", "/api/v1/auth/register"),
        # Página para quien aún no tiene la app (`routes/invite_page.py`).
        ("GET", "/invite/{code}"),
        # Canje del reset de credencial (`routes/auth_credential_reset.py`).
        ("POST", "/api/v1/auth/credential-reset/redeem"),
        # Página del enlace de reset; el código va en el fragmento (`routes/reset_page.py`).
        ("GET", "/reset"),
    }
)


# Un camino solo entra en la lista cuando existe su endpoint. AT-4 y AT-6
# eximen **por pertenencia a esta lista**, así que un camino listado por
# adelantado dejaría exenta de declarar capacidad y de exigir sesión a la
# primera ruta que se registrara ahí, sin que nadie lo decidiera y sin que
# ninguna comprobación protestara. "Deniega por defecto" debe ser cierto, no
# una intención. Al escribir el endpoint, quien lo hace decide si de verdad
# debe ser público.
