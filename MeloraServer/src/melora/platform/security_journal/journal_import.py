"""Importacion de una exportacion del diario de seguridad aportada por el operador (M25 P9 S5a, ADR-0044 decision 7).

Caso: se perdio el volumen `instance` Y la base es una restauracion (puede ir por detras del diario). El operador
aporta la exportacion que viajo en la copia. Se valida entera y SOLO entonces se escribe; nada a medias.

Validaciones, en este orden (las baratas y sin secreto primero; el MAC y el espejo despues):
1. forma y cadena (`parse_line`, `validate_chain`), y dos registros distintos con la misma generacion;
2. pertenencia: el `instance_id` de la exportacion es el de `security_journal_state`;
3. fusion: dos seudonimos distintos para el mismo `subject_digest` entre los `user_deleted` VIGENTES (los superados
   por un `tombstones_overridden` quedan fuera: un sujeto resucitado y vuelto a borrar tiene dos legitimos);
4. el bloque del manifiesto describe exactamente lo importado (lineas, ultima generacion, ultimo sha256);
5. MAC de exportacion (necesita el llavero; sin la version de clave, fallo cerrado);
6. cruce con el espejo: toda generacion `<= H_b` se recomputa byte a byte desde su fila (`build_line_from_mirror_row`);
7. punto de control: el del volumen `keyring` SOBREVIVE a la perdida de `instance`. Si es usable, se contrasta con
   `classify_checkpoint` (la funcion que decide en el arranque) y solo se acepta `CORRECT`: por delante
   (`TAIL_TRUNCATED`, la exportacion no es la mas reciente) o con otro sha en su generacion (`TAIL_REPLACED`,
   tambien POR DETRAS) se rechaza. Solo `TAIL_TRUNCATED` admite salida, con `accept_journal_loss`: se aparta el
   punto de control y se resiembra con la cola de la exportacion. Ausente o no usable NO rechaza: es la maquina limpia, donde el MAC de la
   exportacion hace de punto de control (ADR-0044 decision 7 punto 8).
   **Invariante: la importacion solo escribe si el arranque va a aceptar el resultado.**

**LIMITE, medido y a decir al operador:** la cadena de hashes es SHA-256 SIN CLAVE, asi que una linea forjada pasa
`parse_line`; y no ve el truncamiento de la COLA. Lo unico que lo ve es el MAC. Aun asi, un MAC valido prueba que la
exportacion es autentica y completa HASTA ESA COPIA, no que sea la mas reciente (`FRESHNESS_LIMIT`).

**DISCREPANCIA CON LA DECISION 7 PUNTO 5, sin resolver aqui:** el ADR pide una etiqueta propia
(`melora.security_journal.export.v1`) y numero de lineas dentro del MAC, pero el PRODUCTOR real
(`export.export_journal`, spec m25-backup §4) firma con `checkpoint_mac` y la etiqueta del punto de control, y
ADR-0044 §7.8 / improvements §2 declaran deliberado que ese MAC "haga de checkpoint". Una exportacion real solo
verifica con `checkpoint_mac`; por eso `_expected_export_mac` es el UNICO sitio que decide la firma y es lo que
hay que tocar cuando el productor cambie. El numero de lineas no esta firmado, pero con generaciones consecutivas
desde 1 es `last_generation`, que si lo esta, y se comprueba aparte.

Ningun mensaje lleva `subject_digest` ni seudonimos: solo recuentos, generaciones y versiones de clave.
"""

from __future__ import annotations

import hmac
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.backup.restore_plan import JOURNAL_EXPORT_MAX_BYTES
from melora.platform.keyring import Keyring
from melora.platform.safe_read import NotARegularFileError, read_regular_file_capped
from melora.platform.security_journal.checkpoint import (
    CheckpointState,
    CheckpointVerdict,
    checkpoint_contradicts_journal,
    checkpoint_mac,
    classify_checkpoint,
    incomplete_set_aside_refusal,
    read_checkpoint,
    restore_superseded_checkpoint,
    set_aside_superseded_checkpoint,
    superseded_checkpoint_names,
    write_checkpoint,
)
from melora.platform.security_journal.format import (
    GENESIS_PREV,
    JournalFormatError,
    parse_line,
    validate_chain,
)
from melora.platform.security_journal.reconcile import JournalReconciliationError, effective_user_deleted
from melora.platform.security_journal.restore_pending import (
    RestoreGateClosedWitness,
    close_restore_gate,
    require_restore_gate_closed,
)
from melora.platform.security_journal.startup import MirrorState, read_mirror_state_on
from melora.platform.security_journal.writer import (
    JournalAlreadyHasContent,
    JournalWrittenButNotClosed,
    build_line_from_mirror_row,
    write_new_journal,
)

logger = logging.getLogger(__name__)

FRESHNESS_LIMIT = (
    "La exportacion es autentica y completa hasta el momento de su copia; NO se puede probar que sea la mas "
    "reciente. Los borrados posteriores a la exportacion mas nueva que exista son incognoscibles."
)

