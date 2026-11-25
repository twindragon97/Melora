"""Retencion de copias: se guardan las `RETAINED_BACKUP_COUNT` mas recientes y se borran las sobrantes (D-392).

Una copia es BUENA si y solo si su directorio no acaba en `.partial` ni en `.purging`, su nombre es una marca de
tiempo (`TIMESTAMP_FORMAT`) no futura, su `manifest.json` se lee y valida, es coherente con su sitio y su nombre y el
volcado existe con el tamano que dice el manifiesto (`_judge_backup`). No se recalculan hashes:
rehashear gigabytes cada noche para decidir que borrar gastaria la ventana nocturna en lo que no hace falta.

Lo que NO es una copia buena no se borra aqui (un manifiesto ilegible por un error transitorio no puede
convertirse en un borrado): el barrido de `.partial` y de basura es otra pieza.

Borrado en dos tiempos (trampa «purgado a medias»): un directorio al que un borrado interrumpido ya le quito
ficheros seguiria cumpliendo «sin `.partial` y con manifiesto valido», es decir, PASARIA por copia buena y alguien
podria restaurarlo. Por eso se RENOMBRA primero (atomico) a `<nombre>.purging` y solo despues se borra el
contenido. Una pasada posterior termina los `.purging` que quedaron a medias. `.purging` es un sufijo propio:
`.partial` significa otra cosa (una copia en curso).

Enlaces duros: una pieza posterior hara que las copias enlacen el audio que no cambio. Con enlaces duros, borrar
un fichero (`unlink`) SOLO baja el contador de enlaces; el dato sobrevive mientras quede otro enlace, asi que
borrar la copia mas antigua NO vacia las mas nuevas. No hay peligro que «arreglar» ni contadores que vigilar.
Lo que si importa es no seguir enlaces simbolicos: `shutil.rmtree` los desenlaza sin entrar en ellos, y aqui
ademas se rechaza cualquier entrada de primer nivel que sea un enlace simbolico.

Solo se toca el contenido directo del directorio de la instancia (`<raiz>/<instance_id>`): en el mismo volumen
pueden convivir copias de otra instancia, que no son nuestras.
"""

from __future__ import annotations

import logging
import os
import shutil
import stat
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from melora.backup.database_dump import MANIFEST_INSTANT_FORMAT, TIMESTAMP_FORMAT
from melora.backup.manifest import MANIFEST_FILE_NAME, BackupManifest, read_manifest

logger = logging.getLogger(__name__)

RETAINED_BACKUP_COUNT = 7
PURGING_SUFFIX = ".purging"

# Nombre y `started_at` salen del mismo instante truncado a segundos: 2 s sólo absorben el redondeo.
MANIFEST_NAME_TOLERANCE = timedelta(seconds=2)
# Una hora de holgura hacia el futuro: absorbe un salto de NTP o un desfase de reloj normales y limita lo que
# un reloj adelantado puede dejar como «la mas nueva» (caduca en cuanto el reloj la alcanza).
FUTURE_CLOCK_SLACK = timedelta(hours=1)


UNREADABLE_REASON = "unreadable"


class BackupRootMissingError(OSError):
    """La raiz de copias (padre del directorio de la instancia) no existe: eso NO es una instalacion nueva."""


@dataclass(frozen=True)
class UncountedBackup:
    """Un directorio con nombre de copia que NO cuenta como copia buena, y por que.

    `name` es solo el nombre del directorio (nunca una ruta) y `reason` una de las etiquetas cerradas de
    `_judge_backup`. AVISO para quien lo serialice (la API): el nombre es texto del disco y puede llevar un salto
    de linea u otros caracteres de control; por eso los registros lo emiten con `%r`. Escaparlo o validarlo antes
    de ponerlo en una respuesta o en una pagina.
    """

    name: str
    reason: str


@dataclass(frozen=True)
class RetentionResult:
    """Resultado de una pasada de retencion.

    `uncounted` es informacion, no decision: lista los directorios con nombre de copia que ni se cuentan ni se
    borran (ver `_judge_backup`), para que el operador pueda ver por que la rotacion se queda parada. No incluye
    basura con otro nombre (`notas`, `*.partial`, `*.purging`) ni ficheros ni enlaces simbolicos: no son
    «copias que no cuentan», son otra cosa, y mezclarlos con ellas confundiria.
    """

    kept: tuple[str, ...]
    purged: tuple[str, ...]
    failed: tuple[str, ...]
    uncounted: tuple[UncountedBackup, ...] = ()


