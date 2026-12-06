"""`melora api`: fase de preparación sin socket, después Uvicorn.

Implementa los pasos 1, 2 y 6 de ADR-0010 §3.3.1:

1. Conectar como `melora_owner`, tomar el advisory lock de la clave 1,
   aplicar migraciones, cerrar la conexión y liberar el lock. Las credenciales
   de `melora_owner` siguen en `settings` (`owner_database_url`: versiones de
   clave, valor de comprobación y motor de la reconciliación); se descartan
   justo antes de servir.
2. Bootstrap del Owner (ADR-0006 §7), con el rol `melora_app`, bajo el
   advisory lock de la clave 2. Si no hay Owner activo y faltan o son
   inválidas las variables `MELORA_OWNER_*`, la preparación falla y el
   puerto no se abre.
6. Solo entonces lanzar Uvicorn, que sirve como `melora_app`.

Entre los pasos 1 y 2 corre la compuerta de restauración (D-86, ADR-0004 §8.3). Con una
reconciliación pendiente la ejecuta (§8.4, `backup/reconciliation_run.py`) y vuelve a
evaluar la compuerta: si sigue cerrada, la preparación falla. Un fallo cerrado por S5 falla
sin intentar reconciliar.
"""

from __future__ import annotations

import asyncio
import copy
import importlib.metadata
import logging
from dataclasses import replace
from types import FrameType
from typing import Any, NoReturn

import uvicorn
import uvicorn.config

from sqlalchemy.ext.asyncio import AsyncEngine

from melora.backup.reconciliation_run import run_reconciliation
from melora.backup.restore_gate import (
    RestoreGateClosed,
    RestoreGateResult,
    RestoreGateStatus,
    evaluate_restore_gate,
    refusal_message,
)
from melora.data.connection_failure import (
    DATABASE_REJECTED_EXIT_CODE,
    DATABASE_STARTUP_ERRORS,
    RoleCredential,
    log_unexpected_startup_failure,
    raise_classified_connection_failure,
)
from melora.data.engine import create_app_engine, create_reconciliation_engine
from melora.data.migrate import apply_migrations
from melora.data.keyring_check import read_key_versions_in_use, verify_or_record_check_value
from melora.identity.bootstrap import bootstrap_owner
from melora.identity.subject_digest_backfill import backfill_subject_digests
from melora.interfaces.http.app import create_app
from melora.interfaces.http.routes.server_stats import PACKAGE_NAME
from melora.observability.metrics import ApiMetrics, MetricsHttpServer, start_metrics_server
from melora.media.servable_audio import DEFAULT_MEDIA_ROOT
from melora.platform.config import backup_volume_directory, load_keyring_settings
from melora.platform.storage_access import (
    StorageAccessError,
    check_readable_dir,
    check_writable_dir,
    set_backup_volume_warning,
)
from melora.platform.config_validation import log_configuration_errors, validate_configuration
from melora.platform.keyring import Keyring, load_keyring
from melora.platform.logging import MediaTicketRedactionFilter
from melora.platform.security_journal.startup import (
    default_checkpoint_file,
    initialize_security_journal,
    verify_security_journal,
)
from melora.platform.config import (
    APP_PASSWORD_ENV,
    DB_APP_USER_ENV,
    DB_OWNER_USER_ENV,
    OWNER_PASSWORD_ENV,
    DatabaseRoleCredentials,
    Settings,
    discard_env_variable,
    security_journal_directory,
)
from melora.platform.errors import (
    ConfigurationError,
    DatabaseRejectedError,
    DatabaseUnavailableError,
    MigrationLockTimeoutError,
)

logger = logging.getLogger(__name__)

#: Cuánto espera Uvicorn a que terminen las conexiones abiertas (los streams de
#: eventos) antes de cancelarlas. Spec m19 §1.6, «Apagado».
GRACEFUL_SHUTDOWN_SECONDS = 10
STARTUP_FAILURE_EXIT_CODE = uvicorn.config.STARTUP_FAILURE
#: Salida de una `api` que se paró porque el estado de `restore_reconciliation` dejó de ser `idle`.
RESTORE_DETECTED_EXIT_CODE = 4
#: Cada cuanto reevalua la compuerta una replica que espera a la que reconcilia (no abre nada por tiempo).
RECONCILIATION_WAIT_POLL_SECONDS = 5.0


