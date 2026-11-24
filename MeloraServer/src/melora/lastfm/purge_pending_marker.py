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
  no se propagan. Tiene dos textos: el prescriptivo (purgado posterior comprobado) y el de «no se pudo determinar»
  (no ordena borrar), que es lo que se escribe cuando la comparacion no es posible: nunca hay silencio y nunca una
  orden ciega de destruir. **Precedencia:** el confirmado manda y SUSTITUYE al de «no determinado»; entre avisos del
  mismo tipo no se pisa (conserva la fecha de la primera deteccion). El tipo se lee de la primera linea del fichero.
  Toda supresion y toda sustitucion se registra.
* Ningun fichero lleva `user_id`, seudonimo ni digest.

Todo aqui es E/S sincrona (`fsync` incluido). Quien llame desde codigo async debe mandarlo a un hilo
(`asyncio.to_thread`); este modulo no importa `asyncio` a proposito.
"""

from __future__ import annotations

import logging
import os
import secrets
import stat
from datetime import UTC, datetime, timedelta
from enum import StrEnum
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

# Primera linea de ambos avisos: identifica el tipo sin depender de la redaccion del cuerpo.
_KIND_LINE_PREFIX = "tipo-de-aviso: "
_KIND_CONFIRMED = "confirmado"
_KIND_UNDETERMINED = "no-determinado"
# Lo que `_existing_marker_kind` devuelve cuando no hay un tipo valido; solo para el registro.
_KIND_UNREADABLE = "unreadable"
_KIND_NO_KIND_LINE = "no-kind-line"
_KIND_UNRECOGNISED = "unrecognised-kind"
_KIND_NOT_A_REGULAR_FILE = "not-a-regular-file"

# La marca real ocupa ~32 bytes; el tope solo acota lo que alguien plante con ese nombre.
_WATERMARK_READ_LIMIT = 256
_FILE_MODE = 0o600
_O_BINARY = getattr(os, "O_BINARY", 0)


class MarkerOnDisk(StrEnum):
    """Estado del aviso en disco tras intentar escribirlo. Dice lo que HAY, no lo que hizo la funcion.

    Ningun miembro es falsy: un `if resultado:` seria siempre verdadero y cambiaria de sentido en silencio. Quien
    llame debe comparar con un miembro."""

    WRITTEN = "written"  # escrito, o sustituyendo a uno de «no determinado»: queda el aviso nuevo
    ALREADY_PRESENT = "already-present"  # benigno: ya habia un confirmado valido y queda ese
    NOT_PERSISTED = "not-persisted"  # no queda aviso: fallo de escritura o el nombre lo ocupa algo que no es un aviso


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


class _NotARegularFileError(Exception):
    """El nombre existe pero no es un fichero corriente (enlace, FIFO, directorio...). Interno: cada llamador lo
    traduce a su propia clasificacion."""


def _read_regular_file_capped(path: Path, limit: int) -> bytes | None:
    """Lee como mucho `limit + 1` bytes de un fichero corriente, o devuelve `None` si no existe. UNICO camino de
    lectura de los ficheros de este modulo que alguien con escritura en el volumen puede plantar (marca de agua y
    marcador): un enlace, una FIFO o un fichero enorme con ese nombre no son un cuelgue ni un `MemoryError`.

    `lstat` ANTES de abrir: una FIFO bloquea en el `open()`, no en el `read`, asi que un tope de tamano no basta. El
    `open` lleva ademas `O_NOFOLLOW` y `O_NONBLOCK` (donde existen) y se vuelve a comprobar con `fstat`, por si el
    nombre se cambia entre la comprobacion y la apertura. Lanza `_NotARegularFileError` si no es un fichero corriente;
    los errores de E/S salen tal cual. Quien lea `limit + 1` bytes sabe que el fichero superaba el tope."""
    try:
        status = os.lstat(path)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(status.st_mode):
        raise _NotARegularFileError
    flags = os.O_RDONLY | _O_BINARY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        return None
    try:
        handle = os.fdopen(descriptor, "rb")
    except BaseException:
        # `fdopen` lanza, por ejemplo, si el nombre paso a ser un directorio: sin esto el descriptor se filtra.
        os.close(descriptor)
        raise
    with handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise _NotARegularFileError
        return handle.read(limit + 1)


def _read_watermark_bytes(watermark: Path) -> bytes | None:
    """Contenido de la marca, o `None` si no existe. Ilegible (`UnreadableWatermarkError`) si no es un fichero
    corriente o supera el tope; la lectura endurecida esta en `_read_regular_file_capped`."""
    try:
        raw = _read_regular_file_capped(watermark, _WATERMARK_READ_LIMIT)
    except _NotARegularFileError:
        raise UnreadableWatermarkError("la marca de agua del ultimo purgado no es un fichero corriente") from None
    if raw is not None and len(raw) > _WATERMARK_READ_LIMIT:
        raise UnreadableWatermarkError("la marca de agua del ultimo purgado es demasiado grande")
    return raw


def read_last_purge_watermark(instance_directory: Path) -> datetime | None:
    """Fecha UTC (con zona) del ultimo purgado, o `None` si no hay marca (nunca se purgo). Si el contenido no se
    puede interpretar lanza `UnreadableWatermarkError`; los errores de E/S (permisos...) salen tal cual.

    Ilegible incluye lo que no es un fichero corriente (enlace, FIFO...), lo que supera el tope de lectura y una fecha
    fuera de rango: una fecha fuera de rango es ilegible, no un fallo del modulo. La conversion a UTC va DENTRO del
    `try` del parseo (`0001-01-01T00:00:00+05:00` lanza `OverflowError`, que no es `ValueError`), asi que el resto
    del modulo solo ve fechas con zona UTC que ya se pueden convertir y formatear sin desbordar."""
    raw = _read_watermark_bytes(instance_directory / LAST_PURGE_WATERMARK_NAME)
    if raw is None:
        return None
    try:
        parsed = datetime.fromisoformat(raw.decode("utf-8").strip())
        if parsed.tzinfo is None:
            raise UnreadableWatermarkError("la marca de agua del ultimo purgado no lleva zona horaria")
        in_utc = parsed.astimezone(UTC)
    except (ValueError, OverflowError) as error:  # UnicodeDecodeError es ValueError
        raise UnreadableWatermarkError("la marca de agua del ultimo purgado no es una fecha valida") from error
    if in_utc > datetime.now(UTC) + WATERMARK_FUTURE_TOLERANCE:
        raise UnreadableWatermarkError("la marca de agua del ultimo purgado esta en el futuro")
    return in_utc


def write_purge_pending_marker(
    instance_directory: Path,
    *,
    backup_taken_at: datetime,
    last_purge_at: datetime,
    now: datetime | None = None,
) -> MarkerOnDisk:
    """Escribe el marcador confirmado, modo 0600. Sustituye a uno de «no se pudo determinar»; un confirmado
    existente se deja intacto (conserva la fecha de la primera deteccion). Devuelve el estado del disco
    (`MarkerOnDisk`); una supresion o un fallo se registran y no se propagan: es un aviso."""
    detected = (now or datetime.now(UTC)).isoformat()
    content = (
        f"{_KIND_LINE_PREFIX}{_KIND_CONFIRMED}\n"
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
    return _create_marker_file(instance_directory, content, _KIND_CONFIRMED)


def write_purge_undetermined_marker(
    instance_directory: Path,
    *,
    reason: str,
    backup_taken_at: datetime | None,
    now: datetime | None = None,
) -> MarkerOnDisk:
    """Escribe el marcador cuando NO se pudo determinar si la copia es anterior a un purgado. Misma ruta, modo y
    reglas que `write_purge_pending_marker` (sustituye a otro «no determinado», no pisa un confirmado, no
    propaga fallos), pero el texto NO ordena
    borrar: la obligacion de avisar se cumple sin empujar al operador a un comando destructivo de toda la instancia
    por una marca que puede ser ilegible o falsa. `reason` es un texto fijo del llamador, nunca el contenido de la
    marca. `backup_taken_at` es `None` si la fecha de la copia es la que no se pudo leer."""
    detected = (now or datetime.now(UTC)).isoformat()
    taken = backup_taken_at.astimezone(UTC).isoformat() if backup_taken_at is not None else "no se pudo leer"
    watermark_hint = (
        f"El CONTENIDO del fichero {LAST_PURGE_WATERMARK_NAME} de este directorio solo vale como indicio si es una\n"
        "fecha legible, plausible y posterior a la copia; si falta, es ilegible o esta en el futuro, no confirma\n"
        "nada (ni siquiera que parezca una fecha posterior: puede ser erronea).\n"
    )
    if backup_taken_at is None:
        orientation = (
            "- No se pudo leer la fecha de la copia restaurada, asi que no hay con que comparar. Averigua cuando se\n"
            "  tomo esa copia (el nombre del directorio de la copia o su manifiesto) y si despues purgaste datos de\n"
            "  Last.fm en esta instancia.\n"
            f"- {watermark_hint}"
        )
    else:
        orientation = (
            "- Si has purgado datos de Last.fm en esta instancia despues de la fecha de la copia indicada arriba.\n"
            f"- {watermark_hint}"
        )
    content = (
        f"{_KIND_LINE_PREFIX}{_KIND_UNDETERMINED}\n"
        "Purgado de datos de Last.fm: NO SE PUDO DETERMINAR si hace falta (ToS 9.3)\n"
        f"detectado: {detected}\n"
        f"copia restaurada tomada: {taken}\n"
        f"motivo: {reason}\n"
        "\n"
        "Al restaurar no se pudo comparar la fecha de la copia con la del ultimo purgado de datos de Last.fm de\n"
        "esta instancia, asi que no se sabe si las cachés compartidas de Last.fm que han vuelto con la copia\n"
        "ya se habian purgado. Este aviso NO significa que haya un purgado pendiente.\n"
        "\n"
        "Que mirar:\n"
        f"{orientation}"
        f"Solo si confirmas que si hubo un purgado posterior, valora `{PURGE_COMMAND}`: borra datos de Last.fm\n"
        "de TODOS los usuarios, y lee su explicacion del alcance antes de confirmar. Si concluyes que no hubo\n"
        "purgado posterior, puedes borrar este fichero.\n"
    )
    return _create_marker_file(instance_directory, content, _KIND_UNDETERMINED)


def _existing_marker_kind(marker: Path) -> str:
    """Tipo del marcador existente por su PRIMERA linea (`tipo-de-aviso: ...`): `confirmado`, `no-determinado` o una
    etiqueta de por que no se pudo saber. No se busca una frase del cuerpo: la redaccion cambiara.

    Las etiquetas distinguen causas con consecuencias distintas: `unreadable` es un error de E/S, posiblemente
    transitorio (reintentar puede dar otro resultado); `no-kind-line` y `unrecognised-kind` son estables (fichero
    ajeno, de un formato anterior o truncado); `not-a-regular-file` es un enlace o algo que no es un fichero.

    Lee por `_read_regular_file_capped`, el mismo camino endurecido que la marca de agua: una FIFO o un enlace plantados
    en el marcador no cuelgan una restauracion ni se siguen. Un fallo de E/S (EACCES...) es `unreadable`
    (transitorio), no `not-a-regular-file`. Si el nombre desaparece entre medias no es un fichero corriente."""
    try:
        raw = _read_regular_file_capped(marker, _WATERMARK_READ_LIMIT)
    except _NotARegularFileError:
        return _KIND_NOT_A_REGULAR_FILE
    except OSError:
        return _KIND_UNREADABLE
    if raw is None:
        return _KIND_NOT_A_REGULAR_FILE
    first_line = raw[:_WATERMARK_READ_LIMIT].split(b"\n", 1)[0].decode("utf-8", errors="replace").strip()
    if not first_line.startswith(_KIND_LINE_PREFIX):
        return _KIND_NO_KIND_LINE
    kind = first_line[len(_KIND_LINE_PREFIX) :]
    return kind if kind in (_KIND_CONFIRMED, _KIND_UNDETERMINED) else _KIND_UNRECOGNISED


def _is_dangling_symlink(marker: Path) -> bool:
    """Enlace colgante. Si el predicado falla (en 3.12 relanza `EACCES`) devuelve `False`: `_existing_marker_kind`
    lo clasificara como `unreadable` y el aviso nuevo se suprime con rastro, sin tumbar la restauracion."""
    try:
        return marker.is_symlink() and not marker.exists()
    except OSError:
        return False


def _marker_presence(path: Path) -> bool | None:
    """`True` si hay algo con ese nombre (un enlace colgante cuenta), `False` si no, `None` si no se pudo determinar.
    Mismo criterio que `_read_regular_file_capped`: solo `FileNotFoundError` significa ausente; cualquier otro
    `OSError` es «no se sabe». Sustituye a `os.path.lexists`, que devuelve `False` ante CUALQUIER `OSError` (EACCES en un
    directorio ilegible) y por tanto fallaba abierto."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return None
    return True