def purge_old_backups(
    new_backup_dir: Path,
    *,
    retained_count: int = RETAINED_BACKUP_COUNT,
    remove_tree: Callable[[Path], None] = shutil.rmtree,
    now: datetime | None = None,
) -> RetentionResult:
    """Purga el directorio de la instancia a la que pertenece `new_backup_dir` (su padre).

    Debe llamarse SOLO despues de que la copia nueva este finalizada. `new_backup_dir` nunca se borra.
    Un fallo al borrar una copia no impide intentar las demas; se devuelve en `failed`.

    La copia que acaba de hacerse es, por definicion, la mas nueva: se coloca la primera aunque su nombre (que sale
    del reloj) no lo sea tras un salto de reloj hacia atras. Asi nunca es candidata a borrarse antes que otra, y
    aparece en `kept`.

    Directorio de la instancia AUSENTE con la raiz presente: no hay nada que purgar, no-op (resultado vacio). Raiz
    AUSENTE: lanza `BackupRootMissingError` sin tocar nada. ILEGIBLE:
    lanza `PermissionError`; es el camino destructivo y purgar a ciegas, o creer que no hay copias, seria peor que
    fallar.
    """
    instance_dir = new_backup_dir.parent
    failed: list[str] = []

    for leftover in _purging_leftovers(instance_dir):
        _remove(leftover, remove_tree, failed)

    good, uncounted = scan_backups(instance_dir, now or datetime.now(UTC))
    ordered = [path for path in good if path.name == new_backup_dir.name]
    ordered += [path for path in good if path.name != new_backup_dir.name]
    kept = ordered[:retained_count]
    surplus = ordered[retained_count:]

    purged: list[str] = []
    for path in surplus:
        # Renombrar PRIMERO: tras esta linea el nombre final ya no existe, pase lo que pase al borrar.
        doomed = path.with_name(path.name + PURGING_SUFFIX)
        try:
            os.rename(path, doomed)
        except OSError as error:
            logger.error("No se pudo marcar para borrar %r: %s", path.name, type(error).__name__)
            failed.append(path.name)
            continue
        if _remove(doomed, remove_tree, failed):
            purged.append(path.name)

    return RetentionResult(
        kept=tuple(path.name for path in kept),
        purged=tuple(purged),
        failed=tuple(failed),
        uncounted=tuple(uncounted),
    )


def latest_good_backup(instance_dir: Path, *, now: datetime | None = None) -> Path | None:
    """La copia buena mas reciente de la instancia, o `None` si no hay ninguna (origen del enlazado de ficheros).

    De ella heredan TODAS las copias futuras, y «buena» ya exige coherencia con su sitio y su nombre, un nombre no
    futuro y un volcado presente (ver `scan_backups`): un directorio plantado o creado con el reloj
    adelantado no puede ser `good[0]` para siempre.

    Si el directorio no existe (instalacion nueva) devuelve `None`; si no se puede leer, lanza.
    """
    good, _ = scan_backups(instance_dir, now or datetime.now(UTC))
    return good[0] if good else None


def _parse_instant(text: str, time_format: str) -> datetime | None:
    try:
        return datetime.strptime(text, time_format).replace(tzinfo=UTC)
    except ValueError:
        return None


def is_backup_name(name: str) -> bool:
    return _parse_instant(name, TIMESTAMP_FORMAT) is not None


def _dump_matches_manifest(directory: Path, manifest: BackupManifest) -> bool:
    """El volcado existe y pesa lo que dice el manifiesto: un `stat`, cero lecturas.

    Un directorio con sólo `manifest.json` (un `rsync` o una copia manual interrumpidos hacia el disco externo) no
    se puede restaurar y no debe ocupar una de las 7 ni servir de origen de enlaces.
    """
    name = manifest.database.file
    if Path(name).name != name:
        return False
    try:
        status = (directory / name).lstat()
    except OSError:
        return False
    return stat.S_ISREG(status.st_mode) and status.st_size == manifest.database.bytes