class ShutdownAwareServer(uvicorn.Server):
    """`uvicorn.Server` que activa `shutdown_event` en cuanto empieza a apagarse.

    Uvicorn cierra el socket y espera a las conexiones **antes** de ejecutar el
    `lifespan`; un stream SSE nunca termina solo, así que sin esta señal el
    apagado agotaría `timeout_graceful_shutdown` y cancelaría cada stream sin
    trama final.
    """

    def __init__(
        self,
        config: uvicorn.Config,
        shutdown_event: asyncio.Event,
        restore_stop_event: asyncio.Event | None = None,
    ) -> None:
        super().__init__(config)
        self._shutdown_event = shutdown_event
        self._restore_stop_event = restore_stop_event
        self._loop: asyncio.AbstractEventLoop | None = None
        #: Verdadero si la parada la pidió la defensa `LISTEN` de restauración (M25 P4).
        self.stopped_for_restore = False

    async def serve(self, sockets: Any = None) -> None:
        self._loop = asyncio.get_running_loop()
        watch = (
            None
            if self._restore_stop_event is None
            else asyncio.create_task(self._exit_when_restore_detected(self._restore_stop_event))
        )
        try:
            await super().serve(sockets=sockets)
        finally:
            if watch is not None:
                watch.cancel()

    async def _exit_when_restore_detected(self, restore_stop_event: asyncio.Event) -> None:
        """Parada ordenada cuando otra réplica inicia una restauración (ADR-0010 §3.3.1).

        `should_exit` hace que Uvicorn cierre el socket y apague; `shutdown_event` termina los
        streams SSE, que de otro modo agotarían `timeout_graceful_shutdown`.
        """
        await restore_stop_event.wait()
        logger.error("Se detectó una restauración en curso; api deja de servir y termina")
        self.stopped_for_restore = True
        self.should_exit = True
        self._shutdown_event.set()

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        super().handle_exit(sig, frame)
        # El manejador de señal corre fuera del bucle: `Event.set` no despertaría
        # a un bucle parado en `select`.
        if self._loop is None:
            self._shutdown_event.set()
        else:
            self._loop.call_soon_threadsafe(self._shutdown_event.set)


