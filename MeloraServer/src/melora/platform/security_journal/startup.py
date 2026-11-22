"""Arranque del diario de seguridad en `api` (M24a-1a S5, ADR-0039 §6, spec m24a-users §1.3).

Orden en la preparacion de `api`: relleno del digest -> verificacion S4 (`verify_journal`) -> compuerta de
restauracion (y reconciliacion) -> `journal_initialized` si `journal_generation = 0` -> vaciado de pendientes
(con checkpoint) (`initialize_and_flush_journal`). Despues, un vaciado periodico.

Los mensajes de error no llevan datos de usuario: solo rutas de instancia y la causa.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.data.engine import create_app_engine
from melora.platform.config import (
    Settings,
    security_journal_checkpoint_directory,
    security_journal_directory,
)
from melora.platform.errors import ConfigurationError
from melora.platform.keyring import Keyring
from melora.platform.security_journal.checkpoint import (
    CHECKPOINT_FILE_NAME,
    CheckpointReading,
    CheckpointState,
    CheckpointVerdict,
    classify_checkpoint,
    read_checkpoint,
    write_checkpoint,
)
from melora.platform.security_journal.reconcile import JournalReconciliationError, read_journal_fields
from melora.platform.security_journal.writer import (
    JournalCorrupt,
    JournalUnavailable,
    _FileTail,
    flush,
    journal_path,
    read_journal_tail,
    stage,
)

logger = logging.getLogger(__name__)

#: Suposicion aceptada (spec m24a-users §1.3): cada 60 s.
FLUSH_INTERVAL_SECONDS = 60.0

_READ_MIRROR_SQL = text(
    "SELECT instance_id, journal_generation, "
    "(SELECT MAX(generation) FROM security_journal_entry WHERE journaled_at IS NOT NULL) "
    "AS max_journaled_generation "
    "FROM security_journal_state"
)
_LOCK_GENERATION_SQL = text("SELECT journal_generation FROM security_journal_state FOR UPDATE")


class JournalStartupRefused(ConfigurationError):
    """S4: el espejo y el fichero no concuerdan; `api` no arranca. Sin datos de usuario."""


@dataclass(frozen=True, slots=True)
class MirrorState:
    instance_id: str
    generation: int
    #: Mayor `generation` con `journaled_at`; `None` si nunca se anexo nada. Sustituye al booleano "hay algo
    #: anexado" (derivable: `is not None`) para que no haya dos campos que puedan contradecirse.
    max_journaled_generation: int | None


async def read_mirror_state_on(connection: AsyncConnection) -> MirrorState:
    """Lee el espejo con la conexion dada, sin abrir ni cerrar transaccion.

    La copia de seguridad la llama desde una transaccion `REPEATABLE READ` para que H_b describa la misma
    instantanea que el volcado. Vive aqui porque solo este paquete puede nombrar las tablas del espejo.
    """
    row = (await connection.execute(_READ_MIRROR_SQL)).one()
    max_journaled = row.max_journaled_generation
    return MirrorState(
        str(row.instance_id),
        int(row.journal_generation),
        None if max_journaled is None else int(max_journaled),
    )


async def read_mirror_state(engine: AsyncEngine) -> MirrorState:
    async with engine.connect() as connection:
        state = await read_mirror_state_on(connection)
        await connection.rollback()
    return state


def verify_journal_against_mirror(state: MirrorState, journal_file: Path) -> _FileTail | None:
    """Senal S4 (ADR-0010 §3.3.3): lanza `JournalStartupRefused` si el fichero no es el diario de esta instancia.

    Devuelve la cola leida (`None` si el fichero esta ausente o vacio) para que quien la necesite no vuelva a
    leer el fichero bajo su cerrojo.

    Un fichero con contenido debe llevar siempre el `instance_id` del espejo. Un fichero ausente o vacio solo
    se tolera si nunca se anexo nada (ninguna fila con `journaled_at`): un fallo entre el primer `stage` y el
    primer vaciado no pierde nada y el vaciado lo repone. Si el espejo ya anexo algo, la ausencia es perdida.

    NO rechaza el diario por delante del espejo (`tail.last_generation > state.generation`): eso no es S4 sino
    S2 (base restaurada de una copia anterior), y lo detecta la compuerta de restauracion
    (`backup/restore_gate.py`, `mirror_generation < journal_last_generation`), que dispara la reconciliacion.
    Rechazarlo aqui impedia que la compuerta llegara a evaluarse. No volver a meter ese rechazo.

    La direccion contraria SI se rechaza: si el mayor `generation` ya anexado segun el espejo supera la cola del
    fichero, al diario le faltan lineas que se dieron por escritas (huella de suprimir una linea). No tapa a la
    compuerta porque son excluyentes: la compuerta salta con `contador < ultima_del_fichero` y esta con
    `max_anexado > ultima_del_fichero`; juntas darian `contador < ultima < max_anexado <= contador`, imposible
    porque `stage()` (`writer.py`) inserta la fila y sube el contador en la misma transaccion, asi que toda
    fila tiene `generation <= contador`.
    """
    try:
        tail = read_journal_tail(journal_file)
    except FileNotFoundError:
        tail = None
    except (OSError, JournalCorrupt, JournalUnavailable) as error:
        raise JournalStartupRefused(
            f"El diario de seguridad {journal_file} no se puede leer ({type(error).__name__}); no se arranca."
        ) from error
    if tail is None or tail.instance_id is None:
        if state.generation > 0 and state.max_journaled_generation is not None:
            raise JournalStartupRefused(
                f"Falta el diario de seguridad {journal_file} y el espejo dice que ya se anexo contenido; "
                "no se arranca. Restaure el fichero del volumen de instancia."
            )
        return None
    if tail.instance_id != state.instance_id:
        raise JournalStartupRefused(
            f"El diario de seguridad {journal_file} pertenece a otra instancia; no se arranca."
        )
    if state.max_journaled_generation is not None and state.max_journaled_generation > tail.last_generation:
        raise JournalStartupRefused(
            f"Al diario de seguridad {journal_file} le faltan lineas que el espejo dice que ya se anexaron "
            f"(el espejo llega a la generacion {state.max_journaled_generation} y el fichero a la "
            f"{tail.last_generation}); no se arranca. Reponga el fichero del volumen de instancia; "
            "restaurar la base no lo arregla."
        )
    return tail


def verify_checkpoint_against_tail(
    state: MirrorState,
    reading: CheckpointReading,
    tail: _FileTail | None,
    journal_file: Path,
    checkpoint_file: Path,
) -> None:
    """Valida un checkpoint contra la cola ya leida; `JournalStartupRefused` si lo contradice.

    Un checkpoint ausente o inverificable NO niega el arranque: si se pierde el volumen del llavero y la clave
    viene en linea, la instancia arrancaria bien y solo habria perdido el detector; negarlo la dejaria fallando
    cerrada sin salida, porque la orden que reconstruye el diario desde el espejo es de P9 y aun no existe.
    Se registra como error, porque con contenido ya anexado el detector esta desactivado.

    Solo se niega con un checkpoint USABLE cuyo veredicto no es `CORRECT`. Los mensajes llevan rutas,
    generaciones y causa; nunca un `subject_digest`. Un `sha256` de linea y las generaciones no son datos
    personales.
    """
    if reading.state is not CheckpointState.USABLE:
        reason = reading.reason.value if reading.reason is not None else "none"
        mirror_content = (
            f"el espejo llega a la generacion {state.max_journaled_generation}"
            if state.max_journaled_generation is not None
            else "el espejo nunca anexo nada (arranque nuevo)"
        )
        logger.error(
            "security_journal.checkpoint_not_usable state=%s reason=%s; %s",
            reading.state.value, reason, mirror_content,
        )
        return
    assert reading.generation is not None and reading.sha256 is not None
    last_generation = 0 if tail is None or tail.instance_id is None else tail.last_generation
    if reading.generation > last_generation:
        sha_at_generation = None  # el veredicto sale sin necesitar ningun sha
    elif tail is not None and reading.generation == last_generation:
        sha_at_generation = tail.last_sha256
    else:
        sha_at_generation = _sha256_at_generation(journal_file, reading.generation)
    verdict = classify_checkpoint(
        checkpoint_generation=reading.generation,
        checkpoint_sha256=reading.sha256,
        last_file_generation=last_generation,
        sha256_at_checkpoint_generation=sha_at_generation,
    )
    if verdict is CheckpointVerdict.CORRECT:
        return
    raise JournalStartupRefused(_CHECKPOINT_REFUSALS[verdict].format(
        journal=journal_file, checkpoint=checkpoint_file, checkpoint_generation=reading.generation,
        file_generation=last_generation,
    ))


_CHECKPOINT_REFUSALS = {
    CheckpointVerdict.TAIL_TRUNCATED: (
        "Al diario de seguridad {journal} le falta la cola: el checkpoint {checkpoint} llega a la generacion "
        "{checkpoint_generation} y el fichero a la {file_generation}; no se arranca. Reponga el fichero del "
        "volumen de instancia."
    ),
    CheckpointVerdict.TAIL_REPLACED: (
        "El contenido del diario de seguridad {journal} se reescribio: la linea de la generacion "
        "{checkpoint_generation} no coincide con el checkpoint {checkpoint}; no se arranca. Reponga el fichero "
        "del volumen de instancia."
    ),
    CheckpointVerdict.LINE_MISSING: (
        "Al diario de seguridad {journal} le falta la linea de la generacion {checkpoint_generation} que el "
        "checkpoint {checkpoint} da por escrita (el fichero llega a la {file_generation}); no se arranca. "
        "Reponga el fichero del volumen de instancia."
    ),
}


def _sha256_at_generation(journal_file: Path, generation: int) -> str | None:
    """`sha256` de la linea de `generation`, o `None` si no existe. Solo se llama con el checkpoint por detras.

    Si la cadena no se puede leer o validar se niega el arranque: un checkpoint valido junto a un fichero ilegible
    es en si mismo senal de manipulacion. Se busca por numero de generacion, asi que un anexo concurrente entre
    la lectura de la cola y esta no cambia el resultado.
    """
    try:
        fields = read_journal_fields(journal_file)
    except JournalReconciliationError as error:
        raise JournalStartupRefused(
            f"Hay un checkpoint valido pero el diario de seguridad {journal_file} no se puede leer o su cadena no "
            f"es valida ({type(error).__name__}); no se arranca. Reponga el fichero del volumen de instancia."
        ) from error
    for line in fields:
        if line["generation"] == generation:
            return str(line["sha256"])
    return None


async def initialize_journal(engine: AsyncEngine) -> bool:
    """Escribe `journal_initialized` si `journal_generation = 0`; devuelve si lo escribio.

    La comprobacion va DENTRO del `FOR UPDATE` del contador: con dos `api`, el segundo ve `generation > 0`.
    """
    async with engine.connect() as connection:
        async with connection.begin():
            generation = (await connection.execute(_LOCK_GENERATION_SQL)).scalar_one()
            if int(generation) != 0:
                return False
            await stage(connection, "journal_initialized", {}, None)
    return True


async def flush_and_checkpoint(
    engine: AsyncEngine, journal_file: Path, keyring: Keyring, checkpoint_file: Path
) -> int:
    """Vacia pendientes y deja el checkpoint al dia con la cola, anexe o no. Un fallo del checkpoint no tumba el vaciado."""
    def write_under_lock(tail: _FileTail, sha256_at_generation: Callable[[int], str | None]) -> None:
        # H2: corre con el bloqueo del diario puesto, asi que el checkpoint corresponde a la cola leida.
        # N2: tambien sin anexar, para recuperar un checkpoint atrasado; `write_checkpoint` no reescribe
        # si ya esta al dia. Una cola vacia (sin `instance_id`) no tiene nada que firmar.
        if tail.instance_id is None:
            return
        try:
            write_checkpoint(
                checkpoint_file,
                keyring,
                tail.last_generation,
                tail.last_sha256,
                tail.instance_id,
                sha256_at_generation=sha256_at_generation,
            )
        except OSError as error:
            logger.error("security_journal.checkpoint_failed (%s)", type(error).__name__)

    return await flush(engine, journal_file, write_under_lock)


def default_checkpoint_file() -> Path:
    return security_journal_checkpoint_directory() / CHECKPOINT_FILE_NAME


def _verify_file(state: MirrorState, journal_file: Path, keyring: Keyring, checkpoint_file: Path) -> None:
    # El checkpoint se lee ANTES que la cola: se escribe bajo el cerrojo del diario y despues de la cola que
    # firma, asi que leido antes nunca puede ir por delante de una cola leida despues (otra replica anexando).
    reading = read_checkpoint(checkpoint_file, keyring, state.instance_id)
    tail = verify_journal_against_mirror(state, journal_file)
    verify_checkpoint_against_tail(state, reading, tail, journal_file, checkpoint_file)


async def verify_journal(
    engine: AsyncEngine, journal_directory: Path, keyring: Keyring, checkpoint_file: Path
) -> None:
    """Primera fase del arranque: S4 y checkpoint. No escribe nada.

    `keyring` y `checkpoint_file` son obligatorios a proposito: con un valor por omision que se salte la
    validacion, un llamador que los olvide dejaria de validar sin que nadie se entere.
    """
    journal_file = journal_path(journal_directory)
    # Orden obligatorio: PRIMERO el espejo y DESPUES el fichero. Con otra replica de `api` vaciando a la vez,
    # leer el fichero primero y el espejo despues puede dar un falso "perdio lineas" (el espejo avanzo entre
    # las dos lecturas). Al reves, el fichero solo puede ir por delante, que se tolera.
    state = await read_mirror_state(engine)
    # La lectura toma el bloqueo del diario (H2) y puede esperar: fuera del bucle de eventos.
    await asyncio.to_thread(_verify_file, state, journal_file, keyring, checkpoint_file)


async def initialize_and_flush_journal(
    engine: AsyncEngine, journal_directory: Path, keyring: Keyring, checkpoint_file: Path
) -> None:
    """Tercera fase del arranque, DESPUES de la compuerta: inicializa y vacia pendientes."""
    journal_file = journal_path(journal_directory)
    if await initialize_journal(engine):
        logger.info("security_journal.initialized")
    try:
        await flush_and_checkpoint(engine, journal_file, keyring, checkpoint_file)
    except JournalCorrupt as error:
        raise JournalStartupRefused(
            f"El diario de seguridad {journal_file} esta corrupto; no se arranca."
        ) from error


async def verify_security_journal(settings: Settings, keyring: Keyring, checkpoint_file: Path) -> None:
    """Fase 1 de `api` (antes de la compuerta): abre su conexion como `melora_app`."""
    engine = create_app_engine(settings)
    try:
        await verify_journal(engine, security_journal_directory(), keyring, checkpoint_file)
    finally:
        await engine.dispose()


async def initialize_security_journal(settings: Settings, keyring: Keyring) -> None:
    """Fase 3 de `api` (despues de la compuerta): abre su conexion como `melora_app`."""
    engine = create_app_engine(settings)
    try:
        await initialize_and_flush_journal(engine, security_journal_directory(), keyring, default_checkpoint_file())
    finally:
        await engine.dispose()


async def run_periodic_flush(
    engine: AsyncEngine,
    keyring_provider: Callable[[], Keyring],
    *,
    journal_directory: Path | None = None,
    checkpoint_file: Path | None = None,
    interval_seconds: float = FLUSH_INTERVAL_SECONDS,
) -> None:
    """Vaciado periodico; se detiene al cancelar la tarea. Un fallo se registra y el bucle sigue."""
    journal_file = journal_path(journal_directory or security_journal_directory())
    target = checkpoint_file or default_checkpoint_file()
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await flush_and_checkpoint(engine, journal_file, keyring_provider(), target)
        except Exception as error:  # noqa: BLE001 - la salud (S6) lo vera como pendientes; aqui solo el tipo
            logger.error("security_journal.periodic_flush_failed (%s)", type(error).__name__)