def _resolve_existing_marker(
    instance_directory: Path, marker: Path, content: str, kind: str, *, appeared_after_check: bool
) -> MarkerOnDisk:
    """Decide que hacer con un nombre ya ocupado. `appeared_after_check` solo afecta al registro: el nombre aparecio
    entre la comprobacion de ausencia y la creacion (o la comprobacion no pudo verlo); la etiqueta `existing` es
    siempre la clasificacion real del contenido, nunca un `unknown` ciego."""
    if _is_dangling_symlink(marker):
        logger.error("lastfm.purge_pending_marker.dangling_symlink")
        return MarkerOnDisk.NOT_PERSISTED
    existing_kind = _existing_marker_kind(marker)
    if existing_kind != _KIND_UNDETERMINED:
        logger.warning(
            "lastfm.purge_pending_marker.suppressed kind=%s existing=%s appeared_after_check=%s",
            kind,
            existing_kind,
            "yes" if appeared_after_check else "no",
        )
        # Solo un confirmado valido es un aviso que sigue ahi; lo demas (ilegible, ajeno, no es fichero) no lo es.
        return MarkerOnDisk.ALREADY_PRESENT if existing_kind == _KIND_CONFIRMED else MarkerOnDisk.NOT_PERSISTED
    if _write_marker_atomically(instance_directory, marker, content):
        logger.warning("lastfm.purge_pending_marker.replaced existing=%s kind=%s", existing_kind, kind)
        return MarkerOnDisk.WRITTEN
    return MarkerOnDisk.NOT_PERSISTED


