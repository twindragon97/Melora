"""`melora lastfm purge-data`: borra de toda la instancia lo que Melora guardó leído de Last.fm.

Es la copia de datos de la que habla la ToS 9.3 de Last.fm, así que alcanza a
**todos** los usuarios. Rol propietario.

Borra: señales, sincronías y readiness; las filas de Last.fm del grafo (artista con sus hijas, duraciones, etiquetas
con sus hijas; las de otros proveedores se conservan), la memoria de candidatos; `lastfm_cache_usage`; y lo que se generó con ellas (mixes y
recomendaciones, con sus items por `CASCADE`).

También borra, como `unlink`: `lastfm_link` (con su `sk`), `lastfm_link_pending`, la cola de
loved (`lastfm_love_queue`, `lastfm_love_sent`) y `scrobble_outbox`. Todos los usuarios quedan `not_linked`.

Y lo importado de loved: `lastfm_loved_item`, `lastfm_loved_sync` y, caducados (`expired`), los expedientes
`match_resolution` `loved_sync` abiertos y sin pista. Los likes no se tocan.

**No** borra `personalization_settings`, ni el catálogo ni lo descargado. Las credenciales de la aplicación están
en el entorno y no se tocan.

Registros y auditoría: sólo recuentos.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.audit.entry import AuditAction, AuditActor, AuditEntry, AuditOutcome, ChangeSummary
from melora.audit.store import record
from melora.data.advisory_lock import acquire_personalization_instance_gate
from melora.lastfm.link_notify import notify_link_changed
from melora.lastfm.link_service import HINT_UNLINKED
from melora.lastfm.link_store import JOURNAL_PROVIDER
from melora.lastfm.personalization_notify import SCOPE_ALL, notify_mixes_invalidated, notify_status_changed
from melora.lastfm.purge_pending_marker import clear_purge_pending_marker, write_last_purge_watermark
from melora.lastfm.signal_purge import PUBLISHED_AFTER_UNLINK
from melora.platform.errors import PersonalizationLockTimeoutError
from melora.platform.security_journal.reapply_plan import EXTERNAL_ACCOUNT_UNLINKED_KIND
from melora.platform.config import security_journal_directory
from melora.platform.security_journal.writer import (
    any_unjournaled_generation,
    flush,
    journal_path,
    stage,
    unjournaled_generations,
)

logger = logging.getLogger(__name__)

# Hijas antes que padres: no se depende de que la FK sea `CASCADE` (la de top tracks ni existe).
# Sólo las filas de Last.fm: lo leído de otro proveedor no está sujeto a esta purga.
_LASTFM_GRAPH_TABLES = (
    "graph_similar_artist",
    "graph_artist_tag",
    "graph_artist_top_track",
    "graph_artist",
    "graph_tag_track",
    "graph_tag",
    "graph_track_duration",
)
# Constantes de este módulo: nada viene de fuera.
_DELETE_CACHE_TABLES = (
    *(text(f"DELETE FROM {table} WHERE provider = 'lastfm'") for table in _LASTFM_GRAPH_TABLES),
    # La resolución de Melora en YouTube Music no es de ningún proveedor del grafo: se borra entera.
    text("DELETE FROM mix_candidate_resolution"),
)
_DELETE_CACHE_USAGE = text("DELETE FROM lastfm_cache_usage")

# Mismo orden que `unlink`: primero los vínculos, después readiness. Sin esto el worker podría escribir señales a medias.
# `EXCLUSIVE` choca con `ROW SHARE` (el `FOR SHARE`/`FOR UPDATE` con que cada escritor del worker y `unlink` abren su
# transacción): la purga espera a que terminen y, desde que lo obtiene, nadie puede tomarlos ni insertar un vínculo
# nuevo; los `SELECT` normales siguen pasando. `SHARE ROW EXCLUSIVE` no valía: no choca con `ROW SHARE`, y añadirle un
# `FOR UPDATE` de filas abría un interbloqueo con `unlink` (que tiene la fila y espera a la purga para su `DELETE`).
_LOCK_LINKS = text("LOCK TABLE lastfm_link IN EXCLUSIVE MODE")
# Si un bloqueo no se suelta, la purga falla a la vista en vez de esperar sin fin. `SET LOCAL` no admite parámetros.
_SET_LOCK_TIMEOUT = text("SELECT set_config('lock_timeout', :timeout, true)")
LOCK_TIMEOUT = "10s"
_LOCK_NOT_AVAILABLE_SQLSTATE = "55P03"
_DELETE_READINESS = text("DELETE FROM personalization_readiness RETURNING user_id")
_DELETE_SYNC = text("DELETE FROM lastfm_signal_sync RETURNING user_id")
_DELETE_SIGNALS = text("DELETE FROM personalization_signal RETURNING user_id")
_DELETE_MIXES = text("DELETE FROM mix RETURNING user_id")
# No se borra la fila: un turno del worker en vuelo lleva la época con que la reclamó y, sin fila, no habría con qué
# compararla. Subirla lo descarta, y la demanda vuelve a `none` porque la readiness se borra en esta transacción.
_RESET_GENERATION_STATE = text(
    "UPDATE mix_generation_state SET purge_epoch = purge_epoch + 1, demand = 'none', not_before = now(), "
    "cycle_turns = 0 RETURNING user_id"
)
_DELETE_RECOMMENDATION_SETS = text("DELETE FROM recommendation_set RETURNING user_id")
_DELETE_OUTBOX = text("DELETE FROM scrobble_outbox RETURNING user_id")
_DELETE_LOVE_QUEUE = text("DELETE FROM lastfm_love_queue RETURNING user_id")
_DELETE_LOVE_SENT = text("DELETE FROM lastfm_love_sent RETURNING user_id")
_DELETE_LOVED_ITEMS = text("DELETE FROM lastfm_loved_item RETURNING user_id")
_DELETE_LOVED_SYNC = text("DELETE FROM lastfm_loved_sync RETURNING user_id")
# Después de los ítems y no antes: un `open_case` en vuelo apunta su ítem; con el `DELETE` primero, o no nace el
# expediente o la sentencia siguiente (instantánea nueva) lo ve y lo caduca.
_EXPIRE_LOVED_CASES = text(
    "UPDATE match_resolution SET state = 'expired', failure_kind = NULL, updated_at = now() "
    "WHERE request_kind = 'loved_sync' AND track_id IS NULL "
    "AND state IN ('queued', 'needs_choice', 'transient_failure') AND requested_by_user_id IS NOT NULL "
    "RETURNING requested_by_user_id AS user_id"
)
_DELETE_PENDING = text("DELETE FROM lastfm_link_pending RETURNING user_id")
_DELETE_LINK = text("DELETE FROM lastfm_link RETURNING user_id")

PURGE_EXPLANATION = (
    "Borraría de TODA la instancia, para todos los usuarios: las señales de Last.fm, su sincronía y la readiness; "
    "los vínculos con Last.fm (con su sesión), los pendientes, la cola de loved, lo importado de los loved de Last.fm de cada usuario "
    "(no los likes) con su sincronía y sus expedientes de emparejamiento abiertos, y el outbox de scrobbles; las cachés compartidas de Last.fm (artistas y sus similares/etiquetas/canciones, etiquetas, duraciones; "
    "lo leído de ListenBrainz y MusicBrainz se conserva) y la memoria de candidatos, con la contabilidad de Last.fm; y los mixes y recomendaciones.\n"
    "No toca: ajustes de personalización, catálogo, descargas ni las credenciales del "
    "entorno (`.env`).\n"
    "No se ha cambiado nada. Para ejecutarlo: melora lastfm purge-data --yes"
)


class PurgeLockTimeout(Exception):
    """Un bloqueo no se obtuvo a tiempo: la transacción se revirtió entera y no se borró nada."""


@dataclass(frozen=True, slots=True)
class InstancePurgeCounts:
    signals: int
    signal_syncs: int
    readiness: int
    cache_rows: int
    mixes: int
    generation_states: int
    recommendation_sets: int
    links: int
    link_pendings: int
    scrobble_outbox: int
    love_queue: int
    love_sent: int
    loved_items: int
    loved_syncs: int
    loved_cases: int
    affected_users: int
    # Falso si no se pudo confirmar que las lineas del diario llegaran al fichero (comprobado que faltan, o la
    # comprobacion misma fallo): el purgado se hizo, pero no hay que restaurar una copia anterior hasta que `api` las
    # vacie. La accion del operador es la misma en los dos casos, por eso es un bool y no tres estados.
    journal_flushed: bool = True


class PurgeWatermarkWriteError(Exception):
    """El purgado esta confirmado pero la marca de agua no se pudo escribir; `counts` dice lo que se borro."""

    def __init__(self, counts: InstancePurgeCounts) -> None:
        super().__init__("el purgado esta confirmado, pero no se pudo escribir la marca de agua del purgado")
        self.counts = counts


async def purge_instance_lastfm_data(
    engine: AsyncEngine, *, lock_timeout: str = LOCK_TIMEOUT, instance_directory: Path | None = None
) -> InstancePurgeCounts:
    """Una transacción: borra, audita y avisa. Los `NOTIFY` salen al confirmar. Idempotente.

    Si no consigue los bloqueos en `lock_timeout`, lanza `PurgeLockTimeout` sin haber borrado nada.
    `instance_directory` (diario, marcador y marca de agua) vale `security_journal_directory()` por omisión."""
    directory = instance_directory or security_journal_directory()
    try:
        return await _purge(engine, lock_timeout, directory)
    except PersonalizationLockTimeoutError:
        raise PurgeLockTimeout(
            "otro proceso está escribiendo personalización de algún usuario; no se ha borrado nada, vuelve a intentarlo"
        ) from None
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) != _LOCK_NOT_AVAILABLE_SQLSTATE:
            raise
        raise PurgeLockTimeout(
            "otro proceso mantiene bloqueos sobre los vínculos de Last.fm; no se ha borrado nada, vuelve a intentarlo"
        ) from None


async def _purge(engine: AsyncEngine, lock_timeout: str, instance_directory: Path) -> InstancePurgeCounts:
    async with engine.begin() as connection:
        await connection.execute(_SET_LOCK_TIMEOUT, {"timeout": lock_timeout})
        # Exclusiva: espera a que terminen todos los que escriben personalización de un usuario (que la toman
        # compartida) y, mientras dura, ninguno empieza. Va antes que los vínculos, como en el resto de escritores.
        await acquire_personalization_instance_gate(connection, exclusive=True)
        await connection.execute(_LOCK_LINKS)
        affected: set[UUID] = set()
        link_holders: set[UUID] = set()
        readiness = await _delete_returning_users(connection, _DELETE_READINESS, affected)
        signal_syncs = await _delete_returning_users(connection, _DELETE_SYNC, affected)
        signals = await _delete_returning_users(connection, _DELETE_SIGNALS, affected)
        mixes = await _delete_returning_users(connection, _DELETE_MIXES, affected)
        generation_states = await _delete_returning_users(connection, _RESET_GENERATION_STATE, affected)
        recommendation_sets = await _delete_returning_users(connection, _DELETE_RECOMMENDATION_SETS, affected)

        scrobble_outbox = await _delete_returning_users(connection, _DELETE_OUTBOX, affected)
        love_queue = await _delete_returning_users(connection, _DELETE_LOVE_QUEUE, affected)
        love_sent = await _delete_returning_users(connection, _DELETE_LOVE_SENT, affected)
        loved_items = await _delete_returning_users(connection, _DELETE_LOVED_ITEMS, affected)
        loved_syncs = await _delete_returning_users(connection, _DELETE_LOVED_SYNC, affected)
        loved_cases = await _delete_returning_users(connection, _EXPIRE_LOVED_CASES, affected)
        link_pendings = await _delete_returning_users(connection, _DELETE_PENDING, link_holders)
        unlinked_users: set[UUID] = set()
        links = await _delete_returning_users(connection, _DELETE_LINK, unlinked_users)
        link_holders |= unlinked_users
        affected |= link_holders

        cache_rows = 0
        for statement in _DELETE_CACHE_TABLES:
            cache_rows += (await connection.execute(statement)).rowcount
        await connection.execute(_DELETE_CACHE_USAGE)

        counts = InstancePurgeCounts(
            signals,
            signal_syncs,
            readiness,
            cache_rows,
            mixes,
            generation_states,
            recommendation_sets,
            links,
            link_pendings,
            scrobble_outbox,
            love_queue,
            love_sent,
            loved_items,
            loved_syncs,
            loved_cases,
            len(affected),
        )
        await record(
            connection,
            AuditEntry(
                action=AuditAction.LASTFM_DATA_PURGED,
                outcome=AuditOutcome.SUCCEEDED,
                actor=AuditActor.system(),
                change_summary=ChangeSummary.lastfm_data_purged(
                    signals=counts.signals,
                    signal_syncs=counts.signal_syncs,
                    readiness=counts.readiness,
                    cache_rows=counts.cache_rows,
                    mixes=counts.mixes,
                    generation_states=counts.generation_states,
                    recommendation_sets=counts.recommendation_sets,
                    links=counts.links,
                    link_pendings=counts.link_pendings,
                    scrobble_outbox=counts.scrobble_outbox,
                    love_queue=counts.love_queue,
                    love_sent=counts.love_sent,
                    loved_items=counts.loved_items,
                    loved_syncs=counts.loved_syncs,
                    loved_cases=counts.loved_cases,
                    affected_users=counts.affected_users,
                ),
            ),
        )
        await _notify_affected(connection, affected, link_holders)
        staged_generations = await _stage_unlinked(connection, unlinked_users)
    # Inmediatamente despues del commit y con la fecha tomada despues de el: el vaciado puede tardar ~10 s (cerrojo
    # del diario + un `fsync` por linea) y un `SIGKILL` o `Ctrl-C` ahi (`BaseException`) dejaria la base purgada sin
    # marca. Una fecha anterior al commit crearia falsos negativos; una posterior, a lo sumo un aviso de mas.
    purged_at = datetime.now(UTC)
    watermark_error: Exception | None = None
    try:
        await asyncio.to_thread(write_last_purge_watermark, instance_directory, purged_at)
    except Exception as error:  # noqa: BLE001 - se relanza abajo, tras vaciar el diario y registrar el purgado
        # Se registra al capturarlo: si el proceso muere durante el vaciado no se relanzaria nunca. Sólo la clase.
        logger.error("lastfm.instance_purge.watermark_write_failed error=%s", type(error).__name__)
        watermark_error = error
    journal_flushed = await _flush_journal_after_commit(engine, instance_directory, staged_generations)
    # Las cachés compartidas ya estan borradas otra vez: el aviso que dejo una restauracion deja de tener sentido.
    # Si la marca fallo se conserva: el comando sale con error pidiendo reejecutar, y el aviso es lo correcto.
    if watermark_error is None:
        clear_purge_pending_marker(instance_directory)
    counts = replace(counts, journal_flushed=journal_flushed)
    _log_purge(counts)
    if watermark_error is not None:
        raise PurgeWatermarkWriteError(counts) from watermark_error
    return counts


def _log_purge(counts: InstancePurgeCounts) -> None:
    logger.info(
        "lastfm.instance_purged signals=%d syncs=%d readiness=%d cache_rows=%d mixes=%d generation_states=%d "
        "recommendation_sets=%d links=%d link_pendings=%d outbox=%d love_queue=%d love_sent=%d loved_items=%d loved_syncs=%d loved_cases=%d users=%d journal_flushed=%d",
        counts.signals,
        counts.signal_syncs,
        counts.readiness,
        counts.cache_rows,
        counts.mixes,
        counts.generation_states,
        counts.recommendation_sets,
        counts.links,
        counts.link_pendings,
        counts.scrobble_outbox,
        counts.love_queue,
        counts.love_sent,
        counts.loved_items,
        counts.loved_syncs,
        counts.loved_cases,
        counts.affected_users,
        counts.journal_flushed,
    )


async def _delete_returning_users(connection: AsyncConnection, statement, affected: set[UUID]) -> int:  # noqa: ANN001
    rows = (await connection.execute(statement)).all()
    affected.update(row.user_id for row in rows)
    return len(rows)


async def _stage_unlinked(connection: AsyncConnection, unlinked_users: set[UUID]) -> list[int]:
    """Una línea de diario por usuario que tenía vínculo, como `unlink`. Sólo es la fila espejo: llega al fichero
    que lee la reconciliación con `_flush_journal_after_commit`; ver ese docstring.

    Lo último que bloquea la transacción y en la misma transacción que el borrado. Orden estable por
    reproducibilidad de la cadena. Devuelve las `generation` de las filas insertadas."""
    generations: list[int] = []
    for user_id in sorted(unlinked_users, key=str):
        generations.append(
            await stage(
                connection,
                EXTERNAL_ACCOUNT_UNLINKED_KIND,
                {"provider": JOURNAL_PROVIDER},
                user_id=user_id,
            )
        )
    return generations


async def _unjournaled_generations(engine: AsyncEngine, generations: list[int]) -> list[int]:
    """Lo que aun no esta anexado al fichero. Este modulo no puede nombrar el espejo (arquitectura: solo
    `security_journal/`): las consultas viven en el paquete del diario.

    ASIMETRIA DELIBERADA, no unificar: con generaciones propias se pregunta SOLO por ellas (con `api` vivo siempre
    puede haber pendientes ajenos, y preguntar por cualquiera ahi devolveria la falsa alarma que esta comprobacion
    existe para evitar). Sin generaciones propias no hay identidad que comprobar, asi que la pregunta correcta es si
    queda ALGUNA fila sin volcar, de cualquier escritor: la reejecucion que drena filas de una ejecucion anterior no
    puede salir con 0 dejandolas fuera. Eso incluye las que `api` confirme ENTRE el vaciado y esta consulta (no es un
    hueco de generaciones: la asignacion esta serializada). Se acepta la falsa alarma de esa carrera porque el texto
    del comando solo afirma que no se pudo CONFIRMAR el volcado, no que haya fallado."""
    if generations:
        return await unjournaled_generations(engine, generations)
    return await any_unjournaled_generation(engine)


async def _flush_journal_after_commit(engine: AsyncEngine, instance_directory: Path, generations: list[int]) -> bool:
    """Pasa las filas espejo al fichero del diario; un fallo NO deshace el purgado.

    Devuelve si ninguna de las `generations` propias sigue con `journaled_at IS NULL`. No se compara el recuento de
    `flush`: cuenta las lineas anexadas en total, y si otro vaciador (`api`) ya anexo las nuestras devuelve 0 aunque
    todo este bien. El criterio de exito es la identidad de las filas propias, no que `flush` no lance.

    `stage` sólo inserta en la base y la reconciliación lee el fichero: con `api` parado y una restauración antes
    de volver a arrancar, las filas pendientes se irían con la base sustituida y los vínculos volverían con su `sk`,
    deshaciendo un borrado que exigen los términos de Last.fm. Misma política que
    `user_deletion._flush_journal_after_commit` (vaciar siempre, sin condición, y un fallo no deshace nada), con una
    diferencia: aquí además se comprueba la identidad de las filas propias. Sólo la clase del error al log: el mensaje
    puede llevar rutas.

    Sin corto circuito con `generations` vacio, a proposito: una ejecucion anterior pudo confirmar y dejar filas espejo
    sin volcar (volumen `:ro`); la reejecucion ya no tiene vinculos y es la que las drena. Con la lista vacia
    `_unjournaled_generations` pregunta por cualquier fila sin volcar (ver su docstring).

    Un fallo de `flush` se registra pero NO decide: lo hace la identidad. Si `api` tenia el cerrojo del diario mientras
    anexaba justo nuestras lineas, `flush` falla y aun asi todo quedo volcado; devolver «incompleto» seria la falsa
    alarma que esta comprobacion existe para evitar.

    EXCEPCION, y la asimetria es deliberada: con `generations` vacio no hay identidad que comprobar, asi que la verdad
    la tiene `flush` y un fallo suyo SI decide que no esta completo. Sin esto, la reejecucion que drena filas de una
    ejecucion anterior informaba exito (salida 0) sin que las lineas estuvieran en el fichero, porque la consulta de
    identidad corta con la lista vacia sin mirar nada. Ademas, un `flush` que se queda corto SIN lanzar lo ve la
    consulta de «cualquier fila sin volcar» de `_unjournaled_generations`. No unificar los dos criterios.

    Con el vaciado incompleto el comando sale con 1 pero el aviso del marcador se borra igual: su borrado depende del
    commit del purgado (las cachés compartidas han vuelto y hay que volver a purgar) y de la marca de agua, no del
    vaciado; responde a otra pregunta.

    INVARIANTE que sostiene el camino «completo» con la lista vacia: la asignacion de generaciones esta serializada
    (`stage` toma el contador con `FOR UPDATE` y la fila se confirma en la misma transaccion), asi que una generacion
    confirmada implica que todas las menores lo estan y no hay hueco por debajo de las filas de una ejecucion
    anterior. Si eso dejara de cumplirse, `flush` podria pararse en un hueco y esta rama volveria a mentir en silencio."""
    flush_failed = False
    try:
        await flush(engine, journal_path(instance_directory))
    except Exception as exc:  # noqa: BLE001 - el purgado ya está confirmado; la identidad decide abajo
        logger.error("lastfm.instance_purge.journal_flush_failed error=%s", type(exc).__name__)
        flush_failed = True
    if flush_failed and not generations:
        return False
    try:
        pending = await _unjournaled_generations(engine, generations)
    except Exception as exc:  # noqa: BLE001 - el purgado ya está confirmado; sin saberlo, no se da por completo
        logger.error("lastfm.instance_purge.journal_check_failed error=%s", type(exc).__name__)
        return False
    if pending:
        logger.error(
            "lastfm.instance_purge.journal_flush_incomplete pending=%d staged=%d", len(pending), len(generations)
        )
        return False
    return True


async def _notify_affected(connection: AsyncConnection, affected: set[UUID], link_holders: set[UUID]) -> None:
    """Un aviso por usuario afectado, en la misma transacción (`pg_notify` es barato): estado `not_linked`,
    invalidación de mixes y, a quien tenía vínculo o pendiente, `account.link_changed` como `unlink`."""
    for user_id in affected:
        await notify_status_changed(connection, user_id, *PUBLISHED_AFTER_UNLINK)
        await notify_mixes_invalidated(connection, user_id, SCOPE_ALL)
    for user_id in link_holders:
        await notify_link_changed(connection, user_id, HINT_UNLINKED)
