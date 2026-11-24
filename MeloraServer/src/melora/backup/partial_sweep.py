"""Barrido de copias a medias (`<marca de tiempo>.partial`): espacio ocupado en silencio por copias muertas.

Una copia en curso vive en `<marca>.partial` y se renombra a `<marca>` al terminar. Si el proceso muere antes, el
`.partial` se queda para siempre: `retention.purge_old_backups` solo termina los `.purging` y no toca lo que no es una
copia buena. El `.partial` no puede restaurarse (`restore_plan` y la validacion lo rechazan), asi que el dano es
espacio, no una restauracion mala.

Solo se borra lo que es inequivocamente un resto propio: un DIRECTORIO (no enlace simbolico) cuyo nombre es una marca
de tiempo valida (`TIMESTAMP_FORMAT`) mas `.partial`. Cualquier otra cosa se deja y se registra.

El `.partial` de la pasada en curso: el barrido corre bajo la clave 15, asi que no hay otra pasada de esta instancia
a la vez; pero si se llama DESPUES de empezar a copiar, el `.partial` recien nacido de la pasada actual es
indistinguible de un resto. Esta funcion no lo adivina: EL LLAMADOR TIENE QUE pasar `exclude` (el directorio de la
pasada en curso) o llamar ANTES de crear la copia nueva.

Como `purge_old_backups`, se RENOMBRA primero a `<marca>.purging` (atomico) y solo despues se borra el contenido: un
borrado interrumpido no deja algo que pase por otra cosa, y `purge_old_backups` termina esos `.purging` despues.

Solo se mira el contenido directo de `instance_dir`; no se sube de nivel.

PREMISA DE SEGURIDAD (revisar este modulo si deja de ser cierta): hoy existe UN SOLO creador de `.partial`,
`dump_database`, llamado solo desde `create_database_backup`, llamado solo desde la pasada de copia, que toma la
clave 15. Por eso un `.partial` que no es el `exclude` es un resto muerto. En cuanto alguien anada otro creador
(una copia manual por CLI, por ejemplo) que no tome la clave 15, este barrido podria borrar una copia VIVA.

Tolerancia a fallos de lectura: en Python 3.12 (produccion) `is_symlink`, `is_dir` y `exists` RELANZAN `EACCES`;
en 3.14 devuelven `False` en silencio. Una entrada ilegible se salta (`unreadable`) y el barrido sigue con el resto.
"""

from __future__ import annotations

import logging
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from melora.backup.retention import PURGING_SUFFIX, is_backup_name
from melora.platform.safe_read import path_presence

logger = logging.getLogger(__name__)

PARTIAL_SUFFIX = ".partial"


@dataclass(frozen=True)
class PartialSweepResult:
    swept: tuple[str, ...]
    skipped: tuple[str, ...]
    failed: tuple[str, ...]
    listing_failed: bool = False


def sweep_partial_backups(
    instance_dir: Path,
    *,
    exclude: Path | None = None,
    remove_tree: Callable[[Path], None] = shutil.rmtree,
) -> PartialSweepResult:
    """Borra los `.partial` muertos de `instance_dir`; `exclude` es la copia en curso y no se toca.

    `exclude` se compara por nombre y vale tanto con el sufijo `.partial` como sin el. Un fallo al borrar un
    directorio no impide intentar los demas: se devuelve en `failed`. `skipped` lleva lo que termina en `.partial`
    pero no se debe tocar (nombre ajeno, no directorio, enlace simbolico o excluido).
    """
    excluded_names: set[str] = set()
    if exclude is not None:
        excluded_names = {exclude.name, exclude.name.removesuffix(PARTIAL_SUFFIX) + PARTIAL_SUFFIX}

    swept: list[str] = []
    skipped: list[str] = []
    failed: list[str] = []

    # Si no se puede ni listar el directorio no hay nada que barrer: se registra y se devuelve vacio en lugar de
    # propagar, porque el barrido va dentro de la pasada de copia y limpiar nunca debe tumbar la copia.
    # `sorted` consume el iterador aqui dentro, asi que un fallo a mitad del listado tambien cae en este `try`.
    try:
        entries = sorted(instance_dir.iterdir(), key=lambda path: path.name)
    except OSError as error:
        logger.error("No se pudo listar el directorio de copias para barrer: %s", type(error).__name__)
        return PartialSweepResult(swept=(), skipped=(), failed=(), listing_failed=True)

    for entry in entries:
        if not entry.name.endswith(PARTIAL_SUFFIX):
            continue
        reason = _skip_reason(entry, excluded_names)
        if reason is not None:
            # `!r`: el nombre aun no esta validado y un salto de linea dentro falsificaria una linea del registro.
            logger.warning("Resto %r no se borra: %s", entry.name, reason)
            skipped.append(entry.name)
            continue
        if _sweep_one(entry, remove_tree):
            swept.append(entry.name)
        else:
            failed.append(entry.name)

    return PartialSweepResult(swept=tuple(swept), skipped=tuple(skipped), failed=tuple(failed))


def _skip_reason(entry: Path, excluded_names: set[str]) -> str | None:
    if entry.name in excluded_names:
        return "in_progress"
    try:
        if entry.is_symlink():
            return "symlink"
        if not entry.is_dir():
            return "not_a_directory"
    except OSError:
        return "unreadable"
    if not is_backup_name(entry.name.removesuffix(PARTIAL_SUFFIX)):
        return "name_not_a_backup"
    return None


def _sweep_one(entry: Path, remove_tree: Callable[[Path], None]) -> bool:
    # Renombrar PRIMERO: tras esta linea el nombre `.partial` ya no existe, pase lo que pase al borrar.
    doomed = entry.with_name(entry.name.removesuffix(PARTIAL_SUFFIX) + PURGING_SUFFIX)
    # En POSIX `rename` sobre un directorio DESTINO VACIO lo reemplaza sin avisar; un `.purging` previo con la misma
    # marca no es nuestro para pisarlo. Se deja el `.partial`: `purge_old_backups` termina el `.purging` y la
    # proxima pasada barre el `.partial`.
    # `path_presence` y no `os.path.lexists`, que devuelve `False` ante cualquier `OSError`: con `None` (no se pudo
    # determinar) NO se renombra, porque podria pisar un `.purging` ajeno. Va a `failed` con rastro, como las demas ramas.
    presence = path_presence(doomed)
    if presence is None:
        logger.error("No se marca %s para borrar: no se pudo comprobar si existe %s", entry.name, doomed.name)
        return False
    if presence:
        logger.error("No se marca %s para borrar: ya existe %s", entry.name, doomed.name)
        return False
    try:
        os.rename(entry, doomed)
    except OSError as error:
        logger.error("No se pudo marcar para borrar %s: %s", entry.name, type(error).__name__)
        return False
    # Si entre la comprobacion y el rename alguien cambio la entrada por un enlace, queda un `.purging` que es un
    # enlace y que `retention` descarta por `is_symlink`: inerte pero permanente. Aqui solo se hace visible.
    if os.path.islink(doomed):
        logger.error("%s quedo como enlace simbolico y nadie lo borrara; revisar a mano", doomed.name)
        return False
    try:
        # Seguro con enlaces duros dentro: `unlink` sobre un enlace solo baja el contador y el dato sobrevive
        # mientras quede otro enlace (las copias buenas); y `rmtree` no sigue enlaces simbolicos. No hay que
        # «arreglar» esto.
        remove_tree(doomed)
    except OSError as error:
        logger.error("No se pudo terminar de borrar %s: %s", doomed.name, type(error).__name__)
        return False
    return True
