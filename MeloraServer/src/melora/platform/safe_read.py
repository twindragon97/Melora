"""Lectura endurecida de ficheros pequenos en directorios que alguien mas puede escribir.

Un nombre plantado en un volumen compartido (un enlace, una FIFO, un fichero enorme) no puede colgar un proceso ni
agotar la memoria. Este modulo es el UNICO camino de lectura para esos ficheros: antes habia una copia del patron en
cada modulo que lo necesitaba, y endurecer una copia dejando otra fue el defecto que cerro D-396.

Tres piezas:

* `open_regular_file_descriptor`: abre un fichero corriente y devuelve el descriptor, para recorrerlo sin tope.
* `read_regular_file_capped`: lee como mucho `limit + 1` bytes de un fichero corriente.
* `path_presence`: dice si hay algo con ese nombre, con tres valores (`True`, `False`, `None`).

Las excepciones que lanza son de este modulo (o `OSError`); cada llamador las traduce a la suya.
Todo es E/S sincrona; este modulo no importa `asyncio` a proposito.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

_O_BINARY = getattr(os, "O_BINARY", 0)


class NotARegularFileError(Exception):
    """El nombre existe pero no es un fichero corriente (enlace, FIFO, directorio...)."""


def open_regular_file_descriptor(path: Path) -> int:
    """Abre un fichero corriente SOLO LECTURA y devuelve el descriptor, para que el llamador lo recorra sin tope
    (ficheros de crecimiento ilimitado, que `read_regular_file_capped` no puede leer). El llamador cierra el descriptor.

    Mismas defensas que el lector con tope: `lstat` antes de abrir (una FIFO bloquea en el `open`), `O_NOFOLLOW` y
    `O_NONBLOCK` donde existen y `fstat` del descriptor abierto. Lanza `FileNotFoundError` si no existe y
    `NotARegularFileError` si no es un fichero corriente; el descriptor nunca se filtra."""
    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise NotARegularFileError
    flags = os.O_RDONLY | _O_BINARY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise NotARegularFileError
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def read_regular_file_capped(path: Path, limit: int) -> bytes | None:
    """Lee como mucho `limit + 1` bytes de un fichero corriente, o devuelve `None` si no existe. Quien reciba
    `limit + 1` bytes sabe que el fichero superaba el tope: este lector NO decide que hacer con eso.

    `lstat` ANTES de abrir: una FIFO bloquea en el `open()`, no en el `read`, asi que un tope de tamano no basta. El
    `open` lleva ademas `O_NOFOLLOW` y `O_NONBLOCK` (donde existen) y se vuelve a comprobar con `fstat`, por si el
    nombre se cambia entre la comprobacion y la apertura. Lanza `NotARegularFileError` si no es un fichero corriente;
    los errores de E/S salen tal cual."""
    try:
        descriptor = open_regular_file_descriptor(path)
    except FileNotFoundError:
        return None
    try:
        handle = os.fdopen(descriptor, "rb")
    except BaseException:
        # `io.open` NO cierra el descriptor si falla al construir el `FileIO` sobre el (sin esto se filtra), pero SI lo
        # cierra si falla despues de crearlo (con `buffering<0`, que es lo que usa `os.fdopen(fd, "rb")`, el
        # `isatty()` que `io.open` consulta, o un `MemoryError` al construir el buffer). En ese
        # segundo caso el `os.close` es un segundo cierre, y hace dos danos distintos. El `OSError` taparia la
        # excepcion verdadera, y de eso protege tragarlo: lo que sale es siempre la original, porque el `raise` de
        # abajo es incondicional. Lo que NO arregla tragarlo es el otro: si otro hilo ya reutilizo el numero, el
        # cierre del descriptor ajeno ocurre igual y con exito. Queda como RIESGO RESIDUAL, sin acotar: este lector
        # lo alcanza tambien el proceso de `api` en un hilo del pool (`asyncio.to_thread`), asi que no vale decir
        # que no hay hilos. Lo que lo hace improbable es que el fallo posterior de `io.open` casi no ocurre.
        # NO es por un cambio de tipo del fichero: el descriptor ya se comprobo con `fstat` y un descriptor no
        # cambia de tipo.
        try:
            os.close(descriptor)
        except OSError:
            pass
        raise
    with handle:
        return handle.read(limit + 1)


def path_presence(path: Path) -> bool | None:
    """`True` si hay algo con ese nombre (un enlace colgante cuenta), `False` si no, `None` si no se pudo determinar.
    Solo `FileNotFoundError` significa ausente; cualquier otro `OSError` es «no se sabe». Sustituye a
    `os.path.lexists`, que devuelve `False` ante CUALQUIER `OSError` (EACCES en un directorio ilegible) y por tanto
    fallaba abierto."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return None
    return True
