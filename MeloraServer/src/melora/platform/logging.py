"""Configuración de logging del proceso.

Regla de seguridad: nunca se registran credenciales ni cadenas de conexión
completas (`.claude/rules/security.md`). Los mensajes de este módulo y de
quienes lo usan describen host/puerto/base de datos, nunca usuario ni
contraseña.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import sys
from urllib.parse import unquote

_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
_QUIET_LIBRARIES = ("httpx", "httpcore")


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
    # En DEBUG estas librerías registran la URL de cada petición, y la de Last.fm lleva `api_key` y `sk`.
    for noisy_library in _QUIET_LIBRARIES:
        logging.getLogger(noisy_library).setLevel(logging.WARNING)


_REDACTED = "<redactado>"

# El identificador del álbum o artista externo viaja en la ruta: abrirlo es
# actividad personal, igual que `q`. `/genres/{genre}` no se toca (categorías públicas).
# El álbum externo es `GET /albums/ytm:{browse_id}` (vista única); Uvicorn cita la ruta,
# así que los dos puntos pueden llegar como `%3A`. Un álbum por UUID del catálogo se
# registra en claro como antes: es un identificador compartido del catálogo, no una
# búsqueda en el proveedor, y no delata nada que el catálogo no tenga ya.
# `/external/albums/` ya no existe como ruta, pero se queda en la expresion mientras haya
# clientes antiguos instalados: su peticion da 404 y el browse id se registraria en claro.
_EXTERNAL_PAGE_PATH = re.compile(
    r"^(/api/v1/external/(?:artists|albums)/|/api/v1/albums/ytm(?::|%3[Aa])).+", re.DOTALL
)


_INVITE_SEGMENT = re.compile(r"(?:^|/)invite[/;]")
_MAX_DECODE_PASSES = 5


_RESET_SEGMENT = re.compile(r"(?:^|/)reset[/;]")


def _decoded_lowercase(path: str) -> str:
    decoded = path
    for _ in range(_MAX_DECODE_PASSES):
        next_decoded = unquote(decoded)
        if next_decoded == decoded:
            break
        decoded = next_decoded
    return decoded.lower()


def _is_invite_path(path: str) -> bool:
    """Decide sobre la ruta decodificada y en minúsculas, porque es la que el enrutador acaba viendo.

    `/invite%2Fcódigo` y `/%69nvite/código` llegan a la ruta `/invite/{code}`; `/INVITE/…` da 404
    pero también se registra. Se decodifica hasta que no cambie (doble codificación) y el segmento
    `invite` cuenta en cualquier posición: con `MELORA_PUBLIC_URL` en un subdirectorio, un proxy que
    no quita el prefijo deja `/melora/invite/CÓDIGO` en el log de acceso como 404. Redactar de más
    un 404 no cuesta nada; `/invitations/…` es otro segmento y no se toca.
    """
    return _INVITE_SEGMENT.search(_decoded_lowercase(path)) is not None


def _is_reset_path(path: str) -> bool:
    """Igual que `_is_invite_path` para `/reset/…`. `/reset` a secas no lleva secreto (va en el
    fragmento, que el navegador no envía) y no se toca; `/reset/…` no es una ruta, pero quien
    pone el código en la ruta lo dejaría en claro en el registro del 404."""
    return _RESET_SEGMENT.search(_decoded_lowercase(path)) is not None


def redact_external_page_path(path: str) -> str:
    """Tapa el identificador de las páginas externas y el código de `/invite/` y `/reset/` en una ruta a registrar."""
    if _is_invite_path(path):
        return f"/invite/{_REDACTED}"
    if _is_reset_path(path):
        return f"/reset/{_REDACTED}"
    return _EXTERNAL_PAGE_PATH.sub(rf"\1{_REDACTED}", path)


_NOT_AN_IP = "?"
_IPV4_PREFIX_LENGTH = 24
_IPV6_PREFIX_LENGTH = 48


def _client_network(client: str) -> str:
    """Reduce el cliente `host:puerto` de Uvicorn a su red, sin la IP ni el puerto.

    Uvicorn lo da como `"%s:%d" % client`, así que una IPv6 sale sin corchetes (`::1:5000`) y
    solo el último `:` separa el puerto. Detrás de un proxy el host puede no ser una IP (texto
    reenviado tal cual): se sustituye por un marcador fijo en vez de escribirlo.
    """
    if not client:
        return client
    host, _separator, port = client.rpartition(":")
    if not port.isascii() or not port.isdecimal():
        return _NOT_AN_IP
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return _NOT_AN_IP
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    # Por entero y con la clase explícita: una IPv6 con zona (`fe80::1%eth0`) no admite `/prefijo`
    # en texto, y `ip_network` tomaría `::1` como IPv4 si se le da el entero sin más.
    if isinstance(address, ipaddress.IPv4Address):
        return str(ipaddress.IPv4Network((int(address), _IPV4_PREFIX_LENGTH), strict=False))
    return str(ipaddress.IPv6Network((int(address), _IPV6_PREFIX_LENGTH), strict=False))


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

    El cliente (el primero) se reduce a su red, /24 en IPv4 y /48 en IPv6, y sin puerto:
    la IP completa no llega al registro.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            path, separator, _query = args[2].partition("?")
            path = redact_external_page_path(path)
            if separator:
                path = f"{path}?{_REDACTED}"
            client = _client_network(args[0]) if isinstance(args[0], str) else args[0]
            if path != args[2] or client != args[0]:
                record.args = (client, args[1], path, *args[3:])
        return True
