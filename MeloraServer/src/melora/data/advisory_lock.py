"""Advisory locks de la fase de preparación de `melora api`, y de la admisión.

Forma de dos enteros (`pg_advisory_xact_lock(classid, objid)`), transaccional
salvo las claves de sesión que se indican, `lock_timeout` obligatorio. Cuatro claves viven aquí (más la 7, por usuario, abajo), cada una con su
envoltorio público con nombre -- la mecánica (`_acquire_advisory_xact_lock`)
es privada a propósito, para que tomar un advisory lock con una clave que no
esté registrada aquí sea imposible sin añadir primero una función:

- **Clave 1** (migraciones): solo `data/migrate.py`, a través de
  `migrations/env.py`.
- **Clave 2** (exclusión de procesos `api`): solo
  `identity/bootstrap.py`, para que N procesos `api` no compitan al decidir
  si crean el Owner.
- **Clave 6** (un solo instalador de yt-dlp entre réplicas del worker):
  de **sesión** y no transaccional, porque
  la pasada dura minutos (pip, PyPI) y no puede sostener una transacción.
  Es no bloqueante: quien no la obtiene se salta la pasada. Si el proceso
  muere, PostgreSQL la libera al cerrarse la conexión.
- **Clave 9** (un solo drenador de descargas masivas): también de **sesión**,
  por la misma razón (un turno dura minutos); misma regla de invalidar la
  conexión si soltarla falla.
- **Clave 5** (cuota de solicitudes activas por usuario):
  `acquisition/store.py`, que deriva el `objid` a partir del `user_id` --
  ver su docstring -- porque esta clave serializa *por usuario*, no para
  toda la instancia como las claves 1 y 2.
- **Clave 7** (altas de playlist por usuario, tope de playlists):
  `library/playlist_store.py`, mismo `objid` derivado que la clave 5.
- **Clave 11** (altas de álbum importado por usuario, tope diario):
  `library/external_album_save.py`, mismo `objid` derivado.
- **Clave 14** (radios `on_demand` por usuario, tope de 10):
  `personalization/radio_request.py`, mismo `objid` derivado.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
import zlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.platform.errors import (
    DatabaseUnavailableError,
    MeloraError,
    MigrationLockTimeoutError,
    OwnerBootstrapLockTimeoutError,
    PersonalizationLockTimeoutError,
)

MIGRATIONS_LOCK_CLASSID = 1
MIGRATIONS_LOCK_OBJID = 0

OWNER_BOOTSTRAP_LOCK_CLASSID = 2
OWNER_BOOTSTRAP_LOCK_OBJID = 0

ACTIVE_REQUEST_QUOTA_LOCK_CLASSID = 5

YTDLP_UPDATER_LOCK_CLASSID = 6
YTDLP_UPDATER_LOCK_OBJID = 0

PLAYLIST_CREATE_LOCK_CLASSID = 7

MUSICBRAINZ_CONSUMER_LOCK_CLASSID = 8
MUSICBRAINZ_CONSUMER_LOCK_OBJID = 0

BULK_DRAINER_LOCK_CLASSID = 9
BULK_DRAINER_LOCK_OBJID = 0

# Clave 10: la usa el ayudante SQL `melora_bump_download_version`, no Python.
ALBUM_IMPORT_LOCK_CLASSID = 11

PLAYLIST_IMPORT_RUNNER_LOCK_CLASSID = 12
PLAYLIST_IMPORT_RUNNER_LOCK_OBJID = 0

LOVED_SYNC_RUNNER_LOCK_CLASSID = 13
LOVED_SYNC_RUNNER_LOCK_OBJID = 0

RADIO_REQUEST_LOCK_CLASSID = 14

BACKUP_PASS_LOCK_CLASSID = 15
BACKUP_PASS_LOCK_OBJID = 0

PERSONALIZATION_USER_LOCK_CLASSID = 16

PERSONALIZATION_INSTANCE_GATE_CLASSID = 17
PERSONALIZATION_INSTANCE_GATE_OBJID = 0

# Espera máxima por las claves 16 y 17, la misma que la de las demás claves por usuario.
PERSONALIZATION_LOCK_TIMEOUT_MS = 5000

logger = logging.getLogger(__name__)

# `55P03 lock_not_available`: lo que PostgreSQL devuelve cuando vence
# `lock_timeout` esperando un lock.
_LOCK_NOT_AVAILABLE = "55P03"
_DEADLOCK_DETECTED = "40P01"

# Techo por sentencia mientras se migra. Generoso para un `ALTER TABLE` real,
# pero finito: una espera infinita no es un modo de fallo aceptable.
MIGRATION_STATEMENT_LOCK_TIMEOUT_MS = 5 * 60 * 1000


async def _acquire_advisory_xact_lock(
    connection: AsyncConnection,
    *,
    classid: int,
    objid: int,
    lock_timeout_ms: int,
    timeout_error_type: type[MeloraError],
    timeout_message: str,
) -> None:
    """Toma un advisory lock transaccional o falla con un error de dominio.

    Debe llamarse dentro de una transacción ya abierta en `connection`
    (`async with connection.begin():`). El lock se libera automáticamente al
    hacer commit, al hacer rollback o si el proceso muere (regla 2 del
    registro central de claves).
    """
    await connection.execute(text(f"SET LOCAL lock_timeout = '{int(lock_timeout_ms)}ms'"))
    try:
        await connection.execute(
            text("SELECT pg_advisory_xact_lock(:classid, :objid)"),
            {"classid": classid, "objid": objid},
        )
    except DBAPIError as exc:
        # Solo el timeout del lock se traduce; cualquier otro fallo (conexión
        # caída, permisos) se deja pasar tal cual, porque disfrazarlo de
        # "timeout" manda a quien diagnostica un incidente al sitio
        # equivocado.
        if not is_lock_timeout(exc):
            raise
        raise timeout_error_type(timeout_message) from exc


def is_lock_timeout(exc: DBAPIError) -> bool:
    """True si PostgreSQL abortó la sentencia por vencer `lock_timeout` (`55P03`)."""
    return getattr(getattr(exc.orig, "sqlstate", None), "upper", lambda: "")() == _LOCK_NOT_AVAILABLE


def is_deadlock_detected(exc: DBAPIError) -> bool:
    """True si PostgreSQL abortó la transacción por un interbloqueo (`40P01`)."""
    return getattr(getattr(exc.orig, "sqlstate", None), "upper", lambda: "")() == _DEADLOCK_DETECTED


async def acquire_migrations_lock(connection: AsyncConnection, lock_timeout_ms: int) -> None:
    """Toma el advisory lock de migraciones (clave 1) dentro de la transacción actual."""
    await _acquire_advisory_xact_lock(
        connection,
        classid=MIGRATIONS_LOCK_CLASSID,
        objid=MIGRATIONS_LOCK_OBJID,
        lock_timeout_ms=lock_timeout_ms,
        timeout_error_type=MigrationLockTimeoutError,
        timeout_message=(
            "No se pudo obtener el advisory lock de migraciones (classid=1) "
            f"dentro de {lock_timeout_ms} ms. Puede que otro proceso `api` "
            "esté migrando a la vez."
        ),
    )
    # Ya con el lock: las migraciones pueden tardar, pero **no** se quita el
    # límite. Con `lock_timeout = 0`, una migración bloqueada por una sesión
    # ociosa en transacción dejaba `melora api` colgado para siempre, sin
    # socket y sin un mensaje que explicara nada.
    await connection.execute(
        text(f"SET LOCAL lock_timeout = '{MIGRATION_STATEMENT_LOCK_TIMEOUT_MS}ms'")
    )


async def acquire_owner_bootstrap_lock(connection: AsyncConnection, lock_timeout_ms: int) -> None:
    """Toma el advisory lock de exclusión de procesos `api` (clave 2).

    Reutiliza el mismo `lock_timeout_ms` que las migraciones: no introduce
    una variable de configuración propia para esta clave.
    """
    await _acquire_advisory_xact_lock(
        connection,
        classid=OWNER_BOOTSTRAP_LOCK_CLASSID,
        objid=OWNER_BOOTSTRAP_LOCK_OBJID,
        lock_timeout_ms=lock_timeout_ms,
        timeout_error_type=OwnerBootstrapLockTimeoutError,
        timeout_message=(
            "No se pudo obtener el advisory lock de bootstrap del Owner "
            f"(classid=2) dentro de {lock_timeout_ms} ms. Puede que otro "
            "proceso `api` esté arrancando a la vez."
        ),
    )


async def acquire_active_request_quota_lock(
    connection: AsyncConnection, *, objid: int, lock_timeout_ms: int
) -> None:
    """Toma el advisory lock de cuota de solicitudes activas (clave 5), por usuario.

    A diferencia de las claves 1 y 2, aquí el `objid` no es una constante del
    módulo: lo deriva `acquisition/store.py` a partir del `user_id` (CRC32,
    ver `store._active_request_quota_lock_objid`), porque esta clave
    serializa *por usuario* y no para toda la instancia. Por eso se recibe
    como parámetro en vez de fijarse aquí como `MIGRATIONS_LOCK_OBJID` u
    `OWNER_BOOTSTRAP_LOCK_OBJID`.

    Antes esta llamada se hacía contra `_acquire_advisory_xact_lock`
    directamente desde `acquisition/store.py`, importando la función privada
    de este módulo -- la excepción quedaba anotada en el propio `store.py` y
    señalada para corregirse. Vive aquí, y no allí, por el mismo motivo que
    las claves 1 y 2: este módulo es la única fuente de verdad de *cómo* se
    toma un advisory lock en el proyecto (el `SET LOCAL lock_timeout`, la
    traducción de `55P03`); duplicar esa mecánica en otro módulo la
    desincroniza en silencio en cuanto cambie aquí y no allí.
    """
    await _acquire_advisory_xact_lock(
        connection,
        classid=ACTIVE_REQUEST_QUOTA_LOCK_CLASSID,
        objid=objid,
        lock_timeout_ms=lock_timeout_ms,
        timeout_error_type=DatabaseUnavailableError,
        timeout_message=(
            "No se pudo obtener el advisory lock de cuota de solicitudes "
            f"activas (classid=5) dentro de {lock_timeout_ms} ms."
        ),
    )


async def acquire_playlist_create_lock(
    connection: AsyncConnection, *, objid: int, lock_timeout_ms: int
) -> None:
    """Toma el advisory lock de altas de playlist (clave 7), por usuario.

    `objid` lo deriva `library/playlist_store.py` del `user_id` (CRC32, misma
    derivación que la clave 5). Si vence `lock_timeout`, sale
    `DatabaseUnavailableError`, que las rutas de playlists ya traducen a 503.
    """
    await _acquire_advisory_xact_lock(
        connection,
        classid=PLAYLIST_CREATE_LOCK_CLASSID,
        objid=objid,
        lock_timeout_ms=lock_timeout_ms,
        timeout_error_type=DatabaseUnavailableError,
        timeout_message=(
            "No se pudo obtener el advisory lock de altas de playlist "
            f"(classid=7) dentro de {lock_timeout_ms} ms."
        ),
    )


async def acquire_album_import_lock(
    connection: AsyncConnection, *, objid: int, lock_timeout_ms: int
) -> None:
    """Toma el advisory lock de importación de álbumes (clave 11), por usuario.

    Serializa *contar-comparar-insertar* del tope diario de álbumes creados.
    `objid` lo deriva `library/external_album_save.py` del `user_id` (CRC32,
    misma derivación que las claves 5 y 7). Si vence `lock_timeout`, sale
    `DatabaseUnavailableError` (503 en la ruta).
    """
    await _acquire_advisory_xact_lock(
        connection,
        classid=ALBUM_IMPORT_LOCK_CLASSID,
        objid=objid,
        lock_timeout_ms=lock_timeout_ms,
        timeout_error_type=DatabaseUnavailableError,
        timeout_message=(
            "No se pudo obtener el advisory lock de importación de álbumes "
            f"(classid=11) dentro de {lock_timeout_ms} ms."
        ),
    )


async def acquire_radio_request_lock(
    connection: AsyncConnection, *, objid: int, lock_timeout_ms: int
) -> None:
    """Toma el advisory lock de «Go to radio» (clave 14), por usuario.

    Serializa *contar-desalojar-insertar* del tope de radios `on_demand`. Lo cubre siempre, a
    diferencia del `FOR UPDATE` de `mix_generation_state`, que no bloquea nada si el usuario no tiene
    esa fila. `objid` lo deriva `personalization/radio_request.py` del `user_id` (CRC32).
    """
    await _acquire_advisory_xact_lock(
        connection,
        classid=RADIO_REQUEST_LOCK_CLASSID,
        objid=objid,
        lock_timeout_ms=lock_timeout_ms,
        timeout_error_type=DatabaseUnavailableError,
        timeout_message=(
            "No se pudo obtener el advisory lock de radios on_demand "
            f"(classid=14) dentro de {lock_timeout_ms} ms."
        ),
    )


def personalization_user_lock_objid(user_id: uuid.UUID) -> int:
    """`objid` de la clave 16: CRC32 de los bytes del UUID, como `int4` con signo.

    Misma derivación que la clave 5. Una colisión sólo serializa a dos usuarios sin relación.
    """
    unsigned = zlib.crc32(user_id.bytes)
    return unsigned - 2**32 if unsigned >= 2**31 else unsigned


async def _acquire_personalization_lock(
    connection: AsyncConnection,
    *,
    statement: str,
    classid: int,
    objid: int,
    description: str,
) -> None:
    """Toma un advisory lock de personalización y **restaura** el `lock_timeout` previo.

    A diferencia de `_acquire_advisory_xact_lock`, no deja el plazo de espera puesto durante el resto de
    la transacción: las sentencias siguientes (esperas de fila) conservan el que tenían. Si el lock vence,
    la transacción queda abortada por PostgreSQL y no hay nada que restaurar.
    """
    previous_timeout = (
        await connection.execute(text("SELECT current_setting('lock_timeout')"))
    ).scalar_one()
    await connection.execute(
        text(f"SET LOCAL lock_timeout = '{PERSONALIZATION_LOCK_TIMEOUT_MS}ms'")
    )
    try:
        await connection.execute(text(statement), {"classid": classid, "objid": objid})
    except DBAPIError as exc:
        if not is_lock_timeout(exc):
            raise
        raise PersonalizationLockTimeoutError(
            f"No se pudo obtener el advisory lock de {description} (classid={classid}) "
            f"dentro de {PERSONALIZATION_LOCK_TIMEOUT_MS} ms."
        ) from exc
    await connection.execute(
        text("SELECT set_config('lock_timeout', :previous, true)"), {"previous": previous_timeout}
    )


async def acquire_personalization_user_lock(connection: AsyncConnection, user_id: uuid.UUID) -> None:
    """Clave 16, por usuario: serializa lo que se escribe de personalización de ese usuario.

    Debe ser la primera sentencia de la transacción que escribe en esas tablas, y en el borrado
    va antes de bloquear `app_user`. Si vence, `PersonalizationLockTimeoutError`.
    """
    await _acquire_personalization_lock(
        connection,
        statement="SELECT pg_advisory_xact_lock(:classid, :objid)",
        classid=PERSONALIZATION_USER_LOCK_CLASSID,
        objid=personalization_user_lock_objid(user_id),
        description="personalización por usuario",
    )


async def acquire_personalization_instance_gate(
    connection: AsyncConnection, *, exclusive: bool
) -> None:
    """Clave 17, global: compartida para quien escribe de un usuario, exclusiva para la purga de instancia.

    Se toma justo antes de la clave 16. Si vence, `PersonalizationLockTimeoutError`.
    """
    function = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    await _acquire_personalization_lock(
        connection,
        statement=f"SELECT {function}(:classid, :objid)",
        classid=PERSONALIZATION_INSTANCE_GATE_CLASSID,
        objid=PERSONALIZATION_INSTANCE_GATE_OBJID,
        description="la puerta de instancia de personalización",
    )


async def try_acquire_personalization_locks(
    connection: AsyncConnection, user_id: uuid.UUID, *, pause_seconds: float = 0.05
) -> bool:
    """Claves 17 (compartida) y 16 del usuario **sin espera bloqueante**; `False` si no se consiguen a tiempo.

    Para quien ya tiene bloqueada una fila (p. ej. el pendiente de Last.fm) y esperar a la clave con ella
    tomada puede cerrar un ciclo con el borrado de la cuenta, que toma la 16 y después espera esa fila.
    Reintenta con pausas cortas hasta el mismo plazo que las esperas bloqueantes. Con `False` no se ha
    escrito nada y el llamador decide cómo terminar; las claves que sí se tomaron se liberan con la transacción.
    """
    deadline = time.monotonic() + PERSONALIZATION_LOCK_TIMEOUT_MS / 1000
    params_user = {
        "classid": PERSONALIZATION_USER_LOCK_CLASSID,
        "objid": personalization_user_lock_objid(user_id),
    }
    params_gate = {
        "classid": PERSONALIZATION_INSTANCE_GATE_CLASSID,
        "objid": PERSONALIZATION_INSTANCE_GATE_OBJID,
    }
    while True:
        gate = await connection.execute(
            text("SELECT pg_try_advisory_xact_lock_shared(:classid, :objid)"), params_gate
        )
        if gate.scalar_one():
            user_lock = await connection.execute(
                text("SELECT pg_try_advisory_xact_lock(:classid, :objid)"), params_user
            )
            if user_lock.scalar_one():
                return True
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(pause_seconds)


async def try_acquire_personalization_locks_once(connection: AsyncConnection, user_id: uuid.UUID) -> bool:
    """Claves 17 (compartida) y 16 del usuario en **un solo intento**, sin esperas ni reintentos.

    Para quien puede prescindir de ellas: `False` si cualquiera está ocupada y no se ha escrito nada.
    Si la 17 se consigue y la 16 no, la 17 compartida queda tomada hasta el final de la transacción.
    """
    gate = await connection.execute(
        text("SELECT pg_try_advisory_xact_lock_shared(:classid, :objid)"),
        {
            "classid": PERSONALIZATION_INSTANCE_GATE_CLASSID,
            "objid": PERSONALIZATION_INSTANCE_GATE_OBJID,
        },
    )
    if not gate.scalar_one():
        return False
    user_lock = await connection.execute(
        text("SELECT pg_try_advisory_xact_lock(:classid, :objid)"),
        {
            "classid": PERSONALIZATION_USER_LOCK_CLASSID,
            "objid": personalization_user_lock_objid(user_id),
        },
    )
    return bool(user_lock.scalar_one())


@asynccontextmanager
async def try_hold_ytdlp_updater_lock(engine: AsyncEngine) -> AsyncIterator[bool]:
    """Intenta tomar la clave 6 (de sesión, no bloqueante) y la suelta al salir.

    Entrega `True` si esta réplica es la única instaladora, `False` si otra ya
    lo es. Es un lock de sesión y no transaccional, porque la pasada dura
    minutos. Una conexión
    dedicada sostiene el lock durante toda la pasada; si soltarlo falla, la
    conexión se invalida para que no vuelva al pool con el lock puesto.
    """
    params = {"classid": YTDLP_UPDATER_LOCK_CLASSID, "objid": YTDLP_UPDATER_LOCK_OBJID}
    async with engine.connect() as connection:
        acquired = await _try_acquire_session_lock(connection, params)
        try:
            # SQLAlchemy 2.x abre una transaccion implicita con el SELECT; sin este
            # commit la sesion queda "idle in transaction" durante toda la pasada
            # (minutos) y `idle_in_transaction_session_timeout` del rol worker la
            # mata junto con el lock. El lock de sesion sobrevive al commit. Se
            # prefiere al commit dentro de `_try_acquire_session_lock`, que
            # comparte el drenador de lotes (ya en AUTOCOMMIT).
            await connection.commit()
            yield acquired
        finally:
            if acquired:
                await _release_session_lock(connection, params)


async def _try_acquire_session_lock(connection: AsyncConnection, params: dict[str, int]) -> bool:
    """`pg_try_advisory_lock` de sesión. Si lo interrumpen (`CancelledError`) no
    se sabe si el servidor llegó a tomar la clave: la conexión se invalida, para
    que no vuelva al pool con ella puesta, y la interrupción sigue su camino.
    """
    try:
        row = await connection.execute(
            text("SELECT pg_try_advisory_lock(:classid, :objid)"), params
        )
        return bool(row.scalar_one())
    except BaseException:
        await connection.invalidate()
        raise


async def _release_session_lock(connection: AsyncConnection, params: dict[str, int]) -> None:
    try:
        await connection.execute(text("SELECT pg_advisory_unlock(:classid, :objid)"), params)
    except BaseException as error:
        logger.error(
            "No se pudo soltar el advisory lock de sesión (classid=%s); se invalida la conexión",
            params["classid"],
        )
        await connection.invalidate()
        # Un fallo ordinario no oculta el error original del cuerpo; una
        # cancelación o salida sí tiene que seguir subiendo.
        if not isinstance(error, Exception):
            raise


async def try_acquire_musicbrainz_consumer_lock(connection: AsyncConnection) -> bool:
    """Clave 8, transaccional y no bloqueante: un solo consumidor de `musicbrainz_lookup`.

    MusicBrainz limita a ~1 peticion/s **por IP**, y todas las replicas del worker
    comparten IP: dos consumidores a la vez ya incumplen el limite. Quien no la
    obtiene se salta el turno. Se libera al terminar la transaccion, de modo que
    la consulta, la escritura de su resultado **y la espera de 1 s de separo**
    ocurren bajo el mismo lock: el consumidor hace la espera antes del commit.
    Garantia real: entre dos peticiones de cualquier replica pasa >= 1 s. Un
    `Retry-After` no se espera con el lock tomado (podria ser una hora): se
    comparte retrasando en la base de datos la cola ya vencida; una fila
    encolada despues puede ser pedida por otra replica antes de ese plazo.
    """
    row = await connection.execute(
        text("SELECT pg_try_advisory_xact_lock(:classid, :objid)"),
        {"classid": MUSICBRAINZ_CONSUMER_LOCK_CLASSID, "objid": MUSICBRAINZ_CONSUMER_LOCK_OBJID},
    )
    return bool(row.scalar_one())


@asynccontextmanager
async def try_hold_bulk_drainer_lock(engine: AsyncEngine) -> AsyncIterator[AsyncConnection | None]:
    """Clave 9, **de sesión** y no bloqueante: un solo drenador de descargas
    masivas por turno. Entrega la conexión dedicada que la sostiene,
    o `None` si otro drenador la tiene (quien no la obtiene se salta el turno).

    De sesión y no transaccional porque un turno dura minutos (dos llamadas al
    proveedor con ritmo por item): una transacción así retendría
    `AccessShareLock` sobre muchas tablas (un `ALTER` de migración se
    encolaría detrás y todo lo demás detrás del `ALTER`) y la conexión estaría
    *idle in transaction*. La conexión va en `AUTOCOMMIT`: cada lectura del
    turno es su propia transacción corta. Solo lee; las escrituras de cada item
    van en otras conexiones, con la clave 5 del dueño. Nunca se pide desde una
    transacción que tenga la 5.

    Si soltarla falla, la conexión se invalida (mismo patrón que la clave 6):
    devolverla al pool con la clave 9 puesta dejaría sin drenador a todos los
    procesos para siempre.
    """
    params = {"classid": BULK_DRAINER_LOCK_CLASSID, "objid": BULK_DRAINER_LOCK_OBJID}
    async with engine.connect() as connection:
        connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
        acquired = await _try_acquire_session_lock(connection, params)
        try:
            yield connection if acquired else None
        finally:
            if acquired:
                await _release_session_lock(connection, params)


@asynccontextmanager
async def try_hold_playlist_import_runner_lock(
    engine: AsyncEngine,
) -> AsyncIterator[AsyncConnection | None]:
    """Clave 12, **de sesión** y no bloqueante: un solo runner de importaciones de
    playlist por turno. Misma mecánica y mismas razones que la clave 9
    (`try_hold_bulk_drainer_lock`): el turno sostiene la clave mientras llama al
    proveedor, así que no puede ser una transacción; la conexión va en `AUTOCOMMIT`
    y se invalida si soltarla falla. Entrega la conexión o `None` si otro runner la tiene.
    """
    params = {
        "classid": PLAYLIST_IMPORT_RUNNER_LOCK_CLASSID,
        "objid": PLAYLIST_IMPORT_RUNNER_LOCK_OBJID,
    }
    async with engine.connect() as connection:
        connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
        acquired = await _try_acquire_session_lock(connection, params)
        try:
            yield connection if acquired else None
        finally:
            if acquired:
                await _release_session_lock(connection, params)


@asynccontextmanager
async def try_hold_loved_sync_runner_lock(
    engine: AsyncEngine,
) -> AsyncIterator[AsyncConnection | None]:
    """Clave 13, **de sesión** y no bloqueante: un solo runner de la sincronización de
    loved de Last.fm por turno. Misma mecánica y mismas razones que la clave 12
    (`try_hold_playlist_import_runner_lock`): el turno la sostiene mientras llama al
    proveedor, así que no puede ser una transacción; la conexión va en `AUTOCOMMIT` y se
    invalida si soltarla falla. Entrega la conexión o `None` si otro runner la tiene.
    """
    params = {
        "classid": LOVED_SYNC_RUNNER_LOCK_CLASSID,
        "objid": LOVED_SYNC_RUNNER_LOCK_OBJID,
    }
    async with engine.connect() as connection:
        connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
        acquired = await _try_acquire_session_lock(connection, params)
        try:
            yield connection if acquired else None
        finally:
            if acquired:
                await _release_session_lock(connection, params)


@asynccontextmanager
async def try_hold_backup_pass_lock(engine: AsyncEngine) -> AsyncIterator[AsyncConnection | None]:
    """Clave 15, **de sesión** y no bloqueante: una sola pasada de copia a la vez
    La nocturna y el botón «Back up now» la comparten: son la
    misma pasada y dos a la vez competirían por el diario (un solo escritor), por el
    destino y por el disco. Misma mecánica que la clave 9: la pasada sostiene E/S de
    disco de principio a fin, así que no puede ser una transacción; la conexión va en
    `AUTOCOMMIT` y se invalida si soltarla falla. Entrega la conexión o `None` si otra
    pasada la tiene.
    """
    params = {"classid": BACKUP_PASS_LOCK_CLASSID, "objid": BACKUP_PASS_LOCK_OBJID}
    async with engine.connect() as connection:
        connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
        acquired = await _try_acquire_session_lock(connection, params)
        try:
            yield connection if acquired else None
        finally:
            if acquired:
                await _release_session_lock(connection, params)


async def backup_pass_lock_is_held(engine: AsyncEngine) -> bool:
    """Dice si **alguien del cluster** tiene la clave 15 (una pasada de copia en curso).

    Es lectura pura sobre `pg_locks`. NO se debe «arreglar» con `pg_try_advisory_lock`:
    eso la **tomaria**, y el lector del estado le robaria el turno a la pasada real.
    Hace falta leer el cluster y no una bandera en memoria porque la pasada puede
    estar corriendo en otra replica de `api` o en el worker.

    Un cerrojo de dos enteros vive en `pg_locks` con `classid`/`objid` y `objsubid = 2`.
    Solo cuentan los concedidos: quien espera no la tiene.

    El filtro por `database` NO se debe quitar por «simplificar». Los cerrojos
    consultivos son **por base de datos**, pero `pg_locks` es **del cluster**: sin el
    filtro, un cerrojo con la misma clave tomado desde otra base del cluster se leeria
    como «tomada». En pruebas da rojas falsas (hay seis bases de Melora). En
    produccion es peor: un `in_progress` falso taparia un `failed` en el estado de
    salud de las copias, y el operador creeria que la copia esta en marcha cuando fallo.
    """
    statement = text(
        "SELECT EXISTS ("
        "SELECT 1 FROM pg_locks "
        "WHERE locktype = 'advisory' AND classid = :classid AND objid = :objid "
        "AND objsubid = 2 AND granted "
        "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()))"
    )
    params = {"classid": BACKUP_PASS_LOCK_CLASSID, "objid": BACKUP_PASS_LOCK_OBJID}
    async with engine.connect() as connection:
        result = await connection.execute(statement, params)
        return bool(result.scalar_one())
