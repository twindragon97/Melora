"""Clave maestra, llavero y derivación de claves por propósito (ADR-0006 §10, M5b §6 paso 1).

Qué hace este módulo, y solo esto:

1. Obtiene la clave maestra (fichero, variable de entorno, o la genera en el
   primer arranque y la guarda con permisos `0600`).
2. La mantiene en un llavero `{versión: clave}` con una versión activa.
3. Deriva de ella, con HKDF-SHA256, una subclave por propósito.

**Qué no hace, a propósito:** cifrado AEAD de campos, rotación de claves y
recifrado. No tienen consumidor hasta M13/M21, y este proyecto ya pagó una vez
por código sin consumidor (los catorce ajustes que nunca llegaban al
contenedor, AT-9). El llavero ya tiene la **forma** que la rotación necesitará
(`{versión: clave}` con una activa, porque ADR-0006 §10 prohíbe retirar una
versión que referencie un `user_tombstone.digest_key_version`), pero nada
añade una segunda versión todavía.

La clave maestra no se devuelve ni se registra: ningún método la retorna, el
`repr` de `Keyring` no la muestra, y dentro del módulo solo se usa como
entrada de HKDF. Lo que sí se devuelve es una subclave derivada, porque quien
la pide la necesita para trabajar.

Lo que **no** se afirma, para que nadie lo lea aquí como una barrera: el campo
`keys_by_version` es público y un llamador que tenga el llavero puede leerlo.
Esconderlo tras un cierre o un atributo privado no compraría nada (el mismo
llamador puede derivar lo que quiera) y costaría claridad; la protección real
es que nada fuera de este módulo lo lee (hoy solo se pasa al construirlo en
las pruebas) y que no aparece en ningún log ni `repr`.

Formato del fichero de clave (hoy): **una línea, 32 bytes en base64**, que es
la versión 1, activa. El formato de varias versiones lo fijará el encargo de
rotación; se distinguirá sin ambigüedad porque base64 estándar no contiene `:`
y un fichero con `:` se rechaza hoy en vez de interpretarse a medias.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import logging
import os
import secrets
import stat
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType

from melora.platform.config import (
    SECRET_KEY_ENV,
    SECRET_KEY_FILE_ENV,
    KeyringSettings,
    load_keyring_settings,
)
from melora.platform.errors import ConfigurationError, KeyringUnavailableError

_logger = logging.getLogger(__name__)

KEY_LENGTH_BYTES = 32

# El llavero de M5b tiene una sola versión. Existe como constante con nombre y
# no como un `1` suelto porque es el valor que acabará grabado en cada
# ciphertext y en cada `digest_key_version`: no debe poder cambiar por
# descuido.
INITIAL_KEY_VERSION = 1

# Permisos que se niegan: cualquier bit de grupo u otros (`0o077`). Con `0o640`
# el grupo puede leer la clave; con `0o604`, cualquiera. El propietario puede
# tener lo que quiera.
_GROUP_AND_OTHERS_MODE_BITS = 0o077
_KEY_FILE_MODE = 0o600


class KeyPurpose(StrEnum):
    """Los cinco propósitos de ADR-0006 §10, uno por subclave.

    **Los valores son etiquetas congeladas.** Cada valor es el `info` de HKDF
    (con `_INFO_PREFIX` delante): cambiar una sola letra cambia **todo lo que
    se haya derivado con ella**. Con `INSTANCE_SECRETS` o `USER_SECRETS` eso
    dejaría sin descifrar los secretos guardados; con `TOMBSTONE` es peor, porque
    un digest de tombstone no se puede recalcular (el `user_id` ya no existe)
    y quedaría inservible para siempre. Los nombres de los miembros de Python sí
    se pueden renombrar; los valores, nunca. `tests/unit/test_keyring.py` fija
    los cinco con vectores.

    Cada propósito tiene su subclave para que una fuga de una no comprometa las
    demás, y para que los secretos de instancia y los personales estén
    separados como exige D-29.
    """

    INSTANCE_SECRETS = "k_instance_secrets"
    USER_SECRETS = "k_user_secrets"
    MEDIA = "k_media"
    TOMBSTONE = "k_tombstone"
    MISC = "k_misc"


# Prefijo del `info` de HKDF. También congelado. Da un espacio de nombres a
# Melora: la misma clave maestra usada por otro software con HKDF y una
# etiqueta como `k_media` no produciría el mismo valor.
_INFO_PREFIX = "melora.keyring.purpose."


def _hkdf_sha256(
    input_key_material: bytes, *, info: bytes, length: int, salt: bytes = b""
) -> bytes:
    """HKDF-SHA256 (RFC 5869), con la biblioteca estándar.

    Se escribe aquí en vez de añadir `cryptography` porque son doce líneas y
    aún no hay otro uso de esa biblioteca (`.claude/rules/code-style.md`,
    "no introducir una dependencia para una funcionalidad trivial"). La
    corrección no descansa en la confianza: `tests/unit/test_keyring.py` la
    comprueba contra los vectores oficiales del RFC 5869.

    `salt` vacío equivale a `HashLen` ceros (RFC 5869 §2.2). Melora lo deja
    vacío porque la entrada ya es una clave aleatoria uniforme, y en ese caso
    la sal no aporta seguridad; una sal fija además sería otro valor congelado
    más que mantener.
    """
    hash_length = hashlib.sha256().digest_size
    if length > 255 * hash_length:
        raise ValueError("HKDF no puede producir tanto material de una sola vez")

    effective_salt = salt or bytes(hash_length)
    pseudorandom_key = hmac.new(effective_salt, input_key_material, hashlib.sha256).digest()

    output = b""
    previous_block = b""
    counter = 1
    while len(output) < length:
        previous_block = hmac.new(
            pseudorandom_key,
            previous_block + info + bytes([counter]),
            hashlib.sha256,
        ).digest()
        output += previous_block
        counter += 1
    return output[:length]


@dataclass(frozen=True, slots=True)
class Keyring:
    """`{versión: clave maestra}` con una versión activa.

    Un valor guardado (ciphertext, digest de tombstone) anota la `key_version`
    que lo produjo, y por eso el llavero puede guardar varias: leer un valor
    antiguo exige la versión con la que se hizo. ADR-0006 §10 añade que una
    versión referenciada por un `user_tombstone.digest_key_version` no se retira
    mientras ese tombstone exista.

    `keys_by_version` lleva `repr=False` y `compare=False`: el `repr` de una
    `dataclass` imprimiría las claves en cualquier volcado de locals o log de
    depuración (mismo motivo que `DatabaseRoleCredentials.password`), y `==`
    sobre secretos no es de tiempo constante.
    """

    active_version: int
    keys_by_version: Mapping[int, bytes] = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.active_version not in self.keys_by_version:
            raise ConfigurationError(
                f"La versión activa del llavero ({self.active_version}) no está en el llavero."
            )
        for version, key in self.keys_by_version.items():
            if version < 1:
                raise ConfigurationError(f"Versión de clave inválida: {version} (mínimo 1).")
            if len(key) != KEY_LENGTH_BYTES:
                raise ConfigurationError(
                    f"La clave de la versión {version} no mide {KEY_LENGTH_BYTES} bytes."
                )
        # Copia de solo lectura: quien construyó el llavero conservaría, si no,
        # un diccionario con el que añadir o cambiar claves después.
        object.__setattr__(self, "keys_by_version", MappingProxyType(dict(self.keys_by_version)))

    @property
    def versions(self) -> frozenset[int]:
        """Las versiones presentes. Las claves no se exponen, solo su existencia."""
        return frozenset(self.keys_by_version)

    def derive(self, purpose: KeyPurpose, *, key_version: int | None = None) -> bytes:
        """La subclave de `purpose`, calculada al momento con HKDF-SHA256.

        Sin `key_version` usa la activa: es lo que se necesita para **producir**
        un valor nuevo. Un valor ya guardado se **lee** con la `key_version`
        que anotó al escribirse.

        Se deriva a cada llamada y no se guarda en caché: la subclave vive en
        memoria mientras la usa quien la pidió, no durante toda la vida del
        proceso en un atributo que un volcado o un `repr` pudieran alcanzar.
        HKDF cuesta microsegundos; la caché no compraría nada que importe.

        Una versión que falta es el mismo fallo cerrado que un llavero perdido
        (ADR-0004 §6.1, S5): con una clave equivocada no se descifra mal, no se
        descifra.
        """
        version = self.active_version if key_version is None else key_version
        master_key = self.keys_by_version.get(version)
        if master_key is None:
            raise KeyringUnavailableError(
                f"El llavero no tiene la versión de clave {version}, y hay estado guardado "
                "que la necesita. Recupere el llavero de la copia del operador (D-91); "
                "no se genera una clave nueva porque no descifraría nada de lo existente."
            )
        return _hkdf_sha256(
            master_key,
            info=f"{_INFO_PREFIX}{purpose.value}".encode("ascii"),
            length=KEY_LENGTH_BYTES,
        )


#: Etiqueta del valor de comprobacion de clave. **Congelada**, por el mismo
#: motivo que las de `KeyPurpose`: si cambia, el valor guardado deja de
#: coincidir con el que se calcula y un llavero correcto se rechazaria.
_CHECK_VALUE_LABEL = b"melora.keyring.kcv.v1"

CHECK_VALUE_LENGTH_BYTES = 32


def check_value(keyring: Keyring, *, key_version: int | None = None) -> bytes:
    """Un valor que demuestra que esta es **la misma** clave de siempre.

    Cierra el hueco que encontro la auditoria de M5b (SEC-F4): el fallo cerrado
    de D-91 se dispara cuando la clave **falta**, no cuando es **otra**. Restaurar
    un backup en un anfitrion nuevo y poner cualquier base64 de 32 bytes en
    `MELORA_SECRET_KEY` arrancaba con normalidad y con la clave equivocada, y
    entonces `compute_subject_digest` produce digests que no coinciden con ningun
    `user_tombstone`: la seudonimizacion tras restaurar (ADR-0006 13.4) acunaria
    un seudonimo **nuevo** para la misma persona, rompiendo la estabilidad que
    13.3 promete, y cualquier cifrado futuro quedaria indescifrable. Es el mismo
    desastre que D-91 evita, un paso al lado.

    No revela nada de la clave: es un HMAC de una etiqueta fija bajo la subclave
    de `MISC`, asi que no sirve para descifrar ni para derivar nada, y se guarda
    en la base, que es lo que se restaura (el mismo razonamiento que la senal de
    `read_versions_in_use`: una marca junto al llavero desaparece con el).

    Se usa `MISC` y no un proposito nuevo para no anadir una sexta etiqueta
    congelada a `KeyPurpose` por una funcion que no cifra nada.
    """
    return hmac.new(
        keyring.derive(KeyPurpose.MISC, key_version=key_version),
        _CHECK_VALUE_LABEL,
        hashlib.sha256,
    ).digest()


def lazy_keyring() -> Callable[[], Keyring]:
    """Carga el llavero al primer uso, para procesos que no pueden leer la base para decidirlo.

    Lo usan `api` (la app se construye síncrona dentro de un bucle activo) y `worker` (su rol no
    puede leer `user_tombstone` ni las tablas cifradas). En los dos, `api_entrypoint` ya cargó (o
    generó) la clave y comprobó su valor de control antes de que nadie la use. Declarar la versión 1
    como «en uso» hace que, si la clave faltara, esto falle cerrado en vez de generar una nueva en
    silencio -- y el `worker` monta `/keyring` en solo lectura, así que ni podría escribirla.
    """
    loaded: Keyring | None = None

    def get() -> Keyring:
        nonlocal loaded
        if loaded is None:
            loaded = load_keyring(
                load_keyring_settings(),
                read_versions_in_use=lambda: frozenset({INITIAL_KEY_VERSION}),
            )
        return loaded

    return get


def load_keyring(
    settings: KeyringSettings,
    *,
    read_versions_in_use: Callable[[], frozenset[int]],
) -> Keyring:
    """Obtiene la clave maestra y devuelve el llavero, o se niega a arrancar.

    `key_versions_in_use` es lo que decide si una clave ausente es un primer
    arranque o una pérdida, y por eso es **obligatorio y sin valor por
    defecto**: es el conjunto de versiones de clave de las que **depende ya algo
    guardado** en la base de datos (la `key_version` de cada valor cifrado, la
    `digest_key_version` de cada tombstone). Quien llama lo lee de PostgreSQL.

    Por qué esa señal y no otra (la decisión importante de este módulo):

    - Una clave perdida es peligrosa **solo si algo depende de ella**. Si nada
      guardado necesita ninguna versión, generar una clave nueva no destruye
      nada: no había nada que descifrar. Ése es un primer arranque de verdad,
      y también lo es una instancia de antes de M5b que actualiza (tiene Owner
      y usuarios, pero ningún secreto cifrado ni tombstones).
    - Si algo depende de una versión y el llavero no está, generar otra clave
      **arrancaría sin quejarse** y dejaría inservibles los secretos de
      instancia, las sesiones de Last.fm y, sobre todo, los `digest_key_version`
      de los tombstones, que no se pueden recalcular porque el `user_id` ya no
      existe (ADR-0006 §10). Un servidor que "funciona" con una clave que no
      descifra nada es peor que uno que no arranca: por eso falla cerrado
      (D-91, ADR-0004 §6.1 punto 4).
    - La señal vive en la base de datos, que es lo que se restaura, y no junto
      a la clave. Una marca de "ya arrancó" guardada al lado del llavero (un
      fichero `.initialized`) desaparecería con él, que es exactamente el caso
      que hay que detectar. Y restaurar un backup en un anfitrión nuevo sin el
      llavero es el escenario canónico: la base trae los ciphertexts, el
      llavero no viene, y esta señal lo ve.
    Se recibe como **función y no como conjunto** por esto último. La versión
    anterior tomaba el conjunto ya calculado y documentaba la obligación de no
    pasar el vacío cuando la base no respondiera -- porque vacío significa
    "seguro generar". Una obligación escrita en un docstring es justo lo que
    este proyecto lleva pagando caro: basta un
    `versiones = consultar() if base_ok else frozenset()` para convertir una
    base caída en una clave nueva generada en silencio. Con una función, una
    consulta que falla **lanza**, y esa excepción llega hasta aquí y para el
    arranque. El caso peligroso deja de ser representable en vez de estar
    prohibido.

    También falla cerrado si el llavero existe pero le falta una de esas
    versiones (S5): una versión retirada mientras algo la usa.

    Errores: `KeyringUnavailableError` para "falta lo que hace falta"; el resto
    de problemas (formato, permisos, fichero ilegible) son `ConfigurationError`.
    """
    # Antes de nada: si esto lanza, el servidor no arranca, que es lo
    # correcto. No se captura aquí a propósito.
    key_versions_in_use = read_versions_in_use()
    key = _obtain_master_key(settings, key_versions_in_use=key_versions_in_use)
    keyring = Keyring(
        active_version=INITIAL_KEY_VERSION, keys_by_version={INITIAL_KEY_VERSION: key}
    )

    missing_versions = key_versions_in_use - keyring.versions
    if missing_versions:
        raise KeyringUnavailableError(
            f"El llavero cargado no tiene las versiones de clave {sorted(missing_versions)}, "
            "de las que depende estado ya guardado. Se niega a arrancar (D-91): "
            "recupere el llavero completo de la copia del operador."
        )
    return keyring


def _obtain_master_key(settings: KeyringSettings, *, key_versions_in_use: frozenset[int]) -> bytes:
    explicit_file = settings.secret_key_file
    inline_key = settings.inline_secret_key

    if explicit_file is not None:
        if _key_file_exists(explicit_file):
            if inline_key is not None:
                # El fichero gana por orden de ADR-0006 §10 (es la forma
                # preferida). Se avisa para que la variable sobrante no se
                # confunda con la clave que se está usando.
                _logger.warning(
                    "%s y %s están definidas a la vez; se usa el fichero y se ignora la variable.",
                    SECRET_KEY_FILE_ENV,
                    SECRET_KEY_ENV,
                )
            return _read_key_file(explicit_file)
        if inline_key is not None:
            # Un fichero configurado que no existe, con otra clave a mano, no se
            # resuelve solo: caer en silencio a la variable usaría una clave que
            # quizá no es la que el operador cree, y decidir por él cuál de las
            # dos es la buena no nos corresponde.
            raise _missing_file_with_inline_key_error(explicit_file)
        return _handle_missing_key_file(explicit_file, key_versions_in_use)

    if inline_key is not None:
        return _decode_key(inline_key, origin=SECRET_KEY_ENV)

    default_file = settings.default_key_file
    if _key_file_exists(default_file):
        return _read_key_file(default_file)
    return _handle_missing_key_file(default_file, key_versions_in_use)


def _missing_file_with_inline_key_error(explicit_file: Path) -> ConfigurationError:
    return ConfigurationError(
        f"{SECRET_KEY_FILE_ENV} apunta a {explicit_file}, que no existe, y "
        f"{SECRET_KEY_ENV} también está definida. Deje solo una de las dos."
    )


def load_keyring_if_present(settings: KeyringSettings) -> Keyring | None:
    """Sonda de solo lectura: devuelve el llavero si hay clave y `None` si no la hay.

    Nunca genera ni escribe una clave y no consulta la base de datos. Se devuelve `None`
    y no se lanza `KeyringUnavailableError` porque la ausencia es una respuesta normal de
    la sonda, no un fallo. Los errores de configuración (directorio en lugar de fichero,
    fichero y variable en conflicto, formato o permisos) siguen siendo `ConfigurationError`.
    """
    explicit_file = settings.secret_key_file
    inline_key = settings.inline_secret_key

    if explicit_file is not None:
        if _key_file_exists(explicit_file):
            key = _read_key_file(explicit_file)
        elif inline_key is not None:
            raise _missing_file_with_inline_key_error(explicit_file)
        else:
            return None
    elif inline_key is not None:
        key = _decode_key(inline_key, origin=SECRET_KEY_ENV)
    elif _key_file_exists(settings.default_key_file):
        key = _read_key_file(settings.default_key_file)
    else:
        return None
    return Keyring(active_version=INITIAL_KEY_VERSION, keys_by_version={INITIAL_KEY_VERSION: key})


def _key_file_exists(path: Path) -> bool:
    if path.is_dir():
        # Docker crea un **directorio** cuando se monta un fichero del anfitrión
        # que no existe. Tratarlo como "no hay clave" llevaría a generar una
        # dentro de un montaje que el operador cree que es un fichero.
        raise ConfigurationError(
            f"{path} es un directorio, no un fichero de clave. Si es un montaje de "
            "Docker, el fichero del anfitrión no existía cuando se creó el contenedor."
        )
    return path.is_file()


def _handle_missing_key_file(path: Path, key_versions_in_use: frozenset[int]) -> bytes:
    """No hay clave en `path`: primer arranque (se genera) o llavero perdido (se falla)."""
    if key_versions_in_use:
        raise KeyringUnavailableError(
            f"No hay fichero de clave en {path}, pero hay estado guardado que depende de "
            f"las versiones de clave {sorted(key_versions_in_use)}. No es un primer arranque: "
            "el llavero se ha perdido, y generar uno nuevo dejaría ese estado indescifrable "
            "(y los digests de tombstone, irrecalculables). El servidor no arranca. "
            "Restaure el llavero desde la copia segura que el operador debe conservar "
            "aparte de los backups (D-91); un backup de Melora no lo contiene."
        )
    return _generate_and_write_key(path)


def _generate_and_write_key(path: Path) -> bytes:
    key = secrets.token_bytes(KEY_LENGTH_BYTES)
    encoded_key = base64.b64encode(key) + b"\n"

    # Se escribe a un fichero temporal `0600` y se publica con `os.link`, que
    # falla si el destino ya existe. Dos motivos: (1) nunca hay un instante en
    # que `path` exista a medio escribir, y un arranque interrumpido no deja
    # una clave truncada que después se leería como "clave mal formada";
    # (2) si otro proceso generó la suya entre tanto, se pierde la carrera sin
    # pisar su clave, que es la única que descifrará lo que ese proceso cifre.
    temporary_path = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        file_descriptor = os.open(
            temporary_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, _KEY_FILE_MODE
        )
        with os.fdopen(file_descriptor, "wb") as key_file:
            key_file.write(encoded_key)
            key_file.flush()
            # Sin fsync, un corte de luz justo tras el primer arranque podría
            # dejar la clave sin escribir mientras la base ya guardó algo
            # cifrado con ella: exactamente el "llavero perdido" que este
            # módulo existe para evitar.
            os.fsync(key_file.fileno())
        try:
            os.link(temporary_path, path)
        except FileExistsError:
            _logger.info("Otro proceso generó la clave maestra a la vez; se usa la suya.")
            return _read_key_file(path)
    except OSError as exc:
        raise ConfigurationError(
            f"No se pudo escribir la clave maestra en {path} "
            f"({exc.strerror or type(exc).__name__}). Monte un volumen escribible ahí, "
            f"o defina {SECRET_KEY_FILE_ENV} o {SECRET_KEY_ENV}."
        ) from exc
    finally:
        # Si el padre no es un directorio el borrado falla con ENOTDIR, y esa excepción
        # taparía la `ConfigurationError` con el mensaje útil para el operador.
        _remove_leftover(temporary_path)

    _logger.warning(
        "PRIMER ARRANQUE: se ha generado la clave maestra y se ha guardado en %s. "
        "Haga ahora una copia de ese fichero, por un canal y un soporte DISTINTOS de los "
        "backups de Melora: los backups no la contienen (D-91) y, si se pierde, no se "
        "podrán descifrar los secretos de instancia ni reaplicar la seudonimización tras "
        "restaurar un backup. Su valor no se registra.",
        path,
    )
    return key


class SetAsideExposure(StrEnum):
    """Estado de la clave apartada: ¿estuvo legible por otros y se pudo corregir?"""

    NOT_EXPOSED = "not_exposed"
    RESTRICTED = "restricted"
    EXPOSED_NOT_RESTRICTED = "exposed_not_restricted"


@dataclass(frozen=True, slots=True)
class InstalledKey:
    """Resultado de instalar una clave aportada por el operador.

    `key` lleva `repr=False` por el mismo motivo que `Keyring.keys_by_version`.
    `set_aside_path` es donde quedó la clave que había antes (`None` si no había
    ninguna): se aparta, nunca se borra, porque podría ser la única que descifra
    algo guardado.

    `durability_confirmed` es `False` si la clave quedó publicada pero el `fsync` del
    directorio falló: la clave está instalada, aunque un corte de luz inmediato podría
    perder la publicación. `set_aside_exposure` distingue si la clave apartada estaba
    protegida, si estaba expuesta y se dejó en `0600`, o si estaba expuesta (o no se pudo
    comprobar) y no se pudo restringir. `previous_key_was_exposed` se deriva de ese estado:
    en cualquier exposición debe valorarse la clave como comprometida. Ninguno de los
    dos es un error de instalación.
    """

    key: bytes = field(repr=False, compare=False)
    set_aside_path: Path | None
    # `True` cuando el destino ya tenía exactamente esta clave: no se escribió ni se
    # apartó nada. Campo explícito (y no `set_aside_path=None`) porque `None` ya
    # significa "no había clave anterior" y el operador debe poder distinguirlos.
    already_installed: bool = False
    durability_confirmed: bool = True
    set_aside_exposure: SetAsideExposure = SetAsideExposure.NOT_EXPOSED

    @property
    def previous_key_was_exposed(self) -> bool:
        return self.set_aside_exposure is not SetAsideExposure.NOT_EXPOSED


class UnsafeKeyDestinationReason(StrEnum):
    """Por qué se rechazó el destino de la clave; quien llama elige el remedio por este valor."""

    NOT_REGULAR = "not_regular"
    OTHER_MOUNT = "other_mount"
    FOREIGN_OWNER = "foreign_owner"


class UnsafeKeyDestinationError(ConfigurationError):
    """El `secret.key` existente no es un destino seguro donde apartar o reemplazar."""

    def __init__(self, message: str, reason: UnsafeKeyDestinationReason) -> None:
        super().__init__(message)
        self.reason = reason


# Una clave válida ocupa 45 bytes con su salto de línea; 1 KiB da holgura de sobra y
# evita leer un fichero arbitrario entero en memoria.
_MAX_KEY_SOURCE_BYTES = 1024

# `O_NOFOLLOW` no existe en Windows: `getattr` deja que el módulo importe allí.
_NO_FOLLOW_FLAG = getattr(os, "O_NOFOLLOW", 0)
_NON_BLOCKING_FLAG = getattr(os, "O_NONBLOCK", 0)


def check_key_destination_writable(destination: Path) -> None:
    """Falla pronto, sin efectos duraderos, si no se podrá instalar una clave en `destination`.

    Un operador que actualiza la imagen pero conserva un compose viejo con el
    llavero en sólo lectura debe enterarse antes de restaurar la base, no después.
    """
    _key_file_exists(destination)
    _refuse_unsafe_existing_destination(destination)
    parent = destination.parent
    if not parent.is_dir():
        raise ConfigurationError(
            f"El directorio del llavero {parent} no existe o no es un directorio."
        )
    destination_exists = os.path.lexists(destination)
    # `os.access` no ve montajes de sólo lectura ni ACL: se prueba de verdad.
    probe_path = parent / f".{destination.name}.probe-{secrets.token_hex(8)}"
    probe_link_path = parent / f".{destination.name}.probe-link-{secrets.token_hex(8)}"
    try:
        try:
            file_descriptor = os.open(
                probe_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, _KEY_FILE_MODE
            )
            os.close(file_descriptor)
        except OSError as exc:
            raise ConfigurationError(
                f"No se puede escribir en el directorio del llavero {parent} "
                f"({exc.strerror or type(exc).__name__}). "
                "Monte el volumen del llavero con escritura."
            ) from exc
        # La clave anterior se aparta con un enlace duro; si no se puede, `install_key`
        # fallaría cuando la base ya está restaurada. Se enlaza el destino real y no un
        # fichero de prueba: un `secret.key` montado como fichero suelto puede no
        # distinguirse por `st_dev`, pero Linux da EXDEV al enlazar entre montajes.
        # Sin clave anterior no se enlaza nada, así que un llavero vacío no necesita la sonda.
        if destination_exists:
            try:
                _hard_link(destination, probe_link_path)
            except OSError as exc:
                raise ConfigurationError(
                    f"El llavero {parent} no admite enlaces duros o {destination} es un fichero "
                    f"montado aparte ({exc.strerror or type(exc).__name__}). El enlace es "
                    "necesario para apartar la clave anterior sin dejar el llavero sin clave: "
                    "monte el directorio del llavero entero."
                ) from exc
    finally:
        _remove_leftover(probe_path)
        _remove_leftover(probe_link_path)


def _hard_link(source: Path, link_path: Path) -> None:
    """`os.link` sin seguir enlaces simbólicos donde el sistema lo permite.

    Sin ello, un enlace simbólico puesto entre la comprobación y el enlace haría que
    éste actuara sobre un fichero de fuera del llavero.
    """
    if os.link in os.supports_follow_symlinks:
        os.link(source, link_path, follow_symlinks=False)
    else:
        os.link(source, link_path)


def _refuse_destination_on_other_device(destination: Path) -> None:
    """Rechaza un `secret.key` que esté en otro dispositivo que su directorio.

    Es el caso de un montaje por bind de un fichero suelto: el enlace duro daría
    EXDEV y el `replace` EBUSY, ya con la base restaurada.
    """
    try:
        destination_device = os.lstat(destination).st_dev
        parent_device = os.stat(destination.parent).st_dev
    except OSError as exc:
        raise ConfigurationError(
            f"No se pudo inspeccionar {destination} ({exc.strerror or type(exc).__name__})."
        ) from exc
    if destination_device != parent_device:
        raise UnsafeKeyDestinationError(
            f"{destination} está en un dispositivo distinto al de su directorio (¿montaje "
            "de un fichero suelto?). No se puede apartar ni reemplazar: monte el "
            "directorio del llavero entero.",
            UnsafeKeyDestinationReason.OTHER_MOUNT,
        )


def _refuse_unsafe_existing_destination(destination: Path) -> None:
    """Rechaza un destino existente que no sea un fichero regular del usuario del proceso.

    Se mira con `lstat`: un enlace simbólico haría que el enlace duro y el `chmod`
    posteriores actuaran sobre un fichero de fuera del llavero.
    """
    try:
        status = os.lstat(destination)
    except FileNotFoundError:
        return
    except NotADirectoryError:
        # El padre es un fichero: no hay destino que inspeccionar y quien llama
        # da el error del directorio del llavero.
        return
    except OSError as exc:
        raise ConfigurationError(
            f"No se pudo inspeccionar {destination} ({exc.strerror or type(exc).__name__})."
        ) from exc
    if not stat.S_ISREG(status.st_mode):
        raise UnsafeKeyDestinationError(
            f"{destination} no es un fichero regular (un enlace simbólico u otro tipo "
            "de fichero no se acepta como clave del llavero).",
            UnsafeKeyDestinationReason.NOT_REGULAR,
        )
    # Antes que el propietario: a un montaje suelto ajeno hay que decirle que es un
    # montaje, no que cambie el propietario.
    _refuse_destination_on_other_device(destination)
    if _permissions_are_checkable() and status.st_uid != os.getuid() and os.getuid() != 0:
        raise UnsafeKeyDestinationError(
            f"{destination} pertenece a otro usuario (uid {status.st_uid}, el proceso "
            f"corre como {os.getuid()}): no se podría apartar de forma segura.",
            UnsafeKeyDestinationReason.FOREIGN_OWNER,
        )


def _installed_key_equals(destination: Path, key: bytes) -> bool:
    # Ilegible, no regular, con permisos laxos, de otro usuario o mal formada: no es
    # "la misma", se aparta y se avisa.
    loaded = _read_regular_file_bounded(destination)
    if loaded is None:
        return False
    status, raw_content = loaded
    if _permissions_are_checkable():
        is_foreign = status.st_uid != os.getuid() and os.getuid() != 0
        if is_foreign or mode_exposes_key_to_group_or_others(status.st_mode):
            return False
    try:
        current_key = _decode_key(raw_content.decode("ascii"), origin="clave instalada")
    except (UnicodeDecodeError, ConfigurationError):
        return False
    return hmac.compare_digest(current_key, key)


def install_key(key: bytes, destination: Path) -> InstalledKey:
    """Instala `key` (ya validada) como `destination`, apartando la que hubiera.

    Recibe los bytes y no la ruta de origen para que lo instalado sea exactamente
    lo que quien llama ya leyó y usó, sin una segunda lectura que pudiera cambiar.
    Si el destino ya contiene esa misma clave no se toca nada.

    El proceso que llama ya corre con el usuario del servicio (el entrypoint baja
    privilegios antes de lanzar la orden), así que el fichero nace con el
    propietario correcto y no hace falta `chown`.

    Orden pensado para no dejar nunca el llavero a medias: primero se escribe un temporal `0600` junto al
    destino (mismo directorio, para que el `replace` sea atómico); sólo entonces se
    aparta la clave anterior con un enlace duro y se publica la nueva encima. La
    clave anterior no se mueve nunca, así que ni un fallo ni una interrupción dejan
    el destino sin clave.
    """
    if len(key) != KEY_LENGTH_BYTES:
        raise ConfigurationError(
            f"La clave a instalar mide {len(key)} bytes; debe medir {KEY_LENGTH_BYTES}."
        )
    had_previous_key = _key_file_exists(destination)
    # Repite la comprobación previa: el destino pudo cambiar entre ella y ahora.
    _refuse_unsafe_existing_destination(destination)
    if had_previous_key and _installed_key_equals(destination, key):
        return InstalledKey(key=key, set_aside_path=None, already_installed=True)
    encoded_key = base64.b64encode(key) + b"\n"

    temporary_path = destination.with_name(f".{destination.name}.{secrets.token_hex(8)}.tmp")
    set_aside_path: Path | None = None
    try:
        _write_private_file(temporary_path, encoded_key)
        if had_previous_key:
            set_aside_path = _set_aside_by_hard_link(destination)
        os.replace(temporary_path, destination)
    except OSError as exc:
        reason = exc.strerror or type(exc).__name__
        if set_aside_path is not None and not _remove_set_aside_duplicate(set_aside_path):
            raise ConfigurationError(
                f"No se pudo instalar la clave en {destination} ({reason}). La clave "
                f"anterior sigue en su sitio; queda un duplicado en {set_aside_path} "
                "que puede borrar."
            ) from exc
        raise ConfigurationError(
            f"No se pudo instalar la clave en {destination} ({reason}). "
            "La clave anterior, si la había, sigue en su sitio."
        ) from exc
    finally:
        _remove_leftover(temporary_path)

    # Desde aquí la clave nueva ya está publicada: nada de lo que sigue puede deshacerla
    # ni hacer creer a quien llama que no se instaló.
    durability_confirmed = _try_to_sync_directory(destination.parent)
    exposure = (
        _restrict_set_aside(set_aside_path)
        if set_aside_path is not None
        else SetAsideExposure.NOT_EXPOSED
    )
    return InstalledKey(
        key=key,
        set_aside_path=set_aside_path,
        durability_confirmed=durability_confirmed,
        set_aside_exposure=exposure,
    )


def _try_to_sync_directory(directory: Path) -> bool:
    try:
        _fsync_directory(directory)
    except OSError as exc:
        _logger.warning(
            "La clave se publicó en %s pero no se pudo confirmar su escritura en disco (%s).",
            directory,
            exc.strerror or type(exc).__name__,
        )
        return False
    return True


def _restrict_set_aside(set_aside_path: Path) -> SetAsideExposure:
    """Deja la clave apartada en `0600` e indica si estuvo expuesta y si se pudo corregir.

    `RESTRICTED` sólo se devuelve si el `fchmod` se hizo de verdad; si no se pudo
    comprobar o corregir (apartado no regular, fallo al abrir o al cambiar el modo) es
    `EXPOSED_NOT_RESTRICTED`, para que quien llama no afirme un `0600` que no existe.

    Se hace después de publicar la nueva: el enlace duro comparte inodo con la clave que
    estaba en uso, y cambiar el modo antes habría tocado el fichero en uso. La clave
    anterior con permisos laxos no se corrige en silencio: quien llama debe avisar de que
    pudo leerla otro usuario.
    """
    if not _permissions_are_checkable():
        return SetAsideExposure.NOT_EXPOSED
    try:
        # Descriptor sin seguir enlaces y `fchmod` sobre él: con la ruta, quien pudiera
        # escribir en el llavero cambiaría el apartado por un enlace simbólico entre
        # la comprobación y el `chmod` y alteraría un fichero de fuera.
        file_descriptor = os.open(
            set_aside_path, os.O_RDONLY | _NO_FOLLOW_FLAG | _NON_BLOCKING_FLAG
        )
        try:
            status = os.fstat(file_descriptor)
            if not stat.S_ISREG(status.st_mode):
                _logger.warning(
                    "La clave apartada %s no es un fichero regular; no se toca.",
                    set_aside_path,
                )
                return SetAsideExposure.EXPOSED_NOT_RESTRICTED
            if not mode_exposes_key_to_group_or_others(status.st_mode):
                return SetAsideExposure.NOT_EXPOSED
            _logger.warning(
                "La clave anterior apartada en %s era legible por grupo u otros (modo %04o).",
                set_aside_path,
                status.st_mode & 0o777,
            )
            os.fchmod(file_descriptor, _KEY_FILE_MODE)
        finally:
            os.close(file_descriptor)
    except OSError as exc:
        _logger.warning(
            "No se pudo restringir la clave apartada %s a 0600 (%s).",
            set_aside_path,
            exc.strerror or type(exc).__name__,
        )
        return SetAsideExposure.EXPOSED_NOT_RESTRICTED
    return SetAsideExposure.RESTRICTED


def read_key_source(source: Path) -> bytes:
    """Lee y valida una clave aportada por el operador; los errores nunca llevan bytes de clave."""
    # Sin seguir enlaces: un enlace simbólico en la ruta del operador podría
    # apuntar a cualquier fichero legible por el servicio.
    try:
        # Sin bloqueo: abrir una tubería sin escritor se quedaría esperando antes del `fstat`.
        file_descriptor = os.open(source, os.O_RDONLY | _NO_FOLLOW_FLAG | _NON_BLOCKING_FLAG)
    except OSError as exc:
        raise ConfigurationError(
            f"No se pudo abrir el fichero de clave {source} "
            f"({exc.strerror or type(exc).__name__}); un enlace simbólico no se acepta."
        ) from exc
    try:
        # `fstat` sobre el descriptor ya abierto: comprobar la ruta y abrirla
        # después dejaría una ventana para cambiarla entre medias. Va antes de
        # `fdopen`, que en Linux ya falla con un directorio.
        try:
            is_regular_file = stat.S_ISREG(os.fstat(file_descriptor).st_mode)
        except OSError:
            os.close(file_descriptor)
            raise
        if not is_regular_file:
            os.close(file_descriptor)
            raise ConfigurationError(f"{source} no es un fichero regular.")
        with os.fdopen(file_descriptor, "rb") as source_file:
            raw_content = source_file.read(_MAX_KEY_SOURCE_BYTES + 1)
    except OSError as exc:
        raise ConfigurationError(
            f"No se pudo leer el fichero de clave {source} ({exc.strerror or type(exc).__name__})."
        ) from exc
    if len(raw_content) > _MAX_KEY_SOURCE_BYTES:
        raise ConfigurationError(
            f"El fichero de clave {source} supera {_MAX_KEY_SOURCE_BYTES} bytes: "
            "no es una clave de Melora."
        )
    try:
        text = raw_content.decode("ascii")
    except UnicodeDecodeError:
        raise ConfigurationError(f"El fichero de clave {source} no es texto ASCII.") from None
    return _decode_key(text, origin=str(source))


def read_set_aside_key(path: Path) -> bytes | None:
    """Lee una clave apartada sin exigir permisos estrictos; devuelve `None` ante cualquier fallo.

    Sirve para comparar la clave apartada con la instalada cuando estaba expuesta, que es justo el caso en que la
    lectura normal la rechazaría. Nunca lanza ni deja bytes de clave en un mensaje.
    """
    loaded = _read_regular_file_bounded(path)
    if loaded is None:
        return None
    try:
        return _decode_key(loaded[1].decode("ascii"), origin="clave apartada")
    except (UnicodeDecodeError, ConfigurationError):
        return None


def _read_regular_file_bounded(path: Path) -> tuple[os.stat_result, bytes] | None:
    """Lee un fichero regular sin seguir enlaces, sin bloquearse y con tope de tamaño.

    Devuelve su `fstat` y su contenido, o `None` ante cualquier fallo. El `fstat` va
    sobre el descriptor ya abierto: mirar la ruta y abrirla después dejaría una ventana
    para cambiarle el tipo entre medias.
    """
    try:
        file_descriptor = os.open(path, os.O_RDONLY | _NO_FOLLOW_FLAG | _NON_BLOCKING_FLAG)
    except OSError:
        return None
    try:
        with os.fdopen(file_descriptor, "rb") as opened_file:
            status = os.fstat(opened_file.fileno())
            if not stat.S_ISREG(status.st_mode):
                return None
            raw_content = opened_file.read(_MAX_KEY_SOURCE_BYTES + 1)
    except OSError:
        return None
    if len(raw_content) > _MAX_KEY_SOURCE_BYTES:
        return None
    return status, raw_content


def _write_private_file(path: Path, content: bytes) -> None:
    # `0600` desde la creación: con `chmod` después habría un instante con la
    # clave legible según la máscara del proceso.
    file_descriptor = os.open(
        path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NO_FOLLOW_FLAG, _KEY_FILE_MODE
    )
    with os.fdopen(file_descriptor, "wb") as private_file:
        private_file.write(content)
        private_file.flush()
        os.fsync(private_file.fileno())


def _set_aside_path_for(destination: Path) -> Path:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return destination.with_name(
        f"{destination.name}.set-aside-{timestamp}-{secrets.token_hex(4)}"
    )


def _set_aside_by_hard_link(destination: Path) -> Path:
    """Guarda la clave actual con un enlace duro y deja `destination` donde está.

    Renombrarla dejaría un instante sin `secret.key`; con el enlace, la publicación
    posterior (`os.replace`) es atómica y `destination` nunca falta. `os.link` no
    pisa un destino existente, así que tampoco puede sobrescribir otra clave apartada.
    """
    set_aside_path = _set_aside_path_for(destination)
    try:
        _hard_link(destination, set_aside_path)
    except OSError as exc:
        raise ConfigurationError(
            f"No se pudo apartar la clave anterior de {destination} "
            f"({exc.strerror or type(exc).__name__}): no se ha cambiado nada y la "
            "clave anterior sigue intacta."
        ) from exc
    return set_aside_path


def _remove_set_aside_duplicate(set_aside_path: Path) -> bool:
    try:
        set_aside_path.unlink()
    except OSError:
        return False
    return True


def _fsync_directory(directory: Path) -> None:
    # En Windows no se puede abrir un directorio para sincronizarlo.
    if os.name != "posix":
        return
    directory_descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(directory_descriptor)
    finally:
        os.close(directory_descriptor)


def _remove_leftover(temporary_path: Path) -> None:
    try:
        temporary_path.unlink(missing_ok=True)
    except OSError as exc:
        _logger.warning(
            "No se pudo borrar el fichero temporal %s (%s).",
            temporary_path,
            exc.strerror or type(exc).__name__,
        )


def _permissions_are_checkable() -> bool:
    """`True` si el sistema tiene permisos POSIX que se puedan comprobar.

    Función aparte para que un test pueda simular ambos casos: es lo único
    que distingue el camino de Windows del de POSIX.
    """
    return os.name == "posix"


def mode_exposes_key_to_group_or_others(mode: int) -> bool:
    """`True` si `mode` da algún acceso a grupo u otros. Pura, para poder probarla en cualquier SO."""
    return bool(mode & _GROUP_AND_OTHERS_MODE_BITS)


def _read_key_file(path: Path) -> bytes:
    _refuse_if_readable_by_others(path)
    try:
        raw_content = path.read_text(encoding="ascii")
    except (OSError, UnicodeDecodeError):
        # `from None`: el contenido de un fichero de clave no debe acabar en
        # una traza, ni siquiera dentro de la excepción original.
        raise ConfigurationError(f"No se pudo leer el fichero de clave {path}.") from None
    return _decode_key(raw_content, origin=str(path))


def _refuse_if_readable_by_others(path: Path) -> None:
    if not _permissions_are_checkable():
        # No se finge que pasó. En Windows, `st_mode` no refleja las ACL que
        # de verdad protegen el fichero, así que cualquier comprobación
        # basada en él daría un "todo bien" sin significado. Se dice en el log
        # y la protección queda en manos del operador.
        _logger.warning(
            "No se puede comprobar que %s solo sea legible por su propietario: este "
            "sistema no tiene permisos POSIX. La comprobación NO se ha hecho. "
            "Restrinja el acceso al fichero con las ACL del sistema.",
            path,
        )
        return
    try:
        status = path.stat()
    except OSError:
        raise ConfigurationError(f"No se pudo leer el fichero de clave {path}.") from None

    # `0600` solo protege la clave si el `0` de "nadie mas" incluye a quien la
    # lee: un fichero `0600` de **otro** usuario pasaba la comprobacion de bits
    # (SEC-F5 de M5b). Se exime a root, que puede leer cualquier cosa de todos
    # modos, para no romper un despliegue que monte el llavero como root y
    # corra el proceso como root.
    if status.st_uid != os.getuid() and os.getuid() != 0:
        raise ConfigurationError(
            f"El fichero de clave {path} pertenece a otro usuario (uid "
            f"{status.st_uid}, el proceso corre como {os.getuid()}). Se niega a "
            "arrancar: sus permisos no dicen nada sobre quien mas puede leerlo."
        )
    if mode_exposes_key_to_group_or_others(status.st_mode):
        # Se niega en vez de corregir con `chmod`: si otro usuario pudo leerla
        # hasta ahora, la clave ya está comprometida y arreglar el permiso en
        # silencio ocultaría que hay que rotarla.
        raise ConfigurationError(
            f"El fichero de clave {path} es legible por grupo u otros "
            f"(modo {status.st_mode & 0o777:04o}). Se niega a arrancar: restrinja el acceso "
            "(`chmod 600`) y valore si la clave debe considerarse comprometida."
        )


def _decode_key(text: str, *, origin: str) -> bytes:
    # `origin` es el nombre de la variable o la ruta, nunca el contenido: un
    # mensaje de error es un log, y la clave no se registra ni truncada.
    stripped = text.strip()
    if ":" in stripped:
        raise ConfigurationError(
            f"{origin} parece un fichero de llavero con varias versiones, que este "
            "servidor aún no soporta: solo acepta una línea con la clave en base64."
        )
    try:
        key = base64.b64decode(stripped, validate=True)
    except (binascii.Error, ValueError):
        raise ConfigurationError(
            f"La clave maestra de {origin} no es base64 válido "
            f"(se esperan {KEY_LENGTH_BYTES} bytes codificados)."
        ) from None
    if len(key) != KEY_LENGTH_BYTES:
        raise ConfigurationError(
            f"La clave maestra de {origin} mide {len(key)} bytes; debe medir {KEY_LENGTH_BYTES}."
        )
    return key