def run(settings: Settings, *, configuration_validated: bool = False) -> int:
    """Ejecuta la fase de preparación y, si tiene éxito, sirve por HTTP.

    Devuelve el código de salida del proceso. Si la base de datos no está
    disponible o el advisory lock no se obtiene a tiempo, termina con
    código distinto de cero y **nunca abre el puerto**.
    """
    # La CLI ya valida antes de configurar el logging; repetirlo duplicaría los avisos de arranque.
    if not configuration_validated:
        configuration_errors = validate_configuration()
        if configuration_errors:
            log_configuration_errors(configuration_errors, logger)
            return 1
    if not _storage_is_accessible():
        return 1
    try:
        asyncio.run(_prepare(settings))
    except MigrationLockTimeoutError as exc:
        logger.error("No se pudieron aplicar las migraciones: %s", exc)
        return 1
    except DatabaseUnavailableError as exc:
        logger.error("PostgreSQL no está disponible: %s", exc)
        return 1
    except DatabaseRejectedError as exc:
        logger.error("PostgreSQL rechazó la conexión: %s", exc)
        return DATABASE_REJECTED_EXIT_CODE
    except ConfigurationError as exc:
        # Bootstrap del Owner con configuración ausente o inválida (M3 §4.2,
        # tercer camino): el mensaje dice qué variable falta o por qué es
        # inválida, nunca el valor de una contraseña.
        logger.error("No se pudo completar el arranque: %s", exc)
        return 1
    except Exception as exc:  # noqa: BLE001 - fallo inesperado en preparación: nunca servir
        log_unexpected_startup_failure(
            logger, exc, phase="la fase de preparación", outcome="no se abre el puerto"
        )
        return 1

    serving_settings = _without_owner_credentials(settings)
    logger.info(
        "Preparación completa (migraciones aplicadas, credenciales de "
        "melora_owner descartadas); iniciando Uvicorn en %s:%s",
        serving_settings.api_host,
        serving_settings.api_port,
    )
    # La app se construye aquí y se pasa a `Config` sin `factory`: el evento de
    # apagado tiene que ser el mismo objeto en la app y en el servidor.
    shutdown_event = asyncio.Event()
    restore_stop_event = asyncio.Event()
    # Sin puerto configurado no se crea nada: ni registro, ni middleware, ni socket.
    metrics: ApiMetrics | None = None
    if serving_settings.metrics_port is not None:
        try:
            metrics = ApiMetrics(version=importlib.metadata.version(PACKAGE_NAME))
        except Exception as exc:  # noqa: BLE001 - sin métricas con puerto configurado: nunca servir
            # Sólo el tipo: no hay motivo para volcar el mensaje de una excepción de metadatos.
            logger.error("No se pudieron preparar las métricas (%s); no se abre el puerto", type(exc).__name__)
            return 1
    try:
        app = create_app(
            shutdown_event=shutdown_event,
            restore_stop_event=restore_stop_event,
            **({} if metrics is None else {"metrics": metrics}),
        )
    except Exception as exc:  # noqa: BLE001 - la app no se pudo construir: nunca servir
        # La configuración ya se validó entera antes de migrar, así que el mensaje de
        # `ConfigurationError` sólo nombra variables y valores no secretos.
        if isinstance(exc, ConfigurationError):
            logger.error("No se pudo construir la aplicación: %s; no se abre el puerto", exc)
        else:
            # Sólo el tipo: el mensaje de otra excepción de construcción puede arrastrar configuración.
            logger.error("No se pudo construir la aplicación (%s); no se abre el puerto", type(exc).__name__)
        return 1
    config = uvicorn.Config(
        app,
        host=serving_settings.api_host,
        port=serving_settings.api_port,
        log_level=serving_settings.log_level.lower(),
        log_config=_access_log_config_without_tickets(),
        # Uvicorn activa `proxy_headers` por defecto y toma la lista de confianza de la variable
        # `FORWARDED_ALLOW_IPS` del entorno (por defecto, loopback), así que se fija siempre de
        # forma explícita: sin `MELORA_TRUSTED_PROXIES` no se lee ninguna cabecera `X-Forwarded-*`.
        # Con ella, sólo se respetan si el origen inmediato está en la lista, y el cliente es la
        # IP más a la derecha de la cadena que no sea de confianza.
        **_proxy_header_options(serving_settings.trusted_proxies),
        # Quita la cabecera `Server: uvicorn` de toda respuesta (revisión de
        # seguridad de M2, A6): no aporta nada a un cliente legítimo y sí le
        # regala a un atacante el software y la familia de versión del
        # servidor sin que tenga que preguntar.
        server_header=False,
        # La app no tiene rutas WebSocket (el cliente usa SSE). Con una librería de WebSocket
        # instalada, Uvicorn registraría cada intento de upgrade con la IP completa del cliente y
        # la ruta con su query; sin protocolo, el upgrade se trata como HTTP normal y sólo pasa
        # por el log de acceso, que recorta la IP.
        ws="none",
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS,
    )
    # Lo que hace `uvicorn.run` y que se pierde al usar la subclase directamente:
    # Ctrl-C limpio y salir con `STARTUP_FAILURE` si el servidor no llegó a
    # arrancar (fallo en el lifespan, puerto ocupado), para que el contenedor
    # no lo dé por bueno (R13-M1).
    server = ShutdownAwareServer(config, shutdown_event, restore_stop_event)
    metrics_server: MetricsHttpServer | None = None
    if metrics is not None and serving_settings.metrics_port is not None:
        try:
            metrics_server = start_metrics_server(
                metrics, host=serving_settings.api_host, port=serving_settings.metrics_port
            )
        except OSError as exc:
            logger.error(
                "No se pudo abrir el puerto de métricas %s:%s (%s); no se abre el puerto",
                serving_settings.api_host,
                serving_settings.metrics_port,
                exc,
            )
            return 1
        logger.info(
            "Métricas Prometheus en %s:%s", serving_settings.api_host, serving_settings.metrics_port
        )
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    finally:
        if metrics_server is not None:
            metrics_server.stop()
    return _exit_code(server)