_READ_APPENDED_ENTRIES_SQL = text(
    "SELECT generation, kind, subject_digest, digest_key_version, payload, at "
    "FROM security_journal_entry WHERE journaled_at IS NOT NULL ORDER BY generation ASC"
)


class JournalImportError(JournalReconciliationError):
    """Fallo cerrado de la importacion: no se ha escrito nada. Sin digests ni seudonimos."""


class JournalImportRestoreFailed(JournalImportError):
    """El diario no se escribio, pero el punto de control YA estaba apartado y no se pudo devolver.

    Es la unica subclase en la que SI se toco algo: queda trabajo manual (devolver el fichero apartado). Quien mapee
    `JournalImportError` a «no se toco nada, repetir no ayuda» debe distinguirla.
    """


@dataclass(frozen=True, slots=True)
class JournalImportValidation:
    """Lo que decide la validacion, y lo unico que el camino que escribe usa para decidir. Sin efectos."""

    last_generation: int
    #: Hasta que generacion se recomputo desde el espejo (`H_b`); 0 si el espejo no anexo nada.
    mirror_cross_checked_through: int
    lines_beyond_mirror: int
    checkpoint_state: CheckpointState
    #: Generacion del punto de control usable; `None` si no lo era. Mayor que `last_generation` si `records_lost > 0`.
    checkpoint_generation: int | None
    #: N: suelo de registros que faltan respecto al punto de control; 0 si coincide o no hay uno usable.
    records_lost: int


async def _read_export_and_mirror(
    engine: AsyncEngine, export_file: Path, journal_file: Path
) -> tuple[list[str], MirrorState, Sequence[Any]]:
    require_destination_is_empty(journal_file)
    try:
        raw = read_regular_file_capped(export_file, JOURNAL_EXPORT_MAX_BYTES)
        if raw is None:
            raise JournalImportError("La exportacion del diario desaparecio antes de leerla.")
        if len(raw) > JOURNAL_EXPORT_MAX_BYTES:
            raise JournalImportError("La exportacion del diario supera el tamano maximo admitido.")
        lines = raw.decode("utf-8").splitlines()
    except (NotARegularFileError, OSError, UnicodeDecodeError) as error:
        raise JournalImportError(f"No se pudo leer la exportacion del diario ({type(error).__name__}).") from error
    async with engine.connect() as connection:
        state = await read_mirror_state_on(connection)
        rows = (await connection.execute(_READ_APPENDED_ENTRIES_SQL)).all()
        await connection.rollback()
    return lines, state, rows


async def validate_journal_export(
    engine: AsyncEngine,
    export_file: Path,
    export_block: Mapping[str, Any],
    keyring: Keyring,
    journal_file: Path,
    checkpoint_file: Path,
    *,
    accept_journal_loss: bool,
    acknowledged_records_lost: int | None = None,
) -> JournalImportValidation:
    """Como `import_journal_export` pero SOLO valida: no aparta el punto de control, no escribe diario ni punto."""
    lines, state, rows = await _read_export_and_mirror(engine, export_file, journal_file)
    return validate_journal_import_from_rows(
        state,
        rows,
        lines,
        export_block,
        keyring,
        journal_file,
        checkpoint_file,
        accept_journal_loss=accept_journal_loss,
        acknowledged_records_lost=acknowledged_records_lost,
    )


def validate_journal_import_from_rows(
    state: MirrorState,
    rows: Sequence[Any],
    lines: Sequence[str],
    export_block: Mapping[str, Any],
    keyring: Keyring,
    journal_file: Path,
    checkpoint_file: Path,
    *,
    accept_journal_loss: bool,
    acknowledged_records_lost: int | None = None,
) -> JournalImportValidation:
    """UNICO sitio que decide si se importa y cuanto se pierde (N). Solo lee; `import_journal_from_rows` lo llama.

    Con `accept_journal_loss=False` un punto de control por delante rechaza, igual que al escribir: para ENSENAR N
    antes de que el operador declare, la consola lo llama con la bandera puesta y sin reconocimiento.
    """
    require_destination_is_empty(journal_file)
    last_generation, last_sha256, instance_id, parsed_lines = _validate_export_shape(lines)
    if instance_id != state.instance_id:
        raise JournalImportError(
            "La exportacion pertenece a otra instancia que la base restaurada; no se importa nada."
        )
    _reject_conflicting_pseudonyms(parsed_lines)
    _require_block_matches(export_block, len(lines), last_generation, last_sha256)
    _verify_export_mac(export_block, keyring, instance_id, last_generation, last_sha256)
    cross_checked = _cross_check_against_mirror(state, rows, lines)
    checkpoint_reading = read_checkpoint(checkpoint_file, keyring, instance_id)
    _require_no_incomplete_set_aside(checkpoint_file, checkpoint_reading.state)
    checkpoint_generation = checkpoint_reading.generation if checkpoint_reading.state is CheckpointState.USABLE else None
    records_lost = _require_export_accepted_by_checkpoint(
        checkpoint_generation,
        checkpoint_reading.sha256,
        lines,
        accept_journal_loss=accept_journal_loss,
        acknowledged_records_lost=acknowledged_records_lost,
    )
    return JournalImportValidation(
        last_generation=last_generation,
        mirror_cross_checked_through=cross_checked,
        lines_beyond_mirror=last_generation - cross_checked,
        checkpoint_state=checkpoint_reading.state,
        checkpoint_generation=checkpoint_generation,
        records_lost=records_lost,
    )


