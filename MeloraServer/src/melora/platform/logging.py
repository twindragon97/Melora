"""Configuración de logging del proceso.

Regla de seguridad: nunca se registran credenciales ni cadenas de conexión
completas (`.claude/rules/security.md`). Los mensajes de este módulo y de
quienes lo usan describen host/puerto/base de datos, nunca usuario ni
contraseña.
"""

from __future__ import annotations

import logging
import sys

_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def configure_logging(level: str = "INFO") -> None:
    """Configura el logging raíz del proceso una sola vez por entrypoint."""
    numeric_level = getattr(logging, level.upper(), None)
    if not isinstance(numeric_level, int):
        raise ValueError(f"Nivel de log desconocido: {level!r}")

    root = logging.getLogger()
    root.setLevel(numeric_level)
    root.handlers.clear()

    handler = logging.StreamHandler(stream=sys.stdout)
    handler.setFormatter(logging.Formatter(_LOG_FORMAT))
    root.addHandler(handler)
