"""Marca de agua `lastfm-last-purge` y marcador `lastfm-purge-pending` de Last.fm.

Las cachés compartidas de Last.fm (artistas con similares, etiquetas, canciones top, duraciones, memoria de
candidatos y su contabilidad) no son de ningun usuario, asi que `purge-data` no deja linea de diario por ellas y una
copia anterior al purgado las devuelve en silencio.

**Decision del owner (2026-11-23):** avisar al restaurar y que el operador vuelva a purgar a mano. Eso es lo unico
que decidio el owner. Que el aviso se resuelva **sin tipo de diario nuevo y sin migracion** es decision de diseno
del orquestador: un tipo nuevo obliga a migracion (los tipos viven en un CHECK), y eso meteria otra migracion en la
base del owner por un aviso. `m25-p7-plan.md` §2.2 explica por que ninguna de estas dos cosas vive en la base.

* **Marca de agua** (`lastfm-last-purge`): el purgado de instancia escribe aqui su fecha UTC. Vive en el directorio de
  instancia, que una restauracion no se lleva. Quien restaura compara esa fecha con la hora de la copia: si el
  ultimo purgado es posterior, la copia devolvio cachés que ya se habian borrado. Es la UNICA entrada del detector
  (la linea de diario `external_account_unlinked` no sirve: tambien la escribe la desvinculacion normal de un
  usuario), asi que sus fallos NO se toleran: la excepcion sale y decide el llamador.
* **Marcador** (`lastfm-purge-pending`): el aviso persistente para el operador. Lo escribe la restauracion cuando la
  marca de agua es posterior a la copia y lo borra `purge-data` al terminar. Es un aviso: sus fallos se registran y
  no se propagan. Conserva la fecha de la primera deteccion. Tiene dos textos: el prescriptivo (purgado posterior
  comprobado) y el de «no se pudo determinar» (no ordena borrar), que es lo que se escribe cuando la comparacion
  no es posible: nunca hay silencio y nunca una orden ciega de destruir.
* Ningun fichero lleva `user_id`, seudonimo ni digest.

Todo aqui es E/S sincrona (`fsync` incluido). Quien llame desde codigo async debe mandarlo a un hilo
(`asyncio.to_thread`); este modulo no importa `asyncio` a proposito.
"""

from __future__ import annotations

import logging
import os
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

logger = logging.getLogger(__name__)

PURGE_PENDING_MARKER_NAME = "lastfm-purge-pending"
LAST_PURGE_WATERMARK_NAME = "lastfm-last-purge"
# Sin `--yes`: ese flag se salta la explicacion del alcance (vinculos, `sk`, outbox de scrobbles, loves y
# recomendaciones de TODOS los usuarios), que es lo unico que le dice al operador que el comando es destructivo.
PURGE_COMMAND = "melora lastfm purge-data"

# Holgura, y no cero, para la fecha de la marca: el reloj de la maquina puede ir ligeramente adelantado (NTP sin
# sincronizar, una VM recien restaurada) y una marca escrita asi es legitima. Lo que se rechaza es una fecha mucho
# mas alla del presente (`2099-...`), que se trata como marca ilegible.
# El valor ya no es critico: «ilegible» no calla, escribe un aviso de «no se pudo determinar» que NO ordena borrar
# (`write_purge_undetermined_marker`). Una holgura grande dejaria que una marca absurda cuente como purgado posterior
# y empuje al operador a un borrado de instancia; una pequeña, cuanto mas pequeña mas casos caen en la rama del
# aviso no prescriptivo (por ejemplo, un salto del reloj hacia atras entre el purgado y la restauracion). Ninguna de
# las dos direcciones deja la obligacion de avisar sin cumplir ni ordena borrar a ciegas.
WATERMARK_FUTURE_TOLERANCE = timedelta(minutes=5)

_FILE_MODE = 0o600
_O_BINARY = getattr(os, "O_BINARY", 0)