@dataclass(frozen=True, slots=True)
class JournalImportResult:
    lines_imported: int
    last_generation: int
    #: Hasta que generacion se recomputo byte a byte desde el espejo (`H_b`); 0 si el espejo no anexo nada.
    mirror_cross_checked_through: int
    #: Lineas por encima de `H_b`: validadas por cadena y MAC, pero sin fila del espejo con la que contrastarlas.
    lines_beyond_mirror: int
    mac_verified: bool
    #: Siempre `False`: ninguna validacion prueba que la exportacion sea la mas reciente.
    freshness_proven: bool
    #: `USABLE` solo si habia un punto de control con MAC valida contra el que se contrasto la exportacion; si no,
    #: `ABSENT` o `UNVERIFIABLE` (no rechaza: el MAC de la exportacion hace de punto de control).
    checkpoint_state: CheckpointState
    #: Generacion que atestiguaba el punto de control; `None` si no era usable. Es `<= last_generation` salvo que
    #: `checkpoint_set_aside` sea `True`: entonces iba por DELANTE y ya no es el vigente.
    checkpoint_generation: int | None
    #: `True` si se aparto un punto de control que iba por delante (`--accept-journal-loss`) y se resembro.
    checkpoint_set_aside: bool = False
    #: Suelo de registros del diario (de cualquier clase, no necesariamente cuentas) que faltan; 0 si coincide.
    records_lost: int = 0
    #: `False` solo si se aparto el viejo y la resiembra no dejo la cola atestiguada. Por si solo NO dice si el
    #: arranque se negara: eso lo dice `checkpoint_left_contradicting`.
    checkpoint_reseeded: bool = True
    #: `True` solo si la resiembra fallo Y hay un punto de control USABLE en disco que `classify_checkpoint` no da por
    #: `CORRECT`: el arranque SE NEGARA con el diario ya escrito y la orden no es repetible; el operador debe retirar
    #: ese fichero del directorio. Con `False` y `checkpoint_reseeded=False` el punto de control quedo ausente, o
    #: usable y legitimamente por detras: el arranque no se niega y lo repone el vaciado siguiente. Mismo hecho que en
    #: `JournalRebuildResult`.
    checkpoint_left_contradicting: bool = False
    freshness_limit: str = FRESHNESS_LIMIT

    def __post_init__(self) -> None:
        if not self.checkpoint_reseeded and not self.checkpoint_set_aside:
            raise ValueError("El resultado de la importacion es incoherente: resiembra fallida sin apartado.")
        if self.checkpoint_left_contradicting and self.checkpoint_reseeded:
            raise ValueError("El resultado de la importacion es incoherente: punto de control contradictorio y resembrado.")


async def import_journal_export(
    engine: AsyncEngine,
    export_file: Path,
    export_block: Mapping[str, Any],
    keyring: Keyring,
    journal_file: Path,
    checkpoint_file: Path,
    *,
    accept_journal_loss: bool,
    acknowledged_records_lost: int | None,
) -> JournalImportResult:
    """Valida `export_file` contra la base, el bloque `journal_export` del manifiesto y el llavero; luego escribe.

    El destino no puede existir con contenido: esto es para un diario PERDIDO. Lanza `JournalImportError` sin haber
    escrito nada. Un fallo de E/S DURANTE la escritura (hasta el `fsync`) lo deshace `write_new_journal` y llega como
    `OSError`. Un fallo POSTERIOR al `fsync` (soltar el cerrojo, cerrar) deja el diario ESCRITO y entero, no se deshace
    y se propaga como `JournalWrittenButNotClosed` (un `OSError`): quien llame debe capturarla ANTES de cualquier
    `except OSError` y tratarla como «ya escrito, no repetir», no como un fallo repetible.
    """
    lines, state, rows = await _read_export_and_mirror(engine, export_file, journal_file)
    # Validar primero: un rechazo no debe dejar la compuerta cerrada. Despues, `pending` ANTES de escribir.
    validate_journal_import_from_rows(
        state,
        rows,
        lines,
        export_block,
        keyring,
        journal_file,
        checkpoint_file,
        accept_journal_loss=accept_journal_loss,
        acknowledged_records_lost=acknowledged_records_lost,
    )
    # Una exportacion cuya cola es EXACTAMENTE la del espejo se acepta y deja el diario igual al espejo: ninguna senal
    # (S2 no dispara, el marcador vivia en el volumen perdido, el estado nace `idle`) y la compuerta abriria sin revocar
    # las sesiones de las cuentas que la importacion resucita. Aqui la base restaurada es la PREMISA de la orden, no una
    # bandera, asi que se deja pendiente siempre. Solo el camino que escribe: validar no toca nada.
    gate_closed = await close_restore_gate(engine)
    return import_journal_from_rows(
        state,
        rows,
        lines,
        export_block,
        keyring,
        journal_file,
        checkpoint_file,
        accept_journal_loss=accept_journal_loss,
        acknowledged_records_lost=acknowledged_records_lost,
        restore_gate_closed=gate_closed,
    )


