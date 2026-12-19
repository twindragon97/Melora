"""Configuración del servidor: lee variables `MELORA_*` del entorno y de `.env`.

Python puro: sin `pydantic`. `.env` nunca se versiona;
este módulo lo lee si existe, pero un valor ya
presente en el entorno del proceso siempre gana sobre el fichero.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, tzinfo
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.engine import URL

from melora.platform.errors import ConfigurationError

if TYPE_CHECKING:
    from melora.acquisition.bulk_drainer import BulkDrainSettings
    from melora.lastfm.loved_sync_runner import LovedSyncRunnerSettings
    from melora.lastfm.pacer import PacerSettings
    from melora.library.playlist_import_runner import PlaylistImportRunnerSettings
    from melora.media.artwork_ingest import ArtworkStorageLimits
    from melora.playback.rules import ListenWindow

_ENV_FILE_NAME = ".env"
_ENV_PREFIX = "MELORA_"

_logger = logging.getLogger(__name__)

# Nombres de las variables de contraseña de cada rol. Se exportan para que
# nadie los vuelva a escribir a mano: un literal
# duplicado en `entrypoints/api_entrypoint.py` o en un test sobrevive
# silenciosamente a un cambio de `_ENV_PREFIX`, convirtiendo el descarte de
# credenciales en un no-op que ningún test detecta.
DB_HOST_ENV = f"{_ENV_PREFIX}DB_HOST"
DB_PORT_ENV = f"{_ENV_PREFIX}DB_PORT"
DB_NAME_ENV = f"{_ENV_PREFIX}DB_NAME"
DB_OWNER_USER_ENV = f"{_ENV_PREFIX}DB_OWNER_USER"
DB_APP_USER_ENV = f"{_ENV_PREFIX}DB_APP_USER"
DB_WORKER_USER_ENV = f"{_ENV_PREFIX}DB_WORKER_USER"
# Valores por defecto de la conexión: los del despliegue con Docker Compose.
# Siguen siendo sobrescribibles; las contraseñas no tienen defecto.
DEFAULT_DB_HOST = "postgres"
DEFAULT_DB_PORT = "5432"
DEFAULT_DB_NAME = "melora"
DEFAULT_DB_OWNER_USER = "melora_owner"
DEFAULT_DB_APP_USER = "melora_app"
DEFAULT_DB_WORKER_USER = "melora_worker"
OWNER_PASSWORD_ENV = f"{_ENV_PREFIX}DB_OWNER_PASSWORD"
APP_PASSWORD_ENV = f"{_ENV_PREFIX}DB_APP_PASSWORD"
WORKER_PASSWORD_ENV = f"{_ENV_PREFIX}DB_WORKER_PASSWORD"
BACKUP_PASSWORD_ENV = f"{_ENV_PREFIX}DB_BACKUP_PASSWORD"
# Si la variable de la contraseña no está puesta, se lee de un fichero. La
# variable `_FILE` de cada rol permite cambiar la ruta; el defecto es donde el
# despliegue monta el secreto de ese rol.
OWNER_PASSWORD_FILE_ENV = f"{OWNER_PASSWORD_ENV}_FILE"
APP_PASSWORD_FILE_ENV = f"{APP_PASSWORD_ENV}_FILE"
WORKER_PASSWORD_FILE_ENV = f"{WORKER_PASSWORD_ENV}_FILE"
BACKUP_PASSWORD_FILE_ENV = f"{BACKUP_PASSWORD_ENV}_FILE"
DEFAULT_OWNER_PASSWORD_FILE = "/run/melora/db/owner/password"
DEFAULT_APP_PASSWORD_FILE = "/run/melora/db/app/password"
DEFAULT_WORKER_PASSWORD_FILE = "/run/melora/db/worker/password"
DEFAULT_BACKUP_PASSWORD_FILE = "/run/melora/db/backup/password"

# A diferencia de los otros tres roles, cuyo nombre está en el `.env` del
# operador, el nombre del rol de copia es **canónico y no configurable**:
# vive también en
# `docker/postgres-init/01-init-roles.sh` y en la migración 0076, que lo
# escribe literal. La contraseña sigue siendo opcional: sin ella la copia no
# funciona, pero el servidor arranca.
BACKUP_USER = "melora_backup"

# Directorio de destino de las copias de seguridad. Es un volumen
# propio, fuera de `/data`: un artefacto dentro del árbol respaldado se
# respaldaría a sí mismo. Ruta fija a propósito: configurarla
# permitiría ponerla dentro de `/data` o en la capa efímera del contenedor. La
# redirección a un disco externo se hace en el compose, no aquí.
BACKUP_DIR = "/backups"

# Zona horaria en que se interpreta la hora de la copia nocturna. Un
# ajuste propio y no `TZ` del servicio, que cambiaria la hora de todos los
# registros; y no una zona fija en el codigo, porque Melora es autoalojada.
BACKUP_TIMEZONE_ENV = f"{_ENV_PREFIX}BACKUP_TIMEZONE"
_DEFAULT_BACKUP_TIMEZONE = "UTC"
NIGHTLY_BACKUP_ENABLED_ENV = f"{_ENV_PREFIX}NIGHTLY_BACKUP_ENABLED"

# Config del handshake público: nombres exportados por el
# mismo motivo que los de arriba, para que nadie los reescriba a mano.
MINIMUM_CLIENT_VERSION_ENV = f"{_ENV_PREFIX}MINIMUM_CLIENT_VERSION"
SERVER_NAME_ENV = f"{_ENV_PREFIX}SERVER_NAME"
_DEFAULT_MINIMUM_CLIENT_VERSION = "0.1.0"

# Config del login: TTL del access token opaco.
ACCESS_TOKEN_TTL_SECONDS_ENV = f"{_ENV_PREFIX}ACCESS_TOKEN_TTL_SECONDS"
_DEFAULT_ACCESS_TOKEN_TTL_SECONDS = 900

# Config de la validación de sesión: como mucho una escritura de
# `last_seen_at` cada N segundos por sesión.
SESSION_LAST_SEEN_THROTTLE_SECONDS_ENV = f"{_ENV_PREFIX}SESSION_LAST_SEEN_THROTTLE_SECONDS"
_DEFAULT_SESSION_LAST_SEEN_THROTTLE_SECONDS = 60

# Config del refresh rotatorio: ventana de gracia y TTL del
# refresh token según `remember_device`. `MELORA_SESSION_ABSOLUTE_MAX_DAYS`
# no está aquí: el tope absoluto se fija una sola vez, al iniciar
# sesión (en el login), y el refresh solo lo **lee** de
# `session.absolute_expires_at` -- nunca lo recalcula.
REFRESH_REUSE_GRACE_SECONDS_ENV = f"{_ENV_PREFIX}REFRESH_REUSE_GRACE_SECONDS"
# 60 s. La ventana existe
# para que un reintento honesto tras perder la respuesta no se confunda con un
# robo, y se mide contra el `used_at` que escribe el servidor: un cliente que
# no logre reintentar dentro de la ventana no tiene gracia ninguna. Diez
# segundos es un tiempo rutinario para un móvil que entra en un túnel o para un
# portátil que se suspende, así que la ventana no cubría el caso que existe
# para cubrir. Sesenta sigue siendo un punto ciego acotado de detección de
# reutilización, y ése es el precio consciente.
_DEFAULT_REFRESH_REUSE_GRACE_SECONDS = 60
REFRESH_TTL_REMEMBERED_DAYS_ENV = f"{_ENV_PREFIX}REFRESH_TTL_REMEMBERED_DAYS"
_DEFAULT_REFRESH_TTL_REMEMBERED_DAYS = 90
REFRESH_TTL_SESSION_HOURS_ENV = f"{_ENV_PREFIX}REFRESH_TTL_SESSION_HOURS"
_DEFAULT_REFRESH_TTL_SESSION_HOURS = 24

# Tope absoluto de una sesión con "Remember this device" marcado,
# fijado una sola vez, al iniciar sesión (`identity/login.py`). Deliberadamente
# fuera de `RefreshTokenSettings` (ver su docstring): el refresh nunca
# recalcula este valor, solo lee `session.absolute_expires_at` ya guardado.
# Sin "Remember this device", el tope absoluto coincide con
# `REFRESH_TTL_SESSION_HOURS_ENV` (24h): no hace falta un segundo valor para
# ese caso, ambos valen lo mismo.
SESSION_ABSOLUTE_MAX_DAYS_ENV = f"{_ENV_PREFIX}SESSION_ABSOLUTE_MAX_DAYS"
_DEFAULT_SESSION_ABSOLUTE_MAX_DAYS = 180

# Entorno declarado del proceso (guarda de `melora seed --demo-catalog`). Vive aquí y no como un booleano
# suelto porque el nombre "development"/"production" es lo que aparece en el
# `.env` que alguien escribe a mano, y un booleano invita a la ambigüedad
# de qué significa `True`.
ENVIRONMENT_ENV = f"{_ENV_PREFIX}ENVIRONMENT"

# Clave maestra. Nombres exportados por el mismo
# motivo que los de arriba.
SECRET_KEY_FILE_ENV = f"{_ENV_PREFIX}SECRET_KEY_FILE"
SECRET_KEY_ENV = f"{_ENV_PREFIX}SECRET_KEY"
# Ruta por defecto del llavero, elegida a propósito FUERA de `/data`:
# `/data` es justo lo que un backup ingenuo del volumen recoge, y la clave
# viajaría junto a los secretos que cifra.
# `/keyring` es un volumen propio de `docker-compose.yml`, que sobrevive a
# reinicios, a la recreación del contenedor y a las actualizaciones, y que
# ninguna restauración de Melora toca (Melora solo restaura la base de datos y
# `/data/media`). Se puede sustituir con `MELORA_SECRET_KEY_FILE` para montar
# un secreto del anfitrión en su lugar.
DEFAULT_SECRET_KEY_FILE = "/keyring/secret.key"

# Intervalo entre purgas de retención de la auditoría. Una hora:
# la retención se mide en años, así que una entrada caducada que espera unos
# minutos más no cambia nada, y la purga es una consulta por lote que casi
# siempre no encuentra filas, de modo que ir más despacio tampoco ahorra nada.
# El mínimo de 1 evita un `0` que la dispararía en cada latido.
AUDIT_PURGE_INTERVAL_SECONDS_ENV = f"{_ENV_PREFIX}AUDIT_PURGE_INTERVAL_SECONDS"
_DEFAULT_AUDIT_PURGE_INTERVAL_SECONDS = 3600


class Environment(StrEnum):
    """Los dos valores reconocidos de `MELORA_ENVIRONMENT`.

    `PRODUCTION` es el valor de reserva de todo lo que no sea exactamente
    `"development"` (ver `parse_environment`): es el que hace que
    `melora seed --demo-catalog` se niegue a escribir.
    """

    DEVELOPMENT = "development"
    PRODUCTION = "production"


def parse_environment(raw: str | None) -> Environment:
    """`MELORA_ENVIRONMENT` -> `Environment`, sin lanzar nunca por un valor desconocido.

    La comparación es exacta y sensible a mayúsculas: solo la cadena literal
    `"development"` produce `Environment.DEVELOPMENT`. Cualquier otra cosa
    -- ausente, cadena vacía, mal escrita, o `"Development"` con mayúscula --
    se resuelve a `Environment.PRODUCTION`. Es una regla dura: un `.env` sin esta variable, o con una errata,
    tiene que comportarse como una instancia real, nunca como un entorno de
    desarrollo que deja sembrar datos de demostración.

    Deliberadamente no lanza `ConfigurationError` como el resto de este
    módulo: hacerlo tumbaría un servidor en producción ya en marcha por una
    errata de configuración con solo reiniciar el proceso, que es justo el
    accidente que esta función existe para no agravar. En su lugar, un valor
    no reconocido queda registrado con el nombre de la variable, para que el
    olvido sea visible sin ser fatal.
    """
    if raw == Environment.DEVELOPMENT.value:
        return Environment.DEVELOPMENT
    if raw is None:
        # Ausente no es lo mismo que mal escrita, y el aviso lo dice: con
        # `%r` sobre `None` el operador leía `MELORA_ENVIRONMENT=None` y podía
        # entender que el valor literal era "None" y que el problema estaba en
        # lo que había escrito, cuando el problema es que no había escrito
        # nada. Es un nivel más bajo a propósito: no definirla es el caso
        # normal de una instancia real.
        _logger.info(
            "%s no está definida; se asume %s (la semilla de demostración no "
            "se registra ni se ejecuta).",
            ENVIRONMENT_ENV,
            Environment.PRODUCTION.value,
        )
    elif raw != Environment.PRODUCTION.value:
        _logger.warning(
            "%s no es un valor reconocido (llegaron %d caracteres; admitidos: %s/%s); "
            "se trata como %s.",
            ENVIRONMENT_ENV,
            len(raw),
            Environment.DEVELOPMENT.value,
            Environment.PRODUCTION.value,
            Environment.PRODUCTION.value,
        )
    return Environment.PRODUCTION


def load_declared_environment() -> Environment:
    """El entorno declarado, leído antes de que exista un `Settings` completo.

    `_build_parser()` (`entrypoints/cli.py`) tiene que saber
    si registra `melora seed` **antes** de llamar a `load_settings()`, porque
    `melora --help` sigue teniendo que funcionar sin credenciales de base de
    datos configuradas -- el mismo motivo que ya obligaba a
    `load_handshake_settings()` y al resto de "configuraciones parciales" de
    este módulo a ser independientes de `Settings`. Misma forma que esas:
    carga `.env` primero y lee solo lo que necesita.

    `load_settings()` vuelve a leer `MELORA_ENVIRONMENT` por su cuenta para
    construir el `Settings` completo; las dos lecturas ven el mismo valor
    porque `load_dotenv_into_environ()` solo mete una variable en
    `os.environ` la primera vez que se la encuentra (`setdefault`), así que
    la segunda llamada no la puede pisar con otra cosa.
    """
    load_dotenv_into_environ()
    return parse_environment(os.environ.get(ENVIRONMENT_ENV))


# Claves descartadas con `discard_env_variable`: `load_dotenv_into_environ`
# no debe reinyectarlas. Registro de módulo, no por instancia: el descarte
# es una propiedad del proceso, no de una llamada concreta a `load_settings`.
_discarded_env_variables: set[str] = set()


def _project_root() -> Path:
    """Raíz de MeloraServer, deducida de la ubicación de este módulo."""
    # src/melora/platform/config.py -> src/melora/platform -> src/melora ->
    # src -> MeloraServer
    return Path(__file__).resolve().parents[3]


def _find_dotenv(start: Path) -> Path | None:
    """Busca `.env` en `start` y en sus padres, **sin salir del proyecto**.

    Antes subía hasta la raíz del disco: un `.env` olvidado en el perfil del
    usuario o en un directorio compartido escribible inyectaba host, base y
    contraseñas de rol sin dejar rastro de qué fichero se había usado. La
    ruta explícita de `MELORA_ENV_FILE` sigue estando disponible para quien
    quiera otra ubicación.
    """
    explicit = os.environ.get(f"{_ENV_PREFIX}ENV_FILE")
    if explicit:
        candidate = Path(explicit)
        return candidate if candidate.is_file() else None

    root = _project_root()
    for directory in (start, *start.parents):
        candidate = directory / _ENV_FILE_NAME
        if candidate.is_file():
            return candidate
        if directory == root:
            break
    fallback = root / _ENV_FILE_NAME
    return fallback if fallback.is_file() else None


def _parse_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            values[key] = value
    return values


def load_dotenv_into_environ(start: Path | None = None) -> None:
    """Carga `.env` en `os.environ` sin sobrescribir variables ya definidas.

    Omite las claves marcadas con `discard_env_variable`: sin esto, una
    llamada posterior a `load_settings()` (que siempre empieza llamando a
    esta función) reinyectaría desde el fichero justo la variable que el
    descarte existe para eliminar.
    """
    dotenv_path = _find_dotenv(start or Path.cwd())
    if dotenv_path is None:
        return
    for key, value in _parse_dotenv(dotenv_path).items():
        if key in _discarded_env_variables:
            continue
        os.environ.setdefault(key, value)


def discard_env_variable(name: str) -> None:
    """Saca `name` de `os.environ` de forma irreversible para el resto del proceso.

    Cubre también la lectura desde fichero: `_read_role_password` no vuelve a
    leer la contraseña de un rol descartado, ni de la variable ni de su fichero.

    A diferencia de un `os.environ.pop(name, None)` directo, registra el
    nombre para que `load_dotenv_into_environ` nunca lo vuelva a cargar desde
    `.env`. Sin este registro, el descarte se deshacía solo en cuanto algo
    volvía a llamar a `load_settings()`: la contraseña de `melora_owner`
    seguía en el `.env` en disco y `setdefault` la reinyectaba.
    """
    _discarded_env_variables.add(name)
    os.environ.pop(name, None)


def reject_unedited_placeholder(name: str, value: str) -> None:
    """Rechaza un valor con forma `<...>`: un marcador que el operador debía
    sustituir. Dejarlo pasar arrancaría el servidor con un valor que nadie eligió.
    No se repite el valor en el mensaje.
    """
    stripped = value.strip()
    if len(stripped) >= 2 and stripped.startswith("<") and stripped.endswith(">"):
        raise ConfigurationError(
            f"{name} parece un marcador sin editar "
            f"(llegaron {len(value)} caracteres); sustitúyelo por un valor real "
            "en el docker-compose.yml de la raíz."
        )


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ConfigurationError(f"Falta la variable de entorno obligatoria {name}")
    reject_unedited_placeholder(name, value)
    return value


def _optional(name: str, default: str) -> str:
    """El valor de `name`, o `default` si **no hay valor**.

    Una variable presente pero **vacía** cuenta como ausente, igual que en
    `_require` (que trata `""` como falta) y que en `server_name`
    (`os.environ.get(...) or None`). No era así, y rompió el arranque en
    producción: `docker-compose.yml` pasa los ajustes opcionales como
    `${VAR:-}`, porque un contenedor no puede recibir "esta variable no
    existe" desde una plantilla -- lo más parecido es la cadena vacía. Con
    `os.environ.get(name, default)`, esa cadena vacía llegaba como valor
    presente y `parse_int_env` la rechazaba: `MELORA_PASSWORD_ARGON2_MEMORY_KIB=''
    no es un entero válido`, y el contenedor entraba en bucle de reinicio.

    Tratar vacío como ausente es además lo que espera quien edita un `.env` a
    mano: dejar una línea sin valor es la forma natural de decir "usa el
    valor por defecto", no de pedir un entero vacío.
    """
    value = os.environ.get(name)
    if not value:
        return default
    reject_unedited_placeholder(name, value)
    return value


_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


def parse_log_level(name: str, raw: str) -> str:
    """El nivel de log en mayúsculas, o `ConfigurationError` si no es uno de los
    de `logging`. El mensaje lista los admitidos y no repite el valor recibido.
    """
    level = raw.strip().upper()
    if level not in _LOG_LEVELS:
        raise ConfigurationError(
            f"{name} no es un nivel de log válido (llegaron {len(raw)} caracteres); "
            f"valores admitidos: {', '.join(_LOG_LEVELS)}."
        )
    return level


def parse_int_env(name: str, raw: str, *, minimum: int | None = None) -> int:
    """`int(raw)`, pero como el resto de la configuración: `ConfigurationError`
    en vez de un `ValueError` pelado, y con un mínimo razonable opcional.

    Sin esto, `MELORA_ACCESS_TOKEN_TTL_SECONDS=abc`
    reventaba dentro del factory de Uvicorn con un `ValueError` sin
    contexto, y `=0` emitía sesiones ya caducadas sin decir nada. Compartida
    por `load_access_token_settings` (este módulo) e
    `identity/passwords.py:load_password_hashing_settings`, que tenían el
    mismo `int(os.environ[...])` crudo.

    `minimum=None` (por defecto) solo valida que sea un entero: úsalo cuando
    quien llama ya aplica su propio mínimo de dominio después (por ejemplo,
    `_validate_hard_minimum` en `identity/passwords.py`, con su propio
    mensaje "mínimo duro"), para no duplicar ni tapar ese mensaje con uno
    genérico.
    """
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigurationError(
            f"{name} no es un entero válido (llegaron {len(raw)} caracteres)."
        ) from exc
    if minimum is not None and value < minimum:
        raise ConfigurationError(
            f"{name}={value} está por debajo del mínimo permitido ({minimum})."
        )
    return value


def parse_float_env(name: str, raw: str, *, minimum: float | None = None) -> float:
    """Mismo motivo que `parse_int_env`, para los ajustes del worker (lease,
    heartbeat, backoff) que se miden en segundos fraccionarios y no en
    enteros.
    """
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigurationError(
            f"{name} no es un número válido (llegaron {len(raw)} caracteres)."
        ) from exc
    if minimum is not None and value < minimum:
        raise ConfigurationError(
            f"{name}={value} está por debajo del mínimo permitido ({minimum})."
        )
    return value


@dataclass(frozen=True, slots=True)
class DatabaseRoleCredentials:
    """Credenciales de un rol de PostgreSQL para un host/puerto/base ya conocidos.

    `password` es opcional a propósito: los cuatro roles se reparten
    entre procesos distintos, y ningún proceso debe recibir la contraseña de
    un rol que no le toca usar. El nombre del rol sí se conoce siempre —no es
    un secreto y las migraciones lo necesitan para conceder permisos—, pero
    sin contraseña ese rol no se puede usar para conectarse.

    `password` lleva `repr=False`: sin esto,
    el `repr` por defecto de una `dataclass` la imprime en claro, y el
    `Settings` original (con la contraseña de `melora_owner` todavía dentro)
    sigue vivo como local de `api_entrypoint.run`/`cli.main` durante toda la
    vida del proceso — un volcado de locals en una excepción o en un log de
    depuración entregaría la credencial, que es justo la amenaza que
    `_without_owner_credentials` existe para cerrar.
    """

    user: str
    password: str | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class Settings:
    """Configuración inmutable de un proceso `melora api` o `melora worker`."""

    db_host: str
    db_port: int
    db_name: str
    db_owner: DatabaseRoleCredentials
    db_app: DatabaseRoleCredentials
    db_worker: DatabaseRoleCredentials

    api_host: str
    api_port: int

    log_level: str
    migration_lock_timeout_ms: int
    worker_heartbeat_interval_seconds: float

    # Con valor por defecto y al final a propósito: es el único campo de
    # `Settings` que ya existía antes de declarar el entorno (todo `.env` sin
    # `MELORA_ENVIRONMENT` era, de hecho, indistinguible de producción) y
    # varias pruebas unitarias construyen `Settings(...)` a mano sin conocer
    # este campo. Que el propio tipo por defecto sea `PRODUCTION` -- no
    # `DEVELOPMENT` -- es la misma guarda de `parse_environment` aplicada
    # también a quien construye `Settings` sin pasar por `load_settings()`.
    environment: Environment = Environment.PRODUCTION

    # Mismo motivo para el valor por defecto: las pruebas construyen `Settings`
    # a mano y no tienen por qué conocer un ajuste que solo lee el worker.
    audit_purge_interval_seconds: int = _DEFAULT_AUDIT_PURGE_INTERVAL_SECONDS

    # El nombre es canónico (`BACKUP_USER`); lo opcional es la contraseña, y sin
    # ella `backup_database_url` lanza `ConfigurationError`.
    db_backup: DatabaseRoleCredentials = DatabaseRoleCredentials(
        user=BACKUP_USER, password=None
    )
    backup_dir: str = field(default_factory=lambda: str(backup_volume_directory()))
    # Con valor por defecto por el mismo motivo que los demas: las pruebas
    # construyen `Settings` a mano. Ya resuelto a `tzinfo`, no una cadena.
    backup_timezone: tzinfo = UTC
    # APAGADO por omision en codigo: las pruebas construyen la app sin pasar por el compose y la primera
    # vuelta del bucle hace una copia si no hay ninguna. Es `docker-compose.yml` quien lo enciende.
    nightly_backup_enabled: bool = False
    # Vacío: no se confía en ninguna cabecera `X-Forwarded-*` (comportamiento sin proxy).
    # Cada elemento es una IP o un CIDR ya validado y en forma canónica.
    trusted_proxies: tuple[str, ...] = ()
    # `None`: no se sirven métricas. Con valor, la exposición Prometheus del `api` escucha en
    # ese puerto, distinto del público, y no en el puerto de la API.
    metrics_port: int | None = None

    @property
    def is_development(self) -> bool:
        """Predicado legible en el punto de uso.

        `melora seed --demo-catalog` y el registro del subcomando en el
        parser de la CLI lo consultan en vez de comparar `self.environment`
        contra `Environment.DEVELOPMENT` en cada sitio.
        """
        return self.environment is Environment.DEVELOPMENT

    def _database_url(
        self,
        credentials: DatabaseRoleCredentials,
        password_variable: str,
    ) -> str:
        if credentials.password is None:
            raise ConfigurationError(
                f"Este proceso no recibió la contraseña del rol "
                f"'{credentials.user}' ({password_variable}). Los roles "
                "se reparten entre procesos: `api` usa melora_owner "
                "para migrar y melora_app para servir, y además "
                "melora_backup solo para leer al hacer copias de seguridad"
                "; `worker` solo usa melora_worker y no recibe "
                "melora_backup. Si un proceso necesita un rol que no tiene, "
                "el reparto está mal, y dárselo sería quitar la defensa en "
                "profundidad que justifica separarlos."
            )
        # Construido por componentes, nunca concatenando: una contraseña con
        # `@` desviaría la conexión a otro host (y le entregaría las
        # credenciales), y una con `%` autenticaría con un secreto distinto
        # del configurado. `URL.create` codifica cada parte.
        return URL.create(
            drivername="postgresql+asyncpg",
            username=credentials.user,
            password=credentials.password,
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        ).render_as_string(hide_password=False)

    @property
    def owner_database_url(self) -> str:
        """DSN del rol `melora_owner`. Solo la fase de preparación lo usa."""
        return self._database_url(self.db_owner, OWNER_PASSWORD_ENV)

    @property
    def app_database_url(self) -> str:
        """DSN del rol `melora_app`. Lo usa `api` mientras sirve tráfico."""
        return self._database_url(self.db_app, APP_PASSWORD_ENV)

    @property
    def worker_database_url(self) -> str:
        """DSN del rol `melora_worker`. Solo lo usa `melora worker`."""
        return self._database_url(self.db_worker, WORKER_PASSWORD_ENV)

    @property
    def backup_database_url(self) -> str:
        """DSN del rol `melora_backup` (solo lectura). Solo lo usa `api`."""
        return self._database_url(self.db_backup, BACKUP_PASSWORD_ENV)


def parse_backup_timezone(raw: str) -> tzinfo:
    """`MELORA_BACKUP_TIMEZONE` -> `tzinfo`; un nombre invalido lanza `ConfigurationError`.

    Ausente o vacia ya llega aqui como `UTC` (`_optional`), sin ruido: un
    servidor sin la variable no debe dejar de arrancar por ello. Presente y mal escrita es otra cosa: es un error del operador, y
    caer en silencio a UTC (o dejar la copia sin programar) se veria solo
    cuando faltase una copia. Por eso se niega a arrancar, igual que
    `parse_int_env`: el fallo sale en el primer arranque tras el cambio, con
    el nombre de la variable, y no semanas despues. Tambien falla si la
    imagen no trae `tzdata`, lo cual es lo correcto: la zona pedida no se
    puede honrar.

    `UTC` se resuelve sin `tzdata` (zona fija de la libreria estandar).
    """
    if raw == _DEFAULT_BACKUP_TIMEZONE:
        return UTC
    try:
        return ZoneInfo(raw)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ConfigurationError(
            f"{BACKUP_TIMEZONE_ENV} no es una zona horaria IANA valida "
            f"(llegaron {len(raw)} caracteres; por ejemplo 'Europe/Madrid'), "
            "o la imagen no incluye tzdata."
        ) from exc


def _read_role_password(
    role: str, password_env: str, file_env: str, default_file: str
) -> str | None:
    """Contraseña de un rol: la variable si está puesta; si no, su fichero.

    Un fichero ausente deja `None` (cada proceso sólo recibe la de su rol; quien
    la necesita decide si es obligatoria). Uno que existe pero no se lee o está
    vacío es un error del despliegue y se niega a arrancar. Los mensajes
    nombran rol, variable y ruta, nunca el contenido.

    Si la variable fue descartada con `discard_env_variable`, devuelve `None`
    sin mirar ni la variable ni el fichero: el descarte cubre las dos vías.
    """
    if password_env in _discarded_env_variables:
        return None
    from_env = os.environ.get(password_env)
    if from_env:
        return from_env
    path = os.environ.get(file_env) or default_file
    try:
        raw = Path(path).read_bytes().decode("utf-8")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        # `from None`: el `.object` de la excepción lleva el fichero entero y
        # saldría en un `repr` o en un traceback encadenado.
        raise ConfigurationError(
            f"No se pudo leer la contrasena del rol {role} ({file_env}={path})."
        ) from None
    except OSError as exc:
        raise ConfigurationError(
            f"No se pudo leer la contrasena del rol {role} ({file_env}={path})."
        ) from exc
    # Un único salto de línea final: los editores y `echo` lo añaden, y
    # cualquier otro espacio podría formar parte de la contraseña.
    if raw.endswith("\r\n"):
        raw = raw[:-2]
    elif raw.endswith("\n"):
        raw = raw[:-1]
    if not raw:
        raise ConfigurationError(
            f"El fichero de contrasena del rol {role} esta vacio ({file_env}={path})."
        )
    return raw


def load_settings() -> Settings:
    """Construye `Settings` a partir del entorno del proceso, cargando `.env` antes."""
    load_dotenv_into_environ()

    api_port = parse_int_env(
        f"{_ENV_PREFIX}API_PORT", _optional(f"{_ENV_PREFIX}API_PORT", "8000")
    )
    return Settings(
        db_host=_optional(DB_HOST_ENV, DEFAULT_DB_HOST),
        db_port=parse_int_env(DB_PORT_ENV, _optional(DB_PORT_ENV, DEFAULT_DB_PORT)),
        db_name=_optional(DB_NAME_ENV, DEFAULT_DB_NAME),
        # Los nombres de los tres roles se conocen siempre: las migraciones
        # conceden permisos por nombre. Las contraseñas solo las recibe el
        # proceso que debe usar ese rol.
        db_owner=DatabaseRoleCredentials(
            user=_optional(DB_OWNER_USER_ENV, DEFAULT_DB_OWNER_USER),
            password=_read_role_password(
                "owner",
                OWNER_PASSWORD_ENV,
                OWNER_PASSWORD_FILE_ENV,
                DEFAULT_OWNER_PASSWORD_FILE,
            ),
        ),
        db_app=DatabaseRoleCredentials(
            user=_optional(DB_APP_USER_ENV, DEFAULT_DB_APP_USER),
            password=_read_role_password(
                "app", APP_PASSWORD_ENV, APP_PASSWORD_FILE_ENV, DEFAULT_APP_PASSWORD_FILE
            ),
        ),
        db_worker=DatabaseRoleCredentials(
            user=_optional(DB_WORKER_USER_ENV, DEFAULT_DB_WORKER_USER),
            password=_read_role_password(
                "worker",
                WORKER_PASSWORD_ENV,
                WORKER_PASSWORD_FILE_ENV,
                DEFAULT_WORKER_PASSWORD_FILE,
            ),
        ),
        db_backup=DatabaseRoleCredentials(
            user=BACKUP_USER,
            password=_read_role_password(
                "backup",
                BACKUP_PASSWORD_ENV,
                BACKUP_PASSWORD_FILE_ENV,
                DEFAULT_BACKUP_PASSWORD_FILE,
            ),
        ),
        api_host=_optional(f"{_ENV_PREFIX}API_HOST", "127.0.0.1"),
        api_port=api_port,
        log_level=parse_log_level(
            f"{_ENV_PREFIX}LOG_LEVEL", _optional(f"{_ENV_PREFIX}LOG_LEVEL", "INFO")
        ),
        migration_lock_timeout_ms=parse_int_env(
            f"{_ENV_PREFIX}MIGRATION_LOCK_TIMEOUT_MS",
            _optional(f"{_ENV_PREFIX}MIGRATION_LOCK_TIMEOUT_MS", "5000"),
        ),
        worker_heartbeat_interval_seconds=parse_float_env(
            f"{_ENV_PREFIX}WORKER_HEARTBEAT_INTERVAL_SECONDS",
            _optional(f"{_ENV_PREFIX}WORKER_HEARTBEAT_INTERVAL_SECONDS", "15"),
        ),
        environment=parse_environment(os.environ.get(ENVIRONMENT_ENV)),
        audit_purge_interval_seconds=parse_int_env(
            AUDIT_PURGE_INTERVAL_SECONDS_ENV,
            _optional(
                AUDIT_PURGE_INTERVAL_SECONDS_ENV, str(_DEFAULT_AUDIT_PURGE_INTERVAL_SECONDS)
            ),
            minimum=1,
        ),
        backup_timezone=parse_backup_timezone(
            _optional(BACKUP_TIMEZONE_ENV, _DEFAULT_BACKUP_TIMEZONE)
        ),
        nightly_backup_enabled=_flag(NIGHTLY_BACKUP_ENABLED_ENV, default=False),
        trusted_proxies=parse_trusted_proxies(_optional(TRUSTED_PROXIES_ENV, "")),
        metrics_port=parse_metrics_port(_optional(METRICS_PORT_ENV, ""), api_port=api_port),
    )


METRICS_PORT_ENV = f"{_ENV_PREFIX}METRICS_PORT"
_MAX_TCP_PORT = 65535


def parse_metrics_port(raw: str, *, api_port: int) -> int | None:
    """Puerto de la exposición de métricas, o `None` si está vacío (apagada).

    Un valor no numérico, fuera de 1-65535 o igual al puerto de la API es
    `ConfigurationError`: servir las métricas en el puerto público las dejaría
    al alcance de cualquiera, y el segundo `bind` fallaría de todos modos.
    """
    if not raw.strip():
        return None
    port = parse_int_env(METRICS_PORT_ENV, raw.strip(), minimum=1)
    if port > _MAX_TCP_PORT:
        raise ConfigurationError(f"{METRICS_PORT_ENV}={port} no es un puerto TCP válido (1-{_MAX_TCP_PORT}).")
    if port == api_port:
        raise ConfigurationError(
            f"{METRICS_PORT_ENV}={port} coincide con el puerto de la API: las métricas van en un puerto aparte."
        )
    return port


TRUSTED_PROXIES_ENV = f"{_ENV_PREFIX}TRUSTED_PROXIES"
# Una red más amplia que estos prefijos confía en casi todo internet aunque no sea /0.
_WIDEST_TRUSTED_IPV4_PREFIX = 8
_WIDEST_TRUSTED_IPV6_PREFIX = 16
# Redes IPv6 cuyos 32 bits finales son una dirección IPv4 (mapeada, compatible y NAT64): un proxy de
# doble pila las compara con clientes IPv4, así que se juzgan por su prefijo IPv4 equivalente.
_IPV4_EMBEDDING_IPV6_NETWORKS = (
    ipaddress.IPv6Network("::ffff:0:0/96"),
    ipaddress.IPv6Network("::/96"),
    ipaddress.IPv6Network("64:ff9b::/96"),
)
_IPV4_EMBEDDING_PREFIX = 96


def _equivalent_ipv4_prefix(network: ipaddress.IPv6Network) -> int | None:
    """Prefijo IPv4 que cubre una red IPv6 que solapa con un tramo incrustador, o `None`.

    Una red más amplia que el tramo incrustador (p. ej. `::/16`) cubre todo IPv4: prefijo 0.
    """
    if any(network.overlaps(embedding) for embedding in _IPV4_EMBEDDING_IPV6_NETWORKS):
        return max(network.prefixlen, _IPV4_EMBEDDING_PREFIX) - _IPV4_EMBEDDING_PREFIX
    return None


def parse_trusted_proxies(raw: str) -> tuple[str, ...]:
    """Lista separada por comas de IP o CIDR a formas canónicas, o `ConfigurationError`.

    Vacío significa «ningún proxy de confianza». Se valida aquí y no en Uvicorn porque este
    trata en silencio un elemento mal escrito como un literal que nunca coincide. El comodín
    `*` se rechaza: confiaría en cualquier origen y dejaría falsificar la IP del cliente.
    Los CIDR con bits de host (`10.0.0.1/8`) se rechazan por probable errata. Las redes
    más amplias que /8 (IPv4) o /16 (IPv6), `0.0.0.0/0` y `::/0` incluidas, se rechazan por la
    misma razón que `*`; las redes IPv6 que incrustan IPv4 (`::ffff:0:0/96`, `::/96`,
    `64:ff9b::/96`) se juzgan por su prefijo IPv4 equivalente. Una IP suelta, pública o no, no
    se ve afectada.
    """
    if not raw.strip():
        return ()
    entries: list[str] = []
    for item in raw.split(","):
        text = item.strip()
        try:
            parsed = ipaddress.ip_network(text, strict=True) if "/" in text else ipaddress.ip_address(text)
        except ValueError:
            raise ConfigurationError(
                f"{TRUSTED_PROXIES_ENV}: {text!r} no es una IP ni un CIDR válido "
                "(lista separada por comas, p. ej. 172.18.0.0/16,::1)."
            ) from None
        if isinstance(parsed, ipaddress.IPv4Network | ipaddress.IPv6Network):
            widest_prefix = (
                _WIDEST_TRUSTED_IPV4_PREFIX if parsed.version == 4 else _WIDEST_TRUSTED_IPV6_PREFIX
            )
            if parsed.prefixlen < widest_prefix:
                raise ConfigurationError(
                    f"{TRUSTED_PROXIES_ENV}: {text!r} es más amplia que /{widest_prefix}: "
                    "confiaría en cualquier origen y dejaría falsificar la IP del cliente; "
                    "indica la red real del proxy."
                )
            if isinstance(parsed, ipaddress.IPv6Network):
                ipv4_prefix = _equivalent_ipv4_prefix(parsed)
                if ipv4_prefix is not None and ipv4_prefix < _WIDEST_TRUSTED_IPV4_PREFIX:
                    raise ConfigurationError(
                        f"{TRUSTED_PROXIES_ENV}: {text!r} incrusta IPv4 y su equivalente IPv4 "
                        f"(/{ipv4_prefix}) es más amplio que /{_WIDEST_TRUSTED_IPV4_PREFIX}: "
                        "confiaría en cualquier origen y dejaría falsificar la IP del cliente; "
                        "indica la red real del proxy."
                    )
        canonical = str(parsed)
        if canonical not in entries:
            entries.append(canonical)
    return tuple(entries)


@dataclass(frozen=True, slots=True)
class HandshakeSettings:
    """Config del handshake público (`GET /api/v1/server`).

    Deliberadamente **independiente** de `Settings`: el handshake es una
    ruta pública sin sesión y no debe requerir que las credenciales
    de base de datos estén configuradas para poder responder. Acoplar esto
    a `Settings` habría convertido `create_app()` en una función que ya no
    se puede invocar sin argumentos, y Uvicorn la llama exactamente así
    (`factory=True` en `entrypoints/api_entrypoint.py`).

    `server_name` es opcional: `None` cuando no está configurada, nunca
    cadena vacía (quien construye el cuerpo del handshake decide, a partir
    de eso, omitir la clave por completo).
    """

    minimum_client_version: str
    server_name: str | None


def load_handshake_settings() -> HandshakeSettings:
    """Construye `HandshakeSettings`, cargando `.env` antes si hace falta."""
    load_dotenv_into_environ()
    return HandshakeSettings(
        minimum_client_version=_optional(
            MINIMUM_CLIENT_VERSION_ENV, _DEFAULT_MINIMUM_CLIENT_VERSION
        ),
        server_name=os.environ.get(SERVER_NAME_ENV) or None,
    )


@dataclass(frozen=True, slots=True)
class AccessTokenSettings:
    """TTL del access token opaco emitido por `POST /api/v1/auth/login`.

    Independiente de `Settings` por el mismo motivo que `HandshakeSettings`:
    no depende de que las credenciales de base de datos estén configuradas.
    """

    ttl_seconds: int


def load_access_token_settings() -> AccessTokenSettings:
    """Construye `AccessTokenSettings`, cargando `.env` antes si hace falta."""
    load_dotenv_into_environ()
    return AccessTokenSettings(
        ttl_seconds=parse_int_env(
            ACCESS_TOKEN_TTL_SECONDS_ENV,
            _optional(ACCESS_TOKEN_TTL_SECONDS_ENV, str(_DEFAULT_ACCESS_TOKEN_TTL_SECONDS)),
            minimum=1,
        )
    )


@dataclass(frozen=True, slots=True)
class SessionValidationSettings:
    """Config de `require_session`.

    Independiente de `Settings` por el mismo motivo que `HandshakeSettings`:
    no depende de que las credenciales de base de datos estén configuradas.
    """

    last_seen_throttle_seconds: int


def load_session_validation_settings() -> SessionValidationSettings:
    """Construye `SessionValidationSettings`, cargando `.env` antes si hace falta."""
    load_dotenv_into_environ()
    return SessionValidationSettings(
        last_seen_throttle_seconds=parse_int_env(
            SESSION_LAST_SEEN_THROTTLE_SECONDS_ENV,
            _optional(
                SESSION_LAST_SEEN_THROTTLE_SECONDS_ENV,
                str(_DEFAULT_SESSION_LAST_SEEN_THROTTLE_SECONDS),
            ),
            minimum=0,
        )
    )


@dataclass(frozen=True, slots=True)
class RefreshTokenSettings:
    """Config de la rotación de `POST /api/v1/auth/refresh`.

    Independiente de `Settings` por el mismo motivo que `HandshakeSettings`.

    `grace_seconds=0` desactiva la ventana de gracia por completo
    (literal): ningún valor especial aparte de cero tiene ese efecto.
    """

    grace_seconds: int
    remembered_ttl_days: int
    session_ttl_hours: int


def load_refresh_token_settings() -> RefreshTokenSettings:
    """Construye `RefreshTokenSettings`, cargando `.env` antes si hace falta."""
    load_dotenv_into_environ()
    return RefreshTokenSettings(
        grace_seconds=parse_int_env(
            REFRESH_REUSE_GRACE_SECONDS_ENV,
            _optional(
                REFRESH_REUSE_GRACE_SECONDS_ENV, str(_DEFAULT_REFRESH_REUSE_GRACE_SECONDS)
            ),
            minimum=0,
        ),
        remembered_ttl_days=parse_int_env(
            REFRESH_TTL_REMEMBERED_DAYS_ENV,
            _optional(
                REFRESH_TTL_REMEMBERED_DAYS_ENV, str(_DEFAULT_REFRESH_TTL_REMEMBERED_DAYS)
            ),
            minimum=1,
        ),
        session_ttl_hours=parse_int_env(
            REFRESH_TTL_SESSION_HOURS_ENV,
            _optional(REFRESH_TTL_SESSION_HOURS_ENV, str(_DEFAULT_REFRESH_TTL_SESSION_HOURS)),
            minimum=1,
        ),
    )


@dataclass(frozen=True, slots=True)
class SessionLifetimeSettings:
    """Tope absoluto de una sesión con "Remember this device" marcado.

    Independiente de `Settings` por el mismo motivo que `HandshakeSettings`.
    """

    absolute_max_days_remembered: int


def load_session_lifetime_settings() -> SessionLifetimeSettings:
    """Construye `SessionLifetimeSettings`, cargando `.env` antes si hace falta."""
    load_dotenv_into_environ()
    return SessionLifetimeSettings(
        absolute_max_days_remembered=parse_int_env(
            SESSION_ABSOLUTE_MAX_DAYS_ENV,
            _optional(
                SESSION_ABSOLUTE_MAX_DAYS_ENV, str(_DEFAULT_SESSION_ABSOLUTE_MAX_DAYS)
            ),
            minimum=1,
        )
    )


@dataclass(frozen=True, slots=True)
class KeyringSettings:
    """De dónde sale la clave maestra.

    Independiente de `Settings` por el mismo motivo que `HandshakeSettings`:
    cargar la clave no depende de que las credenciales de base de datos estén
    configuradas, y `melora --help` tiene que seguir funcionando sin ellas.

    `secret_key_file` es `None` cuando el operador **no** la configuró, y no la
    ruta por defecto: quien carga el llavero necesita distinguir "el operador
    apuntó aquí y no hay nada" (una errata que no se debe tapar generando otra
    clave en su lugar) de "nadie configuró nada" (el primer arranque normal).
    La ruta por defecto la aplica `default_key_file`.

    `inline_secret_key` lleva `repr=False` por lo mismo que
    `DatabaseRoleCredentials.password`: es la clave maestra en base64, y el
    `repr` de una `dataclass` la imprimiría en cualquier volcado de locals.
    """

    secret_key_file: Path | None
    inline_secret_key: str | None = field(repr=False)
    default_key_file: Path = Path(DEFAULT_SECRET_KEY_FILE)


def load_keyring_settings() -> KeyringSettings:
    """Construye `KeyringSettings`, cargando `.env` antes si hace falta.

    Vacío cuenta como ausente (como en `_optional`): `docker-compose.yml` pasa
    ambas variables como `${VAR:-}`, así que "sin configurar" llega como `""`.
    """
    load_dotenv_into_environ()
    key_file = os.environ.get(SECRET_KEY_FILE_ENV) or None
    return KeyringSettings(
        secret_key_file=Path(key_file) if key_file else None,
        inline_secret_key=os.environ.get(SECRET_KEY_ENV) or None,
    )

# --- Matching ----------------------------------------------------------------
#
# Invariante 5 del contrato de matching: **umbrales y pesos son
# configuración, no constantes.** Los valores por defecto viven en
# `matching/settings.py` y son *hipótesis de partida sin datos* -- se eligieron
# razonando sobre fades, silencios finales y radio edits, no midiendo --, así
# que compilarlos convertiría una hipótesis en una verdad que nadie podría
# revisar sin tocar código. El corpus que los calibraría está aplazado.
#
# Se declaran **aquí** y no en `matching/settings.py` por una razón concreta:
# AT-9 escanea este módulo. Un ajuste declarado en un módulo que AT-9 no mira es
# un ajuste que `docker-compose.yml` puede olvidarse de pasar sin que nada
# avise, que es exactamente como `MELORA_ENVIRONMENT` y
# `MELORA_OWNER_*_FILE` acabaron documentados e inconfigurables.
MATCHING_DURATION_TOLERATED_SECONDS_ENV = f"{_ENV_PREFIX}MATCHING_DURATION_TOLERATED_SECONDS"
MATCHING_BAND_HIGH_MIN_ENV = f"{_ENV_PREFIX}MATCHING_BAND_HIGH_MIN"
MATCHING_BAND_MEDIUM_MIN_ENV = f"{_ENV_PREFIX}MATCHING_BAND_MEDIUM_MIN"
MATCHING_SEARCH_LIMIT_PRIMARY_ENV = f"{_ENV_PREFIX}MATCHING_SEARCH_LIMIT_PRIMARY"
MATCHING_SEARCH_LIMIT_FALLBACK_ENV = (
    f"{_ENV_PREFIX}MATCHING_SEARCH_LIMIT_FALLBACK"
)
MATCHING_SEARCH_LIMIT_ALBUMS_ENV = f"{_ENV_PREFIX}MATCHING_SEARCH_LIMIT_ALBUMS"
MATCHING_KEEP_CANDIDATES_ENV = f"{_ENV_PREFIX}MATCHING_KEEP_CANDIDATES"
# Los dos interruptores de marcha atrás: sin ellos, el día que haya
# corpus no habría con qué comparar.
MATCHING_BASELINE_MODE_ENV = f"{_ENV_PREFIX}MATCHING_BASELINE_MODE"
MATCHING_VERIFY_ALBUM_RESCUE_ENV = f"{_ENV_PREFIX}MATCHING_VERIFY_ALBUM_RESCUE"

#: Los pesos del score, como **un** objeto JSON y no como siete variables.
#:
#: Tienen que ser configuración: calibrarlos cuando llegue el corpus no debe
#: exigir tocar código ni reconstruir la imagen.
#:
#: Siete variables de entorno para siete pesos sería inmanejable y convertiría
#: `docker-compose.yml` en una hoja de cálculo. Un JSON con solo las claves que
#: se quieren mover deja el resto en su valor por defecto.
MATCHING_SCORE_WEIGHTS_ENV = f"{_ENV_PREFIX}MATCHING_SCORE_WEIGHTS"

#: Los umbrales de duración que faltaban: el margen exacto y la excepción por
#: etiqueta de versión compartida.
MATCHING_DURATION_EXACT_SECONDS_ENV = f"{_ENV_PREFIX}MATCHING_DURATION_EXACT_SECONDS"
MATCHING_DURATION_SAME_TAG_SECONDS_ENV = (
    f"{_ENV_PREFIX}MATCHING_DURATION_SAME_TAG_SECONDS"
)
MATCHING_RUNNER_UP_MARGIN_ENV = f"{_ENV_PREFIX}MATCHING_RUNNER_UP_MARGIN"

#: Pesos del mismo componente ordenados de menos evidencia a más. Lo que no
#: puede pasar es que una coincidencia parcial sume como la verificada: es la
#: otra mitad de la comparación que protege `_MATCHING_BAND_FLOOR`.
_WEIGHT_CHAINS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("artista", ("artists_secondary", "artists_primary", "artists_full")),
    ("título", ("title_core_prefix", "title_core_exact")),
    ("álbum", ("album_absent", "album_match")),
    (
        "duración",
        (
            "duration_within_15s",
            "duration_within_10s",
            "duration_within_5s",
            "duration_within_2s",
        ),
    ),
)

#: Suelo del corte de banda Alta. No es un número elegido con datos -- no los
#: hay --, es el reconocimiento de que por debajo de esto la banda deja de
#: significar «estoy seguro» y la invariante 2 se queda sin contenido.
_MATCHING_BAND_FLOOR = 50


def load_matching_settings() -> "MatchingSettings":
    """Lee los ajustes del resolvedor, con los valores de `matching/settings.py`
    como defecto.

    Importación perezosa para no arrastrar el dominio de matching al módulo de
    configuración, que lo carga todo el mundo (incluidos los entrypoints que no
    resuelven nada).
    """
    from melora.matching.settings import (
        BandThresholds,
        DurationThresholds,
        MatchingSettings,
    )

    load_dotenv_into_environ()
    defaults = MatchingSettings()

    tolerated = parse_int_env(
        MATCHING_DURATION_TOLERATED_SECONDS_ENV,
        _optional(
            MATCHING_DURATION_TOLERATED_SECONDS_ENV, str(defaults.duration.tolerated_s)
        ),
        minimum=0,
    )
    # Suelo real, no `minimum=0`. Con el corte de banda Alta en
    # cero, **cualquier** candidato con score 0 sería banda Alta y se asociaría
    # solo: una variable de entorno apagaba la invariante 2. Y la pool de audio
    # es global, así que una asociación automática equivocada no estropea
    # una biblioteca, estropea la de todos.
    high_min = parse_int_env(
        MATCHING_BAND_HIGH_MIN_ENV,
        _optional(MATCHING_BAND_HIGH_MIN_ENV, str(defaults.bands.high_min)),
        minimum=_MATCHING_BAND_FLOOR,
    )
    medium_min = parse_int_env(
        MATCHING_BAND_MEDIUM_MIN_ENV,
        _optional(MATCHING_BAND_MEDIUM_MIN_ENV, str(defaults.bands.medium_min)),
        minimum=1,
    )
    # Estricto, no `>`: con `medium_min == high_min` la banda Media queda vacía
    # y todo lo que no es Alta cae a Baja, que no es lo que nadie quiere
    # configurar a propósito.
    if medium_min >= high_min:
        raise ConfigurationError(
            f"{MATCHING_BAND_MEDIUM_MIN_ENV} ({medium_min}) tiene que ser menor que "
            f"{MATCHING_BAND_HIGH_MIN_ENV} ({high_min}): si no, ningún candidato "
            "puede caer en banda Media."
        )

    # Los dos interruptores apagan garantías, así que **se anuncian**. Un modo
    # que relaja la invariante 2 y no deja rastro en el arranque es
    # indistinguible del modo normal una vez que el proceso corre, y eso es lo
    # que convierte una herramienta de medición en un riesgo silencioso.
    baseline_mode = _flag(MATCHING_BASELINE_MODE_ENV, default=defaults.baseline_mode)
    verify_album_rescue = _flag(
        MATCHING_VERIFY_ALBUM_RESCUE_ENV, default=defaults.verify_album_rescue
    )
    if baseline_mode:
        logging.getLogger(__name__).warning(
            "MODO BASELINE ACTIVO: el resolvedor asocia automáticamente todo lo que "
            "pase los filtros, sin bandas de confianza ni umbral de duración. Existe "
            "para comparar con datos y NO debe usarse en una instancia real: "
            "la pool de audio es compartida y un acierto equivocado afecta a todos "
            "los usuarios."
        )
    if not verify_album_rescue:
        logging.getLogger(__name__).warning(
            "La verificación de la ruta de álbum está DESACTIVADA: se "
            "aceptarán álbumes sin comprobar el artista."
        )

    # La cadena tiene que ser monótona. `exact_s` es el único
    # umbral que decide la degradación «la duración no coincide con exactitud»,
    # y era configurable con `minimum=0` y sin techo: ponerlo por encima de
    # `tolerated_s` la eliminaba **por completo**, y entonces todo lo que pasaba
    # el filtro duro pasaba además sin degradar, es decir en banda Alta y
    # asociado solo.
    #
    # Es el mismo pie de rastrillo que el suelo de la banda Alta. Y `same_version_tag_s` por debajo de
    # `tolerated_s` invertía la excepción de la etiqueta compartida: los candidatos que *comparten*
    # etiqueta sustantiva acababan con un límite más estricto que los que no la comparten.
    exact_s = parse_int_env(
        MATCHING_DURATION_EXACT_SECONDS_ENV,
        _optional(MATCHING_DURATION_EXACT_SECONDS_ENV, str(defaults.duration.exact_s)),
        minimum=0,
    )
    same_version_tag_s = parse_int_env(
        MATCHING_DURATION_SAME_TAG_SECONDS_ENV,
        _optional(
            MATCHING_DURATION_SAME_TAG_SECONDS_ENV,
            str(defaults.duration.same_version_tag_s),
        ),
        minimum=0,
    )
    if not exact_s <= tolerated <= same_version_tag_s:
        raise ConfigurationError(
            "los umbrales de duración tienen que ir de menor a mayor: "
            f"{MATCHING_DURATION_EXACT_SECONDS_ENV}={exact_s} <= "
            f"{MATCHING_DURATION_TOLERATED_SECONDS_ENV}={tolerated} <= "
            f"{MATCHING_DURATION_SAME_TAG_SECONDS_ENV}={same_version_tag_s}."
        )

    return MatchingSettings(
        duration=DurationThresholds(
            exact_s=exact_s,
            tolerated_s=tolerated,
            same_version_tag_s=same_version_tag_s,
        ),
        weights=_score_weights(defaults.weights),
        # `minimum=1`, no 0: con el margen en cero, un punto de
        # ventaja cuenta como «gana con claridad» y la guarda del empate entre
        # un estudio y un directo deja de preguntar.
        runner_up_margin=parse_int_env(
            MATCHING_RUNNER_UP_MARGIN_ENV,
            _optional(MATCHING_RUNNER_UP_MARGIN_ENV, str(defaults.runner_up_margin)),
            minimum=1,
        ),
        bands=BandThresholds(high_min=high_min, medium_min=medium_min),
        keep_candidates=parse_int_env(
            MATCHING_KEEP_CANDIDATES_ENV,
            _optional(MATCHING_KEEP_CANDIDATES_ENV, str(defaults.keep_candidates)),
            minimum=1,
        ),
        # Invariante 5: los límites de búsqueda también se ajustan sin tocar
        # código. `minimum=1` porque un cero no es «sin límite», es «no busques»,
        # y eso apagaría la etapa en silencio -- el mismo tipo de interruptor
        # que el suelo de la banda Alta.
        search_limit_primary=parse_int_env(
            MATCHING_SEARCH_LIMIT_PRIMARY_ENV,
            _optional(
                MATCHING_SEARCH_LIMIT_PRIMARY_ENV,
                str(defaults.search_limit_primary),
            ),
            minimum=1,
        ),
        search_limit_fallback=parse_int_env(
            MATCHING_SEARCH_LIMIT_FALLBACK_ENV,
            _optional(
                MATCHING_SEARCH_LIMIT_FALLBACK_ENV,
                str(defaults.search_limit_fallback),
            ),
            minimum=1,
        ),
        search_limit_albums=parse_int_env(
            MATCHING_SEARCH_LIMIT_ALBUMS_ENV,
            _optional(
                MATCHING_SEARCH_LIMIT_ALBUMS_ENV,
                str(defaults.search_limit_albums),
            ),
            minimum=1,
        ),
        baseline_mode=baseline_mode,
        verify_album_rescue=verify_album_rescue,
    )


# --- Acquisition ---------------------------------
#
# **La cuota no tiene valor por defecto en código.** El ADR es explícito: "no hay ningún
# valor rígido en código", y que no haya cuota es una decisión distinta de que
# haya una cuota inventada por quien escribe el servicio. Ausente == sin cuota.
# `preferred_source_format` sí tiene valor por defecto (`aac`).
MAX_ACTIVE_REQUESTS_PER_USER_ENV = f"{_ENV_PREFIX}MAX_ACTIVE_REQUESTS_PER_USER"
PREFERRED_SOURCE_FORMAT_ENV = f"{_ENV_PREFIX}ACQUISITION_PREFERRED_SOURCE_FORMAT"


def parse_preferred_source_format(raw: str) -> "PreferredSourceFormat":
    """`auto | opus | aac` -> `PreferredSourceFormat`; cualquier otra cosa es
    `ConfigurationError`.

    A diferencia de `parse_environment`, un valor desconocido **sí** lanza: un
    `aac` mal escrito que cayera en silencio a otro formato dejaría la pool
    mixta sin que nadie lo notara. La comparación no distingue mayúsculas porque es un ajuste de
    operador, no una guarda de seguridad.
    """
    from melora.acquisition.settings import PreferredSourceFormat

    try:
        return PreferredSourceFormat(raw.strip().lower())
    except ValueError as exc:
        valid_values = ", ".join(member.value for member in PreferredSourceFormat)
        raise ConfigurationError(
            f"{PREFERRED_SOURCE_FORMAT_ENV} no es un formato válido "
            f"(llegaron {len(raw)} caracteres; valores admitidos: {valid_values})."
        ) from exc


def load_acquisition_settings() -> "AcquisitionSettings":
    """Lee la cuota de solicitudes activas por usuario (`None` si no se fijó)
    y el formato de origen preferido (`aac` si no se fijó).

    Importación perezosa, mismo motivo que `load_matching_settings`: no todo
    proceso que carga este módulo necesita arrastrar el dominio de Acquisition.
    """
    from melora.acquisition.settings import AcquisitionSettings, PreferredSourceFormat

    load_dotenv_into_environ()
    preferred_source_format = parse_preferred_source_format(
        _optional(PREFERRED_SOURCE_FORMAT_ENV, PreferredSourceFormat.AAC.value)
    )
    raw = os.environ.get(MAX_ACTIVE_REQUESTS_PER_USER_ENV)
    if not raw:
        return AcquisitionSettings(
            max_active_requests_per_user=None,
            preferred_source_format=preferred_source_format,
        )
    return AcquisitionSettings(
        max_active_requests_per_user=parse_int_env(
            MAX_ACTIVE_REQUESTS_PER_USER_ENV, raw, minimum=1
        ),
        preferred_source_format=preferred_source_format,
    )


# --- Bucle del worker de adquisición ---------------------
#
# A diferencia de la cuota de arriba, el ADR sí da valores de arranque
# concretos para todos éstos, así que cada uno tiene un valor por defecto en
# `WorkerSettings` -- lo que queda abierto a nivel de operador es poder
# *cambiarlos*, no inventarlos (ver el docstring de `WorkerBackoffSettings`).
WORKER_LEASE_TTL_SECONDS_ENV = f"{_ENV_PREFIX}WORKER_LEASE_TTL_SECONDS"
WORKER_LEASE_HEARTBEAT_INTERVAL_SECONDS_ENV = (
    f"{_ENV_PREFIX}WORKER_LEASE_HEARTBEAT_INTERVAL_SECONDS"
)
WORKER_JOB_POLL_INTERVAL_SECONDS_ENV = f"{_ENV_PREFIX}WORKER_JOB_POLL_INTERVAL_SECONDS"
WORKER_MAX_ATTEMPTS_ENV = f"{_ENV_PREFIX}WORKER_MAX_ATTEMPTS"
WORKER_MAX_LEASE_RECOVERIES_ENV = f"{_ENV_PREFIX}WORKER_MAX_LEASE_RECOVERIES"
WORKER_PROGRESS_MIN_INTERVAL_SECONDS_ENV = (
    f"{_ENV_PREFIX}WORKER_PROGRESS_MIN_INTERVAL_SECONDS"
)
WORKER_PROGRESS_MIN_PERCENT_STEP_ENV = f"{_ENV_PREFIX}WORKER_PROGRESS_MIN_PERCENT_STEP"
WORKER_BACKOFF_BASE_SECONDS_ENV = f"{_ENV_PREFIX}WORKER_BACKOFF_BASE_SECONDS"
WORKER_BACKOFF_CAP_SECONDS_ENV = f"{_ENV_PREFIX}WORKER_BACKOFF_CAP_SECONDS"
WORKER_BACKOFF_JITTER_FRACTION_ENV = f"{_ENV_PREFIX}WORKER_BACKOFF_JITTER_FRACTION"
WORKER_ACQUIRE_TIMEOUT_SECONDS_ENV = f"{_ENV_PREFIX}WORKER_ACQUIRE_TIMEOUT_SECONDS"
WORKER_SLOTS_ENV = f"{_ENV_PREFIX}WORKER_SLOTS"


def load_worker_settings() -> "WorkerSettings":
    """Lee el bucle del worker de adquisición: lease, heartbeat, reintentos,
    backoff y el acotado de progreso.

    Importación perezosa, mismo motivo que `load_acquisition_settings`: no
    todo proceso que carga este módulo necesita arrastrar el dominio de
    Acquisition.
    """
    from melora.acquisition.settings import WorkerBackoffSettings, WorkerSettings

    load_dotenv_into_environ()

    defaults = WorkerSettings()
    backoff_defaults = defaults.backoff

    return WorkerSettings(
        lease_ttl_seconds=parse_float_env(
            WORKER_LEASE_TTL_SECONDS_ENV,
            _optional(WORKER_LEASE_TTL_SECONDS_ENV, str(defaults.lease_ttl_seconds)),
            minimum=1,
        ),
        heartbeat_interval_seconds=parse_float_env(
            WORKER_LEASE_HEARTBEAT_INTERVAL_SECONDS_ENV,
            _optional(
                WORKER_LEASE_HEARTBEAT_INTERVAL_SECONDS_ENV,
                str(defaults.heartbeat_interval_seconds),
            ),
            minimum=1,
        ),
        job_poll_interval_seconds=parse_float_env(
            WORKER_JOB_POLL_INTERVAL_SECONDS_ENV,
            _optional(
                WORKER_JOB_POLL_INTERVAL_SECONDS_ENV,
                str(defaults.job_poll_interval_seconds),
            ),
            minimum=0,
        ),
        worker_slots=parse_int_env(
            WORKER_SLOTS_ENV,
            _optional(WORKER_SLOTS_ENV, str(defaults.worker_slots)),
            minimum=1,
        ),
        max_attempts=parse_int_env(
            WORKER_MAX_ATTEMPTS_ENV,
            _optional(WORKER_MAX_ATTEMPTS_ENV, str(defaults.max_attempts)),
            minimum=1,
        ),
        max_lease_recoveries=parse_int_env(
            WORKER_MAX_LEASE_RECOVERIES_ENV,
            _optional(
                WORKER_MAX_LEASE_RECOVERIES_ENV, str(defaults.max_lease_recoveries)
            ),
            minimum=0,
        ),
        progress_min_interval_seconds=parse_float_env(
            WORKER_PROGRESS_MIN_INTERVAL_SECONDS_ENV,
            _optional(
                WORKER_PROGRESS_MIN_INTERVAL_SECONDS_ENV,
                str(defaults.progress_min_interval_seconds),
            ),
            minimum=0,
        ),
        progress_min_percent_step=parse_float_env(
            WORKER_PROGRESS_MIN_PERCENT_STEP_ENV,
            _optional(
                WORKER_PROGRESS_MIN_PERCENT_STEP_ENV,
                str(defaults.progress_min_percent_step),
            ),
            minimum=0,
        ),
        acquire_timeout_seconds=parse_float_env(
            WORKER_ACQUIRE_TIMEOUT_SECONDS_ENV,
            _optional(
                WORKER_ACQUIRE_TIMEOUT_SECONDS_ENV,
                str(defaults.acquire_timeout_seconds),
            ),
            minimum=1,
        ),
        backoff=WorkerBackoffSettings(
            base_seconds=parse_float_env(
                WORKER_BACKOFF_BASE_SECONDS_ENV,
                _optional(
                    WORKER_BACKOFF_BASE_SECONDS_ENV, str(backoff_defaults.base_seconds)
                ),
                minimum=0,
            ),
            cap_seconds=parse_float_env(
                WORKER_BACKOFF_CAP_SECONDS_ENV,
                _optional(
                    WORKER_BACKOFF_CAP_SECONDS_ENV, str(backoff_defaults.cap_seconds)
                ),
                minimum=0,
            ),
            jitter_fraction=parse_float_env(
                WORKER_BACKOFF_JITTER_FRACTION_ENV,
                _optional(
                    WORKER_BACKOFF_JITTER_FRACTION_ENV,
                    str(backoff_defaults.jitter_fraction),
                ),
                minimum=0,
            ),
        ),
    )


def _score_weights(defaults: "ScoreWeights") -> "ScoreWeights":
    """Los pesos del score, con los que diga el entorno encima de los de código.

    Un JSON parcial: `{"artists_full": 30}` mueve ese peso y deja los demás. Se
    valida que cada clave exista, porque una errata en un nombre de peso es
    silenciosa de la peor manera -- el resolvedor seguiría puntuando con el valor
    por defecto y quien lo configuró creería estar midiendo otra cosa.
    """
    import dataclasses
    import json

    raw = _optional(MATCHING_SCORE_WEIGHTS_ENV, "")
    if not raw:
        return defaults

    try:
        overrides = json.loads(raw)
    except ValueError as exc:
        raise ConfigurationError(
            f"{MATCHING_SCORE_WEIGHTS_ENV} no es JSON válido: {type(exc).__name__}."
        ) from None
    if not isinstance(overrides, dict):
        raise ConfigurationError(
            f"{MATCHING_SCORE_WEIGHTS_ENV} tiene que ser un objeto JSON "
            f"(llegó {type(overrides).__name__})."
        )

    known = {field.name for field in dataclasses.fields(defaults)}
    unknown = sorted(set(overrides) - known)
    if unknown:
        raise ConfigurationError(
            f"{MATCHING_SCORE_WEIGHTS_ENV} nombra {len(unknown)} peso(s) que no existen. "
            f"Los válidos son: {sorted(known)}."
        )
    for name, value in overrides.items():
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigurationError(
                f"{MATCHING_SCORE_WEIGHTS_ENV}: el peso {name!r} tiene que ser un "
                f"entero (llegó {type(value).__name__})."
            )

    weights = dataclasses.replace(defaults, **overrides)
    _refuse_weights_that_outrun_the_band_floor(weights)
    _announce_adjusted_weights(overrides)
    return weights


def _refuse_weights_that_outrun_the_band_floor(weights: "ScoreWeights") -> None:
    """Que la evidencia parcial no pueda puntuar como la verificada.

    El suelo de `MATCHING_BAND_HIGH_MIN` protege un lado de la
    comparación `total >= high_min`. Los pesos son **el otro lado**, así que
    inflar uno tiene el mismo efecto que bajar el corte, y el suelo no lo veía.

    Lo barato era `artists_secondary`: con 20 -- que no es un valor hostil, el
    defecto es 10 y `artists_primary` es 18 -- un candidato acreditado **solo al
    artista invitado, no al principal** pasaba de 75/Media a 85/Alta y se
    asociaba solo a la pool compartida. Una calibración plausible cruzaba el
    umbral en silencio.

    No se acota cada peso, que sería calibrar desde aquí: se acota **el orden**.
    Una coincidencia parcial tiene que valer menos que la completa del mismo
    componente, y las penalizaciones tienen que penalizar.
    """
    if weights.version_tags_conflict >= 0:
        raise ConfigurationError(
            f"{MATCHING_SCORE_WEIGHTS_ENV}: `version_tags_conflict` "
            f"({weights.version_tags_conflict}) tiene que ser negativo. Es la "
            "penalización por desacuerdo de versión; en positivo premia que un "
            "directo no sea el estudio que se pidió."
        )
    if weights.explicitness_conflict > 0:
        raise ConfigurationError(
            f"{MATCHING_SCORE_WEIGHTS_ENV}: `explicitness_conflict` "
            f"({weights.explicitness_conflict}) no puede ser positivo: es una "
            "penalización."
        )
    for componente, nombres in _WEIGHT_CHAINS:
        for menor, mayor in zip(nombres, nombres[1:]):
            if getattr(weights, menor) >= getattr(weights, mayor):
                raise ConfigurationError(
                    f"{MATCHING_SCORE_WEIGHTS_ENV}: `{menor}` "
                    f"({getattr(weights, menor)}) tiene que valer menos que "
                    f"`{mayor}` ({getattr(weights, mayor)}). Son el mismo "
                    f"componente ({componente}) con menos evidencia: si puntúan "
                    "igual, una coincidencia parcial asciende a banda Alta como "
                    "si estuviera verificada, y la pool de audio es compartida."
                )


def _announce_adjusted_weights(overrides: dict[str, int]) -> None:
    """Dejar rastro de que el score no es el de código.

    Mismo motivo que los avisos de `baseline_mode`: una instancia que puntúa
    distinto y no lo dice al arrancar es indistinguible de una normal una vez
    que el proceso corre, y ahí es donde una calibración olvidada deja de ser un
    experimento y pasa a ser un sesgo permanente.
    """
    logging.getLogger(__name__).warning(
        "PESOS DEL SCORE AJUSTADOS por %s: %s. El score, y por tanto las bandas "
        "de confianza, no son los de código.",
        MATCHING_SCORE_WEIGHTS_ENV,
        ", ".join(f"{name}={value}" for name, value in sorted(overrides.items())),
    )


def _flag(name: str, *, default: bool) -> bool:
    """Un booleano de entorno, con el vacío contando como ausente.

    Lo mismo que `_optional`: `docker-compose.yml` pasa las variables como
    `${VAR:-}`, así que "sin configurar" llega como `""`. Tratarlo como un valor
    presente dejaría la API en bucle de reinicio.
    """
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationError(
        f"{name} debe ser true o false (llegaron {len(raw)} caracteres)."
    )


# --- Búsqueda externa --------------------------------------------------------
EXTERNAL_SEARCH_RATE_LIMIT_PER_MINUTE_ENV = f"{_ENV_PREFIX}EXTERNAL_SEARCH_RATE_LIMIT_PER_MINUTE"
EXTERNAL_SEARCH_RESULTS_PER_TYPE_ENV = f"{_ENV_PREFIX}EXTERNAL_SEARCH_RESULTS_PER_TYPE"


def load_external_search_settings() -> "ExternalSearchSettings":
    """Lee el límite por usuario y el tope de filas por tipo de la búsqueda externa.

    Importación perezosa, mismo motivo que `load_matching_settings`.
    """
    from melora.interfaces.http.external_search import ExternalSearchSettings

    load_dotenv_into_environ()
    defaults = ExternalSearchSettings()
    return ExternalSearchSettings(
        rate_limit_per_minute=parse_int_env(
            EXTERNAL_SEARCH_RATE_LIMIT_PER_MINUTE_ENV,
            _optional(
                EXTERNAL_SEARCH_RATE_LIMIT_PER_MINUTE_ENV, str(defaults.rate_limit_per_minute)
            ),
            minimum=1,
        ),
        results_per_type=parse_int_env(
            EXTERNAL_SEARCH_RESULTS_PER_TYPE_ENV,
            _optional(EXTERNAL_SEARCH_RESULTS_PER_TYPE_ENV, str(defaults.results_per_type)),
            minimum=1,
        ),
    )


# --- Drenador de lotes en el proceso api -------------------------------------
BULK_DRAIN_ENABLED_ENV = f"{_ENV_PREFIX}BULK_DRAIN_ENABLED"
BULK_DRAIN_INTERVAL_SECONDS_ENV = f"{_ENV_PREFIX}BULK_DRAIN_INTERVAL_SECONDS"
BULK_DRAIN_BATCH_ENV = f"{_ENV_PREFIX}BULK_DRAIN_BATCH"
BULK_DRAIN_PROVIDER_MIN_INTERVAL_SECONDS_ENV = (
    f"{_ENV_PREFIX}BULK_DRAIN_PROVIDER_MIN_INTERVAL_SECONDS"
)
BULK_DRAIN_PROVIDER_CALL_TIMEOUT_SECONDS_ENV = (
    f"{_ENV_PREFIX}BULK_DRAIN_PROVIDER_CALL_TIMEOUT_SECONDS"
)
BULK_DRAIN_PURGE_AFTER_DAYS_ENV = f"{_ENV_PREFIX}BULK_DRAIN_PURGE_AFTER_DAYS"


def load_bulk_drain_settings() -> "BulkDrainSettings":
    """Ajustes del drenador; vacío o ausente = el defecto de `BulkDrainSettings`.

    Importación perezosa, mismo motivo que `load_acquisition_settings`.
    """
    from melora.acquisition.bulk_drainer import BulkDrainSettings
    from melora.library.playlist_import_runner import PlaylistImportRunnerSettings

    load_dotenv_into_environ()
    defaults = BulkDrainSettings()

    def number(name: str, default: float, minimum: int) -> int:
        return parse_int_env(name, _optional(name, str(int(default))), minimum=minimum)

    return BulkDrainSettings(
        enabled=_flag(BULK_DRAIN_ENABLED_ENV, default=defaults.enabled),
        interval_seconds=number(
            BULK_DRAIN_INTERVAL_SECONDS_ENV, defaults.interval_seconds, minimum=1
        ),
        batch=number(BULK_DRAIN_BATCH_ENV, defaults.batch, minimum=1),
        provider_min_interval_seconds=number(
            BULK_DRAIN_PROVIDER_MIN_INTERVAL_SECONDS_ENV,
            defaults.provider_min_interval_seconds,
            minimum=0,
        ),
        provider_call_timeout_seconds=number(
            BULK_DRAIN_PROVIDER_CALL_TIMEOUT_SECONDS_ENV,
            defaults.provider_call_timeout_seconds,
            minimum=1,
        ),
        purge_after_days=number(
            BULK_DRAIN_PURGE_AFTER_DAYS_ENV, defaults.purge_after_days, minimum=1
        ),
    )


# --- Presupuesto de disco de las carátulas -----------------------------------------
ARTWORK_STORAGE_BUDGET_BYTES_ENV = f"{_ENV_PREFIX}ARTWORK_STORAGE_BUDGET_BYTES"
ARTWORK_MIN_FREE_BYTES_ENV = f"{_ENV_PREFIX}ARTWORK_MIN_FREE_BYTES"
_GIBIBYTE = 1024**3
ARTWORK_ROOT_ENV = f"{_ENV_PREFIX}ARTWORK_ROOT"
DEFAULT_ARTWORK_ROOT = "/data/artwork"
_INSTANCE_ROOT = Path("/data/instance")
_APPLICATION_ROOT = Path("/app")


def security_journal_directory() -> Path:
    """Directorio del diario de seguridad: el volumen de instancia (`api` lo monta en escritura).

    Sin variable de entorno a proposito: la ubicacion es parte del contrato del volumen, y una ruta
    configurable permitiria apuntar el diario fuera del volumen que el backup y el arranque vigilan.
    El nombre del fichero lo pone `platform/security_journal/writer.py`.
    """
    return _INSTANCE_ROOT


def backup_volume_directory() -> Path:
    """Directorio del volumen de copias (`/backups`): la raiz de `<raiz>/<instance_id>/<copia>`.

    Sin variable de entorno a proposito, igual que `security_journal_directory()`: una
    ruta configurable permitiria poner las copias dentro del arbol respaldado. Es lo que resuelve el
    defecto del campo `Settings.backup_dir`, de modo que redirigir esta funcion cubre `load_settings()`,
    `create_app()` y `Settings(...)` a mano sin tocar internos del dataclass. Quien pase `backup_dir=`
    explicito sigue mandando.
    """
    return Path(BACKUP_DIR)


def security_journal_checkpoint_directory() -> Path:
    """Directorio del checkpoint del diario: el volumen `keyring`, junto a la clave maestra.

    Es el directorio de la ruta por defecto de la clave (`/keyring`), no el de `MELORA_SECRET_KEY_FILE`:
    el checkpoint debe vivir en el volumen que el operador respalda aparte de la base y del diario.
    El nombre del fichero lo pone `platform/security_journal/checkpoint.py`.
    """
    return Path(DEFAULT_SECRET_KEY_FILE).parent


def load_artwork_root() -> Path:
    """Raíz de los ficheros de carátulas: un volumen propio, fuera de `/data/media`.

    Anidar un volumen bajo `/data/media`, que `api` monta en solo lectura, falla
    en Docker (`mkdirat ...: read-only file system`), así que no puede colgar de ahí.
    """
    load_dotenv_into_environ()
    raw = _optional(ARTWORK_ROOT_ENV, DEFAULT_ARTWORK_ROOT)
    if not (PurePosixPath(raw).is_absolute() or Path(raw).is_absolute()):
        raise ConfigurationError(
            f"{ARTWORK_ROOT_ENV} debe ser una ruta absoluta: una relativa acabaría "
            "dentro del directorio de la aplicación."
        )
    root = Path(raw).resolve()
    for reserved in _artwork_reserved_roots():
        resolved = reserved.resolve()
        if root == resolved or root.is_relative_to(resolved) or resolved.is_relative_to(root):
            raise ConfigurationError(
                f"{ARTWORK_ROOT_ENV} no puede solaparse con {reserved.as_posix()}: "
                "las carátulas tienen su propio volumen, separado de los medios, "
                "el diario de la instancia, el llavero, la aplicación y las herramientas."
            )
    # Se devuelve la ruta resuelta: la que se usa es la que se ha validado.
    return root


def _artwork_reserved_roots() -> tuple[Path, ...]:
    """Raíces que las carátulas no pueden pisar ni contener.

    Importación perezosa: `platform` no depende de `media` ni de `acquisition` al cargar.
    Solo se lee la ruta del fichero de clave, nunca su contenido.
    """
    from melora.acquisition.ytdlp_toolchain import TOOLCHAIN_ROOT
    from melora.media.servable_audio import DEFAULT_MEDIA_ROOT

    keyring_roots = {Path(DEFAULT_SECRET_KEY_FILE).parent}
    configured_key_file = load_keyring_settings().secret_key_file
    if configured_key_file is not None:
        keyring_roots.add(configured_key_file.parent)

    return (
        DEFAULT_MEDIA_ROOT,
        _INSTANCE_ROOT,
        *sorted(keyring_roots),
        _APPLICATION_ROOT,
        TOOLCHAIN_ROOT.parent,
    )


def load_artwork_storage_limits() -> "ArtworkStorageLimits":
    """`artwork_storage_budget` y `artwork_min_free_bytes`.

    El presupuesto no tiene cifra fija: el defecto (10 GiB) es sólo un valor
    inicial que el administrador sustituye. El espacio libre mínimo es 1 GiB.
    Importación perezosa, mismo motivo que `load_bulk_drain_settings`.
    """
    from melora.media.artwork_ingest import ArtworkStorageLimits

    load_dotenv_into_environ()
    return ArtworkStorageLimits(
        storage_budget_bytes=parse_int_env(
            ARTWORK_STORAGE_BUDGET_BYTES_ENV,
            _optional(ARTWORK_STORAGE_BUDGET_BYTES_ENV, str(10 * _GIBIBYTE)),
            minimum=1,
        ),
        min_free_bytes=parse_int_env(
            ARTWORK_MIN_FREE_BYTES_ENV,
            _optional(ARTWORK_MIN_FREE_BYTES_ENV, str(_GIBIBYTE)),
            minimum=0,
        ),
    )


ARTWORK_DEV_FETCH_DELAY_MS_ENV = f"{_ENV_PREFIX}ARTWORK_DEV_FETCH_DELAY_MS"
# Con el retraso la fila sigue reclamada mientras se descarga la portada: retraso + plazo de
# descarga debe caber en el lease o otro worker la reclamaría. Tope derivado de
# las constantes reales para que la relación no se desincronice.
_ARTWORK_DEV_FETCH_DELAY_MARGIN_SECONDS = 5


def artwork_dev_fetch_delay_max_ms() -> int:
    # Import diferido: config se carga en todo el proceso y `media` arrastra httpx y Pillow.
    from melora.media.artwork_ingest import LEASE_SECONDS
    from melora.media.image_fetch import COVER_DEADLINE_SECONDS

    seconds = LEASE_SECONDS - COVER_DEADLINE_SECONDS - _ARTWORK_DEV_FETCH_DELAY_MARGIN_SECONDS
    return int(seconds * 1000)


def load_artwork_dev_fetch_delay_seconds(*, is_development: bool) -> float:
    """Retraso artificial antes de descargar cada carátula.

    Sólo se honra en desarrollo. En producción se ignora con un aviso: no es un ajuste
    normal, para que no haya forma de volver lento el servidor desde la configuración.
    """
    load_dotenv_into_environ()
    delay_ms = parse_int_env(
        ARTWORK_DEV_FETCH_DELAY_MS_ENV,
        _optional(ARTWORK_DEV_FETCH_DELAY_MS_ENV, "0"),
        minimum=0,
    )
    if delay_ms == 0:
        return 0.0
    if not is_development:
        _logger.warning("%s se ignora fuera de desarrollo", ARTWORK_DEV_FETCH_DELAY_MS_ENV)
        return 0.0
    max_ms = artwork_dev_fetch_delay_max_ms()
    if delay_ms > max_ms:
        _logger.warning(
            "%s=%d supera el tope de %d ms (lease - plazo de portada - margen); se recorta",
            ARTWORK_DEV_FETCH_DELAY_MS_ENV,
            delay_ms,
            max_ms,
        )
    return min(delay_ms, max_ms) / 1000


# --- Escucha de avisos en tiempo real en el proceso api ------------------------
REALTIME_ENABLED_ENV = f"{_ENV_PREFIX}REALTIME_ENABLED"


def load_realtime_enabled() -> bool:
    """Si la API mantiene la escucha `LISTEN` de avisos; activada por defecto."""
    return _flag(REALTIME_ENABLED_ENV, default=True)


# --- Defensa LISTEN de la restauracion en el proceso api --
RESTORE_WATCH_ENABLED_ENV = f"{_ENV_PREFIX}RESTORE_WATCH_ENABLED"


def load_restore_watch_enabled() -> bool:
    """Si `api` escucha `restore_reconciliation_state` para fallar cerrado; activada por defecto.

    Interruptor propio y no el de tiempo real: apagar los avisos de la interfaz no debe apagar
    una defensa de seguridad, ni al reves.
    """
    return _flag(RESTORE_WATCH_ENABLED_ENV, default=True)


# --- Tope diario de Downloads sobre resultados externos ----------------------------
SEARCH_RESULT_DAILY_CAP_ENV = f"{_ENV_PREFIX}SEARCH_RESULT_DAILY_CAP"


def load_search_result_daily_cap() -> int:
    """Downloads aceptados por usuario y 24 h sobre resultados externos.

    Defecto 100 y mínimo 1: no hay «sin tope» por omisión.
    """
    from melora.audit.search_result_audit import DEFAULT_SEARCH_RESULT_DAILY_CAP

    load_dotenv_into_environ()
    return parse_int_env(
        SEARCH_RESULT_DAILY_CAP_ENV,
        _optional(SEARCH_RESULT_DAILY_CAP_ENV, str(DEFAULT_SEARCH_RESULT_DAILY_CAP)),
        minimum=1,
    )


# --- Tope diario de albumes importados al guardar ---------------------
ALBUM_IMPORT_DAILY_CAP_ENV = f"{_ENV_PREFIX}ALBUM_IMPORT_DAILY_CAP"


def load_album_import_daily_cap() -> int:
    """Albumes que un usuario puede crear en el catalogo por 24 h al guardar uno externo.

    Defecto 20 y minimo 1: no hay «sin tope» por omision.
    """
    from melora.library.external_album_save import DEFAULT_ALBUM_IMPORT_DAILY_CAP

    load_dotenv_into_environ()
    return parse_int_env(
        ALBUM_IMPORT_DAILY_CAP_ENV,
        _optional(ALBUM_IMPORT_DAILY_CAP_ENV, str(DEFAULT_ALBUM_IMPORT_DAILY_CAP)),
        minimum=1,
    )


# --- Tope diario de radios nuevas ---------------------------------------------
RADIO_ON_DEMAND_DAILY_MAX_ENV = f"{_ENV_PREFIX}RADIO_ON_DEMAND_DAILY_MAX"


def load_radio_on_demand_daily_max() -> int:
    """Radios `on_demand` nuevas por usuario y 24 h. Defecto 20 y mínimo 1."""
    from melora.personalization.radio_request import DEFAULT_RADIO_ON_DEMAND_DAILY_MAX

    load_dotenv_into_environ()
    return parse_int_env(
        RADIO_ON_DEMAND_DAILY_MAX_ENV,
        _optional(RADIO_ON_DEMAND_DAILY_MAX_ENV, str(DEFAULT_RADIO_ON_DEMAND_DAILY_MAX)),
        minimum=1,
    )


# --- Refresco de la copia de un album ------------------------------------------
ALBUM_REFRESH_MAX_AGE_DAYS_ENV = f"{_ENV_PREFIX}ALBUM_REFRESH_MAX_AGE_DAYS"
ALBUM_REFRESH_HOURLY_BUDGET_ENV = f"{_ENV_PREFIX}ALBUM_REFRESH_HOURLY_BUDGET"


def load_album_refresh_max_age_days() -> int:
    """Dias desde la ultima lectura tras los que una copia pide refresco. Defecto 30, minimo 1."""
    from melora.interfaces.http.album_refresh import DEFAULT_MAX_AGE

    load_dotenv_into_environ()
    return parse_int_env(
        ALBUM_REFRESH_MAX_AGE_DAYS_ENV,
        _optional(ALBUM_REFRESH_MAX_AGE_DAYS_ENV, str(DEFAULT_MAX_AGE.days)),
        minimum=1,
    )


def load_album_refresh_hourly_budget() -> int:
    """Lecturas del proveedor por hora para refrescar copias. Defecto 30; 0 apaga el refresco."""
    from melora.interfaces.http.album_refresh import DEFAULT_MAX_ATTEMPTS_PER_HOUR

    load_dotenv_into_environ()
    return parse_int_env(
        ALBUM_REFRESH_HOURLY_BUDGET_ENV,
        _optional(ALBUM_REFRESH_HOURLY_BUDGET_ENV, str(DEFAULT_MAX_ATTEMPTS_PER_HOUR)),
        minimum=0,
    )


# --- Tope del cuerpo de las peticiones ----------------------------------------
MAX_REQUEST_BODY_BYTES_ENV = f"{_ENV_PREFIX}MAX_REQUEST_BODY_BYTES"


def load_max_request_body_bytes() -> int:
    """Tope en bytes del cuerpo de cualquier petición; por encima, `413`.

    El defecto (64 KiB) deja mucho margen a la mayor petición real, un
    `POST /api/v1/media/tickets` de 50 referencias (unos 7 KB).
    """
    from melora.interfaces.http.request_body_limit import DEFAULT_MAX_REQUEST_BODY_BYTES

    load_dotenv_into_environ()
    return parse_int_env(
        MAX_REQUEST_BODY_BYTES_ENV,
        _optional(MAX_REQUEST_BODY_BYTES_ENV, str(DEFAULT_MAX_REQUEST_BODY_BYTES)),
        minimum=1,
    )


# --- Ingesta de escuchas ------------------------------------------------------
LISTEN_FUTURE_MARGIN_SECONDS_ENV = f"{_ENV_PREFIX}LISTEN_FUTURE_MARGIN_SECONDS"
LISTEN_MAX_AGE_DAYS_ENV = f"{_ENV_PREFIX}LISTEN_MAX_AGE_DAYS"
LISTEN_RATE_LIMIT_PER_MINUTE_ENV = f"{_ENV_PREFIX}LISTEN_RATE_LIMIT_PER_MINUTE"

_LISTEN_FUTURE_MARGIN_SECONDS_BOUNDS = (0, 3600)
# El mínimo de 14 días es `scrobble_enqueue_window_days`: por debajo,
# la regla 2 de ese ADR dejaría de valer.
_LISTEN_MAX_AGE_DAYS_BOUNDS = (14, 365)
_LISTEN_RATE_LIMIT_PER_MINUTE_BOUNDS = (1, 600)


def _bounded_int_env(name: str, default: int, bounds: tuple[int, int]) -> int:
    minimum, maximum = bounds
    value = parse_int_env(name, _optional(name, str(default)), minimum=minimum)
    if value > maximum:
        raise ConfigurationError(f"{name}={value} supera el máximo permitido ({maximum}).")
    return value


def load_listen_window() -> ListenWindow:
    """Márgenes de hora de una escucha: 5 min hacia el futuro y 30 días atrás."""
    from datetime import timedelta

    from melora.playback.rules import ListenWindow

    load_dotenv_into_environ()
    window = ListenWindow()
    return ListenWindow(
        future_margin=timedelta(
            seconds=_bounded_int_env(
                LISTEN_FUTURE_MARGIN_SECONDS_ENV,
                int(window.future_margin.total_seconds()),
                _LISTEN_FUTURE_MARGIN_SECONDS_BOUNDS,
            )
        ),
        max_age=timedelta(
            days=_bounded_int_env(
                LISTEN_MAX_AGE_DAYS_ENV, window.max_age.days, _LISTEN_MAX_AGE_DAYS_BOUNDS
            )
        ),
    )


def load_listen_rate_limit_per_minute() -> int:
    """Peticiones por minuto y usuario a `POST /me/listens` (defecto 30)."""
    load_dotenv_into_environ()
    return _bounded_int_env(
        LISTEN_RATE_LIMIT_PER_MINUTE_ENV, 30, _LISTEN_RATE_LIMIT_PER_MINUTE_BOUNDS
    )


# --- Biblioteca ----------------------------------------------------------------
LIBRARY_WRITE_RATE_LIMIT_PER_MINUTE_ENV = f"{_ENV_PREFIX}LIBRARY_WRITE_RATE_LIMIT_PER_MINUTE"


def load_library_write_rate_limit_per_minute() -> int:
    """Escrituras por minuto y usuario a `/me/library…` (defecto 120, cubo propio)."""
    load_dotenv_into_environ()
    return _bounded_int_env(LIBRARY_WRITE_RATE_LIMIT_PER_MINUTE_ENV, 120, (1, 6000))


# --- Registro por invitación ---------------------------------------------------
INVITATION_MAX_FAILED_ATTEMPTS_ENV = f"{_ENV_PREFIX}INVITATION_MAX_FAILED_ATTEMPTS"


def load_invitation_max_failed_attempts() -> int:
    """Registros fallidos con un código canjeable antes de que la invitación se revoque sola (defecto 10)."""
    load_dotenv_into_environ()
    return _bounded_int_env(INVITATION_MAX_FAILED_ATTEMPTS_ENV, 10, (1, 1000))


# --- Reset de credencial por un admin ------------------------------------------
CREDENTIAL_RESET_TTL_HOURS_ENV = f"{_ENV_PREFIX}CREDENTIAL_RESET_TTL_HOURS"


def load_credential_reset_ttl_hours() -> int:
    """Horas de vida de un reset de credencial emitido (defecto 24, como dice la maqueta)."""
    load_dotenv_into_environ()
    return _bounded_int_env(CREDENTIAL_RESET_TTL_HOURS_ENV, 24, (1, 720))


CREDENTIAL_RESET_MAX_FAILED_ATTEMPTS_ENV = f"{_ENV_PREFIX}CREDENTIAL_RESET_MAX_FAILED_ATTEMPTS"


def load_credential_reset_max_failed_attempts() -> int:
    """Canjes fallidos con un código de reset canjeable antes de que se revoque solo (defecto 10)."""
    load_dotenv_into_environ()
    return _bounded_int_env(CREDENTIAL_RESET_MAX_FAILED_ATTEMPTS_ENV, 10, (1, 1000))


TRACK_ROWS_LOOKUP_RATE_LIMIT_PER_MINUTE_ENV = (
    f"{_ENV_PREFIX}TRACK_ROWS_LOOKUP_RATE_LIMIT_PER_MINUTE"
)


def load_track_rows_lookup_rate_limit_per_minute() -> int:
    """Consultas por minuto y usuario a `POST /catalog/track-rows/lookup` (defecto 60).

    El cliente consulta con arranque rápido y retroceso, y se detiene cuando no
    queda nada en curso: abrir una página y esperar son unas pocas por minuto.
    60 deja holgura a varias pestañas sin permitir un bucle de consultas de 200 ids.
    """
    load_dotenv_into_environ()
    return _bounded_int_env(TRACK_ROWS_LOOKUP_RATE_LIMIT_PER_MINUTE_ENV, 60, (1, 6000))


# --- MusicBrainz --------------------------------------------------------------
MUSICBRAINZ_CONTACT_ENV = f"{_ENV_PREFIX}MUSICBRAINZ_CONTACT"
MUSICBRAINZ_CONTACT_MAX_LENGTH = 200


def validate_musicbrainz_contact(contact: str) -> str:
    """El contacto del `User-Agent` de MusicBrainz, o `ConfigurationError`.

    Va tal cual a una cabecera HTTP: un CR/LF dejaría inyectar cabeceras, un
    carácter no ASCII hace fallar a httpx en cada petición, y un valor sin acotar
    inflaria cada petición. Sin más reglas: es un correo o una URL
    que escribe el operador.
    """
    stripped = contact.strip()
    if not stripped:
        raise ConfigurationError(f"{MUSICBRAINZ_CONTACT_ENV} esta vacio.")
    if len(stripped) > MUSICBRAINZ_CONTACT_MAX_LENGTH:
        raise ConfigurationError(
            f"{MUSICBRAINZ_CONTACT_ENV} supera {MUSICBRAINZ_CONTACT_MAX_LENGTH} caracteres."
        )
    if any(not 0x20 <= ord(character) <= 0x7E for character in stripped):
        raise ConfigurationError(
            f"{MUSICBRAINZ_CONTACT_ENV} solo admite ASCII imprimible (sin control ni no ASCII)."
        )
    return stripped


def load_musicbrainz_contact() -> str | None:
    """Contacto del operador para MusicBrainz; `None` apaga la capa (sin contacto fijo)."""
    load_dotenv_into_environ()
    # Se lee sin `_optional`: un correo entre ángulos (`<admin@example.org>`) es una
    # forma legítima de contacto y esa comprobación lo tomaría por un marcador.
    raw = os.environ.get(MUSICBRAINZ_CONTACT_ENV) or ""
    if not raw.strip():
        return None
    if "@" not in raw:
        reject_unedited_placeholder(MUSICBRAINZ_CONTACT_ENV, raw)
    return validate_musicbrainz_contact(raw)


# --- Playlists -----------------------------------------------------------------
PLAYLIST_WRITE_RATE_LIMIT_PER_MINUTE_ENV = f"{_ENV_PREFIX}PLAYLIST_WRITE_RATE_LIMIT_PER_MINUTE"
PLAYLISTS_PER_USER_MAX_ENV = f"{_ENV_PREFIX}PLAYLISTS_PER_USER_MAX"
PLAYLIST_ITEMS_MAX_ENV = f"{_ENV_PREFIX}PLAYLIST_ITEMS_MAX"


def load_playlist_write_rate_limit_per_minute() -> int:
    """Escrituras por minuto y usuario a `/me/playlists…` (defecto 120)."""
    load_dotenv_into_environ()
    return _bounded_int_env(PLAYLIST_WRITE_RATE_LIMIT_PER_MINUTE_ENV, 120, (1, 6000))


def load_max_items_per_playlist() -> int:
    """Tope de ítems por playlist (defecto 10 000); pasarlo es 409."""
    load_dotenv_into_environ()
    return _bounded_int_env(PLAYLIST_ITEMS_MAX_ENV, 10_000, (1, 20_000))


def load_max_playlists_per_user() -> int:
    """Tope de playlists vivas por usuario (defecto 1 000); pasarlo es 409."""
    load_dotenv_into_environ()
    return _bounded_int_env(PLAYLISTS_PER_USER_MAX_ENV, 1_000, (1, 100_000))


# --- Importar de Spotify -------------------------------------------------------
SPOTIFY_IMPORT_PREVIEW_RATE_LIMIT_PER_MINUTE_ENV = (
    f"{_ENV_PREFIX}SPOTIFY_IMPORT_PREVIEW_RATE_LIMIT_PER_MINUTE"
)
SPOTIFY_IMPORT_MAX_READING_ENV = f"{_ENV_PREFIX}SPOTIFY_IMPORT_MAX_READING"
SPOTIFY_IMPORT_MAX_UNFINISHED_ENV = f"{_ENV_PREFIX}SPOTIFY_IMPORT_MAX_UNFINISHED"


def load_spotify_import_preview_rate_limit_per_minute() -> int:
    """Peticiones por minuto y usuario a las rutas que salen a Spotify: vista previa, `/album` y
    `/track` comparten este cupo (defecto 20)."""
    load_dotenv_into_environ()
    return _bounded_int_env(SPOTIFY_IMPORT_PREVIEW_RATE_LIMIT_PER_MINUTE_ENV, 20, (1, 600))


def load_spotify_import_max_reading() -> int:
    """Importaciones en `reading` por usuario (defecto 1)."""
    load_dotenv_into_environ()
    return _bounded_int_env(SPOTIFY_IMPORT_MAX_READING_ENV, 1, (1, 20))


def load_spotify_import_max_unfinished() -> int:
    """Importaciones sin terminar (`reading` + `resolving`) por usuario (defecto 5)."""
    load_dotenv_into_environ()
    return _bounded_int_env(SPOTIFY_IMPORT_MAX_UNFINISHED_ENV, 5, (1, 50))


# --- Scrobbling a Last.fm ------------------------------------------------------------
# Presupuesto interno de Melora, no límites de Last.fm. Sin la validación
# «retención >= ventana».
SCROBBLE_ENQUEUE_WINDOW_DAYS_ENV = f"{_ENV_PREFIX}SCROBBLE_ENQUEUE_WINDOW_DAYS"
SCROBBLE_TERMINAL_RETENTION_DAYS_ENV = f"{_ENV_PREFIX}SCROBBLE_TERMINAL_RETENTION_DAYS"
SCROBBLE_MAX_ATTEMPTS_ENV = f"{_ENV_PREFIX}SCROBBLE_MAX_ATTEMPTS"


def load_scrobble_enqueue_window_days() -> int:
    """Antigüedad máxima de una escucha para enviarse a Last.fm (defecto 14)."""
    load_dotenv_into_environ()
    return _bounded_int_env(SCROBBLE_ENQUEUE_WINDOW_DAYS_ENV, 14, (1, 365))


def load_scrobble_terminal_retention_days() -> int:
    """Días que se conserva una lápida del outbox antes de purgarla (defecto 14)."""
    load_dotenv_into_environ()
    return _bounded_int_env(SCROBBLE_TERMINAL_RETENTION_DAYS_ENV, 14, (1, 365))


NOW_PLAYING_MAX_THREADS_ENV = f"{_ENV_PREFIX}NOW_PLAYING_MAX_THREADS"


def load_now_playing_max_threads() -> int:
    """Hilos de `api` para "ahora suena" a Last.fm; con todos ocupados se descarta (defecto 4)."""
    load_dotenv_into_environ()
    return _bounded_int_env(NOW_PLAYING_MAX_THREADS_ENV, 4, (1, 32))


def load_scrobble_max_attempts() -> int:
    """Intentos de envío de un scrobble antes de `retries_exhausted` (defecto 10)."""
    load_dotenv_into_environ()
    return _bounded_int_env(SCROBBLE_MAX_ATTEMPTS_ENV, 10, (1, 100))


# Disyuntor de Last.fm: espera = min(tope, base * 2^(n-1)) más jitter.
SCROBBLE_BREAKER_BASE_SECONDS_ENV = f"{_ENV_PREFIX}SCROBBLE_BREAKER_BASE_SECONDS"
SCROBBLE_BREAKER_MAX_SECONDS_ENV = f"{_ENV_PREFIX}SCROBBLE_BREAKER_MAX_SECONDS"


def load_scrobble_breaker_base_seconds() -> int:
    """Primera espera del disyuntor tras un 29 (defecto 60 s)."""
    load_dotenv_into_environ()
    return _bounded_int_env(SCROBBLE_BREAKER_BASE_SECONDS_ENV, 60, (1, 3600))


def load_scrobble_breaker_max_seconds() -> int:
    """Tope de la espera del disyuntor (defecto 3600 s)."""
    load_dotenv_into_environ()
    return _bounded_int_env(SCROBBLE_BREAKER_MAX_SECONDS_ENV, 3600, (1, 86400))


def load_pacer_settings() -> PacerSettings:
    """Presupuesto de peticiones a Last.fm. Hipótesis internas, no límites de Last.fm."""
    from melora.lastfm.pacer import PacerSettings

    load_dotenv_into_environ()

    def number(suffix: str, default: float, minimum: float) -> float:
        name = f"{_ENV_PREFIX}LASTFM_{suffix}"
        return parse_float_env(name, _optional(name, str(default)), minimum=minimum)

    settings = PacerSettings(
        rate_max=number("RATE_MAX", 2.0, 0.01),
        rate_floor=number("RATE_FLOOR", 0.2, 0.01),
        rate_increase=number("RATE_INCREASE", 0.05, 0.0),
        rate_increase_after=int(number("RATE_INCREASE_AFTER", 300, 1)),
        rate_decrease_factor=number("RATE_DECREASE_FACTOR", 0.5, 0.01),
        interactive_share=number("INTERACTIVE_SHARE", 0.2, 0.01),
        interactive_capacity=number("INTERACTIVE_CAPACITY", 2.0, 1.0),
        background_capacity=number("BACKGROUND_CAPACITY", 4.0, 4.0),
    )
    if not settings.rate_floor <= settings.rate_max:
        raise ConfigurationError("MELORA_LASTFM_RATE_*: se exige suelo <= techo.")
    if settings.interactive_share >= 1.0 or settings.rate_decrease_factor >= 1.0:
        raise ConfigurationError("MELORA_LASTFM_INTERACTIVE_SHARE y RATE_DECREASE_FACTOR deben ser < 1.")
    return settings


# Ritmo del worker de scrobbling: una petición cada vez.
SCROBBLE_WORKER_INTERVAL_SECONDS_ENV = f"{_ENV_PREFIX}SCROBBLE_WORKER_INTERVAL_SECONDS"


def load_scrobble_worker_interval_seconds() -> int:
    """Intervalo mínimo entre peticiones del worker a Last.fm (defecto 1 s)."""
    load_dotenv_into_environ()
    return _bounded_int_env(SCROBBLE_WORKER_INTERVAL_SECONDS_ENV, 1, (1, 60))


# Turnos de lectura de señales de Last.fm. Presupuesto interno.
SIGNAL_CALLS_PER_TURN_ENV = f"{_ENV_PREFIX}SIGNAL_CALLS_PER_TURN"
SIGNAL_IDLE_SECONDS_ENV = f"{_ENV_PREFIX}SIGNAL_IDLE_SECONDS"


def load_signal_calls_per_turn() -> int:
    """Llamadas a Last.fm que recibe un usuario en su turno de señales (defecto 5)."""
    load_dotenv_into_environ()
    return _bounded_int_env(SIGNAL_CALLS_PER_TURN_ENV, 5, (1, 50))


def load_signal_idle_seconds() -> int:
    """Pausa del bucle de señales cuando un turno no hizo ninguna petición (defecto 5 s)."""
    load_dotenv_into_environ()
    return _bounded_int_env(SIGNAL_IDLE_SECONDS_ENV, 5, (1, 600))


# --- Vincular Last.fm ---------------------------------------------------------------
LASTFM_API_KEY_ENV = f"{_ENV_PREFIX}LASTFM_API_KEY"
LASTFM_SHARED_SECRET_ENV = f"{_ENV_PREFIX}LASTFM_SHARED_SECRET"
PUBLIC_URL_ENV = f"{_ENV_PREFIX}PUBLIC_URL"


@dataclass(frozen=True)
class LastFmCredentials:
    """Credenciales de la aplicación de esta instancia ante Last.fm.

    Los dos campos fuera del `repr`: nada que imprima la configuración (un log,
    un traceback con locals) debe poder llevarse la clave ni el secreto.
    """

    api_key: str = field(repr=False)
    shared_secret: str = field(repr=False)


# Resultado del primer `load_lastfm_credentials()` del proceso. Existe porque
# el secreto se retira del entorno al leerlo: una segunda lectura ya no lo
# encontraría y vería "solo una de las dos". `False` = aún sin leer.
_lastfm_credentials_loaded: LastFmCredentials | None | bool = False


def load_lastfm_credentials() -> LastFmCredentials | None:
    """Las credenciales de Last.fm, o `None` si la instancia no las configuró.

    Las dos variables o ninguna: con una sola el servidor no arranca
    (`ConfigurationError`, que nombra la variable que falta, nunca su valor).
    El secreto se retira del entorno tras leerlo (`discard_env_variable`) y el
    resultado se guarda para el resto del proceso. Es el único punto de lectura
    de las credenciales.
    """
    global _lastfm_credentials_loaded
    if _lastfm_credentials_loaded is not False:
        return _lastfm_credentials_loaded  # type: ignore[return-value]

    load_dotenv_into_environ()
    # La clave de API no se retira del entorno (a diferencia del secreto): es pública, viaja en cada URL de autorización.
    api_key = (os.environ.get(LASTFM_API_KEY_ENV) or "").strip()
    shared_secret = (os.environ.get(LASTFM_SHARED_SECRET_ENV) or "").strip()

    if not api_key and not shared_secret:
        discard_env_variable(LASTFM_SHARED_SECRET_ENV)
        _lastfm_credentials_loaded = None
        return None
    if not api_key:
        raise ConfigurationError(
            f"Last.fm: {LASTFM_SHARED_SECRET_ENV} está definida pero falta {LASTFM_API_KEY_ENV}; "
            "define las dos o ninguna"
        )
    if not shared_secret:
        raise ConfigurationError(
            f"Last.fm: {LASTFM_API_KEY_ENV} está definida pero falta {LASTFM_SHARED_SECRET_ENV}; "
            "define las dos o ninguna"
        )
    # Solo con la configuración completa: si falla, el proceso no arranca y el
    # secreto se queda donde estaba, de modo que un reintento ve lo mismo y
    # falla igual en vez de interpretar "ninguna variable".
    discard_env_variable(LASTFM_SHARED_SECRET_ENV)
    _lastfm_credentials_loaded = LastFmCredentials(api_key=api_key, shared_secret=shared_secret)
    return _lastfm_credentials_loaded


# --- Token de ListenBrainz -----------------------------------------------------------
LISTENBRAINZ_TOKEN_ENV = f"{_ENV_PREFIX}LISTENBRAINZ_TOKEN"
_LISTENBRAINZ_TOKEN_SHAPE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


@dataclass(frozen=True)
class ListenBrainzToken:
    """Token de usuario de ListenBrainz de esta instancia.

    El valor queda fuera del `repr`: nada que imprima la configuración (un log,
    un traceback con locals) debe poder llevárselo.
    """

    value: str = field(repr=False)


# Resultado del primer `load_listenbrainz_token()` del proceso. Existe porque el
# token se retira del entorno al leerlo (los procesos hijos no deben heredarlo):
# una segunda lectura ya no lo encontraría. `False` = aún sin leer.
_listenbrainz_token_loaded: ListenBrainzToken | None | bool = False


def load_listenbrainz_token() -> ListenBrainzToken | None:
    """El token de ListenBrainz, o `None` si la instancia no lo configuró.

    Vacío o ausente es válido: sólo se pierde el material que exige token.
    Con un valor que no tiene forma de UUID el servidor no arranca
    (`ConfigurationError`, que nombra la variable y nunca el valor).
    El token se retira del entorno tras validarlo y el resultado se guarda para
    el resto del proceso.
    """
    global _listenbrainz_token_loaded
    if _listenbrainz_token_loaded is not False:
        return _listenbrainz_token_loaded  # type: ignore[return-value]

    load_dotenv_into_environ()
    raw = (os.environ.get(LISTENBRAINZ_TOKEN_ENV) or "").strip()
    if not raw:
        discard_env_variable(LISTENBRAINZ_TOKEN_ENV)
        _listenbrainz_token_loaded = None
        return None
    if _LISTENBRAINZ_TOKEN_SHAPE.fullmatch(raw) is None:
        raise ConfigurationError(
            f"{LISTENBRAINZ_TOKEN_ENV} no tiene la forma de un token de ListenBrainz (un UUID de 36 caracteres)"
        )
    discard_env_variable(LISTENBRAINZ_TOKEN_ENV)
    _listenbrainz_token_loaded = ListenBrainzToken(value=raw)
    return _listenbrainz_token_loaded


# El servicio de Last.fm llama a `load_public_url()` en cada petición; el aviso
# de http se emite una sola vez por proceso para no inundar el log. Solo se
# memoriza el aviso: la validación y el valor se recalculan en cada llamada.
_public_url_http_warned = False


def load_public_url() -> str | None:
    """`MELORA_PUBLIC_URL` normalizada, o `None` si no está definida.

    Nunca se deduce de la cabecera `Host`: la da el operador.
    Acepta una IP de LAN y una ruta (instancia tras un proxy en un subdirectorio);
    rechaza esquema que no sea http/https, falta de host, credenciales,
    parámetros, query y fragmento. Se quita la barra final. `http` es válido pero
    avisa en el log. Se acepta el valor envuelto en un único par de comillas
    iguales. El mensaje de error nunca repite el valor: muestra como mucho
    esquema, host y puerto, y sólo si la URL es http(s) y no lleva `@`; en otro
    caso, el esquema (si lo hay) y `***`.
    """
    from urllib.parse import urlsplit

    load_dotenv_into_environ()
    raw = (os.environ.get(PUBLIC_URL_ENV) or "").strip()
    # Algunas interfaces de NAS guardan el valor con comillas incluidas.
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1].strip()
    if not raw:
        return None

    def invalid(reason: str) -> ConfigurationError:
        # NFKC iguala variantes como la arroba de ancho completo a la `@`.
        text = unicodedata.normalize("NFKC", raw)
        scheme_match = re.match(r"[A-Za-z][A-Za-z0-9+.-]*://", text)
        scheme = scheme_match.group(0) if scheme_match else ""
        shown = f"{scheme}***"
        # Regla única: sólo se muestra esquema, host y puerto de una URL http(s)
        # sin `@`. Ruta, query y fragmento pueden llevar un secreto pegado.
        if "@" not in text:
            try:
                text_parts = urlsplit(text)
                port = text_parts.port
            except ValueError:
                text_parts = None
            host = text_parts.hostname if text_parts else None
            if (
                text_parts
                and text_parts.scheme in ("http", "https")
                and host
                and re.fullmatch(r"[\w.:%-]+" if ":" in host else r"[\w.-]+", host)
                # El `%` sólo es legítimo como zona de una IPv6; en otro host puede ser una credencial codificada.
            ):
                host_shown = f"[{host}]" if ":" in host else host
                port_shown = f":{port}" if port is not None else ""
                shown = f"{text_parts.scheme}://{host_shown}{port_shown}"
        return ConfigurationError(
            f"{PUBLIC_URL_ENV} no es válida ({reason}); recibido <{shown}>; "
            "esperaba algo como http://192.168.1.10:8000"
        )

    try:
        parts = urlsplit(raw)
        parts.port  # noqa: B018 -- leerlo valida el puerto (lanza ValueError si no es numérico)
    except ValueError:
        raise invalid("no se puede interpretar") from None
    if parts.scheme not in ("http", "https"):
        raise invalid("el esquema debe ser http o https")
    if not parts.hostname:
        raise invalid("falta el host")
    # Tras NFKC: el `％` de ancho completo se normaliza a `%`.
    normalized_host = unicodedata.normalize("NFKC", parts.hostname)
    if "%" in normalized_host and ":" not in normalized_host:
        raise invalid("el host no puede llevar `%`")
    if parts.username is not None or parts.password is not None:
        raise invalid("no puede llevar usuario ni contraseña")
    if "@" in unicodedata.normalize("NFKC", raw):
        raise invalid("no puede llevar credenciales ni `@`")
    if parts.query or parts.fragment or ";" in parts.path or "?" in raw or "#" in raw:
        raise invalid("no puede llevar parámetros, query ni fragmento")

    normalized = f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}"
    global _public_url_http_warned
    if parts.scheme == "http" and not _public_url_http_warned:
        _public_url_http_warned = True
        _logger.warning(
            "%s usa http: el aviso de Last.fm y los enlaces de vinculación viajarán sin cifrar; "
            "es aceptable en una red local, no en internet",
            PUBLIC_URL_ENV,
        )
    return normalized


SPOTIFY_IMPORT_RUNNER_ENABLED_ENV = f"{_ENV_PREFIX}SPOTIFY_IMPORT_RUNNER_ENABLED"
SPOTIFY_IMPORT_RESOLVE_MIN_INTERVAL_SECONDS_ENV = (
    f"{_ENV_PREFIX}SPOTIFY_IMPORT_RESOLVE_MIN_INTERVAL_SECONDS"
)
SPOTIFY_IMPORT_RUNNER_BATCH_ENV = f"{_ENV_PREFIX}SPOTIFY_IMPORT_RUNNER_BATCH"
SPOTIFY_IMPORT_READ_TIMEOUT_SECONDS_ENV = f"{_ENV_PREFIX}SPOTIFY_IMPORT_READ_TIMEOUT_SECONDS"


def load_playlist_import_runner_settings() -> "PlaylistImportRunnerSettings":
    """Ajustes del runner de importaciones; ausente = el defecto de la clase.

    Importación perezosa, mismo motivo que `load_bulk_drain_settings`.
    """
    from dataclasses import replace

    from melora.library.playlist_import_runner import PlaylistImportRunnerSettings

    load_dotenv_into_environ()
    defaults = PlaylistImportRunnerSettings()
    return replace(
        defaults,
        enabled=_flag(SPOTIFY_IMPORT_RUNNER_ENABLED_ENV, default=defaults.enabled),
        resolve_min_interval_seconds=_bounded_int_env(
            SPOTIFY_IMPORT_RESOLVE_MIN_INTERVAL_SECONDS_ENV,
            int(defaults.resolve_min_interval_seconds),
            (0, 60),
        ),
        batch=_bounded_int_env(SPOTIFY_IMPORT_RUNNER_BATCH_ENV, defaults.batch, (1, 100)),
        read_timeout_seconds=_bounded_int_env(
            SPOTIFY_IMPORT_READ_TIMEOUT_SECONDS_ENV, int(defaults.read_timeout_seconds), (10, 3600)
        ),
    )


LOVED_SYNC_RUNNER_ENABLED_ENV = f"{_ENV_PREFIX}LOVED_SYNC_RUNNER_ENABLED"


def load_loved_sync_runner_settings() -> "LovedSyncRunnerSettings":
    """Ajustes del runner de loved: los defectos de la clase; sólo `enabled` se lee del entorno.

    Importación perezosa, mismo motivo que `load_playlist_import_runner_settings`.
    """
    from dataclasses import replace

    from melora.lastfm.loved_sync_runner import LovedSyncRunnerSettings

    load_dotenv_into_environ()
    defaults = LovedSyncRunnerSettings()
    return replace(defaults, enabled=_flag(LOVED_SYNC_RUNNER_ENABLED_ENV, default=defaults.enabled))