def _create_marker_file(instance_directory: Path, content: str, kind: str) -> MarkerOnDisk:
    """Crea el marcador. Un marcador de «no se pudo determinar» existente se SUSTITUYE por cualquier aviso nuevo: el
    confirmado manda, y otro «no determinado» describe la restauracion actual (el viejo habla de OTRA copia). Un
    confirmado existente no se pisa (conserva la fecha de la primera deteccion), ni uno de tipo desconocido. Cada
    escritura, supresion y sustitucion se registra: un aviso que se calla sin rastro fue lo que hizo invisible este
    defecto."""
    marker = instance_directory / PURGE_PENDING_MARKER_NAME
    # `True` (hay algo con ese nombre, incluso un enlace colgante), `False` (ausente) o `None` (no se pudo determinar).
    presence = _marker_presence(marker)
    if presence:
        return _resolve_existing_marker(instance_directory, marker, content, kind, appeared_after_check=False)
    # Ausente y «no se pudo determinar» van por el mismo camino, y es a proposito: `os.path.lexists` trataba cualquier
    # `OSError` como «no existe», que es fallar abierto (la guarda creia no haber marcador). Aqui «no se sabe» NO se
    # da por ausente: se INTENTA crear con `O_EXCL`, que nunca pisa nada. Si no habia marcador, el aviso queda
    # escrito (el lado util); si lo habia, `FileExistsError` lo detecta y se clasifica con el lector endurecido, asi
    # que el aviso que ya hubiera se respeta y la etiqueta (`unreadable`...) dice lo que de verdad paso.
    # `O_CREAT|O_EXCL` directo sobre el marcador, no temporal + `os.link`: `link` falla con EPERM/ENOTSUP en
    # sistemas de ficheros sin enlaces duros y se perdia el unico aviso persistente. `O_EXCL` tampoco pisa un
    # fichero (ni sigue un enlace) creado entre la comprobacion y aqui.
    try:
        try:
            descriptor = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, _FILE_MODE)
        except FileExistsError:
            # Ahora SI hay algo con ese nombre: o aparecio tras la comprobacion (`presence` era `False`) o la
            # comprobacion no pudo verlo (`None`). En ambos casos se clasifica; `appeared_after_check` lo deja dicho.
            return _resolve_existing_marker(
                instance_directory, marker, content, kind, appeared_after_check=presence is False
            )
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
        return MarkerOnDisk.NOT_PERSISTED
    logger.warning("lastfm.purge_pending_marker.written kind=%s", kind)
    return MarkerOnDisk.WRITTEN