def import_journal_from_rows(
    state: MirrorState,
    rows: Sequence[Any],
    lines: Sequence[str],
    export_block: Mapping[str, Any],
    keyring: Keyring,
    journal_file: Path,
    checkpoint_file: Path,
    *,
    accept_journal_loss: bool,
    acknowledged_records_lost: int | None,
    restore_gate_closed: RestoreGateClosedWitness,
) -> JournalImportResult:
    """Nucleo sincrono. `rows` son las filas anexadas (`journaled_at`) del espejo, en orden de generacion.

    Siempre exige `restore_gate_closed` (la base restaurada es la premisa de la orden; ver `RestoreGateClosedWitness`) y se
    niega ANTES de validar o escribir si no es el testigo: la garantia vivia en `import_journal_export`, la funcion de
    fuera, y un segundo llamador la habria perdido en silencio. Misma forma y nombre que en la reconstruccion.

    Recibe la RUTA del punto de control y no la lectura: el nucleo ya tiene el llavero (lo necesita para el MAC) y
    asi sigue el patron de `rebuild_journal_from_rows`, sin repartir la lectura entre dos capas.

    Con `accept_journal_loss` y un punto de control POR DELANTE (`TAIL_TRUNCATED`) se aparta ese punto de control
    (`set_aside_superseded_checkpoint`, que lanza), se escribe el diario y se resiembra el punto de control con la cola
    de la exportacion, para que el arranque diga `CORRECT`. Es el unico caso en que se toca el punto de control.
    `acknowledged_records_lost`, si no es `None`, debe coincidir con lo que mide el motor.
    """
    require_restore_gate_closed(restore_gate_closed, JournalImportError)
    validation = validate_journal_import_from_rows(
        state,
        rows,
        lines,
        export_block,
        keyring,
        journal_file,
        checkpoint_file,
        accept_journal_loss=accept_journal_loss,
        acknowledged_records_lost=acknowledged_records_lost,
    )
    last_generation = validation.last_generation
    last_sha256 = parse_line(lines[-1])["sha256"]
    instance_id = state.instance_id
    checkpoint_generation = validation.checkpoint_generation
    records_lost = validation.records_lost
    superseded = records_lost > 0
    set_aside_path: Path | None = None
    if superseded:
        assert checkpoint_generation is not None
        # ANTES de escribir el diario y despues de todas las validaciones: si el apartado falla no se gasta la
        # exportacion. Si la escritura falla sin dejar diario, el apartado se REVIERTE (ver abajo): dejarlo ausente
        # haria que el siguiente intento entrase por «punto de control ausente», sin contraste ni reconocimiento.
        # Una interrupcion DENTRO del apartado, tras el `os.replace` y antes de que la funcion retorne, deja
        # `set_aside_path` en `None` aunque el renombrado ya ocurrio. Por eso se recuerdan los apartados previos y,
        # ante una interrupcion, se busca en el DIRECTORIO el que ha aparecido: el sistema de ficheros es el unico
        # testigo que no depende de en que linea cayo la interrupcion.
        try:
            previous_set_asides = superseded_checkpoint_names(checkpoint_file, checkpoint_generation)
        except OSError as error:
            raise JournalImportError(
                f"No se pudo comprobar los apartados previos del punto de control ({type(error).__name__}); "
                "no se importa nada."
            ) from error
        try:
            set_aside_path = set_aside_superseded_checkpoint(checkpoint_file, checkpoint_generation)
        except OSError as error:
            raise JournalImportError(
                f"No se pudo apartar el punto de control que va por delante de la exportacion "
                f"({type(error).__name__}); no se importa nada."
            ) from error
        except BaseException:
            try:
                appeared = superseded_checkpoint_names(checkpoint_file, checkpoint_generation) - previous_set_asides
            except OSError as listing_error:
                # Sin testigo no se puede devolver: se registra y NO se enmascara la interrupcion (el `raise` de abajo).
                logger.error(
                    "security_journal.set_aside_listing_failed_after_interruption error=%s", type(listing_error).__name__
                )
                appeared = set()
            if len(appeared) == 1:
                _restore_checkpoint_or_log(checkpoint_file, checkpoint_file.with_name(next(iter(appeared))))
            raise
    try:
        write_new_journal(journal_file, list(lines))
    except JournalWrittenButNotClosed:
        # El diario ESTA escrito y entero: revertir dejaria un punto de control por delante de un diario bueno y el
        # arranque se negaria (`TAIL_TRUNCATED`). Se propaga tal cual con el punto de control apartado.
        raise
    except JournalAlreadyHasContent as error:
        _restore_checkpoint_or_raise(checkpoint_file, set_aside_path, error)
        raise JournalImportError(
            f"El diario de seguridad {journal_file} aparecio mientras se importaba; no se sobrescribe."
        ) from error
    except OSError as error:
        # Anterior al `fsync`: la primitiva ya trunco y desenlazo el fichero.
        _restore_checkpoint_or_raise(checkpoint_file, set_aside_path, error)
        raise
    except BaseException:
        # Interrupcion cruda: puede llegar antes o despues del `fsync`, asi que decide el contenido del fichero.
        if set_aside_path is not None and not _journal_has_content(journal_file):
            _restore_checkpoint_or_log(checkpoint_file, set_aside_path)
        raise
    checkpoint_reseeded = True
    checkpoint_left_contradicting = False
    if superseded:
        # El destino esta ausente, asi que `write_checkpoint` no contrasta nada: el sha sale de la linea importada.
        try:
            write_checkpoint(
                checkpoint_file,
                keyring,
                last_generation,
                last_sha256,
                instance_id,
                sha256_at_generation=lambda generation: (
                    parse_line(lines[generation - 1])["sha256"] if 1 <= generation <= len(lines) else None
                ),
                contrasted_after=0,
            )
            # `write_checkpoint` tiene retornos silenciosos que no escriben y no lanzan: que no lanzara no prueba que
            # escribiera. Se relee del disco y se exige que atestigue la cola; si no, el arranque se negaria con el
            # diario ya escrito y la exportacion gastada.
            reread = read_checkpoint(checkpoint_file, keyring, instance_id)
            if (reread.state, reread.generation, reread.sha256) != (CheckpointState.USABLE, last_generation, last_sha256):
                checkpoint_reseeded = False
                checkpoint_left_contradicting = checkpoint_contradicts_journal(
                    reread,
                    last_file_generation=last_generation,
                    sha256_at_generation=lambda generation: (
                        parse_line(lines[generation - 1])["sha256"] if 1 <= generation <= len(lines) else None
                    ),
                )
                logger.error(
                    "security_journal.checkpoint_reseed_not_attesting_tail state=%s last_generation=%d "
                    "contradicts_journal=%s",
                    reread.state.value, last_generation, checkpoint_left_contradicting,
                )
        except OSError as error:
            # Un fallo de la resiembra NO es un fallo de la importacion: el diario ya esta escrito y entero, y un
            # punto de control AUSENTE no niega el arranque (el vaciado siguiente lo repone). Lanzar convertiria un
            # estado sano en un fallo, haria que la consola dijera «repite» (repetir da «ya existe») y tiraria el
            # apunte de auditoria con el reconocimiento de los registros perdidos.
            checkpoint_reseeded = False
            # Clave estructurada como las de `checkpoint.py`: estas lineas se buscan con grep tras un incidente.
            logger.error(
                "security_journal.checkpoint_reseed_failed_after_import error=%s last_generation=%d",
                type(error).__name__, last_generation,
            )
    return JournalImportResult(
        lines_imported=len(lines),
        last_generation=last_generation,
        mirror_cross_checked_through=validation.mirror_cross_checked_through,
        lines_beyond_mirror=validation.lines_beyond_mirror,
        mac_verified=True,
        freshness_proven=False,
        checkpoint_state=validation.checkpoint_state,
        checkpoint_generation=checkpoint_generation,
        checkpoint_set_aside=superseded,
        records_lost=records_lost,
        checkpoint_reseeded=checkpoint_reseeded,
        checkpoint_left_contradicting=checkpoint_left_contradicting,
    )