class UnreadableWatermarkError(Exception):
    """La marca de agua existe pero no se puede interpretar.

    No se devuelve `None`: eso diria "nunca se purgo", que es falso y silenciaria la obligacion de avisar. El
    llamador debe tratarlo como "puede que haya un purgado posterior a la copia": escribir el aviso de «no se pudo
    determinar» (`write_purge_undetermined_marker`), nunca callar y nunca ordenar borrar a ciegas.
    El mensaje es un texto fijo, sin contenido de la marca: el llamador puede escribirlo en el aviso.
    """


def _fsync_directory(directory: Path) -> None:
    """`fsync` del directorio, para que la entrada recien creada sobreviva a un corte. Windows no permite abrir un
    directorio con `os.open`, y alli NTFS no ofrece esta garantia: se omite."""
    if os.name == "nt":
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def write_last_purge_watermark(instance_directory: Path, purged_at: datetime | None = None) -> None:
    """Escribe la fecha UTC del ultimo purgado, SOBRESCRIBIENDO la anterior (importa la ultima vez, al reves que el
    marcador). Atomica (temporal + `os.replace`), 0600, con `fsync` del fichero y del directorio. Si falla, la
    excepcion sale."""
    moment = purged_at or datetime.now(UTC)
    if moment.tzinfo is None:
        raise ValueError("purged_at debe llevar zona horaria")
    watermark = instance_directory / LAST_PURGE_WATERMARK_NAME
    temporary = watermark.with_name(f".{watermark.name}.{secrets.token_hex(8)}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, _FILE_MODE)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(f"{moment.astimezone(UTC).isoformat()}\n".encode())
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, watermark)
    finally:
        temporary.unlink(missing_ok=True)
    _fsync_directory(instance_directory)


def read_last_purge_watermark(instance_directory: Path) -> datetime | None:
    """Fecha UTC (con zona) del ultimo purgado, o `None` si no hay marca (nunca se purgo). Si el contenido no se
    puede interpretar lanza `UnreadableWatermarkError`; los errores de E/S (permisos...) salen tal cual."""
    try:
        raw = (instance_directory / LAST_PURGE_WATERMARK_NAME).read_bytes()
    except FileNotFoundError:
        return None
    try:
        parsed = datetime.fromisoformat(raw.decode("utf-8").strip())
    except ValueError as error:  # UnicodeDecodeError es ValueError
        raise UnreadableWatermarkError("la marca de agua del ultimo purgado no es una fecha valida") from error
    if parsed.tzinfo is None:
        raise UnreadableWatermarkError("la marca de agua del ultimo purgado no lleva zona horaria")
    if parsed > datetime.now(UTC) + WATERMARK_FUTURE_TOLERANCE:
        raise UnreadableWatermarkError("la marca de agua del ultimo purgado esta en el futuro")
    return parsed.astimezone(UTC)


def write_purge_pending_marker(
    instance_directory: Path,
    *,
    backup_taken_at: datetime,
    last_purge_at: datetime,
    now: datetime | None = None,
) -> bool:
    """Escribe el marcador, modo 0600. Devuelve `False` si no se escribio: ya existia (se deja intacto, conserva la
    fecha de la primera deteccion), o hubo un fallo, que se registra y no se propaga (es un aviso)."""
    detected = (now or datetime.now(UTC)).isoformat()
    content = (
        "Purgado de datos de Last.fm pendiente (ToS 9.3)\n"
        f"detectado: {detected}\n"
        f"copia restaurada tomada: {backup_taken_at.astimezone(UTC).isoformat()}\n"
        f"ultimo purgado de esta instancia: {last_purge_at.astimezone(UTC).isoformat()}\n"
        "\n"
        "La copia restaurada es anterior al ultimo purgado de datos de Last.fm de esta instancia. Las cachés\n"
        "compartidas de Last.fm (artistas y sus similares, etiquetas, canciones top, duraciones, memoria de\n"
        "candidatos y su contabilidad) no dejan linea en el diario y han vuelto con la copia.\n"
        "\n"
        f"Ejecuta: {PURGE_COMMAND}\n"
        "Lee la explicacion del alcance antes de confirmar. Ese comando borra este fichero al terminar.\n"
        "No lo borres a mano.\n"
    )
    return _create_marker_file(instance_directory, content)


