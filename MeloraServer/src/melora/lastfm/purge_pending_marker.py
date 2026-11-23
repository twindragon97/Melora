"""Marcador `lastfm-purge-pending`: la restauracion devolvio cachés de Last.fm que un purgado ya habia borrado.

Las cachés compartidas de Last.fm (artistas con similares, etiquetas, canciones top, duraciones, memoria de
candidatos y su contabilidad) no son de ningun usuario, asi que `purge-data` no deja linea de diario por ellas y una
copia anterior al purgado las devuelve en silencio. Decision del owner (2026-11-23): avisar y que el operador vuelva
a purgar a mano, sin tipo de diario nuevo ni migracion.

* Lo escribe la reconciliacion cuando reaplico alguna linea `external_account_unlinked`: significa que hubo un
  purgado posterior a la copia (`reconciliation_run`, paso 4b).
* Lo borra `purge-data` al terminar (`instance_purge`): entonces el purgado esta hecho otra vez. Asi el aviso dura
  literalmente hasta que se actua, y sobrevive a reinicios porque es un fichero del directorio de instancia.
* Contenido: que paso, que ejecutar y cuando se detecto, con recuentos. Ningun `user_id`, seudonimo ni digest.
"""

from __future__ import annotations

import logging
import os
import secrets
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

PURGE_PENDING_MARKER_NAME = "lastfm-purge-pending"
PURGE_COMMAND = "melora lastfm purge-data --yes"

_FILE_MODE = 0o600
_O_BINARY = getattr(os, "O_BINARY", 0)


def write_purge_pending_marker(instance_directory: Path, *, unlink_lines: int, now: datetime | None = None) -> bool:
    """Escribe el marcador de forma atomica, modo 0600. Devuelve `False` si ya existia (se deja intacto: conserva
    la fecha de la primera deteccion, y una reconciliacion repetida no lo mueve)."""
    marker = instance_directory / PURGE_PENDING_MARKER_NAME
    if marker.exists():
        return False
    detected = (now or datetime.now(UTC)).isoformat()
    content = (
        "Purgado de datos de Last.fm pendiente (ToS 9.3)\n"
        f"detectado: {detected}\n"
        f"vinculos desvinculados que el diario reaplico: {unlink_lines}\n"
        "\n"
        "La copia restaurada es anterior a un purgado de datos de Last.fm. Las cachés compartidas de Last.fm\n"
        "(artistas y sus similares, etiquetas, canciones top, duraciones, memoria de candidatos y su contabilidad)\n"
        "no dejan linea en el diario y han vuelto con la copia. Los datos por usuario ya se volvieron a purgar.\n"
        "\n"
        f"Ejecuta: {PURGE_COMMAND}\n"
        "Ese comando borra este fichero al terminar. No lo borres a mano.\n"
    )
    temporary = marker.with_name(f".{marker.name}.{secrets.token_hex(8)}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, _FILE_MODE)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        # `link` falla si existe: no pisa un marcador creado entre la comprobacion y aqui.
        try:
            os.link(temporary, marker)
        except FileExistsError:
            return False
    finally:
        temporary.unlink(missing_ok=True)
    return True


def clear_purge_pending_marker(instance_directory: Path) -> None:
    """Borra el marcador. El purgado ya esta confirmado: un fallo aqui deja un aviso de mas, que es el lado seguro,
    asi que se registra y no se propaga. Sólo la clase del error al log: el mensaje puede llevar rutas."""
    try:
        (instance_directory / PURGE_PENDING_MARKER_NAME).unlink(missing_ok=True)
    except OSError as error:
        logger.error("lastfm.purge_pending_marker.clear_failed error=%s", type(error).__name__)