def _require_no_incomplete_set_aside(checkpoint_file: Path, checkpoint_state: CheckpointState) -> None:
    """La decision y el mensaje viven en `checkpoint.incomplete_set_aside_refusal`, compartidos con la reconstruccion."""
    try:
        refusal = incomplete_set_aside_refusal(checkpoint_file, checkpoint_state)
    except OSError as error:
        raise JournalImportError(
            f"No se pudo comprobar si hay un punto de control apartado ({type(error).__name__}); no se importa nada."
        ) from error
    if refusal is not None:
        raise JournalImportError(refusal)


def _journal_has_content(journal_file: Path) -> bool:
    """Si el diario esta escrito. Solo tras una interrupcion, y es fiable ahi: `write_new_journal` trunca a 0 antes de
    relanzar cualquier fallo anterior al `fsync`, asi que un fichero con contenido solo puede estar ya sincronizado.
    Mismo criterio que `cli._journal_has_content`; no se importa de la consola porque la dependencia iria al reves."""
    try:
        return journal_file.stat().st_size > 0
    except OSError:
        return False


def _restore_checkpoint_or_raise(checkpoint_file: Path, set_aside_path: Path | None, cause: BaseException) -> None:
    """Revierte el apartado; si la reversion falla NO se esconde: el estado queda raro y el operador debe saberlo."""
    if set_aside_path is None:
        return
    try:
        restore_superseded_checkpoint(set_aside_path, checkpoint_file)
    except OSError as restore_error:
        logger.error(
            "security_journal.checkpoint_restore_failed preserved_as=%s error=%s",
            set_aside_path.name, type(restore_error).__name__,
        )
        raise JournalImportRestoreFailed(
            f"El diario no se escribio ({type(cause).__name__}) y NO se pudo devolver el punto de control apartado "
            f"({type(restore_error).__name__}): sigue guardado como {set_aside_path.name}. Devuelvalo a mano a "
            f"{checkpoint_file.name} antes de repetir, o el siguiente intento no contrastara la frescura."
        ) from cause


