"""Configuración de logging del proceso.

Regla de seguridad: nunca se registran credenciales ni cadenas de conexión
completas (`.claude/rules/security.md`). Los mensajes de este módulo y de
quienes lo usan describen host/puerto/base de datos, nunca usuario ni
contraseña.
"""

from __future__ import annotations

import logging
import re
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


# `q` es el texto que el usuario busca (M7 S14): privado, y Uvicorn lo registra
# en la línea de petición igual que el ticket. Se tapa con el mismo filtro.
_TICKET_QUERY_PARAMETER = re.compile(r"([?&](?:ticket|q)=)[^&\s\"]*")
_REDACTED = "<redactado>"


def _keep_name_redact_value(match: re.Match[str]) -> str:
    return match.group(1) + _REDACTED


class MediaTicketRedactionFilter(logging.Filter):
    """Tapa el valor de `ticket=` en la línea de petición del log de acceso.

    El MediaTicket viaja en la URL (ADR-0006 §9) y Uvicorn registra la ruta
    **con su query**: sin esto, cada reproducción dejaría una credencial viva,
    válida hasta 6 h, en los logs. Se tapa en el filtro y no se desactiva el log
    de acceso porque este sigue siendo útil para el operador.

    El registro de Uvicorn lleva `(cliente, método, ruta, versión, estado)` en
    `args`; la ruta es el tercero. Se sustituye ahí, no en el mensaje ya
    formateado, para que ningún formateador posterior vea el valor.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            redacted = _TICKET_QUERY_PARAMETER.sub(_keep_name_redact_value, args[2])
            record.args = (*args[:2], redacted, *args[3:])
        return True
