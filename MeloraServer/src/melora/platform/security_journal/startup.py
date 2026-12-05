"""Arranque del diario de seguridad en `api` (M24a-1a S5, ADR-0039 §6, spec m24a-users §1.3).

Orden en la preparacion de `api`: relleno del digest -> verificacion S4 (`verify_journal`) -> compuerta de
restauracion (y reconciliacion) -> `journal_initialized` si `journal_generation = 0` -> vaciado de pendientes
(con checkpoint) (`initialize_and_flush_journal`). Despues, un vaciado periodico.

Los mensajes de error no llevan datos de usuario: solo rutas de instancia y la causa.
"""

from __future__ import annotations

import asyncio
import functools
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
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
from melora.platform.security_journal.format import GENESIS_PREV
from melora.platform.security_journal.reconcile import JournalReconciliationError, read_journal_fields
from melora.platform.security_journal.writer import (
    JournalCorrupt,
    JournalUnavailable,
    LockedLineReader,
    _FileTail,
    build_line_from_mirror_row,
    flush,
    journal_path,
    read_journal_line_hashes,
    read_journal_tail,
    stage,
)

logger = logging.getLogger(__name__)

#: Suposicion aceptada (spec m24a-users §1.3): cada 60 s.
FLUSH_INTERVAL_SECONDS = 60.0

#: Tope de la ventana que el vaciado contrasta CON EL CERROJO puesto. Un diario legitimo son eventos de seguridad
#: (altas, contrasenas, traspasos): decenas de miles de lineas serian anos de uso. Estimacion, NO medida: una
#: pasada de 50 000 lineas costaria del orden de centenares de ms hasta ~2 s (hash y lectura de fichero), y la
#: lectura de filas esta acotada por `_WINDOW_QUERY_TIMEOUT_MS`; por encima del tope el checkpoint se queda quieto
#: y se registra, en vez de retener el cerrojo.
#:
#: DECISION ACEPTADA, estado sin salida: si se pierde el checkpoint y el diario ya tiene mas de este tope de
#: lineas, la ventana (0, cola] lo supera, nunca se escribe un checkpoint y `FlushOutcome.checkpoint_attests_tail`
#: queda en `False`, de modo que TODAS las copias de seguridad se niegan. Se acepta porque 50 000 eventos de
#: seguridad son anos de uso y porque la alternativa (contrastar sin tope) retendria el cerrojo del diario. La
#: CORREGIDO (2026-11-26): este comentario decia que la salida es «la orden de recuperacion de P9, hasta que
#: exista». Las ordenes de P9 ya existen y NO sirven para este caso, asi que la promesa era falsa en los dos
#: sentidos. Medido: tanto `journal rebuild-from-db` (`rebuild.require_journal_is_lost`, `rebuild.py:95,107`) como
#: `journal import-from-backup` (`journal_import.require_destination_is_empty`) exigen que el diario NO exista, y
#: aqui el diario existe y esta entero: lo que se perdio es el checkpoint. El estado sigue sin salida automatica y
#: necesita intervencion manual. Ver `improvements.md`.
MAX_ATTESTED_WINDOW_LINES = 50_000

#: Limites de la lectura acotada (`_read_mirror_window`: UNA conexion, un `SET LOCAL` y dos sentencias). Corre con
#: el cerrojo del diario puesto en el vaciado, pero se aplica igual en el arranque y en la copia, que no lo tienen.
#: El motor de `api` no pone `statement_timeout` (reconciliacion larga), asi que se pone LOCAL a la transaccion.
#: Lo que acota el cerrojo es el limite de CLIENTE, que envuelve la lectura entera (conectar, `SET LOCAL` y las dos
#: sentencias): 8 s < `LOCK_TIMEOUT_SECONDS` (10 s), de modo que los demas escritores no caen por tiempo de espera
#: antes de que el vaciado suelte. El del servidor es POR SENTENCIA (5 s cada una, no suman 5 s) y solo evita que
#: una consulta colgada siga trabajando en PostgreSQL tras vencer el cliente.
_WINDOW_QUERY_TIMEOUT_MS = 5_000
_WINDOW_QUERY_CLIENT_TIMEOUT_SECONDS = 8.0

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


_STATE_TABLE_EXISTS_SQL = text("SELECT to_regclass('security_journal_state') IS NOT NULL")