def _restore_checkpoint_or_log(checkpoint_file: Path, set_aside_path: Path) -> None:
    """Para una interrupcion cruda: no se la enmascara con otro fallo, asi que la reversion fallida solo se registra."""
    try:
        restore_superseded_checkpoint(set_aside_path, checkpoint_file)
    except OSError as restore_error:
        logger.error(
            "security_journal.checkpoint_restore_failed preserved_as=%s error=%s",
            set_aside_path.name, type(restore_error).__name__,
        )


def _require_acknowledgement_matches(acknowledged_records_lost: int | None, records_lost: int) -> None:
    """Un solo sitio decide N: la consola no puede ensenar un numero y que el motor escriba otro."""
    if acknowledged_records_lost is not None and acknowledged_records_lost != records_lost:
        raise JournalImportError(
            f"El numero de registros perdidos que se reconocio ({acknowledged_records_lost}) no es el que mide la "
            f"importacion ({records_lost}); no se importa nada."
        )


def _require_export_accepted_by_checkpoint(
    checkpoint_generation: int | None,
    checkpoint_sha256: str | None,
    lines: Sequence[str],
    *,
    accept_journal_loss: bool,
    acknowledged_records_lost: int | None,
) -> int:
    """Delega en `classify_checkpoint`, la funcion que decide en el arranque, para no derivar de ella.

    Devuelve cuantos registros faltan respecto al punto de control (0 si coincide o no hay uno usable). Solo
    `TAIL_TRUNCATED` se acepta con la bandera: reconoce falta de frescura, no una contradiccion ni una manipulacion.
    """
    if checkpoint_generation is None or checkpoint_sha256 is None:
        # Si el punto de control desaparecio entre que la consola ensenio N y el motor corre, el reconocimiento ya
        # no cuadra con lo que mide el motor (0).
        _require_acknowledgement_matches(acknowledged_records_lost, 0)
        return 0
    last_generation = len(lines)
    # `validate_chain` exige generaciones consecutivas desde 1: la linea de la generacion G es `lines[G - 1]`.
    in_range = 1 <= checkpoint_generation <= last_generation
    verdict = classify_checkpoint(
        checkpoint_generation=checkpoint_generation,
        checkpoint_sha256=checkpoint_sha256,
        last_file_generation=last_generation,
        sha256_at_checkpoint_generation=parse_line(lines[checkpoint_generation - 1])["sha256"] if in_range else None,
    )
    if verdict is CheckpointVerdict.CORRECT:
        _require_acknowledgement_matches(acknowledged_records_lost, 0)
        return 0
    if verdict is CheckpointVerdict.TAIL_TRUNCATED:
        # Suelo, no recuento de cuentas: el punto de control puede ir legitimamente por detras del fichero
        # (`classify_checkpoint`) y el diario lleva registros de varias clases.
        records_lost = checkpoint_generation - last_generation
        if accept_journal_loss:
            _require_acknowledgement_matches(acknowledged_records_lost, records_lost)
            return records_lost
        raise JournalImportError(
            f"El punto de control firmado atestigua la generacion {checkpoint_generation} y la exportacion llega "
            f"solo a la {last_generation}: faltan al menos {records_lost} registros del diario, de cualquier clase, "
            "no necesariamente cuentas, asi que esta exportacion no es la mas reciente y el arranque se negaria "
            "despues de importarla. Busque una exportacion mas nueva, o use `--accept-journal-loss` para reconocer "
            "que esos registros y los borrados posteriores a la exportacion son incognoscibles. No se importa nada."
        )
    if verdict is CheckpointVerdict.TAIL_REPLACED:
        raise JournalImportError(
            f"El punto de control firmado que sobrevivio contradice la exportacion en la generacion "
            f"{checkpoint_generation}: o la exportacion no es del diario que esta instancia tenia, o fue "
            "manipulada. Esta orden no puede distinguir las dos causas, y el arranque se negaria despues de "
            "importarla. No se importa nada."
        )
    raise JournalImportError(
        f"El punto de control firmado (generacion {checkpoint_generation}) no es contrastable con la exportacion "
        f"({verdict.value}); el arranque no la aceptaria. No se importa nada."
    )