def _proxy_header_options(trusted_proxies: tuple[str, ...]) -> dict[str, Any]:
    """Argumentos de `uvicorn.Config` para las cabeceras de proxy inverso."""
    if not trusted_proxies:
        return {"proxy_headers": False}
    return {"proxy_headers": True, "forwarded_allow_ips": ",".join(trusted_proxies)}


def _storage_is_accessible() -> bool:
    """Comprueba las carpetas de datos antes de preparar nada.

    `media` ilegible impide arrancar. `/backups` no escribible solo avisa: la api sirve igual y el
    mensaje queda en `backup_volume_warning()` para mostrarlo en Administración.
    """
    try:
        check_readable_dir(DEFAULT_MEDIA_ROOT)
    except StorageAccessError as exc:
        logger.error("%s", exc)
        return False
    try:
        check_writable_dir(backup_volume_directory())
    except StorageAccessError as exc:
        logger.warning("%s", exc)
        set_backup_volume_warning(str(exc))
    else:
        set_backup_volume_warning(None)
    return True


def _exit_code(server: "ShutdownAwareServer") -> int:
    """Código de salida de `run` tras servir.

    Si el servidor no llegó a `started` fue un fallo de arranque, aunque la defensa de
    restauración también haya señalado: tapar el 3 con el 4 haría que el operador diagnostique
    lo contrario de lo ocurrido.
    """
    if not server.started:
        return STARTUP_FAILURE_EXIT_CODE
    if server.stopped_for_restore:
        # Distinto de cero: el contenedor reinicia y el arranque vuelve a pasar por la compuerta.
        return RESTORE_DETECTED_EXIT_CODE
    return 0


_TICKET_REDACTION_FILTER = "media_ticket_redaction"


def _access_log_config_without_tickets() -> dict[str, Any]:
    """La configuración de logging de Uvicorn con el ticket de medios tapado.

    Parte de la de Uvicorn y solo añade un filtro al manejador de acceso: el
    resto del formato y de los destinos queda como estaba. Ver
    `MediaTicketRedactionFilter` para el motivo.
    """
    log_config = copy.deepcopy(uvicorn.config.LOGGING_CONFIG)
    log_config["filters"] = {_TICKET_REDACTION_FILTER: {"()": MediaTicketRedactionFilter}}
    log_config["handlers"]["access"]["filters"] = [_TICKET_REDACTION_FILTER]
    return log_config


def _without_owner_credentials(settings: Settings) -> Settings:
    """Descarta la contraseña de `melora_owner` antes de servir.

    ADR-0010 §3.3.1 paso 1 lo exige y el log lo anunciaba, pero no ocurría:
    la contraseña seguía en `os.environ` y dentro de `Settings` durante toda
    la vida del proceso expuesto a la red. Cualquier lectura **desde Python**
    después de la preparación —`os.environ`, una llamada a `load_settings()`,
    un `repr` de `Settings` (ver `platform/config.py`, S5)— entregaba la
    credencial del propietario del esquema, que es justo la que puede alterar
    tablas y desactivar disparadores.

    Lo que este descarte garantiza es exactamente eso: ninguna lectura desde
    Python vuelve a ver la contraseña, ni por la variable de entorno ni por
    su fichero (`MELORA_DB_OWNER_PASSWORD_FILE` o la ruta por defecto):
    `load_settings()` deja de leerlo una vez descartada. Si la contraseña
    llegó por la variable, **no** se cierra la vía de `/proc/<pid>/environ`:
    `os.environ.pop` llama a `unsetenv`, que reordena el array `environ` del
    proceso pero no borra la cadena original de la región de memoria que
    `/proc/<pid>/environ` lee directamente. Si llegó por fichero, la
    contraseña nunca entró en el entorno y esa vía no existe.

    Usa `discard_env_variable` en vez de un `os.environ.pop` directo: un pop
    normal no sobrevive a una llamada posterior a `load_settings()`, que
    recarga `.env` con `setdefault` y reinyecta la misma contraseña que se
    acababa de descartar (F5 de la revisión de M1).
    """
    discard_env_variable(OWNER_PASSWORD_ENV)
    return replace(
        settings,
        db_owner=DatabaseRoleCredentials(user=settings.db_owner.user, password=None),
    )