async def read_mirror_state_if_present(engine: AsyncEngine) -> MirrorState | None:
    """Como `read_mirror_state`, pero `None` solo si la tabla del espejo no existe (destino sin migrar).

    La ausencia se comprueba de forma explicita en la misma conexion y con el `search_path` vigente. Todo lo demas
    se propaga: una tabla sin su fila unica (`NoResultFound`) es una anomalia, no un primer arranque, y un error
    de la otra tabla del espejo con el estado presente tampoco es un destino sin migrar.
    """
    async with engine.connect() as connection:
        if not (await connection.execute(_STATE_TABLE_EXISTS_SQL)).scalar_one():
            await connection.rollback()
            return None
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
) -> int | None:
    """Valida un checkpoint contra la cola ya leida; `JournalStartupRefused` si lo contradice.

    Devuelve la generacion G del checkpoint cuando es correcto y la cola va por delante (el rango (G, cola] queda
    sin autenticar por el checkpoint y lo contrasta `verify_window_against_mirror`), o `None` si no hay rango.
    SIN checkpoint usable el rango es el diario entero, `0` (cola > 0): la misma lista que el avance del
    checkpoint y la copia (`_window_is_attested`, `verify_exported_journal`); `None` solo con diario vacio.

    Un checkpoint ausente o inverificable NO niega el arranque por si mismo: si se pierde el volumen del llavero y
    la clave viene en linea, la instancia arrancaria bien y solo habria perdido el detector; negarlo la dejaria
    fallando cerrada sin salida. Con el diario perdido la salida es `melora journal import-from-backup`. Se registra como error, porque con contenido ya anexado el detector esta desactivado; el contraste de
    `(0, cola]` con las filas del espejo es lo que lo sustituye.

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
        has_lines = tail is not None and tail.instance_id is not None and tail.last_generation > 0
        return 0 if has_lines else None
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
        return reading.generation if reading.generation < last_generation else None
    raise JournalStartupRefused(_CHECKPOINT_REFUSALS[verdict].format(
        journal=journal_file, checkpoint=checkpoint_file, checkpoint_generation=reading.generation,
        file_generation=last_generation,
        import_note=_IMPORT_NOTE_FILE_LOST if last_generation == 0 else _IMPORT_NOTE_FILE_SHORT,
    ))


# Solo con el fichero PERDIDO la importacion sirve tal cual: empieza por exigir un destino vacio y con un diario
# truncado (que conserva lineas) se niega con salida 2, asi que ahi el operador necesita el paso previo.
_IMPORT_NOTE_FILE_LOST = "El fichero esta vacio o ausente, asi que esa orden sirve tal cual."
_IMPORT_NOTE_FILE_SHORT = (
    "OJO: el fichero conserva lineas, y la importacion se NEGARA mientras exista un diario con contenido (salida 2: "
    "no sobrescribe un diario vivo). Primero hay que APARTAR el diario truncado, sin borrarlo: renombrarlo a otro "
    "nombre en el mismo directorio, porque es la prueba de lo que habia. Despues se ejecuta la orden."
)

_CHECKPOINT_REFUSALS = {
    CheckpointVerdict.TAIL_TRUNCATED: (
        "Al diario de seguridad {journal} le falta la cola: el checkpoint firmado {checkpoint} atestigua hasta "
        "la generacion {checkpoint_generation} y el fichero solo llega a la {file_generation}; no se arranca. "
        "Reponer el fichero del volumen de instancia solo sirve si existe uno mas nuevo; busque primero una "
        "exportacion del diario mas reciente. Si solo conserva la exportacion que viajo en una copia de "
        "seguridad, la orden `melora journal import-from-backup <directorio de la copia>` la importa; como el "
        "checkpoint va por delante, hay que anadir `--accept-journal-loss`, que reconoce que la exportacion es "
        "autentica y completa solo hasta su copia, que los borrados posteriores a ella no se pueden conocer y "
        "que esas cuentas resucitaran (con su identidad real en la auditoria; el administrador puede volver a "
        "eliminarlas a mano). {import_note}"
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


@dataclass(frozen=True, slots=True)
class FlushOutcome:
    appended: int
    #: `False` si, tras el vaciado, el checkpoint vigente no avala la cola. Fuente: `attest_under_lock` en
    #: `flush_and_checkpoint_outcome`, que lo deja en `False` cuando `_window_is_attested` no deja avanzar (ventana
    #: contradicha por el espejo, por encima de `MAX_ATTESTED_WINDOW_LINES`, o fallo al leer filas) y cuando el
    #: checkpoint releido es USABLE pero no coincide con la cola. La cola por debajo del espejo NO llega aqui por
    #: esa via: `flush` (`_append_pending`) lanza `JournalCorrupt` antes de llamar al callback. Solo la copia de
    #: seguridad lo convierte en fallo; el arranque y el vaciado periodico no lanzan por ello.
    checkpoint_attests_tail: bool
    #: `(generacion, sha256)` que el checkpoint vigente avalaba al terminar el vaciado, releido bajo el cerrojo.
    #: `None` si no habia nada avalado (checkpoint ausente o inverificable, cola vacia o fallo de lectura). Es lo
    #: que la copia de seguridad vuelve a comprobar sobre el diario que exporta, minutos despues y sin el cerrojo.
    attested: tuple[int, str] | None = None


async def flush_and_checkpoint_outcome(
    engine: AsyncEngine, journal_file: Path, keyring: Keyring, checkpoint_file: Path
) -> FlushOutcome:
    """Como `flush_and_checkpoint`, pero comunica ademas si el checkpoint vigente avala la cola. No lanza por ello."""
    attests_tail = True
    attested: tuple[int, str] | None = None

    async def attest_under_lock(tail: _FileTail, reader: LockedLineReader) -> None:
        # H2: corre con el bloqueo del diario puesto, asi que el checkpoint corresponde a la cola leida y las
        # filas que se leen aqui no pueden ser marcadas por otro proceso entre la lectura y la firma.
        # N2: tambien sin anexar, para recuperar un checkpoint atrasado; `write_checkpoint` no reescribe
        # si ya esta al dia. Una cola vacia (sin `instance_id`) no tiene nada que firmar.
        nonlocal attests_tail, attested
        if not isinstance(reader, LockedLineReader):
            # La garantia del testigo (`run_in_use`: `flush` no suelta el cerrojo mientras se firma) solo la da
            # este lector. Firmar sin el perderia esa garantia en silencio, asi que se falla.
            raise TypeError("attest_under_lock exige el LockedLineReader de `flush`")
        if tail.instance_id is None:
            return
        contrasted_after = await _window_is_attested(engine, checkpoint_file, keyring, tail, reader)
        if contrasted_after is None:
            attests_tail = False
            return  # no se avanza: firmar la cola daria por buena una falsificacion de la ventana
        sign = functools.partial(
            write_checkpoint,
            checkpoint_file,
            keyring,
            tail.last_generation,
            tail.last_sha256,
            tail.instance_id,
            sha256_at_generation=reader,
            contrasted_after=contrasted_after,
        )
        try:
            # La escritura ocupa el testigo de uso del lector, asi `flush` no suelta el cerrojo mientras un hilo
            # huerfano (tras una cancelacion) sigue firmando.
            await asyncio.to_thread(reader.run_in_use, sign)
        except OSError as error:
            logger.error("security_journal.checkpoint_failed (%s)", type(error).__name__)
        # `write_checkpoint` se niega sin lanzar; la unica forma de saberlo es releer, aun bajo el bloqueo. Tambien
        # tras un `OSError`: con el disco lleno el checkpoint vigente puede seguir atrasado y la cola sin avalar.
        reading = await asyncio.to_thread(read_checkpoint, checkpoint_file, keyring, tail.instance_id)
        if reading.state is CheckpointState.USABLE:
            attests_tail = (reading.generation, reading.sha256) == (tail.last_generation, tail.last_sha256)
            if attests_tail:
                attested = (tail.last_generation, tail.last_sha256)

    appended = await flush(engine, journal_file, attest_under_lock)
    return FlushOutcome(appended, attests_tail, attested)


async def _window_is_attested(
    engine: AsyncEngine,
    checkpoint_file: Path,
    keyring: Keyring,
    tail: _FileTail,
    reader: LockedLineReader,
) -> int | None:
    """Generacion DESDE la que se contrasto la ventana, o `None` si no se puede avanzar. Se llama con el cerrojo.

    `None` si la ventana que el checkpoint no autentica contradice las filas del espejo, o si la cola esta por
    debajo del mayor anexado del espejo. El numero devuelto es el checkpoint que se leyo (0 si no habia): quien
    firma lo pasa a `write_checkpoint` para que se niegue si el checkpoint cambio en el hueco de la consulta.

    Con checkpoint usable la ventana es (G, cola]. SIN checkpoint usable es el diario entero (0, cola], y se
    contrasta ANTES de dejar escribir el primero: si no, el vaciado periodico firmaria en menos de un minuto una
    cadena reescrita y recalculada tras borrar o corromper el checkpoint, y la copia la exportaria y la firmaria.

    Por que contrastar (0, cola] no niega nada legitimo (fuente: `_READ_JOURNALED_WINDOW_SQL` y su comentario):
    las generaciones SIN fila se omiten, asi que una instancia nueva y una base restaurada pasan; y las filas de
    `security_journal_entry` nunca se borran ni se modifican salvo su `journaled_at` (medido: el unico `UPDATE`
    de `src` sobre esa tabla es `_MARK_JOURNALED_SQL` en `writer.py`, y no hay `DELETE`).

    Un fallo al leer las filas tambien niega: no se firma lo que no se pudo comprobar. Se comunica, no se lanza
    (politica de los llamadores). Por encima de `MAX_ATTESTED_WINDOW_LINES` no se contrasta ni se avanza: es un
    estado degradado que se registra, en vez de retener el cerrojo del diario (que haria caer por tiempo de
    espera a todos los demas escritores).
    """
    assert tail.instance_id is not None
    signed = await asyncio.to_thread(read_checkpoint, checkpoint_file, keyring, tail.instance_id)
    after = 0
    if signed.state is CheckpointState.USABLE and signed.generation is not None:
        after = signed.generation
    if tail.last_generation - after > MAX_ATTESTED_WINDOW_LINES:
        logger.error(
            "security_journal.checkpoint_window_too_large (%d lines > %d); the checkpoint does not advance",
            tail.last_generation - after, MAX_ATTESTED_WINDOW_LINES,
        )
        return None
    try:
        # UNA lectura acotada con el cerrojo puesto: el techo anexado y las filas de (after, cola] (vacia si el
        # checkpoint ya esta en la cola o por delante).
        window = await _read_mirror_window(engine, after, tail.last_generation)
        if window.max_journaled_generation is not None and window.max_journaled_generation > tail.last_generation:
            # Mismo contraste que el arranque (`verify_journal_against_mirror`): al fichero le faltan lineas que
            # el espejo dio por anexadas. Bajo el cerrojo nadie anexa, luego el espejo no puede ir
            # legitimamente por delante del fichero.
            logger.error(
                "security_journal.checkpoint_tail_below_appended (mirror=%d file=%d); the checkpoint does not advance",
                window.max_journaled_generation, tail.last_generation,
            )
            return None
        await _check_rows_against_file(window.rows, tail.instance_id, after, tail.last_generation, reader.hashes)
    except JournalWindowMismatch as error:
        logger.error("security_journal.checkpoint_window_mismatch (%s)", error)
        return None
    except Exception as error:  # noqa: BLE001 - no se avanza sin comprobar; la causa es solo el tipo
        logger.error("security_journal.checkpoint_window_unverified (%s)", type(error).__name__)
        return None
    return after


async def flush_and_checkpoint(
    engine: AsyncEngine, journal_file: Path, keyring: Keyring, checkpoint_file: Path
) -> int:
    """Vacia pendientes y deja el checkpoint al dia con la cola, anexe o no. Un fallo del checkpoint no tumba el vaciado.

    Es la API de los llamadores de peticion y del vaciado periodico: su contrato (devuelve lo anexado, nunca lanza
    por el checkpoint) no cambia. Quien necesite el veredicto del checkpoint usa `flush_and_checkpoint_outcome`.
    """
    return (await flush_and_checkpoint_outcome(engine, journal_file, keyring, checkpoint_file)).appended


def default_checkpoint_file() -> Path:
    return security_journal_checkpoint_directory() / CHECKPOINT_FILE_NAME


def _verify_file(
    state: MirrorState, journal_file: Path, keyring: Keyring, checkpoint_file: Path
) -> tuple[int, int] | None:
    """Devuelve `(G, cola)` si queda un rango (G, cola] por contrastar con el espejo; `None` en el caso normal."""
    # El checkpoint se lee ANTES que la cola: se escribe bajo el cerrojo del diario y despues de la cola que
    # firma, asi que leido antes nunca puede ir por delante de una cola leida despues (otra replica anexando).
    reading = read_checkpoint(checkpoint_file, keyring, state.instance_id)
    tail = verify_journal_against_mirror(state, journal_file)
    checkpoint_generation = verify_checkpoint_against_tail(state, reading, tail, journal_file, checkpoint_file)
    if checkpoint_generation is None or tail is None:
        return None
    return checkpoint_generation, tail.last_generation


# Comprobacion del rango (G, cola] (M25, ADR-0044 §7.8 y la decision 8). El checkpoint solo autentica el diario
# hasta G; `break_glass`, `user_deletion` y el paso 2 de la reconciliacion (`reconcile.py`, la llamada a `flush`
# con `ReconciliationFlush`) vacian sin callback, asi que la ventana se abre de forma rutinaria y, sin esto, reescribir ahi una linea (recalculando la cadena desde G, SHA-256 sin clave) la daria por buena.
# Por que NO hay falso positivo:
#  1. Base restaurada: las generaciones por encima del contador restaurado no tienen fila y se omiten; las filas
#     del espejo nunca se borran (no hay `DELETE FROM security_journal_entry` en `src`).
#  2. Retraso legitimo del checkpoint (break-glass): las filas existen y coinciden con el fichero.
#  3. No tapa la compuerta de restauracion: salta con `contador < ultima_del_fichero`; entonces las generaciones
#     por encima del contador no tienen fila (se omiten) y las de debajo coinciden.
#  4. Solo filas con `journaled_at` NO NULO: una pendiente con generacion <= cola existe de verdad tras una
#     restauracion y contrastarla es el paso 2 de la reconciliacion; hacerlo aqui lo duplicaria ANTES de la
#     compuerta.
# El mensaje lleva generaciones y rutas, nunca un `subject_digest`.
_READ_JOURNALED_WINDOW_SQL = text(
    "SELECT generation, kind, subject_digest, digest_key_version, payload, at "
    "FROM security_journal_entry "
    "WHERE journaled_at IS NOT NULL AND generation > :after AND generation <= :until "
    "ORDER BY generation ASC"
)


_SET_LOCAL_STATEMENT_TIMEOUT_SQL = text("SELECT set_config('statement_timeout', :milliseconds, true)")


@dataclass(frozen=True, slots=True)
class MirrorWindow:
    #: Mayor `generation` anexada del espejo (`None` si nunca se anexo nada).
    max_journaled_generation: int | None
    #: Filas anexadas de `(after, until]`, en orden de generacion.
    rows: list[Any]


async def _read_mirror_window(engine: AsyncEngine, after: int, until: int) -> MirrorWindow:
    """Techo anexado y filas de (after, until] en UNA conexion, con limite de servidor (LOCAL) y de cliente.

    Un viaje y un limite (ver `_WINDOW_QUERY_CLIENT_TIMEOUT_SECONDS`): quien la llama con el cerrojo puesto no
    retiene mas que ese limite. Lanza `TimeoutError` o `DBAPIError`.
    """
    async with asyncio.timeout(_WINDOW_QUERY_CLIENT_TIMEOUT_SECONDS):
        async with engine.connect() as connection:
            await connection.execute(_SET_LOCAL_STATEMENT_TIMEOUT_SQL, {"milliseconds": str(_WINDOW_QUERY_TIMEOUT_MS)})
            mirror = await read_mirror_state_on(connection)
            rows = (await connection.execute(_READ_JOURNALED_WINDOW_SQL, {"after": after, "until": until})).all()
            await connection.rollback()
    return MirrorWindow(mirror.max_journaled_generation, list(rows))


async def read_appended_ceiling_bounded(engine: AsyncEngine) -> int | None:
    """Techo anexado del espejo con los mismos limites de tiempo que el contraste (la copia de seguridad)."""
    return (await _read_mirror_window(engine, 0, 0)).max_journaled_generation


class JournalWindowMismatch(Exception):
    """Una linea de (after, until] no coincide con su fila del espejo. Sin datos de usuario."""

    def __init__(self, after: int, until: int, generation: int) -> None:
        super().__init__(
            f"una linea del diario entre la generacion {after + 1} y la {until} no coincide con la fila del "
            f"espejo de la generacion {generation}"
        )


async def verify_window_against_mirror(
    engine: AsyncEngine,
    instance_id: str,
    after: int,
    until: int,
    read_line_hashes: Callable[[int, int], Mapping[int, str | None]],
) -> None:
    """UNICA comprobacion del rango (after, until]: cada fila anexada debe reconstruir la linea de su generacion.

    La usan el arranque (`verify_journal`), el avance del checkpoint (`_window_is_attested`) y la copia de
    seguridad sobre el diario ya exportado (`database_dump.verify_exported_journal`): que viviera en un solo
    sitio es como nacio el defecto de la ventana abierta. `read_line_hashes(first, last)` devuelve el sha256
    de cada linea (o `None` si falta o es ilegible) y lo pone quien llama, porque bajo el cerrojo del diario hay
    que leer por el descriptor que ya lo tiene y el arranque abre el fichero. Filas ANTES que el fichero: una fila
    anexada implica linea ya escrita, asi que el fichero leido despues la contiene.

    Lanza `JournalWindowMismatch`. Un error de base de datos o de lectura se propaga tal cual.
    """
    window = await _read_mirror_window(engine, after, until)
    await _check_rows_against_file(window.rows, instance_id, after, until, read_line_hashes)


async def _check_rows_against_file(
    rows: list[Any],
    instance_id: str,
    after: int,
    until: int,
    read_line_hashes: Callable[[int, int], Mapping[int, str | None]],
) -> None:
    """Compara las filas ya leidas con el fichero; lanza `JournalWindowMismatch`. Sin filas no lee el fichero."""
    if not rows:
        return
    hashes = await asyncio.to_thread(read_line_hashes, after, until)
    for row in rows:
        generation = int(row.generation)
        if generation == 1:
            previous_hash: str | None = GENESIS_PREV
        else:
            previous_hash = hashes.get(generation - 1)
        file_hash = hashes.get(generation)
        if previous_hash is None or file_hash is None:
            raise JournalWindowMismatch(after, until, generation)
        _, expected_hash = build_line_from_mirror_row(row, instance_id, previous_hash)
        if expected_hash != file_hash:
            raise JournalWindowMismatch(after, until, generation)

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
    window = await asyncio.to_thread(_verify_file, state, journal_file, keyring, checkpoint_file)
    if window is None:
        return  # caso normal (G == cola): ni se leen filas ni se valida la cadena entera
    after, until = window
    if until - after > MAX_ATTESTED_WINDOW_LINES:
        # Arranca y registra, no se niega. Fuente: este mismo modulo (docstring de `verify_checkpoint_against_tail`
        # y `MAX_ATTESTED_WINDOW_LINES`): negarse dejaria la instancia "fallando cerrada sin salida" (con el
        # diario intacto, la importacion se niega), y el fallo seria determinista (con el mismo diario, en cada arranque) y no un error
        # transitorio de la base. El arranque no firma nada, asi que tolerarlo aqui no abre ningun hueco de firma:
        # quien firma es el vaciado (`_window_is_attested`), que aplica este mismo tope y se niega a avanzar el
        # checkpoint; la copia de seguridad tambien se niega mientras no haya checkpoint que avale la cola.
        logger.error(
            "security_journal.startup_window_too_large (%d lines > %d); the window is not contrasted with the "
            "mirror at startup and the checkpoint does not advance until it is recovered",
            until - after, MAX_ATTESTED_WINDOW_LINES,
        )
        return
    try:
        await verify_window_against_mirror(
            engine, state.instance_id, after, until,
            lambda first, last: read_journal_line_hashes(journal_file, first, last),
        )
    except JournalWindowMismatch as error:
        raise JournalStartupRefused(
            f"El diario de seguridad {journal_file}: {error}; no se arranca. "
            "Reponga el fichero del volumen de instancia."
        ) from error
    except (DBAPIError, TimeoutError) as error:
        # Antes que `OSError`: `TimeoutError` lo es, y el fichero no tiene la culpa. Lo que fallo fue la consulta
        # de filas del espejo (vencimiento del servidor = `DBAPIError`, del cliente = `TimeoutError`).
        raise JournalStartupRefused(
            f"No se pudo comprobar el diario de seguridad {journal_file} contra la base de datos "
            f"({type(error).__name__}); no se arranca. El fichero no se ha dado por malo: compruebe que la base "
            "responde y vuelva a arrancar."
        ) from error
    except (OSError, JournalCorrupt, JournalUnavailable) as error:
        raise JournalStartupRefused(
            f"El diario de seguridad {journal_file} no se puede leer ({type(error).__name__}); no se arranca. "
            "Reponga el fichero del volumen de instancia."
        ) from error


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