def require_destination_is_empty(journal_file: Path) -> None:
    if journal_file.exists() and journal_file.stat().st_size > 0:
        raise JournalImportError(
            f"El diario de seguridad {journal_file} ya existe y no esta vacio; la importacion es para un diario "
            "perdido y no sobrescribe uno vivo."
        )


def authenticated_export_instance_id(lines: Sequence[str], export_block: Mapping[str, Any], keyring: Keyring) -> str:
    """El `instance_id` de la exportacion, solo si su MAC verifica con este llavero. Todo en memoria: no lee ni
    escribe base, diario ni punto de control, asi que sirve antes de restaurar.

    El MAC cubre `instance_id`, la ultima generacion y su sha256; es lo unico firmado de una copia. Lanza
    `JournalImportError` si la forma, el bloque del manifiesto o el MAC no cuadran."""
    last_generation, last_sha256, instance_id, _ = _validate_export_shape(lines)
    _require_block_matches(export_block, len(lines), last_generation, last_sha256)
    _verify_export_mac(export_block, keyring, instance_id, last_generation, last_sha256)
    return instance_id


def _validate_export_shape(lines: Sequence[str]) -> tuple[int, str, str, list[dict]]:
    """Forma, cadena y registros duplicados.

    Devuelve `(ultima generacion, ultimo sha256, instance_id, campos de cada linea)`. Los campos del bucle se pasan
    a quien los necesite en vez de volver a parsear, porque un segundo parseo **desde un generador** puede lanzar
    `RecursionError` (anidamiento del payload) donde este no, y eso dejaba dos sitios decidiendo distinto sobre la
    misma linea.

    **Lo medido, porque dos redacciones anteriores de esto afirmaban de mas:** el borde lo pone el contador de
    recursion del escaner de JSON (anidamiento maximo 2997 en esta maquina), y la profundidad de pila del llamador
    **no lo mueve** (identico a 1, 10, 100 y 300 marcos). Lo que costaba exactamente **2** unidades era el marco de
    un **generador** (2995 por generador), que es lo que hacia divergir a `_reject_conflicting_pseudonyms`.

    Y cada linea se parsea **DOS** veces antes del MAC, no una: `validate_chain` la vuelve a parsear por dentro. Esa
    segunda es benigna por un motivo distinto, y conviene saber cual: su `JournalFormatError` lo captura el `except`
    de aqui mismo y se convierte en `JournalImportError`. O sea que la ventana forma<->seudonimos esta cerrada **por
    construccion** y la de `validate_chain` **por captura**. Quien toque ese `except` quita la segunda red.
    """
    if not lines:
        raise JournalImportError("La exportacion del diario esta vacia; no se importa nada.")
    hash_by_generation: dict[int, str] = {}
    parsed: list[dict] = []
    for number, line in enumerate(lines, start=1):
        try:
            fields = parse_line(line)
        except JournalFormatError as error:
            # El numero de linea va en el mensaje porque desde que `parse_line` dejo de reenviar el texto original
            # (que llevaba la posicion del byte, y tambien el caracter del atacante) esta era la unica coordenada
            # que le quedaba al operador en una exportacion de miles de lineas. Su hermana de abajo ya lo ponia.
            raise JournalImportError(
                f"La exportacion no es valida (linea {number}: {error}); no se importa nada."
            ) from error
        parsed.append(fields)
        known = hash_by_generation.setdefault(fields["generation"], fields["sha256"])
        if known != fields["sha256"]:
            raise JournalImportError(
                f"La exportacion trae dos registros distintos para la generacion {fields['generation']} "
                f"(linea {number}); no se importa nada."
            )
    try:
        last_generation, last_sha256 = validate_chain(lines)
    except JournalFormatError as error:
        raise JournalImportError(f"La cadena de la exportacion no es valida ({error}); no se importa nada.") from error
    return last_generation, last_sha256, parsed[0]["instance_id"], parsed


def _reject_conflicting_pseudonyms(parsed_lines: Sequence[dict]) -> None:
    """Dos seudonimos distintos para un mismo sujeto, entre los `user_deleted` VIGENTES.

    Un `restore-historical` supera el borrado antiguo (`tombstones_overridden`) y el sujeto conserva digest y version
    al volver a borrarse, con un seudonimo nuevo: las dos lineas son legitimas y el diario las conserva. La vigencia
    la decide `effective_user_deleted`, la misma que usa la reconciliacion; aqui no se reimplementa.
    """
    try:
        effective = effective_user_deleted(parsed_lines)
    except JournalReconciliationError as error:
        raise JournalImportError(
            "La exportacion trae una linea de anulacion (tombstones_overridden) mal formada; no se importa nada."
        ) from error
    pseudonym_by_subject: dict[tuple[int, str], str] = {}
    for fields in effective:
        tombstone = fields["payload"].get("tombstone")
        if not isinstance(tombstone, dict) or not isinstance(tombstone.get("pseudonym"), str):
            continue
        subject = (fields["digest_key_version"], fields["subject_digest"])
        if pseudonym_by_subject.setdefault(subject, tombstone["pseudonym"]) != tombstone["pseudonym"]:
            raise JournalImportError(
                f"La exportacion da dos seudonimos distintos para un mismo sujeto (generacion "
                f"{fields['generation']}); no se importa nada."
            )