def _judge_backup(
    directory: Path, instance_dir: Path, now: datetime
) -> tuple[tuple[datetime, str] | None, str | None]:
    """Veredicto `(clave de orden, motivo)`: clave si la copia es buena; motivo si tiene nombre de copia y no lo es.

    `(None, None)` significa que ni siquiera es un directorio de copia (nada que explicar).

    Se ordena por `finished_at` del manifiesto y no por el nombre. Pero ninguna fecha sobrevive a un reloj roto,
    asi que lo que de verdad lo acota es la coherencia: el `instance_id` del manifiesto es el de la instancia,
    `started_at` es la marca del nombre (mismo instante, en segundos: 2 s de tolerancia por redondeo) y esa marca
    no es futura. Una hora de holgura hacia el futuro absorbe un salto de NTP normal; mas alla, la copia deja de
    contar (ni se cuenta ni se borra) en vez de ocupar para siempre el puesto de «la mas nueva».
    """
    stamped = _parse_instant(directory.name, TIMESTAMP_FORMAT)
    if stamped is None:
        return None, None  # no es el directorio de una copia: no hay nada que explicar
    if stamped > now + FUTURE_CLOCK_SLACK:
        return _not_good(directory, "future_name")
    try:
        manifest = read_manifest(directory / MANIFEST_FILE_NAME)
    except (OSError, ValueError):
        # Ilegible o invalido: no cuenta como copia buena, pero tampoco se borra (ver cabecera).
        return _not_good(directory, "manifest_unreadable")
    started = _parse_instant(manifest.started_at, MANIFEST_INSTANT_FORMAT)
    finished = _parse_instant(manifest.finished_at, MANIFEST_INSTANT_FORMAT)
    if started is None or finished is None:
        return _not_good(directory, "manifest_instant_format")
    if manifest.instance_id != instance_dir.name:
        return _not_good(directory, "instance_id_mismatch")
    if abs(started - stamped) > MANIFEST_NAME_TOLERANCE:
        return _not_good(directory, "started_at_not_name")
    if not _dump_matches_manifest(directory, manifest):
        return _not_good(directory, "dump_missing_or_wrong_size")
    # `finished_at` manda en el orden, asi que lleva el mismo tope de futuro que el nombre; y un fin anterior al
    # inicio es un manifiesto incoherente. Sin esto, un fin de 2099 seria «la mas nueva» para siempre.
    if finished < started or finished > now + FUTURE_CLOCK_SLACK:
        return _not_good(directory, "finished_at_incoherent")
    return (finished, directory.name), None


def _not_good(directory: Path, reason: str) -> tuple[None, str]:
    """Deja constancia de por que una copia queda fuera: sin esto la rotacion se para sin avisar.

    Solo el nombre del directorio (una marca de tiempo) y una etiqueta: los registros de esta pieza no llevan rutas.
    """
    logger.warning("Copia %r no cuenta como buena (no se borra): %s", directory.name, reason)
    return None, reason


def _is_plain_directory(entry: Path) -> bool:
    """True si la entrada es un directorio que no es enlace simbolico.

    En Python 3.12 `is_symlink`/`is_dir` LANZAN `PermissionError` sobre una entrada ilegible (en 3.14 devuelven
    False). Aqui se deja propagar el `OSError`: cada llamador decide que significa «no se puede inspeccionar» (en
    `scan_backups` es una entrada `unreadable` que se explica y NO se borra; en los restos `.purging` se salta).
    """
    return not entry.is_symlink() and entry.is_dir()