def write_purge_undetermined_marker(
    instance_directory: Path,
    *,
    reason: str,
    backup_taken_at: datetime | None,
    now: datetime | None = None,
) -> bool:
    """Escribe el marcador cuando NO se pudo determinar si la copia es anterior a un purgado. Misma ruta, modo y
    reglas que `write_purge_pending_marker` (no pisa uno existente, no propaga fallos), pero el texto NO ordena
    borrar: la obligacion de avisar se cumple sin empujar al operador a un comando destructivo de toda la instancia
    por una marca que puede ser ilegible o falsa. `reason` es un texto fijo del llamador, nunca el contenido de la
    marca. `backup_taken_at` es `None` si la fecha de la copia es la que no se pudo leer."""
    detected = (now or datetime.now(UTC)).isoformat()
    taken = backup_taken_at.astimezone(UTC).isoformat() if backup_taken_at is not None else "no se pudo leer"
    content = (
        "Purgado de datos de Last.fm: NO SE PUDO DETERMINAR si hace falta (ToS 9.3)\n"
        f"detectado: {detected}\n"
        f"copia restaurada tomada: {taken}\n"
        f"motivo: {reason}\n"
        "\n"
        "Al restaurar no se pudo comparar la fecha de la copia con la del ultimo purgado de datos de Last.fm de\n"
        "esta instancia, asi que no se sabe si las cachés compartidas de Last.fm que han vuelto con la copia\n"
        "ya se habian purgado. Este aviso NO significa que haya un purgado pendiente.\n"
        "\n"
        "Que mirar: si has purgado datos de Last.fm en esta instancia despues de la fecha de esa copia, y la\n"
        f"fecha del fichero {LAST_PURGE_WATERMARK_NAME} de este directorio (si existe).\n"
        f"Solo si confirmas que si hubo un purgado posterior, valora `{PURGE_COMMAND}`: borra datos de Last.fm\n"
        "de TODOS los usuarios, y lee su explicacion del alcance antes de confirmar. Si concluyes que no hubo\n"
        "purgado posterior, puedes borrar este fichero.\n"
    )
    return _create_marker_file(instance_directory, content)


def _create_marker_file(instance_directory: Path, content: str) -> bool:
    marker = instance_directory / PURGE_PENDING_MARKER_NAME
    # `lexists` y no `exists`: un enlace simbolico colgante hace que `exists()` diga False y silenciaria el aviso.
    if os.path.lexists(marker):
        if marker.is_symlink() and not marker.exists():
            logger.error("lastfm.purge_pending_marker.dangling_symlink")
        return False
    # `O_CREAT|O_EXCL` directo sobre el marcador, no temporal + `os.link`: `link` falla con EPERM/ENOTSUP en
    # sistemas de ficheros sin enlaces duros y se perdia el unico aviso persistente. `O_EXCL` tampoco pisa un
    # fichero (ni sigue un enlace) creado entre la comprobacion y aqui.
    try:
        try:
            descriptor = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, _FILE_MODE)
        except FileExistsError:
            return False
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content.encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
        except OSError:
            marker.unlink(missing_ok=True)  # un marcador a medias impediria reescribirlo despues
            raise
        _fsync_directory(instance_directory)
    except OSError as error:
        logger.error("lastfm.purge_pending_marker.write_failed error=%s", type(error).__name__)
        return False
    return True


def clear_purge_pending_marker(instance_directory: Path) -> None:
    """Borra el marcador. El purgado ya esta confirmado: un fallo aqui deja un aviso de mas, que es el lado seguro,
    asi que se registra y no se propaga. Sólo la clase del error al log: el mensaje puede llevar rutas."""
    try:
        (instance_directory / PURGE_PENDING_MARKER_NAME).unlink(missing_ok=True)
    except OSError as error:
        logger.error("lastfm.purge_pending_marker.clear_failed error=%s", type(error).__name__)
