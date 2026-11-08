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
        ("GET", "/healthz"),
        # M21 S6: vuelve porque ya existe (`routes/lastfm_callback.py`).
        ("GET", "/api/v1/integrations/lastfm/callback"),
        # M24a-3 S4: vuelve porque ya existe (`routes/invitations_public.py`).
        ("POST", "/api/v1/invitations/preview"),
        # M24a-3 S5b: vuelve porque ya existe (`routes/auth_register.py`).
        ("POST", "/api/v1/auth/register"),
        # M24a-3 S7: página para quien aún no tiene la app (`routes/invite_page.py`).
        ("GET", "/invite/{code}"),
        # M24a-4 S2: canje del reset de credencial (`routes/auth_credential_reset.py`).
        ("POST", "/api/v1/auth/credential-reset/redeem"),
        # M24a-4 S4: página del enlace de reset; el código va en el fragmento (`routes/reset_page.py`).
        ("GET", "/reset"),
    }
)


# Los tres caminos que estaban aquí por adelantado -- `/auth/register`,
# `/invitations/preview` y el callback de Last.fm -- **se retiraron en M5**
# (§5.4). Los copiaba el ADR y ninguno existía todavía. El de Last.fm volvió en M21 S6
# `/invitations/preview` en M24a-3 S4, `/auth/register` en M24a-3 S5b y `/invite/{code}` en S7.
#
# El problema no era tenerlos de más: era que AT-4 y AT-6 eximen **por
# pertenencia a esta lista**, así que el día que alguien registrara una ruta
# en cualquiera de esos caminos habría quedado exenta de declarar capacidad y
# de exigir sesión, sin que nadie lo decidiera y sin que ninguna comprobación
# protestara. "Deniega por defecto" debe ser cierto, no una intención.
#
# Cada uno vuelve cuando se escriba su endpoint, que es cuando hay alguien
# que puede decidir si de verdad debe ser público. De M24a-3 ya no falta ninguno.