def _require_block_matches(
    export_block: Mapping[str, Any], line_count: int, last_generation: int, last_sha256: str
) -> None:
    if export_block.get("lines") != line_count or export_block.get("last_generation") != last_generation:
        raise JournalImportError(
            f"El manifiesto declara {export_block.get('lines')} lineas hasta la generacion "
            f"{export_block.get('last_generation')} y la exportacion trae {line_count} hasta la {last_generation}; "
            "no se importa nada."
        )
    if export_block.get("last_sha256") != last_sha256:
        raise JournalImportError(
            f"El ultimo hash de la exportacion (generacion {last_generation}) no es el del manifiesto; "
            "no se importa nada."
        )


def _expected_export_mac(
    keyring: Keyring, key_version: int, instance_id: str, last_generation: int, last_sha256: str
) -> str:
    """Unico sitio que decide la firma de exportacion: lo que firma `export.export_journal`. Ver el modulo."""
    return checkpoint_mac(keyring, last_generation, last_sha256, key_version, instance_id)


def _verify_export_mac(
    export_block: Mapping[str, Any], keyring: Keyring, instance_id: str, last_generation: int, last_sha256: str
) -> None:
    key_version = export_block.get("key_version")
    if isinstance(key_version, bool) or not isinstance(key_version, int):
        raise JournalImportError("El manifiesto no declara la version de clave de la exportacion; no se importa nada.")
    if key_version not in keyring.versions:
        raise JournalImportError(
            f"Falta la version {key_version} del llavero: el MAC de la exportacion no se puede verificar y sin el "
            "no se distingue una exportacion truncada o forjada. Recupere el llavero del operador; no se importa nada."
        )
    stored = export_block.get("mac")
    expected = _expected_export_mac(keyring, key_version, instance_id, last_generation, last_sha256)
    if not isinstance(stored, str) or not hmac.compare_digest(expected, stored):
        raise JournalImportError(
            f"El MAC de la exportacion no cuadra con la generacion {last_generation} y la version de clave "
            f"{key_version}: la exportacion esta truncada, alterada o es de otra copia; no se importa nada."
        )


def _cross_check_against_mirror(state: MirrorState, rows: Sequence[Any], lines: Sequence[str]) -> int:
    """Recomputa desde el espejo cada generacion `<= H_b` y exige la misma linea byte a byte. Devuelve `H_b` o 0."""
    ceiling = state.max_journaled_generation
    if ceiling is None:
        return 0
    if len(lines) < ceiling:
        raise JournalImportError(
            f"La exportacion llega a la generacion {len(lines)} y el espejo restaurado ya da por anexada la "
            f"{ceiling}; no se importa nada."
        )
    if [int(row.generation) for row in rows] != list(range(1, ceiling + 1)):
        raise JournalImportError(
            f"Las filas anexadas del espejo no son contiguas hasta la generacion {ceiling}; no se importa nada."
        )
    previous_hash = GENESIS_PREV
    for row, line in zip(rows, lines):
        try:
            expected_line, previous_hash = build_line_from_mirror_row(row, state.instance_id, previous_hash)
        # `RecursionError` va en la lista y no es defensa especulativa: `build_line_from_mirror_row` llega a
        # `_reject_unsupported_types` --el PRIMERO de los dos recorridos del payload que hace `build_line`, asi que
        # `_reject_forbidden_keys` ni se alcanza; lo medi al reves y lo corrigio la revision--, que recorre el
        # payload con recursion de PYTHON (limite ~1000, muy por debajo del borde del escaner de JSON, ~2997
        # medido). Y `row.payload` puede llegar como texto, asi que su `json.loads` es un tercer disparador del
        # mismo error. Asi que una fila del espejo con el payload anidado lo lanza, y
        # la entrada aqui no es la exportacion sino el VOLCADO RESTAURADO, que en una importacion es justo lo no
        # confiable y no exige clave. Sin esto salia crudo y el CLI terminaba con 1 («reintentar puede ayudar») en
        # vez de 2 («rechazado, nada tocado»).
        except (JournalFormatError, ValueError, TypeError, RecursionError) as error:
            raise JournalImportError(
                f"La fila del espejo de la generacion {row.generation} no produce una linea valida "
                f"({type(error).__name__}); no se importa nada."
            ) from error
        if expected_line != line:
            raise JournalImportError(
                f"La linea {row.generation} de la exportacion no coincide con su fila del espejo restaurado; "
                "no se importa nada."
            )
    return ceiling