async def _prepare(settings: Settings) -> None:
    """Preparacion de `api`: migrar, llavero, relleno, verificar diario, compuerta de restauracion,
    inicializar diario y Owner.

    Con una reconciliacion pendiente la ejecuta (§8.4); si la compuerta sigue cerrada despues,
    la preparacion falla con `RestoreGateClosed` y el puerto no se abre.

    `ConfigurationError` del bootstrap (variables ausentes o inválidas) se
    deja propagar tal cual hasta `run()`, que la trata como arranque fallido
    sin disfrazarla de base de datos inalcanzable.
    """
    try:
        await apply_migrations()
    except DATABASE_STARTUP_ERRORS as exc:
        _fail_startup(exc, settings, roles=(_owner_role(settings),))

    keyring = await _load_keyring_or_fail(settings)

    # El relleno va primero (M24a-1a §1.3) y sin llavero no hay relleno: el fallo de
    # `_load_keyring_or_fail` ya ha detenido el arranque (B1 de ADR-0039 §6).
    try:
        await backfill_subject_digests(settings, keyring)
        # Verificar -> compuerta -> inicializar. La verificacion solo aplica S4 (diario ilegible, perdido o
        # ajeno); un diario POR DELANTE del espejo es S2 y lo resuelve la compuerta, asi que verificar no
        # puede rechazarlo ni inicializar/vaciar puede ir antes (con filas pendientes de un vaciado
        # interrumpido el vaciado convertiria la cola en «corrupto» y la compuerta nunca se evaluaria).
        # Si S4 se niega no se ha creado aun un Owner.
        await verify_security_journal(settings, keyring, default_checkpoint_file())
        # Despues de verificar (S2 y S5 leen el diario) y antes del Owner (ADR-0004 §8.4).
        await _require_open_restore_gate(settings, keyring)
        # Antes del bootstrap: `journal_initialized` debe ser la generacion 1.
        await initialize_security_journal(settings, keyring)
        await bootstrap_owner(settings, keyring)
    except DATABASE_STARTUP_ERRORS as exc:
        _fail_startup(exc, settings, roles=(_owner_role(settings), _app_role(settings)))


def _owner_role(settings: Settings) -> RoleCredential:
    return RoleCredential(settings.db_owner.user, DB_OWNER_USER_ENV, OWNER_PASSWORD_ENV)


def _app_role(settings: Settings) -> RoleCredential:
    return RoleCredential(settings.db_app.user, DB_APP_USER_ENV, APP_PASSWORD_ENV)


def _fail_startup(exc: Exception, settings: Settings, *, roles: tuple[RoleCredential, ...]) -> NoReturn:
    """Separa «PostgreSQL no responde» (se reintenta) de «rechazó la credencial o la base» (no).

    `roles` son los que usó el paso que falló, para que el mensaje no culpe a un rol que no intervino.
    Un error de SQL que no es de conexión se relanza tal cual y `run()` lo trata como fallo inesperado.
    """
    raise_classified_connection_failure(exc, roles=roles, database_name=settings.db_name)


