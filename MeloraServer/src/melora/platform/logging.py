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


_REDACTED = "<redactado>"


class MediaTicketRedactionFilter(logging.Filter):
    """Tapa la query entera de la línea de petición del log de acceso.

    El MediaTicket viaja en la URL (ADR-0006 §9) y Uvicorn registra la ruta
    **con su query**: sin esto, cada reproducción dejaría una credencial viva,
    válida hasta 6 h, en los logs. Se tapa en el filtro y no se desactiva el log
    de acceso porque este sigue siendo útil para el operador.

    También viaja ahí `q`, el texto que el usuario busca (M7 S14), que es privado.
    Se sustituye **todo lo que sigue al primer `?`** y no parámetros concretos:
    Uvicorn registra la query en crudo, sin decodificar, así que `%71=` o
    `%74icket=` esquivan cualquier regex por nombre, y una comilla sin codificar
    cortaba la redacción. La ruta, el método y el estado se conservan.

    El registro de Uvicorn lleva `(cliente, método, ruta, versión, estado)` en
    `args`; la ruta es el tercero. Se sustituye ahí, no en el mensaje ya
    formateado, para que ningún formateador posterior vea el valor.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            path, separator, _query = args[2].partition("?")
            if separator:
                record.args = (*args[:2], f"{path}?{_REDACTED}", *args[3:])
        return True