def _write_marker_atomically(instance_directory: Path, marker: Path, content: str) -> bool:
    """Sustituye el marcador (temporal + `os.replace`): nunca queda a medias ni sin aviso. Un fallo se registra y no
    se propaga, tampoco el de la limpieza del temporal (en Windows un bloqueo sobre el temporal rompe `replace` y
    `unlink` a la vez): un aviso no puede tumbar la restauracion."""
    temporary = marker.with_name(f".{marker.name}.{secrets.token_hex(8)}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, _FILE_MODE)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, marker)
        _fsync_directory(instance_directory)
    except OSError as error:
        logger.error("lastfm.purge_pending_marker.write_failed error=%s", type(error).__name__)
        _remove_temporary(temporary)
        return False
    _remove_temporary(temporary)
    return True


def _remove_temporary(temporary: Path) -> None:
    """Limpia el temporal sin propagar: si queda, es un fichero oculto de mas, no una restauracion abortada."""
    try:
        temporary.unlink(missing_ok=True)
    except OSError as error:
        logger.error("lastfm.purge_pending_marker.temporary_cleanup_failed error=%s", type(error).__name__)


def clear_purge_pending_marker(instance_directory: Path) -> None:
    """Borra el marcador. El purgado ya esta confirmado: un fallo aqui deja un aviso de mas, que es el lado seguro,
    asi que se registra y no se propaga. Sólo la clase del error al log: el mensaje puede llevar rutas.

    Asimetria deliberada con la escritura: la escritura respeta un fichero de tipo desconocido, el borrado NO. El
    nombre es de uso exclusivo de este aviso, y lo desconocido casi siempre es un aviso de un formato anterior; si no
    se borrara, quedaria para siempre ordenando un purgado que ya se hizo (o que la copia ya cubre). Por eso se
    registra que se borra y de que tipo, antes de borrarlo."""
    marker = instance_directory / PURGE_PENDING_MARKER_NAME
    try:
        # Solo «ausente» calla: si no se pudo determinar, se registra (con la etiqueta `unreadable`) y se intenta borrar.
        if _marker_presence(marker) is not False:
            logger.warning("lastfm.purge_pending_marker.clearing existing=%s", _existing_marker_kind(marker))
        marker.unlink(missing_ok=True)
    except OSError as error:
        logger.error("lastfm.purge_pending_marker.clear_failed error=%s", type(error).__name__)