async def _require_open_restore_gate(settings: Settings, keyring: Keyring) -> None:
    """Evalua la compuerta de restauracion y, si hay reconciliacion pendiente, la ejecuta.

    * abierta: sigue;
    * fallo cerrado por S5 (falta una version de clave): falla sin intentar reconciliar;
    * reconciliacion pendiente: la ejecuta (`run_reconciliation`) y VUELVE A EVALUAR; si sigue cerrada, falla.
      Si otra replica tiene la reclamacion con el lease vivo, esta espera sin servir y reevalua.

    ADR-0004 §8.4 prohibe abrir la compuerta por tiempo agotado o reintentos: la espera no tiene tope
    porque no abre nada, solo vuelve a mirar; el unico camino a servir es una compuerta abierta.
    """
    engine = create_app_engine(settings)
    reconciliation_engine = create_reconciliation_engine(settings)
    try:
        result = await _evaluate_gate(engine, keyring)
        while result.status is RestoreGateStatus.RECONCILIATION_PENDING:
            outcome = await run_reconciliation(
                reconciliation_engine,
                keyring,
                instance_directory=security_journal_directory(),
            )
            # `not_needed` es «sigue» (otra replica ya cerro y la compuerta esta abierta), no «espera».
            if not outcome.completed and not outcome.not_needed:
                logger.info("la reconciliacion de restauracion la ejecuta otra replica; se espera sin servir")
                await asyncio.sleep(RECONCILIATION_WAIT_POLL_SECONDS)
            result = await _evaluate_gate(engine, keyring)
            if outcome.completed:
                break
    finally:
        await reconciliation_engine.dispose()
        await engine.dispose()
    if not result.is_open:
        raise RestoreGateClosed(refusal_message(result))


async def _evaluate_gate(engine: AsyncEngine, keyring: Keyring) -> RestoreGateResult:
    async with engine.connect() as connection:
        result = await evaluate_restore_gate(
            connection, instance_directory=security_journal_directory(), keyring=keyring
        )
        await connection.rollback()
    return result


async def _load_keyring_or_fail(settings: Settings) -> Keyring:
    """Carga el llavero en el arranque (ADR-0006 10), o lo impide.

    Funcion propia y no un trozo de `_prepare` para poder probarla sin
    arrastrar el bootstrap del Owner: ese paso crearia un Owner en la base de
    pruebas, que es justo la contaminacion que rompio las pruebas de Owner
    unico el 2026-09-30.
    """
    # El llavero se carga **aqui**, en el arranque, porque es lo que dice
    # ADR-0006 10: si no existe ninguna clave en el primer arranque, el servidor
    # genera una y avisa de que hay que respaldarla.
    #
    # Hasta ahora su primer llamador en produccion era `melora delete-user`, asi
    # que la clave maestra nacia la primera vez que alguien borraba un usuario.
    # La diferencia no es cosmetica: el aviso de respaldarla aparecia a mitad de
    # un borrado, y un llavero que simplemente no estaba montado se descubria
    # tarde, cuando ya hacia falta.
    #
    # Va **despues** de las migraciones a proposito: las versiones en uso se
    # leen de `user_tombstone`, que crea la migracion `0007`.
    #
    # La lectura se hace aqui y no dentro de `load_keyring` porque es asincrona:
    # si falla, lanza y el arranque se detiene, que es justo el comportamiento
    # que `load_keyring` protege con su parametro -- un conjunto vacio significa
    # "seguro generar una clave nueva", y eso no puede deducirse de una base que
    # no responde.
    try:
        versions_in_use = await read_key_versions_in_use(settings.owner_database_url)
    except DATABASE_STARTUP_ERRORS as exc:
        _fail_startup(exc, settings, roles=(_owner_role(settings),))

    keyring = load_keyring(
        load_keyring_settings(), read_versions_in_use=lambda: versions_in_use
    )

    # Y que sea la MISMA clave, no solo una clave (SEC-F4). `load_keyring` falla
    # cerrado si falta; esto, si es otra. Restaurar un backup con un llavero
    # equivocado arrancaba en silencio y acunaba seudonimos nuevos para las
    # mismas personas.
    try:
        await verify_or_record_check_value(settings.owner_database_url, keyring)
    except DATABASE_STARTUP_ERRORS as exc:
        _fail_startup(exc, settings, roles=(_owner_role(settings),))
    return keyring


