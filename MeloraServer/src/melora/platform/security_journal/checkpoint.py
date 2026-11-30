"""Checkpoint del diario de seguridad con MAC (D-90, spec m24a-users §1.3).

`{last_generation, last_sha256, mac}` en un fichero propio del volumen `keyring`. `write_checkpoint` lo escribe;
`read_checkpoint` y `classify_checkpoint` lo validan al arrancar (M25 P5).

La clave del MAC es la subclave de `MISC` con una etiqueta propia y congelada, como hace `check_value` del
llavero: asi no se anade un sexto proposito congelado a `KeyPurpose` (que `test_keyring` fija con vectores) y el
MAC queda separado del valor de control del llavero por la etiqueta. `api` nunca reescribe los ficheros de clave.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

from melora.platform.keyring import KeyPurpose, Keyring
from melora.platform.safe_read import NotARegularFileError, read_regular_file_capped

logger = logging.getLogger(__name__)

CHECKPOINT_FILE_NAME = "journal.checkpoint"
#: Formato `{v, instance_id, key_version, last_generation, last_sha256, mac}`. El campo `v` no entra en el MAC.
CHECKPOINT_FORMAT_VERSION = 1
#: Congelada: si cambia, un checkpoint valido dejaria de verificar.
_MAC_LABEL = b"melora.security_journal.checkpoint.v1"
_FILE_MODE = 0o600
_O_BINARY = getattr(os, "O_BINARY", 0)


def checkpoint_mac(
    keyring: Keyring, last_generation: int, last_sha256: str, key_version: int, instance_id: str
) -> str:
    """MAC sobre `{instance_id, key_version, last_generation, last_sha256}` con la subclave de esa version."""
    message = json.dumps(
        {
            "instance_id": instance_id,
            "key_version": key_version,
            "last_generation": last_generation,
            "last_sha256": last_sha256,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    key = keyring.derive(KeyPurpose.MISC, key_version=key_version)
    return hmac.new(key, _MAC_LABEL + b"\n" + message, hashlib.sha256).hexdigest()


class CheckpointState(Enum):
    USABLE = "usable"
    ABSENT = "absent"
    UNVERIFIABLE = "unverifiable"


class UnverifiableReason(Enum):
    """Por que un checkpoint existente no se puede verificar. Es para el REGISTRO, no para decidir."""

    UNREADABLE = "unreadable"  # existe pero no es JSON legible o le faltan campos
    UNKNOWN_FORMAT_VERSION = "unknown_format_version"
    UNKNOWN_KEY_VERSION = "unknown_key_version"
    OTHER_INSTANCE = "other_instance"
    INVALID_MAC = "invalid_mac"


@dataclass(frozen=True)
class CheckpointReading:
    """Resultado de `read_checkpoint`. `generation`/`sha256` solo con `USABLE`; `reason` solo con `UNVERIFIABLE`.

    Politica de los casos no usables (decision de diseno de esta pieza, M25 P5; sin ficha D-NN): ausente e
    inverificable NO niegan el arranque, se registran como `error`. Lo que SI lo niega es un checkpoint USABLE
    que contradiga al fichero (`classify_checkpoint` distinto de `CORRECT`).

    El motivo de tolerarlo **no** es que haga falta la clave maestra para plantar uno: eso se midio y es FALSO
    (`_obtain_master_key` la admite en linea o en un fichero de cualquier ruta, mientras el checkpoint va siempre
    al directorio que fija `config.security_journal_checkpoint_directory`, de modo que ese volumen puede contener
    solo el checkpoint y escribir en el no exige la clave). La barrera real es el acceso de escritura a ese
    volumen.

    El motivo de verdad es que negar el arranque no tendria salida: si se pierde ese volumen y la clave viene en
    linea, la instancia arrancaria bien y solo habria perdido el detector, asi que rechazarla la dejaria fallando
    cerrada.

    **Revision CUMPLIDA y decision CERRADA (D-405, 2026-11-30): se sigue tolerando, con otro fundamento.** Las
    ordenes de P9 ya existen (`journal rebuild-from-db`, `journal import-from-backup`), asi que el motivo original
    --«no habria salida»-- caduco; pero al medirlo **no cubren este caso**, porque las dos exigen
    `require_journal_is_lost` y aqui el diario esta BUENO y lo que falta es el punto de control. Y el fundamento
    nuevo es mas fuerte: negar el arranque seria un **bloqueo circular**, porque el unico que repone el punto de
    control es el vaciado y el vaciado solo corre con `api` arriba. No es un intercambio, es un interbloqueo.
    La barrera declarada sigue siendo el acceso de escritura a ese volumen. **No hay nada pendiente de revisar aqui**
    (mejoras 81 punto 3 queda cubierto).
    """

    state: CheckpointState
    generation: int | None = None
    sha256: str | None = None
    reason: UnverifiableReason | None = None


_ABSENT = CheckpointReading(CheckpointState.ABSENT)

# El punto de control real ocupa unos cientos de bytes; el tope solo impide que un fichero plantado agote la memoria.
_MAX_CHECKPOINT_BYTES = 64 * 1024


def _unverifiable(reason: UnverifiableReason) -> CheckpointReading:
    return CheckpointReading(CheckpointState.UNVERIFIABLE, reason=reason)


def read_checkpoint(path: Path, keyring: Keyring, instance_id: str) -> CheckpointReading:
    """Lee el checkpoint sin mezclar casos: usable (MAC valida), ausente o inverificable con su razon."""
    try:
        raw = read_regular_file_capped(path, _MAX_CHECKPOINT_BYTES)
    except (OSError, NotARegularFileError):
        return _unverifiable(UnverifiableReason.UNREADABLE)
    if raw is None:
        return _ABSENT
    if len(raw) > _MAX_CHECKPOINT_BYTES:
        return _unverifiable(UnverifiableReason.UNREADABLE)
    try:
        stored = json.loads(raw)
        if not isinstance(stored, dict):
            return _unverifiable(UnverifiableReason.UNREADABLE)
        if stored["v"] != CHECKPOINT_FORMAT_VERSION:
            return _unverifiable(UnverifiableReason.UNKNOWN_FORMAT_VERSION)
        key_version = stored["key_version"]
        if not isinstance(key_version, int) or isinstance(key_version, bool):
            return _unverifiable(UnverifiableReason.UNREADABLE)
        if key_version not in keyring.versions:
            return _unverifiable(UnverifiableReason.UNKNOWN_KEY_VERSION)
        if stored["instance_id"] != instance_id:
            return _unverifiable(UnverifiableReason.OTHER_INSTANCE)
        generation = stored["last_generation"]
        sha256 = stored["last_sha256"]
        if not isinstance(generation, int) or isinstance(generation, bool) or not isinstance(sha256, str):
            return _unverifiable(UnverifiableReason.UNREADABLE)
        expected = checkpoint_mac(keyring, generation, sha256, key_version, instance_id)
        if not isinstance(stored["mac"], str) or not hmac.compare_digest(expected, stored["mac"]):
            return _unverifiable(UnverifiableReason.INVALID_MAC)
    except (ValueError, KeyError, TypeError, RecursionError):
        # `RecursionError` (un `RuntimeError`, no un `ValueError`): `json.loads` la lanza con un anidamiento profundo
        # de pocos KB, que cabe bajo `_MAX_CHECKPOINT_BYTES`. Un fichero asi (cierre sucio, version anterior) es
        # simplemente ilegible: el diseno dice que un checkpoint inverificable NO rechaza, y escaparia a los tres
        # llamadores (importacion, arranque y reconstruccion) justo en el camino de recuperacion.
        return _unverifiable(UnverifiableReason.UNREADABLE)
    return CheckpointReading(CheckpointState.USABLE, generation=generation, sha256=sha256)


class CheckpointVerdict(Enum):
    CORRECT = "correct"
    TAIL_TRUNCATED = "tail_truncated"
    TAIL_REPLACED = "tail_replaced"
    LINE_MISSING = "line_missing"


def classify_checkpoint(
    *,
    checkpoint_generation: int,
    checkpoint_sha256: str,
    last_file_generation: int,
    sha256_at_checkpoint_generation: str | None,
) -> CheckpointVerdict:
    """Compara un checkpoint USABLE con la cola del fichero. Pura.

    El checkpoint puede ir legitimamente por detras del fichero (volumen `keyring` de solo lectura, o fallo
    de escritura tragado), nunca por delante. Se compara el sha de la generacion del checkpoint y no solo las
    generaciones: asi se detecta «trunco por debajo de G y reescribo hasta mas de G».
    `sha256_at_checkpoint_generation` es el de la linea de esa generacion, o `None` si el fichero no la tiene.
    """
    if checkpoint_generation > last_file_generation:
        return CheckpointVerdict.TAIL_TRUNCATED
    if sha256_at_checkpoint_generation is None:
        return CheckpointVerdict.LINE_MISSING
    if not hmac.compare_digest(sha256_at_checkpoint_generation, checkpoint_sha256):
        return CheckpointVerdict.TAIL_REPLACED
    return CheckpointVerdict.CORRECT


def checkpoint_contradicts_journal(
    reading: CheckpointReading,
    *,
    last_file_generation: int,
    sha256_at_generation: Callable[[int], str | None],
) -> bool:
    """`True` si `reading` es un punto de control que el arranque NEGARIA frente al diario con esa cola.

    Estaba escrita dos veces (`rebuild.py` y `journal_import.py`). El fallo que eso habilitaba: corregir una copia y
    no la otra deja una orden diciendo «benigno, arranca ahora» y saliendo 0 ante un punto de control que negara el
    arranque, con el diario ya escrito y la orden no repetible.

    Solo un USABLE cuenta: ausente e inverificable no niegan el arranque. Y se pregunta a `classify_checkpoint`, no
    se compara con la cola: un USABLE legitimamente por detras con el sha correcto es CORRECT, o sea benigno.
    `sha256_at_generation(g)` devuelve el sha de la linea `g` del diario releido, o `None` si no existe.
    """
    if reading.state is not CheckpointState.USABLE or reading.generation is None or reading.sha256 is None:
        return False
    verdict = classify_checkpoint(
        checkpoint_generation=reading.generation,
        checkpoint_sha256=reading.sha256,
        last_file_generation=last_file_generation,
        sha256_at_checkpoint_generation=sha256_at_generation(reading.generation),
    )
    return verdict is not CheckpointVerdict.CORRECT


def _read_valid_checkpoint(path: Path, keyring: Keyring, instance_id: str) -> tuple[int, str] | None:
    """`(generacion, sha256)` del checkpoint actual si es USABLE; si no, `None`.

    Para escribir los casos no usables significan lo mismo («reemplazalo»); para validar al arrancar no, y ahi
    se usa `read_checkpoint`. L-A/N1: un fichero con generacion enorme y MAC basura no debe bloquear los
    checkpoints legitimos. Un inverificable se aparta antes de reemplazarlo (`_set_aside_unverifiable`).
    """
    reading = read_checkpoint(path, keyring, instance_id)
    if reading.state is CheckpointState.UNVERIFIABLE:
        _set_aside_unverifiable(path, reading)
    if reading.state is not CheckpointState.USABLE:
        return None
    assert reading.generation is not None and reading.sha256 is not None
    return reading.generation, reading.sha256


def _set_aside_unverifiable(path: Path, reading: CheckpointReading) -> None:
    """Conserva como prueba un checkpoint inverificable antes de que el nuevo lo reemplace.

    Lo renombra a `<nombre>.rejected-<UTC con microsegundos>-<4 hex>`: la marca ordena en el tiempo y el sufijo
    aleatorio evita que dos apartados en el mismo instante se pisen (`os.replace` sobreescribiria). No acumula
    basura: tras apartarlo el destino queda ausente y el nuevo checkpoint es USABLE, asi que el siguiente
    vaciado ya no ve un inverificable; solo se aparta una vez por episodio.

    Si el renombrado falla se registra y se sigue reemplazando: un inverificable no protege el arranque y el
    objetivo de `write_checkpoint` es dejar el detector al dia; la linea de registro conserva estado y razon.
    """
    reason = reading.reason.value if reading.reason is not None else "unknown"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    rejected = path.with_name(f"{path.name}.rejected-{stamp}-{secrets.token_hex(2)}")
    try:
        os.replace(path, rejected)
    except OSError as error:
        logger.error(
            "security_journal.checkpoint_unverifiable_not_preserved state=%s reason=%s error=%s",
            reading.state.value, reason, type(error).__name__,
        )
        return
    logger.error(
        "security_journal.checkpoint_unverifiable_set_aside state=%s reason=%s preserved_as=%s",
        reading.state.value, reason, rejected.name,
    )


def set_aside_superseded_checkpoint(path: Path, attested_generation: int) -> Path:
    """Aparta un punto de control USABLE que `--accept-journal-loss` deja de reconocer; LANZA si no puede.

    Lo renombra a `<nombre>.superseded-g<G>-<UTC con microsegundos>-<4 hex>`. La generacion `G` que atestiguaba va en
    el nombre porque este fichero es la unica prueba que sobrevive si la auditoria no llega a escribirse.
    A diferencia de `_set_aside_unverifiable` NO traga el `OSError`: quien llama tiene que abortar ANTES de escribir
    el diario, o el operador se quedaria con un diario que no arranca y la exportacion gastada.
    """
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    superseded = path.with_name(f"{path.name}.superseded-g{attested_generation}-{stamp}-{secrets.token_hex(2)}")
    os.replace(path, superseded)
    logger.error(
        "security_journal.checkpoint_superseded_set_aside attested_generation=%d preserved_as=%s",
        attested_generation, superseded.name,
    )
    return superseded


def restore_superseded_checkpoint(superseded: Path, path: Path) -> None:
    """Devuelve a `path` un punto de control apartado por `set_aside_superseded_checkpoint`; LANZA si no puede.

    Se usa cuando el diario que justificaba el apartado no llego a escribirse: un punto de control ausente hace que
    el siguiente intento entre por «punto de control ausente», que no contrasta ni mide lo perdido. No pisa un
    fichero que haya aparecido en `path` (`os.replace` lo sobrescribiria): ese seria un punto de control nuevo.
    """
    if path.exists():
        raise FileExistsError(f"ya existe un fichero en {path.name}; no se pisa")
    os.replace(superseded, path)
    logger.error(
        "security_journal.checkpoint_superseded_restored preserved_as=%s", superseded.name,
    )


def superseded_checkpoint_names(path: Path, attested_generation: int) -> set[str]:
    """Nombres de los puntos de control ya apartados por `set_aside_superseded_checkpoint` para esa generacion.

    Es el testigo que usan las ordenes tras una interrupcion DENTRO del apartado: el renombrado pudo ocurrir antes de
    que la funcion retornara, y solo el directorio lo sabe.
    """
    prefix = f"{path.name}.superseded-g{attested_generation}-"
    return {name for name in _list_directory_names(path.parent) if name.startswith(prefix)}


def _list_directory_names(directory: Path) -> list[str]:
    """Nombres del directorio; el `OSError` SUBE. Solo un directorio inexistente cuenta como «vacio».

    No se usa `Path.glob`: en `_WildcardSelector._select_from` envuelve el `scandir` en `except OSError` y devuelve
    una lista vacia ante cualquier fallo (EACCES incluido), o sea que el detector fallaba ABIERTO justo cuando no
    podia mirar. Es el mismo defecto que `safe_read.path_presence` arreglo para `os.path.lexists`, y el mismo criterio:
    solo `FileNotFoundError` significa ausente.
    """
    try:
        with os.scandir(directory) as entries:
            return [entry.name for entry in entries]
    except FileNotFoundError:
        return []


_SET_ASIDE_SHAPE = re.compile(r"\.superseded-g\d+-\d{8}T\d{12}Z-[0-9a-f]{4}\Z")


def incomplete_set_aside_refusal(path: Path, state: CheckpointState) -> str | None:
    """UNICO sitio que decide si hay un apartado incompleto; devuelve el mensaje de rechazo, o `None` si no lo hay.

    Un `.superseded-g*` SIN punto de control usable es un apartado que algun proceso no completo: lo dejan una
    importacion con `--accept-journal-loss` o una reconstruccion con `--database-was-restored`. Un SIGKILL, un corte
    de luz, un Ctrl-C o una reversion fallida entre apartar y escribir el diario no dejan a nadie vivo que devuelva el
    fichero; sin esta comprobacion el siguiente intento entraria por «punto de control ausente» (N = 0, sin aviso).
    Con un punto de control USABLE el apartado es el de una orden ya completada (la resiembra escribio el nuevo):
    benigno, y avisar ahi ensenaria al operador a despacharlo justo el dia que signifique algo. Si la resiembra de
    una orden completada fallo, el punto de control tambien falta y la comprobacion SI salta: el detector no esta y
    es correcto volver a avisar. Un punto de control presente pero inverificable cuenta como no usable. Las salidas
    del mensaje (devolverlo o sacarlo del directorio) no pasan por estas ordenes: el operador no queda atascado. No
    se le dice que lo borre: es la unica prueba del punto de control anterior.

    Lanza `OSError` si no puede listar el directorio (`_list_directory_names` no lo traga): cada orden lo traduce a su
    propio error de fallo cerrado. Un directorio inexistente no es un fallo: no puede contener apartados.
    """
    if state is CheckpointState.USABLE:
        return None
    found = sorted(
        name
        for name in _list_directory_names(path.parent)
        if name.startswith(f"{path.name}.superseded-g") and _SET_ASIDE_SHAPE.fullmatch(name[len(path.name):])
    )
    if not found:
        return None
    return (
        f"Hay un punto de control apartado ({', '.join(found)}) y {path.name} no esta o no es verificable: una "
        "importacion con `--accept-journal-loss` o una reconstruccion con `--database-was-restored` se interrumpio "
        "(o su resiembra fallo) y el punto de control quedo sin reponer, asi que seguir ahora no contrastaria la "
        f"frescura. Devuelvalo a su nombre original ({path.name}) para que la comprobacion vuelva a funcionar; si de "
        "verdad quiere seguir sin ella, muevalo FUERA de ese directorio sin borrarlo: es la unica prueba del punto "
        "de control anterior. No se escribe nada."
    )


def write_checkpoint(
    path: Path,
    keyring: Keyring,
    last_generation: int,
    last_sha256: str,
    instance_id: str,
    *,
    sha256_at_generation: Callable[[int], str | None],
    contrasted_after: int,
) -> None:
    """Escritura atomica: temporal en el mismo directorio, `fsync` y `os.replace` sobre el destino.

    H2: nunca retrocede. Si el checkpoint actual es VALIDO y de una generacion mayor, no se escribe (defensa si
    dos procesos llegan en orden inverso; el orden normal ya lo da escribirlo bajo el bloqueo del diario).
    Si ya es el mismo, tampoco se reescribe: el vaciado periodico lo llama cada minuto aunque no anexe nada.

    Nunca avala una cola que contradiga al checkpoint actual: antes de avanzar o sobrescribir, la linea de la
    generacion del checkpoint vigente tiene que seguir teniendo el sha que ese checkpoint firmo
    (`classify_checkpoint`). Si no, se registra como error y no se escribe nada; si no, un atacante que reescribe
    el fichero y recalcula la cadena (SHA-256 sin clave) haria firmar la falsificacion al vaciado periodico.
    `sha256_at_generation` es obligatorio a proposito y debe leer por el descriptor que ya tiene el bloqueo del
    diario (ver `writer.flush`). `contrasted_after` tambien: es la generacion del checkpoint que el llamante leyo
    al contrastar la ventana (0 si no habia), y sin el un llamador que lo olvide dejaria de comprobar en silencio.
    """
    # Invariante: no existe un punto de control de la generacion 0. Sin esta guarda el estado es construible y
    # entonces el arranque (`verify_checkpoint_against_tail`, que con la cola del fichero vacio y el sha
    # GENESIS_PREV --solo con esos dos: con cualquier otro sha los dos lados niegan y coinciden-- compara contra
    # GENESIS_PREV) lo da por benigno mientras `checkpoint_contradicts_journal` (su lector no encuentra la linea 0)
    # dice que contradice: dos sitios decidiendo lo contrario sobre el mismo estado. Se LANZA y no se retorna en
    # silencio porque esta funcion ya tiene retornos que ni escriben ni lanzan (por eso sus llamadores releen el
    # fichero para saber si escribio) y otro mas seria la misma trampa; ademas atestiguar un diario vacio es un error de
    # programacion, no una carrera: ningun llamador legitimo lo hace.
    if last_generation < 1:
        raise ValueError(
            f"un punto de control nunca atestigua un diario vacio: la generacion minima es 1 (recibida {last_generation})"
        )
    current = _read_valid_checkpoint(path, keyring, instance_id)
    if (0 if current is None else current[0]) < contrasted_after:
        # El llamante contrasto (contrasted_after, cola] con el checkpoint que leyo; si ahora hay uno mas bajo o
        # ninguno (desaparecio o lo reemplazaron en el hueco de la consulta), el tramo hasta el nuevo no se vio.
        logger.error("security_journal.checkpoint_changed_during_contrast")
        return
    if current is not None:
        if current[0] > last_generation:
            logger.warning("security_journal.checkpoint_ahead")
            return
        if current == (last_generation, last_sha256):
            return
        file_sha256 = sha256_at_generation(current[0])
        verdict = classify_checkpoint(
            checkpoint_generation=current[0],
            checkpoint_sha256=current[1],
            last_file_generation=last_generation,
            sha256_at_checkpoint_generation=file_sha256,
        )
        if verdict is not CheckpointVerdict.CORRECT:
            logger.error(
                "security_journal.checkpoint_refused_to_advance verdict=%s checkpoint_generation=%d "
                "checkpoint_sha256=%s file_generation=%d file_sha256_at_checkpoint_generation=%s",
                verdict.value, current[0], current[1], last_generation, file_sha256,
            )
            return
    key_version = keyring.active_version
    content = json.dumps(
        {
            "v": CHECKPOINT_FORMAT_VERSION,
            "instance_id": instance_id,
            "key_version": key_version,
            "last_generation": last_generation,
            "last_sha256": last_sha256,
            "mac": checkpoint_mac(keyring, last_generation, last_sha256, key_version, instance_id),
        },
        sort_keys=True,
    )
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, _FILE_MODE)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
