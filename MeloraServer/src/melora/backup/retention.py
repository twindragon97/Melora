"""Retencion de copias: se guardan las `RETAINED_BACKUP_COUNT` mas recientes y se borran las sobrantes (D-392).

Una copia es BUENA si y solo si su directorio no acaba en `.partial` ni en `.purging`, su nombre es una marca de
tiempo (`TIMESTAMP_FORMAT`) y su `manifest.json` se lee y valida. No se miran los artefactos ni se recalculan hashes:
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
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from melora.backup.database_dump import TIMESTAMP_FORMAT
from melora.backup.manifest import MANIFEST_FILE_NAME, read_manifest

logger = logging.getLogger(__name__)

RETAINED_BACKUP_COUNT = 7
PURGING_SUFFIX = ".purging"


@dataclass(frozen=True)
class RetentionResult:
    kept: tuple[str, ...]
    purged: tuple[str, ...]
    failed: tuple[str, ...]


def purge_old_backups(
    new_backup_dir: Path,
    *,
    retained_count: int = RETAINED_BACKUP_COUNT,
    remove_tree: Callable[[Path], None] = shutil.rmtree,
) -> RetentionResult:
    """Purga el directorio de la instancia a la que pertenece `new_backup_dir` (su padre).

    Debe llamarse SOLO despues de que la copia nueva este finalizada. `new_backup_dir` nunca se borra.
    Un fallo al borrar una copia no impide intentar las demas; se devuelve en `failed`.
    """
    instance_dir = new_backup_dir.parent
    failed: list[str] = []

    for leftover in _purging_leftovers(instance_dir):
        _remove(leftover, remove_tree, failed)

    good = _good_backups_newest_first(instance_dir)
    kept = good[:retained_count]
    surplus = [path for path in good[retained_count:] if path.name != new_backup_dir.name]

    purged: list[str] = []
    for path in surplus:
        # Renombrar PRIMERO: tras esta linea el nombre final ya no existe, pase lo que pase al borrar.
        doomed = path.with_name(path.name + PURGING_SUFFIX)
        try:
            if path.is_symlink():
                continue
            os.rename(path, doomed)
        except OSError as error:
            logger.error("No se pudo marcar para borrar %s: %s", path.name, type(error).__name__)
            failed.append(path.name)
            continue
        if _remove(doomed, remove_tree, failed):
            purged.append(path.name)

    return RetentionResult(
        kept=tuple(path.name for path in kept),
        purged=tuple(purged),
        failed=tuple(failed),
    )


def latest_good_backup(instance_dir: Path) -> Path | None:
    """La copia buena mas reciente de la instancia, o `None` si no hay ninguna (origen del enlazado de ficheros)."""
    good = _good_backups_newest_first(instance_dir)
    return good[0] if good else None


def _is_backup_name(name: str) -> bool:
    try:
        datetime.strptime(name, TIMESTAMP_FORMAT)
    except ValueError:
        return False
    return True


def _good_backups_newest_first(instance_dir: Path) -> list[Path]:
    good: list[Path] = []
    for entry in instance_dir.iterdir():
        if entry.is_symlink() or not entry.is_dir() or not _is_backup_name(entry.name):
            continue
        try:
            read_manifest(entry / MANIFEST_FILE_NAME)
        except (OSError, ValueError):
            # Ilegible o invalido: no cuenta como copia buena, pero tampoco se borra (ver cabecera).
            continue
        good.append(entry)
    # La marca de tiempo tiene ancho fijo y orden cronologico = orden lexicografico.
    return sorted(good, key=lambda path: path.name, reverse=True)


def _purging_leftovers(instance_dir: Path) -> list[Path]:
    return [
        entry
        for entry in instance_dir.iterdir()
        if entry.name.endswith(PURGING_SUFFIX)
        and not entry.is_symlink()
        and entry.is_dir()
    ]


def _remove(directory: Path, remove_tree: Callable[[Path], None], failed: list[str]) -> bool:
    try:
        remove_tree(directory)
    except OSError as error:
        logger.error("No se pudo terminar de borrar %s: %s", directory.name, type(error).__name__)
        failed.append(directory.name)
        return False
    return True