def scan_backups(instance_dir: Path, now: datetime) -> tuple[list[Path], list[UncountedBackup]]:
    """Copias buenas (la mas reciente primero) y directorios con nombre de copia que no cuentan, en un solo paso.

    Es de SOLO LECTURA (no borra ni renombra nada): es la que debe usar un `GET`. `purge_old_backups` la usa y ademas
    purga, asi que su `uncounted` no sirve a quien solo quiere mirar.

    Si el directorio de la instancia no existe pero su padre si (primera copia) devuelve `([], [])`. Si falta el
    padre, LANZA `BackupRootMissingError`. Si existe pero no se puede leer, LANZA (ver `_list_instance_dir`).

    Una entrada con nombre de copia que no se puede inspeccionar sale en `uncounted` con motivo `unreadable`: no es
    candidata a borrarse (solo las buenas lo son) y el operador ve por que faltan copias."""
    keyed: list[tuple[tuple[datetime, str], Path]] = []
    uncounted: list[UncountedBackup] = []
    for entry in _list_instance_dir(instance_dir):
        try:
            is_plain_directory = _is_plain_directory(entry)
        except OSError as error:
            logger.warning("Entrada %r no se pudo inspeccionar (no se toca): %s", entry.name, type(error).__name__)
            if is_backup_name(entry.name):
                uncounted.append(UncountedBackup(name=entry.name, reason=UNREADABLE_REASON))
            continue
        if not is_plain_directory:
            continue
        key, reason = _judge_backup(entry, instance_dir, now)
        if key is not None:
            keyed.append((key, entry))
        elif reason is not None:
            uncounted.append(UncountedBackup(name=entry.name, reason=reason))
    keyed.sort(key=lambda pair: pair[0], reverse=True)
    uncounted.sort(key=lambda item: item.name)
    return [path for _, path in keyed], uncounted


def _list_instance_dir(instance_dir: Path) -> list[Path]:
    """Contenido directo del directorio de la instancia.

    Si falta `<instance_id>` pero EXISTE su padre (la raiz de copias), es la primera vez: lista vacia. Si falta el
    PADRE no es una instalacion nueva sino un volumen sin montar (o `MELORA_BACKUP_DIR` mal apuntado): lanza
    `BackupRootMissingError`, porque seguir crearia el arbol en la capa escribible del contenedor y las copias
    desaparecerian al recrearlo sin avisar.

    LIMITE CONOCIDO, no cubierto: un volumen sin montar cuyo punto de montaje SI existe (vacio) es indistinguible
    de una raiz recien creada; eso se detecta fuera (p. ej. comprobando el montaje), no aqui.

    Se captura SOLO `FileNotFoundError`. Un directorio que existe y no se puede leer (`PermissionError`) o
    una ruta que es un fichero (`NotADirectoryError`) siguen lanzando: tratarlos como «no hay copias» haria que la
    retencion decidiera borrar o conservar sobre la creencia falsa de que no hay nada. (No se usa `lexists`/`exists`:
    devuelven False ante cualquier error y fallan abiertos.)
    """
    try:
        return list(instance_dir.iterdir())
    except FileNotFoundError:
        pass
    try:
        os.stat(instance_dir.parent)
    except FileNotFoundError as error:
        raise BackupRootMissingError("La raiz de copias no existe: volumen sin montar o ruta mal configurada") from error
    return []


def _purging_leftovers(instance_dir: Path) -> list[Path]:
    leftovers: list[Path] = []
    for entry in _list_instance_dir(instance_dir):
        # Sólo restos que este código pudo producir (`<marca de tiempo>.purging`): un `*.purging` ajeno no se borra.
        if not entry.name.endswith(PURGING_SUFFIX) or not is_backup_name(entry.name.removesuffix(PURGING_SUFFIX)):
            continue
        try:
            is_symlink = entry.is_symlink()
        except OSError as error:
            logger.warning("Resto %r no se pudo inspeccionar (se salta): %s", entry.name, type(error).__name__)
            continue
        if is_symlink:
            # No se sigue ni se borra (un enlace nunca debe llevar el borrado fuera del arbol), pero tampoco se
            # descarta en silencio: nadie mas lo mira y se quedaria ahi para siempre sin que el operador lo sepa.
            logger.warning("Resto %r es un enlace simbolico y no se borra: revisar a mano (symlink_purging)", entry.name)
            continue
        try:
            is_plain_directory = _is_plain_directory(entry)
        except OSError as error:
            logger.warning("Resto %r no se pudo inspeccionar (se salta): %s", entry.name, type(error).__name__)
            continue
        if is_plain_directory:
            leftovers.append(entry)
    return leftovers


def _remove(directory: Path, remove_tree: Callable[[Path], None], failed: list[str]) -> bool:
    try:
        remove_tree(directory)
    except OSError as error:
        logger.error("No se pudo terminar de borrar %r: %s", directory.name, type(error).__name__)
        failed.append(directory.name)
        return False
    return True
